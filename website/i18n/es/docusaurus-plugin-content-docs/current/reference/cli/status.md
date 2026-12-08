---
sidebar_position: 8
description: "Cada comando `daimon` del grupo Estado: uso, argumentos y valores por defecto, generado desde la CLI."
---

# Estado

Mirar el store, sus ledgers y los otros proyectos.

:::note
Esta página se genera a partir de los parsers de argumentos de la CLI. No la edites: cambiá el flag o su texto de ayuda en el código y corré `UPDATE_DOCS_REFERENCE=1 uv run pytest tests/test_docs_generated.py` desde `plugin/`. El texto de cada flag está en inglés porque es el que imprime la CLI.
:::

Ver también: [Resolución de problemas](../../guides/troubleshooting.md), [Memoria de equipo](../../team/team.md).

## `daimon status`

checkpoint presence/age + last serialize outcome

```text
daimon status [--project PROJECT] [--json] [--suppressed]
```

| argumento | valor | por defecto | descripción |
| --- | --- | --- | --- |
| `--project` | `PROJECT` |  | project directory to check (default: DAIMON_PROJECT_DIR, then cwd) |
| `--json` |  |  | machine-readable output |
| `--suppressed` |  |  | list items withheld from the briefing as resolved (#103) |

**Ejemplos**

```text
daimon status
daimon status --project . --json
```

## `daimon stats`

local usage + capture aggregates (#54): nothing is transmitted; sharing the output is a deliberate paste

```text
daimon stats [--json]
```

| argumento | valor | por defecto | descripción |
| --- | --- | --- | --- |
| `--json` |  |  | machine-readable output |

## `daimon log`

append a freeform timeline event (zero-LLM) to this project's event log (#102)

```text
daimon log --text TEXT [--kind KIND] [--status STATUS] [--project PROJECT]
```

| argumento | valor | por defecto | descripción |
| --- | --- | --- | --- |
| `--text` | `TEXT` |  | what happened (obligatorio) |
| `--kind` | `KIND` | `note` | event kind (default: note) |
| `--status` | `STATUS` |  | optional free-form status |
| `--project` | `PROJECT` |  | project directory (default: DAIMON_PROJECT_DIR, then cwd) |

## `daimon loops`

list open, briefable loop items with ids for this project (#480): the read counterpart to daimon resolve's write path

```text
daimon loops [--project PROJECT] [--stale] <command>
```

| comando | qué hace |
| --- | --- |
| [`add`](#daimon-loops-add) | open one loop now, mid-session: it shows in the next brief and `daimon loops` before any serialize and joins the checkpoint at the next write |
| [`block`](#daimon-loops-block) | say what an owed loop (o-...) or an accepted request (q-...) waits on, or clear it: the blocker shows in `request inbox`, the owed panel and the requester's next brief |

| argumento | valor | por defecto | descripción |
| --- | --- | --- | --- |
| `--project` | `PROJECT` |  | project directory (default: DAIMON_PROJECT_DIR, then cwd) |
| `--stale` |  |  | list only the carried items past the staleness budget, the set the briefing may drop |

**Ejemplos**

```text
daimon loops
daimon loops --stale
daimon loops --project .
```

### `daimon loops add`

open one loop now, mid-session: it shows in the next brief and `daimon loops` before any serialize and joins the checkpoint at the next write

```text
daimon loops add text [--parent PARENT] [--blocked-by ID] [--session SESSION] [--by agent] [--json] [--project PROJECT]
```

| argumento | valor | por defecto | descripción |
| --- | --- | --- | --- |
| `text` |  |  | the work still owed: one line, up to 500 characters |
| `--parent` | `PARENT` |  | what this step belongs to: a request id (q-...) this project accepted and still owes, or a live loop id (o-...) |
| `--blocked-by` | `ID` |  | what this loop waits on: a request id (q-...) this project knows, a live loop id (o-...) or a decision id (r-.../a-...); repeat for several. A request releases it when it is done |
| `--session` | `SESSION` |  | the opening session's id (optional) |
| `--by` | `agent` |  | write the row at the agent tier even at a terminal |
| `--json` |  |  | machine-readable output |
| `--project` | `PROJECT` |  | project directory (default: DAIMON_PROJECT_DIR, then cwd) |

**Ejemplos**

```text
daimon loops add "wire the retry into the uploader" --by agent
daimon loops add "..." --json
```

### `daimon loops block`

say what an owed loop (o-...) or an accepted request (q-...) waits on, or clear it: the blocker shows in `request inbox`, the owed panel and the requester's next brief

```text
daimon loops block target [--blocked-by ID] [--clear] [--by agent] [--json] [--project PROJECT]
```

| argumento | valor | por defecto | descripción |
| --- | --- | --- | --- |
| `target` |  |  | the loop id (o-...) or request id (q-...) that waits; a request must be one this project accepted and still owes |
| `--blocked-by` | `ID` |  | what it waits on: a request id (q-...) this project knows, a live loop id (o-...) or a decision id (r-.../a-...); repeat for several. Replaces any earlier statement |
| `--clear` |  |  | say it waits on nothing |
| `--by` | `agent` |  | write the row at the agent tier even at a terminal |
| `--json` |  |  | machine-readable output |
| `--project` | `PROJECT` |  | project directory (default: DAIMON_PROJECT_DIR, then cwd) |

**Ejemplos**

```text
  daimon loops block q-81560f0954c7 --blocked-by q-a6c788474f92
  daimon loops block q-81560f0954c7 --blocked-by o-3f8a2c --blocked-by o-91b0d4
  daimon loops block o-3f8a2c --clear
An event with no id (a signature, a deploy) is a loop: `daimon loops add "handsal founding signed"`, block on it, and resolve it when it happens.
```

## `daimon projects`

list every project daimon has a checkpoint for

```text
daimon projects [--project PROJECT] [--json]
```

| argumento | valor | por defecto | descripción |
| --- | --- | --- | --- |
| `--project` | `PROJECT` |  | project directory the current-project mark is computed against (default: DAIMON_PROJECT_DIR, then cwd) |
| `--json` |  |  | machine-readable output |

**Ejemplos**

```text
daimon projects
daimon projects --json
```

## `daimon slug`

take the path literally and print the checkpoint directory name daimon derives from it

Takes the input literally and prints the checkpoint directory name daimon derives from that exact string; for the bucket a directory uses, run `daimon status --project <path> --json` and read `identity`. Read-only: no store, config, or ledger access.

```text
daimon slug path
```

| argumento | valor | por defecto | descripción |
| --- | --- | --- | --- |
| `path` |  |  | project path, taken literally (not resolved) |

**Ejemplos**

```text
daimon slug /Users/x/my.proj
daimon slug -- -Users-x        # '--' escapes a path starting with '-'
```

## `daimon bucket`

maintain the checkpoint bucket this project reads and writes

```text
daimon bucket <command>
```

| comando | qué hace |
| --- | --- |
| [`migrate`](#daimon-bucket-migrate) | move a bucket written before 0.42.0 into the one daimon reads |
| [`merge`](#daimon-bucket-merge) | fold one bucket into another, once (a worktree or ghost bucket) |
| [`doctor`](#daimon-bucket-doctor) | survey the buckets: dangling, unstamped, shared, empty, worktree |
| [`stamp`](#daimon-bucket-stamp) | record where each bucket's project lives, before a move |
| [`adopt`](#daimon-bucket-adopt) | bind one bucket to the folder its project lives in now |
| [`remap`](#daimon-bucket-remap) | move every bucket under one folder to the same place under another |

### `daimon bucket migrate`

move a bucket written before 0.42.0 into the one daimon reads

Move the bucket a pre-0.42.0 daimon wrote for this project into the bucket this daimon reads. Affects a project whose path carries a symlink component, or one below a git toplevel: before 0.42.0 the library slugged the literal path. A pointer already in the current bucket is never removed or displaced. Safe to run twice: a second run over an unchanged state writes nothing new and returns the code matching the state it finds.

```text
daimon bucket migrate [--project PROJECT] [--dry-run] [--json]
```

| argumento | valor | por defecto | descripción |
| --- | --- | --- | --- |
| `--project` | `PROJECT` |  | project directory (default: DAIMON_PROJECT_DIR, then cwd) |
| `--dry-run` |  |  | print the plan and write nothing |
| `--json` |  |  | machine-readable output |

**Ejemplos**

```text
daimon bucket migrate
daimon bucket migrate --project /tmp/my-repo --dry-run
```

### `daimon bucket merge`

fold one bucket into another, once (a worktree or ghost bucket)

Fold the bucket named by --from into the bucket named by --into: ledger lines the target lacks are appended, the newest session of --from becomes the target's latest when it is newer, and --from is removed with an alias recorded so readers follow it. Pointers that fit no slot are dropped and listed (the flat session files still hold them). Refused while --from's recorded root still exists on disk or is not recorded, unless --force. Dry run by default. Human-only, and refused on a tenant-scoped home.

```text
daimon bucket merge --from BUCKET --into BUCKET [--apply] [--force] [--json]
```

| argumento | valor | por defecto | descripción |
| --- | --- | --- | --- |
| `--from` | `BUCKET` |  | the bucket to fold away (its directory name under checkpoints/) (obligatorio) |
| `--into` | `BUCKET` |  | the bucket that keeps the history (must exist) (obligatorio) |
| `--apply` |  |  | write the merge (default: print the plan only) |
| `--force` |  |  | merge even though --from's recorded root still exists, or it has none (nothing then proves its project is gone) |
| `--json` |  |  | machine-readable output |

**Ejemplos**

```text
  daimon bucket merge --from=-Users-me-repo-wt --into=-Users-me-repo
  daimon bucket merge --from=OLD --into=MAIN --apply
Bucket names usually start with '-', so write --from=NAME.
```

### `daimon bucket doctor`

survey the buckets: dangling, unstamped, shared, empty, worktree

Read-only survey of every bucket: recorded roots that no longer exist, buckets with no root, two buckets with one root, empty and ghost buckets, worktree-looking roots, buckets left by an unfinished merge, identity records that disagree. With --path, also lists dangling buckets whose recorded origin URL or root commit match that folder (evidence, not proof). Bucket names are printed only to a terminal, counts otherwise. Human-only, and refused on a tenant-scoped home.

```text
daimon bucket doctor [--path PATH] [--json]
```

| argumento | valor | por defecto | descripción |
| --- | --- | --- | --- |
| `--path` | `PATH` |  | a project folder to look for old buckets of |
| `--json` |  |  | machine-readable output |

**Ejemplos**

```text
daimon bucket doctor
daimon bucket doctor --path .
```

### `daimon bucket stamp`

record where each bucket's project lives, before a move

Give every stamped bucket an identity record (origin URL without credentials, root commit, folder name) and stamp an unstamped bucket with its folder when exactly one repository under a --scan directory has that bucket's name; two matches refuse. Run it on the OLD machine, before copying the store. Dry run by default. Signed checkpoints are never touched. Human-only, and refused on a tenant-scoped home.

```text
daimon bucket stamp [--scan DIR] [--apply] [--json]
```

| argumento | valor | por defecto | descripción |
| --- | --- | --- | --- |
| `--scan` | `DIR` |  | a folder to look for repositories in (repeatable) |
| `--apply` |  |  | write the stamps (default: print the plan only) |
| `--json` |  |  | machine-readable output |

**Ejemplos**

```text
daimon bucket stamp --scan ~/code
daimon bucket stamp --scan ~/code --scan ~/work --apply
```

### `daimon bucket adopt`

bind one bucket to the folder its project lives in now

Rewrite the recorded root of ONE bucket to a folder, after a project moved and `remap` does not cover it. The bucket keeps its name and every signed file; its old root is kept in its identity history. Refused when the folder is not a directory, when another bucket already records it (fold that one with `bucket merge` first), when the bucket's recorded root still exists (a clone) unless --force, and when its identity record cannot be read. Dry run by default. Human-only, and refused on a tenant-scoped home.

```text
daimon bucket adopt --bucket BUCKET --path DIR [--apply] [--force] [--json]
```

| argumento | valor | por defecto | descripción |
| --- | --- | --- | --- |
| `--bucket` | `BUCKET` |  | the bucket to rebind (its directory name under checkpoints/) (obligatorio) |
| `--path` | `DIR` |  | the folder the project lives in now (must exist) (obligatorio) |
| `--apply` |  |  | write the rebind (default: print the plan only) |
| `--force` |  |  | rebind even though the bucket's recorded root still exists |
| `--json` |  |  | machine-readable output |

**Ejemplos**

```text
  daimon bucket adopt --bucket=-Users-me-old --path ~/code/new
  daimon bucket adopt --bucket=NAME --path . --apply
Bucket names usually start with '-', so write --bucket=NAME.
```

### `daimon bucket remap`

move every bucket under one folder to the same place under another

After a folder or username change, rewrite the recorded root of every bucket under --from to the same place under --to. Matching stops at a separator, so /Users/a never matches /Users/abc. A bucket whose new folder does not exist yet (a project not cloned here) is skipped and listed; one whose new folder already belongs to another bucket is skipped and listed with the `bucket merge` that folds them; one whose old root still exists (a clone kept) is skipped unless --force. Refused for the filesystem root, a bare drive, a relative --to or a --to inside --from. Safe to run twice. Dry run by default. Human-only, and refused on a tenant-scoped home.

```text
daimon bucket remap --from DIR --to DIR [--apply] [--force] [--json]
```

| argumento | valor | por defecto | descripción |
| --- | --- | --- | --- |
| `--from` | `DIR` |  | the folder the projects used to live under (obligatorio) |
| `--to` | `DIR` |  | the folder they live under now (obligatorio) |
| `--apply` |  |  | write the rebinds (default: print the plan only) |
| `--force` |  |  | also move a bucket whose old root still exists on disk |
| `--json` |  |  | machine-readable output |

**Ejemplos**

```text
daimon bucket remap --from /Users/alice --to /Users/bob
daimon bucket remap --from C:\Users\a --to C:\Users\b --apply
```

## `daimon ledger`

look after a bucket ledger file (#1132)

```text
daimon ledger <command>
```

| comando | qué hace |
| --- | --- |
| [`repair`](#daimon-ledger-repair) | rejoin split rows, move torn and garbage lines to &lt;name&gt;.quarantined-lines, and re-run forget over the ledger |

**Ejemplos**

```text
daimon ledger repair trust --dry-run
daimon ledger repair events
```

### `daimon ledger repair`

rejoin split rows, move torn and garbage lines to &lt;name&gt;.quarantined-lines, and re-run forget over the ledger

```text
daimon ledger repair name [--project PROJECT] [--dry-run]
```

| argumento | valor | por defecto | descripción |
| --- | --- | --- | --- |
| `name` |  |  | a ledger: events, refutations, amendments, requests, verification, worldcheck-outcomes, forget-hits, relations, trust, request_policy_tombstones, peers-inbound |
| `--project` | `PROJECT` |  | project directory (default: DAIMON_PROJECT_DIR, then cwd) |
| `--dry-run` |  |  | report what would change and write nothing |

## `daimon team`

shared team memory: sidecar repo init/sync/status (#113)

```text
daimon team <command>
```

| comando | qué hace |
| --- | --- |
| [`init`](#daimon-team-init) | clone the private team sidecar repo (empty remote OK) |
| [`sync`](#daimon-team-sync) | commit+push own checkpoints; fetch teammates' only on remote change (ls-remote gate) |
| [`status`](#daimon-team-status) | per-remote freshness, own unpushed count, authors seen |

**Ejemplos**

```text
daimon team init git@github.com:org/team-memory.git
daimon team sync
daimon team status
```

### `daimon team init`

clone the private team sidecar repo (empty remote OK)

```text
daimon team init remote_url
```

| argumento | valor | por defecto | descripción |
| --- | --- | --- | --- |
| `remote_url` |  |  | git remote URL of the PRIVATE team repo |

### `daimon team sync`

commit+push own checkpoints; fetch teammates' only on remote change (ls-remote gate)

```text
daimon team sync [--project PROJECT] [--apply-forget]
```

| argumento | valor | por defecto | descripción |
| --- | --- | --- | --- |
| `--project` | `PROJECT` |  | accepted for CLI symmetry; sync is currently project-agnostic (all own checkpoints sync regardless of project) |
| `--apply-forget` |  |  | also rewrite THIS machine's checkpoints under teammates' forget tombstones (#600). Requires DAIMON_TEAM_APPLY_FORGET=1; typed only: the SessionStart hook spawns a bare sync, so this can never delete your belief state unattended. Without the standing consent, refuses at rc 2 before syncing anything |

### `daimon team status`

per-remote freshness, own unpushed count, authors seen

```text
daimon team status [--json]
```

| argumento | valor | por defecto | descripción |
| --- | --- | --- | --- |
| `--json` |  |  | machine-readable output |
