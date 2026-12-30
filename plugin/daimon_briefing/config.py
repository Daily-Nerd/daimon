"""Env-driven configuration. DAIMON_* takes precedence; LLM vars fall back to LITELLM_*.

Each variable resolves process env first, then `<daimon home>/env` (default
`~/.daimon/env`; DAIMON_HOME moves the home, DAIMON_ENV_FILE the file alone).
Every directory default below is `<daimon home>/<store>`, resolved by
`daimon_home`; a per-store variable overrides its own store only. The file exists because hooks run in
whatever environment the host process happened to inherit — a GUI-launched
Claude Code has no shell profile, so shell exports are not a reliable channel.
File format: KEY=VALUE lines; `export ` prefix, surrounding quotes, blank
lines, and `#` comments are tolerated. Keep it chmod 600 — it holds API keys.
"""

import functools
import getpass
import inspect
import hashlib
import logging
import os
import shlex
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import overload
from urllib.parse import urlsplit

from . import credential_fd, daimon_home, host_mode, hostgit, jsonl, scope
from .credential_fd import COMMAND_CHANNELS
from .credential_fd import inherited_credential as inherited_credential

log = logging.getLogger(__name__)


def _env_file_path() -> Path:
    raw = os.environ.get("DAIMON_ENV_FILE")
    return Path(raw).expanduser() if raw else daimon_home.sub("env")


def _file_values() -> dict:
    """Parse the env file. Re-read per call — processes are short-lived and a
    cache would leak between tests; the file is a handful of lines."""
    path = _env_file_path()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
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


# A scoped replacement for the whole settings source, set only by
# `settings_override`. Same shape and same reason as the checkpoint dir
# override below: a ContextVar, never an env edit, so one test's sandbox cannot
# reconfigure the concurrent readers of an async host.
_SETTINGS_OVERRIDE: ContextVar[Mapping[str, str] | None] = ContextVar(
    "daimon_settings_override", default=None)


@contextmanager
def settings_override(mapping: Mapping[str, str]) -> Iterator[None]:
    """Make `_get` answer from `mapping` in the calling context only.

    A DAIMON_* name is answered by the mapping ALONE: the process env and the
    user's env file are not consulted, so a value the mapping does not name is
    unset. Any other name (LITELLM_* and the like) is the mapping first, then
    the process env; the env file is never read under an override. The mapping
    is copied on entry."""
    token = _SETTINGS_OVERRIDE.set(dict(mapping))
    try:
        yield
    finally:
        _SETTINGS_OVERRIDE.reset(token)


def active_settings() -> Mapping[str, str] | None:
    """The mapping of the `settings_override` in force, or None outside one.
    The one source of truth for a caller that must carry the override across a
    process boundary (`heal_host.heal_all` hands it to the child's env)."""
    return _SETTINGS_OVERRIDE.get()


# #1414: set only by `testing.sandbox`. It can only hide the handsal checker,
# never point at another one, and no environment variable or setting reaches it.
_CHECKER_HIDDEN: ContextVar[bool] = ContextVar(
    "daimon_checker_hidden", default=False)


@contextmanager
def checker_hidden_override() -> Iterator[None]:
    """Read this machine as one without a handsal checker, in the calling
    context only."""
    token = _CHECKER_HIDDEN.set(True)
    try:
        yield
    finally:
        _CHECKER_HIDDEN.reset(token)


def checker_hidden() -> bool:
    return _CHECKER_HIDDEN.get()


def _get(name: str) -> str | None:
    """One variable: process env wins; env file is the fallback. Under a
    `settings_override` the mapping answers instead (see there)."""
    override = _SETTINGS_OVERRIDE.get()
    if override is not None:
        if name in override:
            return override[name]
        return None if name.startswith("DAIMON_") else os.environ.get(name)
    val = os.environ.get(name)
    if val is not None:
        return val
    if name.startswith("DAIMON_LLM_") and llm_host_declared():
        return None  # host mode: where a transcript goes is never read from a file
    return _file_values().get(name)


def llm_host_declared() -> bool:
    """Whether the process declared host mode (`DAIMON_LLM_HOST=1`).

    Read from the settings override or the process env ONLY, never the env
    file: a file the lead's own session can write must not be able to switch
    host mode on or off, and a process that does not declare it is a legacy
    one by definition. The one rule host mode adds to `_get`: while it is
    declared, every DAIMON_LLM_* name is answered from the process env or the
    override alone, so no file can name another backend, command or model."""
    override = _SETTINGS_OVERRIDE.get()
    raw = override.get("DAIMON_LLM_HOST") if override is not None else os.environ.get("DAIMON_LLM_HOST")
    return (raw or "").strip() == "1"


def _flag(name: str) -> bool:
    return (_get(name) or "").strip() in ("1", "true", "yes", "on")


def is_disabled() -> bool:
    """Kill switch — when set, all hooks become no-ops."""
    return _flag("DAIMON_DISABLE")


def log_stdout() -> bool:
    """#939: mirror serialize result lines onto stdout, the stream a container
    runtime actually collects. Off by default, because on a terminal host an
    inherited descriptor prints capture results into the user's shell minutes
    after the session ended. NOT stderr: #194 moved diagnostics off stderr
    precisely because stderr lands in serialize-crash.log and reads as a crash.
    """
    return _flag("DAIMON_LOG_STDOUT")


def mcp_tool_available() -> bool:
    """#1036: true when the host invoking recall already lists the read-only
    MCP server's tools (declared in .claude-plugin/plugin.json's mcpServers,
    same manifest as hooks/hooks.json). Set by the plugin-exclusive hook
    entry itself (hooks/hooks.json passes DAIMON_MCP_TOOL_AVAILABLE=1 to
    daimon-prompt-recall.py and the claude-code row of daimon-action-recall.py),
    never inferred here from a host name or process ancestry: the hook that
    knows its own install path is the one source of truth, and this reads
    only the flag it set. Off by default, so a manual (non-plugin) install or
    any other host keeps the shell-command hint until it says otherwise.
    """
    return _flag("DAIMON_MCP_TOOL_AVAILABLE")


def reader_verbs() -> frozenset | None:
    """The CLI commands the READER of daimon's text can run, as the host
    declares them (DAIMON_READER_VERBS, #1502); None when undeclared, which
    means every command (today's output, unchanged).

    A comma list of verbs (`brief,recall,status`) or of verb and subcommand
    (`request inbox`): a bare verb allows all its subcommands. `none` declares
    a reader with no shell at all. Read at process start through the same
    accessor as every other host declaration (process env or env file), never
    from prompt content. `daimon_briefing.invite` is the one consumer."""
    raw = (_get("DAIMON_READER_VERBS") or "").strip().lower()
    if not raw:
        return None
    if raw == "none":
        return frozenset()
    return frozenset(" ".join(part.split()) for part in raw.split(",")
                     if part.strip())


def mcp_tool_name() -> str | None:
    """#1062: the host-visible name of the read-only recall tool, set by the
    same hook that set DAIMON_MCP_TOOL_AVAILABLE, next to it — each host's
    tool list carries a different name for one server (Claude Code's plugin
    prefix, Kimi's server-qualified form, Codex's bare tool name), and the
    hook that registered the MCP server for its own host is the one source
    of truth for which. A raw passthrough only, deliberately: the shape
    check that guards this string before it reaches model-visible text
    lives at the one place that renders it (`cli._suggest_line`'s
    `_MCP_TOOL_NAME_RE`), not here, so it runs exactly once no matter how
    many callers read this accessor. None when unset, same as an older
    hook that predates this flag.
    """
    raw = (_get("DAIMON_MCP_TOOL_NAME") or "").strip()
    return raw or None


# A scoped replacement for the checkpoint dir, set only by
# `checkpoint_dir_override`. A ContextVar, not an environment edit: the
# package is imported in-process by long-lived async hosts, and an env swap
# would point every concurrent reader in the process at the replacement. A
# thread or task started elsewhere has its own context and never sees it.
_CHECKPOINT_DIR_OVERRIDE: ContextVar[Path | None] = ContextVar(
    "daimon_checkpoint_dir_override", default=None)


@contextmanager
def checkpoint_dir_override(path: Path) -> Iterator[None]:
    """Make `checkpoint_dir()` answer `path` in the calling context only."""
    token = _CHECKPOINT_DIR_OVERRIDE.set(path)
    try:
        yield
    finally:
        _CHECKPOINT_DIR_OVERRIDE.reset(token)


def checkpoint_dir() -> Path:
    override = _CHECKPOINT_DIR_OVERRIDE.get()
    if override is not None:
        return override
    raw = _get("DAIMON_CHECKPOINT_DIR")
    if raw:
        return Path(raw).expanduser()
    return daimon_home.sub("checkpoints")


def checkpoint_history() -> int:
    """How many checkpoint pointers to retain per directory: latest.json plus
    prev-1.json .. prev-(N-1).json. Default 3; 1 disables history (latest only).
    Feeds #26 self-healing: a failed serialize can fall back to a prev pointer."""
    try:
        return max(1, int(_get("DAIMON_CHECKPOINT_HISTORY") or "3"))
    except ValueError:
        return 3


def brief_global_fallback() -> bool:
    """#96: brief's cross-project global-pointer fallback is header-only by
    default — a fresh project's briefing that is 100% another project's
    content reads as contamination no matter how it is labeled (two field
    reports on the #94 arc). Opt in to the full foreign body with
    DAIMON_BRIEF_GLOBAL_FALLBACK=full (or 1)."""
    if tenant_scoped():
        # #1223: the global pointer is the newest checkpoint of ANY project;
        # a tenant home never reads it, whatever the environment says.
        return False
    return (_get("DAIMON_BRIEF_GLOBAL_FALLBACK") or "") in ("full", "1")


def carry_enabled() -> bool:
    """Deterministic cross-session carry (#33 Phase 2). Default ON — it fixes a
    measured defect (multicycle run-01: whole-item loss under LLM-mediated
    carry). DAIMON_CARRY=0 is the kill switch."""
    return (_get("DAIMON_CARRY") or "1") != "0"


def chunk_cache_enabled() -> bool:
    """#48: content-addressed chunk-extraction cache. Default ON — same risk
    class as the #314 partials it replaces (correctness fully keyed; failure
    mode = re-pay the call). DAIMON_CHUNK_CACHE=0 is the kill switch."""
    return (_get("DAIMON_CHUNK_CACHE") or "1") != "0"


def chunk_cache_days() -> int:
    """#48: chunk-cache rotation window, days. Cached chunk output is
    PRE-redaction (forced by #125 quote verification ordering), so the window
    is a privacy bound, not just a disk bound — 3 days covers the heal/retry
    win while keeping exposure short. Override with DAIMON_CHUNK_CACHE_DAYS."""
    try:
        return int(_get("DAIMON_CHUNK_CACHE_DAYS") or "3")
    except ValueError:
        return 3


def carry_floor() -> float:
    """Minimum #78 effective weight for a carried item to keep carrying.
    Default 0.05: decisions expire ~5-6 weeks (importance-graded), escalated
    open questions live ~3-4 months — calibrated against scoring.TYPE_RULES."""
    try:
        return float(_get("DAIMON_CARRY_FLOOR") or "0.05")
    except ValueError:
        return 0.05


def carry_max() -> int:
    """Cap on CARRIED items per kind (native items never count or drop).

    Default 24 (#1035). The cut happens at merge, so this is a storage cut in
    the checkpoint chain, not a render cut: what the briefing injects is still
    bounded by the render budget (max_briefing_decisions / select). At 8
    the cap, not the carry_floor decay it was paired with, did all the
    forgetting, and unresolved open questions fell out of the chain in about a
    week. Unbounded is not the alternative: replayed over 45 real hops it
    reaches 1,001 carried items and 12.5 s merges by day 11."""
    try:
        return max(1, int(_get("DAIMON_CARRY_MAX") or "24"))
    except ValueError:
        return 24


def checkpoint_keep() -> int:
    """How many per-session checkpoint files (<session_id>.json) to retain in the
    flat store dir. Newest-N by the #93 `created` stamp (file mtime fallback);
    older files are GC'd opportunistically after a successful write. Default 100;
    0 disables GC entirely (keep forever). Deliberately generous so #33's merged
    checkpoint history keeps a deep well of per-session files to reconstruct from."""
    try:
        return max(0, int(_get("DAIMON_CHECKPOINT_KEEP") or "100"))
    except ValueError:
        return 100


def gc_pin_importance() -> int:
    """Item-importance threshold that pins a checkpoint file against GC (#31):
    a file whose max item importance reaches this survives outside the newest-N
    window — an importance-10 decision must not die to 100 newer trivia
    (rational forgetting weighs NEED, not just recency). Default 9; 0 disables
    pinning (pure recency window, the pre-#31 behavior)."""
    try:
        return min(10, max(0, int(_get("DAIMON_GC_PIN_IMPORTANCE") or "9")))
    except ValueError:
        return 9


def stale_days() -> float:
    """Age threshold (days) before a carried item's EFFECTIVE last-verified
    age (#215: last_verified stamp, else the latest resolutions.jsonl event
    ts, else first_seen — in that priority) is stale enough for `daimon
    brief` to warn about it. Agreement between two agent-written sources
    (the checkpoint restating a carried item) is not corroboration — this is
    the budget past which that agreement alone stops being enough. Default
    7.0 days; DAIMON_STALE_DAYS overrides, garbage falls back to the default
    (fail-open, same try/except-float shape as carry_floor)."""
    try:
        return max(0.0, float(_get("DAIMON_STALE_DAYS") or "7.0"))
    except ValueError:
        return 7.0


def request_overdue_days() -> float:
    """Wall-clock days without any movement (#1281) before a request its
    sender still has open reads `overdue`: opened, revised, accepted, replied
    to or claimed done, whichever came last. Default 7.0 days;
    DAIMON_REQUEST_OVERDUE_DAYS overrides, garbage falls back to the default
    (the `stale_days` shape)."""
    try:
        return max(0.0, float(_get("DAIMON_REQUEST_OVERDUE_DAYS") or "7.0"))
    except ValueError:
        return 7.0


def max_briefing_decisions() -> int:
    """Cap on decisions shown in the briefing (render-time view). Default 10; 0 =
    unbounded. The checkpoint keeps ALL decisions — this bounds only the injected
    briefing, whose sole unbounded-growth axis is the decisions list."""
    try:
        return max(0, int(_get("DAIMON_MAX_BRIEFING_DECISIONS") or "10"))
    except ValueError:
        return 10


def hooks_dir() -> Path:
    """Where `daimon hooks install` copies the shared hook scripts for the hosts
    that do not register their own (everything but Codex and Kimi). Program
    text, not state, but it sits under the daimon home so two instances do not
    overwrite each other's copies. No variable of its own."""
    return daimon_home.sub("hooks")


def windsurf_state_dir() -> Path:
    """Root of the Windsurf adapter's own state (#607). The adapter writes
    FULL RAW TRANSCRIPTS here when Cascade gives it no native transcript, so
    this is daimon-authored plaintext and inside the deletion contract —
    unlike Codex rollouts or Claude Code JSONL, which daimon reads by path
    and never copies. DAIMON_WINDSURF_DIR overrides (tests point it under
    tmp). The hook resolves the same directory through the shared
    `daimon_home` module, since it must run with no package import."""
    raw = _get("DAIMON_WINDSURF_DIR")
    if raw:
        return Path(raw).expanduser()
    return daimon_home.sub("windsurf")


def windsurf_state_days() -> int:
    """#607: age window for daimon-authored Windsurf transcripts and unparsed
    payload dumps. A privacy bound, not a disk bound: a forgotten value
    cannot be located inside prose (the tombstone is a hash, never the
    text), so between forgets this window is what limits how long the
    source conversation lingers. 7 days rather than the chunk cache's 3 —
    the transcript is what quote provenance resolves against, and
    provenance already degrades to `absent-local` rather than failing when
    it is gone. Override with DAIMON_WINDSURF_STATE_DAYS.

    Clamped at 1 (the checkpoint_history / carry_max posture). Every other
    DAIMON_WINDSURF_* knob reads 0 as "disable", so an unclamped 0 here
    would make the cutoff `now` and delete the LIVE capture buffer at the
    next heal — reading an ambiguous 0 as "delete everything" is the wrong
    direction for a knob a user reaches for to turn something off."""
    try:
        return max(1, int(_get("DAIMON_WINDSURF_STATE_DAYS") or "7"))
    except ValueError:
        return 7


_RECALL_DB_MEMO: dict[tuple[str, str], Path] = {}


def recall_store() -> str:
    """The checkpoint dir a recall index is built from, resolved
    (`strict=False`, so a store that does not exist yet still has an identity).
    Read at call time, so the `checkpoint_dir_override` context counts."""
    return str(checkpoint_dir().resolve(strict=False))


def explicit_recall_db() -> bool:
    """Whether DAIMON_RECALL_DB pins the index (test-only, see `recall_db`)."""
    return bool(_get("DAIMON_RECALL_DB"))


def recall_db() -> Path:
    """Location of the derived recall index (#112). NEVER source of truth —
    safe to delete at any time; recall rebuilds it by scanning the store's
    checkpoint dir. Lives under the daimon home, not inside
    the checkpoint dir: the flat store's GC / pointer scans own that
    namespace, and a foreign file there is one landmine nobody needs.

    The DEFAULT store (the checkpoint dir at its default, compared resolved)
    keeps `~/.daimon/recall.db`, unchanged. Any other
    store (`--data-dir`, DAIMON_CHECKPOINT_DIR, a `checkpoint_dir_override`
    context) gets `~/.daimon/recall/<sha256(checkpoint)[:16]>.db`, so two
    stores never share one index. The store is read at call time and the
    answer is memoized on the RESOLVED pair (a relative path follows the
    working directory, so the raw string cannot be the key).

    DAIMON_RECALL_DB pins one explicit index and is TEST-ONLY (the suite
    points it under tmp so no test can touch the real index); a user has no
    reason to set it, and it bypasses the per-store naming above."""
    raw = _get("DAIMON_RECALL_DB")
    if raw:
        return Path(raw).expanduser()
    root = daimon_home.root()
    ckpt = recall_store()
    key = (ckpt, str(root))
    hit = _RECALL_DB_MEMO.get(key)
    if hit is not None:
        return hit
    if ckpt == str((root / "checkpoints").resolve(strict=False)):
        path = root / "recall.db"
    else:
        digest = hashlib.sha256(ckpt.encode("utf-8")).hexdigest()[:16]
        path = root / "recall" / f"{digest}.db"
    if len(_RECALL_DB_MEMO) >= 64:
        _RECALL_DB_MEMO.clear()
    _RECALL_DB_MEMO[key] = path
    return path


def ruling_cap() -> int:
    """#693: hard cap on ACTIVE rulings, enforced at activation (refusing
    past it forces an explicit retire-or-decline decision) rather than at
    render, so the always-present briefing section can never silently
    truncate. Default 7 is a render-budget default, not a claim about how
    many rules a user has. DAIMON_RULING_CAP overrides."""
    try:
        return max(1, int(_get("DAIMON_RULING_CAP") or "7"))
    except ValueError:
        return 7


def brief_max_tokens() -> int:
    """Token budget for the injected plain briefing (#79), estimated at
    len(text)//4 — no tokenizer dependency. 0 = unbounded. Default 3000: a
    briefing that eats a fifth of a small context window stops being a briefing.
    DAIMON_BRIEF_MAX_TOKENS overrides."""
    raw = _get("DAIMON_BRIEF_MAX_TOKENS")
    try:
        n = int(raw) if raw is not None else 3000
    except ValueError:
        return 3000
    return max(0, n)


def brief_max_bytes() -> int:
    """Hard ceiling on everything `daimon brief` prints (#1044), measured in
    UTF-8 bytes, not the chars//4 estimate `brief_max_tokens` uses. Applied
    AFTER every section is assembled (rulings, request/verdict/owed panels,
    the cognitive body), as a backstop the token budget cannot give: the token
    budget never sees the skeleton furniture, and the render carries
    multi-byte glyphs (section signs, arrows, ellipses) that inflate bytes
    past what a char count implies. Bytes are the safe side: UTF-8 bytes are
    never fewer than the UTF-16 units or characters a host may count instead.
    Measured host limits: Claude Code 2.1.314 spills hook stdout past 10,000
    UTF-16 units (trimmed first) and keeps a 2 KB preview; Codex 0.157.0
    delivers about 10,000 characters and appends a truncation banner; Kimi
    Code 0.43.1 showed no cut up to 25,728 characters; Gemini is unmeasured.
    Default 9728 (9.5 KiB): under the tightest measured limit, with room left.
    0 = unbounded. DAIMON_BRIEF_MAX_BYTES overrides."""
    raw = _get("DAIMON_BRIEF_MAX_BYTES")
    try:
        n = int(raw) if raw is not None else 9728
    except ValueError:
        return 9728
    return max(0, n)


def recall_seen_dir() -> Path:
    """Per-session suggestion-cooldown state for recall-inject (#125): one small
    JSON per session, {"origins": [...], "content_keys": [...]} — the
    checkpoints already suggested AND the content keys already injected, so
    neither a repeated topic nor the same claim carried by a second checkpoint
    re-injects (#451). Pre-#451 files are a flat list of origins and still read
    (see cli._load_seen). Disposable like the recall db — deleting it only
    resets cooldowns. DAIMON_RECALL_SEEN_DIR overrides (tests -> tmp)."""
    raw = _get("DAIMON_RECALL_SEEN_DIR")
    if raw:
        return Path(raw).expanduser()
    return daimon_home.sub("recall_seen")


def _git_user_name() -> str:
    """`git config user.name` for the current working directory, or "" on ANY
    failure (not a repo, git missing, timeout, unset).

    Invariant: within one process and one working directory the name is read
    at most once. The lookup is memoized in `_git_user_name_in`, keyed on the
    directory, because `author()` is called per stamped ledger row and per
    write, and each spawn costs tens of milliseconds. Failures are memoized
    too: one process stamps ONE identity for one directory and does not flip
    partway through a run. The memo lives HERE in the policy layer; the git
    call itself lives in hostgit, and never in store (pure file-ops)."""
    try:
        cwd = os.getcwd()
    except OSError:  # the working directory was deleted under the process
        return ""
    return _git_user_name_in(cwd)


@lru_cache(maxsize=32)
def _git_user_name_in(cwd: str) -> str:
    """The memoized body of `_git_user_name`. Tests clear it with
    `_git_user_name_in.cache_clear()` (see the autouse fixture in conftest)."""
    return hostgit.user_name(cwd)


def author() -> str:
    """Author identity for namespacing: DAIMON_AUTHOR env → `git config
    user.name` → getpass.getuser(), falling to "unknown" if all fail. Never raises.

    DAIMON_AUTHOR is read live on every call. The git name is memoized per
    process per working directory (see `_git_user_name`), because ledger rows
    are stamped with this value one at a time and a spawn per row dominates
    the cost of the write. A test that changes the git identity must clear
    `_git_user_name_in`; the autouse fixture in conftest does so per test."""
    name = (_get("DAIMON_AUTHOR") or "").strip()
    if not name:
        name = _git_user_name()
    if not name:
        try:
            name = getpass.getuser()
        except Exception:
            name = ""
    return name or "unknown"


def session_speaker() -> str | None:
    """WHO is talking to this session, as the host declares it out of band
    (DAIMON_SESSION_SPEAKER). None when unset or blank. Never raises.

    Same trust class as `author`'s DAIMON_AUTHOR — a host stating a fact about
    the session it is running, not a model asserting an identity — but a pure
    LABEL, and that difference is the whole reason this variable exists rather
    than reusing DAIMON_AUTHOR. `author` is a KEY with five load-bearing uses
    (the recall index dedup key, the stamped checkpoint author), so setting it per person would re-key the store
    and split one machine's memory across directories. `stated_by` is rendered
    and nothing else.

    THE HOST'S OBLIGATION: set this only where one session is one person for
    its whole life. A host serving several people through a single session must
    NOT set it — it has no single answer, and the honest answer is absence.
    Where the host can attribute per message it should set `said_by` on the
    message instead (#893); that path is precise and always wins over this one.
    """
    return (_get("DAIMON_SESSION_SPEAKER") or "").strip() or None


def speaker_line_delimiter() -> str | None:
    """The delimiter a host declares around its own speaker line at the head of
    a user message (DAIMON_SPEAKER_LINE, #925). None when unset or blank, and
    then content is never read for attribution. Accepts the literal character(s)
    or the `U+E000` spelling, because a private-use code point is hard to type
    into an environment file. Never raises."""
    raw = (_get("DAIMON_SPEAKER_LINE") or "").strip()
    if not raw:
        return None
    up = raw.upper()
    if up.startswith("U+") and 4 <= len(up) - 2 <= 6:
        try:
            return chr(int(up[2:], 16))
        except ValueError:
            return None
    return raw


# ---- tenant scope (#899): the host, never the caller, chooses a read scope --


def tenant_scoped() -> bool:
    """When set, every caller-chosen cross-project address is refused: `--slug`
    and `--all-projects` on the CLI, `slug` and `all_projects` on the MCP
    tools, and `daimon projects` lists only the caller's own bucket.

    For a host running one daimon home with one project directory per person,
    those surfaces are cross-tenant read and enumerate primitives, one prompt
    injection away from every tenant's memory. A single person's machine
    never needs this. Read at process start through the same accessor as
    every other flag: process env or env file, never prompt content."""
    return _flag("DAIMON_TENANT_SCOPED")


# One refusal, both surfaces (CLI and MCP): a caller who asked for a scope and
# silently got their own instead would read the answer as complete.
TENANT_SCOPE_REFUSAL = (
    "this daimon home is tenant-scoped (DAIMON_TENANT_SCOPED): a caller may "
    "not choose a scope (slug, all_projects, a project path elsewhere, the "
    "global-pointer fallback); reads stay in this project's own scope plus "
    "any host-declared DAIMON_EXTRA_READ_SLUGS")


def layers_readable() -> bool:
    """The one answer to "may the ruling layers above this project be read in
    this process" (DAIMON_TENANT_LAYERS). True off tenant scope (layers are
    always read there, the declaration has no effect). Under `tenant_scoped()`
    true only when the HOST declared it: the folders above a project are the
    host's, so their rulings apply. Off by default because on a host with one
    folder per person the folder above a project may belong to someone else.
    Read through the same accessor as every other flag, never from prompt
    content. It opens ancestor rulings and nothing else: a slug, all projects,
    a project elsewhere, foreign counts and the global pointer stay refused."""
    return not tenant_scoped() or _flag("DAIMON_TENANT_LAYERS")


# The refusal for a layer read on a tenant-scoped home: the shared tenant text
# plus the one setting that lifts this particular refusal.
TENANT_LAYERS_REFUSAL = (
    TENANT_SCOPE_REFUSAL + ". A host that owns the folders above this project "
    "can allow their rulings with DAIMON_TENANT_LAYERS=1")


def model_cross_project() -> bool:
    """Whether the HOST lets the model surface (the MCP tools) read outside
    this project's own bucket (DAIMON_MODEL_CROSS_PROJECT, #1223). Off by
    default: on the model surface the host, never the caller, chooses a read
    scope, and a tool argument that names another bucket is the caller
    choosing. Read at process start through the same accessor as every other
    flag (process env or env file), never from prompt content. Under
    `tenant_scoped()` it has no effect: a tenant home never lets a caller
    leave its own scope."""
    return _flag("DAIMON_MODEL_CROSS_PROJECT") and not tenant_scoped()


# The model-surface refusal when no host grant is set. Under tenant scope the
# refusal is TENANT_SCOPE_REFUSAL: `model_scope_refusal` picks, so there is one
# source for what a refused MCP read says.
MODEL_SCOPE_REFUSAL = (
    "this tool reads this project's own scope only: a caller may not choose "
    "another project (slug, all_projects, a project path elsewhere). The host "
    "can allow it with DAIMON_MODEL_CROSS_PROJECT=1")


def model_scope_refusal() -> str:
    """The one refusal text for a model-surface read that leaves the own
    bucket: the tenant text when tenant scope is on (the grant cannot lift it),
    else the one that names the host setting."""
    return TENANT_SCOPE_REFUSAL if tenant_scoped() else MODEL_SCOPE_REFUSAL


# The CLI's refusal for a read that leaves the own bucket (#1223): the same
# comparison as the model surface, with the terminal as a second way out. A
# shell without a terminal is the model's shell, so the caller never chooses.
CLI_SCOPE_REFUSAL = (
    "this command reads this project's own scope only: a caller may not "
    "choose another project (slug, all_projects, a project path elsewhere) "
    "from a shell without a terminal. A person can run it at a terminal, or "
    "the host can allow it with DAIMON_MODEL_CROSS_PROJECT=1")


def cli_scope_refusal() -> str:
    """The one refusal text for a CLI read that leaves the own bucket: the
    tenant text when tenant scope is on (nothing lifts it), else the one that
    names both ways out."""
    return TENANT_SCOPE_REFUSAL if tenant_scoped() else CLI_SCOPE_REFUSAL


def extra_read_slugs() -> tuple[str, ...]:
    """Slugs the host lets this session read AMBIENTLY, beside its own
    (DAIMON_EXTRA_READ_SLUGS, comma separated), for a shared scope whose
    contents were already visible to everyone in it. Read only: no write path
    takes a slug, and a session never writes to a listed scope.

    The dangerous half of cross-project reads was never that two scopes are
    readable; it was that the CALLER picked the slug. This is the host
    picking, out of band, in the trust class of DAIMON_AUTHOR. Stripped,
    de-duplicated, order kept; an entry that is not slug-shaped is dropped
    rather than widened into a path or a glob."""
    out: list[str] = []
    for raw in (_get("DAIMON_EXTRA_READ_SLUGS") or "").split(","):
        tok = raw.strip()
        if not tok or tok in out:
            continue
        if scope.parse_bucket(tok) is None:
            continue
        out.append(tok)
    return tuple(out)


# ---- signed provenance receipts (#204): opt-in vitni local-binding receipts ----


def receipts_enabled() -> bool:
    """Opt-in (DAIMON_RECEIPTS=1, default OFF): mint a vitni `local`-binding
    receipt beside each checkpoint so a post-hoc edit to the artifact is
    detectable. Gates the mint path only; every step is fail-open — a receipts
    failure must never block or fail a serialize/brief (#204)."""
    return _flag("DAIMON_RECEIPTS")


def vitni_cli() -> str:
    """The vitni verifier CLI (#204). DAIMON_VITNI_CLI overrides; default
    'vitni-verify' resolved on PATH. Contract: `<cli> <command>` with one JSON
    object on stdin and one JSON line on stdout."""
    return (_get("DAIMON_VITNI_CLI") or "").strip() or "vitni-verify"


def keys_dir() -> Path:
    """Where the #204 Ed25519 signing seed (signing.seed, 0600) and cached
    public key (signing.pub.json) live. Default ~/.daimon/keys; DAIMON_KEYS_DIR
    overrides (tests point it under tmp so no test can touch real keys)."""
    raw = _get("DAIMON_KEYS_DIR")
    if raw:
        return Path(raw).expanduser()
    return daimon_home.sub("keys")


def checks_dir() -> Path:
    """Where #943 materializes armed checks: manifest.json plus one 0o500
    script per armed ruling. Default ~/.daimon/checks; DAIMON_CHECKS_DIR
    overrides (the autouse test fixture points it under tmp, because HOME is
    not redirected and a fall-through here writes the developer's real home).

    `checks_runtime.py` mirrors this accessor line for line — the hook side
    reads what this side writes, and a divergence splits the two silently."""
    raw = _get("DAIMON_CHECKS_DIR")
    if raw:
        return Path(raw).expanduser()
    return daimon_home.sub("checks")


def check_timeout() -> float:
    """The check runner's own budget in seconds (#943). Default 5, against a
    host hook timeout of 10.

    The runner has to decide before the HOST gives up: on Claude Code and
    Codex a hook that reaches the host's timeout does not block and the tool
    proceeds, so a runner without its own budget converts a hanging check
    into a silently allowed action. The floor keeps the smallest configured
    budget an actual budget rather than an unconditional timeout."""
    try:
        return max(0.5, float(_get("DAIMON_CHECK_TIMEOUT") or "5"))
    except ValueError:
        return 5.0


# Same shape and reason as `_CHECKPOINT_DIR_OVERRIDE`: the sandbox points the
# logs (serialize.log, heartbeats, `.heal.lock`) at its own root per context.
_LOG_DIR_OVERRIDE: ContextVar[Path | None] = ContextVar(
    "daimon_log_dir_override", default=None)


@contextmanager
def log_dir_override(path: Path) -> Iterator[None]:
    """Make `log_dir()` answer `path` in the calling context only."""
    token = _LOG_DIR_OVERRIDE.set(path)
    try:
        yield
    finally:
        _LOG_DIR_OVERRIDE.reset(token)


def log_dir() -> Path:
    """Where serialize.log, the heartbeats and the crash sink live. The hook
    library resolves the same directory the same way (`log_dir()` in
    `_daimon_hook_lib.py`, locked to this function by test), so a redirect
    moves what the hooks write and read together with what the CLI reads
    (#1234). The override exists so the sandbox (and tests) can point
    `status` somewhere else per context."""
    override = _LOG_DIR_OVERRIDE.get()
    if override is not None:
        return override
    raw = _get("DAIMON_LOG_DIR")
    if raw:
        return Path(raw).expanduser()
    return daimon_home.sub("logs")


def recall_delivery_log() -> Path:
    """The local structured ledger for items actually delivered by recall.

    It is separate from ``usage.log`` because that file's stable contract is
    one timestamp plus one counter name per line. Recall measurements need a
    payload per delivered item and must not make the existing stats fold
    ambiguous.
    """
    return log_dir() / "recall-delivery.jsonl"


def project_dir() -> str | None:
    """Working directory of the session being briefed/serialized (per-project
    checkpoint routing). Hooks pass the host payload's cwd through this var;
    unset = project unknown = pre-routing behavior."""
    return _get("DAIMON_PROJECT_DIR") or None


def capture_host() -> str | None:
    """Trusted host hint forwarded by installed capture hooks (#594)."""
    return _get("DAIMON_CAPTURE_HOST") or None


def claude_projects_dir() -> Path:
    """Where host transcripts live: ~/.claude/projects/<slug>/<session>.jsonl.
    The #125 audit reads (never writes) these to re-check stored quotes against
    their source. Overridable so tests point it at a tmp fixture instead of the
    developer's real transcripts."""
    raw = _get("DAIMON_CLAUDE_PROJECTS_DIR")
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".claude" / "projects"


# `None` is returned for exactly one input, `None` itself. Every str, `""`
# included, comes back as a str (the git failure path returns `raw` unchanged),
# so a caller passing a definite str never has to narrow the result.
@overload
def resolve_project_root(raw: str) -> str: ...
@overload
def resolve_project_root(raw: None) -> None: ...
def resolve_project_root(raw: str | None) -> str | None:
    """Normalize a project dir to its git toplevel so a subdir session maps to the
    ONE repo bucket (#74).

    Checkpoint identity is keyed on the (slugged) project dir. A session run from a
    subdirectory of a repo — e.g. `daimon/plugin/`, which is not its own git repo —
    would otherwise slug to a different bucket than the repo root and fork a separate
    checkpoint history. Resolving to `git rev-parse --show-toplevel` at ingress keeps
    every session in the repo pointing at the same bucket.

    This lives in config (the resolution/policy layer) on purpose: store.py stays
    pure file-ops with no git/subprocess dependency.

    Falsy `raw` passes through unchanged (None must keep falling back to the global
    pointer — an unknown project is not invented into a dir), and short-circuits
    before the memo below, so it can never occupy an entry. So does a path that is
    not an existing directory (missing, or a file): git can only fail there and `raw`
    is the answer it would fall back to, so the fork is skipped (#1262; a transcript
    scan resolves hundreds of cwds that no longer exist). The check runs before the
    memo, so a missing path is never cached as "its own root" and a directory
    created later resolves on its first ask. On ANY git failure —
    not a repo, git binary missing, timeout, OS error, dir gone — `raw` is returned
    UNCHANGED, preserving exact pre-normalization behavior. Never raises.

    MEMOIZED per process, and #948 is why. Resolution moved from once per command
    to once per ledger call, and a `git rev-parse` fork costs about 10ms: an empty
    `daimon brief` against a real repo spent 208ms of its 240ms wall time in here,
    across 14 forks. The memo answers a directory once and the same brief returns
    to 25ms.

    The contract that buys: within one process, a directory's root is decided the
    first time it is asked for. A directory that BECOMES a git repo while a
    long-lived host process runs (an in-process library host) is
    seen at the next process start, or after `resolve_project_root.cache_clear()`,
    which is exported for exactly that case. Nothing is cached on the falsy path
    and no exception is ever cached, because none is ever raised.

    The alternative considered and rejected: discovering the toplevel by walking
    for a `.git` entry in Python. It skips the fork, and it is a SECOND resolver
    that disagrees with git under `GIT_DIR`, `GIT_CEILING_DIRECTORIES`, a `.git`
    file pointing elsewhere, or a corrupt repo. Two resolvers that disagree about
    which bucket a path names is the exact defect #948 exists to close.
    """
    if not raw or not os.path.isdir(raw):
        return raw
    return _git_toplevel(raw)


def worktree_main(path) -> str | None:
    """The main repository `path` is a linked worktree of, or None. The one
    place ambient-only is decided for callers in this layer: tenant scope never
    asks (a tenant home reads nothing outside its own project), SEALED is
    refused inside `hostgit.linked_main`, and an undecidable scope is the
    narrow answer. Never raises."""
    try:
        if tenant_scoped():
            return None
        return hostgit.linked_main(path)
    except Exception:  # noqa: BLE001 - an undecidable scope (a bad posture
        # setting) or a path that names no folder is the narrow answer
        return None


@lru_cache(maxsize=256)
def _git_toplevel(raw: str) -> str:
    """The forking half of `resolve_project_root`, memoized. Never raises, and
    returns `raw` unchanged on every git failure, so a failure memoizes as
    "this directory is its own root" until the cache is cleared."""
    got = hostgit.project(raw)
    return got.root if isinstance(got, hostgit.Checkout) else raw


# The memo controls belong to the public name: a caller holding
# `resolve_project_root` must be able to clear it without knowing the private
# worker exists. Assigned rather than declared because the public function is
# an overloaded def, which cannot carry them in its signature.
def _clear_root_memos() -> None:
    """Both memos of "which repository is this directory": the git toplevel
    and the main repository a linked worktree belongs to (#1384)."""
    _git_toplevel.cache_clear()
    hostgit.linked_main.cache_clear()  # type: ignore[attr-defined]


resolve_project_root.cache_clear = _clear_root_memos  # type: ignore[attr-defined]
resolve_project_root.cache_info = _git_toplevel.cache_info  # type: ignore[attr-defined]


@overload
def resolve_project_dir(raw: str, *, allow_slug: bool = True) -> str: ...
@overload
def resolve_project_dir(raw: None, *, allow_slug: bool = True) -> None: ...
def resolve_project_dir(raw: str | None, *,
                        allow_slug: bool = True) -> str | None:
    """The ONE canonical answer to "which project directory does this value name"
    (#948). Absolute, symlinks collapsed, then normalized to the git toplevel.

    Every entry point that routes a caller to a checkpoint bucket must resolve
    through here: the CLI (`_resolve_project`) and the library ledger helpers
    alike. Before #948 only the CLI resolved, so a host calling
    `refutations.assert_ruling(project_dir="<repo>/plugin")` wrote the
    `-repo-plugin` bucket while `daimon ruling list --project <repo>/plugin`
    read `-repo`, and the read printed an empty list at exit 0. The two
    resolutions living in one function is what stops them drifting again.

    It is NOT folded into `store.project_slug`. That function is a documented
    character transform pinned by `daimon slug` (#913): it must answer for a
    path daimon has never seen, with no filesystem and no git access, and
    store.py deliberately carries no subprocess dependency. Resolution is
    policy and lives here; slugging is a rule and lives there.

    A value with NO path separator that names no existing directory is a
    BUCKET SLUG, and passes through untouched. `--slug` routing (#766 slice 4),
    `brief --slug`, and every bucket-iterating reader in pending/requests hand
    slugs in as `project_dir`, relying on `store.project_slug` being idempotent
    on them. Resolving `-Users-x-proj` against the cwd would silently
    re-route those to the caller's own bucket.

    `allow_slug=False` turns that branch OFF, and the CLI opts out through it.
    `--project` is documented as a PATH, and naming a bucket is a separate,
    deliberately narrow primitive: `--slug` reaches only the ten human-only
    decision verbs, and it is refused outright on a tenant-scoped home (#899)
    because a caller choosing a bucket is what that mode exists to remove. With
    the slug branch on, `--project=<slug>` would hand every verb, writes
    included, the routing power `--slug` is gated for, past a
    `_refuses_caller_scope` check that never runs on this path. Absolutizing
    unconditionally is also what `--project` did before #948, so a value naming
    no directory keeps minting a bucket derived from the working directory
    rather than one named after the string itself.

    Falsy `raw` passes through unchanged, keeping the "unknown project falls
    back to the global pointer" contract. Never raises: `Path.resolve()` is
    non-strict, and `resolve_project_root` returns its input on any git
    failure.
    """
    if not raw:
        return raw
    text = str(raw)
    if allow_slug:
        looks_like_path = (os.sep in text
                           or (os.altsep is not None and os.altsep in text)
                           or os.path.isdir(text))
        if not looks_like_path:
            return raw
    try:
        absolute = str(Path(text).expanduser().resolve())
    except (OSError, RuntimeError, ValueError):
        return raw
    return resolve_project_root(absolute)


class ProjectRefused(Exception):
    """A project path that cannot be used for a read or a write: hostgit
    refused its checkout (SEALED git posture), or (for a write) it only
    resolved to `Path.home()`. `path` is the directory refused, `refusal` the
    `hostgit.Refused` when hostgit said no, and `code` the stable word a host
    branches on (`Refused.reason`, else a code of this module's own)."""

    def __init__(self, message: str, *, path: str | None = None,
                 refusal: hostgit.Refused | None = None,
                 code: str = "project-refused"):
        super().__init__(message)
        self.path = path
        self.refusal = refusal
        self.code = refusal.reason if refusal is not None else code

    @property
    def config(self) -> hostgit.ConfigKey | None:
        return None if self.refusal is None else self.refusal.config

    def as_dict(self) -> dict:
        """The `--json` shape of a refusal: `{"code", "config", "path"}`."""
        config_key = self.refusal.as_dict()["config"] if self.refusal else None
        return {"code": self.code, "config": config_key, "path": self.path}


class ProjectWriteRefused(ProjectRefused):
    """Raised by `resolve_project_dir_for_write` (#1092) when an explicit
    write target silently escaped to `Path.home()` because home is itself a
    git working tree, and (SEALED git posture) when hostgit refused the
    target's checkout. A `ProjectRefused`, so one handler covers both."""


def checkout_refusal(path) -> hostgit.Refused | None:
    """The refusal hostgit gives the checkout `path` lies in, or None. A
    directory that is not in a checkout at all (`Refused.no_checkout`) is not
    refused: it is its own project, under its literal-path bucket.

    SEALED posture only, and only for an absolute existing directory (a bucket
    slug or a path naming nothing is not a checkout to refuse). Asks hostgit
    directly, never `_git_toplevel`: that memo answers a refusal as "this
    directory is its own root" and would pin the answer in a long-lived host
    after the config was repaired."""
    if hostgit.posture() is not hostgit.Posture.SEALED:
        return None
    text = str(path) if path else ""
    if not text or not os.path.isabs(text) or not os.path.isdir(text):
        return None
    got = hostgit.project(text)
    if isinstance(got, hostgit.Refused) and not got.no_checkout:
        return got
    return None


def require_checkout(path) -> None:
    """Raise `ProjectRefused` when hostgit refused the checkout `path` lies in
    (see `checkout_refusal`). A read keyed by a project path never answers for
    such a checkout as though the project had no data."""
    refusal = checkout_refusal(path)
    if refusal is not None:
        raise ProjectRefused(
            f"{path}: git checkout refused ({refusal.reason}); "
            "refusing to read a bucket derived from it",
            path=str(path), refusal=refusal)


# Whether the code running now reports a refused checkout in its own text (the
# briefing, the status, a fail-open hook backend). The permission belongs to the
# CALL, so it is a scope, not a property of a path: a path can be rebuilt by
# any `str` or `Path` operation, a scope cannot be dropped. The value is a
# one-slot holder so an entry point that learns it late (a CLI verb, once it
# resolved its project with `refusal_ok`) can flip it for the rest of the call.
_REPORTED: ContextVar[list[bool] | None] = ContextVar(
    "daimon_refusal_reported", default=None)


@contextmanager
def refusal_scope(reported: bool = False) -> Iterator[None]:
    """A call scope for `refuses_checkout`: refusing until `report_refusal`
    flips it, or reporting from the start (`refusal_reported`). The CLI opens
    one per verb."""
    token = _REPORTED.set([reported])
    try:
        yield
    finally:
        _REPORTED.reset(token)


def refusal_reported():
    """`with config.refusal_reported():` marks the call as one that names a
    refused checkout in its own text, so the readers it calls
    (`refuses_checkout`) read the rest of the project instead of refusing it a
    second time. Entered once at each in-band entry point."""
    return refusal_scope(True)


def report_refusal() -> None:
    """The running scope reports a refusal in band from here on. A no-op
    outside a scope (a library caller opens one explicitly)."""
    holder = _REPORTED.get()
    if holder is not None:
        holder[0] = True


def reports_refusal(fn):
    """`fn` run inside `refusal_reported()`: the decorator form for an entry
    point that is in band for its whole body."""
    @functools.wraps(fn)
    def run(*args, **kwargs):
        with refusal_reported():
            return fn(*args, **kwargs)

    return run


def require_project_checkout(project) -> None:
    """`require_checkout` for a library reader's `project` argument, which is a
    path, a bucket slug, a `BucketRef` or None (no project). Only a path is a
    checkout: it is resolved like every other project path (`resolve_project_dir`,
    so a subdirectory is judged by the checkout it lies in) and refused as
    `require_checkout` refuses it. A slug, a ref or None names a bucket, not a
    directory, and is left alone."""
    holder = _REPORTED.get()
    if (not project or not isinstance(project, (str, os.PathLike))
            or (holder is not None and holder[0])):
        return
    require_checkout(resolve_project_dir(os.fspath(project)))


def refuses_checkout(param: str):
    """Decorator for a reader that takes a project path as `param`: it raises
    `ProjectRefused` for a checkout hostgit refused (SEALED git posture) before
    it reads, so no caller can answer for such a project as an empty one. The
    function itself carries the check, which is what keeps `api.queue` and
    `pending.queue` the same object for a consumer that imports either. A
    call that reports the refusal itself runs inside `refusal_reported()`."""
    def decorate(fn):
        sig = inspect.signature(fn)

        @functools.wraps(fn)
        def reader(*args, **kwargs):
            if hostgit.posture() is hostgit.Posture.SEALED:
                require_project_checkout(
                    sig.bind_partial(*args, **kwargs).arguments.get(param))
            return fn(*args, **kwargs)

        reader.refuses_checkout = param  # type: ignore[attr-defined]
        return reader

    return decorate


def resolve_read_project(arg: str | None = None, *,
                         refusal_ok: bool = False) -> str:
    """The project directory a READ of one project means: `arg`, else
    DAIMON_PROJECT_DIR, else the working directory, resolved by
    `resolve_project_dir` with `allow_slug=False` (a path is never a bucket
    slug here). The precedence lives here once so the CLI and the library
    readers cannot resolve the same call to two buckets (#948).

    This is the read boundary: in SEALED posture a checkout hostgit refused
    raises `ProjectRefused` here, because `resolve_project_dir` (never raises,
    hooks rely on it) answers such a path as its own root and every reader
    below would see a project with no data. `refusal_ok=True` is the explicit
    opt-out for a caller that reports the refusal itself (the briefing, the
    status, a fail-open hook backend) or only compares buckets."""
    resolved = resolve_project_dir(arg or project_dir() or os.getcwd(),
                                   allow_slug=False)
    if not refusal_ok:
        require_checkout(resolved)
    return resolved


@overload
def resolve_project_dir_for_write(raw: str, *, allow_slug: bool = True) -> str: ...
@overload
def resolve_project_dir_for_write(raw: None, *, allow_slug: bool = True) -> None: ...
def resolve_project_dir_for_write(raw: str | None, *,
                                  allow_slug: bool = True) -> str | None:
    """Resolve `raw` exactly like `resolve_project_dir` (same signature, same
    return value on every path), but additionally refuse
    (`ProjectWriteRefused`) the one case #948's collapsing rule was never
    asked to consider: a caller who named a directory BELOW home, that
    silently routes to the home bucket because a `git init ~` (a dotfiles
    setup) makes `Path.home()` itself a git repository.

    Why this cannot live inside `resolve_project_dir` itself: that function
    is read AND write's shared resolver, and reads must never refuse: a
    `daimon ruling list --project ~/work` has to answer for whatever bucket
    `~/work` names today, refusal or not. Only a write verb that opts into
    this wrapper pays for the extra check; every read call site keeps
    calling `resolve_project_dir` directly, untouched.

    Why the check cannot be "resolved differs from requested": that is ALSO
    exactly what happens for the #948 contract this must not break.
    `daimon/plugin` resolving to `daimon` is a subdirectory of an ordinary
    project repo, structurally identical to `~/work` resolving to `~` (both
    are a `.git`-free directory sitting under a directory that has one).
    Git's own upward search cannot tell those two cases apart either, and
    neither can a stat probe run on the requested path: nothing there
    differs. The one fact that DOES differ is which directory the escape
    lands on. So the guard is deliberately narrow: refuse only when the
    resolved root is `Path.home()` itself and the caller did not ask for
    home directly. A normal project repo is never home, so `daimon/plugin`
    keeps resolving to `daimon` exactly as it does for reads, and the escape
    this exists to catch (a write meant for `~/work` silently landing in
    the home bucket) is refused with both paths named.

    Tolerates every failure `resolve_project_dir` already tolerates (a slug
    input, an unresolvable path, a `Path.home()` that raises): those make
    this behave identically to `resolve_project_dir`, no guard, no raise.
    """
    resolved = resolve_project_dir(raw, allow_slug=allow_slug)
    if not raw or resolved is None:
        return resolved
    text = str(raw)
    if allow_slug:
        looks_like_path = (os.sep in text
                           or (os.altsep is not None and os.altsep in text)
                           or os.path.isdir(text))
        if not looks_like_path:
            return resolved
    try:
        requested_abs = str(Path(text).expanduser().resolve())
    except (OSError, RuntimeError, ValueError):
        return resolved
    if hostgit.posture() is hostgit.Posture.SEALED:
        # No bucket is derived from a checkout hostgit refused: the answer
        # `resolve_project_dir` gave for it is just the directory itself, and
        # a write must not rest on a checkout nobody validated.
        got = hostgit.project(requested_abs)
        if isinstance(got, hostgit.Refused) and not got.no_checkout:
            raise ProjectWriteRefused(
                f"{raw}: git checkout refused ({got.reason}); "
                "refusing to write a bucket derived from it",
                path=requested_abs, refusal=got)
    if resolved == requested_abs:
        return resolved
    try:
        home = str(Path.home().resolve())
    except RuntimeError:
        return resolved
    if resolved == home and requested_abs != home:
        raise ProjectWriteRefused(
            f"{raw} resolves to {resolved} (home is a git repository); "
            "refusing to write another directory's bucket",
            path=requested_abs, code="home-is-git-repository")
    return resolved


def _git_shadowed(start: Path) -> bool:
    """True when `start`, or anything above it up to the filesystem root,
    carries a `.git` entry (file or directory), so a git WORKTREE (whose
    `.git` is a file pointing at the main repo's gitdir) counts the same as
    an ordinary repo (#1092). A stat probe, deliberately no subprocess: this
    runs once per candidate ancestor in `layer_scopes`, and shelling out to
    git per ancestor per call would make a directory with a deep home
    noticeably slower than the module's other resolution.

    This is NOT `resolve_project_root`'s question ("what is the git
    toplevel") and cannot be answered with it: `layer_scopes` needs to
    DISQUALIFY every directory a git working tree contains, not fold them
    to one."""
    current = start
    while True:
        try:
            if hostgit.has_entry(current):
                return True
        except OSError:
            return True  # unreadable is not a layer either way
        parent = current.parent
        if parent == current:
            return False
        current = parent


def layer_scopes(project_dir) -> list[str]:
    """Ancestors of `project_dir`'s resolved root that are eligible RULING
    LAYERS (#1092), nearest first, so a rule ratified once at `~/work` can
    arm in every repo below it, instead of being re-ratified per project.

    This is the ONLY place that knows the layer shape. An ancestor qualifies
    when it satisfies ALL of:

    1. At or below `Path.home()`, both realpath'd. `/` is excluded
       EXPLICITLY below (the walk stops the instant it would yield the
       filesystem root), never merely as a side effect of the home bound:
       an `HOME=/` misconfiguration must not turn every directory on disk
       into a layer.
    2. Not inside any git working tree: neither the ancestor itself nor
       anything above it, up to the filesystem root, carries a `.git` entry
       (`_git_shadowed`). This is what keeps a nested repo, a submodule, and
       a worktree's `.claude/worktrees/<id>` scaffolding from ever being a
       layer of one another or of the repo containing them: the walk skips
       a shadowed candidate and keeps going, since a git repo ends and the
       plain directories above it may still qualify.
    3. Its bucket directory exists AND that bucket's root record
       (`store.bucket_root`) names this exact directory. A bucket with NO
       record is a legacy bucket (it predates this feature, or nothing but
       a ledger has ever named it) and is accepted only when it holds no
       active ruling: accepting an unstamped bucket unconditionally would
       let an unrelated directory that happens to share a lossy slug
       (`~/code/my/app` and `~/code/my-app`) inherit a ruling meant for the
       other one, and refusing every unstamped bucket outright would silently
       orphan every layer that started ratifying before #1092 shipped.

    The ancestor's own bucket lookup deliberately does NOT route through
    `resolve_project_dir`: that walks the git toplevel, which is exactly
    what would collapse a plain ancestor OUTSIDE any repo into whatever
    repo happens to sit below it in the walk, the opposite of the
    containment #2 exists to enforce. `store.project_slug` is a pure
    string transform with no git dependency, which is what this needs.

    Empty for: `not layers_readable()` (tenant scope without the host's
    DAIMON_TENANT_LAYERS declaration); `project_dir` that is not an
    absolute, EXISTING directory (a bucket slug never looks like a path and
    never walks, since `os.path.isdir` on a slug-shaped string is always
    False); a resolved root that is not at or below home at all (a project
    outside home has no ancestor that can be); `Path.home()` raising; and
    any other unexpected exception. NEVER raises: every branch above is
    defensive, and the whole body is additionally wrapped so a surprise from
    a dependency (a broken `refutations` fold reading a hand-edited legacy
    bucket, an unreadable root file) degrades to "no layers" rather than to
    a crash reaching whatever renders a briefing or arms a check.

    The project's OWN root is resolved through `config.resolve_project_dir`
    (that one may use git, as it always has); only the ancestor walk above
    it avoids the resolver, for the reason in #3."""
    try:
        return _layer_scopes(project_dir)
    except Exception:
        return []


def home_relative(path) -> str:
    """The `~`-prefixed display form of an absolute path at or below
    `Path.home()` (#1093), used to name the owning layer in an inherited
    ruling's render suffix (`[from ~/work]`) without ever printing the
    developer's full home path. Both sides are realpath'd (`Path.resolve()`),
    the same normalization `layer_scopes` applies, so a symlinked project and
    its real path render identically.

    `path` unchanged (as a string) when it is not at or below home, when
    `path` is falsy (returns "" for `None`/"" rather than "None"), or on ANY
    failure — a raised `Path.home()` (mirroring `layer_scopes`'s own guard),
    an unresolvable path, anything. This sits next to `layer_scopes`
    deliberately: the #1094 implementer adds the identical function at the
    identical place, so the two branches merge without conflict."""
    text = str(path) if path else ""
    if not text:
        return text
    try:
        home = Path.home().resolve()
        resolved = Path(text).resolve()
        if resolved != home and home not in resolved.parents:
            return text
        rel = resolved.relative_to(home)
        rel_str = rel.as_posix()
        return "~" if rel_str == "." else f"~/{rel_str}"
    except Exception:
        return text


def _layer_scopes(project_dir) -> list[str]:
    if not layers_readable():
        return []
    if not project_dir:
        return []
    text = str(project_dir)
    if not os.path.isabs(text) or not os.path.isdir(text):
        return []
    home = Path.home().resolve()
    # `text` is already confirmed non-empty above, and `resolve_project_dir`
    # only ever returns falsy for a falsy input, so its result here is
    # always a non-empty string: no falsy-root branch to guard.
    root_path = Path(resolve_project_dir(text, allow_slug=False))
    # A linked worktree is its main repository's project: its layers are the
    # main's, wherever on disk the worktree sits (#1384).
    root_path = Path(worktree_main(str(root_path)) or root_path)
    home_str = str(home)
    # Deferred import: config is the dependency base (store and refutations
    # both import config, never the reverse), so this must be resolved at
    # call time, not at module load, to avoid a cycle (the same trick
    # `refutations._load_checks` uses for `checks_sync`).
    from . import briefing, store
    layers: list[str] = []
    for candidate in root_path.parents:
        if candidate == candidate.parent:
            break  # filesystem root: never a layer, nothing further up either
        candidate_str = str(candidate)
        at_or_below_home = (candidate_str == home_str
                            or home in candidate.parents)
        if not at_or_below_home:
            break  # walked past home; nothing further out qualifies
        if not _git_shadowed(candidate):
            bucket = store.bucket_dir(candidate_str)
            if bucket is not None and bucket.is_dir():
                recorded = store.bucket_root(candidate_str)
                if recorded is not None:
                    if recorded == candidate_str:
                        layers.append(candidate_str)
                elif not briefing.rulings_read(candidate_str).rows:
                    layers.append(candidate_str)
        if candidate_str == home_str:
            break
    return layers


def git_branch(project_dir) -> str | None:
    """Current branch name for a project working dir at capture time (#222), or
    None on ANY failure/ambiguity — never raises, never returns an empty string:
    not a project dir (falsy input), not a git repo, git binary missing,
    timeout, an unborn HEAD (a fresh `git init` with no commits — rev-parse
    fails "ambiguous argument"), or a DETACHED HEAD (rev-parse --abbrev-ref
    prints the literal "HEAD" for that case, which is not a branch name).

    Lives here, not in store.py (the git call itself is hostgit.branch): store
    stays free of the git/subprocess dependency (the same reasoning `resolve_project_root` above documents).
    Short timeout — this runs on every checkpoint write, including from hooks
    on session end, which must never block on a slow/hung git.
    """
    if not project_dir:
        return None
    return hostgit.branch(project_dir)


def min_messages() -> int:
    """The too-short gate's floor: text turns plus visible tool calls and results."""
    try:
        return int(_get("DAIMON_MIN_MESSAGES") or "10")
    except ValueError:
        return 10


def timeout_seconds() -> int:
    """Total serialize budget (seconds) — shared across retry attempts, with
    per-attempt socket timeouts capped to the remaining budget. Real serialize
    and merge calls on the zero-config claude backend run 74s-25min in
    production (#284); 420 is the field-derived floor — a lower budget cannot
    fit even one slow call, let alone a retry."""
    try:
        return int(_get("DAIMON_TIMEOUT") or "420")
    except ValueError:
        return 420


def hung_after_seconds() -> int:
    """Age (seconds) past which a serialize spawn with NO result line is treated
    as hung/killed rather than still-running. Serialize runs 4-25 min in
    production, so the default (1800 = 30 min) sits safely beyond a slow run.
    Override with DAIMON_HUNG_AFTER."""
    try:
        return int(_get("DAIMON_HUNG_AFTER") or "1800")
    except ValueError:
        return 1800


def chunk_lines() -> int:
    """Rendered-transcript line count above which serialization goes chunked
    (armC). 1200 matches the recall cliff measured in the D-007 probe."""
    try:
        return int(_get("DAIMON_CHUNK_LINES") or "1200")
    except ValueError:
        return 1200


def chunk_overlap() -> int:
    try:
        return int(_get("DAIMON_CHUNK_OVERLAP") or "100")
    except ValueError:
        return 100


def chunk_concurrency() -> int:
    """Parallel chunk-serialize calls. Gateway calls are generation-bound
    (~minutes each); sequential chunking makes long sessions unusable."""
    try:
        return max(1, int(_get("DAIMON_CHUNK_CONCURRENCY") or "4"))
    except ValueError:
        return 4


def merge_group_size() -> int:
    """Max partials per hierarchical merge call. K=3 keeps every merge call at
    the proven 3-chunk size from issue #28 where 6-chunk merges DNF at 900s."""
    try:
        return max(2, int(_get("DAIMON_MERGE_GROUP_SIZE") or "3"))
    except ValueError:
        return 3


def llm_briefing() -> bool:
    """Opt-in: render the briefing via LLM instead of the deterministic template."""
    return _flag("DAIMON_LLM_BRIEFING")


def scar_harvest_enabled() -> bool:
    """Opt-in: draft scar candidates from the transcript at session-end (#76)."""
    return _flag("DAIMON_SCAR_HARVEST")


def scene_traces_enabled() -> bool:
    """Opt-in experiment (#317): serializer asks for a per-item `scene` —
    1-2 sentences of episodic context — gated on the LongMemEval harness
    before it can become default."""
    return _flag("DAIMON_SCENE_TRACES")


def worldcheck_enabled() -> bool:
    """Opt-in (#365): brief-time spot-check of carried PR/issue-state claims
    against reality via read-only `gh` probes. Default OFF (#318 flag
    precedent): `daimon brief` runs on the SessionStart hook's latency-
    critical injection path (8s subprocess budget inside a 10s hook budget),
    and even budget-bounded network probes there must be deliberately chosen.
    Flag off, no probe runs; the render still calls the pure
    `worldcheck.claim_for` to mark carried notes that name a PR, branch, file
    or dependency (#1182)."""
    return _flag("DAIMON_WORLDCHECK")


def live_delivery_enabled() -> bool:
    """Opt-in (#756): deliver an undecided request into a LIVE session at its
    next turn boundary, instead of making it wait for that session's next
    SessionStart brief. Default OFF (#318 flag precedent): briefing-only is
    the correct posture for short sessions, and the #125 noise budget errs
    toward silence — an always-on consumer, whose sessions outlive the asks
    addressed to them, turns this on deliberately. Flag off, the per-prompt
    path never reads the request ledger at all."""
    return _flag("DAIMON_LIVE_DELIVERY")


def heal_escalation_enabled() -> bool:
    """Opt-in (#360): `daimon heal` escalates its re-serialize to
    perspective-diverse extraction — N passes over the transcript from
    distinct perspectives, merged by the ordinary merge pass. Multiplies the
    LLM token cost of a heal by ~the perspective count on the user's own
    backend, so it ships default OFF (#318 flag precedent). Gates the HEAL
    path only — the session-end default serialize never escalates, flag or
    no flag."""
    return _flag("DAIMON_HEAL_ESCALATION")


def llm_no_cache() -> bool:
    """Per-request bypass of gateway response caching (LiteLLM `no-cache`) —
    needed when a cached bad response pins a failure or when runs must be
    statistically independent."""
    return _flag("DAIMON_LLM_NO_CACHE")


def llm_stream() -> bool:
    """#531: request streamed responses from the litellm backend. Default ON —
    a non-streaming request emits zero bytes until the whole completion is
    done, which turns DAIMON_TIMEOUT into a hard ceiling on total generation
    time; merge-sized completions cross it at normal throughput and get
    killed healthy. Set 0 for strict upstreams that reject `stream` or
    `stream_options` (restores the exact pre-#531 body)."""
    return (_get("DAIMON_LLM_STREAM") or "1").strip() in ("1", "true", "yes", "on")


# ---- the HTTP-backend preset table (#1541) ----------------------------------
#
# ONE owner of what a NAMED HTTP backend is (parallel to llm.PRESETS for
# command backends). `name` is the explicit DAIMON_LLM_BACKEND value that
# selects it — never adopted under `auto` or `litellm`. `key_env_vars` are
# consulted ONLY when `DAIMON_LLM_API_KEY` is unset AND the effective base URL
# still targets the preset's own scheme+host (so a provider key can never be
# sent to a third-party server when DAIMON_LLM_BASE_URL is overridden).


@dataclass(frozen=True)
class HttpPreset:
    name: str                       # the DAIMON_LLM_BACKEND value that selects it
    base_url: str                   # default OpenAI-compatible base URL
    key_env_vars: tuple[str, ...]   # fallback key env vars on the preset's own host
    default_model: str              # default model when DAIMON_LLM_MODEL is unset

    def allows_fallback_key_for(self, base_url: str) -> bool:
        """True only when `base_url` matches this preset's own scheme and host."""
        default = urlsplit(self.base_url)
        target = urlsplit(base_url)
        return (
            bool(default.hostname)
            and (target.scheme or "").lower() == (default.scheme or "").lower()
            and (target.hostname or "").lower() == (default.hostname or "").lower()
        )

    def accepted_key_vars(self, base_url: str) -> tuple[str, ...]:
        """The API key env vars accepted for `base_url`, in precedence order."""
        if self.allows_fallback_key_for(base_url):
            return ("DAIMON_LLM_API_KEY", *self.key_env_vars)
        return ("DAIMON_LLM_API_KEY",)


GEMINI_API = HttpPreset(
    name="gemini-api",
    base_url="https://generativelanguage.googleapis.com/v1beta/openai",
    key_env_vars=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    default_model="gemini-2.5-flash",
)

HTTP_PRESETS: tuple[HttpPreset, ...] = (GEMINI_API,)


def http_preset_named(name: str) -> HttpPreset | None:
    """The HTTP preset a DAIMON_LLM_BACKEND value names, or None."""
    return next((p for p in HTTP_PRESETS if p.name == name), None)


def _active_http_preset() -> HttpPreset | None:
    return http_preset_named(llm_backend())


def llm_base_url() -> str:
    preset = _active_http_preset()
    if preset is not None:
        return (_get("DAIMON_LLM_BASE_URL") or preset.base_url).rstrip("/")
    return (
        _get("DAIMON_LLM_BASE_URL")
        or _get("LITELLM_BASE_URL")
        or "http://localhost:4000"
    ).rstrip("/")


def accepted_key_names() -> tuple[str, ...]:
    """The credential names the active HTTP backend takes as its API key.

    The one list `llm_api_key` filters an inherited credential by and the
    list `api.credential_fd_names` publishes for an HTTP backend."""
    preset = _active_http_preset()
    if preset is None:
        return ("DAIMON_LLM_API_KEY", "LITELLM_API_KEY")
    return preset.accepted_key_vars(llm_base_url())


def backend_cascade(command_resolves) -> tuple[str, str]:
    """(backend, source) for a call: the one cascade `llm.resolve_backend` and
    `credential_fd_names` both run, source as `llm.resolve_backend` documents
    it. `command_resolves()` answers the one question the cascade cannot: under
    `auto` with no key, does a command resolve."""
    backend = llm_backend()
    if backend != "auto":
        return backend, "explicit"
    if llm_api_key():
        return "litellm", "auto-key"
    if command_resolves():
        return "command", "auto-command"
    return "litellm", "auto-none"


def fd_channels(backend: str | None, command: str | None) -> tuple[tuple[str, str], ...]:
    """The (credential name, fd variable) pairs the program takes by
    descriptor on this host; empty when it takes none or the host cannot
    deliver one. `command` is the command string being run, or None to name
    the program by the preset `backend` alone."""
    if not credential_fd.fd_supported():
        return ()
    if command is None:
        row = next((r for r in COMMAND_CHANNELS if r.preset == backend), None)
    else:
        try:
            argv = shlex.split(command)
        except ValueError:
            return ()
        program = os.path.basename(argv[0]) if argv else None
        row = next((r for r in COMMAND_CHANNELS if r.program == program), None)
    return row.channels if row else ()


def credential_fd_names() -> tuple[str, ...]:
    """The credential names the configured backend accepts by descriptor, in
    the order it prefers them (the values `DAIMON_CREDENTIAL_NAME` may take);
    empty when it takes none or this host cannot pass one. serialize checks the
    same tables, so a name outside this list is refused with
    `credential-fd-unusable`. Judges the primary backend, never a rescue."""
    backend, _ = backend_cascade(lambda: bool(llm_command()))
    if backend == "command" or any(r.preset == backend for r in COMMAND_CHANNELS):
        # An explicit command wins over a preset's own, as in llm._resolve_command.
        return tuple(n for n, _ in fd_channels(backend, llm_command()))
    return accepted_key_names()  # litellm and the HTTP presets


def llm_api_key() -> str | None:
    preset = _active_http_preset()
    credential = inherited_credential()
    if credential is not None:
        return credential.value if credential.name in accepted_key_names() else None
    if preset is not None:
        key = _get("DAIMON_LLM_API_KEY")
        if key:
            return key
        if preset.allows_fallback_key_for(llm_base_url()):
            for var in preset.key_env_vars:
                val = _get(var)
                if val:
                    return val
        return None
    return _get("DAIMON_LLM_API_KEY") or _get("LITELLM_API_KEY")


def llm_model() -> str | None:
    preset = _active_http_preset()
    if preset is not None:
        return _get("DAIMON_LLM_MODEL") or preset.default_model
    return _get("DAIMON_LLM_MODEL") or _get("LITELLM_MODEL")


def llm_temperature() -> float:
    """Sampling temperature sent with every chat call. Default 0.0 for
    deterministic extraction; some upstreams (e.g. kimi-k2.6) reject anything
    but a fixed value — set this to whatever the model demands."""
    try:
        return float(_get("DAIMON_LLM_TEMPERATURE") or "0.0")
    except ValueError:
        return 0.0


def llm_backend() -> str:
    """Which LLM transport: 'auto' (default — litellm if credentials exist,
    else a command CLI if one resolves), 'litellm', a named HTTP preset
    (HTTP_PRESETS: 'gemini-api'), 'command', or a named command preset
    (llm.PRESETS: 'claude-cli', 'codex-cli')."""
    return (_get("DAIMON_LLM_BACKEND") or "auto").strip()


def llm_fallback() -> bool:
    """When the litellm backend fails, auto-fall-back to a command backend.
    Default ON — this is the gateway-failure resilience. Set 0 to disable."""
    return (_get("DAIMON_LLM_FALLBACK") or "1").strip() in ("1", "true", "yes", "on")


def fallback_min_seconds() -> int:
    """#341: minimum budget the command fallback is guaranteed on entry.
    The shared deadline is drained by the primary retrying the very gateway
    failure the fallback exists to rescue — handing the fallback the
    remainder made it dead on arrival (field data: entered 6+ times, rescued
    0). Defaults to timeout_seconds(): the operator has already declared how
    long one backend call may take. Override with DAIMON_FALLBACK_MIN_SECONDS."""
    raw = _get("DAIMON_FALLBACK_MIN_SECONDS")
    if raw:
        try:
            return int(raw)
        except ValueError:
            pass
    return timeout_seconds()


def resample_min_seconds() -> int:
    """#553: minimum budget the #118 validation resample is guaranteed on
    entry. Exactly the failure #341 fixed for the command fallback, one path
    over: the shared deadline is drained by the attempt whose output just got
    rejected, so handing the resample the remainder made it dead on arrival
    (field case: 262s left against a merge that had taken 371s). Defaults to
    timeout_seconds() for the same reason fallback_min_seconds() does — the
    operator has already declared how long one backend call may take.
    Override with DAIMON_RESAMPLE_MIN_SECONDS."""
    raw = _get("DAIMON_RESAMPLE_MIN_SECONDS")
    if raw:
        try:
            return int(raw)
        except ValueError:
            pass
    return timeout_seconds()


def llm_command() -> str | None:
    """Full CLI invocation for the command backend (binary + model + flags).
    How the prompt reaches it is controlled separately by
    llm_command_input() — stdin by default, but 'arg' and 'file:<flag>' let
    it land in argv instead (#58). Always None in host mode: the host names the
    program, an explicit command is ignored (see host_ignored_commands)."""
    if llm_host_declared():
        return None
    return _get("DAIMON_LLM_COMMAND") or None


HOST_IGNORED_COMMANDS = ("DAIMON_LLM_COMMAND", "DAIMON_LLM_COMMAND_FALLBACK")


def host_ignored_commands() -> tuple[str, ...]:
    """The explicit command settings a host-mode process carries and daimon
    ignores (a host often forwards its own environment, rescue command
    included). Empty outside host mode."""
    if not llm_host_declared():
        return ()
    return tuple(n for n in HOST_IGNORED_COMMANDS if (_get(n) or "").strip())


def llm_host_program() -> str | None:
    """Host mode: the absolute path of the pinned program."""
    return (_get("DAIMON_LLM_HOST_PROGRAM") or "").strip() or None


def llm_host_model() -> str | None:
    """Host mode: the model the call names. Its own variable, never
    DAIMON_LLM_MODEL, which the HTTP path reads."""
    return (_get("DAIMON_LLM_HOST_MODEL") or "").strip() or None


def llm_host_config_home() -> str | None:
    """Host mode: the directory the program takes its config and login from."""
    return (_get("DAIMON_LLM_HOST_CONFIG_HOME") or "").strip() or None


def llm_host_config_sha256() -> str | None:
    """Host mode: the sha256 the config file must still have when it runs."""
    return (_get("DAIMON_LLM_HOST_CONFIG_SHA256") or "").strip().lower() or None


def llm_host_program_sha256() -> str | None:
    """Host mode: the optional sha256 of the pinned program."""
    return (_get("DAIMON_LLM_HOST_PROGRAM_SHA256") or "").strip().lower() or None


def host_declaration() -> host_mode.Declaration:
    """What this process declared for host mode, read from its settings."""
    return host_mode.Declaration(
        llm_host_declared(), llm_backend(), llm_host_program(), llm_host_model(),
        llm_host_config_home(), llm_host_config_sha256(),
        llm_host_program_sha256(), host_ignored_commands())


def host_preset() -> host_mode.HostPlan | None:
    """`api.host_preset`: the plan a serialize child would run, program hash
    included when the host declared one. None outside host mode; raises
    host_mode.HostPresetRefused."""
    return host_mode.plan(host_declaration(), verify_program=True)


def llm_command_output() -> str | None:
    """How to extract assistant text from the command's stdout:
    'text' (raw stdout) | 'json:<key>' (parse JSON, read <key>)."""
    return _get("DAIMON_LLM_COMMAND_OUTPUT") or None


def _command_input_spec(var: str) -> str:
    """Shared parser for the command-input axis, used by both the primary
    (DAIMON_LLM_COMMAND_INPUT) and the #475 rescue
    (DAIMON_LLM_COMMAND_FALLBACK_INPUT). One parser, so a fix to the
    normalization rules can never apply to only one of the two commands."""
    val = (_get(var) or "stdin").strip()
    if val == "stdin" or val == "arg":
        return val
    if val.startswith("file:"):
        # Normalize the flag: "file:  --prompt-file " would otherwise survive
        # into argv as "  --prompt-file" — not an injection risk, but a silent
        # misconfiguration most CLIs won't match. A flag that strips to empty
        # is the empty-flag case in disguise and falls through to the warning.
        flag = val[len("file:"):].strip()
        if flag:
            return f"file:{flag}"
    log.warning(
        "%s=%r not recognized (expected stdin|arg|file:<flag>) "
        "— falling back to stdin", var, val,
    )
    return "stdin"


def llm_command_input() -> str:
    """How the prompt reaches the command backend: 'stdin' (default —
    piped via subprocess input=, current/original behavior) | 'arg' (appended
    as the final raw argv element, never string-interpolated into the command
    template) | 'file:<flag>' (written to a tempfile, then '<flag> <path>'
    appended to argv). Needed for headless CLIs that don't read stdin at all
    (e.g. the Devin CLI panics on a piped, promptless invocation — #58).

    An unrecognized value fails OPEN to 'stdin' (matching the fail-open
    precedent of the sibling llm_command_output() axis, where an unknown
    spec silently falls through to the 'text' branch) rather than raising —
    a typo here must not turn every chat() call into a crash. Unlike the
    output axis, this logs a warning: the input axis is easier to get wrong
    silently (a bad output spec still returns *something*; a bad input spec
    on a stdin-only CLI runs the command with an empty argv-facing prompt).
    """
    return _command_input_spec("DAIMON_LLM_COMMAND_INPUT")


def llm_command_fallback() -> str | None:
    """The ONE rescue CLI, for every backend (#475).

    Before #475, DAIMON_LLM_COMMAND meant two different things depending on
    DAIMON_LLM_BACKEND: the primary when the backend was `command`, the
    rescue when it was litellm. That overload is why a `command` install had
    no rescue direction at all — the variable that would have named its
    fallback was already naming its primary.

    One fallback per config, never a chain: if the primary and this both
    fail, the cause is almost always environmental (auth, host,
    workspace-trust) and a third CLI spends budget to reach the same error
    while making the install *look* better protected than it is.

    Always None in host mode, for the same reason as llm_command()."""
    if llm_host_declared():
        return None
    return _get("DAIMON_LLM_COMMAND_FALLBACK") or None


def llm_command_fallback_output() -> str | None:
    """Output spec for the rescue CLI — same grammar as
    llm_command_output(). Carried separately because the rescue is a
    different binary: chaining a CLI that emits 'json:result' to one that
    emits raw text is the ordinary case, not the exotic one."""
    return _get("DAIMON_LLM_COMMAND_FALLBACK_OUTPUT") or None


def llm_command_fallback_input() -> str:
    """Input spec for the rescue CLI — same grammar as llm_command_input(),
    same #58 reasoning, its own variable for the same reason as the output
    axis above."""
    return _command_input_spec("DAIMON_LLM_COMMAND_FALLBACK_INPUT")


def _note_ledger_skip(name: str, state: str) -> None:
    """One local usage line for a machine row skipped because its ledger is
    not proven: `<ledger>:skipped-<state>` (#1132 PR 10b). `jsonl` is a leaf
    and cannot find the log directory, so this is registered into it. Silent
    under the kill switch and best-effort, like every usage line."""
    try:
        if is_disabled():
            return
        d = log_dir()
        d.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with (d / "usage.log").open("a", encoding="utf-8") as f:
            f.write(f"{stamp} {name}:skipped-{state}\n")
    except OSError:
        pass


jsonl.set_skip_sink(_note_ledger_skip)
