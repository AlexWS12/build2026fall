"""Where live frames go once they've been rendered: a file, or memory for tests.

A sink takes RGB ``uint8`` frames shaped (height, width, 3), each with the stream time ``t`` in
seconds, and keeps the timing as it was: a stream that drops frames keeps real gaps between them,
so the output is variable-frame-rate. ``FileSink`` writes an H.264 MP4 and reuses the export
path's encoder settings and colour tagging, so a live recording looks like an export. ``NullSink``
keeps copies of the frames in memory for tests. ``TeeSink`` fans one stream out to several sinks,
e.g. the virtual camera and a recording at once.

The virtual camera (F-54) is ``vibe.live.vcam.VirtualCamSink``, a separate module so this one never
imports its library. Every sink sits behind the ``FrameSink`` protocol, so the pipeline never needs
to know where its frames end up.
"""

from fractions import Fraction
from pathlib import Path
from types import TracebackType
from typing import Protocol

import av
import av.error
import numpy as np

from vibe.live.errors import LiveError

# The encoder settings and BT.709 helper come from the export path, so live recordings match
# exports. They are private to ``vibe.render``, but it is the same package family, so importing
# them beats keeping a second copy that could drift.
from vibe.render.export import (
    BT709_TAG,
    COLOR_RANGE,
    COLORSPACE,
    CRF,
    PIX_FMT,
    VIDEO_CODEC,
    to_bt709,
)

TIME_BASE = Fraction(1, 1000)
"""Millisecond timestamps: fine enough for any frame rate, and they keep variable timing."""


class FrameSink(Protocol):
    """Anything that takes rendered live frames: a file, memory, the virtual camera
    (``vibe.live.vcam.VirtualCamSink``, F-54), or a ``TeeSink`` of several of these.

    ``write`` takes RGB ``uint8`` frames shaped (height, width, 3) and the stream time ``t`` in
    seconds. ``close`` finishes the output and is safe to call twice. Sinks are context managers.
    """

    def write(self, image: np.ndarray, t: float) -> None: ...

    def close(self) -> None: ...

    def __enter__(self) -> "FrameSink": ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


class NullSink:
    """Keeps a copy of every frame in memory, for tests.

    ``frames`` holds (t, image) pairs in the order written. The images are copies, so the caller
    can reuse its buffer. ``closed`` says whether ``close`` has been called.
    """

    def __init__(self) -> None:
        self.frames: list[tuple[float, np.ndarray]] = []
        self.closed = False

    def write(self, image: np.ndarray, t: float) -> None:
        if self.closed:
            raise LiveError("write after close: the sink is already closed")
        self.frames.append((t, np.array(image, copy=True)))

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> "NullSink":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


class FileSink:
    """Writes live frames to an H.264 MP4 at ``path``.

    ``fps`` is the nominal frame rate, which the file records as its average. ``size`` is
    (width, height) and every frame must match it. Each frame's timestamp comes from its ``t``
    (rounded to milliseconds). Two frames that round to the same time, or a ``t`` that goes
    backwards, are pushed to one millisecond after the previous frame, so the file never has
    out-of-order timestamps.
    """

    def __init__(self, path: str | Path, *, fps: float, size: tuple[int, int]) -> None:
        self.path = Path(path)
        width, height = size
        if width <= 0 or height <= 0 or width % 2 or height % 2:
            raise LiveError(
                f"the output size must be positive and even in both directions "
                f"(H.264 in yuv420p), got {width}x{height}"
            )
        if fps <= 0:
            raise LiveError(f"the output frame rate must be positive, got {fps}")
        self.fps = fps
        self.size = (width, height)
        self._closed = False
        self._last_pts = -1
        try:
            self._container = av.open(
                str(self.path), "w", format="mp4", options={"movflags": "+faststart"}
            )
        except (av.error.FFmpegError, OSError) as e:
            raise LiveError(f"could not start the recording {self.path.name}: {e}") from e
        try:
            rate = Fraction(fps).limit_denominator(1000)
            self._stream = self._container.add_stream(VIDEO_CODEC, rate=rate)
            self._stream.width, self._stream.height = width, height
            self._stream.pix_fmt = PIX_FMT
            context = self._stream.codec_context
            context.time_base = TIME_BASE
            context.colorspace, context.color_range = COLORSPACE, COLOR_RANGE
            context.color_primaries, context.color_trc = BT709_TAG, BT709_TAG
            self._stream.options = {"crf": str(CRF)}
        except av.error.FFmpegError as e:
            self._container.close()  # don't leave the file open (Windows keeps it locked)
            raise LiveError(f"could not start the recording {self.path.name}: {e}") from e

    def __enter__(self) -> "FileSink":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def write(self, image: np.ndarray, t: float) -> None:
        if self._closed:
            raise LiveError(f"write after close: {self.path.name} is already finished")
        _check_frame(image, self.size)
        frame = to_bt709(image)
        frame.time_base = TIME_BASE
        frame.pts = self._last_pts = max(round(t * 1000), self._last_pts + 1)
        try:
            self._container.mux(self._stream.encode(frame))
        except av.error.FFmpegError as e:
            raise LiveError(f"encoding {self.path.name} failed: {e}") from e

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._container.mux(self._stream.encode())
        except av.error.FFmpegError as e:
            raise LiveError(f"finishing {self.path.name} failed: {e}") from e
        finally:
            self._container.close()


class TeeSink:
    """Writes each frame to every sink, e.g. the virtual camera and an MP4 recording at once (F-54).

    Sinks are written in the order given. If one raises on ``write``, the error propagates and the
    run stops. ``close`` closes every sink even if one raises, then re-raises the first error.
    Closing twice does nothing.
    """

    def __init__(self, *sinks: FrameSink) -> None:
        if not sinks:
            raise LiveError("TeeSink needs at least one sink")
        self._sinks: tuple[FrameSink, ...] = sinks
        self._closed = False

    @property
    def sinks(self) -> tuple[FrameSink, ...]:
        return self._sinks

    def write(self, image: np.ndarray, t: float) -> None:
        for sink in self._sinks:
            sink.write(image, t)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        first_error: Exception | None = None
        for sink in self._sinks:
            try:
                sink.close()
            except Exception as e:
                if first_error is None:
                    first_error = e
        if first_error is not None:
            raise first_error

    def __enter__(self) -> "TeeSink":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


def _check_frame(image: np.ndarray, size: tuple[int, int]) -> None:
    """Raise ``LiveError`` unless ``image`` is RGB uint8 of the sink's size."""
    width, height = size
    expected = f"{height}x{width}x3 uint8 RGB"
    if image.dtype != np.uint8:
        raise LiveError(f"expected a {expected} frame, got dtype {image.dtype}")
    if image.shape != (height, width, 3):
        got = "x".join(str(n) for n in image.shape)
        raise LiveError(f"expected a {expected} frame, got shape {got}")
