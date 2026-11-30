---
author: alex
date: 2026-11-30
branch: alex/demo-fixes
features: [demo]
base: v0.4.0 @ 5abb564
head: cf2c0a1
status: ready for review
---

# Three demo-path bugs from the dry run: clipped hand-edit bars, a silent unplayable video, a raw 502

Fixes bugs 1, 2 and 5 of [2026-11-30-alex-demo-dry-run.md](2026-11-30-alex-demo-dry-run.md). Frontend only; no shared files, contract, API routes or dependencies change.

## What changed
- **Bug 1 (demo blocker): hand-edit bars clipped on short windows.** `Player.module.css`: the video well's minimum height drops from 240 px to 120 px, and every row under the video (the F-42 selection bar, the F-14 Target bar, the clock) is `flex: none`. On a short window the video shrinks instead of pushing Remove blur and Done out of the panel.
- **Bug 2: an undecodable clip showed a grey box.** `Player.tsx`: the `<video>`'s `error` event now shows a message under the player saying the browser can't play this format, with the ffmpeg command to re-encode it as H.264 MP4. Nothing else changes: the upload and the backend are untouched.
- **Bug 5: backend down.** `api/client.ts`: a refused connection, or a 502/503/504 from the dev proxy with no JSON detail, now reads "the editor's server isn't answering" instead of "POST /api/… failed: 502". The server's own `detail` still wins when there is one. `StatusBadge.tsx` re-checks `/api/health` every 10 s, so the badge turns to "unreachable" if the backend stops mid-session (and back to ok when it returns).

- **Bug 7 (alex/demo-polish):** undo/redo notes for hand edits say "Undid: a mask" (and so on for every op kind) instead of "add_mask". The history menu's "Hand edit: add mask" labels are unchanged.
- **Bug 9:** a failure note gets a full stop before "Nothing was changed." when the server's message has none (`ChatPanel.tsx`).
- **Bug 8 (alex/export-issue-names):** the export's "spots to check" name the track as the timeline does ("face 3: lost, …") instead of its id; the frontend rewrites the id prefix, so the API's `issues` strings are unchanged.
- **Bug 11 (alex/except-wording):** "everyone except …" replies say who was left visible ("Blurred 1 person, leaving the person in red visible (the whole video)."), and with no people in the video the failure says "I found no people", not "no targets" (`agent/describe.py` now reads the label from `find_by_description` as well as `find_objects`).
- **Bug 10:** while an F-44 preview waits, the Target bar says "Apply or discard the preview first." instead of "Working on it…" (`TargetLayer.tsx`, new `previewWaiting` prop on the Player).

## How to check it
```bash
cd frontend
npx tsc -b
npx vitest run     # 178 passed (new: 3 in api/client.test.ts, 1 in Player.test.tsx)
```
Checked on 2026-11-30 on Windows 11, mock API, in the app's browser pane emulated at 1366×768: after opening Target, the Target bar's Done button sits at y≈356–383 inside the player panel (which ends at y≈432), with the video shrunk to about 214 px tall. Before the fix the dry run measured the bars below the panel's edge. **Not tested:** the 1024×768 size, the selection bar with real masks (the mock has none to click), and the unplayable message with a real undecodable file in the browser (covered by a unit test that fires the `error` event).

## Decisions made
- The video shrinks rather than the page scrolling: the bars are the controls a presenter needs, the video can be smaller.
- Re-check health every 10 s: cheap (one GET), and enough for a badge.

## Next steps
- Bugs 3 (time bases after a cut), 4 (phrasings the template parser misreads: `backend/src/vibe/agent/templates.py`), 6 (a reload loses the export link and hand-edit notes) and 11 ("everyone except" wording) from the dry run are still open; 4 belongs with the planner (F-05) owner.
- The windows-fixes handoff's `branch:` field says `claude/windows-and-doctor-fixes-ca0535`; it was pushed and merged as `alex/windows-fixes` (#53).
