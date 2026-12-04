"""Enrollment and the local template store (F-52), with the colour stub: no model, no GPU."""

import os
from pathlib import Path

import numpy as np
import pytest

from vibe.modules.identity import (
    EnrollmentError,
    Template,
    enroll,
    enrolled,
    load,
    make_embedder,
    remove,
    save,
)
from vibe.modules.identity.__main__ import main
from vibe.modules.identity.embedder import StubEmbedder, unit
from vibe.modules.identity.template import check_id
from vibe.modules.vision.detection import Detection

HEIGHT, WIDTH = 120, 160
FACE = (slice(20, 50), slice(60, 90))
OTHER_FACE = (slice(20, 50), slice(110, 140))


@pytest.fixture(autouse=True)
def identity_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "identities"
    monkeypatch.setenv("VIBE_IDENTITY_DIR", str(folder))
    return folder


def frame(colour: tuple[int, int, int] = (255, 0, 0)) -> np.ndarray:
    image = np.full((HEIGHT, WIDTH, 3), 128, dtype=np.uint8)
    image[FACE] = colour
    return image


def box(region: tuple[slice, slice]) -> tuple[float, float, float, float]:
    rows, cols = region
    return (cols.start / WIDTH, rows.start / HEIGHT, cols.stop / WIDTH, rows.stop / HEIGHT)


class ScriptedFaces:
    """A face detector that returns the boxes it's told to, frame by frame."""

    name = "scripted"
    labels = frozenset({"face"})
    settings: dict[str, object] = {}

    def __init__(self, per_frame: list[list[tuple[float, float, float, float]]]) -> None:
        self._per_frame = iter(per_frame)

    def detect(self, image: np.ndarray) -> list[Detection]:
        return [Detection("face", b, 0.9) for b in next(self._per_frame)]


def test_the_stub_embedder_tells_colours_apart() -> None:
    embedder = StubEmbedder()
    red = embedder.embed(frame(), box(FACE))
    blue = embedder.embed(frame((0, 0, 255)), box(FACE))
    assert red is not None and blue is not None
    assert float(red @ red) == pytest.approx(1.0)
    assert float(red @ blue) < 0.6


def test_unit_refuses_a_zero_vector() -> None:
    assert unit(np.zeros(4)) is None


def test_ids_are_tags_not_names() -> None:
    assert check_id("id_me") == "id_me"
    for bad in ("Eduardo", "me", "id_Me", "id_", "../id_me"):
        with pytest.raises(ValueError, match="tag"):
            check_id(bad)


def test_a_template_round_trips_in_the_local_folder(identity_folder: Path) -> None:
    template = Template("id_me", "stub-colour", np.array([3.0, 4.0, 0.0], np.float32), 6)
    path = save(template)
    assert path.parent == identity_folder
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600
    loaded = load("id_me")
    assert loaded.embedder == "stub-colour" and loaded.samples == 6
    assert np.allclose(loaded.vector, [0.6, 0.8, 0.0])
    assert enrolled() == ["id_me"]
    assert remove("id_me") and not remove("id_me")
    assert enrolled() == []


def test_loading_an_identity_that_isnt_enrolled_says_how_to_enroll() -> None:
    with pytest.raises(FileNotFoundError, match="enroll"):
        load("id_me")


def test_enroll_builds_a_template_from_one_face_per_frame() -> None:
    faces = ScriptedFaces([[box(FACE)]] * 6)
    template, report = enroll("id_me", [frame()] * 6, faces, StubEmbedder())
    assert (report.frames, report.used) == (6, 6)
    assert template.identity == "id_me" and template.embedder == "stub-colour"
    assert float(template.vector @ StubEmbedder().embed(frame(), box(FACE))) > 0.99


def test_enroll_skips_frames_with_no_face_or_several_faces() -> None:
    per_frame = [[], [box(FACE), box(OTHER_FACE)]] + [[box(FACE)]] * 5
    _, report = enroll("id_me", [frame()] * 7, ScriptedFaces(per_frame), StubEmbedder())
    assert (report.no_face, report.many_faces, report.used) == (1, 1, 5)


def test_enroll_refuses_with_too_few_good_frames() -> None:
    per_frame = [[box(FACE)]] * 4 + [[]] * 4
    with pytest.raises(EnrollmentError, match="only 4 of 8"):
        enroll("id_me", [frame()] * 8, ScriptedFaces(per_frame), StubEmbedder())


def test_enroll_refuses_frames_that_show_two_different_people() -> None:
    frames = [frame(), frame((0, 0, 255))] * 3
    with pytest.raises(EnrollmentError, match="don't agree"):
        enroll("id_me", frames, ScriptedFaces([[box(FACE)]] * 6), StubEmbedder())


def test_make_embedder_refuses_an_unknown_name() -> None:
    assert make_embedder("stub").name == "stub-colour"
    with pytest.raises(ValueError, match="unknown embedder"):
        make_embedder("arcface")


def test_the_cli_lists_and_removes(capsys: pytest.CaptureFixture[str]) -> None:
    save(Template("id_me", "stub-colour", np.array([1.0, 0.0, 0.0], np.float32), 5))
    assert main(["list"]) == 0
    assert "id_me  stub-colour  5 frames" in capsys.readouterr().out
    assert main(["remove", "id_me"]) == 0
    assert main(["remove", "id_me"]) == 2
    assert "isn't enrolled" in capsys.readouterr().err


def test_the_cli_refuses_to_replace_an_enrollment_without_force(
    capsys: pytest.CaptureFixture[str],
) -> None:
    save(Template("id_me", "stub-colour", np.array([1.0, 0.0, 0.0], np.float32), 5))
    assert main(["enroll", "clip.mp4", "--id", "id_me", "--embedder", "stub"]) == 2
    assert "--force" in capsys.readouterr().err
