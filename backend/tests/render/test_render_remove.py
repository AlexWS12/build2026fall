"""Removing a target (F-16, D-038) on synthetic clips: a still background with a checkered red
"person" square. Where it moves, its place is filled with the background (within the codec's
rounding); where it never moves, or the camera moves, it's covered and reported instead. Never
visible either way (privacy fails closed). No real footage, no quality number."""

from collections.abc import Callable
from pathlib import Path

import av
import numpy as np
import pytest
from pydantic import ValidationError

from vibe.contract import (
    AddMask,
    BackgroundEffect,
    Effect,
    Keyframe,
    OpLog,
    Rule,
    SetBackground,
    TimelineState,
    TimeRange,
    Track,
)
from vibe.modules.codegen import check, sandbox_look
from vibe.render import FrameRenderer, export
from vibe.render import remove as rm
from vibe.render.geometry import to_pixels
from vibe.video import FrameIndex, VideoReader

W, H, FPS, SECONDS = 160, 120, 10, 3
SIDE = 20  # the square, in pixels
Y = 50  # its top
REMOVE = Effect(type="remove")

ClipMaker = Callable[..., tuple[Path, Track]]


def background(shift: int = 0) -> np.ndarray:
    """A smooth pattern, detailed enough that a moved camera shows in 8 px blocks."""
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    x = x + shift
    value = 128 + 90 * np.sin(2 * np.pi * x / 24) * np.cos(2 * np.pi * y / 30)
    image = np.stack([value, 0.8 * value + 20, 0.6 * value + 40], axis=-1)
    return np.clip(np.rint(image), 0, 255).astype(np.uint8)


def checkers() -> np.ndarray:
    """The "person": red and white 4 px squares, so a cover that leaves detail would show."""
    y, x = np.mgrid[0:SIDE, 0:SIDE]
    white = ((x // 4 + y // 4) % 2).astype(bool)
    square = np.zeros((SIDE, SIDE, 3), dtype=np.uint8)
    square[...] = (230, 20, 20)
    square[white] = (250, 250, 250)
    return square


def x_at(t: float, moving: bool) -> int:
    return round(10 + 40 * t) if moving else (W - SIDE) // 2


def write_clip(path: Path, *, moving: bool = True, pan: bool = False) -> Track:
    """The clip and the square's track (a keyframe on every frame, like a detector's)."""
    keyframes = []
    with av.open(str(path), "w") as out:
        stream = out.add_stream("libx264", rate=FPS)
        stream.width, stream.height, stream.pix_fmt = W, H, "yuv444p"
        stream.options = {"qp": "0"}
        for n in range(SECONDS * FPS):
            t = n / FPS
            image = background(shift=3 * n if pan else 0)
            x = x_at(t, moving)
            image[Y : Y + SIDE, x : x + SIDE] = checkers()
            out.mux(stream.encode(av.VideoFrame.from_ndarray(image, format="rgb24")))
            box = (x / W, Y / H, (x + SIDE) / W, (Y + SIDE) / H)
            keyframes.append(Keyframe(t=t, box=box, conf=0.9, state="detected"))
        out.mux(stream.encode())
    return Track(track_id="trk_p", label="person", source="detector", keyframes=keyframes)


@pytest.fixture(scope="module")
def clips(tmp_path_factory: pytest.TempPathFactory) -> dict[str, tuple[Path, Track]]:
    folder = tmp_path_factory.mktemp("remove")
    made = {}
    for name, kw in {
        "moving": {"moving": True},
        "still": {"moving": False},
        "pan": {"moving": False, "pan": True},
    }.items():
        path = folder / f"{name}.mp4"
        made[name] = (path, write_clip(path, **kw))
    return made


def removing(time_range: TimeRange | None = None, *more: object) -> TimelineState:
    log = OpLog()
    log.append(
        AddMask(
            request_id="r_0",
            source="agent",
            targets=["trk_p"],
            effect=REMOVE,
            time_range=time_range,
        )
    )
    for i, op in enumerate(more, start=1):
        log.append(op.model_copy(update={"request_id": f"r_{i}"}))  # type: ignore[attr-defined]
    return log.state()


def render_at(
    clip: Path, state: TimelineState, tracks: list[Track], t: float, **kw
) -> tuple[np.ndarray, np.ndarray, FrameRenderer]:
    """(source frame, rendered frame, renderer) at ``t``, plates worked out from the clip."""
    index = FrameIndex.build(clip)
    plates = kw.pop("plates", None)
    if plates is None:
        plates = rm.build_plates(clip, state, tracks, index)
    renderer = FrameRenderer(state, tracks, plates=plates, analysed=True, **kw)
    with VideoReader(clip, index=index) as reader:
        frame = reader.read_at(t)
    return frame.image, renderer.render(frame.image, frame.time), renderer


def region(track: Track, t: float, padding: float = 0.15) -> tuple[slice, slice]:
    k = next(k for k in track.keyframes if abs(k.t - t) < 1e-6)
    x1, y1, x2, y2 = to_pixels(k.box, padding, W, H)
    return slice(y1, y2), slice(x1, x2)


def red_pixels(image: np.ndarray) -> int:
    """Pixels of the square's red: none may be left where it was removed or covered."""
    r, g, b = (image[..., i].astype(int) for i in range(3))
    return int(((r > 180) & (g < 90) & (b < 90)).sum())


def detail(image: np.ndarray) -> float:
    """How much the square's 4 px checkers show: mean difference between neighbours."""
    a = image.astype(np.float32)
    return float(np.abs(np.diff(a, axis=1)).mean() + np.abs(np.diff(a, axis=0)).mean())


# --- A target that moves: filled with the background ------------------------------------------


@pytest.mark.parametrize("t", [0.5, 1.5, 2.5])
def test_a_moving_target_is_replaced_by_the_background(clips, t: float) -> None:
    clip, track = clips["moving"]
    source, out, renderer = render_at(clip, removing(), [track], t)
    where = region(track, t)
    assert red_pixels(source[where]) > 50  # it's there to begin with
    assert red_pixels(out[where]) == 0
    expected = background().astype(np.int16)[where]
    assert np.abs(out[where].astype(np.int16) - expected).max() <= 6
    outside = np.ones((H, W), dtype=bool)
    outside[where] = False
    assert np.array_equal(out[outside], source[outside])  # nothing else changes
    assert renderer.issues == []


def test_outside_its_range_it_stays_as_it_was(clips) -> None:
    clip, track = clips["moving"]
    source, out, _ = render_at(clip, removing(TimeRange(start=0, end=1)), [track], 2.0)
    assert np.array_equal(out, source)


def test_the_plate_never_holds_any_track_and_is_cut_to_the_area(clips) -> None:
    clip, track = clips["moving"]
    plates = rm.build_plates(clip, removing(), [track])
    assert [(p.start, p.end) for p in plates] == [(0.0, 2.0), (2.0, 3.0)]
    for plate in plates:
        assert plate.still
        x1, y1, x2, y2 = plate.rect
        assert plate.image.shape == (y2 - y1, x2 - x1, 3)
        assert (x2 - x1) * (y2 - y1) < W * H  # only around the target
        assert red_pixels(plate.image) == 0
        assert plate.known.all() and not plate.inpainted.any()


# --- A target that never moves: inpainted, or covered ------------------------------------------


def test_a_target_that_never_moves_is_covered_without_inpainting(
    clips, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rm, "_cv2", lambda: None)  # the base install: no OpenCV
    clip, track = clips["still"]
    source, out, renderer = render_at(clip, removing(), [track], 1.0)
    where = region(track, 1.0)
    assert red_pixels(out[where]) == 0
    assert detail(out[where]) < detail(source[where]) / 4  # the checkers are gone
    assert [i.message for i in renderer.issues] == [rm.NEVER_EMPTY]


def mean_fill(image: np.ndarray, hole: np.ndarray) -> np.ndarray:
    filled = image.copy()
    filled[hole] = image[~hole].mean(axis=0).astype(np.uint8)
    return filled


def test_a_target_that_never_moves_is_inpainted_when_it_can_be(
    clips, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rm, "inpaint", mean_fill)
    clip, track = clips["still"]
    _, out, renderer = render_at(clip, removing(), [track], 1.0)
    where = region(track, 1.0)
    assert red_pixels(out[where]) == 0
    assert detail(out[where]) < 1  # one flat colour from around it
    assert [i.message for i in renderer.issues] == [rm.INPAINTED]


def test_with_opencv_its_telea_inpainting_is_used(clips) -> None:
    pytest.importorskip("cv2")  # the vision extra; CI's base install skips this
    clip, track = clips["still"]
    _, out, renderer = render_at(clip, removing(), [track], 1.0)
    assert red_pixels(out[region(track, 1.0)]) == 0
    assert [i.message for i in renderer.issues] == [rm.INPAINTED]


# --- The camera moves: covered ------------------------------------------------------------------


def test_when_the_camera_moves_it_is_covered_and_said(clips) -> None:
    clip, track = clips["pan"]
    plates = rm.build_plates(clip, removing(), [track])
    assert plates and not any(p.still for p in plates)
    source, out, renderer = render_at(clip, removing(), [track], 1.0, plates=plates)
    where = region(track, 1.0)
    assert red_pixels(out[where]) == 0
    assert detail(out[where]) < detail(source[where]) / 4
    assert [i.message for i in renderer.issues] == [rm.CAMERA_MOVES]
    assert rm.CAMERA_MOVES == "camera moves: covered instead of removed"


# --- Fails closed -------------------------------------------------------------------------------


def test_without_plates_it_is_covered_and_said(clips) -> None:
    clip, track = clips["moving"]
    source, out, renderer = render_at(clip, removing(), [track], 1.0, plates=rm.Plates())
    where = region(track, 1.0)
    assert red_pixels(out[where]) == 0 and detail(out[where]) < detail(source[where]) / 4
    assert [i.message for i in renderer.issues] == [rm.NO_PLATE]


def test_a_frame_renderer_given_no_plates_covers_it_too(clips) -> None:
    clip, track = clips["moving"]
    with VideoReader(clip) as reader:
        frame = reader.read_at(1.0)
    renderer = FrameRenderer(removing(), [track])
    out = renderer.render(frame.image, frame.time)
    assert red_pixels(out[region(track, 1.0)]) == 0
    assert [i.message for i in renderer.issues] == [rm.NO_PLATE]


def test_a_region_outside_the_plate_is_covered_not_part_filled(clips) -> None:
    clip, track = clips["moving"]
    plates = rm.build_plates(clip, removing(), [track])
    plate = plates.at(1.0)
    assert plate is not None
    image = np.zeros((H, W, 3), np.uint8)
    x1, y1, x2, y2 = plate.rect
    with pytest.raises(LookupError):
        rm.fill(plate, image, (max(0, x1 - 1), y1, x2, y2))
    assert not image.any()  # nothing written


def test_a_hole_in_the_plate_is_never_part_filled() -> None:
    known = np.ones((10, 10), bool)
    known[5, 5] = False
    plate = rm.Plate(
        0, 2, True, (0, 0, 10, 10), np.full((10, 10, 3), 7, np.uint8), known, ~np.ones_like(known)
    )
    image = np.zeros((10, 10, 3), np.uint8)
    with pytest.raises(LookupError):
        rm.fill(plate, image, (0, 0, 10, 10))
    assert not image.any()
    where = np.zeros((10, 10), bool)
    where[:4, :4] = True  # only known pixels: filled
    assert rm.fill(plate, image, (0, 0, 10, 10), where) is False
    assert (image[:4, :4] == 7).all() and not image[4:, 4:].any()


def test_a_removed_id_with_no_track_covers_the_whole_frame(clips) -> None:
    clip, _ = clips["moving"]
    with VideoReader(clip) as reader:
        frame = reader.read_at(1.0)
    renderer = FrameRenderer(removing(), [], plates=rm.Plates())
    out = renderer.render(frame.image, frame.time)
    assert red_pixels(out) == 0
    assert renderer.issues[0].message.startswith("no track with this id")


def test_a_lost_target_is_reported_and_still_handled(clips) -> None:
    clip, track = clips["moving"]
    short = track.model_copy(update={"keyframes": track.keyframes[:10]})  # lost after 0.9 s
    _, out, renderer = render_at(clip, removing(), [short], 2.0)
    assert "lost, so its nearest known box stays masked" in [i.message for i in renderer.issues]


# --- With other edits -----------------------------------------------------------------------------


def test_another_mask_is_drawn_over_a_filled_place(clips) -> None:
    """Filled first, then the other masks: a plate (pixels from other frames) never paints over
    a mask."""
    clip, track = clips["moving"]
    other = Track(
        track_id="trk_o",
        label="face",
        source="detector",
        keyframes=[
            Keyframe(t=t / 10, box=(0.0, 0.3, 1.0, 0.7), conf=0.9, state="detected")
            for t in range(31)
        ],
    )
    box = AddMask(request_id="r", source="agent", targets=["trk_o"], effect=Effect(type="box"))
    _, out, _ = render_at(clip, removing(None, box), [track, other], 1.0)
    assert not out[region(track, 1.0)].any()  # black, as the box mask over it says


def test_a_background_edit_does_not_keep_a_removed_person(clips) -> None:
    clip, track = clips["moving"]
    green = SetBackground(
        request_id="r", source="agent", effect=BackgroundEffect(type="color", color="#00b140")
    )
    _, out, _ = render_at(clip, removing(None, green), [track], 1.0)
    where = region(track, 1.0)
    assert (np.abs(out[where].astype(int) - (0, 177, 64)).max(axis=-1) <= 1).all()


def test_removals_false_skips_them(clips) -> None:
    clip, track = clips["moving"]
    source, out, renderer = render_at(clip, removing(), [track], 1.0, removals=False)
    assert np.array_equal(out, source) and renderer.issues == []


def test_a_standing_rule_cannot_remove() -> None:
    with pytest.raises(ValidationError, match="can't remove"):
        Rule(category="person", effect=REMOVE)


# --- Plates: lookup and cache -----------------------------------------------------------------


def test_plates_are_looked_up_by_time() -> None:
    blank = np.zeros((1, 1, 3), np.uint8)
    flags = np.ones((1, 1), bool)
    plates = rm.Plates(
        [rm.Plate(2, 4, True, (0, 0, 1, 1), blank, flags, ~flags) for _ in range(1)]
        + [rm.Plate(0, 2, False, (0, 0, 1, 1), blank, flags, ~flags)]
    )
    assert plates.at(-1) is None and plates.at(4) is None
    assert plates.at(0).start == 0 and plates.at(1.99).start == 0 and plates.at(2).start == 2


def test_plates_save_and_load(clips, tmp_path: Path) -> None:
    clip, track = clips["moving"]
    plates = rm.build_plates(clip, removing(), [track])
    path = tmp_path / "cache" / "plates-x.npz"
    rm.save_plates(path, plates)
    loaded = rm.load_plates(path)
    assert loaded is not None and len(loaded) == len(plates)
    for a, b in zip(plates, loaded, strict=True):
        assert (a.start, a.end, a.still, a.rect) == (b.start, b.end, b.still, b.rect)
        assert np.array_equal(a.image, b.image) and np.array_equal(a.known, b.known)
    assert rm.load_plates(tmp_path / "missing.npz") is None
    (tmp_path / "bad.npz").write_bytes(b"not a zip")
    assert rm.load_plates(tmp_path / "bad.npz") is None


def test_the_cache_key_changes_with_what_is_removed_and_the_tracks(clips) -> None:
    _, track = clips["moving"]
    key = rm.plates_key("a" * 64, removing(), [track])
    assert key.startswith("plates-")
    assert key == rm.plates_key("a" * 64, removing(), [track])
    assert key != rm.plates_key("b" * 64, removing(), [track])
    assert key != rm.plates_key("a" * 64, removing(TimeRange(start=0, end=1)), [track])
    moved = track.model_copy(update={"keyframes": track.keyframes[:-1]})
    assert key != rm.plates_key("a" * 64, removing(), [moved])


def test_nothing_removed_needs_no_plates(clips) -> None:
    clip, track = clips["moving"]
    blur = AddMask(request_id="r", source="agent", targets=["trk_p"], effect=Effect(type="blur"))
    state = OpLog([blur]).state()
    assert not rm.has_removals(state)
    assert len(rm.build_plates(clip, state, [track])) == 0


# --- Export ---------------------------------------------------------------------------------------


def frame_at(path: Path, t: float) -> np.ndarray:
    with VideoReader(path) as reader:
        return reader.read_at(t).image


def test_the_export_removes_it(clips, tmp_path: Path) -> None:
    clip, track = clips["moving"]
    out = tmp_path / "removed.mp4"
    result = export(clip, removing(), [track], out, analysed=True)
    assert result.issues == ()
    for t in (0.5, 1.5, 2.5):
        where = region(track, t)
        frame = frame_at(out, t)
        assert red_pixels(frame[where]) == 0
        expected = background().astype(np.int16)[where]
        # x264 at CRF 18 on top of the plate: close, not exact.
        assert np.abs(frame[where].astype(np.int16) - expected).mean() <= 6


def test_the_export_lists_what_was_covered(clips, tmp_path: Path) -> None:
    clip, track = clips["pan"]
    result = export(clip, removing(), [track], tmp_path / "pan.mp4", analysed=True)
    assert [(i.track_id, i.message) for i in result.issues] == [("trk_p", rm.CAMERA_MOVES)]
    assert result.issues[0].first_seen == 0 and result.issues[0].last_seen == pytest.approx(2.9)
    assert red_pixels(frame_at(tmp_path / "pan.mp4", 1.0)[region(track, 1.0)]) == 0


def test_given_plates_are_used_as_they_are(clips, tmp_path: Path) -> None:
    clip, track = clips["moving"]
    result = export(clip, removing(), [track], tmp_path / "x.mp4", plates=rm.Plates())
    assert {i.message for i in result.issues} == {rm.NO_PLATE}
    assert red_pixels(frame_at(tmp_path / "x.mp4", 1.0)[region(track, 1.0)]) == 0


HALF = check("def edit_frame(frame, t):\n    return frame // 2\n")


def test_with_a_look_it_is_removed_once_before_it(clips, tmp_path: Path) -> None:
    """Filled, then the look (so it darkens the fill too), and not filled again after it: that
    would bring back the un-darkened background."""
    clip, track = clips["moving"]
    out = tmp_path / "looked.mp4"
    result = export(clip, removing(), [track], out, analysed=True, look=sandbox_look(HALF))
    assert result.issues == ()
    where = region(track, 1.0)
    expected = background().astype(np.int16)[where] // 2
    assert np.abs(frame_at(out, 1.0)[where].astype(np.int16) - expected).mean() <= 6


def test_with_a_look_what_was_covered_is_still_listed(clips, tmp_path: Path) -> None:
    clip, track = clips["pan"]
    out = tmp_path / "looked.mp4"
    result = export(clip, removing(), [track], out, analysed=True, look=sandbox_look(HALF))
    assert rm.CAMERA_MOVES in {i.message for i in result.issues}


# --- Shapes (F-15): the fill follows the target's outline where a mask fits ----------------------

SHAPE_BOX = (0.25, 0.25, 0.75, 0.75)


def ellipse(box: tuple[float, float, float, float]) -> np.ndarray:
    ys, xs = np.mgrid[0:H, 0:W]
    cx, cy = (xs + 0.5) / W, (ys + 0.5) / H
    rx, ry = (box[2] - box[0]) / 2, (box[3] - box[1]) / 2
    return ((cx - box[0] - rx) / rx) ** 2 + ((cy - box[1] - ry) / ry) ** 2 <= 1


class Lookup:
    def __init__(self, found: np.ndarray | None = None, fails: bool = False) -> None:
        self.found, self.fails = found, fails

    def mask(self, track_id: str, t: float, box: tuple) -> np.ndarray | None:
        if self.fails:
            raise RuntimeError("decode failed")
        return self.found


def flat_plates(value: int = 7) -> rm.Plates:
    known = np.ones((H, W), bool)
    image = np.full((H, W, 3), value, np.uint8)
    return rm.Plates([rm.Plate(0, 10, True, (0, 0, W, H), image, known, ~known)])


def still_square() -> Track:
    keyframes = [Keyframe(t=t, box=SHAPE_BOX, conf=0.9, state="detected") for t in (0.0, 1.0)]
    return Track(track_id="trk_p", label="person", source="detector", keyframes=keyframes)


def test_with_a_shape_only_the_outline_is_filled() -> None:
    image = np.full((H, W, 3), 200, np.uint8)
    lookup = Lookup(ellipse(SHAPE_BOX))
    renderer = FrameRenderer(removing(), [still_square()], lookup, plates=flat_plates())
    out = renderer.render(image, 1.0)  # on a keyframe
    shape = ellipse(SHAPE_BOX)
    assert (out[shape] == 7).all()
    x1, y1, _, _ = to_pixels(SHAPE_BOX, 0, W, H)
    assert (out[y1 : y1 + 3, x1 : x1 + 3] == 200).all()  # the box's corner, outside the outline
    assert renderer.shape_use["trk_p"].shape == 1 and renderer.issues == []


@pytest.mark.parametrize("lookup", [Lookup(None), Lookup(fails=True)])
def test_without_a_usable_shape_the_padded_box_is_filled(lookup: Lookup) -> None:
    image = np.full((H, W, 3), 200, np.uint8)
    renderer = FrameRenderer(removing(), [still_square()], lookup, plates=flat_plates())
    out = renderer.render(image, 1.0)
    x1, y1, x2, y2 = to_pixels(SHAPE_BOX, 0.15, W, H)
    assert (out[y1:y2, x1:x2] == 7).all()
    assert renderer.shape_use["trk_p"].box == 1
