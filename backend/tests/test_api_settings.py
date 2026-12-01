"""The Settings page's routes: saved choices reach the environment, keys never come back out,
and settings that don't work are refused without changing anything."""

import json
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from vibe.agent.llm import PlannerConfigError
from vibe.api import projects, settings
from vibe.api.app import app
from vibe.storage import Storage

KEY = "sk-test-not-a-real-key-1234"


@pytest.fixture
def storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Storage]:
    # The routes write os.environ directly; monkeypatch puts every managed name back afterwards.
    for name in settings._MANAGED:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("VIBE_BACKEND", "stub")
    monkeypatch.setattr(settings, "_ollama_models", lambda url: (["gemma3:12b"], None))
    store = Storage(tmp_path / "data")
    app.dependency_overrides[projects.get_storage] = lambda: store
    yield store
    app.dependency_overrides.clear()


@pytest.fixture
def client(storage: Storage) -> TestClient:
    return TestClient(app)


def test_defaults_list_claude_openai_and_local_models(client: TestClient) -> None:
    reply = client.get("/api/settings").json()
    assert reply["planner"] is None and reply["judge"] is None
    planners = {o["id"]: o["provider"] for o in reply["planner_options"]}
    assert planners["opus-5-5"] == "anthropic"
    assert planners["gpt-5.6-terra"] == "openai"
    assert planners["gemma4-e4b"] == "local"
    assert "groq-gpt-oss-120b" not in planners  # free hosted tiers stay benchmark-only
    judges = {o["id"]: o["provider"] for o in reply["judge_options"]}
    assert judges["claude-opus-5-5"] == "anthropic" and judges["gemma3:12b"] == "local"
    assert reply["anthropic_key"] == {"set": False, "hint": None, "source": None}


def test_a_key_is_saved_and_applied_but_never_sent_back(
    client: TestClient, storage: Storage
) -> None:
    response = client.put("/api/settings", json={"openai_key": KEY})
    assert response.status_code == 200, response.text
    assert KEY not in response.text
    assert response.json()["openai_key"] == {"set": True, "hint": "…1234", "source": "settings"}
    assert os.environ["OPENAI_API_KEY"] == KEY
    saved = json.loads((storage.root / settings.SETTINGS_FILE).read_text(encoding="utf-8"))
    assert saved["keys"] == {"OPENAI_API_KEY": KEY}
    assert KEY not in client.get("/api/settings").text


def test_null_keeps_a_key_and_empty_removes_it(client: TestClient) -> None:
    client.put("/api/settings", json={"anthropic_key": KEY})
    kept = client.put("/api/settings", json={"anthropic_key": None}).json()
    assert kept["anthropic_key"]["set"] is True
    removed = client.put("/api/settings", json={"anthropic_key": ""}).json()
    assert removed["anthropic_key"]["set"] is False
    assert "ANTHROPIC_API_KEY" not in os.environ


def test_a_key_from_the_environment_says_so(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    status = client.get("/api/settings").json()["anthropic_key"]
    assert status == {"set": True, "hint": "…1234", "source": "environment"}


def test_a_cloud_judge_needs_the_crops_opt_in(client: TestClient, storage: Storage) -> None:
    response = client.put("/api/settings", json={"judge": "claude-opus-5-5"})
    assert response.status_code == 422
    assert "D-017" in response.json()["detail"]
    assert not (storage.root / settings.SETTINGS_FILE).exists()
    assert "VIBE_VLM_MODEL" not in os.environ


def test_unknown_planner_is_refused(client: TestClient) -> None:
    response = client.put("/api/settings", json={"planner": "gpt-2"})
    assert response.status_code == 422
    assert "VIBE_PLANNER_LLM" not in os.environ


def test_a_planner_that_cant_be_built_changes_nothing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, storage: Storage
) -> None:
    def broken() -> None:
        raise PlannerConfigError("needs ANTHROPIC_API_KEY")

    monkeypatch.setattr(settings, "planner_from_env", broken)
    response = client.put("/api/settings", json={"planner": "opus-5-5", "anthropic_key": KEY})
    assert response.status_code == 422
    assert response.json()["detail"].startswith("planner:")
    assert "VIBE_PLANNER_LLM" not in os.environ and "ANTHROPIC_API_KEY" not in os.environ
    assert not (storage.root / settings.SETTINGS_FILE).exists()


def test_a_working_choice_is_saved_and_applied(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "planner_from_env", lambda: None)
    reply = client.put(
        "/api/settings",
        json={
            "planner": "gemma4-e4b",
            "judge": "gemma3:12b",
            "ollama_url": "http://localhost:11435/",
        },
    ).json()
    assert reply["planner"] == "gemma4-e4b" and reply["judge"] == "gemma3:12b"
    assert reply["judge_cloud_ok"] is False
    assert os.environ["OLLAMA_HOST"] == os.environ["VIBE_VLM_URL"] == "http://localhost:11435"


def test_saved_settings_are_applied_at_startup(storage: Storage) -> None:
    storage.root.mkdir(parents=True)
    (storage.root / settings.SETTINGS_FILE).write_text(
        json.dumps(
            {"judge": "gpt-5.6-terra", "judge_cloud_ok": True, "keys": {"OPENAI_API_KEY": KEY}}
        ),
        encoding="utf-8",
    )
    assert settings.apply_saved(storage) is True
    assert os.environ["VIBE_VLM_MODEL"] == "gpt-5.6-terra"
    assert os.environ["VIBE_VLM_ALLOW_CLOUD"] == "1"
    assert os.environ["OPENAI_API_KEY"] == KEY


def test_no_file_means_the_environment_stays(storage: Storage) -> None:
    assert settings.apply_saved(storage) is False
