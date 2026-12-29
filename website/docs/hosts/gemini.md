---
description: "Set up daimon on Gemini CLI. Briefing injection ships today; the upstream transcript_path stub (gemini-cli#14715) was fixed in gemini-cli v0.21.0, so serialize can run, but end-to-end capture is unverified by this project."
---

# Gemini CLI

Gemini support mirrors the Claude Code shape, split across two scripts. The
briefing hook is shipped. Serialize can run too: the upstream `transcript_path`
stub (`gemini-cli#14715`) was fixed in gemini-cli **v0.21.0** (2025-12-16), so
a real path reaches the `SessionEnd` hook on that version and later. What
`daimon serialize` does with a Gemini transcript once it has a real path is
unverified by this project, see the Verify section below.

## What each script does

- **`daimon-gemini-session-start.py`** — `SessionStart` hook. Shells out to
  `daimon brief --label` and injects the result via Gemini's
  `{"hookSpecificOutput": {"additionalContext": ...}}` envelope. Gemini
  requires **pure-JSON stdout** ("Silence is Mandatory") — unlike the Claude
  Code hook, nothing is ever printed raw; operator-facing diagnostics ride
  `{"systemMessage": ...}` instead. `SessionStart` is advisory-only: exit 0
  always, startup is never blocked. The CLI picks the checkpoint and prints
  the label line; the hook decides nothing (fallback rules are on the
  [Claude Code page](claude-code.md)).
- **`daimon-gemini-session-end.py`** — `SessionEnd` hook. Mirrors the Claude
  Code `SessionEnd` hook: spawns `daimon serialize <transcript_path>` detached
  when `transcript_path` is non-empty, and logs a graceful skip when it is
  not. On gemini-cli **v0.21.0 and later** (the fix for `gemini-cli#14715`),
  `transcript_path` carries a real path, so the hook spawns serialize. On
  earlier versions the field still arrives empty and the hook still skips.

## Install (manual, from a clone)

The Gemini hook scripts are not part of the installed package. `uv tool install`
gives you the `daimon` CLI only, and there is no `daimon hooks install gemini`.
Get a source checkout first, and run the commands below from its root:

```sh
git clone https://github.com/Daily-Nerd/daimon.git
cd daimon
```

`gemini-hooks.py` is the lifecycle manager (same shape as `codex-hooks.py`):

```sh
python3 hook/gemini-hooks.py install   [--dry-run]
python3 hook/gemini-hooks.py uninstall [--dry-run]
python3 hook/gemini-hooks.py status
```

Install copies both scripts (plus `_daimon_hook_lib.py`) to `~/.gemini/hooks/`
and registers them in `~/.gemini/settings.json` (user layer). Requires the
`daimon` CLI on `PATH` (`uv tool install 'daimon-briefing[pretty]'`).

## Importing past sessions

`daimon import` does not reach Gemini CLI yet: daimon registers no transcript
root for this host, so discovery lists nothing and the plan names it in its
last line as `gemini (no registered root)`. A Gemini file given with
`--transcript` is refused before any spend, exit 2, with a line that names the
file, the host and that same reason. The command and the hosts it covers are
in
[Import past sessions](../guides/import-past-sessions.md).

## MCP

`hook/gemini-hooks.py install` also registers the read-only
[MCP server](../reference/mcp) in `~/.gemini/settings.json`'s
`mcpServers.daimon`, alongside its two hooks, and removes it on
`uninstall`. Gemini has no per-prompt recall hook (SessionStart-only, see
above), so the recall hint has nowhere to render here yet.

## Teach the agent the protocol

```sh
daimon skill install gemini      # managed block in ~/.gemini/GEMINI.md
```

Install delivers two things. The compact protocol goes in a managed block in
`GEMINI.md`. The in-session checkpoint flow, `daimon-end`, is written as a
skill to `~/.gemini/skills/daimon-end/SKILL.md` (`<repo>/.gemini/skills/daimon-end/SKILL.md`
with `--project`).

Gemini activates skills by matching their description, so there is no
`/daimon-end` command and no name to type. Ask the agent to write the
end-of-session checkpoint and it will pick the skill up. `/skills` only
manages installed skills.

On the shared `GEMINI.md` file, daimon only ever touches its own marker
block. `daimon skill uninstall gemini` removes exactly that block and the
`daimon-end/` folder it wrote, and nothing else in the skills directory.
Re-run install after upgrading `daimon` to refresh the content.

## Verify

```sh
daimon status
```

On gemini-cli **v0.21.0 or later**, `daimon status` should show a fresh
checkpoint for the project after a session ends. Whether a Gemini transcript
actually parses into a checkpoint is unverified by this project: `daimon
serialize` has purpose-built parsing for Codex, Windsurf and Kimi, plus a
generic fallback, and nobody on the project has run a real Gemini session
through it since the upstream fix shipped. If `daimon status` shows no fresh
checkpoint, or a serialize error, a parsing gap is the likely cause, and a
report naming your gemini-cli version is welcome.

On gemini-cli **before v0.21.0**, expect capture to show as skipped rather
than written. Briefing injection on `SessionStart` works independently of
capture either way.
