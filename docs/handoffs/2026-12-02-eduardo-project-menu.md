---
author: eduardo
date: 2026-12-02
branch: eduardo/project-menu
features: []
base: v0.6.0 @ 338ecdf
head: be6f3b7
status: ready for review
---

# Project cards on the start screen, with a ⋯ menu to open, rename or delete

> **Shared file:** this adds two API routes, `PATCH /api/projects/{id}` and `DELETE /api/projects/{id}`. Post a heads-up to the team before it merges. The edit-timeline contract is unchanged.

No roadmap row covers this. It's start-screen polish, so no feature status was changed.

## What changed
- **Start screen:** a new "Your projects" section under the hero shows a grid of cards, newest first. Each card has a still from the project's video (a tinted tile with the first letter if the video can't load), the name, when it was made, and the file type. After 6 cards the rest are behind "Show all", and a search box appears. The nav gets a "Your projects" link. The hero keeps one "pick up where you left off" button for the latest project, plus a link to the grid, instead of 5 name buttons. Code: `frontend/src/components/ProjectsSection.tsx` and its CSS module.
- **The ⋯ menu** on each card offers Open, Rename and Delete. It works from the keyboard (arrows, Home/End, Escape) and closes on a click elsewhere.
  - **Rename** edits the name on the card: Enter or clicking away saves, Escape cancels. A failed save shows the reason on the card and keeps the field open.
  - **Delete** asks on the card first ("Its edits, chat and exports go too. This can't be undone."), with Cancel focused by default.
- **API:** `PATCH /api/projects/{id}` (`{"name": ...}`, trimmed; blank is 400, empty is 422) and `DELETE /api/projects/{id}` (204). Both are 404 for a missing project and 409 while the project is busy with a request. Storage gains `Storage.rename_project` and `Storage.delete_project`. The OpenAPI spec and UI types are regenerated. The API client and the mock client gained `renameProject` and `deleteProject`. The HTTP client now accepts an empty 204 reply.
- **Tests:** storage (rename, blank name, delete keeps the shared video), routes (rename, 400/422, 404, delete, 409 while busy), the client (PATCH body, DELETE with 204), and `ProjectsSection.test.tsx` (open, menu and keyboard, rename save/cancel/failure, delete confirm/cancel, the clip badge, show all and search).

## How to check it
- `cd backend && uv run pytest -q`: 3051 passed, 6 skipped (2026-12-02, at `be6f3b7`).
- `cd frontend && npx vitest run`: 239 passed on 4 of 5 runs. The first run had 1 failure that didn't come back, and I didn't capture which test it was (see Gotchas).
- `uv run ruff check src tests`, `uv run python -m vibe.api --check`, `npx tsc -b` and `npx oxlint src` are all clean.
- In the browser (backend with `VIBE_BACKEND=local` and the frontend dev server): the grid showed 5 real projects with their video stills. The menu, keyboard focus, the inline rename field and the delete confirmation all worked. **On real data I only cancelled.** Renaming and deleting end to end are covered by the route tests, not tried in the browser.

## Decisions made
- **Delete removes only the project folder** (timeline, chat, pending preview, exports). The source video in `videos/` and its analysis in `cache/` stay, because they're stored by content hash and other projects may use them. Videos no project uses are left on disk; nothing cleans them up yet.
- **Delete moves the folder aside before removing it** (to `projects/.deleted-<id>`), so a half-deleted folder is never listed as a project.
- **Delete is confirmed on the card,** not with `window.confirm`, and has no undo. There's no trash yet.
- Thumbnails are the project's own `<video>` with `preload="metadata"` and `#t=0.5`, so no separate thumbnail files.

## Next steps
- **When F-62 (`eduardo/f62-multi-clip`) merges,** whichever PR lands second needs a rebase. Expect conflicts in `api/projects.py`, `storage/store.py`, `api/client.ts`, `api/mock.ts`, `App.tsx`, `Landing.tsx`, `Landing.module.css`, `openapi.json` and `generated/schema.ts`.
- **After that rebase,** switch `Storage.rename_project` to F-62's `ProjectInfo.to_json()`, so a single-clip project is still written as storage version 1 without a `clips` field.
- **Optional:** clean up videos and cache entries no project uses after a delete; a trash or undo for deletes.

## Gotchas
- **The clip badge reads `clips` through a loose cast,** because `ProjectInfo` on `main` has no `clips` field yet (F-62 adds it). It shows "N clips" once F-62 lands; after that, the cast can become `info.clips`.
- **One frontend test failed once and passed the next 4 runs.** The machine was busy (the backend suite took 188 s instead of the usual ~88 s). If CI shows a failure in `App.test.tsx` or `ProjectsSection.test.tsx`, look for a timing issue before suspecting this change.
- **This was split off the F-62 work** after it was first built there, then reapplied on a fresh branch from `origin/main`. The F-62 branch no longer has any of it.
