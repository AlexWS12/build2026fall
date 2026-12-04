"""Change a live run's rules from chat (F-55): ``python -m vibe.live say "always blur faces"``.

``say`` runs a chat request through the normal planner (``plan_request``) and toolbox
(``add_rule``, ``remove_rule``, ``undo``, ``redo``) against the rules file a live run watches
(``--log FILE --watch``), checks the result the way the live run will (``check_live_rules``), and
replaces the file in one step. The live run sees the new file and swaps the rules in between two
frames (``vibe.live.control``). The planner runs here, in its own process, never in the live
run, and nothing in this module touches the network: the planner is the template parser only.

Only standing-rule requests are taken: a live stream has no clip to cut or mute, and a one-off
"blur faces" is an edit on a video. Anything else is answered with what to say instead, and
the file is left as it was.

What the run's detectors can find comes from the file the watching run leaves next to the log
(``<log>.live.json``), or from ``--detectors`` given to ``say`` (the same specs as the run's).
A rule needs a detector for its label, as at the start of a run.
"""

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from vibe.agent import Clarify, Execution, Plan, execute_plan, plan_request
from vibe.agent.describe import describe, explain_failure
from vibe.contract import Keyframe, OpLog, Track, new_id
from vibe.live.control import status_path
from vibe.live.errors import LiveError
from vibe.live.rules import check_live_rules
from vibe.render import UnsupportedEdit

LIVE_TOOLS = frozenset({"add_rule", "remove_rule", "undo", "redo"})
"""The tools a request may use on a live run: standing rules, and taking them back."""

ONLY_RULES = (
    "In live mode I can only change the standing rules. Say 'always blur faces', 'from now on "
    "pixelate people', 'stop blurring faces', 'undo' or 'redo'. ('blur faces' on its own is a "
    "one-off edit for a video; say 'always blur faces' to blur them for the rest of the stream.)"
)

LOCK_TIMEOUT_S = 5.0
"""How long ``say`` waits for another ``say`` writing the same file."""

STALE_LOCK_S = 30.0
"""A lock older than this is left over from a crash, and is taken over."""


@dataclass(frozen=True)
class SayResult:
    """What a request did. ``changed``: the file was rewritten; ``reply`` says what, or why not."""

    changed: bool
    reply: str


def read_status(log: Path) -> dict | None:
    """What the run watching ``log`` can detect, or None if no run is watching it."""
    try:
        status = json.loads(status_path(log).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return status if isinstance(status, dict) else None


def labels_for(log: Path, labels: frozenset[str] | None) -> tuple[frozenset[str], bool]:
    """The labels to check rules against, and whether a run is watching ``log`` now. ``labels``
    (from ``--detectors``) wins over the watching run's file."""
    status = read_status(log)
    watching = status is not None
    if labels is not None:
        return labels, watching
    if status is None or not isinstance(status.get("labels"), list):
        raise LiveError(
            f"no live run is watching {log}, so I can't tell which detectors it has: start it "
            "with --log and --watch, or pass the run's --detectors to say"
        )
    return frozenset(str(label) for label in status["labels"]), watching


def _stand_ins(labels: frozenset[str]) -> list[Track]:
    """One placeholder detector track per label the run can detect. ``add_rule`` checks that a
    detector for its label ran on the video; on a live run that is "a detector for it is
    configured", which these stand for. They are only ever seen by the toolbox's check: rules
    have no track ids, so nothing is written about them."""
    return [
        Track(
            track_id=f"live_{label}",
            label=label,
            source="detector",
            keyframes=[Keyframe(t=0, box=(0.0, 0.0, 1.0, 1.0), conf=1.0, state="detected")],
        )
        for label in sorted(labels)
    ]


def say(text: str, log: Path, labels: frozenset[str]) -> SayResult:
    """Plan ``text``, run it on a copy of ``log``, check it for live mode and write it back.

    ``labels`` are what the live run's detectors can find. A request that isn't about standing
    rules, that the toolbox refuses, or whose result live mode can't apply changes nothing.
    Raises ``LiveError`` if the file can't be read, locked or written."""
    planned = plan_request(text)
    if isinstance(planned, Clarify):
        return SayResult(False, planned.question)
    others = sorted({call.tool for call in planned.calls} - LIVE_TOOLS)
    if others:
        return SayResult(False, ONLY_RULES)
    missing = sorted(
        {
            str(call.args.get("category"))
            for call in planned.calls
            if call.tool == "add_rule" and call.args.get("category") not in labels
        }
    )
    if missing:
        names = ", ".join(m.replace("_", " ") for m in missing)
        return SayResult(
            False,
            f"The live run has no detector for {names}, so it couldn't check that rule. "
            "Restart it with one among --detectors to use it. Nothing was changed.",
        )
    with _locked(log):
        current = _read_log(log)
        scratch = OpLog(current.ops, current.clips)
        done = execute_plan(
            planned,
            scratch,
            request_id=new_id("req"),
            source="agent",
            tracks=_stand_ins(labels),
            screen_time=False,
        )
        if not done.ok:
            return SayResult(False, explain_failure(planned, done))
        try:
            check_live_rules(scratch.state(), labels)
        except UnsupportedEdit as exc:
            return SayResult(False, f"I couldn't do that in live mode: {exc}. Nothing was changed.")
        _replace(log, scratch.to_jsonl())
    return SayResult(True, _reply(planned, done))


def _reply(plan: Plan, done: Execution) -> str:
    return describe(plan, done).replace(" (the whole video)", "")


def _read_log(log: Path) -> OpLog:
    if not log.exists():
        return OpLog()
    try:
        return OpLog.from_jsonl(log.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LiveError(f"can't read timeline {log}: {exc}") from None


def _replace(log: Path, text: str, *, attempts: int = 20, wait: float = 0.05) -> None:
    """Write ``text`` to ``log`` in one step: a temporary file next to it, then a rename, so a
    reader sees the old file or the new one, never half of one. On Windows the rename fails while
    another process has the file open (the live run reading it), so it is retried briefly."""
    tmp = log.with_name(f".{log.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        for attempt in range(attempts):
            try:
                os.replace(tmp, log)
                return
            except PermissionError:
                if attempt == attempts - 1:
                    raise
                time.sleep(wait)
    except OSError as exc:
        raise LiveError(f"can't write timeline {log}: {exc}") from None
    finally:
        tmp.unlink(missing_ok=True)


class _locked:
    """Only one ``say`` at a time per file, so two requests can't each write over the other's.
    A lock file made with O_EXCL; one older than ``STALE_LOCK_S`` is taken over."""

    def __init__(self, log: Path, clock: Callable[[], float] = time.monotonic) -> None:
        self._path = log.with_name(f".{log.name}.lock")
        self._clock = clock

    def __enter__(self) -> None:
        deadline = self._clock() + LOCK_TIMEOUT_S
        while True:
            try:
                fd = os.open(self._path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                if self._stale():
                    self._path.unlink(missing_ok=True)
                    continue
                if self._clock() > deadline:
                    raise LiveError(
                        f"another request is changing {self._path.name[1:-5]} right now; try "
                        f"again (or delete {self._path} if nothing is running)"
                    ) from None
                time.sleep(0.05)
                continue
            except OSError as exc:
                raise LiveError(f"can't lock {self._path}: {exc}") from None
            os.close(fd)
            return

    def _stale(self) -> bool:
        try:
            return time.time() - self._path.stat().st_mtime > STALE_LOCK_S
        except OSError:
            return False

    def __exit__(self, *exc_info: object) -> None:
        self._path.unlink(missing_ok=True)


__all__ = ["LIVE_TOOLS", "SayResult", "labels_for", "read_status", "say"]
