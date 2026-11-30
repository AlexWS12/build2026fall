"""Live mode (F-53): apply the edit rules to a stream while it runs.

The live path runs in order, one frame at a time:

1. capture: a frame source reads a webcam or a file as if it were a camera (``source``);
2. per-frame analysis: detectors and the tracker look at each frame as it arrives;
3. delay buffer: frames wait a short, fixed time so tracks can look a little ahead;
4. render: each frame leaves the buffer and gets the standing rules applied;
5. sink: the masked frame is written out (a file, or nowhere).

Nothing on the per-frame path calls the network. Models and rules are loaded before the stream
starts. If a frame cannot be analysed or masked in time, it is masked whole (fail closed), so a
raw frame never leaves the pipeline.

This package currently holds the frame sources only. ``LiveFrame`` is one captured frame,
``FileSource`` plays a video file as a camera would, and ``WebcamSource`` reads a real camera
through PyAV.
"""

from vibe.live.source import FileSource, FrameSource, LiveFrame, WebcamSource, webcam_input

__all__ = [
    "FileSource",
    "FrameSource",
    "LiveFrame",
    "WebcamSource",
    "webcam_input",
]
