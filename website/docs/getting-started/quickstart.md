---
sidebar_position: 1
description: "Install daimon and get your first agent briefing in six steps, from uv tool install to a checkpoint your next session actually reads."
---

# Quickstart

From install to your first briefing. Six steps, two optional.

## 1. Install the CLI

```sh
uv tool install 'daimon-briefing[pretty]'
```

`pipx install 'daimon-briefing[pretty]'` works identically. The `[pretty]`
extra adds rich tables and panels to `status` and `brief`; without it you get
plain text.

## 2. Connect an LLM

Serialization — turning a finished session into a checkpoint — needs an LLM
endpoint. Run:

```sh
daimon configure
```

If the `claude` CLI is on your PATH, this prints `✓ ready` and you are done —
zero configuration. Otherwise, point daimon at any OpenAI-compatible endpoint:

```sh
daimon configure --backend litellm \
  --base-url https://generativelanguage.googleapis.com/v1beta/openai \
  --api-key <YOUR-KEY> --model gemini-2.5-flash
```

Then verify the backend end-to-end before trusting it:

```sh
daimon configure --test
```

This sends one tiny prompt through the resolved backend and reports pass or
fail. Config is written to `~/.daimon/env` — see
[Configuration](../reference/configuration.md) for every variable, and the
[backends matrix](../reference/backends-tested.md) for field-measured model
combinations.

## 3. Hook up your host

Hooks are what capture your sessions. For Claude Code, install the plugin —
it registers the session hooks itself:

```
/plugin marketplace add Daily-Nerd/daimon
/plugin install daimon@daimon
```

For Windsurf, Codex, or Gemini CLI, follow your host's page in
[Hosts](../hosts/index.md) — each host has a different hook surface, and the
per-host guides cover the exact registration steps and caveats.

## 4. Fill the briefing from past sessions

Optional, and worth it on a fresh install: the transcripts already on this machine can fill the briefing before your first live session ends. Run it from the project directory, with the backend from step 2 in place:

```sh
daimon import --project . --plan   # prints the plan and its cost, spends nothing
daimon import --project .          # runs it
```

The [import guide](../guides/import-past-sessions.md) explains the plan, the cost, how to resume a stopped run and what the first briefing says.

## 5. Teach your agent the protocol (optional, recommended)

Hooks capture sessions; the skill teaches the agent on the other side how to
*use* the briefing — read it at session start, treat `verbatim` items as
immutable quotes, verify stale-looking claims before repeating them:

```sh
daimon skill install claude
```

`daimon skill list` shows the install targets for other hosts. Run `daimon skill install` with no host to let daimon detect what this machine runs, or `daimon skill install --all` to wire every host it finds without being asked.


## 6. End a session, start the next

That's the whole loop:

1. Work a normal session in your agent.
2. End it. The session-end hook serializes a checkpoint in the background.
3. Start the next session. The briefing is injected at session start:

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

`[✓ verbatim]` means a deterministic checker found that quote in the session
transcript; `[~ inferred]` marks the model's own conclusions. The full
tag system is the point of the product — see [Trust classes](../concepts/trust-classes.md).

You can also read it in a terminal anytime with `daimon brief`.

:::note[Short sessions are skipped by design]
A session with fewer than `DAIMON_MIN_MESSAGES` (default: 10) text turns plus
tool results is not serialized — there is nothing worth remembering in a
two-message exchange.
If you are evaluating daimon and want your short test sessions captured,
lower the threshold for now:

```sh
echo 'DAIMON_MIN_MESSAGES=4' >> ~/.daimon/env
```
:::

## Check that it's working

```sh
daimon status
```

Status reports capture health honestly — failures, skips, and crashes
included. The lines that matter on a fresh install:

```
project checkpoint: <session id>, written <n>m ago
last serialize result: success — wrote checkpoint: ...
```

If the last serialize failed, the next session start retries it once in the
background: it launches `daimon heal`, which re-serializes the newest failed
session whose transcript is still on disk. One automatic retry per session.
Run `daimon heal` to retry now, `daimon heal --all` for every healable
session on this machine (`--project <dir>` for one project), or `daimon heal
--force` to spend another attempt on a session that already used its retry
(`--session <id>` to pick one).

## Before you end a session

If you are leaving work unfinished, pass the baton — one imperative line the
next session sees above everything else in its briefing:

```sh
daimon handoff "Finish the migration first. Beware: the staging DB is stale."
```

A checkpoint reconstructs what happened; the baton carries what you intended
next. Full story in [the item lifecycle](../concepts/lifecycle.md).

## Where to next

- [CLI reference](../reference/cli/index.md) — every verb, one page.
- [Configuration](../reference/configuration.md) — every environment variable, including
  the `DAIMON_DISABLE` kill switch.
- [Hosts](../hosts/index.md) — per-host setup detail and known limitations.
- [Team memory was removed](../team/team.md): what changed and what an older
  team directory leaves on disk.
