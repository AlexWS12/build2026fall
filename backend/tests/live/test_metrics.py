"""Tests for the live run's timings. A fake clock makes the numbers exact; no test asserts a real
duration, since CI machines are slow."""

import threading

import pytest

from vibe.live.metrics import LiveMetrics


class FakeClock:
    """Reads ``now``, which a test moves forward by hand."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_stage_percentiles_are_exact_with_a_fake_clock():
    clock = FakeClock()
    metrics = LiveMetrics(clock)
    for ms in [1, 2, 3, 4, 5]:
        with metrics.time("pipeline"):
            clock.now += ms / 1000

    stage = metrics.summary()["stages"]["pipeline"]
    assert stage["count"] == 5
    assert stage["p50_ms"] == pytest.approx(3.0)
    assert stage["p95_ms"] == pytest.approx(4.8)  # numpy's linear interpolation
    assert stage["max_ms"] == pytest.approx(5.0)


def test_each_stage_is_recorded_on_its_own():
    clock = FakeClock()
    metrics = LiveMetrics(clock)
    with metrics.time("capture"):
        clock.now += 0.002
    with metrics.time("write"):
        clock.now += 0.010
    with metrics.time("write"):
        clock.now += 0.020

    stages = metrics.summary()["stages"]
    assert set(stages) == {"capture", "write"}
    assert stages["capture"]["count"] == 1
    assert stages["capture"]["max_ms"] == pytest.approx(2.0)
    assert stages["write"]["count"] == 2
    assert stages["write"]["max_ms"] == pytest.approx(20.0)


def test_a_timed_call_that_raises_is_still_recorded_and_the_error_passes_through():
    clock = FakeClock()
    metrics = LiveMetrics(clock)
    with pytest.raises(ValueError, match="boom"):
        with metrics.time("pipeline"):
            clock.now += 0.004
            raise ValueError("boom")

    stage = metrics.summary()["stages"]["pipeline"]
    assert stage["count"] == 1
    assert stage["max_ms"] == pytest.approx(4.0)


def test_latency_fps_and_wall_time_come_from_frame_out_calls():
    clock = FakeClock()
    metrics = LiveMetrics(clock)
    for now, latency_s in [(1.0, 0.010), (1.5, 0.020), (2.0, 0.030)]:
        clock.now = now
        metrics.frame_out(latency_s)

    summary = metrics.summary()
    assert summary["frames_out"] == 3
    assert summary["latency"]["p50_ms"] == pytest.approx(20.0)
    assert summary["latency"]["max_ms"] == pytest.approx(30.0)
    assert summary["wall_s"] == pytest.approx(1.0)
    # Three frames make two gaps over the 1.0 s between the first and the last.
    assert summary["output_fps"] == pytest.approx(2.0)


def test_an_empty_summary_has_no_numbers_and_no_nan():
    summary = LiveMetrics(FakeClock()).summary()
    assert summary == {
        "stages": {},
        "latency": {"p50_ms": None, "p95_ms": None, "max_ms": None},
        "frames_out": 0,
        "flushed": 0,
        "dropped": 0,
        "output_fps": None,
        "wall_s": None,
    }


def test_two_frames_one_second_apart_are_one_frame_per_second():
    clock = FakeClock()
    metrics = LiveMetrics(clock)
    for now in (1.0, 2.0):
        clock.now = now
        metrics.frame_out(0.01)
    assert metrics.summary()["output_fps"] == pytest.approx(1.0)


def test_one_frame_out_gives_latency_but_no_rate():
    clock = FakeClock()
    metrics = LiveMetrics(clock)
    metrics.frame_out(0.05)
    summary = metrics.summary()
    assert summary["latency"]["p50_ms"] == pytest.approx(50.0)
    assert summary["output_fps"] is None
    assert summary["wall_s"] is None


def test_samples_are_bounded_but_the_count_covers_the_whole_run():
    clock = FakeClock()
    metrics = LiveMetrics(clock, sample_limit=3)
    for ms in [1, 2, 3, 4, 5]:
        with metrics.time("write"):
            clock.now += ms / 1000

    stage = metrics.summary()["stages"]["write"]
    assert stage["count"] == 5  # every call counted
    assert stage["p50_ms"] == pytest.approx(4.0)  # percentiles over the last three: 3, 4, 5
    assert stage["max_ms"] == pytest.approx(5.0)


def test_sample_limit_must_be_positive():
    with pytest.raises(ValueError, match="sample_limit"):
        LiveMetrics(FakeClock(), sample_limit=0)


def test_dropped_counts_add_up_when_recorded_from_several_threads():
    metrics = LiveMetrics(FakeClock())

    def drop_many() -> None:
        for _ in range(1000):
            metrics.record_dropped()

    threads = [threading.Thread(target=drop_many) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert metrics.dropped == 4000
    assert metrics.summary()["dropped"] == 4000


def test_flushed_frames_count_in_totals_but_not_in_the_output_rate():
    clock = FakeClock()
    metrics = LiveMetrics(clock)
    for now in (1.0, 2.0, 3.0):  # paced by the stream, one per second: 1 fps
        clock.now = now
        metrics.frame_out(0.010)
    for _ in range(5):  # the end-of-stream flush writes these together, at once
        clock.now = 3.0
        metrics.frame_out(0.500, flushed=True)

    summary = metrics.summary()
    assert summary["frames_out"] == 8
    assert summary["flushed"] == 5
    assert summary["output_fps"] == pytest.approx(1.0)  # not inflated by the flush
    assert summary["wall_s"] == pytest.approx(2.0)
    assert summary["latency"]["max_ms"] == pytest.approx(500.0)


def test_flushed_frames_alone_give_no_rate():
    clock = FakeClock()
    metrics = LiveMetrics(clock)
    for now in (1.0, 1.0, 1.0):
        clock.now = now
        metrics.frame_out(0.1, flushed=True)
    summary = metrics.summary()
    assert summary["frames_out"] == 3
    assert summary["flushed"] == 3
    assert summary["output_fps"] is None
    assert summary["wall_s"] is None
