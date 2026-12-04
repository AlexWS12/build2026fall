# Roadmap

> **Status (2026-11-30):** sprints are weekly, and **demo day is 2026-12-04**. **Sprints 1–4 closed as v0.1.0–v0.4.0**; Sprints 5 and 6 closed as v0.5.0 (tagged late) and v0.6.0 on 2026-11-30; **Sprint 7, the demo sprint (feature freeze), runs 2026-12-01 → 12-03**. See [Sprints](#sprints).

## How this file works
- **Backlog** lists every feature we know of, with an ID. IDs never change or get reused, so handoffs, branches and PRs can refer to them (`F-32`).
- **Sprints** pick features from the backlog and assign each one to a person.
- **Status** in the backlog is updated by whoever works on a feature, in their PR. Only edit the rows you own; that keeps merges clean.
- **New ideas** go to the bottom of the right section with the next free ID, status `idea`.

Priorities: **Must**, **Should**, **Stretch★** (live: top-priority stretch), **Stretch**.
Status: `idea` → `planned` → `in progress` → `done` (or `dropped`, with a reason).

## Backlog

### Foundation (needed before features can be built in parallel)
| ID | Feature | Priority | Depends on | Status | Notes |
|---|---|---|---|---|---|
| F-01 | Repo skeleton: backend package, test runner, stub mode, one-command run | Must | – | done | Layout decided: D-011, ARCHITECTURE "Code layout" |
| F-02 | Edit timeline contract v0 in code: op models, fold, undo, generated schema, example timelines | Must | – | done | ARCHITECTURE "The contract". Unblocks everyone |
| F-03 | Video I/O: probe, decode frames, frame↔time, audio extraction | Must | F-01 | done | |
| F-04 | Renderer: export path (ffmpeg) + per-frame path, shared effect code | Must | F-02, F-03 | done | The per-frame path is required for live later |
| F-05 | Agent/planner: template parser + LLM JSON plan + validation + clarify | Must | F-02 | done | Templates (#15) + planner LLM with a Settings choice and per-project cloud opt-in (#98, D-031), chat history for follow-ups (#105). Clarifies when unsure; Ollama down gets a plain reply (#120) |
| F-06 | Toolbox scaffolding: typed tool schemas, registry, stub implementations, CLI per tool | Must | F-02 | done | |
| F-07 | Web UI shell: upload, chat, player, timeline view, export | Must | F-01 | done | |
| F-08 | Compute setup: `stub`/`local`/`remote` model backends, shareable analysis cache, model download script, per-tier install notes (CPU / small GPU / RTX 5070; CUDA 12.8+ for the 5070) | Must | F-01 | done | ARCHITECTURE "Compute". Optional: model server on the 5070 |
| F-09 | Benchmark harness: test clips + labels + request set + report script | Must | F-02 | done | Harness (#18), licensed Pexels clips and labels (#35, #44). Numbers only from here, hardware stated |
| F-64 | API routes: upload, request, timeline state | Must | F-06 | done | Shared file. Starts from the routes F-07's mock uses |

### Visual edits
| ID | Feature | Priority | Depends on | Status | Notes |
|---|---|---|---|---|---|
| F-10 | Find and track people, faces, plates, named objects (cached per video) | Must | F-03, F-08 | done | Pipeline + cache (#22), Analyse runs vision detectors on stub / local / remote with stitching and head fallback (#44, D-022), analyse on upload (#55), thresholds in Settings (#107). GPU bake-off never run |
| F-11 | Blur / pixelate / black-box targets | Must | F-04, F-10 | done | Mask audit: jonathan, `jonathan/f11-mask-effects`; cached tracks + export tests: christopher, `christopher/f11-track-loading` (merged into #29) |
| F-12 | Time-bounded edits ("first half", "after 0:30") | Must | F-05 | done | `resolve_time` / `resolve_range` (jean/f12-time-bounded-edits) |
| F-13 | Targeting by description ("the person in red", "everyone except me") | Must | F-10 | done | Track picking by description (#33), VLM judge + first numbers (#46), cloud judges behind VIBE_VLM_ALLOW_CLOUD (#82). Unsure fragments: open question (#83) |
| F-14 | Click / draw a box to target, tracked through the clip | Should | F-10 | done | christopher, `christopher/f14-draw-box-target`: Target mode in the player (click an outlined target, or drag a box), CPU box follower (`modules/vision/follow.py`, no model), `POST /api/projects/{id}/targets`, hand-only `mask_targets` tool. Ready for review (#50). Merged in #50. |
| F-15 | Segmentation masks instead of boxes | Should | F-10 | done | luis (spike, #49), finished by alex (`alex/f15-shapes`, #130): SAM 2.1 / stub segmenters, masks cached per video, export and preview hide explicit masks by shape, any doubt = padded box. **Off by default** (`VIBE_SEGMENTER` unset = boxes). D-018 contract question open; SAM 2.1 not re-run on this branch |
| F-16 | Remove a person or object with background fill (video inpainting) | Should | F-15 | in progress | alex (`alex/f16-remove-person`, D-038), first version, classical and CPU only (no model), for a still camera: "remove the man in red", "erase him" (pointed at), "remove the people", "remove everyone except the person in red", with an optional time. New effect `remove` on `add_mask` (contract `schema_version` 4, written only when used; refused in standing rules and in live mode). The export fills the target's region (F-15 shape or padded box) from a background plate (per-pixel median of nearby frames where no track is), cached per video; Telea inpainting where the spot is never seen empty, only with OpenCV (the `vision` extra); covered (strongest blur) and listed in the export's issues wherever it can't, including a moving camera. "Remove the people in the background" is asked about (no notion of the main person yet). Player marks it ("Removed in export"), Remove in the hand-fix effects. Applies at once like a mask (undo takes it back), not an F-44 preview. Tested on synthetic clips only: nothing on real footage, nothing measured. Not done: moving cameras (a learned inpainter, ProPainter / E2FGVI), telling the main person apart |

### Cuts
| ID | Feature | Priority | Depends on | Status | Notes |
|---|---|---|---|---|---|
| F-20 | Cut / keep a time range | Must | F-04 | done | Source→output time mapping in the derived state |
| F-21 | Cut by transcript ("cut where she talks about X") | Should | F-31 | done | Words: paul, `find_speech` (#26). Topics: christopher, `find_topic` + `cut_ranges` / `mute_ranges` (#91 → #95), topic judge follows the Settings planner (#106). Gemma judge quality not measured |
| F-22 | Cut by on-screen content ("cut the part with the dog") | Stretch | F-10 | done | paulallain, `find_on_screen` + `cut_ranges`, always previewed (#88, #90); nickolas: end-to-end test (#92) and described people, sure matches only (#93). Detector labels only |
| F-23 | Cut the silences ("cut the dead air", "cut the pauses longer than 2 seconds") | Stretch | F-03, F-44 | done | alex, merged #111 (+ #117 fix): `find_silences` + `cut_ranges` (D-034, Proposed), from the sound's levels (cached per video), words in the transcript kept; always previewed. A new feature during the freeze: the lead's call |

### Audio
| ID | Feature | Priority | Depends on | Status | Notes |
|---|---|---|---|---|---|
| F-30 | Mute a time range | Must | F-04 | done | eduardo, `eduardo/f30-mute` |
| F-31 | Transcription with word timestamps | Should | F-03 | done | Whisper family. paul, `paul/f31-transcribe`: module (an F-08 `Analysis`, so stub / local / remote), CLI, `POST /api/projects/{id}/transcript` and the Transcript panel |
| F-32 | Who spoke when (diarization) + mute a specific speaker | Should | F-31 | done | jonathan, finished by alex (#108): "mute speaker 2" from chat to export, speaker names in the transcript. Stub fixture works; the local model under-splits real clips; overlapped speech is muted with the speaker |
| F-33 | Background noise reduction | Must | F-03 | done | nickolas: denoise tool (#23), the renderer applies it (#40). Stub reducer; real model quality not measured |
| F-34 | Remove a specific sound ("the fan noise", "the music") | Stretch | F-33 | done | nickolas: phase A `isolate_voice` (#41 → #42, nits #77). Phase B by alex, `alex/f34-main-speaker`: "keep only the main speaker" / "mute everyone except speaker 1" mutes every other speaker from F-32's turns (no new tool), asks on a tie, one speaker or no turns. Stub-tested only; the real model under-splits (F-32) |

### Human in the loop
| ID | Feature | Priority | Depends on | Status | Notes |
|---|---|---|---|---|---|
| F-40 | Agent reports what it did in plain words + raw tool calls | Must | F-05 | done | alex, `alex/demo-wiring-redesign` |
| F-41 | Review queue for low-confidence results | Must | F-02, F-07 | done | paulallain, `paulallain/f41-review-queue`; Knight Hacks "Check" |
| F-42 | Hand fixes: select, change effect, remove, drag/correct box | Must | F-07, F-11 | done | Through the same toolbox. Remove a mask: eduardo, `eduardo/f10b-vision` (#44). Change effect and correct a box: alex, merged #109 (polish #118) (hand-only `set_mask_effect` and `correct_track`, `POST .../masks/effect` and `.../masks/correct`; [handoff](handoffs/archive/v0.7.0/2026-12-04-alex-f42-hand-fixes.md)) |
| F-43 | Undo per request + version history | Must | F-02 | done | alex, `alex/demo-wiring-redesign`: undo/redo done. jonathan, `jonathan/f43-history-list`: history list in the UI, ready for review |
| F-44 | Preview-before-apply for heavy edits (inpainting, cuts) | Should | F-04 | done | pablo, `pablo/f44-preview-before-apply`: cut/keep preview, merged in #43. |

### Live mode (top-priority stretch)
| ID | Feature | Priority | Depends on | Status | Notes |
|---|---|---|---|---|---|
| F-50 | **Live feasibility spike**: per-frame latency of the detector + tracker + identity check on the RTX 5070, 720p/1080p | Stretch★ | F-08 | done | **Do early.** Its result decides whether live moves up. nickolas, `nickolas/f50-live-spike`: 30 fps at 720p on the RTX 5070 with detection every 2–3 frames, merged in #39. |
| F-51 | Standing rules in the contract and renderer (also usable offline) | Stretch★ | F-02, F-04 | done | pablo (#67): rules render in preview and export, audited, add/remove from chat |
| F-52 | Identity enrollment + "only I am visible" (everyone else masked, unsure = masked) | Stretch★ | F-10 | done | eduardo (#84 → #94): enrollment + live "only I am visible", unsure = masked. Face rule checked on a Mac webcam; false-accept rates not measured. Offline: alex (`alex/f52-identity-offline`): "blur everyone except me" / "only I am visible" in the app, through `tracks_not_matching_identity` + `add_mask` with the enrolled `id_me`, unsure = masked; stub-tested only, SFace accuracy offline not measured |
| F-53 | Live pipeline: capture → per-frame analysis → render → delay buffer | Stretch★ | F-50, F-51 | done | paulallain (#69 → #78), macOS webcam fix (#79): `python -m vibe.live`, delay buffer, fail closed. Not run on the RTX 5070 |
| F-54 | Virtual camera output for OBS / streaming apps | Stretch★ | F-53 | done | paulallain (#80): `--sink vcam` to OBS Virtual Camera, black when unsure (D-029). Run on Windows with a webcam |
| F-55 | Set or change rules mid-stream from chat | Stretch★ | F-05, F-53 | done | alex, merged #110: `vibe.live ... --log rules.jsonl --watch` re-reads the file and swaps checked rules in between frames; `python -m vibe.live say "always blur faces"` / "stop blurring faces" / "undo" / "make sure only I am visible, blur everyone else" (with `--identity`) plans with the templates and toolbox and replaces the file in one step (D-033, Proposed). Fail closed: held frames keep the old rules merged with the new, a bad change is refused. The LLM is never on the per-frame path. Stub detector and generated clips only; not run on a webcam or OBS |

### Other stretches
| ID | Feature | Priority | Depends on | Status | Notes |
|---|---|---|---|---|---|
| F-60 | Photos as one-frame videos | Stretch | F-11 | done | Done before at Knight Hacks. jean (#68): JPEG/PNG/WebP → one-frame MP4 on upload and CLI; plays right after upload (#121); cuts of a photo are refused with a reason (#120) |
| F-61 | Captions / subtitles from the transcript | Stretch | F-31 | done | paulallain, `paulallain/f61-captions`: `.srt` / `.vtt` downloads and a CC toggle in the player, following cuts and mutes. Merged in #51. Burn-in (alex, `alex/burn-captions`, in review): optional "Burn in captions" export (`POST .../exports?captions=burn`, off by default, needs a transcript), same cues as the `.srt`, still derived, not an op (D-024). |
| F-62 | Multi-clip projects (join, reorder, add, remove) | Stretch | F-20 | done | eduardo: phase 1 (#102) joins files on upload; phase 2 (#104, D-032) moves, adds and removes clips after edits, with undo; alex: clip moves and removals from chat ("move clip 2 to the start", "swap clips 1 and 3", "remove the second clip"), through the toolbox's `move_clip` / `remove_clip`, which the Clips lane uses too (D-036). Not built: hand-drawn boxes moving with clips |
| F-63 | Background replacement and other generative edits | Stretch | F-15 | in progress | alex (`alex/f63-background`, D-037), first step: "blur the background", "black out the background", "replace the background with green" (any listed colour), "unblur the background", with an optional time; the people stay as they are. New op `set_background` (contract `schema_version` 3, written only when used), tools `change_background` / `restore_background`, planner templates, renderer keeps people by F-15 shape or padded box, player preview with box holes, Background lane. Refused without analysis or a detected person; refused in live mode for now. Not done: generated backgrounds (a beach, an image), live mode, a real-browser check of the preview, anything measured |
| F-65 | **Generated tools**: for a request no tool covers, a model writes a per-frame function that is checked, run apart and previewed (Gemini free tier; Claude as a paid opt-in later) | Stretch | F-04, F-44 | in progress | alex: phase 1 merged (module, sandbox, stub + Gemini, CLI preview; off by default). Phase 2 merged (#116): planner fallback `apply_generated` for whole-frame looks, code kept by hash in `generated/`, a 5 s preview in the app with masks drawn before and after the look, `export(look=)` ready. Phase 3 (`alex/f65-look-op`, D-035): op kind `apply_look` + `TimelineState.looks`, contract `schema_version` 2 (reads 1); the look's preview waits for Apply / Discard (F-44) with its render in the preview bar; Apply writes the op through the toolbox, undo takes it back, the timeline shows a Look lane, export runs it between two passes of the masks and fails clearly if it can't. Still off by default. Next: looks with a time from chat, a Claude backend, real isolation. ARCHITECTURE "Generated tools", D-025, D-035 |
| F-66 | **Point out for the agent**: click or draw a box in the player, then say what to do with it in the chat ("blur this until 0:30") | Should | F-14, F-05 | done | eduardo (#103): click or draw in the player, then say what to do in chat (masks only); asks instead of guessing |

## Notes for whoever plans the sprints
- **There are 10 people and no sub-teams.** Each sprint assigns features (or parts of them) to individuals. Two people on one feature should split it by files, not share them.
- **F-02 (the contract) comes first, or very early.** Until it exists, people can't build against stubs in parallel. A good first sprint gets the foundation (F-01–F-09) far enough that everything else can start against stubs, as Knight Hacks did in its first hour.
- **Schedule F-50 (live feasibility) early**, even though live is a stretch. It's the top-priority stretch, and we need its numbers to know whether it's realistic.
- **Compute (F-08) early.** Most of the team will be on laptops (ARCHITECTURE "Compute"). Assign GPU-heavy work (model evaluation, benchmarks, F-50) to whoever has a GPU or access to the 5070; everyone else builds on stubs and the shared analysis cache. Ask each person what GPU they have when assigning.
- **Every feature should end with an exit check:** a command or demo someone can run to see it work, recorded in the handoff.
- Sprints are one week long, Tuesday → Tuesday, starting 2026-10-20. Each Tuesday closes one sprint and starts the next. The last sprint is cut short to end the day before demo day (see [Schedule](#schedule)).
- **Members claim cards; nobody is assigned.** The planner lists the cards, and each person picks the ones they want (see [Claiming a card](#claiming-a-card)).

## Sprints
### Schedule
Weekly sprints, Tuesday → Tuesday: each Tuesday closes one sprint and starts the next. Each close tags the next minor version (`/b-release`). **Demo day is Friday 2026-12-04.**

| Sprint | Dates | Version at close | Rough focus (tentative, re-plan each week) |
|---|---|---|---|
| 1 | 2026-10-20 → 2026-10-27 | v0.1.0 | Foundation against stubs + settle the open stack questions |
| 2 | 2026-10-27 → 2026-11-03 | v0.2.0 | First end-to-end path: request → plan → toolbox → timeline → render (renderer F-04, planner F-05) |
| 3 | 2026-11-03 → 2026-11-10 | v0.3.0 | Core Must edits (blur, cut, mute, noise reduction) on real models |
| 4 | 2026-11-10 → 2026-11-17 | v0.4.0 | Human in the loop (review queue, hand fixes, undo) + Should features. Decide on live mode, based on the F-50 numbers |
| 5 | 2026-11-17 → 2026-11-24 | v0.5.0 | Stretches (live first) |
| 6 | 2026-11-24 → 2026-12-01 | v0.6.0 | Stretches + hardening. **Short week: Thanksgiving is 2026-11-26** |
| 7 | 2026-12-01 → 2026-12-03 | v0.7.0 | **3-day demo sprint:** feature freeze, bug fixes, demo script and clips, rehearsal |

### Claiming a card
- Each row in a sprint table is a card. An `_open_` owner means nobody has claimed it yet.
- To claim a card, put your name and branch in its row: either in a one-line PR, or in the first PR for that card. Say so in the team chat too, so two people don't start the same card.
- A card can be split between two people, by files rather than by sharing them. Add a row for each part, e.g. `F-07 (chat panel)`.
- **Research cards** end in a decision: a new row in the decisions log in [ARCHITECTURE.md](ARCHITECTURE.md#decisions-log) (proposed to the team before it's accepted), plus a short write-up in your handoff entry. Any number in a write-up comes from a script, with the hardware stated.

### Sprint 1: foundation + stack decisions   (2026-10-20 → 2026-10-27)  · version at close: v0.1.0

**Goal:** by Tuesday 2026-10-27, the open stack questions are decided and logged. Also by Tuesday, the contract v0 exists in code, with a repo skeleton anyone can install with uv and test in stub mode. That way Sprint 2 can build the first end-to-end path in parallel against stubs.

**Sprint lead:** Alex or Eduardo.

**Research (settle open questions)**
| Card | Owner | Branch | Exit check | Status |
|---|---|---|---|---|
| R-1 Planner LLM: **open choice** between any AI provider's hosted model (Anthropic, OpenAI, Google, ...) or an open-weight model run on our own hardware. Shortlist a few, then compare them on a draft request set of ~20 requests (shared with F-09). Also decide which requests the template parser should take | _open_ | | Script output with plan validity, latency and cost per request (or the hardware needed, for open models) for each candidate → decision row | planned |
| R-2 Project storage and analysis cache: one folder per project (`timeline.jsonl` + `cache/` keyed by video hash) vs a database | alex | alex/storage | Decision row, with the folder layout written down for F-02/F-08 | done |
| R-3 Detection, tracking and identity model shortlist for F-10/F-50/F-52, **with licenses** (e.g. RT-DETR, YOLOX, EgoBlur, YOLOE, SAM 2, face embedders). Avoid AGPL unless the team agrees | _open_ | | Shortlist table (model, task, license, weights size, CUDA 12.8 support) → decision row | planned |
| R-4 Data policy and target shape: may frames go to a cloud model, or only text and metadata? Boxes or segmentation masks from the start? | _open_ | | Two decision rows. Both open questions closed in ARCHITECTURE | planned |

**Build (foundation)**
| Card | Owner | Branch | Exit check | Status |
|---|---|---|---|---|
| F-01 Repo skeleton: backend package, uv project (D-010), pytest in stub mode, lint (Ruff), GitHub Actions CI, one-command run | eduardo | eduardo/repo-skeleton | Fresh clone → `uv sync` → tests pass on CI with no GPU | done |
| F-02 Contract v0 in code: op models, fold, undo, generated JSON schema, example timelines. **Highest priority: everyone in Sprint 2 builds on it** | alex | alex/contract-v0 | Example timelines validate. Fold and undo tests pass. `schema_version` set | done |
| F-03 Video I/O: probe, decode frames, frame↔time, audio extraction | eduardo | eduardo/video-io | Tests pass on a tiny clip that ffmpeg generates during the test (no video is committed) | done |
| F-06 Toolbox scaffolding: typed tool schemas, registry, stub tools, CLI per tool (starts from the F-02 draft) | _open_ | | `<tool> --help` lists tools. A stub tool writes a valid op to an example timeline | planned |
| F-07 Web UI shell: React + Vite + TS (D-009) in `frontend/`, with upload, chat, player and timeline view placeholders against a mocked API, and a Vite `/api` proxy to the backend. **Extra:** generate TS types from the backend's OpenAPI spec into `frontend/src/api/generated/`, plus a CI check that fails if they're out of date (D-009) | eduardo | eduardo/web-ui-shell, eduardo/openapi-types (extra) | `npm run dev` shows the shell. Vitest passes. Extra: `npm run gen:api` regenerates the types, and CI fails on a stale type | done |
| F-08 Compute setup: `stub`/`local`/`remote` backend interface, model download script, install notes per tier, **plus the team GPU survey** (who has what, and the 5070's VRAM) | _open_ | | Stub backend replays a cached result in a test. Survey table added to ARCHITECTURE "Compute" | planned |
| F-09 Benchmark harness, first cut: consented test clips + manifest, label format, request set, report script | _open_ | | `report` script runs on the stub backend and prints a table. Clips are listed in the manifest (not committed) | planned |
| F-50 Live feasibility spike: per-frame latency of detector + tracker + identity check at 720p/1080p, **on the RTX 5070** (needs whoever has it, or remote access) | _open_ | | Script output with fps and latency per stage, hardware stated. Uses R-3 candidates | planned |

**Risks / dependencies:**
- F-02 gates F-06 and all of Sprint 2. If it isn't merged by midweek, F-06 builds on the draft branch.
- F-01 builds on the proposed Sprint 1 stack (see the stack-sprint1 handoff). The team is close to settling it, and any change gets logged as a decision row.
- R-1 needs the request set that F-09 drafts. R-1 can write its own draft set first, and F-09 adopts it.
- F-50 can only run on the RTX 5070. If nobody with access claims it, it slips to Sprint 2, which still leaves time for the Sprint 4 live decision.
- Shared files (contract, dependency files, CI): post in the team chat before merging (HANDOFF.md, "Shared files").
- F-04 (renderer) and F-05 (planner) are left for Sprint 2 on purpose: they depend on F-02 and R-1. Anyone who finishes early can draft them against the contract.

**Closed (v0.1.0, 2026-10-28):** shipped F-01 repo skeleton, F-02 contract v1, F-03 video I/O, F-07 web UI shell (plus generated API types) and R-2 storage (D-014 still Proposed). Moved to Sprint 2: R-1, R-3, R-4, F-06, F-08, F-09, F-50 (F-50 still needs the RTX 5070).

### Sprint 2: first end-to-end path   (2026-10-27 → 2026-11-03)  · version at close: v0.2.0

**Goal:** by Tuesday 2026-11-03, a request typed in the UI goes through the planner and the toolbox, lands as ops in the edit timeline, and comes out as a render. Stub models are fine.

**Sprint lead:** Alex.

**Order:** first F-06 and F-64 (everything else plugs into them); then F-04, F-05 and R-1; alongside, F-08, R-3 → F-50 and R-4; F-09 can slip.

**Research (carried over from Sprint 1)**
| Card | Owner | Branch | Exit check | Status |
|---|---|---|---|---|
| R-1 Planner LLM: any hosted provider or an open-weight model, compared on the ~20-request set (shared with F-09). Also which requests the template parser takes | paul | | Script output with plan validity, latency and cost per request (or hardware needed) → decision row; planner candidates updated in README and ARCHITECTURE | in progress |
| R-3 Detection, tracking and identity model shortlist for F-10/F-50/F-52, **with licenses**. Avoid AGPL unless the team agrees | jonathan | jonathan/r3-model-shortlist | Shortlist table (model, task, license, weights size, CUDA 12.8 support) → decision row | in progress |
| R-4 Data policy and target shape: may frames go to a cloud model? Boxes or masks from the start? | nickolas | nickolas/data-policy | Two decision rows. Both open questions closed in ARCHITECTURE | in progress |

**Build**
| Card | Owner | Branch | Exit check | Status |
|---|---|---|---|---|
| F-06 Toolbox scaffolding: typed tool schemas, registry, stub tools, CLI per tool. **Priority: first.** Shared file (tool names and arguments) | pablo | pablo/f06-toolbox | `<tool> --help` lists tools. A stub tool writes a valid op to an example timeline | in progress |
| F-64 API routes: `POST /api/projects`, `POST /api/projects/{id}/requests`, `GET /api/projects/{id}/state`, one request at a time per project. **Priority: first.** Shared file (API routes) | jonathan | jonathan/f64-api-routes | With `VITE_API_MODE=http` the UI uploads, sends a request and shows the real timeline. Route tests pass in stub mode. OpenAPI spec and UI types regenerated | in progress |
| F-04 Renderer: export path (ffmpeg) + per-frame path sharing the effect code; nothing on the per-frame path calls the network. Can be split export / per-frame | paulallain | paulallain/f04-renderer | A test renders a generated clip with a blur, a cut and a mute from an example timeline and checks the output. No GPU | done |
| F-05 Planner: template parser + plan validation + clarify reply; the LLM plan plugs in after R-1 | pablo | pablo/f05-planner-v2 | Plain requests → valid tool calls (or clarify) with no network and no GPU | in progress |
| F-08 Compute setup: `stub`/`local`/`remote` backend interface, model download script, install notes per tier, **plus the team GPU survey**. Cache via `Storage.cache_path()` | eduardo | eduardo/compute-setup | Stub backend replays a cached result in a test. Survey table added to ARCHITECTURE "Compute" | in review |
| F-09 Benchmark harness, first cut: consented clips + manifest, label format, request set, report script. Can slip | jean | jean/benchmark-harness | `report` runs on the stub backend and prints a table. Clips listed in the manifest, not committed | in progress |
| F-50 Live feasibility spike on the **RTX 5070**: per-frame latency of detector + tracker + identity check at 720p/1080p, with R-3 candidates | _open_ | | Script output with fps and latency per stage, hardware stated | planned |

**Risks / dependencies:**
- F-06 and F-64 gate the end-to-end path. Until F-06 lands, F-05 and F-64 build against a stub registry.
- F-50 needs the RTX 5070 (or remote access) and R-3's shortlist. Its numbers decide live mode in Sprint 4.
- R-1 and F-09 share the request set; F-05 uses it too.
- Shared files (tool names, API routes, OpenAPI spec): post in the team chat before merging.

**Closed (v0.2.0, tagged 2026-11-17 at `b5e3c66`):** shipped F-06 toolbox, F-64 API routes, F-05 template planner, F-04 renderer, R-3 shortlist (D-015 Proposed), R-4 data policy (D-017, D-018), the R-1 research doc and the F-09 harness (no clips yet). Moved to Sprint 3: F-08. Still open: the R-1 comparison and the LLM planner (`paul/r1-planner-llm`, no PR), and F-50.

### Sprint 3: first real edits   (2026-11-03 → 2026-11-10)  · version at close: v0.3.0

**Goal:** by Tuesday 2026-11-10, the end-to-end path does real edits: find and track people, faces and plates and blur them; cut or keep a time range; mute a time range; reduce background noise; and resolve time phrases like "first half" or "after 0:30" in the planner.

**Sprint lead:** Alex. (This plan was kept on Trello and is written here at close.)

| Card | Owner | Branch | Exit check | Status |
|---|---|---|---|---|
| F-08 Compute setup + GPU survey (carried over) | eduardo | eduardo/compute-setup | Stub backend replays a cached result; survey table in ARCHITECTURE | done (#24) |
| F-10 Find and track people, faces, plates | luis | luis/f10-detect-track | Pipeline, stub, cache and detector adapters; real adapters smoke-tested | done (#22); bake-off moves to Sprint 4 |
| F-11 Blur / pixelate / black-box targets | jonathan, christopher | jonathan/f11-mask-effects, christopher/f11-track-loading | Export with cached F-10 tracks; mask audit | in review (#29) |
| F-12 Time-bounded edits | jean | jean/f12-time-bounded-edits | Resolver + planner wiring + tests | in review (#30) |
| F-20 Cut / keep a time range | pablo | pablo/f20-cut-range | `keep_range` tool, keep template, cut/keep export tests | in review (#27) |
| F-30 Mute a time range | eduardo | eduardo/f30-mute | Edge fades, `unmute`, `mutes_at` | done (#25) |
| F-31 Transcription (+ F-21 `find_speech`, plan only) | paul | paul/f31-transcribe | Transcript route and panel | in review (#26) |
| F-33 Background noise reduction | nickolas | nickolas/f33-denoise | Denoise module (stub) | done; the renderer doesn't apply audio filters yet → F-33b |
| F-50 Live feasibility spike | _open_ | | | not started → Sprint 4 |

**Closed (v0.3.0, tagged 2026-11-17 at `751159b`):** F-08, F-10 (pipeline), F-30 and F-33 (module) merged. F-64 and F-04 (listed under Sprint 2) also merged this week, so they're in v0.3.0. F-11, F-12, F-20 and F-31 merge at the start of Sprint 4. Gaps found at close: there's no plan executor (requests reply `not_applied`), no export route in the API, and the renderer refuses audio filters.

### Sprint 4: the app really edits + human in the loop   (2026-11-10 → 2026-11-17)  · version at close: v0.4.0

**Goal:** by Tuesday 2026-11-17, a request typed in the UI is applied to the timeline and can be exported as a video, for blur, cut, mute and denoise with time phrases. The user sees what the agent did, can undo it per request, and can review low-confidence targets. The F-50 numbers decide on live mode at close.

**Sprint lead:** Eduardo.

**Order:** first, merge the open PRs (#26, #27, #29, #30), then the plan executor and the export route (everything user-facing depends on them). Then F-40, F-43, F-41, F-42. Alongside: R-1b, F-09b → F-10b, F-33b, F-13 and F-50.

**Carried over**
| Card | Owner | Branch | Exit check | Status |
|---|---|---|---|---|
| F-11, F-12, F-20, F-31: review and merge | (same owners) | (PR branches) | Merged, `main` green | done (#26, #27, #29, #30) |
| R-1b Run the planner LLM comparison, add the decision row, pass `LlmPlanner` to `plan_request`; flag LLM-invented cut ranges | paul? | paul/r1-planner-llm | Script output → decision row; a non-template request gets a valid plan | planned |
| F-50 Live feasibility spike on the RTX 5070 (also: blur at reduced resolution, since the renderer's blur is ~311 ms per quarter-1080p frame per the F-04 handoff) | alex, nickolas | nickolas/f50-live-spike | fps and latency per stage, hardware stated → live go/no-go | ready for review |

**Build**
| Card | Owner | Branch | Exit check | Status |
|---|---|---|---|---|
| Plan executor: run the plan through `call_tool`, resolve `$ref`s, dry-run on an `OpLog` copy, reply `applied`. **Priority: first** | alex | alex/demo-wiring-redesign | In the UI (`VITE_API_MODE=http`), "mute the first 5 seconds" is applied and shows in the timeline | done (#32) |
| Export route + source-video route + Export button in the UI. Shared file (API routes) | alex | alex/demo-wiring-redesign | Upload → request → Export → the MP4 has the edit; route test in stub mode | done (#32) |
| F-33b Renderer applies `audio_filters` (denoise) + pick the local/remote model | nickolas | nickolas/f33b-render-audio-filters | A test exports a clip with a denoise span, no GPU | in progress (renderer part); the model pick is a follow-up |
| F-09b Consented clips + labels in `clips.json` / `labels/` | eduardo | eduardo/f09b-pexels-clips | `benchmark report` scores an F-10 run against real labels | in progress (#35: 9 clips, 5 labelled) |
| F-10b (wiring) Vision as an F-08 analysis: the Analyse button runs `VIBE_VISION_DETECTORS` through stub / local / remote, YuNet weights by name (`@yunet`), `vision` extra | eduardo | eduardo/f10b-vision | Upload → Analyse → "blur faces" applied with real tracks (`VIBE_BACKEND=local`); stub tests pass with no GPU | in review (#44) |
| F-10b (bake-off) `benchmark offline`: detector sets × strides, timed and cached for `report` → decision row | eduardo | eduardo/f10b-vision | Report tables with hardware stated → decision row (Proposed) | in review (#44): CPU numbers only (Apple M2, 8 GB); D-022 Proposed. GPU bake-off still to do |
| F-10b (hardening) Stitch track fragments; head boxes for faces the face detector missed (fail closed) | eduardo | eduardo/f10b-vision | Fewer tracks per labelled target in `benchmark offline`, exposure not worse in `report` | in review (#44) |
| F-09b (face labels) `label-frames` / `import-labels` helper, then face boxes on the clips that show faces | eduardo | eduardo/f10b-vision | `report` scores face tracks on the labelled clips | in review (#44): 3 clips labelled (trio-street-outfits, trio-sidewalk-totes, crowd-orange) |
| F-13 Targeting by description ("the person in red", "everyone except me") | luis | luis/f13-targeting-by-description | A request picks the right tracks on a labeled clip; unsure = masked | first cut done (#33); VLM judge (D-020) → Sprint 5 |
| F-40 Agent reports what it did in plain words + raw tool calls | alex | alex/demo-wiring-redesign | The chat shows a plain summary and the tool calls for each applied request | done (#32) |
| F-41 Review queue for low-confidence results (uses `RenderResult.issues` and the mask audit) | paulallain | paulallain/f41-review-queue | Low-confidence stretches show in a queue; confirming or fixing one writes an op | done (#36) |
| F-42 (remove a mask) Click a mask in the player and remove it: hand-only `remove_mask` tool, `POST .../masks/remove` | eduardo | eduardo/f10b-vision | A hand fix from the UI is an op in the timeline and can be undone | in review (#44) |
| F-42 (change effect, correct a box) The rest of the hand fixes, through the same toolbox | _open_ | | A hand fix from the UI is an op in the timeline and can be undone | planned |
| F-43 Undo per request + version history in the UI | alex, jonathan | alex/demo-wiring-redesign, jonathan/f43-history-list | Undo removes one whole request; history lists the requests | done (#32, #37) |

**Risks / dependencies:**
- The executor and the export route gate F-40–F-43 and the demo path. If they aren't merged by midweek, the HITL cards build against the CLI.
- F-10b and F-50 need F-09b clips; F-50 needs a 5070 (Alex or Nickolas).
- R-1b has no budget: free options only (open models run locally, e.g. Ollama or LM Studio, or a provider's free tier if its limits are enough).
- Shared files: API routes (executor, export), dependency groups (R-1b, F-10b). Post in the team chat before merging.
- Team decisions pending: D-006, D-012 and D-015 are still Proposed, and the license posture (R-3) is open.

**Closed (v0.4.0, 2026-11-17):** shipped the plan executor, the export route and the other new routes, F-40 plain-words replies, F-41 review queue, F-43 undo/redo and history list (#32, #36, #37), and the carried-over F-11, F-12, F-20 and F-31 (+ F-21 `find_speech`). F-13 first cut merged (#33) with the colour stub; D-020 proposes the VLM. F-09b has 9 clips, 5 labelled (#35). Moved to Sprint 5: the F-13 VLM judge, the rest of F-09b, F-10b, F-33b, F-42, R-1b and F-50. The F-50 live go/no-go didn't happen (no numbers yet).

### Sprint 5: real vision and audio in the app   (2026-11-17 → 2026-11-24)  · version at close: v0.5.0 (tagged late)

Recorded after the fact (2026-11-30) from merged PRs and handoffs; the sprint wasn't planned in this file at the time.

**Goal:** the carry-overs from Sprint 4: real detectors behind Analyse (F-10b), the F-13 VLM judge, the renderer's audio filters (F-33b), F-42, R-1b and the F-50 live numbers.

**Sprint lead:** Alex.

| Card | Owner | Branch | Exit check | Status |
|---|---|---|---|---|
| F-33b Renderer applies denoise | nickolas | nickolas/f33b-render-audio-filters | Export is denoised where the op says | done (#40) |
| F-34 isolate_voice (phase A) | nickolas | nickolas/f34-isolate-voice | Voices kept, taps/clicks/fans turned down (stub) | merged into the F-33b branch (#41); reached main in Sprint 6 (#42) |
| F-10b Analyse runs vision detectors, D-022 default | eduardo | eduardo/f10b-vision | Analyse runs on stub/local/remote | carried → merged in Sprint 6 (#44) |
| F-13 VLM description judge + measurement | luis | luis/f13-vlm-judge | First measured numbers | carried → merged in Sprint 6 (#46) |
| F-50 Live feasibility spike (RTX 5070) | nickolas | nickolas/f50-live-spike | fps and latency per stage, hardware stated | carried → merged in Sprint 6 (#39) |
| R-1b Free planner LLM options | paul | paul/r1b-research | Results write-up | carried → merged in Sprint 6 (#45) |
| F-42 Hand fixes (remove a mask) | eduardo | eduardo/f10b-vision | Remove a mask in the player, undoable | carried → merged in Sprint 6 (#44) |

**Closed (v0.5.0, 2026-11-24; tagged late on 2026-11-30 at #40):** shipped F-33b render denoise (#40). F-34 and everything else above moved to Sprint 6.

### Sprint 6: everything into the app before the freeze   (2026-11-24 → 2026-12-01)  · version at close: v0.6.0

Recorded on 2026-11-30 from merged PRs and handoffs.

**Goal:** land the Sprint 5 carry-overs and the remaining Should/Stretch features before the 2026-12-01 feature freeze.

**Sprint lead:** Alex.

| Card | Owner | Branch | Exit check | Status |
|---|---|---|---|---|
| F-50 Live feasibility spike | nickolas | nickolas/f50-live-spike | fps per stage on the 5070 | done (#39) |
| F-34 isolate_voice onto main | nickolas (merged by eduardo) | nickolas/f33b-render-audio-filters | | done (#42) |
| F-13 VLM judge + measurement script | luis | luis/f13-vlm-judge | First measured numbers | done (#46); truth file still a draft |
| F-20/F-42 Trim handles, draggable playhead | luis | luis/timeline-trim-handles | Trim from the timeline, undoable | done (#48) |
| F-10b Analyse runs vision detectors; F-42 remove a mask; F-09b labels | eduardo | eduardo/f10b-vision | Analyse on stub/local/remote; remove a mask | done (#44) |
| R-1b Free planner LLM options (D-023) | paul | paul/r1b-research | Results write-up | done (#45) |
| F-44 Preview-before-apply (cut/keep) | pablo | pablo/f44-preview-before-apply | Cut shown before it's written | done (#43) |
| F-61 Captions (.srt/.vtt, CC) | paulallain | paulallain/f61-captions | Downloads + CC follow cuts and mutes | done (#51) |
| F-14 Click / draw a box to target | christopher | christopher/f14-draw-box-target | Drawn box followed and masked, undoable | done (#50); follow-up: user tracks must mask the whole clip (review on #50) |
| F-10 Analyse on upload, ByteTrack one-frame copies fix | luis | luis/f10-analysis-on-upload | Analysis starts after upload | done (#47 via #55) |
| Demo dry run, Windows fixes, demo-path bug fixes | alex | alex/demo-dry-run, alex/windows-fixes, alex/demo-fixes | Runbook + ranked bugs; bugs 1, 2, 5 fixed | done (#52, #53, #54) |
| F-15 Segmentation masks (spike) | luis, alex | luis/f15-shapes, alex/f15-shapes | Explicit masks hidden by shape when `VIBE_SEGMENTER` is set | done later (#130): finished by alex on `alex/f15-shapes` (main merged in, multi-clip fix, box fallback), off by default |
| F-32 Diarization + mute a speaker | jonathan, alex | jonathan/f32-diarization, alex/f32-diarization | "mute speaker 2" end to end | done later (#108) |
| F-21 Cut by transcript (topics) | christopher | chris/f21-cut-transcript | | done later (#95) |
| F-53 Live pipeline | paulallain | paulallain/f53-live-pipeline | `python -m vibe.live` masks a clip played as a camera, no GPU | done later (#78) |
| F-60 Photos as one-frame videos | jean | jean/f60-photos-as-one-frame-videos | | done later (#68) |

**Risks / dependencies:** the freeze starts 2026-12-01; anything not merged by then waits until after the demo unless it fixes a demo bug. On `local`, analysis on upload locks the UI until it finishes (#55 review): analyse the demo clip ahead of time.

**Closed (v0.6.0, 2026-11-30, a day early for the freeze):** shipped F-50 (#39), F-34 (#42), F-13 VLM judge (#46), trim handles (#48), F-10b + F-42 remove a mask (#44), R-1b / D-023 (#45), F-44 (#43), F-61 (#51), F-14 (#50), F-10 analysis on upload (#55), F-65 phase 1 (#60), and the demo dry run with 9 of its 12 bugs fixed (#52–#54, #57–#59). Moved on: F-15 (draft #49), F-32, F-21, F-53, F-60 to after the demo; dry-run bugs 3, 4 and 6 and the F-14 privacy follow-up to Sprint 7.

### Sprint 7: demo   (2026-12-01 → 2026-12-03)  · version at close: v0.7.0

**Goal:** a rehearsed, reliable demo on Friday 2026-12-04. **Feature freeze:** bug fixes only.

**Sprint lead:** Alex.

| Card | Owner | Branch | Exit check | Status |
|---|---|---|---|---|
| Demo bugs 3, 4, 6–11 from [the dry run](handoffs/archive/v0.7.0/2026-11-30-alex-demo-dry-run.md) | _open_ | | Each bug's repro no longer reproduces | done: fixed or documented as known over dry runs 2–5 (handoffs/archive/v0.7.0/2026-12-04-alex-demo-dry-run-5.md) |
| F-14 follow-up: hand-drawn user tracks mask the whole clip (privacy fails closed) | christopher | | Undo + redraw keeps the whole clip masked | done (2ddb085) |
| Demo clip, cache filled the evening before, machine and window size (1920×1080) | _open_ | | Runbook steps all pass on the demo machine | done: dry run 5's runbook passed in stub mode at 1366×768; `demo-stable` is the fallback |
| F-34 review nits from #41: sound words no longer get the noise question; filters over one time phrase merge | nickolas | nickolas/f34-review-nits | "mute the typing", "blur the ceiling fan" get the right question; tests in `tests/agent` | done (#77) |
| Rehearsal: two full run-throughs with the runbook | everyone | | Timed run-through with no surprises | done: dry runs 3–5 (alex) |
| F-43 follow-up: undo / redo N or all, from chat ("undo the last 3 edits", "undo everything"); backend and chat only. A feature during the freeze, approved by eduardo as sprint lead (2026-12-02) | eduardo | eduardo/f43-undo-many | `undo` / `redo` take `count`; the chat phrasings plan it; tests in `tests/toolbox`, `tests/agent`, `tests/test_api_projects.py` | done (#96) |
| Planner LLM + Settings page (D-031, supersedes D-023): R-1b's adapters from `paul/r1b-planner-llm` and the Settings page from #86, on today's main; cloud models need the project's opt-in (D-017). Takes over both, which had stalled. A feature during the freeze, decided by eduardo (2026-12-02) | eduardo | eduardo/planner-llm-settings | A request no template reads is planned by the model chosen in Settings; a cloud model is refused without the project's opt-in; tests in `tests/test_settings.py`, `tests/test_api_settings.py`, `tests/agent`, `SettingsDialog.test.tsx` | done (#98, #100, #105) |
| F-10 follow-up: vision thresholds in Settings (YuNet box size and threshold, tracker thresholds), a confirmation that analysis runs again, "Analyse again" when a video's tracks are out of date. A feature during the freeze: needs the sprint lead's go-ahead | eduardo | eduardo/vision-settings | A changed threshold asks first, then marks analysed videos outdated until analysed again; defaults keep today's cache keys; tests in `tests/test_settings.py`, `tests/test_api_settings.py`, `tests/test_api_projects.py`, `SettingsDialog.test.tsx`, `App.test.tsx` | done (#107) |
| Topic judge follows the planner chosen in Settings (D-031): "mute where she talks about X" asks Claude (or any Settings model) in a project that allowed cloud models, instead of needing `gemma4:e4b` on Ollama. A feature during the freeze, decided by eduardo (2026-12-02) | eduardo | eduardo/topic-judge-settings | With Claude chosen and the opt-in on, a topic request works with no Ollama model; without the opt-in nothing leaves the machine; tests in `tests/test_settings.py`, `tests/modules/test_topics.py` | done (#106) |
| F-42 rest of the hand fixes: change a selected mask's effect, move its box on one frame. A feature during the freeze, done in the demo-day pass alex asked for as sprint lead (2026-12-04) | alex | claude/f42-change-effect-correct-box-2b0e74 | Select a mask: Blur / Pixelate / Black box and Move box work, undo takes each back, both wait while a preview waits, the bar fits at 1366×768 and 1024×768 | done (#109) |

**Closed (v0.7.0, 2026-12-04, demo day):** five dry runs, the last with no blockers (`demo-stable` = 993726a). Shipped everything that had stalled in review: F-51 (#67), F-60 (#68), F-53 / F-54 / F-55 (#78, #80, #110), F-52 (#94), F-22 (#88–#93), F-21 topics (#95), F-43 undo many (#96), planner LLM + Settings (#98), F-62 multi-clip phases 1–2 (#102, #104) and clip changes from chat (#132), F-66 (#103), F-10 vision settings (#107), F-32 (#108), F-42 hand fixes (#109), F-23 cut the silences (#111), burned-in captions (#114), F-65 phases 2–3 (#116, #131; schema_version 2), F-34 phase B (#129), F-15 shapes (#130). Not done: anything measured on real clips or the RTX 5070 (the benchmark clips are on the team drive). Later the same day, in v0.8.0: offline identity (F-52, #133), background edits (F-63, #134), remove a person with background fill (F-16, #137), and a sixth dry run (#136). This was the last sprint: the project ends with the demo.

### Sprint template
Copy this for each new sprint, above this template, so the newest sprint is last.

```markdown
### Sprint N: <goal in a few words>   (YYYY-MM-DD → YYYY-MM-DD)  · version at close: v0.N.0

**Goal:** one or two sentences on what's true at the end of this sprint.

**Sprint lead:** <name>

| Card | Owner | Branch | Exit check | Status |
|---|---|---|---|---|
| F-xx (part) or R-x <question> | _open_ or <name> | <name>/<topic> | <how anyone can see it works> | planned |

**Risks / dependencies:** ...
**Closed:** (filled in at sprint close: what shipped, what moved to the next sprint)
```
