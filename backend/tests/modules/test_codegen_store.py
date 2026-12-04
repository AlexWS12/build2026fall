"""F-65 phase 2: checked generated code kept with its project by sha256, checked again on read."""

import hashlib
from pathlib import Path

import pytest

from vibe.modules.codegen import Generated, check, store
from vibe.modules.codegen.store import StoredCodeError

SOURCE = "def edit_frame(frame, t):\n    return 255 - frame\n"


def test_saved_code_reads_back_by_its_hash(tmp_path: Path) -> None:
    saved = store.save(tmp_path, Generated(SOURCE, "stub"), check(SOURCE))

    assert saved.sha256 == hashlib.sha256(SOURCE.encode()).hexdigest()
    assert saved.path == tmp_path / f"{saved.sha256}.py"
    assert (tmp_path / f"{saved.sha256}.json").is_file()
    assert store.load(tmp_path, saved.sha256).code.source == SOURCE
    # Saving the same code again is harmless.
    assert store.save(tmp_path, Generated(SOURCE, "stub"), check(SOURCE)).sha256 == saved.sha256


def test_crlf_survives_the_round_trip(tmp_path: Path) -> None:
    source = SOURCE.replace("\n", "\r\n")
    saved = store.save(tmp_path, Generated(source, "gemini"), check(source))
    assert store.load(tmp_path, saved.sha256).code.source == source


def test_only_checked_code_is_saved(tmp_path: Path) -> None:
    with pytest.raises(TypeError):
        store.save(tmp_path, Generated(SOURCE, "stub"), SOURCE)  # type: ignore[arg-type]


def test_changed_missing_or_unsafe_code_is_refused(tmp_path: Path) -> None:
    saved = store.save(tmp_path, Generated(SOURCE, "stub"), check(SOURCE))
    saved.path.write_text(SOURCE.replace("255", "128"), encoding="utf-8")
    with pytest.raises(StoredCodeError, match="changed on disk"):
        store.load(tmp_path, saved.sha256)

    with pytest.raises(StoredCodeError, match="no generated code"):
        store.load(tmp_path, "0" * 64)
    with pytest.raises(StoredCodeError, match="isn't a sha256"):
        store.load(tmp_path, "../../etc/passwd")

    unsafe = "import os\n\ndef edit_frame(frame, t):\n    return frame\n"
    sha = hashlib.sha256(unsafe.encode()).hexdigest()
    (tmp_path / f"{sha}.py").write_bytes(unsafe.encode())
    with pytest.raises(StoredCodeError, match="no longer passes the check"):
        store.load(tmp_path, sha)
