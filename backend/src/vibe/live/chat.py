"""Standing rules changed from chat while a live stream runs (F-55).

``LiveRules`` keeps the run's op log in memory and turns a chat line into rule ops: "always blur
every person" adds a rule, "stop blurring people" removes one. A change that passes the live
checks swaps the pipeline's masker (``LivePipeline.set_masker``), so it applies from the next
frame that leaves the delay buffer.

That includes the frames already waiting in the buffer, about ``--delay`` seconds that nobody has
seen yet. A new rule covers them, and a confirmed removal shows them unmasked. The viewer is
already that far behind capture, so this is the behaviour wanted: keeping the old masker for the
buffered frames would leave someone visible for another second after "always blur".

Only the template planner is used (no LLM), so a line is planned in a few milliseconds, offline,
and the lock this holds is short. The per-frame path (``push`` and the render) never takes the
lock: it reads the masker once per frame, so each frame is drawn wholly by one masker.

Removing a rule unmasks people, so it waits for the next line to be exactly ``yes``. Any other
line cancels it and is handled as a new command. Adding a rule applies at once.

The log is never written back to a file: a live run's chat edits last as long as the run.
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TextIO

from pydantic import ValidationError

from vibe.agent.describe import clock
from vibe.agent.plan import Clarify, ToolCall
from vibe.agent.planner import plan_request
from vibe.contract import (
    AddRule,
    ContractError,
    OpLog,
    RemoveRule,
    Rule,
    TimelineState,
    TimeRange,
    new_id,
)
from vibe.live.pipeline import Masker
from vibe.live.rules import check_live_rules, rule_masker
from vibe.render import UnsupportedEdit
from vibe.toolbox.tools import AddRuleArgs, RemoveRuleArgs

logger = logging.getLogger(__name__)

CONFIRM = "yes"
"""The exact line that confirms a pending removal."""

NO_TEMPLATE = "no template matched"
"""``Clarify.reason`` when the planner has no template for the line (``plan_request``)."""

RULE_TOOLS = frozenset({"add_rule", "remove_rule"})

NOTHING_CHANGED = "Nothing was changed."

EXAMPLES = "'always blur every person', 'always pixelate faces after 0:30' or 'stop blurring faces'"

_NOUNS = {
    "face": ("face", "faces"),
    "person": ("person", "people"),
    "license_plate": ("license plate", "license plates"),
}
_RULED = {"blur": "blurred", "pixelate": "pixelated", "box": "covered with a black box"}
_STOPPING = {"blur": "blurring", "pixelate": "pixelating", "box": "covering"}


@dataclass(frozen=True)
class ChatReply:
    """What to print for a chat line. ``changed`` is True when the masker was swapped."""

    text: str
    changed: bool = False


@dataclass(frozen=True)
class _Pending:
    """A removal that passed the checks and waits for ``yes``."""

    ops: tuple[RemoveRule, ...]
    reply: str


class LiveRules:
    """The standing rules of one live run, changed from chat.

    ``log`` is the run's starting op log (from ``--log``, or empty). ``labels`` are the labels the
    configured detectors can return (``LiveAnalyzer.labels``). ``set_masker`` is called with a new
    masker after each change that passes the checks; pass ``LivePipeline.set_masker``. ``delay``
    is the pipeline's lookahead in seconds, only used to say how much not-yet-shown video a
    removal reveals.

    The starting log must already pass ``check_live_rules``: the CLI checks it before the stream
    starts and builds the pipeline's first masker from ``log.state()``.
    """

    def __init__(
        self,
        log: OpLog,
        labels: frozenset[str],
        set_masker: Callable[[Masker], None],
        *,
        delay: float | None = None,
    ) -> None:
        self._log = log
        self._delay = delay
        self._labels = labels
        self._set_masker = set_masker
        self._pending: _Pending | None = None
        self._lock = threading.Lock()

    @property
    def state(self) -> TimelineState:
        """The timeline as it stands now (pending removals not included)."""
        with self._lock:
            return self._log.state()

    @property
    def pending(self) -> bool:
        """True while a removal waits for ``yes``."""
        return self._pending is not None

    def apply(self, text: str) -> ChatReply:
        """Handle one chat line and say what happened. Never raises for a bad request."""
        line = text.strip()
        with self._lock:
            pending, self._pending = self._pending, None
            if pending is not None and line == CONFIRM:
                return self._commit(list(pending.ops), pending.reply)
            reply = self._handle(line)
        if pending is not None:
            return ChatReply(f"Kept the rule (no '{CONFIRM}'). {reply.text}", reply.changed)
        return reply

    def _handle(self, line: str) -> ChatReply:
        if not line:
            return ChatReply(f"Type a standing rule, e.g. {EXAMPLES}.")
        if line == CONFIRM:
            return ChatReply(f"There's nothing waiting for '{CONFIRM}'. {NOTHING_CHANGED}")
        result = plan_request(line)  # templates only: no LLM on the live process (D-028)
        if isinstance(result, Clarify):
            if result.reason == NO_TEMPLATE:  # its examples are offline edits; give live ones
                return ChatReply(f"I couldn't turn that into a rule. Try {EXAMPLES}.")
            return ChatReply(f"{result.question} {NOTHING_CHANGED}")
        refusal = _refuse_calls(result.calls)
        if refusal is not None:
            return ChatReply(f"{refusal} {NOTHING_CHANGED}")

        request_id = new_id("req")
        try:
            ops, removing = self._ops_for(result.calls, request_id)
            candidate = OpLog(self._log.ops)
            candidate.append_many(ops)
            check_live_rules(candidate.state(), self._labels)
        except (UnsupportedEdit, ContractError, ValidationError, ValueError) as exc:
            return ChatReply(f"{_sentence(exc)} {NOTHING_CHANGED}")

        if removing:
            removals = tuple(op for op in ops if isinstance(op, RemoveRule))
            others = [op for op in ops if not isinstance(op, RemoveRule)]
            if others:  # the templates never mix them; refuse rather than split a request
                return ChatReply(f"Add and remove rules in separate lines. {NOTHING_CHANGED}")
            self._pending = _Pending(removals, _stopped(removing))
            unseen = "moment" if self._delay is None else f"{self._delay:g} s"
            return ChatReply(
                f"That shows {_names(removing)} again, including the last {unseen} not yet on "
                f"screen. Type {CONFIRM} to stop {_stopping(removing)}."
            )
        return self._commit(ops, " ".join(_added(op.rule) for op in ops if isinstance(op, AddRule)))

    def _ops_for(
        self, calls: tuple[ToolCall, ...], request_id: str
    ) -> tuple[list[AddRule | RemoveRule], list[Rule]]:
        """The ops for a plan of rule calls, and the rules it would remove."""
        ops: list[AddRule | RemoveRule] = []
        removing: list[Rule] = []
        current = self._log.state().rules
        for call in calls:
            if call.tool == "add_rule":
                args = AddRuleArgs.model_validate(call.args)
                rule = Rule(category=args.category, effect=args.effect, time_range=args.time_range)
                ops.append(AddRule(request_id=request_id, source="user", rule=rule))
            else:
                category = RemoveRuleArgs.model_validate(call.args).category
                rules = [r for r in current if r.category == category]
                if not rules:
                    raise ValueError(f"there's no standing rule for {_noun(category, many=True)}")
                removing.extend(rules)
                ops.extend(
                    RemoveRule(request_id=request_id, source="user", rule_id=r.rule_id)
                    for r in rules
                )
        return ops, removing

    def _commit(self, ops: list[Any], reply: str) -> ChatReply:
        """Append ``ops`` and swap the masker. Called with the lock held."""
        try:
            self._log.append_many(ops)
        except (ContractError, ValueError) as exc:  # the log moved under a pending removal
            return ChatReply(f"{_sentence(exc)} {NOTHING_CHANGED}")
        self._set_masker(rule_masker(self._log.state()))
        return ChatReply(reply, changed=True)


def _refuse_calls(calls: tuple[ToolCall, ...]) -> str | None:
    """Why live chat can't run this plan, or None if every call is a rule call."""
    tools = {call.tool for call in calls}
    if tools <= RULE_TOOLS:
        return None
    if tools <= RULE_TOOLS | {"resolve_time"}:
        return (
            "A live stream has no length, so a time like 'the first half' can't be placed. "
            "Give stream times instead, e.g. 'always blur faces after 0:30' or "
            "'from 0:10 to 0:20'."
        )
    return (
        "Live mode only takes standing rules: masks that follow whoever the detectors find. "
        f"Try {EXAMPLES}."
    )


def _noun(category: str, *, many: bool) -> str:
    one, plural = _NOUNS.get(category, (category.replace("_", " "),) * 2)
    return plural if many else one


def _when(time_range: TimeRange | None) -> str:
    """A rule's range in stream time: "the whole stream", "0:30 on", "0:10–0:20"."""
    if time_range is None or (time_range.start <= 0 and time_range.end is None):
        return "the whole stream"
    if time_range.end is None:
        return f"from {clock(time_range.start)} on"
    return f"{clock(time_range.start)}–{clock(time_range.end)}"


def _added(rule: Rule) -> str:
    one = _noun(rule.category, many=False)
    effect = _RULED.get(rule.effect.type, "hidden")
    return f"From now on, every {one} is {effect} ({_when(rule.time_range)})."


def _names(rules: list[Rule]) -> str:
    return " and ".join(dict.fromkeys(_noun(r.category, many=True) for r in rules))


def _stopping(rules: list[Rule]) -> str:
    effects = {r.effect.type for r in rules}
    verb = _STOPPING.get(effects.pop(), "masking") if len(effects) == 1 else "masking"
    return f"{verb} {_names(rules)}"


def _stopped(rules: list[Rule]) -> str:
    ranges = "; ".join(dict.fromkeys(_when(r.time_range) for r in rules))
    return f"Stopped the standing rule for {_names(rules)} ({ranges})."


def _sentence(exc: BaseException) -> str:
    """An error message as a sentence: capitalised, ending in a full stop."""
    text = str(exc).strip() or type(exc).__name__
    text = text[0].upper() + text[1:]
    return text if text.endswith((".", "!", "?")) else f"{text}."


def chat_loop(rules: LiveRules, lines: TextIO, say: Callable[[str], None]) -> None:
    """Feed each line of ``lines`` to ``rules`` and ``say`` the reply, until the end of input.

    The CLI runs this on a daemon thread over stdin (``--chat``). A reply never stops the loop:
    ``LiveRules.apply`` turns every bad request into a reply, and anything else it raises (a bug)
    is logged and reported, so the chat keeps working for the rest of the run.
    """
    for line in lines:
        try:
            reply = rules.apply(line).text
        except Exception:
            logger.exception("live chat failed on %r", line)
            reply = f"Something went wrong with that line (see the log). {NOTHING_CHANGED}"
        say(f"chat: {reply}")


__all__ = ["CONFIRM", "ChatReply", "LiveRules", "chat_loop"]
