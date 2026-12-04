"""Generated looks (F-65, off by default): a whole-frame look written as code.

Kept apart from ``TOOLS`` on purpose, like ``HAND_TOOLS``: the planner LLM never sees these, so
turning generated tools on or off doesn't change what the LLM is offered.

- ``apply_generated(request)`` is what the planner's fallback writes (``vibe.agent.looks``), and
  only when ``VIBE_CODEGEN`` is on. It is a request for code, not an edit: the API has the code
  written, checked, kept by hash and previewed, and then proposes ``apply_look`` with that hash
  (F-44: nothing is written until a person applies it). Run through the executor, it refuses.
- ``apply_look(code_sha256, description, time_range)`` writes the ``apply_look`` op (contract
  schema_version 2, D-035). The API calls it when a person applies a look's preview, so the op
  goes through the same toolbox, scratch-log checks and undo as every other edit. It doesn't
  read the code: the API checks it exists and passes ``check()`` before proposing and accepting,
  and export loads it again (``codegen.store.load``) and fails if it can't.
"""

from collections.abc import Mapping
from types import MappingProxyType

from pydantic import Field

from vibe.contract import ApplyLook, TimeRange
from vibe.contract.common import Model
from vibe.contract.ops import CODE_SHA256
from vibe.toolbox.context import ToolContext
from vibe.toolbox.spec import ToolError, ToolSpec
from vibe.toolbox.tools import EditResult, _write

APPLY_GENERATED = "apply_generated"
APPLY_LOOK = "apply_look"

NOT_AN_EDIT = (
    "a generated look has to be written, checked and previewed first; applying the preview "
    "writes it (apply_look)"
)


class ApplyGeneratedArgs(Model):
    request: str = Field(
        min_length=1,
        max_length=500,
        description="The user's words for the look, e.g. 'make it look like old film'.",
    )


def apply_generated(args: ApplyGeneratedArgs, ctx: ToolContext) -> EditResult:
    """Always refused: the code has to exist and be previewed before anything is written."""
    raise ToolError(f"{APPLY_GENERATED}: {NOT_AN_EDIT}")


class ApplyLookArgs(Model):
    code_sha256: str = Field(
        pattern=CODE_SHA256,
        description="sha256 of checked generated code kept in the project's generated/.",
    )
    description: str = Field(
        min_length=1, max_length=500, description="What the look is, in the user's words."
    )
    time_range: TimeRange | None = Field(default=None, description="Null = the whole video.")


def apply_look(args: ApplyLookArgs, ctx: ToolContext) -> EditResult:
    op = ApplyLook(
        request_id=ctx.request_id,
        source=ctx.source,
        code_sha256=args.code_sha256,
        description=args.description,
        time_range=args.time_range,
    )
    return _write(APPLY_LOOK, [op], ctx)


_GENERATED_TOOLS = (
    ToolSpec(
        name=APPLY_GENERATED,
        kind="edit",
        description=(
            "Change the look of every frame (black and white, old film...) with code a model "
            "writes, checked and run in a sandbox (F-65). Planner fallback only: the API turns "
            "it into a preview of apply_look."
        ),
        args=ApplyGeneratedArgs,
        result=EditResult,
        returns="none",
        run=apply_generated,
    ),
    ToolSpec(
        name=APPLY_LOOK,
        kind="edit",
        description=(
            "Apply a generated look (F-65) that was checked and previewed: code kept by its "
            "sha256 in the project, over a time range or the whole video. Written when a "
            "person applies the look's preview; undo takes it back."
        ),
        args=ApplyLookArgs,
        result=EditResult,
        returns="none",
        run=apply_look,
        ref_args={"time_range": "time_range"},
    ),
)

GENERATED_TOOLS: Mapping[str, ToolSpec] = MappingProxyType({t.name: t for t in _GENERATED_TOOLS})
"""Tools only generated looks use. Not in ``TOOLS`` or ``UI_TOOLS``."""

LOOK_TOOLS: Mapping[str, ToolSpec] = MappingProxyType({APPLY_LOOK: GENERATED_TOOLS[APPLY_LOOK]})
"""What a generated look's preview plan may call when it is dry-run and applied: only
``apply_look``."""
