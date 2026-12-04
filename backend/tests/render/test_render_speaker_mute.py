"""F-32: the renderer turns speaker mutes into that speaker's turns. No GPU, no model: the
hand-written diarization fixture.

Fixture, on a 10 s clip: S1 0.5-4.0, S2 3.5-6.0 (they overlap 3.5-4.0), S1 6.5-8.0,
S2 8.0-9.5. At 10 samples a second, sample ``i`` is at ``i / 10`` s and fades are 0 samples.
"""

import json
from pathlib import Path

import numpy as np
import pytest

from vibe.contract import Cut, Mute, Op, OpLog, TimelineState, TimeRange, Unmute
from vibe.modules.diarize import Diarization, Interval
from vibe.render import UnsupportedEdit
from vibe.render.audio import apply_audio_edits, check_audio, render_audio, resolve_speaker_mutes

FIXTURE = Path(__file__).parents[1] / "modules" / "diarization_two_speakers.json"
SPEAKERS = Diarization.model_validate(json.loads(FIXTURE.read_text(encoding="utf-8")))

RATE = 10
SAMPLES = np.arange(1, 101, dtype=np.float32)  # 10 s; sample i holds i + 1, so 0 means silenced


def state_of(*ops: Op) -> TimelineState:
    log = OpLog()
    for i, op in enumerate(ops):
        log.append(op.model_copy(update={"request_id": f"r_{i}"}))
    return log.state()


def mute(speaker: str | None = None, start: float = 0.0, end: float | None = None) -> Mute:
    return Mute(
        request_id="r", source="agent", speaker=speaker, time_range=TimeRange(start=start, end=end)
    )


def silent(out: np.ndarray) -> list[int]:
    return np.flatnonzero(out == 0).tolist()


def samples(start: float, end: float) -> list[int]:
    return list(range(round(start * RATE), round(end * RATE)))


# --- speaker mutes ----------------------------------------------------------------------------


def test_muting_a_speaker_silences_exactly_their_turns() -> None:
    out = render_audio(SAMPLES, RATE, state_of(mute("S2")), SPEAKERS)

    assert silent(out) == samples(3.5, 6.0) + samples(8.0, 9.5)
    assert len(out) == len(SAMPLES)


def test_a_speaker_mute_with_a_range_covers_only_their_turns_inside_it() -> None:
    out = render_audio(SAMPLES, RATE, state_of(mute("S2", 5.0, 9.0)), SPEAKERS)
    assert silent(out) == samples(5.0, 6.0) + samples(8.0, 9.0)


def test_the_resolved_spans_keep_the_speaker_op_and_request() -> None:
    state = state_of(mute("S2"))
    (original,) = state.mutes

    resolved = resolve_speaker_mutes(state, SPEAKERS).state

    assert [(m.start, m.end) for m in resolved.mutes] == [(3.5, 6.0), (8.0, 9.5)]
    assert {(m.speaker, m.op_id, m.request_id) for m in resolved.mutes} == {
        ("S2", original.op_id, original.request_id)
    }
    assert [m.speaker for m in resolved.mutes_at(5.0)] == ["S2"]  # the per-frame lookup
    assert resolved.mutes_at(7.0) == []


def test_part_of_a_speaker_mute_can_be_unmuted() -> None:
    lift = Unmute(
        request_id="r", source="agent", speaker="S2", time_range=TimeRange(start=4.0, end=5.0)
    )
    out = render_audio(SAMPLES, RATE, state_of(mute("S2"), lift), SPEAKERS)
    assert silent(out) == samples(3.5, 4.0) + samples(5.0, 6.0) + samples(8.0, 9.5)


def test_a_speaker_mute_and_a_cut_line_up_in_source_time() -> None:
    cut = Cut(request_id="r", source="agent", time_range=TimeRange(start=0.0, end=5.0))
    out = render_audio(SAMPLES, RATE, state_of(mute("S2"), cut), SPEAKERS)
    # 5 s cut: S2's 5.0-6.0 is now at 0.0-1.0, and 8.0-9.5 at 3.0-4.5.
    assert len(out) == 50
    assert silent(out) == list(range(0, 10)) + list(range(30, 45))


def test_chunks_render_the_same_as_the_whole_clip_with_fades() -> None:
    rate = 1000  # 10 ms fades are 10 samples here
    clip = np.linspace(0.1, 1.0, 10 * rate, dtype=np.float32)
    state = state_of(mute("S2"), mute(None, 1.0, 2.0))
    whole = render_audio(clip, rate, state, SPEAKERS)

    resolved = resolve_speaker_mutes(state, SPEAKERS).state
    chunked = np.concatenate(
        [
            apply_audio_edits(clip[i : i + 777], rate, resolved, first_sample=i)
            for i in range(0, len(clip), 777)
        ]
    )

    assert np.array_equal(whole, chunked)
    assert whole[round(3.6 * rate)] == 0 and whole[round(7.0 * rate)] != 0


# --- overlapped speech -----------------------------------------------------------------------


def test_overlap_is_muted_too_and_reported() -> None:
    result = resolve_speaker_mutes(state_of(mute("S2")), SPEAKERS)
    # S1 talks 0.5-4.0, so muting S2 at 3.5-4.0 silences S1 there as well.
    assert result.also_silenced == (Interval(3.5, 4.0),)
    assert result.also_silenced_seconds == pytest.approx(0.5)


def test_nothing_is_reported_when_the_mute_misses_the_overlap() -> None:
    assert resolve_speaker_mutes(state_of(mute("S2", 5.0)), SPEAKERS).also_silenced == ()


def test_nothing_is_reported_when_everyone_talking_there_is_muted() -> None:
    result = resolve_speaker_mutes(state_of(mute("S1"), mute("S2")), SPEAKERS)
    assert result.also_silenced == ()


def test_nothing_is_reported_where_all_audio_is_muted_anyway() -> None:
    result = resolve_speaker_mutes(state_of(mute("S2"), mute(None, 3.0, 3.8)), SPEAKERS)
    assert result.also_silenced == (Interval(3.8, 4.0),)


def test_cut_time_isnt_reported() -> None:
    cut = Cut(request_id="r", source="agent", time_range=TimeRange(start=3.6, end=3.8))
    result = resolve_speaker_mutes(state_of(mute("S2"), cut), SPEAKERS)
    assert result.also_silenced == (Interval(3.5, 3.6), Interval(3.8, 4.0))


# --- refusals ---------------------------------------------------------------------------------


def test_a_speaker_the_diarization_doesnt_have_is_refused() -> None:
    state = state_of(mute("S3"))
    with pytest.raises(UnsupportedEdit, match="doesn't have .*S3.*it has S1, S2"):
        render_audio(SAMPLES, RATE, state, SPEAKERS)
    with pytest.raises(UnsupportedEdit, match="S3"):
        check_audio(state, SPEAKERS)


def test_a_speaker_mute_without_a_diarization_is_refused() -> None:
    with pytest.raises(UnsupportedEdit, match="no speaker turns"):
        check_audio(state_of(mute("S2")))


# --- plain time mutes: exactly as before F-32 -----------------------------------------------


@pytest.mark.parametrize("diarization", [None, SPEAKERS])
def test_a_plain_time_mute_renders_exactly_as_before(diarization) -> None:
    state = state_of(mute(None, 1.0, 2.5))

    out = render_audio(SAMPLES, RATE, state, diarization)

    assert silent(out) == samples(1.0, 2.5)
    assert np.array_equal(out, render_audio(SAMPLES, RATE, state))
    result = resolve_speaker_mutes(state, diarization)
    assert result.state == state and result.also_silenced == ()


def test_a_timeline_without_speaker_mutes_needs_no_diarization() -> None:
    check_audio(state_of(mute(None, 1.0, 2.0)))  # no error
