---
author: alex
date: 2026-12-04
branch: claude/f55-live-rules-from-chat-c15504
features: [F-55]
base: untagged @ 00fa022
head: ec80f45
status: ready for review
---

# F-55: change a live run's rules mid-stream from chat (`--watch` + `vibe.live say`)

Builds on [F-53](2026-11-30-paulallain-f53-live-pipeline.md), [F-54](2026-11-30-paulallain-f54-virtual-camera.md), [F-52](2026-11-30-eduardo-f52-identity.md) and [F-51](2026-11-30-pablo-f51-standing-rules.md).

> **Shared files changed, heads-up needed:**
> - **Toolbox arguments:** `add_rule` gets an optional `except_identities` (a list of enrolled identity ids, default empty) in `toolbox/tools.py`. Additive: every existing call and plan is unchanged, and the contract's `Rule` already had the field (no contract change, no `schema_version` bump). The planner LLM's tool schema shows the new field.
> - **`live/realtime.py`:** `run_realtime` takes an optional `between_frames` hook. `live/pipeline.py`: a read-only `newest_t` property.
> - **`docs/ARCHITECTURE.md`:** an F-55 bullet under "Live mode" and **D-033 (Proposed)**. Another branch may take D-033 first; renumber on merge if so.
> - Not touched: `agent/templates.py`, the contract, the API, the frontend, dependencies.

## What changed
- **The channel is the timeline file the run started with (D-033).** No socket, no new dependency.
  - `python -m vibe.live SOURCE --log rules.jsonl --watch ...`: the run polls `rules.jsonl` every 0.25 s and applies a good new version between two frames. The file may not exist yet (no rules until the first `say`). Without `--watch` nothing changes: the file is read once, as before.
  - `python -m vibe.live say "always blur faces" --log rules.jsonl` (another terminal) is the chat. It runs `plan_request` (templates only, no LLM) and the toolbox (`add_rule`, `remove_rule`, `undo`, `redo`) on a copy of the log, checks the result with `check_live_rules`, and replaces the file in one step (temporary file + rename, with a lock file so two `say`s can't overwrite each other). It prints the reply. Exit 0: rules changed; 1: answered without a change (a question or a refusal); 2: bad input.
  - A one-off request ("blur faces") is retried as a standing rule ("always blur faces"), since a stream has nothing else to edit. Anything that isn't a rule change (cuts, mutes) is refused with what to say instead.
  - **"Everyone except me":** "make sure only I am visible, blur everyone else", "always blur everyone except me", "only I am visible" and the like become `add_rule(person, blur, except_identities=[<the run's --identity>])`. It needs a run started with `--identity`; otherwise `say` says so and changes nothing. This is a small step in `say` in front of the normal planner (strip "except me", plan the rest, add the identity), so `agent/templates.py` is untouched.
  - A watching run leaves `rules.jsonl.live.json` (its detector labels and `--identity`) so `say` can check a request before writing it, and removes it at the end. With no run watching, `say` needs `--detectors` (and `--identity` for "except me") and the rules apply when a run starts.
- **Fail closed during a change (`live/control.py`):**
  - The new rule set is parsed, checked and its renderer built on the watcher thread. The main thread only swaps a reference between two frames, so every frame is drawn under one whole rule set: no gap.
  - A frame that entered the pipeline before a change is drawn with the rules of every version from its own to the current one, merged by rule (a rule both have is drawn once). So an **added** rule covers frames already in the delay buffer at once, and a **removed** rule keeps covering every frame that entered before the removal. Every effect hides, so the merge is never less strict than either.
  - **Refused, old rules kept** (logged once per file version): a file that doesn't parse, a log that isn't the current one with ops added at the end (a truncated read, a hand edit, another file), anything `check_live_rules` refuses (cuts, mutes, masks on track ids, a rule no configured detector can find).
  - The watcher reads a new version only once it has held still for one poll, and drops a read if the file changed meanwhile.
- **CLI summary** adds `rule changes: N applied, M refused; rules at the end: ...` with `--watch`.

## How to check it
Tests (no GPU, no camera):
```
cd backend
uv run pytest tests/live/test_rule_changes.py -q
```

Demo with no camera, on any machine: a generated clip of a red square, which the stub detector calls a "person". Terminal 1 makes the clip, then plays it as a looping camera and records what goes out:
```
cd backend
uv run python -c "import numpy as np; from vibe.live.sink import FileSink; s = FileSink('square.mp4', fps=30, size=(160, 120)); [s.write(np.pad(np.full((20, 20, 3), (255, 0, 0), np.uint8), ((40, 60), (10, 130), (0, 0)), constant_values=128), i / 30) for i in range(60)]; s.close()"
uv run python -m vibe.live square.mp4 --log rules.jsonl --watch --detectors stub:color=red --realtime --loop --max-seconds 60 -o out.mp4
```
Terminal 2, while it runs:
```
cd backend
uv run python -m vibe.live say "always black box people" --log rules.jsonl
uv run python -m vibe.live say "stop boxing people" --log rules.jsonl
uv run python -m vibe.live say "undo" --log rules.jsonl
```
Terminal 1 prints `live rules: new rules read ...` and `live rules changed: box person (was: no rules)` for each.

Real demo (webcam into OBS, as in F-54), with an enrolled identity (F-52):
```
cd backend
uv run python -m vibe.modules.identity enroll webcam:<name> --id id_me
uv run python -m vibe.live webcam:<name> --log rules.jsonl --watch --identity id_me --detectors tv-frcnn-mobile --detectors "yunet:weights=@yunet,threshold=0.6,grow=2.2" --every 3 --delay 1.0 --sink vcam
```
then, in another terminal:
```
uv run python -m vibe.live say "make sure only I am visible, blur everyone else" --log rules.jsonl
uv run python -m vibe.live say "always blur faces" --log rules.jsonl
uv run python -m vibe.live say "stop blurring people" --log rules.jsonl
```
Start the run with every detector a rule may need: a rule for a label no detector finds is refused (restart to add one).

## Results
- **Tests:** `uv run pytest -q` in `backend/`: 3261 passed, 9 skipped, 1 failed (Windows 11). The failure is `tests/test_settings.py::test_saved_settings_are_used_and_the_file_is_private`, a POSIX file-mode check (mode 600) that Windows doesn't honour. This branch doesn't touch that file. It also failed in an earlier full run made before the toolbox change; it wasn't run on main. `ruff check` and `ruff format --check` are clean. New: `tests/live/test_rule_changes.py` (42 tests), and `tests/toolbox/test_rule_tools.py` now tests `except_identities` instead of refusing it.
- **The real CLI, by hand** (the no-camera demo above, scripted: the run in one process, `say` from another at 2.5 s, 5.0 s and 6.0 s of wall time, 9 s run). The run applied 2 changes and refused none: "always black box people", then "stop boxing people". `say` refused "cut the first 5 seconds" (exit 1) without touching the file. Read back from `out.mp4` frame by frame:
  - the square shows from 0 to 1.87 s, the box starts at 1.87 s and covers every frame to 5.5 s, and the square shows again after that;
  - the box starts about a second of stream time before the request (frames already in the 1 s buffer got the new rule);
  - after the removal, frames already in the buffer stayed boxed.
  The hardware was AMD Zen 5 / RTX 5070 / Windows 11, with the stub detector, so this says nothing about speed.
- **Not tested:** a real webcam, OBS, and the real detectors with `--watch` (only the stub detector and a generated clip). The SFace identity path with "except me" is tested only through the rule written to the file; the masking of an enrolled person is F-52's, unchanged. Not run on the RTX 5070. No timing numbers: the "about half a second" for a change to show is the two 0.25 s polls by design, not measured.

## Decisions made
- D-033 (Proposed): the file as the channel, the merge for held frames, refusals keep the old rules.
- `say` uses the templates only, no planner LLM: deterministic, offline, and no per-project cloud opt-in to decide for a live run (D-031).

## Next steps
- A chat box in the web app bound to a live run (it can write the same file through the same checks).
- The planner LLM in `say`, behind the same Settings choice as the app (D-031).
- Offline "everyone except me" in the app needs identity offline (F-52's next step).
- The stale planner question "Keeping you visible needs identity enrollment (F-52), which isn't built yet" (`agent/planner.py`) is still what the app says offline; it's right for the app, wrong about F-52 in general.
