---
author: alex
date: 2026-11-30
branch: alex/demo-polish-2
features: [demo]
base: v0.6.0 @ 50d7877
head: (see the PR)
status: ready for review
---

# Two small fixes from the second dry run: more room for the video on short windows, full stops on undo notes

From [2026-11-30-alex-demo-dry-run-2.md](2026-11-30-alex-demo-dry-run-2.md). Frontend only, no shared files.

## What changed
- **Bug B (video tiny at 768 px tall):** `TimelineView.module.css`: below 820 px of window height the lane area scrolls after 110 px (was 220 px), so the video above keeps more height. Measured in the mock app at 1366×768 (few lanes): 471×265 → 488×275 px; the gain grows with the number of lanes, since the lanes now stop at 110 px.
- **Bug E, part:** undo/redo notes end with a full stop ("Undid: a mask."). Quick repeated clicks are still ignored while an undo runs: the buttons are disabled then, by design (`canUndo` needs an idle session).

## How to check it
```bash
cd frontend && npx tsc -b && npx vitest run   # 186 passed
```

## Not done (from the second dry run)
- **A (bad, F-14 owner):** the drawn-box follower can jump to empty background with conf 1.0 (`modules/vision/follow.py`, `BoxFollower.step`).
- C (header wraps at 1024 wide), D (some labels round times down), F (`GET /preview` 404 console noise; needs an API change).
- Still open from the first run: bugs 3, 4, 6.
