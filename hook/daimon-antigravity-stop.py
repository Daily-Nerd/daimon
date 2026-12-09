#!/usr/bin/env python3
"""Antigravity Stop hook: checkpoint the current transcript opportunistically.

Antigravity exposes `SessionStart` and `Stop` (at turn scope), with no separate
`SessionEnd` lifecycle event, so `Stop` is the primary capture hook (matching
Kimi Code's print-mode capture path and Codex's crash-insurance Stop hook).

`Stop` fires after each agent turn, so serializing on every turn would be
expensive. Capture is throttled by DAIMON_ANTIGRAVITY_MIN_SERIALIZE_INTERVAL
(default: 300 seconds per session). Set it to 0 to serialize on every Stop, or
DAIMON_ANTIGRAVITY_SERIALIZE_ON_STOP=0 to disable Stop capture while keeping
SessionStart briefing injection.

Antigravity hook contract (hooks.json, protojson camelCase):
- stdin carries JSON with conversationId, workspacePaths, transcriptPath, cwd,
  terminationReason, fullyIdle, continuationActive, ...
- stdout must be valid JSON matching Stop's result schema. `{}` allows the
  agent to stop normally (`{"decision": "continue"}` would re-enter the loop).
- Every Antigravity transcript file is named `transcript.jsonl` under
  `.../brain/<conversationId>/.system_generated/logs/`, so `--session` is
  passed explicitly via `session_id=conversationId` (scars 0046 & 0061).
- Subagent conversations live in sibling `brain/<subagentId>/` folders and
  open with `source: "SYSTEM"` rather than a `USER_EXPLICIT` turn; those are
  skipped so subagent runs never overwrite the project's checkpoint.
"""

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import _daimon_hook_lib as lib
except Exception:  # noqa: BLE001 — missing/corrupt lib must never crash the hook
    lib = None

TAG = "antigravity-stop"


def _emit_allow_stop() -> None:
    print("{}")


def _fallback_log(line: str) -> None:
    """Best-effort serialize.log write when _daimon_hook_lib is unavailable."""
    try:
        import daimon_home

        log_dir = daimon_home.sub("logs")
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with (log_dir / "serialize.log").open("a", encoding="utf-8") as f:
            f.write(f"{stamp} {line}\n")
    except (OSError, ImportError, ValueError):
        pass


def _enabled() -> bool:
    if lib.disabled():
        return False
    val = os.environ.get("DAIMON_ANTIGRAVITY_SERIALIZE_ON_STOP", "1").strip().lower()
    return val not in ("0", "false", "no", "off")


def _interval_seconds() -> int:
    raw = os.environ.get("DAIMON_ANTIGRAVITY_MIN_SERIALIZE_INTERVAL", "300").strip()
    try:
        return max(0, int(raw))
    except ValueError:
        return 300


def _safe_name(session_id: str) -> str:
    return session_id.replace("/", "_").replace("\\", "_").replace("..", "_")


def _marker_path(session_id: str) -> Path:
    return lib.state_dir("antigravity") / f"{_safe_name(session_id)}.last-stop"


def _should_spawn(session_id: str) -> bool:
    interval = _interval_seconds()
    if interval <= 0:
        return True
    try:
        lib.state_dir("antigravity").mkdir(parents=True, exist_ok=True)
        marker = _marker_path(session_id)
        if marker.exists() and time.time() - marker.stat().st_mtime < interval:
            return False
        return True
    except OSError:
        return True


def _mark_spawned(session_id: str) -> None:
    if _interval_seconds() <= 0:
        return
    try:
        lib.state_dir("antigravity").mkdir(parents=True, exist_ok=True)
        _marker_path(session_id).write_text(
            str(int(time.time())), encoding="utf-8"
        )
    except OSError:
        pass


def _resolve_cwd(payload: dict) -> str:
    cwd = str(payload.get("cwd") or "").strip()
    if cwd:
        return cwd
    workspaces = payload.get("workspacePaths")
    if isinstance(workspaces, list):
        for entry in workspaces:
            candidate = str(entry or "").strip()
            if candidate:
                return candidate
    return ""


def _session_id_from_path(transcript_path: str) -> str:
    path = Path(transcript_path)
    if path.name in ("transcript.jsonl", "transcript_full.jsonl") and len(path.parents) > 2:
        return path.parents[2].name
    return path.stem


def _has_person_turn(path: Path) -> bool:
    """True when the transcript contains at least one explicit user turn.

    Subagent conversations in Antigravity have no USER_EXPLICIT turn (they open
    with a SYSTEM_MESSAGE step from the parent agent). Skipping them preserves
    daimon's top-level session contract. Non-Antigravity test fixtures without
    `step_index` pass through so generic transcripts are not rejected here.
    """
    saw_antigravity_step = False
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
                    saw_antigravity_step = True
                    if obj.get("source") == "USER_EXPLICIT":
                        return True
    except (OSError, UnicodeDecodeError):
        return False
    return not saw_antigravity_step


def main() -> int:
    if lib is None:
        _fallback_log(f"{TAG}: hook library missing (_daimon_hook_lib.py) - skipped")
        _emit_allow_stop()
        return 0
    if not _enabled():
        _emit_allow_stop()
        return 0

    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        lib.log(f"{TAG}: unparseable stdin payload - skipped")
        _emit_allow_stop()
        return 0
    if not isinstance(payload, dict):
        lib.log(f"{TAG}: stdin payload was not an object - skipped")
        _emit_allow_stop()
        return 0

    transcript_path = str(
        payload.get("transcriptPath") or payload.get("transcript_path") or ""
    ).strip()
    tpath = Path(transcript_path) if transcript_path else None
    if not transcript_path or tpath is None or not tpath.exists():
        lib.log(f"{TAG}: transcript not found ({transcript_path!r}) - skipped")
        _emit_allow_stop()
        return 0

    session_id = str(
        payload.get("conversationId")
        or payload.get("session_id")
        or _session_id_from_path(transcript_path)
    ).strip()
    if not session_id:
        lib.log(f"{TAG}: payload carried no conversationId - skipped")
        _emit_allow_stop()
        return 0

    if not _has_person_turn(tpath):
        lib.log(f"{TAG}: skipped serialize for {session_id} (subagent transcript)")
        _emit_allow_stop()
        return 0

    cwd = _resolve_cwd(payload)
    if not _should_spawn(session_id):
        lib.log(
            f"{TAG}: skipped serialize for {session_id} (throttled) "
            f"(project: {cwd or '?'})"
        )
        _emit_allow_stop()
        return 0

    cli = lib.resolve_cli()
    if cli is None:
        lib.log(f"{TAG}: `daimon` CLI not found - checkpoint skipped")
        _emit_allow_stop()
        return 0

    child_env = lib.project_env(cwd, "antigravity")
    try:
        # `--session` is mandatory: every Antigravity transcript is named
        # `transcript.jsonl` (scars 0046 & 0061).
        if lib.spawn_serialize(
            cli, transcript_path, child_env, session_id=session_id
        ) is False:
            # `is False` (not falsy) on purpose — see scar 0062.
            lib.log(
                f"{TAG}: skipped serialize for {session_id} "
                f"(already in flight) (transcript: {transcript_path})"
            )
            _emit_allow_stop()
            return 0
        _mark_spawned(session_id)
        lib.log(
            f"{TAG}: spawned serialize for {session_id} "
            f"(project: {cwd or '?'}) (transcript: {transcript_path})"
        )
    except OSError as exc:
        lib.log(f"{TAG}: spawn failed ({type(exc).__name__}: {exc})")
    _emit_allow_stop()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        if lib is not None:
            lib.log(f"{TAG}: hook error ({type(exc).__name__}: {exc})")
        else:
            _fallback_log(f"{TAG}: hook error ({type(exc).__name__}: {exc})")
        _emit_allow_stop()
        sys.exit(0)
