---
author: alex
date: 2026-12-04
branch: alex/f65-look-op
features: [F-65]
base: untagged @ b174818
head: see the branch's last commit
status: ready for review
---

# F-65 phase 3: a generated look can be applied, undone and exported (op kind `apply_look`, contract schema_version 2)

> **Heads-up (shared files):** this changes the **contract** (new op kind `apply_look`, new state field `looks`, **`SCHEMA_VERSION` 1 → 2**), the **toolbox** (new tool `apply_look` in `GENERATED_TOOLS`, not in `TOOLS`/`UI_TOOLS`), **storage** (`PendingPreview.look_preview`, timeline header upgrade), the **API** (`PreviewReply.look`; the look reply is now `preview`, not `not_applied`) and the **UI's API types** (regenerated). Post in the team chat before merging. Old projects still open: version-1 logs are read, and their header stays 1 until a look is written to them. Everything new is behind `VIBE_CODEGEN` (off by default); with it off, no request takes this path and exports of timelines without looks are unchanged. Decision: D-035 (this follows up [phase 2](2026-12-04-alex-f65-phase2.md)).

## What changed
- **Contract** (`backend/src/vibe/contract/`): `ApplyLook` op (`kind: apply_look`, `code_sha256` must be 64 lowercase hex, `description` 1–500 chars, optional `time_range`). Fold puts each look in `TimelineState.looks` (`LookSpan`: start, end, code, description, op and request), **stacked in log order** rather than painted over; `looks_at(t)`. A whole-video look stays whole when clips change (like a rule); a ranged one moves with its clips (like a mask). `SCHEMA_VERSION = 2`, `READABLE_VERSIONS = (1, 2)`; `OpLog.version` is the header a log was read with; a version-1 file that holds `apply_look` is refused; `true`, `"2"`, 3 and the rest are refused. New example `examples/old_film_look.jsonl` (the other examples keep their version-1 headers, so the v1 read path is exercised there too); schemas and example states regenerated.
- **Storage** (`storage/store.py`): `append_many` appends as before, except when a version-1 timeline gets an `apply_look`: then the whole file is rewritten atomically with a version-2 header. New projects are written as 2. `PendingPreview.look_preview` (optional) names the look's preview file.
- **Toolbox** (`toolbox/generated.py`): `apply_look(code_sha256, description, time_range)` writes the op through `_write` (range checked against the duration, all-or-nothing). `LOOK_TOOLS` = only `apply_look`. `apply_generated` still refuses if anything runs it. Neither is offered to the planner LLM.
- **Agent:** `execute_request(..., registry=)`; `describe` says "Applied the generated look '…' (the whole video)."
- **Codegen** (`modules/codegen/timeline.py`): `load_looks` (every look's code by hash, through `store.load`, which re-hashes and re-runs `check()`), `timeline_look` (one look function that runs the timeline's looks in order, each only on frames in its range, through `run_frames`), `project_look`. `render_masked` takes a look function or checked code.
- **Renderer:** `export()` refuses a timeline with looks and no `look=` (`UnsupportedEdit`). Masks are still drawn before **and after** the look (phase 2), so a look can't un-mask. Live mode refuses a timeline with looks (`check_live_rules`).
- **API** (`api/projects.py`, `api/previews.py`): a look request now generates, checks, keeps the code, dry-runs `apply_look` through the toolbox, renders the 5 s preview **with the timeline's looks and the new one**, and keeps it waiting like a cut (status `preview`). `GET .../preview` returns `look: {url, description, code_sha256}`. `POST .../preview/accept` writes the op; it refuses (writes nothing) if `VIBE_CODEGEN` is off or the code is missing, changed or no longer passes the check. Discard writes nothing. `POST .../exports` loads every look by hash and passes them to `export(look=)`; missing/changed code, `VIBE_CODEGEN` off, or a look that fails at run time give **422 with the reason and no file**.
- **UI:** the preview bar plays the server's render for a waiting look (the browser player can't draw a look), with Apply and Discard. The timeline gets a **Look** lane (hover says "in the export only"). History lists it as "apply look". API types regenerated (`npm run gen:api`); `TimelineState.looks` added to the hand-written mirror (optional).
- **Docs:** ARCHITECTURE: the contract section (v2, `apply_look`, looks rule, versions), "Generated tools" (phase 3, next), D-035. ROADMAP F-65.

## How to check it
```bash
cd backend
uv run pytest -q tests/test_contract_looks.py tests/toolbox/test_apply_look.py tests/render/test_render_timeline_look.py tests/test_api_generated.py tests/test_storage.py
uv run pytest                          # what CI runs, with VIBE_BACKEND=stub
uv run ruff check && uv run ruff format --check
cd ../frontend
npm run gen:api && git diff --exit-code src/api/generated
npm run lint && npm run typecheck && npm test && npm run build
```
In the app (stub, no network): start the backend with `VIBE_CODEGEN=stub`, upload a clip, send `make it black and white`. The preview bar plays a 5 s render; Apply adds a Look lane and an "apply look" history entry; Export gives a black-and-white file with the masks still on; Undo takes it out. Without the variable nothing changes.

Checked 2026-12-04, Windows 11, no GPU, stub backends, on this branch from `b174818`:
- Backend, what CI runs (`VIBE_BACKEND=stub VIBE_REQUIRE_FFMPEG=1 uv run pytest`): **3836 passed, 10 skipped, 0 failed**; `python -m vibe.contract --check` and `python -m vibe.api --check` clean. `ruff check` and `ruff format --check` clean.
- Frontend: generated types match the committed `openapi.json`; `lint`, `typecheck`, `build` clean; `npm test` **330 passed** (22 files).
- New tests: 28 contract (v1/v2 round trips, v1-with-a-look refused, bad versions, op validation, fold stacking, undo/redo, clip moves), 11 toolbox (op written, undo/redo, ranges, bad args, registries, dry run, on-screen time), 8 renderer (look then masks, an inverting look can't lift a black box, ranges and order, refuse without `look=`, missing/changed code, a failing look leaves no file, live refuses), 5 storage (old project opens, stays v1 until a look, refused look leaves it as it was, old pending preview reads), 11 new or rewritten API tests (proposal and `GET .../preview`, apply/undo/redo/history, discard, export with masks after the look, stacked preview, export 422 for gone/changed code and for codegen off, apply refused for gone code and codegen off, a v1 project gets a look), 5 UI (preview bar plays the render and applies, no video for a cut or a problem, Look lane, no lane for a v1 state).

**Not tested:** clicking through the UI in a browser (component tests only; the preview `<video>` was not watched playing); the Gemini backend end to end (no key); speed (each 24-frame batch still starts a Python process; no benchmark run); a team member's old project from a real disk (only version-1 files made in tests); the render CLI (`python -m vibe.render`) with a timeline that has looks: it now refuses it rather than loading the code (by design, untested by hand). `mypy` isn't part of the repo or CI, so it wasn't run.

## Decisions made
- **D-035 (accepted by alex as sprint lead):** `apply_look` + `TimelineState.looks` + `schema_version` 2, read 1 and 2. The bump is so older code stops at the header with a clear error instead of a validation error on a line. Phase 2's handoff had proposed no bump; the lead chose the bump.
- **Old headers are left alone until a look is written** (the same rule `project.json`'s `storage_version` follows), so a project without looks still opens in older code.
- **Looks stack** (log order) instead of "later wins": two looks compose, and the second's preview shows both.
- **The look goes through F-44** (dry run, a waiting preview, Apply/Discard) rather than a new route: same refusal and changed-since checks as a cut, and nothing is written without a person's go-ahead.
- **Fail closed:** Apply and export check the code (present, unchanged, passes `check()`) and that `VIBE_CODEGEN` is on; export never writes a file without a look the timeline has.

## Next steps
- Looks with a time from chat (the op already takes `time_range`; the planner still asks).
- Show something in the player for a timeline with looks (today only the Look lane and the preview bar say it).
- A Claude backend (opt-in), real isolation (container or WASM), a speed number from the harness.
- Let the render CLI load a project's looks.

## Gotchas
- A request with a waiting look preview blocks other edits (409), as for a waiting cut: apply or discard first.
- Phase 2's masks-before-and-after means masked areas are drawn twice when a timeline has a look, so a blur is a bit stronger there than without a look (never weaker).
- `generated/` files and old look previews in `exports/` are never deleted; undo keeps the code, so redo and export still work.
- Turning `VIBE_CODEGEN` off on a server makes timelines with looks unexportable (422, says why) until the looks are undone or it's turned back on.
