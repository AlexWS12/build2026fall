"""How loud a video is over time, for ``find_silences`` ("cut the silences").

    audio track ──► RMS per 20 ms hop, in dBFS ──► analysis cache ──► find_silences

Plain signal maths with numpy, no model, so it runs the same on every machine and needs no
``stub`` / ``local`` / ``remote`` backend: it is deterministic and quick (one pass over the audio
at 16 kHz). The levels are cached per video (``cache/<sha256>/loudness/``), so a second request
reads a small JSON file instead of decoding again.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from vibe.contract import TimelineState
from vibe.modules.cache import ModuleError, cache_key, read_json, write_json
from vibe.storage import Project, Storage, VideoRef
from vibe.toolbox.context import LoudnessError
from vibe.video import NoAudioStream, VideoError, iter_audio_chunks

logger = logging.getLogger(__name__)

HOP_S = 0.02
"""Seconds per level: short enough to find a pause's edges, long enough to keep the cache small
(50 numbers a second)."""
SAMPLE_RATE = 16000
SILENT_DBFS = -120.0
"""The level of digital silence (RMS 1e-6), so the cache holds no ``-inf``."""
KIND = "loudness"
KEY = cache_key("rms-20ms", 1, {"hop": HOP_S, "sample_rate": SAMPLE_RATE})


def measure_levels(path: str, hop: float = HOP_S) -> list[float]:
    """The file's sound level per ``hop`` seconds from time 0, in dBFS (mono RMS, one decimal).

    Raises ``NoAudioStream`` if it has no audio, and the video layer's errors if it can't be read.
    """
    size = round(hop * SAMPLE_RATE)
    levels: list[float] = []
    leftover = np.zeros(0, np.float32)
    # Whole hops per chunk, so no hop straddles two chunks.
    for chunk in iter_audio_chunks(path, chunk_seconds=hop * 50, sample_rate=SAMPLE_RATE):
        samples = np.concatenate([leftover, chunk.samples.astype(np.float32)])
        whole = len(samples) // size * size
        if whole:
            levels.extend(_db(samples[:whole].reshape(-1, size)))
        leftover = samples[whole:]
    if len(leftover):
        levels.extend(_db(leftover.reshape(1, -1)))
    return levels


def _db(hops: np.ndarray) -> list[float]:
    rms = np.sqrt(np.mean(np.square(hops, dtype=np.float64), axis=1))
    db = 20 * np.log10(np.maximum(rms, 10 ** (SILENT_DBFS / 20)))
    return [round(float(x), 1) for x in db]


def video_levels(storage: Storage, video: VideoRef) -> list[float]:
    """``measure_levels`` for a stored video, from the analysis cache or measured and cached now.

    A cache file in another shape raises ``ModuleError`` naming it, like every cache: delete it
    to redo. It is never replaced silently.
    """
    data = read_json(storage, video.sha256, KIND, KEY)
    if data is not None:
        if (
            not isinstance(data, dict)
            or data.get("hop") != HOP_S
            or not isinstance(data.get("db"), list)
            or not all(isinstance(x, int | float) for x in data["db"])
        ):
            path = storage.cache_path(video.sha256, KIND, KEY)
            raise ModuleError(f"cached loudness {path} isn't in the expected shape; delete it")
        return [float(x) for x in data["db"]]
    levels = measure_levels(str(storage.video_path(video)))
    write_json(storage, video.sha256, KIND, KEY, {"hop": HOP_S, "db": levels})
    return levels


def project_levels(
    storage: Storage, project: Project, state: TimelineState | None = None
) -> list[float]:
    """The project's levels in project time. A multi-clip project (F-62) puts each clip's levels
    where the clip plays now, so a reorder never measures again; a clip with no sound (a photo)
    is silence. Raises ``NoAudioStream`` if no clip in play has sound."""
    state = state if state is not None else project.state()
    if not state.clips:
        return video_levels(storage, project.info.video)
    levels: list[float] = []
    heard = False
    for span in state.clips:
        start = round(span.start / HOP_S)
        length = max(0, round(span.end / HOP_S) - start)
        try:
            part = video_levels(storage, project.info.clip(span.clip_id).video)
            heard = True
        except NoAudioStream:
            part = []
        levels.extend([SILENT_DBFS] * (start - len(levels)))
        del levels[start:]
        levels.extend((part + [SILENT_DBFS] * length)[:length])
    if not heard:
        raise NoAudioStream("no clip in this project has sound")
    return levels


@dataclass
class ProjectLoudness:
    """``ToolContext.loudness`` for a stored project: measured (or read from the cache) only
    when ``find_silences`` asks, so every other request decodes no audio."""

    storage: Storage
    project: Project
    state: TimelineState | None = None
    _levels: Sequence[float] | None = field(default=None, init=False, repr=False)

    def levels(self) -> tuple[float, Sequence[float]]:
        if self._levels is None:
            try:
                self._levels = project_levels(self.storage, self.project, self.state)
            except NoAudioStream:
                raise LoudnessError("it has no sound") from None
            except (VideoError, ModuleError, OSError) as exc:
                # Fixed text for the user: the errors themselves name files on the server.
                logger.warning(
                    "loudness for project %s can't be measured: %s", self.project.id, exc
                )
                raise LoudnessError("its sound can't be read") from None
        return HOP_S, self._levels
