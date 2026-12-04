---
author: alex
date: 2026-12-04
branch: alex/f16-remove-person
features: [F-16]
base: origin/main @ 725cc6c (merged again at b19e565, after #136)
head: see the PR
status: ready for review
---

# F-16 first version: "remove the man in red", "erase him", "remove the people", filled with the background from nearby frames, for a still camera

> **Shared files changed: post a heads-up before merging.**
> - **Contract (D-038):** `EffectType` gets a fourth value, **`remove`** (on `add_mask` and
>   `set_effect`; a standing `Rule` refuses it). **`SCHEMA_VERSION` 4**, `READABLE_VERSIONS`
>   (1, 2, 3, 4), `REMOVE_EFFECTS`; new `ops.op_version`, `ops.ops_version_needed`,
>   `ops.needs_newer` (an op's version now looks at its effect, not only its kind). A log is
>   written as **4 only once an op uses `remove`** (D-035 / D-037's pattern), so v0.7.0 code and
>   F-63's code still open every project that never removed anyone. `TimelineState.schema_version`
>   (what the state route returns) is now 4. Schemas and example states regenerated, new example
>   `remove_person.jsonl`.
> - **Storage:** `Project.append_many` rewrites the header when an appended op needs a newer
>   version, now judged by `ops_version_needed(batch)` (was: by kind).
> - **Toolbox:** no new tool. `add_rule` refuses `remove`; the `add_mask` and `set_mask_effect`
>   descriptions name it.
> - **Planner LLM prompt (`agent/llm.py`):** rule 5 names `remove`, rule 7 asks about "the people
>   in the background"; no renumbering.
> - **Renderer:** new `render/remove.py` (`build_plates`, `Plates`, `fill`, `save_plates` /
>   `load_plates`, `plates_key`); `FrameRenderer(..., plates=None, removals=True)`,
>   `render_frame(..., plates=None)`, `export(..., plates=None)`; `apply_effect` covers a
>   `remove` target with the strongest blur. All optional, existing callers unchanged.
>   `FrameRenderer` now keeps one ongoing issue per (track, message) instead of per track.
> - **Cache:** a new kind, `plates`, as `cache/<sha256>/plates/<key>.npz` (not `.json`).
> - **API / UI types:** `openapi.json` and `schema.ts` regenerated (the effect enum and two
>   descriptions); `frontend/src/api/types.ts` `Effect.type` has `'remove'`.
> - **Live:** `check_live_rules` refuses a removal with its own reason.

## What changed
- **Contract.** A removal is a mask in everything the rest of the app cares about (tracks, a time
  range, later ops paint over it, review, audit, hand fixes, undo), so it's an `Effect` type
  rather than the `remove_object` op kind the docs had pencilled in. Details and the alternatives
  in D-038.
- **Renderer (`render/remove.py`).** Before the export writes anything, a pre-pass works out a
  **background plate** for each 2 s chunk a removal touches: the per-pixel median of frames
  sampled every 0.25 s up to 2 s either side, using only the samples where **no track at all**
  covers that pixel (every track padded 0.3), cut to the area around the removed targets. Spots
  never seen empty are inpainted with OpenCV's Telea **only when `cv2` is importable** (the
  `vision` extra; it is **not** in the base install, so on CI and a plain `uv sync` they stay
  holes and the person is covered). A camera check per chunk (grey 8 px blocks outside every
  track against their median, limit 4 levels) marks a moving camera. Per frame, removals are
  filled **first** (a plate is pixels from other frames, so it must never paint over another
  mask), by the F-15 shape where one fits, else the padded box. **Fails closed:** no plate, a
  moving camera, or any pixel of the region with no background, and the whole padded box is
  covered with the strongest blur instead; the export's `issues` say which ("camera moves:
  covered instead of removed", "its place is never seen empty and inpainting needs OpenCV (the
  vision extra): covered instead of removed", "no background worked out for this frame: ...";
  an inpainted fill is listed too). `fill` checks every pixel before writing, so nothing is
  half-filled. A background edit (F-63) doesn't keep a removed person. With a generated look,
  removals are filled before it and not after.
- **Export route.** Plates are cached per rendered video + what's removed + every track
  (`plates_key`), so a second export doesn't read the clip twice.
- **Planner templates** (no LLM): "remove / erase / delete / get rid of / take out / edit out"
  + a described person ("the man in red", "the woman wearing a hat": `find_by_description`,
  label person, like the blur templates), "the people" / "everyone" (`find_objects(person)`),
  "everyone except the person in red", and with a selection "erase him", "remove this", "get rid
  of that guy" (`selected_targets`); each with an optional time. Without a selection "erase him"
  asks to point; "remove the man" asks who. **"Remove the people in the background"** (and "the
  background people", "the people behind me", "the other people", "the people walking by") is
  asked about before any LLM: there's no notion of the main or largest person anywhere in the
  code, so who's "background" would be a guess. The reply suggests pointing or describing.
  "Remove the background noise", "remove clip 2", "remove the second clip", "remove 0:10 to
  0:20", "remove the mask" keep their old meaning (tests below).
- **Reply.** "Removed 1 person, each while on screen (the whole video). The export fills where
  they were with the background (a still camera works best: ...); the player only marks the
  spot."
- **UI.** The player can't fill, so a removed target is a strong blur with a dashed outline and a
  "Removed in export" label (the player's note already says the preview is approximate).
  "Remove" joins Blur / Pixelate / Black box in the hand-fix effect buttons and the target layer;
  the selection bar's remove button says "Bring back" on a removal.

## How to check it
```bash
cd backend
uv run ruff check && uv run ruff format --check
VIBE_BACKEND=stub VIBE_REQUIRE_FFMPEG=1 uv run pytest
cd ../frontend
npm run gen:api && git diff --exit-code src/api/generated
npm run lint && npm run typecheck && npm test && npm run build
```
Results on this branch after merging origin/main at b19e565 (Windows 11, no GPU used,
2026-12-04): ruff check and format clean, contract and OpenAPI files up to date; backend 4396
passed, 11 skipped (the skip added here: real Telea, `cv2` isn't installed); generated types
clean, lint and typecheck clean, frontend 350 passed (23 files), build OK.

New tests (116 backend, 3 frontend), all on **synthetic** clips (a smooth still pattern with a
checkered red square, 160x120, 10 fps, lossless H.264):
`tests/render/test_render_remove.py` (a moving square's place equals the background within 6
grey levels per pixel, rendered and exported; a never-moving square covered without OpenCV,
inpainted with a stand-in inpainter, and with real Telea when `cv2` is installed (skipped on CI);
a panning background covered and listed; no plates, a hole, a region outside the plate, no track,
a lost track; another mask drawn over a fill; F-63 not keeping a removed person; with a look;
plate cache round trip and key; the fill following a shape, and the padded box when the shape
is missing or fails), `tests/test_contract_remove.py` (versions 1 to 4 round trips,
older versions refusing a removal, storage header rewrite, the rule refusal, the example),
`tests/agent/test_remove_templates.py` (phrasings, the asked-about ones, the not-stolen ones,
the reply), `tests/toolbox/test_remove_tools.py`, `tests/test_api_remove.py` (chat -> state ->
v4 file -> export pixels -> cached plates -> undo; moving camera in the export's issues; the
review queue and "change effect" with a removal; background people asked and nothing written),
`tests/live/test_rules.py` (refused live), `frontend/src/components/Player.fixes.test.tsx`.

**Not tested:** real footage of any kind, so nothing is known about how it looks on a real
scene (lighting changes, shadows, a person who stands still for long, detector misses); the
camera check's threshold on real handheld or tripod video; Telea's look on a person-sized hole;
SAM 2.1 shapes as the fill region (only a hand-made ellipse mask in the renderer tests); the
preview's look in a real browser (jsdom only, not opened in a browser); any speed or memory
number (none measured).

## Decisions made
- D-038 (alex as lead): `remove` as an `Effect` type, `schema_version` 4 written only when used.
- Covering falls back to the strongest **blur** over the padded box (the project's standard
  hide), not a black box.
- All numbers (2 s chunks, 2 s window, 0.25 s samples, 0.3 exclusion padding, 4-level camera
  limit, 10% free area, inpaint radius 5) are guesses, not measured.
- No "main person" heuristic was added (largest box, most screen time): asked instead.

## Next steps
- Run it on real still-camera clips (the benchmark clips on the team drive) and look at the
  seams, the plate switches every 2 s, and the camera check's false alarms.
- A learned video inpainter (ProPainter / E2FGVI) behind the same `remove` effect for moving
  cameras; a `remote` backend for it.
- A notion of the main person (largest / longest on screen / F-52 identity) so "remove the people
  in the background" can be planned.
- Feather the fill's edge; cross-fade plates between chunks.

## Gotchas
- The state route now says `schema_version: 4` for every project; the timeline file says 4 only
  once a removal is in it (an undone one still counts: the op stays in the log).
- `npm run dev` / `uv sync` without the `vision` extra means **no inpainting**: a person who never
  moves is covered, not removed, and the export says so.
- A person no detector found is in the plates like any background; if they stand still in more
  than half the samples they can show up in a fill.
- The plate cache key includes every track, so re-analysing or drawing a box anywhere makes the
  next export compute plates again.
