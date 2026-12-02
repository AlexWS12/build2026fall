"""Point at something, then say what to do with it (F-66): a chat request's ``selection``.
Stub mode: the template planner, no LLM, no GPU."""

# ruff: noqa: F811  (the fixtures come from the other API tests and are used by name)

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_api_projects import (  # noqa: F401
    analysed,
    client,
    get,
    log_bytes,
    long_clip,
    storage,
    upload,
)
from test_api_targets import at, fresh_frame_index_cache, target_clip  # noqa: F401

from vibe.api import projects
from vibe.storage import Storage


def ask(client: TestClient, project_id: str, text: str, **selection: object):
    body: dict[str, object] = {"text": text}
    if selection:
        body["selection"] = selection
    return client.post(f"/api/projects/{project_id}/requests", json=body)


# --- Masking what was pointed at --------------------------------------------------------------


def test_blur_this_masks_the_clicked_target_while_it_is_tracked(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    face_id = analysed(storage, project_id)

    response = ask(client, project_id, "pixelate this", t=0.2, point=[0.5, 0.5])

    assert response.status_code == 200, response.text
    reply = response.json()
    assert reply["status"] == "applied", reply
    assert [s["tool"] for s in reply["steps"]] == ["selected_targets", "add_mask"]
    assert (
        reply["reply"] == "Pixelated what you pointed at, while it's on screen (the whole video)."
    )
    [span] = get(client, project_id, "state")["masks"][face_id]
    assert span["effect"]["type"] == "pixelate"
    assert span["end"] is not None  # a detected face: while it's on screen, not the whole clip
    last = get(client, project_id, "history")["requests"][-1]
    assert (last["source"], last["status"]) == ("agent", "applied")
    assert storage.open_project(project_id).user_tracks() == []


def test_a_box_over_a_detected_target_uses_that_target(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    face_id = analysed(storage, project_id)

    reply = ask(client, project_id, "blur him", t=0.2, box=[0.25, 0.25, 0.75, 0.75]).json()

    assert reply["status"] == "applied", reply
    assert list(get(client, project_id, "state")["masks"]) == [face_id]
    assert storage.open_project(project_id).user_tracks() == []


def test_a_new_box_is_followed_and_masked_over_the_whole_range(
    client: TestClient, storage: Storage, target_clip: Path
) -> None:
    project_id = upload(client, target_clip)["project_id"]

    reply = ask(client, project_id, "box out this until 0:02", t=1.0, box=at(20)).json()

    assert reply["status"] == "applied", reply
    assert reply["reply"] == (
        "Covered what you pointed at with a black box (0:00–0:02)."
        " I followed your box from 0:00 to 0:02.9."
    )
    [track] = storage.open_project(project_id).user_tracks()
    [span] = get(client, project_id, "state")["masks"][track.track_id]
    # A drawn box is held over the whole range asked for, not only where it was followed.
    assert (span["start"], span["end"], span["effect"]["type"]) == (0, 2, "box")

    assert client.post(f"/api/projects/{project_id}/undo").status_code == 200
    assert get(client, project_id, "state")["masks"] == {}


# --- Asking instead of guessing -----------------------------------------------------------------


def test_blur_this_with_nothing_pointed_at_asks_to_point_first(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    analysed(storage, project_id)
    before = log_bytes(storage, project_id)

    reply = ask(client, project_id, "blur him").json()

    assert reply["status"] == "clarify" and "Point out" in reply["reply"]
    assert log_bytes(storage, project_id) == before


def test_a_selection_the_request_doesnt_use_is_asked_about_and_the_box_is_dropped(
    client: TestClient, storage: Storage, target_clip: Path
) -> None:
    project_id = upload(client, target_clip)["project_id"]
    before = log_bytes(storage, project_id)

    reply = ask(client, project_id, "mute 0:01 to 0:02", t=1.0, box=at(20)).json()

    assert reply["status"] == "clarify" and "You pointed at something" in reply["reply"]
    assert log_bytes(storage, project_id) == before
    assert storage.open_project(project_id).user_tracks() == []  # nothing left unused


def test_a_click_on_nothing_is_400_and_writes_nothing(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    analysed(storage, project_id)
    before = log_bytes(storage, project_id)

    response = ask(client, project_id, "blur this", t=0.2, point=[0.05, 0.05])

    assert response.status_code == 400
    assert "drag a box" in response.json()["detail"]
    assert log_bytes(storage, project_id) == before
    assert get(client, project_id, "messages") == []


@pytest.mark.parametrize(
    "selection",
    [
        {"t": 0, "point": [0.5, 0.5], "box": [0.1, 0.1, 0.2, 0.2]},
        {"t": 0},
        {"t": 0, "point": [1.5, 0.5]},
        {"t": 0, "box": [0.5, 0.5, 0.4, 0.6]},
    ],
)
def test_a_bad_selection_is_422(client: TestClient, long_clip: Path, selection: dict) -> None:
    project_id = upload(client, long_clip)["project_id"]
    response = client.post(
        f"/api/projects/{project_id}/requests", json={"text": "blur this", "selection": selection}
    )
    assert response.status_code == 422


def test_a_failure_after_following_takes_the_box_back(
    client: TestClient,
    storage: Storage,
    target_clip: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = upload(client, target_clip)["project_id"]

    def fail(*args: object, **kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(projects, "execute_request", fail)
    response = ask(client, project_id, "blur this", t=1.0, box=at(20))

    assert response.status_code == 500
    assert storage.open_project(project_id).user_tracks() == []
    assert projects._busy == set()


# --- With a preview (F-44) ------------------------------------------------------------------------


def test_a_preview_keeps_the_selection_until_it_is_applied(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    face_id = analysed(storage, project_id)

    reply = ask(
        client,
        project_id,
        "blur this for the whole video and cut 0:05 to 0:06",
        t=0.2,
        point=[0.5, 0.5],
    ).json()

    assert reply["status"] == "preview", reply
    assert storage.open_project(project_id).pending().selection == [face_id]
    accepted = client.post(f"/api/projects/{project_id}/preview/accept")
    assert accepted.status_code == 200, accepted.text
    state = get(client, project_id, "state")
    assert list(state["masks"]) == [face_id] and state["cuts"]
