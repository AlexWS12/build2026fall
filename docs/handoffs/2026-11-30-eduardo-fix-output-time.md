---
author: eduardo
date: 2026-11-30
branch: eduardo/fix-output-time
features: [demo, F-20, F-41]
base: v0.6.0 @ 003732d
head: c3e0eb5
status: ready for review
---

# Bug 3, part 2: after a cut, the player, the timeline, the review items and the export's spots read on-screen time

From [2026-11-30-alex-demo-dry-run-2.md](2026-11-30-alex-demo-dry-run-2.md) (bug 3), continuing [Alex's part 1](2026-11-30-alex-screen-time-replies.md), which made chat replies on-screen. Chat has read typed times as on-screen time since luis's trim handles (F-42 / F-20). The UI showed source time, so after a cut a time read off the screen landed somewhere else. Now every time the UI shows next to the edit is on-screen, and the lanes are still drawn on the source.

**No shared files in the sense of `HANDOFF.md`:** no route, argument, contract or dependency changes. The text of `ExportReply.issues` changes (its times), not its shape.

## What changed
- **`components/timeline.ts`:** `toScreen` / `fromScreen`, mirroring `TimelineState.source_to_output` / `output_to_source` (`contract/state.py`). `fromScreen` doesn't throw past the end; it returns the start of a cut that runs to the end.
- **Player:** in **Preview** the clock reads on-screen time over the export's length ("0:04 / 0:08"). **Original** still reads source time.
- **Timeline:**
  - The ruler is labelled 0 → export length in on-screen time, each tick placed where that time is shown, so ticks bunch up after a cut.
  - Span tooltips and the playhead's `aria-valuetext` are on-screen. A cut's tooltip reads "cut at 0:02 (source 0:02–0:04)".
  - Cut stretches are greyed (hatched) across every lane.
  - The summary says "Times are after cuts, as chat reads them."
- **Review panel:** item ranges and "Go to …" are on-screen. The click still seeks to the source time.
- **Backend, `create_export`:** the spots to check give their times in the exported file (`state.source_to_output`).

## How to check it
```bash
cd frontend && npx tsc -b && npx vitest run && npm run lint   # 201 passed (3 new), lint clean
cd backend && uv run pytest -q --ignore=tests/benchmark        # 2076 passed
```
The new backend test `test_export_spots_to_check_read_in_the_exported_file_s_time` fails on the old code ("0:01–0:02.9" instead of "0:00–0:01.9").

In the app (seen on macOS, local backend, the built-in browser, a synthetic 10 s clip):
1. Send `cut 0:02 to 0:04` and press **Apply**. The ruler reads 0:00–0:08, and the cut stretch is greyed across the lanes.
2. Put the playhead at source 0:06. The clock reads "0:04 / 0:08".
3. Send `mute 0:04 to 0:05`. The mute lands at the playhead, and its tooltip reads 0:04–0:05.

## Not tested
- The spots to check in the app (this clip wasn't analysed, so it had none). Only the backend test covers them.
- Windows, Firefox, Safari, a projector.

## Still not on-screen
- The browser's own video controls show source time ("0:06 / 0:10"), and the app can't relabel them. Read the app's clock under the video.
- The trim handles' labels ("Trim to …", "Kept …") and the chat's "Trimmed to …" are source times: they mark source positions. The labels could say "source" after the demo.
- The `.srt` / transcript panel was already handled (captions follow cuts, F-61).

## Decisions made
None at architecture level. Labels move to on-screen time and the drawing stays on the source; the source/on-screen toggle (luis's next step) wasn't built, to keep the change small before the freeze.

## Next steps
- Runbook: the "do the mutes before any cut" workaround for steps 7 and 15 can go once this merges.
- Still open from the dry runs: bugs C, D, F. Bug 6 is in [#70](https://github.com/AlexWS12/build2026fall/pull/70).

## Gotchas
- `toScreen` of a time inside a cut is the cut point, as in the backend. A mask or mute that starts inside a cut shows starting at the cut point.
