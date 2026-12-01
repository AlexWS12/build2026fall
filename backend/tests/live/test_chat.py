"""F-55: standing rules changed from chat while a live stream runs. Synthetic frames with a red
square, the colour stub detector (label "person") and the real pipeline, so no model or GPU.
``LiveRules.apply`` is called directly; the stdin loop and the CLI flag get one thin check each."""

import io
import threading
from pathlib import Path

import numpy as np
import pytest

from vibe.contract import AddRule, Effect, OpLog, Rule
from vibe.live import chat as chat_module
from vibe.live.analyze import LiveAnalyzer
from vibe.live.chat import CONFIRM, LiveRules, chat_loop
from vibe.live.pipeline import LivePipeline, OutputFrame
from vibe.live.rules import rule_masker
from vibe.live.sink import FileSink
from vibe.live.source import LiveFrame

WIDTH, HEIGHT, FPS = 160, 120, 30
DELAY = 1.0
BUFFERED = int(DELAY * FPS)  # frames waiting in the delay buffer at any time
GRAY = (128, 128, 128)
SQUARE = (slice(40, 60), slice(10, 30))  # rows, columns of the red square
RED_RGB = np.array([255, 0, 0], dtype=np.int16)


def make_frame(index: int) -> LiveFrame:
    image = np.full((HEIGHT, WIDTH, 3), GRAY, dtype=np.uint8)
    image[SQUARE] = (255, 0, 0)
    return LiveFrame(index=index, t=index / FPS, image=image)


def red(region: np.ndarray) -> np.ndarray:
    """Pixels still close to the square's red (see ``tests/live/test_rules.py``)."""
    return np.abs(region.astype(np.int16) - RED_RGB).max(axis=-1) < 30


def shows_square(out: OutputFrame) -> bool:
    return not out.masked_whole and bool(red(out.image[SQUARE]).all())


def covers_square(out: OutputFrame) -> bool:
    """Masked whole (all black), or drawn with no red left in the square."""
    if out.masked_whole:
        return not out.image.any()
    return not red(out.image[SQUARE]).any()


def person_log(effect: str = "blur") -> OpLog:
    rule = Rule(category="person", effect=Effect(type=effect))  # type: ignore[arg-type]
    return OpLog([AddRule(request_id="r_start", source="user", rule=rule)])


def live(log: OpLog) -> tuple[LivePipeline, LiveRules]:
    """A pipeline drawing ``log``'s rules, and the chat that changes them."""
    analyzer = LiveAnalyzer.from_specs(["stub:color=red"], every=3)
    pipeline = LivePipeline(rule_masker(log.state()), analyzer, delay=DELAY, fps=FPS)
    return pipeline, LiveRules(log, analyzer.labels, pipeline.set_masker, delay=DELAY)


def push(pipeline: LivePipeline, indices: range) -> list[OutputFrame]:
    out: list[OutputFrame] = []
    for index in indices:
        out.extend(pipeline.push(make_frame(index)))
    return out


# --- Adding a rule ------------------------------------------------------------------------


def test_a_new_rule_masks_from_the_next_released_frame_including_the_lookahead() -> None:
    pipeline, rules = live(OpLog())
    before = push(pipeline, range(45))
    assert before, "some frames have left the buffer"
    assert all(shows_square(o) for o in before), "no rule yet: the square passes through"
    last_shown = before[-1].index
    # These frames were captured before the command, and are still waiting in the buffer.
    waiting = range(last_shown + 1, 45)
    assert len(waiting) >= BUFFERED  # about --delay seconds of frames nobody has seen yet

    reply = rules.apply("always blur every person")
    assert reply.changed
    assert reply.text == "From now on, every person is blurred (the whole stream)."

    after = push(pipeline, range(45, 90)) + pipeline.finish()
    assert after[0].index == last_shown + 1
    assert {o.index for o in after} >= set(waiting)
    for out in after:
        assert covers_square(out), f"red left on frame {out.index}"
    assert [r.category for r in rules.state.rules] == ["person"]


def test_a_rule_keeps_its_stream_time_range() -> None:
    _, rules = live(OpLog())
    reply = rules.apply("always pixelate people after 0:05")
    assert reply.changed
    assert reply.text == "From now on, every person is pixelated (from 0:05 on)."
    (rule,) = rules.state.rules
    assert rule.effect.type == "pixelate"
    assert rule.time_range is not None
    assert (rule.time_range.start, rule.time_range.end) == (5.0, None)


# --- Removing a rule ----------------------------------------------------------------------


def test_stopping_a_rule_waits_for_yes() -> None:
    pipeline, rules = live(person_log())
    before = push(pipeline, range(45))
    assert all(covers_square(o) for o in before)

    reply = rules.apply("stop blurring people")
    assert not reply.changed
    assert rules.pending
    assert "Type yes to stop blurring people" in reply.text
    assert f"the last {DELAY:g} s not yet on screen" in reply.text

    waiting = push(pipeline, range(45, 60))
    assert waiting and all(covers_square(o) for o in waiting), "still masked before yes"

    reply = rules.apply(CONFIRM)
    assert reply.changed
    assert reply.text == "Stopped the standing rule for people (the whole stream)."
    assert not rules.pending
    assert rules.state.rules == []

    after = push(pipeline, range(60, 120))
    assert after[0].index == waiting[-1].index + 1
    assert all(shows_square(o) for o in after), "unmasked from the next released frame on"


def test_any_other_line_cancels_the_removal_and_is_handled_as_a_new_command() -> None:
    swaps: list[object] = []
    rules = LiveRules(person_log(), frozenset({"person"}), swaps.append)
    rules.apply("stop blurring people")
    assert rules.pending

    reply = rules.apply("always pixelate people after 0:10")
    assert not rules.pending
    assert reply.changed
    assert reply.text.startswith("Kept the rule (no 'yes'). From now on, every person is")
    assert [r.effect.type for r in rules.state.rules] == ["blur", "pixelate"]

    reply = rules.apply(CONFIRM)  # the removal was cancelled, so nothing waits for yes
    assert not reply.changed
    assert "nothing waiting" in reply.text
    assert len(rules.state.rules) == 2
    assert len(swaps) == 1


@pytest.mark.parametrize("line", ["Yes", "yes please", "y", "ok"])
def test_only_exactly_yes_confirms(line: str) -> None:
    swaps: list[object] = []
    rules = LiveRules(person_log(), frozenset({"person"}), swaps.append)
    rules.apply("stop blurring people")
    reply = rules.apply(line)
    assert not reply.changed
    assert not rules.pending
    assert len(rules.state.rules) == 1
    assert swaps == []


def test_stopping_a_rule_that_does_not_exist_is_refused() -> None:
    swaps: list[object] = []
    rules = LiveRules(OpLog(), frozenset({"person"}), swaps.append)
    reply = rules.apply("stop blurring people")
    assert reply.text == "There's no standing rule for people. Nothing was changed."
    assert not rules.pending
    assert swaps == []


# --- Refusals keep the old masker ---------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        ("always blur every face", "No detector for face is configured"),  # missing label
        ("blur faces", "Live mode only takes standing rules"),  # a tool other than a rule
        ("mute 0:10 to 0:20", "Live mode only takes standing rules"),
        ("make it sepia", "I couldn't turn that into a rule"),  # Clarify: no template
        ("cut 10 to 20", "seconds or minutes"),  # Clarify with the planner's own question
        ("always blur people for the first half", "A live stream has no length"),
        ("yes", "nothing waiting"),
        ("", "Type a standing rule"),
    ],
)
def test_a_refused_line_keeps_the_log_and_the_masker(line: str, reason: str) -> None:
    swaps: list[object] = []
    log = person_log()
    ops_before = log.ops
    rules = LiveRules(log, frozenset({"person"}), swaps.append)
    reply = rules.apply(line)
    assert reason in reply.text
    assert not reply.changed
    assert swaps == []
    assert log.ops == ops_before


def test_a_refused_rule_leaves_the_stream_masked_as_before() -> None:
    pipeline, rules = live(person_log())
    before = push(pipeline, range(45))
    assert not rules.apply("always blur every face").changed
    after = push(pipeline, range(45, 90)) + pipeline.finish()
    for out in before + after:
        assert covers_square(out), f"red left on frame {out.index}"


# --- A swap is never half applied ----------------------------------------------------------


def painter(value: int, during: "list[object] | None" = None):  # noqa: ANN201
    """A masker that paints the whole frame ``value``. If ``during`` holds a callable, it is
    called between painting the top and the bottom half: a swap landing mid-render."""

    def draw(image: np.ndarray, t: float, tracks: list) -> np.ndarray:  # noqa: ARG001
        image[: HEIGHT // 2] = value
        if during:
            during.pop()()
        image[HEIGHT // 2 :] = value
        return image

    return draw


def assert_uniform(outs: list[OutputFrame]) -> list[int]:
    values = []
    for out in outs:
        if out.masked_whole:
            continue
        assert len(np.unique(out.image)) == 1, f"frame {out.index} mixes two maskers"
        values.append(int(out.image[0, 0, 0]))
    return values


@pytest.mark.parametrize("stage", ["push", "finish"])
def test_a_swap_during_a_render_takes_effect_from_the_next_frame(stage: str) -> None:
    analyzer = LiveAnalyzer.from_specs(["stub:color=red"], every=3)
    swap: list[object] = []
    pipeline = LivePipeline(painter(10, swap), analyzer, delay=DELAY, fps=FPS)
    outs = push(pipeline, range(45))
    swap.append(lambda: pipeline.set_masker(painter(200)))
    if stage == "push":
        outs += push(pipeline, range(45, 60))
    outs += pipeline.finish()

    values = assert_uniform(outs)
    switched = values.index(200)
    assert values[:switched] == [10] * switched  # the frame being drawn kept the old masker
    assert values[switched:] == [200] * (len(values) - switched)


def test_swaps_from_another_thread_never_mix_maskers_in_one_frame() -> None:
    analyzer = LiveAnalyzer.from_specs(["stub:color=red"], every=3)
    pipeline = LivePipeline(painter(10), analyzer, delay=DELAY, fps=FPS)
    stop = threading.Event()

    def swapper() -> None:
        value = 10
        while not stop.is_set():
            value = 200 if value == 10 else 10
            pipeline.set_masker(painter(value))

    thread = threading.Thread(target=swapper)
    thread.start()
    try:
        outs = push(pipeline, range(150)) + pipeline.finish()
    finally:
        stop.set()
        thread.join()
    assert set(assert_uniform(outs)) <= {10, 200}


# --- The stdin loop and the CLI ------------------------------------------------------------


def test_chat_loop_answers_each_line_and_survives_a_bug(monkeypatch: pytest.MonkeyPatch) -> None:
    rules = LiveRules(OpLog(), frozenset({"person"}), lambda masker: None)
    said: list[str] = []
    real_apply = LiveRules.apply
    calls = 0

    def flaky_apply(self: LiveRules, text: str) -> chat_module.ChatReply:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("a bug")
        return real_apply(self, text)

    monkeypatch.setattr(LiveRules, "apply", flaky_apply)
    chat_loop(rules, io.StringIO("hello\nalways blur every person\n"), said.append)
    assert said[0].startswith("chat: Something went wrong")
    assert said[1] == "chat: From now on, every person is blurred (the whole stream)."


@pytest.fixture
def square_clip(tmp_path: Path) -> Path:
    path = tmp_path / "square.mp4"
    with FileSink(path, fps=FPS, size=(WIDTH, HEIGHT)) as sink:
        for index in range(30):
            sink.write(make_frame(index).image, index / FPS)
    return path


def test_the_cli_reads_rules_from_stdin_with_chat(
    square_clip: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    from vibe.live.__main__ import main

    monkeypatch.setattr("sys.stdin", io.StringIO("always blur every person\n"))
    code = main(
        [
            str(square_clip),
            "--detectors",
            "stub:color=red",
            "--sink",
            "null",
            "--chat",
        ]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "chat: From now on, every person is blurred (the whole stream)." in out
