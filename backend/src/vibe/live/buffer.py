"""A delay buffer for live frames: raw frames wait ``delay`` seconds of stream time to leave.

Holding frames back is what lets the live path look ahead. By the time frame ``t`` leaves the
buffer, the analysis has seen frames up to about ``t + delay``, so a person detected late can still
be masked from their first visible frame. Time here is the stream time of the frames
(``LiveFrame.t``), not the wall clock, so the buffer has no threads and no clock of its own.
"""

import math
from collections import deque

from vibe.live.errors import LiveError
from vibe.live.source import LiveFrame


class DelayBuffer:
    """Holds raw frames for ``delay`` seconds of stream time before they may leave (F-53, D2).

    ``push`` adds a frame and returns every held frame whose ``t`` is at most ``frame.t - delay``,
    oldest first. ``drain`` returns whatever is left at the end of the stream. Frames must arrive
    with strictly increasing ``t``. They leave in the order they arrived, and each leaves exactly
    once.

    ``max_frames`` is a memory guard, not part of the normal path. If more frames than that are
    held, the oldest are released early (they come back from ``push`` like any other release) and
    ``early_releases`` counts them. An early frame had less lookahead than ``delay``, so the
    pipeline should treat it as unsure.
    """

    def __init__(self, delay: float, max_frames: int | None = None) -> None:
        if not delay > 0:
            raise ValueError(f"delay must be greater than 0 seconds, got {delay}")
        if max_frames is not None and max_frames < 1:
            raise ValueError(f"max_frames must be at least 1 when given, got {max_frames}")
        self.delay = delay
        self.max_frames = max_frames
        self.early_releases = 0
        self._held: deque[LiveFrame] = deque()
        self._newest_t: float | None = None

    @property
    def newest_t(self) -> float | None:
        """The stream time of the newest frame pushed so far, or None before any push."""
        return self._newest_t

    def __len__(self) -> int:
        return len(self._held)

    def push(self, frame: LiveFrame) -> list[LiveFrame]:
        """Hold ``frame`` and return the frames that are now due to leave, oldest first."""
        if not math.isfinite(frame.t):
            raise LiveError(
                f"frame {frame.index} has a stream time of {frame.t}, which is not finite"
            )
        if self._newest_t is not None and not frame.t > self._newest_t:
            raise LiveError(
                f"frame {frame.index} has t={frame.t}, which is not after the newest frame's "
                f"t={self._newest_t}; frames must arrive in increasing stream time"
            )
        self._held.append(frame)
        self._newest_t = frame.t

        released: list[LiveFrame] = []
        threshold = frame.t - self.delay
        while self._held and self._held[0].t <= threshold:
            released.append(self._held.popleft())
        if self.max_frames is not None:
            while len(self._held) > self.max_frames:
                released.append(self._held.popleft())
                self.early_releases += 1
        return released

    def drain(self) -> list[LiveFrame]:
        """End of stream: return every frame still held, oldest first, and empty the buffer."""
        released = list(self._held)
        self._held.clear()
        return released
