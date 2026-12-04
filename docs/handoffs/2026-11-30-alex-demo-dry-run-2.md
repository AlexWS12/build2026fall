---
author: alex
date: 2026-11-30
branch: claude/demo-dry-run-2-61dc88
features: [demo]
base: v0.6.0 @ 50d7877
head: see the PR
status: ready for review
---

# Second demo dry run on v0.6.0: 10 of 12 bugs fixed on screen, 3 still open, 1 new bad bug in the drawn-box follower

No feature code changed. This entry repeats the [first dry run](archive/v0.6.0/2026-11-30-alex-demo-dry-run.md) on `main` at v0.6.0 (`50d7877`), in stub mode, on Windows, using its runbook. Every result below was seen on screen, in the API's replies, in the project files or in the exported file. Anything not checked is under "Not tested".

**Setup used:** Windows 11 Pro, AMD Ryzen 7 9700X, 31 GB RAM, RTX 5070 (unused: `VIBE_BACKEND=stub`). Node 22.16.0, uv 0.9.26, ffmpeg 8.0.1. The app's built-in browser pane (Chromium), emulated at 1024×768, 1366×768 and 1920×1080. A fresh worktree (no `node_modules`, no `.venv`) and a throwaway `VIBE_DATA_DIR=C:\vd`.

**Test clip:** synthetic, 20 s, 1280×720, H.264 + AAC. A red block that moves ("person in red"), a still blue block (a second person), a green square that shows at 0–5, 7–12 and 14–20 s (three face tracks), a grey moving `testsrc2` patch for Target, and a 220 Hz tone with pauses over pink noise. Cache filled with the runbook's vision command plus a third detector, `-d stub:color=blue,label=person`, so "everyone except the person in red" has someone to blur. A hand-written transcript was put in the cache the way `cache_transcript` in `tests/test_api_projects.py` does it. No real faces.

**Tests on this commit:** backend `uv run pytest -q --ignore=tests/benchmark`: 1916 passed, 3 skipped, 0 failed (the two Windows failures from the first run are fixed by #53). Frontend `npx vitest run`: 186 passed.

## Summary for Friday
- **Fixed and seen:** bugs 1, 2, 5, 7, 8, 9, 10, 11 and 12. The hand-edit bars now show on a 768 px tall window, so steps 10 and 11 work there.
- **Still open:** bugs 3 (time bases after a cut), 4 (misread phrasings) and 6 (a reload loses the export link, the hand-edit notes and the transcript panel). All three reproduce exactly as in the first run.
- **New, bad:** the F-14 drawn-box follower lost the box within about a second on this clip and jumped to empty background with full confidence. The held mask then sat in the wrong place for the rest of the export (new bug A). Rehearse Target on the real clip and look at the export. If the reply says "I lost it", use a chat mask instead.
- **#55 (analysis on upload):** no regression seen. A cached clip opens as "Analysed · 5 targets". An uncached clip opens as "Not analysed · Analyse video" without an error, and Analyse video gives the stub message.
- **#60 (F-65):** invisible, as intended. "make it black and white" and "make a sepia filter" get the usual "I couldn't turn that into an edit yet" reply, and no new controls appear.

## (a) The first run's bugs

| # | Bug | Result | What was seen |
|---|---|---|---|
| 1 | Hand-edit bars clipped at ≤768 px tall | **fixed (seen)** | At 1366×768 and 1024×768 the "person 2 selected · Remove blur · Cancel" bar (y=305–332, player panel ends at 384) and the Target bar (Blur / Pixelate / Black box, hint, **Done**, y=308–334) are inside the panel. Clicking **Remove blur** at 1024×768 replied "Removed the blur on person 2. Undo brings it back." Drawing a box and pressing **Done** worked at 1024×768. Also visible at 1920×1080 (bar bottom 645, panel bottom 696). The cost: the video shrinks (new bug B). |
| 2 | Undecodable clip shows a grey box | **fixed (seen)** | The mpeg4 clip from the brief opens the editor with "This browser can't play this video's format, so the preview can't show it. Re-encode it as H.264 MP4 (ffmpeg …) and upload that." under the player. `video.error.code` is 4. |
| 3 | Chat times, reply times and the ruler disagree after a cut | **not fixed** | After `cut 0:02 to 0:04` (applied), `mute where he says budget` replied "Muted 0:13.9–0:14.6." in **source** time (on screen it's about 0:10). `mute 0:14 to 0:15` replied "Muted 0:14–0:15." but wrote source 17.8–18.8 (`timeline.jsonl`), which is where the Mutes lane shows it. Same for `cut 0:02 to 0:04`, written as source 3.8–5.8. The export's spot to check also gives source time ("0:03.7–0:20" on a 0:16 export). |
| 4 | Misleading questions for near-miss phrasings | **not fixed** | Same replies as before: `blur faces at 0:05` and `blur faces for 2 seconds starting at 0:03` → "Who or what should I hide?…"; `pixelate everyone from 5 to 10 seconds` → "Is '5' in seconds or minutes?…"; `cut where he says thanks` → "Which part should I cut?…" ("thanks" is in the transcript). `mute where he says hello` works. |
| 5 | Backend down: raw 502 and a stale "ok" badge | **fixed (seen)** | Backend stopped: the badge turned to "Backend: unreachable" 9 s later. `mute the first 2 seconds` replied "Request failed: the editor's server isn't answering. Nothing was changed." After a restart the badge said "ok (stub)" 3 s later, and the same request replied "Muted 0:00–0:02." without a reload. One try each, timed by a script in the page. |
| 6 | A reload loses the export link, hand-edit notes and transcript | **not fixed** | After an export and a reload: no "Download export" link, the "Removed the blur…", "Pixelated your box…", "Trimmed to…" and undo/redo notes are gone, and the Transcript panel is back to the **Transcribe** button. The timeline and chat requests come back. |
| 7 | Undo notes use internal names | **fixed (seen), as scoped** | Notes say "Undid: a cut", "Redid: a cut", "Undid: a mask", "Redid: a mask". The history list still says "Hand edit: cut" for both a trim and a review cut, and "Hand edit: add mask" for a drawn box. The fix left those labels unchanged on purpose (demo-fixes entry). |
| 8 | The export's spot to check names a raw track id | **fixed (seen)** | "1 spot to check · object 1: lost, so its nearest known box stays masked (0:03.7–0:20)". |
| 9 | Missing full stop before "Nothing was changed." | **fixed (seen)** | Clicking an empty spot in Target mode: "Couldn't mask that: nothing is followed there; drag a box around the target instead. Nothing was changed." |
| 10 | Target bar says "Working on it…" while a preview waits | **fixed (seen)** | With `cut 0:12 to 0:13` waiting, the Target bar says "Apply or discard the preview first." |
| 11 | "everyone except" wording | **fixed (seen)** | Both halves. With people: "Blurred 1 person, leaving the person in red visible (the whole video)." On a face-only copy of the clip: "I found no people in this video, so there was nothing to hide. Nothing was changed." |
| 12 | Root `npm install` fails on Windows | **fixed (seen)** | `npm install` at the root of a clean worktree ran the frontend postinstall and exited 0 (PowerShell, Node 22.16.0). |

## (b) The demo path again (runbook steps 1–17)

| # | Step | Result |
|---|---|---|
| 1 | Upload the clip | OK. The editor opens with "Analysed · 5 targets" (#55: tracks were cached). |
| 2 | Analyse video | Not needed for the cached clip. Uncached clip: "Analysis failed: no analysis is cached for this video, and this server only replays cached results (VIBE_BACKEND=stub)… Nothing was changed." |
| 3 | `blur all faces` | OK: "Blurred 3 faces, each while on screen (the whole video)." |
| 4 | `blur everyone except the person in red` | OK, new wording: "Blurred 1 person, leaving the person in red visible (the whole video)." |
| 5 | `pixelate the person in red for the first half` | OK: "Pixelated 1 person, each while on screen (0:00–0:10)." |
| 6 | Transcribe, then `mute where he says secret` | OK: "Muted 0:04.3–0:05." |
| 7 | `mute 0:08 to 0:10` | OK before any cut. |
| 8, 9 | `reduce the background noise`, `remove the finger tapping and the computer fans` | OK, same replies as before. |
| 10 | Select a mask, **Remove blur** | OK at 1920×1080, 1366×768 and 1024×768. |
| 11 | **Target**, drag a box, **Done** | The bar works at every size. The follow was poor on this clip: "Pixelated your box and followed it from 0:02.3 to 0:03.2. I lost it before…" (drawn at 0:03, 1024×768), and "followed it from 0:09.3 to 0:10.4" (drawn at 0:10, 1920×1080). See new bug A. The first run followed its patch for the whole clip. |
| 12 | Review: **Confirm** one, **Cut** another | OK. Each one leaves the list, and the cut shows on the Cuts lane. Labels are rounded down (new bug D). |
| 13 | Trim handles, **Trim to …** | OK: "Trimmed to 0:01.8–0:19." The button said "Trim to 0:01–0:19" (new bug D). |
| 14 | Undo, Undo, Redo, history | OK when clicked about a second apart. Three quick clicks did one undo and ignored the other two (new bug E). The history lists every request with "Undo next" / "Redo next". |
| 15 | `cut 0:02 to 0:04`, Apply / Discard | OK. The preview bar showed "0:18 → 0:17 (0:01 removed)", Export was disabled, and **Discard** replied "Discarded the preview. Nothing was changed." **Apply** wrote the cut. |
| 16 | Transcript, CC, .srt | OK. CC shows the active line over the video. The SRT drops the cut and muted words and shifts the times for the cuts (checked line by line against the cuts and mutes). |
| 17 | Export, download | OK. Took about 9 s here (one run, wall clock in the browser, not a benchmark). 0:16.2, 1280×720, H.264 + AAC, which matches 20 s minus the 1.8 s review cut and the 2 s chat cut. `silencedetect` shows silence over each muted range. A frame at 0:08 shows the face blurred, the red and blue people unmasked as asked, and object 1's pixelation held on empty background (bug A). |

Audience requests: every phrase in the runbook's "Understood" and "Refused politely" lists gave the same kind of reply as in the first run. The "Not supported yet" list still gets a question or "I couldn't turn that into an edit yet". One exception is a test artefact, not a regression: `mute where he says banana` muted, because this run's transcript contains "banana". `mute where he says pineapple` was refused properly.

## (c) New bugs, ranked

### A. The drawn-box follower jumps to empty background with full confidence, and the mask is then held in the wrong place (bad; a privacy edit that misses)
- **Repro:** the test clip above (a grey `testsrc2` patch, 200×160, moving right at 10 px/s over flat grey 0x606060). Pause at 0:10, press **Target**, drag a box tightly around the patch, press **Done**.
- **Actual:** "Blurred your box and followed it from 0:09.3 to 0:10.4. I lost it before 0:09.3 and after 0:10.4…". In `tracks.user.json` the box is on the patch at 9.4–10.2 (conf 0.88–0.96). At 10.3 it jumps up onto flat grey (`[0.48, 0.382, 0.626, 0.593]`, conf **1.0**, state `tracked`), and at 10.4 jumps again (`[0.436, 0.032, 0.581, 0.243]`, conf 1.0). It happens backwards too: at 9.3 the box is on grey, conf 1.0. Past those ends the renderer holds the last box (fail closed by design), but that box is on empty background. In the export the patch is unmasked for most of the clip, and a mask sits where nothing is. The review queue and the export's spot to check do list the stretch as lost, so a careful user would notice.
- **Deterministic:** calling `follow_box("demo.mp4", 3.0, (0.4145, 0.6155, 0.569, 0.8408), track_id=…)` outside the app gives exactly the UI's keyframes. With the box moved 0.01 lower, the same call follows 2.3–5.0 without a jump. So it depends heavily on exactly where the box is drawn.
- **Not the cause:** `ncc` scores 0 on a perfectly flat window and on flat plus slight noise (checked with a synthetic frame), so the 1.0 comes from somewhere else in `BoxFollower.step` (the multi-scale search, the resize, or the template update). Not diagnosed further.
- **Real footage:** not tested. The first run's clip followed for the whole 20 s.
- **Likely file:** `backend/src/vibe/modules/vision/follow.py` (`BoxFollower.step`). F-14 owner.

### B. On a 768 px tall window the video is tiny (bad for a projector, otherwise cosmetic)
- The bug 1 fix lets the video shrink so that the bars stay visible. With 5–6 lanes the video is **295×166 px at 1366×768** and **286×161 at 1024×768** (849×478 at 1920×1080). The native video controls cover the lower third of that, and the mask buttons sit on top of the play and volume controls. CC text at that size is hard to read.
- **Workaround:** present at 1920×1080, as the runbook already says. It is no longer a blocker, just small.
- **Likely files:** `frontend/src/App.module.css` (editor grid rows), `frontend/src/components/Player.module.css`.

### C. At 1024 px wide, after an export, the header wraps and the spots list covers the player's buttons (cosmetic)
- **Repro:** 1024×768, export, then open "1 spot to check". The header becomes two rows ("Download export (0:16) · 1 spot to check" on the second). The open list overlays the player's **Target / Preview** buttons, so a click on Target hit the list instead. Closing the list fixes it.
- **Likely files:** `frontend/src/components/Toolbar.tsx` and its CSS (header layout, the `<details>` for spots).

### D. Times rounded down to whole seconds in some labels but not others (cosmetic)
- The trim button said "Trim to 0:01–0:19" and the timeline "Kept 0:01–0:19", while the chat said "Trimmed to 0:01.8–0:19.". The review items said "Target lost · object 1 · 0:00–0:01" next to "Cut 1.8 s", and "0:03–0:20" next to "Cut 16.3 s".
- **Likely files:** `frontend/src/components/TimelineView.tsx:180,192` (`formatTime` drops tenths), `frontend/src/components/ReviewPanel.tsx`.

### E. Quick Undo/Redo clicks are dropped without a sign (cosmetic)
- Undo, Undo, Redo clicked about 0.2 s apart did one undo: the chat showed one "Undid: a cut", and the history showed one step undone. The buttons stay enabled while an undo runs, so the extra clicks look accepted. Clicked a second apart, each one works. The notes also have no full stop ("Undid: a cut"), unlike every other note, and don't say which cut (a trim and a review cut both read "a cut").
- **Likely files:** `frontend/src/state/session.ts` (`undo_started` / `redo_started` return early when not idle), `frontend/src/components/Toolbar.tsx:46,60` (`disabled` only checks can_undo/can_redo).

### F. `GET /preview` logs a 404 console error after every request (noise)
- When no F-44 preview is waiting, the UI's preview check after each request gets a 404, which the browser logs as a red error: 80 of them in one session. Nothing shows to the user, but it hides real errors if someone opens the console on stage.
- **Likely files:** `frontend/src/api/client.ts:146` (`getPreview`), `backend/src/vibe/api/projects.py` (the preview route; a 200 with "none" would be quiet).

## Runbook corrections
Apply these to the [first run's runbook](archive/v0.6.0/2026-11-30-alex-demo-dry-run.md):
- **Install:** root `npm install` works on Windows now (bug 12). The block becomes `npm install` then `cd backend; uv sync; cd ..`.
- **There is no `VIBE_API_MODE`.** Only the frontend's `VITE_API_MODE=http` exists. The backend has no mode switch besides `VIBE_BACKEND`.
- **Window size:** 1366×768 now works for every step (bug 1), but the video is about 295×166 px there (bug B). Present at 1920×1080 if at all possible.
- **Step 4's reply** is now "Blurred 1 person, leaving the person in red visible (the whole video)."
- **Step 11:** rehearse Target on the real clip and check the drawn box in the export. If the reply says "I lost it" early, press Undo and draw again a little differently, or use a chat mask (bug A). Don't rely on it live without a rehearsal.
- **Step 14:** click Undo and Redo about a second apart (bug E).
- **Step 17:** the export took about 9 s here, against under 47 s in the first run, with fewer masks (one run each, not comparable or measured properly).
- **"If the backend dies":** the chat now says "the editor's server isn't answering. Nothing was changed." and the badge says "unreachable" within about 10 s. After a restart it says "ok" again within a few seconds, and requests work without a reload.
- **Undecodable clip:** the player now says so and gives the ffmpeg command. Still bring an H.264 MP4.
- **Steps 7, 15 and bug 3:** unchanged. Do the mutes before any cut.
- **Steps 1–2:** with `local` or `remote` the upload now analyses straight away (#55). Not tested here; on `stub` the cached clip is analysed on open.

## Not tested
- Any real model (`local` / `remote`, the D-022 detectors, Whisper, the VLM judge, the GPU), and #55 with a non-stub backend (the UI busy during the after-upload analysis).
- F-65 switched on (it is off by default, and the brief was to check that it stays invisible).
- The F-14 follower on real footage (bug A was seen on a synthetic clip only).
- Audio by ear. Mutes were checked with `silencedetect`; denoise and isolate voice only by the replies and lanes.
- Uploads by real drag and drop or the file picker (the page's file input was fed a `File` built in the page, as in the first run).
- The export's "stale" marker, Firefox and Safari, a real projector, a phone, keyboard-only use, two tabs at once, clips longer than 20 s, live mode (F-50).

## Decisions made
None.

## Next steps
- F-14 owner: bug A, before relying on Target in the demo.
- Owners of bugs 3, 4 and 6 (still open, unchanged): fix before the 2026-12-01 freeze or say it out loud on stage.
- Bugs B–F are cosmetic or noise. Pick them up only if there's time after the freeze-critical ones.
- Rehearse once on the demo laptop and display with the real clip, especially step 11.

## Gotchas
- `mute where he says banana` is only a refusal if "banana" isn't in the transcript. Pick a word that isn't there for the "refused" demo.
- Uploading the same file again reuses its cache (keyed by sha256). To get a different cache (for example face-only tracks), re-encode the clip so its bytes change.
