---
author: christopher
date: 2026-11-30
branch: christopher/f14-draw-box-target
features: [F-14]
base: v0.4.0 @ e54d7da
head: 967f8bf
status: ready for review
---

# F-14: click a target or draw a box around anything in the player, and it's masked through the clip

> **Shared files changed** (`HANDOFF.md`, "Shared files"), so post a heads-up in the team chat before merging:
> - a new hand-only tool `mask_targets` in `toolbox/registry.py`;
> - a new route `POST /api/projects/{id}/targets`, with `openapi.json` regenerated;
> - `frontend/src/api/`: `addTarget`, the `TargetRequest` and `TargetReply` types, and the regenerated `generated/schema.ts`.
>
> The contract is unchanged (no `schema_version` bump).
>
> **Open PRs that touch the same files:** #51 (F-61 captions) in `Player.tsx`, `App.tsx` and `frontend/src/api/`; #47 (F-10 analysis) in the session files; #49 (F-15, draft) in `Player.tsx` and `frontend/src/api/`. Whichever merges second rebases. In those files the conflict boundaries tend to fall in the middle of an entry, so take main's file and add the other branch's entry back whole (see "Gotchas").

This entry replaces the 2026-11-26 one, which it merges.

## What changed
- **Box follower (`backend/src/vibe/modules/vision/follow.py`, new).** `follow_box(path, t, box, track_id=..., label=...)` follows a box drawn on the frame at `t` forwards and backwards through the clip. It returns a `Track` with `source="user"`, plus where it stopped in each direction (`lost_before` / `lost_after`).
  - It matches with zero-mean normalized cross-correlation (FFT plus integral images) on grey frames scaled to 320 px wide, about 10 frames a second. It tries 3 box sizes per step and follows the target's speed.
  - The box size stays within `min_scale`..`max_scale` (0.5 to 2 times the drawn size), so it can't creep on noisy footage. After weak steps, the move found on reacquiring is spread over the steps the target was unseen.
  - **numpy only:** no model, no GPU and no new dependency, so it runs on tier 0 laptops and in CI. It's a classical tracker, not an AI module, so it has no stub / local / remote split.
  - **Fails closed.** The drawn frame's keyframe is `user` (conf 1), and a weak match becomes an `uncertain` keyframe. After `lost_after` (0.5 s) of no match, or when most of the box has left the frame, it stops in that direction. If the clip ends while the target is still missing, that also counts as lost.
  - **At most 60 s each way** (`FollowSettings.max_seconds`), because the project is busy while a box is followed. Stopping there is reported like a loss, so the rest of the clip gets the same held box and review items. `capped_before` / `capped_after` say it was the limit.
  - Going backwards, it decodes 32 sampled frames at a time and reverses them, so it doesn't seek back to a keyframe for every frame.
  - The settings in `FollowSettings` are starting points, not tuned values.
- **Hand tool `mask_targets` (`toolbox/registry.py`).** It's `add_mask` with literal track ids, in `HAND_TOOLS` next to `confirm_mask` and `remove_mask`, so the planner never sees it. Plan validation keeps `add_mask`'s targets `$ref`-only.
- **Route `POST /api/projects/{id}/targets` (`backend/src/vibe/api/targets.py`, new file, included in `app.py`).** The body is `t` plus either `point` or `box`, an optional `effect` (default blur) and an optional `label` (default `object`). The reply's `how` says what happened:
  - `picked`: a click on a followed target (detector or drawn). The smallest box under the click wins, so a face inside a person box can be clicked.
  - `matched`: a drawn box that an existing track fills (IoU ≥ 0.5). That track is masked, so drawing over a detected person, or drawing the same thing twice, doesn't add a copy.
  - `followed`: any other box. It's followed, saved with `save_user_tracks`, then masked.
  - Picked and matched tracks are masked `while_tracked`, as F-13 does for one described target. A followed box is masked over the whole clip (see "Decisions made").
  - The mask is one `mask_targets` op with source `user` and its own request id, so undo takes it back. If writing the mask fails, the new track is removed again.
  - The reply text says the followed span and where it stopped, e.g. "Blurred your box and followed it from 0:00 to 0:05.9." or "… I stopped following it before 0:30 and after 2:30, so the mask stays where it was last seen there. I follow a box at most 1:00 each way." The stretches past a stop go to the review queue.
  - Errors:
    - 400: nothing under a click, `t` past the end, or the toolbox refuses.
    - 409: the project is busy, or a cut or keep waits for its go-ahead (F-44), like every other hand edit.
    - 422: a bad body (both or neither of `point`/`box`, a box out of 0..1 or under 0.5% of the frame, an unknown effect, an odd label).
    - 500: the video or the project's files can't be read, or the follower made a track the contract refuses, with no server path in the message.
- **Player (`frontend/src/components/TargetLayer.tsx`, new, plus a small hook-up in `Player.tsx` and `App.tsx`).**
  - A **Target** toggle next to Preview / Original. Turning it on pauses the video and covers the picture with a layer that outlines what's followed at this frame (dashed and named; drawn tracks in yellow).
  - The outlines use the server's rule (`render/geometry.py`, `TrackPath`): a box held more than 0.5 s from a keyframe is lost, past the track's ends and in the middle of a keyframe gap over 1 s. So it never outlines a target that `/targets` then refuses.
  - A click sends the point. A drag draws a yellow box and sends it on release. A drag under 1% of the picture both ways counts as a click; a long, thin drag is a box.
  - A bar under the picture picks Blur / Pixelate / Black box and has **Done**. Escape also leaves target mode.
  - Clicks are ignored while the project is busy or a preview waits (`canEditByHand`). Entering target mode drops a mask selected with #44's click-to-select, and masks can't be selected under the layer.
  - Helpers (`targetsAt`, `CLICK_SLOP`) are in `components/targets.ts`.
- **Session (`state/session.ts`, `useSession.ts`).** A new `targeting` activity ("Following your target…"), refused while a preview waits. On settle it takes the server's timeline, history, review queue and tracks, and puts the reply in the chat as a note. A failure says "Couldn't mask that: …". Once the server has answered, the mask is written: if reading the timeline or the tracks back fails after that, the reply still goes in the chat, whatever was read is shown, and a second line says the player couldn't be refreshed.
- **Docs:** F-14 roadmap row, and an "as built" bullet under "Human in the loop" in `ARCHITECTURE.md`.

### How the branch got here
- 2026-11-26: built on the Linux cloud workspace, on `7b8273f`.
- 2026-11-27: rebased onto `7b8273f` with #46 and #48. #48's trim conflicted in the API mock, the session and the spec files.
- 2026-11-30, on Chris's Windows laptop:
  - Rebased onto `e54d7da`, after #43 (F-44 preview before apply), #44 (F-10b and F-42 "remove a mask") and #45. 9 files conflicted: `registry.py`, `test_hand_tools.py`, `App.tsx`, `client.ts`, `index.ts`, `Player.tsx`, `session.ts`, `useSession.ts` and `ARCHITECTURE.md`. Each was resolved as main's entry, then F-14's, each one whole, and the spec files were regenerated.
  - Fitted with F-44 and #44 (`29df25f`): the 409 while a preview waits, the selection dropped in target mode, and F-44's `pending` fields in the F-14 tests.
  - Fixed Eduardo's review of #50: the two important findings in `3365dd2`, four nits in `cbbbac6`, and the follow limit in `967f8bf`.

## How to check it
```bash
cd backend
uv run pytest -q tests/vision/test_follow.py tests/test_api_targets.py tests/toolbox   # follower, route, hand tools
uv run pytest -q --ignore=tests/benchmark
uv run ruff check && uv run ruff format --check
uv run python -m vibe.api --check        # openapi.json is current
cd ../frontend
npm ci                                   # first time only
npm test
npm run lint && npm run typecheck
```

By hand: `npm run dev` at the repo root, upload a clip (H.264; Chrome won't play MPEG-4 Part 2), pause on a frame, click **Target**, and drag a box around something. The chat says what it followed. Click **Done**, and the preview mask follows the target as it plays. Then **Export**. Undo takes the mask back. On an analysed video, the outlined targets can be clicked.

Results on 2026-11-30 at `967f8bf`: Windows 11 Home, AMD Ryzen 7 5700U, 13.8 GB RAM, no GPU used, Python 3.12.4, Node 22.14.0.
- **Backend:** 1805 passed, 2 skipped, 2 failed (51 of them F-14's), with `--ignore=tests/benchmark`. The 2 failures are the known Windows-only ones, which #51 also reports on main: `test_writing_keeps_the_timeline_permissions` (POSIX chmod) and `test_a_pending_file_that_cant_be_written_raises_and_leaves_the_old_one`. This branch doesn't touch their files or the code they test.
- **Frontend:** 169 passed (23 of them F-14's). tsc and oxlint pass.
- **Ruff and the OpenAPI check** pass.
- **A long clip:** a generated 180 s, 1920 × 1080, 25 fps H.264 clip, with a keyframe every 2 s and a 160 × 120 px textured target circling slowly, drawn at 1:30.
  - With the 60 s limit, `follow_box` took **10.4 s**. It followed 0:30 to 2:30 (1501 keyframes) and reported both ends as stopped at the limit.
  - Before the limit, it took 15.2 s for the whole clip (2250 keyframes).
  - The project answers 409 to chat, undo and review for that long. Each figure is one run of a throwaway script on this laptop, not the benchmark harness, and the target is an easy one.

End to end in the browser, on 2026-11-26 (Linux, headless Chrome through Playwright, before both rebases). The clip was a generated 6 s, 640 × 360, 25 fps H.264 clip with a textured target walking across a textured background.
- I drew the box at 0:02. It was followed both ways, 0:00 to 0:05.9 (75 keyframes), with no losses and an empty review queue.
- In the preview at 0:04, the mask sat on the target.
- The export had no issues. I checked how much detail was left inside the target at 7 times from 0:00.2 to 0:05.8, as the mean absolute difference between neighbouring pixels: 8.6–9.0 in the source, 0.1–0.2 in the export. Away from the target it stayed the same (1.8 → 1.8, 2.1 → 2.2).
- The reply arrived 1.3 s after the drag. That's the wall time of one run on that machine, not a benchmark.

**Not tested:**
- **The browser since the rebases.** The F-14, F-44 and #44 interplay is covered by unit and App tests only.
- **Real footage** (people, lighting changes, occlusion by other people). Every test uses generated clips.
- **Clicking an outlined detector target in the browser.** The route tests cover `picked` and `matched` with cached tracks.
- **A long real clip, and the limit on a slower machine.**
- **CI on the latest push.**

## Decisions made
None is architecture-level.
- **A followed box is masked over the whole clip,** not `while_tracked`. Where the follower lost the target or stopped at the limit, the renderer holds its last box, marked lost, and the review queue lists that stretch. So a weak tracker never quietly unmasks something, and the person sees where to look. Picked and matched tracks come from the detector or an earlier box, and are masked while tracked, as F-13 does for one described target.
- **A follow goes at most 60 s each way,** so drawing a box never holds the project for long, whatever the clip's length. Past the limit, the clip is handled like a lost target. For a long video, draw another box further along. A background job could lift the limit later, but the 409s and the reply would need a progress state.
- **numpy template matching, not OpenCV or a model.** OpenCV isn't a dependency (adding it is a shared-file change), and Chris is tier 0. When a GPU tracker lands (SAM 2, or F-15's segmenter), `follow_box` is the one function to swap.
- **A hand tool instead of letting `add_mask` take literal ids.** This keeps the planner unable to invent track ids, like `confirm_mask` (D-021) and #44's `remove_mask`.
- **Undo removes the mask but keeps the drawn track** in `tracks.user.json`. Geometry isn't in the op log, and an unmasked track changes nothing in the render. Drawing over it again reuses it (`matched`).
- **New boxes are labelled `object`.** The UI has no label picker yet, so the timeline shows "object 1", "object 2".
- **A box thinner than the server's minimum goes to the server,** and its 422 message shows in the chat. The UI keeps no copy of `MIN_BOX`, so one place decides.
- **When the reads after a target fail, the UI shows what was read.** If the timeline came back but the tracks didn't, the new mask's track is missing, so the preview covers the whole frame for it (fail closed), and the chat says to reopen the project.

## Next steps
- **Eduardo's merge**, once CI passes. Then #51 and #47 rebase over it.
- **F-42 "correct a box"** can reuse `follow_box`: when a box is dragged to a new spot, re-follow from there. ARCHITECTURE "Direct manipulation" describes that behaviour. It also needs to take back `reviewed` over the corrected range (ARCHITECTURE, "Known limitation").
- **A label picker** (person / face / plate / object) in the target bar, so the timeline and the review queue say what was drawn.
- **Tune `FollowSettings`**, the limit included, on the F-09b labelled clips and on a slower laptop.
- **The review panel's note for unanalysed videos** says masks on detected targets cover the whole frame. With only drawn boxes, that note is misleading. It's paulallain's F-41 file, so I didn't change it.

## Gotchas
- **A flat target can't be followed.** Zero-mean NCC scores a patch with no detail as 0, never a false match, so the follower stops right away. The mask then holds the drawn box, marked lost after 0.5 s, and the review queue lists it. Drawing a box with a little background around the target gives it edges to match.
- **A target half out of the frame isn't matched,** because matching needs the whole patch inside the frame. Following stops at the last full sighting, and the renderer's held, growing box covers the exit.
- **Target mode covers the video's own controls.** Seek with the timeline, or press Done.
- **Don't resolve conflicts in the hand-edit lists by blindly keeping both sides.** In `registry.py`, `client.ts`, `mock.ts` and `useSession.ts`, conflict boundaries fall in the middle of an entry, so "keep both" gives broken code. Take main's file and add the other entry back whole.
- **Some breaks from a rebase aren't conflicts.** After #43, `/targets` had to refuse while a preview waits, and F-14's session tests needed F-44's new fields. Run both suites after a rebase, not only the conflicting files' tests.
- **A route docstring and a field description are part of the API spec.** After changing one, run `uv run python -m vibe.api` and `npm --prefix frontend run gen:api`, or `--check` fails CI.
- **Test clips for the browser must be H.264.** PyAV's `mpeg4` clips (used by the backend tests) don't play in Chrome. `ffmpeg -c:v libx264` works.
- **On Windows, vitest can fail to load every suite** ("failed to find the current suite") when the shell's working directory has a lowercase drive letter (`c:\...`). Run it from `C:\...`.
- **`npm run gen:api` writes LF line endings.** With `core.autocrlf=true`, an unchanged `schema.ts` can show as modified. If `git diff` is empty, restore it with `git checkout`.
- **Without `node_modules`, `npx tsc` installs an unrelated package called `tsc`.** Run `npm ci` first, then `npm run typecheck`.
