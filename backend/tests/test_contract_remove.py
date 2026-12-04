"""Contract schema_version 4 (F-16, D-038): the ``remove`` effect. A log is only written as
version 4 once an op uses it; versions 1 to 3 are still read, and refused if they hold one."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from vibe.contract import (
    OP_ADAPTER,
    READABLE_VERSIONS,
    SCHEMA_VERSION,
    AddMask,
    AddRule,
    ApplyLook,
    BackgroundEffect,
    ContractError,
    Effect,
    OpLog,
    Rule,
    SetBackground,
    SetEffect,
    TimeRange,
    Undo,
    fold,
)
from vibe.contract.ops import op_version, ops_version_needed
from vibe.contract.schema import EXAMPLES_DIR
from vibe.storage import Storage

REMOVE = Effect(type="remove")
BLUR = Effect(type="blur")


def mask(request_id: str, effect: Effect = REMOVE, targets=("trk_1",)) -> AddMask:
    return AddMask(request_id=request_id, source="agent", targets=list(targets), effect=effect)


def line(op: object) -> str:
    return OP_ADAPTER.dump_json(op, exclude_none=True).decode()  # type: ignore[arg-type]


def test_reads_1_to_4_and_names_4_as_the_newest() -> None:
    assert SCHEMA_VERSION == 4
    assert READABLE_VERSIONS == (1, 2, 3, 4)
    assert fold([]).schema_version == 4
    assert OpLog().to_jsonl() == '{"schema_version": 2}\n'  # nothing that needs more


def test_op_versions() -> None:
    assert op_version(mask("r", BLUR)) == 1
    assert op_version(mask("r")) == 4
    effect = SetEffect(request_id="r", source="user", targets=["t"], effect=REMOVE)
    assert op_version(effect) == 4
    look = ApplyLook(request_id="r", source="agent", code_sha256="a" * 64, description="x")
    assert op_version(look) == 2
    background = SetBackground(request_id="r", source="agent", effect=BackgroundEffect(type="blur"))
    assert op_version(background) == 3
    assert ops_version_needed([]) == 1
    assert ops_version_needed([look, mask("r")]) == 4


def test_a_log_is_written_as_4_only_once_it_removes_something() -> None:
    log = OpLog()
    log.append(mask("r_1", BLUR))
    assert log.to_jsonl().startswith('{"schema_version": 2}\n')
    log.append(mask("r_2"))
    text = log.to_jsonl()
    assert text.startswith('{"schema_version": 4}\n')
    assert json.loads(text.splitlines()[2])["effect"] == {"type": "remove", "padding": 0.15}
    again = OpLog.from_jsonl(text)
    assert again.version == 4
    assert again.ops == log.ops and again.state() == log.state()
    assert again.state().masks["trk_1"][0].effect.type == "remove"


def test_changing_an_effect_to_remove_needs_4_too() -> None:
    log = OpLog([mask("r_1", BLUR)])
    log.append(SetEffect(request_id="r_2", source="user", targets=["trk_1"], effect=REMOVE))
    assert log.written_version == 4


def test_an_undone_removal_keeps_version_4() -> None:
    log = OpLog([mask("r_1")])
    log.undo("r_u")
    assert log.to_jsonl().startswith('{"schema_version": 4}\n')
    assert log.state().masks == {}


@pytest.mark.parametrize("version", [1, 2, 3])
def test_an_older_log_holding_a_removal_is_refused(version: int) -> None:
    text = json.dumps({"schema_version": version}) + "\n" + line(mask("r_1")) + "\n"
    with pytest.raises(
        ContractError,
        match=f"schema_version {version} but holds add_mask \\(remove\\), which needs "
        "schema_version 4",
    ):
        OpLog.from_jsonl(text)


@pytest.mark.parametrize("version", [1, 2, 3, 4])
def test_every_readable_version_round_trips(version: int) -> None:
    """Each version with what it may hold: written back as the lowest version that holds it."""
    ops: list = [mask("r_1", BLUR)]
    if version >= 2:
        ops.append(
            ApplyLook(request_id="r_2", source="agent", code_sha256="b" * 64, description="x")
        )
    if version >= 3:
        ops.append(
            SetBackground(request_id="r_3", source="agent", effect=BackgroundEffect(type="blur"))
        )
    if version >= 4:
        ops.append(mask("r_4", targets=("trk_2",)))
    text = json.dumps({"schema_version": version}) + "\n" + "".join(line(o) + "\n" for o in ops)

    log = OpLog.from_jsonl(text)

    assert log.version == version
    assert log.written_version == max(2, version)
    again = OpLog.from_jsonl(log.to_jsonl())
    assert again.ops == log.ops and again.state() == log.state()


def test_a_version_3_log_gets_a_removal_and_is_written_as_4() -> None:
    background = SetBackground(
        request_id="r_1", source="agent", effect=BackgroundEffect(type="blur")
    )
    log = OpLog.from_jsonl('{"schema_version": 3}\n' + line(background) + "\n")
    log.append(mask("r_2"))
    assert json.loads(log.to_jsonl().splitlines()[0]) == {"schema_version": 4}


def test_a_standing_rule_cannot_remove() -> None:
    with pytest.raises(ValidationError, match="can't remove"):
        Rule(category="person", effect=REMOVE)
    bad = {
        "kind": "add_rule",
        "request_id": "r",
        "source": "agent",
        "rule": {"category": "person", "effect": {"type": "remove"}},
    }
    with pytest.raises(ValidationError):
        OP_ADAPTER.validate_python(bad)
    assert AddRule(request_id="r", source="agent", rule=Rule(category="face", effect=BLUR))


def test_a_removal_is_a_mask_in_the_state() -> None:
    """Painted like any mask: later ops win over their range, and it's undone the same way."""
    log = OpLog([mask("r_1")])
    log.append(
        AddMask(
            request_id="r_2",
            source="user",
            targets=["trk_1"],
            effect=BLUR,
            time_range=TimeRange(start=10, end=20),
        )
    )
    spans = [(s.start, s.end, s.effect.type) for s in log.state().masks["trk_1"]]
    assert spans == [(0, 10, "remove"), (10, 20, "blur"), (20, None, "remove")]


def test_the_remove_example() -> None:
    log = OpLog.from_jsonl((EXAMPLES_DIR / "remove_person.jsonl").read_text(encoding="utf-8"))
    assert log.version == 4
    spans = [(s.start, s.end, s.effect.type) for s in log.state().masks["trk_2"]]
    assert spans == [(0, 20, "remove"), (20, 25, "box"), (25, None, "remove")]


def test_older_examples_still_load_at_their_versions() -> None:
    versions = {
        p.stem: OpLog.from_jsonl(p.read_text(encoding="utf-8")).version
        for p in EXAMPLES_DIR.glob("*.jsonl")
    }
    assert versions["blur_first_half"] == 1
    assert versions["old_film_look"] == 2
    assert versions["blur_background"] == 3
    assert versions["remove_person"] == 4


# --- Storage: a project keeps its version until it removes something -----------------------


@pytest.fixture
def store(tmp_path: Path) -> Storage:
    return Storage(tmp_path / "data")


@pytest.fixture
def clip(tmp_path: Path) -> Path:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"bytes only")
    return path


def test_a_project_is_rewritten_as_version_4_when_it_removes_something(
    store: Storage, clip: Path
) -> None:
    project = store.create_project(clip)
    project.append(mask("r_1", BLUR))
    assert project.timeline_path.read_text(encoding="utf-8").startswith('{"schema_version": 2}\n')

    project.append(mask("r_2"))
    text = project.timeline_path.read_text(encoding="utf-8")
    assert text.splitlines()[0] == '{"schema_version": 4}'
    reopened = store.open_project(project.id)
    assert reopened.log().version == 4
    assert [s.effect.type for s in reopened.state().masks["trk_1"]] == ["remove"]

    project.append(Undo(request_id="r_3", source="user", undo_request_id="r_2"))  # appended
    text = project.timeline_path.read_text(encoding="utf-8")
    assert text.startswith('{"schema_version": 4}\n') and text.count("\n") == 4


def test_a_version_3_project_goes_to_4(store: Storage, clip: Path) -> None:
    project = store.create_project(clip)
    background = SetBackground(
        request_id="r_1", source="agent", effect=BackgroundEffect(type="blur")
    )
    project.append(background)
    assert project.timeline_path.read_text(encoding="utf-8").startswith('{"schema_version": 3}\n')
    project.append(mask("r_2"))
    assert project.timeline_path.read_text(encoding="utf-8").startswith('{"schema_version": 4}\n')
    assert store.open_project(project.id).state().background
