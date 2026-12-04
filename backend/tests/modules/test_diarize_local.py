"""F-32: the local diarization backend. No network, no model: sherpa-onnx is replaced by a fake,
except in the last test, which runs the real one only if it and its weights are installed."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from vibe.modules import ModuleError, make_analysis, run_analysis
from vibe.modules.diarize import (
    EMBEDDING,
    KIND,
    SEGMENTATION,
    Diarization,
    DiarizationAnalysis,
    DiarizeError,
    _engine,
    cached_diarization,
    diarize_video,
    main,
    turns_from_segments,
)
from vibe.modules.download import manifest, model_path
from vibe.modules.remote import RemoteClient, create_app
from vibe.storage import Storage, VideoRef
from vibe.video import write_wav

RATE = 16000


class FakeDiarizer:
    """Stands in for ``sherpa_onnx.OfflineSpeakerDiarization``; returns ``segments``."""

    sample_rate = RATE
    segments: list[tuple[float, float, int]] = []
    loads = 0
    calls = 0
    configs: list[SimpleNamespace] = []

    def __init__(self, config: SimpleNamespace) -> None:
        FakeDiarizer.loads += 1
        FakeDiarizer.configs.append(config)

    def process(self, samples: np.ndarray) -> SimpleNamespace:
        assert samples.dtype == np.float32 and samples.ndim == 1
        FakeDiarizer.calls += 1
        found = [SimpleNamespace(start=a, end=b, speaker=c) for a, b, c in self.segments]
        return SimpleNamespace(sort_by_start_time=lambda: sorted(found, key=lambda s: s.start))


def _config(**kwargs: object) -> SimpleNamespace:
    return SimpleNamespace(validate=lambda: True, **kwargs)


@pytest.fixture(autouse=True)
def _fresh_engine() -> None:
    """``_engine`` keeps loaded diarizers; each test swaps in its own fake package."""
    _engine.cache_clear()


@pytest.fixture
def weights(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Placeholder weight files where ``models.json`` says they go (the fake never reads them)."""
    models = tmp_path / "models"
    monkeypatch.setenv("VIBE_MODELS_DIR", str(models))
    for name in (SEGMENTATION, EMBEDDING):
        path = model_path(manifest()[name], models)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not a real model")
    return models


@pytest.fixture
def sherpa(monkeypatch: pytest.MonkeyPatch, weights: Path) -> type[FakeDiarizer]:
    FakeDiarizer.loads = FakeDiarizer.calls = 0
    FakeDiarizer.configs = []
    # Two speakers: cluster 4 talks first, so it becomes S1; cluster 0 becomes S2.
    FakeDiarizer.segments = [(0.5, 2.0, 4), (1.8, 3.0, 0), (3.0, 4.0, 4)]
    fake = SimpleNamespace(
        OfflineSpeakerDiarizationConfig=_config,
        OfflineSpeakerSegmentationModelConfig=SimpleNamespace,
        OfflineSpeakerSegmentationPyannoteModelConfig=SimpleNamespace,
        SpeakerEmbeddingExtractorConfig=SimpleNamespace,
        FastClusteringConfig=SimpleNamespace,
        OfflineSpeakerDiarization=FakeDiarizer,
    )
    monkeypatch.setitem(sys.modules, "sherpa_onnx", fake)
    return FakeDiarizer


@pytest.fixture
def stored(tmp_path: Path) -> tuple[Storage, VideoRef]:
    """A 1 s audio file in storage (``extract_audio`` reads it like a video's audio track)."""
    wav = tmp_path / "talk.wav"
    write_wav(wav, np.zeros(RATE, np.float32), RATE)
    storage = Storage(tmp_path / "data")
    return storage, storage.add_video(wav)


# --- turns_from_segments ---------------------------------------------------------------------


def test_clusters_are_numbered_by_first_turn() -> None:
    d = turns_from_segments([(5.0, 6.0, 7), (0.0, 1.0, 3), (2.0, 3.0, 7)], model="m")
    assert d.speakers == ["S1", "S2"]
    assert [(t.start, t.end, t.speaker) for t in d.turns] == [
        (0.0, 1.0, "S1"),
        (2.0, 3.0, "S2"),
        (5.0, 6.0, "S2"),
    ]


def test_one_speakers_overlapping_or_touching_segments_are_joined() -> None:
    d = turns_from_segments([(0.0, 2.0, 1), (1.5, 3.0, 1), (3.0, 4.0, 1), (5.0, 6.0, 1)], "m")
    assert [(t.start, t.end) for t in d.turns] == [(0.0, 4.0), (5.0, 6.0)]


def test_two_speakers_may_still_overlap() -> None:
    d = turns_from_segments([(0.0, 2.0, 1), (1.0, 3.0, 2)], "m")
    assert [(t.start, t.end, t.speaker) for t in d.turns] == [(0.0, 2.0, "S1"), (1.0, 3.0, "S2")]


def test_times_are_rounded_to_the_millisecond_and_empty_segments_dropped() -> None:
    d = turns_from_segments([(0.12345, 0.98765, 0), (2.0, 2.0002, 1), (3.0, 2.0, 1)], "m")
    assert [(t.start, t.end) for t in d.turns] == [(0.123, 0.988)]
    assert d.speakers == ["S1"]  # a speaker with no turn left isn't listed


def test_no_segments_is_a_valid_diarization_with_nobody() -> None:
    d = turns_from_segments([], "m")
    assert d.speakers == [] and d.turns == []


# --- the analysis -----------------------------------------------------------------------------


def test_local_diarizes_once_then_replays_the_cache(
    sherpa: type[FakeDiarizer], stored: tuple[Storage, VideoRef]
) -> None:
    storage, video = stored
    analysis = DiarizationAnalysis()

    made = diarize_video(storage, video, backend="local")

    assert made.model == analysis.key
    assert made.speakers == ["S1", "S2"]
    assert [(t.start, t.end, t.speaker) for t in made.turns] == [
        (0.5, 2.0, "S1"),
        (1.8, 3.0, "S2"),
        (3.0, 4.0, "S1"),
    ]
    assert storage.cache_path(video.sha256, KIND, analysis.key).is_file()
    # Cached: the stub (and any later run) replays it without the model.
    assert diarize_video(storage, video, backend="stub") == made
    assert cached_diarization(storage, video) == made
    assert sherpa.calls == 1


def test_the_cache_holds_turns_only_never_embeddings(
    sherpa: type[FakeDiarizer], stored: tuple[Storage, VideoRef]
) -> None:
    storage, video = stored
    diarize_video(storage, video, backend="local")

    path = storage.cache_path(video.sha256, KIND, DiarizationAnalysis().key)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data) == {"model", "speakers", "turns"}
    assert all(set(t) == {"start", "end", "speaker"} for t in data["turns"])
    assert not DiarizationAnalysis.biometric


def test_settings_reach_sherpa_onnx_and_the_model_is_loaded_once(
    sherpa: type[FakeDiarizer], tmp_path: Path
) -> None:
    analysis = DiarizationAnalysis(threshold=0.8, num_speakers=2)
    for name in ("a.wav", "b.wav"):  # two videos, same settings
        wav = tmp_path / name
        write_wav(wav, np.full(RATE, 0.01 if name == "a.wav" else 0.02, np.float32), RATE)
        analysis.compute(wav)

    assert sherpa.loads == 1 and sherpa.calls == 2
    clustering = sherpa.configs[0].clustering
    assert (clustering.num_clusters, clustering.threshold) == (2, 0.8)
    seg = sherpa.configs[0].segmentation.pyannote.model
    assert seg.endswith(manifest()[SEGMENTATION].file)


def test_missing_package_says_how_to_install(
    weights: Path, stored: tuple[Storage, VideoRef], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "sherpa_onnx", None)  # makes the import fail
    storage, video = stored
    with pytest.raises(DiarizeError, match="--extra diarize"):
        diarize_video(storage, video, backend="local")
    assert cached_diarization(storage, video) is None


def test_missing_weights_give_the_download_command(
    sherpa: type[FakeDiarizer], weights: Path, stored: tuple[Storage, VideoRef]
) -> None:
    model_path(manifest()[EMBEDDING], weights).unlink()
    storage, video = stored
    with pytest.raises(DiarizeError, match=f"python -m vibe.modules download {EMBEDDING}"):
        diarize_video(storage, video, backend="local")
    assert cached_diarization(storage, video) is None and sherpa.calls == 0


@pytest.mark.parametrize(
    ("settings", "problem"),
    [
        ({"threshold": 0}, "threshold"),
        ({"num_speakers": 0}, "num_speakers"),
        ({"embedding": "yunet-typo"}, "models.json"),
        ({"weights": {SEGMENTATION: "0" * 64, EMBEDDING: "1" * 64}}, "don't match"),
    ],
)
def test_bad_settings_are_refused(settings: dict, problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        DiarizationAnalysis(**settings)
    # What the model server sees: a refused request, never a result under the wrong key.
    with pytest.raises(ModuleError, match="bad settings"):
        make_analysis("diarization", settings)


def test_the_model_server_can_rebuild_it_from_its_settings() -> None:
    analysis = DiarizationAnalysis(threshold=0.7)
    rebuilt = make_analysis(analysis.module, analysis.settings)
    assert isinstance(rebuilt, DiarizationAnalysis) and rebuilt.key == analysis.key


def test_the_key_names_the_models_and_changes_with_the_threshold() -> None:
    key = DiarizationAnalysis().key
    assert key.startswith("sherpa-onnx-pyannote-seg-3.0-wespeaker-resnet34-lm-")
    assert DiarizationAnalysis(threshold=0.7).key != key


def test_remote_diarizes_on_the_model_server_and_caches_here(
    sherpa: type[FakeDiarizer],
    stored: tuple[Storage, VideoRef],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage, video = stored
    http = TestClient(create_app(Storage(tmp_path / "server")))

    def transport(method, url, headers, body, timeout):
        content = body.read_bytes() if isinstance(body, Path) else body
        r = http.request(
            method, url.removeprefix("http://gpu-box:8765"), headers=headers, content=content
        )
        return r.status_code, r.json()

    client = RemoteClient("http://gpu-box:8765", frozenset({"gpu-box"}), transport=transport)
    monkeypatch.setattr(RemoteClient, "from_env", classmethod(lambda cls: client))

    made = diarize_video(storage, video, backend="remote")

    assert made.speakers == ["S1", "S2"] and sherpa.calls == 1
    assert diarize_video(storage, video, backend="stub") == made
    assert run_analysis(storage, video, DiarizationAnalysis(), "stub").source == "cache"


# --- command line ----------------------------------------------------------------------------


@pytest.fixture
def cli_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sherpa: type[FakeDiarizer]) -> Path:
    monkeypatch.setenv("VIBE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("VIBE_BACKEND", "local")
    wav = tmp_path / "talk.wav"
    write_wav(wav, np.zeros(RATE, np.float32), RATE)
    return wav


def test_cli_prints_the_cache_path_turns_and_talk_time(
    cli_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(cli_env)]) == 0
    out = capsys.readouterr().out.splitlines()

    assert Path(out[0]).parts[-2:] == (KIND, f"{DiarizationAnalysis().key}.json")
    assert out[1:4] == [
        "    0.50     2.00  S1",
        "    1.80     3.00  S2",
        "    3.00     4.00  S1",
    ]
    assert out[4:] == ["S1: 2.5 s", "S2: 1.2 s", "talking over each other: 0.2 s"]


def test_cli_passes_speakers_and_threshold(
    cli_env: Path, sherpa: type[FakeDiarizer], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(cli_env), "--speakers", "2", "--threshold", "0.8"]) == 0
    clustering = sherpa.configs[0].clustering
    assert (clustering.num_clusters, clustering.threshold) == (2, 0.8)
    assert DiarizationAnalysis(threshold=0.8, num_speakers=2).key in capsys.readouterr().out


def test_cli_says_when_a_cached_result_was_made_with_other_settings(
    cli_env: Path, sherpa: type[FakeDiarizer], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(cli_env)]) == 0
    capsys.readouterr()

    assert main([str(cli_env), "--threshold", "0.9"]) == 0
    captured = capsys.readouterr()
    assert "already diarized" in captured.err and "Delete" in captured.err
    assert DiarizationAnalysis().key in captured.out  # the result shown is the cached one
    assert sherpa.calls == 1


def test_cli_says_when_nobody_speaks(
    cli_env: Path, sherpa: type[FakeDiarizer], capsys: pytest.CaptureFixture[str]
) -> None:
    sherpa.segments = []
    assert main([str(cli_env)]) == 0
    assert "nobody speaks" in capsys.readouterr().out


def test_cli_errors_exit_1_with_a_message(
    cli_env: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(tmp_path / "missing.mp4")]) == 1
    assert capsys.readouterr().err.startswith("error:")

    assert main([str(cli_env), "--threshold", "0"]) == 1
    assert "threshold" in capsys.readouterr().err


# --- the real thing, when it's installed ---------------------------------------------------


def _real_weights() -> list[Path]:
    return [model_path(manifest()[name]) for name in (SEGMENTATION, EMBEDDING)]


@pytest.mark.skipif(
    not all(p.is_file() for p in _real_weights()),
    reason="diarization weights not downloaded (python -m vibe.modules download "
    f"{SEGMENTATION} {EMBEDDING})",
)
def test_real_sherpa_onnx_runs_and_gives_a_valid_diarization(
    stored: tuple[Storage, VideoRef],
) -> None:
    # Only that it runs end to end: the clip is silence, so nobody should be found. Accuracy is
    # for the benchmark harness, on real speech.
    pytest.importorskip("sherpa_onnx", reason="sherpa-onnx not installed (--extra diarize)")
    storage, video = stored

    made = diarize_video(storage, video, backend="local")

    assert isinstance(made, Diarization) and made.turns == []
