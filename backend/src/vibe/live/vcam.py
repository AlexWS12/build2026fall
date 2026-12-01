"""The virtual camera sink (F-54): the masked live feed, shown to other apps as a webcam.

``VirtualCamSink`` is a ``FrameSink`` that sends frames to a virtual camera device (OBS Virtual
Camera on Windows) so a video app can use the masked feed as its camera. ``write`` only stores the
newest frame and returns. A daemon sender thread (``live-vcam``) paces the camera at ``fps``.

The feed is ~``delay`` behind the live input, because frames arrive from the pipeline after its
delay buffer. Fail closed: the camera shows only frames that were passed to ``write``. Before the
first write, after ``stale_s`` seconds without a write, and while closing, it shows black.

pyvirtualcam is GPL-2.0 (D-029). It is imported only here, and only when the default camera is
opened, so the rest of the live layer never needs it. Nothing here touches the network: frames go
to the driver's shared memory.
"""

import logging
import statistics
import threading
import time
from collections import deque
from collections.abc import Callable
from types import TracebackType
from typing import Protocol

import numpy as np

from vibe.live.errors import LiveError
from vibe.live.sink import check_frame

logger = logging.getLogger(__name__)

THREAD_NAME = "live-vcam"
SEND_SAMPLES = 216_000
"""How many recent send durations the stats keep for the p50: 2 h at 30 fps (30 x 3600 x 2).
Each is one float, so the window is about 7 MB at most; older sends drop out of it."""

CLOSE_JOIN_MARGIN_S = 2.0
"""How long close waits for the sender beyond its black hold, before closing the camera anyway."""

DRIVER_HELP = (
    "the virtual camera driver was not found: install OBS Studio (26+), start and stop its "
    "Virtual Camera once, and make sure OBS's own virtual camera isn't running"
)


class CameraLike(Protocol):
    """The part of a virtual camera the sink uses. pyvirtualcam's ``Camera`` fits it."""

    @property
    def device(self) -> str: ...

    def send(self, frame: np.ndarray) -> None: ...

    def sleep_until_next_frame(self) -> None: ...

    def close(self) -> None: ...


def _open_camera(width: int, height: int, fps: float) -> CameraLike:
    """Open the default virtual camera. pyvirtualcam is imported here, not at module level."""
    try:
        import pyvirtualcam
    except ImportError as e:
        raise LiveError(
            "the virtual camera needs the vcam extra: run "
            "`uv sync --inexact --extra vcam` in backend/"
        ) from e
    try:
        return pyvirtualcam.Camera(width, height, fps, fmt=pyvirtualcam.PixelFormat.RGB)
    except RuntimeError as e:  # pyvirtualcam raises this when no backend can open a device
        raise LiveError(f"{DRIVER_HELP}. Original error: {e}") from e


class VirtualCamSink:
    """Sends live frames to a virtual camera. ``write`` never waits on the camera.

    ``size`` is (width, height) and every frame must match it. ``fps`` is the camera's rate.
    ``stale_s`` is how long without a write before the camera shows black. ``close_black_s`` is how
    long ``close`` shows black before closing the camera. ``clock`` times writes for staleness;
    pacing and the close hold use the real monotonic clock.
    """

    def __init__(
        self,
        *,
        fps: float,
        size: tuple[int, int],
        stale_s: float = 2.0,
        close_black_s: float = 0.5,
        camera_factory: Callable[[int, int, float], CameraLike] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if fps <= 0:
            raise LiveError(f"the virtual camera frame rate must be positive, got {fps}")
        width, height = size
        if width <= 0 or height <= 0 or width % 2 or height % 2:
            raise LiveError(
                "the virtual camera size must be positive and even in both directions, got "
                f"{width}x{height}"
            )
        if stale_s < 0 or close_black_s < 0:
            raise LiveError("the virtual camera timeouts must not be negative")
        self._size = (width, height)
        self._stale_s = stale_s
        self._close_black_s = close_black_s
        self._clock = clock
        self._black = np.zeros((height, width, 3), dtype=np.uint8)

        self._lock = threading.Lock()
        self._latest: np.ndarray | None = None
        self._latest_seq = 0
        self._latest_at = 0.0
        self._seq = 0
        self._last_sent_seq: int | None = None
        self._sent = 0
        self._repeats = 0
        self._stale_black = 0
        self._send_s: deque[float] = deque(maxlen=SEND_SAMPLES)
        self._error: Exception | None = None
        self._closing = False
        self._closed = False

        factory = camera_factory or _open_camera
        self._camera = factory(width, height, fps)
        self._thread = threading.Thread(target=self._run, name=THREAD_NAME, daemon=True)
        self._thread.start()

    def __enter__(self) -> "VirtualCamSink":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    @property
    def device(self) -> str:
        """The camera's device name, e.g. "OBS Virtual Camera"."""
        return self._camera.device

    @property
    def stats(self) -> dict:
        """Counts of sent frames: ``sent``, ``repeats`` (a frame sent again), ``stale_black``
        (black sent because no write came for ``stale_s``), and ``send_p50_ms`` (None before the
        first send). The p50 covers the last ``SEND_SAMPLES`` sends: the last 2 h at 30 fps, or
        less time at a higher rate."""
        with self._lock:
            samples = list(self._send_s)
            return {
                "sent": self._sent,
                "repeats": self._repeats,
                "stale_black": self._stale_black,
                "send_p50_ms": statistics.median(samples) * 1000 if samples else None,
            }

    def write(self, image: np.ndarray, t: float) -> None:
        """Store ``image`` as the newest frame. Returns at once. ``t`` is not used for pacing:
        the camera shows the frame at its own rate."""
        with self._lock:
            self._check_usable()
        check_frame(image, self._size)
        frame = np.array(image, copy=True)
        with self._lock:
            self._check_usable()
            self._seq += 1
            self._latest = frame
            self._latest_seq = self._seq
            self._latest_at = self._clock()

    def close(self) -> None:
        """Show black for ``close_black_s``, stop the sender and close the camera. Safe to call
        twice. Raises ``LiveError`` if the sender had stopped with an error, or the camera failed
        to close; the camera is closed either way."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._closing = True
        self._thread.join(self._close_black_s + CLOSE_JOIN_MARGIN_S)
        if self._thread.is_alive():
            logger.warning("the virtual camera sender did not stop in time; closing the camera")
        try:
            self._camera.close()
        except Exception as e:
            raise LiveError(f"closing the virtual camera failed: {e}") from e
        with self._lock:
            error = self._error
        if error is not None:
            raise LiveError(f"the virtual camera stopped: {error}") from error

    def _check_usable(self) -> None:
        """Raise if the sink is closed or the sender has stopped. Call with the lock held."""
        if self._closed:
            raise LiveError("write after close: the virtual camera is already closed")
        if self._error is not None:
            raise LiveError(f"the virtual camera stopped: {self._error}") from self._error

    def _pick(self) -> tuple[np.ndarray, int | None, bool]:
        """Choose the frame to show: (frame, seq, stale). ``seq`` is None for black."""
        with self._lock:
            if self._latest is None:
                return self._black, None, False
            if self._clock() - self._latest_at > self._stale_s:
                return self._black, None, True
            return self._latest, self._latest_seq, False

    def _record(self, seq: int | None, stale: bool, duration: float) -> None:
        with self._lock:
            self._sent += 1
            self._send_s.append(duration)
            if stale:
                self._stale_black += 1
            if seq is not None:
                if seq == self._last_sent_seq:
                    self._repeats += 1
                self._last_sent_seq = seq

    def _run(self) -> None:
        try:
            self._send_loop()
        except Exception as e:  # stored; the next write or close raises it
            with self._lock:
                self._error = e

    def _send_loop(self) -> None:
        hold_until: float | None = None
        while True:
            with self._lock:
                closing = self._closing
            if closing:
                if hold_until is None:
                    hold_until = time.monotonic() + self._close_black_s
                if time.monotonic() >= hold_until:
                    return
                frame, seq, stale = self._black, None, False
            else:
                frame, seq, stale = self._pick()
            start = time.perf_counter()
            self._camera.send(frame)
            self._record(seq, stale, time.perf_counter() - start)
            self._camera.sleep_until_next_frame()
