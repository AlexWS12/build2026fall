"""Tests for the live pipeline core. They use synthetic 30 fps numpy frames, the colour stub
detector and a fake masker, so no video, model or GPU is needed."""

import logging

import numpy as np
import pytest

from vibe.contract import Track
from vibe.live.analyze import LiveAnalyzer
from vibe.live.errors import LiveError
from vibe.live.pipeline import REASON_DETECTION_GAP, LivePipeline, OutputFrame
from vibe.live.source import LiveFrame
from vibe.modules.vision.detection import Detection
from vibe.modules.vision.detectors import make_detector
from vibe.modules.vision.tracking import IouTracker

WIDTH, HEIGHT, FPS = 160, 120, 30
GRAY = (128, 128, 128)
RED = (255, 0, 0)


def make_frame(index: int, x: int = 10, *, square: bool = True) -> LiveFrame:
    """A gray frame with a 20 px red square whose left edge is at ``x`` (absent if not square)."""
    image = np.full((HEIGHT, WIDTH, 3), GRAY, dtype=np.uint8)
    if square:
        image[40:60, x : x + 20] = RED
    return LiveFrame(index=index, t=index / FPS, image=image)


def make_frames(count: int, *, square=lambda i: True) -> list[LiveFrame]:
    return [make_frame(i, square=square(i)) for i in range(count)]


class FlakyDetector:
    """Wraps the colour stub. Call numbers in ``fail_calls`` raise; the others detect as normal."""

    name = "flaky"
    labels = frozenset({"person"})
    settings: dict[str, object] = {}

    def __init__(self, fail_calls) -> None:
        self.calls = 0
        self._fail = fail_calls
        self._inner = make_detector("stub:color=red")

    def detect(self, image: np.ndarray) -> list[Detection]:
        call = self.calls
        self.calls += 1
        if self._fail(call):
            raise RuntimeError(f"the model fell over on call {call}")
        return self._inner.detect(image)


def analyzer_with(detector=None, every: int = 3) -> LiveAnalyzer:
    detectors = [detector] if detector is not None else [make_detector("stub:color=red")]
    return LiveAnalyzer(detectors, IouTracker(), every=every)


def blackout_masker(image: np.ndarray, t: float, tracks: list[Track]) -> np.ndarray:
    """A test fake: black out the box of each track's nearest keyframe within 0.5 s of t."""
    out = image
    height, width = image.shape[:2]
    for track in tracks:
        near = [k for k in track.keyframes if abs(k.t - t) <= 0.5]
        if not near:
            continue
        keyframe = min(near, key=lambda k: abs(k.t - t))
        x1, y1, x2, y2 = keyframe.box
        out[round(y1 * height) : round(y2 * height), round(x1 * width) : round(x2 * width)] = 0
    return out


def run(pipeline: LivePipeline, frames: list[LiveFrame]) -> list[OutputFrame]:
    out: list[OutputFrame] = []
    for frame in frames:
        out.extend(pipeline.push(frame))
    out.extend(pipeline.finish())
    return out


def reasons(out: list[OutputFrame]) -> list[str | None]:
    return [o.reason for o in out]


def test_every_frame_comes_out_once_in_order_with_the_same_index_and_time():
    frames = make_frames(40)
    pipeline = LivePipeline(blackout_masker, analyzer_with(), delay=0.5)
    out = run(pipeline, frames)
    assert [o.index for o in out] == [f.index for f in frames]
    assert [o.t for o in out] == [f.t for f in frames]
    assert pipeline.stats.frames_in == len(frames) == pipeline.stats.frames_out


def test_no_output_frame_is_the_raw_input_while_the_square_is_there():
    frames = make_frames(60)
    out = run(LivePipeline(blackout_masker, analyzer_with()), frames)
    assert len(out) == len(frames)
    for frame, o in zip(frames, out, strict=True):
        assert not np.array_equal(o.image, frame.image), f"frame {frame.index} leaked raw"
        assert o.image.dtype == np.uint8 and o.image.shape == frame.image.shape


def test_a_square_that_appears_between_detections_is_masked_on_its_first_frame():
    # The square is first visible on frame 4. Detection frames are 0, 3, 6, 9...; frame 6 sees
    # the square and frame 4 leaves only after it (lookahead 1 s).
    frames = make_frames(20, square=lambda i: i >= 4)
    out = run(LivePipeline(blackout_masker, analyzer_with(), delay=1.0), frames)
    first = out[4]
    assert first.masked_whole is False and first.reason is None
    assert np.all(first.image[40:60, 10:30] == 0)


def test_without_lookahead_a_frame_with_no_detection_soon_after_is_masked_whole():
    frames = make_frames(20, square=lambda i: i >= 4)
    out = run(LivePipeline(blackout_masker, analyzer_with(), delay=0.01), frames)
    # Frame 4 leaves before the detection on frame 6 has been seen, so no detection is known
    # within HOLD_SECONDS after it yet. It must not go out raw.
    assert out[4].masked_whole and out[4].reason == REASON_DETECTION_GAP
    assert not out[4].image.any()


def test_a_masker_that_raises_blacks_out_only_that_frame():
    def masker(image, t, tracks):
        if round(t * FPS) == 5:
            raise RuntimeError("the renderer fell over")
        return blackout_masker(image, t, tracks)

    frames = make_frames(20)
    pipeline = LivePipeline(masker, analyzer_with(), delay=0.5)
    out = run(pipeline, frames)

    assert out[5].masked_whole is True
    assert out[5].reason == "render failed"
    assert not out[5].image.any()
    assert out[4].masked_whole is False and out[6].masked_whole is False
    assert not np.array_equal(out[6].image, frames[6].image)
    # Frame 19 comes after the last detection (frame 18) and is masked as a detection gap.
    assert pipeline.stats.masked_whole == {"render failed": 1, REASON_DETECTION_GAP: 1}


@pytest.mark.parametrize(
    "bad_output",
    [
        pytest.param(lambda image: np.zeros((10, 10, 3), dtype=np.uint8), id="wrong-shape"),
        pytest.param(lambda image: np.zeros(image.shape, dtype=np.float64), id="wrong-dtype"),
        pytest.param(lambda image: None, id="not-an-array"),
    ],
)
def test_a_masker_returning_a_bad_image_fails_closed_for_that_frame(bad_output):
    def masker(image, t, tracks):
        if round(t * FPS) == 5:
            return bad_output(image)
        return blackout_masker(image, t, tracks)

    out = run(LivePipeline(masker, analyzer_with(), delay=0.5), make_frames(20))
    assert out[5].masked_whole is True and out[5].reason == "render failed"
    assert not out[5].image.any()
    assert out[6].masked_whole is False and out[6].reason is None


def test_a_detector_that_fails_for_a_stretch_masks_nearby_frames_and_then_recovers(caplog):
    # Detection calls 3 to 6 fail, which are frames 9, 12, 15 and 18. Calls resume at frame 21.
    detector = FlakyDetector(lambda call: 3 <= call <= 6)
    pipeline = LivePipeline(blackout_masker, analyzer_with(detector), delay=1.0, hold=0.5)
    with caplog.at_level(logging.WARNING, logger="vibe.live.pipeline"):
        out = run(pipeline, make_frames(60))

    assert len(out) == 60
    # Frames within hold of a failure (t up to 0.6 + 0.5 s = frame 33) are masked whole.
    assert all(o.reason == "analysis failed" for o in out[:34])
    # After that the stream is covered again, and the frames are drawn normally, up to the last
    # detection (frame 57). Frames 58 and 59 come after it, so nothing covers them.
    assert all(o.masked_whole is False and o.reason is None for o in out[34:58])
    assert all(not np.array_equal(o.image, make_frame(o.index).image) for o in out[34:58])
    assert [o.reason for o in out[58:]] == [REASON_DETECTION_GAP] * 2
    assert pipeline.stats.analysis_errors == 4
    assert "live analysis failed on frame 9" in caplog.text


def test_a_detector_that_fails_for_good_ends_in_detection_stalled():
    detector = FlakyDetector(lambda call: call >= 3)  # last success is frame 6 (t = 0.2 s)
    out = run(LivePipeline(blackout_masker, analyzer_with(detector)), make_frames(60))
    assert len(out) == 60
    assert all(o.masked_whole for o in out)
    assert out[0].reason == "analysis failed"
    # Nothing is detected after frame 6: the detector stopped, which is reported before the gap.
    assert out[-1].reason == "detection stalled"


def test_before_any_detection_frames_are_masked_as_no_detection_yet():
    # Detection on frame 0 fails. With a tiny delay, frames 0 and 1 leave before frame 3's
    # detection is seen, so they have no detection to rely on.
    detector = FlakyDetector(lambda call: call == 0)
    out = run(LivePipeline(blackout_masker, analyzer_with(detector), delay=0.01), make_frames(20))
    assert out[0].reason == "no detection yet"
    assert out[1].reason == "no detection yet"
    assert out[2].reason == "analysis failed"
    # Frame 16 leaves before the detection on frame 18 is seen, so it is a detection gap for this
    # tiny delay. Frame 17 leaves after frame 18 is seen and is outside the failure's hold.
    assert out[16].reason == REASON_DETECTION_GAP
    assert out[17].reason is None


def test_frames_released_by_max_frames_are_released_early_and_the_end_is_not():
    pipeline = LivePipeline(blackout_masker, analyzer_with(), delay=1.0, max_frames=2)
    out = run(pipeline, make_frames(10))
    assert reasons(out[:8]) == ["released early"] * 8
    # finish() flushes the last two frames with their full lookahead, so they are drawn normally.
    assert [o.masked_whole for o in out[8:]] == [False, False]
    assert pipeline.stats.masked_whole == {"released early": 8}


def test_frames_after_the_last_detection_are_masked_whole_and_the_rest_are_drawn():
    # Detections are on frames 0, 3, ..., 27, so frames 28 and 29 leave in finish() with no
    # detection after them.
    out = run(LivePipeline(blackout_masker, analyzer_with(), delay=1.0), make_frames(30))
    assert all(o.masked_whole is False and o.reason is None for o in out[:28])
    assert [o.reason for o in out[28:]] == [REASON_DETECTION_GAP] * 2
    assert all(not o.image.any() for o in out[28:])


def test_every_longer_than_the_hold_at_this_frame_rate_is_refused():
    # Detection every 30 frames at 30 fps is 1 s apart, longer than the 0.5 s hold, so frames
    # between two detections could have no detection soon after them.
    with pytest.raises(ValueError, match="--every") as info:
        LivePipeline(blackout_masker, analyzer_with(every=30), delay=1.5, fps=30.0)
    assert "at most 15" in str(info.value)


def test_every_at_the_longest_the_hold_allows_is_accepted():
    # Every 15 frames at 30 fps is exactly 0.5 s, the hold.
    LivePipeline(blackout_masker, analyzer_with(every=15), delay=1.0, fps=30.0)  # no raise


def test_push_after_finish_raises():
    pipeline = LivePipeline(blackout_masker, analyzer_with(), delay=0.5)
    run(pipeline, make_frames(3))
    with pytest.raises(LiveError, match="after finish"):
        pipeline.push(make_frame(3))


def test_out_of_order_frames_raise_and_are_not_counted_as_analysis_errors():
    pipeline = LivePipeline(blackout_masker, analyzer_with(), delay=0.5)
    pipeline.push(make_frame(0))
    pipeline.push(make_frame(1))
    with pytest.raises(LiveError, match="increasing stream time"):
        pipeline.push(make_frame(1))
    assert pipeline.stats.analysis_errors == 0


def test_stats_count_frames_in_out_and_whole_frame_masks():
    def masker(image, t, tracks):
        if round(t * FPS) in (2, 7):
            raise RuntimeError("boom")
        return blackout_masker(image, t, tracks)

    pipeline = LivePipeline(masker, analyzer_with(), delay=0.5)
    out = run(pipeline, make_frames(15))
    stats = pipeline.stats
    assert (stats.frames_in, stats.frames_out) == (15, 15)
    # Frames 13 and 14 come after the last detection (frame 12), so they are masked as gaps.
    assert stats.masked_whole == {"render failed": 2, REASON_DETECTION_GAP: 2}
    assert stats.masked_whole_total == 4
    assert sum(o.masked_whole for o in out) == 4
    assert stats.analysis_errors == 0


def test_set_masker_changes_what_is_drawn_for_frames_released_afterwards():
    def paint(value):
        def masker(image, t, tracks):
            return np.full_like(image, value)

        return masker

    pipeline = LivePipeline(paint(10), analyzer_with(), delay=0.1)
    before = []
    for frame in make_frames(10):
        before.extend(pipeline.push(frame))
    pipeline.set_masker(paint(200))
    after = pipeline.finish()

    assert before and after
    assert all(np.all(o.image == 10) for o in before)
    assert all(np.all(o.image == 200) for o in after)


def test_hold_and_delay_must_be_positive():
    with pytest.raises(ValueError, match="hold"):
        LivePipeline(blackout_masker, analyzer_with(), hold=0)
    with pytest.raises(ValueError, match="delay"):
        LivePipeline(blackout_masker, analyzer_with(), delay=0)


def test_an_analyzer_that_forgets_keyframes_too_soon_is_refused():
    # delay 1 s + hold 0.5 s + KEEP_MARGIN 1 s needs 2.5 s of keyframes; 2.0 s is not enough.
    analyzer = LiveAnalyzer([make_detector("stub:color=red")], IouTracker(), keep=2.0)
    with pytest.raises(ValueError, match="keep") as info:
        LivePipeline(blackout_masker, analyzer, delay=1.0, hold=0.5)
    assert "2.0" in str(info.value) and "2.5" in str(info.value)


def test_the_default_keep_covers_the_default_delay_and_hold():
    analyzer = LiveAnalyzer([make_detector("stub:color=red")], IouTracker())
    assert analyzer.keep == 5.0
    LivePipeline(blackout_masker, analyzer, delay=1.0, hold=0.5)  # does not raise
    LivePipeline(blackout_masker, analyzer_with(), delay=1.0, hold=0.5)  # nor here


def test_a_delay_shorter_than_every_over_fps_plus_hold_is_refused_when_fps_is_known():
    # Detection every 10 frames at 30 fps waits up to 10/30 s, plus the 0.5 s hold: 0.833 s.
    with pytest.raises(ValueError, match="delay") as info:
        LivePipeline(blackout_masker, analyzer_with(every=10), delay=0.2, fps=30.0)
    message = str(info.value)
    assert "0.833" in message
    assert "--delay" in message and "--every" in message and "--hold" in message


def test_the_default_delay_is_enough_for_the_default_detection_interval():
    LivePipeline(blackout_masker, analyzer_with(), delay=1.0, hold=0.5, fps=30.0)  # no raise


def test_a_delay_exactly_at_the_minimum_is_accepted():
    # every 3 at 30 fps is 0.1 s, plus a 0.5 s hold: 0.6 s is the least delay that is enough.
    LivePipeline(blackout_masker, analyzer_with(every=3), delay=0.6, hold=0.5, fps=30.0)


def test_without_fps_the_detection_interval_is_not_checked():
    LivePipeline(blackout_masker, analyzer_with(every=10), delay=0.2)  # no raise


def test_fps_must_be_positive():
    with pytest.raises(ValueError, match="fps"):
        LivePipeline(blackout_masker, analyzer_with(), delay=1.0, fps=0.0)


def test_a_detection_exactly_hold_seconds_later_does_not_count():
    # every=2 on frames at t = 0, 0.25, 0.75: detections at 0 and 0.75. The frame at 0.25 has its
    # next detection exactly HOLD_SECONDS later, where the lead-in would hinge on float rounding,
    # so it is masked whole instead.
    frames = [
        LiveFrame(index=i, t=t, image=make_frame(i).image) for i, t in enumerate((0.0, 0.25, 0.75))
    ]
    out = run(LivePipeline(blackout_masker, analyzer_with(every=2)), frames)
    assert out[1].masked_whole
    assert out[1].reason == REASON_DETECTION_GAP
