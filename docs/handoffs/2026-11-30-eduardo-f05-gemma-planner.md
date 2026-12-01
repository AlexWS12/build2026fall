---
author: eduardo
date: 2026-11-30
branch: eduardo/f05-gemma-planner
features: [F-05]
base: v0.6.0 @ a13b1b8
head: d7b1b9b
status: in progress
---

# F-05 follow-up: Gemma 4 E4B on Ollama plans the requests no template reads (D-023), but the exit check hasn't passed yet

> **Shared file changed, heads-up needed:** `backend/src/vibe/config.py` gets `VIBE_PLANNER_LLM`, `VIBE_PLANNER_URL` and `VIBE_PLANNER_MODEL`. No contract, toolbox, route or dependency changes: the chat route's request and reply are the same.
>
> It's a feature, so the PR waits until after the 12-04 demo (Sprint 7 freeze).

## What changed
- **`agent/llm.py` (new), `OllamaPlanner`:**
  - It implements the planner's `LlmPlanner` slot with R-1b's prompt, few-shot examples and a reply schema built from the registry. These are the ones D-023's numbers were measured with (`paul/r1b-planner-llm`).
  - It sends them to Ollama's `/api/chat` with `format` set to the schema, thinking off and `num_ctx` 4096.
  - It uses only the standard library's HTTP, so no new dependency. The model sees the request text and the tool list, never media.
  - Server errors, HTTP errors and broken replies raise `LlmError`.
- **`agent/planner.py`:** the LLM may answer `{"question": ...}`, which becomes a `Clarify`, the same as a template asking.
- **`api/projects.py`:** the chat route passes `_planner_llm()` to `plan_request`. Templates still go first, so known commands stay instant and offline. A bad setting logs a warning and plans with templates only.
- **`config.py`:**
  - `VIBE_PLANNER_LLM`: `gemma` (or `gemma4-e4b`), or unset/`off`, the default (templates only, no network).
  - `VIBE_PLANNER_URL`: default `http://localhost:11434`.
  - `VIBE_PLANNER_MODEL`: default `gemma4:e4b`.
- **Tests:** `tests/agent/test_llm.py` (stub HTTP: valid plan, invalid plan retried once, provider errors, a question reply) and route tests in `tests/test_api_projects.py`. No GPU or network needed.
- Rebased today onto `main` at `a13b1b8` (it was 54 behind). There were no conflicts.

## How to check it
```bash
cd backend && VIBE_BACKEND=stub uv run pytest --ignore=tests/benchmark -q   # 2303 passed, 1 skipped (at d7b1b9b, macOS)
```
**Exit check through the real chat route** (`POST /api/projects/{id}/requests`, FastAPI `TestClient` in process, a fresh project per request on a generated 90 s test-pattern clip with a tone, `VIBE_PLANNER_LLM=gemma`). It ran on an Apple M2 MacBook Pro with **8 GB RAM**, Ollama 0.40.19 and `gemma4:e4b` pulled that day.

The requests came from R-1b's `requests_llm.json` (all expecting a plan, none read by today's templates), plus one that should get a question:
- "get rid of the first ten seconds"
- "take out 0:10-0:20 and also 1:00-1:10"
- "kill the audio"
- "make the audio less noisy"
- "cut from one minute to one fifteen"
- "make it look like an old film" (should be a question)

| Case | Result |
|---|---|
| Ollama up, `gemma4:e4b` | **Not planned: Ollama refused to load the model** ("model requires 8.8 GiB but only 4.8 GiB are available"). Every request got HTTP 200 with "I couldn't plan that right now. Try again…", and the timeline was unchanged. The error is logged with the full Ollama message. |
| No server (`VIBE_PLANNER_URL=http://127.0.0.1:9`) | The same retry reply and an unchanged timeline. The log says "can't get an answer from Ollama … Is it running?". A templated request in the same run ("mute 0:10 to 0:20") was applied normally. |
| `VIBE_PLANNER_LLM=gemmma` (typo) | The log says "must be one of gemma or off … planning with templates only". The user gets the templates-only reply ("I couldn't turn that into an edit yet…"). |
| Unset (default) | Templates only, no network. |

**So the card's exit check is half met.** The no-server half passes (the app answers and nothing changes). The other half, a request no template reads being planned and applied by Gemma, hasn't been seen on any machine on this branch.

## Decisions made
None. D-023 is followed as written. But see the first gotcha: the tag D-023 names may not be the build it measured anymore.

## Next steps
- **Run the exit check on a machine with the memory for it:** Paul's RTX 4060 Ti, the RTX 5070, or a Mac with 16 GB or more. Use the same requests and record the plans, what got applied and the seconds per request, hardware stated. Any accuracy or latency *number* still has to come from R-1b's script (`python -m vibe.agent.bench`, on `paul/r1b-planner-llm`), not from this check.
- **Pin the model tag.** Find the exact build R-1b measured (Paul's `ollama list` digest) and set `VIBE_PLANNER_MODEL`'s default to a tag that names that quantization, so a later pull can't swap it for a heavier build.
- **Make a misspelled setting visible.** Today it's a log line, and the user just sees templates-only replies. Consider refusing at startup, or saying in the reply that the LLM is off.
- Heads-up in the team chat about the three `VIBE_PLANNER_*` settings in `config.py` before the PR.
- After the freeze: rebase again, run the tests, and open the PR with this entry.

## Gotchas
- **`gemma4:e4b` today isn't what R-1b measured.** R-1b (Nov 17) lists `gemma4:e4b` as a 6.6 GB download using about 3.9 GB of VRAM on an 8 GB card. The tag pulled on Nov 30 with Ollama 0.40.19 is 9.5 GB (`ollama show`: 8.1B parameters, `nvfp4`, vision and audio included) and needs 8.8 GiB to load. On an 8 GB machine it can't load at all, and on the demo GPU it would compete with the vision models. Check the digest before relying on D-023's numbers.
- **Failures look the same to the user.** A model that can't load, a server that's down and a broken reply all show "I couldn't plan that right now. Try again". Only the log says which. Repeated retries won't help when memory is the problem.
- R-1b's request set (`tests/agent/requests_llm.json`) and the bench script are only on `paul/r1b-planner-llm`, not on `main`.
