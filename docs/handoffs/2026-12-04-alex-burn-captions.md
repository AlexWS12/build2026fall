---
author: alex
date: 2026-12-04
branch: alex/burn-captions
features: [F-61]
base: untagged @ 4f51608
head: 870c14e
status: ready for review
---

# F-61 follow-up: export with burned-in captions (optional, off by default)

> **Shared files changed, heads-up needed:**
> - **API route:** `POST /api/projects/{id}/exports` takes a new optional query parameter, `captions=none|burn` (default `none`). Without it the route behaves exactly as before. `openapi.json` and `frontend/src/api/generated/schema.ts` are regenerated.
> - **Frontend API client:** `ApiClient.exportVideo(projectId, burnCaptions?)` and `useSession().exportVideo(burnCaptions?)` take an optional flag. `Toolbar`'s `onExport` now receives a boolean, and it has a new optional prop, `canBurnCaptions`.
> - **Renderer:** `export(..., captions=None)` takes a new keyword argument. `vibe.render` exports `CaptionBurner`.
>
> No contract change, no new op, no `schema_version` bump, no new dependency (Pillow and numpy were already in). **Feature freeze:** this is a new (additive) feature, so it merges only if the sprint lead says yes.

## What changed
- **`vibe/render/burn.py`** (new): `CaptionBurner(cues, width, height).draw(image, output_time)` draws the cue showing at that time onto one RGB frame.
  - The cue's lines are drawn white with a dark outline, on a translucent dark box, centred near the bottom.
  - The font size is 5.5% of the frame height, at least 10 px. It shrinks when the widest line would take more than 92% of the width (portrait video).
  - Each cue is drawn once into a small RGBA patch with Pillow and blended onto every frame it covers with numpy. Frames without a cue come back unchanged (the same array).
  - The font is Pillow's built-in default (`ImageFont.load_default(size=…)`, Pillow ≥ 10.1; the lock has 13.0). Nothing is downloaded or committed.
  - Pure and per-frame (no files, no network), so live mode could reuse it.
- **`export(..., captions=cues)`** burns the cues after the masks, on the cropped encodable frame, at the frame's output time. `captions=None` (the default) skips it entirely.
- **Route:** `?captions=burn` builds the cues exactly as `GET .../captions` does in output timing (`make_cues(transcript, state, timing="output", duration=…)`). So cut words are gone, times shift with the cuts, and muted words are not drawn (D-024 unchanged: derived, not an op).
  - No transcript: **422** "can't burn in captions: no transcript yet. Transcribe the video first, or export without captions." Nothing is rendered.
  - A corrupt cached transcript: **503**, as on `GET .../captions`.
  - A transcript whose words are all cut or muted: the export succeeds, and its `issues` say "no captions burned in: no words are left after the cuts and mutes".
- **UI:** a "Burn in captions" checkbox left of Export, off by default. It's disabled (with a tooltip saying why) until the video has a transcript in the session, which includes the transcript brought back on reopen. A refused burn shows as "Export failed: …" with the server's reason, like any other export error.
- **Not done:** no chat phrasing ("export with captions"); the planner is untouched.

## How to check it
```
cd backend
uv run pytest tests/render/test_render_burn.py tests/test_api_captions.py -q
cd ../frontend
npx vitest run src/components/Toolbar.test.tsx src/api/client.test.ts
```
In the app: open a project, click Transcribe, tick "Burn in captions", Export. The downloaded MP4 shows the captions at the bottom; cut a stretch and export again and they still line up with the speech.

## Results
- **Backend:** `uv run pytest -q` at `870c14e` (Windows 11, no GPU): 3,605 passed, 10 skipped, 1 failed (3,577 + 10 skipped with `tests/test_settings.py` deselected, then that file alone: 28 passed, 1 failed). The failure, `test_settings.py::test_saved_settings_are_used_and_the_file_is_private`, is the known Windows-only POSIX file-mode check, not from this branch.
- **New tests** (all GPU-free, no ffmpeg CLI; clips are made with PyAV):
  - `tests/render/test_render_burn.py` (11): bottom-centred and only in the caption area, input frame untouched, no cue means the same frame back, two lines are taller than one, size follows the frame height, long lines shrink on portrait frames, tiny frames clip without failing; export draws on frames inside each cue and not outside it (and nothing in the top half during a cue), cue times after a cut, muted words not drawn, `captions=[]` decodes identically to the plain export.
  - `tests/test_api_captions.py` (+5): burn vs plain export differ only at the bottom during a cue, burn follows a trim, 422 without a transcript (and the plain export still works), all words muted gives the issue line, a bad option is 422.
  - Frontend: Toolbar checkbox (off by default, ticked sends `true`, disabled without a transcript never sends `true`) and the client's URL with and without `?captions=burn`.
- `ruff check` and `ruff format --check` clean. Frontend: `npx tsc -b` clean, `npx vitest run` 296 passed, `npx oxlint` clean.
- **Looked at by eye:** patches rendered at 1280×720 and 360×640 read clearly (white on a dark box, outlined). Not checked in a browser or on a real talking clip.
- **Speed not measured.** Each cue's patch is drawn once; per frame it's one float blend of the box region.

## Decisions made
- **A query parameter, not a JSON body:** the route had no body, and `GET .../captions` already takes its options as query parameters. Additive: an old client sends nothing and gets the old export.
- **422 for "no transcript"** (not 404 as on `GET .../captions`): the project exists and the export is refused for a reason the user can fix, like other export refusals.
- **The burn draws after the masks**, so a caption is never blurred by a mask under it. Captions only show words the audio keeps, so this can't reveal anything muted.

## Next steps
- The sprint lead decides whether it goes in during the freeze.
- Optional chat phrasing ("export with captions") if the planner owner wants it.
- Non-Latin scripts: the default font has no CJK/Thai glyphs, so those draw as boxes. A font option (a system font if found, or an openly licensed one) would fix it.
- Maybe a position or size option (top, larger) if people ask.

## Gotchas
- `make_cues` needs the source `duration` (`_probe`) so no cue runs past the end, same as the captions route.
- Very small frames (the 32×32 API test clip) get the 10 px minimum and the box is clipped to the frame; that's expected.
