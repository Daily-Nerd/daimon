"""The serialize.log ledger: append result/retry lines, parse them back, and
classify per-session outcomes.

Extracted verbatim from cli.py (#147) — this is the single subsystem behind
`daimon status` and `daimon heal`: writers (_append_serialize_log,
_append_retry_log), the line-format regexes, the last-of-each-kind tail view
(_parse_serialize_log), the per-session fold (_session_ledger), the lost-session
classifier (_outstanding_failures / _compute_outstanding), and the heal decision
(_heal_plan). Every regex here is a load-bearing contract with the lines the
hooks and _run_serialize write; change them together or not at all.

The stats fold over the same log lives here too (#162, second pure-move
slice): the every-line tally (_stats_capture) and the in-window spawn probe
(_spawns_in_window) with its stamp parser (_parse_stamp), so the
"new prefix -> update the parser" rule has a single home.
"""

import re
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

from . import (config, display, jsonl, provenance, serialize_log_window,
               session_transcript, store, transcript)


def _append_serialize_log(line: str) -> None:
    """Append a result line to serialize.log so manual/CLI serializes are
    visible to `status`, not only hook-spawned ones (FR #27). Best-effort:
    logging must never break a serialize."""
    try:
        log_dir = config.log_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        with (log_dir / "serialize.log").open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _append_transcript_notes(session_id: str, notes) -> None:
    """One `note for <session>: <code>` line per transcript note (#1178).
    The line matches no spawn or result pattern, so `status` and `heal` read
    straight past it; it is there so a capture that started without the
    context a compaction summarised is visible in the log. Every capture is
    its own run, so a re-serialize or a heal retry of the same file writes the
    line again."""
    for note in notes:
        _append_serialize_log(f"note for {session_id}: {note}")


def _append_retry_log(session_id: str, prior: str, project: str | None,
                      transcript: str) -> None:
    """Mark a #26 heal retry in serialize.log BEFORE re-serializing. The line is
    a TIMESTAMPED spawn-style marker (matching the hook spawn-line stamp format)
    so `status` surfaces it AND the dedup check can find it later — one retry per
    session, ever, BY DEFAULT. That cap deliberately survived the cache-buster
    era (#15): retries used to be pointless byte-identical replays against a
    caching gateway, so capping at one was strictly correct; the serializer now
    cache-busts both failure layers, so a second heal is no longer guaranteed
    to reproduce the first failure. The cap stays anyway — it bounds token burn
    on a permanently-bad transcript — but `daimon heal --force` is the explicit
    operator override past it (`_outstanding_failures`'s `force` param). This
    writer's format is unchanged either way: a forced retry appends the SAME
    marker shape, so a forced heal re-classifies as retry-exhausted again until
    the next --force. Best-effort: never break a heal.

    The marker opens an attempt, so it carries the same routing facts a hook's
    spawn line does, in the same groups (`project: <dir>` in the first parens,
    `(transcript: <path>)` last; an unknown project is `?`, as the hooks write
    it). Routing then never depends on one earlier spawn line staying inside
    a window the fold reads (#1213)."""
    try:
        log_dir = config.log_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with (log_dir / "serialize.log").open("a", encoding="utf-8") as f:
            f.write(f"{stamp} session-start: retry serialize for {session_id} "
                    f"(reason: heal-retry, project: {project or '?'}) "
                    f"(prior: {prior}) (transcript: {transcript})\n")
    except OSError:
        pass


# #1236: the spawn-line reason of an import attempt. `daimon import` writes it
# through write_import_marker, the fold reads it back as `reason`, and the
# classifier keeps any attempt carrying it away from heal.
IMPORT_REASON = "import"


def write_import_marker(session_id: str, project: str | None,
                        transcript: str) -> None:
    """Mark an import attempt in serialize.log BEFORE its serialize (#1236).

    The line is a timestamped spawn-style marker in the shape every hook
    spawn line and the heal retry marker share (`project` in the first
    parens, `(transcript: <path>)` last), so an import that is killed or
    hangs shows up in `daimon status` like any other attempt, and a resume
    can tell an attempted session from one never tried. The reason is what
    sets it apart: the classifier never hands an attempt with `reason:
    import` to heal. Resume belongs to `daimon import`, which re-reads its
    own plan; the one-retry heal that every session start spawns would
    otherwise spend a model call the user never bounded.

    Best-effort like the retry marker: an unwritable log never fails the
    import, it only loses the marker."""
    try:
        log_dir = config.log_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with (log_dir / "serialize.log").open("a", encoding="utf-8") as f:
            f.write(f"{stamp} import: started serialize for {session_id} "
                    f"(reason: {IMPORT_REASON}, project: {project or '?'}) "
                    f"(transcript: {transcript})\n")
    except OSError:
        pass


# #1314: the spawn-line reason of a serialize a host ran itself. The hook
# writes its own spawn line for the runs it spawns; a host that runs
# `daimon serialize --host <name>` has no hook, so the CLI writes the line.
# Unlike IMPORT_REASON nothing keeps the attempt away from heal: a failed
# host-run is healed like a failed session-end.
HOST_RUN_REASON = "host-run"

# The name a host gives itself on `--host`. It becomes the prefix of the spawn
# line, so it is a closed shape: nothing in it can fake another prefix, a
# group or a line break.
HOST_NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


def write_host_run_marker(host: str, session_id: str, project: str | None,
                          transcript: str) -> None:
    """Announce a host-run serialize in serialize.log BEFORE it does any work
    (#1314), in the same spawn-style shape every hook line shares (`project`
    in the first parens, `(transcript: <path>)` last) so status, hung
    detection and heal see it and heal can route a failure to the project.

    Best-effort like the other markers: an unwritable log never fails the
    serialize, it only loses the line."""
    try:
        log_dir = config.log_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with (log_dir / "serialize.log").open("a", encoding="utf-8") as f:
            f.write(f"{stamp} {host}: spawned serialize for {session_id} "
                    f"(reason: {HOST_RUN_REASON}, project: {project or '?'}) "
                    f"(transcript: {transcript})\n")
    except OSError:
        pass


# The reason of the final skip line a person writes with
# `daimon heal --dismiss`: it ends an outstanding entry no fact can end.
DISMISS_REASON = "dismissed by a person, heal will not retry it"
# The reasons of the two skips a capture door decides before it reads anything
# (#1494): one wording for the CLI door and the Hermes hook, one writer.
UNCHANGED_REASON = "transcript unchanged since checkpoint (hash match)"
DISABLED_REASON = "daimon disabled (DAIMON_DISABLE) \u2014 checkpoint not written"


# #1494: why a session was skipped, as a stable code a host can pin. The
# writer appends `[skip=<code>]` after the prose; _SKIP_CODE_RE reads it.
SKIP_CODES = ("too-short", "empty-transcript", "no-conversation",
              "not-a-transcript", "unchanged", "dismissed", "disabled")

# The prose each code has always been written with. A line from before the
# token existed has only this, so the reader resolves its code from here.
_SKIP_PROSE = (
    ("transcript too short", "too-short"),
    ("too short", "too-short"),
    ("empty-transcript:", "empty-transcript"),
    ("no-conversation:", "no-conversation"),
    ("not-a-transcript:", "not-a-transcript"),
    (UNCHANGED_REASON, "unchanged"),
    (DISMISS_REASON, "dismissed"),
    ("daimon disabled", "disabled"),
)


def skip_line(session_id: str, reason: str, code: str | None = None) -> str:
    """The final skip line: `skipped serialize for <id>: <reason>`. The fold
    reads it as the result `skipped` (`_LEDGER_SKIP_RE`): never outstanding,
    never retried. The one place the line is formatted, for every writer.

    `code` (#1494) is one of `SKIP_CODES`; it follows the prose as
    ` [skip=<code>]` so every reader of the prose sees what it always saw."""
    line = f"skipped serialize for {session_id}: {reason}"
    return f"{line} [skip={code}]" if code else line


def write_host_skip_line(host: str, session_id: str) -> None:
    """The refusal twin of the spawn line: a host-run found a live serialize
    for this session and did not start. Host-prefixed and timestamped like the
    hook's `skipped serialize ... (already in flight)` line, so it matches no
    result regex: it must not close the classification of the run that is
    still working. Best-effort."""
    try:
        log_dir = config.log_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with (log_dir / "serialize.log").open("a", encoding="utf-8") as f:
            f.write(f"{stamp} {host}: skipped serialize for {session_id} "
                    "(already in flight)\n")
    except OSError:
        pass


# The crash sink's cap and keep sizes. The hook library owns the originals
# (_daimon_hook_lib.CRASH_LOG_MAX_BYTES and CRASH_LOG_KEEP_BYTES, #605) and is
# stdlib-only by design, so the package cannot import it and the hooks cannot
# import this: a test pins the two pairs equal.
CRASH_LOG_MAX_BYTES = 262144
CRASH_LOG_KEEP_BYTES = 65536


def append_crash_record(entry: str) -> None:
    """Append one crash entry to `<log_dir>/serialize-crash.log`, trimming it
    first (#1314). A hook-spawned serialize gets this file as its stderr, so
    its crash lands there for free; a host-run has no such redirect, and this
    is the CLI doing it for itself. The trim is the hook's: keep the tail,
    rewrite in place, never raise. Best-effort: a crash record that fails to
    write must not replace the exception it was recording."""
    try:
        log_dir = config.log_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / "serialize-crash.log"
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        if size > CRASH_LOG_MAX_BYTES:
            with path.open("r+b") as f:
                f.seek(size - CRASH_LOG_KEEP_BYTES)
                tail = f.read()
                f.seek(0)
                f.write(tail)
                f.truncate()
        with path.open("a", encoding="utf-8") as f:
            f.write(entry)
    except OSError:
        pass


# Hook spawn line: `<iso-stamp> <hook>: spawned serialize for <id> (...)`,
# where <hook> is `session-end` (Claude), `codex-stop` (Codex), or
# `gemini-session-end` (Gemini — must be listed BEFORE a bare `session-end`
# would substring-match it; the alternation is exact so order only matters for
# readability). The #26 heal retry marker (`<iso> session-start: retry
# serialize for <id> (...)`) is also a spawn for status purposes, so both the
# host and the verb are alternations, and so is the #1236 import marker
# (`<iso> import: started serialize for <id> (...)`, write_import_marker).
# A new host adapter MUST add its prefix here or its serializes are invisible
# to status/hung detection/heal. There is no twin of this regex in
# hook/_daimon_hook_lib.py: the hook library writes spawn lines and reads
# only result lines (_failed_session_stems), so this is the one reader.
_SPAWN_RE = re.compile(
    r"^(\S+) (?:gemini-session-end|codex-session-end|kimi-session-end|"
    r"session-end|codex-stop|kimi-stop|antigravity-stop|"
    r"windsurf-cascade|"
    r"windsurf-finalizer|session-start|import|"
    # #1314: a host-run line names its host freely, so the name is a class and
    # the line must say it is a host-run. The lookahead keeps group 2 the id.
    r"[a-z0-9][a-z0-9-]{0,39}(?=: spawned serialize for \S+ "
    r"\(reason: host-run, project: )): "
    r"(?:spawned|retry|started) serialize for (\S+)"
)
# Child stdout/stderr land in the log RAW (no timestamp): the serialize
# success/error lines printed by _cmd_serialize above.
_RESULT_OK_RE = re.compile(r"^wrote checkpoint: .+ \(took (\d+)s\)")
_RESULT_ERR_RE = re.compile(r"^error: .*?(?: after (\d+)s)?$")
# #1440: a failure with a cause a host can act on says so right after the
# `error: ` prefix, as `[cause=auth] `. cause_prefix builds it and
# _CAUSE_RE reads it, so the grammar has one writer and one reader. Anything
# after the prefix is the text every existing reader already sees.
_CAUSE_RE = re.compile(r"^error: \[cause=([a-z-]+)\] ")
# #1494: the skip twin of the cause prefix. skip_line writes it, this reads it.
_SKIP_CODE_RE = re.compile(r" \[skip=([a-z-]+)\]$")


def _skip_code(line: str) -> str | None:
    """The code of a skip line: its token, else the code its prose has always
    meant (a line written before #1494), else None for prose nobody named."""
    m = _SKIP_CODE_RE.search(line)
    if m:
        return m.group(1)
    prose = line.partition(": ")[2]
    for needle, code in _SKIP_PROSE:
        if needle in prose:
            return code
    return None


def cause_prefix(cause) -> str:
    """The result-line token for a failure `cause` ("" for none)."""
    return f"[cause={cause}] " if cause else ""


def _format_age(seconds) -> str:
    """Coarse human age: 59 -> '59s', 61 -> '1m', 7200 -> '2h', 432000 -> '5d'."""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


def _parse_serialize_log(path, now) -> dict | None:
    """Last spawn and last result of serialize.log -> {spawn, result}, or None
    when there's no log. Reads the same window every fold reads.

    Lines from overlapping sessions interleave, so spawn and result are
    reported INDEPENDENTLY (last of each kind) — no pairing is attempted.
    """
    try:
        path.stat()  # a missing log is "no history", not an empty one
        text, _cut = serialize_log_window.read(path)
    except OSError:
        return None
    spawn = result = None
    for line in text.splitlines():
        line = line.strip()
        m = _SPAWN_RE.match(line)
        if m:
            spawn = {"session_id": m.group(2), "timestamp": m.group(1)}
            continue
        m = _RESULT_OK_RE.match(line)
        if m:
            result = {"outcome": "success", "duration_seconds": int(m.group(1)), "line": line}
            continue
        m = _RESULT_ERR_RE.match(line)
        if m:
            duration = int(m.group(1)) if m.group(1) else None
            result = {"outcome": "error", "duration_seconds": duration, "line": line}
    if spawn:
        try:
            ts = datetime.strptime(spawn["timestamp"], "%Y-%m-%dT%H:%M:%SZ")
            age = int(now - ts.replace(tzinfo=timezone.utc).timestamp())
            spawn["age_seconds"] = age
            spawn["age"] = _format_age(age)
        except ValueError:
            pass  # unexpected stamp format: report the spawn without an age
    return {"spawn": spawn, "result": result}


# ---- heal: opportunistic ONE-shot repair of the most recent FAILED serialize ----

# The transcript carried by an error result line (see _run_serialize):
# `error: <exc> (transcript: <path>) after <N>s` for serialize failures, or
# `error: <preflight msg> (transcript: <path>)` for pre-flight errors (#49) —
# the `after Ns` clause is optional so both attribute to their session. A
# pre-flight-failed session with its transcript on disk is healable: fixing
# the config (e.g. adding the API key) makes the retry succeed.
_HEAL_TRANSCRIPT_RE = re.compile(r"\(transcript: (.+?)\)(?: after \d+s|$)")

# #1132 PR 10b: a refused admission names the session it belongs to in a group
# that sits BEFORE the transcript group (the transcript regex swallows anything
# after the path): `... (session: <id>) (transcript: <path>) after Ns`. Printed
# only when the serialize was given `--session`, which is what lets a Kimi
# refusal (the transcript stem is always `wire`, #988) land on the real session.
# Twin: _LOG_ERR_SESSION_RE in hook/_daimon_hook_lib.py.
_ERR_SESSION_RE = re.compile(r"\(session: (.+?)\)(?= \(transcript: )")

# Per-session ledger regexes (kept SEPARATE from _RESULT_OK_RE/_RESULT_ERR_RE,
# which _parse_serialize_log depends on). Success lines embed the session id in
# the checkpoint path: `wrote checkpoint: <dir>/<session>.json (took Ns)`.
_LEDGER_OK_RE = re.compile(r"^wrote checkpoint: (.+?) \(took \d+s\)")
_LEDGER_SKIP_RE = re.compile(r"^skipped serialize for (\S+):")
# #925: the serializer's per-capture count of user rows attributed by a
# host-declared speaker line; summed lifetime by _stats_capture.
_SPEAKER_LINE_RE = re.compile(r"speaker line: (\d+) user row\(s\) attributed")
_LEDGER_PROJECT_RE = re.compile(r"project: (.*?)\)")
# #1236: the reason a spawn-style line opens its attempt with: `exit` and the
# like from the hooks, `heal-retry` from the retry marker, `catch-up-orphan`
# from the sweep, `import` from write_import_marker. Read as a routing fact
# because the classifier needs it for the same reason it needs `project`: it
# decides who may repair the attempt. Lines without the group (the Windsurf
# adapters) answer None, which classifies exactly as before.
_LEDGER_REASON_RE = re.compile(r"\(reason: (.*?), project: ")
# #28: hooks stamp the transcript path on the spawn line as a TRAILING group —
# `... (reason: r, project: p) (transcript: <path>)` — so a child that crashes
# before writing any result line still leaves a healable trail. Trailing-only
# match keeps it disjoint from _HEAL_TRANSCRIPT_RE (error lines, `after Ns`).
_LEDGER_SPAWN_TRANSCRIPT_RE = re.compile(r"\(transcript: (.+?)\)\s*$")

# #634: Codex names BOTH its rollout transcript and the checkpoint written from
# it `rollout-<stamp>-<session-id>`, while its hooks spawn-log the BARE session
# id. Attributing a result by file stem therefore never meets its spawn, so
# every successful Codex capture also left a phantom "spawned, no result"
# failure in status. The stamp shape is matched exactly because both halves
# contain dashes — a looser split would be ambiguous. Non-Codex stems (a Claude
# checkpoint stem IS the session id) must pass through untouched.
_ROLLOUT_STEM_RE = session_transcript.ROLLOUT_STEM_RE


def _session_key(stem: str) -> str:
    """Checkpoint/transcript file stem -> the session id its spawn line carries.
    Identity for every host except Codex (#634)."""
    m = _ROLLOUT_STEM_RE.match(stem)
    return m.group(1) if m else stem


def has_checkpoint(sid: str, rollout_keys=None) -> bool:
    """Did this session's serialize land a checkpoint? One answer for the
    classifier (through `_compute_outstanding`) and for the done-set of
    `daimon import` (#1236), so heal and the import never disagree about
    whether a session is captured. A direct read covers
    every host whose checkpoint is named by session id; the scan covers Codex,
    whose file is on disk under the rollout name the bare id cannot address
    (#634). The glob pattern is a literal — `sid` never reaches it — so no
    session id can inject shell-style metacharacters into the match.

    The scan needs no OSError guard, unlike this module's other filesystem
    readers: `Path.glob` swallows a missing directory, a path that is a file
    rather than a directory, and a permission-denied directory, returning an
    empty iterator for all three (verified on 3.10 and 3.13, the versions CI
    runs). A `try/except OSError` here would be unreachable.

    `rollout_keys` is `_rollout_keys()` taken once by a caller that asks about
    many sessions, so the directory is listed once per scan, not once per
    session."""
    if store.read_checkpoint(sid) is not None:
        return True
    if rollout_keys is None:
        rollout_keys = _rollout_keys()
    return sid in rollout_keys


def _rollout_keys() -> frozenset:
    """The canonical session keys of every Codex `rollout-...` checkpoint on
    disk: one listing of the checkpoint directory."""
    return frozenset(_session_key(p.stem)
                     for p in config.checkpoint_dir().glob("rollout-*.json"))


def captured_sessions(text: str) -> frozenset:
    """Session keys with a success line anywhere in `text`, whatever its
    suffix (#1236). The second half of the import's done-set, beside
    `has_checkpoint`: the flat store keeps a bounded number of checkpoints
    by recency, so an old session's checkpoint is pruned first, and the
    success line is then the only record that it was paid for. A live
    capture counts the same as an import, since the classifier already
    treats any success line as terminal and a pruned live checkpoint was
    paid for exactly like a pruned import. Reads every line, never the
    fold's tail, for the reason the admission pass reads every line: a
    resume must not pay again because the log scrolled. `_LEDGER_OK_RE` is
    prefix-anchored, so ` [fallback backend]` and ` [import]` both match."""
    out = set()
    for line in text.splitlines():
        m = _LEDGER_OK_RE.match(line.strip())
        if m:
            out.add(_session_key(Path(m.group(1)).stem))
    return frozenset(out)


def _spawn_routing(line: str) -> dict:
    """The facts a spawn-style line carries. `project` (None for the hooks'
    `?`) and `transcript` are routing facts, each present only when the line
    has its group, so a later line without the group keeps the earlier
    value. `reason` (#1236) is a fact about the ATTEMPT the line opens, so
    it is always present: a line without the group answers None, which
    overwrites whatever the previous attempt said. The Codex, Kimi and
    Windsurf adapters write no reason group; without this a live spawn of a
    session that was imported once would keep `import` and the classifier
    would hand its failure to nobody."""
    facts: dict = {}
    pm = _LEDGER_PROJECT_RE.search(line)
    if pm:
        raw = pm.group(1).strip()
        facts["project"] = raw if (raw and raw != "?") else None
    tm = _LEDGER_SPAWN_TRANSCRIPT_RE.search(line)
    if tm:
        facts["transcript"] = tm.group(1)
    rm = _LEDGER_REASON_RE.search(line)
    facts["reason"] = (rm.group(1).strip() or None) if rm else None
    return facts


def _session_ledger(text: str, now: float) -> dict:
    """Fold serialize.log into per-session terminal state. Unlike
    _parse_serialize_log (last-of-each-kind, no pairing), this attributes every
    line to its session_id — spawn regex group, success checkpoint-path stem, or
    error transcript stem — so a failure is never masked by a later session's
    success. Pre-flight errors (no transcript) carry no session and are dropped.

    Every line of `text` is folded: the caller hands over the part of the log
    that is read (`serialize_log_window`), so a session's spawn, retry marker
    and result are all seen together or all absent. A refused admission
    carrying a `(session: <id>)` group is keyed by that id rather than the
    transcript stem."""
    sessions: dict = {}

    def _entry(sid: str) -> dict:
        return sessions.setdefault(sid, {
            "spawned": False, "spawn_ts": None, "spawn_age": None,
            "project": None, "result_kind": None, "result_line": None,
            "transcript": None, "retried": False, "reason": None,
            "cause": None, "skip": None,
        })

    for line in text.splitlines():
        line = line.strip()
        m = _SPAWN_RE.match(line)
        if m:
            # D6: the catch-up spawn logs the rollout stem, the session-end
            # spawn the bare id; one canonical key folds them together.
            e = _entry(_session_key(m.group(2)))
            e["spawned"] = True
            # #936: a spawn line after a result opens a NEW attempt. The
            # previous result belongs to the previous attempt; keeping it
            # made a running heal retry inherit the failure it was fixing.
            e["result_kind"] = None
            e["result_line"] = None
            e["cause"] = None
            e["skip"] = None
            try:
                ts = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%SZ")
                e["spawn_ts"] = ts.replace(tzinfo=timezone.utc).timestamp()
                e["spawn_age"] = int(now - e["spawn_ts"])
            except ValueError:
                pass
            e.update(_spawn_routing(line))
            if "retry serialize for" in line:
                e["retried"] = True
            continue
        m = _LEDGER_OK_RE.match(line)
        if m:
            e = _entry(_session_key(Path(m.group(1)).stem))
            e["result_kind"] = "success"
            e["result_line"] = line
            e["transcript"] = None
            e["cause"] = None
            e["skip"] = None
            continue
        m = _LEDGER_SKIP_RE.match(line)
        if m:
            e = _entry(_session_key(m.group(1)))
            e["result_kind"] = "skipped"
            e["result_line"] = line
            e["cause"] = None
            e["skip"] = _skip_code(line)
            continue
        if _RESULT_ERR_RE.match(line):
            tm = _HEAL_TRANSCRIPT_RE.search(line)
            if not tm:
                continue  # pre-flight error, no session to attribute
            sm = _ERR_SESSION_RE.search(line)
            e = _entry(_session_key(sm.group(1)) if sm
                       else _session_key(Path(tm.group(1)).stem))
            e["result_kind"] = "error"
            e["result_line"] = line
            e["transcript"] = tm.group(1)
            cm = _CAUSE_RE.match(line)
            e["cause"] = cm.group(1) if cm else None
            e["skip"] = None
    return sessions


def checkpoint_covers(sid: str, transcript_path) -> bool:
    """Does this session's checkpoint reach the end of its transcript? (#929)

    "Lost" used to mean "no checkpoint at all", so a session that was captured
    once, resumed for hours, and whose re-capture then FAILED read as captured
    on every surface: `heal` dropped the failure because a checkpoint existed,
    `status` printed fresh, and the session-start sweep deferred to heal. This
    is the sweep's own rule applied here: a checkpoint counts only when its
    `created` stamp is at or after the transcript's last conversation row.
    Content, never file mtime: hosts append cost rows after the end hook.

    Ambiguous is not lost (#54): no transcript path, an unreadable transcript,
    a stamp-free transcript, a legacy checkpoint with no `created`, or a
    checkpoint the bare id cannot address (Codex rollout names, #634) all
    answer True, so the fold stays exactly as quiet as before for them."""
    if not transcript_path:
        return True
    cp = store.read_checkpoint(sid)
    if cp is None:
        return True
    created = store._created_epoch(cp.get("created"))
    if created is None:
        return True
    # last_timestamp answers None for an unreadable, non-jsonl, or stamp-free
    # transcript by contract; it never raises, so no guard here.
    last = store._created_epoch(transcript.last_timestamp(transcript_path))
    if last is None:
        return True
    return created >= last


def _repair_in_flight(age, ceiling, heartbeat_age, sid) -> bool:
    """A retry attempt counts as running while its heartbeat is fresh, or
    while it is younger than the hung ceiling and has not stamped a heartbeat
    yet (the child stamps after its own preflight). Past the ceiling with a
    stale or absent heartbeat, the hung rule below decides as before."""
    if heartbeat_age is not None:
        hb = heartbeat_age(sid)
        if hb is not None:
            return hb <= ceiling
    return age is not None and age <= ceiling


def _presumed_dead(predicate, sid, entry) -> bool:
    return bool(predicate is not None and predicate(sid, entry))


def admission_state(project) -> tuple[str, str] | None:
    """(state, hint) when `project`'s events ledger is NOT proven, else None.

    The module seam `_outstanding_failures` and `_compute_outstanding`
    consult for a refused admission (D10.4), like `heartbeat_age`: a refusal
    is held back (class `admission-refused`) only while the ledger that
    refused it is still unproven, and is an ordinary `healable` failure the
    moment it reads again. A `project` that is `?`, empty or names no bucket
    answers None: such an entry counts in the machine total and in no
    bucket's briefing."""
    if not project or str(project).strip() in ("", "?"):
        return None
    return store.admission_state(project)


def _transcript_gone(transcript_path, transcript_exists) -> bool:
    """A known transcript path whose file does not exist. An unknown path
    (None, empty) is not gone: nothing says there was ever a file. Neither is
    a token that is no path at all: an in-process capture with no transcript
    file logs the bare session id in the transcript group (`hooks.
    _ledger_failure`), and that failure stays outstanding."""
    return (bool(transcript_path) and Path(transcript_path).is_absolute()
            and not transcript_exists(transcript_path))


def _is_admission_refusal(e) -> bool:
    return str(e["result_line"] or "").startswith(jsonl.ADMISSION_PREFIX)


def _outstanding_failures(ledger, now, has_checkpoint, ceiling, transcript_exists,
                          force=False, heartbeat_age=None,
                          checkpoint_covers=None, admission_state=None,
                          presumed_dead=None, project_bound=None) -> list:
    """Sessions that failed or never finished: no checkpoint AND latest state
    not success or skipped. `has_checkpoint(sid)` and `transcript_exists(path)`
    are injected so this stays pure/testable. error+spawn+transcript-on-disk+
    not-retried -> healable (exactly what heal will repair); error but retried
    -> retry-exhausted; error with no spawn record (transcript on disk) ->
    unrecoverable (heal can't retry it); spawn with no result older than
    `ceiling` -> hung.

    A failure ends by a fact, never by its position in the log: a later
    success, a final skip, a covering checkpoint, or class `lost`, a known
    transcript path whose file no longer exists, so nothing is left to
    capture. `lost` items are yielded here so a caller can count them, but
    they are not outstanding: `_scan_failures` splits them off. The class is
    derived from the filesystem on every call, never recorded, so a transcript
    that comes back makes its session outstanding again. A session whose
    transcript path is unknown keeps its other classification.

    `force` (#15) is the `daimon heal --force` escape hatch: it ignores the
    `retried` gate on both the error and hung paths, so a retry-exhausted (or
    retried-hung) session reclassifies as `healable` again PROVIDED its
    transcript still exists — force can't repair what's genuinely gone, so
    those are `lost`. Callers that don't pass `force` (e.g.
    `status`, and default `heal`) see classification exactly as before.

    `presumed_dead(sid, entry) -> bool` (#1179, D11) is a host's assertion that
    a spawn with no result will never report: it relaxes BOTH time gates, the
    `repairing` fallback to spawn age and the hung ceiling, so a killed first
    attempt becomes healable and a killed retry stops reading `repairing`. The
    predicate owns scope and proof of life (a stamp touched after the host's
    epoch still wins), so a true answer skips the heartbeat check below too.
    None is the unchanged reading.

    `project_bound(transcript) -> bool` (#1213) says a transcript is filed under
    a project, so a checkpoint made from it belongs in that project's bucket.
    A session that would be `healable` but whose project is unknown, for such a
    transcript, is `project-unknown` instead: heal's runner routes a missing
    project to the global dir, which is wrong for it. None skips the check."""
    def routable(e) -> bool:
        return (project_bound is None or e["project"] is not None
                or not project_bound(e["transcript"]))

    def settle(cls: str, e) -> str:
        """The two reasons a `healable` verdict is withdrawn, applied in one
        place for the error and the hung paths alike. `project-unknown`
        (#1213): heal would file the checkpoint in the global dir.
        `import` (#1236): the attempt was opened by `daimon import`, whose
        own resume re-reads the plan; heal never spends a call on it, and
        `force` does not change that, since force overrides the retry cap
        and this is not a retry question. The fakes the classifier tests
        build carry no `reason` key, hence the .get."""
        if cls != "healable":
            return cls
        if e.get("reason") == IMPORT_REASON:
            return "import"
        if not routable(e):
            return "project-unknown"
        return cls

    out = []
    for sid, e in ledger.items():
        if e["result_kind"] in ("success", "skipped"):
            continue
        # #929: a checkpoint clears the session only when it covers the
        # transcript; callers that inject no `checkpoint_covers` keep the
        # pre-#929 "any checkpoint" reading.
        if has_checkpoint(sid) and (checkpoint_covers is None
                                    or checkpoint_covers(sid, e["transcript"])):
            continue
        age = e["spawn_age"]
        if e["result_kind"] == "error":
            held = None
            if _transcript_gone(e["transcript"], transcript_exists):
                cls = "lost"
            elif _is_admission_refusal(e):
                # D10.4: a refused admission never burns the single retry
                # (#26): it is held while its ledger is unproven, and once
                # proven it ignores the `retried` gate (no transcript is
                # still `unrecoverable`).
                held = admission_state(e["project"]) if admission_state else None
                if held:
                    cls = "admission-refused"
                elif (e["spawned"] and e["transcript"]
                      and transcript_exists(e["transcript"])):
                    cls = "healable"
                else:
                    cls = "unrecoverable"
            elif e["retried"] and not force:
                cls = "retry-exhausted"
            elif e["spawned"] and e["transcript"] and transcript_exists(e["transcript"]):
                cls = "healable"
            else:
                cls = "unrecoverable"
            cls = settle(cls, e)
            item = {"sid": sid, "kind": "error", "class": cls, "age": age,
                    "age_str": _format_age(age) if age is not None else "unknown",
                    "transcript": e["transcript"], "project": e["project"],
                    "spawned": e["spawned"], "line": e["result_line"],
                    "retried": e["retried"],
                    # #1236: the attempt's reason rides along so a held
                    # admission can name its repairer: an import's refusal
                    # is cured by `daimon import`, never by heal.
                    "reason": e.get("reason")}
            if held:
                item["state"], item["hint"] = held
            out.append(item)
        elif (e["result_kind"] is None and e["spawned"] and e["retried"]
              and not _presumed_dead(presumed_dead, sid, e)
              and _repair_in_flight(age, ceiling, heartbeat_age, sid)):
            # #936: a heal retry that is still running. Visible, not
            # outstanding-as-failure: status renders it, heal refuses to
            # start a second one, and the failures warning does not count it.
            hb = heartbeat_age(sid) if heartbeat_age is not None else None
            out.append({"sid": sid, "kind": "in-flight", "class": "repairing",
                        "age": age, "age_str": _format_age(age) if age is not None else "unknown",
                        "heartbeat_age": hb, "transcript": e["transcript"],
                        "project": e["project"], "spawned": True, "line": None})
        elif (e["result_kind"] is None and e["spawned"] and age is not None
              and (age > ceiling or _presumed_dead(presumed_dead, sid, e))):
            # #342: liveness beats wall-clock. A heartbeat fresher than the
            # ceiling means the serialize is ALIVE — not outstanding, so
            # status stays quiet and heal cannot fork a retry against a
            # still-running child. Absent heartbeat (pre-#342 host hook, or
            # a child dead before its first touch) falls through to the
            # wall-clock rule unchanged.
            if (heartbeat_age is not None
                    and not _presumed_dead(presumed_dead, sid, e)):
                hb = heartbeat_age(sid)
                if hb is not None and hb <= ceiling:
                    continue
            # #28: a spawn line that recorded its transcript makes a hung
            # (crashed/killed) serialize healable — the checkpoint is
            # recoverable as long as the transcript is still on disk. The
            # one-retry-ever policy (#26) applies unchanged via `retried`,
            # unless `force` (#15) overrides it.
            t = e["transcript"]
            if _transcript_gone(t, transcript_exists):
                cls = "lost"
            else:
                cls = settle("healable"
                             if t and transcript_exists(t) and (not e["retried"] or force)
                             else "hung", e)
            out.append({"sid": sid, "kind": "hung", "class": cls, "age": age,
                        "age_str": _format_age(age), "transcript": t,
                        "project": e["project"], "spawned": True, "line": None,
                        "retried": e["retried"], "reason": e.get("reason")})
    out.sort(key=lambda f: (f["age"] is None, f["age"] or 0))
    return out


def _project_bound(transcript) -> bool:
    """Is this transcript filed under a project directory? Only a Claude Code
    transcript is (`~/.claude/projects/<dir>/<session>.jsonl`); the other hosts
    file theirs by date, workspace hash or not at all. The recognizer is the
    one provenance uses to name the host, so the two cannot disagree (#1213)."""
    return provenance.infer_host(
        transcript, claude_projects=config.claude_projects_dir())[0] == "claude-code"


def _slug_of(project) -> str:
    """The bucket slug a serialize-log `project` (a cwd) addresses, or ""."""
    if not project or str(project).strip() in ("", "?"):
        return ""
    return store.project_bucket(project) or ""


def admission_notes(slug: str, *, text: str | None = None,
                    now: float | None = None) -> tuple[str, ...]:
    """The `admission-refused` note for `slug`, or `()` (D10.4). Pure over the
    same scan `status` and `heal` use, in the shape of `briefing.pending_serialize_note`:
    own bucket only, and silent unless a session of THIS project is held back
    right now, that is a refusal whose ledger is still unproven. Once the
    ledger reads again the sessions are ordinary healable failures and the
    note is gone."""
    if not slug:
        return ()
    if text is None:
        try:
            text, _cut = serialize_log_window.read(
                config.log_dir() / "serialize.log")
        except OSError:
            return ()
    t = now if now is not None else time.time()
    refused = _refused_sessions(text, t)
    if not refused:
        return ()
    held = [f for f in _outstanding_failures(
                refused, t, has_checkpoint, config.hung_after_seconds(),
                lambda p: bool(p) and Path(p).exists(),
                checkpoint_covers=checkpoint_covers,
                admission_state=_memoized_admission_state())
            if f["class"] == "admission-refused"
            and _slug_of(f["project"]) == slug]
    if not held:
        return ()
    return (display.admission_refused_note(
        len(held), held[0]["state"], held[0]["hint"]),)


def admission_waiting(slug: str, *, text: str | None = None,
                      now: float | None = None) -> int:
    """How many sessions of `slug` were refused and can now be healed: the
    ledger reads again, the transcript is on disk, and `heal` will take them
    one per run (D10.4). Zero while the ledger is still unproven (they are
    held, not waiting) and for a refusal whose transcript is gone."""
    if not slug:
        return 0
    if text is None:
        try:
            text, _cut = serialize_log_window.read(
                config.log_dir() / "serialize.log")
        except OSError:
            return 0
    t = now if now is not None else time.time()
    refused = _refused_sessions(text, t)
    if not refused:
        return 0
    return sum(
        1 for f in _outstanding_failures(
            refused, t, has_checkpoint, config.hung_after_seconds(),
            lambda p: bool(p) and Path(p).exists(),
            checkpoint_covers=checkpoint_covers,
            admission_state=_memoized_admission_state())
        if f["class"] == "healable" and _slug_of(f["project"]) == slug)


def _checkpoint_stamp(key: str) -> tuple[bool, float | None]:
    """`(exists, created)` for the checkpoint of canonical session `key`: the
    file named by the key, or any Codex `rollout-...-<key>` file (#634).
    `created` is the newest session-end stamp among them, None when none
    carries a readable one (a legacy checkpoint)."""
    names = [key] + [p.stem for p in config.checkpoint_dir().glob("rollout-*.json")
                     if _session_key(p.stem) == key]
    found = False
    newest: float | None = None
    for name in names:
        cp = store.read_checkpoint(name)
        if cp is None:
            continue
        found = True
        created = store._created_epoch(cp.get("created"))
        if created is not None and (newest is None or created > newest):
            newest = created
    return found, newest


def _memoized_admission_state():
    """`admission_state` remembered per project for the life of one scan:
    N refused sessions of a project cost one events read, not N."""
    seen: dict = {}

    def state_of(project):
        if project not in seen:
            seen[project] = admission_state(project)
        return seen[project]
    return state_of


def _refused_sessions(text: str, now: float) -> dict:
    """The sessions whose LATEST result line is a refused admission, from the
    one fold of the window (spawn and result lines both, so `project`,
    `spawned` and the transcript are known). The briefing asks this on its
    hot path, so a window with no refusal in it is answered without a fold."""
    text, _cut = serialize_log_window.trim(text)
    if jsonl.ADMISSION_PREFIX not in text:
        return {}
    return {sid: e for sid, e in _session_ledger(text, now).items()
            if e["result_kind"] == "error" and _is_admission_refusal(e)}


def _compute_outstanding(text: str, now: float, force: bool = False) -> list:
    """The outstanding failures of `text` at `now`; the signature `status` and
    the classifier fakes pin. A host's `presumed_dead` assertion (#1179, D11)
    enters through `_scan_outstanding`, so this stays three arguments."""
    return _scan_outstanding(text, now, force)


def _scan_outstanding(text: str, now: float, force: bool = False,
                      presumed_dead=None) -> list:
    """The outstanding failures of the log window: `_scan_failures` without
    the `lost` ones. Single source for both `status` (display) and `heal`
    (repair) so their notion of 'outstanding' can never drift. `force` (#15)
    is forwarded to `_outstanding_failures`; callers that don't pass it get
    unchanged default classification."""
    return _scan_failures(text, now, force, presumed_dead)[0]


def _scan_failures(text: str, now: float, force: bool = False,
                   presumed_dead=None) -> tuple[list, list]:
    """`(outstanding, lost)`: wire the pure ledger/classifier to the live
    store and filesystem, over ONE fold of the window `serialize_log_window`
    defines, so every class (a refused admission included) is seen for as
    long as its lines are in that window. `lost` are the sessions whose
    transcript is gone, derived on this call and never recorded. The
    checkpoint directory is listed once for the whole scan."""
    text, _cut = serialize_log_window.trim(text)
    rollout_keys = _rollout_keys()
    state_of = _memoized_admission_state()
    found = _outstanding_failures(
        _session_ledger(text, now), now,
        has_checkpoint=lambda sid: has_checkpoint(sid, rollout_keys),
        ceiling=config.hung_after_seconds(),
        transcript_exists=lambda p: bool(p) and Path(p).exists(),
        force=force,
        # #342: module-level heartbeat_age resolves via the global, not the
        # classifier's same-named parameter. D6: a stamp counts under its
        # canonical key too, so a Codex `rollout-...` stamp keeps its bare-id
        # spawn alive.
        heartbeat_age=_canonical_heartbeat_age(now),
        checkpoint_covers=checkpoint_covers,
        admission_state=state_of,
        presumed_dead=presumed_dead,
        project_bound=_project_bound,
    )
    return ([f for f in found if f["class"] != "lost"],
            [f for f in found if f["class"] == "lost"])


_HEAL_SKIP_REASON = {
    "retry-exhausted": ("retry already attempted, still failing (re-run with "
                        "--force, or end it: heal --dismiss <id>)"),
    "unrecoverable": ("no spawn record — cannot auto-heal (end it: heal "
                      "--dismiss <id>)"),
    "hung": ("spawned, no result (hung/killed) — transcript unavailable "
             "(end it: heal --dismiss <id>)"),
    "project-unknown": ("project unknown for a transcript filed under a project "
                        "— would be checkpointed to the global dir; re-run "
                        "'daimon serialize <transcript> --project <dir>'"),
    "import": ("an import attempt; heal never retries one. Re-run "
               "'daimon import' to resume, done sessions are skipped for free"),
}


def _heal_plan(text, now, force=False) -> dict:
    """Decide what `heal` will repair and why. Pure — `now` injected. Reuses the
    SAME _compute_outstanding source as status, through `heal.plan_all`, so
    status, the single heal and `heal --all` agree on what is healable.
    target = the newest `healable` (already gauntlet-vetted); every other outstanding
    failure lands in `skipped` with a reason; `note` is the headline when there is no
    target. `force` (#15) is forwarded to _compute_outstanding — the classifier does
    the actual retry-exhausted-to-healable promotion, so this layer needs no
    special-casing beyond passing the flag through."""
    from . import heal  # function-level: heal imports this module
    plan = heal.plan_all(text, now, force=force)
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
                            "reason": heal._NEWER_TOOK_THE_RUN})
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


# ---- #342: per-session liveness heartbeat ----
#
# Wall-clock hung detection has a cliff: a field install completed a
# serialize at 1732s — 96% of the 1800s ceiling — so a slightly slower but
# alive run would read as hung, and heal would fork a retry while the
# original still worked. Liveness beats wall-clock: the serialize child
# touches <log_dir>/heartbeats/<session_id> at entry and during every
# chunk/pass/merge step; "hung" means no heartbeat for the ceiling window,
# not total duration > ceiling. No heartbeat file at all (crashed child,
# legacy host hook) degrades to exactly the pre-#342 wall-clock rule.

_HEARTBEAT_REAP_SECONDS = 7 * 86400


def _heartbeat_dir() -> Path:
    return config.log_dir() / "heartbeats"


def touch_heartbeat(session_id: str, project_slug: str | None = None) -> None:
    """Stamp liveness for a running serialize (#342). Best-effort: a full
    disk or unwritable dir must never break the serialize doing the
    touching. Old stamps are reaped opportunistically here — result lines
    end a session's classification, so a leftover file is disk hygiene,
    never a liveness signal.

    `project_slug` (#534): the serialize entry point stamps which project
    the run belongs to as the file's CONTENT, so the briefing can answer
    "is a serialize in flight for THIS project" without a session->project
    map. Step touches omit it — Path.touch() updates mtime and preserves
    content, so one stamped entry touch attributes the whole trail. A
    pre-#534 stamp has empty content and stays unattributable on purpose."""
    try:
        d = _heartbeat_dir()
        d.mkdir(parents=True, exist_ok=True)
        p = d / Path(session_id).name
        if project_slug is not None:
            p.write_text(str(project_slug), encoding="utf-8")
        else:
            p.touch()
        now = time.time()
        for p in d.iterdir():
            try:
                if now - p.stat().st_mtime > _HEARTBEAT_REAP_SECONDS:
                    p.unlink()
            except OSError:
                continue
    except OSError:
        pass


def clear_heartbeat(session_id: str) -> None:
    """#564: a run's result ends its liveness — the serialize door clears the
    stamp alongside writing its result line, so a completed run can never read
    as in-flight for the rest of the hung ceiling. Best-effort like the touch:
    a leftover stamp (kill -9 before the clear) is still bounded by the
    ceiling, and heal's spawn-no-result classification never needed it."""
    try:
        (_heartbeat_dir() / Path(session_id).name).unlink()
    except OSError:
        pass


@contextmanager
def heartbeat_lease(session_id: str, project_slug: str | None = None):
    """Hold a session's liveness stamp until the caller's own ledger lines are
    written (D3). Both capture doors wrap their pipeline AND every result or
    failure line in one lease: the stamp is gone only after the line a reader
    would look for exists, so a finished run never reads as "nothing yet".
    Exiting clears on every path, including a raise. A caller that must not
    extend liveness with later work (an index rebuild, #564) leaves the
    `with` block before doing it. `project_slug` is `touch_heartbeat`'s: None
    keeps empty content."""
    touch_heartbeat(session_id, project_slug=project_slug)
    try:
        yield
    finally:
        clear_heartbeat(session_id)


def heartbeat_age(session_id: str, now: float | None = None) -> float | None:
    """Seconds since this session's serialize last proved liveness, or None
    when it never has (no stamp — pre-#342 host hook or a child that died
    before its first touch)."""
    try:
        mtime = (_heartbeat_dir() / Path(session_id).name).stat().st_mtime
    except OSError:
        return None
    return max(0.0, (now if now is not None else time.time()) - mtime)


class Heartbeat(NamedTuple):
    """One liveness stamp: seconds since its last touch, and the project slug
    it carries as content ("" when the stamp is unattributed)."""

    age: float
    project_slug: str


def heartbeat_index(now: float | None = None) -> dict[str, Heartbeat]:
    """Every stamp in the heartbeat dir, keyed by canonical session key (D6).

    The dir is listed once. A Codex child stamps `rollout-<stamp>-<id>` while
    its spawn line carries the bare id; mapping the file names through
    `_session_key` is what lets one lookup answer for both. When two files
    share a key the freshest wins. A missing dir is no activity (empty); any
    other failure to list it raises OSError, for the caller to report. A
    single unreadable entry is skipped, as every liveness scan does."""
    t = now if now is not None else time.time()
    try:
        entries = list(_heartbeat_dir().iterdir())
    except FileNotFoundError:
        return {}
    out: dict[str, Heartbeat] = {}
    for p in entries:
        try:
            age = max(0.0, t - p.stat().st_mtime)
            content = p.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        key = _session_key(p.name)
        if key not in out or age < out[key].age:
            out[key] = Heartbeat(age, content)
    return out


def _canonical_heartbeat_age(now: float):
    """`sid -> seconds since the freshest stamp for its canonical key`, or
    None. The module-level `heartbeat_age` answers first (a stamp named like
    the session), so a caller that replaces it keeps working; the index is
    listed lazily, once per scan, and only for a session that needs it."""
    index: dict | None = None

    def age_of(sid):
        nonlocal index
        direct = heartbeat_age(sid, now)
        if index is None:
            try:
                index = heartbeat_index(now)
            except OSError:
                index = {}
        hit = index.get(_session_key(sid))
        ages = [a for a in (direct, hit.age if hit else None) if a is not None]
        return min(ages) if ages else None
    return age_of


# Host prefix on a spawn line, for per-host capture counts. Deliberately the
# same alternation as _SPAWN_RE (a new host adapter updates both).
_STATS_HOST_RE = re.compile(
    r"^\S+ (gemini-session-end|codex-session-end|kimi-session-end|"
    r"session-end|codex-stop|kimi-stop|antigravity-stop|"
    r"windsurf-cascade|"
    r"windsurf-finalizer|"
    r"[a-z0-9][a-z0-9-]{0,39}(?=: spawned serialize for \S+ "
    r"\(reason: host-run, project: )): "
    r"spawned serialize for "
)


def _is_result_line(line: str) -> bool:
    """A line the CLI both prints AND logs first-class (_run_serialize's
    print + _append_serialize_log pair) — success, skip, or error. Spawn/host
    lines are hook-written and timestamped, so they are NOT result lines."""
    return bool(_RESULT_OK_RE.match(line) or _LEDGER_SKIP_RE.match(line)
                or _RESULT_ERR_RE.match(line))


# #364: the rolling window behind "is capture healthy NOW" — matches the
# retention window so both instruments describe the same recent past. The gate
# is the reopen/escalate threshold recorded on #364: a rolling error rate above
# it means the foundation the whole product sits on is failing too often.
_CAPTURE_WINDOW_DAYS = 14
_CAPTURE_ERROR_GATE_PCT = 10
# #742: rescue success below this share of windowed attempts reopens that issue.
_RESCUE_GATE_PCT = 50


def capture_gates(w: dict | None) -> list[dict]:
    """#944: what each stats gate measured, against what, and by how much.

    A gate that reports only "fired" or "silent" hides how close it came, so a
    partial revert that slips just under it reads exactly like real headroom.
    One entry per gate, `margin` signed so POSITIVE is headroom: the distance
    the measured value would have to travel to trip the gate, negative once it
    has.

    A gate with nothing to judge is ABSENT rather than reported at zero — no
    in-window capture attempts, no rescue attempts. "Not measured" and
    "exactly on the line" are different facts and a reader has to be able to
    tell them apart.

    `fired` is the gate's own comparison, not a re-derivation from the rounded
    value, so the rounding here can never disagree with the line the renderer
    decides to print. #452's `_AGE_GATE_DAYS` is deliberately not a member: it
    judges one recall row at a time and renders no stats line, so it has no
    margin surface.
    """
    if not w:
        return []
    # Two decimals, not one: 2499 rescues of 5000 attempts is 49.98%, which
    # trips the 50% floor and rounds to a margin of 0.0 at one decimal. A
    # fired gate reporting zero distance reads as a gate that never fired.
    gates: list[dict] = []
    rate = w.get("error_rate_pct")
    if rate is not None:
        gates.append({"name": "capture_error_rate", "value": rate,
                      "threshold": _CAPTURE_ERROR_GATE_PCT,
                      "margin": round(_CAPTURE_ERROR_GATE_PCT - rate, 2),
                      "fired": rate > _CAPTURE_ERROR_GATE_PCT})
    attempts = w.get("fallback_attempts", 0)
    rescued = w.get("fallback_serializes", 0)
    if attempts:
        pct = round(rescued * 100 / attempts, 2)
        gates.append({"name": "rescue_rate", "value": pct,
                      "threshold": _RESCUE_GATE_PCT,
                      "margin": round(pct - _RESCUE_GATE_PCT, 2),
                      "fired": rescued * 100 < attempts * _RESCUE_GATE_PCT})
    return gates


def _stats_capture(now=None) -> dict:
    """serialize.log -> aggregate counters. Tallies EVERY line (scar #9: no
    last-of-kind collapse — a buried failure still counts), except an
    ADJACENT-identical repeat of a result line (#300).

    #364 adds a `window` sub-dict: the same tallies restricted to the last
    _CAPTURE_WINDOW_DAYS, plus an error-rate percentage over in-window capture
    ATTEMPTS (success + errors; skips are policy outcomes, not attempts).
    Result lines are unstamped, so each inherits the most recent stamped
    line's timestamp; result lines before any stamped line have unknown age
    and count lifetime only (#54 honesty rule: ambiguous, never guessed).
    The window shares this fold's line classification verbatim — dedupe and
    the too-short reclassification below apply identically, so the window can
    never disagree with the lifetime counters about what a line IS.

    #300: every result line is built once, printed to stdout, AND logged
    first-class by _run_serialize. Any spawn path that redirected the child's
    stdout into this log therefore wrote it twice — adjacent, byte-identical,
    untimestamped. The write side is fixed (all spawn_serialize sites set
    stdout=DEVNULL) but historical logs carry the doubles permanently, and this
    fold is what `status` reports, so they are collapsed on READ. Diagnosed
    cosmetic, not double spend: doubled pairs carry exactly one LLM token
    record between them.

    ADJACENCY is the dedupe key, never payload equality: two genuine serializes
    of one session are separated by their own spawn lines, and an immediate
    genuine re-run is short-circuited to a `skipped` line by the
    transcript_unchanged guard (#185/#296) rather than writing a second
    identical success. Scoped to result lines for the same reason — spawn lines
    cannot double via this mechanism, and collapsing two same-second spawns
    would hide a real capture from the #265 silent-capture alarm.

    This is NOT the last-of-kind collapse scar #9 forbids: it never reaches
    across sessions, so a failure buried under a later session's success still
    counts."""
    # Both literals are heterogeneous on purpose: `win` carries counters
    # alongside an `error_rate_pct` that stays None until there is something
    # to divide by, and `out` carries counters alongside a host map and the
    # nested window. Without the annotation the inferred value types are
    # `int | None` and `object`, and every counter increment below fails.
    win: dict = {"days": _CAPTURE_WINDOW_DAYS, "success": 0, "skipped": 0,
                 "errors": 0, "fallback_attempts": 0,
                 "fallback_serializes": 0,
                 "starved": 0, "error_rate_pct": None}
    out: dict = {"success": 0, "skipped": 0, "errors": 0,
                 "fallback_serializes": 0,
                 "fallback_attempts": 0, "starved": 0,
                 "hosts": {}, "max_serialize_seconds": 0,
                 "total_serialize_seconds": 0,
                 "speaker_lines": 0,
                 "window": win,
                 # #944, appended at the TAIL: `stats --json` key order is the
                 # same contract `status --json` documents. Declared here so
                 # the no-log early return below carries the key too, filled
                 # in once the window is folded.
                 "gates": []}
    try:
        text = (config.log_dir() / "serialize.log").read_text(encoding="utf-8")
    except OSError:
        return out
    cutoff = ((now or datetime.now(timezone.utc))
              - timedelta(days=_CAPTURE_WINDOW_DAYS))
    in_window = False  # was the most recent stamped line inside the window?
    prev = None
    for line in text.splitlines():
        line = line.strip()
        doubled = line == prev and _is_result_line(line)
        prev = line
        if doubled:
            continue
        if line:
            stamp = _parse_stamp(line.split()[0])
            if stamp is not None:
                in_window = stamp >= cutoff
        # #341: fallback_serializes counts successes only; the chat() entry
        # warning is the attempt marker. Without it, a fallback that runs and
        # dies is indistinguishable from one that never ran.
        sl = _SPEAKER_LINE_RE.search(line)
        if sl:
            out["speaker_lines"] += int(sl.group(1))  # #925, lifetime only
        if "llm.fallback backend=command" in line:
            out["fallback_attempts"] += 1
            if in_window:
                win["fallback_attempts"] += 1
            continue
        m = _RESULT_OK_RE.match(line)
        if m:
            out["success"] += 1
            took = int(m.group(1))
            out["max_serialize_seconds"] = max(out["max_serialize_seconds"], took)
            out["total_serialize_seconds"] += took
            if in_window:
                win["success"] += 1
            if "[fallback backend]" in line:
                out["fallback_serializes"] += 1
                if in_window:
                    win["fallback_serializes"] += 1
            continue
        if _LEDGER_SKIP_RE.match(line):
            out["skipped"] += 1
            if in_window:
                win["skipped"] += 1
            continue
        if _RESULT_ERR_RE.match(line):
            # #235: too-short is a policy skip, not a failure. The write side
            # has emitted it as a skip line since e2eb989; older logs carry it
            # in error shape, so the fold reclassifies retroactively — `errors`
            # stays "capture should have worked and didn't".
            if "transcript too short" in line:
                out["skipped"] += 1
                if in_window:
                    win["skipped"] += 1
            else:
                out["errors"] += 1
                if in_window:
                    win["errors"] += 1
                # #742: the budget died before the command backend ran a
                # single call — an error still, but its own class: nothing
                # about the backend failed, the shared deadline starved it.
                # #748's chained shape ("rescue failed: ...; primary: LLM
                # deadline exhausted before command backend") carries the
                # substring for a rescue that RAN and failed — never starved.
                if ("deadline exhausted before command backend" in line
                        and "rescue failed:" not in line):
                    out["starved"] += 1
                    if in_window:
                        win["starved"] += 1
            continue
        hm = _STATS_HOST_RE.match(line)
        if hm:
            out["hosts"][hm.group(1)] = out["hosts"].get(hm.group(1), 0) + 1
    attempts = win["success"] + win["errors"]
    if attempts:
        win["error_rate_pct"] = round(win["errors"] * 100 / attempts, 1)
    out["gates"] = capture_gates(win)
    return out


_USAGE_STAMP_FMT = "%Y-%m-%dT%H:%M:%SZ"


def _parse_stamp(token: str):
    try:
        return datetime.strptime(token, _USAGE_STAMP_FMT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


# #349: the hosts whose packaged integration runs an auto-briefing at session
# start (and therefore logs `brief:auto`). ONLY these can satisfy the
# stale-hook heuristic — a machine served exclusively by hosts without such a
# hook (Windsurf, Codex today) can never log brief:auto, and warning about it
# is a permanent false positive whose advice cannot fix anything. Add a host
# here the day its integration gains an auto-brief.
AUTO_BRIEF_HOSTS = ("session-end",)


def _spawns_in_window_count(cutoff, hosts=None) -> int:
    """How many hook-spawned captures serialize.log shows inside the window —
    i.e. how many sessions the hooks OBSERVED on this machine since `cutoff`.
    The silent-capture alarm (#265) reads this against checkpoints WRITTEN in the
    same window: spawns without writes is a silent capture failure. Fails open to
    0 when the log is absent. `hosts` (#349) restricts the count to specific
    host prefixes; None counts every host."""
    try:
        text = (config.log_dir() / "serialize.log").read_text(encoding="utf-8")
    except OSError:
        return 0
    count = 0
    for line in text.splitlines():
        line = line.strip()
        m = _STATS_HOST_RE.match(line)
        if not m:
            continue
        if hosts is not None and m.group(1) not in hosts:
            continue
        stamp = _parse_stamp(line.split()[0])
        if stamp is not None and stamp >= cutoff:
            count += 1
    return count


def _spawns_in_window(cutoff, hosts=None) -> bool:
    """True when serialize.log shows any hook-spawned capture inside the
    window — i.e. sessions ARE happening on this machine. The count and the
    boolean share one regex so they can never drift on a new host prefix."""
    return _spawns_in_window_count(cutoff, hosts=hosts) > 0
