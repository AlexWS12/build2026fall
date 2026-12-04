"""F-52 outside live mode, end to end: enroll a face with the CLI, analyse a video through the
app, ask "black box everyone except me" in the chat, export, and check the file frame by frame.

Nothing is handed over: the stub colour detector finds a red "face" (me) and a blue one (someone
else) through the app's Analyse route, ``python -m vibe.modules.identity enroll`` stores the red
face as id_me with the colour stub embedder, and the export must show the red face on every frame
and the blue one on none. No GPU, no model weights, no network.
"""

# ruff: noqa: F811  (the fixtures come from test_api_projects and are used by name)

from pathlib import Path

import av
import numpy as np
import pytest
from fastapi.testclient import TestClient
from test_api_projects import (  # noqa: F401
    client,
    export,
    get,
    storage,
    upload,
)

from vibe.modules.identity.__main__ import main as identity_cli
from vibe.modules.identity.offline import matches_dir
from vibe.storage import Storage

SECONDS, FPS = 4, 10
WIDTH, HEIGHT = 64, 48
RED, BLUE = (255, 0, 0), (0, 0, 255)
ME_AT, OTHER_AT = slice(4, 20), slice(44, 60)
"""Where the two faces are (columns), far apart so the other's padded box never covers mine."""
DETECTORS = "stub:color=red,label=face;stub:color=blue,label=face"


def make_clip(path: Path) -> Path:
    """Four seconds, 64x48 at 10 fps: a red square (me) and a blue one, still, on dark grey."""
    with av.open(str(path), "w") as out:
        video = out.add_stream("mpeg4", rate=FPS)
        video.width, video.height, video.pix_fmt = WIDTH, HEIGHT, "yuv420p"
        video.bit_rate = 2_000_000
        for _ in range(SECONDS * FPS):
            image = np.full((HEIGHT, WIDTH, 3), 30, dtype=np.uint8)
            image[16:32, ME_AT] = RED
            image[16:32, OTHER_AT] = BLUE
            out.mux(video.encode(av.VideoFrame.from_ndarray(image, format="rgb24")))
        out.mux(video.encode())
    return path


@pytest.fixture(scope="module")
def two_faces(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_clip(tmp_path_factory.mktemp("clips") / "me and someone.mp4")


@pytest.fixture(autouse=True)
def identity_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "identities"
    monkeypatch.setenv("VIBE_IDENTITY_DIR", str(folder))
    return folder


def enroll_me(clip: Path) -> None:
    """The real enroll CLI, with a detector that only sees the red face, so each frame shows
    exactly one face (enrollment refuses frames with two)."""
    args = ["enroll", str(clip), "--id", "id_me", "--faces", "stub:color=red,label=face"]
    assert identity_cli([*args, "--embedder", "stub", "--every", "1"]) == 0


def analysed(client: TestClient, monkeypatch: pytest.MonkeyPatch, clip: Path) -> str:
    """Upload ``clip`` and run the app's Analyse route with the colour detectors, then back to
    the stub backend: the analysis is replayed from the cache, and faces are checked with the
    colour stub embedder (the local backend would load SFace)."""
    monkeypatch.setenv("VIBE_BACKEND", "local")
    monkeypatch.setenv("VIBE_VISION_DETECTORS", DETECTORS)
    project_id = upload(client, clip)["project_id"]
    response = client.post(f"/api/projects/{project_id}/analysis")
    assert response.status_code == 200, response.text
    assert response.json()["analysed"] is True
    monkeypatch.setenv("VIBE_BACKEND", "stub")
    return project_id


def request(client: TestClient, project_id: str, text: str) -> dict:
    response = client.post(f"/api/projects/{project_id}/requests", json={"text": text})
    assert response.status_code == 200, response.text
    return response.json()


def frames_showing(path: Path, rgb: tuple[int, int, int]) -> tuple[int, int]:
    """How many frames the file has, and how many show a square of colour ``rgb``."""
    total = seen = 0
    with av.open(str(path)) as container:
        for frame in container.decode(video=0):
            image = frame.to_ndarray(format="rgb24").astype(np.int16)
            close = np.all(np.abs(image - np.array(rgb)) <= 60, axis=2)
            total += 1
            seen += int(close.sum() >= 4)
    return total, seen


def face_tracks(client: TestClient, project_id: str) -> dict[str, list[str]]:
    """The analysis's face track ids by colour, from where each sits."""
    tracks = get(client, project_id, "tracks")["tracks"]
    by_side: dict[str, list[str]] = {"me": [], "other": []}
    for t in tracks:
        x1 = t["keyframes"][0]["box"][0]
        by_side["me" if x1 < 0.5 else "other"].append(t["track_id"])
    return by_side


def test_everyone_but_me_is_masked_in_the_export(
    client: TestClient,
    storage: Storage,
    monkeypatch: pytest.MonkeyPatch,
    two_faces: Path,
) -> None:
    enroll_me(two_faces)
    project_id = analysed(client, monkeypatch, two_faces)
    tracks = face_tracks(client, project_id)
    assert tracks["me"] and tracks["other"]

    reply = request(client, project_id, "black box everyone except me")

    assert reply["status"] == "applied", reply
    assert reply["reply"] == (
        "Covered everyone but you with a black box: 1 face (the whole video). Kept 1 face "
        "visible: I'm sure that's you. Anyone I can't tell for sure is hidden too."
    )
    masks = get(client, project_id, "state")["masks"]
    assert set(masks) == set(tracks["other"])  # only the other face is masked

    made = export(client, project_id)

    path = storage.open_project(project_id).exports_dir / made["name"]
    total, mine = frames_showing(path, RED)
    assert total == SECONDS * FPS and mine == total  # I'm visible on every frame
    assert frames_showing(path, BLUE)[1] == 0  # the other face on none
    # The verdicts are cached in the local identity folder, not the shared analysis cache.
    sha256 = storage.open_project(project_id).info.video.sha256
    assert (matches_dir("id_me") / f"{sha256}.json").is_file()
    assert not list((storage.cache_dir / sha256).glob("*identit*"))


def test_with_nobody_enrolled_the_reply_says_how_to_enroll_and_nothing_is_masked(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, two_faces: Path
) -> None:
    project_id = analysed(client, monkeypatch, two_faces)

    reply = request(client, project_id, "blur everyone except me")

    assert reply["status"] == "not_applied", reply
    assert reply["reply"].startswith("I couldn't do that: no face is enrolled as id_me")
    assert "uv run python -m vibe.modules.identity enroll" in reply["reply"]
    assert reply["reply"].endswith("Nothing was changed.")
    assert get(client, project_id, "state")["masks"] == {}


def test_a_video_not_analysed_gets_the_same_reply_as_other_masks(
    client: TestClient, two_faces: Path
) -> None:
    enroll_me(two_faces)
    project_id = upload(client, two_faces)["project_id"]

    mine = request(client, project_id, "blur everyone except me")
    faces = request(client, project_id, "blur faces")

    assert mine["status"] == faces["status"] == "not_applied"
    assert "no analysis for this video" in mine["reply"]
    assert "no analysis for this video" in faces["reply"]
    assert get(client, project_id, "state")["masks"] == {}


def test_someone_else_enrolled_as_me_masks_me_and_keeps_nobody(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, two_faces: Path, tmp_path: Path
) -> None:
    # The blue face enrolled as id_me: now the red one is the stranger.
    args = ["enroll", str(two_faces), "--id", "id_me", "--faces", "stub:color=blue,label=face"]
    assert identity_cli([*args, "--embedder", "stub", "--every", "1"]) == 0
    project_id = analysed(client, monkeypatch, two_faces)
    tracks = face_tracks(client, project_id)

    reply = request(client, project_id, "pixelate faces except mine")

    assert reply["status"] == "applied", reply
    assert set(get(client, project_id, "state")["masks"]) == set(tracks["me"])
