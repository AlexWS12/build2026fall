---
author: alex
date: 2026-12-04
branch: alex/dry-run-4
features: [demo]
base: untagged @ fdd19c8
head: see the branch's last commit
status: ready for review
---

# Fourth demo dry run (demo day): the whole path works on stub; 2 bad bugs in today's features, a few cosmetic ones

No feature code changed. This repeats the [second dry run](2026-11-30-alex-demo-dry-run-2.md) on `main` with today's merges (#108 F-32 diarization, #112 speaker check, #109 F-42 hand fixes, #110 F-55 live rules, #111 F-23 cut the silences), in stub mode, on Windows. The walk ran on `4f51608`; `main` then moved to `fdd19c8` (#113, test-only), so the result holds there. Every result below was seen on screen, in API replies, in the project files or in the exported file. Anything not checked is under "Not tested".

**Setup used:** Windows 11 Pro, AMD Ryzen 7 9700X, 31 GB RAM, RTX 5070 (unused: `VIBE_BACKEND=stub`). Node 22, uv, ffmpeg 8.0.1. The built-in browser pane (Chromium) at its own 1024×768, plus emulated 1366×768 and 1920×1080 (at those two, layout was measured with `getBoundingClientRect`; the pane can't screenshot a window bigger than itself). A fresh worktree and a throwaway `VIBE_DATA_DIR=C:\vd4`.

**Ports:** 8000 was taken by another app on this machine, so the backend ran on 8010 and the frontend on 5180. `frontend/vite.config.ts` hard-wires the `/api` proxy to `localhost:8000` with no env override, so an untracked `vite.dryrun.config.ts` that spreads the repo config and changes only the proxy target was used (deleted afterwards). See bug 9.

**Test clip:** synthetic, 20 s, 1280×720, H.264 + AAC, never committed. A red block moving right ("person in red"), a still blue block (person 2), a green square at 0–5, 7–12 and 14–20 s (three face tracks), a grey-scale `testsrc2` patch for Target (grey so the colour detectors ignore it), and a 220 Hz warbling tone during 0.5–4.0, 4.2–6.0, 6.5–9.5, 12.5–16 and 17–19.5 s over quiet pink noise (pauses of 3 s at 9.5–12.5 and 1 s at 16–17). Cache: the vision CLI with `-d stub:color=red,label=person -d stub:color=blue,label=person -d stub:color=green,label=face --every 3 --tracker iou`; a hand-written 6-line transcript whose times match the tone (words "budget" ×2, "secret", "hello", "weather", "thanks", "goodbye"); and the F-32 fixture `backend/tests/modules/diarization_two_speakers.json` copied to `cache/<sha256>/speakers/fixture-00000000.json` (S1 0.5–4.0, S2 3.5–6.0, S1 6.5–8.0, S2 8.0–9.5). Two more clips: `gap.mp4` (6 s, a green face at 0–2 and 4.5–6 s, analysed with `--max-gap 3` so one track has a 2.5 s lost gap) and `red3.mp4` (3 s, red block, 440 Hz).

**Tests on this commit:** backend `uv run pytest -q --ignore=tests/benchmark` at `4f51608`: 3508 passed, 9 skipped, 1 failed (`test_settings.py::test_saved_settings_are_used_and_the_file_is_private`, the POSIX mode check that #113 then fixed; not re-run after #113). Frontend `npx vitest run`: 292 passed; `npx tsc -b` clean.

## Summary for today
- **The demo path works end to end on stub,** today's features included: speakers on transcript lines, "mute speaker 2" with the "also silenced" export note, "mute the man" asking for a number, change effect, Move box, the long-gap refusal, cut by topic, cut the silences, multi-clip, Settings, the project menu, reload, export.
- **Bad, today's features:**
  1. After **"mute speaker 2"**, CC, `.srt` and `.vtt` go **empty** (bug 1). Show CC *before* the speaker mute, or skip CC after it.
  2. **"cut the silences" after another cut** leaves the pause next to the earlier cut, then says no pause is long enough (bug 2). Do "cut the silences" **before** any other cut.
- **Fixed since dry run 2 and seen today:** bug 3 (chat replies and the ruler are now on-screen time after cuts), bug 6 (a reload keeps the export link, hand-edit notes, transcript and CC), bug A (Target followed the patch for the whole clip, within ~0.01 of its true box), bug D (tenths in the review and trim labels), bug E (Undo, Undo, Redo clicked 0.2 s apart all applied), bug F (`GET /preview` is a 200 now).
- **Still open from earlier runs:** `pixelate everyone from 5 to 10 seconds` still asks "Is '5' in seconds or minutes?" (say "5 seconds to 10 seconds"); the video is small on a 768 px tall window (bug B, see layout below); history labels "Hand edit: cut" (bug 7, kept on purpose).

## (a) Runbook for the demo

### Install and start (Windows, PowerShell, from the repo root)
```powershell
npm install
cd backend; uv sync; cd ..
```
Fill the cache the same way as above (same `VIBE_DATA_DIR` for the CLI and the server). For speakers on stub, copy the F-32 fixture (or a real `python -m vibe.modules.diarize clip.mp4` result, checked first) into `cache/<sha256>/speakers/` **before opening the project**: turns load on open.
```powershell
$env:VIBE_DATA_DIR = "C:\vd"; $env:VIBE_BACKEND = "stub"; uv run --directory backend uvicorn vibe.api.app:app --port 8000
```
```powershell
cd frontend; $env:VITE_API_MODE = "http"; npx vite --port 5173 --strictPort
```
**Check that nothing else is on port 8000 first** (`netstat -ano | findstr :8000`): the Vite proxy only talks to 8000 (bug 9). Open http://localhost:5173; the badge should say "Backend: ok (stub)". Present at 1920×1080.

### Order matters
Do the steps in this order: mutes and **CC before "mute speaker 2"** (bug 1), **"cut the silences" before any other cut** (bug 2), and Target / trim before the cuts if the times in their replies matter (bug 3).

| # | Do or type | What happened today | Live? |
|---|---|---|---|
| 1 | Drop the clip | Editor opens "Analysed · 5 targets" (cached). | safe |
| 2 | `blur all faces` | "Blurred 3 faces, each while on screen (the whole video)." | safe |
| 3 | `blur everyone except the person in red` | "Blurred 1 person, leaving the person in red visible (the whole video)." | safe (colour wording on stub) |
| 4 | `always blur faces` | "From now on, every face is blurred (the whole video)." The timeline shows "Standing rules: blur every face". | safe |
| 5 | **Transcribe**, then **CC** | Lines show "Speaker 1:" / "Speaker 2:" labels (with turns cached). CC shows the line. **Show CC now** (bug 1). | safe |
| 6 | `mute where he says secret` | "Muted 0:05.6–0:06.1." | safe |
| 7 | `reduce the background noise`; `remove the finger tapping and the computer fans` | "Added noise reduction to the whole video." / "Turned down everything but the voices over the whole video." | safe |
| 8 | `mute the man` | Asks: "I can't tell whose voice is whose from a description… Say 'mute speaker 1' or 'mute speaker 2'…". Nothing changed. | safe |
| 9 | `mute speaker 2` | "Muted speaker 2 the whole video." The player goes quiet in speaker 2's turns. Export later lists "muting a speaker also silenced someone talking over them (…)". **CC/SRT are empty from here** (bug 1). | safe, **after CC** |
| 10 | `mute speaker 3` | "I couldn't do that: this video has no speaker 'S3' (speakers: S1, S2). Nothing was changed." | safe |
| 11 | `cut the silences` (or `remove the dead air`) | Preview: "Cut the silent part, pauses of 1 s or more (0:09.8–0:12.2). Nothing is changed until you apply it." (seen through the API on a fresh project; in the browser it ran after the topic cut). **Apply**. | safe **as the first cut** (bug 2) |
| 12 | `cut every part with a face` → **Discard** | Preview "Cut 3 parts where a face is on screen (…)", "0:20 → 0:03"; Discard: "Discarded the preview. Nothing was changed." | safe (show Discard) |
| 13 | `cut the part where they talk about the weather` → **Apply** | "Cut the part about the weather (0:12.5–0:16)." (stub topic judge = keywords; use a word in the transcript) | safe on stub with a cached transcript |
| 14 | `mute where he says goodbye` (after cuts) | "Muted 0:12.8–0:13.7.", on-screen time now. | safe |
| 15 | Click a mask → **Pixelate**, **Black box** | "Changed the mask on face 1 to pixelation. Undo brings the old effect back." / "…to a black box…". The button still says "Remove blur" (bug 4). | safe |
| 16 | **Move box**, drag, **Save box** | "Moved the box on face 1 at 0:03. Undo puts it back." On a dense track it fixes about one sampled step (~0.1 s), so in playback it snaps back (by design; say so). | safe if you explain it |
| 17 | Select person 2 → **Remove blur** | "Removed the blur on person 2. Undo brings it back." | safe |
| 18 | **Target**, drag around the textured patch, **Done** | "Blurred your box and followed it from 0:00 to 0:19.9." (source time, bug 3). Export: patch blurred (std 65 → 4). | safe on this clip; rehearse on the real one |
| 19 | Trim handles → **Trim to …** | "Trimmed to 0:01.3–0:18.8." (source time, bug 3). | safe |
| 20 | **Undo, Undo, Redo** (fast is fine now), then `undo the last 3 edits`, `redo everything` | "Undid: a cut." "Undid: a mask." "Redid: a mask." / "Undid the last 3 edits." / "Brought back all 4 undone edits." | safe |
| 21 | Review (on a clip with a lost stretch): **Cut 2.5 s**, Undo, **Confirm** | Item "Target lost · face 1 · 0:02–0:04.5" leaves the list each time. | safe |
| 22 | **Export** → **Download export** | ~6 s wall clock here (one run, not a benchmark). 0:11.6, 1280×720, H.264 + AAC. "1 spot to check": the "also silenced" line in output time (0:02.2–0:02.7). | safe |
| 23 | Reload | Export link, "1 spot to check", hand-edit notes, transcript and speaker labels all come back. | safe |
| 24 | Home → project **⋯** → Rename / Delete → Cancel | Rename saved; Delete asks "Delete dry run 4? … This can't be undone." Cancel keeps it. | safe |
| 25 | Home: drop 2 clips → **Join 2 clips**, `mute the second clip`, move clip 2 earlier (‹) | "Muted 0:03 to the end."; after the move the mute is 0:00–0:06 (`/state`). Export 9.0 s, silent 0–6.0 s (silencedetect). On stub the joined video is "Not analysed" and "Analyse video" gives the stub message. | safe; don't use masks on a joined stub project |
| 26 | Gear → Settings | Opens with "Loading…" for ~4 s with no Ollama running (bug 7), then Planner / Description judge / Detection / Keys. Close. | safe, wait for it |

### Audience requests (sent through the API to a fresh project of the same clip)
- **Understood:** `blur everyone`, `blur faces in the second half`, `black box the faces in the second half`, `pixelate everyone from 5 seconds to 10 seconds`, `blur faces for 2 seconds starting at 0:03`, `mute the first 5 seconds`, `mute the last 3 seconds`, `mute the audio`, `cut the last 5 seconds`, `keep only 0:05 to 0:10`, `cut the part where he says secret`, `cut where he says thanks` (fixed), `denoise 0:00 to 0:05`, `isolate the voices from 0:10 to 0:20`, `silence speaker 1`, `mute speaker 2 for the first half`, `unmute speaker 2`, `mute speaker 1 from 0:00 to 0:05`, `remove the dead air`, `cut the pauses longer than 2 seconds`, `remove the awkward pauses`, `cut the silences and blur faces`, `cut where they talk about the budget` (2 parts), `mute where they talk about the weather`, `undo the last 2 edits`, `redo everything`.
- **Refused or asked politely, nothing changed:** `mute the word budget` (said twice, asks for a time), `cut 0:30 to 0:40`, `cut 0:00 to 0:20`, `mute from 0:10 to 0:05`, `blur the license plates`, `mute where he says banana`, `undo the blur`, `mute him` / `mute the man on the left` / `mute the host` (asks for a speaker number), `cut the silences longer than 5 seconds`, `cut the dead air in the first half` (no pause there), `cut every part with the person in blue` (whole video), `blur faces at 0:05` (now a good question: "from 0:05 to when?"), `blur all faces and mute the first 5 seconds` (asks).
- **Not supported (don't invite):** `remove the people in the background`, `blur everyone except me` / `make sure only I am visible` (app: "needs identity enrollment (F-52), which isn't built yet": stale, see F-55 next steps), `make it black and white`, `speed it up`, `mute the silences`, `remove the gaps between clips`, Spanish.
- **Still a confusing question:** `pixelate everyone from 5 to 10 seconds` → "Is '5' in seconds or minutes?".

### Live mode (F-55), stub, no camera
A 10 s 320×240 clip with a green checkered square (stub `face`):
```powershell
cd backend
uv run python -m vibe.live say "always blur faces" --log rules.jsonl --detectors stub:color=green,label=face
uv run python -m vibe.live live.mp4 --log rules.jsonl --detectors stub:color=green,label=face -o out.mp4
```
Every frame of `out.mp4` had the square blurred (checker std 25.6 → 4.7). Then a watching run (`--watch --realtime --loop --max-seconds 14 -o outW.mp4`, the log starting with that rule) and, from another process: at 4.7 s `say "stop blurring faces"` → "Stopped the standing rule for faces." (exit 0); at 6.7 s `say "cut the first 5 seconds"` → "In live mode I can only change the standing rules…" (exit 1, file untouched); at 8.7 s `say "always blur faces"` → "From now on, every face is blurred." (exit 0); at 10.7 s `say "always blur the license plates"` → "The live run has no detector for license plate… Nothing was changed." (exit 1); at 11.5 s a broken line was appended to the log by hand. The run printed both changes and "change refused, keeping the current rules: the timeline can't be read…", and ended "rule changes: 2 applied, 1 refused; rules at the end: blur face". Read back frame by frame: **masked 0–4.5 s, shown 4.5–7.27 s, masked 7.27 s to the end**: frames already in the 1 s buffer kept the old rule after "stop" and got the new rule after "always", and the broken file kept the rules (fail closed), as the F-55 entry says. `say "make sure only I am visible, blur everyone else"` without `--identity` explains how to enroll and changes nothing. Safe to show with the stub; the real webcam/OBS path was not tried.

## (b) Bugs, ranked

### 1. Captions go empty after "mute speaker 2" (bad; breaks CC/SRT in the demo if shown after it)
- **Repro:** cached transcript + diarization, Transcribe, `mute speaker 2`, then CC, or `GET /api/projects/{id}/captions?format=srt`.
- **Expected:** speaker 1's lines stay; at most speaker 2's words are hidden.
- **Actual:** the VTT is just `WEBVTT` and the SRT is empty; the video's text track has 0 cues. The audio export is right (speaker 1 heard, speaker 2 silent).
- **Cause:** `_hide_muted` in `backend/src/vibe/render/captions.py:195` builds `mutes` from every `state.mutes` entry and ignores `Mute.speaker`, so a speaker mute over the whole video counts as muting everyone. **Likely fix:** skip speaker mutes there (or drop only words inside that speaker's turns, which needs the diarization). F-32 owner.

### 2. "cut the silences" doesn't join a pause across an earlier cut, then says there is none (bad)
- **Repro:** the test clip, transcript cached. `cut the part where they talk about the weather` (12.5–16) → Apply, then `cut the silences` → Apply, then `cut the silences` again.
- **Expected (F-23 entry):** "the quiet either side of an earlier cut counts as one pause": source 9.8–12.5 and 16.0–16.7 cut together.
- **Actual:** only 9.79–12.19 is cut. The second request says "no pause of 1 s or longer was found". The export still has **1.57 s of continuous silence** at 8.21–9.79 (silencedetect, −40 dB), made of 9.5–9.79, 12.19–12.5 and 16.0–17.0 of the source.
- **Cause:** `_said_hops` in `backend/src/vibe/toolbox/silence.py:124` pads every transcript word, including words inside the earlier cut. "Next," at 12.5 (cut) protects 12.35–12.5 and "today." at ~15.98 (cut) protects 16.0–16.13, which are still on screen, so the pause is split. **Likely fix:** ignore words whose hops are all `gone`. On a clip with no cuts before it, it works (step 11).

### 3. Hand-edit replies after a cut still use source time (cosmetic; confusing on stage)
- After cuts (video 0:14 on screen): Target replied "followed it from 0:00 to 0:19.9" (`backend/src/vibe/api/targets.py:503`), and the trim button, "Kept 0:01.3–0:18.8" and "Trimmed to 0:01.3–0:18.8." are source times while the timeline header says "Times are after cuts, as chat reads them." Chat replies themselves are on-screen time now. The trim labels being source time is noted as intended in eduardo's fix-output-time entry; the Target reply is not mentioned there.

### 4. The selection bar says "Remove blur" for a pixelated or black-boxed mask (cosmetic)
- Select a mask, press **Black box**: the effect buttons show Black box pressed, the red button still says "Remove blur". `frontend/src/components/Player.tsx` (selection bar label).

### 5. Move box is offered inside a lost gap and refused only on Save (cosmetic)
- `gap.mp4`, `blur faces`, pause at 0:03 (inside the 2–4.5 s gap), select, **Move box**, drag, **Save box** → "Couldn't move the box: the target was lost from 0:02 to 0:04.5, and a box corrected inside that stretch could unmask it elsewhere in it; draw a box with Target instead. Nothing was changed." Correct refusal (fail safe), but the editor could say so before the drag. `Player.tsx` / box editor.

### 6. After a correction, Target mode shows two "face 1" outlines (cosmetic)
- The original (now unmasked) track and its corrected copy are both named "face 1" (`timeline.ts` `trackNames`). Clicking the wrong one masks the old track again. Lanes also reorder ("face 1" moves last), as the F-42 entry says.

### 7. Settings shows "Loading…" for ~4 s without Ollama (cosmetic)
- `GET /api/settings` took 4.3 s (curl, one try) and returns `local_models_error: "no answer from http://localhost:11434 (timed out)"`; the dialog waits for it. `backend/src/vibe/api/settings` route (the Ollama model list), or load it after the dialog opens.

### 8. Console noise (noise)
- `GET /speakers` is a 404 on every project with no diarization and logs a red console error (the same pattern as dry-run-2 bug F); `POST /analysis` 503 on stub too. `frontend/src/api/client.ts` (`getSpeakers`) / the speakers route.

### 9. The Vite proxy target can't be changed (setup, bad if port 8000 is busy on the demo laptop)
- `frontend/vite.config.ts` hard-wires `'/api': 'http://localhost:8000'`, and `scripts/dev-backend.mjs` hard-wires `--port 8000`. Another app held 8000 here. An env override (e.g. `VITE_API_TARGET`) would help; until then, free port 8000 before the demo.

### 10. Small wording issues (cosmetic)
- "Muted speaker 2 the whole video." (other replies say "(the whole video)"); tool errors use raw ids "speaker 'S3' (speakers: S1, S2)" (F-32 next step); `unmute speaker 2` with a separate "mute the audio" in place says "Still muted there: speaker 1." without mentioning the whole-video mute; `vibe.live say` on an unreadable log prints a raw pydantic error (exit 2, correct otherwise); the live summary says "frames in 421, out 421, dropped 1".
- Landing page clip-list buttons (↑ ↓ ✕) have no accessible names; the editor's have ("Move red3.mp4 earlier").

### Layout (bug B from dry run 2, still open)
- 1366×768 with a mask selected: video 364×205 px, the selection bar (y 352–382) inside the player panel (ends at 435); no sideways scroll. 1920×1080: video 695×391 px with the bar, header one row. At the pane's 1024×768 the video is about 228 px wide with the bar open.

## Not tested
- Any real model (`local` / `remote`, real Whisper, real diarization, the VLM judge, LLM planners), and the GPU.
- Live mode with a webcam, OBS/virtual camera, real detectors or `--identity` (only the stub detector on a file).
- Audio by ear (mutes checked with `silencedetect`; denoise/isolate only by replies).
- Real drag and drop or the file picker (files were set on the page's file input from a `File` built in the page).
- Backend-down behaviour (fixed in dry run 2, not repeated), F-66 point-at-target ("blur this"), the "Point out" mode, Analyse with vision settings changed, a real projector, Firefox/Safari, keyboard-only use, clips longer than 20 s.
- Multi-clip export was made through the API (`POST /exports`), not the button.
- The F-42 correction on real detector tracks.

## Decisions made
None.

## Next steps
- F-32 owner: bug 1 (one-line filter in `captions.py`), ideally before the demo.
- F-23 owner: bug 2 (`_said_hops` ignoring cut words); until then run "cut the silences" first.
- Bugs 3–10 are cosmetic; say bug 3 out loud if trimming or Target is shown after a cut.
- Rehearse once on the demo laptop with the real clip, at 1920×1080, with port 8000 free.

## Gotchas
- Speaker turns load when the project opens: copy the diarization into the cache before opening it.
- The stub topic judge is keywords: "talk about the weather" needs "weather" in the transcript.
- A blur or pixelation on a flat-colour test box looks unchanged; use textured content (or Black box) to see it on the synthetic clip.
- In the 1024×768 pane, the Target patch on this clip sits under the video's native controls; drag from just above them.
