"""Background edits (F-63): change everything in the frame except the people. Pure numpy.

The renderer (``FrameRenderer``) builds a **keep-region** per frame from the tracks labelled
like the edit's ``keep`` ("person"): each one's padded box, or its shape where a segmentation
mask fits (F-15), with the same window as a standing rule (``HOLD_SECONDS`` either side of the
track). Everything outside it gets the effect. Inside it the frame is left exactly as it was.

It is a look, not a privacy mask, so its failure mode is the other way round: whenever a shape
can't be used, the person's whole padded box is kept, which leaves a little more background as it
was around them. It draws after the masks, from the masked frame, so it never brings back a
masked pixel.

The numbers are starting points, not measured: a blur about as soft as a phone's portrait mode,
and a box padded like a mask's.
"""

import math

import numpy as np

from vibe.contract import BackgroundEffect
from vibe.render.effects import blur_pixels
from vibe.render.errors import RenderError

KEEP_PADDING = 0.15
"""Each kept person's box grows by this fraction of its size, as a mask's does by default: a
detector's box is tight, and cutting into someone's hair or hands looks worse than a little
unblurred background around them."""

BLUR_RADIUS = (0.01, 0.05)
"""Background blur radius as a fraction of the frame's shorter side, at strength 0 and at 1."""

DEFAULT_STRENGTH = 0.5
"""What ``strength: null`` means."""

BLUR_SMALL_RADIUS = 4
"""The blur is computed at reduced resolution, shrunk so its radius is about this many pixels
there (like the masks' blur, ``effects.blur_factor``), then stretched back."""


def rgb(color: str) -> tuple[int, int, int]:
    """``"#00b140"`` -> ``(0, 177, 64)``."""
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def background_radius(width: int, height: int, strength: float | None) -> int:
    """The background blur's radius in pixels for a frame this size."""
    s = DEFAULT_STRENGTH if strength is None else strength
    lo, hi = BLUR_RADIUS
    return max(2, round(min(width, height) * (lo + (hi - lo) * s)))


def apply_background(image: np.ndarray, keep: np.ndarray, effect: BackgroundEffect) -> None:
    """Change every pixel of ``image`` (height, width, channels) outside ``keep`` (a boolean
    array of the frame's height and width) in place; pixels inside ``keep`` stay as they are.

    The blur is worked out from the whole frame, so the background next to a person softens into
    them as a camera's would; only the background is written.
    """
    height, width = image.shape[:2]
    if keep.shape != (height, width):
        raise RenderError(f"keep-region {keep.shape} doesn't match the frame {(height, width)}")
    background = ~keep
    if not background.any():
        return
    match effect.type:
        case "color":
            assert effect.color is not None  # the contract requires it
            fill = np.array(rgb(effect.color), dtype=image.dtype)
            image[background] = fill[: image.shape[2]]
        case "blur":
            radius = background_radius(width, height, effect.strength)
            k = max(1, math.floor(radius / BLUR_SMALL_RADIUS))
            blurred = blur_pixels(image, radius, k)
            image[background] = blurred[background]
        case _:
            raise RenderError(f"unknown background effect {effect.type!r}")
