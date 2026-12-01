# Architecture

> **Status: tentative (2026-10-23).** This is the shape we intend to build. The layers and the rules in **bold** are agreed; the models, libraries and the exact contract fields are not. When something gets decided, add it to the [decisions log](#decisions-log) and update the section it affects. Don't treat a candidate as a decision.

## The layers

```
 ┌──────────────────────────────────────────────────────────────────────┐
 │ Input: chat request · click / drawn box · standing live rule         │
 └───────────────┬──────────────────────────────────────────────────────┘
                 ▼
 ┌──────────────────────────────────────────────────────────────────────┐
 │ Agent / planner: request → plan (JSON) of tool calls                 │
 │   template parser for plain requests; one LLM call for the rest      │
 └───────────────┬──────────────────────────────────────────────────────┘
                 ▼
 ┌──────────────────────────────────────────────────────────────────────┐
 │ Toolbox: fixed, typed, deterministic tools                           │──► AI modules
 │   find_*, check_*, resolve_time, add_mask, cut_range, mute, ...      │    vision · audio · generative
 └───────────────┬──────────────────────────────────────────────────────┘    (results cached per video)
                 ▼
 ┌──────────────────────────────────────────────────────────────────────┐
 │ Edit timeline (THE CONTRACT): op log ──fold──► derived state         │◄── human in the loop:
 └───────────────┬──────────────────────────────────────────────────────┘    preview, review, fix, undo
                 ▼
 ┌──────────────────────────────────────────────────────────────────────┐
 │ Renderer (deterministic): whole file → export · frame by frame → live│
 └──────────────────────────────────────────────────────────────────────┘
```

### 1. Input
A chat message, a UI action (click a target, draw a box, drag a box), or a **standing rule** ("from now on, blur anyone who isn't me"). Every input gets a `request_id`, so all the ops it causes can be undone together.

### 2. Agent / planner
- **It turns a request into a plan and never touches pixels or audio.** Its only power is calling toolbox tools.
- **Plain requests skip the LLM.** A template parser handles requests like "blur all faces" or "cut 0:10 to 0:20" instantly, at no cost.
- **Harder requests get one LLM call that writes the whole plan as JSON**, and plain code executes it. At Knight Hacks, letting the LLM call tools one step at a time took over 2 minutes per request; one plan took 2-7 s.
- **An invalid plan is retried once with the error, then the agent asks the user to clarify.** It never guesses silently.
- **Plan format** (D-016, proposed): a list of `{step_id, tool, args}` calls, where an argument `{"$ref": "s1"}` uses an earlier step's result. Code: [`backend/src/vibe/agent/`](../backend/src/vibe/agent/).
- Hybrid inference: the LLM may be a cloud model (D-023: local Gemma 4 E4B by default, Gemini's free tier opt-in). It receives the request, video metadata, and the summaries the tools return (ids, labels, times, counts), **not footage by default**.
- **It never sees pixels or audio** (D-017, proposed): questions about what's on screen go to a VLM on a team machine, which answers per track.
- Which LLM: D-023 (Accepted). Open: how conversation history ("now do the same for him") is passed.

### 3. Toolbox
> Code: [`backend/src/vibe/toolbox/`](../backend/src/vibe/toolbox/) (F-06). Tool names and arguments are a shared file: [`registry.py`](../backend/src/vibe/toolbox/registry.py) and [`tools.py`](../backend/src/vibe/toolbox/tools.py).

- **The tools are fixed, typed and deterministic.** Arguments are validated against a schema, so a malformed call fails loudly. Tools return compact JSON, never images.
- **Two kinds of tool:**
  - **query tools** look at the video and return candidates, e.g. `find_objects("person")`, `check_attribute(ids, "wearing red?")`, `find_speech("weather")`, `find_speakers()`, `resolve_time("first half")`;
  - **edit tools** write ops to the timeline, e.g. `add_mask`, `remove_mask`, `cut_range`, `mute`, `denoise`, `remove_object`, `add_rule`, `undo`.
  - **Standing rules (F-51):** `add_rule(category, effect, time_range?)` writes a rule that masks every detection of a label on every frame; it takes no identities until enrollment exists (F-52), and it's refused on a video that wasn't analysed or for a label no detector found (the renderer refuses the same). `remove_rule(category)` removes every rule for a label in one request. The planner plans them only for explicit phrasings ("always blur every face", "blur everyone from now on", "… whenever they appear", "stop blurring faces"); plain "blur faces" stays `add_mask`. Offline, "from now on" means the whole clip. "Everyone except me" gets a reply that it needs enrollment.
- **Hand edits from the UI go through the same tools**, so they land in the same op log and undo works the same way.
- **`HAND_TOOLS` / `UI_TOOLS` (F-41):** tools only a person can call live in their own registry, `HAND_TOOLS` (first one: `confirm_mask`), and `UI_TOOLS` is `TOOLS` plus `HAND_TOOLS`. They take literal track ids from the screen, so the planner never sees them and can't invent ids; the UI routes run with `UI_TOOLS`.
- **Analysis runs once per video and is cached** (tracks, transcripts, speaker turns), so repeat requests are cheap.
- Every tool has a CLI and a stub implementation, so it can be tested without a GPU.
- **Built so far (F-06):** `find_objects` (stub: filters the tracks it's given; with no analysis at all it fails instead of finding nothing), `resolve_time` (real: arithmetic on the video duration), `add_mask`, `cut_range` and `mute`. F-33 adds `denoise` (writes `add_audio_filter` with `filter: "denoise"`, an optional `time_range` and `strength`). F-34 adds `isolate_voice` (the same, with `filter: "isolate_voice"`). F-30 adds `unmute` (writes `unmute`: lifts all or part of a mute for the same `speaker`, which undo can't do for part of a request; it refuses when nothing for that speaker is muted in the range, and its result lists `still_muted` speakers so the agent doesn't claim all the sound is back). F-20 adds `keep_range` ("keep only X": writes `cut` for `[0, start)` then `[end, end of video)` in one batch, with no new op; it needs the video duration and refuses a range past the end instead of clamping, except that an end up to `END_TOLERANCE_S` (0.1 s, about a frame) past the end means "to the end", since a 59.97 s clip shows as 1:00 (an end before the video's end is always kept exactly); it also refuses a keep that earlier cuts would leave empty). The planner's templates use `find_objects`, `resolve_time`, `find_speech`, `add_mask`, `cut_range`, `keep_range`, `mute`, `unmute`, `denoise` and `isolate_voice`. A list of unwanted sounds ("remove the finger tapping and the computer fans") plans `denoise` when every sound in it is steady (noise, hiss, hum, buzz, computer fans) and `isolate_voice` when any is short (taps, clicks, typing, knocks, thumps); so do "keep only the voices" and "clean up the audio". A request that asks for both over the same range ("remove the noise and keep the voices") plans one `isolate_voice`. A bare "fan" or "sound" is asked about (the object on screen? mute?). The other tools above get added when a feature needs them.
- **`find_speech` (F-21 / F-31):** finds when a word or phrase is said, from `ToolContext.transcript`, and returns its `time_range` padded by 0.15 s (not measured yet), so `mute` / `cut_range` can `$ref` it. Matching ignores case, accents and punctuation. Said more than once, not said, or no transcript is a `ToolError` (the user is asked, never guessed for). The planner's templates send "mute / cut where he says X" and "mute the word X" to it; topics ("where she talks about X") are left to the LLM.
- **`find_on_screen` + `cut_ranges` (F-22, D-030):** "cut every part with the dog" plans `find_on_screen(label)` then `cut_ranges` on its `$ref` (a new `Returns` kind, `time_ranges`). `find_on_screen` reads the analysis tracks: detector tracks with that label only (hand-drawn boxes don't count), sure keyframes only (an `uncertain` box never causes a cut), stretches split at gaps over 1 s, merged across tracks, shorter than 0.5 s dropped, padded 0.25 s and rounded out to the 0.25 s grid, all in source time (not measured; `shortcut:` constants). Labels: the 80 COCO names plus `face` and `license_plate`; an unknown label, no analysis, or nothing seen is refused with a plain reason, never a guessed cut. `cut_ranges` writes one `Cut` per range in one request (undo takes them all back), refuses removing the whole video, and is a heavy tool, so the request always gets an F-44 preview first. Templates map plurals and a few synonyms; words for one individual ("the man") and descriptions ("the dog in red") aren't covered and are asked about.
- **One entry point:** `call_tool(name, args, ctx)` validates the arguments and runs the tool. `ToolContext` carries the `request_id`, the `source`, the timeline to write to (an `OpLog` in memory or a storage `Project` on disk), the duration, the tracks and the transcript. Anything that can't be done raises `ToolError` and writes nothing: edit tools write through `OpSink.append_many`, so a tool that writes several ops (`keep_range`) lands them all or none.
- **CLI:** `uv run python -m vibe.toolbox --help` lists the tools; `... <tool> --help` lists its arguments; `... <tool> --project <id> --args '{...}'` (or `--log timeline.jsonl`) runs one. It only appends to a timeline, never rewrites it.

### 4. AI modules
These are wrapped by the query tools and swappable behind them.
- **Vision:** detection (open vocabulary), segmentation, tracking, visual questions (VLM), identity (face/person embeddings).
- **Audio:** transcription with word timestamps, diarization (who spoke when), speaker separation, noise suppression.
  - **Noise suppression (F-33):** `vibe.modules.denoise.denoise(samples, rate, strength)`. The `stub` backend is a numpy spectral gate (no model; it learns steady noise from the clip's quieter frames). `local` / `remote` raise until a model is chosen (candidates in the README). Takes floating-point audio only and computes in its precision. The live path `denoise_chunk(chunk, state, strength)` with a `DenoiseState` (running noise estimate and overlap tail) has its signature fixed but raises `DenoiseError` on every backend until the streaming model lands.
    - **Two streaming passes (F-33b),** so the renderer never holds a whole clip: `learn_noise` reads the audio once in chunks and keeps one `NoiseProfile` per 10 s window (per channel and frequency bin, capped at 6 dB over the whole clip's, so a window that's all speech can't learn speech as noise). `NoiseGate` then applies the gate a chunk at a time, carrying its overlap-add state, so any chunk size gives the same samples as the whole clip; each frame uses the profile at its time, blended between the two nearest windows. `denoise()` is the same two passes on one chunk. The profile depends only on the source, so `cached_noise_profile` caches it per video (kind `noise_profile`) and computes it on a miss on every backend, `stub` included: it's numpy, not a model.
  - **Voice isolation (F-34, phase A):** `vibe.modules.isolate_voice.isolate_voice(samples, rate, strength)` keeps the voices and turns down everything else, steady or not ("remove the tapping and the fans"). The `stub` backend multiplies three gains per STFT bin: F-33's noise gate (`gate_gain`, same `NoiseProfile` and cache), a click gate (median filtering as in harmonic/percussive separation: a bin whose median across 400 Hz is over 2x its median across 0.2 s is a click and is turned down), and a high-pass at 70 Hz. `VoiceIsolator` streams like `NoiseGate` (same `push` / `finish` contract, any chunk size gives the same samples) and looks 0.1 s ahead. It keeps voices in the background (phase B: F-32's speakers plus target-speaker extraction) and partly keeps music with a beat. `local` / `remote` raise until a speech enhancement model is chosen (no decision row). `isolate_voice_chunk` has its live signature fixed and raises, like `denoise_chunk`.
  - **Transcription (F-31):** `vibe.modules.transcribe.transcribe_video(storage, video)` returns segments with word timestamps in source seconds. It's F-08's `TranscriptAnalysis` (module and kind `transcript`) run through `run_analysis`, cached as `cache/<sha256>/transcript/<key>.json` (e.g. `faster-whisper-small-int8-<8 hex>`). `local` runs faster-whisper on the CPU (tentative choice, no decision row; installed by hand, not in `pyproject.toml`). `stub` only replays a cached transcript and raises `NoAnalysis` without one. `remote` runs it on the model server, which needs faster-whisper too. A corrupt cached transcript is an error naming the file, never replaced. Whole-clip only; `transcribe(samples, ...)` takes samples, so a per-chunk path can reuse it. CLI: `uv run python -m vibe.modules.transcribe CLIP`. In the app: the Transcript panel's button calls `POST /api/projects/{id}/transcript` (cached after the first time; the project is busy while Whisper runs; 503 when the server can't transcribe).
- **Generative:** video inpainting (object removal), and later background replacement.
- **The rule for every module:** expose a **whole-clip** call (offline) and, where it could ever run live, a **per-frame / per-chunk** call. Even if only the offline path is implemented at first, the interface leaves room for the other.
- Candidates are in the README's tech stack table. Heavy models run on our GPUs, possibly behind one resident model server, as Knight Hacks did.
- **Built so far, vision (F-10):** [`backend/src/vibe/modules/vision/`](../backend/src/vibe/modules/vision/). A `Detector` takes one RGB frame and returns normalized boxes; a tracker links them into contract `Track`s; both are cached per video as `cache/<sha256>/detections/<key>.json` and `cache/<sha256>/tracks/<key>.json`, the shape the F-09 report scores. Track ids carry the key's hash, so two analyses never share an id. `project_tracks()` is what the toolbox gets as `ToolContext.tracks` (`None` when the video was never analysed). CLI: `uv run python -m vibe.modules.vision --help`.

### 5. Edit timeline (the contract)
See [The contract](#the-contract-edit-timeline-v1-in-code) below. Everything upstream writes to it and everything downstream reads from it. **It's the one interface that lets 10 people build in parallel against stubs.**

### 6. Renderer
> Code: [`backend/src/vibe/render/`](../backend/src/vibe/render/) (F-04). Encoding: D-019 (proposed).

- **It's deterministic:** the same timeline and the same source always give the same output.
- **It applies the fail-safe rules:** interpolate boxes between keyframes, keep a lost track's mask for as long as the edit lasts, growing it up to a limit, and flag it, pad uncertain masks more, and on an error mask the whole affected segment and log it, never skip it.
- **Two paths:** **export** (whole file, encoded by the ffmpeg libraries inside PyAV, D-019) and **frame by frame** (preview and live). They share the same masking and effect code, so preview, export and live look identical.
- **Built so far (F-04):**
  - **Per-frame:** `FrameRenderer(state, tracks).render(image, t)` (or `render_frame`) applies every mask in effect at source time `t`. Export also passes `until`, the next frame's time, so a mask that starts while a frame is on screen covers that frame.
    - Boxes move linearly between keyframes up to 1 s apart. Across a longer gap, nothing saw the target, so the box covers both keyframes and the space between them.
    - Past either end of a track, the nearest box is held for as long as the mask lasts, growing up to a limit. More than 0.5 s from any keyframe, the target counts as lost, and each lost stretch gets an entry in `issues`.
    - **A held box is the last known position, not a guarantee:** a lost target can move out of it, which is why it's reported. Held boxes can also leave masked patches where nobody is. F-11 tunes this on real detections.
    - `uncertain` keyframes get extra padding.
    - A masked track id with no track masks the whole frame, and is reported in `issues`.
    - Pure: no files, cache or network.
  - **Standing rules (F-51):** on every frame, each rule in effect masks every track whose `label` is the rule's `category`, except tracks whose `identity` is in `except_identities`; no identity counts as unknown, so it's masked. A track counts from `HOLD_SECONDS` before its first keyframe to `HOLD_SECONDS` after its last (inclusive), through the same `TrackPath`, padding and effects as explicit masks; inside long gaps the hull box and the "lost" report apply as usual. Explicit masks are drawn first, by track id, then rules, by rule id. Tracks that share an id count as lost only if all of them are.
    - **Fail closed:** `FrameRenderer`, `render_frame` and `export` take `analysed`, and standing rules are refused unless it's `True` (leaving it out refuses too). `check_rule_coverage`, called by `export` (not `FrameRenderer`, since a live stream starts with nothing detected), refuses a rule whose label no detector track has: zero tracks can mean nobody is there or that no detector looked for it, and hand-drawn boxes don't count. That also refuses a real "the detector ran and found none" until the cache records which labels its detectors can find (D-026).
    - **Live (F-53):** `render(image, t, until, tracks=...)` matches rules against the tracks given for that frame instead of the ones given up front. Pass tracks whose keyframes cover at least `[t − HOLD_SECONDS, t]`, or a missed detection shows the person for a frame.
    - **Preview:** the browser draws the preview itself (`frontend/src/components/preview.ts`, `masksAt`) with the same matching, window and order, and covers the whole frame for a rule the export would refuse. Not pixel-identical to the export (padding differs), only the same regions.
    - **Audit:** `render/mask_report.py` audits each track a rule masks over the same window as the renderer (lead-in frame included, the frame at the window's end too), one `SpanAudit` per rule, track id and window, with `rule_id` set and the op and request from `TimelineState.rule_provenance`. A test keeps it in step with the renderer frame by frame. `rules_not_audited` only lists rules the renderer would refuse (no analysis, or no detector track for the label).
  - **Effects:** blur, pixelate and black box, numpy only. Their sizes scale with the target, with a floor, so strength 0 still hides it. The numbers are starting points for F-11.
    - **Blur at reduced resolution (F-53, D-028):** a large region is shrunk by block averages to about 48 px on its shorter side, box-blurred there (float32, 3 passes) and stretched back bilinearly; small regions blur at full size. A little softer than the old full-size blur on smooth pictures (mean difference under 1 level in the tests) and at least as strong on texture. `uv run python -m vibe.benchmark.blur` measures old against new.
  - **Audio:** `render_audio` applies the audio filter spans (`denoise` F-33b, `isolate_voice` F-34), silences all-audio mutes, then removes cuts. `apply_audio_edits` does the same for one chunk. The sound fades out over 10 ms before each mute and each cut, and back in after, so edits don't click (F-30). The fades sit outside the edited range: a muted span stays exactly silent, and a cut keeps the same samples. `TimelineState.mutes_at(t)` gives the mutes in effect at one time, for the per-frame path.
    - **Audio filters (F-33b, F-34):** `FilterMix` streams the source sound through one stage per filter with spans, chained denoise then isolate voice (`FILTER_ORDER`); each stage runs its processor (`NoiseGate`, `VoiceIsolator`) and blends the result in over each span at its strength (the strongest where spans overlap), easing in over the same 10 ms outside each edge; elsewhere the sound is left exactly as it was. It runs before mutes and cuts. It hands back sound about one FFT frame (~43 ms at 48 kHz) behind what it's given, plus 0.1 s with `isolate_voice`, and export numbers mutes and cuts by what comes out, so picture and sound stay in sync.
  - **Export:** `export(source, state, tracks, out_path, noise_profile=None)`. With audio filter spans, the noise profile is learned before anything is written (reading the sound twice), unless `noise_profile(rate, layout)` provides one; the CLI's `--project` and `POST /api/projects/{id}/exports` pass the cached one.
    - Every frame that isn't cut goes through the per-frame path, timed with `source_to_output`, into an H.264 + AAC MP4.
    - Output is BT.709 and tagged as such, so players show HD colours correctly.
    - Sound is edited and encoded in chunks alongside the picture, so memory stays small on long clips.
    - Audio comes out mono or stereo, whatever the source has, at the source's sample rate, or 48 kHz if AAC can't use it.
    - The file's index goes at its start (`faststart`), so a browser can play it while it downloads.
    - The file is written under a temporary name and renamed when complete. Exporting over the source is refused.
    - An odd width or height loses its last row or column (yuv420p needs even sizes).
  - **Refused before anything is written** (`UnsupportedEdit`): standing rules on a video that wasn't analysed, or whose label no detector found (F-51, above), and muting one speaker (F-32). Denoise on a backend that can't run it (`local` / `remote` until a model is chosen) fails with `RenderError`, also before anything is written. These are errors rather than skips, so a refused edit is never silently left out of an output.
  - **CLI:** `uv run python -m vibe.render export clip.mp4 --log timeline.jsonl [--tracks tracks.json] -o out.mp4`. With `--project <id>`, it renders a project into a new file in its `exports/` each time.
  - **Captions (F-61), `render/captions.py`:** `make_cues` cuts the cached transcript into cues (at most 2 lines of 42 characters, 0.8 to 6 s on screen, breaking at pauses, sentence ends and cuts; common subtitling guidelines, not measured). Words inside a cut are dropped, and so are words that overlap a mute (fail closed). Times are output or source time. `to_srt` and `to_vtt` write the files; `cue_at` is the per-frame lookup a future burn-in would use. Served by `GET /api/projects/{id}/captions?format=srt|vtt&timing=output|source` (read-only, 404 until the video is transcribed). Not burned into the video yet.

## Code layout
One repo, with the backend and frontend side by side, each with its own toolchain (D-011). A frontend-only person never needs Python, and a backend-only person never needs Node beyond the root scripts.

```
backend/                 Python 3.12, uv (D-010). Package name: vibe
  src/vibe/
    contract/            edit timeline: op models, fold, undo, JSON schema (F-02)
    video/               probe, decode, frame<->time, audio extraction (F-03)
    toolbox/             typed tools that write ops (F-06)
    modules/             AI modules, each with stub / local / remote backends (F-08); codegen/ is F-65
    render/              export and per-frame paths (F-04)
    live/                live pipeline: source -> analysis -> delay buffer -> render -> sink (F-53)
    storage/             project folders, videos by hash, analysis cache paths (R-2)
    agent/               planner: request -> plan of tool calls (F-05)
    benchmark/           clip manifest, ground-truth labels, vision scores, report (F-09)
    api/                 FastAPI app; every route lives under /api
    config.py            settings from the environment (VIBE_BACKEND, default stub; VIBE_DATA_DIR)
  tests/
frontend/                React + Vite + TS (D-009), created by F-07
  src/api/generated/     TS types generated from the backend's OpenAPI spec (F-07 extra)
package.json             root scripts: `npm run dev` starts every part of the app
.github/workflows/       backend.yml and frontend.yml, one per side
```

- **One folder per layer.** Each feature owner works in their own subpackage, so parallel branches rarely touch the same files.
- **The browser talks to one address.** The Vite dev server proxies `/api` to the backend (F-07), so the UI and API share an origin in development.
- **CI runs per side.** Each workflow only runs when its side changes, and the backend's runs with no GPU on the `stub` backend.

## Compute: everyone can work, whatever their machine
The team's hardware varies widely. Some people have a laptop with no usable GPU, some a weak or older GPU, and the strongest known machine is **Alex's RTX 5070** (VRAM to be confirmed: 12 GB on the desktop card, 8 GB on the laptop version). **Nobody should be blocked by their hardware.**

**Compute tiers:**

| Tier | Machine | What runs there | Used for |
|---|---|---|---|
| 0 | Any laptop, CPU only | Stub models, the UI, agent/planner (cloud LLM), contract, renderer (ffmpeg on CPU is fine), and small audio models (e.g. Whisper small, DeepFilterNet run on CPU) | Most feature work: UI, agent, toolbox, timeline, renderer, tests |
| 1 | Laptop or desktop GPU, ~4–8 GB | Small or quantized models: lightweight detectors, trackers, Whisper, maybe small segmentation | Developing and spot-checking one model at a time |
| 2 | **RTX 5070 (reference machine)** | Detection + segmentation + VLM (quantized) + audio models, loaded on demand; the live feasibility spike | Real end-to-end runs, **benchmarks**, demos |
| 3 | Rented / cloud GPU (optional, open question) | Heavy jobs: video inpainting on long clips, big VLMs | Only if tier 2 can't do it; check free credits (university HPC, student programs, Colab/Kaggle) first |

**Design rules that make the tiers work:**
- **Every AI module has three interchangeable backends**, picked by config:
  - **`stub`** replays cached or ground-truth results, with no model;
  - **`local`** runs the model on this machine;
  - **`remote`** calls a model server on another machine over HTTP. A server on a machine the team doesn't control counts as a third-party service: sending it footage needs the project's opt-in (D-017).
  Code above the module can't tell which one it got.
- **The analysis cache is shareable.** Detections, tracks, transcripts and speaker turns for a test clip are computed once on a GPU machine and saved as files. Anyone can then develop on **real** model output from a CPU laptop. This extends the Knight Hacks stub mode, which only replayed hand-made ground truth.
- **A remote model server is possible.** The 5070 machine (or a rented GPU) can run a model server that teammates call over the network, e.g. through a private network like Tailscale. It only helps while that machine is on, so it's a convenience, never a requirement.
- **Prefer models with small variants** (n/s/m/l sizes, quantized builds), so the same code runs on tier 1 with a smaller model and on tier 2 with the full one.
- **12 GB (or 8 GB) means models take turns.** Not everything fits in VRAM at once (a VLM alone is ~5–6 GB at 4-bit for an 8B model), so the backend loads models on demand and unloads idle ones. Live mode needs its per-frame models (detector, tracker, identity) to fit together.
- **Benchmarks state the hardware.** The 5070 is the reference for quoted numbers; numbers from other machines are labeled as such.

**Team GPU survey (F-08, 2026-11-05).** As reported in the team chat; full answers, other compute and credits: [`docs/research/f08-gpu-survey.md`](research/f08-gpu-survey.md). `uv run --directory backend python -m vibe.modules doctor` prints a machine's row.

| Tier | Who | GPU / memory |
|---|---|---|
| 2 | Alex W., Nickolas G. | RTX 5070 each, **VRAM not confirmed** (12 GB desktop or 8 GB laptop); tier 1 if 8 GB |
| 1 | Pablo H. | Apple M5 Pro, 64 GB unified (Metal, no CUDA) |
| 1 | Jonathan S., Paul P. | RTX 5060 Ti 8 GB; RTX 4060 Ti 8 GB |
| 1 | Luis P. | RTX 4050 Laptop, 6 GB |
| 1 (tight) | Paul A., Jean M. | RTX 3050 4 GB; RTX 3050 Laptop 4 GB |
| 0 | Eduardo G., Chris | Apple M2 8 GB unified; integrated graphics |

**Built so far (F-08):** [`backend/src/vibe/modules/`](../backend/src/vibe/modules/). A module subclasses `Analysis` (module name, cache kind, settings, `compute(video_path)`), and `run_analysis(storage, video, analysis)` picks the backend from `VIBE_BACKEND`. Every backend returns a cached result under the analysis's key first. `stub` replays it or raises `NoAnalysis` (never an empty result). `local` computes and caches. `remote` asks the model server (`python -m vibe.modules serve`) on a host listed in `VIBE_REMOTE_HOSTS`, uploading the video once, and caches the result locally. Keys are `<name>-<8 hex>` over name, version and settings. `replay()` reads "whatever is cached" and refuses to guess between several. Biometric kinds are refused by the cache (D-017). Also: `doctor` (GPU, driver, PyTorch build, tier), `download` (weights with pinned sha256, `models.json`), and the `cpu` / `cu128` PyTorch extras. CLI: `uv run python -m vibe.modules --help`.

**Gotcha (RTX 50 series):** these are Blackwell GPUs, which need a recent CUDA (12.8+) and a PyTorch build compiled for them (PyTorch 2.7+ with the `cu128` wheels). Older wheels and some libraries with custom CUDA kernels may not support them yet. Check this before adopting any model.

## Storage
> Code: [`backend/src/vibe/storage/`](../backend/src/vibe/storage/) (R-2). Decision: D-014.

Everything lives in plain folders under one **data directory**: `VIBE_DATA_DIR`, by default `data/` at the repo root (gitignored). There's no database.

```
data/
  videos/<sha256>.<ext>                 each uploaded video, stored once by content hash
  cache/<sha256>/<kind>/<key>.json      AI analysis per video: tracks, transcript, speakers... (F-08)
  projects/<project_id>/
    project.json                        name, created_at, which video (hash, extension, original name)
    timeline.jsonl                      the op log, in the contract's file format
    tracks.user.json                    tracks drawn or corrected by hand
    exports/                            rendered files
```

- **Videos are stored once.** Two projects on the same clip share one file, and the hash is the same key the cache uses.
- **The analysis cache belongs to the video, not the project.** Detector tracks, transcripts and speaker turns are facts about the video, so every project on it reuses them. **To share results computed on the RTX 5070, copy `cache/<sha256>/`**: a teammate with the same clip (same hash) gets real model output on a CPU laptop (D-008). Each cache **key** must change whenever the result would, e.g. `<model>@<version>-<settings hash>`, so switching models never serves stale results. What goes in each `kind`, and its exact keys, is F-08's call.
- **Hand-drawn tracks are edits,** so they live in the project, not in the cache. The renderer gets cache tracks + user tracks.
- **Writes are crash-safe.** JSON files are written to a temp file and renamed. An op is appended as one line and synced; if a crash leaves an incomplete last line, it's dropped on the next read with a warning.
- **One request at a time per project.** The contract needs a request's ops to be contiguous, and storage doesn't lock, so the API layer applies requests to a project one at a time.
- **`project.json` has its own `storage_version`** (1), bumped on a breaking layout change, like the contract's `schema_version`.
- **Why not a database:**
  - sharing a project or a cache is copying a folder;
  - the files are readable when debugging;
  - appending to the op log is appending a line;
  - nothing to install;
  - Knight Hacks worked this way.

  A database (e.g. SQLite) would pay off with many concurrent writers or queries across projects, neither of which we have.

## Human in the loop
The fallback for model mistakes is a person, made cheap and fast:
- **The agent reports what it did in plain words:** "Asked 'is this the person in red?' about 4 people: 1 yes, 2 no, 1 unsure → blurred 2 (the yes and the unsure)". The raw tool calls are available too.
- **Confidence is stored on everything a model produced.** Below a threshold it's flagged, and a **review queue** steps the user through flagged spots.
- **The review queue as built (F-41):** `GET /api/projects/{id}/review` lists the stretches of the masks to check, most serious first, from the mask audit (`render/review.py`; nothing is stored). Item kinds: `lost`, `no_track`, `uncertain` and `gap`; `covered` stretches are fine and `held` ones (a box kept just past a track's end) are only counted, as `held_seconds`. `no_track` items are what masks on a video that hasn't been analysed look like, and the reply says `analysed: false`. `POST /api/projects/{id}/review/{item_id}` with `confirm` writes `confirm_mask` (a person checked it), and with `cut` writes `cut_range`; both are hand edits with source `user` through `HAND_TOOLS` / `UI_TOOLS`. Undo brings an item back, because the confirmation is an op. Item ids depend on the stretch, so a spot that has since changed answers 404 and the UI refreshes the queue.
- **Standing rules in the review queue (F-51):** a rule's flagged stretches are items like any mask's, with `rule_id` set (and in their `item_id`, so they never share one with a mask's item). They can be **cut** but not **confirmed** (400): confirmations are per track and a rule change doesn't erase them, so one could hide another rule's stretch later. A mask's confirmation doesn't take a rule's item off the queue either.
- **Preview before apply as built (F-44):** a plan that cuts or keeps (`cut_range`, `keep_range`; `agent/heavy.py`) is not applied. `POST /requests` dry-runs it (`execute_plan(..., commit=False)`), saves it as `pending.json` in the project folder and replies `status: "preview"` with the change in length. `GET /preview` gives the state it would make, which the player and timeline show; `POST /preview/accept` writes exactly the ops the preview showed: the plan is dry-run again and refused (`not_applied`, nothing written) if the toolbox now refuses it or it would write something else; `POST /preview/reject` discards it. Until one of them happens, every route that writes or changes what the preview was made on answers 409 (requests, undo, redo, review, trim, mask removal, analysis, transcript, export), and the UI disables the same. A preview that can't be read still lets the project open, with only Discard offered. The proposal is not an op, so the contract is unchanged; every other edit still applies at once. Mute and, later, inpainting are not gated yet.
- **Click or draw to target, as built (F-14):** the player's Target mode outlines what's followed at the current frame. `POST /api/projects/{id}/targets` takes a click (`point`) or a drawn `box` on the frame at `t`. A click picks the smallest followed box under it; a box that an existing track fills (IoU ≥ 0.5) masks that track; any other box is followed forwards and backwards through the clip on CPU (`modules/vision/follow.py`: normalized cross-correlation on small grey frames, no model, so it has no stub / local / remote split), at most `FollowSettings.max_seconds` (60 s) each way because the project is busy meanwhile, and saved as a `user` track in `tracks.user.json`. The mask is the hand-only `mask_targets` (`add_mask` with literal ids, `HAND_TOOLS`), so undo takes it back; the drawn track stays, unused. Like the other hand edits, it answers 409 while an F-44 preview waits. A picked or matched track is masked while tracked (like F-13's one described target); a followed box is masked over the whole clip, so where the follower lost it or stopped at the limit, the renderer holds the last box, marked lost, and the review queue lists it (fail closed).
- **Known limitation:** confirmations live in the op log and geometry in the tracks. A hand box correction (F-14 / F-42) or a re-analysis that reuses track ids doesn't take a confirmation back; F-42's box tool must erase `reviewed` over the range it corrects.
- **Direct manipulation:** click a target to change its effect or remove it, drag a box to correct it (it re-tracks from there), draw a box to add one.
- **Undo** reverts a whole request (every op with that `request_id`), and older versions stay in the log.
- **Fail safe by edit type:**

| Edit type | When unsure... |
|---|---|
| Privacy (blur, pixelate, box) | mask it (fail closed), flag it for review |
| Cut / keep | don't cut; ask, or preview the candidate ranges |
| Mute / audio | preview the result; ask when the target speaker is ambiguous |
| Object removal | show the inpainted preview before applying; the user accepts or rejects |
| Live rules | mask (fail closed); there's no time to ask |

## The contract: edit timeline (v1, in code)
> **The code is the source of truth:** [`backend/src/vibe/contract/`](../backend/src/vibe/contract/) (F-02). Generated JSON schemas live in [`contract/schema/`](../backend/src/vibe/contract/schema/), and example logs with their folded states in [`contract/examples/`](../backend/src/vibe/contract/examples/). This section explains the rules; for exact fields, read the models or the schemas. `schema_version` is **1**. Design choices: D-013.

The timeline is an **append-only op log** plus a **derived state** computed by folding the log. Ops are what the agent and UI produce, and the state is what the renderer reads. Geometry (where a target is on each frame) is **not** in either one: it lives in **tracks** from the analysis cache.

```
 agent / toolbox / UI hand edits ──► OpLog (ops, append-only) ──fold()──► TimelineState ─┐
 detectors / tracker / drawn boxes ─► tracks (analysis cache, keyed by track id) ────────┴─► renderer
```

**Op kinds** (one typed model each; an unknown kind or field, or a bad value, fails validation):

| Kind | Does |
|---|---|
| `add_mask` / `remove_mask` | mask targets (track ids) with an effect (`blur`, `pixelate`, `box` + padding, strength), or unmask them, over a time range |
| `set_effect` | change the effect only where targets are already masked |
| `confirm_mask` | a person checked these targets are hidden correctly over a range (F-41); changes nothing in the render; a later `add_mask` / `remove_mask` / `set_effect` takes it back |
| `cut` / `uncut` | remove a time range from the output, or bring it back. "Keep only X" is the toolbox writing cuts around X |
| `mute` / `unmute` | silence a time range: all audio, or one `speaker` (diarization id) |
| `add_audio_filter` / `remove_audio_filter` | `denoise` or `isolate_voice` over a time range |
| `add_rule` / `remove_rule` | **standing rule** evaluated on every frame: mask every `category` detection except `except_identities` (live mode; also works offline). Unknown or unsure identity = masked |
| `undo` / `redo` | undo the latest request in effect, or redo the most recently undone one |

Every op has `op_id`, `request_id` (the chat message or UI action that caused it) and `source` (`agent` or `user`). `remove_object` (inpainting) isn't in v1; it gets added when its research lands.

**Rules:**
- **Time is source time, in seconds.** Every time range refers to the original video, so a cut never shifts other edits. Ranges include the start and exclude the end, and `end: null` means "until the end of the video". The state converts with `source_to_output()` / `output_to_source()`; the toolbox converts what the user sees on screen into source time before writing an op.
- **Later ops win.** Each op paints its own time range over what came before: per target for masks, per speaker for mutes, per filter for audio filters. Blur 0–30 then pixelate 10–20 gives blur, pixelate, blur. Cuts add up and merge.
- **Undo is per request and linear.** `undo` must name the latest request still in effect and appends an `undo` op (nothing is ever deleted), so history and redo come free. A new edit after an undo clears redo. A request's ops must be contiguous in the log (the server applies one request at a time).
- **Fold is pure:** no files, no cache, no network, and the same log always gives the same state. That makes it cheap to test and safe to call per frame (live mode).
- **Every state span keeps the `op_id` and `request_id` that made it**, so the UI can say where a mask came from.
- **`TimelineState.reviewed`** (per target, optional) holds the stretches a person confirmed. It follows the same rule as masks: a later mask change over a range erases the confirmation there.
- **Tracks:** `track_id`, `label`, `source` (`detector` / `user`), optional `identity`, and keyframes `{t, box, conf, state}`. Boxes are **normalized** `[x1, y1, x2, y2]` in 0..1, so one track works on a 720p preview, a 1080p export and a live stream.
- **File format** (`OpLog.to_jsonl()`): a header line `{"schema_version": 1}`, then one op per line. Where the file lives is R-2's decision.

**Changing the contract:**
- **Any change that breaks a reader or writer bumps `SCHEMA_VERSION`** in `contract/common.py`. A new optional field or a new op kind doesn't.
- **Post a heads-up in the team chat before merging**, and add a decisions-log row.
- Run `uv run python -m vibe.contract` (from `backend/`) to regenerate the schemas and example states, and commit them. A test fails if they're stale.

## Live mode
**Priority stretch** (README, "Live mode"). We are not building it first, but every early decision must keep it possible.

**The flow:**
```
 camera ─► capture ─► [per-frame analysis: detect every k frames, track in between, identity check]
                         │
 standing rules ─────────┤   (set by chat once; the LLM is never on the per-frame path)
                         ▼
                    per-frame renderer ─► delay buffer (~0.5–1 s) ─► virtual camera ─► OBS / stream
```

- **Standing rules, not one-off edits.** "Only I am visible" becomes an `add_rule` op with `category: "person", except_identities: ["id_me"]` (see `contract/examples/live_only_me.jsonl`). The same rule can run offline on a file.
- **Identity:** an enrollment step (a few seconds of the streamer on camera) stores an embedding locally. Each person track is checked against it. **Not matching or unsure means masked.**
- **Latency budget:** capture, detection on some frames, tracking on every frame, masking and encoding all have to fit in one frame interval on average. The delay buffer absorbs spikes. Knight Hacks measured about 134 ms per 720p face + plate + person pass on a Strix Halo iGPU (p99 500 ms), which suggests detecting every ~4th frame plus tracking, behind about 0.8 s of delay. That was **measured, not built**, on different hardware.
- **What to do early:** a feasibility spike that measures per-frame latency of the candidate person detector, tracker and identity check on the reference RTX 5070, at 720p and 1080p. Its result decides whether live mode stays a stretch or moves up.
- **Design rules now (cheap to keep, expensive to retrofit):**
  - rules exist in the contract from v0;
  - the renderer has a per-frame entry point;
  - AI modules have per-frame or per-chunk calls where they could ever run live;
  - nothing on the per-frame path calls the network.
- **Built so far (F-53), `backend/src/vibe/live/`:** a local Python process (D-028), run as `uv run python -m vibe.live SOURCE --log rules.jsonl --detectors SPEC [-o out.mp4]`. SOURCE is a file played as a camera (`FileSource`, `--realtime` paces it) or `webcam:<device>` (`WebcamSource`, PyAV: DirectShow / AVFoundation / V4L2).
  - **Analysis:** `LiveAnalyzer` runs the detectors on every `every`-th frame it sees and feeds the tracker; the tracker `forget`s keyframes older than `keep`, so memory stays bounded.
  - **Delay buffer = lookahead:** `DelayBuffer` holds **raw** frames for `delay` seconds of stream time, and a frame is rendered when it leaves. By then the detections up to about `t + delay` are in, so with F-51's lead-in a person who walks in between two detection frames is masked from their first frame.
  - **Render:** `rule_masker(state)` draws the standing rules with the shared `FrameRenderer` (`render(..., tracks=...)`), so live looks like export. `check_live_rules` refuses, before the stream starts, explicit masks on track ids, cuts, audio edits and rules whose label no configured detector can find. A rule's `time_range` is in stream time.
  - **Fail closed (`LivePipeline`):** a frame goes out all black, with a reason, when no detection has succeeded yet, the detector stalled (newest detection more than `hold` behind), **no successful detection happened within `HOLD_SECONDS` after the frame** (a detection then runs at most 0.5 s after `t`, and if it finds a person visible at `t`, the rule's lead-in reaches back to `t`; this covers a large `every`, dropped frames, failed detections and the end of the stream. The lead-in draws the box from that first detection, so someone moving fast near the frame edge can be partly outside it, an F-51 limit), an analysis error happened within `hold`, the buffer had to release it early, or the masker failed. A raw frame never reaches a sink. Settings that would let a person through are refused: `keep` must cover `delay + hold` + 1 s, `delay` must cover `every / fps + hold`, and `every / fps` must be at most `HOLD_SECONDS`.
  - **Realtime driver:** a capture thread feeds a small queue; when it's full, the oldest frame is dropped and counted (an offline file blocks instead). Detection runs inline on the main thread; an async detector thread is a follow-up.
  - **Sinks:** an H.264 MP4 with the export's encoder settings and real timing (`FileSink`), or nothing (tests, `--sink null`). No audio (D-028).
  - **Virtual camera (F-54, D-029), `live/vcam.py`:** `--sink vcam` sends the masked feed to a virtual camera (`pyvirtualcam`, opt-in `vcam` extra; on Windows OBS Studio's "OBS Virtual Camera" driver), so OBS or a video call can use it as a webcam. A sender thread paces the camera at the source fps and repeats the newest frame; `write` never waits on it. Fail closed: it shows only frames the pipeline wrote, and black before the first one, after 2 s without one, and when the run ends. With `-o`, a `TeeSink` also records the MP4. A video file always plays in real time into the camera. The camera only appears to other apps while it is being fed.
  - **Metrics:** per-stage p50/p95, end-to-end latency, output fps and drops, printed with the hardware (`--metrics-json` too). Nothing is measured on the RTX 5070 yet.
- Open: the virtual camera on macOS and Linux (untested; pyvirtualcam supports OBS and v4l2loopback); an async detector thread; head boxes for missed faces (D-022) on the live path.

## Lessons from Knight Hacks (don't relearn these)
- One LLM-written plan per request beats step-by-step tool calling (over 2 min → 2–7 s).
- Open-vocabulary detectors are weak on relationships and attributes ("the guy in red in the back"). Instead: detect all people, then ask a VLM yes/no per track, then track.
- YOLOE found 0% of faces on the PP4AV benchmark, so specialist models (EgoBlur) handle faces and plates. **Benchmark before trusting a model.**
- A person split into many short tracks means many VLM calls and inconsistent answers. Track stitching helped.
- A CDN or proxy in front of the app can cache exports. Give every rendered file a new URL.
- Label test data carefully: head boxes vs face boxes changed recall numbers by a lot.
- fp16 inference and a warm-up at startup were the biggest speed wins on video models.

## Generated tools (F-65, stretch, off by default)

**The idea:** some requests have no tool ("make it look like an old film", "a slow zoom with a red tint"). Instead of saying "I can't do that", a model writes a small function for that one request, and the app shows its result as a preview before anything is applied.

**How it fits the rules.** The agent still never touches pixels: the model writes *code*, never edits a frame itself, and that code becomes one more tool that runs through the same checks as any other. Concretely:
- **The contract for generated code is narrow:** one function, `edit_frame(frame, t)`, RGB `uint8` frame in, same-shape array out, `np` and `math` provided. A per-frame function also keeps the live path possible (no network inside it, no look at other frames).
- **Checked before it runs** ([`modules/codegen/sandbox.py`](../backend/src/vibe/modules/codegen/sandbox.py)): **allowlists, not denylists**. Only listed `np.*` functions, `math.*` functions and array attributes (`shape`, `astype`, `reshape`, `clip`…) may be read; no imports, classes, lambdas, try/with, dunder names or dangerous builtins. A denylist wasn't enough: a security review found that numpy's own modules lead back to builtins, `os` and `operator` (`np.ma.core.builtins.open`), so those cases are now tests that must be refused.
- **Run apart:** a separate Python process (`-I`, empty temp folder, minimal environment, only the safe builtins, a timeout). The child gets a namespace with only the allowed numpy and math names, not the modules, so a name `check()` missed still isn't there. Frames cross the boundary as plain `.npy` arrays with `allow_pickle=False`, so nothing the child writes can run code in the app when it's read back. Results are checked for shape and clipped to bytes.
- **Defence in depth, not an OS sandbox.** No memory cap, no OS isolation. The model's code is untrusted and whoever writes the request can steer it, so it's **off by default** (`VIBE_CODEGEN=off`) and needs real isolation (a container or a WASM runtime) before it's wired into the app.
- **Human in the loop:** phase 1 only writes a preview file; nothing reaches the edit timeline. Phase 2 makes it an op (an `apply_generated` kind carrying the checked code and its hash), so undo, export and the review queue work, and it always goes through F-44's preview-before-apply.

**Backends** (`VIBE_CODEGEN`): `off` (default); `stub` (a few colour effects by keyword, no network, for tests); `gemini` (Google's free tier over REST, `GEMINI_API_KEY` in the environment, sent in a header, model `VIBE_CODEGEN_MODEL`, default `gemini-flash-lite-latest`). A **Claude** backend is planned as a paid opt-in, through the official `anthropic` SDK (an optional dependency extra), after the demo. If the model decides a request can't be done one frame at a time, it returns the frame unchanged with a `# CANNOT:` reason, which is shown instead of a fake result.

**Built so far (phase 1):** [`backend/src/vibe/modules/codegen/`](../backend/src/vibe/modules/codegen/). CLI: `VIBE_CODEGEN=stub uv run python -m vibe.modules.codegen "make it look like old film" clip.mp4 -o preview.mp4` (or `--code` to print the checked code). It isn't wired into the planner, the API or the UI yet.

## Decisions log
Add a row when something gets decided. **"Accepted" means "what we're going with for now", not "final".** Any decision can be revisited when we learn something (a benchmark, a failed prototype): add a new row explaining why, and mark the old one `Superseded by D-0xx` instead of deleting it.

| ID | Date | Decision | Status | Why |
|---|---|---|---|---|
| D-001 | 2026-10-23 | Agent → deterministic typed toolbox → AI modules → edit timeline → renderer. The agent never touches pixels or audio | Accepted | Worked in the Knight Hacks MVP; makes edits inspectable, undoable and testable |
| D-002 | 2026-10-23 | Hybrid inference: a cloud LLM is allowed for planning; heavy vision and audio models on our GPUs | Accepted | Better planning quality; models stay where the footage is |
| D-003 | 2026-10-23 | Web app (browser UI + Python backend) | Accepted | Easiest for 10 people to run; same shape as Knight Hacks |
| D-004 | 2026-10-23 | SemVer tags, bumped at sprint close, starting at v0.1.0; handoffs record commit hashes | Accepted | No version conflicts between parallel PRs; see HANDOFF.md |
| D-005 | 2026-10-23 | Handoffs are one file per handoff in `docs/handoffs/`, rolled into CHANGELOG and archived at sprint close | Accepted | No merge conflicts with 10 parallel branches |
| D-006 | 2026-10-23 | Template parser for plain requests + one LLM call writing a JSON plan for the rest | Accepted (sprint lead, 2026-11-30: shipped for the demo) | Carried over from Knight Hacks; confirm once the toolbox is defined |
| D-007 | 2026-10-23 | Live mode is the top-priority stretch; the contract has standing rules and the renderer a per-frame path from v0 | Accepted | Keeps live possible without building it first |
| D-008 | 2026-10-23 | Compute tiers: every AI module has `stub` / `local` / `remote` backends; the analysis cache is shareable; the RTX 5070 is the reference machine for benchmarks | Accepted | Team hardware ranges from CPU-only laptops to one RTX 5070; nobody should be blocked |
| D-009 | 2026-10-24 | Frontend: React + Vite + TypeScript; frontend types generated from the backend's OpenAPI schema | Accepted | The timeline, review queue and box editing are state-heavy UI shared by 10 people; typed components catch contract mismatches at build time |
| D-010 | 2026-10-24 | Python environments and dependencies are managed with uv (pinned Python version, one committed `uv.lock`) | Accepted | One fast, reproducible install for everyone; optional dependency groups keep GPU-only packages (PyTorch `cu128`) off CPU-only laptops |
| D-011 | 2026-10-24 | One repo with `backend/` (Python package `vibe`, src layout, one subpackage per layer) and `frontend/` side by side, each with its own toolchain and CI workflow; root `package.json` scripts start everything; Python pinned to 3.12 for now | Accepted | Generated frontend types (D-009) need both sides in one PR; separate folders keep the toolchains apart. Revisit Python 3.14 after the R-3 model shortlist |
| D-012 | 2026-10-24 | Backend web framework: FastAPI + Uvicorn | Accepted (sprint lead, 2026-11-30: shipped for the demo) | Used by the F-01 skeleton; its OpenAPI output is what D-009's generated types need. Confirm as a team |
| D-013 | 2026-10-26 | Contract v1 (F-02): Pydantic v2 models, one per op kind; geometry in separate tracks (normalized boxes), not in ops or state; all times are source time in seconds; later ops win over their own range; undo/redo are appended ops, linear, per request; fold is pure | Accepted (sprint lead, 2026-11-30: shipped for the demo) | Typed ops catch LLM and UI mistakes and generate the JSON schema and TS types; separate tracks let detectors improve without invalidating edits and fit live mode; source time keeps cuts from shifting other edits; append-only undo keeps full history. Confirm on the F-02 PR |
| D-014 | 2026-10-26 | Storage (R-2): plain folders under `VIBE_DATA_DIR`, no database. Videos stored once by sha256; a shared analysis cache keyed by video hash, then kind and key (key includes model, version and settings); one folder per project with `project.json`, `timeline.jsonl`, `tracks.user.json`, `exports/`; atomic writes | Accepted (sprint lead, 2026-11-30: shipped for the demo) | Sharing results computed on the 5070 = copying a folder (D-008); no duplicate videos; readable files; append-only log; nothing to install. A database adds nothing for one writer per project. Confirm on the R-2 PR |
| D-015 | 2026-10-28 | Vision models (R-3): only permissively licensed models (Apache 2.0 / MIT, code and weights) on the default path. Detect: RF-DETR N/S for live, L for offline (D-FINE / DEIMv2 as alternates). Faces and plates: EgoBlur Gen2 offline, YuNet for live. Track: Roboflow `trackers` (ByteTrack default; OC-SORT / BoT-SORT). Identity: SFace, upgrade to AdaFace. Masks: SAM 2.1 (EdgeTAM for live). Excluded unless the team agrees: YOLOE and anything loaded through Ultralytics, BoxMOT (AGPL), YOLO-World (GPL), InsightFace weights (non-commercial), re-ID weights (research-only data), SAM 3.x (custom license) | Accepted (sprint lead, 2026-11-30: shipped for the demo) | No AGPL or non-commercial weights; all pure PyTorch / ONNX, so they run on the 5070 (sm_120) with PyTorch ≥ 2.7 cu128; best published accuracy per latency. Speeds are vendor numbers on other GPUs, so F-50 must measure them on the 5070 before this is accepted. Write-up: `docs/research/r3-model-shortlist.md` |
| D-016 | 2026-10-28 | Planner plan format (F-05): a plan is a list of tool calls `{step_id, tool, args}`; an argument may be `{"$ref": "<earlier step_id>"}` to use that step's result (e.g. track ids from `find_objects`, a range from `resolve_time`). The template parser and the LLM write the same shape, and both go through `validate_plan` against the tool registry before anything runs; mask targets must be a `$ref`. Builds on D-006 | Accepted (sprint lead, 2026-11-30: shipped for the demo) | One JSON shape for every planner keeps the LLM swappable and testable offline; refs let one LLM call write the whole plan (Knight Hacks lesson) while code checks every step. Confirm on the F-05 PR, with the F-06 owner and R-1 |
| D-017 | 2026-10-29 | Data policy (R-4), local-first. Three data classes: **text and metadata** (request, video metadata, tool summaries, transcript excerpts), **media** (frames, crops, clips, audio), **biometric** (face embeddings, identity templates). Text and metadata may go anywhere, including a cloud LLM. Media may go to team-controlled machines (e.g. the 5070 through a `remote` backend); to a third-party service (LLM/VLM API, rented GPU, Colab/Kaggle) only with a per-project opt-in, off by default, and only for clips whose recorded consent covers it. Biometric data never leaves its machine: bystander embeddings are matched in memory against the enrolled user's template and discarded, never written to the shared analysis cache. The planner never sees pixels; a VLM on a team machine answers per-track questions. Live mode: no network on the per-frame path. Missing opt-in fails closed (the edit stops and says why). Logs carry ids, not media | Accepted (sprint lead, 2026-11-30: shipped for the demo) | Bystanders never consented, and face embeddings are biometric data under laws like BIPA and GDPR Art. 9; live mode can't use the network anyway; models already run locally (D-002, D-015), so it costs little now, and the opt-in keeps tier 3 possible for our own consented clips. Write-up: `docs/research/r4-data-policy-and-target-shape.md` |
| D-018 | 2026-10-29 | Target shape (R-4): **boxes now, masks later.** v1 targets are tracks of normalized, padded boxes (as in D-013). F-15 adds an optional per-keyframe reference to a mask stored in the analysis cache (e.g. COCO RLE); masks never go in the op log or inline in tracks. The box stays required: the renderer uses the mask when a frame has one and isn't `uncertain`, otherwise the padded box. The op log format doesn't change, but new tracks break old readers (`extra="forbid"`), so F-15 is a shared-file change and likely bumps `schema_version` | Accepted (sprint lead, 2026-11-30: shipped for the demo) | The whole Sprint 2–3 pipeline (F-04, F-10, F-11) is box-based; a padded box fails closed while a slightly-off mask leaks; masks need a GPU (SAM 2.1, D-015) and live masks are a stretch. Masks are still needed for object removal (F-16) and overlapping people, so the contract leaves room for them. Write-up: `docs/research/r4-data-policy-and-target-shape.md` |
| D-019 | 2026-11-03 | Renderer export (F-04) encodes with PyAV: H.264 (`libx264`, yuv420p, tagged BT.709, CRF 18) + AAC in an MP4, using the ffmpeg libraries bundled in its wheel. The ffmpeg command line is only used by tests to generate clips. Builds on F-03 reading video with PyAV | Accepted (sprint lead, 2026-11-30: shipped for the demo) | Nobody has to install ffmpeg to export; one library reads and writes video in the same process, with no subprocess pipes; the frames the per-frame path makes go straight to the encoder. Confirm on the F-04 PR |
| D-020 | 2026-11-15 | Description judge VLM (F-13): Qwen3.5 (Apache 2.0). **Qwen3.5-4B**, 4-bit, for the `local` backend on 6 GB laptops; **Qwen3.5-9B** on the RTX 5070 through `remote`. The `stub` backend keeps the colour judge. It answers per track from crops, as `yes` / `no` / `unsure`, and runs on team machines only (D-017). Alternates if it fails the test: InternVL3.5-4B, Gemma 4 E4B | Accepted (sprint lead, 2026-11-30: shipped for the demo) | Best published score for its size among the permissively licensed small VLMs we looked at (MMMU-Pro, reported: 4B 65.4, 9B 69.2; Gemma 4 E4B 52.6 on the same test). These are other people's numbers on other hardware, and no benchmark checks the property F-13 needs: never a confident wrong `no`. Accept only after a script runs it on a labeled, consented clip (F-09b) and reports right / wrong / unsure and seconds per track, hardware stated. Candidates and sources: the F-13 handoff (`docs/handoffs/2026-11-10-luis-f13-targeting.md`) |
| D-021 | 2026-11-14 | Review confirmations (F-41) are a new op kind `confirm_mask` folded into `TimelineState.reviewed`; `add_mask` / `remove_mask` / `set_effect` take a confirmation back; hand-only tools live in a separate `HAND_TOOLS` registry the planner never sees. No `schema_version` bump (new op kind and optional field) | Accepted (sprint lead, 2026-11-30: shipped for the demo) | Undoable like any edit, the review state is derived from the log (nothing extra to store or keep in sync), and the planner can't invent track ids. Confirm on the F-41 PR |
| D-022 | 2026-11-21 | App vision default (F-10b), for CPU machines (tier 0) until a GPU bake-off: people with `tv-frcnn-mobile` (torchvision, BSD-3) and faces with YuNet (MIT) at threshold 0.6 with boxes grown 2.2x, every 3rd frame, IoU tracker, fragments stitched, and an `uncertain` head box (full width of the top 30% of a person box) wherever no face box covers 90% of it. Set by `VIBE_VISION_DETECTORS` / `VIBE_VISION_EVERY`. "Blur people" stays available but isn't privacy-safe yet (up to 21% of labelled people exposed) | Accepted (sprint lead, 2026-11-30: shipped for the demo) | `benchmark report` on the three face-labelled clips (Apple M2, 8 GB, CPU): 0/39, 0/23, 0/42 face boxes exposed, with 17.4%, 27.6% and 42.4% of the frame masked at the scored moments. YuNet alone (grow 2.6) left 0/39, 8/23, 0/42 (hair hides one face for 4 s); YuNet's own boxes cover only eyes to mouth (39/39 exposed ungrown). Threshold 0.3 grow 2.6 masked 20.2%, 41.0%, 57.5%; grow 1.8 leaked a face (1/42); narrower head boxes leaked 1–4/21. About 0.3 s/frame vs 0.04 for YuNet alone. Permissive licenses, so it fits D-015's rule; D-015's RF-DETR + EgoBlur stay the GPU target, not measured here. The masked share ignores the renderer holding lost boxes over the range, so real exports blur more, notably on crowds. Person exposure measured on 5 clips before stitching and head boxes (which don't change person boxes) |
| D-023 | 2026-11-27 | Planner LLM (R-1b), with no budget: the **template parser plans first**. Requests no template reads go to **Gemma 4 E4B** on local Ollama (`gemma4-e4b`, 4-bit, about 4 GB of VRAM) where it runs, and get a question everywhere else. **Gemini 3.5 Flash-Lite** on Google's free tier is an **opt-in setting** for machines without a GPU, off by default. No paid model. Chosen through `VIBE_PLANNER_LLM` (R-1b's code, `paul/r1b-planner-llm`). Replaces this row's earlier proposal (Claude, opt-in), which was dropped from #44 | Accepted (Eduardo and Paul, 2026-11-27) | R-1b's benchmark: the 34 core requests the templates don't take, 5 runs each, on Paul's PC (RTX 4060 Ti 8 GB), Nov 17. **Gemma 4 E4B:** 73% correct, **5 unsafe** (the fewest; all on "trim 0:10 to 0:20"), p95 2.59 s. It's under the 80% bar, so it's a fallback, not a winner. **Flash-Lite:** 85% correct, 21 unsafe, p95 4.37 s, over 144 of 170 results (the free tier's daily limit stopped it). Opt-in only, because of the unsafe count, unpublished limits, and free-tier terms that let Google use requests to improve its products while requests describe real people (D-017 allows text, but the team should accept this). Every free hosted model had 13–21 unsafe. For reference, **Claude Opus 5.5** (paid, so not eligible): 91% correct, 15 unsafe, p95 2.09 s, $0.0033 per request (run 2026-11-27 on macOS arm64, schema sent as prompt text because it exceeds Claude's 16-union limit). Most unsafe results are on four requests whose gold answer is a question, so Jean's gold review can change this ranking. Write-up: `docs/research/r1-planner-llm.md` (#45) |
| D-024 | 2026-11-29 | Captions (F-61) are derived, not an op: made on request from the cached transcript and the current timeline, so they always follow cuts and mutes and need no undo. Words overlapping a mute are left out (a caption must not show what the audio hides). Only a sidecar `.srt` / `.vtt` for now; burning them in will need an op (`add_captions` with a style) and a text rasteriser, decided then. Author: paulallain | Accepted (sprint lead, 2026-11-30: shipped for the demo) | Same pattern as the review queue (F-41): nothing stored, so nothing to keep in sync and no `schema_version` bump. A caption that shows a muted word would leak what the audio hides, so the fail-closed rule applies here too. Confirm on the F-61 PR |
| D-025 | 2026-11-30 | Generated tools (F-65): for a request no tool covers, a model writes `edit_frame(frame, t)`; it is checked against a syntax allowlist and run in a separate process, and only ever shown as a preview first. Off by default (`VIBE_CODEGEN`); Gemini free tier now, Claude as a paid opt-in later. Phase 2 (an op, the planner fallback, the UI) after the demo. Author: alex | Accepted (sprint lead, 2026-11-30: shipped for the demo) | Keeps "the agent never touches pixels": the model writes a tool, the tool runs under the same checks and the human preview as everything else. The allowlist + process isolation is not an OS sandbox, hence off by default and local only until it gets real isolation. Gemini first because the team has no paid API budget (D-023) |
| D-026 | 2026-11-30 | Standing rules (F-51) render offline: a rule masks a track from `HOLD_SECONDS` before its first keyframe to `HOLD_SECONDS` after its last, explicit masks first, then rules by id; rules are refused unless the tracks come from an analysis and every rule's label has at least one detector track (hand-drawn boxes don't count). Author: pablo | Accepted (sprint lead, 2026-11-30: shipped for the demo) | A rule has no target ids, so it can only trust what the detectors saw; with no analysis, or no detection of the label, a rendered rule would silently show everyone. The window matches the renderer's hold and sits within 0.25 s of "blur faces" (`while_tracked`), a test keeps them in step. The coverage check also refuses a clip where the detector ran and found none; fixing that means recording each analysis's label set in the cache (a storage change). Confirm on the F-51 PR |
| D-027 | 2026-11-30 | Standing rules in the audit and review queue (F-51): `TimelineState.rule_provenance` (new optional field, no `schema_version` bump) names the op and request behind each rule; `ReviewItem.rule_id` marks a rule's items, which can be cut but not confirmed. Author: pablo | Accepted (sprint lead, 2026-11-30: shipped for the demo) | Review items need an op and request, and rules kept neither. A bump would have made every stored op log unreadable (`OpLog.from_jsonl` wants the exact version) for a field only derived state carries. Confirmations are per track and no rule op erases them, so confirming one rule's stretch could hide another rule's later; rule-scoped confirmations would need a contract change, left for later. Confirm on the F-51 PR |
| D-028 | 2026-11-30 | Live mode (F-53) runs as a local Python process (`vibe.live`, CLI first), captures webcams with PyAV, and buffers **raw** frames, rendering each one as it leaves the delay buffer so detections up to `t + delay` count (lookahead). Settings that would let a person through are refused, and any doubt masks the whole frame. No display window and no audio for now. The renderer's blur runs at reduced resolution (export changes slightly). Author: paulallain | Accepted (sprint lead, 2026-12-01: shipped for the demo) | The models and the renderer are already Python; the browser would need ONNX/WebGPU ports. PyAV adds no dependency (OpenCV is only in the `vision` extra, headless, so no window either). Rendering after the buffer turns the delay into lookahead instead of only absorbing spikes. The full-size numpy blur was too slow for live (F-50); reduced resolution is several times faster on large boxes (`vibe.benchmark.blur`) and stays pure numpy, so preview, export and live still share one code path. Confirm on the F-53 PR |
| D-029 | 2026-11-30 | Live virtual camera (F-54): `pyvirtualcam` in an opt-in `vcam` extra, imported only by `vibe.live.vcam`; on Windows it uses OBS Studio's virtual camera driver. A sender thread paces the camera and repeats the newest masked frame, and shows black before the first frame, after 2 s without one, and at the end. Author: paulallain | Accepted (sprint lead, 2026-12-01: shipped for the demo; pyvirtualcam is an opt-in extra) | It shows the masked feed live in OBS or a video call, where F-53 could only show it after the run. pyvirtualcam is GPL-2.0, not AGPL (the team's line), opt-in and imported only when used; shipping a product would need a license look. OBS's driver ships with OBS, so nothing else to install on Windows. Pacing in its own thread keeps the camera steady and never stalls the pipeline; black (never an old or raw frame) when unsure keeps it fail-closed. Alternatives: an MJPEG preview (not a camera, and a socket on the per-frame path), NDI (proprietary), an OpenCV window (clashes with headless OpenCV). Confirm on the F-54 PR |
| D-030 | 2026-12-01 | Cut by on-screen content (F-22): a query tool `find_on_screen(label)` returns a list of source-time ranges (new `Returns` kind `time_ranges`) and an edit tool `cut_ranges` cuts them as one request, always previewed (F-44). Only detector labels, sure keyframes only; merge 1 s, drop under 0.5 s, pad 0.25 s (not measured). Author: paulallain | Accepted (sprint lead, 2026-12-01: shipped for the demo) | Mirrors F-21's find-then-edit shape, so the finder can feed other edits later ("mute where the dog is"). A list kind is needed because `cut_range` takes one range and a dog can appear several times. Uncertain boxes and descriptions (VLM verdicts) are left out because a wrong cut removes good footage; the preview and undo cover the rest. Shared files: `toolbox/spec.py`, `tools.py`, `registry.py`. Confirm on the F-22 PR |

## Open questions
- **Compute:** confirm the 5070's VRAM (12 GB desktop or 8 GB laptop). Does anyone else have a GPU worth listing? Are university HPC, club hardware or cloud credits available for tier 3? Should the 5070 host a shared model server, and when would it be on?
- Which LLM for the planner, and its cost per request? Team decision; candidates are Claude Opus 5 (`claude-opus-5`) and Claude Sonnet 5 (`claude-sonnet-5`), ideally compared on the F-09 request set.
- **Description judge (F-13): unsure fragments of a person the judge already decided.** The tracker splits one person into several tracks, and the short ones (1–2 keyframes, a sliver at the frame edge, a box straddling two people) get `unsure`, so `find_by_description` masks them (D-020, unsure = masked). In one clip ("with glasses" over 5 face/head tracks) 3 of the 5 masked targets were such fragments, and at one moment 31 % of the frame was blurred against 8–18 % elsewhere. Idea, not decided: an `unsure` track inherits the verdict of the decided track it overlaps most at the same time, when the overlap is clear (say over 30 % of the fragment's box); no overlap, or overlap with both a `yes` and a `no`, stays `unsure` (masked). Measured once, by hand, on one clip: a fragment 37 % inside the `yes` head would be masked, one 33–47 % inside two `no` heads would be released, a 3 %-wide edge sliver would stay masked. That is three fragments, not a benchmark: the threshold and the false-release rate (a fragment of the target released because it overlapped a `no`) need the R-1 request set and a labeled clip before it's accepted, since a wrong release is a privacy leak. Changing what `find_by_description` masks affects everyone, so post a heads-up first. Not implemented. Don't hand-delete such masks per video instead: it hides the problem, and in the clip above one of the three tiny fragments (`20_head`) probably was the target, so deleting "the small unsure ones" would have left her visible.
- What does "fix by hand" look like for audio edits?
- Live: the virtual camera on macOS and Linux is untested (F-54 ran on Windows only).
