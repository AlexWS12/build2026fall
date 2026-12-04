"""move_clip / remove_clip (F-62): clip changes as toolbox tools, so chat and the UI share them."""

from collections.abc import Sequence

import pytest

from vibe.contract import ClipLength, MoveClip, OpLog, RemoveClip
from vibe.toolbox import TOOLS, ToolContext, ToolError, call_tool

CLIPS = [
    ClipLength(clip_id="a", duration=10),
    ClipLength(clip_id="b", duration=5),
    ClipLength(clip_id="c", duration=10),
]


def ctx(log: OpLog, clip_ids: Sequence[str] | None = None) -> ToolContext:
    return ToolContext(request_id="r1", source="agent", log=log, clip_ids=clip_ids)


def order(log: OpLog) -> list[str]:
    return [c.clip_id for c in log.state().clips]


@pytest.mark.parametrize(
    ("args", "expected", "index"),
    [
        ({"clip": 2, "index": 1}, ["b", "a", "c"], 0),
        ({"clip": -1, "index": 1}, ["c", "a", "b"], 0),  # the last clip first
        ({"clip": 1, "index": -1}, ["b", "c", "a"], 2),  # to the end
        ({"clip": 1, "index": 2}, ["b", "a", "c"], 1),
        ({"clip": 3, "index": -2}, ["a", "c", "b"], 1),
    ],
)
def test_move_clip_writes_one_move(args: dict, expected: list[str], index: int) -> None:
    log = OpLog(clips=CLIPS)

    result = call_tool("move_clip", args, ctx(log))

    [op] = log.ops
    assert isinstance(op, MoveClip)
    assert (op.index, op.request_id, op.source) == (index, "r1", "agent")
    assert order(log) == expected
    assert result.op_ids == [op.op_id]
    assert result.position == index + 1
    assert result.clips == 3


def test_a_clip_already_in_place_writes_nothing() -> None:
    log = OpLog(clips=CLIPS)
    result = call_tool("move_clip", {"clip": 1, "index": 1}, ctx(log))
    assert result.op_ids == [] and result.position == 1 and result.clip == 1
    assert len(log) == 0


def test_clips_are_numbered_as_before_the_request() -> None:
    """ "swap clips 1 and 3": clip 1 stays the clip the user called clip 1 after the first move."""
    log = OpLog(clips=CLIPS)
    asked = order(log)

    call_tool("move_clip", {"clip": 3, "index": 1}, ctx(log, asked))
    call_tool("move_clip", {"clip": 1, "index": 3}, ctx(log, asked))

    assert order(log) == ["c", "b", "a"]


def test_neighbours_swap_with_the_first_move() -> None:
    log = OpLog(clips=CLIPS)
    asked = order(log)
    call_tool("move_clip", {"clip": 2, "index": 1}, ctx(log, asked))
    second = call_tool("move_clip", {"clip": 1, "index": 2}, ctx(log, asked))
    assert second.op_ids == []  # already there
    assert order(log) == ["b", "a", "c"]


def test_without_clip_ids_the_order_comes_from_the_log() -> None:
    log = OpLog(clips=CLIPS)
    call_tool("move_clip", {"clip": 3, "index": 1}, ctx(log))
    call_tool("move_clip", {"clip": 3, "index": 1}, ctx(log))  # "clip 3" is b now
    assert order(log) == ["b", "c", "a"]


def test_remove_clip_writes_one_remove() -> None:
    log = OpLog(clips=CLIPS)

    result = call_tool("remove_clip", {"clip": 2}, ctx(log))

    [op] = log.ops
    assert isinstance(op, RemoveClip) and op.clip_id == "b"
    assert order(log) == ["a", "c"]
    assert (result.clip, result.clips, result.op_ids) == (2, 3, [op.op_id])


def test_two_removals_count_the_clips_as_before_the_request() -> None:
    log = OpLog(clips=CLIPS)
    asked = order(log)
    call_tool("remove_clip", {"clip": 2}, ctx(log, asked))
    call_tool("remove_clip", {"clip": 3}, ctx(log, asked))
    assert order(log) == ["a"]


@pytest.mark.parametrize(
    ("tool", "args", "message"),
    [
        ("move_clip", {"clip": 4, "index": 1}, "there's no clip 4: this project has 3 clips"),
        ("move_clip", {"clip": -4, "index": 1}, "there's no clip -4"),
        ("move_clip", {"clip": 0, "index": 1}, "there's no clip 0"),
        ("move_clip", {"clip": 1, "index": 4}, "there's no place 4: this project has 3 clips"),
        ("move_clip", {"clip": 1, "index": 0}, "there's no place 0"),
        ("remove_clip", {"clip": 5}, "there's no clip 5"),
    ],
)
def test_a_clip_or_place_the_project_doesnt_have_is_refused(
    tool: str, args: dict, message: str
) -> None:
    log = OpLog(clips=CLIPS)
    with pytest.raises(ToolError, match=f"^{tool}: {message}"):
        call_tool(tool, args, ctx(log))
    assert len(log) == 0


@pytest.mark.parametrize(
    ("tool", "args"), [("move_clip", {"clip": 2, "index": 1}), ("remove_clip", {"clip": 1})]
)
def test_a_project_that_is_one_video_has_no_clips(tool: str, args: dict) -> None:
    log = OpLog()
    with pytest.raises(ToolError, match="this project is one video, not several clips"):
        call_tool(tool, args, ctx(log))
    assert len(log) == 0


def test_a_clip_removed_earlier_in_the_request_is_refused() -> None:
    log = OpLog(clips=CLIPS)
    asked = order(log)
    call_tool("remove_clip", {"clip": 2}, ctx(log, asked))
    with pytest.raises(ToolError, match="clip 2 was already removed by this request"):
        call_tool("move_clip", {"clip": 2, "index": 1}, ctx(log, asked))


def test_the_last_clip_stays() -> None:
    log = OpLog(clips=CLIPS[:2])
    call_tool("remove_clip", {"clip": 1}, ctx(log))
    with pytest.raises(ToolError, match="the only one left, and a project keeps one clip at least"):
        call_tool("remove_clip", {"clip": 1}, ctx(log))
    assert order(log) == ["b"]


def test_clip_tools_need_a_timeline() -> None:
    with pytest.raises(ToolError, match="needs a timeline"):
        call_tool("remove_clip", {"clip": 1}, ToolContext(request_id="r1", source="user"))


def test_the_tools_are_edit_tools_the_planner_gets() -> None:
    assert TOOLS["move_clip"].kind == TOOLS["remove_clip"].kind == "edit"
    assert set(TOOLS["move_clip"].args.model_fields) == {"clip", "index"}
    assert set(TOOLS["remove_clip"].args.model_fields) == {"clip"}
