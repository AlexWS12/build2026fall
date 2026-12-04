---
author: alex
date: 2026-12-04
branch: alex/demo-day-wrap-up
features: [demo]
base: untagged @ bca2a3c
head: see the branch's last commit
status: done
---

# Demo day wrap-up: what's on main, what to run, what's left

## Where things are
- **`main` = `bca2a3c`.** Backend and frontend CI green on every merge today.
- **`demo-stable` = `993726a`:** the commit the [fifth dry run](2026-12-04-alex-demo-dry-run-5.md) walked end to end with no blockers. If anything on `main` misbehaves on the day, `git checkout demo-stable`. Everything merged after it (#122–#126) is small: labels, a connect timeout, an optional port setting, docs.
- **Runbook:** [dry run 5](2026-12-04-alex-demo-dry-run-5.md), section (a): what to type, in order, and what's safe.
- **Port 8000 taken?** `$env:VIBE_API_PORT = "8013"; npm run dev` (#126). The backend and the UI's proxy both follow.

## Merged on Dec 3–4
| PR | What |
|---|---|
| #105–#107 | eduardo: chat history to the planner LLM, topic judge follows Settings (D-031), vision thresholds in Settings |
| #108 | F-32 diarization + "mute speaker 2" (jonathan's branch, finished) |
| #109 | F-42 change a mask's effect, correct its box (Move box) |
| #110 | F-55 change live rules mid-stream from chat (`vibe.live --watch`, `vibe.live say`) |
| #111 | F-23 cut the silences / dead air |
| #112, #113 | `mute_ranges` checks the speaker; settings test on Windows |
| #114 | Export with burned-in captions (optional) |
| #115, #119, #124 | Dry runs 4, 3 and 5 (docs) |
| #116 | F-65 phase 2: generated looks, a preview only, off by default (`VIBE_CODEGEN`) |
| #117 | Dry run 4's bad bugs: captions after a speaker mute, silences beside a cut |
| #118 | Dry run 3 privacy bug (a Target box lost at once blurred the whole frame), and dry run 4's cosmetic bugs |
| #120, #121 | Dry run 3's leftovers: identity reply, Ollama-down reason, sub-frame cuts; CC drawn above masks, photo preview, hash switches project, labels, on-screen times |
| #122, #125 | Timeline summary tenths; dry run 5's cosmetic bugs |
| #123 | Roadmap status for alex's rows |
| #126 | `VIBE_API_PORT` |

## Known, on purpose or small
- "pixelate everyone from 5 to 10 seconds" asks seconds or minutes (the 5 has no unit). Say "from 0:05 to 0:10".
- With the Local planner and Ollama down, the reply takes about 2 s (Windows tries localhost twice), timed once on this machine.
- The video is small at 1366×768 with the Target bar open. Present at 1920×1080.
- A one-sided trim still reads "Hand edit: cut" in the history (telling it apart needs a contract change).
- F-65 looks are preview-only: Accept, undo and export need an op kind for looks, which is a contract change.

## Not done (needs the team or the lead)
- **Release v0.7.0** (`/b-release`): run by the sprint lead.
- **Open PR #86** (luis, Settings page): changes requested, no reply.
- **Roadmap rows** owned by others are merged but still say "in review" (F-21, F-22, F-32, F-51–F-54, F-62, F-66). Their owners update them, or the release does.
- **Not tested anywhere today:** real models (`local` / `remote`), the GPU, a webcam, OBS / `--sink vcam`, Firefox and Safari, a projector.

## Gotchas
- Stub mode needs the analysis cache filled before opening the project, with the same `VIBE_DATA_DIR` (forward slashes) for the CLI and the server (dry run 5, "Before the day").
- Never put API keys in files you commit: they go in `.env` (gitignored). If a key was pasted anywhere public, rotate it.
