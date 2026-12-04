---
author: alex
date: 2026-12-04
branch: alex/polish-dry-run-4
features: [demo, F-14, F-42]
base: untagged @ 8ba8ecf
head: see the branch's last commit
status: ready for review
---

# Dry run 4 polish: cosmetic bugs 3–7 fixed, and a box lost straight away no longer blurs the whole frame

Fixes the cosmetic bugs 3–7 from the [fourth dry run](2026-12-04-alex-demo-dry-run-4.md), plus bug 1 from the third dry run (`docs/handoffs/2026-12-04-alex-demo-dry-run-3.md`, on branch `claude/dry-run-3-2927b1`). No contract, route or reply-shape change, so OpenAPI and the UI types are unchanged. Privacy edits still fail closed.

## Privacy fix (dry run 3, bug 1)
- **Bug:** in Target, drawing a box the follower loses on the same frame (a flat background) gave a track with one keyframe. `_mask` wrote the `add_mask`, then built `followed=TimeRange(start=first, end=last)` with first == last. That raised a ValidationError and the route returned a 500, "Nothing was changed". The route then took back the drawn track, but the `add_mask` stayed, on a track that no longer existed, so the whole frame was blurred (fail closed, but wrong).
- **Fix** (`backend/src/vibe/api/targets.py`):
  - A follow with fewer than 2 keyframes is refused before anything is saved, with a 400: "I lost your box straight away, so I couldn't follow it; draw the box around something with more texture". This also covers pointing at something for the chat (F-66), which uses the same follower.
  - `_mask` builds the whole reply before it writes the mask, and `followed` is null when first == last. Nothing can fail after the write any more.
  - `Resolved.take_back` keeps a drawn track that a mask in effect uses, and keeps it too if the timeline can't be read. So a failure after the write, in Target, chat or Move box, can't leave a mask on a missing track. The Move box reply is also built before its write.
- **Tests:** a flat clip refused with 400, with no op written, no mask and no saved track; a one-keyframe follower refused the same way; and a write followed by an error keeps the track. All three fail on `origin/main`'s `targets.py` (checked by running them against it) and pass here.

## What changed
- **Bug 3, on-screen times after cuts.** The Target reply ("followed it from 0:00 to 0:19.9") and its "lost it / stopped following it" times, the chat follow note (F-66), the Move box reply and its lost-gap refusal now give on-screen (output) time, as chat replies do (`backend/src/vibe/api/targets.py`, `on_screen`). The reply's fields (`followed`, `lost_before`, `lost_after`, `t`) stay in source time, like the contract. In the UI, the **Trim to …** button and the "Trimmed to …" chat note read on-screen time (`TimelineView.tsx`, `state/session.ts`). The note after a trim now says **"Kept source 0:01.3–0:18.8"**: in on-screen time it would always start at 0:00, so it says it's source time.
- **Bug 4.** The selection bar's button names the effect: "Remove blur", "Remove pixelation" or "Remove black box" (`Player.tsx`).
- **Bug 6 in the dry run (5 in the task), one "face 1" after Move box.** Target mode outlines one track per correction family: the newest that carries a mask, else the newest (`currentTracks` in `components/targets.ts`). The server picks a click or a drawn box among the same tracks (`current_tracks` in `api/targets.py`), so clicking that outline picks the copy, not the old unmasked track. Masks aren't moved or removed.
- **Bug 5 in the dry run (6 in the task), Move box inside a lost gap.** When the selected target was lost around the frame shown (a keyframe gap over 1 s, like `lost_gap_around`), Move box is disabled and the bar says "The target was lost from 0:02 to 0:04.5, so Move box can't fix it here; draw a box with Target instead." (on-screen times). The server's refusal stays.
- **Bug 7, slow Settings without Ollama.** `OLLAMA_TIMEOUT_S` is 0.5 s, down from 2 s. urllib applies it per address, and `localhost` is tried on `::1`, then `127.0.0.1`, which is why it took about 4 s on Windows. So the worst case should be about 1 s; that's worked out from the timeout, not measured on the demo laptop.

## Tests
- Backend `uv run --directory backend pytest -q`: 3759 passed, 10 skipped. Ruff check and format clean. New: a Target reply after a trim, the follower-stopped times, a click after a correction picks the copy, `current_tracks`, the Move box reply and gap refusal after a cut, and a server that takes the connection but never answers is given up on in under 1 s.
- Frontend: `npx tsc -b` clean, `npx vitest run` 306 passed, `npx oxlint` clean. New: the remove-button label for each effect, Move box disabled with its hint in a gap (and enabled on the keyframe at its edge), one outline per family, `currentTracks`, `lostGapAround`, the Trim button and the trim note after a cut. Two existing tests now expect "Kept source …" and an on-screen Trim label.

## Not tested
- Not clicked through in the browser; only the unit and API tests above. That includes the flat-box refusal: it's tested through the API on a synthetic flat clip, not on the dry-run clip.
- The Settings load time on the demo laptop with Ollama stopped.

## Decisions made
None.

## Next steps
- Bugs 1 and 2 (captions after a speaker mute, cut the silences after a cut) have their own fix (#117). Bugs 8–10 are still open.

## Gotchas
- The frontend gap check snaps to a keyframe within 0.02 s; the server snaps to the frame. If the two disagree right at a gap's edge, the server's refusal still catches it.
