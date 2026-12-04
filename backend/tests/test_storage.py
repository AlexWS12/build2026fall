"""R-2: project storage. Uses a temporary data dir and small fake "video" files (bytes only)."""

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from vibe import config
from vibe.contract import AddMask, ApplyLook, ContractError, Effect, Keyframe, Track, Undo
from vibe.storage import ChatRecord, ClipRef, PendingPreview, Storage, StorageError


@pytest.fixture
def store(tmp_path: Path) -> Storage:
    return Storage(tmp_path / "data")


@pytest.fixture
def clip(tmp_path: Path) -> Path:
    path = tmp_path / "Street Walk.MP4"
    path.write_bytes(b"not really a video, but storage only cares about bytes")
    return path


def blur(rid: str, target: str = "trk_1") -> AddMask:
    return AddMask(request_id=rid, source="agent", targets=[target], effect=Effect(type="blur"))


def test_data_dir_defaults_to_repo_and_follows_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("VIBE_DATA_DIR", raising=False)
    assert config.data_dir().name == "data"
    assert (config.data_dir().parent / "backend").is_dir()  # the repo root
    monkeypatch.setenv("VIBE_DATA_DIR", str(tmp_path))
    assert config.data_dir() == tmp_path


# --- Videos -------------------------------------------------------------------------------


def test_videos_are_stored_once_by_content(store: Storage, clip: Path, tmp_path: Path) -> None:
    first = store.add_video(clip)
    copy = tmp_path / "copy.mp4"
    copy.write_bytes(clip.read_bytes())
    assert store.add_video(copy).sha256 == first.sha256
    assert len(list(store.videos_dir.iterdir())) == 1
    assert store.video_path(first).read_bytes() == clip.read_bytes()
    assert (first.ext, first.original_name) == (".mp4", "Street Walk.MP4")


def test_missing_video_is_an_error(store: Storage, tmp_path: Path) -> None:
    with pytest.raises(StorageError, match="no such video"):
        store.add_video(tmp_path / "nope.mp4")


# --- Projects -----------------------------------------------------------------------------


def test_create_and_reopen_a_project(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    assert project.info.name == "Street Walk"
    assert project.timeline_path.read_text(encoding="utf-8") == '{"schema_version": 2}\n'
    assert project.exports_dir.is_dir()

    again = store.open_project(project.id)
    assert again.info == project.info
    assert len(again.log()) == 0
    assert [p.project_id for p in store.list_projects()] == [project.id]


def test_two_projects_share_one_video(store: Storage, clip: Path) -> None:
    a, b = store.create_project(clip, "a"), store.create_project(clip, "b")
    assert a.id != b.id and a.info.video == b.info.video
    assert len(list(store.videos_dir.iterdir())) == 1


@pytest.mark.parametrize("bad", ["../etc", "a/b", "", "..", "prj_1/../../x"])
def test_project_ids_cannot_escape_the_folder(store: Storage, bad: str) -> None:
    with pytest.raises(StorageError, match="invalid project id"):
        store.open_project(bad)


def test_unknown_project_is_an_error(store: Storage) -> None:
    with pytest.raises(StorageError, match="no project"):
        store.open_project("prj_missing")


def test_unreadable_projects_are_skipped_when_listing(store: Storage, clip: Path) -> None:
    good = store.create_project(clip)
    broken = store.projects_dir / "prj_broken"
    broken.mkdir()
    (broken / "project.json").write_text("{not json", encoding="utf-8")
    assert [p.project_id for p in store.list_projects()] == [good.id]


# --- The op log on disk -------------------------------------------------------------------


def test_appended_ops_survive_reopening(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    project.append(blur("r_1"))
    project.append(Undo(request_id="r_2", source="user", undo_request_id="r_1"))
    reopened = store.open_project(project.id)
    assert len(reopened.log()) == 2
    assert reopened.state().masks == {}


def test_history_says_what_undo_and_redo_would_act_on(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    project.append(blur("r_1"))
    assert (project.history().can_undo, project.history().can_redo) == ("r_1", None)
    project.append(Undo(request_id="r_2", source="user", undo_request_id="r_1"))
    assert (project.history().can_undo, project.history().can_redo) == (None, "r_1")


def test_a_rejected_op_writes_nothing(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    project.append(blur("r_1"))
    before = project.timeline_path.read_bytes()
    with pytest.raises(ContractError):
        project.append(Undo(request_id="r_2", source="user", undo_request_id="r_9"))
    assert project.timeline_path.read_bytes() == before


def test_a_batch_of_ops_survives_reopening(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)

    project.append_many([blur("r_1", "trk_1"), blur("r_1", "trk_2")])

    reopened = store.open_project(project.id)
    assert len(reopened.log()) == 2
    assert set(reopened.state().masks) == {"trk_1", "trk_2"}


def test_a_batch_with_one_bad_op_writes_nothing(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    project.append(blur("r_1"))
    before = project.timeline_path.read_bytes()

    with pytest.raises(ContractError):
        project.append_many(
            [blur("r_2"), Undo(request_id="r_2", source="user", undo_request_id="r_9")]
        )

    assert project.timeline_path.read_bytes() == before


def test_a_batch_is_written_with_one_write(
    store: Storage, clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure part way can't leave the first op on disk without the second: there is
    only one write, so it lands or raises as a whole (short of a crash mid-write)."""
    project = store.create_project(clip)
    writes: list[str] = []
    real_open = Path.open

    def recording_open(self: Path, *args, **kwargs):
        f = real_open(self, *args, **kwargs)
        if self == project.timeline_path and args and args[0] == "a":
            real_write = f.write
            f.write = lambda text: (writes.append(text), real_write(text))[1]
        return f

    monkeypatch.setattr(Path, "open", recording_open)

    project.append_many([blur("r_1", "trk_1"), blur("r_1", "trk_2")])

    assert len(writes) == 1
    assert writes[0].count("\n") == 2


def test_an_incomplete_last_line_is_dropped(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    project.append(blur("r_1"))
    with project.timeline_path.open("a", encoding="utf-8") as f:
        f.write('{"kind": "add_mask", "op_id": "op_cut_off')  # crash mid-append
    assert len(project.log()) == 1
    assert set(project.state().masks) == {"trk_1"}


# --- Contract versions (D-035): projects made before schema_version 2 ----------------------

V1_HEADER = '{"schema_version": 1}\n'
SHA = "0d3c6a7ad11934c65f10e5e6624fa79d7dc32537928c31cc3811b43ee6f2faaf"


def old_project(store: Storage, clip: Path):
    """A project whose timeline was written by schema_version 1 code, with one edit in it."""
    project = store.create_project(clip)
    line = blur("r_1").model_dump_json(exclude_none=True)
    project.timeline_path.write_text(V1_HEADER + line + "\n", encoding="utf-8")
    return project


def a_look(request_id: str) -> ApplyLook:
    return ApplyLook(request_id=request_id, source="user", code_sha256=SHA, description="sepia")


def test_an_old_project_still_opens(store: Storage, clip: Path) -> None:
    project = old_project(store, clip)
    again = store.open_project(project.id)
    assert again.log().version == 1
    assert set(again.state().masks) == {"trk_1"}
    assert again.state().looks == []


def test_an_old_project_stays_version_1_until_it_gets_a_look(store: Storage, clip: Path) -> None:
    """So older code still opens it: only an op version 1 can't hold rewrites the header."""
    project = old_project(store, clip)

    project.append(blur("r_2", "trk_2"))
    text = project.timeline_path.read_text(encoding="utf-8")
    assert text.startswith(V1_HEADER) and text.count("\n") == 3

    project.append(a_look("r_3"))
    text = project.timeline_path.read_text(encoding="utf-8")
    assert text.splitlines()[0] == '{"schema_version": 2}'
    reopened = store.open_project(project.id)
    assert reopened.log().version == 2
    assert [op.kind for op in reopened.log()] == ["add_mask", "add_mask", "apply_look"]
    assert [s.request_id for s in reopened.state().looks] == ["r_3"]
    assert set(reopened.state().masks) == {"trk_1", "trk_2"}

    project.append(Undo(request_id="r_4", source="user", undo_request_id="r_3"))  # appended
    assert store.open_project(project.id).state().looks == []
    assert project.timeline_path.read_text(encoding="utf-8").startswith('{"schema_version": 2}')


def test_a_refused_look_leaves_an_old_timeline_as_it_was(store: Storage, clip: Path) -> None:
    project = old_project(store, clip)
    before = project.timeline_path.read_bytes()
    with pytest.raises(ContractError):
        project.append_many(
            [a_look("r_2"), Undo(request_id="r_2", source="user", undo_request_id="x")]
        )
    assert project.timeline_path.read_bytes() == before


def test_a_new_project_is_written_as_version_2(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    project.append(a_look("r_1"))
    assert project.timeline_path.read_text(encoding="utf-8").startswith('{"schema_version": 2}\n')
    assert store.open_project(project.id).state().looks[0].code_sha256 == SHA


def test_a_waiting_preview_from_before_looks_still_reads() -> None:
    old = waiting().model_dump(mode="json")
    old.pop("look_preview")
    assert PendingPreview.model_validate(old).look_preview is None


# --- User tracks --------------------------------------------------------------------------


def test_user_tracks_round_trip(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    assert project.user_tracks() == []
    track = Track(
        track_id="trk_user_1",
        label="face",
        source="user",
        keyframes=[Keyframe(t=1.0, box=(0.1, 0.1, 0.2, 0.2), conf=1.0, state="user")],
    )
    project.save_user_tracks([track])
    assert store.open_project(project.id).user_tracks() == [track]


# --- The chat -----------------------------------------------------------------------------


def said(rid: str, text: str = "mute the audio", status: str = "applied") -> ChatRecord:
    return ChatRecord(
        request_id=rid,
        text=text,
        status=status,
        reply="Muted the whole video.",
        steps=[{"step_id": "s1", "tool": "mute", "args": {}, "result": {}, "ok": True}],
        at=datetime(2026, 11, 14, 12, 0, tzinfo=UTC),
    )


def test_a_new_project_has_no_chat_and_no_chat_file(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    assert project.chat() == []
    assert not project.chat_path.exists()


def test_chat_records_survive_reopening_in_order(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    first, second = said("r_1"), said("r_2", "cut it", "clarify")

    project.append_chat(first)
    project.append_chat(second)

    assert store.open_project(project.id).chat() == [first, second]
    assert project.chat_path.read_text(encoding="utf-8").count("\n") == 2  # one line each


def test_chat_keeps_text_as_typed(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    record = said("r_1", "floute les visages \u00e9t\u00e9\nde 0:10 \u00e0 0:20")

    project.append_chat(record)

    assert project.chat() == [record]


def test_an_incomplete_chat_line_is_skipped_and_the_next_one_still_lands(
    store: Storage, clip: Path, caplog: pytest.LogCaptureFixture
) -> None:
    project = store.create_project(clip)
    project.append_chat(said("r_1"))
    with project.chat_path.open("a", encoding="utf-8") as f:
        f.write('{"request_id": "r_2", "text": "mu')  # a crash mid-append

    project.append_chat(said("r_3"))

    assert [r.request_id for r in project.chat()] == ["r_1", "r_3"]
    assert "skipped unreadable line 2" in caplog.text


def test_a_chat_record_with_an_unknown_status_is_refused() -> None:
    with pytest.raises(ValueError, match="status"):
        said("r_1", status="done")


# --- Analysis cache -----------------------------------------------------------------------


def test_cache_path_layout(store: Storage, clip: Path) -> None:
    ref = store.add_video(clip)
    path = store.cache_path(ref.sha256, "tracks", "yoloe-11s@1-3f9a1c")
    assert path == store.cache_dir / ref.sha256 / "tracks" / "yoloe-11s@1-3f9a1c.json"


@pytest.mark.parametrize(
    ("sha", "kind", "key"),
    [
        ("not-a-hash", "tracks", "k"),
        ("0" * 64, "../x", "k"),
        ("0" * 64, "tracks", "a/b"),
        ("0" * 64, "tracks", ".."),
    ],
)
def test_cache_path_rejects_unsafe_parts(store: Storage, sha: str, kind: str, key: str) -> None:
    with pytest.raises((StorageError, ValueError)):
        store.cache_path(sha, kind, key)


# --- A proposed edit waiting for a go-ahead (F-44) ---------------------------------------------


def waiting(request_id: str = "r_1") -> PendingPreview:
    return PendingPreview(
        request_id=request_id,
        text="cut 0:02 to 0:04",
        plan={"calls": [{"step_id": "s1", "tool": "cut_range", "args": {}}]},
        at=datetime(2026, 11, 21, 12, 0, tzinfo=UTC),
    )


def test_a_new_project_has_nothing_waiting(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    assert project.pending() is None
    assert not project.pending_path.exists()


def test_a_waiting_edit_survives_reopening_and_clearing_forgets_it(
    store: Storage, clip: Path
) -> None:
    project = store.create_project(clip)

    project.set_pending(waiting())

    assert store.open_project(project.id).pending() == waiting()
    project.clear_pending()
    assert store.open_project(project.id).pending() is None
    project.clear_pending()  # clearing nothing is fine


def test_a_newer_proposal_replaces_the_older_one(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    project.set_pending(waiting("r_1"))
    project.set_pending(waiting("r_2"))
    assert project.pending() == waiting("r_2")


@pytest.mark.parametrize("content", ["{not json", "", '{"request_id": "r_1"}', "[]"])
def test_an_unreadable_pending_file_counts_as_nothing_waiting(
    store: Storage, clip: Path, content: str, caplog: pytest.LogCaptureFixture
) -> None:
    project = store.create_project(clip)
    project.pending_path.write_text(content)

    assert project.pending() is None
    assert "unreadable pending preview" in caplog.text


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows ignores a folder's mode bits, so chmod can't make it unwritable; "
    "the failing-replace test below covers the same promise everywhere",
)
def test_a_pending_file_that_cant_be_written_raises_and_leaves_the_old_one(
    store: Storage, clip: Path
) -> None:
    project = store.create_project(clip)
    project.set_pending(waiting("r_1"))
    project.dir.chmod(0o500)  # read-only folder: the atomic write can't make its temp file
    try:
        with pytest.raises(OSError):
            project.set_pending(waiting("r_2"))
    finally:
        project.dir.chmod(0o700)
    assert project.pending() == waiting("r_1")


def test_a_pending_file_whose_replace_fails_raises_and_leaves_no_temp_file(
    store: Storage, clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = store.create_project(clip)
    project.set_pending(waiting("r_1"))
    before = set(project.dir.iterdir())

    def fail(*_args: object) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr("vibe.storage.store.os.replace", fail)
    with pytest.raises(OSError):
        project.set_pending(waiting("r_2"))
    monkeypatch.undo()

    assert project.pending() == waiting("r_1")
    assert set(project.dir.iterdir()) == before  # the temp file was cleaned up


# --- Rename and delete --------------------------------------------------------------------


def test_rename_a_project_keeps_everything_else(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    project.append(blur("req_1"))
    renamed = store.rename_project(project, "  Holiday cut  ")
    assert renamed.info.name == "Holiday cut"
    reopened = store.open_project(project.id)
    assert reopened.info.name == "Holiday cut"
    assert reopened.info.video == project.info.video
    assert len(reopened.log()) == 1


def test_rename_to_blank_is_an_error(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    with pytest.raises(StorageError):
        store.rename_project(project, "   ")


def test_delete_a_project_keeps_the_shared_video(store: Storage, clip: Path) -> None:
    gone = store.create_project(clip)
    kept = store.create_project(clip)
    store.delete_project(gone)
    assert [i.project_id for i in store.list_projects()] == [kept.id]
    assert not gone.dir.exists()
    assert store.video_path(kept.info.video).is_file()
    with pytest.raises(StorageError):
        store.open_project(gone.id)


# --- Multi-clip projects (F-62) ------------------------------------------------------------


def two_clips(store: Storage, tmp_path: Path) -> list[ClipRef]:
    refs = []
    for i, name in enumerate(["first.mp4", "second.mp4"]):
        path = tmp_path / name
        path.write_bytes(f"clip {i}".encode())
        refs.append(ClipRef(video=store.add_video(path), start=2.0 * i, duration=2.0))
    return refs


def test_a_single_clip_project_is_still_written_as_version_1(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    text = (project.dir / "project.json").read_text()
    assert '"storage_version": 1' in text
    assert "clips" not in text  # older code, which rejects unknown fields, can still open it
    assert project.info.clips == []


def test_a_multi_clip_project_lists_its_clips(store: Storage, clip: Path, tmp_path: Path) -> None:
    clips = two_clips(store, tmp_path)
    project = store.create_project(clip, name="Trip", clips=clips)

    again = store.open_project(project.id)
    assert again.info.storage_version == 2
    assert again.info.clips == clips
    assert again.info == project.info
    assert [c.end for c in again.info.clips] == [2.0, 4.0]
    assert [p.project_id for p in store.list_projects()] == [project.id]


def test_added_clips_and_segments_are_storage_version_3(
    store: Storage, clip: Path, tmp_path: Path
) -> None:
    clips = two_clips(store, tmp_path)
    project = store.create_project(clip, clips=clips)
    project = store.set_segment(project, clips[0].clip_id, store.add_video(clip))
    assert store.open_project(project.id).info.storage_version == 3
    extra = tmp_path / "third.mp4"
    extra.write_bytes(b"clip 3")
    added = ClipRef(video=store.add_video(extra), start=0, duration=1.5)
    project = store.add_clip(project, added)

    again = store.open_project(project.id)
    assert again.info.added_clips == [added]
    assert again.info.clip(added.clip_id) == added
    assert again.info.clips[0].segment is not None
    with pytest.raises(StorageError, match="already has"):
        store.add_clip(again, added)


def test_a_multi_clip_project_without_phase_2_fields_is_still_version_2(
    store: Storage, clip: Path, tmp_path: Path
) -> None:
    project = store.create_project(clip, clips=two_clips(store, tmp_path))
    text = (project.dir / "project.json").read_text()
    assert '"storage_version": 2' in text
    assert "segment" not in text and "added_clips" not in text  # phase 1 code still opens it


def test_the_timeline_header_lists_the_clips_it_was_made_with(
    store: Storage, clip: Path, tmp_path: Path
) -> None:
    clips = two_clips(store, tmp_path)
    project = store.create_project(clip, clips=clips)
    header = project.timeline_path.read_text().splitlines()[0]
    assert '"clips"' in header
    assert [c.clip_id for c in project.state().clips] == [c.clip_id for c in clips]


def test_a_phase_1_timeline_gets_its_clips_from_project_json(
    store: Storage, clip: Path, tmp_path: Path
) -> None:
    clips = two_clips(store, tmp_path)
    project = store.create_project(clip, clips=clips)
    project.timeline_path.write_text('{"schema_version": 1}\n')  # as phase 1 wrote it
    assert [c.clip_id for c in project.state().clips] == [c.clip_id for c in clips]


def test_adding_a_clip_to_a_single_video_project_is_refused(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    with pytest.raises(StorageError, match="one video"):
        store.add_clip(project, ClipRef(video=project.info.video, start=0, duration=1))


def test_a_newer_storage_version_is_refused(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    path = project.dir / "project.json"
    path.write_text(path.read_text().replace('"storage_version": 1', '"storage_version": 4'))
    with pytest.raises(StorageError, match="storage_version 4"):
        store.open_project(project.id)


def test_renaming_keeps_the_storage_version_and_clips(
    store: Storage, clip: Path, tmp_path: Path
) -> None:
    single = store.create_project(clip)
    store.rename_project(single, "One clip")
    text = (single.dir / "project.json").read_text()
    assert '"storage_version": 1' in text
    assert "clips" not in text

    clips = two_clips(store, tmp_path)
    multi = store.create_project(clip, clips=clips)
    store.rename_project(multi, "Two clips")
    again = store.open_project(multi.id)
    assert again.info.name == "Two clips"
    assert again.info.storage_version == 2
    assert again.info.clips == clips
