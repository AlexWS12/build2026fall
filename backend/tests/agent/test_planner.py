"""F-05 exit check: plain requests become valid tool calls or a clarify reply, offline, no GPU."""

import json
import socket
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from vibe.agent import Clarify, LlmError, Plan, PlanError, Turn, plan_request, validate_plan
from vibe.agent.planner import HISTORY_TURNS, LlmUnreachable
from vibe.toolbox import TOOLS, ToolSpec

REQUEST_SET = json.loads((Path(__file__).parent / "requests_draft.json").read_text())["requests"]


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("the planner tried to use the network")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


@pytest.mark.usefixtures("no_network")
@pytest.mark.parametrize("case", REQUEST_SET, ids=[c["request"] for c in REQUEST_SET])
def test_request_set_gives_valid_plans_or_clarify(case: dict[str, Any]) -> None:
    result = plan_request(case["request"])

    if case["expect"] == "clarify":
        assert isinstance(result, Clarify), f"expected clarify, got {result!r}"
        assert result.question
        return
    assert isinstance(result, Plan), f"expected a plan, got {result!r}"
    assert validate_plan(result, TOOLS) == []
    assert [c.model_dump() for c in result.calls] == case["calls"]


def test_request_set_covers_both_outcomes() -> None:
    outcomes = {c["expect"] for c in REQUEST_SET}

    assert outcomes == {"plan", "clarify"}
    assert len(REQUEST_SET) >= 20


@pytest.mark.parametrize(
    ("text", "hint"),
    [
        ("cut it", "0:10 to 0:20"),
        ("mute 0:20 to 0:10", "before"),
        ("reduce the noise for a bit", "reduce the noise"),
        ("denoise it somewhat", "reduce the noise"),
        ("cut the noise from 0:10 to 0:20", "or cut that part out"),
        ("keep it", "Which part should I keep"),
        ("keep only", "Which part should I keep"),
        ("only keep it", "Which part should I keep"),
        ("keep 0:10 to 0:20 and keep 0:30 to 0:40", "Which part should I keep"),
        ("keep the noise down", "reduce the noise"),
        ("keep only the voices for a bit", "keep only the voices"),
        ("isolate the voices somewhere", "keep only the voices"),
        ("keep only the dialogue from 0:30 to 1:00", "or keep only that part"),
        ("keep the speaker from 0:10 to 0:20", "Which part should I keep"),
        ("cut the tapping from 0:10 to 0:20", "or cut that part out"),
        ("keep everything except 0:10 to 0:20", "cut 0:10 to 0:20"),
        ("keep all but the first 10 seconds", "cut 0:10 to 0:20"),
        ("keep it without 0:10 to 0:20", "cut 0:10 to 0:20"),
        ("don't keep 0:10 to 0:20", "cut 0:10 to 0:20"),
        ("do not keep 0:10 to 0:20", "cut 0:10 to 0:20"),
        ("keep the whole video except 0:10 to 0:20", "cut 0:10 to 0:20"),
        ("keep it all except the intro", "cut 0:10 to 0:20"),
        ("keep all of it but 0:10 to 0:20", "cut 0:10 to 0:20"),
        ("keep everything apart from the intro", "cut 0:10 to 0:20"),
        ("only keep the part without the intro", "cut 0:10 to 0:20"),
        # A "but" or "not" later in the request isn't about what to keep.
        ("keep 0:10 to 0:20 but not the faces", "Which part should I keep"),
        ("keep the good part, not sure where it starts", "Which part should I keep"),
        # A sound word after a visual or mute verb isn't a request to reduce the noise.
        ("mute the typing", "say 'remove the typing'"),
        ("silence the computer fans", "Muting silences everything"),
        ("blur the ceiling fan", "Who or what should I hide"),
        ("mute the sounds from 0:10", "What should I mute"),
        (
            "remove the noise for the first half and keep the voices for the first half",
            "or keep only that part",
        ),
        ("undo the blur", "say 'undo'"),
        ("undo and blur faces", "say 'undo'"),
        ("redo the blur", "say 'redo'"),
        ("undo the last few edits", "'undo the last 3 edits'"),
    ],
)
def test_clarify_question_tells_the_user_what_to_say(text: str, hint: str) -> None:
    result = plan_request(text)

    assert isinstance(result, Clarify)
    assert hint in result.question


# --- LLM slot (R-1 plugs a real model in here) --------------------------------------------

GOOD_PLAN = {"calls": [{"step_id": "s1", "tool": "mute", "args": {}}]}
BAD_PLAN = {"calls": [{"step_id": "s1", "tool": "explode", "args": {}}]}


class FakeLlm:
    """Returns canned plans in order and records the error it was shown each time."""

    def __init__(self, *replies: Mapping[str, Any]) -> None:
        self.replies = list(replies)
        self.errors_seen: list[str | None] = []
        self.histories: list[tuple[Turn, ...]] = []

    def plan(
        self,
        request: str,
        tools: Mapping[str, ToolSpec],
        error: str | None,
        history: Sequence[Turn] = (),
    ) -> Mapping[str, Any]:
        self.errors_seen.append(error)
        self.histories.append(tuple(history))
        return self.replies.pop(0)


def test_plain_requests_never_reach_the_llm() -> None:
    llm = FakeLlm()

    result = plan_request("blur faces", llm=llm)

    assert isinstance(result, Plan)
    assert llm.errors_seen == []


def test_llm_plan_is_used_when_no_template_matches() -> None:
    llm = FakeLlm(GOOD_PLAN)

    result = plan_request("make him quieter", llm=llm)

    assert isinstance(result, Plan)
    assert llm.errors_seen == [None]


def test_invalid_llm_plan_is_retried_once_with_the_error() -> None:
    llm = FakeLlm(BAD_PLAN, GOOD_PLAN)

    result = plan_request("make him quieter", llm=llm)

    assert isinstance(result, Plan)
    assert llm.errors_seen[0] is None
    assert "explode" in (llm.errors_seen[1] or "")


@pytest.mark.parametrize("second", [BAD_PLAN, {"not": "a plan"}])
def test_two_invalid_llm_plans_give_clarify(second: Mapping[str, Any]) -> None:
    llm = FakeLlm(BAD_PLAN, second)

    result = plan_request("make him quieter", llm=llm)

    assert isinstance(result, Clarify)
    assert len(llm.errors_seen) == 2


def test_a_question_from_the_llm_goes_to_the_user_without_a_retry() -> None:
    llm = FakeLlm({"clarify": "Which person do you mean?"})

    result = plan_request("make him quieter", llm=llm)

    assert result == Clarify(question="Which person do you mean?", reason="LLM asked")
    assert llm.errors_seen == [None]


def test_a_null_question_next_to_a_plan_is_ignored() -> None:
    llm = FakeLlm({"clarify": None, **GOOD_PLAN})

    result = plan_request("make him quieter", llm=llm)

    assert isinstance(result, Plan)


def test_the_llm_gets_the_latest_earlier_turns_oldest_first() -> None:
    llm = FakeLlm(GOOD_PLAN)
    turns = [Turn(request=f"request {i}", reply=f"reply {i}") for i in range(HISTORY_TURNS + 2)]

    plan_request("make him quieter", llm=llm, history=turns)

    assert llm.histories == [tuple(turns[-HISTORY_TURNS:])]


def test_the_retry_gets_the_history_too() -> None:
    llm = FakeLlm(BAD_PLAN, GOOD_PLAN)
    turns = [Turn(request="blur faces", reply="Blurred 2 faces.")]

    plan_request("make him quieter", llm=llm, history=turns)

    assert llm.histories == [tuple(turns), tuple(turns)]


def test_templates_ignore_the_history() -> None:
    llm = FakeLlm()

    result = plan_request("blur faces", llm=llm, history=[Turn("mute it", "Muted.")])

    assert isinstance(result, Plan)
    assert llm.histories == []


class FailingLlm:
    def plan(
        self,
        request: str,
        tools: Mapping[str, ToolSpec],
        error: str | None,
        history: Sequence[Turn] = (),
    ) -> Mapping[str, Any]:
        raise LlmError("provider is down")


def test_llm_error_gives_clarify_and_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    result = plan_request("make him quieter", llm=FailingLlm())

    assert isinstance(result, Clarify)
    assert result.reason == "LLM call failed"
    assert "provider is down" in caplog.text


class UnreachableLlm:
    def plan(
        self,
        request: str,
        tools: Mapping[str, ToolSpec],
        error: str | None,
        history: Sequence[Turn] = (),
    ) -> Mapping[str, Any]:
        raise LlmUnreachable("ollama:x: connection refused", server="the local model (Ollama)")


def test_a_model_server_that_isnt_answering_is_named_in_the_reply() -> None:
    """Dry run 3, bug 7: Ollama down gave "I couldn't plan that right now" with no reason."""
    result = plan_request("make it better", llm=UnreachableLlm())

    assert isinstance(result, Clarify)
    assert result.reason == "LLM call failed"
    assert result.question.startswith("The local model (Ollama) isn't answering")
    assert "Settings" in result.question


def test_templates_still_plan_when_the_model_server_is_down() -> None:
    assert isinstance(plan_request("blur faces", llm=UnreachableLlm()), Plan)


def test_clarify_reason_keeps_both_llm_failures() -> None:
    result = plan_request("make him quieter", llm=FakeLlm(BAD_PLAN, {"not": "a plan"}))

    assert isinstance(result, Clarify)
    assert "explode" in result.reason
    assert "not a valid plan" in result.reason


class BuggyLlm:
    def plan(
        self,
        request: str,
        tools: Mapping[str, ToolSpec],
        error: str | None,
        history: Sequence[Turn] = (),
    ) -> Mapping[str, Any]:
        raise KeyError("bug in the adapter")


def test_a_bug_in_the_llm_adapter_is_not_hidden_as_try_again() -> None:
    with pytest.raises(KeyError):
        plan_request("make him quieter", llm=BuggyLlm())


def test_only_part_timed_has_its_own_clarify_reason() -> None:
    result = plan_request("blur faces and mute 0:10 to 0:20")

    assert isinstance(result, Clarify)
    assert result.reason == "only part of the request has a time"


def test_unusable_time_keeps_the_time_reason() -> None:
    result = plan_request("cut 10 to 20")

    assert isinstance(result, Clarify)
    assert result.reason == "time range can't be used"
    assert "seconds or minutes" in result.question


NO_RESOLVE_TIME = {name: spec for name, spec in TOOLS.items() if name != "resolve_time"}
"""Like a real registry (F-06) that dropped or renamed a tool the templates use."""


def test_template_plan_rejected_by_another_registry_asks_instead_of_crashing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    result = plan_request("blur faces for the first half", registry=NO_RESOLVE_TIME)

    assert isinstance(result, Clarify)
    assert "resolve_time" in caplog.text


def test_template_plan_rejected_by_another_registry_goes_to_the_llm() -> None:
    llm = FakeLlm(GOOD_PLAN)

    result = plan_request("blur faces for the first half", registry=NO_RESOLVE_TIME, llm=llm)

    assert isinstance(result, Plan)
    assert llm.errors_seen == [None]


def test_template_plan_rejected_by_the_draft_registry_is_a_parser_bug(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("vibe.agent.planner.validate_plan", lambda plan, registry: ["broken"])

    with pytest.raises(PlanError):
        plan_request("blur faces")
