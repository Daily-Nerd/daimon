"""Checkpoint store: pure file ops over DAIMON_CHECKPOINT_DIR.

Layout:
    <dir>/<session_id>.json          one checkpoint per session (flat, all projects)
    <dir>/latest.json                global pointer: most recent SESSION (by the
                                     `created` stamp), ANY project — a write whose
                                     session is older than the pointer's is a
                                     blocked regression (#123), not a new latest
    <dir>/<project-slug>/latest.json per-project pointer: most recent session for
                                     that project (slug = cwd munged Claude Code
                                     style, e.g. /Users/x/proj -> -Users-x-proj)

Reads prefer the per-project pointer and fall back to the global one, so a
session in project B can never hijack project A's briefing — but existing
single-project installs keep working off the global pointer unchanged.

Writes are atomic (temp file + os.replace) so a crash mid-write never leaves a
torn checkpoint or an inconsistent latest pointer.

Per-session files would otherwise accumulate one-per-session forever (#92), so a
successful write opportunistically GCs the flat dir down to the newest
DAIMON_CHECKPOINT_KEEP checkpoints (default 100, 0 = keep forever), never pruning
one a live pointer still references. The default is generous on purpose so #33's
merged checkpoint history keeps a deep well of files to reconstruct from.
"""

import dataclasses
import enum
import errno
import json
import logging
import os
import re
import secrets
import shutil
import stat
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

from . import (authority, clock, config, hostgit, identity, jsonl, normalize,
               policy, receipts, redact, schema, scope, serializer, surfaces, teamproject)
from .surfaces import Writer

log = logging.getLogger("daimon_briefing")

_LATEST = "latest.json"
# Rotation pointers, not per-session checkpoints. Anything else ending in .json in
# the flat store dir is a <session_id>.json checkpoint eligible for GC (#92).
_POINTER_RE = re.compile(r"^(?:latest|prev-\d+)\.json$")


def project_slug(project_dir) -> str | None:
    """Filesystem-safe slug for a project working directory, or None if unknown.

    THE RULE, stated exactly: every char that is not a Python `\\w` char or '-'
    becomes '-'. Python's `\\w` is Unicode-aware, so underscores, accented
    letters and non-Latin scripts all survive; slashes, dots and spaces fold.
    The result can never contain a path separator, so it cannot escape the
    checkpoint dir.

    One exception: under SEALED posture a project root the host declared
    (`hostgit.declare`) maps to the slug the host stated.

    This is NOT the same scheme the Claude CLI uses for `~/.claude/projects`,
    which the docstring claimed until #884. The two agree on slashes, dots and
    spaces and disagree on underscores: daimon keeps `_`, the CLI folds it.
    Measured, not inferred: 0 of 711 directories under `~/.claude/projects` on
    the machine this was written on contain an underscore, and 19 of them carry
    a doubled hyphen of the form `...-daimon-cli--2y36i7g`. `mkdtemp` draws its
    suffix from `[a-z0-9_]` and can never emit '-', so a `--` there can only be
    a folded `_`. Unicode is a second, untested divergence in the same
    direction: `-a-café` and `-a-日本` survive here whatever the CLI does.

    DO NOT "fix" the divergence by folding '_' to match. This function names
    checkpoint BUCKET directories, so re-slugging any project path containing
    an underscore orphans that bucket: no error, no migration, the prior
    history simply stops being found. Two slugs is the correct end state, not
    one. The CLI's locates a transcript directory, this one locates a
    checkpoint bucket, and they are different functions that happen to agree
    on most inputs.

    Nothing here joins on the CLI's slug. `provenance.py` takes
    `transcript_path` from the host and tests containment, or globs
    `*/*.jsonl`; it never computes a CLI slug and compares. The divergence is
    therefore a documentation defect rather than a live one, which is why #884
    changed only this text.
    """
    return location_slug(project_dir)


def location_slug(path) -> str | None:
    """The pure LOCATION seed: the slug of a path string, or None if unknown.

    No filesystem, no git (#913). Under SEALED a root the host declared maps to
    the slug the host stated. Callers that need a seed and nothing else
    (`daimon slug`, the pre-0.42.0 rule, the importer's host-directory guess)
    call this by name. Text that is not a project location (author names,
    remote URLs, stamps) goes through `scope.segment` instead."""
    if not path:
        return None
    s = str(path).strip()
    if not s:
        return None
    # A host that declared this root (SEALED) named its bucket itself; the
    # slug is already a fixed point of the rule below, so it stays idempotent.
    return hostgit.declared_slug(s) or scope.segment(s)


def stamp_slugs(slug) -> frozenset:
    """Every `project_slug` stamp that still names the project `slug`: the slug
    itself plus the buckets merged into it (`buckets.aliases_for`).

    Signed session files are never rewritten, so a file written under a bucket
    that was later merged away keeps the old stamp for good. A reader that
    decides membership by comparing the stamp to the project's slug asks this,
    not `==`. With no alias rows it is `{slug}`, so such a reader answers
    exactly as `==` did. A falsy slug has no aliases and keeps its own value,
    which preserves the "unknown project" comparisons readers already make."""
    from . import buckets  # local: buckets imports this module
    return frozenset({slug}) | buckets.aliases_for(slug)


def stamp_matches(stamp, slug) -> bool:
    """Whether one `project_slug` stamp names the project `slug`. The single
    comparison for a reader that checks a stamp or two; a reader walking many
    files asks `stamp_slugs(slug)` once and tests membership. `==` is tried
    first so the common case (the stamp IS the slug) never reads the alias
    rows."""
    return stamp == slug or (bool(slug) and stamp in stamp_slugs(slug))


def _own_author_dir() -> str:
    """The author's own directory name in a team mirror: the same identity
    `_dual_write_team` writes and `scrub_team_copies` walks."""
    return scope.segment(config.author()) or "unknown"


surfaces.register_own_author(_own_author_dir)


def _resolved(project_dir):
    """The project directory this store will actually address (#954).

    `project_slug` above is a pure character transform and stays one: it must
    answer for a path daimon has never seen, with no filesystem and no git
    access, because `daimon slug` pins exactly that (#913). Resolution is a
    different question — WHICH directory does this value name — and #948 gave
    it one answer in `config.resolve_project_dir`: absolute, symlinks
    collapsed, normalized to the git toplevel, with a bucket slug passing
    through untouched.

    Before #954 only the ledgers and the CLI asked it. `write_checkpoint` and
    the pointer reads slugged the literal path, so an in-process host calling
    from `<repo>/plugin` wrote its checkpoint to a `-repo-plugin` bucket and
    the ruling it ratified in the same process to `-repo`. Two buckets, no
    error, and nothing shipped hit it only because the hooks and the CLI both
    resolve before they reach here.

    Called at the PUBLIC entry points, once each, never inside a per-file loop:
    `resolve_project_root` memoizes the git fork but `Path.resolve` still
    reaches the filesystem on every call. store.py owns no subprocess code and
    this does not change that — the git dependency lives in config, which is
    where the resolution policy lives (scar 0).

    A `BucketRef` is already resolved and claimed: it passes through as itself,
    so the ref (and the bucket it carries) survives every layer below.
    """
    if isinstance(project_dir, identity.BucketRef):
        return project_dir
    return config.resolve_project_dir(project_dir)


def bucket_of(x) -> str | None:
    """THE owner of a bucket name: the directory name under the checkpoint root
    that `x` belongs to, or None when the project is unknown.

    `x` is already resolved: a `BucketRef` (answers its claimed `.slug`), a
    resolved directory, or a bucket slug (passes through, the transform is
    idempotent). No git, no resolution happens here, so a site that names a
    literal subdirectory keeps naming exactly that one.

    Every site that names a bucket, a bucket path or a stamp asks THIS, never
    `project_slug` on a location (a census test pins it). Today the answer for
    a path is `project_slug`'s; the day identity stops being a function of
    location, this is the one function that changes."""
    if isinstance(x, identity.BucketRef):
        return x.slug
    if x and os.path.isabs(str(x).strip()):
        return identity.bucket_for(str(x).strip())
    return project_slug(x)


def project_bucket(project_dir) -> str | None:
    """The bucket directory name this store will use for `project_dir`, or None
    when the project is unknown.

    The host-facing way to CHECK before writing (#954). `project_slug` answers
    for the literal string; this answers for the resolved directory, which is
    what every read and write below actually addresses. A host that wants the
    two to agree hands this value, or the resolved directory from
    `config.resolve_project_dir`, to whatever else it calls."""
    return bucket_of(_resolved(project_dir))


def bucket_dir(x) -> Path | None:
    """The bucket directory of `x` (a ref, a resolved directory or a slug), or
    None when the project is unknown. The one place a bucket path is joined
    from a name, so the name and the path cannot come from two derivations."""
    slug = bucket_of(x)
    return config.checkpoint_dir() / slug if slug else None


_BUCKET_ROOT_NAME = "root"
_LEDGER_CENSUS_NAME = ".ledger-census"  # #1132: see ledger_census.record_marker
# Evidence anchors for a bucket (origin, root commit, folder, old roots). Named
# WITHOUT a `.json` suffix on purpose: `_plaintext_surfaces`, `project_surfaces`,
# the recall fingerprint and index scan, and the privacy audit each read every
# `*.json` in a bucket directory as a plaintext checkpoint, so a JSON document
# of another kind under that suffix is walked by all of them. Like `root` and
# `.ledger-census`, this one is invisible to those walks by construction.
_IDENTITY_NAME = "identity"


def create_exclusive(path: Path, text: str) -> bool:
    """Create `path` holding `text` unless anything is already there. True
    when THIS call created it, False when something was. Raises OSError.

    The text is written whole to a private staging file and then LINKED into
    place, which fails when `path` exists, so two creators cannot both win and
    the file is never visible half-written. A filesystem without hard links
    (exFAT, some network and FUSE mounts) answers the link with an OSError
    other than "exists"; there the final path is created with `O_EXCL`
    instead, which is still exclusive and is at worst visible empty for an
    instant (an empty `root` counts as unstamped)."""
    staging = path.with_name(f"{path.name}.{secrets.token_hex(6)}.tmp")
    data = text.encode("utf-8")
    fd = os.open(staging, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    try:
        try:
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        try:
            os.link(staging, path)
            return True
        except FileExistsError:
            return False
        except OSError:
            pass  # no hard links here: fall back to the exclusive create
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            return False
        try:
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        return True
    finally:
        try:
            os.unlink(staging)
        except OSError:
            pass


def stamp_root(bucket: Path, location: str) -> bool:
    """Record `location` as the root of `bucket` unless the bucket already
    has a non-empty one. True when THIS call wrote it, False when another
    writer's record stands (first writer wins, #1092).

    The create is `create_exclusive`, so two writers racing on a fresh bucket
    cannot both believe they stamped it. An EMPTY `root` (a crash, or an
    older daimon) counts as unstamped and is claimed under the bucket's
    directory lock: the first claimant replaces it, the next finds it
    non-empty. Raises OSError; `record_bucket_root` owns the never-fatal
    contract."""
    path = Path(bucket) / _BUCKET_ROOT_NAME
    text = f"{location}\n"
    if create_exclusive(path, text):
        return True
    with jsonl.dir_lock(Path(bucket)):
        try:
            if path.read_text(encoding="utf-8").strip():
                return False
        except OSError:
            return False
        _atomic_write(path, text)
        return True


def record_bucket_root(project_dir) -> None:
    """Make sure the bucket for `project_dir` exists and records the directory
    that FIRST wrote to it (#1092), so a later reader can ask "does this bucket
    really belong to this directory" instead of trusting slug existence alone.

    Since 4b this is `identity.claim`, the one place a bucket is born or
    stamped: a location nothing is bound to is born under its seed, or under a
    suffixed name when another location holds the seed, with its root inside
    before the bucket is visible. First writer wins: a root is never
    overwritten. A root record names an ABSOLUTE directory or is not written:
    a slug handed in by `--slug` routing names no directory.

    Never fatal for a filesystem that cannot be written (a bookkeeping record
    must never fail the write it rides along with); silent under the kill
    switch. `BucketClaimFailed` is NOT swallowed: it means every name is held."""
    if config.is_disabled():
        return
    try:
        identity.claim(project_dir)
    except OSError:
        pass


def make_bucket(slug: str, location: str) -> Path:
    """Create the bucket NAMED `slug` and record `location` as its root unless it
    already has one. For the verbs that name the bucket themselves (`migrate`
    folding a legacy bucket into the rule's name): they must not ask the
    resolver, which may answer another bucket for `location`. Raises OSError."""
    bucket = config.checkpoint_dir() / slug
    bucket.mkdir(parents=True, exist_ok=True)
    stamp_root(bucket, location)
    return bucket


def ensure_bucket(project_dir) -> Path | None:
    """The ONE owner of "create a bucket" (#1337): make the bucket directory
    for `project_dir` and stamp its root record, together, so a bucket never
    exists without the record that says which directory it belongs to. Every
    ledger writer calls this instead of `mkdir` on a bucket path; a census
    test fails when a module outside this one makes a directory unlisted.

    A writer hands in the `BucketRef` it claimed at its entry
    (`identity.claim`) and this only VERIFIES it: the bucket must not record
    another location (`identity.BucketMismatch` otherwise, never an `OSError`),
    and the directory exists. Anything else (a raw directory or slug from an
    in-process caller that never claimed) is claimed here first, so the
    result is the same either way.

    Returns the bucket directory, or None when the project is unknown. A
    filesystem failure creating the directory raises OSError, which each
    writer already handles as its own best-effort contract; the stamp itself
    is never fatal (`record_bucket_root`; the claim does not raise `OSError`
    either, a store it cannot write is this function's own `mkdir` failing).

    The slug-routed case is decided here, once: a `--slug` verb hands in a
    bucket name, not a directory. The bucket is created and written normally,
    and NO root is stamped, because a root record names an absolute directory
    and the slug text is not one. The bucket stays unstamped until a write
    that knows its directory lands, and first writer wins from there."""
    ref = identity.claim(project_dir)  # #1092: first writer wins the root
    if ref is None:
        return None
    identity.verify(ref)
    bucket = config.checkpoint_dir() / ref.slug
    bucket.mkdir(parents=True, exist_ok=True)
    return bucket


def _record_ledger_census(slug: str, *, force: bool = False) -> None:
    """Run the ledger census once for a bucket and stamp the result (#1132).
    `force` re-stamps an existing marker: `daimon ledger repair` does, so
    `status` reads the repaired state.

    Best-effort in the strictest sense: any failure, from the census or the
    marker write, is logged at debug and dropped. It runs inside
    `write_checkpoint` before the pointer is written, so no failure here may
    fail or change that write. A failure leaves no marker, so the next write
    retries."""
    if config.is_disabled():
        return
    try:
        from . import ledger_census  # local: census imports this module
        ledger_census.record_marker(slug, force=force)
    except Exception:
        log.debug("ledger census marker failed", exc_info=True)


def bucket_root(project_dir_or_slug) -> str | None:
    """The directory `record_bucket_root` stamped onto this bucket, or None
    when the bucket carries no record (never written to, or a legacy bucket
    that predates #1092) or the file cannot be read.

    Takes either a project directory OR a bucket slug directly, with no
    resolution through `config.resolve_project_dir` here, deliberately: a
    caller (e.g. `config.layer_scopes`) that already holds a raw realpath'd
    ancestor must be able to ask this question about that EXACT directory
    without the git-toplevel walk collapsing it into a different bucket.
    `project_slug` is idempotent on a slug it is handed, the same contract
    every slug-accepting reader in this module already relies on."""
    bucket = bucket_dir(project_dir_or_slug)
    if bucket is None:
        return None
    root_path = bucket / _BUCKET_ROOT_NAME
    try:
        text = root_path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text or None


def root_below(child, parent) -> bool:
    """Whether `child` is `parent` or lies below it, separator-bounded and
    `normcase`-compared like `root_eq`. One implementation (`hostgit.below`,
    which `store` cannot be imported by); the only containment test for live
    realpath'd roots, so layer containment and the sealed-git ceiling cannot
    disagree about case."""
    return hostgit.below(str(child), str(parent))


def root_eq(a, b) -> bool:
    """Whether two recorded or resolved locations name the same directory.

    Equality of `normcase` strings, nothing more: a stored root was realpath'd
    when it was written, so only a live location needs resolving, once, by its
    caller, and no recorded root is ever stat'd here (a dead mount must not
    hang a comparison)."""
    return bool(a) and bool(b) and os.path.normcase(str(a)) == \
        os.path.normcase(str(b))


def bucket_roots() -> dict[str, str]:
    """{bucket name: recorded root} for every bucket that has a non-empty
    `root`, in one pass over the bucket directories. Pure file-ops, never
    raises. A bucket with an empty or unreadable record is unstamped and
    absent here."""
    out: dict[str, str] = {}
    for child in bucket_dirs().buckets:
        root = bucket_root(child.name)
        if root:
            out[child.name] = root
    return out


def buckets_under(layer_dir) -> list:
    """Every bucket under `config.checkpoint_dir()` whose stamped root
    (`bucket_root`) is strictly below `layer_dir`, realpath'd, separator-
    bounded (#1094) — the read a layer's own write-time ceremony needs to
    enumerate the projects it would render into.

    A bucket with NO root record is a legacy bucket and is never a
    descendant here: `layer_scopes` accepts an unstamped bucket as a LAYER
    on its own separate terms (an empty one, never an active ruling), but
    this read cannot trust an unstamped bucket to belong to any particular
    directory, so it is excluded rather than guessed at.

    Returns `(slug, root)` pairs, in no particular order. Never raises: an
    unreadable checkpoint dir, or a `layer_dir` that cannot be resolved,
    comes back as []."""
    try:
        if not layer_dir:
            return []
        base = config.checkpoint_dir()
        if not base.is_dir():
            return []
        layer_root = os.path.realpath(str(layer_dir))
        out = []
        for entry in bucket_dirs().buckets:
            recorded = bucket_root(entry.name)
            if recorded is None:
                continue
            try:
                recorded_real = os.path.realpath(recorded)
            except (OSError, ValueError):
                continue
            if (root_below(recorded_real, layer_root)
                    and not root_eq(recorded_real, layer_root)):
                out.append((entry.name, recorded_real))
        return out
    except OSError:
        return []


def _safe_name(session_id: str) -> str:
    # session_id is host-provided; keep file ops from escaping the dir.
    return session_id.replace("/", "_").replace("\\", "_").replace("..", "_")


def _contained_path(d: Path, session_id: str) -> Path:
    """Path for a session's checkpoint, verified to resolve INSIDE the store dir.

    Name sanitization above is belt-and-braces; this resolved-path check is the
    actual guarantee. Raises ValueError on escape.
    """
    path = d / f"{_safe_name(session_id)}.json"
    if not path.resolve().is_relative_to(d.resolve()):
        raise ValueError(f"session_id escapes checkpoint dir: {session_id!r}")
    return path


def _atomic_write(path: Path, blob: str, *, errors: str = "strict") -> None:
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(blob, encoding="utf-8", errors=errors)
    os.replace(tmp, path)  # atomic on POSIX


_LOCK_NAME = jsonl.LOCK_NAME


def _pointer_lock(d: Path):
    """Serialize the check-rotate-write pointer sequence in dir `d` (#31):
    two sessions ending together interleave _pointer_regresses / rotation /
    the latest write (multi-step TOCTOU) — one can clobber the prev-N chain
    or let an older checkpoint win `latest`. The mechanics (a platform lock
    on a sidecar dotfile, bounded wait, fail-open, yields whether the lock was
    acquired) live in `jsonl.dir_lock`, which every ledger append and
    rewrite shares."""
    return jsonl.dir_lock(d)


def _rotate_pointers(d: Path, history: int) -> None:
    """Retain the last `history` checkpoint pointers in dir `d`: latest.json plus
    prev-1.json .. prev-(history-1).json. Called BEFORE the new latest is written,
    so the current latest becomes prev-1 and the oldest falls off the end.

    latest.json is COPIED (not moved) to prev-1 so a concurrent reader never sees
    it momentarily absent; the prev-* chain is shifted with atomic renames.
    No-op when history <= 1 (no retention) or when there is no latest yet."""
    if history <= 1:
        return
    # Shift the prev chain down from the oldest end so nothing is clobbered:
    # prev-(k-1) -> prev-k, ... ; the former prev-(history-1) is overwritten.
    for i in range(history - 1, 1, -1):
        src = d / f"prev-{i - 1}.json"
        if src.exists():
            os.replace(src, d / f"prev-{i}.json")
    latest = d / _LATEST
    if latest.exists():
        _atomic_write(d / "prev-1.json", latest.read_text(encoding="utf-8"))


def _advance_pointers(d: Path, blob: str, new_epoch: float | None,
                      rotate: bool, history: int) -> bool:
    """Move dir `d`'s latest pointer to `blob`, a checkpoint created at
    `new_epoch`: the one owner of the chain semantics (regress guard, rotation
    into prev-1..prev-(history-1), latest write). Returns True when latest
    advanced, False when the regress guard blocked it (#123), in which case
    nothing is rotated or written.

    The check, rotation and write are one critical section per dir (#31 item
    2), under `_pointer_lock`; on lock failure the sequence proceeds unguarded
    (fail-open, as before). `rotate=False` overwrites latest without retaining
    the old one. Touches pointer copies only, never a flat `<session>.json`."""
    with _pointer_lock(d):
        return _advance_pointers_held(d, blob, new_epoch, rotate, history)


def _advance_pointers_held(d: Path, blob: str, new_epoch: float | None,
                           rotate: bool, history: int) -> bool:
    """`_advance_pointers` for a caller that ALREADY holds `_pointer_lock(d)`
    (the lock is on a sidecar, so taking it again from the same
    process would wait on itself). `bucket merge` plans and changes a live
    bucket's chain in one critical section and promotes through this."""
    if _pointer_regresses(d, new_epoch):
        return False
    if rotate:
        _rotate_pointers(d, history)
    _atomic_write(d / _LATEST, blob)
    return True


def _created_epoch(created) -> float | None:
    """Epoch seconds for a checkpoint's ISO-8601 `created` stamp, or None when it
    is absent or malformed (legacy checkpoints, torn files). cli reuses this copy.

    Twin of hook/_daimon_hook_lib.py's copy, which is stdlib-only by design
    and cannot import this package. Keep both in sync."""
    if not isinstance(created, str):
        return None
    try:
        ts = datetime.strptime(created, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    return ts.replace(tzinfo=timezone.utc).timestamp()


def _file_recency(path: Path) -> float:
    """Recency key for ordering per-session files: the #93 `created` stamp when
    present, file mtime as the fallback (legacy/torn checkpoints). Parallels
    cli._checkpoint_info's created-over-mtime age logic. 0.0 on a vanished file so
    it sorts oldest and gets pruned first."""
    try:
        created = json.loads(path.read_text(encoding="utf-8")).get("created")
    except (OSError, json.JSONDecodeError, AttributeError):
        created = None
    epoch = _created_epoch(created)
    if epoch is not None:
        return epoch
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _stamp_first_seen(checkpoint: dict, prev: dict | None) -> None:
    """Per-item birth stamp (#126), in place. Exact-text carry-over: an item whose
    text matches one in `prev` (the project's previous latest) inherits its
    first_seen — falling back to prev's `created` for legacy items — while new or
    reworded items are stamped with THIS checkpoint's `created`. Idempotent: an
    item already carrying first_seen is never re-stamped, so rotation/re-writes
    and heal keep original birth stamps. Deliberately exact-match only — fuzzy
    item identity is the ACB scope-creep graveyard.

    A birth stamp never runs backward (#1236): when `prev` is NEWER than this
    checkpoint (an import, a heal or the sweep landing behind a live latest)
    an inherited stamp that postdates this session's own `created` is not
    this item's birth, it is the newer session's, so the item is stamped
    with this checkpoint's `created` instead. A stamp that predates it (the
    item was born earlier still and carried into the newer latest) is kept.
    The rule is `_created_regresses`, the same one the pointer guard and
    carry read; this is its third reader, not a third copy."""
    born = {}
    if isinstance(prev, dict):
        prev_created = prev.get("created")
        for item in serializer.iter_items(prev):
            text = item.get("text")
            if isinstance(text, str) and text:
                born[text] = item.get("first_seen") or prev_created
    created = checkpoint.get("created")
    created_epoch = _created_epoch(created)
    for item in serializer.iter_items(checkpoint):
        if item.get("first_seen"):
            continue
        stamp = born.get(item.get("text"))
        if stamp and _created_regresses(stamp, created_epoch):
            stamp = None  # born after this session ended: not its birth
        stamp = stamp or created
        if stamp:
            item["first_seen"] = stamp


def _created_regresses(prior_created, new_epoch: float | None) -> bool:
    """The ONE ordering rule between a checkpoint already at `latest` and an
    incoming one: True when the incoming checkpoint, created at `new_epoch`,
    is PROVABLY older than the prior's `created` stamp. False on any doubt
    (no prior, a torn or legacy prior without a `created`, an unstamped
    incoming checkpoint): last-write-wins stays the default.

    Three readers, deliberately the same predicate (#123, #1236): the
    pointer guard below refuses to move `latest` backward for such a
    checkpoint, `capture.carry_forward` refuses to fold that newer latest
    INTO it, and `_stamp_first_seen` refuses to give it a birth stamp newer
    than its own session. None of them re-derives the rule, so they cannot
    disagree in the harmful direction. Carry asks before the write and the
    guard asks inside the pointer lock; a newer write landing between the
    two can only make carry fold an OLDER prev forward, which is the
    ordinary case, never a newer one backward."""
    if new_epoch is None:
        return False
    prior = _created_epoch(prior_created)
    return prior is not None and prior > new_epoch


def regresses_latest(prior: dict | None, checkpoint: dict) -> bool:
    """Would `checkpoint` regress session time against `prior`, the body
    already at the stream's latest? The carry side of _created_regresses
    (#1236): `capture.carry_forward` asks this of the prev it is about to
    fold, with the same answer the pointer guard gives on write. None prior
    (a first serialize) and every unstamped case answer False, exactly as
    the guard does."""
    if prior is None:
        return False
    return _created_regresses(prior.get("created"),
                              _created_epoch(checkpoint.get("created")))


def _pointer_regresses(d: Path, new_epoch: float | None) -> bool:
    """True when overwriting `d`'s latest pointer with a checkpoint created at
    `new_epoch` would move "latest" BACKWARD in session time (#123) — the heal /
    re-serialize-an-old-transcript case. The rule is _created_regresses; this
    reads the pointer it is applied to, and an unreadable pointer is a doubt
    (False), so only a provable regression is blocked."""
    if new_epoch is None:
        return False
    try:
        existing = json.loads((d / _LATEST).read_text(encoding="utf-8")).get("created")
    except (OSError, json.JSONDecodeError, AttributeError):
        return False
    return _created_regresses(existing, new_epoch)


def _session_files(d: Path) -> list[Path]:
    """Per-session checkpoint files (<session_id>.json) in the flat store dir `d`.
    Excludes rotation pointers (latest.json / prev-N.json), per-project bucket
    subdirs, and in-flight *.tmp writes — so GC only ever touches checkpoints."""
    return [
        p
        for p in d.iterdir()
        if p.is_file() and p.suffix == ".json" and not _POINTER_RE.match(p.name)
    ]


def _plaintext_surfaces(d: Path) -> list[Path]:
    """Every file under the store that holds checkpoint items as PLAINTEXT:
    per-session checkpoints and the rotation pointers, in the flat dir and in
    every per-project bucket.

    This list is the deletion contract's surface set. #419 settled that holding
    plaintext — not being append-only, not being "history" — is what puts a file
    inside it. `forget` previously reasoned only about the LIVE checkpoint, so
    prev-N and superseded session files kept the value after a successful
    deletion. Anything added here later must be added to this walk, or it
    silently inherits the same hole."""
    out: list[Path] = []
    try:
        entries = list(d.iterdir())
    except OSError:
        return out
    for entry in entries:
        try:
            if entry.is_file() and entry.suffix == ".json":
                out.append(entry)
            elif entry.is_dir():
                out.extend(p for p in entry.iterdir()
                           if p.is_file() and p.suffix == ".json")
        except OSError:
            continue
    return out


def project_surfaces(project_dir=None) -> list[Path]:
    """`_plaintext_surfaces` narrowed to ONE project.

    forget is project-scoped — its tombstone lands in one project's ledger — so
    every surface it reads or rewrites must belong to that project. The flat
    dir is shared: `latest.json` there is the GLOBAL pointer and may hold any
    project's session, and session files sit side by side regardless of origin.
    Membership is therefore decided by the payload's own `project_slug`, never
    by the file's location.

    A file whose slug cannot be read is EXCLUDED. Deleting from a surface whose
    ownership is unknown is the failure this function exists to prevent."""
    project_dir = _resolved(project_dir)
    slug = bucket_of(project_dir)
    if not slug:
        return []
    out: list[Path] = []
    stamps = stamp_slugs(slug)
    for path in _plaintext_surfaces(config.checkpoint_dir()):
        if path.parent.name == slug:
            out.append(path)
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(payload, dict) and payload.get("project_slug") in stamps:
            out.append(path)
    return out


def items_for_project(project_dir=None) -> list[tuple[Path, str, str, dict]]:
    """Every identified item this project holds on ANY surface, live or not.

    forget resolved targets against the live checkpoint alone, so a value that
    had been superseded was reported as "no item matches" while its plaintext
    sat in prev-N. Resolution has to see what deletion has to reach."""
    found: list[tuple[Path, str, str, dict]] = []
    for path in project_surfaces(project_dir):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        for section, key in schema.ITEM_LISTS:
            for item in ((payload.get(section) or {}).get(key) or []):
                if isinstance(item, dict) and item.get("id"):
                    found.append((path, section, key, item))
    return found


def _judged(rewritten: list[str], still: int, unreadable: int
            ) -> jsonl.Reached:
    """`rewritten` as a `Reached`, judged by the re-scan the caller just made
    (scar 0135: never trust a deleter's own return). A surface that still
    holds the value, or that could not be read to prove it does not, is not
    reached; `detail` is a fixed word, never a path or a message."""
    if still:
        detail = "unwritable"
    elif unreadable:
        detail = "unreadable"
    else:
        detail = ""
    return jsonl.Reached(rewritten, reached=not (still or unreadable),
                         detail=detail)


def _holds_key(payload: dict, keys) -> bool:
    """Whether a checkpoint payload still carries a forgotten key anywhere the
    write gate would scrub it: the read-only twin of the splice."""
    _, changed = policy.scrub_forgotten_payload(
        json.loads(json.dumps(payload)), set(keys))
    return bool(changed)


def scrub_content_key(content_hash: str, project_dir=None) -> jsonl.Reached:
    """Remove every item folding to `content_hash` from all plaintext surfaces.

    Returns the paths rewritten (a `jsonl.Reached`, so it is the list it always
    was), and whether the surfaces were REACHED: after the scrub every surface
    is read again, and one that still holds the value, or that cannot be
    parsed to prove it does not, makes the result unreached. Best-effort per
    file: one unreadable or unwritable surface must not abort the rest of the
    scrub, and a file that cannot be parsed is left byte-identical rather than
    truncated, the same posture the ledger rewrite takes toward rows it cannot
    interpret.
    """
    if not content_hash:
        return jsonl.Reached(())
    rewritten: list[str] = []
    for path in project_surfaces(project_dir):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        # #599: one predicate for every path — the same full-enumeration
        # scrub the write gate runs (items by text, survivors' quote/scene,
        # links[].target, the active_topic singleton).
        _, changed = policy.scrub_forgotten_payload(payload, {content_hash})
        if not changed:
            continue
        try:
            _atomic_write(path, json.dumps(payload, indent=2,
                                           ensure_ascii=False) + "\n")
        except OSError:
            continue
        rewritten.append(str(path))
    still = unreadable = 0
    for path in project_surfaces(project_dir):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            unreadable += 1
            continue
        if isinstance(payload, dict) and _holds_key(payload, {content_hash}):
            still += 1
    return _judged(rewritten, still, unreadable)


def scrub_team_copies(content_hash: str, project_dir=None) -> jsonl.Reached:
    """#600 slice A: scrub the author's OWN team-mirror checkpoint copies.

    The mirror holds full plaintext copies of every mirrored session, and
    the deletion walk never reached it (team_dir is a SIBLING of the
    checkpoint store). #419's rule puts it squarely inside the contract:
    holding plaintext, not its role, is what counts.

    Scope discipline is the whole design:
    - OWN author dirs only — `authors/<scope.segment(config.author())>`,
      the same identity _dual_write_team writes and teamsync._own_pathspecs
      commits, so a later `team sync` stages the rewrite as an ordinary
      own-file modification. The spike verdict forbids mutable POINTERS and
      cross-author deletes (those race appends); a rewrite inside the
      disjoint own-author dir is non-racing by the same construction that
      makes appends safe. Teammates' files are never touched — their
      copies converge via tombstone propagation (slice B), and the audit
      keeps reporting them meanwhile.
    - THIS project only — nested layout segments must be one of
      teamproject.read_candidates' logical paths, or the payload's own
      project_slug stamp (written by _dual_write_team) must match. Another
      project's mirror copy of the same sentence is that project's belief
      state.
    - Runs regardless of config.team_enabled(): deletion parallels the
      kill-switch exemption; a toggle flipped off later must not orphan
      plaintext the mirror already holds.

    Each rewrite passes through policy.admit_checkpoint — re-admission
    under the project's forgotten keys (the key that motivated this call
    included) — so the write-audit guard binds the bytes on disk to a real
    admission, the scrub_event_fields precedent. Upstream git history and
    the remote remain out of reach (the registry's `.git/**` known-gap).

    Known blindness, shared with the audit: a pre-stamp-era flat mirror
    file with no project_slug payload field cannot be attributed and is
    skipped — privacy._scan_team_dir misses it by the identical rule, so
    scrub and audit at least agree.

    Best-effort per file; returns the paths rewritten as a `jsonl.Reached`.
    After the pass the own copies are read again: one that still holds the
    value, or that cannot be parsed to prove it does not, is not reached."""
    if not content_hash:
        return jsonl.Reached(())
    project_dir = _resolved(project_dir)
    keys = forgotten_content_keys(project_dir) | {content_hash}
    rewritten: list[str] = []
    for path, payload in _own_team_files(project_dir):
        if payload is None:
            continue
        # Probe on a copy first: only files the forget actually changes
        # are re-admitted and rewritten — admission drift (missing ids,
        # a new redact pattern) must not masquerade as a scrub, and a
        # torn payload the probe cannot change is skipped before the
        # stricter admission can trip on it.
        probe = json.loads(json.dumps(payload))
        _, changed = policy.scrub_forgotten_payload(probe, keys)
        if not changed:
            continue
        try:
            policy.admit_checkpoint(payload, keys)
            _atomic_write(path, json.dumps(payload, indent=2,
                                           ensure_ascii=False) + "\n")
        except Exception:
            # best-effort per file: one unwritable or half-torn surface
            # must not abort the rest of the scrub — nor the forget's
            # remaining steps (event scrub, cache purge) behind it. The
            # re-scan below is what says it was not reached.
            continue
        rewritten.append(str(path))
    still = unreadable = 0
    for _path, payload in _own_team_files(project_dir):
        if payload is None:
            unreadable += 1
        elif _holds_key(payload, keys):
            still += 1
    return _judged(rewritten, still, unreadable)


def _own_team_files(project_dir) -> list:
    """`(path, payload)` for this author's own team-mirror files that belong
    to this project, `payload` None when the file cannot be parsed.

    A file whose project is told by its path (the nested layout) and cannot be
    parsed is returned with no payload, because it is this project's and
    cannot be proven clean. A file attributed only by its payload's
    `project_slug` stamp and unparseable is left out: nothing says whose it
    is (the audit's own blindness, shared so scrub and audit agree)."""
    team = config.team_dir()
    own = scope.segment(config.author()) or "unknown"
    slug = bucket_of(project_dir)
    stamps = stamp_slugs(slug)
    try:
        segs = {tuple(s) for s in teamproject.read_candidates(project_dir)}
    except Exception:
        segs = set()
    try:
        remotes = [d for d in team.iterdir() if d.is_dir()]
    except OSError:
        return []
    out: list = []
    for remote in remotes:
        candidates = list(remote.glob(f"authors/{own}/*.json"))
        candidates += remote.glob(f"projects/**/authors/{own}/*.json")
        for path in sorted(set(candidates)):
            # nested layout: projects/<seg…>/authors/<own>/<sid>.json —
            # the logical segments are parts[1:-3] (the same slice the
            # audit takes; [1:-2] kept the "authors" segment and made this
            # check unreachable). A copy of the SAME logical project
            # written from another checkout carries that path's slug, so
            # the logical-path match is what rescues it.
            parts = path.relative_to(remote).parts
            nested_ok = (len(parts) > 4 and parts[0] == "projects"
                         and parts[-3] == "authors"
                         and parts[1:-3] in segs)
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                if nested_ok:
                    out.append((path, None))
                continue
            if not isinstance(payload, dict):
                continue
            if not nested_ok and payload.get("project_slug") not in stamps:
                continue
            out.append((path, payload))
    return out


# Daimon-authored Windsurf state that holds conversation text (#607). The
# activity/serialize stamps beside it are epoch integers and stay.
_WINDSURF_TEXT_GLOBS = ("transcripts/*.md", "unparsed-*.json")


def _windsurf_text_files() -> list:
    """Containment before deletion: a symlinked `transcripts` directory
    would otherwise have the purge unlink files outside the state root
    entirely. provenance.SourceResolver already resolves-and-contains
    before merely READING this directory; the deleting path must not be
    laxer than the reading one."""
    root = config.windsurf_state_dir()
    try:
        real_root = root.resolve()
    except OSError:
        return []
    out: list = []
    for pattern in _WINDSURF_TEXT_GLOBS:
        for path in root.glob(pattern):
            try:
                if not path.is_file():
                    continue
                if real_root not in path.resolve().parents:
                    continue
            except OSError:
                continue
            out.append(path)
    return sorted(set(out))


def purge_windsurf_state() -> tuple:
    """#607: wholesale removal of the transcripts the Windsurf adapter wrote.

    `daimon forget` calls this after the tombstone+rewrite, for the same
    reason it purges the chunk cache (#422): the value cannot be located
    selectively. A transcript is prose, the forgotten sentence is a
    substring of a line, and the tombstone is a canonical HASH — forget
    stores the key and never the text (#321), so no component downstream
    holds the plaintext a substring search would need. Detection is
    impossible by construction, so the whole store goes.

    Accepted cost: quote provenance resolving against these files reports
    `absent-local` afterward — a state provenance.SourceResolver already
    models, so a purged transcript degrades a receipt rather than breaking
    it. Host-authored transcripts (Codex rollouts, Claude Code JSONL) are
    untouched: daimon reads those by path and never copies them, so they
    are not daimon's to delete — and `forget` has never removed them.

    Returns (purged_count, error_or_None) and NEVER raises: deleting belief
    state is the primary contract; a failed purge is reported, not fatal."""
    try:
        targets = _windsurf_text_files()
    except OSError as e:
        return 0, str(e)
    purged, error = 0, None
    for path in targets:
        try:
            path.unlink()
            purged += 1
        except OSError as e:
            error = error or str(e)
    return purged, error


def reap_windsurf_state(now: float | None = None, apply: bool = True) -> list:
    """#607: age-bound what accumulates between forgets.

    The purge above only fires when someone runs `forget`; without a window
    the adapter's transcript store grows without limit, and every turn of
    every conversation stays on disk forever. config.windsurf_state_days()
    (default 7) is that bound — a privacy window, not a disk one. Wired
    into `daimon heal` beside the index-snapshot reap; `apply=False` lists
    only (heal --dry-run). Best-effort per file."""
    if now is None:
        now = time.time()
    cutoff = now - config.windsurf_state_days() * 86400
    reaped: list = []
    try:
        targets = _windsurf_text_files()
    except OSError:
        return reaped
    for path in targets:
        try:
            if path.stat().st_mtime >= cutoff:
                continue
            if apply:
                path.unlink()
        except OSError:
            continue
        reaped.append(path)
    return reaped


def purge_crash_log() -> tuple:
    """#605: the serializer child's RAW stderr sink, inside the contract.

    `logs/serialize-crash.log` is the fd spawn_serialize hands a detached
    child (and the Windsurf finalizer its sleeper), so an uncaught traceback
    lands there verbatim — exception message, repr'd arguments, whatever the
    crashing frame was holding. `status` redacted that tail on READ (#513)
    while the bytes underneath stayed; nothing ever removed them.

    Wholesale for the same reason as the chunk cache (#422) and the Windsurf
    transcript store (#607): forget keeps the canonical HASH and never the
    text (#321), so no component downstream holds the plaintext a substring
    search of a traceback would need. Detection is impossible by
    construction, so the whole file goes — and unlike those two stores there
    is no age reaper behind it, because the write seam trims the file to a
    bounded tail instead (_daimon_hook_lib.trim_crash_log).

    Accepted cost: `daimon status` reports no last-crash line until the next
    one happens. That is the same trade `forget` already makes against quote
    provenance — a receipt degrades, a diagnostic goes quiet, and neither
    outranks removing plaintext the user asked to be gone.

    Returns (purged_count, error_or_None) and NEVER raises: deleting belief
    state is the primary contract; a failed purge is reported, not fatal."""
    return _purge_fixed_log("serialize-crash.log")


def purge_backend_stderr_log() -> tuple:
    """#616: the CLI-backend diagnostics sink, inside the contract.

    `logs/backend-stderr.log` holds backend stderr AND stdout — and CLI
    backends can echo prompt fragments (transcript text) into either stream
    (#141, llm._log_backend_stderr's own concession). The write seam
    secret-redacts and byte-bounds the file, but item text is not a secret
    shape, so a forgotten value echoed by a backend survived on disk while
    the registry called the file plaintext-free.

    Wholesale for the crash sink's reason (#605): the tombstone is a
    canonical HASH (#321), so a value inside prose diagnostics cannot be
    located to remove selectively. Accepted cost mirrors #605's: the next
    backend failure has no history behind it — a diagnostic goes quiet,
    and that never outranks removing plaintext the user asked to be gone.

    Returns (purged_count, error_or_None) and NEVER raises: deleting belief
    state is the primary contract; a failed purge is reported, not fatal."""
    return _purge_fixed_log("backend-stderr.log")


def _purge_fixed_log(name: str) -> tuple:
    """Unlink ONE daimon-authored file under the log dir, defensively.

    Shared by the fixed-name log purges above; returns (purged, err)."""
    try:
        path = config.log_dir() / name
    except Exception as e:  # noqa: BLE001 — e.g. UnicodeDecodeError from a
        # corrupt ~/.daimon/env: a ValueError, so the OSError net below never
        # sees it. The writer resolves through the same accessors and raises
        # identically, so nothing was written where this purge cannot look.
        return 0, str(e)
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return 0, None                 # never written, or already purged
    except OSError as e:
        # A log dir this process cannot see is not a clean purge. The count
        # is a privacy CLAIM — "the bytes are gone" — and a silent zero
        # over an unreadable directory is that claim made without evidence.
        return 0, str(e)
    # lstat rather than is_file(): those follow the link and answer False for
    # every failure alike. daimon creates this file itself with open("a"), so
    # a symlink or a directory standing in its place is not a shape daimon
    # wrote. This is _windsurf_text_files' containment rule (#607) narrowed
    # to a FIXED filename, where a resolve()-parents check would be strictly
    # weaker: a link pointing back inside the log dir passes containment,
    # yet unlink() removes only the link and leaves the plaintext behind a
    # count that says it went.
    if stat.S_ISLNK(st.st_mode):
        return 0, (f"{path} is a symlink — refusing to unlink through a file "
                   "daimon did not create")
    if not stat.S_ISREG(st.st_mode):
        return 0, f"{path} is not a regular file — refusing to unlink it"
    try:
        os.unlink(path)
    except OSError as e:
        return 0, str(e)
    return 1, None


# #616: the two line shapes pre-fix serializers wrote into serialize.log with
# the item's OWN text as payload. Anchored on the logging router's record
# prefix (`<iso> WARNING daimon_briefing.serializer: `, cli's
# _attach_serialize_log_handler) so a ledger result line — raw, untimestamped
# — can never match. Current writers log `(content hash <key>)` with no `: `
# payload separator after these heads, so clean lines never match either.
_LEGACY_DOWNGRADE_RE = re.compile(
    r"^(?P<head>\S+ WARNING \S+: "
    r"(?:quote verification: downgraded verbatim->inferred"
    r"(?: \(echo-only: quote appears only in daimon's own injected output\))?"
    r"|outcome grounding: unwitnessed outcome claim downgraded "
    r"verbatim->inferred \(no signal cited\)): ).*$")

_LOG_STAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T")

_SCRUB_MARKER = "[payload scrubbed #616]"


def scrub_serialize_log() -> tuple:
    """#616: redact LEGACY downgrade payloads out of serialize.log in place.

    Pre-fix, the quote-verification and outcome-grounding downgrade lines
    logged the item's own text (secret-redacted, never item-redacted) and
    the CLI routed them here. Current writers log a content hash instead,
    but the old payloads persist on disk in every existing install.

    NOT a wholesale purge, deliberately: serialize.log is also the ledger
    `status` parses for capture stats (_SPAWN_RE / _RESULT_*_RE), and
    destroying the measurement record on every forget trades one contract
    for another. The legacy payloads sit behind two exactly-known line
    shapes, so the scrub is SHAPE-targeted — value-blind, like every purge
    on this path (the tombstone is a hash; the value cannot be located).

    A matched line keeps its head and gets its payload replaced; the lines
    AFTER it are dropped until the next router-timestamped line, because a
    multi-line item text logs as untimestamped continuation lines. That can
    in principle eat a raw ledger line that directly follows a multi-line
    payload — accepted: over-scrubbing costs one stat row, under-scrubbing
    persists a line of text the user asked to be gone, and content_key
    already picks the same fail-safe direction (over-blocking).

    Rewrite is atomic (temp + os.replace) and refuses symlinks/non-regular
    files for _purge_fixed_log's reason. Returns (scrubbed_line_count,
    error_or_None) and NEVER raises."""
    try:
        path = config.log_dir() / "serialize.log"
    except Exception as e:  # noqa: BLE001 — same corrupt-env net as above
        return 0, str(e)
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return 0, None                 # never serialized here — nothing to scrub
    except OSError as e:
        return 0, str(e)
    if stat.S_ISLNK(st.st_mode):
        return 0, (f"{path} is a symlink — refusing to rewrite through a "
                   "file daimon did not create")
    if not stat.S_ISREG(st.st_mode):
        return 0, f"{path} is not a regular file — refusing to rewrite it"
    try:
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    except (OSError, ValueError) as e:
        return 0, str(e)
    out: list = []
    scrubbed = 0
    dropping = False
    for line in lines:
        if dropping and not _LOG_STAMP_RE.match(line):
            continue                   # continuation of a scrubbed payload
        dropping = False
        m = _LEGACY_DOWNGRADE_RE.match(line.rstrip("\n"))
        if m:
            if line.rstrip("\n") == m.group("head") + _SCRUB_MARKER:
                out.append(line)       # already scrubbed — a marker is a
                continue               # payload shape too; do not re-count
            out.append(m.group("head") + _SCRUB_MARKER + "\n")
            scrubbed += 1
            dropping = True
            continue
        out.append(line)
    if not scrubbed:
        return 0, None
    tmp = path.with_name(path.name + ".scrub.tmp")
    try:
        tmp.write_text("".join(out), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:
        try:
            tmp.unlink()
        except OSError:
            pass
        return 0, str(e)
    return scrubbed, None


# #600 slice B: the per-author tombstone ledger published into the team
# mirror. `.jsonl`, so every `*.json` walk in the codebase (read_team,
# privacy's team scan, recall's fingerprint) steps over it by construction,
# and it sits INSIDE the own-author dir so teamsync._commit_own carries it
# with no protocol change.
_TOMBSTONE_NAME = "tombstones.jsonl"


def _own_team_dirs(project_dir=None, *, clones_only: bool = False) -> list:
    """This author's directories in every sidecar the project routes to —
    the same identity and routing _dual_write_team writes checkpoints with,
    so a published tombstone lands where the sync already looks.
    `clones_only` drops the machine-local `local` mirror: nothing reads it as
    another author's, so a published quarantine there reaches no reader."""
    own = scope.segment(config.author()) or "unknown"
    segs = teamproject.resolve(project_dir)
    out = []
    for slug in _team_write_slugs(project_dir):
        if clones_only and slug == _TEAM_LOCAL_REMOTE:
            continue
        base = config.team_dir() / slug
        if segs:
            base = base.joinpath("projects", *segs)
        out.append(base / "authors" / own)
    return out


class PublishFailure(NamedTuple):
    """One own sidecar a publish could not write: the ledger path and why.
    A 2-tuple, so `for path, why in published.failed` keeps working; `remote`
    names the sidecar clone (the first segment under the team dir)."""

    path: Path
    reason: str

    @property
    def remote(self) -> str:
        return _remote_of(self.path)


def _remote_of(path) -> str:
    """The sidecar clone a path under the team dir belongs to (its first
    segment), or "" for a path outside it."""
    try:
        return Path(path).relative_to(config.team_dir()).parts[0]
    except (ValueError, IndexError):
        return ""


def _unproven_reason(got, ledger: str) -> str:
    """Why a capped read of a published `ledger` proves nothing: the one
    wording the publisher reports a failure with and `team status` reports
    an unknown with."""
    return (f"its {ledger} ledger is over the 1 MB cap" if got.over_cap
            else f"its {ledger} ledger is {got.health.value}")


def _absent_rows(got, wanted) -> list:
    """The rows of `wanted` whose `event_id` the capped read holds no row
    for: the publisher's presence test (PR 13), by `event_id` and nothing
    else, so a retry never duplicates and a re-sent row is a no-op. The same
    test decides what `team status` calls not yet published (#1175)."""
    have = {r.get("event_id") for r in got.rows
            if isinstance(r, dict) and isinstance(r.get("event_id"), str)}
    return [r for r in wanted
            if not (r.get("event_id") and r["event_id"] in have)]


class Published(list):
    """The sidecar paths a publish wrote (a `list` of `str`, so `== []` still
    means "nothing was written"), and what it could NOT write: `failed` is a
    tuple of `(path, reason)` for every own sidecar that was over the cap,
    unproven, or refused the append (#1132 PR 10b, D10.5). `keys` is the set
    of content keys newly written to at least one sidecar."""

    def __init__(self, paths=(), failed=(), keys=frozenset()):
        super().__init__(paths)
        self.failed = tuple(PublishFailure(*f) for f in failed)
        self.keys = frozenset(keys)


def _publish_keys(content_keys, project_dir) -> Published:
    """Append each of `content_keys` to the author's own tombstone ledger in
    every sidecar this project routes to, presence-checked: a key already
    there is not appended again. The presence check reads the ledger through
    the capped reader, so a ledger that is over the cap or not proven cannot
    say whether the key is there; it is a FAILURE (never re-appended as
    "absent"), reported with its reason."""
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    written: list[str] = []
    failed: list[tuple] = []
    wrote: set = set()
    for adir in _own_team_dirs(project_dir):
        path = adir / _TOMBSTONE_NAME
        got = _tombstone_keys(path)
        todo = [k for k in content_keys if k not in got.keys]
        if not todo:
            continue
        if got.unproven:
            failed.append((path, _unproven_reason(got, "tombstone")))
            continue
        rows = [json.dumps({"ts": stamp, "key": k,
                            "author": config.author()}, ensure_ascii=False)
                for k in todo]
        try:
            adir.mkdir(parents=True, exist_ok=True)
            # lock=False: this dir is committed by teamsync._commit_own, and a
            # .pointer.lock sidecar would travel to every teammate.
            jsonl.append_lines(
                path, rows, lock=False,
                posture=jsonl.lazy_posture(path, Writer.HUMAN))
        except OSError as exc:
            name = errno.errorcode.get(exc.errno or 0, "OSError")
            failed.append((path, f"{name} while writing"))
            continue
        written.append(str(path))
        wrote.update(todo)
    return Published(written, failed, wrote)


def publish_tombstone(content_hash: str, project_dir=None) -> Published:
    """Publish a forget so teammates can act on it (#600 slice B).

    A hash-only row — {ts, key, author}, never the text (#321) — appended
    to the author's own tombstone ledger in each sidecar this project
    routes to. Append-only and idempotent: a key already present is not
    re-appended, so repeated forgets of the same value do not grow the
    file, and re-publishing after a pull is a no-op.

    Gated on config.team_enabled(): nothing is published into a team the
    user has not opted into. Best-effort — a failed publish never costs the
    local deletion, which already happened by the time this runs; it is
    reported in `Published.failed` and `forget` exits 4 on it."""
    if not content_hash or not config.team_enabled():
        return Published()
    return _publish_keys([content_hash], _resolved(project_dir))


def republish_tombstones(project_dir=None) -> Published:
    """Publish every standing local `forgotten:` key the own sidecar is
    missing (`daimon forget --republish`): the cure for a publish that
    failed. Presence-checked, so it is safe to repeat. Gated on
    `team_enabled`; an unproven or over-cap sidecar is reported in
    `Published.failed` and left alone."""
    if not config.team_enabled():
        return Published()
    project_dir = _resolved(project_dir)
    return _publish_keys(sorted(forgotten_content_keys(project_dir)),
                         project_dir)


_QUARANTINE_NAME = "quarantines.jsonl"
# The only fields a published quarantine row may carry: hashes and enums.
_QUARANTINE_FIELDS = ("version", "ts", "order", "event_id", "quarantine_id",
                      "kind", "value_key", "state", "author")


def _own_author_dirs_everywhere() -> list:
    """Every directory of THIS author in every sidecar clone, both layout
    eras, whether or not the project routes there now. A release retracts an
    earlier claim of yours, a hash-only row in a place you already published
    to, so it needs no current membership. The `local` mirror is not a clone
    and is skipped. Never raises."""
    own = scope.segment(config.author()) or "unknown"
    out: list = []
    try:
        clones = sorted(p for p in config.team_dir().iterdir()
                        if p.is_dir() and p.name != _TEAM_LOCAL_REMOTE
                        and (p / ".git").exists())
    except OSError:
        return out
    for clone in clones:
        try:
            out.extend(d for d in _team_author_dirs(clone) if d.name == own)
        except OSError:
            continue
    return out


def _publishable(row) -> dict | None:
    """A caller's row reduced to the declared hash-only fields in their one
    shape (`policy.strict_published_row`), or None when it is not a valid
    active/released claim. The author is written as the directory-safe slug,
    the name the sidecar already shows. A row that is a claim but off shape is
    refused here, never written."""
    if not isinstance(row, dict):
        return None
    clean = {k: row[k] for k in _QUARANTINE_FIELDS if k in row}
    if clean.get("state") not in ("active", "released"):
        return None
    clean.setdefault("version", 1)
    clean["author"] = scope.segment(str(clean.get("author")
                                       or config.author())) or "unknown"
    return clean if policy.strict_published_row(clean) else None


def _id_folds_active(rows, qid) -> bool:
    """Does this file, folded per id, still say the quarantine id is active?"""
    return bool(policy.fold_published_quarantines(
        [r for r in rows if isinstance(r, dict)
         and r.get("quarantine_id") == qid]))


def publish_quarantine(rows, project_dir=None) -> Published:
    """Publish a human quarantine so teammates withhold the value (PR 13, D6).

    `rows` are hash-only claims `{ts, order, event_id, quarantine_id, kind,
    value_key, state, author}` with `state` `active` or `released`, copied
    from the local ledger row that caused the publish so a published row
    orders exactly like the local one. Anything else a caller attaches is
    dropped: no reason, no evidence, no text.

    An `active` row goes to the author's own `quarantines.jsonl` in each
    sidecar CLONE the project routes to now (never `local`, which no reader
    folds). A `released` row goes to every own author directory in every
    clone whose file still folds that quarantine id active, routed or not,
    so a membership change cannot strand an active row. Presence is checked
    by `event_id` through the capped reader, so a retry never duplicates; a
    file that is over the cap or not proven is a reported failure, never
    re-appended as "absent".

    Gated on config.team_enabled(). Best-effort like the tombstone: the local
    transition already happened and stays; `Published.failed` says what
    teammates still hold."""
    if not config.team_enabled():
        return Published()
    clean = []
    refused = []
    for row in rows:
        got = _publishable(row)
        if got is not None:
            clean.append(got)
        elif isinstance(row, dict) and row.get("state") in ("active",
                                                           "released"):
            refused.append((config.team_dir(),
                            "a quarantine row was refused: it is not the "
                            "hash-only published shape"))
    if not clean:
        return Published((), refused)
    project_dir = _resolved(project_dir)
    try:
        out = _publish_planned(clean, project_dir)
    except Exception as exc:  # noqa: BLE001 - the local transition stands
        return Published((), [*refused, (config.team_dir(),
                              f"{type(exc).__name__} while publishing")])
    return Published(out, [*refused, *out.failed], out.keys) if refused else out


def _publish_planned(clean, project_dir) -> Published:
    """Plan and write the sidecar appends for already-clean rows. A raise
    inside one sidecar's append is that sidecar's failure; a raise while
    planning propagates to `publish_quarantine`, which reports it."""
    active = [r for r in clean if r["state"] == "active"]
    released = [r for r in clean if r["state"] == "released"]
    plan: dict = {}  # ledger path -> (author dir, rows wanted there)
    if active:
        for adir in _own_team_dirs(project_dir, clones_only=True):
            plan.setdefault(adir / _QUARANTINE_NAME, (adir, []))[1].extend(active)
    written: list[str] = []
    failed: list[tuple] = []
    wrote: set = set()
    reads: dict = {}
    if released:
        for adir in _own_author_dirs_everywhere():
            path = adir / _QUARANTINE_NAME
            got = reads[path] = _capped_rows(path)
            wanted = [r for r in released
                      if _id_folds_active(got.rows, r.get("quarantine_id"))]
            if wanted:
                plan.setdefault(path, (adir, []))[1].extend(wanted)
    for path, (adir, wanted) in plan.items():
        got = reads.get(path) or _capped_rows(path)
        todo = _absent_rows(got, wanted)
        if not todo:
            continue
        if got.unproven:
            failed.append((path, _unproven_reason(got, "quarantine")))
            continue
        lines = [json.dumps(r, ensure_ascii=False) for r in todo]
        try:
            adir.mkdir(parents=True, exist_ok=True)
            # lock=False: this dir is committed by teamsync._commit_own, and a
            # .pointer.lock sidecar would travel to every teammate.
            jsonl.append_lines(
                path, lines, lock=False,
                posture=jsonl.lazy_posture(path, Writer.HUMAN))
        except OSError as exc:
            name = errno.errorcode.get(exc.errno or 0, "OSError")
            failed.append((path, f"{name} while writing"))
            continue
        except Exception as exc:  # noqa: BLE001 - one sidecar, one failure
            failed.append((path, f"{type(exc).__name__} while writing"))
            continue
        written.append(str(path))
        wrote.update(r["value_key"] for r in todo)
    return Published(written, failed, wrote)


class UnpublishedRead(NamedTuple):
    """What the routed clones do not hold of a project's active claims
    (#1175): `missing` maps each routed ledger path (as `str`) to the
    `event_id`s absent there, proven by a clean read; `unknown` is a
    `PublishFailure` per routed ledger whose read proves nothing (over the
    cap, transient, unreadable), the same reasons the publisher reports.
    `routed` is False when the project routes to no clone."""

    missing: dict
    unknown: tuple
    routed: bool


def unpublished_quarantines(claims, project_dir=None) -> UnpublishedRead:
    """Which of `claims` (this project's active quarantines as the hash-only
    rows `trust.standing_claims` builds) each routed clone does not hold, by
    `event_id`, through the capped read the publisher checks presence with.
    Reads only, writes nothing: `daimon team status` asks this (#1175). A
    ledger that cannot be proven answers "unknown", never "absent", so a
    read that failed is never reported as zero. Never raises."""
    project_dir = _resolved(project_dir)
    missing: dict = {}
    unknown: list = []
    dirs = _own_team_dirs(project_dir, clones_only=True)
    for adir in dirs:
        path = adir / _QUARANTINE_NAME
        got = _capped_rows(path)
        if got.unproven:
            unknown.append(PublishFailure(path, _unproven_reason(
                got, "quarantine")))
            continue
        missing[str(path)] = frozenset(
            r["event_id"] for r in _absent_rows(got, claims)
            if r.get("event_id"))
    return UnpublishedRead(missing, tuple(unknown), bool(dirs))


# One ledger is read on the briefing path, so it cannot be unbounded: a
# teammate publishing a huge file must not make every read pay for it.
# ~1 MB is ~12k rows, far past any real forget history.
_MAX_TOMBSTONE_BYTES = 1_000_000


class CappedRead(NamedTuple):
    """The capped read of one published team ledger: its good rows and what
    the file is. `unproven` is the state a reader must not trust the rows of
    as COMPLETE: the file was not read (TRANSIENT or an OS error), holds a
    garbage line, or is over the cap so only its head was read."""

    rows: list
    health: jsonl.Health
    over_cap: bool = False

    @property
    def unproven(self) -> bool:
        return self.over_cap or self.health in (jsonl.Health.TRANSIENT,
                                                jsonl.Health.UNREADABLE)


class TombstoneRead(NamedTuple):
    """The capped read of one tombstone ledger: the keys of its good rows and
    what the file is (see `CappedRead` for `unproven`)."""

    keys: set
    health: jsonl.Health
    over_cap: bool = False

    @property
    def unproven(self) -> bool:
        return self.over_cap or self.health in (jsonl.Health.TRANSIENT,
                                                jsonl.Health.UNREADABLE)


def _row_keys(rows) -> set[str]:
    keys: set[str] = set()
    for row in rows:
        if isinstance(row, dict):
            key = row.get("key")
            if isinstance(key, str) and key.strip():
                keys.add(key.strip())
    return keys


_OVERCAP_WARNED: set = set()


def _capped_rows(path) -> CappedRead:
    """The rows of one published team ledger and its health. Capped at
    `_MAX_TOMBSTONE_BYTES`: `jsonl.read` has no bounded mode (it loads the
    whole file), so an over-cap file is read for its head only and reported
    `over_cap`. A corrupt row never hides the rest. Never raises."""
    try:
        st = path.stat()
    except FileNotFoundError:
        return CappedRead([], jsonl.Health.ABSENT)
    except OSError:
        return CappedRead([], jsonl.Health.UNREADABLE)
    if not stat.S_ISREG(st.st_mode):
        # A directory (or a device) in place of the ledger is unreadable. Its
        # st_size is a filesystem artefact (4096 on ext4) and must never be
        # compared with the cap, or it would be reported as an over-cap file.
        return CappedRead([], jsonl.Health.UNREADABLE)
    size = st.st_size
    if size <= _MAX_TOMBSTONE_BYTES:
        got = jsonl.read(path)
        return CappedRead(list(got.rows), got.health)
    # once per stat change of the file, not once per call
    seen = (str(path), size, st.st_mtime_ns)
    if seen not in _OVERCAP_WARNED:
        _OVERCAP_WARNED.add(seen)
        log.warning("daimon team: %s exceeds %d bytes; reading the first %d "
                    "only", path.name, _MAX_TOMBSTONE_BYTES,
                    _MAX_TOMBSTONE_BYTES)
    try:
        with path.open("rb") as f:
            head = f.read(_MAX_TOMBSTONE_BYTES)
    except OSError:
        return CappedRead([], jsonl.Health.UNREADABLE, True)
    rows = []
    for line in head.decode("utf-8", errors="surrogateescape").splitlines():
        kind, row = jsonl.classify_line(line)
        if kind == jsonl.ROW:
            rows.append(row)
    return CappedRead(rows, jsonl.Health.DEGRADED, True)


def _tombstone_keys(path) -> TombstoneRead:
    """The keys of one tombstone ledger and its health (see `_capped_rows`)."""
    got = _capped_rows(path)
    return TombstoneRead(_row_keys(got.rows), got.health, got.over_cap)


class ForeignLedger(NamedTuple):
    """Another bucket's ledger read across the boundary: the `jsonl.Read`,
    whether the registry's foreign column says to leave the source out
    (`skip`), and whether it is read around with a note (`degraded`)."""

    read: "jsonl.Read"
    skip: bool
    degraded: bool


def foreign_ledger(slug: str, name: str) -> ForeignLedger:
    """The one seam through which another bucket's ledger is read: the
    registry's foreign column decides, so the inbox, the decide counts and
    the listings cannot disagree about what a torn or unreadable foreign
    ledger means. Never raises."""
    bucket = bucket_dir(slug)
    assert bucket is not None  # a caller names a bucket it enumerated
    read = jsonl.read(bucket / name)
    posture = surfaces.read_posture(surfaces.bucket_ledger(name),
                                    read.health.value, foreign=True)
    return ForeignLedger(
        read, posture is surfaces.ReadPosture.SKIP_SOURCE,
        read.health is jsonl.Health.DEGRADED
        and posture is surfaces.ReadPosture.NOTE)


class ForeignTombstones(NamedTuple):
    """Every other author's published tombstones, read once: the union of
    their keys and the author directory names whose published ledgers are not
    proven (their claims may be incomplete: O3, their checkpoints are not
    admitted). A torn tail, an over-cap file or a row version this reader does
    not know is unproven, not read around."""

    keys: set
    unproven: frozenset


class ForeignTeam(NamedTuple):
    """Every other author's published team ledgers, read in ONE walk: both
    files per author directory, one health verdict per author.

    `keys` is the union of forget keys (tombstones). `quarantines` is the
    union of the `(kind, value_key)` pairs still claimed active, each author
    file folded per id first (`policy.fold_published_quarantines`). `claims`
    is `(author_dir, kind, ts)` per active pair claim, for display only.
    `unproven` is the author directory names with a file that is over the
    cap, transient, unreadable or has a torn tail (the newest claim cannot be
    proven: O3, H7); good rows of such a file still contribute, since the
    sets only grow. An author directory name that is not a plain name
    (`[\\w.-]+`) is never read and is unproven. `claims` carries only
    validated shapes: a timestamp that is not an ISO instant reads as ""."""

    keys: frozenset
    quarantines: frozenset
    claims: tuple
    unproven: frozenset


_ISO_TS = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
_AUTHOR_DIR = re.compile(r"[\w.-]+")
# (key, ForeignTeam) of the last real walk. The key is the stat of exactly the
# files that walk read plus what else changes its answer (scar 0126), so a
# hit costs one stat per file and never resolves the author.
_FOREIGN_TEAM_MEMO: tuple | None = None


def _active_claims(author: str, rows, pairs) -> list:
    """`(author, kind, ts)` for each pair in `pairs`: the ts of the newest
    active row that claimed it."""
    newest: dict = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("state") != "active":
            continue
        pair = (row.get("kind"), row.get("value_key"))
        if pair in pairs:
            order = row.get("order")
            order = order if (isinstance(order, int)
                              and not isinstance(order, bool)) else 0
            ts = row.get("ts")
            ts = ts if isinstance(ts, str) and _ISO_TS.fullmatch(ts) else ""
            if pair not in newest or order >= newest[pair][0]:
                newest[pair] = (order, ts)
    return [(author, kind, newest[(kind, key)][1])
            for kind, key in sorted(pairs) if (kind, key) in newest]


def foreign_team() -> ForeignTeam:
    """The foreign team ledgers, one capped read per file (see
    `ForeignTeam`). Memoised on the stat of the files it reads: the judge's
    slug-less path, every memo miss and the recall build all ask, and each
    must not pay a parse. The memo is skipped while any ledger reads TRANSIENT
    or UNREADABLE (fail-safe: a read that failed once is retried, at the price
    of one walk per call until the owner fixes the file). Its key carries
    `DAIMON_AUTHOR` but not a git identity: an identity changed under a
    long-lived process keeps the old own-author exclusion until a file moves.

    Never raises: each author's file is read and folded on its own, and one
    that raises (or sits in a directory that is not a plain name) makes that
    author unproven while every other author still folds."""
    global _FOREIGN_TEAM_MEMO
    if config.team_read_dir() is None:
        # Team off: no file is read, so nothing is withheld on a teammate's
        # word and no memo is keyed on a path that is not being read.
        return ForeignTeam(frozenset(), frozenset(), (), frozenset())
    names = (_TOMBSTONE_NAME, _QUARANTINE_NAME)
    key = (str(config.team_read_dir()), _MAX_TOMBSTONE_BYTES,
           config._get("DAIMON_AUTHOR"),
           tuple(_stat_entry(p) for p in _team_ledger_paths(
               names, include_own=True)))
    memo = _FOREIGN_TEAM_MEMO
    if memo is not None and memo[0] == key:
        return memo[1]
    keys: set = set()
    pairs: set = set()
    claims: list = []
    unproven: set = set()
    retry = False
    for path in _team_ledger_paths(names):
        author = path.parent.name
        if not _AUTHOR_DIR.fullmatch(author):
            unproven.add(author)    # never read, never printed raw
            continue
        try:
            got = _capped_rows(path)
            if got.health in (jsonl.Health.TRANSIENT,
                              jsonl.Health.UNREADABLE):
                retry = True
            if path.name == _TOMBSTONE_NAME:
                keys |= _row_keys(got.rows)
            else:
                mine = policy.fold_published_quarantines(got.rows)
                if policy.has_unknown_version(got.rows):
                    unproven.add(author)   # a later row format: skip, upgrade
                pairs |= mine
                claims.extend(_active_claims(author, got.rows, mine))
            # H7: a torn tail is the newest claim, so DEGRADED skips the
            # author like any other state the file cannot be proven in.
            if got.unproven or got.health is jsonl.Health.DEGRADED:
                unproven.add(author)
        except Exception:  # noqa: BLE001 - one author's file, one verdict
            unproven.add(author)
            retry = True
    team = ForeignTeam(frozenset(keys), frozenset(pairs), tuple(claims),
                       frozenset(unproven))
    if not retry:
        _FOREIGN_TEAM_MEMO = (key, team)
    return team


def _stat_entry(path) -> tuple:
    """`(path, mtime_ns, ctime_ns, size)` of one file, Nones when it cannot be
    stat'ed: the one stat shape the forgotten stamp and the foreign memo share."""
    try:
        st = os.stat(path)
    except OSError:
        return (str(path), None, None, None)
    return (str(path), st.st_mtime_ns, st.st_ctime_ns, st.st_size)


def foreign_tombstones() -> ForeignTombstones:
    """The foreign tombstone view of `foreign_team()`: keys plus the authors
    whose published ledgers are unproven. Author directory names are
    `scope.segment(author)`. Never raises."""
    team = foreign_team()
    return ForeignTombstones(set(team.keys), team.unproven)


def foreign_quarantines() -> frozenset:
    """The `(kind, value_key)` pairs other authors still claim quarantined.
    Own rows and the `local` mirror are excluded: the local ledger is the
    truth for the reader's own quarantines. Never raises."""
    return foreign_team().quarantines


def foreign_forgotten_content_keys() -> set[str]:
    """Tombstone keys published by OTHER authors in synced sidecars.

    Own rows are excluded, and that exclusion is load-bearing rather than
    tidiness: the local ledger is a latest-event-wins fold, so a `reopen`
    lifts a local tombstone — but a published row has no retraction. Folding
    your own rows back in would let a key you deliberately reopened suppress
    the value forever, and (with the opt-in on) re-scrub it on every sync,
    because reopen removes it from apply_foreign_tombstones' local subtrahend.

    The machine-local mirror is excluded for the same reason: nothing there
    is another author's, it never syncs, and a solo user with DAIMON_TEAM=1
    would otherwise poison their own reopen through a dead-end path.

    Bounded on purpose: only the author directories `_team_ledger_paths`
    finds are visited, so a clone's .git object store is never traversed, and
    each ledger is capped: a teammate cannot make every briefing pay for an
    unbounded file. Never raises."""
    return set(foreign_team().keys)


def _team_ledger_paths(names, *, include_own: bool = False,
                       include_local: bool = False) -> list:
    """Every published team ledger named in `names` (`tombstones.jsonl`,
    `quarantines.jsonl`): `<author dir>/<name>` for each author directory
    `_team_author_dirs` finds in a sidecar, the one walker for the team
    layout. A path is returned when something exists there, even a directory:
    the reader then judges it unreadable, which keeps the author unproven
    rather than silently trusted. A dangling symlink is the exception: it
    reads as absent, as there is nothing to read.

    `include_own` adds this author's own directories and skips resolving the
    author, which can fork `git config`: the stamp and the fingerprint only
    need to notice a change, so they stat a superset and never pay that.
    `include_local` adds the machine-local `local` mirror, which no reader
    folds but whose files a fingerprint must still notice.

    Bounded on purpose: the walker descends only `authors/` and
    `projects/**/authors/`, so a clone's `.git` object store is never
    traversed. A sidecar that cannot be walked costs only its own paths.
    Never raises."""
    out: list = []
    root = config.team_read_dir()
    if root is None:
        return out
    try:
        remotes = sorted(d for d in root.iterdir()
                         if d.is_dir()
                         and (include_local or d.name != _TEAM_LOCAL_REMOTE))
    except OSError:
        return out
    if not remotes:
        return out
    # After the cheap exits: `config.author()` may fork `git config`, and a
    # machine with no sidecar must not pay that on every briefing.
    own = None if include_own else (scope.segment(config.author()) or "unknown")
    for remote in remotes:
        try:
            for adir in _team_author_dirs(remote):
                if own is not None and adir.name == own:
                    continue
                out.extend(adir / name for name in names
                           if os.path.lexists(adir / name))
        except OSError:
            continue
    return out


def forgotten_stamp() -> tuple:
    """A cheap key that changes whenever the machine-wide withheld sets can:
    each local bucket's `events.jsonl` (inode, mtime, size) and each team
    author directory's tombstone and quarantine ledger (own author included,
    the `local` mirror not: `_team_ledger_paths` never resolves the author for
    this). A reader that memoizes a judgement of the sets keys on this, so a
    forget in ANOTHER bucket, a pulled tombstone or a pulled quarantine or
    release drops its memo. Plain `os` calls: a build asks for it once per
    bucket it judges. The name stays: callers outside this package key on it."""
    root = config.checkpoint_dir()
    base = str(root)
    try:
        names = sorted(os.listdir(base))
    except OSError:
        names = []
    local: list[tuple] = []
    for name in names:
        try:
            st = os.stat(os.path.join(base, name, "events.jsonl"))
            local.append((name, st.st_ino, st.st_mtime_ns, st.st_ctime_ns,
                          st.st_size))
        except OSError:
            local.append((name, None, None, None, None))
    foreign = [_stat_entry(path) for path in _team_ledger_paths(
        (_TOMBSTONE_NAME, _QUARANTINE_NAME), include_own=True)]
    return (base, tuple(local), tuple(sorted(foreign)))


def apply_foreign_tombstones(project_dir=None, all_projects=False) -> list[str]:
    """Opt-in (#600 slice B): rewrite THIS machine's own checkpoints under
    a teammate's tombstone.

    Off by default and deliberately so — see config.team_apply_forget. When
    off this is a pure no-op that returns [], which is the whole authority
    guarantee: a teammate writing a hash cannot delete local belief state,
    it can only stop that value being read (the suppression path, which is
    always on).

    Returns the surfaces rewritten. The keys are the foreign ledger minus
    what this project already tombstoned locally — re-applying a local
    forget would be work without effect."""
    if not config.team_apply_forget():
        return []
    # Invariant (#1294): a forget must reach EVERY directory, a stray included.
    # This walk deliberately does not go through `bucket_dirs`; over-reaching
    # is fail-safe, under-reaching leaves plaintext behind.
    project_dir = _resolved(project_dir)
    if all_projects:
        try:
            targets = [d.name for d in config.checkpoint_dir().iterdir()
                       if d.is_dir()
                       and d.name not in scope.CURRENT_INTERNAL_DIRS]
        except OSError:
            targets = []
    else:
        targets = [project_dir]
    foreign = foreign_forgotten_content_keys()
    rewritten: list[str] = []
    for target in targets:
        # Per project, minus what that project already tombstoned locally:
        # re-applying a local forget is work without effect, and a project
        # that REOPENED a value must not have it scrubbed by a stale row.
        for key in sorted(foreign - forgotten_content_keys(target)):
            rewritten.extend(scrub_content_key(key, project_dir=target))
    return rewritten


def checkpoints_written_since(cutoff: float) -> int:
    """How many per-session checkpoints were WRITTEN since `cutoff` (epoch
    seconds), counted by file mtime — the write-side signal for the silent-
    capture alarm (#265). Pointers and in-flight *.tmp writes are excluded
    (via _session_files), so this is checkpoints actually landed, not rotations.
    Fails open to 0 when the store dir is absent or unreadable — no store yet is
    zero writes, never a crash."""
    d = config.checkpoint_dir()
    try:
        files = _session_files(d)
    except OSError:
        return 0
    count = 0
    for p in files:
        try:
            if p.stat().st_mtime >= cutoff:
                count += 1
        except OSError:
            continue
    return count


def _pointer_stems(d: Path) -> set[str] | None:
    """File stems of every per-session checkpoint a LIVE pointer still references —
    latest.json / prev-N.json in the flat dir AND in every per-project bucket. GC
    must never prune these even when they fall outside the retention window, so a
    read_checkpoint or #26 self-heal off a prev pointer still finds its file.

    Returns None when the protection set is UNKNOWABLE — any pointer that can't be
    enumerated, read, parsed, or lacks a session_id. The caller must then delete
    nothing: a silently-shrunk set would let GC prune a still-referenced file."""
    stems: set[str] = set()
    try:
        entries = list(d.iterdir())
    except OSError:
        return None
    pointer_files: list[Path] = []
    for e in entries:
        try:
            if e.is_file() and _POINTER_RE.match(e.name):
                pointer_files.append(e)
            elif e.is_dir():
                pointer_files.extend(
                    s for s in e.iterdir() if s.is_file() and _POINTER_RE.match(s.name)
                )
        except OSError:
            return None
    for p in pointer_files:
        try:
            sid = json.loads(p.read_text(encoding="utf-8")).get("session_id")
        except (OSError, json.JSONDecodeError, AttributeError):
            return None
        if not sid:
            return None
        stems.add(_safe_name(sid))
    return stems


# A bucket directory that `buckets._retire` moved aside to remove. It lives in
# `.birth` (a registered internal directory, so no bucket listing walks it) and
# is removed by `_retire` itself. One that is still here is a removal that
# failed on a file a fail-open writer appended late: data, never an orphan, so
# the reaper leaves it for a person.
RETIRED_PREFIX = "retired-"


def move_aside(bucket: Path) -> Path:
    """Rename the bucket directory `bucket` to a fresh tombstone beside the
    store's other internal directories (`.birth/retired-<name>-<hex>`) and
    return it. Atomic, same filesystem: an opener of the old path gets ENOENT
    from then on. The one place a removed bucket's directory is made, like
    every other directory under the checkpoint root. Raises OSError."""
    parent = bucket.parent / scope.BIRTH
    parent.mkdir(parents=True, exist_ok=True)
    tomb = parent / f"{RETIRED_PREFIX}{bucket.name}-{secrets.token_hex(4)}"
    os.rename(bucket, tomb)
    return tomb

_TMP_REAP_SECONDS = 3600   # a *.tmp older than this is a kill-9 orphan, not an
                           # in-flight _atomic_write (#31 item 3)


def _reap_stale_tmps(d: Path) -> None:
    """Unlink orphaned *.tmp files (kill-9 mid-_atomic_write) in the flat dir
    and every bucket subdir. Age-gated so a write in flight right now is never
    touched. Best-effort: never raises (#31 item 3 — GC only pruned .json, so
    these accumulated forever)."""
    cutoff = time.time() - _TMP_REAP_SECONDS
    try:
        dirs = [d] + [e for e in d.iterdir() if e.is_dir()]
    except OSError:
        return
    for sub in dirs:
        try:
            tmps = [p for p in sub.iterdir()
                    if p.is_file() and p.name.endswith(".tmp")]
        except OSError:
            continue
        for p in tmps:
            try:
                if p.stat().st_mtime < cutoff:
                    p.unlink()
            except OSError:
                pass


def _reap_stale_births(d: Path) -> None:
    """Remove orphaned `.birth/<pid>-<rand>/` stage directories (a birth killed
    between building its stage and renaming it). `_reap_stale_tmps` cannot do
    it: it unlinks FILES named `*.tmp`, and a stage is a directory. Same age
    gate, so a birth in flight right now is never touched. Only directories
    directly under the registered `.birth` go; the parent stays, and nothing is
    removed anywhere else. Best-effort: never raises."""
    cutoff = time.time() - _TMP_REAP_SECONDS
    try:
        stages = [p for p in (d / scope.BIRTH).iterdir()
                  if p.is_dir() and not p.is_symlink()]
    except OSError:
        return
    for stage in stages:
        if stage.name.startswith(RETIRED_PREFIX):
            continue
        try:
            newest = max([stage.stat().st_mtime]
                         + [p.stat().st_mtime for p in stage.iterdir()])
            if newest < cutoff:
                shutil.rmtree(stage)
        except OSError:
            pass


def _max_importance(path: Path) -> int:
    """Max item importance in a checkpoint file, 0 when unreadable/unstamped.
    Torn or legacy files pin nothing — recency retention handles them as
    before; pinning is a best-effort bonus, never a gate."""
    try:
        cp = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return 0
    best = 0
    for item in serializer.iter_items(cp):
        imp = item.get("importance")
        if isinstance(imp, int) and not isinstance(imp, bool) and imp > best:
            best = imp
    return best


def _gc_checkpoints(d: Path, keep: int) -> None:
    """Prune old per-session checkpoint files, retaining the newest `keep` plus any
    a live pointer references, plus any pinned by importance (#31 item 1: max
    item importance >= config.gc_pin_importance(); 0 disables). keep <= 0
    disables GC (keep forever). Best-effort: never raises — a GC failure must
    not fail the serialize that triggered it (mirrors _rotate_pointers /
    cli._append_serialize_log's try/except OSError).

    Known race, accepted: the pointer scan is a snapshot, so a bucket + pointer
    written by a concurrent serialize between scan and unlink is invisible here.
    Harmless in practice — that pointer references a just-written file, which the
    newest-`keep` window already retains (default 100 is generous for this too)."""
    _reap_stale_tmps(d)  # independent of `keep`: orphaned tmps are never data
    _reap_stale_births(d)
    if keep <= 0:
        return
    try:
        files = _session_files(d)
        if len(files) <= keep:
            return
        protected = _pointer_stems(d)
        if protected is None:
            return  # protection set unknowable — fail-safe, prune nothing
        files.sort(key=_file_recency, reverse=True)
        stale = files[keep:]
        pin = config.gc_pin_importance()
    except OSError:
        return
    for p in stale:
        if p.stem in protected:
            continue
        if pin and _max_importance(p) >= pin:
            continue  # pinned: high-importance memory outlives the window
        try:
            p.unlink()
        except OSError:
            pass


# Reserved decision-item field (#125): `receipt_hash` is an optional slot on
# recent_decisions items, reserved for future signed-provenance support. Nothing
# writes it yet; it defaults to absent and readers use .get. The write path
# preserves it untouched when present — carry copies whole items (carry.merge
# deepcopy) and redaction/id-stamping below only ever touch named fields — so no
# code here needs to name it; this note is the reservation.


# #421: the admission pipeline (redact -> forget-gate -> id-stamp) moved to
# policy.py, the pure module that owns its order. Aliased here because cli,
# bench and tests call the store names; the behavior is byte-identical.
_redact_checkpoint = policy.redact_checkpoint
_stamp_item_ids = policy.stamp_item_ids


def _drop_ruling_echoes(checkpoint: dict, project_dir=None) -> list:
    """#693: drop exact echoes of ACTIVE ruling text at the admission
    boundary. The standing-rulings section renders into every session's
    context, so the next extraction can mint the ruling back as a fresh
    belief — a copy that decays, drifts, and double-renders. Note "next
    extraction" includes carried items: capture re-admits what it carries,
    so a belief admitted BEFORE its ruling was ratified is deduped at the
    next capture — deliberate, counted, and logged like any other echo.
    Whole-item drops ONLY (policy.drop_matching_items): a ruling carries no
    deletion promise, so an item merely QUOTING the ruling keeps its quote,
    its trust class, and its receipts — the forget gate's field scrubs are
    the wrong tool here. The key set covers every form the briefing
    actually renders — bare verdict, render-clipped, "§ "-prefixed, and
    authority-suffixed lines — so the renderer and this filter cannot
    disagree on "the same text". Paraphrase shadows are out of scope by
    design — they decay as ordinary beliefs.

    A COUNTED drop, never silent: each one is reason-coded on the hit
    ledger (`ruling-echo`, its own counter and its own timestamp — the echo
    rate stays an endogenous measurement) and logged as a content hash,
    never the text. The WHOLE body fails open: no echo-filter failure of
    any kind may cost the capture it observes.

    #1093: the key set is built from `briefing.active_rulings` — the SAME
    merged view (own bucket plus every eligible layer, deduped, own wins)
    the briefing itself renders from — not `refutations.listing`'s own-only
    read. An inherited ruling's verdict renders into a child project's
    context exactly like an own ruling's does (`ruling_lines`'s
    `_layer_suffix`), so its rendered forms — including the `[from ~/work]`
    suffix `_layer_suffix` appends — must echo-drop here on the identical
    terms, or a copy of the layer's own verdict text would decay into the
    child's beliefs and never be reachable from where it was actually
    ratified. `active_rulings` already drops an inherited row carrying a
    `request_policy`, so this never builds a key for verdict text that was
    never rendered anywhere to begin with."""
    try:
        # Function-local imports: both refutations and briefing import store
        # at module level (briefing directly; refutations transitively via
        # checks), so the reverse edge must be deferred to call time —
        # config._layer_scopes already establishes this exact pattern for
        # the identical reason.
        from . import briefing, refutations
        rows = briefing.active_rulings(project_dir)
        keys = set()
        for row in rows:
            verdict = str(row.get("verdict") or "")
            if not verdict:
                continue
            clipped = verdict[:refutations._MAX_RULING_TEXT]
            bases = {verdict, clipped, clipped + "…"}
            authored = row.get("text_authored_by")
            if authored and authored != "human":
                bases.update({f"{b}  [{authored}-written]" for b in set(bases)})
            inherited_from = row.get("inherited_from")
            if inherited_from:
                # Mirrors briefing._layer_suffix exactly: authority suffix
                # first, layer suffix second, when both apply.
                suffix = f"  [from {config.home_relative(inherited_from)}]"
                bases.update({f"{b}{suffix}" for b in set(bases)})
            for base in bases:
                keys.add(normalize.content_key(base))
                keys.add(normalize.content_key(f"§ {base}"))
        dropped = policy.drop_matching_items(checkpoint, keys)
        if dropped:
            record_forget_hits(dropped, project_dir, reason="ruling-echo")
            for item in dropped:
                # INFO, not WARNING: a stable ruling being re-minted every
                # session is the expected, measured event this filter exists
                # for — not an anomaly worth an alert per capture.
                log.info(
                    "ruling echo: item dropped at admission "
                    "(content hash %s)",
                    normalize.content_key(item.get("text") or ""))
        return dropped
    except identity.LOUD:
        raise
    except Exception:
        # Fail-open must still leave a trace: if this fires AFTER the drop
        # mutated the checkpoint, the accounting above never ran.
        log.debug("ruling echo filter failed open", exc_info=True)
        return []


def admission_gate(project_dir, writer: Writer) -> set[str]:
    """The forgotten content keys of this project, from ONE read of its
    `events.jsonl` that also judges the ledger (#1132 PR 10b, D10.4).

    A forgotten value is kept out of a checkpoint by the keys this returns,
    so a write that cannot read the tombstones must not guess "none": an
    unproven ledger (TRANSIENT or any UNREADABLE) raises `jsonl.Refused` for
    an ADMISSION or a HUMAN write before a byte lands, and a CURE (forget's
    own rewrite) goes through on the good lines. DEGRADED is proven. An
    unknown project has no ledger and no keys."""
    path = _events_path(_resolved(project_dir))
    if path is None:
        return set()
    result = jsonl.read(path)
    write = surfaces.write_posture(surfaces.bucket_ledger("events.jsonl"),
                                   writer, result.health.value)
    if write is surfaces.WritePosture.REFUSE:
        raise jsonl.Posture(result.health, result.detail, result.undecodable,
                            write, "events.jsonl", result.cannot_scan,
                            writer is Writer.ADMISSION).refusal()
    return _tombstoned_keys(result.rows)


def admission_state(project_dir) -> tuple[str, str] | None:
    """(state, hint) when this project's events ledger is NOT proven, so an
    admission would be refused, else None. The same judgement
    `admission_gate` makes, as a value instead of a raise, for the serialize
    ledger's classifier (D10.4)."""
    path = _events_path(_resolved(project_dir))
    if path is None:
        return None
    judged = jsonl.posture(path, "events.jsonl", Writer.ADMISSION)
    if judged.write is not surfaces.WritePosture.REFUSE:
        return None
    refusal = judged.refusal()
    return refusal.state, refusal.hint


def ledger_file(project_dir, name: str):
    """The path of the bucket ledger `name` ("amendments.jsonl") of this
    project, or None when the project names no bucket. The one place a verb
    resolves a ledger path from a project directory."""
    bucket = bucket_dir(_resolved(project_dir))
    return bucket / name if bucket else None


def emitters_open(project_dir) -> bool:
    """May a machine row be written to this project's events ledger? One
    judgement for the EMITTER class (D10.4): False when the ledger is not
    proven, where every emitted row would be SKIPPED anyway. Capture asks once
    before it emits instead of every row paying for its own read, and, on a
    transient ledger, for its own retries. An unknown project has no ledger
    and answers True, as it never blocked anything."""
    path = _events_path(_resolved(project_dir))
    if path is None:
        return True
    return jsonl.posture(path, "events.jsonl", Writer.EMITTER).write is (
        surfaces.WritePosture.PROCEED)


def admission_preflight(project_dir) -> None:
    """Refuse an admission BEFORE the model is called when this project's
    events ledger is not proven (D10.4). The ledger is judged once more by
    `write_checkpoint`, which stays the enforcing point; this is only the
    check that costs nothing. Raises `jsonl.Refused(admission=True)`."""
    admission_gate(_resolved(project_dir), Writer.ADMISSION)


def write_checkpoint(session_id: str, checkpoint: dict, project_dir=None,
                     allow_disabled: bool = False,
                     rotate: bool = True,
                     admit: bool = False, *, writer: Writer) -> Path | None:
    """Write the session checkpoint + the global latest pointer, and — when the
    project is known — the per-project latest pointer too. The global pointer is
    kept for backward compatibility (pre-routing consumers and the fallback).

    Each latest pointer is rotated first (#33 Phase 1): the previous latest is
    retained as prev-1.json, keeping the last DAIMON_CHECKPOINT_HISTORY writes.

    Kill switch (#421): the FIRST gate, before any directory is even created —
    disabled means no belief mutations, one consistent answer at the write
    boundary regardless of entry point (hook, CLI serialize, model-authored
    write-checkpoint, anchor rewrite). Refusal is a None return, never an
    exception — the same never-fatal posture as the ledger appenders. The ONE
    exemption is `allow_disabled=True`, passed only by cli._cmd_forget's
    rewrite: the maintainer ratified that deletion must still work while
    disabled (the deletion promise outranks "disabled writes nothing").

    `writer` (#1132 PR 10b) is who is writing and is required: ADMISSION for
    capture and the stdin `write-checkpoint`, HUMAN for `anchor --attach`,
    CURE for forget's own rewrite. The events ledger is read once, before any
    write (`admission_gate`): an unproven one refuses ADMISSION and HUMAN
    with `jsonl.Refused`, and never an empty forgotten set.

    `admit=True` (#693) marks this write as an ADMISSION of new cognitive
    content — passed ONLY by the two admission callers (capture.run, the
    `write-checkpoint` stdin path) — and switches on the ruling echo filter.
    Rewrite callers stay at the default: `daimon anchor` must not strip
    previously-admitted items, and the forget rewrite must not retroactively
    delete outside its own contract."""
    if config.is_disabled() and not allow_disabled:
        return None
    project_dir = _resolved(project_dir)
    # D10.4: the one read of events.jsonl, before any directory or file is
    # made, so a refused write leaves nothing behind.
    forgotten = admission_gate(project_dir, writer)
    # The claim comes after the gate (a refused write leaves nothing behind) and
    # before the first stamp: the signed `project_slug`, the flat file's bucket
    # and the pointer directory all take the ref's one name.
    project_dir = identity.claim(project_dir) or project_dir
    d = config.checkpoint_dir()
    d.mkdir(parents=True, exist_ok=True)
    path = _contained_path(d, session_id)
    # Stamp schema version + a fallback `created` here so every write path gets
    # them. cli serialize stamps `created` from the transcript's session end
    # BEFORE calling (#123); the setdefault-now covers the remaining paths (hooks,
    # raw write-checkpoint), keeps re-writes/rotation idempotent (a checkpoint
    # carrying its own stamp is never re-stamped), and lets readers prefer
    # `created` over file mtime, which pointer rotation rewrites (#93).
    checkpoint.setdefault("format_version", serializer.PROMPT_VERSION)
    checkpoint.setdefault("created", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    # Stamp the team author (#111) the same idempotent way — resolved in config so
    # store stays free of the git/subprocess dependency (scar 0). Present on every
    # checkpoint so read_team can attribute it later, even when team-write is off.
    checkpoint.setdefault("author", config.author())
    # #421: the ordered admission pipeline — redact, then the #402 value-keyed
    # forget gate (drop any item whose canonical value was forgotten for this
    # project BEFORE it is stamped, signed, indexed, or mirrored; the gate runs
    # after redaction so the compared text matches the stored post-redaction
    # text the forget command keyed the tombstone on), then id-stamping — lives
    # in policy.admit_checkpoint, pure by contract. The forgotten-keys ledger
    # read is its one I/O dependency, so it happens HERE and is injected.
    forget_dropped = policy.admit_checkpoint(checkpoint, forgotten)
    if forget_dropped:
        # #404: account each suppression on the telemetry ledger. Best-effort
        # (never fatal) — a hit record must never fail the capture it observes.
        record_forget_hits(forget_dropped, project_dir)
    if admit:
        _drop_ruling_echoes(checkpoint, project_dir)
    # Stamp project attribution the same idempotent way. Bucket pointers rotate
    # away after `history` writes, so pointer-derived attribution EXPIRES — a
    # session older than the pointer window would lose its project forever and
    # scoped recall could never surface it again (the exact "forgotten prior
    # work" proactive recall exists for). Team copies already carry this stamp
    # (#111); this makes the local flat file carry it too. Never stamped when
    # the project is unknown — a wrong slug is worse than none.
    slug = bucket_of(project_dir)
    if slug:
        checkpoint.setdefault("project_slug", slug)
        # #672: the slug is a lossy flattening (slash, space, and hyphen all
        # collapse to "-"), so the directory's real name is recoverable only
        # here, at the write boundary. Optional additive field; readers fall
        # back to slug-derived display when absent. Guarded by `slug` so the
        # unknown-project convention stays: absent field = unknown.
        # The bound folder's name: a linked worktree is its main's project.
        name = Path(getattr(project_dir, "home", project_dir)).name
        if name:
            checkpoint.setdefault("project_name", name)
    # Stamp the git branch at capture time (#222), same idempotent setdefault
    # shape. Capture-side only — read-side filtering is a follow-up. Resolved
    # from `project_dir` (the session's OWN project), never os.getcwd(): heal
    # re-serializes from the FAILED session's project on purpose
    # (cli._run_serialize routes to it deliberately, not the heal-time cwd).
    # Absent (never None/empty) when project_dir is None, isn't a git repo, or
    # HEAD is detached — absent field = unknown, same convention as project_slug.
    branch = config.git_branch(project_dir)
    if branch:
        checkpoint.setdefault("git_branch", branch)
    # Birth stamps (#126) need the previous latest BEFORE this write moves it.
    # read_latest never raises (returns None on absent/torn pointers). When the
    # _stamp_first_seen PERSISTS what it reads (#139), so this read is the
    # own-stream one: a known project inherits nothing foreign, an unknown
    # project keeps the global pointer as its own prior (#126 legacy).
    _stamp_first_seen(checkpoint, read_own_stream_latest(project_dir))
    # Signed provenance receipt (#204): decide + prep key material BEFORE the blob
    # is serialized, so the `receipts` era marker rides INSIDE the signed bytes
    # (outputs_hash covers the exact blob). plan_mint returns None (and stamps
    # nothing) when the feature is off or a receipt can't be produced — gate off,
    # no transcript_hash, no CLI/openssl/seed — so serialize proceeds receiptless.
    # The sidecar itself is written AFTER the checkpoint file succeeds (below).
    # setdefault: a re-write of an already-marked checkpoint keeps its marker.
    receipt_plan = receipts.plan_mint(checkpoint)
    if receipt_plan is not None:
        checkpoint.setdefault("receipts", True)
    blob = json.dumps(checkpoint, indent=2, ensure_ascii=False)
    history = config.checkpoint_history()
    _atomic_write(path, blob)
    # Guard each latest pointer independently (#123): a heal of an old session
    # writes its per-session file above but must not steal "latest" from a newer
    # session. Rotation is skipped together with the write so prev-N history
    # doesn't churn on a blocked update.
    new_epoch = _created_epoch(checkpoint.get("created"))
    # The regress check + rotation + latest write is one critical section per
    # pointer dir (#31 item 2): unguarded, two sessions ending together can
    # interleave the steps — clobbering the prev-N chain or letting an older
    # write win latest. _pointer_lock serializes it; on lock failure the
    # sequence proceeds unguarded (pre-lock behavior, fail-open).
    _advance_pointers(d, blob, new_epoch, rotate, history)
    pdir = ensure_bucket(project_dir)  # #1337: dir + root, first writer wins
    if pdir is not None:
        _record_ledger_census(pdir.name)  # #1132: one census per bucket, ever
        _advance_pointers(pdir, blob, new_epoch, rotate, history)
    # Mint the receipt now that the checkpoint file is durably on disk (#204):
    # outputs_hash covers those exact bytes. Best-effort and self-contained —
    # receipts.mint swallows every failure — so it can never affect the write /
    # pointers / GC above, nor this function's rc.
    if receipt_plan is not None:
        receipts.mint(receipt_plan, checkpoint, blob, path)
    # Opportunistic retention: serialize already succeeded, so pruning old
    # per-session files here never touches the read/briefing hot path (#92).
    _gc_checkpoints(d, config.checkpoint_keep())
    # Team mirror (#111): opt-in, best-effort, GC-untouched. Runs LAST so it can
    # never affect the local write / pointers / GC above, nor this function's rc.
    if config.team_enabled():
        _dual_write_team(session_id, checkpoint, project_dir)
    return path


def attach_anchor(project_dir, locator: tuple, anchor: dict, *,
                  text: str | None = None) -> Path | None:
    """Patch `anchor` into ONE item of the own latest checkpoint and rewrite it
    (`anchor --attach`). `locator` is `(section, key, index)` of the item in
    the RAW own body (`index` is None for the singleton `active_topic`): ids
    do not cover the singleton, and a position in a view-filtered body would
    not be one in the file. The body is read raw here, patched in place and
    rewritten whole, so every byte the view withholds from a reader (a
    quarantined item) stays where it was. `text`, when given, is the visible
    text the caller chose and must still be the item's: a body that changed
    since the match refuses instead of anchoring the wrong item.

    Raises `LookupError` (no checkpoint, locator or text no longer resolves)
    or `ValueError` (the checkpoint has no session id to rewrite under).
    Returns what `write_checkpoint` returns: the path, or None when the write
    boundary refused (kill switch). `jsonl.Refused` propagates from the judged
    admission."""
    project_dir = _resolved(project_dir)
    body = read_latest_body(project_dir=project_dir, route=Route.OWN,
                            admit=Admit.ANY)
    if not isinstance(body, dict):
        raise LookupError("no checkpoint")
    section, key, index = locator
    block = body.get(section)
    value = block.get(key) if isinstance(block, dict) else None
    if index is None:
        item = value
    elif isinstance(value, list) and 0 <= index < len(value):
        item = value[index]
    else:
        item = None
    if not isinstance(item, dict):
        raise LookupError("item not found")
    if text is not None and str(item.get("text", "")) != text:
        raise LookupError("item changed")
    session_id = str(body.get("session_id", "")).strip()
    if not session_id:
        raise ValueError("latest checkpoint has no session_id; cannot re-write")
    item["anchored_to"] = anchor
    return write_checkpoint(session_id, body, project_dir=project_dir,
                            writer=Writer.HUMAN)


def global_pointer_readable() -> bool:
    """Whether a DISPLAY read may consult the global pointer, the newest
    checkpoint of ANY project (#1223). Never on a tenant-scoped home: a caller
    there reads its own bucket or nothing. The persist path does not ask: it
    reads the pointer directly (`read_own_stream_latest`)."""
    return not config.tenant_scoped()


def global_latest_path() -> Path | None:
    """Where the global latest pointer lives (may not exist yet), or None
    where a display may not look at it (`global_pointer_readable`)."""
    if not global_pointer_readable():
        return None
    return config.checkpoint_dir() / _LATEST


def project_latest_path(project_dir) -> Path | None:
    """Where a project's latest pointer lives, or None if project unknown."""
    bucket = bucket_dir(_resolved(project_dir))
    return bucket / _LATEST if bucket else None


def sibling_buckets(project_dir) -> list[dict]:
    """Phantom CHILD buckets of project_dir: buckets that hold history a
    subdirectory of this project split off (the #74 shape, and a linked
    worktree's own bucket). Pure file-ops, never raises. Returns [] when the
    project is unknown or the checkpoint dir is absent.

    A bucket that records a root is a child exactly when that root lies
    strictly BELOW this project, separator-bounded (`buckets_under`): its name
    says nothing, since a rebound bucket keeps its permanent name and a lossy
    twin is born under `<S>-6hex` while living somewhere else entirely. A
    bucket that records no root keeps the old rule: `<bucket>-<suffix>`."""
    project_dir = _resolved(project_dir)
    slug = bucket_of(project_dir)
    if not slug:
        return []
    prefix = slug + "-"
    d = config.checkpoint_dir()
    below = ({name for name, _root in buckets_under(str(project_dir))}
             if os.path.isabs(str(project_dir)) else set())
    try:
        entries = sorted(d.iterdir())
    except OSError:
        return []
    out: list[dict] = []
    for child in entries:
        if child.name == slug:
            continue
        if bucket_root(child.name):
            if child.name not in below:
                continue
        elif not child.name.startswith(prefix):
            continue
        latest = child / _LATEST
        try:
            mtime = latest.stat().st_mtime
        except OSError:
            continue  # no latest.json in this bucket
        try:
            sid = json.loads(latest.read_text(encoding="utf-8")).get("session_id")
        except (OSError, json.JSONDecodeError, AttributeError):
            sid = None
        out.append({"slug": child.name, "path": str(latest),
                    "session_id": sid, "mtime": mtime})
    return out


@dataclasses.dataclass(frozen=True)
class BucketDirs:
    """The directories directly under the checkpoint dir, split by what
    `scope.classify_dir` says they are: `buckets` (sorted paths) and `strays`
    (sorted names that are neither a bucket nor a known store-internal
    directory). Store-internal directories are in neither."""

    buckets: tuple[Path, ...]
    strays: tuple[str, ...]


def bucket_dirs() -> BucketDirs:
    """THE enumeration of buckets: a directory is a bucket if and only if
    `scope.parse_bucket` accepts its name (#1294). A stray directory is never
    read as a bucket; `view.projects_notes` reports it. Pure file-ops, never
    raises."""
    try:
        entries = sorted(config.checkpoint_dir().iterdir())
    except OSError:
        return BucketDirs((), ())
    buckets: list[Path] = []
    strays: list[str] = []
    for child in entries:
        if not child.is_dir():
            continue
        kind = scope.classify_dir(child.name)
        if kind is scope.DirKind.BUCKET:
            buckets.append(child)
        elif kind is scope.DirKind.STRAY:
            strays.append(child.name)
    return BucketDirs(tuple(buckets), tuple(strays))


def list_buckets(only=None) -> list[dict]:
    """Every per-project bucket in the checkpoint dir, for `daimon projects`
    (#243): [{slug, checkpoint, mtime}], unsorted — ordering is a display
    concern. A bucket is any subdir holding a latest.json; flat per-session
    files and the global pointer are not buckets. Torn/corrupt pointers are
    listed with checkpoint=None (the bucket exists — hiding it would read as
    "no such project"), matching the module's tolerant readers. `only`, when
    given, names the buckets to list: any other child is skipped before its
    pointer is touched, so a caller that may list only some buckets never
    opens the rest. Pure file-ops, never raises."""
    out: list[dict] = []
    for child in bucket_dirs().buckets:
        if only is not None and child.name not in only:
            continue
        latest = child / _LATEST
        try:
            mtime = latest.stat().st_mtime
        except OSError:
            continue  # not a dir, or a bucket that never got a pointer
        try:
            cp = json.loads(latest.read_text(encoding="utf-8"))
            if not isinstance(cp, dict):
                cp = None
        except (OSError, json.JSONDecodeError):
            cp = None
        out.append({"slug": child.name, "checkpoint": cp, "mtime": mtime})
    return out


def transcript_unchanged(session_id: str, transcript_hash: str | None) -> bool:
    """True when `transcript_hash` matches the `transcript_hash` already stamped
    on the PER-SESSION checkpoint for `session_id` (#185): the identical-bytes
    guard both serialize entry points (cli._run_serialize, hooks.on_session_end)
    call BEFORE any LLM work, so a duplicate/late SessionEnd on an unchanged
    transcript (e.g. a `claude --resume` fork's dead original session) is
    skipped instead of burning a full LLM call to reproduce a byte-identical
    checkpoint. Fail-open on every edge — no fresh hash, no existing checkpoint,
    or a missing/malformed stored hash all return False (proceed with a normal
    serialize); only an exact hex-digest match, computed the same way
    (transcript.file_sha256, over raw pre-render bytes — #125), justifies a skip.

    #293: identical bytes alone are not enough — the guard's own rationale is
    "identical bytes AND identical prompt ⇒ identical output ⇒ skip", and it
    never checked the second half. A checkpoint stamped under an older
    `serializer.PROMPT_VERSION` cannot be reproduced by the current prompt, so
    it is stale, not a duplicate-SessionEnd case, and must not be skipped — this
    is what makes the format-drift warning's "re-serialize to refresh" remedy
    actually work. A legacy checkpoint with no `format_version` at all (pre-#93)
    can't be confirmed to match the current prompt either, so — consistent with
    every other uncertain edge here — it also fails open (no skip)."""
    if not transcript_hash:
        return False
    existing = read_checkpoint(session_id)
    if not existing:
        return False
    stored = existing.get("transcript_hash")
    if not isinstance(stored, str) or not stored:
        return False
    if existing.get("format_version") != serializer.PROMPT_VERSION:
        return False
    return stored == transcript_hash


def read_checkpoint(session_id: str) -> dict | None:
    try:
        path = _contained_path(config.checkpoint_dir(), session_id)
    except ValueError:
        return None
    if not path.exists():
        return None
    # Torn/corrupt file is treated as absent, matching the module's tolerant
    # readers (_pointer_regresses, _file_recency, sibling_buckets) (#139).
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


class Meta(NamedTuple):
    """The envelope of a checkpoint file: the code-owned keys
    `field_table.ENVELOPE_RULES` declares, plus `session_id`, and no item
    field of any kind (#1132). Every value is None when the file lacks it."""

    session_id: str | None
    created: str | None
    author: str | None
    format_version: str | None
    project_slug: str | None
    project_name: str | None
    git_branch: str | None
    source: str | None
    transcript_hash: str | None
    receipts: bool | None
    team_project: str | None


def read_meta(path) -> "Meta | None":
    """The envelope of a pointer (`latest.json`, `prev-N.json`) or a session
    file, or None when the file is missing, torn or not a JSON object. The
    file is parsed whole, but only the envelope keys leave this function, so
    a caller that wants to know WHEN or WHO cannot be handed a withheld
    value by accident."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return Meta(*(data.get(name) for name in Meta._fields))


class Route(enum.Enum):
    """Which pointers a latest-read may consult (#795). Deliberately not a
    str mixin: a bare route="own" must raise, never silently match."""

    OWN = "own"                            # the project's own bucket pointer only
    OWN_ELSE_GLOBAL = "own_else_global"    # own first, global if own yields nothing


class Admit(enum.Enum):
    """Which payloads a latest-read may return as a body (#795). Ownership is
    a PAYLOAD fact decided by the `project_slug` stamp, independent of which
    pointer produced the value — that split is the whole point (#784/#791).

    #791's taxonomy, which OWN_OR_UNROUTED encodes: the global pointer holds
    three different things and only one is foreign — the project's own
    checkpoint (always fine), an UN-ROUTED checkpoint written before a project
    was known and stamped with nobody (stays readable so pre-routing stores
    keep working), and another project's checkpoint (the one to refuse).
    Membership is decided the way team fan-in decides it, by the payload's own
    stamp, never by which pointer the read came through."""

    ANY = "any"
    OWN_OR_UNROUTED = "own_or_unrouted"    # + checkpoints belonging to nobody (#791)


@dataclasses.dataclass(frozen=True)
class Marker:
    """What a refused payload leaves behind: the two header fields `brief`
    already prints, and NOTHING more. Stdout is a write (scar 0055) — a wider
    marker would copy foreign content into this project's checkpoint."""

    slug: str | None
    created: str | None


@dataclasses.dataclass(frozen=True)
class ReadResult:
    """One read, both facts. `fell_back` is a pure ROUTE fact: the global
    pointer yielded an OBJECT (never "parseable", never "produced the value" —
    a refused payload still sets it). `refused` is the PAYLOAD fact: set iff
    ADMIT rejected a payload the route found. This type must never reach the
    17 body-only call sites: it is truthy, not None and not a dict, so a
    dropped `.checkpoint` there is a clean wrong answer, not an error."""

    checkpoint: dict | None
    fell_back: bool
    refused: Marker | None


def _read_pointer_object(path) -> dict | None:
    """The pointer's payload iff it is a JSON object. Absent, torn (#139) and
    valid-but-non-object (#817) all read as None: "yields nothing" is ONE
    state with three faces, and the contract table asserts them identical."""
    if not path.exists():
        return None
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return got if isinstance(got, dict) else None


def _admit_payload(checkpoint: dict, slug, admit: "Admit", fell_back: bool) -> "ReadResult":
    if admit is Admit.OWN_OR_UNROUTED:
        # Verbatim the shipped comparison: None / "" / whitespace / falsy
        # stamps all read as un-routed, and a non-string stamp is coerced
        # before comparing. Refuse only when BOTH sides are truthy and
        # unequal — an identity-less reader (falsy slug) refuses nothing,
        # because nothing is foreign to a session with no project identity.
        stamped = str(checkpoint.get("project_slug") or "").strip()
        if slug and stamped and not stamp_matches(stamped, slug):
            created = str(checkpoint.get("created") or "").strip() or None
            return ReadResult(None, fell_back, Marker(slug=stamped, created=created))
    return ReadResult(checkpoint, fell_back, None)


def _scoped_read(project_dir, route: "Route", admit: "Admit") -> "ReadResult":
    """THE latest-read for DISPLAY (#795): every projection below goes through
    here, so there is exactly one implementation of route and admit.

    A project with no slug reads nothing on either route (#1223): there is no
    bucket to prefer and no way to say which checkpoint is foreign to it. The
    global pointer is only consulted for a project that has an identity, only
    on `Route.OWN_ELSE_GLOBAL`, and never on a tenant-scoped home. The persist
    path is not a display read and does not come through here
    (`read_own_stream_latest`)."""
    if not isinstance(route, Route):
        raise TypeError(f"route must be a Route, got {route!r}")
    if not isinstance(admit, Admit):
        raise TypeError(f"admit must be an Admit, got {admit!r}")
    d = config.checkpoint_dir()
    bucket = bucket_dir(project_dir)
    if bucket is None:
        return ReadResult(None, False, None)
    slug = bucket.name
    got = _read_pointer_object(bucket / _LATEST)
    if got is not None:
        return _admit_payload(got, slug, admit, fell_back=False)
    if route is Route.OWN or not global_pointer_readable():
        return ReadResult(None, False, None)
    got = _read_pointer_object(d / _LATEST)
    if got is None:
        return ReadResult(None, False, None)
    return _admit_payload(got, slug, admit, fell_back=True)


def read_latest_body(project_dir=None, *, route: "Route", admit: "Admit") -> dict | None:
    """The latest checkpoint BODY under an explicit route and admit, or None.

    Same return type as `read_latest`, for the call sites that only want the
    body. Both keywords are required with no default so an omitted argument is
    a TypeError instead of a silently unsafe answer. Callers that need to know
    HOW the value arrived use `read_latest_result` instead — the choice is
    "do I reference `fell_back`?", nothing else."""
    project_dir = _resolved(project_dir)
    return _scoped_read(project_dir, route, admit).checkpoint


def read_latest_result(project_dir=None, *, route: "Route", admit: "Admit") -> "ReadResult":
    """`read_latest_body` plus the route fact, as a `ReadResult` — for the one
    caller (`brief`) that must LABEL a fallback rather than infer it (#787,
    scar 0058). Everyone else takes the body projection above."""
    project_dir = _resolved(project_dir)
    return _scoped_read(project_dir, route, admit)


def read_own_stream_latest(project_dir=None) -> dict | None:
    """The previous checkpoint of THIS stream, for the persist path (#126).

    A KNOWN project inherits only its own bucket (a foreign `first_seen` must
    never be carried); an UNKNOWN project keeps the global fallback because
    the global pointer IS that stream's own prior checkpoint (pre-routing
    legacy). Takes NO policy argument on purpose: nothing an env var can
    reach may change what write_checkpoint persists."""
    bucket = bucket_dir(_resolved(project_dir))
    d = config.checkpoint_dir()
    return _read_pointer_object(bucket / _LATEST if bucket else d / _LATEST)


# The legacy surface — read_latest(fallback=) and read_latest_reportable —
# was deleted at #795 stage 4. fallback named a mechanism while callers
# reasoned about a policy; four defects shipped from its default (#785 #788
# #790 #792). Route and Admit above are the replacement, both required.


# ---- team memory (#111): opt-in shared mirror, derive-never-write shared state ----

# Phase 1 has a single local remote-slug; Phase 3 (#113) adds synced remotes as
# sibling dirs — git CLONES managed by teamsync (read_team fans in across ALL).
_TEAM_LOCAL_REMOTE = "local"


def _team_write_slugs(project_dir) -> list[str]:
    """Which remote-slug dir(s) _dual_write_team targets (#387). Each sidecar
    clone (detected purely by the presence of a .git entry — clone LISTING
    stays git/subprocess-free) declares its own membership in daimon-team.toml,
    and that allowlist is the router: the checkpoint goes into EVERY sidecar
    that grants this project membership, and to the Phase 1 'local' dir when
    none does (withheld, never lost — the #279 default-closed semantics are
    unchanged; only routing among willing sidecars is new).

    Single remote keeps the exact #279 contract, including the
    DAIMON_TEAM_PROJECT env grant. With MULTIPLE remotes the env grant is
    ignored for routing (honor_env=False): it is machine-global and cannot
    say which remote it means — honoring it would broadcast every project on
    the machine into every team. Never raises."""
    try:
        clones = [
            p.name for p in config.team_dir().iterdir()
            if p.is_dir() and p.name != _TEAM_LOCAL_REMOTE and (p / ".git").exists()
        ]
    except OSError:
        return [_TEAM_LOCAL_REMOTE]
    if not clones:
        return [_TEAM_LOCAL_REMOTE]
    if len(clones) == 1:
        ok = teamproject.in_scope(project_dir, config.team_dir() / clones[0])
        return clones if ok else [_TEAM_LOCAL_REMOTE]
    if config.team_project():
        log.warning(
            "daimon team: DAIMON_TEAM_PROJECT cannot route among %d remotes "
            "— grant membership in each sidecar's daimon-team.toml instead",
            len(clones))
    dests = sorted(
        c for c in clones
        if teamproject.in_scope(project_dir, config.team_dir() / c,
                                honor_env=False)
    )
    return dests or [_TEAM_LOCAL_REMOTE]


def _dual_write_team(session_id: str, checkpoint: dict, project_dir) -> None:
    """Mirror a just-written checkpoint into the shared team dir (opt-in, #111):
        <team_dir>/<remote-slug>/projects/<seg…>/authors/<author-slug>/<sid>.json
    under the #200 logical project path when one resolves, else the legacy flat
        <team_dir>/<remote-slug>/authors/<author-slug>/<sid>.json
    where <remote-slug> is every scope-granting synced remote (#387), else
    'local' (see _team_write_slugs). Immutable append — NO pointers are EVER
    written here (the multi-writer git spike verdict: mutable pointers don't
    survive concurrent writers). Best-effort: never raises (mirrors the GC/log
    swallow) — a team-mirror failure must not fail the serialize that already
    succeeded.

    Stamps `project_slug` onto a COPY of the checkpoint so read_team can filter by
    project without a pointer, plus `team_project` (the "/"-joined logical path,
    #200) on nested writes; the local blob is left clean (no project routing of
    its own)."""
    try:
        # Full project_slug munging, NOT _safe_name: _safe_name maps "a/b" and
        # "a_b" to the same dir (silent two-humans merge in read_team) and lets
        # Windows-hostile chars (:*?<>|) through. project_slug munges every
        # non-word char to '-'. Post-munge collisions ("a b" vs "a-b") remain a
        # documented edge — distinct humans colliding there is unrealistic.
        author_slug = scope.segment(config.author()) or "unknown"
        # #279 default-closed membership + #387 scope routing live together in
        # _team_write_slugs: every sidecar whose daimon-team.toml grants this
        # project receives the checkpoint; none willing -> the local mirror
        # (withheld from remotes, never lost). Multi-destination is safe by
        # construction: paths are append-only and per-author.
        # #200: env/config/origin-derived logical path (segments are munged in
        # teamproject and can never escape the sidecar); None = flat era.
        segs = teamproject.resolve(project_dir)
        # Shallow copy is deliberate and sufficient: only top-level keys are
        # stamped below; nested structures are never mutated on this path.
        blob = dict(checkpoint)
        blob.setdefault("project_slug", bucket_of(project_dir))
        if segs:
            blob.setdefault("team_project", "/".join(segs))
        payload = json.dumps(blob, indent=2, ensure_ascii=False)
        for slug in _team_write_slugs(project_dir):
            base = config.team_dir() / slug
            if segs:
                d = base.joinpath("projects", *segs, "authors", author_slug)
            else:
                d = base / "authors" / author_slug
            d.mkdir(parents=True, exist_ok=True)
            _atomic_write(d / f"{_safe_name(session_id)}.json", payload)
    except OSError:
        pass


def team_retention_cutoff() -> float | None:
    """Epoch floor for the team-view retention window (#113), or None when
    retention is disabled (DAIMON_TEAM_RETENTION_DAYS=0). The SINGLE source for
    every team-dir reader — read_team and the recall index (#120) must agree on
    which teammate checkpoints have aged out."""
    days = config.team_retention_days()
    return (time.time() - days * 86400) if days > 0 else None


def _team_author_dirs(remote: Path) -> list[Path]:
    """Every authors/<author-slug> dir under one remote, BOTH eras (#200):
    legacy flat authors/* plus nested projects/**/authors/* at any depth.
    Descent stops at each authors/ dir — author dirs hold only checkpoint
    files, never further layout. Pure file-ops, never raises."""
    out: list[Path] = []
    try:
        out.extend(p for p in (remote / "authors").iterdir() if p.is_dir())
    except OSError:
        pass
    for cur, dirnames, _files in os.walk(remote / "projects"):
        if Path(cur).name == "authors":
            out.extend(Path(cur) / name for name in sorted(dirnames))
            dirnames[:] = []
    return out


def read_team(project_dir=None) -> list[tuple[str, dict]]:
    """Newest checkpoint per author in the shared team dir, for the given project.

    Fan-in across every remote-slug, BOTH layout eras (#200) combined:
      - projects/<candidate…>/authors/* — the logical-path era, for EVERY
        candidate path (teamproject.read_candidates: the winning tier PLUS the
        lower tiers' paths when they differ — a repo mapped or env-overridden
        AFTER it synced keeps its earlier nested history readable, never
        orphaned). The path IS the project filter, so no stamp check is needed
        (and several repos mapped to one logical project share one read pool
        by construction).
      - authors/*                       — the legacy flat era, filtered by the
        stamped `project_slug` as always ("old flat sidecars stay readable
        forever; no migration")
    When no logical path resolves (teamproject tier 4), only the legacy era is
    read — exactly the pre-#200 behavior.

    Derive-at-read — there are no pointers to trust: the newest checkpoint per
    author is chosen by the #93 `created` stamp (file mtime fallback, via
    _file_recency), exactly as the local GC ranks files. Returns
    [(author, checkpoint), ...] newest-first by each author's newest checkpoint.

    Legacy project filter: only checkpoints whose stamped `project_slug` matches
    this project's slug. An unknown project (slug None) reads nothing (#1223).

    Retention (#113): checkpoints older than DAIMON_TEAM_RETENTION_DAYS (by the
    same _file_recency the ranking uses; 0 = keep all) are skipped AT READ TIME
    only — NO physical deletes, ever: the shared branch is append-only and
    deletes race appends (spike verdict).

    Inbound gate (#423): content from a synced remote passes
    policy.admit_foreign before it can reach the result — scope membership
    (the same teamproject.in_scope answer the outbound router uses, default
    closed), local re-redaction, the local forget tombstones, and the foreign
    verbatim->inferred trust clamp. In-memory only: sidecar files are never
    rewritten. The machine-local mirror ('local') is this machine's own
    writes and stays ungated, as do this author's own dual-written copies
    synced back through a clone (their verbatim claims ARE locally
    verifiable).

    Pure file-ops, never raises — a missing/broken/torn team dir yields []."""
    project_dir = _resolved(project_dir)
    own_events = _events_path(project_dir)
    if own_events is not None and jsonl.read(own_events).health in (
            jsonl.Health.TRANSIENT, jsonl.Health.UNREADABLE):
        # This project's own tombstones cannot all be known, so a teammate's
        # copy of a value it forgot could not be told from any other: no
        # foreign checkpoint is admitted (the mirror of an unproven author).
        return []
    want_slug = bucket_of(project_dir)
    if want_slug is None:
        return []
    want_stamps = stamp_slugs(want_slug)
    root = config.team_read_dir()
    if root is None:
        return []   # team off: a teammate's files are not read to be shown
    cutoff = team_retention_cutoff()
    candidates = teamproject.read_candidates(project_dir)
    # #600 slice B: a teammate's published tombstone suppresses their value
    # here too. Always on — suppression is not deletion, it costs a teammate
    # nothing but the sight of a value they asked to be forgotten, and their
    # own scrubbed file may not have reached this clone yet.
    foreign_tombs = foreign_tombstones()
    forgotten = forgotten_content_keys(project_dir) | foreign_tombs.keys
    self_author = scope.segment(config.author())
    # author-slug (dir identity, one per author) -> (recency, author, checkpoint)
    best: dict[str, tuple[float, str, dict]] = {}

    def _consider(adir: Path, check_stamp: bool, member) -> None:
        if member is not None and adir.name in foreign_tombs.unproven:
            # O3: a teammate whose published forgets cannot be read is not
            # admitted; "no tombstone found" would prove nothing.
            return
        try:
            files = [p for p in adir.iterdir()
                     if p.is_file() and p.suffix == ".json"]
        except OSError:
            return
        for p in files:
            try:
                cp = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue  # torn/foreign file — skip, never crash the fan-in
            if not isinstance(cp, dict):
                continue
            if check_stamp and cp.get("project_slug") not in want_stamps:
                continue
            rec = _file_recency(p)
            if cutoff is not None and rec < cutoff:
                continue  # aged out of the read window; file stays on disk
            if member is not None \
                    and scope.segment(str(cp.get("author") or adir.name)) \
                    != self_author:
                cp = policy.admit_foreign(
                    cp, member=member, forgotten_keys=forgotten,
                    redact_fn=redact.redact_text)
                if cp is None:
                    continue  # not admitted; the file stays on disk untouched
            key = adir.name
            if key not in best or rec > best[key][0]:
                best[key] = (rec, cp.get("author") or adir.name, cp)

    try:
        remotes = list(root.iterdir())
    except OSError:
        return []
    # #423 scope, mirroring _team_write_slugs: with a single synced clone the
    # DAIMON_TEAM_PROJECT env grant counts as explicit intent; with several it
    # cannot say which remote it means, so only each sidecar's toml answers.
    clones = [r for r in remotes if r.is_dir()
              and r.name != _TEAM_LOCAL_REMOTE and (r / ".git").exists()]
    honor_env = len(clones) <= 1
    for remote in remotes:
        # member=None -> the machine-local mirror, ungated; any other dir is
        # foreign-shaped and must earn admission (default closed, like #279).
        member = None if remote.name == _TEAM_LOCAL_REMOTE else \
            teamproject.in_scope(project_dir, remote, honor_env=honor_env)
        # Nested era (#200): only THIS project's subtrees — every candidate
        # path (winner + prior-tier locations); the paths filter.
        for segs in candidates:
            nested = remote.joinpath("projects", *segs, "authors")
            try:
                for adir in nested.iterdir():
                    _consider(adir, check_stamp=False, member=member)
            except OSError:
                pass  # no such subtree in this remote (yet)
        # Legacy flat era: stamp-filtered, readable forever.
        try:
            author_dirs = list((remote / "authors").iterdir())
        except OSError:
            continue  # not a remote-shaped dir; skip
        for adir in author_dirs:
            _consider(adir, check_stamp=True, member=member)
    ordered = sorted(best.values(), key=lambda t: t[0], reverse=True)
    return [(author, cp) for _rec, author, cp in ordered]


# ---- #102: append-only resolution events ----


def _events_path(project_dir=None):
    bucket = bucket_dir(project_dir)
    return bucket / "events.jsonl" if bucket else None


def sessions_since_count(ts: str, project_dir=None) -> int:
    """Count of distinct non-introspection sessions that have serialized a
    checkpoint POINTER (latest.json / prev-N.json) for `project_dir` with a
    `created` stamp strictly AFTER `ts`.

    Extracted from `active_handoff`'s baton consumption count (#523,
    store.py — this WAS the inline block at its old line 1698-1721): a
    crashed session never serializes, so it never counts; an introspection
    checkpoint (a /daimon-end provisional, superseded by its own
    reconstruction) is excluded so one real session is never counted twice.
    Distinct SESSION IDS are the unit, not pointer files — rotation can
    leave more than one pointer from a single re-serialize or heal.
    Fail-open: an unreadable bucket, a torn pointer, or an empty `ts`
    contributes nothing, never raises.

    Shared by `active_handoff`'s 2-session threshold and #694 PR 3's
    request staleness derivation (D3) — the SAME counting shape at a
    caller-chosen threshold, never a hardcoded 2."""
    ts = str(ts or "")
    if not ts:
        return 0
    project_dir = _resolved(project_dir)
    d = bucket_dir(project_dir)
    if d is None:
        return 0
    try:
        entries = list(d.iterdir())
    except OSError:
        return 0
    consumers = set()
    for p in entries:
        if not _POINTER_RE.match(p.name):
            continue
        try:
            ck = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(ck, dict) or ck.get("source") == "introspection":
            continue
        if str(ck.get("created") or "") > ts and ck.get("session_id"):
            consumers.add(str(ck["session_id"]))
    return len(consumers)


def active_handoff(project_dir=None) -> dict | None:
    """The project's active baton (#523), or None.

    A handoff is an AUTHORED, ref-less `handoff` event — never a cognitive
    item, so it cannot enter ranking, dedup, carry or budget trimming, and
    (scar 0025) it must never name an `item_ref`: the resolutions fold
    ignores ref-less lines (and the handoff kind), so a baton can never
    resolve an item. Latest
    handoff-kind event wins; `status: cleared` (or an empty note) retracts.

    Consumption: the baton stays active until TWO distinct non-introspection
    sessions have serialized after its write — the first post-write
    checkpoint is the writer's own session end, the second belongs to the
    session that was briefed with it. A crashed session on either side never
    serializes, so it never eats the baton; under same-project concurrency
    the baton can over-survive one session, which is the safe direction for
    a baton. Introspection checkpoints are excluded: a /daimon-end
    provisional plus its superseding reconstruction would otherwise count
    one session twice and kill the baton before any consumer saw it.
    Fail-open: unreadable files read as "no baton", never an exception."""
    project_dir = _resolved(project_dir)
    path = _events_path(project_dir)
    if path is None:
        return None
    latest = None
    for evt in jsonl.read(path).rows:
        if evt.get("kind") != "handoff" or evt.get("item_ref"):
            continue
        if latest is None or (str(evt.get("ts") or "")
                              >= str(latest.get("ts") or "")):
            latest = evt
    if (latest is None or latest.get("status") == "cleared"
            or not str(latest.get("note") or "").strip()):
        return None
    ts = str(latest.get("ts") or "")
    if sessions_since_count(ts, project_dir) >= 2:
        return None
    # `tier` is the stored row's own, from `authority.of_row`, never a flag a
    # caller passes. None is a source nobody defined; the renderers read it as
    # NOT a person's (doubt resolves away from the human tier).
    return {"ts": ts, "note": str(latest["note"]),
            "tier": authority.of_row("events", latest)}


def _ledger_path(project_dir=None):
    bucket = bucket_dir(project_dir)
    return bucket / "verification.jsonl" if bucket else None


def append_verification(item_ref: str, check: str, reason: str,
                        project_dir=None, *, claim_key: str | None = None) -> bool:
    """One appended line per REJECTION the checker made (#376): a verbatim
    quote that missed the transcript, an outcome claim with no signal cited.

    Deliberately a SECOND stream, not an `events.jsonl` row with a new `kind`.
    The current fold reads lifecycle kinds only (`LIFECYCLE_KINDS`, #1363), but
    an older daimon reading the same store still folds on `item_ref` alone and
    resolves any status outside reopen/supersede-candidate (scar 0025) — so a
    rejection written there would HIDE the very item it describes, from the
    briefing, from carry and from recall, on that reader. A downgraded item
    must stay visible and merely read as inferred.

    Stores a POINTER and a REASON CODE, never the rejected text: quote
    verification runs pre-redaction (#141), so the raw item text must not
    reach a log sink. `check` and `reason` are scrubbed anyway (defence in
    depth — a caller could pass something secret-shaped).

    Same never-fatal contract as append_event: silent no-op under the kill
    switch or an unknown project, False on OSError. A ledger write must
    never fail a capture."""
    if config.is_disabled():
        return False
    if claim_key is not None and not _valid_claim_key(claim_key):
        return False
    project_dir = identity.claim(project_dir) or project_dir
    path = _ledger_path(project_dir)
    if path is None:
        return False
    try:
        # #431: the scrub runs through policy.admit_row — same redaction as
        # before, but mounted on the policy seam so the write-audit guard can
        # correlate the row on disk with its admission.
        # World verdicts can contradict, cure, and contradict again within
        # one second. Keep the existing receipt encoding compatible.
        stamp = "%Y-%m-%dT%H:%M:%S.%fZ" if claim_key else "%Y-%m-%dT%H:%M:%SZ"
        row = {"ts": datetime.now(timezone.utc).strftime(stamp),
               "check": check, "item_ref": item_ref, "reason": reason}
        if claim_key is not None:
            row["claim_key"] = claim_key
        row = policy.admit_row(row, redact_fields=("check", "reason"))
        ensure_bucket(project_dir)  # #1337: dir + root, first writer wins
        return jsonl.append_as(path, row, Writer.EMITTER)
    except OSError:
        return False


def verification_rows(project_dir=None, *, bucket=None) -> list:
    """Parsed rejection-ledger rows, oldest first (#835) — the read half of
    append_verification, for recall's invalidated_by fold (and the parse
    loop verification_counts folds over — one loop, one failure posture,
    #836 review). `bucket` (a bucket DIRECTORY under the checkpoint dir)
    bypasses slug re-derivation entirely: recall's fold reads and binds THE
    SAME bucket, so a bucket whose name is not slug-idempotent (dots munge
    to '-') can never read a sibling bucket's ledger. Fails open to []
    (missing/corrupt/non-UTF-8 ledger, unknown project) and skips torn
    lines: a ledger read must never take an index rebuild down."""
    if bucket is not None:
        path = Path(bucket) / "verification.jsonl"
    else:
        project_dir = _resolved(project_dir)
        path = _ledger_path(project_dir)
        if path is None:
            return []
    return list(jsonl.read(path).rows)


# ---- #1184: the first confirmed and the first contradicted outcome per note --

# A SECOND stream beside verification.jsonl, on purpose. That ledger records
# problems found and its readers (`_latest_verification_verdicts`,
# `verification_counts`) would read a first confirmation as a cure or as a
# catch. This one holds at most two rows per note for the note's life.
#
# The key is `(item_ref, check, claim_key)` inside a bucket: the same note
# identity the verification fold uses. The WRITER owns first-only (it skips a
# key already on disk); the READER owns the fold (duplicates from two briefs
# that raced collapse to the earliest ts). Both fail open, as the sibling
# `verification.jsonl` does: a measurement ledger must never fail a brief.
WORLD_OUTCOMES = "worldcheck-outcomes.jsonl"
WORLD_OUTCOME_VERDICTS = frozenset({"confirmed", "contradicted"})


def _outcomes_path(project_dir=None):
    bucket = bucket_dir(project_dir)
    return bucket / WORLD_OUTCOMES if bucket else None


def first_world_outcomes(*, bucket=None, project_dir=None) -> dict:
    """{(item_ref, check, claim_key, outcome): row}, the EARLIEST row per key.

    Two briefs can both append a "first" row; the file keeps both and this
    fold keeps the earlier by ts, never by line order (equal stamps fall to
    canonical-JSON order, so any line order folds the same). A row this module
    could not have written (bad class, outcome, claim key or stamp) decides
    nothing. `bucket` is a bucket DIRECTORY, as in `verification_rows`. Fails
    open to {} (missing, corrupt or non-UTF-8 file, unknown project)."""
    if bucket is not None:
        path = Path(bucket) / WORLD_OUTCOMES
    else:
        path = _outcomes_path(_resolved(project_dir))
        if path is None:
            return {}
    first: dict = {}
    order: dict = {}  # key -> (epoch, canonical JSON) of the row kept
    for row in jsonl.read(path).rows:
        ref, check, outcome = (row.get("item_ref"), row.get("check"),
                               row.get("outcome"))
        if not (isinstance(ref, str) and ref and check in WORLD_CHECKS
                and outcome in WORLD_OUTCOME_VERDICTS
                and _valid_claim_key(row.get("claim_key"))):
            continue
        epoch = _verification_epoch(row.get("ts"))
        if epoch is None:
            continue
        key = (ref, check, row["claim_key"], outcome)
        rank = (epoch, json.dumps(row, sort_keys=True, ensure_ascii=False))
        if key not in order or rank < order[key]:
            order[key] = rank
            first[key] = row
    return first


def append_world_outcomes(rows, project_dir=None) -> bool:
    """Append the outcomes of `rows` that are the FIRST of their kind for
    their note, in ONE write. A row is `(item_ref, check, outcome, claim_key)`
    with `check` a world class and `outcome` "confirmed" or "contradicted".
    Returns whether anything landed.

    The bucket's file is read once, here, to learn which keys exist; a brief
    that races another can still write a key the other just wrote, which the
    reader's fold absorbs (one duplicate row, never a repeat per brief).
    Pointer and hash only: nothing here can carry the note's text. Same
    never-fatal contract as `append_verification`: a no-op under the kill
    switch or an unknown project, False on OSError or a skipped ledger."""
    if config.is_disabled():
        return False
    project_dir = identity.claim(project_dir) or project_dir
    path = _outcomes_path(project_dir)
    if path is None:
        return False
    try:
        held = first_world_outcomes(project_dir=project_dir)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        fresh: list = []
        seen = set(held)
        for item_ref, check, outcome, claim_key in rows:
            key = (item_ref, check, claim_key, outcome)
            if (key in seen or not isinstance(item_ref, str) or not item_ref
                    or check not in WORLD_CHECKS
                    or outcome not in WORLD_OUTCOME_VERDICTS
                    or not _valid_claim_key(claim_key)):
                continue
            seen.add(key)
            fresh.append({"ts": stamp, "item_ref": item_ref, "check": check,
                          "outcome": outcome, "claim_key": claim_key})
        if not fresh:
            return False
        ensure_bucket(project_dir)  # #1337: dir + root, first writer wins
        return jsonl.append_rows_as(path, fresh, Writer.EMITTER)
    except OSError:
        return False


# #835/#839: the receipt-validity ledger vocabulary. Two check names rather
# than one row type with an outcome field, because verification_counts is a
# shipped surface documented as "how often the checkers actually CAUGHT
# something here" and its total sums every check. Folding cures into the
# rejection check would silently turn a problems-found counter into a
# work-done counter, which is the #832 defect wearing different clothes.
# Pinned equal to worldcheck's names by test rather than imported.
RECEIPT_CHECK = "receipt"        # a contradiction: this receipt did not hold
RECEIPT_CURE_CHECK = "receipt-ok"  # the same probe, later, saying it does
WORLD_CHECKS = frozenset({"file-exists", "branch-state", "pr-state"})
WORLD_CURE_CHECKS = frozenset(check + "-ok" for check in WORLD_CHECKS)


def _valid_claim_key(value) -> bool:
    return (isinstance(value, str) and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))


def _verification_epoch(value) -> float | None:
    """Ledger timestamps support subsecond world verdicts and legacy seconds."""
    epoch = _created_epoch(value)
    if epoch is not None:
        return epoch
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ").replace(
            tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def latest_receipt_verdicts(*, bucket=None, project_dir=None) -> dict:
    """{item_ref: row} for the LATEST receipt-class verdict per item (#839).

    The single resolution of "where does this item currently stand", shared by
    the recall fold that writes invalidated_by and by the cure gate that
    decides whether a confirmation is worth recording. Two copies of
    latest-by-ts would drift, and a recorder deriving from a different view
    than the verifier is the failure this codebase keeps paying for.

    Latest by TS, NEVER line order (store.resolutions' contract, mirrored):
    the ledger interleaves concurrent writers and clock-skewed appends, so an
    unstamped row never displaces a stamped one and equal stamps fall to
    canonical-JSON order, deterministic under any line order.

    Rows whose check is neither name are skipped entirely rather than treated
    as either verdict. A wrong invalidation fabricates distrust and a wrong
    cure fabricates trust, so a row this module could not have written decides
    neither. Each returned row carries a `verdict` of "contradicted" or
    "confirmed"; callers never re-derive it from the check name."""
    return _latest_verification_verdicts(bucket=bucket, project_dir=project_dir)


def latest_world_verdicts(*, bucket=None, project_dir=None) -> dict:
    """Latest verdict per (item, probe class, claim hash), never across claims."""
    return _latest_verification_verdicts(bucket=bucket, project_dir=project_dir,
                                         world=True)


def _latest_verification_verdicts(*, bucket=None, project_dir=None,
                                  world=False) -> dict:
    # Shared timestamp/tie ordering for both writer gates and the index fold.
    latest: dict = {}
    for row in verification_rows(bucket=bucket, project_dir=project_dir):
        check = row.get("check")
        if world:
            if not isinstance(check, str):
                continue
            if check in WORLD_CHECKS:
                verdict = "contradicted"
                cls = check
            elif check in WORLD_CURE_CHECKS:
                verdict = "confirmed"
                cls = check.removesuffix("-ok")
            else:
                continue
            if (not _valid_claim_key(row.get("claim_key"))
                    or row.get("reason") != "claim-" + verdict
                    or _verification_epoch(row.get("ts")) is None):
                continue
        elif check == RECEIPT_CHECK:
            verdict = "contradicted"
        elif check == RECEIPT_CURE_CHECK:
            verdict = "confirmed"
        else:
            continue
        ref, reason, ts = (row.get("item_ref"), row.get("reason"),
                           row.get("ts"))
        if not (isinstance(ref, str) and ref
                and isinstance(reason, str) and reason
                and isinstance(ts, str) and ts):
            continue
        key = (ref, cls, row["claim_key"]) if world else ref
        cur = latest.get(key)
        if cur is None:
            latest[key] = {**row, "verdict": verdict}
            continue
        new_e = _verification_epoch(ts)
        if new_e is None:
            continue  # an unstamped row never displaces a stamped one
        cur_e = _verification_epoch(cur.get("ts"))
        if (cur_e is None or new_e > cur_e
                or (new_e == cur_e
                    and json.dumps(row, sort_keys=True, ensure_ascii=False)
                    > json.dumps({k: v for k, v in cur.items()
                                  if k != "verdict"},
                                 sort_keys=True, ensure_ascii=False))):
            latest[key] = {**row, "verdict": verdict}
    return latest


def latest_invalidation_verdicts(*, bucket=None, project_dir=None) -> dict:
    """One display witness per item; ANY outstanding contradiction wins.

    Confirmations release only their own claim. When all claims are cleared,
    retain the latest cure as the display witness. Full evidence stays in the
    ledger; the index's scalar is only a summary.
    """
    rows = [*latest_receipt_verdicts(bucket=bucket, project_dir=project_dir).values(),
            *latest_world_verdicts(bucket=bucket, project_dir=project_dir).values()]
    rows.sort(key=lambda row: (row["verdict"] == "contradicted",
                              _verification_epoch(row["ts"]) or float("-inf"),
                              json.dumps(row, sort_keys=True, ensure_ascii=False)))
    return {row["item_ref"]: row for row in rows}


def append_world_cure(item_ref: str, check: str, claim_key: str,
                      project_dir=None) -> bool:
    """Persist a confirmation only for the exact claim currently contradicted."""
    if check not in WORLD_CURE_CHECKS or not _valid_claim_key(claim_key):
        return False
    key = (item_ref, check.removesuffix("-ok"), claim_key)
    if latest_world_verdicts(project_dir=project_dir).get(
            key, {}).get("verdict") != "contradicted":
        return False
    return append_verification(item_ref, check, "claim-confirmed",
                               project_dir=project_dir, claim_key=claim_key)


def append_receipt_cure(item_ref: str, project_dir=None) -> bool:
    """Record that a receipt-validity probe now PASSES for an item that
    currently stands contradicted (#839). Returns whether a row was written.

    Conditional on purpose, and the condition is the whole design. The
    rejection ledger has always recorded problems found: measured on this
    project it holds one row per rejection and stays sparse over a project's
    whole life. Appending a row on every passing check would make it grow with
    work done instead, which is both a different artifact and a much larger
    one, for a cure nobody needed. So a confirmation is written only when it
    changes something: when the item's latest verdict is a contradiction.

    A duplicate cure is harmless if two writers race (the fold takes the
    latest and both say the same thing), so the gate needs no lock."""
    if latest_receipt_verdicts(project_dir=project_dir).get(
            item_ref, {}).get("verdict") != "contradicted":
        return False
    return append_verification(item_ref, RECEIPT_CURE_CHECK, "receipt-valid",
                               project_dir=project_dir)


def verification_counts(project_dir=None) -> dict:
    """{check: count} over the rejection ledger. Answers the question the
    trust classes otherwise cannot: has verification ever caught anything on
    THIS install. Fails open to {} (missing/corrupt log, unknown project) —
    same posture as the resolutions fold."""
    out: dict = {}
    for row in verification_rows(project_dir):
        check = str(row.get("check") or "")
        # #839: a cure is not a catch. This counter and the `total` the CLI
        # sums from it answer "has verification ever caught anything here",
        # so a row recording that a check PASSED must not inflate it.
        if check and check != RECEIPT_CURE_CHECK and check not in WORLD_CURE_CHECKS:
            out[check] = out.get(check, 0) + 1
    return out


# ---- #404: forget-suppression hit accounting ----

# A capture-time forget suppression is otherwise silent. Account it on a
# SECOND telemetry stream (never events.jsonl: scar 0025 — an older reader
# folds any new event kind there as a resolution of the item it names),
# exactly as append_verification
# does for the rejection ledger.
_FORGET_HITS = "forget-hits.jsonl"


def _forget_hits_path(project_dir=None):
    bucket = bucket_dir(project_dir)
    return bucket / _FORGET_HITS if bucket else None


def record_forget_hits(items, project_dir=None, reason: str = "") -> bool:
    """Append one row per capture-time forget suppression (#404): {ts, key}.
    Mirrors append_verification's contract — silent no-op under the kill switch
    or an unknown project, never fatal (a telemetry write must never fail a
    capture).

    `reason` (#693): a non-empty value stamps each row and routes it to its
    own counter in forget_hit_stats — a ruling-echo drop is a different
    measurement from a forget suppression, and folding them together would
    inflate the number the project already publishes.

    Records ONLY the canonical hash key + timestamp — NEVER the text or any
    prefix of it. forget's whole guarantee (#321) is that a forgotten value's
    content leaves disk; redact_text catches known secret shapes but not the
    free-text PII users actually forget (a name, a client, "the X office
    closed"), so re-persisting even a short snapshot here would reopen the very
    leak forget closes. The published value is the COUNT, not the content."""
    # Both no-op gates BEFORE the resolve (#954): nothing to record is decided
    # from the arguments alone, and resolution reaches the filesystem.
    if config.is_disabled() or not items:
        return False
    project_dir = identity.claim(project_dir) or project_dir
    path = _forget_hits_path(project_dir)
    if path is None:
        return False
    try:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        ensure_bucket(project_dir)  # #1337: dir + root, first writer wins
        lines = []
        for item in items:
            if not isinstance(item, dict):
                continue
            key = normalize.content_key(item.get("text") or "")
            row = {"ts": ts, "key": key}
            if reason:
                row["reason"] = reason
            # Default ensure_ascii (True): this ledger has always been
            # written ASCII-escaped, so the bytes stay what they were.
            lines.append(json.dumps(row))
        return jsonl.append_lines(
            path, lines, posture=jsonl.lazy_posture(path, Writer.EMITTER)) > 0
    except OSError:
        return False


def forget_hit_stats(project_dir=None) -> dict:
    """Read-side rollup of the forget-hit ledger (#404): total suppressions and
    the most recent timestamp. The number the project already publishes for
    capture health and verification downgrades, now answerable for "how often
    did the tombstone catch a re-assertion here". Count + timestamp only — the
    ledger holds no content to surface. Fails open to zeroes (missing/corrupt
    log, unknown project) — same posture as verification_counts and the
    resolutions fold.

    Reason-stamped rows (#693) count under their own key AND their own
    timestamp — `ruling-echo` rows land in `ruling_echo_count` /
    `ruling_echo_last_at`, never `count` / `last_hit_at`, so the published
    forget-suppression number and the stamp printed beside it both stay
    what they always measured."""
    out: dict = {"count": 0, "ruling_echo_count": 0, "last_hit_at": None,
                 "ruling_echo_last_at": None}
    project_dir = _resolved(project_dir)
    path = _forget_hits_path(project_dir)
    if path is None:
        return out
    for row in jsonl.read(path).rows:
        if row.get("reason") == "ruling-echo":
            count_key, ts_key = "ruling_echo_count", "ruling_echo_last_at"
        else:
            count_key, ts_key = "count", "last_hit_at"
        out[count_key] += 1
        ts = row.get("ts")
        if ts and (out[ts_key] is None or ts > out[ts_key]):
            out[ts_key] = ts
    return out


# Which event-ledger `source` values are HUMAN is `authority.py`'s answer
# (#1301): `authority.of_row("events", row)`. Widening what counts as human
# widens WHO counts, never WHAT counts: callers must still filter on `kind`
# themselves (a count of events is not the lifecycle fold, which reads
# lifecycle kinds only), or forget's tombstones and log's freeform rows ride in
# as decisions.


def observed_event_source(attended: bool) -> str:
    """The `source` of an events row, given what its caller OBSERVED of the
    write path: `cli-tty` when a terminal was attached, `agent` otherwise
    (#1293). The tier is a property of the observed write path, never a
    default a caller can fall into, and no caller can claim the human tier by
    omission or by flag. The library does not look at stdin to answer this
    (#1301): `cli/_observe.py` is the one reading of the terminal and hands
    the observation in."""
    return "cli-tty" if attended else "agent"


def tombstone_refs(resolutions) -> frozenset:
    """The refs of a `fold_resolutions` result whose latest event is a forget
    tombstone that still stands: the one id rule `view.forgotten_ids` and
    `tombstoned_item_ids` share. A later reopen replaces the latest event and
    lifts it; a free-form status that merely starts with the word is a
    resolution, not a tombstone."""
    return frozenset(
        ref for ref, evt in resolutions.items()
        if is_resolved(evt) and is_tombstone_status(evt.get("status")))


def tombstoned_item_ids(*, project_dir=None) -> set[str]:
    """Item ids whose LATEST event is a forget tombstone: true erasure, read
    from the project's own events ledger.

    Absence from live surfaces is NOT this: per-session files GC and prev-N
    rotates, so an aged-out occurrence must stay a valid, resolvable memory
    (inerting on absence would destroy the long-range lineage the relations
    ledger exists to keep). Latest-event folding means a later `reopen` lifts
    the tombstone. The residue audit (`privacy`) reads it to prove a forget
    reached the relations ledger."""
    return set(tombstone_refs(resolutions(project_dir=project_dir)))


def is_tombstone_status(status) -> bool:
    """Whether a free-form status would read back as a forget tombstone: the
    same prefix test `forgotten_content_keys` applies (stripped, any case)."""
    return str(status or "").strip().lower().startswith("forgotten:")


# A forget also writes its key on a ref of its own, so a reopen on the item id
# cannot lift the value (decision 10). The ref is a namespace no item id can
# equal (no id this codebase mints contains a colon), and the item fold never
# returns it: a key ref is not an item, so no reader of `resolutions()` meets
# one. `standing_tombstones` is the one parser that reads both kinds of ref.
_KEY_REF_PREFIX = "forgotten-key:"

# The status a lift writes, on every standing ref that carries a key. It
# starts with `reopen`, so `is_resolved` is False and `_tie_rank` is highest
# (a lift wins a same-second tie by rule); `is_lift_status` names the class.
LIFT_STATUS = "reopened:unforget"


def tombstone_key(status) -> str:
    """The content key a `forgotten:` status names (stripped, any case), or ""
    for a status that is not a tombstone. The one parse of the prefix."""
    if not is_tombstone_status(status):
        return ""
    return str(status).strip()[len(_FORGOTTEN_PREFIX):].strip()


def is_key_ref(ref) -> bool:
    """Whether `ref` is a forget's key ref rather than an item or record id."""
    return str(ref or "").startswith(_KEY_REF_PREFIX)


def is_lift_status(status) -> bool:
    """Whether a status is a lift of a forget (`LIFT_STATUS`), stripped, any
    case: the one predicate for the class, so a new status word is ranked in
    `_tie_rank` and kept by `_class_preserving_marker` on purpose."""
    return str(status or "").strip().lower().startswith(LIFT_STATUS)


class Standing(NamedTuple):
    """Every ref that still carries one forgotten key: the item or record ids
    (`ids`) and the forget's own key refs (`key_refs`), each sorted."""
    ids: tuple = ()
    key_refs: tuple = ()


def standing_tombstones(rows) -> dict:
    """`{content key: Standing}` for the tombstones that still stand in
    `rows` (events rows): the latest event of a ref is a `forgotten:` status.
    A reopen or a lift replaces the latest event of its ref and drops it.

    The ONE parse of the status (stripped, any case) and the one place that
    tells an id ref from a key ref. `_tombstoned_keys`, ledger repair, the
    forget verbs and the lift read this; nothing else parses the prefix."""
    ids: dict[str, list[str]] = {}
    key_refs: dict[str, list[str]] = {}
    for ref, evt in sorted(_fold(rows, keys=True).items()):
        status = evt.get("status")
        if not (is_resolved(evt) and is_tombstone_status(status)):
            continue
        key = tombstone_key(status)
        if key:
            (key_refs if is_key_ref(ref) else ids).setdefault(
                key, []).append(ref)
    return {key: Standing(tuple(ids.get(key, ())),
                          tuple(key_refs.get(key, ())))
            for key in sorted(set(ids) | set(key_refs))}


def project_standing(project_dir=None) -> dict:
    """`standing_tombstones` of this project's events ledger. An unknown
    project or an unreadable ledger reads as nothing standing (callers that
    must know a ledger is unproven ask `jsonl.read` themselves)."""
    path = _events_path(_resolved(project_dir))
    if path is None:
        return {}
    return standing_tombstones(jsonl.read(path).rows)


def _event_row(item_ref: str, status: str, note: str = "",
               kind: str = "resolution", *, source: str,
               item_text: str = "", extra: dict | None = None) -> dict:
    """The one builder of an events row, so every writer of the ledger admits
    its row the same way. The scrub runs through policy.admit_row (#431): the
    same redaction as before (status is free-form by design, readers
    prefix-match, so it can carry a secret-shaped value and is scrubbed too,
    #141), mounted on the policy seam so the write-audit guard can correlate
    the row on disk with its admission."""
    evt = policy.admit_row(
        {"ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
         "event_id": clock.new_id(), "kind": kind, "item_ref": item_ref,
         "status": status, "source": source, "note": note, "item_text": item_text},
        redact_fields=("status", "note", "item_text"))
    # Empty optional fields never land on the row — unchanged shape.
    if not evt["note"]:
        del evt["note"]
    if not evt["item_text"]:
        del evt["item_text"]
    # Optional extra fields (an `opened` row's loop_id, parent, session and
    # order). Ids and stamps, never prose: the prose fields above are the only
    # ones admitted through redaction. They never displace a base field.
    for name, value in (extra or {}).items():
        if value not in (None, "") and name not in evt:
            evt[name] = value
    return evt


def write_event(item_ref: str, status: str, note: str = "",
                kind: str = "resolution", project_dir=None,
                item_text: str = "", allow_disabled: bool = False,
                tombstone: bool = False, *, source: str,
                writer: Writer, extra: dict | None = None) -> str:
    """One appended JSON line per lifecycle fact (#102). Append-only: the
    file is never rewritten — resolution is a derivation at read, so the
    audit trail must stay byte-stable. The ONE exception is
    scrub_event_fields (#599), forget's redaction-in-place, which replaces a
    field VALUE but never drops, adds, or reorders rows. Silent no-op under
    the kill switch
    and when the project is unknown (an event without a bucket has no
    reader). `allow_disabled` (#421) is the narrow deletion exemption:
    passed ONLY by forget's tombstone append — forget must work
    while disabled, and #418 mandates its tombstone lands before the
    rewrite, so the tombstone shares the rewrite's exemption. No other
    caller may pass it.

    `tombstone` (#1138) is the same single-caller carve-out for the status:
    a `forgotten:` status IS a tombstone (forgotten_content_keys reads it
    case-insensitively), and only forget writes one, AFTER which it scrubs
    the value everywhere. A free-form `resolve --status` or `log --status`
    that reached here would tombstone with no scrub, so the status is
    refused unless the caller is the forget path.

    `source` (#1293) is the authority tier of the row and has no default: a
    default that is a member of `authority.HUMAN_EVENT_SOURCES` turns every omission into
    a person's act. A human path passes the tier it observed (`cli-tty`), a
    machine path names itself (`agent`, `serializer`), and
    `cli/_observe.py` is the one reading of the terminal.

    Returns the row's `event_id`, or "" when nothing was written: the one
    identifier a host compares against what it reads back (`why --json`), since
    `ts` is only second resolution."""
    ids = _append_rows(
        [{"item_ref": item_ref, "status": status, "note": note, "kind": kind,
          "source": source, "item_text": item_text, "extra": extra}],
        project_dir=project_dir, allow_disabled=allow_disabled,
        tombstone=tombstone, writer=writer)
    return ids[0] if ids else ""


def append_event(item_ref: str, status: str, note: str = "",
                 kind: str = "resolution", project_dir=None,
                 item_text: str = "", allow_disabled: bool = False,
                 tombstone: bool = False, *, source: str,
                 writer: Writer, extra: dict | None = None) -> bool:
    """`write_event`, answering only whether the row landed."""
    return bool(write_event(
        item_ref, status, note, kind, project_dir, item_text, allow_disabled,
        tombstone, source=source, writer=writer, extra=extra))


def append_events(specs, project_dir=None, allow_disabled: bool = False,
                  tombstone: bool = False, *, writer: Writer) -> bool:
    """Several lifecycle facts in ONE append: every spec (a dict of
    `item_ref`, `status` and optionally `note`, `kind`, `source`, `item_text`)
    is built and admitted by `_event_row`, one admission frame each, then all
    the rows are written in a single call under one posture judgement. A crash
    leaves at most the last row torn. The gates are `append_event`'s: a
    `forgotten:` status is refused unless `tombstone` is set, nothing is
    written under the kill switch without `allow_disabled`, and an unknown
    project has no ledger. Returns whether the rows landed."""
    return _append_rows(specs, project_dir, allow_disabled, tombstone,
                        writer=writer) is not None


def _append_rows(specs, project_dir=None, allow_disabled: bool = False,
                 tombstone: bool = False, *, writer: Writer) -> list[str] | None:
    """The one writer behind `append_events` and `write_event`: the `event_id`
    of every row that landed, in order, or None when the write did not happen."""
    if any(is_tombstone_status(spec["status"]) for spec in specs) \
            and not tombstone:
        return None
    if config.is_disabled() and not allow_disabled:
        return None
    project_dir = identity.claim(project_dir) or project_dir
    path = _events_path(project_dir)
    if path is None:
        return None
    try:
        rows = []
        for spec in specs:
            evt = _event_row(**spec)
            rows.append(evt)
        ensure_bucket(project_dir)  # #1337: dir + root, first writer wins
        # `writer` picks the row of the registry's write column (#1132 PR
        # 10b): a person and an admission are REFUSED an unproven events
        # ledger, a machine row is SKIPPED, a cure always writes.
        if not jsonl.append_rows_as(path, rows, writer):
            return None
        return [row["event_id"] for row in rows]
    except jsonl.Refused:
        raise  # only when the run surfaces refusals (jsonl.append_as)
    except OSError:
        return None


def new_key_ref() -> str:
    """The ref of a forget's key row: the namespace plus a random token. Random
    on purpose: nothing needs it derivable (`standing_tombstones` maps a key to
    its refs from the status), and a ref derived from the key would be one more
    oracle for whether a value was forgotten."""
    return _KEY_REF_PREFIX + secrets.token_hex(8)


# The in-place redaction marker for event fields (#599). Carries the
# tombstoned key so the row stays auditable — and a hash can never collide
# with the plaintext it names, so re-running the scrub is idempotent.
_FORGOTTEN_FIELD_MARKER = "[forgotten:{}]"

# Every status reader classifies by PREFIX (is_resolved, _tie_rank, _demotes,
# recall's fold) — so a scrubbed status must keep its class token or the
# redaction re-classifies the row: a revival whose free-form wording IS the
# forgotten sentence would fold back to "resolved" and hide an unrelated
# item forever. Longest-match order: candidate forms before their shorter
# cousins. The kept token is generic lifecycle vocabulary, not the value.
_STATUS_CLASS_PREFIXES = ("supersede-candidate", "superseded-by:",
                          "resolving-candidate", LIFT_STATUS, "reopen",
                          "forgotten")


def _class_preserving_marker(status: str, marker: str) -> str:
    low = status.lower()
    for prefix in _STATUS_CLASS_PREFIXES:
        if low.startswith(prefix):
            return f"{status[:len(prefix)]} {marker}"
    return marker


def scrub_event_fields(content_hash: str, project_dir=None) -> int:
    """#599: the narrow carve-out to append_event's append-only contract,
    called ONLY by cli._cmd_forget after the tombstone lands. events.jsonl
    rows written BEFORE a forget can carry the value in `item_text` (resolve/
    reopen pass the item's full text), free-form `status`, or `note` — and an
    append-only file is otherwise unreachable by deletion (#419: holding
    plaintext is what puts a file inside the contract).

    Redaction-in-place, never row removal: the resolutions fold keys on
    `item_ref`/`status`/row order (scar 0025 — a dropped row changes what
    counts as resolved), so only a field whose WHOLE value folds to the
    tombstoned key is replaced with the visible marker; every other byte of
    every row survives verbatim, and uninterpretable lines are copied through
    untouched. Best-effort like scrub_content_key: an unreadable or
    unwritable ledger returns 0 rather than aborting the forget. The
    read-to-swap pair runs under `jsonl.ledger_lock`, the same lock
    `append_event` takes, so an append cannot land between them and be lost
    (the lock is bounded and fail-open, so the guarantee is best-effort).
    The atomic replace keeps the file parseable either way.

    Accepted residuals (adversarial review, #599): (1) a same-second tie
    (_tie_wins) involving a scrubbed row can flip its content tie-break —
    class rank is preserved, only the arbitrary-but-deterministic byte
    comparison moves, and content removal cannot leave content unchanged;
    (2) the view's legacy fuzzy pool loses entries whose item_text
    was scrubbed, so an id-less PARAPHRASE of the value may resurface —
    that suppression only ever worked because this plaintext residue
    existed, and keeping it would mean keeping the value.
    Returns the number of rows redacted."""
    if not content_hash:
        return 0
    project_dir = _resolved(project_dir)
    path = _events_path(project_dir)
    if path is None:
        return 0
    marker = _FORGOTTEN_FIELD_MARKER.format(content_hash)
    event_prose = surfaces.scalar_prose_fields("events.jsonl")
    admitted: dict | None = None

    def redact_row(line, row):
        if not isinstance(row, dict):
            return line
        changed = False
        for field in event_prose:
            value = row.get(field)
            if (isinstance(value, str) and value
                    and content_hash in normalize.content_keys(value)):
                row[field] = (_class_preserving_marker(value, marker)
                              if field == "status" else marker)
                changed = True
        if not changed:
            return line
        # Same admission seam the append took (#431): the rewrite is
        # governed for real, not merely correlated — the write-audit
        # guard can bind the row that lands on disk to this admission,
        # and any secret shape the row carried pre-#141 is re-scrubbed.
        row = policy.admit_row(row, redact_fields=("status", "note",
                                                   "item_text"))
        # Held in THIS frame (a closure cell) until the swap lands, so the
        # write-audit guard can still bind the bytes written beneath
        # jsonl.rewrite to the admission, as it did when the dump and the
        # write shared one frame.
        nonlocal admitted
        admitted = row
        return json.dumps(row, ensure_ascii=False)

    # #1138: jsonl.rewrite splits on "\n" only (a row holding U+2028/U+2029/
    # U+0085 stays ONE row and is scrubbed whole, instead of being torn into
    # fragments no scan could match), reads with surrogateescape (a
    # non-UTF-8 byte neither aborts the forget nor changes on write-back) and
    # copies every uninterpretable line through verbatim. A changed row is
    # re-dumped, so `changed` counts exactly the rows redacted: the only rows
    # `redact_row` rewrites.
    def write(target, text):
        _atomic_write(target, text, errors="surrogateescape")

    try:
        return jsonl.rewrite(path, redact_row, write=write)
    except OSError:
        return 0


def _tie_rank(evt: dict) -> int:
    """Same-second precedence (#143), from event content only. reopen beats
    resolving: when order is unknowable the item stays visible — hiding a
    live item costs more than showing a resolved one. supersede-candidate and
    resolving-candidate (#480 slice 2) lose to everything: a machine
    SUGGESTION must never shadow a same-second definitive statement (mirrors
    is_resolved's no-suppression rule)."""
    status = str(evt.get("status") or "").lower()
    if status.startswith(("supersede-candidate", "resolving-candidate")):
        return 0
    if is_lift_status(status) or status.startswith("reopen"):
        return 2
    return 1


def _tie_wins(new_evt: dict, cur_evt: dict) -> bool:
    """Same-second tie rule (#143), derived from event CONTENT only so the
    fold is identical under any line order (concurrent writers interleave;
    a future log rewrite may reorder). Higher _tie_rank wins; equal ranks
    fall to canonical-JSON comparison: arbitrary, but deterministic."""
    new_r, cur_r = _tie_rank(new_evt), _tie_rank(cur_evt)
    if new_r != cur_r:
        return new_r > cur_r
    return (json.dumps(new_evt, sort_keys=True, ensure_ascii=False)
            > json.dumps(cur_evt, sort_keys=True, ensure_ascii=False))


def resolutions(project_dir=None) -> dict:
    """events.jsonl -> {item_ref: latest event} — latest by ts, NEVER line
    order (concurrent writers may interleave, and a rewritten/reordered log
    must fold identically). Equal-ts ties break on content via _tie_wins
    (#143): reopen > resolving > supersede-candidate, then canonical-JSON
    order — never the line's position in the file. Rows of a
    non-lifecycle kind are skipped (#1363); extra fields on a lifecycle row
    ride along untouched; unparseable lines are
    skipped best-effort: a reader must never drop the log over one bad
    line."""
    project_dir = _resolved(project_dir)
    path = _events_path(project_dir)
    if path is None:
        return {}
    return fold_resolutions(jsonl.read(path).rows)


def fold_resolutions(rows) -> dict:
    """The pure half of `resolutions`: event rows -> {item_ref: latest event}.

    Latest by `ts`, never by row position; equal-ts ties break on content
    (`_tie_wins`). A row with no `item_ref` is skipped, a row with no usable
    `ts` never displaces a stamped one, and the first of two unstamped rows
    on one ref stays. No dedupe: every ref keeps its own latest event.

    Only lifecycle rows are read (`is_lifecycle_kind`, #1363): a row of any
    other kind, known or unknown, is skipped, so it can never hide or revive
    an item.

    The ITEM fold: a forget's key ref (`is_key_ref`) is not an item, so it is
    skipped here and no reader of this map can count it, show it or mistake it
    for an id. `standing_tombstones` is the one reader of key refs."""
    return _fold(rows, keys=False)


# The row kinds that say whether an item is live (#1363): a row with no `kind`
# (the oldest rows), `resolution` (every resolve, reopen and candidate), and the
# forget pair, `tombstone` and `lift` (forget.py writes exactly these two).
# `events.jsonl` also carries `handoff`, `corroboration`, `note`, `decision`,
# `measurement` and whatever a later release adds. Those are not lifecycle
# facts, so the fold must not read them: an unknown kind stays inert until it
# is listed here on purpose. An OLDER daimon reading the same store still folds
# kind-blind (scar 0025), so a new kind must also keep a ref no item id can
# equal (empty, or namespaced like `corroboration:`) until old readers are gone.
LIFECYCLE_KINDS = frozenset({"resolution", "tombstone", "lift"})


def is_lifecycle_kind(evt) -> bool:
    """Whether an events row is a lifecycle row, the only kind `_fold` reads.
    The one owner of that answer: a missing `kind` is lifecycle, a kind
    outside `LIFECYCLE_KINDS` (or one that is not a string) is not."""
    if not isinstance(evt, dict):
        return False
    kind = evt.get("kind")
    return kind is None or (isinstance(kind, str) and kind in LIFECYCLE_KINDS)


# ---- the opened row: one loop opened mid-session ----

# The one lifecycle act that had no row: OPENING a loop. The checkpoint chain
# stays the single owner of loop existence; an `opened` row exists to bridge
# the gap until the next checkpoint write absorbs it. Its ref is namespaced
# (scar 0025: an older daimon folds kind-blind, so a bare item id would hide
# or revive that item there) and the fold above never reads the kind.
OPENED_KIND = "opened"
OPENED_REF_PREFIX = "opened:"


def jsonl_rows(path) -> list:
    """The parsed rows of an events ledger path, `[]` for none."""
    return [] if path is None else jsonl.read(path).rows


def opened_ref(loop_id: str) -> str:
    return OPENED_REF_PREFIX + loop_id


def order_ns(row) -> int:
    """The one recency key of a ledger row: its nanosecond `order`, else its
    `ts` second widened to nanoseconds (rows from before `order`), else 0.
    Never the rendered second alone: two rows of one second must still order
    (#1319, #1321)."""
    if not isinstance(row, dict):
        return 0
    try:
        order = int(row.get("order") or 0)
    except (TypeError, ValueError):
        order = 0
    if order > 0:
        return order
    epoch = _created_epoch(row.get("ts"))
    return int(epoch * 1_000_000_000) if epoch is not None else 0


def created_ns(created) -> int | None:
    """The FLOOR of a checkpoint's `created` second, in nanoseconds: the
    checkpoint chain has no finer key, so a window anchored on it is
    INCLUSIVE and a same-second row is never skipped (a row read twice is
    harmless: absorption and the view both dedupe on the loop id)."""
    epoch = _created_epoch(created)
    return None if epoch is None else int(epoch) * 1_000_000_000


def pending_opens(rows, *, since_ns: int = 0, upto_ns: int | None = None,
                  resolutions: dict | None = None) -> list[dict]:
    """The loops opened by an `opened` row and not yet owned by the checkpoint
    chain, as checkpoint items, oldest first.

    Pending-ness is DERIVED, never stored: a row is pending while its `order`
    is at or after `since_ns` (the floor of the latest checkpoint's `created`)
    and, for a writer absorbing it, before `upto_ns` (exclusive: the end of
    the checkpoint's own `created` second). A loop a later lifecycle row
    closed, or a forget tombstoned, is not pending (`resolutions` defaults to
    the fold of `rows`). Deduped by loop id, the earliest row wins."""
    rows = list(rows)
    folded = fold_resolutions(rows) if resolutions is None else resolutions
    found: dict[str, tuple[int, dict]] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("kind") != OPENED_KIND:
            continue
        loop_id = row.get("loop_id")
        text = row.get("item_text")
        if (not isinstance(loop_id, str) or not loop_id
                or row.get("item_ref") != opened_ref(loop_id)
                or not isinstance(text, str) or not text.strip()):
            continue
        order = order_ns(row)
        if order < since_ns or (upto_ns is not None and order >= upto_ns):
            continue
        if is_resolved(folded.get(loop_id)):
            continue
        if loop_id not in found or order < found[loop_id][0]:
            found[loop_id] = (order, row)
    items = []
    for order, row in sorted(found.values(), key=lambda pair: pair[0]):
        item = {"text": row["item_text"], "id": row["loop_id"],
                "trust": "inferred"}
        if row.get("ts"):
            item["first_seen"] = row["ts"]
        if row.get("session"):
            item["origin_session"] = row["session"]
        items.append(item)
    return items


# The `blocked_by` link of an owed loop (#1501): one non-lifecycle row per
# statement, on a namespaced ref (scar 0025: an older daimon folds kind-blind,
# and a bare loop id would hide or revive that loop there). The fold above
# never reads the kind. The row asserts only what the AGENT knows (what it is
# waiting on); whether the loop is ready, blocked or done is derived at read
# (scar 0201), never stored.
LOOP_LINK_KIND = "loop-link"
LOOP_LINK_REF_PREFIX = "loopblock:"


def loop_link_ref(loop_id: str) -> str:
    return LOOP_LINK_REF_PREFIX + loop_id


def loop_blockers(rows) -> dict[str, tuple[tuple[str, ...], str]]:
    """`{loop_id: (blocked_by, source)}` over the link rows: the latest row of
    a loop by `order` wins and an empty list clears. A row whose ref does not
    name its own loop, or whose list is not a list of strings, is skipped."""
    found: dict[str, tuple[int, tuple[str, ...], str]] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("kind") != LOOP_LINK_KIND:
            continue
        loop_id, ids = row.get("loop_id"), row.get("blocked_by")
        if (not isinstance(loop_id, str) or not loop_id
                or row.get("item_ref") != loop_link_ref(loop_id)
                or not isinstance(ids, list)
                or not all(isinstance(i, str) and i for i in ids)):
            continue
        order = order_ns(row)
        if loop_id not in found or order >= found[loop_id][0]:
            found[loop_id] = (order, tuple(ids), str(row.get("source") or ""))
    return {k: (ids, src) for k, (_, ids, src) in found.items()}


def opened_loop_ids(rows) -> frozenset:
    """The id of every loop an `opened` row names, closed or not: the set a
    carry exempts from its noise budget (`carry.merge(explicit=)`). A closing
    row is the caller's `resolved` set, which still wins."""
    return frozenset(
        row["loop_id"] for row in rows
        if isinstance(row, dict) and row.get("kind") == OPENED_KIND
        and isinstance(row.get("loop_id"), str) and row["loop_id"]
        and row.get("item_ref") == opened_ref(row["loop_id"]))


def live_opened_ids(rows, resolutions: dict | None = None) -> frozenset:
    """`opened_loop_ids` minus the loops a closing row (or a forget) took out:
    the owed loops of a project, derived and never stored."""
    folded = fold_resolutions(rows) if resolutions is None else resolutions
    return frozenset(i for i in opened_loop_ids(rows)
                     if not is_resolved(folded.get(i)))


def opened_parents(rows) -> dict[str, str]:
    """`{loop_id: parent}` over every `opened` row that names one: a fact of
    the opening act, immutable, read by id so it survives absorption and
    rewording."""
    out: dict[str, str] = {}
    for row in rows:
        if (isinstance(row, dict) and row.get("kind") == OPENED_KIND
                and isinstance(row.get("loop_id"), str)
                and isinstance(row.get("parent"), str) and row["parent"]):
            out.setdefault(row["loop_id"], row["parent"])
    return out


def _fold(rows, *, keys: bool) -> dict:
    out: dict = {}
    for evt in rows:
        if not is_lifecycle_kind(evt):
            continue
        ref = str(evt.get("item_ref") or "")
        if not ref or (is_key_ref(ref) and not keys):
            continue
        cur = out.get(ref)
        if cur is None:
            out[ref] = evt
            continue
        new_e = _created_epoch(evt.get("ts"))
        if new_e is None:
            continue  # an unstamped event never displaces a stamped one
        cur_e = _created_epoch(cur.get("ts"))
        if (cur_e is None or new_e > cur_e
                or (new_e == cur_e and _tie_wins(evt, cur))):
            out[ref] = evt
    return out


def item_events(item_ref: str, project_dir=None) -> list[dict]:
    """Every events.jsonl row addressed to EXACTLY `item_ref`, oldest first
    (#975).

    The companion to `resolutions`, which folds to the latest row per ref: a
    lineage reader needs the whole sequence, not the winner. Ordering is by
    `ts` for the same reason the fold is — concurrent writers interleave, and
    a rewritten or reordered log must read identically — with an unstamped
    row sorting oldest and ties broken on file position, so the order is
    total and deterministic rather than dependent on Python's sort landing
    somewhere.

    Exact ref equality is what keeps namespaced rows out. A corroboration row
    lands on `corroboration:<id>` (#268) precisely so it can never address the
    item, and this reader inherits that for free — never widen it to a prefix
    match (an older reader still folds any event kind on a bare ref as that
    item's resolution, scar 0025).

    Fails open to [] on a missing, unreadable or corrupt log; unparseable
    lines are skipped best-effort, the posture every reader here takes."""
    project_dir = _resolved(project_dir)
    path = _events_path(project_dir)
    if path is None or not item_ref:
        return []
    return fold_item_events(jsonl.read(path).rows, item_ref)


def fold_item_events(rows, item_ref: str) -> list[dict]:
    """The pure half of `item_events`: every row addressed to EXACTLY
    `item_ref`, oldest first by `ts` (an unstamped row sorts oldest), ties
    broken on the row's position among the rows given."""
    found: list[tuple[float, int, dict]] = []
    for position, evt in enumerate(rows):
        if not isinstance(evt, dict) or evt.get("item_ref") != item_ref:
            continue
        epoch = _created_epoch(evt.get("ts"))
        found.append((float("-inf") if epoch is None else epoch, position, evt))
    found.sort(key=lambda row: (row[0], row[1]))
    return [row[2] for row in found]


def is_resolved(event) -> bool:
    """Liveness rule (#102, #14): latest LIFECYCLE event wins (the fold reads
    lifecycle kinds only, #1363); three states — a status starting with
    'reopen' returns the item to live; 'supersede-candidate' and
    'resolving-candidate' (#480 slice 2) are non-resolving by construction
    (see below); anything else means resolved. Status is free-form text by
    design — never an enum, so an unknown status on a lifecycle row resolves
    (the writer bothered to record a lifecycle fact) rather than vanish."""
    if not isinstance(event, dict):
        return False
    status = str(event.get("status") or "").lower()
    if status.startswith(("supersede-candidate", "resolving-candidate")):
        return False  # a machine SUGGESTION is live by construction (#14):
                      # every consumer (carry, the view, future) inherits
                      # no-suppression without knowing candidates exist.
                      # #480 slice 2: resolving-candidate is the SAME shape —
                      # an agent's unverified claim — one status further; it
                      # withholds only once slice 3's serialize-time
                      # verification (or a human) writes the next event.
    return not status.startswith("reopen")


# ---- #268: corroboration events ----

# A corroboration row NAMES an item without addressing it. The current fold
# skips the kind (#1363), but an older reader folds on `item_ref` alone and
# resolves any status outside reopen/supersede-candidate (scar 0025), so a row
# written on the BARE item id would hide the very item it supports there, and
# would displace a human's superseded-by verdict as that item's latest event
# (the #376 trap). The namespace is what makes both structurally impossible: no id this codebase
# mints can contain a colon (see _stamp_item_ids), so no item ref can ever
# collide with one of these.
_CORROBORATION_PREFIX = "corroboration:"
_CORROBORATED_BY = "corroborated-by:"


def corroboration_ref(item_id: str) -> str:
    """The event ref a corroboration row for `item_id` lands on. One literal,
    shared by the emitter (capture._emit_corroborations) and the reader."""
    return f"{_CORROBORATION_PREFIX}{item_id}"


def _demotes(evt: dict, status: str) -> bool:
    """Does this lifecycle row CONTRADICT the item it names (#268)?

    Everything `is_resolved` calls resolved (a closed loop, a human's
    superseded-by, a `forgotten:` tombstone, any free-form lifecycle fact),
    plus supersede-candidate — the one status is_resolved deliberately keeps
    live. A machine's supersession guess is not strong enough to HIDE an
    item, but it is a standing contradiction, and corroboration is trust
    going up: the bar for discounting it is lower than the bar for hiding.

    `reopen*` is absent on purpose. Reviving an item does not revive the
    agreement it lost — a witness has to speak again."""
    return is_resolved(evt) or status.startswith("supersede-candidate")


def corroborations(project_dir=None) -> dict:
    """events.jsonl -> {bare item id: {origins, recorded, latest_demotion_ts}}
    (#268 slice 3).

    A FULL pass, not the latest-wins `resolutions` fold: every witness counts,
    so the newest row can never erase an older session's independent
    agreement. Callers index by the item's own id — the namespace above is an
    on-disk detail no reader has to know about.

      origins  — the sessions whose corroboration currently COUNTS: recorded
                 strictly after the latest contradiction. This is the number
                 a render may show.
      recorded — every session that ever wrote a row for this item, whatever
                 happened afterwards. Idempotency binds HERE, never to
                 `origins`: were the emitter to key on what currently counts,
                 a demotion would let the same session re-emit and re-earn its
                 own corroboration with no new evidence.
      latest_demotion_ts — the contradiction `origins` was measured against,
                 or None. Kept visible so a reader can say WHY a recorded
                 witness stopped counting.

    Items with no corroboration row are absent: this fold answers "what has
    been corroborated", not "what has been resolved". Timestamps compare as
    strings — every writer stamps the same fixed-width UTC format, so
    lexicographic order IS chronological (the idiom forget_hit_stats already
    uses), and an unstamped row sorts oldest, never displacing a stamped one
    (the same posture `resolutions` takes). Fails open to {} on a missing,
    unreadable or corrupt log; unparseable lines are skipped best-effort."""
    project_dir = _resolved(project_dir)
    path = _events_path(project_dir)
    if path is None:
        return {}
    return fold_corroborations(jsonl.read(path).rows)


def fold_corroborations(rows) -> dict:
    """The pure half of `corroborations`: event rows -> {bare item id:
    {origins, recorded, latest_demotion_ts}}. A full pass over every row."""
    out: dict = {}
    witnesses: dict = {}   # item id -> {observing session: latest row ts}
    demotions: dict = {}   # item id -> latest contradicting row ts
    for evt in rows:
        if not isinstance(evt, dict):
            continue
        ref = str(evt.get("item_ref") or "")
        if not ref:
            continue
        status = str(evt.get("status") or "")
        # Prefix reads are case-insensitive like every other status reader
        # here; the PAYLOAD after the prefix is sliced off the raw status —
        # a session id is case-sensitive and must survive verbatim.
        lowered = status.lower()
        ts = str(evt.get("ts") or "")
        if ref.startswith(_CORROBORATION_PREFIX):
            item_id = ref[len(_CORROBORATION_PREFIX):]
            observer = (status[len(_CORROBORATED_BY):].strip()
                        if lowered.startswith(_CORROBORATED_BY) else "")
            if not item_id or not observer:
                continue  # malformed — a row that names no item or no witness
            seen = witnesses.setdefault(item_id, {})
            if ts > seen.get(observer, ""):
                seen[observer] = ts
        elif (is_lifecycle_kind(evt) and _demotes(evt, lowered)
              and ts > demotions.get(ref, "")):
            demotions[ref] = ts
    for item_id, seen in witnesses.items():
        demoted = demotions.get(item_id)
        out[item_id] = {
            "origins": {sid for sid, ts in seen.items()
                        if demoted is None or ts > demoted},
            "recorded": set(seen),
            "latest_demotion_ts": demoted,
        }
    return out


# #983 change 3: `write-checkpoint` stamps this EXACT prefix on a provisional
# checkpoint's session_id — the pre-#983 skill's own invented labels, and the
# CLI's fallback (cli._cmd_write_checkpoint, #983 B1) whenever neither the
# host nor the model can name the live session — so it survives forever on an
# item's `origin_session` field (policy.bind_origin's setdefault, never
# re-bound by a later carry). This is a DIFFERENT signal from
# sessions_since_count's `source == "introspection"` check: that reads a
# CHECKPOINT's own provenance stamp, live only while the checkpoint's
# per-session file has not yet been overwritten by its own reconstruction
# (see the #983 scar candidate on that). This reads an ITEM's permanent,
# never-overwritten claim about who first wrote it — durable exactly where
# the checkpoint-level check is not.
ORIGIN_SESSION_INTROSPECTION_PREFIX = "introspection-"


def corroboration_origins_for(item: dict, entry: dict | None) -> set:
    """#983 change 3: the EFFECTIVE corroboration origins for `item`, given
    its `corroborations()` fold `entry` — read-time exclusion of an item
    whose first writer was a provisional, with NO extra I/O and NO ledger
    scan: the exclusion reads only `item["origin_session"]`, a field already
    in hand at every call site (the checkpoint being rendered, or the item
    `inspector.inspect_item` already loaded).

    A provisional never accrues a badge, PERIOD — not "until its origin
    session's real reconstruction lands" (that nuance lives at the WRITE
    boundary, capture._origin_on_disk, and is time-sensitive by construction,
    see the #983 scar candidate). This is a stronger, permanent read-time
    rule: once an item's `origin_session` is stamped with the introspection
    prefix, it keeps that stamp forever (setdefault, never re-bound), so ANY
    row ever recorded against it — before or after this fix shipped, from any
    observing session — is discounted. Accepted loss, same doctrine as change
    2: a missed observation costs one boost, a forged one costs the axis.

    Absent/non-dict `entry` (no corroboration row at all) -> empty set, the
    same as the caller would get from `entry.get("origins")` directly."""
    if not isinstance(entry, dict):
        return set()
    origin_session = str(item.get("origin_session") or "") if isinstance(
        item, dict) else ""
    if origin_session.startswith(ORIGIN_SESSION_INTROSPECTION_PREFIX):
        return set()
    return set(entry.get("origins") or ())


# ---- #402: value-keyed forget suppression ----

# `forgotten:` status prefix -> canonical content key. The forget command
# (cli._cmd_forget) writes `forgotten:<normalize.content_key(text)>`; this
# derives the live set of tombstoned values at read time.
_FORGOTTEN_PREFIX = "forgotten:"


def forgotten_content_keys(project_dir=None) -> set[str]:
    """The set of canonical content keys the forget ledger has tombstoned for
    this project (#402). Derived at read time from the `forgotten:` events — no
    new store surface. Scoped GLOBALLY per project and keyed on the canonical
    VALUE only (never a subject/predicate/scope tuple): free-text items have no
    such tuple, and per-key scoping would let the same value be re-asserted
    under a different framing. Only the LATEST event per ref counts, so a later
    `reopen` lifts the tombstone (same fold recall and the view use). Fails open to
    an empty set (missing/corrupt log, unknown project)."""
    return set(project_standing(project_dir))


def _tombstoned_keys(rows) -> set[str]:
    """The canonical keys of the tombstones that stand in events `rows`: a
    view of `standing_tombstones`, id refs and key refs alike."""
    return set(standing_tombstones(rows))


# (checkpoint root) -> (stamp, keys): see all_forgotten_content_keys. Only a
# walk that found every events ledger proven is kept.
_all_forgotten_cache: dict = {}


def _forgotten_walk() -> tuple[frozenset, frozenset]:
    """`(keys, incomplete)`: the union of every local project's tombstones and
    the slugs whose `events.jsonl` is not proven (TRANSIENT or any UNREADABLE
    state). A DEGRADED ledger is proven: its good lines are the set (decision
    3). The walk is memoized on each events ledger's stat only while every
    ledger read proven, so a repair or a retry shows at once."""
    root = config.checkpoint_dir()
    try:
        # Not the store's own directories (`.birth`, `.chunk-cache`): they hold
        # no ledger, and reading `<internal>/events.jsonl` is a read of a
        # directory that is not a project.
        children = sorted(
            c for c in root.iterdir()
            if scope.classify_dir(c.name) is not scope.DirKind.INTERNAL)
    except OSError:
        return frozenset(), frozenset()
    stamp: list[tuple] = []
    for child in children:
        try:
            st = (child / "events.jsonl").stat()
            stamp.append((child.name, st.st_ino, st.st_mtime_ns,
                          st.st_ctime_ns, st.st_size))
        except OSError:
            stamp.append((child.name, None, None, None, None))
    key = tuple(stamp)
    cached = _all_forgotten_cache.get(root)
    if cached is not None and cached[0] == key:
        return cached[1], frozenset()
    keys: set[str] = set()
    incomplete: set[str] = set()
    for child in children:
        # Bucket dirs are named by slug; project_slug is idempotent on slugs,
        # so the name rides through the project_dir-shaped ledger API.
        if not child.is_dir():
            continue
        read = jsonl.read(child / "events.jsonl")
        if read.health in (jsonl.Health.TRANSIENT, jsonl.Health.UNREADABLE):
            incomplete.add(child.name)
        keys |= _tombstoned_keys(read.rows)
    if not incomplete:
        _all_forgotten_cache[root] = (key, frozenset(keys))
    return frozenset(keys), frozenset(incomplete)


def all_forgotten_content_keys() -> set[str]:
    """Union of EVERY local project's forget tombstones (#423). The recall
    index is machine-global and a foreign checkpoint cannot name the local
    project dir its content corresponds to, so the inbound forget gate
    suppresses a value forgotten in ANY local project. Over-suppression is
    the fail-safe direction (drop_forgotten's documented posture) — a
    forgotten value re-surfacing via a teammate is the worse failure.
    Never raises; degrades to the empty set. A bucket whose events ledger
    cannot be read contributes the keys of its good lines and is named by
    `forgotten_incomplete`, so no caller reads the gap as "nothing forgotten".

    Memoized per process, because every briefing reads this set through the
    view and the walk reads one events ledger per bucket (about 25 ms for 50
    buckets of 200 events). The memo key is the checkpoint root plus each
    bucket's name and its `events.jsonl` (inode, mtime_ns, size), so a write
    to any ledger, or a bucket appearing or going, recomputes; it is never
    kept while a ledger is unproven. The caller gets a copy."""
    return set(_forgotten_walk()[0])


def forgotten_incomplete() -> frozenset:
    """The bucket slugs whose `events.jsonl` is not proven, so the
    machine-wide forget set may be missing a tombstone. Empty on a healthy
    store. Never memoized while non-empty (a repair shows at once)."""
    return _forgotten_walk()[1]


# #421: the pure splice half of the gate moved to policy.drop_forgotten;
# write_checkpoint injects forgotten_content_keys(project_dir) (the ledger
# read above — the one I/O half that stays in the store).
