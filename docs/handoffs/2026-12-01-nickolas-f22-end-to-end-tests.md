---
author: nickolas
date: 2026-12-01
branch: nickolas/f22-end-to-end-tests
features: [F-22]
base: v0.6.0 @ d30bf31
head: (see the PR)
status: ready for review
---

# F-22 end-to-end tests: from the app's Analyse route to an export with no frame of the dog

Builds on [paulallain's F-22 entry](2026-12-01-paulallain-f22-cut-by-content.md). That entry lists "the full chat flow" and "a clip with a real dog" as not tested. This doesn't add a real dog: no clip in the benchmark set has animals, and this laptop has no PyTorch or GPU. It does run every step between them for real, on the CPU, with the stub color detector as the only stand-in. Tests only: no code, shared files or API changes.

## What changed
- **`backend/tests/test_api_onscreen.py`** (new, 6 tests). A generated 10 s clip has a green square, the "dog", on screen at 2–4 s and 6–7 s. Nothing is handed over: the app's Analyse route runs `stub:color=green,label=dog` (local backend, every 3rd frame as in the app), and the real planner reads "cut every part with the dog".
  - **Preview, then accept:** the reply says "Cut 2 parts where a dog is on screen (…)", nothing is written before accept, and after accept there are 2 cuts. Each one covers its sighting and reaches at most 1 s past it.
  - **Export:** decoded frame by frame, the export has **no frame with the dog**, and its length is 10 s minus the cuts (±0.2 s). A guard test checks that the dog does survive encoding in the source (30 of 100 frames), so "0 seen" means it was cut.
  - **Undo and redo:** one Undo brings both parts back, and Redo cuts both again.
  - **Reject:** after Reject, the export still shows the dog and is 10 s long.
  - **Nothing looked for dogs:** with the same clip analysed by a detector that calls the square a "face", the request is `not_applied`, the reply says "no dog was seen", there are no cuts and no preview waits.
- **`docs/ROADMAP.md`:** my F-34 Sprint 7 row is done (#77).

## How to check it
```bash
cd backend && uv run pytest -q tests/test_api_onscreen.py   # 6 passed
```
Full suite on Windows 11 at `d30bf31` plus this branch: `VIBE_BACKEND=stub uv run pytest -q --ignore=tests/benchmark` gives 2535 passed, 108 skipped (no PyTorch or OpenCV extras here). `ruff check` and `ruff format --check` are clean.

**The tests can fail:** with `cut_ranges` changed to write only its first range, 2 of them fail (the cuts and the export). Checked, then restored.

**Seen in one run (a test run, not a benchmark):**
- Cuts at 1.75–4.25 s and 5.75–7.25 s, for a dog on screen at 2–4 s and 6–7 s. That's the 0.25 s padding on each side.
- The export is 6.0 s.
- The reply's ranges are rounded to tenths ("0:01.8–0:04.2").

## Decisions made
None.

## Next steps
- **A real dog:** pick a licensed clip with an animal (Pexels, as F-09b), analyse it with `tv-frcnn-mobile` (needs `uv sync --extra cpu --extra vision`, or the RTX 5070), and look at the export. Paul's constants (1 s gap, 0.5 s drop, 0.25 s pad) are still not measured.
- **The reply's rounding:** the reply says 0:01.8 for a cut that starts at 1.75 s. That's display rounding, and the cut itself is right. Worth knowing if someone compares the reply with the timeline.

## Gotchas
- `test_api_onscreen.py` imports its fixtures from `test_api_projects.py`, like `test_api_preview.py` does, so renaming `upload`, `get`, `export`, `client` or `storage` there breaks it.
