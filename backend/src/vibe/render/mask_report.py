"""Whole-clip audit of the masks: what happens during each masked stretch, without any pixels.

A mask in effect always has a box (``render/geometry.py``), but the box isn't always on the
target. This works out how far to trust it, from the timeline state and the tracks alone, so it
can run before a render. It says where a target is hidden by a normal box, where the box is a
guess (``held``, ``gap``, ``uncertain``), and where the target may have left it (``lost``). F-41
can list the guesses for review.

``lost`` and ``no_track`` are the stretches the renderer reports in its issues, sampled there
frame by frame. A test keeps the two in step, because this repeats the renderer's rules.

Pure: no files, no video and no network. Times are source seconds, start included, end
excluded, like ``Span.contains``, except that a ``lost`` stretch starting where a hold ends leaves
out its start, as the renderer does (``Stretch.contains``). Cut ranges are left out, because
nobody sees them.
"""

import math
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import Any, Literal, get_args

from vibe.contract import Effect, Keyframe, MaskSpan, Rule, TimelineState, TimeRange, Track
from vibe.render.geometry import HOLD_SECONDS, MAX_GAP_SECONDS

StretchKind = Literal["covered", "held", "gap", "uncertain", "lost", "no_track"]
"""``covered``: a normal box between two keyframes. ``held``: past either end of a track, within
``HOLD_SECONDS``. ``gap``: between keyframes more than ``MAX_GAP_SECONDS`` apart, within
``HOLD_SECONDS`` of one, under a box covering both. ``uncertain``: next to an ``uncertain``
keyframe. ``lost``: further than ``HOLD_SECONDS`` from any detection, so a box stays masked but
the target may have left it. ``no_track``: no track has this id, so the whole frame is masked."""

_CAUTION: dict[StretchKind, int] = {"covered": 0, "held": 1, "gap": 2, "uncertain": 3}
"""Which kind to report when several apply, e.g. two tracks sharing an id. Higher wins."""

_Piece = tuple[float, float, StretchKind]


@dataclass(frozen=True)
class Stretch:
    kind: StretchKind
    start: float
    end: float
    start_included: bool = True
    """False for a ``lost`` stretch that starts where a hold ends: the renderer counts a box as
    lost only past ``HOLD_SECONDS``, so the moment exactly at the end of a hold isn't lost."""

    @property
    def seconds(self) -> float:
        return self.end - self.start

    def contains(self, t: float) -> bool:
        """Whether ``t`` is in this stretch, as the renderer would see a frame at ``t``."""
        after_start = self.start <= t if self.start_included else self.start < t
        return after_start and t < self.end


@dataclass(frozen=True)
class SpanAudit:
    """One mask span, with the part of it that's in the output split into stretches."""

    track_id: str
    op_id: str
    request_id: str
    effect: Effect
    stretches: tuple[Stretch, ...]
    rule_id: str | None = None
    """The standing rule that masks this track here, or None for an explicit mask."""


@dataclass(frozen=True)
class MaskAudit:
    spans: tuple[SpanAudit, ...]
    """Sorted by track id, then start."""
    rules_not_audited: tuple[str, ...]
    """Standing rules, by id, that couldn't be audited: the video wasn't analysed, or no detector
    found the rule's label. The renderer refuses those rules too."""

    @property
    def totals(self) -> dict[StretchKind, float]:
        """Seconds of each kind, added up over every span."""
        totals = dict.fromkeys(get_args(StretchKind), 0.0)
        for span in self.spans:
            for stretch in span.stretches:
                totals[stretch.kind] += stretch.seconds
        return totals

    @property
    def clean(self) -> bool:
        """No ``lost``/``no_track`` time, in continuous time, and no unchecked rules."""
        totals = self.totals
        return not (totals["lost"] or totals["no_track"] or self.rules_not_audited)

    def to_json(self) -> dict[str, Any]:
        """Plain data for ``json.dumps``, with ``totals`` and ``clean`` included."""
        return {
            "spans": [
                {
                    "track_id": span.track_id,
                    "op_id": span.op_id,
                    "request_id": span.request_id,
                    "effect": span.effect.model_dump(mode="json"),
                    "rule_id": span.rule_id,
                    "stretches": [
                        {
                            "kind": s.kind,
                            "start": s.start,
                            "end": s.end,
                            "start_included": s.start_included,
                        }
                        for s in span.stretches
                    ],
                }
                for span in self.spans
            ],
            "rules_not_audited": list(self.rules_not_audited),
            "totals": self.totals,
            "clean": self.clean,
        }


def audit_masks(
    state: TimelineState,
    tracks: Iterable[Track],
    *,
    duration: float,
    frame_times: Sequence[float] | None = None,
    analysed: bool | None = None,
) -> MaskAudit:
    """Audit every mask in ``state`` against ``tracks``, for a video ``duration`` seconds long.

    ``frame_times`` are the source times of the video's frames, in order. With them, a mask
    starting while a frame is on screen is audited from that frame, as ``FrameRenderer`` applies
    it there (``until``), with the box at that frame's time. Without them (say, a preview before
    any render), each mask is audited from where it starts.

    Standing rules are audited over each track they mask, as the renderer masks it, when
    ``analysed`` is True and a detector found the rule's label; otherwise they're listed in
    ``rules_not_audited``.
    """
    if not (math.isfinite(duration) and duration > 0):
        raise ValueError(f"duration must be finite and above 0, got {duration}")

    tracks = list(tracks)
    paths: dict[str, list[list[_Piece]]] = {}
    for track in tracks:
        paths.setdefault(track.track_id, []).append(_pieces(track))

    spans = []
    for track_id in sorted(state.masks):
        for span in state.masks[track_id]:
            start = span.start
            if frame_times is not None and span.start < duration:
                start = _first_frame_shown(span.start, frame_times, state)
            stretches = _audit_span(start, span, paths.get(track_id), state.cuts, duration)
            if stretches:
                spans.append(
                    SpanAudit(track_id, span.op_id, span.request_id, span.effect, stretches)
                )

    rule_spans, not_audited = _audit_rules(state, tracks, duration, frame_times, analysed)
    spans += rule_spans
    spans.sort(key=lambda s: (s.track_id, s.stretches[0].start, s.rule_id or ""))
    return MaskAudit(tuple(spans), not_audited)


def _audit_rules(
    state: TimelineState,
    tracks: list[Track],
    duration: float,
    frame_times: Sequence[float] | None,
    analysed: bool | None,
) -> tuple[list[SpanAudit], tuple[str, ...]]:
    """One span per rule, per track id it masks, per stretch of time it masks that id."""
    detected = {t.label for t in tracks if t.source == "detector"}
    spans: list[SpanAudit] = []
    not_audited: list[str] = []
    for rule in sorted(state.rules, key=lambda r: r.rule_id):
        if analysed is not True or rule.category not in detected:
            not_audited.append(rule.rule_id)
            continue
        source = state.rule_provenance[rule.rule_id]
        by_id: dict[str, list[Track]] = {}
        for t in tracks:
            excepted = t.identity is not None and t.identity in rule.except_identities
            if t.label == rule.category and not excepted:
                by_id.setdefault(t.track_id, []).append(t)
        for track_id in sorted(by_id):
            group = by_id[track_id]
            pieces = [_pieces(t) for t in group]
            for lo, hi in _windows(group):
                stretches = _audit_rule_window(rule, lo, hi, pieces, state, duration, frame_times)
                if stretches:
                    spans.append(
                        SpanAudit(
                            track_id,
                            source.op_id,
                            source.request_id,
                            rule.effect,
                            stretches,
                            rule.rule_id,
                        )
                    )
    return spans, tuple(not_audited)


def _windows(group: list[Track]) -> list[tuple[float, float]]:
    """When a rule masks these tracks (one id): from ``HOLD_SECONDS`` before each one's first
    keyframe to ``HOLD_SECONDS`` after its last, both included, joined where they meet."""
    windows = sorted(
        (t.keyframes[0].t - HOLD_SECONDS, t.keyframes[-1].t + HOLD_SECONDS) for t in group
    )
    merged: list[tuple[float, float]] = []
    for lo, hi in windows:
        if merged and lo <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
        else:
            merged.append((lo, hi))
    return merged


def _audit_rule_window(
    rule: Rule,
    lo: float,
    hi: float,
    pieces: list[list[_Piece]],
    state: TimelineState,
    duration: float,
    frame_times: Sequence[float] | None,
) -> tuple[Stretch, ...]:
    """The stretches of one window of one track id, as the renderer masks them.

    The renderer masks a frame on screen when the window or the rule starts (``until``) with the
    box held from ``lo``, so not lost: that lead-in takes the kind found at ``lo``. The window's
    end is included, so a frame exactly at ``hi`` is masked too: the last stretch reaches just
    past it. The rule's own end is excluded, like a mask's.
    """
    r = rule.time_range
    rule_start = 0.0 if r is None else r.start
    rule_end = duration if r is None or r.end is None else min(r.end, duration)

    def shown(x: float) -> float:
        if frame_times is None or x >= duration:
            return x
        return _first_frame_shown(x, frame_times, state)

    start = max(0.0, shown(rule_start), shown(lo))
    core_start, core_end = max(start, lo, rule_start), min(rule_end, hi)
    if core_end <= core_start:
        return ()
    stretches = _classify((core_start, core_end), pieces)
    if start < core_start:
        stretches[0] = replace(stretches[0], start=start, start_included=True)
    end = core_end
    if hi < rule_end:
        end = math.nextafter(hi, math.inf)
        stretches[-1] = replace(stretches[-1], end=end)
    return tuple(_clip(stretches, _visible(start, end, state.cuts)))


def _clip(stretches: list[Stretch], windows: list[tuple[float, float]]) -> list[Stretch]:
    """``stretches`` cut down to ``windows`` (the parts that aren't cut from the output)."""
    clipped = []
    for stretch in stretches:
        for a, b in windows:
            start, end = max(stretch.start, a), min(stretch.end, b)
            if end > start:
                # A start moved by a cut is the first frame after it, so it's included.
                included = stretch.start_included if start == stretch.start else True
                clipped.append(replace(stretch, start=start, end=end, start_included=included))
    return clipped


def _pieces(track: Track) -> list[_Piece]:
    """Where ``track`` isn't lost, as sorted pieces that don't overlap. Anywhere else, it is."""
    keyframes = track.keyframes
    first, last = keyframes[0], keyframes[-1]
    pieces: list[_Piece] = [(first.t - HOLD_SECONDS, first.t, _held_kind(first))]
    for a, b in pairwise(keyframes):
        long_gap = b.t - a.t > MAX_GAP_SECONDS
        if "uncertain" in (a.state, b.state):
            kind: StretchKind = "uncertain"
        else:
            kind = "gap" if long_gap else "covered"
        if long_gap and b.t - a.t > 2 * HOLD_SECONDS:
            pieces += [(a.t, a.t + HOLD_SECONDS, kind), (b.t - HOLD_SECONDS, b.t, kind)]
        else:
            pieces.append((a.t, b.t, kind))
    pieces.append((last.t, last.t + HOLD_SECONDS, _held_kind(last)))
    return pieces


def _held_kind(keyframe: Keyframe) -> StretchKind:
    return "uncertain" if keyframe.state == "uncertain" else "held"


def _first_frame_shown(start: float, frame_times: Sequence[float], state: TimelineState) -> float:
    """When a mask starting at ``start`` first shows: the frame on screen at ``start``, if it
    began earlier and isn't cut (export skips cut frames), or else ``start`` itself."""
    i = bisect_left(frame_times, start)  # the first frame at or after start
    if i < len(frame_times) and frame_times[i] == start:
        return start  # a frame starts with the mask: the one before is gone by then
    if i > 0 and not state.is_cut(frame_times[i - 1]):
        return frame_times[i - 1]
    return start


def _audit_span(
    start: float,
    span: MaskSpan,
    paths: list[list[_Piece]] | None,
    cuts: Sequence[TimeRange],
    duration: float,
) -> tuple[Stretch, ...]:
    end = duration if span.end is None else min(span.end, duration)
    stretches: list[Stretch] = []
    for window in _visible(start, end, cuts):
        if paths is None:
            stretches.append(Stretch("no_track", *window))
        else:
            stretches.extend(_classify(window, paths))
    return tuple(stretches)


def _visible(start: float, end: float, cuts: Sequence[TimeRange]) -> list[tuple[float, float]]:
    """``[start, end)`` without the cuts, which are sorted and merged."""
    windows = []
    cursor = start
    for cut in cuts:
        if cut.start >= end:
            break
        cut_end = end if cut.end is None else min(cut.end, end)
        if cut_end <= cursor:
            continue
        if cut.start > cursor:
            windows.append((cursor, cut.start))
        cursor = cut_end
    if cursor < end:
        windows.append((cursor, end))
    return windows


def _classify(window: tuple[float, float], paths: list[list[_Piece]]) -> list[Stretch]:
    """Split ``window`` wherever the answer changes, joining neighbours of the same kind.

    Going from not lost to lost only happens where a hold ends (a piece's end), and the renderer
    doesn't count that moment as lost yet, so such a ``lost`` stretch leaves out its start. Going
    the other way, a piece's start is in the piece, as in the renderer.
    """
    start, end = window
    edges = {start, end}
    for pieces in paths:
        for piece_start, piece_end, _ in pieces:
            edges.update(x for x in (piece_start, piece_end) if start < x < end)
    lookups = [(pieces, [p[0] for p in pieces]) for pieces in paths]

    stretches: list[Stretch] = []
    for a, b in pairwise(sorted(edges)):
        kind = _kind_at((a + b) / 2, lookups)
        if stretches and stretches[-1].kind == kind:
            stretches[-1] = replace(stretches[-1], end=b)
        else:
            after_a_hold = kind == "lost" and bool(stretches)
            stretches.append(Stretch(kind, a, b, start_included=not after_a_hold))
    return stretches


def _kind_at(t: float, lookups: list[tuple[list[_Piece], list[float]]]) -> StretchKind:
    """The most cautious kind at ``t``. It's ``lost`` only if every track is, as in the renderer:
    one track still seeing the target is enough."""
    kinds: list[StretchKind] = []
    for pieces, starts in lookups:
        i = bisect_right(starts, t) - 1
        if i >= 0 and t < pieces[i][1]:
            kinds.append(pieces[i][2])
    return max(kinds, key=_CAUTION.__getitem__, default="lost")
