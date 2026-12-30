"""#943: turning armed rulings into something a standalone hook can run.

The package half of the check contract, in two modules. `checks_runtime`
reads a manifest and a set of executable bodies without importing daimon;
`checks_sync` is what writes them, from the judged ledger, and it is the only
writer of `~/.daimon/checks/`.

This module is the ledger half of the family: it folds `logs/checks.jsonl`,
the firing log of armed checks, and runs a body once for `check try`. It
builds no derived artifact and reads no judged rows, so it imports nothing
above the ledger layer.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import NamedTuple

from . import authority, checks_runtime, config, refutations, storage


# ---- reading the firing log (#943 slice 5) --------------------------------

# The fold has one implementation, in the stdlib-only hook runtime: the trim
# folds dropped rows into the counter with it and this module folds the
# window with it, so the two cannot count one row two ways.
OUTCOMES = checks_runtime.OUTCOMES
empty_fold = checks_runtime.empty_fold
_absorb = checks_runtime.absorb


class Totals(NamedTuple):
    """The counter the trim keeps beside the firing log, as read: the folds
    of the rows the log's cap dropped, keyed `(ruling_id, host)`. `since` is
    the oldest stamp ever folded, `kept_from` the oldest stamp the last fold
    left in the log, `trims` how many folds there were. `spilled` is True when
    the keys are full and rows went to the overflow bucket, so a ruling's rows
    may be among them; with slots free, only rows that are not ruling-shaped
    land there."""

    since: str
    kept_from: str
    trims: int
    keys: dict
    spilled: bool


class CounterFromNewerBuild(ValueError):
    """The counter was written by a newer daimon: not corrupt, and not
    something this build can read."""


def totals_path(log: Path) -> Path:
    return log.with_name(checks_runtime.COUNTER_NAME)


def read_totals(path: Path) -> Totals | None:
    """The counter at `path`, or None when no trim has written one. Raises
    `CounterFromNewerBuild` for a later format, `ValueError` for bytes that
    are not a counter and `OSError` when it cannot be read: a counter that
    cannot be trusted is never an empty one."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    version = data.get("v") if isinstance(data, dict) else None
    if type(version) is int and version > checks_runtime.COUNTER_VERSION:
        raise CounterFromNewerBuild(f"counter format {version}")
    # The writer's own validation, so the two cannot disagree on what a
    # counter is.
    if not checks_runtime._counter_valid(data):
        raise ValueError("not a ruling check counter")
    keys = {}
    for key, fold in data["keys"].items():
        ruling_id, _, host = key.partition("|")
        keys[(ruling_id, host)] = fold
    spilled = (len(keys) >= checks_runtime.COUNTER_MAX_KEYS
               and data["overflow"]["fired"] > 0)
    return Totals(data["since"], data["kept_from"], data["trims"], keys,
                  spilled)


class FiringSummary(NamedTuple):
    """What the firing log says about THIS project, folded.

    `log_state` tells an absent log from an unreadable one from a read one,
    because the whole point of this surface is that silence is a state and
    not a synonym for clean.

    `rulings` is keyed by `(ruling_id, host)`: the per-host split is the only
    honest form, since a check's mode is a property of the host and one
    ruling can be enforcing on one and record-only on another. `hook_seen` is
    keyed by host alone and holds the project-level rows — the ones the hook
    writes with no ruling id at all, which prove it RAN without proving
    anything about a check.

    `totals` sums every host, because the CLI has no notion of which host it
    is on; `ruling checks` is where the split is rendered.

    `path` travels with the summary so a surface naming the log names the
    file this read actually opened, rather than resolving it a second time
    and risking the writer/reader split scar 0043 records.

    `window_since` is the oldest stamp still in the FILE, which is where
    every count here starts. The log is capped (#955), so a count over it is
    a count over a window, and a surface that called it lifetime would be
    reporting numbers the file cannot support. It is the whole file's oldest
    row and not this project's, because rows that belong to nobody here still
    hold the head of the log; the stamp is the only thing a foreign row
    contributes (scar 0055). Empty when the read found no stamped row at all,
    which is also what an absent and an unreadable log report."""

    log_state: str
    rulings: dict
    hook_seen: dict
    totals: dict
    path: str = ""
    window_since: str = ""

    def for_ruling(self, ruling_id: str) -> dict:
        """One ruling across every host, for the `ruling show` liveness line.
        `host` names the host that wrote the most recent row, which is the
        only host a single line can honestly attribute a last firing to."""
        fold = empty_fold()
        fold["host"] = ""
        for (rid, host), part in self.rulings.items():
            if rid != ruling_id:
                continue
            for key in ("fired", "clean", "violation", "unresolved", "denied"):
                fold[key] += part[key]
            if part["last_ts"] > fold["last_ts"]:
                fold["last_ts"] = part["last_ts"]
                fold["host"] = host
        return fold


def firing_summary(project_dir=None) -> FiringSummary:
    """Fold `~/.daimon/logs/checks.jsonl` for one project. Never raises.

    The log is GLOBAL and this is a rendering path, so every id that is not
    in this project's ledger is discarded here, before anything can print it
    (scar 0055: printing another bucket's record text writes that text into
    this project's checkpoint). The ledger read spans every state, not just
    active: retiring a ruling disarms its check, it does not un-fire what
    already ran.

    Read through `config.log_dir()`, which `checks_runtime.log_dir()` is a
    quirk-faithful mirror of (scar 0043). Resolving the path any other way
    reads an empty directory while the same command reports checks armed.
    """
    try:
        return _firing_summary(project_dir)
    except Exception:  # noqa: BLE001 — a reporting read never takes a caller down
        # The path resolution may be exactly what failed, so the guard must
        # not depend on it: a raise in here defeats the whole promise.
        try:
            where = log_path()
        except Exception:  # noqa: BLE001
            where = ""
        return FiringSummary("unreadable", {}, {}, empty_fold(), where)


def log_path() -> str:
    return str(config.log_dir() / checks_runtime.FIRING_LOG_NAME)


class Scope(NamedTuple):
    """The rulings a firing may be attributed to, from this project's ledger.

    `own` is every ruling of the project's own ledger, in every state, by id;
    `inherited` is every ruling with a check that a layer above holds, in any
    state (`inherited_from` set, `check_lifecycle` says armed, disarmed or
    proposed), own-wins not applied. Both come from raising reads."""

    own: dict
    inherited: list

    def ids(self) -> set:
        """The ids whose firings fold into this project: all its own, plus a
        layer's ruling that carries a check, in any state (#1095: an active
        one arms here too, so a firing it logs has to count here, and a
        retired one keeps the firings it logged before it was retired)."""
        return (set(self.own)
                | {str(record.get("refutation_id") or "")
                   for record in self.inherited
                   if isinstance(record.get("check"), dict)})


def ruling_scope(project_dir) -> Scope:
    """Read this project's ruling ledger and its layers, ONCE, and raise when
    either cannot be vouched for. A read that cannot be trusted must not
    become "this project has no rulings", which folds every firing away as
    foreign (#1132 PR 10a): the caller decides what an unreadable ledger
    reports, this never answers for it with an empty set."""
    got = refutations.read_events(project_dir)
    if got.unscannable:
        raise OSError(f"the ruling ledger cannot be read: {got.unscannable}")
    own = {str(record.get("refutation_id") or ""): record
           for record in refutations.fold(got.rows).values()
           if record.get("polarity") == "ruling"}
    return Scope(own, refutations.inherited_checked_strict(project_dir))


class LogFold(NamedTuple):
    """One pass over the firing log: the folds and where the window starts."""

    rulings: dict
    hook_seen: dict
    totals: dict
    window_since: str


def fold_log(path: Path, mine: set) -> LogFold:
    """Fold the firing log at `path` for the ids in `mine`. Raises `OSError`
    or `UnicodeDecodeError` when the file cannot be read; malformed lines are
    skipped, never fatal.

    STREAMED, one line at a time, single pass. `daimon status` folds this on
    every run, and reading it whole held the entire file in memory: 150 MB
    resident on a 34 MB log. Nothing here needs two passes or random access.
    Not on jsonl.read: it loads the whole file, and this fold streams."""
    rulings: dict = {}
    hook_seen: dict = {}
    totals = empty_fold()
    # Mutable because the oldest stamp is not known until the pass ends.
    window = {"since": ""}
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            _fold_line(line, mine, rulings, hook_seen, totals, window)
    return LogFold(rulings, hook_seen, totals, window["since"])


def _firing_summary(project_dir) -> FiringSummary:
    where = log_path()
    path = Path(where)
    if storage.presence(path) is storage.Presence.ABSENT:
        return FiringSummary("absent", {}, {}, empty_fold(), where)
    try:
        # #1095: a layer's active check arms here too (`sync_layers`, and
        # `armed_for` matches this project by path prefix), so its firings
        # fold into THIS project's counts or `status`/`stats` read a gate
        # that fires on every action as one that has never fired.
        mine = ruling_scope(project_dir).ids()
        folded = fold_log(path, mine)
    except Exception:  # noqa: BLE001 - any failed read is unreadable, never empty
        return FiringSummary("unreadable", {}, {}, empty_fold(), where)
    return FiringSummary("read", folded.rulings, folded.hook_seen,
                         folded.totals, where, folded.window_since)


def _fold_line(line, mine: set, rulings: dict, hook_seen: dict,
               totals: dict, window: dict) -> None:
    """One row into the fold. Malformed lines never sink the read."""
    try:
        row = json.loads(line)
    except (ValueError, TypeError):
        return
    if isinstance(row, dict):
        ruling_id = str(row.get("ruling_id") or "")
        host = str(row.get("host") or "")
        stamp = str(row.get("ts") or "")
        # Every row the read can see, including the ones this project never
        # gets to count: the window is where the FILE starts. An unstamped
        # row is skipped rather than taken as the oldest, since "" sorts
        # before every real stamp and would report a window starting nowhere.
        if stamp and (not window["since"] or stamp < window["since"]):
            window["since"] = stamp
        if not ruling_id:
            # Scar 0042: the empty id is a VALUE — the hook writes it for
            # no-manifest, manifest-unreadable and no-match. It proves the
            # hook ran and says nothing about any check, so it is counted
            # per host and never attributed to a ruling.
            # MACHINE-wide, and labelled so. The row shape carries no cwd
            # and no project (spec 3.4), so this fold cannot be scoped and a
            # caller must not present it as one project's liveness.
            seen = hook_seen.setdefault(
                host, {"rows": 0, "scope": "machine", "last_ts": ""})
            seen["rows"] += 1
            if stamp > seen["last_ts"]:
                seen["last_ts"] = stamp
        elif ruling_id in mine:
            _absorb(rulings.setdefault((ruling_id, host), empty_fold()), row)
            _absorb(totals, row)


def try_run(ruling_id: str, command: str, *, channel: str, cwd=None,
            project_dir=None, proposed: bool = False):
    """Run one ruling's check against a command, without arming anything.

    Human-only, and enforced HERE rather than only at the CLI: this is the
    one verb in the family that EXECUTES a body, and `ui` and `signed` reach
    it directly. A dry run of a candidate is the whole point of the verb —
    docs tell an author to try a body before a human arms it — so a body no
    human has confirmed does run, which is exactly why the caller has to be
    a human.

    Writes nothing. Not the firing log (a rehearsal counted as a firing
    makes the liveness surface report a check that never guarded an action),
    not the manifest, and not a body under ~/.daimon/checks, where the hook
    could not tell it from an armed one."""
    if authority.of_channel("refutations", channel) != "human":
        raise refutations.RefutationError(
            "a dry run executes the check body, so it requires a human "
            f"channel; this call arrived through {channel!r}")
    # #1095: resolved across the merged view, own bucket first, so a dry
    # run against a check inherited from a layer above this project does
    # not read "unknown ruling" the way a bare `refutations.get` would.
    record, _inherited_from = refutations.resolve_ruling(
        ruling_id, project_dir=project_dir)
    if record is None:
        raise refutations.RefutationError(f"unknown ruling: {ruling_id}")
    if record.get("polarity") != "ruling":
        raise refutations.RefutationError(
            f"{ruling_id} is a refutation; only a ruling carries a check")
    if proposed:
        check = (record.get("revision_proposed") or {}).get("check")
        if not isinstance(check, dict):
            raise refutations.RefutationError(
                f"{ruling_id} has no proposed check; drop --proposed to run "
                "the one it carries")
    else:
        check = record.get("check")
        if not isinstance(check, dict):
            raise refutations.RefutationError(
                f"{ruling_id} carries no check")
    body = str(check.get("body") or "")

    workdir = tempfile.mkdtemp(prefix="daimon-check-try-")
    try:
        path = Path(workdir) / "check.sh"
        path.write_text(body, encoding="utf-8")
        os.chmod(path, 0o500)
        subject = checks_runtime.resolve(command, cwd or os.getcwd())
        if isinstance(subject, checks_runtime.Unresolved):
            return checks_runtime.Outcome(
                "unresolved", subject.cause, subject.reason, -1, 0)
        try:
            # The stored sha256 goes along, so the dry run exercises the same
            # re-hash the armed path does instead of a shortcut around it.
            return checks_runtime.run(
                {"ruling_id": ruling_id,
                 "sha256": str(check.get("sha256") or ""),
                 "body_path": str(path)},
                subject, cwd=cwd or os.getcwd(),
                timeout=config.check_timeout())
        finally:
            checks_runtime.discard(subject)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
