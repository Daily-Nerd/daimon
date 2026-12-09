"""What other people's machines sent this person: the fold and its display
(D1, #1350).

Input is the rows of `.peers/inbound.jsonl` and nothing else. The fold moves
no request state (R1): a report is what a device said, reported through the
transport and never proven, so every line that names a remote party goes
through one helper (`_said`) that says so. Its meaning is a pure function of
the stored set (R2): grouping, validity, identity, conflict and holds are
recomputed on every read and arrival order decides nothing.

* One request key, `(org, requester, request_id)`, groups the reports of one
  request. The addressee is fixed by the opening and a revision that changes it
  is invalid. A report whose opening has not arrived is `waiting`.
* A report's role comes from `requests.EVENT_ROLE`, the one table; the party it
  must come from follows from it. This module keeps no copy.
* Two different bodies under one `(sender_person, event_id)` are both shown
  and neither counts. Two different verdicts from the addressee on one
  revision are a conflict, shown and counted by neither.
* A completion claim with no valid accept of its revision is pending: its
  evidence is dropped by the fold, by the same rule the sender-side fold uses
  (`requests.claim_withheld_from_sender`).

Remote prose (a title, an ask, a note, evidence) is printed only when the
caller says it is a human reading (`human=True`); both renderers require the
word, with no default. Counts, notes and closed fields (tokens) are all an
agent-facing surface carries.
"""
from __future__ import annotations

import base64
import binascii
import textwrap
from types import MappingProxyType
from dataclasses import dataclass, replace
from typing import Mapping, NamedTuple

from . import (authority, config, invite, marks, peer_messages, requests,
               transport_ledger, view)
from .display import ledger_note
from .surfaces import ReadPosture

REPORTED = "(reported through daimon transport, not proven)"
HUMAN_ONLY = "titles and bodies are shown to a human only"
VERDICTS = ("accepted", "rejected", "needs_info")
_OPENINGS = ("opened", "revised")
_EVENT_ORDER = {name: i for i, name in enumerate(
    ("opened", "revised", "severity_set", "withdrawn", "needs_info",
     "accepted", "rejected", "replied", "done"))}
_REQUIRED = ("org", "requester", "request_id", "type", "revision", "event_id")

VALID, INVALID, WAITING = "valid", "invalid", "waiting"
INCONSISTENT, CONFLICT = "inconsistent", "conflict"


@dataclass(frozen=True)
class Report:
    """One report in custody, whatever envelopes carried it. `identity` is
    `(sender_person, body_sha256)`. `prose` is empty for a forgotten report
    and for a completion claim whose accept has not arrived."""
    identity: tuple
    sender_person: str | None
    sender_kid: str
    recipient_person: str
    org: str
    envelopes: tuple
    received_at: str
    outcome: str
    content_type: str
    event: str
    revision: int
    event_id: str
    closed: Mapping
    prose: Mapping
    state: str = VALID
    reason: str = ""
    pending_claim: bool = False

    @property
    def requester(self) -> str:
        return str(self.closed["requester"])


@dataclass(frozen=True)
class Held:
    """One offered message this machine did not take: no bytes, no prose."""
    envelope_id: str
    body_sha256: str
    sender_kid: str
    sender_person: str | None
    recipient_person: str
    org: str
    content_type: str
    received_at: str
    reasons: tuple
    fields: tuple
    epochs: tuple
    closed: Mapping


@dataclass(frozen=True)
class Group:
    key: tuple                 # (org, requester, request_id)
    addressee: str | None
    reports: tuple


@dataclass(frozen=True)
class Conflict:
    key: tuple
    revision: int
    person: str
    reports: tuple


@dataclass(frozen=True)
class Inconsistency:
    sender_person: str | None
    event_id: str
    reports: tuple


@dataclass(frozen=True)
class Folded:
    groups: tuple = ()
    held: tuple = ()
    conflicts: tuple = ()
    inconsistencies: tuple = ()
    taken: int = 0
    markers: int = 0
    unplaced: int = 0


# ---- the fold ---------------------------------------------------------------

def _placed(row: dict) -> tuple | None:
    """`(closed, prose)` of a custody row, or None when it cannot be placed:
    a body that is not base64, or one that names no request."""
    content_type = str(row.get("content_type", ""))
    closed: dict
    prose: dict
    if row.get("outcome") == "forgotten":
        closed, prose = dict(row.get("closed") or {}), {}
    else:
        try:
            body = base64.b64decode(str(row.get("body_b64", "")),
                                    validate=True)
        except (binascii.Error, ValueError):
            return None
        closed, prose = peer_messages.split(content_type, body)
    if not all(name in closed for name in _REQUIRED):
        return None
    return closed, prose


def _draft(rows: list) -> tuple:
    """Group custody rows into reports by identity, hold rows into held
    messages by `(envelope, body)`, and count what is neither."""
    reports: dict = {}
    holds: dict = {}
    markers = 0
    unplaced: set = set()
    for row in rows:
        event = row.get("event")
        if event == "unparseable":
            markers += 1
        elif event == "received":
            placed = _placed(row)
            if placed is None:
                unplaced.add((row.get("envelope_id"), row.get("body_sha256")))
                continue
            key = (row.get("sender_person"), row.get("body_sha256"))
            reports.setdefault(key, []).append((row, placed))
        elif event == "held":
            holds.setdefault((row.get("envelope_id"),
                              row.get("body_sha256")), []).append(row)
    return reports, holds, markers, len(unplaced)


def _merge(key: tuple, found: list) -> Report:
    """One report from every row that carries it. Forgotten beats bytes (a
    total order over outcomes, not over time); the rest is the row of the
    least envelope id, so no field follows arrival order."""
    found = sorted(found, key=lambda pair: str(pair[0].get("envelope_id")))
    forgotten = [p for p in found if p[0].get("outcome") == "forgotten"]
    row, (closed, prose) = (forgotten or found)[0]
    first = found[0][0]
    return Report(
        identity=key, sender_person=first.get("sender_person"),
        sender_kid=str(first.get("sender_kid", "")),
        recipient_person=str(first.get("recipient_person", "")),
        org=str(first.get("org", "")),
        envelopes=tuple(sorted({str(r.get("envelope_id")) for r, _ in found})),
        received_at=min(str(r.get("received_at", "")) for r, _ in found),
        outcome="forgotten" if forgotten else "bytes",
        content_type=str(row.get("content_type", "")),
        event=str(closed["type"]), revision=int(closed["revision"]),
        event_id=str(closed["event_id"]), closed=closed,
        prose={} if forgotten else prose)


def _held(key: tuple, found: list) -> Held:
    found = sorted(found, key=lambda r: str(r.get("received_at", "")))
    first = found[0]
    return Held(
        envelope_id=str(key[0]), body_sha256=str(key[1]),
        sender_kid=str(first.get("sender_kid", "")),
        sender_person=first.get("sender_person"),
        recipient_person=str(first.get("recipient_person", "")),
        org=str(first.get("org", "")),
        content_type=str(first.get("content_type", "")),
        received_at=min(str(r.get("received_at", "")) for r in found),
        reasons=tuple(sorted({str(r.get("reason")) for r in found})),
        fields=tuple(sorted({f for r in found
                             for f in (r.get("fields") or ())})),
        epochs=tuple(sorted({str(r.get("admission_epoch")) for r in found})),
        closed=dict(first.get("closed") or {}))


def _check(report: Report, addressee: str | None) -> tuple:
    """`(state, reason)` of one report against its request's addressee."""
    closed = report.closed
    role = requests.EVENT_ROLE.get(report.event)
    if role is None:
        return INVALID, "an event this version does not know"
    if closed["org"] != report.org:
        return INVALID, "org differs from the envelope's"
    if report.sender_person is None:
        return INVALID, "no sender was reported"
    requester = report.requester
    named = closed.get("addressee")
    if report.event == "opened":
        if report.sender_person != requester:
            return INVALID, "not reported by the requester"
        if report.recipient_person not in (requester, named):
            return INVALID, "not addressed to the receiving person"
        return VALID, ""
    if role == requests.ROLE_SENDER and report.sender_person != requester:
        return INVALID, "not reported by the requester"
    if addressee is None:
        return WAITING, "its opening has not arrived"
    if report.recipient_person not in (requester, addressee):
        return INVALID, "not addressed to the receiving person"
    if report.event == "revised" and named != addressee:
        return INVALID, "addressee changed by a revision"
    if role == requests.ROLE_RECIPIENT and report.sender_person != addressee:
        return INVALID, "not reported by the addressee"
    if role == requests.ROLE_EITHER and report.sender_person not in (
            requester, addressee):
        return INVALID, "reported by neither the requester nor the addressee"
    return VALID, ""


def _judge(key: tuple, members: list) -> tuple:
    """`(Group, conflicts)` for one request key. Reports already marked
    inconsistent are left as they are and open nothing."""
    judged: dict = {}
    for report in members:
        if report.state == INCONSISTENT:
            judged[report.identity] = report
        elif report.event == "opened":
            state, reason = _check(report, None)
            judged[report.identity] = replace(report, state=state,
                                              reason=reason)
    named = {r.closed["addressee"] for r in judged.values()
             if r.event == "opened" and r.state == VALID}
    addressee = next(iter(named)) if len(named) == 1 else None
    if len(named) > 1:
        for ident, report in list(judged.items()):
            if report.event == "opened" and report.state == VALID:
                judged[ident] = replace(
                    report, state=INVALID,
                    reason="conflicting openings name different addressees")
    for report in members:
        if report.identity in judged:
            continue
        state, reason = _check(report, addressee)
        judged[report.identity] = replace(report, state=state, reason=reason)
    reports = list(judged.values())
    conflicts = []
    by_revision: dict = {}
    for report in reports:
        if report.event in VERDICTS and report.state == VALID:
            by_revision.setdefault((report.revision, report.sender_person),
                                   []).append(report)
    clashing: set = set()
    for (revision, person), answered in sorted(by_revision.items()):
        if len(answered) > 1:
            clashing.update(r.identity for r in answered)
            conflicts.append(Conflict(key, revision, str(person),
                                      tuple(_ordered(answered))))
    accepted = {r.revision for r in reports
                if r.event == "accepted" and r.state == VALID
                and r.identity not in clashing}
    final = []
    for report in reports:
        if report.identity in clashing:
            report = replace(report, state=CONFLICT,
                             reason="a different answer exists for this "
                                    "revision")
        if report.event == "done" and requests.claim_withheld_from_sender(
                accepted=report.revision in accepted,
                self_addressed=report.requester == addressee):
            report = replace(report, prose={}, pending_claim=True)
        final.append(report)
    return Group(key, addressee, tuple(_ordered(final))), tuple(conflicts)


def _ordered(reports) -> list:
    return sorted(reports, key=lambda r: (
        r.revision, _EVENT_ORDER.get(r.event, 99), str(r.sender_person),
        r.identity[1]))


def fold(rows: list) -> Folded:
    """The folded view of a ledger's rows. Pure: no store, no clock, and the
    same set of rows gives the same result in any order."""
    reports, holds, markers, unplaced = _draft(rows)
    drafts = [_merge(key, found) for key, found in reports.items()]
    custody = {(env, r.identity[1]) for r in drafts for env in r.envelopes}
    held = tuple(sorted(
        (_held(key, found) for key, found in holds.items()
         if key not in custody), key=lambda h: (h.envelope_id,
                                                 h.body_sha256)))
    by_event: dict = {}
    for report in drafts:
        by_event.setdefault((report.sender_person, report.event_id),
                            []).append(report)
    inconsistencies = []
    flagged: set = set()
    for (person, event_id), same in sorted(
            by_event.items(), key=lambda kv: (str(kv[0][0]), kv[0][1])):
        if len(same) > 1:
            flagged.update(r.identity for r in same)
            inconsistencies.append(Inconsistency(
                person, event_id, tuple(_ordered(same))))
    drafts = [replace(r, state=INCONSISTENT,
                      reason="another body exists under the same event id")
              if r.identity in flagged else r for r in drafts]
    grouped: dict = {}
    for report in drafts:
        key = (str(report.closed["org"]), report.requester,
               str(report.closed["request_id"]))
        grouped.setdefault(key, []).append(report)
    groups, conflicts = [], []
    for key in sorted(grouped):
        group, clash = _judge(key, grouped[key])
        groups.append(group)
        conflicts.extend(clash)
    return Folded(tuple(groups), held, tuple(conflicts),
                  tuple(inconsistencies), len(drafts), markers, unplaced)


def counts(folded: Folded) -> dict:
    """Counts only, for a surface that carries no remote text."""
    states = [r.state for g in folded.groups for r in g.reports]
    return {"taken": folded.taken, "held": len(folded.held),
            "groups": len(folded.groups),
            "conflicts": len(folded.conflicts),
            "invalid": states.count(INVALID),
            "waiting": states.count(WAITING),
            "inconsistent": states.count(INCONSISTENT)}


def metadata(folded: Folded) -> dict:
    """The fold as JSON-safe structure and nothing a sender wrote in prose:
    counts, the groups with each report's event, revision, state and the
    persons and envelopes it names, the held messages and the conflicts."""
    return {
        "counts": counts(folded),
        "groups": [{
            "org": g.key[0], "requester": g.key[1], "request_id": g.key[2],
            "addressee": g.addressee,
            "reports": [{
                "event": r.event, "revision": r.revision, "state": r.state,
                "reason": r.reason, "sender_person": r.sender_person,
                "envelopes": list(r.envelopes), "outcome": r.outcome,
                "pending_claim": r.pending_claim,
                "received_at": r.received_at} for r in g.reports]}
            for g in folded.groups],
        "held": [{
            "envelope_id": h.envelope_id, "sender_kid": h.sender_kid,
            "sender_person": h.sender_person, "content_type": h.content_type,
            "received_at": h.received_at, "reasons": list(h.reasons),
            "fields": list(h.fields), "epochs": list(h.epochs)}
            for h in folded.held],
        "conflicts": [{
            "requester": c.key[1], "request_id": c.key[2],
            "revision": c.revision, "person": c.person,
            "answers": len(c.reports)} for c in folded.conflicts],
    }


def count_line(folded: Folded) -> str | None:
    """The one line a briefing prints: counts, no sender, no text. None when
    nothing was taken or held."""
    if not folded.taken and not folded.held:
        return None
    return invite.pick(marks.PEERS_LINE, marks.PEERS_LINE_BARE,
                       "daimon request peer list").format(
        taken=folded.taken, held=len(folded.held))


def load() -> tuple:
    """`(folded, read)` from the ledger as it is now."""
    got = transport_ledger.read()
    return fold(got.rows), got


def note(got) -> str | None:
    """The ledger note for a peers ledger that is not clean, worded by the one
    presenter every ledger note goes through, or None when it reads open."""
    state = got.health.value
    if view.posture(transport_ledger.LEDGER, got.health) is ReadPosture.OPEN:
        return None
    return ledger_note(transport_ledger.LEDGER, state, got.detail,
                       got.cannot_scan)


def _unfoldable(exc: Exception) -> str:
    """The note for a fold that raised: the type of the failure, never its
    message (a message can carry what was read)."""
    return ledger_note(transport_ledger.LEDGER, "unreadable",
                       f"fold raised {type(exc).__name__}")


def brief_lines() -> tuple:
    """The lines a briefing prints for the peers ledger: the count line, then
    the ledger note when it is not clean. Empty when there is nothing to say.
    Carries no remote text, and a fold that raises is a note, never a blank
    briefing."""
    try:
        folded, got = load()
        return tuple(line for line in (count_line(folded), note(got)) if line)
    except Exception as exc:  # noqa: BLE001 - a fold's raise is a note
        return (_unfoldable(exc),)


def status_fact() -> dict:
    """`{taken, held, note}` for `daimon status`, the MCP tools and the host
    API: counts and the ledger note, no remote text."""
    try:
        folded, got = load()
        return {"taken": folded.taken, "held": len(folded.held),
                "note": note(got)}
    except Exception as exc:  # noqa: BLE001 - a fold's raise is a note
        return {"taken": 0, "held": 0, "note": _unfoldable(exc)}


# ---- the openings a person reported (host API) --------------------------------

class ReceivedRequestsError(RuntimeError):
    """`received_requests` could not answer. Raised, never an empty tuple: an
    empty answer would read as "no requests"."""


class PeerRequestRef(NamedTuple):
    """One request a person's device reported opening: closed tokens only."""
    org: str
    requester: str
    addressee: str
    request_id: str
    revision: int
    withdrawn: bool = False
    subject: str | None = None


def received_requests(person: str) -> tuple[PeerRequestRef, ...]:
    """The requests whose opening `person`'s device reported to this machine,
    as `PeerRequestRef`s sorted by `(org, request_id)`, read from the same fold
    `daimon request peer` shows. Reported, not proven (R4): `requester` is who
    the transport said sent the opening, so this says "this is what was
    reported", never "this person asked".

    One item per request key `(org, requester, request_id)`. `revision` is the
    highest revision among its VALID openings (`opened`, `revised`), and
    `addressee` the one the valid openings name. Left out, each by the fold's
    own state and not by a rule of this function:
    - a key with no valid opening: an opening that is invalid (not from the
      requester, not addressed to a party, a revision that changes the
      addressee, openings that name two addressees), inconsistent (two bodies
      under one event id), or a report whose opening has not arrived
      (waiting);
    - a key with a conflict (two different verdicts from the addressee on one
      revision): a request the fold counts no answer for must not look
      answerable.
    A forgotten opening still counts: its closed fields survive a forget, its
    prose never reaches the fold.

    `withdrawn` is True once any VALID `withdrawn` report from the requester
    exists, in any row order: a withdrawal is final (as in the local fold), so
    a later revision does not undo it. The request stays in the result. Like
    everything here it is reported, not proven; a withdrawal that is not from
    the requester is invalid and leaves it False. `subject` is the optional
    closed token of the highest-revision VALID opening: None when that opening
    omits it or when valid openings of that revision disagree. Read the fields
    by attribute: the tuple grows at the end as the fold learns more.

    No title, ask, why, note, evidence, sender
    key, envelope, body hash or hold reason is read into the result.

    Machine-wide: the peers ledger belongs to no project, so there is no
    project argument. Raises `ReceivedRequestsError` on a tenant-scoped host
    (the ledger has no tenant isolation), when the ledger is not cleanly
    readable (degraded, transient or unreadable: an unread row could be the
    request), and when the fold raises."""
    if config.tenant_scoped():
        raise ReceivedRequestsError(
            "the peers ledger has no tenant isolation: received_requests is "
            "refused on a tenant-scoped host (DAIMON_TENANT_SCOPED)")
    try:
        folded, got = load()
        problem = note(got)
    except Exception as exc:  # noqa: BLE001 - named, never an empty answer
        raise ReceivedRequestsError(_unfoldable(exc)) from None
    if problem:
        raise ReceivedRequestsError(problem)
    conflicted = {c.key for c in folded.conflicts}
    found = []
    for group in folded.groups:
        if group.key in conflicted or group.key[1] != person:
            continue
        openings = [r for r in group.reports
                    if r.event in _OPENINGS and r.state == VALID]
        if openings and group.addressee is not None:
            org, requester, request_id = group.key
            top = max(r.revision for r in openings)
            subjects = {r.closed.get("subject") for r in openings
                        if r.revision == top}
            withdrawn = any(r.event == "withdrawn" and r.state == VALID
                            for r in group.reports)
            found.append(PeerRequestRef(
                org, requester, group.addressee, request_id, top, withdrawn,
                subjects.pop() if len(subjects) == 1 else None))
    return tuple(sorted(found, key=lambda r: (r.org, r.request_id)))


# ---- the text of one opening (host API) ---------------------------------------

DECLARED = "declared"

_REFUSALS = {
    "tenant_scoped": "the peers ledger has no tenant isolation: refused on a "
                     "tenant-scoped host (DAIMON_TENANT_SCOPED)",
    "ledger_unreadable": "the peers ledger is not cleanly readable",
    "no_such_request": "no valid request by that key",
    "no_such_revision": "no valid opening of that revision",
    "forgotten": "the text of that opening was forgotten",
    "conflict": "the request has conflicting verdicts",
    "ambiguous": "that revision has more than one opening",
    "bad_act": "the act is not a declarable reference",
    "receipt_failed": "the read receipt could not be recorded",
}


class ReceivedTextError(ReceivedRequestsError):
    """`received_request_text` gave no text. `reason` is one closed code:
    tenant_scoped, ledger_unreadable, no_such_request, no_such_revision,
    forgotten, conflict, ambiguous, bad_act, receipt_failed. The message
    never carries what was read."""

    def __init__(self, reason: str):
        super().__init__(_REFUSALS[reason])
        self.reason = reason


class ReceivedText(NamedTuple):
    """The prose of one received opening. `fields` holds that opening's prose
    names only (title, ask, why, severity_reason when present), read-only,
    never empty. `body_sha256` is the digest of the stored body bytes, which
    names what was read; it is not recomputable from `fields`, so a host that
    passes the text on hashes its own serialization of it."""
    org: str
    requester: str
    request_id: str
    revision: int
    event: str
    fields: Mapping[str, str]
    body_sha256: str


def act_claim(act) -> str:
    """The claim level the receipt records for `act`: always `declared`
    today, the host's own word. Never "human" and never "proven".

    This is the one place a signed act will be checked. An act whose text
    begins with a `authority.VERIFIERS` kind and a colon is refused
    (`bad_act`) until a checker can run, so no declared reference can ever
    pass for a proof later. When a verifier can run, a signed act passed as
    this same `act` is checked here and the receipt row's `claim` becomes
    that proven level; rows written before stay `declared`."""
    if not peer_messages.is_token(act):
        raise ReceivedTextError("bad_act")
    if any(act.startswith(f"{kind}:") for kind in authority.VERIFIERS):
        raise ReceivedTextError("bad_act")
    return DECLARED


def _opening_of(folded: Folded, key: tuple, revision) -> Report:
    """The one valid opening of `revision` for `key`, or the refusal."""
    conflicted = {c.key for c in folded.conflicts}
    group = next((g for g in folded.groups if g.key == key), None)
    if group is None:
        raise ReceivedTextError("no_such_request")
    if key in conflicted:
        raise ReceivedTextError("conflict")
    here = [r for r in group.reports
            if r.event in _OPENINGS and r.revision == revision
            and type(revision) is int]
    valid = [r for r in here if r.state == VALID]
    if len(valid) > 1 or (not valid and any(
            r.state == INCONSISTENT for r in here)):
        raise ReceivedTextError("ambiguous")
    if not valid:
        raise ReceivedTextError("no_such_revision")
    (opening,) = valid
    if opening.outcome == "forgotten":
        raise ReceivedTextError("forgotten")
    if not opening.prose:
        raise ReceivedTextError("no_such_revision")
    return opening


def received_request_text(org: str, requester: str, request_id: str,
                          revision: int, *, act: str) -> ReceivedText:
    """The prose of one received opening, for a host that must show it to a
    person. The one programmatic exit of remote prose (R7), gated twice.

    `act` is the host's own reference to the act that authorises this read
    (a token of at most 128 characters of letters, digits and `._:-`). daimon
    verifies nothing about it: it is declared by the host, never labelled
    human or proven. It is recorded, with what was read, in a `read` receipt
    row of the peers ledger that is on disk BEFORE the text is returned; if
    that write fails, `receipt_failed` is raised and no text leaves. A refusal
    writes no receipt.

    Raises `ReceivedTextError` (a `ReceivedRequestsError`), never an empty
    result: see `ReceivedTextError` for the closed reasons. Machine-wide, like
    `received_requests`. Reported, not proven (R4): the text is what the
    requester's device said."""
    if config.tenant_scoped():
        raise ReceivedTextError("tenant_scoped")
    claim = act_claim(act)
    key = (org, requester, request_id)

    def decide(got) -> tuple:
        try:
            folded = fold(got.rows)
            problem = note(got)
        except Exception:  # noqa: BLE001 - named, never empty text
            raise ReceivedTextError("ledger_unreadable") from None
        if problem:
            raise ReceivedTextError("ledger_unreadable")
        opening = _opening_of(folded, key, revision)
        text = ReceivedText(org, requester, request_id, opening.revision,
                            opening.event, MappingProxyType(dict(opening.prose)),
                            str(opening.identity[1]))
        return ({"org": org, "requester": requester,
                 "request_id": request_id, "revision": opening.revision,
                 "body_sha256": text.body_sha256, "act": act,
                 "claim": claim}, text)

    try:
        return transport_ledger.record_read(decide)
    except transport_ledger.ReceiptNotWritten:
        raise ReceivedTextError("receipt_failed") from None


# ---- the display ------------------------------------------------------------

def _said(person: str | None, what: str) -> str:
    """The one way a remote party is named: who the device says it is, what it
    said, and that none of it is proven."""
    who = (f"a device reported as {person}'s" if person
           else "a device with no reported sender's")
    return f"{who} {what} {REPORTED}"


def _prose(label: str, text: str) -> list:
    """A prose field as indented lines, so a line break inside it can never
    start a line that reads as one of ours."""
    body = textwrap.indent(text, "      | ")
    return [f"    {label} (the text that device sent):", body]


def _report_lines(report: Report, *, human: bool, detail: bool) -> list:
    state = report.state + (f": {report.reason}" if report.reason else "")
    lines = [f"  - revision {report.revision} {report.event}: "
             + _said(report.sender_person, report.event.replace("_", " "))
             + f" [{state}]"]
    if report.pending_claim:
        lines.append(f"    {requests.WITHHELD_CLAIM_LINE}")
    if detail:
        lines.append(f"    envelope(s): {', '.join(report.envelopes)}; "
                     f"received {report.received_at}; sent to "
                     f"{report.recipient_person}; {report.content_type}; "
                     f"body {report.identity[1]}")
    if report.outcome == "forgotten":
        lines.append("    the text was forgotten here; only the closed "
                     "fields are kept")
    elif human and detail:
        for field in ("title", "ask", "why", "note", "evidence",
                      "severity_reason"):
            if field in report.prose:
                lines.extend(_prose(field.capitalize(), report.prose[field]))
        for field in sorted(set(report.prose) - set(peer_messages.PROSE_LIMITS)):
            lines.extend(_prose(field.capitalize(), report.prose[field]))
    return lines


def _title(group: Group) -> str:
    best = None
    for report in group.reports:
        if (report.event in _OPENINGS and report.state == VALID
                and report.prose.get("title")):
            best = report.prose["title"]
    return best or ""


def _held_lines(held: Held, *, detail: bool) -> list:
    if held.sender_person:
        who = _said(held.sender_person, "message")
    else:
        who = f"Sender: not proven (device {held.sender_kid})"
    tail = (f"reason {', '.join(held.reasons)}"
            + (f" (fields: {', '.join(held.fields)})" if held.fields else "")
            + f", held since {held.received_at}")
    lines = [f"- held: {held.content_type}, {who}: {tail}. It stays at the "
             "relay and is offered again when the admission epoch changes; "
             "the relay deletes it when it expires."]
    if detail:
        lines.append(f"    envelope {held.envelope_id}; sent to "
                     f"{held.recipient_person}; body {held.body_sha256}; "
                     "no text is kept")
        for name in sorted(held.closed):
            lines.append(f"    {name}: {held.closed[name]}")
    return lines


def _group_lines(group: Group, *, human: bool, detail: bool) -> list:
    org, requester, request_id = group.key
    to = group.addressee or "an addressee that has not arrived"
    where = f" (org {org})" if detail else ""
    lines = [f"request {org}/{requester}/{request_id}{where}: "
             + _said(requester, f"request to {to}")]
    if human and (title := _title(group)):
        lines.extend(_prose("Title", title))
    for report in group.reports:
        lines.extend(_report_lines(report, human=human, detail=detail))
    return lines


def _tail(folded: Folded) -> list:
    lines = []
    for conflict in folded.conflicts:
        lines.append(f"{conflict.person} reported {len(conflict.reports)} "
                     f"different answers for revision {conflict.revision} "
                     f"{REPORTED}")
        lines.extend(f"    - {r.event}, envelope(s) {', '.join(r.envelopes)}"
                     for r in conflict.reports)
    for inc in folded.inconsistencies:
        lines.append(f"{inc.sender_person} reported {len(inc.reports)} "
                     f"different bodies under one event id {REPORTED}; "
                     "neither counts")
    if folded.markers:
        s = "" if folded.markers == 1 else "s"
        lines.append(f"{folded.markers} unreadable line{s} reduced to a "
                     "marker" + invite.invite(
                         "daimon ledger repair peers-inbound", ": {}"))
    if folded.unplaced:
        noun = "message" if folded.unplaced == 1 else "messages"
        lines.append(f"{folded.unplaced} {noun} could not be placed "
                     "(its body names no request)")
    return lines


def list_lines(folded: Folded, *, human: bool) -> list:
    """Every group, hold, conflict and inconsistency, the titles only when a
    human is reading."""
    if not (folded.groups or folded.held or folded.markers
            or folded.unplaced):
        return ["no messages from other people have been taken or held"]
    lines = [f"Messages from other people {REPORTED}:"]
    for group in folded.groups:
        lines.extend(_group_lines(group, human=human, detail=False))
    for held in folded.held:
        lines.extend(_held_lines(held, detail=False))
    lines.extend(_tail(folded))
    if not human:
        lines.append(HUMAN_ONLY)
    return lines


class AmbiguousReference(LookupError):
    """A short `requester/request_id` that names a request in more than one
    org. The message names the orgs and the exact form of each."""


def show_lines(folded: Folded, ref: str, *, human: bool) -> list:
    """One message in full: `ref` is an envelope id, `org/requester/request_id`
    (exact), or `requester/request_id` when only one org holds it. Raises
    `AmbiguousReference` (a LookupError) when the short form matches several
    orgs and LookupError when nothing matches. Off the human channel it is
    metadata only."""
    short = [g for g in folded.groups if ref == f"{g.key[1]}/{g.key[2]}"]
    if len({g.key[0] for g in short}) > 1:
        orgs = sorted(g.key[0] for g in short)
        raise AmbiguousReference(
            f"{ref!r} is held in {len(orgs)} orgs ({', '.join(orgs)}); use "
            + " or ".join(f"{o}/{ref}" for o in orgs))
    lines: list = []
    for group in folded.groups:
        org, requester, request_id = group.key
        if ref in (f"{requester}/{request_id}",
                   f"{org}/{requester}/{request_id}"):
            lines.extend(_group_lines(group, human=human, detail=True))
            continue
        mine = [r for r in group.reports if ref in r.envelopes]
        if mine:
            org, requester, request_id = group.key
            lines.append(f"request {request_id}: "
                         + _said(requester, "request"))
            for report in mine:
                lines.extend(_report_lines(report, human=human, detail=True))
    for held in folded.held:
        if held.envelope_id == ref:
            lines.extend(_held_lines(held, detail=True))
    if not lines:
        raise LookupError(f"no message {ref!r}")
    if not human:
        lines.append(HUMAN_ONLY)
    return lines
