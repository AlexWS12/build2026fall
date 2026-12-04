---
author: alex
date: 2026-12-04
branch: alex/polish-dry-run-5
features: [demo, F-23, F-62, F-65]
base: untagged @ ad17ca8
head: see the branch's last commit
status: ready for review
---

# Dry run 5 polish: the five cosmetic bugs fixed (header after undo, one pause across a cut, look preview link and length, timeline keys, Ollama connect timeout)

Fixes bugs 1–5 from the [fifth dry run](2026-12-04-alex-demo-dry-run-5.md), section "(b) Bugs". Each fix is small. No contract, route or reply-shape change, so OpenAPI and the UI types are unchanged. `demo-stable` (993726a) is still the verified fallback.

## What changed
- **Bug 1, header length after undoing "+ Add a clip".** The project's details are read when it opens or its clips change, not after undo or redo, so the header kept 0:29. The header now takes a multi-clip project's length from the timeline's clips (`clipsEnd`), as the name already does, so undo and redo update it (`frontend/src/App.tsx`). A single-clip project still shows the probed length.
- **Bug 2, "cut the silences" next to an earlier cut.** The reply and the preview text join pieces that touch on screen (less than 0.1 s apart) into one pause. The dry run's case should now read "Cut the silent part … (0:09.8–0:13.2)" instead of "2 silent parts (0:09.8–0:12.5, 0:12.5–0:13.2)" (worked out from the test, not re-run on that clip). The ranges written are still the source pieces (`_pauses` in `backend/src/vibe/agent/describe.py`). `FindSilencesResult` is unchanged. Two real pauses are always at least 0.3 s apart on screen (speech between them, with 0.15 s of quiet kept on each side), so they're never joined.
- **Bug 3, the F-65 look preview.** The chat shows the preview path as an "open the preview" link (new tab) instead of plain text (`withLinks` in `ChatPanel.tsx`; only `/api/projects/<id>/exports/<name>.mp4` paths are linked). The reply says the preview's real length: frames written divided by the video's fps, at most 5 s (`_generated_look` in `backend/src/vibe/api/projects.py`). In the test clip (10 fps) a trim from 1.3 s gives "the first 3.8 seconds": the frame at the trim point is kept, and the file is 3.8 s too.
- **Bug 5 in the dry run (4 in the task), duplicate React key.** Timeline spans are keyed by index as well as start and label (`TimelineView.tsx`), so one mask op on several targets no longer repeats a key in "All targets".
- **Bug 4 in the dry run (5 in the task), the Local planner with Ollama down.** The Ollama provider's httpx client has a 1 s connect timeout and keeps the 360 s timeout for the reply (`OLLAMA_CONNECT_SECONDS` in `backend/src/vibe/agent/providers.py`). `OLLAMA_HOST` means what it did. Measured once each on this machine (Ryzen 7 9700X, Windows 11, nothing on port 11434), calling `complete` on `http://localhost:11434`: 4.09 s before, 2.04 s after. The timeout applies per address and Windows tries `::1` then `127.0.0.1`, so about 2 s is the floor with this setting. The Settings dialog's own Ollama check (`api/settings.py`, 0.5 s since dry run 4) isn't touched.

## Tests
- Backend `uv run --directory backend pytest -q`: 3774 passed, 10 skipped. Ruff check and format clean. New: one pause split by an earlier cut is one silent part in the reply, with the source ranges unchanged; the look reply says 5 s untrimmed and the real length (3.8 s, matching the file) after a trim from 1.3 s; the Ollama client's connect and read timeouts. Each failed before its fix.
- Frontend: `npx tsc -b` clean, `npx vitest run` 325 passed (21 files), `npx oxlint` clean. New: the header goes 0:10 → 0:12 → 0:10 across add and undo; the preview path is a link with the right `href` and plain replies get none; no duplicate-key warning for one op on five targets. The header and key tests failed before their fixes. The `joining()` test backend now gives the joined video the clips' length and can undo an added clip.

## Not tested
- Not clicked through in the browser; only the unit and API tests above. That includes the link's look in the chat and the header after a real undo.
- The Local planner reply time in the app (only the provider call was timed, once), and on the demo laptop.
- The look preview's length on the dry-run clip (30 fps); only the 10 fps test clip.

## Decisions made
None.

## Next steps
- Still open from earlier runs: "from 5 to 10 seconds" asks seconds or minutes, "0:10 after cuts" for 10.6 s in the timeline summary (#122 may have covered it; not re-checked), the small video at 768 px tall, `/speakers` 404 and stub `/analysis` 503 in the console, the Vite proxy hard-wired to 8000, "Muted speaker 2 the whole video." without brackets.

## Gotchas
- The look preview counts the frame at a cut point as kept, so its length can be one frame more than the cut arithmetic (3.8 s, not 3.7 s, at 10 fps). The reply follows the file.
