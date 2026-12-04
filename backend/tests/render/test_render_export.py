"""The export path, and the F-04 exit check: a generated clip rendered with a blur, a cut and a
mute from an example timeline (``render_session.jsonl``), checked frame by frame and by ear."""

import os
import re
from collections.abc import Callable
from pathlib import Path

import av
import numpy as np
import pytest
from av.video.reformatter import ColorRange, Colorspace
from pydantic import TypeAdapter
from render_clip import FPS, FRAMES, HEIGHT, TONE_RMS, WIDTH

from vibe.contract import (
    AddMask,
    AddRule,
    Cut,
    Effect,
    Keyframe,
    Mute,
    Op,
    OpLog,
    Rule,
    TimelineState,
    TimeRange,
    Track,
)
from vibe.render import RenderError, RenderResult, UnsupportedEdit, export
from vibe.video import VideoReader, extract_audio, probe

HERE = Path(__file__).parent
SESSION = OpLog.from_jsonl((HERE / "render_session.jsonl").read_text(encoding="utf-8")).state()
TRACKS = TypeAdapter(list[Track]).validate_json((HERE / "render_session.tracks.json").read_bytes())

# The session: blur trk_1 (the middle of the frame) over 0–2 s, cut 1.0–1.5 s, mute 2.0–2.5 s.
CUT = 0.5
INNER = (slice(80, 160), slice(100, 220))  # well inside trk_1's box (rows, columns)
CORNER = (slice(0, 40), slice(0, 50))  # outside the box and its padding
LOSSY = 6.0  # mean per-pixel difference H.264 at CRF 18 may add to an untouched region
AAC_SLACK = 2048 / 48000  # encoder delay and the last partial frame


def frame_at(path: Path, t: float) -> np.ndarray:
    with VideoReader(path) as reader:
        return reader.read_at(t).image.astype(np.float64)


def detail(image: np.ndarray) -> float:
    """Mean difference between neighbouring pixels: high for the test pattern, low once blurred."""
    return float(np.abs(np.diff(image, axis=0)).mean() + np.abs(np.diff(image, axis=1)).mean())


def rms(samples: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))


def state_of(*ops: Op) -> TimelineState:
    log = OpLog()
    for i, op in enumerate(ops):
        log.append(op.model_copy(update={"request_id": f"r_{i}"}))
    return log.state()


@pytest.fixture(scope="module")
def rendered(pattern_clip: Path, tmp_path_factory: pytest.TempPathFactory) -> RenderResult:
    return export(pattern_clip, SESSION, TRACKS, tmp_path_factory.mktemp("export") / "out.mp4")


# --- The exit check ------------------------------------------------------------------------


def test_exit_check_cut_shortens_the_output(rendered: RenderResult) -> None:
    kept = FRAMES - round(CUT * FPS)
    assert rendered.frames == kept
    assert rendered.duration == pytest.approx(3.0 - CUT)
    info = probe(rendered.path)
    assert info.duration == pytest.approx(3.0 - CUT, abs=1 / FPS)
    with VideoReader(rendered.path) as reader:
        assert len(reader) == kept
    assert (info.width, info.height) == (WIDTH, HEIGHT)


def test_exit_check_masked_region_changed(rendered: RenderResult, pattern_clip: Path) -> None:
    out, src = frame_at(rendered.path, 0.5), frame_at(pattern_clip, 0.5)
    assert np.abs(out[INNER] - src[INNER]).mean() > 30  # changed a lot (about 90 measured)...
    assert detail(out[INNER]) < 0.5 * detail(src[INNER])  # ...and smoothed, not just shifted
    assert np.abs(out[CORNER] - src[CORNER]).mean() < LOSSY  # the rest is untouched


def test_exit_check_mask_ends_on_time_after_the_cut(
    rendered: RenderResult, pattern_clip: Path
) -> None:
    # Output 1.6 s is source 2.1 s (the cut removed 0.5 s), after the blur ended at 2.0 s. If
    # frames weren't dropped for the cut, it would show source 1.6 s, which is blurred.
    out, src = frame_at(rendered.path, 1.6), frame_at(pattern_clip, 2.1)
    assert np.abs(out[INNER] - src[INNER]).mean() < LOSSY


def test_exit_check_muted_audio_is_silent(rendered: RenderResult) -> None:
    samples, rate = extract_audio(rendered.path)
    assert len(samples) / rate == pytest.approx(3.0 - CUT, abs=AAC_SLACK)

    def span(start: float, end: float) -> np.ndarray:
        return samples[round(start * rate) : round(end * rate)]

    # Source 2.0–2.5 s is muted; after the 0.5 s cut it plays at output 1.5–2.0 s. A margin
    # each side keeps the AAC encoder's smearing at the edges out of the check.
    assert rms(span(1.6, 1.9)) < 0.005
    assert rms(span(0.2, 0.8)) == pytest.approx(TONE_RMS, rel=0.2)
    assert rms(span(2.1, 2.4)) == pytest.approx(TONE_RMS, rel=0.2)


def test_index_comes_first_so_a_browser_can_play_it_while_downloading(
    rendered: RenderResult,
) -> None:
    data = rendered.path.read_bytes()
    assert data.index(b"moov") < data.index(b"mdat")


def test_exit_check_reports_no_issues(rendered: RenderResult) -> None:
    assert rendered.issues == ()
    assert not list(rendered.path.parent.glob(".*"))  # no temporary file left behind


# --- The rest of the export path -----------------------------------------------------------


def test_mask_starting_between_frames_covers_the_frame_on_screen(
    pattern_clip: Path, tmp_path: Path
) -> None:
    effect = Effect(type="box")
    time_range = TimeRange(start=1.01, end=1.02)  # between two 30 fps frames
    state = state_of(
        AddMask(
            request_id="r", source="agent", targets=["trk_1"], effect=effect, time_range=time_range
        )
    )
    result = export(pattern_clip, state, TRACKS, tmp_path / "out.mp4")
    assert frame_at(result.path, 1.0)[INNER].mean() < 5  # black, give or take the encoder
    assert frame_at(result.path, 1.04)[INNER].mean() > 30
    assert frame_at(result.path, 0.96)[INNER].mean() > 30


def test_clip_without_audio_exports_without_audio(
    silent_pattern_clip: Path, tmp_path: Path
) -> None:
    result = export(silent_pattern_clip, SESSION, TRACKS, tmp_path / "out.mp4")
    assert probe(result.path).audio is None
    assert result.frames == FRAMES - round(CUT * FPS)


@pytest.mark.parametrize(
    ("clip", "channels"),
    [("mono_clip", 1), ("unnamed_layout_clip", 2), ("surround_clip", 2), ("pattern_clip", 2)],
)
def test_audio_comes_out_mono_or_stereo(
    clip: str, channels: int, request: pytest.FixtureRequest, tmp_path: Path
) -> None:
    result = export(request.getfixturevalue(clip), state_of(), [], tmp_path / "out.mp4")
    assert probe(result.path).audio.channels == channels
    assert rms(extract_audio(result.path)[0]) > 0.01  # and the sound survived


def stream_order(path: Path) -> str:
    """The file's packets in the order they're stored: ``v`` for video, ``a`` for audio."""
    with av.open(str(path)) as container:
        packets = [(p.pos, p.stream.type[0]) for p in container.demux() if p.size]
    return "".join(kind for _, kind in sorted(packets))


def test_sound_and_picture_are_stored_together(long_clip: Path, tmp_path: Path) -> None:
    result = export(long_clip, state_of(), [], tmp_path / "out.mp4")
    order = stream_order(result.path)
    assert "a" in order[:FPS]
    assert max(len(run) for run in re.findall("v+", order)) < FPS  # under a second at a time


@pytest.mark.parametrize(
    ("source_rate", "output_rate"), [(22050, 22050), (37800, 48000), (192000, 48000)]
)
def test_rates_aac_cant_use_become_48_khz(
    source_rate: int, output_rate: int, clip_at_rate: Callable[[int], Path], tmp_path: Path
) -> None:
    mute = Mute(request_id="r", source="agent", time_range=TimeRange(start=0.4, end=0.8))
    result = export(clip_at_rate(source_rate), state_of(mute), [], tmp_path / "out.mp4")
    assert probe(result.path).audio.sample_rate == output_rate

    samples, rate = extract_audio(result.path)
    # The mute stays at the same time whatever the rate.
    assert rms(samples[round(0.5 * rate) : round(0.7 * rate)]) < 0.005
    assert rms(samples[round(0.1 * rate) : round(0.3 * rate)]) == pytest.approx(TONE_RMS, rel=0.2)


def first_frame_luma(path: Path) -> float:
    with av.open(str(path)) as container:
        frame = next(container.decode(video=0))
        return float(frame.to_ndarray(format="yuv420p")[: frame.height].mean())


def test_hd_keeps_its_colours_and_says_which_they_are(hd_red_clip: Path, tmp_path: Path) -> None:
    # Players assume BT.709 for HD, so HD written in BT.601 and left untagged looks wrong.
    result = export(hd_red_clip, state_of(), [], tmp_path / "out.mp4")
    assert first_frame_luma(result.path) == pytest.approx(first_frame_luma(hd_red_clip), abs=2)
    with av.open(str(result.path)) as container:
        frame = next(container.decode(video=0))
        context = container.streams.video[0].codec_context
        assert frame.colorspace == Colorspace.ITU709
        assert frame.color_range == ColorRange.MPEG
        assert (context.color_primaries, context.color_trc) == (1, 1)  # 1 is BT.709


def test_odd_size_is_cropped_to_even(odd_size_clip: Path, tmp_path: Path) -> None:
    result = export(odd_size_clip, state_of(), [], tmp_path / "out.mp4")
    info = probe(result.path)
    assert (info.width, info.height) == (WIDTH, HEIGHT)
    assert result.frames == FPS


def test_mask_without_a_track_hides_the_whole_frame(pattern_clip: Path, tmp_path: Path) -> None:
    effect = Effect(type="box")
    state = state_of(AddMask(request_id="r", source="agent", targets=["trk_gone"], effect=effect))
    result = export(pattern_clip, state, [], tmp_path / "out.mp4")
    [issue] = result.issues
    assert issue.track_id == "trk_gone"
    assert frame_at(result.path, 1.0).mean() < 5  # black, give or take the encoder


def test_speaker_mute_is_refused_and_writes_nothing(pattern_clip: Path, tmp_path: Path) -> None:
    state = state_of(Mute(request_id="r", source="agent", speaker="spk_1"))
    with pytest.raises(UnsupportedEdit, match="no speaker turns"):
        export(pattern_clip, state, [], tmp_path / "out.mp4")
    assert list(tmp_path.iterdir()) == []


def person(track_id: str, box: tuple[float, float, float, float], identity: str | None) -> Track:
    keyframes = [Keyframe(t=t / 2, box=box, conf=0.9, state="detected") for t in range(7)]
    return Track(
        track_id=track_id, label="person", source="detector", identity=identity, keyframes=keyframes
    )


ONLY_ME = Rule(
    rule_id="rule_1", category="person", except_identities=["id_me"], effect=Effect(type="blur")
)
ME_BOX = (0.0, 0.0, 0.4, 0.45)  # rows 0..108, columns 0..128
OTHER_BOX = (0.55, 0.5, 1.0, 1.0)  # rows 120..240, columns 176..320
ME_INNER = (slice(10, 90), slice(10, 110))
OTHER_INNER = (slice(140, 230), slice(195, 310))


def test_only_me_rule_blurs_everyone_but_me(pattern_clip: Path, tmp_path: Path) -> None:
    state = state_of(AddRule(request_id="r", source="agent", rule=ONLY_ME))
    tracks = [person("trk_me", ME_BOX, "id_me"), person("trk_other", OTHER_BOX, None)]
    result = export(pattern_clip, state, tracks, tmp_path / "out.mp4", analysed=True)
    assert result.path.exists()
    for t in (0.5, 1.5, 2.5):
        out, src = frame_at(result.path, t), frame_at(pattern_clip, t)
        assert np.abs(out[ME_INNER] - src[ME_INNER]).mean() < LOSSY  # me: left as I was
        assert detail(out[OTHER_INNER]) < 0.5 * detail(src[OTHER_INNER])  # them: blurred
        assert np.abs(out[OTHER_INNER] - src[OTHER_INNER]).mean() > 30


def test_standing_rule_without_analysis_is_refused_and_writes_nothing(
    pattern_clip: Path, tmp_path: Path
) -> None:
    state = state_of(AddRule(request_id="r", source="agent", rule=ONLY_ME))
    for analysed in (False, None):
        with pytest.raises(UnsupportedEdit, match="analysed"):
            export(pattern_clip, state, [], tmp_path / "out.mp4", analysed=analysed)
    assert list(tmp_path.iterdir()) == []


def test_standing_rule_nothing_was_detected_for_is_refused_and_writes_nothing(
    pattern_clip: Path, tmp_path: Path
) -> None:
    plates = Rule(rule_id="rule_2", category="license_plate", effect=Effect(type="pixelate"))
    state = state_of(AddRule(request_id="r", source="agent", rule=plates))
    tracks = [person("trk_1", OTHER_BOX, None)]
    with pytest.raises(UnsupportedEdit, match="no license plate was detected"):
        export(pattern_clip, state, tracks, tmp_path / "out.mp4", analysed=True)
    assert list(tmp_path.iterdir()) == []


def test_cutting_everything_is_an_error_and_leaves_no_file(
    pattern_clip: Path, tmp_path: Path
) -> None:
    state = state_of(Cut(request_id="r", source="agent", time_range=TimeRange(start=0)))
    with pytest.raises(RenderError, match="nothing to render"):
        export(pattern_clip, state, [], tmp_path / "out.mp4")
    assert list(tmp_path.iterdir()) == []


def test_exports_are_mp4(pattern_clip: Path, tmp_path: Path) -> None:
    with pytest.raises(RenderError, match=".mp4"):
        export(pattern_clip, SESSION, TRACKS, tmp_path / "out.webm")


@pytest.mark.parametrize("spelling", ["same path", "relative path", "hard link"])
def test_export_refuses_to_overwrite_its_source(
    spelling: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"the only copy of someone's video")
    out = clip
    if spelling == "relative path":
        monkeypatch.chdir(tmp_path)
        out = Path("clip.mp4")
    elif spelling == "hard link":
        out = tmp_path / "link.mp4"
        os.link(clip, out)
    with pytest.raises(RenderError, match="overwrite"):
        export(clip, SESSION, TRACKS, out)
    assert clip.read_bytes() == b"the only copy of someone's video"


def test_missing_source_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        export(tmp_path / "nope.mp4", SESSION, TRACKS, tmp_path / "out.mp4")
    assert list(tmp_path.iterdir()) == []
