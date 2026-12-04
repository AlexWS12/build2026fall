"""``apply_generated`` (F-65 phase 2, off by default): a whole-frame look written as code.

Kept apart from ``TOOLS`` on purpose, like ``HAND_TOOLS``: the planner LLM never sees it, so
turning generated tools on or off doesn't change what the LLM is offered. Only the planner's
fallback writes it (``vibe.agent.looks``), and only when ``VIBE_CODEGEN`` is on.

It can't write to the timeline yet: no op kind in the contract can carry a generated look, and
adding one is a contract change (docs/ARCHITECTURE.md, "Generated tools"). So running it through
the executor always refuses, and the API shows the look as a preview it doesn't apply.
"""

from collections.abc import Mapping
from types import MappingProxyType

from pydantic import Field

from vibe.contract.common import Model
from vibe.toolbox.context import ToolContext
from vibe.toolbox.spec import ToolError, ToolSpec
from vibe.toolbox.tools import EditResult

APPLY_GENERATED = "apply_generated"

NOT_IN_TIMELINE = (
    "generated looks can't be added to the timeline yet (they need an op the contract doesn't "
    "have), so they are only shown as a preview"
)


class ApplyGeneratedArgs(Model):
    request: str = Field(
        min_length=1,
        max_length=500,
        description="The user's words for the look, e.g. 'make it look like old film'.",
    )


def apply_generated(args: ApplyGeneratedArgs, ctx: ToolContext) -> EditResult:
    """Always refused: fail closed rather than write an op that means something else."""
    raise ToolError(f"{APPLY_GENERATED}: {NOT_IN_TIMELINE}")


_GENERATED_TOOLS = (
    ToolSpec(
        name=APPLY_GENERATED,
        kind="edit",
        description=(
            "Change the look of every frame (black and white, old film...) with code a model "
            "writes, checked and run in a sandbox (F-65). Planner fallback only; preview only."
        ),
        args=ApplyGeneratedArgs,
        result=EditResult,
        returns="none",
        run=apply_generated,
    ),
)

GENERATED_TOOLS: Mapping[str, ToolSpec] = MappingProxyType({t.name: t for t in _GENERATED_TOOLS})
"""Tools only the codegen fallback writes. Not in ``TOOLS`` or ``UI_TOOLS``."""
