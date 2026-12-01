---
author: eduardo
date: 2026-11-30
branch: eduardo/f52-identity
features: [F-52]
base: v0.6.0 @ 3527f8a
head: (see the branch)
status: in progress
---

# F-52, live first: enroll a face, then `vibe.live --identity id_me` keeps only that person visible

This is a feature, so the PR waits until after the 12-04 demo (Sprint 7 is a freeze). It changes no contract, toolbox, API or dependency files. `except_identities` and `Track.identity` were already in the contract (F-51), and the renderer already spared a track whose identity a rule names. Nothing ever set `Track.identity` until now. Shared-ish files touched: `live/analyze.py` and `live/__main__.py` (Paul's F-53), and `docs/ARCHITECTURE.md`. New code is in `backend/src/vibe/modules/identity/`.

## What changed
- **Enrollment** (`modules/identity/template.py`, CLI `python -m vibe.modules.identity enroll SOURCE --id id_me`, plus `list` and `remove`):
  - SOURCE is a video file or `webcam:<device>`. It reads 3 s by default, every 3rd frame.
  - It needs at least 5 frames with exactly one face. Every two of those must pass as the same person, or enrollment is refused (two people on camera).
  - The template is the mean of the embeddings, stored as `~/.vibe/identities/id_me.npz` (`VIBE_IDENTITY_DIR`), mode 600. That's outside the repo, `data/` and the shared cache (D-017).
  - Ids must look like `id_me` (a tag, not a name).
- **Embedders** (`embedder.py`):
  - `sface` (D-015). `YuNetDetector` drops YuNet's landmarks, so the embedder runs YuNet again on a crop around the face box, then SFace's `alignCrop` and `feature`.
  - `stub`: the mean colour of the box, for tests.
  - A template remembers its embedder, and any other embedder refuses it.
- **Matching** (`tracks.py`, `IdentityLabeler`). Every doubt ends as `identity=None`, which means masked.
  - **Faces:** each face track detected on a detection frame is compared with the template.
    - A cosine of at least 0.363 (SFace's published threshold) is a match.
    - Below 0.2, the track is tainted for good, so a tracker id swap can't hand the identity to someone else.
    - Anything else is unsure, and so is an uncertain detection or a face YuNet can't align.
    - A track is "me" after 2 matches, with no taint, while its latest match is at most 1 s old.
  - **People:** a person track takes the verdict of the single face whose centre is in the top 40 % of its box, and only if no other person's head area holds that face. Two faces in one head area taint the person. A person seen without a face gets no evidence, so they're masked again 1 s after their last match.
- **Live** (`live/analyze.py`, `live/__main__.py`):
  - `LiveAnalyzer(..., identity=IdentityLabeler)` checks identity on each detection frame. `tracks()` returns identities as they stand at the newest detection.
  - An embedder error is an analysis error, so the frame is masked whole.
  - CLI: `--identity id_me` and `--embedder sface|stub`. It refuses an id that isn't enrolled, a template from another embedder, and `--identity` with no face detector.
  - It warns (but runs) when a rule excepts an id the run doesn't check: the example `live_only_me.jsonl` without `--identity` still masks everyone, as before.
  - The summary and `--metrics-json` report the face checks, matches, no-matches and unsure. The JSON is unchanged when `--identity` isn't used.

## How to check it
```bash
cd backend && VIBE_BACKEND=stub uv run pytest --ignore=tests/benchmark -q   # 2317 passed, 1 skipped
uv run pytest tests/identity tests/live/test_live_identity.py -q            # the 35 new tests
```
Run on macOS (arm64), stub backend, no GPU. `tests/live/test_live_identity.py` runs the real `LiveAnalyzer` and pipeline on synthetic frames with two people: a white body with a red face ("me"), and a green body with a blue face. With a red template, "me" is untouched on every drawn frame and the other person is boxed. With no labeler, or a template of nobody on camera, both are masked. With a blue template, it's the other way round. A failing embedder masks every frame whole.

With real models, which I haven't run (see Gotchas):
```bash
uv run python -m vibe.modules download sface yunet
uv run python -m vibe.modules.identity enroll webcam:0 --id id_me
uv run python -m vibe.live webcam:0 --log src/vibe/contract/examples/live_only_me.jsonl \
  --detectors tv-frcnn-mobile --detectors "yunet:weights=@yunet,threshold=0.6,grow=2.2" \
  --identity id_me -o only_me.mp4 --max-seconds 20
```
Use only the person rule from `live_only_me.jsonl` (header plus line 2): the plate rule is refused without a plate detector, as before.

## Decisions made
Proposed, not in the decisions log yet. They need the team's OK, then a D-row:
- **Template location:** `~/.vibe/identities` (`VIBE_IDENTITY_DIR`), per machine, never in the repo, `data/` or the cache.
- **Match rule:** accept at 0.363 and reject below 0.2. A rejection taints the track for good. A track needs 2 matches and holds for 1 s. A person takes a face only when the pairing is unambiguous, and two faces in one head area taint them.

## Next steps
- **Run it for real:** download `sface`, enroll on a webcam, run the command above, and check the output by eye. Then measure false accepts and false rejects on the F-09b consented clips (labels already support `identity="id_me"`) and the identity cost per frame with `vibe.benchmark.live`, hardware stated. Only then tune `reject`, `min_matches` and `max_age`.
- **Offline (the app):** label tracks after vision analysis without writing identities to the shared cache, and add an enrollment route and UI. Routes are shared files, so this needs a heads-up.
- **`add_rule(except_identities=...)` and the planner's "everyone except me" / "only I am visible"** (toolbox args are shared files, so this needs a heads-up). Today the planner still answers that F-52 isn't built.

## Gotchas
- **Not tested:** SFace (the weights aren't downloaded on my machine, so `SFaceEmbedder` has never run), a webcam, real people, Windows, and the RTX 5070. The stub tests only show the evidence and fail-closed logic, not recognition quality.
- **Identity is per track, not per frame.** The renderer applies a track's current identity to every buffered frame of it. If a bystander takes over "my" track id while no face is visible, the 1 s freshness limit is the only guard. A taint catches it as soon as their face is checked.
- **Turning away masks you** about 1 s after your last match (no face, no evidence). That's on purpose: unsure means masked.
- **Every detected face is embedded on every detection frame.** That's one extra YuNet on a small crop plus SFace per face. It isn't measured yet. If it's too slow, check only new or unsure tracks (R-3's plan) and keep the taint rule.
- The stub embedder's cosine is about colour hue: (0, 128, 255) matches blue. Pick test colours far apart (red, green, blue).
