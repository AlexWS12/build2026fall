"""F-23: the sound's level per 20 ms hop, measured from real decoded audio and cached per video."""

import json
from pathlib import Path

import numpy as np
import pytest

from vibe.modules import loudness
from vibe.modules.cache import ModuleError
from vibe.storage import Storage
from vibe.toolbox import LoudnessError
from vibe.video import NoAudioStream, write_wav

RATE = 16000


def wav(path: Path, parts: list[tuple[float, float]]) -> Path:
    """A WAV of ``(seconds, amplitude)`` parts: a 440 Hz sine at that amplitude, 0 = silence."""
    chunks = []
    for seconds, amplitude in parts:
        t = np.arange(round(seconds * RATE)) / RATE
        chunks.append(amplitude * np.sin(2 * np.pi * 440 * t))
    write_wav(path, np.concatenate(chunks).astype(np.float32), RATE)
    return path


def test_a_tone_and_silence_have_their_levels(tmp_path: Path) -> None:
    levels = loudness.measure_levels(str(wav(tmp_path / "a.wav", [(1, 0.5), (1, 0), (0.5, 0.5)])))

    assert len(levels) == 125  # 2.5 s of 20 ms hops
    # A sine of amplitude 0.5 has an RMS of 0.354: -9.0 dBFS. Silence is the floor.
    assert levels[10:40] == pytest.approx([-9.0] * 30, abs=0.2)
    assert levels[60:90] == [loudness.SILENT_DBFS] * 30
    assert levels[110:] == pytest.approx([-9.0] * 15, abs=0.2)


def test_a_last_part_hop_is_measured_too(tmp_path: Path) -> None:
    levels = loudness.measure_levels(str(wav(tmp_path / "a.wav", [(1.01, 0.5)])))

    assert len(levels) == 51


def test_the_same_file_gives_the_same_levels(tmp_path: Path) -> None:
    path = str(wav(tmp_path / "a.wav", [(0.7, 0.2), (0.3, 0)]))

    assert loudness.measure_levels(path) == loudness.measure_levels(path)


def test_levels_are_cached_per_video_and_read_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = Storage(tmp_path / "data")
    ref = storage.add_video(wav(tmp_path / "a.wav", [(1, 0.5), (1, 0)]))

    first = loudness.video_levels(storage, ref)
    assert storage.cache_path(ref.sha256, loudness.KIND, loudness.KEY).is_file()

    monkeypatch.setattr(loudness, "measure_levels", lambda *a, **k: pytest.fail("decoded"))
    assert loudness.video_levels(storage, ref) == first


def test_a_cache_file_in_another_shape_is_never_replaced_silently(tmp_path: Path) -> None:
    storage = Storage(tmp_path / "data")
    ref = storage.add_video(wav(tmp_path / "a.wav", [(1, 0.5)]))
    path = storage.cache_path(ref.sha256, loudness.KIND, loudness.KEY)
    path.parent.mkdir(parents=True)
    path.write_text('{"hop": 0.05, "db": [1, 2]}', encoding="utf-8")

    with pytest.raises(ModuleError, match="delete it"):
        loudness.video_levels(storage, ref)
    assert path.read_text(encoding="utf-8") == '{"hop": 0.05, "db": [1, 2]}'


def test_a_video_with_no_audio_raises_no_audio_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_audio(*args: object, **kwargs: object) -> list[float]:
        raise NoAudioStream("no audio stream")

    monkeypatch.setattr(loudness, "measure_levels", no_audio)
    storage = Storage(tmp_path / "data")
    ref = storage.add_video(wav(tmp_path / "a.wav", [(1, 0.5)]))

    with pytest.raises(NoAudioStream):
        loudness.video_levels(storage, ref)


def test_the_project_loudness_says_why_in_plain_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = Storage(tmp_path / "data")
    project = storage.create_project(wav(tmp_path / "a.wav", [(1, 0.5)]))

    def broken(*args: object, **kwargs: object) -> list[float]:
        raise OSError(f"can't read {tmp_path}")  # a server path: never shown to the user

    monkeypatch.setattr(loudness, "measure_levels", broken)

    with pytest.raises(LoudnessError, match="^its sound can't be read$"):
        loudness.ProjectLoudness(storage, project).levels()


def test_the_project_loudness_measures_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = Storage(tmp_path / "data")
    project = storage.create_project(wav(tmp_path / "a.wav", [(1, 0.5)]))
    calls = []
    real = loudness.project_levels
    monkeypatch.setattr(
        loudness, "project_levels", lambda *a, **k: calls.append(1) or real(*a, **k)
    )
    heard = loudness.ProjectLoudness(storage, project)

    assert heard.levels()[0] == loudness.HOP_S
    heard.levels()
    assert len(calls) == 1


def test_the_toolbox_cli_listens_to_a_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from vibe.toolbox.__main__ import main

    path = wav(tmp_path / "a.wav", [(2, 0.5), (2, 0), (2, 0.5)])

    assert main(["find_silences", "--video", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["time_ranges"] == [{"start": 2.15, "end": 3.85}]


def test_the_toolbox_cli_says_a_file_has_no_sound(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from vibe.toolbox.__main__ import main

    def no_audio(*args: object, **kwargs: object) -> list[float]:
        raise NoAudioStream("no audio stream")

    monkeypatch.setattr(loudness, "measure_levels", no_audio)

    assert main(["find_silences", "--video", str(tmp_path / "x.mp4")]) == 1
    assert "it has no sound" in capsys.readouterr().err
