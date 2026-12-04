"""Background edits through the API (F-63), end to end in stub mode: a chat request writes the
op, the state shows it, the export changes the background and keeps the person, undo takes it
back, and a video that wasn't analysed gets "analyse it first" with nothing written."""

from collections.abc import Iterator
from pathlib import Path

import av
import numpy as np
import pytest
from fastapi.testclient import TestClient

from vibe.api import projects
from vibe.api.app import app
from vibe.contract import Track
from vibe.modules.vision import save_tracks
from vibe.storage import Storage
from vibe.video import VideoReader

SIZE, FPS, SECONDS = 64, 10, 2
GRAY = 128
PERSON_BOX = (0.25, 0.25, 0.75, 0.75)
CENTRE = (slice(26, 38), slice(26, 38))  # well inside the person's box
CORNER = (slice(0, 8), slice(0, 8))  # outside its padded box


@pytest.fixture
def storage(tmp_path: Path) -> Iterator[Storage]:
    store = Storage(tmp_path / "data")
    app.dependency_overrides[projects.get_storage] = lambda: store
    yield store
    app.dependency_overrides.clear()


@pytest.fixture
def client(storage: Storage) -> TestClient:
    return TestClient(app)


@pytest.fixture(scope="module")
def gray_clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Two seconds of flat grey, 64x64 at 10 fps, no sound: any change shows."""
    path = tmp_path_factory.mktemp("clips") / "gray.mp4"
    with av.open(str(path), "w") as out:
        stream = out.add_stream("mpeg4", rate=FPS)
        stream.width, stream.height, stream.pix_fmt = SIZE, SIZE, "yuv420p"
        for _ in range(SECONDS * FPS):
            image = np.full((SIZE, SIZE, 3), GRAY, dtype=np.uint8)
            out.mux(stream.encode(av.VideoFrame.from_ndarray(image, format="rgb24")))
        out.mux(stream.encode())
    return path


def upload(client: TestClient, clip: Path) -> str:
    with clip.open("rb") as f:
        response = client.post("/api/projects", files={"file": (clip.name, f, "video/mp4")})
    assert response.status_code == 201, response.text
    return response.json()["project_id"]


def person(label: str = "person") -> Track:
    keyframes = [
        {"t": t, "box": PERSON_BOX, "conf": 0.9, "state": "detected"} for t in (0.0, 1.0, 2.0)
    ]
    return Track.model_validate(
        {"track_id": "trk_p", "label": label, "source": "detector", "keyframes": keyframes}
    )


def analyse(storage: Storage, project_id: str, label: str = "person") -> None:
    sha = storage.open_project(project_id).info.video.sha256
    save_tracks(storage, sha, "k-bbbb2222", [person(label)])


def ask(client: TestClient, project_id: str, text: str) -> dict:
    response = client.post(f"/api/projects/{project_id}/requests", json={"text": text})
    assert response.status_code == 200, response.text
    return response.json()


def export_frame(client: TestClient, storage: Storage, project_id: str, t: float) -> np.ndarray:
    response = client.post(f"/api/projects/{project_id}/exports")
    assert response.status_code == 200, response.text
    path = storage.open_project(project_id).exports_dir / response.json()["name"]
    with VideoReader(path) as reader:
        return reader.read_at(t).image.astype(np.int16)


def test_a_background_request_is_applied_and_exported(
    client: TestClient, storage: Storage, gray_clip: Path
) -> None:
    project_id = upload(client, gray_clip)
    analyse(storage, project_id)

    reply = ask(client, project_id, "replace the background with green from 0:00 to 0:01")

    assert reply["status"] == "applied", reply
    assert reply["reply"] == ("Made the background green; the people stay as they are (0:00–0:01).")
    state = client.get(f"/api/projects/{project_id}/state").json()
    assert [(s["start"], s["end"], s["effect"]["color"]) for s in state["background"]] == [
        (0.0, 1.0, "#00b140")
    ]
    timeline = storage.open_project(project_id).timeline_path.read_text(encoding="utf-8")
    assert timeline.startswith('{"schema_version": 3}\n')  # version 3 once it's used

    during = export_frame(client, storage, project_id, 0.5)
    assert np.abs(during[CORNER] - np.array([0, 177, 64])).max() <= 10  # the green
    assert np.abs(during[CENTRE] - GRAY).max() <= 6  # the person, as they were
    after = export_frame(client, storage, project_id, 1.5)
    assert np.abs(after[CORNER] - GRAY).max() <= 6  # past the range: untouched


def test_blur_and_undo(client: TestClient, storage: Storage, gray_clip: Path) -> None:
    project_id = upload(client, gray_clip)
    analyse(storage, project_id)
    assert ask(client, project_id, "black out the background")["status"] == "applied"
    frame = export_frame(client, storage, project_id, 0.5)
    assert frame[CORNER].max() <= 10 and np.abs(frame[CENTRE] - GRAY).max() <= 6

    assert client.post(f"/api/projects/{project_id}/undo").status_code == 200
    assert client.get(f"/api/projects/{project_id}/state").json()["background"] == []
    frame = export_frame(client, storage, project_id, 0.5)
    assert np.abs(frame[CORNER] - GRAY).max() <= 6


def test_without_an_analysis_it_says_analyse_first_and_writes_nothing(
    client: TestClient, storage: Storage, gray_clip: Path
) -> None:
    project_id = upload(client, gray_clip)
    before = storage.open_project(project_id).timeline_path.read_bytes()

    reply = ask(client, project_id, "blur the background")

    assert reply["status"] == "not_applied"
    assert "analyse it first" in reply["reply"]
    assert storage.open_project(project_id).timeline_path.read_bytes() == before


def test_with_no_person_detected_it_says_so(
    client: TestClient, storage: Storage, gray_clip: Path
) -> None:
    project_id = upload(client, gray_clip)
    analyse(storage, project_id, label="face")
    reply = ask(client, project_id, "blur the background")
    assert reply["status"] == "not_applied"
    assert "no person was detected" in reply["reply"]


def test_shapes_are_made_for_the_kept_people_when_a_segmenter_is_set(
    client: TestClient, storage: Storage, gray_clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_SEGMENTER", "stub")
    project_id = upload(client, gray_clip)
    analyse(storage, project_id)
    ask(client, project_id, "black out the background")
    sha = storage.open_project(project_id).info.video.sha256

    response = client.post(f"/api/projects/{project_id}/exports")

    assert response.status_code == 200, response.text
    assert not any(i.startswith("shapes unavailable") for i in response.json()["issues"])
    assert list((storage.cache_dir / sha / "masks").glob("*.json"))


def test_a_segmenter_that_cant_run_keeps_the_boxes_and_says_so(
    client: TestClient, storage: Storage, gray_clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_SEGMENTER", "no-such-segmenter")
    project_id = upload(client, gray_clip)
    analyse(storage, project_id)
    ask(client, project_id, "black out the background")

    response = client.post(f"/api/projects/{project_id}/exports")

    assert response.status_code == 200, response.text
    issues = response.json()["issues"]
    assert issues[0] == "shapes unavailable: people were kept by their boxes"
