"""F-65 phase 3: ``apply_look`` writes the contract's ``apply_look`` op through the toolbox, and
undo takes it back like any other edit. ``apply_generated`` (the planner's request for code)
still never writes anything. No GPU, no network, no video files."""

import pytest

from vibe.agent import Plan, ToolCall, execute_plan
from vibe.contract import ApplyLook, OpLog, TimeRange
from vibe.toolbox import HAND_TOOLS, TOOLS, UI_TOOLS, ToolContext, ToolError, call_tool
from vibe.toolbox.generated import (
    APPLY_GENERATED,
    APPLY_LOOK,
    GENERATED_TOOLS,
    LOOK_TOOLS,
)

SHA = "0d3c6a7ad11934c65f10e5e6624fa79d7dc32537928c31cc3811b43ee6f2faaf"


def ctx(log: OpLog | None, request_id: str = "r_1", source: str = "user") -> ToolContext:
    return ToolContext(request_id=request_id, source=source, log=log, duration=10.0)  # type: ignore[arg-type]


def args(**extra: object) -> dict:
    return {"code_sha256": SHA, "description": "make it look like old film", **extra}


def test_it_writes_one_apply_look_op() -> None:
    log = OpLog()

    result = call_tool(APPLY_LOOK, args(), ctx(log), LOOK_TOOLS)

    (op,) = log.ops
    assert isinstance(op, ApplyLook)
    assert result.op_ids == [op.op_id]
    assert (op.request_id, op.source, op.code_sha256, op.time_range) == ("r_1", "user", SHA, None)
    assert [(s.start, s.end, s.description) for s in log.state().looks] == [
        (0, None, "make it look like old film")
    ]


def test_undo_takes_it_back_and_redo_brings_it_back() -> None:
    log = OpLog()
    call_tool(APPLY_LOOK, args(), ctx(log), LOOK_TOOLS)

    call_tool("undo", {}, ctx(log, "r_2"))
    assert log.state().looks == []
    call_tool("redo", {}, ctx(log, "r_3"))
    assert len(log.state().looks) == 1


def test_a_range_must_fit_in_the_video() -> None:
    log = OpLog()
    call_tool(APPLY_LOOK, args(time_range={"start": 2, "end": 4}), ctx(log), LOOK_TOOLS)
    assert log.state().looks[0].end == 4
    with pytest.raises(ToolError, match="apply_look"):
        call_tool(
            APPLY_LOOK, args(time_range={"start": 20, "end": 30}), ctx(log, "r_2"), LOOK_TOOLS
        )
    assert len(log) == 1


@pytest.mark.parametrize(
    "bad",
    [
        {"code_sha256": "../../etc/passwd"},
        {"code_sha256": SHA.upper()},
        {"description": ""},
        {"code": "def edit_frame(frame, t): return frame"},  # never source, only a hash
    ],
)
def test_bad_arguments_are_refused_and_nothing_is_written(bad: dict) -> None:
    log = OpLog()
    with pytest.raises(ToolError, match="bad arguments"):
        call_tool(APPLY_LOOK, {**args(), **bad}, ctx(log), LOOK_TOOLS)
    assert len(log) == 0


def test_it_needs_a_timeline() -> None:
    with pytest.raises(ToolError, match="needs a timeline"):
        call_tool(APPLY_LOOK, args(), ctx(None), LOOK_TOOLS)


def test_the_planner_and_hand_edits_are_not_offered_it() -> None:
    """The planner LLM sees the same tools with codegen on or off; looks come only from the
    codegen fallback, through a preview a person applies."""
    for registry in (TOOLS, HAND_TOOLS, UI_TOOLS):
        assert APPLY_LOOK not in registry and APPLY_GENERATED not in registry
    assert set(GENERATED_TOOLS) == {APPLY_GENERATED, APPLY_LOOK}
    assert set(LOOK_TOOLS) == {APPLY_LOOK}


def test_apply_generated_still_writes_nothing() -> None:
    log = OpLog()
    with pytest.raises(ToolError, match="apply_generated: .*previewed first"):
        call_tool(APPLY_GENERATED, {"request": "sepia"}, ctx(log), GENERATED_TOOLS)
    assert len(log) == 0


def test_the_executor_runs_a_look_plan_on_look_tools_only() -> None:
    log = OpLog()
    plan = Plan(calls=(ToolCall(step_id="s1", tool=APPLY_LOOK, args=args()),))

    done = execute_plan(plan, log, request_id="r_1", duration=10.0, registry=LOOK_TOOLS)

    assert done.ok and [op.kind for op in done.ops] == ["apply_look"]
    assert [op.kind for op in log] == ["apply_look"]
    # A dry run (F-44's preview) writes nothing.
    dry = OpLog()
    preview = execute_plan(
        plan, dry, request_id="r_1", duration=10.0, registry=LOOK_TOOLS, commit=False
    )
    assert preview.ok and len(preview.ops) == 1 and len(dry) == 0


def test_a_range_given_on_screen_lands_in_source_time() -> None:
    """Like every agent edit, a range is what the user sees, earlier cuts taken out."""
    log = OpLog()
    call_tool("cut_range", {"time_range": {"start": 0, "end": 2}}, ctx(log, "r_0", "agent"))
    plan = Plan(
        calls=(
            ToolCall(step_id="s1", tool=APPLY_LOOK, args=args(time_range={"start": 1, "end": 3})),
        )
    )
    done = execute_plan(plan, log, request_id="r_1", duration=10.0, registry=LOOK_TOOLS)
    assert done.ok
    assert log.state().looks[0].start == 3 and log.state().looks[0].end == 5
    assert TimeRange(start=3, end=5) == done.ops[0].time_range  # type: ignore[union-attr]
