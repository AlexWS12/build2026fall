"""Clip ops (F-62 phase 2, D-032): edits move with their clips when the order changes."""

import pytest

from vibe.contract import (
    AddClip,
    AddMask,
    AddRule,
    ClipLength,
    ContractError,
    Cut,
    Effect,
    MoveClip,
    Mute,
    OpLog,
    RemoveClip,
    RemoveRule,
    Rule,
    TimeRange,
)

CLIPS = [
    ClipLength(clip_id="a", duration=10),
    ClipLength(clip_id="b", duration=5),
    ClipLength(clip_id="c", duration=10),
]
BLUR = Effect(type="blur")


def r(start: float, end: float | None) -> TimeRange:
    return TimeRange(start=start, end=end)


def spans(items) -> list[tuple[float, float | None]]:
    return [(i.start, i.end) for i in items]


def test_the_state_lists_the_clips_in_project_time() -> None:
    state = OpLog(clips=CLIPS).state()
    assert [(c.clip_id, c.start, c.end) for c in state.clips] == [
        ("a", 0, 10),
        ("b", 10, 15),
        ("c", 15, 25),
    ]


def test_a_single_video_project_has_no_clips_and_refuses_clip_ops() -> None:
    log = OpLog()
    assert log.state().clips == []
    with pytest.raises(ContractError, match="made of clips"):
        log.append(MoveClip(request_id="r1", source="user", clip_id="a", index=0))


def test_a_cut_across_a_boundary_splits_when_the_clips_swap() -> None:
    log = OpLog(clips=CLIPS)
    log.append(Cut(request_id="r1", source="agent", time_range=r(8, 12)))  # a's 8-10, b's 0-2
    log.append(MoveClip(request_id="r2", source="user", clip_id="b", index=0))
    # b plays 0-5 now and a 5-15: b's piece is 0-2, a's piece is 13-15.
    assert spans(log.state().cuts) == [(0, 2), (13, 15)]
    assert [c.clip_id for c in log.state().clips] == ["b", "a", "c"]


def test_undoing_a_move_puts_every_edit_back() -> None:
    log = OpLog(clips=CLIPS)
    log.append(Mute(request_id="r1", source="agent", time_range=r(2, 4)))
    before = log.state()
    log.append(MoveClip(request_id="r2", source="user", clip_id="a", index=2))
    assert spans(log.state().mutes) == [(17, 19)]
    log.undo("r3")
    assert log.state() == before


def test_edits_after_a_move_are_in_the_new_order() -> None:
    log = OpLog(clips=CLIPS)
    log.append(MoveClip(request_id="r1", source="user", clip_id="c", index=0))
    log.append(Cut(request_id="r2", source="agent", time_range=r(0, 1)))  # c's first second
    log.append(MoveClip(request_id="r3", source="user", clip_id="c", index=2))
    assert spans(log.state().cuts) == [(15, 16)]


def test_removing_a_clip_drops_its_edits_and_closes_the_gap() -> None:
    log = OpLog(clips=CLIPS)
    log.append(AddMask(request_id="r1", source="agent", targets=["t1"], effect=BLUR))
    log.append(Cut(request_id="r2", source="agent", time_range=r(11, 12)))  # in b
    log.append(RemoveClip(request_id="r3", source="user", clip_id="b"))
    state = log.state()
    assert state.cuts == []
    # The whole-video mask is now a and c back to back, which merge into one span.
    assert spans(state.masks["t1"]) == [(0, 20)]
    assert [(c.clip_id, c.start) for c in state.clips] == [("a", 0), ("c", 10)]


def test_a_project_keeps_one_clip() -> None:
    log = OpLog(clips=CLIPS[:1])
    with pytest.raises(ContractError, match="one clip at least"):
        log.append(RemoveClip(request_id="r1", source="user", clip_id="a"))


def test_adding_a_clip_makes_room_and_leaves_it_unedited() -> None:
    log = OpLog(clips=CLIPS)
    log.append(Cut(request_id="r1", source="agent", time_range=r(20, None)))  # c's 5-10
    log.append(AddClip(request_id="r2", source="user", clip_id="d", duration=3, index=1))
    state = log.state()
    assert [(c.clip_id, c.start, c.end) for c in state.clips][1] == ("d", 10, 13)
    # "Until the end" was c's end; the clip added later isn't cut.
    assert spans(state.cuts) == [(23, 28)]


@pytest.mark.parametrize(
    "op, message",
    [
        (AddClip(request_id="r", source="user", clip_id="a", duration=1), "already"),
        (AddClip(request_id="r", source="user", clip_id="d", duration=1, index=4), "past"),
        (MoveClip(request_id="r", source="user", clip_id="x", index=0), "no clip"),
        (MoveClip(request_id="r", source="user", clip_id="a", index=3), "past the last"),
        (RemoveClip(request_id="r", source="user", clip_id="x"), "no clip"),
    ],
)
def test_bad_clip_ops_are_refused(op, message: str) -> None:
    log = OpLog(clips=CLIPS)
    with pytest.raises(ContractError, match=message):
        log.append(op)
    assert len(log) == 0


def test_a_rule_over_split_pieces_masks_their_whole_span() -> None:
    log = OpLog(clips=CLIPS)
    rule = Rule(rule_id="rule_1", category="person", effect=BLUR, time_range=r(8, 12))
    log.append(AddRule(request_id="r1", source="agent", rule=rule))
    log.append(MoveClip(request_id="r2", source="user", clip_id="b", index=0))
    # Pieces at 0-2 and 13-15; one range can't hold both, so it masks more, never less.
    assert log.state().rules[0].time_range == r(0, 15)


def test_a_whole_video_rule_stays_whole_video() -> None:
    log = OpLog(clips=CLIPS)
    rule = Rule(rule_id="rule_1", category="person", effect=BLUR)
    log.append(AddRule(request_id="r1", source="agent", rule=rule))
    log.append(RemoveClip(request_id="r2", source="user", clip_id="a"))
    assert log.state().rules[0].time_range is None


def test_a_rule_whose_clip_is_removed_goes_quiet_but_can_still_be_removed() -> None:
    log = OpLog(clips=CLIPS)
    rule = Rule(rule_id="rule_1", category="person", effect=BLUR, time_range=r(11, 12))
    log.append(AddRule(request_id="r1", source="agent", rule=rule))
    log.append(RemoveClip(request_id="r2", source="user", clip_id="b"))
    assert log.state().rules == []
    assert log.state().rule_provenance == {}
    with pytest.raises(ContractError, match="already exists"):
        log.append(AddRule(request_id="r3", source="agent", rule=rule))  # its id is still taken
    log.append(RemoveRule(request_id="r4", source="user", rule_id="rule_1"))
    log.undo("r5")  # the removal is undone: the rule is quiet again, not active
    assert log.state().rules == []
    log.undo("r6")  # the clip comes back, and the rule with it
    assert log.state().rules[0].time_range == r(11, 12)


def test_the_header_carries_the_clips() -> None:
    log = OpLog(clips=CLIPS)
    log.append(MoveClip(request_id="r1", source="user", clip_id="c", index=0))
    text = log.to_jsonl()
    assert text.splitlines()[0].startswith('{"schema_version": 2, "clips": [')
    again = OpLog.from_jsonl(text)
    assert again.clips == tuple(CLIPS)
    assert again.state() == log.state()


def test_a_single_video_header_lists_no_clips() -> None:
    assert OpLog().to_jsonl() == '{"schema_version": 2}\n'


def test_duplicate_clip_ids_in_the_header_are_refused() -> None:
    with pytest.raises(ContractError, match="twice"):
        OpLog(clips=[CLIPS[0], CLIPS[0]])
