---
author: jean
date: 2026-11-30
branch: jean/f60-photos-as-one-frame-videos
features: [F-60]
base: v0.6.0 @ a79b4c8
head: be2428f
status: ready for review
---

# F-60 photos as one-frame videos: JPEG, PNG and WebP become a one-frame MP4 on upload and from the CLI

> **Heads-up, shared files (no contract change, no route change).**
> - `backend/pyproject.toml` / `backend/uv.lock`: **Pillow** is now a backend dependency (`pillow>=11`; the lock already had 13.0.0 through an optional extra, so it only moved into the main group).
> - `backend/src/vibe/api/projects.py`: `POST /api/projects` now turns a photo into a one-frame video before probing it. Same route, same arguments, same responses; the OpenAPI spec is unchanged (its test passes). HEIC, RAW, SVG and GIF uploads get 400 with a message saying why.
> - **Renderer (F-04, paulallain): a refactor with no behaviour change.** In `render/export.py`, `_to_bt709` is now public as `to_bt709`, and the stream setup `_write` did inline moved into two public helpers, `encodable_size` and `add_video_stream`. `_write` calls them, so exports are encoded exactly as before (all render tests pass), and photos are encoded with the same settings instead of a copy.
> - **No contract change**, so `schema_version` is unchanged. Storage is untouched.
>
> Please tell paulallain (renderer helpers), eduardo (`vibe/video` CLI) and alex (API route, Pillow) in the team chat.

## Summary
A photo is converted once, when it's added, into a one-frame H.264 MP4 (1/30 s at 30 fps, no sound, tagged BT.709 with the renderer's own encoder settings), and then stored and used like any other clip. So probe, analysis, every mask effect, cuts and export work on photos with no change downstream. The EXIF orientation is applied first, so a portrait shot stays portrait. Formats that would need extra decoders, or aren't single photos, are refused with a named error and a message that says what to do instead.

## What changed
- **`backend/src/vibe/video/photo.py` (new):**
  - `photo_to_video(source, out_path) -> PhotoInfo` writes the one-frame MP4. On failure nothing is left at `out_path`.
  - `identify(path)` names the picture format from its content (`JPEG`, `PNG`, `WEBP`, `GIF`, `HEIC`, `SVG`, `RAW`...), or returns `None` for anything that isn't a picture, such as a video. The suffix is only used to name RAW files that nothing can read.
  - Accepted: JPEG (including MPO, which some cameras write; its first picture is the photo), PNG (transparency is dropped) and WebP.
  - Refused with `UnsupportedImage`:
    - HEIC and camera RAW, because Pillow ships no decoder for them. TIFF-based RAWs (NEF, CR2, DNG) show up as TIFF and are refused too; CR3 is detected by its `crx` brand.
    - SVG, because it's a drawing, not pixels.
    - GIF, and any animated picture.
    - Pictures smaller than 2×2.
  - Refused with `UnreadableImage`: empty, corrupt or truncated files. Both errors subclass `ImageError`. Pydantic's `ValidationError` isn't caught in the module.
  - EXIF orientation is applied with `PIL.ImageOps.exif_transpose`, with no custom EXIF code.
  - Odd sizes are cropped to even with the renderer's `encodable_size`, as exports already are.
  - Photos over `MAX_SIDE` = 4096 px on the long side are scaled down to fit, and `PhotoInfo.scaled` says so.
  - Encoding uses the renderer's `add_video_stream` and `to_bt709`. The same photo always gives byte-identical MP4s, so storage keeps it once.
  - `PhotoInfo` builds on the contract's `Model` base (`extra="forbid"`, `frozen=True`). `fps` is `str(Fraction)` (`"30"`), the same way the `vibe.video probe` CLI prints it.
  - `vibe.video` doesn't import the module, because it imports the renderer and the renderer imports `vibe.video`.
- **`backend/src/vibe/video/__main__.py`:** a new `photo` command.
  - `photo shot.jpg shot.mp4` writes the video and prints `PhotoInfo`.
  - `photo shot.jpg [--name NAME]` stores it and creates a project in `VIBE_DATA_DIR`. The name applies to every submission, including the same photo again.
  - `--name` together with an output path is refused (exit 2) rather than ignored.
  - `ImageError`, `StorageError`, `ValidationError` and `OSError` print one `error:` line with exit 1, never a traceback.
- **`backend/src/vibe/api/projects.py`:** the upload hook described above.
- **`backend/src/vibe/render/export.py`:** the helpers described above.
- **`backend/pyproject.toml`, `backend/uv.lock`:** Pillow.
- **Tests:**
  - `backend/tests/video/test_photo.py` (28 tests):
    - JPEG, PNG and WebP each give a 1-frame, 1/30 s, soundless MP4, and the SHA-256 from `Storage.add_video` matches the stored file;
    - a 2000×1500 round trip (size, colour within H.264 tolerance, BT.709 tags);
    - EXIF orientation 6 (200×100 stored → 100×200 frame, white half on top), and a photo without EXIF that isn't turned;
    - odd sizes, scaling, transparent PNG, byte-identical re-encodes stored once;
    - the refusals, each matched on its own message: HEIC (by name and disguised as `.jpg`), CR3, TIFF-as-`.nef`, SVG, still GIF, animated GIF, animated WebP;
    - empty, garbage and truncated files, and a non-`.mp4` output;
    - the CLI.
  - `backend/tests/integration/test_photo_end_to_end.py` (6 tests, a new folder):
    - a photo stored as a project, then `add_mask` through the toolbox on a hand-drawn box with blur, pixelate and box, then `export` gives a 1-frame MP4. Inside the box is hidden, and outside it matches an unedited export;
    - a cut over the whole photo: `cut_range` refuses it (`ToolError`, nothing written), and a raw `Cut` reaching the renderer raises `NothingToRender` with no file written. So "cut a one-frame video" fails safe instead of producing an empty file;
    - uploading a PNG through the API gives a project on a 1-frame `.mp4`, and uploading a HEIC gives 400 with the HEIC message.
- `docs/ROADMAP.md`: the F-60 backlog row is `in progress` with my branch.

## How to check it
From `backend/` (no GPU, no ffmpeg CLI needed for these):

```
uv sync
uv run pytest tests/video/test_photo.py tests/integration -v
uv run pytest -q
uv run python -m vibe.video photo path/to/photo.jpg out.mp4
uv run python -m vibe.video probe out.mp4
```

The probe should show `frame_count` 1, `fps` `"30"` and `audio` null, with the width and height upright. **Not checkable in the app yet:** the upload picker only offers videos (`accept="video/*"` in `frontend/src/components/Landing.tsx`). The backend accepts photos, and `test_uploading_a_photo_creates_a_project_on_a_one_frame_video` covers the route.

Results on this machine (Windows 11, no ffmpeg CLI on PATH, so tests that generate clips with ffmpeg were skipped):
- photo tests: 34 passed;
- full backend suite: 2015 passed, 142 skipped.

## Mutation check
Each mutation was applied to `photo.py`, the photo tests were run, and the file was restored:
1. `exif_transpose` replaced by a no-op → `test_exif_orientation_6_turns_the_frame_upright` fails.
2. width and height swapped in `PhotoInfo` → 12 tests fail, including `test_round_trip_keeps_size_and_colour_tagged_bt709`.
3. the HEIC refusal removed → **at first no test failed.** The file still fell through to the generic "HEIC isn't supported" refusal, and the tests only matched "HEIC". I tightened the refusal tests to match each format's own message. Now 3 tests fail, and the same 3 fail if HEIC detection is removed entirely.

## Decisions made
- **Convert on add, don't teach the pipeline about stills.** `probe` refuses still images ("duration unknown", checked on PNG, JPEG and WebP), so the alternative meant changing F-03 and F-04. Converting keeps every module unchanged and per-frame-ready.
- **30 fps, one frame (1/30 s).** Picked by me (jean) over a 1 s still at 1 fps.
- **Exports of a photo are one-frame MP4s.** There's no `--as-image` export: getting the still back from H.264 4:2:0 would soften colour detail, so that needs its own design.
- **4096 px long-side cap**, chosen so exports stay playable in browsers and analysis stays quick. Scaling is reported in `PhotoInfo.scaled`, but not in the upload response.

## Open questions
- **paulallain (F-04):** OK with `to_bt709`, `encodable_size` and `add_video_stream` being public and used from `vibe/video/photo.py`? It means `vibe.video.photo` depends on `vibe.render`; the package `vibe.video` itself still doesn't.
- **Everyone:** is 4096 px the right cap, and should the UI say when a photo was scaled?
- **Colour profiles:** photos are treated as sRGB. An embedded Adobe RGB / Display P3 ICC profile isn't converted, so wide-gamut photos will look slightly muted. Pillow's `ImageCms` could fix that in a follow-up.
- **Frontend (F-07 owner):** the upload picker is `accept="video/*"` (`frontend/src/components/Landing.tsx:131`), so photos can't be picked in the app. Adding `image/jpeg,image/png,image/webp` is a one-line change in someone else's file; not made.

## Next steps
- Review and merge.
- Maybe: ICC → sRGB conversion, a "scaled" note in the upload reply, a still-image export.

## Gotchas
- `str(Fraction(30, 1))` is `"30"`, not `"30/1"`. The contract has no fps field; the API reports `fps` as a float.
- Pure per-pixel noise loses about 7.5 per channel through one H.264 encode at CRF 18. Compare against an unedited export, not the source photo, when checking that pixels outside a mask are untouched.
- Changing a route's docstring changes the generated OpenAPI spec, so `test_openapi_spec_is_up_to_date` fails. The upload note is a code comment for that reason.
