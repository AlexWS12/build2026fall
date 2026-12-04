"""The shapes and arithmetic of a preview before apply (F-44). The routes are in ``projects``.

A preview is a dry run of a plan on the project's timeline: the ops it would write are folded
onto the current ones to give the state the player shows, and the saved video's length with
and without the cuts says what the edit does.
"""

from collections.abc import Sequence
from typing import Any

from pydantic import Field

from vibe.agent import StepReport
from vibe.contract import AddClip, MoveClip, Op, OpLog, RemoveClip, TimelineState, fold
from vibe.contract.common import Model, TimeRange


class PreviewSummary(Model):
    """What a proposed edit does to the video's length."""

    duration_before: float = Field(description="Seconds the export lasts now.")
    duration_after: float = Field(description="Seconds it would last if the edit is accepted.")
    removed: list[TimeRange] = Field(description="The cuts the edit would add, in source time.")


class LookPreview(Model):
    """A generated look waiting for a go-ahead (F-65): the browser's player can't draw it, so
    the server rendered the start of the video with it."""

    url: str = Field(description="Where to GET the preview MP4: the first seconds, silent.")
    description: str = Field(description="What the look is, in the user's words.")
    code_sha256: str = Field(description="The generated code it runs, kept with the project.")


class PreviewReply(Model):
    """A proposed edit waiting for accept or reject (``GET /api/projects/{id}/preview``)."""

    request_id: str
    text: str = Field(description="What the user asked.")
    reply: str = Field(description="What the edit would do, in plain words.")
    steps: list[StepReport]
    state: TimelineState = Field(description="The timeline as it would be if accepted.")
    preview: PreviewSummary
    problem: str | None = Field(
        default=None,
        description=(
            "Set when the edit no longer applies to the timeline as it is now: why. The state "
            "is then the current one, and the edit can only be discarded."
        ),
    )
    look: LookPreview | None = Field(
        default=None,
        description="Set when the edit is a generated look (F-65): its rendered preview.",
    )


def exported_seconds(state: TimelineState, duration: float) -> float:
    """How long the export is: the source without its cuts (cuts in a state never overlap)."""
    removed = sum(max(0.0, _ends(cut, duration) - cut.start) for cut in state.cuts)
    return max(0.0, duration - removed)


def comparable(ops: Sequence[Op]) -> list[dict[str, Any]]:
    """``ops`` as plain JSON without what changes from one run to the next (ids, times), so a
    second dry run can be checked against the one a person looked at."""
    return [op.model_dump(mode="json", exclude={"op_id", "created_at"}) for op in ops]


def candidate_state(log: OpLog, ops: Sequence[Op]) -> TimelineState:
    """The state a preview shows: the one after ``ops`` land on ``log``, without writing them.

    It is drawn over the video playing now, so a clip change (F-62) can't be shown as the state
    after it, which is in another order's time. A removed clip is shown as a cut over where it
    plays now: the player skips it and the summary counts it as removed. Any other clip change
    shows the timeline as it is, and the reply says what it does."""
    if not any(isinstance(op, AddClip | MoveClip | RemoveClip) for op in ops):
        return fold([*log.ops, *ops], log.clips)  # a multi-clip project's clips too
    now = log.state()
    removed = {op.clip_id for op in ops if isinstance(op, RemoveClip)}
    spans = [TimeRange(start=c.start, end=c.end) for c in now.clips if c.clip_id in removed]
    return now.model_copy(update={"cuts": _merged([*now.cuts, *spans])})


def _merged(ranges: Sequence[TimeRange]) -> list[TimeRange]:
    """``ranges`` in order, with those that overlap or touch made one, as cuts are kept."""
    merged: list[TimeRange] = []
    for r in sorted(ranges, key=lambda r: r.start):
        last = merged[-1] if merged else None
        if last is not None and (last.end is None or r.start <= last.end):
            end = None if last.end is None or r.end is None else max(last.end, r.end)
            merged[-1] = TimeRange(start=last.start, end=end)
        else:
            merged.append(r)
    return merged


def _ends(cut: TimeRange, duration: float) -> float:
    return duration if cut.end is None else min(cut.end, duration)


def new_footage(before: TimelineState, after: TimelineState, duration: float) -> list[TimeRange]:
    """The stretches ``after`` cuts that ``before`` didn't: a cut that grows an existing one
    reports only the added part, not the whole merged range."""
    covered = sorted((cut.start, _ends(cut, duration)) for cut in before.cuts)
    added: list[TimeRange] = []
    for cut in after.cuts:
        start, end = cut.start, _ends(cut, duration)
        for cut_start, cut_end in covered:
            if cut_end <= start or cut_start >= end:
                continue
            if cut_start > start:
                added.append(TimeRange(start=start, end=cut_start))
            start = max(start, cut_end)
        if start < end:
            added.append(TimeRange(start=start, end=end))
    return added


def summarise(before: TimelineState, after: TimelineState, duration: float) -> PreviewSummary:
    return PreviewSummary(
        duration_before=exported_seconds(before, duration),
        duration_after=exported_seconds(after, duration),
        removed=new_footage(before, after, duration),
    )
