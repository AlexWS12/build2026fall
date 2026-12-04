"""Clip changes from chat (F-62): templates, questions, replies, and undo. No GPU, no network."""

import pytest

from vibe.agent import Clarify, Plan, ToolCall, execute_plan, plan_request, validate_plan
from vibe.agent.describe import describe, explain_failure
from vibe.agent.heavy import needs_preview
from vibe.agent.llm import system_prompt
from vibe.agent.plan import CLIPS_NOT_MIXED
from vibe.agent.planner import (
    ADD_CLIP_QUESTION,
    ADDS_A_CLIP,
    CLIPS_MIXED,
    WHICH_CLIP,
    WHICH_CLIP_QUESTION,
)
from vibe.contract import ClipLength, Mute, OpLog, TimeRange
from vibe.toolbox import TOOLS

CLIPS = [
    ClipLength(clip_id="a", duration=10),
    ClipLength(clip_id="b", duration=5),
    ClipLength(clip_id="c", duration=10),
    ClipLength(clip_id="d", duration=5),
]


def calls(text: str) -> list[tuple[str, dict]]:
    result = plan_request(text)
    assert isinstance(result, Plan), result
    return [(c.tool, c.args) for c in result.calls]


def asked(text: str) -> Clarify:
    result = plan_request(text)
    assert isinstance(result, Clarify), result
    return result


def order(log: OpLog) -> list[str]:
    return [c.clip_id for c in log.state().clips]


# --- Templates ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("move clip 2 to the start", [("move_clip", {"clip": 2, "index": 1})]),
        ("Move the second clip to the beginning, please", [("move_clip", {"clip": 2, "index": 1})]),
        ("put the last clip first", [("move_clip", {"clip": -1, "index": 1})]),
        ("move clip 1 to the end", [("move_clip", {"clip": 1, "index": -1})]),
        ("put clip 1 last", [("move_clip", {"clip": 1, "index": -1})]),
        ("move clip 3 to position 1", [("move_clip", {"clip": 3, "index": 1})]),
        ("move clip 1 to the second place", [("move_clip", {"clip": 1, "index": 2})]),
        ("make clip 3 the first clip", [("move_clip", {"clip": 3, "index": 1})]),
        # after / before another clip: the place in the order once the clip has moved
        ("move the second clip after the third", [("move_clip", {"clip": 2, "index": 3})]),
        ("move clip 4 after clip 1", [("move_clip", {"clip": 4, "index": 2})]),
        ("move clip 1 before clip 3", [("move_clip", {"clip": 1, "index": 2})]),
        ("move clip 4 before clip 2", [("move_clip", {"clip": 4, "index": 2})]),
        ("move clip 1 after the last clip", [("move_clip", {"clip": 1, "index": -1})]),
        ("move clip 1 before the last clip", [("move_clip", {"clip": 1, "index": -2})]),
        ("move the last clip after the first", [("move_clip", {"clip": -1, "index": 2})]),
    ],
)
def test_moves(text: str, expected: list) -> None:
    assert calls(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("swap clips 1 and 3", [(3, 1), (1, 3)]),
        ("swap clips 3 and 1", [(3, 1), (1, 3)]),
        ("swap clip 1 with clip 2", [(2, 1), (1, 2)]),
        ("swap the second and third clips", [(3, 2), (2, 3)]),
        ("switch the first and last clips", [(-1, 1), (1, -1)]),
    ],
)
def test_a_swap_is_two_moves(text: str, expected: list[tuple[int, int]]) -> None:
    assert calls(text) == [("move_clip", {"clip": c, "index": i}) for c, i in expected]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("remove the second clip", [2]),
        ("delete clip 3", [3]),
        ("take out the last clip", [-1]),
        ("get rid of clip 1 from the project", [1]),
        ("remove clips 2 and 3", [2, 3]),
        ("remove clip 2 and delete clip 4", [2, 4]),
    ],
)
def test_removals(text: str, expected: list[int]) -> None:
    assert calls(text) == [("remove_clip", {"clip": n}) for n in expected]


def test_cut_the_second_clip_still_cuts_its_footage() -> None:
    assert [tool for tool, _ in calls("cut the second clip")] == ["resolve_time", "cut_range"]


@pytest.mark.parametrize(
    "text",
    [
        "move the clip to the start",
        "move this clip to the end",
        "remove the clip",
        "delete that clip",
        "swap the clips",
        "swap the two clips around",
        "reorder the clips",
    ],
)
def test_which_clip_is_asked(text: str) -> None:
    result = asked(text)
    assert (result.question, result.reason) == (WHICH_CLIP_QUESTION, WHICH_CLIP)


@pytest.mark.parametrize(
    "text",
    [
        "move clip 2 before clip 2",  # nowhere to go
        "swap clips 2 and 2",
        "delete clip 0",
        "move clip 2 somewhere nice",
    ],
)
def test_clip_requests_that_say_nothing_clear_are_asked(text: str) -> None:
    assert isinstance(plan_request(text), Clarify)


@pytest.mark.parametrize(
    "text", ["add a clip", "add another video at the end", "insert a photo after clip 2"]
)
def test_adding_a_clip_points_to_the_clips_lane(text: str) -> None:
    result = asked(text)
    assert (result.question, result.reason) == (ADD_CLIP_QUESTION, ADDS_A_CLIP)
    assert "Clips lane" in result.question


def test_add_noise_reduction_isnt_adding_a_clip() -> None:
    assert asked("add a video filter").reason != ADDS_A_CLIP


@pytest.mark.parametrize(
    "text", ["move clip 2 to the start and mute 0:10 to 0:20", "blur faces and remove clip 2"]
)
def test_a_clip_change_with_another_edit_is_asked(text: str) -> None:
    result = asked(text)
    assert result.reason == CLIPS_MIXED
    assert "on its own" in result.question


def test_an_llm_plan_mixing_clip_changes_with_edits_is_invalid() -> None:
    plan = Plan(
        calls=(
            ToolCall(step_id="s1", tool="move_clip", args={"clip": 2, "index": 1}),
            ToolCall(step_id="s2", tool="mute", args={}),
        )
    )
    assert CLIPS_NOT_MIXED in validate_plan(plan, TOOLS)


def test_only_removal_is_previewed() -> None:
    remove = ToolCall(step_id="s1", tool="remove_clip", args={"clip": 2})
    assert needs_preview(Plan(calls=(remove,)))
    assert not needs_preview(
        Plan(calls=(ToolCall(step_id="s1", tool="move_clip", args={"clip": 2, "index": 1}),))
    )


def test_the_llm_prompt_describes_the_clip_tools() -> None:
    prompt = system_prompt(TOOLS)
    assert "- move_clip(clip: integer, index: integer) [edit]" in prompt
    assert "- remove_clip(clip: integer) [edit]" in prompt
    # The rule and the tool description give the same swap.
    swap = "move_clip(clip 3, index 1) then move_clip(clip 1, index 3)"
    assert prompt.count(swap) == 2
    assert "Clips lane" in prompt


# --- Running, replies and undo -------------------------------------------------------------


def run(text: str, log: OpLog, request_id: str = "r1"):
    plan = plan_request(text)
    assert isinstance(plan, Plan), plan
    return plan, execute_plan(plan, log, request_id=request_id, duration=30.0)


@pytest.mark.parametrize(
    ("text", "expected", "reply"),
    [
        ("move clip 3 to the start", ["c", "a", "b", "d"], "Moved clip 3 to the start."),
        ("put the first clip last", ["b", "c", "d", "a"], "Moved clip 1 to the end."),
        ("move clip 1 after clip 2", ["b", "a", "c", "d"], "Moved clip 1 to place 2."),
        ("swap clips 1 and 3", ["c", "b", "a", "d"], "Swapped clips 1 and 3."),
        ("swap clips 2 and 3", ["a", "c", "b", "d"], "Swapped clips 2 and 3."),
        ("swap the first and last clips", ["d", "b", "c", "a"], "Swapped clips 1 and 4."),
    ],
)
def test_moves_run_reply_and_one_undo_takes_them_back(
    text: str, expected: list[str], reply: str
) -> None:
    log = OpLog(clips=CLIPS)
    log.append(Mute(request_id="r0", source="agent", time_range=TimeRange(start=0, end=10)))

    plan, done = run(text, log)

    assert done.ok, done.error
    assert order(log) == expected
    assert {op.request_id for op in done.ops} == {"r1"}
    assert describe(plan, done) == reply
    [mute] = log.state().mutes  # clip a's mute went with it
    a = next(c for c in log.state().clips if c.clip_id == "a")
    assert (mute.start, mute.end) == (a.start, a.end)

    _, undone = run("undo", log, request_id="r2")
    assert undone.ok
    assert order(log) == ["a", "b", "c", "d"]
    assert [(m.start, m.end) for m in log.state().mutes] == [(0, 10)]


def test_remove_runs_replies_and_undo_brings_it_back() -> None:
    log = OpLog(clips=CLIPS)
    plan, done = run("remove the second clip", log)
    assert done.ok
    assert order(log) == ["a", "c", "d"]
    assert describe(plan, done) == "Removed clip 2, with every edit on it."
    run("undo", log, request_id="r2")
    assert order(log) == ["a", "b", "c", "d"]


def test_a_move_to_where_it_already_is_writes_nothing_and_says_so() -> None:
    log = OpLog(clips=CLIPS)
    plan, done = run("move clip 1 to the start", log)
    assert done.ok and done.ops == ()
    assert describe(plan, done) == "Clip 1 is already at the start."


@pytest.mark.parametrize(
    ("text", "clips", "reason"),
    [
        ("move clip 5 to the start", CLIPS, "there's no clip 5: this project has 4 clips"),
        ("delete clip 7", CLIPS, "there's no clip 7: this project has 4 clips"),
        ("move clip 1 to position 9", CLIPS, "there's no place 9: this project has 4 clips"),
        ("remove the second clip", [], "this project is one video, not several clips"),
    ],
)
def test_refusals_write_nothing_and_say_why(text: str, clips: list, reason: str) -> None:
    log = OpLog(clips=clips)
    plan, done = run(text, log)
    assert not done.ok and len(log) == 0
    assert explain_failure(plan, done).startswith(f"I couldn't do that: {reason}")
