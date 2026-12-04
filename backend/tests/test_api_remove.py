"""Removing people through the API (F-16), end to end in stub mode on synthetic clips: a chat
request writes a ``remove`` mask, the timeline file becomes version 4, the export fills the
person's place with the background (and caches the plates), a moving camera is covered and
listed in the export's issues, the review queue and the hand fix "change effect" take the new
effect, undo brings the person back, and "remove the people in the background" is asked about."""

from collections.abc import Iterator
from pathlib import Path

import av
import numpy as np
import pytest
from fastapi.testclient import TestClient

from vibe.api import projects
from vibe.api.app import app
from vibe.contract import Keyframe, Track
from vibe.modules.vision import save_tracks
from vibe.render.remove import CAMERA_MOVES, PLATES_KIND
from vibe.storage import Storage
from vibe.video import VideoReader

W, H, FPS, SECONDS, SIDE, Y = 160, 120, 10, 3, 20, 50


@pytest.fixture
def storage(tmp_path: Path) -> Iterator[Storage]:
    store = Storage(tmp_path / "data")
    app.dependency_overrides[projects.get_storage] = lambda: store
    yield store
    app.dependency_overrides.clear()


@pytest.fixture
def client(storage: Storage) -> TestClient:
    return TestClient(app)


def background(shift: int = 0) -> np.ndarray:
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    value = 128 + 90 * np.sin(2 * np.pi * (x + shift) / 24) * np.cos(2 * np.pi * y / 30)
    image = np.stack([value, 0.8 * value + 20, 0.6 * value + 40], axis=-1)
    return np.clip(np.rint(image), 0, 255).astype(np.uint8)


def x_at(t: float) -> int:
    return round(10 + 40 * t)


def write_clip(path: Path, pan: bool = False) -> Track:
    """A red square walking across a still (or panning) background, and its track."""
    keyframes = []
    with av.open(str(path), "w") as out:
        stream = out.add_stream("libx264", rate=FPS)
        stream.width, stream.height, stream.pix_fmt = W, H, "yuv444p"
        stream.options = {"qp": "0"}
        for n in range(SECONDS * FPS):
            image = background(3 * n if pan else 0)
            x = x_at(n / FPS)
            image[Y : Y + SIDE, x : x + SIDE] = (230, 20, 20)
            out.mux(stream.encode(av.VideoFrame.from_ndarray(image, format="rgb24")))
            box = (x / W, Y / H, (x + SIDE) / W, (Y + SIDE) / H)
            keyframes.append(Keyframe(t=n / FPS, box=box, conf=0.9, state="detected"))
        out.mux(stream.encode())
    return Track(track_id="trk_p", label="person", source="detector", keyframes=keyframes)


@pytest.fixture(scope="module")
def clips(tmp_path_factory: pytest.TempPathFactory) -> dict[str, tuple[Path, Track]]:
    folder = tmp_path_factory.mktemp("remove_api")
    made = {}
    for name, pan in (("still", False), ("pan", True)):
        path = folder / f"{name}.mp4"
        made[name] = (path, write_clip(path, pan))
    return made


def setup(client: TestClient, storage: Storage, clip: tuple[Path, Track]) -> str:
    path, track = clip
    with path.open("rb") as f:
        response = client.post("/api/projects", files={"file": (path.name, f, "video/mp4")})
    assert response.status_code == 201, response.text
    project_id = response.json()["project_id"]
    sha = storage.open_project(project_id).info.video.sha256
    save_tracks(storage, sha, "k-bbbb2222", [track])
    return project_id


def track_id(client: TestClient, project_id: str) -> str:
    """The square's id once saved (the cache key goes into it)."""
    [found] = client.get(f"/api/projects/{project_id}/tracks").json()["tracks"]
    return found["track_id"]


def ask(client: TestClient, project_id: str, text: str) -> dict:
    response = client.post(f"/api/projects/{project_id}/requests", json={"text": text})
    assert response.status_code == 200, response.text
    return response.json()


def export(client: TestClient, storage: Storage, project_id: str) -> tuple[Path, dict]:
    response = client.post(f"/api/projects/{project_id}/exports")
    assert response.status_code == 200, response.text
    reply = response.json()
    return storage.open_project(project_id).exports_dir / reply["name"], reply


def frame(path: Path, t: float) -> np.ndarray:
    with VideoReader(path) as reader:
        return reader.read_at(t).image.astype(np.int16)


def place(t: float) -> tuple[slice, slice]:
    """The square's padded box at ``t`` (a little inside it, away from the codec's edges)."""
    x = x_at(t)
    return slice(Y - 2, Y + SIDE + 2), slice(x - 2, x + SIDE + 2)


def red(image: np.ndarray) -> int:
    return int(((image[..., 0] > 180) & (image[..., 1] < 90) & (image[..., 2] < 90)).sum())


def test_remove_the_people_fills_their_place_with_the_background(
    client: TestClient, storage: Storage, clips
) -> None:
    project_id = setup(client, storage, clips["still"])

    reply = ask(client, project_id, "remove the people")

    assert reply["status"] == "applied", reply
    assert reply["reply"].startswith("Removed 1 person, each while on screen")
    assert "fills where they were with the background" in reply["reply"]
    state = client.get(f"/api/projects/{project_id}/state").json()
    assert {s["effect"]["type"] for s in state["masks"][track_id(client, project_id)]} == {"remove"}
    assert state["schema_version"] == 4
    timeline = storage.open_project(project_id).timeline_path.read_text(encoding="utf-8")
    assert timeline.startswith('{"schema_version": 4}\n')

    out, exported = export(client, storage, project_id)

    assert exported["issues"] == []
    for t in (0.5, 1.5, 2.5):
        where = place(t)
        assert red(frame(out, t)[where]) == 0
        assert np.abs(frame(out, t)[where] - background()[where]).mean() <= 6
    sha = storage.open_project(project_id).info.video.sha256
    cached = list((storage.cache_dir / sha / PLATES_KIND).glob("*.npz"))
    assert len(cached) == 1  # cached for the next export

    again, _ = export(client, storage, project_id)  # from the cache, same picture
    assert np.abs(frame(again, 1.5) - frame(out, 1.5)).max() <= 2

    assert client.post(f"/api/projects/{project_id}/undo").status_code == 200
    out, _ = export(client, storage, project_id)
    assert red(frame(out, 1.5)[place(1.5)]) > 100  # back


def test_a_moving_camera_is_covered_and_listed(client: TestClient, storage: Storage, clips) -> None:
    project_id = setup(client, storage, clips["pan"])
    assert ask(client, project_id, "remove the people")["status"] == "applied"

    out, exported = export(client, storage, project_id)

    assert exported["issues"] == [f"{track_id(client, project_id)}: {CAMERA_MOVES} (0:00–0:02.9)"]
    assert red(frame(out, 1.5)[place(1.5)]) == 0


def test_the_review_queue_and_change_effect_take_a_removal(
    client: TestClient, storage: Storage, clips
) -> None:
    project_id = setup(client, storage, clips["still"])
    assert ask(client, project_id, "blur the people")["status"] == "applied"

    response = client.post(
        f"/api/projects/{project_id}/masks/effect",
        json={"targets": [track_id(client, project_id)], "effect": "remove"},
    )

    assert response.status_code == 200, response.text
    state = client.get(f"/api/projects/{project_id}/state").json()
    assert {s["effect"]["type"] for s in state["masks"][track_id(client, project_id)]} == {"remove"}
    review = client.get(f"/api/projects/{project_id}/review")
    assert review.status_code == 200, review.text
    out, _ = export(client, storage, project_id)
    assert red(frame(out, 1.0)[place(1.0)]) == 0


def test_the_people_in_the_background_are_asked_about_and_nothing_is_written(
    client: TestClient, storage: Storage, clips
) -> None:
    project_id = setup(client, storage, clips["still"])
    before = storage.open_project(project_id).timeline_path.read_bytes()

    reply = ask(client, project_id, "remove the people in the background")

    assert reply["status"] != "applied"
    assert "who's in the background" in reply["reply"]
    assert storage.open_project(project_id).timeline_path.read_bytes() == before
