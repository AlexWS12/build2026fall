---
author: eduardo
date: 2026-11-30
branch: eduardo/fix-header-wrap
features: [demo]
base: v0.6.0 @ af723a8
head: a81697f
status: ready for review
---

# Bug C from the demo dry runs: the header stays on one row at 1024 px, and the spots list closes

From [2026-11-30-alex-demo-dry-run-2.md](2026-11-30-alex-demo-dry-run-2.md) (bug C). At 1024 px wide after an export, the header wrapped (three rows, 130 px, measured here), and the open "spots to check" list covered the player's **Target / Preview / Original** buttons and stayed open until its own toggle was clicked again. Frontend only, no shared files.

## What changed
- **Below 1280 px wide:**
  - the backend badge shows only its dot; its words stay in the tooltip and for screen readers, and "unreachable" always shows in full;
  - the analyse pill drops "Not analysed ·" (reads "Analyse video");
  - the download link drops "export" (reads "Download (0:16)"; its accessible name is still "Download export (0:16)").

  These are CSS only (`@media (max-width: 1279px)`, visually-hidden text), in `StatusBadge`, `App` and `Toolbar`.
- **At every width:** the stale note reads "Out of date", with "The timeline changed since this export. Export again for the current edit." as its tooltip. It was "The timeline changed since."
- **The spots list** (`Toolbar.tsx`, `ExportResult`) closes on a pointer-down anywhere outside it, or on Escape. A click inside it leaves it open.

## How to check it
```bash
cd frontend && npx tsc -b && npx vitest run && npm run lint   # 213 passed (3 new), lint clean
```
In the app (seen on macOS, local backend, the built-in browser at 1024×768, 1366×768 and 1920×1080). To get spots without an analysed clip, a made-up export with two spots was put in the browser's saved project (bug 6's `vibe:project:<id>`), then removed.
- At 1024×768 the header is one row (53 px). Open "2 spots to check", then click the timeline: the list closes, and **Target** then opens its bar.
- At 1366 and 1920 the header shows the full wording on one row.

## Not tested
- A real export with spots (an analysed clip), Windows, Firefox, Safari, a projector.
- Long project names: a name much longer than "bug6" can still push the header to two rows at 1024 px. It wraps cleanly; nothing overlaps.

## Decisions made
None.

## Next steps
- Runbook: the stale note now reads "Out of date".
- Still open from the dry runs: bug F (the `GET /preview` 404 console noise; needs an API change and a heads-up).

## Gotchas
- While open, the list still hangs over the top of the player, as a dropdown from the header does. The fix is that it can't stay open by accident.
