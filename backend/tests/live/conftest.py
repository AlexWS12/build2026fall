"""A small test clip for the live sources, generated with the ffmpeg CLI once per test session.

Like the video tests, a missing ffmpeg skips these tests, and ``VIBE_REQUIRE_FFMPEG=1`` makes it
fail instead. No video is committed.
"""

import os
import shutil
import subprocess
from pathlib import Path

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
