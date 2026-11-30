"""Ask a model to write ``edit_frame`` for a request the toolbox has no tool for (F-65).

Backends, chosen with ``VIBE_CODEGEN`` (off by default):

- ``off``: refuses; nothing is generated.
- ``stub``: a few canned effects matched by keyword ("black and white", "invert", "sepia",
  "mirror", "brighter", "darker"), so tests and laptops need no network.
- ``gemini``: Google's Gemini API (free tier) over REST, with the key from ``GEMINI_API_KEY``
  sent in a header, never in the URL. Model: ``VIBE_CODEGEN_MODEL`` (default
  :data:`GEMINI_DEFAULT_MODEL`).

A paid Claude backend is planned as an opt-in (docs/ROADMAP.md, F-65); it isn't built yet.
Whatever the backend returns still goes through :func:`vibe.modules.codegen.sandbox.check`.
"""

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

from vibe.modules.cache import ModuleError

BACKENDS = ("off", "stub", "gemini")
GEMINI_DEFAULT_MODEL = "gemini-flash-lite-latest"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

SYSTEM_PROMPT = """You write one small Python function for a video editor. It is applied to every
frame of a clip, so it must be fast and deterministic.

Write exactly:

def edit_frame(frame, t):
    ...
    return new_frame

- frame is a numpy uint8 array shaped (height, width, 3), RGB. t is the time in seconds.
- Return an array with the same shape. Values outside 0..255 are clipped.
- `np` (numpy) and `math` are already available. Do not import anything. Do not read or write
  files, use the network, or touch attributes starting with an underscore. No classes, lambdas,
  try/except or with-blocks. Helper functions and constants are fine.
- If the request can't be done by changing pixels of one frame at a time (it needs audio, other
  frames, object detection or text understanding), write a function that returns frame unchanged
  and put a one-line comment starting with "# CANNOT:" explaining why.

Answer with only the code, no explanation."""


class CodegenOff(ModuleError):
    """Generated tools are turned off (VIBE_CODEGEN=off, the default)."""


class CodegenUnavailable(ModuleError):
    """The chosen backend can't answer: no key, no network, or an error from the provider."""


@dataclass(frozen=True)
class Generated:
    source: str
    backend: str
    model: str | None = None

    @property
    def cannot(self) -> str | None:
        """The model's reason, when it said the request can't be done one frame at a time."""
        match = re.search(r"#\s*CANNOT:\s*(.+)", self.source)
        return match.group(1).strip() if match else None


def backend_name() -> str:
    value = os.environ.get("VIBE_CODEGEN", "off").strip().lower() or "off"
    if value not in BACKENDS:
        raise ModuleError(f"VIBE_CODEGEN must be one of {BACKENDS}, got {value!r}")
    return value


def generate(request: str, backend: str | None = None) -> Generated:
    """Code for ``request``. Not checked yet: pass ``.source`` to ``sandbox.check``."""
    name = backend or backend_name()
    if name == "off":
        raise CodegenOff("generated tools are off: set VIBE_CODEGEN=stub or gemini to try them")
    if name == "stub":
        return Generated(_stub(request), "stub")
    if name == "gemini":
        model = os.environ.get("VIBE_CODEGEN_MODEL", GEMINI_DEFAULT_MODEL)
        return Generated(_code_only(_gemini(request, model)), "gemini", model)
    raise ModuleError(f"unknown codegen backend {name!r}")


# --- stub --------------------------------------------------------------------------------------

_STUBS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("black and white", "grayscale", "greyscale", "monochrome"), """
def edit_frame(frame, t):
    gray = frame @ np.array([0.299, 0.587, 0.114])
    return np.repeat(gray[:, :, None], 3, axis=2)
"""),
    (("invert", "negative"), """
def edit_frame(frame, t):
    return 255 - frame
"""),
    (("sepia", "old film", "vintage"), """
SEPIA = np.array([[0.393, 0.769, 0.189], [0.349, 0.686, 0.168], [0.272, 0.534, 0.131]])

def edit_frame(frame, t):
    return frame @ SEPIA.T
"""),
    (("mirror", "flip horizontally"), """
def edit_frame(frame, t):
    return frame[:, ::-1]
"""),
    (("brighter", "brighten"), """
def edit_frame(frame, t):
    return frame.astype(np.float32) * 1.3
"""),
    (("darker", "darken"), """
def edit_frame(frame, t):
    return frame.astype(np.float32) * 0.7
"""),
)  # fmt: skip

_STUB_CANNOT = """
def edit_frame(frame, t):
    # CANNOT: the stub backend only knows a few colour effects; set VIBE_CODEGEN=gemini
    return frame
"""


def _stub(request: str) -> str:
    text = request.lower()
    for words, source in _STUBS:
        if any(word in text for word in words):
            return source.lstrip("\n")
    return _STUB_CANNOT.lstrip("\n")


# --- gemini ------------------------------------------------------------------------------------


def _gemini(request: str, model: str, timeout: float = 60.0) -> str:
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise CodegenUnavailable("VIBE_CODEGEN=gemini needs GEMINI_API_KEY set in the environment")
    body = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": request}]}],
        "generationConfig": {"temperature": 0.2},
    }
    http = urllib.request.Request(
        GEMINI_URL.format(model=model),
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(http, timeout=timeout) as response:
            reply = json.loads(response.read())
    except urllib.error.HTTPError as e:
        raise CodegenUnavailable(f"Gemini answered {e.code}: {e.reason}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise CodegenUnavailable(f"couldn't reach Gemini: {e}") from e
    try:
        parts = reply["candidates"][0]["content"]["parts"]
        return "".join(part.get("text", "") for part in parts)
    except (KeyError, IndexError, TypeError) as e:
        raise CodegenUnavailable(f"Gemini's reply had no code: {str(reply)[:200]}") from e


def _code_only(text: str) -> str:
    """Strip a Markdown fence if the model added one."""
    fenced = re.search(r"```(?:python)?\s*\n(.*?)```", text, re.DOTALL)
    return (fenced.group(1) if fenced else text).strip() + "\n"
