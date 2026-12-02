"""Joining clips into one video (F-62). Clips are made with PyAV, so no ffmpeg CLI is needed."""

from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import pytest

from vibe.video import VideoReader, extract_audio, probe
from vibe.video.errors import VideoError
from vibe.video.join import MAX_CLIPS, PHOTO_SECONDS, Canvas, JoinError, join_clips, render_clip

RATE = 48000


def make_clip(
    path: Path,
    *,
    size: tuple[int, int] = (32, 32),
    fps: int = 10,
    frames: int = 10,
    level: int = 200,
    tone: bool = False,
) -> Path:
    """A flat grey clip of ``level`` brightness, optionally with a 440 Hz mono tone."""
    width, height = size
    with av.open(str(path), "w") as out:
        video = out.add_stream("mpeg4", rate=fps)
        video.width, video.height, video.pix_fmt = width, height, "yuv420p"
        sound = out.add_stream("aac", rate=RATE, layout="mono") if tone else None
        per_frame = RATE // fps
        for i in range(frames):
            image = np.full((height, width, 3), level, dtype=np.uint8)
            out.mux(video.encode(av.VideoFrame.from_ndarray(image, format="rgb24")))
            if sound is not None:
                t = (np.arange(per_frame) + i * per_frame) / RATE
                samples = (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)[None]
                frame = av.AudioFrame.from_ndarray(samples, format="fltp", layout="mono")
                frame.sample_rate, frame.pts = RATE, i * per_frame
                frame.time_base = Fraction(1, RATE)
                out.mux(sound.encode(frame))
        out.mux(video.encode())
        if sound is not None:
            out.mux(sound.encode())
    return path


def frame_at(path: Path, time: float) -> np.ndarray:
    with VideoReader(path) as reader:
        return reader.read_at(time).image


def test_two_clips_play_one_after_the_other(tmp_path: Path) -> None:
    a = make_clip(tmp_path / "a.mp4", level=60)
    b = make_clip(tmp_path / "b.mp4", level=200, frames=20)
    out = tmp_path / "joined.mp4"

    spans = join_clips([a, b], out)

    assert [(s.start, s.duration, s.photo) for s in spans] == [(0, 1, False), (1, 2, False)]
    info = probe(out)
    assert (info.width, info.height) == (32, 32)
    assert info.fps == 10
    assert info.duration == pytest.approx(3, abs=0.05)
    assert frame_at(out, 0.5).mean() == pytest.approx(60, abs=6)
    assert frame_at(out, 2.0).mean() == pytest.approx(200, abs=6)


def test_order_is_the_order_given(tmp_path: Path) -> None:
    a = make_clip(tmp_path / "a.mp4", level=60)
    b = make_clip(tmp_path / "b.mp4", level=200)
    out = tmp_path / "joined.mp4"

    join_clips([b, a], out)

    assert frame_at(out, 0.2).mean() == pytest.approx(200, abs=6)
    assert frame_at(out, 1.2).mean() == pytest.approx(60, abs=6)


def test_a_clip_of_another_shape_is_letterboxed_not_stretched(tmp_path: Path) -> None:
    wide = make_clip(tmp_path / "wide.mp4", size=(64, 32))
    tall = make_clip(tmp_path / "tall.mp4", size=(16, 32), level=200)
    out = tmp_path / "joined.mp4"

    join_clips([wide, tall], out)

    image = frame_at(out, 1.5)
    assert image.shape[:2] == (32, 64)  # the first clip's size
    assert image[:, :12].mean() < 30  # black bars at the sides
    assert image[:, -12:].mean() < 30
    assert image[:, 26:38].mean() == pytest.approx(200, abs=10)  # the clip, centred


def test_another_frame_rate_is_resampled_to_the_first_clips(tmp_path: Path) -> None:
    ten = make_clip(tmp_path / "ten.mp4", fps=10, frames=10)
    twenty_five = make_clip(tmp_path / "25.mp4", fps=25, frames=50)
    out = tmp_path / "joined.mp4"

    spans = join_clips([ten, twenty_five], out)

    assert spans[1].start == 1 and spans[1].duration == pytest.approx(2)
    info = probe(out)
    assert info.fps == 10
    assert info.frame_count == 30


def test_a_silent_clip_is_silent_and_the_sound_stays_in_step(tmp_path: Path) -> None:
    loud = make_clip(tmp_path / "loud.mp4", tone=True)
    quiet = make_clip(tmp_path / "quiet.mp4")
    out = tmp_path / "joined.mp4"

    join_clips([quiet, loud, quiet], out)

    info = probe(out)
    assert info.audio is not None and info.audio.channels == 2
    samples, rate = extract_audio(out, sample_rate=RATE)
    assert len(samples) == pytest.approx(3 * RATE, abs=RATE * 0.05)

    def level(start: float, end: float) -> float:
        return float(np.abs(samples[int((start) * rate) : int(end * rate)]).mean())

    assert level(0.1, 0.9) < 0.005  # the first silent clip
    assert level(1.1, 1.9) > 0.1  # the tone
    assert level(2.1, 2.9) < 0.005  # the second silent clip


def test_no_sound_in_any_clip_means_no_sound_stream(tmp_path: Path) -> None:
    a = make_clip(tmp_path / "a.mp4")
    out = tmp_path / "joined.mp4"

    join_clips([a, a], out)

    assert probe(out).audio is None


def test_a_photo_stays_on_screen_for_a_few_seconds(tmp_path: Path) -> None:
    photo = make_clip(tmp_path / "photo.mp4", frames=1, level=120)
    clip = make_clip(tmp_path / "clip.mp4")
    out = tmp_path / "joined.mp4"

    spans = join_clips([photo, clip], out)

    assert spans[0].photo and spans[0].duration == pytest.approx(PHOTO_SECONDS)
    assert not spans[1].photo and spans[1].start == pytest.approx(PHOTO_SECONDS)
    assert frame_at(out, PHOTO_SECONDS - 0.5).mean() == pytest.approx(120, abs=6)


@pytest.mark.parametrize("count", [0, 1, MAX_CLIPS + 1])
def test_needs_two_to_max_clips(tmp_path: Path, count: int) -> None:
    clip = make_clip(tmp_path / "a.mp4")
    with pytest.raises(JoinError, match="2 to"):
        join_clips([clip] * count, tmp_path / "joined.mp4")


def test_output_must_be_mp4(tmp_path: Path) -> None:
    clip = make_clip(tmp_path / "a.mp4")
    with pytest.raises(JoinError, match=r"\.mp4"):
        join_clips([clip, clip], tmp_path / "joined.mkv")


def test_an_unreadable_clip_leaves_nothing_behind(tmp_path: Path) -> None:
    clip = make_clip(tmp_path / "a.mp4")
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a video")
    out = tmp_path / "joined.mp4"

    with pytest.raises(VideoError):
        join_clips([clip, broken], out)

    assert list(tmp_path.glob("*joined*")) == []


# --- A project's canvas: the same size, rate and lengths in any order (F-62 phase 2) ---------


def test_a_fixed_canvas_keeps_the_first_joins_size_and_rate(tmp_path: Path) -> None:
    a = make_clip(tmp_path / "a.mp4", size=(64, 32), fps=10, frames=10)
    b = make_clip(tmp_path / "b.mp4", size=(32, 32), fps=25, frames=25)
    first = tmp_path / "first.mp4"
    spans = join_clips([a, b], first)
    canvas = Canvas.of(first)

    again = tmp_path / "again.mp4"
    swapped = join_clips([b, a], again, canvas)

    info = probe(again)
    assert (info.width, info.height) == (64, 32)
    assert Fraction(info.fps).limit_denominator(1001) == canvas.rate == 10
    assert [s.duration for s in swapped] == [spans[1].duration, spans[0].duration]


def test_a_clip_alone_lasts_what_it_does_in_a_join(tmp_path: Path) -> None:
    a = make_clip(tmp_path / "a.mp4", size=(64, 32), frames=10)
    b = make_clip(tmp_path / "b.mp4", size=(32, 32), fps=25, frames=37, level=60)
    joined = tmp_path / "joined.mp4"
    spans = join_clips([a, b], joined)

    alone = render_clip(b, tmp_path / "segment.mp4", Canvas.of(joined))

    assert alone.duration == spans[1].duration
    info = probe(tmp_path / "segment.mp4")
    assert (info.width, info.height) == (64, 32)  # letterboxed as in the join
    assert frame_at(tmp_path / "segment.mp4", 0.5)[:, 32].mean() == pytest.approx(60, abs=8)
    assert frame_at(tmp_path / "segment.mp4", 0.5)[:, 2].mean() < 10  # the black bar
