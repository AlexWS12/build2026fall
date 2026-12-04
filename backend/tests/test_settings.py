"""``vibe.settings``: the environment wins, keys stay private, cloud models need the project's
opt-in (D-017), and nothing writes ``os.environ``."""

import json
import os
import stat
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest

from vibe import settings
from vibe.agent.models import MODELS, PlannerModel
from vibe.agent.providers import Reply, Usage
from vibe.modules.vision.describe import ColorJudge
from vibe.settings import PlannerUnavailable, SavedSettings, SettingsError
from vibe.storage import Project, Storage

MANAGED = (
    "VIBE_PLANNER_LLM",
    "VIBE_VLM_MODEL",
    "VIBE_VLM_URL",
    "OLLAMA_HOST",
    "VIBE_VLM_ALLOW_CLOUD",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in MANAGED:
        monkeypatch.delenv(name, raising=False)
    settings._provider.cache_clear()
    yield
    settings._provider.cache_clear()


@pytest.fixture
def storage(tmp_path: Path) -> Storage:
    return Storage(tmp_path / "data")


@pytest.fixture
def project(storage: Storage, tmp_path: Path) -> Project:
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"not decoded by these tests")
    return storage.create_project(video)


class FakeProvider:
    name, model, settings = "fake:model", "model", {}

    def complete(self, system: str, user: str, schema: object) -> Reply:
        return Reply('{"clarify": "which one?"}', Usage(input=1, output=1), 0.1, "end_turn")


@pytest.fixture
def fake_cloud_model(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str | None, str]]:
    """A cloud planner model that records the (key, url) it was built with."""
    built: list[tuple[str | None, str]] = []

    def build(key: str | None, url: str) -> FakeProvider:
        built.append((key, url))
        return FakeProvider()

    monkeypatch.setitem(
        MODELS, "fake-cloud", PlannerModel("fake-cloud", "Fake", "anthropic", build)
    )  # type: ignore[index]
    return built


# --- the file and precedence --------------------------------------------------------------


def test_no_file_means_nothing_chosen(storage: Storage) -> None:
    current = settings.effective(storage.root)

    assert current.planner.value is None and current.planner.source is None
    assert current.judge.value is None
    assert current.judge_url == "http://localhost:11434"
    assert all(c.value is None for c in current.keys.values())


def test_saved_settings_are_used_and_the_file_is_private(storage: Storage) -> None:
    settings.save(storage.root, SavedSettings(planner="gemma4-e4b", keys={"anthropic": "sk-1234"}))

    current = settings.effective(storage.root)

    assert (current.planner.value, current.planner.source) == ("gemma4-e4b", "settings")
    assert current.key("anthropic") == "sk-1234"
    if os.name != "nt":  # Windows has no POSIX mode bits: it reports 0o666 whatever the ACL
        mode = stat.S_IMODE(settings.path(storage.root).stat().st_mode)
        assert mode & 0o077 == 0  # the keys are readable by the owner only


def test_the_environment_wins_over_settings(
    storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.save(
        storage.root,
        SavedSettings(planner="gemma4-e4b", ollama_url="http://saved:1", keys={"openai": "sk-s"}),
    )
    monkeypatch.setenv("VIBE_PLANNER_LLM", "qwen3.5-4b")
    monkeypatch.setenv("OLLAMA_HOST", "http://env:2")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")

    current = settings.effective(storage.root)

    assert (current.planner.value, current.planner.source) == ("qwen3.5-4b", "environment")
    assert current.ollama_url.value == "http://env:2"
    assert current.judge_url == "http://env:2"  # one Ollama server unless VIBE_VLM_URL says
    assert (current.keys["openai"].value, current.keys["openai"].source) == (
        "sk-env",
        "environment",
    )


def test_a_broken_file_is_an_error_not_a_silent_default(storage: Storage) -> None:
    settings.path(storage.root).parent.mkdir(parents=True)
    settings.path(storage.root).write_text("{not json")

    with pytest.raises(SettingsError, match="fix or delete it"):
        settings.effective(storage.root)


def test_nothing_is_written_to_the_environment(storage: Storage, project: Project) -> None:
    before = {name: os.environ.get(name) for name in MANAGED}
    settings.save(storage.root, SavedSettings(planner="gemma4-e4b", keys={"anthropic": "sk-x"}))

    settings.planner_for(storage.root, project)

    assert {name: os.environ.get(name) for name in MANAGED} == before


# --- the planner -----------------------------------------------------------------------------


def test_no_planner_means_templates_only(storage: Storage, project: Project) -> None:
    assert settings.planner_for(storage.root, project) is None


def test_an_unknown_planner_is_refused(storage: Storage, project: Project) -> None:
    settings.save(storage.root, SavedSettings(planner="gpt-17"))

    with pytest.raises(PlannerUnavailable, match="isn't a model this app offers"):
        settings.planner_for(storage.root, project)


def test_a_cloud_planner_needs_the_projects_opt_in(
    storage: Storage, project: Project, fake_cloud_model: list[tuple[str | None, str]]
) -> None:
    settings.save(storage.root, SavedSettings(planner="fake-cloud", keys={"anthropic": "sk-k"}))

    with pytest.raises(PlannerUnavailable, match="hasn't allowed cloud models"):
        settings.planner_for(storage.root, project)
    assert fake_cloud_model == []  # refused before anything was built

    project.set_cloud_allowed(True)
    planner = settings.planner_for(storage.root, project)

    assert planner is not None
    assert fake_cloud_model == [("sk-k", "http://localhost:11434")]


def test_a_cloud_planner_needs_a_key(
    storage: Storage, project: Project, fake_cloud_model: list[tuple[str | None, str]]
) -> None:
    settings.save(storage.root, SavedSettings(planner="fake-cloud"))
    project.set_cloud_allowed(True)

    with pytest.raises(PlannerUnavailable, match="needs an API key for Anthropic"):
        settings.planner_for(storage.root, project)


def test_each_request_gets_its_own_planner_on_one_provider(
    storage: Storage, project: Project, fake_cloud_model: list[tuple[str | None, str]]
) -> None:
    settings.save(storage.root, SavedSettings(planner="fake-cloud", keys={"anthropic": "sk-k"}))
    project.set_cloud_allowed(True)

    first = settings.planner_for(storage.root, project)
    second = settings.planner_for(storage.root, project)

    assert first is not second  # a SchemaPlanner keeps one request's attempts
    assert first is not None and second is not None
    assert first.provider is second.provider and len(fake_cloud_model) == 1


def test_a_new_key_builds_a_new_provider(
    storage: Storage, project: Project, fake_cloud_model: list[tuple[str | None, str]]
) -> None:
    project.set_cloud_allowed(True)
    for key in ("sk-old", "sk-new"):
        settings.save(storage.root, SavedSettings(planner="fake-cloud", keys={"anthropic": key}))
        settings.planner_for(storage.root, project)

    assert [k for k, _ in fake_cloud_model] == ["sk-old", "sk-new"]


def test_a_local_planner_needs_no_opt_in_and_uses_the_saved_server(
    storage: Storage, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[tuple[str | None, str]] = []
    local = PlannerModel(
        "fake-local", "Local", "local", lambda k, u: built.append((k, u)) or FakeProvider()
    )  # type: ignore[func-returns-value]
    monkeypatch.setitem(MODELS, "fake-local", local)  # type: ignore[index]
    settings.save(storage.root, SavedSettings(planner="fake-local", ollama_url="http://gpu:11434"))

    assert settings.planner_for(storage.root, project) is not None
    assert built == [(None, "http://gpu:11434")]


def test_the_catalog_offers_the_cloud_providers_and_local_models() -> None:
    providers = {m.provider for m in MODELS.values()}

    assert providers >= {"anthropic", "openai", "gemini", "local"}
    assert MODELS["gemma4-e4b"].cloud is False and MODELS["opus-5-5"].cloud is True


# --- the description judge ------------------------------------------------------------------


def test_the_stub_backend_judges_colours_whatever_is_chosen(
    storage: Storage, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_BACKEND", "stub")
    settings.save(storage.root, SavedSettings(judge="claude-haiku-5-5"))

    assert isinstance(settings.judge_for(storage, project), ColorJudge)


def test_a_cloud_judge_needs_the_projects_opt_in_even_with_the_env_flag(
    storage: Storage, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vibe.modules.vision.describe import DescribeError

    monkeypatch.setenv("VIBE_BACKEND", "local")
    monkeypatch.setenv("VIBE_VLM_ALLOW_CLOUD", "1")  # the CLI's switch; the app asks the project
    settings.save(storage.root, SavedSettings(judge="claude-haiku-5-5"))

    with pytest.raises(DescribeError, match="allow cloud models for this project in Settings"):
        settings.judge_for(storage, project)


def test_a_local_judge_uses_the_saved_server(
    storage: Storage, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vibe.modules.vision.vlm import VlmJudge

    monkeypatch.setenv("VIBE_BACKEND", "local")
    settings.save(storage.root, SavedSettings(judge="qwen3.5:4b", ollama_url="http://127.0.0.1:9"))

    judge = settings.judge_for(storage, project)

    assert isinstance(judge, VlmJudge)
    assert judge.url == "http://127.0.0.1:9"


# --- the project's opt-in -------------------------------------------------------------------


def test_the_opt_in_is_off_by_default_and_per_project(storage: Storage, tmp_path: Path) -> None:
    video = tmp_path / "v.mp4"
    video.write_bytes(np.zeros(8, dtype=np.uint8).tobytes())
    one, two = storage.create_project(video), storage.create_project(video)

    one.set_cloud_allowed(True)

    assert one.cloud_allowed() and not two.cloud_allowed()
    assert storage.open_project(one.id).cloud_allowed()  # saved, not in memory
    one.set_cloud_allowed(False)
    assert not storage.open_project(one.id).cloud_allowed()


def test_an_unreadable_opt_in_counts_as_none(project: Project) -> None:
    project.cloud_path.write_text(json.dumps({"allowed_at": "yesterday"}))

    assert project.cloud_allowed() is False


def test_the_old_claude_setting_still_names_a_model(
    storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_PLANNER_LLM", "claude")  # the earlier Claude planner's value

    current = settings.effective(storage.root)

    assert (current.planner.value, current.planner.source) == ("opus-5-5", "environment")


# --- vision thresholds ----------------------------------------------------------------------


def test_default_vision_settings_keep_the_cache_key(
    storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tracks analysed before the Settings page had vision settings are still the ones used."""
    from vibe import config
    from vibe.modules.vision.analysis import VisionAnalysis

    monkeypatch.delenv("VIBE_VISION_DETECTORS", raising=False)
    analysis = settings.vision_analysis(storage.root)

    assert analysis.detectors == list(config.DEFAULT_VISION_DETECTORS)
    assert (
        analysis.key
        == VisionAnalysis(
            list(config.DEFAULT_VISION_DETECTORS), every=config.vision_every(), stitch={}, heads={}
        ).key
    )


def test_saved_vision_settings_reach_the_analysis_and_change_its_key(
    storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VIBE_VISION_DETECTORS", raising=False)
    before = settings.vision_analysis(storage.root).key
    settings.save(
        storage.root,
        settings.SavedSettings(
            vision=settings.VisionSettings(face_threshold=0.5, face_grow=1.8, min_conf=0.25)
        ),
    )

    analysis = settings.vision_analysis(storage.root)

    assert analysis.detectors[1] == "yunet:weights=@yunet,threshold=0.5,grow=1.8"
    assert analysis.tracker_settings.min_conf == 0.25
    assert analysis.key != before


def test_detectors_from_the_environment_ignore_the_face_settings(
    storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIBE_VISION_DETECTORS", "stub:color=red,label=face")
    settings.save(
        storage.root,
        settings.SavedSettings(vision=settings.VisionSettings(face_grow=1.8, uncertain_below=0.7)),
    )

    analysis = settings.vision_analysis(storage.root)

    assert analysis.detectors == ["stub:color=red,label=face"]
    assert analysis.tracker_settings.uncertain_below == 0.7  # the tracker ones still apply


# --- the topic judge follows the planner (D-031) --------------------------------------------


class TopicReply:
    name, model, settings = "fake:topics", "topics", {}

    def complete(self, system: str, user: str, schema: object) -> Reply:
        return Reply('{"about": [1], "unsure": []}', Usage(input=1, output=1), 0.1, "end_turn")


@pytest.fixture
def topic_models(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str | None, str]]:
    """A cloud and a local planner model that answer topic questions and record how they were
    built; the backend is ``local`` with no ``VIBE_TOPIC_MODEL``."""
    built: list[tuple[str | None, str]] = []

    def build(key: str | None, url: str) -> TopicReply:
        built.append((key, url))
        return TopicReply()

    monkeypatch.setitem(
        MODELS, "fake-cloud", PlannerModel("fake-cloud", "Fake", "anthropic", build)
    )  # type: ignore[index]
    monkeypatch.setitem(MODELS, "fake-local", PlannerModel("fake-local", "Local", "local", build))  # type: ignore[index]
    monkeypatch.setenv("VIBE_BACKEND", "local")
    monkeypatch.delenv("VIBE_TOPIC_MODEL", raising=False)
    return built


def test_a_cloud_planner_judges_topics_in_a_project_that_allows_it(
    storage: Storage, project: Project, topic_models: list[tuple[str | None, str]]
) -> None:
    from vibe.modules.topics import ProviderTopicJudge

    settings.save(storage.root, SavedSettings(planner="fake-cloud", keys={"anthropic": "sk-a"}))
    project.set_cloud_allowed(True)

    judge = settings.topic_judge_for(storage, project)

    assert isinstance(judge, ProviderTopicJudge)
    assert topic_models == []  # built on first use, not before
    assert judge.judge(["the emails", "the game"], "emails") == ["yes", "no"]
    assert topic_models == [("sk-a", "http://localhost:11434")]


def test_a_cloud_planner_never_gets_the_transcript_without_the_opt_in(
    storage: Storage,
    project: Project,
    topic_models: list[tuple[str | None, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from vibe.toolbox import TopicJudgeError

    monkeypatch.setenv("VIBE_TOPIC_URL", "http://127.0.0.1:9")  # this machine, nothing listening
    settings.save(storage.root, SavedSettings(planner="fake-cloud", keys={"anthropic": "sk-a"}))

    judge = settings.topic_judge_for(storage, project)

    with pytest.raises(TopicJudgeError, match="hasn't allowed cloud models.*Allow cloud models"):
        judge.judge(["a"], "x")
    assert topic_models == []  # the cloud model was never built


def test_a_cloud_planner_with_no_key_says_so_when_asked(
    storage: Storage, project: Project, topic_models: list[tuple[str | None, str]]
) -> None:
    from vibe.toolbox import TopicJudgeError

    settings.save(storage.root, SavedSettings(planner="fake-cloud"))
    project.set_cloud_allowed(True)

    with pytest.raises(TopicJudgeError, match="needs an API key for Anthropic"):
        settings.topic_judge_for(storage, project).judge(["a"], "x")


def test_a_local_planner_judges_topics_on_the_saved_server(
    storage: Storage, project: Project, topic_models: list[tuple[str | None, str]]
) -> None:
    settings.save(storage.root, SavedSettings(planner="fake-local", ollama_url="http://box:1"))

    assert settings.topic_judge_for(storage, project).judge(["a"], "x") == ["yes"]
    assert topic_models == [(None, "http://box:1")]


@pytest.mark.parametrize("env", [{"VIBE_BACKEND": "stub"}, {"VIBE_TOPIC_MODEL": "qwen3:4b"}])
def test_stub_and_an_env_topic_model_win_over_settings(
    storage: Storage,
    project: Project,
    topic_models: list[tuple[str | None, str]],
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, str],
) -> None:
    from vibe.modules.topics import KeywordJudge, LlmTopicJudge

    for name, value in env.items():
        monkeypatch.setenv(name, value)
    settings.save(storage.root, SavedSettings(planner="fake-cloud", keys={"anthropic": "sk-a"}))
    project.set_cloud_allowed(True)

    judge = settings.topic_judge_for(storage, project)

    assert isinstance(judge, KeywordJudge if "VIBE_BACKEND" in env else LlmTopicJudge)


def test_no_planner_keeps_the_backends_judge(
    storage: Storage, project: Project, topic_models: list[tuple[str | None, str]]
) -> None:
    from vibe.modules.topics import LlmTopicJudge

    assert isinstance(settings.topic_judge_for(storage, project), LlmTopicJudge)
