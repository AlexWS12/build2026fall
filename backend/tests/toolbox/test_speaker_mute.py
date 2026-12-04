"""F-32: muting one speaker goes through the same ``mute`` tool as a time mute, checked
against the video's diarization. No GPU, no model: the hand-written fixture."""

import json
from pathlib import Path

import pytest

from vibe.contract import Mute, OpLog, TimeRange
from vibe.modules.diarize import Diarization
from vibe.toolbox import ToolContext, ToolError, call_tool

FIXTURE = Path(__file__).parents[1] / "modules" / "diarization_two_speakers.json"
SPEAKERS = Diarization.model_validate(json.loads(FIXTURE.read_text(encoding="utf-8")))
"""S1 0.5-4.0, S2 3.5-6.0, S1 6.5-8.0, S2 8.0-9.5, on a 10 s clip."""


def ctx(log: OpLog | None = None, diarization: Diarization | None = SPEAKERS) -> ToolContext:
    return ToolContext(
        request_id="req_1", source="agent", log=log, duration=10.0, diarization=diarization
    )


def test_a_speaker_mute_writes_one_mute_op_for_that_speaker() -> None:
    log = OpLog()

    call_tool("mute", {"speaker": "S2"}, ctx(log))

    (op,) = log.ops
    assert isinstance(op, Mute) and op.speaker == "S2" and op.time_range is None
    assert [(m.speaker, m.start, m.end) for m in log.state().mutes] == [("S2", 0, None)]


def test_a_speaker_mute_can_have_a_time_range() -> None:
    log = OpLog()
    call_tool("mute", {"speaker": "S1", "time_range": {"start": 6, "end": 9}}, ctx(log))
    assert log.ops[0].time_range == TimeRange(start=6, end=9)


def test_a_speaker_mute_without_a_diarization_is_refused_not_guessed() -> None:
    log = OpLog()
    with pytest.raises(ToolError, match="no speaker turns yet"):
        call_tool("mute", {"speaker": "S1"}, ctx(log, diarization=None))
    assert len(log.ops) == 0


@pytest.mark.parametrize("speaker", ["S3", "spk_1", "speaker 2"])
def test_an_unknown_speaker_is_refused_and_the_real_ones_are_listed(speaker: str) -> None:
    log = OpLog()
    with pytest.raises(ToolError, match=r"no speaker .* \(speakers: S1, S2\)"):
        call_tool("mute", {"speaker": speaker}, ctx(log))
    assert len(log.ops) == 0


def test_a_range_where_the_speaker_never_talks_is_refused() -> None:
    log = OpLog()
    # S2 talks 3.5-6.0 and 8.0-9.5; 6.0-8.0 is S1 and silence (end excluded on both sides).
    with pytest.raises(ToolError, match="S2 doesn't speak from 6s to 8s"):
        call_tool("mute", {"speaker": "S2", "time_range": {"start": 6, "end": 8}}, ctx(log))
    assert len(log.ops) == 0


def test_an_open_ended_range_counts_every_turn_after_its_start() -> None:
    log = OpLog()
    call_tool("mute", {"speaker": "S2", "time_range": {"start": 9}}, ctx(log))
    assert len(log.ops) == 1


# --- plain time mutes: exactly as before F-32 -------------------------------------------------


@pytest.mark.parametrize("diarization", [None, SPEAKERS])
def test_a_plain_time_mute_is_the_same_with_or_without_a_diarization(diarization) -> None:
    log = OpLog()

    call_tool("mute", {"time_range": {"start": 6, "end": 8}}, ctx(log, diarization))

    (op,) = log.ops
    assert isinstance(op, Mute) and op.speaker is None
    assert op.time_range == TimeRange(start=6, end=8)
    assert [(m.speaker, m.start, m.end) for m in log.state().mutes] == [(None, 6, 8)]


def test_a_whole_clip_mute_needs_no_diarization() -> None:
    log = OpLog()
    call_tool("mute", {}, ctx(log, diarization=None))
    assert log.ops[0].speaker is None and log.ops[0].time_range is None


# --- unmute -----------------------------------------------------------------------------------


def test_unmute_lifts_a_speaker_mute() -> None:
    log = OpLog()
    call_tool("mute", {"speaker": "S2"}, ctx(log))

    result = call_tool("unmute", {"speaker": "S2"}, ctx(log))

    assert log.state().mutes == [] and result.still_muted == []


def test_unmute_an_unknown_speaker_lists_the_real_ones() -> None:
    log = OpLog()
    call_tool("mute", {"speaker": "S2"}, ctx(log))
    with pytest.raises(ToolError, match=r"no speaker 'S7' \(speakers: S1, S2\)"):
        call_tool("unmute", {"speaker": "S7"}, ctx(log))


def test_unmute_still_lifts_a_speaker_mute_when_the_diarization_is_gone() -> None:
    """Lifting a mute brings sound back and changes no voice's id, so it isn't refused."""
    log = OpLog()
    call_tool("mute", {"speaker": "S2"}, ctx(log))

    call_tool("unmute", {"speaker": "S2"}, ctx(log, diarization=None))

    assert log.state().mutes == []


# --- mute_ranges with a speaker: the same checks as mute (#108 review) ------------------------


def test_mute_ranges_for_a_speaker_without_a_diarization_is_refused() -> None:
    log = OpLog()
    args = {"speaker": "S3", "time_ranges": [{"start": 1, "end": 2}]}
    with pytest.raises(ToolError, match="no speaker turns yet"):
        call_tool("mute_ranges", args, ctx(log, diarization=None))
    assert len(log.ops) == 0


def test_mute_ranges_for_an_unknown_speaker_is_refused() -> None:
    log = OpLog()
    args = {"speaker": "S3", "time_ranges": [{"start": 1, "end": 2}]}
    with pytest.raises(ToolError, match="no speaker 'S3'"):
        call_tool("mute_ranges", args, ctx(log))
    assert len(log.ops) == 0


def test_mute_ranges_for_a_real_speaker_writes_every_range() -> None:
    log = OpLog()
    args = {"speaker": "S2", "time_ranges": [{"start": 4, "end": 5}, {"start": 8.5, "end": 9}]}
    call_tool("mute_ranges", args, ctx(log))
    assert [op.speaker for op in log.ops] == ["S2", "S2"]
