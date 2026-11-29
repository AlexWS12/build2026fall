---
author: pablo
date: 2026-11-21
branch: pablo/f44-preview-before-apply
features: [F-44]
base: main @ 1a4ce14 (rebased 2026-11-28)
head: 6c234de
status: ready for review
---

> **Shared files changed:** API routes (`/preview`, `/preview/accept`, `/preview/reject`), `openapi.json` and the generated UI types, `ChatReply.status` and the chat record status (new value `preview`), and the storage layer (`pending.json`, `Project.pending()` / `set_pending()` / `clear_pending()`). The edit-timeline contract is **not** changed (no `schema_version` bump). Post a team heads-up before merging.

# F-44: a cut or keep is previewed first, and only applied when a person accepts it

## What changed
- **Which plans wait:** a plan with `cut_range` or `keep_range` (`backend/src/vibe/agent/heavy.py`). Every other edit, including mute, still applies at once. Inpainting is not built yet; add its tool to `HEAVY_TOOLS` when it exists.
- **Dry run:** `execute_plan` / `execute_request` take `commit=False` and return the ops that would be written without writing them.
- **Pending proposal:** saved as `pending.json` in the project folder (`PendingPreview`, atomic write, one per project). It is not an op, so undo and the contract are untouched.
- **Routes** (`backend/src/vibe/api/projects.py`, shapes in `api/previews.py`): `POST /requests` replies `status: "preview"` with `preview.{duration_before, duration_after, removed}`; `GET /preview` gives the state it would make (recomputed from the timeline each time) or `problem` when it can't run any more; `POST /preview/accept` writes the ops the preview showed; `POST /preview/reject` discards it.
- **Settled requests:** chat keeps one line per request (the latest record wins in `/messages` and `/history`).
- **While one waits:** `POST /requests`, `/undo`, `/redo`, `/review/{item}`, `/trim`, `/masks/remove`, `/analysis`, `/transcript` and `/exports` answer 409. The UI disables the same.
- **UI:** `PreviewBar` (Apply / Discard) in the chat panel; the player and timeline show the proposed state (`frontend/src/state/session.ts`, `useSession.ts`, `App.tsx`, `ChatPanel.tsx`).
- **Review fixes (independent code review, same branch):** accept is idempotent if cleanup fails after the ops are written (a preview whose request id is already in the log counts as applied); a damaged or outdated saved plan shows as a `problem` and can be discarded instead of making the project unopenable; a cut already in place is not proposed; a cut that grows an existing one reports only the new footage as removed.
- **PR #43 review fixes (2026-11-28):**
  - Apply writes what the preview showed: `pending.json` keeps the dry-run ops (`PendingPreview.ops`, without ids and times). Accept dry-runs again and refuses if they differ (e.g. the tracks or transcript changed); otherwise it writes those exact ops. `GET /preview` shows a mismatch as a `problem`. A saved preview without `ops` (made before this fix) can only be discarded.
  - A `GET /preview` that fails with anything but 404 no longer stops the project from opening: the UI keeps the error (`pendingError`), treats the project as waiting, and offers Discard only.
  - Export waits while a preview waits (button disabled, 409 from `/exports`), and so do trim (#48's handles) and F-42 mask removal.
  - The summary is computed before `set_pending`, so a failed probe leaves nothing waiting.
  - A preview whose chat already has its outcome (a reject whose cleanup failed) is not waiting any more; a `preview` chat line whose pending file is lost or unreadable shows as not applied; `GET /preview` and `/messages` no longer delete files (the write routes clean up under the lock).
  - Rebased on main: chat times are now on-screen times (`8ecdc2a`), so the tests that cut twice were updated to that meaning.
- Docs: "Preview before apply as built (F-44)" in `docs/ARCHITECTURE.md`.

## How to check it
```bash
npm install
npm test          # backend 1839 passed, 1 skipped; frontend 146 passed (run 2026-11-28 after rebasing on main at 1a4ce14, macOS, no GPU)
npm run lint
npm run dev       # UI :5173, API :8000; use the real backend, not the mock
```
In the UI: upload a clip, type `cut 0:02 to 0:04`. The reply says nothing is changed yet, the player skips the range, and Apply / Discard appear. Apply writes the cut (Undo works); Discard changes nothing; the request box is disabled until you choose.

Over HTTP (verified by hand on a 10 s clip against a throwaway backend, 2026-11-21): ask → `status: preview`, state still empty; a second request → 409; `GET /preview` → candidate cut; accept → `applied`; export → 8.0 s; undo → cuts empty.

Tests: `backend/tests/test_api_preview.py` (the real request → plan → pending file → accept/reject → timeline path, plus failed writes, damaged plans, restart), `tests/agent/test_execute.py` (`commit=False`), `tests/test_storage.py` (pending file), `frontend/src/state/session.test.ts` and `App.test.tsx`.

## Decisions made
- **Staged outside the contract.** The proposal is a saved plan, not a "pending" op state, so no `schema_version` bump and the planner, toolbox and undo are unchanged. If the team later wants previews of several steps or of non-cut edits, moving to staged ops in the contract is the alternative; I did not add a decisions-log row, so say if it should have one.
- One preview per project at a time; a new request waits (409) rather than replacing it.
- Existing API tests use a helper (`ask`) that accepts the preview, so their assertions are unchanged; the two-step flow is tested on its own.

## Next steps
- Mute / unmute preview ("preview the result" in `docs/ARCHITECTURE.md`) is not gated; it needs the renderer's audio filters (nickolas's `f33b-render-audio-filters`).
- Inpainting preview, once object removal exists: add its tool to `HEAVY_TOOLS` and show the inpainted frames, not just the state.
- Claim the F-44 row in `docs/ROADMAP.md` once Sprint 5 is planned (I did not edit it).

## Gotchas
- **Checked in a browser once, before the review fixes** (Chrome, 2026-11-21, 10 s test clip, stub backend, throwaway data dir): `cut 0:02 to 0:04` shows the proposal; a reload keeps the Apply / Discard bar; Apply writes the cut; a second cut previews on top of it; Discard changes nothing; Undo removes the applied cut. Screenshots: `docs/handoffs/img/f44-*.jpg`. Not checked: a real GPU backend, other browsers, narrow screens, keyboard-only use.
- Discard shows in chat with the amber warning icon ("Discarded the preview. Nothing was changed."). It reads fine but looks like an error.
- The toolbox CLI with `--project` can still write while a preview waits; only the HTTP routes refuse.
- `GET /preview` takes no lock, so one that overlaps an Apply in progress can briefly show a clean-looking preview. It changes no files, and the accept path is safe (checked above).
- A cut "already in place" can no longer come from the chat (on-screen times always point at footage still there); the check stays as a guard for plans in source time.
- If Apply succeeds but the UI's refresh afterwards fails, it says "failed" until the next click, though the edit is applied.
- Teammates on older branches skip chat lines with status `preview` as unreadable.
- The untracked `.python-version`, `pyproject.toml`, `src/`, `uv.lock` at the repo root are not part of this work (they look like an accidental `uv init`).
