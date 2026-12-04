# Changelog

All notable changes, one section per version. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [SemVer](https://semver.org/) as described in [HANDOFF.md](HANDOFF.md#versions).

This file is written at **sprint close** (`/b-release`), from that sprint's handoff entries. During a sprint, current work lives in [docs/handoffs/](docs/handoffs/).

## [Unreleased]

## [0.8.0] - 2026-12-04
Demo day, after the Sprint 7 release: the last roadmap features, all tried on the demo data in a sixth dry run (no blockers).

### Added
- "Blur everyone except me" on uploaded videos: tracks that are surely the enrolled face stay visible, everyone else and anyone unsure is masked; same template and matching as live mode, verdicts cached locally, nothing sent anywhere (F-52, #133).
- Background edits: "blur the background", "black out the background", "turn the background green", "unblur the background", optionally timed; people kept by their shape (F-15) or padded box; the `set_background` op, `schema_version` 3 written only when used (D-037) (F-63, #134).
- Remove a person and fill their place with background ("remove the man in red", "erase him" with a selection), from nearby frames on a still camera, inpainting where their place is never empty (with OpenCV); a moving camera or a missing background covers them instead and the export says so; the `remove` effect, `schema_version` 4 written only when used (D-038) (F-16, #137).

### Changed
- Readers take timelines of `schema_version` 1 to 4; projects from v0.7.0 open unchanged (#134, #137).

### Fixed
- `npm run dev` reloads the backend on source changes only: a `uv sync` / `uv run` while it ran could stop the backend (#135).

## [0.7.0] - 2026-12-04
Sprint 7: demo. Five dry runs (the last with no blockers), the stalled features finished and merged, and the final pass on demo day. `demo-stable` (993726a) is the commit dry run 5 walked through.

### Added
- Standing rules in the renderer, preview and review, set and removed from chat (F-51, #67).
- Photos as one-frame videos: JPEG / PNG / WebP on upload and in the CLI (F-60, #68).
- Live pipeline: `python -m vibe.live` from a file or webcam, lookahead delay buffer, fail closed (F-53, #69 via #78, #79); the live feed as a virtual camera for OBS (`--sink vcam`, D-029) (F-54, #80); change live rules mid-stream from chat (F-55, #110).
- Identity enrollment and live "only I am visible", everyone unsure masked (F-52, #84 via #94).
- Cloud description judges (Claude, OpenAI) behind `VIBE_VLM_ALLOW_CLOUD` (F-13, #82).
- Cut by on-screen content ("cut the parts with the dog") and by a described person, sure matches only, always previewed; D-030 (F-22, #88, #90, #92, #93).
- Cut or mute by topic ("cut where she talks about X") (F-21, #91 via #95); the topic judge follows the planner chosen in Settings (#106).
- Undo / redo several edits or all of them from chat (F-43, #96).
- Planner LLM chosen in a Settings page, with a per-project opt-in before anything goes to a cloud model; D-031 (F-05, #98, #100); the planner reads the chat so far for follow-ups (#105).
- Vision thresholds in Settings, and "Analyse again" when they change (F-10, #107).
- Project cards on the start screen: open, rename, delete (#101).
- Multi-clip projects: several files joined on upload, a Clips lane, "the second clip" in chat (F-62, #102); clips moved, added and removed after edits, with undo; D-032 (#104).
- Point at something in the player, then say what to do with it (F-66, #103).
- Diarization and "mute speaker 2", speakers named in the transcript (F-32, #108, #112).
- Change a selected mask's effect and correct its box on one frame (F-42, #109).
- Cut the silences / remove the dead air (F-23, #111).
- Export with burned-in captions, optional (F-61, #114).
- Generated looks, phase 2: a previewed suggestion for whole-frame looks no tool covers, off by default (F-65, #116).
- `VIBE_API_PORT` picks the backend port for `npm run dev` and the UI proxy (#126).
- "Keep only the main speaker" / "mute everyone except speaker 1": one mute per other speaker from the diarization, one undo; asks on ties, a single voice, or a described person (F-34 phase B, #129).
- Segmentation shapes instead of padded boxes in the export and the preview, from Luis's spike; off by default (`VIBE_SEGMENTER`), any shape failure falls back to the box (F-15, #49 via #130).
- Generated looks can be applied, undone and exported: the `apply_look` op, `schema_version` 2 (reads 1 and 2), masks drawn before and after the look; still off by default (`VIBE_CODEGEN`); D-035 (F-65 phase 3, #131).
- Move, swap and remove clips from chat ("swap clips 1 and 2", "remove the second clip"): `move_clip` / `remove_clip` toolbox tools shared with the Clips lane, refused while boxes drawn by hand exist, joined before anything is written; D-036 (F-62, #132).

### Changed
- "Darkroom" UI reskin, and a timeline that grows lanes as edits land (#97); the chat gets the room, Review and Transcript fold (#85, #87).
- Decisions D-006 to D-027, D-029 and D-030 accepted (#72, #81, #89).
- The contract is `schema_version` 2 (#131): new projects can't be opened by code from before it, including `demo-stable`.
- Roadmap rows brought up to date for every merged feature (#123, #128).

### Fixed
- Privacy: in Target mode, a box drawn on flat background blurred the whole frame; it's now refused and nothing is saved (dry run 3, #118). A redrawn or picked hand-drawn box stays masked over the whole clip (F-14, #63).
- On-screen times after cuts everywhere: replies, transcript, history, timeline summary, Target and trim (#65, #71, #74, #118, #121, #122).
- Captions drawn above masks instead of under them; a photo plays right after upload; editing the address switches project (#121).
- Cuts shorter than one frame, or of a photo, are refused with a reason (#120); an unreachable Ollama gets a plain reply in about a second (#120, #125).
- Notes, export link and transcript survive a reload (#70); the header stays on one row (#75); `GET /preview` answers null when nothing waits (#76); misread phrasings from the dry runs (#64); video size on short windows (#62).
- The two bad bugs from dry run 4 (#117) and the cosmetic bugs from dry run 5 (#125).
- A cut or keep preview on a multi-clip project no longer crashes after the clips were moved (#132); after a chat clip move the tracks are read again, so masks stay on the right clip (#132).

## [0.6.0] - 2026-11-30
Sprint 6: everything into the app before the freeze. Closed a day early (2026-11-30); the Sprint 7 demo sprint and its feature freeze start 2026-12-01.

### Added
- Live feasibility spike: per-stage latency on real clips; on the RTX 5070, live fits 30 fps at 720p if detection runs every 2–3 frames (F-50, #39).
- The Analyse button runs vision detectors through stub / local / remote; app default D-022 (Proposed): people + grown YuNet faces + head boxes, every 3rd frame; track stitching; an offline bake-off runner; a page to draw ground-truth boxes and face labels for 3 clips (F-10b, F-09b, #44).
- Analysis starts right after upload, and `VIBE_TRANSCRIBE_BACKEND` picks the transcription backend (F-10, F-31, #47 via #55).
- Click a mask in the player and remove it, undoable (F-42, #44); trim handles and a draggable playhead on the timeline, with chat times read as on-screen times (F-42, F-20, F-12, #48).
- Target mode: click an outlined target or draw a box in the player to mask it, followed through the clip on CPU, undoable (F-14, #50).
- Preview-before-apply for cuts and keeps (F-44, #43).
- `isolate_voice`: keeps the voices and turns down taps, clicks and fans (stub) (F-34, #41 via #42).
- VLM description judge and a measurement script, with first measured numbers (F-13, #46).
- Captions: `.srt` / `.vtt` downloads and a CC toggle, following cuts and mutes; D-024 (Proposed) (F-61, #51).
- Generated tools, phase 1, off by default: for a request no tool covers, a model writes a per-frame function that is checked against allowlists, run in a separate process and previewed; stub and Gemini backends; D-025 (Proposed) (F-65, #60).
- Demo runbook and a ranked bug list from a full dry run (#52).

### Changed
- Planner LLM: no hosted model; D-023 Accepted (templates first, Gemma 4 E4B on local Ollama, Gemini free tier opt-in); the Claude planner was dropped (R-1b, #45, #44).
- Blurring faces, people or plates follows each tracked target instead of covering the whole clip (#44).

### Fixed
- ByteTrack no longer leaves one-frame copies of a track (F-10, #47 via #55).
- Demo path: the hand-edit bars stay visible on short windows; an unplayable video says so; a stopped backend reads as plain words and turns the badge red; undo notes, failure notes, the Target bar during a preview, track names in the export's spots to check, and "everyone except" replies read in plain words (#54, #57, #58, #59).
- Windows: the root `npm install` no longer loops; `doctor` puts a 12 GB RTX 5070 in tier 2; pytest collects on Windows (#53).

## [0.5.0] - 2026-11-24
Sprint 5: real vision and audio in the app. Tagged late (2026-11-30) at the last merge of the sprint (#40); everything else moved to Sprint 6.

### Added
- The renderer applies denoise in exports (F-33b, #40).

## [0.4.0] - 2026-11-17
Sprint 4: the app really edits + human in the loop.

### Added
- Plan executor: a chat request is applied to the timeline. Every step is dry-run on a copy first, then written as one batch; a refused step writes nothing and replies `not_applied` with the reason.
- Plain-words replies ("Muted 0:00–0:05.") with the tool steps behind a disclosure (F-40).
- Undo / redo per request, as tools, chat requests and routes, plus a History list in the header (F-43).
- API routes: project list and info, source video (with Range), history, undo/redo, tracks, analysis, exports and the stored conversation.
- UI: export button (stale once the timeline changes), live preview of edits in the player with a Preview / Original switch, a timeline with playhead and named mask lanes, a landing page with recent projects, reload reopens the project, and a new look. The UI session is one state machine.
- Review queue for low-confidence mask stretches (lost, no track, uncertain, gap) with Confirm and Cut, and a new `confirm_mask` op (F-41, D-021 Proposed).
- Targeting by description: `find_by_description` ("the person in red", "everyone except the person in red"), a colour-judge stub and a cache of verdicts. Unsure tracks are always masked (F-13).
- Transcription with word timestamps (faster-whisper on CPU) through F-08's `run_analysis`, a transcript panel, and `find_speech` for "mute / cut where he says X" (F-31, F-21).
- `keep_range` and "keep only …" requests; a request's ops land in one batch (`append_many`) (F-20).
- `resolve_range` for halves, thirds, first/last N, before/after/between, with past-the-end checks (F-12).
- Mask audit in `RenderResult`, matching the renderer frame by frame; `--project` export uses the video's cached F-10 tracks, with `--analysis KEY` (F-11).
- Benchmark: 9 licensed Pexels clips in the manifest, person labels for 5 of them (F-09b).

### Changed
- Decision D-020 (Proposed): Qwen3.5-4B (local) / 9B (remote) as the VLM for F-13.
- Contract: new op kind `confirm_mask` and an optional `TimelineState.reviewed`; `schema_version` stays 1.

## [0.3.0] - 2026-11-10
Sprint 3: first real edits. Tagged late, on 2026-11-17, at `751159b` (the last merge of 2026-11-10). F-11, F-12, F-20 and F-31 merged after that, so they're in 0.4.0.

### Added
- API routes: upload, chat request (planned, not applied yet) and timeline state, one request at a time per project (F-64).
- Renderer: per-frame path, MP4 export, blur / pixelate / black box, cuts and mutes; fails closed when a track is missing (F-04).
- Detect-and-track pipeline: detector interface and adapters, IoU and ByteTrack trackers, per-video cache, `retrack` from cached detections (F-10).
- Compute backends `stub` / `local` / `remote` over the shared cache, a model server, `doctor`, `download`, PyTorch extras and the team GPU survey (F-08).
- Mute a time range with edge fades, an `unmute` tool and `TimelineState.mutes_at` (F-30).
- `denoise` tool and templates with a stub spectral gate; the renderer doesn't apply it yet (F-33).

### Fixed
- "mute it" / "silence it" no longer mute the whole clip; the planner asks instead (F-30).

F-64 and F-04 are listed in Sprint 2's "Closed" line, but they merged on 2026-11-04 and 11-05, after the Sprint 2 cut, so they're in this version.

## [0.2.0] - 2026-11-03
Sprint 2: first end-to-end path. Tagged late, on 2026-11-17, at `b5e3c66` (the last merge of 2026-11-03).

### Added
- Toolbox: five typed tools, registry, CLI; `find_objects` fails closed without analysis, `cut_range` refuses to cut the whole video (F-06).
- Planner, part 1: template parser, time phrases, plan validation and clarify replies, with a slot for the LLM (F-05).
- Benchmark harness: clip manifest, label format, detection and exposure scoring, `report` with the hardware stated (F-09).
- Research: R-3 model shortlist (D-015 Proposed), R-4 data policy and target shape (D-017, D-018 Proposed), R-1 planner-LLM doc (no model picked yet).

## [0.1.0] - 2026-10-28
Sprint 1: foundation + stack decisions.

### Added
- Project docs: README, CLAUDE.md, HANDOFF.md (branches, handoffs, versions), docs/ARCHITECTURE.md (layers, contract, live mode, compute tiers, storage, decisions D-001 to D-014), docs/ROADMAP.md (backlog F-01…F-63, weekly sprints up to demo day on 2026-12-04, claiming a card).
- Team Claude Code skills: `/b-sync`, `/b-handoff`, `/b-release`.
- Repo skeleton (F-01): `backend/` uv project with the `vibe` package, `VIBE_BACKEND` = stub/local/remote (default stub), FastAPI `GET /api/health`, pytest and Ruff, root `npm run dev` / `test` / `lint`, backend CI that needs no GPU.
- Edit-timeline contract v1 (F-02): one Pydantic model per op kind, `fold` to timeline state with undo/redo, tracks with normalized boxes, append-only JSONL `OpLog` with `schema_version`, generated JSON schemas and example timelines.
- Project storage (R-2): plain folders under `VIBE_DATA_DIR`, videos stored once by sha256, shared analysis cache (`Storage.cache_path`), per-project timeline and user tracks, atomic writes.
- Video I/O (F-03): `probe`, a frame index with frame↔time mapping (including VFR), `VideoReader`, audio extraction and chunking, a `python -m vibe.video probe` CLI. Tests build their clips with ffmpeg; CI installs it.
- Web UI shell (F-07): React + Vite + TypeScript with upload, chat, player and read-only timeline against a mock API by default (`VITE_API_MODE=http` for the real backend), plus frontend CI.
- Generated API types (F-07): committed OpenAPI spec (`python -m vibe.api`), `npm run gen:api` to TypeScript, CI fails on a stale spec or stale types.
