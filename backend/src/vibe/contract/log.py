"""The op log in memory and as JSON Lines. Where the file lives is up to storage (R-2), not here.

File format: the first line is a header ``{"schema_version": 2}``, then one op per line, oldest
first. Appending an edit is appending a line. A multi-clip project's header also lists the clips
it was made with, in order (F-62 phase 2): ``{"schema_version": 2, "clips": [{"clip_id": ...,
"duration": ...}]}``. Readers that only look at ``schema_version`` still read the header.

Versions (D-035, D-037, D-038): this code reads 1 to 4 (``READABLE_VERSIONS``). Version 2 adds
``apply_look``, version 3 ``set_background`` and version 4 the ``remove`` effect (F-16); a file
that holds an op its version can't is refused, since no writer of that version made it. A log is
written as version 2 (``BASE_VERSION``), or as the lowest newer one its ops need
(``ops.op_version``), so older code still opens the rest.
``OpLog.version`` is the version a log was read with, so storage can rewrite an old header before
it appends to the file (``storage.Project.append_many``).
"""

import json
from collections.abc import Iterable, Iterator, Sequence

from pydantic import TypeAdapter

from vibe.contract.common import (
    BASE_VERSION,
    READABLE_VERSIONS,
    SCHEMA_VERSION,
    ClipLength,
    ContractError,
    Source,
)
from vibe.contract.fold import History, fold, history
from vibe.contract.ops import (
    OP_ADAPTER,
    Op,
    Redo,
    Undo,
    needs_newer,
    op_version,
    ops_version_needed,
)
from vibe.contract.state import TimelineState

_CLIPS = TypeAdapter(list[ClipLength])


class OpLog:
    """An append-only list of ops that refuses any op that would break the contract.

    ``clips``: a multi-clip project's clips as it was made, in order (F-62); empty for a
    project that is one video. ``version``: the ``schema_version`` of the file it was read from
    (``from_jsonl``); a log made in memory is the current one. Writing writes ``written_version``.
    """

    def __init__(
        self,
        ops: Iterable[Op] = (),
        clips: Iterable[ClipLength] = (),
        *,
        version: int = SCHEMA_VERSION,
    ) -> None:
        _check_version(version)
        self._version = version
        self._clips: tuple[ClipLength, ...] = tuple(clips)
        fold([], self._clips)  # checks the clips themselves
        self._ops: list[Op] = []
        for op in ops:
            self.append(op)

    def __iter__(self) -> Iterator[Op]:
        return iter(self._ops)

    def __len__(self) -> int:
        return len(self._ops)

    @property
    def ops(self) -> tuple[Op, ...]:
        return tuple(self._ops)

    @property
    def version(self) -> int:
        """The ``schema_version`` this log was read with (``to_jsonl``: ``written_version``)."""
        return self._version

    @property
    def written_version(self) -> int:
        """The ``schema_version`` ``to_jsonl`` writes: ``BASE_VERSION``, or newer when an op
        needs it (3 once a ``set_background`` is in the log, D-037; 4 once an op uses the
        ``remove`` effect, D-038)."""
        return max(BASE_VERSION, ops_version_needed(self._ops))

    @property
    def clips(self) -> tuple[ClipLength, ...]:
        """The clips the project was made with, in that order (the header's ``clips``)."""
        return self._clips

    def append(self, op: Op) -> Op:
        """Add an op after checking the whole log still folds. Returns the op."""
        candidate = [*self._ops, op]
        # Raises ContractError (or ValueError) and leaves the log unchanged.
        fold(candidate, self._clips)
        self._ops.append(op)
        return op

    def append_many(self, ops: Sequence[Op]) -> list[Op]:
        """Add several ops as one unit: all of them, or none if any would break the contract."""
        if not ops:
            raise ValueError("append_many: no ops to append")
        batch = list(ops)
        fold([*self._ops, *batch], self._clips)  # raises and leaves the log unchanged
        self._ops.extend(batch)
        return batch

    def history(self) -> History:
        return history(self._ops)

    def state(self) -> TimelineState:
        return fold(self._ops, self._clips)

    def undo(self, request_id: str, source: Source = "user") -> Undo:
        """Undo the latest request in effect. ``request_id`` is the undo action's own id."""
        target = self.history().can_undo
        if target is None:
            raise ContractError("nothing to undo")
        op = Undo(request_id=request_id, source=source, undo_request_id=target)
        self.append(op)
        return op

    def redo(self, request_id: str, source: Source = "user") -> Redo:
        target = self.history().can_redo
        if target is None:
            raise ContractError("nothing to redo")
        op = Redo(request_id=request_id, source=source, redo_request_id=target)
        self.append(op)
        return op

    # --- JSON Lines -----------------------------------------------------------------------

    def header(self) -> str:
        """The first line of the file."""
        header: dict[str, object] = {"schema_version": self.written_version}
        if self._clips:
            header["clips"] = _CLIPS.dump_python(list(self._clips), mode="json")
        return json.dumps(header)

    def to_jsonl(self) -> str:
        lines = [self.header()]
        lines += [OP_ADAPTER.dump_json(op, exclude_none=True).decode() for op in self._ops]
        return "\n".join(lines) + "\n"

    @classmethod
    def from_jsonl(cls, text: str, clips: Iterable[ClipLength] = ()) -> "OpLog":
        """Read a log file. ``clips``: the clips to use when the header lists none (a log
        written before headers held them); a header's own ``clips`` always win."""
        lines = [line for line in text.splitlines() if line.strip()]
        if not lines:
            raise ContractError("empty op log: expected a schema_version header line")
        header = json.loads(lines[0])
        version = header.get("schema_version") if isinstance(header, dict) else None
        _check_version(version)
        assert isinstance(version, int)
        if "clips" in header:
            clips = _CLIPS.validate_python(header["clips"])
        ops = [OP_ADAPTER.validate_json(line) for line in lines[1:]]
        newer = [op for op in ops if op_version(op) > version]
        if newer:
            names = ", ".join(sorted({needs_newer(op) for op in newer}))
            raise ContractError(
                f"op log has schema_version {version} but holds {names}, "
                f"which needs schema_version {ops_version_needed(newer)}"
            )
        return cls(ops, clips=clips, version=version)


def _check_version(version: object) -> None:
    # bool is an int in Python: `true` must not read as version 1.
    if isinstance(version, bool) or version not in READABLE_VERSIONS:
        readable = " and ".join(map(str, READABLE_VERSIONS))
        raise ContractError(f"op log has schema_version {version!r}; this code reads {readable}")
