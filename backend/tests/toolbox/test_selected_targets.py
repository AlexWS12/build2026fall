"""F-66: ``selected_targets`` (what the user pointed at) and ``add_mask`` on drawn tracks.
No GPU, no video."""

import pytest

from vibe.contract import OpLog, Track
from vibe.toolbox import SELECTION_TOOLS, TOOLS, ToolContext, ToolError, call_tool, with_selection

BLUR = {"type": "blur"}


def track(track_id: str, first: float, last: float, source: str = "detector") -> Track:
    box = (0.2, 0.2, 0.4, 0.4)
    state = "user" if source == "user" else "tracked"
    keyframes = [{"t": t, "box": box, "conf": 1.0, "state": state} for t in (first, last)]
    return Track.model_validate(
        {"track_id": track_id, "label": "person", "source": source, "keyframes": keyframes}
    )


def ctx(
    log: OpLog | None = None,
    tracks: list[Track] | None = None,
    selection: list[Track] | None = None,
) -> ToolContext:
    return ToolContext(
        request_id="r_1",
        source="agent",
        log=log,
        duration=60.0,
        tracks=tracks,
        selection=selection,
    )


def test_it_returns_the_selected_ids_once_each() -> None:
    registry = with_selection(TOOLS)
    a, b = track("a", 0, 1), track("b", 0, 1)
    result = call_tool("selected_targets", {}, ctx(selection=[a, b, a]), registry)
    assert (result.track_ids, result.count) == (["a", "b"], 2)


@pytest.mark.parametrize("selection", [None, []])
def test_nothing_pointed_at_is_an_error_not_an_empty_result(selection) -> None:
    with pytest.raises(ToolError, match="nothing is pointed at"):
        call_tool("selected_targets", {}, ctx(selection=selection), with_selection(TOOLS))


def test_the_planner_only_gets_it_with_a_selection() -> None:
    assert "selected_targets" not in TOOLS
    assert "selected_targets" in SELECTION_TOOLS
    assert set(with_selection(TOOLS)) == set(TOOLS) | {"selected_targets"}


def test_while_tracked_masks_a_drawn_track_over_the_whole_range() -> None:
    log = OpLog()
    args = {
        "targets": ["usr_1"],
        "effect": BLUR,
        "while_tracked": True,
        "time_range": {"start": 0, "end": 30},
    }
    call_tool("add_mask", args, ctx(log, [track("usr_1", 10, 20, source="user")]))
    [span] = log.state().masks["usr_1"]
    assert (span.start, span.end) == (0, 30)


def test_while_tracked_still_follows_detector_tracks_next_to_a_drawn_one() -> None:
    log = OpLog()
    tracks = [track("trk_1", 10, 20), track("usr_1", 10, 20, source="user")]
    args = {"targets": ["trk_1", "usr_1"], "effect": BLUR, "while_tracked": True}
    call_tool("add_mask", args, ctx(log, tracks))
    masks = log.state().masks
    [drawn] = masks["usr_1"]
    [found] = masks["trk_1"]
    assert (drawn.start, drawn.end) == (0, None)
    assert 9 <= found.start < 10 and 20 < found.end <= 21
    assert {op.request_id for op in log.ops} == {"r_1"}  # one request: one undo


def test_a_box_followed_on_a_video_never_analysed_can_still_be_masked() -> None:
    """``tracks`` is None (no analysis), but the selection carries the followed box."""
    log = OpLog()
    drawn = track("usr_1", 10, 20, source="user")
    args = {"targets": ["usr_1"], "effect": BLUR, "while_tracked": True}
    call_tool("add_mask", args, ctx(log, tracks=None, selection=[drawn]))
    [span] = log.state().masks["usr_1"]
    assert (span.start, span.end) == (0, None)


def test_without_analysis_a_target_not_pointed_at_still_fails_closed() -> None:
    drawn = track("usr_1", 10, 20, source="user")
    args = {"targets": ["usr_1", "trk_9"], "effect": BLUR, "while_tracked": True}
    with pytest.raises(ToolError, match="no analysis"):
        call_tool("add_mask", args, ctx(OpLog(), tracks=None, selection=[drawn]))
