"""F-21 through the executor: a ``find_topic`` step finds several ranges, and ``cut_ranges`` or
``mute_ranges`` edits them all as one step of one request (D-030's shape). No model: the stub's
keyword judge."""

from collections.abc import Sequence

import pytest

from vibe.agent import Plan, ToolCall, execute_plan, plan_request, validate_plan
from vibe.agent.describe import describe, explain_failure
from vibe.contract import Cut, Mute, OpLog
from vibe.modules.diarize import Diarization
from vibe.modules.topics import KeywordJudge
from vibe.modules.transcribe import Segment, Transcript
from vibe.toolbox import TOOLS


def transcript(*lines: tuple[float, float, str]) -> Transcript:
    return Transcript(
        model="test",
        language="en",
        segments=[Segment(start=s, end=e, text=t, words=[]) for s, e, t in lines],
    )


TRANSCRIPT = transcript(
    (0.0, 4.0, "Hi everyone, welcome back."),
    (4.0, 9.0, "The weather is awful today."),
    (9.0, 12.5, "Anyway, my new job started on Monday."),
    (12.5, 20.0, "More weather news: rain all week."),
    (20.0, 30.0, "See you next week."),
)
"""The weather comes up twice: 4–9 s and 12.5–20 s."""


def plan(*calls: tuple[str, str, dict]) -> Plan:
    return Plan(calls=tuple(ToolCall(step_id=s, tool=t, args=a) for s, t, a in calls))


def run(what: Plan | str, log: OpLog | None = None, **facts: object):
    facts = {"duration": 30.0, "transcript": TRANSCRIPT, "topics": KeywordJudge()} | facts
    if isinstance(what, str):
        planned = plan_request(what)
        assert isinstance(planned, Plan), planned
        what = planned
    log = OpLog() if log is None else log
    return what, execute_plan(what, log, request_id="r_1", **facts), log


def spans(ops: Sequence) -> list[tuple[float, float | None]]:
    return [(op.time_range.start, op.time_range.end) for op in ops]


def test_cut_where_she_talks_about_x_cuts_every_stretch_in_one_request() -> None:
    planned, done, log = run("cut where she talks about the weather")

    assert [c.tool for c in planned.calls] == ["find_topic", "cut_ranges"]
    assert done.ok, done.error
    assert spans(log.ops) == [(4.0, 9.0), (12.5, 20.0)]
    assert all(isinstance(op, Cut) and op.request_id == "r_1" for op in log.ops)
    cut = done.steps[-1]
    assert cut.args["time_ranges"] == [{"start": 4.0, "end": 9.0}, {"start": 12.5, "end": 20.0}]
    assert cut.result == {"op_ids": [op.op_id for op in log.ops]}


def test_mute_does_the_same_and_the_nth_time_mutes_one() -> None:
    planned, done, log = run("mute the second time he talks about the weather")

    assert [c.tool for c in planned.calls] == ["find_topic", "mute_ranges"]
    assert done.ok, done.error
    assert [type(op) for op in log.ops] == [Mute]
    assert spans(log.ops) == [(12.5, 20.0)]


def test_a_time_after_the_topic_is_on_screen_time_and_narrows_the_search() -> None:
    log = OpLog()
    run(plan(("s1", "cut_range", {"time_range": {"start": 0, "end": 4}})), log)

    # On screen, the first 4 s are gone: "after 0:06" is source 0:10, past the first stretch.
    _, done, log = run("cut where she talks about the weather after 0:06", log)

    assert done.ok, done.error
    assert spans(log.ops[1:]) == [(12.5, 20.0)]
    # The reply speaks the user's time: 12.5–20 s of source is 8.5–16 s on screen.
    assert done.steps[-1].args["time_ranges"] == [{"start": 8.5, "end": 16.0}]


def test_speech_already_cut_is_not_found_again() -> None:
    log = OpLog()
    run(plan(("s1", "cut_range", {"time_range": {"start": 4, "end": 9}})), log)

    _, done, log = run("cut where she talks about the weather", log)

    assert done.ok, done.error
    assert spans(log.ops[1:]) == [(12.5, 20.0)]  # not 4–9 again, shown as 0:04–0:04


def test_the_reply_says_what_was_cut_and_where() -> None:
    planned, done, _ = run("cut where she talks about the weather")
    assert describe(planned, done) == "Cut 2 parts about the weather (0:04–0:09, 0:12.5–0:20)."

    planned, done, _ = run("mute the first time he talks about the weather")
    assert describe(planned, done) == "Muted the part about the weather (0:04–0:09)."


def test_a_speakers_mute_over_several_ranges_names_the_speaker() -> None:
    found = plan(
        ("s1", "find_topic", {"topic": "the weather"}),
        ("s2", "mute_ranges", {"time_ranges": {"$ref": "s1"}, "speaker": "S1"}),
    )

    # S1 talks in both stretches; without speaker turns the mute is refused (#108 review).
    turns = [
        {"start": 4.0, "end": 9.0, "speaker": "S1"},
        {"start": 12.5, "end": 20.0, "speaker": "S1"},
    ]
    who = Diarization.model_validate({"model": "test", "speakers": ["S1"], "turns": turns})
    _, done, log = run(found, diarization=who)

    assert done.ok, done.error
    assert [op.speaker for op in log.ops] == ["S1", "S1"]
    assert describe(found, done) == (
        "Muted speaker S1 in 2 parts about the weather (0:04–0:09, 0:12.5–0:20)."
    )


def test_nothing_about_it_writes_nothing_and_says_so() -> None:
    planned, done, log = run("cut where she talks about cooking")

    assert not done.ok and log.ops == ()
    assert explain_failure(planned, done) == (
        "I couldn't do that: nothing said is about 'cooking'. Nothing was changed."
    )


def test_a_topic_that_fills_the_video_is_not_cut_away() -> None:
    all_weather = transcript((0.0, 15.0, "Weather first."), (15.0, 30.0, "Then more weather."))

    _, done, log = run("cut where she talks about the weather", transcript=all_weather)

    assert not done.ok and done.failed_step == "s2" and log.ops == ()
    assert "would cut the whole video" in (done.error or "")


def test_one_range_from_a_finder_is_one_op() -> None:
    _, done, log = run("cut the last time she talks about the weather")

    assert done.ok and len(log.ops) == 1
    assert done.steps[-1].result == {"op_ids": [log.ops[0].op_id]}


@pytest.mark.parametrize(
    ("tool", "extra"),
    [("cut_range", {}), ("mute", {}), ("keep_range", {}), ("denoise", {})],
)
def test_several_ranges_never_go_to_a_one_range_tool(tool: str, extra: dict) -> None:
    bad = plan(
        ("s1", "find_topic", {"topic": "weather"}),
        ("s2", tool, {"time_range": {"$ref": "s1"}, **extra}),
    )

    [error] = validate_plan(bad, TOOLS)

    assert "needs time_range, but 's1' returns time_ranges" in error


def test_several_ranges_into_cut_ranges_and_mute_ranges_are_valid() -> None:
    good = plan(
        ("s1", "find_topic", {"topic": "weather"}),
        ("s2", "cut_ranges", {"time_ranges": {"$ref": "s1"}}),
        ("s3", "mute_ranges", {"time_ranges": {"$ref": "s1"}}),
    )
    assert validate_plan(good, TOOLS) == []


def test_without_a_judge_a_topic_request_fails_instead_of_guessing() -> None:
    _, done, log = run("cut where she talks about the weather", topics=None)

    assert not done.ok and log.ops == ()
    assert "nothing here can tell" in (done.error or "")


def test_a_time_range_literal_reaches_find_topic_in_source_time() -> None:
    log = OpLog()
    run(plan(("s1", "cut_range", {"time_range": {"start": 0, "end": 4}})), log)
    found = plan(
        ("s1", "find_topic", {"topic": "weather", "time_range": {"start": 0, "end": 6}}),
        ("s2", "mute_ranges", {"time_ranges": {"$ref": "s1"}}),
    )

    _, done, log = run(found, log)

    # 0–6 s on screen is 4–10 s of source: only the first stretch. The op is in source time;
    # the report keeps the user's on-screen range.
    assert done.ok, done.error
    assert spans(log.ops[1:]) == [(4.0, 9.0)]
    assert done.steps[0].args["time_range"] == {"start": 0, "end": 6}
