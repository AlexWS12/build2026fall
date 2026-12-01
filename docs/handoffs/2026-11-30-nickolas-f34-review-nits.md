---
author: nickolas
date: 2026-11-30
branch: nickolas/f34-review-nits
features: [F-34, F-05]
base: v0.6.0 @ c80c119
head: (see the PR)
status: ready for review
---

# F-34: Eduardo's review nits from #41 are fixed. A sound word after "mute" or "blur" no longer gets the noise question, and two filters over one time phrase merge into one

The F-34 card went back to In Progress on Trello with no note. The open items in writing were Eduardo's nits on #41, listed in my [F-34 handoff](archive/v0.6.0/2026-11-21-nickolas-f34-isolate-voice.md) under next steps, so this branch fixes those. It also adds tests around F-34's request side. No shared files: no tool names, arguments, routes or contract changes. These are bug fixes, so they fit the freeze.

## What changed
- **`agent/planner.py`, `_question_for`:** a sound word ("typing", "fan", "clicks", …) only gets "When should I reduce the noise?" when the verb isn't a visual or mute verb.
  - "blur the ceiling fan" gets the usual "Who or what should I hide?".
  - "mute the typing" gets a new question: muting silences voices too, so say "remove the typing" to keep the voices, or "mute 0:10 to 0:20".
  - "… and keep the voices for the first half" asks the keep-the-voices-or-keep-that-part question, instead of the noise one.
- **`agent/templates.py`:**
  - **"sounds":** a bare "sounds" is no longer a click word, so "mute the sounds from 0:10" gets the mute question. "background sounds" still plans `isolate_voice`, now as its own case in `_sounds`.
  - **Repeated time phrase:** `time_arg` reuses an earlier `resolve_time` step for the same phrase. "reduce the noise for the first half and isolate the voices for the first half" is now one `isolate_voice`. Before, it was `denoise` and `isolate_voice` run one after the other. A side effect: "blur faces for the first half and mute the first half" has one `resolve_time` step, not two, and the plan still validates (tested).
- **Tests:** 8 for the fixes, all checked to fail on the old code. There are also tests for the sound phrasings (every verb and suffix, the merge order, exact repeats, mixed times), the reply for a merged request, and three API tests:
  - "remove the finger tapping and the computer fans" writes one `isolate_voice` span and exports a playable file.
  - The same-phrase merge writes only `isolate_voice` through the route.
  - An `isolate_voice` export on `local` / `remote` is a 422 that names the filter.

## How to check it
```bash
cd backend && VIBE_BACKEND=stub uv run pytest -q --ignore=tests/benchmark   # 2004 passed, 99 skipped
```
Run on Windows 11, rebased on `c80c119`. The new API tests run here (exports go through PyAV); they aren't skipped. In the app: type "mute the typing" or "blur the ceiling fan" and read the question.

## Decisions made
None.

## Next steps
- **`isolate_voice` in the benchmark harness:** Eduardo asked for this on #41, so any dB figure comes from a script. Not done. It's a new harness case, not a bug fix.
- Phase B (keep only the main speaker) needs F-32. Alex said on #69 that the demo is the end of the project, so it likely won't happen.

## Gotchas
- **Not covered:** "remove the noise … and keep the voices for the first half" still gets a question, not a plan. That's on purpose: with a time, "keep the voices" may mean keep only that part (the "should fix" on #41).
- **Not tested:** audio by ear. The stub isolator runs in the export, but nobody listened to it on this branch.
