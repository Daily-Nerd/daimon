"""Host mode for the command presets: what a host that runs daimon as a child
process declared, validated, as one plan.

A host declares (process env only, see `config.llm_host_declared`) a pinned
program, a model and, for a preset that takes one, a config directory with the
sha256 of its `config.toml`. `plan()` turns that into a `HostPlan` or raises
`HostPresetRefused` with a closed reason. It reads files and never writes, and
imports nothing else of the package: the settings arrive as a `Declaration`
that `config.host_declaration` reads, so `api.host_preset` can answer before the
child starts; `llm` calls it at every transcript sink and re-raises a refusal as a
`ChatAuthError` (never retried, never rescued).
"""
import hashlib
import hmac
import logging
import os
import re
import shlex
import stat
from collections.abc import Callable
from dataclasses import dataclass

log = logging.getLogger(__name__)

HOST_PRESET_REASONS = (
    "platform-unsupported", "backend-not-preset", "program-missing",
    "program-not-absolute", "program-symlink", "program-not-executable",
    "program-writable", "program-name-mismatch", "program-hash-mismatch",
    "model-missing", "model-invalid", "config-home-missing",
    "config-home-invalid", "config-hash-missing", "config-hash-mismatch",
    "config-unsupported", "ephemeral-unavailable", "isolation-unavailable",
)

_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,63}")


class HostPresetRefused(Exception):
    """Host mode refused to run: the declaration is incomplete or invalid, or
    what is on disk is not what the host declared. `reason` is a closed code
    from HOST_PRESET_REASONS. ONE message argument (the reason defaults), so
    a rebuild by `type(exc)(message)` cannot fail."""

    def __init__(self, message, reason="refused"):
        super().__init__(message)
        self.reason = reason


def refusal(reason, detail):
    return HostPresetRefused(f"host mode refused: {reason} ({detail})", reason)


def _claude_argv(program, model):
    return [program, "-p", "--model", model, "--output-format", "json",
            "--strict-mcp-config"]


def _codex_argv(program, model):
    # --strict-config is placed here and nowhere else: not through the
    # no-save flag rule or the help probe, so no probe state can drop it.
    return [program, "exec", "--strict-config", "-m", model, "--ignore-rules",
            "--skip-git-repo-check", "-s", "read-only",
            "-c", "project_doc_max_bytes=0", "-"]


@dataclass(frozen=True)
class HostSpec:
    """What a host may declare for one command preset. `argv` builds the whole
    command from the pinned program and the model; `credential` says where the
    login lives ("descriptor": the fd channel table, "config-home": a file in
    the declared config dir); `config_env` names the variable that points the
    program at that dir (None: it takes none, and one declared is refused);
    `env_drop` are the env name prefixes removed from the child;
    `requires_no_save` refuses a call whose no-save flag is unavailable."""
    program: str
    argv: Callable
    credential: str
    config_env: str | None = None
    env_drop: tuple = ()
    requires_no_save: bool = False


SPECS = {
    "claude-cli": HostSpec("claude", _claude_argv, "descriptor"),
    "codex-cli": HostSpec("codex", _codex_argv, "config-home",
                          config_env="CODEX_HOME", env_drop=("CODEX_", "OPENAI_"),
                          requires_no_save=True),
}


@dataclass(frozen=True)
class Declaration:
    """What the process declared, as read from its settings (config owns the
    reading). `declared` is DAIMON_LLM_HOST=1; `ignored` are the explicit
    command settings the process carries and host mode ignores."""
    declared: bool
    backend: str
    program: str | None
    model: str | None
    config_home: str | None
    config_sha256: str | None
    program_sha256: str | None
    ignored: tuple = ()


@dataclass(frozen=True)
class HostPlan:
    """What a host-mode call runs. `command` is `argv` joined for the command
    resolver; `argv` leaves out the no-save flag the help probe adds at exec."""
    backend: str
    program: str
    model: str
    config_home: str | None
    config_sha256: str | None
    credential: str
    command: str
    argv: tuple


def _posix() -> bool:
    """The one seam for "mode bits and ownership mean something here"."""
    return os.name == "posix"


def _euid() -> int:
    return os.geteuid()


_warned: set = set()


def _warn_ignored(names):
    """ONE warning line per process and set of ignored names: a host forwards
    its own env, so the explicit command is expected and must not cost a call."""
    if names and names not in _warned:
        _warned.add(names)
        log.warning("host mode: ignoring %s (the host names the program)",
                    ", ".join(names))


def _sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _same_digest(path, expected):
    try:
        return hmac.compare_digest(_sha256_of(path), expected)
    except OSError:
        return False


def _check_config_home(home, expected):
    if not os.path.isabs(home):
        raise refusal("config-home-invalid", "not an absolute path")
    try:
        st = os.lstat(home)
        cfg = os.lstat(os.path.join(home, "config.toml"))
    except OSError:
        raise refusal("config-home-invalid",
                      "no config directory with a config.toml") from None
    if not stat.S_ISDIR(st.st_mode):
        raise refusal("config-home-invalid", "not a plain directory")
    if st.st_uid != _euid() or st.st_mode & 0o022:
        raise refusal("config-home-invalid",
                      "not owned by this user or writable by others")
    if not stat.S_ISREG(cfg.st_mode):
        raise refusal("config-home-invalid", "config.toml is not a plain file")
    if not _same_digest(os.path.join(home, "config.toml"), expected):
        raise refusal("config-hash-mismatch", "config.toml is not the declared one")


def plan(decl, *, verify_program=False):
    """The validated host-mode plan, or None when this process did not declare
    host mode. Raises HostPresetRefused (a closed reason) when the declaration
    is incomplete or wrong, so a caller never falls back to PATH, to another
    backend, to a default model or to dropping --strict-config.
    `verify_program` also hashes the program when the host declared its
    sha256 (a file read, so only the exec path and `host_preset` ask)."""
    if not decl.declared:
        return None
    _warn_ignored(decl.ignored)
    if not _posix():
        raise refusal("platform-unsupported", "host mode needs a posix host")
    backend = decl.backend
    spec = SPECS.get(backend)
    if spec is None:
        raise refusal("backend-not-preset", "DAIMON_LLM_BACKEND must name a command preset")
    program = decl.program
    if program is None:
        raise refusal("program-missing", "DAIMON_LLM_HOST_PROGRAM is not set")
    if not os.path.isabs(program):
        raise refusal("program-not-absolute", "the program path must be absolute")
    try:
        st = os.lstat(program)
    except OSError:
        raise refusal("program-missing", "no file at the declared program") from None
    if stat.S_ISLNK(st.st_mode):
        raise refusal("program-symlink", "the program must be a real file")
    if not stat.S_ISREG(st.st_mode) or not st.st_mode & 0o111 or not os.access(program, os.X_OK):
        raise refusal("program-not-executable", "the program is not executable")
    if st.st_mode & 0o022:
        raise refusal("program-writable", "the program is writable by others")
    if os.path.basename(program) != spec.program:
        raise refusal("program-name-mismatch", f"the program must be named {spec.program}")
    model = decl.model
    if model is None:
        raise refusal("model-missing", "DAIMON_LLM_HOST_MODEL is not set")
    if not _MODEL.fullmatch(model):
        raise refusal("model-invalid", "the model name has characters a name cannot")
    home, expected = decl.config_home, decl.config_sha256
    if spec.config_env is None:
        if home is not None or expected is not None:
            raise refusal("config-unsupported", f"{backend} takes no config directory")
    else:
        if home is None:
            raise refusal("config-home-missing", "DAIMON_LLM_HOST_CONFIG_HOME is not set")
        if expected is None:
            raise refusal("config-hash-missing", "DAIMON_LLM_HOST_CONFIG_SHA256 is not set")
        _check_config_home(home, expected)
    pinned = decl.program_sha256
    if verify_program and pinned is not None and not _same_digest(program, pinned):
        raise refusal("program-hash-mismatch", "the program is not the declared one")
    argv = spec.argv(program, model)
    return HostPlan(backend, program, model, home, expected, spec.credential,
                    shlex.join(argv), tuple(argv))
