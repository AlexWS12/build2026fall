"""Photos as one-frame videos (F-60): formats, EXIF orientation, sizes, refusals and the CLI.

The photos are made with Pillow in each test and encoded with PyAV, so no ffmpeg CLI is needed
and no image is committed.
"""

import hashlib
import io
import json
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import pytest
from PIL import Image

from vibe.storage import Storage
from vibe.video import VideoReader, probe
from vibe.video.__main__ import main
from vibe.video.photo import (
    MAX_SIDE,
    PHOTO_FPS,
    ImageError,
    PhotoInfo,
    UnreadableImage,
    UnsupportedImage,
    identify,
    photo_to_video,
)

ORIENTATION = 0x0112  # the EXIF tag
LOSSY = 8.0  # mean per-channel difference H.264 at CRF 18 and yuv420p may add to flat colour
RED = (200, 30, 30)


def save(path: Path, image: Image.Image, **options: object) -> Path:
    image.save(path, **options)
    return path


def halves(width: int, height: int) -> Image.Image:
    """Left half white, right half black: shows which way the picture was turned."""
    pixels = np.zeros((height, width, 3), np.uint8)
    pixels[:, : width // 2] = 255
    return Image.fromarray(pixels)


def first_frame(path: Path) -> np.ndarray:
    with VideoReader(path) as reader:
        return reader.read(0).image.astype(np.float64)


@pytest.mark.parametrize(
    ("suffix", "options"),
    [(".jpg", {"quality": 95}), (".png", {}), (".webp", {"quality": 95})],
)
def test_photo_becomes_a_one_frame_video_stored_by_hash(
    tmp_path: Path, suffix: str, options: dict[str, object]
) -> None:
    photo = save(tmp_path / f"shot{suffix}", Image.new("RGB", (64, 48), RED), **options)
    out = tmp_path / "shot.mp4"
    info = photo_to_video(photo, out)

    clip = probe(out)
    assert (clip.width, clip.height, clip.frame_count, clip.fps) == (64, 48, 1, PHOTO_FPS)
    assert clip.audio is None
    assert clip.duration == pytest.approx(1 / PHOTO_FPS)
    assert Fraction(info.fps) == PHOTO_FPS
    assert PhotoInfo.model_validate_json(info.model_dump_json()) == info

    ref = Storage(tmp_path / "data").add_video(out)
    assert ref.sha256 == hashlib.sha256(out.read_bytes()).hexdigest()
    assert ref.ext == ".mp4"


def test_round_trip_keeps_size_and_colour_tagged_bt709(tmp_path: Path) -> None:
    photo = save(tmp_path / "big.jpg", Image.new("RGB", (2000, 1500), RED), quality=95)
    out = tmp_path / "big.mp4"
    info = photo_to_video(photo, out)

    assert (info.width, info.height) == (2000, 1500)
    assert (info.rotated, info.scaled, info.format) == (False, False, "JPEG")
    clip = probe(out)
    assert (clip.width, clip.height) == (2000, 1500)
    assert clip.audio is None and clip.duration > 0
    assert np.abs(first_frame(out).mean(axis=(0, 1)) - RED).max() < LOSSY
    with av.open(str(out)) as container:
        context = container.streams.video[0].codec_context
        assert (context.colorspace, context.color_primaries, context.color_trc) == (1, 1, 1)


def test_exif_orientation_6_turns_the_frame_upright(tmp_path: Path) -> None:
    exif = Image.Exif()
    exif[ORIENTATION] = 6  # stored landscape, shown turned 90° clockwise: portrait
    photo = save(tmp_path / "portrait.jpg", halves(200, 100), exif=exif, quality=95)
    out = tmp_path / "portrait.mp4"
    info = photo_to_video(photo, out)

    assert (info.source_width, info.source_height) == (200, 100)
    assert (info.width, info.height, info.rotated) == (100, 200, True)
    assert (probe(out).width, probe(out).height) == (100, 200)
    frame = first_frame(out)
    # Turning clockwise brings the white left half to the top.
    assert frame[:90].mean() > 255 - LOSSY * 2
    assert frame[110:].mean() < LOSSY * 2


def test_photo_without_exif_is_not_turned(tmp_path: Path) -> None:
    photo = save(tmp_path / "flat.jpg", halves(200, 100), quality=95)
    info = photo_to_video(photo, tmp_path / "flat.mp4")
    assert (info.width, info.height, info.rotated) == (200, 100, False)


def test_odd_sizes_are_cropped_even_like_the_renderer(tmp_path: Path) -> None:
    photo = save(tmp_path / "odd.png", Image.new("RGB", (201, 101), RED))
    info = photo_to_video(photo, tmp_path / "odd.mp4")
    assert (info.width, info.height) == (200, 100)


def test_photos_bigger_than_max_side_are_scaled_down_and_say_so(tmp_path: Path) -> None:
    photo = save(tmp_path / "wide.png", Image.new("RGB", (MAX_SIDE * 2, 1001), RED))
    info = photo_to_video(photo, tmp_path / "wide.mp4")
    assert info.scaled
    assert info.width == MAX_SIDE
    assert info.height == 500  # 1001 / 2, made even
    assert (probe(tmp_path / "wide.mp4").width, probe(tmp_path / "wide.mp4").height) == (
        MAX_SIDE,
        500,
    )


def test_transparent_png_is_accepted(tmp_path: Path) -> None:
    photo = save(tmp_path / "logo.png", Image.new("RGBA", (32, 32), (0, 0, 255, 128)))
    assert photo_to_video(photo, tmp_path / "logo.mp4").format == "PNG"


def test_the_same_photo_gives_the_same_video_so_storage_keeps_it_once(tmp_path: Path) -> None:
    photo = save(tmp_path / "shot.jpg", halves(64, 48), quality=95)
    photo_to_video(photo, tmp_path / "a.mp4")
    photo_to_video(photo, tmp_path / "b.mp4")
    storage = Storage(tmp_path / "data")
    assert (
        storage.add_video(tmp_path / "a.mp4").sha256 == storage.add_video(tmp_path / "b.mp4").sha256
    )
    assert len(list(storage.videos_dir.iterdir())) == 1


# --- Refused and unreadable --------------------------------------------------------------------


def heic(path: Path) -> Path:
    path.write_bytes(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + bytes(64))
    return path


def cr3(path: Path) -> Path:
    path.write_bytes(b"\x00\x00\x00\x18ftypcrx \x00\x00\x00\x01crx isom" + bytes(64))
    return path


def tiff_raw(path: Path) -> Path:
    """Most camera RAW files (NEF, CR2, ARW, DNG) are TIFF inside."""
    return save(path, Image.new("RGB", (16, 16)), format="TIFF")


def svg(path: Path) -> Path:
    path.write_text('<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"></svg>')
    return path


def gif(path: Path) -> Path:
    return save(path, Image.new("RGB", (16, 16), RED))


def animated(path: Path) -> Path:
    frames = [Image.new("RGB", (16, 16), c) for c in (RED, (0, 0, 0))]
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=100)
    return path


@pytest.mark.parametrize(
    ("make", "name", "message"),
    [
        (heic, "phone.heic", "HEIC photos aren't supported"),
        (heic, "phone.jpg", "HEIC photos aren't supported"),  # by content, not by name
        (cr3, "camera.cr3", "camera RAW files aren't supported"),
        (tiff_raw, "camera.nef", "RAW"),
        (svg, "logo.svg", "SVG is a drawing"),
        (gif, "still.gif", "GIF isn't supported"),
        (animated, "moving.gif", "GIF isn't supported"),
        (animated, "moving.webp", "animated"),
    ],
)
def test_unsupported_formats_are_refused_by_name(
    tmp_path: Path, make, name: str, message: str
) -> None:
    out = tmp_path / "out.mp4"
    with pytest.raises(UnsupportedImage, match=message):
        photo_to_video(make(tmp_path / name), out)
    assert not out.exists()


def test_zero_byte_file_is_unreadable(tmp_path: Path) -> None:
    (tmp_path / "empty.jpg").write_bytes(b"")
    with pytest.raises(UnreadableImage, match="empty"):
        photo_to_video(tmp_path / "empty.jpg", tmp_path / "out.mp4")


def test_garbage_is_unreadable(tmp_path: Path) -> None:
    (tmp_path / "junk.jpg").write_bytes(b"this is not a picture at all" * 10)
    with pytest.raises(UnreadableImage):
        photo_to_video(tmp_path / "junk.jpg", tmp_path / "out.mp4")


def test_truncated_jpeg_is_unreadable_and_leaves_nothing(tmp_path: Path) -> None:
    whole = io.BytesIO()
    Image.fromarray(np.random.default_rng(0).integers(0, 255, (64, 64, 3), np.uint8)).save(
        whole, format="JPEG"
    )
    (tmp_path / "cut.jpg").write_bytes(whole.getvalue()[: len(whole.getvalue()) // 2])
    out = tmp_path / "out.mp4"
    with pytest.raises(UnreadableImage):
        photo_to_video(tmp_path / "cut.jpg", out)
    assert not out.exists()


def test_output_must_be_mp4(tmp_path: Path) -> None:
    photo = save(tmp_path / "shot.png", Image.new("RGB", (16, 16)))
    with pytest.raises(ImageError, match=r"\.mp4"):
        photo_to_video(photo, tmp_path / "shot.png.mov")


def test_identify_says_none_for_a_video(tmp_path: Path) -> None:
    photo_to_video(save(tmp_path / "shot.png", Image.new("RGB", (16, 16))), tmp_path / "v.mp4")
    assert identify(tmp_path / "v.mp4") is None


# --- CLI ---------------------------------------------------------------------------------------


def test_cli_writes_the_video_and_prints_its_facts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    photo = save(tmp_path / "shot.png", Image.new("RGB", (32, 16)))
    assert main(["photo", str(photo), str(tmp_path / "shot.mp4")]) == 0
    assert json.loads(capsys.readouterr().out)["width"] == 32
    assert probe(tmp_path / "shot.mp4").frame_count == 1


def test_cli_creates_a_project_and_name_applies_to_every_submission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("VIBE_DATA_DIR", str(tmp_path / "data"))
    photo = save(tmp_path / "shot.png", Image.new("RGB", (32, 16)))
    assert main(["photo", str(photo)]) == 0
    first = json.loads(capsys.readouterr().out)
    assert main(["photo", str(photo), "--name", "beach"]) == 0
    second = json.loads(capsys.readouterr().out)

    assert first["name"] == "shot"
    assert second["name"] == "beach"  # the same photo again still takes the flag
    assert first["video"]["sha256"] == second["video"]["sha256"]
    assert len(Storage(tmp_path / "data").list_projects()) == 2


@pytest.mark.parametrize(("make", "name"), [(heic, "phone.heic"), (lambda p: p, "missing.jpg")])
def test_cli_reports_errors_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make, name: str
) -> None:
    assert main(["photo", str(make(tmp_path / name)), str(tmp_path / "out.mp4")]) == 1
    err = capsys.readouterr().err
    assert err.startswith("error: ")
    assert "Traceback" not in err


def test_cli_refuses_name_without_a_project(tmp_path: Path) -> None:
    photo = save(tmp_path / "shot.png", Image.new("RGB", (16, 16)))
    with pytest.raises(SystemExit) as exit_info:
        main(["photo", str(photo), str(tmp_path / "out.mp4"), "--name", "x"])
    assert exit_info.value.code == 2
