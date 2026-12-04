"""F-52 outside live mode: "blur everyone except me" and the like plan the identity query and
one mask on its result. Who "me" is is the toolbox's question (the enrolled face), never the
planner's."""

import pytest

from vibe.agent import Clarify, Plan, plan_request
from vibe.agent.identity import keep_me_visible
from vibe.agent.planner import KEEP_ME_QUESTION
from vibe.agent.validate import validate_plan
from vibe.toolbox import TOOLS

EVERYONE = ["person", "face"]


def planned(text: str) -> list[tuple[str, dict]]:
    result = plan_request(text)
    assert isinstance(result, Plan), f"{text!r} gave {result!r}"
    assert validate_plan(result, TOOLS) == []
    return [(c.tool, c.args) for c in result.calls]


def query(labels: list[str]) -> tuple[str, dict]:
    return ("tracks_not_matching_identity", {"labels": labels, "identity": "id_me"})


def mask(effect: str, **more: object) -> tuple[str, dict]:
    return ("add_mask", {"targets": {"$ref": "s1"}, "effect": {"type": effect}, **more})


@pytest.mark.parametrize(
    ("text", "labels", "effect"),
    [
        ("blur everyone except me", EVERYONE, "blur"),
        ("Blur everyone except me.", EVERYONE, "blur"),
        ("please blur everyone other than me, thanks", EVERYONE, "blur"),
        ("blur everybody but me", EVERYONE, "blur"),
        ("blur all the people except me", EVERYONE, "blur"),
        ("blur everyone else except me", EVERYONE, "blur"),
        ("blur everyone except for myself", EVERYONE, "blur"),
        ("hide everybody who isn't me", EVERYONE, "blur"),
        ("pixelate everyone but me", EVERYONE, "pixelate"),
        ("pixelate all the faces but mine", ["face"], "pixelate"),
        ("blur faces except mine", ["face"], "blur"),
        ("blur every face except my face", ["face"], "blur"),
        ("black box everyone apart from me", EVERYONE, "box"),
        ("box everyone besides me", EVERYONE, "box"),
        # Offline, a standing rule would hide the user too (the editor's tracks carry no
        # identity), so "always" and "from now on" mean the whole video.
        ("always blur everyone except me", EVERYONE, "blur"),
        ("blur everyone but me from now on", EVERYONE, "blur"),
        # "Only I am visible" (the README's live-mode example), offline.
        ("only I am visible", EVERYONE, "blur"),
        ("only i should be visible", EVERYONE, "blur"),
        ("make sure only I am visible, blur everyone else", EVERYONE, "blur"),
        ("make sure only I'm on screen and pixelate everyone else", EVERYONE, "pixelate"),
        ("only I am visible, black box the others", EVERYONE, "box"),
        ("I am the only one visible", EVERYONE, "blur"),
        ("keep only me visible", EVERYONE, "blur"),
        ("show only me", EVERYONE, "blur"),
    ],
)
def test_keeping_me_visible_plans_the_identity_query_and_one_mask(
    text: str, labels: list[str], effect: str
) -> None:
    assert planned(text) == [query(labels), mask(effect)]


def test_a_time_after_except_me_limits_the_mask() -> None:
    assert planned("blur everyone except me from 0:10 to 0:20") == [
        query(EVERYONE),
        mask("blur", time_range={"start": 10.0, "end": 20.0}),
    ]
    assert planned("pixelate everyone except me for the first half") == [
        query(EVERYONE),
        ("resolve_time", {"phrase": "first half"}),
        mask("pixelate", time_range={"$ref": "s2"}),
    ]
    assert planned("only I am visible, blur everyone else after 0:30") == [
        query(EVERYONE),
        mask("blur", time_range={"start": 30.0}),
    ]


def test_a_backwards_time_is_asked_about() -> None:
    result = plan_request("blur everyone except me from 0:20 to 0:10")
    assert isinstance(result, Clarify) and result.reason == "time range can't be used"


@pytest.mark.parametrize(
    "text",
    [
        "blur everyone except me and my friend",
        "blur everyone except me on the left",
        "only me",
    ],
)
def test_what_it_cant_read_whole_is_asked_with_how_to_say_it(text: str) -> None:
    assert keep_me_visible(text) is None
    result = plan_request(text)
    assert isinstance(result, Clarify) and result.question == KEEP_ME_QUESTION
    assert "enroll" in result.question and "--id id_me" in result.question


@pytest.mark.parametrize(
    "text",
    [
        "blur everyone",
        "blur faces",
        "blur everyone except the person in red",
        "keep only 0:10 to 0:20",
        "mute everyone except me",  # a voice, not a face: F-34 asks for a speaker number
    ],
)
def test_other_requests_are_planned_as_before(text: str) -> None:
    assert keep_me_visible(text) is None
    result = plan_request(text)
    if isinstance(result, Plan):
        assert all(c.tool != "tracks_not_matching_identity" for c in result.calls)


def test_with_a_selection_an_unused_pointer_is_still_asked_about() -> None:
    # The user pointed at someone and said "except me": what did they point at for?
    result = plan_request("blur everyone except me", selection=True)
    assert isinstance(result, Clarify)
