"""Generated tools (F-65, stretch, off by default): for a request the toolbox can't do, a model
writes a per-frame function, which is checked against an allowlist, run in a separate process,
and shown as a preview. Phase 2 keeps checked code with its project (``store``) and previews it
with the project's masks drawn before and after the look (``render_masked``). Nothing here writes
to the edit timeline: that needs an op, which is the open blocker.

Design and limits: docs/ARCHITECTURE.md, "Generated tools"; decision D-025 (Proposed).
"""

from vibe.modules.codegen import store
from vibe.modules.codegen.generate import (
    BACKENDS,
    CodegenOff,
    CodegenUnavailable,
    Generated,
    backend_name,
    enabled,
    generate,
)
from vibe.modules.codegen.preview import PreviewResult, make_preview, render_masked, sandbox_look
from vibe.modules.codegen.sandbox import CheckedCode, CodeFailed, UnsafeCode, check, run_frames
from vibe.modules.codegen.store import StoredCode, StoredCodeError, sha256_of

__all__ = [
    "BACKENDS",
    "CheckedCode",
    "CodeFailed",
    "CodegenOff",
    "CodegenUnavailable",
    "Generated",
    "PreviewResult",
    "StoredCode",
    "StoredCodeError",
    "UnsafeCode",
    "backend_name",
    "check",
    "enabled",
    "generate",
    "make_preview",
    "render_masked",
    "run_frames",
    "sandbox_look",
    "sha256_of",
    "store",
]
