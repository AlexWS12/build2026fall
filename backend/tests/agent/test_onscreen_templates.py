"""F-22: "cut every part with the dog" plans find_on_screen and cut_ranges on its ``$ref``.

Only the on-screen phrasings and the nouns they name are matched; bare "remove the dog" (F-15),
time phrases and spoken phrases (F-21) keep their existing behaviour.
"""

import pytest

from vibe.agent.templates import _ON_SCREEN_NOUNS, parse


def calls(text: str) -> list[dict]:
    plan = parse(text)
    assert plan is not None, f"no template matched {text!r}"
    return [c.model_dump() for c in plan.calls]


def on_screen_plan(label: str) -> list[dict]:
    return [
        {"step_id": "s1", "tool": "find_on_screen", "args": {"label": label}},
        {"step_id": "s2", "tool": "cut_ranges", "args": {"time_ranges": {"$ref": "s1"}}},
    ]


@pytest.mark.parametrize(
    "text",
    [
        "cut every part with the dog",
        "cut all the parts with a dog",
        "remove every bit with the dog",
        "delete all the scenes with a dog",
        "cut the sections with the dog",
        "remove the moments with a dog",
        "cut every part with the dog appears",
        "cut every part where the dog appears",
        "cut every part showing a dog",
        "cut every part showing a dog is on screen",
        "cut out the parts with a dog",
        "cut out the scenes with a dog",
        "cut wherever a dog appears",
        "cut wherever the dog shows up",
        "cut wherever a dog is on screen",
        "delete wherever a dog appears",
    ],
)
def test_each_phrasing_plans_find_on_screen_then_cut_ranges(text: str) -> None:
    assert calls(text) == on_screen_plan("dog")


@pytest.mark.parametrize(("noun", "label"), sorted(_ON_SCREEN_NOUNS.items()))
def test_every_noun_in_the_map_plans_its_label(noun: str, label: str) -> None:
    assert calls(f"cut every part with a {noun}") == on_screen_plan(label)


@pytest.mark.parametrize(
    ("noun", "label"),
    [
        ("dogs", "dog"),
        ("puppy", "dog"),
        ("cats", "cat"),
        ("cars", "car"),
        ("people", "person"),
        ("bike", "bicycle"),
        ("bicycle", "bicycle"),
        ("motorbike", "motorcycle"),
        ("motorcycle", "motorcycle"),
        ("bus", "bus"),
        ("truck", "truck"),
        ("birds", "bird"),
        ("horses", "horse"),
        ("phone", "cell phone"),
        ("cellphone", "cell phone"),
        ("laptop", "laptop"),
        ("tv", "tv"),
        ("faces", "face"),
        ("plate", "license_plate"),
        ("licence plate", "license_plate"),
        ("license plates", "license_plate"),
    ],
)
def test_the_noun_map_covers_plurals_and_synonyms(noun: str, label: str) -> None:
    assert calls(f"cut every part with the {noun}") == on_screen_plan(label)


@pytest.mark.parametrize(
    "text",
    [
        "CUT EVERY PART WITH THE DOG",
        "Cut Every Part With The Dog",
        "cut every part with the dog.",
        "cut every part with the dog!",
        "please cut every part with the dog",
        "cut every part with the dog, please",
        "  cut   every part with the dog  ",
    ],
)
def test_case_spacing_and_trailing_punctuation_do_not_matter(text: str) -> None:
    assert calls(text) == on_screen_plan("dog")


def test_the_step_shape_is_the_find_then_cut_pair() -> None:
    plan = parse("cut every part with the dog")
    assert plan is not None
    assert [c.tool for c in plan.calls] == ["find_on_screen", "cut_ranges"]
    assert plan.calls[1].args == {"time_ranges": {"$ref": plan.calls[0].step_id}}


def test_a_later_clause_is_planned_after_the_on_screen_cut() -> None:
    result = calls("cut every part with the dog and cut 0:10 to 0:20")
    assert [c["tool"] for c in result] == ["find_on_screen", "cut_ranges", "cut_range"]


@pytest.mark.parametrize(
    "text",
    [
        "remove the dog",  # F-15: erasing it from the frame, asked about as before
        "remove the person",
        "delete the cat",
        "cut the dog",
        "remove all the dogs",
    ],
)
def test_a_bare_noun_is_not_a_cut_by_screen_content(text: str) -> None:
    assert parse(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "cut the first 10 seconds",
        "cut from 0:05 to 0:10",
        "cut 0:10 to 0:20",
        "cut the last 2 minutes",
    ],
)
def test_time_phrases_keep_their_cut(text: str) -> None:
    assert "find_on_screen" not in [c["tool"] for c in calls(text)]


def test_cut_where_he_says_still_plans_find_speech() -> None:
    result = calls("cut the part where she said hello")
    assert [c["tool"] for c in result] == ["find_speech", "cut_range"]


@pytest.mark.parametrize(
    "text",
    [
        "cut the part where she talks about the dog",
        "cut the part where the dog says woof",
        "cut where he says hello",
    ],
)
def test_spoken_phrases_never_plan_find_on_screen(text: str) -> None:
    plan = parse(text)
    assert plan is None or "find_on_screen" not in [c.tool for c in plan.calls]


@pytest.mark.parametrize(
    "text",
    [
        "cut every part with the sunset",  # not a detector label: asked, not searched
        "cut wherever a rainbow appears",
        "cut every part with the dog in it",  # a description, not a label
        "cut wherever a dog is",  # no "on screen" / "appears": not the phrasing
        "cut every part where he says hello",  # spoken, not on screen
        "cut every part with the dog from 0:10 to 0:20",
        "cut every part with the man",  # one individual: a label would cut everyone
        "cut wherever someone appears",
    ],
)
def test_unknown_or_unsupported_nouns_fall_through_to_the_existing_path(text: str) -> None:
    plan = parse(text)
    assert plan is None or "find_on_screen" not in [c.tool for c in plan.calls]


# --- A described person (F-22 with F-13) ---------------------------------------------------


def described_plan(description: str) -> list[dict]:
    args = {"label": "person", "description": description}
    return [
        {"step_id": "s1", "tool": "find_on_screen", "args": args},
        {"step_id": "s2", "tool": "cut_ranges", "args": {"time_ranges": {"$ref": "s1"}}},
    ]


@pytest.mark.parametrize(
    ("text", "description"),
    [
        ("cut every part with the person in red", "in red"),
        ("cut all the parts with a person in red", "in red"),
        ("remove the scenes with a person in a blue jacket", "in a blue jacket"),
        ("cut the parts showing people wearing hats", "wearing hats"),
        ("cut every part with the person with a bag", "with a bag"),
        ("cut every part where the person in red appears", "in red"),
        ("cut wherever the person in red appears", "in red"),
        ("cut wherever a person dressed in green shows up", "dressed in green"),
        # A cut only takes sure matches anyway: "only if sure" changes nothing.
        ("cut every part with the person in red, only if sure", "in red"),
    ],
)
def test_a_described_person_plans_find_on_screen_with_the_description(
    text: str, description: str
) -> None:
    assert calls(text) == described_plan(description)


@pytest.mark.parametrize(
    "text",
    [
        "cut the part with the person on the left",  # a place, not a look
        "cut the part with the person in red from 0:10 to 0:20",  # a time inside
        "cut every part with the person in",  # nothing to look for
        "cut every part with the person except the one in red",  # a negation
        "cut every part with the person in red and the person in blue",  # two targets
        "cut every part with the dog in red",  # descriptions are for people only
        "cut wherever the person in red is",  # no "appears" / "on screen"
    ],
)
def test_a_description_that_isnt_only_a_look_is_not_planned(text: str) -> None:
    plan = parse(text)
    assert plan is None or all(
        "description" not in c.args for c in plan.calls if c.tool == "find_on_screen"
    )


def test_masking_a_described_person_is_unchanged() -> None:
    assert [c["tool"] for c in calls("blur the person in red")] == [
        "find_by_description",
        "add_mask",
    ]
