---
date: 2026-12-04
author: alex
branch: alex/dry-run-6
features: [F-15, F-34, F-52, F-62, F-63, F-65]
version_base: v0.7.0 + 8 PRs (725cc6c)
---

# Sixth demo dry run: everything merged after v0.7.0 works on the demo data; one runbook line changes

After [dry run 5](archive/v0.7.0/2026-12-04-alex-demo-dry-run-5.md) (the final runbook), nine PRs landed: #129 (keep only the main speaker), #130 (F-15 shapes, off by default), #131 (F-65 looks applied, off by default), #132 (clip changes from chat), #133 (blur everyone except me, offline), #134 (background edits), #135 (dev server reload). This run checks the runbook on top of them.

**How it was run:** Windows 11, stub backend, `VIBE_DATA_DIR=C:/vd` (the demo clip with its cached analysis and transcript, no cached speaker turns), through the API (`POST /requests`, preview accept / reject, undo / redo, export), on `725cc6c`. The UI was checked separately on generated clips (clip swap from chat in the browser: the Clips lane and the player follow without a reload). One run, not a benchmark.

## What works
- **Old projects open.** The four projects in `C:/vd`, written as `schema_version` 1, all answer `GET` project, state, history, messages, tracks, review and preview with 200, and keep their history.
- **Runbook steps 1–5, 7–10, 13, 15, 23, 25 give the same replies as in dry run 5.** "Analysed · 5 targets"; "Blurred 3 faces…"; "Blurred 1 person, leaving the person in red visible…"; "Pixelated 2 people… (0:05–0:10)"; "From now on, every face is blurred…"; noise and isolate-voice replies; the face-cut preview discarded with nothing changed; the silences preview applied; undo / redo N / all; export H.264 1280×720 + AAC with no issues.
- **New:** `blur the background` → "Blurred the background; the people stay as they are (the whole video)."; `turn the background green for the first 5 seconds` → "… (0:00–0:05)"; `unblur the background` → "Brought back the original background…". A timeline is written as `schema_version` 3 only after a background edit (D-037).
- **Step 6 changed:** `blur everyone except me` no longer says it works only in live mode. With nobody enrolled: "no face is enrolled as id_me on this machine, so I can't tell you apart from anyone else. To fix it, enroll once…", nothing changed. With a face enrolled (`python -m vibe.modules.identity enroll`, see #133) it masks everyone not surely you. Not tried here with a real enrollment.
- `keep only the main speaker` with no speaker turns asks for them (gives the diarize command); `keep only the man` still gets the "which part should I keep" reply (not taken as a voice request).

## Not checked or different on this clip
- Steps 11, 12 (speakers) and `keep only the main speaker` applied: no speaker turns cached in `C:/vd`. Copy the diarization into `cache/<sha256>/speakers/` as the runbook says.
- Steps 14 and 16: this clip's cached transcript has no "weather" or "goodbye", so they answer "nothing said is about 'the weather'" / "'goodbye' isn't said", nothing changed. Use the clip the runbook was written for.
- Steps 17–22, 24, 26–32 (hand edits, Target, trim, Point out, burned captions, reload, review, photo, Settings, delete) were not repeated: no PR since run 5 touched them, except #132's write path, which every chat request now uses and which passed all of the above.
- Real models, the GPU, a webcam: still never tried in a dry run.

## Runbook changes
- Step 6 (`blur everyone except me`): the new reply above. Good lead-in still: "enroll once and it works on this video too".
- New, optional, after step 5: `blur the background`, then `unblur the background`. Needs the analysis (people).
- New, optional, on a 2-clip project: `swap clips 1 and 2`, `remove the second clip` → Apply, Undo.
- `demo-stable` can't open projects created on main after #131 (`schema_version` 2/3): if you fall back to it, upload the clip again.

## Gotchas
- If port 8000 is taken or reserved on the demo laptop, set `VIBE_API_PORT` in the shell for `npm run dev` (#126).
- After #135 a `uv sync` / `uv run` while `npm run dev` runs no longer restarts (or stops) the backend.
