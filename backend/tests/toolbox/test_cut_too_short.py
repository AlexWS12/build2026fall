"""Dry run 3, bug 8: "cut the first half" of a one-frame photo previewed "Cut 0:00-0:00".

Cuts shorter than one frame, and any cut of a video one or two frames long, are refused in the
toolbox with a reason, so every caller (chat, hand edits, the LLM) gets the same answer."""

import pytest

from vibe.agent import Plan, execute_plan, plan_request
from vibe.agent.describe import explain_failure
from vibe.contract import OpLog
from vibe.toolbox import ToolContext, ToolError, call_tool

PHOTO_S = 1 / 30
"""A photo's one-frame video at 30 fps (0.033 s)."""


def ctx(log: OpLog, duration: float | None) -> ToolContext:
    return ToolContext(request_id="req_1", source="agent", log=log, duration=duration)


def test_cutting_the_first_half_of_a_photo_is_refused_and_nothing_is_written() -> None:
    log = OpLog()
    plan = plan_request("cut the first half")
    assert isinstance(plan, Plan)

    for commit in (False, True):  # the preview, then applying it
        done = execute_plan(plan, log, request_id="req_1", duration=PHOTO_S, commit=commit)
        assert not done.ok
        assert explain_failure(plan, done) == (
            "I couldn't do that: this video is only 0.0333s long (a single frame, like a "
            "photo), so there's nothing to cut. Nothing was changed."
        )

    assert not log.ops


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("cut_range", {"time_range": {"start": 0, "end": 0.01}}),
        ("cut_ranges", {"time_ranges": [{"start": 0, "end": 0.01}]}),
        ("keep_range", {"time_range": {"start": 0, "end": 0.01}}),
    ],
)
def test_every_cut_tool_refuses_a_one_frame_video(tool: str, args: dict) -> None:
    log = OpLog()

    with pytest.raises(ToolError, match=rf"^{tool}: this video is only 0.0333s long"):
        call_tool(tool, args, ctx(log, PHOTO_S))

    assert not log.ops


@pytest.mark.parametrize("duration", [60.0, None])
def test_a_cut_shorter_than_one_frame_is_refused(duration: float | None) -> None:
    log = OpLog()

    with pytest.raises(ToolError, match="shorter than one frame, so it would cut nothing"):
        call_tool("cut_range", {"time_range": {"start": 10, "end": 10.005}}, ctx(log, duration))
    with pytest.raises(ToolError, match="shorter than one frame"):
        call_tool(
            "cut_ranges",
            {"time_ranges": [{"start": 10, "end": 10.005}, {"start": 20, "end": 20.001}]},
            ctx(log, duration),
        )

    assert not log.ops


def test_one_sliver_among_real_ranges_does_not_fail_the_whole_cut() -> None:
    # Found ranges (e.g. the silences beside an earlier cut) can include a tiny piece; the
    # request still cuts, as before.
    log = OpLog()

    call_tool(
        "cut_ranges",
        {"time_ranges": [{"start": 1, "end": 2}, {"start": 10, "end": 10.005}]},
        ctx(log, 60.0),
    )

    assert len(log.ops) == 2


def test_an_open_end_that_reaches_only_a_sliver_of_video_is_refused() -> None:
    with pytest.raises(ToolError, match="shorter than one frame"):
        call_tool("cut_range", {"time_range": {"start": 59.995}}, ctx(OpLog(), 60.0))


def test_one_frame_cuts_and_short_clips_still_work() -> None:
    log = OpLog()

    call_tool("cut_range", {"time_range": {"start": 1, "end": 1 + 1 / 30}}, ctx(log, 60.0))
    call_tool("cut_range", {"time_range": {"start": 0, "end": 0.05}}, ctx(log, 0.1))

    assert len(log.ops) == 2
