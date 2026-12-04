"""Template parser: plain requests become a plan instantly, with no LLM and no network.

It only takes what it fully understands. A request with any part it can't read ("blur him",
"faces except mine", "cut it") gives None, so the planner asks or hands it to the LLM instead
of guessing. Clauses joined by "and" / "then" are planned in order.
"""

import re
from collections.abc import Callable
from typing import Any, Literal

from vibe.agent.plan import Plan, ToolCall, mixes_clips, mixes_history, ref, too_many_keeps
from vibe.agent.timeparse import TimeParseError, parse_time_phrase
from vibe.contract import WHOLE_CLIP, TimeRange
from vibe.toolbox.timecodes import CLIP as _CLIP
from vibe.toolbox.timecodes import ORDINALS as _CLIP_ORDINALS
from vibe.toolbox.timecodes import clip_number
from vibe.toolbox.tools import BACKGROUND_COLORS, ON_SCREEN_LABELS

_EDIT_VERBS = (
    r"blur|pixelate|black ?box|box|hide|mute|silence|unmute|restore|cut|remove|delete|erase"
    r"|denoise|reduce|get rid of|take out|filter out|isolate|clean up"
    r"|unblur|black\s*out|blacken|replace|swap|make|turn|paint"
)
_KEEP_VERBS = r"keep|(?:only|just) keep"
_VERBS = f"{_EDIT_VERBS}|{_KEEP_VERBS}"
"""No "trim": it means "cut this" or "keep only this" depending on who says it, so it's asked."""

_CLAUSE_SPLIT = re.compile(
    r"\s*(?:,\s*and then|,\s*then|,\s*and|,|\s+and then|\s+then|\s+and)\s+"
    rf"(?=(?:{_VERBS})\b)"
    rf"|\s*,?\s+but\s+(?=(?:{_EDIT_VERBS})\b)"
)
"""Splits before a verb only: "keep 0:10 to 0:20 but blur faces" is two edits, while "keep
everything but 0:10 to 0:20" stays one clause (and is asked about). "but keep" never splits:
"cut 0:10 to 0:20 but keep 0:15" or "blur faces but keep 0:10 to 0:20" may be an exception to
the first edit, not a second one, so those are asked about."""

_MASK = re.compile(
    r"(blur|pixelate|black ?box|box|hide)(?:\s+out)?\s+"
    r"(?:all\s+(?:the\s+)?|the\s+|every\s+|each\s+)?"
    r"(faces?|people|persons?|everyone|everybody|license plates?|plates?)\b(.*)"
)
_MASK_VERB = r"(blur|pixelate|black ?box|box|hide)(?:\s+out)?"
_TARGETS = (
    r"(?:all\s+(?:the\s+)?|the\s+|every\s+|each\s+)?"
    r"(faces?|people|persons?|everyone|everybody|license plates?|plates?)"
)
_RULE_ALWAYS = re.compile(rf"always\s+{_MASK_VERB}\s+{_TARGETS}\b(.*)")
_RULE_FROM_NOW = re.compile(
    rf"(?:from now on\s+{_MASK_VERB}\s+{_TARGETS}|{_MASK_VERB}\s+{_TARGETS}\s+from now on)"
)
_RULE_WHENEVER = re.compile(
    rf"{_MASK_VERB}\s+{_TARGETS}\s+whenever\s+(?:they|it|one|someone|anyone)?\s*"
    r"(?:appears?|shows? up|(?:is|are) (?:visible|on screen)|comes? (?:on|into view))"
)
"""A standing rule (F-51): mask every track with that label on every frame, from now on. Only
explicit "always" / "from now on" / "whenever" phrasings: plain "blur faces" stays ``add_mask``.
Offline, "from now on" means the whole clip: a request doesn't carry the playhead. Before
``_MASK``, which would take "blur everyone" and fail on the rest. Nobody is excepted: "everyone
except me" doesn't match, and the planner says it needs enrollment (F-52)."""
_POINTED = (
    # What's inside the box: "the person in there", "whoever's in the box", "what's in my box".
    # First, so "that guy in the box" isn't read as "that guy" followed by a time. No
    # "everyone in the box": a selection is one track, so the others in it would stay visible;
    # that wording is asked about instead.
    r"(?:(?:the|that)\s+(?:person|guy|man|woman|thing|object|car|one)"
    r"|whoever(?:['’]s|\s+is)?|what(?:ever)?(?:['’]s|\s+is))"
    r"\s+in\s+(?:there|here|it|(?:the|my|that|this)\s+(?:box|selection))"
    r"|(?:this|that)(?:\s+(?:one|person|guy|man|woman|thing|object|car|sign|logo|screen))?"
    r"|it|him|her|them"
    r"|the\s+selected(?:\s+(?:one|thing|target|person|area))?"
    r"|what\s+i\s+(?:selected|pointed\s+at|boxed|drew\s+(?:a\s+box\s+)?around)"
)
_MASK_POINTED = re.compile(rf"{_MASK_VERB}\s+(?:{_POINTED})\b(.*)")
"""Masking what the user pointed at (F-66): "blur this", "pixelate him after 0:30". Planned
only when the request carries a selection; without one ``parse`` gives None as before and the
planner asks the user to point first (``points_at_something``), never guessing who "him" is."""
_RULE_STOP = re.compile(
    rf"(?:stop\s+(?:blurring|pixelating|hiding|boxing|masking|covering)\s+{_TARGETS}"
    rf"|(?:remove|delete|drop|cancel|turn off)\s+(?:the\s+)?(?:standing\s+)?rules?\s+"
    rf"(?:for|on|about)\s+{_TARGETS})"
)
_MUTE = re.compile(
    r"(?:mute|silence)(?:\s+(?:the\s+)?(?:audio|sound|video|clip)(?!\s+(?:#|number\s+)?\d))?\b(.*)"
)
"""No "it": "mute it" may mean a person or a sound the user is pointing at, not the whole clip,
so it goes to the LLM or gets asked about, like other pronouns ("mute him")."""
_NUMBER_WORDS = {
    w: i + 1 for i, w in enumerate("one two three four five six seven eight nine ten".split())
}
_SPEAKER_NUMBER = rf"([1-9][0-9]*|{'|'.join(_NUMBER_WORDS)})"
_SPEAKER = re.compile(rf"(?:the\s+)?speaker\s+(?:number\s+|#\s*)?{_SPEAKER_NUMBER}\b(.*)")
"""After mute / silence / unmute (F-32): "speaker 2", "speaker two", "speaker #2", "the speaker
number 2", then an optional time. Numbers only: "the second speaker" is asked about, since
"second" is also a time word, and "mute him" stays declined like every pronoun."""
_SPEAKER_MENTION = re.compile(
    rf"\bspeaker\s+(?:number\s+|#\s*)?{_SPEAKER_NUMBER}\b|\bs([1-9][0-9]*)\b"
)


def _speaker_number(word: str) -> int:
    return _NUMBER_WORDS.get(word) or int(word)


def speakers_named(text: str) -> set[str]:
    """The speaker ids a request names in so many words: "speaker 2" or "s2" is ``S2``.

    The planner refuses an LLM plan that mutes any other speaker (F-32): the LLM never sees
    who is who, so "mute the man" must not become a guessed id."""
    found = set()
    for number, short in _SPEAKER_MENTION.findall(normalize(text)):
        found.add(f"S{_speaker_number(number) if number else int(short)}")
    return found


def _speaker(rest: str) -> tuple[str, str] | None:
    """``("S2", "from 0:10 to 0:20")`` for "speaker 2 from 0:10 to 0:20", else None."""
    match = _SPEAKER.fullmatch(rest.strip())
    if match is None:
        return None
    return f"S{_speaker_number(match.group(1))}", match.group(2)


_UNMUTE = re.compile(
    r"(?:unmute(?:\s+(?:the\s+)?(?:audio|sound|video|clip)(?!\s+(?:#|number\s+)?\d))?"
    r"|restore\s+(?:the\s+)?(?:audio|sound))\b(.*)"
)
_DENOISE = re.compile(
    r"(?:denoise(?:\s+(?:the\s+)?(?:audio|sound|video|clip(?!\s+(?:#|number\s+)?\d)|it))?"
    r"|(remove|reduce|cut|delete)\s+(?:the\s+)?(?:background\s+)?(?:noises?|hiss(?:es)?|hums?)"
    r"(?:\s+(?:in|from)\s+(?:the\s+)?(?:audio|sound|video|clip))?)\b(.*)"
)
"""Before ``_CUT``: "remove the noise" filters the audio, it doesn't cut the video.

"cut the noise from 0:10 to 0:20" may mean cutting that noisy part out, so with a range, "cut"
and "delete" are asked about instead (see ``_denoise``)."""
STEADY_NOISE_WORDS = frozenset(
    "noise noises hiss hisses hissing hum hums humming buzz buzzes buzzing fan fans".split()
)
"""Steady sounds: ``denoise`` (F-33) is enough for them."""
CLICK_WORDS = frozenset(
    "tap taps tapping click clicks clicking typing knock knocks knocking thump thumps "
    "bump bumps".split()
)
"""Short sounds: ``denoise`` doesn't touch them, so they plan ``isolate_voice`` (F-34), which
keeps the voices and turns the rest down. "background sounds" plans it too (see ``_sounds``),
but a bare "sounds" isn't here: "mute the sounds" is about muting, not a noise."""
NOISE_WORDS = STEADY_NOISE_WORDS | CLICK_WORDS
VOICE_WORDS = frozenset("voice voices speech talking speakers dialogue".split())

_SOUND_KIND = (
    r"(?:(?:background|computer|laptop|pc|finger|desk|table|keyboard|mouse|pen|annoying|loud"
    r"|constant|electrical|fan)\s+)*"
)
_SOUND = (
    r"(?:the\s+|that\s+|those\s+|any\s+|all\s+(?:the\s+|that\s+)?)?"
    rf"(?:{_SOUND_KIND}(?:noises?|hiss(?:es|ing)?|hums?|humming|buzz(?:es|ing)?|tapping|taps?"
    r"|clicks?|clicking|typing|knocks?|knocking|thumps?|bumps?)"
    r"|(?:computer|laptop|pc|ceiling|desk)\s+fans?|background\s+sounds?)"
)
"""One unwanted sound. A bare "fan" or "sound" isn't one: "remove the fan" may mean the object
on screen, and "remove the sound" may mean muting."""
_SOUNDS = re.compile(
    r"(remove|reduce|cut|delete|get\s+rid\s+of|take\s+out|filter\s+out)\s+(?:out\s+)?"
    rf"({_SOUND}(?:\s*,\s*(?:and\s+)?{_SOUND}|\s+and\s+{_SOUND})*)"
    r"(?:\s+(?:in|from)\s+(?:the\s+)?(?:audio|sound|video|clip|background))?\b(.*)"
)
"""A list of unwanted sounds ("the finger tapping and the computer fans"). Steady ones only plan
``denoise``; any short one plans ``isolate_voice``. Before ``_DENOISE`` and ``_CUT``."""
_ISOLATE = re.compile(
    r"(?:(?:(isolate)|(?:(?:only|just)\s+)?keep(?:\s+(?:only|just))?)\s+(?:the\s+)?"
    r"(?:voices?|speech|talking|speakers|dialogue|people\s+talking)(?:\s+only)?"
    r"|(clean\s+up)\s+(?:the\s+)?(?:audio|sound))\b(.*)"
)
"""Before ``_KEEP``: "keep only the voices" filters the sound, it doesn't keep a time range.

With a time, "keep" is asked about (see ``_isolate``). No singular "speaker": "keep the speaker"
suggests only the main one, and phase A keeps every voice."""
_CUT = re.compile(r"(?:cut|remove|delete)(?:\s+out)?\b(.*)")
_KEEP = re.compile(r"(?:(?:only|just)\s+)?keep(?:\s+(?:only|just))?\b(.*)")
"""Keep only a range: the toolbox cuts everything around it."""
_HISTORY = re.compile(
    r"(undo|redo)"
    r"(?:\s+(?:that|it|this|(?:the|my)\s+last\s+(?:edit|change|one|thing))"
    r"|\s+(?:the\s+|my\s+)?last\s+(?P<last>\w+)\s+(?:edits|changes|ones|things)"
    r"|\s+(?P<times>\w+)\s+(?:edits|changes|times)"
    r"|\s+(?P<word>twice|thrice)"
    r"|\s+(?P<all>everything|all(?:\s+(?:of\s+(?:it|them)|(?:(?:of\s+)?(?:the|my)\s+)?"
    r"(?:edits|changes)))?)"
    r")?"
)
"""Undo is linear: it only ever acts on the latest requests, so "undo the blur" (which may not
be the latest) isn't matched and gets asked about. A count takes back (or brings back) that
many, newest first: "undo the last 3 edits", "undo twice", "redo everything"."""
_COUNT_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "twice": 2, "thrice": 3,
}  # fmt: skip


def _history_count(match: re.Match[str]) -> int | str | None:
    """1, a number, ``"all"``, or None for a count that isn't one ("undo the last few edits")."""
    if match.group("all"):
        return "all"
    word = match.group("last") or match.group("times") or match.group("word")
    if word is None:
        return 1
    count = int(word) if word.isdigit() else _COUNT_WORDS.get(word)
    return count if count else None  # "undo 0 edits" is asked about


_SPOKEN = re.compile(
    r"(?:the\s+(?:part|bit|section)\s+)?(?:where|when)\s+"
    r"(?:(?:he|she|they|i|you|we|someone|somebody)\s+)?(?:says?|said)\s+(.+)"
    r"|the\s+words?\s+(.+)"
)
"""Where words are said (F-21, words: ``find_speech``). Before ``_TOPIC``."""

_TOPIC = re.compile(
    r"(?:(?:the\s+)?(?P<which>first|second|third|fourth|fifth|last|1st|2nd|3rd|4th|5th)\s+time"
    r"\s+(?:that\s+)?"
    r"|(?:(?:all\s+)?the\s+(?:parts?|bits?|sections?)\s+)?(?:where|when)\s+)"
    r"(?:(?:he|she|they|i|you|we|someone|somebody|people)"
    r"(?:'s|'re|'m|\s+(?:is|are|was|were|am))?\s+)?"
    r"(?:(?:talks?|talked|talking|speaks?|spoke|speaking)\s+about|discuss(?:es|ed|ing)?)"
    r"\s+(?P<topic>.+)"
    r"|(?:all\s+)?the\s+(?:parts?|bits?|sections?)\s+about\s+(?P<about>.+)"
)
"""Where a topic is talked about (F-21: ``find_topic``): "where she talks about the weather",
"the parts about her job", "the first time he talks about money". Every stretch unless one is
picked; a time after the topic narrows where to look (see ``_topic``)."""
_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "last": -1}
_ORDINALS |= {"1st": 1, "2nd": 2, "3rd": 3, "4th": 4, "5th": 5}
# "the" / "a" / "an": what's left when the topic was only a time phrase ("talks about the last 5
# seconds"); a judge could match that to anything, so it's asked instead (#91 review).
_VAGUE_TOPICS = frozenset(
    "it that this them him her those these something stuff things the a an".split()
)
"""A topic only the conversation knows ("cut where she talks about it"): asked, not guessed."""

_EFFECTS = {"blur": "blur", "hide": "blur", "pixelate": "pixelate", "box": "box"}
_LABELS = {
    "face": "face",
    "faces": "face",
    "people": "person",
    "person": "person",
    "persons": "person",
    "everyone": "person",
    "everybody": "person",
    "license plate": "license_plate",
    "license plates": "license_plate",
    "plate": "license_plate",
    "plates": "license_plate",
}
"""Singular nouns mask every match too ("blur the face" = all faces): fail closed for privacy."""

_ON_SCREEN_SYNONYMS: dict[str, str] = {
    "puppy": "dog",
    "puppies": "dog",
    "bike": "bicycle",
    "bikes": "bicycle",
    "motorbike": "motorcycle",
    "motorbikes": "motorcycle",
    "phone": "cell phone",
    "phones": "cell phone",
    "cellphone": "cell phone",
    "cellphones": "cell phone",
    "people": "person",
    "buses": "bus",
    "plate": "license_plate",
    "plates": "license_plate",
    "licence plate": "license_plate",
    "licence plates": "license_plate",
    "license plate": "license_plate",
    "license plates": "license_plate",
}
"""Words a user says for a detector label that isn't just the label with an "s" (a plural of
a label is found by ``_ON_SCREEN_NOUNS`` below, so it isn't repeated here). No words for one
individual ("the man", "someone"): a label finds everyone with it, so those are asked about."""
_ON_SCREEN_NOUNS: dict[str, str] = {
    **{label: label for label in ON_SCREEN_LABELS},
    **{f"{label}s": label for label in ON_SCREEN_LABELS},
    **_ON_SCREEN_SYNONYMS,
}
"""Every noun a cut may name ("cut every part with the dog"), mapped to its detector label. Only
these match: an unknown noun ("cut the parts with the sunset") isn't found by a label, so it
falls through to the existing behaviour (asked about)."""
_ON_SCREEN_NOUN = (
    r"(" + "|".join(re.escape(n) for n in sorted(_ON_SCREEN_NOUNS, key=len, reverse=True)) + r")"
)
_ON_SCREEN_THING = rf"(?:an?\s+|the\s+)?{_ON_SCREEN_NOUN}"
_ON_SCREEN_SEEN = r"\s+(?:appears|is on screen|shows up)"
_ON_SCREEN = (
    # "cut every part with the dog" (also "cut out the parts with a dog": _CUT takes "out")
    re.compile(
        r"(?:(?:every|all)\s+)?(?:the\s+)?(?:parts?|bits?|scenes?|sections?|moments?)\s+"
        rf"(?:with|where|showing)\s+{_ON_SCREEN_THING}(?:{_ON_SCREEN_SEEN})?"
    ),
    # "cut wherever a dog appears"
    re.compile(rf"wherever\s+{_ON_SCREEN_THING}{_ON_SCREEN_SEEN}"),
)
"""Cuts by what's on screen (F-22), matched against the text after the verb. A noun in
``_ON_SCREEN_NOUNS`` only, so "cut the part where she talks about X" (no such noun) and "remove
the dog" (no part/wherever phrase) never reach ``find_on_screen``."""
_ON_SCREEN_PERSON = (
    r"(?:an?\s+|the\s+)?(?:person|people)\s+((?:in|wearing|with|dressed\s+in)\s+.+?)"
)
_ON_SCREEN_DESCRIBED = (
    # "cut every part with the person in red"
    re.compile(
        r"(?:(?:every|all)\s+)?(?:the\s+)?(?:parts?|bits?|scenes?|sections?|moments?)\s+"
        rf"(?:with|where|showing)\s+{_ON_SCREEN_PERSON}(?:{_ON_SCREEN_SEEN})?"
    ),
    # "cut wherever the person in red appears"
    re.compile(rf"wherever\s+{_ON_SCREEN_PERSON}{_ON_SCREEN_SEEN}"),
)
"""Cuts by a described person (F-22 with F-13): "the parts with the person in red". People only,
like masks (``_DESCRIBED``). The description is checked by ``_is_description``; anything else
("the person on the left", "the person in red from 0:10") is asked about."""


class _Steps:
    """Numbers steps s1, s2, ... across the whole request."""

    def __init__(self) -> None:
        self.calls: list[ToolCall] = []
        self._made = 0

    def add(self, tool: str, args: dict[str, Any]) -> str:
        self._made += 1
        step_id = f"s{self._made}"
        self.calls.append(ToolCall(step_id=step_id, tool=tool, args=args))
        return step_id

    def add_filter(self, tool: str, args: dict[str, Any]) -> None:
        """An audio filter step, once. ``isolate_voice`` already turns down steady noise, so
        "remove the noise and keep the voices" is one ``isolate_voice``, not a ``denoise`` too.
        Only exact repeats merge: the same literal range, the same time phrase (one shared
        ``resolve_time`` step, see ``time_arg``), or both the whole clip."""
        same = [c for c in self.calls if c.tool in ("denoise", "isolate_voice") and c.args == args]
        if any(c.tool in (tool, "isolate_voice") for c in same):
            return
        if tool == "isolate_voice":
            self.calls = [c for c in self.calls if c not in same]
        self.add(tool, args)

    def time_arg(self, phrase: TimeRange | str) -> dict[str, Any]:
        """A literal range, or a ``resolve_time`` step and a ref to it. A phrase said twice
        ("... for the first half and ... for the first half") reuses the first step, so both
        edits point at the same range and ``add_filter`` can see they repeat."""
        if isinstance(phrase, str):
            for call in self.calls:
                if call.tool == "resolve_time" and call.args == {"phrase": phrase}:
                    return ref(call.step_id)
            return ref(self.add("resolve_time", {"phrase": phrase}))
        return phrase.model_dump(exclude_none=True)


class MixedTimeError(TimeParseError):
    """Only part of a request has a time, so the time may have been meant for every part."""


_NO_TIME = object()
"""The clause has no time words: the edit applies to the whole clip."""

Matched = Literal["timed", "untimed", "keep", "history", "clips"] | None
"""Whether a clause said when (a range, or "for the whole video") or didn't; None: no match.

A request mixing both ("blur faces and mute 0:10 to 0:20") is asked about, because the time
may have been meant for every part. "keep" edits the whole timeline, so it never takes part;
neither does "history" (undo, redo), which has to be the whole request, nor "clips" (moving
or removing clips, F-62), which can't share a request with other edits either."""


def _time(rest: str) -> TimeRange | str | object | None:
    rest = rest.strip()
    return _NO_TIME if not rest else parse_time_phrase(rest)


def _time_args(when: object, steps: _Steps) -> dict[str, Any]:
    """The ``time_range`` argument, left out for the whole clip."""
    if when is _NO_TIME or when == WHOLE_CLIP:
        return {}
    return {"time_range": steps.time_arg(when)}


def _scope(when: object) -> Matched:
    return "untimed" if when is _NO_TIME else "timed"


_DESCRIBED = re.compile(
    r"(?:(except(?:\s+for)?|but(?:\s+not)?|other\s+than|apart\s+from)\s+"
    r"(?:the\s+|any\s+)?(?:person|people|one|ones)\s+)?"
    r"((?:in|wearing|with|dressed\s+in)\s+.+)"
)
"""What may follow a person noun (F-13): "in red", "wearing a hat", "except the one in red".
Only people: "faces except the person in red" needs faces linked to people, which isn't built.

No "except me" / "except mine": that's identity (F-52), not something a description can check."""

_SURE_ONLY = re.compile(
    r",?\s*(?:(?:but|and)\s+)?(?:only\s+(?:if|when)\s+(?:you(?:'re|\s+are)\s+)?(?:sure|certain)"
    r"|only\s+the\s+(?:sure|certain)\s+(?:ones|matches)"
    r"|(?:the\s+)?(?:sure|certain)\s+(?:ones|matches)\s+only"
    r"|(?:skip|not|without)\s+the\s+unsure(?:\s+ones)?)$"
)
"""The user giving up "unsure = masked" for this request, in so many words. Nothing vaguer
("only the person in red") counts: that may just be emphasis."""


def _cut_sure_only(text: str) -> tuple[str, bool]:
    """``text`` without a "only if sure" ending, and whether it had one."""
    found = _SURE_ONLY.search(text)
    return (text[: found.start()], True) if found else (text, False)


_DANGLING = frozenset(
    {"in", "with", "wearing", "dressed", "a", "an", "the", "and", "or", "of"}
    | {"from", "to", "at", "for", "until"}
)
_NOT_A_DESCRIPTION = frozenset(
    # a negation: "in red except from 0:10" would mask the opposite of what was asked
    "except but not excluding unless outside other apart "
    # someone else: a second target ("in red and the person in blue") or identity (F-52)
    "person people persons one ones everyone everybody face faces plate plates "
    "me my mine myself i him her his hers them their us our you your we he she they it "
    # where, not what they look like: positions come from the boxes, which nothing reads yet
    "video clip frame scene shot background foreground picture footage image left right "
    "middle center centre front back bottom side corner here there "
    # the effect, not the target: "with a strong blur"
    "blur blurs blurred blurring blurry pixelate pixelated pixelation pixels box boxes "
    "effect effects mask masks strength intensity "
    # how sure, not how they look: a "sure" phrase _SURE_ONLY didn't take ("if sure, in red")
    "sure certain unsure uncertain".split()
)
"""A word that means the text after the person noun isn't (only) a description of how they
look. The template declines, so the planner asks or the LLM reads it, instead of masking by a
description nobody gave."""


def _is_description(description: str) -> bool:
    """Whether ``description`` ("in red", "wearing a hat") is only about how someone looks, so a
    judge can check it. Masks (``_described``) and cuts (``_cut_on_screen``) take the same ones."""
    words = [w for w in (word.strip(",") for word in description.split()) if w]
    if len(words) < 2 or words[-1] in _DANGLING:
        return False  # "with the" before a time, or "in" alone: nothing to look for
    # A second time ("... from 0:10 to 0:20 and from 0:30"), a place, an effect: not a look.
    return not (set(words) & _NOT_A_DESCRIPTION or _TIME_WORDS.search(description))


def _described(
    rest: str, verb: str, steps: _Steps, *, sure_by_default: bool = False
) -> tuple[str, object, bool] | None:
    """Split "in red from 0:10 to 0:20" into a ``find_by_description`` step, its time, and
    whether the mask should follow the target (``add_mask``'s ``while_tracked``).

    The time is the longest ending that reads as a time phrase; the description is what's
    before it, kept in the user's words for whatever checks it. One described target is
    followed; "everyone except ..." hides bystanders, so their masks hold for the whole range.
    """
    match = _DESCRIBED.fullmatch(rest.strip())
    if match is None:
        return None
    exclude, text = match.groups()
    # "Only if sure" may come after the time ("in red from 0:10 to 0:20, only if sure") or
    # before it ("in red only if sure from 0:10 to 0:20"), so look for it on both sides of the
    # time split. Left in the description, it would make every judge unsure and mask everyone.
    text, sure_only = _cut_sure_only(text)
    words = text.split()
    when: object = _NO_TIME
    for i in range(1, len(words)):
        found = parse_time_phrase(" ".join(words[i:]))
        if found is not None:
            words, when = words[:i], found
            break
    if when is not _NO_TIME:
        rest, before_time = _cut_sure_only(" ".join(words).rstrip(" ,"))
        words, sure_only = rest.split(), sure_only or before_time
    description = " ".join(words).strip(" ,")  # the user's words, commas inside included
    if not _is_description(description):
        return None
    words = [w for w in (word.strip(",") for word in words) if w]
    if verb.endswith("box") and words == ["in", "black"]:
        return None  # "box everyone in black": a black box, or the people in black?
    if exclude and sure_only:
        return None  # sure of what: who to leave out, or who to hide? Ask.
    args: dict[str, Any] = {"label": "person", "description": description}
    if exclude:
        args["exclude"] = True
    if sure_only or (sure_by_default and not exclude):
        args["unsure"] = "leave"
    return steps.add("find_by_description", args), when, not exclude


def _mask(match: re.Match[str], steps: _Steps) -> Matched:
    verb, noun, rest = match.groups()
    when = _time(rest)
    follow = False
    if when is None:
        described = _described(rest, verb, steps) if _LABELS[noun] == "person" else None
        if described is None:
            return None
        targets, when, follow = described
    else:
        targets = steps.add("find_objects", {"label": _LABELS[noun]})
        # Each found target is masked while it's tracked (plus the hold either side), not the
        # whole clip: otherwise every track's last box stays on screen after it ends, and with
        # one track per face fragment the picture fills with masks over nothing. The benchmark's
        # exposure counts a target only while its track exists, so it measures exactly this.
        follow = True
    args: dict[str, Any] = {
        "targets": ref(targets),
        "effect": {"type": _EFFECTS[verb.replace("black", "").strip()]},
        **_time_args(when, steps),
    }
    if follow:
        args["while_tracked"] = True
    steps.add("add_mask", args)
    return _scope(when)


_TIME_WORDS = re.compile(
    r"\b(?:first|last|middle|half|thirds?|whole|entire|end|minutes?|seconds?)\b|\d"
)
"""Words that may be a time ("goodbye in the last minute", "hello in the middle third", "until
the end") rather than speech. ponytail: a word list, not a parse (``parse_time_phrase`` doesn't
read "the last minute"), so "he says 3" or "says the end" is asked too; quoting the words skips
it. Add a ``within`` range to ``find_speech`` if it's too strict."""


def _spoken(rest: str, steps: _Steps, bare_words: bool = False) -> dict[str, Any] | None:
    """``{"time_range": $ref}`` to a ``find_speech`` step for "where he says X", else None.

    ``bare_words`` also takes "the word(s) X", only for mute: "remove the words on the screen"
    isn't speech, and a cut is never guessed. Unquoted words with a time word in them give
    None (asked): ``find_speech`` has no time-range argument, so the time would be searched
    for as spoken words.
    """
    match = _SPOKEN.fullmatch(rest.strip())
    if match is None or (match.group(2) and not bare_words):
        return None
    said = (match.group(1) or match.group(2)).strip()
    quoted = len(said) > 1 and said[0] == said[-1] and said[0] in "\"'"
    words = said.strip("\"' ")
    if not words or (not quoted and _TIME_WORDS.search(words)):
        return None
    return {"time_range": ref(steps.add("find_speech", {"text": words}))}


def _for_speaker(tool: str, rest: str, steps: _Steps) -> Matched:
    """``tool`` for one speaker over an optional time, or None if ``rest`` isn't "speaker N
    [time]". The id is checked against the video's diarization when the tool runs."""
    found = _speaker(rest)
    if found is None:
        return None
    speaker, rest = found
    when = _time(rest)
    if when is None:
        return None
    steps.add(tool, {"speaker": speaker} | _time_args(when, steps))
    return _scope(when)


def _topic(rest: str, steps: _Steps) -> dict[str, Any] | None:
    """``{"time_ranges": $ref}`` to a ``find_topic`` step for "where she talks about X", for
    ``cut_ranges`` or ``mute_ranges``, else None. "the first / last time ..." picks one stretch
    (``which``). A time after the topic ("about the weather in the first half") is where to
    look (``time_range``)."""
    match = _TOPIC.fullmatch(rest.strip())
    if match is None:
        return None
    split = _topic_and_time(match.group("topic") or match.group("about"))
    if split is None:
        return None
    topic, when = split
    args: dict[str, Any] = {"topic": topic, **_time_args(when, steps)}
    if match.group("which"):
        args["which"] = _ORDINALS[match.group("which")]
    return {"time_ranges": ref(steps.add("find_topic", args))}


def _topic_and_time(text: str) -> tuple[str, object] | None:
    """The topic in the user's words and the time after it (``_NO_TIME`` if none), or None.

    Unquoted, the time is the longest ending that reads as a time phrase, and a topic with a
    time word left in it is asked about ("the weather in the last minute" may be a time no
    grammar reads yet). Quoting the topic skips that check: "'his first car' after 1:00".
    """
    text = text.strip()
    if len(text) > 1 and text[0] in "\"'":
        close = text.find(text[0], 1)
        if close < 0:
            return None
        topic, when = text[1:close].strip(), _time(text[close + 1 :].strip(" ,"))
    else:
        words, when = text.split(), _NO_TIME
        for i in range(1, len(words)):
            found = parse_time_phrase(" ".join(words[i:]))
            if found is not None:
                words, when = words[:i], found
                break
        topic = " ".join(words).strip(" ,")
        if _TIME_WORDS.search(topic):
            return None
    if when is None or not topic or topic in _VAGUE_TOPICS:
        return None
    return topic, when


def _mask_pointed(match: re.Match[str], steps: _Steps) -> Matched:
    verb, rest = match.groups()
    when = _time(rest)
    if when is None:
        return None  # "blur him in red": not a time, so not this template
    targets = steps.add("selected_targets", {})
    # Like one found target, it's masked while it's on screen; add_mask keeps a hand-drawn
    # track masked over the whole range anyway (privacy fails closed).
    args: dict[str, Any] = {
        "targets": ref(targets),
        "effect": _effect(verb),
        **_time_args(when, steps),
        "while_tracked": True,
    }
    steps.add("add_mask", args)
    return _scope(when)


def _effect(verb: str) -> dict[str, str]:
    return {"type": _EFFECTS[verb.replace("black", "").strip()]}


def _rule(match: re.Match[str], steps: _Steps) -> Matched:
    """``add_rule`` for the label, over the whole clip or the time after "always ... "."""
    groups = [g for g in match.groups() if g is not None]
    verb, noun, rest = (*groups, "")[:3]
    when = _time(rest)
    if when is None:
        return None
    args = {"category": _LABELS[noun], "effect": _effect(verb), **_time_args(when, steps)}
    steps.add("add_rule", args)
    return _scope(when)


def _stop_rule(match: re.Match[str], steps: _Steps) -> Matched:
    noun = next(g for g in match.groups() if g is not None)
    steps.add("remove_rule", {"category": _LABELS[noun]})
    return "untimed"


def _mute(match: re.Match[str], steps: _Steps) -> Matched:
    if _speaker(match.group(1)) is not None:
        return _for_speaker("mute", match.group(1), steps)
    if (spoken := _spoken(match.group(1), steps, bare_words=True)) is not None:
        steps.add("mute", spoken)
        return "timed"
    if (topic := _topic(match.group(1), steps)) is not None:
        steps.add("mute_ranges", topic)
        return "timed"
    when = _time(match.group(1))
    if when is None:
        return None
    steps.add("mute", _time_args(when, steps))
    return _scope(when)


def _unmute(match: re.Match[str], steps: _Steps) -> Matched:
    if _speaker(match.group(1)) is not None:
        return _for_speaker("unmute", match.group(1), steps)
    when = _time(match.group(1))
    if when is None:
        return None
    steps.add("unmute", _time_args(when, steps))
    return _scope(when)


def _denoise(match: re.Match[str], steps: _Steps) -> Matched:
    verb, rest = match.groups()
    when = _time(rest)
    if when is None:
        return None
    if verb in ("cut", "delete") and when is not _NO_TIME and when != WHOLE_CLIP:
        return None  # cut that part out, or filter it? Ask.
    steps.add_filter("denoise", _time_args(when, steps))
    return _scope(when)


def _sounds(match: re.Match[str], steps: _Steps) -> Matched:
    verb, sounds, rest = match.groups()
    when = _time(rest)
    if when is None:
        return None
    if verb in ("cut", "delete") and when is not _NO_TIME and when != WHOLE_CLIP:
        return None  # cut that part out, or filter it? Ask.
    # "background sounds" may be anything, so it gets the filter that covers short sounds too.
    clicks = not CLICK_WORDS.isdisjoint(re.findall(r"[a-z]+", sounds)) or bool(
        re.search(r"\bbackground\s+sounds?\b", sounds)
    )
    steps.add_filter("isolate_voice" if clicks else "denoise", _time_args(when, steps))
    return _scope(when)


def _isolate(match: re.Match[str], steps: _Steps) -> Matched:
    said_keep = match.group(1) is None and match.group(2) is None
    when = _time(match.group(3))
    if when is None:
        return None
    if said_keep and when is not _NO_TIME and when != WHOLE_CLIP:
        return None  # "keep only the dialogue from 0:30 to 1:00" may mean keep only that part
    steps.add_filter("isolate_voice", _time_args(when, steps))
    return _scope(when)


def _cut_on_screen(rest: str, steps: _Steps) -> Matched:
    """``find_on_screen`` then ``cut_ranges`` on its ``$ref``, for "every part with the dog"."""
    for pattern in _ON_SCREEN:
        if match := pattern.fullmatch(rest.strip()):
            find = steps.add("find_on_screen", {"label": _ON_SCREEN_NOUNS[match.group(1)]})
            steps.add("cut_ranges", {"time_ranges": ref(find)})
            return "timed"
    for pattern in _ON_SCREEN_DESCRIBED:
        if match := pattern.fullmatch(rest.strip()):
            # A cut only ever takes sure matches, so "only if sure" adds nothing: drop it.
            description = _cut_sure_only(match.group(1))[0].strip(" ,")
            if not _is_description(description):
                return None
            args = {"label": "person", "description": description}
            find = steps.add("find_on_screen", args)
            steps.add("cut_ranges", {"time_ranges": ref(find)})
            return "timed"
    return None


def _cut(match: re.Match[str], steps: _Steps) -> Matched:
    if (spoken := _spoken(match.group(1), steps)) is not None:
        steps.add("cut_range", spoken)
        return "timed"
    if (on_screen := _cut_on_screen(match.group(1), steps)) is not None:
        return on_screen
    if (topic := _topic(match.group(1), steps)) is not None:
        steps.add("cut_ranges", topic)
        return "timed"
    when = _time(match.group(1))
    if when is None or when is _NO_TIME or when == WHOLE_CLIP:  # never guess what to cut
        return None
    steps.add("cut_range", {"time_range": steps.time_arg(when)})
    return "timed"


# --- "cut the silences" (F-23) -----------------------------------------------------------

_QUIET_THING = r"(?:parts?|bits?|sections?|moments?|stretch(?:es)?|spots?|gaps?|pauses?)"
_SILENCE_NUMBER = r"(\d+(?:\.\d+)?|half an?|an?|one|two|three|four|five|six|seven|eight|nine|ten)"
_SILENCE_SECONDS = rf"{_SILENCE_NUMBER}\s*(?:seconds?|secs?|s)\b"
_SILENCE = re.compile(
    r"(?:cut|remove|delete|trim|get rid of|take out|skip|drop)(?:\s+out)?\s+"
    r"(?:(?:all|every)\s+(?:of\s+)?)?(?:the\s+)?"
    r"(?:(?:(?:long|awkward|empty)\s+)?(?:silences?|pauses?|dead\s+(?:air|space)"
    rf"|(?:silent|quiet)\s+{_QUIET_THING})"
    r"|gaps\s+in\s+the\s+(?:audio|speech|conversation|talking)"
    r"|(?:(?:parts?|bits?|moments?)\s+)?(?:where|wherever|when)\s+(?:nobody|no\s+one)\s+(?:is\s+)?"
    r"(?:talk(?:s|ing)|speak(?:s|ing)|says\s+anything|saying\s+anything))"
    r"(?:\s+(?:that\s+are\s+|which\s+are\s+|that\s+last\s+)?(?:longer\s+than|over|more\s+than"
    rf"|above|at\s+least|of\s+(?:more\s+than|over|at\s+least))\s+{_SILENCE_SECONDS}(?:\s+long)?"
    rf"|\s+(?:of\s+)?{_SILENCE_SECONDS}\s+or\s+(?:longer|more))?"
    r"(.*)"
)
"""Cuts where nobody is heard: "cut the silences", "remove the dead air", "cut the pauses longer
than 2 seconds", "trim the silent parts in the first half". ``find_silences`` then ``cut_ranges``,
so it is always previewed. "trim" is fine here: trimming silence only ever means cutting it.
Bare "gaps" isn't taken ("remove the gaps between clips" is about something else)."""
_SILENCE_WORDS = {"half a": 0.5, "half an": 0.5, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3}
_SILENCE_WORDS |= {"four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}


def _silences(match: re.Match[str], steps: _Steps) -> Matched:
    said = match.group(1) or match.group(2)
    args: dict[str, Any] = {}
    if said is not None:
        seconds = float(_SILENCE_WORDS.get(said, 0) or said)
        if not 0.2 <= seconds <= 600:  # find_silences' bounds: asked about, never clamped
            return None
        args["min_seconds"] = seconds
    when = _time(match.group(3))
    if when is None:
        return None
    args |= _time_args(when, steps)
    find = steps.add("find_silences", args)
    steps.add("cut_ranges", {"time_ranges": ref(find)})
    # Untimed like "blur faces": "cut the silences and blur faces" needs no time question.
    return _scope(when)


def _keep(match: re.Match[str], steps: _Steps) -> Matched:
    when = _time(match.group(1))
    if when is None or when is _NO_TIME or when == WHOLE_CLIP:  # never guess what to keep
        return None
    steps.add("keep_range", {"time_range": steps.time_arg(when)})
    return "keep"


def _history(match: re.Match[str], steps: _Steps) -> Matched:
    count = _history_count(match)
    if count is None:
        return None
    steps.add(match.group(1), {} if count == 1 else {"count": count})
    return "history"


# --- Clips (F-62): "move clip 2 to the start", "swap clips 1 and 3", "remove the last clip" ---

_CLIP_WORD = (
    rf"(?:the\s+)?(?:{'|'.join(_CLIP_ORDINALS)}|last|\d+(?:st|nd|rd|th)?)(?:\s+(?:clip|video|one))?"
    r"|clip\s+(?:#|number\s+)?\d+"
)
"""A clip as a request names it: "clip 2", "the second clip", "the last one", and in "swap
clips 1 and 3" or "after the third" a bare number or ordinal."""
_CLIP_REF = _CLIP.pattern
"""A clip named in full ("clip 2", "the second clip", "the last clip"), as ``resolve_time``
reads it, for the clip being moved or removed."""

_MOVE_CLIP = re.compile(rf"(?:move|put|place)\s+(?P<clip>{_CLIP_REF})\s+(?P<where>.+)")
_MAKE_CLIP = re.compile(
    rf"make\s+(?P<clip>{_CLIP_REF})\s+(?:the\s+)?(?P<where>first|last)(?:\s+(?:clip|one|video))?"
)
_SWAP_CLIPS = re.compile(
    rf"(?:swap|switch|exchange)\s+(?:(?:the\s+)?clips\s+)?({_CLIP_WORD})\s+(?:and|with)\s+"
    rf"({_CLIP_WORD})(?:\s+clips)?(?:\s+around)?"
)
_REMOVE_VERBS = r"(?:remove|delete|take\s+out|drop|get\s+rid\s+of|throw\s+out)"
_FROM_PROJECT = r"(?:\s+(?:from|out\s+of)\s+(?:the\s+)?(?:project|video|timeline|edit))?"
_REMOVE_CLIP = re.compile(rf"{_REMOVE_VERBS}\s+(?P<clip>{_CLIP_REF}){_FROM_PROJECT}")
_REMOVE_CLIPS = re.compile(rf"{_REMOVE_VERBS}\s+clips\s+(\d+)\s+and\s+(\d+){_FROM_PROJECT}")
"""Not "cut": "cut the second clip" cuts that clip's footage (a cut, as before F-62's clip
tools), while "remove" / "delete" takes the clip out of the project."""

_START = re.compile(
    r"(?:to\s+(?:the\s+)?(?:start|beginning|front)|at\s+the\s+(?:start|beginning|front)"
    r"|(?:to\s+)?first|to\s+(?:the\s+)?first\s+(?:place|position|spot|slot))"
)
_END = re.compile(
    r"(?:to\s+the\s+(?:end|back)|at\s+the\s+(?:end|back)|(?:to\s+)?last"
    r"|to\s+(?:the\s+)?last\s+(?:place|position|spot|slot))"
)
_PLACE = re.compile(
    r"(?:to|in(?:to)?)\s+(?:(?:place|position|spot|slot)\s+(?:#|number\s+)?(\d+)"
    rf"|(?:the\s+)?({'|'.join(_CLIP_ORDINALS)}|\d+(?:st|nd|rd|th))\s+(?:place|position|spot|slot))"
)
_NEXT_TO = re.compile(rf"(before|in\s+front\s+of|after|behind)\s+({_CLIP_WORD})")


def _clip_word(text: str) -> int | None:
    """The clip ``text`` names, from 1, or -1 for the last; None if it names none (or clip 0)."""
    text = re.sub(r"^the\s+", "", text.strip())
    if match := _CLIP.fullmatch(text):
        number = clip_number(match)
        return -1 if number is None else number or None
    word = re.sub(r"\s+(?:clip|video|one)$", "", text)
    if word == "last":
        return -1
    if word in _CLIP_ORDINALS:
        return _CLIP_ORDINALS[word]
    if match := re.fullmatch(r"(\d+)(?:st|nd|rd|th)?", word):
        return int(match.group(1)) or None
    return None


def _ordinal(word: str) -> int:
    return _CLIP_ORDINALS.get(word) or int(re.sub(r"\D", "", word))


def _clip_place(clip: int, where: str) -> int | None:
    """Where "move clip ``clip`` ``where``" puts it, from 1 (-1: the end), in the order after
    the move; None if ``where`` isn't a place or says nothing ("before itself")."""
    where = where.strip()
    if _START.fullmatch(where):
        return 1
    if _END.fullmatch(where):
        return -1
    if match := _PLACE.fullmatch(where):
        return int(match.group(1)) if match.group(1) else _ordinal(match.group(2))
    match = _NEXT_TO.fullmatch(where)
    other = _clip_word(match.group(2)) if match else None
    if match is None or other is None or other == clip:
        return None
    after = match.group(1) in ("after", "behind")
    if other == -1:  # next to the last clip
        return -1 if after else -2
    # Taking a clip out from before ``other`` moves ``other`` one place earlier. The last clip
    # (-1) is always after it.
    earlier = clip != -1 and clip < other
    if after:
        return other if earlier else other + 1
    return other - 1 if earlier else other


def _move_clip(match: re.Match[str], steps: _Steps) -> Matched:
    clip = _clip_word(match.group("clip"))
    index = None if clip is None else _clip_place(clip, match.group("where"))
    if clip is None or not index:
        return None
    steps.add("move_clip", {"clip": clip, "index": index})
    return "clips"


def _make_clip(match: re.Match[str], steps: _Steps) -> Matched:
    clip = _clip_word(match.group("clip"))
    if clip is None:
        return None
    steps.add("move_clip", {"clip": clip, "index": 1 if match.group("where") == "first" else -1})
    return "clips"


def _swap_clips(match: re.Match[str], steps: _Steps) -> Matched:
    """Two moves, each counting the clips as they were before the request: "swap clips 1 and
    3" is clip 3 to place 1, then clip 1 to place 3. Neighbours are swapped by the first move,
    so the second finds its clip in place and writes nothing."""
    a, b = _clip_word(match.group(1)), _clip_word(match.group(2))
    if a is None or b is None or a == b:
        return None
    # The last clip (-1) comes after any other; between two numbers, the larger.
    first, second = (b, a) if a == -1 or (b != -1 and a > b) else (a, b)
    steps.add("move_clip", {"clip": second, "index": first})
    steps.add("move_clip", {"clip": first, "index": second})
    return "clips"


def _remove_clip(match: re.Match[str], steps: _Steps) -> Matched:
    clip = _clip_word(match.group("clip"))
    if clip is None:
        return None
    steps.add("remove_clip", {"clip": clip})
    return "clips"


def _remove_clips(match: re.Match[str], steps: _Steps) -> Matched:
    """ "remove clips 2 and 3": both numbers count the clips as they were before the request."""
    a, b = int(match.group(1)), int(match.group(2))
    if not a or not b or a == b:
        return None
    steps.add("remove_clip", {"clip": a})
    steps.add("remove_clip", {"clip": b})
    return "clips"


class SeparateClipChange(ValueError):
    """A request that moves or removes clips and also makes another edit: asked about, since
    the other edit's times would be read in the old clip order (``plan.mixes_clips``)."""


SEPARATE_CLIP_CHANGE = (
    "Moving or removing a clip moves every time after it, so please send that on its own, then "
    "the other edit: for example 'move clip 2 to the start', then 'mute the first 5 seconds'."
)


_ADD_CLIP = re.compile(
    r"(?:add|insert|append|attach|upload|import)\s+"
    r"(?:(?:a\s+new|another|one\s+more|an?|the|this|my|new|more)\s+)?"
    r"(?:clips?|videos?|files?|photos?|pictures?|images?)"
    r"(?:\s+(?:to|at|after|before|in|into|from|of|between|here|there)\b.*)?"
)
"""Adding a clip needs its file, which a chat message doesn't carry: the planner says where to
add it (the Clips lane) instead of planning anything. Only the clip itself as the object: "add a
video filter" is something else."""

_VAGUE_CLIP = re.compile(
    r"(?:move|put|place)\s+(?:the|this|that|a)\s+(?:clip|video)\b.*"
    rf"|{_REMOVE_VERBS}\s+(?:the|this|that|a)\s+clip"
    r"|(?:swap|switch|exchange|reorder|rearrange|shuffle)\s+(?:the\s+)?(?:two\s+)?(?:clips|videos)"
    r"(?:\s+around)?"
)
"""Moving or removing "the clip" without saying which: asked, never guessed."""


def is_add_clip(text: str) -> bool:
    """Whether ``text`` asks to add a clip to the project (F-62)."""
    return bool(_ADD_CLIP.fullmatch(normalize(text)))


def is_vague_clip_change(text: str) -> bool:
    """Whether ``text`` moves or removes a clip without saying which (F-62)."""
    return bool(_VAGUE_CLIP.fullmatch(normalize(text)))


# --- Background (F-63): everything but the people ------------------------------------------

_BG = r"(?:the\s+|my\s+|this\s+)?(?:back\s?ground|bg)"
_COLOR = r"(" + "|".join(sorted(BACKGROUND_COLORS, key=len, reverse=True)) + r")"
_SOLID = r"(?:(?:a|an|plain|solid|flat|pure|just)\s+)*"
_COLOR_TAIL = r"(?:\s+(?:screen|colou?r|background|one))?"
_BG_BLUR = (
    re.compile(rf"(?:blur|soften|defocus)(?:\s+out)?\s+{_BG}\b(.*)"),
    re.compile(rf"(?:make|turn)\s+{_BG}\s+(?:blurry|blurred|out of focus|soft)\b(.*)"),
)
_BG_BLACK = (
    re.compile(rf"(?:black\s*out|blacken)\s+{_BG}\b(.*)"),
    re.compile(rf"(?:make|turn|paint)\s+{_BG}\s+(?:all\s+)?black\b(.*)"),
)
_BG_COLOR = (
    re.compile(
        rf"(?:replace|swap|change|fill)\s+{_BG}\s+(?:with|for|to)\s+{_SOLID}{_COLOR}"
        rf"{_COLOR_TAIL}\b(.*)"
    ),
    re.compile(
        rf"(?:make|turn|paint|colou?r)\s+{_BG}\s+(?:all\s+)?{_SOLID}{_COLOR}{_COLOR_TAIL}\b(.*)"
    ),
    re.compile(
        rf"(?:put|use)\s+{_SOLID}{_COLOR}\s+(?:screen|background)\s+behind\s+"
        r"(?:me|us|them|him|her|everyone|everybody|(?:the\s+)?(?:people|person|speaker))\b(.*)"
    ),
)
_BG_RESTORE = (
    re.compile(rf"(?:unblur|restore|reset|bring\s+back)\s+{_BG}\b(.*)"),
    re.compile(
        rf"(?:remove|undo|take\s+off|turn\s+off|get\s+rid\s+of)\s+{_BG}\s+"
        r"(?:blur|colou?r|change|effect|edit)\b(.*)"
    ),
    re.compile(rf"stop\s+(?:blurring|changing|colou?ring)\s+{_BG}\b(.*)"),
)
"""Background edits (F-63): blur it, black it out, or replace it with a colour; the people stay
as they are. A time after it works like a mask's ("for the first 10 seconds"). "Remove the
background noise" stays audio (``_DENOISE``): restoring needs blur / colour / change after
"background". "Remove the people in the background" (F-16, ``is_background_people``) isn't
one of these."""


def _change_background(args: dict[str, Any], rest: str, steps: _Steps) -> Matched:
    when = _time(rest)
    if when is None:
        return None
    steps.add("change_background", {**args, **_time_args(when, steps)})
    return _scope(when)


def _bg_blur(match: re.Match[str], steps: _Steps) -> Matched:
    return _change_background({"effect": "blur"}, match.group(1), steps)


def _bg_black(match: re.Match[str], steps: _Steps) -> Matched:
    args = {"effect": "color", "color": BACKGROUND_COLORS["black"]}
    return _change_background(args, match.group(1), steps)


def _bg_color(match: re.Match[str], steps: _Steps) -> Matched:
    color, rest = match.groups()
    args = {"effect": "color", "color": BACKGROUND_COLORS[color]}
    return _change_background(args, rest, steps)


# --- Removing people (F-16): "remove the man in red", "erase him" -------------------------------

_REMOVE_VERB = r"(?:remove|erase|delete|get\s+rid\s+of|take\s+out|edit\s+out|paint\s+out)"
_REMOVE_PEOPLE = re.compile(
    rf"{_REMOVE_VERB}\s+(?:all\s+(?:of\s+)?(?:the\s+)?|the\s+|every\s+)?"
    r"(people|persons|everyone|everybody)\b(.*)"
)
"""Every person ("remove the people", "erase everyone from 0:10 to 0:20"), or the ones a
description picks ("remove the people in red", "remove everyone except the person in red"),
like ``_MASK`` for people. "The people in the background" is no description (the word
"background" says where, not how they look), so it's asked about (``is_background_people``)."""
_REMOVE_ONE = re.compile(
    rf"{_REMOVE_VERB}\s+(?:the|that|this|a)\s+"
    r"(?:person|man|woman|guy|girl|boy|lady|kid|child)\s+((?:in|wearing|with|dressed\s+in)\s+.+)"
)
"""One described person: "remove the man in red", "erase the woman wearing a hat after 0:30".
Only with a description: "remove the man" could be anyone, so it's asked about."""
_REMOVE_POINTED = re.compile(rf"{_REMOVE_VERB}\s+(?:{_POINTED})\b(.*)")
"""What the user pointed at (F-66): "erase him", "remove this", "get rid of the selected one".
Planned only with a selection, like ``_MASK_POINTED``; without one the planner asks to point."""

_BACKGROUND_PEOPLE = re.compile(
    rf"{_REMOVE_VERB}\s+(?:all\s+(?:of\s+)?)?(?:the\s+|those\s+)?(?:"
    r"(?:background|other)\s+(?:people|persons|person|folks|crowd|ones|passers-?by)"
    r"|(?:people|persons|person|everyone|everybody|anyone|anybody|folks|ones|crowd|passers-?by)"
    r"\s+(?:(?:in|at)\s+the\s+(?:back(?:ground)?|distance)|behind\s+(?:me|us|him|her|them)"
    r"|walking\s+(?:by|past))"
    r")(?:\s.*)?"
)
"""Removing "the people in the background": nothing yet says who the main person is (no notion
of the largest or the speaker on screen), so who's background would be a guess. Asked about."""


def is_background_people(text: str) -> bool:
    """Whether ``text`` asks to remove "the people in the background" (F-16)."""
    return bool(_BACKGROUND_PEOPLE.fullmatch(normalize(text)))


def _remove(targets: str, when: object, follow: bool, steps: _Steps) -> Matched:
    args: dict[str, Any] = {
        "targets": ref(targets),
        "effect": {"type": "remove"},
        **_time_args(when, steps),
    }
    if follow:
        args["while_tracked"] = True
    steps.add("add_mask", args)
    return _scope(when)


def _remove_people(match: re.Match[str], steps: _Steps) -> Matched:
    _, rest = match.groups()
    when = _time(rest)
    if when is not None:
        # Each one while they're tracked, as for "blur people".
        return _remove(steps.add("find_objects", {"label": "person"}), when, True, steps)
    described = _described(rest, "remove", steps, sure_by_default=True)
    if described is None:
        return None
    targets, when, follow = described
    return _remove(targets, when, follow, steps)


def _remove_one(match: re.Match[str], steps: _Steps) -> Matched:
    # Sure matches only: removing is an edit, not a privacy mask, and a judge that is unsure
    # about most people (llava:7b on a real street clip, 2026-12-04) erased 30 of them.
    described = _described(match.group(1), "remove", steps, sure_by_default=True)
    if described is None:
        return None
    targets, when, follow = described
    return _remove(targets, when, follow, steps)


def _remove_pointed(match: re.Match[str], steps: _Steps) -> Matched:
    when = _time(match.group(1))
    if when is None:
        return None  # "remove this clip", "remove it from the timeline": not a time
    return _remove(steps.add("selected_targets", {}), when, True, steps)


def _points_to_remove(clause: str) -> bool:
    """ "erase him", "remove this after 0:30": a removal of what the user points at."""
    match = _REMOVE_POINTED.fullmatch(clause)
    if match is None:
        return False
    try:
        return _time(match.group(1)) is not None
    except TimeParseError:
        return True  # it points at someone; the time gets asked about once they have


def _bg_restore(match: re.Match[str], steps: _Steps) -> Matched:
    when = _time(match.group(1))
    if when is None:
        return None
    steps.add("restore_background", _time_args(when, steps))
    return _scope(when)


_TEMPLATES: tuple[tuple[re.Pattern[str], Callable[[re.Match[str], _Steps], Matched]], ...] = (
    (_MOVE_CLIP, _move_clip),
    (_MAKE_CLIP, _make_clip),
    (_SWAP_CLIPS, _swap_clips),
    (_REMOVE_CLIP, _remove_clip),
    (_REMOVE_CLIPS, _remove_clips),
    *((p, _bg_blur) for p in _BG_BLUR),
    *((p, _bg_black) for p in _BG_BLACK),
    *((p, _bg_color) for p in _BG_COLOR),
    *((p, _bg_restore) for p in _BG_RESTORE),
    (_REMOVE_PEOPLE, _remove_people),
    (_REMOVE_ONE, _remove_one),
    (_RULE_ALWAYS, _rule),
    (_RULE_FROM_NOW, _rule),
    (_RULE_WHENEVER, _rule),
    (_RULE_STOP, _stop_rule),
    (_MASK, _mask),
    (_MUTE, _mute),
    (_UNMUTE, _unmute),
    (_SOUNDS, _sounds),
    (_ISOLATE, _isolate),
    (_DENOISE, _denoise),
    (_SILENCE, _silences),
    (_CUT, _cut),
    (_KEEP, _keep),
    (_HISTORY, _history),
)


_POLITE_START = re.compile(r"^(?:(?:please|can you|could you|would you|pls)\s+)+")
_POLITE_END = re.compile(r"(?:,?\s+(?:please|pls|thanks|thank you))+$")
# "cut where he says thanks": the polite word is the word to find, not politeness.
_SAID_LAST = re.compile(r"\b(?:says?|said|saying)\s+(?:please|pls|thanks|thank you)$")


def normalize(text: str) -> str:
    """Lowercase, single spaces, and no polite words or end punctuation around the request."""
    text = re.sub(r"\s+", " ", text.strip().lower())
    text = re.sub(r"[.!?]+$", "", text)
    if not _SAID_LAST.search(text):
        text = _POLITE_END.sub("", text)
    return re.sub(r"[,.!?]+$", "", _POLITE_START.sub("", text))


def parse(text: str, selected: bool = False) -> Plan | None:
    """A plan if every clause of ``text`` matches a template, else None.

    Raises ``TimeParseError`` when a template matches but its time can't be used (e.g. a
    backwards range), so the planner can ask about that specifically, and
    ``SeparateClipChange`` for a clip change next to another edit. ``selected``: the user
    pointed at something with this request (F-66); without it, "blur this" gives None.
    """
    text = normalize(text)
    if not text:
        return None
    # "from now on, blur every face" is one clause: don't let the comma split it.
    text = re.sub(r"^from now on,\s*", "from now on ", text)
    steps = _Steps()
    scopes: set[Matched] = set()
    for clause in _CLAUSE_SPLIT.split(text):
        scope = _parse_clause(clause, steps, selected)
        if scope is None:
            return None
        scopes.add(scope)
    if too_many_keeps(steps.calls):
        return None  # asked about; validate_plan would refuse it too
    if mixes_history(steps.calls):
        return None  # "undo and blur faces": two requests, so asked about
    if mixes_clips(steps.calls):
        raise SeparateClipChange(SEPARATE_CLIP_CHANGE)
    if {"untimed", "timed"} <= scopes:
        raise MixedTimeError(
            "Only part of that request has a time. Should the rest cover the whole video, or "
            "the same time? Say it for each part, like 'blur faces for the whole video and "
            "mute 0:10 to 0:20'."
        )
    return Plan(calls=tuple(steps.calls))


def points_at_something(text: str) -> bool:
    """Whether a clause of ``text`` masks or removes "this" / "him" / "the selected one"
    (F-66, F-16)."""
    text = re.sub(r"^from now on,\s*", "from now on ", normalize(text))
    return any(
        _MASK_POINTED.fullmatch(clause) or _points_to_remove(clause)
        for clause in _CLAUSE_SPLIT.split(text)
    )


def _parse_clause(clause: str, steps: _Steps, selected: bool = False) -> Matched:
    if selected and (pointed := _MASK_POINTED.fullmatch(clause)):
        return _mask_pointed(pointed, steps)
    if selected and (pointed := _REMOVE_POINTED.fullmatch(clause)):
        return _remove_pointed(pointed, steps)
    for pattern, build in _TEMPLATES:
        if match := pattern.fullmatch(clause):
            return build(match, steps)
    return None
