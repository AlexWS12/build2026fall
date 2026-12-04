"""Contract schema_version 3 (F-63, D-037): the ``set_background`` op kind and
``TimelineState.background``. A log is only written as version 3 once it holds one."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from vibe.contract import (
    OP_ADAPTER,
    AddClip,
    AddMask,
    ApplyLook,
    BackgroundEffect,
    ClipLength,
    ContractError,
    Effect,
    MoveClip,
    OpLog,
    RemoveClip,
    SetBackground,
    TimeRange,
    Undo,
    fold,
)
from vibe.contract.ops import version_needed
from vibe.contract.schema import EXAMPLES_DIR
from vibe.storage import Storage

BLUR = BackgroundEffect(type="blur")
GREEN = BackgroundEffect(type="color", color="#00b140")
BLACK = BackgroundEffect(type="color", color="#000000")


def background(
    request_id: str,
    effect: BackgroundEffect | None = BLUR,
    time_range: TimeRange | None = None,
) -> SetBackground:
    return SetBackground(
        request_id=request_id, source="agent", effect=effect, time_range=time_range
    )


def spans(log: OpLog) -> list[tuple[float, float | None, str | None, str]]:
    return [
        (s.start, s.end, s.effect.color or s.effect.type, s.request_id)
        for s in log.state().background
    ]


# --- The op ---------------------------------------------------------------------------------


def test_the_op_defaults_to_keeping_people() -> None:
    op = background("r_1")
    assert op.kind == "set_background" and op.keep == "person"
    line = json.loads(OP_ADAPTER.dump_json(op, exclude_none=True))
    assert line["effect"] == {"type": "blur"} and "time_range" not in line
    assert OP_ADAPTER.validate_json(json.dumps(line)) == op


@pytest.mark.parametrize(
    "effect",
    [
        {"type": "color"},  # a colour needs its colour
        {"type": "color", "color": "green"},  # names are the planner's job, not the contract's
        {"type": "color", "color": "#00B140"},  # lowercase only, so one colour has one spelling
        {"type": "color", "color": "#00b14"},
        {"type": "color", "color": "#000000", "strength": 0.5},
        {"type": "blur", "color": "#000000"},
        {"type": "blur", "strength": 2},
        {"type": "pixelate"},
        {"type": "box"},
    ],
)
def test_a_bad_background_effect_is_refused(effect: dict) -> None:
    with pytest.raises(ValidationError):
        BackgroundEffect.model_validate(effect)


def test_keep_must_name_a_label() -> None:
    with pytest.raises(ValidationError):
        SetBackground(request_id="r", source="agent", keep="", effect=BLUR)


# --- Fold -----------------------------------------------------------------------------------


def test_later_ops_paint_over_earlier_ones_and_null_restores() -> None:
    log = OpLog()
    log.append(background("r_1"))  # blur everywhere
    log.append(background("r_2", GREEN, TimeRange(start=0, end=10)))
    log.append(background("r_3", None, TimeRange(start=20, end=25)))  # restored there
    assert spans(log) == [
        (0, 10, "#00b140", "r_2"),
        (10, 20, "blur", "r_1"),
        (25, None, "blur", "r_1"),
    ]
    state = log.state()
    assert state.background_at(5).effect == GREEN
    assert state.background_at(22) is None
    assert state.background_at(30).effect == BLUR
    assert all(s.keep == "person" for s in state.background)


def test_undo_takes_a_background_edit_back() -> None:
    log = OpLog()
    log.append(background("r_1", BLACK))
    log.append(background("r_2", None))
    assert log.state().background == []
    log.undo("r_u")
    assert spans(log) == [(0, None, "#000000", "r_1")]
    log.undo("r_u2")
    assert log.state().background == []


def test_background_is_independent_of_masks() -> None:
    log = OpLog()
    log.append(
        AddMask(request_id="r_1", source="agent", targets=["trk_1"], effect=Effect(type="box"))
    )
    log.append(background("r_2"))
    state = log.state()
    assert set(state.masks) == {"trk_1"} and len(state.background) == 1


def test_a_background_range_moves_with_its_clip() -> None:
    clips = [ClipLength(clip_id="a", duration=10), ClipLength(clip_id="b", duration=5)]
    log = OpLog(clips=clips)
    log.append(background("r_1", GREEN, TimeRange(start=2, end=4)))  # inside clip a
    log.append(MoveClip(request_id="r_2", source="user", clip_id="a", index=1))
    assert spans(log) == [(7, 9, "#00b140", "r_1")]
    log.append(RemoveClip(request_id="r_3", source="user", clip_id="a"))
    assert log.state().background == []
    log.append(AddClip(request_id="r_4", source="user", clip_id="c", duration=3, index=0))
    assert log.state().background == []
    log.undo("r_u")
    log.undo("r_u2")
    assert spans(log) == [(7, 9, "#00b140", "r_1")]


def test_fold_without_background_ops_has_none() -> None:
    assert fold([]).background == []


# --- Versions -------------------------------------------------------------------------------


def test_version_needed() -> None:
    assert version_needed([]) == 1
    assert version_needed(["add_mask", "cut"]) == 1
    assert version_needed(["apply_look"]) == 2
    assert version_needed(["apply_look", "set_background"]) == 3


def test_a_log_is_written_as_3_only_once_it_holds_a_background_edit() -> None:
    log = OpLog()
    log.append(AddMask(request_id="r_1", source="agent", targets=["t"], effect=Effect(type="blur")))
    assert log.to_jsonl().startswith('{"schema_version": 2}\n')
    log.append(background("r_2"))
    text = log.to_jsonl()
    assert text.startswith('{"schema_version": 3}\n')
    again = OpLog.from_jsonl(text)
    assert again.version == 3
    assert again.ops == log.ops and again.state() == log.state()


def test_an_undone_background_edit_keeps_version_3() -> None:
    """The op stays in the log after undo, and only version 3 can hold it."""
    log = OpLog()
    log.append(background("r_1"))
    log.undo("r_u")
    assert log.to_jsonl().startswith('{"schema_version": 3}\n')


@pytest.mark.parametrize("version", [1, 2])
def test_an_older_log_holding_a_background_edit_is_refused(version: int) -> None:
    line = OP_ADAPTER.dump_json(background("r_1"), exclude_none=True).decode()
    with pytest.raises(ContractError, match=f"schema_version {version} but holds set_background"):
        OpLog.from_jsonl(json.dumps({"schema_version": version}) + "\n" + line + "\n")


def test_a_version_1_log_holding_a_look_still_names_version_2() -> None:
    sha = "a" * 64
    look = ApplyLook(request_id="r_1", source="user", code_sha256=sha, description="sepia")
    line = OP_ADAPTER.dump_json(look, exclude_none=True).decode()
    with pytest.raises(ContractError, match="which needs schema_version 2"):
        OpLog.from_jsonl('{"schema_version": 1}\n' + line + "\n")


def test_the_background_example() -> None:
    text = (EXAMPLES_DIR / "blur_background.jsonl").read_text(encoding="utf-8")
    log = OpLog.from_jsonl(text)
    assert log.version == 3
    assert spans(log) == [
        (0, 10, "#00b140", "r_2"),
        (10, 20, "blur", "r_1"),
        (25, None, "blur", "r_1"),
    ]


def test_the_state_schema_has_background() -> None:
    from vibe.contract import TimelineState

    assert "background" in TimelineState.model_json_schema()["properties"]
    assert TimelineState.model_validate({"schema_version": 2}).background == []


# --- Storage: a project keeps its version until it gets a background edit -------------------


@pytest.fixture
def store(tmp_path: Path) -> Storage:
    return Storage(tmp_path / "data")


@pytest.fixture
def clip(tmp_path: Path) -> Path:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"bytes only")
    return path


def test_a_project_is_rewritten_as_version_3_when_it_gets_a_background_edit(
    store: Storage, clip: Path
) -> None:
    project = store.create_project(clip)
    project.append(
        AddMask(request_id="r_1", source="agent", targets=["t"], effect=Effect(type="blur"))
    )
    assert project.timeline_path.read_text(encoding="utf-8").startswith('{"schema_version": 2}\n')

    project.append(background("r_2", GREEN))
    text = project.timeline_path.read_text(encoding="utf-8")
    assert text.splitlines()[0] == '{"schema_version": 3}'
    reopened = store.open_project(project.id)
    assert reopened.log().version == 3
    assert [op.kind for op in reopened.log()] == ["add_mask", "set_background"]

    project.append(Undo(request_id="r_3", source="user", undo_request_id="r_2"))  # appended
    text = project.timeline_path.read_text(encoding="utf-8")
    assert text.startswith('{"schema_version": 3}\n') and text.count("\n") == 4
    assert store.open_project(project.id).state().background == []


def test_a_version_1_project_goes_straight_to_version_3(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    project.timeline_path.write_text('{"schema_version": 1}\n', encoding="utf-8")
    project.append(background("r_1"))
    assert project.timeline_path.read_text(encoding="utf-8").startswith('{"schema_version": 3}\n')
    assert store.open_project(project.id).state().background[0].effect == BLUR
