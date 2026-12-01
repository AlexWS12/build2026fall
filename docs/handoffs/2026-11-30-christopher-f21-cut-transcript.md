---
author: christopher
date: 2026-11-30
branch: chris/f21-cut-transcript
features: [F-21]
base: v0.6.0 @ c1ef2cd
head: d6eee1a
status: ready for review
---

# F-21: "cut / mute where she talks about X" finds every stretch about a topic and edits them all

> **Shared files changed** (`HANDOFF.md`, "Shared files"), so post a heads-up in the team chat before merging:
> - `toolbox/registry.py` and `tools.py`: a new query tool `find_topic`; `cut_range` and `mute` gain `per_range`;
> - `toolbox/spec.py`: a new `Returns` kind `time_ranges` and a new `ToolSpec.per_range` field;
> - `config.py`: `VIBE_TOPIC_MODEL` (default `gemma4:e4b`) and `VIBE_TOPIC_URL` (default `http://localhost:11434`).
>
> The contract is unchanged (no `schema_version` bump): each range is an ordinary `cut` or `mute` op. The API routes and `openapi.json` are unchanged; a step report's `time_range` can now be a list.
>
> **Open branch that touches the same code:** `eduardo/f05-gemma-planner` (not merged). It combines cleanly with this one, but its `_tool_line` in `agent/llm.py` should say that a `per_range` argument also takes a step returning `time_ranges` (see "Next steps").

The word-level half of F-21 ("cut / mute where he says X", `find_speech`) is Paul's, merged with F-31 in #26 (`docs/handoffs/archive/v0.4.0/2026-11-05-paul-f31-transcribe.md`). This entry is the topic half.

## What changed
- **`find_topic` (`toolbox/tools.py`, `registry.py`).** Args: `topic` (the user's words), optional `which` (1 = the first time, 2 = the second, -1 = the last) and optional `time_range` (only look there; stretches are clipped to it). Returns `time_ranges`, in source time.
  - A `TopicJudge` gives each transcript segment `yes` / `no` / `unsure`. Segments in a row that are `yes` make one stretch, from the first one's start to the last one's end.
  - Every stretch is returned unless `which` picks one.
  - Refused with a `ToolError` (nothing written): no transcript, no judge, nothing about the topic, `which` out of range (the message lists the stretches), or any `unsure` segment. An unsure segment isn't cut: the message lists it with the sure stretches, and the user says which times to edit.
- **Several ranges in one step (`ToolSpec.per_range`, `agent/execute.py`, `agent/validate.py`).** `cut_range` and `mute` list `time_range` in `per_range`, so it may take a `$ref` to a step that returns `time_ranges`.
  - The executor runs the tool once per range, in order, as one step of the same request, all or nothing. The step report's `time_range` is the list (in on-screen time, like other reports) and its result has every op id.
  - Validation refuses `time_ranges` anywhere else, e.g. `keep_range` (it keeps one range only).
- **Topic judges (`modules/topics.py`, new).** Nothing on the per-frame path, and no new dependency.
  - `stub`: `KeywordJudge`. A segment is about the topic when it has every content word of it, ignoring case, accents, a plural "s" and filler ("his new car" looks for "new" and "car"). It misses paraphrases and never says unsure.
  - `local` / `remote`: `LlmTopicJudge`, a text model through the OpenAI chat API using only the standard library, like the F-13 VLM judge. Defaults to `gemma4:e4b` (D-023's model) on this machine's Ollama. It asks for JSON (`{"about": [...], "unsure": [...]}`) in batches of about 1,200 words. A server that can't answer, or a reply that isn't that JSON, is an error, never "not about it".
  - It sends transcript text only, never media (D-017). Pointing `VIBE_TOPIC_URL` at a hosted model is that person's opt-in.
- **Templates (`agent/templates.py`).** "cut / mute (the part) where she talks about X", "… where they discuss X", "the parts about X" and "the first / second / last time he talks about X" plan `find_topic` then `cut_range` or `mute`.
  - A time after the topic is where to look: "… about the weather in the first half" adds a `resolve_time` step, and "after 1:00" a literal range.
  - Asked about, not planned: a pronoun topic ("about it", "about that"), and an unquoted topic with a time word left in it ("his first car"). Quoting skips that check: "'his first car' after 1:00".
  - "where he says X" still goes to `find_speech`.
- **Replies (`agent/describe.py`).** "Cut the 2 parts about the weather (0:04–0:09 and 0:12.5–0:20)." / "Muted the part about the weather (0:04–0:09)."
- **Wiring.** `execute_request` passes `topic_judge()` for `VIBE_BACKEND`; building it contacts no server. The toolbox CLI runs `find_topic` with `--transcript`.
- **Docs.** The `find_topic` and `per_range` bullets in `ARCHITECTURE.md` ("Toolbox"), the topic judge under "Running models" in `README.md`, and the F-21 roadmap row.

## How to check it
- Tests (2026-11-30, on `d6eee1a`, rebased on `c1ef2cd`): backend **2488 passed, 5 skipped**, frontend **13 files, 218 passed** (run from a `C:\` path, see "Gotchas"). `npm run lint` and `uv run --directory backend python -m vibe.api --check` are clean.
- F-21's own tests: `uv run --directory backend pytest tests/toolbox/test_find_topic.py tests/modules/test_topics.py tests/agent/test_topic_templates.py tests/agent/test_execute_topics.py -q`. `tests/test_api_projects.py -k topic` runs the HTTP path: a cached transcript, "cut where she talks about the weather", the cut preview accepted, two cuts in the timeline.
- In the app (`stub`, the default): the video needs a cached transcript (`data/cache/<sha256>/transcript/`). Then type "cut where she talks about <a word that's said>". Only the word is matched on `stub`.
- With a model: `ollama pull gemma4:e4b`, set `VIBE_BACKEND=local`, then ask the same. Not run with Gemma yet (see "Next steps").
- Integration: `main` (at `3527f8a`, before this rebase) + `eduardo/f05-gemma-planner` + this change, combined in a scratch worktree: the affected tests passed (1087, including his `test_llm.py`). Not repeated on `c1ef2cd`.

## Decisions made
- **Every stretch unless the request picks one** (Chris): "cut where she talks about X" cuts all of them; "the first / last time", or a time after the topic, narrows it.
- **The judge (Chris): a text model with a keyword stub**, not sentence embeddings (a new PyTorch dependency) or waiting for the planner LLM to pick ranges itself. The model defaults to D-023's Gemma 4 E4B.
- **Unsure is asked, not cut.** A cut isn't a privacy edit, so the fail-closed rule doesn't apply; "other edits ask or preview" does.
- **Several ranges are a toolbox feature, not a contract change** (`per_range` and `time_ranges`). Edit tools keep their arguments, so hand edits and the UI are unaffected. This could be a decisions-log row if the team wants one; none was added.
- `VIBE_TOPIC_*` are separate from Eduardo's `VIBE_PLANNER_*`, with the same defaults, so neither branch depends on the other.

## Next steps
- **Check it with Gemma 4 E4B.** Only a smoke test has been run: one hand-written transcript through `LlmTopicJudge` with `qwen2.5:3b-instruct` on this laptop's Ollama (no NVIDIA GPU) found both topics, paraphrases included. That isn't a quality number; one needs a script on labelled transcripts (in the style of R-1b), with the hardware stated.
- **After `eduardo/f05-gemma-planner` merges:** in `llm.py`'s `_tool_line`, add "or time_ranges" for arguments in `spec.per_range`. Today it tells the LLM that `cut_range` / `mute` take a step "returning time_range" only, so it may not chain `find_topic` → `cut_range`. Consider sharing `VIBE_PLANNER_*` and `VIBE_TOPIC_*`.
- Not done: caching verdicts (each request asks the model again), "mentions X" phrasing, a `VIBE_TOPIC_BACKEND` override (like `VIBE_TRANSCRIBE_BACKEND`), and an API key for hosted models.

## Gotchas
- Times in `find_topic`'s error messages are source seconds, as in `find_speech`'s, even after earlier cuts. The executed edits and replies use on-screen time.
- Ollama's default context is a few thousand tokens and it drops the overflow without saying so, hence the 1,200-word batches (not measured). A topic split across a batch boundary needs both sides to say "about".
- On `stub`, "the weather" doesn't find "it's pouring outside". That's expected, not a bug.
- **Vitest on Windows:** from VS Code's terminal (a `c:\` lowercase drive letter) every frontend test file fails with "Vitest failed to find the current suite". Run `npm test` from a `C:\` path. It's not related to this branch.
