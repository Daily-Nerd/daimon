<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="website/static/img/daimon-symbol-white.svg">
    <img src="website/static/img/daimon-symbol-ink.svg" alt="daimon mark: a round disc with a single spiral line cut through its middle" width="160"/>
  </picture>
</p>

<h1 align="center">Daimon</h1>

<p align="center">
  <a href="https://pypi.org/project/daimon-briefing/"><img src="https://img.shields.io/pypi/v/daimon-briefing?style=flat-square" alt="PyPI version"></a>
  <a href="https://github.com/Daily-Nerd/daimon/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/Daily-Nerd/daimon/ci.yml?style=flat-square" alt="CI status"></a>
  <a href="https://codecov.io/gh/Daily-Nerd/daimon"><img src="https://codecov.io/gh/Daily-Nerd/daimon/graph/badge.svg?token=gYJmnMwAue" alt="codecov"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/Daily-Nerd/daimon?style=flat-square" alt="License: Apache-2.0"></a>
</p>

> Daimon gives your coding agent a memory of its past sessions. When a session ends, it saves what was decided and what is still open. When the next session starts, your agent gets that back as a short briefing.

**What you do:** install it once. On Claude Code the plugin registers the hooks itself. On Codex and Kimi Code you run `daimon hooks install codex` or `daimon hooks install kimi` once. After that the hooks do the rest, so in normal use there are no commands to run. Saving a session uses your `claude` CLI or any OpenAI-compatible endpoint. Gemini CLI needs a manual hook setup and Windsurf only captures for now, see [hosts](https://daily-nerd.github.io/daimon/docs/hosts/).

**What it is not:**

- It is not a live monitor for background agents. It reads the session transcript and skips sub-agent exchanges.
- It does not learn how-to skills, and it does not pass fixes from one agent to another.

**Documentation:** [daily-nerd.github.io/daimon](https://daily-nerd.github.io/daimon/), with setup guides, configuration reference, and concepts.

This is what your agent reads at the start of the next session:

```
While you were away, here's where we left off.

Decisions made:
- [✓ verbatim] Postgres advisory locks over Redis locks for the scheduler: "let's not add a Redis dependency for this"
- [~ inferred] Feature-flag the new invoice path; default off until QA signs off

VERIFY BEFORE TRUSTING (state may have changed outside this session):
- [✓ verbatim] PR #212 state (you said you'd merge it yourself from the UI): "I'll merge it after the demo" [o-5a1c03]

Open loops:
- [✓ verbatim] Retry policy for the payments webhook (exponential or fixed?): "don't ship the retry loop until we pick a policy" [o-5a1c04]
- [~ inferred] The staging config drift needs an owner [carried] [≈ corroborated ×2] [o-5a1c05]
```

Every item carries its **trust class**. `✓ verbatim` items are pinned to an exact quote from the transcript and are never reworded: not by carry-over between sessions, not by rendering, not by budget truncation. `~ inferred` items are the agent's own conclusions and are allowed to evolve. Items carried from older sessions say so. That distinction, knowing which memories are quotes and which are guesses, is the point.

`≈ corroborated ×N` is a **separate axis**: N independent sessions have witnessed that claim. It never promotes the trust class, and daimon's own briefing and recall echoes are excluded from the count by construction. See [trust classes](https://daily-nerd.github.io/daimon/docs/concepts/trust-classes/) for the full rule.

## See it happen

Two sessions: commit to the AWS cert, then pivot to GCP. The next briefing carries the old commitment **flagged as likely superseded** (with the confirm/reject commands inline) instead of injecting it back as current fact. One command confirms, and the stale decision is withheld from then on:

![daimon briefing flags a superseded decision, the human confirms, the next briefing withholds it](docs/demo/daimon-demo.gif)

And because the briefing is injected automatically when a session starts, the agent itself answers from it. No commands, just ask:

![headless Claude Code answers "where did we leave off?" from the injected briefing, calling out the stale pre-pivot items as superseded](docs/demo/claude-p.png)

Nothing here is mocked. The transcripts, the recording scripts, and the steps to reproduce it are in [`docs/demo/`](docs/demo/).

---

## Install

```sh
uv tool install 'daimon-briefing[pretty]'   # pipx works identically
# upgrading: uv tool upgrade daimon-briefing
#   then `daimon hooks install <host>` to refresh installed hook scripts (non-plugin hosts)
```

> [!TIP]
> If the `claude` CLI is on your PATH you are **zero-config**: `daimon configure` prints `✓ ready` and you're done. Otherwise any OpenAI-compatible endpoint or headless CLI works. See [configuration](https://daily-nerd.github.io/daimon/docs/reference/configuration/).

**Claude Code (plugin, recommended):**

```
/plugin marketplace add Daily-Nerd/daimon
/plugin install daimon@daimon
```

**Codex, Kimi Code, and Antigravity (hooks):**

```sh
daimon hooks install codex
daimon hooks install kimi
daimon hooks install antigravity
```

**Agent-side skills, any host:**

```sh
daimon skill install            # detects the hosts on this machine
daimon skill install codex      # or name one: antigravity, claude, codex, windsurf, cursor, gemini, kimi
```

> [!NOTE]
> `daimon skill install` is daimon's own installer: it installs `daimon-briefing` and `daimon-end` where each host reads skills, and `daimon skill status` audits what it wrote. Re-run it after an upgrade. `npx skills add Daily-Nerd/daimon` also works as a generic alternative, but it installs through a third-party tool that daimon does not track. Claude Code users who installed the plugin above already have both skills, so there is no need to run either.

**Other hosts** (Windsurf, Codex, Kimi Code, Gemini CLI): per-host guides at [daily-nerd.github.io/daimon/docs/hosts](https://daily-nerd.github.io/daimon/docs/hosts/).

That's it. End a session → a checkpoint is written; start the next → the briefing appears. Check state anytime with `daimon status`, which reports capture health honestly, including failures, skips, and crashes. A failed capture gets one automatic retry: the next session start (Claude Code, Codex, Gemini CLI; Kimi Code on the first prompt) launches `daimon heal` in the background, which re-serializes the newest failed session whose transcript is still on disk. One automatic retry per session. A session that fails twice stays listed in `daimon status` as "retry attempted, still failing" until you run `daimon heal --force` (`--session <id>` to pick one); `daimon heal --all` works through every healable session on the machine, and `daimon heal --project <dir>` through one project's.

## Beyond the briefing

- **`daimon recall <terms>`:** full-text search over your whole checkpoint history (and your team's, if enabled). This is also the working-set boundary, stated plainly: one live checkpoint per project feeds the briefing, and an item that falls out of [carry](https://daily-nerd.github.io/daimon/docs/concepts/carry/) never re-enters a briefing on its own. It stays reachable here, permanently, but only when asked for.
- **`daimon why <item-id>`:** inspect a recalled item's independent capture, provenance, source, byte-integrity, current-support, verifier, lifecycle, and corroboration evidence. Add `--source` for one bounded redacted source window. See the [inspect-an-item guide](https://daily-nerd.github.io/daimon/docs/guides/inspect-an-item/).
- **Context switching:** `daimon projects`, `daimon brief --slug <slug>`: read another project's memory deliberately, provenance-labeled, never automatic.
- **Proactive recall:** when a new prompt overlaps prior work from an older session, the briefing surfaces it, in English or Spanish.
- **Code anchors:** `daimon anchor <file> <symbol>` pins a belief to a code symbol; drift is flagged in the next briefing. Offline, stdlib `ast`.
- **Item lifecycle:** `daimon resolve` closes loops, `daimon forget` removes an item with a tombstone event. Supersession is tracked, not silently overwritten.
- **Negative-knowledge ledger:** `daimon refute` records scoped, evidence-cited rejected approaches outside checkpoint decay. Agents propose candidates, humans ratify active guards, and overturns remain auditable.
- **[Team memory](https://daily-nerd.github.io/daimon/docs/team/) (opt-in):** checkpoints mirrored through a private git remote. Teammates' topics and decisions appear clearly attributed, never merged into yours. Attribution is declared, not authenticated: the author name is `DAIMON_AUTHOR`, else `git config user.name`, else the OS login name, on the writing machine, and any member of the repo can write under any name. daimon compares the name stamped in each newly arrived checkpoint with the git author of the commit that added it and reports a mismatch as a warning; nothing blocks it. Access to the repo is the membership boundary.
- **Signed receipts (opt-in):** `DAIMON_RECEIPTS=1` pairs each checkpoint with an offline [vitni](https://github.com/Daily-Nerd/vitni) signature binding its exact bytes to its source transcript. Verify with `daimon verify-receipt`.
- **Scar harvest (opt-in):** `DAIMON_SCAR_HARVEST=1` drafts negative-knowledge *candidates* (dead ends, intentional-looking weirdness, non-obvious couplings) from each session into `.scars/candidates/` for human review. Zero-LLM, path-anchored, active only in repos that already have a `.scars/` directory. Review and promotion tooling lives in [Scar](https://github.com/Daily-Nerd/Scar).

## What's net-new here

- **Trust-classed, quote-pinned memory:** every briefing item is marked verbatim (exact quote, immutable everywhere) or inferred (allowed to evolve), with provenance and supersession tracked extractively. No embeddings, no graph database, and no required daemon: per-project JSON plus a derived SQLite FTS5 index, stdlib-first and offline-first.
- **The briefing UX:** memory that arrives as a session-*start* artifact you can skim in 30 seconds, ordered by what to verify first.
- **Host-agnostic hooks:** Claude Code (live-validated daily), Windsurf (live-validated capture only: the hook records the turn and returns nothing on `pre_user_prompt`, so no briefing is injected; with the skill installed (`daimon skill install windsurf`) the agent runs `daimon brief --team` itself, or calls `daimon_brief` over MCP), Codex (live-validated capture since 2026-08-06), Kimi Code (briefing and capture; the briefing arrives with the first prompt, since that host has no session-start injection channel). Other hosts are reachable via the same thin adapter shape.

## An independent reading

[Agent Memory Atlas](https://neoneye.github.io/agent-memory-atlas/systems/daimon/), a commit-pinned survey of agent memory systems, has read this codebase several times since July 2026. From its latest executive summary:

> This is one of the very few that treats the model's own trust label as a claim to be falsified before it is stored.

It is not praise alone. The same summary names the weak half: "The retrieval half is much less proven." Both halves are checkable against the card's file and line citations, and every reading is recorded with the commit it was pinned to.

## Status

| Surface | State |
|---------|-------|
| Claude Code plugin + hooks | live-validated daily |
| CLI (`brief`, `status`, `recall`, `why`, `projects`, `heal`, `anchor`, `forget`, `configure`, `hooks`, `skill`) | stable, on PyPI |
| Windsurf adapter | live-validated capture; no briefing injection, the agent runs `daimon brief --team` |
| Codex adapter | live-validated capture (real sessions serialized since 2026-08-06) |
| Kimi Code adapter | briefing and capture, probe-measured; no ruling checks yet |
| Gemini host hooks | briefing ships; capture unverified (upstream `transcript_path` stub fixed in gemini-cli v0.21.0, no real session run through serialize yet) |
| Antigravity adapter | briefing and capture, live-validated on Antigravity CLI 1.5.27 (2026-12-09) |
| Team memory | shipped, opt-in, early |

Daimon is self-contained at runtime: no external memory backend or required daemon.
The MCP server is an optional local read surface. The full evidence
trail behind every design decision lives in [research/](./research/README.md); the
current component map is documented in
[Runtime Architecture](./docs/RUNTIME-ARCHITECTURE.md).

**License:** Apache-2.0 · **Org:** [Daily-Nerd](https://github.com/Daily-Nerd) · This repository starts at v0.2.0 (earlier development happened in a private lab repo; the research trail ships in [research/](./research/README.md)).

---

## Docs

- **[Documentation site](https://daily-nerd.github.io/daimon/)**: setup, hosts, configuration, concepts
- [Runtime Architecture](./docs/RUNTIME-ARCHITECTURE.md): current layers, components, and data flow
- [Docs folder index](./docs/README.md): which documents are current and which are historical
- [MVP: Dream-Briefing](./docs/MVP-DREAM-BRIEFING.md): historical foundation of the shipped runtime
- [Research Logbook](./research/README.md): findings, decisions, evidence trail
- [Contributing](./CONTRIBUTING.md): dev setup, tests, lint, pre-commit hooks

---

The name comes from the Greek *δαίμων*, a guiding spirit (distinct from "demon") believed to accompany a person, offering counsel and warnings. This one shows its sources.
