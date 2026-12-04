"""F-65 phase 3: the timeline's ``apply_look`` ops in the export. The code is loaded by hash from
the project's ``generated/`` folder, checked again, and run through the sandbox between two
passes of the masks, so a look can never un-mask anything. A look that can't be loaded or run
fails the export; a timeline with looks is never exported without them."""

from pathlib import Path

import numpy as np
import pytest
from pydantic import TypeAdapter
from render_clip import FRAMES

from vibe.contract import AddMask, ApplyLook, Effect, OpLog, TimelineState, TimeRange, Track
from vibe.live.rules import check_live_rules
from vibe.modules.codegen import (
    Generated,
    StoredCodeError,
    check,
    load_looks,
    project_look,
    store,
    timeline_look,
)
from vibe.render import LookFailed, UnsupportedEdit, export
from vibe.video import VideoReader

HERE = Path(__file__).parent
TRACKS = TypeAdapter(list[Track]).validate_json((HERE / "render_session.tracks.json").read_bytes())
INNER = (slice(80, 160), slice(100, 220))  # well inside trk_1's box (rows, columns)
CORNER = (slice(0, 40), slice(0, 50))  # outside the box and its padding

WHITE = check("def edit_frame(frame, t):\n    return np.full_like(frame, 255)\n")
INVERT = check("def edit_frame(frame, t):\n    return 255 - frame\n")
FAILS = check("def edit_frame(frame, t):\n    return frame[:2]\n")


def keep(folder: Path, code) -> str:
    return store.save(folder, Generated(code.source, "stub"), code).sha256


def timeline(*looks: tuple[str, TimeRange | None], masked: bool = True) -> TimelineState:
    log = OpLog()
    if masked:
        log.append(
            AddMask(request_id="r_0", source="agent", targets=["trk_1"], effect=Effect(type="box"))
        )
    for i, (sha, time_range) in enumerate(looks, start=1):
        log.append(
            ApplyLook(
                request_id=f"r_{i}",
                source="agent",
                code_sha256=sha,
                description="a look",
                time_range=time_range,
            )
        )
    return log.state()


def mean_at(path: Path, t: float, region: tuple[slice, slice]) -> float:
    with VideoReader(path) as reader:
        return float(reader.read_at(t).image[region].astype(np.float64).mean())


def test_an_applied_look_is_exported_and_the_mask_is_drawn_after_it(
    pattern_clip: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "generated"
    state = timeline((keep(folder, WHITE), None))
    out = tmp_path / "out" / "looked.mp4"

    result = export(pattern_clip, state, TRACKS, out, look=project_look(folder, state))

    assert result.frames == FRAMES
    for t in (0.2, 1.5, 2.8):
        assert mean_at(out, t, CORNER) > 240  # the look, everywhere...
        assert mean_at(out, t, INNER) < 15  # ...but the black box is drawn after it


def test_an_inverting_look_cannot_turn_a_black_box_white(
    pattern_clip: Path, tmp_path: Path
) -> None:
    """Masks only before the look would show here: inverted, the black box would be white."""
    folder = tmp_path / "generated"
    state = timeline((keep(folder, INVERT), None))
    out = tmp_path / "out" / "inverted.mp4"
    export(pattern_clip, state, TRACKS, out, look=project_look(folder, state))
    assert mean_at(out, 1.0, INNER) < 15


def test_looks_run_in_order_and_only_inside_their_range(pattern_clip: Path, tmp_path: Path) -> None:
    folder = tmp_path / "generated"
    white, invert = keep(folder, WHITE), keep(folder, INVERT)
    # White over 1-2 s, then invert over 0-2 s: black (inverted white) in 1-2, inverted in 0-1.
    state = timeline((white, TimeRange(start=1, end=2)), (invert, TimeRange(start=0, end=2)))
    out = tmp_path / "out" / "ranges.mp4"
    plain = tmp_path / "out" / "plain.mp4"

    export(pattern_clip, state, TRACKS, out, look=project_look(folder, state))
    export(pattern_clip, timeline(), TRACKS, plain)

    assert mean_at(out, 1.5, CORNER) < 15  # white, then inverted
    assert mean_at(out, 0.5, CORNER) == pytest.approx(255 - mean_at(plain, 0.5, CORNER), abs=12)
    assert mean_at(out, 2.5, CORNER) == pytest.approx(mean_at(plain, 2.5, CORNER), abs=3)


def test_a_timeline_with_looks_is_never_exported_without_them(
    pattern_clip: Path, tmp_path: Path
) -> None:
    state = timeline((keep(tmp_path / "generated", WHITE), None))
    with pytest.raises(UnsupportedEdit, match="generated looks"):
        export(pattern_clip, state, TRACKS, tmp_path / "out" / "nolook.mp4")
    assert not (tmp_path / "out").exists()


def test_missing_or_changed_code_is_refused_before_anything_runs(tmp_path: Path) -> None:
    folder = tmp_path / "generated"
    sha = keep(folder, WHITE)
    state = timeline((sha, None), ("b" * 64, None))
    with pytest.raises(StoredCodeError, match="no generated code bbbbbbbbbbbb"):
        project_look(folder, state)

    (folder / f"{sha}.py").write_text("def edit_frame(frame, t):\n    return frame\n")
    with pytest.raises(StoredCodeError, match="changed on disk"):
        load_looks(folder, timeline((sha, None)))


def test_a_look_that_fails_fails_the_export_and_leaves_nothing(
    pattern_clip: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "generated"
    state = timeline((keep(folder, FAILS), None))
    out_dir = tmp_path / "out"
    with pytest.raises(LookFailed):
        export(
            pattern_clip, state, TRACKS, out_dir / "failed.mp4", look=project_look(folder, state)
        )
    assert list(out_dir.iterdir()) == []


def test_timeline_look_needs_every_look_s_code() -> None:
    state = timeline(("c" * 64, None), masked=False)
    assert timeline_look(timeline(masked=False), {}) is None
    with pytest.raises(ValueError, match="no code given"):
        timeline_look(state, {})


def test_live_mode_refuses_a_timeline_with_looks() -> None:
    with pytest.raises(UnsupportedEdit, match="generated looks"):
        check_live_rules(timeline(("c" * 64, None), masked=False), frozenset({"face"}))
