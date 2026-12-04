"""Project routes (F-64) in stub mode, end to end: upload, chat requests that run, history and
undo, tracks and analysis, export, the chat, one request at a time.

The test clips are encoded with PyAV, so these tests don't need the ffmpeg CLI.
"""

import json
import re
import tempfile
from collections.abc import Iterator
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import pytest
from fastapi.testclient import TestClient

from vibe.api import projects
from vibe.api.app import app
from vibe.contract import AddMask, AddRule, Cut, Effect, Rule, TimeRange, Track, Undo
from vibe.modules.transcribe import Segment, Transcript, TranscriptAnalysis, Word
from vibe.modules.vision import save_tracks
from vibe.modules.vision.cache import default_tracks_key
from vibe.storage import Storage
from vibe.toolbox import ToolContext, call_tool
from vibe.video import extract_audio, probe

LONG_SECONDS, FPS, SAMPLE_RATE = 10, 10, 16000


@pytest.fixture
def storage(tmp_path: Path) -> Iterator[Storage]:
    store = Storage(tmp_path / "data")
    app.dependency_overrides[projects.get_storage] = lambda: store
    yield store
    app.dependency_overrides.clear()


@pytest.fixture
def client(storage: Storage) -> TestClient:
    return TestClient(app)


@pytest.fixture(scope="module")
def clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One second, no sound: enough for the upload tests."""
    path = tmp_path_factory.mktemp("clips") / "street walk.mp4"
    with av.open(str(path), "w") as out:
        stream = out.add_stream("mpeg4", rate=10)
        stream.width, stream.height, stream.pix_fmt = 32, 32, "yuv420p"
        for i in range(10):
            image = np.full((32, 32, 3), i * 20, dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(image, format="rgb24")
            out.mux(stream.encode(frame))
        out.mux(stream.encode())
    return path


@pytest.fixture(scope="module")
def long_clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Ten seconds, 32x32 at 10 fps, with a 440 Hz tone: long enough to mute and cut parts of."""
    path = tmp_path_factory.mktemp("clips") / "demo.mp4"
    per_frame = SAMPLE_RATE // FPS
    t = np.arange(LONG_SECONDS * SAMPLE_RATE) / SAMPLE_RATE
    tone = (0.25 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    with av.open(str(path), "w") as out:
        video = out.add_stream("mpeg4", rate=FPS)
        video.width, video.height, video.pix_fmt = 32, 32, "yuv420p"
        sound = out.add_stream("aac", rate=SAMPLE_RATE, layout="mono")
        for i in range(LONG_SECONDS * FPS):
            image = np.full((32, 32, 3), i * 2, dtype=np.uint8)
            out.mux(video.encode(av.VideoFrame.from_ndarray(image, format="rgb24")))
            samples = tone[None, i * per_frame : (i + 1) * per_frame]
            frame = av.AudioFrame.from_ndarray(samples, format="fltp", layout="mono")
            frame.sample_rate, frame.pts = SAMPLE_RATE, i * per_frame
            frame.time_base = Fraction(1, SAMPLE_RATE)
            out.mux(sound.encode(frame))
        out.mux(video.encode())
        out.mux(sound.encode())
    return path


def upload(client: TestClient, clip: Path, name: str | None = None) -> dict:
    with clip.open("rb") as f:
        files = {"file": (name or clip.name, f, "video/mp4")}
        response = client.post("/api/projects", files=files)
    assert response.status_code == 201, response.text
    return response.json()


def empty(state: dict) -> bool:
    return state["mutes"] == [] and state["cuts"] == [] and state["masks"] == {}


# --- POST /api/projects ---------------------------------------------------------------------


def test_upload_creates_a_project_on_disk(client: TestClient, storage: Storage, clip: Path) -> None:
    info = upload(client, clip)
    assert info["name"] == "street walk"
    # The client's name is never a path: storage sees the upload as upload<ext>.
    assert info["video"]["original_name"] == "upload.mp4"
    assert info["video"]["ext"] == ".mp4"
    project = storage.open_project(info["project_id"])
    assert project.timeline_path.exists()
    assert (storage.videos_dir / f"{info['video']['sha256']}.mp4").exists()


def test_upload_rejects_a_file_that_is_not_a_video(
    client: TestClient, storage: Storage, tmp_path: Path
) -> None:
    response = client.post("/api/projects", files={"file": ("notes.mp4", b"not a video")})
    assert response.status_code == 400
    assert storage.list_projects() == []


def test_upload_needs_a_file(client: TestClient) -> None:
    assert client.post("/api/projects").status_code == 422


@pytest.mark.parametrize(
    ("filename", "name", "ext"),
    [
        ("..", "upload", ""),
        ("../../etc/passwd.mp4", "passwd", ".mp4"),
        ("C:\\Users\\me\\clip.MOV", "clip", ".mov"),
        ("a" * 300 + ".mp4", "a" * 100, ".mp4"),
        ("CON.mp4", "CON", ".mp4"),
        ("\u00e9t\u00e9 \u6771\u4eac.mkv", "\u00e9t\u00e9 \u6771\u4eac", ".mkv"),
        (".mp4", "upload", ".mp4"),
    ],
)
def test_unsafe_upload_names_are_cleaned(
    client: TestClient, clip: Path, filename: str, name: str, ext: str
) -> None:
    info = upload(client, clip, name=filename)
    assert info["name"] == name
    assert info["video"]["ext"] == ext
    assert info["video"]["original_name"] == f"upload{ext}"


def test_nul_byte_in_upload_name_is_dropped(client: TestClient, clip: Path) -> None:
    # Built by hand: the test client would percent-encode the NUL instead of sending it.
    body = (
        b"--b\r\n"
        b'Content-Disposition: form-data; name="file"; filename="bad\x00name.mp4"\r\n'
        b"Content-Type: video/mp4\r\n\r\n" + clip.read_bytes() + b"\r\n--b--\r\n"
    )
    headers = {"content-type": "multipart/form-data; boundary=b"}
    response = client.post("/api/projects", content=body, headers=headers)
    assert response.status_code == 201, response.text
    assert response.json()["name"] == "badname"


def test_readable_video_with_an_odd_extension_is_accepted(client: TestClient, clip: Path) -> None:
    info = upload(client, clip, name="street walk.final-cut")
    assert info["name"] == "street walk.final-cut"
    assert info["video"]["ext"] == ""


def test_too_big_an_upload_is_413(
    client: TestClient, storage: Storage, clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(projects, "MAX_UPLOAD_BYTES", clip.stat().st_size - 1)
    with clip.open("rb") as f:
        response = client.post("/api/projects", files={"file": (clip.name, f, "video/mp4")})
    assert response.status_code == 413
    assert storage.list_projects() == []


def test_errors_dont_reveal_server_paths(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    sha = storage.open_project(project_id).info.video.sha256
    for key in ("k-aaaa1111", "k-bbbb2222"):  # two analyses and no default: unusable
        save_tracks(storage, sha, key, [face()])
    ask(client, project_id, "reduce the noise")  # an edit the renderer can't apply yet
    base = f"/api/projects/{project_id}"
    responses = [
        client.post("/api/projects", files={"file": ("notes.mp4", b"not a video")}),
        client.get("/api/projects/prj_missing"),
        client.get("/api/projects/prj_missing/state"),
        client.get("/api/projects/bad id!/state"),
        client.get("/api/projects/prj_missing/video"),
        client.post("/api/projects/prj_missing/requests", json={"text": "blur faces"}),
        client.post("/api/projects/prj_missing/undo"),
        client.post("/api/projects/prj_missing/exports"),
        client.get(f"{base}/exports/export_000000000000.mp4"),
        client.get(f"{base}/exports/project.json"),
        client.get(f"{base}/tracks"),
        client.post(f"{base}/analysis"),
        client.post(f"{base}/exports"),
        client.post(f"{base}/redo"),
    ]
    # And the failures that come from the files themselves.
    storage.video_path(storage.open_project(project_id).info.video).unlink()
    responses += [
        client.get(base),
        client.get(f"{base}/video"),
        client.post(f"{base}/requests", json={"text": "mute the audio"}),
    ]
    for response in responses:
        assert response.status_code >= 400, response.text
        for secret in (str(storage.root), tempfile.gettempdir(), "vibe-upload-", sha):
            assert secret not in response.text, response.text


# --- Helpers for the editing routes ---------------------------------------------------------


def ask(client: TestClient, project_id: str, text: str) -> dict:
    """Send a request. A cut or keep is only proposed (F-44), so this accepts the proposal and
    returns the reply to that; ``test_api_preview`` covers the two steps on their own."""
    response = client.post(f"/api/projects/{project_id}/requests", json={"text": text})
    assert response.status_code == 200, response.text
    if response.json()["status"] == "preview":
        response = client.post(f"/api/projects/{project_id}/preview/accept")
        assert response.status_code == 200, response.text
    return response.json()


def get(client: TestClient, project_id: str, what: str) -> dict:
    response = client.get(f"/api/projects/{project_id}/{what}")
    assert response.status_code == 200, response.text
    return response.json()


def face(track_id: str = "trk_1", source: str = "detector") -> Track:
    keyframes = [{"t": 0, "box": (0.25, 0.25, 0.75, 0.75), "conf": 0.9, "state": "detected"}]
    return Track.model_validate(
        {"track_id": track_id, "label": "face", "source": source, "keyframes": keyframes}
    )


def analysed(storage: Storage, project_id: str) -> str:
    """Put one face track in the video's analysis cache, as a GPU machine would. Its id."""
    sha = storage.open_project(project_id).info.video.sha256
    return save_tracks(storage, sha, "k-aaaa1111", [face()])[0].track_id


def log_bytes(storage: Storage, project_id: str) -> bytes:
    return storage.open_project(project_id).timeline_path.read_bytes()


# --- GET /api/projects and /api/projects/{id} -----------------------------------------------


def test_projects_are_listed_newest_first(client: TestClient, clip: Path) -> None:
    assert client.get("/api/projects").json() == []
    first = upload(client, clip, name="first.mp4")
    second = upload(client, clip, name="second.mp4")

    response = client.get("/api/projects")

    assert response.status_code == 200
    assert response.json() == [second, first]


def test_project_detail_has_the_videos_facts(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    info = upload(client, long_clip)

    detail = get(client, info["project_id"], "")

    assert detail["info"] == info
    assert detail["video"] == {
        "duration": pytest.approx(LONG_SECONDS, abs=0.11),
        "width": 32,
        "height": 32,
        "fps": FPS,
        "has_audio": True,
    }
    assert detail["analysed"] is False

    analysed(storage, info["project_id"])
    assert get(client, info["project_id"], "")["analysed"] is True


def test_project_detail_of_a_silent_clip(client: TestClient, clip: Path) -> None:
    detail = get(client, upload(client, clip)["project_id"], "")
    assert detail["video"]["has_audio"] is False
    assert detail["video"]["duration"] == pytest.approx(1.0)


# --- GET /api/projects/{id}/video -----------------------------------------------------------


def test_video_route_serves_the_stored_file(client: TestClient, long_clip: Path) -> None:
    project_id = upload(client, long_clip)["project_id"]

    response = client.get(f"/api/projects/{project_id}/video")

    assert response.status_code == 200
    assert response.headers["content-type"] == "video/mp4"
    assert response.headers["accept-ranges"] == "bytes"
    assert response.content == long_clip.read_bytes()


def test_video_route_honours_a_range_header(client: TestClient, long_clip: Path) -> None:
    project_id = upload(client, long_clip)["project_id"]
    data = long_clip.read_bytes()

    part = client.get(f"/api/projects/{project_id}/video", headers={"Range": "bytes=100-299"})
    tail = client.get(f"/api/projects/{project_id}/video", headers={"Range": "bytes=-50"})
    beyond = client.get(
        f"/api/projects/{project_id}/video", headers={"Range": f"bytes={len(data)}-"}
    )

    assert part.status_code == 206
    assert part.headers["content-range"] == f"bytes 100-299/{len(data)}"
    assert part.headers["content-type"] == "video/mp4"
    assert part.content == data[100:300]
    assert (tail.status_code, tail.content) == (206, data[-50:])
    assert beyond.status_code == 416


@pytest.mark.parametrize(
    ("filename", "media_type"),
    [
        ("clip.MOV", "video/quicktime"),
        ("clip.webm", "video/webm"),
        ("clip.final-cut", "application/octet-stream"),
    ],
)
def test_video_media_type_follows_the_stored_extension(
    client: TestClient, clip: Path, filename: str, media_type: str
) -> None:
    project_id = upload(client, clip, name=filename)["project_id"]
    response = client.get(f"/api/projects/{project_id}/video")
    assert response.headers["content-type"] == media_type


def test_missing_video_file_is_404(client: TestClient, storage: Storage, clip: Path) -> None:
    project_id = upload(client, clip)["project_id"]
    storage.video_path(storage.open_project(project_id).info.video).unlink()
    assert client.get(f"/api/projects/{project_id}/video").status_code == 404


# --- GET /api/projects/{id}/state -----------------------------------------------------------


def test_new_project_has_an_empty_timeline(client: TestClient, clip: Path) -> None:
    project_id = upload(client, clip)["project_id"]
    response = client.get(f"/api/projects/{project_id}/state")
    assert response.status_code == 200
    state = response.json()
    assert state["schema_version"] == 4  # the contract this server reads (D-038)
    assert state["masks"] == {} and state["cuts"] == [] and state["mutes"] == []
    assert state["background"] == []


GETS = ["", "/state", "/video", "/history", "/messages", "/tracks", "/exports/export_0.mp4"]
POSTS = ["/undo", "/redo", "/analysis", "/exports"]


@pytest.mark.parametrize("project_id", ["prj_missing", "bad id!"])
def test_unknown_project_is_404(client: TestClient, project_id: str) -> None:
    for path in GETS:
        assert client.get(f"/api/projects/{project_id}{path}").status_code == 404, path
    for path in POSTS:
        assert client.post(f"/api/projects/{project_id}{path}").status_code == 404, path
    response = client.post(f"/api/projects/{project_id}/requests", json={"text": "blur faces"})
    assert response.status_code == 404


# --- POST /api/projects/{id}/requests -------------------------------------------------------


def test_mute_request_is_applied_and_shows_in_the_state(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]

    reply = ask(client, project_id, "mute the first 5 seconds")

    assert reply["status"] == "applied"
    assert reply["reply"] == "Muted 0:00–0:05."
    assert [(s["tool"], s["ok"]) for s in reply["steps"]] == [
        ("resolve_time", True),
        ("mute", True),
    ]
    assert reply["steps"][1]["args"] == {"time_range": {"start": 0.0, "end": 5.0}}
    (mute,) = get(client, project_id, "state")["mutes"]
    assert (mute["start"], mute["end"], mute["speaker"]) == (0, 5, None)
    assert mute["request_id"] == reply["request_id"]
    (op,) = storage.open_project(project_id).log().ops
    assert (op.request_id, op.source) == (reply["request_id"], "agent")
    assert reply["steps"][1]["result"] == {"op_ids": [op.op_id]}


def test_blur_without_an_analysis_is_not_applied_and_writes_nothing(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    # Fail closed: "blur faces" must not look done when nothing knows where the faces are.
    project_id = upload(client, long_clip)["project_id"]
    before = log_bytes(storage, project_id)

    reply = ask(client, project_id, "blur faces")

    assert reply["status"] == "not_applied"
    assert "no analysis for this video" in reply["reply"]
    assert "Nothing was changed" in reply["reply"]
    assert [(s["tool"], s["ok"], s["result"]) for s in reply["steps"]] == [
        ("find_objects", False, None)
    ]
    assert log_bytes(storage, project_id) == before
    assert empty(get(client, project_id, "state"))


def test_blur_with_tracks_in_the_cache_is_applied(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    # A face on screen for the whole clip: "blur faces" follows each track (while_tracked).
    kf = face().keyframes[0]
    whole = face().model_copy(update={"keyframes": [kf, kf.model_copy(update={"t": 10})]})
    sha = storage.open_project(project_id).info.video.sha256
    track_id = save_tracks(storage, sha, "k-aaaa1111", [whole])[0].track_id

    reply = ask(client, project_id, "blur faces from 0:02 to 0:04")

    assert reply["status"] == "applied"
    assert reply["reply"] == "Blurred 1 face, each while on screen (0:02–0:04)."
    (span,) = get(client, project_id, "state")["masks"][track_id]
    assert (span["start"], span["end"], span["effect"]["type"]) == (2, 4, "blur")
    assert span["request_id"] == reply["request_id"]


def test_blur_when_the_analysis_found_no_such_thing_is_not_applied(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    analysed(storage, project_id)  # a face, no plates

    reply = ask(client, project_id, "blur license plates")

    assert reply["status"] == "not_applied"
    assert reply["reply"].startswith("I found no license plates in this video")
    assert len(storage.open_project(project_id).log()) == 0


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("mute 0:20 to 0:30", "end of the video"),
        ("cut the first 2 minutes", "as long as the whole video"),
        ("unmute the audio", "isn't muted"),
        # The first edit is fine and the second isn't: neither is written.
        ("mute 0:01 to 0:02 and cut 0:20 to 0:30", "end of the video"),
        ("cut 0:01 to 0:02, then blur faces from 0:03 to 0:04", "no analysis"),
    ],
)
def test_a_refused_request_is_not_applied_and_writes_nothing(
    client: TestClient, storage: Storage, long_clip: Path, text: str, reason: str
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    before = log_bytes(storage, project_id)

    reply = ask(client, project_id, text)

    assert reply["status"] == "not_applied"
    assert reason in reply["reply"]
    assert reply["steps"][-1]["ok"] is False
    assert log_bytes(storage, project_id) == before
    assert empty(get(client, project_id, "state"))


def test_a_requests_ops_are_contiguous_and_share_its_id(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    first = ask(client, project_id, "mute 0:01 to 0:02")

    second = ask(client, project_id, "keep 0:01 to 0:08 and mute 0:03 to 0:04")

    assert second["reply"] == "Kept only 0:01–0:08; the rest is cut. Muted 0:03–0:04."
    ops = storage.open_project(project_id).log().ops
    assert [(op.kind, op.request_id) for op in ops] == [
        ("mute", first["request_id"]),
        ("cut", second["request_id"]),
        ("cut", second["request_id"]),
        ("mute", second["request_id"]),
    ]


def test_clarify_replies_without_writing_ops(client: TestClient, clip: Path) -> None:
    project_id = upload(client, clip)["project_id"]
    response = client.post(f"/api/projects/{project_id}/requests", json={"text": "cut it"})
    assert response.status_code == 200
    assert response.json()["status"] == "clarify"
    assert response.json()["reply"].strip()
    assert response.json()["steps"] == []

    assert empty(client.get(f"/api/projects/{project_id}/state").json())


def test_each_request_gets_its_own_id(client: TestClient, long_clip: Path) -> None:
    project_id = upload(client, long_clip)["project_id"]
    first = ask(client, project_id, "mute 0:01 to 0:02")
    second = ask(client, project_id, "blur faces")
    third = ask(client, project_id, "cut it")
    ids = [first["request_id"], second["request_id"], third["request_id"]]
    assert all(i.startswith("r_") for i in ids)
    assert len(set(ids)) == 3


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (projects.PlanError("template plan is invalid"), 500),
        (ValueError("bad value"), 500),
        (projects.LlmError("rate limited"), 503),
    ],
)
def test_planner_failures_get_a_clear_error_and_write_nothing(
    client: TestClient,
    storage: Storage,
    clip: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    status: int,
) -> None:
    project_id = upload(client, clip)["project_id"]

    def fail(text: str, llm: object = None, **kwargs: object) -> None:
        raise error

    monkeypatch.setattr(projects, "plan_request", fail)
    response = client.post(f"/api/projects/{project_id}/requests", json={"text": "blur faces"})
    assert response.status_code == status
    assert "Nothing was changed" in response.json()["detail"]
    assert str(error) not in response.text
    assert len(storage.open_project(project_id).log()) == 0
    assert get(client, project_id, "messages") == []  # a failed request isn't part of the chat
    assert projects._busy == set()  # the project is free again


@pytest.mark.parametrize(
    "error",
    [
        OSError("[Errno 28] No space left on device: '/srv/data/timeline.jsonl'"),
        projects.PlanError("can't run an invalid plan"),
        projects.VideoError("/srv/data/videos/x.mp4: no decodable video frame"),
    ],
)
def test_a_failure_while_running_the_plan_is_a_500_with_a_fixed_message(
    client: TestClient,
    storage: Storage,
    long_clip: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    project_id = upload(client, long_clip)["project_id"]

    def fail(*args: object, **kwargs: object) -> None:
        raise error

    monkeypatch.setattr(projects, "execute_request", fail)
    response = client.post(f"/api/projects/{project_id}/requests", json={"text": "mute the audio"})

    assert response.status_code == 500
    assert response.json()["detail"].startswith("couldn't apply this request")
    assert str(error) not in response.text and "/srv" not in response.text
    assert get(client, project_id, "messages") == []
    assert projects._busy == set()


@pytest.mark.parametrize("body", [{"text": ""}, {"text": "   "}, {}, {"text": "hi", "x": 1}])
def test_bad_request_body_is_422(client: TestClient, clip: Path, body: dict) -> None:
    project_id = upload(client, clip)["project_id"]
    response = client.post(f"/api/projects/{project_id}/requests", json=body)
    assert response.status_code == 422


# --- One request at a time ------------------------------------------------------------------


def test_busy_project_gets_409_and_writes_nothing(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    ask(client, project_id, "mute 0:01 to 0:02")
    before = log_bytes(storage, project_id)
    base = f"/api/projects/{project_id}"

    with projects._one_request_at_a_time(project_id):  # another request is in flight
        responses = [client.post(f"{base}/requests", json={"text": "mute the audio"})]
        responses += [client.post(f"{base}{path}") for path in POSTS]
        reads = [client.get(f"{base}{path}") for path in GETS[:-1]]

    assert [r.status_code for r in responses] == [409] * 5
    assert {r.json()["detail"] for r in responses} == {"this project is busy with another request"}
    assert [r.status_code for r in reads] == [200] * len(reads)  # reading never waits
    assert log_bytes(storage, project_id) == before
    assert list(storage.open_project(project_id).exports_dir.iterdir()) == []
    # Free again once that request is done, and nothing is left behind per project.
    assert ask(client, project_id, "mute the audio")["status"] == "applied"
    assert client.post(f"{base}/undo").status_code == 200
    assert projects._busy == set()


# --- GET /api/projects/{id}/messages --------------------------------------------------------


def test_the_chat_persists_with_every_kind_of_reply(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    assert get(client, project_id, "messages") == []
    texts = ["cut it", "mute the first 5 seconds", "blur faces"]
    replies = [ask(client, project_id, text) for text in texts]

    # A new client and a new storage handle: what comes back was read from disk.
    reopened = Storage(storage.root)
    app.dependency_overrides[projects.get_storage] = lambda: reopened
    messages = get(TestClient(app), project_id, "messages")

    assert [m["text"] for m in messages] == texts
    assert [m["status"] for m in messages] == ["clarify", "applied", "not_applied"]
    for message, reply in zip(messages, replies, strict=True):
        # `preview` is only on the live reply; a reload gets it from GET /preview instead.
        assert {k: message[k] for k in reply if k != "preview"} == {
            k: v for k, v in reply.items() if k != "preview"
        }
        assert message["at"].startswith("20")
    assert [r.request_id for r in reopened.open_project(project_id).chat()] == [
        r["request_id"] for r in replies
    ]


def test_a_chat_that_cant_be_saved_doesnt_undo_the_reply(
    client: TestClient,
    storage: Storage,
    long_clip: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    project_id = upload(client, long_clip)["project_id"]

    def fail(self: object, record: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(projects.Project, "append_chat", fail)
    reply = ask(client, project_id, "mute the audio")

    # The edit is in the timeline, so the reply says so; the lost chat line is logged.
    assert reply["status"] == "applied"
    assert len(get(client, project_id, "state")["mutes"]) == 1
    assert "saving the chat" in caplog.text


# --- GET /api/projects/{id}/history, POST .../undo and .../redo -----------------------------


def test_history_lists_the_requests_in_log_order_with_their_chat(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    assert get(client, project_id, "history") == {
        "requests": [],
        "can_undo": False,
        "can_redo": False,
    }
    mute = ask(client, project_id, "mute the first 5 seconds")
    ask(client, project_id, "cut it")  # a question: not in the log
    ask(client, project_id, "blur faces")  # refused: not in the log
    keep = ask(client, project_id, "keep 0:01 to 0:08")
    by_hand = ToolContext(request_id="r_hand", source="user", log=storage.open_project(project_id))
    call_tool("cut_range", {"time_range": {"start": 2, "end": 3}}, by_hand)

    history = get(client, project_id, "history")

    assert history["requests"] == [
        {
            "request_id": mute["request_id"],
            "source": "agent",
            "status": "applied",
            "kinds": ["mute"],
            "text": "mute the first 5 seconds",
            "reply": "Muted 0:00–0:05.",
        },
        {
            "request_id": keep["request_id"],
            "source": "agent",
            "status": "applied",
            "kinds": ["cut", "cut"],
            "text": "keep 0:01 to 0:08",
            "reply": keep["reply"],
        },
        {
            "request_id": "r_hand",
            "source": "user",
            "status": "applied",
            "kinds": ["cut"],
            "text": None,
            "reply": None,
        },
    ]
    assert (history["can_undo"], history["can_redo"]) == (True, False)


def test_undo_then_redo_round_trip(client: TestClient, storage: Storage, long_clip: Path) -> None:
    project_id = upload(client, long_clip)["project_id"]
    ask(client, project_id, "mute the first 5 seconds")
    after_mute = get(client, project_id, "state")
    ask(client, project_id, "keep 0:01 to 0:08")
    after_keep = get(client, project_id, "state")

    undone = client.post(f"/api/projects/{project_id}/undo")

    assert undone.status_code == 200
    assert [r["status"] for r in undone.json()["requests"]] == ["applied", "undone"]
    assert (undone.json()["can_undo"], undone.json()["can_redo"]) == (True, True)
    assert undone.json() == get(client, project_id, "history")
    assert get(client, project_id, "state") == after_mute  # both cuts of the keep are gone
    op = storage.open_project(project_id).log().ops[-1]
    assert isinstance(op, Undo) and op.source == "user" and op.request_id.startswith("r_")

    redone = client.post(f"/api/projects/{project_id}/redo")

    assert redone.status_code == 200
    assert [r["status"] for r in redone.json()["requests"]] == ["applied", "applied"]
    assert (redone.json()["can_undo"], redone.json()["can_redo"]) == (True, False)
    assert get(client, project_id, "state") == after_keep
    assert [o.kind for o in storage.open_project(project_id).log()] == [
        "mute", "cut", "cut", "undo", "redo",
    ]  # fmt: skip


def test_undo_all_the_way_back_then_a_new_edit_clears_redo(
    client: TestClient, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    base = f"/api/projects/{project_id}"
    ask(client, project_id, "mute 0:01 to 0:02")
    ask(client, project_id, "cut 0:03 to 0:04")

    client.post(f"{base}/undo")
    emptied = client.post(f"{base}/undo").json()

    assert [r["status"] for r in emptied["requests"]] == ["undone", "undone"]
    assert (emptied["can_undo"], emptied["can_redo"]) == (False, True)
    assert empty(get(client, project_id, "state"))

    ask(client, project_id, "mute 0:05 to 0:06")
    history = get(client, project_id, "history")
    assert [r["status"] for r in history["requests"]] == ["undone", "undone", "applied"]
    assert (history["can_undo"], history["can_redo"]) == (True, False)
    assert client.post(f"{base}/redo").status_code == 400


def test_undo_and_redo_a_count_from_chat(client: TestClient, long_clip: Path) -> None:
    project_id = upload(client, long_clip)["project_id"]
    ask(client, project_id, "mute 0:01 to 0:02")
    ask(client, project_id, "cut 0:03 to 0:04")
    ask(client, project_id, "mute 0:05 to 0:06")
    edited = get(client, project_id, "state")

    reply = ask(client, project_id, "undo the last 2 edits")

    assert reply["status"] == "applied" and "Undid the last 2 edits." in reply["reply"]
    history = get(client, project_id, "history")
    assert [r["status"] for r in history["requests"]] == ["applied", "undone", "undone"]

    reply = ask(client, project_id, "redo everything")

    assert "Brought back all 2 undone edits." in reply["reply"]
    assert get(client, project_id, "state") == edited


@pytest.mark.parametrize("action", ["undo", "redo"])
def test_nothing_to_undo_or_redo_is_400_and_writes_nothing(
    client: TestClient, storage: Storage, long_clip: Path, action: str
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    before = log_bytes(storage, project_id)

    response = client.post(f"/api/projects/{project_id}/{action}")

    assert response.status_code == 400
    assert response.json() == {"detail": f"nothing to {action}"}
    assert log_bytes(storage, project_id) == before
    assert projects._busy == set()


@pytest.mark.parametrize("action", ["undo", "redo"])
def test_undo_on_a_timeline_that_cant_be_read_is_a_500_with_a_fixed_message(
    client: TestClient, storage: Storage, long_clip: Path, action: str
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    storage.open_project(project_id).timeline_path.unlink()

    response = client.post(f"/api/projects/{project_id}/{action}")

    assert response.status_code == 500
    assert response.json()["detail"].startswith(f"couldn't {action}: ")
    assert str(storage.root) not in response.text
    assert projects._busy == set()


def test_undo_and_redo_work_from_the_chat_too(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    mute = ask(client, project_id, "mute the first 5 seconds")

    undo = ask(client, project_id, "undo")

    assert (undo["status"], undo["reply"]) == ("applied", "Undid the last edit.")
    assert undo["steps"][0]["result"]["undone_request_id"] == mute["request_id"]
    assert empty(get(client, project_id, "state"))
    assert storage.open_project(project_id).log().ops[-1].source == "agent"
    history = get(client, project_id, "history")
    assert [(r["request_id"], r["status"]) for r in history["requests"]] == [
        (mute["request_id"], "undone")
    ]

    redo = ask(client, project_id, "redo")
    again = ask(client, project_id, "redo")

    assert (redo["status"], redo["reply"]) == ("applied", "Brought back the last undone edit.")
    assert len(get(client, project_id, "state")["mutes"]) == 1
    assert again["status"] == "not_applied" and "nothing to redo" in again["reply"]


# --- GET /api/projects/{id}/tracks, POST .../analysis ---------------------------------------


def test_tracks_of_a_video_nobody_analysed(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    assert get(client, project_id, "tracks") == {"analysed": False, "outdated": False, "tracks": []}

    drawn = face("usr_1", source="user")
    storage.open_project(project_id).save_user_tracks([drawn])

    # Drawn boxes show in the overlay, but they don't make the video analysed.
    tracks = get(client, project_id, "tracks")
    assert tracks["analysed"] is False
    assert [t["track_id"] for t in tracks["tracks"]] == ["usr_1"]
    assert ask(client, project_id, "blur faces")["status"] == "not_applied"


def test_tracks_are_the_cached_ones_then_the_drawn_ones(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    track_id = analysed(storage, project_id)
    storage.open_project(project_id).save_user_tracks([face("usr_1", source="user")])

    tracks = get(client, project_id, "tracks")

    assert tracks["analysed"] is True
    assert [(t["track_id"], t["source"]) for t in tracks["tracks"]] == [
        (track_id, "detector"),
        ("usr_1", "user"),
    ]
    assert tracks["tracks"][0]["keyframes"][0]["box"] == [0.25, 0.25, 0.75, 0.75]


def test_analysis_replays_what_is_cached(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    analysed(storage, project_id)

    response = client.post(f"/api/projects/{project_id}/analysis")

    assert response.status_code == 200
    assert response.json() == {"analysed": True, "tracks": 1}


def _nothing_cached(storage: Storage, project_id: str) -> bool:
    sha = storage.open_project(project_id).info.video.sha256
    return not (storage.cache_dir / sha).exists()


@pytest.mark.parametrize(
    ("backend", "detail"),
    [
        # Stub only replays: say so, never "0 tracks".
        ("stub", projects._NO_ANALYSIS),
        # Local, but YuNet's weights aren't downloaded (and OpenCV may be missing): say how.
        ("local", projects._NO_VISION),
        # Remote, with no model server configured: the server log has the reason.
        ("remote", projects._VISION_FAILED),
    ],
)
def test_analysis_that_cant_run_is_503_not_an_empty_result(
    client: TestClient,
    storage: Storage,
    long_clip: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    backend: str,
    detail: str,
) -> None:
    monkeypatch.setenv("VIBE_BACKEND", backend)
    # Faces only: building tv-frcnn-mobile would download its weights where PyTorch is installed.
    monkeypatch.setenv("VIBE_VISION_DETECTORS", "yunet:weights=@yunet,grow=2.6")
    monkeypatch.setenv("VIBE_MODELS_DIR", str(tmp_path / "no-models"))
    monkeypatch.delenv("VIBE_REMOTE_URL", raising=False)
    project_id = upload(client, long_clip)["project_id"]

    response = client.post(f"/api/projects/{project_id}/analysis")

    assert response.status_code == 503
    assert response.json() == {"detail": detail}
    assert get(client, project_id, "tracks")["analysed"] is False
    assert _nothing_cached(storage, project_id)
    assert projects._busy == set()


def test_a_bad_detector_spec_is_503(
    client: TestClient, storage: Storage, long_clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_BACKEND", "local")
    monkeypatch.setenv("VIBE_VISION_DETECTORS", "nope")
    project_id = upload(client, long_clip)["project_id"]

    response = client.post(f"/api/projects/{project_id}/analysis")

    assert response.status_code == 503
    assert response.json() == {"detail": projects._VISION_FAILED}
    assert _nothing_cached(storage, project_id)


@pytest.fixture(scope="module")
def red_square_clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Two seconds, 64x48 at 10 fps: a red square drifting right, which the stub detector finds."""
    path = tmp_path_factory.mktemp("clips") / "red square.mp4"
    with av.open(str(path), "w") as out:
        stream = out.add_stream("mpeg4", rate=10)
        stream.width, stream.height, stream.pix_fmt = 64, 48, "yuv420p"
        stream.bit_rate = 2_000_000
        for i in range(20):
            image = np.zeros((48, 64, 3), dtype=np.uint8)
            image[12:28, 4 + i : 20 + i] = (255, 0, 0)
            out.mux(stream.encode(av.VideoFrame.from_ndarray(image, format="rgb24")))
        out.mux(stream.encode())
    return path


def test_analysis_runs_the_detectors_locally_then_blur_is_applied(
    client: TestClient,
    storage: Storage,
    red_square_clip: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VIBE_BACKEND", "local")
    monkeypatch.setenv("VIBE_VISION_DETECTORS", "stub:color=red,label=face")
    project_id = upload(client, red_square_clip)["project_id"]
    assert ask(client, project_id, "blur faces")["status"] == "not_applied"

    response = client.post(f"/api/projects/{project_id}/analysis")

    assert response.status_code == 200
    assert response.json() == {"analysed": True, "tracks": 1}
    sha = storage.open_project(project_id).info.video.sha256
    assert default_tracks_key(storage, sha) is not None  # a later CLI run won't make it ambiguous
    assert projects._busy == set()
    reply = ask(client, project_id, "blur faces")
    assert reply["status"] == "applied", reply
    assert get(client, project_id, "state")["masks"]
    # The stub backend now replays it: no detector runs a second time.
    monkeypatch.setenv("VIBE_BACKEND", "stub")
    assert client.post(f"/api/projects/{project_id}/analysis").json() == response.json()


def test_an_analysis_that_cant_be_trusted_is_503_everywhere_it_matters(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    sha = storage.open_project(project_id).info.video.sha256
    for key in ("k-aaaa1111", "k-bbbb2222"):  # two track sets and no default
        save_tracks(storage, sha, key, [face()])
    base = f"/api/projects/{project_id}"

    responses = [client.get(f"{base}/tracks"), client.post(f"{base}/exports")]
    # Analyse doesn't guess between them: it runs the app's own detectors, which the stub
    # backend can't, so it says that instead.
    analyse = client.post(f"{base}/analysis")

    assert [r.status_code for r in responses] == [503] * 2
    assert {r.json()["detail"] for r in responses} == {projects._BAD_ANALYSIS}
    assert (analyse.status_code, analyse.json()["detail"]) == (503, projects._NO_ANALYSIS)
    assert get(client, project_id, "")["analysed"] is False
    blur = ask(client, project_id, "blur faces")
    assert blur["status"] == "not_applied" and "analysis can't be used" in blur["reply"]
    assert ask(client, project_id, "mute the audio")["status"] == "applied"


# --- POST /api/projects/{id}/exports, GET .../exports/{name} --------------------------------


def export(client: TestClient, project_id: str) -> dict:
    response = client.post(f"/api/projects/{project_id}/exports")
    assert response.status_code == 200, response.text
    return response.json()


def test_export_with_a_mute_and_a_cut_is_a_playable_mp4_of_the_right_length(
    client: TestClient, storage: Storage, long_clip: Path, tmp_path: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    ask(client, project_id, "mute the first 5 seconds")
    ask(client, project_id, "cut 0:06 to 0:08")

    made = export(client, project_id)

    assert re.fullmatch(r"export_[0-9a-f]{12}\.mp4", made["name"])
    assert made["url"] == f"/api/projects/{project_id}/exports/{made['name']}"
    assert made["duration"] == pytest.approx(8.0, abs=0.05)
    assert made["issues"] == []
    assert [p.name for p in storage.open_project(project_id).exports_dir.iterdir()] == [
        made["name"]
    ]

    response = client.get(made["url"])
    assert response.status_code == 200
    assert response.headers["content-type"] == "video/mp4"
    downloaded = tmp_path / "downloaded.mp4"
    downloaded.write_bytes(response.content)
    info = probe(downloaded)
    assert info.duration == pytest.approx(8.0, abs=0.15)
    assert (info.codec, info.width, info.height) == ("h264", 32, 32)
    assert info.frame_count == (LONG_SECONDS - 2) * FPS
    assert info.audio is not None and info.audio.codec == "aac"
    samples, rate = extract_audio(downloaded)
    assert np.abs(samples[: 4 * rate]).max() < 0.01  # the muted start is silent
    assert np.abs(samples[6 * rate : 7 * rate]).max() > 0.1  # the tone is back after it


def test_each_export_is_a_new_file_and_supports_range(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    ask(client, project_id, "keep 0:01 to 0:02")

    first, second = export(client, project_id), export(client, project_id)

    assert first["name"] != second["name"]
    assert first["duration"] == second["duration"] == pytest.approx(1.0, abs=0.05)
    assert len(list(storage.open_project(project_id).exports_dir.iterdir())) == 2
    part = client.get(first["url"], headers={"Range": "bytes=0-9"})
    assert (part.status_code, len(part.content)) == (206, 10)


def test_export_masks_with_the_cached_tracks_and_reports_what_it_had_to_guess(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    track_id = analysed(storage, project_id)  # one keyframe at 0 s: lost for the rest
    # A whole-clip mask (as "everyone except ..." writes): past its track, the box is held.
    # "blur faces" follows the track instead, so it ends with it and holds nothing.
    storage.open_project(project_id).append(
        AddMask(
            request_id="r_whole",
            source="agent",
            targets=[track_id],
            effect=Effect(type="blur"),
        )
    )
    ask(client, project_id, "keep 0:00 to 0:02")

    made = export(client, project_id)

    assert made["issues"] == [
        f"{track_id}: lost, so its nearest known box stays masked (0:00.6–0:01.9)"
    ]


def test_export_spots_to_check_read_in_the_exported_file_s_time(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    """Bug 3: after a cut, a spot's times are where it is in the export, not in the source."""
    project_id = upload(client, long_clip)["project_id"]
    track_id = analysed(storage, project_id)  # one keyframe at 0 s: lost for the rest
    storage.open_project(project_id).append(
        AddMask(
            request_id="r_whole",
            source="agent",
            targets=[track_id],
            effect=Effect(type="blur"),
        )
    )
    ask(client, project_id, "keep 0:01 to 0:03")  # source 0:01 is 0:00 in the export

    made = export(client, project_id)

    assert made["issues"] == [
        f"{track_id}: lost, so its nearest known box stays masked (0:00–0:01.9)"
    ]


def test_export_with_denoise_is_a_playable_mp4_and_caches_the_noise_profile(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    assert ask(client, project_id, "reduce the noise")["status"] == "applied"
    sha256 = storage.open_project(project_id).info.video.sha256

    made = export(client, project_id)

    path = storage.open_project(project_id).exports_dir / made["name"]
    assert probe(path).audio is not None
    assert made["duration"] == pytest.approx(LONG_SECONDS, abs=0.2)
    assert list((storage.cache_dir / sha256 / "noise_profile").glob("*.json"))


def test_a_sound_request_writes_one_isolate_voice_filter_and_exports(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]

    reply = ask(client, project_id, "remove the finger tapping and the computer fans")

    assert reply["status"] == "applied"
    (span,) = get(client, project_id, "state")["audio_filters"]
    assert span["filter"] == "isolate_voice"
    assert (span["start"], span["end"]) == (0, None)
    made = export(client, project_id)
    path = storage.open_project(project_id).exports_dir / made["name"]
    assert probe(path).audio is not None
    assert made["duration"] == pytest.approx(LONG_SECONDS, abs=0.2)


def test_noise_then_voices_over_one_phrase_writes_only_isolate_voice(
    client: TestClient, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]

    reply = ask(
        client,
        project_id,
        "reduce the noise for the first half and isolate the voices for the first half",
    )

    assert reply["status"] == "applied"
    (span,) = get(client, project_id, "state")["audio_filters"]
    assert span["filter"] == "isolate_voice"
    assert span["start"] == 0
    assert span["end"] == pytest.approx(LONG_SECONDS / 2, abs=0.1)


@pytest.mark.parametrize("backend", ["local", "remote"])
def test_isolate_voice_export_works_on_a_real_model_server(
    client: TestClient,
    storage: Storage,
    long_clip: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend: str,
) -> None:
    # D-039: was a 422 on local / remote, found in the first real-model demo run.
    project_id = upload(client, long_clip)["project_id"]
    assert ask(client, project_id, "keep only the voices")["status"] == "applied"
    monkeypatch.setenv("VIBE_BACKEND", backend)

    response = client.post(f"/api/projects/{project_id}/exports")

    assert response.status_code == 200, response.text
    assert len(list(storage.open_project(project_id).exports_dir.glob("*.mp4"))) == 1


def standing_rule(category: str = "face") -> AddRule:
    rule = Rule(rule_id="rule_1", category=category, effect=Effect(type="blur"))
    return AddRule(request_id="r_rule", source="agent", rule=rule)


def test_export_of_a_standing_rule_on_an_unanalysed_video_is_422_and_writes_nothing(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    storage.open_project(project_id).append(standing_rule())

    response = client.post(f"/api/projects/{project_id}/exports")

    assert response.status_code == 422
    assert response.json()["detail"].startswith("can't export this timeline: ")
    assert "hasn't been analysed" in response.json()["detail"]
    assert list(storage.open_project(project_id).exports_dir.iterdir()) == []
    assert projects._busy == set()


def test_export_of_a_standing_rule_on_an_analysed_video_renders(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    analysed(storage, project_id)
    storage.open_project(project_id).append(standing_rule("face"))

    made = export(client, project_id)

    assert (storage.open_project(project_id).exports_dir / made["name"]).exists()


@pytest.mark.parametrize(
    ("requests", "reason"),
    [
        # The first cut leaves the second half; the rest is written below, not asked for,
        # because the toolbox refuses a cut that would remove the whole video.
        (["cut the first half"], "nothing to render"),
    ],
)
def test_export_the_renderer_refuses_is_422_with_the_reason_and_no_file(
    client: TestClient, storage: Storage, long_clip: Path, requests: list[str], reason: str
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    for text in requests:
        assert ask(client, project_id, text)["status"] == "applied"
    storage.open_project(project_id).append(
        Cut(request_id="r_rest", source="agent", time_range=TimeRange(start=5))
    )

    response = client.post(f"/api/projects/{project_id}/exports")

    assert response.status_code == 422
    assert response.json()["detail"].startswith("can't export this timeline: ")
    assert reason in response.json()["detail"]
    assert list(storage.open_project(project_id).exports_dir.iterdir()) == []
    assert projects._busy == set()


@pytest.mark.parametrize("backend", ["local", "remote"])
def test_denoise_export_works_on_a_real_model_server(
    client: TestClient,
    storage: Storage,
    long_clip: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend: str,
) -> None:
    # D-039: was a 422 on local / remote, found in the first real-model demo run.
    project_id = upload(client, long_clip)["project_id"]
    assert ask(client, project_id, "reduce the noise")["status"] == "applied"
    monkeypatch.setenv("VIBE_BACKEND", backend)

    response = client.post(f"/api/projects/{project_id}/exports")

    assert response.status_code == 200, response.text
    assert len(list(storage.open_project(project_id).exports_dir.glob("*.mp4"))) == 1


def test_a_render_that_breaks_is_a_500_with_a_fixed_message(
    client: TestClient, long_clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id = upload(client, long_clip)["project_id"]

    def fail(*args: object, **kwargs: object) -> None:
        raise projects.RenderError("encoding /srv/data/projects/x/exports/.tmp.mp4 failed")

    monkeypatch.setattr(projects, "export", fail)
    response = client.post(f"/api/projects/{project_id}/exports")

    assert response.status_code == 500
    assert response.json() == {"detail": "couldn't render this project"}


@pytest.mark.parametrize(
    "name",
    [
        # Percent-encoded, so the client sends them as they are instead of resolving the dots.
        "%2e%2e",
        "..%2Fproject.json",
        "%2e%2e%2ftimeline.jsonl",
        "..%5Ctimeline.jsonl",
        "project.json",
        "export_0123456789ab.mp4%2F..%2F..%2Fproject.json",
        "export_0123456789ab.mp4%00.json",
        "export_0123456789ab.mp4%0A",
        "EXPORT_0123456789AB.MP4",
        "export_0123456789ab.mov",
        "export_0123456789ab.mp4",  # a valid name, but no such file
    ],
)
def test_export_names_cant_reach_other_files(
    client: TestClient, storage: Storage, long_clip: Path, name: str
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    project = storage.open_project(project_id)
    ask(client, project_id, "mute the audio")
    export(client, project_id)
    (project.exports_dir / "notes.txt").write_text("private")  # not something we made

    response = client.get(f"/api/projects/{project_id}/exports/{name}")

    assert response.status_code == 404
    assert "schema_version" not in response.text and project_id not in response.text
    assert client.get(f"/api/projects/{project_id}/exports/notes.txt").status_code == 404


@pytest.mark.parametrize(
    "name",
    [
        "..",
        "../project.json",
        "..\\timeline.jsonl",
        "/etc/passwd",
        "notes.txt",
        "",
        "x/../y.mp4",
        "export_0123456789ab.mp4\n",
    ],
)
def test_the_export_handler_itself_refuses_names_it_didnt_make(
    client: TestClient, storage: Storage, long_clip: Path, name: str
) -> None:
    # Whatever a client or a proxy does to the URL, the handler checks the name it is given.
    project_id = upload(client, long_clip)["project_id"]
    (storage.open_project(project_id).exports_dir / "notes.txt").write_text("private")

    with pytest.raises(projects.HTTPException) as refused:
        projects.get_export(project_id, name, storage)

    assert (refused.value.status_code, refused.value.detail) == (404, "no such export")


# --- POST /api/projects/{id}/transcript (F-31) ----------------------------------------------

HOLA = Transcript(
    model="test",
    language="es",
    segments=[
        Segment(
            start=0.2,
            end=0.6,
            text="Hola",
            words=[Word(start=0.2, end=0.6, text="Hola", probability=0.9)],
        )
    ],
)


def cache_transcript(storage: Storage, project_id: str, transcript: Transcript = HOLA) -> None:
    """Put a transcript in the analysis cache, as if the project's video had been transcribed."""
    video = storage.open_project(project_id).info.video
    path = storage.cache_path(video.sha256, "transcript", TranscriptAnalysis().key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(transcript.model_dump_json(), encoding="utf-8")


def test_transcript_comes_from_the_cache(client: TestClient, storage: Storage, clip: Path) -> None:
    project_id = upload(client, clip)["project_id"]
    cache_transcript(storage, project_id)

    response = client.post(f"/api/projects/{project_id}/transcript")

    assert response.status_code == 200
    assert Transcript.model_validate(response.json()) == HOLA


def test_stub_without_a_cached_transcript_is_503(
    client: TestClient, clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_BACKEND", "stub")
    project_id = upload(client, clip)["project_id"]

    response = client.post(f"/api/projects/{project_id}/transcript")

    assert response.status_code == 503
    assert projects._busy == set()


def test_a_video_without_audio_is_400(
    client: TestClient, clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_BACKEND", "local")  # the test clip has no audio track
    project_id = upload(client, clip)["project_id"]

    response = client.post(f"/api/projects/{project_id}/transcript")

    assert response.status_code == 400
    assert response.json()["detail"] == "this video has no audio"
    assert projects._busy == set()


def test_transcribing_a_busy_project_is_409(
    client: TestClient, storage: Storage, clip: Path
) -> None:
    project_id = upload(client, clip)["project_id"]
    cache_transcript(storage, project_id)
    with projects._one_request_at_a_time(project_id):  # a chat request is in flight
        response = client.post(f"/api/projects/{project_id}/transcript")
    assert response.status_code == 409
    # Free again once that request is done.
    assert client.post(f"/api/projects/{project_id}/transcript").status_code == 200
    assert projects._busy == set()


@pytest.mark.parametrize("content", ["{not json", '{"old": "format"}'])
def test_an_unreadable_cached_transcript_is_503_and_the_log_names_it(
    client: TestClient,
    storage: Storage,
    clip: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    content: str,
) -> None:
    monkeypatch.setenv("VIBE_BACKEND", "local")  # still not replaced: F-08 never does that
    project_id = upload(client, clip)["project_id"]
    video = storage.open_project(project_id).info.video
    path = storage.cache_path(video.sha256, "transcript", TranscriptAnalysis().key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)

    response = client.post(f"/api/projects/{project_id}/transcript")

    assert response.status_code == 503
    assert path.name in caplog.text and "delete it" in caplog.text
    assert path.read_text() == content
    assert projects._busy == set()


def test_unreadable_audio_is_a_logged_500(
    client: TestClient, clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_frames(*_: object, **__: object) -> None:
        raise ValueError("need at least one array to concatenate")

    monkeypatch.setattr(projects, "project_transcript", no_frames)
    project_id = upload(client, clip)["project_id"]

    response = client.post(f"/api/projects/{project_id}/transcript")

    assert response.status_code == 500
    assert response.json()["detail"] == "couldn't read the video's audio"
    assert projects._busy == set()


def test_transcript_of_an_unknown_project_is_404(client: TestClient) -> None:
    assert client.post("/api/projects/prj_nope/transcript").status_code == 404


# --- Requests that use the transcript (F-21 through the executor) -----------------------------


def test_a_request_by_what_is_said_uses_the_cached_transcript(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    cache_transcript(storage, project_id)

    reply = ask(client, project_id, "mute where he says hola")

    assert reply["status"] == "applied"
    assert [s["tool"] for s in reply["steps"]] == ["find_speech", "mute"]
    [mute] = get(client, project_id, "state")["mutes"]
    assert mute["start"] <= 0.2 and mute["end"] >= 0.6  # the word, padded


def test_a_request_by_topic_cuts_every_stretch_the_stub_finds(
    client: TestClient, storage: Storage, long_clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_BACKEND", "stub")  # the keyword judge: no model, no network
    project_id = upload(client, long_clip)["project_id"]
    segments = [
        (0.0, 2.0, "Hi."),
        (2.0, 4.0, "Nice weather."),
        (4.0, 6.0, "Bye."),
        (6.0, 8.0, "Weather!"),
    ]
    cache_transcript(
        storage,
        project_id,
        Transcript(
            model="test",
            language="en",
            segments=[Segment(start=s, end=e, text=t, words=[]) for s, e, t in segments],
        ),
    )

    reply = ask(client, project_id, "cut where she talks about the weather")

    assert reply["status"] == "applied", reply
    assert [s["tool"] for s in reply["steps"]] == ["find_topic", "cut_ranges"]
    assert "Cut 2 parts about the weather (0:02–0:04, 0:06–0:08)." in reply["reply"]
    cuts = get(client, project_id, "state")["cuts"]
    assert [(c["start"], c["end"]) for c in cuts] == [(2.0, 4.0), (6.0, 8.0)]


def test_a_request_by_what_is_said_needs_a_transcript(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    before = log_bytes(storage, project_id)

    reply = ask(client, project_id, "mute where he says hola")

    assert reply["status"] == "not_applied"
    assert "no transcript yet" in reply["reply"]
    assert log_bytes(storage, project_id) == before


def test_analysis_after_a_model_comparison_runs_the_apps_detectors_and_makes_them_default(
    client: TestClient,
    storage: Storage,
    red_square_clip: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VIBE_BACKEND", "local")
    monkeypatch.setenv("VIBE_VISION_DETECTORS", "stub:color=red,label=face")
    project_id = upload(client, red_square_clip)["project_id"]
    sha = storage.open_project(project_id).info.video.sha256
    for key in ("k-aaaa1111", "k-bbbb2222"):  # a bake-off left two sets and no default
        save_tracks(storage, sha, key, [face()])

    response = client.post(f"/api/projects/{project_id}/analysis")

    assert response.status_code == 200
    assert response.json() == {"analysed": True, "tracks": 1}
    assert default_tracks_key(storage, sha) not in (None, "k-aaaa1111", "k-bbbb2222")
    assert get(client, project_id, "tracks")["analysed"] is True


def test_changed_vision_settings_mark_the_analysis_outdated_until_it_runs_again(
    client: TestClient,
    storage: Storage,
    red_square_clip: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VIBE_BACKEND", "local")
    monkeypatch.setenv("VIBE_VISION_DETECTORS", "stub:color=red,label=face")
    project_id = upload(client, red_square_clip)["project_id"]
    sha = storage.open_project(project_id).info.video.sha256
    assert client.post(f"/api/projects/{project_id}/analysis").status_code == 200
    first = default_tracks_key(storage, sha)
    assert get(client, project_id, "tracks")["outdated"] is False

    saved = client.put("/api/settings", json={"vision": {"uncertain_below": 0.9}})
    assert saved.status_code == 200, saved.text

    # The old boxes stay in use until the video is analysed again.
    tracks = get(client, project_id, "tracks")
    assert (tracks["analysed"], tracks["outdated"]) == (True, True)
    assert default_tracks_key(storage, sha) == first
    assert client.post(f"/api/projects/{project_id}/analysis").status_code == 200
    second = default_tracks_key(storage, sha)
    assert second not in (None, first)
    assert get(client, project_id, "tracks")["outdated"] is False

    # Back to the defaults: the stub backend can replay the first set, so it's offered again.
    monkeypatch.setenv("VIBE_BACKEND", "stub")
    client.put("/api/settings", json={"vision": {}})
    assert get(client, project_id, "tracks")["outdated"] is True
    assert client.post(f"/api/projects/{project_id}/analysis").status_code == 200
    assert default_tracks_key(storage, sha) == first
    assert projects._busy == set()


def test_on_the_stub_backend_a_set_it_cant_make_is_not_outdated(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    analysed(storage, project_id)
    client.put("/api/settings", json={"vision": {"min_conf": 0.2}})

    tracks = get(client, project_id, "tracks")

    # Stub only replays the cache: offering to analyse again would only end in a 503.
    assert (tracks["analysed"], tracks["outdated"]) == (True, False)


# --- POST /api/projects/{id}/masks/remove (F-42) -------------------------------------------


def test_removing_a_mask_by_hand_unmasks_it_and_undo_brings_it_back(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    track_id = analysed(storage, project_id)
    assert ask(client, project_id, "blur faces")["status"] == "applied"
    assert track_id in get(client, project_id, "state")["masks"]
    base = f"/api/projects/{project_id}"

    response = client.post(f"{base}/masks/remove", json={"targets": [track_id]})

    assert response.status_code == 200
    history = response.json()
    assert history["requests"][-1]["source"] == "user"
    assert history["requests"][-1]["kinds"] == ["remove_mask"]
    assert get(client, project_id, "state")["masks"].get(track_id, []) == []
    assert client.post(f"{base}/undo").status_code == 200
    assert get(client, project_id, "state")["masks"][track_id]
    assert projects._busy == set()


def test_removing_a_mask_that_isnt_there_is_400_and_writes_nothing(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    track_id = analysed(storage, project_id)
    before = log_bytes(storage, project_id)

    response = client.post(f"/api/projects/{project_id}/masks/remove", json={"targets": [track_id]})

    assert response.status_code == 400
    assert "isn't masked" in response.json()["detail"]
    assert log_bytes(storage, project_id) == before


def test_removing_masks_needs_at_least_one_target(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    response = client.post(f"/api/projects/{project_id}/masks/remove", json={"targets": []})
    assert response.status_code == 422


# --- POST /api/projects/{id}/trim: the timeline's trim handles -----------------------------


def test_trim_keeps_only_the_range_as_one_hand_edit_that_undo_takes_back(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    base = f"/api/projects/{project_id}"

    response = client.post(f"{base}/trim", json={"start": 2, "end": 6})

    assert response.status_code == 200
    cuts = client.get(f"{base}/state").json()["cuts"]
    # Everything before 2 s and from 6 s on is cut: two cuts, written as one request.
    assert [c["start"] for c in cuts] == [0, 6] and cuts[0]["end"] == 2
    (request,) = response.json()["requests"]
    assert request["source"] == "user" and request["kinds"] == ["cut", "cut"]
    assert response.json()["can_undo"] is True

    client.post(f"{base}/undo")
    assert client.get(f"{base}/state").json()["cuts"] == []


def test_trimmed_export_is_as_long_as_the_kept_range(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    assert (
        client.post(f"/api/projects/{project_id}/trim", json={"start": 2, "end": 6}).status_code
        == 200
    )

    made = export(client, project_id)

    assert made["duration"] == pytest.approx(4, abs=0.15)


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"start": 5, "end": 5}, 400),  # empty
        ({"start": 6, "end": 2}, 400),  # backwards
        ({"start": 2, "end": 60}, 400),  # past the end
        ({"start": -1, "end": 2}, 422),  # not a time
    ],
)
def test_a_trim_the_toolbox_refuses_writes_nothing(
    client: TestClient, storage: Storage, long_clip: Path, body: dict, status: int
) -> None:
    project_id = upload(client, long_clip)["project_id"]

    response = client.post(f"/api/projects/{project_id}/trim", json=body)

    assert response.status_code == status
    assert client.get(f"/api/projects/{project_id}/state").json()["cuts"] == []
    assert projects._busy == set()


# --- A chat request's times are what the user sees: earlier cuts are taken out -------------


def trimmed_project(client: TestClient, clip: Path) -> str:
    """A project of the 10 s clip, trimmed to keep 0:03-0:09 (6 s on screen)."""
    project_id = upload(client, clip)["project_id"]
    trim = client.post(f"/api/projects/{project_id}/trim", json={"start": 3, "end": 9})
    assert trim.status_code == 200
    return project_id


def mutes(client: TestClient, project_id: str) -> list[tuple[float, float | None]]:
    state = client.get(f"/api/projects/{project_id}/state").json()
    return [(m["start"], m["end"]) for m in state["mutes"]]


def test_after_a_trim_the_first_seconds_are_the_first_ones_on_screen(
    client: TestClient, long_clip: Path
) -> None:
    project_id = trimmed_project(client, long_clip)

    reply = ask(client, project_id, "mute the first 5 seconds")

    assert reply["status"] == "applied"
    assert mutes(client, project_id) == [(3, 8)]  # source time, 3 s in
    assert "0:00–0:05" in reply["reply"]  # the reply speaks the user's times


def test_after_a_trim_a_written_range_is_read_on_screen_too(
    client: TestClient, long_clip: Path
) -> None:
    project_id = trimmed_project(client, long_clip)

    assert ask(client, project_id, "mute 0:01 to 0:02")["status"] == "applied"

    assert mutes(client, project_id) == [(4, 5)]


def test_a_range_to_the_end_of_what_is_on_screen_runs_to_the_end(
    client: TestClient, long_clip: Path
) -> None:
    project_id = trimmed_project(client, long_clip)

    assert ask(client, project_id, "mute 0:04 to 0:06")["status"] == "applied"

    assert mutes(client, project_id) == [(7, None)]


def test_halves_are_halves_of_what_is_left(client: TestClient, long_clip: Path) -> None:
    project_id = upload(client, long_clip)["project_id"]
    ask(client, project_id, "cut the first half")  # 5 s left

    assert ask(client, project_id, "cut the second half")["status"] == "applied"

    made = export(client, project_id)
    assert made["duration"] == pytest.approx(2.5, abs=0.15)


def test_a_time_past_the_end_of_what_is_on_screen_is_refused(
    client: TestClient, long_clip: Path
) -> None:
    project_id = trimmed_project(client, long_clip)  # 6 s on screen

    reply = ask(client, project_id, "mute 0:07 to 0:08")

    assert reply["status"] == "not_applied"
    assert mutes(client, project_id) == []


def test_hand_edits_stay_in_source_time(client: TestClient, long_clip: Path) -> None:
    project_id = trimmed_project(client, long_clip)
    base = f"/api/projects/{project_id}"

    # The trim handles send source times: 4-8 of the original, inside what was kept.
    assert client.post(f"{base}/trim", json={"start": 4, "end": 8}).status_code == 200

    cuts = client.get(f"{base}/state").json()["cuts"]
    # Kept 4-8 of the original as sent; read on screen it would have been 7-..., not this.
    assert [(c["start"], c["end"]) for c in cuts][-2:] == [(0, 4), (8, None)]


# --- exports with a speaker mute (F-32) ------------------------------------------------------

DIARIZATION_FIXTURE = Path(__file__).parent / "modules" / "diarization_two_speakers.json"
"""S1 0.5-4.0, S2 3.5-6.0, S1 6.5-8.0, S2 8.0-9.5: fits the 10 s ``long_clip``."""


def _mute_speaker_2(storage: Storage, project_id: str) -> None:
    from vibe.modules.diarize import Diarization

    diarization = Diarization.model_validate_json(DIARIZATION_FIXTURE.read_bytes())
    project = storage.open_project(project_id)
    ctx = ToolContext(request_id="r_1", source="user", log=project, diarization=diarization)
    call_tool("mute", {"speaker": "S2"}, ctx)


def test_export_with_a_speaker_mute_silences_their_turns_from_the_cached_diarization(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    from vibe.modules import write_json
    from vibe.modules.diarize import KIND

    project_id = upload(client, long_clip)["project_id"]
    sha256 = storage.open_project(project_id).info.video.sha256
    write_json(
        storage, sha256, KIND, "fixture-00000000", json.loads(DIARIZATION_FIXTURE.read_text())
    )
    _mute_speaker_2(storage, project_id)

    made = export(client, project_id)

    samples, rate = extract_audio(storage.open_project(project_id).exports_dir / made["name"])

    def level(start: float, end: float) -> float:
        return float(np.abs(samples[round(start * rate) : round(end * rate)]).max())

    # AAC smears a few ms at each edge, so look inside each stretch.
    assert level(3.6, 5.9) < 0.01 and level(8.1, 9.4) < 0.01  # S2's turns are silent
    assert level(1.0, 3.4) > 0.1 and level(6.6, 7.9) > 0.1  # S1 alone still sounds
    # S1 talks over S2 at 3.5-4.0, so S1 went quiet there too: the reply says so.
    also = [i for i in made["issues"] if "also silenced" in i]
    assert len(also) == 1 and "0:03.5" in also[0] and "0:04" in also[0]


def _cache_fixture_diarization(storage: Storage, project_id: str) -> None:
    from vibe.modules import write_json
    from vibe.modules.diarize import KIND

    sha256 = storage.open_project(project_id).info.video.sha256
    write_json(
        storage, sha256, KIND, "fixture-00000000", json.loads(DIARIZATION_FIXTURE.read_text())
    )


def test_speakers_are_the_cached_diarization(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    _cache_fixture_diarization(storage, project_id)

    response = client.get(f"/api/projects/{project_id}/speakers")

    assert response.status_code == 200
    body = response.json()
    assert body["speakers"] == ["S1", "S2"]
    assert [(t["start"], t["end"], t["speaker"]) for t in body["turns"]][:2] == [
        (0.5, 4.0, "S1"),
        (3.5, 6.0, "S2"),
    ]


def test_speakers_of_a_video_never_diarized_is_404(client: TestClient, long_clip: Path) -> None:
    project_id = upload(client, long_clip)["project_id"]

    response = client.get(f"/api/projects/{project_id}/speakers")

    assert response.status_code == 404
    assert "no speaker turns" in response.json()["detail"]


def test_speakers_with_two_cached_diarizations_is_503(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    from vibe.modules import write_json
    from vibe.modules.diarize import KIND

    project_id = upload(client, long_clip)["project_id"]
    _cache_fixture_diarization(storage, project_id)
    sha256 = storage.open_project(project_id).info.video.sha256
    write_json(
        storage, sha256, KIND, "fixture-11111111", json.loads(DIARIZATION_FIXTURE.read_text())
    )

    response = client.get(f"/api/projects/{project_id}/speakers")

    # Speaker ids from two runs can't be mixed: unreadable, never one picked at random.
    assert response.status_code == 503


def test_export_with_a_speaker_mute_and_no_diarization_is_422(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    project_id = upload(client, long_clip)["project_id"]
    _mute_speaker_2(storage, project_id)

    response = client.post(f"/api/projects/{project_id}/exports")

    assert response.status_code == 422
    assert "no speaker turns" in response.json()["detail"]
    assert list(storage.open_project(project_id).exports_dir.iterdir()) == []


def test_mute_speaker_2_from_chat_to_export(
    client: TestClient, storage: Storage, long_clip: Path
) -> None:
    """F-32 end to end on the stub backend: the cached diarization, the chat, the op, the
    export, and every way it asks or refuses instead of muting the wrong voice."""
    project_id = upload(client, long_clip)["project_id"]
    base = f"/api/projects/{project_id}"

    def say(text: str) -> dict:
        response = client.post(f"{base}/requests", json={"text": text})
        assert response.status_code == 200, response.text
        return response.json()

    # Never diarized: refused, and nothing is muted (not everyone, not a guess).
    reply = say("mute speaker 2")
    assert reply["status"] != "applied" and "no speaker turns" in reply["reply"]
    assert client.get(f"{base}/state").json()["mutes"] == []

    _cache_fixture_diarization(storage, project_id)

    # A description is asked about: who is who isn't known.
    reply = say("mute the man")
    assert reply["status"] == "clarify" and "speaker 2" in reply["reply"]
    reply = say("mute speaker 3")  # not in the video
    assert reply["status"] != "applied" and "S1, S2" in reply["reply"]
    assert client.get(f"{base}/state").json()["mutes"] == []

    reply = say("mute speaker 2")
    assert reply["status"] == "applied" and "speaker 2" in reply["reply"]
    mutes = client.get(f"{base}/state").json()["mutes"]
    assert [(m["start"], m["end"], m["speaker"]) for m in mutes] == [(0, None, "S2")]

    made = export(client, project_id)
    samples, rate = extract_audio(storage.open_project(project_id).exports_dir / made["name"])

    def level(start: float, end: float) -> float:
        return float(np.abs(samples[round(start * rate) : round(end * rate)]).max())

    assert level(4.1, 5.9) < 0.01 and level(8.1, 9.4) < 0.01  # speaker 2 is silent
    assert level(1.0, 3.4) > 0.1 and level(6.6, 7.9) > 0.1  # speaker 1 still sounds
    assert any("also silenced" in i for i in made["issues"])


# --- VIBE_TRANSCRIBE_BACKEND: transcripts on another backend than the rest ------------------


def test_transcripts_can_run_here_while_the_rest_goes_remote(
    client: TestClient, long_clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The judge goes to a remote GPU; Whisper runs on this machine.
    monkeypatch.setenv("VIBE_BACKEND", "remote")
    monkeypatch.delenv("VIBE_REMOTE_URL", raising=False)
    monkeypatch.setenv("VIBE_TRANSCRIBE_BACKEND", "local")
    ran: list[Path] = []

    def whisper(self: TranscriptAnalysis, video: Path) -> dict:
        ran.append(video)
        return {"model": self.settings["model"], "language": "en", "segments": []}

    monkeypatch.setattr(TranscriptAnalysis, "compute", whisper)
    project_id = upload(client, long_clip)["project_id"]

    response = client.post(f"/api/projects/{project_id}/transcript")

    assert response.status_code == 200
    assert response.json()["language"] == "en"
    assert len(ran) == 1


def test_without_the_override_transcripts_follow_vibe_backend(
    client: TestClient, long_clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_BACKEND", "remote")
    monkeypatch.delenv("VIBE_REMOTE_URL", raising=False)
    monkeypatch.delenv("VIBE_TRANSCRIBE_BACKEND", raising=False)
    project_id = upload(client, long_clip)["project_id"]

    # Remote with no model server configured: transcripts aren't available, as before.
    assert client.post(f"/api/projects/{project_id}/transcript").status_code == 503


# --- PATCH / DELETE /api/projects/{id} --------------------------------------------------------


def test_rename_a_project(client: TestClient, clip: Path) -> None:
    info = upload(client, clip)
    response = client.patch(f"/api/projects/{info['project_id']}", json={"name": " Night walk "})
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Night walk"
    listed = client.get("/api/projects").json()
    assert [p["name"] for p in listed] == ["Night walk"]


def test_rename_to_blank_is_400_or_422(client: TestClient, clip: Path) -> None:
    url = f"/api/projects/{upload(client, clip)['project_id']}"
    assert client.patch(url, json={"name": "  "}).status_code == 400
    assert client.patch(url, json={"name": ""}).status_code == 422


def test_rename_or_delete_a_missing_project_is_404(client: TestClient) -> None:
    assert client.patch("/api/projects/prj_nope", json={"name": "x"}).status_code == 404
    assert client.delete("/api/projects/prj_nope").status_code == 404


def test_delete_a_project(client: TestClient, clip: Path) -> None:
    gone = upload(client, clip)
    kept = upload(client, clip)
    assert client.delete(f"/api/projects/{gone['project_id']}").status_code == 204
    assert [p["project_id"] for p in client.get("/api/projects").json()] == [kept["project_id"]]
    assert client.get(f"/api/projects/{gone['project_id']}").status_code == 404
    # The other project's video is shared by hash and still plays.
    assert client.get(f"/api/projects/{kept['project_id']}/video").status_code == 200


def test_a_busy_project_cant_be_deleted(client: TestClient, clip: Path) -> None:
    info = upload(client, clip)
    with projects._one_request_at_a_time(info["project_id"]):
        assert client.delete(f"/api/projects/{info['project_id']}").status_code == 409
    assert client.get(f"/api/projects/{info['project_id']}").status_code == 200


# --- Exports hide masked people by shape when a segmenter is set (F-15) ---------------------


def test_export_segments_only_the_masked_tracks_and_caches_their_masks(
    client: TestClient, storage: Storage, long_clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_SEGMENTER", "stub")
    project_id = upload(client, long_clip)["project_id"]
    analysed(storage, project_id)
    ask(client, project_id, "blur faces")
    sha = storage.open_project(project_id).info.video.sha256

    made = export(client, project_id)

    assert not any(issue.startswith("shapes unavailable") for issue in made["issues"])
    assert list((storage.cache_dir / sha / "masks").glob("*.json"))


@pytest.mark.parametrize("spec", ["no-such-segmenter", "stub:speed=fast"])
def test_a_segmenter_that_cant_run_means_boxes_and_says_so(
    client: TestClient,
    storage: Storage,
    long_clip: Path,
    monkeypatch: pytest.MonkeyPatch,
    spec: str,
) -> None:
    monkeypatch.setenv("VIBE_SEGMENTER", spec)
    project_id = upload(client, long_clip)["project_id"]
    analysed(storage, project_id)
    ask(client, project_id, "blur faces")

    made = export(client, project_id)

    assert made["issues"][0] == "shapes unavailable: masked targets were hidden by their boxes"
    assert projects._busy == set()


def test_without_a_segmenter_exports_use_boxes_and_cache_no_masks(
    client: TestClient, storage: Storage, long_clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VIBE_SEGMENTER", raising=False)
    project_id = upload(client, long_clip)["project_id"]
    analysed(storage, project_id)
    ask(client, project_id, "blur faces")
    sha = storage.open_project(project_id).info.video.sha256

    export(client, project_id)

    assert not (storage.cache_dir / sha / "masks").exists()


# --- The preview's shapes (F-15): GET reads the cache, POST segments first -------------------


def test_shapes_are_segmented_on_request_and_then_read_from_the_cache(
    client: TestClient, storage: Storage, long_clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_SEGMENTER", "stub")
    project_id = upload(client, long_clip)["project_id"]
    track_id = analysed(storage, project_id)
    ask(client, project_id, "blur faces")
    base = f"/api/projects/{project_id}/shapes"
    assert client.get(base).json() == {"shapes": {}}  # nothing segmented yet

    made = client.post(base)

    assert made.status_code == 200
    frames = made.json()["shapes"][track_id]
    assert frames and frames[0]["t"] == 0
    assert frames[0]["image"].startswith("data:image/png;base64,")
    assert client.get(base).json() == made.json()  # cached now


def test_shapes_without_a_segmenter_are_503_and_none_are_listed(
    client: TestClient, storage: Storage, long_clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VIBE_SEGMENTER", raising=False)
    project_id = upload(client, long_clip)["project_id"]
    analysed(storage, project_id)
    ask(client, project_id, "blur faces")
    base = f"/api/projects/{project_id}/shapes"

    assert client.post(base).status_code == 503
    assert client.get(base).json() == {"shapes": {}}


def test_shapes_of_a_target_no_longer_masked_are_not_listed(
    client: TestClient, storage: Storage, long_clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_SEGMENTER", "stub")
    project_id = upload(client, long_clip)["project_id"]
    analysed(storage, project_id)
    ask(client, project_id, "blur faces")
    base = f"/api/projects/{project_id}/shapes"
    assert client.post(base).json()["shapes"]

    client.post(f"/api/projects/{project_id}/undo")

    assert client.get(base).json() == {"shapes": {}}
