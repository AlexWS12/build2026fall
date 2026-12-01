"""F-22: cut_ranges cuts several ranges as one request, so one undo takes them all back."""

import pytest

from vibe.contract import Cut, Keyframe, OpLog, Redo, TimeRange, Track, Undo
from vibe.toolbox import TOOLS, ToolContext, ToolError, call_tool

DURATION = 60.0
RANGES = [{"start": 1, "end": 2}, {"start": 5, "end": 6}, {"start": 9, "end": 10}]


class Recording:
    """An OpLog that also records how many ops each write carried."""

    def __init__(self) -> None:
        self.log = OpLog()
        self.writes: list[int] = []

    def append(self, op):
        self.writes.append(1)
        return self.log.append(op)

    def append_many(self, ops):
        self.writes.append(len(ops))
        return self.log.append_many(ops)

    def state(self):
        return self.log.state()

    def history(self):
        return self.log.history()


def ctx(log, request_id: str = "req_1", duration: float | None = DURATION) -> ToolContext:
    return ToolContext(request_id=request_id, source="agent", log=log, duration=duration)


def cut(log, ranges: list[dict], request_id: str = "req_1", duration: float | None = DURATION):
    return call_tool("cut_ranges", {"time_ranges": ranges}, ctx(log, request_id, duration))


def spans(cuts) -> list[tuple[float, float | None]]:
    return [(c.start, c.end) for c in cuts]


def test_n_ranges_are_n_cut_ops_written_in_one_request() -> None:
    rec = Recording()

    result = cut(rec, RANGES)

    cuts = [op for op in rec.log.ops if isinstance(op, Cut)]
    assert spans(op.time_range for op in cuts) == [(1, 2), (5, 6), (9, 10)]
    assert {op.request_id for op in cuts} == {"req_1"}
    assert rec.writes == [3]  # one append for the whole request
    assert result.op_ids == [op.op_id for op in cuts]
    assert spans(rec.state().cuts) == [(1, 2), (5, 6), (9, 10)]


def test_undo_removes_all_the_cuts_together_and_redo_brings_them_back() -> None:
    log = OpLog()
    cut(log, RANGES, request_id="req_1")

    log.append(Undo(request_id="req_2", source="user", undo_request_id="req_1"))
    assert log.state().cuts == []

    log.append(Redo(request_id="req_3", source="user", redo_request_id="req_1"))
    assert len(log.state().cuts) == 3


@pytest.mark.parametrize(
    "ranges",
    [
        [{"start": 0, "end": 30}, {"start": 30, "end": 60}],
        [{"start": 30, "end": 60}, {"start": 0, "end": 31}],
        [{"start": 0, "end": 60}],
        [{"start": 0}],
    ],
    ids=["touching halves", "overlapping, out of order", "one range, all of it", "open end"],
)
def test_together_they_cannot_remove_the_whole_video(ranges: list[dict]) -> None:
    log = OpLog()

    with pytest.raises(ToolError, match="would cut the whole video"):
        cut(log, ranges)

    assert not log.ops


def test_a_gap_left_between_the_ranges_is_fine() -> None:
    log = OpLog()

    cut(log, [{"start": 0, "end": 30}, {"start": 31, "end": 60}])

    assert len([op for op in log.ops if isinstance(op, Cut)]) == 2


@pytest.mark.parametrize(
    "ranges",
    [[{"start": 0}], [{"start": 0, "end": 30}, {"start": 30}]],
    ids=["one open range", "two touching, one open"],
)
def test_the_whole_video_is_refused_without_a_duration_too_when_open_ended(
    ranges: list[dict],
) -> None:
    log = OpLog()

    with pytest.raises(ToolError, match="would cut the whole video"):
        cut(log, ranges, duration=None)


def test_a_range_past_the_end_is_refused_and_nothing_is_written() -> None:
    log = OpLog()

    with pytest.raises(ToolError, match=r"^cut_ranges: 70s is at or after the end"):
        cut(log, [{"start": 1, "end": 2}, {"start": 70, "end": 80}])

    assert not log.ops  # the valid first range isn't written either


@pytest.mark.parametrize(
    "bad",
    [{"start": 70, "end": 80}, {"start": 50, "end": 70}],
    ids=["starts after the end", "ends after the end"],
)
def test_a_bad_range_gets_the_same_message_as_cut_range(bad: dict) -> None:
    with pytest.raises(ToolError) as many:
        cut(OpLog(), [bad])
    with pytest.raises(ToolError) as one:
        call_tool("cut_range", {"time_range": bad}, ctx(OpLog()))

    assert str(many.value).removeprefix("cut_ranges: ") == str(one.value).removeprefix(
        "cut_range: "
    )


def test_an_empty_list_is_rejected_by_validation() -> None:
    with pytest.raises(ToolError, match="cut_ranges: bad arguments.*time_ranges"):
        cut(OpLog(), [])

    with pytest.raises(ToolError, match="bad arguments"):
        call_tool("cut_ranges", {}, ctx(OpLog()))


def test_a_backwards_range_inside_the_list_is_rejected_by_validation() -> None:
    log = OpLog()

    with pytest.raises(ToolError, match="bad arguments"):
        cut(log, [{"start": 5, "end": 1}])

    assert not log.ops


def test_the_planner_can_chain_found_ranges_into_it() -> None:
    spec = TOOLS["cut_ranges"]

    assert spec.kind == "edit"
    assert spec.ref_args == {"time_ranges": "time_ranges"}


def test_found_on_screen_ranges_cut_in_one_request() -> None:
    box = (0.1, 0.1, 0.3, 0.3)
    dog = Track(
        track_id="trk_dog",
        label="dog",
        source="detector",
        keyframes=[Keyframe(t=t, box=box, conf=0.9, state="detected") for t in (2.0, 2.5, 3.0)]
        + [Keyframe(t=t, box=box, conf=0.9, state="detected") for t in (20.0, 20.5, 21.0)],
    )
    found = call_tool(
        "find_on_screen",
        {"label": "dog"},
        ToolContext("req_find", "agent", duration=DURATION, tracks=[dog]),
    )
    rec = Recording()

    cut(rec, [r.model_dump() for r in found.time_ranges])

    assert rec.writes == [2]
    assert spans(rec.state().cuts) == [(1.75, 3.25), (19.75, 21.25)]


def earlier(log: OpLog, start: float, end: float) -> None:
    """A cut already on the timeline, as an earlier request left it."""
    log.append(Cut(request_id="req_0", source="agent", time_range=TimeRange(start=start, end=end)))


REFUSED = "together with the cuts already made, this would cut the whole video"


def test_ranges_that_with_an_earlier_cut_cover_the_whole_video_are_refused() -> None:
    log = OpLog()
    earlier(log, 0, 5)
    before = len(log.ops)

    with pytest.raises(ToolError, match=REFUSED):
        cut(log, [{"start": 5, "end": 10}], duration=10.0)

    assert len(log.ops) == before


def test_an_open_end_after_an_earlier_cut_is_refused_without_a_duration() -> None:
    log = OpLog()
    earlier(log, 0, 5)

    with pytest.raises(ToolError, match=REFUSED):
        cut(log, [{"start": 5}], duration=None)

    assert len(log.ops) == 1


def test_cut_range_that_with_an_earlier_cut_covers_the_whole_video_is_refused() -> None:
    log = OpLog()
    earlier(log, 0, 5)

    with pytest.raises(ToolError, match=REFUSED):
        call_tool("cut_range", {"time_range": {"start": 5, "end": 10}}, ctx(log, duration=10.0))

    assert len(log.ops) == 1


def test_a_normal_cut_after_an_earlier_cut_still_works() -> None:
    log = OpLog()
    earlier(log, 0, 2)

    cut(log, [{"start": 5, "end": 7}], duration=10.0)
    call_tool("cut_range", {"time_range": {"start": 8, "end": 9}}, ctx(log, duration=10.0))

    assert spans(log.state().cuts) == [(0, 2), (5, 7), (8, 9)]
