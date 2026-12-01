"""F-22 end to end: cut by on-screen content, from a real analysis to the exported file.

The other F-22 tests hand over tracks or a plan. Here nothing is handed over: the stub color
detector finds a green "dog" in a generated clip through the app's own Analyse route, the
planner reads the chat request, the cuts wait as a preview, and the export is checked frame by
frame. No GPU, no model: the stub detector is the only thing standing in for a real one.
"""

# ruff: noqa: F811  (the fixtures come from test_api_projects and are used by name)

from fractions import Fraction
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

from vibe.storage import Storage

SECONDS, FPS, SAMPLE_RATE = 10, 10, 16000
WIDTH, HEIGHT = 64, 48
GREEN = (0, 255, 0)
DOG_SEEN = [(2.0, 4.0), (6.0, 7.0)]
"""When the green square is in the clip: frames 20-39 and 60-69."""
SLACK = 1.0
"""How far past a sighting a cut may reach. find_on_screen pads by 0.25 s and rounds out to a
0.25 s grid, and the app detects on every 3rd frame (0.3 s here): under 1 s in all."""


@pytest.fixture(scope="module")
def dog_clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Ten seconds, 64x48 at 10 fps, with a tone. A green square (the "dog") drifts right
    during 2-4 s and again during 6-7 s, over a dark grey background."""
    path = tmp_path_factory.mktemp("clips") / "dog.mp4"
    per_frame = SAMPLE_RATE // FPS
    t = np.arange(SECONDS * SAMPLE_RATE) / SAMPLE_RATE
    tone = (0.25 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    with av.open(str(path), "w") as out:
        video = out.add_stream("mpeg4", rate=FPS)
        video.width, video.height, video.pix_fmt = WIDTH, HEIGHT, "yuv420p"
        video.bit_rate = 2_000_000
        sound = out.add_stream("aac", rate=SAMPLE_RATE, layout="mono")
        for i in range(SECONDS * FPS):
            image = np.full((HEIGHT, WIDTH, 3), 30, dtype=np.uint8)
            if any(start * FPS <= i < end * FPS for start, end in DOG_SEEN):
                x = 4 + i % 30
                image[16:32, x : x + 16] = GREEN
            out.mux(video.encode(av.VideoFrame.from_ndarray(image, format="rgb24")))
            samples = tone[None, i * per_frame : (i + 1) * per_frame]
            frame = av.AudioFrame.from_ndarray(samples, format="fltp", layout="mono")
            frame.sample_rate, frame.pts = SAMPLE_RATE, i * per_frame
            frame.time_base = Fraction(1, SAMPLE_RATE)
            out.mux(sound.encode(frame))
        out.mux(video.encode())
        out.mux(sound.encode())
    return path


def analyse(client: TestClient, monkeypatch: pytest.MonkeyPatch, clip: Path, detector: str) -> str:
    """Upload ``clip`` and run the app's Analyse route with ``detector``, on the CPU."""
    monkeypatch.setenv("VIBE_BACKEND", "local")
    monkeypatch.setenv("VIBE_VISION_DETECTORS", detector)
    project_id = upload(client, clip)["project_id"]
    response = client.post(f"/api/projects/{project_id}/analysis")
    assert response.status_code == 200, response.text
    assert response.json()["analysed"] is True
    return project_id


def request(client: TestClient, project_id: str, text: str) -> dict:
    response = client.post(f"/api/projects/{project_id}/requests", json={"text": text})
    assert response.status_code == 200, response.text
    return response.json()


def accept(client: TestClient, project_id: str) -> dict:
    response = client.post(f"/api/projects/{project_id}/preview/accept")
    assert response.status_code == 200, response.text
    return response.json()


def cuts(client: TestClient, project_id: str) -> list[tuple[float, float]]:
    return [(c["start"], c["end"]) for c in get(client, project_id, "state")["cuts"]]


def green_frames(path: Path) -> tuple[int, int]:
    """How many frames the file has, and how many show the green square."""
    total = seen = 0
    with av.open(str(path)) as container:
        for frame in container.decode(video=0):
            image = frame.to_ndarray(format="rgb24").astype(np.int16)
            close = np.all(np.abs(image - np.array(GREEN)) <= 60, axis=2)
            total += 1
            seen += int(close.sum() >= 4)  # the stub detector's own min_pixels
    return total, seen


@pytest.fixture
def dog_project(client: TestClient, monkeypatch: pytest.MonkeyPatch, dog_clip: Path) -> str:
    return analyse(client, monkeypatch, dog_clip, "stub:color=green,label=dog")


def test_the_chat_request_previews_one_cut_per_sighting_and_applies_on_accept(
    client: TestClient, dog_project: str
) -> None:
    proposed = request(client, dog_project, "cut every part with the dog")

    assert proposed["status"] == "preview", proposed
    assert proposed["reply"].startswith("Cut 2 parts where a dog is on screen (")
    assert cuts(client, dog_project) == []  # nothing written before accept

    assert accept(client, dog_project)["status"] == "applied"

    made = cuts(client, dog_project)
    assert len(made) == 2
    for (start, end), (seen_from, seen_to) in zip(made, DOG_SEEN, strict=True):
        assert start <= seen_from and end >= seen_to, (made, DOG_SEEN)  # covers the dog
        assert start >= seen_from - SLACK and end <= seen_to + SLACK, (made, DOG_SEEN)


def test_the_export_has_no_frame_with_the_dog_and_the_right_length(
    client: TestClient, storage: Storage, dog_project: str
) -> None:
    request(client, dog_project, "cut every part with the dog")
    accept(client, dog_project)
    removed = sum(end - start for start, end in cuts(client, dog_project))

    made = export(client, dog_project)

    path = storage.open_project(dog_project).exports_dir / made["name"]
    total, seen = green_frames(path)
    assert seen == 0
    assert total > 0
    assert made["duration"] == pytest.approx(SECONDS - removed, abs=0.2)


def test_the_source_clip_does_show_the_dog(dog_clip: Path) -> None:
    """Guards the test above: the green square survives encoding, so 0 seen means cut."""
    total, seen = green_frames(dog_clip)

    assert total == SECONDS * FPS
    assert seen == sum(round((end - start) * FPS) for start, end in DOG_SEEN)


def test_one_undo_brings_every_part_back_and_redo_cuts_them_again(
    client: TestClient, dog_project: str
) -> None:
    request(client, dog_project, "cut every part with the dog")
    accept(client, dog_project)
    made = cuts(client, dog_project)

    assert client.post(f"/api/projects/{dog_project}/undo").status_code == 200
    assert cuts(client, dog_project) == []
    assert client.post(f"/api/projects/{dog_project}/redo").status_code == 200
    assert cuts(client, dog_project) == made


def test_rejecting_the_preview_leaves_the_dog_in_the_export(
    client: TestClient, storage: Storage, dog_project: str
) -> None:
    request(client, dog_project, "cut every part with the dog")
    response = client.post(f"/api/projects/{dog_project}/preview/reject")
    assert response.status_code == 200, response.text

    made = export(client, dog_project)

    assert cuts(client, dog_project) == []
    path = storage.open_project(dog_project).exports_dir / made["name"]
    assert green_frames(path)[1] > 0
    assert made["duration"] == pytest.approx(SECONDS, abs=0.2)


def test_an_analysis_that_never_looked_for_dogs_cuts_nothing_and_says_so(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, dog_clip: Path
) -> None:
    # Only "faces" (the stub finds the green square, but calls it a face): no dog track.
    project_id = analyse(client, monkeypatch, dog_clip, "stub:color=green,label=face")

    reply = request(client, project_id, "cut every part with the dog")

    assert reply["status"] == "not_applied", reply
    assert "no dog was seen" in reply["reply"]
    assert cuts(client, project_id) == []
    assert get(client, project_id, "preview") is None
