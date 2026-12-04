"""Live frame sinks: an in-memory one for tests and an MP4 file one."""

from pathlib import Path

import numpy as np
import pytest

from vibe.live.errors import LiveError
from vibe.live.sink import FileSink, NullSink, TeeSink
from vibe.video import VideoReader, probe

WIDTH, HEIGHT = 160, 120
FPS = 30


def gradient(shift: int) -> np.ndarray:
    """A moving gradient: each frame is the last one shifted by a few pixels."""
    x = np.arange(WIDTH, dtype=np.int32)[None, :] + shift
    y = np.arange(HEIGHT, dtype=np.int32)[:, None]
    red = (x * 255 // (WIDTH + 40)) % 256
    green = np.broadcast_to(y * 255 // HEIGHT, (HEIGHT, WIDTH))
    blue = np.full((HEIGHT, WIDTH), 128, dtype=np.int32)
    return np.stack([np.broadcast_to(red, (HEIGHT, WIDTH)), green, blue], axis=2).astype(np.uint8)


def test_null_sink_records_copies_and_closes() -> None:
    sink = NullSink()
    image = gradient(0)
    sink.write(image, 0.0)
    image[:] = 0  # reusing the caller's buffer must not change what was recorded
    sink.write(gradient(1), 0.5)
    sink.close()

    assert sink.closed
    assert [t for t, _ in sink.frames] == [0.0, 0.5]
    assert np.array_equal(sink.frames[0][1], gradient(0))
    assert np.array_equal(sink.frames[1][1], gradient(1))


def test_null_sink_refuses_writes_after_close() -> None:
    sink = NullSink()
    sink.close()
    with pytest.raises(LiveError):
        sink.write(gradient(0), 0.0)


def test_file_sink_writes_every_frame_at_its_time(tmp_path: Path) -> None:
    path = tmp_path / "out.mp4"
    count = 30
    with FileSink(path, fps=FPS, size=(WIDTH, HEIGHT)) as sink:
        for n in range(count):
            sink.write(gradient(n * 2), n / FPS)

    info = probe(path)
    assert (info.width, info.height) == (WIDTH, HEIGHT)
    with VideoReader(path) as reader:
        assert len(reader) == count
        start = reader.index.time_of(0)
        times = [reader.index.time_of(i) - start for i in range(count)]
    for n, t in enumerate(times):
        assert t == pytest.approx(n / FPS, abs=1 / FPS)


def test_file_sink_keeps_the_timing_of_dropped_frames(tmp_path: Path) -> None:
    path = tmp_path / "gap.mp4"
    # Frames 3 to 5 were dropped, so the stream jumps from frame 2 to frame 6.
    kept = [0, 1, 2, 6, 7, 8]
    with FileSink(path, fps=FPS, size=(WIDTH, HEIGHT)) as sink:
        for n in kept:
            sink.write(gradient(n), n / FPS)

    with VideoReader(path) as reader:
        assert len(reader) == len(kept)
        start = reader.index.time_of(0)
        times = [reader.index.time_of(i) - start for i in range(len(kept))]
    for got, n in zip(times, kept, strict=True):
        assert got == pytest.approx(n / FPS, abs=1 / FPS)


def test_file_sink_rejects_a_frame_of_the_wrong_size(tmp_path: Path) -> None:
    with FileSink(tmp_path / "out.mp4", fps=FPS, size=(WIDTH, HEIGHT)) as sink:
        with pytest.raises(LiveError, match="120x160x3"):
            sink.write(np.zeros((HEIGHT, WIDTH + 2, 3), dtype=np.uint8), 0.0)
        with pytest.raises(LiveError, match="dtype"):
            sink.write(np.zeros((HEIGHT, WIDTH, 3), dtype=np.float32), 0.0)


def test_file_sink_refuses_writes_after_close(tmp_path: Path) -> None:
    sink = FileSink(tmp_path / "out.mp4", fps=FPS, size=(WIDTH, HEIGHT))
    sink.write(gradient(0), 0.0)
    sink.close()
    with pytest.raises(LiveError, match="after close"):
        sink.write(gradient(1), 1 / FPS)


def test_file_sink_close_twice_is_fine(tmp_path: Path) -> None:
    sink = FileSink(tmp_path / "out.mp4", fps=FPS, size=(WIDTH, HEIGHT))
    sink.write(gradient(0), 0.0)
    sink.close()
    sink.close()
    assert probe(tmp_path / "out.mp4").width == WIDTH


def test_file_sink_rejects_odd_sizes(tmp_path: Path) -> None:
    with pytest.raises(LiveError, match="even"):
        FileSink(tmp_path / "out.mp4", fps=FPS, size=(161, 120))


class ClosingFailsSink(NullSink):
    """A sink whose close marks it closed, then raises."""

    def __init__(self, message: str) -> None:
        super().__init__()
        self.message = message

    def close(self) -> None:
        super().close()
        raise RuntimeError(self.message)


class WritingFailsSink(NullSink):
    """A sink whose write always raises."""

    def write(self, image: np.ndarray, t: float) -> None:
        raise LiveError("disk full")


def test_tee_sink_writes_every_frame_to_every_sink_in_order() -> None:
    first, second = NullSink(), NullSink()
    tee = TeeSink(first, second)
    assert tee.sinks == (first, second)
    for n, t in enumerate([0.0, 0.5, 1.0]):
        tee.write(gradient(n), t)
    tee.close()

    assert [t for t, _ in first.frames] == [0.0, 0.5, 1.0]
    assert [t for t, _ in second.frames] == [0.0, 0.5, 1.0]
    for n in range(3):
        assert np.array_equal(first.frames[n][1], gradient(n))
        assert np.array_equal(second.frames[n][1], gradient(n))


def test_tee_sink_close_closes_every_sink() -> None:
    sinks = [NullSink(), NullSink()]
    TeeSink(*sinks).close()
    assert all(sink.closed for sink in sinks)


def test_tee_sink_close_still_closes_the_rest_and_reraises_the_first_error() -> None:
    first = ClosingFailsSink("first")
    second = ClosingFailsSink("second")
    last = NullSink()
    tee = TeeSink(first, second, last)
    with pytest.raises(RuntimeError, match="^first$"):
        tee.close()
    assert first.closed and second.closed and last.closed


def test_tee_sink_write_error_propagates() -> None:
    tee = TeeSink(NullSink(), WritingFailsSink())
    with pytest.raises(LiveError, match="disk full"):
        tee.write(gradient(0), 0.0)


def test_tee_sink_needs_at_least_one_sink() -> None:
    with pytest.raises(LiveError, match="at least one"):
        TeeSink()


def test_tee_sink_close_twice_is_fine() -> None:
    sink = NullSink()
    tee = TeeSink(sink)
    tee.close()
    tee.close()
    assert sink.closed


def test_tee_sink_closes_on_exit_and_writes_a_file_and_memory_together(tmp_path: Path) -> None:
    path = tmp_path / "both.mp4"
    memory = NullSink()
    count = 10
    with TeeSink(FileSink(path, fps=FPS, size=(WIDTH, HEIGHT)), memory) as tee:
        for n in range(count):
            tee.write(gradient(n * 2), n / FPS)

    assert memory.closed
    assert len(memory.frames) == count
    with VideoReader(path) as reader:
        assert len(reader) == count
