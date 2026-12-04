"""Burned-in captions (F-61): the caption cues drawn onto the exported frames.

Optional at export (``export(..., captions=cues)``); the default export draws nothing. The cues
are the same ones the ``.srt`` / ``.vtt`` files carry (``make_cues`` in output timing), so the
burn stays derived, not an op (D-024): nothing is stored and there is nothing to undo.

Each cue is drawn once with Pillow into a small RGBA patch: white text with a dark outline on a
translucent dark box, centred near the bottom, one line per cue line. The text height is a
fraction of the frame height, and shrinks when the widest line wouldn't fit the frame's width.
The patch is then blended onto every frame the cue covers with numpy.

The font is Pillow's built-in default (``ImageFont.load_default``): it ships inside Pillow, so
no font file is needed or committed. It covers Latin text; scripts it lacks (Chinese, Japanese,
...) draw as boxes.

Pure: no files, no network, no GPU. ``CaptionBurner.draw`` is a per-frame call, so live mode
could use it too.
"""

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from vibe.render.captions import Cue, cue_at

TEXT_HEIGHT = 0.055
"""Font size as a fraction of the frame height."""
MIN_FONT_SIZE = 10
"""Below this text is unreadable anyway; tiny frames get this size, clipped to the frame."""
BOTTOM_MARGIN = 0.06
"""Gap between the caption box and the bottom edge, as a fraction of the frame height."""
MAX_WIDTH = 0.92
"""The widest line may take this much of the frame's width before the text shrinks."""
LINE_SPACING = 0.2
"""Extra space between lines, as a fraction of the font size."""
BOX_ALPHA = 150
"""Opacity of the dark box behind the text (0-255)."""


@dataclass(frozen=True)
class _Patch:
    top: int
    left: int
    rgb: np.ndarray
    """Height x width x 3, float32."""
    alpha: np.ndarray
    """Height x width x 1, float32 in 0..1."""


class CaptionBurner:
    """Draws ``cues`` (in output time, in order) onto ``width`` x ``height`` RGB frames."""

    def __init__(self, cues: Sequence[Cue], width: int, height: int) -> None:
        self._cues = list(cues)
        self._width, self._height = width, height
        self._last: tuple[Cue, _Patch | None] | None = None

    def draw(self, image: np.ndarray, output_time: float) -> np.ndarray:
        """``image`` with the cue showing at ``output_time`` drawn on, or ``image`` itself when
        no cue shows. A drawn frame is a new array: the one given is never changed."""
        cue = cue_at(self._cues, output_time)
        if cue is None:
            return image
        patch = self._patch(cue)
        if patch is None:
            return image
        out = image.copy()
        h, w = patch.alpha.shape[:2]
        region = out[patch.top : patch.top + h, patch.left : patch.left + w].astype(np.float32)
        blended = patch.rgb * patch.alpha + region * (1.0 - patch.alpha)
        out[patch.top : patch.top + h, patch.left : patch.left + w] = np.clip(
            np.rint(blended), 0, 255
        ).astype(image.dtype)
        return out

    def _patch(self, cue: Cue) -> _Patch | None:
        # Cues come one after another, so one cached patch is enough.
        if self._last is None or self._last[0] is not cue:
            self._last = (cue, render_patch(cue.lines, self._width, self._height))
        return self._last[1]


def render_patch(lines: Sequence[str], width: int, height: int) -> _Patch | None:
    """The caption box for ``lines`` on a ``width`` x ``height`` frame, clipped to the frame,
    or None when there is no text."""
    lines = [line for line in lines if line.strip()]
    if not lines or width <= 0 or height <= 0:
        return None
    size = max(MIN_FONT_SIZE, round(height * TEXT_HEIGHT))
    font = _font(size)
    widest = max(_text_width(font, line) for line in lines)
    if widest > width * MAX_WIDTH and size > MIN_FONT_SIZE:
        size = max(MIN_FONT_SIZE, int(size * width * MAX_WIDTH / widest))
        font = _font(size)
    stroke = max(1, round(size / 14))
    pad = max(2, round(size * 0.35))
    gap = round(size * LINE_SPACING)
    # Every line gets the same height and baseline, measured on tall and deep letters.
    _, top_y, _, bottom_y = _text_box(font, "Ághjy", stroke)
    line_height = bottom_y - top_y
    boxes = [_text_box(font, line, stroke) for line in lines]
    text_w = max(x1 - x0 for x0, _, x1, _ in boxes)
    box_w = text_w + 2 * pad
    box_h = line_height * len(lines) + gap * (len(lines) - 1) + 2 * pad

    layer = Image.new("RGBA", (box_w, box_h), (0, 0, 0, BOX_ALPHA))
    pen = ImageDraw.Draw(layer)
    y = pad
    for line, (x0, _, x1, _) in zip(lines, boxes, strict=True):
        x = (box_w - (x1 - x0)) // 2 - x0
        pen.text(
            (x, y - top_y),
            line,
            font=font,
            fill=(255, 255, 255, 255),
            stroke_width=stroke,
            stroke_fill=(0, 0, 0, 255),
        )
        y += line_height + gap

    left = (width - box_w) // 2
    top = height - round(height * BOTTOM_MARGIN) - box_h
    return _clip(np.asarray(layer, dtype=np.float32), top, left, width, height)


def _clip(rgba: np.ndarray, top: int, left: int, width: int, height: int) -> _Patch | None:
    """The part of ``rgba`` placed at ``top``/``left`` that lands inside the frame."""
    y0, x0 = max(0, -top), max(0, -left)
    y1 = min(rgba.shape[0], height - top)
    x1 = min(rgba.shape[1], width - left)
    if y1 <= y0 or x1 <= x0:
        return None
    part = rgba[y0:y1, x0:x1]
    return _Patch(
        top=top + y0,
        left=left + x0,
        rgb=np.ascontiguousarray(part[..., :3]),
        alpha=np.ascontiguousarray(part[..., 3:4] / 255.0),
    )


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size=size)


def _text_width(font: ImageFont.FreeTypeFont | ImageFont.ImageFont, text: str) -> float:
    return font.getlength(text)


def _text_box(
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont, text: str, stroke: int
) -> tuple[int, int, int, int]:
    if isinstance(font, ImageFont.FreeTypeFont):
        x0, y0, x1, y1 = font.getbbox(text, stroke_width=stroke)
    else:  # Pillow built without FreeType: the small bitmap font, no outline in its box
        x0, y0, x1, y1 = font.getbbox(text)
        x0, y0, x1, y1 = x0 - stroke, y0 - stroke, x1 + stroke, y1 + stroke
    return int(x0), int(y0), int(x1), int(y1)
