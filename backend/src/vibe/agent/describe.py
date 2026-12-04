"""What a request did, in plain words, for the chat (docs/ARCHITECTURE.md, "Human in the loop").

Deterministic and built only from the steps that ran: one sentence per edit, with the numbers
the tools returned, so a reply never claims an edit that isn't in the timeline.
"""

import re
from collections.abc import Sequence
from typing import Any

from vibe.agent.execute import Execution, StepReport
from vibe.agent.identity import IDENTITY_TOOL
from vibe.agent.plan import Plan, as_ref
from vibe.agent.speakers import KeepSpeakerPlan, keep_speaker_reply
from vibe.contract import AddMask, Op
from vibe.toolbox import UI_TOOLS
from vibe.toolbox.generated import GENERATED_TOOLS
from vibe.toolbox.tools import BACKGROUND_COLORS

_NOUNS = {
    "face": ("face", "faces"),
    "person": ("person", "people"),
    "license_plate": ("license plate", "license plates"),
}
_MASKED = {"blur": "Blurred", "pixelate": "Pixelated", "box": "Covered", "remove": "Removed"}
REMOVED_NOTE = (
    " The export fills where they were with the background (a still camera works best: where "
    "it can't, they're covered instead and the export says so); the player only marks the spot."
)
"""After a removal (F-16): what the user will see where, since the player can't fill it."""
_RULED = {"blur": "blurred", "pixelate": "pixelated", "box": "covered with a black box"}


def clock(seconds: float) -> str:
    """Seconds as M:SS, with tenths only when there are some: 5 -> "0:05", 83.5 -> "1:23.5"."""
    whole, tenth = divmod(round(seconds * 10), 10)
    minutes, secs = divmod(whole, 60)
    text = f"{minutes}:{secs:02d}"
    return f"{text}.{tenth}" if tenth else text


def _when(time_range: dict[str, Any] | None) -> str:
    """A resolved ``time_range`` argument: "0:10–0:20", "0:30 to the end", "the whole video"."""
    if time_range is None:
        return "the whole video"
    start, end = time_range["start"], time_range.get("end")
    if end is None:
        return "the whole video" if start <= 0 else f"{clock(start)} to the end"
    return f"{clock(start)}–{clock(end)}"


def _counted(label: str | None, count: int) -> str:
    """ "2 faces", "1 person"; a label with no plain name stays as the detector wrote it."""
    if label is None:
        return f"{count} {'target' if count == 1 else 'targets'}"
    one, many = _NOUNS.get(label, (f"{label!r} track", f"{label!r} tracks"))
    return f"{count} {one if count == 1 else many}"


_FINDERS = ("find_objects", "find_by_description", IDENTITY_TOOL)


def _found(plan: Plan, step: StepReport, steps: dict[str, StepReport]) -> StepReport | None:
    """The step a mask's targets came from, if it was a finder."""
    call = next(c for c in plan.calls if c.step_id == step.step_id)
    found = steps.get(as_ref(call.args.get("targets")) or "")
    return found if found is not None and found.tool in _FINDERS else None


def _label(plan: Plan, step: StepReport, steps: dict[str, StepReport]) -> str | None:
    """The label a mask's targets were found by ("face", "person"), if a finder found them."""
    found = _found(plan, step, steps)
    if found is not None and found.tool == IDENTITY_TOOL:  # "people" for people and faces
        labels = found.args.get("labels") or ["person"]
        return "person" if "person" in labels else labels[0]
    return found.args.get("label") if found is not None else None


def _tally(by_label: dict[str, int]) -> str:
    """ "2 people and 3 faces", people first; "nobody" for none."""
    order = sorted(by_label, key=lambda label: (label != "person", label != "face", label))
    parts = [_counted(label, by_label[label]) for label in order if by_label[label]]
    if not parts:
        return "nobody"
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


def _everyone_but_you(step: StepReport, found: StepReport) -> str:
    """ "Blurred everyone but you: 2 people and 3 faces (the whole video). Kept 1 person and 1
    face visible: I'm sure that's you. 1 of them I couldn't tell for sure, so it's hidden to be
    safe." (F-52)"""
    args, result = step.args, found.result or {}
    effect = args["effect"]["type"]
    tail = " with a black box" if effect == "box" else ""
    masked = _tally(dict(result.get("masked_by_label") or {}))
    kept = dict(result.get("kept_by_label") or {})
    if sum(kept.values()):
        visible = f"Kept {_tally(kept)} visible: I'm sure that's you."
    else:
        visible = "I couldn't find you for sure anywhere, so nobody was kept visible."
    unsure = len(result.get("unsure") or [])
    if unsure:
        so = "it's" if unsure == 1 else "they're"
        doubt = f" {unsure} of them I couldn't tell for sure, so {so} hidden to be safe."
    else:
        doubt = " Anyone I can't tell for sure is hidden too."
    when = _when(args.get("time_range"))
    verb = _MASKED.get(effect, "Hid")
    return f"{verb} everyone but you{tail}: {masked} ({when}). {visible}{doubt}"


def _left_visible(plan: Plan, step: StepReport, steps: dict[str, StepReport]) -> str:
    """ ", leaving the person in red visible" for "everyone except the person in red"."""
    found = _found(plan, step, steps)
    if found is None or found.tool != "find_by_description" or not found.args.get("exclude"):
        return ""
    one = _NOUNS.get(found.args.get("label", ""), ("target",))[0]
    return f", leaving the {one} {found.args['description']} visible"


_RANGE_FINDERS = ("find_on_screen", "find_topic", "find_silences")


def _ranges_found(plan: Plan, step: StepReport, steps: dict[str, StepReport]) -> StepReport | None:
    """The step a cut_ranges / mute_ranges step's ranges came from, if a finder found them."""
    call = next(c for c in plan.calls if c.step_id == step.step_id)
    found = steps.get(as_ref(call.args.get("time_ranges")) or "")
    return found if found is not None and found.tool in _RANGE_FINDERS else None


def _parts(verb: str, plan: Plan, step: StepReport, steps: dict[str, StepReport]) -> str:
    """ "Cut 3 parts where a dog is on screen (0:04–0:09, 0:12–0:15, 0:20–0:22)." or "Muted the
    part about the weather (0:04–0:09)." """
    ranges = step.args["time_ranges"]
    found = _ranges_found(plan, step, steps)
    if found is not None and found.tool == "find_silences":
        return _silences(verb, ranges, found)
    part = "the part" if len(ranges) == 1 else f"{len(ranges)} parts"
    where = ""
    label = description = None
    if found is not None and found.tool == "find_topic":
        where = f" about {found.args['topic']}"
    elif found is not None:
        label = str(found.args.get("label")).strip().lower()
        description = found.args.get("description")
    if label is not None:
        one = _NOUNS.get(label, (label.replace("_", " "),))[0]
        if description:  # "where the person in red is on screen"
            where = f" where the {one} {description} is on screen"
        else:
            where = f" where {'an' if one[0] in 'aeiou' else 'a'} {one} is on screen"
    listed = ", ".join(_when(r) for r in ranges)
    unsure = int((found.result or {}).get("left_out_uncertain", 0)) if found is not None else 0
    left_out = ""
    if unsure:  # a count of keyframes, not sightings, so no number
        left_out = " Some unsure sightings were left out."
    short = int((found.result or {}).get("left_out_short", 0)) if found is not None else 0
    if short:
        brief = "sighting" if short == 1 else "sightings"
        left_out += f" Left in {short} brief {brief} under half a second."
    maybe = int((found.result or {}).get("left_out_unsure", 0)) if found is not None else 0
    if maybe and label is not None and description:  # tracks, so a number reads right
        nouns = _NOUNS.get(label, (label, f"{label}s"))
        who = nouns[0] if maybe == 1 else nouns[1]
        left_out += f" Left in {maybe} {who} who might also be {description}."
    return f"{verb} {part}{where} ({listed}).{left_out}"


_TOUCH_S = 0.1
"""On-screen pieces of a silence closer than this are one pause split by an earlier cut (they
are a hop or so apart at most). Two real pauses are further apart: speech between them, and
quiet kept beside it on both sides (``SILENCE_PAD_S``)."""


def _pauses(ranges: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``ranges`` (on-screen, in order) with pieces that touch on screen joined: one pause the
    user sees, though an earlier cut splits it into two pieces of source time (dry run 5)."""
    joined: list[dict[str, Any]] = []
    for r in ranges:
        last = joined[-1] if joined else None
        if (
            last is not None
            and last.get("end") is not None
            and r["start"] - last["end"] <= _TOUCH_S
        ):
            joined[-1] = {"start": last["start"], "end": r.get("end")}
        else:
            joined.append(dict(r))
    return joined


def _silences(verb: str, ranges: list[dict[str, Any]], found: StepReport) -> str:
    """ "Cut 4 silent parts, pauses of 1 s or more (0:03–0:05, ...)." The listed times are what
    was cut: a little quiet stays beside the words, so each is a bit shorter than its pause.
    Counted and listed as the user sees them: pieces touching on screen are one pause."""
    ranges = _pauses(ranges)
    part = "the silent part" if len(ranges) == 1 else f"{len(ranges)} silent parts"
    least = float((found.result or {}).get("min_seconds", 0))
    pauses = f", pauses of {least:g} s or more" if least else ""
    listed = ", ".join(_when(r) for r in ranges)
    return f"{verb} {part}{pauses} ({listed})."


def _sentence(
    plan: Plan, step: StepReport, steps: dict[str, StepReport], ops: Sequence[Op] = ()
) -> str:
    args = step.args
    when = _when(args.get("time_range"))
    match step.tool:
        case "add_mask" if _pointed_at(plan, step, steps):
            effect = args["effect"]["type"]
            tail = " with a black box" if effect == "box" else ""
            # From the ops written, not the arguments: a hand-drawn box stays masked over the
            # whole range even when asked to follow it, so only say "while on screen" if so.
            follow = ", while it's on screen" if _shorter(ops, args) else ""
            note = REMOVED_NOTE if effect == "remove" else ""
            return f"{_MASKED.get(effect, 'Hid')} what you pointed at{tail}{follow} ({when}).{note}"
        case "add_mask" if (found := _found(plan, step, steps)) and found.tool == IDENTITY_TOOL:
            return _everyone_but_you(step, found)
        case "add_mask":
            what = _counted(_label(plan, step, steps), len(args["targets"]))
            effect = args["effect"]["type"]
            tail = " with a black box" if effect == "box" else ""
            # A followed mask isn't on for the whole range: each target only while it's seen.
            follow = ", each while on screen" if args.get("while_tracked") else ""
            kept = _left_visible(plan, step, steps)
            note = REMOVED_NOTE if effect == "remove" else ""
            return f"{_MASKED.get(effect, 'Hid')} {what}{tail}{follow}{kept} ({when}).{note}"
        case "confirm_mask":
            what = _counted(_label(plan, step, steps), len(args["targets"]))
            return f"Marked {what} as checked ({when})."
        case "cut_range":
            return f"Cut {when}."
        case "cut_ranges":
            return _parts("Cut", plan, step, steps)
        case "mute_ranges":
            who = f" speaker {args['speaker']} in" if args.get("speaker") else ""
            return _parts(f"Muted{who}", plan, step, steps)
        case "keep_range":
            return f"Kept only {when}; the rest is cut."
        case "mute" | "unmute":
            verb = "Muted" if step.tool == "mute" else "Unmuted"
            who = f" {speaker_name(args['speaker'])}" if args.get("speaker") else ""
            still = [speaker_name(s) for s in (step.result or {}).get("still_muted") or []]
            more = f" Still muted there: {', '.join(still)}." if still else ""
            return f"{verb}{who} {when}.{more}"
        case "denoise":
            return f"Added noise reduction to {when}."
        case "isolate_voice":
            return f"Turned down everything but the voices over {when}."
        case "add_rule":
            one = _NOUNS.get(args["category"], (args["category"],))[0]
            effect = _RULED.get(args["effect"]["type"], "hidden")
            return f"From now on, every {one} is {effect} ({when})."
        case "remove_rule":
            many = _NOUNS.get(args["category"], ("", args["category"]))[1]
            removed = (step.result or {}).get("removed") or [None]
            ranges = "; ".join(_when(r) for r in removed)
            return f"Stopped the standing rule for {many} ({ranges})."
        case "change_background":
            return f"{_background(args)}; the people stay as they are ({when})."
        case "restore_background":
            return f"Brought back the original background ({when})."
        case "apply_look":
            return f"Applied the generated look '{args['description']}' ({when})."
        case "undo" | "redo":
            return _history_sentence(step)
        case "move_clip":
            return _moved(step.result or {})
        case "remove_clip":
            return f"Removed clip {(step.result or {}).get('clip')}, with every edit on it."
    return f"Ran {step.tool}."


def _background(args: dict[str, Any]) -> str:
    """ "Blurred the background" / "Blacked out the background" / "Made the background green"."""
    if args.get("effect") == "blur":
        return "Blurred the background"
    color = args.get("color") or ""
    if color == BACKGROUND_COLORS["black"]:
        return "Blacked out the background"
    name = next((n for n, c in BACKGROUND_COLORS.items() if c == color), color)
    return f"Made the background {name}"


def _moved(result: dict[str, Any]) -> str:
    """ "Moved clip 3 to the start." / "... to the end." / "... to place 2.", or "Clip 1 is
    already at the start." when it was there (nothing written)."""
    clip, position, clips = result.get("clip"), result.get("position"), result.get("clips")
    if position == 1:
        to, at = "to the start", "at the start"
    elif position == clips:
        to, at = "to the end", "at the end"
    else:
        to, at = f"to place {position}", f"in place {position}"
    if not result.get("op_ids"):
        return f"Clip {clip} is already {at}."
    return f"Moved clip {clip} {to}."


def _swapped(done: Execution) -> str | None:
    """ "Swapped clips 1 and 3." for a request that is two moves exchanging two clips (how the
    templates plan "swap clips 1 and 3"), else None."""
    steps = [s for s in done.steps if s.ok and _is_edit(s.tool)]
    if len(steps) != 2 or any(s.tool != "move_clip" for s in steps):
        return None
    a, b = (s.result or {} for s in steps)
    if a.get("clip") == b.get("position") and b.get("clip") == a.get("position") != a.get("clip"):
        first, second = sorted((a["clip"], b["clip"]))
        return f"Swapped clips {first} and {second}."
    return None


def speaker_name(speaker: str) -> str:
    """``"S2"`` -> ``"speaker 2"``, how the user says it (F-32). Other ids are shown as they are."""
    return f"speaker {speaker[1:]}" if re.fullmatch("S[1-9][0-9]*", speaker) else speaker


def _history_sentence(step: StepReport) -> str:
    """ "Undid the last edit." / "Undid the last 3 edits." / "Undid all 5 edits." """
    result = step.result or {}
    key = "undone_request_ids" if step.tool == "undo" else "redone_request_ids"
    n = len(result.get(key) or [None])
    everything = step.args.get("count") == "all"
    if step.tool == "undo":
        if n == 1:
            return "Undid the only edit." if everything else "Undid the last edit."
        return f"Undid all {n} edits." if everything else f"Undid the last {n} edits."
    if n == 1:
        return "Brought back the last undone edit."
    return (
        f"Brought back all {n} undone edits." if everything else f"Brought back {n} undone edits."
    )


def describe(plan: Plan, done: Execution) -> str:
    """One sentence per edit step of a plan that ran, e.g. "Muted 0:00–0:05."."""
    if isinstance(plan, KeepSpeakerPlan):  # "keep only the main speaker": one sentence for all
        muted = [s.args["speaker"] for s in done.steps if s.ok and s.tool == "mute"]
        return keep_speaker_reply(plan, muted)
    if (swapped := _swapped(done)) is not None:
        return swapped
    steps = {s.step_id: s for s in done.steps}
    return " ".join(
        _sentence(plan, s, steps, done.ops) for s in done.steps if s.ok and _is_edit(s.tool)
    )


def explain_failure(plan: Plan, done: Execution) -> str:
    """Why nothing was changed: the refusing tool's reason, without its name in front."""
    step = done.steps[-1]
    steps = {s.step_id: s for s in done.steps}
    if step.tool == "add_mask" and step.args.get("targets") == []:
        # Analysed, and nothing with that label is there: say so instead of "bad arguments".
        what = _counted(_label(plan, step, steps), 2).removeprefix("2 ")
        return (
            f"I found no {what} in this video, so there was nothing to hide. Nothing was changed."
        )
    reason = (done.error or "the edit was refused").removeprefix(f"{step.tool}: ")
    if reason[-1] not in ".?!":
        reason += "."
    return f"I couldn't do that: {reason} Nothing was changed."


def _is_edit(tool: str) -> bool:
    """Query tools offered only with a selection (``selected_targets``) aren't in ``UI_TOOLS``;
    generated looks (``apply_look``, F-65) are in ``GENERATED_TOOLS``."""
    spec = UI_TOOLS.get(tool) or GENERATED_TOOLS.get(tool)
    return spec is not None and spec.kind == "edit"


def _pointed_at(plan: Plan, step: StepReport, steps: dict[str, StepReport]) -> bool:
    """Whether a mask's targets came from ``selected_targets`` (F-66)."""
    call = next(c for c in plan.calls if c.step_id == step.step_id)
    source = steps.get(as_ref(call.args.get("targets")) or "")
    return source is not None and source.tool == "selected_targets"


def _shorter(ops: Sequence[Op], args: dict[str, Any]) -> bool:
    """Whether a mask op for these targets covers less than the range asked for."""
    asked = args.get("time_range") or {}
    start, end = asked.get("start", 0), asked.get("end")
    targets = set(args["targets"])
    for op in ops:
        if not isinstance(op, AddMask) or not targets & set(op.targets):
            continue
        span = op.time_range
        if span is None:  # the whole clip
            continue
        if span.start > start or (span.end is not None and (end is None or span.end < end)):
            return True
    return False
