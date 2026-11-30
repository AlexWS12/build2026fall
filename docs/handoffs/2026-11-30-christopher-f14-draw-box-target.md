---
author: christopher
date: 2026-11-30
branch: christopher/f14-draw-box-target
features: [F-14]
base: v0.4.0 @ e54d7da
head: 7f56855
status: ready for review
---

# F-14 rebased onto main after #43 and #44, with the fixes from the #50 review

> **Shared files** (`HANDOFF.md`, "Shared files"): the same ones as in the [first F-14 entry](2026-11-26-christopher-f14-draw-box-target.md): the hand-only `mask_targets` tool in `toolbox/registry.py`, `POST /api/projects/{id}/targets`, and `frontend/src/api/`. The only new change to them this round is the `/targets` docstring, so `openapi.json` and `generated/schema.ts` were regenerated. The contract is unchanged.

## What changed
This continues the [2026-11-26 entry](2026-11-26-christopher-f14-draw-box-target.md), which describes the feature itself.

- **Rebased onto `origin/main` at `e54d7da`.** That's after #44 (F-10b, and F-42 "remove a mask"), #45 and #43 (F-44 preview before apply).
  - 9 files conflicted: `registry.py`, `test_hand_tools.py`, `App.tsx`, `client.ts`, `index.ts`, `Player.tsx`, `session.ts`, `useSession.ts` and `ARCHITECTURE.md`.
  - Every conflict was two additions side by side. Each was resolved as main's entry, then F-14's, each one whole. In `registry.py`, `client.ts` and `useSession.ts`, the conflict boundary fell inside an entry, so "keep both" would have broken them.
  - `App.tsx` gives the player both `onRemoveMasks` and `onTarget`, with `editable={canEditByHand(session)}`. `mock.ts` merged cleanly.
  - `openapi.json` and `schema.ts` were regenerated and checked, not merged by hand.
- **Fitting with F-44 and F-42** (`29df25f`). Git doesn't flag any of these:
  - `POST /targets` answers 409 while a cut or keep waits for its go-ahead, like every other hand edit since #43. The session refuses `target_started` then too.
  - The F-14 session tests build `Sync` and `Snapshot` with F-44's `pending` and `pendingError`.
  - Entering target mode drops a selected mask (#44) and makes masks unselectable under the target layer. Before, Delete could remove a mask that was hidden under the layer.
- **Eduardo's review of #50:**
  - **Important** (`3365dd2`): once `addTarget` has answered, the mask is written. A failed read after that no longer says "Couldn't mask that". The reply goes in the chat, whatever could be read is shown, and a second line says the player couldn't be refreshed.
  - **Important** (`3365dd2`): `targetsAt` now uses the server's rule (`render/geometry.py`, `TrackPath`). A box held more than 0.5 s from a keyframe is lost, also in the middle of a keyframe gap longer than 1 s. So the layer never outlines a target that `/targets` then refuses.
  - **Nits** (`cbbbac6`):
    - After weak steps, the move found on reacquiring is spread over the missed steps.
    - The box size is clamped to `FollowSettings.min_scale`..`max_scale` (0.5 to 2 times the drawn size).
    - `_normalized` checks the box after rounding.
    - A `ValidationError` from the follower gets its own 500 message.
    - A long, thin drag is sent as a box.
  - **Not done:** a cap on how long a follow runs. The project stays busy (409 for chat, undo and review) for the whole follow. See the timing under "How to check it".

## How to check it
```bash
cd backend
uv run pytest -q tests/vision/test_follow.py tests/test_api_targets.py tests/toolbox
uv run pytest -q --ignore=tests/benchmark
uv run ruff check && uv run ruff format --check
uv run python -m vibe.api --check        # openapi.json is current
cd ../frontend
npm ci                                   # first time only
npm test
npm run lint && npm run typecheck
```

Results: Windows 11 Home, AMD Ryzen 7 5700U, 13.8 GB RAM, no GPU used. Python 3.12.4, Node 22.14.0. Run on 2026-11-30 at `7f56855`.
- **Backend:** 1803 passed, 2 skipped, 2 failed (5 new this round), with `--ignore=tests/benchmark`. The 2 failures are the known Windows-only ones, which #51 also reports on main: `test_writing_keeps_the_timeline_permissions` (POSIX chmod) and `test_a_pending_file_that_cant_be_written_raises_and_leaves_the_old_one`. This branch doesn't touch their files or the code they test.
- **Frontend:** 169 passed (6 new this round). tsc and oxlint pass.
- **Ruff and the OpenAPI check** pass.
- **Long clip:** `follow_box` took **15.2 s** to follow a box both ways on a generated clip: 180 s, 1920 × 1080, 25 fps, H.264 with a keyframe every 2 s. The target was a 160 × 120 px textured patch circling slowly, drawn at 1:30. It was followed from 0:00 to 2:59.9 (2250 keyframes, no losses). The project answers 409 to chat, undo and review for that long. This is one run of a throwaway script on this laptop, not the benchmark harness, and the target is an easy one.

**Not tested:**
- **The browser, after the rebase.** The F-14 and F-44 and #44 interplay is covered by unit and App tests only.
- **CI** hasn't run on the rebased branch.
- **Real footage and long real clips.** The timing above uses a generated clip.

## Decisions made
None is architecture-level.
- **A box thinner than the server's minimum goes to the server**, and its 422 message shows in the chat. The UI doesn't keep its own copy of `MIN_BOX`, so there's one place that decides.
- **When the reads after a target fail, the UI shows what could be read.** If the timeline came back but the tracks didn't, the new mask's track is missing, and the preview covers the whole frame for it (fail closed). The chat says to reopen the project.
- **The scale limits** (0.5 to 2 times the drawn size) are starting points, not tuned values.

## Next steps
- **Push the rebased branch** (a force push) and answer the review threads on #50. Then wait for CI and Eduardo's merge.
- **Decide on the long-clip cap** from the timing above: a maximum span to follow in each direction (fail closed, the rest held and sent to review), or a background job.
- **#51 (F-61 captions)** changes the same frontend files: `Player.tsx`, `App.tsx`, `client.ts`, `index.ts`, `mock.ts` and the generated types. Whichever merges second rebases. #49 (F-15 draft) does too.
- **Still open from the first entry:** F-42 "correct a box" (it can reuse `follow_box`), a label picker, and tuning `FollowSettings` on labelled clips.

## Gotchas
- **On Windows, vitest can fail to load every suite** ("failed to find the current suite") when the shell's working directory has a lowercase drive letter (`c:\...`). It loads a second copy of vitest. Run it from `C:\...`.
- **A route docstring is part of the API spec.** After changing one, run `uv run python -m vibe.api` and `npm --prefix frontend run gen:api`, or `--check` fails CI. #43 hit this too.
- **`npm run gen:api` writes LF line endings.** With `core.autocrlf=true`, an unchanged `schema.ts` can show as modified. If `git diff` is empty, restore it with `git checkout`.
- **Without `node_modules`, `npx tsc` installs an unrelated package called `tsc`.** Run `npm ci` first, then `npm run typecheck`.
