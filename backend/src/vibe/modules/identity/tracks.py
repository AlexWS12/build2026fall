"""Give tracks an identity (F-52): which face and person tracks are the enrolled person.

``IdentityLabeler`` collects evidence per track on detection frames, then labels tracks when the
renderer asks. The renderer spares a track only when its ``identity`` is in a rule's
``except_identities`` (``render.frame``), so every doubt here ends as ``identity=None``: masked.

**Faces.** On each detection frame, every face track detected on that frame is embedded and
compared with the template (cosine similarity):

- ``match``: at least ``accept``;
- ``no_match``: below ``reject``. A no-match *taints* the track for good: a tracker that swapped
  two people onto one id must never carry the enrolled identity to someone else;
- anything in between, a low-confidence detection, or a face the embedder can't use: ``unsure``,
  which adds nothing.

A face track is the enrolled person when it has ``min_matches`` matches, no taint, and its latest
match is at most ``max_age`` seconds older than the newest detection frame. So a face that stops
being checked (turned away, lost) goes back to masked after ``max_age``.

**People.** A rule on ``person`` needs the person track's identity, so a person takes its evidence
from the face in its head area (the face's centre in the person box's top ``head`` fraction).
Only an unambiguous pairing counts: one face in that person's head area, and that face in no other
person's. Two or more faces in one head area taint the person (the box may hold two people). A
person with no face on a frame gets no evidence, and loses the identity after ``max_age``.

The thresholds are SFace's published cosine threshold (0.363, OpenCV Zoo) and untuned guesses for
the rest. They need measuring on consented clips (``vibe.benchmark``) before anyone relies on
them. Embeddings are compared in memory and dropped (D-017).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np

from vibe.contract import Track
from vibe.modules.identity.embedder import Embedder
from vibe.modules.identity.template import Template
from vibe.modules.vision.detection import Box

Verdict = Literal["match", "no_match", "unsure"]


@dataclass(frozen=True)
class MatchSettings:
    accept: float = 0.363
    """Cosine similarity at or above which a face is the enrolled person (SFace's published
    threshold)."""
    reject: float = 0.2
    """Below this, a face is someone else and its track is tainted. Not tuned yet."""
    min_matches: int = 2
    """Matches a track needs before it counts as the enrolled person."""
    max_age: float = 1.0
    """Seconds a track keeps its identity after its latest match."""
    head: float = 0.4
    """The top fraction of a person box where their face's centre must be."""

    def __post_init__(self) -> None:
        if not -1.0 <= self.reject <= self.accept <= 1.0:
            raise ValueError(f"need -1 <= reject <= accept <= 1, got {self.reject}, {self.accept}")
        if self.min_matches < 1:
            raise ValueError(f"min_matches must be at least 1, got {self.min_matches}")
        if self.max_age <= 0:
            raise ValueError(f"max_age must be more than 0 seconds, got {self.max_age}")
        if not 0 < self.head <= 1:
            raise ValueError(f"head must be in (0, 1], got {self.head}")


@dataclass
class _Evidence:
    matches: int = 0
    tainted: bool = False
    last_match: float | None = None
    since: float | None = None
    """When the track first had enough matches to count as the enrolled person."""

    def add(self, verdict: Verdict, t: float, min_matches: int = 1) -> None:
        if verdict == "match":
            self.matches += 1
            self.last_match = t
            if self.since is None and self.matches >= min_matches:
                self.since = t
        elif verdict == "no_match":
            self.tainted = True

    def holds(self, now: float, s: MatchSettings) -> bool:
        return (
            not self.tainted
            and self.matches >= s.min_matches
            and self.last_match is not None
            and now - self.last_match <= s.max_age
        )


def in_head(face: Box, person: Box, head: float) -> bool:
    """True when the face's centre is inside the person box's top ``head`` fraction."""
    cx, cy = (face[0] + face[2]) / 2, (face[1] + face[3]) / 2
    px1, py1, px2, py2 = person
    return px1 <= cx <= px2 and py1 <= cy <= py1 + (py2 - py1) * head


def score_verdict(score: float, settings: MatchSettings) -> Verdict:
    """A cosine similarity with the template as a verdict: at least ``accept`` is a match,
    below ``reject`` is someone else, anything in between is unsure."""
    if score >= settings.accept:
        return "match"
    if score < settings.reject:
        return "no_match"
    return "unsure"


def face_verdict(
    embedder: Embedder,
    template: Template,
    image: np.ndarray,
    box: Box,
    state: str,
    settings: MatchSettings,
) -> Verdict:
    """One face box of one RGB frame checked against the template. A keyframe no model saw
    (``state`` other than ``detected``) or a face the embedder can't use is unsure. Live mode
    (``IdentityLabeler``) and videos (``offline``) check faces with this."""
    vector = None if state != "detected" else embedder.embed(image, box)
    if vector is None:
        return "unsure"
    return score_verdict(float(vector @ template.vector), settings)


def pair_faces(
    faces: Mapping[str, tuple[Box, Verdict]], people: Mapping[str, Box], head: float
) -> dict[str, Verdict]:
    """Each person's verdict on one frame, from the face in their head area (see the module
    docstring): ``faces`` and ``people`` are the face and person boxes on that frame by track
    id. A person with no face in their head area gets no entry (no evidence either way); two
    or more faces there is ``no_match``; a match whose face is also in another person's head
    area is ``unsure``."""
    homes = {
        face_id: [pid for pid, pbox in people.items() if in_head(fbox, pbox, head)]
        for face_id, (fbox, _) in faces.items()
    }
    out: dict[str, Verdict] = {}
    for person_id in people:
        inside = [face_id for face_id, home in homes.items() if person_id in home]
        if not inside:
            continue  # no face seen on this person this time: no evidence either way
        if len(inside) > 1:
            out[person_id] = "no_match"  # two faces in one head area
            continue
        verdict = faces[inside[0]][1]
        if verdict == "match" and len(homes[inside[0]]) > 1:
            verdict = "unsure"  # the face could belong to either person
        out[person_id] = verdict
    return out


@dataclass
class IdentityStats:
    checks: int = 0
    matches: int = 0
    no_matches: int = 0
    unsure: int = 0


class IdentityLabeler:
    """Evidence per track for one enrolled template; see the module docstring."""

    def __init__(
        self, template: Template, embedder: Embedder, settings: MatchSettings | None = None
    ) -> None:
        if template.embedder != embedder.name:
            raise ValueError(
                f"{template.identity} was enrolled with {template.embedder}, not {embedder.name}; "
                "enroll again with this embedder"
            )
        self._template = template
        self._embedder = embedder
        self._settings = settings or MatchSettings()
        self._evidence: dict[str, _Evidence] = {}
        self.stats = IdentityStats()

    @property
    def identity(self) -> str:
        return self._template.identity

    def _verdict(self, image: np.ndarray, box: Box, state: str) -> Verdict:
        self.stats.checks += 1
        verdict = face_verdict(self._embedder, self._template, image, box, state, self._settings)
        if verdict == "match":
            self.stats.matches += 1
        elif verdict == "no_match":
            self.stats.no_matches += 1
        else:
            self.stats.unsure += 1
        return verdict

    def _add(self, track_id: str, verdict: Verdict, t: float) -> None:
        self._evidence.setdefault(track_id, _Evidence()).add(verdict, t, self._settings.min_matches)

    def observe(self, t: float, image: np.ndarray, tracks: Sequence[Track]) -> None:
        """Check the face and person tracks detected at ``t`` (their newest keyframe is at
        ``t``) against the template, in the RGB ``image`` of that frame. Forgets tracks that
        are no longer in ``tracks``."""
        faces: dict[str, tuple[Box, Verdict]] = {}
        people: dict[str, Box] = {}
        for track in tracks:
            key = track.keyframes[-1]
            if key.t != t:
                continue
            if track.label == "face":
                verdict = self._verdict(image, key.box, key.state)
                faces[track.track_id] = (key.box, verdict)
                self._add(track.track_id, verdict, t)
            elif track.label == "person":
                people[track.track_id] = key.box

        for person_id, verdict in pair_faces(faces, people, self._settings.head).items():
            self._add(person_id, verdict, t)

        live = {track.track_id for track in tracks}
        for track_id in [k for k in self._evidence if k not in live]:
            del self._evidence[track_id]

    def label(self, tracks: Sequence[Track], now: float | None) -> list[Track]:
        """``tracks`` with ``identity`` set to the template's id where the evidence holds at
        ``now`` (the newest detection time), and ``None`` everywhere else, including any identity
        the tracks came in with."""
        out = []
        for track in tracks:
            evidence = self._evidence.get(track.track_id)
            holds = now is not None and evidence is not None and evidence.holds(now, self._settings)
            if not holds:
                out.append(track if track.identity is None else track.model_copy(
                    update={"identity": None}
                ))  # fmt: skip
                continue
            # The identity holds from the match that confirmed it, not backwards: the tracker
            # may have given this id to someone else before (the live pipeline still renders
            # frames from then). Earlier keyframes stay a track with no identity, so they stay
            # masked; the renderer merges tracks that share an id.
            assert evidence is not None and evidence.since is not None
            before = [k for k in track.keyframes if k.t < evidence.since]
            after = [k for k in track.keyframes if k.t >= evidence.since]
            if before:
                out.append(track.model_copy(update={"keyframes": before, "identity": None}))
            if after:
                identified = {"keyframes": after, "identity": self._template.identity}
                out.append(track.model_copy(update=identified))
        return out


__all__ = [
    "IdentityLabeler",
    "IdentityStats",
    "MatchSettings",
    "Verdict",
    "face_verdict",
    "in_head",
    "pair_faces",
    "score_verdict",
]
