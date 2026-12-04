"""F-65 phase 2: the planner's generated-look fallback. Off by default, and with it on it never
takes a request the planner already answers (plan diffs over the shared request set and the
demo runbook's phrasings)."""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from vibe.agent import Clarify, Plan, plan_request
from vibe.agent.looks import LOOK_WITH_TIME, asks_for_look
from vibe.agent.planner import GENERIC_QUESTION, NO_TEMPLATE, SELECTION_UNUSED, Turn
from vibe.toolbox import TOOLS, ToolSpec
from vibe.toolbox.generated import APPLY_GENERATED, GENERATED_TOOLS

REQUEST_SET = json.loads(
    (Path(__file__).parent / "requests_draft.json").read_text(encoding="utf-8")
)["requests"]

# The demo runbook's audience phrasings (docs/handoffs/archive/v0.6.0/2026-11-30-alex-demo-dry-
# run.md, "Understood", "Refused politely", "Not supported yet"), plus the demo path's requests.
RUNBOOK = [
    "blur all faces",
    "blur everyone except the person in red",
    "pixelate the person in red for the first half",
    "mute where he says secret",
    "mute 0:08 to 0:10",
    "reduce the background noise",
    "remove the finger tapping and the computer fans",
    "cut 0:02 to 0:04",
    "blur everyone",
    "blur the faces",
    "blur faces in the second half",
    "black box the faces in the second half",
    "pixelate everyone from 5 seconds to 10 seconds",
    "blur all faces from 0:05 to 0:10",
    "mute the first 5 seconds",
    "mute the last 3 seconds",
    "mute the audio",
    "cut the last 5 seconds",
    "cut the first half",
    "keep only 0:05 to 0:10",
    "cut the part where he says secret",
    "mute the word secret",
    "denoise 0:00 to 0:05",
    "isolate the voices from 0:10 to 0:20",
    "undo",
    "redo",
    "cut 0:30 to 0:40",
    "cut 0:00 to 0:20",
    "mute from 0:10 to 0:05",
    "blur the license plates",
    "mute where he says banana",
    "undo the blur",
    "keep only the dialogue from 0:30 to 1:00",
    "asdkjh qwe zzxcv",
    "\U0001f600\U0001f3ac",
    "x" * 5000,
    "mute him",
    "blur the person on the left",
    "blur everyone except me",
    "blur the dog",
    "remove the people in the background",
    "speed it up",
    "add background music",
    "bleep the word password",
    "make it better",
    "silencia los primeros 5 segundos",
    "blur all faces and mute the first 5 seconds",
    "hello",
    "what can you do?",
]

LOOKS = [
    "make it black and white",
    "Make it look like old film.",
    "turn it greyscale please",
    "give it a sepia tint",
    "invert the colors",
    "make the video brighter",
]
"""The requests the fallback is for: the only ones whose answer changes with codegen on."""


def _dump(result: object) -> object:
    return result.model_dump() if isinstance(result, (Plan, Clarify)) else result


ALL = [c["request"] for c in REQUEST_SET] + RUNBOOK


@pytest.mark.parametrize("text", ALL, ids=[t[:40] for t in ALL])
def test_codegen_on_changes_no_plan_the_planner_already_makes(text: str) -> None:
    assert _dump(plan_request(text, codegen=True)) == _dump(plan_request(text))


def test_the_request_sets_include_the_unsupported_look() -> None:
    # The runbook's "Not supported yet" list has it: the one phrasing meant to change.
    off = plan_request("make it black and white")
    assert isinstance(off, Clarify) and off.question == GENERIC_QUESTION
    assert off.reason == NO_TEMPLATE


@pytest.mark.parametrize("text", LOOKS)
def test_off_by_default_a_look_gets_the_old_reply(text: str) -> None:
    result = plan_request(text)
    assert isinstance(result, Clarify)
    assert result.question == GENERIC_QUESTION


@pytest.mark.parametrize("text", LOOKS)
def test_with_codegen_on_a_look_becomes_apply_generated(text: str) -> None:
    result = plan_request(text, codegen=True)
    assert isinstance(result, Plan), result
    assert [c.tool for c in result.calls] == [APPLY_GENERATED]
    assert result.calls[0].args == {"request": text.strip()}


def test_apply_generated_is_not_offered_to_the_planner_llm() -> None:
    assert APPLY_GENERATED not in TOOLS and "apply_look" not in TOOLS
    assert set(GENERATED_TOOLS) == {APPLY_GENERATED, "apply_look"}


@pytest.mark.parametrize(
    "text",
    ["make it black and white for the first half", "sepia from 0:05 to 0:10"],
)
def test_a_look_with_a_time_is_asked_about(text: str) -> None:
    result = plan_request(text, codegen=True)
    assert isinstance(result, Clarify)
    assert result.reason == LOOK_WITH_TIME


def test_a_look_with_a_selection_is_asked_about() -> None:
    result = plan_request("make it black and white", selection=True, codegen=True)
    assert isinstance(result, Clarify)
    assert result.reason == SELECTION_UNUSED


@pytest.mark.parametrize(
    "text", ["speed it up", "add background music", "make it better", "hello", "blur the dog"]
)
def test_only_looks_qualify(text: str) -> None:
    assert not asks_for_look(text)


class _Llm:
    def __init__(self, answer: Mapping[str, Any]) -> None:
        self.answer = answer

    def plan(
        self,
        request: str,
        tools: Mapping[str, ToolSpec],
        error: str | None,
        history: Sequence[Turn] = (),
    ) -> Mapping[str, Any]:
        assert APPLY_GENERATED not in tools
        return self.answer


def test_a_question_from_the_planner_llm_is_kept() -> None:
    llm = _Llm({"clarify": "Which colours do you want?"})
    result = plan_request("make it black and white", llm=llm, codegen=True)
    assert isinstance(result, Clarify)
    assert result.question == "Which colours do you want?"


def test_invalid_llm_plans_fall_back_to_a_look() -> None:
    llm = _Llm({"calls": [{"step_id": "s1", "tool": "make_grey", "args": {}}]})
    result = plan_request("make it black and white", llm=llm, codegen=True)
    assert isinstance(result, Plan)
    assert result.calls[0].tool == APPLY_GENERATED
    off = plan_request("make it black and white", llm=llm)
    assert isinstance(off, Clarify) and off.question == GENERIC_QUESTION
