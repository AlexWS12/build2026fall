"""F-42 hand fixes: ``POST .../masks/effect`` and ``POST .../masks/correct``, in stub mode."""

# ruff: noqa: F811  (the fixtures come from test_api_projects and are used by name)

from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from test_api_projects import (  # noqa: F401
    analysed,
    ask,
    client,
    get,
    log_bytes,
    long_clip,
    storage,
    upload,
)

from vibe.api import projects, targets
from vibe.storage import Storage

FIXED = [0.05, 0.1, 0.45, 0.6]


@pytest.fixture(autouse=True)
def fresh_frame_index_cache() -> None:
    projects._cached_frame_index.cache_clear()


def blurred(client: TestClient, storage: Storage, clip: Path) -> tuple[str, str]:
    """A project whose one detected face is blurred while tracked. ``(project_id, track_id)``."""
    project_id = upload(client, clip)["project_id"]
    track_id = analysed(storage, project_id)  # one face at 0.25..0.75, seen at 0 s
    assert ask(client, project_id, "blur faces")["status"] == "applied"
    return project_id, track_id


def effect(client: TestClient, project_id: str, targets: list[str], kind: str = "pixelate"):
    return client.post(
        f"/api/projects/{project_id}/masks/effect", json={"targets": targets, "effect": kind}
    )


def correct(client: TestClient, project_id: str, track_id: str, t: float = 0.2, box=FIXED):
    return client.post(
        f"/api/projects/{project_id}/masks/correct",
        json={"track_id": track_id, "t": t, "box": box},
    )


def preview_waiting(client: TestClient, project_id: str) -> None:
    asked = client.post(f"/api/projects/{project_id}/requests", json={"text": "cut 0:01 to 0:02"})
    assert asked.json()["status"] == "preview"


# --- POST .../masks/effect -------------------------------------------------------------------


def test_changing_the_effect_is_one_hand_edit_that_undo_takes_back(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id, track_id = blurred(client, storage, long_clip)
    base = f"/api/projects/{project_id}"
    before = get(client, project_id, "state")["masks"][track_id]

    response = effect(client, project_id, [track_id], "box")

    assert response.status_code == 200, response.text
    last = response.json()["requests"][-1]
    assert (last["source"], last["kinds"], last["status"]) == ("user", ["set_effect"], "applied")
    after = get(client, project_id, "state")["masks"][track_id]
    assert [s["effect"]["type"] for s in after] == ["box"]
    assert [(s["start"], s["end"]) for s in after] == [(s["start"], s["end"]) for s in before]
    assert client.post(f"{base}/undo").status_code == 200
    assert get(client, project_id, "state")["masks"][track_id][0]["effect"]["type"] == "blur"
    assert projects._busy == set()


def test_an_unmasked_target_or_the_same_effect_is_400_and_writes_nothing(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id, track_id = blurred(client, storage, long_clip)
    before = log_bytes(storage, project_id)

    unmasked = effect(client, project_id, ["trk_9"])
    same = effect(client, project_id, [track_id], "blur")

    assert unmasked.status_code == 400 and "isn't masked" in unmasked.json()["detail"]
    assert same.status_code == 400 and "already blur" in same.json()["detail"]
    assert log_bytes(storage, project_id) == before


@pytest.mark.parametrize(
    "body", [{"targets": [], "effect": "blur"}, {"targets": ["t"], "effect": "sepia"}]
)
def test_bad_effect_bodies_are_422(
    client: TestClient, storage: Storage, long_clip: Path, body: dict
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    response = client.post(f"/api/projects/{project_id}/masks/effect", json=body)
    assert response.status_code == 422


def test_changing_the_effect_waits_while_a_preview_waits(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id, track_id = blurred(client, storage, long_clip)
    preview_waiting(client, project_id)
    before = log_bytes(storage, project_id)

    blocked = effect(client, project_id, [track_id])

    assert blocked.status_code == 409 and "preview" in blocked.json()["detail"]
    assert log_bytes(storage, project_id) == before


def test_changing_the_effect_on_a_busy_project_is_409(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id, track_id = blurred(client, storage, long_clip)
    with projects._one_request_at_a_time(project_id):
        assert effect(client, project_id, [track_id]).status_code == 409


# --- POST .../masks/correct ------------------------------------------------------------------


def test_a_corrected_box_is_saved_and_the_masks_move_onto_it(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id, track_id = blurred(client, storage, long_clip)
    before = get(client, project_id, "state")["masks"][track_id]

    response = correct(client, project_id, track_id, t=0.2)

    assert response.status_code == 200, response.text
    reply = response.json()
    new_id = reply["track_id"]
    assert new_id.startswith(f"{track_id}{targets.CORRECTED}") and reply["replaces"] == track_id
    assert reply["t"] == pytest.approx(0.2)
    assert "Undo puts it back" in reply["reply"]
    [saved] = storage.open_project(project_id).user_tracks()
    assert (saved.track_id, saved.source, saved.label) == (new_id, "user", "face")
    assert [(k.t, k.state) for k in saved.keyframes] == [
        (0, "detected"),
        (pytest.approx(0.2), "user"),
    ]
    assert list(saved.keyframes[1].box) == pytest.approx(FIXED)
    # The copy is masked exactly where the track was, and the track isn't any more.
    masks = get(client, project_id, "state")["masks"]
    assert masks.get(track_id, []) == []
    assert [(s["start"], s["end"], s["effect"]) for s in masks[new_id]] == [
        (s["start"], s["end"], s["effect"]) for s in before
    ]
    last = get(client, project_id, "history")["requests"][-1]
    assert (last["source"], last["kinds"]) == ("user", ["add_mask", "remove_mask"])
    assert last["request_id"] == reply["request_id"]
    # The preview and the renderer get it from GET .../tracks.
    assert new_id in {t["track_id"] for t in get(client, project_id, "tracks")["tracks"]}


def test_undo_puts_the_mask_back_on_the_track_and_redo_moves_it_again(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id, track_id = blurred(client, storage, long_clip)
    base = f"/api/projects/{project_id}"
    before = get(client, project_id, "state")["masks"]
    new_id = correct(client, project_id, track_id).json()["track_id"]

    assert client.post(f"{base}/undo").status_code == 200
    assert get(client, project_id, "state")["masks"] == before

    assert client.post(f"{base}/redo").status_code == 200
    masks = get(client, project_id, "state")["masks"]
    assert masks.get(track_id, []) == [] and masks[new_id]


def test_correcting_a_correction_keeps_the_original_name_and_replaces_its_frame(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id, track_id = blurred(client, storage, long_clip)
    first = correct(client, project_id, track_id, t=0.2).json()["track_id"]

    second = correct(client, project_id, first, t=0.2, box=[0.5, 0.5, 0.9, 0.9])

    assert second.status_code == 200, second.text
    new_id = second.json()["track_id"]
    assert new_id.startswith(f"{track_id}{targets.CORRECTED}") and new_id.count(".fix_") == 1
    saved = {t.track_id: t for t in storage.open_project(project_id).user_tracks()}
    assert [k.t for k in saved[new_id].keyframes] == [0, pytest.approx(0.2)]  # replaced, not added
    assert list(saved[new_id].keyframes[1].box) == pytest.approx([0.5, 0.5, 0.9, 0.9])
    assert set(get(client, project_id, "state")["masks"]) >= {new_id}


def test_a_failed_move_takes_the_saved_box_back(
    client: TestClient, storage: Storage, long_clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id, track_id = blurred(client, storage, long_clip)
    before = log_bytes(storage, project_id)

    def refuse(*args: object, **kwargs: object) -> str:
        raise HTTPException(status_code=400, detail="refused")

    monkeypatch.setattr(targets, "_move_masks", refuse)

    assert correct(client, project_id, track_id).status_code == 400
    assert storage.open_project(project_id).user_tracks() == []
    assert log_bytes(storage, project_id) == before


@pytest.mark.parametrize(
    ("track", "t", "detail"),
    [
        ("trk_9", 0.2, "isn't followed"),
        (None, 9.5, "isn't masked at"),  # the face's mask stops long before
        (None, 60, "past the end"),
    ],
)
def test_corrections_that_cant_apply_are_400_and_write_nothing(
    client: TestClient,
    storage: Storage,
    long_clip: Path,
    track: str | None,
    t: float,
    detail: str,
) -> None:
    project_id, track_id = blurred(client, storage, long_clip)
    before = log_bytes(storage, project_id)

    response = correct(client, project_id, track or track_id, t=t)

    assert response.status_code == 400, response.text
    assert detail in response.json()["detail"]
    assert log_bytes(storage, project_id) == before
    assert storage.open_project(project_id).user_tracks() == []


@pytest.mark.parametrize("box", [[0.5, 0.5, 0.4, 0.9], [0, 0, 1.2, 1], [0.1, 0.1, 0.102, 0.5]])
def test_bad_boxes_are_422(client: TestClient, storage: Storage, long_clip: Path, box) -> None:
    project_id, track_id = blurred(client, storage, long_clip)
    assert correct(client, project_id, track_id, box=box).status_code == 422


def test_correcting_a_box_waits_while_a_preview_waits(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id, track_id = blurred(client, storage, long_clip)
    preview_waiting(client, project_id)
    before = log_bytes(storage, project_id)

    blocked = correct(client, project_id, track_id)

    assert blocked.status_code == 409 and "preview" in blocked.json()["detail"]
    assert log_bytes(storage, project_id) == before
    assert storage.open_project(project_id).user_tracks() == []


def test_correcting_a_box_on_a_busy_project_is_409(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id, track_id = blurred(client, storage, long_clip)
    with projects._one_request_at_a_time(project_id):
        assert correct(client, project_id, track_id).status_code == 409


def test_an_unknown_project_is_404(client: TestClient) -> None:
    assert effect(client, "nope", ["t"]).status_code == 404
    assert correct(client, "nope", "t").status_code == 404


# --- #109 review: no correction inside a long detector gap ------------------------------------


def _track_with_keyframes_at(*times: float):
    from vibe.contract import Keyframe, Track

    keys = [Keyframe(t=t, box=(0.1, 0.1, 0.2, 0.2), conf=0.9, state="detected") for t in times]
    return Track(track_id="trk_gap", label="face", source="detector", keyframes=keys)


def test_a_correction_inside_a_long_gap_is_found_and_refused() -> None:
    from vibe.api.targets import lost_gap_around

    # Keyframes at 0 s and 2 s: the renderer masks the whole area between them across the gap.
    # Correcting at 1 s would split it into two straight 1 s lines and unmask that area.
    assert lost_gap_around(_track_with_keyframes_at(0.0, 2.0), 1.0) == (0.0, 2.0)


def test_a_correction_between_close_keyframes_or_at_the_ends_is_allowed() -> None:
    from vibe.api.targets import lost_gap_around

    assert lost_gap_around(_track_with_keyframes_at(0.0, 0.5, 1.0), 0.7) is None
    assert lost_gap_around(_track_with_keyframes_at(0.0, 2.0), 3.0) is None  # after the last
    assert lost_gap_around(_track_with_keyframes_at(0.0, 2.0), 2.0, tolerance=0.02) is None


# --- Dry run 4: Move box replies read on-screen time -----------------------------------------


def test_after_a_cut_move_box_replies_read_on_screen_time(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    from vibe.contract import Keyframe, Track
    from vibe.modules.vision import save_tracks

    project_id = upload(client, long_clip)["project_id"]
    # Seen every half second over 0-2 s and 4-5 s: lost from 2 to 4 s.
    times = (0.0, 0.5, 1.0, 1.5, 2.0, 4.0, 4.5, 5.0)
    keys = [Keyframe(t=t, box=(0.25, 0.25, 0.75, 0.75), conf=0.9, state="detected") for t in times]
    face = Track(track_id="trk_1", label="face", source="detector", keyframes=keys)
    sha = storage.open_project(project_id).info.video.sha256
    [saved] = save_tracks(storage, sha, "k-aaaa1111", [face])
    assert ask(client, project_id, "blur faces")["status"] == "applied"
    trimmed = client.post(f"/api/projects/{project_id}/trim", json={"start": 1.0, "end": 10.0})
    assert trimmed.status_code == 200, trimmed.text  # the first second is cut

    moved = correct(client, project_id, saved.track_id, t=1.5)
    assert moved.status_code == 200, moved.text
    assert moved.json()["reply"] == "Moved the box on the face at 0:00.5. Undo puts it back."

    refused = correct(client, project_id, moved.json()["track_id"], t=3.0)
    assert refused.status_code == 400
    assert "lost from 0:01 to 0:03" in refused.json()["detail"]
