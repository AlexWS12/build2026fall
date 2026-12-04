"""Identity on a video (F-52 outside live mode): which analysed tracks are the enrolled person.
Every doubt must end as ``unsure`` or ``no`` (masked). Colour stub embedder, frames painted by
hand, no GPU, no weights, no network."""

import json
import os
from collections.abc import Iterator, Sequence
from pathlib import Path

import numpy as np
import pytest

from vibe.contract import Keyframe, Track
from vibe.modules.identity import MatchSettings, Template, remove, save
from vibe.modules.identity.embedder import StubEmbedder, unit
from vibe.modules.identity.offline import (
    OfflineSettings,
    VideoIdentity,
    embedder_for,
    match_tracks,
    matches_dir,
    sample_checks,
)
from vibe.toolbox import IdentityError

HEIGHT, WIDTH = 120, 160
RED, BLUE = (255, 0, 0), (0, 0, 255)
BORDERLINE = (70, 200, 0)
"""Cosine 0.33 with red: between reject (0.2) and accept (0.363), so unsure."""
ME = "id_me"

Box = tuple[float, float, float, float]
FACE_A: Box = (0.1, 0.1, 0.25, 0.3)
FACE_B: Box = (0.6, 0.1, 0.75, 0.3)
PERSON_A: Box = (0.05, 0.05, 0.3, 0.95)
PERSON_B: Box = (0.55, 0.05, 0.8, 0.95)
TIMES = [round(0.1 * i, 1) for i in range(10)]


def paint(faces: dict[Box, tuple[int, int, int]]) -> np.ndarray:
    image = np.full((HEIGHT, WIDTH, 3), 128, dtype=np.uint8)
    for (x1, y1, x2, y2), colour in faces.items():
        image[int(y1 * HEIGHT) : int(y2 * HEIGHT), int(x1 * WIDTH) : int(x2 * WIDTH)] = colour
    return image


def track(
    track_id: str, label: str, box: Box, times: Sequence[float] = TIMES, state: str = "detected"
) -> Track:
    keyframes = [Keyframe(t=t, box=box, conf=0.9, state=state) for t in times]  # type: ignore[arg-type]
    return Track(track_id=track_id, label=label, source="detector", keyframes=keyframes)


def template(colour: tuple[int, int, int] = RED) -> Template:
    vector = unit(np.array(colour, dtype=np.float32))
    assert vector is not None
    return Template(ME, StubEmbedder.name, vector, 5)


class Painted:
    """``Frames`` that paint the same faces on every frame, or per time; counts the reads."""

    def __init__(self, faces: dict[Box, tuple[int, int, int]], at: dict | None = None) -> None:
        self.faces, self.at, self.read = faces, at or {}, 0

    def __call__(self, times: Sequence[float]) -> Iterator[tuple[float, np.ndarray | None]]:
        for t in times:
            self.read += 1
            yield t, paint(self.at.get(t, self.faces))


def verdicts(
    tracks: list[Track],
    frames: Painted,
    scene: list[Track] | None = None,
    offline: OfflineSettings | None = None,
    of: Template | None = None,
) -> dict[str, str]:
    found = match_tracks(
        tracks, scene or tracks, frames, of or template(), StubEmbedder(), offline=offline
    )
    settings = offline or OfflineSettings()
    return {k: v.verdict(MatchSettings(), settings) for k, v in found.items()}


# --- match_tracks: faces ----------------------------------------------------------------------


def test_my_face_is_me_and_someone_elses_is_not() -> None:
    tracks = [track("f_me", "face", FACE_A), track("f_other", "face", FACE_B)]
    assert verdicts(tracks, Painted({FACE_A: RED, FACE_B: BLUE})) == {
        "f_me": "yes",
        "f_other": "no",
    }


def test_a_borderline_score_is_unsure() -> None:
    tracks = [track("f0", "face", FACE_A)]
    assert verdicts(tracks, Painted({FACE_A: BORDERLINE})) == {"f0": "unsure"}


def test_one_face_check_is_too_few_to_be_sure() -> None:
    # min_matches is 2, as in live mode: one clear look isn't enough.
    tracks = [track("f0", "face", FACE_A, times=[0.0])]
    assert verdicts(tracks, Painted({FACE_A: RED})) == {"f0": "unsure"}


def test_a_track_no_model_saw_is_unsure() -> None:
    # Tracked or uncertain keyframes (a D-022 head box, the tracker's guess) aren't checked.
    for state in ("tracked", "uncertain", "user"):
        tracks = [track("f0", "face", FACE_A, state=state)]
        assert verdicts(tracks, Painted({FACE_A: RED})) == {"f0": "unsure"}, state


def test_a_face_the_embedder_cant_use_is_unsure() -> None:
    # All black: the stub's mean colour is a zero vector, so no embedding (like SFace finding no
    # face it can align in the box).
    tracks = [track("f0", "face", FACE_A)]
    assert verdicts(tracks, Painted({FACE_A: (0, 0, 0)})) == {"f0": "unsure"}


def test_mostly_unclear_checks_are_unsure_even_with_two_matches() -> None:
    # 2 clear matches, 8 borderline looks: under min_share (half), so masked.
    clear = {0.0: {FACE_A: RED}, 0.9: {FACE_A: RED}}
    tracks = [track("f0", "face", FACE_A)]
    assert verdicts(tracks, Painted({FACE_A: BORDERLINE}, at=clear)) == {"f0": "unsure"}


def test_one_no_match_taints_a_track_for_good() -> None:
    # A tracker that swapped me and someone else onto one id: never "me", however many matches.
    swapped = {0.5: {FACE_A: BLUE}}
    tracks = [track("f0", "face", FACE_A)]
    assert verdicts(tracks, Painted({FACE_A: RED}, at=swapped)) == {"f0": "no"}


def test_a_long_track_is_checked_at_most_checks_times_from_end_to_end() -> None:
    many = [round(0.1 * i, 1) for i in range(100)]
    picked = sample_checks(track("f0", "face", FACE_A, times=many), 12)
    assert len(picked) == 12
    assert picked[0].t == 0.0 and picked[-1].t == 9.9  # a swap at either end is seen
    # A swap at the very end of a long track is caught.
    frames = Painted({FACE_A: RED}, at={9.9: {FACE_A: BLUE}})
    assert verdicts([track("f0", "face", FACE_A, times=many)], frames) == {"f0": "no"}


def test_a_frame_past_the_end_of_the_video_is_an_unsure_check() -> None:
    def frames(times: Sequence[float]) -> Iterator[tuple[float, np.ndarray | None]]:
        for t in times:
            yield t, None

    found = match_tracks([track("f0", "face", FACE_A)], [], frames, template(), StubEmbedder())
    assert (found["f0"].checks, found["f0"].matches) == (10, 0)


def test_a_template_from_another_embedder_is_refused() -> None:
    other = Template(ME, "sface-model", template().vector, 5)
    with pytest.raises(ValueError, match="enrolled with sface-model"):
        match_tracks([track("f0", "face", FACE_A)], [], Painted({}), other, StubEmbedder())


# --- match_tracks: people, from the face in their head area -----------------------------------


def test_a_person_takes_the_verdict_of_the_face_in_their_head_area() -> None:
    people = [track("p_me", "person", PERSON_A), track("p_other", "person", PERSON_B)]
    faces = [track("f_me", "face", FACE_A), track("f_other", "face", FACE_B)]
    frames = Painted({FACE_A: RED, FACE_B: BLUE})
    assert verdicts(people, frames, scene=people + faces) == {"p_me": "yes", "p_other": "no"}


def test_a_person_with_no_face_seen_is_unsure() -> None:
    # Turned away the whole time: no evidence, so masked.
    people = [track("p0", "person", PERSON_A)]
    assert verdicts(people, Painted({}), scene=people) == {"p0": "unsure"}


def test_two_faces_in_one_head_area_taint_the_person() -> None:
    wide: Box = (0.05, 0.05, 0.8, 0.95)  # one box over two people
    people = [track("p0", "person", wide)]
    faces = [track("f_me", "face", FACE_A), track("f_other", "face", FACE_B)]
    frames = Painted({FACE_A: RED, FACE_B: RED})
    assert verdicts(people, frames, scene=people + faces) == {"p0": "no"}


def test_my_face_in_two_peoples_head_areas_makes_both_unsure() -> None:
    overlapping = [track("p1", "person", PERSON_A), track("p2", "person", (0.0, 0.0, 0.35, 0.9))]
    faces = [track("f_me", "face", FACE_A)]
    frames = Painted({FACE_A: RED})
    assert verdicts(overlapping, frames, scene=overlapping + faces) == {
        "p1": "unsure",
        "p2": "unsure",
    }


def test_a_label_identity_cant_check_is_unsure() -> None:
    plates = [track("lp0", "license_plate", FACE_A)]
    assert verdicts(plates, Painted({FACE_A: RED})) == {"lp0": "unsure"}


# --- VideoIdentity: the template, the cache, the backend -------------------------------------


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "identities"
    monkeypatch.setenv("VIBE_IDENTITY_DIR", str(folder))
    return folder


def video_identity(frames: Painted, embedder: StubEmbedder | None = None) -> VideoIdentity:
    return VideoIdentity(
        locate=lambda: ("ab" * 32, Path("video.mp4")),
        embedder=embedder or StubEmbedder(),
        frames=lambda _video: frames,
    )


def test_nobody_enrolled_says_how_to_enroll(folder: Path) -> None:
    identity = video_identity(Painted({}))
    with pytest.raises(IdentityError) as caught:
        identity.match([track("f0", "face", FACE_A)], ME, [])
    message = str(caught.value)
    assert "no face is enrolled as id_me" in message
    assert "python -m vibe.modules.identity enroll" in message and "--id id_me" in message
    assert str(folder) not in message  # no server paths in a reply


def test_nobody_enrolled_is_refused_even_with_no_tracks(folder: Path) -> None:
    with pytest.raises(IdentityError, match="no face is enrolled"):
        video_identity(Painted({})).match([], ME, [])


def test_a_template_from_another_embedder_says_to_enroll_again(folder: Path) -> None:
    save(Template(ME, "sface-face_recognition_sface_2021dec", template().vector, 5))
    with pytest.raises(IdentityError, match="enroll again here with --embedder stub"):
        video_identity(Painted({})).match([track("f0", "face", FACE_A)], ME, [])


def test_verdicts_are_cached_per_video_and_template_in_the_identity_folder(folder: Path) -> None:
    save(template())
    frames = Painted({FACE_A: RED, FACE_B: BLUE})
    tracks = [track("f_me", "face", FACE_A), track("f_other", "face", FACE_B)]
    identity = video_identity(frames)

    first = identity.match(tracks, ME, tracks)
    reads = frames.read
    again = identity.match(tracks, ME, tracks)

    assert first == again == {"f_me": "yes", "f_other": "no"}
    assert frames.read == reads  # the second answer came from the cache
    path = matches_dir(ME) / f"{'ab' * 32}.json"
    assert path.parent.parent.parent == folder  # local identity folder, not the shared cache
    cached = json.loads(path.read_text(encoding="utf-8"))
    assert cached["verdicts"]["f_me"] == {"verdict": "yes", "checks": 10, "matches": 10,
                                          "no_matches": 0}  # fmt: skip
    assert "vector" not in path.read_text(encoding="utf-8")  # verdicts only, no embeddings
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600


def test_re_enrolling_or_new_tracks_check_again(folder: Path) -> None:
    save(template())
    frames = Painted({FACE_A: RED})
    tracks = [track("f0", "face", FACE_A)]
    identity = video_identity(frames)
    assert identity.match(tracks, ME, tracks) == {"f0": "yes"}

    save(template(BLUE))  # someone else enrolled as id_me now
    assert identity.match(tracks, ME, tracks) == {"f0": "no"}

    reads = frames.read
    drawn = track("f_drawn", "face", FACE_B, state="user")
    assert identity.match(tracks, ME, [*tracks, drawn]) == {"f0": "no"}  # the scene changed
    assert frames.read > reads


def test_removing_the_identity_removes_its_cached_verdicts(folder: Path) -> None:
    save(template())
    tracks = [track("f0", "face", FACE_A)]
    video_identity(Painted({FACE_A: RED})).match(tracks, ME, tracks)
    assert matches_dir(ME).is_dir()

    assert remove(ME)

    assert not matches_dir(ME).exists()


def test_a_damaged_cache_file_is_checked_again(folder: Path) -> None:
    save(template())
    frames = Painted({FACE_A: RED})
    tracks = [track("f0", "face", FACE_A)]
    identity = video_identity(frames)
    identity.match(tracks, ME, tracks)
    (matches_dir(ME) / f"{'ab' * 32}.json").write_text("{not json", encoding="utf-8")

    assert identity.match(tracks, ME, tracks) == {"f0": "yes"}


def test_the_stub_backend_uses_the_colour_stub_and_never_loads_a_model() -> None:
    assert isinstance(embedder_for("stub"), StubEmbedder)


def test_local_without_weights_says_how_to_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_MODELS_DIR", str(tmp_path / "no-models"))
    with pytest.raises(IdentityError, match="download sface"):
        embedder_for("local")
