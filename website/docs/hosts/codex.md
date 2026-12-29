---
description: "Set up daimon on Codex. SessionEnd capture, throttled Stop coverage, rollout transcript parsing, and an honest note on how far validation goes."
---

# Codex

Codex is code-verified, unit-tested (`test_codex_hooks.py`), and live-validated
on the capture side: real Codex sessions have been serialized into checkpoints
since 2026-08-06 — the maintainer's serialize log records both `codex-session-end`
and throttled `codex-stop` captures from rollout transcripts, and checkpoints
whose session id is the rollout file are on record. The transcript parser tracks
Codex's rollout format as it drifts (0.147.0's `item_completed` events are
handled since daimon 0.27.0). Scope honestly stated: validation is one
maintainer machine deep, not a fleet.

## Install

Adds Daimon's capture -> inject loop to Codex from the released package (no repo
clone needed):

```sh
daimon hooks install codex
```

This copies the five hook scripts and the modules they share to
`~/.codex/hooks/` and registers `SessionStart`, `SessionEnd`, `Stop`,
`PreToolUse` and `UserPromptSubmit` in `~/.codex/hooks.json`, preserving any
unrelated entries already there. It is idempotent, re-run it after every
`uv tool upgrade daimon-briefing` to refresh the scripts to match the installed
CLI. After installing, open `/hooks` in Codex to review and trust the hook
definitions — Codex skips untrusted hook definitions until you do.

A stale installed copy keeps *working* on old behavior, so drift is invisible.
Run `daimon hooks status` to audit the installed copies against the packaged
versions (CURRENT/STALE/MISSING, plus the `hooks.json` registration state); the
audit covers the MCP wrapper (below) too, not just the five hook scripts. It
exits non-zero when anything drifted, and `daimon hooks install codex` refreshes
it in place.

Requires the `daimon` CLI on `PATH` (the deprecated `daimon-briefing` alias
also works as a fallback):

```sh
uv tool install 'daimon-briefing[pretty]'
```

### Manual install (from a clone)

Working from a source checkout, the standalone lifecycle manager offers the same
integration plus `uninstall` and `status`:

```sh
python3 hook/codex-hooks.py install   [--dry-run]
python3 hook/codex-hooks.py uninstall [--dry-run]
python3 hook/codex-hooks.py status
```

## What each script does

- **`daimon-codex-session-start.py`**: `SessionStart` hook. Runs `daimon brief
  --label` for the payload `cwd` and returns the output as Codex
  `additionalContext` JSON, so the briefing is injected as developer context.
  The CLI picks the checkpoint and prints the label line; the hook decides
  nothing (see the [Claude Code page](claude-code.md) for the fallback rules).
- **`daimon-codex-user-prompt-submit.py`**: `UserPromptSubmit` hook,
  measured live on Codex CLI 0.153.1: it fires once per user prompt and its
  plain stdout reaches the model, no `additionalContext` envelope needed.
  Codex already gets its briefing from `SessionStart` above, so this hook
  carries recall injection only: the proactive "you worked on this before"
  pointer, shelled out to `daimon recall-inject` exactly as the Claude Code
  and Kimi prompt hooks do, plus opt-in live request delivery (#756).
- **`daimon-codex-session-end.py`** — `SessionEnd` hook. Serializes the
  finished session in the background when Codex ends it gracefully.
- **`daimon-codex-stop.py`** — `Stop` hook. Codex exposes `Stop` at turn
  scope. `SessionEnd` covers the graceful end of a session, so this hook serializes
  opportunistically and is throttled by `DAIMON_CODEX_MIN_SERIALIZE_INTERVAL`
  (default `300` seconds per session). Set it to `0` to serialize every turn,
  or set `DAIMON_CODEX_SERIALIZE_ON_STOP=0` to disable Codex capture while
  leaving briefing injection installed.

- **`daimon-codex-pre-action.py`** — `PreToolUse` hook, matcher `Bash|shell`.
  **This is the first daimon hook that can fail a host action.** Before a
  shell command runs, it runs this project's armed checks against it and
  returns Codex's structured deny when a check ratified with intent `enforce`
  reports a violation or daimon could not read what the command sends. Codex
  documents no channel for a warning, so intent `warn` degrades to
  `record-only` here: the run is logged and nothing is shown. Exits 0 on every
  path. See [Checks at runtime](../reference/check-runtime.md).

  Every run appends one row to `~/.daimon/logs/checks.jsonl`. A row proves the
  check RAN. Only `decision_emitted: deny` under `enforce` closes the gap
  between a check that ran and a check that was honored. The file is capped at
  256 KiB, the last 64 KiB kept, so the counts daimon reports from it cover a
  window and every surface that prints them says where that window starts.

  `DAIMON_DISABLE=1` in the host's environment turns every daimon hook off,
  this one included, and is the way out of an `enforce` check whose pattern
  matches more than you meant: the command that retires the ruling is itself
  a shell action the check would otherwise deny.

  The budget is shared across the whole action, not given to each check, so
  on a crowded manifest a later check can find the time already spent and
  report `unresolved`, which denies under `enforce` and warns under `warn`.
  Keep a project's armed checks few and their bodies fast.

Codex docs note that `transcript_path` is provided for convenience but its
format is not a stable interface. Daimon's JSONL parser is intentionally
best-effort and ignores unknown rows rather than treating raw JSON as
transcript text.

## Importing past sessions

`daimon import --project <dir>` discovers Codex rollouts on its own: it lists
`$CODEX_HOME/sessions` and `archived_sessions` (`~/.codex` by default) and
matches each rollout on the `cwd` its `session_meta` row recorded; a rollout
present in both roots counts once.
[Import past sessions](../guides/import-past-sessions.md)
walks through a run; the [import guide](../guides/import-past-sessions.md) lists
the refusals.

## Serialize on the Codex CLI

Daimon serializes through whichever model backend you configured. A host that
runs Codex and wants the serialize call to run on its own Codex runtime and
credential names the backend:

```sh
export DAIMON_LLM_BACKEND=codex-cli
```

Only the name picks it. A `codex` that happens to be on `PATH` is never adopted,
and the Codex hooks setting `DAIMON_CAPTURE_HOST=codex` does not imply it.

The call is `codex exec` with the prompt on stdin, run in a throwaway working
directory with a read-only sandbox. It does not save a session (`--ephemeral`,
added only when `codex exec --help` lists it, so the call never leaves a
rollout file for the Codex sweep to serialize again), does not load your
`config.toml`, execpolicy rules or project docs, and reads the final answer from
stdout. No model is pinned unless a host declares one (see
[Host mode](#host-mode)): the Codex default answers. A token count is not
recorded for this backend.

The environment your host passes reaches the child unchanged: `CODEX_HOME`,
`HOME`, and any refresh-endpoint override. Daimon adds only `DAIMON_DISABLE=1`
and never writes or refreshes a credential. Keeping the credential current, and
keeping the child from refreshing it, stays with the host.

A capture on Codex 0.171.0 showed that the call writes no rollout file and does
not change `auth.json`. Codex does write its own working files into `CODEX_HOME`
on every run: logs and state SQLite databases, and a models cache, plus plugin
and skill caches and an installation id on the first run. A host that needs the
home untouched beyond the credential should point the serialize call's
`CODEX_HOME` at a home the host prepares.

### Host mode

A host that runs daimon as a child process, and whose lead agent is steered by
transcripts it does not trust, can pin everything the call runs. It declares,
in the process environment only (never `~/.daimon/env`, so a file the lead can
write cannot change it):

| Variable | Value |
|---|---|
| `DAIMON_LLM_HOST` | `1` |
| `DAIMON_LLM_BACKEND` | `codex-cli` |
| `DAIMON_LLM_HOST_PROGRAM` | absolute path of the `codex` binary the host verified, a real file named `codex` |
| `DAIMON_LLM_HOST_MODEL` | the model name, passed as `-m` |
| `DAIMON_LLM_HOST_CONFIG_HOME` | absolute path of a directory the host owns, holding `config.toml` and the login |
| `DAIMON_LLM_HOST_CONFIG_SHA256` | sha256 of that `config.toml` (required) |
| `DAIMON_LLM_HOST_PROGRAM_SHA256` | sha256 of the binary (optional) |

Daimon then runs `<program> exec --ephemeral --strict-config -m <model>
--ignore-rules --skip-git-repo-check -s read-only -c project_doc_max_bytes=0 -`,
with `CODEX_HOME` set to the declared directory and every other `CODEX_*` and
`OPENAI_*` variable removed from the child. `--ignore-user-config` is not passed,
so the `config.toml` the host wrote applies; `--strict-config` rejects keys it
does not know. Or it refuses before anything is sent, with a closed reason from
`api.HOST_PRESET_REASONS`, and never falls back to a `codex` on `PATH`, to
another backend, to the Codex default model or to dropping `--strict-config`.

Under host mode an explicit `DAIMON_LLM_COMMAND` or `DAIMON_LLM_COMMAND_FALLBACK`
is ignored, with one warning line in the log, because a host often forwards its
own environment. The transcript goes only through the pinned program: no rescue
command, no HTTP backend and no `auto` choice can receive it. `DAIMON_LLM_BACKEND`
must name the preset; `auto` or any other value refuses with `backend-not-preset`.

A refused run is an ordinary failed serialize with the cause `host-preset`:
the result line reads `error: [cause=host-preset] ...`, `api.serializes` returns
the row with `cause` set to `host-preset`, and `daimon status` and
`daimon configure --check` report the reason instead of crashing. A host can
ask before it starts the child with `api.host_preset()`, which returns the
plan or raises the same refusal ([reference](../reference/python-api.md)).

The login is the `auth.json` the host placed in the declared directory. Daimon
never writes it and passes no credential descriptor to Codex, so
`api.credential_fd_names()` stays empty for this backend, and the plan's
`credential` field reads `config-home`.

What daimon checks: the program is an absolute path to a regular file (not a
symlink), executable, not writable by group or others, named `codex`; the model
is one plain word; the directory is a real directory you own that others cannot
write, with a regular `config.toml` whose sha256 equals the declared one at the
moment of each call; the binary hash when declared; and that `codex exec --help`
lists `--ephemeral`, because a call that cannot skip the session file is
refused, not degraded. Host mode needs a POSIX host.

What daimon cannot check, and the host's sandbox must: that the lead agent,
which runs as the same user, cannot edit the binary, the directory or the
environment between the check and the exec (a swap in that gap is possible);
that `config.toml` really turns tools, plugins and MCP off (daimon does not
parse it); and that the binary is the Codex version the host verified. A
launcher that needs `node` on `PATH`, or an npm or Homebrew shim, cannot be
declared; stage the real binary. The flags above were written against the Codex
0.171.0 help; confirm them on the version you pin.

### What a host can read when the credential is rejected

A failed model call is an ordinary failed serialize, with one addition: when the
Codex output says the credential was rejected, the failure carries the cause
`auth`. Host mode refusals carry the cause `host-preset` instead.

- The result line in `serialize.log` reads `error: [cause=auth] ...`.
- `api.serializes` returns the row with `state` `failed` and a trailing `cause`
  field set to `auth`. It is `None` for every other failure and every other
  state.
- The exit code stays `1`.
- The call is not retried on its output and is never handed to a rescue command,
  which would run your transcript on a different credential.

Once the host has fixed the credential, `daimon heal` retries the session. A
message daimon does not recognise reads as an ordinary failure with no cause.

## MCP

`daimon hooks install codex` also registers the read-only
[MCP server](../reference/mcp) in `~/.codex/config.toml`'s
`[mcp_servers.daimon]`, alongside the hook registration above. That table
points at a copied wrapper script under `~/.codex/hooks/`, audited by
`daimon hooks status` the same way as the five hook scripts. `daimon hooks
remove codex` takes the table back and deletes that wrapper with it, leaving
the hook scripts and their `hooks.json` registration untouched. Once the
table exists, the recall hint (the per-prompt "you worked on this before"
pointer, emitted by `daimon-codex-user-prompt-submit.py` above) names the
`daimon_recall` tool instead of the `daimon recall "..."` shell command.

## Teach the agent the protocol

```sh
daimon skill install codex       # managed block in ~/.codex/AGENTS.md
```

Install delivers two things. The compact protocol goes in a managed block in
`AGENTS.md` (the file Codex reads into every prompt, under a byte cap). The
in-session checkpoint flow, `daimon-end`, is written as a skill to
`~/.agents/skills/daimon-end/SKILL.md` (`<repo>/.agents/skills/daimon-end/SKILL.md`
with `--project`), the directories Codex scans for skills.

Codex does not use `/daimon-end`. Type `$daimon-end`, or pick it from the
`/skills` selector.

On the shared `AGENTS.md` file, daimon only ever touches its own marker
block. `daimon skill uninstall codex` removes exactly that block and the
`daimon-end/` folder it wrote, and nothing else in the skills directory.
Re-run install after upgrading `daimon` to refresh the content.

## Verify

```sh
daimon status
```

`daimon status` reports capture health honestly, including failures, skips,
and crashes.
