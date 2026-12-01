"""The live CLI (``python -m vibe.live``) end to end on a generated clip: a gray frame with a red
square, the colour stub detector and a person rule. No model, GPU or network. The offline runs
are unpaced, so nothing here asserts a duration; the one run with a time limit only needs to end."""

import json
from pathlib import Path

import numpy as np
import pytest
from conftest import FakeCamera

from vibe.contract import AddRule, Effect, OpLog, Rule
from vibe.live import vcam
from vibe.live.__main__ import main
from vibe.live.errors import LiveError
from vibe.live.sink import FileSink
from vibe.video import VideoReader

WIDTH, HEIGHT, FPS, FRAMES = 160, 120, 30, 60
GRAY = (128, 128, 128)
RED = (255, 0, 0)
SQUARE = (slice(40, 60), slice(10, 30))  # rows, columns


@pytest.fixture(scope="session")
def square_clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Two seconds of a gray frame with a red square in the same place every frame."""
    path = tmp_path_factory.mktemp("live_cli") / "square.mp4"
    with FileSink(path, fps=FPS, size=(WIDTH, HEIGHT)) as sink:
        for index in range(FRAMES):
            image = np.full((HEIGHT, WIDTH, 3), GRAY, dtype=np.uint8)
            image[SQUARE] = RED
            sink.write(image, index / FPS)
    return path


@pytest.fixture
def person_rule_log(tmp_path: Path) -> Path:
    """A timeline with one standing rule: box every person (a box leaves black pixels)."""
    rule = Rule(category="person", effect=Effect(type="box"))
    op = AddRule(request_id="r_1", source="agent", rule=rule)
    path = tmp_path / "rules.jsonl"
    path.write_text(OpLog([op]).to_jsonl(), encoding="utf-8")
    return path


def is_red(region: np.ndarray) -> np.ndarray:
    return np.abs(region.astype(np.int16) - np.array(RED, dtype=np.int16)).max(axis=-1) < 30


def test_offline_run_covers_the_square_and_writes_every_frame(
    square_clip: Path, person_rule_log: Path, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    out = tmp_path / "out.mp4"
    code = main(
        [
            str(square_clip),
            "--log",
            str(person_rule_log),
            "--detectors",
            "stub:color=red",
            "--every",
            "3",
            "--delay",
            "1.0",
            "-o",
            str(out),
        ]
    )
    assert code == 0
    summary = capsys.readouterr().out
    assert f"frames in {FRAMES}, out {FRAMES}" in summary
    # Frames 58 and 59 come after the last detection (frame 57): masked whole as a gap.
    assert "masked whole: 2 (no detection soon after 2)" in summary

    with VideoReader(out) as reader:
        assert len(reader) == FRAMES
        for n in range(len(reader)):
            image = reader.read(n).image
            assert not is_red(image[SQUARE]).any(), f"red left on output frame {n}"


def test_null_sink_runs_without_writing(
    square_clip: Path, person_rule_log: Path, capsys: pytest.CaptureFixture
) -> None:
    code = main(
        [
            str(square_clip),
            "--log",
            str(person_rule_log),
            "--detectors",
            "stub:color=red",
            "--sink",
            "null",
        ]
    )
    assert code == 0
    assert f"frames in {FRAMES}, out {FRAMES}" in capsys.readouterr().out


def test_metrics_json_has_hardware_metrics_and_pipeline(
    square_clip: Path, person_rule_log: Path, tmp_path: Path
) -> None:
    metrics_path = tmp_path / "metrics.json"
    code = main(
        [
            str(square_clip),
            "--log",
            str(person_rule_log),
            "--detectors",
            "stub:color=red",
            "--sink",
            "null",
            "--metrics-json",
            str(metrics_path),
        ]
    )
    assert code == 0
    report = json.loads(metrics_path.read_text(encoding="utf-8"))
    assert set(report) == {"hardware", "metrics", "pipeline"}
    assert "cpu" in report["hardware"]
    assert {"stages", "latency", "frames_out", "dropped", "output_fps", "wall_s"} <= set(
        report["metrics"]
    )
    assert {"frames_in", "frames_out", "analysis_errors", "masked_whole"} <= set(report["pipeline"])
    assert report["pipeline"]["frames_out"] == FRAMES


def test_an_unknown_detector_is_exit_2(
    square_clip: Path, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    out = tmp_path / "out.mp4"
    code = main([str(square_clip), "--detectors", "nope:x", "-o", str(out)])
    assert code == 2
    assert capsys.readouterr().err.startswith("error: ")
    assert not out.exists()


def test_a_plate_rule_without_a_plate_detector_is_exit_2(
    square_clip: Path, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    rule = Rule(category="license_plate", effect=Effect(type="pixelate"))
    log = tmp_path / "plate.jsonl"
    log.write_text(OpLog([AddRule(request_id="r_1", source="agent", rule=rule)]).to_jsonl())
    out = tmp_path / "out.mp4"
    code = main(
        [str(square_clip), "--log", str(log), "--detectors", "stub:color=red", "-o", str(out)]
    )
    assert code == 2
    assert "license plate" in capsys.readouterr().err
    assert not out.exists()


def test_the_file_sink_needs_an_output(square_clip: Path, capsys: pytest.CaptureFixture) -> None:
    code = main([str(square_clip), "--detectors", "stub:color=red"])
    assert code == 2
    assert "-o/--output" in capsys.readouterr().err


def test_no_detector_is_exit_2(
    square_clip: Path, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    code = main([str(square_clip), "--sink", "null"])
    assert code == 2
    assert "--detectors" in capsys.readouterr().err


def test_a_looping_realtime_run_ends_at_max_seconds(
    square_clip: Path, capsys: pytest.CaptureFixture
) -> None:
    code = main(
        [
            str(square_clip),
            "--detectors",
            "stub:color=red",
            "--sink",
            "null",
            "--loop",
            "--realtime",
            "--max-seconds",
            "0.3",
        ]
    )
    assert code == 0
    assert "frames in " in capsys.readouterr().out


def test_loop_without_max_seconds_is_exit_2(
    square_clip: Path, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    code = main([str(square_clip), "--detectors", "stub:color=red", "--sink", "null", "--loop"])
    assert code == 2
    assert "--max-seconds" in capsys.readouterr().err


def test_a_delay_too_short_for_the_every_and_hold_is_exit_2_and_writes_nothing(
    square_clip: Path, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    out = tmp_path / "out.mp4"
    code = main(
        [
            str(square_clip),
            "--detectors",
            "stub:color=red",
            "--every",
            "10",
            "--delay",
            "0.2",
            "-o",
            str(out),
        ]
    )
    assert code == 2
    assert "--delay" in capsys.readouterr().err
    assert not out.exists()


def test_every_longer_than_the_hold_at_30_fps_is_exit_2_and_writes_nothing(
    square_clip: Path, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    out = tmp_path / "out.mp4"
    code = main(
        [str(square_clip), "--detectors", "stub:color=red", "--every", "30", "-o", str(out)]
    )
    assert code == 2
    assert "--every" in capsys.readouterr().err
    assert not out.exists()


@pytest.fixture
def cameras(monkeypatch: pytest.MonkeyPatch) -> list[FakeCamera]:
    """Every virtual camera the CLI opens is a FakeCamera; the list collects them."""
    opened: list[FakeCamera] = []

    def open_fake(width: int, height: int, fps: float) -> FakeCamera:
        camera = FakeCamera(width, height, fps)
        opened.append(camera)
        return camera

    monkeypatch.setattr(vcam, "_open_camera", open_fake)
    return opened


def is_black(image: np.ndarray) -> bool:
    return not image.any()


def test_vcam_sends_only_black_or_masked_frames(
    square_clip: Path,
    person_rule_log: Path,
    cameras: list[FakeCamera],
    capsys: pytest.CaptureFixture,
) -> None:
    code = main(
        [
            str(square_clip),
            "--log",
            str(person_rule_log),
            "--detectors",
            "stub:color=red",
            "--sink",
            "vcam",
        ]
    )
    assert code == 0
    (camera,) = cameras
    assert camera.sent, "the fake camera received no frames"
    for image in camera.sent:
        assert is_black(image) or not is_red(image).any()
    assert camera.closed
    summary = capsys.readouterr().out
    assert 'virtual camera "' in summary
    assert "virtual camera: sent " in summary


def test_vcam_with_o_also_records_every_frame(
    square_clip: Path,
    person_rule_log: Path,
    tmp_path: Path,
    cameras: list[FakeCamera],
    capsys: pytest.CaptureFixture,
) -> None:
    out = tmp_path / "out.mp4"
    code = main(
        [
            str(square_clip),
            "--log",
            str(person_rule_log),
            "--detectors",
            "stub:color=red",
            "--sink",
            "vcam",
            "-o",
            str(out),
        ]
    )
    assert code == 0
    assert cameras[0].closed
    summary = capsys.readouterr().out
    assert f'-> virtual camera "OBS Virtual Camera" (+ {out})' in summary
    with VideoReader(out) as reader:
        assert len(reader) == FRAMES
        for n in range(len(reader)):
            assert not is_red(reader.read(n).image[SQUARE]).any()


def test_a_missing_vcam_driver_is_exit_2_and_writes_no_output(
    square_clip: Path,
    person_rule_log: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    def no_driver(width: int, height: int, fps: float) -> None:
        raise LiveError("the virtual camera driver was not found: install OBS Studio")

    monkeypatch.setattr(vcam, "_open_camera", no_driver)
    out = tmp_path / "out.mp4"
    code = main(
        [
            str(square_clip),
            "--log",
            str(person_rule_log),
            "--detectors",
            "stub:color=red",
            "--sink",
            "vcam",
            "-o",
            str(out),
        ]
    )
    assert code == 2
    assert "OBS" in capsys.readouterr().err
    assert not out.exists()


def test_vcam_output_must_be_an_mp4(
    square_clip: Path,
    tmp_path: Path,
    cameras: list[FakeCamera],
    capsys: pytest.CaptureFixture,
) -> None:
    out = tmp_path / "out.mov"
    code = main(
        [str(square_clip), "--detectors", "stub:color=red", "--sink", "vcam", "-o", str(out)]
    )
    assert code == 2
    assert ".mp4" in capsys.readouterr().err
    assert cameras == []
    assert not out.exists()


def test_vcam_refuses_to_read_the_virtual_camera_itself(
    cameras: list[FakeCamera],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    def source_opened(*args: object, **kwargs: object) -> None:
        raise AssertionError("the webcam source was opened")

    monkeypatch.setattr("vibe.live.__main__.WebcamSource", source_opened)
    code = main(
        [
            "webcam: obs virtual camera ",
            "--detectors",
            "stub:color=red",
            "--sink",
            "vcam",
        ]
    )
    assert code == 2
    assert "writes to" in capsys.readouterr().err
    assert cameras == []


def test_metrics_json_has_vcam_stats_when_vcam_is_used(
    square_clip: Path,
    person_rule_log: Path,
    tmp_path: Path,
    cameras: list[FakeCamera],
) -> None:
    metrics_path = tmp_path / "metrics.json"
    code = main(
        [
            str(square_clip),
            "--log",
            str(person_rule_log),
            "--detectors",
            "stub:color=red",
            "--sink",
            "vcam",
            "--metrics-json",
            str(metrics_path),
        ]
    )
    assert code == 0
    report = json.loads(metrics_path.read_text(encoding="utf-8"))
    assert set(report["vcam"]) == {"sent", "repeats", "stale_black", "send_p50_ms"}
    assert report["vcam"]["sent"] > 0
