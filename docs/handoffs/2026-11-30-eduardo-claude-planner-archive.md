---
author: eduardo
date: 2026-11-30
branch: eduardo/claude-planner-archive
features: [F-05]
base: v0.5.0 @ ec9f6a5
head: d3ccc5c
status: done
---

# Archive of the Claude API planner adapter (superseded by D-023, not for merging)

## What changed
- The Claude planner that was only in a local stash (`stash@{0}`, made on `eduardo/f10b-vision`) is now committed here as `d3ccc5c`, so it isn't lost when the stash goes.
- Contents: `ClaudePlanner` in `backend/src/vibe/agent/llm.py` (Claude API with a JSON-schema answer, tool catalogue built from the registry, `args_json` per call, a question when no tool fits), `VIBE_PLANNER_LLM=claude` in `config.py`, the `anthropic` `llm` extra in `pyproject.toml` / `uv.lock`, the chat route passing it to `plan_request` in `api/projects.py`, the planner accepting `{"question": ...}` from the LLM, and tests with a fake client (`tests/agent/test_llm.py`, two in `tests/test_api_projects.py`).
- Same work as `c22572a` on `main`'s history (removed again in `63264ae`), plus the later local edits.

## How to check it
- `cd backend && uv run pytest -q --ignore=tests/benchmark`: 1728 passed, 1 skipped on 2026-11-30 (macOS arm64, no network: the tests use a fake client).
- Not run against the real Claude API in this entry. Using it needs `uv sync --extra llm`, `ANTHROPIC_API_KEY` in `.env` and `VIBE_PLANNER_LLM=claude`.

## Decisions made
- None new. D-023 (Accepted 2026-11-27) rules out paid models, so this is kept for reference only. The planner that will merge is Gemma 4 E4B on Ollama, on `eduardo/f05-gemma-planner`.

## Next steps
- Don't merge or rebase this branch. If the team ever gets an API budget and revisits D-023, start from here, with R-1b's numbers for Claude Opus 5.5 (91% correct, 15 unsafe) in `docs/research/r1-planner-llm.md`.
- The stash entry still exists; drop it once this branch is on origin.

## Gotchas
- The branch is based on `ec9f6a5` (2026-11-27), behind today's `main`: `projects.py` and `test_api_projects.py` conflict with `main` (resolved once on `eduardo/f05-gemma-planner`).
- Its prompt is not the one R-1b benchmarked for Gemma; the Gemma branch uses R-1b's prompt instead.
