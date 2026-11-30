"""F-06 exit check: ``python -m vibe.toolbox --help`` lists the tools, and a stub tool writes a
valid op to an example timeline."""

import json
import os
import shutil
import stat
import sys
from pathlib import Path

import pytest

from vibe.contract import Cut, Mute, OpLog, Redo, Undo
from vibe.storage import Storage
from vibe.toolbox import TOOLS
from vibe.toolbox.__main__ import main

EXAMPLES = Path(__file__).parents[2] / "src" / "vibe" / "contract" / "examples"


@pytest.fixture
def timeline(tmp_path: Path) -> Path:
    path = tmp_path / "timeline.jsonl"
    shutil.copy(EXAMPLES / "blur_first_half.jsonl", path)
    return path


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_help_lists_every_tool(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exited:
        main(["--help"])

    out = capsys.readouterr().out
    assert exited.value.code == 0
    for name in TOOLS:
        assert name in out


@pytest.mark.parametrize(
    "tool", ["add_mask", "cut_range", "keep_range", "mute", "unmute", "denoise", "undo", "redo"]
)
def test_edit_tool_help_shows_an_example(tool: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main([tool, "--help"])

    assert "example:" in capsys.readouterr().out


@pytest.mark.parametrize("tool", ["resolve_time", "keep_range"])
def test_help_says_which_tools_need_the_duration(
    tool: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        main([tool, "--help"])

    assert "needs --duration" in capsys.readouterr().out


def test_tool_help_lists_its_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["add_mask", "--help"])

    out = capsys.readouterr().out
    for field in ("targets", "effect", "time_range"):
        assert field in out


def test_stub_tools_write_valid_ops_to_an_example_timeline(
    capsys: pytest.CaptureFixture[str], timeline: Path
) -> None:
    before = len(OpLog.from_jsonl(timeline.read_text()))

    code_cut, out_cut, _ = run(
        capsys, "cut_range", "--log", str(timeline), "--request-id", "req_cut",
        "--args", '{"time_range": {"start": 20, "end": 25}}',
    )  # fmt: skip
    code_mute, out_mute, _ = run(
        capsys, "mute", "--log", str(timeline), "--request-id", "req_mute",
        "--args", '{"time_range": {"start": 30, "end": 40}}',
    )  # fmt: skip

    log = OpLog.from_jsonl(timeline.read_text())
    assert (code_cut, code_mute) == (0, 0)
    assert len(log) == before + 2
    cut, mute = log.ops[-2:]
    assert isinstance(cut, Cut) and isinstance(mute, Mute)
    assert json.loads(out_cut)["op_ids"] == [cut.op_id]
    assert json.loads(out_mute)["op_ids"] == [mute.op_id]
    assert (cut.source, mute.source) == ("user", "user")


def test_keep_range_writes_the_cuts_around_a_range(
    capsys: pytest.CaptureFixture[str], timeline: Path
) -> None:
    before = len(OpLog.from_jsonl(timeline.read_text()))

    code, out, _ = run(
        capsys, "keep_range", "--log", str(timeline), "--duration", "60",
        "--args", '{"time_range": {"start": 10, "end": 20}}',
    )  # fmt: skip

    log = OpLog.from_jsonl(timeline.read_text())
    head, tail = log.ops[-2:]
    assert code == 0
    assert len(log) == before + 2
    assert (head.time_range.start, head.time_range.end) == (0, 10)
    assert (tail.time_range.start, tail.time_range.end) == (20, None)
    assert json.loads(out)["op_ids"] == [head.op_id, tail.op_id]


def test_keep_range_without_a_duration_is_an_error_and_writes_nothing(
    capsys: pytest.CaptureFixture[str], timeline: Path
) -> None:
    before = timeline.read_text()

    code, _, err = run(
        capsys, "keep_range", "--log", str(timeline),
        "--args", '{"time_range": {"start": 10, "end": 20}}',
    )  # fmt: skip

    assert code == 1
    assert err.startswith("error:") and "duration" in err
    assert timeline.read_text() == before


def test_undo_then_redo_write_history_ops_to_a_timeline_file(
    capsys: pytest.CaptureFixture[str], timeline: Path
) -> None:
    run(capsys, "mute", "--log", str(timeline), "--request-id", "req_mute")
    muted = OpLog.from_jsonl(timeline.read_text()).state()

    code_undo, out_undo, _ = run(capsys, "undo", "--log", str(timeline))
    undone = OpLog.from_jsonl(timeline.read_text())
    code_redo, out_redo, _ = run(capsys, "redo", "--log", str(timeline))
    redone = OpLog.from_jsonl(timeline.read_text())

    assert (code_undo, code_redo) == (0, 0)
    assert json.loads(out_undo)["undone_request_id"] == "req_mute"
    assert json.loads(out_redo)["redone_request_id"] == "req_mute"
    assert isinstance(undone.ops[-1], Undo) and undone.state().mutes == []
    assert isinstance(redone.ops[-1], Redo) and redone.state() == muted


def test_redo_with_nothing_undone_is_an_error_and_writes_nothing(
    capsys: pytest.CaptureFixture[str], timeline: Path
) -> None:
    before = timeline.read_text()

    code, _, err = run(capsys, "redo", "--log", str(timeline))

    assert code == 1
    assert err.startswith("error:") and "nothing to redo" in err
    assert timeline.read_text() == before


def test_query_tool_prints_its_result(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(
        capsys, "find_objects", "--tracks", str(EXAMPLES / "street.tracks.json"),
        "--args", '{"label": "person"}',
    )  # fmt: skip

    assert code == 0
    assert json.loads(out)["count"] >= 1


@pytest.mark.parametrize(
    "argv",
    [
        ["cut_range", "--args", '{"time_range": {"start": 5, "end": 1}}'],
        ["mute", "--args", "not json"],
        ["mute", "--args", '["not", "an", "object"]'],
        ["resolve_time", "--args", '{"phrase": "first half"}'],
    ],
)
def test_errors_exit_1_and_leave_the_timeline_unchanged(
    capsys: pytest.CaptureFixture[str], timeline: Path, argv: list[str]
) -> None:
    before = timeline.read_text()

    code, out, err = run(capsys, *argv, "--log", str(timeline))

    assert code == 1
    assert err.startswith("error:")
    assert out == ""
    assert timeline.read_text() == before


def test_edit_tool_without_a_log_is_an_error(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(capsys, "mute", "--args", "{}")

    assert code == 1
    assert "--log" in err


def test_unreadable_timeline_is_an_error_not_a_traceback(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    bad = tmp_path / "bad.jsonl"
    bad.write_bytes(b"\xff\xfe not utf-8")

    code, _, err = run(capsys, "mute", "--log", str(bad))

    assert code == 1
    assert err.startswith("error: mute:") and "timeline" in err


def test_query_tools_dont_read_the_timeline(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    bad = tmp_path / "bad.jsonl"
    bad.write_bytes(b"\xff\xfe not utf-8")

    code, out, _ = run(
        capsys, "resolve_time", "--log", str(bad), "--duration", "60",
        "--args", '{"phrase": "first half"}',
    )  # fmt: skip

    assert code == 0
    assert json.loads(out)["time_range"] == {"start": 0.0, "end": 30.0}


def test_writing_keeps_the_timeline_permissions(
    capsys: pytest.CaptureFixture[str], timeline: Path
) -> None:
    timeline.chmod(0o644)
    # Compare with what the OS kept: Windows has only a read-only flag, so 0o644 reads back 0o666.
    before = stat.S_IMODE(timeline.stat().st_mode)

    run(capsys, "mute", "--log", str(timeline))

    assert stat.S_IMODE(timeline.stat().st_mode) == before
    if sys.platform != "win32":
        assert before == 0o644


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0, reason="needs POSIX permissions, not root"
)
def test_read_only_timeline_is_an_error_and_stays_unchanged(
    capsys: pytest.CaptureFixture[str], timeline: Path
) -> None:
    before = timeline.read_text()
    timeline.chmod(0o444)
    try:
        code, _, err = run(capsys, "mute", "--log", str(timeline))
    finally:
        timeline.chmod(0o644)

    assert code == 1
    assert "can't read or write the timeline" in err
    assert timeline.read_text() == before
    assert [p.name for p in timeline.parent.iterdir()] == [timeline.name]


def test_zero_length_resolve_time_is_an_error_not_a_traceback(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, _, err = run(
        capsys, "resolve_time", "--duration", "10", "--args", '{"phrase": "first 0 seconds"}'
    )

    assert code == 1
    assert err.startswith("error:")


def test_edits_append_and_never_rewrite_earlier_lines(
    capsys: pytest.CaptureFixture[str], timeline: Path
) -> None:
    before = timeline.read_text()

    run(capsys, "mute", "--log", str(timeline))

    after = timeline.read_text()
    assert after.startswith(before)
    assert after.count("\n") == before.count("\n") + 1


@pytest.mark.parametrize(
    "argv",
    [
        ["mute"],
        # Two ops in one write: refused the same way, not half-written.
        ["keep_range", "--duration", "60", "--args", '{"time_range": {"start": 10, "end": 20}}'],
    ],
    ids=["one_op", "batch"],
)
def test_incomplete_last_line_is_refused_not_glued_onto(
    capsys: pytest.CaptureFixture[str], timeline: Path, argv: list[str]
) -> None:
    with timeline.open("a") as f:
        f.write('{"kind": "mu')  # a crash mid-append
    before = timeline.read_text()

    code, _, err = run(capsys, *argv, "--log", str(timeline))

    assert code == 1
    assert "incomplete line" in err
    assert timeline.read_text() == before


def test_project_option_writes_through_storage(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_DATA_DIR", str(tmp_path / "data"))
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"not really a video")
    project = Storage().create_project(video)

    code, out, _ = run(capsys, "mute", "--project", project.id)

    assert code == 0
    assert [op.op_id for op in project.log()] == json.loads(out)["op_ids"]


def test_unknown_project_is_an_error(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_DATA_DIR", str(tmp_path / "data"))

    code, _, err = run(capsys, "mute", "--project", "prj_nope")

    assert code == 1
    assert err.startswith("error:")


def test_find_objects_without_tracks_is_an_error(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(capsys, "find_objects", "--args", '{"label": "face"}')

    assert code == 1
    assert "no analysis" in err
