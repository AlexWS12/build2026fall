"""The planner's LLM (D-023): Gemma 4 E4B on a local Ollama server plans what no template reads.

``plan_request`` tries the template parser first, so known commands stay instant and offline;
only a request no template reads comes here. The model gets the request text and the toolbox's
tool list, never media, and answers in JSON constrained by a schema built from the registry
(Ollama's ``format``): a plan in the shape the templates write, or a question when no tool does
what was asked or the request is ambiguous. The planner validates the plan and retries once with
the error, then asks the user.

The prompt, examples and schema are R-1b's (``paul/r1b-planner-llm``, ``vibe.agent.llm``), the
ones D-023's numbers were measured with, so this plans the way the benchmark scored. Changes:
find_by_description is named as a target source next to find_objects (it was added since), and
the reply's ``clarify`` is returned as the planner's ``question``.

On: ``VIBE_PLANNER_LLM=gemma`` plus a running Ollama server with the model pulled
(``ollama pull gemma4:e4b``). ``VIBE_PLANNER_URL`` and ``VIBE_PLANNER_MODEL`` change where and
which. Off by default. A server that's down or answers nonsense raises ``LlmError``, and the
user is asked to retry; it's never skipped silently. Stdlib HTTP only, so no new dependency.
"""

import http.client
import json
import logging
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from vibe.agent.plan import REF_KEY
from vibe.agent.planner import LlmError
from vibe.toolbox import ToolSpec

logger = logging.getLogger(__name__)

DEFAULT_URL = "http://localhost:11434"
DEFAULT_MODEL = "gemma4:e4b"
TIMEOUT_SECONDS = 120.0
"""The first call loads the model into VRAM, which can take a while on a cold server."""
NUM_CTX = 4096
"""R-1b's context: holds the prompt with room for a plan and keeps a 4-bit 4B-9B model fully on
an 8 GB card. If the tool list outgrows it, Ollama truncates the prompt."""

KNOWN_LABELS: tuple[str, ...] = ("face", "person", "license_plate")
"""Detector labels ``find_objects`` can find (F-10's contract labels). An LLM can't guess them,
and a near miss ("plates") would find nothing."""

RENDERER_FIELDS: Mapping[str, frozenset[str]] = {"effect": frozenset({"padding", "strength"})}
"""Settings the renderer owns, by argument: the LLM only picks the effect type."""

_UNSUPPORTED = frozenset(
    {
        "title",
        "default",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "pattern",
        "format",
    }
)
"""JSON Schema keywords structured-output modes may reject. ``validate_plan`` checks them."""

_NULL: dict[str, Any] = {"type": "null"}


# --- The reply: schema and parsing ----------------------------------------------------------


def ref_schema() -> dict[str, Any]:
    """A reference to an earlier step's result, ``{"$ref": "s1"}``."""
    return _object({REF_KEY: {"type": "string", "description": "The step_id of an earlier step."}})


def reply_schema(
    registry: Mapping[str, ToolSpec], labels: Iterable[str] = KNOWN_LABELS
) -> dict[str, Any]:
    """The JSON schema the model's reply must follow: a question, or a plan of calls."""
    calls = [_call_schema(spec, tuple(labels)) for spec in registry.values()]
    return _object(
        {
            "clarify": {
                "anyOf": [{"type": "string"}, _NULL],
                "description": "A question for the user instead of a plan; null when planning.",
            },
            "calls": {"type": "array", "items": {"anyOf": calls}},
        }
    )


def parse_reply(text: str) -> dict[str, Any]:
    """The model's reply in the planner's shape: ``{"question": ...}`` or ``{"calls": [...]}``.

    Null arguments are dropped, so the tool's default applies. A reply that isn't a JSON object
    comes back as one that fails plan validation, so the planner retries it with the error
    instead of this guessing.
    """
    try:
        reply = json.loads(text)
    except json.JSONDecodeError as exc:
        return {"invalid_reply": f"not JSON ({exc.msg}): {text[:300]}"}
    if not isinstance(reply, dict):
        return {"invalid_reply": f"not a JSON object: {text[:300]}"}
    question = reply.get("clarify")
    if isinstance(question, str) and question.strip():
        return {"question": question.strip()}  # asking wins over a plan sent alongside it
    return {"calls": _clean(reply.get("calls"))}


def _clean(value: Any) -> Any:
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if not isinstance(value, dict):
        return value
    return {k: _clean(v) for k, v in value.items() if v is not None}


# --- Prompt ---------------------------------------------------------------------------------

_RULES = """\
You plan video edits. You turn one chat request into a JSON plan of tool calls, which code then \
runs. You never touch pixels or audio yourself.

Reply with JSON only, in one of two shapes:
- a plan: {"clarify": null, "calls": [...]}
- a question for the user: {"clarify": "<question>", "calls": []}

How a plan works:
- Each call is {"step_id": "s1", "tool": "<name>", "args": {...}}. Step ids are unique: s1, s2, ...
- An argument {"$ref": "s1"} means "the result of step s1". Only an earlier step can be used.
- Query tools look at the video and return results. Edit tools change the video. Every plan \
needs at least one edit.

Rules:
1. Targets to hide always come from find_objects or find_by_description, passed on with \
{"$ref": ...}. Never write track ids yourself. find_objects knows exactly these labels: {labels}.
2. Times are seconds in the original video. A time the user wrote out ("0:10 to 0:20", \
"after 1:30", "from 30 seconds in") becomes a literal time_range like {"start": 10, "end": 20}. \
"end": null means until the end of the video. "1:30" is 90 seconds.
3. A time that depends on the video's length goes through resolve_time, and the edit uses its \
result. resolve_time understands exactly: "first half", "second half", "first third", \
"middle third", "last third", "first <N> seconds", "last <N> seconds", "first <N> minutes", \
"last <N> minutes", with N in digits (e.g. "last 10 seconds"), or a clock time like "last 0:10".
4. No time means the whole video: time_range is null.
5. Effects are "blur", "pixelate" or "box" (a solid black box). "Hide", "censor" and "cover" mean \
blur unless the user names another effect.
6. "Keep only X" means keep_range over X: it cuts everything else. A plan has at most one \
keep_range. unmute brings back sound that a mute silenced. denoise reduces background noise \
(hiss, hum, fans); it doesn't cut anything.
7. Ask instead of guessing, with the question in "clarify" and no calls, when:
   - it isn't clear who or what to edit ("blur him"), or the request is vague ("make it nicer");
   - a number has no unit and could be seconds or minutes ("cut 10 to 20");
   - a cut or keep has no clear time range: never make up a time to cut or keep;
   - "cut the noise" with a time range could mean reducing the noise or cutting that part out;
   - the user wants to keep two separate parts: one keep_range would cut the other;
   - only some of the actions have a time and it's unclear whether it covers the others \
("blur faces and mute 0:10 to 0:20"); "for the whole video" or "the whole time" settles it;
   - no tool can do what was asked (for example removing a person from the video). Say what you \
can do instead.
8. Several actions in one request go in one plan, in the order they were asked."""

_EXAMPLES = (
    (
        "pixelate everyone after 2:05",
        {
            "clarify": None,
            "calls": [
                {"step_id": "s1", "tool": "find_objects", "args": {"label": "person"}},
                {
                    "step_id": "s2",
                    "tool": "add_mask",
                    "args": {
                        "targets": {REF_KEY: "s1"},
                        "effect": {"type": "pixelate"},
                        "time_range": {"start": 125, "end": None},
                    },
                },
            ],
        },
    ),
    (
        "silence from 45 seconds to a minute",
        {
            "clarify": None,
            "calls": [
                {
                    "step_id": "s1",
                    "tool": "mute",
                    "args": {"time_range": {"start": 45, "end": 60}, "speaker": None},
                }
            ],
        },
    ),
    (
        "mute the last 15 seconds and box out the plates for the whole clip",
        {
            "clarify": None,
            "calls": [
                {"step_id": "s1", "tool": "resolve_time", "args": {"phrase": "last 15 seconds"}},
                {
                    "step_id": "s2",
                    "tool": "mute",
                    "args": {"time_range": {REF_KEY: "s1"}, "speaker": None},
                },
                {"step_id": "s3", "tool": "find_objects", "args": {"label": "license_plate"}},
                {
                    "step_id": "s4",
                    "tool": "add_mask",
                    "args": {
                        "targets": {REF_KEY: "s3"},
                        "effect": {"type": "box"},
                        "time_range": None,
                    },
                },
            ],
        },
    ),
    (
        "just keep 0:30 to 1:45 and clean up the hum",
        {
            "clarify": None,
            "calls": [
                {
                    "step_id": "s1",
                    "tool": "keep_range",
                    "args": {"time_range": {"start": 30, "end": 105}},
                },
                {
                    "step_id": "s2",
                    "tool": "denoise",
                    "args": {"time_range": None, "strength": None},
                },
            ],
        },
    ),
    (
        "make it look cinematic",
        {
            "clarify": "I can't change the look of the video. I can blur, pixelate or box "
            "faces, people or license plates, cut or keep a time range, mute or unmute, and "
            "reduce background noise. What would you like?",
            "calls": [],
        },
    ),
)
"""Few-shot examples, R-1b's. None of them is in the benchmark's request set."""


def system_prompt(registry: Mapping[str, ToolSpec], labels: Iterable[str] = KNOWN_LABELS) -> str:
    """The fixed system prompt for ``registry``. Same bytes every call, so Ollama reuses its
    cache of the prompt between requests."""
    labels = tuple(labels)
    tools = "\n".join(_tool_line(spec, labels) for spec in registry.values())
    examples = "\n\n".join(
        f"Request: {request}\nReply: {json.dumps(reply)}" for request, reply in _EXAMPLES
    )
    rules = _RULES.replace("{labels}", ", ".join(labels))
    return f"{rules}\n\nTools:\n{tools}\n\nExamples:\n\n{examples}"


def user_message(request: str, error: str | None, previous: str | None) -> str:
    """The request, plus the rejected reply and why on the retry."""
    if error is None:
        return f"Request: {request}"
    return (
        f"Request: {request}\n\nYour previous reply was:\n{previous}\n\n"
        f"It was rejected: {error}\nReply again with a corrected plan, or ask the user."
    )


def _tool_line(spec: ToolSpec, labels: tuple[str, ...]) -> str:
    args = _args_schema(spec, labels)["properties"]
    params = ", ".join(f"{name}: {_describe(schema)}" for name, schema in args.items())
    returns = "" if spec.returns == "none" else f" Returns {spec.returns}."
    refs = "".join(
        f' {name} may be {{"{REF_KEY}": <step>}} for a step returning {kind}.'
        for name, kind in spec.ref_args.items()
        if name not in spec.ref_required
    )
    must = "".join(
        f' {name} must be {{"{REF_KEY}": <step>}} for a step returning {spec.ref_args[name]}.'
        for name in sorted(spec.ref_required)
    )
    return f"- {spec.name}({params}) [{spec.kind}]: {spec.description}{returns}{refs}{must}"


def _describe(schema: Mapping[str, Any]) -> str:
    if "anyOf" in schema:
        return " | ".join(_describe(s) for s in schema["anyOf"])
    if "enum" in schema:
        return "|".join(json.dumps(v) for v in schema["enum"])
    kind = schema.get("type")
    if kind == "object":
        props = schema.get("properties", {})
        if props.keys() == {REF_KEY}:
            return f'{{"{REF_KEY}": <step>}}'
        return "{" + ", ".join(f"{k}: {_describe(v)}" for k, v in props.items()) + "}"
    if kind == "array":
        return f"list of {_describe(schema.get('items', {}))}"
    return str(kind)


# --- Schema building ------------------------------------------------------------------------


def _call_schema(spec: ToolSpec, labels: tuple[str, ...]) -> dict[str, Any]:
    return _object(
        {
            "step_id": {"type": "string"},
            "tool": {"type": "string", "enum": [spec.name]},  # wider support than "const"
            "args": _args_schema(spec, labels),
        }
    )


def _args_schema(spec: ToolSpec, labels: tuple[str, ...]) -> dict[str, Any]:
    raw = spec.args.model_json_schema()
    schema = _portable(raw, raw.get("$defs", {}))
    props = schema["properties"]
    for name in props:
        if name in spec.ref_required:
            props[name] = ref_schema()
        elif name in spec.ref_args:
            props[name] = _union(props[name], ref_schema())
    if "label" in props and labels:
        props["label"] = {"type": "string", "enum": list(labels)}
    for name, hidden in RENDERER_FIELDS.items():
        if name in props:
            props[name] = _without(props[name], hidden)
    return schema


def _without(schema: Mapping[str, Any], hidden: frozenset[str]) -> dict[str, Any]:
    """``schema`` with the ``hidden`` properties of its object (or objects, in an anyOf) gone."""
    if "anyOf" in schema:
        return {**schema, "anyOf": [_without(option, hidden) for option in schema["anyOf"]]}
    if schema.get("type") != "object":
        return dict(schema)
    props = {k: v for k, v in schema["properties"].items() if k not in hidden}
    return {
        **schema,
        "properties": props,
        "required": [k for k in schema["required"] if k in props],
    }


def _portable(node: Any, defs: Mapping[str, Any]) -> Any:
    """``node`` with ``$defs`` inlined, unsupported keywords dropped, and every object closed
    with all its properties required (optional ones made nullable)."""
    if isinstance(node, list):
        return [_portable(n, defs) for n in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:  # a JSON Schema reference to $defs, not a plan's {"$ref": step}
        target = dict(defs[node["$ref"].rsplit("/", 1)[-1]])
        target.pop("description", None)  # the field's own description is enough
        siblings = {k: v for k, v in node.items() if k != "$ref"}
        return _portable({**target, **siblings}, defs)
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key in _UNSUPPORTED or key == "$defs":
            continue
        if key == "properties":
            required = set(node.get("required", ()))
            out[key] = {
                name: _portable(prop, defs)
                if name in required
                else _nullable(_portable(prop, defs))
                for name, prop in value.items()
            }
        else:
            out[key] = _portable(value, defs)
    if out.get("type") == "object":
        out.setdefault("properties", {})
        if out["properties"]:
            out["required"] = list(out["properties"])
        else:
            out.pop("required", None)
        out["additionalProperties"] = False
    return out


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _options(schema: Mapping[str, Any]) -> list[Any]:
    return list(schema["anyOf"]) if set(schema) <= {"anyOf", "description"} else [dict(schema)]


def _union(*schemas: Mapping[str, Any]) -> dict[str, Any]:
    """One ``anyOf`` of all the options, with null (if any) last and the first description."""
    options: list[Any] = []
    for schema in schemas:
        for option in _options(schema):
            if option not in options:
                options.append(option)
    options.sort(key=lambda o: o == _NULL)
    out: dict[str, Any] = {"anyOf": options}
    if description := next((s["description"] for s in schemas if "description" in s), None):
        out["description"] = description
    return out


def _nullable(schema: Mapping[str, Any]) -> dict[str, Any]:
    if _NULL in _options(schema):
        return dict(schema)
    return _union(schema, _NULL)


# --- The planner's LLM slot -----------------------------------------------------------------

Post = Callable[[str, dict[str, Any], float], Mapping[str, Any]]
"""``(url, json_body, timeout) -> json_reply``: the one HTTP call, swappable in tests."""


def post_json(url: str, body: dict[str, Any], timeout: float) -> Mapping[str, Any]:
    """POST ``body`` as JSON and return the JSON reply. Any failure is ``LlmError``."""
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            reply = json.loads(response.read())
    except urllib.error.HTTPError as e:
        raise LlmError(f"Ollama at {url} answered HTTP {e.code}: {_detail(e)}") from e
    except (OSError, ValueError, http.client.HTTPException) as e:  # down, timeout, not JSON
        raise LlmError(f"can't get an answer from Ollama at {url}: {e}. Is it running?") from e
    if not isinstance(reply, Mapping):
        raise LlmError(f"unexpected reply from Ollama at {url}")
    return reply


def _detail(error: urllib.error.HTTPError) -> str:
    try:
        return error.read(300).decode(errors="replace").strip() or str(error.reason)
    except OSError:
        return str(error.reason)


class OllamaPlanner:
    """An ``LlmPlanner`` backed by a model on an Ollama server (``/api/chat``, ``format`` set to
    the reply schema, no thinking: R-1b's settings).

    It keeps the last reply so the retry can show the model what was rejected, so use one
    instance per request (they're cheap: no connection is held).
    """

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        url: str = DEFAULT_URL,
        *,
        timeout: float = TIMEOUT_SECONDS,
        post: Post = post_json,
        labels: Iterable[str] = KNOWN_LABELS,
    ) -> None:
        self.model = model
        self.url = url.rstrip("/")
        self.timeout = timeout
        self.post = post
        self.labels = tuple(labels)
        self._previous: str | None = None

    def plan(
        self, request: str, tools: Mapping[str, ToolSpec], error: str | None
    ) -> Mapping[str, Any]:
        if error is None:
            self._previous = None
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt(tools, self.labels)},
                {"role": "user", "content": user_message(request, error, self._previous)},
            ],
            "format": reply_schema(tools, self.labels),
            "stream": False,
            "think": False,
            "options": {"num_ctx": NUM_CTX},  # R-1b's settings: Ollama's default sampling
        }
        reply = self.post(f"{self.url}/api/chat", body, self.timeout)
        if "error" in reply:  # Ollama reports e.g. a model that isn't pulled this way
            raise LlmError(f"Ollama ({self.model}): {reply['error']}")
        message = reply.get("message")
        text = message.get("content") if isinstance(message, Mapping) else None
        if not isinstance(text, str):
            raise LlmError(f"Ollama ({self.model}) sent no message")
        if reply.get("done_reason") == "length":
            raise LlmError(f"Ollama ({self.model}) cut the plan off")
        self._previous = text
        return parse_reply(text)
