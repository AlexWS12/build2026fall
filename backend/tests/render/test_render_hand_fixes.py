"""F-42 hand fixes in the render: a changed effect, and a corrected box. No GPU, no video files."""

import numpy as np

from vibe.api.targets import CORRECTED, corrected_track
from vibe.contract import AddMask, Effect, Keyframe, OpLog, RemoveMask, SetEffect, Track
from vibe.render import render_frame

W, H = 320, 240
LEFT = (0.0, 0.0, 0.25, 0.25)  # pixels x 0..80, y 0..60
RIGHT = (0.75, 0.75, 1.0, 1.0)  # pixels x 240..320, y 180..240


def noise() -> np.ndarray:
    return np.random.default_rng(0).integers(0, 256, (H, W, 3), dtype=np.uint8)


def detector_track(times: list[float], box: tuple[float, float, float, float] = LEFT) -> Track:
    keyframes = [Keyframe(t=t, box=box, conf=0.9, state="detected") for t in times]
    return Track(track_id="trk_1", label="person", source="detector", keyframes=keyframes)


def boxed(log: OpLog | None = None) -> OpLog:
    log = log or OpLog()
    log.append(
        AddMask(
            request_id="r_1",
            source="agent",
            targets=["trk_1"],
            effect=Effect(type="box", padding=0),
        )
    )
    return log


def test_a_changed_effect_is_what_the_renderer_draws() -> None:
    log = boxed()
    image = noise()
    tracks = [detector_track([0, 1, 2])]
    assert not render_frame(image, 1.0, log.state(), tracks)[:60, :80].any()  # black box

    log.append(
        SetEffect(
            request_id="r_2",
            source="user",
            targets=["trk_1"],
            effect=Effect(type="pixelate", padding=0),
        )
    )
    out = render_frame(image, 1.0, log.state(), tracks)

    assert out[:60, :80].any()  # no longer black
    assert not np.array_equal(out[:60, :80], image[:60, :80])  # still hidden: pixelated
    assert np.array_equal(out[60:, :], image[60:, :])  # and nothing new


def test_a_corrected_keyframe_replaces_the_one_on_its_frame_and_keeps_the_rest() -> None:
    original = detector_track([0.0, 0.5, 1.0])
    fixed = corrected_track(original, 0.5, RIGHT, tolerance=0.02)

    assert fixed.track_id.startswith(f"trk_1{CORRECTED}") and fixed.source == "user"
    assert [(k.t, k.box, k.state) for k in fixed.keyframes] == [
        (0.0, LEFT, "detected"),
        (0.5, RIGHT, "user"),
        (1.0, LEFT, "detected"),
    ]
    again = corrected_track(fixed, 1.0, RIGHT)
    assert again.track_id.count(CORRECTED) == 1  # named after the original, not nested


def test_the_render_follows_the_corrected_box_once_the_masks_move() -> None:
    original = detector_track([0.0, 0.5, 1.0])
    fixed = corrected_track(original, 0.5, RIGHT, tolerance=0.02)
    log = boxed()
    log.append(
        AddMask(
            request_id="r_2",
            source="user",
            targets=[fixed.track_id],
            effect=Effect(type="box", padding=0),
        )
    )
    log.append(RemoveMask(request_id="r_2", source="user", targets=["trk_1"]))
    image = noise()

    at_fix = render_frame(image, 0.5, log.state(), [original, fixed])
    assert not at_fix[180:, 240:].any()  # the right place is hidden
    assert np.array_equal(at_fix[:60, :80], image[:60, :80])  # the wrong one isn't any more

    away = render_frame(image, 1.0, log.state(), [original, fixed])
    assert not away[:60, :80].any()  # the next keyframe is untouched
