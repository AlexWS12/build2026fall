"""Tests for the delay buffer. They use tiny numpy images, so no video or GPU is needed."""

import numpy as np
import pytest

from vibe.live.buffer import DelayBuffer
from vibe.live.errors import LiveError
from vibe.live.source import LiveFrame


def make_frame(index: int, t: float) -> LiveFrame:
    return LiveFrame(index=index, t=t, image=np.zeros((2, 2, 3), dtype=np.uint8))


def indices(frames: list[LiveFrame]) -> list[int]:
    return [f.index for f in frames]


def test_nothing_leaves_before_the_delay_has_passed():
    buffer = DelayBuffer(1.0)
    for i, t in enumerate([0.0, 0.25, 0.5, 0.75]):
        assert buffer.push(make_frame(i, t)) == []
    assert len(buffer) == 4


def test_frames_leave_in_order_exactly_at_the_threshold():
    # delay 0.5 with steps of 0.25: frame t leaves when a frame at t + 0.5 has been pushed.
    buffer = DelayBuffer(0.5)
    assert buffer.push(make_frame(0, 0.0)) == []
    assert buffer.push(make_frame(1, 0.25)) == []
    assert indices(buffer.push(make_frame(2, 0.5))) == [0]  # 0.0 <= 0.5 - 0.5
    assert indices(buffer.push(make_frame(3, 0.75))) == [1]  # 0.25 <= 0.75 - 0.5
    assert indices(buffer.push(make_frame(4, 1.0))) == [2]
    assert len(buffer) == 2


def test_a_jump_in_t_releases_several_frames_at_once():
    buffer = DelayBuffer(0.5)
    buffer.push(make_frame(0, 0.0))
    buffer.push(make_frame(1, 0.25))
    released = buffer.push(make_frame(2, 2.0))  # threshold 1.5 covers frames 0 and 1
    assert indices(released) == [0, 1]
    assert len(buffer) == 1


def test_drain_returns_the_rest_in_order_and_empties_the_buffer():
    buffer = DelayBuffer(1.0)
    for i, t in enumerate([0.0, 0.25, 0.5]):
        buffer.push(make_frame(i, t))
    assert indices(buffer.drain()) == [0, 1, 2]
    assert len(buffer) == 0
    assert buffer.drain() == []


def test_a_frame_is_released_exactly_once():
    buffer = DelayBuffer(0.5)
    released: list[LiveFrame] = []
    for i in range(10):
        released += buffer.push(make_frame(i, i * 0.25))
    released += buffer.drain()
    assert indices(released) == list(range(10))


def test_newest_t_tracks_the_latest_push():
    buffer = DelayBuffer(1.0)
    assert buffer.newest_t is None
    buffer.push(make_frame(0, 0.0))
    buffer.push(make_frame(1, 0.5))
    assert buffer.newest_t == 0.5


@pytest.mark.parametrize("t", [1.0, 0.5])
def test_a_frame_that_is_not_newer_raises_and_names_both_times(t):
    buffer = DelayBuffer(1.0)
    buffer.push(make_frame(0, 0.0))
    buffer.push(make_frame(1, 1.0))
    with pytest.raises(LiveError, match=rf"t={t}.*t=1\.0"):
        buffer.push(make_frame(2, t))


def test_a_frame_with_a_non_finite_time_raises():
    buffer = DelayBuffer(1.0)
    with pytest.raises(LiveError, match="not finite"):
        buffer.push(make_frame(0, float("nan")))


@pytest.mark.parametrize("delay", [0.0, -1.0, float("nan")])
def test_a_delay_that_is_not_positive_raises(delay):
    with pytest.raises(ValueError, match="delay"):
        DelayBuffer(delay)


def test_max_frames_releases_the_oldest_early_and_counts_them():
    buffer = DelayBuffer(10.0, max_frames=3)
    released: list[LiveFrame] = []
    for i in range(5):
        released.append(buffer.push(make_frame(i, float(i))))
    assert [indices(r) for r in released] == [[], [], [], [0], [1]]
    assert buffer.early_releases == 2
    assert len(buffer) == 3
    assert indices(buffer.drain()) == [2, 3, 4]


def test_max_frames_must_be_at_least_one():
    with pytest.raises(ValueError, match="max_frames"):
        DelayBuffer(1.0, max_frames=0)


def test_without_max_frames_nothing_is_released_early():
    buffer = DelayBuffer(10.0)
    for i in range(50):
        buffer.push(make_frame(i, float(i)))
    assert buffer.early_releases == 0
    assert len(buffer) == 10  # frames 40 to 49 are within 10 seconds of the newest


def test_a_30_fps_stream_holds_about_delay_times_fps_frames():
    fps, frames, delay = 30, 300, 0.5
    buffer = DelayBuffer(delay)
    output: list[LiveFrame] = []
    held_counts: list[int] = []
    for i in range(frames):
        output += buffer.push(make_frame(i, i / fps))
        held_counts.append(len(buffer))
    output += buffer.drain()

    assert indices(output) == list(range(frames))  # every frame once, in order
    assert buffer.early_releases == 0
    # After the first half second, the buffer holds about delay * fps = 15 frames.
    assert all(14 <= n <= 16 for n in held_counts[20:])
