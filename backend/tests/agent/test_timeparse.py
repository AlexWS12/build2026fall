"""F-05: time phrases in plain requests. Pure functions: no video, no network."""

import pytest

from vibe.agent.timeparse import TimeParseError, parse_time_phrase, parse_timestamp
from vibe.contract import TimeRange


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("10", 10),
        ("1.5", 1.5),
        ("10s", 10),
        ("10 seconds", 10),
        ("2 minutes", 120),
        ("0:10", 10),
        ("1:30", 90),
        ("1:02:03", 3723),
        ("0:10.5", 10.5),
    ],
)
def test_parse_timestamp_accepts_common_formats(text: str, seconds: float) -> None:
    assert parse_timestamp(text) == seconds


@pytest.mark.parametrize("text", ["", "abc", "1:75", "1::2", "-5", "1:5", "1:30 minutes"])
def test_parse_timestamp_rejects_bad_input(text: str) -> None:
    with pytest.raises(TimeParseError):
        parse_timestamp(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0:10 to 0:20", TimeRange(start=10, end=20)),
        ("from 0:10 to 0:20", TimeRange(start=10, end=20)),
        ("0:05-0:08", TimeRange(start=5, end=8)),
        ("between 0:10 and 0:20", TimeRange(start=10, end=20)),
        ("after 1:30", TimeRange(start=90)),
        ("from 0:30 on", TimeRange(start=30)),
        ("before 0:30", TimeRange(start=0, end=30)),
        ("until 1:00", TimeRange(start=0, end=60)),
        ("for the whole video", TimeRange(start=0)),
        ("the entire clip", TimeRange(start=0)),
    ],
)
def test_parse_time_phrase_gives_ranges(text: str, expected: TimeRange) -> None:
    assert parse_time_phrase(text) == expected


@pytest.mark.parametrize(
    ("text", "phrase"),
    [
        ("for the first half", "first half"),
        ("the second half", "second half"),
        ("the last 10 seconds", "last 10 seconds"),
        ("for the first 5 seconds", "first 5 seconds"),
        ("the first 0:05", "first 0:05"),
    ],
)
def test_duration_relative_phrases_are_left_for_resolve_time(text: str, phrase: str) -> None:
    assert parse_time_phrase(text) == phrase


@pytest.mark.parametrize(
    "text", ["him", "the guy in red", "except mine", "it", "nicely", "0:10 and 0:20"]
)
def test_text_that_is_not_a_time_phrase_gives_none(text: str) -> None:
    assert parse_time_phrase(text) is None


@pytest.mark.parametrize("text", ["0:20 to 0:10", "before 0:00", "0:10 to 0:10"])
def test_empty_or_backwards_ranges_raise(text: str) -> None:
    with pytest.raises(TimeParseError):
        parse_time_phrase(text)


@pytest.mark.parametrize(
    "text",
    ["10 to 20", "10 to 20 minutes", "0:10 to 20", "the first 5", "the last 10", "after 90"],
)
def test_bare_numbers_ask_seconds_or_minutes(text: str) -> None:
    with pytest.raises(TimeParseError, match="seconds or minutes"):
        parse_time_phrase(text)


def test_nothing_before_the_start_names_only_what_the_user_typed() -> None:
    with pytest.raises(TimeParseError) as caught:
        parse_time_phrase("before 0:00")

    assert str(caught.value) == "There's nothing before 0:00. Give a time after the start."


# --- Demo dry run bug 4: phrasings that used to get a misleading question -------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2 seconds starting at 0:03", TimeRange(start=3, end=5)),
        ("starting at 0:03 for 2 seconds", TimeRange(start=3, end=5)),
        ("from 1:00 for 30 seconds", TimeRange(start=60, end=90)),
    ],
)
def test_a_start_with_a_length(text: str, expected: TimeRange) -> None:
    assert parse_time_phrase(text) == expected


def test_a_single_moment_asks_for_a_stretch() -> None:
    with pytest.raises(TimeParseError, match="from 0:05 to when"):
        parse_time_phrase("at 0:05")


def test_a_bare_start_with_a_clock_end_is_still_asked() -> None:
    with pytest.raises(TimeParseError, match="seconds or minutes"):
        parse_time_phrase("from 5 to 1:30")
