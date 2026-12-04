---
author: alex
date: 2026-12-04
branch: alex/f63-background
features: [F-63]
base: v0.7.0 @ c69e7ce (origin/main merged in at cb60d35, after #133)
head: see the PR
status: ready for review
---

# F-63 first step: blur the background, black it out or make it a colour, with the people kept as they are

> **Shared files changed: post a heads-up before merging.**
> - **Contract (D-037):** new op kind `set_background` (`keep`, `effect`: `BackgroundEffect`
>   blur / color or null, `time_range`), `TimelineState.background`, `BackgroundEffect` /
>   `BackgroundSpan`, `ops.version_needed`, `OpLog.written_version`, **`SCHEMA_VERSION` 3**,
>   `READABLE_VERSIONS` (1, 2, 3), `BASE_VERSION` 2. A log is written as **3 only once it holds a
>   `set_background`** (D-035's pattern); every other log is still written as 2, so v0.7.0 code
>   still opens every project that never used one. `TimelineState.schema_version` (what the
>   state route returns) is now 3. Schemas regenerated, new example `blur_background.jsonl`.
> - **Storage:** `Project.append_many` rewrites the header whenever an appended op needs a newer
>   version than the file's (was: only 1 -> 2 for `apply_look`).
> - **Toolbox:** two new planner-visible tools, `change_background` and `restore_background`;
>   `tools.BACKGROUND_COLORS`.
> - **Planner LLM prompt (`agent/llm.py`):** one sentence added to rule 6; no renumbering.
> - **Renderer:** `FrameRenderer(..., background=True)`, `FrameRenderer.keep_shape_use`,
>   `RenderResult.keep_shape_use`, `effects.blur_pixels`, new `render/background.py`;
>   `check_video` / `check_rule_coverage` also refuse a background edit without analysis or a
>   detected person. All optional, existing callers unchanged.
> - **API / UI types:** `openapi.json` and `schema.ts` regenerated (the state's `background`);
>   `frontend/src/api/types.ts` has `BackgroundEffect`, `BackgroundSpan`, `TimelineState.background?`.
>   The shapes 503 text is now "shapes unavailable: people were kept by their boxes" when only a
>   background edit needed shapes.

## What changed
- **Contract.** Nothing could say "everything except these": masks and rules hide what they name
  (a rule's `except_identities` excepts identities from the mask, it doesn't invert the region),
  `Effect` has no colour, and a look is generated code. So a new op, matched by **label** (not
  track ids) so live tracks can use it later. It paints like a mask on one whole-frame lane and
  moves with its clip; `effect: null` brings the original back over the range. Details and the
  alternatives in D-037.
- **Toolbox.** `change_background(effect, color?, strength?, time_range?)` writes one op with
  `keep: "person"`. Refused with nothing written when the video wasn't analysed ("... analyse it
  first") or no detector found a person (faces-only analysis, hand-drawn boxes only).
  `restore_background(time_range?)` is refused where nothing is changed. Both apply at once; undo
  takes them back.
- **Planner templates** (no LLM): blur / black out / colour / restore phrasings with an optional
  time, listed in ARCHITECTURE "Toolbox". "Remove the background noise" stays `denoise`;
  "remove the people in the background", "blur the background people", "remove the background",
  "replace the background with a beach" and "blur the background except me" aren't matched and
  are asked about. New split verbs so "blur faces and replace the background with green" is two
  clauses. The chat says "Blurred the background; the people stay as they are (…)".
- **Renderer.** After the masks, a keep-region is built from every `person` track counting on
  the frame (a standing rule's window, `HOLD_SECONDS` each side), each by its F-15 shape where one
  fits and its box padded 0.15 otherwise; outside it the frame is blurred or filled. It works from
  the masked frame, so a masked thing in the background stays hidden. With a generated look the
  background is drawn once, before the look. `ensure_masks` also segments the kept people when
  `VIBE_SEGMENTER` is set. Live mode refuses a background edit for now (`check_live_rules`).
- **UI.** The player draws the background (CSS `backdrop-filter` blur or a fill) under the masks,
  with a hole per kept person's padded box (an SVG mask); a Background lane on the timeline. The
  preview never uses shapes, so where the export keeps a shape the preview shows a little more
  of the original around the person; the player's existing note says the preview is approximate.

## How to check it
```bash
cd backend
uv run ruff check && uv run ruff format --check
VIBE_BACKEND=stub VIBE_REQUIRE_FFMPEG=1 uv run pytest
cd ../frontend
npm run gen:api && git diff --exit-code src/api/generated
npm run lint && npm run typecheck && npm test && npm run build
```
Results on this branch after merging origin/main at cb60d35 (#133) (Windows 11, no GPU used,
2026-12-04): ruff check and format clean, contract and OpenAPI files up to date; backend 4280
passed, 10 skipped; generated types clean, lint and typecheck clean, frontend 347 passed
(23 files), build OK.

New tests: `tests/test_contract_background.py` (op, fold, undo, clips, versions, storage header),
`tests/render/test_render_background.py` (pixels: background changed, person region unchanged,
shape vs box fallback, refusals, export, the look order), `tests/toolbox/test_background_tools.py`,
`tests/agent/test_background_templates.py` (phrasings, replies, F-52 neighbours),
`tests/test_api_background.py` (chat -> state -> export pixels, undo, no analysis, shapes),
`tests/vision/test_masks.py` (kept people are segmented), `tests/live/test_rules.py` (refused live),
`frontend/src/components/background.test.tsx`.

**Checked by hand** in the in-app browser (Chromium) with this branch's backend in stub mode on a
generated 640x360 test pattern and one hand-made person track: the green background with a
person-shaped hole, the blurred background after 0:03, "black out the background from 0:04 to
0:05" typed in the chat (applied, reply and Background lane as expected), and undo putting the
blur back.

**Not tested:** SAM 2.1 shapes as the keep-region (stub segmenter only), real footage or real
detections, how it looks on a person a detector misses for a while (they turn into background),
Firefox / Safari for the preview's `mask-image` + `backdrop-filter`. No speed number: the blur's
cost per frame isn't measured.

## Decisions made
- D-037 (alex as lead): `set_background` + `schema_version` 3 written only when used.
- It's a look, not privacy: falling back to the box shows more background, never hides a person.
- The blur strength range (1–5% of the frame's shorter side), the 0.15 keep padding and the
  colour table are guesses, not measured.

## Next steps
- Live mode: lift the refusal in `check_live_rules` once it's been run on a live stream (the
  per-frame path already takes `tracks=`, no network, no new init).
- Generated backgrounds (an image or a scene) and "keep only me" (`keep` with identities, F-52).
- Run it with `VIBE_SEGMENTER=sam2` on a GPU machine and look at the edges.

## Gotchas
- The state route now says `schema_version: 3` for every project; the timeline file says 3 only
  once a `set_background` is in it (an undone one still counts: the op stays in the log).
- `put a green screen behind me` is a background template, not an identity request: "me" is
  whoever the person detector found.
- A person the detector never found is background, and so is anything labelled other than
  `person` (a dog someone holds).
