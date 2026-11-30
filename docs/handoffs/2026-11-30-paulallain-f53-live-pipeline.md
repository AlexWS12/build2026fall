---
author: paulallain
date: 2026-11-30
branch: paulallain/f53-live-pipeline
features: [F-53]
base: main @ a79b4c8 (F-51 merged, #67)
head: 53aaaec
status: ready for review
---

# F-53: live pipeline, run on a file or a webcam with `python -m vibe.live`

> **Shared files changed, heads-up needed:**
> - **Renderer blur (`render/effects.py`):** large regions are now blurred at reduced resolution, which changes exports slightly (a little softer on smooth pictures).
> - **Trackers (`modules/vision/tracking.py`):** new `Tracker.forget(before)`. `_TrackBuilder` numbers ids with a counter instead of `len(_labels)`. Batch analysis never calls `forget`, so its output is unchanged.
> - **`docs/ARCHITECTURE.md`:** D-028 (Proposed).
>
> There are no contract, toolbox, API or dependency changes. Feature freeze: this merges after the 12-04 demo unless the sprint lead says otherwise.

## What changed
- **New package `backend/src/vibe/live/`**:
  - `source`: a file played as a camera, or a webcam through PyAV.
  - `analyze`: detection every N frames, plus the tracker with bounded memory.
  - `buffer`: holds raw frames for `delay`.
  - `pipeline`: renders each frame as it leaves the buffer, and fails closed.
  - `rules`: standing rules through the shared `FrameRenderer`, and refuses what live can't apply.
  - `sink`: MP4 output or nothing.
  - `metrics` and `realtime`: a capture thread and a queue that drops the oldest frame.
  - `__main__`: the CLI.
- **The delay is lookahead.** Frames are rendered when they leave the buffer, so detections up to `t + delay` count. With F-51's lead-in, a person is masked from the first frame they appear in, even between detection frames (tested).
- **Fail closed.** A frame goes out all black, with a reason, when:
  - no detection has succeeded yet;
  - the detector stalled;
  - analysis failed within `hold`;
  - the buffer had to release the frame early;
  - the masker failed.
  
  Settings that would let a person through are refused: `keep < delay + hold + 1`, or `delay < every / fps + hold`.
- **Faster blur (D5, option B+C):** block-average to about 48 px, blur in float32, then upsample bilinearly. Measured with `vibe.benchmark.blur` (below).

## How to check it
```
cd backend
uv run pytest tests/live -q
uv run python -m vibe.live clip.mp4 --log src/vibe/contract/examples/live_only_me.jsonl --detectors stub:color=red -o out.mp4
uv run python -m vibe.benchmark.blur
```
Use only the person rule from `live_only_me.jsonl`: the plate rule is refused unless a plate detector is configured, and that refusal is correct. Use `webcam:<device>` as the source for a camera. On Windows that is the DirectShow name, listed by `ffmpeg -list_devices true -f dshow -i dummy`.

## Results
- **Tests:** `uv run pytest --ignore=tests/benchmark -q` gave 2204 passed, 4 skipped. `ruff check` and `ruff format --check` are clean.
- **Blur benchmark** (i5-12450H, Windows 11, numpy 2.5.4, CPU, strength 0.5, p50):

  | Frame and box | Old blur | New blur |
  |---|---|---|
  | 720p, 200×300 box | 21.6 ms | 3.6 ms |
  | 720p, 400×600 box | 103.8 ms | 12.6 ms |
  | 1080p, quarter frame | 285.2 ms | 23.0 ms |

  Compared with the old blur, the new one differs by 0.1–0.8 levels on average and 4 at most, on smooth test pictures.
- **CLI run** (12th-gen Intel laptop, RTX 3050 Laptop present but unused; 5 s, 320×240, 30 fps clip with a red square; `stub:color=red`, every 3, delay 1.0, `--realtime`):
  - 150 frames in, 150 out; 0 dropped; 0 masked whole;
  - pipeline stage: p50 2.9 ms, p95 8.6 ms;
  - latency: p50 1000 ms, which equals the delay;
  - output: 30.02 fps.
  
  No red is left on any decoded output frame.
- **Real detectors and a real webcam** (RTX 3050 Laptop 4 GB, 12th-gen Intel, Windows 11, `torch 2.11.0+cu128`). Detectors: `tv-frcnn-mobile` on the GPU and `yunet:weights=@yunet,threshold=0.6,grow=2.2` on the CPU, every 3, delay 1.0. Gotcha: these are not RTX 5070 numbers.

  | | Synthetic clip 640×360, `--realtime` | Webcam 1280×720, 20 s |
  |---|---|---|
  | Frames read / processed / dropped | 240 / 233 / 7 | 610 / 356 / 254 (42 %) |
  | Masked whole / analysis errors | 0 / 0 | 0 / 0 |
  | Pipeline per frame p50 / p95 | 0.5 / 45.9 ms | 11.1 / 97.7 ms |
  | MP4 write p50 | 2.6 ms | 11.1 ms |
  | Latency p50 / p95 | 1.02 / 1.06 s | 1.33 / 2.05 s |
  | Output fps | 29.0 | 18.4 |

  - **Masking:** the synthetic clip has no people, so it only measures speed. In the webcam run, five sampled output frames showed the person covered by a blurred box. The other frames weren't checked one by one.
  - **720p doesn't keep up yet:** detection frames take about 100 ms, so the driver drops the oldest frames (no frame goes out unmasked).
- **Not tested:**
  - the RTX 5070;
  - other detectors.

  The stub numbers say nothing about real live fps.

## Decisions
- **D-028 (Proposed):** live runs as a local Python process; webcams are captured with PyAV; raw frames are buffered and rendered when they leave the buffer; no window and no audio for now; the blur runs at reduced resolution.

## Next steps
- **Measure on the RTX 5070** with real detectors (YuNet and a person detector), at 720p, running the CLI with `--metrics-json`.
- **Follow-up work:**
  - an async detector thread (detection is inline today, so a slow detector drops frames; 42 % at 720p on the 3050);
  - a `--size` CLI flag to ask the webcam for a lower resolution (`WebcamSource` already takes `size`);
  - head boxes for missed faces on the live path (D-022 is offline only), so "blur faces" is less safe live for now;
  - F-54: a virtual camera sink;
  - F-55: `set_masker` / rules mid-stream;
  - F-52: identity, since `except_identities` masks everyone until it exists.

## Gotchas
- **Rule time ranges** are in stream time in live mode.
- **Offline runs** (a file without `--realtime`) block instead of dropping frames. Their fps is decoder speed, not playback rate.
- **Flushed frames:** the last `delay` seconds are flushed at the end of the stream and are not counted in the fps.
- **`--detectors` is required:** `stub:color=red` only finds red blocks.
- **Lead-in masking:** masks start `HOLD_SECONDS` before a track's first keyframe, so the last half-second before someone appears is already masked.
