"""The virtual camera sink (F-54), tested with a fake camera. No real device is opened."""

import sys
import threading
import time
from collections.abc import Callable, Iterator
from types import SimpleNamespace

import numpy as np
import pytest

from vibe.live import vcam
from vibe.live.errors import LiveError
from vibe.live.vcam import THREAD_NAME, VirtualCamSink

WIDTH, HEIGHT = 16, 12
FPS = 30.0
WAIT_S = 2.0
CLOSE_BLACK_S = 0.05


class FakeCamera:
    """Records a copy of every frame sent, with the time it was sent."""

    def __init__(
        self, width: int, height: int, fps: float, *, fail_after: int | None = None
    ) -> None:
        self.width, self.height, self.fps = width, height, fps
        self.fail_after = fail_after
        self.sent: list[tuple[float, np.ndarray]] = []
        self.closed = False
        self.close_calls = 0

    @property
    def device(self) -> str:
        return "OBS Virtual Camera"

    def send(self, frame: np.ndarray) -> None:
        if self.fail_after is not None and len(self.sent) >= self.fail_after:
            raise RuntimeError("boom")
        self.sent.append((time.monotonic(), frame.copy()))

    def sleep_until_next_frame(self) -> None:
        time.sleep(0.002)

    def close(self) -> None:
        self.close_calls += 1
        self.closed = True


def frame(value: int) -> np.ndarray:
    return np.full((HEIGHT, WIDTH, 3), value, dtype=np.uint8)


def is_black(image: np.ndarray) -> bool:
    return not image.any()


def wait_for(predicate: Callable[[], bool], timeout: float = WAIT_S) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            pytest.fail("timed out waiting for the condition")
        time.sleep(0.002)


def sent_frames(camera: FakeCamera) -> list[np.ndarray]:
    return [image for _, image in list(camera.sent)]


@pytest.fixture
def make_sink() -> Iterator[Callable[..., tuple[VirtualCamSink, FakeCamera]]]:
    """Builds sinks around a FakeCamera and closes them all at teardown."""
    created: list[VirtualCamSink] = []

    def build(
        *, fail_after: int | None = None, **kwargs: object
    ) -> tuple[VirtualCamSink, FakeCamera]:
        cameras: list[FakeCamera] = []

        def factory(width: int, height: int, fps: float) -> FakeCamera:
            camera = FakeCamera(width, height, fps, fail_after=fail_after)
            cameras.append(camera)
            return camera

        kwargs.setdefault("close_black_s", CLOSE_BLACK_S)
        sink = VirtualCamSink(fps=FPS, size=(WIDTH, HEIGHT), camera_factory=factory, **kwargs)
        created.append(sink)
        return sink, cameras[0]

    yield build
    for sink in created:
        try:
            sink.close()
        except LiveError:
            pass
    wait_for(lambda: not any(t.name == THREAD_NAME for t in threading.enumerate()))


def test_black_before_the_first_write(make_sink) -> None:
    sink, camera = make_sink()
    wait_for(lambda: len(camera.sent) >= 3)
    assert all(is_black(image) for image in sent_frames(camera)[:3])
    assert sink.stats["stale_black"] == 0


def test_a_written_frame_is_sent_and_repeated(make_sink) -> None:
    sink, camera = make_sink()
    sink.write(frame(200), 0.0)
    wait_for(lambda: sink.stats["repeats"] > 0)
    shown = [image for image in sent_frames(camera) if not is_black(image)]
    assert shown and all(np.array_equal(image, frame(200)) for image in shown)
    assert sink.stats["sent"] == len(camera.sent)


def test_every_sent_frame_is_black_or_a_written_frame(make_sink) -> None:
    sink, camera = make_sink()
    written = [frame(v) for v in (40, 90, 180, 250)]
    for i, image in enumerate(written):
        sink.write(image, i / FPS)
        time.sleep(0.01)
    wait_for(lambda: len(camera.sent) >= 20)
    for image in sent_frames(camera):
        assert is_black(image) or any(np.array_equal(image, w) for w in written)


def test_stale_frames_turn_black(make_sink) -> None:
    sink, camera = make_sink(stale_s=0.05)
    sink.write(frame(120), 0.0)
    wait_for(lambda: sink.stats["stale_black"] > 0)
    images = sent_frames(camera)
    assert np.array_equal(images[0], frame(120)) or is_black(images[0])
    assert is_black(images[-1])


def test_close_shows_black_then_closes_the_camera(make_sink) -> None:
    sink, camera = make_sink()
    sink.write(frame(77), 0.0)
    wait_for(lambda: any(not is_black(image) for image in sent_frames(camera)))
    sink.close()
    assert camera.closed
    assert is_black(sent_frames(camera)[-1])
    assert not any(t.name == THREAD_NAME for t in threading.enumerate())


def test_close_twice_is_fine(make_sink) -> None:
    sink, camera = make_sink()
    sink.close()
    sink.close()
    assert camera.close_calls == 1


def test_write_after_close_raises(make_sink) -> None:
    sink, _ = make_sink()
    sink.close()
    with pytest.raises(LiveError, match="after close"):
        sink.write(frame(1), 0.0)


def test_wrong_size_or_dtype_raises(make_sink) -> None:
    sink, _ = make_sink()
    with pytest.raises(LiveError):
        sink.write(np.zeros((HEIGHT, WIDTH + 2, 3), dtype=np.uint8), 0.0)
    with pytest.raises(LiveError):
        sink.write(np.zeros((HEIGHT, WIDTH, 3), dtype=np.float32), 0.0)


def test_a_failing_send_surfaces_on_write_and_close_still_closes(make_sink) -> None:
    sink, camera = make_sink(fail_after=3)
    sink.write(frame(10), 0.0)

    def write_raises() -> bool:
        try:
            sink.write(frame(10), 0.0)
        except LiveError as e:
            assert "the virtual camera stopped: boom" in str(e)
            return True
        return False

    wait_for(write_raises)
    with pytest.raises(LiveError, match="stopped"):
        sink.close()
    assert camera.closed


def test_open_camera_without_the_extra_says_how_to_install(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "pyvirtualcam", None)
    with pytest.raises(LiveError, match="--extra vcam"):
        vcam._open_camera(WIDTH, HEIGHT, FPS)


def test_missing_driver_error_mentions_obs(monkeypatch) -> None:
    def no_driver(*args: object, **kwargs: object) -> None:
        raise RuntimeError("'obs' backend: no device")

    fake = SimpleNamespace(Camera=no_driver, PixelFormat=SimpleNamespace(RGB="rgb"))
    monkeypatch.setitem(sys.modules, "pyvirtualcam", fake)
    with pytest.raises(LiveError, match="OBS") as info:
        vcam._open_camera(WIDTH, HEIGHT, FPS)
    assert "no device" in str(info.value)


def test_device_comes_from_the_camera(make_sink) -> None:
    sink, _ = make_sink()
    assert sink.device == "OBS Virtual Camera"


def test_stats_have_the_documented_keys(make_sink) -> None:
    sink, camera = make_sink()
    assert set(sink.stats) == {"sent", "repeats", "stale_black", "send_p50_ms"}
    wait_for(lambda: sink.stats["sent"] > 0)
    assert sink.stats["send_p50_ms"] is not None


@pytest.mark.parametrize("kwargs", [{"fps": 0}, {"size": (0, HEIGHT)}])
def test_bad_fps_or_size_is_refused(kwargs) -> None:
    arguments = {"fps": FPS, "size": (WIDTH, HEIGHT), "camera_factory": FakeCamera, **kwargs}
    with pytest.raises(LiveError):
        VirtualCamSink(**arguments)
