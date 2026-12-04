---
author: eduardo
date: 2026-12-02
branch: eduardo/f62-multi-clip
features: [F-62]
base: v0.6.0 @ 338ecdf
head: ebd3246
status: ready for review
---

# Multi-clip projects, phase 1: join clips on upload, reorder before the first edit, "the second clip" in chat

> **Heads-up: shared files.** Not posted to the team chat yet. This branch changes:
> - **API routes:** `POST /api/projects` takes several `file` parts; new `PUT /api/projects/{id}/clips`. `openapi.json` and `frontend/src/api/` updated (`createProject(files: File[])`, `reorderClips`).
> - **Storage layout:** `ProjectInfo.clips`, `STORAGE_VERSION` 2. Single-clip projects are still written as version 1, so older code opens them.
> - **Toolbox:** `ToolContext.clips`, and `resolve_time` reads "the second clip" / "clip 3" / "the last clip". No tool names or arguments changed.
> - **Contract:** unchanged.

## What changed
- `backend/src/vibe/video/join.py` (new): joins clips into one MP4. The first clip sets the frame size and rate. Other sizes are letterboxed, other rates are resampled, a clip without sound is silent for its length, and a photo is shown for 3 s. At most 20 clips.
- Storage (`storage/store.py`): `ClipRef`, `ProjectInfo.clips`, `create_project(..., clips=)`, `set_clips`. Reads versions 1 and 2.
- API (`api/projects.py`):
  - Several uploads are each stored by their own hash, then joined into the project's video.
  - `PUT /clips` joins the clips again in a new order, only while the op log is empty. Otherwise it answers 400.
- Planner and toolbox:
  - The `CLIP` grammar is in `toolbox/timecodes.py`, and `resolve_range(..., clips)` uses it.
  - The executor maps clips to on-screen time, so these phrases still work after a cut.
  - The mute/unmute/denoise templates no longer swallow "clip" in "mute clip 2".
- Frontend:
  - The start screen accepts several files (videos or photos). They go into an ordered list with move up/down/remove, then a "Join N clips" button. A single file still uploads straight away.
  - The timeline has a Clips lane. Its move buttons show only before the first edit.
  - A reorder reloads the joined video with a `?v=<hash>` query, so the browser doesn't play the old file from its cache, and then analysis starts again.
- Docs: Storage section and a phase 2 open question in `docs/ARCHITECTURE.md`; the F-62 row in `docs/ROADMAP.md`.

## How to check it
- `cd backend && uv run pytest`: **3096 passed, 2 skipped** (re-run at `ebd3246`, 2026-12-02, macOS arm64). New tests: `tests/video/test_join.py`, `tests/test_api_clips.py`, and clip cases in `tests/test_storage.py` and `tests/toolbox/test_time_range.py`. `uv run ruff check`, `ruff format --check` and `python -m vibe.api --check` are clean.
- `cd frontend && npm test`: **236 passed** (re-run at `ebd3246`). `npm run typecheck`, `npm run lint` and `npm run build` are clean.
  - **Possibly flaky:** one run of seven had **2 failures in one test file**. It ran at the same time as the backend suite. The other six runs passed, three of them with three suites running at once to load the CPU, so I couldn't reproduce it or tell which tests failed. If it shows up in CI, check the new multi-clip tests in `App.test.tsx` first: they wait on the joined project opening.
- In the browser (`npm run dev`, `VIBE_BACKEND=local`):
  - Created a project from 2 videos and a PNG with curl. The Clips lane showed 0:00–0:04, 0:04–0:07 and 0:07–0:10.
  - Moving the photo earlier rejoined the video. The photo, letterboxed, showed at 0:05, and analysis ran again.
  - "mute the second clip" replied "Muted 0:04–0:07." After that the move buttons were gone. No console errors.

## Not tested
- The start screen's clip list was only checked in tests (`App.test.tsx`), not by eye in the browser.
- Long or large clips: joining re-encodes everything during the upload request, and nothing has measured how long that takes.
- Variable-frame-rate and rotated phone clips in a join.

## Decisions made
- Phase 1 needs no contract change: ops refer to times in the joined video. Reordering after edits (phase 2) is left as an open question in ARCHITECTURE, not decided.

## Next steps
- Post the shared-files heads-up, then push and open a PR. The branch is on `origin/main` as of `338ecdf`, so no rebase is needed yet. This is a feature during the Sprint 7 freeze, so it merges after the demo unless the lead agrees.
- Phase 2: reorder, add or remove clips after edits, and analysis per clip (see ARCHITECTURE "Open questions").

## Gotchas
- A reorder makes a new video hash, so the old analysis doesn't apply. The UI starts a new analysis.
- The mock client refuses several files (503): joining needs the real backend.
