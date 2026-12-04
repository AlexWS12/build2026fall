---
author: alex
date: 2026-12-04
branch: alex/dry-run-3-backend
features: [F-22, F-52, F-60]
base: v0.6.0+ @ a46d2fa
head: (see the PR)
status: done
---

# Dry run 3, backend fixes: bugs 5, 7 and 8

Fixes three bugs from [the third demo dry run](2026-12-04-alex-demo-dry-run-3.md) ("(b) Bugs, ranked").

> **Heads-up:** no contract, schema, API route, tool name/argument or dependency change. `cut_range`, `cut_ranges` and `keep_range` now refuse a little more (below). Nothing under `frontend/` or `api/targets.py` was touched.

## What changed
- **Bug 5, "blur everyone except me"** (`agent/planner.py`, `_question_for`): the reply no longer says identity enrollment (F-52) "isn't built yet". It says keeping you visible by who you are works only in live mode for now, and that in the editor it can hide everyone, or everyone except a person it can describe ("blur everyone except the person in red").
  - I did **not** suggest "select a person and say 'blur everyone except them'": I checked, and with a selection that request (and "except this person", "but them", "except the selected one") gets the general "Who or what should I hide?" question. No template or tool masks everyone minus a selected track yet.
- **Bug 7, local planner with Ollama down** (`agent/planner.py`, `agent/providers.py`): new `LlmUnreachable(LlmError)`, raised by `OllamaProvider.complete` on `httpx.ConnectError` / `ConnectTimeout`. The reply is now "The local model (Ollama) isn't answering, so I couldn't plan that. Start it, or pick another planner in Settings. Meanwhile, try something like …". The clarify `reason` stays `"LLM call failed"`. Templates still run before the LLM, so "blur faces" plans as before with Ollama down. Other failures (HTTP errors, refusals, cloud providers) keep the old "try again" reply.
- **Bug 8, "cut the first half" on a photo** (`toolbox/tools.py`, `_check_cut_length`): in the toolbox, so chat, hand edits and the LLM all get it:
  - any cut or keep on a video shorter than 0.06 s (one frame, two at most; a photo's video is 0.033 s) is refused: "this video is only 0.0333s long (a single frame, like a photo), so there's nothing to cut".
  - a `cut_range` / `cut_ranges` range covering less than 1/60 s of the video is refused as "shorter than one frame, so it would cut nothing". An open end or an end past the video counts only up to the end; a range starting past the end is left to the existing past-the-end check.
  - The whole-video check runs first, so its message is unchanged (`test_photo_end_to_end` relies on it). `keep_range` checks only the video length: a sub-frame remainder ("keep 0:00 to 59.99" of 60 s) is cut as before.
- **Bug 11 leftover D** ("0:12 of source, 0:10 after cuts"): **skipped**. The text is built in `frontend/src/components/TimelineView.tsx`, not the backend, and `frontend/` is being changed on another branch.

## How to check it
```bash
cd backend
uv run pytest -q tests/toolbox/test_cut_too_short.py tests/agent/test_planner.py tests/agent/test_providers.py tests/agent/test_rule_templates.py
uv run pytest -q
uv run ruff check . && uv run ruff format --check .
```
New tests: `tests/toolbox/test_cut_too_short.py` (8), 2 in `test_planner.py`, 1 in `test_providers.py` (a real `OllamaProvider` against a closed local port, through `SchemaPlanner` and `plan_request`), and stronger assertions in `test_rule_templates.py`. With the source changes reverted, all the new bug 5 and bug 8 tests fail, and the bug 7 test files fail to import (`LlmUnreachable` missing).

Checked 2026-12-04, Windows 11, no GPU, stub backends: full backend suite **3770 passed, 10 skipped, 0 failed** (after rebasing on `a46d2fa`); ruff check and format clean.

## Not tested
- In the app: none of the three replies was checked in the UI, only through the planner, the toolbox and `explain_failure`.
- Ollama: only "nothing listening" on a closed port. A firewall that drops the connection (connect timeout) isn't tested, and neither is a running Ollama without the model pulled (that's an HTTP 404, so it still gets the old "try again" reply).
- The 1/60 s frame floor is a fixed constant: the toolbox doesn't know the video's frame rate. A sub-frame cut on a video under 60 fps that is longer than 1/60 s still goes through, as before.

## Next steps
- "Blur everyone except them" with a selection would need a template plus a tool step that subtracts the selected track from `find_objects`; worth it if the editor should cover "except me" before identity comes to the editor.
- Bug 11 D for whoever owns `TimelineView.tsx`.

**Review change:** `cut_ranges` refuses only when *every* range is shorter than a frame. Found ranges (cut the silences beside an earlier cut, cut by topic) can include one tiny piece, and that mustn't fail the whole request. `cut_range` and `keep_range` are unchanged from the fix above. Toolbox and agent tests: 1759 passed.
