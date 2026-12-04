"""F-52 outside live mode: ``tracks_not_matching_identity``. Only tracks that surely are the
enrolled person are left out; unsure ones are returned, so they get masked (fail closed)."""

import pytest

from vibe.agent import Plan, execute_plan
from vibe.agent.describe import describe, explain_failure
from vibe.agent.identity import keep_me_visible
from vibe.contract import AddMask, Keyframe, OpLog, Track
from vibe.toolbox import IdentityError, ToolContext, ToolError, call_tool

TOOL = "tracks_not_matching_identity"


def track(track_id: str, label: str) -> Track:
    keyframes = [
        Keyframe(t=t, box=(0.1, 0.1, 0.3, 0.3), conf=0.9, state="detected") for t in (0, 5)
    ]
    return Track(track_id=track_id, label=label, source="detector", keyframes=keyframes)


TRACKS = [
    track("p_me", "person"),
    track("p_other", "person"),
    track("p_maybe", "person"),
    track("f_me", "face"),
    track("f_other", "face"),
    track("lp", "license_plate"),
]


class FakeMatcher:
    def __init__(self, verdicts: dict[str, str] | None = None, error: Exception | None = None):
        self.verdicts, self.error = verdicts or {}, error
        self.asked: list[tuple[list[str], str, list[str]]] = []

    def match(self, tracks, identity, scene):
        self.asked.append(([t.track_id for t in tracks], identity, [t.track_id for t in scene]))
        if self.error is not None:
            raise self.error
        return self.verdicts


ME = {"p_me": "yes", "f_me": "yes", "p_other": "no", "f_other": "no", "p_maybe": "unsure"}


def ctx(matcher: FakeMatcher | None, tracks=TRACKS, log: OpLog | None = None) -> ToolContext:
    return ToolContext(
        request_id="req_1", source="agent", log=log, tracks=tracks, identity=matcher, duration=10
    )


def test_it_returns_everyone_but_the_enrolled_person_and_masks_the_unsure() -> None:
    matcher = FakeMatcher(ME)

    result = call_tool(TOOL, {}, ctx(matcher))

    assert result.track_ids == ["p_other", "p_maybe", "f_other"]
    assert result.kept == ["p_me", "f_me"]
    assert result.unsure == ["p_maybe"]
    assert result.masked_by_label == {"person": 2, "face": 1}
    assert result.kept_by_label == {"person": 1, "face": 1}
    # People and faces by default, all of the video's tracks as the scene, "me" is id_me.
    assert matcher.asked == [
        (["p_me", "p_other", "p_maybe", "f_me", "f_other"], "id_me", [t.track_id for t in TRACKS])
    ]


def test_a_track_the_matcher_says_nothing_about_is_masked() -> None:
    result = call_tool(TOOL, {"labels": ["face"]}, ctx(FakeMatcher({"f_me": "yes"})))
    assert result.track_ids == ["f_other"] and result.unsure == ["f_other"]


def test_not_analysed_is_the_same_refusal_as_other_masks() -> None:
    with pytest.raises(ToolError, match="no analysis for this video"):
        call_tool(TOOL, {}, ctx(FakeMatcher(ME), tracks=None))


def test_nothing_to_check_with_is_refused() -> None:
    with pytest.raises(ToolError, match="nothing here can check faces"):
        call_tool(TOOL, {}, ctx(None))


def test_a_matcher_error_is_refused_never_nobody_is_you() -> None:
    error = IdentityError("no face is enrolled as id_me on this machine")
    with pytest.raises(ToolError, match="no face is enrolled as id_me"):
        call_tool(TOOL, {}, ctx(FakeMatcher(error=error)))


def test_everyone_found_being_you_is_refused() -> None:
    matcher = FakeMatcher({"p_me": "yes", "f_me": "yes"})
    tracks = [t for t in TRACKS if t.track_id in ("p_me", "f_me")]
    with pytest.raises(ToolError, match="everyone I found is you"):
        call_tool(TOOL, {}, ctx(matcher, tracks=tracks))


def test_an_identity_that_isnt_a_tag_is_refused() -> None:
    with pytest.raises(ToolError, match="identity"):
        call_tool(TOOL, {"identity": "Alex Smith"}, ctx(FakeMatcher(ME)))


# --- through the planner, the executor and the reply ------------------------------------------


def run(text: str, matcher: FakeMatcher, tracks=TRACKS):
    plan = keep_me_visible(text)
    assert isinstance(plan, Plan)
    log = OpLog()
    done = execute_plan(plan, log, request_id="req_1", duration=10, tracks=tracks, identity=matcher)
    return plan, done, log


def test_blur_everyone_except_me_masks_the_others_for_the_whole_video() -> None:
    plan, done, log = run("blur everyone except me", FakeMatcher(ME))

    assert done.ok
    (op,) = log.ops
    assert isinstance(op, AddMask)
    assert op.targets == ["p_other", "p_maybe", "f_other"]
    assert op.time_range is None  # held over the whole video, never following them off screen
    assert describe(plan, done) == (
        "Blurred everyone but you: 2 people and 1 face (the whole video). Kept 1 person and 1 "
        "face visible: I'm sure that's you. 1 of them I couldn't tell for sure, so it's hidden "
        "to be safe."
    )


def test_the_reply_says_unsure_ones_are_hidden_even_when_there_are_none() -> None:
    sure = {**ME, "p_maybe": "no"}
    plan, done, _ = run("pixelate faces except mine for the first half", FakeMatcher(sure))

    assert describe(plan, done) == (
        "Pixelated everyone but you: 1 face (0:00–0:05). Kept 1 face visible: I'm sure that's "
        "you. Anyone I can't tell for sure is hidden too."
    )


def test_the_reply_says_so_when_you_were_found_nowhere() -> None:
    plan, done, _ = run("black box everyone except me", FakeMatcher({}))

    assert describe(plan, done).startswith(
        "Covered everyone but you with a black box: 3 people and 2 faces (the whole video). "
        "I couldn't find you for sure anywhere, so nobody was kept visible. 5 of them"
    )


def test_not_enrolled_replies_with_the_enroll_command_and_writes_nothing() -> None:
    error = IdentityError(
        "no face is enrolled as id_me on this machine, so I can't tell you apart from anyone "
        "else. To fix it, enroll once: `uv run python -m vibe.modules.identity enroll <your "
        "video> --id id_me`"
    )
    plan, done, log = run("blur everyone except me", FakeMatcher(error=error))

    assert not done.ok and len(log) == 0
    reply = explain_failure(plan, done)
    assert reply.startswith("I couldn't do that: no face is enrolled as id_me")
    assert "python -m vibe.modules.identity enroll" in reply
    assert reply.endswith("Nothing was changed.")


def test_no_people_found_says_so() -> None:
    plan, done, log = run("blur everyone except me", FakeMatcher({}), tracks=[TRACKS[-1]])

    assert not done.ok and len(log) == 0
    assert explain_failure(plan, done) == (
        "I found no people in this video, so there was nothing to hide. Nothing was changed."
    )
