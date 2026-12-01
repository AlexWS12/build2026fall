---
author: paulallain
date: 2026-12-01
branch: paulallain/f22-cut-by-content
features: [F-22]
base: main @ 48fd77d
head: 4415547
status: ready for review
---

# F-22: "cut the parts with the dog" (cut by on-screen content)

> **Shared files changed, heads-up needed:**
> - **Toolbox:** two new tools, `find_on_screen` (query) and `cut_ranges` (edit), and a new `Returns` kind `time_ranges` (`toolbox/spec.py`, `tools.py`, `registry.py`).
> - **Planner:** new template phrases. No existing phrasing changes; regression tests pin that.
> - **`docs/ARCHITECTURE.md`:** D-030 (Proposed).
>
> No contract, API route or dependency changes. **Feature freeze:** this is a new feature, so it merges only if the sprint lead says yes.

## What changed
- **`find_on_screen(label)`** returns the source-time ranges where detector tracks with that label are on screen.
  - It uses sure keyframes only (`uncertain` boxes never cause a cut), and ignores hand-drawn boxes.
  - Stretches split at gaps over 1 s and merge across tracks. Anything shorter than 0.5 s is dropped, counted, and mentioned in the reply ("Left in 1 brief sighting under half a second"). Ranges are padded by 0.25 s and rounded out to the 0.25 s grid. These numbers are not measured.
  - It refuses with a plain reason, and never cuts on a guess, when:
    - the label is unknown, after ignoring case and spaces (the reply lists the 80 COCO names plus `face` and `license_plate`);
    - the video has no analysis;
    - nothing with that label was seen, or nothing was seen clearly.
- **`cut_ranges(time_ranges)`** writes one `Cut` per range in a single request, so undo brings them all back. It refuses ranges that together remove the whole video.
- **Executor:** passes the `time_ranges` ref from one step to the next. Times stay in source time, the same as `find_speech`, and replies show on-screen time.
- **Preview and reply:**
  - `cut_ranges` is a heavy tool, so the request always gets an F-44 preview first.
  - The reply reads: "Cut 3 parts where a dog is on screen (0:04–0:09, ...)."
- **Templates:** these now plan `find_on_screen` followed by `cut_ranges`:
  - "cut/remove/delete (every/all) (the) part(s)/scene(s)/bit(s)/section(s)/moment(s) with/where/showing (a/the) <noun> (appears/is on screen/shows up)"
  - "cut wherever <noun> appears"

  Plurals and a few synonyms work (puppy, bike, phone, people, plate). These are not covered and are still asked about:
  - words for one individual, such as "the man" or "someone", since a label finds everyone with it;
  - descriptions, such as "the dog in red";
  - bare "remove the dog", which means erasing it from the frame (F-15).

## How to check it
```
cd backend
uv run pytest tests/toolbox/test_find_on_screen.py tests/toolbox/test_cut_ranges.py tests/agent -q
uv run python -m vibe.toolbox find_on_screen --tracks <tracks.json> --duration <s> --args '{"label": "dog"}'
```
In the app, on a clip analysed with a COCO detector (the default `tv-frcnn-mobile`), type "cut every part with the dog". The reply is a preview with the new length; Accept applies it, and Undo brings it all back.

## Results
- **Tests:** `uv run pytest --ignore=tests/benchmark -q` on main at `c1d5501`: 2623 passed, 4 skipped (Windows 11). `ruff check` and `ruff format --check` are clean.
- **Real detections:** a 20 s webcam recording, analysed with `tv-frcnn-mobile` on the RTX 3050 Laptop (Windows 11).
  - "tv": 2 ranges, with 20 uncertain keyframes left out.
  - "refrigerator": refused, because it had only uncertain keyframes (this run came before short sightings were counted too).
  - "person" and "dog": refused as not seen. That recording was the masked live output, so the person was already blurred.
- **Not tested:**
  - the full chat flow in the browser (the API preview test covers request, preview and accept);
  - a clip with a real dog;
  - false positives on real footage.

## Decisions
- **D-030 (Proposed):** a find-then-edit pair with a `time_ranges` list kind, always previewed; detector labels and sure keyframes only.

## Next steps
- Ask the sprint lead whether F-22 goes in during the freeze.
- Measure the merge, drop and pad constants on an F-09b clip that has animals or cars.
- Later: descriptions via F-13 (`targets` ref, with unsure items left out), "mute where X is on screen", and "keep only the parts with X".

## Gotchas
- **Earlier cuts count** (follow-up to the #88 review, branch `paulallain/f22-review-fixes`): `cut_range` and `cut_ranges` refuse a cut that, together with the cuts already made, would remove the whole video, and `find_on_screen` leaves out time that's already cut, so the reply never lists a 0:02–0:02 part. One existing API test (`cut the first half` then `cut 0:00 to 0:05` → "nothing to render") now sets up its empty timeline directly, because the second request is refused.
- **Faces-only analysis:** "no dog was seen" may mean nobody looked for dogs. The cache doesn't record which detectors ran (D-026).
