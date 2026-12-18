# ssg-reaper-desk

[![tests](https://github.com/SSGREAPER/ssg-reaper-desk/actions/workflows/tests.yml/badge.svg)](https://github.com/SSGREAPER/ssg-reaper-desk/actions/workflows/tests.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**A multi-agent content desk built on Grok Bot for veteran creator [SSG REAPER](https://x.com/SSGREAPER_).**

SSG REAPER covers men's mental health, veteran mental health, news, gaming, streamers and drama across YouTube, TikTok, X and Instagram. This repo shows how the desk behind it works: eight single-purpose agents, a job flow with hard gates, and a learning loop that turns mistakes into tested rules. It contains the agent charters, the architecture and loop docs, and tested local workflow and media tools.

## The crew (v2)

| Agent | Job |
|---|---|
| **CEO** | Front door: task cards, routing, usage governor |
| **Scout** | Ranked slate with receipts: source link, facts file, outlier math |
| **Writer** | Every published word, mapped to fact ids |
| **Clip** | Renders cut from genuine, already-published footage |
| **Proof** | PASS or FAIL before anything ships |
| **Ship** | The only poster of originals; logs every live link |
| **Comms** | Replies as the owner, one question back per comment |
| **Coach** | Runs the learning loop and the Sunday scorecard |

Charters are in [`agents/`](agents). The desk is moving from a v1 crew of eleven agents to these eight; each old agent writes a hand-off note covering its open jobs and lessons before it is retired.

## How a job flows

`owner message → CEO card → Scout slate + facts → Writer / Clip → Proof → Ship (post gate) → Comms → Coach learns`

1. CEO turns a message into a card with a done-when line.
2. Scout finds the topic and records the exact source sentence for every claim.
3. Writer drafts only from that facts file; Clip cuts genuine footage.
4. Proof says PASS or FAIL. Makers never grade their own work.
5. Ship runs the post gate, posts, logs the link.
6. Comms talks to the audience at a capped, human pace.
7. Coach reads the corrections and improves the rules.

Diagram and details: [docs/architecture.md](docs/architecture.md).

## The learning loop

1. **Log** every correction as one tagged line.
2. **Rule:** the same fix 2-3 times becomes a one-line rule (or a skill).
3. **Test:** the rule runs on the agent's next **5 tasks** against its 10-task baseline.
4. **Rollback:** if the average drops, the rule is rolled back and never re-adopted with the same wording.
5. **Archive:** unused or failed rules are archived with a reason, never deleted.

Limits: 3 rule edits per agent per week, 20 active rules per agent, one change at a time. Full spec: [docs/learning-loop.md](docs/learning-loop.md).

## Current brand and editorial rules

See [AGENTS.md](AGENTS.md). No mandatory signoff or viewer catchphrase; four current distribution platforms.

## Safety gates

- **Post caps:** 3 X originals per day, 150+ minutes apart, never in the owner's own posting slots, media on every post, no retry before the log is checked for that exact text.
- **Proof gate:** nothing ships without a PASS from a different agent.
- **Facts gate:** no claim without a source sentence in the facts file.
- **No spend:** no purchases, paid trials or paid usage; the usage governor throttles instead.
- **Crisis line:** crisis comments get the line verbatim ("Dial 988, then press 1 · Text 838255 · veteranscrisisline.net") and a priority flag, never a debate.
- **Secrets stay out:** credentials and contact details live in a vault, never in files.

## Tools

Python 3.10+ tools with tests. Media tools require FFmpeg/ffprobe (captioning and motion graphics require libass/drawtext and usable fonts):

| Tool | What it does |
|---|---|
| [`scripts/post_gate.py`](scripts/post_gate.py) | Allow or block a post: daily cap, 150-minute spacing, reserved slots, exact-duplicate text |
| [`scripts/rule_tester.py`](scripts/rule_tester.py) | Keep, roll back, or keep testing a rule from baseline vs trial scores |
| [`scripts/usage_governor.py`](scripts/usage_governor.py) | Turn "% of usage used" into Normal / Lean / Pause / Hold |
| [`scripts/clip_scout.py`](scripts/clip_scout.py) | Visual scene candidates with explicit review and hash-bound selections |
| [`scripts/production_tools.py`](scripts/production_tools.py) | Offline local Whisper transcription, timed transcript import, keyword and local embedding-based semantic highlight ranking, explicit semantic candidate selection into source-hash-bound clip manifests, caption burn-in, audio-onset cut plans, original motion title cards |
| [`scripts/desk_runner.py`](scripts/desk_runner.py) | Actual render-to-Proof workflow and authorized offline export |
| [`scripts/desk_api.py`](scripts/desk_api.py) | Authenticated loopback API with role-scoped bearer tokens and restricted workflow actions |

```bash
python -m unittest discover -s tests -v

python scripts/post_gate.py --log posts.jsonl --text "hello" --now 2026-12-06T21:00:00-08:00
python scripts/rule_tester.py --history 2,2,1,2,2,1,2,2,2,1 --trial 2,2,1,2,2
python scripts/usage_governor.py --used 72 --days-to-reset 3
```

## Results

Real, verified numbers only. Nothing here is projected or estimated.

- **424 followers on X** (@SSGREAPER_), checked by the desk's follower tracker on 2026-12-06.
- Automated tests cover the desk tools, persistent workflow, local clip scouting and actual media rendering.

More numbers will be added only after they are checked against the platform.

## Repo layout

```
agents/      charters for the eight agents
docs/        architecture.md, learning-loop.md
scripts/     post gate, rule tester, usage governor, job controller, media worker, clip scout
tests/       unit tests (python -m unittest)
.github/     CI workflow
```

## License

[MIT](LICENSE). This repo describes how the desk works; it contains no accounts, credentials, footage, or private files.

## Local production infrastructure

The persistent [job controller](scripts/job_controller.py) and [FFmpeg media worker](scripts/media_worker.py) provide review-gated job handoffs and actual explicit-range media renders. The [clip scout](scripts/clip_scout.py) scans local footage for review candidates and builds an explicit, source-hash-bound render manifest. See [production setup and limits](docs/production-controller.md). No automatic platform send is implemented. The [authenticated local API](scripts/desk_api.py) provides role-bound control access on loopback only; token digests and databases stay outside the repository. It does not connect external agents or publish.
