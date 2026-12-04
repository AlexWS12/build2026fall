"""F-32: "mute / silence / unmute speaker N [time]" templates, and the LLM check that a plan's
speaker id is one the user named. No GPU, no network, no LLM: a fake planner."""

from collections.abc import Mapping
from typing import Any

import pytest

from vibe.agent import Plan, plan_request
from vibe.agent.plan import Clarify

# --- the mute templates before F-32: same plans, phrase for phrase --------------------------

R = {"$ref": "s1"}
BEFORE_F32: list[tuple[str, list[dict[str, Any]] | None]] = [
    ("mute", [{"tool": "mute", "args": {}}]),
    ("mute the audio", [{"tool": "mute", "args": {}}]),
    ("silence the sound", [{"tool": "mute", "args": {}}]),
    ("mute the video", [{"tool": "mute", "args": {}}]),
    ("mute the clip", [{"tool": "mute", "args": {}}]),
    ("mute 0:10 to 0:20", [{"tool": "mute", "args": {"time_range": {"start": 10.0, "end": 20.0}}}]),
    (
        "silence the last 2 seconds",
        [
            {"tool": "resolve_time", "args": {"phrase": "last 2 seconds"}},
            {"tool": "mute", "args": {"time_range": R}},
        ],
    ),
    (
        "mute the first half",
        [
            {"tool": "resolve_time", "args": {"phrase": "first half"}},
            {"tool": "mute", "args": {"time_range": R}},
        ],
    ),
    (
        "mute between 0:10 and 0:20",
        [{"tool": "mute", "args": {"time_range": {"start": 10.0, "end": 20.0}}}],
    ),
    ("mute for the whole video", [{"tool": "mute", "args": {}}]),
    (
        "mute where he says hello",
        [
            {"tool": "find_speech", "args": {"text": "hello"}},
            {"tool": "mute", "args": {"time_range": R}},
        ],
    ),
    (
        "mute the word hello",
        [
            {"tool": "find_speech", "args": {"text": "hello"}},
            {"tool": "mute", "args": {"time_range": R}},
        ],
    ),
    ("mute after 0:30", [{"tool": "mute", "args": {"time_range": {"start": 30.0}}}]),
    ("unmute", [{"tool": "unmute", "args": {}}]),
    ("unmute the audio", [{"tool": "unmute", "args": {}}]),
    (
        "unmute 0:10 to 0:20",
        [{"tool": "unmute", "args": {"time_range": {"start": 10.0, "end": 20.0}}}],
    ),
    ("restore the sound", [{"tool": "unmute", "args": {}}]),
    (
        "restore the audio from 0:05 to 0:08",
        [{"tool": "unmute", "args": {"time_range": {"start": 5.0, "end": 8.0}}}],
    ),
    (
        "mute 0:01 to 0:05 and unmute 0:02 to 0:03",
        [
            {"tool": "mute", "args": {"time_range": {"start": 1.0, "end": 5.0}}},
            {"tool": "unmute", "args": {"time_range": {"start": 2.0, "end": 3.0}}},
        ],
    ),
    # Pronouns are still asked about, never guessed as a speaker or the whole clip.
    ("mute it", None),
    ("silence it", None),
    ("mute him", None),
    ("unmute him", None),
    ("mute her from 0:10 to 0:20", None),
]
"""Recorded from the parser on main before F-32's templates were added."""


def planned(text: str, llm: object = None) -> list[dict[str, Any]] | None:
    result = plan_request(text, llm=llm)
    if isinstance(result, Clarify):
        return None
    assert isinstance(result, Plan)
    return [{"tool": c.tool, "args": c.args} for c in result.calls]


@pytest.mark.parametrize(("text", "expected"), BEFORE_F32)
def test_the_mute_templates_still_plan_what_they_did_before(text: str, expected) -> None:
    assert planned(text) == expected


# --- the speaker templates ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("mute speaker 2", [{"tool": "mute", "args": {"speaker": "S2"}}]),
        ("Please mute Speaker 2.", [{"tool": "mute", "args": {"speaker": "S2"}}]),
        ("silence speaker two", [{"tool": "mute", "args": {"speaker": "S2"}}]),
        ("mute speaker #3", [{"tool": "mute", "args": {"speaker": "S3"}}]),
        ("mute the speaker number 1", [{"tool": "mute", "args": {"speaker": "S1"}}]),
        ("mute speaker 12", [{"tool": "mute", "args": {"speaker": "S12"}}]),
        (
            "mute speaker 2 from 0:10 to 0:20",
            [
                {
                    "tool": "mute",
                    "args": {"speaker": "S2", "time_range": {"start": 10.0, "end": 20.0}},
                }
            ],
        ),
        (
            "mute speaker 2 after 0:30",
            [{"tool": "mute", "args": {"speaker": "S2", "time_range": {"start": 30.0}}}],
        ),
        (
            "mute speaker 2 for the first half",
            [
                {"tool": "resolve_time", "args": {"phrase": "first half"}},
                {"tool": "mute", "args": {"speaker": "S2", "time_range": R}},
            ],
        ),
        ("mute speaker 2 for the whole video", [{"tool": "mute", "args": {"speaker": "S2"}}]),
        ("unmute speaker 2", [{"tool": "unmute", "args": {"speaker": "S2"}}]),
        (
            "unmute speaker 2 from 0:12 to 0:15",
            [
                {
                    "tool": "unmute",
                    "args": {"speaker": "S2", "time_range": {"start": 12.0, "end": 15.0}},
                }
            ],
        ),
        (
            "mute speaker 1 and mute speaker 2",
            [
                {"tool": "mute", "args": {"speaker": "S1"}},
                {"tool": "mute", "args": {"speaker": "S2"}},
            ],
        ),
        (
            "mute speaker 2 and unmute speaker 2 from 0:12 to 0:15",
            None,  # one part has a time and one doesn't: asked, like every mixed request
        ),
    ],
)
def test_speaker_requests(text: str, expected) -> None:
    from vibe.agent.templates import MixedTimeError, parse

    if expected is None:
        with pytest.raises(MixedTimeError):
            parse(text)
    assert planned(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "mute speaker 0",  # speakers are numbered from 1
        "mute the second speaker",  # "second" is a time word too
        "mute speaker 2nd",
        "mute speaker 2 and speaker 3",  # say the verb for each
        "mute speaker 2 where he says hello",  # find_speech can't be limited to a speaker yet
        "mute speaker",
        "mute the speakers",
        "mute speaker two hundred",
    ],
)
def test_unclear_speaker_requests_are_asked_about(text: str) -> None:
    assert planned(text) is None


@pytest.mark.parametrize("text", ["mute the second speaker", "mute speaker", "unmute the speakers"])
def test_the_question_says_how_to_name_a_speaker(text: str) -> None:
    result = plan_request(text)
    assert isinstance(result, Clarify)
    assert "speaker 2" in result.question


def test_speakers_named() -> None:
    from vibe.agent.templates import speakers_named

    assert speakers_named("Mute Speaker Two and s3, please") == {"S2", "S3"}
    assert speakers_named("mute speaker #4") == {"S4"}
    assert speakers_named("mute the man on the left") == set()
    assert speakers_named("mute speaker 0") == set()
    assert speakers_named("mute the speakers") == set()
    assert speakers_named("cut 0:10s2") == set()  # not a word on its own


# --- LLM plans: a speaker id must come from the user's own words --------------------------------


class FakeLlm:
    """Returns the plans it's given, one per call, and records the retry errors."""

    def __init__(self, *plans: Mapping[str, Any]) -> None:
        self.plans = list(plans)
        self.errors: list[str | None] = []

    def plan(
        self, request: str, tools: object, error: str | None, history: object = ()
    ) -> Mapping[str, Any]:
        self.errors.append(error)
        return self.plans.pop(0)


def mute_plan(speaker: object) -> dict[str, Any]:
    return {"calls": [{"step_id": "s1", "tool": "mute", "args": {"speaker": speaker}}]}


def test_an_llm_speaker_the_user_named_is_planned() -> None:
    # "the guy, speaker 2," isn't a template; the LLM reads it and the id is in the words.
    llm = FakeLlm(mute_plan("S2"))
    assert planned("mute the guy, speaker 2, he's loud", llm) == [
        {"tool": "mute", "args": {"speaker": "S2"}}
    ]


def test_an_llm_speaker_the_user_never_named_is_refused_then_asked() -> None:
    llm = FakeLlm(mute_plan("S1"), mute_plan("S1"))

    # Not "mute the man ...": that is asked about before the LLM (MUTES_A_PERSON).
    result = plan_request("make the man on the left quiet", llm=llm)

    assert isinstance(result, Clarify)
    assert "isn't named in the request" in result.reason
    assert llm.errors[0] is None and "'S1' isn't named" in (llm.errors[1] or "")


def test_the_retry_can_drop_the_guessed_speaker() -> None:
    llm = FakeLlm(mute_plan("S1"), {"calls": [{"step_id": "s1", "tool": "mute", "args": {}}]})
    assert planned("mute everything the man says, all of it", llm) == [{"tool": "mute", "args": {}}]


def test_an_llm_plan_naming_a_different_speaker_than_the_user_is_refused() -> None:
    llm = FakeLlm(mute_plan("S3"), mute_plan("S3"))
    assert planned("please mute the guy, speaker 2, he's loud", llm) is None


def test_an_llm_unmute_with_an_unnamed_speaker_is_refused_too() -> None:
    plan = {"calls": [{"step_id": "s1", "tool": "unmute", "args": {"speaker": "S2"}}]}
    assert planned("bring back the woman's voice", FakeLlm(plan, plan)) is None


def test_template_plans_never_reach_the_llm() -> None:
    llm = FakeLlm()  # would fail on pop if called
    assert planned("mute speaker 2", llm) == [{"tool": "mute", "args": {"speaker": "S2"}}]


# --- "mute the man": a person by description, asked before any model runs -------------------


@pytest.mark.parametrize(
    "text",
    [
        "mute the man",
        "mute him",
        "silence her",
        "mute the guy on the left",
        "mute the old man",
        "mute the host",
        "silence the person talking",
        "mute him from 0:10 to 0:20",
    ],
)
def test_muting_a_person_by_description_asks_for_a_speaker_number(text: str) -> None:
    from vibe.agent.planner import MUTES_A_PERSON

    # The LLM is never asked: it can't hear who is who, so it could only mute everyone.
    llm = FakeLlm(mute_plan(None), mute_plan(None))
    result = plan_request(text, llm=llm)

    assert isinstance(result, Clarify)
    assert result.reason == MUTES_A_PERSON
    assert "speaker 2" in result.question and "everyone" in result.question
    assert llm.errors == []


def test_a_person_with_a_speaker_number_goes_on_as_usual() -> None:
    llm = FakeLlm(mute_plan("S2"))
    assert planned("mute the guy, speaker 2, he's loud", llm) == [
        {"tool": "mute", "args": {"speaker": "S2"}}
    ]


@pytest.mark.parametrize("text", ["mute the audio", "mute 0:10 to 0:20", "mute speaker 2"])
def test_plain_mutes_are_not_taken_for_a_person(text: str) -> None:
    assert planned(text) is not None
