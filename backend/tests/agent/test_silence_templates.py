"""F-23: "cut the silences" plans find_silences then cut_ranges on its ``$ref`` (always previewed).

Only silence phrasings match; "silence the first 5 seconds" (mute), spoken and topic phrases, and
bare "gaps" keep their existing behaviour.
"""

import pytest

from vibe.agent.heavy import needs_preview
from vibe.agent.planner import Clarify, plan_request
from vibe.agent.templates import parse


def calls(text: str) -> list[dict]:
    plan = parse(text)
    assert plan is not None, f"no template matched {text!r}"
    return [c.model_dump() for c in plan.calls]


def silence_plan(**args: object) -> list[dict]:
    return [
        {"step_id": "s1", "tool": "find_silences", "args": args},
        {"step_id": "s2", "tool": "cut_ranges", "args": {"time_ranges": {"$ref": "s1"}}},
    ]


@pytest.mark.parametrize(
    "text",
    [
        "cut the silences",
        "Cut the silences.",
        "please cut the dead air, thanks",
        "remove the dead air",
        "cut out the dead air",
        "get rid of the dead air",
        "trim the dead air",
        "remove the silence",
        "delete all the silences",
        "cut every pause",
        "take out the pauses",
        "skip the pauses",
        "drop the long pauses",
        "remove the awkward silences",
        "cut all of the silent parts",
        "remove the silent bits",
        "cut the quiet parts",
        "cut the empty pauses",
        "remove the gaps in the audio",
        "cut the dead space",
        "cut the parts where nobody talks",
        "cut the bits where no one is speaking",
        "cut wherever nobody says anything",
        "cut where nobody is talking",
    ],
)
def test_each_phrasing_plans_find_silences_then_cut_ranges(text: str) -> None:
    assert calls(text) == silence_plan()


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("cut the pauses longer than 2 seconds", 2.0),
        ("cut the silences over 3 s", 3.0),
        ("cut every pause over 1.5 s", 1.5),
        ("remove the pauses that are longer than 2s", 2.0),
        ("remove the silent parts at least three seconds long", 3.0),
        ("cut pauses of 3 seconds or more", 3.0),
        ("cut the pauses longer than half a second", 0.5),
        ("cut the silences longer than a second", 1.0),
        ("remove the dead air of more than 4 secs", 4.0),
    ],
)
def test_a_length_sets_the_shortest_pause(text: str, seconds: float) -> None:
    assert calls(text) == silence_plan(min_seconds=seconds)


@pytest.mark.parametrize(
    "text", ["cut the pauses longer than 0.1 seconds", "cut the silences over 1000 seconds"]
)
def test_a_length_out_of_bounds_is_asked_about_not_clamped(text: str) -> None:
    assert parse(text) is None


def test_a_literal_time_limits_where_it_looks() -> None:
    assert calls("cut the silences from 0:10 to 0:30") == silence_plan(
        time_range={"start": 10.0, "end": 30.0}
    )


def test_a_time_phrase_is_resolved_first() -> None:
    assert calls("remove the silences over 2 seconds in the first half") == [
        {"step_id": "s1", "tool": "resolve_time", "args": {"phrase": "first half"}},
        {
            "step_id": "s2",
            "tool": "find_silences",
            "args": {"min_seconds": 2.0, "time_range": {"$ref": "s1"}},
        },
        {"step_id": "s3", "tool": "cut_ranges", "args": {"time_ranges": {"$ref": "s2"}}},
    ]


def test_the_whole_video_is_the_same_as_no_time() -> None:
    assert calls("cut the silences in the whole video") == silence_plan()


def test_it_joins_an_untimed_edit_without_a_time_question() -> None:
    tools = [c["tool"] for c in calls("cut the silences and blur faces")]

    assert tools == ["find_silences", "cut_ranges", "find_objects", "add_mask"]


def test_with_a_timed_edit_it_asks_like_any_untimed_one() -> None:
    result = plan_request("cut the silences and mute 0:10 to 0:20")

    assert isinstance(result, Clarify)
    assert result.reason == "only part of the request has a time"


def test_a_single_moment_is_asked_about() -> None:
    result = plan_request("cut the pause at 0:12")

    assert isinstance(result, Clarify)
    assert result.reason == "time range can't be used"


def test_the_plan_is_always_previewed() -> None:
    plan = plan_request("cut the silences")

    assert not isinstance(plan, Clarify)
    assert needs_preview(plan)


@pytest.mark.parametrize(
    ("text", "tool"),
    [
        ("silence the first 5 seconds", "mute"),  # "silence" the verb is still a mute
        ("silence the audio from 0:10 to 0:20", "mute"),
        ("cut the first 5 seconds", "cut_range"),
        ("cut every part with the dog", "find_on_screen"),
    ],
)
def test_neighbouring_phrasings_plan_as_before(text: str, tool: str) -> None:
    tools = [c["tool"] for c in calls(text)]

    assert tool in tools
    assert "find_silences" not in tools


@pytest.mark.parametrize(
    "text",
    [
        "remove the gaps between clips",  # bare "gaps": not about sound
        "remove the gaps",
        "cut the silence part of the song",
        "mute the silences",
    ],
)
def test_other_silence_words_are_not_taken(text: str) -> None:
    plan = parse(text)
    assert plan is None or all(c.tool != "find_silences" for c in plan.calls)
