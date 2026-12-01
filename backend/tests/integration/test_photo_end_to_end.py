"""A photo end to end (F-60): stored as a one-frame video, masked through the toolbox (F-11),
cut, exported by the renderer (F-04), and uploaded through the API. Stub mode, no GPU, no ffmpeg
CLI: the photo is made with Pillow.
"""

from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from vibe.api import projects
from vibe.api.app import app
from vibe.contract import Cut, Effect, Keyframe, OpLog, TimeRange, Track
from vibe.render import NothingToRender, export
from vibe.storage import Storage
from vibe.toolbox import ToolContext, ToolError, call_tool
from vibe.video import VideoReader, probe
from vibe.video.photo import photo_to_video

WIDTH, HEIGHT = 320, 240
BOX = (0.25, 0.25, 0.75, 0.75)  # the drawn box, as fractions of the frame
INNER = (slice(80, 160), slice(100, 220))  # well inside the box (rows, columns)
CORNER = (slice(0, 40), slice(0, 50))  # outside the box and its padding
LOSSY = 6.0


def detail(image: np.ndarray) -> float:
    """Mean difference between neighbouring pixels: high for noise, low once hidden."""
    return float(np.abs(np.diff(image, axis=0)).mean() + np.abs(np.diff(image, axis=1)).mean())


def frame0(path: Path) -> np.ndarray:
    with VideoReader(path) as reader:
        return reader.read(0).image.astype(np.float64)


@pytest.fixture
def photo(tmp_path: Path) -> Path:
    """Detailed everywhere, so a blur shows."""
    noise = np.random.default_rng(7).integers(0, 256, (HEIGHT, WIDTH, 3), np.uint8)
    path = tmp_path / "street.png"
    Image.fromarray(noise).save(path)
    return path


@pytest.fixture
def project_video(tmp_path: Path, photo: Path) -> tuple[Storage, Path]:
    storage = Storage(tmp_path / "data")
    photo_to_video(photo, tmp_path / "street.mp4")
    project = storage.create_project(tmp_path / "street.mp4")
    return storage, storage.video_path(project.info.video)


def drawn_box() -> Track:
    """A box drawn by hand (F-14): one keyframe, on the photo's only frame."""
    return Track(
        track_id="usr_1",
        label="person",
        source="user",
        keyframes=[Keyframe(t=0.0, box=BOX, conf=1.0, state="detected")],
    )


@pytest.mark.parametrize("effect", ["blur", "pixelate", "box"])
def test_mask_on_a_drawn_box_renders_a_one_frame_mp4(
    tmp_path: Path, project_video: tuple[Storage, Path], effect: str
) -> None:
    _, video = project_video
    log = OpLog()
    context = ToolContext(request_id="r_1", source="user", log=log, duration=probe(video).duration)
    call_tool(
        "add_mask", {"targets": ["usr_1"], "effect": Effect(type=effect).model_dump()}, context
    )

    out = tmp_path / "out.mp4"
    result = export(video, log.state(), [drawn_box()], out, analysed=False)

    assert out.exists() and result.frames == 1
    clip = probe(out)
    assert (clip.frame_count, clip.width, clip.height, clip.audio) == (1, WIDTH, HEIGHT, None)
    # Compared with the same photo exported unedited, so both went through the same encoder.
    plain = export(video, OpLog().state(), [], tmp_path / "plain.mp4").path
    before, after = frame0(plain), frame0(out)
    assert detail(after[INNER]) < detail(before[INNER]) / 3
    assert np.abs(after[CORNER] - before[CORNER]).mean() < LOSSY


def test_cutting_the_whole_photo_is_refused_not_rendered_empty(
    tmp_path: Path, project_video: tuple[Storage, Path]
) -> None:
    _, video = project_video
    log = OpLog()
    context = ToolContext(request_id="r_1", source="user", log=log, duration=probe(video).duration)
    # The toolbox checks the range first and asks instead of cutting everything...
    with pytest.raises(ToolError, match="whole video"):
        call_tool("cut_range", {"time_range": {"start": 0, "end": None}}, context)
    assert log.state().cuts == []

    # ...and a cut that reaches the renderer anyway fails safe: no empty file is written.
    log.append(Cut(request_id="r_2", source="user", time_range=TimeRange(start=0, end=None)))
    out = tmp_path / "out.mp4"
    with pytest.raises(NothingToRender):
        export(video, log.state(), [], out)
    assert not out.exists()


# --- API upload --------------------------------------------------------------------------------


@pytest.fixture
def client(tmp_path: Path) -> Iterator[tuple[TestClient, Storage]]:
    store = Storage(tmp_path / "data")
    app.dependency_overrides[projects.get_storage] = lambda: store
    yield TestClient(app), store
    app.dependency_overrides.clear()


def test_uploading_a_photo_creates_a_project_on_a_one_frame_video(
    client: tuple[TestClient, Storage], photo: Path
) -> None:
    api, storage = client
    response = api.post("/api/projects", files={"file": ("street.png", photo.read_bytes())})
    assert response.status_code == 201, response.text
    info = response.json()
    assert info["name"] == "street"
    assert info["video"]["ext"] == ".mp4"
    stored = storage.videos_dir / f"{info['video']['sha256']}.mp4"
    assert probe(stored).frame_count == 1


def test_uploading_a_heic_photo_is_400_saying_why(client: tuple[TestClient, Storage]) -> None:
    api, storage = client
    heic = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + bytes(64)
    response = api.post("/api/projects", files={"file": ("phone.heic", heic)})
    assert response.status_code == 400
    assert "export the photo as a JPEG" in response.json()["detail"]
    assert storage.list_projects() == []
