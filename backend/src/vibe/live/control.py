"""Change the standing rules while a live run goes (F-55), without the LLM on the per-frame path.

The channel is the timeline file the run was started with (``--log``). With ``--watch``, a
``RuleFileWatcher`` thread polls that file. When it changes, the thread reads it, checks it the
way the run checked it at start (``check_live_rules``), builds its renderer and hands the result
to ``LiveRules``. The main thread swaps it in between two frames (``LiveRules.apply_pending``).
Nothing on the per-frame path reads the file or plans anything: the masker only draws rules that
were checked already. ``python -m vibe.live say "…"`` (``vibe.live.chat``) is what writes the
file: it runs the normal planner and toolbox on a copy of the log, and replaces the file at once.

Fail closed during a change:

- **No gap.** The new rule set is built and checked on the watcher thread, and the main thread
  swaps one reference between two frames. Every frame is drawn under a whole rule set.
- **The stricter of old and new for frames already held.** A frame waits in the delay buffer for
  up to ``delay`` seconds before it is drawn. A frame that entered the pipeline before a change is
  drawn with the rules of every version from the one it entered under to the current one, merged
  (a rule is in the merge if any of those versions has it). Rules only add masks, so the merge
  masks at least as much as either. An added rule therefore applies at once, even to frames
  already held, and a removed rule keeps covering every frame that entered before the removal.
  Frames are told apart by stream time: ``apply_pending`` records the newest stream time already
  in the pipeline, and frames leave in time order, so an old version is dropped once a later frame
  is drawn.
- **A change that can't be used is refused, and the old rules stay.** That covers a file that
  doesn't parse, a log that isn't the current one with ops added at the end (an op log only grows,
  so anything else is a truncated read or a different file), anything ``check_live_rules``
  refuses (cuts, mutes, masks on track ids, a rule no configured detector can find) and a renderer
  that can't be built. Each refusal is logged with its reason, once per version of the file.
- **A file read mid-write** fails to parse, or reads as the old log, or as a log cut short, all
  of which are refused. The watcher also waits until the file is unchanged for one poll before
  reading it, and checks that it didn't change while being read. ``say`` replaces the file in one
  step, so it is never seen half-written.
"""

import json
import logging
import os
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from vibe.contract import Op, OpLog, Rule, TimelineState, Track
from vibe.live.rules import ISSUE_LIMIT, check_live_rules
from vibe.render import FrameRenderer, UnsupportedEdit

logger = logging.getLogger(__name__)

POLL_SECONDS = 0.25
"""How often the watcher looks at the rules file. A change shows within about two polls (it waits
for one quiet poll first), well under the default 1 s delay."""

_EPSILON = 1e-9


class RuleChangeRefused(Exception):
    """A new rule set that can't be used. The message says why; the old rules stay."""


@dataclass(frozen=True)
class RuleSet:
    """A checked rule set, ready to swap in: the log it came from and its folded state."""

    ops: tuple[Op, ...]
    state: TimelineState


def status_path(log: Path) -> Path:
    """Where a watching run says what it can detect, for ``say`` (``<log>.live.json``)."""
    return log.with_name(log.name + ".live.json")


def read_rules(text: str, labels: frozenset[str], *, after: Sequence[Op] = ()) -> RuleSet:
    """Parse and check a timeline for a live run. Raises ``RuleChangeRefused`` with the reason.

    ``after`` is the log the run uses now: the new one must be it with ops added at the end. An
    op log only ever grows (undo is an op too), so a shorter or different log is a truncated read
    or another file, and is refused rather than trusted. ``labels`` are what the run's detectors
    can find (``check_live_rules``)."""
    try:
        log = OpLog.from_jsonl(text)
        state = log.state()
    except ValueError as exc:  # ContractError and ValidationError are ValueErrors
        raise RuleChangeRefused(f"the timeline can't be read: {exc}") from None
    ops = log.ops
    if len(ops) < len(after) or ops[: len(after)] != tuple(after):
        raise RuleChangeRefused(
            "the timeline is not the current one with ops added at the end (it was cut short, "
            "rewritten or replaced); change rules by chat, or undo, instead of editing the file"
        )
    try:
        check_live_rules(state, labels)
        FrameRenderer(state, [], analysed=True)  # anything the renderer refuses, refuse now
    except UnsupportedEdit as exc:
        raise RuleChangeRefused(str(exc)) from None
    return RuleSet(ops, state)


def describe_rules(state: TimelineState) -> str:
    """The rules in a few words, for the log: "blur face, box person except id_me"."""
    if not state.rules:
        return "no rules"
    parts = []
    for rule in state.rules:
        text = f"{rule.effect.type} {rule.category.replace('_', ' ')}"
        if rule.except_identities:
            text += f" except {', '.join(rule.except_identities)}"
        if rule.time_range is not None:
            end = "end" if rule.time_range.end is None else f"{rule.time_range.end:g} s"
            text += f" ({rule.time_range.start:g} s to {end})"
        parts.append(text)
    return ", ".join(parts)


def _merge(states: Sequence[TimelineState]) -> TimelineState:
    """One state whose rules are every rule any of ``states`` has, each once."""
    seen: set[str] = set()
    rules: list[Rule] = []
    for state in states:
        for rule in state.rules:
            key = rule.model_dump_json()
            if key not in seen:
                seen.add(key)
                rules.append(rule)
    return TimelineState(rules=rules)


class LiveRules:
    """The live masker when rules can change mid-stream (F-55). Pass it to ``LivePipeline``.

    ``offer`` (any thread) leaves a checked ``RuleSet`` to swap in; a newer offer replaces one not
    swapped in yet. ``apply_pending`` (the main thread, between two frames) swaps it in. Calling
    the object draws a frame (the pipeline's ``Masker``): with the current rules merged with every
    older version still in force for that frame (see the module docstring)."""

    def __init__(self, initial: RuleSet) -> None:
        self._lock = threading.Lock()
        self._pending: RuleSet | None = None
        self._current = initial
        # Older versions still in force: (the newest stream time that entered under it, state).
        self._older: list[tuple[float, TimelineState]] = []
        self._key: tuple[int, ...] | None = None
        self._renderer: FrameRenderer | None = None
        self.applied = 0
        """Rule changes swapped in."""

    @property
    def current(self) -> RuleSet:
        """The rule set new frames get. Main thread only."""
        return self._current

    def offer(self, rules: RuleSet) -> None:
        """Leave ``rules`` (already checked, see ``read_rules``) to swap in between two frames."""
        with self._lock:
            self._pending = rules

    def apply_pending(self, newest_t: float | None) -> bool:
        """Swap in the offered rule set, if there is one. Returns True if it did.

        ``newest_t`` is the stream time of the newest frame already in the pipeline (``None``
        before the first). Frames up to it entered under the old rules, so they keep them as well
        as the new ones until they leave."""
        with self._lock:
            new, self._pending = self._pending, None
        if new is None:
            return False
        old = self._current
        if newest_t is not None:
            self._older.append((newest_t, old.state))
        self._current = new
        self.applied += 1
        logger.warning(
            "live rules changed: %s (was: %s)%s",
            describe_rules(new.state),
            describe_rules(old.state),
            "; frames already held keep the old rules too" if newest_t is not None else "",
        )
        return True

    def __call__(self, image: np.ndarray, t: float, tracks: list[Track]) -> np.ndarray:
        # Frames leave in time order: a version whose last frame is before this one is done.
        self._older = [(until, state) for until, state in self._older if until >= t - _EPSILON]
        states = [state for _, state in self._older] + [self._current.state]
        key = tuple(id(state) for state in states)
        if self._renderer is None or key != self._key:
            merged = states[0] if len(states) == 1 else _merge(states)
            self._renderer = FrameRenderer(merged, [], analysed=True)
            self._key = key
        renderer = self._renderer
        out = renderer.render(image, t, tracks=tracks)
        if len(renderer.issues) > ISSUE_LIMIT:  # bookkeeping only, see rule_masker
            self._renderer = FrameRenderer(renderer.state, [], analysed=True)
        return out


Report = Callable[[str], None]


class RuleFileWatcher:
    """Polls a rules file and offers each good new version to ``LiveRules`` (F-55).

    Runs on its own daemon thread (``start`` / ``stop``); ``check`` does one poll, for tests. It
    reads only the file. ``report`` gets one line per change applied or refused (the CLI prints
    them). While it runs, ``status_path(path)`` holds the labels the run can detect and its
    identity, so ``say`` can check a request before writing it."""

    def __init__(
        self,
        path: Path,
        rules: LiveRules,
        labels: frozenset[str],
        *,
        identity: str | None = None,
        poll: float = POLL_SECONDS,
        report: Report | None = None,
    ) -> None:
        self._path = path
        self._rules = rules
        self._labels = labels
        self._identity = identity
        self._poll = poll
        self._report = report or (lambda line: logger.warning("%s", line))
        self._accepted = rules.current.ops
        # None, so the first poll reads the file even if it changed after the run read it; a
        # file that is still the log the run started with is not a change (see ``check``).
        self._seen: tuple[int, int] | None = None
        self._candidate: tuple[int, int] | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="live-rules", daemon=True)
        self.offered = 0
        self.refused = 0

    def _signature(self) -> tuple[int, int] | None:
        try:
            stat = self._path.stat()
        except OSError:
            return None
        return (stat.st_mtime_ns, stat.st_size)

    def start(self) -> None:
        self._write_status()
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(2 * self._poll + 1.0)
        try:
            status_path(self._path).unlink(missing_ok=True)
        except OSError:
            pass

    def _write_status(self) -> None:
        status = {"labels": sorted(self._labels), "identity": self._identity, "pid": os.getpid()}
        try:
            status_path(self._path).write_text(json.dumps(status), encoding="utf-8")
        except OSError as exc:  # say then needs --detectors; the watching still works
            logger.warning("couldn't write %s: %s", status_path(self._path), exc)

    def _run(self) -> None:
        while not self._stop.wait(self._poll):
            try:
                self.check()
            except Exception:  # never let the watcher die quietly; the old rules stay
                logger.exception("live rules: the watcher failed on %s", self._path)

    def check(self) -> str | None:
        """One poll. Returns "offered", "refused", or None when there was nothing new to read.

        A new version of the file is read only once it is unchanged since the previous poll."""
        signature = self._signature()
        if signature is None or signature == self._seen:
            self._candidate = None
            return None
        if signature != self._candidate:  # changed since the last poll: wait for it to settle
            self._candidate = signature
            return None
        try:
            text = self._path.read_text(encoding="utf-8")
        except OSError:
            return None  # e.g. being replaced right now; try again next poll
        if self._signature() != signature:
            return None  # it changed while we read it
        self._seen = signature
        self._candidate = None
        try:
            new = read_rules(text, self._labels, after=self._accepted)
        except RuleChangeRefused as exc:
            self.refused += 1
            self._report(f"live rules: change refused, keeping the current rules: {exc}")
            return "refused"
        if new.ops == self._accepted:
            return None  # the same log, rewritten (or first read at start): nothing changed
        self._accepted = new.ops
        self._rules.offer(new)
        self.offered += 1
        self._report(f"live rules: new rules read from {self._path.name}, applying them now")
        named = sorted({i for r in new.state.rules for i in r.except_identities} - {self._identity})
        if named:
            self._report(
                f"warning: rules keep {', '.join(named)} visible, but this run checks "
                f"{self._identity or 'no identity'}, so they are masked like everyone else"
            )
        return "offered"


__all__ = [
    "LiveRules",
    "POLL_SECONDS",
    "RuleChangeRefused",
    "RuleFileWatcher",
    "RuleSet",
    "describe_rules",
    "read_rules",
    "status_path",
]
