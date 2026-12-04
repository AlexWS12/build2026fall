"""Standing rules in live mode (F-53 + F-51): mask what the detectors find, while the stream runs.

``rule_masker`` gives the live pipeline a ``Masker`` that draws a timeline's standing rules with
the same ``FrameRenderer`` the export uses, so a live stream and an export look alike.
``check_live_rules`` refuses, before the stream starts, what live mode cannot apply.

Live mode applies standing rules only. A live stream has no offline tracks to name, cannot be cut,
and has no audio path yet (D4), so those edits are refused rather than left out.
"""

import numpy as np

from vibe.contract import TimelineState, Track
from vibe.live.pipeline import Masker
from vibe.render import FrameRenderer, UnsupportedEdit

ISSUE_LIMIT = 1000
"""Renderer issues kept before the masker starts a fresh renderer (see ``rule_masker``)."""


def rule_masker(state: TimelineState) -> Masker:
    """A masker that draws ``state``'s standing rules, using the analyser's current tracks.

    The renderer is built once here. For each frame the pipeline passes the tracks as they stand
    now (F-51's live seam), so a rule matches whoever the detectors and tracker know about at that
    moment. The masker is called with stream time, so a rule's ``time_range`` is in stream time in
    live mode: seconds since the stream started, not a position in a recording.

    Unknown identity is masked: a track with no identity is never excused by ``except_identities``.

    The renderer records an issue each time a track is lost or unknown, and a long stream would
    grow that list without end. Live mode never reads ``renderer.issues``, so once it passes
    ``ISSUE_LIMIT`` the masker builds a new renderer. That only clears the bookkeeping: a renderer
    keeps no other state between frames here (live sets no explicit masks, and the tracks come in
    with each frame), so the masks drawn are the same.
    """
    renderer = FrameRenderer(state, [], analysed=True)

    def draw(image: np.ndarray, t: float, tracks: list[Track]) -> np.ndarray:
        nonlocal renderer
        out = renderer.render(image, t, tracks=tracks)
        if len(renderer.issues) > ISSUE_LIMIT:
            renderer = FrameRenderer(state, [], analysed=True)
        return out

    return draw


def check_live_rules(state: TimelineState, labels: frozenset[str]) -> None:
    """Raise ``UnsupportedEdit`` for anything live mode can't apply. Call before the stream starts.

    ``labels`` are the labels the configured detectors can return (``LiveAnalyzer.labels``). A
    stream starts with nobody detected yet, so this checks the detectors, not the tracks: a rule
    whose category no detector can find is refused (live's version of ``check_rule_coverage``).
    An empty ``labels`` (only open-set detectors) refuses every rule, as they can't be checked.

    An empty state is allowed: frames pass through, and analysis failures still fail closed.
    """
    removed = sorted(
        track_id
        for track_id, spans in state.masks.items()
        if any(span.effect.type == "remove" for span in spans)
    )
    if removed:
        # F-16 fills a removed target's place from frames before and after it: a stream has no
        # frames after, and the per-frame path can't wait for them.
        raise UnsupportedEdit(
            f"live mode can't remove anyone (the timeline removes {', '.join(removed)}): filling "
            "their place needs the frames after it, which a stream doesn't have yet; undo it, or "
            "blur them, for live mode"
        )
    if state.masks:
        ids = ", ".join(sorted(state.masks))
        raise UnsupportedEdit(
            f"live mode applies standing rules only, but the timeline masks tracks by id ({ids}); "
            "tracks from an offline analysis don't exist in a live stream. Use a standing rule "
            "instead"
        )
    if state.cuts:
        raise UnsupportedEdit("live mode can't cut a stream: the timeline has cuts; remove them")
    if state.mutes or state.audio_filters:
        raise UnsupportedEdit(
            "live mode doesn't process audio yet: the timeline has mutes or audio filters; "
            "remove them for live mode"
        )
    if state.looks:
        raise UnsupportedEdit(
            "live mode can't apply generated looks yet (each batch runs in its own process); "
            "the timeline has some: undo them for live mode"
        )
    if state.background:
        # F-63's renderer path is per-frame and network-free, so this can lift once it's been run
        # live: the keep-region would come from the live tracks, like a rule's.
        raise UnsupportedEdit(
            "live mode doesn't change the background yet: the timeline has a background edit; "
            "undo it for live mode"
        )
    missing = sorted({r.category for r in state.rules} - labels)
    if missing:
        names = ", ".join(m.replace("_", " ") for m in missing)
        raise UnsupportedEdit(
            f"no detector for {names} is configured, so a live standing rule can't be checked; "
            "add a detector for it with --detectors"
        )


__all__ = ["check_live_rules", "rule_masker"]
