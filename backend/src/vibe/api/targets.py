"""Target something on screen by hand (F-14): click a target, or draw a box around one.

    POST /api/projects/{id}/targets     mask what was clicked or boxed; the reply says how

Three ways a request ends up masking a track, said in the reply's ``how``:

- ``picked``: a click (``point``) on a target the analysis or an earlier box already follows.
  The smallest box under the click wins, so a face inside a person box can be clicked.
- ``matched``: a drawn ``box`` that an already followed target fills (IoU ``MATCH_IOU`` or
  more). That track is masked, so drawing over a detected person doesn't add a copy of it.
- ``followed``: anything else drawn. The box is followed through the clip on CPU
  (``vibe.modules.vision.follow``), at most ``FollowSettings.max_seconds`` each way because the
  project is busy meanwhile, and saved as a hand-drawn track in ``tracks.user.json``.

The mask is a hand edit like the review queue's: one ``mask_targets`` (``add_mask`` with
literal track ids, in ``HAND_TOOLS``) through the toolbox with source ``user`` and its own
request id, so undo takes it back. A track that was ``picked`` or ``matched`` is masked while
it's on screen (``while_tracked``, as for one described target, F-13), unless it's a
hand-drawn track: those, and a ``followed`` box, are masked over the whole clip. Where the
follower lost it, the renderer holds its last box, marked lost, and the review queue lists that
stretch, so a weak tracker never quietly unmasks something (privacy fails closed).

Undo removes the mask, not the drawn track: geometry isn't in the op log (ARCHITECTURE "The
contract"), and an unmasked track changes nothing in the render.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import Field, ValidationError, field_validator

from vibe.agent import Plan, ToolCall, execute_plan
from vibe.agent.describe import clock
from vibe.api.projects import (
    MIN_BOX,
    Box,
    PointedAt,
    StorageDep,
    _frame_index,
    _one_request_at_a_time,
    _open,
    _refuse_while_waiting,
    _tracks,
    _video,
)
from vibe.contract import Keyframe, Track, new_id
from vibe.contract.common import EffectType, Model, TimeRange
from vibe.modules.vision.detection import iou
from vibe.modules.vision.follow import FollowSettings, follow_box
from vibe.render.geometry import MAX_GAP_SECONDS, TrackPath
from vibe.storage import Project, Storage
from vibe.toolbox import UI_TOOLS
from vibe.video import FrameIndex, VideoError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/projects", tags=["projects"])

MATCH_IOU = 0.5
"""A drawn box over an already followed target counts as that target from this much overlap."""

_EFFECT_WORDS = {"blur": "Blurred", "pixelate": "Pixelated", "box": "Covered", "remove": "Removed"}

_FOLLOW = FollowSettings()
"""How a drawn box is followed. ``max_seconds`` limits how long the project stays busy."""


class TargetRequest(PointedAt):
    """A click (``point``) or drawn box (``box``) to mask now, with its effect."""

    effect: EffectType = "blur"
    label: str = Field(
        default="object",
        min_length=1,
        max_length=40,
        pattern=r"^[a-z][a-z0-9 _-]*$",
        description='What a newly followed box is called, e.g. "person". Not used otherwise.',
    )


How = Literal["picked", "matched", "followed"]


class TargetReply(Model):
    request_id: str
    how: How = Field(
        description="picked: the clicked target; matched: an already followed target the box "
        "fills; followed: a new hand-drawn track."
    )
    track_id: str
    label: str
    followed: TimeRange | None = Field(
        default=None, description="For a followed box: from its first keyframe to its last."
    )
    lost_before: float | None = Field(
        default=None,
        description="Followed box: following back stopped here (lost, or the follow limit); "
        "null = it reached the clip's start.",
    )
    lost_after: float | None = Field(
        default=None,
        description="Followed box: following forward stopped here (lost, or the follow limit); "
        "null = it reached the clip's end.",
    )
    reply: str = Field(description="What happened, in plain words.")


@router.post("/{project_id}/targets")
def add_target(project_id: str, body: TargetRequest, storage: StorageDep) -> TargetReply:
    """Mask the target clicked (``point``) or boxed (``box``) on the frame at ``t``, as a hand
    edit (F-14). 400 if nothing is under a click, ``t`` is past the end, or the toolbox refuses.
    409 while the project is busy or a cut or keep waits for its go-ahead (F-44).
    """
    project = _open(storage, project_id)
    with _one_request_at_a_time(project.id):
        _refuse_while_waiting(project, "before masking a target")
        _, tracks = _tracks(storage, project)
        index = _frame_index(storage, project)
        found = resolve_target(storage, project, tracks, index, body, label=body.label)
        try:
            return _mask(
                project,
                found.tracks,
                index.end,
                found.track,
                found.how,
                body,
                lost=found.lost,
                capped=found.capped,
            )
        except Exception:
            found.take_back(project)  # the mask wasn't written: don't leave a box nothing uses
            raise


# --- Correcting a box (F-42) -----------------------------------------------------------------

CORRECTED = ".fix_"
"""Joins a track id and a correction's own suffix: a box corrected on ``trk_1`` (or on an earlier
correction of it) is saved as ``trk_1.fix_<hex>``, so the UI can keep calling it by the name of
the track it corrects. Ids stay opaque everywhere else."""


class CorrectBoxRequest(Model):
    """Where a masked target's box really is on the frame at ``t``."""

    track_id: str = Field(min_length=1, description="The masked track whose box is wrong there.")
    t: float = Field(ge=0, description="Source time of the frame the box was corrected on.")
    box: Box = Field(description="The right box there, normalized [x1, y1, x2, y2].")

    @field_validator("box")
    @classmethod
    def _box_in_frame(cls, box: Box) -> Box:
        x1, y1, x2, y2 = box
        if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
            raise ValueError("box must be normalized [x1, y1, x2, y2] with x1 < x2 and y1 < y2")
        if x2 - x1 < MIN_BOX or y2 - y1 < MIN_BOX:
            raise ValueError("box is too small; make it bigger around the target")
        return box


class CorrectBoxReply(Model):
    request_id: str
    track_id: str = Field(description="The corrected copy, which the masks follow now.")
    replaces: str = Field(description="The track it replaces, unmasked now.")
    t: float = Field(description="The frame's time the correction was stored at.")
    reply: str = Field(description="What happened, in plain words.")


@router.post("/{project_id}/masks/correct")
def correct_box(project_id: str, body: CorrectBoxRequest, storage: StorageDep) -> CorrectBoxReply:
    """Move a masked target's box to where it really is on the frame at ``t``, as a hand edit
    (F-42). The track is copied into ``tracks.user.json`` with a ``user`` keyframe there (any
    keyframe on that frame is replaced), and the hand-only ``correct_track`` moves every mask of
    the track onto the copy in one request, so undo moves them back. Every other keyframe stays:
    the box moves in a straight line from the keyframes around it to the correction, and holds
    it where the target was lost (``render/geometry.py``). The copy is masked exactly where the
    track was, so a correction never unmasks a moment (fail closed).

    400 if the track isn't followed, isn't masked at ``t``, or ``t`` is past the end; 409 while
    the project is busy or a preview waits (F-44).
    """
    project = _open(storage, project_id)
    with _one_request_at_a_time(project.id):
        _refuse_while_waiting(project, "before correcting a box")
        _, tracks = _tracks(storage, project)
        index = _frame_index(storage, project)
        if body.t > index.end:
            raise HTTPException(
                status_code=400, detail=f"{clock(body.t)} is past the end of the video"
            )
        track = next((tr for tr in tracks if tr.track_id == body.track_id), None)
        if track is None:
            raise HTTPException(status_code=400, detail="that target isn't followed any more")
        at, tolerance = _frame_time(index, body.t)
        state = project.state()
        screen = state.source_to_output  # replies read on-screen time (bug 3)
        spans = state.masks.get(track.track_id, [])
        if not any(span.contains(at) for span in spans):
            raise HTTPException(
                status_code=400, detail=f"that target isn't masked at {clock(screen(at))}"
            )
        if (gap := lost_gap_around(track, at, tolerance)) is not None:
            lost_from, lost_to = clock(screen(gap[0])), clock(screen(gap[1]))
            raise HTTPException(
                status_code=400,
                detail=(
                    f"the target was lost from {lost_from} to {lost_to}, and a box "
                    "corrected inside that stretch could unmask it elsewhere in it; draw a box "
                    "with Target instead"
                ),
            )
        corrected = corrected_track(track, at, body.box, tolerance)
        try:
            drawn = project.user_tracks()
            project.save_user_tracks([*drawn, corrected])
        except (OSError, ValidationError) as e:
            logger.exception("saving a corrected box in project %s failed", project.id)
            raise HTTPException(
                status_code=500,
                detail="couldn't save the box: the project's files can't be written",
            ) from e
        reply = f"Moved the box on the {track.label} at {clock(screen(at))}. Undo puts it back."
        try:
            request_id = _move_masks(project, [*tracks, corrected], index.end, track, corrected)
        except Exception:
            # The masks didn't move: don't leave a box nothing uses.
            Resolved(corrected, "followed", tracks, drawn_before=drawn).take_back(project)
            raise
        return CorrectBoxReply(
            request_id=request_id,
            track_id=corrected.track_id,
            replaces=track.track_id,
            t=at,
            reply=reply,
        )


def _frame_time(index: FrameIndex, t: float) -> tuple[float, float]:
    """The time of the frame shown at ``t``, and half the gap to its nearest neighbour: a
    keyframe closer than that is on the same frame."""
    i = index.frame_at(min(t, max(0.0, index.end - 1e-9)))
    at = index.time_of(i)
    gaps = [at - index.time_of(i - 1)] if i > 0 else []
    gaps.append((index.time_of(i + 1) if i + 1 < len(index) else index.end) - at)
    return at, min(gaps) / 2


def lost_gap_around(track: Track, t: float, tolerance: float = 0.0) -> tuple[float, float] | None:
    """The detector gap ``t`` falls in, if it is longer than ``MAX_GAP_SECONDS``.

    Across such a gap the renderer masks the whole area between the two keyframes (the target
    was lost); a correction inside it would split the gap into short ones drawn as straight
    lines, unmasking area on frames nobody corrected (#109 review). So it's refused."""
    before = [k.t for k in track.keyframes if k.t < t - tolerance]
    after = [k.t for k in track.keyframes if k.t > t + tolerance]
    if before and after and after[0] - before[-1] > MAX_GAP_SECONDS:
        return before[-1], after[0]
    return None


def corrected_track(track: Track, t: float, box: Box, tolerance: float = 0.0) -> Track:
    """A copy of ``track``, hand-drawn, with a ``user`` keyframe at ``t`` (conf 1: a person said
    the target is there). A keyframe within ``tolerance`` of ``t`` is on the same frame, so the
    correction replaces it; every other keyframe stays as it was."""
    base = track.track_id.split(CORRECTED, 1)[0]
    kept = [k for k in track.keyframes if abs(k.t - t) > tolerance]
    fixed = Keyframe(t=t, box=box, conf=1.0, state="user")
    return Track(
        track_id=f"{base}{CORRECTED}{uuid4().hex[:12]}",
        label=track.label,
        source="user",
        identity=track.identity,
        keyframes=sorted([*kept, fixed], key=lambda k: k.t),
    )


def _move_masks(
    project: Project, tracks: list[Track], duration: float, track: Track, corrected: Track
) -> str:
    call = ToolCall(
        step_id="s1",
        tool="correct_track",
        args={"track_id": track.track_id, "corrected": corrected.track_id},
    )
    request_id = new_id("r")
    try:
        done = execute_plan(
            Plan(calls=(call,)),
            project,
            request_id=request_id,
            source="user",
            duration=duration,
            tracks=tracks,
            registry=UI_TOOLS,
        )
    except (OSError, ValueError) as e:  # an unreadable timeline, or a write that failed
        logger.exception("correcting a box in project %s failed", project.id)
        raise HTTPException(
            status_code=500,
            detail="couldn't apply this: the project's files can't be read or written.",
        ) from e
    if not done.ok:
        reason = (done.error or "the edit was refused").removeprefix("correct_track: ")
        raise HTTPException(status_code=400, detail=reason)
    return request_id


# --- Finding the target ---------------------------------------------------------------------


@dataclass(frozen=True)
class Resolved:
    """What a click or drawn box points at (F-14, F-66)."""

    track: Track
    how: How
    tracks: list[Track]
    """Every track, a newly followed box included."""
    lost: tuple[float | None, float | None] = (None, None)
    capped: tuple[bool, bool] = (False, False)
    drawn_before: list[Track] | None = None
    """For a ``followed`` box: the hand-drawn tracks before it was saved, to take it back."""

    def take_back(self, project: Project) -> None:
        """Remove a box followed for this request, when nothing ended up using it. A box a mask
        in effect uses is kept, even if the request failed after writing it: a mask on a track
        that's gone covers the whole frame (dry run 3, bug 1). Kept too if that can't be read."""
        if self.drawn_before is None:
            return
        try:
            masked = project.state().masks.get(self.track.track_id)
        except (OSError, ValueError):
            logger.exception("reading the timeline of project %s failed", project.id)
            return
        if masked:
            logger.warning("kept drawn track %s: a mask uses it", self.track.track_id)
            return
        try:
            project.save_user_tracks(self.drawn_before)
        except OSError:
            logger.exception("taking back a drawn track in project %s failed", project.id)


def resolve_target(
    storage: Storage,
    project: Project,
    tracks: list[Track],
    index: FrameIndex,
    where: PointedAt,
    label: str = "object",
) -> Resolved:
    """The track a click picks, the one a drawn box matches, or a new box followed through the
    clip and saved as a hand-drawn track. Masks nothing. 400 if nothing is under a click or
    ``t`` is past the end; 500 if the video can't be read or the box can't be saved."""
    if where.t > index.end:
        raise HTTPException(
            status_code=400, detail=f"{clock(where.t)} is past the end of the video"
        )
    # A box corrected by hand (F-42) leaves the track and its copy, both called "face 1" in the
    # UI: only the one carrying the masks can be clicked or matched, as only it is outlined.
    masked = {track_id for track_id, spans in project.state().masks.items() if spans}
    pickable = current_tracks(tracks, masked)
    if where.point is not None:
        track = _under(pickable, where.t, where.point)
        if track is None:
            raise HTTPException(
                status_code=400,
                detail="nothing is followed there; drag a box around the target instead",
            )
        return Resolved(track=track, how="picked", tracks=tracks)
    assert where.box is not None
    track = _matching(pickable, where.t, where.box)
    if track is not None:
        return Resolved(track=track, how="matched", tracks=tracks)
    return _follow(storage, project, tracks, index, where, label)


def current_tracks(tracks: list[Track], masked: set[str]) -> list[Track]:
    """``tracks`` with one track per correction family (a track and the copies a corrected box
    made of it, F-42): the newest that carries a mask, else the newest. Every other track stays.
    Mirrors ``currentTracks`` in frontend/src/components/targets.ts."""
    family: dict[str, list[Track]] = {}
    for track in tracks:
        family.setdefault(track.track_id.split(CORRECTED, 1)[0], []).append(track)
    keep: set[str] = set()
    for members in family.values():
        carrying = [tr for tr in members if tr.track_id in masked]
        keep.add((carrying or members)[-1].track_id)
    return [tr for tr in tracks if tr.track_id in keep]


def _seen_at(tracks: list[Track], t: float) -> list[tuple[Track, Box]]:
    """Every track with a box near ``t`` (not held long past its keyframes), and that box."""
    seen = []
    for track in tracks:
        placed = TrackPath(track).at(t)
        if not placed.lost:
            seen.append((track, placed.box))
    return seen


def _under(tracks: list[Track], t: float, point: tuple[float, float]) -> Track | None:
    x, y = point
    hits = [(tr, b) for tr, b in _seen_at(tracks, t) if b[0] <= x <= b[2] and b[1] <= y <= b[3]]
    if not hits:
        return None
    # The smallest box: in a crowd, a face sits inside a bigger person box.
    return min(hits, key=lambda hit: (hit[1][2] - hit[1][0]) * (hit[1][3] - hit[1][1]))[0]


def _matching(tracks: list[Track], t: float, box: Box) -> Track | None:
    best = max(((iou(box, b), tr) for tr, b in _seen_at(tracks, t)), default=None, key=_first)
    return best[1] if best is not None and best[0] >= MATCH_IOU else None


def _first(pair: tuple[float, Track]) -> float:
    return pair[0]


def _follow(
    storage: Storage,
    project: Project,
    tracks: list[Track],
    index: FrameIndex,
    where: PointedAt,
    label: str,
) -> Resolved:
    assert where.box is not None
    try:
        followed = follow_box(
            storage.video_path(_video(storage, project)),
            where.t,
            where.box,
            track_id=new_id("usr"),
            label=label,
            settings=_FOLLOW,
            index=index,
        )
    except ValidationError as e:  # a ValueError too: caught first, it isn't about the video
        logger.exception("following a box in project %s made a bad track", project.id)
        raise HTTPException(
            status_code=500, detail="couldn't follow this box: the follower made a bad track"
        ) from e
    except (VideoError, OSError, ValueError) as e:
        logger.exception("following a box in project %s failed", project.id)
        raise HTTPException(status_code=500, detail="couldn't read this project's video") from e
    if len(followed.track.keyframes) < 2:
        # Dry run 3, bug 1: lost on the very frame it was drawn (a flat background). Nothing is
        # saved or masked; the user is told, so it isn't quietly left unmasked either.
        raise HTTPException(
            status_code=400,
            detail=(
                "I lost your box straight away, so I couldn't follow it; draw the box around "
                "something with more texture"
            ),
        )
    try:
        drawn = project.user_tracks()
        project.save_user_tracks([*drawn, followed.track])
    except (OSError, ValidationError) as e:
        logger.exception("saving a drawn track in project %s failed", project.id)
        raise HTTPException(
            status_code=500, detail="couldn't save the box: the project's files can't be written"
        ) from e
    return Resolved(
        track=followed.track,
        how="followed",
        tracks=[*tracks, followed.track],
        lost=(followed.lost_before, followed.lost_after),
        capped=(followed.capped_before, followed.capped_after),
        drawn_before=drawn,
    )


# --- Masking it -----------------------------------------------------------------------------


def _mask(
    project: Project,
    tracks: list[Track],
    duration: float,
    track: Track,
    how: How,
    body: TargetRequest,
    lost: tuple[float | None, float | None] = (None, None),
    capped: tuple[bool, bool] = (False, False),
) -> TargetReply:
    args: dict[str, object] = {"targets": [track.track_id], "effect": {"type": body.effect}}
    # A hand-drawn track (source "user") is masked over the whole clip however it's reached:
    # picking or matching an earlier drawn box after an undo mustn't shrink its mask to the
    # stretches the follower saw (privacy fails closed).
    if how != "followed" and track.source != "user":
        args["while_tracked"] = True
    call = ToolCall(step_id="s1", tool="mask_targets", args=args)
    request_id = new_id("r")
    # The reply is built before the mask is written: once it is, nothing may fail, or the route
    # would take the drawn track back from under a written mask (dry run 3, bug 1).
    first, last = track.keyframes[0].t, track.keyframes[-1].t
    reply = TargetReply(
        request_id=request_id,
        how=how,
        track_id=track.track_id,
        label=track.label,
        followed=TimeRange(start=first, end=last) if how == "followed" and last > first else None,
        lost_before=lost[0],
        lost_after=lost[1],
        reply=_say(how, track, body.effect, lost, capped, on_screen(project)),
    )
    try:
        done = execute_plan(
            Plan(calls=(call,)),
            project,
            request_id=request_id,
            source="user",
            duration=duration,
            tracks=tracks,
            registry=UI_TOOLS,
        )
    except (OSError, ValueError) as e:  # an unreadable timeline, or a write that failed
        logger.exception("masking a target in project %s failed", project.id)
        raise HTTPException(
            status_code=500,
            detail="couldn't apply this: the project's files can't be read or written.",
        ) from e
    if not done.ok:
        reason = (done.error or "the edit was refused").removeprefix("add_mask: ")
        reason = reason.removeprefix("mask_targets: ")
        raise HTTPException(status_code=400, detail=reason)
    return reply


ToScreen = Callable[[float], float]
"""Source time to on-screen (output) time, for replies: the user reads times with earlier cuts
gone, as chat replies and the ruler say them (bug 3, dry runs 2 and 4). The reply's fields stay
in source time, like every time in the contract."""


def on_screen(project: Project) -> ToScreen:
    """``project``'s source-to-output time; the identity if its timeline can't be read (the
    edit has been written by then, so a reply in source time beats a 500)."""
    try:
        return project.state().source_to_output
    except (OSError, ValueError):
        logger.exception("reading the timeline of project %s for a reply failed", project.id)
        return lambda t: t


def _say(
    how: How,
    track: Track,
    effect: str,
    lost: tuple[float | None, float | None],
    capped: tuple[bool, bool] = (False, False),
    to_screen: ToScreen = lambda t: t,
) -> str:
    done = _EFFECT_WORDS.get(effect, "Masked")
    article = "with a black box " if effect == "box" else ""
    if how == "picked":
        return f"{done} the {track.label} you clicked {article}while it's on screen."
    if how == "matched":
        return f"{done} the {track.label} in your box {article}while it's on screen."
    first, last = (to_screen(track.keyframes[i].t) for i in (0, -1))
    text = f"{done} your box {article}and followed it from {clock(first)} to {clock(last)}."
    return text + _where_it_stopped(lost, capped, to_screen)


def follow_note(found: Resolved, to_screen: ToScreen = lambda t: t) -> str:
    """For a chat reply (F-66): where a box followed for the request was seen, and where the
    follower stopped, in on-screen time. Empty unless the box was followed just now."""
    if found.how != "followed":
        return ""
    first, last = (to_screen(found.track.keyframes[i].t) for i in (0, -1))
    text = f" I followed your box from {clock(first)} to {clock(last)}."
    return text + _where_it_stopped(found.lost, found.capped, to_screen)


def _where_it_stopped(
    lost: tuple[float | None, float | None],
    capped: tuple[bool, bool],
    to_screen: ToScreen = lambda t: t,
) -> str:
    text = ""
    sides = (("before", lost[0], capped[0]), ("after", lost[1], capped[1]))
    seen = [(side, to_screen(at), limit) for side, at, limit in sides if at is not None]
    limited = [f"{side} {clock(at)}" for side, at, limit in seen if limit]
    gone = [f"{side} {clock(at)}" for side, at, limit in seen if not limit]
    stops = []
    if limited:
        stops.append(f"stopped following it {' and '.join(limited)}")
    if gone:
        stops.append(f"lost it {' and '.join(gone)}")
    if stops:
        text += f" I {' and '.join(stops)}, so the mask stays where it was last seen there."
        if any(capped):
            text += f" I follow a box at most {clock(_FOLLOW.max_seconds)} each way."
        text += " Check those stretches in the review queue, or draw a box there too."
    return text
