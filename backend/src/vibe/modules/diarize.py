"""Who spoke when (F-32): speaker turns, cached per video through F-08's analysis cache.

Times are source seconds (D-013), like F-31's transcript, so a turn can go straight into a
``TimeRange``. Speakers are anonymous ids ``S1``, ``S2``, ... numbered by when each first speaks,
so "speaker 2" in a request is ``S2``. They name voices within one video, not people.

**One diarization per video.** The ids only mean something against the result that made them,
so :func:`cached_diarization` reads "whatever is cached" through ``replay`` and refuses to pick
between several (``AmbiguousAnalysis``). To redo a video, delete ``cache/<sha256>/speakers/``.

**No voiceprints in the cache (D-017).** A model's speaker embeddings stay in memory on the
machine that runs it; only the turns (ids and times) are cached and shared.

Backends (``VIBE_BACKEND``), after a cache hit on any of them:
- ``stub``: replays a cached result (e.g. one copied from a teammate's
  ``cache/<sha256>/speakers/``) and raises ``NoAnalysis`` if there is none, never an empty one.
- ``local``: :class:`DiarizationAnalysis` through ``run_analysis``: sherpa-onnx runs pyannote
  segmentation-3.0 and the WeSpeaker ResNet34-LM embedding as ONNX on the CPU, no PyTorch
  (``uv sync --inexact --extra diarize``, then ``python -m vibe.modules download
  pyannote-seg-3.0 wespeaker-resnet34-lm``). Proposed D-028,
  ``docs/research/f32-diarization-model.md``.
- ``remote``: the same analysis on the model server, cached here.

By hand: ``uv run python -m vibe.modules.diarize clip.mp4 [--speakers N] [--threshold T]``
prints the cached result's path, every turn and each speaker's talk time.

**Voiceprints never reach Python.** sherpa-onnx computes and clusters the embeddings inside its
own library and returns only ``(start, end, cluster)`` segments, so there is nothing biometric
to keep or leak: the analysis isn't biometric, and its cache kind isn't either.

This module only needs pydantic at import time, so the toolbox and the renderer can import it
cheaply; numpy, the audio reader and sherpa-onnx load inside :meth:`DiarizationAnalysis.compute`.
"""

import functools
import re
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from pydantic import Field, ValidationError, model_validator

from vibe.config import Backend, model_backend
from vibe.contract.common import Model
from vibe.modules.backend import Analysis, register, replay, run_analysis
from vibe.modules.cache import ModuleError, NoAnalysis
from vibe.storage import Project, Storage, VideoRef

if TYPE_CHECKING:
    from vibe.contract import TimelineState
    from vibe.modules.transcribe import Transcript, Word

KIND = "speakers"
"""Cache folder for diarization results. Not a biometric kind: it holds turns, not voiceprints."""

_SPEAKER_ID = re.compile(r"S[1-9][0-9]*")


class DiarizeError(ModuleError):
    """Diarization can't run here (sherpa-onnx or its weights missing, a bad setting), or a
    cached result isn't in this version's format."""


def speaker_id(number: int) -> str:
    """``2`` -> ``"S2"``: the id "speaker 2" refers to."""
    if number < 1:
        raise ValueError(f"speakers are numbered from 1, got {number}")
    return f"S{number}"


class SpeakerTurn(Model):
    """One stretch of one speaker talking. Start included, end excluded."""

    start: float = Field(ge=0, description="Source seconds.")
    end: float = Field(description="Source seconds, excluded.")
    speaker: str = Field(pattern=_SPEAKER_ID.pattern, description='e.g. "S2".')

    @model_validator(mode="after")
    def _end_after_start(self) -> "SpeakerTurn":
        if self.end <= self.start:
            raise ValueError(f"end ({self.end}) must be after start ({self.start})")
        return self


class Diarization(Model):
    """Every speaker turn in a video.

    Rules, checked on load so a bad cache file fails loudly instead of muting the wrong voice:
    ``speakers`` is exactly ``S1..Sn`` in order of each one's first turn, every turn's speaker is
    listed, ``turns`` is sorted by start, and one speaker's turns never overlap each other.
    Different speakers' turns may overlap (people talking over each other)."""

    model: str = Field(description="What made it: the analysis key, or a fixture's name.")
    speakers: list[str]
    turns: list[SpeakerTurn]

    @model_validator(mode="after")
    def _consistent(self) -> "Diarization":
        expected = [speaker_id(i + 1) for i in range(len(self.speakers))]
        if self.speakers != expected:
            raise ValueError(f"speakers must be {expected} in order, got {self.speakers}")
        starts = [t.start for t in self.turns]
        if starts != sorted(starts):
            raise ValueError("turns must be sorted by start")
        first_seen: list[str] = []
        last_end: dict[str, float] = {}
        for turn in self.turns:
            if turn.speaker not in self.speakers:
                raise ValueError(f"turn speaker {turn.speaker!r} isn't in speakers")
            if turn.speaker not in first_seen:
                first_seen.append(turn.speaker)
            if turn.start < last_end.get(turn.speaker, 0.0):
                raise ValueError(f"{turn.speaker}'s turns overlap at {turn.start}s")
            last_end[turn.speaker] = turn.end
        if first_seen != self.speakers:
            raise ValueError(
                f"speakers must be numbered by first turn ({first_seen}), and each needs a turn"
            )
        return self


class Interval(NamedTuple):
    start: float
    end: float


# --- helpers ------------------------------------------------------------------------------


def merge_intervals(intervals: Iterable[Interval]) -> list[Interval]:
    """Sorted, with touching or overlapping intervals joined."""
    merged: list[Interval] = []
    for iv in sorted(intervals):
        if merged and iv.start <= merged[-1].end:
            merged[-1] = Interval(merged[-1].start, max(merged[-1].end, iv.end))
        else:
            merged.append(iv)
    return merged


def overlaps(d: Diarization) -> list[Interval]:
    """Where two or more speakers talk at once, merged and sorted."""
    events = sorted(
        [(t.start, 1) for t in d.turns] + [(t.end, -1) for t in d.turns],
        key=lambda e: (e[0], e[1]),  # at a shared time, an end comes before a start
    )
    found: list[Interval] = []
    talking = 0
    since = 0.0
    for time, step in events:
        if talking >= 2 and time > since:
            found.append(Interval(since, time))
        talking += step
        since = time
    return merge_intervals(found)


def talk_seconds(d: Diarization) -> dict[str, float]:
    """Seconds each speaker talks, in speaker order. Overlapped time counts for each of them."""
    totals = dict.fromkeys(d.speakers, 0.0)
    for t in d.turns:
        totals[t.speaker] += t.end - t.start
    return totals


def speaker_at(d: Diarization, t: float) -> list[str]:
    """The speakers talking at source time ``t``, in speaker order: none, one, or several
    where they overlap."""
    talking = {turn.speaker for turn in d.turns if turn.start <= t < turn.end}
    return [s for s in d.speakers if s in talking]


def speaker_spans(
    d: Diarization, speaker: str, start: float = 0.0, end: float | None = None
) -> list[Interval]:
    """``speaker``'s turns clipped to ``[start, end)`` (``end=None``: to the end of the video).
    Overlapped stretches are included: they're still that speaker's voice."""
    stop = float("inf") if end is None else end
    return [
        Interval(max(t.start, start), min(t.end, stop))
        for t in d.turns
        if t.speaker == speaker and t.end > start and t.start < stop
    ]


def overlapped_seconds(d: Diarization, spans: Sequence[Interval]) -> float:
    """How much of ``spans`` someone else talks over, e.g. what muting them also silences."""
    shared = overlaps(d)
    return sum(
        max(0.0, min(a.end, b.end) - max(a.start, b.start))
        for a in merge_intervals(spans)
        for b in shared
    )


class SpeakerLine(Model):
    """Consecutive transcript words by one speaker, for showing "Speaker 2: ..." lines."""

    start: float
    end: float
    speaker: str | None = Field(description="Null where no turn covers the words.")
    text: str


def _word_speaker(d: Diarization, word: "Word") -> str | None:
    """The speaker whose turns cover most of the word; ties go to the lower id. A zero-length
    word goes to whoever talks at its start."""
    if word.end <= word.start:
        found = speaker_at(d, word.start)
        return found[0] if found else None
    best, most = None, 0.0
    for s in d.speakers:
        covered = sum(iv.end - iv.start for iv in speaker_spans(d, s, word.start, word.end))
        if covered > most:
            best, most = s, covered
    return best


def label_words(transcript: "Transcript", d: Diarization) -> list[SpeakerLine]:
    """The transcript as lines, one per run of words by the same speaker. A Whisper segment
    that two people share is split between them; lines never join two segments."""
    lines: list[SpeakerLine] = []
    for segment in transcript.segments:
        run: list[Word] = []
        run_speaker: str | None = None
        for word in segment.words:
            who = _word_speaker(d, word)
            if run and who != run_speaker:
                lines.append(_line(run, run_speaker))
                run = []
            run.append(word)
            run_speaker = who
        if run:
            lines.append(_line(run, run_speaker))
    return lines


def _line(words: "list[Word]", speaker: str | None) -> SpeakerLine:
    return SpeakerLine(
        start=words[0].start,
        end=words[-1].end,
        speaker=speaker,
        text=" ".join(w.text for w in words),
    )


# --- local backend: sherpa-onnx -----------------------------------------------------------

SEGMENTATION = "pyannote-seg-3.0"
"""``models.json`` entry for the segmentation model (who talks in each 10 s window)."""
EMBEDDING = "wespeaker-resnet34-lm"
"""``models.json`` entry for the speaker embedding model (which windows sound alike)."""
DEFAULT_THRESHOLD = 0.5
"""sherpa-onnx's own default. Higher: fewer speakers. Not tuned on our clips yet (F-32)."""
_DECIMALS = 3
"""Turn times are rounded to the millisecond: finer means nothing for a mute."""


def turns_from_segments(segments: Iterable[tuple[float, float, int]], model: str) -> Diarization:
    """A diarizer's ``(start, end, cluster)`` segments as a valid :class:`Diarization`.

    Clusters become ``S1..Sn`` in order of first turn, one speaker's overlapping or touching
    segments are joined, and empty ones are dropped. Different speakers may still overlap.
    """
    ordered = sorted(
        (
            (round(start, _DECIMALS), round(end, _DECIMALS), cluster)
            for start, end, cluster in segments
        ),
        key=lambda s: (s[0], s[1]),  # stable: equal times keep the diarizer's order
    )
    ids: dict[int, str] = {}
    turns: list[SpeakerTurn] = []
    last: dict[str, int] = {}  # each speaker's latest turn, as an index into ``turns``
    for start, end, cluster in ordered:
        if end <= start:
            continue
        speaker = ids.setdefault(cluster, speaker_id(len(ids) + 1))
        before = last.get(speaker)
        if before is not None and start <= turns[before].end:
            joined = max(turns[before].end, end)
            turns[before] = SpeakerTurn(start=turns[before].start, end=joined, speaker=speaker)
            continue
        last[speaker] = len(turns)
        turns.append(SpeakerTurn(start=start, end=end, speaker=speaker))
    return Diarization(model=model, speakers=list(ids.values()), turns=turns)


@register
class DiarizationAnalysis(Analysis):
    """Who spoke when, with sherpa-onnx on the CPU. The model server rebuilds it from
    ``settings``, so they match ``__init__``'s arguments exactly.

    ``weights`` pins each model's sha256 from ``models.json``: a different file gives a new
    cache key, and a model server whose ``models.json`` pins other files refuses the request
    instead of caching its result under our key.
    """

    module = "diarization"
    kind = KIND
    version = 1
    """Bump when ``turns_from_segments`` or the cached format changes."""

    def __init__(
        self,
        threshold: float = DEFAULT_THRESHOLD,
        num_speakers: int = -1,
        segmentation: str = SEGMENTATION,
        embedding: str = EMBEDDING,
        weights: dict[str, str] | None = None,
    ) -> None:
        if not threshold > 0:
            raise ValueError(f"threshold must be above 0, got {threshold}")
        if num_speakers != -1 and num_speakers < 1:
            raise ValueError(f"num_speakers is -1 (find them) or at least 1, got {num_speakers}")
        pinned = _pinned(segmentation, embedding)
        if weights is not None and weights != pinned:
            raise ValueError(f"weights {weights} don't match this machine's models.json {pinned}")
        super().__init__(
            threshold=threshold,
            num_speakers=num_speakers,
            segmentation=segmentation,
            embedding=embedding,
            weights=pinned,
        )
        self.threshold = threshold
        self.num_speakers = num_speakers
        self.segmentation = segmentation
        self.embedding = embedding

    @property
    def name(self) -> str:
        return f"sherpa-onnx-{self.segmentation}-{self.embedding}"

    def compute(self, video_path: Path) -> object:
        import numpy as np

        from vibe.video import extract_audio

        engine = _engine(
            str(_weights_file(self.segmentation)),
            str(_weights_file(self.embedding)),
            self.threshold,
            self.num_speakers,
        )
        samples, rate = extract_audio(video_path, sample_rate=engine.sample_rate)
        result = engine.process(samples.astype(np.float32))
        segments = [(s.start, s.end, s.speaker) for s in result.sort_by_start_time()]
        return turns_from_segments(segments, model=self.key).model_dump(mode="json")


def _pinned(*names: str) -> dict[str, str]:
    """Each model's pinned sha256 from ``models.json``."""
    from vibe.modules.download import manifest

    entries = manifest()
    pinned = {}
    for name in names:
        entry = entries.get(name)
        if entry is None or entry.file is None or entry.sha256 is None:
            raise ValueError(f"{name!r} isn't a pinned weights file in models.json")
        pinned[name] = entry.sha256
    return pinned


def _weights_file(name: str) -> Path:
    from vibe.modules.download import manifest, model_path

    path = model_path(manifest()[name])
    if not path.is_file():
        raise DiarizeError(
            f"{name} weights aren't downloaded: run `uv run python -m vibe.modules download "
            f"{name}` in backend/ (expected {path})"
        )
    return path


@functools.lru_cache(maxsize=2)
def _engine(
    segmentation: str, embedding: str, threshold: float, num_speakers: int
):  # no return type: sherpa-onnx is optional
    """The loaded diarizer, kept so a second video doesn't reload the weights."""
    try:
        import sherpa_onnx
    except ImportError as e:
        raise DiarizeError(
            "sherpa-onnx isn't installed: run `uv sync --inexact --extra diarize` in backend/"
        ) from e
    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=segmentation)
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=embedding),
        clustering=sherpa_onnx.FastClusteringConfig(num_clusters=num_speakers, threshold=threshold),
    )
    if not config.validate():
        raise DiarizeError(f"sherpa-onnx refused the config for {segmentation} and {embedding}")
    return sherpa_onnx.OfflineSpeakerDiarization(config)


# --- cache --------------------------------------------------------------------------------


def _parse(data: object, where: str) -> Diarization:
    try:
        return Diarization.model_validate(data)
    except ValidationError as e:
        raise DiarizeError(
            f"cached diarization {where} isn't in this version's format "
            f"({e.error_count()} problems); delete it to redo"
        ) from e


def cached_diarization(storage: Storage, video: VideoRef) -> Diarization | None:
    """The video's one cached diarization, or ``None`` if it was never diarized.

    Several cached results raise ``AmbiguousAnalysis`` (one per video: speaker ids from two
    runs can't be mixed), and a corrupt one raises ``DiarizeError`` naming the file.
    """
    try:
        result = replay(storage, video.sha256, KIND)
    except NoAnalysis:
        return None
    return _parse(result.data, str(result.path))


def project_diarization(
    storage: Storage, project: Project, state: "TimelineState | None" = None
) -> Diarization | None:
    """Who spoke when, in project time, or ``None`` (cached only).

    A project that is one video, or whose clips still play in the order it was made with, plays
    ``info.video``, so its diarization's times are the project's. Clips in another order play a
    different joined video, whose times the diarization doesn't match: ``None``, so a speaker
    mute is refused there rather than landing on the wrong person. Raises like
    ``cached_diarization``.
    """
    state = state if state is not None else project.state()
    order = [c.clip_id for c in state.clips]
    if order and order != [c.clip_id for c in project.info.clips]:
        return None
    return cached_diarization(storage, project.info.video)


def diarize_video(
    storage: Storage,
    video: VideoRef,
    backend: Backend | None = None,
    analysis: DiarizationAnalysis | None = None,
) -> Diarization:
    """The video's diarization: the cached one on any backend, else made by ``backend``.

    One per video, so a cached result is returned even if it was made with other settings than
    ``analysis`` (its ``model`` says which); delete ``cache/<sha256>/speakers/`` to redo.
    ``stub`` with nothing cached raises ``NoAnalysis`` (unknown, never "nobody talks");
    ``local`` and ``remote`` run ``analysis`` (default settings if ``None``) and cache it.
    """
    found = cached_diarization(storage, video)
    if found is not None:
        return found
    backend = backend or model_backend()
    if backend == "stub":
        raise NoAnalysis(
            f"stub backend: no cached {KIND} for video {video.sha256[:12]}. Copy "
            f"cache/{video.sha256}/{KIND}/ from a teammate, or diarize it on a machine that can."
        )
    try:
        analysis = analysis or DiarizationAnalysis()
    except ValueError as e:  # models.json doesn't pin the default models
        raise DiarizeError(str(e)) from e
    result = run_analysis(storage, video, analysis, backend)
    return _parse(result.data, str(result.path))


# --- command line -------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    from vibe.storage import StorageError
    from vibe.video import VideoError

    parser = argparse.ArgumentParser(
        prog="python -m vibe.modules.diarize",
        description="Find who speaks when in a video (F-32) and cache the speaker turns. The "
        "video is stored in VIBE_DATA_DIR first, like an upload. Runs on VIBE_BACKEND (stub "
        "only replays a cached result).",
    )
    parser.add_argument("video", type=Path)
    parser.add_argument(
        "--speakers", type=int, default=-1, help="how many speakers there are (default: find out)"
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_THRESHOLD,
        help=f"clustering threshold when --speakers isn't given; higher means fewer speakers "
        f"(default: {DEFAULT_THRESHOLD})",
    )
    args = parser.parse_args(argv)
    storage = Storage()
    try:
        analysis = DiarizationAnalysis(threshold=args.threshold, num_speakers=args.speakers)
        ref = storage.add_video(args.video)
        found = diarize_video(storage, ref, analysis=analysis)
        path = replay(storage, ref.sha256, KIND).path
    except (ModuleError, StorageError, VideoError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(path)
    if found.model != analysis.key:
        print(
            f"note: this video was already diarized ({found.model}), so these settings weren't "
            f"used. Delete {path.parent} to redo it.",
            file=sys.stderr,
        )
    for turn in found.turns:
        print(f"{turn.start:8.2f} {turn.end:8.2f}  {turn.speaker}")
    if not found.turns:
        print("nobody speaks")
    for speaker, seconds in talk_seconds(found).items():
        print(f"{speaker}: {seconds:.1f} s")
    shared = sum(iv.end - iv.start for iv in overlaps(found))
    if shared:
        print(f"talking over each other: {shared:.1f} s")
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
