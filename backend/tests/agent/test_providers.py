"""Provider adapters, offline: fake keys and a local port nothing listens on. Each test skips
without its SDK (the optional ``llm`` group), so CI skips most of them; run them with
``uv run --extra llm pytest tests/agent/test_providers.py``."""

import json
import socket
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from vibe.agent import Clarify, plan_request
from vibe.agent.llm import SchemaPlanner
from vibe.agent.planner import LlmError, LlmUnreachable
from vibe.agent.providers import (
    AnthropicProvider,
    GeminiProvider,
    OllamaProvider,
    OpenAIProvider,
    Provider,
    RateLimited,
    provider_error,
)

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {},
    "required": [],
    "additionalProperties": False,
}


@pytest.fixture(autouse=True)
def fake_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.setenv(key, "fake")


@pytest.fixture
def dead_url() -> str:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{s.getsockname()[1]}"


def anthropic_at(url: str) -> Provider:
    pytest.importorskip("anthropic")
    provider = AnthropicProvider("model")
    provider.client = provider.client.with_options(base_url=url, timeout=1)
    return provider


def openai_at(url: str) -> Provider:
    pytest.importorskip("openai")
    provider = OpenAIProvider("model", base_url=url)
    provider.client = provider.client.with_options(timeout=1)
    return provider


def gemini_at(url: str) -> Provider:
    genai = pytest.importorskip("google.genai")
    provider = GeminiProvider("model")
    options = provider._types.HttpOptions(base_url=url, timeout=1000)
    provider.client = genai.Client(api_key="fake", http_options=options)
    return provider


def ollama_at(url: str) -> Provider:
    pytest.importorskip("httpx")
    provider = OllamaProvider("model", host=url)
    provider.http.timeout = 1
    return provider


@pytest.mark.parametrize("build", [anthropic_at, openai_at, gemini_at, ollama_at])
def test_a_network_failure_is_an_llm_error(build: Callable[[str], Provider], dead_url: str) -> None:
    with pytest.raises(LlmError):
        build(dead_url).complete("system", "user", SCHEMA)


def test_ollama_not_running_is_unreachable_and_the_reply_says_so(dead_url: str) -> None:
    """Dry run 3, bug 7: the local planner with Ollama down says the server isn't answering."""
    provider = ollama_at(dead_url)

    with pytest.raises(LlmUnreachable):
        provider.complete("system", "user", SCHEMA)

    result = plan_request("make it better", llm=SchemaPlanner(provider))
    assert isinstance(result, Clarify)
    assert "local model (Ollama) isn't answering" in result.question


def test_ollama_gives_up_connecting_quickly_but_waits_long_for_a_reply() -> None:
    """Dry run 5, bug 4: with Ollama down, Windows tried localhost on IPv6 then IPv4 (~4 s)
    before the reply came. Connecting is short; a slow model still has minutes to answer."""
    pytest.importorskip("httpx")
    from vibe.agent.providers import OLLAMA_CONNECT_SECONDS, TIMEOUT_SECONDS

    timeout = OllamaProvider("model", host="http://localhost:11434").http.timeout

    assert timeout.connect == OLLAMA_CONNECT_SECONDS <= 1.0
    assert timeout.read == TIMEOUT_SECONDS * 3


def test_a_missing_key_is_never_replaced_by_the_openai_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("openai")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    with pytest.raises(KeyError):
        OpenAIProvider("model", base_url="https://example.test", api_key_env="OPENROUTER_API_KEY")


class _Status(Exception):
    def __init__(self, **attrs: Any) -> None:
        super().__init__("boom")
        for name, value in attrs.items():
            setattr(self, name, value)


class _Response:
    status_code = 429


@pytest.mark.parametrize(
    "exc",
    [_Status(status_code=429), _Status(code=429), _Status(response=_Response())],
    ids=["anthropic-openai", "google-genai", "httpx"],
)
def test_a_429_is_rate_limited(exc: Exception) -> None:
    """The benchmark stops on a rate limit instead of scoring a free tier's cap as a failure."""
    error = provider_error("p:m", exc)

    assert isinstance(error, RateLimited)
    assert isinstance(error, LlmError)  # the planner still asks the user to retry


@pytest.mark.parametrize("exc", [_Status(status_code=500), _Status(code="429"), ValueError("x")])
def test_any_other_failure_is_a_plain_llm_error(exc: Exception) -> None:
    assert type(provider_error("p:m", exc)) is LlmError


class _Messages:
    def __init__(self) -> None:
        self.kwargs: dict[str, Any] = {}

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        usage = SimpleNamespace(
            input_tokens=1,
            output_tokens=1,
            cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
            output_tokens_details=None,
        )
        content = [SimpleNamespace(type="text", text='{"clarify": "which one?"}')]
        return SimpleNamespace(
            content=content, usage=usage, stop_reason="end_turn", id="m", model="claude"
        )


def _claude_with(messages: _Messages) -> Any:
    from vibe.agent.providers import AnthropicProvider

    provider = AnthropicProvider.__new__(AnthropicProvider)
    provider.client = SimpleNamespace(messages=messages)
    provider._errors = RuntimeError
    provider.model, provider.name = "claude-test", "anthropic:claude-test"
    provider.effort, provider.thinking, provider.max_tokens = "low", None, 100
    return provider


def test_claude_gets_a_big_schema_in_the_prompt_not_as_structured_output() -> None:
    from vibe.agent.llm import reply_schema
    from vibe.agent.providers import CLAUDE_MAX_UNIONS
    from vibe.toolbox import TOOLS

    schema = reply_schema(TOOLS)
    assert json.dumps(schema).count('"anyOf"') > CLAUDE_MAX_UNIONS
    messages = _Messages()

    _claude_with(messages).complete("rules", "make him quieter", schema)

    assert "format" not in messages.kwargs["output_config"]
    assert json.dumps(schema, separators=(",", ":")) in messages.kwargs["system"][0]["text"]


def test_claude_gets_a_small_schema_as_structured_output() -> None:
    schema = {"type": "object", "properties": {}, "additionalProperties": False}
    messages = _Messages()

    _claude_with(messages).complete("rules", "hi", schema)

    assert messages.kwargs["output_config"]["format"]["schema"] == schema
    assert messages.kwargs["system"][0]["text"] == "rules"
