---
author: alex
date: 2026-12-04
branch: alex/f52-identity-offline
features: [F-52]
base: v0.7.0 @ c69e7ce
head: (see the PR)
status: ready for review
---

# F-52 outside live mode: "blur everyone except me" works in the editor

Builds on [F-52, live first](archive/v0.7.0/2026-11-30-eduardo-f52-identity.md) (enrollment, SFace, `IdentityLabeler`) and [F-55](archive/v0.7.0/2026-12-04-alex-f55-live-rules.md) (live chat's "except me").

> **Shared files changed, heads-up needed:**
> - **Toolbox: a new query tool, `tracks_not_matching_identity`** (`toolbox/registry.py`, `tools.py`), args `labels` (default `["person", "face"]`) and `identity` (default `id_me`, must look like `id_...`). Additive: no existing tool, argument or plan changes. The planner LLM's tool list shows it.
> - **`ToolContext` gets `identity`** (an `IdentityMatcher` protocol, `toolbox/context.py`), and `execute_plan` an `identity=` argument. Optional, default `None`.
> - **No contract change** (no new op, no `schema_version` bump), **no API route or type change** (the frontend's generated types are unchanged), no dependency change.
> - `modules/identity/tracks.py` (Eduardo's, live mode): the face check and the face-to-person pairing are pulled out of `IdentityLabeler` into `face_verdict` and `pair_faces`, unchanged, so the editor reuses them. Live behaviour is the same; its tests pass untouched.

## What changed
- **Planner** (`agent/identity.py`, called in `planner._plan` before the templates):
  - "blur / pixelate / black box / hide everyone (else) except / but / other than / apart from me", "... everybody who isn't me", "pixelate (all the) faces but mine", "only I am visible", "make sure only I'm on screen, pixelate everyone else", "keep only me visible", "show only me".
  - Plan: `tracks_not_matching_identity(labels, "id_me")`, then one `add_mask` on its `$ref`. "Everyone" is people and faces (a bystander's face is hidden even where the person detector missed their body); "faces except mine" is faces only. The mask holds over the whole range (no `while_tracked`), like "everyone except the person in red".
  - A time after "me" limits the mask ("... for the first half", "from 0:10 to 0:20", "after 0:30"); a backwards range is asked about.
  - "Always ... except me" and "... from now on" plan the same: offline, a rule's `except_identities` would hide the user too, since the editor's tracks never carry an identity (the shared cache refuses identity data, D-017).
  - An "except me" request it can't read whole ("... except me and my friend") gets a question that says how to ask and how to enroll. The old "works only in live mode" reply is gone.
  - Live mode is untouched: `vibe.live say` takes the "except me" words out before it plans (F-55), so these requests never reach this code there.
- **Tool** `tracks_not_matching_identity` (`toolbox/tools.py`): every track with the labels except the ones the matcher says are surely the enrolled person. Unsure, or anything the matcher says nothing about, is returned, so it's masked. Refusals, each writing nothing:
  - not analysed: "no analysis for this video", the same as every other mask;
  - nobody enrolled: the reply gives the enroll command (`uv run python -m vibe.modules.identity enroll <your video, or webcam:0> --id id_me`);
  - a template from another embedder: "enroll again here with --embedder ...";
  - everyone found is the user: "there's nobody else to hide".
  - The result has `kept`, `unsure`, and counts by label, for the reply.
- **Matcher** (`modules/identity/offline.py`, `VideoIdentity`, wired into `execute_request` like the description judge):
  - The same template (`load("id_me")` from `VIBE_IDENTITY_DIR`, as `vibe.live --identity` reads it), the same thresholds (`MatchSettings`: accept 0.363, reject 0.2, 2 matches) and the same code (`face_verdict`, `pair_faces`).
  - Per track: up to 12 `detected` keyframes, spread evenly, first and last included. A face track is checked on its own box; a person on the face in their head area (no face there counts as an unsure check). `tracked`, `uncertain` (D-022 head boxes) and hand-drawn keyframes aren't checked.
  - Verdict for the whole track: any no-match is "someone else" (live's taint against tracker swaps); at least 2 matches and matches in at least half the checks is "me"; anything else is unsure (masked).
  - Backends: `stub` uses the colour stub embedder; `local` and `remote` use SFace on this machine's CPU (the template never leaves it). Missing weights is a refusal that says how to download them.
  - Cache: verdicts only (no embeddings) in `<VIBE_IDENTITY_DIR>/matches/id_me/<video sha256>.json`, mode 600 on POSIX. The key covers the template, embedder, settings and every track of the video, so re-enrolling, re-analysing or drawing a box checks again. `python -m vibe.modules.identity remove id_me` deletes them with the template. Never the shared analysis cache, never the network.
- **Reply** (`agent/describe.py`): "Covered everyone but you with a black box: 1 face (the whole video). Kept 1 face visible: I'm sure that's you. Anyone I can't tell for sure is hidden too." With unsure tracks: "... 2 of them I couldn't tell for sure, so they're hidden to be safe." Found nowhere: "I couldn't find you for sure anywhere, so nobody was kept visible."

## How to check it
```bash
cd backend
uv run ruff check && uv run ruff format --check
VIBE_BACKEND=stub uv run pytest -q          # 4139 passed, 10 skipped (Windows 11)
VIBE_BACKEND=stub uv run pytest -q tests/agent/test_keep_me_visible.py tests/identity/test_identity_offline.py \
  tests/toolbox/test_tracks_not_matching_identity.py tests/test_api_identity.py   # the 75 new tests
```
- `tests/test_api_identity.py` is end to end with nothing handed over: a generated clip with a red "face" and a blue one; the real enroll CLI (`--faces stub:color=red,label=face --embedder stub`) stores the red one as `id_me`; the app's Analyse route finds both with the stub colour detector; `POST /requests` "black box everyone except me"; export. Frame by frame, the red face shows on all 40 frames and the blue one on none. Also there: nobody enrolled (reply with the enroll command, nothing masked), not analysed (same reply as "blur faces"), and the blue face enrolled instead (the red one gets masked).
- `tests/identity/test_identity_offline.py`: me vs someone else, borderline score, one check only, keyframes no model saw, a face the embedder can't use, mostly unclear checks, a taint at the very end of a long track, people paired with faces (two faces in one head, one face in two heads), the cache (hit, re-enroll, new tracks, damaged file, removed with the template, no embeddings in it).
- In the app with a real face: enroll on the backend machine (`uv run python -m vibe.modules download sface`, `... download yunet`, then `uv run python -m vibe.modules.identity enroll <clip of you alone> --id id_me`), run the backend with `VIBE_BACKEND=local`, analyse a video, and ask "blur everyone except me".

## Results
- **Stub-tested only.** Everything above runs on the colour stub embedder and the stub colour detector. Full backend suite: 4139 passed, 10 skipped (AMD Zen 5 / RTX 5070 / Windows 11, stub backend, no GPU used). ruff check and format clean.
- **Not tested:** SFace on a real video in the app. No real face was enrolled or matched offline, so there's no accuracy number: no false-accept or false-reject rate, and no timing (one YuNet crop pass plus SFace per face per checked frame, up to 12 frames per track).
- Live mode: `tests/live` and `tests/identity` pass unchanged (279 passed, 1 skipped).

## Decisions made
- **Verdict per whole track, not per time.** A mask covers a track's whole time, so a track is "me" for all of it or masked for all of it. Hence the stricter rule than live's (half the checks must match, not just 2 recent ones). The 12 checks and the one-half share are guesses, not measured.
- **Verdict cache in the identity folder,** not `data/cache/`: the shared cache refuses identity kinds (D-017), and the verdicts link a track to a person.
- **`remote` doesn't send faces to the model server:** the template is biometric and stays on its machine, and comparing is cheap, so `remote` checks with SFace locally.
- **"Always ... except me" is a mask, not a rule, offline** (see above). Live keeps the rule.
- Not added to the decisions log: Eduardo's F-52 template location and match rule are still only proposed; these should go in the same D-row when the team accepts them.

## Next steps
- Run it on a consented clip with SFace (`VIBE_BACKEND=local`), and add an offline identity score to `vibe.benchmark` (F-09b labels already support `identity="id_me"`): false accepts first, then tune `checks` and `min_share`.
- An enrollment route and UI in the app, so nobody needs the CLI (a route is a shared file: heads-up first).
- A per-time verdict (mask "me" only where I'm not confirmed) would keep more of the user visible on long, fragmented tracks; it needs the mask op to take per-track ranges.

## Gotchas
- **The stub embedder compares mean colours.** It's for tests: on real footage with `VIBE_BACKEND=stub` and a template enrolled with `--embedder stub`, any face box with a similar colour can pass as you. Use `local` (SFace) for real videos. The default enroll embedder is `sface`, so a default template on a stub server is refused, not matched.
- **A long track checked 12 times can still hide a short tracker swap** between two checks: the taint only catches a swap on a checked frame. Fragmented tracks (D-022 stitching) make this less likely, not impossible. Not measured.
- **Turning away, or a head box,** makes the user's own track unsure, so it's masked. That's on purpose (unsure = masked), and the reply counts it.
- **Live's `say` and "blur faces except mine":** live chat's own regex only takes "me" / "myself", so this one phrasing now reaches the planner there, gets this plan, and `say` refuses it as not a rule ("In live mode I can only change the standing rules...") instead of the old F-52 question. Nothing is written either way.
