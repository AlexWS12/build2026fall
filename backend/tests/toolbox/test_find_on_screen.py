"""F-22: find_on_screen finds where a detector saw a label, as time ranges for cut_ranges.

No model.
"""

import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from vibe.contract import Cut, Keyframe, OpLog, TimeRange, Track
from vibe.toolbox import ToolContext, ToolError, call_tool
from vibe.toolbox.__main__ import main
from vibe.toolbox.tools import ON_SCREEN_LABELS

BOX = (0.1, 0.1, 0.3, 0.3)


def track(
    track_id: str,
    times: list[float],
    *,
    label: str = "dog",
    source: str = "detector",
    uncertain: tuple[float, ...] = (),
) -> Track:
    """A track with a keyframe at each time; the times in ``uncertain`` are low-confidence."""
    if source == "user":
        state = "user"
    else:
        state = "detected"
    keyframes = [
        Keyframe(t=t, box=BOX, conf=0.9, state="uncertain" if t in uncertain else state)
        for t in times
    ]
    return Track(track_id=track_id, label=label, source=source, keyframes=keyframes)


def find(
    tracks: list[Track] | None,
    label: str = "dog",
    duration: float | None = 60.0,
):
    ctx = ToolContext("req_1", "agent", duration=duration, tracks=tracks)
    return call_tool("find_on_screen", {"label": label}, ctx)


def spans(result) -> list[tuple[float, float]]:
    return [(r.start, r.end) for r in result.time_ranges]


def test_one_sighting_is_padded_a_quarter_second_each_side() -> None:
    result = find([track("trk_1", [2.0, 2.5, 3.0])])

    assert spans(result) == [(1.75, 3.25)]
    assert result.track_ids == ["trk_1"]
    assert (result.count, result.left_out_uncertain) == (1, 0)


def test_a_gap_under_a_second_stays_one_stretch_and_a_longer_one_splits_it() -> None:
    # 0.5 s apart stays one stretch; 1.5 s apart splits the track into two.
    result = find([track("trk_1", [2.0, 2.5, 4.0, 4.5])])

    assert spans(result) == [(1.75, 2.75), (3.75, 4.75)]


def test_a_brief_gap_between_two_tracks_is_bridged() -> None:
    # A ends at 3.0 and B starts at 3.8: 0.8 s apart, under the gap, so one range.
    result = find(
        [
            track("trk_a", [1.0, 1.5, 2.0, 2.5, 3.0]),
            track("trk_b", [3.8, 4.3, 4.8, 5.0]),
        ]
    )

    assert spans(result) == [(0.75, 5.25)]
    assert result.track_ids == ["trk_a", "trk_b"]


def test_a_stretch_shorter_than_the_minimum_is_dropped() -> None:
    # A 0.2 s flicker at 1 s is noise; the 1 s sighting at 8 s stays.
    result = find([track("trk_1", [1.0, 1.2]), track("trk_2", [8.0, 8.5, 9.0])])

    assert spans(result) == [(7.75, 9.25)]
    assert result.track_ids == ["trk_2"]


@pytest.mark.parametrize("label", ["Dog", " dog ", "DOG"])
def test_the_label_ignores_case_and_spaces(label: str) -> None:
    assert spans(find([track("trk_1", [8.0, 8.5, 9.0])], label=label)) == [(7.75, 9.25)]


def test_license_plate_may_be_written_with_a_space() -> None:
    plate = track("trk_1", [8.0, 8.5, 9.0], label="license_plate")
    assert spans(find([plate], label="license plate")) == [(7.75, 9.25)]


def test_the_dropped_short_sightings_are_counted() -> None:
    result = find([track("trk_1", [1.0, 1.2]), track("trk_2", [8.0, 8.5, 9.0])])
    assert result.left_out_short == 1


def test_uncertain_keyframes_are_ignored_and_counted() -> None:
    # The two uncertain boxes at the ends don't extend the stretch and aren't sightings.
    result = find([track("trk_1", [0.0, 1.0, 1.5, 2.0, 3.0], uncertain=(0.0, 3.0))])

    assert spans(result) == [(0.75, 2.25)]
    assert result.left_out_uncertain == 2
    assert result.track_ids == ["trk_1"]


def test_only_uncertain_sightings_is_nothing_found() -> None:
    with pytest.raises(ToolError, match="no dog was seen clearly on screen") as e:
        find([track("trk_1", [1.0, 1.5, 2.0], uncertain=(1.0, 1.5, 2.0))])
    assert "3 uncertain keyframes" in str(e.value)


def test_overlapping_tracks_give_one_range_that_lists_both() -> None:
    result = find(
        [
            track("trk_1", [1.0, 1.5, 2.0, 2.5, 3.0]),
            track("trk_2", [2.0, 2.5, 3.0, 3.5, 4.0, 4.5]),
        ]
    )

    assert spans(result) == [(0.75, 4.75)]
    assert result.track_ids == ["trk_1", "trk_2"]
    assert result.count == 2


def test_far_apart_tracks_give_two_ranges() -> None:
    result = find([track("trk_1", [1.0, 1.5, 2.0]), track("trk_2", [20.0, 20.5, 21.0])])

    assert spans(result) == [(0.75, 2.25), (19.75, 21.25)]


def test_ranges_are_clamped_to_the_video() -> None:
    # At the start the pad would go below 0; at the end it would pass the 9.9 s duration.
    assert spans(find([track("trk_1", [0.0, 0.5, 1.0])], duration=60.0)) == [(0.0, 1.25)]
    assert spans(find([track("trk_1", [8.0, 8.5, 9.0, 9.5, 9.8])], duration=9.9)) == [(7.75, 9.9)]


def test_a_sighting_past_the_end_of_the_video_is_dropped() -> None:
    # The keyframes are past the 5 s duration: nothing inside the video, so nothing found.
    with pytest.raises(ToolError, match="no dog was seen clearly on screen"):
        find([track("trk_1", [6.0, 6.5, 7.0])], duration=5.0)


def test_ranges_are_on_the_quarter_second_grid() -> None:
    # Rounded outward to 0.25 s: 1.85 down to 1.75, 3.55 up to 3.75.
    result = find([track("trk_1", [2.1, 2.6, 3.3])], duration=None)

    assert spans(result) == [(1.75, 3.75)]
    assert all(r.start % 0.25 == 0 and r.end % 0.25 == 0 for r in result.time_ranges)


def test_an_unknown_label_lists_what_it_can_find() -> None:
    with pytest.raises(ToolError, match="can't find 'unicorn' on screen") as e:
        find([track("trk_1", [1.0, 1.5])], label="unicorn")
    assert "dog" in str(e.value) and "license_plate" in str(e.value)


def test_no_analysis_says_to_analyse_the_video_first() -> None:
    with pytest.raises(ToolError, match="analyse the video first"):
        find(None)


@pytest.mark.parametrize(
    "tracks",
    [
        [],
        [track("trk_p", [1.0, 1.5], label="person")],
        [track("usr_1", [1.0, 1.5], source="user")],
    ],
    ids=["nothing detected", "other labels only", "only drawn by hand"],
)
def test_a_label_no_detector_saw_is_an_error_and_never_a_guess(tracks: list[Track]) -> None:
    with pytest.raises(ToolError, match="no dog was seen on screen") as e:
        find(tracks)
    assert "re-analyse" in str(e.value)


def test_hand_drawn_tracks_do_not_count() -> None:
    result = find(
        [
            track("trk_1", [1.0, 1.5]),
            track("usr_1", [20.0, 20.5], source="user"),
        ]
    )

    assert spans(result) == [(0.75, 1.75)]
    assert result.track_ids == ["trk_1"]


def test_the_labels_are_the_coco_classes_plus_face_and_plate() -> None:
    assert {"person", "dog", "car", "traffic light", "tv", "hair drier"} <= ON_SCREEN_LABELS
    assert {"face", "license_plate"} <= ON_SCREEN_LABELS
    assert len(ON_SCREEN_LABELS) == 82


def test_cli_reads_a_tracks_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "tracks.json"
    tracks = [track("trk_1", [2.0, 2.5, 3.0])]
    path.write_text(TypeAdapter(list[Track]).dump_json(tracks).decode(), encoding="utf-8")

    code = main(["find_on_screen", "--tracks", str(path), "--args", '{"label": "dog"}'])

    assert code == 0
    assert json.loads(capsys.readouterr().out)["time_ranges"] == [{"start": 1.75, "end": 3.25}]


def find_after_cuts(tracks: list[Track], cuts: list[tuple[float, float]]):
    """find_on_screen for a dog, with ``cuts`` (source time) already on the timeline."""
    log = OpLog()
    for start, end in cuts:
        log.append(
            Cut(request_id="req_0", source="agent", time_range=TimeRange(start=start, end=end))
        )
    ctx = ToolContext("req_1", "agent", log=log, duration=60.0, tracks=tracks)
    return call_tool("find_on_screen", {"label": "dog"}, ctx)


def test_a_sighting_inside_an_earlier_cut_is_not_listed() -> None:
    # The dog at 1.5-2.5 is only inside the cut 1-3; the sighting at 6-8 is still on screen.
    dog = track("trk_1", [1.5, 2.0, 2.5, 6.0, 6.5, 7.0, 7.5, 8.0])

    result = find_after_cuts([dog], [(1.0, 3.0)])

    assert spans(result) == [(5.75, 8.25)]
    assert result.track_ids == ["trk_1"]


def test_a_sighting_across_an_earlier_cut_is_listed_as_the_pieces_either_side() -> None:
    dog = track("trk_1", [1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0])

    result = find_after_cuts([dog], [(2.0, 2.5)])

    assert spans(result) == [(0.75, 2.0), (2.5, 4.25)]


def test_a_dog_seen_only_inside_an_earlier_cut_is_already_cut() -> None:
    with pytest.raises(ToolError, match="every dog sighting is already cut"):
        find_after_cuts([track("trk_1", [1.5, 2.0, 2.5])], [(1.0, 3.0)])


def test_a_padding_sliver_beside_an_earlier_cut_is_not_listed() -> None:
    # Seen 5-7, padded to 4.75-7.25; the cut 5-7.2 leaves 4.75-5 and a 0.05 s sliver 7.2-7.25,
    # which is only padding, not a sighting.
    result = find_after_cuts([track("trk_1", [5.0, 5.5, 6.0, 6.5, 7.0])], [(5.0, 7.2)])
    assert spans(result) == [(4.75, 5.0)]
