"""Tests for Antigravity host integration and Google Gemini API support."""

from __future__ import annotations

import importlib.resources
import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from daimon_briefing.hosts import antigravity_hooks, host_detect, skill_install
from daimon_briefing import cli, config, ledger, provenance, store, transcript
from daimon_briefing.serialize import importer
from daimon_briefing.surfaces import Writer

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOK_DIR = REPO_ROOT / "hook"
START_HOOK = HOOK_DIR / "daimon-antigravity-session-start.py"
STOP_HOOK = HOOK_DIR / "daimon-antigravity-stop.py"
GEMINI_MANAGER = HOOK_DIR / "gemini-hooks.py"


def _pkg_hooks():
    return importlib.resources.files("daimon_briefing._hooks")


def _run_hook(
    script: Path,
    payload: object,
    home: Path,
    *,
    extra_env: dict[str, str] | None = None,
    raw_stdin: str | None = None,
) -> subprocess.CompletedProcess[str]:
    venv_bin = Path(sys.executable).parent
    env = {
        **os.environ,
        "HOME": str(home),
        "PATH": f"{venv_bin}{os.pathsep}{os.environ.get('PATH', '')}",
    }
    if extra_env:
        env.update(extra_env)
    stdin_text = raw_stdin if raw_stdin is not None else json.dumps(payload)
    return subprocess.run(
        [sys.executable, str(script)],
        input=stdin_text,
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


def _agy_transcript_text(turns: int = 6, *, user_source: str = "USER_EXPLICIT") -> str:
    rows = []
    idx = 0
    for i in range(turns):
        rows.append({
            "step_index": idx,
            "source": user_source,
            "type": "USER_INPUT",
            "status": "DONE",
            "created_at": f"2026-12-09T18:{10 + i:02d}:00Z",
            "content": (
                f"<USER_REQUEST>\nDecision {i}: use Gemini API with Antigravity\n"
                "</USER_REQUEST>\n<ADDITIONAL_METADATA>\n"
                "The current local time is: 2026-12-09T12:10:00-06:00.\n"
                "</ADDITIONAL_METADATA>"
            ),
        })
        idx += 1
        rows.append({
            "step_index": idx,
            "source": "MODEL",
            "type": "PLANNER_RESPONSE",
            "status": "DONE",
            "created_at": f"2026-12-09T18:{10 + i:02d}:15Z",
            "thinking": "Internal reasoning hidden from serialized transcript.",
            "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls"}}],
        })
        idx += 1
        rows.append({
            "step_index": idx,
            "source": "MODEL",
            "type": "GENERIC",
            "status": "DONE",
            "created_at": f"2026-12-09T18:{10 + i:02d}:20Z",
            "content": "Command exited with code 0.",
        })
        idx += 1
        rows.append({
            "step_index": idx,
            "source": "MODEL",
            "type": "PLANNER_RESPONSE",
            "status": "DONE",
            "created_at": f"2026-12-09T18:{10 + i:02d}:30Z",
            "content": f"Acknowledged turn {i}: wired shared project memory.",
            "thinking": "Follow-up reasoning.",
        })
        idx += 1
    rows.append({
        "step_index": idx,
        "source": "SYSTEM",
        "type": "SYSTEM_MESSAGE",
        "status": "DONE",
        "created_at": "2026-12-09T18:55:00Z",
        "content": "<SYSTEM_MESSAGE>Subagent notification</SYSTEM_MESSAGE>",
    })
    return "\n".join(json.dumps(r) for r in rows) + "\n"


# ---- packaged hooks & MCP installer -----------------------------------------


def test_antigravity_hooks_install_status_and_remove_preserve_existing_configs(
    tmp_path: Path,
):
    cfg_dir = tmp_path / ".gemini" / "config"
    cfg_dir.mkdir(parents=True)
    hooks_json = cfg_dir / "hooks.json"
    mcp_json = cfg_dir / "mcp_config.json"

    hooks_json.write_text(json.dumps({
        "lint-checker": {
            "PostToolUse": [{
                "matcher": "run_command",
                "hooks": [{"type": "command", "command": "./lint.sh"}],
            }],
        },
    }), encoding="utf-8")
    mcp_json.write_text(json.dumps({
        "mcpServers": {
            "homeassistant": {"command": "ha-mcp", "args": []},
        },
    }), encoding="utf-8")

    assert antigravity_hooks.registration_status(tmp_path) == "UNREGISTERED"

    lines = antigravity_hooks.install(_pkg_hooks(), tmp_path)
    assert any("registered daimon-antigravity-session-start.py" in ln for ln in lines)
    assert antigravity_hooks.registration_status(tmp_path) == "REGISTERED"
    assert antigravity_hooks.mcp_registered(tmp_path) is True

    installed_hooks = json.loads(hooks_json.read_text(encoding="utf-8"))
    assert "lint-checker" in installed_hooks
    assert set(installed_hooks["daimon"]) == {"SessionStart", "Stop"}
    for event_name in ("SessionStart", "Stop"):
        handlers = installed_hooks["daimon"][event_name]
        assert len(handlers) == 1
        assert handlers[0]["type"] == "command"
        assert handlers[0]["timeout"] == 10

    installed_mcp = json.loads(mcp_json.read_text(encoding="utf-8"))
    assert "homeassistant" in installed_mcp["mcpServers"]
    assert "daimon" in installed_mcp["mcpServers"]

    # Idempotent second install
    again = antigravity_hooks.install(_pkg_hooks(), tmp_path)
    assert any("already up to date" in ln for ln in again)

    # Partial state detection
    del installed_hooks["daimon"]["Stop"]
    hooks_json.write_text(json.dumps(installed_hooks), encoding="utf-8")
    assert antigravity_hooks.registration_status(tmp_path) == "PARTIAL"

    # Re-install heals partial registration
    antigravity_hooks.install(_pkg_hooks(), tmp_path)
    assert antigravity_hooks.registration_status(tmp_path) == "REGISTERED"

    # Remove unregisters daimon hooks + MCP server while preserving user entries
    removed = antigravity_hooks.remove(tmp_path)
    assert any("removed 2 daimon" in ln for ln in removed)
    assert antigravity_hooks.registration_status(tmp_path) == "UNREGISTERED"
    assert antigravity_hooks.mcp_registered(tmp_path) is False

    after_hooks = json.loads(hooks_json.read_text(encoding="utf-8"))
    assert "lint-checker" in after_hooks
    assert "daimon" not in after_hooks
    after_mcp = json.loads(mcp_json.read_text(encoding="utf-8"))
    assert "homeassistant" in after_mcp["mcpServers"]
    assert "daimon" not in after_mcp["mcpServers"]
    assert not (cfg_dir / "hooks" / "daimon-mcp-serve.py").exists()
    # Hook scripts remain inert on disk, matching kimi_hooks.remove
    assert (cfg_dir / "hooks" / "daimon-antigravity-session-start.py").exists()


def test_antigravity_installer_refuses_corrupt_json_without_clobbering(
    tmp_path: Path,
):
    cfg_dir = tmp_path / ".gemini" / "config"
    cfg_dir.mkdir(parents=True)
    bad = cfg_dir / "hooks.json"
    bad.write_text("{not valid json", encoding="utf-8")

    with pytest.raises(antigravity_hooks.ConfigError):
        antigravity_hooks.install(_pkg_hooks(), tmp_path)
    assert bad.read_text(encoding="utf-8") == "{not valid json"


def test_google_agents_coexist_under_shared_dot_gemini_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Gemini CLI and Antigravity share ~/.gemini/ and GEMINI.md rules cleanly
    without colliding on hook registrations, MCP configs, or skill folders."""
    monkeypatch.setenv("HOME", str(tmp_path))
    project = tmp_path / "google-workspace"
    project.mkdir()

    # 1. Install Gemini CLI hooks via standalone manager + Antigravity via CLI
    proc = subprocess.run(
        [sys.executable, str(GEMINI_MANAGER), "install"],
        capture_output=True,
        text=True,
        env={**os.environ, "HOME": str(tmp_path)},
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert cli.main(["hooks", "install", "antigravity"]) == 0
    assert cli.main(["hooks", "status"]) == 0

    assert (tmp_path / ".gemini" / "settings.json").is_file()
    assert (tmp_path / ".gemini" / "config" / "hooks.json").is_file()
    assert (tmp_path / ".gemini" / "config" / "mcp_config.json").is_file()

    # 2. Install skills for both Google agents at global and project scopes
    skill_install.install("gemini", project=False, home=tmp_path, cwd=project)
    skill_install.install("antigravity", project=False, home=tmp_path, cwd=project)
    skill_install.install("gemini", project=True, home=tmp_path, cwd=project)
    skill_install.install("antigravity", project=True, home=tmp_path, cwd=project)

    global_rules = (tmp_path / ".gemini" / "GEMINI.md").read_text(encoding="utf-8")
    project_rules = (project / "GEMINI.md").read_text(encoding="utf-8")
    assert global_rules.count("<!-- daimon:skill ") == 2  # one start + one end
    assert project_rules.count("<!-- daimon:skill ") == 2

    assert (tmp_path / ".gemini" / "skills" / "daimon-end" / "SKILL.md").is_file()
    assert (
        tmp_path / ".gemini" / "config" / "skills" / "daimon-end" / "SKILL.md"
    ).is_file()
    assert (project / ".gemini" / "skills" / "daimon-end" / "SKILL.md").is_file()
    assert (project / ".agent" / "skills" / "daimon-end" / "SKILL.md").is_file()

    audit_rows = skill_install.audit(home=tmp_path, cwd=project)
    google_rows = [r for r in audit_rows if r["host"] in ("gemini", "antigravity")]
    assert all(r["state"] == "CURRENT" and not r["drift"] for r in google_rows)


def test_antigravity_rules_warn_above_24kb_cap(tmp_path: Path):
    project = tmp_path / "repo"
    project.mkdir()
    big_rules = project / "GEMINI.md"
    big_rules.write_text("# Existing rules\n" + ("x" * 24100) + "\n", encoding="utf-8")
    lines = skill_install.install("antigravity", project=True, home=tmp_path, cwd=project)
    assert any("24,000 bytes" in ln for ln in lines)


# ---- SessionStart & Stop hook execution -------------------------------------


def test_session_start_injects_briefing_using_workspace_paths_fallback(
    tmp_checkpoint_dir: Path,
    sample_checkpoint: dict,
    tmp_path: Path,
):
    project = tmp_path / "agy-proj"
    project.mkdir()
    store.write_checkpoint(
        "S-agy-1",
        {**sample_checkpoint, "session_id": "S-agy-1"},
        project_dir=str(project),
        writer=Writer.HUMAN,
    )

    proc = _run_hook(
        START_HOOK,
        {
            "conversationId": "conv-123",
            "workspacePaths": [str(project)],
            "hookEventName": "SessionStart",
        },
        tmp_path,
    )
    assert proc.returncode == 0
    out = json.loads(proc.stdout)
    injected = out["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "DAIMON BRIEFING (checkpoint: S-agy-1" in injected


def test_session_start_emits_user_markdown_diagnostic_when_cli_missing(
    tmp_path: Path,
):
    proc = _run_hook(
        START_HOOK,
        {"conversationId": "conv-123", "cwd": str(tmp_path)},
        tmp_path,
        extra_env={"PATH": "/nonexistent"},
    )
    assert proc.returncode == 0
    out = json.loads(proc.stdout)
    sys_msg = out["injectSteps"][0]["systemMessage"]
    assert sys_msg["systemMessage"] == ""
    assert "CLI not found" in sys_msg["metadata"]["user_markdown"]


def test_stop_hook_spawns_serialize_throttles_and_skips_subagents(
    tmp_path: Path,
):
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    argv_log = tmp_path / "spawned.txt"
    fake_daimon = fake_bin / "daimon"
    fake_daimon.write_text(
        "#!/bin/sh\n"
        f'echo "$DAIMON_CAPTURE_HOST|$DAIMON_PROJECT_DIR|$*" >> "{argv_log}"\n',
        encoding="utf-8",
    )
    fake_daimon.chmod(fake_daimon.stat().st_mode | stat.S_IEXEC)

    project = tmp_path / "proj"
    project.mkdir()

    # 1. Subagent transcript (no USER_EXPLICIT step) is skipped
    sub_tx = (
        tmp_path / ".gemini" / "antigravity-cli" / "brain" / "sub-1"
        / ".system_generated" / "logs" / "transcript.jsonl"
    )
    sub_tx.parent.mkdir(parents=True)
    sub_tx.write_text(_agy_transcript_text(turns=2, user_source="SYSTEM"), encoding="utf-8")
    sub_Only = "\n".join(
        ln for ln in sub_tx.read_text(encoding="utf-8").splitlines()
        if '"USER_INPUT"' not in ln
    ) + "\n"
    sub_tx.write_text(sub_Only, encoding="utf-8")

    env = {
        "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
        "DAIMON_ANTIGRAVITY_MIN_SERIALIZE_INTERVAL": "300",
    }
    proc_sub = _run_hook(
        STOP_HOOK,
        {
            "conversationId": "sub-1",
            "transcriptPath": str(sub_tx),
            "workspacePaths": [str(project)],
        },
        tmp_path,
        extra_env=env,
    )
    assert proc_sub.returncode == 0
    assert json.loads(proc_sub.stdout) == {}
    assert not argv_log.exists()

    # 2. Top-level user session spawns detached serialize with --session
    main_tx = (
        tmp_path / ".gemini" / "antigravity-cli" / "brain" / "conv-main"
        / ".system_generated" / "logs" / "transcript.jsonl"
    )
    main_tx.parent.mkdir(parents=True)
    main_tx.write_text(_agy_transcript_text(turns=3), encoding="utf-8")

    proc_first = _run_hook(
        STOP_HOOK,
        {
            "conversationId": "conv-main",
            "transcriptPath": str(main_tx),
            "cwd": str(project),
        },
        tmp_path,
        extra_env=env,
    )
    assert proc_first.returncode == 0
    assert json.loads(proc_first.stdout) == {}

    # Wait briefly for detached shell one-liner
    for _ in range(50):
        if argv_log.exists() and argv_log.read_text(encoding="utf-8").strip():
            break
        import time

        time.sleep(0.02)
    recorded = argv_log.read_text(encoding="utf-8").strip()
    assert f"antigravity|{project}|serialize {main_tx} --session conv-main" == recorded

    # 3. Immediate second Stop within throttle window is skipped
    proc_throttled = _run_hook(
        STOP_HOOK,
        {
            "conversationId": "conv-main",
            "transcriptPath": str(main_tx),
            "cwd": str(project),
        },
        tmp_path,
        extra_env=env,
    )
    assert proc_throttled.returncode == 0
    log_text = (config.log_dir() / "serialize.log").read_text(encoding="utf-8")
    assert "antigravity-stop: spawned serialize for conv-main" in log_text
    assert "antigravity-stop: skipped serialize for conv-main (throttled)" in log_text
    assert ledger._SPAWN_RE.search(
        next(ln for ln in log_text.splitlines() if "spawned serialize" in ln)
    )


# ---- transcript parser, provenance & host detection -------------------------


def test_antigravity_transcript_parses_turns_authorship_ids_and_timestamps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("HOME", str(tmp_path))
    tx = (
        tmp_path / ".gemini" / "antigravity-cli" / "brain" / "conv-42"
        / ".system_generated" / "logs" / "transcript.jsonl"
    )
    tx.parent.mkdir(parents=True)
    tx.write_text(_agy_transcript_text(turns=2), encoding="utf-8")

    detailed = transcript.from_file_detailed(tx)
    assert detailed["coverage"]["adapter"] == "antigravity"
    msgs = detailed["messages"]
    assert len(msgs) == 6
    assert msgs[0] == {
        "role": "user",
        "content": "Decision 0: use Gemini API with Antigravity",
        "authored_by": "person",
        "id": "agy-S0",
    }
    assert "<ADDITIONAL_METADATA>" not in msgs[0]["content"]
    assert msgs[1] == {
        "role": "tool", "content": "run_command", "tool_call": True,
        "authored_by": "host", "id": "agy-S1-call-1",
    }
    assert msgs[2] == {
        "role": "assistant",
        "content": "Acknowledged turn 0: wired shared project memory.",
        "authored_by": "host",
        "id": "agy-S3",
    }
    assert transcript.last_timestamp(tx) == "2026-12-09T18:55:00Z"

    # Provenance & source resolution
    assert provenance.infer_host(tx, home=tmp_path) == ("antigravity", "managed")
    assert provenance.session_key(tx, host="antigravity") == "conv-42"
    assert provenance.unsupported_import_host(tx, home=tmp_path) is None
    # Non-Antigravity ~/.gemini paths remain classified as Gemini CLI
    gem_tx = tmp_path / ".gemini" / "tmp" / "chats" / "session-1.json"
    assert provenance.unsupported_import_host(gem_tx, home=tmp_path) == "gemini"

    resolver = provenance.SourceResolver(home=tmp_path)
    src = provenance.capture_source_ref("conv-42", tx, home=tmp_path)
    assert src == {
        "version": 1,
        "host": "antigravity",
        "session_id": "conv-42",
        "locator": "managed",
    }
    resolved = resolver.resolve(src)
    assert resolved.state == "resolved" and resolved.path == tx

    # Live Antigravity 1.5.27 writes both transcript_full.jsonl and
    # transcript.jsonl (and passes transcript_full.jsonl as transcriptPath):
    # resolution prefers transcript_full.jsonl without reporting ambiguous.
    tx_full = tx.with_name("transcript_full.jsonl")
    tx_full.write_text(tx.read_text(encoding="utf-8"), encoding="utf-8")
    (tx.parent / "transcript_other.jsonl").write_text("{}\n", encoding="utf-8")
    resolved_full = resolver.resolve(src)
    assert resolved_full.state == "resolved" and resolved_full.path == tx_full
    assert resolver.transcripts("antigravity").files == [tx_full]

    # Import plan accepts path-given Antigravity transcript with explicit --project
    project = tmp_path / "proj"
    project.mkdir()
    tx_long = (
        tmp_path / ".gemini" / "antigravity-cli" / "brain" / "conv-import"
        / ".system_generated" / "logs" / "transcript.jsonl"
    )
    tx_long.parent.mkdir(parents=True)
    tx_long.write_text(_agy_transcript_text(turns=6), encoding="utf-8")
    plan = importer.plan_import(
        str(project),
        [tx_long],
        now=1_900_000_000.0,
        log_text="",
        live_session_id=None,
        explicit_project=True,
    )
    assert len(plan.sessions) == 1
    assert plan.sessions[0].host == "antigravity"
    assert plan.sessions[0].session_id == "conv-import"


def test_host_detect_finds_antigravity_cli_desktop_ide_and_binary(tmp_path: Path):
    for subdir in (".gemini/antigravity-cli", ".gemini/antigravity", ".gemini/antigravity-ide"):
        home = tmp_path / subdir.replace("/", "_")
        (home / subdir).mkdir(parents=True)
        found = {h.name: h for h in host_detect.detect(home, kind="hook", path_env="")}
        assert found["antigravity"].present is True
        assert found["antigravity"].wirable is True

    bin_dir = tmp_path / "agy_bin"
    bin_dir.mkdir()
    agy = bin_dir / "agy"
    agy.write_text("#!/bin/sh\n", encoding="utf-8")
    agy.chmod(0o755)
    empty_home = tmp_path / "empty_home"
    empty_home.mkdir()
    found_bin = {
        h.name: h
        for h in host_detect.detect(empty_home, kind="hook", path_env=str(bin_dir))
    }
    assert found_bin["antigravity"].present is True
    assert found_bin["antigravity"].signal == "agy on PATH"


def test_session_start_sweeps_tail_turn_skipped_by_stop_throttle(
    tmp_checkpoint_dir: Path,
    sample_checkpoint: dict,
    tmp_path: Path,
):
    """When a session's final turns fall inside Stop's 300s throttle window,
    the next SessionStart in that project sweeps and serializes the stale
    transcript while ignoring sessions from other projects and subagents."""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    argv_log = tmp_path / "spawned.txt"
    fake_daimon = fake_bin / "daimon"
    fake_daimon.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "brief" ]; then echo "briefing ok"; exit 0; fi\n'
        'if [ "$1" = "heal" ]; then exit 0; fi\n'
        f'echo "$DAIMON_CAPTURE_HOST|$DAIMON_PROJECT_DIR|$*" >> "{argv_log}"\n',
        encoding="utf-8",
    )
    fake_daimon.chmod(fake_daimon.stat().st_mode | stat.S_IEXEC)

    project_a = tmp_path / "proj-a"
    project_b = tmp_path / "proj-b"
    project_a.mkdir()
    project_b.mkdir()

    env = {
        "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
        "DAIMON_ANTIGRAVITY_MIN_SERIALIZE_INTERVAL": "300",
    }

    # 1. Session `conv-a` runs Turn 1 in project_a -> Stop spawns serialize
    tx_a = (
        tmp_path / ".gemini" / "antigravity-cli" / "brain" / "conv-a"
        / ".system_generated" / "logs" / "transcript.jsonl"
    )
    tx_a.parent.mkdir(parents=True)
    tx_a.write_text(_agy_transcript_text(turns=2), encoding="utf-8")

    assert _run_hook(
        STOP_HOOK,
        {"conversationId": "conv-a", "transcriptPath": str(tx_a), "cwd": str(project_a)},
        tmp_path,
        extra_env=env,
    ).returncode == 0

    for _ in range(50):
        if argv_log.exists() and argv_log.read_text(encoding="utf-8").strip():
            break
        time.sleep(0.02)
    assert "serialize" in argv_log.read_text(encoding="utf-8")
    argv_log.unlink()

    # Simulate Turn 1's checkpoint landing on disk at t = now - 120s
    ckpt_a = tmp_checkpoint_dir / "conv-a.json"
    store.write_checkpoint(
        "conv-a",
        {**sample_checkpoint, "session_id": "conv-a"},
        project_dir=str(project_a),
        writer=Writer.HUMAN,
    )
    t1 = time.time() - 120
    os.utime(ckpt_a, (t1, t1))

    # 2. User works 2 more minutes inside the 300s throttle window, then exits.
    #    transcript.jsonl mtime (now - 10s) is newer than ckpt_a (now - 120s),
    #    and Stop throttles the save.
    tx_a.write_text(_agy_transcript_text(turns=4), encoding="utf-8")
    t2 = time.time() - 10
    os.utime(tx_a, (t2, t2))
    assert _run_hook(
        STOP_HOOK,
        {"conversationId": "conv-a", "transcriptPath": str(tx_a), "cwd": str(project_a)},
        tmp_path,
        extra_env=env,
    ).returncode == 0
    assert not argv_log.exists()  # throttled!

    # 3. Starting a new session in project_b MUST NOT sweep project_a's session
    tx_b_new = (
        tmp_path / ".gemini" / "antigravity-cli" / "brain" / "conv-b-new"
        / ".system_generated" / "logs" / "transcript.jsonl"
    )
    assert _run_hook(
        START_HOOK,
        {
            "conversationId": "conv-b-new",
            "transcriptPath": str(tx_b_new),
            "cwd": str(project_b),
        },
        tmp_path,
        extra_env=env,
    ).returncode == 0
    time.sleep(0.1)
    # The start hook registers project_b (`register-project`); it must not
    # sweep project_a's session (`serialize`).
    assert not argv_log.exists() or "serialize" not in argv_log.read_text(
        encoding="utf-8")

    # 4. Starting a new session in project_a sweeps and captures conv-a's tail!
    tx_a_new = (
        tmp_path / ".gemini" / "antigravity-cli" / "brain" / "conv-a-new"
        / ".system_generated" / "logs" / "transcript.jsonl"
    )
    proc_start = _run_hook(
        START_HOOK,
        {
            "conversationId": "conv-a-new",
            "transcriptPath": str(tx_a_new),
            "cwd": str(project_a),
        },
        tmp_path,
        extra_env=env,
    )
    assert proc_start.returncode == 0
    assert "team" not in (config.log_dir() / "serialize.log").read_text(encoding="utf-8")

    # SessionStart launches register-project and serialize independently.
    # Wait for the sweep itself, since registration can write the first line.
    swept = []
    for _ in range(50):
        if argv_log.exists():
            swept = [ln for ln in argv_log.read_text(encoding="utf-8").splitlines()
                     if "register-project" not in ln]
            if swept:
                break
        time.sleep(0.02)
    assert swept == [f"antigravity|{project_a}|serialize {tx_a} --session conv-a"]
    log_text = (config.log_dir() / "serialize.log").read_text(encoding="utf-8")
    assert (
        f"session-start: spawned serialize for conv-a "
        f"(reason: catch-up-orphan, project: {project_a}) (transcript: {tx_a})"
    ) in log_text


def test_antigravity_cli_remove_and_edge_branches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    custom_cfg = tmp_path / "custom-agy-cfg"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_HOME", str(custom_cfg))

    # Remove on absent files succeeds cleanly
    assert antigravity_hooks.registration_status(tmp_path) == "UNREGISTERED"
    absent_lines = antigravity_hooks.remove(tmp_path)
    assert any("does not exist" in ln for ln in absent_lines)

    # Blank JSON files & disabled daimon group with sibling user handler
    custom_cfg.mkdir(parents=True)
    hooks_json = custom_cfg / "hooks.json"
    mcp_json = custom_cfg / "mcp_config.json"
    hooks_json.write_text("   \n", encoding="utf-8")
    mcp_json.write_text("", encoding="utf-8")
    assert antigravity_hooks.install(_pkg_hooks(), tmp_path)

    # Disabled group reads as UNREGISTERED, and re-install re-enables it while
    # keeping sibling handlers inside the daimon group
    data = json.loads(hooks_json.read_text(encoding="utf-8"))
    data["daimon"]["enabled"] = False
    data["daimon"]["SessionStart"].append({"type": "command", "command": "./custom.sh"})
    data["daimon"]["SessionStart"].append("non-dict-handler")
    data["non-dict-group"] = "ignored"
    hooks_json.write_text(json.dumps(data), encoding="utf-8")
    assert antigravity_hooks.registration_status(tmp_path) == "UNREGISTERED"

    antigravity_hooks.install(_pkg_hooks(), tmp_path)
    assert antigravity_hooks.registration_status(tmp_path) == "REGISTERED"

    # CLI remove path + second remove when no daimon entries remain
    assert cli.main(["hooks", "remove", "antigravity"]) == 0
    no_entry_lines = antigravity_hooks.remove(tmp_path)
    assert any("no daimon entries found" in ln for ln in no_entry_lines)
    assert any("no daimon entry found" in ln for ln in no_entry_lines)

    # Error branches: non-dict top-level, bad mcpServers, bad group, bad event list
    hooks_json.write_text("[]", encoding="utf-8")
    assert antigravity_hooks.registration_status(tmp_path) == "UNREGISTERED"
    assert cli.main(["hooks", "install", "antigravity"]) == 1
    assert cli.main(["hooks", "remove", "antigravity"]) == 1

    hooks_json.write_text('{"daimon": "bad"}', encoding="utf-8")
    with pytest.raises(antigravity_hooks.ConfigError):
        antigravity_hooks.install(_pkg_hooks(), tmp_path)

    hooks_json.write_text('{"daimon": {"SessionStart": "bad"}}', encoding="utf-8")
    with pytest.raises(antigravity_hooks.ConfigError):
        antigravity_hooks.install(_pkg_hooks(), tmp_path)

    hooks_json.write_text("{}", encoding="utf-8")
    mcp_json.write_text('{"mcpServers": []}', encoding="utf-8")
    assert antigravity_hooks.mcp_registered(tmp_path) is False
    with pytest.raises(antigravity_hooks.ConfigError):
        antigravity_hooks.install(_pkg_hooks(), tmp_path)
    mcp_json.write_text("{corrupt", encoding="utf-8")
    assert antigravity_hooks.mcp_registered(tmp_path) is False

    # OSError read branch (e.g. hooks.json replaced by a directory)
    hooks_json.unlink()
    hooks_json.mkdir()
    with pytest.raises(antigravity_hooks.ConfigError):
        antigravity_hooks._load_json_object(hooks_json)
    hooks_json.rmdir()

    # Provenance glob returns only existing files (empty when absent on disk)
    empty_resolver = provenance.SourceResolver(home=tmp_path)
    absent_ref = {
        "version": 1,
        "host": "antigravity",
        "session_id": "conv-missing",
        "locator": "managed",
    }
    assert empty_resolver._candidates(absent_ref) == []
    assert empty_resolver.resolve(absent_ref).state == "absent-local"

    # Transcript parser edge cases: unwrapped user text, CANCELED planner row,
    # empty content rows, SYSTEM/unknown user authorship, line-based fallback ID,
    # and large (>64KB) transcript last_timestamp fallback
    edge_jsonl = "\n".join(json.dumps(r) for r in [
        {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "Plain unwrapped prompt"},
        {"step_index": 1, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "   "},
        {"step_index": 2, "source": "SYSTEM", "type": "USER_INPUT", "content": "Injected system prompt"},
        {"step_index": 3, "source": "OTHER", "type": "USER_INPUT", "content": "Unknown origin prompt"},
        {"step_index": 4, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "CANCELED", "content": "Canceled draft"},
        {"step_index": 5, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "content": "   "},
        {"step_index": -1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "content": "Fallback line ID reply"},
    ]) + "\n"
    parsed = transcript._from_jsonl(edge_jsonl, antigravity=True)
    assert [m["authored_by"] for m in parsed] == ["person", "host", "unknown", "host"]
    assert parsed[0]["content"] == "Plain unwrapped prompt"
    assert parsed[-1]["id"] == "agy-L7"
    assert transcript.antigravity_authored_by("assistant", "USER_EXPLICIT") == "host"
    assert provenance.normalize_host("agy") == "antigravity"

    big_tx = tmp_path / "big_agy.jsonl"
    big_tx.write_text(
        json.dumps({
            "step_index": 0,
            "source": "USER_EXPLICIT",
            "type": "USER_INPUT",
            "created_at": "2026-12-09T19:00:00Z",
            "content": "opening turn",
        }) + "\n" + (
            json.dumps({
                "step_index": 1,
                "source": "MODEL",
                "type": "GENERIC",
                "content": "x" * 70000,
            }) + "\n"
        ),
        encoding="utf-8",
    )
    assert transcript.last_timestamp(big_tx) == "2026-12-09T19:00:00Z"



# ---- sweep attribution and serialize.log keys (hook library) ----------------

def _load_hook_lib():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "_daimon_hook_lib_agy", HOOK_DIR / "_daimon_hook_lib.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sweep_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sids):
    """A brain dir holding one recent person-turn transcript per sid, plus an
    empty log dir and checkpoint dir. Returns (lib, current_path, spawned)."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "ckpt"))
    brain = tmp_path / ".gemini" / "antigravity-cli" / "brain"
    for sid in (*sids, "conv-now"):
        tx = brain / sid / ".system_generated" / "logs" / "transcript.jsonl"
        tx.parent.mkdir(parents=True)
        tx.write_text(_agy_transcript_text(turns=2), encoding="utf-8")
    lib = _load_hook_lib()
    spawned: list[str] = []
    monkeypatch.setattr(
        lib, "spawn_serialize",
        lambda cli, path, env, session_id=None: spawned.append(session_id),
    )
    current = brain / "conv-now" / ".system_generated" / "logs" / "transcript.jsonl"
    return lib, current, spawned


def test_sweep_skips_a_session_whose_project_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """All workspaces share one brain dir. A session with no Stop log line and
    no summaries row cannot be attributed, so it must not be filed under the
    project that happens to be open now."""
    project = tmp_path / "proj-a"
    project.mkdir()
    lib, current, spawned = _sweep_fixture(tmp_path, monkeypatch, ["conv-orphan"])
    lib._sweep_antigravity_orphans("daimon", str(project), "conv-now", current)
    assert spawned == []


def test_sweep_skips_everything_when_the_current_project_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    project = tmp_path / "proj-a"
    project.mkdir()
    lib, current, spawned = _sweep_fixture(tmp_path, monkeypatch, ["conv-a"])
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "serialize.log").write_text(
        f"2026-12-09T10:00:00 antigravity-stop: spawned serialize for conv-a "
        f"(project: {project}) (transcript: /x/transcript.jsonl)\n",
        encoding="utf-8",
    )
    lib._sweep_antigravity_orphans("daimon", "", "conv-now", current)
    assert spawned == []
    lib._sweep_antigravity_orphans("daimon", str(project), "conv-now", current)
    assert spawned == ["conv-a"]


def test_project_log_regex_keeps_a_path_containing_a_closing_paren(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    odd = tmp_path / "work (old)" / "proj"
    odd.mkdir(parents=True)
    lib, current, spawned = _sweep_fixture(tmp_path, monkeypatch, ["conv-a"])
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "serialize.log").write_text(
        f"2026-12-09T10:00:00 antigravity-stop: spawned serialize for conv-a "
        f"(project: {odd}) (transcript: /x/transcript.jsonl)\n"
        f"2026-12-09T10:01:00 antigravity-stop: skipped serialize for conv-b "
        f"(throttled) (project: {odd})\n",
        encoding="utf-8",
    )
    projects, _ = lib._antigravity_session_projects(current.parents[3])
    assert projects["conv-a"] == {os.path.realpath(odd)}
    assert projects["conv-b"] == {os.path.realpath(odd)}
    lib._sweep_antigravity_orphans("daimon", str(odd), "conv-now", current)
    assert spawned == ["conv-a"]


def test_failed_stems_key_antigravity_and_kimi_transcripts_by_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Both hosts name every transcript the same (`transcript.jsonl` /
    `wire.jsonl`), so a failure must be keyed by the enclosing session."""
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path))
    agy = "/b/agy-sid/.system_generated/logs/transcript.jsonl"
    kimi = "/k/kimi-sid/agents/main/wire.jsonl"
    (tmp_path / "serialize.log").write_text(
        f"error: boom (transcript: {agy}) after 3s\n"
        f"error: boom (transcript: {kimi}) after 3s\n",
        encoding="utf-8",
    )
    stems = _load_hook_lib()._failed_session_stems()
    assert {"agy-sid", "kimi-sid"} <= stems
    assert "transcript" not in stems and "wire" not in stems


def test_planner_keeps_text_and_calls_and_does_not_guess_the_result(tmp_path):
    tx = tmp_path / "transcript.jsonl"
    rows = [
        {"type": "PLANNER_RESPONSE", "source": "MODEL", "step_index": 4,
         "content": "before", "tool_calls": [None,
             {"name": "run_command", "args": {"CommandLine": "daimon recall PRIVATE"}},
             {"name": "edit", "args": {"CommandLine": "daimon brief"}}]},
        {"type": "GENERIC", "source": "MODEL", "step_index": 5, "content": "private dump"},
        {"type": "PLANNER_RESPONSE", "source": "MODEL", "step_index": 6,
         "status": "CANCELED", "tool_calls": [{"name": "edit"}]}]
    tx.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    msgs = transcript.from_file(tx)
    assert [m["content"] for m in msgs] == ["before", "run_command", "edit"]
    assert len({m["id"] for m in msgs}) == 3
    assert msgs[1]["daimon_output"] and not msgs[2].get("daimon_output")
    assert all(m["tool_call"] and m["authored_by"] == "host" for m in msgs[1:])
