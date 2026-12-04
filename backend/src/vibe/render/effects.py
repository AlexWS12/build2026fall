"""The three ways to hide a target: blur, pixelate and a solid black box. Pure numpy. (The fourth
effect, ``remove``, fills the target's place with the background, ``render.remove``; wherever it
can't, ``apply_effect`` covers the target with the strongest blur.)

Sizes scale with the target's shorter side, so a face far away and one close up are hidden
alike. Every effect has a floor: even strength 0 has to hide what's under it.

Blur is the slow one, so a large region is blurred at reduced resolution: shrunk by averaging
blocks, blurred there, then stretched back to full size with bilinear interpolation. The
result is a little softer than a full-resolution blur on smooth pictures, and on textured ones it
removes at least as much detail as the full-resolution blur does; the tests check both. It is
several times faster on large boxes; ``python -m vibe.benchmark.blur`` measures the speed.
"""

import math

import numpy as np

from vibe.contract import Effect
from vibe.render.errors import RenderError
from vibe.render.geometry import Rect

DEFAULT_STRENGTH = 0.5
"""What ``strength: null`` means."""

BLUR_RADIUS = (0.2, 0.5)
"""Blur radius as a fraction of the target's shorter side, at strength 0 and at 1."""

BLUR_PASSES = 3
"""Box blurs in a row. Three look close to a Gaussian blur."""

BLUR_SMALL_SIDE = 48
"""Target shorter side, in pixels, of the image a blur is computed on. A region is shrunk by
``blur_factor`` so that it lands near this size: a 720p person box (200 px tall) is blurred
as a 50 px image, whatever its size. Regions below about 72 px are blurred at full resolution."""

PIXELATE_BLOCKS = (8, 3)
"""Blocks across the target's shorter side, at strength 0 and at 1 (fewer is coarser)."""


def apply_effect(
    image: np.ndarray, rect: Rect, effect: Effect, where: np.ndarray | None = None
) -> None:
    """Hide ``rect`` of ``image`` (height, width, channels) in place.

    With ``where`` (a boolean array the shape of ``rect``), the effect is worked out over the
    whole rect, so its size and look match the box's, but only the pixels set in ``where``
    change: a shape mask (F-15).
    """
    x1, y1, x2, y2 = rect
    if x2 <= x1 or y2 <= y1:
        return
    region = image[y1:y2, x1:x2]
    if where is not None and where.shape != region.shape[:2]:
        raise RenderError(f"mask shape {where.shape} doesn't match the region {region.shape[:2]}")
    strength = DEFAULT_STRENGTH if effect.strength is None else effect.strength
    match effect.type:
        case "box":
            hidden = np.zeros_like(region)
        case "pixelate":
            hidden = _pixelate(region, strength)
        case "blur":
            hidden = _blur(region, strength)
        case "remove":
            # F-16: filling a removed target's place with the background needs the clip around
            # the frame (render.remove); here, as anywhere it can't be done, the target is
            # covered instead, with the strongest blur (privacy fails closed).
            hidden = _blur(region, 1.0)
        case _:
            raise RenderError(f"unknown effect {effect.type!r}")
    if where is None:
        region[...] = hidden
    else:
        region[where] = hidden[where]


def _lerp(ends: tuple[float, float], strength: float) -> float:
    return ends[0] + (ends[1] - ends[0]) * strength


def _pixelate(region: np.ndarray, strength: float) -> np.ndarray:
    """Each block becomes its average color."""
    h, w = region.shape[:2]
    size = max(2, math.ceil(min(h, w) / _lerp(PIXELATE_BLOCKS, strength)))
    # Pad to whole blocks with the edge pixels, average each block, then crop back.
    padded = np.pad(region, ((0, -h % size), (0, -w % size), (0, 0)), mode="edge")
    ph, pw = padded.shape[:2]
    blocks = padded.reshape(ph // size, size, pw // size, size, -1).mean(axis=(1, 3))
    out = np.repeat(np.repeat(blocks, size, axis=0), size, axis=1)[:h, :w]
    return np.rint(out).astype(region.dtype)


def blur_factor(short_side: int) -> int:
    """How many pixels of the region become one pixel of the image that gets blurred.

    ``BLUR_SMALL_SIDE`` decides it: 200 px gives 4, so the blurred image is 50 px on that side.
    Returns 1 (full resolution) for small regions.
    """
    return max(1, round(short_side / BLUR_SMALL_SIDE))


def _blur(region: np.ndarray, strength: float) -> np.ndarray:
    """A box blur, run ``BLUR_PASSES`` times, computed in float32.

    Large regions are blurred at reduced resolution (see ``blur_factor``): block-average down by
    ``k``, blur with radius/k, then bilinear-upsample to the region's exact size. Small regions
    are blurred at full resolution. Only pixels inside the region are used, extended at its
    edges, so nothing outside the target leaks in or changes.
    """
    h, w = region.shape[:2]
    radius = max(2, round(min(h, w) * _lerp(BLUR_RADIUS, strength)))
    return blur_pixels(region, radius, blur_factor(min(h, w)))


def blur_pixels(region: np.ndarray, radius: int, k: int) -> np.ndarray:
    """``region`` blurred with a ``radius`` in pixels, computed at 1/``k`` resolution (``k`` = 1:
    full resolution). Also the background blur's (F-63, ``render.background``)."""
    h, w = region.shape[:2]
    if k == 1:
        out = _blur_passes(region.astype(np.float32), radius)
    else:
        small = _block_average(region.astype(np.float32), k)
        small = _blur_passes(small, max(2, round(radius / k)))
        out = _upsample_bilinear(small, h, w, k)
    return np.clip(np.rint(out), 0, 255).astype(region.dtype)


def _blur_passes(a: np.ndarray, radius: int) -> np.ndarray:
    """``BLUR_PASSES`` separable box blurs (rows, then columns) of a float32 image."""
    out = a
    for _ in range(BLUR_PASSES):
        out = _box_blur_rows(out, radius)
        out = _box_blur_rows(out.transpose(1, 0, 2), radius).transpose(1, 0, 2)
    return out


def _box_blur_rows(a: np.ndarray, radius: int) -> np.ndarray:
    """Average each pixel with ``radius`` pixels above and below it (a running sum)."""
    padded = np.pad(a, ((radius + 1, radius), (0, 0), (0, 0)), mode="edge")
    sums = np.cumsum(padded, axis=0)
    width = 2 * radius + 1
    return (sums[width:] - sums[:-width]) / np.float32(width)


def _block_average(region: np.ndarray, k: int) -> np.ndarray:
    """Shrink by ``k``: each k × k block becomes its average. Pads to whole blocks with the
    edge pixels, as ``_pixelate`` does, so the result covers the region (rounded up)."""
    h, w = region.shape[:2]
    padded = np.pad(region, ((0, -h % k), (0, -w % k), (0, 0)), mode="edge")
    ph, pw, channels = padded.shape
    # Two contiguous sums (rows of blocks, then columns of blocks) are about 2.5x faster than a
    # mean over two axes of a 5-D view.
    rows = padded.reshape(ph // k, k, pw, channels).sum(axis=1)
    return rows.reshape(ph // k, pw // k, k, channels).sum(axis=2) / np.float32(k * k)


def _upsample_bilinear(small: np.ndarray, h: int, w: int, k: int) -> np.ndarray:
    """Stretch ``small`` (each pixel covers a k × k block) back to h × w, bilinearly.

    Pixel centres line up with the block centres, so a block's average lands at its middle.
    Edge pixels are held rather than extrapolated."""
    rows_lo, rows_hi, rows_f = _axis_weights(h, small.shape[0], k)
    cols_lo, cols_hi, cols_f = _axis_weights(w, small.shape[1], k)
    rows = small[rows_lo] * (1 - rows_f)[:, None, None] + small[rows_hi] * rows_f[:, None, None]
    return rows[:, cols_lo] * (1 - cols_f)[None, :, None] + rows[:, cols_hi] * cols_f[None, :, None]


def _axis_weights(out_len: int, in_len: int, k: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For each output pixel along one axis: the two input pixels around it and the weight of
    the second one (0 to 1)."""
    pos = np.clip((np.arange(out_len) + 0.5) / k - 0.5, 0, in_len - 1)
    lo = np.floor(pos).astype(np.intp)
    hi = np.minimum(lo + 1, in_len - 1)
    return lo, hi, (pos - lo).astype(np.float32)
