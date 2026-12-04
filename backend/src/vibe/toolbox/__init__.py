"""Toolbox: typed tools that write ops to the edit timeline (F-06). Names and args are shared.

The planner, the API and the UI's hand edits all go through ``call_tool``, so every edit lands
in the same op log and undo works the same way (docs/ARCHITECTURE.md, "Toolbox").
"""

from vibe.toolbox.context import (
    Describer,
    DescriberError,
    IdentityError,
    IdentityMatcher,
    Loudness,
    LoudnessError,
    OpSink,
    ToolContext,
    TopicJudge,
    TopicJudgeError,
    Verdict,
)
from vibe.toolbox.registry import (
    HAND_TOOLS,
    SELECTION_TOOLS,
    TOOLS,
    UI_TOOLS,
    call_tool,
    with_selection,
)
from vibe.toolbox.spec import Returns, ToolError, ToolKind, ToolSpec, describe_errors

__all__ = [
    "HAND_TOOLS",
    "SELECTION_TOOLS",
    "TOOLS",
    "UI_TOOLS",
    "Describer",
    "DescriberError",
    "IdentityError",
    "IdentityMatcher",
    "Loudness",
    "LoudnessError",
    "OpSink",
    "Returns",
    "ToolContext",
    "ToolError",
    "ToolKind",
    "ToolSpec",
    "TopicJudge",
    "TopicJudgeError",
    "Verdict",
    "call_tool",
    "describe_errors",
    "with_selection",
]
