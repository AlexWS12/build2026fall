"""F-21: "mute / cut where he says X" plans a ``find_speech`` step and edits its time range."""

import pytest

from vibe.agent import Plan, plan_request
from vibe.agent.templates import parse

FIND = {"$ref": "s1"}


@pytest.mark.parametrize(
    ("text", "said", "edit"),
    [
        ("mute where he says hola", "hola", "mute"),
        ("silence when they say 'hello world'", "hello world", "mute"),
        ("mute the word hola", "hola", "mute"),
        ("cut the part where she said hello world", "hello world", "cut_range"),
        ("please cut where I say um.", "um", "cut_range"),
    ],
)
def test_spoken_words_become_find_speech_then_the_edit(text: str, said: str, edit: str) -> None:
    plan = plan_request(text)  # also checks the plan against the real toolbox registry

    assert isinstance(plan, Plan)
    assert [c.model_dump() for c in plan.calls] == [
        {"step_id": "s1", "tool": "find_speech", "args": {"text": said}},
        {"step_id": "s2", "tool": edit, "args": {"time_range": FIND}},
    ]


def test_it_joins_other_timed_clauses() -> None:
    plan = parse("mute where he says hola and cut 0:10 to 0:20")

    assert plan is not None
    assert [c.tool for c in plan.calls] == ["find_speech", "mute", "cut_range"]


@pytest.mark.parametrize("text", ["mute where he says", 'mute the word ""'])
def test_missing_words_are_not_templated(text: str) -> None:
    assert parse(text) is None


def test_a_topic_is_not_searched_for_as_words() -> None:
    plan = parse("cut where she talks about the weather")  # F-21 topics: test_topic_templates
    assert plan is not None and "find_speech" not in [c.tool for c in plan.calls]


@pytest.mark.parametrize(
    "text",
    [
        "cut the part where she said goodbye in the last minute",
        "mute where he says hello from 0:30 to 0:50",
        "mute where he says hello 10 to 20",
        # F-12's thirds, and ends no grammar reads yet
        "mute where he says hello in the middle third",
        "mute where he says hello in the second third",
        "mute where he says hello until the end",
        "cut the part where she said goodbye before the end",
    ],
)
def test_a_time_after_the_words_is_asked_not_searched_for(text: str) -> None:
    assert parse(text) is None  # find_speech takes no range; the time isn't spoken words


@pytest.mark.parametrize("text", ["remove the words on the screen", "delete the word art overlay"])
def test_bare_the_words_x_never_plans_a_cut(text: str) -> None:
    plan = parse(text)
    assert plan is None or "find_speech" not in [c.tool for c in plan.calls]


def test_quoted_words_are_searched_even_with_a_time_word() -> None:
    plan = parse("mute where he says 'last call'")
    assert plan is not None and plan.calls[0].args == {"text": "last call"}


def test_a_polite_word_after_says_is_the_word_to_find() -> None:
    # Demo dry run bug 4: "thanks" was stripped as politeness, and the cut was asked about.
    from vibe.agent import Plan, plan_request

    plan = plan_request("cut where he says thanks")
    assert isinstance(plan, Plan)
    assert plan.calls[0].tool == "find_speech" and plan.calls[0].args == {"text": "thanks"}
    polite = plan_request("cut 0:10 to 0:20 thanks")
    assert isinstance(polite, Plan) and polite.calls[0].tool == "cut_range"
