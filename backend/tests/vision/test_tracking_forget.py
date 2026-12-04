"""Tracker.forget (F-53, live mode): old keyframes are dropped, linking and ids carry on."""

import sys
import types

import numpy as np
import pytest

from vibe.modules.vision.detection import Detection, iou
from vibe.modules.vision.tracking import ByteTracker, IouTracker, TrackerSettings

SIZE = (100, 100)
TRACKERS = [IouTracker, ByteTracker]


def box_at(x: float, y: float = 0.2, w: float = 0.1) -> tuple[float, float, float, float]:
    return (round(x, 6), y, round(x + w, 6), y + w)


class FakeDetections:
    """Just enough of ``supervision.Detections`` for the ByteTracker glue."""

    def __init__(self, xyxy, confidence=None, class_id=None, tracker_id=None):
        self.xyxy = np.asarray(xyxy, dtype=np.float32).reshape(-1, 4)
        self.confidence, self.class_id, self.tracker_id = confidence, class_id, tracker_id

    @classmethod
    def empty(cls):
        return cls([])

    def __len__(self):
        return len(self.xyxy)


class FakeByteTrack:
    """Confirms from its second frame on. Each object keeps one id by overlap with its last
    box, and a new object gets a new id, as real ByteTrack does."""

    def __init__(self, lost_track_buffer: int = 30):
        self.frames = 0
        self.last: list[tuple[int, tuple[float, float, float, float]]] = []
        self.next_id = 1

    def update(self, found, timestamp=None):
        self.frames += 1
        if self.frames < 2 or not len(found):
            return FakeDetections.empty()
        ids, boxes = [], []
        for row in found.xyxy:
            box = tuple(float(v) for v in row)
            match = next((tid for tid, prev in self.last if iou(prev, box) >= 0.3), None)
            if match is None:
                match, self.next_id = self.next_id, self.next_id + 1
            ids.append(match)
            boxes.append((match, box))
        self.last = boxes
        return FakeDetections(found.xyxy, found.confidence, tracker_id=np.array(ids))


@pytest.fixture(autouse=True)
def fake_bytetrack_libraries(monkeypatch):
    sv, lib = types.ModuleType("supervision"), types.ModuleType("trackers")
    sv.Detections = FakeDetections
    lib.ByteTrackTracker = lambda **kw: FakeByteTrack(**kw)
    monkeypatch.setitem(sys.modules, "supervision", sv)
    monkeypatch.setitem(sys.modules, "trackers", lib)


def feed(tracker, frames) -> None:
    for t, dets in frames:
        tracker.update(t, dets, SIZE)


def ids_and_counts(tracker) -> list[tuple[str, int]]:
    return [(t.track_id, len(t.keyframes)) for t in tracker.tracks()]


def all_times(tracker) -> list[float]:
    return sorted(k.t for track in tracker.tracks() for k in track.keyframes)


@pytest.mark.parametrize("Tracker", TRACKERS)
def test_after_forget_no_keyframe_is_older_than_the_cut(Tracker):
    tracker = Tracker(TrackerSettings())
    feed(
        tracker, [(i * 0.1, [Detection("person", box_at(0.1 + 0.01 * i), 0.9)]) for i in range(10)]
    )
    tracker.forget(0.5)
    times = all_times(tracker)
    assert times == pytest.approx([0.5, 0.6, 0.7, 0.8, 0.9])
    assert all(t >= 0.5 for t in times)


@pytest.mark.parametrize("Tracker", TRACKERS)
def test_a_target_that_keeps_moving_across_a_forget_keeps_its_track_id(Tracker):
    tracker = Tracker(TrackerSettings())
    feed(tracker, [(i * 0.1, [Detection("person", box_at(0.1 + 0.02 * i), 0.9)]) for i in range(5)])
    tracker.forget(0.3)
    feed(
        tracker,
        [(0.5 + i * 0.1, [Detection("person", box_at(0.2 + 0.02 * i), 0.9)]) for i in range(3)],
    )
    [track] = tracker.tracks()
    assert track.track_id == "trk_1"
    assert [k.t for k in track.keyframes] == pytest.approx([0.3, 0.4, 0.5, 0.6, 0.7])


@pytest.mark.parametrize("Tracker", TRACKERS)
def test_a_target_gone_before_the_cut_disappears(Tracker):
    tracker = Tracker(TrackerSettings())
    feed(
        tracker,
        [
            (0.0, [Detection("face", box_at(0.3), 0.9)]),
            (0.1, [Detection("face", box_at(0.3), 0.9)]),
        ],
    )
    feed(tracker, [(2.0, [])])  # unseen for longer than max_gap, so it is no longer live
    tracker.forget(1.5)
    assert tracker.tracks() == []


@pytest.mark.parametrize("Tracker", TRACKERS)
def test_new_ids_after_a_forget_never_reuse_an_old_id(Tracker):
    tracker = Tracker(TrackerSettings())
    feed(
        tracker,
        [
            (0.0, [Detection("person", box_at(0.1), 0.9)]),
            (0.1, [Detection("person", box_at(0.1), 0.9)]),
        ],
    )
    tracker.forget(0.5)  # trk_1 has no keyframes left
    feed(tracker, [(0.2, [Detection("person", box_at(0.7), 0.9)])])  # someone new
    assert ids_and_counts(tracker) == [("trk_2", 1)]


@pytest.mark.parametrize("Tracker", TRACKERS)
def test_a_forget_past_the_last_update_drops_everything_and_the_next_update_still_works(Tracker):
    tracker = Tracker(TrackerSettings())
    feed(
        tracker,
        [
            (0.0, [Detection("person", box_at(0.1), 0.9)]),
            (0.1, [Detection("person", box_at(0.1), 0.9)]),
        ],
    )
    tracker.forget(10.0)
    assert tracker.tracks() == []
    feed(tracker, [(0.2, [Detection("person", box_at(0.1), 0.9)])])
    # Still the same object, so it continues trk_1 from its live state.
    assert ids_and_counts(tracker) == [("trk_1", 1)]


@pytest.mark.parametrize("Tracker", TRACKERS)
def test_memory_stays_bounded_over_ten_thousand_updates(Tracker):
    tracker = Tracker(TrackerSettings())
    for i in range(10_000):
        t = i * 0.1
        tracker.update(t, [Detection("person", box_at(0.1 + 0.00001 * i), 0.9)], SIZE)
        tracker.forget(t - 1.0)
    total = sum(len(track.keyframes) for track in tracker.tracks())
    assert total <= 15  # about one second of keyframes at 10 per second, and never 10 000
    assert [track.track_id for track in tracker.tracks()] == ["trk_1"]


@pytest.mark.parametrize("Tracker", TRACKERS)
def test_without_forget_the_output_is_unchanged(Tracker):
    frames = [
        (0.0, [Detection("person", box_at(0.1), 0.9), Detection("face", box_at(0.6), 0.9)]),
        (0.1, [Detection("person", box_at(0.12), 0.9), Detection("face", box_at(0.6), 0.9)]),
        (0.2, [Detection("person", box_at(0.14), 0.9)]),
    ]
    plain = Tracker(TrackerSettings())
    feed(plain, frames)
    # A forget before the first keyframe drops nothing, so the output must match exactly.
    early = Tracker(TrackerSettings())
    feed(early, frames[:1])
    early.forget(-1.0)
    feed(early, frames[1:])
    assert early.tracks() == plain.tracks()
    assert sorted((t.label, len(t.keyframes)) for t in plain.tracks()) == [
        ("face", 2),
        ("person", 3),
    ]


def run_appearances(tracker, count: int) -> list[tuple[str, float]]:
    """One person at a time, each seen once and gone for 2 s (longer than max_gap), so every
    appearance is a track of its own. Forgets as it goes. Returns (track id, time of its first
    keyframe) for every track seen after each update."""
    seen: list[tuple[str, float]] = []
    for i in range(count):
        t = i * 2.0
        tracker.update(t, [Detection("person", box_at(0.1 + 0.1 * (i % 5)), 0.9)], SIZE)
        seen += [(track.track_id, track.keyframes[0].t) for track in tracker.tracks()]
        tracker.forget(t - 0.5)
    return seen


@pytest.mark.parametrize("Tracker", TRACKERS)
def test_bookkeeping_stays_bounded_after_many_short_lived_tracks(Tracker):
    tracker = Tracker(TrackerSettings())
    seen = run_appearances(tracker, 300)
    assert len({track_id for track_id, _ in seen}) == 300  # every appearance is its own track
    assert len(tracker._builder._labels) <= 5
    assert len(getattr(tracker, "_keys", {})) <= 5


@pytest.mark.parametrize("Tracker", TRACKERS)
def test_ids_are_never_reused_even_after_their_labels_are_dropped(Tracker):
    tracker = Tracker(TrackerSettings())
    first_time: dict[str, float] = {}
    for track_id, t in run_appearances(tracker, 300):
        # An id that came back for another track would show up with a different first keyframe.
        assert first_time.setdefault(track_id, t) == t, f"{track_id} was reused"
    assert len(first_time) == 300


@pytest.mark.parametrize("Tracker", TRACKERS)
def test_a_live_track_with_no_keyframes_left_keeps_its_id_and_label(Tracker):
    tracker = Tracker(TrackerSettings())
    feed(
        tracker,
        [
            (0.0, [Detection("face", box_at(0.1), 0.9)]),
            (0.1, [Detection("face", box_at(0.1), 0.9)]),
        ],
    )
    tracker.forget(0.5)  # its keyframes are gone, but it is still being tracked
    assert tracker.tracks() == []
    assert 1 in tracker._builder._labels
    feed(tracker, [(0.2, [Detection("face", box_at(0.1), 0.9)])])
    assert ids_and_counts(tracker) == [("trk_1", 1)]
    assert [track.label for track in tracker.tracks()] == ["face"]


def test_bytetrack_keeps_an_id_for_its_whole_lost_buffer_across_a_forget():
    # max_gap of 0.01 s is under one frame, so ByteTrack's lost-track buffer is one frame: 1/30 s
    # (the library counts it in frames at 30 per second). The object is re-found 0.02 s after it
    # was last returned, longer than max_gap but still inside that buffer, so it keeps trk_1. A
    # forget in between must not drop the id, or the re-found object would get a new one.
    tracker = ByteTracker(TrackerSettings(max_gap=0.01))
    feed(
        tracker,
        [
            (0.00, [Detection("person", box_at(0.1), 0.9)]),
            (0.01, [Detection("person", box_at(0.1), 0.9)]),
            (0.02, []),
            (0.025, []),
        ],
    )
    tracker.forget(0.005)  # drops the first keyframe only; the id itself must survive
    feed(tracker, [(0.03, [Detection("person", box_at(0.1), 0.9)])])
    assert [track.track_id for track in tracker.tracks()] == ["trk_1"]
    assert [k.t for k in tracker.tracks()[0].keyframes] == pytest.approx([0.01, 0.03])
