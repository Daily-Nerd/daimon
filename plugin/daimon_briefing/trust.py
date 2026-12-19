"""Project-scoped human quarantine ledger (#1109 Slice 1).

Every existing signal daimon has about a bad checkpoint item RANKS it down —
stale, superseded, contradicted — and none of them withholds it (`schema.py`'s
own admission-state doctrine). That is the right default for a machine
signal: an old or contradicted decision is still evidence a reader may need.
It is the wrong answer for an item a human has looked at and judged unsafe to
act on, such as a planted instruction or a fabricated decision.

This module is the discrete, human-only, LATCHED exception: a value a human
has quarantined stays quarantined until a human releases it, no matter what
machine signal fires. The briefing, recall (so suggest and the MCP recall
tools too) and the cli quarantine reads read the active quarantines through
`active_value_keys` below (#1109 PR 2).

Identity is VALUE-keyed, not id-keyed, and this is the module's central
design fact (design doc §2): an item id a quarantine names can be bypassed
the moment the same text re-enters the checkpoint under a different id —
straight carry keeps the id, but a re-extraction below carry's identity-
inheritance bar mints a brand-new one for the same or lightly-reworded text.
`forget` solved exactly this problem already, for a harder version of it
(permanent deletion): `store.forgotten_content_keys` keys on
`normalize.content_key(text)`, never on an item id, so a forgotten value is
unreachable no matter what id a later re-extraction mints. `value_key`
below reuses that identical algorithm; `item_id` rides on the row only as an
accelerator/audit trail and is never the gate.

Authority follows `refutations.py`'s doctrine unchanged: it is a property of
the OBSERVED write channel, never a caller's claim about itself. An agent
may PROPOSE a quarantine (candidate, inert); only a human channel may
CONFIRM, DISMISS, or RELEASE one — enforced here, in the library write
function, not only at the CLI boundary, mirroring `refutations.ratify`'s own
channel-authority gate.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

from . import (channels, clock, config, identity, jsonl, normalize, policy,
               redact, schema, storage, store, surfaces, verdicts)
from .authority import channels as known_channels
from .authority import of_channel, of_row
from .authority import table as authority_table
from .surfaces import Writer

VERSION = 1
EVENTS = frozenset({"quarantined", "confirmed", "dismissed", "released"})
STATES = frozenset({"candidate", "active", "dismissed", "released"})
# The human transitions, by the row that records them: the states each may be
# given in. The fold and the verbs' checks both read this one table.
HUMAN_TRANSITIONS = {
    "confirmed": frozenset({"candidate"}),
    "dismissed": frozenset({"candidate"}),
    "released": frozenset({"active"}),
}

# Only the shared four channels: an agent proposes, a human decides. No
# `mechanical` tier (there is no automatic quarantine signal, by design —
# the whole point is that only a human verdict withholds) and no importer
# channels (`serializer`/`lab-import` belong to `relations.py` alone).
#
# #1301: the table lives in `authority.py`; these two names stay bound to it
# for importers that pin them, and nothing in the package reads a tier
# through them.
CHANNEL_AUTHORITY = authority_table("trust")
CHANNELS = known_channels("trust")
CHANNEL_LABEL = channels.CHANNEL_LABEL

# The recall-index "kind" vocabulary (`schema.ItemField.kind`), reused rather
# than restated: a quarantine's `(kind, scope_slug)` scoping exists so a
# belief and a decision that happen to read the same text after
# canonicalization do not collide (design §2).
KINDS = frozenset(field.kind for field in schema.ITEM_FIELDS)

_EVENT_RANK = {
    # A same-order tie fails toward the human verdict applying last, the
    # same posture `amendments.py` holds.
    "quarantined": 0,
    "confirmed": 1,
    "dismissed": 2,
    "released": 2,
}
_TRUST_ID_RE = re.compile(r"tr-[0-9a-f]{12}")
# Everything policy.stamp_item_ids can mint: prefix letter per list key,
# width ladder 12/16/24/40 plus the legacy 6-hex era, and the `-{n}`
# identical-text twin counter (mirrors relations.py/amendments.py).
_ITEM_ID_RE = re.compile(r"[orsuc]-[0-9a-f]{6,40}(?:-\d+)?")
# #928-style typed evidence sources, mirroring refutations._evidence's own
# vocabulary — a quarantine is a serious human verdict and deserves the same
# "cited, not verified" evidence discipline a ruling does.
_EVIDENCE_KINDS = frozenset({
    "message", "transcript", "artifact", "issue", "measurement", "url",
    "receipt",
})
_SPACE_RE = re.compile(r"\s+")
_MAX_TEXT = 2000
_MAX_EVIDENCE = 24
# A short, generic value ("done", "yes") canonicalizes identically across
# many unrelated items; refusing to quarantine anything under this floor is
# not present in `forget` (which suppresses passively) but is worth adding
# here, since a quarantine is a WRITE a human deliberately chose (design §2).
_MIN_VALUE_TEXT = 20

# Every field of a ledger row that can hold plaintext (#645 discipline, same
# shape as refutations.py/amendments.py) is the `prose` column of this
# ledger's registry row: one list, two consumers: the deleter below
# (`redact_content_key`) and the privacy auditor. `value_key` is deliberately
# absent: it is a hash, never the text itself.
_LEDGER = "trust.jsonl"


class TrustError(ValueError):
    """A requested ledger transition is invalid or cannot be persisted."""


class TrustClosed(verdicts.VerdictClosed, TrustError):
    """A verdict found the quarantine in a state that does not take it.
    Nothing was written. Carries `record_id` and `current_state`."""


class TrustMoved(verdicts.VerdictMoved, TrustError):
    """A verdict pinned to `expected_version` found the quarantine at another
    version. Nothing was written. Carries `record_id`, `expected_version`,
    `current_version` and `current_state`."""


row_effect = verdicts.row_effect


class TrustTooLong(TrustError):
    """The over-cap branch of `_text`, and ONLY that branch — a required-but-
    empty field stays a plain `TrustError` (mirrors refutations.py's
    `RefutationTooLong`)."""

    def __init__(self, message: str, *, field: str, limit: int):
        super().__init__(message)
        self.field = field
        self.limit = limit


def _path(project_dir=None):
    # #948: resolve BEFORE slugging, the same way every other ledger here
    # does — without this a host calling in with "<repo>/plugin" writes a
    # bucket the CLI's read of the same path never looks at.
    return store.ledger_file(project_dir, "trust.jsonl")


def _text(name: str, value, *, required: bool = True) -> str:
    out = _SPACE_RE.sub(" ", str(value or "")).strip()
    if required and not out:
        raise TrustError(f"{name} is required")
    if len(out) > _MAX_TEXT:
        raise TrustTooLong(
            f"{name} is too long ({len(out)} > {_MAX_TEXT} characters)",
            field=name, limit=_MAX_TEXT)
    return out


def _evidence(values) -> list[str]:
    out = []
    seen = set()
    for raw in values or []:
        value = _text("evidence", raw)
        kind, separator, payload = value.partition(":")
        if (not separator or kind.casefold() not in _EVIDENCE_KINDS
                or not payload.strip()):
            raise TrustError(
                f"invalid evidence source {value!r}; use a typed source such "
                "as message:<id>, transcript:<session>, artifact:<path>, "
                "issue:<number>, measurement:<receipt>, receipt:<id>, or "
                "url:<source>")
        if value not in seen:
            seen.add(value)
            out.append(value)
    if not out:
        raise TrustError(
            "at least one --evidence source is required; name the "
            "measurement, artifact, issue, or transcript span behind the "
            "quarantine")
    if len(out) > _MAX_EVIDENCE:
        raise TrustError(
            f"too many evidence sources ({len(out)} > {_MAX_EVIDENCE})")
    return out


def value_key(text) -> str:
    """The canonical identity a quarantine targets.

    The SAME `normalize.content_key` algorithm `store.forgotten_content_keys`
    uses for forget's tombstones, so a carried or re-extracted copy of the
    same value stays quarantined regardless of which item id currently holds
    it (design §2) — reusing a proven mechanism rather than inventing one.
    Redacted and whitespace-normalized first, so a secret-shaped literal
    inside the quoted value does not itself become the persisted identity,
    and so trivial formatting differences do not mint two ids for one value.
    """
    clean, _ = redact.redact_text(str(text or ""))
    stripped = _SPACE_RE.sub(" ", clean).strip()
    if len(stripped) < _MIN_VALUE_TEXT:
        raise TrustError(
            f"quarantine text is too short ({len(stripped)} < "
            f"{_MIN_VALUE_TEXT} characters); a short, generic value risks "
            "quarantining unrelated items that canonicalize the same")
    return normalize.content_key(stripped)


def make_id(kind: str, scope_slug: str, key: str) -> str:
    """Stable id from `(kind, scope_slug, value_key)` — scoped (design §2)
    so two textually-identical items in different kinds, or different
    projects, never collide."""
    raw = f"{kind}\0{scope_slug}\0{key}"
    return "tr-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def _stamp(event: str, quarantine_id: str, channel: str,
           *, now_ns: int | None = None, event_id: str | None = None) -> dict:
    if event not in EVENTS:
        raise TrustError(f"unknown trust event: {event}")
    if not _TRUST_ID_RE.fullmatch(str(quarantine_id or "")):
        raise TrustError(f"invalid quarantine id: {quarantine_id!r}")
    if channel not in CHANNELS:
        raise TrustError(
            f"channel must be one of: {', '.join(sorted(CHANNELS))}")
    # Derived, never accepted: no way to name one channel and claim
    # another's authority.
    authority = of_channel("trust", channel)
    order, event_id = clock.stamp_identity(now_ns, event_id)
    ts = datetime.fromtimestamp(order / 1_000_000_000, timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    return {
        "version": VERSION,
        "ts": ts,
        "order": order,
        "event_id": event_id,
        "event": event,
        "quarantine_id": quarantine_id,
        "channel": channel,
        "authority": authority,
        "author": config.author(),
    }


def append(row: dict, project_dir=None, *, writer: Writer,
           precondition=None) -> storage.Outcome:
    """Append one admitted lifecycle row. Never mutates another ledger. A
    `precondition(project_dir)` runs under the ledger lock right before the
    write; an exception it raises refuses the row and propagates."""
    if config.is_disabled():
        return storage.DISABLED
    project_dir = identity.claim(project_dir) or project_dir
    path = _path(project_dir)
    if path is None:
        return storage.UNKNOWN_PROJECT
    admitted = policy.admit_row(row, redact_fields=("reason", "author"))
    try:
        store.ensure_bucket(project_dir)  # #1337: dir + root
        gate = ((lambda: precondition(project_dir))
                if precondition is not None else None)
        return storage.landed(jsonl.append_as(
            path, admitted, writer, precondition=gate))
    except jsonl.Refused:
        raise  # only when the run surfaces refusals (jsonl.append_as)
    except OSError as exc:
        return storage.failed(exc, path)


def events(project_dir=None, *, read=None) -> list[dict]:
    """Read valid ledger rows best-effort; malformed lines never sink reads.
    `read` is a `jsonl.read` of this ledger the caller already holds, so a
    caller that judges the file's health reads it once."""
    path = _path(project_dir)
    if path is None:
        return []
    rows = []
    for index, row in enumerate(
            (read if read is not None else jsonl.read(path)).rows):
        if (not isinstance(row, dict)
                or row.get("event") not in EVENTS
                or not _TRUST_ID_RE.fullmatch(
                    str(row.get("quarantine_id") or ""))):
            continue
        # A hand-edited scalar `evidence` would raise inside the fold; a
        # malformed list field is a malformed ROW, dropped here like a bad
        # `event` or id (mirrors refutations.py's #970 fix).
        if row.get("evidence") is not None and not isinstance(
                row.get("evidence"), list):
            continue
        copy = dict(row)
        # `_line` is the row's index among the rows `jsonl.read` returned
        # (torn and garbage lines do not count); it is only a read-order
        # tie-break, so its absolute value is not part of any contract.
        copy["_line"] = index
        rows.append(copy)
    return rows


def _integer(row, key, default=0):
    try:
        return int(row.get(key) or default)
    except (TypeError, ValueError):
        return default


def _row_order(row: dict) -> int:
    """The row's nanosecond `order`; a row written before the stamp existed
    (or with an unreadable one) counts as 0. `ts` is this value rendered at
    second resolution, so recency is compared on this, never on `ts`."""
    return _integer(row, "order")


def recency(record: dict) -> tuple[int, str]:
    """The sort key for readers that order folded quarantines by when they
    last changed: the nanosecond stamp of the last row folded in, the id only
    to break an exact tie. `updated_at` is the same moment cut to seconds."""
    return (int(record.get("updated_order") or 0), record["quarantine_id"])


def _fold_key(row: dict) -> tuple:
    """The order the fold applies rows in: ledger order, then event rank,
    then event id, then line."""
    return (
        _integer(row, "order"),
        _EVENT_RANK.get(str(row.get("event") or ""), 99),
        str(row.get("event_id") or ""),
        _integer(row, "_line"),
    )


def fold(rows: list[dict]) -> dict[str, dict]:
    """Fold lifecycle events into current records, deterministic under
    reorder."""
    ordered = sorted(rows, key=_fold_key)
    out: dict[str, dict] = {}
    for row in ordered:
        tid = row["quarantine_id"]
        event = row["event"]
        current = out.get(tid)
        if event == "quarantined":
            # Read-boundary vocabulary check — a hand-edited `kind` must not
            # ride into the fold.
            if str(row.get("kind") or "") not in KINDS:
                continue
            # A dismissed or released record may be reopened by a fresh
            # proposal (same doctrine amendments.py holds for `rejected`):
            # neither verdict is a permanent lock on the (kind, scope_slug,
            # value) identity. Any other state is a duplicate, first writer
            # wins.
            if (current is not None
                    and current["state"] not in ("dismissed", "released")):
                continue
            human = (of_row("trust", row)
                     == "human")
            # A human reopening a dismissed or released record as active is
            # a verdict on the version its author read (see `verdicts`):
            # pinned to a version the record has moved past, it is kept and
            # ignored, and moves the record only as an ignored verdict does.
            counted = False
            if (current is not None and human
                    and row.get("ratified") is True):
                if not verdicts.settle(current, row, allowed=True):
                    continue  # ignored: nothing on the record moves
                counted = True  # settle already counted the landed reopen
            state = "active" if (row.get("ratified") is True and human) \
                else "candidate"
            out[tid] = {
                "quarantine_id": tid,
                "state": state,
                "value_key": str(row.get("value_key") or ""),
                "item_id": str(row.get("item_id") or ""),
                "kind": str(row.get("kind") or ""),
                "scope_slug": str(row.get("scope_slug") or ""),
                "reason": str(row.get("reason") or ""),
                "evidence": list(row.get("evidence") or []),
                "proposed_by": of_row("trust", row),
                "proposed_channel": row.get("channel"),
                "proposed_author": row.get("author"),
                "activation": (CHANNEL_LABEL.get(str(row.get("channel") or ""))
                              if state == "active" else None),
                "activation_channel": (row.get("channel")
                                       if state == "active" else None),
                "activation_author": (row.get("author")
                                      if state == "active" else None),
                "activated_at": row.get("ts") if state == "active" else None,
                # Reopening a dismissed/released record keeps the original
                # creation stamp and extends its history, same as
                # amendments.py's reopened-rejected posture.
                "created_at": (current["created_at"] if current is not None
                               else row.get("ts")),
                "updated_at": row.get("ts"),
                "updated_order": _row_order(row),
                "history_count": (current["history_count"]
                                  + (0 if counted else 1)
                                  if current is not None else 1),
            }
            if current is not None and current.get("row_effects"):
                out[tid]["row_effects"] = current["row_effects"]
            continue
        if current is None:
            continue  # orphan lifecycle event: visible in raw audit, inert
        authority = of_row("trust", row)
        if authority != "human":
            current["history_count"] += 1
            current["updated_at"] = row.get("ts") or current["updated_at"]
            current["updated_order"] = _row_order(row)
            continue  # no agent channel moves state, whatever the event says
        # The fold, not the writer, decides which verdict counts (see
        # `verdicts`): a row that lost a race, or that another writer
        # appended directly, is kept and ignored, and touches nothing on the
        # record but its `row_effects` entry.
        if not verdicts.settle(
                current, row,
                allowed=current["state"] in HUMAN_TRANSITIONS[event]):
            continue
        current["updated_at"] = row.get("ts") or current["updated_at"]
        current["updated_order"] = _row_order(row)
        if event == "confirmed":
            current["state"] = "active"
            current["activation"] = CHANNEL_LABEL.get(
                str(row.get("channel") or ""))
            current["activation_channel"] = row.get("channel")
            current["activation_author"] = row.get("author")
            current["activated_at"] = row.get("ts")
        elif event == "dismissed":
            current["state"] = "dismissed"
        elif event == "released":
            current["state"] = "released"
    return out


def records(project_dir=None, *, read=None) -> dict[str, dict]:
    return fold(events(project_dir=project_dir, read=read))


def get(quarantine_id: str, project_dir=None) -> dict | None:
    return records(project_dir=project_dir).get(quarantine_id)


def active_value_keys(project_dir=None) -> set[tuple[str, str]]:
    """Every `(kind, value_key)` pair currently under an ACTIVE quarantine.

    Scoped by kind, not a bare set of value keys: a decision and a belief
    that happen to canonicalize identically are two distinct quarantines
    (design §2), and collapsing them into one flat key set here would let
    quarantining one silently withhold the other. The one read every
    withholding pass (briefing, recall, cli) shares."""
    return {(record["kind"], record["value_key"])
            for record in records(project_dir=project_dir).values()
            if record["state"] == "active" and record.get("value_key")}


def _require_writable(project_dir) -> None:
    """Judge the trust ledger before a verb reads its rows (D10.3): a ledger
    that cannot be read must not answer "unknown quarantine" or let the same
    value be proposed twice."""
    path = _path(project_dir)
    if path is not None:
        jsonl.require_writable(path, Writer.HUMAN, error=TrustError)


def propose(*, text, kind: str, reason, evidence, channel: str,
            item_id: str = "", project_dir=None,
            now_ns: int | None = None,
            expected_version: int | None = None) -> str:
    """Open a quarantine. Any channel may propose; a human channel lands it
    active immediately (mirrors `amendments.propose`'s direct-ratify
    posture, and `refutations`'s `ruled` immediate activation). Returns the
    quarantine id.

    `expected_version` (optional) is the `history_count` the caller read on a
    dismissed or released record it is reopening: `TrustMoved` when it has
    moved, checked under the ledger lock with nothing written on a refusal.
    Only a human reopening is a verdict, so a pin on a first-time quarantine
    (no record to hold to a version) or on an agent proposal is a
    `TrustError`."""
    pin = verdicts.pin(expected_version, TrustError)
    if kind not in KINDS:
        raise TrustError(f"kind must be one of: {', '.join(sorted(KINDS))}")
    if item_id and not _ITEM_ID_RE.fullmatch(str(item_id)):
        raise TrustError(f"invalid item id: {item_id!r}")
    _require_writable(project_dir)
    scope_slug = store.project_bucket(project_dir)
    if not scope_slug:
        raise TrustError(
            "project is unknown; a quarantine needs a resolvable project")
    key = value_key(text)
    reason = _text("reason", reason)
    evidence = _evidence(evidence)
    tid = make_id(kind, scope_slug, key)
    existing = get(tid, project_dir=project_dir)
    if existing is not None and existing["state"] not in (
            "dismissed", "released"):
        raise TrustError(
            f"{tid} already exists for this value and kind "
            f"({existing['state']}); `daimon trust confirm {tid}`, "
            f"`daimon trust dismiss {tid}`, or `daimon trust release {tid}`")
    human = of_channel("trust", channel) == "human"
    guard = None
    if pin is not None:
        if existing is None or not human:
            raise TrustError(
                "expected_version pins a human reopening of a dismissed or "
                "released quarantine; this call "
                + ("opens a new one, which has no version to hold to"
                   if existing is None else
                   "is an agent proposal, which is not a verdict")
                + ". Nothing written")
        guard = verdicts.guard(
            lambda claimed: get(
                tid, project_dir=claimed if claimed is not None
                else project_dir),
            record_id=tid, noun="quarantine", error=TrustError,
            expected_version=pin, verb="reopen",
            # Every change to a record bumps its version, so a pin that
            # holds means the record is still the dismissed or released one
            # the caller read: the state needs no second check.
            accepts=lambda current: True,
            closed_text=lambda current: "", closed=TrustClosed,
            moved=TrustMoved)
        guard()
    row = _stamp("quarantined", tid, channel, now_ns=now_ns)
    row.update({
        "value_key": key,
        "item_id": str(item_id or ""),
        "kind": kind,
        "scope_slug": scope_slug,
        "reason": reason,
        "evidence": evidence,
    })
    if human:
        row["ratified"] = True
        if pin is not None:
            row["expected_version"] = pin
    append(row, project_dir=project_dir, writer=Writer.HUMAN,
           precondition=guard).raise_for(
        TrustError, "quarantine")
    return tid


_VERB = {"confirmed": "confirm", "dismissed": "dismiss",
         "released": "release"}
_CLOSED_TEXT = {
    "confirmed": "only a candidate quarantine can be confirmed",
    "dismissed": ("only a candidate quarantine can be dismissed "
                  "\u2014 an active one is lifted with release"),
    "released": "only an active quarantine can be released",
}


def _verdict_guard(event: str, quarantine_id: str,
                   expected_version: int | None, project_dir):
    """The check a human verdict must pass (`verdicts.guard`), run by the
    verbs up front and by `append` under the ledger lock."""
    return verdicts.guard(
        lambda claimed: get(
            quarantine_id,
            project_dir=claimed if claimed is not None else project_dir),
        record_id=quarantine_id, noun="quarantine", error=TrustError,
        expected_version=expected_version, verb=_VERB[event],
        accepts=lambda current: current["state"] in HUMAN_TRANSITIONS[event],
        closed_text=lambda current: (
            f"{quarantine_id} is {current['state']}; {_CLOSED_TEXT[event]}"),
        closed=TrustClosed, moved=TrustMoved)


def _human_transition(event: str, quarantine_id: str, channel: str,
                      project_dir, now_ns: int | None,
                      expected_version: int | None = None) -> None:
    """Every state-moving verb funnels through here, so the human-channel
    gate lives in exactly one place — mirrors `relations._human_transition`
    and `refutations.ratify`'s own fold-level check."""
    if of_channel("trust", channel) != "human":
        raise TrustError(
            f"{event} requires a human channel; this call arrived through "
            f"{channel!r}")
    pin = verdicts.pin(expected_version, TrustError)
    _require_writable(project_dir)
    guard = _verdict_guard(event, quarantine_id, pin, project_dir)
    guard()
    row = _stamp(event, quarantine_id, channel, now_ns=now_ns)
    if pin is not None:
        row["expected_version"] = pin
    append(row, project_dir=project_dir, writer=Writer.HUMAN,
           precondition=guard).raise_for(TrustError, event)


def confirm(quarantine_id: str, *, channel: str, project_dir=None,
            now_ns: int | None = None,
            expected_version: int | None = None) -> None:
    """Activate a candidate. `expected_version` (optional) is the
    `history_count` the caller read on it: `TrustMoved` when it has moved,
    `TrustClosed` when the state does not take the verdict; both checked
    under the ledger lock, nothing written on a refusal."""
    _human_transition("confirmed", quarantine_id, channel, project_dir, now_ns,
                      expected_version)


def dismiss(quarantine_id: str, *, channel: str, project_dir=None,
            now_ns: int | None = None,
            expected_version: int | None = None) -> None:
    """Reject a candidate; the `confirm` guards apply."""
    _human_transition("dismissed", quarantine_id, channel, project_dir, now_ns,
                      expected_version)


def release(quarantine_id: str, *, channel: str, project_dir=None,
            now_ns: int | None = None,
            expected_version: int | None = None) -> None:
    """Lift an active quarantine; the `confirm` guards apply."""
    _human_transition("released", quarantine_id, channel, project_dir, now_ns,
                      expected_version)


def plaintext_values(row: dict) -> list[str]:
    """Every scalar plaintext value this row carries (#645 discipline).

    The forget TARGETING pool reads this instead of hand-reading `reason`.
    `value_key` and `evidence` are absent: the former is a hash, and the
    latter is bounded typed tokens shared across records the same reasoning
    that keeps `refutations.py`'s `anchors`/`evidence` out of its own
    by-value menu (offering one by value would understate the deleter's
    reach)."""
    return surfaces.prose_values(surfaces.bucket_ledger(_LEDGER).prose, row,
                                 scalars_only=True)


def row_content_keys(row: dict) -> set[str]:
    """Canonical keys for every plaintext field this row carries (#645).

    The one reader of the registry's `prose` column, so the deleter
    below and the privacy auditor cannot drift apart about what counts
    as plaintext on this surface."""
    return {key for value in surfaces.prose_values(
        surfaces.bucket_ledger(_LEDGER).prose, row)
        for key in normalize.content_keys(value)}


_FORGOTTEN_SHOWN = "(value forgotten)"
_MARKER_HEAD, _MARKER_TAIL = store._FORGOTTEN_FIELD_MARKER.split("{}")
_FORGOTTEN_RE = re.compile(
    re.escape(_MARKER_HEAD) + "[0-9a-f]+" + re.escape(_MARKER_TAIL))


def display_text(value) -> str:
    """A prose value as a human should read it: a field `redact_content_key`
    replaced renders as "(value forgotten)", never as the raw marker."""
    text = str(value or "")
    return _FORGOTTEN_SHOWN if _FORGOTTEN_RE.fullmatch(text) else text


def _unredacted(row: dict, content_key: str) -> bool:
    """Does a row still carry prose `redact_content_key` would replace: a
    prose value whose own key IS the forgotten key, or ANY prose on the
    quarantine of the forgotten value itself (its `value_key`), short of the
    marker. The deleter's own predicate, read back off the ledger."""
    marker = store._FORGOTTEN_FIELD_MARKER.format(content_key)
    whole = row.get("value_key") == content_key
    fields = [fp.path[0] for fp in surfaces.bucket_ledger(_LEDGER).prose
              if len(fp.path) == 1]
    for field in fields:
        value = row.get(field)
        for one in (value if isinstance(value, list) else [value]):
            if (isinstance(one, str) and one.strip() and one != marker
                    and (whole or content_key in normalize.content_keys(one))):
                return True
    return False


@jsonl.reaching(_path, _unredacted)
def redact_content_key(content_key: str, *, project_dir=None,
                       dry_run: bool = False) -> list[str]:
    """Redact, in place, the prose a forget of `content_key` reaches (#1132).

    Never deletes a record. A quarantine is a human verdict that WITHHOLDS a
    value; dropping its rows would lift the withhold and let the value show
    again (and a whole-record drop could un-quarantine an unrelated value that
    shared one evidence entry). So the verdict, `value_key` (the hash latch
    that keeps withholding a re-extracted copy) and every non-prose field
    survive, and only text is replaced, with the marker
    `store.scrub_event_fields` writes.

    Two reaches, both against the registry's `prose` column. A prose value
    whose own canonical key IS `content_key` is replaced where it sits (the
    scalar `reason`, or just that entry of `evidence`). A row whose
    `value_key` IS `content_key` is the quarantine OF the forgotten value, so
    all of its prose goes: any of it may describe the value.

    Raw LINES through `jsonl.rewrite`, never `events()` output: that reader is
    tolerant and the rewrite must not lose a byte it could not interpret
    (scars 0025/0042). A changed row is re-admitted and re-dumped exactly as
    `append` writes it; every other line, including one that does not parse,
    is written back verbatim. Idempotent: a marker never matches again.

    Returns the quarantine ids redacted, or [] when nothing matched, the
    ledger is absent or unreadable, or the rewrite failed (the contract the
    sibling deleters hold: forget never aborts over one ledger).

    `dry_run` decides the same ids from the same rows and writes nothing
    (the `forget --dry-run` preview)."""
    path = _path(project_dir)
    if path is None or not path.exists():
        return []
    marker = store._FORGOTTEN_FIELD_MARKER.format(content_key)
    prose = [fp.path[0] for fp in surfaces.bucket_ledger(_LEDGER).prose
             if len(fp.path) == 1]
    redacted: set[str] = set()

    def redact(line, row):
        if not isinstance(row, dict):
            return line
        whole = row.get("value_key") == content_key

        def swap(value):
            if (isinstance(value, str) and value.strip() and value != marker
                    and (whole or content_key in normalize.content_keys(value))):
                return marker
            return value

        changed = False
        for field in prose:
            value = row.get(field)
            new = ([swap(v) for v in value] if isinstance(value, list)
                   else swap(value))
            if new != value:
                row[field] = new
                changed = True
        if not changed:
            return line
        redacted.add(str(row.get("quarantine_id") or ""))
        if dry_run:
            return line
        row = policy.admit_row(row, redact_fields=("reason", "author"))
        return json.dumps(row, ensure_ascii=False)

    try:
        jsonl.rewrite(path, redact)
    except OSError:
        return []
    return sorted(redacted)
