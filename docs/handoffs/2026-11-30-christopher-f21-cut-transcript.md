---
author: christopher
date: 2026-11-30
branch: chris/f21-cut-transcript
features: [F-21]
base: v0.6.0 @ d30bf31
head: eb6bdfd
status: ready for review
---

# F-21: "cut / mute where she talks about X" finds every stretch about a topic and edits them all

> **Updated 2026-12-01:** rebased on F-22 (#88, #90). The first version cut several ranges with a `ToolSpec.per_range` fan-out on `cut_range` / `mute`; it now uses D-030's list tools instead (`cut_ranges`, and a new `mute_ranges`). `per_range` is gone.
>
> **Shared files changed** (`HANDOFF.md`, "Shared files"), so post a heads-up in the team chat before merging:
> - `toolbox/registry.py` and `tools.py`: two new tools, `find_topic` (query) and `mute_ranges` (edit); `cut_ranges`' description now mentions `find_topic`;
> - `config.py`: `VIBE_TOPIC_MODEL` (default `gemma4:e4b`) and `VIBE_TOPIC_URL` (default `http://localhost:11434`).
>
> `toolbox/spec.py` is unchanged: `time_ranges` is the `Returns` kind D-030 added. The contract is unchanged (no `schema_version` bump): each range is an ordinary `cut` or `mute` op. The API routes and `openapi.json` are unchanged.
>
> **Open branch that touches the same code:** `eduardo/f05-gemma-planner` (not merged). It combines cleanly with this one and needs no change: its prompt already says `cut_ranges` / `mute_ranges` take a step returning `time_ranges`.

The word-level half of F-21 ("cut / mute where he says X", `find_speech`) is Paul's, merged with F-31 in #26 (`docs/handoffs/archive/v0.4.0/2026-11-05-paul-f31-transcribe.md`). This entry is the topic half. It follows the find-then-edit shape of Paul's F-22 (`docs/handoffs/2026-12-01-paulallain-f22-cut-by-content.md`, D-030).

## What changed
- **`find_topic` (`toolbox/tools.py`, `registry.py`).** Args: `topic` (the user's words), optional `which` (1 = the first time, 2 = the second, -1 = the last) and optional `time_range` (only look there; stretches are clipped to it). Returns `time_ranges`, in source time.
  - A `TopicJudge` gives each transcript segment `yes` / `no` / `unsure`. Segments in a row that are `yes` make one stretch, from the first one's start to the last one's end.
  - Every stretch is returned unless `which` picks one.
  - Speech already cut isn't judged, and a stretch that runs across a cut is the pieces either side of it, as `find_on_screen` does since #90. A short segment no cut touches is kept ("Yes." is speech too); only a sliver under 0.25 s that a cut leaves is dropped.
  - Refused with a `ToolError` (nothing written): no transcript, no judge, everything said already cut, nothing about the topic, `which` out of range (the message lists the stretches), or any `unsure` segment. An unsure segment isn't cut: the message lists it with the sure stretches, and the user says which times to edit.
- **`mute_ranges` (`toolbox/tools.py`, `registry.py`).** `cut_ranges`' twin for sound: `time_ranges` plus an optional `speaker`, one `mute` op per range in one request, so undo takes them all back. Like `mute`, it isn't heavy, so it applies at once (no F-44 preview). Cuts use F-22's `cut_ranges` as it is, preview and whole-video check included.
- **Topic judges (`modules/topics.py`, new).** Nothing on the per-frame path, and no new dependency.
  - `stub`: `KeywordJudge`. A segment is about the topic when it has every content word of it, ignoring case, accents, a plural "s" and filler ("his new car" looks for "new" and "car"). It misses paraphrases and never says unsure.
  - `local` / `remote`: `LlmTopicJudge`, a text model through the OpenAI chat API using only the standard library, like the F-13 VLM judge. Defaults to `gemma4:e4b` (D-023's model) on this machine's Ollama. It asks for JSON (`{"about": [...], "unsure": [...]}`) in batches of about 1,200 words. A server that can't answer, or a reply that isn't that JSON, is an error, never "not about it".
  - It sends transcript text only, never media (D-017). Pointing `VIBE_TOPIC_URL` at a hosted model is that person's opt-in.
- **Templates (`agent/templates.py`).** "cut / mute (the part) where she talks about X", "… where they discuss X", "the parts about X" and "the first / second / last time he talks about X" plan `find_topic` then `cut_ranges` or `mute_ranges`.
  - A time after the topic is where to look: "… about the weather in the first half" adds a `resolve_time` step, and "after 1:00" a literal range.
  - Asked about, not planned: a pronoun topic ("about it", "about that"), and an unquoted topic with a time word left in it ("his first car"). Quoting skips that check: "'his first car' after 1:00".
  - "where he says X" still goes to `find_speech`, and F-22's "every part with the dog" is tried before topics, so its phrasing is unchanged.
- **Replies (`agent/describe.py`).** F-22's sentence for several ranges now covers topics and mutes: "Cut 2 parts about the weather (0:04–0:09, 0:12.5–0:20)." / "Muted the part about the weather (0:04–0:09)." / "Muted speaker S1 in 2 parts about …".
- **Executor (`agent/execute.py`).** Passes `topic_judge()` for `VIBE_BACKEND` to `find_topic`; building it contacts no server. Fix after the rebase: the "this video's analysis can't be used" message now replaces only the errors of steps that read the tracks (`track_ids` finders and `find_on_screen`). Since #88 it replaced any failed step returning `time_ranges`, which would have hidden a `find_topic` error ("no transcript yet") behind an analysis message.
- **CLI.** The toolbox CLI runs `find_topic` with `--transcript`, and has a `mute_ranges` example.
- **Docs.** The `find_topic` + `mute_ranges` bullet in `ARCHITECTURE.md` ("Toolbox"), the topic judge under "Running models" in `README.md`, and the F-21 roadmap row.

## How to check it
- Tests (2026-12-01, on `eb6bdfd`, rebased on `d30bf31`): backend **2816 passed, 5 skipped** (`uv run pytest`), frontend **13 files, 218 passed** (run from a `C:\` path, see "Gotchas"). `npm run lint` and `uv run --directory backend python -m vibe.api --check` are clean.
- F-21's own tests: `uv run --directory backend pytest tests/toolbox/test_find_topic.py tests/modules/test_topics.py tests/agent/test_topic_templates.py tests/agent/test_execute_topics.py -q`. `tests/test_api_projects.py -k topic` runs the HTTP path: a cached transcript, "cut where she talks about the weather", the cut preview accepted, two cuts in the timeline.
- In the app (`stub`, the default): the video needs a cached transcript (`data/cache/<sha256>/transcript/`). Then type "cut where she talks about <a word that's said>". Only the word is matched on `stub`.
- With a model: `ollama pull gemma4:e4b`, set `VIBE_BACKEND=local`, then ask the same. Not run with Gemma yet (see "Next steps").
- Integration: this branch + `eduardo/f05-gemma-planner`, merged in a scratch worktree on `d30bf31`: `tests/agent`, `tests/toolbox`, `tests/modules/test_topics.py` and `tests/test_api_projects.py` gave 1408 passed, 2 skipped (his `test_llm.py` included). His `_tool_line` prints `cut_ranges(time_ranges …) … may be {"$ref": <step>} for a step returning time_ranges`.

## Decisions made
- **Every stretch unless the request picks one** (Chris): "cut where she talks about X" cuts all of them; "the first / last time", or a time after the topic, narrows it.
- **The judge (Chris): a text model with a keyword stub**, not sentence embeddings (a new PyTorch dependency) or waiting for the planner LLM to pick ranges itself. The model defaults to D-023's Gemma 4 E4B.
- **Unsure is asked, not cut.** A cut isn't a privacy edit, so the fail-closed rule doesn't apply; "other edits ask or preview" does.
- **List tools, not a per-range fan-out** (Chris, 2026-12-01, after F-22 merged): D-030's shape everywhere, so there's one way to edit several ranges. A list tool writes all its ops in one call, so it's all or nothing for every caller (the CLI and hand edits too, not only the executor), checks the ranges together (the whole-video refusal), and its arguments are what runs. The cost is a tool per edit that needs lists; `mute_ranges` is the second. If many edits need lists later, a fan-out inside the toolbox (not the executor) would be worth a decisions-log row. No row was added for this one: it extends D-030.
- `VIBE_TOPIC_*` are separate from Eduardo's `VIBE_PLANNER_*`, with the same defaults, so neither branch depends on the other.

## Next steps
- **Check it with Gemma 4 E4B.** Only a smoke test has been run: one hand-written transcript through `LlmTopicJudge` with `qwen2.5:3b-instruct` on this laptop's Ollama (no NVIDIA GPU) found both topics, paraphrases included. That isn't a quality number; one needs a script on labelled transcripts (in the style of R-1b), with the hardware stated.
- After `eduardo/f05-gemma-planner` merges, consider sharing `VIBE_PLANNER_*` and `VIBE_TOPIC_*`.
- Not done: caching verdicts (each request asks the model again), "mentions X" phrasing, a `VIBE_TOPIC_BACKEND` override (like `VIBE_TRANSCRIBE_BACKEND`), an API key for hosted models, and "mute where the dog is" (`find_on_screen` → `mute_ranges` passes validation, not run; no template yet).

## Gotchas
- Times in `find_topic`'s error messages are source seconds, as in `find_speech`'s, even after earlier cuts. The executed edits and replies use on-screen time.
- Ollama's default context is a few thousand tokens and it drops the overflow without saying so, hence the 1,200-word batches (not measured). A topic split across a batch boundary needs both sides to say "about".
- On `stub`, "the weather" doesn't find "it's pouring outside". That's expected, not a bug.
- **Vitest on Windows:** from VS Code's terminal (a `c:\` lowercase drive letter) every frontend test file fails with "Vitest failed to find the current suite". Run `npm test` from a `C:\` path. It's not related to this branch.
