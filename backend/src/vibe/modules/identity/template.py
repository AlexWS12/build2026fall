"""Enrolled identities (F-52): a template per person, kept in a local folder on this machine.

A template is the mean of several face embeddings of one person, re-normalized, plus the name of
the embedder that made it. It is biometric data (D-017), so:

- it lives in ``VIBE_IDENTITY_DIR`` (default ``~/.vibe/identities``): outside the repo, outside
  ``VIBE_DATA_DIR`` and outside the shared analysis cache, which is meant to be copied between
  teammates;
- its id is a plain tag such as ``id_me``, never a person's name, so rules and logs carry no names;
- nothing here sends it anywhere. ``remove`` deletes it.

Enrollment fails closed: a frame with no face or more than one face is skipped, and too few good
frames, or frames that disagree with each other, refuse to enroll rather than store a weak
template.
"""

import os
import re
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from vibe.modules.identity.embedder import Embedder, unit
from vibe.modules.vision.detection import Detection, Detector

ID_PATTERN = re.compile(r"^id_[a-z0-9_]{1,40}$")
"""``id_me``, ``id_host_2``: a tag, not a name."""

MIN_SAMPLES = 5
"""Good frames (exactly one face, embedded) needed to enroll."""

MIN_AGREEMENT = 0.363
"""Every two enrollment embeddings must be at least this close (cosine), or the frames may show
more than one person and enrollment is refused. The same value as a match (SFace's published
threshold, ``tracks.MatchSettings.accept``): each frame must pass as the same person as every
other. Comparing with the mean instead would let a 50/50 mix of two people through."""


class EnrollmentError(ValueError):
    """Enrollment refused. The message says why and what to do."""


@dataclass(frozen=True)
class Template:
    identity: str
    embedder: str
    vector: np.ndarray
    samples: int


def identity_dir() -> Path:
    """Where templates live: ``VIBE_IDENTITY_DIR``, else ``~/.vibe/identities``."""
    value = os.environ.get("VIBE_IDENTITY_DIR")
    return Path(value) if value else Path.home() / ".vibe" / "identities"


def check_id(identity: str) -> str:
    if not ID_PATTERN.match(identity):
        raise ValueError(
            f"identity ids look like id_me or id_host_2 (lowercase, digits, _), got {identity!r}; "
            "use a tag, not a person's name"
        )
    return identity


def _path(identity: str, folder: Path | None) -> Path:
    return (folder or identity_dir()) / f"{check_id(identity)}.npz"


def save(template: Template, folder: Path | None = None) -> Path:
    path = _path(template.identity, folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as f:
        np.savez(
            f,
            vector=template.vector.astype(np.float32),
            embedder=np.array(template.embedder),
            samples=np.array(template.samples),
        )
    if os.name == "posix":
        path.chmod(0o600)
    return path


def load(identity: str, folder: Path | None = None) -> Template:
    """The enrolled template, or ``FileNotFoundError`` saying how to enroll."""
    path = _path(identity, folder)
    if not path.is_file():
        raise FileNotFoundError(
            f"{identity} isn't enrolled on this machine (no {path}): run `uv run python -m "
            f"vibe.modules.identity enroll SOURCE --id {identity}` in backend/"
        )
    with np.load(path, allow_pickle=False) as data:
        vector = unit(data["vector"])
        if vector is None:
            raise ValueError(f"{path} holds an empty template; enroll again")
        return Template(identity, str(data["embedder"]), vector, int(data["samples"]))


def enrolled(folder: Path | None = None) -> list[str]:
    root = folder or identity_dir()
    if not root.is_dir():
        return []
    return sorted(p.stem for p in root.glob("id_*.npz") if ID_PATTERN.match(p.stem))


def remove(identity: str, folder: Path | None = None) -> bool:
    """Delete the template, and the verdicts videos were checked with against it
    (``offline``'s cache, ``matches/<id>/``). True if there was a template."""
    path = _path(identity, folder)
    matches = (folder or identity_dir()) / "matches" / identity
    if matches.is_dir():
        shutil.rmtree(matches)
    if path.is_file():
        path.unlink()
        return True
    return False


@dataclass
class EnrollReport:
    frames: int = 0
    used: int = 0
    no_face: int = 0
    many_faces: int = 0
    not_embedded: int = 0


def enroll(
    identity: str,
    frames: Iterable[np.ndarray],
    faces: Detector,
    embedder: Embedder,
    *,
    min_samples: int = MIN_SAMPLES,
    min_agreement: float = MIN_AGREEMENT,
) -> tuple[Template, EnrollReport]:
    """Build a template from RGB frames that show only the person enrolling.

    ``faces`` finds the faces (label ``face``). Frames with no face or several faces are skipped
    and counted; raises ``EnrollmentError`` if fewer than ``min_samples`` frames were usable or
    any two usable embeddings are less than ``min_agreement`` apart (two people on camera).
    """
    check_id(identity)
    report = EnrollReport()
    vectors: list[np.ndarray] = []
    for image in frames:
        report.frames += 1
        found: list[Detection] = [d for d in faces.detect(image) if d.label == "face"]
        if not found:
            report.no_face += 1
            continue
        if len(found) > 1:
            report.many_faces += 1
            continue
        vector = embedder.embed(image, found[0].box)
        if vector is None:
            report.not_embedded += 1
            continue
        vectors.append(vector)
    report.used = len(vectors)
    if report.used < min_samples:
        raise EnrollmentError(
            f"only {report.used} of {report.frames} frames showed exactly one usable face "
            f"(need {min_samples}; no face {report.no_face}, several faces {report.many_faces}, "
            f"not embedded {report.not_embedded}). Face the camera alone, in good light, and "
            "try again"
        )
    stack = np.stack(vectors)
    worst = float((stack @ stack.T).min())
    if worst < min_agreement:
        raise EnrollmentError(
            f"the enrollment frames don't agree (lowest similarity {worst:.2f}, need "
            f"{min_agreement}): more than one person may be on camera. Enroll alone"
        )
    mean = unit(stack.mean(axis=0))
    if mean is None:
        raise EnrollmentError("the face embeddings cancel out; enroll again")
    return Template(identity, embedder.name, mean, report.used), report


__all__ = [
    "EnrollReport",
    "EnrollmentError",
    "Template",
    "check_id",
    "enroll",
    "enrolled",
    "identity_dir",
    "load",
    "remove",
    "save",
]
