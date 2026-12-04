"""The export path: a whole clip, through the per-frame path, into one MP4 file.

Every frame that isn't cut goes through ``FrameRenderer``, and the audio through
``apply_audio_edits`` a chunk at a time, so memory stays small whatever the clip's length. Both
are encoded with PyAV (H.264 and AAC, from the ffmpeg libraries in its wheel), so exporting needs
no ffmpeg install. Sound is encoded in step with the picture and the file's index goes at its
start, so a browser can play it while it downloads. The file is written under a temporary name
and renamed once complete, so a failed render never leaves a half-written export behind.

A whole-frame ``look`` (F-65's generated code, run in its sandbox) may be passed in. The masks are
drawn **before and after** it: before, so a look that moves pixels (a mirror, a roll, a crop) has
no unmasked pixels of a target to move; after, so a look can't paint over a mask. If the look
fails the export fails: nothing is written with the look on only part of the clip. The
timeline's ``looks`` (``apply_look`` ops, D-035) are turned into that look by the caller
(``codegen.project_look``), which loads the checked code; a timeline with looks and no ``look``
is refused (``UnsupportedEdit``) rather than exported without them.

A background edit (F-63) is drawn once, with the masks before the look, so the look runs on the
changed background like on the rest of the frame (a sepia look over a blurred background); the
pass after the look draws only the masks.

Removed targets (F-16, ``remove`` masks) need the frames around each one: their background
plates are worked out in a pre-pass before anything is written (``render.remove.build_plates``,
unless the caller passes cached ``plates``), and filled in per frame. With a look, they're
filled before it, like the background, and not again after it.
"""

import os
import tempfile
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path

import av
import av.error
import numpy as np
from av.container import OutputContainer
from av.video.reformatter import ColorRange, Colorspace
from av.video.stream import VideoStream

from vibe.contract import TimelineState, Track
from vibe.modules import denoise, isolate_voice
from vibe.modules.cache import ModuleError
from vibe.modules.denoise import NoiseProfile, ProfileSource, learn_noise_from_file
from vibe.modules.diarize import Diarization, Interval
from vibe.render.audio import (
    FilterMix,
    apply_audio_edits,
    check_audio,
    filter_spans,
    resolve_speaker_mutes,
)
from vibe.render.burn import CaptionBurner
from vibe.render.captions import Cue
from vibe.render.errors import LookFailed, NothingToRender, RenderError, UnsupportedEdit
from vibe.render.frame import (
    FrameRenderer,
    RenderIssue,
    ShapeUse,
    check_rule_coverage,
    check_video,
)
from vibe.render.mask_report import MaskAudit, audit_masks
from vibe.render.remove import (
    FALLBACK_MESSAGES,
    Plates,
    build_plates,
    has_removals,
    removed_targets,
)
from vibe.render.shape import MaskLookup
from vibe.video import (
    AudioInfo,
    Frame,
    FrameIndex,
    VideoInfo,
    VideoReader,
    iter_audio_chunks,
    probe,
)

VIDEO_CODEC = "libx264"
PIX_FMT = "yuv420p"
CRF = 18
"""x264 quality: 18 looks close to lossless. Lower is better and bigger."""

COLORSPACE = Colorspace.ITU709
COLOR_RANGE = ColorRange.MPEG
BT709_TAG = 1
"""The number for BT.709 in a stream's colour primaries and transfer tags."""

AUDIO_CODEC = "aac"
FALLBACK_SAMPLE_RATE = 48000
"""Used when the AAC encoder can't take the source's rate (e.g. 192 kHz)."""

AUDIO_CHUNK_SECONDS = 0.1
"""How much sound is decoded, edited and encoded at a time."""

Look = Callable[[Sequence[tuple[np.ndarray, float]]], Sequence[np.ndarray]]
"""A whole-frame look: (image, source time) pairs in, the same images changed out, in order and
the same shapes. F-65's ``codegen.sandbox_look`` is one. It runs before the masks."""

LOOK_BATCH = 24
"""Frames handed to a look at once: each call may start a process, and a batch is held in
memory."""


@dataclass(frozen=True)
class RenderResult:
    path: Path
    frames: int
    duration: float
    """Length of the output in seconds."""
    issues: tuple[RenderIssue, ...]
    """What the renderer masked more because of (see ``FrameRenderer.issues``)."""
    audit: MaskAudit
    """Every masked stretch, in continuous time, where ``issues`` is what frames actually hit.
    ``audit.clean`` means no ``lost``/``no_track`` time, in continuous time, and no unchecked
    rules, so it can be false with no issues: a lost stretch too short to reach a frame is here
    but not in ``issues``. Standing rules are audited over each track they mask; a rule that
    reaches export has always been audited, so ``rules_not_audited`` is empty."""
    also_silenced: tuple[Interval, ...] = ()
    """Where muting a speaker also silenced someone they talk over (F-32), in source time."""
    shape_use: dict[str, ShapeUse] = field(default_factory=dict)
    """With ``masks``: per explicitly masked track, frames hidden by its shape vs by its padded
    box (F-15). Empty without ``masks``."""
    keep_shape_use: ShapeUse = field(default_factory=ShapeUse)
    """For background edits (F-63): how often a kept person was kept by their shape vs their
    padded box, per person per frame. Shapes need ``masks``."""

    @property
    def also_silenced_seconds(self) -> float:
        return sum(iv.end - iv.start for iv in self.also_silenced)


def export(
    source: str | Path,
    state: TimelineState,
    tracks: Iterable[Track],
    out_path: str | Path,
    noise_profile: ProfileSource | None = None,
    diarization: Diarization | None = None,
    *,
    analysed: bool | None = None,
    captions: Sequence[Cue] | None = None,
    look: Look | None = None,
    masks: MaskLookup | None = None,
    plates: Plates | None = None,
) -> RenderResult:
    """Render ``source`` with ``state`` and ``tracks`` into an MP4 at ``out_path``.

    ``noise_profile(sample_rate, layout)`` gives the noise profile for audio filters, e.g. from
    the analysis cache (``cached_noise_profile``). Without it, export learns one from ``source``
    first, which reads the sound twice. ``diarization`` is who spoke when (F-32), needed when
    the timeline mutes a speaker: their mutes cover their turns, overlaps included, and the
    result's ``also_silenced`` says where that silenced someone else too.

    ``analysed`` says whether ``tracks`` come from an analysis of ``source``. Standing rules need
    it to be ``True``, and every rule's label must have been detected at least once
    (``check_rule_coverage``); otherwise they're refused, since nobody could be found to mask.

    ``captions`` burns those cues into the picture (F-61, ``vibe.render.burn``): give them in
    output timing, as ``make_cues(transcript, state)`` makes them. ``None`` (the default) draws
    nothing.

    ``look``, if given, changes every frame that isn't cut. The frame's masks are drawn before it
    (with a second ``FrameRenderer``, since one keeps per-frame state) and again after it. If it
    fails or returns the wrong thing, ``LookFailed`` is raised and no file is left behind.

    ``masks`` (F-15, e.g. from ``vision.masks.ensure_masks``) hides targets by their shape where
    a mask fits, and by the padded box everywhere else (``FrameRenderer``).

    ``plates`` (F-16) are the backgrounds removed targets are filled from, e.g. cached by the
    caller (``render.remove.save_plates``); without them, and with something removed, they're
    worked out from ``source`` before anything is written. ``Plates()`` (none) covers every
    removed target instead, and each one is listed in ``issues``.

    Raises ``UnsupportedEdit`` before anything is written if the timeline has an edit this
    renderer can't apply yet, ``RenderError`` if the output can't be made (``NothingToRender``
    when the cuts remove everything; also when ``out_path`` is the source), and the video
    layer's errors for a source it can't read.
    """
    source, out_path = Path(source), Path(out_path)
    if out_path.suffix.lower() != ".mp4":
        raise RenderError(f"exports are .mp4 files, got {out_path.name}")
    if source.exists() and out_path.exists() and out_path.samefile(source):
        raise RenderError(f"{out_path} is the source video: exporting there would overwrite it")
    tracks = list(tracks)  # read several times below, and it may be a generator
    if state.looks and look is None:
        raise UnsupportedEdit(
            "the timeline has generated looks, and nothing was given to run them; "
            "export them with the project's generated code (codegen.project_look)"
        )
    check_audio(state, diarization)
    speaker_mutes = resolve_speaker_mutes(state, diarization)
    state = speaker_mutes.state  # from here on, every mute silences all the audio
    check_video(state, analysed)  # what FrameRenderer refuses, refused before reading anything
    check_rule_coverage(state, tracks)
    info = probe(source)
    index = FrameIndex.build(source)
    if plates is None and has_removals(state):
        plates = build_plates(source, state, tracks, index)
    # With a look, the background is drawn and removed targets filled before it (by premask),
    # and not again after it.
    renderer = FrameRenderer(
        state,
        tracks,
        masks,
        analysed=analysed,
        background=look is None,
        plates=plates,
        removals=look is None,
    )
    # Its own renderer: FrameRenderer tracks issues frame to frame, so one instance per pass.
    premask = (
        FrameRenderer(state, tracks, masks, analysed=analysed, plates=plates)
        if look is not None
        else None
    )
    audit = audit_masks(
        state, tracks, duration=index.end, frame_times=index.times.tolist(), analysed=analysed
    )
    profile = _profile(source, info, state, noise_profile)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=out_path.parent, prefix=f".{out_path.stem}.", suffix=".mp4")
    os.close(fd)
    tmp = Path(name)
    try:
        frames, duration = _write(
            source, info, index, state, renderer, tmp, profile, captions, look, premask
        )
        os.replace(tmp, out_path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    issues = renderer.issues
    if premask is not None:  # removals were done before the look: their reports are premask's
        removed, seen = removed_targets(state), {(i.track_id, i.message) for i in issues}
        issues += [
            i
            for i in premask.issues
            if (i.message in FALLBACK_MESSAGES or i.track_id in removed)
            and (i.track_id, i.message) not in seen
        ]
    return RenderResult(
        out_path,
        frames,
        duration,
        tuple(issues),
        audit,
        speaker_mutes.also_silenced,
        renderer.shape_use,
        (premask or renderer).keep_shape_use,
    )


def _profile(
    source: Path, info: VideoInfo, state: TimelineState, given: ProfileSource | None
) -> NoiseProfile | None:
    """Pass 1 of the audio filters, before anything is written: the profile at the output's
    rate and layout, or None when there's nothing to filter."""
    if info.audio is None or not filter_spans(state):
        return None
    names = {f.filter for f in filter_spans(state)}
    try:
        if "denoise" in names:
            denoise.check_backend()
        if "isolate_voice" in names:
            isolate_voice.check_backend()
    except (denoise.DenoiseError, isolate_voice.IsolateVoiceError) as e:
        # Refused before anything is written, like any unsupported edit: a 422, not a 500.
        raise UnsupportedEdit(f"can't apply the audio filters: {e}") from e
    rate, layout = _audio_format(info.audio)
    profile = given(rate, layout) if given else learn_noise_from_file(source, rate, layout)
    channels = 1 if layout == "mono" else 2
    if profile.sample_rate != rate or profile.channels != channels:
        raise RenderError(
            f"the noise profile is for {profile.sample_rate} Hz, {profile.channels} channels; "
            f"the export is {rate} Hz, {channels} channels"
        )
    return profile


def _audio_format(audio: AudioInfo) -> tuple[int, str]:
    """The output's sample rate and layout. The AAC encoder refuses some layouts, and some files
    don't name theirs ("2 channels"), so the output is always mono or stereo."""
    return _encodable_rate(audio.sample_rate), "mono" if audio.channels == 1 else "stereo"


def _write(
    source: Path,
    info: VideoInfo,
    index: FrameIndex,
    state: TimelineState,
    renderer: FrameRenderer,
    path: Path,
    profile: NoiseProfile | None,
    captions: Sequence[Cue] | None = None,
    look: Look | None = None,
    premask: FrameRenderer | None = None,
) -> tuple[int, float]:
    width, height = encodable_size(info.width, info.height)
    burner = CaptionBurner(captions, width, height) if captions is not None else None
    try:
        with (
            av.open(str(path), "w", format="mp4", options={"movflags": "+faststart"}) as out,
            VideoReader(source, index=index) as reader,
        ):
            video = add_video_stream(out, info.fps, width, height)
            # Output timestamps in the source's time base keep variable-frame-rate timing.
            video.codec_context.time_base = info.time_base
            sound = None
            if info.audio is not None:
                sound = _AudioWriter(out, source, info.audio, index.end, state, profile)

            frames, last_pts = 0, -1
            kept: Iterable[Frame] = (f for f in reader.iter_frames() if not state.is_cut(f.time))
            if look is not None:
                if premask is None:
                    raise ValueError("a look needs a second renderer to mask before it")
                kept = masked_first(kept, premask, index)
            for frame, looked in with_look(kept, look):
                # Masks again after the look, so it can't paint over one either.
                image = renderer.render(looked, frame.time, until_next(index, frame))
                image = image[:height, :width]
                output_time = state.source_to_output(frame.time)
                if burner is not None:
                    image = burner.draw(image, output_time)
                encoded = to_bt709(image)
                encoded.time_base = info.time_base
                # Rounding after a cut could land on the previous frame's tick: keep it after.
                encoded.pts = last_pts = max(round(output_time / info.time_base), last_pts + 1)
                out.mux(video.encode(encoded))
                frames += 1
                if sound is not None:
                    sound.write_until(output_time)
            if frames == 0:
                raise NothingToRender("the cuts remove the whole clip: nothing to render")
            out.mux(video.encode())
            if sound is not None:
                sound.finish()
    except av.error.FFmpegError as e:
        raise RenderError(f"encoding {path.name} failed: {e}") from e
    return frames, state.source_to_output(index.end)


def until_next(index: FrameIndex, frame: Frame) -> float:
    """When the next frame replaces ``frame``: the end of the clip for the last one."""
    following = frame.index + 1
    return index.time_of(following) if following < len(index) else index.end


def masked_first(
    frames: Iterable[Frame], renderer: FrameRenderer, index: FrameIndex
) -> Iterator[Frame]:
    """Each frame with its masks already drawn, which is what a look is given: a look that moves
    pixels then has no unmasked pixels of a target to move. ``renderer`` must be a renderer of
    its own (it keeps per-frame state), not the one drawing the masks after the look."""
    for frame in frames:
        image = renderer.render(frame.image, frame.time, until_next(index, frame))
        yield replace(frame, image=image)


def with_look(
    frames: Iterable[Frame], look: Look | None, batch: int = LOOK_BATCH
) -> Iterator[tuple[Frame, np.ndarray]]:
    """Each frame with its image after ``look`` (unchanged without one), in order.

    Frames go to the look ``batch`` at a time. Any failure of the look, or a result that isn't
    one image of the same shape per frame, raises ``LookFailed``: never a frame without it.
    """
    if look is None:
        for frame in frames:
            yield frame, frame.image
        return
    pending: list[Frame] = []
    for frame in frames:
        pending.append(frame)
        if len(pending) == batch:
            yield from _apply_look(look, pending)
            pending = []
    if pending:
        yield from _apply_look(look, pending)


def _apply_look(look: Look, frames: list[Frame]) -> Iterator[tuple[Frame, np.ndarray]]:
    try:
        images = list(look([(f.image, f.time) for f in frames]))
    except (ModuleError, OSError, ValueError, TypeError) as e:
        at = f"{frames[0].time:.2f}–{frames[-1].time:.2f} s"
        raise LookFailed(f"the generated look failed on the frames at {at}: {e}") from e
    if len(images) != len(frames):
        raise LookFailed(f"the generated look returned {len(images)} frames for {len(frames)}")
    for frame, image in zip(frames, images, strict=True):
        image = np.asarray(image)
        if image.shape != frame.image.shape or image.dtype != np.uint8:
            raise LookFailed(
                f"the generated look returned a {image.dtype} {image.shape} frame at "
                f"{frame.time:.2f} s, expected uint8 {frame.image.shape}"
            )
        yield frame, image


def encodable_size(width: int, height: int) -> tuple[int, int]:
    """yuv420p stores colour at half resolution, so it needs an even width and height."""
    return width // 2 * 2, height // 2 * 2


def add_video_stream(out: OutputContainer, rate: Fraction, width: int, height: int) -> VideoStream:
    """An H.264 stream tagged BT.709, at an ``encodable_size``. Also used for photos (F-60)."""
    video = out.add_stream(VIDEO_CODEC, rate=rate)
    video.width, video.height, video.pix_fmt = width, height, PIX_FMT
    video.options = {"crf": str(CRF)}
    context = video.codec_context
    context.colorspace, context.color_range = COLORSPACE, COLOR_RANGE
    context.color_primaries, context.color_trc = BT709_TAG, BT709_TAG
    return video


def to_bt709(image: np.ndarray) -> av.VideoFrame:
    """An RGB image as a tagged BT.709 frame. Left to itself, the conversion to yuv420p uses
    BT.601 and tags nothing, and players then show HD video with the wrong colours."""
    frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(image), format="rgb24").reformat(
        format=PIX_FMT, dst_colorspace=COLORSPACE, dst_color_range=COLOR_RANGE
    )
    frame.colorspace, frame.color_range = COLORSPACE, COLOR_RANGE
    return frame


def _encodable_rate(rate: int) -> int:
    rates = av.codec.Codec(AUDIO_CODEC, "w").audio_rates
    return FALLBACK_SAMPLE_RATE if rates and rate not in rates else rate


class _AudioWriter:
    """Encodes a clip's sound a chunk at a time, called along with the picture."""

    def __init__(
        self,
        out: OutputContainer,
        source: Path,
        audio: AudioInfo,
        end: float,
        state: TimelineState,
        profile: NoiseProfile | None,
    ) -> None:
        self._out = out
        self._rate, self._layout = _audio_format(audio)
        self._stream = out.add_stream(AUDIO_CODEC, rate=self._rate, layout=self._layout)
        self._chunks = self._edited_chunks(source, round(end * self._rate), state, profile)
        self._written = 0

    def _edited_chunks(
        self,
        source: Path,
        last_sample: int,
        state: TimelineState,
        profile: NoiseProfile | None,
    ) -> Iterator[np.ndarray]:
        """The sound up to ``last_sample`` (none past the last frame), filtered, muted and cut.

        The filters hand back sound behind what they're given (an FFT frame, plus the voice
        isolator's look-ahead); ``first`` counts what comes out, so mutes and cuts still land
        on the right samples.
        """
        mix: FilterMix | None = None
        read = first = 0
        for chunk in iter_audio_chunks(
            source, AUDIO_CHUNK_SECONDS, self._rate, mono=False, layout=self._layout
        ):
            if read >= last_sample:
                break
            samples = chunk.samples[: last_sample - read]
            read += len(samples)
            if profile is not None:
                mix = mix or FilterMix(profile, state, samples.dtype)
                samples = mix.push(samples)
            if len(samples):
                yield apply_audio_edits(samples, self._rate, state, first_sample=first)
                first += len(samples)
        if mix is not None:
            samples = mix.finish()
            if len(samples):
                yield apply_audio_edits(samples, self._rate, state, first_sample=first)

    def write_until(self, time: float) -> None:
        """Encode sound up to ``time`` seconds of output."""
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
        if not len(samples):
            return  # the whole chunk was cut
        frame = av.AudioFrame.from_ndarray(
            np.ascontiguousarray(samples.T), format="fltp", layout=self._layout
        )
        frame.sample_rate = self._rate
        frame.time_base = Fraction(1, self._rate)
        frame.pts = self._written
        self._out.mux(self._stream.encode(frame))
        self._written += len(samples)
