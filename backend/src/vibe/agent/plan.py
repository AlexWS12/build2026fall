"""What the planner returns: a plan of tool calls, or a question for the user.

A plan is JSON-friendly on purpose: the LLM planner (after R-1) writes the same shape. An
argument whose value is ``{"$ref": "s1"}`` means "the result of step s1", e.g. the track ids
``find_objects`` found. Refs are only allowed as whole argument values.
"""

from collections.abc import Iterable
from typing import Any

from pydantic import Field

from vibe.contract.common import Model

REF_KEY = "$ref"


class ToolCall(Model):
    step_id: str = Field(min_length=1, description='Unique in the plan, e.g. "s1".')
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)


class Plan(Model):
    calls: tuple[ToolCall, ...]


class Clarify(Model):
    """Ask the user instead of guessing (docs/ARCHITECTURE.md, "Agent / planner")."""

    question: str = Field(description="Shown to the user.")
    reason: str = Field(description="Why the planner asked, for logs and the benchmark.")


PlannerResult = Plan | Clarify


def ref(step_id: str) -> dict[str, str]:
    return {REF_KEY: step_id}


def as_ref(value: Any) -> str | None:
    """The step id if ``value`` is a ``{"$ref": ...}``, else None."""
    if isinstance(value, dict) and value.keys() == {REF_KEY} and isinstance(value[REF_KEY], str):
        return value[REF_KEY]
    return None


TOO_MANY_KEEPS = (
    "more than one keep_range call: each keeps only its own range, so only their overlap "
    "would be left"
)


def too_many_keeps(calls: Iterable[ToolCall]) -> bool:
    """A plan may keep one range at most: each keep cuts what the other keeps.

    Shared by the template parser (which declines such a request) and ``validate_plan`` (which
    refuses such a plan), so the two can't drift apart.
    """
    return sum(call.tool == "keep_range" for call in calls) > 1


HISTORY_TOOLS = frozenset({"undo", "redo"})

HISTORY_NOT_ALONE = (
    "undo or redo next to another call: they act on whole earlier requests, so each is a "
    "request of its own"
)


def mixes_history(calls: Iterable[ToolCall]) -> bool:
    """An undo or redo must be a plan's only call. With other edits in the same request,
    undoing that request later would take back its edits but not its undo.

    Shared by the template parser and ``validate_plan``, like ``too_many_keeps``.
    """
    calls = list(calls)
    return len(calls) > 1 and any(call.tool in HISTORY_TOOLS for call in calls)


CLIP_TOOLS = frozenset({"move_clip", "remove_clip"})
"""Tools that change a multi-clip project's clips (F-62)."""

CLIPS_NOT_MIXED = (
    "move_clip or remove_clip next to another call: a clip change moves every time after it, "
    "so the other edit's times would be read in the old order. Each is a request of its own"
)


def mixes_clips(calls: Iterable[ToolCall]) -> bool:
    """A plan that moves or removes clips must do only that (any number of clip calls: "swap
    clips 1 and 3" is two moves). Every time phrase and range in a request is read against the
    clips as they were before it, so "move clip 2 first and mute the first 5 seconds" would
    mute what used to be first. Shared by the template parser and ``validate_plan``."""
    calls = list(calls)
    clip = [call.tool in CLIP_TOOLS for call in calls]
    return any(clip) and not all(clip)
