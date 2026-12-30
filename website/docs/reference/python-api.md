---
sidebar_position: 7
description: "What a host process can call: rulings from a host, the stability promise, the sealed git surface and the briefing readers."
---

# Python API

A host process that embeds daimon calls the library directly. This page lists the calls it can rely on.

## Rulings from a host process

The CLI mints two channels only: `cli-tty` (an interactive terminal) and `cli-agent` (`--by agent`). It never grows a flag for the other two human channels, `ui` and `signed`, because a flag an agent could pass from a shell would be a self-declared human channel. Those two exist for a host process that holds the authority itself, an operator it verified out of band, and they are written through the library, in process:

- `daimon_briefing.refutations.ratify(refutation_id, channel="signed", note="...", project_dir=...)` activates a proposed ruling. `channel` is the channel the host observed, one of `ui` or `signed`; any other name is refused. Cite the proof of the operator's action in the ruling's evidence (`url:`, or `receipt:` once the signature exists). The optional `check_sha256=` pins the check body the operator saw, the way the rule-text key does; a ruling with no check activates with it empty. A ruling that carries a check activates only through a ratify call that passes the pin of the check it displayed; an in-process revise from a human channel that supplies a new check arms it as given, so the host owns that confirmation.
- `daimon_briefing.refutations.listing(states={"active"}, polarity="ruling", project_dir=...)` and `daimon_briefing.briefing.active_rulings(project_dir)` read the active set, each row with `subject`, `scope`, `anchors`, `activation_channel`, `evidence`, and the rule text itself. `anchors` are free strings set with `ruling propose --anchor`; a host that enforces per message matches on them and decides what happens itself.
- These two readers now differ. `listing` stays scoped to this project's own bucket, and only its rows feed the check manifest a host hook reads, so a check never arms twice under the same project. `active_rulings` is the merged view a briefing renders: this project's own rows plus every active ruling from a layer above it, layers first, own wins on a shared id, an inherited request-for-a-policy row dropped rather than rendered, and each layer row tagged `inherited_from` with the absolute directory it came from. `daimon ruling list --inherited` is the CLI form of that merged read: without the flag it stays own-bucket only, and with it the layer rows are appended after this project's own, each one carrying `inherited_from` in `--json` too; a project's own row never carries that key at all.
- `daimon_briefing.briefing.rulings_read(project_dir)` is the sibling a host reads when an empty answer is not enough: `active_rulings` always returns a plain list and folds every failure into an empty one, so a project that was never identified, a mis-resolved path, an unreadable ledger, and a project with genuinely no rulings all read exactly the same. `rulings_read` never raises and always returns one of four `state` values alongside the same `rows` and the `path` it resolved to: `"unresolved"` (the ledger path itself could not be worked out at all, a config problem, `path` is None here and only here), `"no-bucket"` (the path resolved, but nothing has ever been written from this project), `"unreadable"` (the bucket exists but the ledger could not be read), or `"read"` (a normal read, including a clean empty bucket). `active_rulings` is built on top of it, never raises either, and cannot drift from it.

The record renders as `ratified (signed)` or `ratified (ui)`, never as human-ratified without the tier. Nothing local is unforgeable: a caller with machine access can drive a UI or allocate a terminal. What the channel earns is provenance, not proof; forgery costs deliberate impersonation instead of one word, and the channel stays auditable afterwards.

In the two calls above, and in the refutation, request, amendment and relation ledger helpers behind them, `project_dir` is resolved the same way the CLI resolves `--project`: made absolute, symlinks collapsed, then normalized to the git toplevel. A host standing in a subdirectory of a repository therefore reads the same bucket the CLI reads from the repository root. `daimon_briefing.config.resolve_project_dir(path)` is the public function that returns the directory a path routes to. The checkpoint store resolves the same way, at every public entry point that takes a `project_dir`, so a checkpoint and a ruling written from the same directory in the same process land in one bucket. `daimon_briefing.store.project_bucket(path)` returns the bucket name the store will use, for a host that wants to check before it writes. The one function that stays literal is `store.project_slug`, the character transform `daimon slug` prints, which has to answer for a path daimon has never seen.

### What a host can rely on

daimon is pre-1.0. A release that breaks something described here arrives as a **minor** version bump, not a major one, so the version number alone will not warn you. Read that sentence twice if you are used to the usual meaning of a minor release.

Stability is not the promise we can keep at this stage. Visibility is. Any change to the calls above, to the accepted channel names, to the rendered activation strings, or to the row fields listed below ships as a breaking commit, which means it appears under `### ⚠ BREAKING CHANGES` in `CHANGELOG.md` with prose saying what moved and what to do about it.

So: pin an exact version, and read that section of `CHANGELOG.md` before you move to a new one.

The row fields a host reads are the record id, its state, subject, scope, anchors, the rendered activation and the channel it arrived through, the evidence list, and the rule text. Both readers above return the same set.

Deliberately not covered: the order rows come back in, the wording of diagnostics and log lines, the message text of a raised error (match on the exception type instead), and anything not named on this page. Importable is not the same as documented.

### Which module paths are import-stable

A module path is import-stable when `import daimon_briefing.<name>` keeps working across releases. These modules are: `amendments`, `api`, `briefing`, `bucket_tools`, `channels`, `checks`, `checks_host`, `checks_runtime`, `cli`, `config`, `forget`, `hostgit`, `identity`, `ids`, `ledger`, `marks`, `normalize`, `peer_messages`, `peer_reports`, `pending`, `recall`, `recall_telemetry`, `refutations`, `requests`, `serializer`, `store`, `surfaces`, `testing`, `transcript`, `trust` and `view`. A module in this list that grows too large becomes a package of the same name and keeps defining every name it defines today, so `requests.recipient_join` stays a function defined in `requests`, which matters to a host that patches it in its tests. A stable path never turns into an alias of another module. Every other module under `daimon_briefing` may move or change its name in any minor release, without an alias, and the release notes list the old and the new path. The names inside a stable module are covered only by the rules above: a name not described on this page can change in a minor release, and the change is announced as a breaking commit only when this page describes it.

## Owed loops

`api.open_loop(project, text, parent=None, blocked_by=None, session=None)` opens one loop mid-session at the agent tier and returns `Opened(loop_id, already_open)`. A loop opened this way is owed work: the carry never drops it for age, never counts it against `DAIMON_CARRY_MAX` and never folds it into a look-alike, until a closing row exists. The bound is at the door instead: `LoopCapReached` is raised when the project already owes `DAIMON_CARRY_MAX` loops.

`api.block_loop(project, loop_id, blocked_by)` says what a loop, or a request this project accepted and still owes (`q-...`), waits on: a request id (`q-...`) the project knows, a live loop id (`o-...`) or a decision id waiting in its queue. The last statement wins, an empty list clears it, and `LoopBlockerRefused` names an id the door will not take (unknown, the loop itself, a cycle, more than eight). It is one agent-tier row of its own and closes nothing. For a request it also records one `replied` note naming the blockers, only when the set changed.

`api.loops(project)` is the read: a tuple of `LoopRow(loop_id, state, text, opened_at, closed_at, opened_tier, parent, blocked_by)`, oldest first, for that project's own bucket only. `state` is derived at read and never stored:

| state | meaning |
|---|---|
| `ready` | open, nothing blocks it |
| `blocked` | a blocker is not released, or no longer resolves |
| `claimed` | an agent said it is done and nobody has verified it |
| `done` | a closing row stands for it |
| `dropped` | opened, not closed, and no longer in the latest checkpoint |
| `cycle` | its blockers lead back to it (a hand-edited ledger) |

Each `Blocker(id, kind, state, tier)` has a `kind` of `request`, `loop` or `decision`. A request releases the loop when it is `done`, not when it is `accepted`. `text` is None for a loop the reader may not see, and a forgotten loop is not listed. `LoopsUnreadable` is raised when the events ledger cannot be read, never an empty tuple. There is no MCP tool for loops.

## Ruling checks

`api.ruling_checks(project_dir=None)` says what each ruling's check did in a project: which rulings carry a check, whether it is armed, what each host delivers for it, and how often it ran in the firing log. It returns `RulingChecks(log_state, window_since, rows, machine_hooks, counted_since, since_complete)`, and `rows` is a tuple of `RulingCheckRow`, one per ruling and host:

`RulingCheckRow(ruling_id, host, lifecycle, intent, mode, fired, clean, violation, unresolved, other, denied, last_fired, inherited_from, since_fired, since_clean, since_violation, since_unresolved, since_denied)`

The rows cover every ruling of the project that carries a check, in any lifecycle, times every host daimon has a profile for (a host that cannot deliver the check is an explicit `unsupported` row), plus the rulings a layer above the project holds that carry a check, in any lifecycle: a layer ruling that was retired keeps its row, marked `disarmed` with its `inherited_from` and the firings it logged. If the project has an active copy of the same ruling, its own row wins. A host the log names for a ruling but that has no profile gets one extra row with the mode `unknown`, so its counts are shown rather than dropped.

| Field | Values |
|---|---|
| `log_state` | `read`, or `absent` when no hook ever wrote the log (the rows are still listed, with zero counts) |
| `lifecycle` | `armed`, `disarmed`, `proposed` |
| `intent` | `enforce`, `warn`, `record-only` (anything else reads as `record-only`) |
| `mode` | what that host delivers now for the intent: `unsupported`, `record-only`, `warn`, `enforce`; or `unknown` for a host seen in the log with no profile |

`fired` counts every logged row. `clean`, `violation` and `unresolved` count the three outcomes, `other` counts rows with an outcome outside those three (`fired - clean - violation - unresolved`), and `denied` counts the rows where the hook told the host to block. `denied` is a subset signal, not a count of rules honoured. `last_fired` is the greatest stamp, or `""`. `inherited_from` is `""` for the project's own ruling and the layer directory for an inherited one; the log carries no project, so an inherited row's counts are layer-wide. `machine_hooks` is `(host, last_ts)` per host for log rows that name no ruling. They show that a hook ran on this machine and say nothing about any check.

Read the numbers for what they are:

- The counts without a prefix are a window. The firing log is capped (trimmed to its last 64 KiB once it passes 256 KiB), each of those counts starts at `window_since`, and a consumer should show that stamp next to the counts. `window_since` is `""` when the log is absent or holds no stamped row.
- They are reported, not proven. The log is a plain file that any process of the same user can append to. Do not present a count as proof that a rule was kept.
- `since_fired`, `since_clean`, `since_violation`, `since_unresolved` and `since_denied` also include the rows the cap dropped: the trim folds them into a counter beside the log before they are gone. They start at `counted_since`, the first stamp that counter ever folded (`window_since` while there is no counter), never the day a ruling was made. Rows dropped before the counter existed are not in them. A host that only the counter remembers still gets its row, with zero window counts.
- They are a lower bound and can dip for a moment during a trim. `since_complete` is `False` when rows are known to be missing from them (an older installed hook cut the log, a trim stopped before counting, the log was removed), when rows may be missing (the counter is full and rows went to its overflow), or when a trim ran during the read. `True` is not proof that nothing is missing. Show `counted_since` next to these counts, and say so when `since_complete` is `False`.
- `fired == 0` says nothing ran in the window. It never means the rule was kept. A row can only fire while its `lifecycle` is `armed` and its `mode` is not `unsupported`, and a disarmed row keeps the counts it logged before it was disarmed.
- The hosts are an open set. A new profile adds rows, so do not assume a fixed list.
- Only ids and counts come back, never ruling text.

`RulingChecksUnreadable` is raised when the firing log or a ruling ledger cannot be read, never zero counts for either. A counter that exists and cannot be read, or that a newer daimon wrote, raises it too. A refused checkout raises `ProjectRefused` like the other project readers. There is no separate format number. A new field is appended after the existing ones with a default, in an ordinary release, so read fields by name and never unpack a row by position. Any other change to these names, fields or code values ships as a breaking commit, and a host pins an exact release. There is no MCP tool for it. `daimon ruling checks --json` is a view of the same rows.

## Decisions from a host

A host that shows a request to a person, waits, and then records the person's decision can say "only if the request is still as I showed it". `daimon_briefing.requests.accept`, `reject`, `needs_info`, `suppress` and `done` take an optional keyword-only `expected_version`: the `updated_event_id` the host read on the record (from `join`, `listing`, `inbox`, or `request list|inbox --json`). Read it fresh when you display the request and pass back exactly that string. It is the id of the last row that moved the request, so it also changes when an agent files a completion claim, when a reply lands, or when a second needs-info replaces the first note, none of which change the state or the revision.

```python
from daimon_briefing import requests

try:
    event_id = requests.needs_info(
        request_id, channel="ui", note="which branch?",
        project_dir=project, expected_version=record["updated_event_id"])
except requests.RequestMoved as moved:
    # nothing was written: show moved.current_state and ask again
    ...
```

- `RequestMoved` is a subclass of `RequestError`, so an existing `except RequestError` still catches it. It carries `request_id`, `expected_version`, `current_version`, `current_state` and `current_revision`; branch on the class and these fields, never on the message.
- A pin that is not an event id (32 lowercase hex) is a plain `RequestError`. A request whose last change predates event ids has no version, and a pin on it is refused with a plain `RequestError`. Both write nothing.
- A request the project cannot resolve at all (the ask does not exist, or a ledger that would hold it cannot be read) refuses a pinned decision. That includes a person deciding from a project that is neither sender nor recipient: the version is read through the sender's ledger.
- The pin is stored on the decision row as `expected_version`. When daimon folds the ledger it applies the row only if the request, folded in order just before it, has that version. Otherwise the row is ignored with the reason `expectation_moved`. This holds whichever project's ledger holds the row, in whatever order the files are read, and for a row written through `requests.append`.
- Calling without a pin behaves as it always has.

A call that returns has written a row. It does not say the row took effect: a decision that passed the check and then lost a race with a change from another project's ledger is on the ledger but ignored. After a write, read the effect for the returned event id and treat anything but `landed` as not recorded:

```python
record = requests.recipient_join(project_dir=project)[request_id]
effect = record["row_effects"][event_id]   # {"effect": "landed"|"ignored"|..., "reason": ...}
```

`requests.effect_line(request_id, effect)` words it for a person. A build older than this change ignores the field, so on a synced home shared with an older build the check at write time is the only protection on that machine. A host that passes `expected_version` to an older daimon gets a `TypeError` for the unknown keyword.

## Amendment decisions from a host

A host that shows an amendment to a person and records the answer can say "only if it is still as I showed it". `daimon_briefing.amendments.ratify` and `reject` take an optional keyword-only `expected_version`: the `history_count` the host read on the record (from `amendments.get`, `records`, or `daimon amend list --json`). It is a positive integer and it grows by one with every row recorded on the amendment that changes it, a mechanical verification included. A human decision the fold ignores (see below) does not move it.

```python
from daimon_briefing import amendments

try:
    amendments.reject(
        amendment_id, channel="ui", note="not what happened",
        project_dir=project, expected_version=record["history_count"])
except amendments.AmendmentMoved as moved:
    # nothing was written: show moved.current_state and ask again
    ...
except amendments.AmendmentClosed as closed:
    # already ratified or rejected: nothing to do
    ...
```

- Both checks run before the row is written (once up front and once under the ledger lock, on a fresh read), so a caller that loses a race gets the typed error and nothing is written. The ledger itself holds the same rule: the pin is stored on the decision row as `expected_version`, and when daimon folds the ledger it applies a ratify or reject only if the amendment is still a candidate or verified one and, for a pinned row, still at that version. A row that lost a race, or that another writer appended directly, is kept and ignored, so a late decision never reopens a closed amendment.
- `AmendmentMoved` carries `amendment_id`, `expected_version`, `current_version` and `current_state`. `AmendmentClosed` carries `amendment_id` and `current_state`. Both are subclasses of `AmendmentError`, so an existing `except AmendmentError` still catches them. Branch on the class and these fields, never on the message.
- `reject` refuses an amendment that is not a candidate or verified one, as `ratify` always did: a ratified or already rejected amendment is refused with `AmendmentClosed`. Before this, a reject on a ratified amendment moved it to rejected.
- A pin that is not a positive integer is a plain `AmendmentError`. Calling without a pin applies the state check only.
- A call that returns has written a row. `amendments.row_effect(record, event_id)` says whether it counted: `{"effect": "landed"}` or `{"effect": "ignored", "reason": "expectation_moved" | "record_closed"}`, read from the `row_effects` of a freshly read record. The event id of a decision is on its ledger row (`daimon amend list --json`).
- `ratify_many` and `reject_many` (what `daimon amend ratify|reject` call) validate every id first and check each row under the lock too. They take no pin.

### The same pin on relations, trust and refutations

`relations.confirm`, `reject` and `retract`, `trust.confirm`, `dismiss` and `release`, and `refutations.ratify`, `overturn` and `retire` take the same optional keyword-only `expected_version`: the `history_count` the host read on the record. The rules are the ones above, with each ledger's own states:

- Each ledger writes its allowed human transitions as one table next to its states (`HUMAN_TRANSITIONS` in `relations`, `trust`, `refutations` and `amendments`). The fold and the early check both read that table, and a decision row that a table does not allow, or that is pinned to another version, is kept and ignored. `row_effect(record, event_id)` reports it the same way.
- A person may still reverse a relation decision (confirm after reject, reject after confirm); what a relation refuses is any decision on a retracted relation, until a fresh proposal revives it. Trust takes confirm and dismiss on a candidate and release on an active quarantine. Refutations take ratify and overturn on a candidate or an active record, and an active ruling needs a pending revision for a ratify to do anything.
- The errors are `RelationMoved` and `RelationClosed`, `TrustMoved` and `TrustClosed`, `RefutationMoved` and `RefutationClosed`, each a subclass of its module's error (`RelationError`, `TrustError`, `RefutationError`). `Moved` carries `record_id`, `expected_version`, `current_version` and `current_state`; `Closed` carries `record_id` and `current_state`. Branch on the class and the fields, never on the message.
- One rule for all four ledgers, written once in `verdicts.settle`: a human decision that counts raises `history_count` by one, and an ignored one leaves it where it was. A stale decision never changes the version a later reader pins to. (On amendments, relations and trust an ignored row used to count; it no longer does, so a version read before an upgrade can differ from the same record read after it, and a pin on it is refused as moved.)
- Two more human decisions take the pin: `refutations.revise(..., ratified=True)` on a human channel (which includes a human revising an active ruling), and `trust.propose(...)` on a human channel reopening a dismissed or released quarantine as active. Pass the `history_count` you read on the record; `RefutationMoved` or `TrustMoved` is raised before anything is written, and again under the ledger lock. The pin is stored on the row only for these calls, and the fold ignores a pinned row whose record has moved, with the reason `expectation_moved`, so it neither edits nor activates. A call without a version behaves as before.
- A pin only means something where there is a decision over a version. `revise` without activation (an agent channel, or a human without `ratified`) and `propose` on a value that has no record yet, or from an agent channel, have none, so passing `expected_version` there raises `RefutationError` or `TrustError` and writes nothing, instead of ignoring the pin.

## Recall by session

`api.recall_by_session(session_ids)` says how recall served each of a list of session ids. The id is the string your host gave `daimon recall-inject --session`, from its prompt hook or by running the command itself. `daimon brief`, `daimon recall` and `daimon serialize --session` record no session id in this log, so a session served only by those is absent. The call reads the recall delivery log and returns `RecallBySession(log_state, earliest_ts, sessions, invalid, invalid_count, retention_days)`. `sessions` maps each id (cleaned: whitespace stripped, duplicates collapsed, input order) to:

`SessionRecall(injections, items_pushed, pulls, pulls_empty, items_pulled, first_ts, last_ts, project)`

| Field | Meaning |
|---|---|
| `injections` | recall pushes that delivered at least one item into the session |
| `items_pushed` | items delivered by those pushes |
| `pulls` | recall searches the session made that were attributed to it |
| `pulls_empty` | of those, searches that returned no item |
| `items_pulled` | items returned by those searches |
| `first_ts`, `last_ts` | first and last recorded event, `YYYY-MM-DDTHH:MM:SSZ` UTC, `""` when no stamp is readable |
| `project` | the project slug daimon resolved for the live session, or `None` for rows written before daimon recorded it |

An id with no recorded push is not a key, so a missing life never reads as zero. A session where recall ran and delivered nothing is present, with zero counts and its stamps. A session that only searched is absent: a search is never attributed to a session daimon did not push to. Ids that are not valid session ids (letters, digits, `.`, `_`, `:`, `-`, at most 128) are not looked up: `invalid` holds the first 100 of them and `invalid_count` the total. A bare string raises `TypeError`, and an empty list is a valid probe for `log_state` and `earliest_ts`.

| `log_state` | Meaning |
|---|---|
| `read` | every line of the log parsed |
| `degraded` | some lines are torn or unparseable; the rows that parse are served |
| `absent` | there is no log |

Read the numbers for what they are:

- They are lower bounds. Events are counted at one-second resolution, so two searches in the same second through the same surface count once, and a failed write leaves no row.
- They are reported, not proven. The log is a plain file, and the session id of a search is supplied by the agent.
- The log keeps about `retention_days` of rows (a trim runs with 14 days of slack), and `earliest_ts` is its oldest stamp. It moves forward between calls, so never cache it. A missing id means "no recorded delivery" only for a life that began at or after `earliest_ts`. For a life that began before it the answer is "cannot tell", and a present id has counts cut short.
- The read is of this process's log directory. If your hooks write under another `DAIMON_LOG_DIR` (a sandbox, another home), the answer is `absent` or has no keys.
- `project` is derived from a local path, so it can hold a user name.
- No recall text, query text or item id is returned.

`RecallBySessionError` (a `RuntimeError`) carries `.code`: `tenant_scoped` when the process has `DAIMON_TENANT_SCOPED` set, refused before anything is read because the log has no tenant isolation, or `unreadable` when the log cannot be read. Neither is an empty result. There is no format number: a change to these names or codes ships as a breaking commit, and a host pins an exact release.

## Reading a briefing

`api.render_briefing(project_dir, now=None, loops_pointer=False)` returns the text `daimon_brief` returns over MCP: the baton, a format-version warning, the standing rulings, the decision count, the four request panels, the body and the withheld trailer, from the same composer `daimon brief` uses. It returns a `RenderedBriefing(text, state, notes, ..., printed)` and never raises; a failure is the `unavailable` state. The panels belong to the project the process runs in (`DAIMON_PROJECT_DIR`, else the working directory): a path of any other project shows none and marks nothing as seen, and the `(N elsewhere)` part of the decision count appears only when `DAIMON_MODEL_CROSS_PROJECT` is set. The render is always the deterministic one, whatever `DAIMON_LLM_BRIEFING` says.

Reading is not free of bookkeeping here. A host API has no later seam, so the return is the delivery boundary: `render_briefing` marks the request and decision cards its text printed whole as seen by their senders (a `surfaced` row in this project's own ledger), and records the world-evidence rows it ran when `DAIMON_WORLDCHECK` is on. A card the byte budget collapsed to a count is not marked. `api.preview_briefing` takes the same arguments, returns the same text and `printed` cards and writes nothing, for a caller that reads a briefing without handing it to an agent. `api.briefing_text` is the text of `render_briefing`, so it marks cards too.

`api.parse_briefing(text)` reads a briefing back (`api.BRIEFING_FORMAT` is its version, 9). Besides `header`, `standing_rulings`, `items`, `warnings` and `handoff`, it returns the request furniture, each field `None` when the text has no such section:

| Field | What it holds |
|---|---|
| `requests`, `verdicts`, `owed`, `overdue` | A `Panel` each: `cards` (a `PanelCard` with the `request_id`, the card `line` and its indented `detail` lines), `more` (the `(+N more …)` count), `cut` (cards a collapsed panel lost to the budget) and `lines` (every line of the block). |
| `decisions` | A `DecisionCount(here, elsewhere)`. |
| `withheld` | A `Withheld(resolved, quarantined)`. |
| `peers` | A `PeerCount(taken, held)` from the peers line (format 7). |
| `drift` | A `Drift(items)` with one `DriftItem(state, text, anchor)` per anchored item whose code changed (`state` is `gone` or `changed`), from the CODE DRIFT block. Those lines never appear in `items`. The block is printed only for the project the process runs in, and only when it is a git checkout. |

A panel is read as a block from its title to the next blank line, by its title and never by a mark, so a baton arrow and a request card arrow cannot be mixed up, and text a peer wrote inside a card stays in that card. A line's kind comes from its first characters (format 6): a warning opens with the warning mark or is the verify title, an item opens with an item mark and a ruling with the ruling mark, whatever their text holds. A verbatim item whose receipt does not verify (`[⚠ unverified (verbatim)]`) is therefore an item. The format-version warning is one of `warnings`. The bytes of `render_briefing` are stable under the conditions its docstring lists, which now include the requests ledgers of the project and of the projects it exchanges requests with, and the `now` that sets the overdue ages.

`api.peer_counts()` returns `{"taken", "held", "note"}`: how many messages other people's machines sent this one that are in custody here and how many are held at the relay, and the ledger note when the peers ledger is not clean (`None` otherwise). It carries no sender, no id and no text a sender wrote. `api.admission_epoch()` is the constant a transport compares to know when to offer held messages again.

`api.credential_fd_names()` returns the credential names the configured backend accepts by descriptor, in preference order: the values `DAIMON_CREDENTIAL_NAME` may take. It is empty when the backend takes none. It is read from the same tables serialize checks, so a host reads it instead of keeping its own list. It covers the primary backend, not a rescue command.

`api.host_preset()` is for a host that runs daimon as a child process and wants its serialize child to run a pinned command preset. It returns the `HostPreset` the child would run, or `None` when the process did not declare host mode (`DAIMON_LLM_HOST=1`, read from the process environment only, never from `~/.daimon/env`). The fields are `backend`, `program`, `model`, `config_home`, `config_sha256`, `credential`, `command` and `argv`. `credential` says where the login lives: `descriptor` (the preset takes it by the credential descriptor, see `api.credential_fd_names()`) or `config-home` (the preset reads a login file in `config_home`, which the host places and keeps current; daimon never writes it). `argv` leaves out the no-save flag, which daimon adds when the program's help lists it. When the declaration is incomplete or does not match what is on disk, it raises `HostPresetRefused` with a `reason` that is one of `api.HOST_PRESET_REASONS` (inside a serialize run the same refusal is a `ChatAuthError`, so it is never retried or rescued): `platform-unsupported`, `backend-not-preset`, `program-missing`, `program-not-absolute`, `program-symlink`, `program-not-executable`, `program-writable`, `program-name-mismatch`, `program-hash-mismatch`, `model-missing`, `model-invalid`, `config-home-missing`, `config-home-invalid`, `config-hash-missing`, `config-hash-mismatch`, `config-unsupported`, `ephemeral-unavailable`, `isolation-unavailable`. It also hashes the program when the host declared `DAIMON_LLM_HOST_PROGRAM_SHA256`. It takes no arguments and reads the declaration from the environment of the process that calls it, so call it in a short process started with the exact environment the serialize child will get. A serialize run with the same declaration refuses before any program runs, never falls back to PATH, another backend, a default model or a rescue command, and fails with the cause `host-preset` (the result line reads `error: [cause=host-preset] ...` and `SerializeRow.cause` is `host-preset`). The cause is a new value of an existing field. [Host mode on the Codex CLI](../hosts/codex.md#host-mode) lists the settings and what daimon checks and does not.

`api.event_grammar(content_type, event)` returns an `EventGrammar` for one event of one content type: the closed and prose field names (`closed`, `closed_optional`, `prose`, `prose_optional`), the character limit of each prose field (`prose_limits`) and the cap on the encoded body (`max_body_bytes`). It is read from the same tables the admission step applies, so a body built from those names is one it accepts. `api.content_types()` is the read-only map of content type to the events it may carry. Both raise `PeerMessageError` for a pair the admission step would not take. `api.is_event_id` and `api.EVENT_ID_PATTERN` are the shape of a message's `event_id` (32 lowercase hex), and `api.is_request_id` and `api.REQUEST_ID_PATTERN` the shape of a request id. They check shape only: an id is an identifier, never a secret and never proof.

`api.received_requests(person)` returns the requests whose opening that person's device reported to this machine, as `PeerRequestRef` tuples of `org`, `requester`, `addressee`, `request_id`, `revision` (the highest valid revision), `withdrawn` and `subject`. Read the fields by attribute: the tuple grows at the end, so unpacking it into five names breaks. `withdrawn` is `True` once any valid withdrawal from the requester exists, whatever the order of the rows, and the request stays in the result; like everything here it is reported, not proven. `subject` is the optional closed token (letters, digits and `._:-`, up to 128) that an opening or revision may carry, taken from the highest valid opening, and `None` when it is absent or when valid openings of that revision disagree. A revision may change it. A body that carries `subject` needs an admission epoch of `peer-admission-4`: a receiver on an older epoch holds it until it upgrades. That is what a sender needs to address an answer, reply or done. Closed tokens only: no title, ask, note or evidence, and no sender key, envelope or body hash. It is reported, not proven: the requester is who the transport said sent the opening. It leaves out a request with no valid opening and one whose addressee gave two different answers to one revision. The peers ledger is machine-wide, so there is no project argument. It raises `ReceivedRequestsError` on a tenant-scoped host (the ledger has no tenant isolation), when the ledger is not cleanly readable, and when the fold fails, so an empty tuple always means no requests were reported.

`api.received_request_text(org, requester, request_id, revision, *, act)` returns the prose of one received opening as a `ReceivedText` (`org`, `requester`, `request_id`, `revision`, `event`, a read-only `fields` mapping of that opening's title, ask, why and severity reason when present, and `body_sha256`). It is the one programmatic exit of remote prose, for a host that must show the text to a person. `act` is required: the host's own reference to the act that authorises the read, a token of at most 128 letters, digits and `._:-`. It is declared by the host. daimon verifies nothing about it and never labels it human or proven. Before the text is returned, a `read` receipt naming the act and the stored body is written durably to the peers ledger; if that write fails, `ReceivedTextError` is raised with `receipt_failed` and no text leaves. A refusal writes no receipt. The receipt records the claim `declared`. When a signed act can be checked through the verifier table, the same `act` argument will carry it and new receipts will record the proven level, with no change to this signature and no rewrite of earlier receipts; until then an `act` that begins with a verifier kind and a colon is refused as `bad_act`. `ReceivedTextError` is a `ReceivedRequestsError` with a closed `reason`: `tenant_scoped`, `ledger_unreadable`, `no_such_request`, `no_such_revision`, `forgotten`, `conflict`, `ambiguous`, `bad_act` or `receipt_failed`. It never returns an empty result. `body_sha256` is the digest of the stored body, so two reads can be compared and the receipt names what was read; it cannot be recomputed from `fields`, so a host that passes the text on hashes its own serialization of it.

## Embedding hosts: the sealed git surface

A program that embeds daimon and works in directories written by a less trusted
party selects the sealed posture (`DAIMON_GIT_POSTURE=sealed`, or
`hostgit.configure(posture="sealed", ceiling=...)` before the first project
read) and then does all of its git through `daimon_briefing.hostgit`. These
calls exist only under that posture, except `project`, which answers in both.

| Call | What it does |
|---|---|
| `project(path)` | The checkout `path` belongs to, or a refusal code. Runs the shape check and the config allowlist gate before it returns a checkout. |
| `run(checkout, *args)` | One git call on a checkout `project` returned, from a fixed table of subcommands (`diff`, `show`, `log`, `diff-tree`, `diff-index`, `diff-files`, `status`, `init`, `rev-parse`, `ls-files`, `ls-tree`, `cat-file`, `symbolic-ref`, `for-each-ref`, `rev-list`, `add`). The gate runs again on every call. A refused checkout answers with exit code 125, a hang with 124, and stdout over `max_output` (default 64 MiB, `max_output=` to change it) with 126 and empty output, never a prefix. The text is decoded as ever: CRLF becomes LF and output that does not decode raises `UnicodeDecodeError`. |
| `run_bytes(checkout, *args)` | The same call, with the same gate, table, `timeout`, `max_output` and exit codes, returning git's output exactly as written, as bytes. It never raises `UnicodeDecodeError`. |
| `read_object(checkout, oid, *, max_bytes, kind="blob", timeout=15)` | The exact bytes of one object, verified. One `cat-file --batch` call; `oid` must be a full lowercase id (40 or 64 hex), `kind` one of `blob`, `commit`, `tree`, `tag`. Type and size come from git's header for the same bytes, the bytes must hash to `oid`, and the gate runs again after git finished. It raises `ObjectReadError` and never returns partial bytes. |
| `init(path)` | Creates a repository with an empty template directory and returns `project(path)`. |
| `fetch_local(lead, member, branch, member_name)` | Fetches the member clone's branch into the lead as `refs/members/<member_name>/<branch>`, local transport only, no tags, no submodules. Both repositories pass the gate. |
| `declare(root, slug=..., origin_url=...)` | States a project's identity once per process. Also exposed as `api.declare_project`. It is data: the root still passes the gate. |

`ObjectReadError` is a plain `Exception` (not a `ValueError`, so a broad
`except ValueError` cannot swallow a refusal). It has `code`, `oid` (the id the
caller passed) and `refusal` (the `Refused` when the code is `refused`). Its
message is the code and the oid, never git's stderr. The codes are `refused`,
`not-found`, `wrong-type`, `too-large`, `timeout`, `mismatch` (the echoed id,
the byte count or the hash is wrong), `git-failed` and `unavailable`. A
malformed `oid`, `kind`, `max_bytes` or `timeout` raises `ValueError` before git
runs, and a non-sealed checkout or posture raises `TypeError` or `RuntimeError`,
as `run` does. Every sealed git process also ignores replace refs and
`info/grafts`, so the same object id always gives the same content. A listing
from `run_bytes("ls-tree", "-z", ...)` is git's answer and is not hash-verified;
the blobs it names can be read with `read_object`.

Refusal codes: `not-a-dir`, `outside-ceiling`, `no-git-below-ceiling`,
`gitfile`, `symlink`, `empty-gitdir`, `commondir`, `unreadable`,
`worktree-config`, `alternates`, `config-unreadable`, `config-key:<section>.<name>` (a
config key outside the allowlist, subsection dropped), `checkout-changed`, `init-failed`.

The `commondir` code covers a `.git/commondir`, which can point git elsewhere.
One content passes: a regular file (not a symlink) holding exactly `.` or `.`
and a newline, which names the gitdir itself. A host that runs untrusted code in
a sandbox can put that file there and mount it read-only, so nothing in the
sandbox can redirect the repository. `run`, `run_bytes` and `read_object` check
the gate again after git finished and give no output if it no longer passes. A
file written and removed again while git runs is not detected; the read-only
mount is what prevents that.

A refusal is `hostgit.Refused(reason, config)`. `reason` is the code above and is
all that equality compares. `config` is the offending key as
`ConfigKey(section, name, subsection)` when the code is a `config-key:` one, else
`None`, so a host can branch on it without parsing text. `subsection` is set only
for a name in `hostgit.CONFIG_SUBSECTIONS` (today `filter.lfs`) and is `None` for
every other subsection, because a subsection is text the repository wrote and can
hold a URL with credentials. `Refused.as_dict()` gives the JSON shape
`{"code", "config"}`. A listing that merely failed (`config-unreadable`, from a
timeout or a spawn failure) is not remembered: the next call asks git again.

Reads refuse too. A function that reads a project's data through a path raises
`config.ProjectRefused` when SEALED refused that checkout, never an empty
answer. A directory that is not a checkout at all (`Refused.no_checkout`, the codes
in `hostgit.NO_CHECKOUT_CODES`: `no-git-below-ceiling`, `not-a-dir`) is not
refused: it reads and writes its own literal-path bucket. `outside-ceiling` stays
a refusal, because hostgit did not look there. It carries `code`, `config` and `path`. `config.checkout_refusal(path)`
returns the `Refused` for a directory, or `None`. The library readers in
`daimon_briefing.api` that take a project path (`lookup`, `match`, `why`,
`queue`, `listing`, `inbox`, `inbox_listing`, `join`, `ledger_health`, `masked`,
`loops`) raise it too, and so do the writers (`write_handoff`, `open_loop`,
`block_loop`). `api.ProjectRefused` and `api.checkout_refusal` are exported. A
subdirectory is checked as the checkout it lies in, and a slug, a `BucketRef` or
`None` is never refused. The briefing readers (`render_briefing`,
`preview_briefing`, `briefing_text`) answer with a state and name the refusal in
their note, and `serializes`, `serialize_rows`, `heal_plan` and `heal_all` stay
fail-open.

The allowlist includes `branch.<name>.vscode-merge-base`, which VS Code uses
as branch-selection metadata. Other editor keys require their own review.

A sealed checkout refusal appears in the project's briefing with its reason,
including when the project has no checkpoint. The diagnostic belongs to the
current project and response. It also appears in `daimon status`. Git-backed
world checks keep the `git-refused` skip reason when the checkout is refused.

| Host or surface | Refusal diagnostic delivery |
|---|---|
| Claude Code, Codex, Gemini CLI | Session-start briefing through the shared CLI. |
| Kimi Code | First-prompt briefing through the shared CLI. |
| Hermes | Shared in-process briefing preparation and rendering. |
| Python API, MCP | Shared machine briefing. |
| Windsurf | CLI or MCP briefing. Automatic briefing injection by the capture hook is unsupported. |

To keep git calls in one place, call the census over your own tree from a test:

```python
from daimon_briefing import testing

testing.assert_single_git_owner(host_module_paths, allowlist)
```

`testing.git_spawn_sites(paths)` returns the sites it found, as
`{(module, function, primitive): line numbers}`.
