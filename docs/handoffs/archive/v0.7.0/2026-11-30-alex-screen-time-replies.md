---
author: alex
date: 2026-11-30
branch: alex/fix-screen-time-replies
features: [F-21, F-40]
base: v0.6.0
head: (see the PR)
status: ready for review
---

# Bug 3, part 1: after a cut, "mute where he says X" replies in on-screen time

From [2026-11-30-alex-demo-dry-run-2.md](2026-11-30-alex-demo-dry-run-2.md). No shared files.

## What changed
- **`agent/execute.py`:** a step's reported range that came from another step in source time (`find_speech`'s result) is reported in on-screen time (`ScreenTime.to_screen`), so the chat's reply matches what the user typed and sees. What's written to the timeline is unchanged (source time, as the contract wants).
- **Test:** `test_a_spoken_range_is_reported_in_on_screen_time_after_a_cut` (fails on the old code: "Muted 0:13…" instead of "Muted 0:09…").

## Still open (bug 3, part 2)
- The timeline ruler and the Mutes/Cuts lanes are drawn in **source** time, and the export's spots to check give source times. A source/on-screen toggle for the ruler is already a next step in luis's trim-handles handoff. Until then, in the demo, do the mutes before any cut (runbook).

## How to check it
```bash
cd backend && uv run pytest -q tests/agent tests/toolbox tests/test_api_projects.py tests/test_api_preview.py   # 932 passed
```
