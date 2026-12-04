"""F-63: "blur the background", "black out the background", "replace the background with green"
plan change_background (no LLM); "unblur the background" plans restore_background; the chat says
what happened; "remove the background noise" and "remove the people in the background" don't
become background edits."""

import pytest

from vibe.agent import Clarify, Plan, execute_plan, plan_request
from vibe.agent.describe import describe, explain_failure
from vibe.agent.templates import parse
from vibe.contract import OpLog, Track

BLUR = {"effect": "blur"}
BLACK = {"effect": "color", "color": "#000000"}
GREEN = {"effect": "color", "color": "#00b140"}


def calls(text: str) -> list[tuple[str, dict]]:
    plan = parse(text)
    assert plan is not None, f"no template matched {text!r}"
    return [(c.tool, c.args) for c in plan.calls]


@pytest.mark.parametrize(
    ("text", "args"),
    [
        ("blur the background", BLUR),
        ("Blur the background.", BLUR),
        ("please blur my background", BLUR),
        ("blur background", BLUR),
        ("blur out the bg", BLUR),
        ("make the background blurry", BLUR),
        ("black out the background", BLACK),
        ("blackout the background", BLACK),
        ("blacken the background", BLACK),
        ("make the background black", BLACK),
        ("replace the background with green", GREEN),
        ("replace the background with a green screen", GREEN),
        ("swap the background for a plain green background", GREEN),
        ("change the background to green", GREEN),
        ("make the background green", GREEN),
        ("make the background green screen", GREEN),
        ("turn the background green", GREEN),
        ("put a green screen behind me", GREEN),
        ("make the background white", {"effect": "color", "color": "#ffffff"}),
        ("replace the background with blue", {"effect": "color", "color": "#0047bb"}),
        ("paint the background grey", {"effect": "color", "color": "#808080"}),
    ],
)
def test_background_phrasings_plan_change_background(text: str, args: dict) -> None:
    assert calls(text) == [("change_background", args)]


def test_a_literal_time_is_the_range() -> None:
    assert calls("make the background black from 0:05 to 0:10") == [
        ("change_background", {**BLACK, "time_range": {"start": 5.0, "end": 10.0}})
    ]


def test_a_relative_time_goes_through_resolve_time() -> None:
    assert calls("blur the background for the first 10 seconds") == [
        ("resolve_time", {"phrase": "first 10 seconds"}),
        ("change_background", {**BLUR, "time_range": {"$ref": "s1"}}),
    ]


def test_for_the_whole_video_is_no_range() -> None:
    assert calls("replace the background with green for the whole video") == [
        ("change_background", GREEN)
    ]


@pytest.mark.parametrize(
    "text",
    [
        "unblur the background",
        "restore the background",
        "bring back the background",
        "remove the background blur",
        "remove the background colour",
        "turn off the background effect",
        "stop blurring the background",
    ],
)
def test_taking_it_back_plans_restore_background(text: str) -> None:
    assert calls(text) == [("restore_background", {})]


def test_restoring_part_of_it() -> None:
    assert calls("unblur the background from 0:10 to 0:20") == [
        ("restore_background", {"time_range": {"start": 10.0, "end": 20.0}})
    ]


def test_with_other_edits_in_either_order() -> None:
    assert [tool for tool, _ in calls("blur faces and replace the background with green")] == [
        "find_objects",
        "add_mask",
        "change_background",
    ]
    assert [tool for tool, _ in calls("black out the background, then blur faces")] == [
        "change_background",
        "find_objects",
        "add_mask",
    ]


@pytest.mark.parametrize(
    ("text", "tool"),
    [
        ("remove the background noise", "denoise"),
        ("reduce the background noise", "denoise"),
        ("restore the sound", "unmute"),
        ("blur faces", "add_mask"),
    ],
)
def test_neighbouring_requests_are_unchanged(text: str, tool: str) -> None:
    assert tool in [t for t, _ in calls(text)]
    assert "change_background" not in [t for t, _ in calls(text)]


@pytest.mark.parametrize(
    "text",
    [
        "remove the people in the background",  # inpainting (F-16), not a background edit
        "blur the people in the background",
        "blur the background people",
        "remove the background",  # black it out, or cut the people out of it? asked
        "replace the background with a beach",  # no colour: a generated background isn't built
        "put a green screen behind the dog",  # only people are kept
    ],
)
def test_other_background_wordings_are_not_guessed(text: str) -> None:
    assert parse(text) is None


def test_the_template_plans_without_an_llm() -> None:
    result = plan_request("blur the background")
    assert isinstance(result, Plan)
    assert [c.tool for c in result.calls] == ["change_background"]


def test_remove_the_people_in_the_background_is_still_asked() -> None:
    assert isinstance(plan_request("remove the people in the background"), Clarify)


# --- What the chat says -----------------------------------------------------------------------


def track(track_id: str, label: str) -> Track:
    keyframes = [
        {"t": t, "box": (0.3, 0.2, 0.6, 0.9), "conf": 0.9, "state": "detected"} for t in (0, 90)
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


def test_each_background_edit_is_one_plain_sentence() -> None:
    log = OpLog()
    assert said("blur the background", log) == (
        True,
        "Blurred the background; the people stay as they are (the whole video).",
    )
    assert said("black out the background for the first 10 seconds", log) == (
        True,
        "Blacked out the background; the people stay as they are (0:00–0:10).",
    )
    assert said("make the background green from 0:20 to 0:30", log) == (
        True,
        "Made the background green; the people stay as they are (0:20–0:30).",
    )
    assert said("unblur the background from 1:00 to 1:30", log) == (
        True,
        "Brought back the original background (1:00–1:30).",
    )
    assert [(s.start, s.end) for s in log.state().background] == [
        (0, 10),
        (10, 20),
        (20, 30),
        (30, 60),
    ]


def test_without_an_analysis_the_reply_says_analyse_first() -> None:
    log = OpLog()
    ok, reply = said("blur the background", log, tracks=None)
    assert not ok
    assert "analyse it first" in reply and "Nothing was changed" in reply
    assert not log.ops


def test_with_no_person_detected_the_reply_says_so() -> None:
    ok, reply = said("blur the background", OpLog(), tracks=[track("trk_2", "face")])
    assert not ok
    assert "no person was detected" in reply


def test_restoring_where_nothing_changed_says_so() -> None:
    ok, reply = said("unblur the background", OpLog())
    assert (ok, reply) == (
        False,
        "I couldn't do that: the background isn't changed anywhere. Nothing was changed.",
    )


# --- Next to F-52's "everyone except me" (agent/identity.py runs before the templates) ----------


@pytest.mark.parametrize(
    "text",
    [
        "blur the background",
        "black out the background",
        "replace the background with green",
        "unblur the background",
        "put a green screen behind me",  # "me" here is who stays, not an identity request
    ],
)
def test_background_requests_are_not_taken_by_the_identity_matcher(text: str) -> None:
    from vibe.agent.identity import keep_me_visible

    assert keep_me_visible(text) is None
    result = plan_request(text)
    assert isinstance(result, Plan)
    assert "tracks_not_matching_identity" not in [c.tool for c in result.calls]


@pytest.mark.parametrize("text", ["blur everyone except me", "only i should be visible"])
def test_everyone_except_me_never_becomes_a_background_edit(text: str) -> None:
    assert parse(text) is None  # the background templates don't read it
    result = plan_request(text)
    assert isinstance(result, Plan)
    tools = [c.tool for c in result.calls]
    assert "tracks_not_matching_identity" in tools
    assert "change_background" not in tools


def test_the_background_except_me_is_asked_not_guessed() -> None:
    assert parse("blur the background except me") is None
    assert isinstance(plan_request("blur the background except me"), Clarify)
