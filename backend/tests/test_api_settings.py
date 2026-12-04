# ruff: noqa: F811 (the fixtures imported from test_api_projects)
"""``/api/settings`` and ``/api/projects/{id}/cloud``, and the chat route with a planner LLM.

Keys are write-only, the environment can't be overridden from the page, a cloud model is used
only in a project that opted in (D-017), and a refused change saves nothing. No network: the
Ollama listing points at a closed port and planner models are fakes.
"""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_api_projects import (  # noqa: F401
    client,
    clip,
    get,
    long_clip,
    storage,
    upload,
)

from vibe import settings
from vibe.agent.models import MODELS, PlannerModel
from vibe.agent.providers import Reply, Usage
from vibe.storage import Storage

CLOSED = "http://127.0.0.1:9"
"""Nothing listens on port 9 (discard): the Ollama listing fails fast and says so."""

MUTE_ALL = json.dumps(
    {"clarify": None, "calls": [{"step_id": "s1", "tool": "mute", "args": {"time_range": None}}]}
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in (
        "VIBE_PLANNER_LLM",
        "VIBE_VLM_MODEL",
        "VIBE_VLM_URL",
        "OLLAMA_HOST",
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("VIBE_BACKEND", "stub")
    settings._provider.cache_clear()
    yield
    settings._provider.cache_clear()


class FakeProvider:
    name, model, settings = "fake:model", "model", {}

    def __init__(self) -> None:
        self.users: list[str] = []

    def complete(self, system: str, user: str, schema: object) -> Reply:
        self.users.append(user)
        return Reply(MUTE_ALL, Usage(input=1, output=1), 0.1, "end_turn")


@pytest.fixture
def fake_cloud(monkeypatch: pytest.MonkeyPatch) -> FakeProvider:
    provider = FakeProvider()
    model = PlannerModel("fake-cloud", "Fake Cloud", "anthropic", lambda key, url: provider)
    monkeypatch.setitem(MODELS, "fake-cloud", model)  # type: ignore[index]
    return provider


def put(client: TestClient, **body: object) -> object:
    return client.put("/api/settings", json={"ollama_url": CLOSED, **body})


# --- GET / PUT /api/settings ------------------------------------------------------------------


def test_fresh_settings_choose_nothing_and_list_the_models(client: TestClient) -> None:
    reply = client.get("/api/settings").json()

    assert reply["planner"] == {"value": None, "source": None}
    assert {o["id"] for o in reply["planner_options"]} >= {
        "gemma4-e4b",
        "opus-5-5",
        "gpt-5.6-terra",
    }
    assert {o["provider"] for o in reply["planner_options"] if o["cloud"]} == {
        "anthropic",
        "openai",
        "gemini",
    }
    assert reply["keys"]["anthropic"] == {"set": False, "hint": None, "source": None}
    assert reply["model_backend"] == "stub"


def test_a_saved_key_is_never_sent_back(client: TestClient, storage: Storage) -> None:
    response = put(client, keys={"anthropic": "test-key-a1b2"})

    assert response.status_code == 200, response.text
    assert "test-key-a1b2" not in response.text
    assert response.json()["keys"]["anthropic"] == {
        "set": True,
        "hint": "…a1b2",
        "source": "settings",
    }
    assert "test-key-a1b2" not in client.get("/api/settings").text
    assert settings.load(storage.root).keys == {"anthropic": "test-key-a1b2"}


def test_a_key_is_kept_unless_changed_and_removed_by_an_empty_string(
    client: TestClient, storage: Storage
) -> None:
    put(client, keys={"openai": "sk-one"})
    put(client, planner="gemma4-e4b")  # no keys: keep them
    assert settings.load(storage.root).keys == {"openai": "sk-one"}

    put(client, keys={"openai": ""})

    assert settings.load(storage.root).keys == {}


def test_a_cloud_planner_without_its_key_is_refused_and_nothing_is_saved(
    client: TestClient, storage: Storage, fake_cloud: FakeProvider
) -> None:
    response = put(client, planner="fake-cloud")

    assert response.status_code == 422
    assert "needs an API key for Anthropic" in response.json()["detail"]
    assert not settings.path(storage.root).exists()


def test_a_cloud_planner_with_its_key_is_saved(
    client: TestClient, storage: Storage, fake_cloud: FakeProvider
) -> None:
    response = put(client, planner="fake-cloud", keys={"anthropic": "sk-k"})

    assert response.status_code == 200, response.text
    assert response.json()["planner"] == {"value": "fake-cloud", "source": "settings"}


def test_an_unknown_planner_or_a_bad_url_is_refused(client: TestClient) -> None:
    assert put(client, planner="gpt-17").status_code == 422
    response = client.put("/api/settings", json={"ollama_url": "file:///etc"})
    assert response.status_code == 422
    assert "http(s)://host" in response.json()["detail"]


def test_the_environment_cant_be_overridden_from_the_page(
    client: TestClient, storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_PLANNER_LLM", "qwen3.5-4b")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-zz99")

    reply = client.get("/api/settings").json()
    assert reply["planner"] == {"value": "qwen3.5-4b", "source": "environment"}
    assert reply["keys"]["openai"] == {"set": True, "hint": "…zz99", "source": "environment"}

    assert put(client, planner="gemma4-e4b").status_code == 422
    assert put(client, planner="qwen3.5-4b", keys={"openai": "sk-other"}).status_code == 422
    assert put(client, planner="qwen3.5-4b").status_code == 200  # sending it back is fine
    assert settings.load(storage.root).planner is None  # the environment's value isn't copied


def test_the_ollama_listing_says_why_it_failed(client: TestClient) -> None:
    put(client)

    reply = client.get("/api/settings").json()

    assert reply["ollama_url"] == {"value": CLOSED, "source": "settings"}
    assert reply["local_models_error"].startswith(f"no answer from {CLOSED}")


def test_an_ollama_that_never_answers_doesnt_hold_the_settings_page() -> None:
    """Dry run 4, bug 7: with no Ollama, Settings showed "Loading…" for ~4 s. A server that takes
    the connection and never answers is given up on within a second."""
    import socket
    import time

    from vibe.api import settings as settings_api

    # ``localhost`` can be tried on two addresses (::1, then 127.0.0.1), each up to the timeout.
    assert 2 * settings_api.OLLAMA_TIMEOUT_S <= 1.0
    with socket.socket() as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen()
        url = f"http://127.0.0.1:{silent.getsockname()[1]}"
        started = time.perf_counter()
        models, error = settings_api._ollama_models(url)
        waited = time.perf_counter() - started
    assert models == [] and error is not None and error.startswith(f"no answer from {url}")
    assert waited < 1.0


# --- the project's opt-in ---------------------------------------------------------------------


def test_cloud_models_are_off_until_the_project_opts_in(
    client: TestClient,
    clip: Path,
) -> None:
    project_id = upload(client, clip)["project_id"]
    url = f"/api/projects/{project_id}/cloud"

    assert client.get(url).json() == {"allowed": False, "allowed_at": None}
    allowed = client.put(url, json={"allowed": True}).json()
    assert allowed["allowed"] is True and allowed["allowed_at"]
    assert client.put(url, json={"allowed": False}).json()["allowed"] is False
    assert client.get("/api/projects/nope/cloud").status_code == 404


# --- the chat route ---------------------------------------------------------------------------


def test_without_a_planner_the_reply_says_to_choose_one(
    client: TestClient,
    long_clip: Path,
) -> None:
    put(client, keys={"anthropic": "test-key-k"})  # a key alone doesn't choose a model
    project_id = upload(client, long_clip)["project_id"]

    reply = client.post(
        f"/api/projects/{project_id}/requests", json={"text": "make it silent please"}
    ).json()

    assert reply["status"] == "clarify"
    assert "No planner model is chosen" in reply["reply"]


def test_a_cloud_planner_isnt_asked_without_the_opt_in_and_says_why(
    client: TestClient,
    long_clip: Path,
    fake_cloud: FakeProvider,
) -> None:
    put(client, planner="fake-cloud", keys={"anthropic": "sk-k"})
    project_id = upload(client, long_clip)["project_id"]

    reply = client.post(
        f"/api/projects/{project_id}/requests", json={"text": "make it silent please"}
    ).json()

    assert reply["status"] == "clarify"
    assert "hasn't allowed cloud models" in reply["reply"]
    assert fake_cloud.users == []  # nothing left this machine


def test_templates_still_work_when_the_planner_cant_be_used(
    client: TestClient,
    long_clip: Path,
    fake_cloud: FakeProvider,
) -> None:
    put(client, planner="fake-cloud", keys={"anthropic": "sk-k"})
    project_id = upload(client, long_clip)["project_id"]

    reply = client.post(
        f"/api/projects/{project_id}/requests", json={"text": "mute 0:01 to 0:02"}
    ).json()

    assert reply["status"] == "applied"
    assert fake_cloud.users == []


def test_with_the_opt_in_the_cloud_planner_plans_and_the_plan_is_applied(
    client: TestClient,
    long_clip: Path,
    fake_cloud: FakeProvider,
) -> None:
    put(client, planner="fake-cloud", keys={"anthropic": "sk-k"})
    project_id = upload(client, long_clip)["project_id"]
    client.put(f"/api/projects/{project_id}/cloud", json={"allowed": True})

    reply = client.post(
        f"/api/projects/{project_id}/requests", json={"text": "make it silent please"}
    ).json()

    assert reply["status"] == "applied", reply
    assert fake_cloud.users and "make it silent please" in fake_cloud.users[0]
    assert get(client, project_id, "state")["mutes"]


# --- vision thresholds ----------------------------------------------------------------------


def test_vision_settings_start_at_the_tested_defaults(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VIBE_VISION_DETECTORS", raising=False)
    vision = client.get("/api/settings").json()["vision"]

    assert vision["values"] == vision["defaults"]
    assert vision["defaults"] == {
        "face_threshold": 0.6,
        "face_grow": 2.2,
        "min_conf": 0.3,
        "uncertain_below": 0.5,
    }
    assert vision["detectors_from_env"] is False


def test_vision_settings_are_saved_rounded_and_kept_when_not_sent(
    client: TestClient, storage: Storage
) -> None:
    reply = put(client, vision={"face_grow": 1.600001, "min_conf": 0.4})

    assert reply.status_code == 200, reply.text
    values = reply.json()["vision"]["values"]
    assert (values["face_grow"], values["min_conf"]) == (1.6, 0.4)
    assert values["face_threshold"] == 0.6  # unset: the default
    assert settings.load(storage.root).vision.face_grow == 1.6
    # A save without ``vision`` (an older page) keeps them.
    assert put(client).json()["vision"]["values"]["face_grow"] == 1.6
    # A null field goes back to its default.
    reply = put(client, vision={"face_grow": None, "min_conf": 0.4})
    assert reply.json()["vision"]["values"]["face_grow"] == 2.2


@pytest.mark.parametrize(
    "vision",
    [{"face_grow": 0.5}, {"face_grow": 5}, {"face_threshold": 0}, {"min_conf": 1.5}, {"x": 1}],
)
def test_out_of_range_vision_settings_are_refused_and_nothing_is_saved(
    client: TestClient, storage: Storage, vision: dict[str, object]
) -> None:
    assert put(client, vision=vision).status_code == 422
    assert settings.load(storage.root).vision == settings.VisionSettings()


def test_detectors_from_the_environment_are_flagged(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_VISION_DETECTORS", "yunet:weights=@yunet,grow=2.6")

    assert client.get("/api/settings").json()["vision"]["detectors_from_env"] is True


def test_the_planner_sees_the_chat_so_far(
    client: TestClient,
    long_clip: Path,
    fake_cloud: FakeProvider,
) -> None:
    """A follow-up ("now the second half too") only makes sense with the earlier turns."""
    put(client, planner="fake-cloud", keys={"anthropic": "sk-k"})
    project_id = upload(client, long_clip)["project_id"]
    client.put(f"/api/projects/{project_id}/cloud", json={"allowed": True})
    url = f"/api/projects/{project_id}/requests"

    first = client.post(url, json={"text": "mute 0:01 to 0:02"}).json()  # a template: no LLM
    client.post(url, json={"text": "make it silent please"})
    client.post(url, json={"text": "do that again for the music"})

    assert fake_cloud.users[0].endswith("Request: make it silent please")
    assert "Earlier in this chat" in fake_cloud.users[0]
    assert "User: mute 0:01 to 0:02" in fake_cloud.users[0]
    assert f"You replied: {first['reply']}" in fake_cloud.users[0]
    later = fake_cloud.users[1]
    assert later.index("User: mute 0:01 to 0:02") < later.index("User: make it silent please")
    assert later.endswith("Request: do that again for the music")
