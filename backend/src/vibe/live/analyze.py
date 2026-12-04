"""Per-frame analysis for live mode (F-53): the detectors and the tracker, run as frames arrive.

``LiveAnalyzer`` is the live twin of ``vibe.modules.vision.analyze.analyze_frames``. It runs the
detectors on every ``every``-th frame it is given, counting the frames it sees rather than
``frame.index`` (the realtime driver may drop frames), and feeds those detections to the tracker.
Frames in between get no detection: the renderer interpolates boxes between keyframes, as in the
batch path.

Frames are RGB, the same as the detectors expect, so they are passed on unchanged. Detectors must
be local (``stub`` or a model on this machine) so nothing here touches the network; that is
decided where the detectors are chosen, not here.
"""

from bisect import bisect_left
from collections import deque
from collections.abc import Sequence

from vibe.contract import Track
from vibe.live.source import LiveFrame
from vibe.modules.identity import IdentityLabeler
from vibe.modules.vision.detection import Detection, Detector
from vibe.modules.vision.detectors import make_detector
from vibe.modules.vision.tracking import TRACKERS, Tracker


def _check_settings(every: int, keep: float) -> None:
    if every < 1:
        raise ValueError(f"every must be at least 1, got {every}")
    if keep <= 0:
        raise ValueError(f"keep must be more than 0 seconds, got {keep}")


class LiveAnalyzer:
    """Runs the detectors on every ``every``-th frame and the tracker on those detections (F-53).

    The first frame observed is a detection frame, then every ``every``-th frame after it. After
    each detection, the tracker forgets keyframes older than ``keep`` seconds before the frame, so
    a long stream keeps bounded memory. Errors from a detector or the tracker propagate unchanged,
    so the caller can fail closed.

    With ``identity`` (F-52), each detection frame's face and person tracks are also checked
    against the enrolled template, and ``tracks()`` carries the identities that hold at the newest
    detection. Without it, every track's identity is whatever the tracker gave (``None``), so a
    rule's ``except_identities`` spares nobody.
    """

    def __init__(
        self,
        detectors: Sequence[Detector],
        tracker: Tracker,
        *,
        every: int = 3,
        keep: float = 5.0,
        identity: IdentityLabeler | None = None,
    ) -> None:
        _check_settings(every, keep)
        if not detectors:
            raise ValueError("live analysis needs at least one detector")
        self._detectors = list(detectors)
        self._tracker = tracker
        self._every = every
        self._keep = keep
        self._identity = identity
        self._seen = 0
        self._last_detection_t: float | None = None
        self._latest_t: float | None = None
        # Stream times of the successful detections in the last ``keep`` seconds, oldest first.
        # Failed detections are not recorded, so a gap in this list is a gap in coverage.
        self._detections: deque[float] = deque()

    @classmethod
    def from_specs(
        cls,
        specs: Sequence[str],
        *,
        tracker: str = "iou",
        every: int = 3,
        keep: float = 5.0,
        identity: IdentityLabeler | None = None,
    ) -> "LiveAnalyzer":
        """Build the detectors from spec strings (as ``VisionAnalysis`` does) and the tracker by
        name. Raises ``ValueError`` for an unknown spec, tracker or setting, and ``NotInstalled``
        if a detector's package or weights are missing."""
        _check_settings(every, keep)
        kept = [spec.strip() for spec in specs if spec.strip()]
        if not kept:
            raise ValueError("live analysis needs at least one detector spec")
        if tracker not in TRACKERS:
            raise ValueError(f"unknown tracker {tracker!r}; known: {', '.join(sorted(TRACKERS))}")
        detectors = [make_detector(spec) for spec in kept]
        return cls(detectors, TRACKERS[tracker](), every=every, keep=keep, identity=identity)

    def observe(self, frame: LiveFrame) -> bool:
        """Take the next frame. Returns True when it was a detection frame.

        Frames must come in increasing ``t``. Errors propagate, and the frame-based state only
        moves on once the frame has been handled."""
        if self._latest_t is not None and frame.t <= self._latest_t:
            raise ValueError(f"frames must come in time order: {frame.t} after {self._latest_t}")
        is_detection = self._seen % self._every == 0
        self._seen += 1
        if is_detection:
            self._detect(frame)
        self._latest_t = frame.t
        return is_detection

    def _detect(self, frame: LiveFrame) -> None:
        height, width = frame.image.shape[:2]
        found: list[Detection] = []
        for detector in self._detectors:
            found.extend(detector.detect(frame.image))
        self._tracker.update(frame.t, found, (width, height))
        self._tracker.forget(frame.t - self._keep)
        if self._identity is not None:
            self._identity.observe(frame.t, frame.image, self._tracker.tracks())
        self._last_detection_t = frame.t
        self._detections.append(frame.t)
        cutoff = frame.t - self._keep  # the same window the tracker just forgot before
        while self._detections and self._detections[0] < cutoff:
            self._detections.popleft()

    def next_detection_at_or_after(self, t: float) -> float | None:
        """Stream time of the earliest successful detection at or after ``t``, or None if there is
        none yet. Only the last ``keep`` seconds of detections are remembered, so an answer is
        never earlier than that; a ``t`` older than that may get a later detection back, which
        for the pipeline's check only ever means a frame is masked, never shown. ``LivePipeline``
        makes sure ``keep`` covers the frames it asks about (``keep >= delay + hold + 1``)."""
        i = bisect_left(self._detections, t)
        return self._detections[i] if i < len(self._detections) else None

    def tracks(self) -> list[Track]:
        """The tracks as they stand now (keyframes only on detection frames), with identities
        when an identity labeler is set."""
        tracks = self._tracker.tracks()
        if self._identity is None:
            return tracks
        return self._identity.label(tracks, self._last_detection_t)

    @property
    def identity(self) -> IdentityLabeler | None:
        """The identity labeler (F-52), if one is set."""
        return self._identity

    @property
    def labels(self) -> frozenset[str]:
        """The labels the configured detectors can return, for rule coverage checks. A detector
        with an open set of labels (``labels is None``, e.g. ``yoloe`` with prompts) adds nothing
        here, so a rule about its labels is reported as not covered rather than assumed covered."""
        found: set[str] = set()
        for detector in self._detectors:
            if detector.labels is not None:
                found |= detector.labels
        return frozenset(found)

    @property
    def every(self) -> int:
        """Detectors run on every this-many-th frame the analyser sees."""
        return self._every

    @property
    def keep(self) -> float:
        """How many seconds of keyframes the tracker keeps behind the newest detection."""
        return self._keep

    @property
    def last_detection_t(self) -> float | None:
        """Stream time of the newest frame the detectors ran on, or None before the first."""
        return self._last_detection_t

    @property
    def latest_t(self) -> float | None:
        """Stream time of the newest frame observed at all, or None before the first."""
        return self._latest_t
