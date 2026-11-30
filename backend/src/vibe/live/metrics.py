"""Wall-clock timings for a live run: how long each stage took, and how late each output frame was.

The numbers are only as good as the run that made them. ``summary`` reports what was recorded and
nothing else, so a benchmark prints it with the hardware it ran on (CLAUDE.md, "Honesty").
"""

import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import numpy as np

SAMPLE_LIMIT = 100_000
"""Most recent samples kept per stage and for latency, so memory stays bounded on a long run. At
30 fps that is about an hour of frames. ``count`` and the frame totals cover the whole run; the
percentiles and ``max_ms`` cover the kept samples."""


def _percentiles(samples: deque[float]) -> dict[str, float | None]:
    """p50, p95 and max of ``samples`` in ms, or None for each when there are none."""
    if not samples:
        return {"p50_ms": None, "p95_ms": None, "max_ms": None}
    values = np.fromiter(samples, dtype=np.float64, count=len(samples))
    p50, p95 = np.percentile(values, [50, 95])
    return {"p50_ms": float(p50), "p95_ms": float(p95), "max_ms": float(values.max())}


class LiveMetrics:
    """Wall-clock timings per stage for a live run (F-53).

    ``time(stage)`` records how long one call of a stage took, in ms. ``frame_out`` records the
    end-to-end latency of one output frame, from capture to leaving the driver. Frames that leave
    only when the stream ends (``flushed=True``) count in the latency and the totals, but not in
    the output rate: the end-of-stream flush writes many frames at once, which would inflate it.
    ``dropped`` counts frames the driver dropped to keep up; use ``record_dropped`` to add to it,
    since the capture thread and the main thread both touch metrics. Recording is thread-safe.

    ``clock`` is read at the start and end of each timed call and at each ``frame_out``.
    """

    def __init__(
        self,
        clock: Callable[[], float] = time.perf_counter,
        *,
        sample_limit: int = SAMPLE_LIMIT,
    ) -> None:
        if sample_limit < 1:
            raise ValueError(f"sample_limit must be at least 1, got {sample_limit}")
        self._clock = clock
        self._sample_limit = sample_limit
        self._lock = threading.Lock()
        self._stage_samples: dict[str, deque[float]] = {}
        self._stage_counts: dict[str, int] = {}
        self._latency: deque[float] = deque(maxlen=sample_limit)
        self._frames_out = 0
        self._flushed = 0
        self._paced_out = 0
        """Output frames that left during the stream, not in the end-of-stream flush."""
        self._first_out: float | None = None
        self._last_out: float | None = None
        self._dropped = 0

    @contextmanager
    def time(self, stage: str) -> Iterator[None]:
        """Time the block and record it under ``stage``. Calls that raise are timed too."""
        start = self._clock()
        try:
            yield
        finally:
            self._record_stage(stage, (self._clock() - start) * 1000.0)

    def _record_stage(self, stage: str, ms: float) -> None:
        with self._lock:
            samples = self._stage_samples.get(stage)
            if samples is None:
                samples = deque(maxlen=self._sample_limit)
                self._stage_samples[stage] = samples
                self._stage_counts[stage] = 0
            samples.append(ms)
            self._stage_counts[stage] += 1

    def frame_out(self, latency_s: float, *, flushed: bool = False) -> None:
        """One output frame left the driver, ``latency_s`` seconds after it was captured.

        ``flushed`` marks a frame that left in the end-of-stream flush. It counts toward latency
        and ``frames_out``, but not toward the output rate, which is measured on the frames paced
        by the stream."""
        now = self._clock()
        with self._lock:
            self._latency.append(latency_s * 1000.0)
            self._frames_out += 1
            if flushed:
                self._flushed += 1
                return
            self._paced_out += 1
            if self._first_out is None:
                self._first_out = now
            self._last_out = now

    def record_dropped(self, count: int = 1) -> None:
        """Count ``count`` frames the driver dropped."""
        with self._lock:
            self._dropped += count

    @property
    def dropped(self) -> int:
        """Frames the driver dropped so far."""
        with self._lock:
            return self._dropped

    def summary(self) -> dict[str, Any]:
        """Everything recorded so far, as plain numbers.

        ``count`` in each stage is the number of calls, and the percentiles are over the most
        recent samples. ``frames_out`` counts every output frame, and ``flushed`` the ones that
        left in the end-of-stream flush. ``wall_s`` spans the first to the last paced (not
        flushed) ``frame_out``, and ``output_fps`` is the rate over those gaps:
        ``(paced - 1) / wall_s``, since N frames make N - 1 gaps. Both are None when that span is
        zero or there are no paced frames. Missing numbers are None.
        """
        with self._lock:
            stages = {
                name: {"count": self._stage_counts[name], **_percentiles(samples)}
                for name, samples in self._stage_samples.items()
            }
            frames_out = self._frames_out
            flushed = self._flushed
            paced = self._paced_out
            first, last = self._first_out, self._last_out
            dropped = self._dropped
            latency = _percentiles(self._latency)
        if first is None or last is None or last <= first:
            wall_s = None
            output_fps = None
        else:
            wall_s = last - first
            output_fps = (paced - 1) / wall_s
        return {
            "stages": stages,
            "latency": {key: latency[key] for key in ("p50_ms", "p95_ms", "max_ms")},
            "frames_out": frames_out,
            "flushed": flushed,
            "dropped": dropped,
            "output_fps": output_fps,
            "wall_s": wall_s,
        }
