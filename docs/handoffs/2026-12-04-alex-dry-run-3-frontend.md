---
author: alex
date: 2026-12-04
branch: alex/dry-run-3-frontend
features: [demo, F-14, F-31, F-60, F-61, F-62, F-66]
base: untagged @ 6094854
head: see the branch's last commit
status: ready for review
---

# Dry run 3, frontend fixes: CC is drawn above the masks, photos play right after upload, the address switches projects

Frontend-only fixes for bugs 2, 3, 9 and 10 from the [third dry run](2026-12-04-alex-demo-dry-run-3.md) (on branch `claude/dry-run-3-2927b1`, section "(b) Bugs, ranked"). Also old bug 7 (partly) and the frontend half of bug 4. No backend, route, contract or reply-shape change.

## What changed
- **Bug 2, CC under the masks** (`Player.tsx`, `Player.module.css`). The `<track>` stays in mode `hidden`, so the browser loads it but never draws it. The player listens for `cuechange` and draws the active cue in its own layer. That layer comes last in the stage, so it sits above the masks, outlines and target layer. It's bottom-centred, white on a dark box, with `pointer-events: none`, and the CC button turns it on and off as before. WebVTT tags (`<v …>`, `<i>`) are dropped and entities decoded. After an edit, the new track (keyed by its URL) is followed and the old one's cues are ignored. The masks are unchanged: only the caption moved above them. Side effect: the browser's own fullscreen no longer shows CC. The masks weren't shown there either.
- **Bug 3, a photo right after upload** (`state/useSession.ts`). A single image (by MIME type, or by `.jpg/.jpeg/.png/.webp` name) plays the server's one-frame video, the same way joined clips do, instead of a `blob:` of the PNG. A video still plays from the local blob.
- **Bug 9, the address** (`state/useSession.ts`, next to the existing reload code rather than in `App.tsx`). A `hashchange` listener opens the project in `#/p/<id>`, or goes back to the start screen when the hash names none. When the change can't happen (busy, or the project is gone), the address goes back to the project on screen.
- **Bug 10** (`App.tsx`, `state/session.ts`).
  - **Header name:** a joined project's server-made name ("clipA + 2 more") is re-counted from the clips there are now. A name that doesn't match the first clip's name (a rename) is left alone.
  - **Undo notes:** `move_clip`, `add_clip` and `remove_clip` read "a clip move", "an added clip" and "a clip removal". Any kind the list doesn't know reads with spaces, never as an op name.
- **Old bug 7, "Hand edit: cut" for a trim** (`components/history.ts`). This is only partly fixable. A hand edit of exactly two cuts is a trim (keep_range cuts both ends, while the review queue's Cut writes one), so it now reads "Hand edit: trim" and "Undid: a trim." A trim from one end writes one cut, which the history can't tell from a review Cut without a contract change, so that one still says "cut".
- **Bug 4, frontend half.**
  - **Point out:** "Pointing at what you clicked at …" reads on-screen time (`ChatPanel.tsx`, new `state` prop).
  - **Transcript panel:** times are on-screen, and a line that cuts take out entirely is struck through and dimmed, with a "Cut: not in the edited video" title and a hidden "(cut)" for screen readers (`TranscriptPanel.tsx`).

## Tests
- `npx tsc -b` is clean. `npx vitest run` gave 320 passed (21 files); main had 306. `npx oxlint` is clean.
- **New tests:**
  - **CC:** the cue is drawn above a mask and the track stays hidden; the cue follows `cuechange` and CC off hides it; a new subtitle file after an edit is followed, and the old one is ignored.
  - **Photo:** plays the server video, while a video still plays the blob.
  - **Address:** a hash change opens project A, then B, then the start screen; a gone project keeps the open one and puts its address back.
  - **Header:** reads "beach + 2 more" after Add a clip; a renamed project keeps its name.
  - **Undo notes and history:** clip moves, unknown kinds, trim vs one cut, the agent's cuts.
  - **Times:** the pointed-at time after a cut; transcript on-screen times and a struck-through line.
- **Changed test:** the existing transcript test in `App.test.tsx` now expects "0:00.00" and a struck-through line. The mock's timeline cuts 0–5 s, and its line is at 1.2 s.

## Checked in the browser
- **Setup:** Chromium (the app's browser pane, about 800×600). Stub backend on port 8023 with a throwaway `VIBE_DATA_DIR`. A synthetic 10 s `testsrc2` clip with a hand-written 3-line transcript in the cache. Both servers were stopped afterwards.
- **Bug 2:** with a Target blur box over the bottom-middle, CC showed "Welcome to the demo." sharp above the blur. `textTracks[0].mode` stayed `hidden`. At 0:05 it showed the next cue. After `mute 0:04 to 0:05`, the track URL changed (`v=…`), there was still one track, it was hidden, and the caption at 0:08 was right.
- **Bug 9:** setting `location.hash` to `''` showed the start screen, and setting it back opened the project.
- **Not clicked in the browser:** the photo upload (unit test only), the header after Add a clip, the undo notes, the struck-through transcript and the pointed-at time.

## Not tested
- Firefox and Safari: the caption layer depends on `cuechange` and `activeCues`, which they support, but I didn't run them.
- A long caption wrapping at 1366×768.

## Decisions made
None.
