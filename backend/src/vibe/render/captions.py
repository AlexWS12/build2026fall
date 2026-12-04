"""Captions (F-61): subtitle cues cut from the word-timestamped transcript.

Captions are derived, not an op: nothing is stored, so there is nothing to undo. The cues come
from the transcript and the timeline state, the way ``review_queue`` comes from the op log.
Times are seconds.

The edits shape the captions: words inside a cut are dropped, no cue spans a cut, and in output
timing the times shift to match the cut video. Words that overlap a mute are dropped too (a
caption must not show what the audio hides; unsure means hidden).

The limits in ``CaptionLimits`` are common subtitling guidelines (about 42 characters a line, two
lines, 0.8 to 6 seconds on screen). They are not measured on our videos.

Pure: no files, no video and no network. ``cue_at`` is the lookup a per-frame burn-in would use.
"""

import math
from bisect import bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from vibe.contract import TimelineState
from vibe.modules.diarize import Diarization, speaker_spans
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
    """True when this word must start a cue (it starts a segment, or a cut comes before it)."""


def make_cues(
    transcript: Transcript,
    state: TimelineState | None = None,
    *,
    timing: Literal["output", "source"] = "output",
    duration: float | None = None,
    limits: CaptionLimits = DEFAULT_LIMITS,
    muted_placeholder: str | None = None,
    diarization: "Diarization | None" = None,
) -> list[Cue]:
    """Cut the transcript into cues, in order. The same input always gives the same cues.

    With a ``state``, cut words are dropped and cues break at cuts. ``timing="output"`` gives
    times in the cut video, ``"source"`` keeps source times (for captions over the original).
    ``duration`` is the source length: no cue runs past it. Words overlapping a mute are dropped,
    or with ``muted_placeholder`` each run of them becomes one cue word with that text. A speaker
    mute (F-32) drops only words that speaker's turns overlap, which needs ``diarization``;
    without it, a speaker mute hides every word in its range (fail closed).
    """
    sep = "" if _language(transcript) in _NO_SPACE_LANGUAGES else " "
    words = _words(transcript, sep)
    cuts = []
    if state is not None:
        cuts = [(c.start, _until(c.end)) for c in state.cuts]
        words = _remove_cuts(_hide_muted(words, state, muted_placeholder, diarization), cuts)
    groups = _group(words, sep, limits)
    spans = []
    for i, group in enumerate(groups):
        start = group[0].start
        end = max(group[-1].end, start + limits.min_duration)
        # Reaching for the minimum duration must not run into the next cue or a cut.
        if i + 1 < len(groups):
            end = min(end, groups[i + 1][0].start)
        end = min([end, *(a for a, _ in cuts if a >= group[-1].end)])
        spans.append((start, max(group[-1].end, end), _lines([w.text for w in group], sep, limits)))
    return _place(_no_overlap(spans), state if timing == "output" else None, duration)


def _no_overlap(
    spans: list[tuple[float, float, tuple[str, ...]]],
) -> list[tuple[float, float, tuple[str, ...]]]:
    """Make the cues follow each other. Word times from the transcript can overlap, so a cue may
    end after the next one starts: its end is pulled back to that start (never below one
    millisecond of length), and if that still runs into the next cue, the next cue starts later.
    No cue is dropped."""
    out = [list(span) for span in spans]
    for cur, nxt in zip(out, out[1:], strict=False):
        if cur[1] > nxt[0]:
            cur[1] = max(nxt[0], cur[0] + 0.001)
            if nxt[0] < cur[1]:
                nxt[0] = cur[1]
                nxt[1] = max(nxt[1], nxt[0] + 0.001)
    return [(a, b, lines) for a, b, lines in out]


def _place(
    spans: list[tuple[float, float, tuple[str, ...]]],
    state: TimelineState | None,
    duration: float | None,
) -> list[Cue]:
    """Move source-time cues to output time (when ``state`` is given) and stop them at the end."""
    to_time: Callable[[float], float] = state.source_to_output if state else (lambda t: t)
    last = None if duration is None else to_time(duration)
    cues = []
    for start, end, lines in spans:
        start, end = to_time(start), to_time(end)
        if last is not None:
            start, end = min(start, last), min(end, last)
        if end > start:
            cues.append(Cue(start=start, end=end, lines=lines))
    return cues


def cue_at(cues: Sequence[Cue], t: float) -> Cue | None:
    """The cue showing at time ``t`` (start included, end excluded), or None. ``cues`` must be
    in order, as ``make_cues`` returns them."""
    i = bisect_right(cues, t, key=lambda cue: cue.start) - 1
    if i >= 0 and t < cues[i].end:
        return cues[i]
    return None


def to_srt(cues: Sequence[Cue]) -> str:
    """The cues as a SubRip (.srt) file: numbered blocks split by a blank line."""
    blocks = []
    for number, cue in enumerate(cues, start=1):
        start, end = _clock(cue, ",")
        blocks.append(f"{number}\n{start} --> {end}\n" + "\n".join(cue.lines) + "\n")
    return "\n".join(blocks)


def to_vtt(cues: Sequence[Cue]) -> str:
    """The cues as a WebVTT (.vtt) file. ``&``, ``<`` and ``>`` are escaped, which also keeps a
    ``-->`` in the text from reading as a timing line."""
    blocks = ["WEBVTT\n"]
    for cue in cues:
        start, end = _clock(cue, ".")
        text = "\n".join(cue.lines).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        blocks.append(f"{start} --> {end}\n{text}\n")
    return "\n".join(blocks)


def _clock(cue: Cue, point: str) -> tuple[str, str]:
    """``HH:MM:SS<point>mmm`` for the start and end, rounded to the millisecond. A cue that
    rounds to nothing gets one millisecond."""
    start = round(cue.start * 1000)
    end = max(round(cue.end * 1000), start + 1)
    return _stamp(start, point), _stamp(end, point)


def _stamp(ms: int, point: str) -> str:
    seconds, ms = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}{point}{ms:03}"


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


def _hide_muted(
    words: list[_Word],
    state: TimelineState,
    placeholder: str | None,
    diarization: Diarization | None = None,
) -> list[_Word]:
    """Drop the words that overlap a mute, even by a little. With a ``placeholder``, a run of
    them is replaced by one word with that text. A speaker mute only hides the words that
    speaker's turns overlap, when there's a ``diarization`` to tell; without one it hides every
    word in its range, as a plain mute does (a caption must not show what the audio hides)."""
    mutes = [(m.start, _until(m.end), m.speaker) for m in state.mutes]

    def muted(word: _Word) -> bool:
        for a, b, speaker in mutes:
            if not (word.start < b and word.end > a):
                continue
            if speaker is None or diarization is None:
                return True
            if speaker_spans(diarization, speaker, word.start, word.end):
                return True
        return False

    kept: list[_Word] = []
    carry = False  # a dropped word began a segment, so the next kept word does
    in_run = False
    for word in words:
        if not muted(word):
            kept.append(replace(word, new_cue=word.new_cue or carry))
            carry = in_run = False
        elif placeholder is None:
            carry = carry or word.new_cue
        elif in_run and not word.new_cue:
            kept[-1] = replace(kept[-1], end=word.end)
        else:
            kept.append(_Word(word.start, word.end, placeholder, word.new_cue or carry))
            carry, in_run = False, True
    return kept


def _remove_cuts(words: list[_Word], cuts: list[tuple[float, float]]) -> list[_Word]:
    """Drop the words inside a cut, clip the ones at a cut's edge, and break the cue at a cut."""
    kept: list[_Word] = []
    carry = False
    for word in words:
        piece = _largest_kept(word.start, word.end, cuts)
        if piece is None:
            carry = carry or word.new_cue
            continue
        start, end = piece
        cut_before = bool(kept) and any(a < start and b > kept[-1].end for a, b in cuts)
        kept.append(_Word(start, end, word.text, word.new_cue or carry or cut_before))
        carry = False
    return kept


def _largest_kept(
    start: float, end: float, cuts: list[tuple[float, float]]
) -> tuple[float, float] | None:
    """The longest part of ``start``..``end`` that no cut covers, or None if there is none."""
    if end <= start:
        return None if any(a <= start < b for a, b in cuts) else (start, end)
    pieces = [(start, end)]
    for a, b in cuts:
        halves = [(s, min(e, a)) for s, e in pieces] + [(max(s, b), e) for s, e in pieces]
        pieces = [(s, e) for s, e in halves if e > s]
    return max(pieces, key=lambda p: p[1] - p[0], default=None)


def _until(end: float | None) -> float:
    return math.inf if end is None else end


def _guess_words(start: float, end: float, text: str, sep: str) -> list[_Word]:
    """Words for a segment that has no word times: its time shared out by characters."""
    tokens = text.split() if sep else [c for c in text if not c.isspace()]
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
    for word in words:
        if current and _starts_new_cue(current, word, sep, limits):
            groups.append(current)
            current = []
        current.append(word)
    if current:
        groups.append(current)
    return groups


def _starts_new_cue(current: list[_Word], word: _Word, sep: str, limits: CaptionLimits) -> bool:
    previous = current[-1]
    return (
        word.new_cue
        or word.start - previous.end >= limits.pause_gap
        or not _fits([*(w.text for w in current), word.text], sep, limits)
        or word.end - current[0].start > limits.max_duration
        or (
            previous.text.endswith(_SENTENCE_END)
            and len(sep.join(w.text for w in current)) >= _MIN_SENTENCE_CHARS
        )
    )


def _fits(texts: Sequence[str], sep: str, limits: CaptionLimits) -> bool:
    """Whether the words fit in ``max_lines`` lines of ``max_chars_per_line``, filled left to
    right. A word wider than a line fits only when it is the cue's only word."""
    width = limits.max_chars_per_line
    if len(texts) == 1:
        return True
    lines, used = 1, -len(sep)
    for text in texts:
        if len(text) > width:
            return False
        if used + len(sep) + len(text) > width:
            lines, used = lines + 1, -len(sep)
        used += len(sep) + len(text)
    return lines <= limits.max_lines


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
