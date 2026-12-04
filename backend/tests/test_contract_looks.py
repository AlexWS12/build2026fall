"""Contract schema_version 2 (D-035): the ``apply_look`` op kind and ``TimelineState.looks``
(F-65 phase 3), and reading version-1 logs, which every project made before it has."""

import json

import pytest
from pydantic import ValidationError

from vibe.contract import (
    OP_ADAPTER,
    READABLE_VERSIONS,
    SCHEMA_VERSION,
    AddClip,
    AddMask,
    ApplyLook,
    ClipLength,
    ContractError,
    Cut,
    Effect,
    MoveClip,
    OpLog,
    RemoveClip,
    TimeRange,
    fold,
)
from vibe.contract.schema import EXAMPLES_DIR

SEPIA = "0d3c6a7ad11934c65f10e5e6624fa79d7dc32537928c31cc3811b43ee6f2faaf"
GREY = "a" * 64

V1_LOG = (
    '{"schema_version": 1}\n'
    '{"kind": "add_mask", "op_id": "op_1", "request_id": "r_1", "source": "agent", '
    '"targets": ["trk_1"], "effect": {"type": "blur"}, "time_range": {"start": 0, "end": 15}}\n'
    '{"kind": "cut", "op_id": "op_2", "request_id": "r_2", "source": "user", '
    '"time_range": {"start": 2, "end": 3}}\n'
)


def look(request_id: str, sha: str = SEPIA, time_range: TimeRange | None = None) -> ApplyLook:
    return ApplyLook(
        request_id=request_id,
        source="agent",
        code_sha256=sha,
        description=f"look of {request_id}",
        time_range=time_range,
    )


# --- Versions -------------------------------------------------------------------------------


def test_writes_2_and_reads_1_to_4() -> None:
    # Version 3 (F-63, D-037) is only written once a set_background is in the log
    # (test_contract_background.py), and 4 (F-16, D-038) once an op uses the remove effect
    # (test_contract_remove.py); every other log is still written as 2.
    assert SCHEMA_VERSION == 4
    assert READABLE_VERSIONS == (1, 2, 3, 4)
    assert OpLog().to_jsonl() == '{"schema_version": 2}\n'
    assert fold([]).schema_version == SCHEMA_VERSION


def test_a_version_1_log_round_trips_through_version_2() -> None:
    old = OpLog.from_jsonl(V1_LOG)
    assert old.version == 1
    assert [op.kind for op in old] == ["add_mask", "cut"]

    text = old.to_jsonl()

    assert json.loads(text.splitlines()[0]) == {"schema_version": 2}
    again = OpLog.from_jsonl(text)
    assert again.version == 2
    assert again.ops == old.ops
    assert again.state() == old.state()
    assert old.state().looks == []


def test_a_version_2_log_with_looks_round_trips() -> None:
    log = OpLog()
    log.append(look("r_1"))
    log.append(look("r_2", GREY, TimeRange(start=1, end=2)))

    again = OpLog.from_jsonl(log.to_jsonl())

    assert again.version == 2
    assert again.ops == log.ops
    assert again.state() == log.state()
    line = json.loads(log.to_jsonl().splitlines()[1])
    assert line["kind"] == "apply_look" and line["code_sha256"] == SEPIA
    assert "time_range" not in line  # null is left out, like every other op


def test_a_version_1_log_holding_a_look_is_refused() -> None:
    text = V1_LOG + OP_ADAPTER.dump_json(look("r_3"), exclude_none=True).decode() + "\n"
    with pytest.raises(ContractError, match="schema_version 1 but holds apply_look"):
        OpLog.from_jsonl(text)


@pytest.mark.parametrize("version", [0, 5, 99, "2", True, None, 1.5])
def test_other_versions_are_refused(version: object) -> None:
    with pytest.raises(ContractError, match="schema_version"):
        OpLog.from_jsonl(json.dumps({"schema_version": version}) + "\n")


def test_a_look_can_be_added_to_a_log_read_as_version_1() -> None:
    log = OpLog.from_jsonl(V1_LOG)
    log.append(look("r_3"))

    text = log.to_jsonl()  # written as 2, so it reads back
    assert json.loads(text.splitlines()[0])["schema_version"] == 2
    assert OpLog.from_jsonl(text).state().looks[0].code_sha256 == SEPIA


def test_the_v1_examples_still_load() -> None:
    for path in EXAMPLES_DIR.glob("*.jsonl"):
        log = OpLog.from_jsonl(path.read_text(encoding="utf-8"))
        assert log.version in READABLE_VERSIONS
    assert OpLog.from_jsonl((EXAMPLES_DIR / "blur_first_half.jsonl").read_text()).version == 1


def test_the_look_example() -> None:
    log = OpLog.from_jsonl((EXAMPLES_DIR / "old_film_look.jsonl").read_text(encoding="utf-8"))
    looks = log.state().looks
    assert log.version == 2
    assert [(s.request_id, s.start, s.end) for s in looks] == [("r_2", 0, None), ("r_3", 0, 5)]


# --- The op ---------------------------------------------------------------------------------


@pytest.mark.parametrize("sha", ["", "abc", "A" * 64, "g" * 64, SEPIA + "0", "../" + "a" * 61])
def test_the_code_hash_must_be_a_sha256(sha: str) -> None:
    with pytest.raises(ValidationError):
        look("r_1", sha)


@pytest.mark.parametrize("description", ["", "x" * 501])
def test_a_look_says_what_it_is(description: str) -> None:
    with pytest.raises(ValidationError):
        ApplyLook(request_id="r", source="user", code_sha256=SEPIA, description=description)


def test_unknown_fields_are_refused() -> None:
    line = '{"kind": "apply_look", "request_id": "r", "source": "agent", '
    line += f'"code_sha256": "{SEPIA}", "description": "d", "code": "import os"}}'
    with pytest.raises(ValidationError):
        OP_ADAPTER.validate_json(line)


# --- Fold -----------------------------------------------------------------------------------


def test_looks_stack_in_log_order() -> None:
    state = fold([look("r_1"), look("r_2", GREY, TimeRange(start=2, end=4))])

    assert [(s.code_sha256, s.start, s.end) for s in state.looks] == [
        (SEPIA, 0, None),
        (GREY, 2, 4),
    ]
    assert [s.code_sha256 for s in state.looks_at(3)] == [SEPIA, GREY]  # the order they run
    assert [s.code_sha256 for s in state.looks_at(5)] == [SEPIA]
    assert state.looks[1].op_id and state.looks[1].request_id == "r_2"


def test_looks_leave_everything_else_alone() -> None:
    mask = AddMask(request_id="r_1", source="agent", targets=["t"], effect=Effect(type="blur"))
    cut = Cut(request_id="r_2", source="user", time_range=TimeRange(start=1, end=2))
    without = fold([mask, cut])
    state = fold([mask, cut, look("r_3")])
    assert state.model_copy(update={"looks": []}) == without


def test_undo_and_redo_take_a_look_back_and_bring_it_back() -> None:
    log = OpLog()
    log.append(look("r_1"))
    log.append(look("r_2", GREY))
    log.undo("r_u")
    assert [s.request_id for s in log.state().looks] == ["r_1"]
    log.redo("r_r")
    assert [s.request_id for s in log.state().looks] == ["r_1", "r_2"]


def test_looks_move_with_their_clips() -> None:
    clips = [ClipLength(clip_id="a", duration=4), ClipLength(clip_id="b", duration=6)]
    log = OpLog(clips=clips)
    log.append(look("r_1"))  # the whole video
    log.append(look("r_2", GREY, TimeRange(start=1, end=3)))  # inside clip a

    log.append(MoveClip(request_id="r_3", source="user", clip_id="a", index=1))
    state = log.state()
    assert [(s.request_id, s.start, s.end) for s in state.looks] == [
        ("r_1", 0, None),  # still the whole video
        ("r_2", 7, 9),  # a now plays from 6
    ]

    log.append(AddClip(request_id="r_4", source="user", clip_id="c", duration=2))
    assert log.state().looks[0].end is None  # covers the new clip too

    log.append(RemoveClip(request_id="r_5", source="user", clip_id="a"))
    assert [s.request_id for s in log.state().looks] == ["r_1"]  # r_2's clip is gone
    log.undo("r_u")
    assert [s.request_id for s in log.state().looks] == ["r_1", "r_2"]


def test_the_state_schema_has_looks() -> None:
    from vibe.contract import TimelineState

    assert "looks" in TimelineState.model_json_schema()["properties"]
    assert TimelineState.model_validate({"schema_version": 1}).looks == []  # an old state reads
