"""Keep the user visible and hide everyone else (F-52 outside live mode): "blur everyone except
me", "pixelate faces but mine", "make sure only I am visible, blur everyone else".

The request becomes ``tracks_not_matching_identity`` (every person and face track except the
ones that are surely the face enrolled as ``id_me``) and one ``add_mask`` on its result, over
the whole video or the time the user gave. The mask holds for the whole range, like "everyone
except the person in red": it hides bystanders, so it never follows them off screen.

Who "me" is comes from the face enrolled on this machine (``python -m vibe.modules.identity
enroll ... --id id_me``, the id live mode uses); the toolbox checks it, never the planner. No
face enrolled, or a video not analysed, is the toolbox's refusal, with what to do.

"Always ... except me" and "... from now on" are planned the same way offline: a standing rule
(``add_rule``'s ``except_identities``) spares a track only when the track carries the identity,
which the editor's tracks never do (the shared analysis cache can't hold identity data, D-017),
so a rule would hide the user too. In live mode, ``vibe.live say`` takes the "except me" words
out before planning and writes the rule itself (F-55); this module never sees those requests.
"""

import re
from typing import Any

from vibe.agent.plan import Plan, ToolCall, ref
from vibe.agent.templates import normalize
from vibe.agent.timeparse import parse_time_phrase
from vibe.contract import WHOLE_CLIP, TimeRange
from vibe.toolbox.tools import DEFAULT_IDENTITY

IDENTITY_TOOL = "tracks_not_matching_identity"

_VERB = r"(?P<verb>blur|pixelate|black ?box|box|hide|mask|cover)(?:\s+out)?"
_WHO = (
    r"(?:all\s+(?:of\s+)?(?:the\s+)?|the\s+|every\s+|each\s+)?"
    r"(?:other\s+)?(?P<who>everyone|everybody|people|persons|person|faces?|others)"
    r"(?:\s+else)?"
)
_ME = r"(?:me|myself|mine|my\s+(?:own\s+)?face|my\s+own)"
_BUT_ME = (
    r"(?:except(?:\s+for)?|but(?:\s+not)?|other\s+than|apart\s+from|aside\s+from|besides|"
    rf"save\s+for|excluding)\s+{_ME}"
    r"|(?:who|that)\s+(?:is\s+not|isn['’]?t|are\s+not|aren['’]?t)\s+(?:me|mine)"
)
_ALWAYS = r"(?:(?:always|from\s+now\s+on,?)\s+)?"

_EXCEPT_ME = re.compile(rf"{_ALWAYS}{_VERB}\s+{_WHO}\s*,?\s+(?:{_BUT_ME})\b(?P<rest>.*)")
""""blur everyone except me", "pixelate all the faces but mine", "hide everybody who isn't me"."""

_ONLY_ME = re.compile(
    r"(?:make\s+sure\s+|ensure\s+)?(?:that\s+)?"
    r"(?:only\s+(?:i['’]m|i|me)\s+(?:should\s+be|am|is|are|be|stays?|remains?)?\s*"
    r"|i(?:['’]m|\s+am)\s+the\s+only\s+one\s+|(?:keep|leave)\s+only\s+me\s+|show\s+only\s+me\b\s*)"
    r"(?:visible|shown|seen|on\s+(?:screen|camera)|in\s+(?:the\s+)?(?:video|frame|shot|picture))?"
    r"(?P<rest>.*)"
)
""""only I am visible", "make sure only I am visible", "keep only me visible", "show only me"."""

_ONLY_ME_REST = re.compile(
    rf"\s*,?\s*(?:and\s+|so\s+|then\s+)?{_VERB}\s+"
    r"(?:all\s+)?(?:everyone|everybody|the\s+others|others|other\s+people|people)(?:\s+else)?"
    r"(?P<when>.*)"
)
"""What may follow "only I am visible": ", blur everyone else", "and pixelate the others"."""

_ONLY_ME_START = re.compile(
    r"(?:make\s+sure|ensure|only\s+(?:i|me)\b|i(?:['’]m|\s+am)\s+the\s+only|keep\s+only\s+me"
    r"|leave\s+only\s+me|show\s+only\s+me)"
)
_SEEN = re.compile(r"\b(?:visible|shown|seen|on\s+(?:screen|camera)|in\s+(?:the\s+)?video)\b")

_EFFECTS = {"blur": "blur", "hide": "blur", "mask": "blur", "cover": "box", "pixelate": "pixelate"}
_LATER = re.compile(r"\s*,?\s*(?:from\s+now\s+on|always|forever|throughout|all\s+the\s+time)$")


def _effect(verb: str) -> str:
    verb = verb.replace(" ", "")
    return "box" if verb.endswith("box") else _EFFECTS[verb]


def _labels(who: str) -> list[str]:
    """Faces only for "faces except mine"; people and faces for everyone else: a bystander's
    face is hidden even where the person detector missed their body."""
    return ["face"] if who.startswith("face") else ["person", "face"]


def _when(rest: str) -> TimeRange | str | None:
    """The time after "except me": ``WHOLE_CLIP`` for none (or "from now on", which offline
    is the whole video), a range or a phrase for ``resolve_time``, or None if it isn't one."""
    rest = _LATER.sub("", rest.strip(" ,"))
    if not rest:
        return WHOLE_CLIP
    return parse_time_phrase(rest)


def keep_me_visible(text: str) -> Plan | None:
    """The plan for a request that hides everyone but the user, or None if ``text`` isn't one
    this reads whole. Raises ``TimeParseError`` for a time it can't use (a backwards range)."""
    text = normalize(text)
    if (match := _EXCEPT_ME.fullmatch(text)) is not None:
        verb, labels, rest = match.group("verb"), _labels(match.group("who")), match.group("rest")
    elif _ONLY_ME_START.match(text) and (match := _ONLY_ME.fullmatch(text)) is not None:
        if not _SEEN.search(text) and not text.startswith("show"):
            return None  # "only me": too short to tell what it's about
        rest = match.group("rest")
        verb, labels = "blur", ["person", "face"]
        if (then := _ONLY_ME_REST.fullmatch(rest)) is not None:
            verb, rest = then.group("verb"), then.group("when")
    else:
        return None
    when = _when(rest)
    if when is None:
        return None
    calls = [
        ToolCall(
            step_id="s1",
            tool=IDENTITY_TOOL,
            args={"labels": labels, "identity": DEFAULT_IDENTITY},
        )
    ]
    args: dict[str, Any] = {"targets": ref("s1"), "effect": {"type": _effect(verb)}}
    if isinstance(when, str):
        calls.append(ToolCall(step_id="s2", tool="resolve_time", args={"phrase": when}))
        args["time_range"] = ref("s2")
    elif when != WHOLE_CLIP:
        args["time_range"] = when.model_dump(exclude_none=True)
    calls.append(ToolCall(step_id=f"s{len(calls) + 1}", tool="add_mask", args=args))
    return Plan(calls=tuple(calls))


__all__ = ["IDENTITY_TOOL", "keep_me_visible"]
