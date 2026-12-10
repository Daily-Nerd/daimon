"""Shared stdlib-only helpers for the daimon host-adapter hooks.

The hook scripts (Claude Code / Codex / Gemini SessionStart + SessionEnd) run
as standalone scripts from their own install dir, inside whatever interpreter
the host invokes — they CANNOT import the daimon_briefing package, which lives
in an isolated uv-tool venv. This module holds the helpers all three adapters
would otherwise duplicate verbatim. It is loaded by same-dir lookup:

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import _daimon_hook_lib as lib

Host-specific behavior deliberately stays in the individual hooks — Gemini's
pure-JSON stdout, Codex's additionalContext envelope + Stop throttling, and
Codex's mtime-only age line. Only what is genuinely identical lives here.
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# Prefer the `daimon` command; fall back to the deprecated `daimon-briefing`
# alias so a stale hook meeting a renamed binary (or vice-versa) still resolves.
FALLBACKS = [
    Path.home() / ".local" / "bin" / "daimon",
    Path.home() / ".local" / "bin" / "daimon-briefing",
]

# #605: the crash sink grows only on crashes, but it grew FOREVER — nothing
# reaped it and, until forget started purging it, nothing deleted it either.
# The cap bounds the plaintext that can accumulate between two forgets. Trim
# keeps the TAIL because `status` reports the LAST crash: the newest
# traceback is the one anyone is debugging.
CRASH_LOG_MAX_BYTES = 262144
CRASH_LOG_KEEP_BYTES = 65536


def _load_redact():
    """Load the shipped redaction module (#104) from THIS file's own directory,
    where `daimon hooks install` places redact.py. File-location import (never
    `import redact`) so it never depends on sys.path state and never collides
    with an unrelated top-level module. None when absent — a stale install
    missing redact.py; the hook write sites then SKIP rather than persist raw
    text (#109). Patterns live ONLY in redact.py (scar 0022) — never copied
    here, and a test keeps the shipped copy byte-identical to the package's."""
    path = Path(__file__).resolve().parent / "redact.py"
    if not path.exists():
        return None
    try:
        spec = importlib.util.spec_from_file_location("_daimon_hooks_redact", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:  # noqa: BLE001 — a broken module must never crash a hook
        return None


_REDACT = _load_redact()


def redaction_available() -> bool:
    """True when the shipped redaction module loaded. A hook MUST gate its
    write sites on this and skip when False: #104's disk guarantee (a quoted
    secret never persists) outranks accumulation/probe availability (#109)."""
    return _REDACT is not None


def redact_text(text: str) -> str:
    """Best-effort capture-time secret scrub, delegating to the shipped redact
    module (#104). Returns text UNCHANGED when the module is unavailable — the
    caller gates on redaction_available() first, so that path never persists.
    The module's own per-pattern fail-open guarantees a scrub, never a raise."""
    if _REDACT is None:
        return text
    scrubbed, _counts = _REDACT.redact_text(text)
    return scrubbed


def disabled() -> bool:
    """True when the DAIMON_DISABLE kill switch is set (1/true/yes/on)."""
    return os.environ.get("DAIMON_DISABLE", "").strip() in ("1", "true", "yes", "on")


def resolve_cli():
    """Locate the daimon CLI: `daimon`, then the deprecated `daimon-briefing`
    alias, then the well-known ~/.local/bin fallbacks. None when nothing resolves."""
    return (
        shutil.which("daimon")
        or shutil.which("daimon-briefing")
        or next((str(p) for p in FALLBACKS if p.exists()), None)
    )


def payload() -> dict:
    """Hook payload from stdin ({session_id, transcript_path, cwd, ...}).

    Unparseable/empty stdin degrades to {} — the caller then behaves exactly as
    it did before per-project routing (global latest), instead of dying."""
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def checkpoint_dir() -> Path:
    """Mirror of daimon_briefing.config.checkpoint_dir: process env, then the
    env file, then `<daimon home>/checkpoints`. Resolved through
    `_config_get` like log_dir, so a value that only the env file carries (the
    channel a GUI-launched host uses) reaches the hook as it reaches the CLI."""
    raw = _config_get("DAIMON_CHECKPOINT_DIR")
    return Path(raw).expanduser() if raw else home_sub("checkpoints")


def created_epoch(created) -> float | None:
    """Epoch for a checkpoint's ISO-8601 `created` stamp, or None if absent/bad.

    Duplicated here because the hooks are stdlib-only and cannot import the
    package. Keep in sync with daimon_briefing.store._created_epoch."""
    if not isinstance(created, str):
        return None
    try:
        ts = datetime.strptime(created, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    return ts.replace(tzinfo=timezone.utc).timestamp()


def run_brief(cli, cwd: str, host=None, *, timeout: float, auto: bool = False):
    """Run `daimon brief` for a session-start hook and return the process.

    The CLI owns which checkpoint is read and how it is labelled (#1223):
    `--label` makes it print the one `DAIMON BRIEFING (checkpoint: ...)` line
    for the checkpoint it actually rendered, fallback included. A hook prints
    what comes back and decides nothing. A `daimon` older than the flag
    rejects it with argparse's exit 2, so retry without the newest flag first
    (keeping `--auto`), then plain: a briefing must never die over
    instrumentation. An old CLI prints no label and the hook invents none."""
    base = [cli, "brief"]
    attempts = [base + (["--auto"] if auto else []) + ["--label"]]
    if auto:
        attempts.append(base + ["--auto"])
    attempts.append(base)
    env = project_env(cwd, host)
    proc = None
    for argv in attempts:
        proc = subprocess.run(argv, capture_output=True, text=True,
                              timeout=timeout, env=env)
        if proc.returncode != 2:
            break
    return proc


# The sentence `daimon brief` prints when there is no checkpoint to brief. It
# is an instruction for a person at a terminal, never something to inject.
NOTHING_TO_BRIEF = "No checkpoint yet \u2014 nothing to brief."


def injectable(stdout: str) -> str:
    """What a briefing hook prints from `daimon brief`'s stdout: "" when there
    is nothing to say.

    The CLI's own pointer sentence is dropped wherever it sits (a `--team`
    block can follow it), but a note printed ABOVE it is kept: a folder no
    bucket is bound to has no checkpoint to brief and exactly one thing worth
    saying (the unbound notice). The old test, "the text starts with the
    pointer", read that case as silence, because the notice comes first. A
    line that merely starts alike is body and stays."""
    kept: list[str] = []
    for line in stdout.strip().splitlines():
        if line.startswith(NOTHING_TO_BRIEF):
            continue
        if not line.strip() and (not kept or not kept[-1].strip()):
            continue  # no doubled blank line where the pointer was
        kept.append(line)
    return "\n".join(kept).strip()


def project_env(cwd, host=None, **extra):
    """Child env with code-owned project/host capture hints when known.

    `extra` (#1036) is a flat set of additional overrides a caller wants in
    the child env, on top of cwd/host — e.g. DAIMON_MCP_TOOL_AVAILABLE="1"
    when a hook was invoked with the flag that says its host lists the MCP
    server. One accessor for every "add this to the child's environment"
    need, so a caller cannot get it half right by hand-building a dict
    that copies os.environ differently than this function does."""
    if not cwd and not host and not extra:
        return None
    env = dict(os.environ)
    if cwd:
        env["DAIMON_PROJECT_DIR"] = cwd
    if host:
        env["DAIMON_CAPTURE_HOST"] = host
    env.update(extra)
    return env


def log(line: str) -> None:
    """Append a UTC-timestamped line to serialize.log. Never raises — logging
    must not break a hook. The caller supplies the host tag as part of `line`.

    The directory is resolved per call through log_dir(), the same way the
    CLI resolves the ledger it reads (#1234): a spawn line written anywhere
    else is a session `daimon status` reports as started and never finished."""
    try:
        logs = log_dir()
        logs.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with (logs / "serialize.log").open("a", encoding="utf-8") as f:
            f.write(f"{stamp} {line}\n")
    except OSError:
        pass


def spawn_heal(cli, cwd) -> None:
    """Fire a one-shot self-heal of the most recent FAILED serialize, DETACHED so
    it adds ~0 latency and never blocks the session (#26). Fail-open: a heal that
    can't start must not disturb the briefing. The child routes by the failed
    session's OWN project (recovered from serialize.log), NOT this cwd —
    DAIMON_PROJECT_DIR is forwarded only so heal honors log/checkpoint overrides."""
    if cli is None:
        return
    try:
        subprocess.Popen(
            [cli, "heal"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,  # survive the exiting parent
            env=project_env(cwd),
        )
    except OSError:
        pass


def team_dir() -> Path:
    """Mirror of daimon_briefing.config.team_dir, same rule as checkpoint_dir."""
    raw = _config_get("DAIMON_TEAM_DIR")
    return Path(raw).expanduser() if raw else home_sub("team")


def has_team_remote() -> bool:
    """Cheap gate for the opportunistic team sync (#113): any team-dir entry
    that looks like a sidecar clone (has a .git). Pure dir scan — no git, no
    package import — so the check costs ~nothing when the team feature is
    unused. Never raises."""
    try:
        return any(
            p.is_dir() and p.name != "local" and (p / ".git").exists()
            for p in team_dir().iterdir()
        )
    except OSError:
        return False


def spawn_team_sync(cli, cwd) -> None:
    """Fire `daimon team sync` DETACHED at SessionStart (#113), mirroring
    spawn_heal: ~0 latency, NEVER blocks the briefing, fail-open. Gated on
    has_team_remote() so machines that never ran `daimon team init` pay only
    a directory scan."""
    if cli is None or not has_team_remote():
        return
    try:
        subprocess.Popen(
            [cli, "team", "sync"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,  # survive the exiting parent
            env=project_env(cwd),
        )
    except OSError:
        pass


_ORPHAN_MAX_AGE_SECONDS = 14 * 24 * 3600  # 14 days — bounds the sweep's directory scan

# Duplicated from daimon_briefing.ledger's _RESULT_ERR_RE / _HEAL_TRANSCRIPT_RE /
# _LEDGER_OK_RE (this module is stdlib-only and cannot import the package — see
# module docstring). Keep in sync with ledger.py if those line shapes change.
_LOG_RESULT_OK_RE = re.compile(r"^wrote checkpoint: (.+?) \(took \d+s\)")
_LOG_RESULT_ERR_RE = re.compile(r"^error: .*?(?: after (\d+)s)?$")
_LOG_ERR_TRANSCRIPT_RE = re.compile(r"\(transcript: (.+?)\)(?: after \d+s|$)")
# A refused admission (#1132 PR 10b) names its session in a group BEFORE the
# transcript group, which is how a Kimi refusal (transcript stem always `wire`)
# lands on the real session. Mirrors ledger._ERR_SESSION_RE; the prefix mirrors
# jsonl.ADMISSION_PREFIX and a test pins both.
_LOG_ERR_SESSION_RE = re.compile(r"\(session: (.+?)\)(?= \(transcript: )")
_ADMISSION_PREFIX = "error: admission refused: "


def hung_after_seconds() -> int:
    """Age (seconds) past which a serialize heartbeat is treated as hung or
    killed rather than still-running. A second copy of
    daimon_briefing.config.hung_after_seconds(), because hooks cannot import
    the package; tests lock the two to behavioral equality.

    Reads the PROCESS env only. The package form also consults ~/.daimon/env,
    so a DAIMON_HUNG_AFTER set only in that file is invisible here. That is a
    tolerable boundary for a THRESHOLD: a disagreement costs at most a
    delayed or an extra sweep, never a lost transcript. It is not tolerable
    for a PATH, which is why log_dir() and crash_log_path() reproduce the
    package accessor exactly, env file included: a writer and a reader that
    disagree on where the ledger is never notice, they just stop seeing each
    other (#605, #1234)."""
    try:
        return int(os.environ.get("DAIMON_HUNG_AFTER") or "1800")
    except ValueError:
        return 1800


def _in_flight_stems() -> set:
    """Transcript stems (session ids) with a LIVE serialize right now (#545).

    A serialize stamps a heartbeat named for its session (ledger.touch_heartbeat)
    and only writes its checkpoint at the very end, so between those two moments
    the transcript looks exactly like a never-captured orphan: no checkpoint on
    disk, nothing in the failure ledger. sweep_orphans then spawned a SECOND
    full serialize of the same transcript, and whichever finished last
    overwrote the other — last-writer-wins, uncorrelated with quality (field
    case: the surviving checkpoint had 28 decisions against the discarded
    one's 32).

    sweep_orphans' own idempotency argument does not cover this: the #185
    identical-bytes guard compares against an EXISTING checkpoint, and an
    unfinished serialize has not written one yet, so the guard cannot fire.

    A STALE stamp is deliberately not in-flight — that is a crashed serialize
    and heal's territory, and treating it as live would make the transcript
    permanently unsweepable, strictly worse than the double-spawn this
    prevents. Same liveness bar as briefing.pending_serialize_note, but keyed
    per-session (the stamp's filename) rather than per-project (its content),
    so a live serialize for one session never starves an orphaned sibling.

    Fails open to an empty set on any read error, matching
    _failed_session_stems: a missing heartbeat dir must never block the
    genuine #185/#188 recovery sweep."""
    stems = set()
    try:
        ceiling = hung_after_seconds()
        now = time.time()
        for p in (log_dir() / "heartbeats").iterdir():
            try:
                if now - p.stat().st_mtime <= ceiling:
                    stems.add(p.name)
            except OSError:
                continue
    except OSError:
        return set()
    return stems


def _serialize_in_flight(transcript_path, session_id=None) -> bool:
    """True when a LIVE serialize is already running for this transcript
    (#813). Fails OPEN — an unreadable heartbeat dir must never block a
    genuine capture, which is the same direction `_in_flight_stems` takes.

    `session_id` overrides the stem for a host whose transcripts are not named
    for their session (#988: every Kimi Code transcript on the machine is
    called `wire.jsonl`, so the stem is a CONSTANT and this guard would report
    every Kimi session as in flight while any one of them was running). It is
    correct only because the same id rides the spawn as `--session`, so the
    heartbeat the guard reads is stamped with exactly this string. Passing an
    id here WITHOUT passing it to the CLI would rebuild the no-op that scar
    0061 records."""
    try:
        key = str(session_id).strip() if session_id else Path(transcript_path).stem
        return key in _in_flight_stems()
    except Exception:  # noqa: BLE001 — a broken guard must not cost a capture
        return False


# ---- #988: Kimi Code ----
#
# Kimi is the first adapted host that hands a hook a session id and NO
# transcript path, and exposes no session id in the environment either. The
# payload is the only source, and the path has to be resolved from it.


def kimi_home(home=None, env=None) -> Path:
    """Kimi's config directory: `KIMI_CODE_HOME` when set, else `~/.kimi-code`.

    Kept in sync with daimon_briefing.kimi_hooks.config_home — the hooks are
    standalone and cannot import the package. `home` is the base for the
    default, injectable so a test never reaches a real `~/.kimi-code`; the env
    override still wins over it, exactly as it does in the installer.
    """
    source = os.environ if env is None else env
    override = str(source.get("KIMI_CODE_HOME") or "").strip()
    if override:
        return Path(override).expanduser()
    return (Path(home) if home is not None else Path.home()) / ".kimi-code"


def kimi_transcript(session_id, home=None, env=None):
    """The `wire.jsonl` for `session_id`, or None when nothing resolves.

    Measured layout (0.42.0, 2026-09-09):
        <kimi home>/sessions/wd_<dirname>_<12hex>/<session_id>/agents/main/wire.jsonl
    The payload's `session_id` IS the session directory name; the workspace
    directory above it carries a hash daimon cannot predict, hence the glob.

    The id lands in a filesystem path AND inside a glob pattern, so it is
    checked for both before use. Nothing in the measured payloads suggests a
    hostile id, and that is exactly the assumption worth enforcing rather than
    trusting: a single path segment, no separators, no traversal, and no glob
    metacharacters, since an id of `*` would otherwise resolve whichever real
    session sorts first and serialize a stranger's transcript under it.

    Subagents get sibling `agents/<id>/` directories. This resolves `main`
    only; merging a subagent's own reasoning into the parent's checkpoint is a
    question for a real multi-agent session, not an assumption (see the
    transcript.py note).
    """
    sid = str(session_id or "").strip()
    if not sid or sid in (".", "..") or any(c in sid for c in "/\\*?[]"):
        return None
    root = kimi_home(home, env)
    try:
        matches = sorted(root.glob(f"sessions/*/{sid}/agents/main/wire.jsonl"))
    except OSError:
        return None
    return matches[0] if matches else None


def kimi_prompt_text(prompt) -> str:
    """Kimi's `prompt` payload field flattened to plain text.

    Every other host sends a string; Kimi sends a LIST of content parts. Handed
    to `recall-inject` unflattened it would arrive as a Python repr and every
    match would be against punctuation. A bare string is passed through so a
    later host version that simplifies the field keeps working.
    """
    if isinstance(prompt, str):
        return prompt
    if not isinstance(prompt, list):
        return ""
    parts = [p.get("text", "") for p in prompt
             if isinstance(p, dict) and p.get("type") == "text"]
    return "\n".join(t for t in parts if t)


def _parent_argv(pid) -> list:
    """argv of `pid` as best the platform exposes it, [] when unreadable.

    Linux keeps the real argv bytes in /proc; every other platform daimon
    ships on falls back to `ps`, which renders argv as one space-joined
    string. Joining only ever SPLITS a value that contains spaces, so it can
    invent tokens but can never hide one: an exact-flag check stays sound."""
    proc = Path(f"/proc/{pid}/cmdline")
    try:
        if proc.exists():
            raw = proc.read_bytes()
            return [t.decode("utf-8", "replace") for t in raw.split(b"\0") if t]
    except OSError:
        pass
    try:
        out = subprocess.run(["ps", "-ww", "-o", "command=", "-p", str(pid)],
                             capture_output=True, text=True, timeout=2)
    except (subprocess.TimeoutExpired, OSError):
        return []
    line = out.stdout.strip()
    return line.split() if line else []


def kimi_print_mode(argv=None) -> bool:
    """True when the host process runs a print-mode invocation (`kimi -p`).

    Measured on 0.42.0: UserPromptSubmit fires in print mode too, and the host
    both injects whatever the hook prints into the one-shot call's context and
    echoes it to stdout — so the full briefing lands inside a one-shot CLI
    answer, and daimon's own serializer backend (which shells out to `kimi -p`)
    reads the dump as part of the response (#999). The capture hooks still run
    there (Stop is the ONLY capture path in print mode, since SessionEnd never
    fires), so suppressing this event loses nothing.

    Two guards keep this from misfiring. First, the parent argv must name the
    host binary: `-p` is a common flag on other tools (pytest's
    `-p no:cacheprovider` is the measured case — running the hook under a
    test runner would otherwise silence the briefing), so a bare flag match
    is not enough. Any argv token may be the name, because a `#!` script
    parent shows its INTERPRETER as argv[0] under `ps`, pushing the script
    path into a later token; only the basename is compared, so the flag's
    own value cannot impersonate the binary unless it IS the binary.
    Second, only exact flag tokens count: `ps` output is space-joined, and
    an inexact match would fire on an unrelated argument. An unreadable
    parent argv, or a parent that never names the host binary, yields False:
    this hook is the ONLY channel into the model on this host, so a
    detection miss must not silently disable the briefing — the failure
    being fixed is noise, not silence.
    """
    if argv is None:
        argv = _parent_argv(os.getppid())
    if not argv:
        return False
    if not any(Path(str(t)).name.lower().removesuffix(".exe") == "kimi"
               for t in argv):
        return False
    return any(t in ("-p", "--prompt") or t.startswith("--prompt=")
               for t in argv)



def _transcript_session_key(raw_path) -> str:
    """Session identifier implied by a transcript path in `serialize.log`.

    Antigravity names every transcript `transcript.jsonl` under
    `.../brain/<conversationId>/.system_generated/logs/`, and Kimi names every
    transcript `wire.jsonl` under `.../<sessionId>/agents/<agent>/`, so the
    enclosing session directory is the session key rather than the stem."""
    path = Path(raw_path)
    if (
        path.name in ("transcript.jsonl", "transcript_full.jsonl")
        and len(path.parents) > 2
        and path.parent.name == "logs"
        and path.parent.parent.name == ".system_generated"
    ):
        return path.parents[2].name
    if (
        path.name == "wire.jsonl"
        and len(path.parents) > 3
        and path.parents[1].name == "agents"
    ):
        return path.parents[2].name
    return path.stem


def _failed_session_stems() -> set:
    """Transcript stems (session ids) whose LATEST serialize.log outcome is a
    recorded failure — a lightweight, read-only echo of
    daimon_briefing.ledger._session_ledger's error/success fold, scoped to just
    what sweep_orphans needs (#299): a transcript that was ATTEMPTED and FAILED
    belongs to `heal` (already capped at one retry, #15/#26), not to this sweep,
    which owns only the never-attempted case (#185/#188). A later success for
    the same stem clears the failure, matching the ledger's own fold.

    The lines read are the window the ledger reads: `serialize_log_window`,
    loaded from beside this file, bounds them in bytes from a line start, so
    a failure stays known for as long as its line is in that window and not
    for a count of lines that other sessions can push it out of.

    Fails open to an empty set on any read/parse error, or when the install
    lacks the window module, so a broken or missing ledger never blocks the
    genuine #185/#188 recovery sweep — it just leaves the sweep unable to tell
    'failed' from 'never attempted', which is exactly today's behavior without
    this check."""
    try:
        text, _cut = _serialize_log_window().read(log_dir() / "serialize.log")
        state = {}
        for line in text.splitlines():
            line = line.strip()
            m = _LOG_RESULT_OK_RE.match(line)
            if m:
                state[Path(m.group(1)).stem] = "success"
                continue
            if _LOG_RESULT_ERR_RE.match(line):
                tm = _LOG_ERR_TRANSCRIPT_RE.search(line)
                if tm:
                    state[_transcript_session_key(tm.group(1))] = "error"
                    sm = _LOG_ERR_SESSION_RE.search(line)
                    if sm:
                        state[sm.group(1)] = "error"
        return {stem for stem, outcome in state.items() if outcome == "error"}
    except Exception:  # noqa: BLE001 — fail-open, see docstring
        return set()


def _sibling_module(filename, alias):
    """A shared stdlib module loaded from beside this file by location (a
    standalone hook cannot import the package), or None when the install
    lacks it or it fails to load."""
    try:
        import importlib.util
        path = Path(__file__).resolve().parent / filename
        spec = importlib.util.spec_from_file_location(alias, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:  # noqa: BLE001 - fail open, callers handle None
        return None


_DAIMON_HOME: list = []


def home_sub(name: str) -> Path:
    """`<daimon home>/<name>`, the one place this library learns where the
    home is: the shared `daimon_home` module, loaded from beside this file
    (#1495). Resolved per call; the module itself reads DAIMON_HOME each time.

    Raises OSError when the home cannot be named: a relative DAIMON_HOME
    (the module refuses it) or an install without `daimon_home.py`. OSError,
    not the module's own ValueError, because every hook seam already treats
    "that directory cannot be reached" as OSError and fails open on it, and
    because a hook must never fall back to a DIFFERENT home to keep working:
    that would write one instance's state into another's."""
    if not _DAIMON_HOME:
        _DAIMON_HOME.append(_sibling_module("daimon_home.py", "_daimon_home"))
    module = _DAIMON_HOME[0]
    if module is None:
        raise OSError("daimon_home.py is missing from this install")
    try:
        return module.sub(name)
    except ValueError as exc:
        raise OSError(str(exc)) from exc


_SESSION_TRANSCRIPT: list = []


def _session_transcript():
    """The shared `session_transcript` module (#1362), loaded from beside this
    file, or None when the install lacks it. None means "host unverified":
    the sweep then behaves exactly as it did before the module existed.
    Cached."""
    if not _SESSION_TRANSCRIPT:
        _SESSION_TRANSCRIPT.append(_sibling_module(
            "session_transcript.py", "_daimon_session_transcript"))
    return _SESSION_TRANSCRIPT[0]


_SERIALIZE_LOG_WINDOW: list = []


def _serialize_log_window():
    """The shared `serialize_log_window` module, the one definition of the
    part of serialize.log that is read. Cached. Without it there is no window
    to read, so this raises and `_failed_session_stems` fails open; the hook
    never defines a window of its own."""
    if not _SERIALIZE_LOG_WINDOW:
        _SERIALIZE_LOG_WINDOW.append(_sibling_module(
            "serialize_log_window.py", "_daimon_serialize_log_window"))
    module = _SERIALIZE_LOG_WINDOW[0]
    if module is None:
        raise ImportError("serialize_log_window.py is missing from this install")
    return module


_ANTIGRAVITY_PROJECT_LOG_RE = re.compile(
    r"^\S+ antigravity-stop: (?:spawned|skipped) serialize for (\S+) "
    r".*?\(project: (.+?)\)(?: \(transcript: |$)"
)


def _antigravity_has_person_turn(path: Path) -> bool:
    """True when an Antigravity transcript carries at least one USER_EXPLICIT
    turn (subagent trajectories open with SYSTEM_MESSAGE and have none)."""
    saw_step = False
    try:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    obj = json.loads(stripped)
                except json.JSONDecodeError:
                    continue
                if not isinstance(obj, dict):
                    continue
                if "step_index" in obj:
                    saw_step = True
                    if obj.get("source") == "USER_EXPLICIT":
                        return True
    except (OSError, UnicodeDecodeError):
        return False
    return not saw_step


def _antigravity_session_projects(brain_root: Path) -> tuple[dict[str, set[str]], set[str]]:
    """Return `(projects_by_sid, subagent_sids)` from `serialize.log` and, when
    present alongside `brain_root`, Antigravity's `conversation_summaries.db`.

    Antigravity stores all workspaces' transcripts under one `brain/` directory
    without a `cwd` field inside `transcript.jsonl`, so consulting the host's
    summary table and prior Stop log lines keeps the catch-up sweep from filing
    another workspace's session under `cwd`."""
    projects: dict[str, set[str]] = {}
    subagents: set[str] = set()
    try:
        text, _cut = _serialize_log_window().read(log_dir() / "serialize.log")
        for line in text.splitlines():
            m = _ANTIGRAVITY_PROJECT_LOG_RE.match(line.strip())
            if m and m.group(2) != "?":
                projects.setdefault(m.group(1), set()).add(
                    os.path.realpath(m.group(2))
                )
    except Exception:  # noqa: BLE001 — fail open when log window is unavailable
        pass

    db_path = brain_root.parent / "conversation_summaries.db"
    if db_path.is_file():
        try:
            import sqlite3
            import urllib.parse

            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1.0)
            try:
                rows = conn.execute(
                    "SELECT conversation_id, workspace_uris, parent_conversation_id "
                    "FROM conversation_summaries"
                ).fetchall()
            finally:
                conn.close()
            for cid, raw_uris, parent_id in rows:
                sid = str(cid or "").strip()
                if not sid:
                    continue
                if str(parent_id or "").strip():
                    subagents.add(sid)
                    continue
                uris = json.loads(raw_uris) if isinstance(raw_uris, str) else []
                if isinstance(uris, list):
                    for uri in uris:
                        if isinstance(uri, str) and uri.startswith("file://"):
                            local = urllib.parse.unquote(uri[len("file://"):])
                            if local:
                                projects.setdefault(sid, set()).add(
                                    os.path.realpath(local)
                                )
        except Exception:  # noqa: BLE001 — never fail the sweep on host DB drift
            pass
    return projects, subagents


def _sweep_antigravity_orphans(
    cli: str,
    cwd: str,
    session_id: str,
    current: Path,
) -> None:
    """Antigravity sibling scan across `<app_data_dir>/brain/*/.system_generated/logs/transcript.jsonl`.

    Every workspace shares one `brain/` directory and the transcripts carry no
    project, so the invariant is: capture a session only when it can be
    positively attributed to `cwd` (a Stop log line or a summaries row names
    `cwd` as its project). An unknown project, or an empty `cwd`, skips the
    session (fail closed) rather than filing it under the project open now."""
    if (
        len(current.parents) < 4
        or current.parent.name != "logs"
        or current.parent.parent.name != ".system_generated"
    ):
        return
    brain_root = current.parents[3]
    if not brain_root.is_dir():
        return
    cutoff = time.time() - _ORPHAN_MAX_AGE_SECONDS
    ckpt_dir = checkpoint_dir()
    failed_stems = _failed_session_stems()
    in_flight_stems = _in_flight_stems()
    known_projects, subagents = _antigravity_session_projects(brain_root)
    real_cwd = os.path.realpath(cwd) if cwd else ""

    by_sid: dict[str, Path] = {}
    for candidate in sorted(
        brain_root.glob("*/.system_generated/logs/transcript*.jsonl")
    ):
        if candidate.name not in ("transcript_full.jsonl", "transcript.jsonl"):
            continue
        cand_sid = candidate.parents[2].name
        prev = by_sid.get(cand_sid)
        if prev is None or candidate.name == "transcript_full.jsonl":
            by_sid[cand_sid] = candidate

    candidates = []
    for cand_sid, candidate in by_sid.items():
        if cand_sid == session_id or candidate == current or cand_sid in subagents:
            continue
        if not real_cwd or real_cwd not in known_projects.get(cand_sid, ()):
            continue
        try:
            mtime = candidate.stat().st_mtime
        except OSError:
            continue
        if mtime < cutoff:
            continue
        if cand_sid in failed_stems or cand_sid in in_flight_stems:
            continue
        ckpt_path = ckpt_dir / f"{cand_sid}.json"
        try:
            if ckpt_path.stat().st_mtime >= mtime:
                continue
        except OSError:
            pass
        candidates.append((mtime, cand_sid, candidate))

    for _mtime, best_sid, best_path in sorted(candidates, key=lambda c: -c[0]):
        if not _antigravity_has_person_turn(best_path):
            continue
        if spawn_serialize(
            cli,
            str(best_path),
            project_env(cwd, "antigravity"),
            session_id=best_sid,
        ) is False:
            return
        log(
            f"session-start: spawned serialize for {best_sid} "
            f"(reason: catch-up-orphan, project: {cwd or '?'}) "
            f"(transcript: {best_path})"
        )
        return


def sweep_orphans(cli, cwd, session_id, transcript_path, host=None) -> None:
    """Catch-up sweep for a transcript that was never captured because the
    host's own end-of-session capture path silently missed it. Two callers,
    same shared logic (host-agnostic by design — nothing below is Claude- or
    Codex-specific):

    - Claude Code (#185): resuming a dead session forks it into a NEW session
      id with its own transcript file, but the host can fail to fire
      SessionEnd for that fork (e.g. the IDE window is killed again before a
      clean exit) — there is then nothing daimon can hook at ITS end.
    - Codex (#188): the Stop hook throttles serialize per session
      (`DAIMON_CODEX_MIN_SERIALIZE_INTERVAL`), so a session whose final
      activity lands inside the throttle window and never resumes is never
      serialized again.

    Either way, recovery has to happen here, at the NEXT session's start,
    instead of at the missed end-of-session event.

    Scans the directory the CURRENT session's own transcript lives in (its
    siblings are every other session ever run against this project) for the
    most recently modified transcript that looks uncaptured: no checkpoint on
    disk for it at all, or a checkpoint OLDER than the transcript (written
    before the session actually ended) — EXCLUDING any candidate the ledger
    already shows as attempted-and-failed (#299, via _failed_session_stems):
    that transcript is heal's territory now (capped at one retry, #15/#26),
    not an un-attempted orphan, so the sweep must not re-spawn it every
    session start for up to 14 days. Spawns AT MOST ONE detached serialize per
    session start — the newest remaining candidate — the exact same way
    `daimon-session-end.py` does.

    Idempotent by construction, so the mtime heuristic alone is enough: the
    spawned serialize hits the #185 identical-bytes guard and no-ops if the
    transcript actually WAS captured, and the existing too-short skip handles
    noise/tiny files. Fail-open — this must run AFTER briefing emission and
    never affect it, so every error here is swallowed, at most logged.

    `host` (#1362) names the host whose folder this is (`claude-code` or
    `codex`, the two callers). With it, a file that is provably not one of
    that host's session transcripts (`session_transcript.not_a_transcript`:
    name and rows both) is never a candidate; the next newest is tried. None,
    or a module missing from the install, keeps every `.jsonl` a candidate."""
    if cli is None or not transcript_path:
        return
    try:
        current = Path(transcript_path)
        if host == "antigravity":
            _sweep_antigravity_orphans(cli, cwd, session_id, current)
            return
        directory = current.parent
        if not directory.is_dir():
            return
        cutoff = time.time() - _ORPHAN_MAX_AGE_SECONDS
        ckpt_dir = checkpoint_dir()
        failed_stems = _failed_session_stems()
        in_flight_stems = _in_flight_stems()
        shape = _session_transcript() if host else None
        candidates = []
        for candidate in directory.glob("*.jsonl"):
            if candidate.stem == session_id or candidate == current:
                continue  # never sweep the session that is starting right now
            try:
                mtime = candidate.stat().st_mtime
            except OSError:
                continue
            if mtime < cutoff:
                continue  # outside the bounded scan window
            if candidate.stem in failed_stems:
                continue  # attempted and failed -> heal's job, not an orphan (#299)
            if candidate.stem in in_flight_stems:
                continue  # serialize RUNNING right now -> not an orphan yet (#545)
            ckpt_path = ckpt_dir / f"{candidate.stem}.json"
            try:
                if ckpt_path.stat().st_mtime >= mtime:
                    continue  # already captured at/after this transcript's mtime
            except OSError:
                pass  # no checkpoint on disk at all -> orphan candidate
            candidates.append((mtime, candidate))
        best_path = None
        # Newest first, stable on ties; the shape probe runs only until the
        # first real candidate, so a folder of transcripts costs one read.
        for _mtime, candidate in sorted(candidates, key=lambda c: -c[0]):
            if shape is not None and shape.not_a_transcript(candidate, host):
                continue  # another tool's log in the host's folder (#1362)
            best_path = candidate
            break
        if best_path is None:
            return
        spawn_serialize(cli, str(best_path), project_env(cwd))
        # Ledger-shaped spawn line: ledger._SPAWN_RE already lists the
        # `session-start:` prefix (for the #26 retry marker), and the `spawned`
        # verb keeps this distinct from that one-retry-ever marker. Being a
        # first-class ledger citizen means a catch-up child that hangs or
        # crashes past the ceiling surfaces in `daimon status`, and — thanks
        # to the trailing (transcript: ...) group (#28), same shape as
        # daimon-session-end.py's spawn line — stays healable instead of
        # invisible. The child's own result line (wrote checkpoint / skipped /
        # error) resolves the pair exactly like a session-end spawn.
        log(
            f"session-start: spawned serialize for {best_path.stem} "
            f"(reason: catch-up-orphan, project: {cwd or '?'}) "
            f"(transcript: {best_path})"
        )
    except Exception as exc:  # noqa: BLE001 — the sweep must never break the briefing
        log(f"session-start: catch-up sweep failed ({type(exc).__name__}: {exc})")


def _env_file_path() -> Path:
    """Mirror of daimon_briefing.config._env_file_path."""
    raw = os.environ.get("DAIMON_ENV_FILE")
    return Path(raw).expanduser() if raw else home_sub("env")


def _env_file_values() -> dict:
    """Mirror of daimon_briefing.config._file_values — KEY=VALUE lines, with
    the `export ` prefix, surrounding quotes, blank lines and `#` comments
    tolerated. Copied rather than imported because hooks run standalone and
    cannot import the package; config.py is the CANONICAL form and this copy
    must follow it line-form for line-form. A behavioral-equality test over
    a probe table of line shapes guards the drift."""
    try:
        text = _env_file_path().read_text(encoding="utf-8")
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


def _config_get(name: str) -> str:
    """Mirror of daimon_briefing.config._get: process env WINS, env file is
    the fallback. Present-but-empty in the process env is a value, so it
    shadows the file exactly as it does on the package side (scar 0036 in
    reverse — the file is consulted more often than anyone expects)."""
    val = os.environ.get(name)
    if val is not None:
        return val
    return _env_file_values().get(name) or ""


def _config_flag(name: str) -> bool:
    """Mirror of daimon_briefing.config._flag. Same four words, so an operator
    who learned `DAIMON_DISABLE=true` does not discover that this one alone
    insists on `1`."""
    return _config_get(name).strip() in ("1", "true", "yes", "on")


def log_dir() -> Path:
    """The log directory, resolved the way the CLI resolves it.

    Everything under it is shared with the package side. serialize-crash.log
    is inside the deletion contract (#605): `daimon forget` purges it through
    config.log_dir(). serialize.log and heartbeats/ are read by `daimon
    status`, `daimon heal` and the ledger fold through the same accessor,
    while the hooks write the spawn line and read both back for the catch-up
    sweep and the in-flight guard. A path resolved any other way here splits
    a writer from its reader SILENTLY: the purge reports a clean zero on an
    empty directory, and `status` lists a session as spawned and never
    finished because its result line landed in the other ledger (#607 one
    directory over; #1234 for serialize.log, where every such phantom came
    from a host or test run with DAIMON_LOG_DIR redirected).

    So this reproduces config.log_dir() EXACTLY, including the parts that
    look like bugs (scar 0043): no strip (config does not strip, so "   " is
    a relative directory named three spaces and the writer must agree), and
    the env-file fallback, which is the channel a GUI-launched host actually
    uses, since shell exports never reach it. Resolved per call, like
    config's, so a moved HOME cannot split the two. There is deliberately no
    module-level constant: a value computed at import is a second answer to
    "where", frozen at whatever env the import saw, and a new site reaching
    for it would reopen the split. Tests lock this to config.log_dir() over
    a probe table of process-env values and env-file line forms."""
    raw = _config_get("DAIMON_LOG_DIR")
    if raw:
        return Path(raw).expanduser()
    return home_sub("logs")


def windsurf_state_dir() -> Path:
    """Mirror of daimon_briefing.config.windsurf_state_dir: where the Windsurf
    adapter keeps its raw transcripts and stamps, and where `daimon forget`
    purges them (#607). No strip, env-file fallback, like every accessor here
    (scar 0043); the hook used to read the process env alone and strip it."""
    raw = _config_get("DAIMON_WINDSURF_DIR")
    return Path(raw).expanduser() if raw else home_sub("windsurf")


def state_dir(host: str) -> Path:
    """A host adapter's own stamp directory under the daimon home
    (`<home>/kimi`, `<home>/codex`). No variable of its own; resolved per call
    so a moved home cannot leave a module constant behind."""
    return home_sub(host)


def crash_log_path() -> Path:
    """The crash sink, under log_dir() like everything else the hooks write.
    Derived rather than resolved a second time, so the writer and the
    deleter (#605) can only ever disagree if log_dir() itself drifts."""
    return log_dir() / "serialize-crash.log"


def trim_crash_log(path) -> None:
    """Cap the crash sink at CRASH_LOG_MAX_BYTES, keeping its last
    CRASH_LOG_KEEP_BYTES (#605). Called at the spawn seams — the only moments
    daimon touches this file — so the bound costs no separate reaper.

    Rewritten IN PLACE rather than through a temp-and-rename: the file is an
    open append target for any child still running, and replacing the inode
    would send those writes to a file nobody reads. The cut lands mid-line;
    harmless, because _crash_log_info anchors on the `--- crash ` header and
    ignores everything before the last one.

    Accepted, deliberately: in place means unlocked, so a crash written by a
    concurrent child between the read() and the truncate() is cut away. That
    is diagnostics loss, bounded to the rare overlap of a spawn with another
    child's death throes, and the alternative (a lock in a fail-open hook
    seam, or the inode swap above) costs more than the traceback is worth.
    llm._log_backend_stderr made the same call for backend-stderr.log.

    Best-effort and silent: the log is diagnostics, a capture is the product,
    and a trim that raises into a spawn seam would cost the capture."""
    try:
        size = path.stat().st_size
        if size <= CRASH_LOG_MAX_BYTES:
            return
        with path.open("r+b") as f:
            f.seek(size - CRASH_LOG_KEEP_BYTES)
            tail = f.read()
            f.seek(0)
            f.write(tail)
            f.truncate()
    except Exception:  # noqa: BLE001 — diagnostics must never block a spawn
        pass


def spawn_serialize(cli, transcript_path, env, session_id=None):
    """Spawn `daimon serialize <transcript>` DETACHED so the hook returns
    immediately (serialization is a 30s+ LLM call). Raises OSError on spawn
    failure so the caller can log its own host-tagged diagnostic.

    `session_id` (#988) forwards the host's real session id as `--session`,
    for a host whose transcript filename does not name its session. It is
    keyword-only in practice: no existing caller passes it, which matters
    because the suite replaces this function in roughly sixteen places with
    three-argument fakes (see scar 0062).

    Returns False when the spawn was SKIPPED because a serialize for this same
    transcript is already in flight (#813); any other return means it spawned.
    Callers must test `is False` and log a skip line instead of a spawn line —
    see the note on the sentinel below.

    The CLI logs its result lines to serialize.log first-class (FR #27), so we
    DON'T capture the child's stdout here — that double-logged results. stderr
    goes to a SEPARATE crash log to preserve uncaught tracebacks without
    duplicating the CLI's `error:` result lines in serialize.log.

    #813, the in-flight guard: #545 established that two serializes of one
    transcript are last-writer-wins and uncorrelated with quality, built
    `_in_flight_stems` for it, and wired it to `sweep_orphans` alone. The two
    Codex hook spawn paths never consulted it, so a `Stop` child still running
    when `SessionEnd` fires produced two full runs of the same transcript. The
    check belongs HERE, with the spawn, so every caller inherits it rather than
    each one having to remember.

    Keyed on the transcript STEM, never on a host payload's session id. The CLI
    derives its session id from the filename (`cli:233`, `session_id =
    path.stem`) and that is the name `ledger.touch_heartbeat` stamps, while a
    Codex payload's `session_id` is a different string entirely. Keying on the
    payload id would match no heartbeat ever and leave a guard that looks
    implemented and does nothing.

    Known narrowing, not a total fix: the child stamps its first heartbeat
    after interpreter start and its own preflight, so two spawns inside that
    startup window both see an empty set and both run. Stamping from the PARENT
    would close it and open something worse — a child that dies before its
    first touch would leave a stamp that blocks the session for the whole
    hung-after ceiling. The observed race is minutes wide; this narrows it to
    seconds, and `heal` remains the answer for the rest.
    """
    # Called with ONE argument unless there is a session id to widen it with.
    # The suite monkeypatches this seam with fixed-arity lambdas (`lambda _p:
    # False`), so an unconditional second argument raises TypeError inside the
    # spawn path in every one of them — the same fixed-arity fake trap scar
    # 0062 records one function up.
    in_flight = (_serialize_in_flight(transcript_path, session_id) if session_id
                 else _serialize_in_flight(transcript_path))
    if in_flight:
        return False
    crash = crash_log_path()
    crash.parent.mkdir(parents=True, exist_ok=True)
    trim_crash_log(crash)
    argv = [cli, "serialize", transcript_path]
    if session_id:
        argv += ["--session", str(session_id)]
    with crash.open("a", encoding="utf-8") as crashf:
        subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            # #939: a container host's only observable surface is the stream
            # its runtime captures, so a result line in serialize.log alone is
            # byte-identical to a dead feature. None inherits fd 1, which in a
            # container belongs to the runtime's log pipe and stays open for
            # the life of the container, so the DETACHED child still reaches
            # it. Off by default: on a terminal host this prints capture
            # results into the user's shell minutes after the session ended.
            # stdout rather than stderr because #194 made stderr the crash
            # surface; see the comment below and scar candidate
            # serialize-outcomes-must-not-mirror-to-stderr.
            stdout=None if _config_flag("DAIMON_LOG_STDOUT")
            else subprocess.DEVNULL,
            stderr=crashf,
            start_new_session=True,  # survive the exiting parent
            env=env,
        )
