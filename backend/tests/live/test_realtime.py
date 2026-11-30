"""Tests for the real-time driver. They use synthetic frames, the colour stub detector, a
pass-through masker and in-memory sinks, so no video, model or GPU is needed.

No test asserts a duration. Each one checks counts and invariants, and the only waits are bounded
(the driver polls its queue, and the sources here are finite or stopped by an event).
"""

import threading
import time

import numpy as np
import pytest

from vibe.live.analyze import LiveAnalyzer
from vibe.live.pipeline import LivePipeline
from vibe.live.realtime import run_realtime
from vibe.live.sink import NullSink
from vibe.live.source import LiveFrame

WIDTH, HEIGHT, FPS = 64, 48, 30


def make_frame(index: int) -> LiveFrame:
    """A gray frame with a red square, so the colour stub has something to find sometimes."""
    image = np.full((HEIGHT, WIDTH, 3), 128, dtype=np.uint8)
    image[10:30, 10:30] = (255, 0, 0)
    return LiveFrame(index=index, t=index / FPS, image=image)


def make_frames(count: int) -> list[LiveFrame]:
    return [make_frame(i) for i in range(count)]


class ListSource:
    """A finite source over a list. With ``fail_after`` it raises once that many frames are out."""

    fps = float(FPS)
    size = (WIDTH, HEIGHT)

    def __init__(
        self,
        frames: list[LiveFrame],
        *,
        fail_after: int | None = None,
        error: BaseException | None = None,
    ) -> None:
        self._frames = frames
        self._fail_after = fail_after
        self._error = error if error is not None else RuntimeError("camera unplugged")
        self.closed = False

    def __iter__(self):
        for i, frame in enumerate(self._frames):
            if self._fail_after is not None and i == self._fail_after:
                raise self._error
            yield frame

    def close(self) -> None:
        self.closed = True


class EndlessSource:
    """Frames forever, for the stop test. The driver has to stop it."""

    fps = float(FPS)
    size = (WIDTH, HEIGHT)

    def __init__(self) -> None:
        self.closed = False

    def __iter__(self):
        index = 0
        while True:
            yield make_frame(index)
            index += 1

    def close(self) -> None:
        self.closed = True


class FailingSink(NullSink):
    """Writes normally until its ``fail_on``-th write, which raises."""

    def __init__(self, fail_on: int) -> None:
        super().__init__()
        self._fail_on = fail_on
        self.writes = 0

    def write(self, image: np.ndarray, t: float) -> None:
        self.writes += 1
        if self.writes == self._fail_on:
            raise OSError("disk full")
        super().write(image, t)


class SlowSink(NullSink):
    """Every write takes a few milliseconds, so the main thread falls behind the capture."""

    def write(self, image: np.ndarray, t: float) -> None:
        time.sleep(0.005)
        super().write(image, t)


class StopAfterSink(NullSink):
    """Sets ``stop`` once ``count`` frames have been written."""

    def __init__(self, stop: threading.Event, count: int) -> None:
        super().__init__()
        self._stop = stop
        self._count = count

    def write(self, image: np.ndarray, t: float) -> None:
        super().write(image, t)
        if len(self.frames) == self._count:
            self._stop.set()


def passthrough(image: np.ndarray, t: float, tracks) -> np.ndarray:
    return image


def make_pipeline(masker=passthrough, *, delay: float = 0.5) -> LivePipeline:
    return LivePipeline(masker, LiveAnalyzer.from_specs(["stub:color=red"]), delay=delay)


def strictly_increasing(values: list[float]) -> bool:
    return all(a < b for a, b in zip(values, values[1:], strict=False))


def capture_threads_alive() -> bool:
    return any(thread.name == "live-capture" for thread in threading.enumerate())


def test_a_fast_main_thread_gets_every_frame_once_in_order():
    frames = make_frames(40)
    source, sink = ListSource(frames), NullSink()
    metrics = run_realtime(source, make_pipeline(), sink, queue_size=100)

    assert [t for t, _ in sink.frames] == [f.t for f in frames]
    assert metrics.dropped == 0
    summary = metrics.summary()
    assert summary["frames_out"] == 40
    assert summary["latency"]["p50_ms"] is not None
    assert {"capture", "pipeline", "write"} <= set(summary["stages"])
    assert source.closed and sink.closed
    assert not capture_threads_alive()


def test_a_slow_main_thread_drops_the_oldest_frames_and_keeps_order():
    frames = make_frames(60)
    source, sink = ListSource(frames), SlowSink()
    metrics = run_realtime(source, make_pipeline(delay=0.01), sink, queue_size=2)

    assert metrics.dropped > 0
    assert metrics.dropped + metrics.summary()["frames_out"] == len(frames)
    assert len(sink.frames) == metrics.summary()["frames_out"]
    written = [t for t, _ in sink.frames]
    assert strictly_increasing(written)
    assert source.closed and sink.closed


def test_a_source_error_is_reraised_after_the_frames_before_it_are_written():
    frames = make_frames(10)
    source = ListSource(frames, fail_after=4, error=RuntimeError("camera unplugged"))
    sink = NullSink()

    with pytest.raises(RuntimeError, match="camera unplugged"):
        run_realtime(source, make_pipeline(), sink, queue_size=100)

    assert [t for t, _ in sink.frames] == [f.t for f in frames[:4]]
    assert source.closed and sink.closed
    assert not capture_threads_alive()


def test_a_sink_error_propagates_and_the_source_and_sink_are_closed():
    source = ListSource(make_frames(30))
    sink = FailingSink(fail_on=3)

    with pytest.raises(OSError, match="disk full"):
        run_realtime(source, make_pipeline(), sink)

    assert source.closed and sink.closed
    assert not capture_threads_alive()


def test_a_stop_event_ends_the_run_early_and_closes_everything():
    stop = threading.Event()
    source = EndlessSource()
    sink = StopAfterSink(stop, count=5)
    metrics = run_realtime(source, make_pipeline(), sink, stop=stop, queue_size=4)

    frames_out = metrics.summary()["frames_out"]
    assert 5 <= frames_out < 10_000  # the frames still held are flushed, so a little more than 5
    assert len(sink.frames) == frames_out
    assert strictly_increasing([t for t, _ in sink.frames])
    assert source.closed and sink.closed
    assert not capture_threads_alive()


def test_ctrl_c_in_the_main_thread_stops_as_a_stop_and_closes_everything():
    interrupted = []

    def masker(image, t, tracks):
        if t >= 0.3 and not interrupted:  # Ctrl+C happens once, not on every later call
            interrupted.append(t)
            raise KeyboardInterrupt
        return image

    source, sink = ListSource(make_frames(60)), NullSink()
    metrics = run_realtime(source, make_pipeline(masker, delay=0.1), sink, queue_size=8)

    assert metrics.summary()["frames_out"] < 60
    assert source.closed and sink.closed
    assert not capture_threads_alive()


def test_queue_size_must_be_at_least_one():
    with pytest.raises(ValueError, match="queue_size"):
        run_realtime(ListSource([]), make_pipeline(), NullSink(), queue_size=0)


class BlockingSource:
    """Two frames, then a read that blocks until ``close()`` releases it, like a webcam that
    stops answering. The 30 s wait is only a safety net so a broken test cannot hang forever."""

    fps = float(FPS)
    size = (WIDTH, HEIGHT)

    def __init__(self) -> None:
        self._release = threading.Event()
        self._index = 0
        self.closed = False

    def __iter__(self):
        return self

    def __next__(self) -> LiveFrame:
        if self._index < 2:
            frame = make_frame(self._index)
            self._index += 1
            return frame
        self._release.wait(timeout=30.0)
        raise StopIteration

    def close(self) -> None:
        self.closed = True
        self._release.set()


def test_a_capture_read_that_never_returns_does_not_hang_the_run(caplog):
    stop = threading.Event()
    timer = threading.Timer(0.2, stop.set)
    timer.start()
    source, sink = BlockingSource(), NullSink()
    try:
        metrics = run_realtime(source, make_pipeline(), sink, stop=stop, queue_size=8)
    finally:
        timer.cancel()

    assert metrics.summary()["frames_out"] == 2
    assert source.closed and sink.closed
    assert "still reading the source" in caplog.text
    # Closing the source released the read, so the thread ends soon after the run returns.
    deadline = time.monotonic() + 5.0
    while capture_threads_alive() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not capture_threads_alive()


def test_without_dropping_a_slow_main_thread_gets_every_frame_in_order():
    frames = make_frames(60)
    source, sink = ListSource(frames), SlowSink()
    metrics = run_realtime(
        source, make_pipeline(delay=0.01), sink, queue_size=2, drop_when_full=False
    )

    assert metrics.dropped == 0
    assert [t for t, _ in sink.frames] == [f.t for f in frames]
    assert metrics.summary()["frames_out"] == len(frames)
    assert source.closed and sink.closed
    assert not capture_threads_alive()


def test_a_stop_while_the_capture_thread_waits_on_a_full_queue_does_not_hang():
    stop = threading.Event()
    source = EndlessSource()
    sink = StopAfterSink(stop, count=5)
    result: dict[str, object] = {}

    def run() -> None:
        result["metrics"] = run_realtime(
            source,
            make_pipeline(),
            sink,
            stop=stop,
            queue_size=2,
            drop_when_full=False,
        )

    # The endless source fills the queue, so after the stop the capture thread waits for room
    # that never comes. The run must still end: the thread is joined with a bounded wait.
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(timeout=10.0)

    assert not worker.is_alive(), "run_realtime hung on a full queue after the stop"
    metrics = result["metrics"]
    assert metrics.dropped >= 1  # the frame the capture thread was holding was given up
    assert len(sink.frames) == metrics.summary()["frames_out"]
    assert strictly_increasing([t for t, _ in sink.frames])
    assert source.closed and sink.closed
    assert not capture_threads_alive()
