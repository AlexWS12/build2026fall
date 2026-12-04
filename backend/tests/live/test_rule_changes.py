"""Changing the rules mid-stream (F-55): the checks, the swap between frames, the fail-closed
cases, the file watcher and ``say``. Synthetic frames and the colour stub detector (a red square
is a "person"), so no model, GPU or network."""

import json
import os
import threading
import time
from pathlib import Path

import numpy as np
import pytest

import vibe.live.chat as chat
from vibe.contract import (
    AddRule,
    Cut,
    Effect,
    Keyframe,
    OpLog,
    RemoveRule,
    Rule,
    TimelineState,
    TimeRange,
    Track,
)
from vibe.live.analyze import LiveAnalyzer
from vibe.live.chat import labels_for, say
from vibe.live.control import (
    LiveRules,
    RuleChangeRefused,
    RuleFileWatcher,
    RuleSet,
    describe_rules,
    read_rules,
    status_path,
)
from vibe.live.errors import LiveError
from vibe.live.pipeline import LivePipeline, OutputFrame
from vibe.live.realtime import run_realtime
from vibe.live.source import LiveFrame

WIDTH, HEIGHT, FPS = 160, 120, 30
GRAY = (128, 128, 128)
SQUARE = (slice(40, 60), slice(10, 30))  # rows, columns of the red square
PERSON = frozenset({"person"})
BOTH = frozenset({"person", "face"})


def make_frame(index: int) -> LiveFrame:
    image = np.full((HEIGHT, WIDTH, 3), GRAY, dtype=np.uint8)
    image[SQUARE] = (255, 0, 0)
    return LiveFrame(index=index, t=index / FPS, image=image)


def red(region: np.ndarray) -> np.ndarray:
    return np.abs(region.astype(np.int16) - np.array([255, 0, 0], dtype=np.int16)).max(-1) < 30


def shows_square(out: OutputFrame) -> bool:
    return bool(red(out.image[SQUARE]).any())


def add(category: str, effect: str = "box", request: str = "r_1", **kwargs: object) -> AddRule:
    rule = Rule(category=category, effect=Effect(type=effect), **kwargs)  # type: ignore[arg-type]
    return AddRule(request_id=request, source="agent", rule=rule)


def rule_set(*ops: AddRule | RemoveRule) -> RuleSet:
    log = OpLog(ops)
    return RuleSet(log.ops, log.state())


def pipeline_for(rules: LiveRules) -> LivePipeline:
    analyzer = LiveAnalyzer.from_specs(["stub:color=red"], every=3)
    return LivePipeline(rules, analyzer, delay=1.0, fps=FPS)


def run_with_change(
    start: RuleSet, change: RuleSet, *, change_after: int = 60, total: int = 120
) -> tuple[list[OutputFrame], list[OutputFrame], float]:
    """Push ``change_after`` frames under ``start``, swap in ``change`` between two frames, push
    the rest. Returns the frames out before the change, after it, and the newest t at the swap."""
    rules = LiveRules(start)
    pipeline = pipeline_for(rules)
    before: list[OutputFrame] = []
    for index in range(change_after):
        before.extend(pipeline.push(make_frame(index)))
    rules.offer(change)
    newest = pipeline.newest_t
    assert newest is not None
    assert rules.apply_pending(newest)
    after: list[OutputFrame] = []
    for index in range(change_after, total):
        after.extend(pipeline.push(make_frame(index)))
    after.extend(pipeline.finish())
    return before, after, newest


# --- read_rules: what a change must pass ---------------------------------------------------


def test_read_rules_takes_a_log_that_grew() -> None:
    first = add("person")
    second = add("face", request="r_2")
    new = read_rules(OpLog([first, second]).to_jsonl(), BOTH, after=[first])
    assert [r.category for r in new.state.rules] == ["person", "face"]
    assert len(new.ops) == 2


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("not json at all", "can't be read"),
        ('{"schema_version": 1}\n{"kind": "add_rule", "op_id"', "can't be read"),  # cut mid-line
        ('{"schema_version": 999}\n', "can't be read"),
    ],
)
def test_read_rules_refuses_a_file_that_does_not_parse(text: str, reason: str) -> None:
    with pytest.raises(RuleChangeRefused, match=reason):
        read_rules(text, PERSON)


def test_read_rules_refuses_a_log_cut_short_or_replaced() -> None:
    first, second = add("person"), add("face", request="r_2")
    with pytest.raises(RuleChangeRefused, match="not the current one"):
        read_rules(OpLog([first]).to_jsonl(), BOTH, after=[first, second])  # truncated read
    with pytest.raises(RuleChangeRefused, match="not the current one"):
        read_rules(OpLog([add("person")]).to_jsonl(), BOTH, after=[first])  # another file


def test_read_rules_refuses_what_live_mode_cannot_apply() -> None:
    cut = Cut(request_id="r_2", source="agent", time_range=TimeRange(start=0, end=1))
    with pytest.raises(RuleChangeRefused, match="can't cut"):
        read_rules(OpLog([add("person"), cut]).to_jsonl(), PERSON)
    with pytest.raises(RuleChangeRefused, match="no detector for face"):
        read_rules(OpLog([add("face")]).to_jsonl(), PERSON)


def test_describe_rules() -> None:
    state = rule_set(
        add("person", "blur", except_identities=["id_me"]),
        add("face", "pixelate", time_range=TimeRange(start=30, end=None)),
    ).state
    assert describe_rules(state) == "blur person except id_me, pixelate face (30 s to end)"
    assert describe_rules(TimelineState()) == "no rules"


# --- the swap between frames, failing closed ----------------------------------------------


def test_an_added_rule_covers_frames_already_in_the_buffer() -> None:
    before, after, newest = run_with_change(rule_set(), rule_set(add("person")))
    assert before and all(shows_square(o) for o in before if not o.masked_whole)  # no rule yet
    held = [o for o in after if o.t <= newest]
    assert held, "some frames were in the buffer at the change"
    for out in after:
        assert not shows_square(out), f"frame {out.index} shows the square after the rule came"


def test_a_removed_rule_never_unmasks_frames_that_entered_under_it() -> None:
    before, after, newest = run_with_change(rule_set(add("person")), rule_set())
    for out in before + [o for o in after if o.t <= newest]:
        assert not shows_square(out), f"frame {out.index} entered under the rule but shows"
    later = [o for o in after if o.t > newest and not o.masked_whole]
    assert later and all(shows_square(o) for o in later), "the rule is gone for new frames"


def test_replacing_a_rule_leaves_no_frame_unmasked() -> None:
    box = add("person", "box")
    start = rule_set(box)
    removed = RemoveRule(request_id="r_3", source="agent", rule_id=box.rule.rule_id)
    # Box swapped for blur (not pixelate: a solid red square pixelates to the same red).
    change = rule_set(box, add("person", "blur", request="r_2"), removed)
    before, after, _ = run_with_change(start, change)
    for out in before + after:
        assert not shows_square(out), f"frame {out.index} slipped through the swap"


def person_and_face_tracks() -> list[Track]:
    times = [i / 10 for i in range(31)]  # keyframes 0 to 3 s

    def track(track_id: str, label: str, box: tuple[float, float, float, float]) -> Track:
        keyframes = [Keyframe(t=t, box=box, conf=1.0, state="detected") for t in times]
        return Track(track_id=track_id, label=label, source="detector", keyframes=keyframes)

    return [
        track("p", "person", (0.05, 0.05, 0.25, 0.45)),
        track("f", "face", (0.6, 0.05, 0.8, 0.45)),
    ]


def test_frames_held_at_a_change_get_old_and_new_rules_merged() -> None:
    tracks = person_and_face_tracks()
    image = np.full((HEIGHT, WIDTH, 3), 200, dtype=np.uint8)
    person_area = (slice(10, 50), slice(10, 38))
    face_area = (slice(10, 50), slice(100, 126))
    rules = LiveRules(rule_set(add("face")))
    rules.offer(rule_set(add("person")))
    assert rules.apply_pending(1.0)  # frames up to t=1.0 entered under "box faces"

    held = rules(image.copy(), 0.5, tracks)
    assert (held[face_area] == 0).all() and (held[person_area] == 0).all()
    new = rules(image.copy(), 1.5, tracks)
    assert (new[person_area] == 0).all() and (new[face_area] == 200).all()
    # Frames leave in time order: the old version is gone for good once a later frame is drawn.
    again = rules(image.copy(), 0.5, tracks)
    assert (again[face_area] == 200).all()


def test_merging_keeps_one_copy_of_a_rule_both_versions_have() -> None:
    tracks = person_and_face_tracks()
    image = np.random.default_rng(0).integers(0, 255, (HEIGHT, WIDTH, 3), dtype=np.uint8)
    person = add("person", "blur")
    single = LiveRules(rule_set(person))(image.copy(), 0.5, tracks)
    rules = LiveRules(rule_set(person))
    rules.offer(rule_set(person, add("face", request="r_2")))
    rules.apply_pending(1.0)
    merged = rules(image.copy(), 0.5, tracks)
    person_area = (slice(10, 50), slice(10, 38))
    assert np.array_equal(merged[person_area], single[person_area])  # blurred once, not twice


def test_nothing_changes_until_apply_pending_and_the_newest_offer_wins() -> None:
    rules = LiveRules(rule_set())
    rules.offer(rule_set(add("person")))
    rules.offer(rule_set(add("face")))
    assert rules.current.state.rules == []
    assert rules.apply_pending(None)  # before any frame: nothing is held, nothing older kept
    assert [r.category for r in rules.current.state.rules] == ["face"]
    assert not rules.apply_pending(None)
    assert rules.applied == 1


def test_run_realtime_calls_between_frames_before_each_push_and_survives_its_errors() -> None:
    calls: list[float | None] = []
    rules = LiveRules(rule_set(add("person")))
    pipeline = pipeline_for(rules)

    def between() -> None:
        calls.append(pipeline.newest_t)
        if len(calls) == 5:
            raise RuntimeError("a broken hook")

    class Sink:
        def __init__(self) -> None:
            self.images: list[np.ndarray] = []

        def write(self, image: np.ndarray, t: float) -> None:
            self.images.append(image)

        def close(self) -> None:
            pass

    class Source:
        fps = FPS
        size = (WIDTH, HEIGHT)

        def __iter__(self):  # noqa: ANN204
            return (make_frame(i) for i in range(40))

        def close(self) -> None:
            pass

    sink = Sink()
    run_realtime(Source(), pipeline, sink, between_frames=between, drop_when_full=False)
    assert len(calls) == 40 and calls[0] is None and calls[1] == 0.0
    assert len(sink.images) == 40


# --- the watcher ---------------------------------------------------------------------------


def write_log(path: Path, *ops: AddRule | RemoveRule) -> None:
    path.write_text(OpLog(ops).to_jsonl(), encoding="utf-8")
    # Make each write look new even on a coarse clock.
    later = time.time() + write_log.count  # type: ignore[attr-defined]
    write_log.count += 1  # type: ignore[attr-defined]
    os.utime(path, (later, later))


write_log.count = 1  # type: ignore[attr-defined]


def settle(watcher: RuleFileWatcher) -> str | None:
    """Two polls: the first sees the change, the second reads it once it held still."""
    first = watcher.check()
    assert first is None
    return watcher.check()


def test_watcher_offers_a_new_version_and_refuses_a_bad_one(tmp_path: Path) -> None:
    path = tmp_path / "rules.jsonl"
    first = add("person")
    write_log(path, first)
    rules = LiveRules(read_rules(path.read_text(encoding="utf-8"), BOTH))
    lines: list[str] = []
    watcher = RuleFileWatcher(path, rules, BOTH, report=lines.append)

    assert settle(watcher) is None  # the log the run started with is not a change
    assert watcher.check() is None  # and nothing new since

    second = add("face", request="r_2")
    write_log(path, first, second)
    assert settle(watcher) == "offered"
    assert rules.apply_pending(0.0)
    assert [r.category for r in rules.current.state.rules] == ["person", "face"]

    path.write_text("garbage", encoding="utf-8")
    os.utime(path, (time.time() + 100, time.time() + 100))
    assert settle(watcher) == "refused"
    assert not rules.apply_pending(1.0)  # the old rules stay
    assert watcher.refused == 1 and "change refused" in lines[-1]
    assert watcher.check() is None  # refused once, not on every poll

    # A later good version must still extend the last accepted log, not the garbage.
    write_log(path, first, second, add("person", "blur", request="r_3"))
    assert settle(watcher) == "offered"


def test_watcher_refuses_a_truncated_file_and_ignores_a_missing_one(tmp_path: Path) -> None:
    path = tmp_path / "rules.jsonl"
    first, second = add("person"), add("face", request="r_2")
    write_log(path, first, second)
    rules = LiveRules(read_rules(path.read_text(encoding="utf-8"), BOTH))
    watcher = RuleFileWatcher(path, rules, BOTH, report=lambda _: None)
    write_log(path, first)  # e.g. read while a writer had only written part of it
    assert settle(watcher) == "refused"
    path.unlink()
    assert watcher.check() is None and watcher.check() is None
    assert len(rules.current.state.rules) == 2


def test_watcher_waits_for_the_file_to_hold_still(tmp_path: Path) -> None:
    path = tmp_path / "rules.jsonl"
    write_log(path)
    rules = LiveRules(rule_set())
    watcher = RuleFileWatcher(path, rules, PERSON, report=lambda _: None)
    settle(watcher)
    write_log(path, add("person"))
    assert watcher.check() is None
    write_log(path, add("person", request="r_2"))  # changed again before the next poll
    assert watcher.check() is None
    assert watcher.check() == "offered"


def test_watcher_warns_about_an_identity_this_run_does_not_check(tmp_path: Path) -> None:
    path = tmp_path / "rules.jsonl"
    write_log(path)
    lines: list[str] = []
    watcher = RuleFileWatcher(path, LiveRules(rule_set()), PERSON, report=lines.append)
    settle(watcher)
    write_log(path, add("person", except_identities=["id_me"]))
    assert settle(watcher) == "offered"
    assert "masked like everyone else" in lines[-1]


def test_watcher_thread_writes_and_removes_its_status_file(tmp_path: Path) -> None:
    path = tmp_path / "rules.jsonl"
    rules = LiveRules(rule_set())
    watcher = RuleFileWatcher(path, rules, BOTH, identity="id_me", poll=0.02, report=lambda _: None)
    watcher.start()
    try:
        status = json.loads(status_path(path).read_text(encoding="utf-8"))
        assert status["labels"] == ["face", "person"] and status["identity"] == "id_me"
        write_log(path, add("person"))  # the file didn't exist when the run started
        deadline = time.monotonic() + 5
        while not rules.apply_pending(None):
            assert time.monotonic() < deadline, "the watcher never offered the new rules"
            time.sleep(0.02)
    finally:
        watcher.stop()
    assert not status_path(path).exists()


# --- say -----------------------------------------------------------------------------------


def test_say_adds_and_removes_rules_and_undo_brings_them_back(tmp_path: Path) -> None:
    path = tmp_path / "rules.jsonl"
    done = say("always blur faces", path, BOTH)
    assert done.changed and done.reply == "From now on, every face is blurred."
    assert [r.category for r in OpLog.from_jsonl(path.read_text("utf-8")).state().rules] == ["face"]
    assert say("always pixelate people", path, BOTH).changed
    assert say("stop blurring faces", path, BOTH).changed
    rules = OpLog.from_jsonl(path.read_text("utf-8")).state().rules
    assert [r.category for r in rules] == ["person"]
    assert say("undo", path, BOTH).changed
    rules = OpLog.from_jsonl(path.read_text("utf-8")).state().rules
    assert sorted(r.category for r in rules) == ["face", "person"]
    # Every version say writes is one the live run takes: it only ever grows.
    assert read_rules(path.read_text("utf-8"), BOTH).state.rules == rules
    assert not list(tmp_path.glob(".*"))  # no temporary or lock file left behind


@pytest.mark.parametrize(
    ("request_text", "reply"),
    [
        ("cut the first 5 seconds", "only change the standing rules"),
        ("mute the audio", "only change the standing rules"),
        ("always blur license plates", "no detector for license plate"),
        ("stop blurring faces", "no standing rule for face"),
        ("make it pop", "couldn't turn that into an edit"),
    ],
)
def test_say_answers_without_changing_the_file(
    tmp_path: Path, request_text: str, reply: str
) -> None:
    path = tmp_path / "rules.jsonl"
    assert say("always pixelate people", path, BOTH).changed
    before = path.read_bytes()
    done = say(request_text, path, BOTH)
    assert not done.changed and reply in done.reply
    assert path.read_bytes() == before


def test_say_refuses_a_file_live_mode_cannot_apply(tmp_path: Path) -> None:
    path = tmp_path / "rules.jsonl"
    cut = Cut(request_id="r_0", source="agent", time_range=TimeRange(start=0, end=1))
    path.write_text(OpLog([cut]).to_jsonl(), encoding="utf-8")
    done = say("always blur faces", path, BOTH)
    assert not done.changed and "can't cut" in done.reply


def test_say_waits_for_another_say_and_takes_over_a_stale_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "rules.jsonl"
    lock = tmp_path / ".rules.jsonl.lock"
    lock.write_text("", encoding="utf-8")
    monkeypatch.setattr(chat, "LOCK_TIMEOUT_S", 0.2)
    with pytest.raises(LiveError, match="another request"):
        say("always blur faces", path, BOTH)
    old = time.time() - chat.STALE_LOCK_S - 5
    os.utime(lock, (old, old))
    assert say("always blur faces", path, BOTH).changed
    assert not lock.exists()


def test_two_says_at_once_both_land(tmp_path: Path) -> None:
    path = tmp_path / "rules.jsonl"
    results = []
    requests = ["always blur faces", "always pixelate people"]
    threads = [
        threading.Thread(target=lambda r=r: results.append(say(r, path, BOTH))) for r in requests
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert all(r.changed for r in results)
    rules = OpLog.from_jsonl(path.read_text("utf-8")).state().rules
    assert sorted(r.category for r in rules) == ["face", "person"]


def test_labels_come_from_the_watching_run_or_detectors(tmp_path: Path) -> None:
    path = tmp_path / "rules.jsonl"
    with pytest.raises(LiveError, match="no live run is watching"):
        labels_for(path, None)
    assert labels_for(path, PERSON) == (PERSON, False)
    status_path(path).write_text(json.dumps({"labels": ["face"]}), encoding="utf-8")
    assert labels_for(path, None) == (frozenset({"face"}), True)
    assert labels_for(path, PERSON) == (PERSON, True)  # --detectors wins


# --- the CLI: --watch and say --------------------------------------------------------------

CLIP_FRAMES = 60


@pytest.fixture(scope="module")
def square_clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Two seconds of a gray frame with a red square in the same place."""
    from vibe.live.sink import FileSink

    path = tmp_path_factory.mktemp("rule_changes") / "square.mp4"
    with FileSink(path, fps=FPS, size=(WIDTH, HEIGHT)) as sink:
        for index in range(CLIP_FRAMES):
            sink.write(make_frame(index).image, index / FPS)
    return path


def run_cli(*args: str) -> int:
    from vibe.live.__main__ import main

    return main([*args])


def test_watch_needs_log(square_clip: Path, capsys: pytest.CaptureFixture) -> None:
    code = run_cli(str(square_clip), "--watch", "--detectors", "stub:color=red", "--sink", "null")
    assert code == 2 and "--watch needs --log" in capsys.readouterr().err


def test_watch_starts_without_a_file_and_refuses_a_bad_one(
    square_clip: Path, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    log = tmp_path / "rules.jsonl"
    args = [str(square_clip), "--log", str(log), "--watch", "--detectors", "stub:color=red"]
    assert run_cli(*args, "--sink", "null") == 0
    out = capsys.readouterr().out
    assert "rule changes: 0 applied, 0 refused; rules at the end: no rules" in out
    assert not status_path(log).exists()

    cut = Cut(request_id="r_0", source="agent", time_range=TimeRange(start=0, end=1))
    log.write_text(OpLog([cut]).to_jsonl(), encoding="utf-8")
    assert run_cli(*args, "--sink", "null") == 2
    assert "can't cut" in capsys.readouterr().err


def test_a_rule_said_mid_run_masks_from_then_on(
    square_clip: Path, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """The whole loop with real threads: a looping clip played in real time, and "always box
    people" said one second in. Timing-based, with wide margins."""
    from vibe.live.__main__ import main
    from vibe.video import VideoReader

    log, out = tmp_path / "rules.jsonl", tmp_path / "out.mp4"
    said: list[int] = []

    def chat_later() -> None:
        deadline = time.monotonic() + 10
        while not status_path(log).exists():  # the run is watching
            assert time.monotonic() < deadline
            time.sleep(0.02)
        time.sleep(1.0)
        said.append(main(["say", "always black box people", "--log", str(log)]))

    thread = threading.Thread(target=chat_later)
    thread.start()
    code = main(
        [
            str(square_clip),
            "--log",
            str(log),
            "--watch",
            "--detectors",
            "stub:color=red",
            "--realtime",
            "--loop",
            "--max-seconds",
            "3.5",
            "-o",
            str(out),
        ]
    )
    thread.join()
    captured = capsys.readouterr()
    assert code == 0 and said == [0], captured.err
    assert "rule changes: 1 applied, 0 refused; rules at the end: box person" in captured.out
    assert "live rules: new rules read" in captured.err

    with VideoReader(out) as reader:
        images = [reader.read(n).image for n in range(len(reader))]
    shown = [bool(red(image[SQUARE]).any()) for image in images]
    assert shown[0], "no rule at the start"
    first_masked = next(
        i for i, image in enumerate(images) if not shown[i] and image.any()
    )  # masked by the rule, not a whole black frame
    assert not any(shown[first_masked:]), "once the rule is in, the square never shows again"


def test_say_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    log = tmp_path / "rules.jsonl"
    assert run_cli("say", "always blur people", "--log", str(log)) == 2
    assert "no live run is watching" in capsys.readouterr().err
    detectors = ["--detectors", "stub:color=red"]
    assert run_cli("say", "always blur people", "--log", str(log), *detectors) == 0
    printed = capsys.readouterr().out
    assert "every person is blurred" in printed and "no live run is watching" in printed
    assert run_cli("say", "cut the first 5 seconds", "--log", str(log), *detectors) == 1


def rules_in(path: Path) -> list[Rule]:
    return OpLog.from_jsonl(path.read_text("utf-8")).state().rules


def test_a_one_off_request_is_read_as_a_standing_rule(tmp_path: Path) -> None:
    path = tmp_path / "rules.jsonl"
    done = say("blur faces", path, BOTH)
    assert done.changed and done.reply == "From now on, every face is blurred."
    assert [(r.category, r.effect.type) for r in rules_in(path)] == [("face", "blur")]


@pytest.mark.parametrize(
    ("request_text", "effect"),
    [
        ("make sure only I am visible, blur everyone else", "blur"),  # README's request
        ("Only I am visible", "blur"),
        ("only me on camera, pixelate everyone else", "pixelate"),
        ("always blur everyone except me", "blur"),
        ("always pixelate everyone but me", "pixelate"),
        ("black box everyone else except for me", "box"),
    ],
)
def test_everyone_except_me_keeps_the_runs_identity_visible(
    tmp_path: Path, request_text: str, effect: str
) -> None:
    path = tmp_path / "rules.jsonl"
    done = say(request_text, path, BOTH, identity="id_me")
    assert done.changed and "You (id_me) stay visible" in done.reply
    (rule,) = rules_in(path)
    assert (rule.category, rule.effect.type, rule.except_identities) == (
        "person",
        effect,
        ["id_me"],
    )


def test_except_me_needs_an_identity_and_a_rule(tmp_path: Path) -> None:
    path = tmp_path / "rules.jsonl"
    done = say("only I am visible", path, BOTH)
    assert not done.changed and "--identity" in done.reply and not path.exists()
    assert say("always blur faces", path, BOTH).changed
    done = say("undo except me", path, BOTH, identity="id_me")
    assert not done.changed and "goes with a new rule" in done.reply


def test_say_takes_the_identity_from_the_watching_run(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    log = tmp_path / "rules.jsonl"
    status = {"labels": ["face", "person"], "identity": "id_me"}
    status_path(log).write_text(json.dumps(status), encoding="utf-8")
    assert run_cli("say", "only I am visible", "--log", str(log)) == 0
    assert "You (id_me) stay visible" in capsys.readouterr().out
    assert rules_in(log)[0].except_identities == ["id_me"]
    # And the run takes the file: the rule names the identity it checks.
    assert read_rules(log.read_text("utf-8"), BOTH).state.rules[0].except_identities == ["id_me"]
