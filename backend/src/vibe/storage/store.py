"""Project storage on disk: one folder per project, videos stored once, a shared analysis cache.

Layout (docs/ARCHITECTURE.md, "Storage"; decision D-014)::

    <data dir>/
      settings.json                           the Settings page: models and API keys (mode 600)
      videos/<sha256>.<ext>                   each uploaded video, stored once
      cache/<sha256>/<kind>/<key>.json        AI analysis per video (tracks, transcript...); F-08
      projects/<project_id>/
        project.json                          ProjectInfo (a multi-clip one lists its clips)
        timeline.jsonl                        the op log (contract file format)
        chat.jsonl                            the chat: one ChatRecord per line (made on first use)
        tracks.user.json                      tracks drawn or corrected by hand
        cloud.json                            the cloud-model opt-in (D-017), only once given
        exports/                              rendered files

Writes are atomic (temp file + rename), and an op or a chat record is appended as one line, so
a crash never leaves a half-written file: at worst it loses an incomplete last line.
"""

import hashlib
import logging
import os
import re
import shutil
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, TypeAdapter, ValidationError

from vibe import config
from vibe.contract import (
    OP_ADAPTER,
    ClipLength,
    History,
    Op,
    OpLog,
    TimelineState,
    Track,
    new_id,
)
from vibe.contract.common import Model
from vibe.contract.ops import ops_version_needed

log = logging.getLogger(__name__)

STORAGE_VERSION = 3
"""Version of the folder layout and ``project.json``. Bump it on a breaking change.

2 (F-62): ``project.json`` may list ``clips``. Only a multi-clip project is written as version 2;
a single-clip one is still written as version 1, exactly as before, so older code can open it.

3 (F-62 phase 2, D-032): a clip may name its ``segment``, and ``added_clips`` lists clips added
after the project was made. Only a project that has either is written as version 3; others are
written as before, so phase 1 code still opens them.
"""

READABLE_STORAGE_VERSIONS = frozenset({1, 2, 3})

_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,127}$")
_TRACKS = TypeAdapter(list[Track])


class StorageError(Exception):
    """A missing project, a bad name, or a file that can't be read."""


class VideoRef(Model):
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    ext: str = Field(pattern=r"^(\.[a-z0-9]{1,10})?$", description='e.g. ".mp4"; may be empty.')
    original_name: str

    @property
    def filename(self) -> str:
        return f"{self.sha256}{self.ext}"


class ClipRef(Model):
    """One clip of a multi-clip project (F-62), and where it sat when the project was made.

    Where it plays now is the timeline's business: ``TimelineState.clips`` (phase 2, D-032).
    """

    clip_id: str = Field(default_factory=lambda: new_id("clip"))
    video: VideoRef = Field(
        description="The clip as uploaded (a photo: its one-frame video), stored by hash."
    )
    start: float = Field(
        ge=0, description="Seconds into the project's first joined video. 0 for an added clip."
    )
    duration: float = Field(gt=0, description="Seconds it lasts in the project's video.")
    photo: bool = Field(default=False, description="A photo, shown for a few seconds.")
    segment: VideoRef | None = Field(
        default=None,
        description=(
            "The clip alone at the project's frame size and rate, as it plays in any join: "
            "what is analysed (phase 2). Made when first needed."
        ),
    )

    @property
    def end(self) -> float:
        return self.start + self.duration


class ProjectInfo(Model):
    storage_version: int = 1
    project_id: str
    name: str
    created_at: datetime
    video: VideoRef = Field(
        description="The video every edit refers to. In a multi-clip project, the clips joined."
    )
    clips: list[ClipRef] = Field(
        default_factory=list,
        description=(
            "A multi-clip project's clips in the order it was made with (F-62), which is the "
            "order of `video`. Empty: one clip, `video`. The current order is the timeline's."
        ),
    )
    added_clips: list[ClipRef] = Field(
        default_factory=list,
        description="Clips added after the project was made (F-62 phase 2), oldest first.",
    )

    def clip(self, clip_id: str) -> ClipRef:
        """One of the project's clips, made with it or added since. ``KeyError`` if unknown."""
        for clip in (*self.clips, *self.added_clips):
            if clip.clip_id == clip_id:
                return clip
        raise KeyError(clip_id)

    def clip_lengths(self) -> list[ClipLength]:
        """The clips the project was made with, as the timeline's header lists them."""
        return [ClipLength(clip_id=c.clip_id, duration=c.duration) for c in self.clips]

    def to_json(self) -> str:
        """``project.json``, at the lowest storage version that can hold it, so older code
        still opens a project that uses nothing newer."""
        every = [*self.clips, *self.added_clips]
        if self.added_clips or any(c.segment is not None for c in every):
            version, exclude = 3, None
        elif self.clips:
            version, exclude = 2, {"added_clips": True, "clips": {"__all__": {"segment"}}}
        else:
            version, exclude = 1, {"clips", "added_clips"}
        info = self.model_copy(update={"storage_version": version})
        return info.model_dump_json(indent=2, exclude=exclude) + "\n"


_JOINS = TypeAdapter(dict[str, VideoRef])
"""``joins.json``: comma-joined clip ids in play order -> the video joined in that order."""


class ChatRecord(Model):
    """One chat request and the reply it got. The chat is for people: the op log, not this
    file, says what the timeline is."""

    request_id: str = Field(description="The ops this request wrote, if any, carry this id.")
    text: str = Field(description="What the user asked.")
    status: Literal["applied", "clarify", "not_applied", "preview"]
    reply: str
    steps: list[dict[str, Any]] = Field(
        default_factory=list, description="The tool calls that ran, as the plan executor reports."
    )
    at: datetime


class CloudOptIn(Model):
    """A project's opt-in to cloud models (D-017): requests, transcript text and crops of people
    may go to the provider of the model chosen in Settings. No file means no opt-in."""

    allowed_at: datetime


class PendingPreview(Model):
    """A request's plan that is waiting for a person to accept or reject it (F-44). The plan is
    kept as plain JSON so storage doesn't depend on the agent package."""

    request_id: str
    text: str = Field(description="What the user asked.")
    plan: dict[str, Any]
    ops: list[dict[str, Any]] | None = Field(
        default=None,
        description=(
            "The ops the preview showed, without their ids and times. Accept writes only these: "
            "a plan that would now write something else is refused. None in a file saved before "
            "they were kept, which can then only be discarded."
        ),
    )
    at: datetime
    selection: list[str] | None = Field(
        default=None,
        description=(
            "Track ids the user pointed at with the request (F-66), so the dry run and accept "
            "plan the same targets. None: nothing was pointed at (or a file saved before this)."
        ),
    )
    look_preview: str | None = Field(
        default=None,
        description=(
            "A generated look's preview (F-65): the file's name in the project's exports/. "
            "None for every other edit."
        ),
    )


def _safe(name: str, what: str) -> str:
    """Reject names that could escape their folder (``..``, slashes) or are empty."""
    if not _SAFE_NAME.match(name) or ".." in name:
        raise StorageError(f"invalid {what} {name!r}: use letters, digits and . _ @ -")
    return name


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Project:
    """One project folder. Reads go to disk every time, so two handles never disagree."""

    def __init__(self, root: Path, info: ProjectInfo) -> None:
        self.dir = root
        self.info = info

    @property
    def id(self) -> str:
        return self.info.project_id

    @property
    def timeline_path(self) -> Path:
        return self.dir / "timeline.jsonl"

    @property
    def chat_path(self) -> Path:
        return self.dir / "chat.jsonl"

    @property
    def pending_path(self) -> Path:
        return self.dir / "pending.json"

    @property
    def cloud_path(self) -> Path:
        return self.dir / "cloud.json"

    def cloud_opt_in(self) -> CloudOptIn | None:
        """The project's cloud-model opt-in, or None. An unreadable file counts as none (fail
        closed: nothing goes to the cloud)."""
        if not self.cloud_path.is_file():
            return None
        try:
            return CloudOptIn.model_validate_json(self.cloud_path.read_bytes())
        except (OSError, ValidationError):
            log.warning("project %s: cloud.json can't be read; cloud models stay off", self.id)
            return None

    def cloud_allowed(self) -> bool:
        return self.cloud_opt_in() is not None

    def set_cloud_allowed(self, allowed: bool) -> None:
        if allowed:
            if not self.cloud_allowed():
                opt_in = CloudOptIn(allowed_at=datetime.now(UTC))
                _atomic_write(self.cloud_path, opt_in.model_dump_json(indent=2) + "\n")
        else:
            self.cloud_path.unlink(missing_ok=True)

    @property
    def user_tracks_path(self) -> Path:
        return self.dir / "tracks.user.json"

    @property
    def exports_dir(self) -> Path:
        return self.dir / "exports"

    # --- The op log -----------------------------------------------------------------------

    def log(self) -> OpLog:
        text = self.timeline_path.read_text(encoding="utf-8")
        if text and not text.endswith("\n"):
            # A crash mid-append leaves an incomplete last line: drop it, keep the rest.
            text, _, partial = text.rpartition("\n")
            log.warning("%s: dropped an incomplete last line: %.80s", self.timeline_path, partial)
            text += "\n"
        # A phase 1 project's header doesn't list its clips; project.json still does.
        return OpLog.from_jsonl(text, clips=self.info.clip_lengths())

    def append(self, op: Op) -> Op:
        """Validate ``op`` against the whole log, then append it as one line.

        Raises ``ContractError`` (and writes nothing) if the op breaks a contract rule. The
        caller must apply one request at a time per project (the contract needs a request's
        ops to be contiguous).
        """
        return self.append_many([op])[0]

    def append_many(self, ops: Sequence[Op]) -> list[Op]:
        """Validate ``ops`` together against the whole log, then append them in one write.

        Raises (and writes nothing) if any op breaks a contract rule, so a request's ops land
        together or not at all. Known gap (R-2, open): a crash during a write can leave a
        partial last line. ``log`` drops it when reading, but the next append writes right
        after it, which glues the two into one unreadable line.

        A timeline keeps its version (D-035, D-037), so older code still opens it, until an op
        only a newer version has is written (``apply_look``: 2, ``set_background``: 3, a ``remove``
        effect: 4): then the
        whole file is rewritten, at once, with the newer header, instead of appended to.
        """
        timeline = self.log()
        batch = timeline.append_many(ops)  # validates; raises before anything is written
        if ops_version_needed(batch) > timeline.version:
            _atomic_write(self.timeline_path, timeline.to_jsonl())
            return batch
        text = "".join(OP_ADAPTER.dump_json(op, exclude_none=True).decode() + "\n" for op in batch)
        with self.timeline_path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        return batch

    def state(self) -> TimelineState:
        return self.log().state()

    def history(self) -> History:
        """Which requests are in effect, and what undo or redo would act on next."""
        return self.log().history()

    # --- The chat (append-only, like the op log; a project made before it has no file) -----

    def chat(self) -> list[ChatRecord]:
        """Every recorded request, oldest first. A line that can't be read (a crash mid-append)
        is skipped with a warning: losing one chat message must not hide the rest."""
        if not self.chat_path.exists():
            return []
        records = []
        for number, line in enumerate(self.chat_path.read_bytes().splitlines(), start=1):
            if not line.strip():
                continue
            try:
                records.append(ChatRecord.model_validate_json(line))
            except ValidationError as e:
                log.warning("%s: skipped unreadable line %d: %s", self.chat_path, number, e)
        return records

    def append_chat(self, record: ChatRecord) -> ChatRecord:
        """Append ``record`` as one line and sync it."""
        line = record.model_dump_json() + "\n"
        with self.chat_path.open("a+b") as f:
            f.seek(0, os.SEEK_END)
            if f.tell():
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":  # an incomplete last line: keep it apart from this one
                    line = "\n" + line
            f.write(line.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        return record

    # --- A proposed edit waiting for a go-ahead (one at a time; not part of the timeline) -----

    def pending(self) -> PendingPreview | None:
        """The proposal waiting to be accepted, or None. A file that can't be read counts as
        none, with a warning: nothing was applied, so the user can simply ask again."""
        try:
            return PendingPreview.model_validate_json(self.pending_path.read_bytes())
        except FileNotFoundError:
            return None
        except (ValidationError, OSError) as e:
            log.warning("%s: unreadable pending preview ignored: %s", self.pending_path, e)
            return None

    def set_pending(self, pending: PendingPreview) -> None:
        _atomic_write(self.pending_path, pending.model_dump_json(indent=2) + "\n")

    def clear_pending(self) -> None:
        self.pending_path.unlink(missing_ok=True)

    # --- Joined videos for other clip orders (F-62 phase 2; a cache, not an edit) ----------

    @property
    def joins_path(self) -> Path:
        return self.dir / "joins.json"

    def joined_video(self, order: Sequence[str]) -> VideoRef | None:
        """The video joined for this clip order earlier, or None. An unreadable file counts as
        none: the clips are simply joined again."""
        try:
            joins = _JOINS.validate_json(self.joins_path.read_bytes())
        except FileNotFoundError:
            return None
        except (ValidationError, OSError) as e:
            log.warning("%s: unreadable, ignored: %s", self.joins_path, e)
            return None
        return joins.get(",".join(order))

    def remember_join(self, order: Sequence[str], video: VideoRef) -> None:
        try:
            joins = _JOINS.validate_json(self.joins_path.read_bytes())
        except (FileNotFoundError, ValidationError, OSError):
            joins = {}
        joins[",".join(order)] = video
        _atomic_write(self.joins_path, _JOINS.dump_json(joins, indent=2).decode() + "\n")

    # --- Tracks drawn or corrected by hand (edits, so they live with the project) ---------

    def user_tracks(self) -> list[Track]:
        if not self.user_tracks_path.exists():
            return []
        return _TRACKS.validate_json(self.user_tracks_path.read_bytes())

    def save_user_tracks(self, tracks: list[Track]) -> None:
        _TRACKS.validate_python(tracks)
        _atomic_write(self.user_tracks_path, _TRACKS.dump_json(tracks, indent=2).decode() + "\n")


class Storage:
    """Everything under one data directory (``VIBE_DATA_DIR``, default ``<repo>/data``)."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root is not None else config.data_dir()

    @property
    def videos_dir(self) -> Path:
        return self.root / "videos"

    @property
    def projects_dir(self) -> Path:
        return self.root / "projects"

    @property
    def cache_dir(self) -> Path:
        return self.root / "cache"

    # --- Videos ---------------------------------------------------------------------------

    def add_video(self, source: Path) -> VideoRef:
        """Store a video by content hash (once, however many projects use it)."""
        source = Path(source)
        if not source.is_file():
            raise StorageError(f"no such video file: {source}")
        ref = VideoRef(sha256=_sha256(source), ext=source.suffix.lower(), original_name=source.name)
        target = self.video_path(ref)
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".upload.", suffix=".tmp")
            os.close(fd)
            try:
                shutil.copyfile(source, tmp)
                os.replace(tmp, target)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise
        return ref

    def video_path(self, ref: VideoRef) -> Path:
        return self.videos_dir / ref.filename

    # --- Projects -------------------------------------------------------------------------

    def create_project(
        self, video: Path, name: str | None = None, clips: Sequence[ClipRef] = ()
    ) -> Project:
        """A new project on ``video``. ``clips``: the clips ``video`` was joined from (F-62),
        already stored with ``add_video``."""
        ref = self.add_video(video)
        info = ProjectInfo(
            project_id=new_id("prj"),
            name=name or Path(video).stem,
            created_at=datetime.now(UTC),
            video=ref,
            clips=list(clips),
        )
        info = ProjectInfo.model_validate_json(info.to_json())  # as it reads back
        root = self.projects_dir / info.project_id
        root.mkdir(parents=True)
        (root / "exports").mkdir()
        _atomic_write(root / "timeline.jsonl", OpLog(clips=info.clip_lengths()).to_jsonl())
        _atomic_write(root / "project.json", info.to_json())
        return Project(root, info)

    def rename_project(self, project: Project, name: str) -> Project:
        """Give the project a new display name. Only ``project.json`` changes."""
        if not name.strip():
            raise StorageError("a project name can't be empty")
        info = project.info.model_copy(update={"name": name.strip()})
        _atomic_write(project.dir / "project.json", info.to_json())
        return Project(project.dir, info)

    def delete_project(self, project: Project) -> None:
        """Remove the project's folder: its timeline, chat and exports.

        The source video stays in ``videos/``: it is stored by content hash and another
        project may use it, as may the analysis cache."""
        root = (self.projects_dir / _safe(project.id, "project id")).resolve()
        if root.parent != self.projects_dir.resolve():
            raise StorageError(f"refusing to delete {root}: not a project folder")
        # Move aside first, so a half-deleted folder is never listed as a project.
        trash = root.with_name(f".deleted-{root.name}")
        os.replace(root, trash)
        shutil.rmtree(trash)

    def add_clip(self, project: Project, clip: ClipRef) -> Project:
        """Record a clip added after the project was made (F-62 phase 2). Only ``project.json``
        changes: the ``add_clip`` op that puts it in the timeline is the caller's to write."""
        if not project.info.clips:
            raise StorageError(f"project {project.id!r} is one video: clips can't be added")
        if any(c.clip_id == clip.clip_id for c in (*project.info.clips, *project.info.added_clips)):
            raise StorageError(f"project {project.id!r} already has a clip {clip.clip_id!r}")
        info = project.info.model_copy(update={"added_clips": [*project.info.added_clips, clip]})
        return self._write_info(project, info)

    def set_segment(self, project: Project, clip_id: str, segment: VideoRef) -> Project:
        """Record where a clip's segment is stored (made from it with ``render_clip``)."""

        def with_segment(clips: list[ClipRef]) -> list[ClipRef]:
            return [
                c.model_copy(update={"segment": segment}) if c.clip_id == clip_id else c
                for c in clips
            ]

        project.info.clip(clip_id)  # KeyError for a clip the project doesn't have
        info = project.info.model_copy(
            update={
                "clips": with_segment(project.info.clips),
                "added_clips": with_segment(project.info.added_clips),
            }
        )
        return self._write_info(project, info)

    def _write_info(self, project: Project, info: ProjectInfo) -> Project:
        info = ProjectInfo.model_validate_json(info.to_json())  # as it reads back
        _atomic_write(project.dir / "project.json", info.to_json())
        return Project(project.dir, info)

    def open_project(self, project_id: str) -> Project:
        root = self.projects_dir / _safe(project_id, "project id")
        info_path = root / "project.json"
        if not info_path.exists():
            raise StorageError(f"no project {project_id!r} in {self.projects_dir}")
        info = ProjectInfo.model_validate_json(info_path.read_bytes())
        if info.storage_version not in READABLE_STORAGE_VERSIONS:
            raise StorageError(
                f"project {project_id!r} has storage_version {info.storage_version}; "
                f"this code reads {sorted(READABLE_STORAGE_VERSIONS)}"
            )
        return Project(root, info)

    def list_projects(self) -> list[ProjectInfo]:
        """Every readable project, newest first. Unreadable folders are skipped with a warning."""
        infos = []
        if self.projects_dir.exists():
            for path in self.projects_dir.glob("*/project.json"):
                try:
                    infos.append(ProjectInfo.model_validate_json(path.read_bytes()))
                except ValueError as e:
                    log.warning("skipping %s: %s", path, e)
        return sorted(infos, key=lambda i: i.created_at, reverse=True)

    # --- Analysis cache (what goes in it, and its keys, is F-08's call) --------------------

    def cache_path(self, video_sha256: str, kind: str, key: str) -> Path:
        """``cache/<sha256>/<kind>/<key>.json``.

        ``kind`` is the type of analysis (``tracks``, ``transcript``, ``speakers``...). ``key``
        must change whenever the result would, e.g. ``yoloe-11s@1-3f9a1c`` (model, version,
        settings hash), so switching models never serves stale results.
        """
        VideoRef(sha256=video_sha256, ext="", original_name="")  # validates the hash
        return (
            self.cache_dir
            / video_sha256
            / _safe(kind, "cache kind")
            / f"{_safe(key, 'cache key')}.json"
        )
