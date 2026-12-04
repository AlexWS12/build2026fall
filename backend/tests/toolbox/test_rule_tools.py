"""F-51: add_rule and remove_rule write standing rules to the timeline, and undo takes them back.
A rule masks whatever the detectors found, so it's refused where they can't have looked."""

import pytest

from vibe.contract import AddRule, Keyframe, OpLog, Redo, RemoveRule, TimeRange, Track, Undo
from vibe.toolbox import ToolContext, ToolError, call_tool

BOX = (0.1, 0.1, 0.3, 0.3)


def track(track_id: str, label: str = "face", source: str = "detector") -> Track:
    state = "user" if source == "user" else "detected"
    keyframes = [Keyframe(t=t, box=BOX, conf=0.9, state=state) for t in (0.0, 1.0)]
    return Track(track_id=track_id, label=label, source=source, keyframes=keyframes)


FACES = [track("trk_1"), track("trk_2", "person")]


def ctx(log: OpLog, tracks: list[Track] | None = FACES, request_id: str = "req_1") -> ToolContext:
    return ToolContext(request_id=request_id, source="agent", log=log, duration=60.0, tracks=tracks)


def add(log: OpLog, request_id: str = "req_1", **args: object) -> object:
    return call_tool(
        "add_rule",
        {"category": "face", "effect": {"type": "blur"}, **args},
        ctx(log, request_id=request_id),
    )


def test_add_rule_writes_a_standing_rule() -> None:
    log = OpLog()
    result = add(log, time_range={"start": 5, "end": 20})
    (op,) = log.ops
    assert isinstance(op, AddRule)
    assert result.op_ids == [op.op_id]
    assert (op.request_id, op.source) == ("req_1", "agent")
    assert (op.rule.category, op.rule.effect.type) == ("face", "blur")
    assert op.rule.except_identities == []
    assert op.rule.time_range == TimeRange(start=5, end=20)
    assert [r.rule_id for r in log.state().rules] == [op.rule.rule_id]


def test_add_rule_keeps_enrolled_identities_visible() -> None:
    """F-52 / F-55: a live run with that identity checks them; elsewhere they're masked."""
    log = OpLog()
    add(log, except_identities=["id_me"])
    (op,) = log.ops
    assert isinstance(op, AddRule)
    assert op.rule.except_identities == ["id_me"]


def test_add_rule_refuses_an_empty_identity() -> None:
    with pytest.raises(ToolError):
        add(OpLog(), except_identities=[""])


def test_add_rule_on_a_video_that_was_not_analysed_is_refused() -> None:
    log = OpLog()
    with pytest.raises(ToolError, match="analys"):
        call_tool(
            "add_rule", {"category": "face", "effect": {"type": "blur"}}, ctx(log, tracks=None)
        )
    assert not log.ops


@pytest.mark.parametrize(
    "tracks",
    [[], [track("trk_p", "person")], [track("usr_1", "face", source="user")]],
    ids=["nothing found", "other labels only", "only drawn by hand"],
)
def test_add_rule_for_a_label_no_detector_found_is_refused(tracks: list[Track]) -> None:
    log = OpLog()
    with pytest.raises(ToolError, match="no face was detected"):
        call_tool("add_rule", {"category": "face", "effect": {"type": "blur"}}, ctx(log, tracks))
    assert not log.ops


def test_add_rule_past_the_end_of_the_video_is_refused() -> None:
    log = OpLog()
    with pytest.raises(ToolError):
        add(log, time_range={"start": 90, "end": None})
    assert not log.ops


def test_undo_takes_a_rule_back_and_redo_brings_it_back() -> None:
    log = OpLog()
    add(log, request_id="req_1")
    log.append(Undo(request_id="req_u", source="user", undo_request_id="req_1"))
    assert log.state().rules == []
    log.append(Redo(request_id="req_r", source="user", redo_request_id="req_1"))
    assert [r.category for r in log.state().rules] == ["face"]


def test_remove_rule_removes_every_rule_for_that_label_in_one_request() -> None:
    log = OpLog()
    add(log, request_id="req_1", time_range={"start": 0, "end": 10})
    add(log, request_id="req_2", time_range={"start": 20, "end": None})
    call_tool(
        "add_rule", {"category": "person", "effect": {"type": "box"}}, ctx(log, request_id="req_3")
    )

    result = call_tool("remove_rule", {"category": "face"}, ctx(log, request_id="req_4"))

    removed = [op for op in log.ops if isinstance(op, RemoveRule)]
    assert len(removed) == 2 and {op.request_id for op in removed} == {"req_4"}
    assert result.op_ids == [op.op_id for op in removed]
    assert [r.category for r in log.state().rules] == ["person"]
    assert [(r.start, r.end) for r in result.removed] == [(0, 10), (20, None)]

    log.append(Undo(request_id="req_u", source="user", undo_request_id="req_4"))
    assert sorted(r.category for r in log.state().rules) == ["face", "face", "person"]


def test_remove_rule_with_no_rule_for_that_label_is_refused() -> None:
    log = OpLog()
    add(log)
    with pytest.raises(ToolError, match="no standing rule"):
        call_tool("remove_rule", {"category": "person"}, ctx(log, request_id="req_2"))
