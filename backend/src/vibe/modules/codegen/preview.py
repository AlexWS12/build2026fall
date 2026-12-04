"""Apply checked generated code to a stretch of a clip and write a silent preview MP4 (F-65).

A preview only: nothing goes into the edit timeline. ``make_preview`` is the phase 1 CLI's
(no masks: it never sees a project). ``render_masked`` is what the app uses: the project's
current masks are drawn before the look and again after it, through the renderer's per-frame
path, as export does, so a preview never shows what a mask hides, even when the look moves
pixels. The app passes the timeline's looks with the new one (``codegen.timeline``), so the
preview is what the export would be. Applying it writes an ``apply_look`` op (D-035).
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import av
import numpy as np

from vibe.contract import TimelineState, Track
from vibe.modules.codegen.generate import Generated, generate
from vibe.modules.codegen.sandbox import CheckedCode, check, run_frames
from vibe.render import FrameRenderer, check_rule_coverage, with_look
from vibe.render.export import (
    add_video_stream,
    encodable_size,
    masked_first,
    to_bt709,
    until_next,
)
from vibe.video import Frame, VideoReader, probe

BATCH = 24  # frames per sandbox process: bounds memory and keeps each run short
DEFAULT_SECONDS = 5.0

LookFn = Callable[[Sequence[tuple[np.ndarray, float]]], Sequence[np.ndarray]]
"""Same as ``vibe.render.Look``."""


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
    look = sandbox_look(code)
    return _render(look, video, out, start, seconds, renderer=None, premask=None, state=None)


def render_masked(
    look: CheckedCode | LookFn,
    video: Path,
    out: Path,
    state: TimelineState,
    tracks: Iterable[Track],
    *,
    analysed: bool | None,
    start: float = 0.0,
    seconds: float = DEFAULT_SECONDS,
) -> int:
    """Up to ``seconds`` of ``video`` that isn't cut, from ``start``: the timeline's masks, the
    look, then the masks again, the way an export draws them. Silent. ``look`` is checked code,
    or a look function such as ``codegen.timeline.timeline_look`` (several looks in order).

    Refuses what export refuses (``UnsupportedEdit``: rules without an analysis or a detection);
    a look that fails raises ``LookFailed`` and leaves no file. Returns the frames written; with
    none (the whole stretch is cut), no file is written either.
    """
    tracks = list(tracks)
    # The background (F-63) is drawn once, before the look, as export does.
    renderer = FrameRenderer(state, tracks, analysed=analysed, background=False)
    premask = FrameRenderer(state, tracks, analysed=analysed)  # its own per-frame state
    check_rule_coverage(state, tracks)
    if isinstance(look, CheckedCode):
        look = sandbox_look(look)
    return _render(
        look, video, out, start, seconds, renderer=renderer, premask=premask, state=state
    )


def _render(
    look: LookFn,
    video: Path,
    out: Path,
    start: float,
    seconds: float,
    *,
    renderer: FrameRenderer | None,
    premask: FrameRenderer | None,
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
            frames: Iterable[Frame] = reader.iter_frames(first, last + 1)
            if state is not None:
                frames = (f for f in frames if not state.is_cut(f.time))
            if renderer is not None:
                if premask is None:
                    raise ValueError("masking around a look needs a second renderer")
                frames = masked_first(frames, premask, index)  # masks before the look...
            for frame, image in with_look(frames, look, BATCH):
                if renderer is not None:  # ...and after it
                    image = renderer.render(image, frame.time, until_next(index, frame))
                container.mux(stream.encode(to_bt709(image[:height, :width])))
                written += 1
            container.mux(stream.encode())
        if written == 0:  # all cut: no empty file
            tmp.unlink(missing_ok=True)
            return 0
        tmp.replace(out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return written
