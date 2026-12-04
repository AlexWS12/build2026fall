"""Removing a target (F-16, D-038): its place filled with the background, for a camera that
stands still. Classical and CPU only: no model, no network.

Two halves:

- **Pre-pass, before the export writes anything** (``build_plates``): the clip is cut into
  ``CHUNK_SECONDS`` chunks, and for each chunk where something is removed, a **background
  plate** is worked out from frames sampled every ``SAMPLE_SECONDS`` up to ``WINDOW_SECONDS``
  either side of it: per pixel, the median of the samples where **no track at all** covers that
  pixel (every track's box, padded ``EXCLUDE_PADDING``, over the window a standing rule uses),
  so a plate never holds a detected person, face or plate, removed or not. Only the area around
  the removed targets is kept (``CROP_PADDING``). Where no sample is clean (a target that never
  moves) the hole is inpainted (OpenCV's Telea, when ``cv2`` is installed: the ``vision``
  extra); without OpenCV it stays a hole. The pre-pass also checks the camera: if the samples
  differ from their median by more than ``MOTION_LIMIT`` grey levels outside every track
  (``MOTION_BLOCK``-pixel blocks), the camera moves in that chunk and its plate isn't used.
  Plates can be saved and loaded (``save_plates`` / ``load_plates``), keyed by ``plates_key``
  (the video's frames, the removed targets, every track), like the other caches.
- **Per frame** (``FrameRenderer``): a removed target's region (its F-15 shape where one fits,
  else its padded box) is filled from the plate of the frame's chunk. **Privacy fails closed:**
  no plate, a moving camera, or any pixel of the region with no background (never seen empty and
  not inpainted) and the target is covered instead, by its whole padded box, with the ``remove``
  effect's cover (``effects.apply_effect``: the strongest blur), and the export lists it.

The numbers are starting points, not measured.
"""

import json
import logging
import math
import os
import tempfile
from bisect import bisect_right
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from vibe.contract import TimelineState, Track
from vibe.contract.common import REMOVE_EFFECTS
from vibe.modules.cache import settings_digest
from vibe.render.geometry import HOLD_SECONDS, Rect, TrackPath, to_pixels
from vibe.video import FrameIndex, VideoReader

log = logging.getLogger(__name__)

PLATES_KIND = "plates"
"""The analysis cache kind plates are saved under (``cache/<sha256>/plates/<key>.npz``)."""

VERSION = 1
"""Bump when the plates this code makes change in a way ``plates_key``'s settings don't show."""

CHUNK_SECONDS = 2.0
"""Each plate serves this much of the clip."""

WINDOW_SECONDS = 2.0
"""Samples come from up to this far before and after a chunk: a person who walks through is
somewhere else in most of them."""

SAMPLE_SECONDS = 0.25
"""Time between two samples: (2 + 2 × 2) / 0.25 = 24 samples per plate."""

EXCLUDE_PADDING = 0.3
"""Every track's box grows by this (as a mask's padding does) when it's left out of a sample, so
the edges of a person never get into a plate."""

CROP_PADDING = 0.6
"""A plate covers the removed targets' boxes grown by this plus their effect's padding, so the
ring around a target that never moves (beyond ``EXCLUDE_PADDING``) is in it for inpainting."""

MOTION_BLOCK = 8
"""The camera check works on grey images shrunk by this (block averages)."""

MOTION_LIMIT = 4.0
"""The camera moves when a sample differs from the samples' median by more than this (grey
levels 0-255, the median over the pixels no track covers)."""

MIN_FREE_SHARE = 0.1
"""Under this share of a sample free of tracks, the camera can't be checked: counted as moving."""

INPAINT_RADIUS = 5
"""Pixels around each hole pixel that Telea inpainting looks at."""

CAMERA_MOVES = "camera moves: covered instead of removed"
NEVER_EMPTY = (
    "its place is never seen empty and inpainting needs OpenCV (the vision extra): "
    "covered instead of removed"
)
NO_PLATE = "no background worked out for this frame: covered instead of removed"
INPAINTED = "its place is never seen empty: part of it filled by inpainting"

FALLBACK_MESSAGES = frozenset({CAMERA_MOVES, NEVER_EMPTY, NO_PLATE, INPAINTED})
"""What the renderer reports about removals (``FrameRenderer.issues``)."""


@dataclass(frozen=True)
class Plate:
    """The background for one chunk of the clip, around the targets removed in it."""

    start: float
    end: float
    still: bool
    """False: the camera moves in this chunk, so nothing is filled from it."""
    rect: Rect
    """Where ``image`` sits in the frame, in pixels."""
    image: np.ndarray
    """(height, width, 3) uint8: the background, inpainted where ``inpainted``."""
    known: np.ndarray
    """(height, width) bool: at least one sample showed this pixel with no track on it."""
    inpainted: np.ndarray
    """(height, width) bool: filled by inpainting (never seen empty)."""


class Plates:
    """The plates of one clip, looked up by source time. Empty: nothing can be filled, so every
    removed target is covered (the export says so)."""

    def __init__(self, plates: Iterable[Plate] = ()) -> None:
        self._plates = sorted(plates, key=lambda p: p.start)
        self._starts = [p.start for p in self._plates]

    def __len__(self) -> int:
        return len(self._plates)

    def __iter__(self) -> Iterator[Plate]:
        return iter(self._plates)

    def at(self, t: float) -> Plate | None:
        """The plate for the frame shown at ``t``, if one was worked out."""
        i = bisect_right(self._starts, t) - 1
        if i < 0:
            return None
        plate = self._plates[i]
        return plate if t < plate.end else None


def fill(plate: Plate, image: np.ndarray, rect: Rect, where: np.ndarray | None = None) -> bool:
    """Fill ``rect`` of ``image`` (only the pixels set in ``where``, a bool array the rect's
    shape, if given) from ``plate``, in place. Returns whether inpainting was used.

    Raises ``LookupError``, with ``image`` unchanged, when any of those pixels has no background:
    outside the plate, or never seen empty and not inpainted. The caller covers the target then.
    """
    x1, y1, x2, y2 = rect
    px1, py1, px2, py2 = plate.rect
    if x2 <= x1 or y2 <= y1:
        return False
    if x1 < px1 or y1 < py1 or x2 > px2 or y2 > py2:
        raise LookupError("the region is outside the plate")
    if where is not None and where.shape != (y2 - y1, x2 - x1):
        raise ValueError(f"mask shape {where.shape} doesn't match the region")
    rows, cols = slice(y1 - py1, y2 - py1), slice(x1 - px1, x2 - px1)
    need = np.ones((y2 - y1, x2 - x1), dtype=bool) if where is None else where
    inpainted = plate.inpainted[rows, cols]
    if not (plate.known[rows, cols] | inpainted)[need].all():
        raise LookupError("part of the region was never seen without a track on it")
    region = image[y1:y2, x1:x2]
    region[need] = plate.image[rows, cols][need]
    return bool(inpainted[need].any())


# --- Pre-pass -------------------------------------------------------------------------------


def removed_targets(state: TimelineState) -> dict[str, list[tuple[float, float | None, float]]]:
    """Track id -> each span it's removed over: (start, end, the effect's padding)."""
    found: dict[str, list[tuple[float, float | None, float]]] = {}
    for track_id, spans in state.masks.items():
        for span in spans:
            if span.effect.type in REMOVE_EFFECTS:
                found.setdefault(track_id, []).append((span.start, span.end, span.effect.padding))
    return found


def has_removals(state: TimelineState) -> bool:
    return bool(removed_targets(state))


def plates_key(video_sha256: str, state: TimelineState, tracks: Sequence[Track]) -> str:
    """A cache key for the plates of this video, these removals and these tracks: any change in
    what's removed when, or in any track (they're all left out of the samples), makes a new one."""
    settings = {
        "video": video_sha256,
        "removed": removed_targets(state),
        "tracks": [t.model_dump(mode="json") for t in sorted(tracks, key=lambda t: t.track_id)],
        "numbers": [
            CHUNK_SECONDS,
            WINDOW_SECONDS,
            SAMPLE_SECONDS,
            EXCLUDE_PADDING,
            CROP_PADDING,
            MOTION_BLOCK,
            MOTION_LIMIT,
            MIN_FREE_SHARE,
            INPAINT_RADIUS,
        ],
        "inpaint": _inpainter_name(),
    }
    return f"plates-{settings_digest({'version': VERSION, 'settings': settings})}"


@dataclass
class _Chunk:
    start: float
    end: float
    rect: Rect
    samples: list[int]
    """Frame numbers sampled for it, in order."""
    crops: list[np.ndarray]
    covered: list[np.ndarray]
    greys: list[np.ndarray]
    grey_covered: list[np.ndarray]


def build_plates(
    source: str | Path,
    state: TimelineState,
    tracks: Iterable[Track],
    index: FrameIndex | None = None,
) -> Plates:
    """Work out the plates for every chunk where ``state`` removes something (see the module).

    Reads the frames it samples from ``source`` once, in order; only the areas around the
    removed targets (and small grey copies for the camera check) are kept in memory.
    """
    removed = removed_targets(state)
    if not removed:
        return Plates()
    tracks = list(tracks)
    index = index if index is not None else FrameIndex.build(source)
    times = index.times
    end = index.end
    paths: dict[str, list[TrackPath]] = {}
    for track in tracks:
        paths.setdefault(track.track_id, []).append(TrackPath(track))
    all_paths = [
        (track.keyframes[0].t - HOLD_SECONDS, track.keyframes[-1].t + HOLD_SECONDS, path, pad)
        for track, path, pad in (
            (t, TrackPath(t), _exclude_padding(t.track_id, removed)) for t in tracks
        )
    ]
    with VideoReader(source, index=index) as reader:
        if len(reader) == 0:
            return Plates()
        height, width = reader.read(0).image.shape[:2]
        chunks = _chunks(removed, paths, times, end, width, height)
        if not chunks:
            return Plates()
        wanted = sorted({n for c in chunks for n in c.samples})
        last_use = {k: c.samples[-1] for k, c in enumerate(chunks)}
        plates: list[Plate] = []
        done: set[int] = set()
        for n in wanted:
            frame = reader.read(n)
            covered = _covered(all_paths, frame.time, width, height)
            grey, grey_covered = _small_grey(frame.image, covered)
            for k, chunk in enumerate(chunks):
                if k in done or n not in chunk.samples:
                    continue
                x1, y1, x2, y2 = chunk.rect
                chunk.crops.append(frame.image[y1:y2, x1:x2].copy())
                chunk.covered.append(covered[y1:y2, x1:x2].copy())
                chunk.greys.append(grey)
                chunk.grey_covered.append(grey_covered)
            for k, chunk in enumerate(chunks):
                if k not in done and last_use[k] <= n:
                    plates.append(_plate(chunk))
                    done.add(k)
                    chunk.crops, chunk.covered, chunk.greys, chunk.grey_covered = [], [], [], []
    moving = sum(not p.still for p in plates)
    log.info("remove: %d plates (%d with the camera moving)", len(plates), moving)
    return Plates(plates)


def _exclude_padding(track_id: str, removed: dict[str, list[tuple]]) -> float:
    """How much a track's box grows when it's left out of a sample: ``EXCLUDE_PADDING``, or more
    for a removed target masked with more padding than that."""
    pads = [pad for _, _, pad in removed.get(track_id, [])]
    return max([EXCLUDE_PADDING, *(p + 0.15 for p in pads)])


def _chunks(
    removed: dict[str, list[tuple[float, float | None, float]]],
    paths: dict[str, list[TrackPath]],
    times: np.ndarray,
    end: float,
    width: int,
    height: int,
) -> list[_Chunk]:
    """The chunks a removal touches (a second of margin either side, for frames a span starts
    on), each with the area its plate covers and the frames it samples."""
    margin = 1.0
    wanted: dict[int, list[tuple[str, float]]] = {}
    for track_id, spans in removed.items():
        if track_id not in paths:
            continue  # no geometry: the renderer covers the whole frame
        for start, stop, pad in spans:
            lo = max(0.0, start - margin)
            hi = min(end, (end if stop is None else stop) + margin)
            for k in range(int(lo // CHUNK_SECONDS), int(math.ceil(hi / CHUNK_SECONDS))):
                wanted.setdefault(k, []).append((track_id, pad))
    chunks = []
    for k in sorted(wanted):
        start, stop = k * CHUNK_SECONDS, min(end, (k + 1) * CHUNK_SECONDS)
        if stop <= start:
            continue
        frames = times[(times >= start) & (times < stop)]
        rect = _crop(wanted[k], paths, frames, width, height)
        if rect is None:
            continue
        samples = _samples(start, stop, times, end)
        chunks.append(_Chunk(start, stop, rect, samples, [], [], [], []))
    return chunks


def _crop(
    targets: list[tuple[str, float]],
    paths: dict[str, list[TrackPath]],
    frames: np.ndarray,
    width: int,
    height: int,
) -> Rect | None:
    """The smallest rect holding every removed target's padded box on every frame of a chunk."""
    rects = []
    for track_id, pad in targets:
        for path in paths[track_id]:
            for t in frames:
                box = path.at(float(t))
                rects.append(
                    to_pixels(box.box, pad + box.extra_padding + CROP_PADDING, width, height)
                )
    if not rects:
        return None
    x1, y1 = min(r[0] for r in rects), min(r[1] for r in rects)
    x2, y2 = max(r[2] for r in rects), max(r[3] for r in rects)
    return (x1, y1, x2, y2) if x2 > x1 and y2 > y1 else None


def _samples(start: float, stop: float, times: np.ndarray, end: float) -> list[int]:
    """Frame numbers shown at every ``SAMPLE_SECONDS`` within ``WINDOW_SECONDS`` of a chunk."""
    lo, hi = max(0.0, start - WINDOW_SECONDS), min(end, stop + WINDOW_SECONDS)
    grid = np.arange(math.ceil(lo / SAMPLE_SECONDS), math.ceil(hi / SAMPLE_SECONDS))
    shown = np.searchsorted(times, grid * SAMPLE_SECONDS, side="right") - 1
    return sorted({max(0, int(n)) for n in shown})


def _covered(
    tracks: list[tuple[float, float, TrackPath, float]], t: float, width: int, height: int
) -> np.ndarray:
    """(height, width) bool: where any track counting at ``t`` is, by its padded box."""
    covered = np.zeros((height, width), dtype=bool)
    for lo, hi, path, pad in tracks:
        if not lo <= t <= hi:
            continue
        box = path.at(max(t, lo))
        x1, y1, x2, y2 = to_pixels(box.box, pad + box.extra_padding, width, height)
        covered[y1:y2, x1:x2] = True
    return covered


def _small_grey(image: np.ndarray, covered: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The frame in grey, shrunk by ``MOTION_BLOCK``, and which of its blocks any track touches."""
    b = MOTION_BLOCK
    h, w = (image.shape[0] // b) * b, (image.shape[1] // b) * b
    if h == 0 or w == 0:
        return np.zeros((0, 0), np.float32), np.zeros((0, 0), bool)
    grey = image[:h, :w].astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
    small = grey.reshape(h // b, b, w // b, b).mean(axis=(1, 3))
    touched = covered[:h, :w].reshape(h // b, b, w // b, b).any(axis=(1, 3))
    return small, touched


def _camera_still(greys: list[np.ndarray], covered: list[np.ndarray]) -> bool:
    """Whether every sample matches the samples' median outside the tracks (see the module)."""
    if len(greys) < 2 or greys[0].size == 0:
        return True
    stack = np.stack(greys)
    median = np.median(stack, axis=0)
    for grey, touched in zip(greys, covered, strict=True):
        free = ~touched
        if free.mean() < MIN_FREE_SHARE:
            return False
        if float(np.median(np.abs(grey - median)[free])) > MOTION_LIMIT:
            return False
    return True


def _plate(chunk: _Chunk) -> Plate:
    """The per-pixel median of the clean samples, inpainted where there were none."""
    stack = np.stack(chunk.crops).astype(np.uint16)  # (n, h, w, 3)
    covered = np.stack(chunk.covered)  # (n, h, w)
    stack[covered] = 256  # sorts after every real value
    stack.sort(axis=0)
    clean = (~covered).sum(axis=0)
    middle = np.maximum(clean - 1, 0) // 2  # the lower median of the clean samples
    image = np.take_along_axis(stack, middle[None, :, :, None], axis=0)[0]
    known = clean > 0
    image[~known] = 0
    image = image.astype(np.uint8)
    inpainted = np.zeros_like(known)
    hole = ~known
    if hole.any() and known.any():
        filled = inpaint(image, hole)
        if filled is not None:
            image, inpainted = filled, hole
    still = _camera_still(chunk.greys, chunk.grey_covered)
    return Plate(chunk.start, chunk.end, still, chunk.rect, image, known, inpainted)


def _cv2() -> Any:
    """OpenCV, or None when it isn't installed (it's in the ``vision`` extra, not the base)."""
    try:
        import cv2
    except ImportError:
        return None
    return cv2


def _inpainter_name() -> str:
    cv2 = _cv2()
    return f"telea-{cv2.__version__}" if cv2 is not None else "none"


def inpaint(image: np.ndarray, hole: np.ndarray) -> np.ndarray | None:
    """``image`` with ``hole`` (bool) filled from around it (OpenCV's Telea), or None without
    OpenCV: the hole then stays one, and whatever needs it is covered."""
    cv2 = _cv2()
    if cv2 is None:
        return None
    mask = hole.astype(np.uint8) * 255
    return cv2.inpaint(np.ascontiguousarray(image), mask, INPAINT_RADIUS, cv2.INPAINT_TELEA)


# --- Cache ----------------------------------------------------------------------------------


def save_plates(path: Path, plates: Plates) -> None:
    """Write ``plates`` to ``path`` (.npz) atomically."""
    arrays: dict[str, np.ndarray] = {}
    meta = []
    for i, p in enumerate(plates):
        meta.append({"start": p.start, "end": p.end, "still": p.still, "rect": list(p.rect)})
        arrays[f"image_{i}"] = p.image
        arrays[f"known_{i}"] = p.known
        arrays[f"inpainted_{i}"] = p.inpainted
    arrays["meta"] = np.array(json.dumps({"version": VERSION, "plates": meta}))
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.", suffix=".npz")
    try:
        with os.fdopen(fd, "wb") as f:
            np.savez_compressed(f, **arrays)
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def load_plates(path: Path) -> Plates | None:
    """The plates saved at ``path``, or None if there are none or they can't be read (they're
    then worked out again)."""
    if not path.exists():
        return None
    try:
        with np.load(path, allow_pickle=False) as data:
            meta = json.loads(str(data["meta"]))
            if meta.get("version") != VERSION:
                return None
            return Plates(
                Plate(
                    float(m["start"]),
                    float(m["end"]),
                    bool(m["still"]),
                    tuple(int(v) for v in m["rect"]),  # type: ignore[arg-type]
                    data[f"image_{i}"],
                    data[f"known_{i}"],
                    data[f"inpainted_{i}"],
                )
                for i, m in enumerate(meta["plates"])
            )
    except (OSError, ValueError, KeyError) as e:
        log.warning("remove: can't read the plates at %s (%s); working them out again", path, e)
        return None
