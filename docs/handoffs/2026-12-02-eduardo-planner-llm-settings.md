---
author: eduardo
date: 2026-12-02
branch: eduardo/planner-llm-settings
features: [R-1b]
base: v0.6.0 @ 0835bc6
head: fc2b871
status: ready for review
---

# Planner LLM and Settings page on main, with a per-project cloud opt-in (D-031)

> **Heads-up: shared files.** Not posted to the team chat yet; the text to post is in the "Team heads-up" section of PR #98. This branch changes:
> - **API routes:** `GET`/`PUT /api/settings`, `GET`/`PUT /api/projects/{id}/cloud`; the chat route uses the planner chosen in Settings. `openapi.json` and `frontend/src/api/` updated.
> - **Storage layout:** `data/settings.json` and `projects/<id>/cloud.json` (new files only).
> - **Dependencies:** the `llm` extra in `backend/pyproject.toml`, `backend/uv.lock`, and `.env.example`.
> - **Planner:** `agent/planner.py`, `agent/llm.py`, `agent/models.py`, `vibe/settings.py` (now listed in `HANDOFF.md`'s Shared files).

PR: #98. Takes over two pieces of work that had stalled: Paul's R-1b planner code on `paul/r1b-planner-llm` (no PR; see his entry `docs/handoffs/2026-11-17-paul-r1b-planner-llm.md` on that branch) and Luis's Settings page in #86, which was stacked on Paul's branch. Both are rebuilt here on today's main instead of merged, because Paul's branch started 269 commits behind. Their code is credited with `Co-authored-by` in the commits. #86 is closed, with a comment pointing to #98 (it can be reopened).

## What changed
- **Planner LLM** (`backend/src/vibe/agent/`):
  - From Paul's branch: `providers.py` (Claude, OpenAI-compatible, Gemini, Ollama adapters), `llm.py` (reply schema, prompt, `SchemaPlanner`), `grounding.py` (a cut or keep at a time the user didn't give comes back as a question), and the `plan_with_llm` hook in `planner.py`. The benchmark (`agent/bench/`) and his research-doc changes stay on his branch.
  - New `models.py`: the models the app offers. Local on Ollama: Gemma 4 E4B / 12B, Qwen3.5 4B / 9B. Cloud with the user's key: Claude Opus / Sonnet / Haiku 5.5, GPT-5.6 Terra, Gemini 3.5 Flash-Lite. `VIBE_PLANNER_LLM=claude` (the earlier Claude planner's value) is an alias for `opus-5-5`.
  - Claude gets the reply schema in the system prompt instead of as structured output, since the schema has 36 `anyOf` unions and Claude's structured output takes 16 (as in R-1b's Claude run).
  - F-43's `count: int | "all"` becomes `enum: ["all"]` in the schema, since not every provider takes `const`.
- **Settings** (`backend/src/vibe/settings.py`, `data/settings.json`, mode 600): the planner, the description judge, the Ollama server and the Anthropic / OpenAI / Google keys. Read on every request; nothing writes `os.environ`. **The environment wins**: a value in `.env` is used as is, shown read-only, and the page can't change it (422).
- **Per-project cloud opt-in (D-017, D-031)**: `projects/<id>/cloud.json`, off by default. A cloud planner or cloud description judge is used only in a project that opted in; elsewhere the chat says why ("this project hasn't allowed cloud models…") and nothing leaves the machine. Template requests keep working either way. `VIBE_VLM_ALLOW_CLOUD` now only applies to the CLI.
- **Description judge**: `vlm.py` / `describe.py` take the model, server, keys and the project's opt-in from Settings (`execute.py` builds it per project). With `VIBE_BACKEND=stub` it is still the colour judge, whatever is chosen.
- **Routes**: `GET`/`PUT /api/settings` (keys write-only: set or not, source, last four characters) and `GET`/`PUT /api/projects/{id}/cloud`. A change that can't work (unknown model, no key, no SDK, bad URL, a value `.env` sets) is a 422 and nothing is saved.
- **Frontend**: `SettingsDialog` (gear in the header, on the start screen and in the editor), restyled for Darkroom. The project's consent box comes first; cloud choices and key fields stay locked until it's on. On the start screen it says to open a project.
- **Dependencies**: a new `llm` extra (`anthropic`, `openai`, `httpx`). `.env.example` at the repo root.
- **Docs**: D-031 in `docs/ARCHITECTURE.md` (D-023 superseded, D-017 points to it), shared files in `HANDOFF.md`, a Sprint 7 row in `docs/ROADMAP.md`.

## How to check it
- `cd backend && uv run pytest`: **3046 passed, 2 skipped** (re-run at `fc2b871`, 2026-12-02, macOS arm64). `uv run ruff check`, `ruff format --check` and `python -m vibe.api --check` are clean.
- `uv run --extra llm pytest tests/agent/test_providers.py` runs the adapter tests against the real SDKs (most skip without the extra).
- `cd frontend && npm test`: **229 passed** (8 new for the dialog; re-run at `fc2b871`). `npm run typecheck`, `npm run lint` and `npm run build` are clean.
- In the browser (stub backend, `npm run dev`): the start screen shows cloud choices and keys locked; in a project, ticking the opt-in unlocks them and writes `cloud.json`, unticking locks them again and removes it. No console errors.
- To try a planner: `cd backend && uv sync --inexact --extra llm`, restart the backend, open a project, pick a model in Settings (and allow cloud models for a cloud one), then type something the templates don't read, e.g. "make it silent please".

## Not tested
- **No real plan from any model yet.** Every test uses fake providers. One run with the Anthropic key in my `.env` reached Anthropic and got `401 invalid x-api-key`, so the request path, the opt-in gate and the error reply work, but not Claude's answer. The schema-in-prompt path for Claude is untested against the API.
- No local model run: Ollama is installed here but has no models pulled.
- The planner has never been scored on main's 19 tools (R-1b scored 12), so D-023's quality numbers don't carry over as measured.

## Decisions made
- **D-031** (Accepted, eduardo): paid models allowed with the user's own key; every cloud model, the text-only planner included, needs the project's opt-in, which is stricter than D-017 for text.
- `settings.json` lives in the data folder, not in `.env`, so the page never edits a file people keep by hand.
- The SDKs are an optional extra, like the other optional pieces, so CI and teammates who don't use a cloud model don't install them.

## Next steps
- **Before merging #98:** run one real request with a valid key (Claude or OpenAI) or after `ollama pull gemma4:e4b` (a 6.6 GB download), and note the result in the PR. The Anthropic key in eduardo's `.env` was rejected (401).
- Post the shared-files heads-up (text in PR #98's description), then get one approving review.
- Re-run R-1b's benchmark on main's 19 tools if the planner's quality numbers matter for the demo.

## Gotchas
- **Run `uv sync --inexact --extra llm` once** (backend/). Without it, picking a cloud model in Settings is refused with that command, and local planners need `httpx` (already in the dev group).
- `.env` wins over Settings: if your `.env` sets `VIBE_PLANNER_LLM` or a key, the page shows it read-only. Remove it from `.env` to choose on the page.
- The opt-in is per project: a project made before this has none, so cloud models are off there until someone allows them.
