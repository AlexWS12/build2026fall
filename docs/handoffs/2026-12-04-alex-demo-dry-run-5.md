---
author: alex
date: 2026-12-04
branch: alex/dry-run-5
features: [demo]
base: untagged @ 993726a
head: see the branch's last commit
status: ready for review
---

# Fifth and final demo dry run (demo day): no blockers; every fix from #117, #118, #120 and #121 seen working; a few small cosmetic bugs

No feature code changed. This repeats the [fourth dry run](2026-12-04-alex-demo-dry-run-4.md) on `main` at `993726a`, after today's merges: #117 (captions after a speaker mute, cut the silences beside a cut), #116 (F-65 generated looks, off by default), #118 ([dry run 4 polish](2026-12-04-alex-polish-dry-run-4.md)), #120 ([dry run 3 backend](2026-12-04-alex-dry-run-3-backend.md)) and #121 ([dry run 3 frontend](2026-12-04-alex-dry-run-3-frontend.md)). Stub mode, Windows. Every result below was seen on screen, in API replies, in the project files or in the exported file. Anything not checked is under "Not tested".

**Setup used:** Windows 11 Pro, AMD Ryzen 7 9700X, RTX 5070 (unused: `VIBE_BACKEND=stub`). Node 22, uv, ffmpeg 8.0.1. The built-in browser pane (Chromium) at its own 800×600, and emulated 1366×768 for most of the walk. A fresh worktree (`npm install` and `uv sync` clean) and a throwaway `VIBE_DATA_DIR=C:/vd5`.

**Ports:** 8000 was held by another app again. Backend on 8015, frontend on 5185 through an untracked `frontend/vite.dryrun5.config.ts` (`mergeConfig` of the repo config with only the `/api` proxy changed), deleted afterwards. Clips were fed to the page's file input from a small local CORS file server (scratch, not committed). Bug 9 of run 4 (proxy hard-wired to 8000) is still open.

**Test clips (synthetic, never committed), as in run 4:** `demo.mp4` (20 s, 1280×720, H.264 + AAC: moving red block, still blue block, green square at 0–5, 7–12, 14–20 s, a greyscale `testsrc2` patch at the bottom-middle, a 220 Hz warble in 0.5–4, 4.2–6, 6.5–9.5, 12.5–16, 17–19.5 s over quiet pink noise); `gap.mp4` (6 s, green face at 0–2 and 4.5–6 s, `--max-gap 3`); `red3.mp4` (3 s); `photo.png` (800×600). Cache: the vision CLI with the same stub detectors as run 4 (5 tracks on `demo.mp4`), a hand-written 6-line transcript ("budget" ×2, "secret", "hello", "weather", "thanks", "goodbye") and the F-32 fixture as `speakers/fixture-00000000.json`, all copied in before the project was opened.

**Tests on this commit:** backend `uv run pytest -q --ignore=tests/benchmark`: 3690 passed, 9 skipped, 0 failed. Frontend `npx vitest run`: 320 passed (21 files); `npx tsc -b` clean.

## Summary for today
- **No blockers.** The whole demo path works on stub, in the order below, with no ordering workarounds left from run 4.
- **Seen fixed today:**
  - **#117:** after `mute speaker 2`, CC still shows speaker 1's lines and the SRT keeps 5 cues (only speaker 2's words are gone). `cut the silences` after the weather cut now joins the pause across it (source 9.79–16.69 is one cut) and a second try says no pause is left; the export's longest silence is 0.59 s (run 4: 1.57 s).
  - **#118:** a Target box on flat background gives a 400 "I lost your box straight away…", `timeline.jsonl` and `tracks.user.json` unchanged (same md5), header still 5 targets, Review "All clear". Target reply "followed it from 0:00 to 0:13" and "Trim to 0:01.3–0:11.9" / "Trimmed to 0:01.3–0:11.9." are on-screen time after a cut. "Remove pixelation" / "Remove black box" labels. One "face 1" outline after Move box. Move box disabled in a lost gap, with the hint. Settings opens in about 2 s (was 4 s).
  - **#120:** `blur everyone except me` says identity works only in live mode for now. `cut the first half` on a photo is refused. With the Local planner and no Ollama, "make it better" says "The local model (Ollama) isn't answering…".
  - **#121:** CC is drawn sharp above a blur at the bottom of the frame. A photo plays right after upload. Editing the hash switches projects (and to the start screen). The header says "red3 + 2 more" after + Add a clip. Undo notes "a trim", "an added clip", "a clip move". Transcript times and "Pointing at what you clicked at 0:06" are on-screen time after cuts, and a cut line is struck through.
  - **#116 (`VIBE_CODEGEN=stub`):** `make it black and white` renders a greyscale preview with the face black box and the patch blur still on it; nothing is written to the timeline.
- **New small bugs:** see (b). None of them changes what gets exported.

## (a) Final runbook

### Install and start (Windows, PowerShell, from the repo root)
```powershell
npm install
cd backend; uv sync; cd ..
```
Fill the cache the evening before (same `VIBE_DATA_DIR` for the CLI and the server; forward slashes). For speakers on stub, copy the diarization into `cache/<sha256>/speakers/` **before opening the project**.
```powershell
$env:VIBE_DATA_DIR = "C:/vd"; $env:VIBE_BACKEND = "stub"; uv run --directory backend uvicorn vibe.api.app:app --port 8000
```
```powershell
cd frontend; $env:VITE_API_MODE = "http"; npx vite --port 5173 --strictPort
```
**Check that nothing else is on port 8000 first** (`netstat -ano | findstr :8000`): the Vite proxy only talks to 8000. Open http://localhost:5173; the badge says "Backend: ok (stub)". Leave **Settings → Planner on "Commands only"** unless a model server is running. Present at 1920×1080 (at 1366×768 the video is about 358×202 with the Target bar open).

### The demo, in order
"Safe" means it worked today. Times are for the 20 s clip. After a cut, chat, Target, trim, the transcript and Point out all read on-screen time.

| # | Do or type | What happened today | Live? |
|---|---|---|---|
| 1 | Drop the clip | Editor opens "Analysed · 5 targets". | safe |
| 2 | `blur all faces` | "Blurred 3 faces, each while on screen (the whole video)." | safe |
| 3 | `blur everyone except the person in red` | "Blurred 1 person, leaving the person in red visible (the whole video)." | safe (colour wording on stub) |
| 4 | `pixelate everyone from 5 seconds to 10 seconds` | "Pixelated 2 people, each while on screen (0:05–0:10)." Say "seconds" both times: "from 5 to 10 seconds" still asks seconds or minutes. | safe |
| 5 | `always blur faces` | "From now on, every face is blurred (the whole video)." Timeline: "Standing rules: blur every face (whole video)". | safe |
| 6 | (if asked) `blur everyone except me` | "Keeping you visible by who you are (identity enrollment, F-52) works only in live mode for now…", nothing changed. Good lead-in to the live segment. | safe |
| 7 | **Transcribe**, then **CC** | "6 lines", "Speaker 1:" / "Speaker 2:" labels, CC draws the line. | safe |
| 8 | `mute where he says secret` | "Muted 0:05.1–0:05.8." | safe |
| 9 | `reduce the background noise`; `remove the finger tapping and the computer fans` | "Added noise reduction to the whole video." / "Turned down everything but the voices over the whole video." | safe |
| 10 | `mute the man` | Asks for "speaker 1" or "speaker 2"; nothing changed. | safe |
| 11 | `mute speaker 2` | "Muted speaker 2 the whole video." **CC stays right** (fixed): at 0:07 it shows "The budget looks", at 0:05 (speaker 2) nothing. | safe |
| 12 | `mute speaker 3` | "…this video has no speaker 'S3' (speakers: S1, S2). Nothing was changed." | safe |
| 13 | `cut every part with a face` → **Discard** | Preview "Cut 3 parts where a face is on screen (…)", "0:20 → 0:03 (0:17 removed)"; Discard: "Discarded the preview. Nothing was changed." | safe |
| 14 | `cut the part where they talk about the weather` → **Apply** | "Cut the part about the weather (0:12.5–0:16)." | safe on stub with a cached transcript |
| 15 | `cut the silences` → **Apply** | "Cut 2 silent parts, pauses of 1 s or more (0:09.8–0:12.5, 0:12.5–0:13.2).", "0:16.5 → 0:13.1". The two pieces are one pause either side of the weather cut (bug 2: the wording). A second `cut the silences`: "no pause of 1 s or longer was found". Works in any order now. | safe |
| 16 | `mute where he says goodbye` | "Muted 0:11.8–0:12.7." (on-screen) | safe |
| 17 | Click a mask → **Pixelate**, **Black box** | "Changed the mask on face 1 to pixelation…" / "…to a black box…"; the red button reads "Remove pixelation", then "Remove black box". | safe |
| 18 | **Move box**, drag, **Save box** | "Moved the box on face 1 at 0:01. Undo puts it back." Target mode then shows one "face 1". | safe if you say it fixes about one frame step |
| 19 | **Target** → Mask now → drag around the **textured** patch → **Done** | "Blurred your box and followed it from 0:00 to 0:13." (on-screen). A box on flat background now says "Couldn't mask that: I lost your box straight away… Nothing was changed." and really changes nothing. | safe |
| 20 | **CC** with the patch blurred | The caption is drawn sharp over the top of the blurred patch. | safe |
| 21 | Trim handles → **Trim to …** | "Trim to 0:01.3–0:11.9", chat "Trimmed to 0:01.3–0:11.9.", timeline "Kept source 0:01.3–0:18.8." | safe |
| 22 | Select person 2 → **Remove blur** | "Removed the blur on person 2. Undo brings it back." | safe |
| 23 | **Undo, Undo, Redo** (0.2 s apart), `undo the last 3 edits`, `redo everything` | "Undid: a mask removal." "Undid: a trim." "Redid: a trim." / "Undid the last 3 edits." / "Brought back all 4 undone edits." | safe |
| 24 | **Target** → **Point out** → click a person, then `pixelate this until 0:08` | "Pointing at what you clicked at 0:06…" (on-screen; source 7.3), "Pixelated what you pointed at, while it's on screen (0:00–0:08)." | safe |
| 25 | **Export** → **Download export** | ~5 s wall clock (one run, not a benchmark). 10.6 s, 1280×720, H.264 + AAC. "1 spot to check": "muting a speaker also silenced someone talking over them (0:02.2–0:02.7)" (output time). Face region black (0,0,0), patch blurred (std 65.7 → 15.8). | safe |
| 26 | Tick **Burn in captions** → **Export** | ~5 s. Same 10.6 s; captions at the bottom only where words are kept (none in speaker 2's turns), drawn over the blurred patch. | safe |
| 27 | Reload | Export link (marked "Out of date" after later edits), "1 spot to check", transcript with speaker labels, "Kept source…" come back. | safe |
| 28 | Review (on `gap.mp4`, `blur faces`): **Cut 2.5 s**, Undo, **Confirm** | "Target lost · face 1 · 0:02–0:04.5" leaves and comes back each time. Selecting the mask at 0:03 disables **Move box**: "The target was lost from 0:02 to 0:04.5, so Move box can't fix it here; draw a box with Target instead." | safe |
| 29 | Start screen: 2 clips → **Join 2 clips**, `mute the second clip`, **+ Add a clip**, move a clip, Undo | "red3 + 1 more", "Muted 0:03 to the end.", after adding: "red3 + 2 more", the mute kept at 0:03–0:09. Undo: "Undid: an added clip.", "Undid: a clip move." | safe; after undoing an add the header length is stale until reload (bug 1) |
| 30 | Photo alone | Plays at once from `/api/projects/<id>/video` (no "can't play" message). `cut the first half`: "this video is only 0.0333s long (a single frame, like a photo), so there's nothing to cut. Nothing was changed." | safe |
| 31 | Gear → Settings | The dialog shows at once with "Loading…", filled in about 2 s with no Ollama (see bug 4). | safe |
| 32 | Start screen → project **⋯** → Delete → **Cancel** | "Delete gap? Its edits, chat and exports go too. This can't be undone." Cancel keeps it. | safe |

### Only with `VIBE_CODEGEN=stub` on the backend (F-65, off by default)
- `make it black and white` (took ~15 s here, one try): "Here's a preview of a generated look for that (the first 5 seconds, silent, with your masks): /api/projects/…/exports/export_….mp4. Generated looks can't be added to the timeline yet, so it isn't applied (code d106624b01fa, stub). Nothing was changed."
- The preview file: greyscale, face still a black box (0,0,0), patch still blurred (std 11.7), red still pixelated. `timeline.jsonl` gained nothing; `generated/<sha>.py/.json` were written.
- The link is plain text in the chat (copy it into the address bar), and the clip is 3.7 s here, not 5 s, because the trim removed 0–1.3 s (bug 3). The look is never in the real Export (by design until the op exists), so "masks over it in the export" can't happen yet.
- Don't show it unless asked; say it's a preview only.

### Audience requests
Not repeated in full today; the lists in run 4 still apply, with these changes seen today: `blur everyone except me` now gives the live-mode answer; `cut the first half` / `cut the first 5 seconds` on a photo are refused; `make it black and white` gives the old "not supported" reply unless `VIBE_CODEGEN=stub`.

### Live mode (F-55)
Not re-run today; run 4's CLI walk stands.

## (b) Bugs, ranked
No blockers. Nothing below changes what is exported.

### 1. After undoing "+ Add a clip", the header length is stale until reload (cosmetic)
- **Repro:** join `red3.mp4` + `gap.mp4` (0:09), **+ Add a clip** with the 20 s clip (header "red3 + 2 more 0:29"), Undo.
- **Actual:** "Undid: an added clip.", the name goes back to "red3 + 1 more", the video's duration is 9 s and `/state` has 2 clips, but the header still says **0:29**. F5 shows 0:09.
- **Likely file:** `frontend/src/App.tsx` / `state/useSession.ts` (the header's length probably isn't refreshed from the video after an undo; not traced).

### 2. "cut the silences" beside an earlier cut reads as two pauses (cosmetic)
- The fix works (one cut 9.79–16.69 in `/state`), but the preview says "Cut 2 silent parts … (0:09.8–0:12.5, 0:12.5–0:13.2)": on screen it's one pause. `backend/src/vibe/toolbox/silence.py` / `agent/describe.py` (merge ranges that touch in output time before describing).

### 3. Generated-look preview: plain-text link, and "first 5 seconds" after a trim (cosmetic, only with `VIBE_CODEGEN`)
- The reply's path isn't a link, and after a trim from 1.3 s the clip is 3.7 s while the reply says 5 s. `backend/src/vibe/api/projects.py` (`_generated_look`) and the chat renderer.

### 4. Settings and the Local planner still wait on Ollama for a while (cosmetic)
- `GET /api/settings`: 1.08, 1.01, 1.03 s (curl). The dialog fills in 2.08 and 2.05 s (two timed opens). The network log had 6 `GET /api/settings` over 3 opens, so it seems to ask twice per open in this dev build (React StrictMode would do that); I didn't check whether that's why it takes 2 s, or a production build. With the Local planner, "make it nicer" took 4.2 s to reply (one try). Better than run 4's ~4 s Settings; fine for the demo. Likely places: the Settings dialog's fetch, the Ollama model list in `backend/src/vibe/api/settings.py`, the connect timeout in `agent/providers.py`.

### 5. Duplicate React key in the timeline (console noise)
- "Encountered two children with the same key … `5-pixelate (op_…, r_…)`" for an `add_mask` on two tracks with the same start (`pixelate everyone from 5 seconds to 10 seconds`). `frontend/src/components/TimelineView.tsx:122` keys spans by `${span.start}-${span.label}`, which repeats in the "All targets" lane. Nothing looked wrong on screen.

### 6. Still open from earlier runs (cosmetic)
- `pixelate everyone from 5 to 10 seconds` asks seconds or minutes.
- "0:20 of source, 0:10 after cuts" for 10.6 s (rounded down, old bug D).
- The video is small on 768 px tall windows (old bug B); the Target patch at the bottom sits under the native video controls at 1366×768.
- `/speakers` 404 and stub `/analysis` 503 in the console (run 4 bug 8); the proxy hard-wired to 8000 (run 4 bug 9).
- "Muted speaker 2 the whole video." (no brackets, run 4 bug 10).

## Not tested
- Any real model (`local` / `remote`, Whisper, diarization, the VLM judge, LLM planners, Gemini codegen), the GPU, a running Ollama.
- Live mode (not re-run today), webcam, OBS/virtual camera.
- Audio by ear (mutes and pauses checked with `silencedetect` at −40 dB).
- Real drag and drop or the file picker (files were set on the page's file input); the mouse drags in Target were real clicks for the flat box, a dispatched pointer drag for the patch box.
- The full audience-request lists from run 4, the backend-down path, 1920×1080 (only 800×600 and emulated 1366×768), Firefox/Safari, a projector, a production build (`vite build`).
- The burned-caption export was checked at four sample times (caption band brighter and darker where expected, one frame looked at), not frame by frame.

## Decisions made
None.

## Next steps
- Nothing has to change before the demo. Free port 8000 on the demo laptop, keep the planner on "Commands only", rehearse once with the real clip at 1920×1080.
- After the demo: bugs 1–5, then the old cosmetic list.

## Gotchas
- `preview_start` by name picked up a `launch.json` entry from the main checkout (port 5173, proxy to 8000), not the worktree's. Start Vite yourself and open the pane by URL.
- A blur on a flat test box looks unchanged; measure the region (mean/std) or use textured content.
- In the pane, the video resizes when Target mode opens or closes; take a fresh screenshot before dragging.
