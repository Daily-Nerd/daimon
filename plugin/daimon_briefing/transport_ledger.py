"""The transport ledger: `checkpoints/.peers/inbound.jsonl` (D1, #1350).

A transport carries messages between people's machines and deletes its own
copy when this machine acknowledges one. `ingest` is the one place that
answers. It answers `ack` only after the row is on stable storage, and only
for a `peer_messages.Custody` decision; every other outcome is a classed
refusal and the envelope stays with the transport:

    retry   a state of this machine (busy, disabled, ledger_unreadable,
            io_error): keep the envelope and offer it again on the next poll
    hold    these bytes cannot be taken in custody by this daimon now: keep
            the envelope and offer it again when `ADMISSION_EPOCH` changes
    reject  these bytes can never be admitted: the client may drop them

Nothing here moves request state and nothing here writes a bucket: the file
belongs to the machine, because a message is addressed to a person and a
bucket is a project. This module is its only owner. `ingest`, `forget_step`
and `repair` are its three entry points, and all three take the `.peers/` lock
and refuse when they cannot (a rewrite that raced an append would lose the
row an acknowledgement was just sent for).

Three rows are ever written. A read receipt (`read`, `record_read`) names who
was shown which stored body and under which act the host declared; it holds no
prose. A custody row (`received`) holds the body whole,
base64, or, for the outcome `forgotten`, only the closed fields. A hold row
(`held`) holds no bytes and no prose: that the message was offered, by whom,
and why it was not taken. A line that cannot be parsed is never kept as text:
the forget step and the repair reduce it to a `{kind, line_sha256, length}`
marker, so nothing a forget names can hide in it. By the write order such a
line was never acknowledged, so the transport still holds that envelope.
"""
from __future__ import annotations

import base64
import binascii
import errno
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Mapping, NamedTuple

from . import (clock, config, jsonl, ledger_repair, normalize, peer_messages,
               store, surfaces, storage)
from .jsonl import Health
from .peer_messages import Custody, Hold, Reject
from .surfaces import WritePosture, Writer

LEDGER = "peers-inbound"

FORGET_INCOMPLETE_HINT = ("run: daimon status to see which project, then in it: "
                          "daimon ledger repair events")

RETRY, HOLD, REJECT = "retry", "hold", "reject"
ACK, REFUSED = "ack", "refused"


@dataclass(frozen=True)
class Result:
    """What `ingest` answers, one per call. `to_dict` is the shape a client
    carries: `status` is `ack` (with `outcome`: bytes, forgotten or
    duplicate) or `refused` (with `class` and `reason`, and `hint` when the
    remedy is a command)."""
    envelope_id: str
    status: str
    admission_epoch: str
    outcome: str = ""
    refusal_class: str = ""
    reason: str = ""
    hint: str = ""

    def to_dict(self) -> dict:
        out: dict = {"envelope_id": self.envelope_id, "status": self.status}
        if self.status == ACK:
            out["outcome"] = self.outcome
        else:
            out["class"] = self.refusal_class
            out["reason"] = self.reason
            if self.hint:
                out["hint"] = self.hint
        out["admission_epoch"] = self.admission_epoch
        return out


def ledger_path():
    """Where the ledger lives, from the registry row and the checkpoint dir."""
    return surfaces.machine_ledger_path(LEDGER, config.checkpoint_dir())


def read() -> jsonl.Read:
    """What the ledger is and the rows that could be read, for a reader (the
    report fold, the brief, status). Judged per line like every ledger, so a
    degraded or unreadable file still yields its good rows and says what it
    is; an absent file is `ABSENT` with no rows."""
    return jsonl.read(ledger_path())


def _received_at() -> str:
    moment = datetime.fromtimestamp(clock.now_ns() / 1e9, tz=timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _plain(value):
    """A decision's row as plain JSON values (the closed fields arrive as a
    read-only mapping of scalars)."""
    if isinstance(value, Mapping):
        return {k: _plain(v) for k, v in value.items()}
    return value


def ingest(*, envelope_id, org, sender_kid, sender_person, recipient_kid,
           recipient_person, content_type, body) -> Result:
    """Take one message in custody, or say why not. A refusal is an answer; the
    one thing that raises is a signed act on a registry that fails its pin
    (RuntimeError from `peer_messages.max_act_bytes`): that is a defect of
    this install, not of the message, so there is no refusal class for it and
    the verb exits 2 with no custody.

    The identities are the transport's: `org`, the sender's and recipient's
    key ids and persons, as it reports them (reported, not proven). A signed
    act's sender person is not stored at all: only its signature can prove
    who sent it, and nothing here verifies one."""
    epoch = peer_messages.admission_epoch()
    name = envelope_id if isinstance(envelope_id, str) else ""

    def refuse(refusal_class: str, reason: str, hint: str = "") -> Result:
        return Result(name, REFUSED, epoch, refusal_class=refusal_class,
                      reason=reason, hint=hint)

    if not (peer_messages.is_token(envelope_id)
            and peer_messages.is_token(org)
            and peer_messages.is_token(sender_kid)
            and (sender_person is None or peer_messages.is_token(sender_person))
            and peer_messages.is_token(recipient_kid)
            and peer_messages.is_token(recipient_person)):
        return refuse(REJECT, "malformed_input")
    if config.is_disabled():
        return refuse(RETRY, "disabled")
    path = ledger_path()
    common = {"envelope_id": envelope_id, "org": org, "sender_kid": sender_kid,
              "recipient_kid": recipient_kid,
              "recipient_person": recipient_person}
    if sender_person is not None and content_type != peer_messages.SIGNED_ACT:
        common["sender_person"] = sender_person
    try:
        jsonl.ensure_dir_durable(path.parent)
        with jsonl.dir_lock(path.parent) as held:
            if not held:
                return refuse(RETRY, "busy")
            return _land(path, common, content_type, body, refuse)
    except OSError:
        # A failed sync or write: the row may be torn or not durable, and an
        # ack must follow a durable row, so this is never one.
        return refuse(RETRY, "io_error")


def _land(path, common: dict, content_type, body, refuse) -> Result:
    """The part of `ingest` that runs under the lock: the forgotten set is
    read here, so a forget that waits on this lock rewrites the row this call
    writes and no tombstone can land between the decision and the append."""
    envelope_id = common["envelope_id"]
    if store.forgotten_incomplete():
        # An acknowledgement deletes the transport's copy. While some events
        # ledger cannot be read the local person's forget set may be missing a
        # tombstone, so a value they forgot could be taken in custody as
        # bytes. Retry keeps the envelope at the client until it can be known.
        return refuse(RETRY, "forget_set_incomplete", FORGET_INCOMPLETE_HINT)
    decision = peer_messages.admit(
        content_type, body, store.all_forgotten_content_keys(),
        reported=peer_messages.Reported(
            common["org"], common.get("sender_person"),
            common["recipient_person"]))
    if isinstance(decision, Reject):
        return refuse(REJECT, decision.reason, decision.detail)
    judged = jsonl.posture(path, LEDGER, Writer.INGEST)
    if judged.write is WritePosture.REFUSE:
        return refuse(RETRY, "ledger_unreadable", judged.refusal().hint)
    rows = jsonl.read(path).rows
    epoch = decision.epoch
    if isinstance(decision, Custody):
        digest = str(decision.row["body_sha256"])
        if _custody_held(rows, envelope_id, digest):
            return Result(envelope_id, ACK, epoch, outcome="duplicate")
        row = {"event": "received", **common, "received_at": _received_at(),
               **_plain(decision.row)}
    else:
        assert isinstance(decision, Hold)
        digest = decision.body_sha256
        if _custody_held(rows, envelope_id, digest):
            return Result(envelope_id, ACK, epoch, outcome="duplicate")
        if _hold_recorded(rows, envelope_id, digest, decision):
            return refuse(HOLD, decision.reason)
        row = {"event": "held", **common, "content_type": content_type,
               "received_at": _received_at(), "body_sha256": digest,
               "reason": decision.reason, "admission_epoch": epoch}
        if decision.closed_fields:
            row["closed"] = _plain(decision.closed_fields)
        if decision.fields:
            row["fields"] = list(decision.fields)
    jsonl.append(path, row, posture=judged, lock=False,
                 durable=surfaces.ledger(LEDGER).durable)
    if isinstance(decision, Custody):
        return Result(envelope_id, ACK, epoch, outcome=decision.outcome)
    return refuse(HOLD, decision.reason)


class ReceiptNotWritten(RuntimeError):
    """A read receipt could not be made durable: nothing was recorded."""


def record_read(decide: Callable[[jsonl.Read], tuple]):
    """Run `decide` on the ledger as read under the `.peers/` lock and append
    the receipt row it returns, durably, before answering.

    `decide(got)` returns `(row, result)` or raises to refuse. It sees the
    ledger as it is under the lock, so a forget that waits on the lock cannot
    land between the decision and the receipt. The receipt is written before
    `result` is handed back; a lock that cannot be taken, a ledger the INGEST
    writer must not append to, or a failed write raises `ReceiptNotWritten`
    and `result` is dropped (fail closed). Nothing is written on a refusal."""
    path = ledger_path()
    try:
        jsonl.ensure_dir_durable(path.parent)
        with jsonl.dir_lock(path.parent) as held:
            if not held:
                raise ReceiptNotWritten("busy")
            row, result = decide(jsonl.read(path))
            # INGEST by intent: the same posture as ingest, which refuses an
            # unproven peers ledger, applies to a receipt appended to it.
            judged = jsonl.posture(path, LEDGER, Writer.INGEST)
            if judged.write is WritePosture.REFUSE:
                raise ReceiptNotWritten("ledger_unreadable")
            jsonl.append(path, {"event": "read", **row,
                                "ts": _received_at()}, posture=judged,
                         lock=False, durable=surfaces.ledger(LEDGER).durable)
            return result
    except OSError:
        raise ReceiptNotWritten("io_error") from None


def _custody_held(rows, envelope_id: str, digest: str) -> bool:
    return any(r.get("event") == "received"
               and r.get("envelope_id") == envelope_id
               and r.get("body_sha256") == digest for r in rows)


def _hold_recorded(rows, envelope_id: str, digest: str, hold: Hold) -> bool:
    return any(r.get("event") == "held"
               and r.get("envelope_id") == envelope_id
               and r.get("body_sha256") == digest
               and r.get("reason") == hold.reason
               and r.get("admission_epoch") == hold.epoch for r in rows)


# ---- forget and repair: one rewrite, two predicates ------------------------

class _Scrub(NamedTuple):
    """The ledger text after a scrub: `forgotten` the envelope ids of the
    custody rows whose prose the predicate matched, `torn` and `garbage` the
    lines reduced to markers."""
    text: str
    forgotten: tuple
    torn: int
    garbage: int


def _body_of(row: dict) -> bytes:
    try:
        return base64.b64decode(str(row.get("body_b64", "")), validate=True)
    except (binascii.Error, ValueError):
        return b""


def _holds(row: dict, forgets: Callable[[str], bool]) -> bool:
    """Whether a custody row still carries, in its prose, a value `forgets`
    matches: the one judge for the scrub and for the reach check after it."""
    if row.get("event") != "received" or row.get("outcome") != "bytes":
        return False
    _closed, prose = peer_messages.split(str(row.get("content_type", "")),
                                         _body_of(row))
    return any(forgets(text) for text in prose.values())


def row_content_keys(row: dict) -> set:
    """Every content key a custody row's prose holds: what the residual-value
    audit intersects with the forget set, the same prose leaves the forget
    step matches. A forgotten or held row holds no prose and so no key."""
    if row.get("event") != "received" or row.get("outcome") != "bytes":
        return set()
    _closed, prose = peer_messages.split(str(row.get("content_type", "")),
                                         _body_of(row))
    return {key for text in prose.values()
            for key in normalize.content_keys(text)}


def _forgotten_row(row: dict) -> dict:
    closed, _prose = peer_messages.split(str(row.get("content_type", "")),
                                         _body_of(row))
    return {**{k: v for k, v in row.items() if k != "body_b64"},
            "outcome": "forgotten", "closed": closed}


def _marker(kind: str, line: str) -> str:
    raw = line.encode("utf-8", errors="surrogateescape")
    return json.dumps({"event": "unparseable", "kind": kind,
                       "line_sha256": hashlib.sha256(raw).hexdigest(),
                       "length": len(raw)})


def _scrub(text: str, forgets: Callable[[str], bool]) -> _Scrub:
    out: list[str] = []
    forgotten: list[str] = []
    torn = garbage = 0
    for line in jsonl.split_rows(text):
        kind, row = jsonl.classify_line(line)
        if kind == jsonl.ROW:
            assert isinstance(row, dict)
            if _holds(row, forgets):
                forgotten.append(str(row.get("envelope_id", "")))
                line = json.dumps(_forgotten_row(row), ensure_ascii=False)
        else:
            torn += kind == jsonl.TORN
            garbage += kind == jsonl.GARBAGE
            line = _marker(kind, line)
        out.append(line + "\n")
    return _Scrub("".join(out), tuple(forgotten), torn, garbage)


class _Applied(NamedTuple):
    """What a locked scrub found. `problem` is "", or why nothing was written:
    busy, absent, transient, unreadable, io. `read` is what the ledger was
    judged before the scrub."""
    problem: str
    read: jsonl.Read | None = None
    scrub: _Scrub | None = None
    changed: bool = False
    error: OSError | None = None
    rejoined: int = 0


def _apply(forgets: Callable[[str], bool], *, dry_run: bool = False
           ) -> _Applied:
    path = ledger_path()
    seen = storage.presence(path)
    if seen is storage.Presence.ABSENT:
        return _Applied("absent")
    if seen is storage.Presence.UNREADABLE:
        return _Applied("unreadable", jsonl.read(path))
    with jsonl.dir_lock(path.parent) as held:
        if not held:
            return _Applied("busy")
        got = jsonl.read(path)
        if got.health is Health.ABSENT:
            return _Applied("absent", got)
        if got.health is Health.TRANSIENT:
            return _Applied("transient", got)
        if got.health is Health.UNREADABLE and got.detail != "garbage":
            return _Applied("unreadable", got)
        text = path.read_text(encoding="utf-8", errors="surrogateescape")
        scrub = _scrub(text, forgets)
        changed = scrub.text != text
        rejoined = jsonl.partition(text).split
        if changed and not dry_run:
            try:
                jsonl.replace(path, scrub.text, lock=False,
                              durable=surfaces.ledger(LEDGER).durable)
            except OSError as exc:
                return _Applied("io", got, scrub, changed, exc, rejoined)
        return _Applied("", got, scrub, changed, None, rejoined)


def forget_step(content_key: str, *, project_dir=None) -> jsonl.Reached:
    """The forget registry's step for this ledger (machine scope): every
    custody row whose prose holds the forgotten value becomes a `forgotten`
    row, and every unparseable line becomes a marker. Matches the same prose
    leaves admission matches (`peer_messages.split`). Reaches the ledger or
    says it did not: a lock it could not take is `busy`, never skipped."""
    def forgets(text: str) -> bool:
        return content_key in normalize.content_keys(text)

    applied = _apply(forgets)
    if applied.problem == "absent":
        return jsonl.Reached((), state=Health.ABSENT)
    if applied.problem == "busy":
        return jsonl.Reached((), reached=False, state=Health.TRANSIENT,
                             detail="busy")
    if applied.problem in ("transient", "unreadable"):
        assert applied.read is not None
        return jsonl.Reached((), reached=False, state=applied.read.health,
                             detail=applied.read.detail,
                             unscannable=applied.read.cannot_scan)
    if applied.error is not None:
        return jsonl.raised(applied.error)
    assert applied.scrub is not None
    return jsonl.judge_reach(ledger_path(), applied.scrub.forgotten,
                             lambda row: _holds(row, forgets))


def repair(*, dry_run: bool = False) -> "ledger_repair.Report":
    """`daimon ledger repair peers-inbound`: reduce unparseable lines to
    markers (no text sidecar: nothing acknowledged is in them) and apply what
    the local person forgot, under the lock or not at all. Idempotent."""
    forgotten = store.all_forgotten_content_keys()
    applied = _apply(lambda text: normalize.is_forgotten(text, forgotten),
                     dry_run=dry_run)
    if applied.problem == "absent":
        return ledger_repair.Report(LEDGER, dry_run=dry_run)
    if applied.problem == "busy":
        return ledger_repair.Report(LEDGER, "error", dry_run=dry_run, error=(
            "busy: another process holds the peers ledger lock; "
            "not touched, try again"))
    if applied.problem == "transient":
        assert applied.read is not None
        return ledger_repair.Report(LEDGER, "error", dry_run=dry_run, error=(
            f"transient ({applied.read.detail}); not touched, try again"))
    if applied.problem == "unreadable":
        assert applied.read is not None
        return ledger_repair.Report(LEDGER, "error", dry_run=dry_run, error=(
            f"unreadable ({applied.read.detail})"))
    if applied.error is not None:
        name = errno.errorcode.get(applied.error.errno or 0, "OSError")
        return ledger_repair.Report(LEDGER, "error", dry_run=dry_run, error=(
            f"{name} while writing; the ledger is as it was"))
    scrub = applied.scrub
    assert scrub is not None
    return ledger_repair.Report(
        LEDGER, "repaired" if applied.changed else "nothing",
        applied.rejoined, scrub.torn, scrub.garbage, "", 0, 0,
        len(forgotten), len(scrub.forgotten), dry_run=dry_run)
