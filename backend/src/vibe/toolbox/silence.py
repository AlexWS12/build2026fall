"""``find_silences``: where nobody is heard, as time ranges for ``cut_ranges`` ("cut the silences").

The levels come from the context (``ToolContext.loudness``), measured from the audio by
``vibe.video.loudness``, so this file stays pure Python: planning loads no media code.

A pause is a run of quiet hops at least ``min_seconds`` long *as the user sees the video now*:
time already cut is left out first, so the quiet either side of an earlier cut is one pause.
Quiet means below a threshold set from the clip's own levels (its loud parts and its quietest
parts), so a noisy room and a studio both work. A short sound inside a pause (a click, a
breath) doesn't end it. With a transcript (F-31), every word said is kept, even a quiet one, so
a soft word under the threshold is never cut. ``SILENCE_PAD_S`` of quiet stays beside the
words, so nothing sounds clipped.

The numbers below are not measured; tune them with real recordings.
"""

import math
from collections.abc import Sequence

from pydantic import Field

from vibe.contract import TimeRange
from vibe.contract.common import Model
from vibe.toolbox.context import LoudnessError, ToolContext
from vibe.toolbox.spec import ToolError
from vibe.toolbox.tools import _earlier_cuts, _range

SILENCE_MIN_S = 1.0
"""The shortest pause cut when the user gives no length."""
SILENCE_PAD_S = 0.15
"""Quiet kept on each side of a pause, beside the words (the same as ``SPEECH_PAD``)."""
SILENCE_BLIP_S = 0.1
"""A sound shorter than this inside a pause (a click, a tap) doesn't end the pause."""
LOUD_PERCENTILE = 0.95
QUIET_PERCENTILE = 0.05
"""The clip's speaking level and its quietest level: what the threshold sits between."""
THRESHOLD_SHARE = 0.35
"""The automatic threshold sits this far up from the quietest level towards the speaking level..."""
THRESHOLD_DROP_DB = 35.0
"""...and never more than this far below the speaking level, so a studio's digital silence
doesn't push it down so far that quiet talk counts as a pause."""
SPREAD_MIN_DB = 10.0
"""Less than this between the speaking level and the quietest one: the sound never really drops
(music, noise all through), so pauses can't be told apart and nothing is cut."""
HEARD_MIN_DBFS = -60.0
"""A clip whose speaking level is below this has nothing to hear: all of it is silence."""
_SILENT_DBFS = -120.0
"""What digital silence (``-inf``) and the time past the end of the audio count as."""


class FindSilencesArgs(Model):
    min_seconds: float = Field(
        default=SILENCE_MIN_S,
        ge=0.2,
        le=600,
        description="Only pauses at least this long, in seconds ('pauses longer than 2 seconds' "
        f"= 2). Default {SILENCE_MIN_S:g}.",
    )
    threshold_db: float | None = Field(
        default=None,
        ge=6,
        le=80,
        description="How far below the clip's speaking level, in dB, counts as silent. Null = "
        "set from the clip's own levels; give it only if the user asks for a stricter or looser "
        "level.",
    )
    time_range: TimeRange | None = Field(
        default=None,
        description="Only look here ('in the first half'). Null = the whole clip.",
    )


class FindSilencesResult(Model):
    time_ranges: list[TimeRange] = Field(
        min_length=1,
        description="Source-time ranges with nobody heard, each pause minus a little quiet beside "
        "the words, in order. Pass them to cut_ranges.",
    )
    min_seconds: float = Field(description="The shortest pause that counted.")
    seconds: float = Field(description="How much time the ranges add up to.")
    words_kept: bool = Field(
        description="True if a transcript was read, so every word said is kept even if quiet."
    )


def _percentile(ordered: Sequence[float], q: float) -> float:
    return ordered[round(q * (len(ordered) - 1))]


def _threshold(name: str, db: Sequence[float], args: FindSilencesArgs) -> float:
    """The level below which a hop is quiet, set from the clip's own levels."""
    ordered = sorted(db)
    loud = _percentile(ordered, LOUD_PERCENTILE)
    if loud < HEARD_MIN_DBFS:
        raise ToolError(
            f"{name}: nothing can be heard in this video, so all of it is silent; I won't cut "
            "the whole video"
        )
    if args.threshold_db is not None:
        return loud - args.threshold_db
    quiet = _percentile(ordered, QUIET_PERCENTILE)
    spread = loud - quiet
    if spread < SPREAD_MIN_DB:
        raise ToolError(
            f"{name}: the sound never drops much below its usual level (music or noise all "
            "through?), so I can't tell the pauses from the rest. Cut them by time instead, "
            "e.g. cut 0:12 to 0:15"
        )
    return max(quiet + THRESHOLD_SHARE * spread, loud - THRESHOLD_DROP_DB)


def _cut_hops(n: int, hop: float, cuts: Sequence[TimeRange]) -> list[bool]:
    """Which hops an earlier cut removed (by the hop's middle)."""
    gone = [False] * n
    for cut in cuts:
        end = math.inf if cut.end is None else cut.end
        first = max(0, math.ceil(cut.start / hop - 0.5))
        last = n if end == math.inf else min(n, math.ceil(end / hop - 0.5))
        for i in range(first, last):
            gone[i] = True
    return gone


def _said_hops(
    ctx: ToolContext, n: int, hop: float, gone: Sequence[bool] | None = None
) -> list[bool]:
    """Which hops a transcript word (padded by ``SILENCE_PAD_S``) covers: those are kept. A word
    an earlier cut removed (by its middle hop, as in ``gone``) isn't heard any more, so it keeps
    nothing; its padding would otherwise split the pause beside the cut (dry run 4)."""
    said = [False] * n
    if ctx.transcript is None:
        return said
    for segment in ctx.transcript.segments:
        spans = [(w.start, w.end) for w in segment.words]
        if not spans and segment.text.strip():
            spans = [(segment.start, segment.end)]
        for start, end in spans:
            middle = min(n - 1, max(0, int((start + end) / 2 / hop)))
            if gone is not None and gone[middle]:
                continue
            first = max(0, math.floor((start - SILENCE_PAD_S) / hop))
            last = min(n, math.ceil((end + SILENCE_PAD_S) / hop))
            for i in range(first, last):
                said[i] = True
    return said


def _runs(flags: Sequence[bool]) -> list[tuple[int, int]]:
    """``[start, end)`` of each run of True."""
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for p, flag in enumerate(flags):
        if flag and start is None:
            start = p
        elif not flag and start is not None:
            runs.append((start, p))
            start = None
    if start is not None:
        runs.append((start, len(flags)))
    return runs


def _trimmed(
    pieces: list[tuple[float, float]], lead: float, tail: float
) -> list[tuple[float, float]]:
    """``pieces`` (in order) with ``lead`` seconds taken off the front and ``tail`` off the back,
    across pieces if one is shorter; pieces left empty are dropped."""
    out = list(pieces)
    while out and lead > 1e-9:
        a, b = out[0]
        take = min(lead, b - a)
        lead -= take
        out[0] = (a + take, b)
        if out[0][1] - out[0][0] <= 1e-9:
            out.pop(0)
    while out and tail > 1e-9:
        a, b = out[-1]
        take = min(tail, b - a)
        tail -= take
        out[-1] = (a, b - take)
        if out[-1][1] - out[-1][0] <= 1e-9:
            out.pop()
    return out


def find_silences(args: FindSilencesArgs, ctx: ToolContext) -> FindSilencesResult:
    """Every pause at least ``min_seconds`` long, as source-time ranges for ``cut_ranges``.

    Refused, never guessed, when nothing can listen to the video, it has no sound, the sound
    never drops (so pauses can't be told apart), no pause is long enough, or what's left of the
    video is all silence (cutting it would cut everything).
    """
    name = "find_silences"
    if ctx.loudness is None:
        raise ToolError(f"{name}: nothing here can listen to this video")
    try:
        hop, measured = ctx.loudness.levels()
    except LoudnessError as exc:
        raise ToolError(f"{name}: couldn't listen to this video: {exc}") from None
    db = [x if math.isfinite(x) else _SILENT_DBFS for x in measured]
    if not db or hop <= 0:
        raise ToolError(f"{name}: this video has no sound to listen to")
    duration = ctx.duration if ctx.duration is not None else len(db) * hop
    n = max(1, math.ceil(duration / hop - 1e-9))
    # The clip's levels set the threshold; audio that ends before the video is silence after.
    threshold = _threshold(name, db[:n], args)
    db = (db + [_SILENT_DBFS] * n)[:n]

    gone = _cut_hops(n, hop, _earlier_cuts(name, ctx))
    on_screen = [i for i in range(n) if not gone[i]]  # source hops, in the order they're seen
    if not on_screen:
        raise ToolError(f"{name}: the whole video is already cut")
    within = args.time_range
    first, last = 0, n
    if within is not None:
        first = max(0, math.floor(within.start / hop + 1e-9))
        last = n if within.end is None else min(n, math.ceil(within.end / hop - 1e-9))
    looked = [i for i in on_screen if first <= i < last]
    where = "" if within is None else f" from {_range(within)}"
    if not looked:
        raise ToolError(f"{name}: there's nothing left to look at{where}")

    quiet = [db[i] < threshold for i in looked]
    blip = max(1, round(SILENCE_BLIP_S / hop))
    for start, end in _runs([not q for q in quiet]):
        if 0 < start and end < len(quiet) and end - start <= blip:
            quiet[start:end] = [True] * (end - start)  # a click inside a pause
    said = _said_hops(ctx, n, hop, gone)
    quiet = [q and not said[i] for q, i in zip(quiet, looked, strict=True)]

    min_hops = math.ceil(args.min_seconds / hop - 1e-9)
    pieces: list[tuple[float, float]] = []
    for start, end in _runs(quiet):
        if end - start < min_hops:
            continue
        # One pause on screen may be several pieces of source time, split by earlier cuts.
        run = [(i * hop, duration if i + 1 == n else (i + 1) * hop) for i in looked[start:end]]
        joined = [run[0]]
        for a, b in run[1:]:
            if a - joined[-1][1] < 1e-9:
                joined[-1] = (joined[-1][0], b)
            else:
                joined.append((a, b))
        # Quiet stays beside the words; at the very start or end of the video there are none.
        lead = 0.0 if looked[start] == on_screen[0] else SILENCE_PAD_S
        tail = 0.0 if looked[end - 1] == on_screen[-1] else SILENCE_PAD_S
        pieces.extend(_trimmed(joined, lead, tail))
    if not pieces:
        raise ToolError(
            f"{name}: no pause of {args.min_seconds:g} s or longer was found{where}; try a "
            "shorter one, e.g. cut the pauses longer than 0.5 seconds"
        )
    seconds = math.fsum(b - a for a, b in pieces)
    left = math.fsum(min((i + 1) * hop, duration) - i * hop for i in on_screen)
    if seconds >= left - 1e-6:
        raise ToolError(
            f"{name}: everything left in the video is silent, so cutting the silences would "
            "cut the whole video"
        )
    time_ranges = [TimeRange(start=round(a, 3), end=round(b, 3)) for a, b in pieces]
    return FindSilencesResult(
        time_ranges=time_ranges,
        min_seconds=args.min_seconds,
        seconds=round(seconds, 3),
        words_kept=ctx.transcript is not None,
    )
