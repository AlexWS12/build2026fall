"""The real-time driver: a capture thread reads the source, the main thread runs the pipeline.

``run_realtime`` is the loop a live run uses. One capture thread iterates the source and puts
``(frame, captured_at)`` into a bounded queue. The main thread takes frames from the queue, pushes
them through the ``LivePipeline``, and writes each frame that leaves it to the sink.

The driver never falls further behind than the queue. By default, when the queue is full, the
oldest queued frame is dropped and counted in ``LiveMetrics.dropped``. Order is kept, so the
pipeline still sees increasing stream time. An offline file (not played in real time) passes
``drop_when_full=False`` instead: the capture thread waits for room, so nothing is dropped and
memory stays at ``queue_size`` frames.

Detection runs inline on the main thread, inside ``pipeline.push``. A slow detector therefore
slows the main thread and makes the driver drop frames. Moving detection to its own thread is a
follow-up.
"""

import logging
import queue
import threading
import time
from collections.abc import Callable
from typing import Any

from vibe.live.metrics import LiveMetrics
from vibe.live.pipeline import LivePipeline, OutputFrame
from vibe.live.sink import FrameSink
from vibe.live.source import FrameSource

logger = logging.getLogger(__name__)

QUEUE_POLL_S = 0.05
"""How often the main thread wakes up while waiting for a frame, to check ``stop``."""

CAPTURE_JOIN_TIMEOUT_S = 2.0
"""How long the run waits for the capture thread to finish after ``halt``. A read that blocks
(a camera that stops answering) can keep it longer; the run then goes on, closes the source (which
should unblock the read) and logs a warning. The thread is a daemon, so it cannot keep the process
alive."""

_END = object()
"""Put on the queue once by the capture thread after its last frame or its error."""


class _Capture:
    """The capture thread. It reads the source and puts frames on the queue.

    With ``drop_when_full`` it never waits on the queue. Otherwise it waits for room, but gives up
    as soon as ``halt`` is set, so a stop cannot deadlock on a full queue."""

    def __init__(
        self,
        source: FrameSource,
        out: "queue.Queue[Any]",
        metrics: LiveMetrics,
        clock: Callable[[], float],
        *,
        drop_when_full: bool = True,
    ) -> None:
        self._source = source
        self._queue = out
        self._metrics = metrics
        self._clock = clock
        self._drop_when_full = drop_when_full
        self._halt = threading.Event()
        self._thread = threading.Thread(target=self._run, name="live-capture", daemon=True)
        self.error: BaseException | None = None
        """The exception the source raised, if any. Read it after ``join``."""

    def start(self) -> None:
        self._thread.start()

    def halt(self) -> None:
        """Ask the thread to stop after the frame it is reading now."""
        self._halt.set()

    def join(self, timeout: float | None = None) -> None:
        """Wait up to ``timeout`` seconds (forever if None) for the thread to finish. It only
        blocks on the source, never on the queue."""
        self._thread.join(timeout)

    def is_alive(self) -> bool:
        """True while the thread is still running, e.g. stuck in a read after ``join`` timed out."""
        return self._thread.is_alive()

    def _run(self) -> None:
        try:
            iterator = iter(self._source)
            while not self._halt.is_set():
                with self._metrics.time("capture"):
                    try:
                        frame = next(iterator)
                    except StopIteration:
                        break
                self._put((frame, self._clock()))
        except BaseException as exc:  # stored and re-raised by the main thread
            self.error = exc
        finally:
            self._put(_END)

    def _put(self, item: Any) -> None:
        """Put ``item`` on the queue. If the queue is full, either drop its oldest item to make
        room, or (``drop_when_full`` off) wait for room, checking ``halt`` between short waits. A
        frame given up on because of a halt is counted as dropped."""
        if not self._drop_when_full:
            while not self._halt.is_set():
                try:
                    self._queue.put(item, timeout=QUEUE_POLL_S)
                    return
                except queue.Full:
                    continue
            if item is not _END:
                self._metrics.record_dropped()
            return
        while True:
            try:
                self._queue.put_nowait(item)
                return
            except queue.Full:
                try:
                    dropped = self._queue.get_nowait()
                except queue.Empty:  # the main thread took one first; try again
                    continue
                if dropped is not _END:
                    self._metrics.record_dropped()


def run_realtime(
    source: FrameSource,
    pipeline: LivePipeline,
    sink: FrameSink,
    *,
    metrics: LiveMetrics | None = None,
    queue_size: int = 8,
    stop: threading.Event | None = None,
    clock: Callable[[], float] = time.monotonic,
    drop_when_full: bool = True,
    between_frames: Callable[[], None] | None = None,
) -> LiveMetrics:
    """Run ``source`` through ``pipeline`` into ``sink`` in real time, and return the metrics.

    The run ends when the source is exhausted, when ``stop`` is set, or on Ctrl+C (KeyboardInterrupt
    in the main thread). Each of those flushes the pipeline, so every frame still held is written,
    then closes the sink and the source. Ctrl+C returns normally, as a stop. The capture thread
    gets ``CAPTURE_JOIN_TIMEOUT_S`` to finish before the source is closed, so a read that blocks
    forever cannot hang the run.

    If the source raises, the frames it produced before the error are still written, then the
    sink and source are closed and the error is re-raised. An error from the sink or the
    pipeline is re-raised after the sink and source are closed; the pipeline is not flushed then,
    since the sink is no longer usable.

    ``queue_size`` is how many captured frames may wait for the main thread. ``clock`` times the
    capture of each frame (``captured_at``); it is not the same as the metrics clock.

    ``drop_when_full`` chooses what a full queue does: True (live input) drops the oldest frame;
    False (an offline file) makes the capture thread wait, so nothing is dropped. A stop or an
    error still ends the run, since the waiting thread gives up within ``QUEUE_POLL_S``.

    ``between_frames``, if given, is called on the main thread before each frame is pushed: the
    one point where the pipeline holds no half-handled frame (F-55 swaps rules in there). If it
    raises, the error is logged and the run goes on with whatever it left in place.
    """
    if queue_size < 1:
        raise ValueError(f"queue_size must be at least 1, got {queue_size}")
    metrics = metrics if metrics is not None else LiveMetrics()
    frames: queue.Queue[Any] = queue.Queue(queue_size)
    capture = _Capture(source, frames, metrics, clock, drop_when_full=drop_when_full)
    captured_at: dict[int, float] = {}

    capture.start()
    try:
        try:
            _pump(frames, pipeline, sink, metrics, clock, captured_at, stop, between_frames)
        except KeyboardInterrupt:
            logger.info("live run interrupted; flushing the pipeline and stopping")
        _finish(pipeline, sink, metrics, clock, captured_at)
    finally:
        capture.halt()
        capture.join(CAPTURE_JOIN_TIMEOUT_S)
        if capture.is_alive():
            logger.warning(
                "the capture thread is still reading the source %s s after the stop; closing the "
                "source to unblock it",
                CAPTURE_JOIN_TIMEOUT_S,
            )
        _count_leftovers(frames, metrics)
        try:
            sink.close()
        finally:
            source.close()

    if capture.error is not None:
        raise capture.error
    return metrics


def _pump(
    frames: "queue.Queue[Any]",
    pipeline: LivePipeline,
    sink: FrameSink,
    metrics: LiveMetrics,
    clock: Callable[[], float],
    captured_at: dict[int, float],
    stop: threading.Event | None,
    between_frames: Callable[[], None] | None = None,
) -> None:
    """Push frames through the pipeline until the source ends or ``stop`` is set."""
    while stop is None or not stop.is_set():
        try:
            item = frames.get(timeout=QUEUE_POLL_S)
        except queue.Empty:
            continue
        if item is _END:
            return
        frame, taken_at = item
        captured_at[frame.index] = taken_at
        if between_frames is not None:
            try:
                between_frames()
            except Exception:
                logger.exception("the between-frames hook failed; the run goes on")
        with metrics.time("pipeline"):
            outs = pipeline.push(frame)
        _write(outs, sink, metrics, clock, captured_at)


def _finish(
    pipeline: LivePipeline,
    sink: FrameSink,
    metrics: LiveMetrics,
    clock: Callable[[], float],
    captured_at: dict[int, float],
) -> None:
    """End of stream: write every frame the pipeline still holds."""
    with metrics.time("pipeline"):
        outs = pipeline.finish()
    _write(outs, sink, metrics, clock, captured_at, flushed=True)


def _write(
    outs: list[OutputFrame],
    sink: FrameSink,
    metrics: LiveMetrics,
    clock: Callable[[], float],
    captured_at: dict[int, float],
    *,
    flushed: bool = False,
) -> None:
    """Write each frame to the sink and record its latency. ``flushed`` marks frames that left
    in the end-of-stream flush (see ``LiveMetrics.frame_out``)."""
    for out in outs:
        with metrics.time("write"):
            sink.write(out.image, out.t)
        taken_at = captured_at.pop(out.index, None)
        if taken_at is not None:
            metrics.frame_out(clock() - taken_at, flushed=flushed)


def _count_leftovers(frames: "queue.Queue[Any]", metrics: LiveMetrics) -> None:
    """Frames still queued when the run stopped early were never pushed. Count them as dropped."""
    while True:
        try:
            item = frames.get_nowait()
        except queue.Empty:
            return
        if item is not _END:
            metrics.record_dropped()
