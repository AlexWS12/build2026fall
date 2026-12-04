"""F-51: requests for a standing rule ("always blur every face") plan add_rule, "stop blurring
faces" plans remove_rule, and the chat says what happened. Plain "blur faces" is unchanged."""

import pytest

from vibe.agent import Clarify, Plan, execute_plan, plan_request
from vibe.agent.describe import describe, explain_failure
from vibe.agent.templates import parse
from vibe.contract import OpLog, Track


def calls(text: str) -> list[tuple[str, dict]]:
    plan = parse(text)
    assert plan is not None, f"no template matched {text!r}"
    return [(c.tool, c.args) for c in plan.calls]


@pytest.mark.parametrize(
    ("text", "category", "effect"),
    [
        ("always blur every face", "face", "blur"),
        ("always blur faces", "face", "blur"),
        ("Always pixelate all license plates.", "license_plate", "pixelate"),
        ("always black box everyone", "person", "box"),
        ("blur everyone from now on", "person", "blur"),
        ("from now on, blur every face", "face", "blur"),
        ("pixelate the plates from now on please", "license_plate", "pixelate"),
        ("blur faces whenever they appear", "face", "blur"),
        ("hide people whenever they show up", "person", "blur"),
    ],
)
def test_standing_phrasings_plan_a_rule(text: str, category: str, effect: str) -> None:
    assert calls(text) == [("add_rule", {"category": category, "effect": {"type": effect}})]


def test_an_always_rule_can_have_a_time_range() -> None:
    assert calls("always blur faces after 0:10") == [
        (
            "add_rule",
            {"category": "face", "effect": {"type": "blur"}, "time_range": {"start": 10.0}},
        )
    ]


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("stop blurring faces", "face"),
        ("stop pixelating the license plates", "license_plate"),
        ("stop hiding everyone", "person"),
        ("remove the rule for faces", "face"),
        ("delete the standing rule on people", "person"),
    ],
)
def test_stopping_a_rule_plans_remove_rule(text: str, category: str) -> None:
    assert calls(text) == [("remove_rule", {"category": category})]


@pytest.mark.parametrize("text", ["blur faces", "pixelate all license plates", "blur everyone"])
def test_plain_mask_requests_still_mask_what_was_found(text: str) -> None:
    assert [tool for tool, _ in calls(text)] == ["find_objects", "add_mask"]


@pytest.mark.parametrize(
    "text",
    [
        "blur everyone except me",
        "always blur everyone except me",
        "blur everyone but me from now on",
        "only i should be visible",
        "blur faces except mine",
    ],
)
def test_keeping_the_user_visible_is_identity_not_a_rule(text: str) -> None:
    # F-52 outside live mode: the editor's tracks carry no identity, so a rule would hide the
    # user too. It's the identity query and a mask (tests/agent/test_keep_me_visible.py).
    result = plan_request(text)
    assert isinstance(result, Plan)
    assert [c.tool for c in result.calls] == ["tracks_not_matching_identity", "add_mask"]
    assert parse(text) is None  # the templates still decline it


def test_an_except_me_request_it_cant_read_whole_says_how_to_ask() -> None:
    result = plan_request("blur everyone except me and my friend")
    assert isinstance(result, Clarify)
    assert "enroll" in result.question
    assert "blur everyone except me" in result.question
    assert "isn't built" not in result.question and "live mode" not in result.question
    assert "blur everyone except the person in red" in result.question


# --- What the chat says -----------------------------------------------------------------------


def track(track_id: str, label: str) -> Track:
    keyframes = [
        {"t": t, "box": (0.1, 0.1, 0.3, 0.3), "conf": 0.9, "state": "detected"} for t in (0, 90)
    ]
    return Track.model_validate(
        {"track_id": track_id, "label": label, "source": "detector", "keyframes": keyframes}
    )


TRACKS = [track("trk_1", "person"), track("trk_2", "face")]


def said(text: str, log: OpLog, **facts: object) -> tuple[bool, str]:
    facts = {"duration": 90.0, "tracks": TRACKS} | facts
    plan = plan_request(text)
    assert isinstance(plan, Plan), plan
    done = execute_plan(plan, log, request_id=f"r_{len(log.ops)}", **facts)
    return done.ok, describe(plan, done) if done.ok else explain_failure(plan, done)


def test_a_rule_is_described_as_standing() -> None:
    log = OpLog()
    assert said("always blur every face", log) == (
        True,
        "From now on, every face is blurred (the whole video).",
    )
    assert said("always black box everyone after 0:30", log) == (
        True,
        "From now on, every person is covered with a black box (0:30 to the end).",
    )
    assert [r.category for r in log.state().rules] == ["face", "person"]


def test_stopping_a_rule_says_which_ranges_it_stopped() -> None:
    log = OpLog()
    said("always blur every face", log)
    assert said("stop blurring faces", log) == (
        True,
        "Stopped the standing rule for faces (the whole video).",
    )
    assert log.state().rules == []


def test_stopping_a_rule_that_isnt_there_says_so() -> None:
    assert said("stop blurring faces", OpLog()) == (
        False,
        "I couldn't do that: there's no standing rule for face. Nothing was changed.",
    )


def test_a_rule_for_something_not_detected_says_so() -> None:
    ok, reply = said("always pixelate license plates", OpLog())
    assert not ok
    assert reply.startswith("I couldn't do that: no license plate was detected in this video")
    assert reply.endswith("Nothing was changed.")


def test_a_rule_on_a_video_that_was_not_analysed_says_so() -> None:
    ok, reply = said("always blur every face", OpLog(), tracks=None)
    assert not ok
    assert "hasn't been analysed" in reply
