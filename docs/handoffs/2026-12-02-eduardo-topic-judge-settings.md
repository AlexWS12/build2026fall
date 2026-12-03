---
author: eduardo
date: 2026-12-02
branch: eduardo/topic-judge-settings
features: [F-21, R-1b]
base: v0.6.0 + 183 @ 4d4f9a6
head: b3aaa65
status: ready for review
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
- Full backend suite `uv run pytest -q --ignore=tests/benchmark`: 3131 passed, 2 skipped; `ruff check` and `ruff format --check` clean. Frontend `npx vitest run`: 258 passed (no frontend changes). All on macOS arm64, at `b3aaa65`.
- In the app: choose a Claude planner in Settings, allow cloud models for the project, transcribe, then ask "mute where they talk about <something said in the clip>". No Ollama model is needed.
- **One real Claude call**, from Python with eduardo's `.env` (planner `opus-5-5` from `VIBE_PLANNER_LLM`, Anthropic key set). Three made-up passages, topic "the hundreds of emails". Claude Opus 5.5 answered `yes / no / yes`, finding both the line that says it and the paraphrase "My inbox is overflowing lately."

## Not tested / known gaps
- **Not tried in the app's chat after the change.** The real call above went through the judge directly, not through a chat request in the browser.
- The quality of any model as a topic judge is still unmeasured (no labelled script).
- The description judge ("the person in red") is unchanged: it still takes its model from Settings' "judge" field, not the planner.
- Claude uses `output_config.format` with `REPLY_SCHEMA` (two arrays, no unions). Only Opus 5.5 was called; Sonnet, Haiku, OpenAI and Gemini were not.

## Decisions made
- **The topic judge follows the planner, not the description judge's setting.** Both read text; the description judge's field is for vision models. No new Settings field or route, so no API or frontend change. Recorded as a sentence under D-031 in `docs/ARCHITECTURE.md`, not a new decision row.
- **Without the opt-in, fall back to this machine instead of refusing.** A template-planned topic request in a project with no opt-in still works on a machine with Gemma pulled; the error only gains a hint when that local judge fails.
- Code generation (F-65) and its planned Claude backend are left to alex's phase 2; the app doesn't call codegen yet.

## Next steps
- Post the shared-files heads-up, and get the sprint lead's OK to merge during the freeze.
- Try a topic request in the app's chat (restart the backend first); only the judge itself was called for real.
- Later, maybe: let Settings pick a separate topic model, if the planner model turns out to be too slow or costly for long transcripts.

## Gotchas
- `VIBE_TOPIC_MODEL` in `.env` overrides Settings, like other environment values. Unset it if you want the Settings planner to judge topics.
- `VIBE_BACKEND=stub` always means keywords, whatever Settings picks (same as the description judge).
- The toolbox CLI (`python -m vibe.toolbox find_topic ...`) doesn't read Settings; it still uses `VIBE_BACKEND` and `VIBE_TOPIC_*`.
- With `VIBE_PLANNER_LLM` set in `.env` (as on eduardo's machine), that's the planner the topic judge uses, since the environment wins in Settings.
