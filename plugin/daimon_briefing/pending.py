"""The `decide` queue composer (#766) — what is waiting on a HUMAN.

daimon tracks the agent's open loops as first-class records; the human's half
has never had a surface. This module composes one, over records that already
exist, and it is a pure reader: it writes nothing at all.

WHAT QUALIFIES is structural, never editorial. A record belongs here only when
some verb's write path REFUSES a non-human channel — `requests._HUMAN_ONLY`,
the `CHANNEL_AUTHORITY` guards in `refutations.ratify` and `amendments`. No
guard, no entry. That test is checkable rather than a matter of taste, and it
is why an agent's own proposal can never promote itself onto this queue.

WHY IT WRITES NOTHING, including no `surfaced` stamp. That stamp is the anchor
`is_stale` measures against, and `store.sessions_since_count` counts serialized
checkpoint pointers rather than reads. A composer that stamped would make the
person READING their own queue the mechanism that ages those asks out of the
agent's panel — decay inverted into deletion.

SCOPE, slice 1: the ruling/refutation and amendment lanes render this
project's own buckets only. Slice 3 (`foreign_counts`) widens that to every
OTHER project too, but as INTEGERS ONLY — text stays behind an explicit
`--all-projects` reserved for slice 4. That split is not caution, it is
scar 0055: the serializer captures tool_result payloads, so inside an agent
session CLI stdout is checkpoint input. Printing another bucket's record
text copies that plaintext into THIS project's checkpoint, where `forget`
in the origin project can never reach it. Same doctrine `recall.py` already
applies when it widens: counts by project, never content, because crossing
projects stays user-invoked.

The REQUEST lane is the deliberate exception, and always has been: an ask
addressed to this project has its `opened` row in the SENDER's bucket, so an
inbox is inherently cross-bucket — there is no single-bucket reading of "asks
addressed to me" any more than `requests.inbox_listing` (its shipped panel
precedent) has one. That is not scar 0055's violation, it is the sentence
right after it: the scar's own closing lines say the shipped request panel
"shows only asks addressed to THIS project" and is bounded by exactly that.
Rendering an ask addressed to you is rendering your own mail, not a foreign
bucket's plaintext. What scar 0055 still forbids stands untouched: a FOREIGN
project's own record text (its rulings, its refutations, its amendments, or
its outgoing asks to someone else) stays behind the explicit flag.
"""

from __future__ import annotations

from typing import NamedTuple

from . import (
    amendments,
    config,
    display,
    refutations,
    requests,
    store,
    surfaces,
    trust,
    view,
)

# #1087: per-loop text cap on the decide row — the quote alone is not
# decidable without knowing what it is claimed to change, but the loop's own
# text is unbounded checkpoint prose; a backlog row is read in seconds, not
# paragraphs.
_LOOP_TEXT_CAP = 120


# #1129: the headline bound for every lane, pinned equal to the ask bound.
HEADLINE_CHARS = 160


def _row(*, kind, record_id, slug, headline, waiting_since,
         commands, context="", blocking=False,
         claimed=False, request_state=None, amend=None,
         detail=None, severity=requests.DEFAULT_SEVERITY,
         severity_reason="") -> dict:
    return {
        "kind": kind,
        "id": record_id,
        "slug": slug,
        "headline": headline,
        # #1127/#1129: a generic slot for the full text when `headline` was
        # shortened from it (None otherwise). A STRING: one labeled line per
        # shortened field, joined by "\n", each `"<Label>: <one-lined full
        # text>"` (see `_detail`). The decide card prints each line under
        # the header; a consumer rendering `headline` as a title never has
        # to show the wall. JSON-serializable as is.
        "detail": detail,
        # What the headline alone cannot carry: who is waiting, or which
        # item a claim is about. A decision needs both, and neither belongs
        # in the header line a reader scans.
        "context": context,
        "waiting_since": waiting_since,
        "blocking": blocking,
        # #1348: the request lane's own severity, read off the FOLDED record;
        # every other lane has no sender and carries the table's default, so
        # one order key and one renderer read every row without a lane test.
        "severity": severity,
        "severity_reason": severity_reason,
        "commands": commands,
        # #978: whether the request lane's record carries an agent's
        # completion claim the record has not yet settled (`done_pending`
        # on the FOLDED record) — False for every lane but `request`, which
        # never assigns it. #961 slice 2 first gave this its own field for
        # the exact reason its own comment (now removed with the field
        # below) warned about: `_decide_cards`'s tag already owns `kind`
        # above (the queue LANE), so a second axis needs a name of its own
        # rather than overloading that one.
        #
        # #961 slice 2 also added `approval`, the request lane's
        # approval-requirement kind (info/work) from the folded record, on
        # the same reasoning. Slice 3 excluded `kind == "info"` from
        # `_request_rows` below before it ever builds a row, which made
        # `approval` read "work" on every real request-lane row and
        # nothing ever read it again outside this function (review round 1
        # already deleted the one reader, `_decide_cards`'s marker). Review
        # round 2 removed the field itself, rather than leave a value
        # nothing consumes: a field with no reader is a field a future
        # editor has to reason about anyway, for no return.
        "claimed": claimed,
        # #978 review round 1 (F4): the request lane's own `state`
        # (open/needs-info), from the FOLDED record, so a claim line can
        # read differently on needs-info (the claim predates the person
        # asking for more) than on a plain open ask. None for every lane
        # but `request`.
        "request_state": request_state,
        # #1087: the amendment lane's own judgeable-row payload — loop text,
        # current state, claimed change, and the neutral `found` label. None
        # for every lane but `amendment`, same guard shape as the two above.
        "amend": amend,
    }


def _detail(*fields) -> str | None:
    """Labeled full-text lines for the fields a row shortened (#1129).

    Each field is `(label, full_text, shown)`. A line `"<Label>: <full
    text, one-lined>"` is present only when `shown` differs from the full
    text beyond whitespace; no such field means None. Lines join with
    "\n" so `detail` stays a plain string."""
    lines = [f"{label}: {display.one_line(full)}"
             for label, full, shown in fields
             if display.one_line(full) != shown]
    return "\n".join(lines) or None


def _order_key(row: dict, seq: int) -> tuple:
    # Blocking first, then OLDEST first — a deliberate inversion of the
    # panels' newest-first (`requests.inbox_renderable`). Those are a capped
    # attention feed; this is a backlog, and the oldest undecided item is the
    # one rotting. `created_at` is second-resolution and ties routinely, so
    # append order in the ledger breaks it: in an append-only log, first
    # written IS first waiting.
    #
    # #1348: severity sits between blocking and age. A stalled sender still
    # outranks importance in a backlog, then the more severe ask comes first,
    # then the oldest. Rows of every lane but `request` carry the default, so
    # a `low` request sinks below every default ruling and amendment.
    return (not row["blocking"], requests.severity_rank(row["severity"]),
            row["waiting_since"] or "", seq,
            _KIND_RANK.get(row["kind"], 9), row["id"])


class MaskFailed(Exception):
    """The snapshot or the masker failed. Unlike an unreadable ledger this is
    not a lane to skip: a queue shown without it would read as "nothing
    waiting", so the call fails and the verb says it could not read."""


def _masked_lane(project_dir, ledger_name, records, *, masked, snap) -> list:
    """The records a lane is about to turn into rows, as a reader may see them
    (11c): every prose column judged over the bucket's snapshot, so `decide`,
    `api.queue` and the viewer read masked text. One call per lane per bucket.
    A caller that only counts (the briefing's `here` figure) asks for none."""
    if not masked:
        return list(records)
    try:
        return view.masked(project_dir, ledger_name, records, snap=snap)
    except Exception as exc:  # noqa: BLE001
        raise MaskFailed(type(exc).__name__) from exc


def _request_rows(project_dir, slug, joined=None, *, masked=True,
                  snap=None) -> tuple[list, int]:
    """Asks addressed to this project that no human has answered.

    Sourced from `requests.recipient_join`, the cross-bucket inbox join —
    never `requests.records`, which folds only this bucket's own file. An
    ask addressed here has its `opened` row in the SENDER's bucket, so a
    per-bucket fold cannot see it; `recipient_join` already keeps the two
    directions apart (requests.py:871-874), excluding this project's own
    outgoing asks. `requests.inbox_listing` is the shipped precedent for
    consuming it, including this same `state not in _SENDER_MOVABLE` filter.
    """
    # `joined` is the join a caller already holds (`queue_with_notes`), so the
    # lane and the notes come from one read.
    records = (joined or requests.join(project_dir)).by_id
    # `seq` breaks the `waiting_since` tie on append order (see
    # `_order_key`), and that order lives in whichever bucket actually wrote
    # the `opened` row — the record's own `from_slug`, or this bucket itself
    # for a self-addressed ask (`from_slug` is empty for those). Cache each
    # origin bucket's event order so a bucket with several addressed asks is
    # read once, not once per record.
    seq_cache: dict[str, list] = {}

    def _seq(record, rid) -> int:
        origin = record.get("from_slug") or slug
        if origin not in seq_cache:
            seq_cache[origin] = [row.get("request_id") for row in
                                 requests.events(project_dir=origin)]
        seen = seq_cache[origin]
        return seen.index(rid) if rid in seen else 0

    rows, suppressed = [], 0
    pending_records = []
    for rid, record in records.items():
        if record.get("state") not in requests._SENDER_MOVABLE:
            continue
        # An `info` ask waits here like a `work` one: the receiving project's
        # agent may answer it only after an accept its own person consented
        # to (a covering `verb=accept` ruling), so until one lands it is a
        # decision a human owes.
        if record.get("suppressed"):
            # `suppress` is human-only, so a suppressed ask is already the
            # owner's own "not now". Counted, never listed.
            suppressed += 1
            continue
        pending_records.append((rid, record))
    visible = _masked_lane(project_dir, "requests.jsonl",
                   [record for _rid, record in pending_records],
                   masked=masked, snap=snap)
    for (rid, original), record in zip(pending_records, visible):
        ask = record.get("ask") or ""
        short = requests.headline(record)
        rows.append((_row(
            kind="request", record_id=rid, slug=slug,
            headline=short,
            detail=_detail(("Ask", ask, short)),
            context=(f"from {record['from_label']}"
                     if record.get("from_label") else ""),
            waiting_since=record.get("created_at") or "",
            blocking=bool(record.get("blocking")),
            severity=record["severity"],
            severity_reason=record["severity_reason"],
            # #978: reads from THIS folded record only — `record` is
            # already `requests.recipient_join`'s output, never a raw row.
            claimed=bool(record.get("done_pending")),
            request_state=record.get("state"),
            commands=[
                ("accept", f"daimon request accept {rid}"),
                ("reject", f"daimon request reject {rid} --note \"<why>\""),
                ("needs-info", f"daimon request needs-info {rid}"),
            ]),
            _seq(original, rid)))
    return rows, suppressed


def _ledger_rows(project_dir, slug, *, masked=True, snap=None) -> list:
    """Agent-proposed rulings and refutations awaiting ratification.

    Polarity decides the verb family. `cli/_ledger.py` makes a different
    header split (a ruling by its rule text) because it prints the whole
    record; this queue row is a title plus a line.

    #1129: both are TITLED by their short human-written `subject`, bounded
    like every other lane. A ruling's verdict (its rule text, up to 280
    characters) is the line under the title, always shown, never a header.
    """
    records = refutations.records(project_dir=project_dir)
    seen = [row.get("refutation_id") for row in refutations.events(
        project_dir=project_dir)]
    rows = []
    candidates = [(rid, record) for rid, record in records.items()
                  if record.get("state") == "candidate"]
    visible = _masked_lane(project_dir, "refutations.jsonl",
                   [record for _rid, record in candidates],
                   masked=masked, snap=snap)
    for (rid, _original), record in zip(candidates, visible):
        ruling = record.get("polarity") == "ruling"
        family = "ruling" if ruling else "refute"
        subject = record.get("subject") or ""
        shown = display.shorten(subject, HEADLINE_CHARS)
        lines = [_detail(("Subject", subject, shown))]
        if ruling and display.one_line(record.get("verdict")):
            lines.append(f"Verdict: {display.one_line(record.get('verdict'))}")
        rows.append((_row(
            kind="ruling" if ruling else "refutation",
            record_id=rid, slug=slug,
            headline=shown,
            detail="\n".join(line for line in lines if line) or None,
            waiting_since=record.get("created_at") or "",
            commands=[
                ("ratify", f"daimon {family} ratify {rid}"),
                # #1238: the label names the outcome, not the verb. Every
                # record here is a candidate, so turning it down writes
                # reason "rejected" whichever polarity's verb does it.
                ("reject",
                 f"daimon {family} "
                 f"{'retire' if ruling else 'overturn'} {rid}"),
            ]),
            seen.index(rid) if rid in seen else 0))
    return rows


def _trust_rows(project_dir, slug, *, masked=True, snap=None) -> list:
    """Agent-proposed quarantines awaiting a human confirm/dismiss (#1109
    Slice 1). The one place a human sees a PROPOSED quarantine; the
    withholding passes read only the confirmed ones (`active_value_keys`)."""
    records = trust.records(project_dir=project_dir)
    seen = [row.get("quarantine_id") for row in trust.events(
        project_dir=project_dir)]
    rows = []
    candidates = [(tid, record) for tid, record in records.items()
                  if record.get("state") == "candidate"]
    visible = _masked_lane(project_dir, "trust.jsonl",
                   [record for _tid, record in candidates],
                   masked=masked, snap=snap)
    for (tid, _original), record in zip(candidates, visible):
        reason = trust.display_text(record.get("reason") or "")
        shown = display.shorten(reason, HEADLINE_CHARS)
        rows.append((_row(
            kind="trust", record_id=tid, slug=slug,
            headline=shown,
            detail=_detail(("Reason", reason, shown)),
            context=f"kind={record.get('kind')}",
            waiting_since=record.get("created_at") or "",
            commands=[
                ("confirm", f"daimon trust confirm {tid}"),
                ("dismiss", f"daimon trust dismiss {tid}"),
            ]),
            seen.index(tid) if tid in seen else 0))
    return rows


def _shape_loop_text(text) -> str | None:
    """The loop-text display contract (#1087), applied by `_amendment_rows`
    to the full text `_loop_texts` returns: one line via `display.one_line`,
    bounded to `_LOOP_TEXT_CAP` (the guard keeps a text of exactly CAP chars
    whole, as it has always been). None when nothing may be shown: the
    caller substitutes the unavailable placeholder."""
    shaped = display.one_line(text)
    if not shaped:
        return None
    if len(shaped) > _LOOP_TEXT_CAP:
        # Fits in CAP chars total, "…" included.
        shaped = display.shorten(shaped, _LOOP_TEXT_CAP - 1, hard=True)
    return shaped


def _loop_texts(item_ids, project_dir, snap=None) -> dict:
    """ONE batched, READ-ONLY lookup of loop text for a whole lane (#1407),
    returning each shown id's FULL one-lined text (bounding belongs to the
    row composition in `_amendment_rows`, so `detail` can carry what the
    headline cut). The read goes through `view.lookup_many`: the pointer window plus the index locator
    (`index_locate`, `mode=ro`, never refreshed), masked through the view
    over `snap`. A queue read never rebuilds or writes the recall index
    (scar 0136). Only ids whose text may be shown are in the map; every
    other id (absent, withheld, unreadable) renders the unavailable
    placeholder through the caller, so the row stays in the queue either
    way (amendments.py's own posture), it just cannot show what it is about.
    No try/except here: `view.lookup_many` is fail-open by contract (a
    missing, corrupt or foreign-schema index is a note on `Absent`, a torn
    pointer or session file is skipped, an unreadable trust ledger closes
    the snapshot), so a raise is a bug that must stay visible, not blank
    every row.

    The read is bounded to THIS project's own bucket by construction (never
    `DAIMON_EXTRA_READ_SLUGS`), so a decide row cannot show a different
    project's item text under the same id."""
    if not item_ids:
        return {}
    found = view.lookup_many(project_dir, item_ids, snap=snap)
    out = {}
    for item_id, result in found.items():
        if not isinstance(result, view.Found):
            continue
        text = display.one_line(result.item.get("text"))
        if text:
            out[item_id] = text
    return out


def _current_state(records: dict, item_id: str, exclude_id: str) -> str:
    """The target's state BEFORE this row's own claimed change (#1087): the
    newest RATIFIED amendment already settled for this item (excluding this
    row itself), or the literal `"open"` baseline when none exists — an
    amendment only ever targets an item that is still open (cli/amend.py's
    own propose-time gate). Fails toward `"?"`: an unreadable current state
    must never be silently rendered as `"open"`, which would claim more
    certainty than the read actually has."""
    try:
        ratified = [r for aid, r in records.items()
                    if aid != exclude_id and r.get("item_id") == item_id
                    and r.get("state") == "ratified"]
        if not ratified:
            return "open"
        ratified.sort(key=amendments.recency)
        return str(ratified[-1].get("change") or "open")
    except Exception:
        return "?"


_LOOP_TEXT_UNAVAILABLE = "(loop text unavailable)"


def _amendment_headline_parts(amend: dict) -> tuple:
    """`(shown loop text, suffix)`: what `_amendment_headline` joins, kept
    apart so a row can compare the loop text AS SHOWN with the full text.
    #1124: `<loop text>: <from> to <to>`, plus `(found: <label>)` when the row
    has an evidence role. A missed loop-text lookup falls back to the loop
    id, so the headline never reads `(loop text unavailable): ...`."""
    loop = amend.get("loop_text")
    if not loop or loop == _LOOP_TEXT_UNAVAILABLE:
        loop = amend.get("loop_id") or "?"
    # #1129: compose the suffix first, then bound only the foreign loop
    # text to what is left, so the state pair and the found label survive.
    suffix = (f": {amend.get('state_from') or '?'} to "
              f"{amend.get('state_to') or '?'}")
    if amend.get("role"):
        suffix += f" (found: {amend.get('found')})"
    return display.shorten(loop, HEADLINE_CHARS - len(suffix)), suffix


def _amendment_headline(amend: dict) -> str:
    """`<loop text>: <from> to <to>` bounded to `HEADLINE_CHARS`."""
    shown, suffix = _amendment_headline_parts(amend)
    return shown + suffix


def _amendment_rows(project_dir, slug, *, masked=True, snap=None) -> list:
    """Quote-verified amendments only.

    A candidate has not passed the session-end byte-check, so nothing is owed
    yet — `amendments.py` forbids surfacing one outright, because an unverified
    annotation would let an agent assert state with no transcription check.
    `verified` is exactly the set the briefing already renders with a
    confirm/reject pair.

    #1087: each row now carries the loop's own text, its current state, the
    claimed change, and a neutral `found` label — see `_loop_texts` (the
    batched read-only loop-text lookup), `_current_state`, and
    `amendments.found_label`. `headline` is composed at
    read time from those fields (`_amendment_headline`), so it reads as a
    sentence about the change (#1124) even when the quote is a log fragment. The raw
    evidence quote rides in `amend["evidence"]` (never truncated here): the
    fan-out card in `cli/lifecycle.py` groups rows on this exact value, and
    the CLI render is what truncates for display.
    """
    records = amendments.records(project_dir=project_dir)
    seen = [row.get("amendment_id") for row in amendments.events(
        project_dir=project_dir)]
    rows = []
    verified = [(aid, record) for aid, record in records.items()
                if record.get("state") == "verified"]
    visible = _masked_lane(project_dir, "amendments.jsonl",
                   [record for _aid, record in verified],
                   masked=masked, snap=snap)
    # #1407: the loop text for every row comes from ONE batched read-only
    # lookup (`view.lookup_many`) over the verified ids, not one lookup per
    # row — a queue read never rebuilds the recall index.
    item_ids = [str(record.get("item_id") or "")
                for (_aid, _original), record in zip(verified, visible)]
    texts = _loop_texts(item_ids, project_dir, snap)
    for (aid, _original), record, item_id in zip(verified, visible,
                                                 item_ids):
        role = str(record.get("evidence_role") or "")
        full = texts.get(item_id)
        amend = {
            "loop_id": item_id or "?",
            "loop_text": _shape_loop_text(full) or _LOOP_TEXT_UNAVAILABLE,
            "state_from": _current_state(records, item_id, aid),
            "state_to": record.get("change") or "?",
            "evidence": record.get("evidence") or "",
            "role": role,
            "found": amendments.found_label(role),
            "note": str(record.get("note") or "").strip(),
        }
        shown, suffix = _amendment_headline_parts(amend)
        # The full loop text only when there is one to show: the id
        # fallback and the placeholder shorten nothing.
        detail = _detail(("Loop", full, shown)) if full else None
        rows.append((_row(
            kind="amendment", record_id=aid, slug=slug,
            headline=shown + suffix,
            detail=detail,
            waiting_since=record.get("created_at") or "",
            commands=[
                ("confirm", f"daimon amend ratify {aid}"),
                ("reject", f"daimon amend reject {aid}"),
            ],
            amend=amend),
            seen.index(aid) if aid in seen else 0))
    return rows


# #1129: the lane registry. ONE place says which kinds each source emits
# and how they rank (`_ledger_rows` emits both ruling and refutation);
# `_KIND_RANK` and `queue`'s source list derive from it, and a census test
# holds it equal to what the lanes really emit.
#
# Requests first: someone else is blocked on them. Then quote-verified
# amendments, which are already rendering in briefings as unconfirmed claims.
# Ledger candidates last: nothing renders them yet, so nothing is misleading
# while they wait. `trust` ranks WITH ruling/refutation for the identical
# reason: a proposed quarantine withholds nothing until a human confirms it.
# `_request_rows` returns `(rows, suppressed)` and runs first in `queue`.
_LANES = (
    (_request_rows, {"request": 0}),
    (_ledger_rows, {"ruling": 2, "refutation": 2}),
    (_amendment_rows, {"amendment": 1}),
    (_trust_rows, {"trust": 2}),
)
_KIND_RANK = {kind: rank for _source, ranks in _LANES
              for kind, rank in ranks.items()}


class Queue(NamedTuple):
    """`queue_typed`'s answer: the rows of `queue` and the notes of the
    ledgers its lanes read (worded by `display`, one line per ledger that is
    not read as-is, plus `sender-skipped` for the request lane)."""
    rows: list
    notes: tuple


def queue_notes(*, project_dir=None, joined=None) -> tuple:
    """The notes of the ledgers `queue`'s lanes read: one line for each lane
    ledger (requests, refutations, amendments, trust) whose registry read
    posture is not OPEN in its current state, and `sender-skipped` for the
    senders the request lane's join left out. A lane that cannot be read is
    still omitted from the rows (the fail-open contract of `queue`); what
    changes is that it is said. `joined` is the request join a caller already
    holds."""
    project_dir = config.resolve_project_dir(project_dir)
    slug = store.bucket_of(project_dir)
    notes: list[str] = []
    if slug:
        lanes = ("requests.jsonl", "refutations.jsonl", "amendments.jsonl",
                 "trust.jsonl")
        states = view.ledger_states(slug, lanes)
        for name in lanes:
            st = states[name]
            if view.posture(name, st.health) is not view.ReadPosture.OPEN:
                notes.append(display.ledger_note(
                    name, st.health.value, st.detail, st.unscannable))
    notes.extend((joined or requests.join(project_dir)).notes)
    return display.cap_notes(notes)


def queue_with_notes(*, project_dir=None, masked: bool = True) -> tuple:
    """`(queue(...), queue_notes(...))` from ONE read of the request join:
    what a surface that shows both asks for."""
    project_dir = config.resolve_project_dir(project_dir)
    joined = requests.join(project_dir)
    return (_queue(project_dir, joined, masked),
            queue_notes(project_dir=project_dir, joined=joined))


def queue_typed(*, project_dir=None, masked: bool = True) -> Queue:
    """`queue`'s rows with `queue_notes`: the typed core a surface that shows
    the notes asks for. `queue` itself keeps its dict shape (`api.queue`)."""
    result, notes = queue_with_notes(project_dir=project_dir, masked=masked)
    return Queue(result["rows"], notes)


@config.refuses_checkout("project_dir")
def queue(*, project_dir=None, masked: bool = True) -> dict:
    """{"rows": [...], "excluded": {...}} for this project.

    Fail-open per source: one unreadable ledger degrades that lane rather than
    emptying the queue, because a human-facing backlog that silently renders
    nothing is worse than one that renders less.

    The rows carry text a reader may see (11c): each lane's prose is judged
    over the bucket's snapshot, taken before any lane runs so a judge that
    fails fails the call instead of emptying a lane. `masked=False` is for a
    caller that only counts the rows and renders none of their text.
    """
    # #948: one resolution, shared with the CLI. Everything below keys
    # on the project, so a caller standing in a subdir must not answer
    # for a bucket of its own.
    return _queue(config.resolve_project_dir(project_dir), None, masked)


def _queue(project_dir, joined, masked: bool = True) -> dict:
    slug = store.bucket_of(project_dir)
    try:
        snap = view.judge(slug).snap if masked else None
    except Exception as exc:  # noqa: BLE001
        raise MaskFailed(type(exc).__name__) from exc
    pairs, suppressed = [], 0
    try:
        request_pairs, suppressed = _request_rows(
            project_dir, slug, joined, masked=masked, snap=snap)
        pairs += request_pairs
    except MaskFailed:
        raise
    except Exception:
        pass
    for source, _ranks in _LANES:
        if source is _request_rows:
            continue
        try:
            pairs += source(project_dir, slug, masked=masked, snap=snap)
        except MaskFailed:
            raise
        except Exception:
            pass
    pairs.sort(key=lambda pair: _order_key(pair[0], pair[1]))
    return {
        "rows": [row for row, _seq in pairs],
        "excluded": {"suppressed": suppressed},
    }


# ---- slice 3: foreign counts -----------------------------------------------
#
# `queue` answers "what is waiting on me, HERE". `foreign_counts` answers a
# different question: how much is waiting on the human in every OTHER
# project — as INTEGERS ONLY. Scar 0055 governs this surface completely: the
# serializer captures tool_result payloads, so printing a foreign bucket's
# own record text into a `daimon decide` run inside THIS project copies that
# plaintext into THIS project's checkpoint, where the origin's `forget` can
# never reach it. So nothing below may return a record, an id, or text —
# only a count per owning slug.


def _strip_plaintext(row: dict) -> dict:
    """Presence sentinel for every scalar field the requests ledger's registry
    `prose` column names:
    `"x"` if the original held non-whitespace content, `""` otherwise. Every
    other key passes through untouched. Applied at the READ boundary, before
    folding, so a foreign bucket's ask/why/note/evidence/from_label never
    travels through this project's process as real text.

    A sentinel, not a dropped field: `requests.fold`'s read-boundary shape
    check (requests.py:333) rejects an `opened` row whose `ask` is empty, so
    dropping the field would silently undercount and disagree with what
    `decide` shows inside the owning project.
    """
    out = dict(row)
    for field in surfaces.scalar_prose_fields(requests._LEDGER):
        if field in out:
            out[field] = "x" if str(out.get(field) or "").strip() else ""
    return out


class _Tally:
    """The other buckets a fleet-wide pass left out (`skipped`) or read
    around (`degraded`), by slug, so the note counts projects and not
    ledgers."""

    def __init__(self) -> None:
        self.skipped: set[str] = set()
        self.degraded: set[str] = set()
        # origin bucket -> error class of a fold that raised (#1338)
        self.fold_failed: dict[str, str] = {}

    def notes(self) -> tuple:
        scoped = config.tenant_scoped()
        out = []
        if self.skipped:
            out.append(display.elsewhere_skipped_note(len(self.skipped),
                                                      scoped))
        torn = self.degraded - self.skipped
        if torn:
            out.append(display.elsewhere_degraded_note(len(torn), scoped))
        if self.fold_failed:
            out.append(display.elsewhere_fold_failed_note(
                sorted(self.fold_failed.items()), scoped))
        return tuple(out)


def _foreign_rows(bucket: str, name: str, own: str | None,
                  tally: "_Tally | None"):
    """The raw rows of another bucket's ledger `name`, through the one
    foreign seam (`store.foreign_ledger`), or None when the registry says to
    skip that source. The own bucket is no foreign source: its health is the
    snapshot's to say. A skipped or torn bucket is recorded in `tally`."""
    if bucket == own:
        return store.foreign_ledger(bucket, name).read.rows
    got = store.foreign_ledger(bucket, name)
    if got.skip:
        if tally is not None:
            tally.skipped.add(bucket)
        return None
    if got.degraded and tally is not None:
        tally.degraded.add(bucket)
    return got.read.rows


def _foreign_request_counts(slug: str | None,
                            tally: "_Tally | None" = None) -> dict[str, int]:
    """Every foreign project's waiting request count, in ONE fleet-wide pass.

    A request's rows can span two buckets — the `opened` row in the
    sender's, a verdict or suppression in the recipient's — so computing
    this per foreign project via `queue`/`recipient_join` would each rescan
    every bucket in the fleet: O(N^2). Here every bucket
    (`requests._bucket_slugs()`) is read exactly once, rows are grouped by
    `request_id` across buckets, and each group is folded once — reusing
    `requests.fold` rather than a second counting state machine, so this
    lane can never drift from the transitions `queue`'s own request lane
    already trusts (suppression, rejection terminality, the human-only
    verdict re-check).

    #961 slice 4: without an injected policy history, an agent's `work`
    accept landed under a covering ruling folds here exactly like a bare,
    still-open ask — `fold`'s own widened exception is gated on the SAME
    injected set every other caller resolves, and this composer calls
    `fold` directly, so it owes it the same injection. That would over-count
    a decided ask as "waiting" in the fleet tally and send a person to a
    project with nothing to decide, the exact defect #961 slice 3 review
    finding 2 already fixed for `info` asks. Resolved per RECIPIENT project
    (each group's `to`, read off its raw founder row before any fold — the
    same shape `_founder_by_id` already reads
    raw fields for) and cached, since a fleet with many asks addressed to
    the same project must not re-read that project's ruling ledger once per
    ask.
    """
    by_id: dict[str, list] = {}
    for bucket in requests._bucket_slugs():
        raw = _foreign_rows(bucket, "requests.jsonl", slug, tally)
        if raw is None:
            continue
        try:
            rows = requests.events(project_dir=bucket, rows=raw)
        except Exception:
            continue
        for row in rows:
            # `events` already filtered every row through `requests.is_request_id`
            # (requests.py:285-288), so the id is present and well-formed
            # here — no second guard, which would be unreachable.
            rid = str(row.get("request_id") or "")
            stripped = _strip_plaintext(row)
            # #961 slice 4: the same transient, in-memory-only stamp
            # `recipient_join` gives a foreign-bucket row before folding —
            # `fold`'s own `_founder_by_id` pre-pass reads it off the
            # founder row to resolve which sender a covering ruling must
            # name. `_strip_plaintext` already returns a fresh dict, so this
            # never touches anything the original `events()` list holds.
            stripped["_origin_slug"] = bucket
            by_id.setdefault(rid, []).append(stripped)
    counts: dict[str, int] = {}
    # One shared read per ruling ledger across the whole fleet pass: many asks
    # to the same project must not re-read its ledger once per ask.
    reads = requests.PolicyReads()
    for rows in by_id.values():
        origin = next((str(r.get("_origin_slug") or "") for r in rows
                       if r.get("event") == "opened"), "")
        try:
            folded = requests.fold(rows, requests.fold_inputs(
                rows, perspective=requests.Perspective.FLEET, reads=reads))
        except Exception as exc:
            # #1338: a group that cannot be folded is NAMED, never dropped
            # silently from the count. Its origin and the error class reach
            # the decide footer through the tally's notes.
            if tally is None:
                raise
            tally.fold_failed.setdefault(origin, type(exc).__name__)
            continue
        for record in folded.values():
            to = str(record.get("to") or "")
            if not to or to == slug:
                continue  # this project's own inbox is `queue`'s, not ours
            if record.get("state") not in requests._SENDER_MOVABLE:
                continue
            if record.get("suppressed"):
                continue
            counts[to] = counts.get(to, 0) + 1
    return counts


def _ledger_bucket_slugs() -> list[str]:
    """Every project bucket directory under the checkpoint root.

    Unlike the request lane, rulings/refutations and amendments are
    genuinely single-bucket ledgers — a foreign bucket's own record lives
    only in that bucket, never split across two. So every bucket has to be
    checked directly rather than joined; a bucket with no refutations.jsonl
    or amendments.jsonl yet simply reads back `{}` from `.records()`.
    """
    return [child.name for child in store.bucket_dirs().buckets]


def _foreign_ledger_counts(slug: str | None,
                           tally: "_Tally | None" = None) -> dict[str, int]:
    """Candidate rulings/refutations and verified amendments in every OTHER
    bucket, read directly (single-bucket lanes) — fail-open per bucket, per
    lane, matching `queue`'s own degradation posture. Only `state` survives
    past the read: the record itself (subject, verdict, evidence text) is
    dropped before this returns.
    """
    counts: dict[str, int] = {}
    for bucket in _ledger_bucket_slugs():
        if bucket == slug:
            continue
        raw = _foreign_rows(bucket, "refutations.jsonl", slug, tally)
        if raw is not None:
            try:
                for record in refutations.records(rows=raw).values():
                    if record.get("state") == "candidate":
                        counts[bucket] = counts.get(bucket, 0) + 1
            except Exception:
                pass
        raw = _foreign_rows(bucket, "amendments.jsonl", slug, tally)
        if raw is not None:
            try:
                for record in amendments.records(rows=raw).values():
                    if record.get("state") == "verified":
                        counts[bucket] = counts.get(bucket, 0) + 1
            except Exception:
                pass
    return counts


class ForeignQueues(NamedTuple):
    """`foreign_queues_typed`'s answer: each other bucket's queue and the
    `elsewhere-*` notes of the buckets a ledger of which could not be read."""
    queues: list
    notes: tuple


class ForeignCounts(NamedTuple):
    """`foreign_counts_typed`'s answer: the integer counts per other project
    and the `elsewhere-*` notes."""
    counts: dict
    notes: tuple


def foreign_queues(*, project_dir=None) -> list[tuple[str, dict]]:
    """`foreign_queues_typed(...).queues`; see it."""
    return foreign_queues_typed(project_dir=project_dir).queues


def foreign_queues_typed(*, project_dir=None) -> ForeignQueues:
    """Slice 4: every OTHER bucket's own queue, as TEXT, behind the explicit
    `--all-projects` the caller typed. [(slug, queue-result), ...], buckets
    with nothing waiting and nothing suppressed omitted.

    Composed PER BUCKET, never as one global fold, and that is the whole
    design: each bucket's request lane runs its own `recipient_join` (its
    own orphan gate, its own suppression semantics) and its ledger lanes
    read its own files, exactly as `queue` does for the local project. A
    single fold across buckets would lose the recipient the staleness anchor
    belongs to and delete the join that stops an agent from marking a foreign
    ask done. Every printed command carries `--slug=<slug>` (the `=` form,
    since a slug starts with '-'), so it runs from wherever the person is
    standing. Fail-open per bucket, matching `foreign_counts`.

    Scar 0055 still governs the DEFAULT surface: nothing here is reached
    without the flag, and the caller typing it is the user-invoked crossing
    `recall --all-projects` already is."""
    own = store.project_bucket(project_dir)
    # A project can be waited on before it has ever written a bucket of its
    # own: its mail sits in the SENDER's ledger, addressed by slug. So the
    # candidates are every bucket directory plus every `to` an opened row
    # names, ids only, no text read here.
    tally = _Tally()
    candidates = set(_ledger_bucket_slugs())
    for bucket in requests._bucket_slugs():
        raw = _foreign_rows(bucket, "requests.jsonl", own, tally)
        if raw is None:
            continue
        try:
            rows = requests.events(project_dir=bucket, rows=raw)
        except Exception:
            continue
        for row in rows:
            if row.get("event") == "opened" and str(row.get("to") or ""):
                candidates.add(str(row.get("to")))
    out: list[tuple[str, dict]] = []
    for bucket in sorted(candidates):
        if bucket == own:
            continue
        # A bucket whose ledgers cannot be proven is left out whole: a queue
        # composed from some of its lanes would read as all of them.
        readable = [_foreign_rows(bucket, name, own, tally) is not None
                    for name in ("requests.jsonl", "refutations.jsonl",
                                 "amendments.jsonl")]
        if not all(readable):
            continue
        try:
            result = queue(project_dir=bucket)
        except MaskFailed:
            raise
        except Exception:
            continue
        rows = result.get("rows") or []
        suppressed = (result.get("excluded") or {}).get("suppressed") or 0
        if not rows and not suppressed:
            continue
        for row in rows:
            row["commands"] = [(label, f"{command} --slug={bucket}")
                               for label, command in row.get("commands") or []]
        out.append((bucket, result))
    return ForeignQueues(out, tally.notes())


def foreign_counts(*, project_dir=None) -> dict[str, int]:
    """`foreign_counts_typed(...).counts`; see it.

    The counts-only form is what a surface SHOWS (the `decide` footer). On a
    tenant-scoped home it is empty without reading anything (#1223): a host
    must not learn that other buckets exist. The typed form keeps its notes,
    which already have a tenant wording without a count."""
    if config.tenant_scoped():
        return {}
    return foreign_counts_typed(project_dir=project_dir).counts


def foreign_counts_typed(*, project_dir=None) -> ForeignCounts:
    """{"slug": waiting_count} for every OTHER project's decide queue —
    integers only, never records, ids, or text. This project's own slug is
    excluded; its own queue is `queue()` above.

    Fail-open at both lane boundaries: an unreadable foreign bucket
    degrades that bucket's contribution, never the whole count, and never
    `queue`'s own local result.
    """
    slug = store.project_bucket(project_dir)
    counts: dict[str, int] = {}
    tally = _Tally()
    try:
        for foreign_slug, n in _foreign_request_counts(slug, tally).items():
            counts[foreign_slug] = counts.get(foreign_slug, 0) + n
    except Exception:
        pass
    try:
        for foreign_slug, n in _foreign_ledger_counts(slug, tally).items():
            counts[foreign_slug] = counts.get(foreign_slug, 0) + n
    except Exception:
        pass
    return ForeignCounts(counts, tally.notes())
