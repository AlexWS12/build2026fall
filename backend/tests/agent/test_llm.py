"""The Gemma planner on Ollama (D-023): a fake HTTP call stands in for the server, so nothing
needs a GPU or the network."""

import io
import json
import urllib.error
from collections.abc import Mapping
from typing import Any

import pytest

from vibe import config
from vibe.agent import Clarify, Plan, plan_request
from vibe.agent.llm import (
    OllamaPlanner,
    parse_reply,
    post_json,
    reply_schema,
    system_prompt,
)
from vibe.agent.planner import LlmError
from vibe.toolbox import TOOLS

FIRST_HALF_FACES = {
    "clarify": None,
    "calls": [
        {"step_id": "s1", "tool": "find_objects", "args": {"label": "face"}},
        {"step_id": "s2", "tool": "resolve_time", "args": {"phrase": "first half"}},
        {
            "step_id": "s3",
            "tool": "add_mask",
            "args": {
                "targets": {"$ref": "s1"},
                "effect": {"type": "blur"},
                "time_range": {"$ref": "s2"},
                "while_tracked": True,
            },
        },
    ],
}


def ollama(content: Any, **extra: Any) -> dict[str, Any]:
    """A reply from Ollama's /api/chat, with ``content`` as the message text."""
    text = content if isinstance(content, str) else json.dumps(content)
    return {"message": {"role": "assistant", "content": text}, "done_reason": "stop", **extra}


class FakeServer:
    """Answers each POST with the next of ``answers`` (raised if it's an exception)."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.requests: list[tuple[str, dict[str, Any], float]] = []

    def __call__(self, url: str, body: dict[str, Any], timeout: float) -> Mapping[str, Any]:
        self.requests.append((url, body, timeout))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def planner(*answers: Any) -> tuple[OllamaPlanner, FakeServer]:
    server = FakeServer(*answers)
    return OllamaPlanner(post=server), server


def test_a_request_no_template_reads_is_planned_by_gemma() -> None:
    llm, server = planner(ollama(FIRST_HALF_FACES))

    result = plan_request("hide everyone's face in the first part", llm=llm)

    assert isinstance(result, Plan)
    assert [c.tool for c in result.calls] == ["find_objects", "resolve_time", "add_mask"]
    assert result.calls[2].args["targets"] == {"$ref": "s1"}
    ((url, body, _),) = server.requests
    assert url == "http://localhost:11434/api/chat"
    assert body["model"] == "gemma4:e4b"
    assert body["stream"] is False
    assert body["format"] == reply_schema(TOOLS)
    assert body["messages"] == [
        {"role": "system", "content": system_prompt(TOOLS)},
        {"role": "user", "content": "Request: hide everyone's face in the first part"},
    ]


def test_known_commands_never_reach_the_llm() -> None:
    llm, server = planner()

    assert isinstance(plan_request("blur faces", llm=llm), Plan)
    assert server.requests == []


def test_gemma_can_ask_instead_of_planning() -> None:
    question = "Who should I blur? I can blur faces, people or license plates."
    llm, _ = planner(ollama({"clarify": question, "calls": []}))

    result = plan_request("blur him", llm=llm)

    assert isinstance(result, Clarify)
    assert result.question == question
    assert result.reason == "the LLM asked"


def test_an_invalid_plan_is_retried_once_with_the_error_and_the_rejected_reply() -> None:
    bad = {"clarify": None, "calls": [{"step_id": "s1", "tool": "mute", "args": {"loud": 1}}]}
    llm, server = planner(ollama(bad), ollama(FIRST_HALF_FACES))

    result = plan_request("hide everyone's face in the first part", llm=llm)

    assert isinstance(result, Plan)
    retry = server.requests[1][1]["messages"][1]["content"]
    assert "Your previous reply was:\n" + json.dumps(bad) in retry
    assert "It was rejected:" in retry


def test_a_plan_invalid_twice_gets_a_question() -> None:
    bad = {"clarify": None, "calls": [{"step_id": "s1", "tool": "mute", "args": {"loud": 1}}]}
    llm, server = planner(ollama(bad), ollama("not json at all"))

    result = plan_request("hide everyone's face in the first part", llm=llm)

    assert isinstance(result, Clarify)
    assert result.reason.startswith("LLM plan invalid twice")
    assert len(server.requests) == 2


def test_a_server_that_is_down_asks_the_user_to_retry(caplog: pytest.LogCaptureFixture) -> None:
    llm, _ = planner(LlmError("can't get an answer from Ollama"))

    result = plan_request("hide everyone's face in the first part", llm=llm)

    assert isinstance(result, Clarify)
    assert result.reason == "LLM call failed"
    assert "Try again" in result.question
    assert "LLM planner failed" in caplog.text  # logged, never skipped silently


@pytest.mark.parametrize(
    "reply",
    [
        {"error": "model 'gemma4:e4b' not found, try pulling it first"},
        {"done": True},  # no message
        ollama("{", done_reason="length"),
    ],
)
def test_a_broken_answer_is_a_provider_error(reply: dict[str, Any]) -> None:
    llm, _ = planner(reply)

    with pytest.raises(LlmError):
        llm.plan("anything", TOOLS, None)


def test_http_failures_become_llm_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def refused(*_: Any, **__: Any) -> None:
        raise urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))

    monkeypatch.setattr("urllib.request.urlopen", refused)
    with pytest.raises(LlmError, match="Is it running"):
        post_json("http://localhost:11434/api/chat", {}, 1.0)

    def not_found(*_: Any, **__: Any) -> None:
        raise urllib.error.HTTPError(
            "http://x/api/chat", 404, "Not Found", {}, io.BytesIO(b'{"error":"no model"}')
        )

    monkeypatch.setattr("urllib.request.urlopen", not_found)
    with pytest.raises(LlmError, match="HTTP 404.*no model"):
        post_json("http://localhost:11434/api/chat", {}, 1.0)


def test_a_bug_in_the_client_is_not_hidden() -> None:
    llm, _ = planner(KeyError("bug"))

    with pytest.raises(KeyError):
        plan_request("hide everyone's face in the first part", llm=llm)


def test_parse_reply() -> None:
    assert parse_reply('{"clarify": " which one? ", "calls": []}') == {"question": "which one?"}
    # Asking wins over a plan sent alongside it; nulls are dropped so defaults apply.
    assert parse_reply('{"clarify": "which?", "calls": [{"tool": "undo"}]}') == {
        "question": "which?"
    }
    assert parse_reply(
        '{"clarify": null, "calls": [{"step_id": "s1", "tool": "mute",'
        ' "args": {"time_range": null, "speaker": null}}]}'
    ) == {"calls": [{"step_id": "s1", "tool": "mute", "args": {}}]}
    assert "invalid_reply" in parse_reply("[]")
    assert "invalid_reply" in parse_reply("nope")


def test_the_prompt_and_schema_cover_every_tool_in_the_registry() -> None:
    prompt = system_prompt(TOOLS)
    schema = reply_schema(TOOLS)
    for name in TOOLS:
        assert f"- {name}(" in prompt
    calls = schema["properties"]["calls"]["items"]["anyOf"]
    tools = {c["properties"]["tool"]["enum"][0] for c in calls}
    assert tools == set(TOOLS)
    assert "face, person, license_plate" in prompt


def test_the_planner_llm_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("VIBE_PLANNER_LLM", "VIBE_PLANNER_URL", "VIBE_PLANNER_MODEL"):
        monkeypatch.delenv(name, raising=False)
    assert config.planner_llm() is None
    assert config.planner_url() == "http://localhost:11434"
    assert config.planner_model() == "gemma4:e4b"
    for value, expected in [("off", None), ("Gemma", "gemma"), ("gemma4-e4b", "gemma")]:
        monkeypatch.setenv("VIBE_PLANNER_LLM", value)
        assert config.planner_llm() == expected
    monkeypatch.setenv("VIBE_PLANNER_LLM", "claude")
    with pytest.raises(ValueError, match="gemma"):
        config.planner_llm()
