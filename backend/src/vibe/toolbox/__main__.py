"""Run any tool from the command line: ``uv run python -m vibe.toolbox <tool> --args '{...}'``.

Edit tools append their op to a timeline: a file (``--log``, the contract's JSONL format) or a
project in ``VIBE_DATA_DIR`` (``--project``). Query tools print what they found.
``python -m vibe.toolbox <tool> --help`` lists a tool's arguments.
"""

import argparse
import json
import os
import re
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from vibe.contract import OP_ADAPTER, History, Op, OpLog, TimelineState, Track, new_id
from vibe.modules.topics import topic_judge
from vibe.modules.transcribe import Transcript
from vibe.storage import Project, Storage, StorageError
from vibe.toolbox.context import LoudnessError, OpSink, ToolContext
from vibe.toolbox.registry import TOOLS, call_tool
from vibe.toolbox.spec import ToolError, ToolSpec
from vibe.toolbox.tools import DRAWN_BOXES_BLOCK_CLIPS

_TRACKS = TypeAdapter(list[Track])

NEEDS_DURATION = ("resolve_time", "keep_range")
"""Tools that read the video's length, so they need ``--duration``."""

EXAMPLES = {
    "find_objects": '{"label": "face"}',
    "resolve_time": '{"phrase": "first half"}',
    "find_speech": '{"text": "hola"}',
    "find_topic": '{"topic": "the weather"}',
    "find_on_screen": '{"label": "dog"}',
    "find_silences": '{"min_seconds": 2}',
    "add_mask": '{"targets": ["trk_1"], "effect": {"type": "blur"}, '
    '"time_range": {"start": 0, "end": 5}}',
    "cut_range": '{"time_range": {"start": 10, "end": 20}}',
    "cut_ranges": '{"time_ranges": [{"start": 10, "end": 20}, {"start": 30, "end": 40}]}',
    "keep_range": '{"time_range": {"start": 10, "end": 20}}',
    "mute": '{"time_range": {"start": 10, "end": 20}}',
    "mute_ranges": '{"time_ranges": [{"start": 10, "end": 20}, {"start": 30, "end": 40}]}',
    "unmute": '{"time_range": {"start": 12, "end": 15}}',
    "denoise": '{"time_range": {"start": 10, "end": 20}, "strength": 0.5}',
    "isolate_voice": '{"time_range": {"start": 10, "end": 20}, "strength": 0.8}',
    "move_clip": '{"clip": 3, "index": 1}',
    "remove_clip": '{"clip": -1}',
    "undo": '{"count": 3}',
    "redo": '{"count": "all"}',
}


CLIP_TOOLS = ("move_clip", "remove_clip")
"""Clip changes (F-62). On a project with boxes drawn by hand they're refused, as in the API.
The project's video is joined in the new order the next time the app plays it."""


class CliError(Exception):
    """Bad input to the CLI itself (a file it can't read, args that aren't a JSON object)."""


def _type_name(annotation: object) -> str:
    """``list[str]``, ``TimeRange | None``: readable, without module paths."""
    if isinstance(annotation, type):
        return annotation.__name__
    return re.sub(r"\b(?:\w+\.)+(\w+)", r"\1", str(annotation))


def _arguments_help(spec: ToolSpec) -> str:
    lines = ["arguments (pass them as one JSON object with --args):"]
    for name, field in spec.args.model_fields.items():
        need = "required" if field.is_required() else f"default {field.default!r}"
        lines.append(f"  {name}: {_type_name(field.annotation)} ({need})")
        if field.description:
            lines.append(f"      {field.description}")
    if spec.name in NEEDS_DURATION:
        lines.append("\nneeds --duration SECONDS (the length of the video)")
    if spec.name in EXAMPLES:
        lines.append(f"\nexample:\n  --args '{EXAMPLES[spec.name]}'")
    return "\n".join(lines)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m vibe.toolbox", description=__doc__)
    commands = parser.add_subparsers(dest="tool", required=True, metavar="<tool>")
    for spec in TOOLS.values():
        cmd = commands.add_parser(
            spec.name,
            help=f"[{spec.kind}] {spec.description}",
            description=spec.description,
            epilog=_arguments_help(spec),
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )
        cmd.add_argument("--args", default="{}", help="the tool's arguments as a JSON object")
        where = cmd.add_mutually_exclusive_group()
        where.add_argument("--log", type=Path, help="timeline .jsonl file to append to")
        where.add_argument("--project", help="project id in VIBE_DATA_DIR to write to")
        cmd.add_argument(
            "--tracks",
            type=Path,
            help="tracks .json to search (find_objects, find_on_screen; required)",
        )
        cmd.add_argument(
            "--transcript",
            type=Path,
            help="transcript .json to search (find_speech, find_topic; required). find_topic "
            "reads it with VIBE_BACKEND's topic judge: keywords on stub, a model otherwise",
        )
        cmd.add_argument(
            "--video",
            type=Path,
            help="video or audio file to listen to (find_silences; required)",
        )
        cmd.add_argument(
            "--duration", type=float, help="video length in seconds (resolve_time, keep_range)"
        )
        cmd.add_argument("--request-id", help="request id for the ops (default: a new one)")
    return parser


def _load_args(text: str) -> dict:
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CliError(f"--args isn't valid JSON: {exc}") from None
    if not isinstance(value, dict):
        raise CliError('--args must be a JSON object, e.g. \'{"label": "face"}\'')
    return value


class _TimelineFile:
    """A timeline .jsonl outside any project (e.g. a copy of a contract example).

    Appends one line per op in one write and syncs it, like ``storage.Project.append_many``;
    it never rewrites the file, so a concurrent writer's ops can't be lost. For a project's
    timeline, use ``--project``, which goes through storage itself.
    """

    def __init__(self, path: Path) -> None:
        self.path = path

    def append(self, op: Op) -> Op:
        return self.append_many([op])[0]

    def _read(self) -> OpLog:
        text = self.path.read_text(encoding="utf-8")
        if text and not text.endswith("\n"):
            # Appending after a half-written line would glue the op onto it and make the
            # whole file unreadable. Refuse; the person removes the broken line first.
            raise CliError(f"{self.path} ends with an incomplete line; remove it first")
        return OpLog.from_jsonl(text)

    def append_many(self, ops: Sequence[Op]) -> list[Op]:
        batch = self._read().append_many(ops)  # validates all first; raises before writing
        lines = "".join(OP_ADAPTER.dump_json(op, exclude_none=True).decode() + "\n" for op in batch)
        with self.path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(lines)
            f.flush()
            os.fsync(f.fileno())
        return batch

    def state(self) -> TimelineState:
        return self._read().state()

    def history(self) -> History:
        return self._read().history()


def _open_timeline(args: argparse.Namespace) -> OpSink:
    if args.project is not None:
        try:
            return Storage().open_project(args.project)
        except StorageError as exc:
            raise CliError(str(exc)) from None
    if not args.log.is_file():
        raise CliError(f"no timeline file at {args.log}")
    return _TimelineFile(args.log)


def _load_tracks(path: Path) -> list[Track]:
    try:
        return _TRACKS.validate_json(path.read_bytes())
    except (OSError, ValidationError) as exc:
        raise CliError(f"can't read tracks {path}: {exc}") from None


def _load_transcript(path: Path) -> Transcript:
    try:
        return Transcript.model_validate_json(path.read_bytes())
    except (OSError, ValidationError) as exc:
        raise CliError(f"can't read transcript {path}: {exc}") from None


class _FileLoudness:
    """``ToolContext.loudness`` for a file given with ``--video``: measured, not cached."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def levels(self) -> tuple[float, Sequence[float]]:
        from vibe.modules.loudness import HOP_S, measure_levels
        from vibe.video import NoAudioStream, VideoError

        try:
            return HOP_S, measure_levels(str(self.path))
        except NoAudioStream:
            raise LoudnessError("it has no sound") from None
        except (VideoError, OSError) as exc:
            raise LoudnessError(str(exc)) from None


def _run(args: argparse.Namespace) -> str:
    spec = TOOLS[args.tool]
    if spec.kind == "edit" and args.log is None and args.project is None:
        raise CliError(
            f"{spec.name} is an edit tool: pass --log <timeline.jsonl> or --project <id>"
        )
    tool_args = _load_args(args.args)
    timeline = _open_timeline(args) if spec.kind == "edit" else None  # query tools don't write
    if spec.name in CLIP_TOOLS and isinstance(timeline, Project) and timeline.user_tracks():
        raise CliError(DRAWN_BOXES_BLOCK_CLIPS)
    ctx = ToolContext(
        request_id=args.request_id or new_id("req"),
        source="user",
        log=timeline,
        duration=args.duration,
        tracks=_load_tracks(args.tracks) if args.tracks is not None else None,
        transcript=_load_transcript(args.transcript) if args.transcript is not None else None,
        topics=topic_judge() if spec.name == "find_topic" else None,
        loudness=_FileLoudness(args.video) if args.video is not None else None,
    )
    return call_tool(spec.name, tool_args, ctx).model_dump_json(indent=2)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        output = _run(args)
    except (CliError, ToolError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
