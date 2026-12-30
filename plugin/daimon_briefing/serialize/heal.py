"""The heal plan core and the machine-wide heal lock (#1179, design D7, D11, D12).

One notion of "healable" for `status`, the single `daimon heal` and the serial
`daimon heal --all` runner: `plan_all` classifies serialize.log with the same
`ledger._compute_outstanding` and answers every healable target in scope,
newest first, plus the failures it cannot repair, each with a stable code.
`_heal_plan`, the single heal's dict, is written over this plan.

This module is pure planning, one lock and the launcher (#1179 PR 4, D8). It
never runs a serialize itself: the loop that does lives in `cli/serialize.py`,
because it reaches the serialize runner and the retry marker through the cli
namespace (tests replace both there) and a ledger-layer module may not import
an entry module. `launch` starts that loop as a detached child process, and
`child_env` is what the child is allowed to see.
"""

import os
import subprocess
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from typing import NamedTuple

from .. import config, jsonl, ledger

LOCK_NAME = ".heal.lock"

_NEWER_TOOK_THE_RUN = "newer failure took this run — re-run 'daimon heal' to reach it"


class HealTarget(NamedTuple):
    """One session `heal` can repair. The first six fields are the host-facing
    shape (section 3.2 of the design); `project`, `line` and `age_str` are what
    the runner needs to start the serialize and word its output, and a host
    facing type is free to drop them."""

    session_id: str
    project_slug: str | None
    transcript: str
    kind: str          # "error" | "hung"
    age: int | None
    retried: bool
    project: str | None = None   # the spawn line's cwd, where the checkpoint is routed
    line: str | None = None      # the failed result line, the retry marker's `prior`
    age_str: str = ""


class HealSkip(NamedTuple):
    session_id: str
    reason: str   # "retry-exhausted" | "unrecoverable" | "hung" | "admission-refused" | "repairing" | "project-unknown" | "import"
    detail: str   # the human wording `daimon heal` prints
    age_str: str = ""


class HealPlan(NamedTuple):
    targets: tuple   # tuple[HealTarget, ...], newest first, every healable in scope
    skipped: tuple   # tuple[HealSkip, ...]
    notes: tuple
    order: tuple = ()  # every in-scope session id in classifier order (the legacy dict's skip order)


class HealReport(NamedTuple):
    """What `api.heal_all` did. `status` is one of "started" (a detached child
    was launched), "completed" (`wait=True` and the child ended), "nothing-to-heal",
    "already-running" (another heal holds the lock) or "launch-failed".
    `outcomes` holds one `SerializeRow` per target and only after a
    `wait=True` run."""

    status: str
    targets: tuple
    skipped: tuple
    outcomes: tuple
    notes: tuple


def _skip_detail(f: dict) -> str:
    if f["class"] == "admission-refused":
        return f"admission refused: events.jsonl is {f['state']}; {f['hint']}"
    if f["class"] == "repairing":
        hb = f.get("heartbeat_age")
        return ("repair already running "
                + (f"(heartbeat {int(hb)}s ago)" if hb is not None else "(starting)"))
    return ledger._HEAL_SKIP_REASON.get(f["class"], "not auto-repairable")


def _presumed_dead_predicate(slug, before, now):
    """The classifier's `presumed_dead(sid, entry)` for one scoped project, or
    None when the host asserted nothing (D11).

    A session is presumed dead only when ALL of these hold: it belongs to the
    scoped project (its stamp's content equals the slug; an unattributed stamp
    or no stamp falls back to the spawn cwd), its latest spawn line is older
    than `before`, and no stamp was touched at or after `before`. A session
    attributable to neither is never presumed dead. An unreadable heartbeat dir
    proves no life, so it presumes nothing alive."""
    if not slug or before is None:
        return None
    index: dict | None = None

    def dead(sid, entry) -> bool:
        nonlocal index
        spawn_ts = entry.get("spawn_ts")
        if spawn_ts is None or spawn_ts >= before:
            return False
        if index is None:
            try:
                index = ledger.heartbeat_index(now)
            except OSError:
                index = {}
        beat = index.get(ledger._session_key(sid))
        if beat is not None and now - beat.age >= before:
            return False
        owner = (beat.project_slug if beat is not None and beat.project_slug
                 else ledger._slug_of(entry.get("project")))
        return owner == slug
    return dead


def plan_all(text: str, now: float, *, force: bool = False,
             slug: str | None = None, sessions: Iterable[str] | None = None,
             attempted: frozenset | set = frozenset(),
             presumed_dead_before: float | None = None) -> HealPlan:
    """Every healable target in scope, newest first. Pure: `now` is injected.

    Scope: `slug` keeps the failures whose spawn cwd is that project, `sessions`
    keeps the named ones (each id through the canonical `_session_key`, so a
    Codex rollout stem names its bare-id session), both narrow together, and
    neither is machine-wide. A failure out of scope is neither a target nor a
    skip. `attempted` is the runner's set for this run: those sessions are
    gone from the plan, which is what stops `force` (it ignores the retry
    marker) from healing one session forever. `presumed_dead_before` needs a
    `slug` and is ignored without one.

    Every healable item the classifier yields (`kind` error or hung) carries
    `kind`, `age` and `retried`; they are read as required keys so a producer
    that drops one fails here instead of defaulting to a wrong answer."""
    presumed = _presumed_dead_predicate(slug, presumed_dead_before, now)
    if presumed is None:
        outstanding = ledger._compute_outstanding(text, now, force=force)
    else:
        outstanding = ledger._scan_outstanding(
            text, now, force=force, presumed_dead=presumed)
    wanted = ({ledger._session_key(s) for s in sessions}
              if sessions is not None else None)
    kept = [f for f in outstanding
            if f["sid"] not in attempted
            and (wanted is None or f["sid"] in wanted)
            and (not slug or ledger._slug_of(f["project"]) == slug)]
    targets = tuple(
        HealTarget(f["sid"], ledger._slug_of(f["project"]) or None,
                   f["transcript"], f["kind"], f["age"], f["retried"],
                   f["project"], f["line"], f["age_str"])
        for f in kept if f["class"] == "healable")
    skipped = tuple(
        HealSkip(f["sid"], f["class"], _skip_detail(f), f["age_str"])
        for f in kept if f["class"] != "healable")
    return HealPlan(targets, skipped, (), tuple(f["sid"] for f in kept))


def _heal_plan(text, now, force=False) -> dict:
    """Decide what `heal` will repair and why. Pure — `now` injected. Reuses the
    SAME _compute_outstanding source as status, through `plan_all`, so
    status, the single heal and `heal --all` agree on what is healable.
    target = the newest `healable` (already gauntlet-vetted); every other outstanding
    failure lands in `skipped` with a reason; `note` is the headline when there is no
    target. `force` (#15) is forwarded to _compute_outstanding — the classifier does
    the actual retry-exhausted-to-healable promotion, so this layer needs no
    special-casing beyond passing the flag through."""
    plan = plan_all(text, now, force=force)
    target = None
    first = None
    if plan.targets:
        t = plan.targets[0]  # newest-first
        first = t.session_id
        target = {"sid": t.session_id, "transcript": t.transcript,
                  "project": t.project, "age_str": t.age_str, "line": t.line}

    queued = {t.session_id: t for t in plan.targets[1:]}
    refused = {s.session_id: s for s in plan.skipped}
    skipped = []
    for sid in plan.order:  # the classifier's order, as before
        if sid == first:
            continue
        if sid in queued:
            skipped.append({"sid": sid, "age_str": queued[sid].age_str,
                            "reason": _NEWER_TOOK_THE_RUN})
        else:
            skipped.append({"sid": sid, "age_str": refused[sid].age_str,
                            "reason": refused[sid].detail})

    if target is not None:
        note = ""
    elif not plan.order:
        note = ("nothing to heal — no serialize activity logged"
                if not text.strip() else "nothing to heal — no outstanding failures")
    else:
        n = len(skipped)
        note = f"nothing to heal — {n} failure{'s' if n != 1 else ''} can't be auto-repaired:"
    return {"target": target, "skipped": skipped, "note": note}


@contextmanager
def try_lock() -> Iterator[bool]:
    """The machine-wide heal lock (D12): one non-blocking lock on
    `<log dir>/.heal.lock`, taken through `jsonl`'s one platform primitive
    (flock on POSIX, msvcrt on Windows). Yields True when this process may
    heal and False when another heal holds it, so the caller exits 0 instead
    of piling a second runner onto the same backend. Released on every exit, including a raise,
    and by the OS if the holder dies.

    Fail-open like `jsonl.dir_lock`: no lock primitive, an unwritable log
    dir or any lock error other than contention yields True, which is exactly
    the pre-lock behavior (the per-session `repairing` guard still stops one
    session healing twice). The sidecar is opened with the builtin `open`,
    never `Path.open`: it carries no content."""
    if not jsonl.locking_available():
        yield True
        return
    fh = None
    held = True
    try:
        d = config.log_dir()
        d.mkdir(parents=True, exist_ok=True)
        fh = open(d / LOCK_NAME, "a+")
        try:
            jsonl.lock_fd(fh.fileno())
        except BlockingIOError:
            held = False
    except OSError:
        pass
    try:
        yield held
    finally:
        if fh is not None:
            try:
                if held:
                    jsonl.unlock_fd(fh.fileno())
                fh.close()
            except OSError:
                pass


def child_env(base: Mapping[str, str] | None = None, *,
              settings: Mapping[str, str] | None = None) -> dict:
    """The environment of a launched `daimon heal --all` child (D8).

    The invariant: the child runs with exactly the configuration its parent
    uses. So the env is a COPY of `base` (default the process env) that no name
    is ever dropped from: the kill switch, the LLM backend and key, the recall
    and team paths all reach the child, as they do the session-start heal
    (`_daimon_hook_lib.project_env` copies and overwrites the same way).

    Then two things are written over the copy. `settings`, the mapping of a
    settings override (D22, the sandbox of PR 5), replaces any name it holds.
    And `DAIMON_CHECKPOINT_DIR` and `DAIMON_LOG_DIR` are set to the EFFECTIVE
    dirs, which win over both: a ContextVar override
    (`config.checkpoint_dir_override`) does not cross a process boundary, so
    the child would otherwise read whichever store the env names, not the one
    the caller is looking at. Outside an override those two equal what the
    child would have resolved on its own.

    `settings` given (even empty) means the parent runs under a settings
    override, where its effective DAIMON_* configuration is the mapping ALONE.
    The invariant is about the effective configuration, so the copy then drops
    every DAIMON_* name of `base` the mapping does not hold, and the child's
    env file is pointed at the null device, even when the mapping names one:
    the parent reads no env file under an override, so the child must not
    either."""
    env = dict(os.environ if base is None else base)
    if settings is not None:
        env = {k: v for k, v in env.items() if not k.startswith("DAIMON_")}
        env.update(settings)
        env["DAIMON_ENV_FILE"] = os.devnull
    env["DAIMON_CHECKPOINT_DIR"] = str(config.checkpoint_dir())
    env["DAIMON_LOG_DIR"] = str(config.log_dir())
    return env


def launch(argv: list, env: Mapping[str, str], *, wait: bool = False) -> int | None:
    """Start `argv` as the heal child, detached like the hook lib's
    `spawn_heal` (`start_new_session=True`: it survives its parent, and a
    signal to the parent's group does not reach it), with stdio on /dev/null.
    `wait=False` returns None at once; `wait=True` blocks until the child ends
    and returns its exit code. Raises OSError when the process cannot start,
    for the caller (`api.heal_all`) to turn into a `launch-failed` report."""
    proc = subprocess.Popen(
        argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, start_new_session=True, env=dict(env))
    return proc.wait() if wait else None
