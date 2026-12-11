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
- **A teammate's forget is never applied to your files.**
  `DAIMON_TEAM_APPLY_FORGET` is no longer read.
- **`daimon brief --team` is still accepted.** Rule files installed earlier
  still tell agents to run it, so the flag stays and the briefing is the one
  `daimon brief` prints.

## What stays on disk

daimon deletes nothing for you. If you used team memory, `~/.daimon/team` (or
the directory `DAIMON_TEAM_DIR` names) and the remote repository are exactly as
you left them. A directory left by an earlier version is still read while
`DAIMON_TEAM=1` is set; a later release stops reading it too.

`daimon forget` no longer reaches that directory or the git history behind it.
A value you forgot can still sit there in plaintext. To close that:

1. Copy out anything in `~/.daimon/team` you want to keep.
2. Delete the directory.
3. If you used a remote, delete the repository, or rewrite its history, on the
   host that serves it.

`daimon audit privacy` keeps reporting team copies it finds until the directory
is gone.
