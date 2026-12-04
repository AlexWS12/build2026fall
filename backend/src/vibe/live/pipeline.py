"""The live pipeline core (F-53): analyse each frame as it arrives, hold it, then draw its masks.

Every frame goes through three steps:

1. Analyse. ``LiveAnalyzer.observe`` runs the detectors and the tracker on the frame. If that
   raises, the failure is logged, counted, and its stream time is remembered. The frame still
   goes on to the next step.
2. Hold. The frame waits in a ``DelayBuffer`` for ``delay`` seconds of stream time (D2). Tracks
   therefore look ahead: by the time a frame leaves, detections up to about ``t + delay`` have
   been seen, so someone who comes into view between two detection frames is already masked on
   the first frame they appear in.
3. Draw. When the frame leaves, the masker gets a copy of it, its stream time and the tracks as
   they stand, and returns the masked image.

Fail closed: a raw frame never leaves this pipeline. A frame is masked whole (all black, with a
plain-English ``reason``) when, checked in this order at the moment it leaves:

- ``"no detection yet"``: the analyser has not finished a detection at all;
- ``"detection stalled"``: the newest detection is more than ``hold`` seconds behind the frame,
  so nothing covers it;
- ``"no detection soon after"``: no successful detection happened within ``HOLD_SECONDS`` after
  the frame's time, so nothing will cover it (see the class docstring);
- ``"analysis failed"``: an analysis failure happened within ``hold`` seconds of the frame;
- ``"released early"``: the buffer had to release the frame before it had its full ``delay`` of
  lookahead (the ``max_frames`` memory guard). Frames flushed by ``finish`` are not early: no more
  frames are coming, so their lookahead is complete;
- ``"render failed"``: the masker raised, or returned something that is not a uint8 array of the
  input's shape.

``delay`` must be at least ``every / fps + hold`` seconds when the frame rate ``fps`` is given:
a person who enters between two detection frames then still gets a detection, and so a mask, before
they leave the buffer. The check leaves out the detectors' own run time, which is not measured yet.
The CLI defaults to a delay of 1.0 s. ``every / fps`` must also be at most ``HOLD_SECONDS``
(see the class docstring).

The pipeline is single-threaded and has no clock of its own: times are stream times
(``LiveFrame.t``). A realtime driver in a later commit calls ``push`` from one thread.
"""

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace

import numpy as np

from vibe.contract import Track
from vibe.live.analyze import LiveAnalyzer
from vibe.live.buffer import DelayBuffer
from vibe.live.errors import LiveError
from vibe.live.source import LiveFrame
from vibe.render.geometry import HOLD_SECONDS

logger = logging.getLogger(__name__)

Masker = Callable[[np.ndarray, float, list[Track]], np.ndarray]
"""Draws the masks for stream time t given the current tracks; returns a new image.

The standing-rule renderer (F-51's FrameRenderer) plugs in here once it is on main; tests use a
fake."""

REASON_NO_DETECTION = "no detection yet"
REASON_DETECTION_GAP = "no detection soon after"
REASON_STALLED = "detection stalled"
REASON_ANALYSIS_FAILED = "analysis failed"
REASON_RELEASED_EARLY = "released early"
REASON_RENDER_FAILED = "render failed"

# Float noise allowance when comparing stream times.
_EPSILON = 1e-9

_GAP_MARGIN = 1e-6
"""How much sooner than ``HOLD_SECONDS`` the next detection must be, so float rounding can never
let a frame through that the renderer's lead-in doesn't reach."""

KEEP_MARGIN = 1.0
"""Seconds of keyframes the analyser must keep beyond ``delay + hold``. The renderer draws a
frame at t by interpolating between the keyframes on both sides of t, so it needs one keyframe
from before t - hold as well as the ones up to t + delay. If the analyser forgot that keyframe
(``keep`` too short), the masker would get no box for a person and the frame would go out
unmasked. The margin covers the detection interval and float noise."""


def _check_detection_interval(every: int, fps: float) -> None:
    """Refuse detection that runs less often than the renderer's hold. Otherwise frames between
    two detections could have no detection soon enough after them to cover them (see the class
    docstring)."""
    interval = every / fps
    if interval > HOLD_SECONDS + _EPSILON:
        longest = math.floor(HOLD_SECONDS * fps + _EPSILON)
        if longest < 1:
            raise ValueError(
                f"detection every {every} frame(s) at {fps:g} fps is {interval:.3f} s apart, "
                f"longer than the {HOLD_SECONDS} s hold, and even --every 1 is too slow for "
                "live masking at this frame rate"
            )
        raise ValueError(
            f"every={every} at {fps:g} fps runs detection every {interval:.3f} s, which is "
            f"longer than the {HOLD_SECONDS} s hold: frames between two detections could go out "
            f"unmasked; lower --every to at most {longest} at this frame rate"
        )


def _check_delay_for_detection_interval(delay: float, hold: float, every: int, fps: float) -> None:
    """Refuse a delay too short to cover the wait for the next detection frame plus the hold.

    Detection runs on every ``every``-th frame, so a new person can wait up to ``every / fps``
    seconds for one. ``hold`` then covers that detection until the frame leaves."""
    if not fps > 0:
        raise ValueError(f"fps must be greater than 0, got {fps}")
    _check_detection_interval(every, fps)
    minimum = every / fps + hold
    if delay < minimum - _EPSILON:
        raise ValueError(
            f"delay={delay} s is too short: with every={every} at {fps:g} fps and hold={hold} s, "
            f"a person who enters between detection frames needs at least {minimum:.3f} s of "
            f"delay to be masked on their first frame; raise the delay (--delay) to at least "
            f"{minimum:.3f}, or lower every (--every) or hold (--hold)"
        )


@dataclass(frozen=True)
class OutputFrame:
    """A frame that has left the pipeline. Whole-frame masks are all black and give a ``reason``."""

    index: int
    t: float
    image: np.ndarray
    masked_whole: bool
    reason: str | None


@dataclass
class PipelineStats:
    """Counts for a run. ``masked_whole`` counts whole-frame masks by reason."""

    frames_in: int = 0
    frames_out: int = 0
    analysis_errors: int = 0
    masked_whole: dict[str, int] = field(default_factory=dict)

    @property
    def masked_whole_total(self) -> int:
        """How many frames were masked whole, for any reason."""
        return sum(self.masked_whole.values())


class LivePipeline:
    """Analyses, holds and draws live frames, failing closed (F-53, D2).

    ``push`` takes the next frame and returns the frames that left the pipeline because of it, in
    order; ``finish`` ends the stream and returns the rest. Together they return exactly as many
    frames as were pushed, with the same indices and times. ``push`` raises ``LiveError`` after
    ``finish``.

    ``delay`` is the lookahead in seconds of stream time; ``hold`` is how long a detection or an
    analysis failure still covers a frame, in seconds. ``max_frames`` caps how many frames the
    buffer holds (see ``DelayBuffer``). ``set_masker`` swaps what is drawn for frames that leave
    after the call.

    The analyser's ``keep`` must be at least ``delay + hold + KEEP_MARGIN`` seconds, or
    ``ValueError`` is raised: otherwise keyframes the renderer still needs could be forgotten.

    If ``fps`` (the stream's frame rate) is given, ``delay`` must also be at least
    ``analyzer.every / fps + hold`` seconds, and ``analyzer.every / fps`` must be at most
    ``HOLD_SECONDS``, or ``ValueError`` is raised. Without that lookahead a person who enters
    between two detection frames could go out unmasked.

    Why a detection soon after each frame is enough: the renderer starts a track's mask
    ``HOLD_SECONDS`` before the track's first detection (its lead-in). A person visible at a
    frame's time t is covered if some detection happens at d with t <= d <= t + HOLD_SECONDS,
    because that detection's track starts its lead-in no later than t. So a frame is drawn only
    if the analyser has already run such a detection, and otherwise it is masked whole. This holds
    whatever the cause of a gap: a large ``every``, dropped frames, a failed detection, or the end
    of the stream. The check uses the renderer's ``HOLD_SECONDS``, not this pipeline's ``hold``,
    because the lead-in is the renderer's; ``hold`` only decides how long a detection or a failure
    covers a frame for the other reasons.
    """

    def __init__(
        self,
        masker: Masker,
        analyzer: LiveAnalyzer,
        *,
        delay: float = 1.0,
        hold: float = 0.5,
        max_frames: int | None = None,
        fps: float | None = None,
    ) -> None:
        if not hold > 0:
            raise ValueError(f"hold must be greater than 0 seconds, got {hold}")
        self._buffer = DelayBuffer(delay, max_frames)  # validates delay and max_frames
        if fps is not None:
            _check_delay_for_detection_interval(delay, hold, analyzer.every, fps)
        needed = delay + hold + KEEP_MARGIN
        if analyzer.keep < needed:
            raise ValueError(
                f"the analyzer keeps {analyzer.keep} s of keyframes, but delay={delay} s + "
                f"hold={hold} s + KEEP_MARGIN={KEEP_MARGIN} s needs at least {needed} s; raise "
                "keep in LiveAnalyzer (keep=...) or lower delay or hold here"
            )
        self._delay = delay
        self._hold = hold
        self._masker = masker
        self._analyzer = analyzer
        self._failures: list[float] = []  # stream times of frames whose analysis raised
        self._stats = PipelineStats()
        self._finished = False

    @property
    def stats(self) -> PipelineStats:
        """A snapshot of the counts so far."""
        return replace(self._stats, masked_whole=dict(self._stats.masked_whole))

    @property
    def newest_t(self) -> float | None:
        """Stream time of the newest frame pushed so far, or None before the first. A rule change
        between frames keeps the old rules for frames up to this time (F-55)."""
        return self._buffer.newest_t

    def set_masker(self, masker: Masker) -> None:
        """Use ``masker`` for frames that leave from now on."""
        self._masker = masker

    def push(self, frame: LiveFrame) -> list[OutputFrame]:
        """Take the next frame and return the frames that have now left, oldest first."""
        if self._finished:
            raise LiveError("push() was called after finish(); a finished pipeline takes no frames")
        if not math.isfinite(frame.t):
            raise LiveError(f"frame {frame.index} has a stream time of {frame.t}, not a number")
        newest = self._buffer.newest_t
        if newest is not None and not frame.t > newest:
            raise LiveError(
                f"frame {frame.index} has t={frame.t}, which is not after the newest frame's "
                f"t={newest}; frames must arrive in increasing stream time"
            )
        self._stats.frames_in += 1
        self._analyse(frame)

        out: list[OutputFrame] = []
        for released in self._buffer.push(frame):
            early = frame.t - released.t < self._delay - _EPSILON
            out.append(self._render(released, early=early))
        return out

    def finish(self) -> list[OutputFrame]:
        """End of stream: return every frame still held. No more frames are coming, so these
        have their full lookahead. A frame is still masked whole if no detection follows it within
        ``HOLD_SECONDS``, which is the case for frames after the last detection."""
        self._finished = True
        return [self._render(frame, early=False) for frame in self._buffer.drain()]

    def _analyse(self, frame: LiveFrame) -> None:
        try:
            self._analyzer.observe(frame)
        except Exception as exc:
            self._stats.analysis_errors += 1
            self._failures.append(frame.t)
            logger.warning(
                "live analysis failed on frame %d (t=%.3f s); frames near it will be masked "
                "whole: %s",
                frame.index,
                frame.t,
                exc,
                exc_info=True,
            )

    def _render(self, frame: LiveFrame, *, early: bool) -> OutputFrame:
        self._forget_old_failures(frame.t)
        reason = self._whole_frame_reason(frame, early)
        if reason is None:
            drawn = self._draw(frame)
            if drawn is not None:
                self._stats.frames_out += 1
                return OutputFrame(frame.index, frame.t, drawn, masked_whole=False, reason=None)
            reason = REASON_RENDER_FAILED
        self._stats.masked_whole[reason] = self._stats.masked_whole.get(reason, 0) + 1
        self._stats.frames_out += 1
        return OutputFrame(
            frame.index,
            frame.t,
            np.zeros_like(frame.image),
            masked_whole=True,
            reason=reason,
        )

    def _whole_frame_reason(self, frame: LiveFrame, early: bool) -> str | None:
        """Why this frame must be masked whole, or None when the masker may draw it."""
        last = self._analyzer.last_detection_t
        if last is None:
            return REASON_NO_DETECTION
        # Stalled first: it implies a gap too, but says more (the detector stopped altogether).
        if frame.t - last > self._hold + _EPSILON:
            return REASON_STALLED
        if not self._detection_soon_after(frame.t):
            return REASON_DETECTION_GAP
        if any(abs(failed - frame.t) <= self._hold + _EPSILON for failed in self._failures):
            return REASON_ANALYSIS_FAILED
        if early:
            return REASON_RELEASED_EARLY
        return None

    def _detection_soon_after(self, t: float) -> bool:
        """True when a successful detection, already seen, happened in [t, t + HOLD_SECONDS].

        This uses the renderer's HOLD_SECONDS, not ``self._hold``: the lead-in that covers a
        person before their first detection is the renderer's, and so is this window."""
        nearest = self._analyzer.next_detection_at_or_after(t)
        # The tolerance is on the safe side: the renderer's lead-in starts at d - HOLD_SECONDS and
        # only covers t when that is <= t, so a detection exactly HOLD_SECONDS later must not
        # count on float rounding.
        return nearest is not None and nearest <= t + HOLD_SECONDS - _GAP_MARGIN

    def _forget_old_failures(self, t: float) -> None:
        # Frames leave in time order, so no later frame is within hold of a failure older than
        # this frame's t - hold. Forget those.
        cutoff = t - self._hold - _EPSILON
        self._failures = [failed for failed in self._failures if failed >= cutoff]

    def _draw(self, frame: LiveFrame) -> np.ndarray | None:
        """The masker's image for this frame, or None if it raised or returned a bad image."""
        try:
            image = self._masker(frame.image.copy(), frame.t, self._analyzer.tracks())
        except Exception as exc:
            logger.warning(
                "live render failed on frame %d (t=%.3f s); the frame is masked whole: %s",
                frame.index,
                frame.t,
                exc,
                exc_info=True,
            )
            return None
        if (
            not isinstance(image, np.ndarray)
            or image.dtype != np.uint8
            or image.shape != frame.image.shape
        ):
            logger.warning(
                "live masker returned something other than a uint8 image of shape %s for frame "
                "%d (t=%.3f s); the frame is masked whole",
                frame.image.shape,
                frame.index,
                frame.t,
            )
            return None
        return image
