"""A small test clip for the live sources, generated with the ffmpeg CLI once per test session.

Like the video tests, a missing ffmpeg skips these tests, and ``VIBE_REQUIRE_FFMPEG=1`` makes it
fail instead. No video is committed.
"""

import os
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np
import pytest

WIDTH, HEIGHT, FPS, FRAMES = 160, 120, 30, 30  # keep in step with test_source.py


@pytest.fixture(scope="session")
def live_clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """160×120, 30 fps, one second of ffmpeg's moving test pattern (30 frames)."""
    if shutil.which("ffmpeg") is None:
        message = "ffmpeg is not on PATH (needed to generate the test clip)"
        if os.environ.get("VIBE_REQUIRE_FFMPEG") == "1":
            pytest.fail(message)
        pytest.skip(message)
    path = tmp_path_factory.mktemp("live") / "live.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc2=s={WIDTH}x{HEIGHT}:r={FPS}:d={FRAMES / FPS}",
            "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p",
            str(path),
        ],
        check=True,
    )  # fmt: skip
    return path


class FakeCamera:
    """Stands in for a virtual camera: keeps a copy of every frame sent and opens no device.

    ``fail_after`` makes ``send`` raise once that many frames have been sent, to test a camera
    that stops. ``closed`` and ``close_calls`` record whether and how often it was closed.
    """

    def __init__(
        self, width: int, height: int, fps: float, *, fail_after: int | None = None
    ) -> None:
        self.width, self.height, self.fps = width, height, fps
        self.fail_after = fail_after
        self.sent: list[np.ndarray] = []
        self.closed = False
        self.close_calls = 0

    @property
    def device(self) -> str:
        return "OBS Virtual Camera"

    def send(self, frame: np.ndarray) -> None:
        if self.fail_after is not None and len(self.sent) >= self.fail_after:
            raise RuntimeError("boom")
        self.sent.append(np.array(frame, copy=True))

    def sleep_until_next_frame(self) -> None:
        time.sleep(0.002)

    def close(self) -> None:
        self.close_calls += 1
        self.closed = True
