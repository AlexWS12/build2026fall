"""Identity on a video (F-52 outside live mode): which analysed tracks are the enrolled person?

    tracks + video + template ──► a few face checks per track ──► yes / no / unsure per track
                                    toolbox ``tracks_not_matching_identity`` ◄──┘

"Blur everyone except me" in the editor. The video's analysis (F-10) already has the face and
person tracks; this checks each one against the face enrolled with ``python -m
vibe.modules.identity enroll ... --id id_me``, with the same code live mode uses
(``tracks.face_verdict`` for a face, ``tracks.pair_faces`` for a person, ``MatchSettings``'s
thresholds). Only the tracks that are surely that person are left visible: everything else,
unsure included, is masked.

**What is checked.** Up to ``OfflineSettings.checks`` keyframes a model saw (``detected``) per
track, spread over the track, first and last included. A face track's check is its own face box
on that frame; a person track's is the face in its head area on that frame (``pair_faces``),
and a person with no face there counts as an unsure check. ``tracked``, ``uncertain`` and
hand-drawn keyframes aren't checked (their box may not hold the face), so a track with none of
``detected`` is unsure.

**The verdict, per track, for the whole track** (a mask covers a track's whole time, so there is
no "it was me until 0:12"):

- ``no``: any check is a no-match (below ``reject``). Like live mode's taint: a tracker that
  swapped two people onto one id must never carry the enrolled identity to someone else.
- ``yes``: at least ``min_matches`` matches, and matches in at least ``min_share`` of the checks.
- ``unsure``: everything else (too few checks, mostly unusable faces, borderline scores).

These are starting points, not measured: the thresholds are SFace's published one (0.363) and
F-52's untuned guesses, and nobody has measured false accepts on a video yet.

**Backends** (``VIBE_BACKEND``): ``stub`` checks with the mean-colour stub embedder, so tests
run without a GPU or weights; ``local`` and ``remote`` both use SFace on this machine's CPU.
Remote doesn't send anything anywhere: the template is biometric and never leaves this machine
(D-017), and comparing it is cheap.

**Cache.** Verdicts (never embeddings) are kept per enrolled identity and video in the local
identity folder, ``<VIBE_IDENTITY_DIR>/matches/<id>/<video sha256>.json`` (mode 600), not in the
shared analysis cache, which refuses identity data (D-017). The key covers the template, the
embedder, the settings and every track of the video, so re-enrolling or re-analysing checks
again. ``template.remove`` deletes them with the template. Nothing here calls the network.
"""

import hashlib
import json
import logging
import math
import os
import tempfile
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

import numpy as np

from vibe.config import Backend, model_backend
from vibe.contract import Keyframe, Track
from vibe.modules.cache import settings_digest
from vibe.modules.identity.embedder import Embedder, StubEmbedder, make_embedder
from vibe.modules.identity.template import Template, identity_dir, load
from vibe.modules.identity.tracks import MatchSettings, Verdict, face_verdict, pair_faces
from vibe.modules.vision.detection import Box, NotInstalled
from vibe.storage import Project, Storage
from vibe.toolbox.context import IdentityError

logger = logging.getLogger(__name__)

TrackVerdict = Literal["yes", "no", "unsure"]
"""Same three values as ``vibe.toolbox.context.Verdict``: ``yes`` is the enrolled person."""

VERSION = 1
"""In every cache key. Bump it when what a check looks at, or how verdicts combine, changes."""

MATCHES = "matches"
"""The cache's folder inside the identity folder."""

ENROLL_HINT = (
    "enroll once from a few seconds of video with only you in it: `uv run python -m "
    "vibe.modules.identity enroll <your video, or webcam:0> --id {identity}` in backend/, then "
    "ask again"
)


@dataclass(frozen=True)
class OfflineSettings:
    checks: int = 12
    """Detected keyframes checked per track, at most."""
    min_share: float = 0.5
    """The share of a track's checks that must be matches for it to be the enrolled person.
    Unsure checks count against it: a track seen clearly only once in a while stays masked."""

    def __post_init__(self) -> None:
        if self.checks < 1:
            raise ValueError(f"checks must be at least 1, got {self.checks}")
        if not 0 < self.min_share <= 1:
            raise ValueError(f"min_share must be in (0, 1], got {self.min_share}")


@dataclass
class TrackChecks:
    """What the checks of one track found."""

    checks: int = 0
    matches: int = 0
    no_matches: int = 0

    def add(self, verdict: Verdict) -> None:
        self.checks += 1
        if verdict == "match":
            self.matches += 1
        elif verdict == "no_match":
            self.no_matches += 1

    def verdict(self, match: MatchSettings, offline: OfflineSettings) -> TrackVerdict:
        if self.no_matches:
            return "no"
        needed = max(match.min_matches, math.ceil(offline.min_share * self.checks))
        return "yes" if self.checks and self.matches >= needed else "unsure"


def sample_checks(track: Track, checks: int) -> list[Keyframe]:
    """Up to ``checks`` of the track's ``detected`` keyframes, spread evenly, first and last
    included (a tracker swap near either end is caught too)."""
    seen = [k for k in track.keyframes if k.state == "detected"]
    if len(seen) <= checks:
        return seen
    if checks == 1:
        return [seen[len(seen) // 2]]
    picks = sorted({round(i * (len(seen) - 1) / (checks - 1)) for i in range(checks)})
    return [seen[i] for i in picks]


Frames = Callable[[Sequence[float]], Iterable[tuple[float, np.ndarray | None]]]
"""Reads the RGB frames at the given times (sorted), yielding ``(t, image)``; ``None`` for a time
with no frame (past the end of the video)."""


def match_tracks(
    tracks: Sequence[Track],
    scene: Sequence[Track],
    frames: Frames,
    template: Template,
    embedder: Embedder,
    settings: MatchSettings | None = None,
    offline: OfflineSettings | None = None,
) -> dict[str, TrackChecks]:
    """The checks of every track in ``tracks`` against ``template`` (see the module docstring).

    ``scene`` is every track of the video: a person's check needs the faces on that frame, and a
    face shared by two people's head areas is unsure. Each needed frame is read once."""
    settings = settings or MatchSettings()
    offline = offline or OfflineSettings()
    if template.embedder != embedder.name:
        raise ValueError(
            f"{template.identity} was enrolled with {template.embedder}, not {embedder.name}"
        )
    everything = {t.track_id: t for t in (*scene, *tracks)}
    at: dict[str, dict[float, Keyframe]] = {
        track_id: {k.t: k for k in track.keyframes}
        for track_id, track in everything.items()
        if track.label in ("face", "person")
    }
    found = {t.track_id: TrackChecks() for t in tracks}
    wanted: dict[float, list[Track]] = {}
    for track in tracks:
        for key in sample_checks(track, offline.checks):
            wanted.setdefault(key.t, []).append(track)

    for t, image in frames(sorted(wanted)):
        if image is None:  # no frame shows the target then: nothing was seen
            for track in wanted[t]:
                found[track.track_id].add("unsure")
            continue
        on_frame = {track_id: keys[t] for track_id, keys in at.items() if t in keys}
        # Every face on the frame when a person is checked (pairing needs them all), else only
        # the faces asked about.
        pairing = any(track.label == "person" for track in wanted[t])
        asked = {track.track_id for track in wanted[t]}
        faces: dict[str, tuple[Box, Verdict]] = {}
        people: dict[str, Box] = {}
        for track_id, key in on_frame.items():
            if everything[track_id].label == "person":
                people[track_id] = key.box
            elif pairing or track_id in asked:
                verdict = face_verdict(embedder, template, image, key.box, key.state, settings)
                faces[track_id] = (key.box, verdict)
        paired = pair_faces(faces, people, settings.head)
        for track in wanted[t]:
            if track.label == "face":
                found[track.track_id].add(faces[track.track_id][1])
            elif track.label == "person":
                found[track.track_id].add(paired.get(track.track_id, "unsure"))
            else:  # a label identity can't check (a plate, a hand-drawn "object"): unsure
                found[track.track_id].add("unsure")
    return found


def read_frames(video: Path) -> Frames:
    """``Frames`` from a video file, in order, each frame decoded once."""
    from vibe.video import VideoReader  # media code only when a video is read

    def frames(times: Sequence[float]) -> Iterator[tuple[float, np.ndarray | None]]:
        with VideoReader(video) as reader:
            last: tuple[int, np.ndarray] | None = None
            for t in times:
                if t >= reader.index.end:
                    yield t, None
                    continue
                index = reader.index.frame_at(t)
                if last is None or last[0] != index:
                    last = (index, reader.read(index).image)
                yield t, last[1]

    return frames


def embedder_for(backend: Backend | None = None) -> Embedder:
    """The embedder ``VIBE_BACKEND`` asks for: the colour stub for ``stub``, SFace on this
    machine for ``local`` and ``remote`` (biometric data stays here, D-017)."""
    backend = backend or model_backend()
    if backend == "stub":
        return StubEmbedder()
    try:
        return make_embedder("sface")
    except NotInstalled as e:
        logger.warning("identity embedder unavailable: %s", e)
        raise IdentityError(
            "checking faces needs the SFace and YuNet weights on this server: run `uv run "
            "python -m vibe.modules download sface` and `... download yunet` in backend/"
        ) from e


def _flag(embedder: str) -> str:
    """The enroll CLI's ``--embedder`` value for an embedder's name."""
    return "stub" if embedder == StubEmbedder.name else "sface"


def template_digest(template: Template) -> str:
    """Changes when the template does (re-enrolled), without storing the template."""
    data = np.asarray(template.vector, dtype=np.float32).tobytes() + template.embedder.encode()
    return hashlib.sha256(data).hexdigest()[:16]


def scene_digest(scene: Sequence[Track]) -> str:
    """Changes when any track of the video does (re-analysed, a box drawn or corrected)."""
    return settings_digest(
        sorted(
            [
                t.track_id,
                t.label,
                [[k.t, list(k.box), k.state] for k in t.keyframes],
            ]
            for t in scene
        )
    )


@dataclass
class VideoIdentity:
    """Answers the toolbox's identity questions for one video (``ToolContext.identity``),
    through the local cache. ``locate`` gives the video's sha256 and file when first needed, so
    building one reads nothing."""

    locate: Callable[[], tuple[str, Path]]
    embedder: Embedder | None = None
    folder: Path | None = None
    settings: MatchSettings = field(default_factory=MatchSettings)
    offline: OfflineSettings = field(default_factory=OfflineSettings)
    frames: Callable[[Path], Frames] = read_frames

    def _template(self, identity: str) -> Template:
        try:
            return load(identity, self.folder)
        except FileNotFoundError:
            raise IdentityError(
                f"no face is enrolled as {identity} on this machine, so I can't tell you apart "
                f"from anyone else. To fix it, {ENROLL_HINT.format(identity=identity)}"
            ) from None
        except (ValueError, OSError) as e:  # a bad id, or a damaged file
            logger.warning("identity %s can't be loaded: %s", identity, e)
            raise IdentityError(
                f"the face enrolled as {identity} can't be used. To fix it, "
                f"{ENROLL_HINT.format(identity=identity)}"
            ) from e

    def _embedder(self, template: Template) -> Embedder:
        if self.embedder is None:
            self.embedder = embedder_for()
        if template.embedder != self.embedder.name:
            raise IdentityError(
                f"{template.identity} was enrolled with the {_flag(template.embedder)} "
                f"embedder, but this server checks faces with {_flag(self.embedder.name)}: "
                f"enroll again here with --embedder {_flag(self.embedder.name)}"
            )
        return self.embedder

    def key(self, template: Template, embedder: Embedder, scene: Sequence[Track]) -> str:
        return settings_digest(
            {
                "v": VERSION,
                "template": template_digest(template),
                "embedder": embedder.name,
                "match": asdict(self.settings),
                "offline": asdict(self.offline),
                "scene": scene_digest(scene),
            }
        )

    def match(
        self, tracks: Sequence[Track], identity: str, scene: Sequence[Track]
    ) -> dict[str, TrackVerdict]:
        """A verdict per track id: is it surely ``identity`` (``yes``), surely someone else
        (``no``), or ``unsure``? Raises ``IdentityError`` when it can't check at all."""
        template = self._template(identity)
        if not tracks:
            return {}
        embedder = self._embedder(template)
        try:
            sha256, video = self.locate()
        except (OSError, ValueError) as e:
            logger.warning("the video to check faces on can't be found: %s", e)
            raise IdentityError("couldn't read this video to check faces") from e
        key = self.key(template, embedder, scene)
        path = self.cache_path(identity, sha256)
        known = self._read(path, key)
        todo = [t for t in tracks if t.track_id not in known]
        if todo:
            from vibe.video import VideoError

            try:
                found = match_tracks(
                    todo, scene, self.frames(video), template, embedder, self.settings, self.offline
                )
            except (VideoError, OSError) as e:
                logger.warning("reading %s to check faces failed: %s", video, e)
                raise IdentityError("couldn't read this video to check faces") from e
            known = self._read(path, key)  # another request may have added some meanwhile
            for track_id, checks in found.items():
                known[track_id] = {
                    "verdict": checks.verdict(self.settings, self.offline),
                    **asdict(checks),
                }
            self._write(path, key, known)
        return {t.track_id: known[t.track_id]["verdict"] for t in tracks}

    def cache_path(self, identity: str, sha256: str) -> Path:
        return matches_dir(identity, self.folder) / f"{sha256}.json"

    @staticmethod
    def _read(path: Path, key: str) -> dict[str, dict]:
        """The cached verdicts under ``key``, or nothing (missing, another key, damaged)."""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict) or data.get("key") != key:
            return {}
        verdicts = data.get("verdicts")
        if not isinstance(verdicts, dict):
            return {}
        return {
            track_id: entry
            for track_id, entry in verdicts.items()
            if isinstance(entry, dict) and entry.get("verdict") in ("yes", "no", "unsure")
        }

    @staticmethod
    def _write(path: Path, key: str, verdicts: Mapping[str, dict]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"key": key, "verdicts": verdicts}, sort_keys=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            if os.name == "posix":
                os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def matches_dir(identity: str, folder: Path | None = None) -> Path:
    """Where the cached verdicts for ``identity`` live, one file per video."""
    return (folder or identity_dir()) / MATCHES / identity


def project_identity(storage: Storage, project: Project) -> VideoIdentity:
    """The ``ToolContext.identity`` for a project, next to ``project_describer``: the clips in
    their current order (F-62 phase 2), like the tracks."""

    def locate() -> tuple[str, Path]:
        from vibe.video.clips import project_video  # imports the renderer's encoder

        video = project_video(storage, project)
        return video.sha256, storage.video_path(video)

    return VideoIdentity(locate)


__all__ = [
    "OfflineSettings",
    "TrackChecks",
    "VideoIdentity",
    "embedder_for",
    "match_tracks",
    "matches_dir",
    "project_identity",
    "read_frames",
    "sample_checks",
]
