"""Apply checked generated code to a stretch of a clip and write a silent preview MP4 (F-65).

A preview only: nothing goes into the edit timeline. ``make_preview`` is the phase 1 CLI's
(no masks: it never sees a project). ``render_masked`` is what the app uses: the look first,
then the project's current masks on top, through the renderer's per-frame path, so a preview
never shows what a mask hides. Wiring a look into the timeline needs an op (docs/ARCHITECTURE.md,
"Generated tools").
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import av
import numpy as np

from vibe.contract import TimelineState, Track
from vibe.modules.codegen.generate import Generated, generate
from vibe.modules.codegen.sandbox import CheckedCode, check, run_frames
from vibe.render import FrameRenderer, check_rule_coverage, with_look
from vibe.render.export import add_video_stream, encodable_size, to_bt709
from vibe.video import VideoReader, probe

BATCH = 24  # frames per sandbox process: bounds memory and keeps each run short
DEFAULT_SECONDS = 5.0


@dataclass(frozen=True)
class PreviewResult:
    generated: Generated
    code: CheckedCode
    path: Path
    frames: int


def sandbox_look(code: CheckedCode):  # -> vibe.render.Look
    """``code`` as a look for the renderer (``export(..., look=)``): each batch of frames runs
    through ``run_frames`` in its own sandboxed process."""
    if not isinstance(code, CheckedCode):
        raise TypeError("only code that passed check() can be a look")

    def look(frames: Sequence[tuple[np.ndarray, float]]) -> list[np.ndarray]:
        return run_frames(code, list(frames))

    return look


def make_preview(
    request: str,
    video: Path,
    out: Path,
    start: float = 0.0,
    seconds: float = DEFAULT_SECONDS,
    backend: str | None = None,
) -> PreviewResult:
    """Generate code for ``request``, check it, and render ``seconds`` of ``video`` with it."""
    generated = generate(request, backend)
    code = check(generated.source)
    frames = render(code, video, out, start, seconds)
    return PreviewResult(generated, code, out, frames)


def render(code: CheckedCode, video: Path, out: Path, start: float, seconds: float) -> int:
    """``seconds`` of ``video`` from ``start`` with the look only (no timeline, no masks)."""
    return _render(code, video, out, start, seconds, renderer=None, state=None)


def render_masked(
    code: CheckedCode,
    video: Path,
    out: Path,
    state: TimelineState,
    tracks: Iterable[Track],
    *,
    analysed: bool | None,
    start: float = 0.0,
    seconds: float = DEFAULT_SECONDS,
) -> int:
    """Up to ``seconds`` of ``video`` that isn't cut, from ``start``: the look, then the
    timeline's masks drawn over it, the way an export would draw them. Silent.

    Refuses what export refuses (``UnsupportedEdit``: rules without an analysis or a detection);
    a look that fails raises ``LookFailed`` and leaves no file. Returns the frames written.
    """
    tracks = list(tracks)
    renderer = FrameRenderer(state, tracks, analysed=analysed)
    check_rule_coverage(state, tracks)
    return _render(code, video, out, start, seconds, renderer=renderer, state=state)


def _render(
    code: CheckedCode,
    video: Path,
    out: Path,
    start: float,
    seconds: float,
    *,
    renderer: FrameRenderer | None,
    state: TimelineState | None,
) -> int:
    info = probe(video)
    width, height = encodable_size(info.width, info.height)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.stem}.partial.mp4")
    written = 0
    try:
        with VideoReader(video) as reader, av.open(str(tmp), "w", format="mp4") as container:
            stream = add_video_stream(container, info.fps, width, height)
            index = reader.index
            first = index.frame_at(start)
            last = index.frame_at(min(start + seconds, index.end))
            frames = reader.iter_frames(first, last + 1)
            if state is not None:
                frames = (f for f in frames if not state.is_cut(f.time))
            for frame, image in with_look(frames, sandbox_look(code), BATCH):
                if renderer is not None:
                    following = frame.index + 1
                    until = index.time_of(following) if following < len(index) else index.end
                    image = renderer.render(image, frame.time, until)  # masks after the look
                container.mux(stream.encode(to_bt709(image[:height, :width])))
                written += 1
            container.mux(stream.encode())
        tmp.replace(out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return written
