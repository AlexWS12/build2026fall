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
- ``local`` / ``remote``: TODO(F-32): no diarization model is chosen yet (no decision row).
  When one is, add an ``Analysis`` subclass here with ``kind = KIND`` whose ``compute`` runs
  the model, relabels its speakers to ``S1..Sn`` by first turn, and returns
  ``Diarization(...).model_dump(mode="json")``; then route these backends through
  ``run_analysis``. Until then they raise :class:`DiarizeError`.

This module only needs pydantic, so the toolbox and the renderer can import it cheaply.
"""

import re
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, NamedTuple

from pydantic import Field, ValidationError, model_validator

from vibe.config import Backend, model_backend
from vibe.contract.common import Model
from vibe.modules.backend import replay
from vibe.modules.cache import ModuleError, NoAnalysis
from vibe.storage import Storage, VideoRef

if TYPE_CHECKING:
    from vibe.modules.transcribe import Transcript, Word

KIND = "speakers"
"""Cache folder for diarization results. Not a biometric kind: it holds turns, not voiceprints."""

_SPEAKER_ID = re.compile(r"S[1-9][0-9]*")


class DiarizeError(ModuleError):
    """Diarization can't run here (no model chosen yet), or a cached result isn't in this
    version's format."""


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


def diarize_video(storage: Storage, video: VideoRef, backend: Backend | None = None) -> Diarization:
    """The video's diarization: the cached one on any backend, else what ``backend`` can do.

    ``stub`` with nothing cached raises ``NoAnalysis`` (unknown, never "nobody talks").
    ``local`` / ``remote`` raise ``DiarizeError`` until a model is chosen (TODO(F-32)).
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
    raise DiarizeError(
        f"the {backend!r} backend can't diarize yet: no diarization model is chosen (F-32). "
        f"Use a cached result (cache/{video.sha256}/{KIND}/) with VIBE_BACKEND=stub."
    )
