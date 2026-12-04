"""F-65 phase 2 through the API: a look request with ``VIBE_CODEGEN`` on is written as code,
checked, kept with the project by hash and previewed with the masks drawn before and after the
look. It is never applied: the timeline, the history and F-44's waiting preview stay as they
were. Off by default.
"""

# ruff: noqa: F811  (the fixtures come from test_api_projects and are used by name)

from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from test_api_projects import (  # noqa: F401
    analysed,
    client,
    empty,
    get,
    log_bytes,
    long_clip,
    storage,
    upload,
)

from vibe.agent.planner import GENERIC_QUESTION
from vibe.api import projects
from vibe.modules.codegen import Generated, store
from vibe.storage import Storage
from vibe.video import VideoReader, probe


def ask(client: TestClient, project_id: str, text: str) -> dict:
    response = client.post(f"/api/projects/{project_id}/requests", json={"text": text})
    assert response.status_code == 200, response.text
    return response.json()


def generated_dir(storage: Storage, project_id: str) -> Path:
    return storage.open_project(project_id).dir / store.FOLDER


def exports(storage: Storage, project_id: str) -> list[Path]:
    folder = storage.open_project(project_id).exports_dir
    return sorted(folder.iterdir()) if folder.exists() else []


def fake_code(monkeypatch: pytest.MonkeyPatch, source: str) -> None:
    monkeypatch.setattr(projects.codegen, "generate", lambda request: Generated(source, "stub"))


@pytest.fixture
def project_id(client: TestClient, long_clip: Path) -> str:
    return upload(client, long_clip)["project_id"]


@pytest.fixture
def codegen_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIBE_CODEGEN", "stub")


@pytest.mark.parametrize("value", [None, "off", "bogus"])
def test_off_by_default_the_old_reply(
    client: TestClient,
    storage: Storage,
    project_id: str,
    monkeypatch: pytest.MonkeyPatch,
    value: str | None,
) -> None:
    if value is None:
        monkeypatch.delenv("VIBE_CODEGEN", raising=False)
    else:
        monkeypatch.setenv("VIBE_CODEGEN", value)

    reply = ask(client, project_id, "make it black and white")

    assert reply["status"] == "clarify"
    assert reply["reply"].startswith(GENERIC_QUESTION)
    assert not generated_dir(storage, project_id).exists()
    assert exports(storage, project_id) == []


@pytest.mark.usefixtures("codegen_on")
def test_a_look_is_kept_and_previewed_but_never_applied(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    before = log_bytes(storage, project_id)

    reply = ask(client, project_id, "make it black and white")

    assert reply["status"] == "not_applied"
    assert "isn't applied" in reply["reply"]
    assert reply["reply"].endswith("Nothing was changed.")
    url = reply["reply"].split(": ", 1)[1].split(". ", 1)[0]
    assert url.startswith(f"/api/projects/{project_id}/exports/export_")
    video = client.get(url)
    assert video.status_code == 200
    assert video.headers["content-type"] == "video/mp4"
    # Kept by hash, and it reads back checked.
    kept = sorted(generated_dir(storage, project_id).glob("*.py"))
    assert len(kept) == 1
    sha = kept[0].stem
    assert sha[:12] in reply["reply"]
    assert store.load(generated_dir(storage, project_id), sha).code.source == kept[0].read_text()
    # Nothing else moved: no op, no history, nothing waiting for Apply.
    assert log_bytes(storage, project_id) == before
    assert empty(get(client, project_id, "state"))
    assert client.get(f"/api/projects/{project_id}/preview").json() is None
    assert client.post(f"/api/projects/{project_id}/undo").status_code == 400
    # The chat keeps the reply like any other.
    messages = get_list(client, project_id, "messages")
    assert messages[-1]["status"] == "not_applied"


@pytest.mark.usefixtures("codegen_on")
def test_the_reply_says_how_long_the_preview_really_is(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    """Dry run 5, bug 3: after a trim from 1.3 s the preview is 3.7 s, not "the first 5"."""
    assert (
        "(the first 5 seconds, silent"
        in ask(client, project_id, "make it black and white")["reply"]
    )
    trim = client.post(f"/api/projects/{project_id}/trim", json={"start": 1.3, "end": 9})
    assert trim.status_code == 200, trim.text

    reply = ask(client, project_id, "make it black and white")["reply"]

    # Source 0-5 minus the trimmed 0-1.3, give or take the frame at the trim point (10 fps).
    said = float(reply.split("(the first ", 1)[1].split(" seconds, silent", 1)[0])
    assert said == pytest.approx(3.7, abs=0.11)
    name = reply.split("/exports/", 1)[1].split(".mp4", 1)[0] + ".mp4"
    path = storage.open_project(project_id).exports_dir / name
    assert probe(path).duration == pytest.approx(said, abs=0.051)  # what the file really is


def get_list(client: TestClient, project_id: str, what: str) -> list:
    response = client.get(f"/api/projects/{project_id}/{what}")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.usefixtures("codegen_on")
def test_the_preview_draws_the_masks_over_the_look(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    analysed(storage, project_id)
    assert ask(client, project_id, "black box the faces")["status"] == "applied"

    reply = ask(client, project_id, "invert the colors")  # the clip is dark: inverted, bright

    name = reply["reply"].split("/exports/", 1)[1].split(".", 1)[0] + ".mp4"
    path = storage.open_project(project_id).exports_dir / name
    with VideoReader(path) as reader:
        image = reader.read_at(0.0).image.astype(np.float64)
    assert image[0:4, 0:4].mean() > 200  # the look
    assert image[12:20, 12:20].mean() < 40  # the black box on the face, drawn after it


@pytest.mark.usefixtures("codegen_on")
def test_the_models_cannot_is_refused_with_its_reason(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    reply = ask(client, project_id, "make it look like a watercolour painting")

    assert reply["status"] == "not_applied"
    assert (
        "I can't make that look: the stub backend only knows a few colour effects"
        in (reply["reply"])
    )
    assert not generated_dir(storage, project_id).exists()
    assert exports(storage, project_id) == []


@pytest.mark.usefixtures("codegen_on")
def test_unsafe_code_is_refused_before_it_runs(
    client: TestClient, storage: Storage, project_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_code(monkeypatch, "import os\n\ndef edit_frame(frame, t):\n    return frame\n")

    reply = ask(client, project_id, "make it black and white")

    assert reply["status"] == "not_applied"
    assert "didn't pass the safety check" in reply["reply"]
    assert not generated_dir(storage, project_id).exists()
    assert exports(storage, project_id) == []


@pytest.mark.usefixtures("codegen_on")
def test_code_that_fails_when_it_runs_leaves_no_preview(
    client: TestClient, storage: Storage, project_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_code(monkeypatch, "def edit_frame(frame, t):\n    return frame[:2]\n")
    before = log_bytes(storage, project_id)

    reply = ask(client, project_id, "make it black and white")

    assert reply["status"] == "not_applied"
    assert "failed when it ran" in reply["reply"]
    assert exports(storage, project_id) == []
    assert log_bytes(storage, project_id) == before


@pytest.mark.usefixtures("codegen_on")
def test_requests_the_planner_handles_are_untouched(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    assert ask(client, project_id, "mute 0:01 to 0:02")["status"] == "applied"
    assert ask(client, project_id, "speed it up")["reply"].startswith(GENERIC_QUESTION)
    assert ask(client, project_id, "cut 0:02 to 0:04")["status"] == "preview"
    assert not generated_dir(storage, project_id).exists()
