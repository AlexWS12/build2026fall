"""F-21: the topic judges. The keyword stub, and the model judge against a fake local server:
no model, no GPU, no network beyond 127.0.0.1."""

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from vibe.modules.topics import (
    KeywordJudge,
    LlmTopicJudge,
    batches,
    parse_reply,
    prompt,
    topic_judge,
)
from vibe.toolbox import TopicJudgeError

# --- the keyword stub ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("passage", "verdict"),
    [
        ("I hate this weather.", "yes"),
        ("WEATHER report!", "yes"),
        ("The weathers lately", "yes"),  # a plural "s" is dropped on both sides
        ("It's raining again.", "no"),  # a paraphrase needs a model
        ("weatherman", "no"),  # whole words only
    ],
)
def test_the_stub_needs_the_topics_word(passage: str, verdict: str) -> None:
    assert KeywordJudge().judge([passage], "the weather") == [verdict]


def test_the_stub_needs_every_content_word_and_ignores_accents_and_filler() -> None:
    passages = ["Mi café favorito cerró.", "My new car is red.", "The car is old.", "New phone."]

    assert KeywordJudge().judge(passages, "cafe") == ["yes", "no", "no", "no"]
    assert KeywordJudge().judge(passages, "his new car") == ["no", "yes", "no", "no"]


@pytest.mark.parametrize("topic", ["it", "the things about that", "   "])
def test_the_stub_refuses_a_topic_with_no_words(topic: str) -> None:
    with pytest.raises(TopicJudgeError, match="no words to look for"):
        KeywordJudge().judge(["anything"], topic)


# --- what the model is asked and how its reply is read ------------------------------------


def test_the_prompt_numbers_each_passage_on_one_line_after_the_topic() -> None:
    text = prompt(["Hi there.", "It's  raining\noutside."], "the weather")

    assert text.startswith('Topic: "the weather"')
    assert text.endswith("1. Hi there.\n2. It's raining outside.")
    assert '{"about": [2, 3], "unsure": []}' in text


@pytest.mark.parametrize(
    ("reply", "verdicts"),
    [
        ('{"about": [2, 3], "unsure": []}', ["no", "yes", "yes"]),
        ('{"about": [1], "unsure": [1, 3]}', ["unsure", "no", "unsure"]),  # both lists: unsure
        ('```json\n{"about": [3]}\n```', ["no", "no", "yes"]),  # a fenced reply, no "unsure"
        ("{}", ["no", "no", "no"]),
    ],
)
def test_the_reply_becomes_one_verdict_per_passage(reply: str, verdicts: list[str]) -> None:
    assert parse_reply(reply, 3) == verdicts


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        ("passages 2 and 3", "isn't JSON"),
        ("[2, 3]", "isn't a JSON object"),
        ('{"about": "2, 3"}', "isn't a list of passage numbers"),
        ('{"about": [true]}', "isn't a list of passage numbers"),
        ('{"about": [0, 4]}', r"passages \[0, 4\] under 'about', but there are only 3"),
    ],
)
def test_a_reply_it_cant_read_is_an_error_never_a_no(reply: str, error: str) -> None:
    with pytest.raises(TopicJudgeError, match=error):
        parse_reply(reply, 3)


def test_batches_keep_the_order_and_stay_under_the_word_limit() -> None:
    passages = ["one two", "three four five", "six", "seven eight nine ten eleven twelve"]

    assert list(batches(passages, max_words=5)) == [
        ["one two", "three four five"],
        ["six"],
        ["seven eight nine ten eleven twelve"],  # longer than the limit: alone, never dropped
    ]


# --- the model judge, against a fake server -----------------------------------------------


@pytest.fixture
def server():
    """Answers each chat request with the next of ``state.replies``, and records the requests."""
    state = SimpleNamespace(requests=[], replies=[], status=200, raw=None, url="")

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers["Content-Length"])
            state.requests.append({"path": self.path, "body": json.loads(self.rfile.read(length))})
            if state.raw is not None:
                body = state.raw
            else:
                reply = state.replies[len(state.requests) - 1]
                body = json.dumps({"choices": [{"message": {"content": reply}}]}).encode()
            self.send_response(state.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    state.url = f"http://127.0.0.1:{httpd.server_address[1]}"
    yield state
    httpd.shutdown()
    httpd.server_close()


def test_one_request_asks_for_json_about_every_passage(server) -> None:
    server.replies = ['{"about": [2], "unsure": []}']

    verdicts = LlmTopicJudge("test-model", server.url).judge(["Hi.", "Rain again."], "weather")

    assert verdicts == ["no", "yes"]
    [request] = server.requests
    assert request["path"] == "/v1/chat/completions"
    body = request["body"]
    assert body["model"] == "test-model" and body["temperature"] == 0
    assert body["response_format"] == {"type": "json_object"}
    assert body["messages"][-1]["content"] == prompt(["Hi.", "Rain again."], "weather")


def test_a_long_transcript_is_asked_in_batches_numbered_from_one(server) -> None:
    server.replies = ['{"about": [2]}', '{"about": [1]}']
    judge = LlmTopicJudge("m", server.url, max_words=3)

    verdicts = judge.judge(["a b", "c", "d e f"], "x")

    assert verdicts == ["no", "yes", "yes"]
    assert [r["body"]["messages"][-1]["content"].splitlines()[-1] for r in server.requests] == [
        "2. c",
        "1. d e f",
    ]


def test_a_url_that_already_ends_in_v1_still_works(server) -> None:
    server.replies = ["{}"]
    LlmTopicJudge("m", server.url + "/v1/").judge(["a"], "x")
    assert server.requests[0]["path"] == "/v1/chat/completions"


def test_an_http_error_is_an_error_naming_the_model(server) -> None:
    server.status, server.raw = 404, b"model 'gemma4:e4b' not found, try pulling it first"

    with pytest.raises(TopicJudgeError, match=r"HTTP 404 for model 'gemma4:e4b'.*not found"):
        LlmTopicJudge("gemma4:e4b", server.url).judge(["a"], "x")


@pytest.mark.parametrize("raw", [b"not json", b"{}", b'{"choices": []}'])
def test_a_reply_that_isnt_a_chat_answer_is_an_error(server, raw: bytes) -> None:
    server.raw = raw
    with pytest.raises(TopicJudgeError):
        LlmTopicJudge("m", server.url).judge(["a"], "x")


def test_a_server_that_is_down_is_an_error_saying_what_to_do() -> None:
    with socket.socket() as s:  # a port nobody listens on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    with pytest.raises(TopicJudgeError, match="can't get an answer.*VIBE_BACKEND=stub"):
        LlmTopicJudge("m", f"http://127.0.0.1:{port}", timeout=5).judge(["a"], "x")


@pytest.mark.parametrize("url", ["localhost:11434", "ftp://host", "http://"])
def test_a_url_that_isnt_http_is_refused_when_asked_not_when_built(url: str) -> None:
    judge = LlmTopicJudge("m", url)  # building it talks to nothing, so other requests still work
    with pytest.raises(TopicJudgeError, match="VIBE_TOPIC_URL"):
        judge.judge(["a"], "x")


# --- which judge each backend gets --------------------------------------------------------


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in ("VIBE_BACKEND", "VIBE_TOPIC_MODEL", "VIBE_TOPIC_URL"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_stub_gets_the_keyword_judge_by_default(clean_env) -> None:
    assert isinstance(topic_judge(), KeywordJudge)


@pytest.mark.parametrize("backend", ["local", "remote"])
def test_local_and_remote_get_gemma_on_this_machines_ollama_by_default(
    clean_env, backend: str
) -> None:
    judge = topic_judge(backend)  # type: ignore[arg-type]

    assert isinstance(judge, LlmTopicJudge)
    assert (judge.model, judge.url) == ("gemma4:e4b", "http://localhost:11434")


def test_the_model_and_server_come_from_the_environment(clean_env) -> None:
    clean_env.setenv("VIBE_BACKEND", "local")
    clean_env.setenv("VIBE_TOPIC_MODEL", "qwen3:4b")
    clean_env.setenv("VIBE_TOPIC_URL", "http://gpu-box:11434")

    judge = topic_judge()

    assert isinstance(judge, LlmTopicJudge)
    assert (judge.model, judge.url) == ("qwen3:4b", "http://gpu-box:11434")


# --- the planner's provider (D-031) -------------------------------------------------------


class TopicProvider:
    """Answers with ``replies`` in turn and records what it was asked."""

    name, model, settings = "fake:topics", "topics", {}

    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.asked: list[tuple[str, str, object]] = []

    def complete(self, system: str, user: str, schema: object):  # noqa: ANN201
        from vibe.agent.providers import Reply, Usage

        self.asked.append((system, user, schema))
        return Reply(self.replies.pop(0), Usage(), 0.1, "end_turn")


def test_a_provider_judge_uses_the_same_prompt_and_reply() -> None:
    from vibe.modules.topics import REPLY_SCHEMA, ProviderTopicJudge

    provider = TopicProvider('{"about": [2], "unsure": [3]}')
    judge = ProviderTopicJudge(lambda: provider, "Fake")

    passages = ["Hi there.", "Hundreds of emails!", "And stuff."]
    assert judge.judge(passages, "the emails") == ["no", "yes", "unsure"]
    ((system, user, schema),) = provider.asked
    assert user == prompt(passages, "the emails")
    assert schema == REPLY_SCHEMA and "JSON" in system


def test_a_provider_judge_batches_long_transcripts() -> None:
    from vibe.modules.topics import ProviderTopicJudge

    provider = TopicProvider('{"about": [1], "unsure": []}', '{"about": [], "unsure": []}')
    judge = ProviderTopicJudge(lambda: provider, "Fake", max_words=3)

    assert judge.judge(["one two three", "four five"], "x") == ["yes", "no"]
    assert len(provider.asked) == 2


def test_a_provider_that_fails_or_answers_nonsense_is_an_error_not_a_no() -> None:
    from vibe.agent.planner import LlmError
    from vibe.modules.topics import ProviderTopicJudge

    class Down(TopicProvider):
        def complete(self, system: str, user: str, schema: object):  # noqa: ANN201
            raise LlmError("anthropic:claude: 529 overloaded")

    with pytest.raises(TopicJudgeError, match="Fake didn't answer.*overloaded"):
        ProviderTopicJudge(lambda: Down(), "Fake").judge(["a"], "x")
    with pytest.raises(TopicJudgeError, match="isn't JSON"):
        ProviderTopicJudge(lambda: TopicProvider("sure!"), "Fake").judge(["a"], "x")


def test_a_provider_judge_builds_its_provider_only_when_asked() -> None:
    from vibe.modules.topics import ProviderTopicJudge

    def no_sdk() -> TopicProvider:
        raise TopicJudgeError("needs the llm extra")

    judge = ProviderTopicJudge(no_sdk, "Fake")  # a request that never looks for a topic is fine
    with pytest.raises(TopicJudgeError, match="llm extra"):
        judge.judge(["a"], "x")
