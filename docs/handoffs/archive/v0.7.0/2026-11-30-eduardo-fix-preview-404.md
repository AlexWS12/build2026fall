---
author: eduardo
date: 2026-11-30
branch: eduardo/fix-preview-404
features: [demo, F-44]
base: v0.6.0 @ c80c119
head: d43cc0e
status: ready for review
---

# Bug F from the demo dry runs: GET /preview answers null, not 404, when nothing waits

> **Shared file: an API route changes.** `GET /api/projects/{id}/preview` answers **200 with `null`** when no preview waits (was 404). 404 now only means no such project. The frontend client is the only caller in the repo and is updated here; post a team heads-up before merging, in case anyone scripts against the route.

From [2026-11-30-alex-demo-dry-run-2.md](2026-11-30-alex-demo-dry-run-2.md) (bug F). The UI asks for the waiting preview (F-44) after every request, and "nothing waiting" was a 404 that the browser logs as a red console error (80 in one dry-run session). That hid real errors from anyone opening the console on stage.

## What changed
- **`api/projects.py`, `get_preview`:** returns `PreviewReply | None`. `None` (JSON `null`) when nothing waits, using `_waiting` directly instead of `_pending_or_404`. Accept and reject still answer 404 when nothing waits (those are actions, not the usual case).
- **`api/openapi.json`** and **`frontend/src/api/generated/schema.ts`** regenerated (`python -m vibe.api`, `npm run gen:api`).
- **`frontend/src/api/client.ts`, `getPreview`:** reads `null` as "nothing waiting". A 404 is no longer swallowed: it means the project is gone and fails like any other error (the session's `pendingError` path then makes the UI wait, as for any unreadable preview).
- **Tests:** the 17 asserts in `test_api_preview.py` that expected a 404 now use `nothing_waiting()` (200 + `null`). New: `test_preview_of_an_unknown_project_is_still_404`, and two client tests (`null` → nothing waiting; 404 → error).

## How to check it
```bash
cd backend && uv run pytest -q --ignore=tests/benchmark && uv run ruff check . && uv run ruff format --check src tests   # 2077 passed, clean
cd frontend && npx tsc -b && npx vitest run && npm run lint                                                           # 215 passed, clean
```
In the app (seen on macOS, local backend, the built-in browser):
- After a reload and a mute request, every `GET /preview` on that page load answered 200, with body `null`, and the console showed no new errors.
- `cut 0:02 to 0:03` still shows the preview bar ("0:06.7 → 0:05.7 (0:01 removed)", **Apply / Discard**), and `GET /preview` answers that request. **Discard** clears it, and the route answers `null` again.
- `GET /api/projects/prj_nope/preview` still answers 404.

## Not tested
- A frontend from before this change against this backend: it reads `null` as a preview body. Frontend and backend ship together from one checkout, so this only matters for someone running mixed branches.
- Windows, Firefox, Safari.

## Decisions made
None at architecture level (a route's "nothing here" answer). `docs/ARCHITECTURE.md`'s F-44 paragraph doesn't mention the 404, so it needs no change.

## Next steps
- Post the heads-up, then merge.
- Every bug from the dry runs now has a fix merged or in review: 6 (#70), 3 part 2 (#71), D (#73), C (#75), F (this PR); A, 4, 3 part 1, B and E were fixed earlier by Alex.

## Gotchas
- A test client that wants "nothing waiting" should check `status_code == 200 and json() is None`, not just the status.
