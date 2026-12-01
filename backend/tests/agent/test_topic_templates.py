"""F-21: "cut / mute where she talks about X" plans a ``find_topic`` step, then ``cut_ranges`` or
``mute_ranges`` on every stretch it finds, unless the request picks one ("the first time") or
says where to look."""

import pytest

from vibe.agent import Plan, plan_request
from vibe.agent.templates import parse
from vibe.agent.timeparse import TimeParseError


def calls(text: str) -> list[dict]:
    plan = plan_request(text)  # also checks the plan against the real toolbox registry
    assert isinstance(plan, Plan), plan
    return [c.model_dump() for c in plan.calls]


@pytest.mark.parametrize(
    ("text", "topic", "edit"),
    [
        ("cut where she talks about the weather", "the weather", "cut_ranges"),
        ("please cut the part where he's talking about his ex.", "his ex", "cut_ranges"),
        ("remove all the bits where they discuss money", "money", "cut_ranges"),
        ("delete the section when I spoke about work", "work", "cut_ranges"),
        ("cut the parts about the weather", "the weather", "cut_ranges"),
        ("mute where he talks about the surprise party", "the surprise party", "mute_ranges"),
        ("silence when they were talking about her job", "her job", "mute_ranges"),
    ],
)
def test_a_topic_becomes_find_topic_then_the_edit(text: str, topic: str, edit: str) -> None:
    assert calls(text) == [
        {"step_id": "s1", "tool": "find_topic", "args": {"topic": topic}},
        {"step_id": "s2", "tool": edit, "args": {"time_ranges": {"$ref": "s1"}}},
    ]


@pytest.mark.parametrize(
    ("text", "which"),
    [
        ("cut the first time he talks about money", 1),
        ("cut the 2nd time that they talk about the game", 2),
        ("mute the last time she talks about her trip", -1),
    ],
)
def test_the_nth_time_picks_one_stretch(text: str, which: int) -> None:
    assert calls(text)[0]["args"]["which"] == which


def test_a_time_phrase_after_the_topic_is_where_to_look() -> None:
    assert calls("cut where she talks about the weather in the first half") == [
        {"step_id": "s1", "tool": "resolve_time", "args": {"phrase": "first half"}},
        {
            "step_id": "s2",
            "tool": "find_topic",
            "args": {"topic": "the weather", "time_range": {"$ref": "s1"}},
        },
        {"step_id": "s3", "tool": "cut_ranges", "args": {"time_ranges": {"$ref": "s2"}}},
    ]


def test_a_written_time_after_the_topic_is_a_literal_range() -> None:
    found = calls("mute where he talks about money after 1:00")[0]
    assert found["args"] == {"topic": "money", "time_range": {"start": 60.0}}


def test_a_quoted_topic_may_hold_time_words_and_still_take_a_time() -> None:
    found = calls("cut where she talks about 'her first car' after 1:00")[0]
    assert found["args"] == {"topic": "her first car", "time_range": {"start": 60.0}}


def test_it_joins_other_timed_clauses() -> None:
    plan = parse("cut where she talks about the weather and mute 0:10 to 0:20")
    assert plan is not None
    assert [c.tool for c in plan.calls] == ["find_topic", "cut_ranges", "mute"]


def test_words_that_are_said_still_go_to_find_speech() -> None:
    assert calls("cut where she says weather")[0]["tool"] == "find_speech"


@pytest.mark.parametrize(
    "text",
    [
        "cut where she talks about it",  # only the conversation knows what "it" is
        "mute when he talks about that",
        "cut where she talks about",
        # a time word left in the topic may be a time no grammar reads: asked, or quote it
        "cut where she talks about the weather in the last minute",
        "cut where he talks about his first car",
    ],
)
def test_a_topic_that_isnt_clear_is_not_templated(text: str) -> None:
    assert parse(text) is None


def test_a_backwards_time_after_the_topic_is_asked_about() -> None:
    with pytest.raises(TimeParseError):
        parse("cut where she talks about the weather from 0:30 to 0:10")
