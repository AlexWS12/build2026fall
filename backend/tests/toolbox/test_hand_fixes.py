"""F-42 hand fixes: ``set_mask_effect`` (change a selected mask's effect) and ``correct_track``
(move a track's masks onto its corrected copy). No GPU, no network, no video files.
"""

import pytest

from vibe.agent import Plan, ToolCall, validate_plan
from vibe.contract import (
    AddMask,
    ConfirmMask,
    Effect,
    Keyframe,
    OpLog,
    Redo,
    RemoveMask,
    SetEffect,
    TimeRange,
    Track,
    Undo,
)
from vibe.toolbox import HAND_TOOLS, TOOLS, UI_TOOLS, ToolContext, ToolError, call_tool


def track(track_id: str, source: str = "detector") -> Track:
    return Track(
        track_id=track_id,
        label="person",
        source=source,  # type: ignore[arg-type]
        keyframes=[Keyframe(t=0, box=(0.1, 0.1, 0.3, 0.3), conf=0.9, state="detected")],
    )


def masked_log(effect: Effect | None = None) -> OpLog:
    log = OpLog()
    log.append(
        AddMask(
            request_id="r_1",
            source="agent",
            targets=["trk_1"],
            effect=effect or Effect(type="blur"),
            time_range=TimeRange(start=2, end=6),
        )
    )
    return log


def ctx(log: OpLog | None, tracks: list[Track] | None = None) -> ToolContext:
    return ToolContext(request_id="r_2", source="user", log=log, duration=60.0, tracks=tracks)


def effect_args(*targets: str, kind: str = "pixelate", **extra: object) -> dict[str, object]:
    return {"targets": list(targets), "effect": {"type": kind}, **extra}


# --- set_mask_effect -------------------------------------------------------------------------


def test_set_mask_effect_writes_set_effect_and_the_state_has_the_new_effect() -> None:
    log = masked_log()
    result = call_tool("set_mask_effect", effect_args("trk_1"), ctx(log), UI_TOOLS)

    op = log.ops[-1]
    assert isinstance(op, SetEffect) and op.source == "user" and op.request_id == "r_2"
    assert result.op_ids == [op.op_id]
    [span] = log.state().masks["trk_1"]
    assert (span.start, span.end, span.effect.type) == (2, 6, "pixelate")


def test_set_mask_effect_can_be_undone_and_redone() -> None:
    log = masked_log()
    call_tool("set_mask_effect", effect_args("trk_1", kind="box"), ctx(log), UI_TOOLS)
    log.append(Undo(request_id="r_3", source="user", undo_request_id="r_2"))
    assert log.state().masks["trk_1"][0].effect.type == "blur"
    log.append(Redo(request_id="r_4", source="user", redo_request_id="r_2"))
    assert log.state().masks["trk_1"][0].effect.type == "box"


def test_set_mask_effect_keeps_each_masks_padding_so_it_never_shrinks() -> None:
    log = masked_log(Effect(type="blur", padding=0.4, strength=0.7))
    call_tool("set_mask_effect", effect_args("trk_1"), ctx(log), UI_TOOLS)
    [span] = log.state().masks["trk_1"]
    assert span.effect.padding == 0.4
    assert span.effect.strength is None  # a blur's strength means nothing to pixelate


def test_set_mask_effect_changes_only_the_masked_parts_in_the_range() -> None:
    log = masked_log()
    log.append(
        AddMask(
            request_id="r_1",
            source="agent",
            targets=["trk_1"],
            effect=Effect(type="blur"),
            time_range=TimeRange(start=10, end=12),
        )
    )
    args = effect_args("trk_1", time_range={"start": 4, "end": 11})
    call_tool("set_mask_effect", args, ctx(log), UI_TOOLS)

    spans = [(s.start, s.end, s.effect.type) for s in log.state().masks["trk_1"]]
    assert spans == [
        (2, 4, "blur"),
        (4, 6, "pixelate"),
        (10, 11, "pixelate"),
        (11, 12, "blur"),
    ]
    # Nothing new was masked: the gap from 6 to 10 stays clear.
    assert all(isinstance(op, SetEffect) for op in log.ops[2:])


def test_set_mask_effect_refuses_a_target_that_isnt_masked_and_writes_nothing() -> None:
    log = masked_log()
    with pytest.raises(ToolError, match="trk_9.*isn't masked anywhere"):
        call_tool("set_mask_effect", effect_args("trk_1", "trk_9"), ctx(log), UI_TOOLS)
    assert len(log.ops) == 1


def test_set_mask_effect_refuses_an_effect_the_mask_already_has() -> None:
    log = masked_log()
    with pytest.raises(ToolError, match="already blur"):
        call_tool("set_mask_effect", effect_args("trk_1", kind="blur"), ctx(log), UI_TOOLS)
    assert len(log.ops) == 1


def test_set_mask_effect_takes_a_review_confirmation_back() -> None:
    # A changed mask needs a new review (ConfirmMask's rule).
    log = masked_log()
    log.append(
        ConfirmMask(
            request_id="r_c",
            source="user",
            targets=["trk_1"],
            time_range=TimeRange(start=2, end=6),
        )
    )
    call_tool("set_mask_effect", effect_args("trk_1"), ctx(log), UI_TOOLS)
    assert log.state().reviewed.get("trk_1", []) == []


# --- correct_track ---------------------------------------------------------------------------


def two_effects_log() -> OpLog:
    """trk_1 blurred 2–6 and boxed from 10 to the end."""
    log = masked_log()
    log.append(
        AddMask(
            request_id="r_1",
            source="agent",
            targets=["trk_1"],
            effect=Effect(type="box", padding=0.3),
            time_range=TimeRange(start=10, end=None),
        )
    )
    return log


def masked_at(log: OpLog, t: float) -> set[str]:
    return {tid for tid, spans in log.state().masks.items() for s in spans if s.contains(t)}


def test_correct_track_moves_every_mask_onto_the_copy_in_one_request() -> None:
    log = two_effects_log()
    tracks = [track("trk_1"), track("trk_1.fix_a", source="user")]
    before = log.state().masks["trk_1"]

    result = call_tool(
        "correct_track",
        {"track_id": "trk_1", "corrected": "trk_1.fix_a"},
        ctx(log, tracks),
        UI_TOOLS,
    )

    new_ops = log.ops[2:]
    assert [type(op) for op in new_ops] == [AddMask, AddMask, RemoveMask]
    assert {op.request_id for op in new_ops} == {"r_2"} and {op.source for op in new_ops} == {
        "user"
    }
    assert result.op_ids == [op.op_id for op in new_ops]
    state = log.state()
    assert state.masks.get("trk_1", []) == []
    after = state.masks["trk_1.fix_a"]
    assert [(s.start, s.end, s.effect) for s in after] == [
        (s.start, s.end, s.effect) for s in before
    ]


def test_correct_track_never_unmasks_a_moment() -> None:
    log = two_effects_log()
    tracks = [track("trk_1"), track("trk_1.fix_a", source="user")]
    times = [x / 4 for x in range(0, 100)]
    before = {t: bool(masked_at(log, t)) for t in times}
    call_tool(
        "correct_track",
        {"track_id": "trk_1", "corrected": "trk_1.fix_a"},
        ctx(log, tracks),
        UI_TOOLS,
    )
    assert {t: bool(masked_at(log, t)) for t in times} == before


def test_undo_puts_the_masks_back_on_the_track() -> None:
    log = two_effects_log()
    before = log.state().masks
    tracks = [track("trk_1"), track("trk_1.fix_a", source="user")]
    call_tool(
        "correct_track",
        {"track_id": "trk_1", "corrected": "trk_1.fix_a"},
        ctx(log, tracks),
        UI_TOOLS,
    )
    log.append(Undo(request_id="r_3", source="user", undo_request_id="r_2"))
    assert log.state().masks == before


@pytest.mark.parametrize(
    ("args", "tracks", "error"),
    [
        ({"track_id": "trk_1", "corrected": "trk_1"}, None, "must be a new track"),
        ({"track_id": "trk_1", "corrected": "usr_9"}, [], "isn't a known track"),
        ({"track_id": "trk_1", "corrected": "trk_2"}, [track("trk_2")], "wasn't drawn by hand"),
        (
            {"track_id": "trk_7", "corrected": "usr_1"},
            [track("usr_1", source="user")],
            "isn't masked anywhere",
        ),
    ],
)
def test_correct_track_refusals_write_nothing(
    args: dict[str, str], tracks: list[Track] | None, error: str
) -> None:
    log = masked_log()
    with pytest.raises(ToolError, match=error):
        call_tool("correct_track", args, ctx(log, tracks), UI_TOOLS)
    assert len(log.ops) == 1


# --- Hand tools only -------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["set_mask_effect", "correct_track"])
def test_hand_fixes_are_hand_tools_the_planner_never_gets(name: str) -> None:
    assert name in HAND_TOOLS and name not in TOOLS
    plan = Plan(calls=(ToolCall(step_id="s1", tool=name, args={}),))
    assert any(f"unknown tool {name!r}" in e for e in validate_plan(plan, TOOLS))
