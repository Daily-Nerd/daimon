"""One rule for a human verdict on a ledger record.

Amendments, relations, trust and refutations each fold an append-only ledger
into records, and each has human verbs that move a record (ratify, confirm,
dismiss, release, overturn). The same three things must hold for all of them:

  * The FOLD decides whether a verdict counts. A row that lost a race, or
    that another writer appended directly, is kept and ignored, so a late
    decision never reopens a closed record. What the fold did with each
    verdict row is recorded in the record's `row_effects`.
  * A row may carry `expected_version`: the `history_count` the caller read
    on the record. The fold applies it only while the record is still at
    that version.
  * A verdict that counts raises `history_count` by one (`settle` is the one
    place that counts). A row the fold ignores touches NOTHING on the record
    but its `row_effects` entry: not `history_count`, not `updated_at`, not
    `updated_order`. So a fold calls `settle` before it moves any of those,
    and stops at an ignored row.
  * The verbs refuse early with a typed error, once up front and once under
    the ledger lock (`jsonl.append_*(precondition=...)`), so a caller that
    loses a race gets the error and nothing is written.

This module holds the parts that do not depend on a ledger: the pin
predicate, the `row_effects` bookkeeping, the typed errors and the early
check. Each ledger keeps what is its own: its states, its table of allowed
transitions, and what a landed verdict does to the record.

Imports nothing from the ledgers, so each of them can import it.
"""

from __future__ import annotations

from collections.abc import Callable

# Why a verdict row did not count.
MOVED = "expectation_moved"
CLOSED = "record_closed"


class VerdictClosed(Exception):
    """A verdict found the record in a state that does not accept it.
    Nothing was written. Each ledger subclasses this together with its own
    error class, so an existing `except <Ledger>Error` still catches it."""

    def __init__(self, message: str, *, record_id: str, current_state: str):
        super().__init__(message)
        self.record_id = record_id
        self.current_state = current_state


class VerdictMoved(Exception):
    """A verdict pinned to `expected_version` found the record at another
    version: something was recorded on it after the caller read it. Nothing
    was written. `current_version` is the record's `history_count` now."""

    def __init__(self, message: str, *, record_id: str, expected_version: int,
                 current_version: int, current_state: str):
        super().__init__(message)
        self.record_id = record_id
        self.expected_version = expected_version
        self.current_version = current_version
        self.current_state = current_state


def pin(expected_version, error: type[Exception]) -> int | None:
    """The version a caller pins a verdict to: the `history_count` it read on
    the record. None is no pin. Anything else that is not a positive integer
    is refused with `error` before the ledger is touched."""
    if expected_version is None:
        return None
    if (isinstance(expected_version, bool)
            or not isinstance(expected_version, int)
            or expected_version < 1):
        raise error(
            "expected_version must be the record's history_count (a "
            f"positive integer), not {expected_version!r}; nothing written")
    return expected_version


def pin_holds(version_before: int, expected) -> bool:
    """Whether `expected` is the version the record was at just BEFORE the
    row being folded. The fold calls it with the count it holds at that
    point, and nothing else judges a pin, so the pin a writer checked and the
    pin the fold applies are one rule. A pin that is not a positive integer
    holds nothing."""
    return (isinstance(expected, int) and not isinstance(expected, bool)
            and expected >= 1 and version_before == expected)


def settle(record: dict, row: dict, *, allowed: bool) -> bool:
    """Judge one human verdict row against `record`, record the outcome in
    `record["row_effects"][event_id]` and count the row. True when the
    verdict counts and the caller should apply it.

    THE ONE COUNTING RULE. A verdict that counts raises the record's
    `history_count` by one, here and nowhere else. A row the fold ignores
    leaves it where it was: a row that changed nothing must not move the
    version a person pins against, and it must not reorder the record either.
    So the caller does NOT count a human verdict row itself, and calls this
    before any other change to the record (`updated_*` included).

    `record["history_count"]` is the version just BEFORE this row, which is
    what a pin is judged against. A stale pin is judged before the state, the
    order the writers' check uses, so both name the same reason."""
    effects = record.setdefault("row_effects", {})
    event_id = str(row.get("event_id") or "")
    expected = row.get("expected_version")
    if expected is not None and not pin_holds(record["history_count"],
                                              expected):
        effects[event_id] = {"effect": "ignored", "reason": MOVED}
        return False
    if not allowed:
        effects[event_id] = {"effect": "ignored", "reason": CLOSED}
        return False
    effects[event_id] = {"effect": "landed", "reason": None}
    record["history_count"] += 1
    return True


def row_effect(record: dict | None, event_id: str) -> dict | None:
    """What the fold did with the verdict row `event_id`: `{"effect":
    "landed"|"ignored", "reason": None|"expectation_moved"|"record_closed"}`,
    or None for a row that is not a human verdict on this record. A verb that
    returned has written a row; this says whether it counted."""
    return ((record or {}).get("row_effects") or {}).get(event_id)


def guard(read: Callable[[object], dict | None], *, record_id: str, noun: str,
          error: type[Exception], expected_version: int | None,
          accepts: Callable[[dict], bool],
          closed_text: Callable[[dict], str],
          closed: type[VerdictClosed], moved: type[VerdictMoved],
          verb: str) -> Callable[..., None]:
    """The check a human verdict must pass, as a callable the ledger's
    `append` runs under its lock: the record exists, is still at the version
    the caller saw (when it pinned one), and is in a state `accepts`. Judged
    on a fresh read at the moment of the write, so a verdict that landed
    after the caller read the record is seen, never overwritten. The verbs
    also run it once up front, for the early named refusal.

    `read(claimed)` returns the record, `claimed` being the project the
    append resolved (None up front)."""
    def check(claimed=None) -> None:
        current = read(claimed)
        if current is None:
            raise error(f"unknown {noun}: {record_id}")
        if (expected_version is not None
                and current["history_count"] != expected_version):
            raise moved(
                f"{record_id} moved since the version this {verb} was "
                f"given over ({expected_version}); it is now "
                f"{current['state']} at version {current['history_count']}. "
                "Nothing was written: read it again and decide again",
                record_id=record_id, expected_version=expected_version,
                current_version=current["history_count"],
                current_state=current["state"])
        if not accepts(current):
            raise closed(closed_text(current),
                         record_id=record_id, current_state=current["state"])
    return check
