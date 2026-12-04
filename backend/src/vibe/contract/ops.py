"""Ops: the edits the agent and the UI write to the append-only log.

One model per ``kind``. ``Op`` is the union of all of them, told apart by ``kind``, so a
malformed op (an unknown kind, a typo in a field, a bad effect) fails validation loudly.
"""

from collections.abc import Iterable
from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter, model_validator

from vibe.contract.common import (
    REMOVE_EFFECTS,
    AudioFilterType,
    BackgroundEffect,
    Effect,
    Model,
    Source,
    TimeRange,
    new_id,
)


class OpBase(Model):
    op_id: str = Field(default_factory=lambda: new_id("op"), description="Unique in the log.")
    request_id: str = Field(
        description="The chat message or UI action that caused this op. Undo works per request."
    )
    source: Source
    created_at: datetime | None = None


# --- Visual masks -------------------------------------------------------------------------


class AddMask(OpBase):
    """Hide targets with an effect over a time range (the whole clip if ``time_range`` is null).

    Where targets overlap an earlier mask, this op wins over its own range.
    """

    kind: Literal["add_mask"] = "add_mask"
    targets: list[str] = Field(min_length=1, description="Track ids from the analysis cache.")
    effect: Effect
    time_range: TimeRange | None = None


class RemoveMask(OpBase):
    """Unmask targets over a time range (the whole clip if null). No-op where not masked."""

    kind: Literal["remove_mask"] = "remove_mask"
    targets: list[str] = Field(min_length=1)
    time_range: TimeRange | None = None


class SetEffect(OpBase):
    """Change the effect where targets are already masked. Doesn't mask anything new."""

    kind: Literal["set_effect"] = "set_effect"
    targets: list[str] = Field(min_length=1)
    effect: Effect
    time_range: TimeRange | None = None


class ConfirmMask(OpBase):
    """A person checked that these targets are hidden correctly over this range (F-41).

    Takes a stretch off the review queue. It changes nothing in the render. A later ``add_mask``,
    ``remove_mask`` or ``set_effect`` on the same targets and range takes the confirmation
    back: a changed mask needs a new review. A combined fix in one request must write ``set_effect``
    before ``confirm_mask``.
    """

    kind: Literal["confirm_mask"] = "confirm_mask"
    targets: list[str] = Field(min_length=1, description="Track ids (detector or user tracks).")
    time_range: TimeRange


# --- Cuts ---------------------------------------------------------------------------------


class Cut(OpBase):
    """Remove a time range from the output. Overlapping cuts merge."""

    kind: Literal["cut"] = "cut"
    time_range: TimeRange


class Uncut(OpBase):
    """Bring back a time range that was cut. No-op where nothing was cut."""

    kind: Literal["uncut"] = "uncut"
    time_range: TimeRange


# --- Audio --------------------------------------------------------------------------------


class Mute(OpBase):
    """Silence a time range: all audio if ``speaker`` is null, else one speaker's voice."""

    kind: Literal["mute"] = "mute"
    speaker: str | None = Field(default=None, description="Speaker id from diarization.")
    time_range: TimeRange | None = None


class Unmute(OpBase):
    """Undo a mute over a time range, for the same ``speaker`` (null = the all-audio mute)."""

    kind: Literal["unmute"] = "unmute"
    speaker: str | None = None
    time_range: TimeRange | None = None


class AddAudioFilter(OpBase):
    """Apply an audio filter (e.g. denoise) over a time range (the whole clip if null)."""

    kind: Literal["add_audio_filter"] = "add_audio_filter"
    filter: AudioFilterType
    strength: float | None = Field(default=None, ge=0, le=1)
    time_range: TimeRange | None = None


class RemoveAudioFilter(OpBase):
    kind: Literal["remove_audio_filter"] = "remove_audio_filter"
    filter: AudioFilterType
    time_range: TimeRange | None = None


# --- Standing rules (live mode, also works offline) ---------------------------------------


class Rule(Model):
    """A standing rule, evaluated on every frame against whatever the detectors find.

    "Only I am visible" is ``category="person", except_identities=["id_me"]``. Fail closed:
    a detection whose identity is unknown or unsure is **not** excepted, so it gets masked.
    """

    rule_id: str = Field(default_factory=lambda: new_id("rule"))
    category: str = Field(description='Detector label to mask, e.g. "person", "face".')
    except_identities: list[str] = Field(
        default_factory=list, description="Enrolled identity ids that stay visible."
    )
    effect: Effect
    time_range: TimeRange | None = None

    @model_validator(mode="after")
    def _no_remove(self) -> "Rule":
        # F-16: removing fills a target's place from frames where it isn't there, worked out
        # ahead of time for the tracks a timeline names; a rule matches whatever the detectors
        # find frame by frame (and live), so there's nothing to work it out from.
        if self.effect.type in REMOVE_EFFECTS:
            raise ValueError(
                "a standing rule can't remove what it finds; use blur, pixelate or box"
            )
        return self


class AddRule(OpBase):
    kind: Literal["add_rule"] = "add_rule"
    rule: Rule


class RemoveRule(OpBase):
    kind: Literal["remove_rule"] = "remove_rule"
    rule_id: str


# --- Clips (F-62 phase 2): a multi-clip project's clips, in order ---------------------------


class AddClip(OpBase):
    """Put a clip into the project at ``index`` (the end if null).

    Project time is the clips played in order, so every clip after ``index`` moves later by
    ``duration``; fold shifts earlier edits with their clips (docs/ARCHITECTURE.md, D-032).
    """

    kind: Literal["add_clip"] = "add_clip"
    clip_id: str = Field(min_length=1, description="Unique among the project's clips.")
    duration: float = Field(gt=0, description="Seconds it lasts in project time.")
    index: int | None = Field(default=None, ge=0, description="Position from 0. Null: last.")


class MoveClip(OpBase):
    """Move a clip to ``index`` in the order. Edits on it move with it."""

    kind: Literal["move_clip"] = "move_clip"
    clip_id: str
    index: int = Field(ge=0, description="Its position from 0 once moved.")


class RemoveClip(OpBase):
    """Take a clip out of the project, with every edit on it. A project keeps one clip at
    least. Undo brings it back with its edits."""

    kind: Literal["remove_clip"] = "remove_clip"
    clip_id: str


# --- Looks (F-65 phase 3, schema_version 2): generated whole-frame code ---------------------

CODE_SHA256 = r"^[0-9a-f]{64}$"


class ApplyLook(OpBase):
    """Change how every frame looks over a time range (the whole video if null) with generated
    code (F-65): the checked ``edit_frame`` kept in the project's ``generated/<code_sha256>.py``.

    Looks stack in log order: a later look runs on the result of an earlier one. Masks are drawn
    before and after every look, so a look can neither move a target's pixels out of its mask nor
    paint over one. Taken back only by undo. Needs ``schema_version`` 2.
    """

    kind: Literal["apply_look"] = "apply_look"
    code_sha256: str = Field(
        pattern=CODE_SHA256, description="sha256 of the checked source in the project's generated/."
    )
    description: str = Field(
        min_length=1, max_length=500, description="What the look is, in the user's words."
    )
    time_range: TimeRange | None = None


V2_KINDS = frozenset({"apply_look"})
"""Op kinds a version-1 log can't hold."""


# --- Background (F-63, schema_version 3): everything but the people --------------------------


class SetBackground(OpBase):
    """Change the background over a time range (the whole video if null): everything in the
    frame except the detections labelled ``keep`` (the people), which stay exactly as they are.

    ``effect`` null restores the original background over the range. Like masks, later ops win
    over their own range, and a range moves with its clip. Needs ``schema_version`` 3.
    """

    kind: Literal["set_background"] = "set_background"
    keep: str = Field(
        default="person",
        min_length=1,
        description='Detector label whose detections stay as they are, e.g. "person".',
    )
    effect: BackgroundEffect | None = Field(
        default=None, description="What the background becomes. Null: the original background."
    )
    time_range: TimeRange | None = None


V3_KINDS = frozenset({"set_background"})
"""Op kinds a version-1 or version-2 log can't hold."""


def version_needed(kinds: Iterable[str]) -> int:
    """The lowest ``schema_version`` a log holding ops of these kinds can be. Kinds only: an
    op's fields can need a newer one too (``op_version``)."""
    kinds = set(kinds)
    if kinds & V3_KINDS:
        return 3
    if kinds & V2_KINDS:
        return 2
    return 1


def op_version(op: "Op") -> int:
    """The lowest ``schema_version`` that can hold ``op``: its kind's (``version_needed``), or 4
    for a mask or effect change with the ``remove`` effect (F-16, D-038)."""
    effect = getattr(op, "effect", None)
    if isinstance(effect, Effect) and effect.type in REMOVE_EFFECTS:
        return 4
    return version_needed([op.kind])


def ops_version_needed(ops: Iterable["Op"]) -> int:
    """The lowest ``schema_version`` a log holding ``ops`` can be (1 for none)."""
    return max((op_version(op) for op in ops), default=1)


def needs_newer(op: "Op") -> str:
    """What makes ``op`` need its version, for an error: its kind, or ``add_mask (remove)``."""
    if op_version(op) > version_needed([op.kind]):
        return f"{op.kind} ({op.effect.type})"  # type: ignore[union-attr]
    return op.kind


# --- History ------------------------------------------------------------------------------


class Undo(OpBase):
    """Undo every op of ``undo_request_id``, which must be the latest request still in effect."""

    kind: Literal["undo"] = "undo"
    undo_request_id: str


class Redo(OpBase):
    """Redo the most recently undone request. Any new edit after an undo clears redo."""

    kind: Literal["redo"] = "redo"
    redo_request_id: str


EditOp = (
    AddMask
    | RemoveMask
    | SetEffect
    | ConfirmMask
    | Cut
    | Uncut
    | Mute
    | Unmute
    | AddAudioFilter
    | RemoveAudioFilter
    | AddRule
    | RemoveRule
    | AddClip
    | MoveClip
    | RemoveClip
    | ApplyLook
    | SetBackground
)
"""Ops that change the timeline. Undo and redo act on these, a whole request at a time."""

HistoryOp = Undo | Redo

Op = Annotated[EditOp | HistoryOp, Field(discriminator="kind")]

OP_ADAPTER: TypeAdapter[Op] = TypeAdapter(Op)
"""Validate or serialize one op of any kind: ``OP_ADAPTER.validate_json(line)``."""
