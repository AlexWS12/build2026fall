"""Live frame sinks: an in-memory one for tests and an MP4 file one."""

from pathlib import Path

import numpy as np
import pytest

from vibe.live.errors import LiveError
from vibe.live.sink import FileSink, NullSink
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
