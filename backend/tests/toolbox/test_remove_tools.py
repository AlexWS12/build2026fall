"""F-16 in the toolbox: ``add_mask`` and the hand fix ``set_mask_effect`` take the ``remove``
effect like any other (one op, undo takes it back); a standing rule can't remove."""

import pytest

from vibe.contract import AddMask, Keyframe, OpLog, SetEffect, Track
from vibe.toolbox import UI_TOOLS, ToolContext, ToolError, call_tool

BOX = (0.3, 0.2, 0.6, 0.9)


def track(track_id: str, label: str = "person") -> Track:
    keyframes = [Keyframe(t=t, box=BOX, conf=0.9, state="detected") for t in (0.0, 1.0)]
    return Track(track_id=track_id, label=label, source="detector", keyframes=keyframes)


PEOPLE = [track("trk_1"), track("trk_2", "face")]


def ctx(log: OpLog, request_id: str = "req_1", source: str = "agent") -> ToolContext:
    kw = {"request_id": request_id, "source": source, "log": log, "duration": 60.0}
    return ToolContext(**kw, tracks=PEOPLE)  # type: ignore[arg-type]


def test_add_mask_removes() -> None:
    log = OpLog()
    call_tool("add_mask", {"targets": ["trk_1"], "effect": {"type": "remove"}}, ctx(log))
    (op,) = log.ops
    assert isinstance(op, AddMask) and op.effect.type == "remove"
    assert log.written_version == 4
    log.undo("req_u")
    assert log.state().masks == {}


def test_a_hand_fix_changes_a_blur_to_a_removal_and_back() -> None:
    log = OpLog()
    call_tool("add_mask", {"targets": ["trk_1"], "effect": {"type": "blur"}}, ctx(log))
    args = {"targets": ["trk_1"], "effect": {"type": "remove"}}
    call_tool("set_mask_effect", args, ctx(log, "req_2", "user"), UI_TOOLS)
    assert isinstance(log.ops[-1], SetEffect)
    assert [s.effect.type for s in log.state().masks["trk_1"]] == ["remove"]
    with pytest.raises(ToolError, match="already remove"):
        call_tool("set_mask_effect", args, ctx(log, "req_3", "user"), UI_TOOLS)
    call_tool(
        "set_mask_effect",
        {"targets": ["trk_1"], "effect": {"type": "blur"}},
        ctx(log, "req_4", "user"),
        UI_TOOLS,
    )
    assert [s.effect.type for s in log.state().masks["trk_1"]] == ["blur"]


def test_a_standing_rule_cannot_remove() -> None:
    log = OpLog()
    with pytest.raises(ToolError, match="can't remove what it finds"):
        call_tool("add_rule", {"category": "person", "effect": {"type": "remove"}}, ctx(log))
    assert not log.ops
