"""The plan executor: refs, all-or-nothing writes, one request id. No GPU, no network, no HTTP.

The clip for the ``execute_request`` tests is encoded with PyAV, so they don't need the ffmpeg
CLI.
"""

import dataclasses
from collections.abc import Sequence
from pathlib import Path

import av
import numpy as np
import pytest
from pydantic import TypeAdapter

from vibe.agent import Execution, Plan, PlanError, ToolCall, execute_plan, execute_request
from vibe.agent import plan_request as planned
from vibe.agent.execute import UNREADABLE_ANALYSIS
from vibe.contract import AddMask, Cut, Mute, Op, OpLog, TimeRange, Track, Undo
from vibe.modules.vision import save_tracks
from vibe.storage import Project, Storage
from vibe.toolbox import TOOLS

EXAMPLES = Path(__file__).parents[2] / "src" / "vibe" / "contract" / "examples"
TRACKS = TypeAdapter(list[Track]).validate_json((EXAMPLES / "street.tracks.json").read_bytes())
PEOPLE = [t.track_id for t in TRACKS if t.label == "person"]


def plan(*calls: tuple[str, str, dict]) -> Plan:
    return Plan(calls=tuple(ToolCall(step_id=s, tool=t, args=a) for s, t, a in calls))


def from_text(text: str) -> Plan:
    result = planned(text)
    assert isinstance(result, Plan), result
    return result


def run(what: Plan | str, timeline: object, request_id: str = "r_1", **facts: object) -> Execution:
    facts = {"duration": 60.0, "tracks": TRACKS} | facts
    what = from_text(what) if isinstance(what, str) else what
    return execute_plan(what, timeline, request_id=request_id, **facts)


class RecordingTimeline:
    """A timeline in memory that records each write, and can fail the way a disk does."""

    def __init__(self, error: Exception | None = None) -> None:
        self.stored, self.error = OpLog(), error
        self.batches: list[list[Op]] = []

    def log(self) -> OpLog:
        return OpLog(self.stored.ops)

    def append_many(self, ops: Sequence[Op]) -> list[Op]:
        if self.error is not None:
            raise self.error
        self.batches.append(list(ops))
        return self.stored.append_many(ops)


# --- Refs ---------------------------------------------------------------------------------


def test_refs_are_filled_with_the_earlier_steps_results() -> None:
    log = OpLog()

    done = run("blur people for the first half", log)

    # "blur people" follows each track, inside the resolved first half (0-30 s).
    assert done.ok and done.ops == tuple(log.ops)
    assert all(isinstance(op, AddMask) for op in log.ops)
    assert sorted(t for op in log.ops for t in op.targets) == sorted(PEOPLE) and PEOPLE
    for op in log.ops:
        assert op.time_range is not None
        assert 0 <= op.time_range.start and op.time_range.end is not None
        assert op.time_range.end <= 30


def test_step_reports_show_the_resolved_arguments_and_compact_results() -> None:
    done = run("blur people for the first half", OpLog())

    find, resolve, mask = done.steps
    assert (find.step_id, find.tool, find.ok) == ("s1", "find_objects", True)
    assert find.result == {"track_ids": PEOPLE, "count": len(PEOPLE)}
    assert resolve.result == {"time_range": {"start": 0.0, "end": 30.0}}
    assert mask.args == {
        "targets": PEOPLE,
        "effect": {"type": "blur"},
        "time_range": {"start": 0.0, "end": 30.0},
        "while_tracked": True,
    }
    assert mask.result == {"op_ids": [done.ops[0].op_id]}


def test_an_open_ended_range_stays_open_through_a_ref() -> None:
    log = OpLog()

    done = run("mute the second half", log)

    assert done.steps[-1].args == {"time_range": {"start": 30.0}}
    assert log.ops[0].time_range == TimeRange(start=30)


def test_the_same_ref_can_be_used_by_several_steps() -> None:
    log = OpLog()
    twice = plan(
        ("s1", "resolve_time", {"phrase": "first 5 seconds"}),
        ("s2", "mute", {"time_range": {"$ref": "s1"}}),
        ("s3", "cut_range", {"time_range": {"$ref": "s1"}}),
    )

    run(twice, log)

    assert [op.time_range for op in log] == [TimeRange(start=0, end=5)] * 2


# --- All or nothing ---------------------------------------------------------------------------

MUTE_THEN_BAD_CUT = plan(
    ("s1", "mute", {"time_range": {"start": 0, "end": 5}}),
    ("s2", "cut_range", {"time_range": {"start": 100, "end": 110}}),  # past the end of 60 s
)


def test_a_failing_step_writes_nothing_and_names_the_step() -> None:
    log = OpLog()

    done = run(MUTE_THEN_BAD_CUT, log)

    assert len(log) == 0
    assert (done.ok, done.ops, done.failed_step) == (False, (), "s2")
    assert "after the end of the video" in done.error
    assert [(s.step_id, s.ok) for s in done.steps] == [("s1", True), ("s2", False)]
    assert done.steps[-1].result is None


def test_a_failing_step_leaves_a_project_file_untouched(tmp_path: Path) -> None:
    project = fake_project(tmp_path)
    run("mute 0:10 to 0:20", project, request_id="r_0")
    before = project.timeline_path.read_bytes()

    done = run(MUTE_THEN_BAD_CUT, project)

    assert not done.ok
    assert project.timeline_path.read_bytes() == before


def test_steps_after_the_failing_one_dont_run() -> None:
    done = run(
        plan(
            ("s1", "cut_range", {"time_range": {"start": 0}}),  # the whole video: refused
            ("s2", "mute", {}),
        ),
        OpLog(),
    )

    assert [s.step_id for s in done.steps] == ["s1"]
    assert "whole video" in done.error


def test_a_time_the_video_doesnt_have_is_a_refusal_not_a_crash() -> None:
    log = OpLog()

    done = run("cut the last 2 minutes", log)  # of a 60 s video

    assert (done.ok, done.failed_step, len(log)) == (False, "s1", 0)
    assert "whole video" in done.error


def test_masking_a_video_that_was_never_analysed_fails_closed() -> None:
    log = OpLog()

    done = run("blur faces and mute the audio", log, tracks=None)

    assert (done.ok, done.failed_step, len(log)) == (False, "s1", 0)
    assert "no analysis for this video" in done.error


def test_masking_a_label_the_analysis_didnt_find_writes_nothing() -> None:
    log = OpLog()

    done = run("blur faces", log, tracks=[t for t in TRACKS if t.label != "face"])

    assert (done.ok, done.failed_step, len(log)) == (False, "s2", 0)
    assert done.steps[-1].args["targets"] == []


def test_a_later_step_sees_what_an_earlier_one_did() -> None:
    # unmute refuses unless something is muted: it must see the dry run's mute.
    log = OpLog()

    done = run("mute 0:10 to 0:20 then unmute 0:12 to 0:15", log)

    assert done.ok
    assert [(m.start, m.end) for m in log.state().mutes] == [(10, 12), (15, 20)]


# --- One batch, one request id ----------------------------------------------------------------


def test_a_requests_ops_are_written_in_one_batch_with_one_request_id() -> None:
    timeline = RecordingTimeline()
    run("mute the audio", timeline, request_id="r_0")

    done = run("keep 0:10 to 0:40 and mute 0:20 to 0:30", timeline, request_id="r_1")

    assert [len(batch) for batch in timeline.batches] == [1, 3]
    written = timeline.stored.ops[1:]
    assert written == done.ops
    assert [type(op) for op in written] == [Cut, Cut, Mute]
    assert {(op.request_id, op.source) for op in written} == {("r_1", "agent")}
    assert len({op.op_id for op in timeline.stored}) == 4


def test_the_source_is_passed_on_to_every_op() -> None:
    log = OpLog()

    run("keep 0:10 to 0:40", log, source="user")

    assert {op.source for op in log} == {"user"}


def test_an_op_log_in_memory_is_written_to_directly() -> None:
    log = OpLog()
    run("mute 0:10 to 0:20", log, request_id="r_1")

    done = run("cut 0:30 to 0:40", log, request_id="r_2")

    assert [op.request_id for op in log] == ["r_1", "r_2"]
    assert done.ops == log.ops[1:]


def test_undo_runs_as_a_plan_of_its_own() -> None:
    log = OpLog()
    run("mute the audio", log, request_id="r_1")

    done = run(plan(("s1", "undo", {})), log, request_id="r_2", source="user")

    (op,) = done.ops
    assert isinstance(op, Undo) and (op.undo_request_id, op.source) == ("r_1", "user")
    assert done.steps[0].result == {
        "op_ids": [op.op_id],
        "undone_request_id": "r_1",
        "undone_request_ids": ["r_1"],
    }
    assert log.state().mutes == []


def test_undo_with_a_count_is_one_request_that_redo_all_brings_back() -> None:
    log = OpLog()
    run("mute the audio", log, request_id="r_1")
    run(plan(("s1", "cut_range", {"time_range": {"start": 1, "end": 2}})), log, request_id="r_2")
    edited = log.state()

    done = run(plan(("s1", "undo", {"count": 2})), log, request_id="r_3")

    assert [op.request_id for op in done.ops] == ["r_3", "r_3"]
    assert [op.undo_request_id for op in done.ops] == ["r_2", "r_1"]
    assert log.state() == OpLog().state()

    run(plan(("s1", "redo", {"count": "all"})), log, request_id="r_4")

    assert log.state() == edited


def test_undoing_more_than_there_is_writes_nothing() -> None:
    log = OpLog()
    run("mute the audio", log, request_id="r_1")

    done = run(plan(("s1", "undo", {"count": 3})), log, request_id="r_2")

    assert (done.ok, done.error) == (False, "undo: only 1 edit to undo, not 3")
    assert len(log.state().mutes) == 1


def test_nothing_to_undo_is_a_refusal() -> None:
    done = run(plan(("s1", "undo", {})), OpLog())

    assert (done.ok, done.error) == (False, "undo: nothing to undo")


# --- What isn't a refusal propagates ----------------------------------------------------------


def test_an_invalid_plan_is_a_bug_and_writes_nothing() -> None:
    log = OpLog()
    dangling = plan(
        ("s1", "mute", {}),
        ("s2", "add_mask", {"targets": {"$ref": "s9"}, "effect": {"type": "blur"}}),
    )

    with pytest.raises(PlanError, match="s9"):
        run(dangling, log)

    assert len(log) == 0


def test_a_bug_in_a_tool_propagates_and_writes_nothing() -> None:
    def broken(args: object, ctx: object) -> None:
        raise TypeError("a real bug")

    registry = TOOLS | {"cut_range": dataclasses.replace(TOOLS["cut_range"], run=broken)}
    log = OpLog()

    with pytest.raises(TypeError, match="a real bug"):
        run("mute 0:10 to 0:20 and cut 0:30 to 0:40", log, registry=registry)

    assert len(log) == 0


def test_a_write_that_fails_propagates_instead_of_looking_like_a_refusal() -> None:
    timeline = RecordingTimeline(OSError("disk full"))

    with pytest.raises(OSError, match="disk full"):
        run("mute the audio", timeline)

    assert len(timeline.stored) == 0


def test_a_refusal_comes_back_as_a_result_not_an_exception() -> None:
    done = run("unmute the audio", OpLog())  # nothing is muted: the tool raises ToolError

    assert not done.ok and "isn't muted" in done.error


# --- execute_request: a project on disk, with its video's facts -------------------------------

CLIP_SECONDS, CLIP_FPS = 3, 10


@pytest.fixture(scope="module")
def clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("clips") / "clip.mp4"
    with av.open(str(path), "w") as out:
        stream = out.add_stream("mpeg4", rate=CLIP_FPS)
        stream.width, stream.height, stream.pix_fmt = 32, 32, "yuv420p"
        for i in range(CLIP_SECONDS * CLIP_FPS):
            image = np.full((32, 32, 3), i * 8, dtype=np.uint8)
            out.mux(stream.encode(av.VideoFrame.from_ndarray(image, format="rgb24")))
        out.mux(stream.encode())
    return path


def fake_project(tmp_path: Path) -> Project:
    """A project whose "video" is just bytes: enough when the caller gives the duration."""
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"not really a video")
    return Storage(tmp_path / "data").create_project(video)


@pytest.fixture
def storage(tmp_path: Path) -> Storage:
    return Storage(tmp_path / "data")


def face(track_id: str = "trk_1") -> Track:
    keyframes = [{"t": 0, "box": (0.1, 0.1, 0.3, 0.3), "conf": 0.9, "state": "detected"}]
    return Track.model_validate(
        {"track_id": track_id, "label": "face", "source": "detector", "keyframes": keyframes}
    )


def test_the_duration_comes_from_the_stored_video(storage: Storage, clip: Path) -> None:
    project = storage.create_project(clip)

    done = execute_request(storage, project, from_text("mute the first half"), "r_1")

    assert done.ok
    (mute,) = project.state().mutes
    assert (mute.start, mute.end) == (0, pytest.approx(CLIP_SECONDS / 2))
    assert (mute.request_id, project.log().ops[0].source) == ("r_1", "agent")


def test_a_time_past_the_stored_videos_end_is_refused(storage: Storage, clip: Path) -> None:
    project = storage.create_project(clip)

    done = execute_request(storage, project, from_text("mute 0:10 to 0:20"), "r_1")

    assert not done.ok and "end of the video" in done.error
    assert len(project.log()) == 0


def test_blur_without_an_analysis_fails_closed(storage: Storage, clip: Path) -> None:
    project = storage.create_project(clip)
    project.save_user_tracks([face("usr_1").model_copy(update={"source": "user"})])

    done = execute_request(storage, project, from_text("blur faces"), "r_1")

    # A drawn box alone must not make "blur faces" look done.
    assert not done.ok and "no analysis for this video" in done.error
    assert len(project.log()) == 0


def test_blur_uses_the_cached_tracks_and_the_drawn_ones(storage: Storage, clip: Path) -> None:
    project = storage.create_project(clip)
    save_tracks(storage, project.info.video.sha256, "k-aaaa1111", [face()])
    project.save_user_tracks([face("usr_1").model_copy(update={"source": "user"})])

    done = execute_request(storage, project, from_text("blur faces"), "r_1")

    assert done.ok
    assert set(project.state().masks) == {"trk_aaaa1111_1", "usr_1"}


def person(track_id: str, times: Sequence[float]) -> Track:
    keyframes = [
        {"t": t, "box": (0.0, 0.0, 1.0, 1.0), "conf": 0.9, "state": "detected"} for t in times
    ]
    return Track.model_validate(
        {"track_id": track_id, "label": "person", "source": "detector", "keyframes": keyframes}
    )


def test_a_described_person_is_found_by_looking_at_the_stored_video(
    storage: Storage, clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_BACKEND", "stub")
    project = storage.create_project(clip)
    # The clip goes from black to white: grey around 1.0-1.5 s, nearly black at the start.
    tracks = [person("trk_1", (1.0, 1.2, 1.4)), person("trk_2", (0.0, 0.1, 0.2))]
    save_tracks(storage, project.info.video.sha256, "k-aaaa1111", tracks)

    done = execute_request(storage, project, from_text("blur the person in grey"), "r_1")

    assert done.ok, done.error
    assert done.steps[0].result["track_ids"] == ["trk_aaaa1111_1"]
    (op,) = project.log().ops
    # Followed, not held: the mask covers the track's own time on screen plus the margin.
    assert op.targets == ["trk_aaaa1111_1"]
    assert (op.time_range.start, op.time_range.end) == (0.5, 2.0)


def test_a_description_with_no_judge_on_this_backend_is_refused(
    storage: Storage, clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_BACKEND", "local")
    monkeypatch.delenv("VIBE_VLM_MODEL", raising=False)
    project = storage.create_project(clip)
    save_tracks(storage, project.info.video.sha256, "k-aaaa1111", [person("trk_1", (1.0, 1.2))])

    done = execute_request(storage, project, from_text("blur the person in grey"), "r_1")

    assert not done.ok and "VIBE_VLM_MODEL" in done.error
    assert len(project.log()) == 0
    # ... and edits that describe nobody still work there.
    assert execute_request(storage, project, from_text("mute the first half"), "r_2").ok


def test_an_ambiguous_analysis_fails_closed_with_its_own_reason(
    storage: Storage, clip: Path
) -> None:
    project = storage.create_project(clip)
    sha = project.info.video.sha256
    save_tracks(storage, sha, "k-aaaa1111", [face()])
    save_tracks(storage, sha, "k-bbbb2222", [face()])  # two sets, no default

    done = execute_request(storage, project, from_text("blur faces"), "r_1")

    assert (done.ok, done.error) == (False, UNREADABLE_ANALYSIS)
    assert str(storage.root) not in done.error
    assert len(project.log()) == 0


def test_an_ambiguous_analysis_doesnt_block_edits_that_need_no_tracks(
    storage: Storage, clip: Path
) -> None:
    project = storage.create_project(clip)
    sha = project.info.video.sha256
    save_tracks(storage, sha, "k-aaaa1111", [face()])
    save_tracks(storage, sha, "k-bbbb2222", [face()])

    done = execute_request(storage, project, from_text("mute the audio"), "r_1")

    assert done.ok and len(project.state().mutes) == 1


def test_a_missing_video_propagates(storage: Storage, clip: Path) -> None:
    project = storage.create_project(clip)
    storage.video_path(project.info.video).unlink()

    with pytest.raises(FileNotFoundError):
        execute_request(storage, project, from_text("mute the audio"), "r_1")

    assert len(project.log()) == 0


# --- commit=False: the dry run behind a preview (F-44) ----------------------------------------


def test_a_dry_run_reports_the_ops_and_writes_nothing() -> None:
    timeline = RecordingTimeline()

    done = run("cut 0:02 to 0:04", timeline, commit=False)

    assert done.ok
    assert [op.kind for op in done.ops] == ["cut"]
    assert timeline.batches == []
    assert len(timeline.stored) == 0


def test_a_dry_run_then_the_real_run_write_the_same_ops() -> None:
    timeline = RecordingTimeline()
    dry = run("cut 0:02 to 0:04", timeline, request_id="r_9", commit=False)

    real = run("cut 0:02 to 0:04", timeline, request_id="r_9")

    assert [op.model_dump(exclude={"op_id"}) for op in dry.ops] == [
        op.model_dump(exclude={"op_id"}) for op in real.ops
    ]
    assert len(timeline.stored) == len(real.ops)


def test_a_dry_run_still_refuses_what_the_toolbox_refuses() -> None:
    done = run("cut 1:10 to 1:20", RecordingTimeline(), duration=60.0, commit=False)

    assert not done.ok
    assert done.ops == ()


# --- execute_request: the video's diarization (F-32) -------------------------------------------

SPEAKER_TURNS = {
    "model": "test",
    "speakers": ["S1", "S2"],
    "turns": [
        {"start": 0.0, "end": 1.5, "speaker": "S1"},
        {"start": 1.5, "end": 3.0, "speaker": "S2"},
    ],
}


def _mute_s2() -> Plan:
    return plan(("s1", "mute", {"speaker": "S2"}))


def test_a_speaker_mute_uses_the_videos_cached_diarization(storage: Storage, clip: Path) -> None:
    from vibe.modules import write_json
    from vibe.modules.diarize import KIND

    project = storage.create_project(clip)
    write_json(storage, project.info.video.sha256, KIND, "test-00000000", SPEAKER_TURNS)

    done = execute_request(storage, project, _mute_s2(), "r_1")

    assert done.ok, done.error
    assert [m.speaker for m in project.state().mutes] == ["S2"]


def test_a_speaker_mute_on_a_video_never_diarized_is_refused(storage: Storage, clip: Path) -> None:
    project = storage.create_project(clip)

    done = execute_request(storage, project, _mute_s2(), "r_1")

    assert not done.ok and "no speaker turns yet" in (done.error or "")
    assert project.state().mutes == []


def test_two_cached_diarizations_count_as_none(storage: Storage, clip: Path) -> None:
    """One diarization per video: speaker ids from two runs can't be mixed, so neither is used."""
    from vibe.modules import write_json
    from vibe.modules.diarize import KIND

    project = storage.create_project(clip)
    for key in ("a-00000000", "b-11111111"):
        write_json(storage, project.info.video.sha256, KIND, key, SPEAKER_TURNS)

    done = execute_request(storage, project, _mute_s2(), "r_1")

    assert not done.ok and project.state().mutes == []


def test_a_spoken_range_is_reported_in_on_screen_time_after_a_cut() -> None:
    # Demo dry run bug 3: after a cut, "mute where he says X" replied in source time.
    from vibe.agent import plan_request
    from vibe.agent.describe import describe
    from vibe.contract import Cut, TimeRange
    from vibe.modules.transcribe import Segment, Transcript, Word

    said = Word(start=13.9, end=14.6, text="budget", probability=0.9)
    transcript = Transcript(
        model="test",
        language="en",
        segments=[Segment(start=13.9, end=14.6, text="budget", words=[said])],
    )
    log = OpLog()
    log.append(Cut(request_id="r_0", source="agent", time_range=TimeRange(start=2, end=6)))
    plan = plan_request("mute where he says budget")
    done = execute_plan(plan, log, request_id="r_1", duration=20.0, transcript=transcript)
    assert done.ok, done.error
    [mute] = [op for op in done.ops if op.kind == "mute"]
    assert mute.time_range.start < 13.9  # written in source time (padded around the word)
    reply = describe(plan, done)
    assert reply.startswith("Muted 0:09")  # on screen: 4 s were cut before it


# --- find_on_screen -> cut_ranges (F-22) ----------------------------------------------------

DOG_PLAN = plan(
    ("s1", "find_on_screen", {"label": "dog"}),
    ("s2", "cut_ranges", {"time_ranges": {"$ref": "s1"}}),
)


def dog(track_id: str, times: Sequence[float]) -> Track:
    keyframes = [
        {"t": t, "box": (0.1, 0.1, 0.3, 0.3), "conf": 0.9, "state": "detected"} for t in times
    ]
    return Track.model_validate(
        {"track_id": track_id, "label": "dog", "source": "detector", "keyframes": keyframes}
    )


def stretch(start: float, end: float) -> list[float]:
    """Keyframes every half second from ``start`` to ``end``, as a detector samples a moving dog."""
    return [start + 0.5 * i for i in range(round((end - start) / 0.5) + 1)]


def test_cut_ranges_cuts_where_the_detector_saw_the_label() -> None:
    log = OpLog()
    dogs = [dog("trk_d1", stretch(1.25, 2.75)), dog("trk_d2", stretch(6.25, 7.75))]

    done = run(DOG_PLAN, log, duration=10.0, tracks=dogs)

    # One find_on_screen padded to the grid: 1-3 s and 6-8 s, cut as two ops in one batch.
    assert done.ok, done.error
    assert [(op.kind, op.time_range) for op in log.ops] == [
        ("cut", TimeRange(start=1, end=3)),
        ("cut", TimeRange(start=6, end=8)),
    ]
    assert len({op.request_id for op in done.ops}) == 1


def test_cut_ranges_from_find_on_screen_are_reported_in_on_screen_time_after_a_cut() -> None:
    # The find is in source time (not converted); the reply shows the cut as the user sees it.
    log = OpLog()
    log.append(Cut(request_id="r_0", source="agent", time_range=TimeRange(start=2, end=6)))
    dogs = [dog("trk_d1", stretch(10.25, 11.75))]

    done = execute_plan(DOG_PLAN, log, request_id="r_1", duration=20.0, tracks=dogs)

    assert done.ok, done.error
    assert [(op.time_range.start, op.time_range.end) for op in done.ops] == [(10, 12)]
    assert done.steps[0].result["time_ranges"] == [{"start": 10.0, "end": 12.0}]
    assert done.steps[-1].args == {"time_ranges": [{"start": 6.0, "end": 8.0}]}


def test_no_dog_on_screen_writes_nothing() -> None:
    log = OpLog()

    done = run(DOG_PLAN, log, tracks=[person("trk_1", (1.0, 2.0))])

    assert (done.ok, done.failed_step, len(log)) == (False, "s1", 0)
    assert "no dog was seen on screen" in done.error


def test_an_ambiguous_analysis_fails_a_find_on_screen_with_its_own_reason(
    storage: Storage, clip: Path
) -> None:
    project = storage.create_project(clip)
    sha = project.info.video.sha256
    save_tracks(storage, sha, "k-aaaa1111", [dog("trk_1", stretch(1.0, 2.0))])
    save_tracks(storage, sha, "k-bbbb2222", [dog("trk_1", stretch(1.0, 2.0))])  # no default

    done = execute_request(storage, project, DOG_PLAN, "r_1")

    assert (done.ok, done.error) == (False, UNREADABLE_ANALYSIS)
    assert len(project.log()) == 0


def test_an_ambiguous_analysis_doesnt_take_over_a_topic_requests_reason(
    storage: Storage, clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # find_topic returns time ranges too, but reads the transcript, not the tracks (F-21).
    monkeypatch.setenv("VIBE_BACKEND", "stub")
    project = storage.create_project(clip)
    sha = project.info.video.sha256
    save_tracks(storage, sha, "k-aaaa1111", [face()])
    save_tracks(storage, sha, "k-bbbb2222", [face()])  # no default

    done = execute_request(
        storage, project, planned("cut where she talks about the weather"), "r_1"
    )

    assert not done.ok and "no transcript yet" in (done.error or "")
    assert len(project.log()) == 0


# --- What the user pointed at (F-66) ------------------------------------------------------

SELECTED = plan(
    ("s1", "selected_targets", {}),
    ("s2", "add_mask", {"targets": {"$ref": "s1"}, "effect": {"type": "blur"}}),
)


def test_a_selection_is_passed_on_through_selected_targets() -> None:
    log = OpLog()
    done = run(SELECTED, log, selection=[t for t in TRACKS if t.track_id == PEOPLE[0]])
    assert done.ok, done.error
    assert list(log.state().masks) == [PEOPLE[0]]
    assert done.steps[0].result == {"track_ids": [PEOPLE[0]], "count": 1}


def test_selected_targets_is_not_a_tool_without_a_selection() -> None:
    with pytest.raises(PlanError, match="unknown tool 'selected_targets'"):
        run(SELECTED, OpLog())


def test_an_empty_selection_masks_nothing() -> None:
    log = OpLog()
    done = run(SELECTED, log, selection=[])
    assert not done.ok and "nothing is pointed at" in (done.error or "")
    assert len(log) == 0
