"""Frame sources for live mode: file playback (paced and looped) and webcam device strings."""

import itertools
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import vibe.live.source as source_module
from vibe.live import FileSource, LiveFrame, WebcamSource, webcam_input
from vibe.live.errors import LiveError
from vibe.video import VideoReader

# What the live_clip fixture in conftest.py generates.
WIDTH, HEIGHT, FPS, FRAMES = 160, 120, 30, 30


class FakeClock:
    """A clock that only moves when the fake sleep advances it."""

    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_file_source_yields_every_frame_in_order(live_clip: Path) -> None:
    with FileSource(live_clip) as source:
        frames = list(source)
        assert source.size == (WIDTH, HEIGHT)
        assert source.fps == pytest.approx(FPS)

    assert len(frames) == FRAMES
    assert [f.index for f in frames] == list(range(FRAMES))
    for frame in frames:
        assert isinstance(frame, LiveFrame)
        assert frame.image.dtype == np.uint8
        assert frame.image.shape == (HEIGHT, WIDTH, 3)


def test_file_source_times_match_the_file(live_clip: Path) -> None:
    with VideoReader(live_clip) as reader, FileSource(live_clip) as source:
        file_times = [reader.index.time_of(i) - reader.index.time_of(0) for i in range(FRAMES)]
        times = [f.t for f in source]

    assert times == pytest.approx(file_times)
    assert times[0] == 0.0


def test_file_source_frames_match_the_decoder(live_clip: Path) -> None:
    with VideoReader(live_clip) as reader, FileSource(live_clip) as source:
        frames = list(source)
        decoded = [reader.read(i).image for i in range(FRAMES)]

    for frame, image in zip(frames, decoded, strict=True):
        np.testing.assert_array_equal(frame.image, image)


def test_loop_keeps_t_increasing_and_index_counting(live_clip: Path) -> None:
    total = int(FRAMES * 2.5)
    with FileSource(live_clip, loop=True) as source:
        frames = list(itertools.islice(source, total))

    assert [f.index for f in frames] == list(range(total))
    times = [f.t for f in frames]
    assert all(later > earlier for earlier, later in zip(times, times[1:], strict=False))
    # The restart continues one frame after the last one of the first pass.
    assert times[FRAMES] == pytest.approx(FRAMES / FPS)
    assert times[-1] == pytest.approx((total - 1) / FPS)


def test_unlooped_source_stops_at_the_end(live_clip: Path) -> None:
    with FileSource(live_clip, loop=False) as source:
        assert len(list(itertools.islice(source, FRAMES * 2))) == FRAMES


def test_realtime_waits_for_each_frame_time(live_clip: Path) -> None:
    clock = FakeClock()
    source = FileSource(live_clip, realtime=True, clock=clock, sleep=clock.sleep)
    with source:
        frames = list(source)

    assert len(frames) == FRAMES
    # The first frame is due at once; after that each frame waits for the gap to the next one.
    assert len(clock.sleeps) == FRAMES - 1
    gaps = np.diff([f.t for f in frames])
    assert clock.sleeps == pytest.approx(list(gaps))
    assert clock.now == pytest.approx(100.0 + frames[-1].t)


def test_realtime_does_not_sleep_when_already_late(live_clip: Path) -> None:
    clock = FakeClock()
    source = FileSource(live_clip, realtime=True, clock=clock, sleep=clock.sleep)
    with source:
        for _ in source:
            clock.now += 10.0  # the consumer is always far behind schedule
    assert clock.sleeps == []


def test_unpaced_source_never_sleeps(live_clip: Path) -> None:
    clock = FakeClock()
    with FileSource(live_clip, clock=clock, sleep=clock.sleep) as source:
        list(source)
    assert clock.sleeps == []


def test_file_source_rejects_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        FileSource(tmp_path / "missing.mp4")


def test_webcam_input_windows_uses_dshow() -> None:
    file, fmt, options = webcam_input("Integrated Camera", "win32")
    assert (file, fmt) == ("video=Integrated Camera", "dshow")
    assert options == {"framerate": "30"}


def test_webcam_input_macos_uses_avfoundation() -> None:
    assert webcam_input("0", "darwin") == ("0", "avfoundation", {"framerate": "30"})


def test_webcam_input_linux_maps_a_number_to_a_device_path() -> None:
    assert webcam_input("2", "linux") == ("/dev/video2", "v4l2", {"framerate": "30"})


def test_webcam_input_linux_keeps_a_path_as_given() -> None:
    assert webcam_input("/dev/video4", "linux") == ("/dev/video4", "v4l2", {"framerate": "30"})


def test_webcam_input_adds_video_size_when_given() -> None:
    _, _, options = webcam_input("0", "linux", fps=15, size=(640, 480))
    assert options == {"framerate": "15", "video_size": "640x480"}


def test_webcam_input_rejects_an_unknown_platform() -> None:
    with pytest.raises(LiveError, match="freebsd"):
        webcam_input("0", "freebsd")


@pytest.mark.skipif(
    not os.environ.get("VIBE_TEST_WEBCAM"),
    reason="set VIBE_TEST_WEBCAM to a camera's device name (or index on macOS/Linux)",
)
def test_real_webcam_reads_three_frames() -> None:
    with WebcamSource(os.environ["VIBE_TEST_WEBCAM"]) as source:
        frames = list(itertools.islice(source, 3))
    assert len(frames) == 3
    for frame in frames:
        assert frame.image.dtype == np.uint8
        assert frame.image.ndim == 3 and frame.image.shape[2] == 3


class FakeAvFrame:
    """Just enough of a PyAV video frame. Every pixel holds the frame's number."""

    width, height = 8, 6

    def __init__(self, number: int) -> None:
        self.number = number

    def to_ndarray(self, format: str) -> np.ndarray:
        return np.full((self.height, self.width, 3), self.number, dtype=np.uint8)


class FakePacket:
    """One packet holding one frame, decoded when asked."""

    size = 1

    def __init__(self, frame: FakeAvFrame) -> None:
        self._frame = frame

    def decode(self) -> list[FakeAvFrame]:
        return [self._frame]


EAGAIN = "EAGAIN"
"""In a fake camera's script: the read answers "try again", as AVFoundation does on macOS."""


class FakeAvContainer:
    """Demuxes the given frame numbers, one packet per ``demux`` call (as ``WebcamSource`` reads
    them). Each frame takes one frame time on the fake clock, as a camera would. ``EAGAIN`` in the
    script raises PyAV's BlockingIOError for that read and takes a millisecond."""

    def __init__(self, numbers: list[int | str], clock: FakeClock) -> None:
        self.streams = SimpleNamespace(video=[SimpleNamespace(thread_type=None)])
        self.closed = False
        self._numbers = iter(numbers)
        self._clock = clock

    def demux(self, stream):
        for number in self._numbers:
            if number == EAGAIN:
                self._clock.now += 0.001
                raise source_module.av.error.BlockingIOError(35, "Resource temporarily unavailable")
            self._clock.now += 1.0 / 30
            yield FakePacket(FakeAvFrame(int(number)))
            return

    def close(self) -> None:
        self.closed = True


def test_webcam_does_not_yield_the_frame_read_on_open_and_stamps_from_the_next(monkeypatch) -> None:
    clock = FakeClock()
    container = FakeAvContainer([0, 1, 2, 3], clock)
    monkeypatch.setattr(source_module.av, "open", lambda *args, **kwargs: container)
    monkeypatch.setattr(source_module, "time", SimpleNamespace(monotonic=clock, perf_counter=clock))

    source = WebcamSource("cam", platform="linux")
    assert source.size == (FakeAvFrame.width, FakeAvFrame.height)
    clock.now += 5.0  # the frame read on open is now seconds old

    frames = list(source)
    source.close()

    assert [f.index for f in frames] == [0, 1, 2]
    assert [int(f.image[0, 0, 0]) for f in frames] == [1, 2, 3]  # frame 0 was dropped
    assert frames[0].t == 0.0
    assert frames[1].t == pytest.approx(1.0 / 30)
    assert container.closed


def test_webcam_retries_when_the_camera_says_try_again(monkeypatch) -> None:
    # AVFoundation (macOS) answers EAGAIN while no frame is ready; that must not end the stream.
    clock = FakeClock()
    container = FakeAvContainer([0, EAGAIN, EAGAIN, 1, EAGAIN, 2], clock)
    monkeypatch.setattr(source_module.av, "open", lambda *args, **kwargs: container)
    monkeypatch.setattr(
        source_module,
        "time",
        SimpleNamespace(monotonic=clock, perf_counter=clock, sleep=clock.sleep),
    )

    with WebcamSource("0", platform="darwin") as source:
        frames = list(source)

    assert [int(f.image[0, 0, 0]) for f in frames] == [1, 2]
    assert len(clock.sleeps) == 3


def test_webcam_gives_up_on_a_camera_that_keeps_saying_try_again(monkeypatch) -> None:
    clock = FakeClock()
    script: list[int | str] = [0] + [EAGAIN] * 10_000
    container = FakeAvContainer(script, clock)
    monkeypatch.setattr(source_module.av, "open", lambda *args, **kwargs: container)
    monkeypatch.setattr(
        source_module,
        "time",
        SimpleNamespace(monotonic=clock, perf_counter=clock, sleep=clock.sleep),
    )

    with WebcamSource("0", platform="darwin") as source:
        with pytest.raises(LiveError, match="no frame for 5 s"):
            next(iter(source))


def test_webcam_times_rise_even_when_the_clock_does_not_move(monkeypatch) -> None:
    # On Windows the coarse clock can give two back-to-back frames the same reading; t must
    # still rise strictly, or the pipeline refuses the second frame.
    clock = FakeClock()
    container = FakeAvContainer([0, 1, 2, 3], clock)
    monkeypatch.setattr(source_module.av, "open", lambda *args, **kwargs: container)
    frozen = SimpleNamespace(perf_counter=lambda: 7.0, monotonic=lambda: 7.0, sleep=clock.sleep)
    monkeypatch.setattr(source_module, "time", frozen)

    with WebcamSource("cam", platform="linux") as source:
        times = [f.t for f in source]

    assert len(times) == 3
    assert all(later > earlier for earlier, later in zip(times, times[1:], strict=False))
