"""Multi-clip projects through the API (F-62): upload several clips, reorder them."""

import io
from collections.abc import Iterator
from pathlib import Path

import av
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from vibe.api import projects
from vibe.api.app import app
from vibe.contract import Mute
from vibe.storage import Storage
from vibe.video import VideoReader
from vibe.video.join import MAX_CLIPS, PHOTO_SECONDS


@pytest.fixture
def storage(tmp_path: Path) -> Iterator[Storage]:
    store = Storage(tmp_path / "data")
    app.dependency_overrides[projects.get_storage] = lambda: store
    yield store
    app.dependency_overrides.clear()


@pytest.fixture
def client(storage: Storage) -> TestClient:
    return TestClient(app)


def make_clip(path: Path, level: int, frames: int = 10) -> Path:
    """32×32 at 10 fps, flat grey at ``level``, no sound."""
    with av.open(str(path), "w") as out:
        stream = out.add_stream("mpeg4", rate=10)
        stream.width, stream.height, stream.pix_fmt = 32, 32, "yuv420p"
        for _ in range(frames):
            image = np.full((32, 32, 3), level, dtype=np.uint8)
            out.mux(stream.encode(av.VideoFrame.from_ndarray(image, format="rgb24")))
        out.mux(stream.encode())
    return path


@pytest.fixture
def dark(tmp_path: Path) -> Path:
    return make_clip(tmp_path / "dark.mp4", 40)


@pytest.fixture
def bright(tmp_path: Path) -> Path:
    return make_clip(tmp_path / "bright.mp4", 210, frames=20)


def upload(client: TestClient, *paths: Path, expect: int = 201) -> dict:
    files = [("file", (p.name, p.read_bytes(), "video/mp4")) for p in paths]
    response = client.post("/api/projects", files=files)
    assert response.status_code == expect, response.text
    return response.json()


def brightness_at(storage: Storage, project_id: str, time: float) -> float:
    info = storage.open_project(project_id).info
    with VideoReader(storage.video_path(info.video)) as reader:
        return float(reader.read_at(time).image.mean())


def test_one_file_makes_a_single_clip_project_as_before(client: TestClient, dark: Path) -> None:
    info = upload(client, dark)
    assert info["clips"] == []
    assert info["storage_version"] == 1
    assert info["name"] == "dark"


def test_several_files_are_joined_in_order(
    client: TestClient, storage: Storage, dark: Path, bright: Path
) -> None:
    info = upload(client, dark, bright)

    assert info["name"] == "dark + 1 more"
    assert info["storage_version"] == 2
    clips = info["clips"]
    assert [c["video"]["original_name"] for c in clips] == ["dark.mp4", "bright.mp4"]
    assert [(c["start"], c["duration"]) for c in clips] == [(0, 1), (1, 2)]
    detail = client.get(f"/api/projects/{info['project_id']}").json()
    assert detail["video"]["duration"] == pytest.approx(3, abs=0.05)
    assert detail["info"]["clips"] == clips
    assert brightness_at(storage, info["project_id"], 0.5) == pytest.approx(40, abs=6)
    assert brightness_at(storage, info["project_id"], 2.0) == pytest.approx(210, abs=6)


def test_a_photo_can_be_one_of_the_clips(client: TestClient, tmp_path: Path, dark: Path) -> None:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 32), (200, 30, 30)).save(buffer, format="PNG")
    photo = tmp_path / "beach.png"
    photo.write_bytes(buffer.getvalue())

    clips = upload(client, dark, photo)["clips"]

    assert clips[1]["photo"] is True
    assert clips[1]["duration"] == pytest.approx(PHOTO_SECONDS)
    assert clips[1]["video"]["original_name"] == "beach.png"


def test_one_bad_file_refuses_them_all(
    client: TestClient, storage: Storage, tmp_path: Path, dark: Path
) -> None:
    junk = tmp_path / "notes.mp4"
    junk.write_bytes(b"not a video")

    body = upload(client, dark, junk, expect=400)

    assert body["detail"] == "not a readable video"
    assert storage.list_projects() == []


def test_too_many_clips_is_400(client: TestClient, dark: Path) -> None:
    body = upload(client, *[dark] * (MAX_CLIPS + 1), expect=400)
    assert str(MAX_CLIPS) in body["detail"]


def ids(info: dict) -> list[str]:
    return [c["clip_id"] for c in info["clips"]]


def test_reorder_joins_the_clips_again(
    client: TestClient, storage: Storage, dark: Path, bright: Path
) -> None:
    info = upload(client, dark, bright)
    pid = info["project_id"]

    response = client.put(f"/api/projects/{pid}/clips", json={"order": ids(info)[::-1]})

    assert response.status_code == 200, response.text
    moved = response.json()
    assert ids(moved) == ids(info)[::-1]
    assert [(c["start"], c["duration"]) for c in moved["clips"]] == [(0, 2), (2, 1)]
    assert moved["video"]["sha256"] != info["video"]["sha256"]
    assert client.get(f"/api/projects/{pid}").json()["info"] == moved
    assert brightness_at(storage, pid, 0.5) == pytest.approx(210, abs=6)
    assert brightness_at(storage, pid, 2.5) == pytest.approx(40, abs=6)


def test_reorder_to_the_same_order_changes_nothing(
    client: TestClient, dark: Path, bright: Path
) -> None:
    info = upload(client, dark, bright)
    response = client.put(f"/api/projects/{info['project_id']}/clips", json={"order": ids(info)})
    assert response.status_code == 200
    assert response.json() == info


def test_reorder_is_refused_once_the_timeline_has_an_edit(
    client: TestClient, storage: Storage, dark: Path, bright: Path
) -> None:
    info = upload(client, dark, bright)
    pid = info["project_id"]
    storage.open_project(pid).append(Mute(request_id="req_1", source="user"))

    response = client.put(f"/api/projects/{pid}/clips", json={"order": ids(info)[::-1]})

    assert response.status_code == 400
    assert "before the first edit" in response.json()["detail"]
    assert storage.open_project(pid).info.model_dump(mode="json") == info


@pytest.mark.parametrize("order", [[], ["clip_nope"], "dup"])
def test_reorder_needs_every_clip_once(
    client: TestClient, dark: Path, bright: Path, order: list[str] | str
) -> None:
    info = upload(client, dark, bright)
    if order == "dup":
        order = [ids(info)[0], ids(info)[0]]
    response = client.put(f"/api/projects/{info['project_id']}/clips", json={"order": order})
    assert response.status_code == 400
    assert response.json()["detail"] == "the order must list every clip once"


def test_reorder_a_single_clip_project_is_400(client: TestClient, dark: Path) -> None:
    info = upload(client, dark)
    response = client.put(f"/api/projects/{info['project_id']}/clips", json={"order": []})
    assert response.status_code == 400
    assert response.json()["detail"] == "this project has one clip"


def test_reorder_an_unknown_project_is_404(client: TestClient) -> None:
    response = client.put("/api/projects/prj_nope/clips", json={"order": []})
    assert response.status_code == 404


# --- "the second clip" in chat (F-62) ------------------------------------------------------


def ask(client: TestClient, project_id: str, text: str) -> dict:
    response = client.post(f"/api/projects/{project_id}/requests", json={"text": text})
    assert response.status_code == 200, response.text
    if response.json()["status"] == "preview":
        response = client.post(f"/api/projects/{project_id}/preview/accept")
        assert response.status_code == 200, response.text
    return response.json()


def state(client: TestClient, project_id: str) -> dict:
    return client.get(f"/api/projects/{project_id}/state").json()


def test_mute_the_second_clip(client: TestClient, dark: Path, bright: Path) -> None:
    pid = upload(client, dark, bright, dark)["project_id"]  # 0-1, 1-3, 3-4

    reply = ask(client, pid, "mute the second clip")

    assert reply["status"] == "applied", reply
    [mute] = state(client, pid)["mutes"]
    assert (mute["start"], mute["end"]) == (pytest.approx(1), pytest.approx(3))


def test_the_last_clip_runs_to_the_end(client: TestClient, dark: Path, bright: Path) -> None:
    pid = upload(client, dark, bright)["project_id"]

    assert ask(client, pid, "mute the last clip")["status"] == "applied"

    [mute] = state(client, pid)["mutes"]
    assert mute["start"] == pytest.approx(1) and mute["end"] is None


def test_clips_are_found_after_an_earlier_cut(client: TestClient, dark: Path, bright: Path) -> None:
    pid = upload(client, dark, bright, dark)["project_id"]

    assert ask(client, pid, "cut the first clip")["status"] == "applied"
    assert state(client, pid)["cuts"] == [{"start": 0.0, "end": pytest.approx(1)}]
    assert ask(client, pid, "mute the second clip")["status"] == "applied"
    [mute] = state(client, pid)["mutes"]
    assert (mute["start"], mute["end"]) == (pytest.approx(1), pytest.approx(3))

    reply = ask(client, pid, "mute the first clip")
    assert reply["status"] != "applied"
    assert "cut out" in reply["reply"]


def test_a_clip_that_isnt_there_is_refused(client: TestClient, dark: Path, bright: Path) -> None:
    pid = upload(client, dark, bright)["project_id"]
    reply = ask(client, pid, "mute clip 5")
    assert reply["status"] != "applied"
    assert "2 clips" in reply["reply"]
    assert state(client, pid)["mutes"] == []


def test_a_single_clip_project_has_no_second_clip(client: TestClient, dark: Path) -> None:
    pid = upload(client, dark)["project_id"]
    reply = ask(client, pid, "mute the second clip")
    assert reply["status"] != "applied"
    assert "one clip" in reply["reply"]
