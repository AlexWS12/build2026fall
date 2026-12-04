---
author: alex
date: 2026-11-30
branch: alex/fix-phrasings
features: [F-05, F-12, F-21]
base: v0.6.0
head: (see the PR)
status: ready for review
---

# Bug 4 from the demo dry runs: three phrasings that got a misleading question now plan (or ask the right thing)

From [2026-11-30-alex-demo-dry-run-2.md](2026-11-30-alex-demo-dry-run-2.md). The planner is Pablo's (F-05); done here on Alex's request before the freeze. No shared files: no tool names, arguments or routes change.

## What changed
- **`agent/timeparse.py`:**
  - "for 2 seconds starting at 0:03", "starting at 0:03 for 2 seconds" and "from 1:00 for 30 seconds" are ranges (0:03–0:05, …). Both the start and the length still need a unit or a clock time.
  - "at 0:05" alone now asks the right question: "An edit needs a stretch of time, not one moment: from 0:05 to when?…", instead of "Who or what should I hide?".
- **`agent/templates.py`, `normalize`:** a trailing "thanks" / "please" right after "says" / "said" is the word to find, not politeness, so "cut where he says thanks" reaches `find_speech`. "cut 0:10 to 0:20 thanks" still drops the "thanks".

## Not changed, on purpose
- "pixelate everyone from 5 to 10 seconds" still asks "Is '5' in seconds or minutes?". The existing tests (`test_bare_numbers_ask_seconds_or_minutes[10 to 20 minutes]`, the request set's "cut 10 to 20 minutes") make that a deliberate choice: "10 to 20 minutes" could mean 10 seconds. Say "from 5 seconds to 10 seconds" in the demo.

## How to check it
```bash
cd backend && uv run pytest -q tests/agent tests/toolbox tests/test_api_projects.py   # 894 passed
```
