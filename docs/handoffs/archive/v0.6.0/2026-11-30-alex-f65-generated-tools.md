---
author: alex
date: 2026-11-30
branch: alex/f65-generated-tools
features: [F-65]
base: v0.4.0 @ 9b09774
head: (see the PR)
status: ready for review
---

# F-65 phase 1: a model writes a per-frame tool for requests the toolbox can't do, checked, run apart, previewed

> **Heads-up:** proposes **D-025** (generated tools). No shared files change: no contract, toolbox, API route, `config.py` or dependency changes. It's a new module that nothing in the app calls yet, and it's **off by default**.

## What changed
- **`backend/src/vibe/modules/codegen/`** (new):
  - `generate.py`: `generate(request)` asks a backend for `edit_frame(frame, t)`. `VIBE_CODEGEN` picks it: `off` (default, refuses), `stub` (six colour effects by keyword, or a `# CANNOT:` answer), `gemini` (REST, key from `GEMINI_API_KEY` in an `x-goog-api-key` header, never the URL; model `VIBE_CODEGEN_MODEL`, default `gemini-flash-lite-latest`). Markdown fences are stripped. `Generated.cannot` reads the model's "can't do this one frame at a time" reason.
  - `sandbox.py`: `check(source)` is a syntax-tree allowlist: one top-level `edit_frame` with two args, helpers and constants allowed; only listed `np.*` / `math.*` names and array attributes; no imports, classes, lambdas, try/with, dunder names or `open`/`eval`/`getattr`-style builtins. The child gets a namespace of only those numpy and math names, not the modules. `run_frames(code, frames)` runs checked code in a separate `python -I` process in an empty temp folder with a minimal environment, only safe builtins, and a timeout. Data crosses as `.npy` with `allow_pickle=False` both ways. Results must keep the frame's shape; they're clipped to `uint8`.
  - `preview.py`: `make_preview(request, video, out, start, seconds)` renders a silent H.264 preview, 24 frames per sandbox run.
  - `__main__.py`: `uv run python -m vibe.modules.codegen "<request>" clip.mp4 -o preview.mp4`, or `--code` to print the checked code.
- **Tests:** `backend/tests/modules/test_codegen.py`, 37 tests: the allowlist (14 refusals), the sandbox (time passed through, clipping, unchecked code refused, wrong shape, exceptions, non-numeric returns, an infinite loop stopped by the timeout, missing builtins), the backends (off by default, stub, Gemini without a key, Gemini with a fake server: key in the header not the URL, fences stripped) and a preview on an ffmpeg-made clip.
- **Docs:** ARCHITECTURE "Generated tools (F-65, stretch, off by default)", the `modules/` line in "Code layout", D-025 (Proposed); ROADMAP row F-65.

## How to check it
```bash
cd backend
uv run pytest -q tests/modules                     # 194 passed (37 of them F-65)
uv run ruff check src tests && uv run ruff format --check src tests
VIBE_CODEGEN=stub uv run python -m vibe.modules.codegen "make it look like old film" clip.mp4 -o preview.mp4 --seconds 1
```
Checked on 2026-11-30, Windows 11, no GPU: the suite and lint pass; the CLI wrote a 25-frame sepia preview of a 1 s test clip; `--code` with the stub printed the `# CANNOT:` answer for "remove the dog"; with `VIBE_CODEGEN` unset it refuses.

**Not tested:** a real Gemini call. There was no key in the environment, so only the request format is tested (against a fake server). The default model name `gemini-flash-lite-latest` is an alias I haven't confirmed against the live API; if it's wrong, set `VIBE_CODEGEN_MODEL`. Nothing measured for speed: each 24-frame batch starts a Python process.

## Security review
An independent review of the first version (denylist) found real escapes that passed `check()`: `np.ma.core.builtins` (then `open`, `eval`), `np.ma.core.inspect.os`, `np.random.mtrand.operator.attrgetter` (dunder access), and `'{0.__class__}'.format(frame)`. Fixed before anything was merged by switching to allowlists and handing the child a namespace instead of the numpy module; all four are now tests that must be refused (37 tests in total). The review found no way to corrupt the parent through the `.npy` exchange. Still open: no memory cap (`np.zeros(10**11)` is only stopped by the timeout or the OS) and no OS-level isolation.

## Decisions made
- **A per-frame function, not free-form scripts:** small enough to check, can't see other frames or the network, fits the renderer's per-frame path (and so live mode later). Requests that need more say `# CANNOT:` instead of faking it.
- **Off by default, local only:** the allowlist plus a separate process is defence in depth, not an OS sandbox. Real isolation (a container or WASM) comes before it's offered more widely.
- **Gemini first, Claude later:** the team has no paid API budget (D-023); Claude would go through the official `anthropic` SDK as an optional extra, which is a dependency change, so it waits until after the freeze.
- **No `.env` loading added:** the app reads only real environment variables, so `GEMINI_API_KEY` has to be exported in the shell that runs it.

## Next steps (phase 2, after the demo)
- An op (`apply_generated` with the checked code and its hash) so it's undoable and exported; the renderer runs it per frame through the sandbox.
- The planner falls back to it when no template or tool fits, behind F-44's preview-before-apply.
- A Claude backend (`claude-opus-5-5`, opt-in), real isolation, and a speed number from the benchmark harness.
- Team review of D-025.

## Gotchas
- Each batch spawns a Python process (`BATCH = 24` frames); a long preview means many processes. Keep `--seconds` short.
- The stub's colour effects return floats; the sandbox clips and casts, so that's expected.
