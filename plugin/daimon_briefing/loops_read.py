"""The read side of owed loops (#1501): what a host that keeps daimon as its
ledger of work asks, `api.loops(project)`.

Every state is DERIVED here from the rows and the checkpoint chain and never
stored (scar 0201): the only stored facts are the opened row and the
`blocked_by` link row, each written by whoever knew it. A loop is

  done      a closing row stands for it
  claimed   an agent said it is done and nobody verified (`resolving-candidate`)
  dropped   opened, not closed, and no copy in the latest checkpoint: lost
  cycle     its blockers lead back to it (a hand-edited ledger; the door
            refuses to write one)
  blocked   a blocker is not released, or does not resolve (fail closed)
  ready     none of the above

A blocker is released when a request is `done` (not `accepted`), a loop is
closed, a decision has left the human queue. A read never writes and never
widens past the project it was asked about.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import authority, config, pending, schema, store, view

STATES = ("ready", "blocked", "claimed", "done", "dropped", "cycle")
BLOCKER_KINDS = ("request", "loop", "decision")
BLOCKER_STATES = ("open", "needs-info", "accepted", "rejected", "done",
                  "claimed", "closed", "pending", "decided", "unresolvable")

_REQUEST_STATES = frozenset({"open", "needs-info", "accepted", "rejected",
                             "done"})


class LoopsUnreadable(RuntimeError):
    """The events ledger cannot be read, so no state can be derived. Never an
    empty answer: an unreadable ledger is not a project with no loops."""


@dataclass(frozen=True)
class Blocker:
    """One thing a loop waits on: its `id`, the `kind` of the referent, its
    `state` (a closed word) and the `tier` of the link row that named it."""

    id: str
    kind: str
    state: str
    tier: str | None


@dataclass(frozen=True)
class LoopRow:
    """One owed loop. `text` is None when the reader may not see it (never
    the value of a withheld loop). `opened_at` and `closed_at` are the `ts` of
    the opened row and of the standing closing (or claiming) row; `parent` is
    the id the loop is a step of."""

    loop_id: str
    state: str
    text: str | None
    opened_at: str | None
    closed_at: str | None
    opened_tier: str | None
    parent: str | None
    blocked_by: tuple = ()


def _item_field():
    return next(f for f in schema.ITEM_FIELDS if f.key == "open_questions")


def _opened(rows) -> dict:
    """`{loop_id: earliest valid opened row}`."""
    found: dict = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("kind") != store.OPENED_KIND:
            continue
        loop_id = row.get("loop_id")
        if (not isinstance(loop_id, str) or not loop_id
                or row.get("item_ref") != store.opened_ref(loop_id)
                or not isinstance(row.get("item_text"), str)):
            continue
        if (loop_id not in found
                or store.order_ns(row) < store.order_ns(found[loop_id])):
            found[loop_id] = row
    return found


def _cycle_members(edges: dict) -> set:
    """Every node that can reach itself along `edges`."""
    out = set()
    for start in edges:
        seen, stack = set(), list(edges.get(start, ()))
        while stack:
            node = stack.pop()
            if node == start:
                out.add(start)
                break
            if node in seen:
                continue
            seen.add(node)
            stack.extend(edges.get(node, ()))
    return out


class _Ledger:
    """The events ledger of one project, read once, and the one rule that says
    what a blocker id refers to and whether it is released. Loops (`read`) and
    owed requests (`blockers_of`) both derive their blockers here, so there is
    no second implementation of "waiting" (#ISSUE4)."""

    def __init__(self, project):
        self.project = project
        snap = view.snapshot(project)
        self.snap = snap
        health = snap.health.get("events.jsonl")
        if health is not None and view.unproven(health):
            raise LoopsUnreadable("the events ledger cannot be read")
        path = store._events_path(store._resolved(project))
        self.rows = store.jsonl_rows(path)
        self.opened = _opened(self.rows)
        self.resolutions = store.fold_resolutions(self.rows)
        self.links = store.loop_blockers(self.rows)
        self._no_body = None
        self._queue = None
        self._requests = None

    def in_chain(self, loop_id) -> bool:
        """The latest body, with pending loops, holds the id (a withheld copy
        still counts: the loop is there, only its text is not shown)."""
        if self._no_body is None:
            # No checkpoint yet: every live loop is still pending its first
            # write.
            self._no_body = view.open(
                self.project, live=False).checkpoint is None
        found = view.match(self.project, loop_id, how="id")
        return self._no_body or bool(found.hits) or found.withheld > 0

    def closing(self, loop_id):
        evt = self.resolutions.get(loop_id)
        if evt is None or store.is_tombstone_status(evt.get("status")):
            return None
        status = str(evt.get("status") or "").lower()
        if status.startswith("resolving-candidate"):
            return "claimed", evt
        return ("done", evt) if store.is_resolved(evt) else None

    def cyclic(self) -> set:
        """Items whose blockers lead back to them, loops and requests alike."""
        return _cycle_members({
            k: tuple(i for i in ids if i.startswith(("o-", "q-")))
            for k, (ids, _src) in self.links.items()})

    def referent(self, ref, tier) -> Blocker:
        if ref.startswith("q-"):
            if self._requests is None:
                from . import requests
                self._requests = requests.join(self.project).by_id
            rec = self._requests.get(ref)
            state = (rec or {}).get("state")
            return Blocker(ref, "request",
                           state if state in _REQUEST_STATES
                           else "unresolvable", tier)
        if ref.startswith("o-"):
            hit = self.closing(ref)
            if hit:
                return Blocker(ref, "loop",
                               "done" if hit[0] == "done" else "claimed", tier)
            if store.is_resolved(self.resolutions.get(ref)):
                return Blocker(ref, "loop", "closed", tier)
            known = ref in self.opened or self.in_chain(ref)
            return Blocker(ref, "loop", "open" if known else "unresolvable",
                           tier)
        if self._queue is None:
            self._queue = {r.get("id") for r in pending.queue_typed(
                project_dir=self.project).rows}
        return Blocker(ref, "decision",
                       "pending" if ref in self._queue else "decided", tier)

    def blockers(self, item_id) -> tuple:
        ids, src = self.links.get(item_id, ((), ""))
        tier = authority.of_channel("events", src) if src else None
        return tuple(self.referent(ref, tier) for ref in ids)


RELEASED_STATES = frozenset({"done", "closed", "decided"})


def released(b: Blocker) -> bool:
    return b.state in RELEASED_STATES


def waiting(blockers) -> bool:
    """Whether any of `blockers` is not released: the one rule for a loop and
    for an owed request."""
    return any(not released(b) for b in blockers)


def blockers_of(project, ids=None) -> dict:
    """`{id: (Blocker, ...)}` for every loop and every owed request of
    `project` that has a non-empty `blocked_by`, derived at read and never
    stored; `ids` narrows it to those items. Raises `LoopsUnreadable` like
    `read`."""
    ledger = _Ledger(project)
    return {k: ledger.blockers(k) for k, (linked, _s) in ledger.links.items()
            if linked and (ids is None or k in ids)}


def with_blockers(rows, project) -> list:
    """`rows` (request records as `requests.inbox` or `owed_renderable` list
    them), an OWED one that has a `blocked_by` link also carrying
    `blocked_by` (`[{id, kind, state, tier}]`, a closed state word) and
    `waiting` (whether any blocker is unreleased). Derived at read by the
    same `_Ledger` the loops use, never stored on a request row (scar 0201);
    a row with no link is returned untouched, so a listing is byte-identical
    for unblocked data. A ledger that cannot be read adds nothing. This is
    here, not in `requests`, because a ledger module may not import a reader."""
    from . import requests
    rows = list(rows)
    try:
        linked = blockers_of(project, {
            r["request_id"] for r in rows
            if r["state"] in requests.OWED_STATES})
    except LoopsUnreadable:
        return rows
    out = []
    for row in rows:
        blockers = linked.get(row["request_id"])
        if blockers and row["state"] in requests.OWED_STATES:
            row = {**row,
                   "blocked_by": [{"id": b.id, "kind": b.kind,
                                   "state": b.state, "tier": b.tier}
                                  for b in blockers],
                   "waiting": waiting(blockers)}
        out.append(row)
    return out


@config.refuses_checkout("project")
def read(project) -> tuple:
    """The `LoopRow`s of `project`, oldest opened first. Raises
    `LoopsUnreadable` when the events ledger cannot be trusted."""
    ledger = _Ledger(project)
    if not ledger.opened:
        return ()
    snap, opened = ledger.snap, ledger.opened
    field = _item_field()
    cyclic = ledger.cyclic()
    out = []
    for loop_id, row in sorted(opened.items(),
                               key=lambda kv: store.order_ns(kv[1])):
        # `classify` is the one owner of "forgotten": by id and by value.
        verdict = view.classify(field, {"text": row["item_text"],
                                        "id": loop_id}, snap)
        text = (row["item_text"] if isinstance(verdict, view.Visible)
                else None)
        if (isinstance(verdict, view.Withheld)
                and verdict.reason == "forgotten"):
            continue
        blockers = ledger.blockers(loop_id)
        hit = ledger.closing(loop_id)
        if hit:
            state, closed_at = hit[0], hit[1].get("ts")
        else:
            closed_at = None
            if not ledger.in_chain(loop_id):
                state = "dropped"
            elif loop_id in cyclic:
                state = "cycle"
            elif waiting(blockers):
                state = "blocked"
            else:
                state = "ready"
        out.append(LoopRow(
            loop_id=loop_id, state=state, text=text,
            opened_at=row.get("ts"), closed_at=closed_at,
            opened_tier=authority.of_row("events", row),
            parent=row.get("parent") or None, blocked_by=blockers))
    return tuple(out)
