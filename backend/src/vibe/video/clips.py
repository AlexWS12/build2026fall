"""A multi-clip project's video in its current clip order (F-62 phase 2, D-032).

The timeline says which clips play in which order (``TimelineState.clips``). Everything that
reads pixels or sound (the player, the renderer, export, the describer) reads the video joined in
that order: ``project_video``. Joining is slow, so each order is joined once and remembered in
the project's ``joins.json``; going back to an order (an undo) finds it there.

Each clip is also kept as a **segment**: the clip alone at the project's frame size and rate,
exactly as it plays inside any join. Analysis runs on segments, so a clip's tracks, boxes and
times stay the same whatever order it's in, and a join is its segments one after another.

The project's canvas (frame size and rate) is the first joined video's, from the clip it was
made with first, and it never changes, so a clip lasts the same in every order.
"""

import tempfile
from collections.abc import Sequence
from pathlib import Path

from vibe.contract import TimelineState
from vibe.storage import Project, Storage, VideoRef
from vibe.video.join import Canvas, join_clips, render_clip


def canvas(storage: Storage, project: Project) -> Canvas:
    """The frame size and rate every clip of the project is fitted to."""
    return Canvas.of(storage.video_path(project.info.video))


def segment(storage: Storage, project: Project, clip_id: str) -> tuple[Project, VideoRef]:
    """The clip's segment, made and recorded now if it wasn't yet: ``(project, segment)``.

    Returns the project again because recording a segment rewrites ``project.json``.
    """
    clip = project.info.clip(clip_id)
    if clip.segment is not None and storage.video_path(clip.segment).is_file():
        return project, clip.segment
    with tempfile.TemporaryDirectory(prefix="vibe-segment-") as tmp:
        out = Path(tmp) / f"{clip.clip_id}.mp4"
        render_clip(storage.video_path(clip.video), out, canvas(storage, project))
        ref = storage.add_video(out).model_copy(update={"original_name": clip.video.original_name})
    project = storage.set_segment(project, clip.clip_id, ref)
    return project, ref


def segments(
    storage: Storage, project: Project, clip_ids: Sequence[str]
) -> tuple[Project, list[VideoRef]]:
    refs = []
    for clip_id in clip_ids:
        project, ref = segment(storage, project, clip_id)
        refs.append(ref)
    return project, refs


def current_order(project: Project, state: TimelineState | None = None) -> list[str]:
    """Clip ids in play order now; empty for a project that is one video."""
    state = state if state is not None else project.state()
    return [c.clip_id for c in state.clips]


def made_order(project: Project) -> list[str]:
    return [c.clip_id for c in project.info.clips]


def project_video(
    storage: Storage, project: Project, state: TimelineState | None = None
) -> VideoRef:
    """The video to play, render and export: the clips joined in their current order.

    A project that is one video, or whose clips are still in the order it was made with, plays
    ``info.video`` as before. Another order is joined from segments the first time it's asked
    for, which takes a while.
    """
    order = current_order(project, state)
    if not order or order == made_order(project):
        return project.info.video
    known = project.joined_video(order)
    if known is not None and storage.video_path(known).is_file():
        return known
    project, refs = segments(storage, project, order)
    with tempfile.TemporaryDirectory(prefix="vibe-join-") as tmp:
        out = Path(tmp) / "joined.mp4"
        paths = [storage.video_path(r) for r in refs]
        if len(paths) == 1:
            out = paths[0]  # one clip left: its segment is the whole video
        else:
            join_clips(paths, out, canvas(storage, project))
        ref = storage.add_video(out).model_copy(update={"original_name": "joined.mp4"})
    project.remember_join(order, ref)
    return ref
