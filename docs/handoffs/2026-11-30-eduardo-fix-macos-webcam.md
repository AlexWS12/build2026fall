---
author: eduardo
date: 2026-11-30
branch: eduardo/fix-macos-webcam
features: [F-53]
base: v0.6.0 @ 3527f8a
head: 5e49d8a
status: ready for review
---

# macOS webcam: `WebcamSource` retries EAGAIN instead of ending the stream

Found while testing F-52 on a MacBook (branch `eduardo/f52-identity`, PR after the demo). On macOS, `python -m vibe.live webcam:0 ...` (and anything else reading `WebcamSource`) stopped on the first frame after the one read on open, with `LiveError: webcam '0' stopped delivering frames: [Errno 35] Resource temporarily unavailable`. AVFoundation answers "no frame ready yet" with EAGAIN (`av.error.BlockingIOError`). The old reader pulled frames from a single `container.decode()` generator, and an exception ends a generator for good. F-53 was only run on a Windows webcam, where DirectShow blocks instead. It's a bug fix in F-53's file, with no shared files, so it fits the freeze.

## What changed
- **`live/source.py`, `WebcamSource._next_av_frame`:**
  - It reads one packet per fresh `demux()` call and decodes it, keeping any extra decoded frames in a small queue.
  - EAGAIN sleeps 2 ms and asks again, for up to `READ_TIMEOUT` (5 s). After that, `LiveError` says the camera gave no frame for 5 s.
  - Other FFmpeg errors raise `LiveError` as before. A flush packet with nothing left in it is the end of the stream.
- **`tests/live/test_source.py`:** the fake PyAV container now fakes `demux` instead of `decode`, so the existing open/timestamp test still runs. There are two new tests:
  - EAGAIN between frames is retried, and the frames still come through;
  - a camera that only ever says EAGAIN raises after 5 s.

## How to check it
```bash
cd backend && VIBE_BACKEND=stub uv run pytest --ignore=tests/benchmark -q   # 2284 passed, 1 skipped
```
On a Mac with a camera (run from your own terminal: macOS asks for camera access the first time):
```bash
cd backend && VIBE_TEST_WEBCAM=0 uv run pytest tests/live/test_source.py -q -k real_webcam
uv run python -m vibe.live webcam:0 --detectors "yunet:weights=@yunet,threshold=0.6,grow=2.2" --sink null --max-seconds 10
```
Seen working: two 20 s `vibe.live webcam:0` runs on an Apple M2 MacBook Pro (FaceTime HD camera, 640×480). They gave 487 and 575 frames out, at 24.19 and 29.07 fps, with no capture errors. Not run here: the `VIBE_TEST_WEBCAM` test itself, and Windows or Linux cameras after the change (the read path changed for them too, so a quick webcam run on Windows before the demo would be good).

## Decisions made
None.

## Next steps
- Someone on Windows: one `vibe.live webcam:<name>` run to confirm DirectShow still reads normally.

## Gotchas
- **macOS: two copies of libavdevice.** `av` and `opencv-python` both ship it, and loading both prints `objc: Class AVFFrameReceiver is implemented in both …`. It didn't break these runs, but it's the class AVFoundation capture uses, so suspect it first if a Mac webcam run crashes oddly.
- **Commands started by Claude Code may not get the camera.** On macOS, `av.open` (and plain `ffmpeg -f avfoundation`) waited forever without camera permission, with no error. Run camera commands from your own terminal.
