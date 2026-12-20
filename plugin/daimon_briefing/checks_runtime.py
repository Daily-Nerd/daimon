"""The #943 check runtime — stdlib only, loadable by a standalone hook.

A host's pre-action hook runs in whatever interpreter the host launched, with
no venv and no `daimon_briefing` on `sys.path`. So the part of the check
machinery that runs INSIDE a hook lives here, and this file ships
byte-identical into `_hooks/` and `hook/` the way `redact.py` does.

Two rules follow from that, both scars:

  * stdlib ONLY (scar 0049). `from . import config` looks completely ordinary
    from inside the package, passes every local test, and breaks every host
    hook. The path accessors below are therefore hand-copied mirrors of
    `config.checks_dir` / `config.log_dir`, and a probe table in
    `test_checks_runtime.py` asserts behavioral equality against the config
    functions rather than against literals.
  * the canonical file is THIS one and the copies are derivatives (scar 0049
    again, which reverses scar 0044's direction for the adapter scripts).
    Edit here, then run `scripts/sync_hooks.py`.

Nothing here raises. The hook that calls it fires before every shell action
on the host, so an exception is an action that proceeds with no record of
why. Every function returns a value that says what happened, including when
what happened is that daimon could not tell.
"""

import contextlib
import errno
import hashlib
import importlib.util
import json
import os
import re
import shlex
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from types import ModuleType
from typing import NamedTuple, Optional

MANIFEST_NAME = "manifest.json"
FIRING_LOG_NAME = "checks.jsonl"

# #955. The crash log's own numbers (_daimon_hook_lib.CRASH_LOG_MAX_BYTES and
# CRASH_LOG_KEEP_BYTES, #605): cap at 256 KiB, keep the last 64 KiB. Every
# shell action on a hooked host appends a row here, so the file is the one
# daimon writes most and nothing was bounding it. No env knob: a log the
# reading surfaces describe by its window is not a thing to make per host.
FIRING_LOG_MAX_BYTES = 262144
FIRING_LOG_KEEP_BYTES = 65536

# Spec 2.3. `unresolved` is one outcome with many causes, and the set is
# closed: a cause outside it means a code path invented a state no surface
# knows how to render.
CAUSES = frozenset({
    "file-missing", "file-unreadable", "file-oversize", "file-binary",
    "stdin-pipe", "arg-form-unparsed", "check-timeout", "check-crashed",
    "body-hash-mismatch", "runtime-missing", "shell-expansion",
})

# A file argument daimon will read into the subject. Above this it reports
# file-oversize rather than paying to read it: the point of the cap is that
# the hook's budget is spent before the host's, not that large files are
# suspicious.
MAX_SUBJECT_FILE_BYTES = 1024 * 1024

# Scar 0022 applied to the SUBJECT rather than the pattern. `check.match` is
# caller-supplied and capped at 200 bytes, which bounds its length and says
# nothing about its backtracking. Bounding the string it runs against is what
# keeps a pathological pair from outliving the host's hook timeout, and that
# timeout is fail-open: a hook that reaches it does not block, the tool
# proceeds. This is the one known bound and it is documented as such.
MATCH_INPUT_BYTES = 4096

# The same bound at the resolver's door, which is the second way in. The
# prefilter above reads a slice; the resolver has to TOKENIZE what it was
# given, and shlex is superlinear in the length of a single argument.
# Measured, with heredocs already stripped: 0.14s at 64 KiB, 5.3s at 512 KiB,
# 21s at 1 MiB. The host hook timeout is 10s and it is fail-open, so a
# resolver that outlives it lets the action through with no record at all.
#
# It counts the command AFTER heredoc bodies are removed, because those cost
# nothing to skip: the expensive input is one long inline argument, a base64
# blob or an expanded --body. A command above this is unresolved, never
# allowed, because a command daimon declined to parse is one it can prove
# nothing about.
MAX_COMMAND_BYTES = 64 * 1024


class Manifest(NamedTuple):
    """What `load_manifest` found. `reason` is empty when the manifest was
    read; otherwise it names the state for the firing log, because "no
    manifest" and "a manifest daimon can no longer parse" are different
    facts and folding them would report an unwritten install as a broken
    one."""
    entries: list
    reason: str


class Subject(NamedTuple):
    """A materialized subject: the command string plus every file argument
    daimon could read. `path` is a temp file the CALLER must hand back to
    `discard` once the check has run."""
    path: str
    files: tuple
    command: str = ""


class Outcome(NamedTuple):
    """What one check run produced. `outcome` is one of the three spec 2.3
    values and never folds: unresolved is not clean and is not a violation.
    `exit_code` is -1 when no process ran."""
    outcome: str
    cause: str
    reason: str
    exit_code: int
    duration_ms: int


class Unresolved(NamedTuple):
    """Daimon could not prove the subject clean. Never rendered as clean and
    never counted as a violation. `reason` is for a human and may name a
    path; the firing log carries the cause and never the reason."""
    cause: str
    reason: str


# ---- config mirrors (scar 0043: copy the QUIRKS, not the intent) ----------


def _load_daimon_home():
    """The shared `daimon_home` resolver (#1495), loaded from beside this file
    by location: this module runs standalone in a hook and cannot import the
    package, and the package copy sits next to it too, so one loader serves
    both. None when the install lacks it (a stale install)."""
    path = Path(__file__).resolve().parent / "daimon_home.py"
    try:
        spec = importlib.util.spec_from_file_location(
            "_daimon_checks_home", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:  # noqa: BLE001 - a missing or broken sibling must not crash a hook
        return None


_HOME = _load_daimon_home()


def _home_sub(name: str) -> Path:
    """`<daimon home>/<name>`. Raises ValueError when the home cannot be
    resolved (a relative DAIMON_HOME, or no resolver beside this file); the
    callers below turn that into the value that says daimon could not tell,
    never into a path under some other home."""
    if _HOME is None:
        raise ValueError("daimon_home.py is missing from this install")
    return _HOME.sub(name)


def _env_file_path() -> Path:
    """Mirror of daimon_briefing.config._env_file_path."""
    raw = os.environ.get("DAIMON_ENV_FILE")
    return Path(raw).expanduser() if raw else _home_sub("env")


def _env_file_values() -> dict:
    """Mirror of daimon_briefing.config._file_values — KEY=VALUE lines, with
    the `export ` prefix, surrounding quotes, blank lines and `#` comments
    tolerated. Copied rather than imported because hooks run standalone;
    config.py is the CANONICAL form and this copy must follow it line-form
    for line-form."""
    try:
        text = _env_file_path().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError, ValueError):
        return {}
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            values[key] = val
    return values


def _config_get(name: str) -> str:
    """Mirror of daimon_briefing.config._get: process env WINS, env file is
    the fallback. Present-but-empty in the process env is a value and
    shadows the file, exactly as on the package side."""
    val = os.environ.get(name)
    if val is not None:
        return val
    return _env_file_values().get(name) or ""


def checks_dir() -> Path:
    """Where the manifest and the materialized bodies live, resolved the way
    the WRITER resolves it.

    `checks_sync.sync` writes through config.checks_dir(); this reads. A path
    resolved any other way here has the hook reading an empty directory
    while the CLI reports N checks armed, and neither side can see the
    split — the same writer/reader gap scar 0043 records one directory over.
    So this reproduces config.checks_dir() exactly, including the parts that
    look like bugs: no strip (so "   " is a relative directory named three
    spaces, and the reader must agree), and the env-file fallback, which is
    the channel a GUI-launched host actually uses."""
    raw = _config_get("DAIMON_CHECKS_DIR")
    if raw:
        return Path(raw).expanduser()
    return _home_sub("checks")


def log_dir() -> Path:
    """Mirror of config.log_dir(), same reasoning as checks_dir(): the
    firing log sits under it and `daimon forget` purges through the config
    accessor."""
    raw = _config_get("DAIMON_LOG_DIR")
    if raw:
        return Path(raw).expanduser()
    return _home_sub("logs")


def check_timeout() -> float:
    """Mirror of config.check_timeout(): the runner's own budget in seconds.

    The hook is the caller that most needs it. A budget configured for the
    CLI and ignored by the hook means the operator who lowered it to fit a
    slow machine still loses the action to the HOST's timeout, which is
    fail-open, and nothing anywhere says why.

    Quirk-faithful per scar 0043, including the parts that read like bugs: a
    present-but-unparseable value falls back to the default instead of
    raising, and the floor keeps the smallest configured budget an actual
    budget rather than an unconditional timeout. DEFAULT_TIMEOUT below is
    this same number for the path where no configuration is consulted at
    all."""
    try:
        return max(0.5, float(_config_get("DAIMON_CHECK_TIMEOUT") or "5"))
    except ValueError:
        return 5.0


# ---- manifest -------------------------------------------------------------


def load_manifest(path=None) -> Manifest:
    """Read the armed-check manifest. Never raises, never partially fails.

    An absent manifest is the ordinary state of an install that has armed
    nothing, so it reads as empty with `no-manifest` rather than as an
    error. A manifest that exists and cannot be parsed is a different fact
    and gets its own reason: both allow the action, and only one of them
    means daimon wrote something it can no longer read."""
    try:
        target = Path(path) if path is not None else checks_dir() / MANIFEST_NAME
        raw = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Manifest([], "no-manifest")
    except (OSError, UnicodeDecodeError, ValueError):
        # ValueError: the daimon home could not be resolved (#1495), so there
        # is no directory to have a manifest in.
        return Manifest([], "manifest-unreadable")
    try:
        data = json.loads(raw)
    except ValueError:
        return Manifest([], "manifest-unreadable")
    if not isinstance(data, list):
        return Manifest([], "manifest-unreadable")
    # A row that is not an object is dropped rather than fatal: one bad row
    # must not disarm every other project's checks.
    return Manifest([row for row in data if isinstance(row, dict)], "")


def armed_for(cwd, manifest) -> list:
    """The manifest entries armed for this working directory.

    `project_dir` on an entry is already the resolved physical root (the
    writer runs it through config.resolve_project_dir, which walks to the
    git toplevel). Here the cwd is realpath'd to meet it, so a project
    reached through a symlink still arms, and the prefix test carries an
    explicit separator so /srv/appliance is not governed by a ruling made
    for /srv/app."""
    entries = getattr(manifest, "entries", manifest)
    if not isinstance(entries, list) or not isinstance(cwd, str) or not cwd:
        return []
    try:
        here = os.path.realpath(cwd)
    except (OSError, ValueError):
        return []
    out = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        root = entry.get("project_dir")
        if not isinstance(root, str) or not root:
            continue
        # normcase on both sides, like every root comparison: on a
        # case-insensitive volume the same folder in another case is armed.
        nroot, nhere = os.path.normcase(root), os.path.normcase(here)
        bounded = nroot if nroot.endswith(os.sep) else nroot + os.sep
        if nhere == nroot or nhere.startswith(bounded):
            out.append(entry)
    return out


def matches(entry, command) -> bool:
    """The cheap prefilter: does this entry's regex hit the command string?

    Unanchored and case-sensitive, per the spec, and read over at most
    MATCH_INPUT_BYTES bytes of the command. An unusable pattern matches
    nothing instead of raising: a hand-edited manifest can carry a regex the
    writer would have refused, and that must not become a traceback on every
    shell action."""
    if not isinstance(entry, dict) or not isinstance(command, str):
        return False
    pattern = entry.get("match")
    if not isinstance(pattern, str) or not pattern:
        return False
    subject = command.encode("utf-8", "replace")[:MATCH_INPUT_BYTES].decode(
        "utf-8", "ignore")
    try:
        return re.search(pattern, subject) is not None
    except (re.error, RecursionError):
        return False


# ---- resolver (spec 3.2) --------------------------------------------------

SUBJECT_SEPARATOR = "--- daimon:subject ---"

# Flags whose value is a path to read. `-F` is gh's short form of
# --body-file on `pr create` / `issue create` AND its field flag on `api`,
# so it appears in both tables and the value's shape decides.
_PATH_FLAGS = ("--body-file", "--notes-file", "-F")
_FIELD_FLAGS = ("-F", "--field")


class _Program:
    """What daimon knows about one program's file arguments.

    A flag has a meaning only inside the program that defines it: `-F` is a
    body file for gh, a message file for git, a field separator for awk, a
    "fixed strings" switch for grep and rg, a config file for ssh. So the
    table is keyed by program and a segment whose program is not in it reads
    nothing (#1358)."""

    def __init__(self, path_flags, field_flags=(), strict_forms=False):
        # strict_forms: a bare `@file` word or a lone `-` after a flag is read
        # as a file argument in a form daimon does not parse. True only for a
        # program whose arguments really use that convention: gh, and the
        # HTTP clients (`curl -d @file`) that post a body from a file.
        self.strict_forms = strict_forms
        self.path_flags = tuple(path_flags)
        self.field_flags = tuple(field_flags)
        self.known = frozenset(self.path_flags) | frozenset(self.field_flags)


_GH = _Program(_PATH_FLAGS, _FIELD_FLAGS, strict_forms=True)
_HTTP_CLIENT = _Program((), (), strict_forms=True)
_HTTP_CLIENTS = frozenset({"curl", "http", "https", "xh"})
# `git commit -F <file>` and `git tag -F <file>` read the message from a file.
_GIT_MESSAGE = _Program(("-F",))
_GIT_MESSAGE_SUBCOMMANDS = frozenset({"commit", "tag"})

# git global options that take their value as the next token.
_GIT_VALUE_OPTIONS = frozenset({"-C", "-c", "--git-dir", "--work-tree",
                                "--namespace", "--exec-path"})


def _program_of(tokens):
    """(program table or None, index of the first argument, display name).

    The program is the FIRST word whose basename names a program daimon
    models (`/usr/bin/gh` is gh; git counts only when, after its global
    options, it is followed by commit or tag). Every word before it is a
    wrapper (`timeout 5`, `sudo -u x`, `env -i`, `A=1`, `xargs`) and is not
    interpreted, so no list of wrappers has to be kept and none can hide the
    program. A segment with no such word reads nothing.

    Accepted cost: a modelled name used as a plain argument (`echo gh
    --body-file x`) is read as that program and can fail closed. That is the
    safe direction and matches #1282."""
    for position, token in enumerate(tokens):
        name = os.path.basename(token)
        index = position + 1
        if name == "gh":
            return _GH, index, name
        if name in _HTTP_CLIENTS:
            return _HTTP_CLIENT, index, name
        if name == "git":
            while index < len(tokens) and tokens[index].startswith("-"):
                index += 2 if tokens[index] in _GIT_VALUE_OPTIONS else 1
            if (index < len(tokens)
                    and tokens[index] in _GIT_MESSAGE_SUBCOMMANDS):
                return _GIT_MESSAGE, index + 1, f"git {tokens[index]}"
    return None, len(tokens), ""


# A heredoc puts the body INSIDE the command string, so `--body-file -` is
# resolvable after all. The terminator may be quoted (no expansion), and
# `<<-` allows a tab-indented terminator line.
#
# The lazy body is a scan for the terminator, not an ambiguous alternation,
# so scar 0022's backtracking shape does not apply. The bound that does apply
# is upstream: this runs only on a command the prefilter already matched.
_HEREDOC_RE = re.compile(
    r"<<-?[ \t]*(['\"]?)(\w+)\1[^\n]*\n(.*?)\n[ \t]*\2(?=\s|$)", re.DOTALL)

# A heredoc is replaced by a marker token rather than by whitespace, so the
# token stream still says WHERE the redirect stood. NUL is in it because a
# command string carrying one cannot be executed anyway, which makes a
# collision with real text impossible rather than unlikely.
_HEREDOC_MARK = "\x00daimon-heredoc-"

# Tokens that end one simple command and begin the next. `&` is here for the
# same reason the others are: what follows it is a different command, and a
# heredoc on one side of it does not feed an argument on the other.
_SEGMENT_BREAKS = frozenset({"&&", "||", ";", "|", "&"})


def _heredoc_index(token):
    """The heredoc a marker token stands for, or None for a real argument."""
    if token.startswith(_HEREDOC_MARK) and token.endswith("\x00"):
        try:
            return int(token[len(_HEREDOC_MARK):-1])
        except ValueError:
            return None
    return None


def _segments(tokens):
    """The command split into simple commands: (tokens, heredoc indexes, fed
    by a pipe).

    A heredoc redirect belongs to the command it is attached to, and nothing
    else in the string can claim it. Without this split, `cat <<EOF ... EOF`
    followed by a governed command hands the governed command text it never
    reads — and if that text is clean, the record says the real body was
    proven safe."""
    out = []
    current: list = []
    marks: list = []
    piped = False
    for token in tokens:
        if token in _SEGMENT_BREAKS:
            out.append((current, marks, piped))
            current, marks, piped = [], [], token == "|"
            continue
        index = _heredoc_index(token)
        if index is None:
            current.append(token)
        else:
            marks.append(index)
    out.append((current, marks, piped))
    return out


def _split_attached(token, known):
    """`--body-file=x` -> ("--body-file", "x", True); anything else is left
    for the two-token form.

    The single-dash case comes FIRST and does not need an `=`. pflag, the
    flag library gh uses, accepts a shorthand value attached to its flag, so
    `-Fbody.md` is the same command as `-F body.md` and `-Fkey=@p` the same
    as `-F key=@p`. Splitting here rather than at the use sites means the
    field and the dash rules below apply to both spellings unchanged: an
    attached form daimon did not split fell through every branch and left
    the subject holding only the command string, which reports CLEAN for a
    file that was never opened."""
    if (token.startswith("-") and not token.startswith("--")
            and len(token) > 2 and token[:2] in known):
        value = token[2:]
        # pflag treats a leading `=` after a shorthand as the separator, so
        # `-F=body.md` names the file body.md and not a field with an empty
        # name. Following it keeps the two spellings one command.
        return token[:2], value[1:] if value.startswith("=") else value, True
    if token.startswith("-") and "=" in token:
        head, _, tail = token.partition("=")
        if head in known:
            return head, tail, True
    return token, "", False


def _walk(tokens, known):
    """(flag, value, previous token) for each step of the command.

    `flag` is None for a token that names no flag of this program, and `value` is None
    when a known flag ran off the end with nothing after it. One generator,
    two readers: the dash-consumer count below and the resolver itself, so
    the two can never disagree about what a token means."""
    index = 0
    while index < len(tokens):
        previous = tokens[index - 1] if index else ""
        flag, value, attached = _split_attached(tokens[index], known)
        if flag not in known:
            index += 1
            yield None, tokens[index - 1], previous
            continue
        if not attached:
            index += 1
            if index >= len(tokens):
                yield flag, None, previous
                return
            value = tokens[index]
        index += 1
        yield flag, value, previous


# A token the shell rewrites before the program sees it: parameter expansion
# and command substitution (`$`), backticks, a leading tilde (`~/x` and
# `~user/x`), and glob metacharacters. daimon reads the command string BEFORE
# the shell runs, and shlex has already dropped the quotes, so it cannot tell
# `"~/x"` (a literal directory named `~`) from `~/x`. One rule, no
# expanduser: converting a tilde would be right only when it was unquoted.
_EXPANSION_CHARS = frozenset("$`*?[")


def _needs_shell_expansion(raw) -> bool:
    return raw.startswith("~") or any(c in _EXPANSION_CHARS for c in raw)


def _read_file(raw, base, flag="the path argument"):
    """The file's text, or the Unresolved cause that stopped it. Relative
    paths resolve against the action's working directory, because that is
    what the shell would have done.

    This is the one place a command token becomes a filesystem path, so it is
    also where a token that is not yet a path is told apart from a file that
    is not there (#1282)."""
    if _needs_shell_expansion(raw):
        return Unresolved(
            "shell-expansion",
            f"{flag} takes a shell expression ({raw}); daimon reads commands "
            "before the shell expands them, so pass a literal path")
    path = raw if os.path.isabs(raw) else os.path.join(base, raw)
    # One answer about one file. A stat that decides the cap and an open that
    # happens afterwards are two answers, and they disagree whenever the file
    # changes in between; reading one byte past the cap and judging THAT
    # cannot disagree with itself, and it never holds more than the cap.
    try:
        with open(path, "rb") as handle:
            data = handle.read(MAX_SUBJECT_FILE_BYTES + 1)
    except FileNotFoundError:
        return Unresolved("file-missing",
                          f"{flag} names {raw}, which does not exist")
    except OSError as exc:
        return Unresolved("file-unreadable",
                          f"{flag} names {raw}: {exc.strerror or exc}")
    except ValueError as exc:
        # A NUL in the path: `open` rejects it before the OS ever sees it, and
        # it raises ValueError rather than OSError, so it walks straight past
        # the clause above. The command string comes from a host payload and
        # can carry one.
        return Unresolved("file-unreadable", f"{flag} names {raw}: {exc}")
    if len(data) > MAX_SUBJECT_FILE_BYTES:
        return Unresolved(
            "file-oversize",
            f"{raw} is over the {MAX_SUBJECT_FILE_BYTES} byte cap")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return Unresolved("file-binary", f"{raw} is not UTF-8 text")


def _subject_text(command, reads) -> str:
    parts = [command, "\n", SUBJECT_SEPARATOR, "\n"]
    for flag, source, text in reads:
        parts.append(f"--- daimon:file {flag} {source} ---\n")
        parts.append(text)
        if text and not text.endswith("\n"):
            parts.append("\n")
    return "".join(parts)


def _resolve_segment(tokens, marks, piped, heredocs, base, reads):
    """Read one simple command's file arguments into `reads`.

    Returns None when the segment is fine, or the Unresolved that stopped it.
    A heredoc binds only from `marks`, which holds the redirects that stood
    inside THIS command, so text belonging to a neighbour can never be
    presented as what the governed command reads."""
    # A marker token is minted by `_take` and nothing else, but the command
    # string arrives from a host payload and can spell one out. An index no
    # heredoc answers to is simply not a heredoc; without this the bind below
    # reads past the end of the list and the resolver raises, which is the
    # one thing this module promises never to do.
    marks = [index for index in marks if 0 <= index < len(heredocs)]
    # A flag or an `@file` word means something only to the program that
    # defines it. Any other program's arguments are not ours to interpret.
    program, first_arg, name = _program_of(tokens)
    if program is None:
        return None
    tokens = tokens[first_arg:]
    # Counted per segment: binding is only safe with exactly one candidate on
    # each side, and the sides are this command's, not the whole string's.
    consumers = sum(1 for flag, value, _ in _walk(tokens, program.known)
                    if flag is not None and value == "-")
    for flag, value, previous in _walk(tokens, program.known):
        if flag is None:
            # Row 6: a form outside the table is never assumed harmless.
            token = value
            if not program.strict_forms:
                continue
            if token == "-" and previous.startswith("-"):
                return Unresolved(
                    "arg-form-unparsed",
                    f"{name} {previous} reads standard input in a form daimon does "
                    "not parse")
            if token.startswith("@") and len(token) > 1:
                return Unresolved(
                    "arg-form-unparsed",
                    f"{name} {token} names a file in a form daimon does not "
                    "parse")
            continue
        if value is None:
            return Unresolved("arg-form-unparsed",
                              f"{name} {flag} was given no value")
        label = f"{name} {flag}"

        if value == "-":
            if len(marks) == 1 and consumers == 1:
                reads.append((flag, "<heredoc>", heredocs[marks[0]]))
                continue
            if not marks:
                if piped:
                    return Unresolved(
                        "stdin-pipe",
                        f"{name} {flag} reads standard input and a pipe fills it, so "
                        "the bytes come from a process daimon cannot see")
                # A heredoc elsewhere in the string belongs to the command it
                # is attached to, never to this one. Borrowing it would build
                # the subject from text this command never reads, and if THAT
                # text is clean the record says the real body was proven safe.
                return Unresolved(
                    "arg-form-unparsed",
                    f"{name} {flag} reads standard input and this command carries no "
                    "heredoc of its own, so daimon cannot see what fills it")
            # Inside one command the counts still have to be one and one:
            # which heredoc feeds which argument is not something the token
            # stream answers, and a guess is the same defect one scope down.
            return Unresolved(
                "arg-form-unparsed",
                f"this command carries {len(marks)} heredoc(s) and "
                f"{consumers} argument(s) reading standard input; daimon "
                "binds one to one or not at all")
        raw = value
        if flag in program.field_flags and "=" in value:
            _, _, rhs = value.partition("=")
            if not rhs.startswith("@"):
                # A literal field value names no file. Reporting unresolved
                # here would make every `gh api -F name=x` unprovable for
                # nothing.
                continue
            raw = rhs[1:]
        elif flag in program.field_flags and value.startswith("@"):
            raw = value[1:]
        elif flag not in program.path_flags:
            continue
        if not raw:
            return Unresolved("arg-form-unparsed",
                              f"{label} was given an empty path")
        text = _read_file(raw, base, label)
        if isinstance(text, Unresolved):
            return text
        reads.append((flag, raw, text))
    return None


def resolve(command, cwd):
    """The action's subject, or the cause daimon could not build one.

    Subject = the command string, a separator, then every resolved file's
    bytes under a header naming the flag it came from. Written to a 0o600
    file in the SYSTEM temp dir: a file under ~/.daimon would have to be
    declared in the surface registry and carry a deletion story, and this
    one lives for the length of one exec.

    Fail-closed and first-failure-wins. One argument daimon cannot read
    means it cannot prove the subject clean, whatever the others say."""
    if not isinstance(command, str):
        return Unresolved("arg-form-unparsed", "the command is not a string")
    base = cwd if isinstance(cwd, str) and cwd else os.getcwd()

    heredocs: list = []

    def _take(match):
        heredocs.append(match.group(3))
        return f" {_HEREDOC_MARK}{len(heredocs) - 1}\x00 "

    text = _HEREDOC_RE.sub(_take, command)
    # Bounded BEFORE the lexer, which is the expensive part. Above the cap
    # daimon declines rather than spending the host's whole hook budget on
    # tokenizing one enormous argument and then being overtaken by a timeout
    # that lets the action through.
    if len(text.encode("utf-8", "replace")) > MAX_COMMAND_BYTES:
        return Unresolved(
            "arg-form-unparsed",
            f"the command is too long to resolve within the check budget "
            f"(over {MAX_COMMAND_BYTES} bytes with heredocs removed)")
    # Every heredoc BODY is gone by now, so a remaining newline separates two
    # commands exactly as a semicolon does. Spelling it as one lets a single
    # lexer pass find every boundary; the lexer folds a bare newline into
    # whitespace and would otherwise run two commands together. A newline
    # inside a quoted argument is rewritten too, which changes that argument's
    # text and nothing daimon reads from it.
    text = text.replace("\r\n", "\n").replace("\n", " ; ")
    try:
        # punctuation_chars makes the shell operators their own tokens while
        # keeping quotes intact, which is what the segment split needs.
        lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""  # shlex.split's setting: `#` is not a comment
        tokens = list(lexer)
    except ValueError as exc:
        return Unresolved("arg-form-unparsed",
                          f"the command could not be tokenized: {exc}")

    reads: list = []
    for seg_tokens, marks, piped in _segments(tokens):
        outcome = _resolve_segment(seg_tokens, marks, piped, heredocs, base,
                                   reads)
        if outcome is not None:
            return outcome

    # mkstemp inside the try, not before it: a temp dir that is full or
    # read-only fails HERE, and a raise from this function is an action that
    # proceeds with no record of why.
    path = ""
    try:
        handle_fd, path = tempfile.mkstemp(prefix="daimon-check-",
                                           suffix=".subject")
        with os.fdopen(handle_fd, "w", encoding="utf-8") as handle:
            handle.write(_subject_text(command, reads))
        # mkstemp is already umask-independent; stated again so the mode is
        # a property of this file rather than of the stdlib's default.
        os.chmod(path, 0o600)
    except OSError as exc:
        try:
            if path:
                os.unlink(path)
        except OSError:
            pass
        # Not a cause the spec's table anticipated: the subject could not be
        # built because daimon's own temp dir failed. It is unresolved either
        # way, and `check-crashed` is the cause that says the machinery, not
        # the argument, is what went wrong.
        return Unresolved("check-crashed",
                          f"the subject file could not be written: {exc}")
    return Subject(path, tuple((flag, source) for flag, source, _ in reads),
                   command)


def discard(subject) -> None:
    """Remove a materialized subject. Never raises: it runs in a `finally`
    on a path that already has an outcome to report."""
    path = getattr(subject, "path", None)
    if not isinstance(path, str) or not path:
        return
    try:
        os.unlink(path)
    except OSError:
        pass


# ---- runner (spec 3.3) ----------------------------------------------------

DEFAULT_TIMEOUT = 5.0

# What a check body inherits, plus every LC_* and the three DAIMON_CHECK_*
# variables the runner sets. A ratified body is human-armed and runs as the
# user, so this is not a sandbox and does not pretend to be one. It is a blast
# radius: the body's job is to read one subject file, and handing it every
# token in the host session widens what a mistake in someone else's script can
# reach, for nothing. PATH and HOME stay because a body that cannot find its
# own tools reports check-crashed and looks like a defect in the check.
_ENV_KEEP = frozenset({"PATH", "HOME", "LANG", "TMPDIR"})


def body_name(entry) -> str:
    """The materialized body's file name: the ruling id and the head of the
    hash it was ratified with. Two names for one ruling means the pin moved,
    and the stale one is swept at the next sync."""
    return f"{entry.get('ruling_id', '')}-{str(entry.get('sha256', ''))[:12]}.sh"


def body_path(entry, base=None) -> Path:
    return (Path(base) if base is not None else checks_dir()) / body_name(entry)


# The process-tree choice, made ONCE and here. POSIX: the check is its own
# session, so one killpg ends everything it started. Windows has neither
# start_new_session nor killpg, so the tree is a Job Object: every process the
# body starts joins the job its parent is in, including a grandchild whose
# parent already exited, which a parent-pid walk (taskkill /T) cannot reach.
_WINDOWS = os.name == "nt"


def _spawn_kwargs() -> dict:
    return {} if _WINDOWS else {"start_new_session": True}


def _kernel32():
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    return k32


def _job_adopt(proc):
    """Windows: put the just-started check into a new Job Object and return
    its handle, or None when that failed (the kill then falls back to
    taskkill and says so). Residual risk, stated rather than hidden: the child
    is assigned after Popen returns, so a process the body forks in the
    microseconds before AssignProcessToJobObject escapes the job. sh has to
    load and parse the body first, so this is not reachable in practice; a
    CREATE_SUSPENDED start closes it but needs the undocumented
    NtResumeProcess, and a resume that fails would hang every check."""
    if not _WINDOWS:
        return None
    try:
        k32 = _kernel32()
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return None
        # PROCESS_SET_QUOTA | PROCESS_TERMINATE: all the assignment needs.
        handle = k32.OpenProcess(0x0100 | 0x0001, False, proc.pid)
        ok = bool(handle) and bool(k32.AssignProcessToJobObject(job, handle))
        if handle:
            k32.CloseHandle(handle)
        if not ok:
            k32.CloseHandle(job)
            return None
        return job
    except (OSError, AttributeError):
        return None


def _job_release(job) -> None:
    if job:
        _kernel32().CloseHandle(job)


def _kill_group(proc, job=None) -> str:
    """End the check AND everything it started; return "" or why part of that
    failed. Killing only the direct child leaves a grandchild holding the
    pipe, and the read that follows blocks past the host's hook timeout, which
    is fail-open: the action proceeds and nothing says why. The caller puts a
    non-empty return in the outcome reason, so a failed tree kill is visible."""
    if _WINDOWS:
        return _kill_tree_windows(proc, job)
    try:
        # start_new_session made the check its own group leader, so the group
        # id IS the pid. Not getpgid(pid): that fails once the leader has been
        # reaped, while a backgrounded grandchild keeps the group alive.
        os.killpg(proc.pid, signal.SIGKILL)
        return ""
    except OSError as exc:
        try:
            proc.kill()
        except OSError:
            pass
        if isinstance(exc, ProcessLookupError):
            return ""  # the group is already gone: nothing left to report
        return f"its process group could not be killed ({exc})"


def _kill_tree_windows(proc, job) -> str:
    if job:
        import ctypes
        if _kernel32().TerminateJobObject(job, 1):
            return ""
        # getattr: ctypes only defines get_last_error on Windows.
        code = getattr(ctypes, "get_last_error")()
        problem = f"TerminateJobObject failed (error {code})"
    else:
        problem = "the check could not be placed in a job object"
    # Fallback: walk the parent-pid tree. Misses a grandchild whose parent
    # already exited, which is why the job is the primary path.
    try:
        done = subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
            capture_output=True, timeout=10, check=False)
        if done.returncode == 0:
            return f"{problem}; ended by taskkill"
        problem += f"; taskkill exited {done.returncode}"
    except (OSError, subprocess.SubprocessError) as exc:
        problem += f"; taskkill failed ({type(exc).__name__})"
    try:
        proc.kill()
    except OSError:
        pass
    return problem


def _first_line(text) -> str:
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def run(entry_or_body, subject, *, cwd=None, timeout=None) -> Outcome:
    """Run one check against one subject and say what happened.

    `entry_or_body` is a manifest entry (whose `sha256` is re-checked against
    the file on disk before exec) or a plain path to a body the caller just
    materialized. Never raises: every path returns an Outcome, because the
    hook that calls this fires before every shell action and an exception is
    an action that proceeds with no record of why."""
    started = time.monotonic()
    try:
        return _run(entry_or_body, subject, cwd, timeout, started)
    except Exception as exc:  # noqa: BLE001 — an outcome is mandatory
        return Outcome("unresolved", "check-crashed",
                       f"the check runner failed: {type(exc).__name__}: {exc}",
                       -1, int((time.monotonic() - started) * 1000))


def _run(entry_or_body, subject, cwd, timeout, started) -> Outcome:
    def out(outcome, cause, reason, exit_code=-1):
        return Outcome(outcome, cause, reason, exit_code,
                       int((time.monotonic() - started) * 1000))

    ruling_id = ""
    pinned = ""
    if isinstance(entry_or_body, dict):
        ruling_id = str(entry_or_body.get("ruling_id") or "")
        pinned = str(entry_or_body.get("sha256") or "")
        override = entry_or_body.get("body_path")
        path = Path(override) if override else body_path(entry_or_body)
    else:
        path = Path(entry_or_body)

    try:
        body = path.read_bytes()
    except OSError as exc:
        return out("unresolved", "check-crashed",
                   f"the check body could not be read: {exc.strerror or exc}")
    if pinned and hashlib.sha256(body).hexdigest() != pinned:
        # Someone edited the materialized body. Never a silent skip: an
        # unresolved outcome is visible, a skip looks like a clean run.
        return out("unresolved", "body-hash-mismatch",
                   "the check body on disk is not the one this ruling was "
                   "ratified with; run `daimon check sync`")

    env = {name: value for name, value in os.environ.items()
           if name in _ENV_KEEP or name.startswith("LC_")}
    env["DAIMON_CHECK_SUBJECT"] = str(getattr(subject, "path", "") or "")
    env["DAIMON_CHECK_COMMAND"] = str(getattr(subject, "command", "") or "")
    env["DAIMON_CHECK_RULING"] = ruling_id
    budget = (float(timeout) if isinstance(timeout, (int, float))
              and timeout > 0 else DEFAULT_TIMEOUT)

    try:
        proc = subprocess.Popen(
            ["sh", str(path)],
            cwd=str(cwd) if cwd else None,
            env=env,
            # Scar 0034: no stdin PIPE, so nothing here can close a pipe and
            # make the communicate() below raise on a flush. /dev/null is
            # also what keeps a body that reads stdin from blocking on an
            # inherited terminal until the budget expires.
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            **_spawn_kwargs(),
        )
    except FileNotFoundError:
        return out("unresolved", "runtime-missing",
                   "no POSIX sh on PATH, so no check can run on this host")
    except OSError as exc:
        return out("unresolved", "check-crashed",
                   f"the check could not be started: {exc.strerror or exc}")

    job = _job_adopt(proc)
    try:
        _, err = proc.communicate(timeout=budget)
    except subprocess.TimeoutExpired:
        failure = _kill_group(proc, job)
        try:
            proc.communicate(timeout=1)
        except Exception:  # noqa: BLE001 — the outcome is already decided
            pass
        reason = f"the check did not finish within {budget:g}s"
        if failure:
            reason += f" ({failure})"
        return out("unresolved", "check-timeout", reason)
    finally:
        _job_release(job)

    code = proc.returncode
    reason = _first_line(err)
    if code == 0:
        return out("clean", "", "", 0)
    if code == 1:
        return out("violation", "",
                   reason or "the check reported a violation and gave no "
                             "reason", 1)
    # 126 and 127 land here with sh's own first stderr line, which is how a
    # body that reaches outside itself becomes observable: the slice 1 path
    # refusal catches a bare single-token path, and a one-line `sh /host.sh`
    # passes it.
    return out("unresolved", "check-crashed",
               reason or f"the check exited {code}", code)


# ---- firing log (spec 3.4) ------------------------------------------------

# The whole row, and nothing else. Spec 3.4: no command text, no paths, no
# subject. `decision_emitted` is what the hook actually wrote to the host, so
# a reader can tell a check that RAN from a check that was honored — only
# `deny` under `enforce` closes that gap.
FIRING_KEYS = ("ts", "ruling_id", "host", "mode", "outcome", "cause",
               "decision_emitted", "duration_ms")

# Every value `cause` may hold. The manifest reasons join the runner's causes
# because "nothing was armed here" is a firing the stats surface has to be
# able to count, and it is the difference between "armed, never fired" and
# "clean".
LOG_CAUSES = CAUSES | {"no-manifest", "no-match", "manifest-unreadable",
                       "project-unnamed"}


def log_firing(row, path=None) -> bool:
    """Append one row to the firing log. Returns whether it landed.

    The row is PROJECTED onto FIRING_KEYS rather than filtered, so a caller
    that hands over the whole outcome record (reason and command included)
    cannot leak them here. `cause` is the one field where free text could
    otherwise reach a log declared to hold no plaintext, so a value outside
    the declared set is recorded as `unknown`: the state is still signalled,
    it just cannot bring a path along.

    Never raises. A hook that cannot write its log still has an action to
    allow or deny, and losing the decision over the record would be the
    wrong trade."""
    try:
        source = row if isinstance(row, dict) else {}
        cause = str(source.get("cause") or "")
        stamped = {
            "ts": str(source.get("ts") or "") or time.strftime(
                "%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "ruling_id": str(source.get("ruling_id") or ""),
            "host": str(source.get("host") or ""),
            "mode": str(source.get("mode") or ""),
            "outcome": str(source.get("outcome") or ""),
            "cause": cause if cause in LOG_CAUSES else (cause and "unknown"),
            "decision_emitted": str(source.get("decision_emitted") or ""),
            "duration_ms": int(source.get("duration_ms") or 0),
        }
        target = (Path(path) if path is not None
                  else log_dir() / FIRING_LOG_NAME)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(stamped, ensure_ascii=False) + "\n")
        # After the append, so the row this call just wrote is inside the
        # kept tail. Silent by contract: see trim_firing_log.
        trim_firing_log(target)
        return True
    except (OSError, ValueError, TypeError):
        return False


# ---- the fold, and the counter the trim keeps ------------------------------
#
# The firing log is both the live ledger and the only history, and the trim
# above destroys history by construction. Before the trim drops a head, the
# rows in it are folded into `checks-totals.json` beside the log, so a reader
# can say how often a ruling fired SINCE the counter began, not only inside
# the window the file has left.
#
# The fold itself lives HERE and the package reader (checks.py) imports it:
# the trim and the reader counting a row two ways would make the counter and
# the window disagree about the same firing.

# The three outcomes, never folded (spec 2.3). A row carrying anything else
# is still a firing, it ran, but it lands in no outcome column.
OUTCOMES = ("clean", "violation", "unresolved")

COUNTER_NAME = "checks-totals.json"
COUNTER_VERSION = 1
# Keys are `<ruling id>|<host>`. The log is global and its rows carry no
# project, so the hook cannot tell a foreign id from a real one; admission is
# by SHAPE, and what does not fit under the cap goes to one overflow bucket.
COUNTER_MAX_KEYS = 4096
COUNTER_MAX_INT = 2 ** 53
# Must accept exactly what refutations._REF_ID_RE accepts. The hook cannot
# import it (stdlib only), so tests/test_checks_counter.py pins the agreement.
RULING_ID_PATTERN = r"r-[0-9a-f]{12}"
_RULING_ID_RE = re.compile(RULING_ID_PATTERN)
_HOST_RE = re.compile(r"[a-z0-9._-]{1,32}")
_COUNTER_FIELDS = ("fired", "clean", "violation", "unresolved", "denied")


def empty_fold() -> dict:
    return {"fired": 0, "clean": 0, "violation": 0, "unresolved": 0,
            "denied": 0, "last_ts": ""}


def absorb(fold: dict, row: dict) -> None:
    fold["fired"] += 1
    outcome = str(row.get("outcome") or "")
    if outcome in OUTCOMES:
        fold[outcome] += 1
    if str(row.get("decision_emitted") or "") == "deny":
        fold["denied"] += 1
    ts = str(row.get("ts") or "")
    # Greatest stamp, never the last line. An append-only log is ordered by
    # append and nothing else, and a reader that takes the tail reports
    # whichever row happened to land last (scar 0009). The format is a fixed
    # %Y-%m-%dT%H:%M:%SZ, so a string compare IS a time compare.
    if ts > fold["last_ts"]:
        fold["last_ts"] = ts


def _fold_valid(fold) -> bool:
    if not isinstance(fold, dict) or not isinstance(fold.get("last_ts"), str):
        return False
    return all(type(fold.get(name)) is int and 0 <= fold[name] <= COUNTER_MAX_INT
               for name in _COUNTER_FIELDS)


def _counter_empty() -> dict:
    return {"v": COUNTER_VERSION, "since": "", "kept_from": "", "trims": 0,
            "keys": {}, "overflow": empty_fold()}


def _counter_valid(data) -> bool:
    if not isinstance(data, dict) or data.get("v") != COUNTER_VERSION:
        return False
    keys = data.get("keys")
    if (not isinstance(keys, dict) or len(keys) > COUNTER_MAX_KEYS
            or not isinstance(data.get("since"), str)
            or not isinstance(data.get("kept_from"), str)
            or type(data.get("trims")) is not int
            or not 0 <= data["trims"] <= COUNTER_MAX_INT
            or not _fold_valid(data.get("overflow"))):
        return False
    return all(isinstance(k, str) and _fold_valid(v) for k, v in keys.items())


def _load_counter(path):
    """(counter, readable). A missing file is an empty counter, readable. A
    corrupt one is an empty counter, readable: nothing in it can be trusted
    and the next fold replaces it. A counter from a NEWER build is not
    readable: this copy must not clobber what it cannot understand."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _counter_empty(), True
    except (OSError, ValueError):
        return _counter_empty(), True
    if (isinstance(data, dict) and isinstance(data.get("v"), int)
            and data["v"] > COUNTER_VERSION):
        return _counter_empty(), False
    if not _counter_valid(data):
        return _counter_empty(), True
    return data, True


def _admissible(ruling_id: str, host: str) -> bool:
    """The empty id is the machine hook's own row (scar 0042): kept, per
    host. Anything else must look like a ruling id."""
    return ((ruling_id == "" or _RULING_ID_RE.fullmatch(ruling_id) is not None)
            and _HOST_RE.fullmatch(host) is not None)


def _fold_head(counter: dict, head: bytes) -> None:
    """Fold the whole, parseable rows of `head` into `counter` in place.
    Malformed lines are skipped, as the reader skips them."""
    oldest = ""
    keys = counter["keys"]
    for line in head.split(b"\n"):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        stamp = str(row.get("ts") or "")
        if stamp and (not oldest or stamp < oldest):
            oldest = stamp
        ruling_id = str(row.get("ruling_id") or "")
        host = str(row.get("host") or "")
        key = f"{ruling_id}|{host}"
        if not _admissible(ruling_id, host) or (
                key not in keys and len(keys) >= COUNTER_MAX_KEYS):
            absorb(counter["overflow"], row)
        else:
            absorb(keys.setdefault(key, empty_fold()), row)
    if oldest and (not counter["since"] or oldest < counter["since"]):
        counter["since"] = oldest


def _oldest_stamp(rows: bytes) -> str:
    oldest = ""
    for line in rows.split(b"\n"):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        stamp = str(row.get("ts") or "") if isinstance(row, dict) else ""
        if stamp and (not oldest or stamp < oldest):
            oldest = stamp
    return oldest


def _replace_file(staged, path) -> None:
    os.replace(staged, path)


def _replace_counter(path, counter: dict) -> bool:
    """Stage and replace. Bounded retry: on Windows os.replace onto a file a
    reader holds open fails, and one failure must not lose the fold."""
    staged = path.with_name(path.name + ".tmp")
    for attempt in range(3):
        try:
            staged.write_text(json.dumps(counter, sort_keys=True),
                              encoding="utf-8")
            _replace_file(staged, path)
            return True
        except OSError:
            time.sleep(0.02 * (attempt + 1))
    try:
        staged.unlink()
    except OSError:
        pass
    return False


_fcntl: Optional[ModuleType]
_msvcrt: Optional[ModuleType]
try:
    import fcntl as _fcntl_module
    _fcntl = _fcntl_module
except ImportError:  # Windows
    _fcntl = None
try:
    import msvcrt as _msvcrt_module
    _msvcrt = _msvcrt_module
except ImportError:  # POSIX
    _msvcrt = None


@contextlib.contextmanager
def _try_lock(lock_path):
    """A non-blocking exclusive lock on `lock_path`. Yields True when this
    process holds it or when no lock can be taken for any reason but
    contention (fail-open: the hook still has an action to allow or deny),
    False when another trim holds it. Released on every exit and by the OS if
    the holder dies. Never raises."""
    handle = None
    held = True
    try:
        handle = open(lock_path, "a+")
        try:
            if _fcntl is not None:
                _fcntl.flock(handle.fileno(), _fcntl.LOCK_EX | _fcntl.LOCK_NB)
            elif _msvcrt is not None:
                os.lseek(handle.fileno(), 0, os.SEEK_SET)
                _msvcrt.locking(handle.fileno(), _msvcrt.LK_NBLCK, 1)
        except BlockingIOError:
            held = False
        except OSError as exc:
            # msvcrt reports a held range as EACCES/EDEADLOCK.
            if exc.errno in (errno.EACCES, errno.EAGAIN,
                             getattr(errno, "EDEADLOCK", -1)):
                held = False
    except OSError:
        pass
    try:
        yield held
    finally:
        if handle is not None:
            try:
                if held and _fcntl is not None:
                    _fcntl.flock(handle.fileno(), _fcntl.LOCK_UN)
                elif held and _msvcrt is not None:
                    os.lseek(handle.fileno(), 0, os.SEEK_SET)
                    _msvcrt.locking(handle.fileno(), _msvcrt.LK_UNLCK, 1)
                handle.close()
            except OSError:
                pass


def _truncate(handle, size) -> None:
    handle.truncate(size)


# What trim_firing_log did. Only the last two cut the file.
TRIM_UNDER_CAP = "under-cap"
TRIM_BUSY = "busy"
TRIM_NO_ROW = "no-whole-row"
TRIM_RESTORED = "restored"
TRIM_UNCOUNTED = "trimmed-uncounted"
TRIM_COUNTED = "trimmed-counted"
TRIM_ERROR = "error"


def trim_firing_log(path) -> str:
    """Cap the firing log at FIRING_LOG_MAX_BYTES, keeping its last
    FIRING_LOG_KEEP_BYTES (#955), and fold the rows the cap drops into the
    counter beside it. Returns what happened (the TRIM_* names), because
    callers and tests must tell a trim that cut and counted from one that
    was restored or skipped.

    Called from log_firing, the only writer, so the bound costs no separate
    reaper. Every host that runs the checks hook copies this one module, so
    every host gets the same trim; a host with no checks adapter never calls
    it.

    Rewritten IN PLACE rather than through a temp-and-rename, for the reason
    trim_crash_log gives: another hook process may hold this file open as an
    append target, and replacing the inode would send its rows to a file
    nobody reads.

    The cut lands mid-line, so everything up to the next newline is dropped
    and the first kept row is whole. A reader of this log parses every line,
    unlike the crash log, so a half row at the head would be a parse error on
    every read from here on. A torn row at the END of the window goes too: it
    cannot parse either, and leaving it there is what the next append would
    be glued onto.

    A window with no line boundary left in it holds no whole row, so there is
    nothing to keep and the file is LEFT ALONE. Emptying it would take the row
    log_firing just wrote with it, and every surface would then read `never
    fired`, which the docs define as a different answer and not a smaller one.
    It takes a row larger than the kept size to get here.

    One trimmer at a time: a non-blocking lock on `<log>.lock`, and a busy
    lock SKIPS the trim (the next append retries). Without it two trimmers
    overwrote each other's tail and counted one head twice. The lock is
    advisory and only copies of this module take it: an older installed hook
    still trims without it, a loss `kept_from` in the counter lets a reader
    detect.

    The rewrite has two steps, so the head it is about to overwrite is read
    first. If the truncate fails (once is retried) the head goes back, the
    file is byte-identical to what it was, and NOTHING is counted: counting
    rows that are still in the file would count them again at the next trim.

    ORDER is truncate, then count. A crash between the two loses one head
    from the counter (an undercount, never an overcount) and the reader sees
    the gap, because `kept_from` no longer matches the file's oldest stamp.
    There is no claim of atomicity across the two files.

    Accepted, deliberately, the same trade trim_crash_log takes: in place
    means a row appended by a concurrent hook between the read and the
    truncate is cut away. That is one liveness row, and it is not counted.

    Best-effort and silent: the decision to allow or deny is the product, the
    log is the record of it, and a trim that raised would cost the caller the
    row it just wrote."""
    try:
        if path.stat().st_size <= FIRING_LOG_MAX_BYTES:
            return TRIM_UNDER_CAP
        with _try_lock(path.with_name(path.name + ".lock")) as held:
            if not held:
                return TRIM_BUSY
            return _trim_locked(path)
    except Exception:  # noqa: BLE001 - housekeeping never blocks a hook
        return TRIM_ERROR


def _trim_locked(path) -> str:
    # Re-read the size: the trimmer that held the lock before us may already
    # have cut the file.
    size = path.stat().st_size
    if size <= FIRING_LOG_MAX_BYTES:
        return TRIM_UNDER_CAP
    with path.open("r+b") as handle:
        handle.seek(size - FIRING_LOG_KEEP_BYTES)
        tail = handle.read()
        if not tail.endswith(b"\n"):
            # rfind of -1 leaves nothing, which the guard below catches.
            tail = tail[:tail.rfind(b"\n") + 1]
        cut = tail.find(b"\n")
        if cut < 0:
            return TRIM_NO_ROW
        tail = tail[cut + 1:]
        if not tail:
            return TRIM_NO_ROW
        # Every byte the rewrite is about to destroy, whole rows only: it ends
        # at the newline the cut dropped up to. The restore buffer is its
        # prefix.
        handle.seek(0)
        head = handle.read(size - FIRING_LOG_KEEP_BYTES + cut + 1)
        handle.seek(0)
        handle.write(tail)
        try:
            _truncate(handle, len(tail))
        except OSError:
            try:
                _truncate(handle, len(tail))
            except OSError:
                handle.seek(0)
                handle.write(head[:len(tail)])
                return TRIM_RESTORED
    return _count_head(path, head, tail)


def _count_head(path, head: bytes, tail: bytes) -> str:
    target = path.with_name(COUNTER_NAME)
    counter, readable = _load_counter(target)
    if not readable:
        return TRIM_UNCOUNTED
    _fold_head(counter, head)
    counter["kept_from"] = _oldest_stamp(tail)
    counter["trims"] += 1
    return TRIM_COUNTED if _replace_counter(target, counter) else TRIM_UNCOUNTED
