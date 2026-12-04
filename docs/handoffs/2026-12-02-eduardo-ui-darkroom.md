---
author: eduardo
date: 2026-12-02
branch: eduardo/ui-darkroom
features: [F-07]
base: v0.6.0 @ 55538d5
head: 45e6aa3
status: ready for review
---

# "Darkroom" UI reskin for the demo, and a timeline whose lanes appear as edits land

## What changed
- **Reskin, CSS and tokens only.** Component names, props, state logic, ARIA labels, roles and button text are unchanged. PR #97.
  - `frontend/src/index.css`: new tokens for layered surfaces (`--surface-2`, `--raised`), see-through borders (`--hairline`), radii, three shadow levels and motion timings. The old token names (`--bg`, `--surface`, `--sunken`, `--muted`, `--faint`…) are kept, so modules that use them still work. Lane colours keep their meaning (mask violet, cut coral, mute amber, filter teal), with retuned shades that also differ in lightness.
  - Fonts: Bricolage Grotesque is removed from `frontend/index.html`; display text is Geist 650 with tight letter spacing. Geist Mono is for timecodes only.
  - Chat: messages slide up as they arrive; the working line gets pulsing dots and a light sweeping across the card. `PreviewBar` gets a lit coral-to-violet border with Apply as the one bright button.
  - Timeline: new clips grow from their start and glow once (stable keys, so only new clips animate). The ruler has tick marks, the playhead has a grip, and the trim handles are lit.
  - Landing, player, target boxes, toolbar, status badge, review, transcript and history menu are restyled to match. `Logo.tsx`: mark colours only.
  - Text sizes go up from 15 to 16 px at 1680 px wide and above (projector). Reduced motion turns animation off.
- **Timeline lanes grow with edits** (`timeline.ts`, `TimelineView.tsx`):
  - `lanesOf` returns only kinds with at least one edit, always in the order Mask, Cut, Mute, Filter. Before, Cuts, Mutes and Audio filters were always drawn, even when empty.
  - The visible lane labels are now "Cut", "Mute" and "Filter"; the lane ids (`Cuts`, `Mutes`, `Audio filters`) are unchanged.
  - Mask lanes sit under a "Mask · N targets" header. More than 4 targets fold into one "All targets" lane until someone clicks "Show each" (`FOLD_AT` in `TimelineView.tsx`).
  - With a state but no edits, the lanes list shows one dashed row naming the four tags. Before a project has a state, "No edits yet." is unchanged.
  - The timeline panel has a `min-height` (`App.module.css`, `.timeline`), so a new lane fills space instead of pushing the player up.
- Tests: `App.test.tsx` expects the new lane names. Three new `TimelineView` tests: the empty row, only non-empty kinds in order, and folding past 4 targets.

## How to check it
- `cd frontend && npm test`: **221 passed** (run 2026-12-02 on this head). `npm run lint` and `npm run build` are clean.
- `npm run dev` with the stub backend, then open a project:
  - The landing page and the editor at 1440×900. At 1280×800 the header stays on one row with no sideways scroll. Checked in the in-app browser.
  - A project with only a mute: the timeline shows just the **Mute** lane. Checked.
  - A project with 5 pixelated people: a "Mask · 5 targets" header and an "All targets" lane. "Show each" opens one lane per person and doesn't move the playhead. Checked.
- **Not checked live:** the chat working state, the preview card, and a clip or lane appearing after a new chat request. I didn't send requests into a local project to trigger them. Try "cut 0:20 to 0:22" on a scratch project before the demo.

## Decisions made
- **One font family.** Geist does the display work; Bricolage is dropped (one less font download, and it looks more like a pro tool). UI only, so not in the ARCHITECTURE decisions log.
- **Lanes are derived, never stored.** They appear and disappear purely from the timeline state, so undo needs no extra logic. No contract, toolbox or API change, so no team heads-up was needed.
- **Mask lanes stay one per target** under a group header. Hovering a lane outlines that target in the player and lines up with the review list, so the lanes aren't merged into one Mask lane.
- **The preview card is coral, not amber.** `PreviewBar` is used for cut/keep previews, and coral is the cut colour.

## Next steps
- Review and merge PR #97 before the demo freeze ends (Auto-fix is on for it).
- Rehearse the "request → lane appears" moment on the demo clip, and check the timeline's minimum height on the projector (768 px tall).
- Mockups and the design direction (tokens, type, motion, editor states) are on a private canvas; ask eduardo for access.

## Gotchas
- **Clip animations use `backwards`, not `both`.** With `both`, the last keyframe's `opacity: 1` would override `.dimmed` forever. Keep it that way if you touch `.span`.
- **The fold button sits inside the playhead scrub area.** It stops `pointerdown` from bubbling up; remove that and clicking "Show each" also seeks.
- Tags reuse the lane classes (`styles.mask` etc.) and are overridden by `.tag.mask`… so they don't get the clip gradient. A new lane kind needs both a `.span` style and a `.tag` style.
- The playhead's grip overlaps the Mask header row when it's near 0:00. It's harmless and was left as is.
