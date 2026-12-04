"""F-23 end to end: "cut the silences" from a generated clip to the exported file.

Nothing is handed over: the app measures the clip's sound (and caches it), the planner reads the
chat request, the cuts wait as a preview, and the export is checked for length and for long
silences. No GPU, no model: loudness is plain signal maths.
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
    clip,
    export,
    get,
    storage,
    upload,
)

from vibe.modules import loudness
from vibe.storage import Storage

SECONDS, FPS, SAMPLE_RATE = 10, 10, 16000
PAUSES = [(2.0, 4.0), (6.0, 7.5)]
"""When nobody is heard in the clip; a 440 Hz tone (the "talk") plays the rest of the time."""
SLACK = 0.3
"""How far a cut's edge may be from the pause's edge padded by 0.15 s: one 20 ms hop, and the AAC
encoder's smearing of a hard on/off edge."""


def make_clip(path: Path, pauses: list[tuple[float, float]], seconds: int = SECONDS) -> Path:
    """``seconds`` long, 32x32 at 10 fps, a tone except during ``pauses``."""
    per_frame = SAMPLE_RATE // FPS
    t = np.arange(seconds * SAMPLE_RATE) / SAMPLE_RATE
    tone = (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    for a, b in pauses:
        tone[round(a * SAMPLE_RATE) : round(b * SAMPLE_RATE)] = 0
    with av.open(str(path), "w") as out:
        video = out.add_stream("mpeg4", rate=FPS)
        video.width, video.height, video.pix_fmt = 32, 32, "yuv420p"
        sound = out.add_stream("aac", rate=SAMPLE_RATE, layout="mono")
        for i in range(seconds * FPS):
            image = np.full((32, 32, 3), 40 + 2 * i % 200, dtype=np.uint8)
            out.mux(video.encode(av.VideoFrame.from_ndarray(image, format="rgb24")))
            samples = tone[None, i * per_frame : (i + 1) * per_frame]
            frame = av.AudioFrame.from_ndarray(samples, format="fltp", layout="mono")
            frame.sample_rate, frame.pts = SAMPLE_RATE, i * per_frame
            frame.time_base = Fraction(1, SAMPLE_RATE)
            out.mux(sound.encode(frame))
        out.mux(video.encode())
        out.mux(sound.encode())
    return path


@pytest.fixture(scope="module")
def talk_clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_clip(tmp_path_factory.mktemp("clips") / "talk.mp4", PAUSES)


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


def longest_silence(path: Path) -> float:
    """The longest run of quiet (40 dB under the loudest) in a file, in seconds."""
    levels = loudness.measure_levels(str(path))
    top = max(levels)
    longest = run = 0
    for level in levels:
        run = run + 1 if level < top - 40 else 0
        longest = max(longest, run)
    return longest * loudness.HOP_S


def test_the_chat_request_previews_one_cut_per_pause_and_applies_on_accept(
    client: TestClient, talk_clip: Path
) -> None:
    project_id = upload(client, talk_clip)["project_id"]

    proposed = request(client, project_id, "cut the silences")

    assert proposed["status"] == "preview", proposed
    assert proposed["reply"].startswith("Cut 2 silent parts, pauses of 1 s or more (")
    assert cuts(client, project_id) == []  # nothing written before accept

    assert accept(client, project_id)["status"] == "applied"

    made = cuts(client, project_id)
    assert len(made) == 2
    for (start, end), (a, b) in zip(made, PAUSES, strict=True):
        assert start == pytest.approx(a + 0.15, abs=SLACK), made
        assert end == pytest.approx(b - 0.15, abs=SLACK), made


def test_the_export_is_shorter_by_the_cuts_and_has_no_long_silence(
    client: TestClient, storage: Storage, talk_clip: Path
) -> None:
    project_id = upload(client, talk_clip)["project_id"]
    request(client, project_id, "cut the silences")
    accept(client, project_id)
    removed = sum(end - start for start, end in cuts(client, project_id))

    made = export(client, project_id)

    path = storage.open_project(project_id).exports_dir / made["name"]
    assert made["duration"] == pytest.approx(SECONDS - removed, abs=0.2)
    assert longest_silence(path) < 0.6  # the 2 s and 1.5 s pauses are gone
    assert longest_silence(talk_clip) >= 1.9  # guards the line above: the source has them


def test_a_minimum_length_leaves_shorter_pauses_in(client: TestClient, talk_clip: Path) -> None:
    project_id = upload(client, talk_clip)["project_id"]

    proposed = request(client, project_id, "cut the pauses longer than 1.8 seconds")

    assert proposed["status"] == "preview", proposed
    assert proposed["reply"].startswith("Cut the silent part, pauses of 1.8 s or more (0:02")


def test_the_levels_are_cached_so_the_next_request_decodes_nothing(
    client: TestClient, storage: Storage, talk_clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    info = upload(client, talk_clip)
    request(client, info["project_id"], "cut the silences")
    cached = storage.cache_path(info["video"]["sha256"], loudness.KIND, loudness.KEY)
    assert cached.is_file()

    def decode(*args: object, **kwargs: object) -> list[float]:
        raise AssertionError("decoded again")

    monkeypatch.setattr(loudness, "measure_levels", decode)
    client.post(f"/api/projects/{info['project_id']}/preview/reject")

    assert request(client, info["project_id"], "remove the dead air")["status"] == "preview"


def test_other_requests_never_measure_the_sound(
    client: TestClient, storage: Storage, talk_clip: Path
) -> None:
    info = upload(client, talk_clip)

    request(client, info["project_id"], "mute the first 2 seconds")

    cached = storage.cache_path(info["video"]["sha256"], loudness.KIND, loudness.KEY)
    assert not cached.exists()


def test_a_clip_with_no_sound_cuts_nothing_and_says_so(client: TestClient, clip: Path) -> None:
    project_id = upload(client, clip)["project_id"]

    reply = request(client, project_id, "cut the silences")

    assert reply["status"] == "not_applied", reply
    assert "it has no sound" in reply["reply"]
    assert cuts(client, project_id) == []
    assert get(client, project_id, "preview") is None


def test_a_clip_that_is_all_silence_cuts_nothing_and_says_so(
    client: TestClient, tmp_path: Path
) -> None:
    quiet = make_clip(tmp_path / "quiet.mp4", [(0, SECONDS)])
    project_id = upload(client, quiet)["project_id"]

    reply = request(client, project_id, "cut the silences")

    assert reply["status"] == "not_applied", reply
    assert "nothing can be heard" in reply["reply"]
    assert cuts(client, project_id) == []


def test_after_cutting_a_pause_by_hand_it_is_not_cut_again(
    client: TestClient, talk_clip: Path
) -> None:
    project_id = upload(client, talk_clip)["project_id"]
    request(client, project_id, "cut 0:01 to 0:05")  # takes the first pause with it
    accept(client, project_id)

    proposed = request(client, project_id, "cut the silences")

    assert proposed["status"] == "preview", proposed
    # Only the second pause is left: source 6-7.5 plays at 2-3.5 once 4 s are gone.
    assert proposed["reply"].startswith("Cut the silent part, pauses of 1 s or more (0:02.")


def test_a_clip_without_sound_in_a_multi_clip_project_is_silence(
    client: TestClient, talk_clip: Path, clip: Path
) -> None:
    files = [("file", (p.name, p.read_bytes(), "video/mp4")) for p in (talk_clip, clip)]
    response = client.post("/api/projects", files=files)
    assert response.status_code == 201, response.text
    project_id = response.json()["project_id"]
    spans = get(client, project_id, "state")["clips"]
    assert len(spans) == 2  # guards the test: a multi-clip project

    proposed = request(client, project_id, "cut the silences")

    assert proposed["status"] == "preview", proposed
    accept(client, project_id)
    made = cuts(client, project_id)
    assert len(made) == 3  # both pauses, then the soundless clip from just after the tone
    assert made[-1][0] == pytest.approx(spans[1]["start"] + 0.15, abs=SLACK)
    assert made[-1][1] == pytest.approx(spans[1]["end"], abs=0.05)
