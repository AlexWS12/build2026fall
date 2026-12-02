"""The op log in memory and as JSON Lines. Where the file lives is up to storage (R-2), not here.

File format: the first line is a header ``{"schema_version": 1}``, then one op per line, oldest
first. Appending an edit is appending a line. A multi-clip project's header also lists the clips
it was made with, in order (F-62 phase 2): ``{"schema_version": 1, "clips": [{"clip_id": ...,
"duration": ...}]}``. Readers that only look at ``schema_version`` still read the header.
"""

import json
from collections.abc import Iterable, Iterator, Sequence

from pydantic import TypeAdapter

from vibe.contract.common import SCHEMA_VERSION, ClipLength, ContractError, Source
from vibe.contract.fold import History, fold, history
from vibe.contract.ops import OP_ADAPTER, Op, Redo, Undo
from vibe.contract.state import TimelineState

_CLIPS = TypeAdapter(list[ClipLength])


class OpLog:
    """An append-only list of ops that refuses any op that would break the contract.

    ``clips``: a multi-clip project's clips as it was made, in order (F-62); empty for a
    project that is one video.
    """

    def __init__(self, ops: Iterable[Op] = (), clips: Iterable[ClipLength] = ()) -> None:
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
        header: dict[str, object] = {"schema_version": SCHEMA_VERSION}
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
        if version != SCHEMA_VERSION:
            raise ContractError(
                f"op log has schema_version {version!r}; this code reads {SCHEMA_VERSION}"
            )
        if "clips" in header:
            clips = _CLIPS.validate_python(header["clips"])
        return cls((OP_ADAPTER.validate_json(line) for line in lines[1:]), clips=clips)
