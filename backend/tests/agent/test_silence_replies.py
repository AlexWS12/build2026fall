"""F-23: "cut the silences" from the chat's text to the timeline and the reply, on made-up levels.

The planner reads the request, the executor runs find_silences then cut_ranges, and the reply
lists the parts in on-screen time (earlier cuts taken out), as F-22's does.
"""

from collections.abc import Sequence

from vibe.agent import Plan, execute_plan, plan_request
from vibe.agent.describe import describe, explain_failure
from vibe.contract import Cut, OpLog, TimeRange
from vibe.toolbox import LoudnessError

HOP = 0.02


class Levels:
    def __init__(self, duration: float, pauses: Sequence[tuple[float, float]]) -> None:
        self.values = [
            -70.0 if any(a <= (i + 0.5) * HOP < b for a, b in pauses) else -20.0
            for i in range(round(duration / HOP))
        ]

    def levels(self) -> tuple[float, Sequence[float]]:
        return HOP, self.values


class Deaf:
    def levels(self) -> tuple[float, Sequence[float]]:
        raise LoudnessError("it has no sound")


def run(text: str, loudness, log: OpLog | None = None, duration: float = 20.0, **kw):
    plan = plan_request(text)
    assert isinstance(plan, Plan), plan
    log = OpLog() if log is None else log
    done = execute_plan(
        plan, log, request_id="r_s", duration=duration, loudness=loudness, commit=True, **kw
    )
    return plan, done, log


def test_the_reply_counts_and_lists_the_silent_parts() -> None:
    plan, done, log = run("cut the silences", Levels(20, [(2, 4), (10, 13)]))

    assert done.ok, done.error
    assert describe(plan, done) == (
        "Cut 2 silent parts, pauses of 1 s or more (0:02.2–0:03.8, 0:10.2–0:12.8)."
    )
    assert [(c.start, c.end) for c in log.state().cuts] == [(2.15, 3.85), (10.15, 12.85)]


def test_one_part_is_the_silent_part_and_the_length_asked_is_said() -> None:
    plan, done, _ = run("cut the pauses longer than 2 seconds", Levels(20, [(2, 3.5), (10, 13)]))

    assert done.ok, done.error
    assert describe(plan, done) == "Cut the silent part, pauses of 2 s or more (0:10.2–0:12.8)."


def test_times_in_the_reply_are_on_screen_after_an_earlier_cut() -> None:
    log = OpLog()
    log.append(Cut(request_id="r_0", source="agent", time_range=TimeRange(start=0, end=5)))

    plan, done, _ = run("cut the silences", Levels(20, [(10, 13)]), log=log)

    assert done.ok, done.error
    # Source 10.15-12.85 plays at 5.15-7.85 once the first 5 s are gone.
    assert describe(plan, done) == "Cut the silent part, pauses of 1 s or more (0:05.2–0:07.8)."
    assert [(c.start, c.end) for c in log.state().cuts] == [(0, 5), (10.15, 12.85)]


def test_a_time_range_is_on_screen_time_too() -> None:
    log = OpLog()
    log.append(Cut(request_id="r_0", source="agent", time_range=TimeRange(start=0, end=5)))

    # On screen 0:05-0:10 is source 10-15: only the pause there, not the one at 2-4 (cut anyway)
    # nor the one at 16-18.
    _, done, _ = run(
        "cut the silences from 0:05 to 0:10", Levels(20, [(10, 13), (16, 18)]), log=log
    )

    assert done.ok, done.error
    assert done.steps[0].result["time_ranges"] == [{"start": 10.15, "end": 12.85}]


def test_a_video_with_no_sound_is_refused_and_nothing_is_cut() -> None:
    plan, done, log = run("cut the silences", Deaf())

    assert not done.ok
    assert explain_failure(plan, done) == (
        "I couldn't do that: couldn't listen to this video: it has no sound. Nothing was changed."
    )
    assert log.ops == ()


def test_all_silence_is_refused_and_nothing_is_cut() -> None:
    plan, done, log = run("remove the dead air", Levels(20, [(0, 20)]))

    assert not done.ok
    assert "nothing can be heard" in explain_failure(plan, done)
    assert log.ops == ()


def test_a_dry_run_writes_nothing() -> None:
    plan = plan_request("cut the silences")
    log = OpLog()

    done = execute_plan(
        plan, log, request_id="r_s", duration=20.0, loudness=Levels(20, [(2, 4)]), commit=False
    )

    assert done.ok
    assert len(done.ops) == 1
    assert log.ops == ()


def test_one_pause_split_by_an_earlier_cut_is_one_silent_part_in_the_reply() -> None:
    # Dry run 5: the pause at 10-17 has a cut at 12-15 inside it. Two source pieces are cut
    # (10.15-12 and 15-16.85), but on screen they touch at 0:12: one pause, said as one.
    log = OpLog()
    log.append(Cut(request_id="r_0", source="agent", time_range=TimeRange(start=12, end=15)))

    plan, done, _ = run("cut the silences", Levels(20, [(2, 4), (10, 17)]), log=log)

    assert done.ok, done.error
    assert describe(plan, done) == (
        "Cut 2 silent parts, pauses of 1 s or more (0:02.2–0:03.8, 0:10.2–0:13.8)."
    )
    # The ranges written are still the source pieces.
    assert done.steps[0].result["time_ranges"] == [
        {"start": 2.15, "end": 3.85},
        {"start": 10.15, "end": 12.0},
        {"start": 15.0, "end": 16.85},
    ]
