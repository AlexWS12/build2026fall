---
author: alex
date: 2026-12-04
branch: claude/f42-change-effect-correct-box-2b0e74
features: [F-42]
base: untagged @ 00fa022
head: see the branch's last commit
status: ready for review
---

# F-42 finished: change a selected mask's effect, and move its box on one frame

> **Heads-up (shared files):** two new API routes, `POST /api/projects/{id}/masks/effect` and `POST /api/projects/{id}/masks/correct`, and two new hand-only tools, `set_mask_effect` and `correct_track`, in `HAND_TOOLS` (the planner never gets them). No existing route, tool, op kind or argument changed. No `schema_version` bump: the effect change uses the existing `set_effect` op. `openapi.json` and `frontend/src/api/generated/schema.ts` are regenerated (additions only).

## What changed
- **Change effect.** With a mask selected in the player, the bar under it now has **Blur / Pixelate / Black box** (the current one pressed). A click runs `set_mask_effect` through `POST .../masks/effect` (`{targets, effect}`), a hand edit with its own request id, which writes `set_effect`, one op per masked stretch. Each stretch keeps its padding (never smaller) and its strength while the type stays the same. Refused (400) when the target isn't masked or already has that effect. The selection stays, so you can try another effect. The chat says "Changed the mask on face 1 to a black box. Undo brings the old effect back."
- **Correct a box.** **Move box** pauses the video and opens a box editor on the selected track's box at that frame: drag the box, drag a corner to resize, drag elsewhere to draw it again; arrow keys move it, Shift+arrows resize it. **Save box** calls `POST .../masks/correct` (`{track_id, t, box}`). The server copies the track into `tracks.user.json` (`source: user`, id `<original>.fix_<hex>`) with a `user` keyframe (conf 1) on the frame shown at `t`, replacing any keyframe on that frame. Then `correct_track` moves every mask of the track onto the copy in one request: an `add_mask` per stretch, with that stretch's effect, then a `remove_mask` on the track. Undo moves them back. Esc or Cancel leaves the editor, and Delete does nothing while it's open.
- **Rule for neighbouring frames:** no re-follow. The box moves in a straight line from the keyframe before the correction, to it, and on to the next keyframe (`render/geometry.py`). On a target the detector saw every sampled frame, that fixes about one sampled step around the frame. Past a track's end, or in a gap longer than `MAX_GAP_SECONDS`, the correction holds until the next keyframe. **Fail closed:** the copy is masked over exactly the stretches the track was, so a correction moves where the box is but never unmasks a moment (tested in `test_correct_track_never_unmasks_a_moment`).
- **Names:** a corrected copy keeps the name of the track it corrects ("face 1"), in the lanes, the player and the bars (`trackNames` / `correctedFrom` in `frontend/src/components/timeline.ts`). The header's "Analysed · N targets" doesn't count copies.
- Both new fixes wait while an F-44 preview waits: the server answers 409, and the UI disables the buttons and says "Apply or discard the preview first."
- Docs: an as-built F-42 bullet in `docs/ARCHITECTURE.md` (the old "known limitation" note about confirmations is updated); the F-42 row and a Sprint 7 card in `docs/ROADMAP.md`.

## How to check it
```powershell
cd backend; uv run pytest -q tests/toolbox/test_hand_fixes.py tests/test_api_hand_fixes.py tests/render/test_render_hand_fixes.py
cd frontend; npx vitest run src/components/Player.fixes.test.tsx src/state/session.fixes.test.ts
```
In the app (http mode, an analysed clip): "blur faces", click a mask, then try **Pixelate**, **Black box**, then **Move box**, drag it, **Save box**, then **Undo**.

**Tested on Windows 11, stub backend:**
- Backend `uv run pytest -q --ignore=tests/benchmark`: 3175 passed, 8 skipped, 1 failed. The failure is `tests/test_settings.py::test_saved_settings_are_used_and_the_file_is_private`: it checks POSIX file permissions (`mode & 0o077 == 0`), which Windows reports as `0o666`. It's in files this branch doesn't touch. The 38 new backend tests pass. `ruff check` and `ruff format --check` are clean.
- Frontend `npx tsc -b`, `npx oxlint` clean; `npx vitest run`: 284 passed (19 new).
- **Seen in the built-in browser** (real backend on a spare port, `VITE_API_MODE=http`, a synthetic 6 s H.264 `testsrc2` clip, two face tracks put in the analysis cache by a script): at **1366×768**, selecting a mask showed the bar on one row, inside the player panel. Pixelate and Black box changed the preview mask and wrote a chat note. Move box, a drag, a corner resize, then Save box moved the mask, kept its effect and its "face 1" name, and wrote "Moved the box on face 1 at 0:00. Undo puts it back." Undo put it back ("Undid: a mask, a mask removal."). At **1024×768** the bar wraps to two rows and stays inside the panel (the video shrinks). Black box, Move box, Esc and Save box all worked there. With a cut preview waiting, the bar's buttons were disabled with the hint, and `curl` got 409 from both new routes. **The export** after a correction at 0:00: the corrected box was black on the first frame (mean pixel 0), and the old box's spot was untouched.

**Not tested:** a real detector's tracks (only scripted ones); the mock API (it answers "not available" for both fixes, as it does for the other hand edits); a multi-clip project (F-62: corrections are `user` tracks, so the existing rule refusing clip moves while hand-drawn boxes exist applies to them too); 1920×1080 (not expected to differ, since it's wider than both sizes tested).

## Decisions made
- **A correction is a copy of the track plus a mask swap, not an edit of the track.** Geometry isn't in the op log, so editing a track in place couldn't be undone. With a copy, undo and redo work through the op log like every other edit, and the masked time can't shrink. If the team wants this in the decisions log as a D-entry, it needs the sprint lead's OK (I didn't add one).
- **No re-follow from the corrected frame.** The CPU follower can lose a box quickly (dry-run bug A), it would hold the project for seconds, and it would replace detector keyframes that may be fine. The simplest correct rule is one keyframe with linear interpolation, plus holding it past the track's end.
- **Effect changes keep each stretch's padding**, so pixelating or boxing a padded blur never shrinks it.

## Next steps
- If one-frame corrections feel too short on dense detector tracks, an option is to replace keyframes for ± `HOLD_SECONDS` around the frame, or to re-follow from it with the F-14 follower, capped like F-14's.
- Every correction leaves a copy track in `tracks.user.json`. Undo leaves it unmasked, like an undone F-14 box. A cleanup of unmasked copies could come later. They change nothing in the render, but they show as outlines in Target mode.
- Mask lanes in the timeline are ordered by track id. After a correction, "face 1" can move below "face 2".

## Gotchas
- Track ids stay opaque everywhere except the UI's naming: `.fix_` in an id means "corrected copy of the part before it" (`CORRECTED` in `api/targets.py`, the same constant in `timeline.ts`).
- The box editor starts from the track's raw box (`boxAt`), not the padded mask, so it looks a little smaller than the mask under it. That's the box the server stores.
- `tools.py` already had a helper named `_within` (used by `find_topic`). A second definition silently replaced it, and ruff didn't catch it. The new helper is `_span_within`.
