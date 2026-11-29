"""F-61: caption cues from a transcript. No video, GPU or ffmpeg."""

import pytest

from vibe.modules.transcribe import Segment, Transcript, Word
from vibe.render import CaptionLimits, Cue, cue_at, make_cues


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
    assert "extraordinarily" in cues[0].lines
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
