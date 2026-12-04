"""Plan executor: runs a plan's tool calls and writes what they produce to the timeline.

All or nothing. The whole plan first runs against a copy of the op log in memory. Only if every
step succeeds are the new ops written to the real timeline, in one batch, so a request's ops
are contiguous and a failing step never leaves half a request behind. A step the toolbox
refuses (``ToolError``) is a normal outcome, reported with the step and the reason; anything
else is a bug or a broken file and propagates.

No HTTP here: the API calls ``execute_request``, tests call ``execute_plan`` with an ``OpLog``.
"""

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import Field, ValidationError

from vibe.agent.plan import Plan, as_ref
from vibe.agent.planner import PlanError
from vibe.agent.validate import validate_plan
from vibe.contract import Op, OpLog, TimelineState, Track
from vibe.contract.common import Model, Source
from vibe.storage import Project, Storage
from vibe.toolbox import (
    TOOLS,
    Describer,
    IdentityMatcher,
    Loudness,
    Returns,
    ToolContext,
    ToolError,
    ToolSpec,
    TopicJudge,
    call_tool,
    with_selection,
)

if TYPE_CHECKING:
    # Type checkers only: planning and running a plan need no media or model code (a toolbox
    # test checks that importing vibe.agent loads none). ``execute_request`` imports what it
    # needs to read a stored video when it's called.
    from vibe.modules.diarize import Diarization
    from vibe.modules.transcribe import Transcript

logger = logging.getLogger(__name__)

UNREADABLE_ANALYSIS = (
    "this video's analysis can't be used: it's unreadable, or several are cached and none is "
    "marked as the default. I can't tell where anything is, so nothing was hidden"
)
"""Why a step that needs tracks failed when the cache has something but it can't be trusted.
Fixed text: the cache's own errors name files on the server."""


class StepReport(Model):
    """One tool call as it ran."""

    step_id: str
    tool: str
    args: dict[str, Any] = Field(description="The arguments, with every $ref filled in.")
    result: dict[str, Any] | None = Field(
        default=None, description="What the tool returned, as compact JSON. Null if it failed."
    )
    ok: bool


class Execution(Model):
    """What running a plan did. ``ok`` means every step ran and ``ops`` are in the timeline
    (or, for a dry run, would be); otherwise nothing was written, and ``failed_step`` and
    ``error`` say why."""

    request_id: str
    ok: bool
    steps: tuple[StepReport, ...] = Field(
        description="The steps that ran, in order, up to and including one that failed."
    )
    ops: tuple[Op, ...] = Field(default=(), description="The ops written, in log order.")
    failed_step: str | None = None
    error: str | None = Field(default=None, description="The toolbox's reason, for the user.")


class Timeline(Protocol):
    """A timeline the executor can copy and then write to. ``storage.Project`` fits."""

    def log(self) -> OpLog: ...

    def append_many(self, ops: Sequence[Op]) -> list[Op]: ...


def _scratch(timeline: Timeline | OpLog) -> OpLog:
    """A copy of the timeline's op log in memory, for the dry run."""
    if isinstance(timeline, OpLog):
        return OpLog(timeline.ops, clips=timeline.clips)
    return timeline.log()


def _ref_value(returns: Returns, result: Model) -> Any:
    """What a ``$ref`` to a step becomes: the part of its result the registry says it returns,
    as JSON, so resolved arguments can be reported and stored as they were passed."""
    if returns == "track_ids":
        return list(result.track_ids)  # type: ignore[attr-defined]
    if returns == "time_range":
        return result.time_range.model_dump(exclude_none=True)  # type: ignore[attr-defined]
    if returns == "time_ranges":
        return [r.model_dump(exclude_none=True) for r in result.time_ranges]  # type: ignore[attr-defined]
    raise PlanError(f"a step that returns {returns!r} can't be the target of a $ref")


SCREEN_TIME_TOOLS = frozenset({"resolve_time"})
"""Tools whose time ranges are in on-screen time when a chat request runs ("the first 5
seconds" of what the user sees, cuts already taken out). ``find_speech`` and ``find_topic``
aren't: they read the transcript, in source time."""

RANGE_ARGS = frozenset({"time_range", "time_ranges"})
"""Arguments that hold a time range, or a list of them (``cut_ranges`` and ``mute_ranges``, from
``find_on_screen`` or ``find_topic``)."""


@dataclass(frozen=True)
class ScreenTime:
    """On-screen (output) time for a chat request: the timeline as it was before the request.

    The contract keeps every op in source time, so a cut never shifts other edits. What a user
    types is what they see, with earlier cuts gone (docs/ARCHITECTURE.md, "The contract"): "mute
    the first 5 seconds" after trimming to 0:03-0:09 means source 0:03-0:08."""

    state: TimelineState
    source_end: float | None
    """Seconds of source video, or None when it isn't known."""

    @property
    def output_end(self) -> float | None:
        return None if self.source_end is None else self.state.source_to_output(self.source_end)

    def to_source(self, time_range: Mapping[str, Any]) -> dict[str, Any]:
        """``time_range`` from on-screen to source time. An end at or past the end of the output
        means "until the end". A start past it stays past the end of the source by as much, so
        the tool refuses it as it would any time past the end."""
        start, end = time_range["start"], time_range.get("end")
        return {"start": self._start(start), "end": None if end is None else self._end(end)}

    def to_screen(self, time_range: Mapping[str, Any]) -> dict[str, Any]:
        """A source-time range (what ``find_speech`` returns) as the user sees it, for replies."""
        start, end = time_range["start"], time_range.get("end")
        out_end = None if end is None else self.state.source_to_output(end)
        return {"start": self.state.source_to_output(start), "end": out_end}

    def clips_on_screen(
        self, clips: Sequence[tuple[float, float]] | None
    ) -> list[tuple[float, float]] | None:
        """The clips (F-62) as the user sees them: a clip cut away entirely is empty."""
        if not clips:
            return None
        to = self.state.source_to_output
        return [(to(start), to(end)) for start, end in clips]

    def _past_end(self, t: float) -> float | None:
        """How far ``t`` is past the end of the output, or None if it's before the end."""
        out = self.output_end
        return None if out is None or t < out - 1e-6 else t - out

    def _start(self, t: float) -> float:
        past = self._past_end(t)
        if past is not None and self.source_end is not None:
            return self.source_end + past
        return self.state.output_to_source(max(0.0, t))

    def _end(self, t: float) -> float | None:
        return None if self._past_end(t) is not None else self.state.output_to_source(max(0.0, t))


def _is_range(value: object) -> bool:
    return isinstance(value, Mapping) and "start" in value


def _is_range_arg(value: object) -> bool:
    """A time range, or a non-empty list of them."""
    return _is_range(value) or (
        isinstance(value, list) and bool(value) and all(_is_range(r) for r in value)
    )


def _each(value: Any, convert: Callable[[Mapping[str, Any]], dict[str, Any]]) -> Any:
    """``convert`` applied to a time range, or to each range of a list of them."""
    return [convert(r) for r in value] if isinstance(value, list) else convert(value)


def execute_plan(
    plan: Plan,
    timeline: Timeline | OpLog,
    *,
    request_id: str,
    source: Source = "agent",
    duration: float | None = None,
    clips: Sequence[tuple[float, float]] | None = None,
    clip_ids: Sequence[str] | None = None,
    tracks: Sequence[Track] | None = None,
    transcript: "Transcript | None" = None,
    diarization: "Diarization | None" = None,
    describer: Describer | None = None,
    topics: TopicJudge | None = None,
    loudness: Loudness | None = None,
    identity: IdentityMatcher | None = None,
    registry: Mapping[str, ToolSpec] = TOOLS,
    screen_time: bool | None = None,
    commit: bool = True,
    selection: Sequence[Track] | None = None,
) -> Execution:
    """Run ``plan`` and write its ops to ``timeline``, all of them or none.

    With ``commit=False`` it only runs the dry run: the result says what the ops would be
    (``ops``) and nothing is written, so a person can look first (F-44).

    Every op carries ``request_id`` and ``source``. ``duration`` and ``tracks`` are what the
    tools know about the video (``ToolContext``): ``tracks=None`` means it was never analysed,
    so a step that looks for targets fails and nothing gets masked by guesswork. ``describer``
    looks at the video for ``find_by_description`` (F-13); without one that step fails too.
    ``diarization`` is who spoke when (F-32); without one a speaker mute fails.
    ``topics`` reads the transcript for ``find_topic`` (F-21), the same way, and ``loudness``
    hears the video for ``find_silences`` (F-23). ``identity`` checks tracks against an
    enrolled face for ``tracks_not_matching_identity`` (F-52). ``selection`` is the
    tracks the user pointed at (F-66): with it, ``selected_targets`` joins ``registry``.
    ``clip_ids``: the clip order "clip 2" is counted in (``move_clip``, ``remove_clip``); by
    default the timeline's order before the plan runs, so every call counts the same clips.

    ``screen_time`` (default: for the agent's requests, not for hand edits): the plan's time
    ranges are what the user sees, earlier cuts taken out. They're turned into source time
    before a tool writes anything (``ScreenTime``); the step reports keep the user's times.

    Raises ``PlanError`` for a plan the registry rejects (the planner validates before this, so
    that's a bug), and whatever the timeline raises when it can't be read or written.
    """
    if selection is not None:
        registry = with_selection(registry)
    errors = validate_plan(plan, registry)
    if errors:
        raise PlanError(f"can't run an invalid plan: {'; '.join(errors)}")

    scratch = _scratch(timeline)
    before = len(scratch)
    start = scratch.state()
    if clip_ids is None:
        clip_ids = [c.clip_id for c in start.clips] or None
    ctx = ToolContext(
        request_id=request_id,
        source=source,
        log=scratch,
        duration=duration,
        clips=clips,
        clip_ids=clip_ids,
        tracks=tracks,
        transcript=transcript,
        diarization=diarization,
        describer=describer,
        topics=topics,
        selection=selection,
        loudness=loudness,
        identity=identity,
    )
    screen = (
        ScreenTime(start, duration)
        if (source == "agent" if screen_time is None else screen_time)
        else None
    )
    on_screen_steps: set[str] = set()
    steps: list[StepReport] = []
    values: dict[str, Any] = {}
    for call in plan.calls:
        args = {
            name: values[target] if (target := as_ref(value)) is not None else value
            for name, value in call.args.items()
        }
        tool_args, tool_ctx = args, ctx
        if screen is not None:
            # Ranges the user (or a time phrase) gave go to the tool in source time.
            tool_args = {
                name: _each(args[name], screen.to_source)
                if name in RANGE_ARGS
                and _is_range_arg(args[name])
                and ((target := as_ref(raw)) is None or target in on_screen_steps)
                else args[name]
                for name, raw in call.args.items()
            }
            if call.tool in SCREEN_TIME_TOOLS:
                tool_ctx = replace(
                    ctx, duration=screen.output_end, clips=screen.clips_on_screen(clips)
                )
                on_screen_steps.add(call.step_id)
            # Reports (and so the chat's reply) speak on-screen time too: a range another step
            # found in source time ("where he says X") is shown as the user sees it.
            args = {
                name: _each(args[name], screen.to_screen)
                if name in RANGE_ARGS
                and _is_range_arg(args[name])
                and (target := as_ref(raw)) is not None
                and target not in on_screen_steps
                else args[name]
                for name, raw in call.args.items()
            }
        try:
            result = call_tool(call.tool, tool_args, tool_ctx, registry)
        except ToolError as exc:
            steps.append(StepReport(step_id=call.step_id, tool=call.tool, args=args, ok=False))
            return Execution(
                request_id=request_id,
                ok=False,
                steps=tuple(steps),
                failed_step=call.step_id,
                error=str(exc),
            )
        returns = registry[call.tool].returns
        if returns != "none":
            values[call.step_id] = _ref_value(returns, result)
        steps.append(
            StepReport(
                step_id=call.step_id,
                tool=call.tool,
                args=args,
                result=result.model_dump(mode="json", exclude_none=True),
                ok=True,
            )
        )

    new_ops = scratch.ops[before:]
    if new_ops and commit:  # one batch: the request's ops land together, right after each other
        timeline.append_many(new_ops)
    return Execution(request_id=request_id, ok=True, steps=tuple(steps), ops=new_ops)


def execute_request(
    storage: Storage,
    project: Project,
    plan: Plan,
    request_id: str,
    source: Source = "agent",
    commit: bool = True,
    selection: Sequence[str] | None = None,
    registry: Mapping[str, ToolSpec] = TOOLS,
) -> Execution:
    """Run a chat request's plan on a project, with what's known about its video.

    ``registry``: the tools the plan may call (``TOOLS``; a generated look's preview passes
    ``LOOK_TOOLS``, F-65).

    The duration comes from probing the stored video. The tracks are the video's cached
    analysis plus the project's hand-drawn ones, or ``None`` if it was never analysed, so
    masking fails closed. The transcript is the cached one (F-31), or ``None`` if the video was
    never transcribed, so ``find_speech`` says to transcribe first. The diarization is the
    video's one cached result (F-32), or ``None``, so a speaker mute is refused. An analysis
    that's there but can't be used counts as none, and a step that needed it says so.
    """
    from vibe.modules import ModuleError
    from vibe.modules.diarize import project_diarization
    from vibe.modules.identity.offline import project_identity
    from vibe.modules.loudness import ProjectLoudness
    from vibe.modules.transcribe import project_transcript
    from vibe.modules.vision import CacheError, project_describer, project_tracks
    from vibe.settings import judge_for, topic_judge_for
    from vibe.video import probe

    state = project.state()
    # A multi-clip project's length is its clips' (F-62 phase 2): the timeline knows it, and
    # probing would mean joining the clips in their current order first.
    if state.clips:
        duration = state.clips[-1].end
    else:
        duration = probe(storage.video_path(project.info.video)).duration
    unusable = False
    try:
        tracks = project_tracks(storage, project)
    except (CacheError, ValidationError) as exc:
        logger.warning("tracks for project %s can't be used: %s", project.id, exc)
        tracks, unusable = None, True
    pointed = None if selection is None else _pointed(project, tracks, selection)

    try:
        transcript = project_transcript(storage, project, state=state)
    except ModuleError as exc:  # a corrupt cache file: the log names it, the tool asks to redo
        logger.warning("transcript for project %s can't be used: %s", project.id, exc)
        transcript = None

    try:
        diarization = project_diarization(storage, project, state)
    except ModuleError as exc:  # corrupt, or several cached (one per video): mute by time only
        logger.warning("diarization for project %s can't be used: %s", project.id, exc)
        diarization = None

    done = execute_plan(
        plan,
        project,
        request_id=request_id,
        source=source,
        commit=commit,
        duration=duration,
        clips=[(c.start, c.end) for c in state.clips] or None,
        clip_ids=[c.clip_id for c in state.clips] or None,
        tracks=tracks,
        transcript=transcript,
        diarization=diarization,
        # Built lazily: on a backend with no description judge yet, only a request that
        # describes someone ("the person in red") fails, and says why.
        # The judge Settings chose, under the project's cloud opt-in (D-017).
        describer=project_describer(storage, project, make=lambda: judge_for(storage, project)),
        # The planner model chosen in Settings, under the cloud opt-in, else VIBE_BACKEND's judge
        # (D-031); building it contacts no server.
        topics=topic_judge_for(storage, project),
        selection=pointed,
        registry=registry,
        # Measured only if find_silences asks ("cut the silences"), then cached per video.
        loudness=ProjectLoudness(storage, project, state),
        # "Everyone except me" (F-52): faces checked on this machine against the enrolled one,
        # only if a request asks; verdicts cached in the local identity folder (D-017).
        identity=project_identity(storage, project),
    )
    if not done.ok and unusable:
        failed = done.steps[-1].tool
        # Only steps that read the tracks: find_topic also returns time ranges, from the transcript.
        spec = TOOLS.get(failed)  # selected_targets isn't in TOOLS, and reads no analysis
        if (spec is not None and spec.returns == "track_ids") or failed == "find_on_screen":
            return done.model_copy(update={"error": UNREADABLE_ANALYSIS})
    return done


def _pointed(project: Project, tracks: Sequence[Track] | None, ids: Sequence[str]) -> list[Track]:
    """The tracks behind the ids the user pointed at (F-66): from the analysis, or hand-drawn
    (a box followed on a video never analysed has no analysis to be in). An id that's gone (a
    preview accepted after a re-analysis) is dropped, so ``selected_targets`` refuses rather
    than masking something else."""
    by_id = {t.track_id: t for t in (*(tracks or ()), *project.user_tracks())}
    return [by_id[i] for i in ids if i in by_id]
