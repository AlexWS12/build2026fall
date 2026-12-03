---
author: eduardo
date: 2026-12-02
branch: eduardo/topic-judge-settings
features: [F-21, R-1b]
base: v0.6.0 + 183 @ 4d4f9a6
head: see the PR
status: in progress (not tried in the app yet)
---

# "Mute where she talks about X" asks the planner chosen in Settings (Claude included), not only Gemma on Ollama

> **Heads-up: shared files.** Not posted to the team chat yet. This branch changes `backend/src/vibe/settings.py` (listed in `HANDOFF.md`'s Shared files) and how `execute.py` builds the topic judge. No contract, toolbox, route or dependency changes.

Follows [the planner LLM and Settings entry](2026-12-02-eduardo-planner-llm-settings.md) (#98, D-031). The problem it fixes: with Claude chosen in Settings and `VIBE_BACKEND=local`, "mute where they talk about the hundreds of emails" still failed with `model 'gemma4:e4b' not found`. `find_topic`'s judge came from `VIBE_BACKEND` alone and always asked Ollama, whatever Settings said. A laptop that can't run Gemma had no way to search by topic except `VIBE_BACKEND=stub`.

## What changed
- **`modules/topics.py`:** new `ProviderTopicJudge`. It asks any planner provider (`agent/providers.py`) with the same prompt, the same ~1,200-word batches and the same reply parser as `LlmTopicJudge`, plus a JSON Schema for the reply (`REPLY_SCHEMA`). It builds the provider on first use, so a request that never looks for a topic needs neither the SDK nor the key. A provider error or an unreadable reply is a `TopicJudgeError`, never "not about it".
- **`settings.py`:** new `topic_judge_for(storage, project)`, in this order:
  1. `VIBE_BACKEND=stub` gives keywords.
  2. A `VIBE_TOPIC_MODEL` in the environment wins, as every environment value does in Settings.
  3. The planner chosen in Settings, through its provider: a local model on the saved Ollama server, or a cloud model with its key, but **only in a project that allowed cloud models**.
  4. Otherwise, the old `VIBE_BACKEND` judge.

  When the planner is a cloud model and the project hasn't opted in, the transcript stays on this machine. If that local judge then fails, its error adds a sentence saying to allow cloud models in Settings to use the chosen model. A cloud model with no key says "needs an API key for Anthropic: add it in Settings" when asked.
- **`agent/execute.py`:** builds the judge with `topic_judge_for` instead of `topic_judge()`. The toolbox CLI (`python -m vibe.toolbox`) still uses `topic_judge()`, from the environment only.
- **Docs:** D-031's row in `docs/ARCHITECTURE.md` gets a "Topic judge" sentence (no new decision row). Also updated: the `find_topic` paragraph in ARCHITECTURE, the topic-judge line in `README.md`, and a Sprint 7 card in `docs/ROADMAP.md`.

## How to check it
- `cd backend && uv run pytest -q tests/test_settings.py tests/modules/test_topics.py`: 65 passed. The new tests use fake providers and no network.
- Full backend suite `uv run pytest -q --ignore=tests/benchmark`: 3131 passed, 2 skipped (macOS arm64).
- **One real Claude call**, from Python with eduardo's `.env` (planner `opus-5-5` from `VIBE_PLANNER_LLM`, Anthropic key set). Three made-up passages, topic "the hundreds of emails". Claude Opus 5.5 answered `yes / no / yes`, finding both the line that says it and the paraphrase "My inbox is overflowing lately."

## Not tested / known gaps
- **Not tried in the app's chat after the change.** The real call above went through the judge directly, not through a chat request in the browser.
- The quality of any model as a topic judge is still unmeasured (no labelled script).
- The description judge ("the person in red") is unchanged: it still takes its model from Settings' "judge" field, not the planner.
- Claude uses `output_config.format` with `REPLY_SCHEMA` (two arrays, no unions). Only Opus 5.5 was called; Sonnet, Haiku, OpenAI and Gemini were not.

## Next steps
- Try "mute where they talk about the hundreds of emails" in the app (restart the backend first), then commit, push and open a PR.
- Post the shared-files heads-up, and get the sprint lead's OK to merge during the freeze.
