"""IdentityLabeler (F-52): which tracks are the enrolled person. Every doubt must end as
``identity=None`` (masked). Colour stub embedder; tracks built by hand."""

import numpy as np
import pytest

from vibe.contract import Keyframe, Track
from vibe.modules.identity import IdentityLabeler, MatchSettings, Template
from vibe.modules.identity.embedder import StubEmbedder

HEIGHT, WIDTH = 120, 160
RED, BLUE = (255, 0, 0), (0, 0, 255)
ME = "id_me"

Box = tuple[float, float, float, float]
FACE_A: Box = (0.1, 0.1, 0.25, 0.3)
FACE_B: Box = (0.6, 0.1, 0.75, 0.3)
PERSON_A: Box = (0.05, 0.05, 0.3, 0.95)
PERSON_B: Box = (0.55, 0.05, 0.8, 0.95)


def paint(faces: dict[Box, tuple[int, int, int]]) -> np.ndarray:
    image = np.full((HEIGHT, WIDTH, 3), 128, dtype=np.uint8)
    for (x1, y1, x2, y2), colour in faces.items():
        image[int(y1 * HEIGHT) : int(y2 * HEIGHT), int(x1 * WIDTH) : int(x2 * WIDTH)] = colour
    return image


def track(track_id: str, label: str, box: Box, *times: float, state: str = "detected") -> Track:
    keyframes = [Keyframe(t=t, box=box, conf=0.9, state=state) for t in times]  # type: ignore[arg-type]
    return Track(track_id=track_id, label=label, source="detector", keyframes=keyframes)


def labeler(settings: MatchSettings | None = None) -> IdentityLabeler:
    embedder = StubEmbedder()
    vector = embedder.embed(paint({FACE_A: RED}), FACE_A)
    assert vector is not None
    return IdentityLabeler(Template(ME, embedder.name, vector, 5), embedder, settings)


def identities(lab: IdentityLabeler, tracks: list[Track], now: float) -> dict[str, str | None]:
    return {t.track_id: t.identity for t in lab.label(tracks, now)}


def at(person: Track, times: list[float]) -> Track:
    first = person.keyframes[0]
    return person.model_copy(
        update={"keyframes": [first.model_copy(update={"t": t}) for t in times]}
    )


def observe_twice(
    lab: IdentityLabeler, faces: dict[Box, tuple[int, int, int]], *people: Track
) -> list[Track]:
    """Two detection frames (t = 0 and 0.1) of the same faces and people; returns the tracks."""
    times: list[float] = []
    tracks: list[Track] = []
    for t in (0.0, 0.1):
        times.append(t)
        tracks = [track(f"f{i}", "face", b, *times) for i, b in enumerate(faces)]
        tracks += [at(p, times) for p in people]
        lab.observe(t, paint(faces), tracks)
    return tracks


def test_a_matching_face_gets_the_identity_after_two_matches() -> None:
    lab = labeler()
    once = [track("f0", "face", FACE_A, 0.0)]
    lab.observe(0.0, paint({FACE_A: RED}), once)
    assert identities(lab, once, 0.0) == {"f0": None}  # min_matches is 2
    lab = labeler()
    tracks = observe_twice(lab, {FACE_A: RED})
    assert identities(lab, tracks, 0.1) == {"f0": ME}


def test_someone_else_never_gets_the_identity() -> None:
    lab = labeler()
    tracks = observe_twice(lab, {FACE_A: BLUE})
    assert identities(lab, tracks, 0.1) == {"f0": None}
    assert lab.stats.no_matches == 2


def test_one_no_match_taints_a_track_for_good() -> None:
    lab = labeler()
    face = [track("f0", "face", FACE_A, 0.0)]
    lab.observe(0.0, paint({FACE_A: RED}), face)
    face = [track("f0", "face", FACE_A, 0.0, 0.1)]
    lab.observe(0.1, paint({FACE_A: BLUE}), face)  # the tracker swapped someone onto f0
    for t in (0.2, 0.3, 0.4):
        face = [track("f0", "face", FACE_A, 0.0, 0.1, t)]
        lab.observe(t, paint({FACE_A: RED}), face)
    assert identities(lab, face, 0.4) == {"f0": None}


def test_the_identity_expires_without_a_fresh_match() -> None:
    lab = labeler(MatchSettings(max_age=0.5))
    tracks = observe_twice(lab, {FACE_A: RED})
    assert identities(lab, tracks, 0.6) == {"f0": ME}
    assert identities(lab, tracks, 0.61) == {"f0": None}
    assert identities(lab, tracks, None) == {"f0": None}  # type: ignore[arg-type]


def test_an_uncertain_detection_or_an_unusable_face_is_unsure() -> None:
    lab = labeler()
    for t in (0.0, 0.1, 0.2):
        tracks = [track("f0", "face", FACE_A, t, state="uncertain")]
        lab.observe(t, paint({FACE_A: RED}), tracks)
    assert identities(lab, tracks, 0.2) == {"f0": None}
    assert (lab.stats.unsure, lab.stats.matches) == (3, 0)


def test_a_person_takes_the_identity_of_the_face_in_their_head() -> None:
    lab = labeler()
    people = (track("pA", "person", PERSON_A, 0), track("pB", "person", PERSON_B, 0))
    tracks = observe_twice(lab, {FACE_A: RED, FACE_B: BLUE}, *people)
    assert identities(lab, tracks, 0.1) == {"f0": ME, "f1": None, "pA": ME, "pB": None}


def test_a_face_low_in_a_person_box_doesnt_count() -> None:
    lab = labeler()
    low_face: Box = (0.1, 0.7, 0.25, 0.9)
    tracks = observe_twice(lab, {low_face: RED}, track("pA", "person", PERSON_A, 0))
    assert identities(lab, tracks, 0.1)["pA"] is None


def test_a_face_in_two_head_areas_gives_neither_person_the_identity() -> None:
    lab = labeler()
    overlapping: Box = (0.05, 0.05, 0.3, 0.95)  # the same box as PERSON_A
    people = (track("pA", "person", PERSON_A, 0), track("pC", "person", overlapping, 0))
    tracks = observe_twice(lab, {FACE_A: RED}, *people)
    assert identities(lab, tracks, 0.1) == {"f0": ME, "pA": None, "pC": None}


def test_two_faces_in_one_head_area_taint_the_person() -> None:
    lab = labeler()
    near: Box = (0.16, 0.12, 0.28, 0.3)
    tracks = observe_twice(lab, {FACE_A: RED, near: RED}, track("pA", "person", PERSON_A, 0))
    assert identities(lab, tracks, 0.1)["pA"] is None


def test_an_identity_the_track_came_in_with_is_cleared() -> None:
    lab = labeler()
    stray = track("f9", "face", FACE_B, 0.0).model_copy(update={"identity": ME})
    assert identities(lab, [stray], 0.0) == {"f9": None}


def test_tracks_that_are_gone_are_forgotten() -> None:
    lab = labeler()
    observe_twice(lab, {FACE_A: RED})
    lab.observe(0.2, paint({}), [])
    returning = [track("f0", "face", FACE_A, 0.3)]
    assert identities(lab, returning, 0.3) == {"f0": None}


def test_a_template_from_another_embedder_is_refused() -> None:
    template = Template(ME, "sface-x", np.array([1.0, 0.0, 0.0], np.float32), 5)
    with pytest.raises(ValueError, match="enrolled with sface-x"):
        IdentityLabeler(template, StubEmbedder())


def test_bad_settings_are_refused() -> None:
    with pytest.raises(ValueError):
        MatchSettings(accept=0.1, reject=0.5)
    with pytest.raises(ValueError):
        MatchSettings(min_matches=0)


# --- #84 review: the face must be the box's own -------------------------------------------------


class _Finder:
    def __init__(self, faces):
        self.faces = faces

    def setInputSize(self, size):  # noqa: N802 (OpenCV's name)
        pass

    def detect(self, crop):
        return None, None if self.faces is None else np.array(self.faces, np.float32)


class _Recognizer:
    def alignCrop(self, crop, row):  # noqa: N802
        return row

    def feature(self, aligned):
        return np.array([float(aligned[0]), float(aligned[1]), 1.0], np.float32)


def _sface(faces):
    from vibe.modules.identity.embedder import SFaceEmbedder

    embedder = object.__new__(SFaceEmbedder)
    embedder._finder, embedder._recognizer = _Finder(faces), _Recognizer()
    return embedder


IMAGE = np.zeros((200, 200, 3), np.uint8)
BOX = (0.25, 0.25, 0.75, 0.75)  # 50..150 px; with the 50% margin the crop is 0..200


def test_the_face_at_the_box_centre_is_used() -> None:
    assert _sface([[80, 80, 40, 40]]).embed(IMAGE, BOX) is not None


def test_a_neighbours_face_in_the_margin_is_unsure() -> None:
    # Cheek to cheek: YuNet misses this box's face (profile) but finds the neighbour's, off to
    # the side. Taking it would give this box the neighbour's identity.
    assert _sface([[140, 80, 40, 40]]).embed(IMAGE, BOX) is None


def test_two_faces_near_the_centre_are_unsure() -> None:
    assert _sface([[78, 80, 40, 40], [84, 82, 40, 40]]).embed(IMAGE, BOX) is None


def test_no_face_found_is_unsure() -> None:
    assert _sface(None).embed(IMAGE, BOX) is None
