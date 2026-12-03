"""What the Settings page chooses: the planner LLM, the description judge, the Ollama server,
the cloud API keys, and the vision thresholds the app's analysis runs with. Saved as
``<data dir>/settings.json`` (git-ignored, mode 600).

**The environment wins.** A value the server started with (``.env`` or the shell:
``VIBE_PLANNER_LLM``, ``VIBE_VLM_MODEL``, ``OLLAMA_HOST``, ``VIBE_VLM_URL``, the API keys) is used
as is, and the page shows it as set by the environment; Settings fills only what's unset. Nothing
here writes ``os.environ``: each request reads the file and builds what it needs, so a change
takes effect on the next request and two requests never see a half-applied change.

**Cloud models need the project's opt-in** (D-017, per project): a cloud planner or judge is used
only in a project whose ``cloud.json`` says so; anywhere else the request stops and says why.
"""

import functools
import logging
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import Field, ValidationError, field_validator

from vibe import config
from vibe.agent.models import ALIASES, DEFAULT_OLLAMA_URL, KEY_ENV, MODELS, CloudProvider
from vibe.contract.common import Model
from vibe.modules.vision.tracking import TrackerSettings
from vibe.storage.store import _atomic_write

if TYPE_CHECKING:
    from vibe.agent.llm import SchemaPlanner
    from vibe.modules.vision.analysis import VisionAnalysis
    from vibe.modules.vision.describe import Judge
    from vibe.storage import Project, Storage
    from vibe.toolbox.context import TopicJudge, Verdict

logger = logging.getLogger(__name__)

SETTINGS_FILE = "settings.json"

Source = Literal["settings", "environment"]

JUDGE_PROVIDERS: Mapping[str, CloudProvider] = {"claude-": "anthropic", "gpt-": "openai"}
"""Cloud description judges by model-name prefix (``vibe.modules.vision.vlm``); any other name is
a model on the Ollama server."""


class SettingsError(RuntimeError):
    """``settings.json`` exists but can't be read. Not ignored: a broken file would otherwise
    switch models or keys silently."""


VISION_DECIMALS = 2
"""Vision values are rounded to this many decimals, so 0.6 and 0.6000001 make the same cache key."""


class VisionSettings(Model):
    """The thresholds the app's vision analysis runs with (D-022's defaults when unset).

    Each one is part of the analysis's cache key, so changing one means analysing again: the
    tracks made with the old values are never reused for the new ones.
    """

    face_threshold: float | None = Field(
        None, ge=0.05, le=0.95, description="YuNet's score threshold: weaker faces are dropped."
    )
    face_grow: float | None = Field(
        None, ge=1.0, le=4.0, description="How much each YuNet box is grown, to cover the head."
    )
    min_conf: float | None = Field(
        None, ge=0, le=1, description="The tracker drops people and objects below this."
    )
    uncertain_below: float | None = Field(
        None, ge=0, le=1, description="Boxes under this are kept as uncertain (padded, reviewed)."
    )

    @field_validator("*")
    @classmethod
    def _round(cls, value: float | None) -> float | None:
        return None if value is None else round(value, VISION_DECIMALS)


class SavedSettings(Model):
    """What ``settings.json`` holds. Every field is optional: unset means "not chosen here"."""

    planner: str | None = None
    judge: str | None = None
    ollama_url: str | None = None
    keys: dict[CloudProvider, str] = Field(default_factory=dict)
    vision: VisionSettings = Field(default_factory=VisionSettings)


def path(root: Path) -> Path:
    return root / SETTINGS_FILE


def load(root: Path) -> SavedSettings:
    file = path(root)
    if not file.is_file():
        return SavedSettings()
    try:
        return SavedSettings.model_validate_json(file.read_bytes())
    except (OSError, ValidationError) as e:
        raise SettingsError(f"{file} can't be read ({e}); fix or delete it") from e


def save(root: Path, saved: SavedSettings) -> None:
    """Atomic, and created mode 600 (it can hold API keys)."""
    _atomic_write(path(root), saved.model_dump_json(indent=2, exclude_defaults=True) + "\n")


@dataclass(frozen=True)
class Choice:
    value: str | None
    source: Source | None
    """Where ``value`` came from; None when it's unset."""


@dataclass(frozen=True)
class Effective:
    """The settings in use: the environment, then ``settings.json``."""

    planner: Choice
    judge: Choice
    ollama_url: Choice
    judge_url: str
    keys: Mapping[CloudProvider, Choice]

    def key(self, provider: CloudProvider) -> str | None:
        return self.keys[provider].value


def _pick(env: str, saved: str | None) -> Choice:
    value = os.environ.get(env, "").strip()
    if value:
        return Choice(value, "environment")
    if saved:
        return Choice(saved, "settings")
    return Choice(None, None)


def effective(root: Path, saved: SavedSettings | None = None) -> Effective:
    """The settings in use, from ``settings.json`` (or ``saved``, to check a change first)."""
    saved = saved if saved is not None else load(root)
    ollama = _pick("OLLAMA_HOST", saved.ollama_url)
    judge_url = os.environ.get("VIBE_VLM_URL", "").strip() or ollama.value or DEFAULT_OLLAMA_URL
    planner = _pick("VIBE_PLANNER_LLM", saved.planner)
    if planner.value in ALIASES:
        planner = Choice(ALIASES[planner.value], planner.source)
    return Effective(
        planner=planner,
        judge=_pick("VIBE_VLM_MODEL", saved.judge),
        ollama_url=ollama,
        judge_url=judge_url,
        keys={p: _pick(env, saved.keys.get(p)) for p, env in KEY_ENV.items()},
    )


@dataclass(frozen=True)
class VisionValues:
    """The vision thresholds in use: Settings, else D-022's defaults."""

    face_threshold: float
    face_grow: float
    min_conf: float
    uncertain_below: float
    detectors_from_env: bool
    """``VIBE_VISION_DETECTORS`` is set: it names the detectors, and the face settings don't
    apply (the tracker ones still do)."""


VISION_DEFAULTS = VisionValues(
    face_threshold=config.DEFAULT_FACE_THRESHOLD,
    face_grow=config.DEFAULT_FACE_GROW,
    min_conf=TrackerSettings().min_conf,
    uncertain_below=TrackerSettings().uncertain_below,
    detectors_from_env=False,
)


def vision_values(saved: VisionSettings) -> VisionValues:
    d = VISION_DEFAULTS

    def pick(mine: float | None, default: float) -> float:
        return default if mine is None else mine

    return VisionValues(
        face_threshold=pick(saved.face_threshold, d.face_threshold),
        face_grow=pick(saved.face_grow, d.face_grow),
        min_conf=pick(saved.min_conf, d.min_conf),
        uncertain_below=pick(saved.uncertain_below, d.uncertain_below),
        detectors_from_env=config.vision_detectors_from_env(),
    )


def vision_analysis(root: Path) -> "VisionAnalysis":
    """The analysis the app's Analyse button runs, with the thresholds saved in Settings. Raises
    ``SettingsError`` for a broken ``settings.json`` and ``ValueError`` for a bad
    ``VIBE_VISION_DETECTORS``."""
    from vibe.modules.vision.analysis import VisionAnalysis

    values = vision_values(load(root).vision)
    return VisionAnalysis.default(
        face_threshold=values.face_threshold,
        face_grow=values.face_grow,
        tracker_settings={"min_conf": values.min_conf, "uncertain_below": values.uncertain_below},
    )


def judge_provider(model: str) -> CloudProvider | None:
    """The cloud provider a judge model goes to, or None for a model on the Ollama server."""
    return next((p for prefix, p in JUDGE_PROVIDERS.items() if model.startswith(prefix)), None)


# --- what a request uses ------------------------------------------------------------------


class PlannerUnavailable(RuntimeError):
    """The chosen planner can't be used here: an unknown model, no key, no SDK, or a cloud model
    in a project that hasn't opted in. The message says what to do; it's shown to the user."""


PROVIDER_NAMES: Mapping[CloudProvider, str] = {
    "anthropic": "Anthropic",
    "openai": "OpenAI",
    "gemini": "Google",
}


def planner_for(root: Path, project: "Project") -> "SchemaPlanner | None":
    """The planner LLM for one request in ``project``, or None (templates only). Raises
    ``PlannerUnavailable`` (a cloud model without the project's opt-in, no key...) or
    ``SettingsError``."""
    settings = effective(root)
    model_id = settings.planner.value
    if model_id is None:
        return None
    return _build_planner(model_id, settings, cloud_allowed=project.cloud_allowed())


def check_planner(model_id: str, settings: Effective) -> None:
    """Build ``model_id``'s provider with ``settings`` (no network call), as if the project
    allowed cloud models. Raises ``PlannerUnavailable``."""
    _build_planner(model_id, settings, cloud_allowed=True)


def _build_planner(model_id: str, settings: Effective, *, cloud_allowed: bool) -> "SchemaPlanner":
    from vibe.agent.llm import SchemaPlanner

    model = MODELS.get(model_id)
    if model is None:
        raise PlannerUnavailable(
            f"the planner {model_id!r} isn't a model this app offers; pick one in Settings"
        )
    key: str | None = None
    if model.provider != "local":
        who = PROVIDER_NAMES[model.provider]
        if not cloud_allowed:
            raise PlannerUnavailable(
                f"the planner is {model.label}, which sends your request to {who}, and this "
                "project hasn't allowed cloud models. Allow them in Settings, or pick a local "
                "model."
            )
        key = settings.key(model.provider)
        if not key:
            raise PlannerUnavailable(
                f"the planner is {model.label}, which needs an API key for {who}: add it in "
                "Settings"
            )
    url = settings.ollama_url.value or DEFAULT_OLLAMA_URL
    return SchemaPlanner(_provider(model_id, key, url))


@functools.lru_cache(maxsize=16)
def _provider(model_id: str, key: str | None, url: str):  # noqa: ANN202 (Provider, lazily)
    """One provider per (model, key, server): SDK clients are safe to share between threads; a
    ``SchemaPlanner`` isn't, so each request gets its own around this."""
    model = MODELS[model_id]
    try:
        return model.build(key, url)
    except ImportError as e:
        raise PlannerUnavailable(
            f"the planner {model.label} needs the llm extra: run `uv sync --inexact --extra llm` "
            f"in backend/ and restart the server ({e})"
        ) from e
    except KeyError as e:  # no key in the environment either
        raise PlannerUnavailable(f"the planner {model.label} needs {e.args[0]}") from e


def judge_for(storage: "Storage", project: "Project") -> "Judge":
    """The description judge for ``project``: ``VIBE_BACKEND`` decides stub or not, Settings
    (or the environment) the model, server and key, and the project's opt-in whether crops may
    go to a cloud judge."""
    from vibe.modules.vision.describe import make_judge

    settings = effective(storage.root)
    return make_judge(
        model=settings.judge.value,
        url=settings.judge_url,
        keys={p: c.value for p, c in settings.keys.items() if c.value},
        allow_cloud=project.cloud_allowed(),
    )


def topic_judge_for(storage: "Storage", project: "Project") -> "TopicJudge":
    """The F-21 topic judge for ``project``. ``VIBE_BACKEND=stub`` keeps keywords and a
    ``VIBE_TOPIC_MODEL`` the server started with wins, like every environment value here.
    Otherwise it's the planner model chosen in Settings, through the planner's provider: a cloud
    model only when the project allows cloud models (it gets the transcript's text). With no
    planner chosen, or a cloud one the project doesn't allow, it's ``VIBE_BACKEND``'s judge, so
    nothing leaves this machine without the opt-in. Building it talks to no server."""
    from vibe import config
    from vibe.modules.topics import ProviderTopicJudge, topic_judge

    backend = config.model_backend()
    if backend == "stub" or os.environ.get("VIBE_TOPIC_MODEL", "").strip():
        return topic_judge(backend)
    current = effective(storage.root)
    model = MODELS.get(current.planner.value or "")
    if model is None:
        return topic_judge(backend)
    if model.cloud and not project.cloud_allowed():
        return _Hinted(
            topic_judge(backend),
            f"The planner is {model.label}, but this project hasn't allowed cloud models, so "
            "topics are looked for on this machine. Allow cloud models in Settings to use "
            f"{model.label} for this too.",
        )
    url = current.ollama_url.value or DEFAULT_OLLAMA_URL
    return ProviderTopicJudge(lambda: _topic_provider(model.id, current, url), model.label)


@dataclass(frozen=True)
class _Hinted:
    """A topic judge whose failures also say why the chosen cloud model wasn't asked."""

    judge_: "TopicJudge"
    hint: str

    def judge(self, passages: Sequence[str], topic: str) -> "Sequence[Verdict]":
        from vibe.toolbox.context import TopicJudgeError

        try:
            return self.judge_.judge(passages, topic)
        except TopicJudgeError as e:
            raise TopicJudgeError(f"{e} {self.hint}") from e


def _topic_provider(model_id: str, current: Effective, url: str):  # noqa: ANN202 (Provider)
    from vibe.toolbox.context import TopicJudgeError

    model = MODELS[model_id]
    key: str | None = None
    if model.cloud:
        key = current.key(model.provider)  # type: ignore[arg-type]  # cloud: not "local"
        if not key:
            raise TopicJudgeError(
                f"looking for a topic uses {model.label}, which needs an API key for "
                f"{PROVIDER_NAMES[model.provider]}: add it in Settings"  # type: ignore[index]
            )
    try:
        return _provider(model_id, key, url)
    except PlannerUnavailable as e:
        raise TopicJudgeError(str(e)) from e
