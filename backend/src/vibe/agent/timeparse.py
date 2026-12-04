"""Time phrases in plain requests ("0:10 to 0:20", "the first 5 seconds", "after 1:30").

Pure functions, no video needed. Phrases that need the video's duration ("first half",
"last 10 seconds") or its clips ("the second clip", F-62) come back as text for a
``resolve_time`` step, not as numbers.
"""

import re

from pydantic import ValidationError

from vibe.contract import WHOLE_CLIP, TimeRange
from vibe.toolbox.timecodes import AFTER as _AFTER
from vibe.toolbox.timecodes import BEFORE as _BEFORE
from vibe.toolbox.timecodes import BETWEEN as _BETWEEN
from vibe.toolbox.timecodes import CLIP as _CLIP
from vibe.toolbox.timecodes import FRACTION as _HALF
from vibe.toolbox.timecodes import LEADING_WORDS as _LEADING_WORDS
from vibe.toolbox.timecodes import SPAN as _RANGE
from vibe.toolbox.timecodes import TS as _TS
from vibe.toolbox.timecodes import TimeParseError, is_bare_number, parse_timestamp

__all__ = ["TimeParseError", "parse_time_phrase", "parse_timestamp"]

# The range grammar lives in toolbox/timecodes.py, shared with resolve_range (F-12).
_WHOLE = re.compile(r"(?:the\s+)?(?:whole|entire|full)\s+(?:video|clip|thing)")
_FIRST = re.compile(rf"(?:the\s+)?first\s+({_TS})")
_LAST = re.compile(rf"(?:the\s+)?last\s+({_TS})")
# "2 seconds starting at 0:03" ("for" is already gone) and "starting at 0:03 for 2 seconds".
_FOR_FROM = re.compile(rf"({_TS})\s+(?:starting|beginning)\s+(?:at|from)\s+({_TS})")
_FROM_FOR = re.compile(rf"(?:starting\s+at|beginning\s+at|from)\s+({_TS})\s+for\s+({_TS})")
_AT = re.compile(rf"at\s+({_TS})")


def parse_time_phrase(text: str) -> TimeRange | str | None:
    """A time range, a duration-relative phrase (for ``resolve_time``), or None.

    The whole text must be the time phrase: anything left over means it isn't one, so
    "faces except mine" gives None rather than a wrong guess. Raises ``TimeParseError`` for a
    range that is empty or backwards, and for a bare number ("10 to 20", "the first 5"),
    which could be seconds or minutes.
    """
    text = _LEADING_WORDS.sub("", text.strip())
    if match := _RANGE.fullmatch(text) or _BETWEEN.fullmatch(text):
        return _range(match.group(1), match.group(2))
    if _WHOLE.fullmatch(text):
        return WHOLE_CLIP
    if match := _HALF.fullmatch(text):
        return match.group(1)
    if _CLIP.fullmatch(text):  # "the second clip" (F-62): resolve_time knows the clips
        return text
    if match := _FIRST.fullmatch(text):
        # Through resolve_time like "last N", so a span longer than the video is caught
        # ("cut the first 2 minutes" of a 1-minute clip must not cut everything).
        return f"first {_explicit(match.group(1))}"
    if match := _LAST.fullmatch(text):
        return f"last {_explicit(match.group(1))}"
    if match := _FOR_FROM.fullmatch(text):
        return _lasting(start=match.group(2), length=match.group(1))
    if match := _FROM_FOR.fullmatch(text):
        return _lasting(start=match.group(1), length=match.group(2))
    if match := _AT.fullmatch(text):
        at = match.group(1).strip()
        raise TimeParseError(
            f"An edit needs a stretch of time, not one moment: from {at} to when? "
            f"Try 'from {at} to …', 'after {at}', or 'for 2 seconds starting at {at}'."
        )
    if match := _AFTER.fullmatch(text):
        return _range(match.group(1), None)
    if match := _BEFORE.fullmatch(text):
        return _range(None, match.group(1))
    return None


def _explicit(timestamp: str) -> str:
    """``timestamp`` if it says its unit ("0:10", "10 seconds"); a bare "10" is asked about."""
    timestamp = timestamp.strip()
    if is_bare_number(timestamp):
        raise TimeParseError(
            f"Is {timestamp!r} in seconds or minutes? Add the unit, like '{timestamp} seconds', "
            "or write a clock time like 1:30."
        )
    return timestamp


def _lasting(start: str, length: str) -> TimeRange:
    """ "2 seconds starting at 0:03" is 0:03–0:05."""
    begin = parse_timestamp(_explicit(start))
    return TimeRange(start=begin, end=begin + parse_timestamp(_explicit(length)))


def _range(start: str | None, end: str | None) -> TimeRange:
    """A range from written times. ``start=None`` is the start of the video."""
    start_s = 0.0 if start is None else parse_timestamp(_explicit(start))
    end_s = None if end is None else parse_timestamp(_explicit(end))
    try:
        return TimeRange(start=start_s, end=end_s)
    except ValidationError:
        if start is None:
            raise TimeParseError(
                f"There's nothing before {end.strip()}. Give a time after the start."
            ) from None
        raise TimeParseError(
            f"The end ({end.strip()}) is before or at the start ({start.strip()}). "
            "Which range did you mean?"
        ) from None
