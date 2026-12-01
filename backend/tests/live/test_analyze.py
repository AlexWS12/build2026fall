"""Tests for the live per-frame analyzer. They use synthetic numpy frames and the colour stub
detector, so no video, model or GPU is needed."""

import numpy as np
import pytest

from vibe.live.analyze import LiveAnalyzer
from vibe.live.source import LiveFrame
from vibe.modules.vision.detection import Detection
from vibe.modules.vision.detectors import make_detector
from vibe.modules.vision.tracking import IouTracker

WIDTH, HEIGHT, FPS = 160, 120, 30
GRAY = (128, 128, 128)
RED = (255, 0, 0)


def make_frame(index: int, t: float, x: int = 10) -> LiveFrame:
    """A gray frame with a 20 px red square whose left edge is at ``x``."""
    image = np.full((HEIGHT, WIDTH, 3), GRAY, dtype=np.uint8)
    image[40:60, x : x + 20] = RED
    return LiveFrame(index=index, t=t, image=image)


def feed(analyzer: LiveAnalyzer, count: int, *, x=lambda i: 10) -> list[bool]:
    return [analyzer.observe(make_frame(i, i / FPS, x(i))) for i in range(count)]


def red_analyzer(every: int = 3, keep: float = 5.0) -> LiveAnalyzer:
    return LiveAnalyzer([make_detector("stub:color=red")], IouTracker(), every=every, keep=keep)


class ExplodingDetector:
    """Returns nothing on its first call, then raises. Satisfies the Detector protocol."""

    name = "exploding"
    labels = frozenset({"person"})
    settings: dict[str, object] = {}

    def __init__(self) -> None:
        self.calls = 0

    def detect(self, image: np.ndarray) -> list[Detection]:
        self.calls += 1
        if self.calls > 1:
            raise RuntimeError("the model fell over")
        return []


class OpenSetDetector:
    """A detector whose labels are open (``labels is None``), like prompt-based models."""

    name = "open"
    labels = None
    settings: dict[str, object] = {}

    def detect(self, image: np.ndarray) -> list[Detection]:
        return []


class BrokenTracker:
    name = "broken"
    settings = IouTracker().settings

    def update(self, t, detections, size) -> None:
        raise RuntimeError("the tracker fell over")

    def tracks(self):
        return []

    def forget(self, before: float) -> None:
        pass


def test_detection_frames_come_every_nth_observed_frame():
    flags = feed(red_analyzer(every=3), 10)
    assert flags == [True, False, False, True, False, False, True, False, False, True]


def test_detection_frames_count_observed_frames_not_frame_index():
    analyzer = red_analyzer(every=2)
    # The realtime driver dropped frames: indices jump, but observations are what count.
    frames = [make_frame(index, i / FPS) for i, index in enumerate([0, 7, 8, 20, 41])]
    flags = [analyzer.observe(frame) for frame in frames]
    assert flags == [True, False, True, False, True]


def test_every_one_detects_on_every_frame():
    assert all(feed(red_analyzer(every=1), 5))


def test_track_follows_the_square_with_keyframes_only_on_detection_frames():
    analyzer = red_analyzer(every=3)
    feed(analyzer, 30, x=lambda i: 10 + 2 * i)

    tracks = analyzer.tracks()
    assert len(tracks) == 1
    track = tracks[0]
    assert track.label == "person"
    assert [k.t for k in track.keyframes] == [i / FPS for i in range(0, 30, 3)]
    first, last = track.keyframes[0], track.keyframes[-1]
    assert first.box[0] == pytest.approx(10 / WIDTH, abs=0.01)
    assert last.box[0] == pytest.approx((10 + 2 * 27) / WIDTH, abs=0.01)


def test_tracks_is_empty_before_any_frame():
    assert red_analyzer().tracks() == []


def test_last_detection_t_and_latest_t_follow_the_frames():
    analyzer = red_analyzer(every=3)
    assert analyzer.last_detection_t is None
    assert analyzer.latest_t is None
    feed(analyzer, 8)  # detection frames 0, 3, 6; the newest frame is 7
    assert analyzer.last_detection_t == pytest.approx(6 / FPS)
    assert analyzer.latest_t == pytest.approx(7 / FPS)


def test_old_keyframes_are_forgotten_after_a_long_stream():
    analyzer = red_analyzer(every=3, keep=1.0)
    feed(analyzer, 300)  # 10 seconds
    keyframes = [k for track in analyzer.tracks() for k in track.keyframes]
    assert keyframes, "the square should still have recent keyframes"
    # Forgetting runs after each detection, so everything kept is within keep of the newest
    # detection; and with a detection every 0.1 s there are at most 11 such keyframes.
    newest = analyzer.last_detection_t
    assert newest is not None
    assert all(k.t >= newest - 1.0 for k in keyframes)
    assert len(keyframes) <= 11


def test_a_detector_that_raises_propagates_and_last_detection_t_stays():
    detector = ExplodingDetector()
    analyzer = LiveAnalyzer([detector], IouTracker(), every=2)
    assert analyzer.observe(make_frame(0, 0.0)) is True
    assert analyzer.last_detection_t == 0.0
    assert analyzer.observe(make_frame(1, 1 / FPS)) is False

    with pytest.raises(RuntimeError, match="the model fell over"):
        analyzer.observe(make_frame(2, 2 / FPS))
    assert analyzer.last_detection_t == 0.0
    assert analyzer.latest_t == pytest.approx(1 / FPS)


def test_a_tracker_that_raises_propagates_and_last_detection_t_stays():
    analyzer = LiveAnalyzer([make_detector("stub:color=red")], BrokenTracker(), every=1)
    with pytest.raises(RuntimeError, match="the tracker fell over"):
        analyzer.observe(make_frame(0, 0.0))
    assert analyzer.last_detection_t is None


def test_frames_out_of_time_order_are_rejected():
    analyzer = red_analyzer(every=1)
    analyzer.observe(make_frame(0, 0.5))
    with pytest.raises(ValueError, match="time order"):
        analyzer.observe(make_frame(1, 0.5))


def test_labels_come_from_the_specs():
    analyzer = LiveAnalyzer.from_specs(["stub:color=red,label=face", "stub:color=blue"])
    assert analyzer.labels == frozenset({"face", "person"})


def test_an_open_set_detector_adds_no_labels():
    analyzer = LiveAnalyzer([OpenSetDetector(), make_detector("stub:color=red")], IouTracker())
    assert analyzer.labels == frozenset({"person"})


@pytest.mark.parametrize("every", [0, -1])
def test_every_below_one_is_rejected(every):
    with pytest.raises(ValueError, match="every"):
        LiveAnalyzer([make_detector("stub:color=red")], IouTracker(), every=every)


@pytest.mark.parametrize("keep", [0, -1.0])
def test_keep_must_be_positive(keep):
    with pytest.raises(ValueError, match="keep"):
        LiveAnalyzer([make_detector("stub:color=red")], IouTracker(), keep=keep)


def test_from_specs_rejects_an_unknown_spec_with_the_same_error_as_make_detector():
    with pytest.raises(ValueError) as expected:
        make_detector("nope")
    with pytest.raises(ValueError) as actual:
        LiveAnalyzer.from_specs(["nope"])
    assert str(actual.value) == str(expected.value)


def test_from_specs_rejects_an_unknown_tracker():
    with pytest.raises(ValueError, match="unknown tracker 'sort'"):
        LiveAnalyzer.from_specs(["stub:color=red"], tracker="sort")


def test_from_specs_needs_a_spec():
    with pytest.raises(ValueError, match="at least one detector"):
        LiveAnalyzer.from_specs([])


def test_every_is_the_detection_interval_and_is_read_only():
    analyzer = LiveAnalyzer([make_detector("stub:color=red")], IouTracker(), every=7)
    assert analyzer.every == 7
    with pytest.raises(AttributeError):
        analyzer.every = 3  # type: ignore[misc]


def test_next_detection_at_or_after_is_the_first_successful_detection_from_t():
    analyzer = red_analyzer(every=3)
    assert analyzer.next_detection_at_or_after(0.0) is None  # nothing observed yet
    feed(analyzer, 10)  # detection frames 0, 3, 6, 9 (t = 0, 0.1, 0.2, 0.3)
    assert analyzer.next_detection_at_or_after(0.0) == pytest.approx(0.0)
    assert analyzer.next_detection_at_or_after(0.05) == pytest.approx(0.1)
    assert analyzer.next_detection_at_or_after(0.3) == pytest.approx(0.3)
    assert analyzer.next_detection_at_or_after(0.31) is None


def test_a_failed_detection_is_not_recorded_as_a_detection():
    analyzer = LiveAnalyzer([ExplodingDetector()], IouTracker(), every=2)
    analyzer.observe(make_frame(0, 0.0))  # succeeds
    analyzer.observe(make_frame(1, 1 / FPS))  # not a detection frame
    with pytest.raises(RuntimeError, match="the model fell over"):
        analyzer.observe(make_frame(2, 2 / FPS))  # detection frame, fails
    assert analyzer.next_detection_at_or_after(0.0) == pytest.approx(0.0)
    assert analyzer.next_detection_at_or_after(1 / FPS) is None


def test_only_the_last_keep_seconds_of_detections_are_remembered():
    analyzer = red_analyzer(every=3, keep=1.0)
    feed(analyzer, 300)  # 10 seconds, detections every 0.1 s
    newest = analyzer.last_detection_t
    assert newest is not None
    # Older detections were forgotten with the tracker's keyframes, so the earliest one that is
    # still remembered is within keep of the newest.
    earliest = analyzer.next_detection_at_or_after(0.0)
    assert earliest is not None and earliest >= newest - 1.0
