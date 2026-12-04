---
author: alex
date: 2026-12-04
branch: alex/polish-dry-run-4
features: [demo, F-14, F-42]
base: untagged @ 8ba8ecf
head: see the branch's last commit
status: ready for review
---

# Dry run 4 polish: cosmetic bugs 3–7 fixed

Fixes the cosmetic bugs 3–7 from the [fourth dry run](2026-12-04-alex-demo-dry-run-4.md). No contract, route or reply-shape change (OpenAPI and UI types unchanged). Privacy edits still fail closed: nothing here changes what gets masked.

## What changed
- **Bug 3, on-screen times after cuts.** The Target reply ("followed it from 0:00 to 0:19.9") and its "lost it / stopped following it" times, the chat follow note (F-66), the Move box reply and its lost-gap refusal now give on-screen (output) time, as chat replies do (`backend/src/vibe/api/targets.py`, `on_screen`). The reply's fields (`followed`, `lost_before`, `lost_after`, `t`) stay in source time, like the contract. In the UI, the **Trim to …** button and the "Trimmed to …" chat note read on-screen time (`TimelineView.tsx`, `state/session.ts`). The note after a trim now says **"Kept source 0:01.3–0:18.8"**: in on-screen time it would always start at 0:00, so it says it's source time.
- **Bug 4.** The selection bar's button names the effect: "Remove blur", "Remove pixelation" or "Remove black box" (`Player.tsx`).
- **Bug 6 in the dry run (5 in the task), one "face 1" after Move box.** Target mode outlines one track per correction family: the newest that carries a mask, else the newest (`currentTracks` in `components/targets.ts`). The server picks a click or a drawn box among the same tracks (`current_tracks` in `api/targets.py`), so clicking that outline picks the copy, not the old unmasked track. Masks aren't moved or removed.
- **Bug 5 in the dry run (6 in the task), Move box inside a lost gap.** When the selected target was lost around the frame shown (a keyframe gap over 1 s, like `lost_gap_around`), Move box is disabled and the bar says "The target was lost from 0:02 to 0:04.5, so Move box can't fix it here; draw a box with Target instead." (on-screen times). The server's refusal stays.
- **Bug 7, slow Settings without Ollama.** `OLLAMA_TIMEOUT_S` is 0.5 s, down from 2 s. urllib applies it per address, and `localhost` is tried on `::1`, then `127.0.0.1`, which is why it took about 4 s on Windows. So the worst case should be about 1 s; that's worked out from the timeout, not measured on the demo laptop.

## Tests
- Backend `uv run --directory backend pytest -q`: 3756 passed, 10 skipped. Ruff check and format clean. New: a Target reply after a trim, the follower-stopped times, a click after a correction picks the copy, `current_tracks`, the Move box reply and gap refusal after a cut, and a server that takes the connection but never answers is given up on in under 1 s.
- Frontend: `npx tsc -b` clean, `npx vitest run` 306 passed, `npx oxlint` clean. New: the remove-button label for each effect, Move box disabled with its hint in a gap (and enabled on the keyframe at its edge), one outline per family, `currentTracks`, `lostGapAround`, the Trim button and the trim note after a cut. Two existing tests now expect "Kept source …" and an on-screen Trim label.

## Not tested
- Not clicked through in the browser; only the unit and API tests above.
- The Settings load time on the demo laptop with Ollama stopped.

## Decisions made
None.

## Next steps
- Bugs 1 and 2 (captions after a speaker mute, cut the silences after a cut) have their own fix (#117). Bugs 8–10 are still open.

## Gotchas
- The frontend gap check snaps to a keyframe within 0.02 s; the server snaps to the frame. If the two disagree right at a gap's edge, the server's refusal still catches it.
