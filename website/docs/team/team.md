---
description: "Team memory was removed: daimon no longer writes, syncs or publishes to a shared team directory. What stays on disk and how to copy it out or delete it."
---

# Team memory was removed

daimon is a local memory kernel. Sharing memory between people is the job of the
host that runs daimon, so the shared git mirror that used to live here is gone.

## What changed

- **Nothing writes the team directory.** Your checkpoints are no longer
  mirrored into `~/.daimon/team`, and `DAIMON_TEAM=1` does not turn that back
  on. A forget no longer publishes a tombstone there, and a quarantine is no
  longer published to it.
- **There is no sync.** `daimon team init`, `daimon team sync` and `daimon team
  status` remain for one release as stubs. They accept their old arguments,
  print one line saying team memory was removed and exit 2. The session-start
  hook no longer runs a team sync.
- **The commands that fed the mirror are gone.** `daimon trust republish`,
  `daimon forget --republish`, `daimon forget --resume --only publish` and
  `daimon configure --team-remote` are refused. `daimon configure --init` no
  longer asks about team memory. `--author` still sets `DAIMON_AUTHOR`, the name
  stamped on your own ledger rows.
- **Nothing reads the team directory either.** Recall does not search it,
  `daimon brief` does not show it, `daimon audit privacy` does not scan it and
  a teammate's forget is never applied. `DAIMON_TEAM`, `DAIMON_TEAM_DIR`,
  `DAIMON_TEAM_PROJECT`, `DAIMON_TEAM_RETENTION_DAYS` and
  `DAIMON_TEAM_APPLY_FORGET` are no longer read, and the `daimon-team.toml`
  file in a clone is ignored.
- **`daimon brief --team` is still accepted.** Rule files installed earlier
  still tell agents to run it, so the flag stays and the briefing is the one
  `daimon brief` prints.

## What stays on disk

daimon deletes nothing for you. If you used team memory, `~/.daimon/team` (or
the directory `DAIMON_TEAM_DIR` named) and the remote repository are exactly as
you left them. daimon no longer opens them. While `~/.daimon/team` exists,
`daimon status` prints one line saying team memory was removed.

`daimon forget` no longer reaches that directory or the git history behind it,
and `daimon audit privacy` no longer scans it. A value you forgot can still sit
there in plaintext. To close that:

1. Copy out anything in `~/.daimon/team` you want to keep. Your own
   checkpoints are in `~/.daimon/checkpoints` already.
2. Delete the directory.
3. If you used a remote, delete the repository, or rewrite its history, on the
   host that serves it.

## The recall index

The recall index no longer includes the team directory in the name it is
stored under. A store kept at a custom location (`--data-dir` or
`DAIMON_CHECKPOINT_DIR`) therefore gets a new index file and rebuilds it on the
first recall after the upgrade; the old file is no longer used and can be deleted. The
default store keeps `~/.daimon/recall.db` and rebuilds it once because its
contents changed.
