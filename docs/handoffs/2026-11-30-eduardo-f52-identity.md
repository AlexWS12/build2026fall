---
author: eduardo
date: 2026-11-30
branch: eduardo/f52-identity
features: [F-52]
base: v0.6.0 @ 48fd77d
head: (see the PR)
status: ready for review
---

# F-52, live first: enroll a face, then `vibe.live --identity id_me` keeps only that person visible

This is a feature, opened during the Sprint 7 freeze at Eduardo's call. It shouldn't merge before the demo unless the sprint lead agrees. It changes no contract, toolbox, API or dependency files. `except_identities` and `Track.identity` were already in the contract (F-51), and the renderer already spared a track whose identity a rule names. Nothing ever set `Track.identity` until now. Shared-ish files touched: `live/analyze.py` and `live/__main__.py` (Paul's F-53), and `docs/ARCHITECTURE.md`. New code is in `backend/src/vibe/modules/identity/`.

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
- **macOS webcam fix:** the webcam runs below needed it. It shipped on its own in [AlexWS12/build2026fall#79](https://github.com/AlexWS12/build2026fall/pull/79) ([2026-11-30-eduardo-fix-macos-webcam.md](2026-11-30-eduardo-fix-macos-webcam.md)), so it's no longer on this branch.
- **Rebased on `main` at `48fd77d`**, after F-54 (#80, the virtual camera). `live/__main__.py` conflicted with F-54 in the docstring's exit codes, the printed summary and the metrics JSON. Both are kept: the vcam stats and the identity line and key. The `--identity` flag works with any `--sink`, but `--sink vcam` with `--identity` hasn't been run.
- **Enroll CLI** (`e57be39`): webcam errors print one line and exit 2, instead of a traceback.

## How to check it
```bash
cd backend && VIBE_BACKEND=stub uv run pytest --ignore=tests/benchmark -q   # 2350 passed, 1 skipped (after the rebase on 48fd77d)
uv run pytest tests/identity tests/live/test_live_identity.py -q            # the 35 identity tests
```
Run on macOS (arm64), stub backend, no GPU. `tests/live/test_live_identity.py` runs the real `LiveAnalyzer` and pipeline on synthetic frames with two people: a white body with a red face ("me"), and a green body with a blue face. With a red template, "me" is untouched on every drawn frame and the other person is boxed. With no labeler, or a template of nobody on camera, both are masked. With a blue template, it's the other way round. A failing embedder masks every frame whole.

**SFace smoke test** (macOS arm64, CPU, OpenCV 5.1.0). The weights came from `download sface --pin`: sha256 `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79`, 38,696,353 bytes, the same as the OpenCV Zoo LFS pointer. It isn't pinned in `models.json` yet (a shared file).
- `make_embedder("sface")` loads.
- A grey frame and a 2 % box both return `None` (unsure). The single grey-frame call took 6.2 ms, including warm-up; that's one call, not a benchmark.
- `enroll` on a 3 s ffmpeg `testsrc2` clip refuses with exit 2: "only 0 of 30 frames … no face 29, … not embedded 1". YuNet at 0.6 found one false face on the test pattern, the crop re-check couldn't align it, so it stayed unsure.
- No real face has been embedded yet. The only clips here are Pexels stock with no consent from the people in them (`clips.json`), so I didn't enroll anyone from them.

**Webcam run, enrolled person only** (Apple M2 MacBook Pro, FaceTime HD camera at 640×480, macOS, CPU; YuNet faces at threshold 0.6 and grow 2.2, every 3, delay 1.0, rule "blur faces except id_me", 20 s). Run from the user's own shell: processes started by Claude Code couldn't open the camera.
- **Enroll:** used 32 of 32 frames.
- **Live:** 487 frames out, 122 dropped. Identity made 163 face checks: 163 matched, 0 didn't, 0 unsure. Output fps was 24.19, with latency p50 1.10 s and p95 1.76 s.
- **Checked by eye** (one frame per second, plus the first 40 frames one by one):
  - The face is sharp from frame 22 to the end, including side views and turning away.
  - Frames 8–21 are blurred over the face, while a hand was at it and the head turned. That's most likely a short face track that ended before its second match, which counts as unsure, so masked.
  - Frames 0–7 show the face with a hand on it and aren't blurred. YuNet found no face there, and a face rule only masks detected faces (D-022's head boxes aren't on the live path).
  - Frames 418–419 (15.4 s) are all black: "no detection soon after". The capture stalled for about 1.4 s (frame gaps between 15.6 and 17.0 s). That's F-53 failing closed, not identity.
- In this first run, no second face reached the detector.

**Webcam run with a second person** (same setup and settings; the other person stood beside me, face in view the whole run):
- **Live:** 575 frames out, 44 dropped, 1 masked whole ("no detection soon after"). Identity made 384 face checks (two faces per detection frame): 192 matched, 126 didn't, 66 unsure. Output fps was 29.07, with latency p50 1.20 s and p95 1.33 s.
- **Checked by eye** (one frame per second): my face is sharp, and the other face is under a blur box on every sampled frame.
- **Leak scan over every output frame:** YuNet (threshold 0.6) and SFace on the rendered MP4.
  - 574 of 575 frames show a face that matches me.
  - Only frames 523–524 (18.3 s) had a face that wasn't me: a hand holding food in the bottom-left corner, which YuNet took for a face. I checked those frames by eye. The other person's face was blurred in all of them.
  - So no sharp face of anyone else got through.
- **Caveat:** one 19 s run, one bystander, mostly side by side and front-facing. It says nothing about false-accept rates. That still needs the consented-clip benchmark.

To repeat the webcam runs (from your own terminal on a Mac; the rules file holds one `add_rule` with `category: "face"`, `except_identities: ["id_me"]` and a blur effect):
```bash
uv run python -m vibe.modules download sface --pin   # until the hash is pinned in models.json
uv run python -m vibe.modules.identity enroll webcam:0 --id id_me
uv run python -m vibe.live webcam:0 --log faces_except_me.jsonl \
  --detectors "yunet:weights=@yunet,threshold=0.6,grow=2.2" \
  --identity id_me --every 3 --delay 1.0 --max-seconds 20 -o only_me.mp4
```
Not run yet: the **person** rule (`live_only_me.jsonl`, header plus line 2) with a person detector (`--detectors tv-frcnn-mobile`, which needs torchvision weights), so face-to-person pairing has only been tested with the stub.

## Decisions made
Proposed, not in the decisions log yet. They need the team's OK, then a D-row:
- **Template location:** `~/.vibe/identities` (`VIBE_IDENTITY_DIR`), per machine, never in the repo, `data/` or the cache.
- **Match rule:** accept at 0.363 and reject below 0.2. A rejection taints the track for good. A track needs 2 matches and holds for 1 s. A person takes a face only when the pairing is unambiguous, and two faces in one head area taint them.

## Next steps
- **Pin the SFace hash** in `models.json` (shared file; the hash is above).
- **Person rule on a webcam:** the same run with `live_only_me.jsonl` and a person detector, checking that my body stays visible and the other person's is masked.
- **Measure:** false accepts and false rejects on the F-09b consented clips (labels already support `identity="id_me"`) and the identity cost per frame with `vibe.benchmark.live`, hardware stated. Only then tune `reject`, `min_matches` and `max_age`.
- **Offline (the app):** label tracks after vision analysis without writing identities to the shared cache, and add an enrollment route and UI. Routes are shared files, so this needs a heads-up.
- **`add_rule(except_identities=...)` and the planner's "everyone except me" / "only I am visible"** (toolbox args are shared files, so this needs a heads-up). Today the planner still answers that F-52 isn't built.

## Gotchas
- **Tested on real faces:** two 20 s webcam runs on one Mac, with me and one other person (above). **Not tested:** the person rule on a real camera, more than one bystander, Windows, and the RTX 5070. No false-accept rate exists yet.
- **Commands started by Claude Code can't open a Mac camera:** `av.open` (and plain `ffmpeg -f avfoundation`) waits forever, with no error, without camera permission. Run camera commands yourself (`!` in the session, or your own terminal).
- **macOS: two copies of libavdevice.** Both `av` and `opencv-python` ship it, and loading both prints `objc: Class AVFFrameReceiver is implemented in both …`. The enroll CLI and `vibe.live --identity` load both. objc warns of "mysterious crashes", which matters most for the webcam (AVFoundation). It isn't new to F-52 (F-53 with YuNet already loads both). It didn't break either webcam run.
- **Identity is per track, not per frame.** The renderer applies a track's current identity to every buffered frame of it. If a bystander takes over "my" track id while no face is visible, the 1 s freshness limit is the only guard. A taint catches it as soon as their face is checked.
- **Turning away masks you** about 1 s after your last match (no face, no evidence). That's on purpose: unsure means masked.
- **Every detected face is embedded on every detection frame.** That's one extra YuNet on a small crop plus SFace per face. It isn't measured yet. If it's too slow, check only new or unsure tracks (R-3's plan) and keep the taint rule.
- The stub embedder's cosine is about colour hue: (0, 128, 255) matches blue. Pick test colours far apart (red, green, blue).
