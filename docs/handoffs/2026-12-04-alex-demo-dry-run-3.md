---
author: alex
date: 2026-12-04
branch: alex/dry-run-3
features: [demo]
base: v0.6.0 @ 00fa022
head: see the commit
status: ready for review
---

# Third demo dry run on main (00fa022): the demo path works; one bad Target bug blurs the whole video, and captions hide under masks

> **Status (added when merged, 2026-12-04 05:30):** this run finished after the [fourth dry run](2026-12-04-alex-demo-dry-run-4.md), which supersedes its runbook. Bug 1 (Target box lost at once blurs the whole frame) is fixed in #118 ([polish](2026-12-04-alex-polish-dry-run-4.md)), as are bug 4 (source-time labels) and bug 6 (Settings delay). The other bugs are being fixed in follow-up branches (`alex/dry-run-3-backend`, `alex/dry-run-3-frontend`); check their handoff entries.

No feature code changed. This entry repeats the [second dry run](2026-11-30-alex-demo-dry-run-2.md) (and the [first](archive/v0.6.0/2026-11-30-alex-demo-dry-run.md)) on `main` at `00fa022` (also `demo-stable`), in stub mode, on Windows. It adds everything merged since then: #67 standing rules, #68 photos, #78 live pipeline, #85 layout, #88/#90/#93 cut by content, #94 identity, #95 cut/mute by topic, and Eduardo's #96–#107. Every result below was seen on screen, in the API's replies, in the project files or in the exported file. Anything not checked is under "Not tested".

**Setup:** Windows 11 Pro, AMD Ryzen 7 9700X, RTX 5070 (unused: `VIBE_BACKEND=stub`). Node 22.16.0, uv 0.9.26, ffmpeg 8.0.1. The app's built-in browser pane (Chromium), emulated at 1920×1080 and 1366×768. A fresh worktree (root `npm install` and `uv sync` both exited 0) and a throwaway `VIBE_DATA_DIR=C:/vd3`. Port 8000 was taken by another app on this machine, so the backend ran on 8013 behind a scratch Vite config (not committed). See "Gotchas".

**Test clips (synthetic, not committed):**
- **Main clip:** 20 s, 1280×720, H.264 + AAC. A moving red block ("person in red"), a still blue block (a second person), a green square at 0–5, 7–12 and 14–20 s (three face tracks), and a white block at 8–13 s labelled `dog`. Also a greyscale `testsrc2` patch for Target, and a 220 Hz tone in six spoken stretches over pink noise.
- **Cache:** filled with `vibe.modules.vision analyze` using four stub detectors (`red→person`, `blue→person`, `green→face`, `white→dog`, `--every 3 --tracker iou`), giving 6 tracks. A hand-written 6-line transcript was added, with "secret", "weather" twice, "budget", "Thanks … goodbye".
- **Multi-clip:** two clips (4 s 1280×720 30 fps with sound; 3 s 640×360 25 fps with sound) and a PNG.
- **Review queue:** a 12 s clip where the blue person disappears for 1.2 s.
- **Live:** clips for identity. No real faces anywhere.

**Tests on this commit:**
- **Backend:** `uv run pytest -q --ignore=tests/benchmark` gave 3137 passed, 8 skipped and 1 failed. The failure is `test_settings.py::test_saved_settings_are_used_and_the_file_is_private`, which asserts mode 600 on `settings.json`. That is the same Windows-only chmod kind as the known failures, but a new test.
- **Frontend:** `npx vitest run` gave 265 passed (16 files).

## Summary for today
- **The whole demo path works in stub mode**, including everything new: standing rules, cut by content, cut and mute by topic, Point out, undo many, multi-clip join, move, add and undo, Settings, the project menu, reload and export. Live mode from the CLI works too, both a file with rules and `--identity` with a stub enrollment.
- **Bad, the one to avoid on stage (new bug 1):** in Target → Mask now, a box the follower loses straight away (drawn on flat background) gives "Couldn't mask that: POST … failed: 500. Nothing was changed." But a mask *was* written, and its track was deleted, so **the whole frame is blurred** in the preview (and, by the fail-closed rule, the export). **Undo fixes it.** Draw boxes only around something with texture.
- **Bad (new bug 2):** CC captions render *under* the mask overlay, so any mask over the bottom-middle of the frame hides the caption. With "blur everyone" on a centred speaker, CC looks broken. Show CC on a stretch with no mask at the bottom, or show the .srt instead.
- **Bad if photos are shown (new bug 3):** right after a photo upload the player says "This browser can't play this video's format…". Press F5 and it plays.
- **Fixed since the second run and seen:** bug 3 (time bases: the ruler, chat replies and mutes are all in after-cut time now), bug 6 (a reload keeps the export link, hand-edit notes and transcript), E (quick undo clicks are all applied), F (no more `/preview` 404 noise in the console), and most of 4 ("cut where he says thanks" and "blur faces for 2 seconds starting at 0:03" work, and "blur faces at 0:05" gets a helpful question). B is better: the video is 358×202 at 1366×768 with the Target bar open, against 295×166 before. Bug A (follower jumps) didn't show: one box on the patch followed 0:00–0:19.9 correctly.

## (a) Runbook

### Before the day
1. An **H.264 MP4**, 10–30 s, with 2–3 people, a line of speech and some background noise. If photos are part of the show, a JPEG/PNG too. Don't commit them.
2. Present at **1920×1080**. 1366×768 works for every step, but the video is small (358×202 with the Target bar open).
3. **Stub mode needs the cache filled the evening before**, with the same `VIBE_DATA_DIR` as the server. Use **forward slashes or a quoted path** in `VIBE_DATA_DIR` if it goes through a JSON or PowerShell `-Command` string. `"C:\vd3"` lost its `\v` in one of my launch configs, and the data went to a stray `backend\d3` folder (my setup's fault, not the app's).
   ```powershell
   $env:VIBE_DATA_DIR = "C:/vd"
   cd backend
   uv run python -m vibe.modules.vision analyze C:/path/demo.mp4 -d stub:color=red,label=person -d stub:color=green,label=face --every 3 --tracker iou
   ```
   Plus a transcript in `cache/<sha256>/transcript/`, as before. Stub colours are only `red`, `green`, `blue` and `white`. A `white,label=dog` detector is how I got a "dog" for cut-by-content.
4. **Settings → Planner: leave it on "Commands only"** unless a model server is running. With "Local" chosen and no Ollama running, anything the templates don't read takes about 5 s and replies "I couldn't plan that right now…" with no reason. Template requests still work.
5. Make sure nothing else listens on **port 8000**. The Vite proxy is hard-wired to `localhost:8000`.

### Install and start (Windows, PowerShell)
```powershell
npm install
cd backend; uv sync; cd ..
```
```powershell
$env:VIBE_DATA_DIR = "C:/vd"; $env:VIBE_BACKEND = "stub"; uv run --directory backend uvicorn vibe.api.app:app --port 8000
```
```powershell
cd frontend; $env:VITE_API_MODE = "http"; npx vite --port 5173 --strictPort
```
The header should say **Backend: ok (stub)**, and a cached clip should open as **Analysed · N targets**.

### The demo, step by step
"Safe" means it worked every time today. Times assume the 20 s clip. After a cut, every time you type or read is **after-cut time**: the timeline says "0:20 of source, 0:16 after cuts. Times are after cuts, as chat reads them." The exceptions are listed in bug 4.

| # | Do or type | What happened today | Live? |
|---|---|---|---|
| 1 | Drop the clip | Editor opens, "Analysed · 6 targets". | safe |
| 2 | `blur all faces` | "Blurred 3 faces, each while on screen (the whole video)." | safe |
| 3 | `blur everyone except the person in red` | "Blurred 1 person, leaving the person in red visible (the whole video)." | safe (colour wording on stub) |
| 4 | `pixelate the person in red for the first half` | "Pixelated 1 person, each while on screen (0:00–0:10)." | safe |
| 5 | `always blur faces` | "From now on, every face is blurred (the whole video)." The timeline shows "Standing rules: blur every face (whole video)". `stop blurring faces` → "Stopped the standing rule for faces (the whole video)." | safe |
| 6 | `cut the parts with the dog` | Preview: "Cut the part where a dog is on screen (0:07.8–0:13.2). Nothing is changed until you apply it.", bar "0:20 → 0:14.5 (0:05.5 removed)", Export and the request box disabled. **Discard** → "Discarded the preview. Nothing was changed." | safe |
| 7 | **Transcribe**, then `mute where he says secret` | "6 lines" in the panel; "Muted 0:04.3–0:04.9." | safe on stub with a cached transcript |
| 8 | `mute where she talks about the weather` | "Muted 2 parts about the weather (0:06.5–0:09.5, 0:13.5–0:16.5)." (stub = keyword match) | safe |
| 9 | `cut where he talks about the budget`, **Apply** | Preview "Cut the part about the budget (0:10–0:13)", "0:20 → 0:17". Apply writes source 10–13. | safe |
| 10 | After the cut: `mute where he says goodbye`, `mute 0:14 to 0:15` | "Muted 0:15.7–0:16.6." and "Muted 0:14–0:15.", both in after-cut time, written at source 18.7–19.6 and 17–18. The lanes line up with the ruler. | safe (fixed since run 2) |
| 11 | `reduce the background noise`, `remove the finger tapping and the computer fans` | Same replies as before. | safe |
| 12 | Click a mask, **Remove blur** | "Removed the blur on person 2. Undo brings it back." Seen at 1920×1080 and 1366×768. | safe |
| 13 | **Target** → Mask now → drag a box around **something textured** → **Done** | "Blurred your box and followed it from 0:00 to 0:19.9." The track stays on the patch for the whole clip (checked in `tracks.user.json`). Boxing a detected face picks it: "Blurred the face in your box while it's on screen." | **only on texture** (bug 1). If the reply is an error, press **Undo** at once. |
| 14 | **Target** → **Point out** → click a person, then `pixelate this until 0:10` | Chat shows "Pointing at what you clicked at 0:06…", then "Pixelated what you pointed at (0:00–0:10)." Written as source 0–14 (correct after two cuts). | safe |
| 15 | Review: **Confirm** one, **Cut** another | On the gap clip: "Target lost · person 2 · 0:04.9–0:06.3". Confirm clears it, Undo brings it back ("Undid: a review confirmation."), Cut 1.4 s applies. The demo clip itself had nothing to review. | safe |
| 16 | Drag the trim handles, **Trim to …** | "Trimmed to 0:01.2–0:19.", but that is source time (bug 4). The cuts are right. | safe; don't read the numbers out |
| 17 | **Undo**, **Undo**, **Redo**; `undo the last 3 edits`; `redo all`; `undo everything`; `redo everything` | Three clicks 0.2 s apart all applied (2 undos and 1 redo in `timeline.jsonl`). "Undid the last 3 edits.", "Brought back all 4 undone edits.", "Undid all 18 edits.", "Brought back all 18 undone edits." The history lists 19 requests. | safe |
| 18 | `cut 0:01 to 0:02`, Apply / Discard | "0:17 → 0:16 (0:01 removed)". | safe |
| 19 | **CC**, **Download .srt / .vtt** | The SRT is in output time and drops the cut and muted words. CC is on with the right cue, but **hidden wherever a mask covers the bottom-middle** (bug 2). | CC only over unmasked frames |
| 20 | **Export**, **Download export** | About 7 s here (one run, wall clock, not a benchmark). The file is 14.0 s, 1280×720, H.264 + AAC, and plays in the browser. `silencedetect` shows silence exactly over every mute in output time. Frames: face blurred, drawn patch blurred, red/blue as asked. A new edit marks it "Out of date". | safe |
| 21 | Reload (F5) | The export link, hand-edit notes, chat and transcript panel all come back. | safe (fixed) |
| 22 | Multi-clip: pick 2 videos + a photo on the start screen, **Join 3 clips** | Opened in about 6 s as "clipA + 2 more, 0:10". The Clips lane shows 3 clips. `mute the second clip` → "Muted 0:04–0:07." Moving the photo earlier moves the mute to 0:07–0:10, and the player shows the photo letterboxed at 5.5 s. **Undo** puts the order back ("Undid: move_clip."). The export is 10.0 s, silent 4–10 s (the muted clip, then the soundless photo). **+ Add a clip** after edits: 0:14, 4 clips, the mute kept. | safe |
| 23 | Settings (gear) | Takes about 4 s to open past "Loading…" with no Ollama running (bug 6). Saving a planner says "Saved. The next request uses it." | safe, just slow |
| 24 | Start screen → project ⋯ → Rename / Delete | Rename worked (checked in the API). Delete not clicked. | safe |
| 25 | Photo alone (F-60) | Upload works (one-frame video, 800×600). The player shows the can't-play message until **F5** (bug 3). On stub, `blur everyone` → "no analysis for this video" (expected). | only after F5 |

### Live segment (CLI, stub, from `backend/`)
```powershell
uv run python -m vibe.live C:/path/clip.mp4 --log rules.jsonl --detectors stub:color=red,label=person --detectors stub:color=green,label=face --every 3 --delay 1.0 -o live.mp4
```
- **File run:** a rule log with `person` and `face` rules (`except_identities: []`) on the 20 s clip. 600 frames in and 600 out, 0 dropped, latency p50 875 ms. The output is 20.0 s and 1280×720. People and face are blurred from frame 0. The last 2 frames are black ("no detection soon after", the designed end-of-stream fail-closed).
- **Identity:** `VIBE_IDENTITY_DIR=C:/vd3/identities`, then `python -m vibe.modules.identity enroll enroll.mp4 --id id_me --faces stub:color=red,label=face --embedder stub` ("enrolled id_me … from 31 of 31 frames"). Then `vibe.live two.mp4 --log rules_me.jsonl --identity id_me --embedder stub` with white/green person and red/blue face detectors gave "identity id_me: 140 face checks, 80 match, 60 no match, 0 unsure".
  - **Frames:** at 0.5 s everyone is masked (before two matches). From 1.5 s "me" (white body, red face) is fully visible and the other person's face and body are blurred.
  - **Head placement:** the person box only takes the face's verdict when the face is inside the top of the box. With the head drawn above the body, the body stayed blurred, which is by design.
- **Not run:** a webcam, `--sink vcam`/OBS, SFace or real detectors (see "Not tested").

### Audience requests today
- **Understood:** `blur faces for 2 seconds starting at 0:03`, `cut where he says thanks`, `cut the first time she talks about the weather`, `undo the last 2 edits`, `always blur faces` / `stop blurring faces`.
- **Refused politely, nothing changed:**
  - `cut every part with the person in red`: "together these ranges would cut the whole video" (red is always on screen).
  - `cut the parts with the person in green`, `cut the parts with the cat`.
  - `mute the part about cooking`, `blur the license plates`, `mute where he says banana`.
- **Asked, nothing changed:**
  - `blur faces at 0:05` gets a good question ("from 0:05 to when?").
  - `pixelate everyone from 5 to 10 seconds` still asks seconds or minutes (bug 4 leftover).
  - Also asked: `mute him`, `blur the person on the left`, `blur the dog` (masks only do faces, people and plates), `remove the people in the background`, `remove the dog`, `make it black and white`.
  - With no planner chosen, each of these ends with "pick a planner model in Settings".
- **Don't invite** `blur everyone except me` in the editor: it says identity enrollment "isn't built yet" (bug 5), which contradicts the live segment.

### If something goes wrong
- **Target reply is an error, or the whole picture is blurred:** press **Undo** (bug 1).
- **Backend dies:** "Request failed: the editor's server isn't answering. Nothing was changed.", and the badge turns "unreachable" within about 10 s. After a restart the badge says ok and requests work without a reload (re-checked today).
- **The editor shows the wrong project after you edit the URL:** press F5 (bug 9). The ← start-screen button and the browser Back button to the start screen work.

## (b) Bugs, ranked

### 1. A drawn box the follower loses at once writes a mask, says "Nothing was changed", and blurs the whole frame (bad; near-blocker if hit on stage)
- **Repro:** analysed project, pause at 0:06. **Target** → Mask now → drag a box on flat background → Done.
- **Expected:** "I lost it…" (or a refusal) with nothing written, or a mask that follows what it can.
- **Actual:** the chat says "Couldn't mask that: POST /api/projects/…/targets failed: 500. Nothing was changed." Then:
  - `timeline.jsonl` gained `add_mask` on `usr_427943f8cb00`, but `tracks.user.json` no longer has that track.
  - The Review panel lists 3 "No position data · usr_427943f8cb00" items, and the preview blurs the **entire frame** (fail-closed `no_track`).
  - Header shows 7 targets. Undo ("Undid: a mask.") clears it. A reload doesn't.
- **Server error:** `ValidationError: TimeRange … end (6.0) must be after start (6.0)` at `backend/src/vibe/api/targets.py:313`. `_mask` builds `followed=TimeRange(start=first, end=last)` from a track with a single keyframe.
- **Root cause:**
  1. `execute_plan` writes the op *before* the reply is built.
  2. Then `add_target`'s `except Exception: found.take_back(project)` (`targets.py:131-133`) deletes the drawn track, on the comment's assumption that "the mask wasn't written".
  3. So the mask points at nothing.
- **Fix idea (for the F-14 owner):** guard the one-keyframe case before building `TimeRange`, and make the failure path undo the op (or not take the track back) once the op is written.

### 2. CC captions are drawn under the mask overlay (bad for the CC step)
- **Repro:** step 19 with any mask covering the bottom-middle of the frame (the Target patch here; a centred blurred person on real footage).
- **Actual:** `video.textTracks[0]` is `showing` with the right active cue ("to the demo."), but nothing shows on screen. With the mask buttons hidden (inspection only), the caption appears exactly under them. The masks are `<button>` overlays with a blur, stacked above the `<video>`, so the native caption is blurred with the frame.
- **Expected:** captions above masks (the export has no captions burnt in, so this is preview only).
- **Likely files:** `frontend/src/components/Player.tsx`, `Player.module.css` (draw the active cue in its own layer above the masks instead of relying on the native track).

### 3. Right after a photo upload, the player tries to play the photo itself (bad if photos are demoed)
- **Repro:** upload `photo.png` alone from the start screen.
- **Actual:** the player says "This browser can't play this video's format… Re-encode it as H.264 MP4…". `video.currentSrc` is a `blob:` URL of the uploaded PNG, with `error.code` 4 (`DEMUXER_ERROR_COULD_NOT_OPEN`). After F5 it plays `/api/projects/<id>/video` (the one-frame MP4, 0.033 s, 800×600). Navigating to the same hash without a reload keeps the blob.
- **Likely files:** `frontend/src/App.tsx` / `state/useSession.ts` (use the server's video for an image upload, as is already done for multi-clip joins).

### 4. Some labels still use source time while the timeline says "Times are after cuts" (cosmetic, confusing)
After two cuts (source 1–2 and 10–13):
- **Trim:** the button says "Trim to 0:01.2–0:19", the chat says "Trimmed to 0:01.2–0:19." and the timeline says "Kept 0:02–0:19". All three are source time, and the last one is rounded. On screen it is about 0:01–0:15.
- **Target follow:** "followed it from 0:00 to 0:19.9" on a 0:16 video.
- **Point out:** "Pointing at what you clicked at 0:06" (on screen 0:05).
- **Transcript panel:** source times, and it still lists the cut "budget" line normally.
- The SRT/VTT downloads are correct (output time).
- **Likely files:** `frontend/src/components/TimelineView.tsx` (trim), `backend/src/vibe/api/targets.py` (`_say`), `frontend/src/components/TargetLayer.tsx`, `TranscriptPanel.tsx`.

### 5. "blur everyone except me" says identity "isn't built yet" (cosmetic, but contradicts the live segment)
- The reply is "Keeping you visible needs identity enrollment (F-52), which isn't built yet…". F-52 exists for live mode (`--identity`), not in the editor. Saying "is only in live mode for now" would be true.
- **Likely file:** `backend/src/vibe/agent/templates.py` or `planner.py` (the F-51 answer).

### 6. Settings takes about 4 s to open when no Ollama is running (cosmetic)
- `GET /api/settings` took 4026 ms (one timing), against 5 ms for `/cloud`. The dialog shows "Loading…" meanwhile, and Save waits as long.
- **Likely cause:** listing Ollama models on every GET (`backend/src/vibe/api/settings.py:169`, `urlopen(…/api/tags, timeout=OLLAMA_TIMEOUT_S)`). On Windows a refused `localhost` connection is slow.

### 7. Local planner chosen with Ollama down: no reason given (cosmetic)
- "make it better" took 4.7 s and replied "I couldn't plan that right now. Try again, or try something like…". It doesn't say the model server isn't answering.
- **Likely file:** `backend/src/vibe/agent/planner.py` / `providers.py` (error to reply).

### 8. "cut the first half" on a photo offers "Cut 0:00–0:00" (cosmetic)
- On a one-frame photo the preview says "Cut 0:00–0:00. Nothing is changed until you apply it." Discard works. Apply wasn't tried (the F-60 entry says the renderer refuses an empty result).
- **Likely file:** `backend/src/vibe/toolbox/tools.py` (`cut_range`, refuse ranges under one frame), `agent/describe.py`.

### 9. Changing the URL hash to another project doesn't switch the editor (cosmetic)
- **Within the editor:** setting `location.hash` to another project's `#/p/<id>` changes the URL, but the old project stays on screen.
- **From the start screen:** the same thing happens, and the start screen stays.
- A full reload opens the right one. The ← button and browser Back to the start screen work.
- **Likely file:** `frontend/src/App.tsx` (no `hashchange` listener).

### 10. Small multi-clip labels (cosmetic)
- After **+ Add a clip** the header still says "clipA + 2 more" with 4 clips.
- Undo of a move says "Undid: move_clip." (an internal name, like old bug 7).
- **Likely files:** `frontend/src/App.tsx` (title), the undo note text in `state/session.ts`.

### 11. Still open from earlier runs (cosmetic)
- **Old bug 4, leftover:** `pixelate everyone from 5 to 10 seconds` still asks seconds or minutes.
- **Old bug 7:** the history says "Hand edit: cut" for a trim.
- **Old bug D:** "0:12 of source, 0:10 after cuts" after a 1.4 s cut; 10.6 s is shown rounded down.
- **Old bug B:** the video shrinks as lanes are added. At 1920×1080, expanding "Show each" for 4 mask lanes took it to about 700 px wide, against 879×494 collapsed. At 1366×768 the timeline lanes need scrolling.

### Not bugs, seen
- **Stub analysis on new clips:** a multi-clip project and a photo open as "Not analysed" on stub (no per-clip cache), and the UI swallows the after-upload 503 quietly.
- **Console noise:** the console's only red errors were 502s while the backend was down, the one 500 from bug 1, and stub 503s from analysis.

## Not tested
- **Real models and services:** any real model (`local` / `remote`, D-022 detectors, Whisper, the VLM judge, a topic LLM, a planner LLM, the cloud opt-in with a real key), the GPU.
- **Live hardware:** a webcam, `--sink vcam` / OBS, SFace enrollment, a real face.
- **Inputs:** real drag and drop or the file picker (every upload fed the page's file input with a `File` built in the page), clips longer than 20 s.
- **Unclicked:** F-65 filters switched on, Delete on the project menu, the vision-threshold "Analyse again" flow (needs a non-stub backend), exporting the photo project.
- **Environments and layouts:** Firefox/Safari, a real projector, phones, keyboard-only use, two tabs, 1024 px wide (old bug C).
- **Checks done another way:** audio by ear (mutes checked with `silencedetect`; denoise and isolate only by replies and lanes). The bug 1 export itself (whole-frame blur seen in the preview only).

## Decisions made
None.

## Next steps
- **F-14 owner (or whoever is free before the demo):** bug 1. It's a few lines in `api/targets.py` and makes Target safe to use live. Until then: textured boxes only, and Undo on any error.
- **Player owner:** bug 2 if CC is in the script; bug 3 if photos are.
- **Bug 5:** a one-line reply change; worth doing so the editor doesn't contradict the live segment.
- **Bugs 4 and 6–11:** cosmetic, after the demo.
- **The test:** `test_saved_settings_are_used_and_the_file_is_private` fails on Windows (chmod), like the other known Windows-only permission tests. Mark it skip-on-Windows or accept it.

## Gotchas
- **Port 8000:** if another app holds it, the frontend can't be pointed elsewhere without editing `vite.config.ts`. I used a scratch config that spreads the real one and overrides `server.proxy` (not committed).
- **Path escapes:** `VIBE_DATA_DIR="C:\vd3"` inside a JSON string became `C:<VT>d3` (`\v` is an escape). Use `C:/vd3`.
- **Stub confidence:** `--uncertain-below` can't make stub keyframes uncertain (the stub's confidence is 1.0). To get review items on stub, make a clip where a block disappears briefly and analyse it with `--max-gap 2`.
- **Reload vs hash:** to reopen a project after editing the URL, reload (bug 9).
