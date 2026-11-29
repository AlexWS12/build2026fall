---
author: paulallain
date: 2026-11-29
branch: paulallain/f61-captions
features: [F-61]
base: main @ e54d7da
head: fca6738
status: ready for review
---

> **Shared files changed:** the API route `GET /api/projects/{id}/captions` in `backend/src/vibe/api/projects.py`, `backend/src/vibe/api/openapi.json`, and the UI side of the API (`frontend/src/api/`: client, index, mock, generated schema). The edit-timeline contract, the toolbox and the dependencies are **not** changed (no `schema_version` bump). D-024 needs the team's agreement. Post a team heads-up before merging.

# F-61: captions (.srt / .vtt) from the transcript, following cuts and mutes

## What changed
- **Caption module** (`backend/src/vibe/render/captions.py`): `make_cues` cuts the cached transcript into cues (at most 2 lines of 42 characters, 0.8 to 6 s on screen, breaking at pauses, sentence ends and cuts). Words inside a cut are dropped, no cue spans a cut, and words that overlap a mute are dropped too. `timing` is `output` (times shifted for the cut video) or `source`. `to_srt` and `to_vtt` write the files; `cue_at` is the per-frame lookup a future burn-in would use. Pure: no files, no network.
- **Route:** `GET /api/projects/{id}/captions?format=srt|vtt&timing=output|source`. Read-only: it never transcribes, takes no lock, and returns 404 until the video has a transcript (503 when the cached one is unreadable). It does not refuse while an F-44 preview waits; captions follow the applied timeline.
- **Frontend downloads:** the Transcript panel has SRT and VTT download buttons (`TranscriptPanel.tsx`).
- **CC toggle:** the Player has a CC button (`Player.tsx`). It loads a source-timed VTT as a text track, so cue times match the player's clock. The URL carries a `&v=` key, so the track reloads after an edit. CC shows over the edited preview only (hidden in Original mode, which plays the unedited video).

## How to check it
```bash
uv run --directory backend pytest -q
uv run --directory backend ruff check .
uv run --directory backend ruff format --check .
uv run --directory backend python -m vibe.api --check
npm --prefix frontend test
npm --prefix frontend run lint
npm --prefix frontend run typecheck
npm --prefix frontend run build
npm --prefix frontend run gen:api && git diff --exit-code frontend/src/api/generated
```

Results, run on the branch at e3e81cf:
- Backend: `uv run --directory backend pytest -q --ignore=tests/benchmark`: 1811 passed, 2 skipped, 2 failed (the two Windows-only failures below, which predate F-61).
- Frontend: `npm --prefix frontend test`: 150 passed (8 files).
- Machine: Windows 11, no GPU.
- `tests/benchmark` can't be collected on Windows (it imports the Unix-only `resource` module; this predates F-61). Two Windows-only failures also predate F-61: `tests/toolbox/test_toolbox_cli.py::test_writing_keeps_the_timeline_permissions` and `tests/test_storage.py::test_a_pending_file_that_cant_be_written_raises_and_leaves_the_old_one`.

Manual UI check, done on 2026-11-29 at `f8efad0` against the real backend (stub mode, a separate data folder), in Chromium (the app's browser pane). Steps:
- Uploaded a 12 s generated clip and seeded the transcript cache with three sentences (0.5-2.55 s, 3.5-6.65 s, 8.0-10.35 s), then pressed Transcribe (it reads the cache).

What happened:
- The Transcript panel showed "Download .srt" and "Download .vtt"; the SRT had the three cues at those times.
- CC turned the subtitles on over the video; at 0:04 it showed "Today we show how captions / follow every edit." on two lines.
- "cut the first 5 seconds", then Apply: the track reloaded (new `&v=` key) with CC still on. The cue that straddled the cut now starts at 5.0 s ("captions follow every edit."), and the downloaded SRT starts at 00:00:00,000 (times shifted by 5 s).
- "mute 0:03 to 0:04" (output time, so source 8-9 s): the last cue lost "This part will" and reads "be cut later on.".
- Original mode hid the CC button and the subtitles; back to Preview, CC was still on.
- No console errors from this feature (the only errors are the existing 404s from `/preview` when no preview waits).

Tests written for this branch: `backend/tests/render/test_captions.py` (cue rules, cuts, mutes, output and source timing, SRT and VTT writers, line and overlap limits) and `backend/tests/test_api_captions.py` (the route: formats, timing, 404 and 503, read-only), plus `frontend/src/components/Player.test.tsx`, `frontend/src/api/index.test.ts` and `frontend/src/App.test.tsx`.

## Decisions made
- **Derived, not an op** (D-024, Proposed): captions are made on request from the cached transcript and the timeline, like the review queue (F-41). Nothing is stored and there is nothing to undo.
- **Sidecar only for now:** `.srt` and `.vtt` downloads. Burn-in will need an op (`add_captions` with a style) and a text rasteriser, decided then.
- **Muted words are dropped** (fail closed). The option `muted_placeholder` exists in the code and is off.
- **The route doesn't refuse while an F-44 preview waits:** captions follow the applied timeline, not the proposal.
- **The limits are guidelines, not measured.** They are common subtitling numbers; nothing here measures reading speed on our videos.

## Next steps
- Burn-in: needs an op and Pillow or a similar rasteriser (shared files, a decision in D-024's follow-up).
- Write the sidecar beside each export, so it matches that export's timing.
- The panel only knows a transcript after Transcribe is pressed in the session. Reopening a project needs a press, which reads the cache.

## Gotchas
- Downloads follow the current timeline, so a file may not match an older export.
- A padded mute can also drop a neighbouring word (fail closed).
- CJK line length counts characters, not display width.
- Whisper word timing is unmeasured, so a word at a cut edge may be dropped or kept.
