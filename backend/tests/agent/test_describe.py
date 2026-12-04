"""The chat's plain-words account of a request: only what the steps that ran say happened."""

import pytest

from vibe.agent import Plan, ToolCall, execute_plan, plan_request
from vibe.agent.describe import clock, describe, explain_failure
from vibe.contract import Cut, OpLog, TimeRange, Track
from vibe.modules.diarize import Diarization, SpeakerTurn
from vibe.toolbox import UI_TOOLS


def track(track_id: str, label: str) -> Track:
    # On screen for the whole 90 s clip: masks follow tracks, and these tests are about wording.
    keyframes = [
        {"t": t, "box": (0.1, 0.1, 0.3, 0.3), "conf": 0.9, "state": "detected"} for t in (0, 90)
    ]
    return Track.model_validate(
        {"track_id": track_id, "label": label, "source": "detector", "keyframes": keyframes}
    )


TRACKS = [track("trk_1", "person"), track("trk_2", "person"), track("trk_3", "face")]
"""Two people, one face, no license plate."""


def said(text: str, log: OpLog | None = None, **facts: object) -> tuple[bool, str]:
    """Plan and run ``text`` on a 90 s video; ``(applied, what the chat would say)``."""
    facts = {"duration": 90.0, "tracks": TRACKS} | facts
    plan = plan_request(text)
    assert isinstance(plan, Plan), plan
    done = execute_plan(plan, OpLog() if log is None else log, request_id="r_1", **facts)
    return done.ok, describe(plan, done) if done.ok else explain_failure(plan, done)


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(0, "0:00"), (5, "0:05"), (59.96, "1:00"), (83.5, "1:23.5"), (600, "10:00"), (3725, "62:05")],
)
def test_clock_is_minutes_and_seconds(seconds: float, text: str) -> None:
    assert clock(seconds) == text


@pytest.mark.parametrize(
    ("request_text", "reply"),
    [
        ("mute the first 5 seconds", "Muted 0:00–0:05."),
        ("mute the audio", "Muted the whole video."),
        ("mute after 1:00", "Muted 1:00 to the end."),
        ("cut 0:10 to 0:20", "Cut 0:10–0:20."),
        ("cut the last third", "Cut 1:00 to the end."),
        ("keep only 0:10 to 0:40", "Kept only 0:10–0:40; the rest is cut."),
        ("reduce the noise", "Added noise reduction to the whole video."),
        ("denoise 0:10 to 0:20", "Added noise reduction to 0:10–0:20."),
        ("keep only the voices", "Turned down everything but the voices over the whole video."),
        ("remove taps 0:10 to 0:20", "Turned down everything but the voices over 0:10–0:20."),
        # Two filters over the same phrase are one isolate_voice, so one sentence.
        (
            "reduce the noise for the first half and isolate the voices for the first half",
            "Turned down everything but the voices over 0:00–0:45.",
        ),
        ("blur people", "Blurred 2 people, each while on screen (the whole video)."),
        ("pixelate faces from 0:10 to 0:20", "Pixelated 1 face, each while on screen (0:10–0:20)."),
        (
            "black box everyone for the first half",
            "Covered 2 people with a black box, each while on screen (0:00–0:45).",
        ),
        ("mute 0:10 to 0:20 and cut 0:30 to 0:40", "Muted 0:10–0:20. Cut 0:30–0:40."),
    ],
)  # fmt: skip
def test_each_edit_is_one_plain_sentence(request_text: str, reply: str) -> None:
    assert said(request_text) == (True, reply)


def test_a_review_confirmation_is_described_as_checked() -> None:
    log = OpLog()
    assert said("blur people from 0:10 to 0:20", log)[0]

    args = {"targets": ["trk_1"], "time_range": {"start": 10, "end": 20}}
    plan = Plan(calls=(ToolCall(step_id="s1", tool="confirm_mask", args=args),))
    done = execute_plan(
        plan, log, request_id="r_2", source="user", duration=90.0, tracks=TRACKS, registry=UI_TOOLS
    )

    assert describe(plan, done) == "Marked 1 target as checked (0:10–0:20)."


def test_unmute_says_who_is_still_muted() -> None:
    log = OpLog()
    speakers = Diarization(
        model="test",
        speakers=["S1", "S2"],
        turns=[
            SpeakerTurn(start=0, end=90, speaker="S1"),
            SpeakerTurn(start=5, end=90, speaker="S2"),
        ],
    )
    for speaker in (None, "S2"):
        args = {"time_range": {"start": 10, "end": 20}, "speaker": speaker}
        mute = Plan(calls=(ToolCall(step_id="s1", tool="mute", args=args),))
        done = execute_plan(
            mute, log, request_id=f"r_{speaker}", duration=90.0, diarization=speakers
        )
        assert describe(mute, done) == f"Muted{' speaker 2' if speaker else ''} 0:10–0:20."

    assert said("unmute 0:12 to 0:15", log) == (
        True,
        "Unmuted 0:12–0:15. Still muted there: speaker 2.",
    )


def test_undo_and_redo_say_so() -> None:
    log = OpLog()
    said("mute the audio", log)

    assert said("undo", log) == (True, "Undid the last edit.")
    assert said("redo", log) == (True, "Brought back the last undone edit.")


def test_undo_and_redo_with_a_count_say_how_many() -> None:
    log = OpLog()
    requests = iter(f"r_{n}" for n in range(1, 10))

    def say(text: str) -> tuple[bool, str]:  # a new request each time, unlike ``said``
        plan = plan_request(text)
        assert isinstance(plan, Plan), plan
        done = execute_plan(plan, log, request_id=next(requests), duration=90.0)
        return done.ok, describe(plan, done) if done.ok else explain_failure(plan, done)

    for edit in ("mute 0:01 to 0:02", "mute 0:03 to 0:04", "mute 0:05 to 0:06"):
        say(edit)

    assert say("undo the last 2 edits") == (True, "Undid the last 2 edits.")
    assert say("redo everything") == (True, "Brought back all 2 undone edits.")
    assert say("undo everything") == (True, "Undid all 3 edits.")
    assert say("redo twice") == (True, "Brought back 2 undone edits.")


def test_undo_all_with_one_edit_says_so() -> None:
    log = OpLog()
    said("mute the audio", log)

    assert said("undo everything", log) == (True, "Undid the only edit.")


def test_undoing_more_than_there_is_says_how_many_there_are() -> None:
    log = OpLog()
    said("mute the audio", log)

    assert said("undo the last 3 edits", log) == (
        False,
        "I couldn't do that: only 1 edit to undo, not 3. Nothing was changed.",
    )


@pytest.mark.parametrize(
    ("request_text", "facts", "reply"),
    [
        (
            "blur faces",
            {"tracks": None},
            "I couldn't do that: no analysis for this video, so I can't tell where any 'face' "
            "is. Nothing was changed.",
        ),
        (
            "blur license plates",
            {},
            "I found no license plates in this video, so there was nothing to hide. Nothing "
            "was changed.",
        ),
        (
            "cut the last 2 minutes",
            {},
            "I couldn't do that: 'last 2 minutes' is as long as the whole video (90 seconds). "
            "Nothing was changed.",
        ),
        ("undo", {}, "I couldn't do that: nothing to undo. Nothing was changed."),
    ],
)
def test_a_refusal_gives_the_reason_without_the_tool_name(
    request_text: str, facts: dict, reply: str
) -> None:
    assert said(request_text, **facts) == (False, reply)


def test_a_reply_only_covers_the_edit_steps_that_ran() -> None:
    plan = plan_request("blur people for the first half")
    done = execute_plan(plan, OpLog(), request_id="r_1", duration=90.0, tracks=TRACKS)

    assert [s.tool for s in done.steps] == ["find_objects", "resolve_time", "add_mask"]
    assert describe(plan, done).count(".") == 1  # one sentence: the query steps aren't edits


class _Describer:
    """Says yes for the tracks in ``matching``: the F-13 judge without a model."""

    def __init__(self, matching: set[str]) -> None:
        self.matching = matching

    def ask(self, tracks, description, scene=None):
        return {t.track_id: "yes" if t.track_id in self.matching else "no" for t in tracks}


def test_everyone_except_says_who_was_left_visible() -> None:
    ok, reply = said("blur everyone except the person in red", describer=_Describer({"trk_1"}))
    assert ok, reply
    assert reply == "Blurred 1 person, leaving the person in red visible (the whole video)."


def test_everyone_except_with_no_people_says_people() -> None:
    ok, reply = said(
        "blur everyone except the person in red",
        tracks=[track("trk_3", "face")],
        describer=_Describer(set()),
    )
    assert not ok
    assert reply.startswith("I found no people in this video")


# --- find_on_screen -> cut_ranges (F-22) ----------------------------------------------------


def dog_track(track_id: str, times: list[float], state: str = "detected") -> Track:
    keyframes = [{"t": t, "box": (0.1, 0.1, 0.3, 0.3), "conf": 0.9, "state": state} for t in times]
    return Track.model_validate(
        {"track_id": track_id, "label": "dog", "source": "detector", "keyframes": keyframes}
    )


def half_seconds(start: float, end: float) -> list[float]:
    return [start + 0.5 * i for i in range(round((end - start) / 0.5) + 1)]


def dog_cuts(tracks: list[Track]) -> str:
    """Run the dog plan (find_on_screen then cut_ranges) on a 90 s video; the chat's reply."""
    plan = Plan(
        calls=(
            ToolCall(step_id="s1", tool="find_on_screen", args={"label": "dog"}),
            ToolCall(step_id="s2", tool="cut_ranges", args={"time_ranges": {"$ref": "s1"}}),
        )
    )
    done = execute_plan(plan, OpLog(), request_id="r_1", duration=90.0, tracks=tracks)
    assert done.ok, done.error
    return describe(plan, done)


def test_cut_ranges_names_the_label_and_each_part() -> None:
    reply = dog_cuts(
        [
            dog_track("trk_1", half_seconds(4.25, 8.75)),
            dog_track("trk_2", half_seconds(12.25, 14.75)),
            dog_track("trk_3", half_seconds(20.25, 21.75)),
        ]
    )

    assert reply == "Cut 3 parts where a dog is on screen (0:04–0:09, 0:12–0:15, 0:20–0:22)."


def test_one_part_is_the_part() -> None:
    reply = dog_cuts([dog_track("trk_1", half_seconds(10.25, 11.75))])

    assert reply == "Cut the part where a dog is on screen (0:10–0:12)."


def test_sightings_left_out_as_unsure_are_mentioned() -> None:
    # Two unsure keyframes (a track of their own): they make no cut, and the reply says so.
    sure = dog_track("trk_1", half_seconds(10.25, 11.75))
    unsure = dog_track("trk_2", [40.0, 41.0], state="uncertain")

    reply = dog_cuts([sure, unsure])

    assert reply == (
        "Cut the part where a dog is on screen (0:10–0:12). Some unsure sightings were left out."
    )


def test_brief_sightings_left_in_are_mentioned() -> None:
    sure = dog_track("trk_1", half_seconds(10.0, 11.5))
    blip = dog_track("trk_2", [40.0, 40.2])  # 0.2 s: too short to cut
    reply = dog_cuts([sure, blip])
    assert reply.endswith("Left in 1 brief sighting under half a second.")


def run_dog_plan(log: OpLog, tracks: list[Track], duration: float):
    """Find the dogs, then cut them, on ``log``; the plan and what it did."""
    plan = Plan(
        calls=(
            ToolCall(step_id="s1", tool="find_on_screen", args={"label": "dog"}),
            ToolCall(step_id="s2", tool="cut_ranges", args={"time_ranges": {"$ref": "s1"}}),
        )
    )
    return plan, execute_plan(plan, log, request_id="r_2", duration=duration, tracks=tracks)


def test_a_dog_whose_cut_would_empty_the_clip_after_an_earlier_cut_is_refused() -> None:
    log = OpLog()
    log.append(Cut(request_id="r_1", source="agent", time_range=TimeRange(start=0, end=5)))

    _, done = run_dog_plan(log, [dog_track("trk_1", half_seconds(5.0, 10.0))], duration=10.0)

    assert not done.ok
    assert done.failed_step == "s2"
    assert "together with the cuts already made" in (done.error or "")
    assert len(log.ops) == 1  # nothing from the dog request was written


def test_a_dog_seen_inside_an_earlier_cut_is_not_listed_in_the_reply() -> None:
    log = OpLog()
    log.append(Cut(request_id="r_1", source="agent", time_range=TimeRange(start=1, end=3)))
    tracks = [dog_track("trk_1", [1.5, 2.0, 2.5, 6.0, 6.5, 7.0, 7.5, 8.0])]

    plan, done = run_dog_plan(log, tracks, duration=90.0)

    assert done.ok, done.error
    found = done.steps[0].result
    assert found is not None and len(found["time_ranges"]) == 1
    assert describe(plan, done).startswith("Cut the part where a dog is on screen (")


# --- Cuts by a described person (F-22 with F-13) -------------------------------------------


class _Verdicts:
    """The F-13 judge without a model: a fixed verdict per track id."""

    def __init__(self, verdicts: dict[str, str]) -> None:
        self.verdicts = verdicts

    def ask(self, tracks, description, scene=None):
        return self.verdicts


def person_track(track_id: str, start: float, end: float) -> Track:
    return dog_track(track_id, half_seconds(start, end)).model_copy(update={"label": "person"})


def person_cuts(verdicts: dict[str, str]) -> tuple[bool, str]:
    people = [
        person_track("trk_1", 4.25, 8.75),
        person_track("trk_2", 12.25, 14.75),
        person_track("trk_3", 20.25, 21.75),
    ]
    return said(
        "cut every part with the person in red", tracks=people, describer=_Verdicts(verdicts)
    )


def test_a_described_cut_names_the_person_and_each_part() -> None:
    ok, reply = person_cuts({"trk_1": "yes", "trk_2": "no", "trk_3": "yes"})

    assert ok, reply
    assert reply == "Cut 2 parts where the person in red is on screen (0:04–0:09, 0:20–0:22)."


@pytest.mark.parametrize(
    ("verdicts", "left_in"),
    [
        ({"trk_1": "yes", "trk_2": "unsure", "trk_3": "no"}, "1 person"),
        ({"trk_1": "yes"}, "2 people"),  # no answer is unsure too
    ],
)
def test_a_described_cut_says_who_it_left_in_because_it_wasnt_sure(
    verdicts: dict[str, str], left_in: str
) -> None:
    ok, reply = person_cuts(verdicts)

    assert ok, reply
    assert reply.startswith("Cut the part where the person in red is on screen (0:04–0:09).")
    assert reply.endswith(f" Left in {left_in} who might also be in red.")


def test_a_described_cut_with_nobody_sure_writes_nothing_and_says_why() -> None:
    log = OpLog()
    ok, reply = said(
        "cut every part with the person in red",
        log,
        tracks=[person_track("trk_1", 4.25, 8.75)],
        describer=_Verdicts({"trk_1": "unsure"}),
    )

    assert not ok
    assert "surely matches 'in red'" in reply
    assert list(log) == []
