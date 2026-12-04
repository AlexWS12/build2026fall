"""GET /api/projects/{id}/captions (F-61): SRT and WebVTT from the cached transcript, following
the applied timeline; and ``POST .../exports?captions=burn``, which draws them into the export."""

# ruff: noqa: F811  (the fixtures come from test_api_projects and are used by name)

from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from test_api_projects import ask, cache_transcript, client, long_clip, storage, upload  # noqa: F401

from vibe.modules.transcribe import Segment, Transcript, TranscriptAnalysis, Word
from vibe.storage import Storage
from vibe.video import VideoReader


def _words(*items: tuple[float, float, str]) -> Transcript:
    words = [Word(start=a, end=b, text=t, probability=0.9) for a, b, t in items]
    text = " ".join(w.text for w in words)
    return Transcript(
        model="test",
        language="en",
        segments=[Segment(start=words[0].start, end=words[-1].end, text=text, words=words)],
    )


# Two sentences a pause apart, so they are two cues: 1-2 s and 6-7 s.
SPEECH = _words((1.0, 1.4, "hello"), (1.5, 2.0, "there"), (6.0, 6.4, "good"), (6.5, 7.0, "bye"))


def captions(client: TestClient, project_id: str, query: str = "") -> object:
    return client.get(f"/api/projects/{project_id}/captions{query}")


def trim(client: TestClient, project_id: str, start: float, end: float) -> None:
    response = client.post(f"/api/projects/{project_id}/trim", json={"start": start, "end": end})
    assert response.status_code == 200, response.text


def test_srt_body_and_content_type(client: TestClient, storage: Storage, long_clip: Path) -> None:
    project_id = upload(client, long_clip)["project_id"]
    cache_transcript(storage, project_id, SPEECH)

    response = captions(client, project_id, "?format=srt")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/x-subrip; charset=utf-8"
    assert response.text == (
        "1\n00:00:01,000 --> 00:00:02,000\nhello there\n\n"
        "2\n00:00:06,000 --> 00:00:07,000\ngood bye\n"
    )


def test_vtt_is_the_default(client: TestClient, storage: Storage, long_clip: Path) -> None:
    project_id = upload(client, long_clip)["project_id"]
    cache_transcript(storage, project_id, SPEECH)

    response = captions(client, project_id)

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/vtt; charset=utf-8"
    assert response.text.startswith("WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nhello there\n")


def test_the_response_is_not_cached_and_names_a_file(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    cache_transcript(storage, project_id, SPEECH)

    response = captions(client, project_id, "?format=srt")

    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-disposition"] == 'inline; filename="demo.srt"'


@pytest.mark.parametrize("name", ["café.mp4", 'a"b.mp4'])
def test_an_unsafe_project_name_falls_back_to_captions(
    client: TestClient, storage: Storage, long_clip: Path, name: str
) -> None:
    project_id = upload(client, long_clip, name)["project_id"]
    cache_transcript(storage, project_id, SPEECH)

    response = captions(client, project_id)

    assert response.headers["content-disposition"] == 'inline; filename="captions.vtt"'


def test_a_cut_shifts_output_times_and_source_timing_keeps_them(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    cache_transcript(storage, project_id, SPEECH)
    trim(client, project_id, 5, 10)  # cuts 0-5 s: "hello there" goes, "good bye" moves to 1-2 s

    output = captions(client, project_id, "?format=srt").text
    source = captions(client, project_id, "?format=srt&timing=source").text

    assert output == "1\n00:00:01,000 --> 00:00:02,000\ngood bye\n"
    assert source == "1\n00:00:06,000 --> 00:00:07,000\ngood bye\n"


def test_a_muted_word_is_missing(client: TestClient, storage: Storage, long_clip: Path) -> None:
    project_id = upload(client, long_clip)["project_id"]
    cache_transcript(storage, project_id, SPEECH)
    assert ask(client, project_id, "mute the first 3 seconds")["status"] == "applied"

    text = captions(client, project_id, "?format=srt").text

    assert "hello" not in text and "there" not in text
    assert "good bye" in text


def test_captions_follow_the_applied_timeline_not_a_waiting_preview(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    cache_transcript(storage, project_id, SPEECH)
    reply = client.post(
        f"/api/projects/{project_id}/requests", json={"text": "cut the first 3 seconds"}
    ).json()
    assert reply["status"] == "preview"

    response = captions(client, project_id, "?format=srt")

    assert response.status_code == 200
    assert "hello there" in response.text


def test_no_transcript_is_404(client: TestClient, long_clip: Path) -> None:
    project_id = upload(client, long_clip)["project_id"]

    response = captions(client, project_id)

    assert response.status_code == 404
    assert response.json()["detail"] == "no transcript yet: transcribe the video first"


def test_an_unknown_project_is_404(client: TestClient) -> None:
    assert captions(client, "prj_nope").status_code == 404


@pytest.mark.parametrize("query", ["?format=ass", "?timing=later"])
def test_a_bad_option_is_422(client: TestClient, storage: Storage, long_clip: Path, query: str):
    project_id = upload(client, long_clip)["project_id"]
    cache_transcript(storage, project_id, SPEECH)

    assert captions(client, project_id, query).status_code == 422


@pytest.mark.parametrize("content", ["{not json", '{"old": "format"}'])
def test_a_corrupt_transcript_cache_is_503_and_the_log_names_it(
    client: TestClient,
    storage: Storage,
    long_clip: Path,
    caplog: pytest.LogCaptureFixture,
    content: str,
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    video = storage.open_project(project_id).info.video
    path = storage.cache_path(video.sha256, "transcript", TranscriptAnalysis().key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)

    response = captions(client, project_id)

    assert response.status_code == 503
    assert path.name in caplog.text
    assert path.read_text() == content


# --- POST /api/projects/{id}/exports?captions=burn ------------------------------------------


def export(client: TestClient, project_id: str, query: str = "") -> object:
    return client.post(f"/api/projects/{project_id}/exports{query}")


def frame(storage: Storage, project_id: str, name: str, t: float) -> np.ndarray:
    path = storage.open_project(project_id).exports_dir / name
    with VideoReader(path) as reader:
        return reader.read_at(t).image.astype(np.int16)


def test_burn_draws_the_cues_into_the_export(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    cache_transcript(storage, project_id, SPEECH)

    plain = export(client, project_id)
    burned = export(client, project_id, "?captions=burn")

    assert plain.status_code == burned.status_code == 200, burned.text
    assert burned.json()["issues"] == []
    a, b = plain.json()["name"], burned.json()["name"]
    during, between = 1.5, 4.0  # "hello there" shows 1-2 s; nothing at 4 s
    diff = np.abs(frame(storage, project_id, a, during) - frame(storage, project_id, b, during))
    assert diff[16:].max() > 40, "the caption is drawn at the bottom"
    assert diff[:4].max() <= 6, "and nowhere near the top"
    still = np.abs(frame(storage, project_id, a, between) - frame(storage, project_id, b, between))
    assert still.max() <= 6, "no caption between cues"


def test_burn_follows_the_cuts(client: TestClient, storage: Storage, long_clip: Path) -> None:
    project_id = upload(client, long_clip)["project_id"]
    cache_transcript(storage, project_id, SPEECH)
    trim(client, project_id, 5, 10)  # "good bye" moves from 6-7 s to 1-2 s

    plain = export(client, project_id).json()["name"]
    burned = export(client, project_id, "?captions=burn").json()["name"]

    for t, drawn in ((1.5, True), (0.5, False), (3.0, False)):
        diff = np.abs(frame(storage, project_id, plain, t) - frame(storage, project_id, burned, t))
        assert bool(diff.max() > 40) is drawn, t


def test_burn_without_a_transcript_is_refused_and_the_plain_export_works(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]

    response = export(client, project_id, "?captions=burn")

    assert response.status_code == 422
    assert response.json()["detail"].startswith("can't burn in captions: no transcript yet")
    assert list(storage.open_project(project_id).exports_dir.iterdir()) == []
    assert export(client, project_id).status_code == 200


def test_burn_with_every_word_muted_says_nothing_was_drawn(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    cache_transcript(storage, project_id, SPEECH)
    assert ask(client, project_id, "mute the whole video")["status"] == "applied"

    response = export(client, project_id, "?captions=burn")

    assert response.status_code == 200, response.text
    assert response.json()["issues"] == [
        "no captions burned in: no words are left after the cuts and mutes"
    ]


def test_a_bad_captions_option_is_422(client: TestClient, storage: Storage, long_clip: Path):
    project_id = upload(client, long_clip)["project_id"]
    cache_transcript(storage, project_id, SPEECH)

    assert export(client, project_id, "?captions=soft").status_code == 422
