"""The read-side surface other programs may import (#1132 PR 6a, PR 7b).

Re-exports, plus the one thing daimon owns about its own output: how to read a
briefing back. A consumer gets the judged read (`view.lookup`, `view.match`), the item
receipt (`why`, rendered by `why_lines`), the envelope reader, the cheap
receipt check, `masked` (a ledger's prose judged for a printer), the proposals queue, the requests listings, the transcript exclusion
contract (`EXCLUDED_ROWS`, `admitted_messages`, #1178), serialize liveness
(`serializes`, #1179) and the pure slug transform without reaching into
modules whose layout may move, and
`parse_briefing` for the text `daimon brief` prints. `admission_epoch()` is the
read-only constant a transport that holds messages compares to know when to
offer them again (#1461; `peer_messages.admit` stamps it on every decision).
`peer_counts()` is `{taken, held, note}`, what other people's machines sent
this one, counted: no sender, no id and no text, and `note` the ledger note when
the peers ledger is not clean (D1).

`received_requests(person)` is the `PeerRequestRef`s (org, requester, addressee,
request_id, highest valid revision) of the openings that person's device
reported: closed tokens, no text, reported and not proven. It is machine-wide,
so it takes no project, and it raises `ReceivedRequestsError` on a
tenant-scoped host, an unclean peers ledger or a fold that raises, never an
empty tuple that would read as "no requests".

`received_request_text(org, requester, request_id, revision, *, act)` is the
one programmatic exit of a received opening's prose, for a host that must show
it to a person. `act` is the host's own reference to the act that authorises
the read: declared by the host, never labelled human or proven by daimon. A
`read` receipt naming it is written to the peers ledger before the text is
returned, and a failed write returns no text. It raises `ReceivedTextError`
(a `ReceivedRequestsError`) with a closed `reason`, never an empty result.

The peer message grammar is readable, never copied: `event_grammar(content_type,
event)` is an `EventGrammar` (the closed and prose field names, which are
optional, `prose_limits`, `max_body_bytes`) derived from the tables
`peer_messages.parse` applies, and `content_types()` is the read-only map of
content type to events. A body built from those names is one `build` accepts;
both raise `PeerMessageError` for a pair `parse` would not take. `is_event_id`
and `EVENT_ID_PATTERN` are the shape of a message's `event_id`, and
`is_request_id` and `REQUEST_ID_PATTERN` the shape of a request id. Shapes only:
an id is an identifier, never a secret and never proof. Write verbs are not part
of this surface; callers that write keep importing the write modules.

`declare_project` is `hostgit.declare`: a host under the SEALED git posture
states a project's root, bucket slug and optional origin URL once per process
(it raises under the default ambient posture). It is configuration, not a
write: the declared root still passes the sealed shape check and the config
allowlist gate.

Refused checkouts (SEALED git posture). A reader that takes a project path
(`lookup`, `match`, `why`, `queue`, `listing`, `inbox`, `inbox_listing`, `join`,
`ledger_health`, `masked`, `loops`, `ruling_checks`) raises `ProjectRefused` for a checkout
hostgit refused, never an empty answer; the check is in the function itself, so
a consumer that imports it from its own module gets it too. A subdirectory is
judged by the checkout it lies in. The writers (`write_handoff`, `open_loop`,
`block_loop`) raise its write form, also a `ProjectRefused`.
`checkout_refusal(path)` is the probe: the `hostgit.Refused` for a directory, or
None. A slug, a `BucketRef` or None names a bucket and is never refused. The
briefing readers (`render_briefing`, `preview_briefing`, `briefing_text`) answer
with a state and name the refusal in their note, `serializes`, `serialize_rows`
and the heal calls stay fail-open.

`credential_fd_names()` is the tuple of credential names the configured
backend accepts by descriptor (the values `DAIMON_CREDENTIAL_NAME` may take), in
preference order, empty when it takes none. A host reads it instead of keeping
its own list. It is what serialize checks, so a name outside it is refused with
`credential-fd-unusable`. It is read from `config`, never from the serializer, so the read
surface imports no writer. It judges the primary backend only, never a rescue.

`host_preset()` answers, for a host that runs daimon as a child process and
declared host mode (`DAIMON_LLM_HOST=1` in the process env, never a file), the
`HostPreset` a serialize child would run: the pinned program, model, config
directory, where its login lives (`credential`: `descriptor` or `config-home`),
and the command and argv. It is None when host mode is not declared. A
declaration that is incomplete or does not match what is on disk raises
`HostPresetRefused` whose `reason` is one of
`HOST_PRESET_REASONS`; a serialize run with the same declaration fails with the
cause `host-preset`. The program is hashed too when the host declared its
sha256. It takes no arguments and reads the declaration from the env of the
process that calls it, so call it in a process started with the env the child
will get.

`project_slug` is `store.location_slug`: the pure character transform that
seeds a bucket name from a location. Resolving WHICH directory a value means is `config.resolve_project_dir`
(#948), which the view's functions apply themselves.

Recall by session (`recall_by_session`). `recall_by_session(session_ids)`
says how recall served each of a list of session ids, from the recall
delivery log. The id is whatever string the host gave `daimon recall-inject
--session` (its prompt hook, or the host itself): `daimon brief`, `daimon
recall` and `serialize --session` record no session there. It returns `RecallBySession(log_state,
earliest_ts, sessions, invalid, invalid_count, retention_days)`, and
`sessions` maps each cleaned id to `SessionRecall(injections, items_pushed,
pulls, pulls_empty, items_pulled, first_ts, last_ts, project)`, in input
order. An id with no recorded push is not a key, so absent never reads as
zero; a session where recall ran and delivered nothing is present with zeros,
and a session that only pulled is absent. `injections` and `pulls` count
events at one-second resolution, every count is a lower bound, and all of it
is reported, not proven (a plain log, and a pull's session id is supplied by
the agent). `project` is the bucket slug daimon resolved for the live session,
never an item's origin, and None for rows that predate it; it is derived from
a local path. `log_state` is `read`, `degraded` (torn or unparseable lines;
the rest is served) or `absent` (no log in this process's log directory).
`earliest_ts` is the oldest stamp in the log. The log keeps about
`retention_days` of rows, so `earliest_ts` moves forward: never cache it. For
a life that began before it, a missing id means cannot tell, and a present
one has counts cut short. No recall text, query or item id is returned. It
raises `RecallBySessionError`, with `.code` `tenant_scoped` (refused before
any read) or `unreadable`, and `TypeError` for a bare string.

Serialize liveness (`serializes`, #1179). One row per session, keyed by ONE
canonical session key whatever the host calls it:

    Host         id the host passes              canonical key
    Claude Code  session uuid                    uuid
    Codex        bare session id or rollout stem bare id
    Kimi         the `--session` id              that id
    Windsurf     trajectory id                   trajectory id
    Hermes       `session_id` of on_session_end  `session_id`

A drain waits until no row is in `LIVE_STATES`. An id that reads `unknown`
(`not-found`) before the host's own deadline means "not started yet", never
"gone": a host that spawns `daimon serialize` itself has no spawn line, and the
child stamps only after its preflight. State and reason codes are the contract;
the notes are prose. A successful Hermes capture writes no log line, so pass
`since` to read it as `succeeded`.

A `skipped` row says why in `SerializeRow.skip` (#1494), a code from
`ledger.SKIP_CODES`: `too-short` (fewer than `DAIMON_MIN_MESSAGES` text turns
plus tool results), `empty-transcript`, `no-conversation`, `not-a-transcript`,
`unchanged` (the transcript is byte-identical to the checkpoint's), `dismissed`
(a person ran `heal --dismiss`) and `disabled` (`DAIMON_DISABLE`). It is None
on every other row, and on a skip whose log line names none. `reason` stays
`result`.

Heal (`heal_plan`, `heal_all`, #1179). `heal_plan` is a pure read: the sessions
a heal would repair and the ones it cannot, each skip with a stable `reason`
(`retry-exhausted`, `unrecoverable`, `hung`, `admission-refused`, `repairing`,
`project-unknown`, `import`),
the same codes `daimon status` reports. An `import` skip is an attempt that
`daimon import` opened; heal never retries one, that command's own resume does. It never writes and never reaps. The
scope is the project of `project_dir`; `sessions=[...]` narrows it (any name a
session goes by works, as for `serializes`); `everywhere=True` is machine-wide.
A call that names none of the three plans nothing and says so.

`heal_all` plans, then starts `daimon heal --all` DETACHED with the host's own
interpreter and returns at once: one serialize at a time, under one machine-wide
lock, each session retried once (`force=True` ignores that). Its `status`:
`started`, `completed` (`wait=True`, with one `SerializeRow` per target in
`outcomes`), `nothing-to-heal`, `already-running` (another heal holds the lock)
or `launch-failed`; it never raises. Watch a started run with
`serializes(sessions=[the target ids])`, and read `unknown` there as "not
started yet" until your own deadline, never as "gone". The child runs with the
configuration the caller uses. Outside a sandbox that is a copy of the
caller's environment (every DAIMON_* name included) with the effective
checkpoint and log directories on top. Inside a sandbox its DAIMON_* names come
from the sandbox settings alone: the process env's DAIMON_* names do not reach
it and it reads no env file.

`presumed_dead_before` (epoch) is a host assertion that no serialize of
`project_dir` started before that time can still be alive, so a killed run
stops reading as live. Pass it only where a restart kills the children (a
container or pod). NEVER on a laptop: there the detached children outlive the
host, and the assertion would heal a serialize that is still running. Without
it, a killed run frees itself after `hung_after_seconds`. It is ignored with a
note under `everywhere=True`.

`api` is read-side with four named exceptions. `heal_all` (design D23) is a
launcher: it starts daimon's own serialize repair and writes no cognitive
content; nothing else here starts a process. `write_handoff`, `open_loop` and
`block_loop` are the content writes, all always agent tier. `render_briefing` records delivery: it stamps `surfaced` on the
request and verdict cards its text printed whole, and writes the world-evidence
rows it ran (see Render below); `preview_briefing` is the read that writes
nothing.

Open a loop (`open_loop`). `open_loop(project, text, *, parent=None, session=None)` opens
ONE loop mid-session for a project given as a path and returns
`Opened(loop_id, already_open)`. It is ALWAYS agent tier, as `write_handoff`
is. It appends one `opened` row to the events ledger; the loop shows in the
next briefing and in `daimon loops` at once, and the next checkpoint write
makes it a loop of the checkpoint (it keeps its id, and decays like any
loop). `text` is one line of at most 500 characters, without control
characters or an id-shaped `[token]`; anything else raises `LoopTextRefused`,
as does a forgotten value, and nothing is written. `parent` is optional: a
request id (`q-...`) this project accepted and still owes, or the id of a live
loop. The link is a fact of the opening act and the briefing shows it as
"(step of <id>)"; any other parent raises `LoopParentRefused`. Closing a
parent with open steps warns and never refuses. A loop already open answers
`already_open=True` and writes nothing; a closed one raises `LoopClosed`
(reopen it with `daimon reverify`); `LoopCapReached` means as many loops as
`DAIMON_CARRY_MAX` wait for a checkpoint; `LoopNotRecorded` means daimon is
disabled or the project unknown (a store that cannot be written raises an
`OSError` naming the path and the errno). An opened loop is owed work and never decays:
the carry's floor, cap and look-alike collapse skip it until a closing row
exists, so the bound is at the door (`LoopCapReached` is raised when the
project already owes `DAIMON_CARRY_MAX` loops, checkpointed or not). An agent's open can add work and never
closes or verifies anything. A loop is recallable only after the checkpoint
that absorbs it.

Blockers and state (`loops`, `block_loop`, #1501). `open_loop(..., blocked_by=[...])`
or `block_loop(project, loop_id, [...])` says what a loop (or a request id the
project accepted and still owes) waits on: a request id
(`q-...`) the project knows, a live loop id (`o-...`) or a decision id
(`r-...`, `a-...`) waiting in its queue. The last statement wins and an empty
list clears it. It is one non-lifecycle row, agent tier, and never closes
anything; `LoopBlockerRefused` names a referent the door will not take (unknown,
the loop itself, a cycle, more than 8). `loops(project)` is the read: a tuple of
`LoopRow(loop_id, state, text, opened_at, closed_at, opened_tier, parent,
blocked_by)`, oldest first, for the project's own bucket only (it takes no
other bucket and no cross-project form). `state` is derived at read and never
stored: `ready`, `blocked`, `claimed` (an agent said it is done and nobody
verified), `done`, `dropped` (opened, not closed, and no longer in the latest
checkpoint) or `cycle`. Each `Blocker(id, kind, state, tier)` has a closed
`kind` (`request`, `loop`, `decision`) and `state`; a request releases its
blocker at `done`, never at `accepted`, and a referent that no longer resolves
reads `unresolvable` and blocks. `text` is None for a loop the reader may not
see, and a forgotten loop is not listed. It raises `LoopsUnreadable` when the
events ledger cannot be read, never an empty tuple for that. There is no MCP
tool for it.

Ruling checks (`ruling_checks`). `ruling_checks(project_dir=None)` is what
each ruling's check did: a `RulingChecks(log_state, window_since, rows,
machine_hooks, counted_since, since_complete)` whose `rows` are one `RulingCheckRow` per (ruling, host), for
every own ruling that carries a check in any lifecycle times every host that
has a profile, plus the rulings a layer above holds that carry a check, in any
lifecycle (a retired one shows `disarmed` with its firings; an own active copy
wins) and one extra row for each host the log names for a ruling that has no
profile. A row is `(ruling_id, host, lifecycle, intent, mode, fired, clean,
violation, unresolved, other, denied, last_fired, inherited_from, since_fired,
since_clean, since_violation, since_unresolved, since_denied)`. The codes
are closed: `lifecycle` is `armed`, `disarmed` or `proposed`; `intent` is
`enforce`, `warn` or `record-only`; `mode` is what that host delivers now for
the intent, `unsupported`, `record-only`, `warn` or `enforce`, or `unknown`
for a host seen in the log with no profile; `log_state` is `read` or `absent`
(no hook ever wrote the log, and the rows are still listed). `other` is
`fired - clean - violation - unresolved`, the rows with an outcome outside
the three. `denied` counts the rows where the hook emitted a deny, a subset
signal and not "honoured". `last_fired` and `window_since` are stamps, `""`
when there is none. `inherited_from` is `""` for an own ruling and the layer
for an inherited one, whose counts are layer-wide because a log row carries no
project. `machine_hooks` is `(host, last_ts)` per host for rows with no ruling
id, which prove a hook ran on this machine and nothing about a check.

Every count is REPORTED, NOT PROVEN: the firing log is a capped plain file
(trimmed to its last 64 KiB past 256 KiB) that any process of the same user can
append to. The counts without a prefix are a WINDOW and start at
`window_since`. The `since_*` counts also include the rows the cap dropped,
which the trim folds into a counter beside the log. They start at
`counted_since`, the first stamp that counter ever folded (`window_since` when
there is no counter), never the day a ruling was made. They are a lower bound
and can dip for a moment during a trim. `since_complete` False means rows are
known to be missing from them (an older installed hook cut the log, a trim
died before counting, the log was removed), or may be (the counter is full and
rows went to its overflow), or a trim ran during the read; True
is not proof that nothing is missing. A host that only the counter remembers
still has its row, with zero window counts. `fired == 0` says nothing happened in the window, never that
the rule was kept, and a row can only fire while its `lifecycle` is `armed`
and its `mode` is not `unsupported`; a disarmed row keeps the counts it
logged before it was disarmed. A consumer shows `window_since` and does not
present a count as proof. Hosts are an open set: a new profile adds rows, so
a consumer must not assume a fixed list. No ruling text is returned, only
ids. It raises `RulingChecksUnreadable` when the firing log or a ruling ledger
cannot be read, never zero counts for either; a counter that exists and cannot
be read, or that a newer daimon wrote, raises it too. There is no separate
format number. A new field is appended after the existing ones with a default, in
an ordinary release, so a consumer reads fields by name and never unpacks a row by
position. Any other change to these names, fields or code values ships as a breaking
commit, and a consumer pins an exact release. There is no MCP tool for it.

Handoff (`write_handoff`). `write_handoff(project, text)` leaves the baton the
next briefing leads with, for a project given as a path. It is ALWAYS agent
tier: it never asks the terminal, so a host process that holds a TTY still
writes an agent row, and `daimon brief` prints it as "written by an agent,
unverified", never as a person's note. The size limit is `HANDOFF_MAX_CHARS`
and `HANDOFF_MAX_BYTES` (UTF-8; read both before building the text). Over
either raises `HandoffTooLong`, which carries `.limit`, `.length`,
`.byte_limit` and `.size`; nothing is truncated or written. A text with a
character a terminal acts on (a C0 control other than newline and tab, DEL, a
C1 control, U+2028 or U+2029) raises `HandoffUnprintable`. An empty text
raises `ValueError`; `HandoffNotRecorded` means daimon is disabled or the project
is unknown, and a store that cannot be written raises an `OSError` that names
the path and the errno. Latest wins.

The baton leads every briefing, whichever host renders it (the CLI, the MCP
tool, `render_briefing`, the Hermes hook): `briefing.prepare` reads it once.
Its block is a title line, one `\u2192 ` line per line of the baton, and a blank
line. The title names the writer: `HANDOFF (left deliberately by previous
session, <ts>):` for a person, `HANDOFF (written by an agent, unverified,
<ts>):` for an agent or a source no table knows. `parse_briefing` returns it as
`Briefing.handoff` (`Handoff(text, ts, tier)`, tier `human` or `agent`) and
keeps its lines out of every other field (format 3).

Render (`render_briefing`, `briefing_text`, #1180). The MACHINE briefing, the
same bytes the MCP `daimon_brief` tool returns: always the deterministic render,
never the LLM one, never changed by a terminal or `DAIMON_PLAIN`. It returns
`RenderedBriefing(text, state, notes)`; `state` is `briefing`, `closed`,
`no-checkpoint`, `empty` or `unavailable`, and `notes` are the ledger-health
lines the text already carries. It never raises: a failure is `unavailable`
with a note naming the exception type and an empty text. `project_dir=None`
means DAIMON_PROJECT_DIR, else the working directory (a read of one project is
harmless; `heal_all` plans nothing without a scope, because a machine-wide
repair is not). `loops_pointer` defaults off: the MCP tool turns it on when
the project is the caller's own, so pass `True` to match it byte for byte.

The text carries what `daimon brief` prints beside the body, from the same
composer (#1402): the baton, the format-version note (a warning line), the
standing rulings, the decision count, the four request panels (requests
waiting on you, decisions on requests you sent, requests you owe, requests you
sent that nobody is moving) and the withheld trailer. They belong to the
project this process runs in (DAIMON_PROJECT_DIR, else the working directory):
a read of any other project's path, or of a named bucket, shows none and
stamps none, and the "elsewhere" part of the decision count appears only when
the host granted DAIMON_MODEL_CROSS_PROJECT. The render is always the
deterministic one: this API never sends a checkpoint to an LLM provider. `RenderedBriefing.printed` is the cards printed whole.
`render_briefing` commits their `surfaced` stamps at its return, because this
API has no later seam and the return is its delivery boundary: the sender's
"seen" means the text reached the caller. A collapsed panel (the budget cut it
to a count) stamps nothing. `preview_briefing` takes the same arguments,
returns the same text and writes no stamp and no world-evidence row, for a
caller that reads a briefing without handing it to an agent.

The bytes are stable only under these conditions, which `testing.sandbox`
enforces for a host test:
  - pass `project_dir` (None reads the environment and the cwd);
  - pass `now` (the stale marks and ages read the clock);
  - the project is not inside a git working tree (the resolver walks up to the
    repo top) and not at or below the home directory (ruling layers and `~`
    paths would change the text);
  - the settings (budgets, caps, tenant flags, capture host, the check dir)
    come from the sandbox mapping, not the process environment.
  - DAIMON_WORLDCHECK is off (with it on, a carried claim the world has
    contradicted is marked, and the ledger rows are written, #1279);
  - the requests ledgers of this project and of the projects it exchanges
    requests with are part of the input (the panels read them), and `now`
    also sets the overdue ages. A `surfaced` stamp does not change the panel
    bytes of the next read.

Round trip: for `briefing` and `closed`, `parse_briefing(text).header` is
`marks.GREETING`, every `standing_rulings` entry starts with `marks.RULING_MARK`,
every `items` entry starts with a mark in `marks.ITEM_MARKS`, and every note is
in `warnings`. For `no-checkpoint` and `empty` the header is the orientation
line (also when standing rulings lead the text: their title is never the
header) and the notes are still `warnings`. The request panels, the decision
count and the withheld trailer are fields of their own (format 4): `requests`,
`verdicts`, `owed` and `overdue` (a `Panel` each), `decisions` and `withheld`,
each None when the text has no such section. A panel is a block from its
frozen header to the next blank line, read by its header and never by a mark
(the baton and a request card both start with an arrow); the first block of a
name wins and a repeat is swallowed whole. Format 5 adds `drift`, the CODE DRIFT
block (`Drift(items)`, one `DriftItem(state, text, anchor)` per line, `state`
`gone` or `changed`), None when the text has none. Its lines open with an item
mark but are never in `items`: the block opens at its title and ends at the
first line that is not a drift line (the withheld trailer follows it with no
blank line). It is printed only for the project this process runs in (a path
of another project, a named bucket or a fallback body shows none) and only
when that path is a git checkout. Format 6 reads a line's kind from its first
characters only: a warning opens with the warning mark (after any indent) or
is the verify title, an item opens with an item mark and a ruling with the
ruling mark, whatever their text holds, so a degraded verbatim item
(`[⚠ unverified (verbatim)]`) is an item. `BRIEFING_FORMAT` is an integer that
changes only when what `parse_briefing` extracts changes; it is never printed
into a briefing.

`parse_briefing` is stdlib only and is built from `marks`, the constants the
renderers write with, so the format and its reader cannot drift apart.
"""

import re as _re
from dataclasses import dataclass

from .briefing import (RenderedBriefing, briefing_text, preview_briefing,
                       render_briefing)
from .display import withheld_json, withheld_marker
from .serialize.heal import HealPlan, HealReport, HealSkip, HealTarget
from .handoff import MAX_BYTES as HANDOFF_MAX_BYTES
from .handoff import MAX_CHARS as HANDOFF_MAX_CHARS
from .handoff import HandoffNotRecorded, HandoffTooLong, HandoffUnprintable
from .handoff import write as write_handoff
from .serialize.heal_host import heal_all, heal_plan
from .loops import (LoopBlockerRefused, LoopCapReached, LoopClosed,
                    LoopNotRecorded, LoopParentRefused, LoopTextRefused)
from .loops import block_write as block_loop
from .loops import write as open_loop
from .loops_read import Blocker, LoopRow, LoopsUnreadable
from .loops_read import read as loops
from .checks_read import RulingCheckRow, RulingChecks, RulingChecksUnreadable
from .checks_read import read as ruling_checks
from .hostgit import declare as declare_project
from .inspector import human_lines as why_lines
from .inspector import inspect_item as why
from .serialize.serialize_liveness import (LIVE_STATES, SERIALIZE_STATES,
                                           SerializeRow, Serializes,
                                           serialize_rows, serializes)
from .marks import FORMAT_VERSION as BRIEFING_FORMAT
from . import marks as _marks
from .ids import EVENT_ID_PATTERN
from .marks import ITEM_MARKS, REQUEST_ID_PATTERN, RULING_MARK
from .pending import queue
from .recall_telemetry import (RecallBySession, RecallBySessionError,
                               SessionRecall)
from .recall_telemetry import by_session as recall_by_session
from .peer_messages import (EventGrammar, admission_epoch, content_types,
                            event_grammar, is_event_id)
from .peer_reports import (PeerRequestRef, ReceivedRequestsError,
                           ReceivedText, ReceivedTextError, received_request_text,
                           received_requests)
from .peer_reports import status_fact as peer_counts
from .requests import inbox, inbox_listing, is_request_id, join, listing
from .store import location_slug as project_slug
from .store import read_meta
from .surfaces import Writer
from .transcript import EXCLUDED_ROWS, Admitted, admitted_messages
from .config import ProjectRefused, checkout_refusal, credential_fd_names
from .config import host_preset
from .host_mode import HOST_PRESET_REASONS, HostPresetRefused
from .host_mode import HostPlan as HostPreset
from .view import ledger_health, lookup, masked, match, receipt_state

__all__ = ("credential_fd_names", "lookup", "match", "why", "why_lines", "read_meta", "withheld_marker", "withheld_json", "queue", "listing",
           "inbox_listing", "inbox", "join", "admission_epoch", "peer_counts",
           "received_requests", "PeerRequestRef", "ReceivedRequestsError",
           "received_request_text", "ReceivedText", "ReceivedTextError",
           "ProjectRefused", "checkout_refusal",
           "event_grammar", "content_types", "EventGrammar", "is_event_id",
           "EVENT_ID_PATTERN", "REQUEST_ID_PATTERN", "is_request_id",
           "ledger_health", "project_slug",
           "receipt_state", "Writer", "masked", "EXCLUDED_ROWS", "Admitted",
           "admitted_messages", "serializes", "serialize_rows", "SerializeRow",
           "Serializes", "SERIALIZE_STATES", "LIVE_STATES", "HealPlan",
           "HealReport", "HealTarget", "HealSkip", "heal_plan", "heal_all",
           "RenderedBriefing", "render_briefing", "preview_briefing",
           "briefing_text",
           "BRIEFING_FORMAT", "declare_project", "HANDOFF_MAX_CHARS",
           "HANDOFF_MAX_BYTES", "HandoffTooLong", "HandoffUnprintable",
           "HandoffNotRecorded", "write_handoff", "open_loop", "LoopTextRefused",
           "LoopClosed", "LoopCapReached", "LoopNotRecorded",
           "LoopParentRefused", "LoopBlockerRefused", "block_loop", "loops",
           "LoopRow", "Blocker", "LoopsUnreadable", "ruling_checks",
           "RulingChecks", "RulingCheckRow", "RulingChecksUnreadable",
           "host_preset", "HostPreset", "HostPresetRefused", "HOST_PRESET_REASONS",
           "recall_by_session", "RecallBySession", "SessionRecall",
           "RecallBySessionError",
           "Handoff", "PanelCard",
           "Panel", "DecisionCount", "PeerCount", "Withheld",
           "Drift", "DriftItem",
           "Briefing",
           "parse_briefing")


@dataclass(frozen=True)
class Handoff:
    """The baton block of a briefing: its `text` (the lines behind the arrow
    mark, joined by newlines), the `ts` it was written and the `tier` the
    title names, `human` or `agent` (an agent's baton, or one whose source no
    table knows, reads `agent`)."""

    text: str
    ts: str
    tier: str


@dataclass(frozen=True)
class PanelCard:
    """One card of a request panel: the `request_id` (the first id on the
    line, which daimon wrote before any foreign text), the card `line` as
    printed with its mark, and its indented `detail` lines in order with the
    indent removed."""

    request_id: str
    line: str
    detail: tuple = ()


@dataclass(frozen=True)
class Panel:
    """A request panel as printed. `cards` are in print order; `more` is the
    `(+N more ...)` overflow count; `cut` the cards a collapsed panel lost to
    the budget (0 when it printed whole); `lines` is every line of the block
    after its header, as printed, so a consumer that wants the text has it."""

    cards: tuple = ()
    more: int = 0
    cut: int = 0
    lines: tuple = ()


@dataclass(frozen=True)
class DecisionCount:
    """The decision count line: `here` waiting on this project, `elsewhere`
    waiting in other projects (0 when the line names none)."""

    here: int
    elsewhere: int = 0


@dataclass(frozen=True)
class PeerCount:
    """The peers line (format 7): messages from other people's machines this
    machine `taken` in custody and `held` at the relay. Counts only: nothing a
    sender wrote is in the line."""

    taken: int
    held: int


@dataclass(frozen=True)
class Withheld:
    """The withheld trailer: how many resolved and quarantined items the
    briefing left out."""

    resolved: int = 0
    quarantined: int = 0


@dataclass(frozen=True)
class DriftItem:
    """One line of the CODE DRIFT block: its `state` (`gone`: the anchored
    code is gone or unreadable, `changed`: its body changed), the item `text`
    and the `anchor` name (`file::symbol`, or `marks.DRIFT_UNANCHORED`)."""

    state: str
    text: str
    anchor: str


@dataclass(frozen=True)
class Drift:
    """The anchor drift block (format 5): the `items` whose code drifted, in
    print order."""

    items: tuple = ()


@dataclass(frozen=True)
class Briefing:
    """A briefing split by line kind. `header` is the first line that is not
    a warning, `standing_rulings` start with the ruling mark, `items` with an
    item mark, and `warnings` carry a warning marker anywhere. Any other line
    outside the blocks below is not kept. `handoff` is the baton block that
    leads a briefing (format 3), or None; its lines are only ever the baton's
    text, so what a baton says can never read as a header, a ruling, an item
    or a warning. `raw` is the text as given.

    Format 4 adds the request furniture, each None when the section was not
    in the text: `requests`, `verdicts`, `owed` and `overdue` (a `Panel`
    each), `decisions` (the count line) and `withheld` (the trailer). A panel
    is a block that opens at its frozen header and closes at the next blank
    line; everything inside it lands in that panel and nowhere else (a
    column-0 warning line also lands in `warnings`, which only daimon can
    write there)."""

    header: str = ""
    standing_rulings: tuple = ()
    items: tuple = ()
    warnings: tuple = ()
    raw: str = ""
    handoff: Handoff | None = None
    requests: Panel | None = None
    verdicts: Panel | None = None
    owed: Panel | None = None
    overdue: Panel | None = None
    decisions: DecisionCount | None = None
    withheld: Withheld | None = None
    drift: Drift | None = None
    peers: PeerCount | None = None


_HANDOFF_TITLE = _re.compile(
    "^" + _re.escape(_marks.HANDOFF_LEAD) + "(" + _re.escape(_marks.HANDOFF_BY_HUMAN) + "|"
    + _re.escape(_marks.HANDOFF_BY_AGENT) + r"), (.*)\):$")
_ARROW = _marks.HANDOFF_LINE_MARK + " "
_REQUEST_ID = _re.compile(_marks.REQUEST_ID_PATTERN)
_MORE = _re.compile(r"^\(\+(\d+) more ")
_CUT = _re.compile(r"^\((\d+) cut for budget(?:, see: |\))")


def _template(template: str, **groups: str) -> str:
    """`template` as a regex source: its literal text escaped and each
    `{name}` replaced by the group source in `groups`."""
    source = _re.escape(template)
    for name, group in groups.items():
        source = source.replace(_re.escape("{" + name + "}"), group)
    return source


_ELSEWHERE = "(?:" + _template(_marks.DECISION_ELSEWHERE,
                               n=r"(?P<e>\d+)") + ")?"
_COUNT = [_re.compile("^" + _template(t, n=r"(?P<n>\d+)",
                                      elsewhere=_ELSEWHERE) + "$")
          for t in (_marks.DECISION_COUNT_PLURAL,
                    _marks.DECISION_COUNT_SINGULAR,
                    _marks.DECISION_COUNT_PLURAL_BARE,
                    _marks.DECISION_COUNT_SINGULAR_BARE)]
_PEERS = [_re.compile("^" + _template(t, taken=r"(?P<t>\d+)",
                                      held=r"(?P<h>\d+)") + "$")
          for t in (_marks.PEERS_LINE, _marks.PEERS_LINE_BARE)]
_RESOLVED = _re.compile(r"^(\d+) " + _re.escape(_marks.WITHHELD_RESOLVED))
_QUARANTINED = _re.compile(r"^(\d+) " + _re.escape(_marks.WITHHELD_QUARANTINED))
_DRIFT_LINE = _re.compile(
    r"^- \[(" + _re.escape(_marks.DRIFT_GONE) + "|"
    + _re.escape(_marks.DRIFT_CHANGED) + r")\] (.*)  \((.*)\)$")
_PANEL_FIELDS = {"request": "requests", "verdict": "verdicts", "owed": "owed",
                 "overdue": "overdue"}


class _Block:
    """The panel being read: its fields so far. `discard` swallows a repeat."""

    def __init__(self, name: str, discard: bool):
        self.name, self.discard = name, discard
        self.cards: list = []        # [request_id, line, [detail...]]
        self.more = self.cut = 0
        self.lines: list = []

    def take(self, raw: str, stripped: str, warnings: list) -> None:
        """One non-blank line of the block, whatever it says."""
        if self.discard:
            return
        self.lines.append(raw)
        if raw.startswith(_marks.WARNING_MARK):
            warnings.append(stripped)
        elif not raw.startswith(_marks.PANEL_INDENT):
            found = _REQUEST_ID.search(raw)
            if found:
                self.cards.append([found.group(0), raw, []])
        else:
            text = raw[len(_marks.PANEL_INDENT):].strip()
            if (more := _MORE.match(text)):
                self.more = int(more.group(1))
            elif (cut := _CUT.match(text)):
                self.cut = int(cut.group(1))
            elif (text not in (_marks.OWED_CLOSE_LINE, _marks.OWED_CLOSE_BARE)
                  and self.cards):
                self.cards[-1][2].append(text)

    def panel(self) -> Panel:
        return Panel(tuple(PanelCard(i, line, tuple(d))
                           for i, line, d in self.cards),
                     self.more, self.cut, tuple(self.lines))


def parse_briefing(text: str) -> Briefing:
    """Split `daimon brief` text into header, standing rulings, items,
    warnings, the baton and, from format 4, the request furniture. Tolerant:
    a line of none of those kinds is dropped, never an error. A line's kind is
    its first characters (`marks.is_warning`, the ruling mark, an item mark),
    never text inside it, and warnings are tested first so a note above the
    greeting never becomes the header.

    Block state is by header, never by mark: `→` is both the baton's line
    mark and the request card mark, and `✓` both an owed card and an
    accepted verdict, so only the block says which. A panel header opens a
    block only before the first item (daimon prints the panels above the
    sections), and only the first block of each name is kept: a repeat is
    swallowed whole, so text a peer got into the briefing can neither replace
    a real panel nor leak lines into the rulings or the items. This is sound
    because every foreign field a panel prints is one physical line, so a
    blank line or a line start inside a block is always daimon's."""
    header = ""
    rulings: list = []
    items: list = []
    warnings: list = []
    handoff = None
    open_baton: tuple | None = None    # (tier, ts, lines) while in the block
    block: _Block | None = None
    panels: dict = {}
    seen_panels: set = set()
    decisions = None
    peers = None
    resolved = quarantined = None
    item_seen = False
    drift: list | None = None          # the first drift block's items
    in_drift: list | None = None       # the block being read (None: closed)
    for line in text.splitlines():
        stripped = line.strip()
        if in_drift is not None:
            # A drift line is one physical line; anything else closes the
            # block (the withheld trailer follows it with no blank line) and
            # is read as any other line.
            row = _DRIFT_LINE.match(line)
            if row:
                in_drift.append(DriftItem(
                    "gone" if row[1] == _marks.DRIFT_GONE else "changed",
                    row[2], row[3]))
                continue
            in_drift = None
        if open_baton is not None:
            if stripped.startswith(_ARROW):
                open_baton[2].append(stripped[len(_ARROW):])
                continue
            handoff = Handoff("\n".join(open_baton[2]), open_baton[1],
                              open_baton[0])
            open_baton = None
        if block is not None:
            if stripped:
                block.take(line, stripped, warnings)
                continue
            if not block.discard:
                panels[_PANEL_FIELDS[block.name]] = block.panel()
            block = None
            continue
        if not stripped:
            continue
        if line == _marks.DRIFT_TITLE:
            # Daimon's own line, at column 0 and after the items. The first
            # block is the drift; a repeat is swallowed whole, so text a peer
            # got into the briefing can neither replace it nor leak lines.
            if drift is None:
                drift = in_drift = []
            else:
                in_drift = []
            continue
        titled = (_HANDOFF_TITLE.match(stripped)
                  if handoff is None and not header else None)
        if titled:
            tier = "human" if titled[1] == _marks.HANDOFF_BY_HUMAN else "agent"
            open_baton = (tier, titled[2], [])
            continue
        name = _marks.PANEL_HEADERS.get(stripped) if line == stripped else None
        if name and not item_seen:
            block = _Block(name, name in seen_panels)
            seen_panels.add(name)
            continue
        if stripped == _marks.RULINGS_HEADER:
            continue
        if decisions is None and not item_seen:
            for rx in _COUNT:
                counted = rx.match(stripped)
                if counted:
                    found = counted.groupdict()
                    decisions = DecisionCount(int(found.get("n") or 1),
                                              int(found.get("e") or 0))
                    break
            if decisions is not None:
                continue
        if not item_seen and (peer_hit := next(
                (hit for rx in _PEERS if (hit := rx.match(stripped))),
                None)):
            # Daimon's own line; a repeat is swallowed, so text a peer got
            # into the briefing can neither replace it nor become a header.
            if peers is None:
                peers = PeerCount(int(peer_hit.group("t")),
                                  int(peer_hit.group("h")))
            continue
        if resolved is None and (m := _RESOLVED.match(stripped)):
            resolved = int(m.group(1))
            continue
        if quarantined is None and (m := _QUARANTINED.match(stripped)):
            quarantined = int(m.group(1))
            continue
        if _marks.is_warning(stripped):
            warnings.append(stripped)
            continue
        if stripped.startswith(RULING_MARK):
            rulings.append(stripped)
            continue
        if not header:
            header = stripped
            continue
        if stripped.startswith(ITEM_MARKS):
            items.append(stripped)
            item_seen = True
    if open_baton is not None:
        handoff = Handoff("\n".join(open_baton[2]), open_baton[1],
                          open_baton[0])
    if block is not None and not block.discard:
        panels[_PANEL_FIELDS[block.name]] = block.panel()
    withheld = (Withheld(resolved or 0, quarantined or 0)
                if resolved is not None or quarantined is not None else None)
    return Briefing(header, tuple(rulings), tuple(items), tuple(warnings),
                    text, handoff, decisions=decisions, withheld=withheld,
                    drift=Drift(tuple(drift)) if drift is not None else None,
                    peers=peers, **panels)
