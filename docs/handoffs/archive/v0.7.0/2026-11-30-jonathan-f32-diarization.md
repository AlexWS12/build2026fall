---
author: jonathan
date: 2026-11-30
branch: jonathan/f32-diarization
features: [F-32]
base: v0.4.0 @ e54d7da
head: f8c5a5b
status: in progress
---

# F-32: a local diarization model (sherpa-onnx, CPU) and "mute speaker 2" end to end; first real clips show the model under-splits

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
> - **Dependency files:** `backend/pyproject.toml` gains the optional extra `diarize = ["sherpa-onnx>=2.0.3"]`; `uv.lock` adds only `sherpa-onnx` and `sherpa-onnx-core`. Nothing changes for anyone who doesn't sync the extra.
> - **`modules/models.json`:** two new pinned downloads, `pyannote-seg-3.0` and `wespeaker-resnet34-lm`.

## What changed

### Part 2 (later the same day): the model
- **Merged `origin/main`** into the branch (99d45f8, no rebase), keeping both sides in all 8 conflicted files; fixed one stale "F-32" assertion that the missing ffmpeg had been hiding (e919637).
- **Model shortlist:** [docs/research/f32-diarization-model.md](../../../research/f32-diarization-model.md), with the licenses and training-data terms checked against the model cards (33 sources). Recommends sherpa-onnx + pyannote segmentation-3.0 + WeSpeaker ResNet34-LM, and drafts **D-028 (Proposed)**. D-028 is **not** in `docs/ARCHITECTURE.md` yet: the team decides first.
- **`local` backend** in `modules/diarize.py`: `DiarizationAnalysis` through `run_analysis`, so `remote` works the same way on the model server.
  - sherpa-onnx runs both models as ONNX on the CPU (tier 0, no PyTorch). Settings: `threshold` (default 0.5), `num_speakers` (default -1 = find them).
  - `turns_from_segments` rounds to the millisecond, relabels clusters to `S1..Sn` by first turn, and joins one speaker's touching or overlapping pieces.
  - Embeddings never reach Python: sherpa-onnx clusters them inside its own library and returns only segments, so nothing biometric is cached (D-017).
  - Missing package or weights fail with the command that fixes them.
- **Command line:** `uv run python -m vibe.modules.diarize clip.mp4 [--speakers N] [--threshold T]` prints the cached file, every turn, each speaker's talk time and the overlap.
- **Tests:** `tests/modules/test_diarize_local.py` (fake sherpa-onnx, plus one real run that's skipped unless the weights are downloaded) and a models.json check in `test_compute_setup.py`.

### Tried on real clips (Apple M4, CPU)
Two phone clips of my own (not committed): `test.mp4` (17 s) and `test2.mp4` (15 s, a two-person back-and-forth).
- **`test.mp4`:** the model found **one speaker at every threshold** (0.5 down to 0.2). Forcing `--speakers 2` split off a laugh, not the second person.
- **`test2.mp4`:** with the defaults, the model also heard **one voice**, even with sherpa-onnx's clean-up turned off (4 segments split at pauses, all in one cluster). So that's the embedding and clustering's verdict, not the clean-up's or ours.
- **Forced to 2 speakers on `test2.mp4`,** the export's mutes landed exactly on the model's turns: each muted turn measured −91 dB and the rest was unchanged. But the turns themselves were too wide.
  - sherpa-onnx's gap-filling clean-up (`min_duration_off` 0.5 s) stretched S2's turn (raw 10.07–10.83 and 11.52–13.97) into one turn from 9.57 to 13.97, across S1's short replies.
  - So "mute speaker 2" also silenced **S1's solo speech at 10.83–11.52 s**: the overlap went from 0.54 s raw to 1.43 s cleaned.
- **Our `turns_from_segments` was checked against the raw output:** it only relabels. It merged nothing wrongly.
- **No accuracy numbers:** two unlabeled clips only. Scoring belongs to the benchmark harness on labeled clips.

### Part 1: the foundation (stub, before the model)
- **`modules/diarize.py` (new):** `SpeakerTurn` (start, end, speaker), `Diarization` (model, speakers, turns), and the helpers `overlaps`, `talk_seconds`, `speaker_at`, `speaker_spans`, `overlapped_seconds`, `label_words`.
  - Speakers are anonymous ids `S1..Sn`, numbered by when each first speaks, so "speaker 2" is `S2`.
  - Loading a cached result checks the ids, sort order, and that one speaker's turns don't overlap each other. A bad cache file fails loudly and names the file.
  - Cache kind `speakers`. Only turns are cached, never embeddings (D-017).
  - **One diarization per video:** `cached_diarization` reads it through `replay`, so two cached results raise `AmbiguousAnalysis` instead of mixing ids from two runs.
  - Backends: every backend replays a cached result first. With nothing cached, `stub` raises `NoAnalysis`.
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
- **The model under-splits** on both real clips (above). It isn't good enough to rely on for "mute speaker 2" yet.
- **`remote` not tried** against a real model server, only a fake client in the tests.
- **The browser preview ignores speaker mutes.** [preview.ts:114](../../frontend/src/components/preview.ts#L114) only plays `speaker === null` mutes, so speaker 2 is still heard in the player and only goes quiet in the export. On the real clips this read as "nothing was muted": the chat says "Muted" while the player keeps playing.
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
- **Full suite** (Apple M4, macOS 27.2, Python 3.12, ffmpeg installed, diarization weights downloaded): **2279 passed, 1 skipped** (`test_bench_live.py`: no `cv2`). `ruff check` and `ruff format --check` are clean.
  - Part 1 was run on Windows 11 (no ffmpeg then): 2 failures there are Windows file permissions and are on main too, and the two `benchmark/offline.py` test files can't load on Windows (the Unix-only `resource` module).
- **The real model:**
  1. `uv sync --inexact --extra diarize`
  2. `uv run python -m vibe.modules download pyannote-seg-3.0 wespeaker-resnet34-lm`
  3. `uv run python -m vibe.modules.diarize <clip.mp4>` (add `--speakers 2` to force two).
  - To rerun with other settings, delete `<VIBE_DATA_DIR>/cache/<sha256>/speakers/` first: one diarization per video.
- **In the app:** with `VIBE_BACKEND=local`, upload a clip, diarize it as above, ask "mute speaker 2", then **export** and listen to the export (the player won't go quiet, see Gaps).
  - `VIBE_BACKEND=stub` works too, with `tests/modules/diarization_two_speakers.json` copied to `cache/<sha256>/speakers/fixture-00000000.json` (fits a 10 s clip).

## Decisions made
- **D-028 is Proposed only** (in the research doc): sherpa-onnx + segmentation-3.0 + WeSpeaker ResNet34-LM on the default path, pyannote community-1 as an opt-in fallback. It waits for the team. In-code choices (`docs/ARCHITECTURE.md` doesn't record these yet):
  - speaker ids are `S1..Sn` by first turn;
  - one diarization per video;
  - overlapped speech is muted with the speaker, and reported;
  - LLM plans only use speaker ids the user named;
  - `unmute` doesn't need a diarization.

## Next steps
1. **Test on 3–5 clips with known speakers before deciding anything.** One phone clip with two people isn't enough to judge the model. Write down who speaks when for each clip, so the results can be scored.
2. **Make `min_duration_on` / `min_duration_off` settings of `DiarizationAnalysis`** (they're sherpa-onnx's defaults, 0.3 s / 0.5 s, not tuned by us), e.g. dropping slivers without filling gaps across a turn change. Measure on those clips before changing a default.
3. **Smarter clean-up in our own `turns_from_segments`:** only fill a gap if no other speaker talks in it, so one speaker's turn can't swallow the other's short replies. That means setting sherpa-onnx's `min_duration_off` to 0 and filling gaps ourselves. It sits in our code, so it helps whichever model wins.
4. **Try another embedding model inside sherpa-onnx** (e.g. a 3D-Speaker or a larger WeSpeaker model), after checking its license and training data against D-015 as the research doc did.
5. **Try pyannote community-1 as a comparison** on the same clips (the opt-in fallback in the research doc; gated on Hugging Face, PyTorch).
6. **Chat stopgap for the preview (not done):** when a speaker is muted, say in the reply that the player doesn't silence speakers yet and the export will. Then the real fix: send the speaker turns to the UI (an API change, heads-up) and have `preview.ts` use them.
7. **Show `also_silenced` in the export reply**, e.g. "Speaker 1 was also silenced at 0:10–0:11, where they talk over each other." A line in `ExportReply.issues` doesn't change the API schema; a new field does.
8. **Speaker labels in the transcript panel** from `label_words` (an API change).
- **Follow-up card idea:** let the user correct speaker turns in the UI (drag a boundary, relabel a turn), since no model will be perfect.
- Smaller open items: F-44's stale-preview check against a changed diarization; diarization scoring in the benchmark harness (F-09's `SpeechSegment` labels have a `speaker` field); add voiceprints to D-017's text (the cache already refuses them).
- **Before the PR:** post the heads-up (shared files above), get the team's call on D-028, and wait for the demo freeze unless Alex agrees otherwise.

## Gotchas
- **Ids belong to one diarization.** To redo a video, delete `cache/<sha256>/speakers/`. Don't add a second result next to the first: then speaker mutes are refused (tools) and the export is a 422 ("no speaker turns").
- **A `ToolContext` with no `diarization` now refuses speaker mutes.** Any test or caller that muted a speaker id without one (as `test_tools.py` did with `spk_1`) needs a diarization.
- **Speaker ids must match `S1..Sn`:** a cached file with `SPEAKER_00`-style labels is refused. The model adapter has to relabel by first turn.
- **Fades sit outside the edit:** a speaker mute fades out 10 ms into whatever comes just before or after it, which can be another speaker's word, like a time mute does.
- **The cached result keeps the settings that made it.** `--threshold` or `--speakers` on a video that already has a diarization prints the old one, with a note on stderr. Delete `cache/<sha256>/speakers/` to rerun.
- **Phone `.mov` files:** convert to `.mp4` (H.264 + AAC) first. iPhone clips can carry an extra `apple_apac` audio track and data streams.
