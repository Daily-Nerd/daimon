---
sidebar_position: 7
description: "When no briefing appears or a capture failed: read status, retry with heal, what each skipped session means, and a ledger that cannot be read."
---

# Troubleshooting

Start with `daimon status`. It reports capture health honestly, failures and skips included: the project's newest checkpoint and how old it is, the last serialize result, and one line per problem with what to do about it.

## No briefing, nothing captured

- A session with fewer than `DAIMON_MIN_MESSAGES` (10 by default) conversation turns plus visible tool calls and results is not serialized on purpose. The skip line in `serialize.log` shows the split, for example `transcript too short (8 turns + 0 tool results = 8 < 10)`, and ends with `[skip=too-short]`. Lower it with `echo 'DAIMON_MIN_MESSAGES=4' >> ~/.daimon/env` if you are testing with short sessions.
- Check that the hooks are installed with `daimon hooks status`, and the skills with `daimon skill status`.
- Check that the backend answers with `daimon configure --test`.

## A capture failed

The next session start retries the newest failed session once, in the background, with `daimon heal`. You can run it yourself:

```sh
daimon heal --dry-run     # explain what would be repaired, and why not
daimon heal               # the most recent failure
daimon heal --all         # every healable session on this machine
daimon heal --force       # spend another attempt on a session that used its retry
```

`--project <dir>` limits it to one project and `--session <id>` to one session. A session heal skips is named with its reason:

| reason | what it means |
| --- | --- |
| `retry-exhausted` | the retry already ran and the session still fails; re-run with `--force` |
| `unrecoverable` | no spawn record, so it cannot be healed |
| `hung` | the serialize started and never reported a result, and no transcript path was recorded |
| `admission-refused` | the project's events ledger cannot be read (see below) |
| `repairing` | a repair of that ledger is already running |
| `project-unknown` | a transcript filed under a project directory whose project cannot be recovered; run `daimon serialize <transcript> --project <dir>` |
| `import` | an import attempt, which heal never retries; run `daimon import` again to resume |

A failure stays outstanding until something resolves it: a later success, a final skip, a checkpoint that covers the session, or its transcript no longer existing. How many other sessions wrote to the log since never ends a failure. A session whose transcript file is gone has nothing left to capture, so `daimon status` counts it apart (`lost: N (never captured, transcript gone)`), `heal` never lists it and health ignores it. The count is read from the disk each time, so a transcript that comes back makes its session outstanding again. Status and heal read the last 4 MB of `serialize.log`; when the log is longer, `daimon status` says that older lines are not read.

A session that spawned, never finished and has no transcript path recorded has no fact that can end it. End it by hand, from a terminal:

```sh
daimon heal --dismiss <session-id>
```

This writes the same final skip line a too-short session gets, with a reason that says a person dismissed it. Heal will not retry it, even if its transcript still exists; for one that does, the command prints `daimon serialize <transcript>` to capture it instead. It is human-only (an agent has no way to run it), it stands alone, and it refuses a session that is not outstanding: unknown, already ended, lost, or still being repaired.

## A ledger cannot be read

When a project's `events.jsonl` cannot be read (a conflict marker, a bad byte, an OS error), daimon refuses to write a checkpoint for it, before it calls the model, so the refusal costs nothing. `daimon status` names the ledger and the cure, and the next briefing says how many sessions are waiting. Repair it, then let heal retry them:

```sh
daimon ledger repair events --dry-run
daimon ledger repair events
```

`ledger repair` rejoins rows split across lines and moves every line it cannot parse into `<name>.quarantined-lines` next to the ledger. A refusal is lost only when its transcript is gone.

## The `handsal:` lines in status

On macOS, when [handsal](https://github.com/Daily-Nerd/handsal) is installed, `daimon status` says whether this machine is enrolled, one line per organization pinned here:

```text
handsal: org CTZv bxN0 ITdu enrolled
handsal: org BNLT tRnr nGfL not set up (local_key_unknown)
```

The line is information. It never proves that a person approved anything.

A machine without handsal prints nothing. `daimon status --json` and the `daimon_status` MCP tool always carry a `machine` list, never empty, of `{org, status, reason}`:

| `status` | meaning |
| --- | --- |
| `enrolled` | handsal says this machine's key is enrolled in the organization |
| `not_set_up` | nothing is set up here yet: no checker, no pin, no key, or the organization has not added this key |
| `stale` | the local view of the organization is out of date |
| `broken` | the check failed or found damage; `reason` says which |
| `withheld` | `DAIMON_TENANT_SCOPED` is set, so nothing ran and no organization is named |

`org` is the organization's id as handsal writes it (47 characters starting `uEi`), or `null` when the row is about the whole machine. The printed line shows the same short form as a handsal prompt: the 12 characters after `uEi`, in groups of four. `reason` is a handsal code, or one of daimon's: `tenant_scope`, `unsupported_platform`, `binary_missing`, `start_failed`, `timeout`, `nonzero_exit`, `unparseable_output`, `not_an_object`, `no_reason`, `malformed_answer`, `unreadable_reason`, `internal_error`. New codes can appear in any release, so show `reason` as text and decide only on `status`.

- `broken (unsupported_command)`: the installed handsal is older than v0.8.0. Update it.
- `broken (timeout)`: status waits at most 5 seconds in total for handsal.
- One damaged pin makes handsal refuse the whole list, so no organization is shown until it is fixed.

daimon runs only the checker at `/Library/Application Support/handsal/bin/handsal-check`. Nothing is stored. Windows and Linux are not read.

## A `legacy:` line in status

A bucket written before 0.42.0 exists for this project. `daimon bucket migrate` moves it: see [Upgrade daimon](./upgrade.md#upgrading-across-0420).
