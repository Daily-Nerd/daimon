---
description: "Set up daimon on Google Antigravity (CLI, IDE, and Antigravity 2.0), and share project memory and GEMINI.md rules with Gemini CLI."
---

# Antigravity

Antigravity support ships inside the `daimon-briefing` package (`daimon hooks install antigravity` and `daimon skill install antigravity`), covering the Antigravity CLI (`agy`), Antigravity IDE, and Antigravity 2.0 desktop app.

## Install

```sh
daimon hooks install antigravity
daimon skill install antigravity
```

`daimon hooks install antigravity` writes the two hook scripts and shared stdlib helpers into `~/.gemini/config/hooks/`, merges the `"daimon"` hook group (`SessionStart` and `Stop`) into `~/.gemini/config/hooks.json`, and registers the read-only [MCP server](../reference/mcp.md) in `~/.gemini/config/mcp_config.json` under `mcpServers.daimon`. Existing hook groups and MCP servers are preserved, with `.daimon-backup-<epoch>` backups written before every update.

To unregister daimon's entries while leaving your other hooks and MCP servers intact:

```sh
daimon hooks remove antigravity
```

Start a **new** Antigravity session after installing so the host picks up the updated `hooks.json` and `mcp_config.json`.

## What each hook does

- **`daimon-antigravity-session-start.py`** (`SessionStart`): runs `daimon brief --label` for the session's workspace (`cwd`, falling back to `workspacePaths[0]`) and emits strict `protojson` (`injectSteps` with a `systemMessage` step). Operator diagnostics use `metadata.user_markdown` with an empty `systemMessage` so error notices never pollute the model prompt. Also launches opportunistic `daimon heal` and a catch-up sweep (`sweep_orphans`) that serializes any prior session of the same project whose final turns landed inside the `Stop` hook's throttle window.
- **`daimon-antigravity-stop.py`** (`Stop`): Antigravity exposes `Stop` at turn scope rather than a separate `SessionEnd` event. This hook spawns `daimon serialize <transcriptPath> --session <conversationId>` detached, throttled per conversation by `DAIMON_ANTIGRAVITY_MIN_SERIALIZE_INTERVAL` (default `300` seconds; set `0` to serialize after every turn, or `DAIMON_ANTIGRAVITY_SERIALIZE_ON_STOP=0` to disable capture). Subagent conversations (which carry no `USER_EXPLICIT` user turn) are skipped automatically.

## Teach the agent the protocol

```sh
daimon skill install antigravity             # global: ~/.gemini/GEMINI.md + ~/.gemini/config/skills/daimon-end/SKILL.md
daimon skill install antigravity --project   # repo:   GEMINI.md + .agent/skills/daimon-end/SKILL.md
```

Antigravity enforces a 24,000-byte per-file rule cap on `GEMINI.md`; `daimon skill install antigravity` warns if the combined file crosses that limit. Skills use progressive disclosure and activate by matching their description.

## Working together with Gemini CLI

Antigravity and [Gemini CLI](./gemini.md) coexist under `~/.gemini/` and share project memory seamlessly:

1. **Shared project memory**: Daimon routes checkpoints by project directory (`~/.daimon/checkpoints/<project-slug>/`), so sessions in Gemini CLI and sessions in Antigravity on the same repository read and write the same briefing history.
2. **Non-colliding host configs + shared `GEMINI.md` rules**: Gemini CLI reads hooks and MCP settings from `~/.gemini/settings.json`, while Antigravity reads `~/.gemini/config/hooks.json` and `~/.gemini/config/mcp_config.json`. Both read `~/.gemini/GEMINI.md` and `<repo>/GEMINI.md`, where daimon maintains a single idempotent `daimon:skill` marker block.

## Importing past sessions

Antigravity transcripts live under `~/.gemini/{antigravity,antigravity-cli,antigravity-ide}/brain/<conversationId>/.system_generated/logs/transcript_full.jsonl` (alongside a compact `transcript.jsonl`). Because the JSONL rows do not stamp a `cwd` field, pass `--project` and `--transcript` explicitly:

```sh
daimon import --project /path/to/repo --transcript ~/.gemini/antigravity-cli/brain/<conversationId>/.system_generated/logs/transcript_full.jsonl
```

See [Import past sessions](../guides/import-past-sessions.md) for planning (`--plan`) and call caps (`--max-calls`).
