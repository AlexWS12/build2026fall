"""Photos as one-frame videos (F-60): a JPEG, PNG or WebP becomes a one-frame H.264 MP4.

Everything downstream (probe, analysis, masks, the renderer, export) works on videos, so a photo
is converted once, when it's added, and from then on it's an ordinary clip. The frame is turned
the way the photo's EXIF orientation says, so a portrait shot stays portrait, and encoded with the
renderer's own BT.709 settings. Exports of a photo are one-frame MP4s like any other export.

Which formats, and why the others are refused:

- JPEG (including the MPO kind some cameras write: its first picture is the photo), PNG, WebP.
- HEIC and camera RAW need decoders Pillow doesn't ship; export a JPEG from the phone or editor.
- SVG is a drawing, not pixels. GIF and animated WebP are several frames, not a photo.

Photos larger than ``MAX_SIDE`` on their long side are scaled down to fit (``PhotoInfo.scaled``
says so), which keeps the video playable in a browser and analysis quick.

Not imported by ``vibe.video`` itself: it uses the renderer's encoder, which imports this package.
"""

from fractions import Fraction
from pathlib import Path

import av.error
import numpy as np
from PIL import ExifTags, Image, ImageOps, UnidentifiedImageError

from vibe.contract.common import Model
from vibe.render.export import add_video_stream, encodable_size, to_bt709

PHOTO_FPS = Fraction(30, 1)
"""The one frame lasts 1/30 s, like a frame of 30 fps video."""

MAX_SIDE = 4096
"""Longest side kept, in pixels; bigger photos are scaled down to fit."""

FORMATS = frozenset({"JPEG", "MPO", "PNG", "WEBP"})
"""Pillow's names for the formats accepted."""

_REFUSED = {
    "HEIC": "HEIC photos aren't supported: export the photo as a JPEG first",
    "RAW": "camera RAW files aren't supported: export a JPEG, PNG or WebP from your editor",
    "SVG": "SVG is a drawing, not a photo: export it as a PNG first",
    "GIF": "GIF isn't supported (it's often animated): use a JPEG, PNG or WebP",
}

_RAW_SUFFIXES = frozenset(
    {".3fr", ".arw", ".cr2", ".cr3", ".crw", ".dng", ".erf", ".kdc", ".mrw", ".nef", ".nrw",
     ".orf", ".pef", ".raf", ".raw", ".rw2", ".sr2", ".srf", ".srw", ".x3f"}
)  # fmt: skip
_HEIC_BRANDS = frozenset({b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1"})


class ImageError(Exception):
    """Base class for every photo error."""


class UnsupportedImage(ImageError):
    """A picture in a format that isn't accepted (HEIC, RAW, SVG, GIF, animated...)."""


class UnreadableImage(ImageError):
    """The file isn't a picture that can be read: empty, corrupt, truncated, or not an image."""


class PhotoInfo(Model):
    format: str
    """Pillow's name for the source format, e.g. ``JPEG``."""
    source_width: int
    source_height: int
    """As stored in the file, before the EXIF orientation is applied."""
    width: int
    height: int
    """Of the video's frame: turned upright, scaled to ``MAX_SIDE``, and even (yuv420p)."""
    rotated: bool
    """Whether the EXIF orientation turned or flipped the picture."""
    scaled: bool
    fps: str
    """Exact, as a fraction string like the contract's, e.g. ``"30/1"``."""


def identify(path: str | Path) -> str | None:
    """The picture format of ``path`` (``JPEG``, ``GIF``, ``HEIC``, ``RAW``, ``SVG``...), or
    ``None`` when it isn't a picture. Looks at the content; the suffix only names camera RAW
    files that nothing can read. A missing file raises ``FileNotFoundError``."""
    path = Path(path)
    try:
        with Image.open(path) as image:
            return image.format
    except UnidentifiedImageError:
        pass
    except Image.DecompressionBombError:
        return "too large"
    with path.open("rb") as f:
        head = f.read(1024)
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in _HEIC_BRANDS:
            return "HEIC"
        if brand == b"crx ":  # Canon CR3
            return "RAW"
    if b"<svg" in head.lower():
        return "SVG"
    if path.suffix.lower() in _RAW_SUFFIXES:
        return "RAW"
    return None


def photo_to_video(source: str | Path, out_path: str | Path) -> PhotoInfo:
    """Write ``source``, a photo, as a one-frame MP4 at ``out_path``.

    Raises ``UnsupportedImage`` for a format that isn't accepted, ``UnreadableImage`` for a file
    that can't be read as a picture, ``ImageError`` if encoding fails, and ``FileNotFoundError``
    for a missing file. Nothing is left at ``out_path`` on failure.
    """
    source, out_path = Path(source), Path(out_path)
    if out_path.suffix.lower() != ".mp4":
        raise ImageError(f"photos become .mp4 videos, got {out_path.name}")
    pixels, info = _load(source)
    try:
        with av.open(str(out_path), "w", format="mp4", options={"movflags": "+faststart"}) as out:
            video = add_video_stream(out, PHOTO_FPS, info.width, info.height)
            frame = to_bt709(pixels)
            frame.pts = 0
            out.mux(video.encode(frame))
            out.mux(video.encode())
    except BaseException as e:
        out_path.unlink(missing_ok=True)
        if isinstance(e, av.error.FFmpegError):
            raise ImageError(f"encoding {source.name} failed: {e}") from e
        raise
    return info


def _load(path: Path) -> tuple[np.ndarray, PhotoInfo]:
    """The photo upright, scaled and cropped to an encodable size, as RGB, and its facts."""
    if path.stat().st_size == 0:
        raise UnreadableImage(f"{path.name} is empty")
    kind = identify(path)
    if kind in _REFUSED:
        raise UnsupportedImage(f"{path.name}: {_REFUSED[kind]}")
    if kind == "too large":
        raise UnsupportedImage(f"{path.name} has too many pixels to open safely")
    if kind is None:
        raise UnreadableImage(f"{path.name} isn't a picture that can be read")
    if kind not in FORMATS:
        raise UnsupportedImage(
            f"{path.name}: {kind} isn't supported (camera RAW files are often TIFF inside): "
            "use a JPEG, PNG or WebP"
        )
    try:
        with Image.open(path) as image:
            if kind != "MPO" and getattr(image, "n_frames", 1) > 1:
                raise UnsupportedImage(f"{path.name} is animated: use a still JPEG, PNG or WebP")
            source_size = image.size
            upright = ImageOps.exif_transpose(image)
            rotated = image.getexif().get(ExifTags.Base.Orientation, 1) != 1
            rgb = upright.convert("RGB")  # loads the pixels, so a truncated file fails here
    except (OSError, SyntaxError, ValueError) as e:
        raise UnreadableImage(f"{path.name} can't be read: {e}") from e
    scaled = max(rgb.size) > MAX_SIDE
    if scaled:
        rgb.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    width, height = encodable_size(*rgb.size)
    if not width or not height:
        raise UnsupportedImage(f"{path.name} is {rgb.width}×{rgb.height}: too small for a video")
    info = PhotoInfo(
        format=kind,
        source_width=source_size[0],
        source_height=source_size[1],
        width=width,
        height=height,
        rotated=rotated,
        scaled=scaled,
        fps=str(PHOTO_FPS),
    )
    return np.asarray(rgb)[:height, :width], info
