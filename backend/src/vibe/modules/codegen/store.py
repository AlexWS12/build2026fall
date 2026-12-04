"""Generated code kept with its project, by hash (F-65 phase 2).

``<project>/generated/<sha256>.py`` holds source that passed ``check()``, and ``<sha256>.json``
says what it was written for (the request, the backend, the model). Nothing here is in the
contract: the op log doesn't name generated code yet (docs/ARCHITECTURE.md, "Generated tools").

Reading it back checks the hash and runs ``check()`` again, so a file changed on disk, or one
written before the allowlist got stricter, is refused instead of run.
"""

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from vibe.modules.cache import ModuleError
from vibe.modules.codegen.generate import Generated
from vibe.modules.codegen.sandbox import CheckedCode, UnsafeCode, check

FOLDER = "generated"
"""The folder in a project's directory."""

_SHA = re.compile(r"[0-9a-f]{64}")


class StoredCodeError(ModuleError):
    """Stored generated code that is missing, damaged, or no longer passes ``check()``."""


@dataclass(frozen=True)
class StoredCode:
    sha256: str
    code: CheckedCode
    path: Path


def sha256_of(code: CheckedCode) -> str:
    return hashlib.sha256(code.source.encode("utf-8")).hexdigest()


def save(folder: Path, generated: Generated, code: CheckedCode) -> StoredCode:
    """Keep ``code`` (already checked) in ``folder``. Saving the same code twice is harmless."""
    if not isinstance(code, CheckedCode):
        raise TypeError("only code that passed check() is stored")
    sha = sha256_of(code)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{sha}.py"
    _atomic_write(path, code.source)
    about = {
        "sha256": sha,
        "backend": generated.backend,
        "model": generated.model,
        "cannot": generated.cannot,
        "saved_at": datetime.now(UTC).isoformat(),
    }
    _atomic_write(folder / f"{sha}.json", json.dumps(about, indent=2) + "\n")
    return StoredCode(sha, code, path)


def load(folder: Path, sha256: str) -> StoredCode:
    """The stored code with this hash, checked again. Raises ``StoredCodeError`` if it can't
    be trusted to be what was checked and shown."""
    if not _SHA.fullmatch(sha256):
        raise StoredCodeError(f"{sha256!r} isn't a sha256")
    path = folder / f"{sha256}.py"
    try:
        source = path.read_bytes().decode("utf-8")  # no newline translation: hash the bytes
    except (OSError, UnicodeDecodeError) as e:
        raise StoredCodeError(f"no generated code {sha256[:12]} in this project") from e
    if hashlib.sha256(source.encode("utf-8")).hexdigest() != sha256:
        raise StoredCodeError(f"generated code {sha256[:12]} was changed on disk")
    try:
        code = check(source)
    except UnsafeCode as e:
        raise StoredCodeError(
            f"generated code {sha256[:12]} no longer passes the check: {e}"
        ) from e
    return StoredCode(sha256, code, path)


def _atomic_write(path: Path, text: str) -> None:
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
