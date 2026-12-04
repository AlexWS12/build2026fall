"""The cloud description judges (Claude, OpenAI) stay behind the D-017 opt-in. These checks
stop before any SDK or network call, so they run with no key and no internet."""

import pytest

from vibe.modules.vision import vlm
from vibe.modules.vision.describe import DescribeError


@pytest.fixture(autouse=True)
def no_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(vlm.CLOUD_OPT_IN, raising=False)


def test_a_claude_judge_needs_the_opt_in() -> None:
    with pytest.raises(DescribeError, match=vlm.CLOUD_OPT_IN):
        vlm.anthropic_judge("claude-opus-5-5")


def test_an_openai_judge_needs_the_opt_in() -> None:
    with pytest.raises(DescribeError, match=vlm.CLOUD_OPT_IN):
        vlm.openai_judge("gpt-5.6-terra")


def test_a_cloud_model_name_is_routed_to_the_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIBE_VLM_MODEL", "claude-opus-5-5")
    with pytest.raises(DescribeError, match=vlm.CLOUD_OPT_IN):
        vlm.vlm_judge("remote")
