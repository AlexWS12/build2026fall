"""F-05: the template parser turns plain requests into plans, and declines everything else."""

import pytest

from vibe.agent import Plan, validate_plan
from vibe.agent.templates import MixedTimeError, parse
from vibe.agent.timeparse import TimeParseError
from vibe.toolbox import TOOLS

TEN_20 = {"start": 10.0, "end": 20.0}


def calls(text: str) -> list[dict]:
    plan = parse(text)
    assert plan is not None, f"no template matched {text!r}"
    return [c.model_dump() for c in plan.calls]


@pytest.mark.parametrize(
    ("verb", "effect"),
    [("blur", "blur"), ("pixelate", "pixelate"), ("black box", "box"), ("hide", "blur")],
)
def test_mask_verbs_map_to_effects(verb: str, effect: str) -> None:
    result = calls(f"{verb} faces")

    assert result[-1]["args"]["effect"] == {"type": effect}


@pytest.mark.parametrize(
    ("noun", "label"),
    [
        ("faces", "face"),
        ("people", "person"),
        ("everyone", "person"),
        ("license plates", "license_plate"),
        ("plates", "license_plate"),
        ("face", "face"),
        ("person", "person"),
        ("license plate", "license_plate"),
    ],
)
def test_mask_nouns_map_to_detector_labels(noun: str, label: str) -> None:
    result = calls(f"blur all the {noun}" if noun != "everyone" else "blur everyone")

    assert result[0] == {"step_id": "s1", "tool": "find_objects", "args": {"label": label}}


def test_duration_relative_time_adds_a_resolve_time_step() -> None:
    result = calls("cut the last 10 seconds")

    assert [c["tool"] for c in result] == ["resolve_time", "cut_range"]
    assert result[1]["args"] == {"time_range": {"$ref": "s1"}}


def test_mute_without_a_time_mutes_the_whole_clip() -> None:
    assert calls("mute") == [{"step_id": "s1", "tool": "mute", "args": {}}]


@pytest.mark.parametrize("text", ["mute the audio", "silence the sound", "mute the video"])
def test_mute_the_audio_mutes_the_whole_clip(text: str) -> None:
    assert calls(text) == [{"step_id": "s1", "tool": "mute", "args": {}}]


@pytest.mark.parametrize("text", ["mute it", "silence it", "mute it from 0:10 to 0:20"])
def test_mute_it_is_not_guessed_as_the_whole_clip(text: str) -> None:
    # "it" may be a person or a sound the user means, so it's asked about or goes to the LLM.
    assert parse(text) is None


@pytest.mark.parametrize(
    ("text", "args"),
    [
        ("unmute", {}),
        ("unmute the audio", {}),
        ("unmute 0:10 to 0:20", {"time_range": {"start": 10, "end": 20}}),
        ("restore the sound after 0:30", {"time_range": {"start": 30}}),
    ],
)
def test_unmute_requests(text: str, args: dict) -> None:
    assert calls(text) == [{"step_id": "s1", "tool": "unmute", "args": args}]


def test_mute_then_unmute_part_of_it() -> None:
    result = calls("mute 0:01 to 0:05 and unmute 0:02 to 0:03")
    assert [c["tool"] for c in result] == ["mute", "unmute"]


@pytest.mark.parametrize("text", ["unmute him", "restore the cut part", "restore it"])
def test_unclear_unmute_requests_are_declined(text: str) -> None:
    assert parse(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "remove the background noise",
        "reduce the noise",
        "cut the background hiss",
        "remove the hum from the audio",
        "remove the background noises",
        "reduce the hums",
        "cut the hisses",
        "denoise",
        "denoise the audio",
    ],
)
def test_noise_requests_denoise_the_whole_clip_instead_of_cutting(text: str) -> None:
    assert calls(text) == [{"step_id": "s1", "tool": "denoise", "args": {}}]


@pytest.mark.parametrize(
    "text",
    ["cut the noise from 0:10 to 0:20", "delete the background hiss in the first half"],
)
def test_cutting_noise_over_a_range_is_asked_not_guessed(text: str) -> None:
    assert parse(text) is None  # cut that part out, or filter it?


def test_removing_noise_over_a_range_still_denoises() -> None:
    assert [c["tool"] for c in calls("remove the noise from 0:10 to 0:20")] == ["denoise"]


def test_denoise_with_a_time_filters_only_that_range() -> None:
    assert calls("remove the background noise from 0:10 to 0:20")[-1]["args"] == {
        "time_range": {"start": 10.0, "end": 20.0}
    }
    result = calls("reduce the noise in the first half")
    assert [c["tool"] for c in result] == ["resolve_time", "denoise"]


def test_denoise_is_its_own_clause() -> None:
    result = calls("mute 0:01 to 0:02 and reduce the noise after 0:30")

    assert [c["tool"] for c in result] == ["mute", "denoise"]


@pytest.mark.parametrize(
    "text",
    [
        "remove the finger tapping and the computer fans",
        "get rid of the keyboard clicks",
        "remove the typing, the clicking and the hum",
        "filter out the background sounds",
        "keep only the voices",
        "isolate the voice",
        "just keep the speech",
        "clean up the audio",
        "remove the tapping and keep the voices",
        "remove the background noise and keep the voices",
    ],
)
def test_clicks_or_keeping_the_voices_isolate_the_voice_once(text: str) -> None:
    assert [(c["tool"], c["args"]) for c in calls(text)] == [("isolate_voice", {})]


@pytest.mark.parametrize("text", ["remove the computer fans", "remove the fan noise and the hum"])
def test_steady_sounds_alone_still_only_denoise(text: str) -> None:
    assert [c["tool"] for c in calls(text)] == ["denoise"]


def test_isolate_voice_with_a_time_filters_only_that_range() -> None:
    (call,) = calls("remove the tapping from 0:10 to 0:20")

    assert call["tool"] == "isolate_voice"
    assert call["args"] == {"time_range": {"start": 10.0, "end": 20.0}}


@pytest.mark.parametrize(
    "text", ["isolate the voices from 0:10 to 0:20", "keep only the voices for the whole video"]
)
def test_isolate_or_keep_for_the_whole_video_still_plans(text: str) -> None:
    assert [c["tool"] for c in calls(text)] == ["isolate_voice"]


@pytest.mark.parametrize(
    "text",
    [
        "reduce the noise for the first half and isolate the voices for the first half",
        "remove the noise for the first half and remove the tapping for the first half",
    ],
)
def test_filters_over_the_same_time_phrase_merge_into_one(text: str) -> None:
    result = calls(text)

    assert [c["tool"] for c in result] == ["resolve_time", "isolate_voice"]
    assert result[1]["args"] == {"time_range": {"$ref": result[0]["step_id"]}}


def test_a_time_phrase_said_twice_is_resolved_once() -> None:
    result = calls("blur faces for the first half and mute the first half")

    assert [c["tool"] for c in result].count("resolve_time") == 1
    assert validate_plan(Plan.model_validate({"calls": result}), TOOLS) == []


def test_different_time_phrases_keep_both_filters() -> None:
    result = calls("remove the noise for the first half and remove the tapping for the second half")

    assert [c["tool"] for c in result] == [
        "resolve_time",
        "denoise",
        "resolve_time",
        "isolate_voice",
    ]
    assert result[1]["args"]["time_range"] != result[3]["args"]["time_range"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Every verb and suffix the sound template takes.
        ("take out the typing", [("isolate_voice", {})]),
        ("filter out the knocking", [("isolate_voice", {})]),
        ("reduce the hum", [("denoise", {})]),
        ("remove the typing from the audio", [("isolate_voice", {})]),
        ("remove the typing for the whole video", [("isolate_voice", {})]),
        # Untimed, "cut the typing" can only mean the sound: a cut needs a range.
        ("cut the typing", [("isolate_voice", {})]),
        ("clean up the sound from 0:10 to 0:20", [("isolate_voice", {"time_range": TEN_20})]),
        # "background sounds" may be anything, so it gets the filter that covers short sounds.
        (
            "remove the background sounds from 0:10 to 0:20",
            [("isolate_voice", {"time_range": TEN_20})],
        ),
        # isolate_voice already turns steady noise down: whichever comes first, one filter.
        ("isolate the voices and remove the noise", [("isolate_voice", {})]),
        (
            "remove the noise from 0:10 to 0:20 and remove the typing from 0:10 to 0:20",
            [("isolate_voice", {"time_range": TEN_20})],
        ),
        # Exact repeats of the same filter are one step.
        ("remove the noise and reduce the hum", [("denoise", {})]),
        ("remove the typing and remove the clicks", [("isolate_voice", {})]),
    ],
)
def test_sound_requests_plan_one_filter_each(text: str, expected: list[tuple[str, dict]]) -> None:
    assert [(c["tool"], c["args"]) for c in calls(text)] == expected


def test_a_sound_with_a_time_mixed_with_one_without_is_asked_about() -> None:
    with pytest.raises(MixedTimeError):
        parse("remove the typing and mute 0:10 to 0:20")


def test_a_filter_over_another_range_isnt_merged() -> None:
    result = calls("reduce the noise from 0:00 to 0:10 and isolate the voices from 0:10 to 0:20")

    assert [c["tool"] for c in result] == ["denoise", "isolate_voice"]
    assert len({c["step_id"] for c in result}) == 2


@pytest.mark.parametrize(
    "text",
    [
        "remove the fan",  # the object on screen?
        "remove the sound",  # mute?
        "cut the tapping from 0:10 to 0:20",  # cut that part out, or filter it?
        "keep the voices down",
        # Keep only the voices there, or keep only that part? Asked, not guessed.
        "keep only the dialogue from 0:30 to 1:00",
        "keep the voices for the first half",
        "just keep the speech from 0:10 to 0:20",
        # Singular: only the main speaker, which phase A can't do.
        "keep the speaker from 0:10 to 0:20",
        "isolate the speaker",
    ],
)
def test_unclear_sound_requests_are_asked_not_guessed(text: str) -> None:
    assert parse(text) is None


def test_step_ids_are_numbered_across_clauses() -> None:
    result = calls("mute 0:01 to 0:02 and then blur faces for the whole video")

    assert [c["step_id"] for c in result] == ["s1", "s2", "s3"]
    assert result[2]["args"]["targets"] == {"$ref": "s2"}


def test_and_inside_a_between_range_is_not_a_clause_split() -> None:
    assert calls("mute between 0:10 and 0:20")[0]["args"] == {
        "time_range": {"start": 10.0, "end": 20.0}
    }


@pytest.mark.parametrize(
    "text",
    [
        "cut it",
        "cut",
        "blur him",
        "blur the guy in red",
        "blur faces except mine",
        "make it nicer",
        "remove the people in the background",
        "blur faces and make it nicer",
        "trim 0:10 to 0:20",
        "mute 0:10 and 0:20",
        "blur faces in red",
        "blur faces except the person in red",
        "blur everyone except me",
        "blur the person in",
        "blur the person on the left",
        "",
    ],
)
def test_requests_that_are_not_plain_give_none(text: str) -> None:
    assert parse(text) is None


# --- keep (F-20) ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "keep 0:10 to 0:20",
        "keep only 0:10 to 0:20",
        "keep just 0:10 to 0:20",
        "only keep 0:10 to 0:20",
        "just keep 0:10 to 0:20",
        "please just keep 0:10 to 0:20",
        "please keep only 0:10 to 0:20",
        "keep from 0:10 to 0:20",
    ],
)
def test_keep_a_time_range_plans_keep_range(text: str) -> None:
    assert calls(text) == [
        {
            "step_id": "s1",
            "tool": "keep_range",
            "args": {"time_range": {"start": 10.0, "end": 20.0}},
        }
    ]


@pytest.mark.parametrize(
    ("text", "phrase"),
    [
        ("keep the first half", "first half"),
        ("keep only the last 10 seconds", "last 10 seconds"),
        ("keep the first 30 seconds", "first 30 seconds"),
    ],
)
def test_keep_a_duration_relative_range_resolves_the_time_first(text: str, phrase: str) -> None:
    assert calls(text) == [
        {"step_id": "s1", "tool": "resolve_time", "args": {"phrase": phrase}},
        {"step_id": "s2", "tool": "keep_range", "args": {"time_range": {"$ref": "s1"}}},
    ]


@pytest.mark.parametrize(
    "text",
    [
        "keep",
        "keep only",
        "keep it",
        "keep the whole video",
        "keep faces blurred",
        "keep the audio muted",
        "keep the noise down",
        "keep everything except 0:10 to 0:20",
        "keepsake",
        "keep 0:10 to 0:20 and keep 0:30 to 0:40",
        "keep 0:10 to 0:20, then keep 0:30 to 0:40",
        "keep 0:10 to 0:20 and then keep 0:30 to 0:40",
        "keep 0:10 to 0:20 and only keep 0:30 to 0:40",
        "only keep 0:10 to 0:20 and keep 0:30 to 0:40",
    ],
)
def test_keep_requests_that_are_not_plain_give_none(text: str) -> None:
    assert parse(text) is None  # more than one keep would silently keep only their overlap


def test_keep_with_a_bare_number_asks_seconds_or_minutes_like_cut() -> None:
    with pytest.raises(TimeParseError, match="seconds or minutes"):
        parse("keep 10 to 20")


@pytest.mark.parametrize(
    "text",
    [
        "blur faces and only keep 0:10 to 0:20",
        "blur faces and just keep 0:10 to 0:20",
        "blur faces, then only keep 0:10 to 0:20",
    ],
)
def test_only_keep_and_just_keep_start_a_new_clause(text: str) -> None:
    assert [c["tool"] for c in calls(text)] == ["find_objects", "add_mask", "keep_range"]


@pytest.mark.parametrize(
    ("text", "tools"),
    [
        ("keep 0:10 to 0:20 but blur faces", ["keep_range", "find_objects", "add_mask"]),
        ("keep 0:10 to 0:20 but mute 0:12 to 0:14", ["keep_range", "mute"]),
    ],
)
def test_but_before_a_verb_starts_a_new_clause(text: str, tools: list[str]) -> None:
    assert [c["tool"] for c in calls(text)] == tools


@pytest.mark.parametrize(
    "text",
    [
        "keep everything but 0:10 to 0:20",  # "but" before a time, not a verb: no split
        "mute everything but 0:10 to 0:20",
        "blur faces but not 0:10 to 0:20",
    ],
)
def test_but_before_something_other_than_a_verb_doesnt_split(text: str) -> None:
    assert parse(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "cut 0:10 to 0:20 but keep 0:05 to 0:30",  # an exception to the cut, or a second edit?
        "blur faces but keep 0:10 to 0:20",  # unblurred there, or cut the rest?
        "mute 0:10 to 0:20 but only keep 0:05 to 0:30",
    ],
)
def test_but_keep_is_asked_about_not_split(text: str) -> None:
    assert parse(text) is None


def test_keep_after_a_cut_is_two_steps_in_order() -> None:
    result = calls("cut 0:05 to 0:08 and keep 0:10 to 0:20")

    assert [c["tool"] for c in result] == ["cut_range", "keep_range"]
    assert [c["step_id"] for c in result] == ["s1", "s2"]


def test_keep_doesnt_trigger_the_mixed_time_question() -> None:
    # Keep is a whole-timeline edit, so a mask or mute with no time next to it isn't ambiguous
    # (unlike "blur faces and cut 0:10 to 0:20"): the blur covers the video, keep cuts the rest.
    assert [c["tool"] for c in calls("blur faces and keep 0:10 to 0:20")] == [
        "find_objects",
        "add_mask",
        "keep_range",
    ]
    assert [c["tool"] for c in calls("keep 0:10 to 0:20 and mute")] == ["keep_range", "mute"]


def test_a_timed_edit_outside_the_kept_range_still_plans() -> None:
    # The mute lands in a part keep cuts away, so it changes nothing: harmless, since it can't
    # leave anything unhidden. Pinned so a change to this is deliberate.
    assert [c["tool"] for c in calls("mute 0:30 to 0:40 and keep 0:10 to 0:20")] == [
        "mute",
        "keep_range",
    ]


def test_cut_next_to_an_untimed_edit_still_asks() -> None:
    with pytest.raises(TimeParseError):
        parse("blur faces and cut 0:10 to 0:20")


def test_backwards_range_raises_so_the_planner_can_ask() -> None:
    with pytest.raises(TimeParseError):
        parse("mute 0:20 to 0:10")


@pytest.mark.parametrize(
    "text",
    [
        "mute and cut 0:10 to 0:20",
        "cut 0:10 to 0:20 and mute",
        "blur faces and mute 0:10 to 0:20",
        "cut the first 3 seconds, then blur faces",
    ],
)
def test_a_clause_without_a_time_next_to_one_with_a_time_raises_so_the_planner_can_ask(
    text: str,
) -> None:
    with pytest.raises(TimeParseError):
        parse(text)


@pytest.mark.parametrize(
    "text",
    [
        "blur faces and mute the audio",
        "cut the first 3 seconds, then blur faces for the whole video",
    ],
)
def test_clauses_that_cant_be_misread_are_planned(text: str) -> None:
    assert parse(text) is not None


def test_whole_video_means_no_time_range_argument() -> None:
    assert calls("mute for the whole video") == [{"step_id": "s1", "tool": "mute", "args": {}}]


def test_cutting_the_whole_video_is_not_a_plain_request() -> None:
    assert parse("cut the whole video") is None


@pytest.mark.parametrize(
    "text",
    [
        "can you please blur faces",
        "please blur faces",
        "blur faces, please",
        "Could you blur faces please?",
        "blur faces. Thanks!",
    ],
)
def test_polite_words_around_a_request_are_ignored(text: str) -> None:
    assert calls(text) == calls("blur faces")


def test_first_n_goes_through_resolve_time_like_last_n() -> None:
    result = calls("cut the first 2 minutes")

    assert result == [
        {"step_id": "s1", "tool": "resolve_time", "args": {"phrase": "first 2 minutes"}},
        {"step_id": "s2", "tool": "cut_range", "args": {"time_range": {"$ref": "s1"}}},
    ]


# --- undo / redo ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "tool"),
    [
        ("undo", "undo"),
        ("Undo.", "undo"),
        ("undo that", "undo"),
        ("please undo it", "undo"),
        ("undo the last edit", "undo"),
        ("undo my last change", "undo"),
        ("redo", "redo"),
        ("redo that", "redo"),
        ("redo the last one", "redo"),
    ],
)
def test_undo_and_redo_are_one_call_with_no_arguments(text: str, tool: str) -> None:
    assert calls(text) == [{"step_id": "s1", "tool": tool, "args": {}}]


@pytest.mark.parametrize(
    ("text", "tool", "count"),
    [
        ("undo the last 3 edits", "undo", 3),
        ("undo my last two changes", "undo", 2),
        ("undo last 4 edits", "undo", 4),
        ("undo 3 times", "undo", 3),
        ("undo 2 edits", "undo", 2),
        ("undo twice", "undo", 2),
        ("please undo thrice", "undo", 3),
        ("undo the last 1 edits", "undo", 1),
        ("undo everything", "undo", "all"),
        ("undo all", "undo", "all"),
        ("Undo all of it.", "undo", "all"),
        ("undo all my edits", "undo", "all"),
        ("undo all of the changes", "undo", "all"),
        ("redo twice", "redo", 2),
        ("redo the last 3 changes", "redo", 3),
        ("redo everything", "redo", "all"),
    ],
)
def test_undo_and_redo_take_a_count(text: str, tool: str, count: int | str) -> None:
    args = {} if count == 1 else {"count": count}
    assert calls(text) == [{"step_id": "s1", "tool": tool, "args": args}]


@pytest.mark.parametrize(
    "text",
    [
        "undo the blur",  # undo is linear: the blur may not be the latest edit
        "undo the mute at 0:10",
        "undo and blur faces",  # two requests in one
        "undo, then mute 0:10 to 0:20",
        "mute 0:10 to 0:20 and undo",
        "undo and undo",
        "redo the blur",
        "undo the last few edits",  # no number: asked, never guessed
        "undo 0 edits",
        "undo the last 3",  # "3" what? could be seconds
        "undo everything except the blur",
    ],
)
def test_undo_requests_that_are_not_plain_give_none(text: str) -> None:
    assert parse(text) is None


def test_a_topic_that_is_only_a_time_phrase_is_asked() -> None:
    # #91 review: "about the last 5 seconds" left the topic "the", which a judge could match.
    from vibe.agent import Clarify, plan_request

    assert isinstance(plan_request("mute where she talks about the last 5 seconds"), Clarify)
