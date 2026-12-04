"""What a tool call runs against: who asked, the timeline to write to, and the video's facts."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

from vibe.contract import History, Op, TimelineState, Track
from vibe.contract.common import Source

if TYPE_CHECKING:
    # Type checkers only: importing the module loads media code (av, numpy), and planning
    # shouldn't need that.
    from vibe.modules.diarize import Diarization
    from vibe.modules.transcribe import Transcript


class OpSink(Protocol):
    """Where edit tools write. ``contract.OpLog`` (in memory) and ``storage.Project`` (on disk)
    both fit: ``append`` validates the op against the whole log and raises before writing.
    ``append_many`` does the same for several ops as one unit, so a request that writes more
    than one op (``keep_range``) lands whole or not at all. ``state`` is the folded timeline,
    for tools that check what's there first (``unmute``, ``keep_range``). ``history`` says which
    requests are in effect, for ``undo`` and ``redo``."""

    def append(self, op: Op) -> Op: ...

    def append_many(self, ops: Sequence[Op]) -> list[Op]: ...

    def state(self) -> TimelineState: ...

    def history(self) -> History: ...


Verdict = Literal["yes", "no", "unsure"]
"""Whether a track matches a description. ``unsure`` is an answer: privacy edits mask it."""


class DescriberError(Exception):
    """A describer couldn't look (no judge, unreadable video, bad cache). The tool turns it into a
    ``ToolError``: "unknown" never becomes "nobody matches". Defined here so the toolbox needs no
    media or model code."""


class Describer(Protocol):
    """Looks at the video so a tool doesn't have to: does each track match ``description``
    ("in red", "wearing a hat", "in grey with a bag")? ``scene`` is every track of the video,
    for descriptions about other things ("with a bag").
    ``vibe.modules.vision.describe.VideoDescriber`` fits. Returns a verdict per track id and
    raises :class:`DescriberError` if it can't look."""

    def ask(
        self,
        tracks: Sequence[Track],
        description: str,
        scene: Sequence[Track] | None = None,
    ) -> Mapping[str, Verdict]: ...


class IdentityError(Exception):
    """An identity matcher couldn't check who is who (no enrolled face, a template from another
    embedder, missing weights, an unreadable video). The tool turns it into a ``ToolError``:
    "couldn't tell" never becomes "nobody is you". The message is for the user and names no
    files. Defined here so the toolbox needs no media or model code."""


class IdentityMatcher(Protocol):
    """Checks tracks against an enrolled face (F-52 outside live mode), so a tool doesn't have
    to: is each track the enrolled person ``identity`` (``id_me``)? ``scene`` is every track of
    the video, so a person track can take the verdict of the face in their head area. Returns a
    verdict per track id (``yes``: surely them; ``no``: surely someone else; ``unsure``) and
    raises :class:`IdentityError` if it can't check at all.
    ``vibe.modules.identity.offline.VideoIdentity`` fits."""

    def match(
        self, tracks: Sequence[Track], identity: str, scene: Sequence[Track]
    ) -> Mapping[str, Verdict]: ...


class TopicJudgeError(Exception):
    """A topic judge couldn't answer (no server, a reply it can't read, a topic with no words to
    look for). The tool turns it into a ``ToolError``: "couldn't tell" never becomes "not about
    it". Defined here so the toolbox needs no model code."""


class TopicJudge(Protocol):
    """Reads transcript passages so a tool doesn't have to: is each one about ``topic`` ("the
    weather", "her new job")? Returns one verdict per passage, in order, and raises
    :class:`TopicJudgeError` if it can't. ``vibe.modules.topics`` has the judges."""

    def judge(self, passages: Sequence[str], topic: str) -> Sequence[Verdict]: ...


class LoudnessError(Exception):
    """The video's sound couldn't be measured (no audio track, an unreadable file). The tool
    turns it into a ``ToolError``, so "couldn't listen" never becomes "it's all silence"."""


class Loudness(Protocol):
    """How loud the video is over time, so ``find_silences`` needs no media code: ``hop`` seconds
    per value, and one level in dBFS per hop from time 0 (``-inf`` is digital silence). Measured
    when first asked for, so a request that never needs it never decodes audio.
    ``vibe.video.loudness.ProjectLoudness`` fits. Raises :class:`LoudnessError` if it can't."""

    def levels(self) -> tuple[float, Sequence[float]]: ...


@dataclass(frozen=True)
class ToolContext:
    request_id: str
    """The chat message or UI action; every op it causes shares it, so undo works per request."""
    source: Source
    log: OpSink | None = None
    """The timeline edit tools write to. Query tools don't need one."""
    duration: float | None = None
    """Video length in seconds, for ``resolve_time`` and ``keep_range``."""
    clips: Sequence[tuple[float, float]] | None = None
    """A multi-clip project's clips (F-62), ``(start, end)`` in the same time as ``duration``,
    for ``resolve_time``'s "the second clip". ``None``: the video is one clip."""
    clip_ids: Sequence[str] | None = None
    """The same clips' ids, in the same order, as they were when the request was made, for
    ``move_clip`` and ``remove_clip``: "clip 2" stays the clip the user called clip 2 for every
    call of the request, even after an earlier call moved it ("swap clips 1 and 3" is two
    moves). ``None``: read the order from ``log`` instead (a single call, e.g. the CLI)."""
    tracks: Sequence[Track] | None = None
    """Tracks from the analysis cache (stub: given by the caller; real: F-08 / F-10). ``None``
    means the video hasn't been analysed; ``[]`` means it was and nothing was found."""
    transcript: "Transcript | None" = None
    """The video's transcript (F-31), for ``find_speech``. ``None``: never transcribed."""
    diarization: "Diarization | None" = None
    """Who spoke when (F-32), for muting one speaker. ``None``: never diarized, so a speaker
    mute is refused rather than guessed."""
    describer: Describer | None = None
    """Answers ``find_by_description`` (F-13). ``None`` means nothing here can look at the
    video, so a description request fails instead of guessing."""
    topics: TopicJudge | None = None
    """Answers ``find_topic`` (F-21). ``None`` means nothing here can read for topics, so a
    topic request fails instead of guessing."""
    selection: Sequence[Track] | None = None
    """What the user pointed at with this request (F-66), for ``selected_targets``: a clicked or
    matched track, or a box followed just now. Kept as tracks, not ids, so ``add_mask`` knows
    them even on a video never analysed (``tracks`` is then ``None``). ``None`` means nothing was
    pointed at, so "blur this" fails instead of guessing."""
    identity: IdentityMatcher | None = None
    """Answers ``tracks_not_matching_identity`` ("blur everyone except me", F-52). ``None``
    means nothing here can check faces against an enrolled one, so that request fails instead
    of guessing."""
    loudness: Loudness | None = None
    """The video's sound level over time, for ``find_silences`` ("cut the silences"). ``None``
    means nothing here can listen to the video, so that request fails instead of guessing."""
