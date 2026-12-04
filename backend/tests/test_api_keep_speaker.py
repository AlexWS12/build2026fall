"""F-34 phase B through the requests route on the stub backend: "keep only the main speaker"
from the chat, with the F-32 fixture's speaker turns cached, to the timeline, the reply, undo
and the export. No GPU, no network, no LLM."""

# ruff: noqa: F811  (the fixtures come from test_api_projects and are used by name)

import json
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient
from test_api_projects import (  # noqa: F401
    DIARIZATION_FIXTURE,
    client,
    export,
    long_clip,
    storage,
    upload,
)

from vibe.modules import write_json
from vibe.modules.diarize import KIND
from vibe.storage import Storage
from vibe.video import extract_audio

THREE_SPEAKERS = {
    "model": "fixture-three-speakers",
    "speakers": ["S1", "S2", "S3"],
    "turns": [
        {"start": 0.5, "end": 2.0, "speaker": "S1"},
        {"start": 2.0, "end": 7.0, "speaker": "S2"},
        {"start": 7.5, "end": 9.5, "speaker": "S3"},
    ],
}
"""Speaker 2 talks the most (5 s), nobody talks over anyone: fits the 10 s ``long_clip``."""


def _cache(storage: Storage, project_id: str, diarization: dict) -> None:
    sha256 = storage.open_project(project_id).info.video.sha256
    write_json(storage, sha256, KIND, "fixture-00000000", diarization)


def _say(client: TestClient, project_id: str, text: str) -> dict:
    response = client.post(f"/api/projects/{project_id}/requests", json={"text": text})
    assert response.status_code == 200, response.text
    return response.json()


def _mutes(client: TestClient, project_id: str) -> list[tuple]:
    mutes = client.get(f"/api/projects/{project_id}/state").json()["mutes"]
    return sorted((m["speaker"], m["start"], m["end"]) for m in mutes)


def test_keep_only_the_main_speaker_mutes_the_others_as_one_undo_step(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]

    # Never diarized: asked, with how to get the turns, and nothing is muted.
    reply = _say(client, project_id, "keep only the main speaker")
    assert reply["status"] == "clarify" and "vibe.modules.diarize" in reply["reply"]
    assert _mutes(client, project_id) == []

    _cache(storage, project_id, THREE_SPEAKERS)

    reply = _say(client, project_id, "keep only the main speaker")

    assert reply["status"] == "applied"
    assert reply["reply"] == "Speaker 2 talks the most (5 s); I muted speakers 1 and 3."
    assert _mutes(client, project_id) == [("S1", 0, None), ("S3", 0, None)]
    history = client.get(f"/api/projects/{project_id}/history").json()["requests"]
    assert [r["status"] for r in history] == ["applied"]  # one request, not two

    undone = client.post(f"/api/projects/{project_id}/undo")

    assert undone.status_code == 200
    assert _mutes(client, project_id) == []


def test_mute_everyone_but_speaker_1_from_chat_to_export(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    _cache(storage, project_id, json.loads(DIARIZATION_FIXTURE.read_text()))

    # Who "her" is isn't known: asked, nothing muted.
    reply = _say(client, project_id, "only keep her voice")
    assert reply["status"] == "clarify" and "speaker 1" in reply["reply"]
    assert _mutes(client, project_id) == []

    reply = _say(client, project_id, "mute everyone but speaker 1")

    assert reply["status"] == "applied"
    assert reply["reply"].startswith("Kept speaker 1 (5 s of talk); I muted speaker 2.")
    assert "(0.5 s in all), speaker 1 is muted too" in reply["reply"]  # the overlap, said
    assert _mutes(client, project_id) == [("S2", 0, None)]

    made = export(client, project_id)
    samples, rate = extract_audio(storage.open_project(project_id).exports_dir / made["name"])

    def level(start: float, end: float) -> float:
        return float(np.abs(samples[round(start * rate) : round(end * rate)]).max())

    assert level(4.1, 5.9) < 0.01 and level(8.1, 9.4) < 0.01  # speaker 2 is silent
    assert level(1.0, 3.4) > 0.1 and level(6.6, 7.9) > 0.1  # speaker 1 still sounds
    assert any("also silenced" in i for i in made["issues"])  # 3.5-4.0, where they overlap


def test_one_speaker_or_a_tie_writes_nothing(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    _cache(
        storage,
        project_id,
        {
            "model": "fixture-tie",
            "speakers": ["S1", "S2"],
            "turns": [
                {"start": 0.0, "end": 4.0, "speaker": "S1"},
                {"start": 5.0, "end": 9.0, "speaker": "S2"},
            ],
        },
    )

    reply = _say(client, project_id, "mute everyone except the main speaker")

    assert reply["status"] == "clarify" and "talk about as long" in reply["reply"]
    assert _mutes(client, project_id) == []
