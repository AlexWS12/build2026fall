"""Building blocks shared by ops, state and tracks: version, errors, time ranges, effects, ids."""

from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = 4
"""Newest version of the contract this code reads and writes. Bump it on any change that breaks a
reader or writer.

2 (D-035): the ``apply_look`` op kind and ``TimelineState.looks`` (F-65 phase 3). A version-1
log is still read; its header is rewritten as version 2 the first time storage writes to it.

3 (D-037): the ``set_background`` op kind and ``TimelineState.background`` (F-63). A log is only
written as version 3 once it holds a ``set_background`` (``BASE_VERSION`` otherwise), so older
code still opens every project that never used one.

4 (D-038): the ``remove`` effect (F-16): the target is erased and its place filled with the
background. A log is only written as version 4 once one of its ops uses it, like 3."""

BASE_VERSION = 2
"""What a log is written as when none of its ops needs a newer version (``ops.version_needed``)."""

READABLE_VERSIONS = (1, 2, 3, 4)
"""Op log versions this code reads. Version 1 is version 2 without ``apply_look``; version 2 is
version 3 without ``set_background``; version 3 is version 4 without the ``remove`` effect."""


class ContractError(ValueError):
    """An op log that breaks a contract rule (e.g. undoing a request that isn't the latest)."""


class Model(BaseModel):
    """Base for every contract model: immutable, and unknown fields are rejected, not ignored."""

    model_config = ConfigDict(extra="forbid", frozen=True)


def new_id(prefix: str) -> str:
    """A short random id like ``op_3f9a1c2e4b5d``. Order comes from the log, never from ids."""
    return f"{prefix}_{uuid4().hex[:12]}"


class TimeRange(Model):
    """A span of **source** time in seconds, start included, end excluded.

    ``end`` is ``None`` for "until the end of the video". Times always refer to the original
    video, so a cut never shifts other edits (docs/ARCHITECTURE.md, "The contract").
    """

    start: float = Field(ge=0, description="Seconds from the start of the source video.")
    end: float | None = Field(
        default=None, description="Seconds, excluded. Null means until the end of the video."
    )

    @model_validator(mode="after")
    def _end_after_start(self) -> "TimeRange":
        if self.end is not None and self.end <= self.start:
            raise ValueError(f"end ({self.end}) must be after start ({self.start})")
        return self


WHOLE_CLIP = TimeRange(start=0)

EffectType = Literal["blur", "pixelate", "box", "remove"]
"""How a visual target is hidden. ``box`` is a solid black box. ``remove`` (F-16, schema_version
4) erases the target: its place is filled with the background, from frames where it isn't there;
wherever that can't be done the renderer covers it instead (``render.remove``), so a removed
target is never shown. Explicit masks only: a standing rule can't remove."""

REMOVE_EFFECTS = frozenset({"remove"})
"""Effect types a log older than version 4 can't hold."""

AudioFilterType = Literal["denoise", "isolate_voice"]
"""``denoise`` turns down steady noise (hiss, hum, fans). ``isolate_voice`` keeps the voices and
turns down everything else, steady or not (taps, clicks, fans)."""

Source = Literal["agent", "user"]
"""Who wrote an op: the agent (from a chat request) or the user (a hand edit in the UI)."""


class ClipLength(Model):
    """One clip of a multi-clip project as the timeline needs it (F-62): an id and a length.

    The op log's header lists the clips a project starts with, in order; ``add_clip`` ops add
    more. What file a clip comes from is storage's business, not the contract's.
    """

    clip_id: str = Field(min_length=1)
    duration: float = Field(gt=0, description="Seconds it lasts in project time.")


HEX_COLOR = r"^#[0-9a-f]{6}$"
"""A colour as ``#rrggbb``, lowercase."""


class BackgroundEffect(Model):
    """What happens to the background (everything but the people) in a background edit (F-63).

    ``blur`` softens it, like a camera's portrait mode; ``color`` replaces it with one flat
    colour (black to black it out, green for a green screen). The renderer owns what each looks
    like. It is a look, not a privacy mask: the people it keeps stay as they are.
    """

    type: Literal["blur", "color"]
    strength: float | None = Field(
        default=None,
        ge=0,
        le=1,
        description="Blur only: 0 = lightest, 1 = strongest. Null = default.",
    )
    color: str | None = Field(
        default=None, pattern=HEX_COLOR, description='Color only: "#rrggbb", e.g. "#000000".'
    )

    @model_validator(mode="after")
    def _fields_match_type(self) -> "BackgroundEffect":
        if self.type == "color" and self.color is None:
            raise ValueError('a "color" background needs a color ("#rrggbb")')
        if self.type == "blur" and self.color is not None:
            raise ValueError('a "blur" background takes no color')
        if self.type == "color" and self.strength is not None:
            raise ValueError('a "color" background takes no strength')
        return self


class Effect(Model):
    """How to hide a visual target. The renderer owns what each setting looks like."""

    type: EffectType
    padding: float = Field(
        default=0.15, ge=0, le=1, description="Grow the box by this fraction of its size."
    )
    strength: float | None = Field(
        default=None, ge=0, le=1, description="0 = lightest, 1 = strongest. Null = default."
    )
