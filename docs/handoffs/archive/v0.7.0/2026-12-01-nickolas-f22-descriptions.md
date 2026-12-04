---
author: nickolas
date: 2026-12-01
branch: nickolas/f22-descriptions
features: [F-22, F-13]
base: v0.6.0 @ d30bf31
head: (see the PR)
status: ready for review
---

# F-22: "cut every part with the person in red" cuts only the parts with people who surely match

> **Shared files changed, heads-up needed:**
> - **Toolbox:** `find_on_screen` takes an optional `description`, and its result has a new `left_out_unsure` count (`toolbox/tools.py`, `registry.py`). Without a description it behaves exactly as before, so existing plans and the LLM's other tools are unchanged.
>
> No contract, API route or dependency changes. **Feature freeze:** this is a feature, so it merges only if the sprint lead says yes.

Picks up the first "later" item in [paulallain's F-22 entry](2026-12-01-paulallain-f22-cut-by-content.md) ("descriptions via F-13 … with unsure items left out"). It's stacked on [my F-22 end-to-end tests](2026-12-01-nickolas-f22-end-to-end-tests.md), whose test file it extends.

## What changed
- **`find_on_screen(label, description?)`:** with a description, only the tracks the F-13 judge surely says match count. Masks are different: they take unsure tracks too (privacy fails closed). A cut removes footage, so like the uncertain-keyframe rule in D-030, it doesn't rest on a guess.
  - Unsure tracks (an `unsure` verdict, or no answer) stay in the video and are counted in `left_out_unsure`.
  - **Refusals, plain words, nothing cut:**
    - nobody surely matches but some might: "no person surely matches 'in red' (1 might), and a cut only takes sure matches";
    - nobody matches: "no person in red was seen on screen";
    - no judge: "nothing here can look at the video";
    - the judge can't look: "couldn't check 'in red': …".
  - Hand-drawn tracks are neither judged nor cut, as before. The label is checked before anything is judged.
- **Planner (`agent/templates.py`):** these now plan `find_on_screen {label: person, description}` followed by `cut_ranges`:
  - "cut/remove (every/all) (the) part(s)/scene(s)/… with/where/showing (a/the) person/people <description> (appears/is on screen/shows up)"
  - "cut wherever the person <description> appears"
  - A description starts with in / wearing / with / dressed in.
  - **Shared check:** the description passes the same test masks use, moved into one helper (`_is_description`). That refuses places ("on the left"), times, negations, a second target, and nothing to look for.
  - **People only,** like masks: "the dog in red" still falls through.
  - **"only if sure"** is accepted and dropped, since a cut is sure-only anyway.
  - Everything that planned before plans the same.
- **Reply (`agent/describe.py`):** "Cut 2 parts where the person in red is on screen (0:04–0:09, 0:20–0:22)." When some were unsure, it adds " Left in 1 person who might also be in red."
- **Tests:**
  - 8 tool tests (`tests/toolbox/test_find_on_screen.py`): sure only, what's judged, hand-drawn tracks, each refusal, no description means no judge.
  - 17 template cases (`tests/agent/test_onscreen_templates.py`).
  - 4 reply tests (`tests/agent/test_describe.py`).
  - 2 end-to-end tests (`tests/test_api_onscreen.py`). A clip has a red "person" at 1–3 s and a blue one at 5–7 s, analysed through the app's Analyse route with two stub color detectors, with "in red" checked by the app's stub color judge. The red part is cut, the export has **no frame with red and every frame with blue**, and "the person in green" cuts nothing.

## How to check it
```bash
cd backend && VIBE_BACKEND=stub uv run pytest -q --ignore=tests/benchmark   # 2567 passed, 108 skipped
```
Run on Windows 11 on top of `d30bf31` (no PyTorch or OpenCV extras here, hence the skips). `ruff check` and `ruff format --check` are clean.

**The tests can fail:** with the description ignored in the tool, 9 tests fail, both end-to-end ones included. Checked, then restored.

Seen in the app's API (one test run): "Cut the part where the person in red is on screen (0:00.8–0:03). Nothing is changed until you apply it." and "I couldn't do that: no person in green was seen on screen. Nothing was changed."

**Not tested:**
- a real VLM judge (`local` / `remote`) or real footage;
- the browser.

## Decisions made
- **Cuts by description take sure matches only.** Unsure tracks are left in and counted, which is the opposite of masks. It follows D-030's "no cut rests on a guess" and Paul's next step. It isn't in the decisions log yet: worth adding as a line to D-030 if the team agrees.

## Next steps
- Post the toolbox heads-up, and ask Alex about the freeze.
- Paul owns the F-22 roadmap row. It could mention descriptions once this merges.
- **Not covered:**
  - "everyone except the person in red" for cuts (a negation, so it's asked about);
  - descriptions for things other than people;
  - "keep only the parts with X";
  - "mute where X is on screen".

## Gotchas
- **`left_out_unsure` counts tracks, not people.** One person split into two track fragments counts twice ("Left in 2 people…"). Stitching (F-10b) makes that rarer, not impossible.
- **The end-to-end test switches backends.** It analyses on `local`, so the stub detectors run, then switches back to `stub` so "in red" goes to the color judge and not to a VLM.
