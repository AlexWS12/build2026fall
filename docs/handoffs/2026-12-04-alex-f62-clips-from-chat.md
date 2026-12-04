---
author: alex
date: 2026-12-04
branch: alex/f62-clips-from-chat
features: [F-62]
base: untagged @ f4fdd92
head: 13336cf (the code; this note is the commit after it)
status: ready for review
---

# F-62: move and remove clips from chat, through new toolbox tools the Clips lane uses too (D-036)

Follows Eduardo's [phase 2](2026-12-02-eduardo-f62-phase2.md), whose "Next" asked for toolbox tools for clip changes from chat.

## Shared files changed
Heads-up for the team (alex as lead; the team is inactive today, so this note and the PR are the heads-up):
- **Toolbox (tool names and arguments):** two new edit tools, `move_clip(clip, index)` and `remove_clip(clip)` (`toolbox/registry.py`, `tools.py`). `ToolContext` gets a new optional field, `clip_ids` (`context.py`). No existing tool or argument changed. `tools.DRAWN_BOXES_BLOCK_CLIPS` is the refusal text the API and the CLI share.
- **Planner LLM prompt (`agent/llm.py`):** rule 3 lists the clip phrases `resolve_time` already understood; a new rule 10 covers the clip tools; the pointing rule is now 11. The tool list is generated from the registry, so the two tools are described there too, with the same swap example.
- **API routes:** no route, argument or reply shape changed. `PUT /api/projects/{id}/clips` and `DELETE .../clips/{clip_id}` now write through the new tools (as the user), so their docstrings changed: `openapi.json` and `frontend/src/api/generated/schema.ts` are regenerated. `POST .../clips` still writes an `add_clip` op itself (it needs the uploaded file).
- **Contract:** unchanged. No `schema_version` bump: the ops are D-032's `move_clip` / `remove_clip`.
- **`docs/ARCHITECTURE.md`:** D-036 (Accepted, alex as lead). D-035 is the F-65 `apply_look` decision that landed on `main` today.

## What changed
- **Tools** (`toolbox/tools.py`):
  - `clip` and `index` count from 1 as the user does; -1 is the last. Every call of a request counts clips as they were before the request (`ToolContext.clip_ids`, which the executor fills from the timeline before the plan runs).
  - So "swap clips 1 and 3" is `move_clip(3, 1)` then `move_clip(1, 3)`, and "remove clips 2 and 3" is two removals.
  - A move to where the clip already is writes nothing. That is also the second move when swapping two neighbours.
  - These are `ToolError`s, and nothing is written:
    - a project that is one video;
    - a clip or place the project doesn't have ("there's no clip 5: this project has 3 clips");
    - clip 0;
    - a clip removed earlier in the same request;
    - removing the last clip left.
- **Templates** (`agent/templates.py`), checked before every other template:
  - **Moves:** "move clip 2 to the start / beginning / front / end / back"; "move clip 3 to position 1 / to the second place"; "put the last clip first"; "put clip 1 last"; "make clip 3 the first clip".
  - **Before / after another clip:** "move the second clip after the third", "move clip 4 before clip 2", "move clip 1 after the last clip". The template works out the place in the order after the move.
  - **Swaps:** "swap clips 1 and 3", "swap clip 1 with clip 3", "switch the first and last clips".
  - **Removals:** "remove / delete / take out / drop / get rid of clip 3 (from the project)", "remove the second clip", "remove clips 2 and 3".
  - **Still a cut:** "cut the second clip" cuts that clip's footage, as before.
- **Questions before any LLM runs** (`agent/planner.py`):
  - "move the clip …", "remove the clip", "swap the clips", "reorder the clips" → "Which clip? Say it by its number in the Clips lane …".
  - "add a clip / another video at the end / a photo after clip 2" → adding needs its file, so it's done with the + in the Clips lane.
  - A clip change next to another edit ("move clip 2 first and mute 0:10 to 0:20") → send them separately. Every time in a request is read in the order before it, so the mute would land on the wrong clip. `plan.mixes_clips` refuses such an LLM plan too (`validate_plan`).
- **Replies** (`agent/describe.py`): "Moved clip 3 to the start.", "… to the end.", "… to place 2.", "Swapped clips 1 and 3.", "Removed clip 2, with every edit on it.", and "Clip 1 is already at the start. Nothing was changed."
- **Fail safe** (`agent/heavy.py`, `api/projects.py`, `api/previews.py`):
  - `remove_clip` is previewed (F-44). The preview shows the clip as a cut where it plays now, over the video playing now, and the bar shows the new length.
  - A clip the project doesn't have, or a project that is one video, gets a `clarify` reply, and nothing is written.
- **One write path for the clip safeguards** (`_write_ops` in `api/projects.py`):
  - A chat request, an accepted preview and the clip routes all write through it. Chat requests now dry-run, then write; before, the executor wrote.
  - Ops that change clips are refused while the project has boxes drawn by hand: a `clarify` reply in chat ("This project has boxes drawn by hand …"), 400 from the routes, `not_applied` on an accept.
  - The new order is joined **before** the ops are written. A join that fails gives "I couldn't put the clips together in that order, so nothing was changed." in chat, or a 500 from the routes, and the timeline is untouched.
  - The CLI refuses clip tools on a project with drawn boxes too.
- **Fix found on the way:** previews folded the op log without the project's clips. On a multi-clip project with any clip op in its log (a move, an add, a removal), every later cut or keep preview couldn't fold. Now it uses `log.state()` / `log.clips`. Regression test: `test_a_cut_is_previewed_after_the_clips_moved`.
  - `execute_plan` on an in-memory `OpLog` also kept its clips in the scratch copy (it dropped them before).
- **Frontend** (`state/useSession.ts`, `session.ts`): after a chat request, or an accepted preview, that changed the clip order, the tracks are read again. Undo and redo already did this.
  - Before, a chat move left the old tracks, so the player drew boxes on the wrong clip until a reload.
  - The video and the Clips lane already followed the new timeline: the player's address carries the clip order.

## How to check it
- `cd backend && uv run ruff check && uv run ruff format --check && uv run pytest`: **4013 passed, 10 skipped** (2026-12-04, Windows 11, no GPU, stub backend, rebased on `origin/main` @ f4fdd92). `python -m vibe.api --check` and `python -m vibe.contract --check` are clean.
  - New: `tests/toolbox/test_clip_tools.py`, `tests/agent/test_clip_requests.py`, and the "Clip changes from chat" section of `tests/test_api_clips.py`. That section covers move + undo, swap + one undo, remove preview → accept → undo, reject, out-of-range and single-video clarify, drawn boxes from chat and on accept, a failed join, the Clips lane routes writing through the tools, "add a clip", and the cut preview after a move.
- `cd frontend && npm run gen:api` (no diff), `npm run lint`, `npm run typecheck`, `npm test`, `npm run build`: clean; **333 passed**. New App tests:
  - a chat move reloads the video in the new order and reads the tracks again;
  - a chat mute doesn't read them again;
  - an applied removal reads them again.
  - The two "again" tests fail without the fix.
- Not tried in a real browser. The API tests run the real join on tiny generated clips (ffmpeg), and the frontend is covered by the App tests with a fake API only.

## Decisions made
- D-036 (Accepted, alex as lead): clip tools in the toolbox, superseding the route-only part of D-032; one write helper for the safeguards; a clip change is a request of its own.
- Numbers count clips as they were before the request. "Index" is the place in the order after the move, from 1.

## Not tested / known gaps
- No LLM has been run on the new tools or rule 10. The templates cover the phrasings above, and other wordings go to the planner LLM untested.
- A move whose target is "after the last clip" when the moved clip is itself the last, or "after clip 3" in a 3-clip project for the last clip, gets an odd refusal ("there's no place 4") rather than "it's already there".
- A removal mixed with moves (only an LLM could plan one) previews only the removal as a cut, not the new order. The reply text says what it does.
- If reading the tracks fails after a chat clip move, the request shows as failed, as undo does today, even though the move was written. A reload fixes it.
- Boxes drawn by hand still block every clip change (unchanged from phase 2).

## Next steps
- Move drawn boxes with their clips (D-032's open part), then drop the refusal.
- Run the R-1b planner benchmark with the two new tools, and add clip requests to `requests_draft.json`.
