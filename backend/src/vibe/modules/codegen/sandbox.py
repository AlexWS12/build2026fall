"""Check generated frame code against an allowlist, then run it in a separate, short-lived process.

Generated code must define ``edit_frame(frame, t)``: ``frame`` is an RGB ``uint8`` array shaped
(height, width, 3), ``t`` the frame's time in seconds, and it returns an array of the same shape.
It may use ``np`` (numpy) and ``math``, both provided; it may not import anything.

This is defence in depth, not an OS sandbox: an allowlist on the syntax tree (names, numpy and
math functions, array attributes), a reduced set of builtins, a namespace holding only the
allowed numpy and math names instead of the modules themselves, a child process started with
``-I`` in an empty temporary folder with a minimal environment, and a timeout. There's no memory
cap or OS isolation. The model's code is untrusted and whoever writes the request can steer it,
so the feature is off by default (docs/ARCHITECTURE.md, "Generated tools").
"""

import ast
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from vibe.modules.cache import ModuleError

ENTRY = "edit_frame"

# Names generated code may call or read, besides its own functions and variables.
SAFE_BUILTINS = (
    "abs", "all", "any", "bool", "dict", "enumerate", "float", "int", "len", "list", "max",
    "min", "pow", "range", "reversed", "round", "slice", "sorted", "sum", "tuple", "zip",
    "ValueError", "True", "False", "None",
)  # fmt: skip
PROVIDED = ("np", "math")

# Allowlists, not denylists: numpy's modules lead back to builtins, os and operator
# (np.ma.core.builtins, np.ma.core.inspect.os...), so only these names may be read at all.
# The child process is handed a namespace holding exactly these, not the numpy module.
NP_NAMES = frozenset({
    "array", "asarray", "zeros", "ones", "full", "zeros_like", "ones_like", "full_like",
    "empty_like", "arange", "linspace", "meshgrid", "indices", "clip", "where", "stack",
    "dstack", "hstack", "vstack", "concatenate", "repeat", "tile", "roll", "flip", "fliplr",
    "flipud", "rot90", "transpose", "pad", "mean", "median", "std", "var", "sum", "cumsum",
    "min", "max", "minimum", "maximum", "abs", "absolute", "sign", "sqrt", "square", "exp",
    "log", "log1p", "power", "sin", "cos", "tan", "arctan2", "hypot", "floor", "ceil",
    "round", "rint", "mod", "interp", "dot", "matmul", "outer", "einsum", "percentile",
    "isnan", "nan_to_num", "logical_and", "logical_or", "logical_not", "sort", "argsort",
    "argmax", "argmin", "histogram", "bincount", "diff", "uint8", "int32", "int64",
    "float32", "float64", "pi", "e", "newaxis",
})  # fmt: skip
MATH_NAMES = frozenset({
    "pi", "e", "tau", "sin", "cos", "tan", "atan2", "sqrt", "exp", "log", "floor", "ceil",
    "fabs", "hypot", "radians", "degrees", "pow",
})  # fmt: skip
# Attributes allowed on any other value: what arrays offer that frame code needs.
ARRAY_ATTRS = frozenset({
    "shape", "ndim", "size", "dtype", "T", "astype", "reshape", "clip", "mean", "sum",
    "min", "max", "std", "copy", "transpose", "swapaxes", "squeeze", "flatten", "ravel",
    "round", "argmax", "argmin", "cumsum", "any", "all",
})  # fmt: skip
# Builtins that reach code, files or the interpreter. They aren't given to the code either
# (only SAFE_BUILTINS are); refusing them here gives a clearer message.
_BLOCKED_NAMES = frozenset({
    "open", "eval", "exec", "compile", "getattr", "setattr", "delattr", "globals", "locals",
    "vars", "input", "breakpoint", "help", "memoryview", "type", "object", "super", "dir",
})  # fmt: skip
_BLOCKED_NODES = (
    ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.With, ast.AsyncWith,
    ast.AsyncFunctionDef, ast.Await, ast.Yield, ast.YieldFrom, ast.ClassDef, ast.Try,
    ast.Raise, ast.Delete, ast.Lambda,
)  # fmt: skip
MAX_SOURCE = 8_000
MAX_SECONDS = 60.0


class UnsafeCode(ModuleError):
    """The generated code does something the allowlist doesn't let it do."""


class CodeFailed(ModuleError):
    """The generated code ran but failed, timed out, or returned the wrong thing."""


@dataclass(frozen=True)
class CheckedCode:
    """Source that passed :func:`check`. Only this type is accepted by :func:`run_frames`."""

    source: str


def check(source: str) -> CheckedCode:
    """Accept only small, import-free code that defines ``edit_frame(frame, t)``."""
    if len(source) > MAX_SOURCE:
        raise UnsafeCode(f"the generated code is longer than {MAX_SOURCE} characters")
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        raise UnsafeCode(f"the generated code isn't valid Python: {e.msg} (line {e.lineno})") from e
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            continue
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if not isinstance(target, ast.Name):
                    raise UnsafeCode("top-level assignments may only set plain names")
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue  # a docstring
        else:
            raise UnsafeCode(
                "only functions and constants are allowed at the top level, "
                f"not {type(node).__name__}"
            )
    entry = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == ENTRY), None)
    if entry is None:
        raise UnsafeCode(f"the generated code doesn't define {ENTRY}(frame, t)")
    if len(entry.args.args) != 2 or entry.args.vararg or entry.args.kwarg:
        raise UnsafeCode(f"{ENTRY} must take exactly two arguments: frame and t")
    for node in ast.walk(tree):
        if isinstance(node, _BLOCKED_NODES):
            raise UnsafeCode(f"{type(node).__name__} isn't allowed in generated code")
        if isinstance(node, ast.Attribute):
            _check_attribute(node)
        if isinstance(node, ast.Name) and (node.id.startswith("__") or node.id in _BLOCKED_NAMES):
            raise UnsafeCode(f"{node.id!r} isn't allowed")
    return CheckedCode(source)


def _check_attribute(node: ast.Attribute) -> None:
    base = node.value
    if isinstance(base, ast.Name) and base.id == "np":
        if node.attr not in NP_NAMES:
            raise UnsafeCode(f"np.{node.attr} isn't on the allowed list")
    elif isinstance(base, ast.Name) and base.id == "math":
        if node.attr not in MATH_NAMES:
            raise UnsafeCode(f"math.{node.attr} isn't on the allowed list")
    elif node.attr not in ARRAY_ATTRS:
        raise UnsafeCode(f"the attribute {node.attr!r} isn't on the allowed list")


# The child process. Data crosses the boundary only as plain .npy arrays (allow_pickle=False) and
# a text file, so nothing the child writes can run code in the parent when it's read back.
_RUNNER = """
import builtins, math, sys, types
import numpy as np
source = open("code.py", encoding="utf-8").read()
safe = open("safe.txt", encoding="utf-8").read().split()
times = np.load("times.npy", allow_pickle=False)
allowed = open("names.txt", encoding="utf-8").read().split("|")
np_ns = types.SimpleNamespace(**{k: getattr(np, k) for k in allowed[0].split()})
math_ns = types.SimpleNamespace(**{k: getattr(math, k) for k in allowed[1].split()})
scope = {"__builtins__": {k: getattr(builtins, k) for k in safe if hasattr(builtins, k)},
         "np": np_ns, "math": math_ns}
exec(compile(source, "<generated>", "exec"), scope)
edit = scope["edit_frame"]
for i, t in enumerate(times):
    image = np.load(f"in{i}.npy", allow_pickle=False)
    result = np.asarray(edit(image, float(t)))
    if result.dtype == object or result.dtype.kind not in "biuf":
        raise TypeError(f"edit_frame must return numbers, got dtype {result.dtype}")
    np.save(f"out{i}.npy", result, allow_pickle=False)
"""


def run_frames(
    code: CheckedCode, frames: list[tuple[np.ndarray, float]], timeout: float = MAX_SECONDS
) -> list[np.ndarray]:
    """Run ``edit_frame`` on each (image, time) in a separate process; return the edited images.

    Each result must have the input's shape; it's clipped to 0–255 and returned as ``uint8``.
    """
    if not isinstance(code, CheckedCode):
        raise TypeError("run_frames only runs code that passed check()")
    with tempfile.TemporaryDirectory(prefix="vibe-codegen-") as folder:
        work = Path(folder)
        (work / "code.py").write_text(code.source, encoding="utf-8")
        (work / "safe.txt").write_text(" ".join(SAFE_BUILTINS), encoding="utf-8")
        names = " ".join(sorted(NP_NAMES)) + "|" + " ".join(sorted(MATH_NAMES))
        (work / "names.txt").write_text(names, encoding="utf-8")
        np.save(work / "times.npy", np.array([t for _, t in frames], dtype=float))
        for i, (image, _) in enumerate(frames):
            np.save(work / f"in{i}.npy", image, allow_pickle=False)
        env = {key: os.environ[key] for key in ("SYSTEMROOT", "PATH") if key in os.environ}
        try:
            done = subprocess.run(
                [sys.executable, "-I", "-c", _RUNNER],
                cwd=work,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as e:
            raise CodeFailed(f"the generated code took longer than {timeout:g} s") from e
        if done.returncode != 0:
            last = (done.stderr.strip().splitlines() or ["no error output"])[-1]
            raise CodeFailed(f"the generated code failed: {last}")
        results = [np.load(work / f"out{i}.npy", allow_pickle=False) for i in range(len(frames))]
    edited = []
    for (image, t), result in zip(frames, results, strict=True):
        if result.shape != image.shape:
            raise CodeFailed(
                f"edit_frame returned shape {result.shape} at {t:.2f} s, expected {image.shape}"
            )
        edited.append(np.clip(result, 0, 255).astype(np.uint8))
    return edited
