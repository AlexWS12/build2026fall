"""Live "only I am visible" (F-52 on F-53): the enrolled person stays visible, everyone else is
masked, and every doubt masks. Synthetic frames, colour stub detectors and the stub embedder, so
no model or GPU.

Each frame has two people: "me" (a white body with a red face) on the left, and someone else (a
green body with a blue face) on the right.
"""

from pathlib import Path

import numpy as np
import pytest

from vibe.contract import AddRule, Effect, OpLog, Rule, TimelineState
from vibe.live.__main__ import main
from vibe.live.analyze import LiveAnalyzer
from vibe.live.pipeline import LivePipeline, OutputFrame
from vibe.live.rules import rule_masker
from vibe.live.source import LiveFrame
from vibe.modules.identity import IdentityLabeler, Template, save
from vibe.modules.identity.embedder import StubEmbedder
from vibe.modules.vision.detectors import make_detector
from vibe.modules.vision.tracking import IouTracker

WIDTH, HEIGHT, FPS = 160, 120, 30
ME_BODY = (slice(20, 115), slice(10, 50))
ME_FACE = (slice(25, 45), slice(20, 40))
OTHER_BODY = (slice(20, 115), slice(100, 140))
OTHER_FACE = (slice(25, 45), slice(110, 130))
WHITE, RED, GREEN, BLUE = (255, 255, 255), (255, 0, 0), (0, 255, 0), (0, 0, 255)
DETECTORS = (
    "stub:color=white,label=person",
    "stub:color=green,label=person",
    "stub:color=red,label=face",
    "stub:color=blue,label=face",
)


def make_frame(index: int) -> LiveFrame:
    image = np.full((HEIGHT, WIDTH, 3), 128, dtype=np.uint8)
    image[ME_BODY] = WHITE
    image[ME_FACE] = RED
    image[OTHER_BODY] = GREEN
    image[OTHER_FACE] = BLUE
    return LiveFrame(index=index, t=index / FPS, image=image)


def only_me() -> TimelineState:
    rule = Rule(category="person", except_identities=["id_me"], effect=Effect(type="box"))
    return TimelineState(rules=[rule])


def template_of(colour: tuple[int, int, int]) -> Template:
    vector = StubEmbedder().embed(np.full((8, 8, 3), colour, dtype=np.uint8), (0.0, 0.0, 1.0, 1.0))
    assert vector is not None
    return Template("id_me", StubEmbedder.name, vector, 5)


def run(identity: IdentityLabeler | None, frames: int = 60) -> list[OutputFrame]:
    detectors = [make_detector(spec) for spec in DETECTORS]
    analyzer = LiveAnalyzer(detectors, IouTracker(), every=3, identity=identity)
    pipeline = LivePipeline(rule_masker(only_me()), analyzer, delay=1.0)
    out: list[OutputFrame] = []
    for i in range(frames):
        out.extend(pipeline.push(make_frame(i)))
    out.extend(pipeline.finish())
    return out


def drawn(outs: list[OutputFrame]) -> list[OutputFrame]:
    """The frames drawn normally. The last two come after the last detection (frame 57) and are
    masked whole, as in every live run."""
    assert all(out.masked_whole for out in outs[58:])
    kept = outs[:58]
    assert not any(out.masked_whole for out in kept)
    return kept


def untouched(out: OutputFrame, region: tuple[slice, slice]) -> bool:
    return np.array_equal(out.image[region], make_frame(out.index).image[region])


CONFIRMED_BY = 0.6
"""The identity holds from its second match (frame 3, 0.1 s), never backwards (#84 review): the
keyframe before that stays unidentified, and its mask holds HOLD_SECONDS (0.5 s) past it."""


def test_only_the_enrolled_person_stays_visible() -> None:
    identity = IdentityLabeler(template_of(RED), StubEmbedder())
    outs = drawn(run(identity))
    assert not untouched(outs[0], ME_BODY), "me shown before the identity was confirmed"
    for out in outs:
        if out.t >= CONFIRMED_BY:
            assert untouched(out, ME_BODY), f"me masked on frame {out.index}"
        assert not untouched(out, OTHER_BODY), f"other shown on frame {out.index}"
        assert not out.image[OTHER_FACE].any(), f"other's face not boxed on frame {out.index}"
    assert identity.stats.matches > 0 and identity.stats.no_matches > 0


def test_without_identity_everyone_is_masked() -> None:
    for out in drawn(run(None)):
        assert not out.image[ME_FACE].any()
        assert not out.image[OTHER_FACE].any()


def test_the_template_decides_who_is_kept() -> None:
    for out in drawn(run(IdentityLabeler(template_of(BLUE), StubEmbedder()))):
        assert not out.image[ME_FACE].any()
        if out.t >= CONFIRMED_BY:
            assert untouched(out, OTHER_BODY)


def test_a_template_of_nobody_on_camera_keeps_everyone_masked() -> None:
    for out in drawn(run(IdentityLabeler(template_of(GREEN), StubEmbedder()))):
        assert not out.image[ME_FACE].any()
        assert not out.image[OTHER_FACE].any()


def test_a_failing_embedder_masks_the_frames_instead_of_showing_them() -> None:
    class Broken(StubEmbedder):
        def embed(self, image: np.ndarray, box: tuple[float, float, float, float]) -> None:
            raise RuntimeError("the embedder fell over")

    outs = run(IdentityLabeler(template_of(RED), Broken()))
    assert all(out.masked_whole for out in outs)
    assert all(not out.image.any() for out in outs)


# --- The CLI ----------------------------------------------------------------------------------


@pytest.fixture
def identity_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "identities"
    monkeypatch.setenv("VIBE_IDENTITY_DIR", str(folder))
    return folder


def rules_log(tmp_path: Path) -> Path:
    log = OpLog()
    rule = Rule(category="person", except_identities=["id_me"], effect=Effect(type="box"))
    log.append(AddRule(request_id="r_1", source="agent", rule=rule))
    path = tmp_path / "rules.jsonl"
    path.write_text(log.to_jsonl(), encoding="utf-8")
    return path


def test_the_cli_refuses_an_identity_that_isnt_enrolled(
    identity_folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(
        ["clip.mp4", "--detectors", "stub:color=red,label=face", "--identity", "id_me",
         "--embedder", "stub", "--sink", "null"]
    )  # fmt: skip
    assert code == 2
    assert "isn't enrolled" in capsys.readouterr().err


def test_the_cli_refuses_identity_without_a_face_detector(
    identity_folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    save(template_of(RED))
    code = main(
        ["clip.mp4", "--detectors", "stub:color=red", "--identity", "id_me",
         "--embedder", "stub", "--sink", "null"]
    )  # fmt: skip
    assert code == 2
    assert "face detector" in capsys.readouterr().err


def test_the_cli_refuses_a_template_from_another_embedder(
    identity_folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    save(Template("id_me", "sface-x", np.array([1.0, 0.0, 0.0], np.float32), 5))
    code = main(
        ["clip.mp4", "--detectors", "stub:color=red,label=face", "--identity", "id_me",
         "--embedder", "stub", "--sink", "null"]
    )  # fmt: skip
    assert code == 2
    assert "enrolled with sface-x" in capsys.readouterr().err


def test_the_cli_warns_when_a_rule_excepts_someone_it_cant_check(
    live_clip: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(
        [str(live_clip), "--log", str(rules_log(tmp_path)), "--detectors", "stub:color=red",
         "--sink", "null"]
    )  # fmt: skip
    assert code == 0
    err = capsys.readouterr().err
    assert "keep id_me visible" in err and "masked like everyone else" in err


def test_the_cli_reports_identity_checks(
    live_clip: Path, tmp_path: Path, identity_folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    save(template_of(RED))
    code = main(
        [str(live_clip), "--log", str(rules_log(tmp_path)), "--detectors", "stub:color=red",
         "--detectors", "stub:color=red,label=face", "--identity", "id_me",
         "--embedder", "stub", "--sink", "null"]
    )  # fmt: skip
    assert code == 0
    captured = capsys.readouterr()
    assert "identity id_me:" in captured.out
    assert "warning" not in captured.err
