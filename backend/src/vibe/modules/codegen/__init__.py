"""Generated tools (F-65, stretch, off by default): for a request the toolbox can't do, a model
writes a per-frame function, which is checked against an allowlist, run in a separate process,
and shown as a preview. Nothing here writes to the edit timeline yet.

Design and limits: docs/ARCHITECTURE.md, "Generated tools"; decision D-025 (Proposed).
"""

from vibe.modules.codegen.generate import (
    BACKENDS,
    CodegenOff,
    CodegenUnavailable,
    Generated,
    backend_name,
    generate,
)
from vibe.modules.codegen.preview import PreviewResult, make_preview
from vibe.modules.codegen.sandbox import CheckedCode, CodeFailed, UnsafeCode, check, run_frames

__all__ = [
    "BACKENDS",
    "CheckedCode",
    "CodeFailed",
    "CodegenOff",
    "CodegenUnavailable",
    "Generated",
    "PreviewResult",
    "UnsafeCode",
    "backend_name",
    "check",
    "generate",
    "make_preview",
    "run_frames",
]
