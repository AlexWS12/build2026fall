"""Every tool, by name. **Shared file:** tool names and arguments are what the planner, the API
and the UI call, so post in the team chat before changing them (HANDOFF.md, "Shared files")."""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from pydantic import ValidationError

from vibe.toolbox import silence, tools
from vibe.toolbox.context import ToolContext
from vibe.toolbox.spec import ToolError, ToolSpec, describe_errors

_TOOLS = (
    ToolSpec(
        name="find_objects",
        kind="query",
        description="Find every track with a detector label. Stub: filters the given tracks.",
        args=tools.FindObjectsArgs,
        result=tools.FindObjectsResult,
        returns="track_ids",
        run=tools.find_objects,
    ),
    ToolSpec(
        name="find_by_description",
        kind="query",
        description="Among the tracks with a label, find the ones matching a description "
        "('in red', 'in grey with a bag'), or all but those. Unsure tracks are included, so "
        "they get masked, unless the user asked for sure matches only.",
        args=tools.FindByDescriptionArgs,
        result=tools.FindByDescriptionResult,
        returns="track_ids",
        run=tools.find_by_description,
    ),
    ToolSpec(
        name="tracks_not_matching_identity",
        kind="query",
        description="Every track with the labels (default person and face) except the ones "
        "that surely are the enrolled person ('id_me' is 'me'), checked against the face they "
        "enrolled on this machine: for 'blur everyone except me' or 'only I am visible'. "
        "Unsure tracks are included, so they get masked. Refused if nobody is enrolled.",
        args=tools.TracksNotMatchingIdentityArgs,
        result=tools.TracksNotMatchingIdentityResult,
        returns="track_ids",
        run=tools.tracks_not_matching_identity,
    ),
    ToolSpec(
        name="resolve_time",
        kind="query",
        description="Turn a phrase like 'first half' into a time range, using the duration.",
        args=tools.ResolveTimeArgs,
        result=tools.ResolveTimeResult,
        returns="time_range",
        run=tools.resolve_time,
    ),
    ToolSpec(
        name="find_speech",
        kind="query",
        description="Find when a word or phrase is said, from the video's transcript (F-31).",
        args=tools.FindSpeechArgs,
        result=tools.FindSpeechResult,
        returns="time_range",
        run=tools.find_speech,
    ),
    ToolSpec(
        name="find_topic",
        kind="query",
        description=(
            "Find every stretch where a topic is talked about ('the weather'), from the video's "
            "transcript, or only the Nth one. Returns time ranges to chain into cut_ranges or "
            "mute_ranges. Refused if there's no transcript, nothing is about the topic, or the "
            "judge is unsure about a part."
        ),
        args=tools.FindTopicArgs,
        result=tools.FindTopicResult,
        returns="time_ranges",
        run=tools.find_topic,
        ref_args={"time_range": "time_range"},
    ),
    ToolSpec(
        name="find_on_screen",
        kind="query",
        description=(
            "Find when a detector label is on screen, from the video's analysis: a COCO object "
            "such as 'dog' or 'car', or 'face' or 'license_plate', optionally only the ones "
            "matching a description ('person' 'in red'; sure matches only). Returns time ranges, "
            "padded "
            "and merged, to chain into cut_ranges. Refused if the video wasn't analysed or nothing "
            "with that label was detected; boxes drawn by hand don't count."
        ),
        args=tools.FindOnScreenArgs,
        result=tools.FindOnScreenResult,
        returns="time_ranges",
        run=tools.find_on_screen,
    ),
    ToolSpec(
        name="find_silences",
        kind="query",
        description=(
            "Find every pause where nobody is heard ('the silences', 'the dead air'), from the "
            "video's sound, at least min_seconds long (default 1). Returns time ranges, with a "
            "little quiet kept beside the words, to chain into cut_ranges. Refused if the video "
            "has no sound, the sound never drops, or what's left is all silence."
        ),
        args=silence.FindSilencesArgs,
        result=silence.FindSilencesResult,
        returns="time_ranges",
        run=silence.find_silences,
        ref_args={"time_range": "time_range"},
    ),
    ToolSpec(
        name="add_mask",
        kind="edit",
        description="Hide tracks with an effect (blur, pixelate, box) over a time range, or "
        "each one only while it is tracked. The effect remove erases them instead: the export "
        "fills their place with the background (still camera; covered where it can't).",
        args=tools.AddMaskArgs,
        result=tools.EditResult,
        returns="none",
        run=tools.add_mask,
        ref_args={"targets": "track_ids", "time_range": "time_range"},
        ref_required=frozenset({"targets"}),
    ),
    ToolSpec(
        name="cut_range",
        kind="edit",
        description="Remove a time range from the output.",
        args=tools.CutRangeArgs,
        result=tools.EditResult,
        returns="none",
        run=tools.cut_range,
        ref_args={"time_range": "time_range"},
    ),
    ToolSpec(
        name="cut_ranges",
        kind="edit",
        description=(
            "Remove several time ranges from the output in one edit, e.g. every part where a "
            "dog is on screen (ranges from find_on_screen) or a topic is talked about (from "
            "find_topic). Undo takes them all back together. Refused if together they would "
            "remove the whole video."
        ),
        args=tools.CutRangesArgs,
        result=tools.EditResult,
        returns="none",
        run=tools.cut_ranges,
        ref_args={"time_ranges": "time_ranges"},
    ),
    ToolSpec(
        name="keep_range",
        kind="edit",
        description=(
            "Keep only a time range: cut everything before and after it. Times are source time, "
            "and earlier cuts stay cut. Needs the video duration; refuses a range past the end "
            "or the whole video."
        ),
        args=tools.KeepRangeArgs,
        result=tools.EditResult,
        returns="none",
        run=tools.keep_range,
        ref_args={"time_range": "time_range"},
    ),
    ToolSpec(
        name="mute",
        kind="edit",
        description="Silence all audio, or one speaker, over a time range.",
        args=tools.MuteArgs,
        result=tools.EditResult,
        returns="none",
        run=tools.mute,
        ref_args={"time_range": "time_range"},
    ),
    ToolSpec(
        name="mute_ranges",
        kind="edit",
        description=(
            "Silence all audio, or one speaker, over several time ranges in one edit, e.g. every "
            "part where a topic is talked about (ranges from find_topic). Undo takes them all "
            "back together."
        ),
        args=tools.MuteRangesArgs,
        result=tools.EditResult,
        returns="none",
        run=tools.mute_ranges,
        ref_args={"time_ranges": "time_ranges"},
    ),
    ToolSpec(
        name="unmute",
        kind="edit",
        description="Bring back the sound a mute silenced, over a time range.",
        args=tools.UnmuteArgs,
        result=tools.UnmuteResult,
        returns="none",
        run=tools.unmute,
        ref_args={"time_range": "time_range"},
    ),
    ToolSpec(
        name="denoise",
        kind="edit",
        description="Reduce background noise (hiss, hum, fans) over a time range.",
        args=tools.DenoiseArgs,
        result=tools.EditResult,
        returns="none",
        run=tools.denoise,
        ref_args={"time_range": "time_range"},
    ),
    ToolSpec(
        name="isolate_voice",
        kind="edit",
        description=(
            "Keep the voices and turn down every other sound (taps, clicks, typing, fans, "
            "background noise) over a time range. Voices in the background stay."
        ),
        args=tools.IsolateVoiceArgs,
        result=tools.EditResult,
        returns="none",
        run=tools.isolate_voice,
        ref_args={"time_range": "time_range"},
    ),
    ToolSpec(
        name="add_rule",
        kind="edit",
        description=(
            "A standing rule (F-51): mask every track with a detector label on every frame, "
            "from now on ('always blur every face'). Nobody is excepted yet (that needs identity "
            "enrollment, F-52). Refused if the video wasn't analysed or nothing with that label "
            "was detected."
        ),
        args=tools.AddRuleArgs,
        result=tools.EditResult,
        returns="none",
        run=tools.add_rule,
        ref_args={"time_range": "time_range"},
    ),
    ToolSpec(
        name="remove_rule",
        kind="edit",
        description="Remove every standing rule for a detector label ('stop blurring faces').",
        args=tools.RemoveRuleArgs,
        result=tools.RemoveRuleResult,
        returns="none",
        run=tools.remove_rule,
    ),
    ToolSpec(
        name="change_background",
        kind="edit",
        description=(
            "Change the background, everything except the people, over a time range (F-63): "
            "blur it ('blur the background'), or replace it with one colour ('black out the "
            "background' is #000000, 'make the background green' #00b140). The people stay as "
            "they are. Refused if the video wasn't analysed or no person was detected."
        ),
        args=tools.ChangeBackgroundArgs,
        result=tools.EditResult,
        returns="none",
        run=tools.change_background,
        ref_args={"time_range": "time_range"},
    ),
    ToolSpec(
        name="restore_background",
        kind="edit",
        description=(
            "Bring the original background back over a time range ('unblur the background', "
            "'remove the background colour'). Refused where the background isn't changed."
        ),
        args=tools.RestoreBackgroundArgs,
        result=tools.EditResult,
        returns="none",
        run=tools.restore_background,
        ref_args={"time_range": "time_range"},
    ),
    ToolSpec(
        name="move_clip",
        kind="edit",
        description=(
            "In a project made of several clips (F-62), move one clip to another place in the "
            "order ('move clip 2 to the start', 'put the last clip first'); every edit on it "
            "moves with it. Clips are counted from 1 as the user sees them, -1 is the last, and "
            "every call of a plan counts them as they were before the plan, so 'swap clips 1 "
            "and 3' is move_clip(clip 3, index 1) then move_clip(clip 1, index 3). Refused for a "
            "project that is one video or a clip it doesn't have. A plan that changes clips "
            "does nothing else."
        ),
        args=tools.MoveClipArgs,
        result=tools.MoveClipResult,
        returns="none",
        run=tools.move_clip,
    ),
    ToolSpec(
        name="remove_clip",
        kind="edit",
        description=(
            "In a project made of several clips (F-62), take one clip out ('delete clip 3'), "
            "with every edit on it; it's previewed before it's applied. Counted like move_clip. "
            "A project keeps one clip. Adding a clip needs its file, so no tool adds one: the "
            "user adds it in the Clips lane."
        ),
        args=tools.RemoveClipArgs,
        result=tools.ClipResult,
        returns="none",
        run=tools.remove_clip,
    ),
    ToolSpec(
        name="undo",
        kind="edit",
        description=(
            "Undo the latest request still in effect: every op it wrote, together. With a "
            "count, the latest N requests, newest first, or 'all' of them. Refused if fewer "
            "than N are in effect."
        ),
        args=tools.UndoArgs,
        result=tools.UndoResult,
        returns="none",
        run=tools.undo,
    ),
    ToolSpec(
        name="redo",
        kind="edit",
        description=(
            "Bring back the most recently undone request. With a count, the N most recently "
            "undone, or 'all' of them. A new edit clears redo."
        ),
        args=tools.RedoArgs,
        result=tools.RedoResult,
        returns="none",
        run=tools.redo,
    ),
)

TOOLS: Mapping[str, ToolSpec] = MappingProxyType({t.name: t for t in _TOOLS})

_HAND_TOOLS = (
    ToolSpec(
        name="confirm_mask",
        kind="edit",
        description=(
            "Mark masked stretches as checked by a person, taking them off the review queue. "
            "Hand edits only: it takes literal track ids, so the planner never gets it."
        ),
        args=tools.ConfirmMaskArgs,
        result=tools.EditResult,
        returns="none",
        run=tools.confirm_mask,
    ),
    ToolSpec(
        name="remove_mask",
        kind="edit",
        description=(
            "Stop masking targets a person picked (the whole clip unless a range is given). "
            "Hand edits only: it takes literal track ids, so the planner never gets it."
        ),
        args=tools.RemoveMaskArgs,
        result=tools.EditResult,
        returns="none",
        run=tools.remove_mask,
    ),
    ToolSpec(
        name="mask_targets",
        kind="edit",
        description=(
            "Hide targets a person clicked or drew a box around (F-14), like add_mask. "
            "Hand edits only: it takes literal track ids, so the planner never gets it."
        ),
        args=tools.AddMaskArgs,
        result=tools.EditResult,
        returns="none",
        run=tools.add_mask,
    ),
    ToolSpec(
        name="set_mask_effect",
        kind="edit",
        description=(
            "Change the effect (blur, pixelate, box, remove) of masks a person picked (F-42); "
            "each "
            "mask keeps its padding. Hand edits only: it takes literal track ids."
        ),
        args=tools.SetMaskEffectArgs,
        result=tools.EditResult,
        returns="none",
        run=tools.set_mask_effect,
    ),
    ToolSpec(
        name="correct_track",
        kind="edit",
        description=(
            "Move every mask of a track onto its corrected copy, a hand-drawn track with a box "
            "a person fixed (F-42): same stretches, same effects. Hand edits only."
        ),
        args=tools.CorrectTrackArgs,
        result=tools.EditResult,
        returns="none",
        run=tools.correct_track,
    ),
)

HAND_TOOLS: Mapping[str, ToolSpec] = MappingProxyType({t.name: t for t in _HAND_TOOLS})
"""Tools only the UI calls: the agent's planner and LLM stay on ``TOOLS`` and never see these."""

UI_TOOLS: Mapping[str, ToolSpec] = MappingProxyType({**TOOLS, **HAND_TOOLS})
"""Everything a hand edit can call: ``TOOLS`` plus ``HAND_TOOLS``."""

_SELECTION_TOOLS = (
    ToolSpec(
        name="selected_targets",
        kind="query",
        description=(
            "The targets the user pointed at with this request (clicked, or drew a box around). "
            "Use it for 'this', 'that', 'him', 'her', 'them' or 'it' when they mean something "
            "on screen."
        ),
        args=tools.SelectedTargetsArgs,
        result=tools.SelectedTargetsResult,
        returns="track_ids",
        run=tools.selected_targets,
    ),
)

SELECTION_TOOLS: Mapping[str, ToolSpec] = MappingProxyType({t.name: t for t in _SELECTION_TOOLS})
"""Tools only offered for a request that carries a selection (F-66), so a planner without one
can't plan "blur this" and asks instead."""


def with_selection(registry: Mapping[str, ToolSpec]) -> Mapping[str, ToolSpec]:
    """``registry`` plus ``SELECTION_TOOLS``, for a request where the user pointed at something."""
    return MappingProxyType({**registry, **SELECTION_TOOLS})


def call_tool(
    name: str,
    args: Mapping[str, Any],
    ctx: ToolContext,
    registry: Mapping[str, ToolSpec] = TOOLS,
) -> Any:
    """Validate ``args`` against the tool's model and run it. Returns the tool's result model.

    Raises ``ToolError`` for an unknown tool, bad arguments, or an edit the timeline refuses.
    """
    spec = registry.get(name)
    if spec is None:
        raise ToolError(f"unknown tool {name!r}; known: {', '.join(registry)}")
    try:
        parsed = spec.args.model_validate(args)
    except ValidationError as exc:
        raise ToolError(f"{name}: bad arguments: {describe_errors(exc)}") from None
    try:
        result = spec.run(parsed, ctx)
    except ValidationError as exc:  # a tool built an invalid model: still this call's error
        raise ToolError(f"{name}: {describe_errors(exc)}") from None
    if not isinstance(result, spec.result):  # a bug in the tool, not in the call
        raise TypeError(f"{name} returned {type(result).__name__}, not {spec.result.__name__}")
    return result
