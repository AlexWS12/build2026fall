---
author: pablo
date: 2026-11-30
branch: pablo/f51-standing-rules
features: [F-51]
base: v0.6.0 @ 42c9019
head: 576d79c
status: ready for review
---

# F-51: standing rules render in preview and export, are audited and reviewable, and can be set and removed from chat

> **Shared files changed, heads-up needed:**
> - **Contract:** `TimelineState.rule_provenance`. It's a new optional field in the derived state, so there's no `schema_version` bump and op logs are unchanged.
> - **Toolbox:** two new tools, `add_rule` and `remove_rule`.
> - **API types:** `ReviewItem.rule_id`, plus a 400 for confirming a rule's item.
> - **`docs/ARCHITECTURE.md`:** D-026 and D-027 (Proposed).
>
> Feature freeze: this merges after the 12-04 demo unless the sprint lead says otherwise.

## What changed
- **Renderer** (`render/frame.py`):
  - **Matching:** a rule masks every track whose `label` is the rule's `category`, except tracks whose `identity` is in `except_identities`. An identity of `None` is masked.
  - **Window and drawing:** a track counts from `HOLD_SECONDS` before its first keyframe to `HOLD_SECONDS` after its last, both included. Rule masks use the same `TrackPath`, padding and effects as explicit masks. Explicit masks are drawn first, then rules by rule id.
  - **Fail closed:** `FrameRenderer`, `render_frame` and `export` take `analysed`. Rules are refused unless it's `True`, so leaving it out refuses too.
  - **Live hook:** `render(..., tracks=...)` matches rules against tracks passed in for that frame (for F-53).
- **Coverage check:** `check_rule_coverage` refuses a rule whose label no detector track has. Hand-drawn boxes don't count. Export calls it, and so does `add_rule`; `FrameRenderer` doesn't, because live mode starts with nothing detected.
- **Export plumbing:** export, the render CLI and the export route pass the analysis flag through.
- **Preview** (`frontend/src/components/preview.ts`): the same matching, window and order as the renderer. A rule covers the whole frame when the export would refuse it. Rule masks can't be clicked away.
- **Audit and review queue:**
  - `mask_report` audits each rule-masked track over the renderer's own window, and a test keeps the two in step frame by frame.
  - Review items carry `rule_id`. They can be cut but not confirmed: the server answers 400 and the panel hides the button.
  - Confirming an explicit mask never hides a rule's item.
- **Toolbox:**
  - `add_rule(category, effect, time_range?)` takes no identities until enrollment exists (F-52).
  - `remove_rule(category)` removes every rule for that label in one request.
  - Undo and redo work on both.
- **Planner:**
  - "always blur every face", "blur everyone from now on" and "… whenever they appear" plan `add_rule`. "stop blurring faces" and "remove the rule for faces" plan `remove_rule`.
  - Plain "blur faces" is unchanged.
  - "everyone except me" gets an answer that it needs enrollment.
- **Replies and timeline:** the chat says "From now on, every face is blurred (the whole video).", and the timeline lists rules in plain words.

## How to check it
```bash
cd backend && VIBE_BACKEND=stub uv run pytest -q --ignore=tests/benchmark   # 2041 passed
cd frontend && npm test && npm run lint && npm run typecheck                 # 198 passed
```
Re-run at `576d79c` on 2026-11-30: backend 2041 passed, frontend 198 passed in 12 files, lint and typecheck clean, CI green on PR #67. One frontend run chained after the other checks stalled and reported only 2 tests; run alone it passed all 198. I didn't find out why.
**In the app (checked 2026-11-30):**
- **Setup:** Chrome, `VIBE_BACKEND=local` (default detectors) on an Apple M5 Pro with 64 GB, and a throwaway data dir.
- **Clip:** a 45 s NASA clip (`nasa-317_VisionChangesInSpace/62/final.mp4`): anatomy diagrams, then astronauts from 0:35.
- **Steps:** say "always blur every face" before and after clicking Analyse video, look at 0:38, Export, say "blur everyone except me", "always pixelate license plates" and "stop blurring faces", then click Undo.
- **Screenshots:** `docs/handoffs/img/f51-*.jpg`. They show faces only blurred.

| | |
|---|---|
| 1 Refused before analysis | `img/f51-1-refused-not-analysed.jpg` |
| 2 Rule in the preview, its review items (Cut only) | `img/f51-2-rule-preview-and-review.jpg` |
| 3 Exported, download link | `img/f51-3-exported.jpg` |
| 4 Frames from the exported file | `img/f51-4-export-frames.jpg` |
| 5 "except me" needs enrollment; no plates → refused | `img/f51-5a-…`, `img/f51-5b-…` |
| 6 Rule removed from chat | `img/f51-6-rule-removed.jpg` |
| 7 Undo brings it back | `img/f51-7-undo-brings-rule-back.jpg` |

**Face check on that export:**
- YuNet (threshold 0.6) finds 425 faces in the source and something in 7 of the 1363 exported frames.
- I cropped all 7: equipment, crossed arms and a mechanical part, none of them a face.
- That's a check with the same model family as the masking, not a ground-truth benchmark.

**Earlier checks on this branch:**
- A runner clip with "blur every face": 0 faces left in the export. With "blur faces" plus "blur everyone from now on": 0 faces and 0 people left, on every 6th frame.
- Undo, redo, cut and confirm on rule items, clicked in the app.

## Decisions made
- **D-026 (Proposed):** the rule window, the draw order, and the refusals (no analysis, or no detector track for the label).
- **D-027 (Proposed):** `rule_provenance` with no version bump, and rule review items that can be cut but not confirmed.
- **Planner scope:** rules only for explicit "always / from now on / whenever" phrasings. Offline, "from now on" means the whole clip, because a request doesn't carry the playhead.

## Next steps
- **F-52:** identity enrollment, then `except_identities` in `add_rule` and the planner ("everyone except me").
- **F-53:** call `render(..., tracks=...)` with recent tracks. A face that just walked in stays visible until its first detection; the delay buffer should cover that.
- **Label sets:** record which labels each analysis's detectors can find. The coverage check then stops refusing a real "the detector ran and found none".
- **Rule-scoped confirmations:** would need a contract change.

## Gotchas
- **False positives:** the default detectors find "people" and head-box "faces" on graphics and space footage, so rules blur those spots too. It fails closed, but it's noisy.
- **Scene changes:** held boxes pile up for half a second after a cut in the footage.
- **Pixel parity:** the preview is drawn in the browser. It shows the same regions as the export, but the padding math differs.
- **Homebrew `node`** on this Mac failed to load `libsimdjson`. I used fnm's Node 24.15 instead.
