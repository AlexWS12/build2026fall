"""Linking detections across frames into contract tracks (F-10).

A tracker gets one sampled frame at a time (``update``) and, at the end, returns ``Track``s with
one keyframe per detection. Between keyframes the renderer and the benchmark interpolate, so a
face missed for a few frames is still covered as long as its track continues.

Privacy fails closed here too: faces and plates are kept at a much lower confidence than other
labels, low-confidence keyframes are marked ``uncertain`` (masked with extra padding and flagged
for review) instead of dropped, and a detection the tracker can't link starts its own track, which
later detections of the same object continue.
"""

from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np
from pydantic import Field

from vibe.contract import Keyframe, Track
from vibe.contract.common import Model
from vibe.contract.tracks import KeyframeState
from vibe.modules.vision.detection import Box, Detection, NotInstalled, iou, normalize_box

PRIVACY_LABELS = frozenset({"face", "license_plate"})
"""Labels where a miss leaks something private, so they're kept at ``min_conf_privacy``."""


class TrackerSettings(Model):
    """Everything that changes which tracks come out. It's hashed into the cache key.

    The defaults are starting points to tune with the F-09 benchmark, not measured values.
    """

    min_conf: float = Field(default=0.3, ge=0, le=1, description="Drop weaker detections.")
    min_conf_privacy: float = Field(
        default=0.1, ge=0, le=1, description="The same for faces and plates (fail closed)."
    )
    uncertain_below: float = Field(
        default=0.5, ge=0, le=1, description="Keyframes under this are marked uncertain."
    )
    iou_match: float = Field(
        default=0.3, ge=0, le=1, description="Overlap needed to continue a track."
    )
    max_gap: float = Field(
        default=1.0, gt=0, description="Seconds a track may go undetected and still continue."
    )

    def keeps(self, d: Detection) -> bool:
        floor = self.min_conf_privacy if d.label in PRIVACY_LABELS else self.min_conf
        return d.conf >= floor

    def state(self, conf: float) -> KeyframeState:
        return "detected" if conf >= self.uncertain_below else "uncertain"


class Tracker(Protocol):
    name: str
    settings: TrackerSettings

    def update(self, t: float, detections: Sequence[Detection], size: tuple[int, int]) -> None:
        """The detections of the frame at ``t`` seconds (increasing), ``size`` = (width, height)."""
        ...

    def tracks(self) -> list[Track]: ...

    def forget(self, before: float) -> None:
        """Drop keyframes older than ``before`` seconds (live mode, F-53), so a long stream
        doesn't keep every keyframe it ever saw. Linking carries on from the live state, so
        tracks keep their ids and can continue after a forget. Optional for the batch path."""
        ...


class _TrackBuilder:
    """Collects keyframes per track and numbers tracks ``trk_1``, ``trk_2``... by first sighting,
    so the same video and settings always give the same ids."""

    def __init__(self, settings: TrackerSettings) -> None:
        self._settings = settings
        self._labels: dict[int, str] = {}
        self._keyframes: dict[int, list[Keyframe]] = defaultdict(list)
        self._next_key = 1  # a counter, not len(_labels): forget can remove labels

    def new(self, label: str) -> int:
        key = self._next_key
        self._next_key += 1
        self._labels[key] = label
        return key

    def add(self, key: int, t: float, d: Detection) -> None:
        self._keyframes[key].append(
            Keyframe(t=t, box=d.box, conf=round(d.conf, 4), state=self._settings.state(d.conf))
        )

    def forget(self, before: float, keep_ids: Collection[int] | None = None) -> None:
        """Drop keyframes with ``t < before`` from every track (live mode, F-53). Ids are never
        reused: ``new`` counts on, even past tracks whose label was dropped. A track left with no
        keyframes is left out of ``tracks()`` (a ``Track`` needs at least one keyframe) until its
        next keyframe comes in under the same id.

        ``keep_ids`` are the keys that can still get keyframes (the linker's live tracks, and the
        ones a tracker still maps ids to). A track with no keyframes left whose key is not in
        ``keep_ids`` loses its label too, so ``_labels`` stays bounded on a long stream. ``None``
        keeps every label."""
        for key in list(self._keyframes):
            kept = [k for k in self._keyframes[key] if k.t >= before]
            if kept:
                self._keyframes[key] = kept
            else:
                del self._keyframes[key]
        if keep_ids is None:
            return
        for key in list(self._labels):
            if key not in self._keyframes and key not in keep_ids:
                del self._labels[key]

    def tracks(self) -> list[Track]:
        return [
            Track(
                track_id=f"trk_{key}",
                label=label,
                source="detector",
                keyframes=self._keyframes[key],
            )
            for key, label in self._labels.items()
            if self._keyframes.get(key)
        ]


def _check_time(last: float | None, t: float) -> None:
    if last is not None and t <= last:
        raise ValueError(f"frames must come in time order: {t} after {last}")


@dataclass
class _Live:
    key: int
    label: str
    box: Box
    t: float
    velocity: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    """Box change per second, from the last two keyframes."""

    def predict(self, t: float) -> Box:
        dt = t - self.t
        x1, y1, x2, y2 = (c + v * dt for c, v in zip(self.box, self.velocity, strict=True))
        return (x1, y1, x2, y2)

    def move(self, t: float, box: Box) -> None:
        dt = t - self.t
        self.velocity = tuple((n - o) / dt for n, o in zip(box, self.box, strict=True))  # type: ignore[assignment]
        self.box, self.t = box, t


class _Linker:
    """Greedy overlap matching with a constant-velocity guess: continues a live track with the
    detection that overlaps its predicted box most, and starts a new track for the rest. Each
    label is linked separately (a face never continues a person's track)."""

    def __init__(self, settings: TrackerSettings, builder: _TrackBuilder) -> None:
        self._settings = settings
        self._builder = builder
        self._live: list[_Live] = []

    def live_keys(self) -> set[int]:
        """The keys of the tracks this linker may still extend."""
        return {lv.key for lv in self._live}

    def link(self, t: float, detections: Sequence[Detection]) -> None:
        """Link the detections of the frame at ``t`` (already filtered with ``keeps``). Call it
        on every frame, even with none, so tracks that went unseen for ``max_gap`` end."""
        s = self._settings
        self._live = [lv for lv in self._live if t - lv.t <= s.max_gap]
        pairs = []
        for li, lv in enumerate(self._live):
            guess = lv.predict(t)
            for di, d in enumerate(detections):
                if d.label == lv.label and (overlap := iou(guess, d.box)) >= s.iou_match:
                    pairs.append((overlap, li, di))
        used_live: set[int] = set()
        used_det: set[int] = set()
        for _, li, di in sorted(pairs, key=lambda p: (-p[0], p[1], p[2])):
            if li in used_live or di in used_det:
                continue
            used_live.add(li)
            used_det.add(di)
            lv, d = self._live[li], detections[di]
            lv.move(t, d.box)
            self._builder.add(lv.key, t, d)

        for di, d in enumerate(detections):
            if di not in used_det:
                lv = _Live(key=self._builder.new(d.label), label=d.label, box=d.box, t=t)
                self._live.append(lv)
                self._builder.add(lv.key, t, d)

    def take_over(self, t: float, label: str, box: Box, threshold: float) -> int | None:
        """Hand the live ``label`` track that ``box`` covers most (at least ``threshold``) to
        another tracker: it stops being extended here, and its key is returned so the other
        tracker continues the same track. ``None`` if no live track is covered enough."""
        best: tuple[float, int] | None = None
        for i, lv in enumerate(self._live):
            if lv.label == label and (overlap := iou(lv.predict(t), box)) >= threshold:
                if best is None or overlap > best[0]:
                    best = (overlap, i)
        if best is None:
            return None
        return self._live.pop(best[1]).key

    def retire_covered(self, t: float, label: str, boxes: Sequence[Box], threshold: float) -> None:
        """Stop extending live ``label`` tracks that one of ``boxes`` now covers: another tracker
        has taken over that object, so continuing both would only draw it twice."""
        self._live = [
            lv
            for lv in self._live
            if lv.label != label or all(iou(lv.predict(t), b) < threshold for b in boxes)
        ]


class IouTracker:
    """Greedy overlap matching with a constant-velocity guess. No packages, fully deterministic.

    The baseline every other tracker is compared with, and what tests and the stub use.
    """

    name = "iou"

    def __init__(self, settings: TrackerSettings | None = None) -> None:
        self.settings = settings or TrackerSettings()
        self._builder = _TrackBuilder(self.settings)
        self._linker = _Linker(self.settings, self._builder)
        self._last_t: float | None = None

    def update(self, t: float, detections: Sequence[Detection], size: tuple[int, int]) -> None:
        _check_time(self._last_t, t)
        self._last_t = t
        self._linker.link(t, [d for d in detections if self.settings.keeps(d)])

    def tracks(self) -> list[Track]:
        return self._builder.tracks()

    def forget(self, before: float) -> None:
        """Live mode (F-53): drop keyframes older than ``before``. Linking uses the live state
        (last box, velocity), not these keyframes, so tracks keep going after a forget. Labels
        of tracks that are neither linked live nor left with keyframes are dropped."""
        self._builder.forget(before, keep_ids=self._linker.live_keys())


class ByteTracker:
    """ByteTrack from Roboflow ``trackers`` (Apache 2.0; D-015), one instance per label.

    Run against ``trackers`` 2.7.0 and ``supervision`` 0.31.5 (see the handoff); the API can
    change between versions. Install with ``uv pip install trackers supervision`` (``rfdetr``
    pulls both in). Not BoxMOT: that one is AGPL. The unit tests run it against a stand-in for
    the library, which checks this glue code and nothing about ByteTrack.

    ByteTrack confirms a track only after a few sightings, and ignores weak detections. Privacy
    fails closed, so every kept detection it didn't return is linked by overlap (the same
    matching as ``IouTracker``) into a stand-in track. When ByteTrack confirms a new track over
    a stand-in, it continues the stand-in (same track id), so the frames before confirmation
    belong to the track that follows. A stand-in no new ByteTrack track takes over ends once a
    returned box covers it, as before.

    Version 2: before it, each stand-in stayed a separate short track (often one keyframe at the
    start of the clip), which the description judge can't answer for (unsure, so masked) and the
    renderer kept masking at its last box for the rest of the clip.

    ``max_gap`` also sets ByteTrack's lost-track buffer, in seconds (each update carries its
    timestamp), so it means the same with any ``--every N``. ``iou_match`` configures only the
    fallback linking; ByteTrack's own matching and thresholds (it starts a track from a detection
    of at least 0.7 confidence) stay at the library's defaults. Tuning them is for the benchmark.
    """

    name = "bytetrack"
    version = 2
    """In the tracks cache key (``cache.tracks_key``): bump it when the glue's output changes."""
    CONFIRMED_OVERLAP = 0.5
    """A kept detection this much covered by a returned box counts as confirmed."""

    def __init__(self, settings: TrackerSettings | None = None) -> None:
        try:
            import supervision as sv
            from trackers import ByteTrackTracker
        except ImportError as e:
            raise NotInstalled(
                f"the bytetrack tracker needs `uv pip install trackers supervision` ({e})"
            ) from e
        self._sv = sv
        self.settings = settings or TrackerSettings()
        # With a timestamp on every update, ByteTrack measures its buffer in seconds:
        # lost_track_buffer / 30 s (trackers 2.7). So max_gap seconds = max_gap * 30, whatever
        # the stride, and the Kalman step is the real elapsed time.
        buffer = max(1, round(self.settings.max_gap * 30))
        self._lost_buffer_s = buffer / 30.0
        """ByteTrack's lost-track buffer in seconds: ``buffer`` frames at the 30 per second the
        library counts in. It is a little longer than ``max_gap`` when the rounding goes up, or
        when ``max_gap`` is under one frame, so ``forget`` keeps ids for the longer of the two."""
        self._make = lambda: ByteTrackTracker(lost_track_buffer=buffer)
        self._builder = _TrackBuilder(self.settings)
        self._linker = _Linker(self.settings, self._builder)
        self._per_label: dict[str, Any] = {}
        self._keys: dict[tuple[str, int], int] = {}
        self._seen: dict[tuple[str, int], float] = {}
        """When each ByteTrack id was last returned, so ``forget`` can drop ids it has lost."""
        self._last_t: float | None = None

    def update(self, t: float, detections: Sequence[Detection], size: tuple[int, int]) -> None:
        _check_time(self._last_t, t)
        self._last_t = t
        sv, (width, height) = self._sv, size
        by_label: dict[str, list[Detection]] = defaultdict(list)
        for d in detections:
            if self.settings.keeps(d):
                by_label[d.label].append(d)
        unconfirmed: list[Detection] = []
        # Labels seen before get an empty update too, so their tracks age like ByteTrack expects.
        for label in sorted(set(by_label) | set(self._per_label)):
            dets = by_label.get(label, [])
            tracker = self._per_label.setdefault(label, self._make())
            if dets:
                xyxy = np.array(
                    [[x1 * width, y1 * height, x2 * width, y2 * height] for x1, y1, x2, y2 in
                     (d.box for d in dets)],
                    dtype=np.float32,
                )  # fmt: skip
                inputs = sv.Detections(
                    xyxy=xyxy,
                    confidence=np.array([d.conf for d in dets], dtype=np.float32),
                    class_id=np.zeros(len(dets), dtype=int),
                )
            else:
                inputs = sv.Detections.empty()
            out = tracker.update(inputs, timestamp=t)
            unconfirmed += self._collect(label, t, dets, out, width, height)
        self._linker.link(t, unconfirmed)

    def _collect(
        self, label: str, t: float, dets: list[Detection], out: Any, width: int, height: int
    ) -> list[Detection]:
        """Add what ByteTrack returned as keyframes. Return the kept detections it didn't."""
        returned: list[Box] = []
        ids = getattr(out, "tracker_id", None)
        for i in range(len(out)):
            tid = None if ids is None else int(ids[i])
            box = normalize_box(*out.xyxy[i], width, height)
            if tid is None or tid < 0 or box is None:
                continue
            conf = float(out.confidence[i]) if out.confidence is not None else 0.0
            key = self._keys.get((label, tid))
            if key is None:
                # A newly confirmed track continues the stand-in that was covering the object.
                key = self._linker.take_over(t, label, box, self.CONFIRMED_OVERLAP)
                if key is None:
                    key = self._builder.new(label)
                self._keys[(label, tid)] = key
            self._seen[(label, tid)] = t
            self._builder.add(key, t, Detection(label, box, conf))
            returned.append(box)
        self._linker.retire_covered(t, label, returned, self.CONFIRMED_OVERLAP)
        return [
            d for d in dets if not any(iou(d.box, b) >= self.CONFIRMED_OVERLAP for b in returned)
        ]

    def tracks(self) -> list[Track]:
        return self._builder.tracks()

    def forget(self, before: float) -> None:
        """Live mode (F-53): drop keyframes older than ``before``. A track that continues keeps
        its id: the ids ByteTrack still holds (returned within its lost-track buffer) stay in
        ``_keys``, and so do the live stand-ins. Ids it has lost for longer are dropped from
        ``_keys``, and so are the labels of tracks left with no keyframes."""
        if self._last_t is not None:
            # Keep an id as long as ByteTrack might still re-find it: the longer of max_gap and
            # its lost-track buffer, so a re-found id never gets a new key.
            gone_before = self._last_t - max(self.settings.max_gap, self._lost_buffer_s)
            for pair, seen in list(self._seen.items()):
                if seen < gone_before:
                    del self._seen[pair]
                    self._keys.pop(pair, None)
        keep = self._linker.live_keys() | set(self._keys.values())
        self._builder.forget(before, keep_ids=keep)


TRACKERS: dict[str, type[IouTracker] | type[ByteTracker]] = {
    "iou": IouTracker,
    "bytetrack": ByteTracker,
}
