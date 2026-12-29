"""What each ruling's check did, per ruling and host: `api.ruling_checks`.

The ONE derivation of the per-(ruling, host) rows. The `ruling checks` verb
renders a projection of `derive`, and the library reader publishes `read`, so
the two cannot answer differently. Every number is a count over the firing
log, which is a capped plain file any process of the same user can append to:
reported, not proven. The plain counts cover the window the file still holds.
The `since_*` counts (`read` only) add the counter the log's trim keeps of the
rows it dropped (`checks.read_totals`), and are a lower bound counted from
`counted_since`.

A read never answers an unreadable source with zeros. The ruling ledger, the
layer ledgers and (for `read`) the firing log are read through raising paths
(`checks.ruling_scope`, `checks.fold_log`); anything that cannot be vouched
for raises `RulingChecksUnreadable`. An ABSENT log is a state of its own
(`absent`: no hook ever wrote one), and its rows are still listed, because
an armed check that never fired is what a reader most needs to see.

Scope is by ledger membership (scar 0055): the log is global and its rows
carry no project, so an id that is not in this project's ledger (or in a
layer ruling's that carries a check) is never returned; such a row contributes only its
stamp to the window. No ruling text is read or returned, ids only.
"""

from __future__ import annotations

from pathlib import Path
from typing import NamedTuple

from . import checks, checks_host, config, refutations

# A host that wrote firings for a ruling but has no profile (a renamed host,
# an older hook build, a forged label): its counts are shown, its mode is not
# knowable.
UNKNOWN_MODE = "unknown"
# How often `read` looks again when a trim moves the counter under it.
_COUNTER_READS = 3
# The columns that are summed, in the window fold and in the counter.
_SUMMED = ("fired", "clean", "violation", "unresolved", "denied")


class RulingChecksUnreadable(RuntimeError):
    """The firing log or a ruling ledger cannot be read, so no count can be
    stated. Never an empty result: an unreadable source is not a project
    whose checks never fired."""


class RulingCheckRow(NamedTuple):
    """One ruling on one host, over the window the log still holds.

    `lifecycle` is `armed`, `disarmed` or `proposed`. `intent` is what the
    ruling asks (`enforce`, `warn`, `record-only`; anything else reads
    `record-only`, the rule `checks_host.mode_for` applies). `mode` is what
    this host delivers NOW for that intent (`unsupported`, `record-only`,
    `warn`, `enforce`), or `unknown` for a host seen in the log with no
    profile; it is not the mode at the time of any firing.

    `fired` counts every row; `clean`, `violation` and `unresolved` the
    three outcomes; `other` the rows with an outcome outside the three
    (`fired - clean - violation - unresolved`); `denied` the rows where the
    hook emitted a deny, a subset signal and not a count of rules honoured.
    `last_fired` is the greatest stamp, `""` when none. `inherited_from` is
    `""` for an own ruling and the layer for an inherited one, whose counts
    are layer-wide because a log row carries no project.

    `since_fired`, `since_clean`, `since_violation`, `since_unresolved` and
    `since_denied` count the same things from `RulingChecks.counted_since`,
    including rows the log's cap has dropped. They are a lower bound."""

    ruling_id: str
    host: str
    lifecycle: str
    intent: str
    mode: str
    fired: int
    clean: int
    violation: int
    unresolved: int
    other: int
    denied: int
    last_fired: str
    inherited_from: str
    since_fired: int = 0
    since_clean: int = 0
    since_violation: int = 0
    since_unresolved: int = 0
    since_denied: int = 0


class RulingChecks(NamedTuple):
    """The rows of one project plus how the firing log read.

    `log_state` is `read` or `absent`. `window_since` is the oldest stamp in
    the log (every window count starts there), `""` when absent or when no row
    is stamped. `machine_hooks` is `(host, last_ts)` per host, machine-wide and
    not this project's: rows with no ruling id, which prove a hook ran on this
    machine and say nothing about a check.

    `counted_since` is where the `since_*` counts start: the first stamp the
    counter ever folded, else `window_since`. It is never the day a ruling was
    made. `since_complete` False means rows are known to be missing from those
    counts or may be (a full counter spilled), or a trim was under way during
    the read; True is not proof that nothing is missing."""

    log_state: str
    window_since: str
    rows: tuple
    machine_hooks: tuple
    counted_since: str = ""
    since_complete: bool = True


class Derived(NamedTuple):
    """What `derive` found, including the firing log's own state. `rows` are
    `RulingCheckRow`s; `hook_seen` is `checks.fold_log`'s machine-wide
    project-less rows by host; `log_state` may be `unreadable` here (the CLI
    renders that as a state), where `read` raises instead. `counted_since` and
    `since_complete` are the fields of `RulingChecks`."""

    log_state: str
    path: str
    window_since: str
    hook_seen: dict
    rows: tuple
    counted_since: str = ""
    since_complete: bool = True


def _intent(record: dict) -> str:
    """What the ruling asks, by the rule `checks_host.mode_for` applies: an
    intent this build never heard of reads as the weakest real one."""
    asked = record["check"].get("intent") or "warn"
    return asked if asked in checks_host.INTENTS else "record-only"


def _row(record: dict, host: str, mode: str, fold, dropped,
         inherited_from: str):
    """`fold` is what the window holds for this ruling and host, `dropped`
    what the counter holds of it; either may be None."""
    intent = _intent(record)
    fold = fold or checks.empty_fold()
    dropped = dropped or checks.empty_fold()
    since = {f"since_{name}": fold[name] + dropped[name] for name in _SUMMED}
    counted = fold["clean"] + fold["violation"] + fold["unresolved"]
    return RulingCheckRow(
        ruling_id=record["refutation_id"], host=host,
        lifecycle=record["check_lifecycle"], intent=intent, mode=mode,
        fired=fold["fired"], clean=fold["clean"], violation=fold["violation"],
        unresolved=fold["unresolved"], other=fold["fired"] - counted,
        denied=fold["denied"], last_fired=fold["last_ts"],
        inherited_from=inherited_from, **since)


def _targets(scope: checks.Scope) -> list:
    """`(record, inherited_from)` for every ruling that carries a check: this
    project's own in every lifecycle, in `ruling list` order, then a layer's
    in every lifecycle (a retired one keeps its firings, shown `disarmed`,
    as an own retired ruling does). A layer's copy yields to an ACTIVE own copy of the same id
    (#1102): a retired or proposed own copy must not hide the layer's armed
    one, and its own row still lists."""
    own = [record for record in refutations.ordered(scope.own.values())
           if isinstance(record.get("check"), dict)
           and record.get("check_lifecycle")]
    own_active = {rid for rid, record in scope.own.items()
                  if record.get("state") == "active"}
    out = [(record, "") for record in own]
    for record in scope.inherited:
        if (record["refutation_id"] in own_active
                or not isinstance(record.get("check"), dict)
                or not record.get("check_lifecycle")):
            continue
        out.append((record, str(record.get("inherited_from") or "")))
    return out


def _totals(log: Path):
    """The counter beside `log`, or None; one that cannot be read is a
    refusal, never zero rows."""
    try:
        return checks.read_totals(checks.totals_path(log))
    except checks.CounterFromNewerBuild as exc:
        raise RulingChecksUnreadable(
            "the ruling check counter was written by a newer daimon") from exc
    except (OSError, ValueError, RecursionError) as exc:
        raise RulingChecksUnreadable(
            "the ruling check counter cannot be read") from exc


def _fold_with_counter(log: Path, mine: set) -> tuple:
    """`(totals, folded, settled)`: the counter and the log fold that belong
    together; `folded` is None when there is no log.

    The trim cuts the log first and writes the counter second, so the counter
    is read BEFORE the log: what it holds had already left the file when the
    fold began, and a row is not counted on both sides. It is read again
    after, and a change means a trim ran in between, so the pair is read over.
    Still moving after the last try: that try's first counter stands, which
    keeps the counts a lower bound, and `settled` is False."""
    for _ in range(_COUNTER_READS):
        totals = _totals(log)
        try:
            folded = checks.fold_log(log, mine)
        except FileNotFoundError:
            folded = None
        if _totals(log) == totals:
            return totals, folded, True
    return totals, folded, False


def derive(project_dir=None, *, with_counter: bool = False) -> Derived:
    """The rows for `project_dir`, and the log's state. Raises
    `RulingChecksUnreadable` when a ruling ledger cannot be read; a log that
    cannot be read is reported as `log_state == "unreadable"` with zero
    counts and is the caller's to refuse or render.

    Without `with_counter` the `since_*` counts are the window's and the
    counter is never opened, so a view of the window cannot be changed or
    broken by it. With it, a counter that cannot be read raises
    `RulingChecksUnreadable`, and a host only the counter remembers gets its
    row."""
    try:
        scope = checks.ruling_scope(project_dir)
        targets = _targets(scope)
        mine = scope.ids()
    except Exception as exc:  # noqa: BLE001 - any failed read is unreadable
        raise RulingChecksUnreadable(
            "the ruling ledger cannot be read") from exc
    where = ""
    folded = None
    totals = None
    settled = True
    try:
        where = checks.log_path()
        if with_counter:
            totals, folded, settled = _fold_with_counter(Path(where), mine)
        else:
            folded = checks.fold_log(Path(where), mine)
        state = "read" if folded else "absent"
    except FileNotFoundError:
        state = "absent"
    except (OSError, UnicodeDecodeError, ValueError):
        state = "unreadable"
    rulings = folded.rulings if folded else {}
    dropped = totals.keys if totals else {}
    window_since = folded.window_since if folded else ""
    # The log's oldest stamp is where the last fold left it unless something
    # cut the file without folding (an older installed hook, a trim that died
    # between the cut and the count) or is cutting it now. An emptied or
    # removed log lost the rows that fold kept.
    lost = bool(totals and totals.kept_from
                and (not window_since or window_since > totals.kept_from))
    rows = []
    for record, inherited_from in targets:
        rid = record["refutation_id"]
        asked = _intent(record)
        for host, profile in checks_host.PROFILES.items():
            rows.append(_row(record, host, checks_host.mode_for(profile, asked),
                             rulings.get((rid, host)),
                             dropped.get((rid, host)), inherited_from))
        # Hosts the log or the counter names for this ruling that no profile
        # knows. Sorted, so the order is a function of the data and not of the
        # file.
        for host in sorted({h for (r, h) in (*rulings, *dropped)
                            if r == rid and h not in checks_host.PROFILES}):
            rows.append(_row(record, host, UNKNOWN_MODE,
                             rulings.get((rid, host)),
                             dropped.get((rid, host)), inherited_from))
    return Derived(state, where, window_since,
                   folded.hook_seen if folded else {}, tuple(rows),
                   (totals.since if totals else "") or window_since,
                   settled and not lost
                   and not (totals and totals.spilled))


@config.refuses_checkout("project_dir")
def read(project_dir=None) -> RulingChecks:
    """What each ruling's check did in `project_dir`, per ruling and host.

    Raises `RulingChecksUnreadable` when the firing log or a ruling ledger
    cannot be read, and `ProjectRefused` for a checkout the sealed posture
    refuses, never zero counts for either. The counter beside the log raises
    the same way when it exists and cannot be read. Counts are reported, not
    proven."""
    found = derive(project_dir, with_counter=True)
    if found.log_state == "unreadable":
        raise RulingChecksUnreadable("the firing log cannot be read")
    hooks = tuple(sorted((host, seen["last_ts"])
                         for host, seen in found.hook_seen.items()))
    return RulingChecks(found.log_state, found.window_since, found.rows, hooks,
                        found.counted_since, found.since_complete)
