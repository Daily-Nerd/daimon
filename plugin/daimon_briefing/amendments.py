"""Amendment ledger — evidence-carrying state transitions on briefed items (#691).

An amendment says a briefed item's state advanced while the item stays open:
the issue got approved, the blocker cleared, the scope changed. It is not a
resolution (the loop is still open) and not a reverify (nothing is stale); it
is the verb between them.

Amendments are not checkpoint items and never ride events.jsonl. That store's
`source` field is caller-declared and defaults to the human tier
(authority.HUMAN_EVENT_SOURCES classifies the values, but no write path attests them —
authority as a caller's claim about itself, the hole refutations.py names),
it folds latest-wins per ref (a confirmation would overwrite the amendment it
confirms), and forget reaches its prose only by whole-value match without ever
removing a row (the resolutions fold depends on them — scar 0025), so a
record's existence and its ref persist there by construction.
This module follows refutations.py instead: its own append-only stream, an
observed channel recorded on every row, a deterministic full-pass fold, and
rewrite deletion that reaches the bytes.

The write path is zero-LLM and the CLI exposes no verdict to agents. A
candidate renders NOWHERE. The session-end byte-check (mechanical channel)
moves it to `verified` — which renders as a flagged, agent-attributed,
UNCONFIRMED claim with a confirm/reject pair, never as settled state,
because verification certifies transcription, not truth: an agent can
manufacture the quote by speaking it. Only a human verdict earns the
neutral `amended` frame. A rejected amendment can be re-proposed (the
refutations `revise` posture): rejection is a recorded verdict, not a
permanent lock on the claim's identity.

No field may carry the target item's text: the ledger names items by id only,
and its own prose is limited to the evidence quote and a human-channel note,
both length-capped, both reachable by forget by value.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from datetime import datetime, timezone

from . import (clock, config, identity, jsonl, normalize, policy, redact,
               storage, store, surfaces)
# One channel doctrine for every ledger: authority is a property of the WRITE
# PATH, never a caller's claim about itself (see the refutations table for the
# full argument). `authority.py` owns the tier a channel carries, which keeps
# a future channel tier ("ui", "signed") consistent across ledgers instead of
# forking per module.
from .authority import channels as known_channels
from .authority import of_channel, of_row
from .refutations import CHANNEL_LABEL
from .surfaces import Writer

VERSION = 1
EVENTS = frozenset({"proposed", "verified", "ratified", "rejected"})
# What an amendment may say about the item, closed at the write boundary AND
# re-checked at the read boundary (fold drops out-of-vocabulary rows), so
# nothing free-form ever rides an agent-writable path into the briefing —
# the worldcheck._KNOWN_STATES posture, enforced where it is read.
CHANGES = frozenset({"progressed", "blocked", "changed"})
# The states the briefing may render. Candidates are invisible by design:
# an unverified annotation inline in the trusted panel would let an agent
# assert state without even a transcription check. `verified` renders as a
# flagged unconfirmed claim; `ratified` renders as settled.
RENDER_STATES = frozenset({"verified", "ratified"})
# Per-item render budget: newest first, the rest summarized. Without a cap
# the amendment axis would be the briefing's only unbounded agent-writable
# surface (every neighbour — decisions, claims, worldcheck — is capped).
RENDER_CAP = 3
_ROLE_MAX = 32
_EVENT_RANK = {
    # Same-order ambiguity fails toward the human verdict applying last:
    # a same-instant reject beats a mechanical verify.
    "proposed": 0,
    "verified": 1,
    "ratified": 2,
    "rejected": 3,
}
_AMEND_ID_RE = re.compile(r"a-[0-9a-f]{12}")
# #1087: neutral WHERE-found labels, keyed on the `evidence_role` the
# mechanical byte-check records. Says where a quote was found, never who
# said it — a plain-text `daimon serialize <file>` turns any file with no
# recognizable structure into ONE role="user" message (transcript.py), so a
# role alone can never honestly claim a human spoke. Every branch but the
# user-turn one carries the flag: only a user turn is genuinely neutral.
# #1458: the `user` key is a PERSON's turn (the loader's `authored_by`); text
# the host put in a user-role row is `host`, and a row the host gave no
# signal for reads as unknown, so a plain-text file is no longer "a user turn".
_FOUND_LABELS = {
    "user": "in a user turn",
    "tool": "in tool output",
    "host": "in host-injected text ⚠",
    "assistant": "agent's own words ⚠",
}
_FOUND_UNKNOWN = "source unknown ⚠"
# Everything policy.stamp_item_ids can mint (relations' target contract):
# prefix letter per list key, width ladder plus the legacy 6-hex era, and
# the `-{n}` identical-text twin counter.
_ITEM_ID_RE = re.compile(r"[orsuc]-[0-9a-f]{6,40}(?:-\d+)?")
_SPACE_RE = re.compile(r"\s+")
_MAX_TEXT = 2000

# Every field of a ledger row that can hold plaintext (#645 discipline) is the
# `prose` column of this ledger's registry row. One declaration, two
# consumers: `forget_content_key` decides which records a deletion reaches,
# and `privacy.audit_project` decides which fields it hashes when proving the
# deletion happened.
_LEDGER = "amendments.jsonl"


class AmendmentError(ValueError):
    """A requested ledger transition is invalid or cannot be persisted."""


class AmendmentTooLong(AmendmentError):
    """The over-cap branch of `_text`, and ONLY that branch — a required-but-
    empty field stays a plain `AmendmentError`. Carries `field` and `limit`
    so the CLI boundary can name a field-appropriate destination (#920,
    mirrors the #916 request-ledger fix) without re-parsing the message
    string. A caller matching on `AmendmentError` still catches this by
    construction."""

    def __init__(self, message: str, *, field: str, limit: int):
        super().__init__(message)
        self.field = field
        self.limit = limit


class AmendmentClosed(AmendmentError):
    """A verdict found the amendment in a state that no longer accepts it
    (already ratified, or rejected). Nothing was written. Carries
    `amendment_id` and `current_state` so a host branches on the class and
    the fields, never on the message."""

    def __init__(self, message: str, *, amendment_id: str,
                 current_state: str):
        super().__init__(message)
        self.amendment_id = amendment_id
        self.current_state = current_state


class AmendmentMoved(AmendmentError):
    """A verdict pinned to `expected_version` found the amendment at another
    version: something was recorded on it after the caller read it. Nothing
    was written. `expected_version` is the pin passed, `current_version` the
    amendment's `history_count` now."""

    def __init__(self, message: str, *, amendment_id: str,
                 expected_version: int, current_version: int,
                 current_state: str):
        super().__init__(message)
        self.amendment_id = amendment_id
        self.expected_version = expected_version
        self.current_version = current_version
        self.current_state = current_state


# The states a human verdict (ratify or reject) can still be given in. The
# fold applies a ratify only to these, and a reject is held to the same set.
_OPEN_STATES = ("candidate", "verified")
_PARTICIPLE = {"ratify": "ratified", "reject": "rejected"}


def _path(project_dir=None):
    # #948: resolve BEFORE slugging, the same way the CLI resolves --project.
    # Without this a host calling in with "<repo>/plugin" wrote a bucket the
    # CLI's read of the same path never looked at. A bucket slug handed in by
    # `--slug` routing or a bucket-iterating reader passes through untouched.
    return store.ledger_file(project_dir, "amendments.jsonl")


def _text(name: str, value, *, required: bool = True) -> str:
    out = _SPACE_RE.sub(" ", str(value or "")).strip()
    if required and not out:
        raise AmendmentError(f"{name} is required")
    if len(out) > _MAX_TEXT:
        raise AmendmentTooLong(
            f"{name} is too long ({len(out)} > {_MAX_TEXT} characters)",
            field=name, limit=_MAX_TEXT)
    return out


def make_id(item_id: str, change: str, evidence: str) -> str:
    """Stable logical id from the redacted target+change+evidence identity."""
    raw = f"{item_id}\0{change}\0{evidence.casefold()}"
    return "a-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def _stamp(event: str, amendment_id: str, channel: str,
           *, now_ns: int | None = None, event_id: str | None = None) -> dict:
    if event not in EVENTS:
        raise AmendmentError(f"unknown amendment event: {event}")
    if not _AMEND_ID_RE.fullmatch(str(amendment_id or "")):
        raise AmendmentError(f"invalid amendment id: {amendment_id!r}")
    if channel not in known_channels("amendments"):
        raise AmendmentError(
            f"channel must be one of: {', '.join(sorted(known_channels('amendments')))}")
    # Derived, never accepted: no way to name one channel and claim another's
    # authority.
    authority = of_channel("amendments", channel)
    order, event_id = clock.stamp_identity(now_ns, event_id)
    ts = datetime.fromtimestamp(order / 1_000_000_000, timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    return {
        "version": VERSION,
        "ts": ts,
        "order": order,
        "event_id": event_id,
        "event": event,
        "amendment_id": amendment_id,
        "channel": channel,
        "authority": authority,
        "author": config.author(),
    }


def append(row: dict, project_dir=None, *, writer: Writer,
           precondition: Callable[[object], None] | None = None
           ) -> storage.Outcome:
    """Append one admitted lifecycle row. Never mutates another ledger.

    `precondition(project_dir)` runs under the ledger lock, right before the
    write (see `jsonl.append_lines`); an exception it raises refuses the row
    and propagates."""
    if config.is_disabled():
        return storage.DISABLED
    project_dir = identity.claim(project_dir) or project_dir
    path = _path(project_dir)
    if path is None:
        return storage.UNKNOWN_PROJECT
    admitted = policy.admit_row(row, redact_fields=("evidence", "note", "author"))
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


def events(project_dir=None, *, rows=None) -> list[dict]:
    """Read valid ledger rows best-effort; malformed lines never sink reads.
    `rows` hands in the raw rows of a `jsonl.read` the caller already did
    (the snapshot's single read), filtered exactly as a fresh read is."""
    if rows is None:
        path = _path(project_dir)
        if path is None:
            return []
        rows = jsonl.read(path).rows
    out = []
    for index, row in enumerate(rows):
        if (not isinstance(row, dict)
                or row.get("event") not in EVENTS
                or not _AMEND_ID_RE.fullmatch(str(row.get("amendment_id") or ""))):
            continue
        copy = dict(row)
        # `_line` is the row's index among the rows `jsonl.read` returned
        # (torn and garbage lines do not count); it is only a read-order
        # tie-break, so its absolute value is not part of any contract.
        copy["_line"] = index
        out.append(copy)
    return out


def _row_order(row: dict) -> int:
    """The row's nanosecond `order`; a row written before the stamp existed
    (or with an unreadable one) counts as 0. `ts` is this value rendered at
    second resolution, so recency is compared on this, never on `ts`."""
    try:
        return int(row.get("order") or 0)
    except (TypeError, ValueError):
        return 0


def recency(record: dict) -> tuple[int, str]:
    """The sort key for readers that order folded amendments by when they
    last changed: the nanosecond stamp of the last row folded in, the id only
    to break an exact tie. `updated_at` is the same moment cut to seconds."""
    return (int(record.get("updated_order") or 0), record["amendment_id"])


def version_holds(record: dict, expected) -> bool:
    """Whether `expected` is the version the amendment was at just BEFORE the
    row being folded: its `history_count` less that row. Called by the fold
    after it counted the row, and by nothing else, so the pin a writer
    checked and the pin the fold judges are one rule. A pin that is not a
    positive integer holds nothing."""
    return (isinstance(expected, int) and not isinstance(expected, bool)
            and expected >= 1 and record["history_count"] - 1 == expected)


def row_effect(record: dict | None, event_id: str) -> dict | None:
    """What the fold did with the verdict row `event_id`: `{"effect":
    "landed"|"ignored", "reason": None|"expectation_moved"|"record_closed"}`,
    or None for a row that is not a human verdict on this record. A call to
    `ratify`/`reject` that returned has written a row; this says whether it
    counted."""
    return ((record or {}).get("row_effects") or {}).get(event_id)


def fold(rows: list[dict]) -> dict[str, dict]:
    """Fold lifecycle facts into current records, deterministic under reorder.

    Full-pass, never latest-wins: amendment history is witness data (the
    corroborations() lesson) and a later event must not erase the record of
    an earlier one — the stream keeps every row; the fold states what holds
    NOW.
    """
    def _integer(row, key, default=0):
        try:
            return int(row.get(key) or default)
        except (TypeError, ValueError):
            return default

    ordered = sorted(rows, key=lambda row: (
        _row_order(row),
        _EVENT_RANK.get(str(row.get("event") or ""), 99),
        str(row.get("event_id") or ""),
        _integer(row, "_line"),
    ))
    out: dict[str, dict] = {}
    for row in ordered:
        a_id = row["amendment_id"]
        event = row["event"]
        current = out.get(a_id)
        if event == "proposed":
            # Read-boundary vocabulary check (the write boundary is not the
            # boundary that matters — events() is deliberately tolerant, and
            # a row edited on disk must not ride into the render).
            if str(row.get("change") or "") not in CHANGES:
                continue
            if current is not None and current["state"] != "rejected":
                continue  # duplicate logical proposal, first writer wins
            state = (
                "ratified" if row.get("ratified") is True
                and of_row("amendments", row) == "human"
                else "candidate")
            out[a_id] = {
                "amendment_id": a_id,
                "state": state,
                "item_id": str(row.get("item_id") or ""),
                "change": str(row.get("change") or ""),
                "evidence": str(row.get("evidence") or ""),
                "evidence_role": None,
                "note": str(row.get("note") or ""),
                "proposed_by": of_row("amendments", row),
                "proposed_channel": row.get("channel"),
                "proposed_author": row.get("author"),
                "verdict_label": (CHANNEL_LABEL.get(str(row.get("channel") or ""))
                                  if state == "ratified" else None),
                # Reopening a rejected proposal keeps the original creation
                # stamp and extends its history rather than starting a second
                # chain. Narrowed on `current` itself: a boolean copy of the
                # same test reads the same but carries no narrowing.
                "created_at": (current["created_at"] if current is not None
                               else row.get("ts")),
                "created_order": (current["created_order"]
                                  if current is not None
                                  else _row_order(row)),
                "updated_at": row.get("ts"),
                "updated_order": _row_order(row),
                "history_count": (current["history_count"] + 1
                                  if current is not None else 1),
            }
            continue
        if current is None:
            continue  # orphan lifecycle event: visible in raw audit, inert here
        current["history_count"] += 1
        current["updated_at"] = row.get("ts") or current["updated_at"]
        current["updated_order"] = _row_order(row)
        if event == "verified":
            # The one mechanical transition: the session-end byte-check found
            # the quote in the transcript. It never overrides a verdict, and
            # it never yields a settled render — see RENDER_STATES.
            if (current["state"] == "candidate"
                    and of_row("amendments", row) == "mechanical"):
                current["state"] = "verified"
                current["evidence_role"] = str(
                    row.get("evidence_role") or "")[:_ROLE_MAX]
                current["verdict_label"] = "quote-verified"
        elif event in ("ratified", "rejected"):
            if of_row("amendments", row) != "human":
                continue
            # The fold, not the writer, decides which verdict counts: the
            # ledger is append-only, so a row that lost a race (written after
            # the amendment was already closed, or over a version the caller
            # no longer had) is kept and ignored, deterministically in fold
            # order. The same stance `requests.fold` takes for a pinned row.
            effects = current.setdefault("row_effects", {})
            event_id = str(row.get("event_id") or "")
            pin = row.get("expected_version")
            if (pin is not None
                    and not version_holds(current, pin)):
                effects[event_id] = {"effect": "ignored",
                                     "reason": "expectation_moved"}
            elif current["state"] not in _OPEN_STATES:
                effects[event_id] = {"effect": "ignored",
                                     "reason": "record_closed"}
            else:
                effects[event_id] = {"effect": "landed", "reason": None}
                if event == "ratified":
                    current["state"] = "ratified"
                    current["verdict_label"] = CHANNEL_LABEL.get(
                        str(row.get("channel") or ""))
                else:
                    current["state"] = "rejected"
                    current["verdict_label"] = None
                    current["note"] = str(row.get("note") or current["note"])
    return out


def records(project_dir=None, *, rows=None) -> dict[str, dict]:
    return fold(events(project_dir=project_dir, rows=rows))


def get(amendment_id: str, project_dir=None) -> dict | None:
    return records(project_dir=project_dir).get(amendment_id)


def found_label(role: str | None) -> str:
    """The neutral `found` line for a decide row or briefing annotation
    (#1087): WHERE a quote was found, never WHO said it. Maps the
    mechanical byte-check's `evidence_role`; any value outside the closed
    set (missing, malformed, a future role token) fails toward the flagged
    unknown label rather than a false claim of neutrality."""
    return _FOUND_LABELS.get(str(role or "").strip(), _FOUND_UNKNOWN)


_PROSE_RUN = 3  # consecutive plain words that make a quote read as a sentence
_WORD_EDGE = ".,;:!?()'\"“”‘’"


def evidence_lacks_prose(quote: str | None) -> bool:
    """#1124: True when an evidence quote looks like a log or JSON fragment rather
    than something a person said: it opens with `{`, `[` or `"`, or it has no
    run of `_PROSE_RUN` consecutive alphabetic words. Advisory only — the
    caller warns, it never refuses, because the byte-check is what decides
    whether a quote is real; this only flags a quote a human cannot judge."""
    text = str(quote or "").strip()
    if not text or text[0] in '{["':
        return True
    run = 0
    for token in text.split():
        if token.strip(_WORD_EDGE).isalpha():
            run += 1
            if run >= _PROSE_RUN:
                return False
        else:
            run = 0
    return True


def renderable(project_dir=None) -> dict[str, dict]:
    """Render-worthy amendments grouped by target item id.

    The one read the briefing consumes: {item_id: {"rows": [...], "overflow":
    N}}. Only RENDER_STATES survive — a candidate renders nowhere, a rejected
    amendment is history. Rows are the NEWEST RENDER_CAP in oldest-first
    order (a timeline), and `overflow` counts the older ones summarized away:
    without the cap this would be the briefing's only unbounded agent-
    writable surface.
    """
    return render_groups(records(project_dir=project_dir))


def render_groups(folded: dict[str, dict]) -> dict[str, dict]:
    """The pure half of `renderable`: folded records -> `{item_id: {"rows":
    [...], "overflow": N}}`, render-worthy states only, newest `RENDER_CAP`
    rows oldest-first."""
    by_item: dict[str, list[dict]] = {}
    for record in folded.values():
        if record["state"] not in RENDER_STATES:
            continue
        by_item.setdefault(record["item_id"], []).append(record)
    out: dict[str, dict] = {}
    for item_id, rows in by_item.items():
        rows.sort(key=lambda row: (int(row.get("created_order") or 0),
                                   row["amendment_id"]))
        out[item_id] = {"rows": rows[-RENDER_CAP:],
                        "overflow": max(0, len(rows) - RENDER_CAP)}
    return out


def propose(*, item_id: str, change: str, evidence: str, channel: str,
            note: str = "", project_dir=None) -> str:
    """Open an amendment. Any channel may propose; only a human channel may
    carry a note or land already-ratified."""
    if not _ITEM_ID_RE.fullmatch(str(item_id or "")):
        raise AmendmentError(f"invalid item id: {item_id!r}")
    if change not in CHANGES:
        raise AmendmentError(
            f"change must be one of: {', '.join(sorted(CHANGES))}")
    evidence = _text("evidence", evidence)
    note = _text("note", note, required=False)
    human = of_channel("amendments", channel) == "human"
    if note and not human:
        raise AmendmentError(
            "a note requires a human channel; agent amendments carry only "
            "the typed change and the evidence quote")
    # Identity derives from the bytes that can actually persist — and the
    # length cap is re-checked AFTER redaction, because placeholder
    # expansion can grow the persisted bytes past what the raw text passed.
    evidence, _ = redact.redact_text(evidence)
    evidence = _text("evidence", evidence)
    a_id = make_id(item_id, change, evidence)
    existing = get(a_id, project_dir=project_dir)
    if existing is not None and existing["state"] != "rejected":
        # A rejected record is deliberately re-proposable (the fold reopens
        # it as a fresh candidate): rejection is a verdict on a proposal,
        # not a permanent lock on the claim's identity — otherwise a human
        # who rejected in error, or a claim that later became true, would
        # burn the (item, change, evidence) triple forever.
        hint = ("await the session-end byte-check or settle it with "
                f"`daimon amend ratify {a_id}` / `daimon amend reject {a_id}`"
                if existing["state"] in ("candidate", "verified")
                else "it is already ratified")
        raise AmendmentError(
            f"{a_id} already exists for this item, change, and evidence; "
            f"{hint}")
    row = _stamp("proposed", a_id, channel)
    row.update({"item_id": item_id, "change": change, "evidence": evidence})
    if note:
        row["note"] = note
    if human:
        row["ratified"] = True
    append(row, project_dir=project_dir,
        writer=Writer.HUMAN).raise_for(
        AmendmentError, "amendment")
    return a_id


def verify(amendment_id: str, *, role: str, project_dir=None) -> None:
    """Record the session-end byte-check outcome on the mechanical channel.

    No CLI verb reaches this function, but "in-process only" would overclaim:
    `daimon serialize <path>` drives capture.run over a caller-supplied
    transcript, so an agent CAN cause verification of bytes it authored —
    which is exactly why a verified amendment renders as a flagged
    unconfirmed claim, never as settled state. The role is the transcript
    speaker the quote was found under, bounded to _ROLE_MAX at read; the
    render labels it because verification certifies transcription, not
    truth."""
    current = get(amendment_id, project_dir=project_dir)
    if current is None:
        raise AmendmentError(f"unknown amendment: {amendment_id}")
    row = _stamp("verified", amendment_id, "mechanical")
    row["evidence_role"] = _text("role", role)[:_ROLE_MAX]
    append(row, project_dir=project_dir,
        writer=Writer.EMITTER).raise_for(
        AmendmentError, "verification")


def _pin(expected_version) -> int | None:
    """The version a caller pins a verdict to: the `history_count` it read on
    the record. None is no pin. Anything else that is not a positive integer
    is refused before the ledger is touched."""
    if expected_version is None:
        return None
    if (isinstance(expected_version, bool)
            or not isinstance(expected_version, int)
            or expected_version < 1):
        raise AmendmentError(
            "expected_version must be the amendment's history_count (a "
            f"positive integer), not {expected_version!r}; nothing written")
    return expected_version


def _verdict_guard(amendment_id: str, verb: str, expected_version: int | None,
                   project_dir) -> Callable[..., None]:
    """The check a human verdict must pass, as a callable `append` runs under
    the ledger lock: the record exists, is still at the version the caller
    saw (when it pinned one), and is still in a state that accepts the
    verdict. Judged on a fresh fold at the moment of the write, so a verdict
    that landed after the caller read the record is seen, never overwritten.
    The verbs also run it once up front, for the early named refusal."""
    def check(claimed=None) -> None:
        current = get(amendment_id,
                      project_dir=claimed if claimed is not None
                      else project_dir)
        if current is None:
            raise AmendmentError(f"unknown amendment: {amendment_id}")
        if (expected_version is not None
                and current["history_count"] != expected_version):
            raise AmendmentMoved(
                f"{amendment_id} moved since the version this {verb} was "
                f"given over ({expected_version}); it is now "
                f"{current['state']} at version {current['history_count']}. "
                "Nothing was written: read it again and decide again",
                amendment_id=amendment_id, expected_version=expected_version,
                current_version=current["history_count"],
                current_state=current["state"])
        if current["state"] not in _OPEN_STATES:
            raise AmendmentClosed(
                f"{amendment_id} is {current['state']}; only a candidate or "
                f"verified amendment can be {_PARTICIPLE[verb]}",
                amendment_id=amendment_id, current_state=current["state"])
    return check


def ratify(amendment_id: str, *, channel: str, project_dir=None,
           expected_version: int | None = None) -> None:
    """Ratify an open amendment. `expected_version` (optional) is the
    `history_count` the caller read on it: the verdict is refused with
    `AmendmentMoved` when the record has moved, and with `AmendmentClosed`
    when it is no longer a candidate or verified one. Both are checked under
    the ledger lock; nothing is written on a refusal."""
    if of_channel("amendments", channel) != "human":
        raise AmendmentError(
            "ratification requires a human channel; this call arrived "
            f"through {channel!r}")
    pin = _pin(expected_version)
    guard = _verdict_guard(amendment_id, "ratify", pin, project_dir)
    guard()
    row = _stamp("ratified", amendment_id, channel)
    if pin is not None:
        row["expected_version"] = pin
    append(row, project_dir=project_dir,
        writer=Writer.HUMAN, precondition=guard).raise_for(
        AmendmentError, "ratification")


def reject(amendment_id: str, *, channel: str, note: str = "",
           project_dir=None, expected_version: int | None = None) -> None:
    """Reject an open amendment; the `ratify` guards apply. A ratified or an
    already rejected amendment is refused with `AmendmentClosed`."""
    if of_channel("amendments", channel) != "human":
        raise AmendmentError(
            "rejection requires a human channel; this call arrived "
            f"through {channel!r}")
    pin = _pin(expected_version)
    guard = _verdict_guard(amendment_id, "reject", pin, project_dir)
    guard()
    row = _stamp("rejected", amendment_id, channel)
    row["note"] = _text("note", note, required=False)
    if pin is not None:
        row["expected_version"] = pin
    append(row, project_dir=project_dir,
        writer=Writer.HUMAN, precondition=guard).raise_for(
        AmendmentError, "rejection")


def _dedupe_ids(amendment_ids: list[str]) -> list[str]:
    """Order-preserving de-dupe, shared by `ratify_many`/`reject_many`
    (#1087 fix): `daimon amend ratify a-1 a-1` is a paste or typo artifact,
    never two different things to confirm — a repeated positional id must
    ratify/reject exactly once, not append a second lifecycle event for the
    same id. `dict.fromkeys` keeps first-occurrence order, which matters for
    the human-facing report line (`{id}: {state}`) printed per id."""
    return list(dict.fromkeys(amendment_ids))


def _validate_batch(amendment_ids: list[str], current_records: dict[str, dict],
                    *, verb: str) -> None:
    """#1087: every id checked against the SAME fold before anything is
    written — the shared half of `ratify_many`/`reject_many`'s all-or-
    nothing contract. Raises naming every bad id at once; never partial."""
    bad = []
    for aid in amendment_ids:
        record = current_records.get(aid)
        if record is None:
            bad.append(f"{aid} (unknown)")
        elif record["state"] not in _OPEN_STATES:
            bad.append(f"{aid} ({record['state']})")
    if bad:
        raise AmendmentError(
            f"{verb} refused, nothing written — bad id(s): " + ", ".join(bad))


def ratify_many(amendment_ids: list[str], *, channel: str,
                project_dir=None) -> None:
    """All-or-nothing multi-id ratify (#1087): a fan-out card's `reject all`
    line and a human batching several confirms both need one bad id to sink
    the whole line, never silently ratify the rest. Every id is validated
    against the CURRENT fold before the first append."""
    if of_channel("amendments", channel) != "human":
        raise AmendmentError(
            "ratification requires a human channel; this call arrived "
            f"through {channel!r}")
    ids = _dedupe_ids(list(amendment_ids))
    _validate_batch(ids, records(project_dir=project_dir), verb="ratify")
    for aid in ids:
        row = _stamp("ratified", aid, channel)
        # The batch is validated up front; each row is also judged under the
        # lock, so a verdict that landed since cannot be overwritten.
        append(row, project_dir=project_dir, writer=Writer.HUMAN,
            precondition=_verdict_guard(aid, "ratify", None, project_dir),
            ).raise_for(AmendmentError, f"ratification for {aid}")


def reject_many(amendment_ids: list[str], *, channel: str, note: str = "",
               project_dir=None) -> None:
    """All-or-nothing multi-id reject (#1087), the `ratify_many` mirror."""
    if of_channel("amendments", channel) != "human":
        raise AmendmentError(
            "rejection requires a human channel; this call arrived "
            f"through {channel!r}")
    ids = _dedupe_ids(list(amendment_ids))
    _validate_batch(ids, records(project_dir=project_dir), verb="reject")
    note_text = _text("note", note, required=False)
    for aid in ids:
        row = _stamp("rejected", aid, channel)
        row["note"] = note_text
        append(row, project_dir=project_dir, writer=Writer.HUMAN,
            precondition=_verdict_guard(aid, "reject", None, project_dir),
            ).raise_for(AmendmentError, f"rejection for {aid}")


def plaintext_values(row: dict) -> list[str]:
    """Every plaintext value this row carries, evidence before note.

    The forget TARGETING pool reads this (cli._cmd_forget) instead of
    hand-copying the field tuple — the same one-declaration discipline
    row_content_keys below gives the deleter and the auditor. `evidence_role`
    is deliberately absent everywhere here: it is a bounded transcript role
    token (_ROLE_MAX), not item text, the same reasoning that keeps `author`
    out of the refutation ledger's set."""
    return surfaces.prose_values(surfaces.bucket_ledger(_LEDGER).prose, row,
                                 scalars_only=True)


def row_content_keys(row: dict) -> set[str]:
    """Canonical keys for every plaintext field this row carries (#645).

    The one reader of the registry's `prose` column, so the deleter below and
    `privacy.audit_project` cannot drift apart about what counts as
    plaintext on this surface."""
    return {key for value in surfaces.prose_values(
        surfaces.bucket_ledger(_LEDGER).prose, row)
        for key in normalize.content_keys(value)}


def _rewrite_without(doomed: set[str], project_dir=None) -> list[str]:
    """Rewrite the ledger dropping every row of the doomed record ids.

    Raw LINES, never `events()` output — that reader is tolerant and would
    silently delete rows a future daimon added (the scar 0025/0042 shape:
    a forgiving read feeding a write). Atomic or nothing."""
    doomed.discard("")
    if not doomed:
        return []
    path = _path(project_dir)
    if path is None or not path.exists():
        return []

    def drop(line, row):
        if (isinstance(row, dict)
                and str(row.get("amendment_id") or "") in doomed):
            return None
        return line

    # #1138: jsonl.rewrite splits on "\n" only and keeps every line it cannot
    # parse verbatim; splitlines() tore rows holding U+2028 and dropped them.
    try:
        if not jsonl.rewrite(path, drop):
            return []
    except OSError:
        return []
    return sorted(doomed)


@jsonl.reaching(_path, lambda row, key: key in row_content_keys(row))
def forget_content_key(content_key: str, *, project_dir=None) -> list[str]:
    """Remove every record holding `content_key` in a plaintext field.

    The rewrite path exists because this ledger carries plaintext by design
    (evidence quotes, human notes), so it is in the checkpoint's deletion
    category — a removal must reach the bytes (#578 posture). Matches on the
    same canonical whole-value key the checkpoint splice uses, never on
    substring containment. Every row of a matched record goes. No kill-switch
    check: forget is the ratified deletion exemption (#421)."""
    doomed = {
        str(row.get("amendment_id") or "")
        for row in events(project_dir=project_dir)
        if content_key in row_content_keys(row)
    }
    return _rewrite_without(doomed, project_dir=project_dir)


@jsonl.reaching(_path, lambda row, item: str(row.get("item_id") or "") == str(item or ""))
def forget_item_id(item_id: str, *, project_dir=None) -> list[str]:
    """Remove every record targeting a forgotten item.

    An amendment is ABOUT its item; when the item is deleted, rows that name
    it are dangling references whose evidence prose may paraphrase the very
    content the user asked to remove. The relations ledger keeps its rows on
    a forgotten id because no field there can carry text; this ledger's rows
    do, so they go with the item."""
    doomed = {
        str(row.get("amendment_id") or "")
        for row in events(project_dir=project_dir)
        if str(row.get("item_id") or "") == str(item_id or "")
    }
    return _rewrite_without(doomed, project_dir=project_dir)
