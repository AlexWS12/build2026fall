"""F-65 phase 2: a whole-frame look (generated code, run in its sandbox) in the export and the
app's preview. The masks are drawn before the look and again after it: before, so a look that
moves pixels (a mirror, a roll) has no unmasked pixels to move; after, so a look can't paint
over a mask. A look that fails stops the render and leaves no file."""

from pathlib import Path

import numpy as np
import pytest
from pydantic import TypeAdapter
from render_clip import FPS, FRAMES, HEIGHT, WIDTH

from vibe.contract import AddMask, Cut, Effect, OpLog, TimelineState, TimeRange, Track
from vibe.modules.codegen import check, render_masked, sandbox_look
from vibe.render import LookFailed, UnsupportedEdit, export, with_look
from vibe.video import Frame, VideoReader, probe

HERE = Path(__file__).parent
TRACKS = TypeAdapter(list[Track]).validate_json((HERE / "render_session.tracks.json").read_bytes())
INNER = (slice(80, 160), slice(100, 220))  # well inside trk_1's box (rows, columns)
CORNER = (slice(0, 40), slice(0, 50))  # outside the box and its padding

WHITE = check("def edit_frame(frame, t):\n    return np.full_like(frame, 255)\n")
FAILS_LATE = check(
    "def edit_frame(frame, t):\n"
    "    if t > 1.0:\n"
    "        return frame[:2]\n"  # the wrong shape: the sandbox refuses it
    "    return frame\n"
)


def boxed(*extra: object) -> TimelineState:
    log = OpLog()
    log.append(
        AddMask(request_id="r_1", source="agent", targets=["trk_1"], effect=Effect(type="box"))
    )
    for i, op in enumerate(extra):
        log.append(op.model_copy(update={"request_id": f"r_{i + 2}"}))  # type: ignore[attr-defined]
    return log.state()


def mean_at(path: Path, t: float, region: tuple[slice, slice]) -> float:
    with VideoReader(path) as reader:
        return float(reader.read_at(t).image[region].astype(np.float64).mean())


def test_the_look_comes_first_and_the_masks_are_drawn_over_it(
    pattern_clip: Path, tmp_path: Path
) -> None:
    out = tmp_path / "looked.mp4"
    result = export(pattern_clip, boxed(), TRACKS, out, look=sandbox_look(WHITE))

    assert result.frames == FRAMES
    for t in (0.2, 1.5, 2.8):
        assert mean_at(out, t, CORNER) > 240  # the look: white everywhere...
        assert mean_at(out, t, INNER) < 15  # ...except the black box, drawn after it


def test_a_look_that_fails_fails_the_export_and_leaves_nothing(
    pattern_clip: Path, tmp_path: Path
) -> None:
    out = tmp_path / "failed.mp4"
    with pytest.raises(LookFailed, match="generated look failed"):
        export(pattern_clip, boxed(), TRACKS, out, look=sandbox_look(FAILS_LATE))
    assert list(tmp_path.iterdir()) == []  # no export, no half-written temp file


def test_without_a_look_the_export_is_unchanged(pattern_clip: Path, tmp_path: Path) -> None:
    plain = export(pattern_clip, boxed(), TRACKS, tmp_path / "plain.mp4")
    assert plain.frames == FRAMES
    assert mean_at(plain.path, 0.2, INNER) < 15
    assert mean_at(plain.path, 0.2, CORNER) < 240  # the test pattern, not white


def test_cut_frames_never_reach_the_look(pattern_clip: Path, tmp_path: Path) -> None:
    seen: list[float] = []

    def look(frames):  # a plain function: export takes any look
        seen.extend(t for _, t in frames)
        return [image for image, _ in frames]

    state = boxed(Cut(request_id="x", source="agent", time_range=TimeRange(start=1, end=2)))
    export(pattern_clip, state, TRACKS, tmp_path / "cut.mp4", look=look)
    assert len(seen) == FRAMES - FPS
    assert not any(1 <= t < 2 for t in seen)


def test_with_look_batches_and_checks_what_comes_back() -> None:
    frames = [Frame(index=i, time=i / 10, image=np.zeros((4, 4, 3), np.uint8)) for i in range(5)]
    batches: list[int] = []

    def look(batch):
        batches.append(len(batch))
        return [image + 1 for image, _ in batch]

    out = list(with_look(frames, look, batch=2))
    assert batches == [2, 2, 1]
    assert all(int(image.max()) == 1 for _, image in out)

    with pytest.raises(LookFailed, match="returned 1 frames for 2"):
        list(with_look(frames, lambda batch: [batch[0][0]], batch=2))
    with pytest.raises(LookFailed, match="expected uint8"):
        list(with_look(frames, lambda b: [i.astype(np.float32) for i, _ in b], batch=2))
    assert list(with_look(frames, None)) == [(f, f.image) for f in frames]


# --- The app's preview: the same order, a few seconds, silent ------------------------------


def test_the_preview_draws_the_masks_over_the_look(pattern_clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "preview.mp4"
    frames = render_masked(WHITE, pattern_clip, out, boxed(), TRACKS, analysed=True, seconds=1)

    assert frames == pytest.approx(FPS, abs=1)
    info = probe(out)
    assert (info.width, info.height) == (WIDTH, HEIGHT)
    assert info.audio is None
    assert mean_at(out, 0.5, CORNER) > 240
    assert mean_at(out, 0.5, INNER) < 15


def test_the_preview_fails_closed(pattern_clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "preview.mp4"
    with pytest.raises(LookFailed):
        render_masked(FAILS_LATE, pattern_clip, out, boxed(), TRACKS, analysed=True, seconds=2)
    assert list(tmp_path.iterdir()) == []


def test_the_preview_refuses_what_export_refuses(pattern_clip: Path, tmp_path: Path) -> None:
    from vibe.contract import AddRule, Rule

    rule = AddRule(
        request_id="x", source="agent", rule=Rule(category="face", effect=Effect(type="blur"))
    )
    with pytest.raises(UnsupportedEdit):  # a rule with no analysis would show everyone
        render_masked(WHITE, pattern_clip, tmp_path / "p.mp4", boxed(rule), TRACKS, analysed=False)
    assert list(tmp_path.iterdir()) == []


# --- A look that moves pixels: masks before the look too (review of #116) --------------------

MIRROR = check("def edit_frame(frame, t):\n    return frame[:, ::-1]\n")  # the stub's mirror
LEFT = Track.model_validate(
    {
        "track_id": "trk_left",
        "label": "person",
        "source": "detector",
        "keyframes": [
            {"t": t, "box": (0.05, 0.1, 0.35, 0.5), "conf": 0.9, "state": "detected"}
            for t in (0.0, 1.0, 2.0, 3.0)
        ],
    }
)
LEFT_REGION = (slice(24, 120), slice(16, 112))  # the box in pixels (rows, columns), no padding


def masked_left(effect: str) -> TimelineState:
    log = OpLog()
    log.append(
        AddMask(request_id="r_1", source="agent", targets=["trk_left"], effect=Effect(type=effect))
    )
    return log.state()


def small_gray(image: np.ndarray) -> np.ndarray:
    """Grayscale at a quarter of the size: enough to find a patch, cheap to slide."""
    gray = image.astype(np.float64).mean(axis=2)
    h, w = gray.shape[0] // 4 * 4, gray.shape[1] // 4 * 4
    return gray[:h, :w].reshape(h // 4, 4, w // 4, 4).mean(axis=(1, 3))


def best_match(patch: np.ndarray, image: np.ndarray) -> float:
    """The smallest mean difference between ``patch`` (or its mirror image) and any same-size
    window of ``image``: low means the patch's pixels show up somewhere."""
    windows = np.lib.stride_tricks.sliding_window_view(image, patch.shape)
    found = np.inf
    for candidate in (patch, patch[:, ::-1]):
        found = min(found, float(np.abs(windows - candidate).mean(axis=(2, 3)).min()))
    return found


def source_and_output(source: Path, out: Path, t: float) -> tuple[np.ndarray, np.ndarray]:
    with VideoReader(source) as reader:
        before = reader.read_at(t).image
    with VideoReader(out) as reader:
        after = reader.read_at(t).image
    return before, after


@pytest.mark.parametrize("effect", ["box", "blur"])
def test_a_mirror_look_shows_no_pixel_of_a_masked_target_anywhere(
    pattern_clip: Path, tmp_path: Path, effect: str
) -> None:
    out = tmp_path / "mirrored.mp4"
    export(pattern_clip, masked_left(effect), [LEFT], out, look=sandbox_look(MIRROR))

    for t in (0.2, 1.5, 2.8):
        before, after = source_and_output(pattern_clip, out, t)
        rows, cols = LEFT_REGION
        patch = small_gray(before[rows, cols])
        # Sanity: the patch is findable in the source, so a leak would be found too.
        assert best_match(patch, small_gray(before)) < 1
        assert best_match(patch, small_gray(after)) > 10, f"masked pixels leaked at {t} s"


def test_the_preview_shows_no_pixel_of_a_masked_target_under_a_mirror(
    pattern_clip: Path, tmp_path: Path
) -> None:
    out = tmp_path / "preview.mp4"
    render_masked(MIRROR, pattern_clip, out, masked_left("blur"), [LEFT], analysed=True, seconds=1)

    before, after = source_and_output(pattern_clip, out, 0.5)
    rows, cols = LEFT_REGION
    assert best_match(small_gray(before[rows, cols]), small_gray(after)) > 10


def test_a_preview_of_a_stretch_that_is_all_cut_writes_no_file(
    pattern_clip: Path, tmp_path: Path
) -> None:
    out = tmp_path / "preview.mp4"
    state = boxed(Cut(request_id="x", source="agent", time_range=TimeRange(start=0, end=2)))
    assert render_masked(WHITE, pattern_clip, out, state, TRACKS, analysed=True, seconds=1) == 0
    assert list(tmp_path.iterdir()) == []
