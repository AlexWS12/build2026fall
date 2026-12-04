"""The timeline's generated looks as one look for the renderer (F-65 phase 3, D-035).

``TimelineState.looks`` names code by its sha256; the code is kept in the project's
``generated/`` folder (``store``). ``project_look`` loads every look the timeline uses, checking
each one again (``store.load``: the bytes must hash to the name and pass ``check()``), and gives
``export(..., look=)`` one function that runs them in their order, each on the frames inside its
own range, each batch in its own sandboxed process (``run_frames``). A look that can't be loaded
fails the whole render before a frame is written: a look is never skipped.

The renderer draws the masks before and after this function (``render.export``), so no look can
un-mask anything.
"""

from collections.abc import Sequence
from pathlib import Path

import numpy as np

from vibe.contract import TimelineState
from vibe.modules.codegen.sandbox import CheckedCode, CodeFailed, run_frames
from vibe.modules.codegen.store import load


def load_looks(folder: Path, state: TimelineState) -> dict[str, CheckedCode]:
    """The checked code of every look in ``state``, by hash. Raises ``StoredCodeError`` for one
    that is missing, changed on disk, or no longer passes ``check()``."""
    codes: dict[str, CheckedCode] = {}
    for span in state.looks:
        if span.code_sha256 not in codes:
            codes[span.code_sha256] = load(folder, span.code_sha256).code
    return codes


def timeline_look(state: TimelineState, codes: dict[str, CheckedCode]):  # -> vibe.render.Look
    """One look that runs every look of ``state`` in order on the frames each one covers, or
    None when the timeline has none. ``codes``: from ``load_looks``."""
    if not state.looks:
        return None
    missing = sorted({s.code_sha256 for s in state.looks} - set(codes))
    if missing:  # a caller's bug: never run a timeline with a look left out
        raise ValueError(f"no code given for the looks {', '.join(m[:12] for m in missing)}")
    spans = list(state.looks)

    def look(frames: Sequence[tuple[np.ndarray, float]]) -> list[np.ndarray]:
        images = [image for image, _ in frames]
        times = [t for _, t in frames]
        for span in spans:
            inside = [i for i, t in enumerate(times) if span.contains(t)]
            if not inside:
                continue
            done = run_frames(codes[span.code_sha256], [(images[i], times[i]) for i in inside])
            if len(done) != len(inside):
                raise CodeFailed(f"look {span.code_sha256[:12]} returned the wrong frame count")
            for i, image in zip(inside, done, strict=True):
                images[i] = image
        return images

    return look


def project_look(folder: Path, state: TimelineState):  # -> vibe.render.Look | None
    """``timeline_look`` with the code loaded from ``folder`` (a project's ``generated/``)."""
    return timeline_look(state, load_looks(folder, state))
