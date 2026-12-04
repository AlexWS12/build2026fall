---
author: eduardo
date: 2026-11-30
branch: eduardo/fix-reload-state
features: [demo]
base: v0.6.0 @ 003732d
head: 6672d47
status: ready for review
---

# Bug 6 from the demo dry runs: a reload keeps the export link, the chat notes and the transcript

From [2026-11-30-alex-demo-dry-run-2.md](2026-11-30-alex-demo-dry-run-2.md) (bug 6, still open after the first run). Frontend only, no shared files: no API route, contract or dependency changes.

## What changed
- **`frontend/src/state/saved.ts` (new):** the browser keeps, per project in `localStorage` (`vibe:project:<id>`), what the server doesn't:
  - the UI's own chat notes (undo, redo, hand edits, trims, targets, analysis), each with the number of chat requests before it, so it goes back in the same place;
  - the last export's reply and the timeline it was rendered from, so on reopen it's marked stale if the timeline moved;
  - whether the transcript was made in an earlier visit.
  Unreadable or old-version data is ignored. Storage errors log a warning and lose the data as before.
- **`session.ts`:** `fromSnapshot` puts the saved notes back among the server's chat requests and restores the export. `activity_failed` takes `quiet` (no chat line).
- **`useSession.ts`:** `open` loads what was saved. If a transcript was made before, it asks the server for it again (cached, so quick). If that fails, nothing is added to the chat and **Transcribe** is still offered. An effect saves after every change, only for projects a reload can reopen (not the mock).
- Error lines ("Request failed: …") aren't saved, on purpose: they describe a moment, not the edit.

## How to check it
```bash
cd frontend && npx tsc -b && npx vitest run && npm run lint   # 207 passed (9 new in saved.test.ts), lint clean
```
In the app (seen on macOS, local backend, the built-in browser, a synthetic 10 s clip): send `mute 0:01 to 0:03`, Undo, Redo, Export, Transcribe, then reload. The "Undid: …" / "Redid: …" notes come back under the mute, "Download export (0:10)" is in the header, and the Transcript panel shows the words with CC and the .srt / .vtt links. Undo, then reload: the export shows "The timeline changed since."

## Not tested
- Making a real transcript: Whisper isn't installed on this machine. The transcript part was checked with a hand-written transcript put in the cache (as `cache_transcript` in `tests/test_api_projects.py` does).
- Windows, Firefox, Safari, two tabs on the same project at once (the last tab to change something wins the saved notes).

## Decisions made
None at architecture level. Kept in the browser instead of adding server routes, to stay off shared files during the freeze.

## Next steps
- After the demo, if notes and the last export should follow the project across browsers, the server could keep them (a `GET .../exports/latest` and UI notes in the chat log). That's an API change: heads-up first.
- Still open from the dry runs: bug 3 part 2 (ruler and lanes in source time), C, D, F.

## Gotchas
- Saved per browser: another browser, a private window or cleared site data opens the project as before (only the server's chat requests).
- The transcript comes back with one `POST .../transcript`, which takes the project's busy lock for a moment right after opening.
