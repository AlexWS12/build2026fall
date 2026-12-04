"""The per-frame path: one frame and its source time in, that frame with its masks applied out
(its removed targets filled with the background, F-16, ``render.remove``, and its background
changed, F-63, ``render.background``).

Preview, export and live mode all go through here, so they look the same. It's pure: no files,
no cache and no network (live mode can't wait on any of them), and the same inputs always give
the same frame.
"""

import logging
from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from dataclasses import dataclass, replace

import numpy as np

from vibe.contract import BackgroundSpan, Effect, Rule, TimelineState, TimeRange, Track
from vibe.contract.common import REMOVE_EFFECTS
from vibe.render import remove
from vibe.render.background import KEEP_PADDING, apply_background
from vibe.render.effects import apply_effect
from vibe.render.errors import UnsupportedEdit
from vibe.render.geometry import HOLD_SECONDS, PlacedBox, Rect, TrackPath, to_pixels
from vibe.render.shape import MaskLookup, place_shape

log = logging.getLogger(__name__)

_Entry = tuple[str, Effect, list["PlacedBox"] | None]
"""A track to mask on one frame: its id, the effect and its boxes (None: no geometry)."""


@dataclass
class ShapeUse:
    """How often a track was hidden by its shape (F-15) or by its padded box, in frames."""

    shape: int = 0
    box: int = 0


@dataclass(frozen=True)
class RenderIssue:
    """Something the renderer had to work around, always by masking more (fail closed).

    One issue covers one unbroken stretch of frames, so a track lost twice gives two.
    """

    track_id: str
    message: str
    first_seen: float
    """Source time of the first frame it happened on."""
    last_seen: float
    """Source time of the last frame it happened on."""


def check_video(state: TimelineState, analysed: bool | None = None) -> None:
    """Raise ``UnsupportedEdit`` for a visual edit this renderer can't apply safely.

    Standing rules mask whatever the detectors found, so they need tracks from an analysis.
    ``analysed`` must be ``True`` for them: anything else (``False``, or nobody saying) is
    refused, because rendering a rule with no detections would show everyone (fail closed).
    """
    if state.rules and analysed is not True:
        labels = ", ".join(sorted({r.category for r in state.rules}))
        raise UnsupportedEdit(
            f"the timeline has standing rules (mask every {labels}), but the video hasn't been "
            "analysed, so nobody can be found to mask"
        )
    if state.background and analysed is not True:
        # F-63: without detections every pixel would count as background, the people included.
        raise UnsupportedEdit(
            "the timeline changes the background, but the video hasn't been analysed, so the "
            "people can't be told apart from it; analyse it first"
        )


def check_rule_coverage(state: TimelineState, tracks: Iterable[Track]) -> None:
    """Raise ``UnsupportedEdit`` for a rule whose label no detector found in ``tracks``.

    Zero tracks could mean nobody is there, or that no detector looked for that label; the
    tracks can't tell the two apart, so it's refused (fail closed). Boxes drawn by hand don't
    count: they say nothing about who else is in the video. Export and ``add_rule`` call this;
    ``FrameRenderer`` doesn't, because a live stream starts with nothing detected yet.
    """
    found = {t.label for t in tracks if t.source == "detector"}
    missing = sorted({r.category for r in state.rules} - found)
    if missing:
        names = ", ".join(m.replace("_", " ") for m in missing)
        raise UnsupportedEdit(
            f"no {names} was detected in this video, so a detector for it may not have run "
            "and a standing rule can't be checked"
        )
    # F-63: the same for a background edit's keep label. Zero people could mean nobody is there
    # or that no person detector ran; changing the whole frame would be a guess.
    missing = sorted({span.keep for span in state.background} - found)
    if missing:
        names = ", ".join(m.replace("_", " ") for m in missing)
        raise UnsupportedEdit(
            f"no {names} was detected in this video, so the background can't be told apart "
            "from them"
        )


@dataclass(frozen=True)
class _Candidate:
    """A track a rule could mask, with the times it counts: from ``HOLD_SECONDS`` before its
    first keyframe to ``HOLD_SECONDS`` after its last (both included)."""

    lo: float
    hi: float
    track: Track
    path: TrackPath


def _index(tracks: Iterable[Track]) -> dict[str, tuple[list[float], list[_Candidate]]]:
    """Tracks by label, each list sorted by ``lo`` (with the ``lo`` values, for bisect)."""
    by_label: dict[str, list[_Candidate]] = {}
    for track in tracks:
        first, last = track.keyframes[0].t, track.keyframes[-1].t
        candidate = _Candidate(first - HOLD_SECONDS, last + HOLD_SECONDS, track, TrackPath(track))
        by_label.setdefault(track.label, []).append(candidate)
    index = {}
    for label, candidates in by_label.items():
        candidates.sort(key=lambda c: c.lo)
        index[label] = ([c.lo for c in candidates], candidates)
    return index


class FrameRenderer:
    """Renders frames for one timeline state and one set of tracks. Build it once, then call
    ``render`` for every frame.

    Tracks that share an id (say, a detector's track and its correction by hand) are all
    masked: masking too much beats leaving a target visible.

    ``masks`` (F-15) gives segmentation masks per keyframe. Where one fits a track the timeline
    masks explicitly, only the target's shape, grown by a margin, is hidden; everywhere else
    (standing rules, held or lost boxes, any doubt) the padded box is, as without masks
    (``render.shape``). ``masks`` must already be in memory: this path reads no files.

    A background edit (F-63) is drawn after the masks, from the masked frame: everything except
    the tracks labelled like its ``keep`` changes, each kept by its padded box, or by its shape
    where one fits (``masks``). ``background=False`` leaves it out (the pass after a generated
    look, which already ran on a changed background).

    A ``remove`` mask (F-16) is drawn before every other mask: the target's region (shape or
    padded box) is filled from ``plates`` (``render.remove``, worked out ahead by the export).
    Without a plate for the frame, with the camera moving, or with any pixel of the region never
    seen empty, the target's padded box is covered instead (``apply_effect``'s ``remove``) and
    the frame is reported (privacy fails closed). ``removals=False`` skips them: the pass after a
    generated look, whose frames had them removed before the look.
    """

    def __init__(
        self,
        state: TimelineState,
        tracks: Iterable[Track],
        masks: MaskLookup | None = None,
        *,
        analysed: bool | None = None,
        background: bool = True,
        plates: "remove.Plates | None" = None,
        removals: bool = True,
    ) -> None:
        check_video(state, analysed)
        self.state = state
        self._shapes = masks
        self._plates = plates
        self._removals = removals
        self._shape_use: dict[str, ShapeUse] = {}
        self._background = background and bool(state.background)
        self._keep_use = ShapeUse()
        tracks = list(tracks)
        self._paths: dict[str, list[TrackPath]] = {}
        for track in tracks:
            self._paths.setdefault(track.track_id, []).append(TrackPath(track))
        self._by_label = _index(tracks) if state.rules or self._background else {}
        self._issues: list[RenderIssue] = []
        # (track id, message) -> its issue, if the last frame had one
        self._ongoing: dict[tuple[str, str], int] = {}

    @property
    def shape_use(self) -> dict[str, ShapeUse]:
        """Per explicitly masked track, frames hidden by shape vs by box. Empty without
        ``masks``."""
        return {track_id: replace(use) for track_id, use in self._shape_use.items()}

    @property
    def keep_shape_use(self) -> ShapeUse:
        """For background edits (F-63): how often a kept person was kept by their shape vs by
        their padded box, counted per person per frame."""
        return replace(self._keep_use)

    @property
    def issues(self) -> list[RenderIssue]:
        """Each stretch of a problem once, in the order first seen."""
        return list(self._issues)

    def render(
        self,
        image: np.ndarray,
        t: float,
        until: float | None = None,
        *,
        tracks: Iterable[Track] | None = None,
    ) -> np.ndarray:
        """``image`` (height, width, channels), shown from source time ``t``, with its masks
        applied. Returns a new array; ``image`` is left as it was.

        ``until`` is when the next frame replaces this one, if known. A mask starting while this
        frame is on screen then covers it too, so no mask starts late, and none is too short to
        reach a frame. Without it (live doesn't know yet), only masks in effect at ``t`` apply.

        Removed targets (F-16) are filled first, sorted by track id, then explicit masks are
        drawn, sorted by track id, then standing rules, sorted by rule id, then the background
        edit (F-63), if any. Filling first means a plate (pixels from other frames) never paints
        over another mask. ``tracks``, if given, replaces the tracks
        rules and the background's keep-region match against for this frame only
        (live mode: what the detectors and tracker know now). Pass tracks whose keyframes cover
        at least ``[t - HOLD_SECONDS, t]``: a track missing from one frame is then still held,
        while one-frame detections would flicker unmasked on every miss.

        Cuts aren't applied here: whether a cut frame is shown at all is the caller's call.
        """
        if image.ndim != 3:
            raise ValueError(f"image must be (height, width, channels), got {image.shape}")
        out = image.copy()
        height, width = out.shape[:2]
        previous, self._ongoing = self._ongoing, {}
        by_label = self._by_label if tracks is None else _index(tracks)
        explicit = self._masks(t, until)
        removing = [e for e in explicit if e[1].type in REMOVE_EFFECTS]
        explicit = [e for e in explicit if e[1].type not in REMOVE_EFFECTS]
        if self._removals:
            for track_id, effect, placed in removing:
                self._remove(out, track_id, effect, placed, t, previous)
        for n, (track_id, effect, placed) in enumerate(explicit + self._rules(t, until, by_label)):
            if placed is None:
                # A target with no geometry can be anywhere: hide the whole frame.
                message = "no track with this id, so the whole frame is masked"
                self._report(track_id, message, t, previous)
                apply_effect(out, (0, 0, width, height), effect)
                continue
            if all(box.lost for box in placed):
                self._report(track_id, "lost, so its nearest known box stays masked", t, previous)
            # Shapes only for explicit masks: those are the tracks masks are made for.
            shaped = self._shapes is not None and n < len(explicit)
            for box in placed:
                padding = effect.padding + box.extra_padding
                rect = to_pixels(box.box, padding, width, height)
                if not shaped or not self._hide_shape(out, track_id, box, rect, effect):
                    apply_effect(out, rect, effect)
        if self._background:
            span = self._background_span(t, until)
            if span is not None:
                removed = {track_id for track_id, _, _ in removing}
                keep = self._keep_region(span, t, until, by_label, out, removed)
                apply_background(out, keep, span.effect)
        return out

    def _remove(
        self,
        out: np.ndarray,
        track_id: str,
        effect: Effect,
        placed: list[PlacedBox] | None,
        t: float,
        previous: dict[tuple[str, str], int],
    ) -> None:
        """Fill a removed target's place from its plate, or cover it (see the class)."""
        height, width = out.shape[:2]
        if placed is None:
            message = "no track with this id, so the whole frame is masked"
            self._report(track_id, message, t, previous)
            apply_effect(out, (0, 0, width, height), effect)  # the remove effect's cover
            return
        if all(box.lost for box in placed):
            self._report(track_id, "lost, so its nearest known box stays masked", t, previous)
        plate = self._plates.at(t) if self._plates is not None else None
        for box in placed:
            rect = to_pixels(box.box, effect.padding + box.extra_padding, width, height)
            if plate is None:
                message = remove.NO_PLATE
            elif not plate.still:
                message = remove.CAMERA_MOVES
            else:
                region, where = self._remove_region(track_id, box, rect, effect, width, height)
                try:
                    if remove.fill(plate, out, region, where):
                        self._report(track_id, remove.INPAINTED, t, previous)
                    continue
                except LookupError:
                    message = remove.NEVER_EMPTY
                except Exception:
                    log.exception("render: %s: filling its place failed, so it's covered", track_id)
                    message = remove.NO_PLATE
            self._report(track_id, message, t, previous)
            apply_effect(out, rect, effect)  # the whole padded box, covered

    def _remove_region(
        self, track_id: str, box: PlacedBox, rect: Rect, effect: Effect, width: int, height: int
    ) -> tuple[Rect, np.ndarray | None]:
        """Where to fill: the target's shape (F-15, grown like a mask's) over the box and the
        shape together where one fits, else the padded box (``where`` None)."""
        if self._shapes is None:
            return rect, None
        use = self._shape_use.setdefault(track_id, ShapeUse())
        try:
            shape = place_shape(self._shapes, track_id, box, effect.padding, width, height)
        except Exception:
            log.exception("render: %s: its shape failed, so its box is filled", track_id)
            shape = None
        if shape is None:
            use.box += 1
            return rect, None
        use.shape += 1
        (sx1, sy1, sx2, sy2), mask = shape
        x1, y1 = min(rect[0], sx1), min(rect[1], sy1)
        x2, y2 = max(rect[2], sx2), max(rect[3], sy2)
        where = np.zeros((y2 - y1, x2 - x1), dtype=bool)
        where[sy1 - y1 : sy2 - y1, sx1 - x1 : sx2 - x1] = mask
        return (x1, y1, x2, y2), where

    def _background_span(self, t: float, until: float | None) -> BackgroundSpan | None:
        """The background edit on this frame: the one in effect at ``t``, else one starting
        while the frame is on screen (as for masks)."""
        span = self.state.background_at(t)
        if span is None and until is not None:
            span = next((s for s in self.state.background if t < s.start < until), None)
        return span

    def _keep_region(
        self,
        span: BackgroundSpan,
        t: float,
        until: float | None,
        by_label: dict[str, tuple[list[float], list[_Candidate]]],
        out: np.ndarray,
        removed: set[str] | None = None,
    ) -> np.ndarray:
        """Where the frame stays as it is: every track labelled ``span.keep`` that counts on this
        frame (a standing rule's window), by its shape where one fits, else its padded box. A
        person removed on this frame (F-16) isn't kept: their place is background now."""
        height, width = out.shape[:2]
        keep = np.zeros((height, width), dtype=bool)
        los, candidates = by_label.get(span.keep, ([], []))
        end = bisect_right(los, t) if until is None else bisect_left(los, until)
        for c in candidates[:end]:
            if c.hi < t or (removed and c.track.track_id in removed):
                continue
            box = c.path.at(max(t, c.lo))
            rect = to_pixels(box.box, KEEP_PADDING + box.extra_padding, width, height)
            if self._shapes is not None and self._keep_shape(keep, c.track.track_id, box):
                self._keep_use.shape += 1
                continue
            self._keep_use.box += 1
            x1, y1, x2, y2 = rect
            keep[y1:y2, x1:x2] = True
        return keep

    def _keep_shape(self, keep: np.ndarray, track_id: str, box: PlacedBox) -> bool:
        """Add the track's shape (grown by half of ``KEEP_PADDING``) to ``keep``. False, with
        ``keep`` unchanged, when there's no usable mask or it fails: the caller keeps the box."""
        assert self._shapes is not None
        height, width = keep.shape
        try:
            shape = place_shape(self._shapes, track_id, box, KEEP_PADDING, width, height)
        except Exception:
            log.exception("render: %s: its shape failed, so its box is kept", track_id)
            return False
        if shape is None:
            return False
        (x1, y1, x2, y2), mask = shape
        keep[y1:y2, x1:x2] |= mask
        return True

    def _hide_shape(
        self, out: np.ndarray, track_id: str, box: PlacedBox, rect: Rect, effect: Effect
    ) -> bool:
        """Hide the target's shape instead of its box. False, with ``out`` unchanged, when there
        is no usable mask or anything goes wrong, so the caller hides the box: privacy fails
        closed, and a broken mask never leaves the target visible."""
        assert self._shapes is not None
        height, width = out.shape[:2]
        use = self._shape_use.setdefault(track_id, ShapeUse())
        try:
            shape = place_shape(self._shapes, track_id, box, effect.padding, width, height)
            if shape is not None:
                (sx1, sy1, sx2, sy2), mask = shape
                # The effect is worked out over the box and the shape together, so a blur looks
                # the same size as without masks, then applied only inside the shape.
                x1, y1 = min(rect[0], sx1), min(rect[1], sy1)
                x2, y2 = max(rect[2], sx2), max(rect[3], sy2)
                where = np.zeros((y2 - y1, x2 - x1), dtype=bool)
                where[sy1 - y1 : sy2 - y1, sx1 - x1 : sx2 - x1] = mask
                # apply_effect checks everything before it writes, so a failure leaves out as is.
                apply_effect(out, (x1, y1, x2, y2), effect, where)
        except Exception:
            log.exception("render: %s: its shape failed, so its box is masked", track_id)
            shape = None
        if shape is None:
            use.box += 1
            return False
        use.shape += 1
        return True

    def _masks(self, t: float, until: float | None) -> list[_Entry]:
        """Each explicitly masked track, with its effect and boxes. Two spans touching one frame
        give two entries."""
        found = []
        for track_id in sorted(self.state.masks):
            for span in self.state.masks[track_id]:
                if span.contains(t) or (until is not None and t < span.start < until):
                    paths = self._paths.get(track_id)
                    placed = [path.at(t) for path in paths] if paths else None
                    found.append((track_id, span.effect, placed))
        return found

    def _rules(
        self,
        t: float,
        until: float | None,
        by_label: dict[str, tuple[list[float], list[_Candidate]]],
    ) -> list[_Entry]:
        """Each track a standing rule masks on this frame, by rule id, then track id. Tracks that
        share an id are one entry, so it's lost only if every one of them is."""
        found = []
        for rule in sorted(self._active_rules(t, until), key=lambda r: r.rule_id):
            los, candidates = by_label.get(rule.category, ([], []))
            # Counting from lo: on screen at t, or from a frame that's still on screen at lo.
            end = bisect_right(los, t) if until is None else bisect_left(los, until)
            placed: dict[str, list[PlacedBox]] = {}
            for c in candidates[:end]:
                if c.hi < t:
                    continue
                identity = c.track.identity
                if identity is not None and identity in rule.except_identities:
                    continue
                # Before lo, the box is held from lo: not lost, so no issue for the lead-in.
                placed.setdefault(c.track.track_id, []).append(c.path.at(max(t, c.lo)))
            found += [(track_id, rule.effect, placed[track_id]) for track_id in sorted(placed)]
        return found

    def _active_rules(self, t: float, until: float | None) -> list[Rule]:
        rules = []
        for rule in self.state.rules:
            r = rule.time_range
            if r is None or _in_range(r, t) or (until is not None and t < r.start < until):
                rules.append(rule)
        return rules

    def _report(
        self, track_id: str, message: str, t: float, previous: dict[tuple[str, str], int]
    ) -> None:
        """Extend the track's issue with this message if it was ongoing on the last frame, or
        start a new one."""
        key = (track_id, message)
        position = self._ongoing.get(key, previous.get(key))
        if position is None:
            position = len(self._issues)
            self._issues.append(RenderIssue(track_id, message, t, t))
            log.warning("render: %s at %.3f s: %s", track_id, t, message)
        else:
            self._issues[position] = replace(self._issues[position], last_seen=t)
        self._ongoing[key] = position


def render_frame(
    image: np.ndarray,
    t: float,
    state: TimelineState,
    tracks: Iterable[Track],
    until: float | None = None,
    masks: MaskLookup | None = None,
    *,
    analysed: bool | None = None,
    plates: "remove.Plates | None" = None,
) -> np.ndarray:
    """One frame, without keeping a renderer around: see ``FrameRenderer.render``."""
    renderer = FrameRenderer(state, tracks, masks, analysed=analysed, plates=plates)
    return renderer.render(image, t, until)


def _in_range(r: TimeRange, t: float) -> bool:
    return r.start <= t and (r.end is None or t < r.end)
