"""F-16: "remove the man in red", "erase him", "remove the people" plan ``add_mask`` with the
``remove`` effect (no LLM), finding people like the blur templates do; "remove the people in the
background" is asked about (nobody knows who's background yet); and the requests that already
meant something else ("remove the background noise", "remove clip 2", "remove the mask") still
do."""

import pytest

from vibe.agent import Clarify, Plan, execute_plan, plan_request
from vibe.agent.describe import describe
from vibe.agent.planner import (
    BACKGROUND_PEOPLE,
    BACKGROUND_PEOPLE_QUESTION,
    NEEDS_SELECTION,
    REMOVE_WHO_QUESTION,
)
from vibe.agent.templates import is_background_people, parse
from vibe.contract import OpLog, Track

REMOVE = {"type": "remove"}


def calls(text: str, selected: bool = False) -> list[tuple[str, dict]]:
    plan = parse(text, selected=selected)
    assert plan is not None, f"no template matched {text!r}"
    return [(c.tool, c.args) for c in plan.calls]


def described(description: str, **more: object) -> list[tuple[str, dict]]:
    mask = {"targets": {"$ref": "s1"}, "effect": REMOVE, "while_tracked": True}
    return [
        # Sure matches only: removing isn't a privacy mask, so unsure people are left alone.
        ("find_by_description", {"label": "person", "description": description, "unsure": "leave"}),
        ("add_mask", mask | more),
    ]


@pytest.mark.parametrize(
    ("text", "description"),
    [
        ("remove the man in red", "in red"),
        ("Remove the man in red.", "in red"),
        ("please erase the woman in the red coat", "in the red coat"),
        ("get rid of the guy wearing a hat", "wearing a hat"),
        ("take out the person with the backpack", "with the backpack"),
        ("delete the girl dressed in blue", "dressed in blue"),
        ("remove the people in red", "in red"),
        ("remove everyone wearing sunglasses", "wearing sunglasses"),
        ("edit out the kid in yellow", "in yellow"),
    ],
)
def test_a_described_person_is_found_then_removed(text: str, description: str) -> None:
    assert calls(text) == described(description)


def test_a_time_after_the_description_is_the_range() -> None:
    assert calls("remove the man in red from 0:10 to 0:20") == described(
        "in red", time_range={"start": 10.0, "end": 20.0}
    )
    assert calls("erase the woman wearing a hat after 0:30") == described(
        "wearing a hat", time_range={"start": 30.0}
    )


def test_a_relative_time_goes_through_resolve_time() -> None:
    assert calls("remove the man in red for the first half") == [
        ("find_by_description", {"label": "person", "description": "in red", "unsure": "leave"}),
        ("resolve_time", {"phrase": "first half"}),
        ("add_mask", {"targets": {"$ref": "s1"}, "effect": REMOVE, "time_range": {"$ref": "s2"},
                      "while_tracked": True}),
    ]  # fmt: skip


@pytest.mark.parametrize(
    "text", ["remove the people", "remove everyone", "erase all the people", "remove everybody"]
)
def test_everyone_is_found_by_the_person_detector(text: str) -> None:
    assert calls(text) == [
        ("find_objects", {"label": "person"}),
        ("add_mask", {"targets": {"$ref": "s1"}, "effect": REMOVE, "while_tracked": True}),
    ]


def test_everyone_except_someone_described() -> None:
    assert calls("remove everyone except the person in red") == [
        ("find_by_description", {"label": "person", "description": "in red", "exclude": True}),
        ("add_mask", {"targets": {"$ref": "s1"}, "effect": REMOVE}),
    ]


@pytest.mark.parametrize(
    "text",
    ["erase him", "remove this", "remove her", "get rid of that guy", "remove the selected one"],
)
def test_what_was_pointed_at_is_removed(text: str) -> None:
    assert calls(text, selected=True) == [
        ("selected_targets", {}),
        ("add_mask", {"targets": {"$ref": "s1"}, "effect": REMOVE, "while_tracked": True}),
    ]


def test_pointing_with_a_time() -> None:
    assert calls("erase him after 0:30", selected=True)[-1] == (
        "add_mask",
        {"targets": {"$ref": "s1"}, "effect": REMOVE, "time_range": {"start": 30.0},
         "while_tracked": True},
    )  # fmt: skip


@pytest.mark.parametrize("text", ["erase him", "remove this", "get rid of her after 0:30"])
def test_without_a_selection_it_asks_to_point(text: str) -> None:
    result = plan_request(text)
    assert isinstance(result, Clarify) and result.reason == NEEDS_SELECTION


def test_a_removal_joins_other_clauses() -> None:
    assert [t for t, _ in calls("blur faces and erase the man in red")] == [
        "find_objects",
        "add_mask",
        "find_by_description",
        "add_mask",
    ]


# --- Asked about ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "remove the people in the background",
        "Remove the people in the background, please",
        "remove the background people",
        "erase everyone in the background",
        "get rid of the people behind me",
        "remove the people in the back",
        "remove the other people",
        "remove the people walking by",
        "remove the people in the background from 0:10 to 0:20",
    ],
)
def test_the_people_in_the_background_are_asked_about(text: str) -> None:
    assert parse(text) is None
    assert is_background_people(text)
    for selection in (False, True):
        result = plan_request(text, selection=selection)
        assert isinstance(result, Clarify)
        assert (result.reason, result.question) == (BACKGROUND_PEOPLE, BACKGROUND_PEOPLE_QUESTION)


@pytest.mark.parametrize("text", ["remove the man", "remove the person", "erase the woman"])
def test_someone_not_picked_out_is_asked_about(text: str) -> None:
    assert parse(text) is None
    result = plan_request(text)
    assert isinstance(result, Clarify) and result.question == REMOVE_WHO_QUESTION


@pytest.mark.parametrize(
    "text",
    [
        "remove the man in the background",  # where, not how they look
        "remove the man on the left",
        "remove the man in red and the person in blue",  # a second target: asked
    ],
)
def test_no_description_no_guess(text: str) -> None:
    assert parse(text) is None


# --- Not stolen -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "tools"),
    [
        ("remove the background noise", ["denoise"]),
        ("remove the noise", ["denoise"]),
        ("remove the typing", ["isolate_voice"]),
        ("remove clip 2", ["remove_clip"]),
        ("remove the second clip", ["remove_clip"]),
        ("remove the last clip", ["remove_clip"]),
        ("delete clip 3", ["remove_clip"]),
        ("remove 0:10 to 0:20", ["cut_range"]),
        ("remove the silences", ["find_silences", "cut_ranges"]),
        ("remove the background blur", ["restore_background"]),
        ("cut every part with the person in red", ["find_on_screen", "cut_ranges"]),
        ("blur the man in red", None),  # unchanged: not a template before either
    ],
)
def test_other_remove_requests_are_unchanged(text: str, tools: list[str] | None) -> None:
    plan = parse(text)
    if tools is None:
        assert plan is None
    else:
        assert plan is not None and [c.tool for c in plan.calls] == tools
        assert all(c.args.get("effect") != REMOVE for c in plan.calls)


@pytest.mark.parametrize(
    "text", ["remove the mask", "remove the blur", "remove the background", "remove this clip"]
)
def test_other_remove_requests_are_still_not_planned(text: str) -> None:
    assert parse(text) is None
    assert parse(text, selected=True) is None
    result = plan_request(text)
    assert isinstance(result, Clarify)
    assert result.reason not in (BACKGROUND_PEOPLE, NEEDS_SELECTION)


def test_remove_this_clip_still_asks_which_clip() -> None:
    result = plan_request("remove this clip")
    assert isinstance(result, Clarify) and "Which clip?" in result.question


# --- What the chat says -----------------------------------------------------------------------


def track(track_id: str, label: str) -> Track:
    keyframes = [
        {"t": t, "box": (0.3, 0.2, 0.6, 0.9), "conf": 0.9, "state": "detected"} for t in (0, 90)
    ]
    return Track.model_validate(
        {"track_id": track_id, "label": label, "source": "detector", "keyframes": keyframes}
    )


def test_removing_people_says_what_the_export_will_do() -> None:
    log = OpLog()
    plan = plan_request("remove the people")
    assert isinstance(plan, Plan)
    done = execute_plan(
        plan, log, request_id="r_1", duration=90.0, tracks=[track("trk_1", "person")]
    )
    assert done.ok
    reply = describe(plan, done)
    assert reply.startswith("Removed 1 person, each while on screen (the whole video).")
    assert "fills where they were with the background" in reply
    [span] = log.state().masks["trk_1"]
    assert span.effect.type == "remove"
