"""Entry point: chat request -> plan of tool calls, or a question for the user.

Plain requests go through the template parser (instant, offline). Anything else goes to the
LLM slot, which R-1's chosen model fills; until then the planner asks the user. An invalid LLM
plan is retried once with the error, then the user is asked. It never guesses silently.

With ``codegen=True`` (F-65 phase 2, off by default), a request that would get the general "I
couldn't turn that into an edit" reply and asks for a whole-frame look becomes
``apply_generated(request)`` instead (``vibe.agent.looks``). Everything else plans as before.
"""

import logging
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import ValidationError

from vibe.agent.grounding import confirm_question, invented_cuts
from vibe.agent.identity import keep_me_visible
from vibe.agent.looks import generated_fallback
from vibe.agent.plan import Clarify, Plan, PlannerResult
from vibe.agent.speakers import KeepSpeaker, keep_speaker_request, plan_keep_speaker
from vibe.agent.templates import (
    NOISE_WORDS,
    VOICE_WORDS,
    MixedTimeError,
    SeparateClipChange,
    is_add_clip,
    is_background_people,
    is_vague_clip_change,
    normalize,
    parse,
    points_at_something,
    speakers_named,
)
from vibe.agent.timeparse import TimeParseError
from vibe.agent.validate import validate_plan
from vibe.toolbox import TOOLS, ToolSpec, with_selection

if TYPE_CHECKING:
    from vibe.modules.diarize import Diarization

logger = logging.getLogger(__name__)

LLM_ATTEMPTS = 2
"""The first plan plus one retry with the validation error."""

EXAMPLES = "'blur faces', 'mute 0:10 to 0:20' or 'cut the first 5 seconds'"

GENERIC_QUESTION = f"I couldn't turn that into an edit yet. Try something like {EXAMPLES}."
"""The reply when no specific question fits. Only this one may give way to a generated look."""

LLM_INVALID = "LLM plan invalid twice"

NO_TEMPLATE = "no template matched"
"""The clarify reason when no template reads the request and there's no planner LLM."""

NEEDS_SELECTION = "nothing pointed at"
"""The clarify reason for "blur this" when the request carries no selection (F-66)."""

NEEDS_SELECTION_QUESTION = (
    "Which one do you mean? Point at it first: turn on Target mode, choose 'Point out', click "
    "it or drag a box around it, then send the request again."
)

SELECTION_UNUSED = "selection not used"
"""The clarify reason when the user pointed at something but the plan doesn't use it (F-66)."""

SELECTION_UNUSED_QUESTION = (
    "You pointed at something, but I can't tell what to do with it from that request. Say "
    "something like 'blur this' or 'pixelate him until 0:30', or remove the selection to send "
    "the request on its own."
)

MUTES_A_PERSON = "mutes a person, not a speaker number"
"""The clarify reason for "mute the man" / "mute him" (F-32): who is who isn't known."""

MUTES_A_PERSON_QUESTION = (
    "I can't tell whose voice is whose from a description: speakers are numbered in the order "
    "they first talk. Say 'mute speaker 1' or 'mute speaker 2' (a time works too, like 'mute "
    "speaker 2 for the first half'), or 'mute 0:10 to 0:20' to silence everyone then."
)

_MUTE_A_PERSON = re.compile(
    r"\b(?:mute|silence)\s+(?:the\s+|that\s+|this\s+)?(?:[a-z]+\s+)?"
    r"(?:him|her|man|woman|guy|girl|boy|lady|person|host|guest|interviewer|interviewee|"
    r"narrator|kid|child|dude)\b"
)
"""Muting someone by description. The LLM never hears the voices, so its plan could only mute
everyone (a plain ``mute``) or guess a speaker id (refused, ``_unnamed_speakers``): asked
before any model runs. A request that also names a speaker number is planned as usual."""

ADDS_A_CLIP = "adding a clip needs its file"
"""The clarify reason for "add a clip" (F-62): a chat message carries no file."""

ADD_CLIP_QUESTION = (
    "Adding a clip needs its file, so it's done in the Clips lane under the timeline: use the + "
    "there and pick the file. From the chat I can move or remove clips, like 'move clip 3 to the "
    "start' or 'remove clip 2'."
)

WHICH_CLIP = "clip not named"
"""The clarify reason for "move the clip" / "swap the clips" without numbers (F-62)."""

WHICH_CLIP_QUESTION = (
    "Which clip? Say it by its number in the Clips lane, counted from the left, like 'move clip "
    "2 to the start', 'move the second clip after the third', 'swap clips 1 and 2' or 'remove "
    "clip 3'."
)

CLIPS_MIXED = "clip change mixed with other edits"

BACKGROUND_PEOPLE = "who is in the background isn't known"
"""The clarify reason for "remove the people in the background" (F-16): nothing marks the main
person yet, so who counts as background would be a guess."""

BACKGROUND_PEOPLE_QUESTION = (
    "I can't tell yet who's in the background and who's the main person. Point at someone (turn "
    "on Target mode, choose 'Point out', click them) and say 'remove this', or describe them, "
    "like 'remove the person in red' or 'remove everyone except the person in red'. Each one is "
    "filled with the background in the export (best with a camera that stands still)."
)

REMOVE_WHO_QUESTION = (
    "Who should I remove? Point at them (Target mode, 'Point out') and say 'remove this', or "
    "describe them, like 'remove the man in red' or 'erase the woman wearing a hat after 0:30'."
)
"""The reply to "remove the man" and other removals with nobody picked out (F-16)."""

INVENTED_CUT = "LLM-invented cut range"
"""The clarify reason when an LLM plan cuts at a time the user didn't give (``grounding``)."""


KEEP_ME_QUESTION = (
    "To keep you visible and hide everyone else, say it as one request, like 'blur everyone "
    "except me', 'pixelate faces except mine' or 'only I am visible, blur everyone else', with "
    "a time if you like ('... for the first half'). It needs your face enrolled on this machine "
    "(`uv run python -m vibe.modules.identity enroll <your video> --id id_me` in backend/). "
    "I can also hide everyone except a person I can describe ('blur everyone except the person "
    "in red')."
)
"""The reply to an "except me" request the planner couldn't read whole (F-52)."""


class PlanError(RuntimeError):
    """The template parser built a plan the toolbox registry rejects: a bug in the parser."""


class LlmError(RuntimeError):
    """The LLM provider failed (network, rate limit, outage). Adapters wrap their client's
    errors in this, so the user is asked to retry. Any other exception is a bug and raises."""


class LlmUnreachable(LlmError):
    """The model server didn't answer at all: nothing listening, or the connection timed out
    (Ollama not started, on the local planner). The reply says so instead of "try again", since
    retrying won't help until it's started. ``server`` names it for the user, e.g. "the local
    model (Ollama)"."""

    def __init__(self, message: str, server: str) -> None:
        super().__init__(message)
        self.server = server


HISTORY_TURNS = 6
"""How many earlier chat turns the planner LLM sees, newest kept. Enough for a follow-up ("do
the same for the second half", an answer to its question), short enough to keep calls cheap."""


@dataclass(frozen=True)
class Turn:
    """One earlier chat turn: what the user asked and what they were told."""

    request: str
    reply: str


class LlmPlanner(Protocol):
    """Writes a whole plan as JSON in one call. ``error`` is set on the retry.

    ``history`` is the chat before this request, oldest first, so a follow-up can be read in
    context. Returns ``{"calls": [...]}`` (a plan), or ``{"clarify": "<question>"}`` when the
    request can't be planned without guessing. Raise ``LlmError`` for provider failures.
    """

    def plan(
        self,
        request: str,
        tools: Mapping[str, ToolSpec],
        error: str | None,
        history: Sequence[Turn] = (),
    ) -> Mapping[str, Any]: ...


def plan_request(
    text: str,
    registry: Mapping[str, ToolSpec] = TOOLS,
    llm: LlmPlanner | None = None,
    selection: bool = False,
    history: Sequence[Turn] = (),
    codegen: bool = False,
    speakers: "Callable[[], Diarization | None] | None" = None,
) -> PlannerResult:
    """``selection``: the user pointed at something with this request (F-66). Then
    ``selected_targets`` is offered, and a plan that doesn't use it is asked about instead of
    quietly ignoring what they pointed at. Without one, "blur this" is asked about.

    ``history``: the chat before this request, oldest first. Only the LLM reads it (the last
    ``HISTORY_TURNS``); the templates read each request on its own.

    ``codegen``: generated tools are on (F-65, ``VIBE_CODEGEN``). Then a request answered only
    with the general reply, that asks for a whole-frame look, is planned as ``apply_generated``.
    Off (the default), nothing changes.

    ``speakers``: loads the video's speaker turns (F-32). Called only for a request that keeps
    one speaker ("keep only the main speaker", F-34 phase B), which is planned from them as one
    ``mute`` per other speaker. Without it, or when it gives None, that request is asked about.
    """
    history = tuple(history)[-HISTORY_TURNS:]
    if not selection:
        return _plan(
            text,
            registry,
            llm,
            selection=False,
            history=history,
            codegen=codegen,
            speakers=speakers,
        )
    result = _plan(
        text,
        with_selection(registry),
        llm,
        selection=True,
        history=history,
        codegen=codegen,
        speakers=speakers,
    )
    if isinstance(result, Plan) and not any(c.tool == "selected_targets" for c in result.calls):
        return Clarify(question=SELECTION_UNUSED_QUESTION, reason=SELECTION_UNUSED)
    return result


def _plan(
    text: str,
    registry: Mapping[str, ToolSpec],
    llm: LlmPlanner | None,
    *,
    selection: bool,
    history: Sequence[Turn],
    codegen: bool = False,
    speakers: "Callable[[], Diarization | None] | None" = None,
) -> PlannerResult:
    keep = keep_speaker_request(text)
    if isinstance(keep, KeepSpeaker):
        # Before the templates and the LLM: neither can hear who talks the most.
        return plan_keep_speaker(keep, speakers() if speakers is not None else None)
    if keep is not None:
        return keep
    try:
        # "Blur everyone except me" (F-52) first: the templates decline it.
        plan = keep_me_visible(text) or parse(text, selected=selection)
    except MixedTimeError as exc:
        return Clarify(question=str(exc), reason="only part of the request has a time")
    except SeparateClipChange as exc:
        return Clarify(question=str(exc), reason=CLIPS_MIXED)
    except TimeParseError as exc:
        return Clarify(question=str(exc), reason="time range can't be used")
    if plan is not None:
        errors = validate_plan(plan, registry)
        if not errors:
            return plan
        if registry is TOOLS or selection:  # the templates are written for it: a parser bug
            raise PlanError(f"template plan for {text!r} is invalid: {errors}")
        # A different registry (a test's, or a future variant) may lack a tool the templates use.
        logger.error("template plan for %r rejected by the registry: %s", text, errors)
    if not selection and points_at_something(text):
        # Nothing on screen can stand for "him" without a selection: say how to point, before
        # any model guesses from the words alone.
        return Clarify(question=NEEDS_SELECTION_QUESTION, reason=NEEDS_SELECTION)
    if is_background_people(text):
        # Before the LLM too: it can't see who the main person is either.
        return Clarify(question=BACKGROUND_PEOPLE_QUESTION, reason=BACKGROUND_PEOPLE)
    if _MUTE_A_PERSON.search(normalize(text)) and not speakers_named(text):
        return Clarify(question=MUTES_A_PERSON_QUESTION, reason=MUTES_A_PERSON)
    # Clips (F-62): a file can't come through the chat, and "the clip" could be any of them.
    if is_add_clip(text):
        return Clarify(question=ADD_CLIP_QUESTION, reason=ADDS_A_CLIP)
    if is_vague_clip_change(text):
        return Clarify(question=WHICH_CLIP_QUESTION, reason=WHICH_CLIP)
    if llm is None:
        result: PlannerResult = Clarify(question=_question_for(text), reason=NO_TEMPLATE)
    else:
        result = plan_with_llm(text, registry, llm, history=history)
    if codegen and _general_reply(result):
        return generated_fallback(text) or result
    return result


def _general_reply(result: PlannerResult) -> bool:
    """The planner had nothing specific to say: no template, and no planner LLM (or its plans
    were invalid twice). A question from the LLM, or a specific one, is an answer."""
    return (
        isinstance(result, Clarify)
        and result.question == GENERIC_QUESTION
        and (result.reason == NO_TEMPLATE or result.reason.startswith(LLM_INVALID))
    )


def plan_with_llm(
    text: str,
    registry: Mapping[str, ToolSpec],
    llm: LlmPlanner,
    *,
    confirm_cuts: bool = True,
    history: Sequence[Turn] = (),
) -> PlannerResult:
    """The LLM half of ``plan_request``, without the templates. An invalid plan is retried once
    with the errors; a question from the LLM is passed to the user as is.

    A valid plan that cuts or keeps at a time the user didn't give comes back as a question
    instead, so nothing is cut on the LLM's guess. Times the user wrote in an earlier request
    in ``history`` count as given (an answer like "yes, that part" to the LLM's question); times
    only in the agent's own replies don't. ``confirm_cuts=False`` turns that off, to score the
    model's own plan (R-1b's benchmark)."""
    user_words = "\n".join([*(turn.request for turn in history), text])
    failures: list[str] = []
    for _ in range(LLM_ATTEMPTS):
        try:
            raw = llm.plan(text, registry, failures[-1] if failures else None, history=history)
        except LlmUnreachable as exc:
            logger.warning("LLM planner unreachable on %r: %s", text, exc)
            return Clarify(
                question=f"{exc.server[:1].upper()}{exc.server[1:]} isn't answering, so I "
                "couldn't plan that. Start it, or pick another planner in Settings. Meanwhile, "
                f"try something like {EXAMPLES}.",
                reason="LLM call failed",
            )
        except LlmError:
            logger.exception("LLM planner failed on %r", text)
            return Clarify(
                question="I couldn't plan that right now. Try again, or try something like "
                f"{EXAMPLES}.",
                reason="LLM call failed",
            )
        if isinstance(raw, Mapping) and "clarify" in raw:
            question = raw["clarify"]
            if isinstance(question, str) and question.strip():
                return Clarify(question=question.strip(), reason="LLM asked")
            raw = {k: v for k, v in raw.items() if k != "clarify"}
        try:
            plan = Plan.model_validate(raw)
        except ValidationError as exc:
            failures.append(f"not a valid plan: {exc}")
            continue
        errors = validate_plan(plan, registry) or _unnamed_speakers(plan, text)
        if not errors:
            if confirm_cuts and (invented := invented_cuts(user_words, plan)):
                logger.info("LLM plan for %r cuts at times not given: %s", text, invented)
                return Clarify(question=confirm_question(invented, plan), reason=INVENTED_CUT)
            return plan
        failures.append("; ".join(errors))
    logger.warning("LLM plan for %r invalid twice: %s", text, failures)
    return Clarify(
        question=_question_for(text),
        reason=f"{LLM_INVALID}: " + " | ".join(failures),
    )


def _unnamed_speakers(plan: Plan, text: str) -> list[str]:
    """Errors for speaker ids the user didn't name ("speaker 2" is ``S2``; F-32).

    The LLM never sees who is who, so an id it picked for "mute the man" would be a guess, and
    a guess that happens to exist mutes the wrong voice. Only ids from the user's own words
    pass; the retry is told so, then the user is asked."""
    named = speakers_named(text)
    errors = []
    for call in plan.calls:
        speaker = call.args.get("speaker")
        if speaker is not None and speaker not in named:
            errors.append(
                f"{call.step_id}: speaker {speaker!r} isn't named in the request; use a speaker "
                'id only when the user says it ("speaker 2" is "S2"), else leave it null'
            )
    return errors


_KEEP_NEGATIONS = frozenset({"except", "but", "not", "without", "apart", "don't", "dont"})
"""Words that turn "keep ..." into "remove ...": the user needs to be pointed at cut."""
_KEEP_NEGATION_WINDOW = 5
"""How many words after "keep" can negate it ("keep the whole video except ...", "only keep
the part without ..."). The search stops at the first time ("keep 0:10 to 0:20 but not the
faces") or comma: after that, a "but" or "not" is about something else."""


def _keep_at(words: list[str]) -> int | None:
    """Where "keep" is, if the request starts with it ("keep", "only keep", "do not keep")."""
    return words.index("keep") if "keep" in words[:3] else None


def _negated_keep(words: list[str], at: int) -> bool:
    after = []
    for word in words[at + 1 : at + 1 + _KEEP_NEGATION_WINDOW]:
        if any(ch.isdigit() for ch in word):
            break
        after.append(word)
        if word.endswith(","):  # "keep the good part, not sure where": a new thought
            break
    return not _KEEP_NEGATIONS.isdisjoint(words[:at] + after)


_KEEP_ME_VISIBLE = re.compile(
    r"\b(?:except|but|other than|apart from)\s+(?:for\s+)?(?:me|mine|myself|my face)\b"
    r"|\bonly\s+(?:i|me)\b"
)
"""The user asking to stay visible themselves, in words ``keep_me_visible`` couldn't read whole:
that's identity (F-52), not a description."""


_NOT_NOISE_VERBS = frozenset("blur pixelate hide box mask cover mute silence unmute".split())

_REMOVE_VERBS = frozenset("remove erase delete".split())
_PEOPLE_WORDS = frozenset(
    "person people man woman guy girl boy lady kid child someone somebody everyone "
    "everybody".split()
)
"""A removal naming someone the templates couldn't pick out ("remove the man"): asked who."""
"""Verbs that make a sound word mean something else: "blur the ceiling fan" is the object on
screen, and "mute the typing" gets its own question (muting silences everything)."""


def _question_for(text: str) -> str:
    """A question that tells the user what the planner needs to go ahead."""
    words = normalize(text).split()
    verb = words[0] if words else ""
    names_a_sound = not NOISE_WORDS.isdisjoint(words)
    noisy = names_a_sound and verb not in _NOT_NOISE_VERBS
    if noisy and verb in ("cut", "delete"):
        return (
            "Should I reduce the noise in that part, or cut that part out? Say 'reduce the noise "
            "from 0:10 to 0:20' or 'cut 0:10 to 0:20'."
        )
    # "keep" anywhere: "remove the noise ... and keep the voices for the first half" is unclear
    # in its "keep" part, not its noise part.
    if not VOICE_WORDS.isdisjoint(words) and (verb in ("only", "just") or "keep" in words):
        return (
            "Should I keep only the voices in that part, or keep only that part of the video? "
            "Say 'isolate the voices from 0:10 to 0:20' (or 'keep only the voices' for the "
            "whole video), or 'keep only 0:10 to 0:20' to cut everything around it."
        )
    if not VOICE_WORDS.isdisjoint(words) and verb == "isolate":
        return (
            "When should I keep only the voices? Give a time range like 0:10 to 0:20, or say "
            "'keep only the voices' for the whole video."
        )
    if noisy or verb in ("denoise", "reduce"):
        return (
            "When should I reduce the noise? Give a time range like 0:10 to 0:20, or say "
            "'reduce the noise' for the whole video."
        )
    if verb == "cut":
        return "Which part should I cut? Give a time range like 0:10 to 0:20."
    keep_at = _keep_at(words)
    if keep_at is not None and _negated_keep(words, keep_at):
        return (
            "To remove a part instead, say 'cut 0:10 to 0:20'. To keep only one part, say "
            "'keep only 0:10 to 0:20'."
        )
    if keep_at is not None:
        return (
            "Which part should I keep? Give one time range like 0:10 to 0:20, and I'll cut "
            "everything around it."
        )
    if verb in ("mute", "silence", "unmute") and not {"speaker", "speakers"}.isdisjoint(words):
        return (
            "Which speaker? Say it by number, like 'mute speaker 2' or 'mute speaker 2 from "
            "0:10 to 0:20'."
        )
    if names_a_sound and verb in ("mute", "silence"):
        return (
            "Muting silences everything, voices too. To turn down a sound like typing or a fan "
            "and keep the voices, say 'remove the typing' or 'remove the fan noise'. To silence "
            "a part, say 'mute 0:10 to 0:20'."
        )
    if verb in ("mute", "silence"):
        return "What should I mute? Give a time range like 0:10 to 0:20, or say 'mute the audio'."
    if verb == "unmute":  # "restore" alone may mean a cut, so it gets the general question
        return (
            "When should the sound come back? Give a time range like 0:10 to 0:20, or say "
            "'unmute the audio' for the whole video."
        )
    if verb in ("undo", "redo"):
        return (
            "Undo goes back in order from the latest edit, as a request of its own: say 'undo', "
            "'undo the last 3 edits' or 'undo everything'. To bring them back, say 'redo'."
        )
    if _KEEP_ME_VISIBLE.search(" ".join(words)):
        return KEEP_ME_QUESTION
    if verb in _REMOVE_VERBS and not _PEOPLE_WORDS.isdisjoint(words):
        return REMOVE_WHO_QUESTION
    if verb in ("blur", "pixelate", "hide"):
        return (
            "Who or what should I hide? Right now I can do faces, people or license plates, "
            "optionally with a time range like 0:10 to 0:20."
        )
    return GENERIC_QUESTION
