"""Which plans wait for a person's go-ahead before they're applied (F-44).

docs/ARCHITECTURE.md, "Fail safe by edit type": a cut is not made when unsure, it is previewed.
A plan that cuts, keeps or removes a clip (F-62) is proposed first; everything else applies at
once, as before. Inpainting joins when it exists. A generated look (``apply_generated``, F-65, off
by default) is heavy too; for now the API only previews it and never applies it, since no op can
carry it.
"""

from vibe.agent.plan import Plan

HEAVY_TOOLS = frozenset({"cut_range", "cut_ranges", "keep_range", "apply_generated", "remove_clip"})
"""``remove_clip`` (F-62) takes a whole clip's footage out, so it's previewed like a cut."""


def needs_preview(plan: Plan) -> bool:
    """True if any step of ``plan`` removes footage, so a person should see it first."""
    return any(call.tool in HEAVY_TOOLS for call in plan.calls)
