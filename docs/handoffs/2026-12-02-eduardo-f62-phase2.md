---
author: eduardo
date: 2026-12-02
branch: eduardo/f62-phase2
features: [F-62]
base: main @ cbc591d
head: b2ba82c
status: ready for review (heads-up not posted yet)
---

# Multi-clip projects, phase 2: move, add and remove clips after edits, with undo (D-032)

Follows [phase 1](2026-12-02-eduardo-f62-multi-clip.md).

> **Heads-up: shared files.** Not posted to the team chat yet. This branch changes:
> - **Contract:** new op kinds `add_clip`, `move_clip`, `remove_clip`; `TimelineState.clips` (new optional field); the op log header may list `clips`. **No `schema_version` bump** (new op kinds and an optional field, per the contract's rules). Old code can't read a log that has a clip op in it. Schemas and example states regenerated (`multi_clip_move.jsonl` is new).
> - **API routes:** `PUT /api/projects/{id}/clips` now works after edits and returns `ProjectDetail` (was `ProjectInfo`); new `POST .../clips` and `DELETE .../clips/{clip_id}`. `openapi.json` and `frontend/src/api/` updated.
> - **Storage:** `STORAGE_VERSION` 3 (`ClipRef.segment`, `ProjectInfo.added_clips`), only written when used; `joins.json` per project; `Storage.set_clips` removed.
> - **Analysis:** a multi-clip project is analysed per clip. Its track ids are now `<clip_id>_<track_id>`.

## What changed
- Contract (`contract/ops.py`, `fold.py`, `log.py`, `state.py`): fold keeps the clip order. At a clip op it splits every span painted so far at the clip boundaries and moves each piece with its clip. A removed clip's pieces are dropped, and an added clip comes in unedited. A finite standing rule over pieces that split apart becomes one range from the first piece to the last (more masking, never less). A rule whose clips are all removed goes quiet but can still be removed. Undo skips the op, so everything goes back.
- `video/join.py`: `Canvas` (the project's fixed frame size and rate) and `render_clip` (one clip alone, fitted as a join would fit it: its **segment**).
- `video/clips.py` (new): `segment()` and `project_video()`. The current order's video is joined from segments the first time it's needed and remembered in `joins.json`. The order the project was made with plays `info.video`, as in phase 1.
- Analysis: `modules/vision/cache.py` `detector_tracks()` and `modules/transcribe.py` `project_transcript()` put each clip's results where it plays now. `POST .../analysis` analyses each segment.
- API: every read of the project's video (player, export, frame index, probe, describer, drawn-box following) goes through `project_video`. Clip routes join first, then write the ops, so a failed join leaves the timeline as it was. They're refused (400) while the project has boxes drawn by hand.
- The agent gets the duration and clips from the timeline (`agent/execute.py`).
- Frontend: the Clips lane has move buttons always, a remove button (×) per clip and a "+" to add a clip. The player address carries the clip order (`?order=`), so a move, undo or redo loads the new video. Undo and redo re-read the tracks in a multi-clip project.
- Docs: `docs/ARCHITECTURE.md` (contract rules and file format, Storage, D-032 Proposed, open question narrowed); `docs/ROADMAP.md` F-62 row.

## How to check it
- `cd backend && uv run pytest`: **3136 passed, 2 skipped** (2026-12-02, macOS arm64, at `b2ba82c`). `ruff check`, `ruff format --check`, `python -m vibe.api --check` and `python -m vibe.contract --check` are clean.
  - New tests: `tests/test_contract_clips.py` (fold), the phase 2 part of `tests/test_api_clips.py` (reorder, add and remove after edits, undo, the drawn-box refusal, per-clip tracks and transcript), the canvas and segment tests in `tests/video/test_join.py`, and the storage version 3 tests in `tests/test_storage.py`.
- `cd frontend && npm test`: **247 passed**. `npm run typecheck`, `npm run lint` and `npm run build` are clean.
- In the browser (a branch backend on :8001 with `VIBE_BACKEND=local`, Vite proxied to it), on a project made from three test clips (red 3 s, green 4 s, blue 2 s, each with a tone):
  - "mute the second clip" muted 0:03–0:07.
  - Moving green to the end moved the mute to 0:05–0:09. The lane read red, blue, green, and the player's frames at 1 s, 4 s and 6.5 s were red, blue and green.
  - Analysis ran on all three segments and reported analysed (0 targets: the clips have no people).
  - Undo put the order, the mute and the video back, and the chat said "Undid: move_clip."
  - An export of the order green, blue, red was 9.0 s long, with those colours at 1 s, 5 s and 7.5 s, silent for 0–4 s (green) and with sound after.
  - The test project was deleted afterwards. Its few-KB clip files stay in `data/videos/`, which is shared by hash.

## Not tested / known gaps
- Adding a clip from the UI's "+" in a real browser (the file picker). It's covered by an App test and the API test only.
- Clips with real people: the per-clip track ids and their placement are covered by unit tests with cached tracks, not by a real detector run with masks before and after a move.
- How long joining takes for long clips. Each new order re-encodes during the request, and so does each segment the first time.
- Projects made with phase 1: their analysis of the joined video isn't used any more. They have to be analysed again, and masks on their old track ids hide the whole frame (`no_track`) until they're redone. It's fail-closed, but visible.
- Boxes drawn by hand block clip changes (400) until they can move with clips.
- No chat command moves clips ("move the second clip to the end"). That needs new toolbox tools.
- The project card's "N clips" badge counts the clips the project was made with, not the ones in play now.

## Next
- Post the heads-up above, then review D-032 with the sprint lead and move it from Proposed to Accepted (or change it).
- Move drawn boxes with their clips: store them per clip, like detector tracks.
- Toolbox tools for clip changes from chat.
