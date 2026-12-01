"""Live mode by hand, e.g.::

    uv run python -m vibe.live clip.mp4 --log rules.jsonl --detectors stub:color=red -o out.mp4

SOURCE is a video file, or ``webcam:<device>`` for a camera. ``--log`` is a timeline .jsonl whose
standing rules are applied; without it frames pass through (still failing closed on analysis
errors). ``--detectors`` is required and repeatable: each is a detector spec, the same as
``VisionAnalysis`` takes (``stub:color=red`` is the test detector and finds nothing real).

``--sink file`` (the default) writes an H.264 MP4 to ``-o``; ``--sink null`` keeps nothing and only
counts. For a file, the run goes as fast as it can unless ``--realtime`` plays it at its own frame
rate. An offline run waits for the pipeline rather than dropping frames, so nothing is dropped.
``--max-seconds`` stops a run after that much wall time; ``--loop`` needs it, since a looping file
never ends. Prints a summary; ``--metrics-json`` also writes the numbers and the hardware they came
from as JSON.

Exit codes: 0 on a finished run, 2 for bad input (an unknown detector, a rule no detector can
find, an unreadable log, a missing ``-o``, ``--loop`` without ``--max-seconds``, a ``--delay`` too
short for ``--every`` and ``--hold``, an ``--every`` that detects less often than every 0.5 s),
with the reason on stderr.
"""

import argparse
import dataclasses
import json
import sys
import threading
from pathlib import Path
from typing import Any

from vibe.contract import OpLog, TimelineState
from vibe.live.analyze import LiveAnalyzer
from vibe.live.errors import LiveError
from vibe.live.metrics import LiveMetrics
from vibe.live.pipeline import LivePipeline, PipelineStats
from vibe.live.realtime import run_realtime
from vibe.live.rules import check_live_rules, rule_masker
from vibe.live.sink import FileSink
from vibe.live.source import FileSource, FrameSource, WebcamSource
from vibe.modules import doctor
from vibe.modules.vision.detection import NotInstalled
from vibe.render import UnsupportedEdit
from vibe.video import VideoError

WEBCAM_PREFIX = "webcam:"
DEFAULT_QUEUE_SIZE = 8
"""Captured frames that may wait for the main thread (see ``run_realtime``)."""


class CliError(Exception):
    """Bad input to the CLI itself. The message says what to change."""


class _CountingSink:
    """``--sink null``: takes the frames and counts them. Keeps no images."""

    def __init__(self) -> None:
        self.frames = 0
        self.closed = False

    def write(self, image: Any, t: float) -> None:
        self.frames += 1

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> "_CountingSink":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m vibe.live",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("source", help="a video file, or webcam:<device> for a camera")
    parser.add_argument("--log", type=Path, help="timeline .jsonl whose standing rules to apply")
    parser.add_argument(
        "--detectors",
        action="append",
        metavar="SPEC",
        help="a detector spec, e.g. stub:color=red (repeat for more); required",
    )
    parser.add_argument("--tracker", default="iou", help="tracker name (default: iou)")
    parser.add_argument("--every", type=int, default=3, help="run detectors every Nth frame")
    parser.add_argument("--delay", type=float, default=1.0, help="lookahead in seconds")
    parser.add_argument("--hold", type=float, default=0.5, help="seconds a detection covers")
    parser.add_argument("--keep", type=float, default=5.0, help="seconds of keyframes kept")
    parser.add_argument("--sink", choices=["file", "null"], default="file")
    parser.add_argument("-o", "--output", type=Path, help="the .mp4 to write (file sink)")
    parser.add_argument("--realtime", action="store_true", help="play a file at its frame rate")
    parser.add_argument("--loop", action="store_true", help="loop a file (ends with --max-seconds)")
    parser.add_argument("--max-seconds", type=float, help="stop after this much wall time")
    parser.add_argument("--metrics-json", type=Path, help="also write the metrics as JSON here")
    return parser


def _load_state(path: Path) -> TimelineState:
    try:
        return OpLog.from_jsonl(path.read_text(encoding="utf-8")).state()
    except (OSError, ValueError) as exc:  # ValueError covers ContractError and ValidationError
        raise CliError(f"can't read timeline {path}: {exc}") from None


def _check_args(args: argparse.Namespace) -> None:
    if args.loop and args.max_seconds is None:
        raise CliError(
            "--loop needs --max-seconds: a looping file never ends, so the run would never stop"
        )
    if not args.detectors:
        raise CliError(
            "pass at least one detector with --detectors, e.g. --detectors stub:color=red "
            "(the test detector, which finds only red blocks)"
        )
    if args.sink == "file":
        if args.output is None:
            raise CliError(
                "the file sink needs -o/--output, the .mp4 to write (or use --sink null)"
            )
        if args.output.suffix.lower() != ".mp4":
            raise CliError(f"live output is an .mp4 file, got {args.output.name}")
        if not args.source.startswith(WEBCAM_PREFIX):
            if Path(args.output).resolve() == Path(args.source).resolve():
                raise CliError(f"{args.output} is the source video: it would be overwritten")
    elif args.output is not None:
        raise CliError("--sink null writes nothing, so -o/--output does nothing; drop one")


def _open_source(args: argparse.Namespace) -> FrameSource:
    if args.source.startswith(WEBCAM_PREFIX):
        device = args.source[len(WEBCAM_PREFIX) :]
        if not device:
            raise CliError("webcam:<device> needs a device, e.g. webcam:0")
        return WebcamSource(device)
    return FileSource(Path(args.source), realtime=args.realtime, loop=args.loop)


def _open_sink(args: argparse.Namespace, source: FrameSource) -> Any:
    if args.sink == "null":
        return _CountingSink()
    return FileSink(args.output, fps=source.fps, size=source.size)


def _is_offline_file(args: argparse.Namespace, source: FrameSource) -> bool:
    """True for a file not played in real time. It runs as fast as it can, so the capture thread
    must wait for room rather than drop frames; a webcam or a real-time file drops instead."""
    return isinstance(source, FileSource) and not args.realtime


def _stats_dict(stats: PipelineStats) -> dict[str, Any]:
    return dataclasses.asdict(stats)


def _format_ms(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1f} ms"


def _format_summary(
    args: argparse.Namespace, metrics: LiveMetrics, stats: PipelineStats, hardware: Any
) -> str:
    summary = metrics.summary()
    gpus = ", ".join(f"{g.name} {g.vram_gb} GB" for g in hardware.gpus) or "no NVIDIA GPU"
    lines = [
        f"live run: {args.source} -> {args.output if args.sink == 'file' else 'null sink'}",
        f"hardware: {hardware.cpu}; {hardware.os}; GPU: {gpus}",
        f"frames in {stats.frames_in}, out {stats.frames_out}, dropped {summary['dropped']}",
    ]
    if stats.masked_whole:
        reasons = ", ".join(f"{k} {v}" for k, v in sorted(stats.masked_whole.items()))
        lines.append(f"masked whole: {stats.masked_whole_total} ({reasons})")
    else:
        lines.append("masked whole: 0")
    lines.append(f"analysis errors: {stats.analysis_errors}")
    for name, stage in summary["stages"].items():
        lines.append(
            f"stage {name}: {stage['count']} calls, p50 {_format_ms(stage['p50_ms'])}, "
            f"p95 {_format_ms(stage['p95_ms'])}"
        )
    latency = summary["latency"]
    lines.append(
        f"latency: p50 {_format_ms(latency['p50_ms'])}, p95 {_format_ms(latency['p95_ms'])}, "
        f"max {_format_ms(latency['max_ms'])}"
    )
    fps = summary["output_fps"]
    rate = (
        "output fps: n/a (fewer than two frames)"
        if fps is None
        else f"output fps: {fps:.2f} over {summary['wall_s']:.2f} s"
    )
    lines.append(
        f"{rate}; {summary['flushed']} frames flushed at end of stream (not counted in the fps)"
    )
    return "\n".join(lines)


def _run(args: argparse.Namespace) -> None:
    _check_args(args)
    state = _load_state(args.log) if args.log is not None else TimelineState()
    analyzer = LiveAnalyzer.from_specs(
        args.detectors, tracker=args.tracker, every=args.every, keep=args.keep
    )
    check_live_rules(state, analyzer.labels)

    source = _open_source(args)
    try:
        # Built after the source opens, because the delay is checked against its frame rate. Both
        # this and the sink refuse before any output file is created.
        pipeline = LivePipeline(
            rule_masker(state), analyzer, delay=args.delay, hold=args.hold, fps=source.fps
        )
        sink = _open_sink(args, source)
    except BaseException:
        source.close()
        raise

    metrics = LiveMetrics()
    stop = threading.Event()
    timer = None
    if args.max_seconds is not None:
        timer = threading.Timer(args.max_seconds, stop.set)
        timer.daemon = True
        timer.start()
    try:
        run_realtime(
            source,
            pipeline,
            sink,
            metrics=metrics,
            queue_size=DEFAULT_QUEUE_SIZE,
            stop=stop,
            drop_when_full=not _is_offline_file(args, source),
        )  # closes the sink and the source itself
    finally:
        if timer is not None:
            timer.cancel()

    stats = pipeline.stats
    hardware = doctor.probe()
    print(_format_summary(args, metrics, stats, hardware))
    if args.metrics_json is not None:
        report = {
            "hardware": hardware.as_dict(),
            "metrics": metrics.summary(),
            "pipeline": _stats_dict(stats),
        }
        args.metrics_json.write_text(json.dumps(report, indent=2), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        _run(args)
    except (
        CliError,
        LiveError,
        UnsupportedEdit,
        NotInstalled,
        VideoError,
        ValueError,
        OSError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
