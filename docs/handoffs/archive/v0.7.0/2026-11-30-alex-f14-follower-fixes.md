---
author: alex
date: 2026-11-30
branch: alex/fix-follower
features: [F-14]
base: v0.6.0 @ 4bdc79f
head: (see the PR)
status: ready for review
---

# F-14: the follower no longer jumps to empty background, and redrawn boxes stay masked over the whole clip

Fixes bug A of [2026-11-30-alex-demo-dry-run-2.md](2026-11-30-alex-demo-dry-run-2.md) and the privacy follow-up from the #50 review. F-14 is Christopher's: done here on Alex's request before the freeze, and @chrisb9085 was told on #50. No shared files: no API shape, contract or dependency changes.

## What changed
- **`modules/vision/follow.py`, `ncc`:** a window (or template) with less than `MIN_STD` = 1 grey level of variation counts as flat and scores 0, and any score above 1 is treated as rounding error, not a match.
  - **The cause:** at the 1.05 scale the search area is resized, and a flat background keeps ripples of about 1e-5 grey levels from the bilinear resize. The old flat test (`denom < 1e-6 · n`) let those through, so FFT rounding error divided by an almost-zero variance gave scores above 1, clipped to a "perfect" 1.0, scaled to 0.98. The box jumped to empty background and was held there.
  - Reproduced on a clip like the dry run's (a `testsrc2` patch moving over flat 0x606060): the three box positions that jumped now follow the whole 8 s clip (100 keyframes, none off the target).
- **`api/targets.py`:** a picked or matched track whose `source` is `user` (drawn by hand) is masked over the whole clip, not only while tracked. Before, undo + redraw of the same box "matched" the old drawn track and masked only the followed stretch, so a lost stretch became visible.
- **Tests:** `test_ncc_on_a_resized_nearly_flat_area_is_zero_not_a_perfect_match` (scored 1.0 before), `test_redrawing_a_box_after_undo_still_masks_the_whole_clip` (fails on the old code, checked).

## How to check it
```bash
cd backend && uv run pytest -q tests/test_api_targets.py tests/vision tests/toolbox   # 629 passed
```
**Not tested:** real footage (the dry runs used synthetic clips). The 1-grey-level threshold could call a very low-contrast real target "flat"; then the follow stops early and says it lost it, which fails closed (the mask is held).
