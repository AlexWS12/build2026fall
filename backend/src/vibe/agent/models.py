"""The planner LLMs the app offers: the Settings page lists them, ``VIBE_PLANNER_LLM`` names one.

The ids are the R-1b benchmark's candidate names (``docs/research/r1-planner-llm.md``), so its
results read across. D-023 (as amended 2026-12-02): local models on this machine's Ollama, and
cloud models (Claude, OpenAI, Gemini) with the user's own key, only in a project that allows
cloud models (D-017's per-project opt-in).

Every model runs at the lowest reasoning setting it allows: a plan is short, and reasoning adds
latency. Settings come from R-1b's runs.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal

from vibe.agent.providers import AnthropicProvider, OllamaProvider, OpenAIProvider, Provider

ModelProvider = Literal["anthropic", "openai", "gemini", "local"]
CloudProvider = Literal["anthropic", "openai", "gemini"]

KEY_ENV: Mapping[CloudProvider, str] = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "gemini": "GEMINI_API_KEY",
}
"""Each cloud provider's key: the environment variable it's read from when Settings has none."""

GEMINI_OPENAI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
"""Gemini through its OpenAI-compatible endpoint, as in R-1b: every hosted model then uses the
same strict ``json_schema`` path."""

DEFAULT_OLLAMA_URL = "http://localhost:11434"


@dataclass(frozen=True)
class PlannerModel:
    id: str
    label: str
    provider: ModelProvider
    build: Callable[[str | None, str], Provider]
    """``(api_key, ollama_url) -> Provider``. Cloud models ignore the URL, local ones the key."""

    @property
    def cloud(self) -> bool:
        return self.provider != "local"


def _claude(
    model: str, thinking: Mapping[str, str] | None = None
) -> Callable[[str | None, str], Provider]:
    return lambda key, _url: AnthropicProvider(model, effort="low", thinking=thinking, api_key=key)


def _openai(model: str) -> Callable[[str | None, str], Provider]:
    return lambda key, _url: OpenAIProvider(model, reasoning_effort="none", api_key=key)


def _gemini(model: str, reasoning_effort: str) -> Callable[[str | None, str], Provider]:
    return lambda key, _url: OpenAIProvider(
        model,
        base_url=GEMINI_OPENAI_URL,
        api_key_env="GEMINI_API_KEY",
        label="gemini",
        reasoning_effort=reasoning_effort,
        api_key=key,
    )


def _ollama(model: str) -> Callable[[str | None, str], Provider]:
    return lambda _key, url: OllamaProvider(model, host=url)


_MODELS = (
    # --- This machine (Ollama, default 4-bit quantization; `ollama pull <model>`) ------------
    PlannerModel("gemma4-e4b", "Gemma 4 E4B (local)", "local", _ollama("gemma4:e4b")),
    PlannerModel("gemma4-12b", "Gemma 4 12B (local)", "local", _ollama("gemma4:12b")),
    PlannerModel("qwen3.5-4b", "Qwen3.5 4B (local)", "local", _ollama("qwen3.5:4b")),
    PlannerModel("qwen3.5-9b", "Qwen3.5 9B (local)", "local", _ollama("qwen3.5:9b")),
    # --- Cloud, with the user's key -----------------------------------------------------------
    PlannerModel("opus-5-5", "Claude Opus 5.5", "anthropic", _claude("claude-opus-5-5")),
    PlannerModel(
        "sonnet-5-5",
        "Claude Sonnet 5.5",
        "anthropic",
        _claude("claude-sonnet-5-5", thinking={"type": "between_tools"}),
    ),
    PlannerModel(
        "haiku-5-5",
        "Claude Haiku 5.5",
        "anthropic",
        _claude("claude-haiku-5-5", thinking={"type": "disabled"}),
    ),
    PlannerModel("gpt-5.6-terra", "GPT-5.6 Terra", "openai", _openai("gpt-5.6-terra")),
    PlannerModel(
        "gemini-3.5-flash-lite",
        "Gemini 3.5 Flash-Lite",
        "gemini",
        _gemini("gemini-3.5-flash-lite", "minimal"),
    ),
)

MODELS: Mapping[str, PlannerModel] = {m.id: m for m in _MODELS}

ALIASES: Mapping[str, str] = {"claude": "opus-5-5"}
"""Older names still accepted in ``VIBE_PLANNER_LLM``: ``claude`` was the earlier Claude planner's
setting (#44, removed in 63264ae), whose default model was Claude Opus 5.5."""
