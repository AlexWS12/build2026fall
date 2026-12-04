"""F-21: ``find_topic`` finds where a topic is talked about, from a transcript and a judge.

The judge here is a script (one verdict per passage) or the stub's keyword judge: no model.
"""

from collections.abc import Sequence

import pytest

from vibe.contract import Cut, OpLog, TimeRange
from vibe.modules.topics import KeywordJudge
from vibe.modules.transcribe import Segment, Transcript
from vibe.toolbox import ToolContext, ToolError, TopicJudgeError, Verdict, call_tool


def segment(start: float, end: float, text: str) -> Segment:
    return Segment(start=start, end=end, text=text, words=[])


TRANSCRIPT = Transcript(
    model="test",
    language="en",
    segments=[
        segment(0.0, 4.0, "Hi everyone, welcome back."),
        segment(4.0, 9.0, "It's raining again, the forecast said sun."),
        segment(9.0, 12.5, "I hate this weather."),
        segment(12.5, 20.0, "Anyway, my new job started on Monday."),
        segment(20.0, 26.0, "The weather there is nicer, by the way."),
        segment(26.0, 30.0, "See you next week."),
    ],
)


class Script:
    """A judge that answers from a list, and records what it was asked."""

    def __init__(self, *verdicts: Verdict) -> None:
        self.verdicts = list(verdicts)
        self.asked: list[tuple[list[str], str]] = []

    def judge(self, passages: Sequence[str], topic: str) -> list[Verdict]:
        self.asked.append((list(passages), topic))
        return self.verdicts[: len(passages)]


def find(
    judge: object,
    topic: str = "the weather",
    transcript: Transcript | None = TRANSCRIPT,
    duration: float | None = 30.0,
    log: OpLog | None = None,
    **args: object,
) -> list[TimeRange]:
    ctx = ToolContext(
        "req_1", "agent", log=log, duration=duration, transcript=transcript, topics=judge
    )
    return call_tool("find_topic", {"topic": topic, **args}, ctx).time_ranges


def spans(ranges: list[TimeRange]) -> list[tuple[float, float | None]]:
    return [(r.start, r.end) for r in ranges]


WEATHER = Script("no", "yes", "yes", "no", "yes", "no")


def test_segments_in_a_row_are_one_stretch_and_every_stretch_is_found() -> None:
    assert spans(find(WEATHER)) == [(4.0, 12.5), (20.0, 26.0)]


@pytest.mark.parametrize(
    ("which", "expected"), [(1, (4.0, 12.5)), (2, (20.0, 26.0)), (-1, (20.0, 26.0))]
)
def test_which_picks_one_stretch(which: int, expected: tuple[float, float]) -> None:
    assert spans(find(WEATHER, which=which)) == [expected]


def test_a_stretch_that_isnt_there_is_refused_with_the_count_and_times() -> None:
    with pytest.raises(
        ToolError, match=r"talked about 2 times \(4s to 12\.5s, 20s to 26s\).*number 3"
    ):
        find(WEATHER, which=3)


def test_which_zero_is_refused() -> None:
    with pytest.raises(ToolError, match="counts from 1"):
        find(WEATHER, which=0)


def test_a_time_range_limits_where_it_looks_and_clips_the_stretches() -> None:
    judge = Script("yes", "no", "yes")  # only the segments overlapping 10-22 s are asked about

    found = find(judge, time_range={"start": 10, "end": 22})

    assert [p for p in judge.asked[0][0]] == [s.text for s in TRANSCRIPT.segments[2:5]]
    assert spans(found) == [(10.0, 12.5), (20.0, 22.0)]


def test_the_end_is_clamped_to_the_duration() -> None:
    assert spans(find(Script("no", "no", "no", "no", "no", "yes"), duration=28.0)) == [(26.0, 28.0)]


def test_nothing_about_it_is_refused_not_an_empty_edit() -> None:
    with pytest.raises(ToolError, match="nothing said is about 'cooking'"):
        find(Script("no", "no", "no", "no", "no", "no"), topic="cooking")


def test_unsure_is_asked_with_the_sure_and_unsure_times() -> None:
    judge = Script("no", "yes", "yes", "unsure", "no", "no")

    with pytest.raises(ToolError) as caught:
        find(judge)

    message = str(caught.value)
    assert "can't tell whether 12.5s to 20s is about 'the weather'" in message
    assert "It is about it at 4s to 12.5s" in message


def test_no_transcript_says_to_transcribe_first() -> None:
    with pytest.raises(ToolError, match="no transcript yet"):
        find(WEATHER, transcript=None)


def test_no_judge_is_refused_not_guessed() -> None:
    with pytest.raises(ToolError, match="nothing here can tell"):
        find(None)


def test_a_judge_that_cant_answer_is_a_refusal_naming_why() -> None:
    class Down:
        def judge(self, passages: Sequence[str], topic: str) -> list[Verdict]:
            raise TopicJudgeError("can't reach the topic model server")

    with pytest.raises(ToolError, match="find_topic: can't reach the topic model server"):
        find(Down())


def test_a_judge_that_skips_passages_is_a_bug_not_a_refusal() -> None:
    with pytest.raises(TypeError, match="2 verdicts for 6 passages"):
        find(Script("yes", "no"))


def test_empty_and_zero_length_segments_are_not_asked_about() -> None:
    transcript = Transcript(
        model="test",
        language="en",
        segments=[segment(0, 1, "  "), segment(1, 1, "blip"), segment(1, 3, "Sunny today.")],
    )
    judge = Script("yes")

    assert spans(find(judge, transcript=transcript)) == [(1.0, 3.0)]
    assert judge.asked == [(["Sunny today."], "the weather")]


def test_the_keyword_stub_finds_the_word_but_not_a_paraphrase() -> None:
    # "It's raining again" is about the weather too; only a model can tell (LlmTopicJudge).
    assert spans(find(KeywordJudge())) == [(9.0, 12.5), (20.0, 26.0)]


def test_the_keyword_stub_refuses_a_topic_with_no_words_to_look_for() -> None:
    with pytest.raises(ToolError, match="'it' has no words to look for"):
        find(KeywordJudge(), topic="it")


def cut_already(*spans_: tuple[float, float]) -> OpLog:
    log = OpLog()
    for start, end in spans_:
        log.append(
            Cut(request_id="req_0", source="user", time_range=TimeRange(start=start, end=end))
        )
    return log


def test_speech_already_cut_is_not_judged_and_a_stretch_across_a_cut_is_split() -> None:
    # As in find_on_screen: the user doesn't hear what's cut, so it's neither asked about nor
    # found again, and a stretch that runs across a cut is the pieces either side of it.
    judge = Script("yes", "no", "yes", "no")

    found = find(judge, log=cut_already((0, 9), (22, 24)))

    assert judge.asked[0][0] == [s.text for s in TRANSCRIPT.segments[2:]]
    assert spans(found) == [(9.0, 12.5), (20.0, 22.0), (24.0, 26.0)]


class UnsureAboutRain:
    """Unsure about the rain (4-9 s), sure about the word "weather"."""

    def judge(self, passages: Sequence[str], topic: str) -> list[Verdict]:
        return ["unsure" if "raining" in p else "yes" if "weather" in p else "no" for p in passages]


def test_an_unsure_segment_that_is_cut_is_not_asked_about() -> None:
    with pytest.raises(ToolError, match="can't tell whether 4s to 9s"):
        find(UnsureAboutRain())

    assert spans(find(UnsureAboutRain(), log=cut_already((4, 9)))) == [(9.0, 12.5), (20.0, 26.0)]


def test_a_sliver_a_cut_leaves_is_dropped_but_a_short_segment_is_kept() -> None:
    transcript = Transcript(
        model="test",
        language="en",
        segments=[segment(0, 0.2, "Weather."), segment(1, 3, "Weather again.")],
    )

    # 1-2.9 s cut leaves 0.1 s of the second segment: padding, not speech.
    found = find(Script("yes", "yes"), transcript=transcript, log=cut_already((1, 2.9)))

    assert spans(found) == [(0.0, 0.2)]


def test_everything_said_already_cut_is_refused() -> None:
    with pytest.raises(ToolError, match="everything said is already cut"):
        find(Script(), log=cut_already((0, 30)))
