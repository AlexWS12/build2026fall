"""F-61: caption cues from a transcript. No video, GPU or ffmpeg."""

import random

import pytest

from vibe.contract import Cut, Mute, OpLog, TimelineState, TimeRange
from vibe.modules.transcribe import Segment, Transcript, Word
from vibe.render import CaptionLimits, Cue, cue_at, make_cues, to_srt, to_vtt


def word(text: str, start: float, end: float) -> Word:
    return Word(start=start, end=end, text=text, probability=0.9)


def say(words: list[tuple[str, float, float]], language: str | None = "en") -> Transcript:
    """One segment holding these (text, start, end) words."""
    segment = Segment(
        start=words[0][1],
        end=words[-1][2],
        text=" ".join(w[0] for w in words),
        words=[word(*w) for w in words],
    )
    return Transcript(model="stub", language=language, segments=[segment])


def run(text: str, start: float = 0.0, step: float = 0.3) -> list[tuple[str, float, float]]:
    """Words of ``text`` spoken back to back, ``step`` seconds each."""
    return [(w, start + i * step, start + (i + 1) * step) for i, w in enumerate(text.split())]


def test_empty_transcript_has_no_cues():
    assert make_cues(Transcript(model="stub", language="en", segments=[])) == []


def test_one_short_sentence_is_one_cue_on_one_line():
    cues = make_cues(say(run("hello there friend")))
    assert [c.lines for c in cues] == [("hello there friend",)]
    assert (cues[0].start, cues[0].end) == (0.0, pytest.approx(0.9))


def test_a_pause_starts_a_new_cue():
    cues = make_cues(say([("one", 0.0, 0.3), ("two", 0.3, 0.6), ("three", 1.5, 1.8)]))
    assert [c.lines for c in cues] == [("one two",), ("three",)]


def test_a_sentence_end_starts_a_new_cue_once_the_cue_is_long_enough():
    cues = make_cues(say(run("this is a fairly long sentence. And another one")))
    assert [c.lines for c in cues] == [("this is a fairly long sentence.",), ("And another one",)]
    short = make_cues(say(run("Yes. We can go now")))
    assert [c.lines for c in short] == [("Yes. We can go now",)]


def test_a_new_segment_starts_a_new_cue():
    one = say(run("first part"))
    two = say(run("second part", start=0.7, step=0.3))
    cues = make_cues(Transcript(model="stub", language="en", segments=one.segments + two.segments))
    assert [c.lines for c in cues] == [("first part",), ("second part",)]


def test_long_text_wraps_to_two_lines_then_starts_a_new_cue():
    limits = CaptionLimits(max_chars_per_line=10, max_lines=2, max_duration=60, pause_gap=60)
    cues = make_cues(say(run("aaaa bbbb cccc dddd eeee ffff gggg hhhh")), limits=limits)
    assert [c.lines for c in cues] == [
        ("aaaa bbbb", "cccc dddd"),
        ("eeee ffff", "gggg hhhh"),
    ]
    assert all(len(line) <= 10 for c in cues for line in c.lines)


def test_two_lines_are_split_near_the_middle():
    cues = make_cues(say(run("aa bb cc dd ee ff")), limits=CaptionLimits(max_chars_per_line=10))
    assert cues[0].lines == ("aa bb cc", "dd ee ff")


def test_max_duration_starts_a_new_cue():
    limits = CaptionLimits(max_duration=1.0)
    cues = make_cues(say(run("a b c d e f", step=0.4)), limits=limits)
    assert [c.lines for c in cues] == [("a b",), ("c d",), ("e f",)]


def test_an_overlong_word_gets_its_own_line_and_is_not_split():
    limits = CaptionLimits(max_chars_per_line=10)
    cues = make_cues(say(run("hi extraordinarily ok")), limits=limits)
    assert ("extraordinarily",) in [c.lines for c in cues]
    words = [w for c in cues for line in c.lines for w in line.split()]
    assert words == ["hi", "extraordinarily", "ok"]
    assert all(len(c.lines) <= 2 for c in cues)


def test_two_overlong_words_never_lose_words():
    limits = CaptionLimits(max_chars_per_line=5)
    cues = make_cues(say(run("abcdefghij klmnopqrst uvwxyz")), limits=limits)
    words = [w for c in cues for line in c.lines for w in line.split()]
    assert words == ["abcdefghij", "klmnopqrst", "uvwxyz"]
    assert all(len(c.lines) <= 2 for c in cues)


def test_a_short_cue_is_extended_to_the_minimum_duration():
    cues = make_cues(say([("hi", 1.0, 1.2), ("there", 5.0, 5.1)]))
    assert [(c.start, c.end) for c in cues] == [(1.0, 1.8), (5.0, 5.8)]


def test_extending_never_overlaps_the_next_cue():
    cues = make_cues(
        say([("hi", 0.0, 0.2), ("there", 0.9, 1.0)]), limits=CaptionLimits(pause_gap=0.5)
    )
    assert [t for c in cues for t in (c.start, c.end)] == pytest.approx([0.0, 0.8, 0.9, 1.7])
    tight = make_cues(
        say([("hi", 0.0, 0.2), ("there", 0.5, 0.6)]), limits=CaptionLimits(pause_gap=0.2)
    )
    assert [t for c in tight for t in (c.start, c.end)] == pytest.approx([0.0, 0.5, 0.5, 1.3])


def test_chinese_words_are_joined_without_spaces():
    transcript = say([("你好", 0.0, 0.3), ("世界", 0.3, 0.6)], language="zh")
    assert make_cues(transcript)[0].lines == ("你好世界",)


def test_empty_words_are_skipped_and_text_is_stripped():
    cues = make_cues(say([(" hi ", 0.0, 0.2), ("  ", 0.2, 0.3), ("you", 0.3, 0.5)]))
    assert cues[0].lines == ("hi you",)


def test_the_same_transcript_gives_the_same_cues():
    transcript = say(run("one two three four five six seven eight nine ten eleven twelve " * 4))
    assert make_cues(transcript) == make_cues(transcript)


def test_cue_at_includes_the_start_and_excludes_the_end():
    cues = make_cues(say([("one", 1.0, 1.5), ("two", 4.0, 4.5)]))
    first, second = cues
    assert cue_at(cues, 0.99) is None
    assert cue_at(cues, 1.0) == first
    assert cue_at(cues, first.end - 0.001) == first
    assert cue_at(cues, first.end) is None
    assert cue_at(cues, 4.0) == second
    assert cue_at(cues, 99) is None
    assert cue_at([], 1.0) is None


def test_a_segment_without_words_becomes_cues_from_its_text():
    segment = Segment(start=2.0, end=4.0, text=" just text ", words=[])
    cues = make_cues(Transcript(model="stub", language="en", segments=[segment]))
    assert cues == [Cue(start=2.0, end=4.0, lines=("just text",))]


def test_a_long_segment_without_words_is_shared_out_by_characters():
    segment = Segment(start=0.0, end=10.0, text="aaaa bbbb cccc dddd", words=[])
    limits = CaptionLimits(max_chars_per_line=9, max_lines=1)
    cues = make_cues(Transcript(model="stub", language="en", segments=[segment]), limits=limits)
    assert [c.lines for c in cues] == [("aaaa bbbb",), ("cccc dddd",)]
    assert [(c.start, c.end) for c in cues] == [(0.0, 5.0), (5.0, 10.0)]


# --- Edits ----------------------------------------------------------------------------------


def state_of(*ops: Cut | Mute) -> TimelineState:
    log = OpLog()
    for op in ops:
        log.append(op)
    return log.state()


def cut(start: float, end: float | None, n: int = 1) -> Cut:
    return Cut(request_id=f"r_{n}", source="agent", time_range=TimeRange(start=start, end=end))


def mute(start: float, end: float | None, speaker: str | None = None, n: int = 1) -> Mute:
    return Mute(
        request_id=f"m_{n}",
        source="agent",
        speaker=speaker,
        time_range=TimeRange(start=start, end=end),
    )


def times(cues: list[Cue]) -> list[float]:
    return [t for c in cues for t in (c.start, c.end)]


# Five words, one second each: a 0-1, b 1-2, c 2-3, d 3-4, e 4-5.
FIVE = say([(w, float(i), i + 1.0) for i, w in enumerate("abcde")])


def test_no_edits_leave_the_cues_alone():
    assert make_cues(FIVE, TimelineState()) == make_cues(FIVE)


def test_a_word_inside_a_cut_is_dropped():
    cues = make_cues(FIVE, state_of(cut(1.0, 2.0)))
    assert " ".join(line for c in cues for line in c.lines) == "a c d e"


def test_a_cue_is_split_at_a_cut_and_shifted_left():
    cues = make_cues(FIVE, state_of(cut(1.0, 2.0)))
    assert [c.lines for c in cues] == [("a",), ("c d e",)]
    # "c d e" was at 2..5 in the source, so it starts at 1 in the output.
    assert times(cues) == pytest.approx([0.0, 1.0, 1.0, 4.0])


def test_a_cut_to_the_end_drops_the_rest():
    cues = make_cues(FIVE, state_of(cut(3.0, None)))
    assert [c.lines for c in cues] == [("a b c",)]
    assert times(cues) == pytest.approx([0.0, 3.0])


def test_a_word_straddling_a_cut_keeps_its_larger_piece():
    transcript = say([("a", 0.0, 1.0), ("long", 1.0, 3.0), ("z", 3.0, 4.0)])
    # The cut takes 1.0-1.5 of "long": 1.5 s of it is left, so it stays, shifted to 1.0-2.5.
    cues = make_cues(transcript, state_of(cut(0.9, 1.5)))
    assert [c.lines for c in cues] == [("a",), ("long z",)]
    assert times(cues) == pytest.approx([0.0, 0.9, 0.9, 3.4])
    # The cut takes 1.4-2.5: of "long" 0.4 s and 0.5 s are left, so it keeps 2.5-3.0.
    other = make_cues(transcript, state_of(cut(1.4, 2.5)))
    assert [c.lines for c in other] == [("a",), ("long z",)]
    assert other[1].start == pytest.approx(1.4)
    # A word wholly inside the cut goes.
    gone = make_cues(transcript, state_of(cut(0.5, 3.5)))
    assert [c.lines for c in gone] == [("a",), ("z",)]


def test_two_adjacent_cuts_work_as_one():
    cues = make_cues(FIVE, state_of(cut(1.0, 2.0, 1), cut(2.0, 3.0, 2)))
    assert [c.lines for c in cues] == [("a",), ("d e",)]
    assert times(cues) == pytest.approx([0.0, 1.0, 1.0, 3.0])


def test_the_minimum_duration_never_reaches_into_a_cut():
    transcript = say([("hi", 0.0, 0.2), ("there", 5.0, 5.2)])
    cues = make_cues(transcript, state_of(cut(0.5, 4.0)))
    assert times(cues) == pytest.approx([0.0, 0.5, 1.5, 2.3])


def test_source_timing_keeps_source_times_but_drops_cut_words():
    cues = make_cues(FIVE, state_of(cut(1.0, 2.0)), timing="source")
    assert [c.lines for c in cues] == [("a",), ("c d e",)]
    assert times(cues) == pytest.approx([0.0, 1.0, 2.0, 5.0])


def test_an_all_audio_mute_drops_the_words_it_touches():
    cues = make_cues(FIVE, state_of(mute(1.5, 2.1)))
    assert " ".join(line for c in cues for line in c.lines) == "a d e"


def test_a_mute_touching_a_word_by_a_little_still_drops_it():
    cues = make_cues(FIVE, state_of(mute(1.99, 2.01)))
    assert "b" not in " ".join(line for c in cues for line in c.lines)
    assert "c" not in " ".join(line for c in cues for line in c.lines)
    assert "d" in " ".join(line for c in cues for line in c.lines)


def test_a_per_speaker_mute_drops_words_too():
    cues = make_cues(FIVE, state_of(mute(3.0, None, speaker="spk_1")))
    assert [c.lines for c in cues] == [("a b c",)]


def test_a_speaker_mute_with_speaker_turns_drops_only_that_speakers_words():
    # Dry run 4: "mute speaker 2" emptied every caption. With turns, only S2's words go.
    from vibe.modules.diarize import Diarization

    turns = [
        {"start": 0.0, "end": 2.0, "speaker": "S1"},
        {"start": 2.0, "end": 5.0, "speaker": "S2"},
    ]
    who = Diarization.model_validate({"model": "test", "speakers": ["S1", "S2"], "turns": turns})
    cues = make_cues(FIVE, state_of(mute(0.0, None, speaker="S2")), diarization=who)
    assert " ".join(line for c in cues for line in c.lines) == "a b"
    # Without the turns it can't tell who said what, so it hides everything (fail closed).
    assert make_cues(FIVE, state_of(mute(0.0, None, speaker="S2"))) == []


def test_muted_words_become_one_placeholder_per_run():
    state = state_of(mute(1.0, 3.0))
    cues = make_cues(FIVE, state, muted_placeholder="[muted]")
    assert [c.lines for c in cues] == [("a [muted] d e",)]
    assert times(cues) == pytest.approx([0.0, 5.0])


def test_a_placeholder_is_clipped_to_kept_time():
    state = state_of(mute(1.0, 3.0, n=1), cut(2.0, 3.0, n=2))
    cues = make_cues(FIVE, state, muted_placeholder="[muted]")
    assert [c.lines for c in cues] == [("a [muted]",), ("d e",)]
    assert times(cues) == pytest.approx([0.0, 2.0, 2.0, 4.0])


def test_no_cue_runs_past_the_output_duration():
    state = state_of(cut(1.0, 2.0))
    cues = make_cues(FIVE, state, duration=4.0)
    assert times(cues) == pytest.approx([0.0, 1.0, 1.0, 3.0])
    source = make_cues(FIVE, state, timing="source", duration=4.0)
    assert source[-1].end == 4.0
    short = make_cues(say([("hi", 0.0, 0.2)]), TimelineState(), duration=0.5)
    assert times(short) == pytest.approx([0.0, 0.5])
    assert make_cues(FIVE, TimelineState(), duration=0.0) == []


# --- SRT and WebVTT -------------------------------------------------------------------------

CUES = [
    Cue(start=1.0, end=2.5, lines=("Hello there,", "friend.")),
    Cue(start=3.0, end=4.0, lines=("Bye.",)),
]


def test_srt_has_numbered_blocks_with_a_blank_line_between():
    assert to_srt(CUES) == (
        "1\n00:00:01,000 --> 00:00:02,500\nHello there,\nfriend.\n\n"
        "2\n00:00:03,000 --> 00:00:04,000\nBye.\n"
    )


def test_vtt_has_a_header_and_dots_in_the_times():
    assert to_vtt(CUES) == (
        "WEBVTT\n\n"
        "00:00:01.000 --> 00:00:02.500\nHello there,\nfriend.\n\n"
        "00:00:03.000 --> 00:00:04.000\nBye.\n"
    )


def test_no_cues_give_an_empty_srt_and_a_bare_vtt_header():
    assert to_srt([]) == ""
    assert to_vtt([]) == "WEBVTT\n"


def test_vtt_escapes_markup_and_arrows():
    cue = Cue(start=0.0, end=1.0, lines=("a & b <i>", "x --> y"))
    assert to_vtt([cue]).endswith("a &amp; b &lt;i&gt;\nx --&gt; y\n")


def test_times_past_an_hour_roll_over():
    cue = Cue(start=3600 + 61.5, end=7 * 3600 + 59 * 60 + 59.999, lines=("late",))
    assert to_srt([cue]).splitlines()[1] == "01:01:01,500 --> 07:59:59,999"
    assert to_vtt([cue]).splitlines()[2] == "01:01:01.500 --> 07:59:59.999"


def test_times_are_rounded_to_the_millisecond():
    cue = Cue(start=0.0004, end=1.0006, lines=("x",))
    assert to_srt([cue]).splitlines()[1] == "00:00:00,000 --> 00:00:01,001"


def test_rounding_never_makes_a_cue_zero_length():
    cue = Cue(start=2.0001, end=2.0003, lines=("x",))
    assert to_srt([cue]).splitlines()[1] == "00:00:02,000 --> 00:00:02,001"
    assert to_vtt([cue]).splitlines()[2] == "00:00:02.000 --> 00:00:02.001"


def test_a_line_never_overflows_when_no_word_is_overlong():
    words = [("a" * 10, 0.0, 0.1), ("b" * 40, 0.1, 0.2), ("c" * 30, 0.2, 0.3)]
    cues = make_cues(say(words))
    assert len(cues) == 2
    assert all(len(line) <= 42 for c in cues for line in c.lines)


def test_lines_fit_and_cues_have_at_most_max_lines_for_random_text():
    rng = random.Random(0)
    for max_lines in (1, 2, 3):
        limits = CaptionLimits(max_chars_per_line=20, max_lines=max_lines, pause_gap=60)
        for _ in range(20):
            texts = ["x" * rng.randint(1, 24) for _ in range(rng.randint(1, 15))]
            words = [(t, i * 0.1, (i + 1) * 0.1) for i, t in enumerate(texts)]
            cues = make_cues(say(words), limits=limits)
            assert " ".join(" ".join(c.lines) for c in cues) == " ".join(texts)
            for cue in cues:
                assert len(cue.lines) <= max_lines
                for line in cue.lines:
                    assert len(line) <= 20 or " " not in line


def test_overlapping_word_times_never_make_overlapping_cues():
    words = [("one", 0.0, 2.0), ("two", 1.0, 1.5), ("three", 1.2, 1.4), ("four", 1.3, 3.0)]
    one = say(words[:2])
    two = say(words[2:])
    cues = make_cues(Transcript(model="stub", language="en", segments=one.segments + two.segments))
    assert " ".join(" ".join(c.lines) for c in cues) == "one two three four"
    for a, b in zip(cues, cues[1:], strict=False):
        assert a.end <= b.start
    assert all(c.end > c.start for c in cues)


def test_whitespace_in_a_no_space_segment_without_words_is_not_a_word():
    segment = Segment(start=0.0, end=2.0, text="你好 世界", words=[])
    cues = make_cues(Transcript(model="stub", language="zh", segments=[segment]))
    assert [c.lines for c in cues] == [("你好世界",)]
