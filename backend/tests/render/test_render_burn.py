"""F-61: captions burned into the export. No GPU and no ffmpeg CLI: the clip is made with PyAV."""

from pathlib import Path

import av
import numpy as np
import pytest

from vibe.contract import Cut, Mute, Op, OpLog, TimelineState, TimeRange
from vibe.modules.transcribe import Segment, Transcript, Word
from vibe.render import CaptionBurner, Cue, export, make_cues
from vibe.video import VideoReader

W, H, FPS, SECONDS, GREY = 160, 120, 10, 6, 100
LOSSY = 6  # H.264 at CRF 18 on a flat frame stays well within this
CAPTION_TOP = H // 2  # the caption box sits in the bottom half of the frame


@pytest.fixture(scope="module")
def grey_clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Six seconds of flat grey, 160x120 at 10 fps, no sound."""
    path = tmp_path_factory.mktemp("burn") / "grey.mp4"
    with av.open(str(path), "w") as out:
        video = out.add_stream("libx264", rate=FPS)
        video.width, video.height, video.pix_fmt = W, H, "yuv420p"
        video.options = {"qp": "0"}
        image = np.full((H, W, 3), GREY, dtype=np.uint8)
        for _ in range(SECONDS * FPS):
            out.mux(video.encode(av.VideoFrame.from_ndarray(image, format="rgb24")))
        out.mux(video.encode())
    return path


def say(*words: tuple[str, float, float]) -> Transcript:
    items = [Word(start=a, end=b, text=t, probability=0.9) for t, a, b in words]
    segment = Segment(
        start=items[0].start, end=items[-1].end, text=" ".join(w.text for w in items), words=items
    )
    return Transcript(model="stub", language="en", segments=[segment])


# Two cues a long pause apart: "hello there" at 1-2 s and "good bye" at 4-5 s (source time).
SPEECH = say(("hello", 1.0, 1.5), ("there", 1.5, 2.0), ("good", 4.0, 4.5), ("bye", 4.5, 5.0))


def state_of(*ops: Op) -> TimelineState:
    log = OpLog()
    for i, op in enumerate(ops):
        log.append(op.model_copy(update={"request_id": f"r_{i}"}))
    return log.state()


def cut(start: float, end: float | None) -> Cut:
    return Cut(request_id="r", source="user", time_range=TimeRange(start=start, end=end))


def mute(start: float, end: float | None) -> Mute:
    return Mute(request_id="r", source="user", time_range=TimeRange(start=start, end=end))


def frame_at(path: Path, t: float) -> np.ndarray:
    with VideoReader(path) as reader:
        return reader.read_at(t).image.astype(np.int16)


def captioned(frame: np.ndarray) -> bool:
    """Something was drawn in the caption area (white text or a dark box on grey)."""
    return bool(np.abs(frame[CAPTION_TOP:] - GREY).max() > 40)


def untouched(frame: np.ndarray, rows: slice = slice(None)) -> bool:
    return bool(np.abs(frame[rows] - GREY).max() <= LOSSY)


# --- CaptionBurner: one frame at a time ----------------------------------------------------


def test_a_cue_is_drawn_bottom_centred_and_only_there() -> None:
    burner = CaptionBurner([Cue(1.0, 2.0, ("hello there",))], W, H)
    image = np.full((H, W, 3), GREY, dtype=np.uint8)

    drawn = burner.draw(image, 1.5)

    changed = np.nonzero((drawn != image).any(axis=2))
    rows, cols = changed
    assert rows.min() >= CAPTION_TOP and rows.max() < H
    assert abs((cols.min() + cols.max()) / 2 - W / 2) <= 2
    assert (drawn > 200).all(axis=2).any(), "light text"
    assert (drawn < GREY // 2).all(axis=2).any(), "a dark box or outline around it"
    assert (image == GREY).all(), "the frame given is left as it was"


def test_no_cue_means_the_same_frame_back() -> None:
    burner = CaptionBurner([Cue(1.0, 2.0, ("hello",))], W, H)
    image = np.full((H, W, 3), GREY, dtype=np.uint8)

    assert burner.draw(image, 0.5) is image
    assert burner.draw(image, 2.0) is image  # the end is excluded, like cue_at


def test_two_lines_take_more_height_than_one() -> None:
    image = np.full((720, 1280, 3), GREY, dtype=np.uint8)

    def height(lines: tuple[str, ...]) -> int:
        drawn = CaptionBurner([Cue(0.0, 1.0, lines)], 1280, 720).draw(image, 0.5)
        rows = np.nonzero((drawn != image).any(axis=2))[0]
        return int(rows.max() - rows.min())

    assert height(("first line", "second line")) > 1.6 * height(("first line",))


def test_text_scales_with_the_frame_height() -> None:
    def width(w: int, h: int) -> int:
        image = np.full((h, w, 3), GREY, dtype=np.uint8)
        drawn = CaptionBurner([Cue(0.0, 1.0, ("hi",))], w, h).draw(image, 0.5)
        cols = np.nonzero((drawn != image).any(axis=2))[1]
        return int(cols.max() - cols.min())

    assert width(1920, 1080) > 1.8 * width(960, 540)


def test_a_long_line_shrinks_to_fit_a_narrow_frame() -> None:
    w, h = 360, 640  # portrait
    image = np.full((h, w, 3), GREY, dtype=np.uint8)
    line = "a caption line that is forty-two chars ok"

    drawn = CaptionBurner([Cue(0.0, 1.0, (line,))], w, h).draw(image, 0.5)

    cols = np.nonzero((drawn != image).any(axis=2))[1]
    assert cols.min() > 0 and cols.max() < w - 1


def test_a_tiny_frame_is_drawn_clipped_without_failing() -> None:
    image = np.full((16, 16, 3), GREY, dtype=np.uint8)

    burner = CaptionBurner([Cue(0.0, 1.0, ("a long line on a tiny frame",))], 16, 16)
    drawn = burner.draw(image, 0.5)

    assert drawn.shape == image.shape
    assert (drawn != image).any()


def test_blank_lines_draw_nothing() -> None:
    image = np.full((H, W, 3), GREY, dtype=np.uint8)
    assert CaptionBurner([Cue(0.0, 1.0, ("  ",))], W, H).draw(image, 0.5) is image


# --- export(captions=...) ------------------------------------------------------------------


def test_cues_are_burned_on_the_frames_they_cover(grey_clip: Path, tmp_path: Path) -> None:
    state = state_of()
    result = export(grey_clip, state, [], tmp_path / "out.mp4", captions=make_cues(SPEECH, state))

    for t in (1.05, 1.5, 1.95, 4.05, 4.5, 4.95):
        frame = frame_at(result.path, t)
        assert captioned(frame), t
        assert untouched(frame, slice(0, CAPTION_TOP)), t  # nothing outside the caption area
    for t in (0.5, 2.5, 3.5, 5.5):
        assert untouched(frame_at(result.path, t)), t


def test_times_follow_the_cuts(grey_clip: Path, tmp_path: Path) -> None:
    # Cutting 0-3 s drops "hello there" and moves "good bye" from 4-5 s to 1-2 s.
    state = state_of(cut(0.0, 3.0))
    cues = make_cues(SPEECH, state)
    assert [(c.start, c.end, c.lines) for c in cues] == [(1.0, 2.0, ("good bye",))]

    result = export(grey_clip, state, [], tmp_path / "out.mp4", captions=cues)

    assert result.duration == pytest.approx(SECONDS - 3.0)
    assert captioned(frame_at(result.path, 1.5))
    assert untouched(frame_at(result.path, 0.5))
    assert untouched(frame_at(result.path, 2.5))


def test_muted_words_are_not_drawn(grey_clip: Path, tmp_path: Path) -> None:
    state = state_of(mute(0.0, 3.0))  # hides "hello there"
    result = export(grey_clip, state, [], tmp_path / "out.mp4", captions=make_cues(SPEECH, state))

    assert untouched(frame_at(result.path, 1.5))
    assert captioned(frame_at(result.path, 4.5))


def test_no_captions_is_the_plain_export(grey_clip: Path, tmp_path: Path) -> None:
    plain = export(grey_clip, state_of(), [], tmp_path / "plain.mp4")
    empty = export(grey_clip, state_of(), [], tmp_path / "empty.mp4", captions=[])

    assert plain.frames == empty.frames == SECONDS * FPS
    for t in (0.5, 1.5, 4.5):
        assert (frame_at(plain.path, t) == frame_at(empty.path, t)).all()
        assert untouched(frame_at(plain.path, t))
