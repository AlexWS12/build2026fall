"""F-65 generated tools: the allowlist, the sandboxed run, the backends and the preview."""

import importlib
import io
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from vibe.modules.codegen import (
    CodeFailed,
    CodegenOff,
    CodegenUnavailable,
    UnsafeCode,
    check,
    generate,
    make_preview,
    run_frames,
)
from vibe.video import probe

generate_module = importlib.import_module("vibe.modules.codegen.generate")

FRAME = np.arange(4 * 6 * 3, dtype=np.uint8).reshape(4, 6, 3)


# --- check: what generated code may do ----------------------------------------------------------


def test_every_stub_effect_passes_the_check() -> None:
    for words, _ in generate_module._STUBS:
        check(generate(words[0], "stub").source)


@pytest.mark.parametrize(
    "source",
    [
        "import os\ndef edit_frame(frame, t):\n    return frame\n",
        "def edit_frame(frame, t):\n    open('x', 'w')\n    return frame\n",
        "def edit_frame(frame, t):\n    np.save('x', frame)\n    return frame\n",
        "def edit_frame(frame, t):\n    return np.load('x')\n",
        "def edit_frame(frame, t):\n    return frame.__class__\n",
        "def edit_frame(frame, t):\n    return __import__('os')\n",
        "def edit_frame(frame, t):\n    return np.ctypeslib\n",
        "def edit_frame(frame):\n    return frame\n",
        "def other(frame, t):\n    return frame\n",
        "class A:\n    pass\ndef edit_frame(frame, t):\n    return frame\n",
        "def edit_frame(frame, t):\n    f = lambda x: x\n    return frame\n",
        "def edit_frame(frame, t):\n    try:\n        pass\n    except Exception:\n        pass\n"
        "    return frame\n",
        "print('hi')\ndef edit_frame(frame, t):\n    return frame\n",
        "def edit_frame(frame, t)\n    return frame\n",
    ],
)
def test_unsafe_or_malformed_code_is_refused(source: str) -> None:
    with pytest.raises(UnsafeCode):
        check(source)


# Escapes found in review: numpy's modules lead back to builtins, os and operator.
ESCAPES = [
    "b = np.ma.core.builtins",
    "o = np.ma.core.inspect.os",
    "g = np.random.mtrand.operator.attrgetter",
    "s = '{0.__class__}'.format(frame)",
    "b = frame.base",
    "c = frame.ctypes",
    "s = math.sys",
]


@pytest.mark.parametrize("line", ESCAPES)
def test_module_traversal_is_refused(line: str) -> None:
    with pytest.raises(UnsafeCode, match="allowed list"):
        check(f"def edit_frame(frame, t):\n    {line}\n    return frame\n")


def test_the_child_gets_only_the_allowed_names() -> None:
    # Even if check() missed something, the child's np is a namespace, not the numpy module.
    code = check("def edit_frame(frame, t):\n    return np.clip(frame, 0, 255)\n")
    assert run_frames(code, [(FRAME, 0.0)])[0].shape == FRAME.shape


def test_helpers_and_constants_are_allowed() -> None:
    check(
        "GAIN = 2\n\ndef boost(x):\n    return x * GAIN\n\n"
        "def edit_frame(frame, t):\n    return boost(frame)\n"
    )


# --- run_frames: a separate process, checked results --------------------------------------------


def test_runs_the_code_on_each_frame_with_its_time() -> None:
    code = check("def edit_frame(frame, t):\n    return frame * 0 + int(t)\n")
    out = run_frames(code, [(FRAME, 1.0), (FRAME, 7.0)])
    assert [int(o.max()) for o in out] == [1, 7]
    assert all(o.dtype == np.uint8 and o.shape == FRAME.shape for o in out)


def test_results_are_clipped_to_bytes() -> None:
    code = check("def edit_frame(frame, t):\n    return frame.astype(np.float32) * 100 - 50\n")
    out = run_frames(code, [(FRAME, 0.0)])[0]
    assert out.min() == 0 and out.max() == 255


def test_only_checked_code_runs() -> None:
    with pytest.raises(TypeError):
        run_frames("def edit_frame(frame, t):\n    return frame\n", [(FRAME, 0.0)])  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("def edit_frame(frame, t):\n    return frame[:2]\n", "shape"),
        ("def edit_frame(frame, t):\n    return 1 // 0\n", "failed"),
        ("def edit_frame(frame, t):\n    return [len]\n", "failed"),
    ],
)
def test_bad_results_and_errors_are_reported(source: str, message: str) -> None:
    with pytest.raises(CodeFailed, match=message):
        run_frames(check(source), [(FRAME, 0.0)])


def test_code_that_runs_forever_is_stopped() -> None:
    code = check("def edit_frame(frame, t):\n    while True:\n        pass\n")
    with pytest.raises(CodeFailed, match="longer than"):
        run_frames(code, [(FRAME, 0.0)], timeout=2)


def test_builtins_outside_the_allowlist_are_missing() -> None:
    code = check("def edit_frame(frame, t):\n    print('1')\n    return frame\n")
    with pytest.raises(CodeFailed, match="print"):
        run_frames(code, [(FRAME, 0.0)])


# --- backends -----------------------------------------------------------------------------------


def test_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VIBE_CODEGEN", raising=False)
    with pytest.raises(CodegenOff):
        generate("make it black and white")


def test_the_stub_says_what_it_cannot_do() -> None:
    generated = generate("remove the dog", "stub")
    assert generated.cannot and "stub" in generated.cannot
    check(generated.source)


def test_gemini_needs_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(CodegenUnavailable, match="GEMINI_API_KEY"):
        generate("make it black and white", "gemini")


def test_gemini_sends_the_key_in_a_header_and_strips_fences(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen = {}
    reply = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": "```python\ndef edit_frame(frame, t):\n"
                            "    return 255 - frame\n```"
                        }
                    ]
                }
            }
        ]
    }

    def fake_urlopen(request, timeout):
        seen["url"], seen["headers"] = request.full_url, dict(request.header_items())
        seen["body"] = json.loads(request.data)
        return io.BytesIO(json.dumps(reply).encode())

    monkeypatch.setattr(generate_module.urllib.request, "urlopen", fake_urlopen)
    generated = generate("invert the colours", "gemini")
    assert "test-key" not in seen["url"]
    assert seen["headers"]["X-goog-api-key"] == "test-key"
    assert seen["body"]["contents"][0]["parts"][0]["text"] == "invert the colours"
    assert check(generated.source).source.startswith("def edit_frame")


# --- preview on a real clip ---------------------------------------------------------------------


@pytest.fixture
def clip(tmp_path: Path) -> Path:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is not on PATH")
    path = tmp_path / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=64x48:d=1:r=10",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
        check=True,
    )  # fmt: skip
    return path


def test_preview_renders_the_effect(clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "preview.mp4"
    result = make_preview("make it black and white", clip, out, seconds=0.5, backend="stub")
    assert result.frames >= 5 and out.exists()
    assert probe(out).width == 64
