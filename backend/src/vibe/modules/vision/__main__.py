"""Find and track targets in a video and cache them: ``uv run python -m vibe.modules.vision``.

    detectors                     list every detector, what it finds and its license
    analyze VIDEO -d SPEC ...     detect + track, write detections and tracks to the cache
    retrack VIDEO --from KEY      new tracks from cached detections (other tracker or settings)
    list VIDEO                    the cached detection and track keys for a video
    default VIDEO --key KEY       mark a cached track set as the one the app uses for this video
    describe VIDEO "in red"       which tracks match a description (F-13): yes / no / unsure
                                  ("in a grey t-shirt with a bag" is answered part by part)

Every cached track set is a column in ``python -m vibe.benchmark report``, which is how models
are compared. Times printed here are wall time on this machine, for orientation only.

The cache is keyed by the video's hash, so these commands read the video to hash it (and
``analyze`` to decode it) but never copy it into the data folder.
"""

import argparse
import sys
from collections import Counter
from pathlib import Path

from pydantic import ValidationError

from vibe.modules import ModuleError
from vibe.modules.vision import cache
from vibe.modules.vision.analyze import analyze_video, retrack
from vibe.modules.vision.describe import VideoDescriber, combine
from vibe.modules.vision.detection import NotInstalled
from vibe.modules.vision.detectors import DETECTORS, make_detector
from vibe.modules.vision.stitch import HeadSettings, StitchSettings, post_settings, postprocess
from vibe.modules.vision.tracking import TRACKERS, Tracker, TrackerSettings
from vibe.storage import Storage, StorageError
from vibe.video import VideoError


def _tracker_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--stitch", action="store_true", help="join track fragments (F-10b)")
    parser.add_argument(
        "--heads", action="store_true", help="uncertain face boxes on heads no face box covers"
    )
    defaults = TrackerSettings()
    parser.add_argument("--tracker", choices=sorted(TRACKERS), default="iou")
    for name, field in TrackerSettings.model_fields.items():
        parser.add_argument(
            f"--{name.replace('_', '-')}",
            type=float,
            default=getattr(defaults, name),
            help=field.description,
        )


def _tracker(args: argparse.Namespace) -> Tracker:
    settings = TrackerSettings(
        **{name: getattr(args, name) for name in TrackerSettings.model_fields}
    )
    return TRACKERS[args.tracker](settings)


def _post(args: argparse.Namespace) -> tuple[StitchSettings | None, HeadSettings | None]:
    return (StitchSettings() if args.stitch else None, HeadSettings() if args.heads else None)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m vibe.modules.vision",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--data-dir", type=Path, default=None, help="Default: VIBE_DATA_DIR, else <repo>/data."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("detectors", help="list every detector and its license")

    analyze = commands.add_parser("analyze", help="detect and track, write the cache")
    analyze.add_argument("video", type=Path)
    analyze.add_argument(
        "-d",
        "--detector",
        action="append",
        required=True,
        metavar="SPEC",
        help="name or name:option=value,... (repeat for several, e.g. a person and a face model)",
    )
    analyze.add_argument("--every", type=int, default=1, help="detect on every Nth frame")
    _tracker_args(analyze)

    again = commands.add_parser("retrack", help="re-run tracking on cached detections")
    again.add_argument("video", type=Path)
    again.add_argument("--from", dest="key", required=True, help="a detections cache key")
    _tracker_args(again)

    listing = commands.add_parser("list", help="cached keys for a video")
    listing.add_argument("video", type=Path)

    default = commands.add_parser("default", help="mark a track set as the video's default")
    default.add_argument("video", type=Path)
    default.add_argument("--key", required=True, help="a tracks cache key (see `list`)")

    describe = commands.add_parser("describe", help="which tracks match a description")
    describe.add_argument("video", type=Path)
    describe.add_argument("description", help='e.g. "in red"')
    describe.add_argument("--label", default="person", help="which tracks to ask about")
    describe.add_argument("--key", default=None, help="a tracks cache key (default: the video's)")
    describe.add_argument("--all", action="store_true", help="also list the tracks answered no")
    return parser


def _summary(tracks: list, seconds: dict[str, float] | None, frames: int) -> None:
    labels = Counter(t.label for t in tracks)
    keyframes = sum(len(t.keyframes) for t in tracks)
    unsure = sum(k.state == "uncertain" for t in tracks for k in t.keyframes)
    found = ", ".join(f"{n} {label}" for label, n in sorted(labels.items())) or "nothing"
    print(f"tracks:  {len(tracks)} ({found}); {keyframes} keyframes, {unsure} uncertain")
    if seconds:
        stages = "  ".join(f"{k} {1000 * v / max(frames, 1):.1f}" for k, v in seconds.items())
        print(f"ms per sampled frame ({frames} frames, this machine): {stages}")


def _detectors() -> int:
    print(f"{'name':16} {'license':34} {'needs':20} finds")
    for name, info in DETECTORS.items():
        print(f"{name:16} {info.license:34} {info.needs:20} {info.finds}")
    return 0


def _analyze(storage: Storage, args: argparse.Namespace) -> int:
    # Detectors and tracker first: missing weights or packages fail before any video is read.
    detectors = [make_detector(spec) for spec in args.detector]
    for spec, det in zip(args.detector, detectors, strict=True):
        info = DETECTORS[spec.partition(":")[0].strip()]
        if not info.permissive:
            print(f"warning: {det.name} is {info.license}", file=sys.stderr)
        print(f"detector {det.name} on {getattr(det, 'device', 'cpu')}")
    tracker = _tracker(args)
    sha = cache.video_sha256(args.video)
    analysis = analyze_video(args.video, detectors, tracker, every=args.every)
    det_key = cache.detections_key(detectors, args.every)
    stitch_with, heads = _post(args)
    trk_key = cache.tracks_key(
        det_key,
        tracker.name,
        tracker.settings,
        post_settings(stitch_with, heads),
        version=getattr(tracker, "version", 1),
    )
    cache.save_detections(storage, sha, det_key, analysis.detections)
    tracks = postprocess(analysis.tracks, stitch_with, heads)
    tracks = cache.save_tracks(storage, sha, trk_key, tracks)
    print(f"video:   {args.video.name} ({sha[:12]})")
    print(f"detections key: {det_key}")
    print(f"tracks key:     {trk_key}")
    _summary(tracks, analysis.seconds, analysis.frames)
    return 0


def _retrack(storage: Storage, args: argparse.Namespace) -> int:
    sha = cache.video_sha256(args.video)
    detections = cache.load_detections(storage, sha, args.key)
    tracker = _tracker(args)
    stitch_with, heads = _post(args)
    tracks = postprocess(retrack(detections, tracker), stitch_with, heads)
    trk_key = cache.tracks_key(
        args.key,
        tracker.name,
        tracker.settings,
        post_settings(stitch_with, heads),
        version=getattr(tracker, "version", 1),
    )
    tracks = cache.save_tracks(storage, sha, trk_key, tracks)
    print(f"tracks key: {trk_key}")
    _summary(tracks, None, len(detections.frames))
    return 0


def _list(storage: Storage, args: argparse.Namespace) -> int:
    sha = cache.video_sha256(args.video)
    default = cache.default_tracks_key(storage, sha)
    for kind, keys in (
        ("detections", cache.detection_keys(storage, sha)),
        ("tracks", cache.track_keys(storage, sha)),
    ):
        print(f"{kind}:")
        for key in keys or ["(none)"]:
            print(f"  {key}{'  (default)' if kind == 'tracks' and key == default else ''}")
    return 0


def _default(storage: Storage, args: argparse.Namespace) -> int:
    sha = cache.video_sha256(args.video)
    cache.set_default_tracks(storage, sha, args.key)
    print(f"default tracks for {args.video.name} ({sha[:12]}): {args.key}")
    return 0


def _describe(storage: Storage, args: argparse.Namespace) -> int:
    sha = cache.video_sha256(args.video)
    tracks = cache.load_tracks(storage, sha, args.key)
    if tracks is None:
        raise cache.CacheError(f"no cached tracks for {args.video.name}; run `analyze` first")
    scene = tracks
    tracks = [t for t in scene if t.label == args.label]
    describer = VideoDescriber(storage, sha, args.video)
    each = describer.ask_each(tracks, args.description, scene)
    verdicts = {t.track_id: combine(v[t.track_id] for v in each.values()) for t in tracks}

    def tally(answers: dict) -> str:
        counts = Counter(answers.values())
        return ", ".join(f"{counts[v]} {v}" for v in ("yes", "unsure", "no"))

    print(f"judge: {describer.judge.name}; {len(tracks)} {args.label} tracks")
    if len(each) > 1:
        for criterion, answers in each.items():
            print(f"  {criterion!r}: {tally(answers)}")
    print(f"verdicts: {tally(verdicts)}")
    shown = [t for t in tracks if args.all or verdicts[t.track_id] != "no"]
    for track in shown:
        first, last = track.keyframes[0].t, track.keyframes[-1].t
        print(f"  {verdicts[track.track_id]:6} {track.track_id}  {first:.2f}s to {last:.2f}s")
    if len(shown) < len(tracks):
        print(
            f"  ({len(tracks) - len(shown)} tracks that are surely not a match; --all lists them)"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "detectors":
        return _detectors()
    storage = Storage(args.data_dir)
    run = {
        "analyze": _analyze,
        "retrack": _retrack,
        "list": _list,
        "default": _default,
        "describe": _describe,
    }[args.command]
    try:
        return run(storage, args)
    except (
        NotInstalled,
        ModuleError,
        cache.CacheError,
        StorageError,
        VideoError,
        ValidationError,
        ValueError,
        FileNotFoundError,
    ) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
