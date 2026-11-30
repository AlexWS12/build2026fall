"""Frame sources for live mode: a video file or a webcam, both yielding ``LiveFrame``s.

Every source yields RGB ``uint8`` frames shaped (height, width, 3) and numbers them from 0. ``t``
is the time in seconds since the stream started, so the rest of the live path never needs to know
whether the frames came from a file or a camera.
"""

import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Protocol

import av
import av.error
import numpy as np
from av.video.frame import VideoFrame

from vibe.live.errors import LiveError
from vibe.video import VideoReader, probe


@dataclass(frozen=True)
class LiveFrame:
    """One frame of a live stream. ``image`` is RGB ``uint8`` shaped (height, width, 3)."""

    index: int
    t: float
    image: np.ndarray


class FrameSource(Protocol):
    """Anything that produces ``LiveFrame``s: a file played as a camera, or a real camera.

    ``fps`` is the nominal frame rate and ``size`` is (width, height). Sources are context
    managers; ``close()`` releases the device or file.
    """

    fps: float
    size: tuple[int, int]

    def __iter__(self) -> Iterator[LiveFrame]: ...

    def close(self) -> None: ...

    def __enter__(self) -> "FrameSource": ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


class FileSource:
    """A video file played as if it were a camera.

    By default frames come out as fast as they can be decoded, which keeps tests deterministic.
    With ``realtime=True`` each frame waits until its time (``start + t``) before it is yielded,
    using ``clock`` and ``sleep`` (injectable for tests). With ``loop=True`` the file restarts at
    its end, and ``t`` keeps rising from the last value plus one frame; ``index`` keeps counting.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        realtime: bool = False,
        loop: bool = False,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.path = Path(path)
        info = probe(self.path)
        self.fps = float(info.fps)
        self.size = (info.width, info.height)
        self.realtime = realtime
        self.loop = loop
        self._clock = clock
        self._sleep = sleep
        self._reader = VideoReader(self.path)
        if len(self._reader) == 0:
            self._reader.close()
            raise LiveError(f"{self.path} has no frames to play")

    def __enter__(self) -> "FileSource":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._reader.close()

    def __iter__(self) -> Iterator[LiveFrame]:
        index = 0
        offset = 0.0  # added to each pass's times so that t keeps rising across loops
        start = self._clock()
        first_time = self._reader.index.time_of(0)
        last_t = -1.0 / self.fps  # so the first frame lands at t = 0
        while True:
            for n in range(len(self._reader)):
                frame = self._reader.read(n)
                t = offset + (frame.time - first_time)
                if self.realtime:
                    self._wait_until(start + t)
                last_t = t
                yield LiveFrame(index=index, t=t, image=frame.image)
                index += 1
            if not self.loop:
                return
            offset = last_t + 1.0 / self.fps

    def _wait_until(self, deadline: float) -> None:
        delay = deadline - self._clock()
        if delay > 0:
            self._sleep(delay)


def webcam_input(
    device: str,
    platform: str,
    *,
    fps: float = 30,
    size: tuple[int, int] | None = None,
) -> tuple[str, str, dict[str, str]]:
    """What PyAV needs to open a webcam on ``platform``: (file, format, options).

    Windows uses DirectShow, named by the device's name (``video=<name>``). macOS uses
    AVFoundation with the device index as given (e.g. "0"). Linux uses V4L2; a bare number
    becomes ``/dev/video<N>``, and anything else is used as the path. Raises ``LiveError`` for any
    other platform.
    """
    options = {"framerate": _format_fps(fps)}
    if size is not None:
        width, height = size
        options["video_size"] = f"{width}x{height}"

    if platform == "win32":
        return f"video={device}", "dshow", options
    if platform == "darwin":
        return device, "avfoundation", options
    if platform == "linux":
        file = f"/dev/video{device}" if device.isdigit() else device
        return file, "v4l2", options
    raise LiveError(
        f"webcam capture is not supported on platform {platform!r} "
        "(supported: Windows, macOS, Linux)"
    )


class WebcamSource:
    """A real camera, read through PyAV.

    A frame is read when the source is created, only so that ``size`` is known straight away.
    That frame is not yielded: it may be seconds old by the time iteration starts. Iteration
    starts from the next frame read, and ``t`` counts from that frame, so the first yielded frame
    has ``t`` of 0. A source can be iterated once.
    """

    def __init__(
        self,
        device: str,
        *,
        fps: float = 30,
        size: tuple[int, int] | None = None,
        platform: str = sys.platform,
    ) -> None:
        self.device = device
        self.fps = fps
        file, fmt, options = webcam_input(device, platform, fps=fps, size=size)
        try:
            self._container = av.open(file, format=fmt, options=options)
        except (av.error.FFmpegError, OSError) as e:
            raise LiveError(
                f"could not open webcam {device!r} ({file}): {e}. {_list_hint(platform)}"
            ) from e
        try:
            self._stream = self._container.streams.video[0]
            self._stream.thread_type = "AUTO"
            self._frames = self._container.decode(self._stream)
            first = self._next_av_frame()
        except (av.error.FFmpegError, IndexError) as e:
            self._container.close()
            raise LiveError(
                f"webcam {device!r} opened but has no usable video stream. {_list_hint(platform)}"
            ) from e
        if first is None:
            self._container.close()
            raise LiveError(f"webcam {device!r} opened but gave no frames. {_list_hint(platform)}")
        self.size = (first.width, first.height)

    def __enter__(self) -> "WebcamSource":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._container.close()

    def __iter__(self) -> Iterator[LiveFrame]:
        index = 0
        origin: float | None = None
        # The frame read in __init__ is stale by now, so the stream starts at the next frame read.
        frame: VideoFrame | None = self._next_av_frame()
        while frame is not None:
            now = time.monotonic()
            if origin is None:
                origin = now
            yield LiveFrame(
                index=index,
                t=now - origin,
                image=frame.to_ndarray(format="rgb24"),
            )
            index += 1
            frame = self._next_av_frame()

    def _next_av_frame(self) -> VideoFrame | None:
        try:
            return next(self._frames, None)
        except av.error.FFmpegError as e:
            raise LiveError(f"webcam {self.device!r} stopped delivering frames: {e}") from e


def _format_fps(fps: float) -> str:
    return str(int(fps)) if float(fps).is_integer() else str(fps)


def _list_hint(platform: str) -> str:
    if platform == "win32":
        return "List the cameras with: ffmpeg -list_devices true -f dshow -i dummy"
    if platform == "darwin":
        return 'List the cameras with: ffmpeg -f avfoundation -list_devices true -i ""'
    if platform == "linux":
        return "List the cameras with: v4l2-ctl --list-devices"
    return "Check that a camera is connected and that its device name is right."
