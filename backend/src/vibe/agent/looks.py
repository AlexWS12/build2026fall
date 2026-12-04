"""The planner's last resort for a whole-frame look (F-65 phase 2, off by default).

"Make it black and white" or "make it look like old film" has no tool. When generated tools are
on (``VIBE_CODEGEN`` = ``stub`` or ``gemini``) and the planner would otherwise answer with its
general "I couldn't turn that into an edit", a request that asks for a look becomes one call,
``apply_generated(request)``. It never takes a request the planner already answers: a plan, or a
specific question (which part to cut, who to blur), stays as it was.

Only a request that names a look gets here (``asks_for_look``), so small talk and other
unsupported edits ("speed it up", "add background music") keep their old reply. A look with a
time ("black and white for the first half") is asked about, because a generated look covers the
whole video for now.
"""

import re

from vibe.agent.plan import Clarify, Plan, PlannerResult, ToolCall
from vibe.agent.templates import normalize
from vibe.agent.validate import validate_plan
from vibe.toolbox.generated import APPLY_GENERATED, GENERATED_TOOLS

_LOOK = re.compile(
    r"\b(?:"
    r"black (?:and|&|n) white|b ?& ?w|gr[ae]y ?scale|monochrome|sepia|noir"
    r"|(?:old|vintage|retro|classic) (?:film|movie|tv|camera|photo|video)s?"
    r"|film (?:look|grain|style)"
    r"|vintage|retro|vhs|grainy|grain"
    r"|invert(?:ed)?(?: the)? colou?rs?|invert it|negative"
    r"|tint(?:ed)?|colou?r (?:grade|grading|filter|scheme|tone)|(?:warmer|cooler) colou?rs?"
    r"|(?:more|less) (?:colou?rful|saturated|contrast)|(?:de)?saturat\w*|high contrast"
    r"|(?:brighter|darker|warmer|cooler)|brighten|darken"
    r"|vignette|faded|washed out|cinematic|filter"
    r"|mirror(?:ed)?|flip(?:ped)? (?:it )?horizontally"
    r"|look(?:s)? like|style of"
    r")\b"
)
"""Words that ask for a change to how every frame looks."""

_TIME = re.compile(
    r"\d|\b(?:half|first|last|seconds?|secs?|minutes?|mins?|until|till|from|between|starting"
    r"|beginning|start|end|intro|outro|part|when|while|after|before)\b"
)
"""Anything that sounds like a time or a stretch of the video."""

LOOK_WITH_TIME = "generated look with a time"

LOOK_WITH_TIME_QUESTION = (
    "A generated look covers the whole video for now. Ask for it without a time, like 'make it "
    "black and white', or cut the part you want first."
)


def asks_for_look(text: str) -> bool:
    return _LOOK.search(normalize(text)) is not None


def is_generated_plan(plan: Plan) -> bool:
    return any(call.tool == APPLY_GENERATED for call in plan.calls)


def generated_fallback(text: str) -> PlannerResult | None:
    """A plan of ``apply_generated`` for a look, a question for a look with a time, or None
    when ``text`` doesn't ask for a look (then the caller keeps its own reply)."""
    if not asks_for_look(text):
        return None
    words = normalize(text)
    if _TIME.search(words):
        return Clarify(question=LOOK_WITH_TIME_QUESTION, reason=LOOK_WITH_TIME)
    request = re.sub(r"\s+", " ", text.strip())[:500]
    plan = Plan(calls=(ToolCall(step_id="s1", tool=APPLY_GENERATED, args={"request": request}),))
    errors = validate_plan(plan, GENERATED_TOOLS)
    if errors:  # a bug here, not the user's fault: keep the old reply
        raise ValueError(f"generated-look plan for {text!r} is invalid: {errors}")
    return plan
