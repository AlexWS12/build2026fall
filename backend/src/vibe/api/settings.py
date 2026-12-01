"""The Settings page's routes: which LLM plans edits, which model judges descriptions (F-13), and
the API keys they need.

Saved as ``settings.json`` in the data directory (``VIBE_DATA_DIR``; ``data/`` and ``.env`` are
both git-ignored, so neither the choice nor a key can be committed) and applied to this process's
environment. The code that already reads ``VIBE_PLANNER_LLM``, ``VIBE_VLM_MODEL``,
``VIBE_VLM_ALLOW_CLOUD``, ``OLLAMA_HOST`` / ``VIBE_VLM_URL`` and the keys picks them up on the next
request, so a change needs no restart. Saved settings win over the environment the server started
with; delete the file to go back to that.

Keys are write-only through the API: a reply says whether one is set and its last four
characters, never the key itself. The API has no login, so run the backend only where you trust
whoever can reach it (it listens on 127.0.0.1 by default).

A local-test feature (luis/try-planner-llm), not a team decision: it adds API routes, so post a
heads-up before it goes to main.
"""

import json
import logging
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from vibe import config
from vibe.agent.llm import PlannerConfigError, _provider, planner_from_env
from vibe.api.projects import StorageDep
from vibe.storage.store import Storage

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/settings", tags=["settings"])

SETTINGS_FILE = "settings.json"
DEFAULT_OLLAMA_URL = "http://localhost:11434"
OLLAMA_TIMEOUT_S = 2.0

Provider = Literal["anthropic", "openai", "local"]

KEY_ENV: dict[str, str] = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
"""Which environment variable holds each provider's key (what the SDKs and providers read)."""

# The planner candidates this page offers, by provider. The free hosted tiers (Groq, Gemini,
# OpenRouter) stay benchmark-only: they need their own keys and aren't what this page is for.
_CLAUDE_PLANNERS = {"opus-5-5": "Claude Opus 5.5", "sonnet-5-5": "Claude Sonnet 5.5",
                    "haiku-5-5": "Claude Haiku 5.5"}  # fmt: skip
_OPENAI_PLANNERS = {"gpt-5.6-terra": "GPT-5.6 Terra"}

# Description judges in the cloud: the model id is what VIBE_VLM_MODEL takes (vlm.py routes
# ``claude-`` and ``gpt-`` to those APIs). Local judges are whatever the Ollama server has.
_CLOUD_JUDGES: list[tuple[str, str, Provider]] = [
    ("claude-opus-5-5", "Claude Opus 5.5", "anthropic"),
    ("claude-sonnet-5-5", "Claude Sonnet 5.5", "anthropic"),
    ("claude-haiku-5-5", "Claude Haiku 5.5", "anthropic"),
    ("gpt-5.6-terra", "GPT-5.6 Terra", "openai"),
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ModelOption(_Strict):
    id: str = Field(description="What to save: a planner candidate name, or a judge model id.")
    label: str
    provider: Provider


class KeyStatus(_Strict):
    set: bool
    hint: str | None = Field(None, description="The key's last four characters, e.g. '…a1b2'.")
    source: Literal["settings", "environment"] | None = Field(
        None, description="Saved on this page, or from the environment the server started with."
    )


class SettingsReply(_Strict):
    planner: str | None = Field(description="Planner candidate in use; null means templates only.")
    planner_options: list[ModelOption]
    judge: str | None = Field(description="Description judge model (VIBE_VLM_MODEL), if any.")
    judge_options: list[ModelOption]
    judge_cloud_ok: bool = Field(description="Crops of people may go to a cloud judge (D-017).")
    ollama_url: str
    local_models_error: str | None = Field(
        None, description="Why the Ollama server's models couldn't be listed, when they couldn't."
    )
    anthropic_key: KeyStatus
    openai_key: KeyStatus
    model_backend: config.Backend = Field(
        description="VIBE_BACKEND: with 'stub' the judge is the colour stub, whatever is chosen."
    )


class SettingsUpdate(_Strict):
    planner: str | None = None
    judge: str | None = None
    judge_cloud_ok: bool = False
    ollama_url: str = DEFAULT_OLLAMA_URL
    anthropic_key: str | None = Field(
        None, description="Null keeps the saved key, an empty string removes it."
    )
    openai_key: str | None = Field(
        None, description="Null keeps the saved key, an empty string removes it."
    )


class Saved(_Strict):
    """What ``settings.json`` holds."""

    planner: str | None = None
    judge: str | None = None
    judge_cloud_ok: bool = False
    ollama_url: str = DEFAULT_OLLAMA_URL
    keys: dict[str, str] = Field(default_factory=dict)
    """Environment variable name -> key, only for keys saved on this page."""


# --- the file and the environment ---------------------------------------------------------------


def _path(storage: Storage) -> Path:
    return storage.root / SETTINGS_FILE


def load(storage: Storage) -> Saved | None:
    """The saved settings, or None if the page was never used. A broken file is an error."""
    path = _path(storage)
    if not path.is_file():
        return None
    try:
        return Saved.model_validate_json(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise RuntimeError(f"{path} is not valid settings ({e}); fix or delete it") from e


def _write(storage: Storage, saved: Saved) -> None:
    path = _path(storage)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(saved.model_dump_json(indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


_MANAGED = (
    "VIBE_PLANNER_LLM",
    "VIBE_VLM_MODEL",
    "VIBE_VLM_ALLOW_CLOUD",
    "VIBE_VLM_URL",
    "OLLAMA_HOST",
    *KEY_ENV.values(),
)


def _snapshot() -> dict[str, str | None]:
    return {name: os.environ.get(name) for name in _MANAGED}


def _restore(snapshot: dict[str, str | None]) -> None:
    for name, value in snapshot.items():
        _set(name, value)
    _provider.cache_clear()


def _set(name: str, value: str | None) -> None:
    if value:
        os.environ[name] = value
    else:
        os.environ.pop(name, None)


def apply(saved: Saved, removed_keys: tuple[str, ...] = ()) -> None:
    """Put ``saved`` into this process's environment. Providers are cached per model with the key
    they were built with, so the cache is cleared for a new key to take effect."""
    _set("VIBE_PLANNER_LLM", saved.planner)
    _set("VIBE_VLM_MODEL", saved.judge)
    _set("VIBE_VLM_ALLOW_CLOUD", "1" if saved.judge_cloud_ok else None)
    # One Ollama server for both: the planner's local models and a local judge.
    _set("OLLAMA_HOST", saved.ollama_url)
    _set("VIBE_VLM_URL", saved.ollama_url)
    for env, key in saved.keys.items():
        _set(env, key)
    for env in removed_keys:
        _set(env, None)
    _provider.cache_clear()


def apply_saved(storage: Storage) -> bool:
    """At startup: apply ``settings.json`` if there is one. True if there was."""
    saved = load(storage)
    if saved is None:
        return False
    apply(saved)
    return True


# --- what the page shows -----------------------------------------------------------------------


def _planner_options() -> list[ModelOption]:
    from vibe.agent.bench.candidates import CANDIDATES

    options = [
        ModelOption(id=n, label=lab, provider="anthropic") for n, lab in _CLAUDE_PLANNERS.items()
    ]
    options += [
        ModelOption(id=n, label=lab, provider="openai") for n, lab in _OPENAI_PLANNERS.items()
    ]
    options += [
        ModelOption(id=name, label=name, provider="local")
        for name, candidate in CANDIDATES.items()
        if candidate.access == "local"
    ]
    return [o for o in options if o.id in CANDIDATES]


def _ollama_models(url: str) -> tuple[list[str], str | None]:
    """The models the Ollama server at ``url`` has, or why they couldn't be listed."""
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return [], f"not an http(s) URL: {url!r}"
    try:
        with urllib.request.urlopen(f"{url.rstrip('/')}/api/tags", timeout=OLLAMA_TIMEOUT_S) as r:
            body = json.load(r)
    except (urllib.error.URLError, OSError, ValueError) as e:
        return [], f"no answer from {url} ({getattr(e, 'reason', e)})"
    names = [m.get("name") for m in body.get("models", []) if isinstance(m, dict)]
    return sorted(n for n in names if isinstance(n, str)), None


def _key_status(provider: str, saved: Saved | None) -> KeyStatus:
    env = KEY_ENV[provider]
    value = os.environ.get(env)
    if not value:
        return KeyStatus(set=False)
    source: Literal["settings", "environment"] = (
        "settings" if saved is not None and env in saved.keys else "environment"
    )
    return KeyStatus(set=True, hint=f"…{value[-4:]}", source=source)


def _reply(storage: Storage) -> SettingsReply:
    saved = load(storage)
    ollama_url = (
        os.environ.get("OLLAMA_HOST") or os.environ.get("VIBE_VLM_URL") or DEFAULT_OLLAMA_URL
    )
    local, error = _ollama_models(ollama_url)
    judge = config.vlm_model()
    judges = [ModelOption(id=i, label=lab, provider=p) for i, lab, p in _CLOUD_JUDGES]
    judges += [ModelOption(id=name, label=name, provider="local") for name in local]
    if judge and judge not in {o.id for o in judges}:  # set by hand, or the server is down
        judges.append(ModelOption(id=judge, label=judge, provider=_judge_provider(judge)))
    return SettingsReply(
        planner=config.planner_llm(),
        planner_options=_planner_options(),
        judge=judge,
        judge_options=judges,
        judge_cloud_ok=os.environ.get("VIBE_VLM_ALLOW_CLOUD") == "1",
        ollama_url=ollama_url,
        local_models_error=error,
        anthropic_key=_key_status("anthropic", saved),
        openai_key=_key_status("openai", saved),
        model_backend=config.model_backend(),
    )


def _judge_provider(model: str) -> Provider:
    if model.startswith("claude-"):
        return "anthropic"
    if model.startswith("gpt-"):
        return "openai"
    return "local"


# --- routes ------------------------------------------------------------------------------------


@router.get("")
def get_settings(storage: StorageDep) -> SettingsReply:
    return _reply(storage)


@router.put("")
def put_settings(update: SettingsUpdate, storage: StorageDep) -> SettingsReply:
    """Check the new settings by building the planner and the judge with them; only settings
    that work are saved. A failure (unknown model, no key, no SDK, crops not allowed to leave)
    is a 422 with the reason, and nothing changes."""
    planner = (update.planner or "").strip() or None
    judge = (update.judge or "").strip() or None
    ollama_url = update.ollama_url.strip().rstrip("/") or DEFAULT_OLLAMA_URL
    parts = urlsplit(ollama_url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise HTTPException(
            422, f"the Ollama URL must be http(s)://host[:port], got {ollama_url!r}"
        )
    if planner is not None and planner not in {o.id for o in _planner_options()}:
        raise HTTPException(422, f"{planner!r} isn't a planner this page offers")
    if judge is not None and _judge_provider(judge) != "local" and not update.judge_cloud_ok:
        raise HTTPException(
            422,
            f"the judge {judge!r} sends crops of people to "
            f"{'Anthropic' if judge.startswith('claude-') else 'OpenAI'}. D-017 keeps them on "
            "this machine unless you allow it for this footage: tick the box to allow it.",
        )

    previous = load(storage) or Saved()
    keys = dict(previous.keys)
    removed: list[str] = []
    for provider, value in (("anthropic", update.anthropic_key), ("openai", update.openai_key)):
        env = KEY_ENV[provider]
        if value is None:
            continue  # keep what's there
        if value.strip():
            keys[env] = value.strip()
        else:
            keys.pop(env, None)
            removed.append(env)
    saved = Saved(
        planner=planner,
        judge=judge,
        judge_cloud_ok=update.judge_cloud_ok and judge is not None,
        ollama_url=ollama_url,
        keys=keys,
    )

    before = _snapshot()
    apply(saved, tuple(removed))
    try:
        planner_from_env()  # builds the provider: unknown model, missing SDK or key fail here
        if judge is not None and config.model_backend() != "stub":
            from vibe.modules.vision.describe import make_judge

            make_judge()  # same for the judge, and the D-017 opt-in check
    except PlannerConfigError as e:
        _restore(before)
        raise HTTPException(422, f"planner: {e}") from e
    except Exception as e:  # the judge: DescribeError, or an SDK refusing a missing key
        _restore(before)
        raise HTTPException(422, f"description judge: {e}") from e
    _write(storage, saved)
    logger.info(
        "settings saved: planner=%s judge=%s cloud_ok=%s", planner, judge, saved.judge_cloud_ok
    )
    return _reply(storage)
