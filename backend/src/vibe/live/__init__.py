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

Modules: ``source`` (``LiveFrame``, ``FileSource``, ``WebcamSource``), ``analyze``
(``LiveAnalyzer``), ``buffer`` (``DelayBuffer``), ``pipeline`` (``LivePipeline``, the fail-closed
core), ``sink`` (``FileSink``, ``NullSink``, ``TeeSink``), ``metrics``
(``LiveMetrics``), ``realtime`` (``run_realtime``, the capture thread and the drop-oldest queue)
and ``rules`` (``rule_masker``,
``check_live_rules``: F-51's standing rules as the pipeline's ``Masker``). ``vibe.live.vcam``
holds the virtual camera sink (F-54). It is not re-exported here, so the pyvirtualcam-adjacent
code stays out of this import. ``__main__`` is the CLI.
"""

from vibe.live.analyze import LiveAnalyzer
from vibe.live.buffer import DelayBuffer
from vibe.live.errors import LiveError
from vibe.live.metrics import LiveMetrics
from vibe.live.pipeline import LivePipeline, Masker, OutputFrame
from vibe.live.realtime import run_realtime
from vibe.live.rules import check_live_rules, rule_masker
from vibe.live.sink import FileSink, FrameSink, NullSink, TeeSink
from vibe.live.source import FileSource, FrameSource, LiveFrame, WebcamSource, webcam_input

__all__ = [
    "DelayBuffer",
    "FileSink",
    "FileSource",
    "FrameSink",
    "FrameSource",
    "LiveAnalyzer",
    "LiveError",
    "LiveFrame",
    "LiveMetrics",
    "LivePipeline",
    "Masker",
    "NullSink",
    "OutputFrame",
    "TeeSink",
    "WebcamSource",
    "check_live_rules",
    "rule_masker",
    "run_realtime",
    "webcam_input",
]
