"""Fold: op log -> derived state. Pure: no files, no cache, no network, same input -> same output.

Rules (docs/ARCHITECTURE.md, "The contract"):
- **Later ops win.** Each op paints its time range over what came before, per target (masks),
  per speaker (mutes) or per filter. Cuts add up into one merged list. Review confirmations
  (``reviewed``, per target) follow the same rule: a later mask change erases them over its range.
- **Undo is linear and works per request.** ``undo`` must name the latest request still in
  effect, and ``redo`` the most recently undone one. A new edit after an undo clears redo.
- **A request's ops are contiguous** in the log: the server applies one request at a time.
- **Clips (F-62 phase 2, D-032).** In a multi-clip project, times are project time: the clips
  played in their current order. ``add_clip``, ``move_clip`` and ``remove_clip`` change the
  order, and every edit painted before them moves with its clip: a range is split at the clip
  boundaries and each piece is shifted to where its clip now plays (dropped with a removed
  clip). A standing rule keeps one range, so a finite one becomes the span from its first
  piece to its last, which can mask more than it did but never less (fail closed); a rule
  whose clips are all gone stays, inactive, until it's removed or its clip comes back by undo.
- **Looks (F-65 phase 3, schema_version 2).** ``apply_look`` ops don't paint over each other:
  they stack, in log order, each running on the result of the ones before. A look over the whole
  video stays over the whole video when clips change (like a rule); a look with a range moves
  with its clips (like a mask). Only undo takes one back.
- **Background (F-63, schema_version 3).** ``set_background`` paints its range like a mask, over
  one lane for the whole frame: later ops win, ``effect: null`` erases, and a range moves with
  its clips.
"""

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from vibe.contract.common import ClipLength, ContractError, TimeRange
from vibe.contract.ops import (
    AddAudioFilter,
    AddClip,
    AddMask,
    AddRule,
    ApplyLook,
    ConfirmMask,
    Cut,
    MoveClip,
    Mute,
    Op,
    Redo,
    RemoveAudioFilter,
    RemoveClip,
    RemoveMask,
    RemoveRule,
    SetBackground,
    SetEffect,
    Uncut,
    Undo,
    Unmute,
)
from vibe.contract.ops import Rule as RuleModel
from vibe.contract.state import (
    AudioFilterSpan,
    BackgroundSpan,
    ClipSpan,
    LookSpan,
    MaskSpan,
    MuteSpan,
    RuleSource,
    Span,
    TimelineState,
)

# --- History: which requests are in effect ------------------------------------------------


@dataclass(frozen=True)
class History:
    """Which requests are in effect after a log, and what undo or redo would act on next."""

    active: tuple[str, ...]
    """Requests in effect, oldest first."""
    undone: frozenset[str]
    redoable: tuple[str, ...]
    """Undone requests that redo can bring back, the next one last."""

    @property
    def can_undo(self) -> str | None:
        return self.active[-1] if self.active else None

    @property
    def can_redo(self) -> str | None:
        return self.redoable[-1] if self.redoable else None


def history(ops: Iterable[Op]) -> History:
    """Replay undo and redo over the log. Raises ``ContractError`` on an illegal sequence."""
    active: list[str] = []
    undone: set[str] = set()
    redoable: list[str] = []
    seen_ops: set[str] = set()

    for op in ops:
        if op.op_id in seen_ops:
            raise ContractError(f"duplicate op_id {op.op_id!r}")
        seen_ops.add(op.op_id)

        if isinstance(op, Undo):
            if not active:
                raise ContractError(f"{op.op_id}: nothing to undo")
            if active[-1] != op.undo_request_id:
                raise ContractError(
                    f"{op.op_id}: can only undo the latest request {active[-1]!r}, "
                    f"not {op.undo_request_id!r}"
                )
            redoable.append(active.pop())
            undone.add(op.undo_request_id)
        elif isinstance(op, Redo):
            if not redoable or redoable[-1] != op.redo_request_id:
                expected = redoable[-1] if redoable else None
                raise ContractError(
                    f"{op.op_id}: can only redo {expected!r}, not {op.redo_request_id!r}"
                )
            active.append(redoable.pop())
            undone.discard(op.redo_request_id)
        else:
            rid = op.request_id
            if rid in undone:
                raise ContractError(f"{op.op_id}: request {rid!r} was undone; use a new request")
            if rid in active and active[-1] != rid:
                raise ContractError(
                    f"{op.op_id}: request {rid!r} continues after a newer request; "
                    "a request's ops must be contiguous"
                )
            if not active or active[-1] != rid:
                active.append(rid)
            redoable.clear()

    return History(tuple(active), frozenset(undone), tuple(redoable))


# --- Painting time ranges -----------------------------------------------------------------


@dataclass(frozen=True)
class _Seg:
    start: float
    end: float  # math.inf = until the end of the video
    value: Any


def _bounds(r: TimeRange | None) -> tuple[float, float]:
    if r is None:
        return 0.0, math.inf
    return r.start, math.inf if r.end is None else r.end


def _merge(segs: list[_Seg]) -> list[_Seg]:
    segs = sorted(segs, key=lambda s: s.start)
    out: list[_Seg] = []
    for s in segs:
        if out and out[-1].end == s.start and out[-1].value == s.value:
            out[-1] = _Seg(out[-1].start, s.end, s.value)
        else:
            out.append(s)
    return out


def _paint(segs: list[_Seg], r: TimeRange | None, value: Any) -> list[_Seg]:
    """Overwrite ``r`` with ``value`` (or erase it, if ``value`` is None)."""
    start, end = _bounds(r)
    out: list[_Seg] = []
    for s in segs:
        if s.end <= start or s.start >= end:
            out.append(s)
            continue
        if s.start < start:
            out.append(_Seg(s.start, start, s.value))
        if s.end > end:
            out.append(_Seg(end, s.end, s.value))
    if value is not None:
        out.append(_Seg(start, end, value))
    return _merge(out)


def _update(segs: list[_Seg], r: TimeRange | None, fn: Callable[[Any], Any]) -> list[_Seg]:
    """Change the value of existing segments inside ``r``; leave gaps as they are."""
    start, end = _bounds(r)
    out: list[_Seg] = []
    for s in segs:
        if s.end <= start or s.start >= end:
            out.append(s)
            continue
        if s.start < start:
            out.append(_Seg(s.start, start, s.value))
        out.append(_Seg(max(s.start, start), min(s.end, end), fn(s.value)))
        if s.end > end:
            out.append(_Seg(end, s.end, s.value))
    return _merge(out)


def _end(x: float) -> float | None:
    return None if x == math.inf else x


# --- Clips: project time is the clips in their current order --------------------------------

_Layout = list[tuple[str, float]]
"""``(clip_id, duration)`` in play order."""


def _starts(layout: _Layout) -> dict[str, tuple[float, float]]:
    """clip id -> ``(start, end)`` in project time."""
    out, t = {}, 0.0
    for clip_id, duration in layout:
        out[clip_id] = (t, t + duration)
        t += duration
    return out


def _change_layout(layout: _Layout, op: AddClip | MoveClip | RemoveClip) -> _Layout:
    """The order after ``op``, or ``ContractError`` if it can't apply."""
    if not layout:
        raise ContractError(f"{op.op_id}: clip ops need a project made of clips")
    ids = [clip_id for clip_id, _ in layout]
    match op:
        case AddClip():
            if op.clip_id in ids:
                raise ContractError(f"{op.op_id}: clip {op.clip_id!r} is already in the project")
            index = len(layout) if op.index is None else op.index
            if index > len(layout):
                raise ContractError(
                    f"{op.op_id}: index {index} is past the end ({len(layout)} clips)"
                )
            return [*layout[:index], (op.clip_id, op.duration), *layout[index:]]
        case MoveClip():
            if op.clip_id not in ids:
                raise ContractError(f"{op.op_id}: no clip {op.clip_id!r} in the project")
            if op.index >= len(layout):
                raise ContractError(
                    f"{op.op_id}: index {op.index} is past the last clip ({len(layout)} clips)"
                )
            rest = [c for c in layout if c[0] != op.clip_id]
            moved = layout[ids.index(op.clip_id)]
            return [*rest[: op.index], moved, *rest[op.index :]]
        case RemoveClip():
            if op.clip_id not in ids:
                raise ContractError(f"{op.op_id}: no clip {op.clip_id!r} in the project")
            if len(layout) == 1:
                raise ContractError(f"{op.op_id}: a project keeps one clip at least")
            return [c for c in layout if c[0] != op.clip_id]


_Starts = dict[str, tuple[float, float]]


def _pieces(start: float, end: float, old: _Starts, new: _Starts) -> list[tuple[float, float]]:
    """``[start, end)`` in the old order, as pieces in the new one (clip by clip, in old order).
    A piece in a clip that's gone is dropped."""
    out = []
    for clip_id, (lo, hi) in old.items():
        if clip_id not in new:
            continue
        a, b = max(start, lo), min(end, hi)
        if b > a:
            new_lo, new_hi = new[clip_id]
            shift = new_lo - lo
            # A clip's own edges come out exactly, so pieces that now touch merge again.
            out.append((new_lo if a == lo else a + shift, new_hi if b == hi else b + shift))
    return out


def _move_segs(segs: list[_Seg], old: _Starts, new: _Starts) -> list[_Seg]:
    out = [_Seg(a, b, s.value) for s in segs for a, b in _pieces(s.start, s.end, old, new)]
    return _merge(out)


def _move_rule(rule: RuleModel, old: _Starts, new: _Starts) -> RuleModel | None:
    """``rule`` in the new order, or None if nothing of its range is left. A rule over the
    whole video stays over the whole video, clips added later included."""
    if rule.time_range is None:
        return rule
    start, end = _bounds(rule.time_range)
    pieces = _pieces(start, end, old, new)
    if not pieces:
        return None
    hull = TimeRange(start=min(a for a, _ in pieces), end=max(b for _, b in pieces))
    return rule.model_copy(update={"time_range": hull})


# --- Fold ---------------------------------------------------------------------------------


def fold(ops: Iterable[Op], clips: Iterable[ClipLength] = ()) -> TimelineState:
    """Compute the state the renderer reads from an op log.

    ``clips``: a multi-clip project's clips as it was made, in order (the log header's
    ``clips``). Empty: the project is one video, and clip ops are refused.
    """
    ops = list(ops)
    undone = history(ops).undone
    layout: _Layout = [(c.clip_id, c.duration) for c in clips]
    if len({clip_id for clip_id, _ in layout}) != len(layout):
        raise ContractError("the log header lists a clip id twice")
    # Rules out of play because their clips were removed: inactive, but still removable.
    dormant: dict[str, tuple[RuleModel, RuleSource]] = {}

    masks: dict[str, list[_Seg]] = {}
    reviewed: dict[str, list[_Seg]] = {}
    cuts: list[_Seg] = []
    mutes: dict[str | None, list[_Seg]] = {}
    filters: dict[str, list[_Seg]] = {}
    rules: dict[str, RuleModel] = {}
    rule_sources: dict[str, RuleSource] = {}
    # In log order: (op_id, request_id, code, description, segments; None = the whole video).
    looks: list[tuple[str, str, str, str, list[_Seg] | None]] = []
    background: list[_Seg] = []  # value: (keep, effect, op_id, request_id)

    for op in ops:
        if isinstance(op, Undo | Redo) or op.request_id in undone:
            continue
        prov = (op.op_id, op.request_id)
        match op:
            case AddMask():
                for t in op.targets:
                    masks[t] = _paint(masks.get(t, []), op.time_range, (op.effect, *prov))
                    reviewed[t] = _paint(reviewed.get(t, []), op.time_range, None)
            case RemoveMask():
                for t in op.targets:
                    masks[t] = _paint(masks.get(t, []), op.time_range, None)
                    reviewed[t] = _paint(reviewed.get(t, []), op.time_range, None)
            case ConfirmMask():
                for t in op.targets:
                    reviewed[t] = _paint(reviewed.get(t, []), op.time_range, prov)
            case SetEffect():
                value = (op.effect, *prov)
                for t in op.targets:
                    masks[t] = _update(masks.get(t, []), op.time_range, lambda _, v=value: v)
                    reviewed[t] = _paint(reviewed.get(t, []), op.time_range, None)
            case Cut():
                cuts = _paint(cuts, op.time_range, True)
            case Uncut():
                cuts = _paint(cuts, op.time_range, None)
            case Mute():
                mutes[op.speaker] = _paint(mutes.get(op.speaker, []), op.time_range, prov)
            case Unmute():
                mutes[op.speaker] = _paint(mutes.get(op.speaker, []), op.time_range, None)
            case AddAudioFilter():
                value = (op.strength, *prov)
                filters[op.filter] = _paint(filters.get(op.filter, []), op.time_range, value)
            case RemoveAudioFilter():
                filters[op.filter] = _paint(filters.get(op.filter, []), op.time_range, None)
            case AddRule():
                if op.rule.rule_id in rules or op.rule.rule_id in dormant:
                    raise ContractError(f"{op.op_id}: rule {op.rule.rule_id!r} already exists")
                rules[op.rule.rule_id] = op.rule
                rule_sources[op.rule.rule_id] = RuleSource(op_id=op.op_id, request_id=op.request_id)
            case RemoveRule():
                if op.rule_id in dormant:
                    del dormant[op.rule_id]
                    continue
                if op.rule_id not in rules:
                    raise ContractError(f"{op.op_id}: no active rule {op.rule_id!r}")
                del rules[op.rule_id]
                del rule_sources[op.rule_id]
            case ApplyLook():
                segs = None if op.time_range is None else _paint([], op.time_range, True)
                looks.append((*prov, op.code_sha256, op.description, segs))
            case SetBackground():
                value = None if op.effect is None else (op.keep, op.effect, *prov)
                background = _paint(background, op.time_range, value)
            case AddClip() | MoveClip() | RemoveClip():
                new_layout = _change_layout(layout, op)
                old, new = _starts(layout), _starts(new_layout)
                masks = {t: _move_segs(v, old, new) for t, v in masks.items()}
                reviewed = {t: _move_segs(v, old, new) for t, v in reviewed.items()}
                cuts = _move_segs(cuts, old, new)
                mutes = {k: _move_segs(v, old, new) for k, v in mutes.items()}
                filters = {k: _move_segs(v, old, new) for k, v in filters.items()}
                background = _move_segs(background, old, new)
                looks = [
                    (*look[:4], None if look[4] is None else _move_segs(look[4], old, new))
                    for look in looks
                ]
                for rule_id in list(rules):
                    moved = _move_rule(rules[rule_id], old, new)
                    if moved is None:
                        dormant[rule_id] = (rules.pop(rule_id), rule_sources.pop(rule_id))
                    else:
                        rules[rule_id] = moved
                # A dormant rule kept its old range, which is in an order that's gone: it comes
                # back only through undo, which refolds from the start.
                layout = new_layout

    return TimelineState(
        masks={
            t: [
                MaskSpan(
                    start=s.start,
                    end=_end(s.end),
                    effect=s.value[0],
                    op_id=s.value[1],
                    request_id=s.value[2],
                )
                for s in segs
            ]
            for t, segs in masks.items()
            if segs
        },
        reviewed={
            t: [
                Span(start=s.start, end=_end(s.end), op_id=s.value[0], request_id=s.value[1])
                for s in segs
            ]
            for t, segs in reviewed.items()
            if segs
        },
        cuts=[TimeRange(start=s.start, end=_end(s.end)) for s in cuts],
        mutes=sorted(
            (
                MuteSpan(
                    start=s.start,
                    end=_end(s.end),
                    speaker=speaker,
                    op_id=s.value[0],
                    request_id=s.value[1],
                )
                for speaker, segs in mutes.items()
                for s in segs
            ),
            key=lambda m: m.start,
        ),
        audio_filters=sorted(
            (
                AudioFilterSpan(
                    start=s.start,
                    end=_end(s.end),
                    filter=name,
                    strength=s.value[0],
                    op_id=s.value[1],
                    request_id=s.value[2],
                )
                for name, segs in filters.items()
                for s in segs
            ),
            key=lambda f: f.start,
        ),
        rules=list(rules.values()),
        looks=[
            LookSpan(
                start=s.start,
                end=_end(s.end),
                code_sha256=code,
                description=description,
                op_id=op_id,
                request_id=request_id,
            )
            for op_id, request_id, code, description, segs in looks
            for s in (segs if segs is not None else [_Seg(0.0, math.inf, True)])
        ],
        rule_provenance=rule_sources,
        background=[
            BackgroundSpan(
                start=s.start,
                end=_end(s.end),
                keep=s.value[0],
                effect=s.value[1],
                op_id=s.value[2],
                request_id=s.value[3],
            )
            for s in background
        ],
        clips=[ClipSpan(clip_id=c, start=a, end=b) for c, (a, b) in _starts(layout).items()],
    )
