---
author: paulallain
date: 2026-11-30
branch: paulallain/f54-virtual-camera
features: [F-54]
base: main @ 3527f8a (F-53 merged, #69 via #78)
head: 676d822
status: ready for review
---

# F-54: the live feed as a virtual camera (`python -m vibe.live --sink vcam`)

Follows [the F-53 handoff](2026-11-30-paulallain-f53-live-pipeline.md).

> **Shared files changed, heads-up needed:**
> - **Dependencies:** a new opt-in extra `vcam = ["pyvirtualcam>=0.15"]` in `backend/pyproject.toml` and `uv.lock`. Nobody's install changes unless they ask for `--extra vcam`. pyvirtualcam is **GPL-2.0**: not AGPL, imported only when `--sink vcam` is used.
> - **`docs/ARCHITECTURE.md`:** D-029 (Proposed).
>
> Feature freeze: this is a new feature for the live demo segment, so it needs the sprint lead's OK, as F-53 did. The rest of the app is untouched.

## What changed
- **`live/vcam.py`: `VirtualCamSink`.** Sends the masked feed to a virtual camera; on Windows that's "OBS Virtual Camera", the driver that ships with OBS Studio.
  - **Pacing:** a sender thread runs at the source fps and repeats the newest frame. `write` stores the frame and returns, so the camera never stalls the pipeline.
  - **Fail closed:** it shows only frames the pipeline wrote. It shows black before the first frame, after 2 s without a new frame, and for 0.5 s when the run ends.
  - **Errors:** a missing extra or driver raises `LiveError` with install steps. A sender error comes back on the next `write` or `close`.
- **`live/sink.py`:**
  - `TeeSink` writes one stream to several sinks; it closes all of them even if one fails.
  - `check_frame` is now public, so `vcam.py` can share it.
- **Fix to F-53 (webcam timestamps):** `WebcamSource` stamped frames with `time.monotonic()`, which ticks every 15.6 ms on Windows. Two frames handed over back to back got the same `t`, and the pipeline stopped the run (`frames must arrive in increasing stream time`). A 3-minute run in OBS stopped this way at about 80 s. It now uses `time.perf_counter()` and nudges a tie forward by 1 µs, with a test. This bug is on main too and would have cut the demo segment.
- **CLI:**
  - `--sink vcam`. `-o` is optional with it and also records the MP4.
  - The camera opens before any output file exists, so a missing driver leaves nothing behind.
  - A video file always plays in real time into the camera.
  - The summary adds a `virtual camera:` line, and `--metrics-json` a `vcam` key.

## How to check it
```
cd backend
uv sync --inexact --extra vcam          # plus cu128/vision for real detectors
uv run pytest tests/live -q             # fake camera, no driver needed
uv run python -m vibe.live "webcam:<name>" --log rules.jsonl --detectors tv-frcnn-mobile --detectors "yunet:weights=@yunet,threshold=0.6,grow=2.2" --every 3 --delay 1.0 --sink vcam -o live_demo.mp4 --max-seconds 20
```
While it runs, pick **"OBS Virtual Camera"** as a camera in OBS ("Video Capture Device") or in a video call. To capture it from the command line, run `ffmpeg -f dshow -video_size 1280x720 -i "video=OBS Virtual Camera" -t 8 seen.mp4`. The size must match the webcam.

## Results
- **Tests:** `uv run pytest --ignore=tests/benchmark -q` gives 2309 passed and 4 skipped (Windows 11). `ruff check` and `ruff format --check` are clean.
- **Real run:** RTX 3050 Laptop 4 GB, 12th-gen Intel, Windows 11, OBS Studio 32.1.2, pyvirtualcam 0.15.0, webcam at 1280×720. Detectors: `tv-frcnn-mobile` and YuNet, every 3, delay 1.0, `--sink vcam -o`. Two runs of 20 s:

  | | Run 1 | Run 2, with ffmpeg capturing the virtual camera at the same time |
  |---|---|---|
  | Frames processed / dropped | 415 / 265 | 388 / 289 |
  | Masked whole / analysis errors | 0 / 0 | 0 / 0 |
  | Frames sent to the camera (30 fps) / repeats / black when stale | 696 / 338 / 0 | 693 / 353 / 0 |
  | `send` p50 | 2.3 ms | 2.5 ms |
  | Pipeline output fps | 19.2 | 18.2 |
  | Latency p50 | 1.31 s | 1.33 s |

  - **What another app sees.** In run 2, 8 s were captured from "OBS Virtual Camera" with ffmpeg, the way a video app reads it. In all 8 frames sampled, one per second, the person was covered by a blurred box and the room was shown. In run 1, 5 frames sampled from the MP4 recording looked the same. The other frames weren't checked one by one.
  - **Cost.** The camera's own cost is the `send` time above. The fps differences against F-53's runs (20.2 fps without the camera) are within run-to-run variation, and run 2 also had ffmpeg encoding on the same laptop. No slowdown is shown.
- **Odd sizes are refused** as a precaution (the OBS driver uses NV12, which is 4:2:0). It isn't verified on a device.
- **In OBS:** OBS Studio 32.1.2 with a "Video Capture Device" source set to "OBS Virtual Camera", during a 3-minute run with the fix above. The user reports that it looked right: the feed was live and the person was masked. The run was stopped by hand, so it printed no summary and there are no numbers from it.
- **Not tested:** macOS and Linux (v4l2loopback), Unity Capture, the RTX 5070, and the demo laptop.

## Decisions
- **D-029 (Proposed):** pyvirtualcam in the opt-in `vcam` extra; OBS's driver on Windows; a paced sender thread; black before, when stale and at the end.

## Demo segment (updated from F-53)
1. On the demo laptop: `uv sync --inexact --extra cu128 --extra vision --extra vcam`, `uv run python -m vibe.modules download yunet`, and OBS Studio installed. Do one warm-up run so the Faster R-CNN weights are cached.
2. Start the command above with `--max-seconds 60` or more.
3. **After it starts** (the models take a few seconds to load), add "OBS Virtual Camera" in OBS or the video call. The camera only appears while it is fed, and shows black until the first masked frame, about `--delay` later.
4. Walk in and out of the frame. Point out:
   - the person is blurred from the first frame they appear in;
   - the feed is about 1.3 s behind;
   - the summary printed at the end.
5. Keep **OBS's own "Start Virtual Camera" off**: it uses the same device.
6. **Fallback** if the camera doesn't open: drop `--sink vcam`, record with `-o`, and play the MP4 (the F-53 script).

## Next steps
- Rehearse on the demo laptop.
- Follow-ups from F-53 still apply: an async detector thread, `--size` for the webcam, and live head boxes. Webcam drops are about 35–40 % at 720p on the 3050.

## Gotchas
- **"Could not find output pin" or "Could not set video options"** when reading "OBS Virtual Camera": nothing is feeding it yet, or the requested size doesn't match.
- **`--sink vcam` on a file:** the file plays at its own frame rate, not as fast as it decodes.
- **No audio** on the camera (D-028).
