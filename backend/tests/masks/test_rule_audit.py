"""The mask audit covers standing rules (F-51): each track a rule masks is audited like an explicit
mask, over the time the renderer masks it, and stays in step with the renderer frame by frame."""

import numpy as np
import pytest

from vibe.contract import (
    AddMask,
    AddRule,
    Cut,
    Effect,
    Keyframe,
    OpLog,
    Rule,
    TimelineState,
    TimeRange,
    Track,
)
from vibe.render import FrameRenderer
from vibe.render.geometry import HOLD_SECONDS
from vibe.render.mask_report import MaskAudit, audit_masks

BOX = (0.1, 0.1, 0.3, 0.4)
FPS = 30


def track(
    track_id: str,
    *times: float,
    label: str = "face",
    identity: str | None = None,
    source: str = "detector",
    states: dict[float, str] | None = None,
) -> Track:
    states = states or {}
    keyframes = [Keyframe(t=t, box=BOX, conf=0.9, state=states.get(t, "detected")) for t in times]
    return Track(
        track_id=track_id, label=label, source=source, identity=identity, keyframes=keyframes
    )


def ruled(
    *ops: object,
    category: str = "face",
    except_identities: tuple[str, ...] = (),
    time_range: TimeRange | None = None,
) -> TimelineState:
    log = OpLog()
    rule = Rule(
        rule_id="rule_1",
        category=category,
        except_identities=list(except_identities),
        effect=Effect(type="blur"),
        time_range=time_range,
    )
    log.append(AddRule(request_id="r_rule", source="agent", rule=rule))
    for op in ops:
        log.append(op)
    return log.state()


def audit(
    state: TimelineState, tracks: list[Track], duration: float = 10, **kwargs: object
) -> MaskAudit:
    return audit_masks(state, tracks, duration=duration, analysed=True, **kwargs)


def kinds(result: MaskAudit, track_id: str = "trk_1") -> list[tuple[str, float, float]]:
    return [
        (s.kind, s.start, s.end)
        for span in result.spans
        if span.track_id == track_id
        for s in span.stretches
    ]


# --- What gets audited ---------------------------------------------------------------------


def test_a_rule_is_audited_over_each_matching_track() -> None:
    result = audit(ruled(), [track("trk_1", 2, 2.5, 3)])
    assert result.rules_not_audited == ()
    [span] = result.spans
    assert (span.track_id, span.rule_id) == ("trk_1", "rule_1")
    assert kinds(result) == [
        ("held", 2 - HOLD_SECONDS, 2),
        ("covered", 2, 3),
        ("held", 3, pytest.approx(3 + HOLD_SECONDS)),  # the frame at the end is masked too
    ]
    assert result.clean


def test_a_rule_span_names_the_op_and_request_that_added_the_rule() -> None:
    state = ruled()
    [span] = audit(state, [track("trk_1", 2, 3)]).spans
    assert span.op_id == state.rule_provenance["rule_1"].op_id
    assert span.request_id == "r_rule"


def test_other_labels_and_excepted_identities_are_not_audited() -> None:
    tracks = [
        track("trk_me", 1, 2, identity="id_me"),
        track("trk_other", 1, 2, identity="id_other"),
        track("trk_person", 1, 2, label="person"),
    ]
    result = audit(ruled(except_identities=("id_me",)), tracks)
    assert [s.track_id for s in result.spans] == ["trk_other"]


def test_a_rule_is_audited_only_inside_its_time_range_and_outside_cuts() -> None:
    cut = Cut(request_id="r_cut", source="agent", time_range=TimeRange(start=3, end=4))
    state = ruled(cut, time_range=TimeRange(start=2.5, end=5))
    result = audit(state, [track("trk_1", *[t / 2 for t in range(21)])])
    assert kinds(result) == [("covered", 2.5, 3), ("covered", 4, 5)]


def test_a_long_gap_inside_a_track_is_lost() -> None:
    result = audit(ruled(), [track("trk_1", 1, 8)])
    assert ("lost", 1 + HOLD_SECONDS, 8 - HOLD_SECONDS) in kinds(result)
    assert not result.clean


def test_an_explicit_mask_and_a_rule_on_one_track_give_two_spans() -> None:
    mask = AddMask(request_id="r_m", source="agent", targets=["trk_1"], effect=Effect(type="box"))
    result = audit(ruled(mask), [track("trk_1", 2, 3)])
    assert sorted((s.track_id, s.rule_id or "") for s in result.spans) == [
        ("trk_1", ""),
        ("trk_1", "rule_1"),
    ]


# --- What can't be audited -----------------------------------------------------------------


@pytest.mark.parametrize("analysed", [False, None])
def test_a_rule_on_a_video_that_was_not_analysed_is_listed_not_audited(
    analysed: bool | None,
) -> None:
    result = audit_masks(ruled(), [track("trk_1", 2, 3)], duration=10, analysed=analysed)
    assert result.rules_not_audited == ("rule_1",)
    assert result.spans == ()
    assert not result.clean


def test_a_rule_whose_label_no_detector_found_is_listed_not_audited() -> None:
    drawn = track("usr_1", 2, 3, source="user")
    result = audit(ruled(), [drawn, track("trk_p", 2, 3, label="person")])
    assert result.rules_not_audited == ("rule_1",)
    assert not result.clean


# --- In step with the renderer -------------------------------------------------------------


def frame_times(duration: float, offset: float = 0.5) -> list[float]:
    return [(i + offset) / FPS for i in range(round(duration * FPS))]


def flagged_by_renderer(
    state: TimelineState, tracks: list[Track], times: list[float]
) -> set[tuple[str, float]]:
    """Each (track id, frame) the renderer reports, rendering as export does: cut frames skipped,
    each frame with ``until`` the next one's time."""
    renderer = FrameRenderer(state, tracks, analysed=True)
    shown = [t for t in times if not state.is_cut(t)]
    for t, until in zip(shown, [*shown[1:], shown[-1] + 1 / FPS], strict=True):
        renderer.render(np.zeros((4, 4, 3), np.uint8), t, until)
    return {
        (issue.track_id, t)
        for issue in renderer.issues
        for t in shown
        if issue.first_seen <= t <= issue.last_seen
    }


def masked_by_renderer(
    state: TimelineState, tracks: list[Track], times: list[float]
) -> set[tuple[str, float]]:
    """Each (track id, frame) a rule masks, from the renderer's own matching."""
    renderer = FrameRenderer(state, tracks, analysed=True)
    shown = [t for t in times if not state.is_cut(t)]
    return {
        (track_id, t)
        for t, until in zip(shown, [*shown[1:], shown[-1] + 1 / FPS], strict=True)
        for track_id, _, _ in renderer._rules(t, until, renderer._by_label)
    }


def audited(
    state: TimelineState, tracks: list[Track], times: list[float], kinds_: tuple[str, ...]
) -> set[tuple[str, float]]:
    result = audit(state, tracks, 10, frame_times=times)
    return {
        (span.track_id, t)
        for span in result.spans
        if span.rule_id is not None
        for stretch in span.stretches
        if stretch.kind in kinds_
        for t in times
        if stretch.contains(t)
    }


ALL_KINDS = ("covered", "held", "gap", "uncertain", "lost", "no_track")

CASES = {
    "one keyframe": [track("trk_1", 5)],
    "long gap": [track("trk_1", 2, 8)],
    "uncertain gap": [track("trk_1", 0, 3, states={3: "uncertain"})],
    "overlapping gaps": [track("trk_1", 0, 2), track("trk_1", 1, 6)],
    "three tracks": [track("trk_1", 0, 0.5), track("trk_1", 3, 3.5), track("trk_1", 9)],
    "two ids": [track("trk_1", 1.03, 2.51), track("trk_2", 4.02, 9.7)],
}


@pytest.mark.parametrize("tracks", CASES.values(), ids=CASES.keys())
def test_the_audit_covers_the_same_frames_as_the_renderer(tracks: list[Track]) -> None:
    """Frames halfway through each step, as in test_mask_report: an instant exactly on a stretch
    boundary inside a track is left out of both stretches there, by design. The window's own
    edges are tested exactly below."""
    state, times = ruled(), frame_times(10)
    assert audited(state, tracks, times, ALL_KINDS) == masked_by_renderer(state, tracks, times)


def test_frames_exactly_on_the_window_edges_are_audited_as_the_renderer_masks_them() -> None:
    tracks = [track("trk_1", 2, 3)]
    times = [i / 4 for i in range(40)]  # lands exactly on 1.5 (lo) and 3.5 (hi)
    state = ruled()
    masked = masked_by_renderer(state, tracks, times)
    assert ("trk_1", 1.5) in masked and ("trk_1", 3.5) in masked
    assert ("trk_1", 3.75) not in masked
    assert audited(state, tracks, times, ALL_KINDS) == masked
    assert audited(state, tracks, times, ("lost",)) == set()


@pytest.mark.parametrize("tracks", CASES.values(), ids=CASES.keys())
def test_the_audit_flags_the_same_frames_as_the_renderer(tracks: list[Track]) -> None:
    state, times = ruled(), frame_times(10)
    flagged = flagged_by_renderer(state, tracks, times)
    assert audited(state, tracks, times, ("lost", "no_track")) == flagged


def test_in_step_with_a_rule_time_range_and_a_cut() -> None:
    cut = Cut(request_id="r_cut", source="agent", time_range=TimeRange(start=3.01, end=4.02))
    state = ruled(cut, time_range=TimeRange(start=2.505, end=7.77))
    tracks = [track("trk_1", 1, 8), track("trk_2", 2.2, 2.9, 3.6, 5.1)]
    times = frame_times(10)
    assert audited(state, tracks, times, ALL_KINDS) == masked_by_renderer(state, tracks, times)
    flagged = flagged_by_renderer(state, tracks, times)
    assert audited(state, tracks, times, ("lost", "no_track")) == flagged
