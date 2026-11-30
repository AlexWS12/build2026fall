"""Standing rules on the per-frame path (F-51): every track with the rule's label is masked,
except enrolled identities, and anything unknown is masked (fail closed)."""

import numpy as np
import pytest

from vibe.contract import (
    AddMask,
    AddRule,
    Effect,
    Keyframe,
    Op,
    OpLog,
    Rule,
    TimelineState,
    TimeRange,
    Track,
)
from vibe.contract.tracks import KeyframeState
from vibe.render import FrameRenderer, UnsupportedEdit, check_rule_coverage, render_frame
from vibe.render.effects import apply_effect
from vibe.render.geometry import HOLD_SECONDS, to_pixels

W, H = 320, 240
LEFT = (0.0, 0.0, 0.25, 0.25)  # pixels x 0..80, y 0..60
RIGHT = (0.5, 0.5, 1.0, 1.0)  # pixels x 160..320, y 120..240


def noise(seed: int = 0) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 256, (H, W, 3), dtype=np.uint8)


def track(
    track_id: str,
    box: tuple[float, float, float, float] = LEFT,
    *,
    label: str = "person",
    identity: str | None = None,
    times: tuple[float, ...] = tuple(float(t) for t in range(11)),
    source: str = "detector",
    state: KeyframeState = "detected",
) -> Track:
    return Track(
        track_id=track_id,
        label=label,
        source=source,
        identity=identity,
        keyframes=[Keyframe(t=t, box=box, conf=0.9, state=state) for t in times],
    )


def state_of(*ops: Op) -> TimelineState:
    log = OpLog()
    for op in ops:
        log.append(op)
    return log.state()


def rule(
    category: str = "person",
    *,
    rule_id: str = "rule_1",
    except_identities: tuple[str, ...] = (),
    effect: Effect | None = None,
    time_range: TimeRange | None = None,
) -> AddRule:
    return AddRule(
        request_id=f"r_{rule_id}",
        source="agent",
        rule=Rule(
            rule_id=rule_id,
            category=category,
            except_identities=list(except_identities),
            effect=effect or Effect(type="box", padding=0),
            time_range=time_range,
        ),
    )


def renderer(state: TimelineState, tracks: list[Track]) -> FrameRenderer:
    return FrameRenderer(state, tracks, analysed=True)


def hidden(out: np.ndarray, box: tuple[float, float, float, float] = LEFT) -> bool:
    x1, y1, x2, y2 = to_pixels(box, 0, W, H)
    return not out[y1:y2, x1:x2].any()


def untouched(out: np.ndarray, image: np.ndarray, box=LEFT) -> bool:
    x1, y1, x2, y2 = to_pixels(box, 0, W, H)
    return np.array_equal(out[y1:y2, x1:x2], image[y1:y2, x1:x2])


# --- Matching -----------------------------------------------------------------------------


def test_a_rule_masks_every_track_with_its_label() -> None:
    tracks = [track("trk_1", LEFT), track("trk_2", RIGHT)]
    out = renderer(state_of(rule("person")), tracks).render(noise(), 1.0)
    assert hidden(out, LEFT)
    assert hidden(out, RIGHT)


def test_a_rule_leaves_other_labels_alone() -> None:
    image = noise()
    tracks = [track("trk_1", LEFT, label="face"), track("trk_2", RIGHT, label="person")]
    out = renderer(state_of(rule("face")), tracks).render(image, 1.0)
    assert hidden(out, LEFT)
    assert untouched(out, image, RIGHT)


def test_an_excepted_identity_stays_visible_and_everyone_else_is_masked() -> None:
    image = noise()
    tracks = [
        track("trk_me", LEFT, identity="id_me"),
        track("trk_other", RIGHT, identity="id_other"),
    ]
    out = renderer(state_of(rule(except_identities=("id_me",))), tracks).render(image, 1.0)
    assert untouched(out, image, LEFT)
    assert hidden(out, RIGHT)


def test_an_unknown_identity_is_masked() -> None:
    tracks = [track("trk_1", LEFT, identity=None)]
    out = renderer(state_of(rule(except_identities=("id_me",))), tracks).render(noise(), 1.0)
    assert hidden(out, LEFT)


# --- Time ----------------------------------------------------------------------------------


def test_a_rule_follows_its_time_range() -> None:
    state = state_of(rule(time_range=TimeRange(start=2, end=3)))
    r = renderer(state, [track("trk_1")])
    image = noise()
    assert np.array_equal(r.render(image, 1.5), image)
    assert hidden(r.render(image, 2.0))
    assert np.array_equal(r.render(image, 3.0), image)  # end excluded


def test_a_rule_starting_while_a_frame_is_shown_covers_it() -> None:
    state = state_of(rule(time_range=TimeRange(start=2.01, end=3)))
    out = renderer(state, [track("trk_1")]).render(noise(), 2.0, until=2.04)
    assert hidden(out)


def test_a_rule_starting_after_a_frame_leaves_it_alone() -> None:
    state = state_of(rule(time_range=TimeRange(start=2.01, end=3)))
    image = noise()
    out = renderer(state, [track("trk_1")]).render(image, 1.96, until=2.0)
    assert np.array_equal(out, image)


# --- Where a track counts (D1: from HOLD before its first keyframe to HOLD after its last) ---

SHORT = (2.0, 3.0, 4.0)
EPS = 1e-3


def test_a_track_is_masked_up_to_a_hold_after_its_last_keyframe() -> None:
    r = renderer(state_of(rule()), [track("trk_1", times=SHORT)])
    assert hidden(r.render(noise(), 4.0 + HOLD_SECONDS - EPS))
    assert hidden(r.render(noise(), 4.0 + HOLD_SECONDS))  # inclusive, like the hold
    assert r.issues == []


def test_a_track_is_not_masked_once_it_has_left() -> None:
    image = noise()
    r = renderer(state_of(rule()), [track("trk_1", times=SHORT)])
    assert np.array_equal(r.render(image, 4.0 + HOLD_SECONDS + EPS), image)
    assert np.array_equal(r.render(image, 2.0 - HOLD_SECONDS - EPS), image)


def test_a_track_is_masked_from_a_hold_before_its_first_keyframe() -> None:
    r = renderer(state_of(rule()), [track("trk_1", times=SHORT)])
    assert hidden(r.render(noise(), 2.0 - HOLD_SECONDS))
    assert r.issues == []


def test_a_frame_shown_when_a_track_starts_counting_is_masked_without_an_issue() -> None:
    r = renderer(state_of(rule()), [track("trk_1", times=SHORT)])
    start = 2.0 - HOLD_SECONDS
    assert hidden(r.render(noise(), start - 0.02, until=start + 0.02))
    assert r.issues == []  # held at most HOLD_SECONDS there, so not lost


def test_a_long_gap_inside_a_track_masks_the_whole_way_and_is_reported() -> None:
    t = Track(
        track_id="trk_1",
        label="person",
        source="detector",
        keyframes=[
            Keyframe(t=1.0, box=(0.05, 0.4, 0.2, 0.7), conf=0.9, state="detected"),
            Keyframe(t=8.0, box=(0.8, 0.4, 0.95, 0.7), conf=0.9, state="detected"),
        ],
    )
    r = renderer(state_of(rule()), [t])
    out = r.render(noise(), 4.5)
    assert not out[120, 16:304].any()
    [issue] = r.issues
    assert issue.track_id == "trk_1" and "lost" in issue.message


def test_a_target_another_track_with_its_id_still_sees_is_not_lost() -> None:
    gap = Track(
        track_id="trk_1",
        label="person",
        source="detector",
        keyframes=[
            Keyframe(t=1.0, box=LEFT, conf=0.9, state="detected"),
            Keyframe(t=8.0, box=LEFT, conf=0.9, state="detected"),
        ],
    )
    r = renderer(state_of(rule()), [gap, track("trk_1", RIGHT)])
    out = r.render(noise(), 4.5)
    assert hidden(out, LEFT) and hidden(out, RIGHT)
    assert r.issues == []


def test_an_uncertain_track_gets_extra_padding() -> None:
    sure = renderer(state_of(rule("face")), [track("trk_1", (0.25, 0.25, 0.5, 0.5), label="face")])
    unsure = renderer(
        state_of(rule("face")),
        [track("trk_1", (0.25, 0.25, 0.5, 0.5), label="face", state="uncertain")],
    )
    image = noise()
    # The box is x 80..160, y 60..120; UNCERTAIN_PADDING grows it 7.5 px up, to y 52.5.
    assert np.array_equal(sure.render(image, 1.0)[53:60, 90:150], image[53:60, 90:150])
    assert not unsure.render(image, 1.0)[53:60, 90:150].any()


# --- A rule and an explicit mask on one track (D2) -----------------------------------------


def test_an_explicit_mask_is_drawn_first_and_the_rule_after() -> None:
    box = (0.25, 0.25, 0.5, 0.5)
    pix = Effect(type="pixelate", padding=0)
    blur = Effect(type="blur", padding=0.5)
    explicit = AddMask(request_id="r_m", source="agent", targets=["trk_1"], effect=pix)
    state = state_of(explicit, rule(effect=blur))
    image = noise()

    r_pix, r_blur = to_pixels(box, 0, W, H), to_pixels(box, 0.5, W, H)
    expected = image.copy()
    apply_effect(expected, r_pix, pix)
    apply_effect(expected, r_blur, blur)
    reverse = image.copy()
    apply_effect(reverse, r_blur, blur)
    apply_effect(reverse, r_pix, pix)
    assert not np.array_equal(expected, reverse)  # so the order is really pinned

    out = renderer(state, [track("trk_1", box)]).render(image, 1.0)
    assert np.array_equal(out, expected)


def test_rules_are_drawn_in_rule_id_order() -> None:
    box = (0.25, 0.25, 0.5, 0.5)
    pix = Effect(type="pixelate", padding=0)
    blur = Effect(type="blur", padding=0.5)
    # Added in the other order, so only sorting by rule_id gives pixelate then blur.
    state = state_of(rule(rule_id="rule_b", effect=blur), rule(rule_id="rule_a", effect=pix))
    image = noise()
    expected = image.copy()
    apply_effect(expected, to_pixels(box, 0, W, H), pix)
    apply_effect(expected, to_pixels(box, 0.5, W, H), blur)
    out = renderer(state, [track("trk_1", box)]).render(image, 1.0)
    assert np.array_equal(out, expected)


# --- Live hook (D4) -----------------------------------------------------------------------


def test_tracks_given_per_frame_are_masked() -> None:
    r = FrameRenderer(state_of(rule()), [], analysed=True)  # live starts with nothing seen
    recent = track("trk_live", LEFT, times=(4.7, 4.9))
    assert hidden(r.render(noise(), 5.0, tracks=[recent]))
    assert r.issues == []


def test_tracks_given_per_frame_replace_the_ones_given_up_front() -> None:
    image = noise()
    r = renderer(state_of(rule()), [track("trk_old", LEFT)])
    out = r.render(image, 1.0, tracks=[track("trk_new", RIGHT, times=(0.9, 1.0))])
    assert untouched(out, image, LEFT)
    assert hidden(out, RIGHT)


def test_tracks_given_per_frame_do_not_change_explicit_masks() -> None:
    explicit = AddMask(
        request_id="r_m",
        source="agent",
        targets=["trk_1"],
        effect=Effect(type="box", padding=0),
    )
    r = FrameRenderer(state_of(explicit), [track("trk_1", LEFT)])
    assert hidden(r.render(noise(), 1.0, tracks=[]))


# --- Fail closed --------------------------------------------------------------------------


@pytest.mark.parametrize("analysed", [False, None])
def test_rules_on_a_video_that_was_not_analysed_are_refused(analysed: bool | None) -> None:
    with pytest.raises(UnsupportedEdit, match="analysed"):
        FrameRenderer(state_of(rule()), [track("trk_1")], analysed=analysed)


def test_rules_are_refused_when_nobody_says_the_video_was_analysed() -> None:
    with pytest.raises(UnsupportedEdit, match="analysed"):
        FrameRenderer(state_of(rule()), [track("trk_1")])
    with pytest.raises(UnsupportedEdit, match="analysed"):
        render_frame(noise(), 1.0, state_of(rule()), [track("trk_1")])


def test_without_rules_the_analysed_flag_is_not_needed() -> None:
    explicit = AddMask(
        request_id="r_m",
        source="agent",
        targets=["trk_1"],
        effect=Effect(type="box", padding=0),
    )
    assert hidden(FrameRenderer(state_of(explicit), [track("trk_1")]).render(noise(), 1.0))


def test_coverage_refuses_a_label_no_detector_found() -> None:
    with pytest.raises(UnsupportedEdit, match="no license plate was detected"):
        check_rule_coverage(state_of(rule("license_plate")), [track("trk_1", label="person")])


def test_coverage_does_not_count_tracks_drawn_by_hand() -> None:
    drawn = track("usr_1", label="person", source="user", state="user")
    with pytest.raises(UnsupportedEdit, match="person"):
        check_rule_coverage(state_of(rule("person")), [drawn])


def test_coverage_accepts_a_label_a_detector_found() -> None:
    check_rule_coverage(state_of(rule("person")), [track("trk_1", label="person")])
    check_rule_coverage(state_of(), [])  # no rules, nothing to check
