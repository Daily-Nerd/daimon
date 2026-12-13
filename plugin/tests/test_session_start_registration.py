"""Every host registers the project at session start (#1560).

The hook scripts are run the way each host runs them (payload JSON on stdin,
the real `daimon` on PATH, a tmp checkpoint dir). The one contract: a project
the host starts a session in has a bucket afterwards, and the bucket holds its
`root` record and nothing else, so no recall or briefing can return anything
from it.

A host that cannot register has an explicit row in `UNSUPPORTED`, and the host
table in the docs names it; a new host fails the census until it is in one or
the other.
"""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from daimon_briefing import store

ROOT = Path(__file__).resolve().parents[2]
HOOK_DIR = ROOT / "hook"
VENV_BIN = Path(sys.executable).parent
CWD = "/p/session-start-new"

# script, payload factory. The scripts that run at a host's session start, plus
# Kimi's first-prompt hook (Kimi has no session-start channel).
SESSION_START = {
    "claude-code": "daimon-session-brief.py",
    "codex": "daimon-codex-session-start.py",
    "gemini": "daimon-gemini-session-start.py",
    "antigravity": "daimon-antigravity-session-start.py",
    "kimi": "daimon-kimi-user-prompt-submit.py",
}
# Hosts with no event that fires when a session starts and no first-prompt
# hook that could stand in for it, each with the reason.
UNSUPPORTED = {
    "windsurf": "Cascade has no session-start-equivalent event",
}


def _payload(host):
    base = {"cwd": CWD, "session_id": "S-new"}
    if host == "kimi":
        return {**base, "hook_event_name": "UserPromptSubmit",
                "client_type": "kimi_code_cli",
                "prompt": [{"type": "text", "text": "hello"}],
                "is_steer": False}
    return {**base, "source": "startup"}


def _settled(path, timeout=15.0):
    """The hook starts `register-project` detached and returns at once, so a
    test waits for the child's effect here, never in the hook."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_dir() and (path / "root").is_file():
            return True
        time.sleep(0.05)
    return False


def _run(script, payload, tmp_path, extra_env=None):
    env = {
        **os.environ,
        "PATH": f"{VENV_BIN}{os.pathsep}{os.environ.get('PATH', '')}",
        "HOME": str(tmp_path),
        "DAIMON_LOG_DIR": str(tmp_path / "logs"),
    }
    env.pop("KIMI_CODE_HOME", None)
    env.update(extra_env or {})
    return subprocess.run(
        [sys.executable, str(HOOK_DIR / script)], input=json.dumps(payload),
        capture_output=True, text=True, env=env, timeout=60)


@pytest.mark.parametrize("host", sorted(SESSION_START))
def test_a_session_start_registers_the_project_and_writes_no_memory(
        host, tmp_checkpoint_dir, tmp_path):
    proc = _run(SESSION_START[host], _payload(host), tmp_path)
    assert proc.returncode == 0, proc.stderr
    bucket = tmp_checkpoint_dir / store.bucket_of(CWD)
    assert _settled(bucket), f"{host}: no bucket after session start"
    assert sorted(p.name for p in bucket.iterdir()) == ["root"]
    assert not list(tmp_checkpoint_dir.glob("*.json"))
    assert [b["slug"] for b in store.list_buckets()] == [bucket.name]
    assert store.list_buckets()[0]["checkpoint"] is None


@pytest.mark.parametrize("host", sorted(SESSION_START))
def test_a_session_start_under_the_kill_switch_creates_nothing(
        host, tmp_checkpoint_dir, tmp_path):
    proc = _run(SESSION_START[host], _payload(host), tmp_path,
                {"DAIMON_DISABLE": "1"})
    assert proc.returncode == 0, proc.stderr
    assert not tmp_checkpoint_dir.exists() or not any(
        tmp_checkpoint_dir.iterdir())


@pytest.mark.skipif(sys.platform == "win32" or (
    hasattr(os, "geteuid") and os.geteuid() == 0), reason="mode bits")
@pytest.mark.parametrize("host", sorted(SESSION_START))
def test_a_session_start_on_an_unwritable_store_still_exits_0(
        host, tmp_checkpoint_dir, tmp_path):
    tmp_checkpoint_dir.mkdir(parents=True)
    tmp_checkpoint_dir.chmod(0o555)
    try:
        proc = _run(SESSION_START[host], _payload(host), tmp_path)
    finally:
        tmp_checkpoint_dir.chmod(0o755)
    assert proc.returncode == 0
    assert "Traceback" not in proc.stderr


# ---- the census: no host is left out ----------------------------------------

def _hook_text(name):
    return (HOOK_DIR / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("host", sorted(SESSION_START))
def test_every_session_start_script_calls_the_one_registration(host):
    text = _hook_text(SESSION_START[host])
    assert re.search(r"lib\.register_project\(cli, cwd, \"%s\"\)" % host,
                     text), f"{SESSION_START[host]} does not register"


def test_every_host_with_a_session_start_hook_is_covered():
    scripts = {p.name for p in HOOK_DIR.glob("daimon-*session-start*.py")}
    scripts.add("daimon-session-brief.py")
    assert scripts <= set(SESSION_START.values()), (
        "a session-start hook this suite does not know: "
        f"{sorted(scripts - set(SESSION_START.values()))}")


def test_every_host_the_docs_table_lists_is_registered_or_unsupported():
    table = (ROOT / "website" / "docs" / "hosts" / "index.md").read_text(
        encoding="utf-8")
    section = table.split("## Project registration", 1)[1]
    rows = {m.group(1).strip().lower()
            for m in re.finditer(r"^\| ([^|]+?) \|", section, re.M)}
    covered = {"claude code": "claude-code", "codex": "codex",
               "gemini cli": "gemini", "antigravity": "antigravity",
               "kimi code": "kimi", "windsurf (cascade)": "windsurf"}
    for row, key in covered.items():
        assert row in rows, f"{row} has no row in the registration table"
        assert key in SESSION_START or key in UNSUPPORTED
    for key in UNSUPPORTED:
        assert "unsupported" in section.lower()


def test_the_hook_mirror_carries_the_registration():
    mirror = ROOT / "plugin" / "daimon_briefing" / "_hooks"
    assert (mirror / "_daimon_hook_lib.py").read_text(encoding="utf-8") == \
        _hook_text("_daimon_hook_lib.py")
