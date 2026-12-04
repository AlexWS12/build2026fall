"""F-63: change_background and restore_background write ``set_background`` ops; undo takes them
back. The people are told apart from the background by the analysis, so without one (or without
a person detected) it's refused, never applied to the whole frame."""

import pytest

from vibe.contract import BackgroundEffect, Keyframe, OpLog, SetBackground, TimeRange, Track
from vibe.toolbox import TOOLS, ToolContext, ToolError, call_tool

BOX = (0.3, 0.2, 0.6, 0.9)


def track(track_id: str, label: str = "person", source: str = "detector") -> Track:
    state = "user" if source == "user" else "detected"
    keyframes = [Keyframe(t=t, box=BOX, conf=0.9, state=state) for t in (0.0, 1.0)]
    return Track(track_id=track_id, label=label, source=source, keyframes=keyframes)


PEOPLE = [track("trk_1"), track("trk_2", "face")]


def ctx(log: OpLog, tracks: list[Track] | None = PEOPLE, request_id: str = "req_1") -> ToolContext:
    return ToolContext(request_id=request_id, source="agent", log=log, duration=60.0, tracks=tracks)


def change(log: OpLog, request_id: str = "req_1", tracks=PEOPLE, **args: object) -> object:
    return call_tool("change_background", args, ctx(log, tracks, request_id))


def test_blur_writes_one_op_that_keeps_the_people() -> None:
    log = OpLog()
    result = change(log, effect="blur")
    (op,) = log.ops
    assert isinstance(op, SetBackground)
    assert result.op_ids == [op.op_id]
    assert (op.request_id, op.source, op.keep) == ("req_1", "agent", "person")
    assert op.effect == BackgroundEffect(type="blur") and op.time_range is None
    assert [s.effect.type for s in log.state().background] == ["blur"]


def test_a_colour_with_a_time_range() -> None:
    log = OpLog()
    change(log, effect="color", color="#00b140", time_range={"start": 0, "end": 10})
    (span,) = log.state().background
    assert (span.start, span.end, span.effect.color) == (0, 10, "#00b140")


def test_a_blur_strength_is_kept() -> None:
    log = OpLog()
    change(log, effect="blur", strength=0.8)
    assert log.ops[0].effect.strength == 0.8


@pytest.mark.parametrize(
    "args",
    [
        {"effect": "color"},  # which colour?
        {"effect": "color", "color": "green"},
        {"effect": "blur", "color": "#000000"},
        {"effect": "color", "color": "#000000", "strength": 0.5},
        {"effect": "pixelate"},
        {"effect": "blur", "time_range": {"start": 50, "end": 70}},  # past the 60 s video
    ],
)
def test_bad_arguments_write_nothing(args: dict) -> None:
    log = OpLog()
    with pytest.raises(ToolError):
        change(log, **args)
    assert not log.ops


def test_without_an_analysis_it_is_refused_with_analyse_first() -> None:
    log = OpLog()
    with pytest.raises(ToolError, match="hasn't been analysed.*analyse it first"):
        change(log, tracks=None, effect="blur")
    assert not log.ops


@pytest.mark.parametrize(
    "tracks",
    [[], [track("f", "face")], [track("usr_1", source="user")]],
    ids=["nothing found", "faces only", "only drawn by hand"],
)
def test_with_no_person_detected_it_is_refused(tracks: list[Track]) -> None:
    log = OpLog()
    with pytest.raises(ToolError, match="no person was detected"):
        change(log, tracks=tracks, effect="blur")
    assert not log.ops


def test_undo_takes_it_back() -> None:
    log = OpLog()
    change(log, effect="blur")
    call_tool("undo", {}, ctx(log, request_id="req_2"))
    assert log.state().background == []


def test_restore_brings_back_part_of_it() -> None:
    log = OpLog()
    change(log, effect="color", color="#000000")
    call_tool(
        "restore_background", {"time_range": {"start": 5, "end": 10}}, ctx(log, request_id="r2")
    )
    assert [(s.start, s.end) for s in log.state().background] == [(0, 5), (10, None)]
    assert log.ops[-1].effect is None


def test_restore_where_nothing_is_changed_is_refused() -> None:
    log = OpLog()
    with pytest.raises(ToolError, match="isn't changed anywhere"):
        call_tool("restore_background", {}, ctx(log))
    change(log, effect="blur", time_range={"start": 0, "end": 5})
    with pytest.raises(ToolError, match="isn't changed from 10s to 20s"):
        call_tool(
            "restore_background", {"time_range": TimeRange(start=10, end=20)}, ctx(log, None, "r")
        )
    assert len(log.ops) == 1


def test_restore_needs_no_analysis() -> None:
    """Taking a change back never needs the people found: it only shows more of the original."""
    log = OpLog()
    change(log, effect="blur")
    call_tool("restore_background", {}, ctx(log, tracks=None, request_id="r2"))
    assert log.state().background == []


def test_both_take_a_time_range_from_resolve_time() -> None:
    for name in ("change_background", "restore_background"):
        assert TOOLS[name].ref_args == {"time_range": "time_range"}
        assert TOOLS[name].kind == "edit"
