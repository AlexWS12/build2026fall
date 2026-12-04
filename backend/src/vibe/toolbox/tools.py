"""The tools: argument and result models, and the code that runs each one.

Query tools return compact JSON (ids, ranges, counts), never images. Edit tools build contract
ops and append them to the timeline; they never touch pixels or audio.
"""

import math
import re
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Annotated, Literal

from pydantic import Field

from vibe.contract import (
    AddAudioFilter,
    AddMask,
    AddRule,
    ConfirmMask,
    ContractError,
    Cut,
    MoveClip,
    Mute,
    Op,
    Redo,
    RemoveClip,
    RemoveMask,
    RemoveRule,
    Rule,
    SetBackground,
    SetEffect,
    TimeRange,
    Track,
    Undo,
    Unmute,
)
from vibe.contract.common import HEX_COLOR, REMOVE_EFFECTS, BackgroundEffect, Effect, Model
from vibe.contract.state import Span
from vibe.toolbox.context import DescriberError, IdentityError, ToolContext, TopicJudgeError
from vibe.toolbox.spec import ToolError
from vibe.toolbox.time_range import TimeRangeError, check_range, resolve_range

# --- find_objects -------------------------------------------------------------------------


class FindObjectsArgs(Model):
    label: str = Field(min_length=1, description='Detector label, e.g. "face", "person".')


class FindObjectsResult(Model):
    track_ids: list[str]
    count: int


def find_objects(args: FindObjectsArgs, ctx: ToolContext) -> FindObjectsResult:
    """**Stub:** filters the tracks in the context. Real detection comes from F-10 via F-08.

    No tracks at all (``None``) means the video hasn't been analysed, which is an error: "blur
    all faces" must not succeed with nothing masked (privacy fails closed). An empty list means
    it was analysed and nothing is there.
    """
    if ctx.tracks is None:
        raise ToolError(
            f"find_objects: no analysis for this video, so I can't tell where any {args.label!r} is"
        )
    ids = [t.track_id for t in ctx.tracks if t.label == args.label]
    return FindObjectsResult(track_ids=ids, count=len(ids))


# --- selected_targets ---------------------------------------------------------------------


class SelectedTargetsArgs(Model):
    pass


class SelectedTargetsResult(Model):
    track_ids: list[str]
    count: int


def selected_targets(args: SelectedTargetsArgs, ctx: ToolContext) -> SelectedTargetsResult:
    """What the user pointed at with this request (F-66): a click or a drawn box, already turned
    into track ids by the API before planning. The planner only gets this tool when a request
    carries a selection, and never writes the ids itself.

    No selection is an error: "blur this" must not succeed with nothing masked.
    """
    if not ctx.selection:
        raise ToolError(
            "selected_targets: nothing is pointed at. Turn on Target mode, choose 'Point out', "
            "click or drag a box around it, then send the request"
        )
    ids = list(dict.fromkeys(t.track_id for t in ctx.selection))
    return SelectedTargetsResult(track_ids=ids, count=len(ids))


# --- find_by_description ------------------------------------------------------------------


class FindByDescriptionArgs(Model):
    label: str = Field(min_length=1, description='Detector label to choose among, e.g. "person".')
    description: str = Field(
        min_length=1,
        description='What tells the targets apart, as the user said it: "in red", '
        '"wearing a hat". Not a name or "me": identity is a different question.',
    )
    exclude: bool = Field(
        default=False,
        description='False: the tracks that match ("the person in red"). True: every track '
        'with the label except the ones that match ("everyone except the person in red").',
    )
    unsure: Literal["mask", "leave"] = Field(
        default="mask",
        description='What to do with tracks the answer is unsure for. "mask" (the default, '
        'privacy fails closed): they are returned too. "leave": only sure answers are returned; '
        "use it only when the user asks for sure matches only.",
    )


class FindByDescriptionResult(Model):
    track_ids: list[str]
    count: int
    unsure: list[str] = Field(
        description="The tracks the answer was unsure for, so the agent can say so and the "
        'review queue can show them. In track_ids unless the request said unsure="leave".'
    )
    left_out: int = Field(description="Tracks with the label that are not in track_ids.")


def find_by_description(args: FindByDescriptionArgs, ctx: ToolContext) -> FindByDescriptionResult:
    """The tracks with ``label`` that match a description, or with ``exclude`` all but those.

    Unsure tracks are returned either way (privacy fails closed): "blur the person in red"
    masks anyone who might be them, and "blur everyone except the person in red" leaves out
    only the tracks that surely are. A track the describer says nothing about is unsure.

    ``unsure="leave"`` is the user saying "only the ones you're sure about": unsure tracks are
    reported but not returned. Nobody sure is then an error, not an empty answer.
    """
    name = "find_by_description"
    if ctx.tracks is None:
        raise ToolError(
            f"{name}: no analysis for this video, so I can't tell where any {args.label!r} is"
        )
    if ctx.describer is None:
        raise ToolError(f"{name}: nothing here can look at the video to check {args.description!r}")
    candidates = [t for t in ctx.tracks if t.label == args.label]
    if not candidates:
        return FindByDescriptionResult(track_ids=[], count=0, unsure=[], left_out=0)
    try:
        verdicts = ctx.describer.ask(candidates, args.description, ctx.tracks)
    except DescriberError as exc:
        raise ToolError(f"{name}: couldn't check {args.description!r}: {exc}") from None
    leave_out = "yes" if args.exclude else "no"
    ids, unsure = [], []
    for track in candidates:
        verdict = verdicts.get(track.track_id, "unsure")
        if verdict == leave_out:
            continue
        if verdict not in ("yes", "no"):
            unsure.append(track.track_id)
            if args.unsure == "leave":
                continue
        ids.append(track.track_id)
    if not ids and unsure:
        raise ToolError(
            f"{name}: no {args.label} surely matches {args.description!r}, and {len(unsure)} "
            "might: point at the one you mean (Target, then Point out) and say what to do with it"
        )
    return FindByDescriptionResult(
        track_ids=ids, count=len(ids), unsure=unsure, left_out=len(candidates) - len(ids)
    )


# --- tracks_not_matching_identity ---------------------------------------------------------

DEFAULT_IDENTITY = "id_me"
"""The id ``python -m vibe.modules.identity enroll ... --id id_me`` stores and ``vibe.live
--identity id_me`` checks: "me" in a chat request."""

IDENTITY_ID_PATTERN = r"^id_[a-z0-9_]{1,40}$"
"""Same as ``vibe.modules.identity.template.ID_PATTERN``: a tag, never a person's name."""


class TracksNotMatchingIdentityArgs(Model):
    labels: list[str] = Field(
        default_factory=lambda: ["person", "face"],
        min_length=1,
        description='Detector labels to choose among: ["person", "face"] for "everyone except '
        'me", ["face"] for "faces except mine".',
    )
    identity: str = Field(
        default=DEFAULT_IDENTITY,
        pattern=IDENTITY_ID_PATTERN,
        description='The enrolled identity to leave visible: "id_me" for "me". A tag, never a '
        "name.",
    )


class TracksNotMatchingIdentityResult(Model):
    track_ids: list[str] = Field(description="Every track with the labels that isn't surely them.")
    count: int
    kept: list[str] = Field(description="The tracks that surely are them: left out, so visible.")
    unsure: list[str] = Field(
        description="The tracks the check was unsure about. In track_ids: unsure means masked."
    )
    masked_by_label: dict[str, int] = Field(description="How many of track_ids have each label.")
    kept_by_label: dict[str, int] = Field(description="How many of kept have each label.")


def tracks_not_matching_identity(
    args: TracksNotMatchingIdentityArgs, ctx: ToolContext
) -> TracksNotMatchingIdentityResult:
    """Every track with one of ``labels`` except the ones that surely are the enrolled person
    (F-52 outside live mode): "blur everyone except me", "only I am visible".

    Privacy fails closed: a track the matcher is unsure about (too few face checks, a face it
    can't use, a borderline score) is returned, so it gets masked, and so is one it says
    nothing about. Not analysed, nothing to check with, or no face enrolled is an error, never
    "everyone is someone else" (which would hide the user too) or "nobody is" (which would
    hide no one).
    """
    name = "tracks_not_matching_identity"
    labels = list(dict.fromkeys(args.labels))
    if ctx.tracks is None:
        raise ToolError(
            f"{name}: no analysis for this video, so I can't tell where any {labels[0]!r} is"
        )
    if ctx.identity is None:
        raise ToolError(f"{name}: nothing here can check faces against an enrolled one")
    candidates = [t for t in ctx.tracks if t.label in labels]
    try:
        verdicts = ctx.identity.match(candidates, args.identity, ctx.tracks)
    except IdentityError as exc:
        raise ToolError(f"{name}: {exc}") from None
    ids, kept, unsure = [], [], []
    masked_by_label: dict[str, int] = {}
    kept_by_label: dict[str, int] = {}
    for track in candidates:
        verdict = verdicts.get(track.track_id, "unsure")
        if verdict == "yes":
            kept.append(track.track_id)
            kept_by_label[track.label] = kept_by_label.get(track.label, 0) + 1
            continue
        if verdict != "no":
            unsure.append(track.track_id)
        ids.append(track.track_id)
        masked_by_label[track.label] = masked_by_label.get(track.label, 0) + 1
    if candidates and not ids:
        raise ToolError(
            f"{name}: everyone I found is you ({args.identity}), so there's nobody else to hide"
        )
    return TracksNotMatchingIdentityResult(
        track_ids=ids,
        count=len(ids),
        kept=kept,
        unsure=unsure,
        masked_by_label=masked_by_label,
        kept_by_label=kept_by_label,
    )


# --- resolve_time -------------------------------------------------------------------------


class ResolveTimeArgs(Model):
    phrase: str = Field(
        min_length=1,
        description='A time phrase that needs the video\'s length: "first half", '
        '"second half", "the last third", "first 5 seconds", "last 0:10", "after 0:30", '
        '"before 1:00", "between 0:10 and 0:40"; in a project of several clips, "the second '
        'clip", "clip 3", "the last clip".',
    )


class ResolveTimeResult(Model):
    time_range: TimeRange


def resolve_time(args: ResolveTimeArgs, ctx: ToolContext) -> ResolveTimeResult:
    """The range ``args.phrase`` means in this video (F-12's ``resolve_range``).

    A missing duration is a plain ``ToolError``, not a ``TimeRangeError``, on purpose: the
    video hasn't been probed, which the user can't fix by rephrasing the time.
    """
    if ctx.duration is None:
        raise ToolError(f"resolve_time: needs the video duration to resolve {args.phrase!r}")
    try:
        return ResolveTimeResult(time_range=resolve_range(args.phrase, ctx.duration, ctx.clips))
    except TimeRangeError as exc:
        raise TimeRangeError(f"resolve_time: {exc}") from None


# --- find_speech --------------------------------------------------------------------------

SPEECH_PAD = 0.15
"""Seconds added on each side of a spoken phrase, because Whisper's word times are approximate
and a clipped word stays audible. shortcut: not measured, tune with F-09 speech labels."""


class FindSpeechArgs(Model):
    text: str = Field(min_length=1, description='Words as spoken, e.g. "hola" or "hello world".')


class FindSpeechResult(Model):
    time_range: TimeRange


def _plain_word(text: str) -> str:
    """One word lowercased without accents or punctuation, so "que" finds "¿Qué" and "dont"
    finds "don't" (but "don" doesn't)."""
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(re.findall(r"\w+", "".join(c for c in text if not unicodedata.combining(c))))


def _plain_words(text: str) -> list[str]:
    """``_plain_word`` for each whitespace-separated word, dropping ones with no letters."""
    return [w for w in map(_plain_word, text.split()) if w]


def find_speech(args: FindSpeechArgs, ctx: ToolContext) -> FindSpeechResult:
    """When ``text`` is said, from the video's transcript (F-31), padded by ``SPEECH_PAD``.

    Said more than once is an error that lists the times, so the user picks one instead of
    the tool guessing.
    """
    if ctx.transcript is None:
        raise ToolError("find_speech: this video has no transcript yet; transcribe it first")
    wanted = _plain_words(args.text)
    if not wanted:
        raise ToolError(f"find_speech: {args.text!r} has no words to look for")
    # Whole Whisper words, so a query never matches inside one ("it" in "it's").
    said = [
        (plain, word)
        for segment in ctx.transcript.segments
        for word in segment.words
        if (plain := _plain_word(word.text))
    ]
    n = len(wanted)
    hits = [said[i : i + n] for i in range(len(said) - n + 1)]
    hits = [h for h in hits if [plain for plain, _ in h] == wanted]
    if not hits:
        raise ToolError(f"find_speech: {args.text!r} isn't said in the transcript")
    if len(hits) > 1:
        times = ", ".join(f"{h[0][1].start:.2f}s" for h in hits)
        raise ToolError(
            f"find_speech: {args.text!r} is said {len(hits)} times (at {times}); "
            "edit the one you mean by its time instead, e.g. mute 0:12 to 0:13"
        )
    start = max(0.0, hits[0][0][1].start - SPEECH_PAD)
    end = hits[0][-1][1].end + SPEECH_PAD
    if ctx.duration is not None:
        end = min(end, ctx.duration)
    return FindSpeechResult(time_range=TimeRange(start=start, end=end))


# --- find_on_screen ----------------------------------------------------------------------


class FindOnScreenArgs(Model):
    label: str = Field(
        min_length=1,
        description='A detector label to find on screen: "dog", "car", "face", "license_plate".',
    )
    description: str | None = Field(
        default=None,
        min_length=1,
        description="Optional: only the tracks with the label that match this, as the user said "
        'it ("in red", "wearing a hat"). Only sure matches count; unsure tracks are left in '
        "the video and counted, so no cut rests on a guess.",
    )


class FindOnScreenResult(Model):
    time_ranges: list[TimeRange] = Field(
        description="Source-time ranges where the label is on screen, merged and padded, in order. "
        "Pass them to cut_ranges."
    )
    track_ids: list[str] = Field(description="The detector tracks the ranges came from.")
    count: int = Field(description="How many tracks are in track_ids.")
    left_out_uncertain: int = Field(
        description="Keyframes the detector was unsure of, ignored, so no cut rests on a guess."
    )
    left_out_short: int = Field(
        default=0,
        description="Sure sightings shorter than ONSCREEN_MIN_S, left in the video (likely false "
        "detections, but they may be real brief appearances).",
    )
    left_out_unsure: int = Field(
        default=0,
        description="With a description: tracks the judge was unsure match it, left in the video.",
    )


def _sure_matches(
    name: str, label: str, description: str, found: list[Track], ctx: ToolContext
) -> tuple[list[Track], int]:
    """The tracks in ``found`` the describer surely says match ``description``, and how many it
    was unsure of. A cut removes footage, so unlike a mask it only takes sure answers (D-030)."""
    if ctx.describer is None:
        raise ToolError(f"{name}: nothing here can look at the video to check {description!r}")
    try:
        verdicts = ctx.describer.ask(found, description, ctx.tracks)
    except DescriberError as exc:
        raise ToolError(f"{name}: couldn't check {description!r}: {exc}") from None
    sure = [t for t in found if verdicts.get(t.track_id) == "yes"]
    unsure = sum(verdicts.get(t.track_id, "unsure") not in ("yes", "no") for t in found)
    if not sure and unsure:
        raise ToolError(
            f"{name}: no {label} surely matches {description!r} ({unsure} might), and a cut "
            "only takes sure matches"
        )
    if not sure:
        raise ToolError(f"{name}: no {label} {description} was seen on screen")
    return sure, unsure


def _stretches(track_id: str, times: Sequence[float]) -> list[tuple[float, float, str]]:
    """Runs of sure sightings in one track's keyframe times; a gap over ONSCREEN_GAP_S splits."""
    runs: list[tuple[float, float, str]] = []
    for t in times:
        if runs and t - runs[-1][1] <= ONSCREEN_GAP_S:
            runs[-1] = (runs[-1][0], t, track_id)
        else:
            runs.append((t, t, track_id))
    return runs


_PIECE_MIN_S = 0.25
"""A piece of a sighting left after the earlier cuts that is shorter than this is gone: that short,
it is only padding beside a cut (``ONSCREEN_PAD_S``, ``TRACKED_GRID_S``), not a sighting."""


def _uncut_pieces(
    start: float, end: float, cuts: Sequence[TimeRange], min_piece: float = _PIECE_MIN_S
) -> list[tuple[float, float]]:
    """``[start, end)`` minus ``cuts`` (merged, source time): the pieces left, in order, those
    shorter than ``min_piece`` dropped."""
    pieces: list[tuple[float, float]] = []
    at = start
    for cut in sorted(cuts, key=lambda c: c.start):
        if at >= end:
            break
        cut_end = end if cut.end is None else cut.end
        if cut_end <= at:
            continue
        if cut.start >= end:
            break
        if cut.start > at:
            pieces.append((at, cut.start))
        at = max(at, cut_end)
    if at < end:
        pieces.append((at, end))
    return [(s, e) for s, e in pieces if e - s >= min_piece]


def find_on_screen(args: FindOnScreenArgs, ctx: ToolContext) -> FindOnScreenResult:
    """Where a detector saw ``label``, as source-time ranges for ``cut_ranges``.

    With a ``description`` ("in red"), only the tracks the describer surely says match it count
    (F-13's judge); unsure ones stay in the video and are counted, and if none is sure, nothing
    is cut. Masks take unsure tracks too (privacy fails closed); a cut removes footage, so it
    doesn't rest on a guess, the same rule as uncertain keyframes below.

    Only detector tracks count: a box drawn by hand says where a person put it, not what the
    detector saw. Uncertain keyframes are left out and counted, so a cut never rests on a guess.
    The sure keyframes make stretches on screen; stretches close together join across tracks,
    stretches too short are dropped, and the rest are padded and rounded outward to the grid.
    """
    name = "find_on_screen"
    label = args.label.strip().lower()  # "Dog" from the LLM, " dog" from a CLI
    if label not in ON_SCREEN_LABELS and label.replace(" ", "_") in ON_SCREEN_LABELS:
        label = label.replace(" ", "_")  # "license plate"
    if label not in ON_SCREEN_LABELS:
        known = ", ".join(sorted(ON_SCREEN_LABELS))
        raise ToolError(f"{name}: can't find {args.label!r} on screen; it can find: {known}")
    if ctx.tracks is None:
        raise ToolError(
            f"{name}: analyse the video first, so I can tell where a {label} is on screen"
        )
    found = [t for t in ctx.tracks if t.label == label and t.source == "detector"]
    if not found:
        raise ToolError(
            f"{name}: no {label} was seen on screen; if the video was analysed for faces "
            f"only, re-analyse it with a detector that finds {label}"
        )
    unsure_tracks = 0
    if args.description is not None:
        found, unsure_tracks = _sure_matches(name, label, args.description, found, ctx)
    uncertain = 0
    stretches: list[tuple[float, float, str]] = []
    for track in found:
        sure = [k.t for k in track.keyframes if k.state != "uncertain"]
        uncertain += len(track.keyframes) - len(sure)
        stretches.extend(_stretches(track.track_id, sure))

    # Merge across tracks: sorted by start, a stretch that starts within the gap of the last one
    # extends it.
    merged: list[tuple[float, float, set[str]]] = []
    for start, end, track_id in sorted(stretches):
        if merged and start - merged[-1][1] <= ONSCREEN_GAP_S:
            last_start, last_end, sources = merged[-1]
            merged[-1] = (last_start, max(last_end, end), sources | {track_id})
        else:
            merged.append((start, end, {track_id}))

    padded: list[tuple[float, float, set[str]]] = []
    short = 0
    for start, end, sources in merged:
        if end - start < ONSCREEN_MIN_S:
            short += 1
            continue
        low = max(0.0, math.floor((start - ONSCREEN_PAD_S) / TRACKED_GRID_S) * TRACKED_GRID_S)
        high = math.ceil((end + ONSCREEN_PAD_S) / TRACKED_GRID_S) * TRACKED_GRID_S
        if ctx.duration is not None:
            high = min(high, ctx.duration)
        if high > low:
            padded.append((low, high, sources))
    if not padded:
        raise ToolError(
            f"{name}: no {label} was seen clearly on screen ({uncertain} uncertain "
            f"keyframes and {short} sightings under {ONSCREEN_MIN_S:g} s left out)"
        )
    # Time already cut is not on screen for the user: a sighting inside a cut is dropped, and
    # one that runs across a cut is listed as the pieces either side of it.
    cuts = _earlier_cuts(name, ctx)
    time_ranges: list[TimeRange] = []
    track_ids: set[str] = set()
    for low, high, sources in padded:
        for start, end in _uncut_pieces(low, high, cuts):
            time_ranges.append(TimeRange(start=start, end=end))
            track_ids |= sources
    if not time_ranges:
        raise ToolError(f"{name}: every {label} sighting is already cut")
    ids = sorted(track_ids)
    return FindOnScreenResult(
        time_ranges=time_ranges,
        track_ids=ids,
        count=len(ids),
        left_out_uncertain=uncertain,
        left_out_short=short,
        left_out_unsure=unsure_tracks,
    )


# --- find_topic ---------------------------------------------------------------------------


class FindTopicArgs(Model):
    topic: str = Field(
        min_length=1, description='What is talked about, in the user\'s words: "the weather".'
    )
    which: int | None = Field(
        default=None,
        description="Only one stretch: 1 = the first time it's talked about, 2 = the second, "
        "-1 = the last. Null = every stretch.",
    )
    time_range: TimeRange | None = Field(
        default=None,
        description="Only look here ('in the first half'); stretches are clipped to it. "
        "Null = the whole clip.",
    )


class FindTopicResult(Model):
    time_ranges: list[TimeRange] = Field(
        min_length=1, description="Each stretch where the topic is talked about, in order."
    )


def find_topic(args: FindTopicArgs, ctx: ToolContext) -> FindTopicResult:
    """Where ``topic`` is talked about, from the video's transcript (F-31) and a topic judge.

    Each transcript segment gets a verdict; a run of segments in a row that are about the topic
    is one stretch, from the first one's start to the last one's end. Every stretch is returned
    unless ``which`` picks one. Not an edit that hides anyone, so "unsure" isn't cut: any
    segment the judge can't call is an error that lists the times, and the user decides.
    """
    if args.which == 0:
        raise ToolError("find_topic: which counts from 1 (the first time) or -1 (the last)")
    if ctx.transcript is None:
        raise ToolError("find_topic: this video has no transcript yet; transcribe it first")
    if ctx.topics is None:
        raise ToolError("find_topic: nothing here can tell what the speech is about")
    within = args.time_range
    said = [
        s
        for s in ctx.transcript.segments
        if s.text.strip() and s.end > s.start and _within(s.start, s.end, within)
    ]
    where = "" if within is None else f" from {_range(within)}"
    if not said:
        raise ToolError(f"find_topic: nothing is said{where}")
    # Speech already cut isn't heard any more: it isn't judged (so nobody is asked about it), and
    # a stretch that runs across a cut is the pieces either side of it, as in find_on_screen.
    cuts = _earlier_cuts("find_topic", ctx)
    segments = [s for s in said if _uncut(TimeRange(start=s.start, end=s.end), cuts)]
    if not segments:
        raise ToolError(f"find_topic: everything said{where} is already cut")
    try:
        verdicts = list(ctx.topics.judge([s.text.strip() for s in segments], args.topic))
    except TopicJudgeError as exc:
        raise ToolError(f"find_topic: {exc}") from None
    if len(verdicts) != len(segments):  # a bug in the judge, not something the user can fix
        raise TypeError(f"topic judge gave {len(verdicts)} verdicts for {len(segments)} passages")

    unsure = [
        piece
        for s, v in zip(segments, verdicts, strict=True)
        if v == "unsure"
        for piece in _uncut(_clip(s.start, s.end, within, ctx.duration), cuts)
    ]
    stretches: list[TimeRange] = []
    run_start: float | None = None
    for i, (segment, verdict) in enumerate(zip(segments, verdicts, strict=True)):
        if verdict == "yes" and run_start is None:
            run_start = segment.start
        if verdict == "yes" and (i + 1 == len(segments) or verdicts[i + 1] != "yes"):
            stretch = _clip(run_start, segment.end, within, ctx.duration)
            stretches.extend(_uncut(stretch, cuts))
            run_start = None

    topic = args.topic
    if unsure:
        sure = f" It is about it at {_ranges(stretches)}." if stretches else ""
        raise ToolError(
            f"find_topic: I can't tell whether {_ranges(unsure)} is about {topic!r}.{sure} "
            "Say which times to edit, e.g. cut 0:12 to 0:30"
        )
    if not stretches:
        raise ToolError(f"find_topic: nothing said{where} is about {topic!r}")
    if args.which is not None:
        index = args.which - 1 if args.which > 0 else len(stretches) + args.which
        if not 0 <= index < len(stretches):
            times = "once" if len(stretches) == 1 else f"{len(stretches)} times"
            raise ToolError(
                f"find_topic: {topic!r} is talked about {times}{where} "
                f"({_ranges(stretches)}), so there's no number {args.which}"
            )
        stretches = [stretches[index]]
    return FindTopicResult(time_ranges=stretches)


def _within(start: float, end: float, within: TimeRange | None) -> bool:
    """Whether ``start``–``end`` overlaps ``within`` (anywhere, if it's None)."""
    if within is None:
        return True
    return end > within.start and (within.end is None or start < within.end)


def _clip(start: float, end: float, within: TimeRange | None, duration: float | None) -> TimeRange:
    """``start``–``end`` inside ``within`` and the video."""
    if within is not None:
        start = max(start, within.start)
        end = end if within.end is None else min(end, within.end)
    if duration is not None:
        end = min(end, duration)
    return TimeRange(start=max(0.0, start), end=end)


def _uncut(r: TimeRange, cuts: Sequence[TimeRange]) -> list[TimeRange]:
    """The pieces of ``r`` that ``cuts`` leave. Untouched, ``r`` is kept however short ("Yes."
    is a segment too); only a sliver a cut left beside it is dropped."""
    end = math.inf if r.end is None else r.end
    if _uncut_pieces(r.start, end, cuts, min_piece=0.0) == [(r.start, end)]:
        return [r]
    return [TimeRange(start=s, end=e) for s, e in _uncut_pieces(r.start, end, cuts)]


def _ranges(ranges: Sequence[TimeRange]) -> str:
    return ", ".join(_range(r) for r in ranges)


# --- Edit tools ---------------------------------------------------------------------------


class EditResult(Model):
    op_ids: list[str]


class AddMaskArgs(Model):
    targets: list[str] = Field(min_length=1, description="Track ids to hide.")
    effect: Effect
    time_range: TimeRange | None = Field(default=None, description="Null = the whole clip.")
    while_tracked: bool = Field(
        default=False,
        description="False: every target stays hidden for the whole range; where the tracker "
        "lost it, its last box is held. True: each target is hidden only while its track "
        "exists (plus at least half a second each side), so the mask follows it and doesn't stay "
        "behind. The planner uses it for found targets (blur faces / people / plates) and one "
        "described target, not for 'everyone except ...', which hides bystanders all along.",
    )


class ConfirmMaskArgs(Model):
    targets: list[str] = Field(min_length=1, description="Track ids to mark as checked.")
    time_range: TimeRange = Field(
        description="The stretch that was checked; each target must be masked somewhere in it."
    )


class RemoveMaskArgs(Model):
    targets: list[str] = Field(min_length=1, description="Track ids whose mask to remove.")
    time_range: TimeRange | None = Field(
        default=None, description="Where to unmask them; the whole clip if null."
    )


class SetMaskEffectArgs(Model):
    targets: list[str] = Field(min_length=1, description="Track ids whose mask effect to change.")
    effect: Effect = Field(description="The new effect. Each mask keeps its own padding.")
    time_range: TimeRange | None = Field(
        default=None, description="Where to change it; the whole clip if null."
    )


class CorrectTrackArgs(Model):
    track_id: str = Field(min_length=1, description="The track whose masks move.")
    corrected: str = Field(
        min_length=1,
        description="Its corrected copy: a hand-drawn track (source user) the caller saved with "
        "a box fixed by hand. It gets every mask of track_id, same stretches and effects.",
    )


class CutRangeArgs(Model):
    time_range: TimeRange


class CutRangesArgs(Model):
    time_ranges: list[TimeRange] = Field(
        min_length=1,
        description="Source-time ranges to cut, e.g. from find_on_screen. One edit: undo "
        "takes them all back.",
    )


class KeepRangeArgs(Model):
    time_range: TimeRange = Field(description="The part to keep; everything else is cut.")


class MuteArgs(Model):
    time_range: TimeRange | None = Field(default=None, description="Null = the whole clip.")
    speaker: str | None = Field(
        default=None,
        description='Speaker id from diarization, e.g. "S2" for speaker 2; null = all audio.',
    )


class MuteRangesArgs(Model):
    time_ranges: list[TimeRange] = Field(
        min_length=1,
        description="Source-time ranges to silence, e.g. from find_topic. One edit: undo takes "
        "them all back.",
    )
    speaker: str | None = Field(default=None, description="Speaker id; null = all audio.")


class UnmuteArgs(Model):
    time_range: TimeRange | None = Field(default=None, description="Null = the whole clip.")
    speaker: str | None = Field(
        default=None, description="Speaker id; null = the all-audio mute, not every speaker."
    )


class UnmuteResult(EditResult):
    still_muted: list[str] = Field(
        description="Speakers still muted somewhere in the range; an all-audio unmute keeps "
        "them, so the agent says so instead of reporting that all the sound is back."
    )


class DenoiseArgs(Model):
    time_range: TimeRange | None = Field(default=None, description="Null = the whole clip.")
    strength: float | None = Field(
        default=None, ge=0, le=1, description="0 = off, 1 = strongest; null = strongest."
    )


class IsolateVoiceArgs(DenoiseArgs):
    """Same arguments as ``denoise``: a time range (null = the whole clip) and a strength."""


def _end(r: TimeRange) -> str:
    return "the end" if r.end is None else f"{r.end:g}s"


@contextmanager
def _timeline_errors(tool: str) -> Iterator[None]:
    """Turn what a timeline raises on reading or writing into one clear ``ToolError``.

    Anything else (a ``TypeError``, say) is a bug and propagates as it is.
    """
    try:
        yield
    except OSError as exc:  # a project's timeline.jsonl is missing or unwritable
        raise ToolError(f"{tool}: can't read or write the timeline: {exc}") from None
    except (ContractError, ValueError) as exc:
        # Either the edit breaks a contract rule or the stored log is unreadable (bad UTF-8,
        # bad header); the message says which, so don't blame the edit.
        raise ToolError(f"{tool}: couldn't apply the edit to the timeline: {exc}") from None


def _earlier_cuts(tool: str, ctx: ToolContext) -> list[TimeRange]:
    """The cuts already on the timeline, in source time. Without a timeline to read there are
    none, so a tool with no log checks only the ranges it was given."""
    if ctx.log is None:
        return []
    with _timeline_errors(tool):
        return list(ctx.log.state().cuts)


def _write(tool: str, ops: Sequence[Op], ctx: ToolContext) -> EditResult:
    """Append one request's ops as one unit: all of them land, or none do."""
    if ctx.log is None:
        raise ToolError(f"{tool}: needs a timeline to write to")
    if ctx.duration is not None:
        for op in ops:
            r = getattr(op, "time_range", None)
            if r is None:
                continue
            # Every edit, whatever wrote its range (the planner's "after 2:00", the LLM, a
            # hand edit), must fit in the video; else "blur faces after 2:00" masks nothing,
            # silently. Checked before writing, so a batch with one bad range writes nothing.
            try:
                check_range(r, ctx.duration)
            except TimeRangeError as exc:
                raise TimeRangeError(f"{tool}: {exc}") from None
    with _timeline_errors(tool):
        ctx.log.append_many(ops)
    return EditResult(op_ids=[op.op_id for op in ops])


TRACKED_PAD_S = 0.5
"""With ``while_tracked``, the least time before a track's first keyframe and after its last
one that the mask stays: at least the renderer's own hold (``render.geometry.HOLD_SECONDS``),
so the mask never stops while the renderer still holds the target's box. A shorter pad left a
gap of up to a quarter second at each end, and at every handover between two fragments of one
person. Two fragments up to twice this apart are covered without a gap. Not imported from the
renderer, which would load av and numpy into the planner; a test keeps the two in step."""

TRACKED_GRID_S = 0.25
"""``while_tracked`` ranges are rounded outward to this, so targets that come and go together
share one op instead of each writing its own. Rounding only ever adds time: past the hold the
renderer keeps the held box (marked lost), which errs on the masked side."""


ON_SCREEN_LABELS: frozenset[str] = frozenset(
    {
        "person",
        "bicycle",
        "car",
        "motorcycle",
        "airplane",
        "bus",
        "train",
        "truck",
        "boat",
        "traffic light",
        "fire hydrant",
        "stop sign",
        "parking meter",
        "bench",
        "bird",
        "cat",
        "dog",
        "horse",
        "sheep",
        "cow",
        "elephant",
        "bear",
        "zebra",
        "giraffe",
        "backpack",
        "umbrella",
        "handbag",
        "tie",
        "suitcase",
        "frisbee",
        "skis",
        "snowboard",
        "sports ball",
        "kite",
        "baseball bat",
        "baseball glove",
        "skateboard",
        "surfboard",
        "tennis racket",
        "bottle",
        "wine glass",
        "cup",
        "fork",
        "knife",
        "spoon",
        "bowl",
        "banana",
        "apple",
        "sandwich",
        "orange",
        "broccoli",
        "carrot",
        "hot dog",
        "pizza",
        "donut",
        "cake",
        "chair",
        "couch",
        "potted plant",
        "bed",
        "dining table",
        "toilet",
        "tv",
        "laptop",
        "mouse",
        "remote",
        "keyboard",
        "cell phone",
        "microwave",
        "oven",
        "toaster",
        "sink",
        "refrigerator",
        "book",
        "clock",
        "vase",
        "scissors",
        "teddy bear",
        "hair drier",
        "toothbrush",
        "face",
        "license_plate",
    }
)
"""What ``find_on_screen`` can look for: the 80 COCO classes the detectors name (torchvision,
ultralytics and RF-DETR use these strings), plus ``face`` (YuNet, EgoBlur) and
``license_plate`` (EgoBlur). Static, so the toolbox needn't load a detector to know them."""

ONSCREEN_GAP_S = 1.0
"""A gap this short between two sightings of a label, in one track or across tracks, joins
them into one stretch on screen: the detector missed a few frames, not the object. A longer
gap splits a track. shortcut: not measured, tune with real detector output."""

ONSCREEN_PAD_S = 0.25
"""Seconds added on each side of a stretch on screen, so a cut doesn't clip the object at its
edge. shortcut: not measured, like SPEECH_PAD."""

ONSCREEN_MIN_S = 0.5
"""A stretch on screen shorter than this, before padding, is detector flicker and is dropped.
shortcut: not measured."""


def _tracked_ranges(
    args: AddMaskArgs, targets: Sequence[str], ctx: ToolContext
) -> dict[tuple[float, float], list[str]]:
    """Each target's own time on screen, cut to the requested range: ``{(start, end): ids}``."""
    by_id = _known(ctx)
    if ctx.tracks is None and any(t not in by_id for t in targets):
        raise ToolError(
            "add_mask: no analysis for this video, so I can't tell when a target is seen"
        )
    low = args.time_range.start if args.time_range is not None else 0.0
    high = args.time_range.end if args.time_range is not None else None
    if ctx.duration is not None:
        high = ctx.duration if high is None else min(high, ctx.duration)
    ranges: dict[tuple[float, float], list[str]] = {}
    for track_id in targets:
        track = by_id.get(track_id)
        if track is None:
            raise ToolError(f"add_mask: no track {track_id!r} in this video's analysis")
        first, last = track.keyframes[0].t, track.keyframes[-1].t
        start = max(low, math.floor((first - TRACKED_PAD_S) / TRACKED_GRID_S) * TRACKED_GRID_S)
        end = math.ceil((last + TRACKED_PAD_S) / TRACKED_GRID_S) * TRACKED_GRID_S
        if high is not None:
            end = min(end, high)
        if end > start:  # else: not on screen in the requested range
            ranges.setdefault((start, end), []).append(track_id)
    if not ranges:
        raise ToolError("add_mask: none of the targets is on screen in that time range")
    return ranges


def _known(ctx: ToolContext) -> dict[str, Track]:
    """Every track the tools can look up: the analysis and hand-drawn ones, and what the user
    pointed at (F-66), which may be a box followed on a video that was never analysed."""
    return {t.track_id: t for t in (*(ctx.tracks or ()), *(ctx.selection or ()))}


def add_mask(args: AddMaskArgs, ctx: ToolContext) -> EditResult:
    targets = list(dict.fromkeys(args.targets))  # drop repeats, keep order
    if args.time_range is not None and ctx.duration is not None:
        # The requested range first: "blur people after 2:00" on a 1-minute clip must say the
        # time is past the end, not that nobody is on screen there.
        try:
            check_range(args.time_range, ctx.duration)
        except TimeRangeError as exc:
            raise TimeRangeError(f"add_mask: {exc}") from None
    # A hand-drawn track (source "user") is masked over the whole range even when asked to
    # follow it: where the follower lost it, the last box is held and the review queue lists
    # that stretch, so a weak follower never quietly unmasks it (privacy fails closed).
    drawn = {t.track_id for t in _known(ctx).values() if t.source == "user"}
    followed = [t for t in targets if t not in drawn]
    if not args.while_tracked or not followed:
        ranges: dict[tuple[float, float] | None, list[str]] = {None: targets}
    else:
        ranges = dict(sorted(_tracked_ranges(args, followed, ctx).items()))
        if held := [t for t in targets if t in drawn]:
            ranges = {None: held, **ranges}
    ops = [
        AddMask(
            request_id=ctx.request_id,
            source=ctx.source,
            targets=ids,
            effect=args.effect,
            time_range=args.time_range if span is None else TimeRange(start=span[0], end=span[1]),
        )
        for span, ids in ranges.items()
    ]
    return _write("add_mask", ops, ctx)


def confirm_mask(args: ConfirmMaskArgs, ctx: ToolContext) -> EditResult:
    """Mark masked stretches as checked by a person (F-41), for hand edits from the review queue.

    Refuses a target with no mask over any part of the range, so a confirmation never covers a
    track that isn't hidden there. Overlap, not containment: a review item may start a little
    before its mask span when it comes from frame times.
    """
    if ctx.log is None:
        raise ToolError("confirm_mask: needs a timeline to write to")
    with _timeline_errors("confirm_mask"):
        masks = ctx.log.state().masks
    r = args.time_range
    targets = list(dict.fromkeys(args.targets))  # drop repeats, keep order
    for target in targets:
        if not any(_overlaps(m, r) for m in masks.get(target, [])):
            raise ToolError(f"confirm_mask: {target!r} isn't masked from {_range(r)}")
    op = ConfirmMask(request_id=ctx.request_id, source=ctx.source, targets=targets, time_range=r)
    return _write("confirm_mask", [op], ctx)


def remove_mask(args: RemoveMaskArgs, ctx: ToolContext) -> EditResult:
    """Unmask targets a person picked (F-42), for hand edits: clicking a box in the player.

    Refuses a target that isn't masked anywhere in the range, so a stale click (the mask was
    already undone) says so instead of writing an op that changes nothing. Undo brings it back.
    """
    if ctx.log is None:
        raise ToolError("remove_mask: needs a timeline to write to")
    with _timeline_errors("remove_mask"):
        masks = ctx.log.state().masks
    r = args.time_range
    targets = list(dict.fromkeys(args.targets))  # drop repeats, keep order
    for target in targets:
        if not any(_overlaps(m, r) for m in masks.get(target, [])):
            where = "anywhere" if r is None else f"from {_range(r)}"
            raise ToolError(f"remove_mask: {target!r} isn't masked {where}")
    op = RemoveMask(request_id=ctx.request_id, source=ctx.source, targets=targets, time_range=r)
    return _write("remove_mask", [op], ctx)


def set_mask_effect(args: SetMaskEffectArgs, ctx: ToolContext) -> EditResult:
    """Change the effect of masks a person picked (F-42), for hand edits: Blur / Pixelate /
    Black box on a mask selected in the player. Writes ``set_effect``, which never masks
    anything new.

    Each mask keeps its own padding, so switching the effect never shrinks a mask (privacy fails
    closed), and its strength while the type stays the same. Refuses a target that isn't masked
    anywhere in the range, and an edit where every mask already has this effect, so a stale click
    says so instead of writing an op that changes nothing. Undo brings the old effect back.
    """
    if ctx.log is None:
        raise ToolError("set_mask_effect: needs a timeline to write to")
    with _timeline_errors("set_mask_effect"):
        masks = ctx.log.state().masks
    r = args.time_range
    targets = list(dict.fromkeys(args.targets))  # drop repeats, keep order
    ops: list[Op] = []
    for target in targets:
        spans = [m for m in masks.get(target, []) if _overlaps(m, r)]
        if not spans:
            where = "anywhere" if r is None else f"from {_range(r)}"
            raise ToolError(f"set_mask_effect: {target!r} isn't masked {where}")
        for span in spans:
            if span.effect.type == args.effect.type and (
                args.effect.strength is None or span.effect.strength == args.effect.strength
            ):
                continue
            same_type = span.effect.type == args.effect.type
            effect = Effect(
                type=args.effect.type,
                padding=max(span.effect.padding, args.effect.padding),
                strength=args.effect.strength
                if args.effect.strength is not None
                else (span.effect.strength if same_type else None),
            )
            ops.append(
                SetEffect(
                    request_id=ctx.request_id,
                    source=ctx.source,
                    targets=[target],
                    effect=effect,
                    time_range=_span_within(span, r),
                )
            )
    if not ops:
        raise ToolError(f"set_mask_effect: already {args.effect.type}; nothing to change")
    return _write("set_mask_effect", ops, ctx)


def _span_within(span: Span, r: TimeRange | None) -> TimeRange:
    """The part of ``span`` inside ``r`` (all of it if ``r`` is null). They must overlap."""
    start = span.start if r is None else max(span.start, r.start)
    ends = [e for e in (span.end, None if r is None else r.end) if e is not None]
    return TimeRange(start=start, end=min(ends) if ends else None)


def correct_track(args: CorrectTrackArgs, ctx: ToolContext) -> EditResult:
    """Move every mask of a track onto its corrected copy (F-42: a person dragged a box to the
    right place), in one request: an ``add_mask`` on the copy for each stretch the track is
    masked, with that stretch's effect, then a ``remove_mask`` on the track.

    Geometry isn't in the op log, so the caller saves the corrected box as a new hand-drawn
    track first and this edit swaps which track the masks follow. Undo swaps them back. The copy
    is masked exactly where the track was, so a correction never unmasks a moment (privacy fails
    closed). Refuses a track that isn't masked anywhere, and a copy the tools don't know or that
    wasn't drawn by hand, since a mask on a track with no boxes would hide nothing.
    """
    tool = "correct_track"
    if ctx.log is None:
        raise ToolError(f"{tool}: needs a timeline to write to")
    if args.corrected == args.track_id:
        raise ToolError(f"{tool}: the corrected copy must be a new track, not {args.track_id!r}")
    copy = _known(ctx).get(args.corrected)
    if copy is None:
        raise ToolError(f"{tool}: {args.corrected!r} isn't a known track")
    if copy.source != "user":
        raise ToolError(f"{tool}: {args.corrected!r} wasn't drawn by hand")
    with _timeline_errors(tool):
        spans = ctx.log.state().masks.get(args.track_id, [])
    if not spans:
        raise ToolError(f"{tool}: {args.track_id!r} isn't masked anywhere")
    ops: list[Op] = [
        AddMask(
            request_id=ctx.request_id,
            source=ctx.source,
            targets=[args.corrected],
            effect=span.effect,
            time_range=TimeRange(start=span.start, end=span.end),
        )
        for span in spans
    ]
    ops.append(RemoveMask(request_id=ctx.request_id, source=ctx.source, targets=[args.track_id]))
    return _write(tool, ops, ctx)


FRAME_S = 1 / 60
"""The shortest frame a video here is expected to have (60 fps). A cut shorter than this
removes no frame, so it's refused rather than previewed as "Cut 0:00–0:00"."""
SHORTEST_CUTTABLE_VIDEO_S = 0.06
"""A video shorter than this is one frame, or two at most (a photo's one-frame video is 0.033 s;
two frames at 30 fps are 0.067 s), so there's nothing to cut from it."""


def _check_cut_length(
    tool: str, ranges: Sequence[TimeRange], duration: float | None, *, every: bool = False
) -> None:
    """Refuse cutting a video too short to cut, or a range shorter than one frame.

    The length is what the range covers of the video: an end past the video (or an open end)
    counts only up to the end. Without a duration only closed ranges can be checked. A range
    starting at or past the end is left to the other checks, as before. With ``every`` (several
    ranges found by a query, e.g. the silences beside an earlier cut), only refused when every
    range is that short: one tiny piece among real ones mustn't fail the whole request."""
    if duration is not None and duration < SHORTEST_CUTTABLE_VIDEO_S:
        raise ToolError(
            f"{tool}: this video is only {duration:.3g}s long (a single frame, like a photo), "
            "so there's nothing to cut"
        )
    short = []
    for r in ranges:
        end = r.end if duration is None else min(duration, math.inf if r.end is None else r.end)
        if duration is not None and r.start >= duration:
            continue
        if end is not None and end - r.start < FRAME_S:
            short.append(r)
    if short and (not every or len(short) == len(ranges)):
        raise ToolError(
            f"{tool}: {_range(short[0])} is shorter than one frame, so it would cut nothing"
        )


def cut_range(args: CutRangeArgs, ctx: ToolContext) -> EditResult:
    r = args.time_range
    if ctx.duration is not None and r.start <= 0 and (r.end is None or r.end >= ctx.duration):
        # Never silently cut everything ("cut before 2:00" on a 1-minute clip): ask instead.
        raise ToolError(f"cut_range: {r.start:g}s to {_end(r)} would cut the whole video")
    _check_cut_length("cut_range", [r], ctx.duration)
    earlier = _earlier_cuts("cut_range", ctx)
    if earlier and _covers_whole_video([*earlier, r], ctx.duration):
        raise ToolError(
            f"cut_range: {r.start:g}s to {_end(r)}, together with the cuts already made, "
            "this would cut the whole video"
        )
    op = Cut(request_id=ctx.request_id, source=ctx.source, time_range=args.time_range)
    return _write("cut_range", [op], ctx)


def cut_ranges(args: CutRangesArgs, ctx: ToolContext) -> EditResult:
    """Cut several ranges as one request: one ``Cut`` op per range, written together, so undo
    takes them all back. Each range is checked as ``cut_range`` checks its one, and together
    they, with the cuts already made, can't remove the whole video.
    """
    if _covers_whole_video(args.time_ranges, ctx.duration):
        raise ToolError("cut_ranges: together these ranges would cut the whole video")
    _check_cut_length("cut_ranges", args.time_ranges, ctx.duration, every=True)
    earlier = _earlier_cuts("cut_ranges", ctx)
    if earlier and _covers_whole_video([*earlier, *args.time_ranges], ctx.duration):
        raise ToolError(
            "cut_ranges: together with the cuts already made, this would cut the whole video"
        )
    ops = [
        Cut(request_id=ctx.request_id, source=ctx.source, time_range=r) for r in args.time_ranges
    ]
    return _write("cut_ranges", ops, ctx)


def _covers_whole_video(ranges: Sequence[TimeRange], duration: float | None) -> bool:
    """Whether ``ranges`` together run from 0 to the end of the video (or to an open end)."""
    pieces = sorted((r.start, math.inf if r.end is None else r.end) for r in ranges)
    if not pieces or pieces[0][0] > 0:
        return False
    reach = pieces[0][1]
    for start, end in pieces[1:]:
        if start > reach:
            break  # a gap: the cuts from 0 stop here
        reach = max(reach, end)
    if reach == math.inf:
        return True
    return duration is not None and reach >= duration


END_TOLERANCE_S = 0.1
"""How far past the video's end a keep's end may be and still mean "to the end": about one
frame at 10 fps or more. A 59.97 s clip shows as 1:00, so "keep 0:50 to 1:00" means the tail.
Only an end past the video counts: an end before it is always kept exactly, however close, so
no real tail is dropped. Further past the end is refused, not clamped."""


def keep_range(args: KeepRangeArgs, ctx: ToolContext) -> EditResult:
    """Cut everything before and after ``time_range``: ``[0, start)`` then ``[end, end of video)``.

    Needs the video's duration. Refuses a range past the end (beyond ``END_TOLERANCE_S``) rather
    than clamping like ``cut_range``, so it never keeps or cuts more than the user said. Refuses
    a keep that earlier cuts would leave empty. Both cuts are written as one unit.
    """
    if ctx.log is None:
        raise ToolError("keep_range: needs a timeline to write to")
    start, end = _keep_bounds(args.time_range, ctx.duration)
    with _timeline_errors("keep_range"):
        earlier_cuts = ctx.log.state().cuts
    if _uncut_seconds(start, end, earlier_cuts) <= 0:
        raise ToolError(
            f"keep_range: {start:g}s to {end:g}s is already cut, so keeping it would leave "
            "nothing; times are in the original video"
        )
    ranges = []
    if start > 0:
        ranges.append(TimeRange(start=0, end=start))
    if end < ctx.duration:  # type: ignore[operator]  # checked by _keep_bounds
        ranges.append(TimeRange(start=end))
    # The video only: a sub-frame remainder ("keep 0:00 to 59.99" of 60 s) is cut as before.
    _check_cut_length("keep_range", [], ctx.duration)
    ops = [Cut(request_id=ctx.request_id, source=ctx.source, time_range=t) for t in ranges]
    return _write("keep_range", ops, ctx)


def _keep_bounds(r: TimeRange, d: float | None) -> tuple[float, float]:
    """The range to keep, checked against the video duration, with the end filled in."""
    if d is None:
        raise ToolError("keep_range: needs the video duration")
    if not math.isfinite(d) or d <= 0:
        raise ToolError(f"keep_range: the video duration must be finite and positive, not {d}")
    if not math.isfinite(r.start) or (r.end is not None and not math.isfinite(r.end)):
        raise ToolError(f"keep_range: times must be finite numbers, not {r.start} to {_end(r)}")
    if not r.start < d:
        raise ToolError(f"keep_range: the range starts at or after the end of the video ({d:g}s)")
    if r.end is not None and r.end > d + END_TOLERANCE_S:
        raise ToolError(
            f"keep_range: the range ends past the end of the video ({d:g}s); to keep everything "
            f"after {r.start:g}s, say 'keep from {r.start:g}s to the end'"
        )
    end = d if r.end is None or r.end >= d else r.end
    if r.start <= 0 and end >= d:
        raise ToolError("keep_range: that keeps the whole video, so there is nothing to cut")
    return r.start, end


def _uncut_seconds(start: float, end: float, cuts: Sequence[TimeRange]) -> float:
    """How much of ``[start, end)`` the (merged, non-overlapping) ``cuts`` leave."""
    left = end - start
    for c in cuts:
        c_end = end if c.end is None else c.end
        left -= max(0.0, min(end, c_end) - max(start, c.start))
    return left


def _check_speaker(tool: str, speaker: str, r: TimeRange | None, ctx: ToolContext) -> None:
    """Refuse a speaker mute the video's diarization (F-32) can't back: none yet, an id it
    doesn't have, or a range where that speaker never talks (it would mute nothing and still
    report success)."""
    d = ctx.diarization
    if d is None:
        raise ToolError(
            f"{tool}: this video has no speaker turns yet (who spoke when), so one speaker "
            "can't be muted; mute a time range instead"
        )
    if speaker not in d.speakers:
        known = ", ".join(d.speakers) or "none"
        raise ToolError(f"{tool}: this video has no speaker {speaker!r} (speakers: {known})")
    if r is not None:
        stop = math.inf if r.end is None else r.end
        if not any(t.speaker == speaker and t.end > r.start and t.start < stop for t in d.turns):
            raise ToolError(f"{tool}: {speaker} doesn't speak from {_range(r)}")


def mute(args: MuteArgs, ctx: ToolContext) -> EditResult:
    if args.speaker is not None:
        _check_speaker("mute", args.speaker, args.time_range, ctx)
    op = Mute(
        request_id=ctx.request_id,
        source=ctx.source,
        time_range=args.time_range,
        speaker=args.speaker,
    )
    return _write("mute", [op], ctx)


def mute_ranges(args: MuteRangesArgs, ctx: ToolContext) -> EditResult:
    """Mute several ranges as one request: one ``Mute`` op per range, written together, so undo
    takes them all back (``cut_ranges``' twin)."""
    if args.speaker is not None:
        # Same checks as ``mute``: a speaker the diarization can't back is refused here, not
        # reported as done and refused later at export (#108 review).
        for r in args.time_ranges:
            _check_speaker("mute_ranges", args.speaker, r, ctx)
    ops = [
        Mute(request_id=ctx.request_id, source=ctx.source, time_range=r, speaker=args.speaker)
        for r in args.time_ranges
    ]
    return _write("mute_ranges", ops, ctx)


def unmute(args: UnmuteArgs, ctx: ToolContext) -> UnmuteResult:
    """Bring the sound back over a range, for the same ``speaker`` a mute was for. Unlike undo,
    it can lift part of a mute ("unmute 0:12 to 0:15") or one made by an earlier request.

    Refuses when no mute for ``speaker`` overlaps the range, so "unmute" never reports success
    for an edit that changes nothing.
    """
    if ctx.log is None:
        raise ToolError("unmute: needs a timeline to write to")
    try:
        mutes = [m for m in ctx.log.state().mutes if _overlaps(m, args.time_range)]
    except OSError as exc:
        raise ToolError(f"unmute: can't read the timeline: {exc}") from None
    except (ContractError, ValueError) as exc:
        raise ToolError(f"unmute: the stored timeline is unreadable: {exc}") from None
    others = sorted(
        {m.speaker for m in mutes if m.speaker is not None and m.speaker != args.speaker}
    )
    if not any(m.speaker == args.speaker for m in mutes):
        d = ctx.diarization
        if args.speaker is not None and d is not None and args.speaker not in d.speakers:
            known = ", ".join(d.speakers) or "none"
            raise ToolError(
                f"unmute: this video has no speaker {args.speaker!r} (speakers: {known})"
            )
        where = "anywhere" if args.time_range is None else f"from {_range(args.time_range)}"
        who = "all audio" if args.speaker is None else f"speaker {args.speaker!r}"
        hint = f"; only {', '.join(others)} muted there, say which to unmute" if others else ""
        raise ToolError(f"unmute: {who} isn't muted {where}{hint}")
    op = Unmute(
        request_id=ctx.request_id,
        source=ctx.source,
        time_range=args.time_range,
        speaker=args.speaker,
    )
    result = _write("unmute", [op], ctx)
    return UnmuteResult(op_ids=result.op_ids, still_muted=others)


def _overlaps(span: Span, r: TimeRange | None) -> bool:
    if r is None:
        return True
    return (r.end is None or span.start < r.end) and (span.end is None or span.end > r.start)


def _range(r: TimeRange) -> str:
    return f"{r.start:g}s to {_end(r)}"


def denoise(args: DenoiseArgs, ctx: ToolContext) -> EditResult:
    op = AddAudioFilter(
        request_id=ctx.request_id,
        source=ctx.source,
        filter="denoise",
        strength=args.strength,
        time_range=args.time_range,
    )
    return _write("denoise", [op], ctx)


def isolate_voice(args: IsolateVoiceArgs, ctx: ToolContext) -> EditResult:
    op = AddAudioFilter(
        request_id=ctx.request_id,
        source=ctx.source,
        filter="isolate_voice",
        strength=args.strength,
        time_range=args.time_range,
    )
    return _write("isolate_voice", [op], ctx)


# --- undo / redo --------------------------------------------------------------------------


# --- Standing rules (F-51) -----------------------------------------------------------------


class AddRuleArgs(Model):
    category: str = Field(
        description='Detector label to mask on every frame: "face", "person", "license_plate".'
    )
    effect: Effect
    time_range: TimeRange | None = Field(default=None, description="Null = the whole clip.")
    except_identities: list[Annotated[str, Field(min_length=1)]] = Field(
        default_factory=list,
        description=(
            'Enrolled identity ids kept visible, e.g. ["id_me"] (F-52). Only a live run with '
            "that identity checks them; anywhere else they're masked like everyone. Usually empty."
        ),
    )


class RemoveRuleArgs(Model):
    category: str = Field(description="Remove every standing rule for this label.")


class RemoveRuleResult(EditResult):
    removed: list[TimeRange] = Field(description="The ranges of the rules removed.")


def add_rule(args: AddRuleArgs, ctx: ToolContext) -> EditResult:
    """A standing rule: mask every track with this label on every frame, from now on.

    ``except_identities`` keeps enrolled people visible where a live run checks identity (F-52,
    F-55); a track whose identity is unknown or unsure is still masked. A rule masks
    whatever the detectors found, so it's refused where they can't have looked: on a video that
    wasn't analysed, and for a label no detector found (hand-drawn boxes don't count). The
    renderer refuses the same (``render.frame.check_rule_coverage``), so nothing is written that
    couldn't be exported.
    """
    if args.effect.type in REMOVE_EFFECTS:
        # F-16: the background a removed target's place is filled from is worked out ahead for
        # the tracks a timeline names; a rule matches whatever the detectors find, frame by frame.
        raise ToolError(
            "add_rule: a standing rule can't remove what it finds, only blur, pixelate or box it; "
            "to remove people, name them ('remove the person in red') or point at them"
        )
    if ctx.tracks is None:
        raise ToolError(
            "add_rule: this video hasn't been analysed, so nobody can be found to mask; "
            "analyse it first"
        )
    if not any(t.label == args.category and t.source == "detector" for t in ctx.tracks):
        raise ToolError(
            f"add_rule: no {args.category.replace('_', ' ')} was detected in this video, so a "
            "detector for it may not have run and the rule can't be checked"
        )
    if args.time_range is not None and ctx.duration is not None:
        # _write checks op.time_range; a rule keeps its range inside the rule.
        try:
            check_range(args.time_range, ctx.duration)
        except TimeRangeError as exc:
            raise TimeRangeError(f"add_rule: {exc}") from None
    rule = Rule(
        category=args.category,
        effect=args.effect,
        time_range=args.time_range,
        except_identities=list(args.except_identities),
    )
    op = AddRule(request_id=ctx.request_id, source=ctx.source, rule=rule)
    return _write("add_rule", [op], ctx)


def remove_rule(args: RemoveRuleArgs, ctx: ToolContext) -> RemoveRuleResult:
    """Remove every standing rule for a label, as one request (undo brings them all back)."""
    if ctx.log is None:
        raise ToolError("remove_rule: needs a timeline to write to")
    with _timeline_errors("remove_rule"):
        rules = [r for r in ctx.log.state().rules if r.category == args.category]
    if not rules:
        what = args.category.replace("_", " ")
        raise ToolError(f"remove_rule: there's no standing rule for {what}")
    ops = [
        RemoveRule(request_id=ctx.request_id, source=ctx.source, rule_id=r.rule_id) for r in rules
    ]
    removed = [r.time_range or TimeRange(start=0, end=None) for r in rules]
    return RemoveRuleResult(op_ids=_write("remove_rule", ops, ctx).op_ids, removed=removed)


# --- Background (F-63) ----------------------------------------------------------------------

BACKGROUND_COLORS: dict[str, str] = {
    "black": "#000000",
    "white": "#ffffff",
    "gray": "#808080",
    "grey": "#808080",
    "green": "#00b140",
    "blue": "#0047bb",
    "red": "#ff0000",
    "yellow": "#ffff00",
    "orange": "#ff8000",
    "purple": "#800080",
    "pink": "#ff69b4",
}
"""Colour names the planner turns into ``#rrggbb`` for ``change_background``, and the reply turns
back. Green and blue are the usual chroma-key colours, so "a green screen" keys in an editor."""

KEEP_LABEL = "person"
"""Who a background edit keeps as they are: the people the analysis found."""


class ChangeBackgroundArgs(Model):
    effect: Literal["blur", "color"] = Field(
        description='"blur" softens the background; "color" replaces it with one colour.'
    )
    color: str | None = Field(
        default=None,
        pattern=HEX_COLOR,
        description='For "color": "#rrggbb", e.g. "#000000" to black it out, "#00b140" for a '
        "green screen. Null for blur.",
    )
    strength: float | None = Field(
        default=None,
        ge=0,
        le=1,
        description="For blur: 0 = lightest, 1 = strongest; null = default.",
    )
    time_range: TimeRange | None = Field(default=None, description="Null = the whole clip.")


class RestoreBackgroundArgs(Model):
    time_range: TimeRange | None = Field(
        default=None, description="Where to bring the original background back; null = everywhere."
    )


def _people_found(tool: str, ctx: ToolContext) -> None:
    """Refuse a background edit where the people can't be told apart from the background: no
    analysis, or no person a detector found (hand-drawn boxes don't count). The renderer refuses
    the same, so nothing is written that couldn't be exported."""
    if ctx.tracks is None:
        raise ToolError(
            f"{tool}: this video hasn't been analysed, so I can't tell the people from the "
            "background; analyse it first"
        )
    if not any(t.label == KEEP_LABEL and t.source == "detector" for t in ctx.tracks):
        raise ToolError(
            f"{tool}: no person was detected in this video, so I can't tell the people from the "
            "background; if it was analysed for faces only, re-analyse it with a person detector"
        )


def change_background(args: ChangeBackgroundArgs, ctx: ToolContext) -> EditResult:
    """Change everything except the people over a range (F-63): blur it, or replace it with a
    colour. The people (every person track from the analysis) stay as they are. One op, so undo
    takes it back; a later change paints over an earlier one where they overlap."""
    _people_found("change_background", ctx)
    effect = BackgroundEffect(type=args.effect, color=args.color, strength=args.strength)
    op = SetBackground(
        request_id=ctx.request_id,
        source=ctx.source,
        keep=KEEP_LABEL,
        effect=effect,
        time_range=args.time_range,
    )
    return _write("change_background", [op], ctx)


def restore_background(args: RestoreBackgroundArgs, ctx: ToolContext) -> EditResult:
    """Bring the original background back over a range. Unlike undo, it can take back part of a
    change, or one an earlier request made. Refused where the background isn't changed, so it
    never reports success for an edit that changes nothing."""
    if ctx.log is None:
        raise ToolError("restore_background: needs a timeline to write to")
    with _timeline_errors("restore_background"):
        changed = [s for s in ctx.log.state().background if _overlaps(s, args.time_range)]
    if not changed:
        where = "anywhere" if args.time_range is None else f"from {_range(args.time_range)}"
        raise ToolError(f"restore_background: the background isn't changed {where}")
    op = SetBackground(
        request_id=ctx.request_id,
        source=ctx.source,
        keep=KEEP_LABEL,
        effect=None,
        time_range=args.time_range,
    )
    return _write("restore_background", [op], ctx)


HistoryCount = Annotated[int, Field(ge=1)] | Literal["all"]
"""How many requests undo or redo acts on: a number, or ``"all"`` of them."""


class UndoArgs(Model):
    """Undo is linear: it takes back the latest requests still in effect, newest first."""

    count: HistoryCount = Field(
        default=1,
        description="How many requests to undo, the latest first, or 'all' of them.",
    )


class RedoArgs(Model):
    """Redo is linear: it brings back the most recently undone requests, in that order."""

    count: HistoryCount = Field(
        default=1,
        description="How many undone requests to bring back, the most recent first, or 'all'.",
    )


class UndoResult(EditResult):
    undone_request_id: str = Field(description="The latest request undone (the first one).")
    undone_request_ids: list[str] = Field(
        description="Every request undone, in the order undone: the latest first."
    )


class RedoResult(EditResult):
    redone_request_id: str = Field(description="The first request brought back.")
    redone_request_ids: list[str] = Field(
        description="Every request brought back, in the order brought back."
    )


def _next_in_history(
    tool: Literal["undo", "redo"], count: int | str, ctx: ToolContext
) -> list[str]:
    """The requests ``tool`` would act on, in order. Refuses when there are none, or fewer than
    ``count``: undoing fewer than asked without saying so would leave edits the user meant gone."""
    if ctx.log is None:
        raise ToolError(f"{tool}: needs a timeline to write to")
    with _timeline_errors(tool):
        history = ctx.log.history()
    stack = history.active if tool == "undo" else history.redoable  # the next one is last
    if not stack:
        raise ToolError(f"{tool}: nothing to {tool}")
    wanted = len(stack) if count == "all" else int(count)
    if wanted > len(stack):
        noun = "edit" if tool == "undo" else "undone edit"
        plural = "" if len(stack) == 1 else "s"
        raise ToolError(f"{tool}: only {len(stack)} {noun}{plural} to {tool}, not {wanted}")
    return list(reversed(stack))[:wanted]


def undo(args: UndoArgs, ctx: ToolContext) -> UndoResult:
    """Write the contract's ``undo`` op for each of the latest requests still in effect, newest
    first, in one request. Nothing is deleted: the requests' ops stay in the log, so ``redo``
    can bring them back."""
    targets = _next_in_history("undo", args.count, ctx)
    ops = [Undo(request_id=ctx.request_id, source=ctx.source, undo_request_id=t) for t in targets]
    return UndoResult(
        op_ids=_write("undo", ops, ctx).op_ids,
        undone_request_id=targets[0],
        undone_request_ids=targets,
    )


def redo(args: RedoArgs, ctx: ToolContext) -> RedoResult:
    """Write the contract's ``redo`` op for each of the most recently undone requests."""
    targets = _next_in_history("redo", args.count, ctx)
    ops = [Redo(request_id=ctx.request_id, source=ctx.source, redo_request_id=t) for t in targets]
    return RedoResult(
        op_ids=_write("redo", ops, ctx).op_ids,
        redone_request_id=targets[0],
        redone_request_ids=targets,
    )


# --- move_clip / remove_clip (F-62) ----------------------------------------------------------

ClipNumber = Annotated[
    int,
    Field(
        description="Which clip, counted from 1 as the user counts them when they ask: 1 is the "
        "first, -1 the last, -2 the one before it. Every call of a plan counts the clips as they "
        "were before the plan."
    ),
]

DRAWN_BOXES_BLOCK_CLIPS = (
    "this project has boxes drawn by hand, which don't move with clips yet, so a mask on one "
    "would land on the wrong footage. Remove the drawn boxes first, then change the clips"
)
"""Why clips can't move or go while the project has hand-drawn boxes (D-032): those are in
project time. The API and the CLI check it, since the toolbox doesn't see the drawn boxes."""


class MoveClipArgs(Model):
    clip: ClipNumber
    index: int = Field(
        description="Where it goes in the new order, counted the same way: 1 = the start, "
        "-1 = the end, 2 = second."
    )


class RemoveClipArgs(Model):
    clip: ClipNumber


class ClipResult(EditResult):
    clip: int = Field(description="The clip's number when the request was made, from 1.")
    clips: int = Field(description="How many clips were in play when this call ran.")


class MoveClipResult(ClipResult):
    position: int = Field(
        description="Where it plays now, from 1. Its old place if it was there already, and "
        "then nothing is written (op_ids is empty)."
    )


def _clips_asked(tool: str, ctx: ToolContext) -> tuple[list[str], list[str]]:
    """The clip ids as the user numbered them (when the request was made), and as they are now
    in ``ctx.log`` (an earlier call of the request may have moved or removed some)."""
    if ctx.log is None:
        raise ToolError(f"{tool}: needs a timeline to write to")
    with _timeline_errors(tool):
        now = [c.clip_id for c in ctx.log.state().clips]
    asked = list(ctx.clip_ids) if ctx.clip_ids is not None else now
    if not asked:
        raise ToolError(
            f"{tool}: this project is one video, not several clips, so there are no clips to "
            "move or remove. Clips come from uploading several files together"
        )
    return asked, now


def _place(number: int, count: int, what: str) -> int:
    """``number`` (from 1, or from -1 at the end) as a 0-based place among ``count``."""
    at = number - 1 if number > 0 else count + number
    if number == 0 or not 0 <= at < count:
        clips = "1 clip" if count == 1 else f"{count} clips"
        raise ToolError(f"there's no {what} {number}: this project has {clips}")
    return at


def _clip_asked(tool: str, number: int, asked: list[str], now: list[str]) -> str:
    try:
        clip_id = asked[_place(number, len(asked), "clip")]
    except ToolError as exc:
        raise ToolError(f"{tool}: {exc}") from None
    if clip_id not in now:
        raise ToolError(f"{tool}: clip {number} was already removed by this request")
    return clip_id


def move_clip(args: MoveClipArgs, ctx: ToolContext) -> MoveClipResult:
    """Move a clip of a multi-clip project to another place: a ``move_clip`` op. Every edit on
    it moves with it (fold, D-032), and undo puts the old order back.

    The clip is numbered as when the request was made (``ToolContext.clip_ids``), the place in
    the order as it is now. A clip already there writes nothing: the second move of a swap of
    two neighbours is already done by the first."""
    asked, now = _clips_asked("move_clip", ctx)
    clip_id = _clip_asked("move_clip", args.clip, asked, now)
    try:
        index = _place(args.index, len(now), "place")
    except ToolError as exc:
        raise ToolError(f"move_clip: {exc}") from None
    number = asked.index(clip_id) + 1
    if now.index(clip_id) == index:
        return MoveClipResult(op_ids=[], clip=number, clips=len(now), position=index + 1)
    op = MoveClip(request_id=ctx.request_id, source=ctx.source, clip_id=clip_id, index=index)
    return MoveClipResult(
        op_ids=_write("move_clip", [op], ctx).op_ids,
        clip=number,
        clips=len(now),
        position=index + 1,
    )


def remove_clip(args: RemoveClipArgs, ctx: ToolContext) -> ClipResult:
    """Take a clip out of a multi-clip project, with every edit on it: a ``remove_clip`` op.
    Undo brings the clip and its edits back. A project keeps one clip at least."""
    asked, now = _clips_asked("remove_clip", ctx)
    clip_id = _clip_asked("remove_clip", args.clip, asked, now)
    number = asked.index(clip_id) + 1
    if len(now) == 1:
        raise ToolError(
            f"remove_clip: clip {number} is the only one left, and a project keeps one clip "
            "at least"
        )
    op = RemoveClip(request_id=ctx.request_id, source=ctx.source, clip_id=clip_id)
    return ClipResult(op_ids=_write("remove_clip", [op], ctx).op_ids, clip=number, clips=len(now))
