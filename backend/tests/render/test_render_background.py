"""Background edits in the renderer (F-63): everything but the people changes, the people stay
exactly as they are. Kept by shape where one fits (F-15), else by the padded box; no analysis, or
no person detected, is refused rather than changing the whole frame."""

from pathlib import Path

import numpy as np
import pytest
from pydantic import TypeAdapter
from render_clip import FRAMES

from vibe.contract import (
    AddMask,
    BackgroundEffect,
    Effect,
    Keyframe,
    OpLog,
    SetBackground,
    TimelineState,
    TimeRange,
    Track,
)
from vibe.modules.codegen import check, render_masked, sandbox_look
from vibe.render import FrameRenderer, UnsupportedEdit, check_rule_coverage, export
from vibe.render.background import KEEP_PADDING, apply_background, background_radius, rgb
from vibe.render.geometry import HOLD_SECONDS, Box, to_pixels
from vibe.video import VideoReader

W, H = 320, 240
BOX: Box = (0.25, 0.25, 0.75, 0.75)  # pixels 80..240 x 60..180
KEPT = to_pixels(BOX, KEEP_PADDING, W, H)  # the padded box: 56..264 x 42..198
GREEN = BackgroundEffect(type="color", color="#00b140")
BLUR = BackgroundEffect(type="blur")


def noise(seed: int = 0) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 256, (H, W, 3), dtype=np.uint8)


def person(track_id: str = "trk_a", box: Box = BOX, times=(0.0, 1.0, 2.0), **kw) -> Track:
    return Track(
        track_id=track_id,
        label=kw.pop("label", "person"),
        source=kw.pop("source", "detector"),
        keyframes=[Keyframe(t=t, box=box, conf=0.9, state="detected") for t in times],
    )


def state_of(*ops: object) -> TimelineState:
    log = OpLog()
    for i, op in enumerate(ops):
        log.append(op.model_copy(update={"request_id": f"r_{i}"}))  # type: ignore[attr-defined]
    return log.state()


def bg(effect: BackgroundEffect | None = GREEN, time_range: TimeRange | None = None):
    return SetBackground(request_id="r", source="agent", effect=effect, time_range=time_range)


def inside(rect: tuple[int, int, int, int]) -> np.ndarray:
    x1, y1, x2, y2 = rect
    where = np.zeros((H, W), dtype=bool)
    where[y1:y2, x1:x2] = True
    return where


def render(state: TimelineState, tracks: list[Track], t: float = 0.5, **kw) -> np.ndarray:
    return FrameRenderer(state, tracks, kw.pop("masks", None), analysed=True, **kw).render(
        noise(), t
    )


# --- The effect itself ------------------------------------------------------------------------


def test_a_colour_replaces_every_background_pixel_and_leaves_the_person_alone() -> None:
    image = noise()
    out = FrameRenderer(state_of(bg(GREEN)), [person()], analysed=True).render(image, 0.5)
    kept = inside(KEPT)
    assert (out[kept] == image[kept]).all()
    assert (out[~kept] == rgb("#00b140")).all()


def test_black_out_is_the_colour_black() -> None:
    out = render(state_of(bg(BackgroundEffect(type="color", color="#000000"))), [person()])
    assert (out[~inside(KEPT)] == 0).all()


def test_a_blur_changes_the_background_and_leaves_the_person_alone() -> None:
    image = noise()
    out = FrameRenderer(state_of(bg(BLUR)), [person()], analysed=True).render(image, 0.5)
    kept = inside(KEPT)
    assert (out[kept] == image[kept]).all()
    # Noise blurred is close to its mean everywhere: far less spread than the original.
    assert out[~kept].astype(float).std() < image[~kept].astype(float).std() / 3


def test_a_stronger_blur_is_wider() -> None:
    assert background_radius(W, H, 0) < background_radius(W, H, None) < background_radius(W, H, 1)
    weak = render(state_of(bg(BackgroundEffect(type="blur", strength=0))), [person()])
    strong = render(state_of(bg(BackgroundEffect(type="blur", strength=1))), [person()])
    corner = (slice(0, 30), slice(0, 40))
    assert strong[corner].astype(float).std() < weak[corner].astype(float).std()


def test_apply_background_checks_the_keep_region_size() -> None:
    from vibe.render import RenderError

    with pytest.raises(RenderError):
        apply_background(noise(), np.zeros((H, W + 1), dtype=bool), GREEN)


def test_with_everyone_kept_nothing_changes() -> None:
    image = noise()
    apply_background(image, np.ones((H, W), dtype=bool), BLUR)
    assert (image == noise()).all()


# --- When and where -----------------------------------------------------------------------------


def test_outside_its_range_the_frame_is_untouched() -> None:
    state = state_of(bg(GREEN, TimeRange(start=1, end=2)))
    assert (render(state, [person()], t=0.5) == noise()).all()
    assert (render(state, [person()], t=1.5)[0, 0] == rgb("#00b140")).all()
    assert (render(state, [person()], t=2.5) == noise()).all()


def test_a_range_starting_while_the_frame_is_on_screen_covers_it() -> None:
    state = state_of(bg(GREEN, TimeRange(start=1.01, end=2)))
    out = FrameRenderer(state, [person()], analysed=True).render(noise(), 1.0, until=1.04)
    assert (out[0, 0] == rgb("#00b140")).all()


def test_restoring_part_of_it_leaves_that_part_as_it_was() -> None:
    state = state_of(bg(GREEN), bg(None, TimeRange(start=1, end=2)))
    assert (render(state, [person()], t=1.5) == noise()).all()
    assert (render(state, [person()], t=0.5)[0, 0] == rgb("#00b140")).all()


def test_only_the_keep_label_is_kept() -> None:
    """A dog is background; two people are both kept."""
    left: Box = (0.0, 0.0, 0.3, 0.5)
    right: Box = (0.7, 0.5, 1.0, 1.0)
    image = noise()
    tracks = [person("p1", left), person("p2", right), person("d1", BOX, label="dog")]
    out = FrameRenderer(state_of(bg(GREEN)), tracks, analysed=True).render(image, 0.5)
    for box in (left, right):
        kept = inside(to_pixels(box, KEEP_PADDING, W, H))
        assert (out[kept] == image[kept]).all()
    assert (out[120, 160] == rgb("#00b140")).all()  # the dog's centre


def test_people_follow_the_hold_window_of_a_rule() -> None:
    """A person counts from HOLD_SECONDS before their first keyframe to HOLD_SECONDS after their
    last, as a standing rule masks them; outside that they're gone and all is background."""
    track = person(times=(2.0, 3.0))
    state = state_of(bg(GREEN))
    kept = inside(KEPT)
    assert (render(state, [track], t=2.0 - HOLD_SECONDS / 2)[kept] == noise()[kept]).all()
    assert (render(state, [track], t=3.0 + HOLD_SECONDS / 2)[kept] == noise()[kept]).all()
    assert (render(state, [track], t=0.5)[kept] == rgb("#00b140")).all()
    assert (render(state, [track], t=4.0)[kept] == rgb("#00b140")).all()


def test_live_tracks_replace_the_ones_given_up_front() -> None:
    renderer = FrameRenderer(state_of(bg(GREEN)), [], analysed=True)
    out = renderer.render(noise(), 0.5, tracks=[person()])
    kept = inside(KEPT)
    assert (out[kept] == noise()[kept]).all()
    assert (renderer.render(noise(), 0.5)[kept] == rgb("#00b140")).all()  # nobody given


def test_background_false_leaves_it_out() -> None:
    out = render(state_of(bg(GREEN)), [person()], background=False)
    assert (out == noise()).all()


# --- Masks come first, and stay ---------------------------------------------------------------


def test_a_masked_person_stays_masked() -> None:
    mask = AddMask(request_id="r", source="agent", targets=["trk_a"], effect=Effect(type="box"))
    out = render(state_of(mask, bg(BLUR)), [person()])
    assert (out[inside(to_pixels(BOX, 0.15, W, H))] == 0).all()


def test_a_masked_thing_in_the_background_is_never_brought_back() -> None:
    """The background is worked out from the masked frame: a blurred black box stays dark."""
    plate: Box = (0.0, 0.8, 0.2, 1.0)
    mask = AddMask(request_id="r", source="agent", targets=["plate"], effect=Effect(type="box"))
    tracks = [person(), person("plate", plate, label="license_plate")]
    out = render(state_of(mask, bg(BLUR)), tracks)
    x1, y1, x2, y2 = to_pixels(plate, 0.15, W, H)
    centre = out[(y1 + y2) // 2 - 5 : (y1 + y2) // 2 + 5, (x1 + x2) // 2 - 5 : (x1 + x2) // 2 + 5]
    assert centre.astype(float).mean() < 40


# --- Refused rather than guessed ----------------------------------------------------------------


@pytest.mark.parametrize("analysed", [None, False])
def test_without_an_analysis_it_is_refused(analysed: bool | None) -> None:
    with pytest.raises(UnsupportedEdit, match="analyse it first"):
        FrameRenderer(state_of(bg(GREEN)), [person()], analysed=analysed)


def test_with_no_person_detected_it_is_refused() -> None:
    drawn = person(source="user")  # a box drawn by hand says nothing about who else is there
    with pytest.raises(UnsupportedEdit, match="no person was detected"):
        check_rule_coverage(state_of(bg(GREEN)), [drawn, person("d", label="dog")])
    check_rule_coverage(state_of(bg(GREEN)), [person()])  # fine


# --- Shapes (F-15): the person's outline where a mask fits, the box otherwise --------------------


def ellipse(box: Box) -> np.ndarray:
    ys, xs = np.mgrid[0:H, 0:W]
    cx, cy = (xs + 0.5) / W, (ys + 0.5) / H
    rx, ry = (box[2] - box[0]) / 2, (box[3] - box[1]) / 2
    return ((cx - box[0] - rx) / rx) ** 2 + ((cy - box[1] - ry) / ry) ** 2 <= 1


class Lookup:
    def __init__(self, found: np.ndarray | None = None, fails: bool = False) -> None:
        self.found, self.fails = found, fails

    def mask(self, track_id: str, t: float, box: Box) -> np.ndarray | None:
        if self.fails:
            raise RuntimeError("decode failed")
        return self.found


def test_with_a_shape_the_person_is_kept_by_their_outline() -> None:
    image = noise()
    renderer = FrameRenderer(state_of(bg(GREEN)), [person()], Lookup(ellipse(BOX)), analysed=True)
    out = renderer.render(image, 1.0)  # on a keyframe
    shape = ellipse(BOX)
    assert (out[shape] == image[shape]).all()
    assert (out[62:66, 82:86] == rgb("#00b140")).all()  # the box's corner, outside the outline
    assert renderer.keep_shape_use.shape == 1 and renderer.keep_shape_use.box == 0


@pytest.mark.parametrize("lookup", [Lookup(None), Lookup(fails=True)])
def test_without_a_usable_shape_the_padded_box_is_kept(lookup: Lookup) -> None:
    image = noise()
    renderer = FrameRenderer(state_of(bg(GREEN)), [person()], lookup, analysed=True)
    out = renderer.render(image, 1.0)
    kept = inside(KEPT)
    assert (out[kept] == image[kept]).all()
    assert (out[~kept] == rgb("#00b140")).all()
    assert renderer.keep_shape_use.box == 1 and renderer.keep_shape_use.shape == 0


def test_a_held_box_is_kept_whole_even_with_shapes() -> None:
    """Past the track's end the box is held: no shape there, the whole box is kept."""
    renderer = FrameRenderer(state_of(bg(GREEN)), [person()], Lookup(ellipse(BOX)), analysed=True)
    image = noise()
    out = renderer.render(image, 2.2)
    assert (out[62:66, 82:86] == image[62:66, 82:86]).all()
    assert renderer.keep_shape_use.box == 1


# --- Export ---------------------------------------------------------------------------------------

HERE = Path(__file__).parent
TRACKS = TypeAdapter(list[Track]).validate_json((HERE / "render_session.tracks.json").read_bytes())
INNER = (slice(80, 160), slice(100, 220))  # well inside trk_1's box (rows, columns)
CORNER = (slice(0, 30), slice(0, 40))  # outside its padded box


def frame_at(path: Path, t: float) -> np.ndarray:
    with VideoReader(path) as reader:
        return reader.read_at(t).image.astype(np.int16)


def test_the_export_changes_the_background_and_keeps_the_person(
    pattern_clip: Path, tmp_path: Path
) -> None:
    state = state_of(bg(GREEN, TimeRange(start=0, end=2)))
    out = tmp_path / "green.mp4"
    result = export(pattern_clip, state, TRACKS, out, analysed=True)
    assert result.frames == FRAMES
    assert result.keep_shape_use.box > 0 and result.keep_shape_use.shape == 0
    for t in (0.2, 1.5):
        edited, source = frame_at(out, t), frame_at(pattern_clip, t)
        assert np.abs(edited[CORNER] - np.array(rgb("#00b140"))).max() <= 8
        assert np.abs(edited[INNER] - source[INNER]).mean() < 3  # the person, as it was
    late = frame_at(out, 2.5)
    # The range is over: the source again (give or take the encoder's chroma), not green.
    assert np.abs(late[CORNER] - frame_at(pattern_clip, 2.5)[CORNER]).mean() < 8
    assert np.abs(late[CORNER] - np.array(rgb("#00b140"))).mean() > 50


def test_the_export_refuses_it_without_an_analysis(pattern_clip: Path, tmp_path: Path) -> None:
    with pytest.raises(UnsupportedEdit, match="analyse it first"):
        export(pattern_clip, state_of(bg(BLUR)), TRACKS, tmp_path / "x.mp4", analysed=False)
    assert list(tmp_path.iterdir()) == []


HALF = check("def edit_frame(frame, t):\n    return frame // 2\n")


def test_with_a_look_the_background_is_drawn_once_before_it(
    pattern_clip: Path, tmp_path: Path
) -> None:
    """Background, then the look (so it darkens the green too), then the masks only: drawing the
    background again after the look would bring back full green."""
    out = tmp_path / "looked.mp4"
    export(pattern_clip, state_of(bg(GREEN)), TRACKS, out, analysed=True, look=sandbox_look(HALF))
    half_green = np.array(rgb("#00b140")) // 2
    assert np.abs(frame_at(out, 0.5)[CORNER] - half_green).max() <= 8


def test_the_look_preview_draws_the_background_once_too(pattern_clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "preview.mp4"
    render_masked(HALF, pattern_clip, out, state_of(bg(GREEN)), TRACKS, analysed=True, seconds=1)
    half_green = np.array(rgb("#00b140")) // 2
    assert np.abs(frame_at(out, 0.5)[CORNER] - half_green).max() <= 8
