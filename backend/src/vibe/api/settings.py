"""The Settings page's routes: the planner LLM, the description judge (F-13), the Ollama server,
the cloud API keys (``vibe.settings``), the vision thresholds, and each project's cloud-model
opt-in (D-017).

Keys are write-only: a reply says whether one is set, where from, and its last four characters,
never the key. The API has no login, so the backend listens on 127.0.0.1 only by default; run it
only where you trust whoever can reach it.

A value the server started with (``.env``) wins over Settings and can't be changed here: the page
shows it as set by the environment, and a different value for it is refused (422).

Started by Luis Paredes in #86; the planner choice uses R-1b's adapters by Paul Piotrowski.
"""

import json
import logging
import urllib.error
import urllib.request
from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from pydantic import Field

from vibe import config, settings
from vibe.agent.models import DEFAULT_OLLAMA_URL, KEY_ENV, MODELS, CloudProvider, ModelProvider
from vibe.api.projects import StorageDep, _open
from vibe.contract.common import Model
from vibe.settings import (
    VISION_DEFAULTS,
    Choice,
    Effective,
    PlannerUnavailable,
    SavedSettings,
    SettingsError,
    VisionSettings,
    VisionValues,
    vision_values,
)
from vibe.storage import Storage

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/settings", tags=["settings"])
project_router = APIRouter(prefix="/api/projects", tags=["settings"])

OLLAMA_TIMEOUT_S = 2.0

CLOUD_JUDGES: tuple[tuple[str, str, CloudProvider], ...] = (
    ("claude-opus-5-5", "Claude Opus 5.5", "anthropic"),
    ("claude-sonnet-5-5", "Claude Sonnet 5.5", "anthropic"),
    ("claude-haiku-5-5", "Claude Haiku 5.5", "anthropic"),
    ("gpt-5.6-terra", "GPT-5.6 Terra", "openai"),
)
"""Cloud description judges: the id is the model name ``vlm.py`` routes by prefix. Local judges
are whatever the Ollama server has."""


class ModelOption(Model):
    id: str = Field(description="What to save: a planner model id, or a judge model name.")
    label: str
    provider: ModelProvider
    cloud: bool = Field(description="Sends data to the provider: needs the project's opt-in.")


class Setting(Model):
    value: str | None
    source: Literal["settings", "environment"] | None = Field(
        description="Saved on this page, or set in the environment the server started with "
        "(then it can't be changed here). Null when unset."
    )


class KeyStatus(Model):
    set: bool
    hint: str | None = Field(None, description="The key's last four characters, e.g. '…a1b2'.")
    source: Literal["settings", "environment"] | None = None


class VisionNumbers(Model):
    face_threshold: float = Field(description="YuNet's score threshold.")
    face_grow: float = Field(description="How much each YuNet box is grown around its centre.")
    min_conf: float = Field(description="The tracker drops people and objects below this.")
    uncertain_below: float = Field(description="Boxes under this are kept as uncertain.")


class VisionReply(Model):
    values: VisionNumbers = Field(description="In use: saved here, else the defaults.")
    defaults: VisionNumbers = Field(description="D-022's tested values.")
    detectors_from_env: bool = Field(
        description="VIBE_VISION_DETECTORS is set, so it names the detectors and the face "
        "settings don't apply; the tracker settings still do."
    )


class SettingsReply(Model):
    planner: Setting = Field(description="Planner model id; null means templates only.")
    planner_options: list[ModelOption]
    judge: Setting = Field(description="Description judge model; null means none chosen.")
    judge_options: list[ModelOption]
    ollama_url: Setting = Field(description="The Ollama server for local models.")
    local_models_error: str | None = Field(
        None, description="Why the Ollama server's models couldn't be listed, when they couldn't."
    )
    keys: dict[CloudProvider, KeyStatus]
    model_backend: config.Backend = Field(
        description="VIBE_BACKEND: with 'stub' the judge is the colour stub, whatever is chosen."
    )
    vision: VisionReply = Field(
        description="The thresholds the next analysis runs with. Changing one means analysing "
        "each video again (POST .../analysis); until then it keeps the boxes it has."
    )


class SettingsUpdate(Model):
    planner: str | None = Field(None, description="Planner model id; null for templates only.")
    judge: str | None = Field(None, description="Description judge model; null for none.")
    ollama_url: str | None = Field(None, description="Null for the default server.")
    keys: dict[CloudProvider, str | None] = Field(
        default_factory=dict,
        description="Keys to change: a key saves it, an empty string removes it, null or "
        "missing keeps it.",
    )
    vision: VisionSettings | None = Field(
        None,
        description="The vision thresholds: null or missing keeps them; a null field inside "
        "goes back to its default.",
    )


class CloudReply(Model):
    allowed: bool = Field(
        description="Cloud models may be used in this project: requests, transcript text and "
        "crops of people may go to the chosen model's provider (D-017)."
    )
    allowed_at: datetime | None = None


class CloudUpdate(Model):
    allowed: bool


# --- reading ------------------------------------------------------------------------------------


def _setting(choice: Choice) -> Setting:
    return Setting(value=choice.value, source=choice.source)


def _key_status(choice: Choice) -> KeyStatus:
    if not choice.value:
        return KeyStatus(set=False)
    return KeyStatus(set=True, hint=f"…{choice.value[-4:]}", source=choice.source)


def _planner_options() -> list[ModelOption]:
    return [
        ModelOption(id=m.id, label=m.label, provider=m.provider, cloud=m.cloud)
        for m in MODELS.values()
    ]


def _ollama_models(url: str) -> tuple[list[str], str | None]:
    """The models the Ollama server at ``url`` has, or why they couldn't be listed."""
    if (error := _url_error(url)) is not None:
        return [], error
    try:
        with urllib.request.urlopen(f"{url.rstrip('/')}/api/tags", timeout=OLLAMA_TIMEOUT_S) as r:
            body = json.load(r)
    except (urllib.error.URLError, OSError, ValueError) as e:
        return [], f"no answer from {url} ({getattr(e, 'reason', e)})"
    names = [m.get("name") for m in body.get("models", []) if isinstance(m, dict)]
    return sorted(n for n in names if isinstance(n, str)), None


def _judge_option(model: str) -> ModelOption:
    provider = settings.judge_provider(model)
    return ModelOption(
        id=model, label=model, provider=provider or "local", cloud=provider is not None
    )


def _numbers(values: VisionValues) -> VisionNumbers:
    return VisionNumbers(
        face_threshold=values.face_threshold,
        face_grow=values.face_grow,
        min_conf=values.min_conf,
        uncertain_below=values.uncertain_below,
    )


def _effective(storage: Storage) -> Effective:
    try:
        return settings.effective(storage.root)
    except SettingsError as e:
        logger.error("%s", e)
        raise HTTPException(500, "settings.json in the data folder can't be read") from e


def _reply(storage: Storage) -> SettingsReply:
    current = _effective(storage)
    ollama_url = current.ollama_url.value or DEFAULT_OLLAMA_URL
    local, error = _ollama_models(ollama_url)
    judges = [
        ModelOption(id=i, label=label, provider=p, cloud=True) for i, label, p in CLOUD_JUDGES
    ]
    judges += [_judge_option(name) for name in local]
    judge = current.judge.value
    if judge and judge not in {o.id for o in judges}:  # set by hand, or the server is down
        judges.append(_judge_option(judge))
    return SettingsReply(
        planner=_setting(current.planner),
        planner_options=_planner_options(),
        judge=_setting(current.judge),
        judge_options=judges,
        ollama_url=Setting(value=ollama_url, source=current.ollama_url.source),
        local_models_error=error,
        keys={p: _key_status(current.keys[p]) for p in KEY_ENV},
        model_backend=config.model_backend(),
        vision=_vision_reply(storage),
    )


def _vision_reply(storage: Storage) -> VisionReply:
    values = vision_values(settings.load(storage.root).vision)  # _effective has read it already
    return VisionReply(
        values=_numbers(values),
        defaults=_numbers(VISION_DEFAULTS),
        detectors_from_env=values.detectors_from_env,
    )


# --- checking a change --------------------------------------------------------------------------


def _url_error(url: str) -> str | None:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return f"the Ollama URL must be http(s)://host[:port], got {url!r}"
    return None


def _clean(value: str | None) -> str | None:
    return (value or "").strip() or None


def _refuse_env_change(name: str, choice: Choice, wanted: str | None) -> None:
    if choice.source == "environment" and wanted != choice.value:
        raise HTTPException(
            422, f"the {name} is set in the server's environment (.env); change it there"
        )


def _check_judge(model: str, candidate: Effective) -> None:
    """Build the judge as if the project allowed cloud models (no network call). The stub
    backend doesn't use it, so there's nothing to check."""
    if config.model_backend() == "stub":
        return
    from vibe.modules.vision.describe import make_judge

    try:
        make_judge(
            model=model,
            url=candidate.judge_url,
            keys={p: c.value for p, c in candidate.keys.items() if c.value},
            allow_cloud=True,
        )
    except Exception as e:  # DescribeError, or an SDK refusing a missing key
        raise HTTPException(422, f"description judge: {e}") from e


# --- routes -------------------------------------------------------------------------------------


@router.get("")
def get_settings(storage: StorageDep) -> SettingsReply:
    return _reply(storage)


@router.put("")
def put_settings(update: SettingsUpdate, storage: StorageDep) -> SettingsReply:
    """Save the Settings page. The change is checked first by building the planner and the judge
    with it (no network call); a choice that can't work (unknown model, no key, no SDK, a bad
    URL, a value the environment sets) is a 422 with the reason, and nothing is saved.

    A cloud model is checked as if allowed: whether a project may use it is that project's
    opt-in (``PUT /api/projects/{id}/cloud``), checked on every request."""
    current = _effective(storage)
    planner, judge, url = _clean(update.planner), _clean(update.judge), _clean(update.ollama_url)
    _refuse_env_change("planner", current.planner, planner)
    _refuse_env_change("description judge", current.judge, judge)
    if current.ollama_url.source == "environment":
        _refuse_env_change("Ollama URL", current.ollama_url, url or current.ollama_url.value)
    if url is not None and (error := _url_error(url)) is not None:
        raise HTTPException(422, error)

    saved = settings.load(storage.root)
    keys = dict(saved.keys)
    for provider, value in update.keys.items():
        if value is None:
            continue
        _refuse_env_change(f"{provider} key", current.keys[provider], _clean(value))
        if value.strip():
            keys[provider] = value.strip()
        else:
            keys.pop(provider, None)
    new = SavedSettings(
        planner=planner if current.planner.source != "environment" else saved.planner,
        judge=judge if current.judge.source != "environment" else saved.judge,
        ollama_url=url if current.ollama_url.source != "environment" else saved.ollama_url,
        keys=keys,
        vision=saved.vision if update.vision is None else update.vision,
    )

    candidate = settings.effective(storage.root, new)
    if candidate.planner.value is not None:
        try:
            settings.check_planner(candidate.planner.value, candidate)
        except PlannerUnavailable as e:
            raise HTTPException(422, f"planner: {e}") from e
    if candidate.judge.value is not None:
        _check_judge(candidate.judge.value, candidate)

    settings.save(storage.root, new)
    logger.info(
        "settings saved: planner=%s judge=%s keys=%s vision=%s",
        new.planner,
        new.judge,
        sorted(new.keys),
        new.vision.model_dump(exclude_none=True),
    )
    return _reply(storage)


@project_router.get("/{project_id}/cloud")
def get_cloud(project_id: str, storage: StorageDep) -> CloudReply:
    opt_in = _open(storage, project_id).cloud_opt_in()
    return CloudReply(allowed=opt_in is not None, allowed_at=opt_in and opt_in.allowed_at)


@project_router.put("/{project_id}/cloud")
def put_cloud(project_id: str, body: CloudUpdate, storage: StorageDep) -> CloudReply:
    """Allow or stop cloud models in this project (D-017: off by default). Allowing means the
    project's requests and transcript text may go to the chosen planner's provider, and crops of
    its people to a cloud description judge. Only for footage whose recorded consent covers it."""
    project = _open(storage, project_id)
    project.set_cloud_allowed(body.allowed)
    logger.info("project %s: cloud models %s", project.id, "allowed" if body.allowed else "off")
    return get_cloud(project_id, storage)
