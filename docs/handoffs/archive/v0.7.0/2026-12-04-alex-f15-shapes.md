---
author: alex
date: 2026-12-04
branch: alex/f15-shapes
features: [F-15]
base: v0.6.0 @ b174818
head: see the PR
status: ready for review
---

# F-15 finished on top of Luis's spike: main merged in, off by default, fixed for multi-clip projects, and every shape failure falls back to the box

Builds on [Luis's entry](2026-11-25-luis-f15-shape-masks.md) and his
[research note](../../../research/f15-segmentation-masks.md). The feature is his: SAM 2.1 and stub
segmenters, the masks cache (COCO RLE), `render/shape.py`, the `/shapes` routes, the preview's
CSS `mask-image` and the CLI's `--segmenter`. This branch is `origin/luis/f15-shapes` (closed
draft #49) with `origin/main` **merged** in (not rebased, so his 3 commits and authorship stay),
plus the fixes below.

> **Shared files touched: post a heads-up before the PR.** No contract change from this
> branch (`schema_version` is main's 2, from #131) and no toolbox change. Masks stay a side table in the analysis cache, looked up by
> (track id, keyframe time, box); the D-018 question (amend D-018, or add `Keyframe.mask`) is
> still the team's call and isn't decided here. No dependency change: SAM 2.1 needs
> `transformers>=4.56` installed by hand, like the detectors.
> - **API:** new routes `GET` and `POST /api/projects/{id}/shapes`; `POST .../exports` can put
>   a "shapes unavailable: ..." line first in `issues`. `openapi.json` and `schema.ts` regenerated.
> - **`config.py`:** `VIBE_SEGMENTER` (unset by default).
> - **Frontend API client:** `ApiClient.getShapes()` / `makeShapes()` (also in the mock and the
>   auto client). A test fake that builds an `ApiClient` without spreading the mock needs them.
> - **Renderer:** `FrameRenderer(state, tracks, masks=None, *, analysed=None)`,
>   `render_frame(..., until, masks=None, *, analysed=None)`, `export(..., *, masks=None)`,
>   `apply_effect(..., where=None)`, `RenderResult.shape_use`, `PlacedBox.anchors`. All
>   optional, so existing callers don't change.
> - **Cache:** a new kind, `masks`, under `cache/<sha256>/masks/`.

## What changed
- **Merged `origin/main`** (9 days, ~19 conflicted files). Resolved by keeping main's code and
  adding Luis's beside it: main's keyword-only `analysed=`, `HOLD_SECONDS`, standing rules and
  `_Entry` in `render/frame.py`; main's look (F-65), captions (F-61) and speaker mutes (F-32)
  in `render/export.py`; main's multi-clip `_video()` in the routes and the CLI; main's
  selection, rules and hand edits in `Player.tsx` and the session state.
- **Off by default, same output.** With `VIBE_SEGMENTER` unset the export gets `masks=None`,
  the renderer takes exactly main's path, and nothing is written to the cache. Checked by
  `test_without_a_segmenter_exports_use_boxes_and_cache_no_masks` and
  `test_without_masks_nothing_changes_and_nothing_is_counted`.
- **Fails closed everywhere, not only in `place_shape`.** `FrameRenderer._hide_shape` used to
  catch errors from `place_shape` only; an error while building the shape's window or inside
  `apply_effect` with a shape escaped. Now all three fall back to the padded box, and
  `apply_effect` checks before it writes, so nothing half-drawn is left
  (`test_a_shape_failing_after_the_lookup_still_gives_exactly_the_padded_box`, 3 cases).
- **Shapes only for explicit masks.** Masks are only made for the tracks the timeline masks by
  id, so standing-rule masks always use their box and the lookup isn't asked for them
  (`test_standing_rules_never_use_shapes`); `shape_use` counts explicit masks only. Held, lost
  and lead-in boxes have no anchors and stay boxes, as in Luis's spike. The preview does the
  same: a rule's mask is never clipped to a shape.
- **Shapes on both sides of a look.** `export()` passes `masks` to both `FrameRenderer`s: the
  one that masks frames before a look (F-65) and the one after it, so the look sees what the
  export shows (`test_a_look_is_given_frames_masked_by_shape_too`). A failing shape gives the
  padded box in both passes (`test_around_a_look_a_broken_shape_gives_the_padded_box_before_and_after`).
- **Merged main again after #131** (F-65 phase 3, `apply_look`, contract `schema_version` 2).
  One textual conflict: the export route now passes both `look=` (the timeline's looks,
  `codegen.project_look`) and `masks=`. `openapi.json` and `schema.ts` were regenerated, not
  hand-merged. Their diff against main is only the two `/shapes` routes and their models.
- **Multi-clip fix (F-62).** The spike segmented `project.info.video` and cached under its
  sha256, but on main the export renders `_video(storage, project, state)` (the clips joined in
  their current order) and track times are project time. After a reorder the masks would have
  been cut from the wrong frames. The export route, both `/shapes` routes and
  `python -m vibe.render export --project` now segment the video that is rendered and cache
  under its sha256 (`test_shapes_are_made_from_the_clips_in_their_current_order`).
- **The preview asks for shapes whenever the masks change, however they changed.** Luis wrapped
  send / undo / redo; main has many more mask edits now (remove, restyle, move box, target,
  review, accept, trim, clip changes). `useSession` instead watches the open project's masks,
  tracks and video and reads `GET /shapes`, then `POST /shapes`, without holding the project.
  After a 503 (no segmenter) it stops posting for that session, so a default server gets one
  503, not one per edit. A selected mask shows its whole box so its highlight isn't clipped.
- **Tests added:** the fallback and rule tests above, the look test, the multi-clip API test,
  a Player test (only explicit masks near a keyframe are clipped), two App tests (shapes asked
  for once something is masked, the project stays usable; a 503 is not asked again), plus
  Luis's tests carried over.

## How to check it
```bash
cd backend
uv run ruff check && uv run ruff format --check
VIBE_BACKEND=stub VIBE_REQUIRE_FFMPEG=1 uv run pytest
cd ../frontend
npm run gen:api && git diff --exit-code src/api/generated
npm run lint && npm run typecheck && npm test && npm run build
```
Results on this branch after merging #131 (Windows 11, no GPU used, 2026-12-04): ruff check
and format clean; backend 3883 passed, 10 skipped; generated types clean, lint and typecheck
clean, frontend 336 passed (22 files), build OK.

To try shapes by hand, with the stub segmenter (an ellipse inside each box, no model):
```bash
VIBE_SEGMENTER=stub npm run dev
```
Blur someone, then export. With SAM 2.1 (`uv pip install 'transformers>=4.56'`,
`VIBE_SEGMENTER=sam2`), as in Luis's entry.

**Not tested on this branch:** SAM 2.1 itself (no GPU run here; Luis's numbers in his entry
are from his laptop on 2026-11-25 and weren't re-measured), the preview's `mask-image` in a
real browser (only jsdom), and a multi-clip project with SAM 2.1. The live path (`vibe.live`)
doesn't pass masks, so live mode is unchanged and stays boxes.

## Decisions made
- Kept the contract as is (masks as a cache side table), as the spike did. The D-018 choice
  is still open for the team; nothing here makes it harder to add `Keyframe.mask` later.
- Shapes are for explicit masks only. Rules mask whatever the detectors find, frame by frame
  (and live), and nothing segments those tracks; doing that would be a separate change.

## Next steps
- Decide the D-018 question (Luis's entry).
- A real-browser check of the preview's shapes, and an export with `VIBE_SEGMENTER=sam2` on a
  GPU machine, including a reordered multi-clip project.
- `POST /shapes` segments inside the request; a long clip with SAM 2.1 should be a job.
- Luis's other next steps still apply: margin tuning, the crowded-clip case, one-keyframe
  fragments.

## Gotchas
- A reorder makes a new joined video, so its masks are made again (cached per order).
- The preview uses the nearest keyframe's shape within 0.5 s, stretched over the current box;
  it's an approximation, like the rest of the preview. The export is exact.
- `POST /shapes` doesn't take the project's lock; segmenting is serialised by its own lock.
- Only the export, the render CLI and the player's preview use shapes. The generated look's
  sample frames (`modules/codegen/preview.py`) and live mode still mask by box.
