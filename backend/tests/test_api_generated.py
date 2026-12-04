"""F-65 through the API: a look request with ``VIBE_CODEGEN`` on is written as code, checked,
kept with the project by hash and previewed with the masks drawn before and after the look
(phase 2). Phase 3 (D-035): the preview waits for a go-ahead like a cut (F-44); applying it writes
an ``apply_look`` op through the toolbox, undo takes it back, and export runs it. Off by default.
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
def test_a_look_is_kept_and_previewed_and_waits_for_a_go_ahead(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    before = log_bytes(storage, project_id)

    reply = ask(client, project_id, "make it black and white")

    assert reply["status"] == "preview"
    assert "Nothing is changed until you apply it" in reply["reply"]
    assert [s["tool"] for s in reply["steps"]] == ["apply_look"]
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
    # Nothing written yet: no op, no history; it waits for Apply, with its preview.
    assert log_bytes(storage, project_id) == before
    assert get(client, project_id, "state")["looks"] == []
    waiting = client.get(f"/api/projects/{project_id}/preview").json()
    assert waiting["look"] == {
        "url": url,
        "description": "make it black and white",
        "code_sha256": sha,
    }
    assert [s["code_sha256"] for s in waiting["state"]["looks"]] == [sha]
    assert waiting["problem"] is None
    assert get(client, project_id, "history")["requests"] == []
    messages = get_list(client, project_id, "messages")
    assert messages[-1]["status"] == "preview"


@pytest.mark.usefixtures("codegen_on")
def test_the_reply_says_how_long_the_preview_really_is(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    """Dry run 5, bug 3: after a trim from 1.3 s the preview is 3.7 s, not "the first 5"."""
    assert (
        "(the first 5 seconds, silent"
        in ask(client, project_id, "make it black and white")["reply"]
    )
    assert client.post(f"/api/projects/{project_id}/preview/reject").status_code == 200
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


# --- Phase 3: apply, undo, export (D-035) ----------------------------------------------------


def accept(client: TestClient, project_id: str) -> dict:
    response = client.post(f"/api/projects/{project_id}/preview/accept")
    assert response.status_code == 200, response.text
    return response.json()


def export_video(client: TestClient, project_id: str) -> dict:
    response = client.post(f"/api/projects/{project_id}/exports")
    assert response.status_code == 200, response.text
    return response.json()


def frame_at(client: TestClient, storage: Storage, project_id: str, url: str, t: float):
    name = url.rsplit("/", 1)[1]
    with VideoReader(storage.open_project(project_id).exports_dir / name) as reader:
        return reader.read_at(t).image.astype(np.float64)


@pytest.mark.usefixtures("codegen_on")
def test_apply_writes_the_look_through_the_toolbox_and_undo_takes_it_back(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    ask(client, project_id, "make it black and white")
    sha = sorted(generated_dir(storage, project_id).glob("*.py"))[0].stem

    reply = accept(client, project_id)

    assert reply["status"] == "applied"
    assert reply["reply"] == (
        "Applied the generated look 'make it black and white' (the whole video)."
    )
    looks = get(client, project_id, "state")["looks"]
    assert [(s["code_sha256"], s["start"], s["end"]) for s in looks] == [(sha, 0, None)]
    (entry,) = get(client, project_id, "history")["requests"]
    assert entry["kinds"] == ["apply_look"] and entry["status"] == "applied"
    assert entry["text"] == "make it black and white"
    assert client.get(f"/api/projects/{project_id}/preview").json() is None

    assert client.post(f"/api/projects/{project_id}/undo").status_code == 200
    assert get(client, project_id, "state")["looks"] == []
    assert get(client, project_id, "history")["requests"][0]["status"] == "undone"
    assert client.post(f"/api/projects/{project_id}/redo").status_code == 200
    assert len(get(client, project_id, "state")["looks"]) == 1


@pytest.mark.usefixtures("codegen_on")
def test_discarding_a_look_writes_nothing(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    before = log_bytes(storage, project_id)
    ask(client, project_id, "make it black and white")

    response = client.post(f"/api/projects/{project_id}/preview/reject")

    assert response.status_code == 200 and response.json()["status"] == "not_applied"
    assert log_bytes(storage, project_id) == before
    assert get(client, project_id, "state")["looks"] == []


@pytest.mark.usefixtures("codegen_on")
def test_export_runs_the_look_and_draws_the_masks_after_it(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    analysed(storage, project_id)
    assert ask(client, project_id, "black box the faces")["status"] == "applied"
    ask(client, project_id, "invert the colors")  # the clip is dark: inverted, bright
    assert accept(client, project_id)["status"] == "applied"

    done = export_video(client, project_id)

    image = frame_at(client, storage, project_id, done["url"], 0.0)
    assert image[0:4, 0:4].mean() > 200  # the look is in the export
    assert image[12:20, 12:20].mean() < 40  # the black box, drawn after it: never un-masked
    # Undone, the export is plain again.
    assert client.post(f"/api/projects/{project_id}/undo").status_code == 200
    plain = frame_at(client, storage, project_id, export_video(client, project_id)["url"], 0.0)
    assert plain[0:4, 0:4].mean() < 40


@pytest.mark.usefixtures("codegen_on")
def test_a_second_look_is_previewed_on_top_of_the_first(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    ask(client, project_id, "invert the colors")
    accept(client, project_id)

    reply = ask(client, project_id, "invert the colors")  # twice inverted: as it was

    url = reply["reply"].split(": ", 1)[1].split(". ", 1)[0]
    assert frame_at(client, storage, project_id, url, 0.0)[0:4, 0:4].mean() < 40
    assert len(client.get(f"/api/projects/{project_id}/preview").json()["state"]["looks"]) == 2


@pytest.mark.usefixtures("codegen_on")
def test_export_fails_clearly_when_a_look_s_code_is_gone(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    ask(client, project_id, "make it black and white")
    accept(client, project_id)
    for path in generated_dir(storage, project_id).glob("*.py"):
        path.unlink()
    before = exports(storage, project_id)

    response = client.post(f"/api/projects/{project_id}/exports")

    assert response.status_code == 422
    assert "can't export this timeline: no generated code" in response.json()["detail"]
    assert exports(storage, project_id) == before  # no file without the look


@pytest.mark.usefixtures("codegen_on")
def test_export_fails_clearly_when_a_look_s_code_was_changed(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    ask(client, project_id, "make it black and white")
    accept(client, project_id)
    for path in generated_dir(storage, project_id).glob("*.py"):
        path.write_text("def edit_frame(frame, t):\n    return frame\n")

    response = client.post(f"/api/projects/{project_id}/exports")

    assert response.status_code == 422
    assert "changed on disk" in response.json()["detail"]


@pytest.mark.usefixtures("codegen_on")
def test_with_codegen_turned_off_a_look_is_neither_applied_nor_exported(
    client: TestClient, storage: Storage, project_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    ask(client, project_id, "make it black and white")
    monkeypatch.setenv("VIBE_CODEGEN", "off")
    before = log_bytes(storage, project_id)

    reply = accept(client, project_id)

    assert reply["status"] == "not_applied"
    assert "generated looks are turned off on this server" in reply["reply"]
    assert log_bytes(storage, project_id) == before

    monkeypatch.setenv("VIBE_CODEGEN", "stub")  # applied while on...
    ask(client, project_id, "make it black and white")
    assert accept(client, project_id)["status"] == "applied"
    monkeypatch.setenv("VIBE_CODEGEN", "off")  # ...then the server turns it off

    response = client.post(f"/api/projects/{project_id}/exports")
    assert response.status_code == 422
    assert "turned off on this server" in response.json()["detail"]


@pytest.mark.usefixtures("codegen_on")
def test_applying_refuses_a_look_whose_code_is_gone(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    ask(client, project_id, "make it black and white")
    for path in generated_dir(storage, project_id).glob("*.py"):
        path.unlink()
    before = log_bytes(storage, project_id)

    reply = accept(client, project_id)

    assert reply["status"] == "not_applied"
    assert "no generated code" in reply["reply"]
    assert log_bytes(storage, project_id) == before


@pytest.mark.usefixtures("codegen_on")
def test_an_old_project_gets_a_look_and_its_header_becomes_version_2(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    project = storage.open_project(project_id)
    project.timeline_path.write_text('{"schema_version": 1}\n', encoding="utf-8")
    assert ask(client, project_id, "mute 0:01 to 0:02")["status"] == "applied"
    assert project.timeline_path.read_text(encoding="utf-8").startswith('{"schema_version": 1}')

    ask(client, project_id, "make it black and white")
    assert accept(client, project_id)["status"] == "applied"

    text = project.timeline_path.read_text(encoding="utf-8")
    assert text.startswith('{"schema_version": 2}')
    state = get(client, project_id, "state")
    assert len(state["looks"]) == 1 and len(state["mutes"]) == 1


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
