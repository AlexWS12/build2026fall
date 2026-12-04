"""Project routes (F-64): upload a video, chat with the agent, and everything the editor reads.

    POST /api/projects                      upload a video (or several clips), create a project
    GET  /api/projects                      every project, newest first
    GET  /api/projects/{id}                 the project and its video's facts
    PATCH /api/projects/{id}                rename the project
    DELETE /api/projects/{id}               delete the project (its timeline, chat and exports)
    GET  /api/projects/{id}/video           the source video (HTTP Range works, so it seeks)
    PUT  /api/projects/{id}/clips           put a multi-clip project's clips in a new order (F-62)
    POST /api/projects/{id}/clips           add a clip to a multi-clip project (F-62 phase 2)
    DELETE /api/projects/{id}/clips/{clip}  take a clip out of a multi-clip project (F-62 phase 2)
    POST /api/projects/{id}/requests        a chat request: plan it, run it, reply
    GET  /api/projects/{id}/messages        the chat so far
    GET  /api/projects/{id}/state           the timeline state
    GET  /api/projects/{id}/speakers        who spoke when (F-32), cached speaker turns
    GET  /api/projects/{id}/captions        subtitles (SRT or WebVTT) from the cached transcript
    GET  /api/projects/{id}/history         the requests in the log; what undo and redo would do
    POST /api/projects/{id}/undo, /redo     through the toolbox, like any other edit
    POST /api/projects/{id}/trim            keep only a range (the timeline's trim handles)
    GET  /api/projects/{id}/tracks          where the targets are, for the preview's overlay
    GET  /api/projects/{id}/review          the mask stretches to check (F-41)
    POST /api/projects/{id}/review/{item}   confirm one of them, or cut it out
    POST /api/projects/{id}/analysis        make sure the video has a vision analysis
    POST /api/projects/{id}/exports         render the timeline into a new MP4 (?captions=burn)
    GET  /api/projects/{id}/shapes          masked targets' shapes for the preview (F-15)
    POST /api/projects/{id}/shapes          segment them first (VIBE_SEGMENTER)
    GET  /api/projects/{id}/exports/{name}  that MP4

The server handles requests to a project one at a time, because the contract needs a request's
ops to be contiguous and storage doesn't lock (docs/ARCHITECTURE.md, "Storage"). A second
request for a busy project gets 409 instead of waiting; 409 means nothing else here.

A chat request is planned (``vibe.agent``), then run by the plan executor, which writes all of
its ops or none. The reply says ``applied`` only when the ops are in the timeline: a tool that
refuses (no analysis for "blur faces", a time past the end) gives ``not_applied`` with the
reason, and nothing is written, so no reply claims an edit that didn't happen.

Error details are short fixed texts. Whatever names a file on the server is logged, not sent.
"""

import functools
import logging
import re
import tempfile
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import Field, ValidationError, field_validator, model_validator

from vibe import config
from vibe.agent import (
    NO_TEMPLATE,
    Clarify,
    Execution,
    LlmError,
    LlmPlanner,
    Plan,
    PlanError,
    StepReport,
    ToolCall,
    Turn,
    execute_plan,
    execute_request,
    plan_request,
)
from vibe.agent.describe import clock, describe, explain_failure
from vibe.agent.heavy import needs_preview
from vibe.agent.looks import is_generated_plan
from vibe.agent.plan import CLIP_TOOLS
from vibe.api.previews import (
    LookPreview,
    PreviewReply,
    PreviewSummary,
    candidate_state,
    comparable,
    summarise,
)
from vibe.contract import (
    AddClip,
    ContractError,
    MoveClip,
    Op,
    Redo,
    RemoveClip,
    TimelineState,
    Track,
    Undo,
    new_id,
)
from vibe.contract.common import EffectType, Model, Source
from vibe.modules import ModuleError, NoAnalysis, codegen, run_analysis
from vibe.modules.denoise import cached_noise_profile
from vibe.modules.diarize import Diarization, project_diarization
from vibe.modules.transcribe import Transcript, project_transcript
from vibe.modules.vision import (
    CacheError,
    VisionAnalysis,
    detector_tracks,
    set_default_tracks,
)
from vibe.modules.vision.analysis import VisionNotInstalled
from vibe.modules.vision.cache import default_tracks_key, track_keys
from vibe.modules.vision.masks import MaskSet, ensure_masks
from vibe.modules.vision.preview_shapes import ShapeFrame, cached_files, preview_shapes
from vibe.modules.vision.segmenters import Segmenter, make_segmenter
from vibe.render import (
    Cue,
    LookFailed,
    NothingToRender,
    RenderError,
    ReviewItem,
    UnsupportedEdit,
    export,
    make_cues,
    review_queue,
    to_srt,
    to_vtt,
)
from vibe.render.remove import (
    PLATES_KIND,
    Plates,
    build_plates,
    has_removals,
    load_plates,
    plates_key,
    save_plates,
)
from vibe.settings import PlannerUnavailable, SettingsError, planner_for, vision_analysis
from vibe.storage import (
    ChatRecord,
    ClipRef,
    PendingPreview,
    Project,
    ProjectInfo,
    Storage,
    StorageError,
    VideoRef,
)
from vibe.toolbox import TOOLS, UI_TOOLS
from vibe.toolbox.generated import APPLY_LOOK, LOOK_TOOLS
from vibe.toolbox.tools import DRAWN_BOXES_BLOCK_CLIPS
from vibe.video import FrameIndex, NoAudioStream, VideoError, VideoInfo, probe
from vibe.video.clips import canvas, project_video, segment
from vibe.video.join import MAX_CLIPS, JoinError, join_clips, render_clip
from vibe.video.photo import ImageError, identify, photo_to_video

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/projects", tags=["projects"])

MAX_UPLOAD_BYTES = 2 * 1024**3
"""Bigger uploads get 413. The server has already received the body by then (Starlette
buffers it), so this protects storage, not the network; a proxy limit would do that."""

_COPY_CHUNK = 1024**2
_EXT = re.compile(r"^\.[a-z0-9]{1,10}$")
"""Extensions storage accepts (``VideoRef.ext``). Any other is dropped, not refused."""
_NAME_MAX = 100

_VIDEO_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
}
"""By stored extension, not ``mimetypes``: that reads the registry on Windows and varies."""

_EXPORT_NAME = re.compile(r"export_[0-9a-f]{12}\.mp4")
"""Exactly what ``create_export`` makes. Anything else is 404."""

_NO_ANALYSIS = (
    "no analysis is cached for this video, and this server only replays cached results "
    "(VIBE_BACKEND=stub). Set VIBE_BACKEND=local or remote to analyse it, or copy the video's "
    "cache folder from a teammate."
)
_NO_VISION = (
    "this server can't analyse videos yet: a detector's package or weights are missing. In "
    "backend/, run `uv sync --extra cpu --extra vision` (or `--extra cu128` on an NVIDIA GPU) and "
    "`uv run python -m vibe.modules download yunet`, or set "
    'VIBE_VISION_DETECTORS="yunet:weights=@yunet,grow=2.6" for faces only. The server log names '
    "what's missing."
)
_VISION_FAILED = "analysing this video failed on this server; the server log says why."
_BAD_ANALYSIS = (
    "this video's analysis can't be used: it's unreadable, or several are cached and none is "
    "marked as the default (`python -m vibe.modules.vision default`)."
)


def get_storage() -> Storage:
    """Storage under ``VIBE_DATA_DIR``. Tests override this dependency with a temp folder."""
    return Storage()


StorageDep = Annotated[Storage, Depends(get_storage)]

PlannerFactory = Callable[[Storage, Project], LlmPlanner | None]


NO_PLANNER_HINT = (
    "No planner model is chosen, so I only understand commands like these. To ask in your own "
    "words, pick a planner model in Settings (the gear)."
)


def get_planners() -> PlannerFactory:
    """Builds the planner LLM for one request in a project, from Settings and the project's
    cloud opt-in (``vibe.settings.planner_for``). Tests override this dependency with a fake."""
    return lambda storage, project: planner_for(storage.root, project)


PlannersDep = Annotated[PlannerFactory, Depends(get_planners)]


MIN_BOX = 0.005
"""The smallest box side, as a fraction of the frame: under it, a drag is taken for a slip."""

Box = tuple[float, float, float, float]


class PointedAt(Model):
    """A click or a drawn box on one frame: the F-14 target route and a chat request's
    selection (F-66) both take it."""

    t: float = Field(ge=0, description="Source time of the frame the user clicked or drew on.")
    point: tuple[float, float] | None = Field(
        default=None, description="A click, normalized [x, y]: the target under it."
    )
    box: Box | None = Field(
        default=None, description="A drawn box, normalized [x1, y1, x2, y2]: what's in it."
    )

    @field_validator("point")
    @classmethod
    def _point_in_frame(cls, point: tuple[float, float] | None) -> tuple[float, float] | None:
        if point is not None and not all(0 <= v <= 1 for v in point):
            raise ValueError("point must be normalized: x and y between 0 and 1")
        return point

    @field_validator("box")
    @classmethod
    def _box_in_frame(cls, box: Box | None) -> Box | None:
        if box is None:
            return box
        x1, y1, x2, y2 = box
        if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
            raise ValueError("box must be normalized [x1, y1, x2, y2] with x1 < x2 and y1 < y2")
        if x2 - x1 < MIN_BOX or y2 - y1 < MIN_BOX:
            raise ValueError("box is too small to follow; drag a bigger box around the target")
        return box

    @model_validator(mode="after")
    def _point_or_box(self) -> "PointedAt":
        if (self.point is None) == (self.box is None):
            raise ValueError("give either a point (a click) or a box (a drawn box), not both")
        return self


class ChatRequest(Model):
    text: str = Field(min_length=1, pattern=r"\S", description="The user's chat message.")
    selection: PointedAt | None = Field(
        default=None,
        description=(
            "What the user pointed at with this message (F-66): 'blur this' masks it. A box no "
            "target fills is followed through the clip first, like the targets route."
        ),
    )


ReplyStatus = Literal["applied", "clarify", "not_applied", "preview"]


class ChatReply(Model):
    request_id: str = Field(description="Ops written for this request carry this id.")
    status: ReplyStatus = Field(
        description=(
            "applied: the plan ran and its ops are in the timeline. "
            "clarify: the reply is a question; nothing was written. "
            "not_applied: a tool refused, so nothing was written; the reply says why. "
            "preview: a cut or keep is proposed and waits for accept or reject (F-44); "
            "nothing was written yet."
        )
    )
    reply: str = Field(description="Shown to the user in the chat.")
    steps: list[StepReport] = Field(
        default_factory=list,
        description="The tool calls that ran, in order, up to and including one that failed.",
    )
    preview: PreviewSummary | None = Field(
        default=None, description="What a proposed edit does to the length. Only for `preview`."
    )


class ChatMessage(Model):
    """One past chat request with its reply, as stored in the project's ``chat.jsonl``."""

    request_id: str
    text: str
    status: ReplyStatus
    reply: str
    steps: list[StepReport] = Field(default_factory=list)
    at: datetime


class VideoSummary(Model):
    duration: float = Field(description="Seconds.")
    width: int = Field(description="As displayed, after rotation.")
    height: int
    fps: float
    has_audio: bool


class ProjectDetail(Model):
    info: ProjectInfo
    video: VideoSummary
    analysed: bool = Field(
        description="Whether a vision analysis of the video is cached and usable. Until it is, "
        "requests that hide people, faces or plates are refused."
    )


class HistoryEntry(Model):
    request_id: str
    source: Source
    status: Literal["applied", "undone"]
    kinds: list[str] = Field(description="The kind of each op the request wrote, in log order.")
    text: str | None = Field(description="The chat message, if it was a chat request.")
    reply: str | None


class HistoryReply(Model):
    requests: list[HistoryEntry] = Field(
        description="Every request that wrote edits, in log order. Undo and redo aren't listed: "
        "they show as the status of the request they acted on."
    )
    can_undo: bool
    can_redo: bool


class TracksReply(Model):
    analysed: bool
    outdated: bool = Field(
        False,
        description="Analysed, but with other vision settings than the ones in Settings now "
        "(or a model comparison's): POST .../analysis runs it again with the current ones.",
    )
    tracks: list[Track] = Field(
        description="The cached analysis's tracks, then the project's hand-drawn ones."
    )


class ReviewReply(Model):
    analysed: bool = Field(
        description="Whether the video has an analysis. Without one, masks on analysed targets "
        "show as no_track: the whole frame is hidden until the video is analysed."
    )
    items: list[ReviewItem] = Field(
        description="The stretches of the masks to check, most serious first."
    )
    held_seconds: float = Field(
        description="Time in held stretches (a box kept just past a track's end) not yet reviewed."
    )
    rules_not_audited: list[str] = Field(
        description="Standing rules, which can't be audited ahead of a render."
    )


class RemoveMasksBody(Model):
    targets: list[str] = Field(
        min_length=1, description="Track ids whose masks to remove over the whole clip."
    )


class MaskEffectBody(Model):
    targets: list[str] = Field(
        min_length=1, description="Track ids whose mask effect to change over the whole clip."
    )
    effect: EffectType = Field(
        description="The new effect: blur, pixelate, box, or remove (F-16: the export fills the "
        "target's place with the background)."
    )


class ReviewAction(Model):
    action: Literal["confirm", "cut"] = Field(
        description="confirm: mark the stretch as checked. cut: cut the stretch out of the video."
    )


class AnalysisReply(Model):
    analysed: bool
    tracks: int = Field(description="How many tracks GET .../tracks now returns.")


class ExportReply(Model):
    name: str
    url: str = Field(description="Where to GET the MP4.")
    duration: float = Field(description="Length of the output in seconds.")
    issues: list[str] = Field(
        description="What the renderer masked more because of (a lost track, a missing one), "
        "where a removed target was covered instead of removed or partly inpainted (F-16), "
        "and where muting a speaker also silenced someone talking over them (F-32)."
    )


# --- One request at a time per project --------------------------------------------------
# Per process only: running several server workers would need a lock on disk instead.

_busy: set[str] = set()
_busy_guard = threading.Lock()


@contextmanager
def _one_request_at_a_time(project_id: str) -> Iterator[None]:
    """Mark the project busy for the duration, or raise 409 if it already is."""
    with _busy_guard:
        if project_id in _busy:
            raise HTTPException(status_code=409, detail="this project is busy with another request")
        _busy.add(project_id)
    try:
        yield
    finally:
        with _busy_guard:
            _busy.discard(project_id)


def _open(storage: Storage, project_id: str) -> Project:
    try:
        return storage.open_project(project_id)
    except StorageError as e:
        # The error names the data folder: log it, don't send it.
        logger.info("open_project(%r) failed: %s", project_id, e)
        raise HTTPException(status_code=404, detail=f"no project {project_id!r}") from e


# --- Upload names ---------------------------------------------------------------------------
# The client's file name is never used as a path: the upload is saved as ``upload<ext>``, and the
# cleaned name only becomes the project's name.


def _split_name(filename: str | None) -> tuple[str, str]:
    """``(project name, ext)`` from a client file name, both safe to use."""
    base = re.split(r"[\\/]", filename or "")[-1]
    base = "".join(c for c in base if c.isprintable())
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    ext = f".{ext.lower()}" if ext else ""
    if not _EXT.match(ext):
        stem, ext = base, ""  # keep an odd "extension" in the name rather than lose it
    name = stem.strip(" .")[:_NAME_MAX].strip(" .")
    return name or "upload", ext


def _save_upload(file: UploadFile, path: Path) -> None:
    size = 0
    with path.open("wb") as out:
        while chunk := file.file.read(_COPY_CHUNK):
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"upload is larger than {MAX_UPLOAD_BYTES // 1024**2} MiB",
                )
            out.write(chunk)


# --- Routes ---------------------------------------------------------------------------------


@router.post("", status_code=201)
def create_project(file: Annotated[list[UploadFile], File()], storage: StorageDep) -> ProjectInfo:
    """Upload a video and create a project on it. Files that aren't a readable video get 400.

    Several ``file`` parts, in order, make a multi-clip project (F-62): the clips (videos or
    photos) are joined into one video, which every edit then refers to, and ``clips`` says where
    each one is. A photo among them stays on screen for a few seconds.
    """
    if len(file) > MAX_CLIPS:
        raise HTTPException(status_code=400, detail=f"a project takes at most {MAX_CLIPS} clips")
    with tempfile.TemporaryDirectory(prefix="vibe-upload-") as tmp:
        clips = [_prepare_upload(f, Path(tmp) / f"clip{i}") for i, f in enumerate(file)]
        if len(clips) == 1:
            path, name = clips[0]
            return _store(lambda: storage.create_project(path, name=name), file[0].filename)
        joined = Path(tmp) / "joined.mp4"
        paths = [path for path, _ in clips]
        try:
            spans = join_clips(paths, joined)
        except (JoinError, VideoError) as e:
            logger.exception("joining %d clips failed", len(paths))
            raise HTTPException(status_code=500, detail="couldn't join the clips") from e

        def create() -> Project:
            refs = [
                ClipRef(
                    video=storage.add_video(path).model_copy(
                        update={"original_name": _clip_name(f.filename)}
                    ),
                    start=span.start,
                    duration=span.duration,
                    photo=span.photo,
                )
                for path, f, span in zip(paths, file, spans, strict=True)
            ]
            name = f"{clips[0][1]} + {len(clips) - 1} more"
            return storage.create_project(joined, name=name, clips=refs)

        return _store(create, "joined clips")


def _prepare_upload(file: UploadFile, folder: Path) -> tuple[Path, str]:
    """Save one uploaded file as a readable video in ``folder``: ``(its path, project name)``.

    A photo (JPEG, PNG, WebP) becomes a one-frame video first (F-60); other pictures (HEIC,
    RAW, GIF...) get 400 saying why, and so does anything that isn't a readable video."""
    name, ext = _split_name(file.filename)
    folder.mkdir()
    path = folder / f"upload{ext}"
    try:
        _save_upload(file, path)
    except OSError as e:
        logger.exception("saving an upload failed")
        raise HTTPException(status_code=500, detail="couldn't save the upload") from e
    if identify(path) is not None:
        photo = path.with_name("photo.mp4")
        try:
            photo_to_video(path, photo)
        except ImageError as e:
            logger.info("upload %r isn't a usable photo: %s", file.filename, e)
            raise HTTPException(status_code=400, detail=str(e)) from e
        path = photo
    try:
        probe(path)
    except VideoError as e:
        logger.info("upload %r isn't a readable video: %s", file.filename, e)
        raise HTTPException(status_code=400, detail="not a readable video") from e
    return path, name


def _clip_name(filename: str | None) -> str:
    """The clip's name as the client gave it, cleaned the same way as a project name."""
    name, ext = _split_name(filename)
    return f"{name}{ext}"


def _store(create: Callable[[], Project], what: str | None) -> ProjectInfo:
    try:
        project = create()
    except (OSError, StorageError, ValidationError) as e:
        logger.exception("storing upload %r failed", what)
        raise HTTPException(status_code=500, detail="couldn't store the upload") from e
    return project.info


@router.get("")
def list_projects(storage: StorageDep) -> list[ProjectInfo]:
    """Every project, newest first."""
    return storage.list_projects()


@router.get("/{project_id}")
def get_project(project_id: str, storage: StorageDep) -> ProjectDetail:
    """The project, its video's facts, and whether the video has been analysed."""
    project = _open(storage, project_id)
    info = _probe(storage, project)
    try:
        analysed = detector_tracks(storage, project) is not None
    except (CacheError, ValidationError) as e:
        logger.warning("analysis cache for project %s can't be used: %s", project.id, e)
        analysed = False
    return ProjectDetail(
        info=project.info,
        video=VideoSummary(
            duration=info.duration,
            width=info.width,
            height=info.height,
            fps=float(info.fps),
            has_audio=info.audio is not None,
        ),
        analysed=analysed,
    )


class ProjectRename(Model):
    name: str = Field(min_length=1, max_length=_NAME_MAX, description="The new display name.")


@router.patch("/{project_id}")
def rename_project(project_id: str, body: ProjectRename, storage: StorageDep) -> ProjectInfo:
    """Give the project a new name. Nothing else about it changes."""
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="a project name can't be empty")
    with _one_request_at_a_time(project_id):
        project = _open(storage, project_id)
        try:
            return storage.rename_project(project, name).info
        except (OSError, StorageError, ValidationError) as e:
            logger.exception("renaming project %s failed", project.id)
            raise HTTPException(status_code=500, detail="couldn't rename the project") from e


@router.delete("/{project_id}", status_code=204)
def delete_project(project_id: str, storage: StorageDep) -> Response:
    """Delete the project: its timeline, chat and exports. There is no undo for this.

    The source video and its analysis stay, since they are shared by content hash. A project
    busy with a request is 409."""
    with _one_request_at_a_time(project_id):
        project = _open(storage, project_id)
        try:
            storage.delete_project(project)
        except (OSError, StorageError) as e:
            logger.exception("deleting project %s failed", project.id)
            raise HTTPException(status_code=500, detail="couldn't delete the project") from e
    return Response(status_code=204)


@router.get(
    "/{project_id}/video",
    response_class=FileResponse,
    responses={200: {"description": "The video file.", "content": {"video/*": {}}}},
)
def get_video(project_id: str, storage: StorageDep) -> FileResponse:
    """The source video as uploaded. Supports HTTP Range, so a ``<video>`` element can seek.

    A multi-clip project's is its clips joined in their current order (F-62 phase 2)."""
    project = _open(storage, project_id)
    video = _video(storage, project)
    path = storage.video_path(video)
    if not path.is_file():
        logger.error("project %s: its video %s is missing", project.id, path)
        raise HTTPException(status_code=404, detail="this project's video is missing")
    media_type = _VIDEO_TYPES.get(video.ext, "application/octet-stream")
    return FileResponse(path, media_type=media_type)


class ClipOrder(Model):
    order: list[str] = Field(description="Every clip id in play, once, in the new order.")


@router.put("/{project_id}/clips")
def reorder_clips(project_id: str, body: ClipOrder, storage: StorageDep) -> ProjectDetail:
    """Put a multi-clip project's clips in a new order (F-62), before or after edits.

    ``move_clip`` calls through the toolbox, as the user, in one request (the same tool the chat
    uses), so undo puts the old order back, and every edit moves with its clip (D-032). The
    clips are joined in the new order now, which takes a while.
    """
    with _one_request_at_a_time(project_id):
        project = _open(storage, project_id)
        current = _clips_in_play(project)
        if sorted(body.order) != sorted(current):
            raise HTTPException(status_code=400, detail="the order must list every clip once")
        calls: list[ToolCall] = []
        order = list(current)
        for index, clip_id in enumerate(body.order):
            if order[index] != clip_id:
                # Numbered as before the request, like every call of a chat request.
                args = {"clip": current.index(clip_id) + 1, "index": index + 1}
                calls.append(ToolCall(step_id=f"s{len(calls) + 1}", tool="move_clip", args=args))
                order.remove(clip_id)
                order.insert(index, clip_id)
        return _change_clips(storage, project, calls)


@router.post("/{project_id}/clips", status_code=201)
def add_clip(
    project_id: str,
    file: UploadFile,
    storage: StorageDep,
    index: Annotated[int | None, Form(ge=0)] = None,
) -> ProjectDetail:
    """Add a clip (a video or a photo) to a multi-clip project at ``index`` (default: last).

    It's fitted to the project's frame size and rate like the others, and comes in unedited.
    An ``add_clip`` op, so undo takes it out again. A project made of one video can't take more
    clips yet (that needs its video kept as a clip too): 400.
    """
    with _one_request_at_a_time(project_id):
        project = _open(storage, project_id)
        current = _clips_in_play(project)
        if len(current) >= MAX_CLIPS:
            raise HTTPException(
                status_code=400, detail=f"a project takes at most {MAX_CLIPS} clips"
            )
        if index is not None and index > len(current):
            raise HTTPException(status_code=400, detail=f"index {index} is past the last clip")
        _refuse_while_waiting(project, "before adding a clip")
        if (blocked := _clips_blocked(project)) is not None:
            raise HTTPException(status_code=400, detail=blocked)
        with tempfile.TemporaryDirectory(prefix="vibe-clip-") as tmp:
            path, _ = _prepare_upload(file, Path(tmp) / "clip")
            seg = Path(tmp) / "segment.mp4"
            try:
                span = render_clip(path, seg, canvas(storage, project))
                clip = ClipRef(
                    video=storage.add_video(path).model_copy(
                        update={"original_name": _clip_name(file.filename)}
                    ),
                    start=0,
                    duration=span.duration,
                    photo=span.photo,
                    segment=storage.add_video(seg),
                )
            except (JoinError, VideoError) as e:
                logger.exception("fitting a clip to project %s failed", project.id)
                raise HTTPException(status_code=500, detail="couldn't prepare the clip") from e
        op = AddClip(
            request_id=new_id("r"),
            source="user",
            clip_id=clip.clip_id,
            duration=clip.duration,
            index=index,
        )
        try:
            project = storage.add_clip(project, clip)
        except (OSError, StorageError, ValidationError) as e:
            logger.exception("recording a clip of project %s failed", project.id)
            raise HTTPException(status_code=500, detail="couldn't store the clip") from e
        _write_clip_ops_or_fail(storage, project, [op])
        return get_project(project.id, storage)


@router.delete("/{project_id}/clips/{clip_id}")
def remove_clip(project_id: str, clip_id: str, storage: StorageDep) -> ProjectDetail:
    """Take a clip out of a multi-clip project, with every edit on it: ``remove_clip`` through
    the toolbox, as the user (the chat's tool too). Undo brings the clip and its edits back. A
    project keeps one clip at least (400)."""
    with _one_request_at_a_time(project_id):
        project = _open(storage, project_id)
        current = _clips_in_play(project)
        if clip_id not in current:
            raise HTTPException(status_code=404, detail="no such clip in this project")
        args = {"clip": current.index(clip_id) + 1}
        call = ToolCall(step_id="s1", tool="remove_clip", args=args)
        return _change_clips(storage, project, [call])


def _clips_in_play(project: Project) -> list[str]:
    """The clip ids in play, in order; 400 for a project that is one video."""
    clips = [c.clip_id for c in project.state().clips]
    if not clips:
        raise HTTPException(status_code=400, detail="this project is one video, not clips")
    return clips


def _change_clips(storage: Storage, project: Project, calls: list[ToolCall]) -> ProjectDetail:
    """Run the clip routes' toolbox calls as one request by the user, and write their ops
    through ``_write_ops`` (joined first, refused while there are drawn boxes)."""
    if calls:
        _refuse_while_waiting(project, "before changing the clips")
        if (blocked := _clips_blocked(project)) is not None:
            raise HTTPException(status_code=400, detail=blocked)
        try:
            done = execute_plan(
                Plan(calls=tuple(calls)),
                project,
                request_id=new_id("r"),
                source="user",
                registry=TOOLS,
                commit=False,
            )
        except (OSError, ValueError) as e:  # an unreadable timeline
            logger.exception("changing the clips of project %s failed", project.id)
            raise HTTPException(status_code=500, detail="couldn't change the clips") from e
        if not done.ok:
            reason = (done.error or "the change was refused").removeprefix(
                f"{done.steps[-1].tool}: "
            )
            raise HTTPException(status_code=400, detail=reason)
        _write_clip_ops_or_fail(storage, project, list(done.ops))
    return get_project(project.id, storage)


def _write_clip_ops_or_fail(storage: Storage, project: Project, ops: list[Op]) -> None:
    """``_write_ops`` for the clip routes: its refusals as HTTP errors."""
    try:
        _write_ops(storage, project, ops)
    except ClipsRefused as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except ClipsNotJoined as e:
        raise HTTPException(status_code=500, detail="couldn't join this project's clips") from e
    except (OSError, ValueError) as e:
        logger.exception("writing clip ops of project %s failed", project.id)
        raise HTTPException(status_code=500, detail="couldn't change the clips") from e


# --- Writing a request's ops: one place for the clip safeguards (F-62, D-032) ---------------


class ClipsRefused(Exception):
    """Ops that change the clips can't be written now; the message says why, for the user."""


class ClipsNotJoined(Exception):
    """The clips couldn't be joined in the order the ops make. Nothing was written."""


def _clips_blocked(project: Project) -> str | None:
    """Why the clips can't move or go now, or None: boxes drawn by hand are in project time
    and don't move with clips yet, so a mask on one would land on the wrong footage (fail
    closed). The clip routes, a chat request and an accepted preview all ask this."""
    return DRAWN_BOXES_BLOCK_CLIPS if project.user_tracks() else None


def _changes_clips(ops: list[Op]) -> bool:
    return any(isinstance(op, AddClip | MoveClip | RemoveClip) for op in ops)


def _write_ops(storage: Storage, project: Project, ops: list[Op]) -> None:
    """Write one request's ops as one batch, whoever made them (a chat request, an accepted
    preview, a clip route).

    Ops that change the clips (F-62) are checked first, then the clips are joined in the order
    they make, and only then are the ops written: a refusal or a join that fails leaves the
    timeline exactly as it was, never half-written. Raises ``ClipsRefused`` (drawn boxes, or an
    op the contract refuses) or ``ClipsNotJoined``; ``OSError`` / ``ValueError`` when the
    project's files can't be written.
    """
    if not ops:
        return
    if _changes_clips(ops):
        if (blocked := _clips_blocked(project)) is not None:
            raise ClipsRefused(blocked)
        log = project.log()
        try:
            log.append_many(ops)
        except ContractError as e:
            raise ClipsRefused(str(e)) from e
        try:
            project_video(storage, project, log.state())
        except (JoinError, VideoError, OSError, StorageError) as e:
            logger.exception("joining the clips of project %s failed", project.id)
            raise ClipsNotJoined(str(e)) from e
    project.append_many(ops)


@router.post("/{project_id}/requests")
def send_request(
    project_id: str, body: ChatRequest, storage: StorageDep, planners: PlannersDep
) -> ChatReply:
    """Plan a chat request, run the plan, and reply. 409 if the project is already handling one.

    ``applied`` means every op of the plan is in the timeline. A step the toolbox refuses gives
    ``not_applied`` and writes nothing. The templates plan first; what they can't read goes to
    the planner LLM chosen in Settings. If that model can't be used here (a cloud model without
    the project's opt-in, no key), the reply says why instead of falling back quietly.
    """
    project = _open(storage, project_id)
    with _one_request_at_a_time(project.id):
        _refuse_while_waiting(project, "before the next request")
        request_id = new_id("r")
        unavailable: str | None = None
        try:
            llm = planners(storage, project)
        except (PlannerUnavailable, SettingsError) as e:
            logger.warning("planner LLM unavailable for %s: %s", request_id, e)
            llm, unavailable = None, str(e)
        found = None
        if body.selection is not None:
            # Lazy: the targets route imports this module.
            from vibe.api.targets import on_screen, resolve_target

            _, tracks = _tracks(storage, project)
            index = _frame_index(storage, project)
            # The follow note reads on-screen time as it was when the request was typed.
            screen = on_screen(project)
            found = resolve_target(storage, project, tracks, index, body.selection)
        try:
            selection = [found.track.track_id] if found is not None else None
            reply = _plan_and_run(
                storage, project, body.text, request_id, llm, unavailable, selection
            )
        except Exception:
            if found is not None:
                found.take_back(project)
            raise
        if found is not None and reply.status in ("clarify", "not_applied"):
            found.take_back(project)  # a box followed for nothing: don't keep it
        elif found is not None:
            from vibe.api.targets import follow_note

            note = follow_note(found, screen)
            reply = reply.model_copy(update={"reply": reply.reply + note})
        _remember(project, body.text, reply)
        return reply


def _plan_and_run(
    storage: Storage,
    project: Project,
    text: str,
    request_id: str,
    llm: LlmPlanner | None,
    unavailable: str | None,
    selection: list[str] | None,
) -> ChatReply:
    """Plan ``text`` and run or propose the plan. ``selection``: the track ids the user pointed
    at (F-66), offered to the planner as ``selected_targets``."""
    try:
        history = _chat_turns(project) if llm is not None else ()
        result = plan_request(
            text,
            llm=llm,
            selection=selection is not None,
            history=history,
            codegen=codegen.enabled(),
            # Read only for "keep only the main speaker" (F-34 phase B); the same turns the
            # executor gives the mute tool.
            speakers=lambda: _diarization(storage, project),
        )
        if unavailable and isinstance(result, Clarify) and result.reason == NO_TEMPLATE:
            result = Clarify(
                question=f"I can't plan that without the planner model: {unavailable}.",
                reason="planner LLM unavailable",
            )
        elif llm is None and isinstance(result, Clarify) and result.reason == NO_TEMPLATE:
            # No planner chosen: say so, or the user can't tell why it isn't asked.
            result = Clarify(question=f"{result.question} {NO_PLANNER_HINT}", reason=NO_TEMPLATE)
    except LlmError as e:
        logger.warning("planner LLM failed for %s: %s", request_id, e)
        raise HTTPException(
            status_code=503,
            detail="the planner is unavailable; try again. Nothing was changed.",
        ) from e
    except (PlanError, ValueError) as e:  # a planner bug, not the user's fault
        logger.exception("planning %s (%r) failed", request_id, text)
        raise HTTPException(
            status_code=500, detail="couldn't plan this request. Nothing was changed."
        ) from e
    if isinstance(result, Clarify):
        return ChatReply(request_id=request_id, status="clarify", reply=result.question)
    if any(c.tool in CLIP_TOOLS for c in result.calls) and (why := _clips_blocked(project)):
        return ChatReply(request_id=request_id, status="clarify", reply=_unchanged(why))
    if is_generated_plan(result):  # before needs_preview: the code is written first
        return _generated_look(storage, project, result, request_id, text)
    if needs_preview(result):
        return _propose(storage, project, result, request_id, text, selection)
    return _run(storage, project, result, request_id, selection)


LOOK_PREVIEW_SECONDS = 5.0
"""How much of the video a generated look's preview shows, from the start."""


def _generated_look(
    storage: Storage, project: Project, plan: Plan, request_id: str, text: str
) -> ChatReply:
    """F-65 (``VIBE_CODEGEN`` on): write code for a whole-frame look, check it, keep it with
    the project by hash, and propose it (F-44) as ``apply_look`` with that hash (D-035). The
    proposal comes with a short silent preview: the timeline's looks and the new one, with the
    masks drawn before and after them, as the export would draw them. Nothing is written until
    a person applies it (``POST .../preview/accept``). Every refusal says why."""

    def refused(why: str) -> ChatReply:
        return ChatReply(
            request_id=request_id, status="not_applied", reply=f"{why} Nothing was changed."
        )

    request = str(plan.calls[0].args.get("request", ""))
    try:
        generated = codegen.generate(request)
    except codegen.CodegenOff:
        return refused("Generated looks are turned off on this server.")
    except codegen.CodegenUnavailable as e:
        logger.warning("codegen unavailable for %s: %s", request_id, e)
        return refused(f"I couldn't reach the model that writes looks: {e}.")
    except ModuleError as e:
        logger.warning("codegen failed for %s: %s", request_id, e)
        return refused(f"I couldn't write a look for that: {e}.")
    if generated.cannot:
        return refused(f"I can't make that look: {generated.cannot.rstrip('.')}.")
    try:
        code = codegen.check(generated.source)
    except codegen.UnsafeCode as e:
        return refused(
            f"The code written for that didn't pass the safety check, so it wasn't run ({e})."
        )
    try:
        stored = codegen.store.save(project.dir / codegen.store.FOLDER, generated, code)
    except OSError as e:
        logger.exception("keeping generated code for project %s failed", project.id)
        raise HTTPException(
            status_code=500, detail="couldn't keep the generated code. Nothing was changed."
        ) from e
    look_plan = Plan(
        calls=(
            ToolCall(
                step_id="s1",
                tool=APPLY_LOOK,
                args={"code_sha256": stored.sha256, "description": request},
            ),
        )
    )
    pending = PendingPreview(
        request_id=request_id, text=text, plan=look_plan.model_dump(mode="json"), at=_now()
    )
    try:
        done, _ = _dry_run(storage, project, pending)
    except PreviewProblem as e:  # a plan made just now: a bug, not the user's fault
        logger.exception("proposing the look %s failed: %s", request_id, e)
        raise HTTPException(
            status_code=500, detail="couldn't plan this request. Nothing was changed."
        ) from e
    if not done.ok:
        return ChatReply(
            request_id=request_id,
            status="not_applied",
            reply=explain_failure(look_plan, done),
            steps=list(done.steps),
        )
    log = project.log()
    state = project.state()
    after = candidate_state(log, done.ops)  # the timeline's looks, then this one
    try:
        look = codegen.project_look(project.dir / codegen.store.FOLDER, after)
    except codegen.StoredCodeError as e:  # another look of the timeline: names a hash only
        return refused(f"I can't preview a look over this timeline: {e}.")
    analysed, tracks = _tracks(storage, project)
    video = _video(storage, project, state)
    name = f"{new_id('export')}.mp4"
    try:
        frames = codegen.render_masked(
            look,
            storage.video_path(video),
            project.exports_dir / name,
            after,
            tracks,
            analysed=analysed,
            seconds=LOOK_PREVIEW_SECONDS,
        )
    except UnsupportedEdit as e:  # names edits, never files
        return refused(f"I can't preview a look over this timeline: {e}.")
    except LookFailed as e:
        return refused(f"The generated code failed when it ran, so there's no preview ({e}).")
    except (RenderError, VideoError, OSError, ValueError) as e:
        logger.exception("previewing a generated look on project %s failed", project.id)
        raise HTTPException(
            status_code=500, detail="couldn't preview the generated look. Nothing was changed."
        ) from e
    if frames == 0:
        return refused("The start of the video is all cut, so there's nothing to preview.")
    url = f"/api/projects/{project.id}/exports/{name}"
    # How long it really is: the cap, or less when a trim or cut takes part of the start away
    # (dry run 5: 3.7 s after a trim from 1.3 s, not "the first 5").
    shown = min(LOOK_PREVIEW_SECONDS, round(frames / float(_probe(storage, project).fps), 1))
    length = "1 second" if shown == 1 else f"{shown:g} seconds"
    # Everything that can fail comes before the save, so a failure never leaves one waiting.
    summary = summarise(log.state(), after, _probe(storage, project).duration)
    try:
        project.set_pending(
            pending.model_copy(update={"ops": comparable(done.ops), "look_preview": name})
        )
    except OSError as e:
        logger.exception("saving the look preview of project %s failed", project.id)
        raise HTTPException(
            status_code=500, detail="couldn't keep this preview. Nothing was changed."
        ) from e
    return ChatReply(
        request_id=request_id,
        status="preview",
        reply=(
            f"Here's a preview of a generated look for that (the first {length}, silent, with "
            f"your masks): {url}. Nothing is changed until you apply it "
            f"(code {stored.sha256[:12]}, {generated.backend})."
        ),
        steps=list(done.steps),
        preview=summary,
    )


def _now() -> datetime:
    return datetime.now(UTC)


def _is_look(plan: Plan) -> bool:
    """A generated look's proposal (F-65): ``apply_look``, which only ``LOOK_TOOLS`` has."""
    return any(call.tool == APPLY_LOOK for call in plan.calls)


def _look_preview(project: Project, pending: PendingPreview, plan: Plan) -> LookPreview | None:
    """A waiting look's rendered preview, for the UI's player (the browser can't draw a look)."""
    name = pending.look_preview
    if name is None or not _EXPORT_NAME.fullmatch(name) or not _is_look(plan):
        return None
    args = plan.calls[0].args
    return LookPreview(
        url=f"/api/projects/{project.id}/exports/{name}",
        description=str(args.get("description", "")),
        code_sha256=str(args.get("code_sha256", "")),
    )


def _check_looks(project: Project, state: TimelineState) -> str | None:
    """Why the timeline's looks can't run here, or None when they can: generated tools turned
    off on this server, or code that's missing, changed on disk or no longer passes the check."""
    if not state.looks:
        return None
    if not codegen.enabled():
        return (
            "it has generated looks, and generated looks are turned off on this server "
            "(VIBE_CODEGEN); undo them, or turn them on"
        )
    try:
        codegen.load_looks(project.dir / codegen.store.FOLDER, state)
    except codegen.StoredCodeError as e:  # names a hash, never a path
        return str(e)
    return None


def _chat_turns(project: Project) -> list[Turn]:
    """The chat so far as the planner LLM reads it, oldest first: one turn per request, with
    the reply it ended on (a proposal that was then applied reads as applied)."""
    latest = {record.request_id: record for record in project.chat()}
    return [Turn(request=record.text, reply=record.reply) for record in latest.values()]


@router.get("/{project_id}/messages")
def get_messages(project_id: str, storage: StorageDep) -> list[ChatMessage]:
    """The chat so far, oldest first, so a reload restores the conversation."""
    project = _open(storage, project_id)
    # A request that was proposed and then settled has two records: the latest one wins.
    latest = {record.request_id: record for record in project.chat()}
    waiting = _waiting(project, clean_up=False)
    waiting_id = waiting.request_id if waiting else None
    return [
        _lost_preview(record)
        if record.status == "preview" and record.request_id != waiting_id
        # A proposal whose pending file is gone or unreadable can never be applied.
        else ChatMessage.model_validate(record.model_dump())
        for record in latest.values()
    ]


def _lost_preview(record: ChatRecord) -> ChatMessage:
    return ChatMessage.model_validate(
        {
            **record.model_dump(),
            "status": "not_applied",
            "reply": "This preview was lost before it was applied. Nothing was changed.",
        }
    )


@router.get("/{project_id}/state")
def get_state(project_id: str, storage: StorageDep) -> TimelineState:
    """The project's timeline state, folded from its op log."""
    return _open(storage, project_id).state()


_CAPTION_FORMATS = {
    "srt": ("application/x-subrip; charset=utf-8", to_srt),
    "vtt": ("text/vtt; charset=utf-8", to_vtt),
}
_SAFE_FILENAME = re.compile(r"[A-Za-z0-9 ._()-]+")


def _caption_filename(name: str, ext: str) -> str:
    """The download name: the project's name when it is plain ASCII with no quotes, else
    ``captions``, so the header never needs escaping."""
    stem = name if _SAFE_FILENAME.fullmatch(name) else "captions"
    return f"{stem}.{ext}"


@router.get(
    "/{project_id}/captions",
    response_class=Response,
    responses={
        200: {
            "description": "The captions file.",
            "content": {
                "application/x-subrip": {"schema": {"type": "string"}},
                "text/vtt": {"schema": {"type": "string"}},
            },
        }
    },
)
def get_captions(
    project_id: str,
    storage: StorageDep,
    format: Literal["srt", "vtt"] = "vtt",  # noqa: A002 (the query parameter's name)
    timing: Literal["output", "source"] = "output",
) -> Response:
    """Subtitles (F-61) made from the cached transcript and the timeline as it is now.

    ``timing=output`` (default) times the cues for the cut video, so they fit an export;
    ``source`` keeps the original video's times. Cut words are dropped and muted words are
    hidden. Read-only, like ``/state``: it never transcribes (404 until the video has a
    transcript; 503 when the cached one is unreadable), takes no lock, and it does not refuse
    while a preview is waiting: captions follow the timeline that has been applied, not the
    proposal.
    """
    project = _open(storage, project_id)
    try:
        transcript = project_transcript(storage, project)
    except ModuleError as e:  # a corrupt cache: the log names the file to delete
        logger.warning("the cached transcript of %s can't be used: %s", project.id, e)
        raise HTTPException(
            status_code=503, detail="this video's cached transcript can't be read"
        ) from e
    if transcript is None:
        raise HTTPException(status_code=404, detail="no transcript yet: transcribe the video first")
    duration = _probe(storage, project).duration
    cues = make_cues(
        transcript,
        project.state(),
        timing=timing,
        duration=duration,
        diarization=_diarization(storage, project),
    )
    media_type, write = _CAPTION_FORMATS[format]
    filename = _caption_filename(project.info.name, format)
    return Response(
        write(cues),
        media_type=media_type,
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'inline; filename="{filename}"',
        },
    )


@router.get("/{project_id}/speakers")
def get_speakers(project_id: str, storage: StorageDep) -> Diarization:
    """Who spoke when (F-32): the video's cached speaker turns, ids ``S1..Sn`` in order of
    first turn, in source time. The player uses them to preview speaker mutes, and the
    transcript panel to label lines.

    Cached only, never made here (``python -m vibe.modules.diarize``). 404 when there are none
    (never diarized, or clips playing in another order than they were diarized in); 503 when
    the cached result can't be used (corrupt, or several cached).
    """
    project = _open(storage, project_id)
    try:
        diarization = project_diarization(storage, project)
    except ModuleError as e:
        logger.warning("diarization for project %s can't be used: %s", project.id, e)
        raise HTTPException(
            status_code=503, detail="this video's speaker turns can't be read"
        ) from e
    if diarization is None:
        raise HTTPException(status_code=404, detail="no speaker turns for this video yet")
    return diarization


@router.post("/{project_id}/transcript")
def transcribe_project(project_id: str, storage: StorageDep) -> Transcript:
    """The video's transcript with word timestamps (F-31), from the cache or made now.

    Making one runs Whisper and can take a while; the project is busy (409) until it's done.
    503 when the server can't transcribe (stub backend with no cached transcript, or no model).
    """
    project = _open(storage, project_id)
    with _one_request_at_a_time(project.id):
        _refuse_while_waiting(project, "before transcribing")
        try:
            return _transcript(storage, project)
        # F-08's errors: also the model server failing, or a corrupt cached transcript (the
        # log names the file to delete). TranscribeError is one of them.
        except ModuleError as e:
            logger.warning("transcribing %s failed: %s", project.id, e)
            raise HTTPException(
                status_code=503, detail="transcription isn't available on this server"
            ) from e
        except NoAudioStream as e:
            raise HTTPException(status_code=400, detail="this video has no audio") from e
        except (VideoError, ValueError) as e:  # ValueError: e.g. an audio stream with no frames
            logger.exception("reading the audio of %s failed", project.id)
            raise HTTPException(status_code=500, detail="couldn't read the video's audio") from e


@router.get("/{project_id}/history")
def get_history(project_id: str, storage: StorageDep) -> HistoryReply:
    """The requests in the op log, and whether undo and redo have something to act on."""
    return _history(_open(storage, project_id))


@router.post("/{project_id}/undo")
def undo(project_id: str, storage: StorageDep) -> HistoryReply:
    """Undo the latest request in effect. 400 if there is nothing to undo."""
    return _undo_or_redo(storage, project_id, "undo")


@router.post("/{project_id}/redo")
def redo(project_id: str, storage: StorageDep) -> HistoryReply:
    """Bring back the most recently undone request. 400 if there is nothing to redo."""
    return _undo_or_redo(storage, project_id, "redo")


@router.post("/{project_id}/masks/remove")
def remove_masks(project_id: str, body: RemoveMasksBody, storage: StorageDep) -> HistoryReply:
    """Stop masking the given targets over the whole clip, as a hand edit (F-42: a person clicked
    a box in the player and removed it). Undo brings them back. 400 if a target isn't masked.
    """
    project = _open(storage, project_id)
    with _one_request_at_a_time(project.id):
        _refuse_while_waiting(project, "before removing a mask")
        call = ToolCall(step_id="s1", tool="remove_mask", args={"targets": body.targets})
        try:
            done = execute_plan(
                Plan(calls=(call,)),
                project,
                request_id=new_id("r"),
                source="user",
                registry=UI_TOOLS,
            )
        except (OSError, ValueError) as e:  # an unreadable timeline, or a write that failed
            logger.exception("removing masks on project %s failed", project.id)
            raise HTTPException(
                status_code=500,
                detail="couldn't remove the mask: the project's files can't be read or written.",
            ) from e
        if not done.ok:
            reason = (done.error or "the edit was refused").removeprefix("remove_mask: ")
            raise HTTPException(status_code=400, detail=reason)
        return _history(project)


@router.post("/{project_id}/masks/effect")
def set_mask_effect(project_id: str, body: MaskEffectBody, storage: StorageDep) -> HistoryReply:
    """Change the effect of the given targets' masks over the whole clip, as a hand edit (F-42:
    a person selected a mask in the player and picked Blur, Pixelate or Black box). Each mask
    keeps its padding. Undo brings the old effect back. 400 if a target isn't masked or already
    has this effect; 409 while the project is busy or a preview waits (F-44).
    """
    project = _open(storage, project_id)
    with _one_request_at_a_time(project.id):
        _refuse_while_waiting(project, "before changing a mask")
        args = {"targets": body.targets, "effect": {"type": body.effect}}
        call = ToolCall(step_id="s1", tool="set_mask_effect", args=args)
        try:
            done = execute_plan(
                Plan(calls=(call,)),
                project,
                request_id=new_id("r"),
                source="user",
                registry=UI_TOOLS,
            )
        except (OSError, ValueError) as e:  # an unreadable timeline, or a write that failed
            logger.exception("changing a mask effect on project %s failed", project.id)
            raise HTTPException(
                status_code=500,
                detail="couldn't change the mask: the project's files can't be read or written.",
            ) from e
        if not done.ok:
            reason = (done.error or "the edit was refused").removeprefix("set_mask_effect: ")
            raise HTTPException(status_code=400, detail=reason)
        return _history(project)


@router.get("/{project_id}/tracks")
def get_tracks(project_id: str, storage: StorageDep) -> TracksReply:
    """Where the targets are over time, for drawing boxes over the preview."""
    project = _open(storage, project_id)
    analysed, tracks = _tracks(storage, project)
    return TracksReply(
        analysed=analysed, outdated=analysed and _outdated(storage, project), tracks=tracks
    )


@router.get("/{project_id}/review")
def get_review(project_id: str, storage: StorageDep) -> ReviewReply:
    """The stretches of the masks a person should check (F-41), most serious first."""
    project = _open(storage, project_id)
    analysed, tracks = _tracks(storage, project)
    return _review(project, analysed, tracks, _frame_index(storage, project))


@router.post("/{project_id}/review/{item_id}")
def act_on_review_item(
    project_id: str, item_id: str, body: ReviewAction, storage: StorageDep
) -> ReviewReply:
    """Confirm one review item or cut it out, as a hand edit, and return the new queue.

    404 if the item is no longer in the queue (someone else's edit changed it); 400 if the
    toolbox refuses, or for confirming a standing rule's stretch (F-51), which can only be cut.
    """
    project = _open(storage, project_id)
    with _one_request_at_a_time(project.id):
        _refuse_while_waiting(project, "before reviewing")
        analysed, tracks = _tracks(storage, project)
        index = _frame_index(storage, project)
        queue = _review(project, analysed, tracks, index)
        item = next((i for i in queue.items if i.item_id == item_id), None)
        if item is None:
            raise HTTPException(
                status_code=404, detail="this spot is no longer in the review queue"
            )
        if body.action == "confirm" and item.rule_id is not None:
            # Confirmations are per track and a rule change doesn't erase them, so one here
            # could hide another rule's stretch later. Cutting it is still possible.
            raise HTTPException(
                status_code=400,
                detail=(
                    "a standing rule's stretch can't be confirmed yet; cut it, or remove the rule"
                ),
            )
        time_range = {"start": item.start, "end": item.end}
        if body.action == "confirm":
            call = ToolCall(
                step_id="s1",
                tool="confirm_mask",
                args={"targets": [item.track_id], "time_range": time_range},
            )
        else:
            call = ToolCall(step_id="s1", tool="cut_range", args={"time_range": time_range})
        try:
            done = execute_plan(
                Plan(calls=(call,)),
                project,
                request_id=new_id("r"),
                source="user",
                duration=index.end,
                tracks=tracks,
                registry=UI_TOOLS,
            )
        except (OSError, ValueError) as e:  # an unreadable timeline, or a write that failed
            logger.exception("%s on a review item of project %s failed", body.action, project.id)
            raise HTTPException(
                status_code=500,
                detail="couldn't apply this: the project's files can't be read or written.",
            ) from e
        if not done.ok:
            reason = (done.error or "the edit was refused").removeprefix(f"{call.tool}: ")
            raise HTTPException(status_code=400, detail=reason)
        return _review(project, analysed, tracks, index)


@router.post("/{project_id}/analysis")
def analyse(project_id: str, storage: StorageDep) -> AnalysisReply:
    """Make sure the video has a vision analysis (F-10). 503 when this server can't provide one.

    A video whose track set in use was made with the app's current settings (Settings'
    vision thresholds, ``VIBE_VISION_DETECTORS``) is answered as it is. Otherwise the app's
    analysis runs through F-08's backend: ``stub`` only replays the cache, ``local`` runs it
    here and ``remote`` on the model server. Running it can take a while; the project is busy
    (409) until it's done. A video that can't be analysed is 503, never an empty result.

    The set it makes (or replays) becomes the video's default, so after the settings change,
    this is how a video gets analysed again. It also settles a model comparison that left
    several sets and no default, instead of guessing.
    """
    project = _open(storage, project_id)
    analysis = _app_analysis(storage)
    with _one_request_at_a_time(project.id):
        _refuse_while_waiting(project, "before analysing")
        clips = project.state().clips
        if clips:
            # Each clip's segment, so its tracks stay the same in any order (F-62 phase 2).
            for span in clips:
                try:
                    project, video = segment(storage, project, span.clip_id)
                except (JoinError, VideoError, OSError) as e:
                    logger.exception("fitting a clip of %s for analysis failed", project.id)
                    raise HTTPException(
                        status_code=500, detail="couldn't read this project's clips"
                    ) from e
                if _needs_vision(storage, video.sha256, analysis):
                    _run_vision(storage, project, video, analysis)
        elif _needs_vision(storage, project.info.video.sha256, analysis):
            _run_vision(storage, project, project.info.video, analysis)
        analysed, tracks = _tracks(storage, project)
        return AnalysisReply(analysed=analysed, tracks=len(tracks))


def _app_analysis(storage: Storage) -> VisionAnalysis:
    """The analysis the app runs now, with Settings' vision thresholds."""
    try:
        return vision_analysis(storage.root)
    except SettingsError as e:
        logger.error("%s", e)
        raise HTTPException(500, "settings.json in the data folder can't be read") from e
    except ValueError as e:  # a bad VIBE_VISION_DETECTORS spec
        logger.warning("the app's vision analysis can't be built: %s", e)
        raise HTTPException(status_code=503, detail=_VISION_FAILED) from e


def _tracks_in_use(storage: Storage, sha: str) -> str | None:
    """The key of the track set the app reads for this video (``load_tracks``): the default,
    else the only one. ``None`` when there's none, or several and no default."""
    key = default_tracks_key(storage, sha)
    if key is not None:
        return key
    keys = track_keys(storage, sha)
    return keys[0] if len(keys) == 1 else None


def _needs_vision(storage: Storage, sha: str, analysis: VisionAnalysis) -> bool:
    """Whether ``analysis`` should run (or be replayed) for this video: no set is in use, or
    the one in use was made with other settings. The stub backend only replays, so there a
    video that has a set keeps it unless ``analysis``'s own is cached."""
    try:
        in_use = _tracks_in_use(storage, sha)
    except CacheError:
        return False  # a broken default marker: _tracks says so
    if in_use == analysis.key:
        return False
    if in_use is not None and config.model_backend() == "stub":
        return storage.cache_path(sha, analysis.kind, analysis.key).exists()
    return True


def _outdated(storage: Storage, project: Project) -> bool:
    """The project is analysed, but not with the app's current settings, so the UI offers to
    analyse it again. False when the settings can't be read: the other routes say why."""
    try:
        analysis = vision_analysis(storage.root)
    except (SettingsError, ValueError):
        return False
    clips = project.state().clips
    if not clips:
        return _needs_vision(storage, project.info.video.sha256, analysis)
    segments = [project.info.clip(span.clip_id).segment for span in clips]
    return any(_needs_vision(storage, s.sha256, analysis) for s in segments if s is not None)


def _run_vision(
    storage: Storage, project: Project, video: VideoRef, analysis: VisionAnalysis
) -> None:
    """Detect and track ``video`` (the project's, or a clip's segment) with ``analysis``, cache
    it and make it the video's default."""
    try:
        result = run_analysis(storage, video, analysis)
    except NoAnalysis as e:  # stub, nothing cached: never "no targets"
        raise HTTPException(status_code=503, detail=_NO_ANALYSIS) from e
    except VisionNotInstalled as e:
        logger.warning("analysing %s: %s", project.id, e)
        raise HTTPException(status_code=503, detail=_NO_VISION) from e
    except (ModuleError, ValueError) as e:  # ValueError: a bad VIBE_VISION_DETECTORS spec
        logger.warning("analysing %s failed: %s", project.id, e)
        raise HTTPException(status_code=503, detail=_VISION_FAILED) from e
    except (VideoError, OSError) as e:
        logger.exception("reading the video of %s for analysis failed", project.id)
        raise HTTPException(status_code=500, detail="couldn't read this project's video") from e
    # The app reads the default: without this it would keep the old settings' set, and a model
    # comparison (CLI, bake-off) would leave it unmarked sets to pick from.
    set_default_tracks(storage, video.sha256, result.key)


def _diarization(storage: Storage, project: Project) -> Diarization | None:
    """The project's diarization (F-32), or ``None``: never diarized, corrupt, several cached,
    or clips reordered. Without it, an export with a speaker mute is refused (422), never
    guessed."""
    try:
        return project_diarization(storage, project)
    except ModuleError as exc:
        logger.warning("diarization for project %s can't be used: %s", project.id, exc)
        return None


_NOTHING_TO_BURN = ["no captions burned in: no words are left after the cuts and mutes"]


def _burn_cues(storage: Storage, project: Project, state: TimelineState) -> list[Cue]:
    """The caption cues to burn into an export (F-61): the ones ``GET .../captions`` gives in
    output timing. 422 without a transcript (the plain export still works); 503 when the cached
    one can't be read."""
    try:
        transcript = project_transcript(storage, project)
    except ModuleError as e:
        logger.warning("the cached transcript of %s can't be used: %s", project.id, e)
        raise HTTPException(
            status_code=503, detail="this video's cached transcript can't be read"
        ) from e
    if transcript is None:
        raise HTTPException(
            status_code=422,
            detail="can't burn in captions: no transcript yet. Transcribe the video first, "
            "or export without captions.",
        )
    duration = _probe(storage, project).duration
    return make_cues(
        transcript,
        state,
        timing="output",
        duration=duration,
        diarization=_diarization(storage, project),
    )


@router.post("/{project_id}/exports")
def create_export(
    project_id: str,
    storage: StorageDep,
    captions: Literal["none", "burn"] = "none",
) -> ExportReply:
    """Render the timeline into a new MP4 in the project's ``exports/``. 422 with the reason
    when the timeline has an edit the renderer can't apply yet, or cuts that leave nothing.

    ``captions=burn`` draws the captions (F-61, the cues of ``GET .../captions`` in output
    timing) into the picture; it needs a transcript (422 without one). ``none`` (the default)
    leaves the picture as the timeline makes it."""
    project = _open(storage, project_id)
    with _one_request_at_a_time(project.id):
        # The player shows the proposed edit; an export now would leave it out.
        _refuse_while_waiting(project, "before exporting")
        state = project.state()
        cues = _burn_cues(storage, project, state) if captions == "burn" else None
        analysed, tracks = _tracks(storage, project)
        diarization = _diarization(storage, project)
        if (why := _check_looks(project, state)) is not None:
            raise HTTPException(status_code=422, detail=f"can't export this timeline: {why}")
        try:
            look = codegen.project_look(project.dir / codegen.store.FOLDER, state)
        except codegen.StoredCodeError as e:  # changed between the check and now
            raise HTTPException(status_code=422, detail=f"can't export this timeline: {e}") from e
        name = f"{new_id('export')}.mp4"
        video = _video(storage, project, state)
        masks, mask_issue = _shape_masks(storage, project, video, state, tracks)
        try:
            plates = _removal_plates(storage, project, video, state, tracks)
            result = export(
                storage.video_path(video),
                state,
                tracks,
                project.exports_dir / name,
                noise_profile=lambda rate, layout: cached_noise_profile(
                    storage, video, rate, layout
                ),
                diarization=diarization,
                analysed=analysed,
                captions=cues,
                look=look,
                masks=masks,
                plates=plates,
            )
        except (UnsupportedEdit, NothingToRender, LookFailed) as e:
            # These only name edits (rule labels, speakers, filters, a look's frames), never
            # files. A look that fails stops the export: never a file without it (F-65).
            raise HTTPException(status_code=422, detail=f"can't export this timeline: {e}") from e
        except (RenderError, VideoError, ModuleError, OSError, ValueError) as e:
            logger.exception("exporting project %s failed", project.id)
            raise HTTPException(status_code=500, detail="couldn't render this project") from e
        return ExportReply(
            name=name,
            url=f"/api/projects/{project.id}/exports/{name}",
            duration=result.duration,
            # Times in the exported file (on-screen time), where the user will look (bug 3).
            issues=([mask_issue] if mask_issue else [])
            + [
                f"{i.track_id}: {i.message} "
                f"({clock(state.source_to_output(i.first_seen))}–"
                f"{clock(state.source_to_output(i.last_seen))})"
                for i in result.issues
            ]
            + [
                "muting a speaker also silenced someone talking over them "
                f"({clock(state.source_to_output(iv.start))}–"
                f"{clock(state.source_to_output(iv.end))})"
                for iv in result.also_silenced
            ]
            + (_NOTHING_TO_BURN if cues == [] else []),
        )


def _shape_masks(
    storage: Storage, project: Project, video: VideoRef, state: TimelineState, tracks: list[Track]
) -> tuple[MaskSet | None, str | None]:
    """The F-15 masks for ``video``, when ``VIBE_SEGMENTER`` is set: computed only for the
    tracks the timeline masks and the people a background edit keeps (F-63), cached under
    ``video``'s sha256.

    ``video`` must be the one that's rendered and played (``_video``: a multi-clip project's
    clips joined in their current order), because the tracks' times are project time.
    ``(None, why)`` when the masks can't be made: the export then hides everything by its padded
    box, as before, and says so. ``(None, None)`` when shapes are off (the default) or nothing
    is masked and the background isn't changed."""
    spec = config.segmenter()
    if spec is None or not (state.masks or state.background):
        return None, None
    try:
        segmenter = _segmenter(spec)
        with _segmenting:
            masks, report = ensure_masks(
                storage, video.sha256, storage.video_path(video), state, tracks, segmenter
            )
    except Exception:  # bad spec, missing package or weights, GPU out of memory...
        logger.exception("segmenting for project %s failed; exporting with boxes", project.id)
        what = "masked targets were hidden" if state.masks else "people were kept"
        return None, f"shapes unavailable: {what} by their boxes"
    logger.info("masks for project %s: %s", project.id, report)
    return masks, None


def _removal_plates(
    storage: Storage, project: Project, video: VideoRef, state: TimelineState, tracks: list[Track]
) -> Plates | None:
    """The backgrounds removed targets are filled from (F-16), worked out from ``video`` (the one
    that's rendered, like ``_shape_masks``) and cached under its sha256 by what's removed and the
    tracks (``plates_key``), so exporting again doesn't read the clip twice. None when nothing is
    removed. A cache that can't be written only costs the next export the pre-pass again."""
    if not has_removals(state):
        return None
    key = plates_key(video.sha256, state, tracks)
    path = storage.cache_path(video.sha256, PLATES_KIND, key).with_suffix(".npz")
    plates = load_plates(path)
    if plates is not None:
        return plates
    plates = build_plates(storage.video_path(video), state, tracks)
    try:
        save_plates(path, plates)
    except OSError:
        logger.exception("caching the plates for project %s failed", project.id)
    return plates


_segmenting = threading.Lock()
"""One segmentation at a time: they share the GPU and the cached model."""


@functools.cache
def _segmenter(spec: str) -> Segmenter:
    """The segmenter for ``spec``, built once per server: building SAM 2.1 loads its weights."""
    return make_segmenter(spec)


class ShapesReply(Model):
    shapes: dict[str, list[ShapeFrame]] = Field(
        description="By track id, in time order: the shape of each masked target at its "
        "keyframes, for the preview to clip its effect to (F-15). Tracks with no cached shape "
        "aren't listed: the preview keeps their box."
    )


@router.get("/{project_id}/shapes")
def get_shapes(project_id: str, storage: StorageDep) -> ShapesReply:
    """The shapes already cached for the masked targets (none if nothing was segmented yet), for
    the video the player shows."""
    project = _open(storage, project_id)
    state = project.state()
    _, tracks = _tracks(storage, project)
    video = _video(storage, project, state)
    files = cached_files(storage, video.sha256)
    return ShapesReply(shapes=preview_shapes(state, tracks, files))


@router.post("/{project_id}/shapes")
def make_shapes(project_id: str, storage: StorageDep) -> ShapesReply:
    """Segment the masked targets that have no shape yet (``VIBE_SEGMENTER``), then reply like
    ``GET``. 503 when this server has no segmenter or it can't run: the preview and the export
    keep the boxes. Doesn't hold the project, so chatting goes on while it runs."""
    if config.segmenter() is None:
        raise HTTPException(status_code=503, detail="this server can't make shapes")
    project = _open(storage, project_id)
    state = project.state()
    _, tracks = _tracks(storage, project)
    video = _video(storage, project, state)
    _, issue = _shape_masks(storage, project, video, state, tracks)
    if issue is not None:
        raise HTTPException(status_code=503, detail="this server can't make shapes")
    files = cached_files(storage, video.sha256)
    return ShapesReply(shapes=preview_shapes(state, tracks, files))


@router.get(
    "/{project_id}/exports/{name}",
    response_class=FileResponse,
    responses={200: {"description": "The MP4.", "content": {"video/mp4": {}}}},
)
def get_export(project_id: str, name: str, storage: StorageDep) -> FileResponse:
    """One rendered MP4, by the name ``POST .../exports`` returned."""
    project = _open(storage, project_id)
    # The name is checked before it goes anywhere near a path.
    if not _EXPORT_NAME.fullmatch(name) or not (project.exports_dir / name).is_file():
        raise HTTPException(status_code=404, detail="no such export")
    return FileResponse(project.exports_dir / name, media_type="video/mp4")


# --- Preview before apply (F-44) -------------------------------------------------------------


@router.get("/{project_id}/preview")
def get_preview(project_id: str, storage: StorageDep) -> PreviewReply | None:
    """The edit waiting for a go-ahead, shown as the state it would make. ``null`` if none waits.

    "Nothing waiting" is the usual answer (the UI asks after every request), so it is a 200 with
    ``null``, not a 404 that every browser logs as an error. 404 still means no such project.

    Worked out again from the current timeline each time, so it never shows a stale picture.
    An edit that can't run any more (the timeline changed, or the saved plan is no good) is
    still answered, with ``problem`` set, so it can be seen and discarded.
    """
    project = _open(storage, project_id)
    pending = _waiting(project, clean_up=False)  # a GET changes no files
    if pending is None:
        return None
    duration = _probe(storage, project).duration
    log = project.log()
    before = log.state()
    try:
        done, plan = _dry_run(storage, project, pending)
    except PreviewProblem as e:
        return _problem_reply(pending, before, duration, str(e), [])
    if not done.ok:  # the timeline moved on: say why, show it as it is, allow only a discard
        why = explain_failure(plan, done)
        return _problem_reply(pending, before, duration, why, list(done.steps))
    if (why := _changed_since(pending, done)) is not None:
        return _problem_reply(pending, before, duration, why, list(done.steps))
    after = candidate_state(log, done.ops)
    return PreviewReply(
        request_id=pending.request_id,
        text=pending.text,
        reply=describe(plan, done),
        steps=list(done.steps),
        state=after,
        preview=summarise(before, after, duration),
        look=_look_preview(project, pending, plan),
    )


@router.post("/{project_id}/preview/accept")
def accept_preview(project_id: str, storage: StorageDep) -> ChatReply:
    """Apply the waiting edit: write the ops the preview showed, and nothing else.

    The plan is dry-run again against the project as it is now. If the toolbox refuses it, or
    it would now write something other than what was shown (the tracks or the transcript it
    was planned on changed), it is ``not_applied`` and nothing is written.
    """
    project = _open(storage, project_id)
    with _one_request_at_a_time(project.id):
        pending = _pending_or_404(project)
        reply = _accept(storage, project, pending)
        _settle(project, pending, reply)
        return reply


def _accept(storage: Storage, project: Project, pending: PendingPreview) -> ChatReply:
    def refused(text: str, steps: list[StepReport] | None = None) -> ChatReply:
        return ChatReply(
            request_id=pending.request_id, status="not_applied", reply=text, steps=steps or []
        )

    try:
        done, plan = _dry_run(storage, project, pending)
    except PreviewProblem as e:  # the saved plan is no good: settle it, write nothing
        return refused(f"I couldn't apply this preview: {e} Nothing was changed.")
    steps = list(done.steps)
    if not done.ok:
        return refused(explain_failure(plan, done), steps)
    if (why := _changed_since(pending, done)) is not None:
        return refused(f"{why} Nothing was changed.", steps)
    if not done.ops:  # never report an edit that wrote nothing
        return refused("That changes nothing, so nothing was written.", steps)
    if _is_look(plan):  # never write a look that couldn't be exported (F-65)
        after = candidate_state(project.log(), done.ops)
        if (why := _check_looks(project, after)) is not None:
            return refused(f"I couldn't apply this look: {why}. Nothing was changed.", steps)
    try:
        _write_ops(storage, project, list(done.ops))  # the very ops the dry run showed, at once
    except ClipsRefused as e:
        return refused(_unchanged(str(e)), steps)
    except ClipsNotJoined:
        return refused(CLIPS_NOT_JOINED, steps)
    except (OSError, ValueError) as e:
        logger.exception("applying the preview %s on %s failed", pending.request_id, project.id)
        raise HTTPException(
            status_code=500,
            detail="couldn't apply this request: the project's files can't be read or written.",
        ) from e
    return ChatReply(
        request_id=pending.request_id, status="applied", reply=describe(plan, done), steps=steps
    )


_CHANGED = (
    "The video's analysis or transcript changed since this preview, so it would now change "
    "something else. Discard it and ask again to see the new result."
)


def _changed_since(pending: PendingPreview, done: Execution) -> str | None:
    """Why the dry run no longer matches what was shown, or None when it does. A preview saved
    without its ops can't be checked, so it fails closed."""
    if pending.ops is None:
        return "This preview was saved by an older version and can't be checked. Discard it."
    if comparable(done.ops) != pending.ops:
        return _CHANGED
    return None


@router.post("/{project_id}/preview/reject")
def reject_preview(project_id: str, storage: StorageDep) -> ChatReply:
    """Throw the waiting edit away. Nothing is written."""
    project = _open(storage, project_id)
    with _one_request_at_a_time(project.id):
        pending = _pending_or_404(project)
        reply = ChatReply(
            request_id=pending.request_id,
            status="not_applied",
            reply="Discarded the preview. Nothing was changed.",
        )
        _settle(project, pending, reply)
        return reply


# --- Helpers --------------------------------------------------------------------------------


def _video(storage: Storage, project: Project, state: TimelineState | None = None) -> VideoRef:
    """The video to play and render: a multi-clip project's clips joined in their current order
    (F-62 phase 2). Joining an order for the first time takes a while."""
    try:
        return project_video(storage, project, state)
    except (JoinError, VideoError, OSError, StorageError) as e:
        logger.exception("joining the clips of project %s failed", project.id)
        raise HTTPException(status_code=500, detail="couldn't join this project's clips") from e


def _transcript(storage: Storage, project: Project) -> Transcript:
    transcript = project_transcript(
        storage, project, backend=config.transcribe_backend(), compute=True
    )
    assert transcript is not None  # compute makes one or raises
    return transcript


def _probe(storage: Storage, project: Project) -> VideoInfo:
    try:
        return probe(storage.video_path(_video(storage, project)))
    except (VideoError, OSError) as e:
        logger.exception("probing the video of project %s failed", project.id)
        raise HTTPException(status_code=500, detail="couldn't read this project's video") from e


def _tracks(storage: Storage, project: Project) -> tuple[bool, list[Track]]:
    """``(analysed, tracks)``: the video's cached tracks plus the project's hand-drawn ones.

    Hand-drawn tracks come back even when the video was never analysed, because the preview and
    the renderer need them. (The toolbox doesn't get them then: ``project_tracks``.) An analysis
    that can't be trusted is 503, not "none", so nothing renders without tracks it should have.
    """
    try:
        cached = detector_tracks(storage, project)
        drawn = project.user_tracks()
    except (CacheError, ValidationError) as e:
        logger.warning("tracks for project %s can't be used: %s", project.id, e)
        raise HTTPException(status_code=503, detail=_BAD_ANALYSIS) from e
    return cached is not None, [*(cached or []), *drawn]


@functools.lru_cache(maxsize=8)
def _cached_frame_index(path: str) -> FrameIndex:
    # Videos are content-addressed by sha256, so a path never changes what it holds and the
    # cache needs no invalidation.
    return FrameIndex.build(path)


def _frame_index(storage: Storage, project: Project) -> FrameIndex:
    try:
        return _cached_frame_index(str(storage.video_path(_video(storage, project))))
    except (VideoError, OSError, ValueError) as e:
        logger.exception("reading the frames of project %s failed", project.id)
        raise HTTPException(status_code=500, detail="couldn't read this project's video") from e


def _review(
    project: Project, analysed: bool, tracks: list[Track], index: FrameIndex
) -> ReviewReply:
    queue = review_queue(
        project.state(),
        tracks,
        duration=index.end,
        frame_times=index.times.tolist(),
        analysed=analysed,
    )
    return ReviewReply(
        analysed=analysed,
        items=queue.items,
        held_seconds=queue.held_seconds,
        rules_not_audited=queue.rules_not_audited,
    )


def _run(
    storage: Storage,
    project: Project,
    plan: Plan,
    request_id: str,
    selection: list[str] | None = None,
) -> ChatReply:
    """Run a plan and say what happened. Only a plan whose ops were written is ``applied``.

    The plan runs on a copy first and its ops are written through ``_write_ops``, so a clip
    change (F-62) is joined before anything is written."""
    try:
        done = execute_request(
            storage, project, plan, request_id, commit=False, selection=selection
        )
        if done.ok:
            _write_ops(storage, project, list(done.ops))
    except ClipsRefused as e:
        return ChatReply(
            request_id=request_id,
            status="clarify",
            reply=_unchanged(str(e)),
            steps=list(done.steps),
        )
    except ClipsNotJoined:
        return ChatReply(
            request_id=request_id,
            status="not_applied",
            reply=CLIPS_NOT_JOINED,
            steps=list(done.steps),
        )
    except (PlanError, VideoError, OSError, ValueError) as e:
        # A missing video, an unreadable timeline, a failed write: not the user's fault.
        logger.exception("running %s on project %s failed", request_id, project.id)
        raise HTTPException(
            status_code=500,
            detail="couldn't apply this request: the project's files can't be read or written.",
        ) from e
    status: ReplyStatus = "not_applied"
    if done.ok and done.ops:
        status, text = "applied", describe(plan, done)
    elif done.ok and any(c.tool in CLIP_TOOLS for c in plan.calls):
        text = f"{describe(plan, done)} Nothing was changed."  # "Clip 1 is already at the start."
    elif done.ok:  # never report an edit that wrote nothing
        text = "That changes nothing, so nothing was written."
    elif (question := _clip_question(done)) is not None:
        return ChatReply(
            request_id=request_id, status="clarify", reply=question, steps=list(done.steps)
        )
    else:
        text = explain_failure(plan, done)
    return ChatReply(request_id=request_id, status=status, reply=text, steps=list(done.steps))


CLIPS_NOT_JOINED = (
    "I couldn't put the clips together in that order, so nothing was changed. Try again; if it "
    "fails again, the project's clip files may be missing."
)


def _unchanged(reason: str) -> str:
    """A tool's or a safeguard's reason as a reply: "This project has ... Nothing was changed."."""
    reason = reason.strip()
    if reason[-1] not in ".?!":
        reason += "."
    return f"{reason[:1].upper()}{reason[1:]} Nothing was changed."


def _clip_question(done: Execution) -> str | None:
    """A refused clip change (F-62: a clip the project doesn't have, a project that is one
    video) as a question's reply, or None for any other refusal. The planner can't know the
    clips, so the toolbox finds out, and the user is asked to say it again."""
    step = done.steps[-1]
    if step.tool not in CLIP_TOOLS:
        return None
    return _unchanged((done.error or "that clip change was refused").removeprefix(f"{step.tool}: "))


class PreviewProblem(Exception):
    """A saved plan that can't be run at all (unknown tool, wrong shape): not a server fault,
    and not something to retry. The message says why, for the user."""


def _waiting(project: Project, *, clean_up: bool = True) -> PendingPreview | None:
    """The preview waiting for a go-ahead, or None.

    A saved preview that was already settled (its request wrote ops, or the chat has its
    outcome: a reject writes no ops) is not waiting; only the cleanup after it didn't finish (a
    crash, a full disk). It is never applied a second time. With ``clean_up`` its file is
    removed; the read-only routes pass False, since they don't hold the project's lock.
    """
    pending = project.pending()
    if pending is None:
        return None
    if not _settled(project, pending.request_id):
        return pending
    if clean_up:
        try:
            project.clear_pending()
        except OSError:
            logger.exception("clearing the settled preview of project %s failed", project.id)
    return None


def _settled(project: Project, request_id: str) -> bool:
    if any(op.request_id == request_id for op in project.log()):
        return True
    outcomes = [record.status for record in project.chat() if record.request_id == request_id]
    return bool(outcomes) and outcomes[-1] != "preview"


def _refuse_while_waiting(project: Project, what: str) -> None:
    """409 while a cut or keep waits: its preview was made on the timeline as it is now."""
    if _waiting(project) is not None:
        raise HTTPException(
            status_code=409, detail=f"a preview is waiting: apply it or discard it {what}"
        )


def _pending_or_404(project: Project, *, clean_up: bool = True) -> PendingPreview:
    pending = _waiting(project, clean_up=clean_up)
    if pending is None:
        raise HTTPException(status_code=404, detail="no preview is waiting")
    return pending


def _plan_of(pending: PendingPreview) -> Plan:
    try:
        return Plan.model_validate(pending.plan)
    except ValidationError as e:
        logger.warning("the saved plan of %s is not a plan: %s", pending.request_id, e)
        raise PreviewProblem("the saved plan is damaged.") from e


def _dry_run(storage: Storage, project: Project, pending: PendingPreview):
    plan = _plan_of(pending)
    try:
        done = execute_request(
            storage,
            project,
            plan,
            pending.request_id,
            commit=False,
            selection=pending.selection,
            # A generated look's plan is apply_look only; every other plan, the planner's tools.
            registry=LOOK_TOOLS if _is_look(plan) else TOOLS,
        )
        return done, plan
    except PlanError as e:  # e.g. a tool the toolbox no longer has
        logger.warning("the saved plan of %s is not valid now: %s", pending.request_id, e)
        raise PreviewProblem("the saved plan is no longer valid.") from e
    except (VideoError, OSError, ValueError) as e:
        logger.exception("previewing %s on project %s failed", pending.request_id, project.id)
        raise HTTPException(
            status_code=500, detail="couldn't preview this request: the project's files fail"
        ) from e


def _problem_reply(
    pending: PendingPreview,
    now: TimelineState,
    duration: float,
    why: str,
    steps: list[StepReport],
) -> PreviewReply:
    """A preview that can't be applied: the timeline as it is, and why. Only a discard is left."""
    return PreviewReply(
        request_id=pending.request_id,
        text=pending.text,
        reply=why,
        steps=steps,
        state=now,
        preview=summarise(now, now, duration),
        problem=why,
    )


def _propose(
    storage: Storage,
    project: Project,
    plan: Plan,
    request_id: str,
    text: str,
    selection: list[str] | None = None,
) -> ChatReply:
    """Dry-run a heavy plan and keep it for a go-ahead. A plan a tool refuses is reported as
    ``not_applied`` right away, like any other, and leaves nothing waiting."""
    pending = PendingPreview(
        request_id=request_id,
        text=text,
        plan=plan.model_dump(mode="json"),
        at=datetime.now(UTC),
        selection=selection,
    )
    try:
        done, _ = _dry_run(storage, project, pending)
    except PreviewProblem as e:  # a plan the planner just made: a bug, not the user's fault
        logger.exception("proposing %s failed: %s", request_id, e)
        raise HTTPException(
            status_code=500, detail="couldn't plan this request. Nothing was changed."
        ) from e
    if not done.ok:
        question = _clip_question(done)
        return ChatReply(
            request_id=request_id,
            status="not_applied" if question is None else "clarify",
            reply=explain_failure(plan, done) if question is None else question,
            steps=list(done.steps),
        )
    log = project.log()
    before, after = log.state(), candidate_state(log, done.ops)
    if before == after:  # e.g. cutting what is already cut: nothing to look at or apply
        return ChatReply(
            request_id=request_id,
            status="not_applied",
            reply="That's already in place, so nothing would change. Nothing was changed.",
            steps=list(done.steps),
        )
    # Everything that can fail comes before the save, so a failure never leaves one waiting.
    summary = summarise(before, after, _probe(storage, project).duration)
    try:
        project.set_pending(pending.model_copy(update={"ops": comparable(done.ops)}))
    except OSError as e:
        logger.exception("saving the preview of project %s failed", project.id)
        raise HTTPException(
            status_code=500, detail="couldn't keep this preview. Nothing was changed."
        ) from e
    return ChatReply(
        request_id=request_id,
        status="preview",
        reply=f"{describe(plan, done)} Nothing is changed until you apply it.",
        steps=list(done.steps),
        preview=summary,
    )


def _settle(project: Project, pending: PendingPreview, reply: ChatReply) -> None:
    """The preview is answered: forget it, and let the chat show how it ended."""
    try:
        project.clear_pending()
    except OSError:
        # The edit (or its refusal) is done; a leftover file is recognised as settled later
        # (`_waiting`), so this must not turn a success into an error.
        logger.exception("clearing the preview of project %s failed", project.id)
    _remember(project, pending.text, reply)


def _remember(project: Project, text: str, reply: ChatReply) -> None:
    """Add the request and its reply to the project's chat. The edit is already written (or
    refused) by now, so a chat that can't be saved is logged and doesn't fail the request."""
    record = ChatRecord(
        request_id=reply.request_id,
        text=text,
        status=reply.status,
        reply=reply.reply,
        steps=[step.model_dump(mode="json") for step in reply.steps],
        at=datetime.now(UTC),
    )
    try:
        project.append_chat(record)
    except OSError:
        logger.exception("saving the chat of project %s failed", project.id)


def _history(project: Project) -> HistoryReply:
    log = project.log()
    history = log.history()
    chat = {record.request_id: record for record in project.chat()}
    kinds: dict[str, list[str]] = {}
    sources: dict[str, Source] = {}
    for op in log:
        if isinstance(op, Undo | Redo):
            continue
        kinds.setdefault(op.request_id, []).append(op.kind)
        sources.setdefault(op.request_id, op.source)
    return HistoryReply(
        requests=[
            HistoryEntry(
                request_id=request_id,
                source=sources[request_id],
                status="undone" if request_id in history.undone else "applied",
                kinds=kinds[request_id],
                text=chat[request_id].text if request_id in chat else None,
                reply=chat[request_id].reply if request_id in chat else None,
            )
            for request_id in kinds
        ],
        can_undo=history.can_undo is not None,
        can_redo=history.can_redo is not None,
    )


class TrimRequest(Model):
    start: float = Field(ge=0, description="Source seconds where the kept part starts.")
    end: float = Field(gt=0, description="Source seconds where it ends.")


@router.post("/{project_id}/trim")
def trim(project_id: str, body: TrimRequest, storage: StorageDep) -> HistoryReply:
    """Keep only ``start``..``end`` of the source (the timeline's trim handles), as a hand edit:
    ``keep_range`` through the toolbox, as the user, with its own request id, so undo takes it
    back. 400 when the toolbox refuses (a range past the end, the whole video, or one earlier
    cuts already removed)."""
    if body.end <= body.start:
        raise HTTPException(status_code=400, detail="the trim must end after it starts")
    project = _open(storage, project_id)
    with _one_request_at_a_time(project.id):
        _refuse_while_waiting(project, "before trimming")
        index = _frame_index(storage, project)
        call = ToolCall(
            step_id="s1",
            tool="keep_range",
            args={"time_range": {"start": body.start, "end": body.end}},
        )
        try:
            done = execute_plan(
                Plan(calls=(call,)),
                project,
                request_id=new_id("r"),
                source="user",
                duration=index.end,
                registry=UI_TOOLS,
            )
        except (OSError, ValueError) as e:  # an unreadable timeline, or a write that failed
            logger.exception("trimming project %s failed", project.id)
            raise HTTPException(
                status_code=500,
                detail="couldn't trim: the project's files can't be read or written.",
            ) from e
        if not done.ok:
            reason = (done.error or "the trim was refused").removeprefix("keep_range: ")
            raise HTTPException(status_code=400, detail=reason)
        return _history(project)


def _undo_or_redo(storage: Storage, project_id: str, tool: Literal["undo", "redo"]) -> HistoryReply:
    """A hand edit: through the toolbox like the agent's, as the user, with its own request id."""
    project = _open(storage, project_id)
    with _one_request_at_a_time(project.id):
        _refuse_while_waiting(project, f"before {tool}")
        plan = Plan(calls=(ToolCall(step_id="s1", tool=tool),))
        try:
            done = execute_plan(plan, project, request_id=new_id("r"), source="user")
        except (OSError, ValueError) as e:  # an unreadable timeline, or a write that failed
            logger.exception("%s on project %s failed", tool, project.id)
            raise HTTPException(
                status_code=500,
                detail=f"couldn't {tool}: the project's files can't be read or written.",
            ) from e
        if not done.ok:
            reason = (done.error or f"nothing to {tool}").removeprefix(f"{tool}: ")
            raise HTTPException(status_code=400, detail=reason)
        return _history(project)
