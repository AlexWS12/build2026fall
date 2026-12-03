"""The topic judge (F-21): which passages of a transcript are about a topic ("the weather").

    transcript segments + topic ──► judge ──► "yes" / "no" / "unsure" each ──► find_topic

Backends (``VIBE_BACKEND``, docs/ARCHITECTURE.md "Compute"):

- ``stub``: :class:`KeywordJudge`, no model and no network. A passage is about the topic when it
  has every content word of it, ignoring case, accents and a plural "s". It misses paraphrases
  ("it's pouring outside" isn't "the weather") and never says unsure.
- ``local`` / ``remote``: :class:`LlmTopicJudge`, a text model on any server that speaks the
  OpenAI chat API (Ollama by default), using only the standard library like the F-13 VLM judge.
  The model is ``VIBE_TOPIC_MODEL`` (default ``gemma4:e4b``, D-023's planner LLM) and the
  server ``VIBE_TOPIC_URL`` (default this machine's Ollama).
- In the app, the planner model chosen in Settings (D-031) when ``VIBE_TOPIC_MODEL`` isn't set:
  :class:`ProviderTopicJudge`, through the planner's provider (Claude, OpenAI, Gemini or a model
  on Ollama). A cloud model is used only in a project that allows cloud models.
  ``vibe.settings.topic_judge_for`` picks.

What it sends (D-017): the topic and transcript text, which are text and metadata, never audio
or frames. The default server is this machine. Pointing ``VIBE_TOPIC_URL`` at a hosted model
sends the transcript there, which is that person's opt-in (D-023 keeps hosted models opt-in);
a cloud planner model gets it only under the project's opt-in (D-031).

Fail safe: a server that can't answer, or a reply that isn't the JSON asked for, raises
``TopicJudgeError``, so the edit stops and says why. It never counts as "not about it".

Not tested here: any real model. How often one is right needs a script on labelled clips.
"""

import http.client
import json
import re
import unicodedata
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Sequence
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from vibe import config
from vibe.config import Backend
from vibe.toolbox.context import TopicJudge, TopicJudgeError, Verdict

if TYPE_CHECKING:
    from vibe.agent.providers import Provider

PROMPT_VERSION = 1
"""Bump when the prompt changes, so results from different prompts can be told apart."""

DEFAULT_TIMEOUT = 120.0
"""Seconds per request. The first one to a server may include loading the model."""

MAX_WORDS = 1200
"""Transcript words per request. Ollama's default context is a few thousand tokens, and it
drops what doesn't fit without saying so, so a long transcript goes in batches. shortcut: not
measured; a batch boundary can split a topic, which then needs both sides to say "about"."""

# --- stub: keywords -----------------------------------------------------------------------

_FILLER = frozenset(
    "a an the about of on in at to for with and or "
    "his her hers their theirs my mine your yours our ours its this that these those "
    "he she they it we i you him them me us some any what how why when where who "
    "stuff thing things".split()
)
"""Words that don't say what the topic is: "his new car" is looked for as "new" and "car".
Checked before the plural "s" is dropped, so "this" stays filler."""


def _plain(text: str) -> list[str]:
    """Lowercase words without accents or punctuation."""
    text = unicodedata.normalize("NFKD", text.casefold())
    return re.findall(r"\w+", "".join(c for c in text if not unicodedata.combining(c)))


def _singular(word: str) -> str:
    """Without a plural "s" ("dogs" finds "dog"). Crude, but the same on both sides."""
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


class KeywordJudge:
    """The ``stub`` judge: a passage is about the topic when it has every content word of it.
    Deterministic and offline, for tests and machines with no model."""

    def judge(self, passages: Sequence[str], topic: str) -> list[Verdict]:
        wanted = {_singular(w) for w in _plain(topic) if w not in _FILLER}
        if not wanted:
            raise TopicJudgeError(f"{topic!r} has no words to look for; say what the topic is")
        return ["yes" if wanted <= {_singular(w) for w in _plain(p)} else "no" for p in passages]


# --- local / remote: a text model -----------------------------------------------------------

_SYSTEM = "You sort the passages of a video's transcript by topic. You answer with JSON only."

_PROMPT = (
    'Topic: "{topic}"\n\n'
    "Below are numbered passages from one video's transcript, in the order they are said. "
    "List the numbers of the passages where the speaker is talking about the topic, even when "
    'they don\'t use its words (for the topic "the weather", "it\'s pouring outside" counts). '
    'Put a passage under "unsure" only if you really can\'t tell. Leave out every passage that '
    "is not about the topic.\n"
    'Answer with JSON only, like {{"about": [2, 3], "unsure": []}}.\n\n'
    "{passages}"
)


def prompt(passages: Sequence[str], topic: str) -> str:
    numbered = "\n".join(f"{i}. {' '.join(p.split())}" for i, p in enumerate(passages, 1))
    return _PROMPT.format(topic=topic, passages=numbered)


def parse_reply(text: str, count: int) -> list[Verdict]:
    """The model's JSON reply as one verdict per passage. A passage in both lists is
    ``unsure``; one in neither is ``no``. A reply that isn't that JSON, or names a passage that
    doesn't exist, raises ``TopicJudgeError``."""
    text = text.strip()
    if fenced := re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL):
        text = fenced.group(1)
    try:
        data = json.loads(text)
    except ValueError:
        raise TopicJudgeError(f"the topic model's reply isn't JSON: {text[:200]!r}") from None
    if not isinstance(data, dict):
        raise TopicJudgeError(f"the topic model's reply isn't a JSON object: {text[:200]!r}")
    about, unsure = _numbers(data, "about", count), _numbers(data, "unsure", count)
    return ["unsure" if i in unsure else "yes" if i in about else "no" for i in range(1, count + 1)]


def _numbers(data: dict, key: str, count: int) -> set[int]:
    value = data.get(key, [])
    if not isinstance(value, list) or not all(
        isinstance(n, int) and not isinstance(n, bool) for n in value
    ):
        raise TopicJudgeError(f"the topic model's {key!r} isn't a list of passage numbers")
    if missing := sorted(n for n in value if not 1 <= n <= count):
        raise TopicJudgeError(
            f"the topic model named passages {missing} under {key!r}, but there are only {count}"
        )
    return set(value)


def batches(passages: Sequence[str], max_words: int = MAX_WORDS) -> Iterator[list[str]]:
    """``passages`` in order, in groups of at most ``max_words`` words (at least one each)."""
    batch: list[str] = []
    words = 0
    for passage in passages:
        n = len(passage.split())
        if batch and words + n > max_words:
            yield batch
            batch, words = [], 0
        batch.append(passage)
        words += n
    if batch:
        yield batch


class LlmTopicJudge:
    """Asks a text model which passages are about the topic: one request per batch of
    passages (``batches``), so each passage is read next to its neighbours."""

    def __init__(
        self,
        model: str,
        url: str = "http://localhost:11434",
        timeout: float = DEFAULT_TIMEOUT,
        max_words: int = MAX_WORDS,
        max_tokens: int = 512,
    ) -> None:
        if not model:
            raise ValueError("a topic judge needs a model name")
        self.model, self.url, self.timeout = model, url, timeout
        self.max_words, self.max_tokens = max_words, max_tokens

    @property
    def endpoint(self) -> str:
        base = self.url.rstrip("/").removesuffix("/v1")
        return f"{base}/v1/chat/completions"

    def judge(self, passages: Sequence[str], topic: str) -> list[Verdict]:
        parts = urlsplit(self.url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise TopicJudgeError(f"VIBE_TOPIC_URL must be http(s)://host[:port], got {self.url!r}")
        verdicts: list[Verdict] = []
        for batch in batches(passages, self.max_words):
            verdicts += parse_reply(self._ask(self.request(batch, topic)), len(batch))
        return verdicts

    def request(self, passages: Sequence[str], topic: str) -> dict:
        """The chat request body for one batch."""
        return {
            "model": self.model,
            "temperature": 0,
            "max_tokens": self.max_tokens,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": _SYSTEM},
                {"role": "user", "content": prompt(passages, topic)},
            ],
        }

    def _ask(self, body: dict) -> str:
        """The model's reply text. A server that can't answer is an error, never a verdict."""
        req = urllib.request.Request(
            self.endpoint,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                payload = json.loads(response.read())
        except urllib.error.HTTPError as e:
            raise TopicJudgeError(
                f"the topic model server at {self.url} answered HTTP {e.code} for model "
                f"{self.model!r}: {_detail(e)}"
            ) from e
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise TopicJudgeError(
                f"can't get an answer from the topic model server at {self.url}: {e}. Is it "
                f"running, with {self.model!r} pulled? Or set VIBE_BACKEND=stub for keywords only"
            ) from e
        try:
            text = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise TopicJudgeError(f"unexpected reply from the topic model at {self.url}") from e
        return text if isinstance(text, str) else ""


REPLY_SCHEMA = {
    "type": "object",
    "properties": {
        "about": {"type": "array", "items": {"type": "integer"}},
        "unsure": {"type": "array", "items": {"type": "integer"}},
    },
    "required": ["about", "unsure"],
    "additionalProperties": False,
}
"""The reply :func:`parse_reply` reads, for providers that take a JSON Schema."""


class ProviderTopicJudge:
    """Asks the planner's provider (``vibe.agent.providers``) which passages are about the
    topic, with the same prompt, batches and reply as :class:`LlmTopicJudge`.

    ``make`` builds the provider. It's called on the first ``judge``, not before, so a request
    that never looks for a topic never needs the SDK or the key; it raises
    ``TopicJudgeError`` when the provider can't be built."""

    def __init__(
        self, make: "Callable[[], Provider]", label: str, max_words: int = MAX_WORDS
    ) -> None:
        self.make, self.label, self.max_words = make, label, max_words

    def judge(self, passages: Sequence[str], topic: str) -> list[Verdict]:
        from vibe.agent.planner import LlmError  # the agent imports the toolbox, not the reverse

        provider = self.make()
        verdicts: list[Verdict] = []
        for batch in batches(passages, self.max_words):
            try:
                reply = provider.complete(_SYSTEM, prompt(batch, topic), REPLY_SCHEMA)
            except LlmError as e:
                raise TopicJudgeError(f"the topic model {self.label} didn't answer: {e}") from e
            verdicts += parse_reply(reply.text, len(batch))
        return verdicts


def _detail(error: urllib.error.HTTPError) -> str:
    try:
        return error.read(300).decode(errors="replace").strip() or str(error.reason)
    except OSError:
        return str(error.reason)


def topic_judge(backend: Backend | None = None) -> TopicJudge:
    """The judge for ``backend`` (default ``VIBE_BACKEND``). Building one talks to no server."""
    backend = backend or config.model_backend()
    if backend == "stub":
        return KeywordJudge()
    return LlmTopicJudge(config.topic_model(), config.topic_url())
