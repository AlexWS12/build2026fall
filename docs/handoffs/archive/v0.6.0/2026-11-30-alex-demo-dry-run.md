---
author: alex
date: 2026-11-30
branch: claude/demo-dry-run-0759b3
features: [demo]
base: v0.4.0 @ 50c216d
head: see the PR
status: ready for review
---

# Demo dry run on main (50c216d): a runbook for Friday and a ranked bug list

No feature code changed. This entry is the result of walking the whole demo path in the app on `main` at `50c216d`, in stub mode, on Windows. Every result below was seen on screen, in the API's replies or in the exported file; anything not checked is listed under "Not tested".

**Setup used:** Windows 11 Pro, AMD Ryzen 7 9700X, 31 GB RAM. The machine has an RTX 5070, but nothing used it: `VIBE_BACKEND=stub`. Node 22.16.0, uv 0.9.26, Python 3.12.12. The app's built-in browser pane (Chromium), at its default 1024×768 and emulated at 1366×768 and 1920×1080. Data folder: a throwaway `VIBE_DATA_DIR`, not the repo's `data/`.

**Tests on this commit:** backend `uv run pytest -q --ignore=tests/benchmark`: 1862 passed, 2 skipped, 2 failed (the two known Windows-only ones: `test_writing_keeps_the_timeline_permissions` and `test_a_pending_file_that_cant_be_written_raises_and_leaves_the_old_one`). Frontend `npx vitest run`: 174 passed.

## Top 5 for Friday
1. **Demo blocker on a ≤768 px tall window:** the F-42 "Remove blur" bar and the F-14 Target bar (effect picker and **Done**) are clipped out of sight (bug 1). Present in a 1920×1080 window, or use Delete and Esc.
2. **Bad:** a clip the browser can't decode is accepted, and the player is just a grey box with no message (bug 2). Bring an H.264 MP4.
3. **Bad:** after a cut, chat times and the timeline ruler disagree (bug 3). Do the cut last.
4. **Bad:** reasonable phrasings get a misleading question (bug 4). Type the requests from the runbook, not variations.
5. **Bad:** with the backend down, the chat shows a raw "502" and the header still says "Backend: ok" (bug 5). It recovers by itself once the backend is back.

## (a) Demo runbook

### Before the day
1. Use an **H.264 MP4** clip (`ffmpeg -i in.mov -c:v libx264 -pix_fmt yuv420p -c:a aac out.mp4`), 10–30 s long, with 2–3 people whose faces show, a short line of speech, and some steady background noise. Don't commit it.
2. Present with the browser window at **1920×1080** (or full screen on a 1080p display). At 1366×768 and smaller the hand-edit bars are hidden (bug 1).
3. Decide the backend:
   - **`stub` (what was tested tonight).** Analyse and Transcribe only replay the cache, so fill it the evening before (steps below).
   - **`local` on a laptop with the vision extras** would let Analyse run on stage (F-10b handoff: about 14 s for 4 s of video on an M2). **Not tested tonight.** Rehearse it on the demo laptop before relying on it.
4. Close other apps that could take ports 8000 and 5173 (the Vite proxy is hard-wired to `localhost:8000`).

### Install (Windows, PowerShell)
```powershell
npm install --ignore-scripts
cd frontend; npm install; cd ..
cd backend; uv sync; cd ..
```
The root `npm install` (and `npm --prefix frontend install`) fails on Windows with nested postinstall errors (bug 12); `cd frontend; npm install` works. The Windows-fixes PR fixes the root script.

### Fill the cache for stub mode (the evening before)
Use the same `VIBE_DATA_DIR` for these commands and for the server. A short path avoids the Windows 260-character limit (luis's F-13 handoff).
```powershell
$env:VIBE_DATA_DIR = "C:\vd"
cd backend
# Faces and people. With the vision extras installed this can be the real D-022 default instead
# (`-d tv-frcnn-mobile -d "yunet:weights=@yunet,threshold=0.6,grow=2.2" --every 3 --stitch --heads`), not tried tonight.
uv run python -m vibe.modules.vision analyze C:\path\demo.mp4 -d stub:color=red,label=person -d stub:color=green,label=face --every 3 --tracker iou
```
For a real transcript, run `uv run python -m vibe.modules.transcribe C:\path\demo.mp4` once with `VIBE_BACKEND=local` and `faster-whisper` installed (not tried tonight), or copy a teammate's `cache/<sha256>/transcript/` folder. Tonight a transcript was written into the cache by hand, the way `cache_transcript` in `tests/test_api_projects.py` does it.

### Start
Two terminals, from the repo root:
```powershell
$env:VIBE_DATA_DIR = "C:\vd"; $env:VIBE_BACKEND = "stub"; uv run --directory backend uvicorn vibe.api.app:app --port 8000
```
```powershell
cd frontend; $env:VITE_API_MODE = "http"; npx vite --port 5173 --strictPort
```
(`npx vite` is what tonight's run used; it's the frontend's `npm run dev`. `--strictPort` makes it fail loudly instead of moving to another port.)
Open http://localhost:5173. The header badge should say **Backend: ok (stub)**. `VITE_API_MODE=http` matters: without it the UI falls back to demo data when the backend doesn't answer, which would look like the app works when it doesn't.

### The demo, step by step
"Live: safe" means it worked every time tonight. Times are what I typed; they assume a 20 s clip.

| # | Do or type | What happened tonight | Live? |
|---|---|---|---|
| 1 | Drop the clip on the landing page | The editor opens at `#/p/<id>`, the header says the size and length. If the clip's tracks are cached, the badge says "Analysed · N targets" at once. | safe |
| 2 | (only if the badge says "Not analysed") **Analyse video** | Stub with a cache: "Analysed the video: 2 targets found." Stub with no cache: a clear message about `VIBE_BACKEND`, nothing changed. | safe on stub with a cache |
| 3 | `blur all faces` | "Blurred 3 faces, each while on screen (the whole video)." Face lanes appear, the preview blurs them, and the Review panel lists any lost stretches. | safe |
| 4 | `blur everyone except the person in red` | "Blurred 1 target (the whole video)." The other person is blurred, the red one isn't. On stub this uses the colour judge, so describe by colour. | safe on stub with colour wording |
| 5 | `pixelate the person in red for the first half` | "Pixelated 1 target, each while on screen (0:00–0:10)." The lane covers the first half. | safe |
| 6 | `mute where he says <a word in the transcript>` (needs Transcribe pressed once) | "Muted 0:05.4–0:06." The export is silent there. Don't use a word at the very end that is "thanks" or "please" (bug 4). | safe |
| 7 | `mute 0:08 to 0:10` | "Muted 0:08–0:10." | safe **before any cut** (bug 3) |
| 8 | `reduce the background noise` | "Added noise reduction to the whole video." | safe |
| 9 | `remove the finger tapping and the computer fans` | "Turned down everything but the voices over the whole video." | safe |
| 10 | Click a mask in the preview, then **Remove blur** (or press Delete) | "Removed the blur on person 2. Undo brings it back." | safe **at 1080p**; at ≤768 px tall only Delete works (bug 1) |
| 11 | **Target**, then drag a box around something with texture, then **Done** | "Blurred your box and followed it from 0:00 to 0:19.9." A yellow "object 1" lane appears; the mask follows it in the preview and the export. Clicking an outlined detected person masks it ("Blurred the person you clicked while it's on screen."). | safe at 1080p (bug 1); draw around something with detail, not a flat colour (F-14 gotcha) |
| 12 | Review panel: **Confirm** one item, **Cut** another | Each one disappears from the list; the cut shows on the Cuts lane. | safe |
| 13 | Drag the two trim handles, then **Trim to 0:01–0:18** | "Trimmed to 0:01–0:18." The cut parts show hatched. | safe |
| 14 | **Undo**, **Undo**, **Redo**, then the clock icon (history) | Undo and redo work; the history lists 13 requests with "Undo next" / "Redo next" tags. | safe (labels are rough, bug 7) |
| 15 | `cut 0:02 to 0:04` | F-44 preview: "Nothing is changed until you apply it", the bar says 0:20 → 0:18, the request box and Export are disabled. **Apply** writes it; **Discard** says nothing changed. | safe; do it **after** the mutes (bug 3) |
| 16 | Transcript panel: **Transcribe**, **CC**, **Download .srt** | The panel lists the lines; CC shows the active line over the video; the SRT drops the cut and muted words and shifts times for the cut. | safe on stub with a cached transcript |
| 17 | **Export**, then **Download export** | Rendering took under 47 s here for a 20 s 720p clip with 5 masks, denoise and isolate_voice (one run, wall clock in the browser, not a benchmark). The MP4 is 0:17.8, H.264 + AAC, plays in the browser, faces and the drawn box are blurred, and the muted ranges are silent (checked with ffmpeg `silencedetect`). | safe; leave time for the render |

### Audience requests: what they'll get
Safe to try live (they're understood, or refused politely with nothing changed):
- Understood: `blur everyone`, `blur the faces`, `blur faces in the second half`, `black box the faces in the second half`, `pixelate everyone from 5 seconds to 10 seconds`, `blur all faces from 0:05 to 0:10`, `mute the first 5 seconds`, `mute the last 3 seconds`, `mute the audio`, `cut the last 5 seconds`, `cut the first half`, `keep only 0:05 to 0:10`, `cut the part where he says secret`, `mute the word secret`, `denoise 0:00 to 0:05`, `isolate the voices from 0:10 to 0:20`, `undo`, `redo`.
- Refused politely: `cut 0:30 to 0:40` (past the end), `cut 0:00 to 0:20` (the whole video), `mute from 0:10 to 0:05` (backwards), `blur the license plates` (none found), `mute where he says banana` (not in the transcript), `undo the blur` (explains linear undo), `keep only the dialogue from 0:30 to 1:00` (asks which meaning), gibberish, emoji, a 5000-character message.
- Not supported yet (a question, nothing changed): `mute him`, `blur the person on the left`, `blur everyone except me`, `blur the dog`, **`remove the people in the background`** (the project's own headline example, so don't invite it), `speed it up`, `make it black and white`, `add background music`, `bleep the word password`, `make it better`, Spanish (`silencia los primeros 5 segundos`), and two edits in one message with a time on only one (`blur all faces and mute the first 5 seconds`).

### If something goes wrong on stage
- **The backend dies:** the chat shows "Request failed: … 502" and the badge still says ok (bug 5). Restart the backend; the next request works without reloading the page.
- **A reload:** the project, timeline and chat requests come back. The export link, the hand-edit notes and the transcript panel don't (bug 6): press Transcribe again, and Export again if needed.
- **A preview is waiting:** everything that edits is disabled until Apply or Discard. Look for the bar in the chat panel.

## (b) Bugs, ranked
Real bugs first, by severity. Stub-mode limitations are listed separately after them.

### 1. Hand-edit bars are clipped out of sight on windows ≤768 px tall (demo blocker on a 720p/768p projector, otherwise bad)
- **Repro:** browser window 1366×768 (also 1024×768). Open an analysed project with a few masks. Click a mask in the preview; or click **Target**.
- **Expected:** the "person 2 selected · Remove blur · Cancel" bar, and the Target bar (Blur / Pixelate / Black box, hint, **Done**), show under the video.
- **Actual:** both bars render below the player panel's bottom edge, under the Timeline panel. Measured with `getBoundingClientRect`: at 1366×768 the panel ends at y=382 and the selection bar is at y=375–421; at 1920×1080 the panel ends at y=694 and the bar (606–652) shows. The time readout ("0:08 / 0:20 · Exports as 0:17") and "An approximate preview…" line are clipped too. Delete (remove the selected mask) and Esc (leave target mode) still work, so it's recoverable by keyboard, but the effect picker for a drawn box (Blur / Pixelate / Black box) can't be reached.
- **Related:** the video shrinks as lanes are added, because the timeline row is `auto` and the player row is `minmax(0, 1fr)`: 427×240 px at 1366×768 with 6 lanes.
- **Console/server:** nothing.
- **Likely files:** `frontend/src/App.module.css:86-96` (editor grid rows), `frontend/src/components/Panel.module.css:6` (`overflow: hidden`), `Player.tsx:338` (selection bar), `TargetLayer.tsx` (target bar).

### 2. A clip the browser can't play is accepted, and the player says nothing (bad)
- **Repro:** `ffmpeg -f lavfi -i testsrc=s=320x240:d=3 -c:v mpeg4 -an mpeg4.mp4`, upload it.
- **Expected:** a message that the browser can't play this codec (and a hint to re-encode to H.264), or a conversion.
- **Actual:** upload is 201, the editor opens, the player is a grey box. `video.error.code` is 4 (`MEDIA_ERR_SRC_NOT_SUPPORTED`). No chat or UI message. HEVC `.mov` files from phones may hit the same on Chrome for Windows (not tested). A non-video file is refused properly ("not a readable video", 400).
- **Likely files:** `frontend/src/components/Player.tsx` (no `onError` on the `<video>`), `backend/src/vibe/api/projects.py` `create_project` (no codec check).

### 3. After a cut, chat times, reply times and the ruler disagree (bad)
- **Repro:** `cut 0:02 to 0:04`, Apply. Then `mute where he says secret` and `mute 0:08 to 0:10`.
- **Actual:** the word mute replies "Muted 0:05.4–0:06." in **source** time (on screen it's 0:03.4–0:04). The literal mute is read as **on-screen** time, as designed by luis's trim-handles change, and lands at source 0:10–0:12, so on the Mutes lane (ruler in source time) it sits at 0:10–0:12 while the reply says 0:08–0:10. Both edits are correct in the export; it's the numbers shown that disagree.
- **Expected:** one time base in replies, and a way to see on-screen time on the ruler (already a next step in luis's handoff).
- **Likely files:** `backend/src/vibe/agent/describe.py` (reply text for `find_speech` ranges), `agent/execute.py` (`ScreenTime`), `frontend/src/components/TimelineView.tsx` (ruler).

### 4. Misleading questions for phrasings close to supported ones (bad)
- `blur faces at 0:05` and `blur faces for 2 seconds starting at 0:03` → "Who or what should I hide? Right now I can do faces, people or license plates…", though "faces" was said.
- `pixelate everyone from 5 to 10 seconds` → "Is '5' in seconds or minutes?", though the unit is at the end. `pixelate everyone from 5 seconds to 10 seconds` works.
- `cut where he says thanks` → "Which part should I cut?". `_POLITE_END` in `backend/src/vibe/agent/templates.py:430` strips a trailing "thanks" / "thank you" / "please" as politeness, so the word to find is lost. `cut where he says hello` reaches `find_speech` normally.
- **Likely files:** `backend/src/vibe/agent/templates.py`.

### 5. Backend down: raw error text and a stale "ok" badge (bad)
- **Repro:** stop the backend, send `mute the first 2 seconds`.
- **Actual:** the chat says "Request failed: POST /api/projects/prj_06c864ee7e23/requests failed: 502 Nothing was changed." and the header badge still says "Backend: ok (stub)". After restarting the backend, the same request works without a reload ("Muted 0:00–0:02.").
- **Expected:** plain words ("The editor's server isn't answering. Nothing was changed.") and the badge turning red.
- **Likely files:** `frontend/src/api/client.ts` (error message), the header's status badge (`StatusBadge`), `components/ChatPanel.tsx:209`.

### 6. A reload loses the export link, the hand-edit notes and the transcript panel (bad)
- **Repro:** export, then reload the page.
- **Actual:** the project, timeline and chat requests come back. The "Download export" link is gone though the file is still on the server; the notes for hand edits ("Trimmed to…", "Removed the blur…", "Blurred your box…", undo/redo notes) are gone from the chat; the transcript panel and CC need Transcribe again (already noted in paulallain's F-61 handoff).
- **Likely files:** `frontend/src/state/useSession.ts` (what's loaded on open), `backend/src/vibe/api/projects.py` (no route lists exports; hand edits aren't written to `chat.jsonl`).

### 7. Undo/redo and history labels use internal names (cosmetic)
- Chat notes say "Undid: a cut", "Undid: add_mask", "Redid: add_mask". The history lists a trim and a review cut both as "Hand edit: cut", and a drawn box as "Hand edit: add mask".
- **Likely files:** `frontend/src/state/session.ts` or `useSession.ts` (note text), `frontend/src/components/HistoryMenu.tsx`.

### 8. The export's "1 spot to check" names a raw track id (cosmetic)
- Shows "trk_99025415_5: lost, so its nearest known box stays masked (0:13.7–0:13.8)" instead of "face 3".
- **Likely file:** the export summary in the header (`frontend/src/components/Toolbar.tsx`), or the renderer's audit text it shows.

### 9. A missing full stop in failure notes (cosmetic)
- "Couldn't mask that: nothing is followed there; drag a box around the target instead Nothing was changed." `ChatPanel.tsx:209` appends " Nothing was changed." without checking for a full stop.

### 10. The Target bar says "Working on it…" while a preview waits (cosmetic)
- **Repro:** `cut 0:12 to 0:13` (don't apply), then Target. Clicks are correctly ignored, but the hint says "Working on it…" when it's waiting for Apply or Discard. `TargetLayer.tsx:146`.

### 11. "everyone except" wording (cosmetic)
- On a video with face tracks only, `blur everyone except the person in red` says "I found no targets in this video", though it has 2 (no **people**). When it works, the reply "Blurred 1 target" says neither "person" nor who was left visible.
- **Likely file:** `backend/src/vibe/agent/describe.py`.

### 12. Root `npm install` fails on Windows (bad, install only)
- Nested postinstall errors from `npm --prefix frontend install`. Workaround in the runbook. A fix is in the Windows-fixes PR from tonight; not touched here.

### Stub-mode limitations (not bugs)
- **Analyse** only replays the cache: with nothing cached it says so and changes nothing. Fill the cache with the vision CLI first.
- **Transcribe** only reads a cached transcript, so mute-by-word, captions and CC need one in the cache.
- **The stub colour detector** makes one box per colour, so a stray patch can become a one-keyframe track with a huge box. The renderer holds a lost track's box (fail closed), so the export showed a large blurred block around 0:14 on the test clip, and the Review panel listed it. Real detectors will fragment differently, but held boxes are the same mechanism (eduardo's F-10b handoff).
- **The colour judge** only answers colour descriptions ("in red"), so "the person in a hoodie" will be `unsure` and masked.
- Pixelating a flat-coloured test box looks unchanged; use real footage.

## (c) Not tested
- **Any real model:** `local` / `remote` backends, the D-022 detectors, Analyse running on stage, the VLM judge, real Whisper, the GPU. Everything ran on `stub` with a synthetic clip (coloured boxes, a textured patch, a 220 Hz tone with pauses and pink noise). No real faces.
- **Audio by ear.** Mutes were checked with `silencedetect` on the export; denoise and isolate_voice only by the replies and lanes.
- **The drop zone by drag and drop or the file picker.** Uploads went through the page's file input (a `change` event with a `File` built in the page), which is the same code path after the drop. The real picker and drop weren't clicked.
- **The export's "stale" marker** after a new edit.
- **Firefox, Safari, a real projector, a phone or tablet layout, keyboard-only use, two tabs or two users at once.**
- **Clips longer than 20 s**, and F-14's 60 s follow limit.
- **Live mode (F-50).**
- **PR #47 (analysis on upload)**, not merged at `50c216d`. If it merges before Friday, steps 1–2 change: a non-stub backend analyses on every upload and the UI is busy until it finishes. Re-run this list after it lands.

## Decisions made
None.

## Next steps
- Owners of bugs 1–6 decide whether each is a fix before the 2026-12-01 freeze or a "say it out loud" at the demo. Bug 1 is the one most likely to bite on stage.
- Rehearse once on the actual demo laptop and display, with the real clip, at the real resolution, and with the backend the team picks (stub with a filled cache, or `local`).
- Re-run steps 1–17 after any merge to main before Friday.

## Gotchas
- **Preview vs hand edits:** chat cuts wait for Apply (F-44), but Review **Cut** and trim handles apply at once (they're hand edits). Undo covers both.
- **Clicking just outside a mask** started playback once (the click reached the video, not a mask). Aim for the middle of the mask, or pause first.
- **In Target mode the video's own controls are covered;** seek with the timeline or press Done (F-14 gotcha, seen again).
- **Uploading the same file twice** reuses its cache (keyed by sha256), so a second project of the same clip opens already analysed.
