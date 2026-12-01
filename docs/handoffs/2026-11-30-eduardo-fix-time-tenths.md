---
author: eduardo
date: 2026-11-30
branch: eduardo/fix-time-tenths
features: [demo]
base: v0.6.0 @ 003732d
head: ee426f6
status: ready for review
---

# Bug D from the demo dry runs: edit labels keep tenths of a second, like the chat

From [2026-11-30-alex-demo-dry-run-2.md](2026-11-30-alex-demo-dry-run-2.md) (bug D). The trim button said "Trim to 0:01–0:19" while the chat said "Trimmed to 0:01.8–0:19.", and the review listed "0:00–0:01" next to "Cut 1.8 s". Frontend only, no shared files.

## What changed
- **`components/timeline.ts`:** `formatAt`: M:SS with tenths when there are some (2 → "0:02", 1.8 → "0:01.8"). It replaces the private `clock` in `state/session.ts`, so the chat's "Trimmed to …" and the labels share one formatter. `formatTime` (whole seconds) is unchanged.
- **`formatAt` is now used for every time that marks where an edit starts or ends:**
  - the trim button ("Trim to …") and the "Kept …" note;
  - span tooltips;
  - standing-rule ranges;
  - review items and their "Go to …";
  - the preview bar's before → after and "removed".
- **Still whole seconds, on purpose:** the player clock (tenths would flicker while playing), the ruler, the header's length and "Download export (0:16)".

## How to check it
```bash
cd frontend && npx tsc -b && npx vitest run && npm run lint   # 201 passed (3 new), lint clean
```
In the app (seen on macOS, local backend, the built-in browser): drag the trim start to 1.3 s. The button reads "Trim to 0:01.3–0:10". Press it: the chat says "Trimmed to 0:01.3–0:10.", the note says "Kept 0:01.3–0:10. Undo brings the rest back.", and the cut's tooltip reads "cut: 0:00–0:01.3".

## Not tested
- The review panel and the preview bar in the app (covered by the unit test for the review panel only). Windows, Firefox, Safari.

## Decisions made
None.

## Next steps
- **Conflicts with [#71](https://github.com/AlexWS12/build2026fall/pull/71)** (bug 3 part 2, [entry](2026-11-30-eduardo-fix-output-time.md)): both change the span tooltips in `TimelineView.tsx` and the ranges in `ReviewPanel.tsx`. Whichever merges second needs a rebase. Keep #71's on-screen times (`toScreen`), formatted with `formatAt`.
- Still open from the dry runs: bugs C and F.

## Gotchas
- `formatAt` rounds to the nearest tenth (19.04 → "0:19", 59.96 → "1:00"). `formatTime` floors. Don't swap one for the other in a clock.
