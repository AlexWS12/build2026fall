---
author: eduardo
date: 2026-12-02
branch: eduardo/vision-settings
features: [F-10]
base: v0.6.0 @ 4d4f9a6
head: 2f7daea
status: ready for review
---

# Vision thresholds in Settings, with a confirmation and "Analyse again" when they change

> **Heads-up: shared files.** Not posted to the team chat yet. This branch changes:
> - **API routes:** `GET`/`PUT /api/settings` gain `vision`; `GET /api/projects/{id}/tracks` gains `outdated`; `POST .../analysis` now runs again when the tracks in use were made with other settings. `openapi.json` and `frontend/src/api/` updated.
> - **Storage:** `data/settings.json` can hold a `vision` object (written only when a value differs from its default).
> - **`vibe/settings.py`** (a shared file): also changed on `eduardo/topic-judge-settings`, so whichever merges second will need a small manual merge.
>
> **Feature freeze:** Sprint 7 is bug fixes only. This is a feature, so it needs the sprint lead's (Alex's) go-ahead before merging.

## What changed
- **Settings → Detection** (`SettingsDialog.tsx`): four thresholds, each with its D-022 default, a hint, and "Reset to defaults":
  - **Face box size:** YuNet's `grow`, 1–4, default 2.2.
  - **Face confidence threshold:** 0.05–0.95, default 0.6.
  - **Person confidence threshold:** the tracker's `min_conf`, 0–1, default 0.3.
  - **Uncertain below:** the tracker's `uncertain_below`, 0–1, default 0.5.
- **The confirmation:** saving a changed threshold opens "Analyse again with the new thresholds?".
  - It lists each change and says boxes don't change until each video is analysed again, which takes about as long as the first analysis.
  - If a value masks less than the tested default (smaller boxes, higher thresholds, lower uncertain-below), it adds an amber warning.
  - Focus starts on Cancel. Escape closes only the confirmation; a second Escape closes Settings.
  - Saving anything else (planner, keys) doesn't ask and doesn't send `vision`.
- **Backend** (`vibe/settings.py`, `config.py`, `modules/vision/analysis.py`):
  - `SavedSettings.vision` holds the values, rounded to 2 decimals so near-equal values give the same cache key.
  - `vision_analysis(root)` builds the app's `VisionAnalysis` from them.
  - When `VIBE_VISION_DETECTORS` is set, it picks the detectors, so the face settings don't apply (the page shows them locked); the tracker settings still do.
  - **At the defaults, the specs and cache key are exactly the same as before**, so existing analyses stay valid. A test pins this.
- **Analysing again** (`api/projects.py`):
  - The route used to skip any video that already had tracks, so new thresholds would never have taken effect. It now runs (or replays from the cache) whenever the set in use isn't the current settings' set, and always makes the result the video's default.
  - On the stub backend, a video keeps its tracks unless the current settings' set is cached, because stub can only replay.
- **Header** (`App.tsx`): an analysed project with `outdated: true` shows an amber **"Old thresholds · Analyse again"** button. After the thresholds are saved, the app re-reads the flag (`checkAnalysis`).

## How to check it
- `cd backend && uv run pytest`: **3207 passed, 2 skipped** (at `2f7daea`, 2026-12-02, Apple M2, macOS). `ruff check`, `ruff format --check` and `python -m vibe.api --check` are clean.
- `cd frontend && npm test`: **265 passed**. `npm run typecheck`, `npm run lint` and `npm run build` are clean.
- New tests:
  - `tests/test_settings.py`: the default key is unchanged; saved values reach the analysis; env detectors ignore the face settings.
  - `tests/test_api_settings.py`: defaults, saving, rounding, keeping, range limits (422), the env flag.
  - `tests/test_api_projects.py`: `outdated` until analysed again, a new default, switching back replays the first set; on the stub backend, a set it can't make isn't flagged.
  - `SettingsDialog.test.tsx`: confirmation, Cancel, save body, Escape, range limits, locked face fields.
  - `App.test.tsx`: "Analyse again" re-runs and goes away.
- In the browser (`npm run dev`, `VIBE_BACKEND=local`): Settings → Detection, set face box size to 1.6, Save. The confirmation shows `Face box size: 2.2 → 1.6` and the amber warning. Cancel saves nothing (`data/settings.json` unchanged). No console errors.

## Not tested
- **No real re-analysis in the browser.** I didn't save new thresholds or press "Analyse again" in the running app; both are covered only by the automated tests, which use the stub detector.
- **No numbers for the new values.** Nobody has measured how other thresholds do on the labelled clips. D-022's figures (0 faces exposed on 3 clips; `grow` 1.8 leaked 1/42) are still the only measured ones. Use `benchmark report` before recommending a value.
- **Remote backend:** not tried. The model server rebuilds the analysis from its settings, which now include the thresholds, so it should work.

## Decisions made
- **The thresholds are global**, like the planner and judge choices, not per project. The cache is shared per video, so per-project values would fight over each video's default set.
- **No hard floor on risky values.** The page warns when a value masks less than the tested default but still allows it: it's the user's call, and the review queue is where to check.
- **The Analyse button now resets a video's default to the app's set.** A default picked from a model comparison on the command line now shows "Analyse again", and pressing it replaces that default. It doesn't happen on its own.
- No decisions-log row: D-022's defaults are unchanged, and this only makes them adjustable.

## Next steps
- Get the sprint lead's go-ahead (feature freeze), post the shared-files heads-up, then review.
- Merge with `eduardo/topic-judge-settings`: expect a conflict in `backend/src/vibe/settings.py` (both add to the module).
- If smaller face boxes matter for the demo: run `benchmark report` on the 3 face-labelled clips at the chosen `grow` and threshold, and record the exposure numbers.

## Gotchas
- **What looks "too big" may not be YuNet.** Head fallback boxes (the full width of the top 30% of a person box, wherever no face box covers the head) and the 25% extra padding on uncertain boxes are often bigger than YuNet's. Face box size doesn't change those. The review queue labels them `uncertain`.
- Changing a threshold re-runs detection over the whole video (about 0.3 s per frame at D-022's settings on an M2, CPU). Switching back to earlier values replays the cached set instantly.
- A value equal to its default is saved as `null`, so it follows the default if D-022's values ever change.
