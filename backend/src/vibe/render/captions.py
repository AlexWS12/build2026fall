"""Captions (F-61): subtitle cues cut from the word-timestamped transcript.

Captions are derived, not an op: nothing is stored, so there is nothing to undo. The cues come
from the transcript alone (and, later, the timeline state), the way ``review_queue`` comes from
the op log. Times are seconds.

The limits in ``CaptionLimits`` are common subtitling guidelines (about 42 characters a line, two
lines, 0.8 to 6 seconds on screen). They are not measured on our videos.

Pure: no files, no video and no network. ``cue_at`` is the lookup a per-frame burn-in would use.
"""

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass

from vibe.modules.transcribe import Transcript

_NO_SPACE_LANGUAGES = frozenset({"zh", "ja", "th", "lo", "km", "my"})
"""Languages written without spaces between words: words are joined with nothing."""

_SENTENCE_END = (".", "?", "!", "…", "。", "？", "！")
_MIN_SENTENCE_CHARS = 15
"""A cue ends at a sentence end only once it has this many characters, so "Yes." isn't alone."""


@dataclass(frozen=True)
class CaptionLimits:
    max_chars_per_line: int = 42
    max_lines: int = 2
    max_duration: float = 6.0
    min_duration: float = 0.8
    pause_gap: float = 0.7
    """A silence this long between two words starts a new cue."""


DEFAULT_LIMITS = CaptionLimits()


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    lines: tuple[str, ...]


@dataclass(frozen=True)
class _Word:
    start: float
    end: float
    text: str
    new_cue: bool = False
    """True when this word must start a cue (it starts a transcript segment)."""


def make_cues(transcript: Transcript, *, limits: CaptionLimits = DEFAULT_LIMITS) -> list[Cue]:
    """Cut the transcript into cues, in order. The same input always gives the same cues."""
    sep = "" if _language(transcript) in _NO_SPACE_LANGUAGES else " "
    groups = _group(_words(transcript, sep), sep, limits)
    cues = []
    for i, group in enumerate(groups):
        start = group[0].start
        end = max(group[-1].end, start + limits.min_duration)
        if i + 1 < len(groups):
            # Reaching for the minimum duration must not run into the next cue.
            end = max(group[-1].end, min(end, groups[i + 1][0].start))
        lines = _lines([w.text for w in group], sep, limits)
        cues.append(Cue(start=start, end=end, lines=lines))
    return cues


def cue_at(cues: Sequence[Cue], t: float) -> Cue | None:
    """The cue showing at time ``t`` (start included, end excluded), or None. ``cues`` must be
    in order, as ``make_cues`` returns them."""
    i = bisect_right(cues, t, key=lambda cue: cue.start) - 1
    if i >= 0 and t < cues[i].end:
        return cues[i]
    return None


def _language(transcript: Transcript) -> str:
    return (transcript.language or "").split("-")[0].lower()


def _words(transcript: Transcript, sep: str) -> list[_Word]:
    words = []
    for segment in transcript.segments:
        first = len(words)
        for w in segment.words:
            if w.text.strip():
                words.append(_Word(w.start, w.end, w.text.strip()))
        if len(words) == first and segment.text.strip():
            words.extend(_guess_words(segment.start, segment.end, segment.text.strip(), sep))
        if len(words) > first:
            words[first] = _Word(words[first].start, words[first].end, words[first].text, True)
    return words


def _guess_words(start: float, end: float, text: str, sep: str) -> list[_Word]:
    """Words for a segment that has no word times: its time shared out by characters."""
    tokens = text.split() if sep else list(text)
    if not tokens:
        return []
    total = sum(len(t) for t in tokens)
    words = []
    seen = 0
    for token in tokens:
        a = start + (end - start) * seen / total
        seen += len(token)
        words.append(_Word(a, start + (end - start) * seen / total, token))
    return words


def _group(words: list[_Word], sep: str, limits: CaptionLimits) -> list[list[_Word]]:
    groups: list[list[_Word]] = []
    current: list[_Word] = []
    length = 0
    for word in words:
        if current and _starts_new_cue(current, length, word, sep, limits):
            groups.append(current)
            current, length = [], 0
        length += len(word.text) + (len(sep) if current else 0)
        current.append(word)
    if current:
        groups.append(current)
    return groups


def _starts_new_cue(
    current: list[_Word], length: int, word: _Word, sep: str, limits: CaptionLimits
) -> bool:
    previous = current[-1]
    return (
        word.new_cue
        or word.start - previous.end >= limits.pause_gap
        or length + len(sep) + len(word.text) > limits.max_lines * limits.max_chars_per_line
        or word.end - current[0].start > limits.max_duration
        or (previous.text.endswith(_SENTENCE_END) and length >= _MIN_SENTENCE_CHARS)
    )


def _lines(texts: list[str], sep: str, limits: CaptionLimits) -> tuple[str, ...]:
    """Lay the words out in at most ``max_lines`` lines, never splitting a word."""
    width = limits.max_chars_per_line
    whole = sep.join(texts)
    if len(whole) <= width or limits.max_lines < 2:
        return (whole,)
    # Two lines, split as near the middle as every line still fits.
    best = None
    for i in range(1, len(texts)):
        first, second = sep.join(texts[:i]), sep.join(texts[i:])
        if len(first) <= width and len(second) <= width:
            if best is None or abs(len(first) - len(second)) < best[0]:
                best = (abs(len(first) - len(second)), first, second)
    if best:
        return best[1], best[2]
    # Some word is too long for a line: fill lines greedily, the last one takes the overflow.
    lines: list[list[str]] = [[]]
    for text in texts:
        if (
            lines[-1]
            and len(sep.join([*lines[-1], text])) > width
            and len(lines) < limits.max_lines
        ):
            lines.append([])
        lines[-1].append(text)
    return tuple(sep.join(line) for line in lines)
