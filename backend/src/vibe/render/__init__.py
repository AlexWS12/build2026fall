"""Renderer: export path and per-frame path (F-04). The only code that writes video.

``FrameRenderer`` / ``render_frame`` apply a timeline's masks to one frame (preview, live),
by box, or by the target's shape where a segmentation mask fits (F-15, ``shape``).
``render_audio`` silences the mutes and removes the cuts from a clip's samples.
``resolve_speaker_mutes`` turns speaker mutes into time spans from the video's diarization (F-32).
``export`` renders a whole clip into an MP4.
``audit_masks`` says how far to trust each mask's box, with or without a render.
``review_queue`` lists the stretches of it a person should check (F-41).
``make_cues`` cuts a transcript into caption cues, ``to_srt`` / ``to_vtt`` write them (F-61).
``build_plates`` works out the background a removed target's place is filled with (F-16).
``CaptionBurner`` draws those cues onto frames (``export(..., captions=cues)`` burns them in).
"""

from vibe.render.audio import (
    SpeakerMutes,
    apply_audio_edits,
    check_audio,
    render_audio,
    resolve_speaker_mutes,
)
from vibe.render.burn import CaptionBurner
from vibe.render.captions import CaptionLimits, Cue, cue_at, make_cues, to_srt, to_vtt
from vibe.render.errors import LookFailed, NothingToRender, RenderError, UnsupportedEdit
from vibe.render.export import Look, RenderResult, export, with_look
from vibe.render.frame import (
    FrameRenderer,
    RenderIssue,
    ShapeUse,
    check_rule_coverage,
    check_video,
    render_frame,
)
from vibe.render.mask_report import MaskAudit, audit_masks
from vibe.render.remove import Plates, build_plates
from vibe.render.review import ReviewItem, ReviewQueue, review_queue
from vibe.render.shape import MaskLookup

__all__ = [
    "CaptionBurner",
    "CaptionLimits",
    "Cue",
    "FrameRenderer",
    "Look",
    "LookFailed",
    "NothingToRender",
    "MaskAudit",
    "Plates",
    "MaskLookup",
    "RenderError",
    "RenderIssue",
    "RenderResult",
    "SpeakerMutes",
    "ReviewItem",
    "ReviewQueue",
    "ShapeUse",
    "UnsupportedEdit",
    "apply_audio_edits",
    "audit_masks",
    "build_plates",
    "check_audio",
    "check_rule_coverage",
    "check_video",
    "cue_at",
    "export",
    "make_cues",
    "render_audio",
    "render_frame",
    "resolve_speaker_mutes",
    "review_queue",
    "to_srt",
    "to_vtt",
    "with_look",
]
