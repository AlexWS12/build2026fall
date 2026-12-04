"""Live mode by hand, e.g.::

    uv run python -m vibe.live clip.mp4 --log rules.jsonl --detectors stub:color=red -o out.mp4

SOURCE is a video file, or ``webcam:<device>`` for a camera. ``--log`` is a timeline .jsonl whose
standing rules are applied; without it frames pass through (still failing closed on analysis
errors). ``--detectors`` is required and repeatable: each is a detector spec, the same as
``VisionAnalysis`` takes (``stub:color=red`` is the test detector and finds nothing real).

``--sink file`` (the default) writes an H.264 MP4 to ``-o``; ``--sink null`` keeps nothing and only
counts. ``--sink vcam`` (F-54) sends the masked frames to a virtual camera, so another app can use
the live feed as its webcam. It needs OBS Studio's Virtual Camera driver on Windows (OBS 26+) and
the extra: ``uv sync --inexact --extra vcam`` in ``backend/``. Start and stop OBS's virtual camera
once before the first run, and keep OBS's own virtual camera off while this runs. The feed is about
``--delay`` behind the input. It shows black before the first frame, while no frame has arrived for
2 s, and at the end of the run. ``-o`` is optional with ``vcam``: if given, the run also records an
MP4 to it, the same as ``--sink file``. The camera is opened before the MP4 is created, so a missing
driver leaves no output behind.
For a file, the run goes as fast as it can unless ``--realtime`` (or ``--sink vcam``) plays it at
its own frame rate. An offline run waits for the pipeline rather than dropping frames, so nothing
is dropped.
``--max-seconds`` stops a run after that much wall time; ``--loop`` needs it, since a looping file
never ends. Prints a summary; ``--metrics-json`` also writes the numbers and the hardware they came
from as JSON.

``--identity id_me`` (F-52) keeps an enrolled person visible where a rule's ``except_identities``
names them. Their face and person tracks are checked against the template enrolled with
``python -m vibe.modules.identity enroll``; anyone not matched, or not matched for sure, stays
masked. It needs a face detector among ``--detectors``. ``--embedder`` picks the model (``sface``,
or ``stub`` for the test colours) and must be the one the template was enrolled with. Without
``--identity``, a rule's ``except_identities`` spares nobody (a warning says so).

``--watch`` (F-55) changes the rules while the run goes: the run re-reads ``--log`` when the file
changes and swaps the new rules in between two frames. Change them from chat, in another terminal::

    uv run python -m vibe.live say "always blur faces" --log rules.jsonl
    uv run python -m vibe.live say "stop blurring faces" --log rules.jsonl

``say`` plans the request (templates, no LLM), runs ``add_rule`` / ``remove_rule`` / ``undo`` /
``redo`` on a copy of the log, checks it for live mode and replaces the file in one step. A change
the run can't apply is refused and the old rules stay. Frames already in the delay buffer keep the
old rules as well as the new ones, so a removed rule never unmasks them. Without ``--watch`` the
file is read once, at the start, as before. With ``--watch`` the file may not exist yet (no rules
until ``say`` writes one).

Exit codes: 0 on a finished run, 2 for bad input (an unknown detector, a rule no detector can
find, an unreadable log, a missing ``-o`` for the file sink, an ``-o`` that is not an ``.mp4``,
``--loop`` without ``--max-seconds``, a ``--delay`` too short for ``--every`` and ``--hold``, an
``--every`` that detects less often than every 0.5 s, an ``--identity`` that isn't enrolled or has
no face detector, and for ``--sink vcam`` a missing vcam extra, an OBS driver, a webcam source that
is the OBS Virtual Camera itself, or a source of odd size), with the reason on stderr.
"""

import argparse
import contextlib
import dataclasses
import json
import logging
import sys
import threading
from pathlib import Path
from typing import Any

from vibe.contract import OpLog, TimelineState
from vibe.live.analyze import LiveAnalyzer
from vibe.live.control import (
    LiveRules,
    RuleChangeRefused,
    RuleFileWatcher,
    RuleSet,
    describe_rules,
    read_rules,
)
from vibe.live.errors import LiveError
from vibe.live.metrics import LiveMetrics
from vibe.live.pipeline import LivePipeline, PipelineStats
from vibe.live.realtime import run_realtime
from vibe.live.rules import check_live_rules, rule_masker
from vibe.live.sink import FileSink, TeeSink
from vibe.live.source import FileSource, FrameSource, WebcamSource
from vibe.modules import doctor
from vibe.modules.identity import EMBEDDERS, IdentityLabeler, load, make_embedder
from vibe.modules.identity.tracks import MatchSettings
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
    parser.add_argument("--sink", choices=["file", "null", "vcam"], default="file")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="the .mp4 to write (file sink: required; vcam: optional, also records)",
    )
    parser.add_argument("--realtime", action="store_true", help="play a file at its frame rate")
    parser.add_argument("--loop", action="store_true", help="loop a file (ends with --max-seconds)")
    parser.add_argument("--max-seconds", type=float, help="stop after this much wall time")
    parser.add_argument("--metrics-json", type=Path, help="also write the metrics as JSON here")
    parser.add_argument(
        "--identity", metavar="ID", help="an enrolled identity to keep visible, e.g. id_me"
    )
    parser.add_argument(
        "--embedder", choices=EMBEDDERS, default="sface", help="face embedder (default: sface)"
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="re-read --log when it changes and apply its rules mid-stream (F-55; see say)",
    )
    return parser


def _say_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m vibe.live say",
        description="Change the standing rules of a live run started with --log FILE --watch, "
        'from a chat request: "always blur faces", "stop blurring faces", "undo" (F-55).',
    )
    parser.add_argument("request", help='the chat request, e.g. "always blur faces"')
    parser.add_argument("--log", type=Path, required=True, help="the rules file the run watches")
    parser.add_argument(
        "--detectors",
        action="append",
        metavar="SPEC",
        help="the run's detector specs; only needed when no run is watching --log",
    )
    parser.add_argument(
        "--identity",
        metavar="ID",
        help='the run\'s --identity, for "except me"; only needed when no run is watching --log',
    )
    return parser


def _load_rules(path: Path, labels: frozenset[str]) -> RuleSet:
    """``--watch``: the log the run starts with, as the first ``RuleSet``. A file that doesn't
    exist yet is an empty log, so ``say`` can write the first rule."""
    if not path.exists():
        return RuleSet((), TimelineState())
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CliError(f"can't read timeline {path}: {exc}") from None
    try:
        return read_rules(text, labels)
    except RuleChangeRefused as exc:
        raise CliError(f"timeline {path}: {exc}") from None


def _load_state(path: Path) -> TimelineState:
    try:
        return OpLog.from_jsonl(path.read_text(encoding="utf-8")).state()
    except (OSError, ValueError) as exc:  # ValueError covers ContractError and ValidationError
        raise CliError(f"can't read timeline {path}: {exc}") from None


OWN_CAMERA_NAME = "OBS Virtual Camera"
"""The device ``--sink vcam`` writes to on Windows (pyvirtualcam's OBS backend name)."""


def _check_not_own_camera(device: str) -> None:
    """``--sink vcam`` writes to the OBS Virtual Camera, so reading it back would feed the
    output into its own input."""
    if device.strip().casefold() == OWN_CAMERA_NAME.casefold():
        raise CliError(
            "--sink vcam can't read the OBS Virtual Camera it writes to: it would read its own "
            "output. Use another webcam as the source"
        )


def _check_args(args: argparse.Namespace) -> None:
    if args.loop and args.max_seconds is None:
        raise CliError(
            "--loop needs --max-seconds: a looping file never ends, so the run would never stop"
        )
    if args.watch and args.log is None:
        raise CliError("--watch needs --log, the rules file to watch")
    if not args.detectors:
        raise CliError(
            "pass at least one detector with --detectors, e.g. --detectors stub:color=red "
            "(the test detector, which finds only red blocks)"
        )
    if args.sink == "vcam" and args.source.startswith(WEBCAM_PREFIX):
        _check_not_own_camera(args.source[len(WEBCAM_PREFIX) :])
    if args.sink == "null":
        if args.output is not None:
            raise CliError("--sink null writes nothing, so -o/--output does nothing; drop one")
        return
    if args.output is None:
        if args.sink == "file":
            raise CliError(
                "the file sink needs -o/--output, the .mp4 to write (or use --sink null)"
            )
        return  # vcam without -o: the camera only
    _check_output(args)


def _check_output(args: argparse.Namespace) -> None:
    if args.output.suffix.lower() != ".mp4":
        raise CliError(f"live output is an .mp4 file, got {args.output.name}")
    if not args.source.startswith(WEBCAM_PREFIX):
        if Path(args.output).resolve() == Path(args.source).resolve():
            raise CliError(f"{args.output} is the source video: it would be overwritten")


def _open_source(args: argparse.Namespace) -> FrameSource:
    if args.source.startswith(WEBCAM_PREFIX):
        device = args.source[len(WEBCAM_PREFIX) :]
        if not device:
            raise CliError("webcam:<device> needs a device, e.g. webcam:0")
        return WebcamSource(device)
    return FileSource(Path(args.source), realtime=_plays_in_real_time(args), loop=args.loop)


def _open_sink(args: argparse.Namespace, source: FrameSource) -> Any:
    if args.sink == "null":
        return _CountingSink()
    if args.sink == "file":
        return FileSink(args.output, fps=source.fps, size=source.size)
    # The camera opens first, so a missing driver fails before any output file exists. It is
    # imported here, not at module level, so the CLI stays import-light.
    from vibe.live.vcam import VirtualCamSink

    camera = VirtualCamSink(fps=source.fps, size=source.size)
    if args.output is None:
        return camera
    try:
        recording = FileSink(args.output, fps=source.fps, size=source.size)
    except BaseException:
        with contextlib.suppress(Exception):  # keep the recording's error, not the close's
            camera.close()
        raise
    return TeeSink(camera, recording)


def _virtual_camera(sink: Any) -> Any:
    """The VirtualCamSink in an opened ``--sink vcam``: the sink itself, or one of a TeeSink's
    sinks (F-54)."""
    from vibe.live.vcam import VirtualCamSink

    return next(s for s in getattr(sink, "sinks", (sink,)) if isinstance(s, VirtualCamSink))


def _destination(args: argparse.Namespace, camera: Any) -> str:
    if args.sink == "null":
        return "null sink"
    if args.sink == "file":
        return str(args.output)
    text = f'virtual camera "{camera.device}"'
    return text if args.output is None else f"{text} (+ {args.output})"


def _is_offline_file(args: argparse.Namespace, source: FrameSource) -> bool:
    """True for a file not played in real time. It runs as fast as it can, so the capture thread
    must wait for room rather than drop frames; a webcam or a real-time file drops instead."""
    return isinstance(source, FileSource) and not _plays_in_real_time(args)


def _plays_in_real_time(args: argparse.Namespace) -> bool:
    """A file plays at its own frame rate with ``--realtime``, and always into the virtual camera:
    the camera shows the newest frame at its own pace, so an unpaced file would fast-forward."""
    return args.realtime or args.sink == "vcam"


def _stats_dict(stats: PipelineStats) -> dict[str, Any]:
    return dataclasses.asdict(stats)


def _format_ms(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1f} ms"


def _format_summary(
    source: str,
    metrics: LiveMetrics,
    stats: PipelineStats,
    hardware: Any,
    destination: str,
    vcam_stats: dict[str, Any] | None,
) -> str:
    summary = metrics.summary()
    gpus = ", ".join(f"{g.name} {g.vram_gb} GB" for g in hardware.gpus) or "no NVIDIA GPU"
    lines = [
        f"live run: {source} -> {destination}",
        f"hardware: {hardware.cpu}; {hardware.os}; GPU: {gpus}",
        f"frames in {stats.frames_in}, out {stats.frames_out}, dropped {summary['dropped']}",
    ]
    if stats.masked_whole:
        reasons = ", ".join(f"{k} {v}" for k, v in sorted(stats.masked_whole.items()))
        lines.append(f"masked whole: {stats.masked_whole_total} ({reasons})")
    else:
        lines.append("masked whole: 0")
    lines.append(f"analysis errors: {stats.analysis_errors}")
    if vcam_stats is not None:
        lines.append(
            f"virtual camera: sent {vcam_stats['sent']}, repeats {vcam_stats['repeats']}, "
            f"black when stale {vcam_stats['stale_black']}, "
            f"send p50 {_format_ms(vcam_stats['send_p50_ms'])}"
        )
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


def _identity(args: argparse.Namespace) -> IdentityLabeler | None:
    if args.identity is None:
        return None
    template = load(args.identity)  # FileNotFoundError says how to enroll
    # An identity lapses no later than the lookahead after its last match, so a shorter --delay
    # can't leave a track counted as the enrolled person while an unsure face shows (#84 review).
    settings = MatchSettings(max_age=min(MatchSettings.max_age, args.delay))
    return IdentityLabeler(template, make_embedder(args.embedder), settings)


def _check_identity(args: argparse.Namespace, state: TimelineState, labels: frozenset[str]) -> None:
    """Refuse ``--identity`` without a face detector; warn about rules whose exceptions this run
    can't honour (they still mask everyone, which is safe, but likely not what was meant)."""
    if args.identity is not None and "face" not in labels:
        raise CliError(
            "--identity needs a face detector among --detectors (e.g. "
            '"yunet:weights=@yunet,threshold=0.6,grow=2.2"): identity is checked on faces'
        )
    named = sorted({i for rule in state.rules for i in rule.except_identities})
    unknown = [i for i in named if i != args.identity]
    if unknown:
        print(
            f"warning: rules keep {', '.join(unknown)} visible, but this run checks "
            f"{args.identity or 'no identity'}, so they are masked like everyone else "
            "(pass --identity to enable it)",
            file=sys.stderr,
        )


def _run(args: argparse.Namespace) -> None:
    _check_args(args)
    if args.watch:
        state = TimelineState()  # read below, once the detectors' labels are known
    else:
        state = _load_state(args.log) if args.log is not None else TimelineState()
    analyzer = LiveAnalyzer.from_specs(
        args.detectors,
        tracker=args.tracker,
        every=args.every,
        keep=args.keep,
        identity=_identity(args),
    )
    live_rules: LiveRules | None = None
    if args.watch:
        live_rules = LiveRules(_load_rules(args.log, analyzer.labels))
        state = live_rules.current.state
    check_live_rules(state, analyzer.labels)
    _check_identity(args, state, analyzer.labels)
    masker = live_rules if live_rules is not None else rule_masker(state)

    source = _open_source(args)
    sink: Any = None
    try:
        # Built after the source opens, because the delay is checked against its frame rate. Both
        # this and the sink refuse before any output file is created.
        pipeline = LivePipeline(masker, analyzer, delay=args.delay, hold=args.hold, fps=source.fps)
        sink = _open_sink(args, source)
        camera = _virtual_camera(sink) if args.sink == "vcam" else None
        destination = _destination(args, camera)
    except BaseException:
        if sink is not None:
            with contextlib.suppress(Exception):
                sink.close()
        source.close()
        raise

    metrics = LiveMetrics()
    stop = threading.Event()
    timer = None
    if args.max_seconds is not None:
        timer = threading.Timer(args.max_seconds, stop.set)
        timer.daemon = True
        timer.start()
    watcher = None
    between_frames = None
    if live_rules is not None:
        watcher = RuleFileWatcher(
            args.log,
            live_rules,
            analyzer.labels,
            identity=args.identity,
            report=lambda line: print(line, file=sys.stderr, flush=True),
        )
        rules = live_rules

        def between_frames() -> None:
            rules.apply_pending(pipeline.newest_t)

        watcher.start()
        print(
            f'watching {args.log} for rule changes: python -m vibe.live say "..." --log {args.log}',
            file=sys.stderr,
            flush=True,
        )
    try:
        run_realtime(
            source,
            pipeline,
            sink,
            metrics=metrics,
            queue_size=DEFAULT_QUEUE_SIZE,
            stop=stop,
            drop_when_full=not _is_offline_file(args, source),
            between_frames=between_frames,
        )  # closes the sink and the source itself
    finally:
        if timer is not None:
            timer.cancel()
        if watcher is not None:
            watcher.stop()

    stats = pipeline.stats
    hardware = doctor.probe()
    vcam_stats = camera.stats if camera is not None else None
    summary = _format_summary(args.source, metrics, stats, hardware, destination, vcam_stats)
    if analyzer.identity is not None:
        checks = analyzer.identity.stats
        summary += (
            f"\nidentity {analyzer.identity.identity}: {checks.checks} face checks, "
            f"{checks.matches} match, {checks.no_matches} no match, {checks.unsure} unsure"
        )
    if watcher is not None and live_rules is not None:
        summary += (
            f"\nrule changes: {live_rules.applied} applied, {watcher.refused} refused; "
            f"rules at the end: {describe_rules(live_rules.current.state)}"
        )
    print(summary)
    if args.metrics_json is not None:
        report = {
            "hardware": hardware.as_dict(),
            "metrics": metrics.summary(),
            "pipeline": _stats_dict(stats),
        }
        if vcam_stats is not None:
            report["vcam"] = vcam_stats
        if analyzer.identity is not None:
            report["identity"] = dataclasses.asdict(analyzer.identity.stats)
        args.metrics_json.write_text(json.dumps(report, indent=2), encoding="utf-8")


def say_main(argv: list[str]) -> int:
    """``python -m vibe.live say "…" --log FILE``: change a watching run's rules (F-55). Prints
    the reply; exit 0 when the rules changed, 1 when the request was answered without a change
    (a question, a refusal), 2 for bad input."""
    from vibe.live.chat import identity_for, labels_for, say  # keeps the planner out of a run

    args = _say_parser().parse_args(argv)
    logging.basicConfig(level=logging.ERROR)
    try:
        labels = None
        if args.detectors:
            labels = LiveAnalyzer.from_specs(args.detectors).labels
        labels, watching = labels_for(args.log, labels)
        identity = identity_for(args.log, args.identity)
        result = say(args.request, args.log, labels, identity=identity)
    except (LiveError, NotInstalled, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(result.reply)
    if result.changed and not watching:
        print(
            f"(no live run is watching {args.log} now; a run started with --log {args.log} "
            "--watch will use these rules)"
        )
    return 0 if result.changed else 1


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "say":  # a video file named "say" can still be given as ./say
        return say_main(argv[1:])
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
