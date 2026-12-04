---
author: alex
date: 2026-12-04
branch: claude/cut-silences-e8bc4e
features: [F-23]
base: untagged @ 00fa022
head: 1c34922
status: ready for review
---

# F-23: "cut the silences" / "remove the dead air" (cut by sound level)

> **Shared files changed, heads-up needed:**
> - **Toolbox:** a new query tool, `find_silences(min_seconds?, threshold_db?, time_range?)`, returning `time_ranges` (`toolbox/silence.py`, `registry.py`). `ToolContext` gets a new optional field, `loudness` (a `Loudness` protocol and a `LoudnessError`, `context.py`). No existing tool or argument changed.
> - **Planner:** new template phrases, matched only before the generic "cut …" template. Every request in `requests_draft.json`, the runbooks and the tests plans exactly as on `main` (see Results).
> - **Analysis cache:** a new kind, `loudness` (`cache/<sha256>/loudness/rms-20ms-<digest>.json`).
> - **`docs/ARCHITECTURE.md`:** D-034 (Proposed). D-033 is taken by the F-55 branch; renumber if needed when merging.
>
> No contract, API route or dependency changes. **Feature freeze:** this is a new feature, so it merges only if the sprint lead says yes.

## What changed
- **`find_silences`** returns the source-time ranges where nobody is heard, for `cut_ranges`.
  - Levels come from `ToolContext.loudness`: one dBFS value per 20 ms hop. The toolbox stays pure Python (the "no numpy or av when planning" test still passes).
  - **Quiet** means below a threshold set from the clip's own levels: 35% of the way from its quietest 5% up to its loudest 5%, and never more than 35 dB under the loud level. So a noisy room and a studio both work.
  - A sound under 0.1 s inside a pause (a click) doesn't end it.
  - With a transcript (F-31), every word, padded by 0.15 s, is kept even when it's quiet.
  - 0.15 s of quiet stays beside the words. At the very start or end of the video there are no words, so none is kept there.
  - A pause is measured as the user sees the video now. Time already cut is left out first, so the quiet either side of an earlier cut counts as one pause, and is cut as the pieces either side.
  - These numbers are not measured; they are `shortcut:` constants at the top of `toolbox/silence.py`.
- **Refusals.** It refuses with a plain reason, and never cuts on a guess, when:
  - nothing can listen to the video;
  - the video has no sound ("couldn't listen to this video: it has no sound");
  - everything is silent ("nothing can be heard in this video, so all of it is silent; I won't cut the whole video");
  - the sound never drops (music or noise all through);
  - no pause is long enough (the reply suggests a shorter length);
  - what's left after earlier cuts is all silence.
- **`vibe/modules/loudness.py`** measures the levels with numpy: mono RMS at 16 kHz from `iter_audio_chunks`, one decimal.
  - It runs only when `find_silences` asks (`ProjectLoudness` is lazy), so no other request decodes audio.
  - It caches per video. A cache file in another shape raises and names the file; it is never replaced silently.
  - A multi-clip project (F-62) puts each clip's levels where the clip plays now; a clip without sound (a photo) is silence.
  - It is deterministic signal maths, so there are no `stub` / `local` / `remote` tiers: it runs the same on every machine and needs no GPU.
- **Executor:** `execute_plan(..., loudness=)`; `execute_request` passes `ProjectLoudness(storage, project, state)`.
- **Reply:** "Cut 2 silent parts, pauses of 1 s or more (0:02.2–0:03.8, 0:10.2–0:12.8)." Times are on-screen, after earlier cuts, as in F-22's reply. The listed times are what is cut, so each is a little shorter than its pause.
- **Templates:** these plan `find_silences` and then `cut_ranges`, so they are always previewed (F-44):
  - verbs: cut / remove / delete / trim / get rid of / take out / skip / drop (+ "out");
  - nouns: (all / every) (the) (long / awkward / empty) silences, pauses, dead air, dead space; silent or quiet parts, bits, sections, moments, stretches, spots, gaps, pauses; gaps in the audio, speech or conversation; (the parts) where nobody talks / no one is speaking / nobody says anything;
  - an optional length: "longer than 2 seconds", "over 1.5 s", "that are longer than 2s", "at least three seconds long", "of 3 seconds or more", "longer than half a second", "longer than a second". Outside 0.2–600 s it is asked about, never clamped;
  - an optional time after it: "in the first half", "from 0:10 to 0:30", "in the second clip".
  - These are untimed like "blur faces", so "cut the silences and blur faces" plans both with no time question. "cut the silences and mute 0:10 to 0:20" is asked about, like any mix of timed and untimed parts.
  - Not taken: "silence the first 5 seconds" (still a mute), bare "gaps" ("remove the gaps between clips"), and "mute the silences".
- **CLI:** `python -m vibe.toolbox find_silences --video <file> --args '{"min_seconds": 2}'`.
- **`requests_draft.json`:** two new entries ("cut the silences", "cut the pauses longer than 2 seconds").

## How to check it
```
cd backend
uv run pytest tests/toolbox/test_find_silences.py tests/agent/test_silence_templates.py tests/agent/test_silence_replies.py tests/modules/test_loudness.py tests/test_api_silences.py -q
uv run python -m vibe.toolbox find_silences --video <any clip with talking>
```
In the app, on any clip with talking and pauses, type "cut the silences" or "cut the pauses longer than 2 seconds". The reply is a preview with the new length. Accept applies it, and one Undo brings every part back.

## Results
- **Tests:** `uv run pytest --ignore=tests/benchmark -q` at `1c34922` (Windows 11, no GPU): 3,246 passed, 8 skipped, 1 failed. The failure, `test_settings.py::test_saved_settings_are_used_and_the_file_is_private`, checks a POSIX `0o600` file mode and fails the same way on a clean `00fa022`, so it isn't from this branch. The 104 tests in the new F-23 files (toolbox, templates, replies, loudness, API end to end with export) all pass. `ruff check` and `ruff format --check` are clean.
- **No regressions in planning:** every request in `requests_draft.json`, every backticked phrase in `docs/handoffs/` (the demo runbooks included), and every short string literal in `backend/tests` was planned with `plan_request` (templates only, with and without a selection) on `main` (`00fa022`) and on this branch. All 5,121 texts plan identically. The only difference is the LLM planner's prompt, which now lists one more tool, so requests that fall to the LLM can plan differently there. That was not tested (no model run).
- **A synthetic voice, not a real recording:** a 24 s Windows TTS clip with 2.5 s, 1.2 s, 0.4 s and 3 s breaks.
  - With the CLI at the default 1 s: 3 parts (2.83–5.93, 9.61–11.45, 18.37–22.05). The TTS adds its own gaps at sentence ends.
  - The same clip with pink noise added at about -30 dBFS gave the same 3 parts, within 0.1 s.
  - At 0.5 s it also takes the 0.4 s break plus the gaps around it.
- **Not tested:**
  - a real recording (a room, a webcam microphone, music under speech);
  - the full chat flow in the browser (the API tests cover request, preview, accept, export and undo through the routes);
  - very long clips (the levels are a list of 50 numbers a second, handled in pure Python).

## Decisions made
- **D-034 (Proposed):** pauses come from the sound's levels, with the transcript only keeping words; a lazy `ToolContext.loudness`; analysis kind `loudness`; no backend tiers. Transcript gaps alone would cut music, laughter and any sound that isn't words, and Whisper's word times drift into silence.
- **New feature ID F-23** (the next free one in "Cuts"), status `in review`.
- **The brief proposed "prefer transcript gaps when there's a transcript".** Changed to "levels first, transcript keeps words", for the reason in D-034: it cuts less whenever the two disagree.

## Next steps
- The sprint lead decides whether F-23 goes in during the freeze. Then rename the branch to `alex/f23-cut-silences` when pushing, if wanted.
- Try it on the demo clip and a real webcam recording; tune `THRESHOLD_SHARE`, `THRESHOLD_DROP_DB` and `SILENCE_PAD_S` if it cuts breaths or word tails.
- Later: "shorten the pauses to half a second" (keep part of each pause instead of cutting it), and "mute the background between sentences".

## Gotchas
- **The listed times are the cut, not the pause.** A 2 s pause shows as about 1.7 s (0.15 s kept on each side), and `clock()` rounds to tenths. Don't "fix" the reply to show the pause.
- **Quiet speech under the threshold** is protected only when there's a transcript. Without one, a whisper in a long pause can be cut. The preview is there for that.
- **The loud level is the 95th percentile.** A clip with sound in under 5% of it reads as "the sound never drops" or "nothing can be heard", and nothing is cut.
