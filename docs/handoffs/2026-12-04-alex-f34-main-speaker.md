---
author: alex
date: 2026-12-04
branch: alex/f34-main-speaker
features: [F-34, F-32]
base: untagged @ b174818
head: see the branch's last commit
status: ready for review
---

# F-34 phase B: "keep only the main speaker" and "mute everyone except speaker 1", built from F-32's mutes, stub-tested only

Phase B was the part of F-34 not built ([Nickolas's entry](2026-11-30-nickolas-f34-review-nits.md)
said it needed F-32). F-32 is merged now ([my F-32 entry](2026-12-04-alex-f32-diarization.md),
[Jonathan's](2026-11-30-jonathan-f32-diarization.md)), so this composes it: **no new tool, no
contract change, no new route.** The request becomes one `mute(speaker=…)` per other speaker,
all in one request, so it's one undo step, the player previews it and the export's "also
silenced" line covers it, like any "mute speaker N".

> **Shared files touched: post a heads-up before the PR.** No contract, tool, route or
> dependency change; `schema_version` stays 1 and `openapi.json` is unchanged.
> - **Planner** (`agent/planner.py`, pablo's area): `plan_request` gains an optional keyword
>   `speakers=` (a function that loads the video's speaker turns). Callers that don't pass it
>   work as before; a keep-one-speaker request then gets the "no speaker turns" question.
> - **Reply wording** (`agent/describe.py`): a keep-one-speaker plan gets one sentence (below).
> - **API** (`api/projects.py`): the requests route passes `speakers=` (the same
>   `project_diarization` the executor and export use). Nothing else changes there.

## What changed
- **`agent/speakers.py` (new):** reads the request, picks who to keep, builds the plan.
  - **Phrasings:** "keep only / only keep / just keep / keep … only" + a target, or "mute /
    silence everyone / everybody / all the (other) speakers / the others (else)" + "except /
    but / other than / apart from / besides / who isn't" + a target. Targets: "the main /
    primary / dominant speaker or voice", "the person who talks the most", "whoever talks the
    most", or a number ("speaker 1", "speaker two", "speaker #3", "s2"). "'s voice" and "only"
    after are fine. Checked before the templates and the LLM, since neither can hear who talks.
  - **The main speaker** is the one with the most talk time in the diarization, over the
    whole video (overlapped time counts for each speaker in it, as `talk_seconds` does).
  - **The reply** says who and why: *"Speaker 2 talks the most (40 s); I muted speakers 1 and
    3."* or, named, *"Kept speaker 1 (5 s of talk); I muted speaker 2."* Built from the mute
    steps that ran, so it never names a mute that wasn't written.
  - **Overlap is said, not hidden:** when the kept speaker talks at the same time as someone
    else, the reply adds *"Where someone talks at the same time as speaker 1 (0.5 s in all),
    speaker 1 is muted too: muting a speaker silences everything said then."* (F-32's existing
    fail-closed behaviour; the export's "also silenced" issue lists the stretches.)
  - **Asked instead of applied (nothing written):**
    - no speaker turns: says how to get them (`python -m vibe.modules.diarize`, CLI only, as
      F-32 left it), and that "mute 0:10 to 0:20" works meanwhile;
    - one speaker: "Only one voice talks in this video (speaker 1), so there's no one else to
      mute.";
    - **a tie or near tie** for the most talk (less than 0.5 s or 5 % apart,
      `TOO_CLOSE_SECONDS` / `TOO_CLOSE_SHARE`): names them and their times and asks which, e.g.
      "say 'mute everyone except speaker 1' or 'mute everyone except speaker 2'". The near-tie
      margin is my call, not measured: turns are rough (F-32), so a 0.2 s lead isn't a main
      speaker;
    - a number the video lacks: "This video has no speaker 4, only speakers 1, 2 and 3.";
    - **a description** ("only keep her voice", "mute everyone except the host", "… except
      me"): asked, like "mute the man" is, since nothing maps voices to people;
    - **a time or a second edit** ("… for the first half", "… and blur faces"): asked; it says
      to mute the others by number for part of the video.
  - `KeepSpeakerPlan` is a `Plan` subclass with three fields for the reply (`kept`, `lead`,
    `overlap_seconds`), so validation, the executor and undo treat it as any plan.
- **Preview (F-44):** not previewed. `HEAVY_TOOLS` previews cuts, keeps and generated looks;
  mutes (time or speaker) apply at once and the player plays them, so this does the same.
- **Unchanged:** "keep only the voices" (phase A, `isolate_voice`), "mute speaker 2", "mute
  the audio", "keep only 0:10 to 0:20", "mute everyone" (still asked what to mute). The turns
  are only read for a keep-one-speaker request (a test fails if they're read for others).

## How to check it
- **Backend** (Windows 11, from `backend/`, `VIBE_BACKEND=stub`, no GPU, ffmpeg 8.0.1 on PATH,
  diarization weights not downloaded), exactly CI's steps:
  - `uv run ruff check` → clean; `uv run ruff format --check` → clean;
  - `uv run pytest` → **3839 passed, 10 skipped** (65 of them new: 62 planner/executor, 3 API).
  - New: `tests/agent/test_keep_speaker.py` (phrasings, the pick incl. tie, near tie, single
    speaker, no turns, unknown number, execute + reply + undo, a diarization that changed
    since planning) and `tests/test_api_keep_speaker.py` (through `POST …/requests`: never
    diarized → asked; three speakers → two mutes, one history entry, one undo clears both;
    "only keep her voice" asked; "mute everyone but speaker 1" → export with speaker 2 silent,
    speaker 1 heard, the overlap in the reply and in the export's issues; a tie → nothing
    written).
- **Frontend:** not touched.
- **In the app, no GPU:** as in my F-32 entry, copy `backend/tests/modules/
  diarization_two_speakers.json` to `<VIBE_DATA_DIR>/cache/<sha256>/speakers/
  fixture-00000000.json` for a ~10 s clip, reopen, then say "keep only the main speaker":
  *"Speaker 1 talks the most (5 s); I muted speaker 2. Where someone talks …"*. Not clicked
  through in the browser on this branch.

## What's not done / honest limits
- **Stub-tested only.** No real clip was diarized on this branch. Per F-32's notes the local
  model **under-splits** real clips (Jonathan's two phone clips came out as one voice). On such
  a clip this replies "only one voice … no one else to mute", which is safe but useless. When
  it splits wrongly, "the main speaker" is whichever cluster is biggest, and the mutes land on
  the model's turns, gap-filling and all. Check the turns first
  (`python -m vibe.modules.diarize clip.mp4`) before demoing on a real clip.
- **Talk time is over the whole source video**, cuts included. After cutting most of one
  speaker out, "the main speaker" can be someone who talks less in what's left. Counting only
  the uncut time is a small follow-up (the state's cuts are at hand in the API).
- **An earlier mute of the kept speaker stays.** "mute speaker 1", then "keep only speaker 1",
  leaves everyone muted; the reply doesn't warn.
- **Whole video only.** "keep only the main speaker for the first half" is asked about.
  Allowing a time needs the others filtered to those who talk in that range (the mute tool
  refuses a speaker who doesn't), which the planner can't see after a screen-time conversion.
- Multi-clip projects in a new order have no diarization (F-32), so they get the "no speaker
  turns" question.

## Decisions made
None at the architecture level. In code: the main speaker is the most talk time, near ties are
asked, and keep-one-speaker requests are read before the templates and the LLM.

## Next steps
- Try it on a labelled real clip once F-32's model splits speakers (F-32's next steps 1–3).
- Count talk time on the uncut timeline; warn when the kept speaker is already muted.
- A diarize button (F-32's next step) would let the "no speaker turns" reply point at it.
