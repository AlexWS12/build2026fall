"""Face embedders for identity (F-52): one face in, one unit-length vector out.

An embedder looks at a face box in one RGB frame and returns an L2-normalized embedding, or
``None`` when it can't find a usable face there (turned away, too small, landmarks not found).
``None`` is "unsure", so the track it came from stays masked.

- ``stub``: the mean colour of the box, as a vector. No model, no GPU; the tests draw coloured
  blocks as faces, so "red" is one person and "blue" another.
- ``sface``: SFace from the OpenCV Zoo (Apache 2.0, D-015). It needs YuNet's five landmarks to
  align the face, which ``YuNetDetector`` doesn't keep, so YuNet runs again on a crop around the
  box. Both run on the CPU through OpenCV.

Embeddings are biometric (D-017): they stay in memory on this machine. Only the enrolled
template is written, and only to the local identity folder (``vibe.modules.identity.template``).
"""

from pathlib import Path
from typing import Protocol

import numpy as np

from vibe.modules.vision.detection import Box, NotInstalled

CROP_MARGIN = 0.5
"""The crop YuNet looks at, around the face box, as a fraction of the box's size on each side."""

MIN_FACE_PIXELS = 24
CENTER_TOLERANCE = 0.25
"""How far from the box's centre, as a share of its width and height, the face YuNet finds in the
crop may be. Live face boxes are grown around the face (``grow=2.2``), so the box's own face sits
at its centre and a neighbour's is off to one side: a face found further out isn't this box's."""
"""A face box narrower or shorter than this (in pixels) is too small to embed: unsure."""


class Embedder(Protocol):
    name: str
    """Model and weights. Stored with a template, so a template is only matched by the embedder
    that made it (vectors from different models can't be compared)."""

    def embed(self, image: np.ndarray, box: Box) -> np.ndarray | None:
        """A unit-length embedding of the face in ``box`` (normalized) of an RGB ``uint8``
        frame, or ``None`` if there's no usable face there."""
        ...


def unit(vector: np.ndarray) -> np.ndarray | None:
    """``vector`` as float32 with length 1, or ``None`` for a zero (or non-finite) vector."""
    v = np.asarray(vector, dtype=np.float32).ravel()
    norm = float(np.linalg.norm(v))
    if not np.isfinite(norm) or norm == 0.0:
        return None
    return v / norm


def _pixels(box: Box, width: int, height: int) -> tuple[int, int, int, int]:
    x1, y1, x2, y2 = box
    return (
        max(0, int(x1 * width)),
        max(0, int(y1 * height)),
        min(width, int(np.ceil(x2 * width))),
        min(height, int(np.ceil(y2 * height))),
    )


class StubEmbedder:
    """The mean colour of the box. Two blocks of the same colour match; red and blue don't."""

    name = "stub-colour"

    def embed(self, image: np.ndarray, box: Box) -> np.ndarray | None:
        height, width = image.shape[:2]
        x1, y1, x2, y2 = _pixels(box, width, height)
        if x2 <= x1 or y2 <= y1:
            return None
        return unit(image[y1:y2, x1:x2].reshape(-1, 3).mean(axis=0))


class SFaceEmbedder:
    """YuNet (for the landmarks) and SFace, both through OpenCV, on the CPU."""

    def __init__(self, sface_weights: str, yunet_weights: str, threshold: float = 0.6) -> None:
        try:
            import cv2
        except ImportError as e:
            raise NotInstalled(f"sface needs `uv pip install opencv-python` ({e})") from e
        for what, path in (("sface", sface_weights), ("yunet", yunet_weights)):
            if not path or not Path(path).is_file():
                raise NotInstalled(
                    f"identity needs the {what} weights: run `uv run python -m vibe.modules "
                    f"download {what}` in backend/ (got {path!r})"
                )
        self._cv2 = cv2
        self._recognizer = cv2.FaceRecognizerSF.create(sface_weights, "")
        self._finder = cv2.FaceDetectorYN.create(yunet_weights, "", (320, 320), threshold, 0.3)
        self.name = f"sface-{Path(sface_weights).stem}"

    def embed(self, image: np.ndarray, box: Box) -> np.ndarray | None:
        height, width = image.shape[:2]
        x1, y1, x2, y2 = _pixels(box, width, height)
        if x2 - x1 < MIN_FACE_PIXELS or y2 - y1 < MIN_FACE_PIXELS:
            return None
        mx, my = int((x2 - x1) * CROP_MARGIN), int((y2 - y1) * CROP_MARGIN)
        cx1, cy1 = max(0, x1 - mx), max(0, y1 - my)
        cx2, cy2 = min(width, x2 + mx), min(height, y2 + my)
        crop = np.ascontiguousarray(image[cy1:cy2, cx1:cx2, ::-1])  # OpenCV wants BGR
        self._finder.setInputSize((cx2 - cx1, cy2 - cy1))
        _, faces = self._finder.detect(crop)
        if faces is None or len(faces) == 0:
            return None
        # The box's own face: the one face YuNet finds near the box's centre. None there (a
        # profile it can't align, with a neighbour's face in the margin), or more than one: unsure.
        # Taking any overlapping face could give a bystander's box the enrolled person's face.
        bcx, bcy = (x1 + x2) / 2 - cx1, (y1 + y2) / 2 - cy1
        tol_x, tol_y = (x2 - x1) * CENTER_TOLERANCE, (y2 - y1) * CENTER_TOLERANCE
        centred = [
            row
            for row in faces
            if abs(float(row[0]) + float(row[2]) / 2 - bcx) <= tol_x
            and abs(float(row[1]) + float(row[3]) / 2 - bcy) <= tol_y
        ]
        if len(centred) != 1:
            return None
        best = centred[0]
        aligned = self._recognizer.alignCrop(crop, best)
        return unit(self._recognizer.feature(aligned))


EMBEDDERS = ("stub", "sface")


def make_embedder(name: str) -> Embedder:
    """``stub``, or ``sface`` with the downloaded ``@sface`` and ``@yunet`` weights. Raises
    ``ValueError`` for an unknown name and ``NotInstalled`` when weights are missing."""
    if name == "stub":
        return StubEmbedder()
    if name == "sface":
        from vibe.modules.download import manifest, model_path

        entries = manifest()
        return SFaceEmbedder(str(model_path(entries["sface"])), str(model_path(entries["yunet"])))
    raise ValueError(f"unknown embedder {name!r}; known: {', '.join(EMBEDDERS)}")


__all__ = ["EMBEDDERS", "Embedder", "SFaceEmbedder", "StubEmbedder", "make_embedder", "unit"]
