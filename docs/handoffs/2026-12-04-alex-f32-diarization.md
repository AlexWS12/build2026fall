---
author: alex
date: 2026-12-04
branch: alex/f32-diarization
features: [F-32]
base: v0.6.0 @ 00fa022
head: HEAD_PLACEHOLDER
status: ready for review
---

# F-32 finished on top of Jonathan's branch: main merged in, the player and transcript know the speakers, and "mute the man" asks instead of muting everyone

Builds on [Jonathan's entry](2026-11-30-jonathan-f32-diarization.md). Almost all of F-32 is his:
the `Diarization` model and its checks, the `stub` / `local` (sherpa-onnx, CPU) / `remote`
backends through `run_analysis`, the "mute / unmute speaker N" templates, the toolbox refusals,
the renderer's `resolve_speaker_mutes`, the CLI, the model research and 134 tests. This branch is
`origin/jonathan/f32-diarization` with `origin/main` **merged** in (not rebased, so his 13
commits and authorship stay), plus the gaps his entry listed.

> **Shared files touched: post a heads-up before the PR.** No contract change: `Mute.speaker`
> already existed and `schema_version` stays 1. Jonathan's list still applies (toolbox speaker
> refusals, `ToolContext.diarization`, optional `diarization=` on `export()` / `render_audio()` /
> `execute_plan()`, speaker templates, the optional `diarize` extra in `pyproject.toml` /
> `uv.lock`, two downloads in `models.json`). New on this branch:
> - **API:** new route `GET /api/projects/{id}/speakers` (the cached `Diarization`; 404 when
>   none, 503 when unreadable). `ExportReply.issues` keeps its type but can now hold an "also
>   silenced" line; its description changed. `openapi.json` and `schema.ts` regenerated.
> - **Frontend API client:** `ApiClient.getSpeakers()` (also in the mock and the auto client).
>   A test fake that builds an `ApiClient` without spreading the mock needs it.
> - **Planner** (`agent/planner.py`): a request that mutes a person by description is asked
>   about before the LLM (below).
> - **Player** (`Player.tsx`): one optional prop, `speakers`, passed to `mutedAt`.
> - **Session state:** `Snapshot.speakers` / `OpenProject.speakers` (optional).

## What changed
- **Merged `origin/main`** (168 commits). 10 conflicted files, all resolved by keeping both
  sides: main's multi-clip projects (F-62), undo many, topics, point-at-target, the LLM
  `history` argument and settings, next to Jonathan's speaker code. `uv.lock` was regenerated
  with `uv lock` (it adds only `sherpa-onnx` and `sherpa-onnx-core`), not hand-merged.
- **`project_diarization()`** (`modules/diarize.py`): the diarization in project time. For a
  multi-clip project whose clips play in another order than they were made in, it returns
  none, because the turns' times belong to the made-order video. Speaker mutes are then
  refused rather than landing on the wrong voice. The executor, the export route and
  `python -m vibe.render export --project` use it.
- **`GET /api/projects/{id}/speakers`:** cached only. Diarizing is still
  `python -m vibe.modules.diarize` (no button).
- **The export reply says who else went quiet:** each `also_silenced` stretch becomes an
  `issues` line, "muting a speaker also silenced someone talking over them (0:03.5–0:04)",
  in output time. Jonathan's gap 7.
- **The player previews speaker mutes:** the project loads its speaker turns when it opens, and
  `mutedAt` silences a speaker mute while that speaker talks, overlaps included, as the
  renderer does. Before this, the chat said "Muted speaker 2" and the player kept playing
  (Jonathan's gap 6). Without turns, a speaker mute plays unmuted, as before. The export
  refuses it then anyway.
- **Transcript lines are named by speaker:** "0:04.00 Speaker 2: Glad to be here.", by whoever
  talks most in the line. These are the numbers "mute speaker 2" takes. With no turns, the
  panel looks as before. Jonathan's gap 8.
- **"mute the man" asks for a speaker number:** "mute the man / him / her / the guy on the left
  / the host / the person talking" (verb, then a person word) with no speaker number gets
  *"I can't tell whose voice is whose from a description: speakers are numbered in the order
  they first talk. Say 'mute speaker 1' or 'mute speaker 2' … or 'mute 0:10 to 0:20' to
  silence everyone then."*
  - Before, the LLM got these requests. It can't hear voices, so its plan could only mute all
    the audio (silently muting everyone) or guess an id (refused by Jonathan's check).
  - On the templates-only path, they got "What should I mute? … or say 'mute the audio'",
    which pointed at muting everyone.
  - A request that also names a number ("mute the guy, speaker 2, he's loud") goes on as before.
- **Tests:**
  - backend: `/speakers` (200, 404, 503 with two cached results), the "also silenced" line,
    `project_diarization` for one video, made order, reordered and a removed clip, the
    person-mute question (8 phrasings, with the LLM never called), and one chat-to-export test
    on the stub backend (never diarized → refused and nothing muted; "mute the man" → asked;
    "mute speaker 3" → refused naming S1, S2; "mute speaker 2" → applied, then the export:
    speaker 2 silent, speaker 1 heard, the "also silenced" line);
  - frontend: `mutedAt` with turns (alone, overlap, nobody talking, outside the range, no
    turns), `speakerOf`, `TranscriptPanel` labels with and without turns, and `getSpeakers`
    (404 → null, 503 → error).
- **3 of Jonathan's tests changed:**
  - `FakeLlm.plan` in `test_speaker_templates.py` takes main's new `history` argument.
  - `test_cli_prints_the_cache_path_turns_and_talk_time` compares the path by parts, since it
    failed on Windows with `\`.
  - `test_an_llm_speaker_the_user_never_named_is_refused_then_asked` now says "make the man on
    the left quiet", because "mute the man on the left" is asked about before the LLM now. It
    still tests his unnamed-id check.

## How to check it
- **Backend** (Windows 11, from `backend/`, no GPU, no ffmpeg on PATH, diarization weights not
  downloaded): `uv run pytest -q` → **3394 passed, 10 skipped, 1 failed**. The failure is `test_settings.py::test_saved_settings_are_used_and_the_file_is_private`, a POSIX file-mode check that fails on `main` on Windows too. `ruff check` and
  `ruff format --check` are clean.
- **Frontend** (from `frontend/`): `npx tsc -b`, `npm run lint` (oxlint) clean,
  `npx vitest run` → **273 passed** (17 files).
- **Plans unchanged:** all 42 requests in `tests/agent/requests_draft.json` give exactly the
  same `plan_request` output as on `main` (compared on `VIBE_BACKEND=stub`, templates only).
- **In the app, no GPU** (`VIBE_BACKEND=stub`):
  1. Upload a clip about 10 s long.
  2. Copy `backend/tests/modules/diarization_two_speakers.json` to
     `<VIBE_DATA_DIR>/cache/<sha256>/speakers/fixture-00000000.json`. Its turns are S1 0.5–4.0,
     S2 3.5–6.0, S1 6.5–8.0, S2 8.0–9.5.
  3. Reopen the project (the turns load on open), transcribe, and see "Speaker N:" on the lines.
  4. Say "mute speaker 2": the player goes quiet during speaker 2's turns.
  5. Export: the reply's issues include the "also silenced" line for 3.5–4.0.
- **Real model:** Jonathan's steps (`uv sync --inexact --extra diarize`, download the two
  weights, `python -m vibe.modules.diarize clip.mp4`). Not rerun on this branch.

## Decisions made
- No new architecture-level decisions. **D-028 (sherpa-onnx + segmentation-3.0 + WeSpeaker) is
  still only Proposed** in Jonathan's research doc and is not in `docs/ARCHITECTURE.md`. It
  needs the team's call.
- In code: clips in another order use no diarization (refuse, don't shift turns). Muting a
  person by description is asked about before any model runs.

## Next steps
- **Model quality is the open problem** (Jonathan's real-clip findings): on his two phone
  clips the model heard one voice. Don't demo "mute speaker 2" on a real clip without checking
  the turns first (`python -m vibe.modules.diarize clip.mp4`). The stub fixture is the safe
  demo. Jonathan's next steps 1–5 (labeled clips, clean-up settings, other embeddings) stand.
- **No diarize button:** diarizing is CLI only. A `POST /speakers` like `/transcript` (503 on
  stub with nothing cached) plus a button is the next small step.
- **Transcript `Segment` has no `speaker` field:** its docstring says one "comes with F-32".
  The UI labels lines from `/speakers` instead, so the cached transcript's shape is unchanged.
- **Tool messages show raw ids:** "this video has no speaker 'S3' (speakers: S1, S2)". Saying
  "speaker 3" would read better in the chat.
- Multi-clip projects can only use speaker mutes in made order. Diarizing per clip and
  shifting the turns like `project_transcript` does would lift that.
- F-44's stale-preview check doesn't matter here: mutes apply directly, without a preview.

## Gotchas
- **Turns load when the project opens.** A video diarized from the CLI while the project is
  open shows speakers only after a reopen.
- **The person-word guard is a regex** (`_MUTE_A_PERSON` in `planner.py`): mute or silence,
  optionally "the / that / this" and one more word, then a person word (him, her, man, woman,
  guy, host…). "mute everything the man says" doesn't match and still goes to the LLM.
- Jonathan's gotchas all still apply: one diarization per video, ids `S1..Sn`, and delete
  `cache/<sha256>/speakers/` to redo.
