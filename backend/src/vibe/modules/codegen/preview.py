"""Apply checked generated code to a stretch of a clip and write a silent preview MP4 (F-65).

A preview only: nothing goes into the edit timeline. Wiring a generated tool into the contract,
the renderer and the app is phase 2 (docs/ROADMAP.md, F-65).
"""

from dataclasses import dataclass
from pathlib import Path

import av
import numpy as np

from vibe.modules.codegen.generate import Generated, generate
from vibe.modules.codegen.sandbox import CheckedCode, check, run_frames
from vibe.video import VideoReader, probe

BATCH = 24  # frames per sandbox process: bounds memory and keeps each run short
DEFAULT_SECONDS = 5.0


@dataclass(frozen=True)
class PreviewResult:
    generated: Generated
    code: CheckedCode
    path: Path
    frames: int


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
    info = probe(video)
    width, height = info.width // 2 * 2, info.height // 2 * 2  # yuv420p needs even sizes
    written = 0
    with VideoReader(video) as reader, av.open(str(out), "w", format="mp4") as container:
        stream = container.add_stream("libx264", rate=info.fps)
        stream.width, stream.height, stream.pix_fmt = width, height, "yuv420p"
        first = reader.index.frame_at(start)
        last = reader.index.frame_at(min(start + seconds, reader.index.end))
        batch: list[tuple[np.ndarray, float]] = []

        def flush() -> int:
            for image in run_frames(code, batch):
                frame = av.VideoFrame.from_ndarray(
                    np.ascontiguousarray(image[:height, :width]), format="rgb24"
                )
                container.mux(stream.encode(frame))
            done = len(batch)
            batch.clear()
            return done

        for frame in reader.iter_frames(first, last + 1):
            batch.append((frame.image, frame.time))
            if len(batch) == BATCH:
                written += flush()
        if batch:
            written += flush()
        container.mux(stream.encode())
    return written
