"""F-34 phase B: "keep only the main speaker" / "mute everyone except speaker 1", planned from
the video's speaker turns as one ``mute`` per other speaker. No GPU, no network, no LLM: the
turns are the F-32 fixture or written here, and the planner LLM is a fake that must not run."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from vibe.agent import Clarify, Plan, ToolCall, execute_plan, plan_request
from vibe.agent.describe import describe
from vibe.agent.speakers import (
    DESCRIBED,
    NO_SPEAKERS,
    TIMED,
    KeepSpeaker,
    KeepSpeakerPlan,
    keep_speaker_request,
    main_speaker,
    plan_keep_speaker,
    talk_times,
)
from vibe.contract import Mute, OpLog
from vibe.modules.diarize import Diarization, SpeakerTurn

FIXTURE = Path(__file__).parents[1] / "modules" / "diarization_two_speakers.json"
TWO = Diarization.model_validate_json(FIXTURE.read_bytes())
"""S1 0.5-4.0, S2 3.5-6.0, S1 6.5-8.0, S2 8.0-9.5: S1 talks 5 s, S2 4 s, 0.5 s together."""


def diarization(*turns: tuple[float, float, str]) -> Diarization:
    speakers = list(dict.fromkeys(s for _, _, s in sorted(turns)))
    return Diarization(
        model="test",
        speakers=sorted(speakers, key=lambda s: int(s[1:])),
        turns=[SpeakerTurn(start=a, end=b, speaker=s) for a, b, s in sorted(turns)],
    )


THREE = diarization((0, 10, "S1"), (10, 50, "S2"), (50, 60, "S3"))
"""Speaker 2 talks the most (40 s), and nobody talks over anyone."""


class NoLlm:
    """A planner LLM that fails the test if it's asked: it can't hear who talks the most."""

    def plan(
        self, request: str, tools: Mapping, error: str | None, history: Sequence = ()
    ) -> Mapping[str, Any]:
        raise AssertionError(f"the LLM was asked to plan {request!r}")


def planned(text: str, d: Diarization | None = TWO) -> Plan | Clarify:
    return plan_request(text, llm=NoLlm(), speakers=lambda: d)


def muted(result: Plan | Clarify) -> list[str]:
    assert isinstance(result, KeepSpeakerPlan), result
    assert all(call.tool == "mute" and call.args.keys() == {"speaker"} for call in result.calls)
    return [call.args["speaker"] for call in result.calls]


# --- the phrasings ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "keep only the main speaker",
        "Please keep only the main speaker.",
        "only keep the main speaker",
        "just keep the main speaker",
        "keep just the main speaker",
        "keep the main speaker only",
        "keep only the main speaker's voice",
        "keep only the main voice",
        "keep only the primary speaker",
        "keep only the person who talks the most",
        "keep only whoever talks the most",
        "keep only the main speaker for the whole video",
        "mute everyone except the main speaker",
        "mute everybody but the main speaker",
        "mute everyone else except the main speaker",
        "silence all the other speakers except the main speaker",
        "mute all speakers other than the main speaker",
        "mute everyone apart from the main speaker",
        "mute everyone who isn't the main speaker",
    ],
)
def test_main_speaker_phrasings(text: str) -> None:
    assert keep_speaker_request(text) == KeepSpeaker(speaker=None)


@pytest.mark.parametrize(
    ("text", "speaker"),
    [
        ("mute everyone but speaker 1", "S1"),
        ("mute everyone except speaker 2", "S2"),
        ("mute everyone except for speaker two", "S2"),
        ("silence everybody but speaker #3", "S3"),
        ("mute all the others except the speaker number 1", "S1"),
        ("keep only speaker 2", "S2"),
        ("only keep speaker 1's voice", "S1"),
        ("keep only s2", "S2"),
        ("mute everyone who's not speaker 1", "S1"),
    ],
)
def test_numbered_phrasings(text: str, speaker: str) -> None:
    assert keep_speaker_request(text) == KeepSpeaker(speaker=speaker)


@pytest.mark.parametrize(
    "text",
    [
        "only keep her voice",
        "keep only his voice",
        "mute everyone except her",
        "mute everyone but the host",
        "silence everybody except the woman",
        "keep only the guy on the left's voice",
        "mute everyone except me",
    ],
)
def test_a_person_by_description_is_asked_about(text: str) -> None:
    result = planned(text)

    assert isinstance(result, Clarify) and result.reason == DESCRIBED
    assert "speaker 1" in result.question and "main speaker" in result.question


@pytest.mark.parametrize(
    "text",
    [
        "keep only the main speaker for the first half",
        "mute everyone except speaker 1 from 0:10 to 0:20",
        "keep only speaker 2 after 0:30",
        "mute everyone but the main speaker and blur faces",
    ],
)
def test_a_time_or_another_edit_is_asked_about(text: str) -> None:
    result = planned(text)

    assert isinstance(result, Clarify) and result.reason == TIMED
    assert "mute speaker 2 from 0:10 to 0:20" in result.question


@pytest.mark.parametrize(
    ("text", "tool"),
    [
        ("keep only the voices", "isolate_voice"),  # F-34 phase A, unchanged
        ("mute speaker 2", "mute"),
        ("mute the audio", "mute"),
        ("keep only 0:10 to 0:20", "keep_range"),
    ],
)
def test_other_requests_plan_as_before_without_reading_the_turns(text: str, tool: str) -> None:
    def turns() -> Diarization:
        raise AssertionError("the speaker turns were read for a request that doesn't need them")

    result = plan_request(text, speakers=turns)

    assert keep_speaker_request(text) is None
    assert isinstance(result, Plan) and not isinstance(result, KeepSpeakerPlan)
    assert result.calls[-1].tool == tool


@pytest.mark.parametrize("text", ["mute everyone", "mute the others", "keep only the speaker"])
def test_without_someone_to_keep_its_not_a_keep_one_speaker_request(text: str) -> None:
    assert keep_speaker_request(text) is None


# --- who is kept ------------------------------------------------------------------------------


def test_the_main_speaker_is_the_one_who_talks_the_most() -> None:
    result = planned("keep only the main speaker", THREE)

    assert muted(result) == ["S1", "S3"]
    assert isinstance(result, KeepSpeakerPlan) and result.kept == "S2"
    assert result.lead == "Speaker 2 talks the most (40 s)"
    assert result.overlap_seconds == 0


def test_the_main_speaker_in_the_f32_fixture() -> None:
    result = planned("keep only the main speaker")

    assert muted(result) == ["S2"]
    assert isinstance(result, KeepSpeakerPlan) and result.kept == "S1"
    assert result.lead == "Speaker 1 talks the most (5 s)"
    assert result.overlap_seconds == pytest.approx(0.5)  # S1 0.5-4.0 under S2 3.5-6.0


def test_talk_times_count_overlapped_time_for_each_speaker() -> None:
    assert talk_times(TWO) == pytest.approx({"S1": 5.0, "S2": 4.0})


def test_a_tie_is_asked_about() -> None:
    tie = diarization((0, 5, "S1"), (5, 10, "S2"), (10, 12, "S3"))

    result = planned("keep only the main speaker", tie)

    assert isinstance(result, Clarify) and result.reason == "main speaker too close to call"
    assert result.question.startswith("Speaker 1 and speaker 2 talk about as long (5 s and 5 s)")
    assert "'mute everyone except speaker 1' or 'mute everyone except speaker 2'" in result.question
    assert "speaker 3" not in result.question


def test_a_near_tie_is_asked_about_too() -> None:
    # 0.3 s apart: diarization turns aren't that precise.
    close = diarization((0, 5.3, "S1"), (5.3, 10.3, "S2"))
    assert isinstance(main_speaker(talk_times(close)), Clarify)
    # 1 s apart on 5 s is a clear lead.
    clear = diarization((0, 6, "S1"), (6, 11, "S2"))
    assert main_speaker(talk_times(clear)) == "S1"


def test_a_near_tie_on_a_long_video_scales_with_the_talk_time() -> None:
    # 10 s apart on 10 minutes each is under 5%: too close to call.
    long = diarization((0, 600, "S1"), (600, 1190, "S2"))
    assert isinstance(main_speaker(talk_times(long)), Clarify)


def test_one_speaker_has_no_one_else_to_mute() -> None:
    alone = diarization((0, 4, "S1"), (5, 9, "S1"))

    for text in ("keep only the main speaker", "mute everyone except speaker 1"):
        result = planned(text, alone)

        assert isinstance(result, Clarify) and result.reason == "one speaker"
        assert "no one else to mute" in result.question


def test_no_speaker_turns_says_how_to_get_them() -> None:
    for speakers in (lambda: None, None):
        result = plan_request("keep only the main speaker", llm=NoLlm(), speakers=speakers)

        assert isinstance(result, Clarify) and result.reason == NO_SPEAKERS
        assert "python -m vibe.modules.diarize" in result.question


def test_a_named_speaker_is_kept_even_if_they_talk_less() -> None:
    result = planned("mute everyone but speaker 3", THREE)

    assert muted(result) == ["S1", "S2"]
    assert isinstance(result, KeepSpeakerPlan) and result.lead == "Kept speaker 3 (10 s of talk)"


def test_a_named_speaker_the_video_lacks_is_asked_about() -> None:
    result = planned("mute everyone but speaker 4", THREE)

    assert isinstance(result, Clarify) and result.reason == "unknown speaker"
    assert "no speaker 4, only speakers 1, 2 and 3" in result.question


def test_a_named_tie_isnt_asked_about() -> None:
    tie = diarization((0, 5, "S1"), (5, 10, "S2"))
    assert muted(planned("keep only speaker 2", tie)) == ["S1"]


# --- run, reply, undo ---------------------------------------------------------------------------


def run(plan: Plan, log: OpLog, d: Diarization, request_id: str = "r_1"):
    return execute_plan(plan, log, request_id=request_id, duration=60.0, diarization=d)


def test_execute_writes_one_request_and_one_undo_takes_it_all_back() -> None:
    log = OpLog()
    plan = planned("keep only the main speaker", THREE)
    assert isinstance(plan, KeepSpeakerPlan)

    done = run(plan, log, THREE)

    assert done.ok
    assert [(op.speaker, op.time_range, op.request_id) for op in done.ops] == [  # type: ignore[attr-defined]
        ("S1", None, "r_1"),
        ("S3", None, "r_1"),
    ]
    assert all(isinstance(op, Mute) for op in done.ops)
    assert {m.speaker for m in log.state().mutes} == {"S1", "S3"}
    assert describe(plan, done) == "Speaker 2 talks the most (40 s); I muted speakers 1 and 3."

    undo = Plan(calls=(ToolCall(step_id="s1", tool="undo", args={}),))
    undone = run(undo, log, THREE, request_id="r_2")

    assert undone.ok and undone.steps[0].result["undone_request_ids"] == ["r_1"]  # type: ignore[index]
    assert log.state().mutes == []


def test_the_reply_says_the_kept_speaker_is_muted_where_others_talk_over_them() -> None:
    log = OpLog()
    plan = planned("mute everyone except the main speaker")
    assert isinstance(plan, KeepSpeakerPlan)

    done = run(plan, log, TWO)

    assert describe(plan, done) == (
        "Speaker 1 talks the most (5 s); I muted speaker 2. Where someone talks at the same "
        "time as speaker 1 (0.5 s in all), speaker 1 is muted too: muting a speaker silences "
        "everything said then."
    )


def test_overlap_with_two_others_at_once_counts_once() -> None:
    d = diarization((0, 10, "S1"), (2, 4, "S2"), (3, 5, "S3"))

    result = plan_keep_speaker(KeepSpeaker(speaker="S1"), d)

    assert isinstance(result, KeepSpeakerPlan)
    assert result.overlap_seconds == pytest.approx(3.0)  # 2-5, not 2 + 2


def test_a_diarization_that_changed_since_planning_is_refused_whole() -> None:
    # Planned on three speakers, run on two: the mute of S3 fails and nothing is written.
    log = OpLog()
    plan = planned("keep only the main speaker", THREE)
    assert isinstance(plan, KeepSpeakerPlan)

    done = run(plan, log, TWO)

    assert not done.ok and "S3" in (done.error or "")
    assert list(log.ops) == []


@pytest.mark.parametrize(
    "text",
    [
        "keep only the person in red",
        "keep only the man",
        "keep just the guy on the left",
        "keep only me",
        "only keep her",
        "keep only the woman's face",
    ],
)
def test_keeping_a_person_in_the_picture_is_left_to_the_planner(text: str) -> None:
    # Without "voice" / "audio", keeping a person is about the picture, not who is heard.
    assert keep_speaker_request(text) is None
