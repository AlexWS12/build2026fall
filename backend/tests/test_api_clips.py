"""Multi-clip projects through the API (F-62): upload several clips, reorder them."""

import io
from collections.abc import Iterator
from pathlib import Path

import av
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from vibe.api import projects
from vibe.api.app import app
from vibe.contract import AddMask, Effect, Track
from vibe.modules.cache import write_json
from vibe.modules.vision import clip_track_id, detector_tracks
from vibe.storage import Storage
from vibe.video import VideoReader
from vibe.video.clips import project_video, segment
from vibe.video.join import MAX_CLIPS, PHOTO_SECONDS, JoinError


@pytest.fixture
def storage(tmp_path: Path) -> Iterator[Storage]:
    store = Storage(tmp_path / "data")
    app.dependency_overrides[projects.get_storage] = lambda: store
    yield store
    app.dependency_overrides.clear()


@pytest.fixture
def client(storage: Storage) -> TestClient:
    return TestClient(app)


def make_clip(path: Path, level: int, frames: int = 10) -> Path:
    """32×32 at 10 fps, flat grey at ``level``, no sound."""
    with av.open(str(path), "w") as out:
        stream = out.add_stream("mpeg4", rate=10)
        stream.width, stream.height, stream.pix_fmt = 32, 32, "yuv420p"
        for _ in range(frames):
            image = np.full((32, 32, 3), level, dtype=np.uint8)
            out.mux(stream.encode(av.VideoFrame.from_ndarray(image, format="rgb24")))
        out.mux(stream.encode())
    return path


@pytest.fixture
def dark(tmp_path: Path) -> Path:
    return make_clip(tmp_path / "dark.mp4", 40)


@pytest.fixture
def bright(tmp_path: Path) -> Path:
    return make_clip(tmp_path / "bright.mp4", 210, frames=20)


def upload(client: TestClient, *paths: Path, expect: int = 201) -> dict:
    files = [("file", (p.name, p.read_bytes(), "video/mp4")) for p in paths]
    response = client.post("/api/projects", files=files)
    assert response.status_code == expect, response.text
    return response.json()


def brightness_at(storage: Storage, project_id: str, time: float) -> float:
    info = storage.open_project(project_id).info
    with VideoReader(storage.video_path(info.video)) as reader:
        return float(reader.read_at(time).image.mean())


def test_one_file_makes_a_single_clip_project_as_before(client: TestClient, dark: Path) -> None:
    info = upload(client, dark)
    assert info["clips"] == []
    assert info["storage_version"] == 1
    assert info["name"] == "dark"


def test_several_files_are_joined_in_order(
    client: TestClient, storage: Storage, dark: Path, bright: Path
) -> None:
    info = upload(client, dark, bright)

    assert info["name"] == "dark + 1 more"
    assert info["storage_version"] == 2
    clips = info["clips"]
    assert [c["video"]["original_name"] for c in clips] == ["dark.mp4", "bright.mp4"]
    assert [(c["start"], c["duration"]) for c in clips] == [(0, 1), (1, 2)]
    detail = client.get(f"/api/projects/{info['project_id']}").json()
    assert detail["video"]["duration"] == pytest.approx(3, abs=0.05)
    assert detail["info"]["clips"] == clips
    assert brightness_at(storage, info["project_id"], 0.5) == pytest.approx(40, abs=6)
    assert brightness_at(storage, info["project_id"], 2.0) == pytest.approx(210, abs=6)


def test_a_photo_can_be_one_of_the_clips(client: TestClient, tmp_path: Path, dark: Path) -> None:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 32), (200, 30, 30)).save(buffer, format="PNG")
    photo = tmp_path / "beach.png"
    photo.write_bytes(buffer.getvalue())

    clips = upload(client, dark, photo)["clips"]

    assert clips[1]["photo"] is True
    assert clips[1]["duration"] == pytest.approx(PHOTO_SECONDS)
    assert clips[1]["video"]["original_name"] == "beach.png"


def test_one_bad_file_refuses_them_all(
    client: TestClient, storage: Storage, tmp_path: Path, dark: Path
) -> None:
    junk = tmp_path / "notes.mp4"
    junk.write_bytes(b"not a video")

    body = upload(client, dark, junk, expect=400)

    assert body["detail"] == "not a readable video"
    assert storage.list_projects() == []


def test_too_many_clips_is_400(client: TestClient, dark: Path) -> None:
    body = upload(client, *[dark] * (MAX_CLIPS + 1), expect=400)
    assert str(MAX_CLIPS) in body["detail"]


# --- Clips in another order, added or removed, before or after edits (phase 2, D-032) ------


def ids(info: dict) -> list[str]:
    return [c["clip_id"] for c in info["clips"]]


def order(client: TestClient, project_id: str) -> list[str]:
    return [c["clip_id"] for c in state(client, project_id)["clips"]]


def brightness_now(client: TestClient, project_id: str, time: float, tmp_path: Path) -> float:
    """Brightness of the video the player gets now, at ``time``."""
    response = client.get(f"/api/projects/{project_id}/video")
    assert response.status_code == 200
    path = tmp_path / f"now-{project_id}-{time}.mp4"
    path.write_bytes(response.content)
    with VideoReader(path) as reader:
        return float(reader.read_at(time).image.mean())


def test_reorder_plays_the_clips_in_the_new_order(
    client: TestClient, dark: Path, bright: Path, tmp_path: Path
) -> None:
    info = upload(client, dark, bright)  # dark 0-1, bright 1-3
    pid = info["project_id"]

    response = client.put(f"/api/projects/{pid}/clips", json={"order": ids(info)[::-1]})

    assert response.status_code == 200, response.text
    made = response.json()["info"]["clips"]
    assert ids({"clips": made}) == ids(info)  # as it was made: unchanged
    assert all(c["segment"] is not None for c in made)  # each clip fitted alone, to join
    assert response.json()["video"]["duration"] == pytest.approx(3, abs=0.05)
    assert order(client, pid) == ids(info)[::-1]
    assert [(c["start"], c["end"]) for c in state(client, pid)["clips"]] == [(0, 2), (2, 3)]
    assert brightness_now(client, pid, 0.5, tmp_path) == pytest.approx(210, abs=6)
    assert brightness_now(client, pid, 2.5, tmp_path) == pytest.approx(40, abs=6)


def test_edits_move_with_their_clip_and_undo_puts_everything_back(
    client: TestClient, dark: Path, bright: Path, tmp_path: Path
) -> None:
    info = upload(client, dark, bright)
    pid = info["project_id"]
    assert ask(client, pid, "mute the first clip")["status"] == "applied"  # dark, 0-1

    client.put(f"/api/projects/{pid}/clips", json={"order": ids(info)[::-1]})

    [mute] = state(client, pid)["mutes"]
    assert (mute["start"], mute["end"]) == (pytest.approx(2), pytest.approx(3))  # dark's place
    assert client.post(f"/api/projects/{pid}/undo").status_code == 200
    [mute] = state(client, pid)["mutes"]
    assert (mute["start"], mute["end"]) == (0, pytest.approx(1))
    assert order(client, pid) == ids(info)
    assert brightness_now(client, pid, 0.5, tmp_path) == pytest.approx(40, abs=6)
    detail = client.get(f"/api/projects/{pid}").json()
    assert detail["info"]["video"] == info["video"]  # the order it was made in plays as before


def test_reorder_to_the_same_order_writes_nothing(
    client: TestClient, storage: Storage, dark: Path, bright: Path
) -> None:
    info = upload(client, dark, bright)
    response = client.put(f"/api/projects/{info['project_id']}/clips", json={"order": ids(info)})
    assert response.status_code == 200
    assert len(storage.open_project(info["project_id"]).log()) == 0


@pytest.mark.parametrize("bad", [[], ["clip_nope"], "dup"])
def test_reorder_needs_every_clip_once(
    client: TestClient, dark: Path, bright: Path, bad: list[str] | str
) -> None:
    info = upload(client, dark, bright)
    if bad == "dup":
        bad = [ids(info)[0], ids(info)[0]]
    response = client.put(f"/api/projects/{info['project_id']}/clips", json={"order": bad})
    assert response.status_code == 400
    assert response.json()["detail"] == "the order must list every clip once"


def test_a_single_video_project_has_no_clips_to_change(client: TestClient, dark: Path) -> None:
    pid = upload(client, dark)["project_id"]
    response = client.put(f"/api/projects/{pid}/clips", json={"order": []})
    assert response.status_code == 400
    assert response.json()["detail"] == "this project is one video, not clips"
    files = {"file": (dark.name, dark.read_bytes(), "video/mp4")}
    assert client.post(f"/api/projects/{pid}/clips", files=files).status_code == 400


def test_reorder_an_unknown_project_is_404(client: TestClient) -> None:
    response = client.put("/api/projects/prj_nope/clips", json={"order": []})
    assert response.status_code == 404


def test_remove_a_clip_and_undo_it(
    client: TestClient, dark: Path, bright: Path, tmp_path: Path
) -> None:
    info = upload(client, dark, bright, dark)  # 0-1, 1-3, 3-4
    pid = info["project_id"]
    assert ask(client, pid, "mute the second clip")["status"] == "applied"

    response = client.delete(f"/api/projects/{pid}/clips/{ids(info)[1]}")

    assert response.status_code == 200, response.text
    assert response.json()["video"]["duration"] == pytest.approx(2, abs=0.05)
    assert state(client, pid)["mutes"] == []  # the mute went with its clip
    assert order(client, pid) == [ids(info)[0], ids(info)[2]]
    assert brightness_now(client, pid, 1.5, tmp_path) == pytest.approx(40, abs=6)
    client.post(f"/api/projects/{pid}/undo")
    assert order(client, pid) == ids(info)
    [mute] = state(client, pid)["mutes"]
    assert (mute["start"], mute["end"]) == (pytest.approx(1), pytest.approx(3))


def test_the_last_clip_stays(client: TestClient, dark: Path, bright: Path) -> None:
    info = upload(client, dark, bright)
    pid = info["project_id"]
    assert client.delete(f"/api/projects/{pid}/clips/{ids(info)[0]}").status_code == 200
    response = client.delete(f"/api/projects/{pid}/clips/{ids(info)[1]}")
    assert response.status_code == 400
    assert "one clip at least" in response.json()["detail"]
    assert client.delete(f"/api/projects/{pid}/clips/clip_nope").status_code == 404


def test_add_a_clip_in_the_middle(
    client: TestClient, storage: Storage, dark: Path, bright: Path, tmp_path: Path
) -> None:
    info = upload(client, dark, dark)  # 0-1, 1-2
    pid = info["project_id"]
    assert ask(client, pid, "mute the second clip")["status"] == "applied"

    files = {"file": (bright.name, bright.read_bytes(), "video/mp4")}
    response = client.post(f"/api/projects/{pid}/clips", files=files, data={"index": "1"})

    assert response.status_code == 201, response.text
    [added] = response.json()["info"]["added_clips"]
    assert added["video"]["original_name"] == "bright.mp4"
    assert added["duration"] == pytest.approx(2)
    assert added["segment"] is not None
    assert response.json()["info"]["storage_version"] == 3
    assert order(client, pid) == [ids(info)[0], added["clip_id"], ids(info)[1]]
    [mute] = state(client, pid)["mutes"]  # the second clip moved later to make room
    assert (mute["start"], mute["end"]) == (pytest.approx(3), pytest.approx(4))
    assert brightness_now(client, pid, 2.0, tmp_path) == pytest.approx(210, abs=6)
    client.post(f"/api/projects/{pid}/undo")
    assert order(client, pid) == ids(info)


def test_clips_dont_move_while_boxes_drawn_by_hand_exist(
    client: TestClient, storage: Storage, dark: Path, bright: Path
) -> None:
    info = upload(client, dark, bright)
    project = storage.open_project(info["project_id"])
    drawn = Track(
        track_id="usr_1",
        label="person",
        source="user",
        keyframes=[{"t": 0, "box": (0.1, 0.1, 0.5, 0.5), "conf": 1, "state": "user"}],
    )
    project.save_user_tracks([drawn])

    response = client.put(
        f"/api/projects/{info['project_id']}/clips", json={"order": ids(info)[::-1]}
    )

    assert response.status_code == 400
    assert "drawn by hand" in response.json()["detail"]
    assert len(project.log()) == 0


# --- Analysis per clip: tracks and transcripts keep their clip in any order -----------------


def cached_tracks(storage: Storage, sha256: str, t: float) -> None:
    track = {
        "track_id": "trk_k_1",
        "label": "face",
        "source": "detector",
        "keyframes": [{"t": t, "box": [0.2, 0.2, 0.4, 0.4], "conf": 0.9, "state": "detected"}],
    }
    write_json(storage, sha256, "tracks", "test-key", [track])


def test_tracks_come_from_each_clip_and_move_with_it(
    client: TestClient, storage: Storage, dark: Path, bright: Path
) -> None:
    info = upload(client, dark, bright)  # dark 0-1, bright 1-3
    pid = info["project_id"]
    project = storage.open_project(pid)
    assert detector_tracks(storage, project) is None  # nothing analysed yet
    for clip_id in ids(info):
        project, seg = segment(storage, project, clip_id)
        cached_tracks(storage, seg.sha256, t=0.5)

    before = {t.track_id: t.keyframes[0].t for t in detector_tracks(storage, project)}
    client.put(f"/api/projects/{pid}/clips", json={"order": ids(info)[::-1]})
    after = {
        t.track_id: t.keyframes[0].t for t in detector_tracks(storage, storage.open_project(pid))
    }

    dark_id, bright_id = (clip_track_id(c, "trk_k_1") for c in ids(info))
    assert before == {dark_id: 0.5, bright_id: 1.5}
    assert after == {bright_id: 0.5, dark_id: 2.5}  # same ids, at the clips' new places
    assert client.get(f"/api/projects/{pid}").json()["analysed"] is True


def test_a_clip_without_analysis_means_no_analysis(
    client: TestClient, storage: Storage, dark: Path, bright: Path
) -> None:
    info = upload(client, dark, bright)
    project = storage.open_project(info["project_id"])
    project, seg = segment(storage, project, ids(info)[0])
    cached_tracks(storage, seg.sha256, t=0.5)
    assert detector_tracks(storage, project) is None  # the second clip isn't analysed


def test_the_transcript_is_put_together_from_the_clips(
    client: TestClient, storage: Storage, dark: Path, bright: Path, monkeypatch
) -> None:
    info = upload(client, dark, bright)
    pid = info["project_id"]
    project = storage.open_project(pid)
    words = {}
    for clip_id, text in zip(ids(info), ["hello", "world"], strict=True):
        project, seg = segment(storage, project, clip_id)
        words[seg.sha256] = text
    # The test clips have no sound; pretend they do, with one word each at 0.2 s.
    import vibe.modules.transcribe as transcribe

    def fake_cached(storage, video, model=transcribe.DEFAULT_MODEL):
        word = transcribe.Word(start=0.2, end=0.4, text=words[video.sha256], probability=1)
        segment_ = transcribe.Segment(start=0.2, end=0.4, text=word.text, words=[word])
        return transcribe.Transcript(model=model, language="en", segments=[segment_])

    monkeypatch.setattr(transcribe, "cached_transcript", fake_cached)
    monkeypatch.setattr(transcribe, "probe", lambda path: type("I", (), {"audio": object()})())

    client.put(f"/api/projects/{pid}/clips", json={"order": ids(info)[::-1]})
    got = transcribe.project_transcript(storage, storage.open_project(pid))

    assert [(s.text, s.start) for s in got.segments] == [
        ("world", pytest.approx(0.2)),
        ("hello", pytest.approx(2.2)),
    ]


# --- "the second clip" in chat (F-62) ------------------------------------------------------


def ask(client: TestClient, project_id: str, text: str) -> dict:
    response = client.post(f"/api/projects/{project_id}/requests", json={"text": text})
    assert response.status_code == 200, response.text
    if response.json()["status"] == "preview":
        response = client.post(f"/api/projects/{project_id}/preview/accept")
        assert response.status_code == 200, response.text
    return response.json()


def state(client: TestClient, project_id: str) -> dict:
    return client.get(f"/api/projects/{project_id}/state").json()


def test_mute_the_second_clip(client: TestClient, dark: Path, bright: Path) -> None:
    pid = upload(client, dark, bright, dark)["project_id"]  # 0-1, 1-3, 3-4

    reply = ask(client, pid, "mute the second clip")

    assert reply["status"] == "applied", reply
    [mute] = state(client, pid)["mutes"]
    assert (mute["start"], mute["end"]) == (pytest.approx(1), pytest.approx(3))


def test_the_last_clip_runs_to_the_end(client: TestClient, dark: Path, bright: Path) -> None:
    pid = upload(client, dark, bright)["project_id"]

    assert ask(client, pid, "mute the last clip")["status"] == "applied"

    [mute] = state(client, pid)["mutes"]
    assert mute["start"] == pytest.approx(1) and mute["end"] is None


def test_clips_are_found_after_an_earlier_cut(client: TestClient, dark: Path, bright: Path) -> None:
    pid = upload(client, dark, bright, dark)["project_id"]

    assert ask(client, pid, "cut the first clip")["status"] == "applied"
    assert state(client, pid)["cuts"] == [{"start": 0.0, "end": pytest.approx(1)}]
    assert ask(client, pid, "mute the second clip")["status"] == "applied"
    [mute] = state(client, pid)["mutes"]
    assert (mute["start"], mute["end"]) == (pytest.approx(1), pytest.approx(3))

    reply = ask(client, pid, "mute the first clip")
    assert reply["status"] != "applied"
    assert "cut out" in reply["reply"]


def test_a_clip_that_isnt_there_is_refused(client: TestClient, dark: Path, bright: Path) -> None:
    pid = upload(client, dark, bright)["project_id"]
    reply = ask(client, pid, "mute clip 5")
    assert reply["status"] != "applied"
    assert "2 clips" in reply["reply"]
    assert state(client, pid)["mutes"] == []


def test_a_single_clip_project_has_no_second_clip(client: TestClient, dark: Path) -> None:
    pid = upload(client, dark)["project_id"]
    reply = ask(client, pid, "mute the second clip")
    assert reply["status"] != "applied"
    assert "one clip" in reply["reply"]


# --- Clip changes from chat (F-62): the same toolbox tools as the Clips lane ----------------


def send(client: TestClient, project_id: str, text: str) -> dict:
    """A chat request, without accepting a preview."""
    response = client.post(f"/api/projects/{project_id}/requests", json={"text": text})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def three(client: TestClient, dark: Path, bright: Path, tmp_path: Path) -> dict:
    """dark 0-1, bright 1-3, grey 3-4."""
    grey = make_clip(tmp_path / "grey.mp4", 120)
    return upload(client, dark, bright, grey)


def test_move_a_clip_from_chat_and_undo_it(
    client: TestClient, storage: Storage, three: dict, tmp_path: Path
) -> None:
    pid, (dark, bright, grey) = three["project_id"], ids(three)
    assert ask(client, pid, "mute the first clip")["status"] == "applied"

    reply = send(client, pid, "move clip 3 to the start")

    assert reply["status"] == "applied", reply
    assert reply["reply"] == "Moved clip 3 to the start."
    assert order(client, pid) == [grey, dark, bright]
    [mute] = state(client, pid)["mutes"]  # dark's mute moved with it
    assert (mute["start"], mute["end"]) == (pytest.approx(1), pytest.approx(2))
    assert brightness_now(client, pid, 0.5, tmp_path) == pytest.approx(120, abs=6)
    [step] = reply["steps"]
    assert step["tool"] == "move_clip" and step["args"] == {"clip": 3, "index": 1}
    ops = storage.open_project(pid).log().ops
    assert ops[-1].kind == "move_clip" and ops[-1].source == "agent"

    assert client.post(f"/api/projects/{pid}/undo").status_code == 200
    assert order(client, pid) == [dark, bright, grey]
    [mute] = state(client, pid)["mutes"]
    assert (mute["start"], mute["end"]) == (0, pytest.approx(1))
    assert brightness_now(client, pid, 0.5, tmp_path) == pytest.approx(40, abs=6)


def test_swap_two_clips_from_chat_is_one_request_one_undo_takes_back(
    client: TestClient, three: dict
) -> None:
    pid, (dark, bright, grey) = three["project_id"], ids(three)

    reply = send(client, pid, "swap clips 1 and 3")

    assert reply["status"] == "applied", reply
    assert reply["reply"] == "Swapped clips 1 and 3."
    assert order(client, pid) == [grey, bright, dark]
    history = client.get(f"/api/projects/{pid}/history").json()["requests"]
    assert [r["kinds"] for r in history] == [["move_clip", "move_clip"]]
    assert send(client, pid, "undo")["status"] == "applied"  # from chat too
    assert order(client, pid) == [dark, bright, grey]


def test_remove_a_clip_from_chat_is_previewed_first(
    client: TestClient, storage: Storage, three: dict, tmp_path: Path
) -> None:
    pid, (dark, bright, grey) = three["project_id"], ids(three)
    assert ask(client, pid, "mute the second clip")["status"] == "applied"

    reply = send(client, pid, "remove the second clip")

    assert reply["status"] == "preview", reply
    assert reply["reply"] == (
        "Removed clip 2, with every edit on it. Nothing is changed until you apply it."
    )
    assert reply["preview"]["duration_before"] == pytest.approx(4, abs=0.05)
    assert reply["preview"]["duration_after"] == pytest.approx(2, abs=0.05)
    assert reply["preview"]["removed"] == [{"start": pytest.approx(1), "end": pytest.approx(3)}]
    assert order(client, pid) == [dark, bright, grey]  # nothing written yet
    preview = client.get(f"/api/projects/{pid}/preview").json()
    # Shown over the video playing now: the clip as a cut where it plays.
    assert [c["clip_id"] for c in preview["state"]["clips"]] == [dark, bright, grey]
    assert preview["state"]["cuts"] == [{"start": pytest.approx(1), "end": pytest.approx(3)}]

    accepted = client.post(f"/api/projects/{pid}/preview/accept").json()

    assert accepted["status"] == "applied", accepted
    assert order(client, pid) == [dark, grey]
    assert state(client, pid)["mutes"] == [] and state(client, pid)["cuts"] == []
    assert brightness_now(client, pid, 1.5, tmp_path) == pytest.approx(120, abs=6)
    client.post(f"/api/projects/{pid}/undo")
    assert order(client, pid) == [dark, bright, grey]
    [mute] = state(client, pid)["mutes"]
    assert (mute["start"], mute["end"]) == (pytest.approx(1), pytest.approx(3))


def test_rejecting_a_clip_removal_changes_nothing(
    client: TestClient, storage: Storage, three: dict
) -> None:
    pid = three["project_id"]
    assert send(client, pid, "delete clip 1")["status"] == "preview"
    assert client.post(f"/api/projects/{pid}/preview/reject").json()["status"] == "not_applied"
    assert order(client, pid) == ids(three)
    assert len(storage.open_project(pid).log()) == 0


@pytest.mark.parametrize(
    ("text", "reply"),
    [
        ("move clip 5 to the start", "There's no clip 5: this project has 3 clips."),
        ("delete clip 4", "There's no clip 4: this project has 3 clips."),
        ("move clip 1 to position 7", "There's no place 7: this project has 3 clips."),
    ],
)
def test_a_clip_the_project_doesnt_have_is_asked_about(
    client: TestClient, storage: Storage, three: dict, text: str, reply: str
) -> None:
    pid = three["project_id"]
    answer = send(client, pid, text)
    assert answer["status"] == "clarify", answer
    assert answer["reply"] == f"{reply} Nothing was changed."
    assert len(storage.open_project(pid).log()) == 0
    assert client.get(f"/api/projects/{pid}/preview").json() is None


@pytest.mark.parametrize("text", ["move clip 2 to the start", "remove the second clip"])
def test_a_single_video_project_has_no_clips_to_change_from_chat(
    client: TestClient, storage: Storage, dark: Path, text: str
) -> None:
    pid = upload(client, dark)["project_id"]
    answer = send(client, pid, text)
    assert answer["status"] == "clarify", answer
    assert answer["reply"].startswith("This project is one video, not several clips")
    assert len(storage.open_project(pid).log()) == 0


def test_a_move_to_where_the_clip_is_writes_nothing(
    client: TestClient, storage: Storage, three: dict
) -> None:
    pid = three["project_id"]
    answer = send(client, pid, "move clip 1 to the start")
    assert answer["status"] == "not_applied"
    assert answer["reply"] == "Clip 1 is already at the start. Nothing was changed."
    assert len(storage.open_project(pid).log()) == 0


def drawn_box(storage: Storage, project_id: str) -> None:
    drawn = Track(
        track_id="usr_1",
        label="person",
        source="user",
        keyframes=[{"t": 0, "box": (0.1, 0.1, 0.5, 0.5), "conf": 1, "state": "user"}],
    )
    storage.open_project(project_id).save_user_tracks([drawn])


@pytest.mark.parametrize(
    "text", ["move clip 2 to the start", "swap clips 1 and 2", "delete clip 1"]
)
def test_clips_dont_move_from_chat_while_boxes_drawn_by_hand_exist(
    client: TestClient, storage: Storage, three: dict, text: str
) -> None:
    pid = three["project_id"]
    drawn_box(storage, pid)

    answer = send(client, pid, text)

    assert answer["status"] == "clarify", answer
    assert answer["reply"].startswith("This project has boxes drawn by hand")
    assert answer["reply"].endswith("Nothing was changed.")
    assert len(storage.open_project(pid).log()) == 0
    assert client.get(f"/api/projects/{pid}/preview").json() is None


def test_a_removal_previewed_before_a_box_was_drawn_isnt_applied(
    client: TestClient, storage: Storage, three: dict
) -> None:
    pid = three["project_id"]
    assert send(client, pid, "delete clip 1")["status"] == "preview"
    drawn_box(storage, pid)  # e.g. from another tab

    answer = client.post(f"/api/projects/{pid}/preview/accept").json()

    assert answer["status"] == "not_applied"
    assert "boxes drawn by hand" in answer["reply"]
    assert order(client, pid) == ids(three)


def test_a_join_that_fails_leaves_the_timeline_as_it_was(
    client: TestClient, storage: Storage, three: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = three["project_id"]

    def fail(*args, **kwargs):
        raise JoinError("ffmpeg fell over")

    monkeypatch.setattr(projects, "project_video", fail)

    answer = send(client, pid, "move clip 3 to the start")

    assert answer["status"] == "not_applied"
    assert answer["reply"].startswith("I couldn't put the clips together in that order")
    assert len(storage.open_project(pid).log()) == 0
    # The Clips lane's routes share the same write: the same result, as a 500.
    response = client.put(f"/api/projects/{pid}/clips", json={"order": ids(three)[::-1]})
    assert response.status_code == 500
    assert len(storage.open_project(pid).log()) == 0


def test_the_clips_lane_writes_through_the_same_tools(
    client: TestClient, storage: Storage, three: dict
) -> None:
    pid, (dark, bright, grey) = three["project_id"], ids(three)
    client.put(f"/api/projects/{pid}/clips", json={"order": [grey, dark, bright]})
    client.delete(f"/api/projects/{pid}/clips/{dark}")
    ops = storage.open_project(pid).log().ops
    assert [(op.kind, op.source) for op in ops] == [("move_clip", "user"), ("remove_clip", "user")]
    assert order(client, pid) == [grey, bright]


@pytest.mark.parametrize("text", ["add a clip", "add another video at the end"])
def test_adding_a_clip_from_chat_points_to_the_clips_lane(
    client: TestClient, storage: Storage, three: dict, text: str
) -> None:
    pid = three["project_id"]
    answer = send(client, pid, text)
    assert answer["status"] == "clarify"
    assert "Clips lane" in answer["reply"]
    assert len(storage.open_project(pid).log()) == 0


def test_a_cut_is_previewed_after_the_clips_moved(
    client: TestClient, storage: Storage, three: dict
) -> None:
    """The preview folds the log with the project's clips: without them a log with a clip op
    doesn't fold at all (before this, a cut after a move failed to preview)."""
    pid, (dark, bright, grey) = three["project_id"], ids(three)
    assert send(client, pid, "move clip 3 to the start")["status"] == "applied"

    reply = send(client, pid, "cut the first clip")

    assert reply["status"] == "preview", reply
    assert reply["preview"]["removed"] == [{"start": 0, "end": pytest.approx(1)}]
    preview = client.get(f"/api/projects/{pid}/preview").json()
    assert [c["clip_id"] for c in preview["state"]["clips"]] == [grey, dark, bright]
    assert client.post(f"/api/projects/{pid}/preview/accept").json()["status"] == "applied"
    assert state(client, pid)["cuts"] == [{"start": 0, "end": pytest.approx(1)}]


# --- Shapes (F-15) of a multi-clip project come from the video that plays and exports ---------


def test_shapes_are_made_from_the_clips_in_their_current_order(
    client: TestClient,
    storage: Storage,
    dark: Path,
    bright: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Track times are project time, so the masks must be cut from the joined video in the
    current order and cached under its sha256, not from the video the project was made with."""
    monkeypatch.setenv("VIBE_SEGMENTER", "stub")
    info = upload(client, dark, bright)  # dark 0-1, bright 1-3
    pid = info["project_id"]
    project = storage.open_project(pid)
    for clip_id in ids(info):
        project, seg = segment(storage, project, clip_id)
        cached_tracks(storage, seg.sha256, t=0.5)
    client.put(f"/api/projects/{pid}/clips", json={"order": ids(info)[::-1]})  # bright, dark
    dark_track = clip_track_id(ids(info)[0], "trk_k_1")  # now at 2.5 s
    effect = Effect(type="box", padding=0.15)
    storage.open_project(pid).append(
        AddMask(request_id="r_shape", source="agent", targets=[dark_track], effect=effect)
    )
    project = storage.open_project(pid)
    playing = project_video(storage, project)
    assert playing.sha256 != project.info.video.sha256  # a new order is a new video

    made = client.post(f"/api/projects/{pid}/exports")

    assert made.status_code == 200, made.text
    assert not any(i.startswith("shapes unavailable") for i in made.json()["issues"])
    assert list((storage.cache_dir / playing.sha256 / "masks").glob("*.json"))
    assert not (storage.cache_dir / project.info.video.sha256 / "masks").exists()
    shapes = client.get(f"/api/projects/{pid}/shapes").json()["shapes"]
    assert [f["t"] for f in shapes[dark_track]] == [pytest.approx(2.5)]
