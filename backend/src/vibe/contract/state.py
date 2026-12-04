"""Derived state: what the renderer reads. Produced by ``fold(ops)``, never written by hand.

Every list of spans is sorted by start, and spans for the same key never overlap. Each span
keeps the ``op_id`` and ``request_id`` that produced it, so the UI can say where a mask came
from and undo the right request.
"""

from pydantic import Field, model_validator

from vibe.contract.common import (
    SCHEMA_VERSION,
    AudioFilterType,
    BackgroundEffect,
    Effect,
    Model,
    TimeRange,
)
from vibe.contract.ops import Rule


class Span(Model):
    start: float = Field(ge=0)
    end: float | None = Field(default=None, description="Null means until the end of the video.")
    op_id: str
    request_id: str

    @model_validator(mode="after")
    def _end_after_start(self) -> "Span":
        if self.end is not None and self.end <= self.start:
            raise ValueError(f"end ({self.end}) must be after start ({self.start})")
        return self

    def contains(self, t: float) -> bool:
        return self.start <= t and (self.end is None or t < self.end)


class MaskSpan(Span):
    effect: Effect


class MuteSpan(Span):
    speaker: str | None = Field(description="Null = all audio.")


class AudioFilterSpan(Span):
    filter: AudioFilterType
    strength: float | None = None


class LookSpan(Span):
    """Where one ``apply_look`` is in effect (F-65): the generated code to run and what it is."""

    code_sha256: str
    description: str


class BackgroundSpan(Span):
    """Where the background is changed (F-63, ``set_background``): everything except the
    detections labelled ``keep`` gets ``effect``."""

    keep: str
    effect: BackgroundEffect


class ClipSpan(Model):
    """Where one clip of a multi-clip project plays in project time (F-62), end excluded."""

    clip_id: str
    start: float = Field(ge=0)
    end: float = Field(gt=0)


class RuleSource(Model):
    """Which op and request added a standing rule, so the review queue and the UI can say where
    a rule's mask came from (F-51)."""

    op_id: str
    request_id: str


class TimelineState(Model):
    schema_version: int = SCHEMA_VERSION
    masks: dict[str, list[MaskSpan]] = Field(
        default_factory=dict, description="Per track id: when it's masked and how."
    )
    reviewed: dict[str, list[Span]] = Field(
        default_factory=dict,
        description=(
            "Per track id: the source-time spans a person confirmed (F-41 review queue). "
            "May cover time with no mask, so consumers intersect it with `masks`."
        ),
    )
    cuts: list[TimeRange] = Field(
        default_factory=list, description="Source time ranges removed from the output, merged."
    )
    mutes: list[MuteSpan] = Field(default_factory=list)
    audio_filters: list[AudioFilterSpan] = Field(default_factory=list)
    rules: list[Rule] = Field(default_factory=list, description="Active standing rules.")
    rule_provenance: dict[str, RuleSource] = Field(
        default_factory=dict,
        description="Per active rule id: the op and request that added it.",
    )
    looks: list[LookSpan] = Field(
        default_factory=list,
        description=(
            "Generated whole-frame looks (F-65, schema_version 2), in the order they run: log "
            "order, then by start. Each runs on the result of the ones before it."
        ),
    )
    background: list[BackgroundSpan] = Field(
        default_factory=list,
        description=(
            "Where the background (everything but the people) is changed (F-63, "
            "schema_version 3), sorted by start. Spans never overlap: later ops win."
        ),
    )
    clips: list[ClipSpan] = Field(
        default_factory=list,
        description=(
            "A multi-clip project's clips in their current order, in project time (F-62). "
            "Empty: the project is one video. Every time in this state is project time."
        ),
    )

    # --- Per-frame lookups (the per-frame renderer and live mode use these) ---------------

    def masks_at(self, t: float) -> dict[str, MaskSpan]:
        """Which tracks are masked at source time ``t``, and with what."""
        found = {}
        for track_id, spans in self.masks.items():
            for span in spans:
                if span.contains(t):
                    found[track_id] = span
                    break
        return found

    def mutes_at(self, t: float) -> list[MuteSpan]:
        """The mutes in effect at source time ``t``: the all-audio one and any per speaker."""
        return [span for span in self.mutes if span.contains(t)]

    def rules_at(self, t: float) -> list[Rule]:
        return [r for r in self.rules if r.time_range is None or _in_range(r.time_range, t)]

    def looks_at(self, t: float) -> list[LookSpan]:
        """The looks in effect at source time ``t``, in the order they run."""
        return [span for span in self.looks if span.contains(t)]

    def background_at(self, t: float) -> BackgroundSpan | None:
        """The background edit in effect at source time ``t``, if any."""
        return next((span for span in self.background if span.contains(t)), None)

    def is_cut(self, t: float) -> bool:
        return any(_in_range(c, t) for c in self.cuts)

    # --- Source time <-> output time ------------------------------------------------------

    def source_to_output(self, t: float) -> float:
        """Where source time ``t`` lands in the output. Inside a cut, it lands at the cut point."""
        removed = 0.0
        for cut in self.cuts:
            if cut.start >= t:
                break
            end = t if cut.end is None else min(cut.end, t)
            removed += end - cut.start
        return t - removed

    def output_to_source(self, t: float) -> float:
        """The source time shown at output time ``t``. At a cut point, the frame after the cut."""
        if t < 0:
            raise ValueError(f"output time must be >= 0, got {t}")
        source = t
        for cut in self.cuts:
            if cut.start > source:
                break
            if cut.end is None:
                raise ValueError(f"output time {t} is past the end of the output")
            source += cut.end - cut.start
        return source


def _in_range(r: TimeRange, t: float) -> bool:
    return r.start <= t and (r.end is None or t < r.end)
