---
author: jonathan
date: 2026-11-30
branch: jonathan/f32-diarization
features: [F-32]
base: v0.4.0 @ e54d7da
head: 17c6251
status: in progress
---

# F-32 foundation: "mute speaker 2" works end to end on a cached diarization (stub only, no model yet)

> **Shared files touched: post a heads-up before the PR.** No contract change: `Mute.speaker`
> already existed, and `schema_version` stays 1. `openapi.json` is unchanged.
> - **Toolbox** (`toolbox/tools.py`, `toolbox/context.py`): same tool names and arguments, but
>   `mute` / `unmute` with a `speaker` now refuse without a diarization or with an unknown id.
>   `ToolContext` gains `diarization=None`.
> - **Signatures:** `export()`, `render_audio()`, `check_audio()` and `execute_plan()` each gain
>   an optional `diarization=None`, so existing callers work unchanged.
> - **Template parser and planner** (`agent/templates.py`, `agent/planner.py`, pablo's area):
>   new speaker templates, and LLM plans are checked for speaker ids.
> - **Reply wording** (`agent/describe.py`): speaker mutes are described as "speaker 2", not
>   `S2`.
> - Also touched: the export route's internals (`api/projects.py`) and the render command line.

## What changed

### Built
- **`modules/diarize.py` (new):** `SpeakerTurn` (start, end, speaker), `Diarization` (model, speakers, turns), and the helpers `overlaps`, `talk_seconds`, `speaker_at`, `speaker_spans`, `overlapped_seconds`, `label_words`.
  - Speakers are anonymous ids `S1..Sn`, numbered by when each first speaks, so "speaker 2" is `S2`.
  - Loading a cached result checks the ids, sort order, and that one speaker's turns don't overlap each other. A bad cache file fails loudly and names the file.
  - Cache kind `speakers`. Only turns are cached, never embeddings (D-017).
  - **One diarization per video:** `cached_diarization` reads it through `replay`, so two cached results raise `AmbiguousAnalysis` instead of mixing ids from two runs.
  - Backends: every backend replays a cached result first. With nothing cached, `stub` raises `NoAnalysis`, and `local` / `remote` raise `DiarizeError` ("no diarization model is chosen") with a `TODO(F-32)` that says where the model goes.
- **Toolbox:** `mute` with a `speaker` refuses when there's no diarization, an unknown id (the message lists the real ones), or a range where that speaker never talks. `unmute` refuses an unknown id but still lifts a speaker mute when the diarization is gone. Plain time mutes are unchanged.
- **Executor:** `execute_request` loads the video's cached diarization; one that's corrupt or ambiguous counts as none, and the reason is logged.
- **Renderer:**
  - `resolve_speaker_mutes(state, diarization)` replaces each speaker mute with that speaker's turns inside it (same speaker, op and request). From there, the existing mute, fade and chunked-export code applies them unchanged.
  - **Overlapped speech is muted too** (fail closed). `RenderResult.also_silenced` lists where that silenced an unmuted speaker, leaving out time that's cut or already fully muted.
  - A speaker mute with no diarization, or an id the diarization lacks, is `UnsupportedEdit`: a 422 from the export route.
  - The export route and `python -m vibe.render export --project` load the cached diarization. The CLI prints `also_silenced` only when there's any, so its existing output is unchanged.
- **Planner:**
  - **Templates:** "mute / silence / unmute speaker N", optionally with a time ("from 0:10 to 0:20", "after 0:30", "for the first half"). "speaker two", "speaker #2" and "the speaker number 2" work too.
  - **Still asked about:** pronouns, ordinals ("the second speaker"), "speaker 0", "mute speaker 2 and speaker 3", and "mute speaker 2 where he says X". "mute speaker" gets a question that says to name a speaker by number.
  - **LLM plans** may only use a speaker id the user named ("speaker 2" or "s2"). Any other id is refused, the retry is told why, and then the user is asked. The LLM never sees who is who, so "mute the man" can't become a guessed `S1`.
- **Tests (+134):**
  - `tests/modules/test_diarize.py` and the hand-written fixture `tests/modules/diarization_two_speakers.json`: S1 0.5–4.0, S2 3.5–6.0, S1 6.5–8.0, S2 8.0–9.5.
  - `tests/toolbox/test_speaker_mute.py`, `tests/render/test_render_speaker_mute.py`, `tests/agent/test_speaker_templates.py`.
  - `tests/render/test_speaker_mute_end_to_end.py`: three requests, through the executor, into an MP4 export.
  - New cases in `tests/agent/test_execute.py` and `tests/test_api_projects.py`.
  - Plain time mutes are pinned: they render the same with or without a diarization, and 24 existing mute / unmute phrases plan exactly what they did before.
- Roadmap: F-32 claimed, in progress.

### Gaps (not built or not checked)
- **No real model.** `local` / `remote` raise; a diarization only exists if someone puts a JSON file in the cache.
- **The browser preview ignores speaker mutes.** [preview.ts:73](../../frontend/src/components/preview.ts#L73) only plays `speaker === null` mutes, so speaker 2 is still heard in the player and only goes quiet in the export.
- **`also_silenced` isn't in the export reply.** It's on `RenderResult`, but `ExportReply` drops it, so the user isn't told who else went quiet.
- **F-44's stale-preview check:** not checked whether it notices a diarization that changed between preview and apply.
- **No speaker labels in the transcript panel.** `label_words` exists, but nothing sends its lines to the UI.
- **Fades not heard by ear.** The tests check silence and tone levels on a generated tone, not real speech, and nobody has listened to a speaker mute.

### 5 existing tests changed, and why
- **3 tests in `tests/toolbox/test_tools.py`** muted speaker `spk_1` (or `spk_2`) with no diarization. A speaker mute without one is now refused, so the test context has a two-speaker diarization, and the ids are `S1` / `S2` (the pattern the diarization requires).
  - `test_unmute_without_a_time_range_lifts_every_all_audio_mute`
  - `test_unmute_says_nothing_is_still_muted_when_all_the_sound_is_back`
  - `test_unmute_all_audio_where_only_a_speaker_is_muted_names_the_speaker`
- **`tests/agent/test_describe.py::test_unmute_says_who_is_still_muted`:** same reason. It also now expects "speaker 2" in the reply, per the new wording.
- **`tests/render/test_render_audio.py::test_speaker_mute_is_refused`** (renamed `..._without_a_diarization_is_refused`) and **`tests/render/test_render_cli.py::test_unsupported_edit_is_an_error`** expected "F-32" in the old blanket refusal. Speaker mutes without a diarization are still refused, now with the reason ("no speaker turns").

## How to check it
From `backend/`:
- `.venv/Scripts/python.exe -m pytest -q tests/modules/test_diarize.py tests/toolbox/test_speaker_mute.py tests/render/test_render_speaker_mute.py tests/render/test_speaker_mute_end_to_end.py tests/agent/test_speaker_templates.py`
- **Full suite** (Windows 11, Python 3.12, no GPU, no ffmpeg on PATH): 1832 passed, 122 skipped, 2 failed.
  - The 2 failures are on main too: `test_storage.py::test_a_pending_file_that_cant_be_written_raises_and_leaves_the_old_one` and `test_toolbox_cli.py::test_writing_keeps_the_timeline_permissions`, both Windows file permissions.
  - I ran it with `--ignore=tests/benchmark/test_bench_offline.py --ignore=tests/benchmark/test_bench_report.py`, because `benchmark/offline.py` imports the Unix-only `resource` module, so those two files can't load on Windows. That came from main, not this branch.
- `ruff check`, `ruff format --check` and `python -m vibe.api --check` are clean.
- **In the app (`VIBE_BACKEND=stub`):**
  1. Upload a clip.
  2. Copy `tests/modules/diarization_two_speakers.json` to `<VIBE_DATA_DIR>/cache/<video sha256>/speakers/fixture-00000000.json` (the times fit a 10 s clip).
  3. Ask "mute speaker 2", then export.

  Not tried in the app myself: the end-to-end test and the export-route test cover the same path. Speaker 2 will still be heard in the player's preview (see Gaps).

## Decisions made
- Nothing at architecture level; the model isn't chosen. In-code choices (`docs/ARCHITECTURE.md` doesn't record these yet):
  - speaker ids are `S1..Sn` by first turn;
  - one diarization per video;
  - overlapped speech is muted with the speaker, and reported;
  - LLM plans only use speaker ids the user named;
  - `unmute` doesn't need a diarization.

## Next steps
1. **Pick the model.** Write a shortlist, then a decisions-log entry in `docs/ARCHITECTURE.md` (ask the team first). Nobody has shortlisted one before; the README only lists pyannote as a tentative candidate.
   - Follow D-015's rule: check the **weights** license and the **training-data** terms, not just the code license. R-3 kept re-ID weights out because their training data is research-only.
   - Everything in this table is **from memory and unverified**; re-check each model card.

   | Candidate | Code | Weights | Training data (to verify) | Access | CPU |
   |---|---|---|---|---|---|
   | sherpa-onnx (pyannote segmentation-3.0 as ONNX, plus a 3D-Speaker or WeSpeaker embedding model) | Apache-2.0 | segmentation MIT; embedding models Apache-2.0 | segmentation: meeting / broadcast sets (AMI, DIHARD, VoxConverse...); embeddings: VoxCeleb, CN-Celeb or 3D-Speaker, depending on the model | no token; weights from GitHub releases | yes, no PyTorch, Windows wheels |
   | pyannote `speaker-diarization-community-1` | MIT | CC-BY-4.0 | same family as 3.1; check the card | **gated on Hugging Face**: each person accepts the terms and puts an HF token in `.env` | yes, PyTorch |
   | pyannote `speaker-diarization-3.1` | MIT | MIT | segmentation-3.0 sets; WeSpeaker embedding (VoxCeleb) | gated, as above | yes, PyTorch |
   | **Avoid:** NeMo Sortformer 4spk-v1 | Apache-2.0 | CC-BY-NC | — | — | GPU-oriented |
   | **Avoid:** DiariZen | — | non-commercial, as far as I know | — | — | — |
   | **Avoid:** pyannoteAI hosted API | — | paid service | — | sends audio to a third party (D-017 opt-in) | — |

   - **VoxCeleb is the main question.** Most speaker-embedding weights are trained on it, and its terms decide whether they can go on the default path, as R-3's question did for re-ID weights.
   - Also propose adding voiceprints / speaker embeddings to D-017's biometric class: `modules/cache.py` already refuses them, but the decision text only names face embeddings.
   - Then add an `Analysis` subclass in `diarize.py` (the TODO there) and route `local` / `remote` through `run_analysis`.
2. **Show `also_silenced` in the export reply**, e.g. "Speaker 1 was also silenced at 0:03–0:04, where they talk over each other." A line in `ExportReply.issues` (a `list[str]`) doesn't change the API schema; a new field does (`openapi.json`, `schema.ts`, heads-up).
3. **Fix the preview** so the player silences speaker mutes. The UI needs the speaker turns (a route, or part of the state reply: an API change) and `preview.ts` has to use them.
4. **Add speaker labels to the transcript panel** from `label_words`: a route or a field on the transcript reply (an API change), then "Speaker N:" lines in the UI.
- Smaller open items:
  - check F-44's stale-preview check against a changed diarization;
  - a diarization command line, like `vibe.modules.transcribe`'s;
  - listen to a speaker mute on real speech;
  - diarization scoring in the benchmark harness (F-09's `SpeechSegment` labels already have a `speaker` field).
- Before the PR: post the heads-up above, then merge `origin/main` into this branch (no rebase, no force push).

## Gotchas
- **Ids belong to one diarization.** To redo a video, delete `cache/<sha256>/speakers/`. Don't add a second result next to the first: then speaker mutes are refused (tools) and the export is a 422 ("no speaker turns").
- **A `ToolContext` with no `diarization` now refuses speaker mutes.** Any test or caller that muted a speaker id without one (as `test_tools.py` did with `spk_1`) needs a diarization.
- **Speaker ids must match `S1..Sn`:** a cached file with `SPEAKER_00`-style labels is refused. The model adapter has to relabel by first turn.
- **Fades sit outside the edit:** a speaker mute fades out 10 ms into whatever comes just before or after it, which can be another speaker's word, like a time mute does.
