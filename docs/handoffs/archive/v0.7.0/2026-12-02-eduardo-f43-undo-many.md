---
author: eduardo
date: 2026-12-02
branch: eduardo/f43-undo-many
features: [F-43]
base: v0.6.0 @ 55538d5
head: 7b728ea
status: ready for review
---

# F-43 follow-up: "undo the last 3 edits" and "undo everything" (and redo) from chat

> **Shared files changed, heads-up needed:** `toolbox/registry.py` and `tools.py`. `undo` and `redo` take a new optional `count`. Leaving it out does what undo did before, so no caller has to change. The contract, the API routes and `openapi.json` are unchanged, and there's no `schema_version` bump.
>
> **Feature freeze:** this is a feature during Sprint 7. Eduardo approved it as sprint lead. `docs/ROADMAP.md` lists Alex as the Sprint 7 lead, so Alex may want to confirm. PR #96.

Builds on F-43's undo/redo (alex, #32; jonathan's history list, #37). Backend and chat only: no API or UI change.

## What changed
- **`undo` / `redo` take `count`** (`toolbox/tools.py`, `registry.py`): a number of 1 or more, or `"all"`. They write that many `undo` / `redo` ops in **one request**. Undo goes newest first; redo brings requests back in the order they come back.
  - Results keep `undone_request_id` / `redone_request_id` (the first request acted on) and add `undone_request_ids` / `redone_request_ids` (all of them, in order).
  - Asking for more than there are is a `ToolError`, and nothing is written: "undo: only 1 edit to undo, not 3", or "redo: only 1 undone edit to redo, not 2". It never undoes fewer than asked without saying so.
  - Bad counts are refused as bad arguments: `0`, a negative number, `2.5`, `"some"` and `null`.
- **Chat** (`agent/templates.py`). These now plan `undo` / `redo` with a `count`:
  - "undo the last 3 edits" and "undo my last two changes" (numbers up to ten work as words);
  - "undo 3 times", "undo 2 edits", "undo twice" and "undo thrice";
  - "undo everything", "undo all", "undo all of it", "undo all my edits" and "undo all of the changes";
  - the same phrasings with "redo".

  A count of 1 plans `{}`, exactly as before. These are still asked about rather than guessed:
  - "the last few edits", since no number is given;
  - "undo the last 3", since 3 of what? It could be seconds;
  - "undo 0 edits";
  - "undo the blur" and "redo the blur", because undo stays linear;
  - "undo everything except the blur".
- **Replies** (`agent/describe.py`): "Undid the last 2 edits.", "Undid all 3 edits.", "Undid the only edit." (for "undo everything" when there's only one), "Brought back all 2 undone edits." and "Brought back 2 undone edits." A single undo or redo says the same as before.
- **Planner question** (`agent/planner.py`): an unclear undo now suggests "'undo', 'undo the last 3 edits' or 'undo everything'".
- **CLI examples:** `undo --args '{"count": 3}'` and `redo --args '{"count": "all"}'`.
- **Docs:** the toolbox table and the undo bullet in `docs/ARCHITECTURE.md`, and a Sprint 7 row in `docs/ROADMAP.md`.

## How to check it
```bash
cd backend && uv run pytest -q   # 2941 passed, 1 skipped (2026-12-02, macOS, stub, at 7b728ea)
uv run pytest -q tests/toolbox/test_tools.py tests/agent tests/test_api_projects.py -k "undo or redo or count"
```
- **CLI**, on a copy of an example timeline:
  ```bash
  cp src/vibe/contract/examples/edit_session.jsonl /tmp/u.jsonl
  uv run python -m vibe.toolbox undo --args '{"count": "all"}' --log /tmp/u.jsonl
  uv run python -m vibe.toolbox redo --args '{"count": "all"}' --log /tmp/u.jsonl
  ```
  The first command undid all 7 requests in one request. The second brought them all back.
- **In the app:** make 2–3 edits, then type "undo the last 2 edits" and "redo everything". `tests/test_api_projects.py::test_undo_and_redo_a_count_from_chat` runs the same thing through the API.
- **The tests can fail:** with the tool changed to ignore `count`, 11 of the new tests fail. Checked, then restored.
- `ruff check`, `ruff format --check` and `python -m vibe.api --check` are clean.

**Not tested:**
- the browser, and the History menu after an undo of several requests (the UI just reads `/history`, so it should list them as undone);
- the LLM planner. It reads the tool list from the registry, so it should see `count`, but it wasn't run.

## Decisions made
- **No contract change.** The fold already accepts one `undo` op after another, as long as each names the newest request still in effect. So "undo 3" is three ordinary `undo` ops in one request. No decisions-log row: this extends D-013 ("undo/redo are appended ops, linear, per request").
- **Refuse rather than undo fewer than asked.** Undo isn't a privacy edit, so the "other edits ask" rule applies: the reply says how many there are.
- **One `count` argument (a number or `"all"`)**, not separate `count` and `all` fields, so the two can't contradict each other.
- **Redo got `count` too.** Without it, reversing "undo everything" would take one Redo per request.

## Next steps
- Post the toolbox heads-up in the team chat.
- Review and merge #96, if the freeze allows it.
- Not done:
  - API `count` on `POST /undo` and `/redo`, and an "Undo back to here" action in the History menu (`HistoryMenu.tsx`). Left out on purpose (backend and chat only).
  - "Undo back to the blur", i.e. undoing up to a named edit.
  - Number words past ten.

## Gotchas
- **An undo of several requests is one request, but it isn't in the history list.** Undo and redo requests aren't listed there, and you can't undo an undo. To reverse "undo the last 3 edits", say "redo the last 3 edits" or "redo everything". A plain "redo" brings back only one.
- **`tests/agent/test_describe.py`'s `said()` helper sends every request as `r_1`,** so several edits made through it count as one request. The count test uses its own helper, which gives each request a new id.
