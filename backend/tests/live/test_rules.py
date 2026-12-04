"""Standing rules in live mode: the masker, the refusals, and the example log. Synthetic frames,
the colour stub detector (label "person") and the real ``LiveAnalyzer``, so no model or GPU."""

from pathlib import Path

import numpy as np
import pytest

import vibe.live.rules as rules_module
from vibe.contract import Effect, Keyframe, MaskSpan, OpLog, Rule, TimelineState, Track
from vibe.live.analyze import LiveAnalyzer
from vibe.live.pipeline import REASON_DETECTION_GAP, LivePipeline, OutputFrame
from vibe.live.rules import check_live_rules, rule_masker
from vibe.live.source import LiveFrame
from vibe.modules.vision.detection import Detection
from vibe.modules.vision.detectors import make_detector
from vibe.modules.vision.tracking import IouTracker
from vibe.render import UnsupportedEdit

WIDTH, HEIGHT, FPS = 160, 120, 30
GRAY = (128, 128, 128)
SQUARE = (slice(40, 60), slice(10, 30))  # rows, columns of the red square
EXAMPLE = (
    Path(__file__).parents[2] / "src" / "vibe" / "contract" / "examples" / "live_only_me.jsonl"
)


def make_frame(index: int, *, square: bool = True) -> LiveFrame:
    image = np.full((HEIGHT, WIDTH, 3), GRAY, dtype=np.uint8)
    if square:
        image[SQUARE] = (255, 0, 0)
    return LiveFrame(index=index, t=index / FPS, image=image)


RED_RGB = np.array([255, 0, 0], dtype=np.int16)


def red(region: np.ndarray) -> np.ndarray:
    """Pixels still close to the square's own red (within 30 per channel). A box leaves black
    (far from red), and the default blur leaves its centre at about (201, 54, 54), which is
    outside the 30 threshold but still visibly tinted; the test is that no pixel is pure red."""
    return np.abs(region.astype(np.int16) - RED_RGB).max(axis=-1) < 30


def person_rule(effect_type: str, **kwargs: object) -> TimelineState:
    rule = Rule(category="person", effect=Effect(type=effect_type), **kwargs)  # type: ignore[arg-type]
    return TimelineState(rules=[rule])


def run(pipeline: LivePipeline, frames: list[LiveFrame]) -> list[OutputFrame]:
    out: list[OutputFrame] = []
    for frame in frames:
        out.extend(pipeline.push(frame))
    out.extend(pipeline.finish())
    return out


def pipeline_for(state: TimelineState, delay: float = 1.0) -> LivePipeline:
    analyzer = LiveAnalyzer.from_specs(["stub:color=red"], every=3)
    return LivePipeline(rule_masker(state), analyzer, delay=delay)


class FlakyColourDetector:
    """The colour stub, except that the detection calls in ``fail_calls`` raise."""

    name = "flaky"
    labels = frozenset({"person"})
    settings: dict[str, object] = {}

    def __init__(self, fail_calls: set[int]) -> None:
        self._calls = 0
        self._fail_calls = fail_calls
        self._inner = make_detector("stub:color=red")

    def detect(self, image: np.ndarray) -> list[Detection]:
        call = self._calls
        self._calls += 1
        if call in self._fail_calls:
            raise RuntimeError(f"the model fell over on call {call}")
        return self._inner.detect(image)


def assert_no_red_on_any_output(outs: list[OutputFrame]) -> None:
    """Each frame is either masked whole (all black) or has no red left in the square."""
    for out in outs:
        if out.masked_whole:
            assert not out.image.any(), f"frame {out.index} masked whole but not black"
        else:
            assert not red(out.image[SQUARE]).any(), f"red left on frame {out.index}"


@pytest.mark.parametrize("effect_type", ["box", "blur"])
def test_every_frame_with_the_square_is_covered(effect_type: str) -> None:
    # The last detection is on frame 57. Frames 58 and 59 come after it, with no detection soon
    # after them, so they are masked whole rather than drawn.
    frames = [make_frame(i) for i in range(60)]
    outs = run(pipeline_for(person_rule(effect_type)), frames)
    assert len(outs) == len(frames)
    for out in outs[:58]:
        assert not out.masked_whole, out.reason
        assert not red(out.image[SQUARE]).any(), f"red left on frame {out.index}"
    assert [o.reason for o in outs[58:]] == [REASON_DETECTION_GAP] * 2


def test_the_square_is_masked_on_its_first_frame() -> None:
    # The square first appears at frame 40 (t=1.333 s). Its first detection is at frame 42, and
    # a track's mask starts HOLD_SECONDS (0.5 s) before its first keyframe, so frame 40 can only
    # be masked because it waits in the delay buffer (lookahead, D2).
    frames = [make_frame(i, square=i >= 40) for i in range(80)]
    outs = run(pipeline_for(person_rule("box")), frames)
    first = outs[40]
    assert not first.masked_whole
    assert not red(first.image[SQUARE]).any()
    # Well before the mask window (t < 1.4 - 0.5 s) nothing is masked: frames pass through.
    for out in outs[:26]:
        assert not out.masked_whole
        assert np.array_equal(out.image, frames[out.index].image)


def test_a_track_with_no_identity_is_masked_despite_except_identities() -> None:
    state = person_rule("box", except_identities=["id_me"])
    outs = run(pipeline_for(state), [make_frame(i) for i in range(30)])
    # Frames 28 and 29 come after the last detection (frame 27): masked whole, as a gap.
    for out in outs[:28]:
        assert not out.masked_whole
        assert not red(out.image[SQUARE]).any()
    assert [o.reason for o in outs[28:]] == [REASON_DETECTION_GAP] * 2


@pytest.mark.parametrize("gap_end", [30, 45])
def test_a_person_after_a_long_detection_gap_is_never_shown_red(gap_end: int) -> None:
    # Frames 0 to 5 are pushed, then the stream resumes at gap_end: the frames in between were
    # dropped. The detections on frame 3 and on gap_end are more than 0.5 s apart. The square
    # appears on frame 4, just after the detection on frame 3.
    indices = list(range(6)) + list(range(gap_end, 60))
    frames = [make_frame(i, square=i >= 4) for i in indices]
    pipeline = pipeline_for(person_rule("box"))
    outs = run(pipeline, frames)
    assert [o.index for o in outs] == indices
    assert_no_red_on_any_output(outs)
    assert outs[4].reason == REASON_DETECTION_GAP
    assert outs[5].reason == REASON_DETECTION_GAP
    assert pipeline.stats.masked_whole.get(REASON_DETECTION_GAP, 0) >= 2


def test_a_detector_that_fails_for_a_stretch_never_shows_red() -> None:
    # Detection calls 3 to 6 fail (frames 9, 12, 15 and 18). The square appears on frame 10.
    detector = FlakyColourDetector(fail_calls={3, 4, 5, 6})
    analyzer = LiveAnalyzer([detector], IouTracker(), every=3)
    pipeline = LivePipeline(rule_masker(person_rule("box")), analyzer, delay=1.0)
    outs = run(pipeline, [make_frame(i, square=i >= 10) for i in range(60)])
    assert len(outs) == 60
    assert_no_red_on_any_output(outs)


def test_a_square_first_seen_in_the_last_two_frames_is_masked_at_the_end_of_the_stream() -> None:
    # 30 frames, so the last detection is on frame 27. Frames 28 and 29 leave in finish() with no
    # detection after them, and the square first appears on frame 28.
    frames = [make_frame(i, square=i >= 28) for i in range(30)]
    outs = run(pipeline_for(person_rule("box")), frames)
    assert_no_red_on_any_output(outs)
    assert all(o.masked_whole and o.reason == REASON_DETECTION_GAP for o in outs[28:])


def test_an_empty_state_passes_frames_through() -> None:
    check_live_rules(TimelineState(), frozenset({"person"}))
    frames = [make_frame(i) for i in range(10)]
    outs = run(pipeline_for(TimelineState()), frames)
    for out in outs:
        assert not out.masked_whole
        assert np.array_equal(out.image, frames[out.index].image)


def test_a_plate_rule_without_a_plate_detector_is_refused() -> None:
    state = TimelineState(rules=[Rule(category="license_plate", effect=Effect(type="pixelate"))])
    analyzer = LiveAnalyzer.from_specs(["stub:color=red"])
    with pytest.raises(UnsupportedEdit, match="license plate"):
        check_live_rules(state, analyzer.labels)


def test_a_person_rule_is_accepted_with_a_person_detector() -> None:
    analyzer = LiveAnalyzer.from_specs(["stub:color=red"])
    check_live_rules(person_rule("blur"), analyzer.labels)


def test_explicit_masks_on_tracks_are_refused() -> None:
    span = MaskSpan(start=0, op_id="op_1", request_id="r_1", effect=Effect(type="box"))
    state = TimelineState(masks={"trk_1": [span]})
    with pytest.raises(UnsupportedEdit, match="standing rules only"):
        check_live_rules(state, frozenset({"person"}))


@pytest.mark.parametrize(
    "state_update",
    [
        {"cuts": [{"start": 1.0, "end": 2.0}]},
        {"mutes": [{"start": 0.0, "end": 1.0, "op_id": "o", "request_id": "r", "speaker": None}]},
        {
            "audio_filters": [
                {
                    "start": 0.0,
                    "end": 1.0,
                    "op_id": "o",
                    "request_id": "r",
                    "filter": "denoise",
                }
            ]
        },
    ],
)
def test_cuts_and_audio_are_refused(state_update: dict[str, object]) -> None:
    state = TimelineState.model_validate(state_update)
    with pytest.raises(UnsupportedEdit):
        check_live_rules(state, frozenset({"person"}))


def test_a_background_edit_is_refused_for_now() -> None:
    """F-63's first step is offline only: live mode says so instead of streaming it unchanged."""
    span = {"start": 0.0, "op_id": "o", "request_id": "r", "keep": "person"}
    state = TimelineState.model_validate({"background": [{**span, "effect": {"type": "blur"}}]})
    with pytest.raises(UnsupportedEdit, match="doesn't change the background yet"):
        check_live_rules(state, frozenset({"person"}))


def test_a_removal_is_refused_with_its_own_reason() -> None:
    """F-16 needs frames after the one shown, which a stream doesn't have."""
    span = {"start": 0.0, "op_id": "o", "request_id": "r", "effect": {"type": "remove"}}
    state = TimelineState.model_validate({"masks": {"trk_1": [span]}})
    with pytest.raises(UnsupportedEdit, match="live mode can't remove anyone"):
        check_live_rules(state, frozenset({"person"}))


def test_the_example_log_masks_the_person_and_refuses_the_plate_rule() -> None:
    lines = EXAMPLE.read_text(encoding="utf-8").splitlines()
    person_only = OpLog.from_jsonl("\n".join(lines[:2])).state()  # header + the person rule
    assert [r.category for r in person_only.rules] == ["person"]
    check_live_rules(person_only, frozenset({"person"}))
    outs = run(pipeline_for(person_only), [make_frame(i) for i in range(30)])
    for out in outs:
        assert not red(out.image[SQUARE]).any()

    full = OpLog.from_jsonl(EXAMPLE.read_text(encoding="utf-8")).state()
    with pytest.raises(UnsupportedEdit, match="license plate"):
        check_live_rules(full, frozenset({"person"}))


def test_the_renderer_is_rebuilt_past_the_issue_limit_and_the_masks_still_apply(
    monkeypatch,
) -> None:
    # Each frame here has a new track with two keyframes 2 s apart (a gap longer than
    # MAX_GAP_SECONDS), rendered in the middle of the gap, where the box is held 1 s and so lost.
    # Every frame adds one issue. Past ISSUE_LIMIT the masker starts a new renderer, and the box
    # must still be drawn on every frame, including after the rebuild.
    built = []

    class RecordingRenderer(rules_module.FrameRenderer):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            built.append(self)

    monkeypatch.setattr(rules_module, "FrameRenderer", RecordingRenderer)
    masker = rule_masker(person_rule("box"))
    box = (0.1, 0.2, 0.4, 0.6)  # covers pixels around rows 24-72, columns 16-64
    image = np.full((HEIGHT, WIDTH, 3), GRAY, dtype=np.uint8)
    count = rules_module.ISSUE_LIMIT + 50
    for i in range(count):
        start = 1.0 + i * 0.1
        t = start + 1.0
        track = Track(
            track_id=f"trk_{i + 1}",
            label="person",
            source="detector",
            keyframes=[
                Keyframe(t=start, box=box, conf=0.9, state="detected"),
                Keyframe(t=start + 2.0, box=box, conf=0.9, state="detected"),
            ],
        )
        out = masker(image.copy(), t, [track])
        assert not out[48, 40].any(), f"the box is not drawn on frame {i}"

    assert len(built) >= 2, "the renderer was never rebuilt"
    assert all(len(r.issues) <= rules_module.ISSUE_LIMIT + 1 for r in built)
