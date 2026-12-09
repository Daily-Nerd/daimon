"""The read view: what a reader may see of a project (#1132 PR 6a).

`snapshot(project)` reads every ledger a withhold decision needs, once, as
data. `classify` turns one checkpoint item and a snapshot into `Visible` or
`Withheld`, and `live` says whether a loop is still open. The projections
(`open`, `team`, `lookup_many`, `match`) are the only shapes a reader is
handed, so a value that must not be shown never leaves this module as text.

Pure and read-only: it never writes, never creates a directory and never
touches the bucket's pointers. A ledger that cannot be read is a HEALTH value
in the snapshot, not an exception; a raise from `view` is a bug.

`briefing` is imported lazily inside functions because it imports `view` at
module level.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import cached_property
from pathlib import Path
from types import MappingProxyType
from typing import Any, Iterator, Literal, Mapping, NamedTuple, NoReturn

from . import (amendments, carry, config, display, index_locate, jsonl,
               multihash, normalize, provenance, refutations)
from . import relations as relation_ledger
from . import requests, schema, scope, store, surfaces, trust
from .jsonl import Health
from .surfaces import ReadPosture

Reason = Literal["forgotten", "quarantine", "closed"]

_TOPIC_FIELD = next(f for f in schema.ITEM_FIELDS if f.kind == "topic")


def _frozen(mapping) -> Mapping:
    return MappingProxyType(dict(mapping))


@dataclass(frozen=True)
class Snapshot:
    """Every ledger a withhold decision reads, folded once.

    `forgotten` is the set recall uses (every local project plus what
    teammates published); it is derived from the events ledgers too, so a
    fold that raises there empties it and marks events.jsonl UNREADABLE.
    `quarantined` is this project's own active `(kind, value_key)` pairs plus
    the pairs teammates published and still claim (D6, machine-wide like
    `forgotten`, kind-scoped); `quarantine_ids` names the record of each OWN
    pair only, so a quarantine verdict with no id is a teammate's. `health` maps a ledger file name to what
    `jsonl.read` judged it, or UNREADABLE when its fold raised, for EVERY
    bucket ledger the registry declares (`surfaces.bucket_ledger_names`).
    `unscannable` holds, for a ledger the read could not vouch for, why
    (`jsonl.Read.cannot_scan`: an errno name, `undecodable`). `closed` is True
    when any ledger's registry read posture is CLOSED: today the trust ledger
    UNREADABLE or TRANSIENT, where nothing can be proven not quarantined.
    `quarantine_items` maps an item id to `(kind, quarantine_id, value_key)`
    for each active quarantine whose record names one (a human passed
    `--item-id`): the hint a lookup uses for an id whose checkpoint copy has
    left the retained window. `forgotten_incomplete` holds the slugs whose
    events ledger cannot be read
    (the machine-wide forget set may miss a tombstone); notes name no slug.
    `index_closed` is True when this bucket's OWN events ledger is unproven:
    only the recall index consults it. `forgotten_ids` are this bucket's item ids whose latest
    event is a `forgotten*` status (a later reopen lifts it): `classify`
    withholds those by id as well as by value. Never machine-wide."""

    forgotten: frozenset
    quarantined: frozenset
    quarantine_ids: Mapping
    resolutions: Mapping
    amendments: Mapping
    corroborations: Mapping
    rulings: Any
    requests: Mapping
    health: Mapping
    closed: bool
    details: Mapping = field(default_factory=dict)
    forgotten_ids: frozenset = frozenset()
    unscannable: Mapping = field(default_factory=dict)
    forgotten_incomplete: frozenset = frozenset()
    index_closed: bool = False
    quarantine_items: Mapping = field(default_factory=dict)
    opened_rows: tuple = ()

    @classmethod
    def empty(cls) -> "Snapshot":
        """Nothing forgotten, quarantined or resolved, every ledger absent."""
        return cls(
            forgotten=frozenset(), quarantined=frozenset(),
            quarantine_ids=_frozen({}), quarantine_items=_frozen({}),
            resolutions=_frozen({}),
            amendments=_frozen({}), corroborations=_frozen({}),
            rulings=None, requests=_frozen({}),
            health=_frozen({name: Health.ABSENT
                            for name in surfaces.bucket_ledger_names()}),
            closed=False)

    def notes(self) -> tuple[str, ...]:
        """One advisory line per ledger whose registry read posture is not
        OPEN in its current state (NOTE, CLOSED or SKIP_SOURCE), then the
        forget-incomplete line, at most `display.NOTE_CAP` lines and a count
        of the rest. Each line is the ledger's name, its state, the detail (an
        errno name or a short reason) and what to do. Never carries content,
        a slug or a path."""
        out = []
        for name in surfaces.bucket_ledger_names():
            state = self.health.get(name, Health.ABSENT)
            if posture(name, state) is ReadPosture.OPEN:
                continue
            out.append(display.ledger_note(
                name, state.value, self.details.get(name, ""),
                self.unscannable.get(name, "")))
        if self.forgotten_incomplete:
            out.append(display.forget_incomplete_note())
        return display.cap_notes(out)

    @cached_property
    def quarantined_keys(self) -> frozenset:
        """The value keys of every quarantined pair, whatever its kind: the
        membership test prose masking uses, so it never scans the pairs."""
        return frozenset(value_key for _kind, value_key in self.quarantined)

    @cached_property
    def resolved_refs(self) -> frozenset:
        """Refs whose latest event closes the item (`store.is_resolved`)."""
        return frozenset(ref for ref, evt in self.resolutions.items()
                         if store.is_resolved(evt))

    @cached_property
    def fuzzy_events(self) -> tuple:
        """`(item text, event)` of resolved refs that are NOT id-shaped
        (legacy, before id stamping). An id-bearing resolution is fully
        handled by the exact id branch, so its text stays out of the fuzzy
        pool (#145): otherwise a live id-less item that merely resembles a
        closed loop would be silently suppressed."""
        from . import briefing
        shape = briefing._CANDIDATE_ID_SHAPE
        out = []
        for ref in self.resolved_refs:
            if shape.fullmatch(str(ref)):
                continue
            evt = self.resolutions[ref]
            text = str(evt.get("item_text") or "").strip()
            if text:
                out.append((text, evt))
        return tuple(out)

    @cached_property
    def fuzzy_pool(self) -> tuple[str, ...]:
        """The texts of `fuzzy_events`."""
        return tuple(text for text, _evt in self.fuzzy_events)


@dataclass(frozen=True)
class Withheld:
    """An item the reader may not see. It carries identity and the reason, and
    deliberately no text, quote or scene attribute. `receipt` is the textless
    projection of the item's evidence (`_projection`: a valid quote receipt and
    the origin stamps, never a value) that the pointer-window filter takes
    before it removes the item; it is None where no copy was filtered (a
    tombstone-only id, an index row) and is not part of equality.

    `path` is the registry path of the prose field the verdict was handed out
    for (`anchors[]`, `check.match`), set by `masked`'s walk so a caller can
    tell which kind of field lost a value without ever seeing the value. It
    is "" where no field is known and is not part of equality."""

    item_id: str | None
    kind: str
    reason: Reason
    quarantine_id: str | None
    value_key: str
    notes: tuple = ()
    receipt: Mapping | None = field(default=None, compare=False)
    path: str = field(default="", compare=False)


@dataclass(frozen=True)
class Visible:
    item: Any


@dataclass(frozen=True)
class Imported:
    """#1236: the served checkpoint came through the import door. `count` is
    how many of its project's session files still on disk did (the served
    one included, so never below one): the store's GC keeps a bounded number
    of files by recency and imports are the oldest, so this number can only
    shrink over time, never grow. `created` is the `created` stamp of the
    served one: when the newest imported session ended. `live_seen` says
    whether any live capture of the project (a file without the door key)
    is on disk; when it is, the imports are newer than it, since the
    pointer guard refuses an older latest. The briefing words it; this is
    the fact, computed by `imported` on demand."""

    count: int
    created: Any
    live_seen: bool


@dataclass(frozen=True)
class Opened:
    """A checkpoint after the view: `checkpoint` is a copy with every
    withheld item removed (None when there is none), `withheld` names what was
    removed, `suppressed` counts loops closed by a resolution (only when the
    caller asked for `live`). `route` is the route the read was asked to take
    and `fell_back` is the route FACT: the global pointer served the body
    (scar 0058: read it off the result, never reconstruct it). `door`
    (#1236) is the body's code-owned `capture_door` value, set by every
    builder from the body alone; a live capture has no key and reads None,
    as an old checkpoint always has. The costlier import facts are
    `imported(opened)`, computed only when a body renderer asks."""

    checkpoint: dict | None
    withheld: tuple
    suppressed: int
    snapshot: Snapshot
    route: store.Route = store.Route.OWN
    fell_back: bool = False
    door: str | None = None


@dataclass(frozen=True)
class Resolved:
    """A loop a resolution closed: the item as the checkpoint holds it, its
    field and the closing event. Only a value the reader may see."""

    item: dict
    field: schema.ItemField
    event: dict


@dataclass(frozen=True)
class Suppression:
    """What `status --suppressed` lists. `resolved` are closed loops;
    `withheld` are quarantined values (identity and reason, never text; a
    forgotten value is in neither list and in no count); `closed` counts what
    is hidden because the trust ledger cannot be read (nothing is listed,
    nothing can be proven not quarantined); `candidates` are the #14
    `(list key, item, event)` supersede suggestions, which are not
    resolutions; `notes` are the ledger-health lines."""

    resolved: tuple
    withheld: tuple
    closed: int
    candidates: tuple
    notes: tuple


@dataclass(frozen=True)
class Found:
    """A readable item. `occurrences` are `(session_id, created)` pairs, one
    per distinct session, newest first. `meta` is the envelope of the file the
    copy came from (or the index row's), `source` says which tier answered
    (`pointer` window, `session` file, `index` row) and `notes` are advisory
    codes: `index_only:<reason>` for a row answered from the index. `at` is
    set only by `match`: the `(section, key, index)` of the item in the raw own
    body (`index` is None for the singleton), the locator a write that must
    keep every other byte in place uses; it is not part of equality."""

    item: dict
    field: schema.ItemField
    occurrences: tuple
    meta: store.Meta | None = None
    source: Literal["pointer", "session", "index", "pending"] = "pointer"
    notes: tuple = ()
    at: tuple | None = dataclasses.field(default=None, compare=False)


@dataclass(frozen=True)
class Absent:
    """No copy, no row, no tombstone and no quarantine hint for the id. `notes`
    say what could not be looked at: `pointer_unreadable` (a torn pointer),
    `index_unavailable` (no usable index), `index_closed` (the trust ledger
    cannot be read, so the index and the hints were not consulted),
    `outside_window` (the pointer window and the index hold no copy, so a
    quarantine of the value that names no item id is not visible from here),
    `unreadable` and `foreign-stamp` (an index row whose session file is torn
    or stamped for another project; nothing of the row is used)."""

    notes: tuple = ()


@dataclass(frozen=True)
class Match:
    """What a binding verb finds for a query in the live own body. `hits` are
    the visible candidates; `withheld` counts the quarantined and closed ones
    the reader may not see (a forgotten candidate is in no count: it is
    absent); `exact` is set when the query is an exact id that the body holds
    and that is quarantined or closed; `closed` says the trust ledger cannot
    be read, in which case `withheld` and `exact` cover every candidate and
    the caller prints no count (it would be a membership oracle). `sole` is
    the one candidate a verb may bind without guessing."""

    hits: tuple
    withheld: int
    exact: "Withheld | None" = None
    closed: bool = False

    @property
    def sole(self) -> "Found | None":
        """The never-guess rule: a bind happens only when exactly one candidate
        is visible and none is withheld. A visible hit beside a withheld one is
        ambiguous, never a bind."""
        if len(self.hits) == 1 and self.withheld == 0:
            return self.hits[0]
        return None


# ---- the snapshot ---------------------------------------------------------


def _bucket(project):
    return store.bucket_dir(store._resolved(project))


def _is_bucket(name: str) -> bool:
    if scope.parse_bucket(name) is None:
        return False
    try:
        (config.checkpoint_dir() / name / store._LATEST).stat()
    except OSError:
        return False
    return True


def buckets(own: str | None, *, own_only: bool = False) -> tuple[str, ...]:
    """The bucket names a caller may enumerate, sorted: every subdirectory of
    the checkpoint dir that holds a `latest.json` (a torn pointer still counts,
    as in `store.list_buckets`). The one enumeration and the one tenant rule
    (#899): under `config.tenant_scoped()` it is the caller's own bucket `own`
    when that exists, and nothing else, so a listing cannot name another
    tenant. `own_only` asks for that same narrowing without tenant scope: the
    model surface lists only its own bucket unless the host granted more
    (#1223). Names only; no checkpoint body is read."""
    if config.tenant_scoped() or own_only:
        return (own,) if own and bucket_exists(own, own) else ()
    return tuple(p.name for p in store.bucket_dirs().buckets
                 if _is_bucket(p.name))


def bucket_exists(slug: str, own: str | None) -> bool:
    """Whether `slug` names a bucket the caller may open: one path segment
    holding a `latest.json`, and under tenant scope only `own`. A stat, not a
    scan: a request that already knows the name does not list the others."""
    if not slug or slug in (".", "..") or "/" in slug or "\\" in slug:
        return False
    if config.tenant_scoped() and slug != own:
        return False
    return _is_bucket(slug)


@dataclass(frozen=True)
class Own:
    """The caller's own bucket plus whatever the host declared in
    DAIMON_EXTRA_READ_SLUGS (#899). `own` is a real slug by construction: a
    project that has none is `Denied`, never an `Own` with nothing in it."""

    own: str
    extras: tuple[str, ...] = ()

    @property
    def slugs(self) -> tuple[str, ...]:
        """Own first, then the host's extras, each once."""
        return (self.own, *(e for e in self.extras if e != self.own))


@dataclass(frozen=True)
class Named:
    """One bucket the caller addressed by its stored identity (#243)."""

    slug: str


@dataclass(frozen=True)
class All:
    """Every bucket. Only an honored `all_projects` produces it."""


@dataclass(frozen=True)
class Denied:
    """Nothing: the project is unknown, so there is no bucket to read and no
    way to say which ones are foreign to it. Reads nothing on every consumer."""


Scope = Own | Named | All | Denied


def unreachable_scope(unhandled: NoReturn) -> NoReturn:
    """The exhaustiveness hook: a consumer that branches on every `Scope` case
    ends with `unreachable_scope(scope)`, and mypy rejects it the moment a case
    is added that the branch chain does not handle."""
    raise AssertionError(f"unhandled read scope: {unhandled!r}")


def read_scope(project, *, slug: str | None = None,
               all_projects: bool = False) -> Scope:
    """THE decision of which buckets a read may see (#1223). Every read that
    filters by bucket asks here, once, and branches on the answer; there is no
    `None` for one caller to read as "everything" and another as "nothing".

      - an explicit `slug` is the scope itself (`Named`); the entry points
        refuse it under `config.tenant_scoped()` before it gets here;
      - `all_projects` asks for every bucket (`All`). Under tenant scope it is
        ignored and the read narrows to the own scope: a caller-chosen
        cross-project address is a cross-tenant read, so the entry points
        refuse it out loud and this is the same rule one layer down for an
        in-process caller;
      - otherwise the project's own bucket plus the host's
        DAIMON_EXTRA_READ_SLUGS (`Own`);
      - a project with no slug is `Denied`: it reads nothing, so the
        allowlist can never turn an unscoped read into a read of the listed
        buckets, and an unknown project can never widen to every bucket."""
    if slug:
        return Named(slug)
    if all_projects and not config.tenant_scoped():
        return All()
    own = store.project_bucket(project)
    if own is None:
        return Denied()
    return Own(own, tuple(config.extra_read_slugs()))


# The arguments a model-facing tool may carry that select a bucket. Every
# MCP handler passes exactly these to `model_read` and nothing else decides a
# scope; the structural test fails a declared argument that is in neither this
# tuple nor its list of arguments that cannot address a bucket.
MODEL_SELECTORS = ("slug", "all_projects", "project")


class ScopeRefused(Exception):
    """A model-surface read that leaves the own bucket without the host's
    grant. The message is the refusal text the caller reads."""


@dataclass(frozen=True)
class ModelRead:
    """What `model_read` decided: the `scope` and the resolved project
    directory the consumer reads for (the server's own, or the one a
    permitted `project` path named). `project_arg` is that path as the caller
    gave it, for a consumer that resolves it itself and reports on it."""

    scope: Scope
    project: str
    project_arg: str | None = None
    # What the read decision says about reach, the one place it is said (#1402).
    # `own`: the request stayed inside the own bucket (the very comparison
    # `_decide` refuses or grants on); a briefing shows and stamps a project's
    # request panels only for such a read. `cross`: the surface may look at
    # other buckets (the grant `_decide` compared against), so a count or a hint
    # about them is allowed. Both default closed: a read built without the
    # decision shows no panel, stamps nothing and names no other bucket.
    own: bool = False
    cross: bool = False

    @property
    def slug(self) -> str | None:
        return self.scope.slug if isinstance(self.scope, Named) else None

    @property
    def all_projects(self) -> bool:
        return isinstance(self.scope, All)


def _leaves(*, slug, all_projects, project, global_fallback,
            refusal_ok=False):
    """`(own bucket, target, leaves)`: does this request leave the own bucket?
    A request leaves it when it names another `slug`, asks for `all_projects`,
    asks for the global pointer, or points `project` at a directory whose
    bucket is not the server's own.

    The own bucket is only compared against, so it never refuses; the TARGET
    is what the caller reads, so a checkout hostgit refused raises
    `config.ProjectRefused` for it unless `refusal_ok`."""
    own = store.bucket_of(config.resolve_read_project(None, refusal_ok=True))
    target = config.resolve_read_project(project, refusal_ok=refusal_ok)
    leaves = (bool(all_projects) or bool(global_fallback)
              or bool(slug and slug != own)
              or store.bucket_of(target) != own)
    return target, leaves


def host_read(project: str | None = None) -> ModelRead:
    """The decision for the host API (`api.render_briefing`): a host may read
    any project path it names, so nothing is refused, but the read is `own`
    only when the path is the process's own project, and `cross` only with the
    model grant. A path elsewhere is a foreign read: no panel, no stamp."""
    target, leaves = _leaves(slug=None, all_projects=False, project=project,
                             global_fallback=False, refusal_ok=True)
    return ModelRead(read_scope(target), target, project or None,
                     own=not leaves, cross=config.model_cross_project())


def _decide(*, slug: str | None, all_projects: bool, project: str | None,
            global_fallback: bool, granted: bool, refusal: str,
            refusal_ok: bool = False) -> ModelRead:
    """The one comparison both surfaces make: does this request leave the own
    bucket? A request leaves it when it names another `slug`, asks for
    `all_projects`, asks for the global pointer, or points `project` at a
    directory whose bucket is not the server's own. A request that leaves it
    without the surface's grant is refused out loud (`ScopeRefused`); one that
    stays inside is answered, whichever argument expressed it."""
    target, leaves = _leaves(slug=slug, all_projects=all_projects,
                             project=project, global_fallback=global_fallback,
                             refusal_ok=refusal_ok)
    if leaves and not granted:
        raise ScopeRefused(refusal)
    return ModelRead(read_scope(target, slug=slug or None,
                                all_projects=bool(all_projects)), target,
                     project or None, own=not leaves, cross=granted)


def model_read(*, slug: str | None = None, all_projects: bool = False,
               project: str | None = None,
               refusal_ok: bool = False) -> ModelRead:
    """THE decision for the model surface (#1223): the host, never the caller,
    chooses a read scope. Every MCP tool hands its selector arguments here.

    A request that leaves the own bucket is refused unless the host set
    DAIMON_MODEL_CROSS_PROJECT, and never under DAIMON_TENANT_SCOPED, where the
    grant has no effect. The refusal is a property of the read, not of an
    argument's name: a selector added to a tool is covered by passing it
    here.

    A project whose checkout hostgit refused raises `config.ProjectRefused`
    (a read must never answer for it as an empty project); `refusal_ok=True`
    is the opt-out for the tools that report it in band (the briefing)."""
    return _decide(slug=slug, all_projects=all_projects, project=project,
                   global_fallback=False, granted=config.model_cross_project(),
                   refusal=config.model_scope_refusal(),
                   refusal_ok=refusal_ok)


def cli_grant(attended: bool) -> bool:
    """Whether the CLI may leave the own bucket in this invocation: a person
    is at the terminal (`attended`, observed by `cli._observe.attended`, never
    asked here) or the host set DAIMON_MODEL_CROSS_PROJECT, the flag the model
    surface answers to. Never on a tenant-scoped home. The one answer the
    read decision and the project listing share."""
    return not config.tenant_scoped() and (
        attended or config.model_cross_project())


def cli_read(*, attended: bool, slug: str | None = None,
             all_projects: bool = False, project: str | None = None,
             global_fallback: bool = False) -> ModelRead:
    """THE decision for the CLI (#1223): the same comparison as `model_read`
    with a second way to be granted. The host, never the caller, chooses a
    read scope, and a shell an agent drives has no terminal, so a request that
    leaves the own bucket (`--project` naming another bucket, `--slug`,
    `--all-projects`, the global-pointer fallback) is granted only when
    `attended` (a person at the terminal) or the host set
    DAIMON_MODEL_CROSS_PROJECT, and never on a tenant-scoped home
    (DAIMON_TENANT_SCOPED). Otherwise it is refused out loud
    (`config.cli_scope_refusal`). `attended` is the caller's observation
    (`cli._observe.attended()`); this module never looks at a terminal.
    `cli._resolve_project` and `cli._refuses_caller_scope` call this and
    nothing else decides it.

    This is a SCOPE decision, not a read: it never refuses a checkout.
    `cli._resolve_project` resolves the project it reads through
    `config.resolve_read_project`, which does."""
    return _decide(slug=slug, all_projects=all_projects, project=project,
                   global_fallback=global_fallback,
                   granted=cli_grant(attended),
                   refusal=config.cli_scope_refusal(), refusal_ok=True)


def machine_sets() -> tuple[frozenset, frozenset]:
    """`(forgotten, foreign_pairs)`, the two machine-wide sets every verdict
    reads, from ONE walk of the teammates' published ledgers. `forgotten` is
    every local project's tombstones plus what teammates published;
    `foreign_pairs` is the `(kind, value_key)` pairs teammates still claim
    quarantined (own author and the `local` mirror excluded). Memoized in
    `store`, so a caller that needs them for many buckets asks once."""
    team = store.foreign_team()
    return (frozenset(store.all_forgotten_content_keys() | team.keys),
            team.quarantines)


def team_quarantines() -> tuple:
    """`(kind, author_dir, ts)` for each quarantine a teammate still claims:
    what `trust list --team` shows. Hashes and enums only, never a value."""
    return tuple((kind, author, ts)
                 for author, kind, ts in store.foreign_team().claims)


def foreign_pairs() -> frozenset:
    """The `(kind, value_key)` pairs teammates still claim quarantined: the
    second half of `machine_sets` for a caller that already holds the
    forgotten set (a judge given one) and must not walk the local ledgers
    again."""
    return store.foreign_team().quarantines


def forgotten_keys() -> frozenset:
    """The machine-wide forgotten set, the one `snapshot` reads: every local
    project's tombstones plus what teammates published."""
    return machine_sets()[0]


def forgotten_ids(resolutions) -> frozenset:
    """The refs of a `store.fold_resolutions` result whose latest event is a
    forget tombstone that still stands (`store.is_tombstone_status`, the
    predicate the forget writer and the tombstone readers use; a later reopen
    lifts it). A free-form status that merely starts with the word
    ("forgotten about it") is a resolution, not a tombstone. The one id rule,
    shared by `snapshot` and `judge`."""
    return store.tombstone_refs(resolutions)


def posture(name: str, health: Health, *, foreign: bool = False) -> ReadPosture:
    """What a reader does with ledger `name` (a ledger identity: a bucket
    ledger's file name or a declared machine ledger's id) in `health`: the
    registry's read column (`foreign` asks the column for a ledger read
    across buckets). An OK ledger is OPEN. A name the registry never declared
    raises LookupError: asking is a bug, not an empty answer."""
    return surfaces.read_posture(surfaces.ledger(name), health.value,
                                 foreign=foreign)


def unproven(health: Health) -> bool:
    """TRANSIENT or any UNREADABLE state: the ledger was not (fully) read, so
    the absence of a row proves nothing. OK, ABSENT and DEGRADED are proven."""
    return health in (Health.TRANSIENT, Health.UNREADABLE)


def _trust_index(project, read: jsonl.Read) -> tuple:
    """`(quarantine_ids, quarantine_items, health, detail)` for one bucket's
    trust ledger: the active quarantines as `{(kind, value_key):
    quarantine_id}`, the active ones that name an item id as `{item_id: (kind,
    quarantine_id, value_key)}`, and what the ledger is. `read` is `jsonl.read` of trust.jsonl; a fold that raises marks
    the ledger UNREADABLE, which closes the view. The one place the quarantine
    rule and that closing rule live, for `snapshot` and `_light` alike; the
    fold is `trust.records`, never a copy of it."""
    health, detail = read.health, read.detail
    try:
        records = trust.records(project_dir=project, read=read)
    except Exception as exc:  # noqa: BLE001 — a fold's raise is a health state
        records = {}
        health, detail = Health.UNREADABLE, f"fold raised {type(exc).__name__}"
    active = [r for r in records.values()
              if r.get("state") == "active" and r.get("value_key")]
    ids = {(r["kind"], r["value_key"]): r["quarantine_id"] for r in active}
    items = {r["item_id"]: (r["kind"], r["quarantine_id"], r["value_key"])
             for r in active if r.get("item_id")}
    return ids, items, health, detail


def snapshot(project) -> Snapshot:
    """Read every bucket ledger the registry declares once and fold it. Each
    fold runs in its own try: a raise marks that ledger UNREADABLE and empties
    its result, and the rest of the snapshot is unaffected. The folds take the
    rows already read (the ledgers' `rows=` seams), so no file is read twice.
    Checkpoints are never read here."""
    bucket = _bucket(project)
    names = surfaces.bucket_ledger_names()
    reads = {name: (jsonl.Read(Health.ABSENT, []) if bucket is None
                    else jsonl.read(bucket / name))
             for name in names}
    health = {name: read.health for name, read in reads.items()}
    details = {name: read.detail for name, read in reads.items() if read.detail}
    unscannable = {name: read.cannot_scan for name, read in reads.items()
                   if read.cannot_scan}

    def folded(name, build, default):
        try:
            return build()
        except Exception as exc:  # noqa: BLE001 — a fold's raise is a health state
            health[name] = Health.UNREADABLE
            details[name] = f"fold raised {type(exc).__name__}"
            return default

    rows = reads["events.jsonl"].rows
    resolutions = folded("events.jsonl",
                         lambda: store.fold_resolutions(rows), {})
    corroborations = folded("events.jsonl",
                            lambda: store.fold_corroborations(rows), {})
    (quarantine_ids, quarantine_items, health["trust.jsonl"],
     detail) = _trust_index(project, reads["trust.jsonl"])
    if detail:
        details["trust.jsonl"] = detail
    refut = reads["refutations.jsonl"]
    policy = folded(
        "refutations.jsonl",
        lambda: refutations.request_policy_history(
            project, rows=refut.rows,
            tombstone_rows=reads["request_policy_tombstones.jsonl"].rows,
            unscannable=refut.cannot_scan), frozenset())
    amend = folded(
        "amendments.jsonl",
        lambda: amendments.render_groups(amendments.records(
            project_dir=project, rows=reads["amendments.jsonl"].rows)), {})
    asks = folded(
        "requests.jsonl",
        lambda: requests.records(project_dir=project,
                                 rows=reads["requests.jsonl"].rows,
                                 policy=policy), {})

    def read_rulings():
        from . import briefing
        return briefing.rulings_read(project, read=refut)

    rulings = folded("refutations.jsonl", read_rulings, None)
    foreign_unproven: list = []
    healthy: dict = {}

    def machine():
        try:
            return machine_sets()
        except Exception:
            # A failure of the LOCAL forget fold keeps the old posture (the
            # events ledger is marked unreadable and the view stays open, #103).
            # A failure that is not the local fold's is the teammates' sets:
            # their pairs are unknown, and a reader that cannot prove what is
            # withheld must not open (O3), so the snapshot closes.
            local_failed = False
            try:
                store.all_forgotten_content_keys()
            except Exception:  # noqa: BLE001
                local_failed = True
            if local_failed:
                # the teammates' half is healthy and must keep withholding in
                # this degraded (open) snapshot: their forgets and pairs stay
                try:
                    team = store.foreign_team()
                    healthy.update(keys=team.keys, pairs=team.quarantines)
                except Exception:  # noqa: BLE001
                    foreign_unproven.append(True)
            else:
                foreign_unproven.append(True)
            raise

    forgotten, foreign = folded(
        "events.jsonl", machine, (frozenset(), frozenset()))
    if healthy:
        forgotten = forgotten | frozenset(healthy["keys"])
        foreign = foreign | frozenset(healthy["pairs"])
    ids = folded("events.jsonl", lambda: forgotten_ids(resolutions),
                 frozenset())
    incomplete = folded("events.jsonl", store.forgotten_incomplete,
                        frozenset())
    return Snapshot(
        forgotten=forgotten,
        opened_rows=tuple(r for r in rows if isinstance(r, dict)
                          and r.get("kind") == store.OPENED_KIND),
        quarantined=frozenset(quarantine_ids) | foreign,
        quarantine_ids=_frozen(quarantine_ids),
        quarantine_items=_frozen(quarantine_items),
        resolutions=_frozen(resolutions), amendments=_frozen(amend),
        corroborations=_frozen(corroborations), rulings=rulings,
        requests=_frozen(asks), health=_frozen(health),
        closed=bool(foreign_unproven) or any(
            posture(n, h) is ReadPosture.CLOSED for n, h in health.items()),
        details=_frozen(details), forgotten_ids=ids,
        unscannable=_frozen(unscannable),
        forgotten_incomplete=incomplete,
        index_closed=unproven(health["events.jsonl"]))


class LedgerState(NamedTuple):
    """What one ledger file is: its health, the detail (an errno name or a
    short reason) and why a scan could not vouch for it ("" when it can)."""
    health: Health
    detail: str
    unscannable: str


def ledger_states(project, names=None) -> dict:
    """Each bucket ledger file name of `project` (or just `names`) to its
    `LedgerState`. No fold, no rows: a caller that needs to say what is wrong
    with a ledger and what to do about it (`status`) asks here, never
    `jsonl.read`."""
    bucket = _bucket(project)
    out = {}
    for name in (names or surfaces.bucket_ledger_names()):
        read = (jsonl.Read(Health.ABSENT, []) if bucket is None
                else jsonl.read(bucket / name))
        out[name] = LedgerState(read.health, read.detail, read.cannot_scan)
    return out


@config.refuses_checkout("project")
def ledger_health(project) -> dict:
    """Each bucket ledger file name of `project` to what `jsonl.read` judges
    it, as the `Health` value word ("ok", "absent", "degraded", "transient",
    "unreadable"). A caller (anamnesis) asks before it writes whether the
    ledger it is about to append to can be trusted."""
    return {name: state.health.value
            for name, state in ledger_states(project).items()}


def _stat_key(path) -> tuple | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    # ctime too: a chmod that makes a ledger unreadable (or readable again)
    # moves it, and nothing else about the file.
    return (st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size)


@dataclass(frozen=True)
class Judge:
    """What one bucket's reader may see, as data a caller holds across many
    rows: the same `Snapshot` fields `classify` reads (the machine forgotten
    set, this bucket's forgotten ids and active quarantines, `closed`) and
    nothing else. `empty` is the fast path: when True no row of the bucket
    can be withheld, so a caller skips the per-row work. `empty` ignores
    `index_closed` on purpose: the bucket's own rows are not withheld for the
    briefing (D3), so a recall caller must check `index_closed` before taking
    the fast path, as `recall._judge_rows` and `recall._build` do."""

    snap: Snapshot

    @property
    def empty(self) -> bool:
        snap = self.snap
        return not (snap.closed or snap.forgotten or snap.forgotten_ids
                    or snap.quarantined)

    @property
    def closed(self) -> bool:
        return self.snap.closed

    @property
    def index_closed(self) -> bool:
        """This bucket's own events ledger is unproven (TRANSIENT or
        UNREADABLE): its tombstones cannot all be known. Separate from
        `closed` on purpose: only recall's build and query consult it (the
        index holds no rows for the bucket), so `why`, the viewer and the
        briefing keep reading the bucket through its good lines."""
        return self.snap.index_closed

    def verdict(self, fld: schema.ItemField, item) -> Visible | Withheld:
        return classify(fld, item, self.snap)


# (checkpoint root, slug) -> (memo key, Judge). Only OK or ABSENT ledgers are
# kept: a ledger that is unreadable or still failing is read again on the next
# call, so a repair or a retry shows at once.
_judge_memo: dict[tuple, tuple] = {}


def _is_bare_slug(slug) -> bool:
    """A bucket name: one path segment. A row stamp such as `/a/b` (a literal
    path from an older writer, or a hostile foreign file) would resolve against
    the working directory and judge the wrong bucket, so it is judged by the
    forgotten set alone."""
    return (isinstance(slug, str) and bool(slug) and slug not in (".", "..")
            and "/" not in slug and "\\" not in slug)


def _read_judge(slug, forgotten=None) -> tuple[Judge, bool]:
    """`(judge, memoizable)` for a bucket slug, read fresh. A fold that raises
    (the machine forgotten set, the teammates' pairs, this bucket's forgotten
    ids) cannot prove that nothing is forgotten or quarantined, so the judge
    is closed and not memoized. Both branches, the bucket's and the slug-less
    one, take the same machine-wide sets."""
    bucket = _bucket(slug) if slug else None
    proven = True
    try:
        if forgotten is None:
            forgotten, foreign = machine_sets()
        else:
            foreign = foreign_pairs()
    except Exception:  # noqa: BLE001
        forgotten, foreign, proven = (frozenset() if forgotten is None
                                      else forgotten), frozenset(), False
    if bucket is None:
        return (Judge(dataclasses.replace(Snapshot.empty(),
                                          forgotten=forgotten,
                                          quarantined=foreign,
                                          closed=not proven)), proven)
    trust_read = jsonl.read(bucket / "trust.jsonl")
    events_read = jsonl.read(bucket / "events.jsonl")
    ids, items, health, detail = _trust_index(slug, trust_read)
    try:
        folded = forgotten_ids(store.fold_resolutions(events_read.rows))
    except Exception:  # noqa: BLE001
        folded, proven = frozenset(), False
    # The light snapshot carries the two ledgers it reads: their health,
    # detail and why a scan could not vouch for them.
    reads = {"trust.jsonl": (health, detail, trust_read.cannot_scan),
             "events.jsonl": (events_read.health, events_read.detail,
                              events_read.cannot_scan)}
    snap = dataclasses.replace(
        Snapshot.empty(), forgotten=forgotten,
        quarantined=frozenset(ids) | foreign,
        quarantine_ids=_frozen(ids), quarantine_items=_frozen(items),
        forgotten_ids=folded,
        health=_frozen({**Snapshot.empty().health,
                        **{n: r[0] for n, r in reads.items()}}),
        details=_frozen({n: r[1] for n, r in reads.items() if r[1]}),
        unscannable=_frozen({n: r[2] for n, r in reads.items() if r[2]}),
        index_closed=unproven(events_read.health),
        closed=(posture("trust.jsonl", health) is ReadPosture.CLOSED
                or not proven))
    steady = (Health.OK, Health.ABSENT)
    return Judge(snap), (proven and health in steady
                         and events_read.health in steady)


def judge(slug, *, stamp=None, forgotten=None, incomplete=None) -> Judge:
    """The verdict source for one bucket (`slug`; None or a name with no
    bucket judges the forgotten set alone). Memoized on the stat of the
    bucket's `trust.jsonl` and `events.jsonl` and of everything that feeds the
    machine-wide forgotten set, so a warm call is a handful of `stat`s. An
    UNREADABLE or transient result is never memoized. `stamp` is
    `store.forgotten_stamp()` taken by a caller that judges many buckets in
    one pass (a build, a query, a listing), so it is computed once for the
    pass; `forgotten` is `forgotten_keys()` taken the same way. A trust ledger
    that is UNREADABLE or still failing after the retries (TRANSIENT, no rows)
    closes the judge: nothing can be proven not quarantined. `incomplete` is
    `store.forgotten_incomplete()` taken by the same caller for the same pass
    (a build, a query, a listing), so a judge does not walk every bucket's
    events ledger again to learn it."""
    if not _is_bare_slug(slug):
        slug = None   # a stamp that is not a bucket name routes nowhere
    bucket = _bucket(slug) if slug else None
    if bucket is None:
        return _read_judge(slug, forgotten)[0]
    memo_slot = (str(config.checkpoint_dir()), slug)
    key = (_stat_key(bucket / "trust.jsonl"), _stat_key(bucket / "events.jsonl"),
           stamp if stamp is not None else store.forgotten_stamp())
    hit = _judge_memo.get(memo_slot)
    if hit is not None and hit[0] == key:
        return hit[1]
    got, memoizable = _read_judge(slug, forgotten)
    # A judge built while some bucket's events ledger could not be read holds
    # a forget set that may be short; the stat key cannot see that ledger
    # become readable again (a permission fix changes no mtime or size), so it
    # is not kept (D10.2).
    still = (incomplete if incomplete is not None
             else store.forgotten_incomplete())
    if memoizable and not still:
        _judge_memo[memo_slot] = (key, got)
    else:
        _judge_memo.pop(memo_slot, None)
    return got


def _light(slug, forgotten, stamp=None, incomplete=None) -> Snapshot:
    """A snapshot with only what `classify` reads: the forgotten set the
    caller holds and the bucket's judgement (`judge`): its forgotten ids, its
    active quarantines and `closed`."""
    return dataclasses.replace(
        judge(slug, stamp=stamp, forgotten=forgotten,
              incomplete=incomplete).snap,
        forgotten=forgotten)


def _topic_text(checkpoint: dict, snap: Snapshot) -> str | None:
    """The active topic text of a checkpoint, or None when it has none or
    `classify` withholds it under `snap`."""
    context = checkpoint.get("working_context")
    topic = context.get("active_topic") if isinstance(context, dict) else None
    if not isinstance(topic, dict) or isinstance(
            classify(_TOPIC_FIELD, topic, snap), Withheld):
        return None
    shown = topic.get("text")
    return shown if isinstance(shown, str) else None


@dataclass(frozen=True)
class Peek:
    """What a listing may show of one checkpoint: the active topic text (None
    for no checkpoint, no topic and every withheld case) and how many list
    items a reader may see. A withheld item is in neither, so a count never
    reveals that one exists."""

    topic: str | None
    visible_items: int


def _peek_under(checkpoint: dict, snap: Snapshot) -> Peek:
    text = _topic_text(checkpoint, snap)
    count = sum(
        1 for fld, item in schema.iter_items(checkpoint, dicts_only=False)
        if not fld.singleton and isinstance(classify(fld, item, snap), Visible))
    return Peek(text, count)


def peek(checkpoint, slug, *, forgotten, stamp=None,
         snap: Snapshot | None = None) -> Peek:
    """The topic and the visible item count of a checkpoint the caller already
    holds, as a reader of bucket `slug` may see them. A hidden topic reads as
    an absent one (forgotten, quarantined, trust ledger unreadable). `forgotten`
    is `forgotten_keys()`, computed once by a caller that lists many buckets.
    It classifies with `classify` over a light snapshot, so a listing pays one
    small ledger read per bucket instead of a whole `snapshot`, and a row's
    other fields, its topic and its count come from the same read of the
    checkpoint. Never raises for data health."""
    if not isinstance(checkpoint, dict):
        return Peek(None, 0)
    return _peek_under(checkpoint, snap if snap is not None
                       else _light(slug, forgotten, stamp))


@dataclass(frozen=True)
class Listed:
    """One bucket of a project listing: the envelope furniture of its latest
    pointer plus its `Peek`. `readable` is False for a torn pointer, which
    stays listed (hiding a bucket would read as no such project)."""

    slug: str
    mtime: float
    readable: bool
    name: Any
    session_id: Any
    created: Any
    git_branch: Any
    peek: Peek
    closed: bool = False


def projects(own: str | None, *, own_only: bool = False) -> tuple[Listed, ...]:
    """The buckets a caller may list (`buckets(own)`, the one tenant rule), each
    with its latest pointer's envelope and `peek`. A checkpoint body is read
    only for an allowed bucket: another tenant's pointer is never opened.
    Unsorted; ordering is a display concern."""
    forgotten = forgotten_keys()
    stamp = store.forgotten_stamp()   # once for the listing, not per bucket
    incomplete = store.forgotten_incomplete()   # likewise
    out = []
    for b in store.list_buckets(only=frozenset(buckets(own,
                                                       own_only=own_only))):
        cp = b["checkpoint"]
        data = cp if isinstance(cp, dict) else {}
        # One light snapshot per bucket serves the peek AND the closed flag
        # (a torn pointer's bucket can still have a trust ledger that
        # cannot be read).
        snap = _light(b["slug"], forgotten, stamp, incomplete)
        out.append(Listed(
            b["slug"], b["mtime"], cp is not None, data.get("project_name"),
            data.get("session_id"), data.get("created"),
            data.get("git_branch"),
            peek(cp, b["slug"], forgotten=forgotten, stamp=stamp, snap=snap)
            if cp is not None else Peek(None, 0),
            snap.closed))
    return tuple(out)


def forgotten_notes() -> tuple[str, ...]:
    """`forget-incomplete` when some bucket's events ledger cannot be read, so
    the machine-wide forget set may be missing a tombstone; else nothing."""
    return (display.forget_incomplete_note(),) if store.forgotten_incomplete() \
        else ()


def projects_notes(own: str | None, listed=None, *,
                   own_only: bool = False) -> tuple[str, ...]:
    """The notes a project listing carries: `projects-closed` for the listed
    buckets whose trust ledger cannot be read (a count, except under tenant
    scope, where it would count buckets the caller may not list),
    `stray-dirs` for store directories that are not a bucket (#1294), and
    `forget-incomplete`. `listed` is the caller's `projects(own)` when it
    already holds it."""
    listed = projects(own, own_only=own_only) if listed is None else listed
    closed = sum(1 for b in listed if b.closed)
    lines = []
    if closed:
        lines.append(display.projects_closed_note(
            closed, config.tenant_scoped() or own_only))
    strays = store.bucket_dirs().strays
    if strays:
        lines.append(display.stray_dirs_note(
            len(strays), config.tenant_scoped() or own_only))
    return display.cap_notes([*lines, *forgotten_notes()])


def team_notes(project=None) -> tuple[str, ...]:
    """`team-closed` when `project`'s own events ledger cannot be read (no
    teammate is shown), `author-skipped` for the teammates' published
    ledgers: an author whose tombstone or quarantine ledger cannot be proven
    (unreadable, over the cap, or a torn tail) is not admitted (O3)."""
    tombs = store.foreign_tombstones()
    lines = []
    if project is not None:
        bucket = _bucket(project)
        if bucket is not None and unproven(
                jsonl.read(bucket / "events.jsonl").health):
            lines.append(display.team_closed_note())
    if tombs.unproven:
        lines.append(display.author_skipped_note())
    return tuple(lines)


# ---- classify / live ------------------------------------------------------


def _entry(item) -> dict:
    """The dict a checkpoint entry matches as: a bare string (a
    contradictions_flagged entry may be one) is its own text."""
    if isinstance(item, dict):
        return item
    if isinstance(item, str):
        return {"text": item}
    return {}


def _known_keys(text: str) -> list[str]:
    """Every key `text` may be held under, the current one first."""
    key = normalize.content_key(text)
    return [key] + sorted(normalize.content_keys(text) - {key})


def _value_keys(entry: dict) -> list[str]:
    keys = []
    for name in schema.VALUE_FIELDS:
        value = entry.get(name)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            # The key written today first, then any key a stored tombstone or
            # quarantine may still hold for the same text (#1434).
            keys.extend(_known_keys(text))
    return keys


def classify(field: schema.ItemField, item, snap: Snapshot) -> Visible | Withheld:
    """Visible or Withheld, by canonical value over `schema.VALUE_FIELDS`.

    Precedence: a closed snapshot withholds everything, then a forgotten
    value (value-only, any field), then a quarantine (scoped to the field's
    kind). An item whose id is in `snap.forgotten_ids` is forgotten too, even
    when its value is no longer the one that was tombstoned. A value that is
    both forgotten and quarantined is reported as forgotten: there is nothing
    left to review. The reason is returned so the exact-id history verbs
    (`why`, `blame`, the viewer's why page) can say `forgotten` for the one id
    asked about; every listing (`open`, `match`, `diff`, recall) drops a
    forgotten item as if it were absent."""
    entry = _entry(item)
    raw_id = entry.get("id")
    item_id = str(raw_id) if raw_id else None
    keys = _value_keys(entry)
    if snap.closed:
        return Withheld(item_id, field.kind, "closed", None,
                        keys[0] if keys else "")
    for key in keys:
        if key in snap.forgotten:
            return Withheld(item_id, field.kind, "forgotten", None, key)
    if item_id is not None and item_id in snap.forgotten_ids:
        return Withheld(item_id, field.kind, "forgotten", None,
                        keys[0] if keys else "")
    for key in keys:
        if (field.kind, key) in snap.quarantined:
            return Withheld(item_id, field.kind, "quarantine",
                            snap.quarantine_ids.get((field.kind, key)), key)
    return Visible(item)


def closing_event(item, snap: Snapshot):
    """The resolution event that closes this loop, or None when it is open.
    An id-bearing item binds to a resolution by its own id or not at all (it
    never takes the fuzzy path, even on an exact text coincidence). An
    id-less (legacy) item is closed when its text is the same item as a
    resolved, non-id-shaped ref's recorded text."""
    if not isinstance(item, dict):
        return None
    if item.get("id"):
        if item["id"] in snap.resolved_refs:
            return snap.resolutions[item["id"]]
        return None
    text = str(item.get("text") or "").strip()
    pool = snap.fuzzy_events
    if not text or not pool:
        return None
    generic = carry._generic_terms([t for t, _e in pool] + [text])
    for cand_text, evt in pool:
        if carry._same_item(text, cand_text, generic):
            return evt
    return None


def live(item, snap: Snapshot) -> bool:
    """Is this loop still open? See `closing_event`."""
    return closing_event(item, snap) is None


def prose_verdict(text, snap: Snapshot, *,
                  closed_masks: bool = True) -> Withheld | None:
    """The `Withheld` for free text taken whole, or None when it may be shown.
    The canonical value of the whole string is matched against the forgotten
    set and any quarantine, whatever its kind. A closed snapshot withholds all
    prose unless `closed_masks` is False: a caller whose prose is
    human-ratified policy (the standing rulings) keeps showing it when the
    trust ledger is unreadable, and still masks what is provably forgotten or
    quarantined. The result names a reason and a record, never the value."""
    stripped = str(text or "").strip()
    if snap.closed and closed_masks:
        return Withheld(None, "prose", "closed", None, "")
    if not stripped:
        return None
    keys = _known_keys(stripped)
    for key in keys:
        if key in snap.forgotten:
            return Withheld(None, "prose", "forgotten", None, key)
    for key in keys:
        if key in snap.quarantined_keys:
            # Membership by key, whatever the kind; the id is the reader's own
            # record's when it holds the pair, and None for a teammate's.
            own = next((qid for (_kind, value_key), qid
                        in snap.quarantine_ids.items() if value_key == key),
                       None)
            return Withheld(None, "prose", "quarantine", own, key)
    return None


def prose_withheld(text, snap: Snapshot) -> bool:
    """Would this free text, taken whole, be a withheld value? A closed
    snapshot withholds all prose."""
    return prose_verdict(text, snap) is not None


# ---- projections ----------------------------------------------------------


def _projection(item) -> dict | None:
    """What a withheld item may still say about how it was captured, with no
    text: its quote receipt when that is structurally valid (outcome, verifier,
    source locator, digest and bound message ids, none of which is the value)
    and the origin stamps. An invalid receipt is dropped whole, since its
    fields are unchecked."""
    if not isinstance(item, dict):
        return None
    receipt = item.get("quote_provenance")

    def stamp(name):
        value = item.get(name)
        return value if isinstance(value, str) else None

    return {"quote_provenance": (copy.deepcopy(receipt)
                                 if provenance.valid_quote_receipt(receipt)
                                 else None),
            "origin_session": stamp("origin_session"),
            "origin_author": stamp("origin_author")}


# Item keys that keep their line breaks in a reader's copy. `quote` and `scene`
# are one-lined at render (`display.quote_span`). `text` is a designed
# multi-line shape (a **Problem:** / **Fix:** item that select cuts by section,
# `briefing.truncate_preserving_sections`), so its renderers put it on one line
# at composition (`briefing._line`, the rich panels, the topic lines).
MULTILINE_KEYS = ("quote", "scene", "text")


def _filter(raw: dict, snap: Snapshot, live_only: bool):
    """A copy of one checkpoint with withheld items removed; returns
    (copy, withheld, suppressed)."""
    out = copy.deepcopy(raw)
    withheld: list = []
    suppressed = 0
    for fld, value in schema.iter_fields(out):
        block = out[fld.section]
        if fld.singleton:
            if not isinstance(value, dict):
                continue
            verdict = classify(fld, value, snap)
            if isinstance(verdict, Withheld):
                withheld.append(dataclasses.replace(
                    verdict, receipt=_projection(value)))
                del block[fld.key]
            continue
        if not isinstance(value, list):
            continue
        kept = []
        # #1502: look-alike verify items are one loop shown once, so a
        # resolution recorded against ANY of them closes the whole group.
        closed_twin: set = set()
        if live_only and (fld.section, fld.key) == (
                "working_context", "open_questions"):
            for group in carry.twin_groups(value):
                members = [value[i] for i in group]
                if any(not live(m, snap) for m in members):
                    closed_twin.update(id(m) for m in members)
        for item in value:
            verdict = classify(fld, item, snap)
            if isinstance(verdict, Withheld):
                withheld.append(dataclasses.replace(
                    verdict, receipt=_projection(item)))
            elif live_only and (not live(item, snap)
                                or id(item) in closed_twin):
                suppressed += 1
            else:
                kept.append(item)
        block[fld.key] = kept
    # The copy is what a reader shows: no stored item can carry a terminal
    # instruction or a line break through it. Flat by default
    # (`display.line_tree`), so a field nobody declared cannot add a line to
    # a renderer; only the keys in `MULTILINE_KEYS` keep their breaks.
    display.line_tree(out, keep=MULTILINE_KEYS)
    return out, tuple(withheld), suppressed


def _opened(raw, snap: Snapshot, live_only: bool,
            route: store.Route = store.Route.OWN,
            fell_back: bool = False) -> Opened:
    if not isinstance(raw, dict):
        return Opened(None, (), 0, snap, route, fell_back)
    copy_, withheld, suppressed = _filter(raw, snap, live_only)
    door = raw.get(schema.CAPTURE_DOOR)
    return Opened(copy_, withheld, suppressed, snap, route, fell_back,
                  door if isinstance(door, str) else None)


def _bucket_files(slug: str) -> Iterator[tuple[Path, dict | None]]:
    """Every session file of bucket `slug` in the flat store, as `(path,
    payload)`, and `(path, None)` for a file that does not parse. Membership
    is the payload's own `project_slug`, as in `store.project_surfaces`: the
    flat dir holds every project's sessions side by side."""
    try:
        files = store._session_files(config.checkpoint_dir())
    except OSError:
        files = []
    stamps = store.stamp_slugs(slug)
    for path in files:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            yield path, None
            continue
        if isinstance(raw, dict) and raw.get("project_slug") in stamps:
            yield path, raw


def imported(opened: Opened) -> Imported | None:
    """#1236: the import facts of an opened body, for a body renderer. None
    for a live capture (no door, as every live door and every old checkpoint
    leaves it). For the import door: how many of the body's project's session
    files came through it (the body counted whatever the walk finds, since it
    is the served one), whether a live capture of the project is on disk,
    and when the body's session ended. The walk over the bucket's files runs
    here and only here, never in `open`: an existence check or a reader-notes
    path pays nothing for it. The bucket is the body's own slug, never a
    wider set."""
    raw = opened.checkpoint
    if (opened.door != schema.CAPTURE_DOOR_IMPORT
            or not isinstance(raw, dict)):
        return None
    slug = raw.get("project_slug")
    others, live_seen = 0, False
    if isinstance(slug, str):
        for _path, payload in _bucket_files(slug):
            if payload is None:
                continue
            if schema.CAPTURE_DOOR not in payload:
                live_seen = True
            elif (payload.get(schema.CAPTURE_DOOR) == schema.CAPTURE_DOOR_IMPORT
                  and payload.get("session_id") != raw.get("session_id")):
                others += 1
    return Imported(others + 1, raw.get("created"), live_seen)


def pending_loops(project, raw, *, rows=None, resolutions=None) -> list:
    """The loops opened since the checkpoint body `raw` was written
    (`store.pending_opens`), as items. Pending-ness is computed from the row's
    `order` against the body's `created`, never stored. `rows` and
    `resolutions` are the caller's own read of the ledger (the snapshot's),
    read here when not given. A project with no body yet counts every live
    row as pending: its first write absorbs them, and until then forget must
    still reach them."""
    if rows is None:
        rows = store.jsonl_rows(store._events_path(store._resolved(project)))
    if resolutions is None:
        resolutions = store.fold_resolutions(rows)
    return store.pending_opens(
        rows, resolutions=resolutions,
        since_ns=store.created_ns((raw or {}).get("created")) or 0)


def with_pending(project, raw, *, rows=None, resolutions=None):
    """`raw`, a project's latest checkpoint body, with its pending loops
    appended to its open questions. The checkpoint chain owns loop existence;
    an `opened` row owns a loop only until the next write absorbs it. A body
    that already holds the loop (by id, or by its exact text) is left as it
    is. No body, no merge: there is nothing to append to."""
    if not isinstance(raw, dict):
        return raw
    pending = pending_loops(project, raw, rows=rows, resolutions=resolutions)
    if not pending:
        return raw
    questions = (raw.setdefault("working_context", {})
                 .setdefault("open_questions", []))
    held_ids = {i.get("id") for i in questions if isinstance(i, dict)}
    held_text = {i.get("text") for i in questions if isinstance(i, dict)}
    questions.extend(i for i in pending
                     if i["id"] not in held_ids and i["text"] not in held_text)
    return raw


def open_children(project, parent: str) -> list:
    """The live loops opened as a step of `parent` (a request or a loop id),
    pending or already in a checkpoint, as items. Live is what the reader may
    see and a resolution has not closed: the same filter the briefing runs.
    The link is read off the `opened` rows by loop id, so it survives
    absorption and rewording."""
    snap = snapshot(project)
    ids = {loop for loop, owner in store.opened_parents(
        snap.opened_rows).items() if owner == parent}
    if not ids:
        return []
    body = open(project, live=True).checkpoint
    questions = ((body or {}).get("working_context") or {}).get(
        "open_questions") or []
    return [i for i in questions if isinstance(i, dict) and i.get("id") in ids]


def open(project, *, live: bool,  # noqa: A001 — the projection's name
         route: store.Route = store.Route.OWN) -> Opened:
    """The project's latest checkpoint through the view. `live` is required:
    True also drops loops a resolution closed (counted in `suppressed`),
    False keeps them. `route` is the store route: OWN (the default) reads the
    project's own pointer only, OWN_ELSE_GLOBAL may serve the global pointer,
    and `Opened.fell_back` says whether it did. `project` may be a bare slug.
    The snapshot is always the reader's own, whichever body was served.
    `Opened.door` (#1236) says when the body is imported history; the
    counted facts are `imported(opened)`, on demand."""
    snap = snapshot(project)
    got = store.read_latest_result(project_dir=project, route=route,
                                   admit=store.Admit.ANY)
    body = got.checkpoint
    if not got.fell_back:
        body = with_pending(project, body, rows=snap.opened_rows,
                            resolutions=snap.resolutions)
    return _opened(body, snap, live, route, got.fell_back)


@dataclass(frozen=True)
class Pointer:
    """One rotation pointer of a bucket (`latest`, `prev-N`) through the view.
    `meta` is its envelope and `opened` its body judged like `open`; both are
    None / empty-bodied when the file is torn (`readable` False), which stays
    listed so a short window is not mistaken for a complete one."""

    ref: str
    readable: bool
    meta: store.Meta | None
    opened: Opened


def _pointer_order(path) -> int:
    ref = path.name.removesuffix(".json")
    return 0 if ref == "latest" else int(ref.split("-")[1])


def pointers(project, *, snap: Snapshot | None = None) -> tuple[Pointer, ...]:
    """The project's pointer window, `latest` then `prev-1`, `prev-2`, ..., each
    through the view with one shared snapshot (`snap`, or a fresh full one: a
    caller that already holds the snapshot of its read passes it). Torn
    pointers are listed unreadable; a project with no bucket has none."""
    bucket = _bucket(project)
    if bucket is None:
        return ()
    try:
        paths = sorted((p for p in bucket.iterdir()
                        if store._POINTER_RE.match(p.name)),
                       key=_pointer_order)
    except OSError:
        return ()
    snap = snap if snap is not None else snapshot(project)
    out = []
    for path in paths:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None
        meta = (store.Meta(*(raw.get(n) for n in store.Meta._fields))
                if isinstance(raw, dict) else None)
        out.append(Pointer(path.name.removesuffix(".json"), meta is not None,
                           meta, _opened(raw if meta else None, snap, False)))
    return tuple(out)


@dataclass(frozen=True)
class SessionRow:
    """One session file in a listing: the file stem, the `created` stamp and
    the topic a reader may see (None when absent or withheld)."""

    session_id: str
    created: Any
    topic: str | None


@dataclass(frozen=True)
class Sessions:
    """`rows` newest first; `unreadable` counts session files that cannot be
    parsed (their project cannot be told, so every project is told; under tenant
    scope none is counted); `notes` are the ledger-health lines of the snapshot the topics were judged by."""

    rows: tuple
    unreadable: int
    notes: tuple


def sessions(project) -> Sessions:
    """A light listing of the project's session files: no body is copied or
    filtered, only each topic is classified. Membership is the payload's
    `project_slug`, as in `store.project_surfaces`; a file that does not parse
    is counted, since nothing says whose it was. Under tenant scope (#899) it
    is not counted: a count of files the caller cannot attribute to its own
    bucket would report activity in buckets it may not see."""
    scope = read_scope(project)
    if not isinstance(scope, Own):
        return Sessions((), 0, ())      # Denied: no bucket, so no file is its
    slug = scope.own
    snap = snapshot(project)
    tenant_scoped = config.tenant_scoped()
    rows, unreadable = [], 0
    for path, raw in _bucket_files(slug):
        if raw is None:
            if not tenant_scoped:
                unreadable += 1
            continue
        rows.append(SessionRow(path.stem, raw.get("created"),
                               _topic_text(raw, snap)))

    def newest(row: SessionRow):
        return (row.created if isinstance(row.created, str) else "",
                row.session_id)

    rows.sort(key=newest, reverse=True)
    return Sessions(tuple(rows), unreadable, snap.notes())


def open_sessions(project, session_ids, *, live: bool,
                  snap: Snapshot | None = None) -> dict:
    """`{session_id: Opened}` for the named session files that exist, parse and
    belong to the project, one snapshot for all (`snap`, or a fresh full one).
    An id that names nothing the caller may open (a torn file, another
    project's, an escape from the store) is absent from the result."""
    scope = read_scope(project)
    if not isinstance(scope, Own):
        return {}                       # Denied: no bucket, so no file is its
    slug = scope.own
    snap = snap if snap is not None else snapshot(project)
    out = {}
    stamps = store.stamp_slugs(slug)
    for sid in session_ids:
        raw = (store.read_checkpoint(sid)
               if sid and sid == store._safe_name(sid) else None)
        if isinstance(raw, dict) and raw.get("project_slug") in stamps:
            out[sid] = _opened(raw, snap, live)
    return out


# ---- receipt check ----------------------------------------------------------

_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,63}$")


def receipt_state(checkpoint) -> dict:
    """The viewer's tamper check of one checkpoint's receipt: `{"state":
    "unsigned" | "missing" | "match" | "mismatch", "detail": str | None}`. The
    sidecar (`<session_id>.receipt`) must be present and its outputs_hash must
    cover the bytes of the session's ROOT file (`<checkpoint dir>/
    <session_id>.json`): a receipt is a statement about a SESSION, not about
    whichever pointer copy was opened, and only the final root bytes are
    bound. No `receipts` marker is quiet (unsigned); a broken claim is loud.
    Signature verification is `daimon verify-receipt` and needs the vitni CLI;
    this is a file read and a sha256. Never raises."""
    if not isinstance(checkpoint, dict) or checkpoint.get("receipts") is not True:
        return {"state": "unsigned", "detail": None}
    sid = checkpoint.get("session_id")
    # sid arrives from file content and is about to be joined to a path, twice.
    if not isinstance(sid, str) or not _SESSION_ID_RE.fullmatch(sid):
        return {"state": "missing", "detail": None}
    root = config.checkpoint_dir() / f"{sid}.json"
    sidecar = root.with_suffix(".receipt")
    try:
        want = json.loads(sidecar.read_text(encoding="utf-8"))["receipt"]["outputs_hash"]
        if not isinstance(want, str):
            raise KeyError("outputs_hash")
    except FileNotFoundError:
        return {"state": "missing", "detail": None}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {"state": "missing",
                "detail": f"{sidecar.name} is not a readable receipt"}
    except (KeyError, TypeError):
        # The sidecar parsed as JSON and just does not carry outputs_hash: not
        # an unreadable file, so it gets no detail claiming otherwise.
        return {"state": "missing", "detail": None}
    try:
        got = multihash.sha256(root.read_bytes())
    except OSError:
        return {"state": "missing", "detail": None}
    return {"state": "match" if got == want else "mismatch", "detail": None}


# ---- ledger rows ------------------------------------------------------------

# The marker `store.scrub_event_fields` leaves where a forgotten value was: it
# carries the tombstoned key, so a reader never shows it.
_MARKER_HEAD, _MARKER_TAIL = store._FORGOTTEN_FIELD_MARKER.split("{}")
_SCRUBBED = re.compile(
    re.escape(_MARKER_HEAD) + "[0-9a-f]+" + re.escape(_MARKER_TAIL))


@dataclass(frozen=True)
class Event:
    """One `events.jsonl` row. `note`, `item_text` and `status` are the
    declared prose columns, already judged: a quarantined or closed value is
    the withheld marker, a forgotten or scrubbed one is None. A forget
    tombstone (`tombstone`) has the bare status `forgotten` and no item text:
    its status names the key of the value it tombstones. A column that is not
    text is None."""

    ts: str | None
    kind: str | None
    item_ref: str | None
    status: str | None
    source: str | None
    note: str | None
    item_text: str | None
    tombstone: bool = False
    # The row's stable identifier; None for a row written before the ledger
    # carried one (an absent key is data, scar 0042).
    event_id: str | None = None


@dataclass(frozen=True)
class Verification:
    """One `verification.jsonl` row: a pointer and a reason code, never the
    rejected text (the ledger holds no plaintext, so nothing here is judged)."""

    ts: str | None
    item_ref: str | None
    check: str | None
    reason: str | None


def _text(value) -> str | None:
    return value if isinstance(value, str) and value else None


def _judged(value, snap: Snapshot, *, closed_masks: bool) -> str | None:
    """A prose column as a reader may see it: None for absent, forgotten or
    scrubbed text, the withheld marker for a quarantined (or, when
    `closed_masks`, any value under a closed snapshot), else the text."""
    text = _text(value)
    if text is None or _SCRUBBED.search(text):
        return None
    verdict = prose_verdict(text, snap, closed_masks=closed_masks)
    if verdict is None:
        return text
    return None if verdict.reason == "forgotten" else display.withheld_marker(
        verdict)


def _event(row: dict, snap: Snapshot) -> Event:
    status = _text(row.get("status"))
    tombstone = store.is_tombstone_status(status)
    if tombstone:
        status, item_text = "forgotten", None
    else:
        # Status is a lifecycle word, not an item value: a closed ledger does
        # not mask it, a forgotten or quarantined whole value does. A scrubbed
        # status keeps the class token `scrub_event_fields` preserved.
        status = _judged(_SCRUBBED.sub("", status).strip() if status else None,
                         snap, closed_masks=False)
        item_text = _judged(row.get("item_text"), snap, closed_masks=True)
    return Event(_text(row.get("ts")), _text(row.get("kind")),
                 _text(row.get("item_ref")), status, _text(row.get("source")),
                 _judged(row.get("note"), snap, closed_masks=False),
                 item_text, tombstone, _text(row.get("event_id")))


def events(project, *, snap: Snapshot | None = None) -> tuple[Event, ...]:
    """The project's `events.jsonl` rows in file order, the prose columns
    judged over one snapshot (`snap`, or a fresh one: a caller that already
    holds the snapshot of its read passes it). Notes are human prose, so they
    stay readable when the trust ledger is unreadable; an item value does not.
    An absent ledger is no rows; torn lines and non-object rows are skipped.

    A forget's key row (`store.is_key_ref`) is bookkeeping with no reader, so
    it is never shown: this is the one display filter, on the same predicate
    the item fold uses, and every feed built on `events` inherits it."""
    bucket = _bucket(project)
    if bucket is None:
        return ()
    snap = snap if snap is not None else snapshot(project)
    return tuple(_event(row, snap)
                 for row in jsonl.read(bucket / "events.jsonl").rows
                 if isinstance(row, dict)
                 and not store.is_key_ref(row.get("item_ref")))


def latest_event(snap: Snapshot, item_id: str) -> Event | None:
    """The judged latest lifecycle event of a ref, the one `snap.resolutions`
    folded to (None for a ref with none). The lifecycle word of the same ref
    comes from the same row (`lifecycle_word(snap.resolutions.get(ref))`)."""
    row = snap.resolutions.get(item_id)
    return _event(row, snap) if row is not None else None


def item_events(project, item_id: str, *,
                snap: Snapshot | None = None) -> tuple[Event, ...]:
    """The `events.jsonl` rows addressed to EXACTLY `item_id`, judged like
    `events` and in the order the lifecycle fold uses (`store.fold_item_events`:
    by `ts`, an unstamped row oldest, file position breaking a tie), never in
    file order. A namespaced ref (a corroboration row) never answers for the
    bare id. No bucket or no ref is no rows."""
    bucket = _bucket(project)
    if bucket is None or not item_id:
        return ()
    snap = snap if snap is not None else snapshot(project)
    rows = store.fold_item_events(
        jsonl.read(bucket / "events.jsonl").rows, item_id)
    return tuple(_event(row, snap) for row in rows)


def verifications(project) -> tuple[Verification, ...]:
    """The project's `verification.jsonl` rows in file order. The ledger holds
    pointers and reason codes only, so the rows pass through typed."""
    bucket = _bucket(project)
    if bucket is None:
        return ()
    return tuple(
        Verification(_text(row.get("ts")), _text(row.get("item_ref")),
                     _text(row.get("check")), _text(row.get("reason")))
        for row in jsonl.read(bucket / "verification.jsonl").rows
        if isinstance(row, dict))


def team(project, *, live: bool) -> tuple:
    """`((author, Opened), ...)` for the teammates' newest checkpoints
    (`store.read_team`, which has already applied the inbound gate)."""
    snap = snapshot(project)
    return tuple((author, _opened(raw, snap, live))
                 for author, raw in store.read_team(project_dir=project))


def _occurrence(raw: dict) -> tuple:
    return (raw.get("session_id"), raw.get("created"))


_FIELD_BY_KIND = {f.kind: f for f in schema.ITEM_FIELDS}


def _field_for(kind) -> schema.ItemField:
    """The field of an index row's kind. A kind the table does not know is
    judged by value alone (no quarantine is scoped to it), never skipped."""
    got = _FIELD_BY_KIND.get(kind)
    return got if got is not None else schema.ItemField(
        "", "", False, str(kind), None, False, False)


def _iso(epoch) -> str | None:
    """The `created` stamp of an index row's epoch, in the checkpoint format."""
    try:
        return datetime.fromtimestamp(
            float(epoch), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _epoch(created) -> float:
    """Sort key of a `created` stamp: its epoch, or 0.0 when it has none (an
    unstamped copy is the oldest)."""
    return store._created_epoch(created) or 0.0


def _meta_of(checkpoint: dict) -> store.Meta:
    return store.Meta(*(checkpoint.get(n) for n in store.Meta._fields))


def _holds(opened: Opened, wanted) -> dict:
    """What one opened checkpoint holds of `wanted` ids: `(field, item)` for a
    copy the reader may see, the `Withheld` for one it may not. A visible copy
    comes first when an id is held twice."""
    out: dict = {}
    if isinstance(opened.checkpoint, dict):
        for fld, item in schema.iter_items(opened.checkpoint):
            item_id = item.get("id")
            if isinstance(item_id, str) and item_id in wanted \
                    and item_id not in out:
                out[item_id] = (fld, item)
    for verdict in opened.withheld:
        if verdict.item_id in wanted and verdict.item_id not in out:
            out[verdict.item_id] = verdict
    return out


def _lookup_withheld(verdict: Withheld, item_id: str, notes: tuple = ()) -> Withheld:
    """A `Withheld` as a lookup hands it out. A forgotten value's key never
    travels (scar 0119): it names the value it tombstones."""
    return Withheld(item_id, verdict.kind, verdict.reason,
                    verdict.quarantine_id,
                    "" if verdict.reason == "forgotten" else verdict.value_key,
                    notes, verdict.receipt)


def _session_state(session_id, slug) -> str:
    """What an index row's session file is to this project, for a row the
    session-file reader did not open: `missing` (no local file under that
    name: a teammate's mirrored checkpoint, H12), `stampless` (a local file
    with no project stamp: a legacy file recall attributed through the bucket
    pointer, H12), `torn` (a local file that does not parse), `foreign` (a
    file stamped for another project). Only the first two are answered from
    the row; the last two name nothing of the value."""
    if not (isinstance(session_id, str) and session_id
            and session_id == store._safe_name(session_id)):
        return "missing"
    if not (config.checkpoint_dir() / f"{session_id}.json").is_file():
        return "missing"
    raw = store.read_checkpoint(session_id)
    if not isinstance(raw, dict):
        return "torn"
    stamp = raw.get("project_slug")
    if not stamp:
        return "stampless"
    return "missing" if store.stamp_matches(stamp, slug) else "foreign"


_INDEX_ONLY = {"missing": "team-mirror", "stampless": "pointer-attributed-legacy"}
_ROW_NOTES = {"torn": "unreadable", "foreign": "foreign-stamp"}


def _answer_from_row(row: dict, item_id: str, snap: Snapshot,
                     occurrences: tuple, state: str) -> Found | Withheld:
    """An index row whose file the view cannot open, classified at read time
    like any other copy (H12): the row is never handed out as it stands."""
    fld = _field_for(row.get("kind"))
    item = {"id": item_id, "text": row.get("text"), "trust": row.get("trust"),
            "quote": row.get("quote") or None,
            "origin_session": row.get("session_id"),
            "project_slug": row.get("project_slug")}
    verdict = classify(fld, item, snap)
    if isinstance(verdict, Withheld):
        return _lookup_withheld(verdict, item_id)
    display.line_tree(item, keep=MULTILINE_KEYS)
    meta = store.Meta(
        row.get("session_id"), _iso(row.get("created")), row.get("author"),
        None, row.get("project_slug"), None, None, None, None, None, None)
    return Found(item, fld, occurrences, meta, "index",
                 (f"index_only:{_INDEX_ONLY[state]}",))


def lookup_many(project, ids, *, snap: Snapshot | None = None,
                window: tuple | None = None
                ) -> dict[str, Found | Withheld | Absent]:
    """Exact-id read of this project's own items, in four tiers, bounded by
    the bucket and never by the machine.

    1. The pointer window (`pointers`, bucket-local, DAIMON_CHECKPOINT_HISTORY
       deep): a visible copy is found by walking the opened body, a withheld
       one in `Opened.withheld`. The newest `created` epoch wins; a copy with
       no usable stamp is the oldest.
    2. The index locator (`index_locate`, read-only, never refreshed): the
       ids tier 1 did not find are located, their session files opened in one
       `open_sessions` call and each id classified from the newest file that
       still holds it (a stale row is skipped). A row whose file is not local
       or carries no slug stamp is answered from the row (`source="index"`),
       classified at read time.
    3. Hints: `snap.forgotten_ids` (a tombstone that still stands) and
       `snap.quarantine_items` (an active quarantine that named the id).
    4. `Absent`.

    A closed snapshot (the trust ledger cannot be read) skips tiers 2 and 3
    and says so in `Absent.notes`. `snap` defaults to the bucket's light
    judge snapshot; `window` is a pointer window the caller already holds.
    Every asked id is a key of the result, once."""
    wanted = list(dict.fromkeys(i for i in ids if isinstance(i, str) and i))
    if not wanted:
        return {}
    slug = store.project_bucket(project)
    snap = snap if snap is not None else judge(slug).snap
    window = (window if window is not None
              else pointers(project, snap=snap))
    notes: tuple = ("pointer_unreadable",) if any(
        not p.readable for p in window) else ()
    want = frozenset(wanted)

    # tier 1: the window. id -> [(epoch, order, session id, created, hold)]
    seen: dict[str, list] = {}
    for order, ptr in enumerate(window):
        if not ptr.readable or ptr.meta is None:
            continue
        stamp = (ptr.opened.checkpoint or {}).get("created", ptr.meta.created)
        for item_id, hold in _holds(ptr.opened, want).items():
            seen.setdefault(item_id, []).append(
                (_epoch(stamp), order, ptr.meta.session_id or ptr.ref, stamp,
                 hold, ptr))
    out: dict = {}
    for item_id, copies in seen.items():
        copies.sort(key=lambda c: (-c[0], c[1]))
        best = copies[0]
        if isinstance(best[4], Withheld):
            out[item_id] = _lookup_withheld(best[4], item_id)
            continue
        distinct: dict = {}
        for epoch, _o, sid, created, _h, _p in copies:
            distinct.setdefault(sid, (epoch, created))
        fld, item = best[4]
        out[item_id] = Found(
            item, fld, tuple((sid, c) for sid, (_e, c) in distinct.items()),
            best[5].meta, "pointer")

    # tier 2: the locator, once for the batch
    located: dict = {}
    if not snap.closed:
        got = index_locate.locate(config.recall_db(), slug or "", wanted)
        located, notes_index = got.rows, got.notes
        notes = notes + notes_index
        for item_id, hit in list(out.items()):
            if not isinstance(hit, Found):
                continue
            known = {sid for sid, _c in hit.occurrences}
            extra = []
            for row in located.get(item_id, ()):
                sid = row.get("session_id")
                if sid and sid not in known:
                    known.add(sid)
                    extra.append((sid, _iso(row.get("created"))))
            if extra:
                out[item_id] = dataclasses.replace(
                    hit, occurrences=tuple(sorted(
                        (*hit.occurrences, *extra),
                        key=lambda o: -_epoch(o[1]))))
    # tier 1b: a loop opened and not yet written into any checkpoint is in no
    # pointer and in no index row; the view is the one place that knows it.
    waiting = [i for i in wanted if i not in out and i.startswith("o-")]
    if waiting:
        fld = _field_for_open_questions()
        for item in pending_loops(project, window[0].opened.checkpoint
                                  if window else None):
            if item["id"] not in waiting:
                continue
            verdict = classify(fld, item, snap)
            out[item["id"]] = (
                _lookup_withheld(verdict, item["id"])
                if isinstance(verdict, Withheld) else
                Found(item, fld, (("pending", item.get("first_seen")),),
                      None, "pending"))
    unresolved = [i for i in wanted if i not in out]
    todo = [i for i in unresolved if i in located]
    opened = {}
    if todo:
        sids = list(dict.fromkeys(
            r["session_id"] for i in todo for r in located[i]
            if r.get("session_id")))
        opened = open_sessions(project, sids, live=False, snap=snap)
    row_notes: dict[str, tuple] = {}
    for item_id in todo:
        rows = located[item_id]
        verified = []
        answer = None
        for row in rows:
            sid = row.get("session_id")
            file = opened.get(sid)
            if file is not None:
                hold = _holds(file, frozenset((item_id,))).get(item_id)
                if hold is None:
                    continue                     # stale: the file lost it
                verified.append((sid, (file.checkpoint or {}).get("created")))
                if answer is None:
                    answer = ("file", hold, file)
                continue
            state = _session_state(sid, slug)
            if state in _ROW_NOTES:
                # a torn file or another project's: nothing of the row is used
                row_notes[item_id] = (*row_notes.get(item_id, ()),
                                      _ROW_NOTES[state])
                continue
            verified.append((sid, _iso(row.get("created"))))
            if answer is None:
                answer = ("row", row, state)
        if answer is None:
            continue
        kind, hold, file = answer
        if kind == "row":
            out[item_id] = _answer_from_row(hold, item_id, snap,
                                            tuple(verified), file)
        elif isinstance(hold, Withheld):
            out[item_id] = _lookup_withheld(hold, item_id)
        else:
            fld, item = hold
            out[item_id] = Found(item, fld, tuple(verified),
                                 _meta_of(file.checkpoint or {}), "session")

    # tiers 3 and 4: what is left
    if snap.closed:
        notes = notes + ("index_closed",)
    for item_id in wanted:
        if item_id in out:
            continue
        if not snap.closed:
            if item_id in snap.forgotten_ids:
                out[item_id] = Withheld(item_id, "unknown", "forgotten", None,
                                        "", notes + row_notes.get(item_id, ()))
                continue
            hint = snap.quarantine_items.get(item_id)
            if hint is not None:
                kind, quarantine_id, value_key = hint
                out[item_id] = Withheld(item_id, kind, "quarantine",
                                        quarantine_id, value_key,
                                        notes + row_notes.get(item_id, ()))
                continue
        # Nothing holds the id. A quarantine of its value that no record tied
        # to this id cannot be seen from here, so the answer says where it
        # looked: the window and the index.
        out[item_id] = Absent(notes + row_notes.get(item_id, ())
                              + (() if snap.closed else ("outside_window",)))
    return {i: out[i] for i in wanted}


@config.refuses_checkout("project")
def lookup(project, item_id: str) -> Found | Withheld | Absent:
    """The item with this id: `lookup_many` of one."""
    return lookup_many(project, [item_id])[item_id]


@dataclass(frozen=True)
class Appearance:
    """One pointer generation that holds an item. `index` is the number of
    writes back (0 is `latest`), `ref` the pointer's name and `pointer_file`
    its file. `verdict` is `Visible` (the copy as that generation held it) or
    `Withheld`; `trust` and `carried_from` are the visible copy's and None for
    a withheld one, which never says "stated here"."""

    index: int
    ref: str
    pointer_file: str
    session_id: str | None
    created: str | None
    verdict: Visible | Withheld
    trust: str | None
    carried_from: str | None


@dataclass(frozen=True)
class Lineage:
    """How one item got here, over one snapshot. `appearances` are the
    readable pointers that hold it, newest first; `events` its judged
    lifecycle rows in the fold's order; `lifecycle` one of `active`,
    `resolved`, `superseded`, `forgotten`; `verdict` the `lookup_many` answer
    (it can name a copy older than the pointer window). `refs` lists every
    pointer file of the window newest first, `unreadable` the torn ones and
    `sessions` the sessions the readable ones belong to. `latest` is the
    judged event the lifecycle word came from (None for an id with none),
    `corroboration` the snapshot's fold for the id and `snapshot` the one
    snapshot everything above was judged by."""

    appearances: tuple
    events: tuple
    lifecycle: str
    verdict: Found | Withheld | Absent
    refs: tuple = ()
    unreadable: tuple = ()
    sessions: frozenset = frozenset()
    latest: Event | None = None
    corroboration: Mapping = field(default_factory=dict)
    snapshot: Snapshot | None = None


def lifecycle_word(event) -> str:
    """The lifecycle word of the latest event of a ref: `forgotten` for a
    tombstone that stands (the event is the latest, so a later reopen has
    already replaced it), `superseded` for a `superseded-by:` status,
    `resolved` for any other closing status, else `active`."""
    if not isinstance(event, dict):
        return "active"
    if store.is_tombstone_status(event.get("status")):
        return "forgotten"
    if str(event.get("status") or "").strip().lower().startswith(
            "superseded-by:"):
        return "superseded"
    return "resolved" if store.is_resolved(event) else "active"


def _pointer_index(ref: str) -> int:
    return 0 if ref == "latest" else int(ref.split("-")[1])


def lineage(project, item_id: str) -> Lineage:
    """Everything the history verbs say about one id, from ONE full snapshot
    and ONE pointer window shared with `lookup_many` and `item_events`."""
    snap = snapshot(project)
    window = pointers(project, snap=snap)
    verdict = lookup_many(project, [item_id], snap=snap,
                          window=window)[item_id]
    appearances = []
    for ptr in window:
        if not ptr.readable or ptr.meta is None:
            continue
        hold = _holds(ptr.opened, frozenset((item_id,))).get(item_id)
        if hold is None:
            continue
        if isinstance(hold, Withheld):
            appearances.append(Appearance(
                _pointer_index(ptr.ref), ptr.ref, f"{ptr.ref}.json",
                ptr.meta.session_id, ptr.meta.created,
                _lookup_withheld(hold, item_id), None, None))
            continue
        _fld, item = hold
        appearances.append(Appearance(
            _pointer_index(ptr.ref), ptr.ref, f"{ptr.ref}.json",
            ptr.meta.session_id, ptr.meta.created, Visible(item),
            item.get("trust"), item.get("carried_from") or None))
    return Lineage(
        tuple(appearances), item_events(project, item_id, snap=snap),
        lifecycle_word(snap.resolutions.get(item_id)), verdict,
        tuple(p.ref for p in window),
        tuple(p.ref for p in window if not p.readable),
        frozenset(p.meta.session_id for p in window
                  if p.readable and p.meta and p.meta.session_id),
        latest_event(snap, item_id),
        snap.corroborations.get(item_id, {}), snap)


def source_ref(session_id) -> dict | None:
    """The non-item `source_ref` envelope key of the named session file, or
    None when the file is missing, torn or carries none. It names where the
    transcript lives and holds no item, so it needs no judgement."""
    raw = store.read_checkpoint(session_id) if isinstance(
        session_id, str) and session_id else None
    ref = raw.get("source_ref") if isinstance(raw, dict) else None
    return ref if isinstance(ref, dict) else None


_MATCH_HOW = ("terms", "id", "substring")


@config.refuses_checkout("project")
def match(project, query: str, *, how: str = "terms") -> Match:
    """The candidates a binding verb would bind a query to, in the live OWN
    body (scar 0063). `how="terms"`: an exact id, else every id-bearing item
    `carry._same_item` says is the same as the query (terms common to all of
    the checkpoint's texts ignored). `how="id"`: the exact id only.
    `how="substring"`: case-insensitive containment over the visible items,
    the topic singleton and id-less dicts included; a withheld match is not
    looked at, so `withheld` is always 0 (a substring plus a count is a
    character oracle).

    A forgotten candidate is dropped and counted nowhere. `withheld` counts
    quarantine and closed candidates; `exact` carries the one withheld
    candidate an exact id named (no value, no forgotten key)."""
    if how not in _MATCH_HOW:
        raise ValueError(f"unknown match mode: {how!r}")
    slug = store.project_bucket(project)
    snap = judge(slug).snap
    raw = with_pending(project, store.read_latest_body(
        project_dir=project, route=store.Route.OWN, admit=store.Admit.ANY))
    if not isinstance(raw, dict):
        return Match((), 0, None, snap.closed)
    if how == "substring":
        needle = str(query).lower()
        hits = []
        for fld, value in schema.iter_fields(raw):
            entries = ([(None, value)] if fld.singleton
                       else list(enumerate(value)) if isinstance(value, list)
                       else [])
            for index, item in entries:
                if (isinstance(item, dict)
                        and needle in str(item.get("text", "")).lower()
                        and isinstance(classify(fld, item, snap), Visible)):
                    hits.append(Found(item, fld, (_occurrence(raw),),
                                      at=(fld.section, fld.key, index)))
        return Match(tuple(hits), 0, None, snap.closed)
    items = [(fld, item) for fld, item in schema.iter_items(raw)
             if not fld.singleton and item.get("id")]
    exact = [(fld, item) for fld, item in items if item["id"] == query]
    if exact:
        candidates = exact[:1]
    elif how == "id":
        candidates = []
    else:
        generic = carry._generic_terms(
            [str(item.get("text") or "") for _fld, item in items])
        candidates = [(fld, item) for fld, item in items
                      if carry._same_item(query, str(item.get("text") or ""),
                                          generic)]
    hits = []
    withheld = 0
    named = None
    for fld, item in candidates:
        verdict = classify(fld, item, snap)
        if isinstance(verdict, Withheld):
            if verdict.reason == "forgotten":
                continue
            withheld += 1
            if exact:
                named = _lookup_withheld(verdict, str(item["id"]))
        else:
            hits.append(Found(item, fld, (_occurrence(raw),)))
    return Match(tuple(hits), withheld, named, snap.closed)


_FIELD_BY_PATH = {(f.section, f.key): f for f in schema.ITEM_FIELDS}


def _field_for_open_questions() -> schema.ItemField:
    return _FIELD_BY_PATH[("working_context", "open_questions")]


def label(project, row, snap: Snapshot) -> display.Candidate:
    """A `forget` candidate row as the reader may see it. `row` is
    `(section, key, item, matched)`: a checkpoint item (`section` is the
    checkpoint block, judged by `classify` in the field found from
    `(section, key)`) or a ledger record (`section` is None; the item is
    `{"id", "text"}` with the printed subject as its text). A ledger row is
    judged on BOTH the printed subject and the value the query matched (a
    record's subject often restates a quarantined claim while its evidence is
    what matched), and a closed snapshot withholds all of it. The result has
    `verdict` None for a row the reader may see and the `Withheld` otherwise;
    the caller drops `forgotten` ones and counts the rest."""
    section, key, item, matched = row
    item_id = str(item.get("id") or "")
    text = str(item.get("text") or "")
    if section is not None:
        fld = _FIELD_BY_PATH.get((section, key)) or _field_for(None)
        judged = classify(fld, item, snap)
        withheld = judged if isinstance(judged, Withheld) else None
    else:
        withheld = prose_verdict(text, snap)
        if withheld is None and matched is not None:
            withheld = prose_verdict(matched, snap)
    return display.Candidate(item_id, str(key), text, matched, withheld)


# ---- ledger prose, masked (11c) ----------------------------------------------

# One closed-trust policy per declared prose path, `(ledger, path)` to
# `closed_masks`. `True` is a VALUE COPY (an item's text or quote carried into a
# ledger): it is masked while the trust ledger cannot be read. `False` is
# something a person wrote (an ask, a verdict, a note): 7a keeps it readable
# under a closed ledger and still masks a whole value that is provably
# forgotten or quarantined. Two-way against the registry
# (tests/test_masked_policy.py), so a new prose column cannot ship unpoliced.
MASK_POLICY: dict[tuple[str, str], bool] = {
    ("events.jsonl", "note"): False,
    ("events.jsonl", "item_text"): True,
    ("events.jsonl", "status"): False,
    ("refutations.jsonl", "subject"): False,
    ("refutations.jsonl", "verdict"): False,
    ("refutations.jsonl", "scope"): False,
    ("refutations.jsonl", "revisit_when"): False,
    ("refutations.jsonl", "note"): False,
    ("refutations.jsonl", "anchors[]"): False,
    ("refutations.jsonl", "evidence[]"): False,
    ("refutations.jsonl", "check.match"): False,
    ("refutations.jsonl", "check.body"): False,
    ("refutations.jsonl", "revision_proposed.subject"): False,
    ("refutations.jsonl", "revision_proposed.verdict"): False,
    ("refutations.jsonl", "revision_proposed.note"): False,
    ("refutations.jsonl", "revision_proposed.evidence[]"): False,
    ("refutations.jsonl", "revision_proposed.check.match"): False,
    ("refutations.jsonl", "revision_proposed.check.body"): False,
    ("refutations.jsonl", "overturn_proposed.note"): False,
    ("refutations.jsonl", "overturn_proposed.evidence[]"): False,
    ("refutations.jsonl", "overturn_note"): False,
    ("refutations.jsonl", "overturn_evidence[]"): False,
    ("refutations.jsonl", "guard_match.anchors[]"): False,
    ("amendments.jsonl", "evidence"): True,
    ("amendments.jsonl", "note"): False,
    ("requests.jsonl", "ask"): False,
    ("requests.jsonl", "title"): False,
    ("requests.jsonl", "severity_reason"): False,
    ("requests.jsonl", "why"): False,
    ("requests.jsonl", "note"): False,
    ("requests.jsonl", "evidence"): False,
    ("requests.jsonl", "from_label"): False,
    ("requests.jsonl", "act_author"): False,
    ("requests.jsonl", "done_evidence"): False,
    ("requests.jsonl", "replies[].note"): False,
    ("requests.jsonl", "replies[].evidence"): False,
    ("requests.jsonl", "replies[].act_author"): False,
    ("requests.jsonl", "opened_act_author"): False,
    ("requests.jsonl", "verdict_act_author"): False,
    ("requests.jsonl", "done_act_author"): False,
    ("requests.jsonl", "superseded_claims[].evidence"): False,
    ("trust.jsonl", "reason"): True,
    ("trust.jsonl", "evidence[]"): True,
}

_REASON_RANK = {"forgotten": 0, "quarantine": 1, "closed": 2}
# A requests row is a join across buckets: the sender's `opened` row, the
# recipient's verdicts. These are the fields that name the other bucket.
_REQUEST_SLUG_FIELDS = ("from_slug", "to", "_origin_slug")


def _speaks(snap: Snapshot) -> bool:
    """Can this snapshot withhold anything at all? A quiet one is skipped, so
    a clean bucket pays no hashing."""
    return bool(snap.closed or snap.forgotten or snap.quarantined)


def _strictest(text: str, snaps, closed_masks: bool) -> Withheld | None:
    """The first-ranked verdict over several buckets' snapshots: forgotten,
    then quarantine, then closed. None when none of them withholds it."""
    best: Withheld | None = None
    for one in snaps:
        if not _speaks(one):
            continue
        verdict = prose_verdict(text, one, closed_masks=closed_masks)
        if verdict is not None and (
                best is None
                or _REASON_RANK[verdict.reason] < _REASON_RANK[best.reason]):
            best = verdict
    return best


def _mask_text(text: str, snaps, closed_masks: bool,
               seen: list | None = None, path: str = "") -> str | None:
    """None for a forgotten whole value, the marker for a quarantined or
    closed one, else the text. A verdict is also appended to `seen` when the
    caller asked to collect them, stamped with the field `path` it was
    handed out for."""
    verdict = _strictest(text, snaps, closed_masks)
    if verdict is None:
        return text
    if seen is not None:
        seen.append(dataclasses.replace(verdict, path=path))
    return None if verdict.reason == "forgotten" else display.withheld_marker(
        verdict)


def _mask_tree(node, snaps, seen: list | None = None, path: str = ""):
    """Defence in depth: every string leaf of a folded record judged by value
    (forgotten and quarantined only; a closed ledger masks declared value
    copies, never an undeclared leaf), so a fold key the registry does not
    know cannot carry a withheld value out through a payload that dumps the
    whole record. `path` is the registry-style path of `node` (`check`,
    `replies[]`), so a verdict names the field it came from."""
    if isinstance(node, dict):
        for key, value in list(node.items()):
            here = f"{path}.{key}" if path else key
            if isinstance(value, str):
                leaf = _leaf(value, snaps, seen, here)
                node[key] = "" if leaf is None else leaf
            else:
                _mask_tree(value, snaps, seen, here)
    elif isinstance(node, list):
        kept = []
        member_path = f"{path}[]"
        for member in node:
            if isinstance(member, str):
                member = _leaf(member, snaps, seen, member_path)
                if member is None:
                    continue
            else:
                _mask_tree(member, snaps, seen, member_path)
            kept.append(member)
        node[:] = kept
    return node


def _leaf(text: str, snaps, seen: list | None = None, path: str = ""):
    """A string leaf of a record: scrub markers and forgotten values go
    (blank in a dict, dropped from a list), a quarantined one is the marker."""
    if not text.strip():
        return text
    if _SCRUBBED.search(text):
        if seen is not None:
            seen.append(Withheld(None, "prose", "forgotten", None, "",
                                 path=path))
        return None
    # The one leaf every masked ledger row's strings pass through: a ruling, a
    # request or an amendment cannot carry a terminal instruction to a printer.
    return display.printable(_mask_text(text, snaps, False, seen, path))


def named_snapshots(row: dict, cache: dict, *, skip=None) -> list[Snapshot]:
    """The light snapshots of the OTHER buckets a requests row names (its
    sender and its recipient), memoized in `cache` by slug. A request is a
    join, so a value its other party quarantined is withheld here too."""
    out: list[Snapshot] = []
    for key in _REQUEST_SLUG_FIELDS:
        slug = row.get(key)
        if (not isinstance(slug, str) or not _is_bare_slug(slug)
                or slug == skip):
            continue
        if slug not in cache:
            cache[slug] = judge(slug).snap
        if cache[slug] not in out:
            out.append(cache[slug])
    return out


def prose_verdict_over(text, snaps, *, closed_masks: bool) -> Withheld | None:
    """`prose_verdict` over several buckets' snapshots: the strictest wins."""
    return _strictest(str(text or ""), snaps, closed_masks)


class MaskedRow(NamedTuple):
    """One row judged once: `row` as a reader may see it, `withheld` the
    verdicts handed out for it (each stamped with its field `path`), and
    `visible` the raw text of every prose value the reader may see, by field
    path (`subject`, `anchors[]`). A matcher searches `visible` and nothing
    else, so it never infers what was withheld from how `row` reads."""

    row: dict
    withheld: tuple[Withheld, ...]
    visible: Mapping[str, tuple[str, ...]]


def _mask_rows(project, ledger_name: str, rows,
               snap: Snapshot | None) -> list[MaskedRow]:
    """The body of `masked`: each row judged once (see `MaskedRow`)."""
    surface = surfaces.bucket_ledger(ledger_name)
    paths = surface.prose + surface.folded_prose
    enforcement = frozenset(surfaces.path_string(fp)
                            for fp in surface.enforcement)
    own_slug = store.project_bucket(project)
    own = snap if snap is not None else judge(own_slug).snap
    others: dict[str, Snapshot] = {}

    def snaps_of(row: dict) -> list[Snapshot]:
        if ledger_name != "requests.jsonl":
            return [own]
        return [own, *named_snapshots(row, others, skip=own_slug)]

    result = []
    for row in rows:
        snaps = snaps_of(row)
        seen: list[Withheld] = []
        visible: dict[str, list[str]] = {}

        def fn(text: str, fp: surfaces.FieldPath, _snaps=snaps, _seen=seen,
               _visible=visible):
            path = surfaces.path_string(fp)
            if ledger_name == "events.jsonl" and path == "status":
                # a lifecycle word: keep the class token a scrub preserved
                text = _SCRUBBED.sub("", text).strip()
                if not text:
                    _seen.append(Withheld(None, "prose", "forgotten",
                                          None, "", path=path))
                    return None
            elif _SCRUBBED.search(text):
                _seen.append(Withheld(None, "prose", "forgotten", None, "",
                                      path=path))
                shown = trust.display_text(text)
                return shown if (ledger_name == "trust.jsonl"
                                 and shown != text) else None
            judged = len(_seen)
            result_text = _mask_text(
                text, _snaps, MASK_POLICY[(ledger_name, path)], _seen, path)
            if len(_seen) == judged:
                _visible.setdefault(path, []).append(text)
            return result_text

        out = _mask_tree(surfaces.map_prose(paths, row, fn), snaps, seen)
        if enforcement and out.get("polarity") == "ruling":
            # a ruling enforces, so a withheld enforcement value must not read
            # as a shorter, complete one; the bit names no value, count or path
            out["as_ratified"] = not any(v.path in enforcement for v in seen)
        result.append(MaskedRow(
            out, tuple(seen), {k: tuple(v) for k, v in visible.items()}))
    return result


@config.refuses_checkout("project")
def masked(project, ledger_name: str, rows, *,
           snap: Snapshot | None = None) -> list[dict]:
    """`rows` of a bucket ledger as a reader may see them: every declared prose
    path (`Surface.prose` and `folded_prose`) judged as a whole value against
    the bucket's light snapshot. A forgotten value is blank (a list member
    dropped), a quarantined or closed one the withheld marker, per
    `MASK_POLICY`; a deleter's `[forgotten:<key>]` marker never travels. Rows
    are copied, never mutated, and the folds that produced them stay raw.

    `snap` is the bucket's `judge(slug).snap` when the caller already holds it
    (a hook, a loop over buckets, a write verb that judged before it appended);
    otherwise it is taken once here with the BARE slug, never the path
    (`judge` routes a non-slug to the forgotten set alone). A requests row is a
    join, so it is also judged by the snapshot of every bucket it names, one
    judge per slug per call.

    A ruling row of `refutations.jsonl` also carries `as_ratified`: false when
    an enforcement value (`Surface.enforcement`) was withheld for any reason,
    true otherwise, so no reader mistakes a shortened anchor set for the one a
    person ratified. It names no value, count, path or reason (#1206)."""
    return [judged.row for judged in _mask_rows(project, ledger_name, rows,
                                                snap)]


def masked_rows(project, ledger_name: str, rows, *,
                snap: Snapshot | None = None) -> list[MaskedRow]:
    """`masked` with the judgment kept: for each row the masked copy, the
    verdicts and the raw text of the values a reader may see. A reader-facing
    match runs over `visible`, so a withheld value, and the marker that stands
    in for it, can neither match nor rank."""
    return _mask_rows(project, ledger_name, rows, snap)


def withheld_in(project, ledger_name: str, row: dict, *,
                snap: Snapshot | None = None) -> tuple[Withheld, ...]:
    """The verdicts `masked` would hand out for one row: what is withheld in
    it, without the text. A ceremony asks this before it asks a person to sign
    a record whose words they could not read."""
    return _mask_rows(project, ledger_name, [row], snap)[0].withheld


@dataclass(frozen=True)
class RelationView:
    """Relation edges a reader may see, with the text of their endpoints.
    `texts` maps an item id to its visible text or to the withheld marker
    (a quarantined or closed endpoint); an endpoint nothing holds is absent
    from it (the renderers print `[unresolved]`). `withheld` is 0: an edge
    that touches a forgotten item is dropped and counted nowhere."""

    rows: tuple
    texts: Mapping
    withheld: int = 0


def relations(project, *, states=None, item_id=None,
              relation_id=None) -> RelationView:
    """The relation edges of a project joined with their endpoint text, the
    one place the ledger (which holds no text) meets the checkpoints.

    The rows come from the relations ledger: every record in `states`, or the
    confirmed edges touching `item_id`, or the one record `relation_id`. The
    endpoint ids of those rows go through `lookup_many` ONCE (one light
    snapshot, one pointer window, chunked index seeks), so the join is bounded
    by the edge count and never walks the machine. An edge with a forgotten
    endpoint is dropped silently (H7): the list never says an item was
    forgotten. A quarantined or closed endpoint keeps its edge and reads as
    the marker."""
    if relation_id is not None:
        record = relation_ledger.get(relation_id, project_dir=project)
        rows = [record] if record is not None else []
    elif item_id is not None:
        rows = relation_ledger.for_item(item_id, project_dir=project)
    else:
        rows = relation_ledger.listing(states=states, project_dir=project)
    ids = list(dict.fromkeys(
        i for row in rows for i in sorted(relation_ledger.row_item_ids(row))))
    found = lookup_many(project, ids) if ids else {}
    erased = {i for i, v in found.items()
              if isinstance(v, Withheld) and v.reason == "forgotten"}
    kept = tuple(row for row in rows
                 if not relation_ledger.row_item_ids(row) & erased)
    named = {i for row in kept for i in relation_ledger.row_item_ids(row)}
    texts: dict[str, str] = {}
    for i, v in found.items():
        if i not in named:
            continue
        if isinstance(v, Found):
            texts[i] = str(v.item.get("text") or "")
        elif isinstance(v, Withheld):
            texts[i] = display.withheld_marker(v)
    return RelationView(kept, texts, 0)


def suppressed(project, now: float) -> Suppression:
    """The project's own suppressed items, for `status --suppressed`. Built on
    `open(live=False)`: what `open` withholds is the quarantined list (and the
    `closed` count), what it keeps and `closing_event` closes is the resolved
    list, and the #14 candidates come from `briefing.stamp` over the opened
    checkpoint, so a withheld item is never one. A forgotten value is dropped
    by `open` and reported nowhere. `briefing` is imported inside the
    function, as in `Snapshot.fuzzy_events`."""
    from . import briefing
    opened = open(project, live=False, route=store.Route.OWN)
    snap = opened.snapshot
    resolved = []
    candidates: tuple = ()
    if opened.checkpoint is not None:
        for fld, item in schema.iter_items(opened.checkpoint):
            event = None if fld.singleton else closing_event(item, snap)
            if event is not None:
                resolved.append(Resolved(item, fld, event))
        candidates = tuple(
            briefing.stamp(opened.checkpoint, snap, now, with_stale=False)[1])
    return Suppression(
        tuple(resolved),
        tuple(w for w in opened.withheld if w.reason == "quarantine"),
        sum(w.reason == "closed" for w in opened.withheld),
        candidates, snap.notes())
