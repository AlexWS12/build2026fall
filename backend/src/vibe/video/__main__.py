"""Command line for checking a clip by hand: ``uv run python -m vibe.video probe clip.mp4``.

``photo`` turns a photo into a one-frame video (F-60): ``photo shot.jpg shot.mp4`` writes the
MP4, and ``photo shot.jpg [--name NAME]`` stores it and creates a project on it instead.
"""

import argparse
import dataclasses
import json
import sys
import tempfile
from fractions import Fraction
from pathlib import Path

from pydantic import ValidationError

from vibe.storage import Storage, StorageError
from vibe.video.errors import VideoError
from vibe.video.photo import ImageError, photo_to_video
from vibe.video.probe import probe


def _json_default(value: object) -> object:
    if isinstance(value, Fraction):
        return str(value)  # exact, e.g. "30000/1001"
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"can't serialize {type(value).__name__}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m vibe.video", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    probe_cmd = commands.add_parser("probe", help="print a clip's metadata as JSON")
    probe_cmd.add_argument("path", type=Path)
    photo_cmd = commands.add_parser("photo", help="turn a photo into a one-frame MP4 (F-60)")
    photo_cmd.add_argument("path", type=Path, help="a JPEG, PNG or WebP")
    photo_cmd.add_argument(
        "out", type=Path, nargs="?", help="MP4 to write; without it, a project is created"
    )
    photo_cmd.add_argument("--name", help="the new project's name (default: the photo's)")
    args = parser.parse_args(argv)

    if args.command == "photo":
        if args.out is not None and args.name is not None:
            parser.error("--name names a new project: leave out OUT to create one")
        return _photo(args.path, args.out, args.name)
    try:
        info = probe(args.path)
    except (FileNotFoundError, VideoError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(json.dumps(dataclasses.asdict(info), default=_json_default, indent=2))
    return 0


def _photo(path: Path, out: Path | None, name: str | None) -> int:
    try:
        if out is not None:
            print(photo_to_video(path, out).model_dump_json(indent=2))
            return 0
        with tempfile.TemporaryDirectory(prefix="vibe-photo-") as tmp:
            video = Path(tmp) / f"{path.stem or 'photo'}.mp4"
            photo_to_video(path, video)
            project = Storage().create_project(video, name=name or path.stem)
    except (ImageError, StorageError, ValidationError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(project.info.model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
