"""F-05: plan validation against the tool registry (the draft one until F-06 lands)."""

from vibe.agent import Plan, ToolCall, validate_plan
from vibe.toolbox import TOOLS


def plan(*calls: tuple[str, str, dict]) -> Plan:
    return Plan(calls=tuple(ToolCall(step_id=s, tool=t, args=a) for s, t, a in calls))


FIND_FACES = ("s1", "find_objects", {"label": "face"})


def test_two_keeps_in_one_plan_are_refused_because_only_their_overlap_would_stay() -> None:
    p = plan(
        ("s1", "keep_range", {"time_range": {"start": 10, "end": 20}}),
        ("s2", "keep_range", {"time_range": {"start": 30, "end": 40}}),
    )

    errors = validate_plan(p, TOOLS)

    assert len(errors) == 1
    assert "more than one keep_range" in errors[0]


def test_one_keep_with_other_edits_is_valid() -> None:
    p = plan(
        ("s1", "keep_range", {"time_range": {"start": 10, "end": 20}}),
        ("s2", "mute", {}),
    )

    assert validate_plan(p, TOOLS) == []


def test_undo_alone_is_a_valid_plan() -> None:
    assert validate_plan(plan(("s1", "undo", {})), TOOLS) == []
    assert validate_plan(plan(("s1", "redo", {})), TOOLS) == []


def test_undo_next_to_another_call_is_refused() -> None:
    errors = validate_plan(plan(("s1", "undo", {}), ("s2", "mute", {})), TOOLS)

    assert len(errors) == 1
    assert "undo or redo next to another call" in errors[0]


def test_a_valid_plan_has_no_errors() -> None:
    p = plan(
        FIND_FACES,
        ("s2", "resolve_time", {"phrase": "first half"}),
        (
            "s3",
            "add_mask",
            {
                "targets": {"$ref": "s1"},
                "effect": {"type": "blur"},
                "time_range": {"$ref": "s2"},
            },
        ),
    )

    assert validate_plan(p, TOOLS) == []


def test_unknown_tool_is_an_error() -> None:
    errors = validate_plan(plan(("s1", "explode", {})), TOOLS)

    assert any("unknown tool 'explode'" in e for e in errors)


def test_bad_arguments_are_an_error() -> None:
    errors = validate_plan(plan(("s1", "cut_range", {"time_range": {"start": 5, "end": 1}})), TOOLS)

    assert any("s1 (cut_range)" in e for e in errors)


def test_unexpected_argument_is_an_error() -> None:
    errors = validate_plan(plan(("s1", "mute", {"time_range": None, "volume": 0})), TOOLS)

    assert any("volume" in e for e in errors)


def test_ref_to_a_later_or_missing_step_is_an_error() -> None:
    errors = validate_plan(
        plan(
            ("s1", "add_mask", {"targets": {"$ref": "s2"}, "effect": {"type": "blur"}}),
            ("s2", "find_objects", {"label": "face"}),
            ("s3", "cut_range", {"time_range": {"$ref": "nope"}}),
        ),
        TOOLS,
    )

    assert any("s1" in e and "'s2'" in e for e in errors)
    assert any("s3" in e and "'nope'" in e for e in errors)


def test_ref_of_the_wrong_type_is_an_error() -> None:
    errors = validate_plan(
        plan(FIND_FACES, ("s2", "cut_range", {"time_range": {"$ref": "s1"}})), TOOLS
    )

    assert any("track_ids" in e and "time_range" in e for e in errors)


def test_ref_on_an_argument_that_takes_no_refs_is_an_error() -> None:
    errors = validate_plan(
        plan(FIND_FACES, ("s2", "find_objects", {"label": {"$ref": "s1"}})), TOOLS
    )

    assert any("label" in e for e in errors)


def test_duplicate_step_ids_are_an_error() -> None:
    errors = validate_plan(plan(FIND_FACES, ("s1", "mute", {})), TOOLS)

    assert any("duplicate step_id 's1'" in e for e in errors)


def test_a_plan_with_no_edit_call_is_an_error() -> None:
    errors = validate_plan(plan(FIND_FACES), TOOLS)

    assert any("no edit" in e for e in errors)


def test_literal_mask_targets_are_an_error() -> None:
    errors = validate_plan(
        plan(("s1", "add_mask", {"targets": ["t1"], "effect": {"type": "blur"}})), TOOLS
    )

    assert any("'targets' must be a $ref" in e for e in errors)


FIND_DOGS = ("s1", "find_on_screen", {"label": "dog"})


def test_a_time_ranges_ref_fills_a_cut_ranges_argument() -> None:
    p = plan(FIND_DOGS, ("s2", "cut_ranges", {"time_ranges": {"$ref": "s1"}}))

    assert validate_plan(p, TOOLS) == []


def test_a_time_ranges_ref_cant_fill_a_time_range_argument() -> None:
    errors = validate_plan(
        plan(FIND_DOGS, ("s2", "cut_range", {"time_range": {"$ref": "s1"}})), TOOLS
    )

    assert len(errors) == 1
    assert "'time_range' needs time_range, but 's1' returns time_ranges" in errors[0]


def test_a_time_range_ref_cant_fill_a_cut_ranges_argument() -> None:
    errors = validate_plan(
        plan(
            ("s1", "find_speech", {"text": "budget"}),
            ("s2", "cut_ranges", {"time_ranges": {"$ref": "s1"}}),
        ),
        TOOLS,
    )

    assert len(errors) == 1
    assert "'time_ranges' needs time_ranges, but 's1' returns time_range" in errors[0]


def test_a_cut_ranges_needs_at_least_one_range() -> None:
    errors = validate_plan(plan(("s1", "cut_ranges", {"time_ranges": []})), TOOLS)

    assert any("s1 (cut_ranges)" in e for e in errors)
