---
sidebar_position: 1
description: "Every daimon command grouped by task, with flags and defaults generated from the CLI, plus the rules that apply across commands."
---

# CLI reference

Every daimon command, grouped by what you are trying to do. Each group page is generated from the CLI's argument parsers, so a flag or a default is described in one place: the code. `daimon <command> --help` prints the same facts.

| group | commands |
| --- | --- |
| [Set up](setup.md) | `configure`, `hooks`, `skill`, `check`, `heal`, `import`, `mcp` |
| [Brief](brief.md) | `brief`, `recall`, `handoff` |
| [Check](check.md) | `why`, `diff`, `blame`, `verify-receipt`, `audit`, `audit-quotes`, `serve`, `relations` |
| [Correct](correct.md) | `resolve`, `reverify`, `trust`, `anchor`, `refute`, `ruling`, `amend` |
| [Forget](forget.md) | `forget`, `unforget` |
| [Coordinate](coordinate.md) | `request`, `decide` |
| [Status](status.md) | `status`, `stats`, `log`, `loops`, `projects`, `slug`, `bucket`, `ledger`, `team` |
| [Internals](internals.md) | `serialize`, `write-checkpoint`, `recall-inject`, `action-recall`, `request-inject` |

On a tenant-scoped home (`DAIMON_TENANT_SCOPED`) no verb lets the caller leave
its own project: `--slug`, `--all-projects`, `audit privacy --all`,
`brief --global-fallback` and a `--project` that names another bucket are
refused with a plain error, and `decide` shows no counts of other projects.
Off tenant scope the verbs behave as described in the [command notes](notes.md). A shell can still change
its own directory or environment, so the CLI is not a boundary against an
agent that has one; the MCP tools and the library are.

## Stability

daimon is pre-1.0. A release that breaks a command, a flag or an output you may script against arrives as a minor version bump, so the version number alone will not warn you. Every such change appears under `### ⚠ BREAKING CHANGES` in `CHANGELOG.md`, with prose saying what moved and what to do about it. Pin an exact version and read that section before you move. For the library calls a host process can rely on, see the [Python API](../python-api.md).

## Exit codes of the auditors

The auditors share one exit contract, so a script can act on the answer:

| exit | meaning |
| --- | --- |
| `0` | proven clean, every surface was scanned and nothing was found |
| `1` | residue found; the report names the surface and the hash (never the text) |
| `3` | cannot prove, a surface could not be read, or nothing was in scope to scan. Never treat this as clean |

`--project <dir>` scopes to one project, `--all` audits every local project
(each against its own tombstones); the two are mutually exclusive.

## A store that cannot be written

A command that writes to the store and finds it unwritable (a permission, a read-only mount, a sandbox that denies the write) prints one line and exits with `5`, with no traceback:

```
error: storage not writable: /path/to/checkpoints (errno 1: Operation not permitted)
```

The line names the path the filesystem refused and the errno, so it is the host's permissions to change, not a project to register. The other reasons a write does not land keep their own messages: `daimon is disabled (DAIMON_DISABLE is set)` and `project unknown`. `daimon status` shows `store writable: yes` or `store writable: no (<path>, errno N)`, from a probe that leaves no file. The other codes in use are `0` (done), `1` (refused or nothing to do), `2` (usage, or a read that was refused), `3` (the auditors, above), `4` (a forget that cannot finish) and `75` (a serialize is already running for the session).

## A refused checkout

Under the sealed git posture a project whose checkout is refused is never answered as an empty project. Every command that reads a project's data exits with `2` and says why on stderr. A directory that is not a checkout at all (`no-git-below-ceiling`, `not-a-dir`) is not refused: it reads its own bucket, named by its literal path. A directory outside the ceiling is still refused, because daimon did not look there:

```
error: project refused (config-key:core.pager): /path/to/project
```

With `--json`, stdout carries one object in place of the usual output, so check the exit code first:

```json
{"refused": {"code": "config-key:core.pager",
             "config": {"section": "core", "name": "pager", "subsection": null},
             "path": "/path/to/project"}}
```

`config` is `null` when the code is not a `config-key:` one. `subsection` is set only for `lfs` under `filter` and is `null` otherwise. A project that has no rulings still exits `0` with `[]`.

`brief`, `status`, `projects`, `stats`, `hooks install`, `hooks status` and the hook commands (`serialize`, `heal`, `recall-inject`, `request-inject`, `action-recall`) do not refuse: the briefing and the status say the refusal in band, and a hook never blocks the host. The MCP tools follow the same split: `recall` and `requests_inbox` return a tool error naming the code, `brief` and `status` answer.

## Behavior notes

The generated pages say what each flag is. What a command does beyond that (refusals, exit codes, what it writes, how the panels behave) is in the [command notes](notes.md) and in the guides and concept pages linked from each group.
