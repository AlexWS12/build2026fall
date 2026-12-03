"""F-66: planning "blur this" when the user pointed at something. No GPU, no network."""

from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from vibe.agent import Clarify, Plan, Turn, plan_request, validate_plan
from vibe.agent.llm import reply_schema, system_prompt
from vibe.agent.planner import NEEDS_SELECTION, SELECTION_UNUSED
from vibe.agent.templates import parse, points_at_something
from vibe.toolbox import TOOLS, ToolSpec, with_selection

SELECTED = {"$ref": "s1"}


def calls(result: object) -> list[tuple[str, dict[str, Any]]]:
    assert isinstance(result, Plan), result
    return [(c.tool, dict(c.args)) for c in result.calls]


class FakeLlm:
    """Returns one canned reply and records the tools it was offered."""

    def __init__(self, reply: Mapping[str, Any]) -> None:
        self.reply, self.offered = reply, None

    def plan(
        self,
        request: str,
        tools: Mapping[str, ToolSpec],
        error: str | None,
        history: Sequence[Turn] = (),
    ) -> Mapping[str, Any]:
        self.offered = set(tools)
        return self.reply


# --- Templates --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "effect"),
    [
        ("blur this", "blur"),
        ("blur him", "blur"),
        ("pixelate her", "pixelate"),
        ("box out that car", "box"),
        ("black box them", "box"),
        ("hide the selected one", "blur"),
        ("Please blur what I pointed at.", "blur"),
        ("blur the person in there", "blur"),
        ("blur whoever's in the box", "blur"),
        ("pixelate whoever is in it", "pixelate"),
        ("hide what's in my box", "blur"),
        ("box out the car in there", "box"),
        ("blur that guy in the selection", "blur"),
    ],
)
def test_masking_what_was_pointed_at_plans_selected_targets(text: str, effect: str) -> None:
    assert calls(plan_request(text, selection=True)) == [
        ("selected_targets", {}),
        ("add_mask", {"targets": SELECTED, "effect": {"type": effect}, "while_tracked": True}),
    ]


def test_a_time_is_kept() -> None:
    [_, (_, args)] = calls(plan_request("blur him from 0:10 to 0:30", selection=True))
    assert args["time_range"] == {"start": 10, "end": 30}


def test_a_time_phrase_goes_through_resolve_time() -> None:
    planned = calls(plan_request("pixelate this for the first half", selection=True))
    assert [tool for tool, _ in planned] == ["selected_targets", "resolve_time", "add_mask"]


def test_it_joins_other_edits_in_one_plan() -> None:
    planned = calls(plan_request("blur him and mute the audio", selection=True))
    assert [tool for tool, _ in planned] == ["selected_targets", "add_mask", "mute"]


def test_without_a_selection_the_template_doesnt_match() -> None:
    assert parse("blur him") is None
    assert parse("blur him", selected=True) is not None


@pytest.mark.parametrize("text", ["blur him in red", "blur this person on the left"])
def test_words_after_it_that_arent_a_time_are_not_guessed(text: str) -> None:
    assert parse(text, selected=True) is None


def test_plain_requests_are_unchanged() -> None:
    assert parse("blur faces", selected=True) == parse("blur faces")
    assert not points_at_something("blur faces")


# --- Planner: asking instead of guessing --------------------------------------------------------


@pytest.mark.parametrize("text", ["blur him", "pixelate this until 0:30", "mute it and blur her"])
def test_pointing_words_without_a_selection_ask_to_point_first(text: str) -> None:
    llm = FakeLlm({"calls": []})
    result = plan_request(text, llm=llm)
    assert isinstance(result, Clarify) and result.reason == NEEDS_SELECTION
    assert "Point out" in result.question
    assert llm.offered is None  # no model guesses who "him" is


def test_a_selection_the_request_doesnt_use_is_asked_about() -> None:
    result = plan_request("mute 0:10 to 0:20", selection=True)
    assert isinstance(result, Clarify) and result.reason == SELECTION_UNUSED


def test_an_llm_plan_that_ignores_the_selection_is_asked_about() -> None:
    reply = {"calls": [{"step_id": "s1", "tool": "find_objects", "args": {"label": "face"}}]}
    reply["calls"].append(
        {
            "step_id": "s2",
            "tool": "add_mask",
            "args": {"targets": {"$ref": "s1"}, "effect": {"type": "blur"}},
        }
    )
    result = plan_request(
        "make the guy with the hat unrecognisable", llm=FakeLlm(reply), selection=True
    )
    assert isinstance(result, Clarify) and result.reason == SELECTION_UNUSED


def test_the_llm_is_offered_selected_targets_only_with_a_selection() -> None:
    reply = {
        "calls": [
            {"step_id": "s1", "tool": "selected_targets", "args": {}},
            {
                "step_id": "s2",
                "tool": "add_mask",
                "args": {"targets": {"$ref": "s1"}, "effect": {"type": "blur"}},
            },
        ]
    }
    llm = FakeLlm(reply)
    result = plan_request("make the guy with the hat unrecognisable", llm=llm, selection=True)
    assert isinstance(result, Plan) and "selected_targets" in (llm.offered or set())

    without = FakeLlm({"clarify": "Who?", "calls": []})
    plan_request("make the guy with the hat unrecognisable", llm=without)
    assert "selected_targets" not in (without.offered or set())


# --- The LLM prompt and schema ------------------------------------------------------------------


def test_the_pointing_rule_is_only_in_the_prompt_with_a_selection() -> None:
    assert "selected_targets gives those targets" in system_prompt(with_selection(TOOLS))
    assert "selected_targets" not in system_prompt(TOOLS)


def test_the_schema_accepts_a_selected_targets_call() -> None:
    schema = reply_schema(with_selection(TOOLS))
    assert "selected_targets" in str(schema)
    plan = Plan.model_validate(
        {
            "calls": [
                {"step_id": "s1", "tool": "selected_targets", "args": {}},
                {
                    "step_id": "s2",
                    "tool": "add_mask",
                    "args": {"targets": {"$ref": "s1"}, "effect": {"type": "blur"}},
                },
            ]
        }
    )
    assert validate_plan(plan, with_selection(TOOLS)) == []
    assert validate_plan(plan, TOOLS) != []


def test_what_is_in_the_box_keeps_its_time() -> None:
    [_, (_, args)] = calls(plan_request("blur the person in the box until 0:30", selection=True))
    assert args["time_range"] == {"start": 0, "end": 30}


@pytest.mark.parametrize(
    "text", ["blur everyone in the box", "blur the people in there", "blur everything in it"]
)
def test_several_things_in_the_box_are_not_planned_as_the_one_selected(text: str) -> None:
    """A selection is one track: masking only it would leave the others in the box visible."""
    assert parse(text, selected=True) is None
    assert not isinstance(plan_request(text, selection=True), Plan)


def test_the_box_wording_without_a_selection_asks_to_point_first() -> None:
    result = plan_request("blur the person in there")
    assert isinstance(result, Clarify) and result.reason == NEEDS_SELECTION


def test_a_described_person_is_not_taken_for_the_selection() -> None:
    assert not points_at_something("blur the person in red")
    planned = calls(plan_request("blur the person in red"))
    assert planned[0][0] == "find_by_description"


def test_the_prompt_says_a_selection_is_one_target() -> None:
    assert "everyone in the box" in system_prompt(with_selection(TOOLS))
