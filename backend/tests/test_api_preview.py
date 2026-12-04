"""Preview before apply (F-44): a cut or keep waits for a person to accept it.

Real call path: chat request -> planner -> executor (dry run) -> pending file -> accept or reject
-> timeline. Cuts and keeps only; every other edit still applies at once.
"""

# ruff: noqa: F811  (the fixtures come from test_api_projects and are used by name)

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_api_projects import (  # noqa: F401
    client,
    clip,
    empty,
    get,
    long_clip,
    storage,
    upload,
)

from vibe.agent import Plan, ToolCall
from vibe.api import projects
from vibe.contract import Track
from vibe.modules.vision import save_tracks
from vibe.storage import Storage


def dog_track(track_id: str, times: list[float]) -> Track:
    keyframes = [
        {"t": t, "box": (0.1, 0.1, 0.3, 0.3), "conf": 0.9, "state": "detected"} for t in times
    ]
    return Track.model_validate(
        {"track_id": track_id, "label": "dog", "source": "detector", "keyframes": keyframes}
    )


def raw_ask(client: TestClient, project_id: str, text: str):
    return client.post(f"/api/projects/{project_id}/requests", json={"text": text})


def preview_route(project_id: str, tail: str = "") -> str:
    return f"/api/projects/{project_id}/preview{tail}"


def nothing_waiting(client: TestClient, project_id: str) -> bool:
    """GET /preview says nothing waits: a quiet 200 with null (bug F), not a 404."""
    response = client.get(preview_route(project_id))
    return response.status_code == 200 and response.json() is None


def log_bytes(storage: Storage, project_id: str) -> bytes:
    return storage.open_project(project_id).timeline_path.read_bytes()


@pytest.fixture
def project_id(client: TestClient, long_clip: Path) -> str:
    return upload(client, long_clip)["project_id"]


def test_a_cut_is_previewed_and_writes_nothing(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    before = log_bytes(storage, project_id)

    reply = raw_ask(client, project_id, "cut 0:02 to 0:04")

    assert reply.status_code == 200
    body = reply.json()
    assert body["status"] == "preview"
    assert "Cut 0:02–0:04." in body["reply"]
    assert body["preview"]["duration_before"] == pytest.approx(10)
    assert body["preview"]["duration_after"] == pytest.approx(8)
    assert body["steps"][-1]["ok"] is True
    assert log_bytes(storage, project_id) == before
    assert empty(get(client, project_id, "state"))


def test_the_preview_route_shows_the_state_it_would_make(
    client: TestClient, project_id: str
) -> None:
    ask_body = raw_ask(client, project_id, "cut 0:02 to 0:04").json()

    shown = get(client, project_id, "preview")

    assert shown["request_id"] == ask_body["request_id"]
    assert [(c["start"], c["end"]) for c in shown["state"]["cuts"]] == [(2, 4)]
    assert shown["preview"]["removed"] == [{"start": 2, "end": 4}]
    assert empty(get(client, project_id, "state"))  # the real timeline is untouched


def test_accepting_applies_the_request_with_its_own_id(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    proposed = raw_ask(client, project_id, "keep 0:01 to 0:08").json()

    accepted = client.post(preview_route(project_id, "/accept"))

    assert accepted.status_code == 200
    body = accepted.json()
    assert body["status"] == "applied"
    assert body["request_id"] == proposed["request_id"]
    assert body["reply"] == "Kept only 0:01–0:08; the rest is cut."
    ops = storage.open_project(project_id).log().ops
    assert [(op.kind, op.request_id, op.source) for op in ops] == [
        ("cut", proposed["request_id"], "agent"),
        ("cut", proposed["request_id"], "agent"),
    ]
    assert nothing_waiting(client, project_id)  # nothing is waiting now


def test_rejecting_discards_it_and_writes_nothing(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    raw_ask(client, project_id, "cut 0:02 to 0:04")
    before = log_bytes(storage, project_id)

    rejected = client.post(preview_route(project_id, "/reject"))

    assert rejected.status_code == 200
    assert rejected.json()["status"] == "not_applied"
    assert "Nothing was changed" in rejected.json()["reply"]
    assert log_bytes(storage, project_id) == before
    assert nothing_waiting(client, project_id)


def test_accept_or_reject_with_nothing_waiting_is_404_and_get_says_null(
    client: TestClient, project_id: str
) -> None:
    assert client.post(preview_route(project_id, "/accept")).status_code == 404
    assert client.post(preview_route(project_id, "/reject")).status_code == 404
    assert nothing_waiting(client, project_id)


def test_a_new_request_waits_until_the_preview_is_settled(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    raw_ask(client, project_id, "cut 0:02 to 0:04")

    blocked = raw_ask(client, project_id, "mute 0:05 to 0:06")

    assert blocked.status_code == 409
    assert "preview" in blocked.json()["detail"]
    assert empty(get(client, project_id, "state"))


def test_a_mute_still_applies_at_once(client: TestClient, project_id: str) -> None:
    body = raw_ask(client, project_id, "mute 0:01 to 0:02").json()

    assert body["status"] == "applied"
    assert nothing_waiting(client, project_id)


def test_a_refused_cut_is_not_applied_and_leaves_no_preview(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    before = log_bytes(storage, project_id)

    body = raw_ask(client, project_id, "cut 0:20 to 0:30").json()

    assert body["status"] == "not_applied"
    assert "end of the video" in body["reply"]
    assert log_bytes(storage, project_id) == before
    assert nothing_waiting(client, project_id)


def test_accepting_checks_the_plan_again_and_a_refusal_writes_nothing(
    client: TestClient,
    storage: Storage,
    project_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The timeline can change while a preview waits, so accept runs the plan again and a
    refusal then leaves the log as it was."""
    from vibe.agent import execute_request as real

    raw_ask(client, project_id, "cut 0:02 to 0:04")
    before = log_bytes(storage, project_id)

    def refuse(*args, **kwargs):
        done = real(*args, **kwargs)
        return done.model_copy(
            update={"ok": False, "ops": (), "failed_step": "s1", "error": "cut_range: changed"}
        )

    monkeypatch.setattr(projects, "execute_request", refuse)  # from now on: after the proposal

    accepted = client.post(preview_route(project_id, "/accept"))

    assert accepted.status_code == 200
    assert accepted.json()["status"] == "not_applied"
    assert log_bytes(storage, project_id) == before
    assert nothing_waiting(client, project_id)  # settled, not stuck


def test_a_preview_the_timeline_no_longer_allows_says_why_and_can_still_be_discarded(
    client: TestClient,
    storage: Storage,
    project_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from vibe.agent import execute_request as real

    raw_ask(client, project_id, "cut 0:02 to 0:04")

    def refuse(*args, **kwargs):
        done = real(*args, **kwargs)
        return done.model_copy(
            update={"ok": False, "ops": (), "failed_step": "s1", "error": "cut_range: changed"}
        )

    monkeypatch.setattr(projects, "execute_request", refuse)

    shown = client.get(preview_route(project_id))

    assert shown.status_code == 200
    assert "changed" in shown.json()["problem"]
    assert empty(shown.json()["state"])  # the real timeline: nothing would change
    assert shown.json()["preview"]["removed"] == []
    assert client.post(preview_route(project_id, "/reject")).status_code == 200
    assert nothing_waiting(client, project_id)


def test_a_good_preview_has_no_problem(client: TestClient, project_id: str) -> None:
    raw_ask(client, project_id, "cut 0:02 to 0:04")
    assert get(client, project_id, "preview")["problem"] is None


def test_a_corrupt_pending_file_is_not_applied_and_does_not_crash(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    raw_ask(client, project_id, "cut 0:02 to 0:04")
    project = storage.open_project(project_id)
    project.pending_path.write_text("{not json")
    before = log_bytes(storage, project_id)

    assert nothing_waiting(client, project_id)
    assert client.post(preview_route(project_id, "/accept")).status_code == 404
    assert log_bytes(storage, project_id) == before


def test_a_preview_survives_a_server_restart(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    raw_ask(client, project_id, "cut 0:02 to 0:04")

    reopened = TestClient(client.app)  # a new client: nothing remembered in memory
    assert reopened.get(preview_route(project_id)).status_code == 200
    assert reopened.post(preview_route(project_id, "/accept")).json()["status"] == "applied"


def test_the_chat_shows_one_entry_per_request_with_its_latest_status(
    client: TestClient, project_id: str
) -> None:
    proposed = raw_ask(client, project_id, "cut 0:02 to 0:04").json()
    client.post(preview_route(project_id, "/accept"))

    messages = get(client, project_id, "messages")

    assert [(m["request_id"], m["status"]) for m in messages] == [
        (proposed["request_id"], "applied")
    ]


def test_undo_takes_back_an_accepted_cut(client: TestClient, project_id: str) -> None:
    raw_ask(client, project_id, "cut 0:02 to 0:04")
    client.post(preview_route(project_id, "/accept"))
    assert not empty(get(client, project_id, "state"))

    assert client.post(f"/api/projects/{project_id}/undo").status_code == 200
    assert empty(get(client, project_id, "state"))


# --- Found in review: crash windows, bad stored plans, other writers, no-op cuts --------------


def test_if_clearing_the_pending_file_fails_after_accept_the_edit_is_not_applied_twice(
    client: TestClient,
    storage: Storage,
    project_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from vibe.storage import Project

    proposed = raw_ask(client, project_id, "cut 0:02 to 0:04").json()

    def fail(self: Project) -> None:
        raise OSError("disk gone")

    monkeypatch.setattr(Project, "clear_pending", fail)
    first = client.post(preview_route(project_id, "/accept"))
    monkeypatch.undo()

    assert first.status_code == 200  # the edit is in: not a 500 about a cleanup
    assert first.json()["status"] == "applied"
    ops = storage.open_project(project_id).log().ops
    assert [(op.kind, op.request_id) for op in ops] == [("cut", proposed["request_id"])]
    # The leftover file is not a waiting preview: it was applied already.
    assert nothing_waiting(client, project_id)
    assert client.post(preview_route(project_id, "/accept")).status_code == 404
    assert len(storage.open_project(project_id).log().ops) == 1
    assert raw_ask(client, project_id, "mute 0:05 to 0:06").status_code == 200  # not blocked


def test_a_stored_plan_that_cant_run_is_shown_as_a_problem_and_can_be_discarded(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    import json

    raw_ask(client, project_id, "cut 0:02 to 0:04")
    project = storage.open_project(project_id)
    stored = json.loads(project.pending_path.read_text())
    stored["plan"] = {"calls": [{"step_id": "s1", "tool": "no_such_tool", "args": {}}]}
    project.pending_path.write_text(json.dumps(stored))

    shown = client.get(preview_route(project_id))

    assert shown.status_code == 200  # the project must still open
    assert shown.json()["problem"]
    assert client.post(preview_route(project_id, "/reject")).status_code == 200
    assert nothing_waiting(client, project_id)


def test_a_stored_plan_of_the_wrong_shape_is_a_problem_not_a_crash(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    import json

    raw_ask(client, project_id, "cut 0:02 to 0:04")
    project = storage.open_project(project_id)
    stored = json.loads(project.pending_path.read_text())
    stored["plan"] = {"calls": "nonsense"}
    project.pending_path.write_text(json.dumps(stored))
    before = log_bytes(storage, project_id)

    assert client.get(preview_route(project_id)).json()["problem"]
    accepted = client.post(preview_route(project_id, "/accept"))

    assert accepted.status_code == 200
    assert accepted.json()["status"] == "not_applied"
    assert log_bytes(storage, project_id) == before
    assert nothing_waiting(client, project_id)  # settled, not stuck


@pytest.mark.parametrize("tail", ["/undo", "/redo"])
def test_undo_and_redo_wait_while_a_preview_waits(
    client: TestClient, storage: Storage, project_id: str, tail: str
) -> None:
    raw_ask(client, project_id, "mute 0:01 to 0:02")  # something to undo
    raw_ask(client, project_id, "cut 0:02 to 0:04")
    before = log_bytes(storage, project_id)

    blocked = client.post(f"/api/projects/{project_id}{tail}")

    assert blocked.status_code == 409
    assert "preview" in blocked.json()["detail"]
    assert log_bytes(storage, project_id) == before


def test_a_review_action_waits_while_a_preview_waits(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    raw_ask(client, project_id, "cut 0:02 to 0:04")
    before = log_bytes(storage, project_id)

    blocked = client.post(f"/api/projects/{project_id}/review/rv_any", json={"action": "cut"})

    assert blocked.status_code == 409
    assert log_bytes(storage, project_id) == before


def test_a_cut_that_is_already_in_place_is_not_proposed(
    client: TestClient, storage: Storage, project_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Chat times are on-screen times, so from the chat a second "cut 0:02 to 0:04" cuts the
    # next stretch. A plan in source time is the way to ask for footage already cut.
    raw_ask(client, project_id, "cut 0:02 to 0:04")
    client.post(preview_route(project_id, "/accept"))
    before = log_bytes(storage, project_id)
    from vibe.agent import execute

    real = execute.execute_plan
    monkeypatch.setattr(
        execute, "execute_plan", lambda *a, **kw: real(*a, **{**kw, "screen_time": False})
    )

    body = raw_ask(client, project_id, "cut 0:02 to 0:04").json()

    assert body["status"] == "not_applied"
    assert "already" in body["reply"]
    assert nothing_waiting(client, project_id)
    assert log_bytes(storage, project_id) == before


def test_a_cut_next_to_an_existing_one_reports_only_the_new_footage_as_removed(
    client: TestClient, project_id: str
) -> None:
    raw_ask(client, project_id, "cut 0:02 to 0:04")
    client.post(preview_route(project_id, "/accept"))

    # On screen 0:02 is where the cut ends (source 0:04): 0:02 to 0:04 on screen is source
    # 0:04 to 0:06, which merges with the cut before it.
    body = raw_ask(client, project_id, "cut 0:02 to 0:04").json()

    assert body["status"] == "preview"
    assert body["preview"]["removed"] == [{"start": 4, "end": 6}]
    assert body["preview"]["duration_before"] == pytest.approx(8)
    assert body["preview"]["duration_after"] == pytest.approx(6)


def test_a_proposal_that_cant_be_saved_is_an_error_with_nothing_pending_or_written(
    client: TestClient,
    storage: Storage,
    project_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from vibe.storage import Project

    def fail(self: Project, pending: object) -> None:
        raise OSError("read-only")

    monkeypatch.setattr(Project, "set_pending", fail)
    before = log_bytes(storage, project_id)

    response = raw_ask(client, project_id, "cut 0:02 to 0:04")

    assert response.status_code == 500
    assert "Nothing was changed" in response.json()["detail"]
    assert log_bytes(storage, project_id) == before
    monkeypatch.undo()
    assert nothing_waiting(client, project_id)


# --- Review fixes (PR #43) --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("route", "body"),
    [
        ("/exports", None),
        ("/trim", {"start": 1, "end": 6}),
        ("/masks/remove", {"targets": ["t_any"]}),
        ("/analysis", None),
        ("/transcript", None),
    ],
)
def test_every_other_action_waits_while_a_preview_waits(
    client: TestClient, storage: Storage, project_id: str, route: str, body: dict | None
) -> None:
    """Export would render without the cut the player shows; the others change what the
    preview was made on (the timeline, the tracks, the transcript)."""
    raw_ask(client, project_id, "cut 0:02 to 0:04")
    before = log_bytes(storage, project_id)

    blocked = client.post(f"/api/projects/{project_id}{route}", json=body)

    assert blocked.status_code == 409
    assert "preview" in blocked.json()["detail"]
    assert log_bytes(storage, project_id) == before
    assert not list(storage.open_project(project_id).exports_dir.glob("*.mp4"))


def _edit_saved_ops(storage: Storage, project_id: str, start: float) -> None:
    """Make the saved preview disagree with what the plan does now, as if the tracks or the
    transcript it was planned on had changed since."""
    import json

    project = storage.open_project(project_id)
    stored = json.loads(project.pending_path.read_text())
    stored["ops"][0]["time_range"]["start"] = start
    project.pending_path.write_text(json.dumps(stored))


def test_the_proposal_keeps_the_ops_it_showed(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    raw_ask(client, project_id, "cut 0:02 to 0:04")

    saved = storage.open_project(project_id).pending()

    assert saved is not None and saved.ops is not None
    assert [(op["kind"], op["time_range"]) for op in saved.ops] == [
        ("cut", {"start": 2.0, "end": 4.0})
    ]


def test_accept_refuses_when_the_plan_would_now_write_something_else(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    raw_ask(client, project_id, "cut 0:02 to 0:04")
    _edit_saved_ops(storage, project_id, start=1)
    before = log_bytes(storage, project_id)

    shown = client.get(preview_route(project_id)).json()
    accepted = client.post(preview_route(project_id, "/accept"))

    assert "changed since" in shown["problem"]
    assert empty(shown["state"])
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "not_applied"
    assert "changed since" in accepted.json()["reply"]
    assert log_bytes(storage, project_id) == before
    assert nothing_waiting(client, project_id)  # settled, not stuck


def test_accept_writes_the_previewed_ops(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    proposed = raw_ask(client, project_id, "cut 0:02 to 0:04").json()
    shown = get(client, project_id, "preview")

    client.post(preview_route(project_id, "/accept"))

    assert get(client, project_id, "state")["cuts"] == shown["state"]["cuts"]
    ops = storage.open_project(project_id).log().ops
    assert [(op.kind, op.request_id) for op in ops] == [("cut", proposed["request_id"])]


def test_a_saved_preview_without_its_ops_can_only_be_discarded(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    import json

    raw_ask(client, project_id, "cut 0:02 to 0:04")
    project = storage.open_project(project_id)
    stored = json.loads(project.pending_path.read_text())
    del stored["ops"]
    project.pending_path.write_text(json.dumps(stored))
    before = log_bytes(storage, project_id)

    assert client.get(preview_route(project_id)).json()["problem"]
    assert client.post(preview_route(project_id, "/accept")).json()["status"] == "not_applied"
    assert log_bytes(storage, project_id) == before


def test_a_summary_that_fails_leaves_nothing_waiting(
    client: TestClient, storage: Storage, project_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vibe.video import VideoError

    def fail(*args: object, **kwargs: object) -> None:
        raise VideoError("unreadable")

    monkeypatch.setattr(projects, "probe", fail)

    response = raw_ask(client, project_id, "cut 0:02 to 0:04")

    assert response.status_code == 500
    monkeypatch.undo()
    assert nothing_waiting(client, project_id)
    assert raw_ask(client, project_id, "mute 0:05 to 0:06").status_code == 200  # not blocked


def test_a_settled_preview_whose_file_could_not_be_cleared_is_not_waiting(
    client: TestClient, storage: Storage, project_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reject writes no ops, so only the chat says it was settled."""
    from vibe.storage import Project

    raw_ask(client, project_id, "cut 0:02 to 0:04")

    def fail(self: Project) -> None:
        raise OSError("disk gone")

    monkeypatch.setattr(Project, "clear_pending", fail)
    rejected = client.post(preview_route(project_id, "/reject"))
    monkeypatch.undo()

    assert rejected.json()["status"] == "not_applied"
    assert nothing_waiting(client, project_id)
    assert raw_ask(client, project_id, "mute 0:05 to 0:06").status_code == 200  # not blocked


def test_a_preview_whose_file_is_lost_shows_as_not_applied_in_the_chat(
    client: TestClient, storage: Storage, project_id: str
) -> None:
    proposed = raw_ask(client, project_id, "cut 0:02 to 0:04").json()
    storage.open_project(project_id).pending_path.write_text("{not json")

    messages = client.get(f"/api/projects/{project_id}/messages").json()

    entry = next(m for m in messages if m["request_id"] == proposed["request_id"])
    assert entry["status"] == "not_applied"
    assert "Nothing was changed" in entry["reply"]


def test_reading_the_preview_never_changes_files(
    client: TestClient, storage: Storage, project_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A preview applied but not cleared is cleaned up by the write routes, not by a GET."""
    from vibe.storage import Project

    raw_ask(client, project_id, "cut 0:02 to 0:04")
    monkeypatch.setattr(Project, "clear_pending", lambda self: None)
    client.post(preview_route(project_id, "/accept"))
    monkeypatch.undo()
    pending_path = storage.open_project(project_id).pending_path

    assert nothing_waiting(client, project_id)
    assert pending_path.exists()
    assert raw_ask(client, project_id, "mute 0:05 to 0:06").status_code == 200
    assert not pending_path.exists()


def test_preview_of_an_unknown_project_is_still_404(client: TestClient) -> None:
    assert client.get(preview_route("prj_nope")).status_code == 404


def test_cuts_where_a_label_is_on_screen_are_previewed_and_applied_on_accept(
    client: TestClient, storage: Storage, project_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The planner's wording for this is another change; here the plan is handed over directly,
    # the way the planner would hand it, to test the path from request to preview to accept.
    sha = storage.open_project(project_id).info.video.sha256
    times = [1.25, 1.75, 2.25, 2.75]
    later = [6.25, 6.75, 7.25, 7.75]
    dogs = [dog_track("trk_1", times), dog_track("trk_2", later)]
    save_tracks(storage, sha, "k-aaaa1111", dogs)
    plan = Plan(
        calls=(
            ToolCall(step_id="s1", tool="find_on_screen", args={"label": "dog"}),
            ToolCall(step_id="s2", tool="cut_ranges", args={"time_ranges": {"$ref": "s1"}}),
        )
    )
    monkeypatch.setattr(projects, "plan_request", lambda text, *args, **kwargs: plan)
    before = log_bytes(storage, project_id)

    proposed = raw_ask(client, project_id, "cut every part where a dog is on screen").json()

    assert proposed["status"] == "preview"
    assert proposed["reply"].startswith(
        "Cut 2 parts where a dog is on screen (0:01–0:03, 0:06–0:08)."
    )
    assert proposed["preview"]["duration_before"] == pytest.approx(10)
    assert proposed["preview"]["duration_after"] == pytest.approx(6)
    assert proposed["steps"][-1]["ok"] is True
    assert log_bytes(storage, project_id) == before  # nothing applied yet
    assert empty(get(client, project_id, "state"))

    accepted = client.post(preview_route(project_id, "/accept")).json()

    assert accepted["status"] == "applied"
    assert accepted["request_id"] == proposed["request_id"]
    assert [(c["start"], c["end"]) for c in get(client, project_id, "state")["cuts"]] == [
        (1, 3),
        (6, 8),
    ]
