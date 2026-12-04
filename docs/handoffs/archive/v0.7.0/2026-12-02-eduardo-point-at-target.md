---
author: eduardo
date: 2026-12-02
branch: eduardo/point-at-target
features: [F-66]
base: v0.6.0 @ cbc591d
head: 405a92a
status: ready for review
---

# Point at something in the player, then tell the agent what to do with it ("blur this until 0:30")

> **Shared files:** this changes an API route (`POST /api/projects/{id}/requests` takes an optional `selection`), the toolbox (new `selected_targets` tool; `add_mask` behaviour for hand-drawn tracks), the planner LLM's prompt (one extra rule, only when there's a selection), storage (`PendingPreview.selection`, optional) and `frontend/src/api/`. Post a heads-up to the team before it merges. The edit-timeline contract is unchanged, so no `schema_version` bump.

> **Feature freeze:** Sprint 7 is bug fixes only. This needs the sprint lead's OK, or it merges after the demo (the roadmap row says after the demo).

## What changed
- **UI:** Target mode has a new **Mask now / Point out** choice.
  - **Mask now** is F-14 as before.
  - **Point out** keeps the click or drawn box in the browser instead of masking it. It's drawn as a dashed box on its frame, and a chip above the request box says "Pointing at a box at 0:12" with a × to drop it.
  - The next chat message carries it. It's cleared once a request that used it is applied or proposed. It's kept after a question, so you can rephrase.
  - Code: `TargetLayer.tsx` (`TargetBar`), `Player.tsx`, `ChatPanel.tsx`, `state/session.ts` (`selection`, `selection_set`), `state/useSession.ts` (`send`, `select`).
- **API:** `ChatRequest.selection` is `PointedAt` (`t` plus `point` or `box`), the same shape and checks as the targets route; `TargetRequest` now extends it.
  - Before planning, `send_request` turns it into one track with F-14's logic, moved into `resolve_target` in `api/targets.py`: pick under a click, match a box at IoU ≥ 0.5, or follow the box and save a `user` track. Nothing is masked yet.
  - A box followed for a request that ends as a question, a refusal or an error is taken back from `tracks.user.json`.
  - The reply adds where the box was followed, and where the follower lost it.
- **Toolbox:** `selected_targets` (query, `returns="track_ids"`, no arguments) is in `SELECTION_TOOLS`, not `TOOLS`. The planner only gets it through `with_selection(...)` when a request has a selection.
  - `ToolContext.selection` carries the selected `Track`s, so `add_mask` can look up a box followed on a video that was never analysed.
  - **`add_mask` now ignores `while_tracked` for `source: "user"` tracks.** They're masked over the whole range, held where lost, and listed in the review queue. This used to be enforced only by the F-14 route.
- **Planner:**
  - **Templates:** blur / pixelate / box / hide + this / that (one, person, car, …) / it / him / her / them / the selected one / what I pointed at, or what's inside the box ("the person in there", "whoever's in the box", "what's in my box", "that guy in the selection"), with an optional time. Planned only with a selection. Words after the pronoun that aren't a time ("blur him in red") don't match.
  - **Plural wording isn't taken as the selection.** "Everyone in the box" and "the people in there" aren't matched by the templates, and the LLM rule says to ask. A selection is one track, so masking it would leave the others in the box visible.
  - **Without a selection,** those words get "Point at it first: …" before any model is asked.
  - **With a selection,** a plan (template or LLM) that doesn't use `selected_targets` is asked about rather than ignoring the selection.
  - The LLM prompt gets rule 9 only when `selected_targets` is offered. It covers "the person in there" too, and says the selection is one target.
  - `describe` says "Blurred what you pointed at (…)", and adds "while it's on screen" only when the ops written cover less than the range asked for.
- **Previews (F-44):** `PendingPreview.selection` keeps the ids for the dry run and accept.
- **Docs:** ARCHITECTURE "Point out for the agent (F-66)" and the `add_mask` rule, next to the F-14 note. New roadmap row F-66.

## How to check it
- `npm run test:backend`: 3159 passed, 6 skipped (2026-12-02, at `405a92a`, rebased on F-62).
- `npm run test:frontend`: 257 passed.
- `ruff check`, `ruff format --check`, `python -m vibe.api --check`, `npm run typecheck` and `npm run lint` are clean.
- New tests:
  - `backend/tests/toolbox/test_selected_targets.py`
  - `backend/tests/agent/test_selected_templates.py`
  - `backend/tests/test_api_selection.py`
  - cases in `backend/tests/agent/test_execute.py`
  - `frontend/src/components/ChatPanel.test.tsx`
  - "Player point out" in `TargetLayer.test.tsx`
  - F-66 cases in `session.target.test.ts`
- **In the browser** (stub backend, a generated `testsrc2` clip, a throwaway `VIBE_DATA_DIR`):
  1. Upload a clip and open it.
  2. Type "blur this": it asks you to point first.
  3. Click Target, then Point out, and drag a box around something: the chip shows.
  4. Send "mute 0:01 to 0:02": it asks what to do with the selection; no track or edit is written, and the chip stays.
  5. Send "blur this until 0:04": the mask covers 0:00–0:04 only, and the reply says how far the box was followed.
  6. Undo removes the mask.

  All of these worked.
- **Not tried in the browser:**
  - a click on a target the analysis detected (covered by the API tests);
  - a selection with a request that needs a preview (API test only);
  - planning with a real LLM (only a fake planner in tests);
  - the "in the box" phrasings (added after the browser check; covered by the planner tests).

## Decisions made
- **The model never sees track ids.** `selected_targets` takes no arguments and only feeds `$ref`s, so `mask_targets` stays hand-only and the planner can't mask something it made up.
- **Ask, don't guess, both ways:**
  - pronouns with nothing pointed at → "point first";
  - something pointed at that the request doesn't use → a question, not silently ignored.
- **Scope is masks only.**
  - "Cut every part with this" needs a `time_ranges` tool fed by track ids.
  - "Unblur this" needs `remove_mask` offered the same way.
  - "Mute him" can't work: audio isn't tied to tracks.
- **Hand-drawn tracks are always masked over the whole range** (`add_mask`), wherever the request comes from.
- **A selection is one target.** Wording for several things in the box gets a question, not a mask on one of them. Selecting several targets at once, or every track inside a box, would be a follow-up.
- Not added to the decisions log in `docs/ARCHITECTURE.md` yet. I'll add it if the team wants one.

## Next steps
- **Rebased on F-62 multi-clip (#102).** The only conflict was one import line in `useSession.ts`. The OpenAPI spec and UI types were regenerated and came out identical to the merge. The browser check above was done before the rebase and wasn't repeated; the tests ran after it.
- **PR:** [AlexWS12/build2026fall#103](https://github.com/AlexWS12/build2026fall/pull/103) is open, with Auto-fix on. It needs a review, and the sprint lead's OK because of the freeze.
- **Talk to christopher:** his Sprint 7 card "F-14 follow-up: hand-drawn user tracks mask the whole clip" is the same rule now in `add_mask`. Keep one of the two.
- **Later:** "blur everyone in the box" (several targets per selection), "cut every part with this", "unblur this", and a "Following your box…" busy label while a request follows a new box (the chat currently shows the normal working state).

## Gotchas
- **`parse()` still returns None for "blur him" without a selection.** The point-first question comes from `planner._plan` (`points_at_something`), so the parser's contract is unchanged. As a result, "blur her" with nothing pointed at no longer reaches the LLM; `test_llm.py`'s pass-through test now uses "make it nicer".
- **Two test fakes** for `plan_request` and `execute_request` in `test_api_projects.py` now take `**kwargs`, because the route passes `selection=`.
- **The route's selection resolution follows a new box inside the project lock,** so the chat waits while the box is followed (up to `FollowSettings.max_seconds` each way, like F-14).
- **Pattern order matters in `_POINTED`:** the "in the box" wording comes first. Otherwise "that guy in the box" matches as "that guy" followed by an unreadable time, and isn't planned.
- **Dragging must start inside the picture.** A drag that starts on the letterbox edge isn't seen (same as F-14).
