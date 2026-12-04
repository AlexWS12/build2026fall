"""F-23: ``find_silences`` finds the pauses from the sound's levels, padded, and refuses rather
than guess. Levels are made up here (``levels``), so no audio, ffmpeg or GPU is needed."""

from collections.abc import Sequence

import pytest

from vibe.contract import Cut, OpLog, TimeRange
from vibe.modules.transcribe import Segment, Transcript, Word
from vibe.toolbox import TOOLS, LoudnessError, ToolContext, ToolError, call_tool
from vibe.toolbox.silence import SILENCE_PAD_S

HOP = 0.02
TALK, QUIET = -20.0, -70.0


def levels(duration: float, pauses: Sequence[tuple[float, float]], quiet: float = QUIET) -> list:
    """One level per hop: ``TALK`` everywhere but in ``pauses``."""
    out = []
    for i in range(round(duration / HOP)):
        t = (i + 0.5) * HOP
        out.append(quiet if any(a <= t < b for a, b in pauses) else TALK)
    return out


class Levels:
    def __init__(self, values: Sequence[float], hop: float = HOP) -> None:
        self.values, self.hop, self.asked = list(values), hop, 0

    def levels(self) -> tuple[float, Sequence[float]]:
        self.asked += 1
        return self.hop, self.values


class Deaf:
    def levels(self) -> tuple[float, Sequence[float]]:
        raise LoudnessError("it has no sound")


def find(values, duration: float | None = 10.0, log: OpLog | None = None, **args):
    ctx = ToolContext(
        "req_s",
        "agent",
        log=log,
        duration=duration,
        loudness=values if hasattr(values, "levels") else Levels(values),
        transcript=args.pop("transcript", None),
    )
    return call_tool("find_silences", args, ctx)


def spans(result) -> list[tuple[float, float]]:
    return [(r.start, r.end) for r in result.time_ranges]


def test_each_long_pause_is_found_with_quiet_kept_beside_the_words() -> None:
    found = find(levels(10, [(2, 4), (6, 6.5)]))

    # 6-6.5 is under the default 1 s. 0.15 s stays on each side of 2-4.
    assert spans(found) == [(2.0 + SILENCE_PAD_S, 4.0 - SILENCE_PAD_S)]
    assert found.min_seconds == 1.0
    assert found.seconds == pytest.approx(1.7)
    assert found.words_kept is False


def test_a_shorter_minimum_takes_the_short_pause_too() -> None:
    found = find(levels(10, [(2, 4), (6, 6.5)]), min_seconds=0.5)

    assert spans(found) == [(2.15, 3.85), (6.15, 6.35)]


def test_a_longer_minimum_leaves_shorter_pauses_alone() -> None:
    found = find(levels(10, [(2, 4), (5, 8)]), min_seconds=2.5)

    assert spans(found) == [(5.15, 7.85)]


def test_quiet_at_the_very_start_and_end_is_cut_to_the_edge() -> None:
    found = find(levels(10, [(0, 1.5), (8.5, 10)]))

    # No words before the start or after the end, so no quiet is kept there.
    assert spans(found) == [(0.0, 1.35), (8.65, 10.0)]


def test_audio_that_ends_before_the_video_is_silence_after() -> None:
    found = find(levels(8, [(2, 4)]), duration=10.0)

    assert spans(found) == [(2.15, 3.85), (8.15, 10.0)]


def test_a_noisy_room_still_has_pauses() -> None:
    # The pauses are only 25 dB under the talk (fans, traffic): the threshold follows the clip.
    found = find(levels(10, [(2, 4), (6, 8)], quiet=-45.0))

    assert spans(found) == [(2.15, 3.85), (6.15, 7.85)]


def test_a_click_inside_a_pause_does_not_end_it() -> None:
    values = levels(10, [(2, 5)])
    values[round(3.5 / HOP)] = TALK  # one 20 ms tap

    assert spans(find(values)) == [(2.15, 4.85)]


def test_a_quiet_word_in_the_transcript_is_kept() -> None:
    # Said at 3.0-3.3 under the threshold (a whisper): the transcript keeps it, padded.
    said = Transcript(
        model="stub",
        language="en",
        segments=[
            Segment(
                start=3.0,
                end=3.3,
                text="psst",
                words=[Word(start=3.0, end=3.3, text="psst", probability=0.9)],
            )
        ],
    )
    found = find(levels(10, [(1, 5)]), transcript=said)

    # The word's own padding and the pause's both stay: 2.84-3.46 is the word, padded.
    assert spans(found) == [(1.15, 2.69), (3.61, 4.85)]
    assert found.words_kept is True


def test_only_inside_the_time_range_given() -> None:
    found = find(levels(10, [(1, 3), (6, 8)]), time_range={"start": 5, "end": 10})

    assert spans(found) == [(6.15, 7.85)]


def test_a_looser_threshold_also_takes_parts_that_are_only_quieter() -> None:
    # 6-8 is 15 dB under the talk but far over the quiet: not a pause, unless asked.
    values = levels(10, [(1, 3)], quiet=-70.0)
    values = [(-35.0 if 6 <= (i + 0.5) * HOP < 8 else v) for i, v in enumerate(values)]

    assert spans(find(values)) == [(1.15, 2.85)]
    assert spans(find(values, threshold_db=10)) == [(1.15, 2.85), (6.15, 7.85)]


def test_the_same_levels_give_the_same_ranges() -> None:
    values = levels(10, [(2, 4), (6, 8)])

    assert find(values) == find(values)


# --- Earlier cuts -------------------------------------------------------------------------


def earlier(log: OpLog, start: float, end: float) -> None:
    log.append(Cut(request_id="req_0", source="agent", time_range=TimeRange(start=start, end=end)))


def test_a_pause_already_cut_is_not_found_again() -> None:
    log = OpLog()
    earlier(log, 1.5, 4.5)

    found = find(levels(10, [(2, 4), (6, 8)]), log=log)

    assert spans(found) == [(6.15, 7.85)]


def test_the_quiet_either_side_of_an_earlier_cut_is_one_pause() -> None:
    # 0.6 s of quiet each side of a cut: 1.2 s on screen, one pause, cut in two pieces.
    log = OpLog()
    earlier(log, 3.6, 5.0)

    found = find(levels(10, [(3.0, 3.6), (5.0, 5.6)]), log=log)

    assert spans(found) == [(3.15, 3.6), (5.0, 5.45)]


def test_words_already_cut_dont_split_the_pause_beside_the_cut() -> None:
    # Dry run 4: a word inside an earlier cut, at its edge (3.62-4.0), still got its padding,
    # which reached back onto the quiet before the cut, split the pause, and it was missed.
    log = OpLog()
    earlier(log, 3.6, 5.0)
    gone_word = Transcript(
        model="stub",
        language="en",
        segments=[
            Segment(
                start=3.62,
                end=4.0,
                text="weather",
                words=[Word(start=3.62, end=4.0, text="weather", probability=0.9)],
            )
        ],
    )
    values = levels(10, [(3.0, 3.6), (5.0, 5.6)])

    assert spans(find(values, log=log, transcript=gone_word)) == [(3.15, 3.6), (5.0, 5.45)]


@pytest.mark.parametrize("duration", [10.0, 9.99])  # 9.99: the last hop is a part one
def test_everything_left_being_silent_is_refused(duration: float) -> None:
    log = OpLog()
    earlier(log, 4, 6)  # took all the talk out

    with pytest.raises(ToolError, match="would cut the whole video"):
        find(levels(10, [(0, 4), (6, 10)]), duration=duration, log=log)


def test_a_video_already_cut_away_is_refused() -> None:
    log = OpLog()
    earlier(log, 0, 10)  # written directly: cut_range itself would refuse this

    with pytest.raises(ToolError, match="already cut"):
        find(levels(10, [(2, 4)]), log=log)


# --- Refusals -----------------------------------------------------------------------------


def test_nothing_to_listen_with_is_refused() -> None:
    ctx = ToolContext("req_s", "agent", duration=10.0)

    with pytest.raises(ToolError, match="nothing here can listen"):
        call_tool("find_silences", {}, ctx)


def test_a_video_with_no_sound_is_refused_with_the_reason() -> None:
    with pytest.raises(ToolError, match="couldn't listen to this video: it has no sound"):
        find(Deaf())


def test_all_silence_is_refused_instead_of_cutting_everything() -> None:
    with pytest.raises(ToolError, match="nothing can be heard"):
        find([-120.0] * 500)


def test_sound_that_never_drops_is_refused() -> None:
    # Music all through: no pause can be told apart.
    with pytest.raises(ToolError, match="never drops"):
        find([-20.0 - (i % 7) for i in range(500)])


def test_no_pause_long_enough_is_refused_and_suggests_a_shorter_one() -> None:
    with pytest.raises(ToolError, match="no pause of 3 s or longer was found; try a shorter"):
        find(levels(10, [(2, 4)]), min_seconds=3)


def test_no_pause_in_the_range_says_where_it_looked() -> None:
    with pytest.raises(ToolError, match="from 5s to 10s"):
        find(levels(10, [(2, 4)]), time_range={"start": 5, "end": 10})


@pytest.mark.parametrize("seconds", [0.1, 0, 601])
def test_a_minimum_out_of_bounds_is_bad_arguments(seconds: float) -> None:
    with pytest.raises(ToolError, match="bad arguments"):
        find(levels(10, [(2, 4)]), min_seconds=seconds)


def test_levels_are_only_measured_when_asked() -> None:
    lazy = Levels(levels(10, [(2, 4)]))
    ToolContext("req_s", "agent", loudness=lazy)  # building a context measures nothing

    assert lazy.asked == 0
    find(lazy)
    assert lazy.asked == 1


def test_the_planner_can_chain_it_into_cut_ranges() -> None:
    spec = TOOLS["find_silences"]

    assert spec.kind == "query"
    assert spec.returns == "time_ranges"
    assert spec.ref_args == {"time_range": "time_range"}


def test_the_found_ranges_cut_in_one_request() -> None:
    log = OpLog()
    found = find(levels(10, [(2, 4), (6, 8)]))

    call_tool(
        "cut_ranges",
        {"time_ranges": [r.model_dump() for r in found.time_ranges]},
        ToolContext("req_cut", "agent", log=log, duration=10.0),
    )

    assert [(c.start, c.end) for c in log.state().cuts] == [(2.15, 3.85), (6.15, 7.85)]
    assert {op.request_id for op in log.ops} == {"req_cut"}
