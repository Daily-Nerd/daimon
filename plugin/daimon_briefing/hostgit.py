"""The one module that spawns `git` or `gh`, or reads a `.git` entry on a
project directory.

Invariant: repository-controlled state in a directory daimon did not create
never decides WHICH repository daimon answers about, WHICH config it reads, or
WHAT program runs, and every git call it makes goes through this module, so
that rule has exactly one place to live. tests/test_hostgit_census.py fails the
suite when any other module spawns git/gh, builds a `git`/`gh` argv, or touches
a `.git` path outside its short, reasoned allowlist.

Public surface (kept tiny on purpose; other packages are meant to import it):

    configure(posture=...)   select the posture for this process
    posture()                the posture in force (configure, then env, then AMBIENT)
    project(path)            -> Checkout(root, gitdir) | Refused(reason)
    origin_url(path)         -> str | None
    branch(path)             -> str | None
    declare(root, slug=, origin_url=) -> Declaration  (SEALED only: the host
                             states a project's identity; never bypasses the
                             gate); declared(root), declared_slug(path)
    run(checkout, *args, timeout=, max_output=)
                             -> CompletedProcess[str]   (SEALED only: a sealed
                             Checkout, re-gated, subcommand from RUN_FAMILIES;
                             text as ever: locale decoding, CRLF becomes LF)
    run_bytes(checkout, *args, timeout=, max_output=)
                             -> CompletedProcess[bytes] (the same call, output
                             exactly as git wrote it, never decoded)
                             rc codes of both: 124 timeout, 125 refused,
                             126 stdout over max_output (default MAX_OUTPUT,
                             64 MiB; stdout empty, never a prefix)
    read_object(checkout, oid, *, max_bytes, kind="blob", timeout=)
                             -> bytes   (SEALED only: one object's exact bytes,
                             full oid required, type and size from git's own
                             header, hashed against the oid, gate re-run after
                             git finished; ObjectReadError(code) otherwise,
                             never partial bytes)
    ObjectReadError          .code in OBJECT_READ_CODES, .oid, .refusal; a plain
                             Exception whose message is code and oid only
    OBJECT_KINDS, OBJECT_READ_CODES, MAX_OUTPUT, STDERR_CAP, OUTPUT_LIMIT_RC
    fetch_local(lead, member, branch, member_name)
                             -> CompletedProcess   (SEALED only: the member's
                             branch into the lead as refs/members/<m>/<b>)
    init(path)               -> Checkout | Refused (SEALED only: new repo with
                             an empty template, then gated like any other)
    RUN_FAMILIES             the subcommands run() serves, with the options
                             and flags hostgit puts around each
    Refused                  a project read that produced no answer, with a reason

Every sealed git process ignores replace refs and info/grafts (one pin dict,
`_SEALED_PINS`). Sealed git output is captured as bytes and bounded (stdout by `max_output`,
stderr by `STDERR_CAP`); `run` decodes it in one place (`_text`), exactly as the
old text capture did. Named exceptions: `gh_popen` stays text and unbounded
(gh JSON, not object content), and the shallow file and commit-graph data are
not pinned (history traversal is outside the byte-read API).

plus the small helpers the current callers need (`user_name`, `remote_listing`,
`refs_dir`, `has_entry`, `gh_path`, `gh_popen`, `git_available`).

Two postures, chosen once per process by `configure(posture=...)` or the
`DAIMON_GIT_POSTURE` environment variable (`ambient` | `sealed`):

- AMBIENT (the default; the CLI): git answers as it always has. The environment
  is os.environ (so an ambient GIT_DIR / GIT_WORK_TREE is still honored, which
  the project-root resolver relies on), timeouts are the callers' own, and no
  function raises: a failed read is a value (`Refused`, None, "").
- SEALED (offices, any embedder whose project directories are
  writable by a less trusted party): the checkout is found by hostgit, not by
  git. `project(path)` walks up from `path` with lstat, strictly below a
  `ceiling` (default `Path.home()`, `configure(..., ceiling=...)`), and the
  first directory holding a `.git` entry decides. That entry must be a real
  directory (not a file, not a symlink) shaped like a main gitdir (HEAD,
  objects/, refs/, and no commondir other than a regular file holding exactly
  `.` or `.` and a newline, which names the gitdir itself). Anything else is
  `Refused(code)`:

      not-a-dir            the path is not an existing directory
                           (NO CHECKOUT, see NO_CHECKOUT_CODES)
      outside-ceiling      the path (symlinks resolved) is not below the ceiling
      no-git-below-ceiling no .git entry between the path and the ceiling
                           (NO CHECKOUT, see NO_CHECKOUT_CODES)
      gitfile              .git is a regular file (a pointer)
      symlink              .git, or the gitdir's config, is a symlink
      empty-gitdir         .git is not shaped like a main gitdir, or is an
                           entry that is neither a directory, a file nor a
                           symlink
      commondir            the gitdir carries a commondir that is not
                           such a file
      unreadable           an entry could not be inspected
      worktree-config      the gitdir holds a config.worktree file
      alternates           the gitdir holds an objects/info/alternates file
      config-unreadable    the one-file config listing failed or timed out
      checkout-changed     (run) the gitdir is no longer the one held
      init-failed          (init) git init failed
      config-key:<section>.<name>
                           the config holds a key outside CONFIG_ALLOWLIST (the
                           first such key in file order). Section and name are
                           lowercased; the subsection is dropped from the code,
                           because it is repository-written text and a code
                           holds only hostgit vocabulary

  `Refused.config` carries the same key as structure (`ConfigKey(section, name,
  subsection)`) for a host that branches on it. `subsection` is set only when
  it is a member of CONFIG_SUBSECTIONS (a closed table next to the allowlist,
  today `filter.lfs`), else None, so no repository text reaches a repr, a log
  line, `refusals()` or `run()` stderr. A listing that merely failed
  (`config-unreadable`) is not memoized: it says nothing about the config.

  The last three are the CONFIG GATE. A repository's config is data, never
  behaviour: after the shape check, `project()` lists the one file
  (`git config --file <gitdir>/config --no-includes --list -z`, run from a
  private empty directory with no GIT_DIR so git reads nothing of the
  repository while starting up, hardening options) and refuses on any key
  outside CONFIG_ALLOWLIST. It is an allowlist, not a denylist: `include.*`,
  `filter.*`, `diff.*`, `merge.*`, `core.sshCommand`, `core.fsmonitor`,
  `alias.*`, `url.*` and the rest are refused by not being listed. Each
  allowed key states why it is safe in CONFIG_ALLOWLIST_REASONS: `inert` (it
  runs nothing) or `pinned` (`_hardening` overrides it with a `-c` option, as
  it does for the commit and tag signing switches). No Checkout exists before
  the gate passed, so no caller can skip it. The verdict is memoized per
  (gitdir, config mtime, size, inode); a changed config is listed again.
  AMBIENT runs no gate.

  The ceiling is exclusive: the ceiling directory itself is never adopted as a
  checkout, so a host should pass the directory that CONTAINS its projects, not
  a project.

  A refusal spawns nothing, is recorded (`refusals()`) and logged once.
  What does run uses a fresh environment (PATH, LANG, LC_ALL, TMPDIR only) plus
  GIT_DIR / GIT_COMMON_DIR / GIT_WORK_TREE pinned to the validated paths, no
  system or global config, cwd = the checkout root, and config is read with
  `git config --file <gitdir>/config --no-includes`, so only that one file
  counts. The branch comes from `<gitdir>/HEAD`; `user_name` spawns nothing.
  The GIT_COMMON_DIR pin does not make git ignore a `commondir` file (refs are
  still read through it), so the shape check is what holds the repository in
  place. `run`, `run_bytes` and `read_object` run the gate again after git, and
  a file written meanwhile gives no output; one written and removed again
  within that time is not detected, which only a read-only file prevents.
  Tradeoffs: a linked worktree or submodule (`.git` file) is refused; `url.*
  .insteadOf` rewrites do not apply to the URL read from the file; a
  repository whose config uses anything outside the allowlist (a filter, an
  alias, a proxy) is refused, not served with that key ignored.

`project()` returns a `Checkout(root, gitdir)` already, so the strict posture
can fill `gitdir` with a validated path without reshaping a single caller. In
AMBIENT `gitdir` is None: git decides, and hostgit does not pretend to know.

Everything that actually forks goes through `_spawn` (run to completion) or
`_spawn_async` (a Popen for the worldcheck fan-out). Tests replace them with a
recorder and assert on the argv, env, cwd and timeout built here.

Stdlib only, and it imports nothing else from the package, so any layer may
use it.
"""

from __future__ import annotations

import atexit
import enum
import hashlib
import io
import logging
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

log = logging.getLogger(__name__)

POSTURE_ENV = "DAIMON_GIT_POSTURE"

PROJECT_TIMEOUT = 2      # seconds: a project read must never stall a hook
ORIGIN_TIMEOUT = 5       # seconds: remote lookup default (callers may pass theirs)
LOCAL_TIMEOUT = 15       # seconds: local git plumbing (fetch_local, init)


# The sealed config gate: the ONLY keys a repository's own config may carry,
# each with the reason it is safe. `<name>` stands for one or more characters
# (a remote or branch name, which may itself contain dots). Everything not
# listed is refused.
#
#   inert   the key runs nothing: it is data git reads, never a program or a
#           path git executes.
#   pinned  the key could change behaviour, so hostgit overrides it with a `-c`
#           option in `_hardening` that wins over the repository's value. A
#           pinned key without an override is a bug; a test walks the table.
#
# user.signingkey is `inert`, not `pinned`: it is a key id, read only when a
# signing run starts, and it cannot choose the program (gpg.program and
# gpg.format stay refused). Signing itself is what is pinned, off, through
# commit.gpgsign and tag.gpgsign.
CONFIG_ALLOWLIST_REASONS: dict[str, str] = {
    **dict.fromkeys((
        "core.repositoryformatversion", "core.filemode", "core.bare",
        "core.logallrefupdates", "core.ignorecase", "core.precomposeunicode",
        "core.symlinks", "core.fscache", "core.preloadindex",
        "core.untrackedcache", "feature.manyfiles",
        "user.name", "user.email", "user.signingkey", "pull.rebase",
        "init.defaultbranch",
        "remote.<name>.url", "remote.<name>.fetch", "remote.<name>.pushurl",
        "branch.<name>.remote", "branch.<name>.merge", "branch.<name>.rebase",
        "branch.<name>.vscode-merge-base",
    ), "inert"),
    **dict.fromkeys(("commit.gpgsign",), "pinned"),
}
CONFIG_ALLOWLIST: tuple[str, ...] = tuple(CONFIG_ALLOWLIST_REASONS)
CONFIG_ALLOWLIST_EXACT: frozenset[str] = frozenset(
    k for k in CONFIG_ALLOWLIST if "<name>" not in k)
CONFIG_ALLOWLIST_PATTERNS: tuple[str, ...] = tuple(
    k for k in CONFIG_ALLOWLIST if "<name>" in k)
_PATTERN_ENDS = tuple(tuple(k.split("<name>")) for k in CONFIG_ALLOWLIST_PATTERNS)


# The subsections a refusal may name, per section: a closed vocabulary of
# literal names hostgit knows (the git-lfs filter). A subsection is free text
# the repository wrote (a credential helper or `url.*.insteadOf` subsection can
# hold a URL with userinfo), so it is reported only on an exact match here and
# is otherwise dropped. Each entry is a public commitment: add one when a host
# needs it, never on a guess.
CONFIG_SUBSECTIONS: dict[str, frozenset[str]] = {"filter": frozenset({"lfs"})}

# Git only admits this vocabulary for a section or a variable name, and prints
# it lowercased. Anything else is not git's text and is not echoed.
_KEY_WORD = re.compile(r"[a-z0-9-]+")


@dataclass(frozen=True)
class ConfigKey:
    """A config key outside the allowlist, as structure: `section` and `name`
    are git vocabulary, `subsection` is set only from CONFIG_SUBSECTIONS."""

    section: str
    name: str
    subsection: str | None = None


def _config_refusal(key: str) -> Refused:
    """The refusal for a config key outside the allowlist. A key is
    `section[.subsection].name`: the code keeps the text before the first dot
    and after the last one, and `config` carries the same key as structure
    when both words are git vocabulary."""
    section, _, rest = key.partition(".")
    sub, dot, name = rest.rpartition(".")
    code = f"config-key:{section}.{name}"
    if not (_KEY_WORD.fullmatch(section) and _KEY_WORD.fullmatch(name)):
        return Refused(code)
    allowed = CONFIG_SUBSECTIONS.get(section, frozenset())
    return Refused(code, ConfigKey(section, name,
                                   sub if dot and sub in allowed else None))


def config_key_allowed(key: str) -> bool:
    """True when `key` (as `git config --list` prints it) is in the allowlist."""
    if key in CONFIG_ALLOWLIST_EXACT:
        return True
    return any(len(key) > len(head) + len(tail) and key.startswith(head)
               and key.endswith(tail) for head, tail in _PATTERN_ENDS)


class Posture(enum.Enum):
    AMBIENT = "ambient"
    SEALED = "sealed"


@dataclass(frozen=True)
class Checkout:
    """A project checkout as hostgit resolved it. `root` is the work tree top;
    `gitdir` is the validated git directory, or None when git was left to
    decide it (AMBIENT)."""

    root: str
    gitdir: str | None = None


# The codes that mean "there is no checkout at this path": hostgit looked and
# found none, so nothing was refused. Every other code means a checkout exists
# (or may exist) and hostgit would not vouch for it. `outside-ceiling` is NOT
# here: hostgit did not look there, so a checkout may exist. `not-a-dir` is
# only ever produced for the asked path itself (never for a `.git` entry).
NO_CHECKOUT_CODES = frozenset({"no-git-below-ceiling", "not-a-dir"})


@dataclass(frozen=True)
class Refused:
    """A project read that gave no answer. `reason` is a short stable code
    ("git-failed" in AMBIENT: git missing, slow, or exited non-zero). `config`
    is the offending key as structure when the code is a `config-key:` one and
    its words are git vocabulary, else None; it is derived from the same key as
    the code, so equality compares the code alone."""

    reason: str
    config: ConfigKey | None = field(default=None, compare=False)

    @property
    def no_checkout(self) -> bool:
        """True when the code says there is no checkout at the path (see
        `NO_CHECKOUT_CODES`): a directory outside any repository, not a
        refused checkout."""
        return self.reason in NO_CHECKOUT_CODES

    def as_dict(self) -> dict:
        """The JSON shape a host branches on: `{"code", "config"}`, where
        `config` is `{"section", "name", "subsection"}` or None."""
        cfg = self.config
        return {"code": self.reason,
                "config": None if cfg is None else {
                    "section": cfg.section, "name": cfg.name,
                    "subsection": cfg.subsection}}


@dataclass(frozen=True)
class Declaration:
    """A project's identity as its host stated it: the real path of `root`, the
    bucket `slug` its data lives under, and optionally its `origin_url`."""

    root: str
    slug: str
    origin_url: str | None = None


def _key(path) -> str:
    """The one key a root is compared by: `normcase(realpath)`, the way
    recorded roots are (`store.root_eq`). Case-sensitive where the platform
    is, so POSIX is unchanged."""
    return os.path.normcase(os.path.realpath(path))


_declared: dict[str, Declaration] = {}  # keyed by `_key(root)`

_configured: Posture | None = None
_ceiling: str | None = None
_refusal_log: dict[tuple[str, str], None] = {}


def _coerce(value: Posture | str) -> Posture:
    if isinstance(value, Posture):
        return value
    try:
        return Posture(str(value).strip().lower())
    except ValueError:
        raise ValueError(
            f"unknown git posture {value!r}: use 'ambient' or 'sealed'"
        ) from None


def configure(*, posture: Posture | str | None, ceiling=None) -> None:
    """Select the posture for this process; None goes back to the env/default.
    An explicit choice beats `DAIMON_GIT_POSTURE`. `ceiling` is the trust root
    SEALED never walks above (default `Path.home()`; None keeps the default).
    Configure before the first project read: callers memoize what they ask."""
    global _configured, _ceiling
    _configured = None if posture is None else _coerce(posture)
    _ceiling = None if ceiling is None else os.fspath(ceiling)


def ceiling() -> str:
    """The SEALED trust root, symlinks resolved."""
    return os.path.realpath(_ceiling if _ceiling is not None else Path.home())


def posture() -> Posture:
    """The posture in force. A bad `DAIMON_GIT_POSTURE` value is an error, not
    a quiet fallback to AMBIENT."""
    if _configured is not None:
        return _configured
    raw = os.environ.get(POSTURE_ENV)
    if raw is None or not raw.strip():
        return Posture.AMBIENT
    try:
        return _coerce(raw)
    except ValueError:
        raise ValueError(
            f"{POSTURE_ENV}={raw!r}: use 'ambient' or 'sealed'") from None


def _reset() -> None:
    """Back to an unconfigured process. Test hook (conftest calls it)."""
    global _configured, _ceiling
    _configured = None
    _ceiling = None
    _refusal_log.clear()
    _gate_memo.clear()
    _declared.clear()


# ---- the spawn seam -------------------------------------------------------


MAX_OUTPUT: int = 64 * 1024 * 1024  # default stdout cap for run / run_bytes
STDERR_CAP: int = 64 * 1024         # stderr kept up to this; the rest is drained
OUTPUT_LIMIT_RC: int = 126          # stdout exceeded max_output (never partial)


@dataclass(frozen=True)
class Capture:
    """An opt-in bounded byte capture for `_spawn`: stdout is kept up to
    `limit` bytes (one more byte kills the child), stderr up to `stderr_limit`
    (the rest is read and dropped so a chatty child cannot block on a full
    pipe), and `input`, when given, is written once to the child's stdin."""

    limit: int
    stderr_limit: int = STDERR_CAP
    input: bytes | None = None


class _OutputLimit(Exception):
    """A capture's stdout went over its limit; the child was killed and the
    output discarded."""


_CHUNK = 64 * 1024


def _text(raw: bytes) -> str:
    """Bytes as `subprocess.run(text=True)` would have made them: the locale
    encoding, strict errors, universal newlines. The one place sealed output
    becomes text (`run`); a non-decodable output raises UnicodeDecodeError, as
    it always did."""
    return io.TextIOWrapper(io.BytesIO(raw), encoding=None, newline=None).read()


def _pump(stream, limit: int, sink: list, over: threading.Event, proc) -> None:
    """Reader thread body: collect up to `limit` bytes, then either kill the
    child (stdout: `over` is set) or keep draining without keeping (stderr)."""
    kept = 0
    try:
        while True:
            chunk = stream.read(_CHUNK)
            if not chunk:
                return
            if kept + len(chunk) > limit:
                if over is not None:
                    over.set()
                    proc.kill()
                    return
                chunk = chunk[:limit - kept]
            sink.append(chunk)
            kept += len(chunk)
    except (OSError, ValueError):
        return


def _feed(proc, data: bytes) -> None:
    """Write the request to the child's stdin and close it; a child that
    exits without reading it (broken pipe) is not an error here."""
    try:
        proc.stdin.write(data)
    except OSError:
        pass
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass


def _capture_run(argv, env, cwd, timeout, stdin, capture: Capture
                 ) -> subprocess.CompletedProcess:
    """`subprocess.run` for bytes with a bound: two reader threads (portable,
    no selectors, no fd reads), a deadline, a kill on breach. Raises
    `subprocess.TimeoutExpired` on a hang and `_OutputLimit` when stdout is
    over `capture.limit`; never returns a prefix."""
    feed = capture.input is not None
    proc = subprocess.Popen(
        argv, env=env, cwd=cwd, bufsize=0, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, stdin=subprocess.PIPE if feed else stdin)
    over = threading.Event()
    out: list[bytes] = []
    err: list[bytes] = []
    threads = [
        threading.Thread(target=_pump, daemon=True,
                         args=(proc.stdout, capture.limit, out, over, proc)),
        threading.Thread(target=_pump, daemon=True,
                         args=(proc.stderr, capture.stderr_limit, err, None,
                               proc)),
    ]
    if feed:
        threads.append(threading.Thread(target=_feed, daemon=True,
                                        args=(proc, capture.input)))
    for thread in threads:
        thread.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        raise subprocess.TimeoutExpired(argv, timeout) from None
    finally:
        for thread in threads:
            thread.join(timeout=5)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()
    if over.is_set():
        raise _OutputLimit()
    return subprocess.CompletedProcess(
        argv, proc.returncode, stdout=b"".join(out), stderr=b"".join(err))


def _spawn(argv, env, cwd, timeout, stdin=None, *,
           capture: Capture | None = None) -> subprocess.CompletedProcess:
    """Run argv to completion. The only place a git command is forked; raises
    whatever subprocess raises, callers contain it.

    Default (`capture=None`): output is locale-decoded text, unbounded; every
    ambient read and config listing uses it. With a `Capture`: stdout and
    stderr come back as bytes, bounded, and `_OutputLimit` is raised when
    stdout is over the limit. Sealed object or path output always takes the
    capture route, so it never passes a decode here."""
    if capture is not None:
        return _capture_run(argv, env, cwd, timeout, stdin, capture)
    return subprocess.run(
        argv, capture_output=True, text=True, timeout=timeout,
        env=env, cwd=cwd, stdin=stdin,
    )


def _spawn_async(argv, env, cwd, stdin):
    """Popen for the parallel worldcheck probes: stdout piped, stderr dropped,
    stdin a pipe (`subprocess.PIPE`) or /dev/null."""
    return subprocess.Popen(
        argv, cwd=cwd, env=env, stdin=stdin,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)


# ---- argv and env, built in one place -------------------------------------


_scratch: str | None = None


def _scratch_root() -> str | None:
    """A private, daimon-owned directory (mode 0700) created once per process
    and removed at exit. None when one cannot be made."""
    global _scratch
    if _scratch is None:
        try:
            root = tempfile.mkdtemp(prefix="daimon-hostgit-")
        except OSError:
            return None
        atexit.register(shutil.rmtree, root, ignore_errors=True)
        _scratch = root
    return _scratch


def _hooks_dir() -> str:
    """The empty directory every git call names as `core.hooksPath`, so no
    hook can run whatever a repository's own config says. git treats a
    hooksPath with no such hook file as "no hook"; `/dev/null` behaves the same
    on git 2.50 (checked), so it is the fallback when no scratch dir exists."""
    root = _scratch_root()
    if root is None:
        return os.devnull
    path = os.path.join(root, "no-hooks")
    try:
        os.makedirs(path, mode=0o700, exist_ok=True)
    except OSError:
        return os.devnull
    return path


def _hardening() -> list[str]:
    """The `-c` options in front of EVERY git subcommand hostgit runs: no
    filesystem-monitor program, no hooks, no commit or tag signing."""
    return ["-c", "core.fsmonitor=false", "-c", f"core.hooksPath={_hooks_dir()}",
            "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"]


def _argv(*args, path=None, options=()) -> list[str]:
    """`git <hardening> [-C path] [options...] args...`"""
    head = ["git", *_hardening()]
    if path is not None:
        head += ["-C", str(path)]
    return [*head, *options, *(str(a) for a in args)]


def _project_env() -> dict[str, str]:
    """AMBIENT: the process environment, copied. Ambient GIT_* is honored."""
    return dict(os.environ)


_SPAWN_FAILURES = (OSError, subprocess.SubprocessError, ValueError)


def _read(argv, *, cwd=None, timeout) -> str | None:
    """Run a project read; stdout on rc 0, else None. Never raises."""
    try:
        proc = _spawn(argv, _project_env(), cwd, timeout)
    except _SPAWN_FAILURES:
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


# ---- SEALED: finding and validating the checkout -------------------------

_SEALED_PASS = ("PATH", "LANG", "LC_ALL", "TMPDIR")
_REFUSAL_CAP = 256


def _sealed() -> bool:
    return posture() is Posture.SEALED


def refusals() -> list[tuple[str, str]]:
    """(path, code) for every checkout SEALED refused in this process."""
    return list(_refusal_log)


def _refuse(path, code: str, config: ConfigKey | None = None) -> Refused:
    key = (os.fspath(path), code)
    if key not in _refusal_log:
        if len(_refusal_log) < _REFUSAL_CAP:
            _refusal_log[key] = None
        log.warning("hostgit: git checkout %s refused (%s)", key[0], code)
    return Refused(code, config)


def below(child: str, parent: str) -> bool:
    """`child` is `parent` or lies below it, separator-bounded. Compared the
    way recorded roots are (`store.root_eq`): `normcase` on both sides, so a
    path in another case on a case-insensitive volume is still below.

    The one containment test for live (realpath'd) roots. It is defined here,
    not beside `root_eq`, because `store` imports this module and this module
    imports nothing from the package; `store.root_below` is the same function
    under the name the rest of the package uses."""
    child, parent = os.path.normcase(child), os.path.normcase(parent)
    return child == parent or child.startswith(parent.rstrip(os.sep) + os.sep)


def _lstat(path):
    try:
        return os.lstat(path)
    except OSError:
        return None


# The only contents a `commondir` may hold: the gitdir naming itself. A host
# can then keep the file read-only so that nothing redirects the repository.
# Compared as bytes: nothing is stripped, normalized or resolved.
_SELF_COMMONDIR = (b".", b".\n")


def _names_itself(path: str) -> bool:
    """Whether `path` is absent, or a regular file holding exactly one of
    `_SELF_COMMONDIR`. Anything that cannot be established is False."""
    try:
        seen = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False
    if not stat.S_ISREG(seen.st_mode):
        return False
    # The entry may be replaced after the lstat: never follow a link, never
    # wait on a pipe, and believe only the file that was inspected. O_BINARY
    # keeps Windows from reading CRLF as LF.
    flags = os.O_RDONLY
    for name in ("O_NOFOLLOW", "O_NONBLOCK", "O_BINARY"):
        flags |= getattr(os, name, 0)
    longest = max(map(len, _SELF_COMMONDIR))
    try:
        fd = os.open(path, flags)
        try:
            opened = os.fstat(fd)
            if not stat.S_ISREG(opened.st_mode) \
                    or not os.path.samestat(seen, opened):
                return False
            content = b""
            while len(content) <= longest:
                chunk = os.read(fd, longest + 1 - len(content))
                if not chunk:
                    break
                content += chunk
        finally:
            os.close(fd)
    except OSError:
        return False
    return content in _SELF_COMMONDIR


def _gitdir_problem(git: str) -> str | None:
    """Why `git` is not a plain main gitdir (a code), or None."""
    if not _names_itself(os.path.join(git, "commondir")):
        return "commondir"
    for name, want_dir in (("HEAD", False), ("objects", True), ("refs", True)):
        st = _lstat(os.path.join(git, name))
        if st is None:
            return "empty-gitdir"
        ok = stat.S_ISDIR(st.st_mode) if want_dir else stat.S_ISREG(st.st_mode)
        if not ok:
            return "empty-gitdir"
    cfg = _lstat(os.path.join(git, "config"))
    if cfg is not None and stat.S_ISLNK(cfg.st_mode):
        return "symlink"
    return None


def _inspect(directory: str) -> Checkout | str | None:
    """None when `directory` has no `.git` entry; a Checkout when it holds a
    valid main gitdir; else the refusal code."""
    dot = os.path.join(directory, ".git")
    try:
        st = os.lstat(dot)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError:
        return "unreadable"
    if stat.S_ISLNK(st.st_mode):
        return "symlink"
    if stat.S_ISREG(st.st_mode):
        return "gitfile"
    if not stat.S_ISDIR(st.st_mode):
        return "empty-gitdir"
    return _gitdir_problem(dot) or Checkout(root=directory, gitdir=dot)


def _seal(path) -> Checkout | Refused:
    raw = os.fspath(path)
    if not os.path.isdir(raw):
        return _refuse(raw, "not-a-dir")
    real = os.path.realpath(raw)
    top = ceiling()
    if not below(real, top):
        return _refuse(raw, "outside-ceiling")
    dec = _declaration_covering(real)
    if dec is not None:
        # The host named the root: no walking up, nothing nearer is adopted.
        got = _inspect(dec.root)
        if isinstance(got, Checkout):
            return got
        return _refuse(raw, got or "no-git-below-ceiling")
    current = real
    while current != top:
        got = _inspect(current)
        if isinstance(got, Checkout):
            return got
        if isinstance(got, str):
            return _refuse(raw, got)
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return _refuse(raw, "no-git-below-ceiling")


# Every sealed git process runs under these, from this one dict (the sealed
# env and the listing env both use it, so a new pin cannot be added to one and
# forgotten in the other). Replace refs and info/grafts are repository state
# that changes what cat-file, ls-tree, show, log and rev-list answer, so both
# are switched off: GIT_NO_REPLACE_OBJECTS does not disable grafts, which need
# their own pin. `-c core.useReplaceRefs=false` is not reliable for plumbing.
_SEALED_PINS: dict[str, str] = {
    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_ATTR_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1",
    "GIT_GRAFT_FILE": os.devnull, "GIT_NO_LAZY_FETCH": "1",
}


def _sealed_env(co: Checkout) -> dict[str, str]:
    env = {k: os.environ[k] for k in _SEALED_PASS if k in os.environ}
    env.update(_SEALED_PINS)
    env.update({
        "GIT_DIR": str(co.gitdir), "GIT_COMMON_DIR": str(co.gitdir),
        "GIT_WORK_TREE": co.root,
    })
    return env


def _sealed_config(co: Checkout, *flags) -> subprocess.CompletedProcess | None:
    """`git config --file <gitdir>/config --no-includes <flags>` in the root
    under the sealed env, or None when git could not run."""
    argv = _argv("config", "--file", os.path.join(str(co.gitdir), "config"),
                 "--no-includes", *flags)
    try:
        return _spawn(argv, _sealed_env(co), co.root, PROJECT_TIMEOUT)
    except _SPAWN_FAILURES:
        return None


def _sealed_head_branch(co: Checkout) -> str | None:
    git = str(co.gitdir)
    try:
        with open(os.path.join(git, "HEAD"), encoding="utf-8",
                  errors="replace") as handle:
            head = handle.read(512).strip()
    except OSError:
        return None
    prefix = "ref: refs/heads/"
    if not head.startswith(prefix):
        return None  # detached
    name = head[len(prefix):]
    if not name or "\n" in name or "\x00" in name or ".." in name:
        return None
    # An unborn branch has no ref yet; rev-parse answers nothing for it, so
    # the sealed read does too.
    if os.path.isfile(os.path.join(git, "refs", "heads", *name.split("/"))):
        return name
    try:
        with open(os.path.join(git, "packed-refs"), encoding="utf-8",
                  errors="replace") as handle:
            needle = f" refs/heads/{name}"
            if any(line.rstrip("\n").endswith(needle) for line in handle):
                return name
    except OSError:
        pass
    return None


# ---- SEALED: the config gate ----------------------------------------------

_CONFIG_MEMO_CAP = 512
# (gitdir, config mtime_ns, size, inode) -> the refusal, or None for "passed".
_gate_memo: dict[tuple[str, int, int, int], Refused | None] = {}

_CONFIG_SIBLINGS = (("config.worktree", "worktree-config"),
               (os.path.join("objects", "info", "alternates"), "alternates"))


def _present(path: str) -> bool:
    """Whether `path` exists (lstat). Anything but "no such entry" is an error
    the caller must treat as a refusal, never as absence."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True


def _scratch_subdir(name: str) -> str | None:
    """A dedicated empty directory `name` inside the scratch root, or None."""
    root = _scratch_root()
    if root is None:
        return None
    path = os.path.join(root, name)
    try:
        os.makedirs(path, mode=0o700, exist_ok=True)
    except OSError:
        return None
    return path


def _listing_cwd() -> str | None:
    return _scratch_subdir("config-cwd")


def _listing_env() -> dict[str, str]:
    """The sealed pins minus every repository pin, plus a ceiling at the
    scratch root, so discovery can never walk up into a repository."""
    env = {k: os.environ[k] for k in _SEALED_PASS if k in os.environ}
    env.update(_SEALED_PINS)
    env["GIT_CEILING_DIRECTORIES"] = str(_scratch_root())
    return env


def _listing_verdict(co: Checkout) -> Refused | None:
    """The listing runs OUTSIDE the repository (no GIT_DIR, scratch cwd, ceiling
    at the scratch root) so git never reads the config it is vetting while it
    starts up; a scratch directory that cannot be made fails closed."""
    cwd = _listing_cwd()
    if cwd is None:
        return Refused("config-unreadable")
    argv = _argv("config", "--file", os.path.join(str(co.gitdir), "config"),
                 "--no-includes", "--list", "-z")
    try:
        done = _spawn(argv, _listing_env(), cwd, PROJECT_TIMEOUT)
    except _SPAWN_FAILURES:
        return Refused("config-unreadable")
    if done.returncode != 0:
        return Refused("config-unreadable")
    for entry in done.stdout.split("\0"):
        if not entry:
            continue
        key = entry.split("\n", 1)[0]
        if not config_key_allowed(key):
            return _config_refusal(key)
    return None


def _config_gate(co: Checkout) -> Refused | None:
    """The refusal for a shape-valid checkout whose config is not data
    only, or None. Runs the one-file listing at most once per config state."""
    git = str(co.gitdir)
    try:
        for rel, code in _CONFIG_SIBLINGS:
            if _present(os.path.join(git, rel)):
                return Refused(code)
        cfg = os.path.join(git, "config")
        try:
            st = os.lstat(cfg)
        except (FileNotFoundError, NotADirectoryError):
            return None  # no config file: nothing to take from it
    except OSError:
        return Refused("unreadable")
    key = (git, st.st_mtime_ns, st.st_size, st.st_ino)
    if key in _gate_memo:
        return _gate_memo[key]
    verdict = _listing_verdict(co)
    if verdict is not None and verdict.reason == "config-unreadable":
        # A listing that timed out or failed to spawn says nothing about the
        # config. Pinning it would refuse a healthy checkout until the file
        # changes, so the next call asks git again.
        return verdict
    if len(_gate_memo) >= _CONFIG_MEMO_CAP:
        _gate_memo.clear()
    _gate_memo[key] = verdict
    return verdict


# ---- project checkouts ----------------------------------------------------


def project(path) -> Checkout | Refused:
    """The checkout `path` belongs to. AMBIENT: git's own answer for the
    work-tree top. SEALED: the validated checkout whose config passed the
    allowlist gate, or a `Refused` code. No Checkout leaves here ungated."""
    if _sealed():
        co = _seal(path)
        if isinstance(co, Refused):
            return co
        refused = _config_gate(co)
        if refused is None:
            return co
        return _refuse(os.fspath(path), refused.reason, refused.config)
    out = _read(_argv("rev-parse", "--show-toplevel", path=path),
                timeout=PROJECT_TIMEOUT)
    top = (out or "").strip()
    return Checkout(root=top) if top else Refused("git-failed")


def origin_url(path, timeout: float = ORIGIN_TIMEOUT) -> str | None:
    """`origin`'s URL, or None on any failure (no git, not a repo, no remote)."""
    if _sealed():
        co = project(path)
        if isinstance(co, Refused):
            return None
        stated = _declared.get(_key(co.root))
        if stated is not None and stated.origin_url is not None:
            return stated.origin_url
        done = _sealed_config(co, "--get", "remote.origin.url")
        if done is None or done.returncode != 0:
            return None
        return done.stdout.strip() or None
    out = _read(_argv("remote", "get-url", "origin", path=path), timeout=timeout)
    return (out or "").strip() or None


def branch(path) -> str | None:
    """The checked-out branch name, or None: not a repo, unborn or DETACHED HEAD
    (rev-parse prints the literal "HEAD" for that, which is not a branch)."""
    if _sealed():
        co = project(path)
        return None if isinstance(co, Refused) else _sealed_head_branch(co)
    out = _read(_argv("rev-parse", "--abbrev-ref", "HEAD", path=path),
                timeout=PROJECT_TIMEOUT)
    name = (out or "").strip()
    return None if not name or name == "HEAD" else name


def remote_listing(path) -> str | None:
    """Every remote URL (AMBIENT: `git remote -v` output), or None when no
    answer could be had. An empty string means git answered and listed no
    remote, which is a different fact."""
    if _sealed():
        co = project(path)
        if isinstance(co, Refused):
            return None
        done = _sealed_config(co, "--get-regexp", r"^remote\..*\.url$")
        if done is None or done.returncode not in (0, 1):
            return None
        return done.stdout if done.returncode == 0 else ""
    return _read(_argv("remote", "-v", path=path), timeout=PROJECT_TIMEOUT)


_GITHUB_URL = re.compile(
    r"^(?:https?://(?:[^@/\s]+@)?|ssh://git@|git@)github\.com[/:]"
    r"([^/\s]+)/([^/\s]+?)(?:\.git)?/?$")


def github_repo(path) -> str | None:
    """`owner/name` of `origin` when it is a github.com URL, else None."""
    url = origin_url(path)
    match = _GITHUB_URL.match(url or "")
    return f"{match.group(1)}/{match.group(2)}" if match else None


def user_name(cwd) -> str:
    """`git config user.name` as seen from `cwd`, "" when unset or on failure.
    SEALED never asks git: the name comes from DAIMON_AUTHOR or the OS user."""
    if _sealed():
        return ""
    out = _read(_argv("config", "user.name"), cwd=cwd, timeout=PROJECT_TIMEOUT)
    return (out or "").strip()


def has_entry(path) -> bool:
    """True when `path` itself holds a `.git` entry. SEALED: a real directory
    only (a file or symlink does not count)."""
    if _sealed():
        st = _lstat(os.path.join(os.fspath(path), ".git"))
        return st is not None and stat.S_ISDIR(st.st_mode)
    return (Path(path) / ".git").exists()


def has_gitfile(path) -> bool:
    """True when `path` holds a `.git` that is a regular FILE (a pointer, which
    is what a linked worktree has). One lstat, no git spawn, and the same
    answer in both postures: it reports the shape of the entry and never
    follows it."""
    st = _lstat(os.path.join(os.fspath(path), ".git"))
    return st is not None and stat.S_ISREG(st.st_mode)


def linked_main(path) -> str | None:
    """The real path of the main repository that LISTS `path` as one of its
    linked worktrees, or None. AMBIENT only: SEALED never asks (its project
    directories are writable by a less trusted party and `project` refuses a
    gitfile there), and a directory whose `.git` is not a regular file (an
    ordinary repo, a symlink, nothing) never forks git: one `lstat` decides.

    The `.git` file only chooses WHICH repository git is asked about; it is
    never believed. The authority is that repository's own admin directory,
    reached through one `git worktree list --porcelain -z`, and the answer is
    accepted only when ALL of these hold:

    * the first entry is a main working tree: not bare, and `<main>/.git`
      exists (a `--separate-git-dir` repository lists its git store first);
    * `realpath(path)` equals one of the LINKED entries (a directory that
      merely points at a victim's admin dir is not in the victim's list);
    * the main differs from `path` (a submodule lists itself first).

    `-z` is required: git older than 2.36 fails the call and the answer is
    None, with no newline-separated fallback, because a newline in a path or a
    lock reason could forge an entry there. A failure of any kind is None, so
    a worktree keeps its own bucket rather than a wrong one. A positive answer
    is memoized per process keyed on `_admin_stamp`, a None never is, and
    `config.resolve_project_root.cache_clear()` empties it."""
    try:
        if _sealed() or not has_gitfile(path):
            return None
        real = os.path.realpath(os.fspath(path))
    except ValueError:  # a NUL in the path names no folder; a bad posture
        return None     # setting is not a reason to look
    stamp = _admin_stamp(real)
    if stamp is not None:
        held = _LINKED_MEMO.get(real)
        if held is not None and held[0] == stamp:
            return held[1]
    main = _ask_linked_main(real)
    if main is not None and stamp is not None:
        if len(_LINKED_MEMO) >= 256:
            _LINKED_MEMO.clear()
        _LINKED_MEMO[real] = (stamp, main)
    return main


# real path -> (stamp, main). A POSITIVE answer is remembered only with the
# stamp of what it depends on (below); a None is never remembered, so a failed
# or transient first ask cannot outlive the failure.
_LINKED_MEMO: dict[str, tuple[tuple, str]] = {}


def _admin_stamp(real: str) -> tuple | None:
    """What a remembered answer depends on: the identity of the `.git` file
    and of the admin directory it names (with that directory's `gitdir`
    file), so a worktree removed and added again at the same path, or pruned
    by its main, is asked again. Read only to KEY the memo: the file's text is
    never believed, the list still decides. None (nothing is remembered) when
    any piece is missing or unreadable."""
    try:
        dot = os.path.join(real, ".git")
        st = os.lstat(dot)
        with open(dot, "r", encoding="utf-8", errors="replace") as fh:
            first = fh.readline().strip()
        if not first.startswith("gitdir:"):
            return None
        admin = os.path.normpath(os.path.join(
            real, first[len("gitdir:"):].strip()))
        ast = os.lstat(admin)
        gst = os.lstat(os.path.join(admin, "gitdir"))
    except (OSError, ValueError):
        return None
    return (st.st_ino, st.st_mtime_ns, st.st_size, admin,
            ast.st_ino, ast.st_mtime_ns, gst.st_ino, gst.st_mtime_ns)


def _ask_linked_main(real: str) -> str | None:
    out = _read(_argv("worktree", "list", "--porcelain", "-z", path=real),
                timeout=PROJECT_TIMEOUT)
    if not out:
        return None
    # Records are NUL-terminated attribute fields, a record ends at an empty
    # one. Only a field that STARTS "worktree " opens a record, so nothing a
    # path or a lock reason carries can open one (NUL cannot be in either).
    entries: list[list] = []  # [path, is_bare]
    current = None
    for attr in out.split("\0"):
        if not attr:
            current = None
        elif attr.startswith("worktree "):
            current = [attr[len("worktree "):], False]
            entries.append(current)
        elif attr == "bare" and current is not None:
            current[1] = True
    if len(entries) < 2 or entries[0][1]:
        return None
    main = os.path.realpath(entries[0][0])
    # Compared the way recorded roots are (`store.root_eq`): normcase.
    linked = {os.path.normcase(os.path.realpath(path))
              for path, bare in entries[1:] if not bare}
    if (os.path.normcase(main) == os.path.normcase(real)
            or os.path.normcase(real) not in linked):
        return None
    # A repository made with --separate-git-dir lists its git STORE as the
    # main entry: the main must be a working tree, so `<main>/.git` exists.
    if not os.path.lexists(os.path.join(main, ".git")):
        return None
    return main


def _clear_linked_main() -> None:
    _LINKED_MEMO.clear()


linked_main.cache_clear = _clear_linked_main  # type: ignore[attr-defined]


def root_commit(path) -> str | None:
    """The hash of the first root commit reachable from HEAD, or None (no git,
    not a repo, no commits). Evidence for `bucket stamp`, never an identity.
    SEALED never asks: a sealed run has no use for an anchor and the run
    families are a closed set, so the answer is None."""
    if _sealed():
        return None
    out = _read(_argv("rev-list", "--max-parents=0", "HEAD", "--", path=path),
                timeout=PROJECT_TIMEOUT)
    roots = sorted(line.strip() for line in (out or "").splitlines()
                   if line.strip())
    return roots[0] if roots else None


def refs_dir(path) -> Path | None:
    """The git dir whose refs/heads is authoritative for `path`, or None.
    In a linked WORKTREE `.git` is a file pointing at <common>/worktrees/<x>,
    whose refs live back in the common dir; reading the worktree dir instead
    would report every branch gone. SEALED: the validated gitdir only."""
    if _sealed():
        co = project(path)
        if isinstance(co, Refused):
            return None
        refs = Path(str(co.gitdir))
        return refs if (refs / "refs" / "heads").is_dir() else None
    dot = Path(path) / ".git"
    if dot.is_file():
        text = dot.read_text(encoding="utf-8", errors="replace").strip()
        if not text.startswith("gitdir:"):
            return None
        gitdir = Path(text.split(":", 1)[1].strip())
        if not gitdir.is_absolute():
            gitdir = Path(path) / gitdir
        common = gitdir / "commondir"
        if common.is_file():
            rel = common.read_text(encoding="utf-8", errors="replace").strip()
            if rel:
                gitdir = gitdir / rel
        dot = gitdir.resolve()
    # No refs/heads means this is not a readable repo (or not a repo at all):
    # answering MISSING there would fabricate a contradiction for every claim.
    return dot if (dot / "refs" / "heads").is_dir() else None


# ---- SEALED: declared identity --------------------------------------------------

_SLUG = re.compile(r"[\w-]+")


def declare(root, *, slug: str, origin_url: str | None = None) -> Declaration:
    """State a project's identity once per process (SEALED only).

    `slug` names the bucket daimon uses for `root` (word characters and '-',
    so `store.project_slug` leaves it alone), `origin_url` is what
    `origin_url()` answers without asking git. A declaration is DATA: the root
    still passes the shape check and the config gate, a path under it resolves
    to it (nothing nearer is adopted), and a declared root that is refused is
    refused for writes like any other. Declaring a root again with the same
    values changes nothing; with different values it raises ValueError, because
    identity does not flip mid-process. Raises RuntimeError outside SEALED."""
    if not _sealed():
        raise RuntimeError("declare() needs SEALED posture: ambient git "
                           "derives identity from the checkout itself")
    if not isinstance(slug, str) or not _SLUG.fullmatch(slug):
        raise ValueError(f"slug {slug!r} must be word characters and '-' only")
    if origin_url is not None and not isinstance(origin_url, str):
        raise ValueError("origin_url must be a string or None")
    new = Declaration(os.path.realpath(root), slug, origin_url)
    old = _declared.setdefault(_key(new.root), new)
    if (old.slug, old.origin_url) != (new.slug, new.origin_url):
        raise ValueError(f"{new.root} is already declared as {old}, "
                         f"cannot redeclare it as {new}")
    return old


def declared(root) -> Declaration | None:
    """The declaration for exactly this root (symlinks resolved), or None."""
    return _declared.get(_key(root))


def declared_slug(path) -> str | None:
    """The declared bucket slug when SEALED and `path` is a declared root (an
    absolute path; a bare slug never matches), else None. The one place
    `store.project_slug` asks."""
    if not _declared:
        return None
    text = os.fspath(path) if not isinstance(path, str) else path
    if not os.path.isabs(text) or not _sealed():
        return None
    found = _declared.get(_key(text))
    return None if found is None else found.slug


def _declaration_covering(real: str) -> Declaration | None:
    """The deepest declared root that `real` is, or is below."""
    best = None
    for dec in _declared.values():
        if below(real, dec.root) and (best is None
                                       or len(dec.root) > len(best.root)):
            best = dec
    return best


# ---- SEALED: run and init ---------------------------------------------------


class RunFamily(NamedTuple):
    """`options` go before the subcommand (`-c k=v`); `flags` right after it."""

    options: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()


_DIFFS = RunFamily(options=("-c", "diff.external="),
                   flags=("--no-ext-diff", "--no-textconv",
                          "--ignore-submodules=all"))

# The subcommands `run()` serves. The key must be argv[1] after the hardening
# options, so no alias and no option (`-c`, `-C`, `--exec-path`) can stand in
# for one. Flags were checked against git 2.50.1: `status` rejects
# `--no-ext-diff` and `--no-textconv`, so it carries only the submodule flag;
# `init` always re-uses an empty template. A family a host needs and this table
# lacks is added here with its own test, never passed through untyped.
RUN_FAMILIES: dict[str, RunFamily] = {
    "diff": _DIFFS, "show": _DIFFS, "log": _DIFFS, "diff-tree": _DIFFS,
    "diff-index": _DIFFS, "diff-files": _DIFFS,
    "status": RunFamily(flags=("--ignore-submodules=all",)),
    "init": RunFamily(flags=("--template=",)),
    "rev-parse": RunFamily(), "ls-files": RunFamily(), "ls-tree": RunFamily(),
    "cat-file": RunFamily(), "symbolic-ref": RunFamily(),
    "for-each-ref": RunFamily(), "rev-list": RunFamily(), "add": RunFamily(),
}


def _refused_process(argv, code: str, *, binary: bool = False
                     ) -> subprocess.CompletedProcess:
    text = f"refused: {code}"
    return subprocess.CompletedProcess(
        argv, 125, stdout=b"" if binary else "",
        stderr=text.encode("utf-8") if binary else text)


def _need_sealed_checkout(checkout) -> None:
    """The type and posture rules shared by every call that takes a Checkout."""
    if not isinstance(checkout, Checkout) or checkout.gitdir is None:
        raise TypeError(
            "a sealed Checkout that sealed project() returned is required, "
            f"got {type(checkout).__name__}")
    if not _sealed():
        raise RuntimeError("needs SEALED posture: no sealed spawn without a "
                           "sealed posture")


def _regate(checkout: Checkout) -> Checkout | Refused:
    """Re-run the gate on a held Checkout (memoized, so cheap). Returns the
    fresh Checkout, or the `Refused` when the checkout is now refused or its
    gitdir is not the one held (`checkout-changed`). A config can change after
    `project()` answered, so a held Checkout is never trusted."""
    fresh = project(checkout.root)
    if isinstance(fresh, Refused):
        return fresh
    if fresh.gitdir != checkout.gitdir:
        return _refuse(checkout.root, "checkout-changed")
    return fresh


def _check_max_output(max_output) -> None:
    if (not isinstance(max_output, int) or isinstance(max_output, bool)
            or max_output < 1):
        raise ValueError(
            f"max_output must be a positive int, got {max_output!r}")


def _run_bytes(checkout: Checkout, args, timeout, max_output
               ) -> subprocess.CompletedProcess:
    """The shared body of `run` and `run_bytes`: guards, gate, one bounded
    byte-capture spawn. Always bytes; `run` decodes with `_text` after."""
    _need_sealed_checkout(checkout)
    _check_max_output(max_output)
    name = str(args[0]) if args else ""
    family = RUN_FAMILIES.get(name)
    if family is None:
        raise ValueError(f"subcommand not in RUN_FAMILIES: {name!r}")
    argv = _argv(name, *family.flags, *args[1:], options=family.options)
    fresh = _regate(checkout)
    if isinstance(fresh, Refused):
        return _refused_process(argv, fresh.reason, binary=True)
    done = _spawn_bounded(argv, _sealed_env(fresh), fresh.root, timeout,
                          capture=Capture(limit=max_output))
    # The checkout may have changed while git ran, and GIT_COMMON_DIR does not
    # make git ignore a `commondir`: what it read is then not handed out.
    after = _regate(checkout)
    if isinstance(after, Refused):
        return _refused_process(argv, after.reason, binary=True)
    return done


def run(checkout: Checkout, *args, timeout: float = PROJECT_TIMEOUT,
        max_output: int = MAX_OUTPUT) -> subprocess.CompletedProcess:
    """One sealed git call on a checkout `project()` returned, output as text.

    `args[0]` must be a key of RUN_FAMILIES (ValueError otherwise); the table's
    options and flags are put around it. Env is `_sealed_env`, cwd the checkout
    root. The gate is re-run here (see `_regate`): a checkout that is now
    refused, or whose gitdir is not the one held, comes back as rc 125 and
    spawns nothing more. It runs again after git finished, and a checkout
    refused then is rc 125 with no output, whatever git did. A hang is rc 124. Stdout over `max_output` bytes
    (default 64 MiB) is rc 126 with empty stdout, never a prefix. Raises
    RuntimeError outside SEALED posture, TypeError for anything but a sealed
    `Checkout` (a path, a `Refused`, an ambient one), ValueError for a bad
    subcommand or `max_output`.

    The text is the locale decoding with universal newlines, as it always was:
    CRLF becomes LF and non-decodable output raises UnicodeDecodeError. Use
    `run_bytes` or `read_object` for exact bytes."""
    done = _run_bytes(checkout, args, timeout, max_output)
    return subprocess.CompletedProcess(
        done.args, done.returncode, stdout=_text(done.stdout),
        stderr=_text(done.stderr))


def run_bytes(checkout: Checkout, *args, timeout: float = PROJECT_TIMEOUT,
              max_output: int = MAX_OUTPUT) -> subprocess.CompletedProcess:
    """`run` returning bytes: same gate, family table, guards and rc codes
    (124 timeout, 125 refused, 126 output over `max_output`), stdout and stderr
    exactly as git wrote them. Never raises UnicodeDecodeError. Stderr is kept
    up to `STDERR_CAP` bytes."""
    return _run_bytes(checkout, args, timeout, max_output)


OBJECT_KINDS = ("blob", "commit", "tree", "tag")
OBJECT_READ_CODES = ("refused", "not-found", "wrong-type", "too-large",
                     "timeout", "mismatch", "git-failed", "unavailable")
_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_HEADER_ROOM = 128  # "<oid> <type> <size>\n" plus the trailing newline


class ObjectReadError(Exception):
    """`read_object` produced no bytes. `code` is one of OBJECT_READ_CODES;
    `oid` is the id the caller supplied; `refusal` is the gate's `Refused` when
    the code is `refused`, else None. The message is the code and that oid,
    never git's stderr or any repository text; no partial bytes are attached."""

    def __init__(self, code: str, oid: str, refusal: Refused | None = None):
        super().__init__(f"{code}: {oid}")
        self.code = code
        self.oid = oid
        self.refusal = refusal


def _check_object_request(oid, kind, max_bytes, timeout) -> None:
    if not isinstance(oid, str) or not _OID.fullmatch(oid):
        raise ValueError("oid must be a full lowercase hex object id "
                         "(40 or 64 characters)")
    if kind not in OBJECT_KINDS:
        raise ValueError(f"kind must be one of {OBJECT_KINDS}, got {kind!r}")
    if (not isinstance(max_bytes, int) or isinstance(max_bytes, bool)
            or max_bytes < 0):
        raise ValueError(
            f"max_bytes must be a non-negative int, got {max_bytes!r}")
    if (not isinstance(timeout, (int, float)) or isinstance(timeout, bool)
            or timeout <= 0):
        raise ValueError(f"timeout must be a positive number, got {timeout!r}")


def _parse_object(answer: bytes, oid: str, kind: str, max_bytes: int) -> bytes:
    """The body of a `cat-file --batch` answer, or ObjectReadError. Type and
    size come from git's own header for the same bytes; the body must then
    hash to `oid` under that kind and size."""
    head, newline, rest = answer.partition(b"\n")
    if not newline:
        raise ObjectReadError("git-failed", oid)
    try:
        fields = head.decode("ascii").split(" ")
    except UnicodeDecodeError:
        raise ObjectReadError("git-failed", oid) from None
    if fields == [oid, "missing"]:
        raise ObjectReadError("not-found", oid)
    if len(fields) != 3 or not fields[2].isdigit() or not fields[2].isascii():
        raise ObjectReadError("git-failed", oid)
    echoed, found, size_text = fields
    if echoed != oid:
        raise ObjectReadError("mismatch", oid)
    if found not in OBJECT_KINDS:
        raise ObjectReadError("git-failed", oid)
    if found != kind:
        raise ObjectReadError("wrong-type", oid)
    size = int(size_text)
    if size > max_bytes:
        raise ObjectReadError("too-large", oid)
    if len(rest) != size + 1 or not rest.endswith(b"\n"):
        raise ObjectReadError("mismatch", oid)
    body = rest[:-1]
    digest = hashlib.new("sha1" if len(oid) == 40 else "sha256")
    digest.update(f"{kind} {size}\0".encode("ascii"))
    digest.update(body)
    if digest.hexdigest() != oid:
        raise ObjectReadError("mismatch", oid)
    return body


def read_object(checkout: Checkout, oid: str, *, max_bytes: int,
                kind: str = "blob", timeout: float = LOCAL_TIMEOUT) -> bytes:
    """The exact bytes of one git object, verified, or ObjectReadError.

    One `git cat-file --batch` spawn under the sealed env (replace refs and
    grafts are off). `oid` must be a full lowercase id (40 or 64 hex): git
    quietly accepts abbreviations, so they are refused before any spawn and
    the echoed id is compared on the way back. Type and size are read from the
    header of the same process that supplied the bytes; the bytes must hash to
    `oid` as `kind size NUL body`; the gate is re-run after git finished, so a
    config that changed while it ran gives no bytes. At most `max_bytes` of
    body are ever accepted and the capture is cut `_HEADER_ROOM` bytes beyond
    that. `timeout` kills a hang.

    Raises RuntimeError outside SEALED posture, TypeError for anything but a
    sealed `Checkout`, ValueError for a malformed `oid`, `kind`, `max_bytes` or
    `timeout` (all before any spawn). Runtime outcomes raise `ObjectReadError`
    with a code from OBJECT_READ_CODES: refused, not-found, wrong-type,
    too-large, timeout, mismatch, git-failed, unavailable."""
    _need_sealed_checkout(checkout)
    _check_object_request(oid, kind, max_bytes, timeout)
    fresh = _regate(checkout)
    if isinstance(fresh, Refused):
        raise ObjectReadError("refused", oid, fresh)
    argv = _argv("cat-file", "--batch")
    capture = Capture(limit=max_bytes + _HEADER_ROOM,
                      input=f"{oid}\n".encode("ascii"))
    try:
        done = _spawn(argv, _sealed_env(fresh), fresh.root, timeout,
                      capture=capture)
    except subprocess.TimeoutExpired:
        raise ObjectReadError("timeout", oid) from None
    except _OutputLimit:
        raise ObjectReadError("too-large", oid) from None
    except _SPAWN_FAILURES:
        raise ObjectReadError("unavailable", oid) from None
    if done.returncode != 0:
        raise ObjectReadError("git-failed", oid)
    body = _parse_object(done.stdout, oid, kind, max_bytes)
    after = _regate(checkout)
    if isinstance(after, Refused):
        raise ObjectReadError("refused", oid, after)
    return body


def _spawn_bounded(argv, env, cwd, timeout, *, capture: Capture | None = None
                   ) -> subprocess.CompletedProcess:
    """`_spawn` with no stdin; a hang is rc 124 (the shell timeout convention)
    and an over-limit capture rc 126, never a raised exception. Output is text
    without a capture and bytes with one."""
    empty = "" if capture is None else b""

    def note(text: str):
        return text if capture is None else text.encode("utf-8")

    limit = 0 if capture is None else capture.limit

    try:
        return _spawn(argv, env, cwd, timeout, stdin=subprocess.DEVNULL,
                      capture=capture)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(
            argv, 124, stdout=empty,
            stderr=note(f"git timed out after {timeout}s"))
    except _OutputLimit:
        return subprocess.CompletedProcess(
            argv, OUTPUT_LIMIT_RC, stdout=empty,
            stderr=note(f"output exceeded {limit} bytes"))


_REF_FORBIDDEN = frozenset("~^:?*[")


def valid_ref_component(text: str) -> str | None:
    """None when `text` is safe to put in a ref name and an option-free argv,
    else the rule it breaks. The `git check-ref-format` rules that matter here,
    plus a leading '-' (never an option) and a ban on '@'. Stricter than git on
    purpose: every accepted value is accepted by git."""
    if not isinstance(text, str):
        return "not a string"
    if not text:
        return "empty"
    if text == "@":
        return "'@' alone"
    if text.startswith("-"):
        return "leading '-'"
    if text.startswith("/"):
        return "leading '/'"
    if text.endswith("/"):
        return "trailing '/'"
    if "//" in text:
        return "'//'"
    if ".." in text:
        return "'..'"
    if "@{" in text:
        return "'@{'"
    if "\\" in text:
        return "backslash"
    if any(ord(c) < 0x21 or ord(c) == 0x7f for c in text):
        return "control or space character"
    if any(c in _REF_FORBIDDEN for c in text):
        return "forbidden character (~ ^ : ? * [)"
    if text.endswith("."):
        return "ends with '.'"
    for part in text.split("/"):
        if part.startswith("."):
            return "component starting with '.'"
        if part.endswith(".lock"):
            return "component ending with '.lock'"
    return None


def fetch_local(lead: Checkout, member: Checkout, branch: str,
                member_name: str, *, timeout: float = LOCAL_TIMEOUT
                ) -> subprocess.CompletedProcess:
    """Fetch `member`'s branch into `lead` as refs/members/<member_name>/<branch>.

    Both arguments are sealed Checkouts, both re-gated like `run()`'s (an
    allowlisted config on each side, no alternates, no worktree config), and
    the two must differ. The lead is pinned through the sealed env; the cwd is
    a private empty directory, neither repository. Only the local file
    transport can run (`protocol.allow=never`, `protocol.file.allow=always`),
    no tags, no submodules, no FETCH_HEAD, no auto gc. The member side of a
    local fetch is `upload-pack` running inside the member repository with the
    member's own config, which the client cannot override from the command
    line; the member's allowlist gate is what keeps `uploadpack.*`,
    `core.alternateRefsCommand` and the like out of that process.
    `branch` and `member_name` are validated by `valid_ref_component` before
    anything runs (ValueError naming the argument and the rule). A re-gate
    refusal is rc 125, a hang rc 124; TypeError / RuntimeError as `run()`."""
    _need_sealed_checkout(lead)
    _need_sealed_checkout(member)
    if (_key(lead.root) == _key(member.root)
            or _key(lead.gitdir) == _key(member.gitdir)):
        raise ValueError("lead and member are the same repository")
    for label, text in (("branch", branch), ("member_name", member_name)):
        problem = valid_ref_component(text)
        if problem is not None:
            raise ValueError(f"{label} {text!r} is not a safe ref name: "
                             f"{problem}")
    argv = _argv(
        "fetch", "--no-tags", "--recurse-submodules=no",
        "--no-write-fetch-head", "--no-auto-gc", "--", member.root,
        f"+refs/heads/{branch}:refs/members/{member_name}/{branch}",
        options=("-c", "protocol.allow=never",
                 "-c", "protocol.file.allow=always"))
    fresh_lead = _regate(lead)
    if isinstance(fresh_lead, Refused):
        return _refused_process(argv, fresh_lead.reason)
    fresh_member = _regate(member)
    if isinstance(fresh_member, Refused):
        return _refused_process(argv, fresh_member.reason)
    cwd = _scratch_subdir("fetch-cwd")
    if cwd is None:
        return _refused_process(argv, "scratch-unavailable")
    return _spawn_bounded(argv, _sealed_env(fresh_lead), cwd, timeout)


def init(path, *, timeout: float = LOCAL_TIMEOUT) -> Checkout | Refused:
    """Create a repository in the existing directory `path` (below the
    ceiling, with no `.git` entry yet) and return `project(path)`, so the new
    repository passes the same gate as any other. Runs outside any repository
    (no GIT_DIR) with an empty template directory: no template hook, no
    template config. An existing `.git` entry is never touched; `project()`
    judges it. Raises RuntimeError outside SEALED posture."""
    if not _sealed():
        raise RuntimeError("init() needs SEALED posture: no sealed spawn "
                           "without a sealed posture")
    raw = os.fspath(path)
    if not os.path.isdir(raw):
        return _refuse(raw, "not-a-dir")
    real = os.path.realpath(raw)
    top = ceiling()
    if os.path.normcase(real) == os.path.normcase(top) or not below(real, top):
        return _refuse(raw, "outside-ceiling")
    no_entry = _lstat(os.path.join(real, ".git")) is None
    if no_entry:
        argv = _argv("init", "-q", *RUN_FAMILIES["init"].flags)
        try:
            done = _spawn(argv, _listing_env(), real, timeout,
                          stdin=subprocess.DEVNULL)
        except _SPAWN_FAILURES:
            return _refuse(raw, "init-failed")
        if done.returncode != 0:
            return _refuse(raw, "init-failed")
    return project(raw)


# ---- gh -------------------------------------------------------------------

# Environment a sealed gh may inherit, from `gh help environment` (gh 2.92):
# its credentials and where it keeps them, and nothing that names a repository
# (GH_REPO), an editor, a pager or a browser.
_GH_PASS = ("PATH", "LANG", "LC_ALL", "TMPDIR", "HOME", "XDG_CONFIG_HOME",
            "APPDATA", "GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN",
            "GITHUB_ENTERPRISE_TOKEN", "GH_HOST", "GH_CONFIG_DIR", "GH_PATH",
            "NO_COLOR")


def gh_path() -> str | None:
    return shutil.which("gh")


def git_available() -> bool:
    return shutil.which("git") is not None


def _gh_cwd() -> str:
    """An empty daimon-owned directory: gh never sees a project as its cwd."""
    root = _scratch_root()
    if root is None:
        return tempfile.gettempdir()
    path = os.path.join(root, "gh-cwd")
    try:
        os.makedirs(path, mode=0o700, exist_ok=True)
    except OSError:
        return tempfile.gettempdir()
    return path


def gh_popen(argv, cwd):
    """Start a `gh` probe (argv[0] is the resolved gh) and return the Popen;
    the caller reaps it. AMBIENT: in `cwd` with the process environment, so gh
    finds the repository from `cwd`'s remotes. SEALED: in a private empty
    directory with an allowlisted environment; the argv must name its
    repository (`--repo owner/name`)."""
    if _sealed():
        env = {k: os.environ[k] for k in _GH_PASS if k in os.environ}
        env.update({"GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1",
                    "GIT_TERMINAL_PROMPT": "0"})
        return _spawn_async(list(argv), env, _gh_cwd(), subprocess.DEVNULL)
    return _spawn_async(list(argv), _project_env(), str(cwd), subprocess.DEVNULL)
