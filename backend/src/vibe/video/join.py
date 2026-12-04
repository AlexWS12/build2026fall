"""Multi-clip projects (F-62): join several clips, in order, into one video.

Everything downstream (analysis, masks, the renderer, export, the planner's times) works on one
source video, so a project made of several clips is joined once, when it's made, and from then
on the joined file is its video. Each clip's place in it (``ClipSpan``) is kept in the project,
so the UI can draw the boundaries and the planner can read "the second clip".

How clips that differ are made to fit, so the joined file plays as one video:

- **Picture:** the first clip sets the frame size and frame rate. A clip of another size is
  scaled to fit inside it and centred on black (letterboxed), never stretched or cropped. A clip
  at another frame rate is resampled to the first clip's: each output frame shows the clip's
  frame on screen at that moment.
- **Sound:** if any clip has sound, the joined file has stereo sound at the first sounding clip's
  rate; a clip without sound is silent for its length, and every clip's sound is cut or padded
  to the exact length of its picture, so sound never drifts across a boundary.
- **Photos** (F-60's one-frame videos) are shown for ``PHOTO_SECONDS``.

Encoded with the renderer's own H.264/AAC settings. Not imported by ``vibe.video`` itself: it
uses the renderer's encoder, which imports this package.
"""

import os
import tempfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import av
import av.error
import numpy as np
from av.container import OutputContainer

from vibe.render.export import (
    AUDIO_CODEC,
    FALLBACK_SAMPLE_RATE,
    add_video_stream,
    encodable_size,
    to_bt709,
)
from vibe.video import FrameIndex, VideoInfo, VideoReader, iter_audio_chunks, probe

PHOTO_SECONDS = 3.0
"""How long a photo stays on screen in a joined video."""

MAX_CLIPS = 20
"""Most clips one project may join."""

_AUDIO_CHUNK_SECONDS = 0.5
_EPSILON = 1e-6


class JoinError(Exception):
    """The clips can't be joined: too few or too many, or encoding failed."""


@dataclass(frozen=True)
class ClipSpan:
    """Where one clip landed in the joined video, in seconds of the joined video."""

    start: float
    duration: float
    photo: bool

    @property
    def end(self) -> float:
        return self.start + self.duration


@dataclass(frozen=True)
class _Clip:
    path: Path
    info: VideoInfo
    index: FrameIndex
    frames: int
    """Output frames this clip fills."""
    photo: bool


@dataclass(frozen=True)
class Canvas:
    """The frame size and rate every clip of a project is fitted to (its first clip's)."""

    width: int
    height: int
    rate: Fraction

    @classmethod
    def of(cls, video: str | Path) -> "Canvas":
        """The canvas a join starting with ``video`` gets, or the one a joined video has."""
        info = probe(video)
        width, height = encodable_size(info.width, info.height)
        return cls(width, height, _output_rate(info))


def join_clips(
    sources: Sequence[str | Path], out_path: str | Path, canvas: Canvas | None = None
) -> list[ClipSpan]:
    """Join ``sources``, in order, into an MP4 at ``out_path``; return each clip's span.

    ``canvas``: the frame size and rate to fit every clip to; by default the first clip's.
    Giving a project's own canvas keeps each clip's length the same in any order (F-62 phase 2).

    Raises ``JoinError`` for fewer than 2 or more than ``MAX_CLIPS`` clips, or if encoding
    fails, and the video layer's errors for a clip it can't read. Nothing is left at
    ``out_path`` on failure.
    """
    if not 2 <= len(sources) <= MAX_CLIPS:
        raise JoinError(f"a joined video takes 2 to {MAX_CLIPS} clips, got {len(sources)}")
    return _join(sources, Path(out_path), canvas)


def render_clip(source: str | Path, out_path: str | Path, canvas: Canvas) -> ClipSpan:
    """One clip alone, fitted to ``canvas`` as a join would fit it: its **segment**.

    A project's clips are analysed as segments (F-62 phase 2), so boxes and times line up with
    the joined video in any order. A photo becomes ``PHOTO_SECONDS`` of video, as in a join.
    """
    return _join([source], Path(out_path), canvas)[0]


def _join(sources: Sequence[str | Path], out_path: Path, canvas: Canvas | None) -> list[ClipSpan]:
    if out_path.suffix.lower() != ".mp4":
        raise JoinError(f"joined clips are .mp4 videos, got {out_path.name}")
    canvas = canvas or Canvas.of(sources[0])
    rate, width, height = canvas.rate, canvas.width, canvas.height
    clips = [_plan(Path(s), rate) for s in sources]

    spans, start = [], 0
    for clip in clips:
        spans.append(ClipSpan(float(start / rate), float(Fraction(clip.frames) / rate), clip.photo))
        start += clip.frames

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=out_path.parent, prefix=f".{out_path.stem}.", suffix=".mp4")
    os.close(fd)
    tmp = Path(name)
    try:
        _write(clips, spans, rate, width, height, tmp)
        os.replace(tmp, out_path)
    except BaseException as e:
        tmp.unlink(missing_ok=True)
        if isinstance(e, av.error.FFmpegError):
            raise JoinError(f"encoding the joined video failed: {e}") from e
        raise
    return spans


def _output_rate(first: VideoInfo) -> Fraction:
    """The first clip's frame rate, kept simple enough for an encoder (29.97 stays 30000/1001)."""
    return Fraction(first.fps).limit_denominator(1001)


def _plan(path: Path, rate: Fraction) -> _Clip:
    info = probe(path)
    index = FrameIndex.build(path)
    photo = len(index) == 1
    seconds = PHOTO_SECONDS if photo else index.end
    return _Clip(path, info, index, max(1, round(seconds * rate)), photo)


def _fit(width: int, height: int, into_w: int, into_h: int) -> tuple[int, int]:
    """The largest even size with ``width:height``'s shape that fits inside ``into``."""
    scale = min(into_w / width, into_h / height)
    w = max(2, min(into_w, round(width * scale / 2) * 2))
    h = max(2, min(into_h, round(height * scale / 2) * 2))
    return w, h


def _write(
    clips: list[_Clip],
    spans: list[ClipSpan],
    rate: Fraction,
    width: int,
    height: int,
    path: Path,
) -> None:
    sounding = [c.info.audio for c in clips if c.info.audio is not None]
    with av.open(str(path), "w", format="mp4", options={"movflags": "+faststart"}) as out:
        video = add_video_stream(out, rate, width, height)
        time_base = 1 / rate
        video.codec_context.time_base = time_base
        sound = (
            _Sound(out, clips, spans, _sample_rate(sounding[0].sample_rate)) if sounding else None
        )
        pts = 0
        for clip in clips:
            for image in _frames(clip, rate, width, height):
                frame = to_bt709(image)
                frame.time_base = time_base
                frame.pts = pts
                out.mux(video.encode(frame))
                pts += 1
                if sound is not None:
                    sound.write_until(float(pts / rate))
        out.mux(video.encode())
        if sound is not None:
            sound.finish()


def _frames(clip: _Clip, rate: Fraction, width: int, height: int) -> Iterator[np.ndarray]:
    """``clip.frames`` images of ``width`` × ``height``: the clip's frame on screen at each
    output frame's time, scaled to fit and centred on black."""
    w, h = _fit(clip.info.width, clip.info.height, width, height)
    top, left = (height - h) // 2, (width - w) // 2
    canvas = np.zeros((height, width, 3), np.uint8)
    with VideoReader(clip.path, index=clip.index, size=(w, h)) as reader:
        frames = reader.iter_frames()
        current = next(frames)
        following = next(frames, None)
        for k in range(clip.frames):
            t = float(k / rate)
            while following is not None and following.time <= t + _EPSILON:
                current, following = following, next(frames, None)
            canvas[top : top + h, left : left + w] = current.image[:h, :w]
            yield canvas


def _sample_rate(rate: int) -> int:
    rates = av.codec.Codec(AUDIO_CODEC, "w").audio_rates
    return FALLBACK_SAMPLE_RATE if rates and rate not in rates else rate


class _Sound:
    """Every clip's sound, or silence, cut or padded to its picture's span, encoded in step
    with the picture."""

    def __init__(
        self, out: OutputContainer, clips: list[_Clip], spans: list[ClipSpan], rate: int
    ) -> None:
        self._out = out
        self._rate = rate
        self._stream = out.add_stream(AUDIO_CODEC, rate=rate, layout="stereo")
        self._chunks = self._all(clips, spans)
        self._written = 0

    def _all(self, clips: list[_Clip], spans: list[ClipSpan]) -> Iterator[np.ndarray]:
        for clip, span in zip(clips, spans, strict=True):
            wanted = round(span.end * self._rate) - round(span.start * self._rate)
            given = 0
            if clip.info.audio is not None:
                for chunk in iter_audio_chunks(
                    clip.path, _AUDIO_CHUNK_SECONDS, self._rate, mono=False, layout="stereo"
                ):
                    samples = chunk.samples[: wanted - given]
                    if len(samples):
                        yield samples
                        given += len(samples)
                    if given >= wanted:
                        break
            step = round(_AUDIO_CHUNK_SECONDS * self._rate)
            while given < wanted:
                n = min(step, wanted - given)
                yield np.zeros((n, 2), np.float32)
                given += n

    def write_until(self, time: float) -> None:
        while self._written < time * self._rate:
            samples = next(self._chunks, None)
            if samples is None:
                return
            self._encode(samples)

    def finish(self) -> None:
        for samples in self._chunks:
            self._encode(samples)
        self._out.mux(self._stream.encode())

    def _encode(self, samples: np.ndarray) -> None:
        frame = av.AudioFrame.from_ndarray(
            np.ascontiguousarray(samples.T, dtype=np.float32), format="fltp", layout="stereo"
        )
        frame.sample_rate = self._rate
        frame.time_base = Fraction(1, self._rate)
        frame.pts = self._written
        self._out.mux(self._stream.encode(frame))
        self._written += len(samples)
