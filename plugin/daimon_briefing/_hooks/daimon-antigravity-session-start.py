#!/usr/bin/env python3
"""Antigravity SessionStart hook: inject the latest daimon briefing as context.

Antigravity hook contract (hooks.json, protojson camelCase):
- stdin carries JSON with conversationId, workspacePaths, transcriptPath,
  artifactDirectoryPath, modelName, hookEventName, and cwd.
- stdout must be strict protojson matching SessionStart's result schema:
  unrecognized top-level keys or plain text fail deserialization.
- Model-visible context rides:
    {"injectSteps": [{"systemMessage": {"systemMessage": <text>}}]}
  Operator-only diagnostics ride user_markdown with an empty systemMessage so
  the model context stays clean:
    {"injectSteps": [{"systemMessage": {"systemMessage": "",
                                        "metadata": {"user_markdown": <msg>}}}]}
  When nothing is emitted, `{}` is valid silent output.
- SessionStart is fail-open: always exit 0.

Reuses the shared stdlib `_daimon_hook_lib.py` runtime used by the Gemini CLI,
Codex, and Kimi hooks, so Gemini CLI and Antigravity can coexist cleanly on the
same machine and share project checkpoints.
"""

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import _daimon_hook_lib as lib
except Exception:  # noqa: BLE001 — missing/corrupt lib must never crash the hook
    lib = None

TIMEOUT = 8  # seconds; the installed Antigravity hook timeout is 10 s


def _emit_empty() -> None:
    print("{}")


def _emit_context(text: str) -> None:
    print(json.dumps({
        "injectSteps": [
            {"systemMessage": {"systemMessage": text}},
        ],
    }))


def _emit_message(text: str) -> None:
    """Operator-facing diagnostic shown inline via metadata.user_markdown
    without injecting error text into the model's system prompt."""
    print(json.dumps({
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": "",
                    "metadata": {"user_markdown": text},
                },
            },
        ],
    }))


def _resolve_cwd(data: dict) -> str:
    cwd = str(data.get("cwd") or "").strip()
    if cwd:
        return cwd
    workspaces = data.get("workspacePaths")
    if isinstance(workspaces, list):
        for entry in workspaces:
            candidate = str(entry or "").strip()
            if candidate:
                return candidate
    return ""


def _emit_briefing(cwd: str, cli: str | None) -> bool:
    """Return True if JSON was already printed to stdout."""
    if cli is None:
        _emit_message(
            "daimon: `daimon` CLI not found — briefing skipped. Install it: "
            "uv tool install 'daimon-briefing[pretty]'"
        )
        return True

    try:
        proc = lib.run_brief(cli, cwd, "antigravity", timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        _emit_message(
            f"daimon: `daimon brief` timed out after {TIMEOUT}s — briefing skipped"
        )
        return True

    text = lib.injectable(proc.stdout)
    if proc.returncode != 0:
        err = (proc.stderr or "").strip().splitlines()
        msg = f"daimon: brief failed (exit {proc.returncode})"
        _emit_message(msg + (f": {err[0]}" if err else ""))
        return True
    if not text:
        return False

    _emit_context(text)
    return True


def main() -> int:
    if lib is None:
        _emit_message(
            "daimon: hook library missing (_daimon_hook_lib.py) - briefing skipped"
        )
        return 0
    if lib.disabled():
        _emit_empty()
        return 0

    data = lib.payload()
    cwd = _resolve_cwd(data)
    session_id = str(
        data.get("conversationId") or data.get("session_id") or ""
    ).strip()
    transcript_path = str(
        data.get("transcriptPath") or data.get("transcript_path") or ""
    ).strip()
    cli = lib.resolve_cli()
    emitted = False
    try:
        emitted = _emit_briefing(cwd, cli)
    except Exception as exc:  # fail-open, but say so
        _emit_message(
            f"daimon: hook error - briefing skipped ({type(exc).__name__}: {exc})"
        )
        emitted = True
    if not emitted:
        _emit_empty()
    lib.register_project(cli, cwd, "antigravity")
    lib.spawn_heal(cli, cwd)
    # Catch-up sweep for sessions whose final turns landed inside the Stop
    # hook's throttle window (Antigravity has no SessionEnd event).
    lib.sweep_orphans(cli, cwd, session_id, transcript_path, host="antigravity")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        _emit_message(
            f"daimon: hook error - briefing skipped ({type(exc).__name__}: {exc})"
        )
        sys.exit(0)
