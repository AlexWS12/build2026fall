"""F-32: speaker turns and their helpers. No GPU, no model: a hand-written diarization fixture.

The fixture (``diarization_two_speakers.json``), on a 10 s clip:
S1 0.5-4.0, S2 3.5-6.0 (they overlap 3.5-4.0), S1 6.5-8.0, S2 8.0-9.5 (touching, no overlap).
"""

import json
from pathlib import Path

import numpy as np
import pytest

from vibe.modules import AmbiguousAnalysis, NoAnalysis, write_json
from vibe.modules.diarize import (
    KIND,
    Diarization,
    DiarizeError,
    Interval,
    cached_diarization,
    diarize_video,
    label_words,
    overlapped_seconds,
    overlaps,
    project_diarization,
    speaker_at,
    speaker_id,
    speaker_spans,
    talk_seconds,
)
from vibe.modules.transcribe import Segment, Transcript, Word
from vibe.storage import Storage, VideoRef
from vibe.video import write_wav

FIXTURE = Path(__file__).with_name("diarization_two_speakers.json")


def load_fixture() -> Diarization:
    return Diarization.model_validate(json.loads(FIXTURE.read_text(encoding="utf-8")))


@pytest.fixture
def d() -> Diarization:
    return load_fixture()


@pytest.fixture
def stored(tmp_path: Path) -> tuple[Storage, VideoRef]:
    wav = tmp_path / "talk.wav"
    write_wav(wav, np.zeros(16000, np.float32), 16000)
    storage = Storage(tmp_path / "data")
    return storage, storage.add_video(wav)


# --- shape ---------------------------------------------------------------------------------


def test_the_fixture_loads(d: Diarization) -> None:
    assert d.speakers == ["S1", "S2"]
    assert [(t.start, t.end, t.speaker) for t in d.turns][1] == (3.5, 6.0, "S2")


def test_speaker_ids_are_numbered_from_one() -> None:
    assert speaker_id(2) == "S2"
    with pytest.raises(ValueError):
        speaker_id(0)


def _turns(*turns: tuple[float, float, str]) -> list[dict[str, object]]:
    return [{"start": s, "end": e, "speaker": who} for s, e, who in turns]


@pytest.mark.parametrize(
    ("speakers", "turns", "problem"),
    [
        (["S2", "S1"], _turns((0, 1, "S2"), (1, 2, "S1")), "in order"),
        (["S1", "S2"], _turns((0, 1, "S2"), (1, 2, "S1")), "first turn"),
        (["S1", "S3"], _turns((0, 1, "S1"), (1, 2, "S3")), "in order"),
        (["S1"], _turns((0, 1, "S1"), (1, 2, "S2")), "isn't in speakers"),
        (["S1", "S2"], _turns((0, 1, "S1")), "each needs a turn"),
        (["S1"], _turns((1, 2, "S1"), (0, 1, "S1")), "sorted"),
        (["S1"], _turns((0, 2, "S1"), (1, 3, "S1")), "overlap"),
        (["S1"], _turns((2, 1, "S1")), "after start"),
        (["S1"], _turns((0, 1, "speaker1")), "pattern"),
    ],
)
def test_a_bad_diarization_is_refused(speakers, turns, problem) -> None:
    with pytest.raises(ValueError, match=problem):
        Diarization.model_validate({"model": "x", "speakers": speakers, "turns": turns})


def test_nobody_talking_is_a_valid_diarization() -> None:
    empty = Diarization(model="x", speakers=[], turns=[])
    assert overlaps(empty) == [] and talk_seconds(empty) == {}


# --- helpers -------------------------------------------------------------------------------


def test_overlaps_are_where_two_talk_at_once(d: Diarization) -> None:
    # 8.0 is where S1 stops and S2 starts: touching, not overlapping.
    assert overlaps(d) == [Interval(3.5, 4.0)]


def test_overlaps_merge_and_count_three_speakers_once() -> None:
    d = Diarization.model_validate(
        {
            "model": "x",
            "speakers": ["S1", "S2", "S3"],
            "turns": _turns((0, 5, "S1"), (1, 3, "S2"), (2, 4, "S3")),
        }
    )
    assert overlaps(d) == [Interval(1, 4)]


def test_talk_seconds_count_overlap_for_both(d: Diarization) -> None:
    assert talk_seconds(d) == {"S1": 5.0, "S2": 4.0}


@pytest.mark.parametrize(
    ("t", "who"),
    [(0.0, []), (0.5, ["S1"]), (3.7, ["S1", "S2"]), (4.0, ["S2"]), (6.2, []), (8.0, ["S2"])],
)
def test_speaker_at(d: Diarization, t: float, who: list[str]) -> None:
    assert speaker_at(d, t) == who


def test_speaker_spans_are_clipped_to_the_range(d: Diarization) -> None:
    assert speaker_spans(d, "S2") == [Interval(3.5, 6.0), Interval(8.0, 9.5)]
    assert speaker_spans(d, "S2", 5.0, 9.0) == [Interval(5.0, 6.0), Interval(8.0, 9.0)]
    assert speaker_spans(d, "S2", 6.0, 8.0) == []  # end excluded on both sides
    assert speaker_spans(d, "S9") == []


def test_overlapped_seconds_is_what_someone_else_says_over_them(d: Diarization) -> None:
    assert overlapped_seconds(d, speaker_spans(d, "S2")) == pytest.approx(0.5)
    assert overlapped_seconds(d, speaker_spans(d, "S2", 5.0)) == 0.0


def _w(start: float, end: float, text: str) -> Word:
    return Word(start=start, end=end, text=text, probability=1.0)


def test_label_words_splits_a_shared_segment_by_speaker(d: Diarization) -> None:
    words = [_w(2.0, 2.5, "Hi"), _w(3.6, 3.9, "wait"), _w(4.2, 4.6, "no"), _w(5.0, 5.5, "me")]
    t = Transcript(
        model="x",
        language="en",
        segments=[
            Segment(start=2.0, end=5.5, text="Hi wait no me", words=words),
            Segment(start=6.6, end=7.0, text="ok", words=[_w(6.6, 7.0, "ok")]),
            Segment(start=6.1, end=6.4, text="hm", words=[_w(6.1, 6.4, "hm")]),
        ],
    )

    lines = [(line.speaker, line.text, line.start, line.end) for line in label_words(t, d)]

    # "wait" is in the overlap: both cover it fully, so the tie goes to S1.
    assert lines == [
        ("S1", "Hi wait", 2.0, 3.9),
        ("S2", "no me", 4.2, 5.5),
        ("S1", "ok", 6.6, 7.0),
        (None, "hm", 6.1, 6.4),
    ]


def test_label_words_gives_a_word_to_whoever_covers_most_of_it(d: Diarization) -> None:
    word = _w(3.4, 5.0, "long")
    t = Transcript(
        model="x", language=None, segments=[Segment(start=3.4, end=5.0, text="long", words=[word])]
    )
    [line] = label_words(t, d)
    assert line.speaker == "S2"  # S1 covers 0.6 s, S2 covers 1.5 s


def test_a_zero_length_word_goes_to_whoever_talks_then(d: Diarization) -> None:
    t = Transcript(
        model="x",
        language=None,
        segments=[Segment(start=5, end=5, text="a", words=[_w(5, 5, "a")])],
    )
    assert label_words(t, d)[0].speaker == "S2"


# --- cache ---------------------------------------------------------------------------------


def _cache(storage: Storage, video: VideoRef, key: str, data: object) -> None:
    write_json(storage, video.sha256, KIND, key, data)


def test_stub_replays_the_cached_diarization(stored, d: Diarization) -> None:
    storage, video = stored
    _cache(storage, video, "fixture-00000000", d.model_dump(mode="json"))

    assert cached_diarization(storage, video) == d
    assert diarize_video(storage, video, backend="stub") == d


@pytest.mark.parametrize("backend", ["local", "remote"])
def test_every_backend_replays_the_cache_first(stored, d: Diarization, backend) -> None:
    storage, video = stored
    _cache(storage, video, "fixture-00000000", d.model_dump(mode="json"))
    assert diarize_video(storage, video, backend=backend) == d


def test_stub_with_nothing_cached_is_no_analysis_not_nobody_talking(stored) -> None:
    storage, video = stored
    assert cached_diarization(storage, video) is None
    with pytest.raises(NoAnalysis, match="stub backend"):
        diarize_video(storage, video, backend="stub")


def test_two_cached_diarizations_are_refused_not_picked(stored, d: Diarization) -> None:
    storage, video = stored
    _cache(storage, video, "fixture-00000000", d.model_dump(mode="json"))
    _cache(storage, video, "other-11111111", d.model_dump(mode="json"))
    with pytest.raises(AmbiguousAnalysis):
        cached_diarization(storage, video)


def test_a_corrupt_cache_names_the_file_and_is_kept(stored) -> None:
    storage, video = stored
    _cache(storage, video, "bad-00000000", {"model": "x", "speakers": ["S2"], "turns": []})
    with pytest.raises(DiarizeError, match="bad-00000000"):
        cached_diarization(storage, video)
    assert storage.cache_path(video.sha256, KIND, "bad-00000000").is_file()


def test_the_cache_kind_is_not_biometric() -> None:
    from vibe.modules.cache import is_biometric_kind

    assert not is_biometric_kind(KIND)


# --- in a project (multi-clip projects, F-62) ----------------------------------------------


def _project(video: VideoRef, made: list[str], now: list[str]) -> object:
    """Just what ``project_diarization`` reads: the made order, the order now, the video."""
    from types import SimpleNamespace

    state = SimpleNamespace(clips=[SimpleNamespace(clip_id=c) for c in now])
    info = SimpleNamespace(video=video, clips=[SimpleNamespace(clip_id=c) for c in made])
    return SimpleNamespace(info=info, state=lambda: state)


@pytest.mark.parametrize(
    ("made", "now"), [([], []), (["c1", "c2"], ["c1", "c2"])], ids=["one video", "made order"]
)
def test_a_project_playing_its_video_uses_its_diarization(stored, d, made, now) -> None:
    storage, video = stored
    _cache(storage, video, "fixture-00000000", d.model_dump(mode="json"))
    assert project_diarization(storage, _project(video, made, now)) == d  # type: ignore[arg-type]


@pytest.mark.parametrize("now", [["c2", "c1"], ["c1"]], ids=["reordered", "a clip removed"])
def test_clips_in_another_order_have_no_diarization(stored, d, now) -> None:
    # Another order plays another joined video: the turns' times would land on the wrong voice.
    storage, video = stored
    _cache(storage, video, "fixture-00000000", d.model_dump(mode="json"))
    project = _project(video, ["c1", "c2"], now)
    assert project_diarization(storage, project) is None  # type: ignore[arg-type]
