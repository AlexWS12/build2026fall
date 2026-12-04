"""Keep one speaker, mute the rest (F-34 phase B): "keep only the main speaker", "mute everyone
except speaker 1".

Built from what F-32 already has, with no new tool: the request becomes one ``mute`` call per
other speaker of the video's diarization, so it's one request (one undo step) and the renderer,
the player and the export's "also silenced" line treat it like any "mute speaker N".

The planner can't see the voices, so who to keep comes from the speaker turns:
- **The main speaker** is the one with the most talk time over the whole video. When the top
  speakers are too close to call (``TOO_CLOSE``), the user is asked which one.
- **A numbered speaker** ("speaker 1") is kept as named; an id the video lacks is asked about.
- **A description** ("her voice", "the host") is asked about: nothing maps voices to people.

Fail safe: no turns yet, a single speaker, or a time phrase ("... for the first half") get a
question and write nothing. Where the kept speaker talks over someone else, that time is muted
too (F-32: a speaker mute silences overlapped speech), and the reply says how much.

Only the turns are read here, so this module needs no media or model code at import time.
"""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic import Field

from vibe.agent.plan import Clarify, Plan, ToolCall
from vibe.agent.templates import normalize, speakers_named

if TYPE_CHECKING:
    from vibe.modules.diarize import Diarization

TOO_CLOSE_SECONDS = 0.5
TOO_CLOSE_SHARE = 0.05
"""Two speakers whose talk times differ by less than the larger of these (seconds, or a share
of the top speaker's time) are too close to call: the user picks. Diarization turns are rough
(F-32), so a 0.2 s lead isn't a main speaker."""

NO_SPEAKERS = "no speaker turns"
NO_SPEAKERS_QUESTION = (
    "I don't know who speaks when in this video yet, so I can't tell the speakers apart. "
    "Speaker turns come from diarizing the video, which runs from the command line for now "
    "(`uv run python -m vibe.modules.diarize <video>` in backend/), then ask again. "
    "Meanwhile, 'mute 0:10 to 0:20' silences everyone in that part."
)

DESCRIBED = "keeps a person by description, not a speaker number"
DESCRIBED_QUESTION = (
    "I can't tell whose voice is whose from a description: speakers are numbered in the order "
    "they first talk. Say 'mute everyone except speaker 1' (or speaker 2, …), or 'keep only "
    "the main speaker' to keep whoever talks the most."
)

TIMED = "keeps one speaker over part of the video"
TIMED_QUESTION = (
    "I can keep one speaker over the whole video, as a request of its own: say 'keep only the "
    "main speaker' or 'mute everyone except speaker 1'. For part of the video, mute the others "
    "there by number, like 'mute speaker 2 from 0:10 to 0:20'."
)

_NUMBERS = "one|two|three|four|five|six|seven|eight|nine|ten"
_MAIN = (
    r"(?:the\s+)?(?:main|primary|dominant|principal|lead)\s+(?:speaker|voice|talker)"
    r"|(?:the\s+)?(?:person|one|speaker|voice)\s+(?:who|that)\s+(?:talks|speaks)\s+(?:the\s+)?most"
    r"|whoever\s+(?:talks|speaks)\s+(?:the\s+)?most"
)
_NUMBERED = rf"(?:the\s+)?speaker\s+(?:number\s+|#\s*)?(?:[1-9][0-9]*|{_NUMBERS})|s[1-9][0-9]*"
_PERSON = (
    r"(?:him|her|them|his|hers|theirs|mine|me"
    r"|(?:the|that|this)\s+(?:[a-z]+\s+)?(?:man|woman|guy|girl|boy|lady|person|host|guest|"
    r"interviewer|interviewee|narrator|kid|child|dude))"
)
_TARGET = (
    rf"(?:(?P<main>{_MAIN})|(?P<numbered>{_NUMBERED})|(?P<person>{_PERSON}))"
    r"(?:['’]s)?(?P<voice>\s+(?:own\s+)?(?:voice|audio|speech|talking|sound))?"
)
_OTHERS = (
    r"(?:everyone|everybody|all\s+(?:of\s+)?(?:the\s+)?(?:other\s+)?(?:speakers|voices|others)"
    r"|(?:the\s+)?other\s+(?:speakers|voices)|the\s+others|every\s+other\s+(?:speaker|voice))"
    r"(?:\s+else)?"
)
_EXCEPT = r"(?:except(?:\s+for)?|but|other\s+than|apart\s+from|besides|save\s+for)"
_NOT = r"(?:who|that)\s+(?:is\s+not|isn['’]?t)|who['’]s\s+not|not"
_KEEP_ONE = (
    re.compile(
        rf"(?:(?:only|just)\s+keep|keep\s+(?:only|just))\s+{_TARGET}(?:\s+only)?\b(?P<rest>.*)"
    ),
    re.compile(rf"keep\s+{_TARGET}\s+only\b(?P<rest>.*)"),
    _MUTE_OTHERS := re.compile(
        rf"(?:mute|silence)\s+{_OTHERS}\s+(?:{_EXCEPT}|{_NOT})\s+{_TARGET}\b(?P<rest>.*)"
    ),
)
"""The request on its own: keep one speaker (only / just), or mute everyone except one. Then
``rest`` is what follows, which may only say "for the whole video"."""

_VOICE = re.compile(r"\b(?:voice|audio|speech|talking|sound)\b")
"""A keep request about a described person is about their voice only when it says so."""

_WHOLE_VIDEO = re.compile(
    r"\s*(?:(?:for|in|over|throughout)\s+(?:the\s+)?(?:whole|entire|full)\s+(?:video|clip)"
    r"|throughout|everywhere)?\s*"
)


@dataclass(frozen=True)
class KeepSpeaker:
    """A request to keep one speaker's voice and mute every other speaker."""

    speaker: str | None
    """The id the user named ("speaker 1" is ``S1``), or None for the main speaker."""


class KeepSpeakerPlan(Plan):
    """A plan that mutes every speaker but ``kept``. A ``Plan``, so it validates and runs like
    any other; the extra fields only shape the chat's reply (``describe``)."""

    kept: str = Field(description='The speaker left audible, e.g. "S1".')
    lead: str = Field(description='How they were picked: "Speaker 1 talks the most (42 s)".')
    overlap_seconds: float = Field(
        ge=0, description="How long someone else talks at the same time as the kept speaker."
    )


def keep_speaker_request(text: str) -> KeepSpeaker | Clarify | None:
    """What a keep-one-speaker request asks for, a question if it can't be done as asked, or
    None when ``text`` isn't one (then the planner reads it as before)."""
    text = normalize(text)
    match = next((m for p in _KEEP_ONE if (m := p.fullmatch(text))), None)
    if match is None:
        return None
    if match["person"] is not None:
        voiced = match["voice"] is not None or _VOICE.search(match["rest"]) is not None
        if match.re is not _MUTE_OTHERS and not voiced:
            # "keep only the man" / "keep only me" is about who stays in the picture, not
            # whose voice: the planner reads it as before.
            return None
        return Clarify(question=DESCRIBED_QUESTION, reason=DESCRIBED)
    if not _WHOLE_VIDEO.fullmatch(match["rest"]):
        return Clarify(question=TIMED_QUESTION, reason=TIMED)
    if match["numbered"] is None:
        return KeepSpeaker(speaker=None)
    (speaker,) = speakers_named(match["numbered"])
    return KeepSpeaker(speaker=speaker)


def plan_keep_speaker(
    keep: KeepSpeaker, diarization: "Diarization | None"
) -> KeepSpeakerPlan | Clarify:
    """Mute every speaker but the one ``keep`` names, or ask when that can't be done safely."""
    if diarization is None or not diarization.speakers:
        return Clarify(question=NO_SPEAKERS_QUESTION, reason=NO_SPEAKERS)
    talk = talk_times(diarization)
    if keep.speaker is None:
        picked = main_speaker(talk)
        if isinstance(picked, Clarify):
            return picked
        kept = picked
        lead = f"{_name(kept).capitalize()} talks the most ({_seconds(talk[kept])})"
    elif keep.speaker not in talk:
        known = _listed([s.removeprefix("S") for s in diarization.speakers])
        noun = "speaker" if len(diarization.speakers) == 1 else "speakers"
        return Clarify(
            question=f"This video has no {_name(keep.speaker)}, only {noun} {known}. Which one "
            "should I keep? Say 'mute everyone except speaker 1', for example.",
            reason="unknown speaker",
        )
    else:
        kept = keep.speaker
        lead = f"Kept {_name(kept)} ({_seconds(talk[kept])} of talk)"
    others = [s for s in diarization.speakers if s != kept]
    if not others:
        return Clarify(
            question=f"Only one voice talks in this video ({_name(kept)}), so there's no one "
            "else to mute. Nothing was changed.",
            reason="one speaker",
        )
    calls = tuple(
        ToolCall(step_id=f"s{i}", tool="mute", args={"speaker": s})
        for i, s in enumerate(others, start=1)
    )
    return KeepSpeakerPlan(
        calls=calls, kept=kept, lead=lead, overlap_seconds=_talked_over(diarization, kept)
    )


def talk_times(diarization: "Diarization") -> dict[str, float]:
    """Seconds each speaker talks over the whole video, in speaker order. Overlapped time
    counts for each speaker in it (``vibe.modules.diarize.talk_seconds``)."""
    totals = dict.fromkeys(diarization.speakers, 0.0)
    for turn in diarization.turns:
        totals[turn.speaker] += turn.end - turn.start
    return totals


def main_speaker(talk: dict[str, float]) -> str | Clarify:
    """The speaker who talks the most, or a question when the top ones are too close to call."""
    ranked = sorted(talk, key=lambda s: -talk[s])  # stable: equal times keep speaker order
    top = talk[ranked[0]]
    margin = max(TOO_CLOSE_SECONDS, TOO_CLOSE_SHARE * top)
    close = [s for s in ranked if top - talk[s] < margin]
    if len(close) == 1:
        return close[0]
    names = _listed([_name(s) for s in close])
    times = _listed([_seconds(talk[s]) for s in close])
    options = " or ".join(f"'mute everyone except {_name(s)}'" for s in close)
    return Clarify(
        question=f"{names[:1].upper()}{names[1:]} talk about as long ({times}), so I can't tell "
        f"who the main speaker is. Which one should I keep? Say {options}.",
        reason="main speaker too close to call",
    )


def keep_speaker_reply(plan: KeepSpeakerPlan, muted: list[str]) -> str:
    """The chat's reply once ``muted`` (the speaker ids whose mutes were written) are in the
    timeline: who was kept and why, who was muted, and the overlap that went quiet too."""
    who = _listed([s.removeprefix("S") for s in muted])
    noun = "speaker" if len(muted) == 1 else "speakers"
    text = f"{plan.lead}; I muted {noun} {who}."
    if plan.overlap_seconds > 0:
        kept = _name(plan.kept)
        text += (
            f" Where someone talks at the same time as {kept} ({_seconds(plan.overlap_seconds)}"
            f" in all), {kept} is muted too: muting a speaker silences everything said then."
        )
    return text


def _talked_over(diarization: "Diarization", speaker: str) -> float:
    """How long ``speaker`` talks while any other speaker talks too."""
    others = [t for t in diarization.turns if t.speaker != speaker]
    spans: list[tuple[float, float]] = []
    for turn in diarization.turns:
        if turn.speaker != speaker:
            continue
        for other in others:
            start, end = max(turn.start, other.start), min(turn.end, other.end)
            if end > start:
                spans.append((start, end))
    total, reach = 0.0, float("-inf")
    for start, end in sorted(spans):  # merged: two others at once count once
        if end > reach:
            total += end - max(start, reach)
            reach = end
    return total


def _name(speaker: str) -> str:
    return f"speaker {speaker.removeprefix('S')}"


def _seconds(seconds: float) -> str:
    """ "42 s", "4.5 s": whole seconds from a minute up."""
    return f"{round(seconds)} s" if seconds >= 60 else f"{round(seconds, 1):g} s"


def _listed(items: list[str]) -> str:
    """ "2", "2 and 3", "2, 3 and 4"."""
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"
