"""``uv run python -m vibe.modules.identity <command>``: enroll a face for live mode (F-52).

enroll SOURCE --id ID [--seconds S] [--every N] [--faces SPEC] [--embedder NAME] [--force]
    Read SOURCE (a video file, or webcam:<device>) for S seconds (default 3), take every Nth
    frame (default 3), and store a template of the one face on them as ID (e.g. id_me).
    Only the person enrolling may be on camera: frames with no face or several faces are
    skipped, and frames that look like more than one person refuse to enroll.
list
    The identities enrolled on this machine, and where they are kept.
remove ID
    Delete an enrolled identity.

Templates are biometric data (D-017). They are kept in VIBE_IDENTITY_DIR (default
~/.vibe/identities), never in the repo or the shared cache, and never sent anywhere.
Exit codes: 0 on success, 2 when enrollment is refused or the input is bad.
"""

import argparse
import itertools
import sys
from collections.abc import Iterator
from pathlib import Path

import numpy as np

from vibe.live.errors import LiveError
from vibe.modules.identity.embedder import EMBEDDERS, make_embedder
from vibe.modules.identity.template import (
    enroll,
    enrolled,
    identity_dir,
    load,
    remove,
    save,
)
from vibe.modules.vision.detection import NotInstalled
from vibe.modules.vision.detectors import make_detector
from vibe.video import VideoError

DEFAULT_FACES = "yunet:weights=@yunet,threshold=0.6"
"""YuNet's own box (not grown): the embedder aligns the face itself."""

WEBCAM_PREFIX = "webcam:"


def _frames(source: str, seconds: float, every: int) -> Iterator[np.ndarray]:
    from vibe.live.source import FileSource, WebcamSource

    if source.startswith(WEBCAM_PREFIX):
        device = source[len(WEBCAM_PREFIX) :]
        if not device:
            raise ValueError("webcam:<device> needs a device, e.g. webcam:0")
        stream = WebcamSource(device)
    else:
        stream = FileSource(Path(source))
    with stream:
        start = None
        for frame in itertools.islice(stream, 0, None, every):
            start = frame.t if start is None else start
            if frame.t - start > seconds:
                break
            yield frame.image


def _enroll(args: argparse.Namespace) -> int:
    if args.id in enrolled() and not args.force:
        print(f"error: {args.id} is already enrolled; pass --force to replace it", file=sys.stderr)
        return 2
    if args.every < 1 or args.seconds <= 0:
        print("error: --every must be at least 1 and --seconds more than 0", file=sys.stderr)
        return 2
    faces = make_detector(args.faces)
    embedder = make_embedder(args.embedder)
    frames = _frames(args.source, args.seconds, args.every)
    template, report = enroll(args.id, frames, faces, embedder)
    path = save(template)
    print(
        f"enrolled {template.identity} with {template.embedder} from {report.used} of "
        f"{report.frames} frames (no face {report.no_face}, several faces {report.many_faces}, "
        f"not embedded {report.not_embedded}); kept at {path}"
    )
    return 0


def _list(_: argparse.Namespace) -> int:
    ids = enrolled()
    print(f"identity folder: {identity_dir()}")
    for identity in ids:
        t = load(identity)
        print(f"{identity}  {t.embedder}  {t.samples} frames")
    if not ids:
        print("nothing enrolled")
    return 0


def _remove(args: argparse.Namespace) -> int:
    if remove(args.id):
        print(f"removed {args.id}")
        return 0
    print(f"error: {args.id} isn't enrolled", file=sys.stderr)
    return 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m vibe.modules.identity",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("enroll", help="enroll a face from a video file or webcam")
    p.add_argument("source", help="a video file, or webcam:<device>")
    p.add_argument("--id", required=True, help="the identity tag, e.g. id_me (not a name)")
    p.add_argument("--seconds", type=float, default=3.0, help="seconds of video to read")
    p.add_argument("--every", type=int, default=3, help="use every Nth frame")
    p.add_argument("--faces", default=DEFAULT_FACES, help="face detector spec")
    p.add_argument("--embedder", choices=EMBEDDERS, default="sface")
    p.add_argument("--force", action="store_true", help="replace an existing enrollment")
    p.set_defaults(run=_enroll)
    p = sub.add_parser("list", help="list enrolled identities")
    p.set_defaults(run=_list)
    p = sub.add_parser("remove", help="delete an enrolled identity")
    p.add_argument("id")
    p.set_defaults(run=_remove)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return int(args.run(args))
    except (NotInstalled, LiveError, VideoError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
