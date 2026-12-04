---
author: eduardo
date: 2026-12-02
branch: eduardo/fix-planner-history
features: [R-1b]
base: main @ 4d4f9a6
head: (see the PR)
status: ready for review (heads-up not posted yet)
---

# Fix: the planner LLM now sees the chat so far, so it can follow up

> **Shared files changed, heads-up needed:** the planner (`agent/planner.py`, `agent/llm.py`), which `HANDOFF.md` lists as shared.
> - `LlmPlanner.plan` takes a new optional `history` argument. Every fake planner in the tests was updated; anyone with a planner on a branch adds `history: Sequence[Turn] = ()`.
> - `plan_request` and `plan_with_llm` take an optional `history`. Leaving it out works as before.
> - The system prompt has a new rule 9 (follow-ups), and the pointing rule is now rule 10, so the prompt bytes change for R-1b's benchmark.
>
> The contract, the API routes, `openapi.json`, storage and dependencies are unchanged. **Feature freeze:** this is a bug fix.

Follows [the planner LLM and Settings entry](2026-12-02-eduardo-planner-llm-settings.md).

## The bug
The chat route sent only the current message to the planner LLM. Each call was one user message, `Request: <text>`, with nothing from earlier turns. So a follow-up ("do the same for the second half", or an answer to the model's own question) reached the model with no context, and it could only guess or ask again.

## What changed
- **API** (`api/projects.py`): `_chat_turns` reads the project's `chat.jsonl` (the latest record per request, as `GET /messages` does). The request route passes those turns to `plan_request`. It reads them only when there's a planner LLM, and only turns before the current request.
- **Planner** (`agent/planner.py`): a new `Turn(request, reply)`. `plan_request` keeps the latest `HISTORY_TURNS` (6, not measured) and passes them to the LLM, including on the retry. The templates still read each request on its own.
- **LLM** (`agent/llm.py`):
  - `user_message` puts the turns before the request, under "Earlier in this chat, oldest first (already handled)", as `User: …` / `You replied: …` lines.
  - They go in the user message rather than as separate chat messages. That way all four providers get the same text with no adapter changes, and the system prompt stays cacheable.
  - New rule 9 tells the model to use the turns to read a follow-up, but to plan only the new request and never repeat earlier edits unless asked.
- **Grounding** (`plan_with_llm`): a time the user wrote in an earlier request now counts as given. For example, the user says "cut 0:30 to 0:50 and blur faces", then answers the question with "just the cut". A time that only the agent said (in its own reply) still counts as invented and is asked about.

## How to check it
```bash
cd backend && uv run pytest -q   # 3202 passed, 2 skipped
uv run ruff check src tests
```
New tests:
- `tests/agent/test_planner.py`: the last 6 turns, oldest first; the retry gets them too; templates ignore them.
- `tests/agent/test_llm.py`: the message layout on both attempts; with no history the message is unchanged.
- `tests/agent/test_grounding.py`: a time from an earlier request counts as given; a time only the agent said doesn't.
- `tests/test_api_settings.py`: through the chat route with a fake cloud model, the second and third requests carry the earlier turns and replies.

## What works / what doesn't
- **Works (tests only, fake providers):** the turns reach the provider in order, on every attempt, from the real chat route.
- **Not tested with a real model.** I haven't checked that Gemma 4 E4B (Ollama) or Gemini actually reads a follow-up better with this. The prompt change hasn't been run through R-1b's benchmark either.
- **Not done:** "make it pixelate instead" plans a new pixelate mask. It doesn't change the earlier blur, because no toolbox tool edits an earlier op. Undone requests still appear in the history, with the reply they had at the time.

## Next steps
- Post the heads-up, then open the PR.
- Try a few follow-ups on a real planner model (local Gemma or Gemini with the opt-in), and run R-1b's benchmark to see that the prompt change didn't hurt single requests.
