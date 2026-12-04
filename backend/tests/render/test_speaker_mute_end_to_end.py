"""F-32 end to end, like F-30's: typed requests go through the planner, the plan executor, the
toolbox, the timeline and the renderer, and the export is silent exactly where speaker 2 talks.

No GPU and no model: the diarization is the hand-written fixture (S1 0.5-4.0, S2 3.5-6.0,
S1 6.5-8.0, S2 8.0-9.5), and the clip is a 10 s tone encoded with PyAV, so no ffmpeg CLI either.
"""

import json
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import pytest

from vibe.agent import Plan, execute_plan, plan_request
from vibe.agent.describe import describe
from vibe.contract import OpLog
from vibe.modules.diarize import Diarization, Interval
from vibe.render import export
from vibe.video import extract_audio

SECONDS, FPS, RATE = 10, 10, 16000
TONE_RMS = 0.25 / np.sqrt(2)
EDGE = 0.1
"""Seconds kept out of each check at an edge, for the fades and the AAC encoder's smear."""

FIXTURE = Path(__file__).parents[1] / "modules" / "diarization_two_speakers.json"
SPEAKERS = Diarization.model_validate(json.loads(FIXTURE.read_text(encoding="utf-8")))


@pytest.fixture(scope="module")
def clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """10 s, 32x32 at 10 fps, with a steady 440 Hz tone standing in for both voices."""
    path = tmp_path_factory.mktemp("f32") / "talk.mp4"
    per_frame = RATE // FPS
    t = np.arange(SECONDS * RATE) / RATE
    tone = (0.25 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    with av.open(str(path), "w") as out:
        video = out.add_stream("mpeg4", rate=FPS)
        video.width, video.height, video.pix_fmt = 32, 32, "yuv420p"
        sound = out.add_stream("aac", rate=RATE, layout="mono")
        for i in range(SECONDS * FPS):
            image = np.full((32, 32, 3), i * 2, dtype=np.uint8)
            out.mux(video.encode(av.VideoFrame.from_ndarray(image, format="rgb24")))
            frame = av.AudioFrame.from_ndarray(
                tone[None, i * per_frame : (i + 1) * per_frame], format="fltp", layout="mono"
            )
            frame.sample_rate, frame.pts = RATE, i * per_frame
            frame.time_base = Fraction(1, RATE)
            out.mux(sound.encode(frame))
        out.mux(video.encode())
        out.mux(sound.encode())
    return path


def ask(text: str, log: OpLog, request_id: str) -> str:
    plan = plan_request(text)
    assert isinstance(plan, Plan), plan
    done = execute_plan(
        plan, log, request_id=request_id, duration=float(SECONDS), diarization=SPEAKERS
    )
    assert done.ok, done.error
    return describe(plan, done)


@pytest.fixture(scope="module")
def rendered(clip: Path, tmp_path_factory: pytest.TempPathFactory):
    log = OpLog()
    replies = [
        ask("mute speaker 2", log, "req_1"),
        ask("unmute speaker 2 from 0:08 to 0:10", log, "req_2"),
        ask("mute 0:00 to 0:01", log, "req_3"),  # a plain time mute next to the speaker one
    ]
    out = tmp_path_factory.mktemp("f32-out") / "out.mp4"
    result = export(clip, log.state(), [], out, diarization=SPEAKERS)
    samples, rate = extract_audio(result.path)
    assert len(samples) / rate == pytest.approx(SECONDS, abs=0.05)  # mutes cut nothing
    return samples, rate, result, replies


def rms(rendered, start: float, end: float) -> float:
    samples, rate = rendered[0], rendered[1]
    part = samples[round((start + EDGE) * rate) : round((end - EDGE) * rate)]
    return float(np.sqrt(np.mean(np.square(part, dtype=np.float64))))


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (0.0, 1.0),  # the plain time mute
        (3.5, 6.0),  # speaker 2's first turn, overlap with S1 included
    ],
)
def test_muted_stretches_are_silent(rendered, start: float, end: float) -> None:
    assert rms(rendered, start, end) < 0.005


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (1.0, 3.5),  # only S1 talks
        (6.0, 8.0),  # S1, and a gap
        (8.0, 9.5),  # speaker 2 again, unmuted by the second request
        (9.5, 10.0),  # nobody
    ],
)
def test_the_rest_keeps_its_sound(rendered, start: float, end: float) -> None:
    assert rms(rendered, start, end) == pytest.approx(TONE_RMS, rel=0.2)


def test_the_export_says_who_else_was_silenced(rendered) -> None:
    result = rendered[2]
    assert result.also_silenced == (Interval(3.5, 4.0),)  # S1 talks over S2 there


def test_the_replies_name_the_speaker_as_the_user_does(rendered) -> None:
    replies = rendered[3]
    assert "speaker 2" in replies[0] and "S2" not in replies[0]
    assert replies[1].startswith("Unmuted speaker 2 ")
