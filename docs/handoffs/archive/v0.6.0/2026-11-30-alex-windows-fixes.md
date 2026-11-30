---
author: alex
date: 2026-11-30
branch: claude/windows-and-doctor-fixes-ca0535
features: [F-08, F-09]
base: v0.4.0 @ 50c216d
head: 23255b4
status: ready for review
---

# Windows fixes: root `npm install`, `doctor` tier for a 12 GB card, backend tests collect and pass on Windows

> **Shared files changed** (`HANDOFF.md`, "Shared files"), so post a heads-up in the team chat before merging. Suggested message:
>
> *Heads-up: PR "Windows fixes" changes the root `package.json` postinstall to `cd frontend && npm install` (root `npm install` looped and failed on Windows). It also touches Eduardo's `doctor` (F-08: a 12 GB card that reports 11.9 GB is now tier 2, with 0.5 GB of slack) and the benchmark's `offline.py` (F-09: `resource` is imported lazily, so `pytest` collects on Windows and peak memory shows "-" there). Two POSIX-permission tests are now portable. No contract, toolbox or API changes.*
>
> No open PR touches these files (checked #47 and #49).

## What changed
- **Root `npm install` works on Windows.** `"postinstall": "npm --prefix frontend install"` re-ran the *root* install on Windows (each nested npm still had the repo root as its path), nesting until it failed with EPERM cleanup errors. It is now `"cd frontend && npm install"`, which works in cmd.exe and sh. CI is unaffected: both workflows run in `backend/` or `frontend/` and never run the root install.
- **`doctor` (F-08):** `tier()` compares against `TIER2_MIN_VRAM_GB - VRAM_TOLERANCE_GB` (12.0 − 0.5), because nvidia-smi reports a 12 GB RTX 5070 as 11.9 GB (the F-50 spike, [2026-11-15-nickolas-f50-live-spike.md](2026-11-15-nickolas-f50-live-spike.md)). Tests: 11.9 GB is tier 2, a 7.8 GB card stays tier 1.
- **Benchmark (F-09):** `vibe/benchmark/offline.py` imported the Unix-only `resource` at module level, so `pytest` couldn't collect `tests/benchmark` on Windows. It's imported inside `_peak_rss_mb()` now; on Windows that returns `None`, so `RunRow.peak_rss_mb` is `None` and the offline report's peak-memory column shows `-`. Everything else in the bake-off (timings, frames, tracks) still works. The test asserts `None` on Windows and `> 0` elsewhere.
- **The Windows-only test failures:**
  - `test_toolbox_cli::test_writing_keeps_the_timeline_permissions` assumed POSIX mode bits (Windows has only a read-only flag, so `chmod(0o644)` reads back `0o666`). Not a bug. It now checks that the write keeps whatever mode the OS stored, and still checks `0o644` on POSIX.
  - `test_storage::test_a_pending_file_that_cant_be_written_raises_and_leaves_the_old_one` relied on `chmod(0o500)` making a folder unwritable, which Windows ignores. Not a bug in storage. It's skipped on Windows with that reason, and a new portable test makes `os.replace` fail and checks the error propagates, the old pending file stays and no temp file is left.
  - `test_bench_labeltool::test_cli_imports_a_saved_file` passes on Windows here (3 runs on its own, plus the full suite) once `tests/benchmark` can be collected. I couldn't reproduce a failure, so nothing changed for it.

## How to check it
Run on 2026-11-30 on Windows 11, Node 22.16.0 / npm 10.9.2, no GPU used:
```
rm -rf node_modules frontend/node_modules && npm install   # finishes, installs frontend/node_modules
uv run --directory backend pytest -q                       # 1947 passed, 4 skipped, 0 failed
uv run --directory backend ruff check                      # clean
uv run --directory backend ruff format --check             # clean
npm --prefix frontend test                                 # 174 passed
npm --prefix frontend run lint && npm --prefix frontend run typecheck   # clean
```
Before the fix, the same clean `npm install` failed with a chain of nested `npm --prefix frontend install` errors. The new postinstall was also run through a POSIX shell (`npm install --script-shell` Git Bash) and passed. **Not tested on a real Linux or macOS machine**; CI doesn't run the root install either.

## Decisions made
- 0.5 GB of slack for VRAM tiers: enough for a card's driver reservation, too little to promote an 8 GB card. Thresholds stay rules of thumb, not measurements.
- Peak memory on Windows is reported as missing rather than measured another way (e.g. `GetProcessMemoryInfo` via ctypes), to keep the change small before the freeze.

## Next steps
- Eduardo (F-08): the GPU survey and ARCHITECTURE "Compute" still say the 5070's VRAM is unconfirmed; the F-50 run shows 11.9 GB (12 GB nominal). Update them if you agree.
- Optional, after the demo: Windows peak memory for the bake-off via `GetProcessMemoryInfo` (ctypes) or `psutil`.

## Gotchas
- On Windows, `npm --prefix <dir> install` inside a root lifecycle script doesn't install `<dir>`; use `cd <dir> && npm install`. The other root scripts (`npm --prefix frontend run dev/test/lint`) aren't affected.
- After `npm install` on Windows, git may show `package-lock.json` as modified with only line-ending changes; `git checkout package-lock.json` clears it.
