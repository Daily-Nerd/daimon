"""#1606: the model CLI child that serialize spawns runs with no tool, no
settings and its own temp dir, decided in one place (_isolate_argv, _call_env),
each flag only when the one help probe lists it."""
import os

import pytest

from daimon_briefing.serialize import llm

HELP_ALL = ("  --no-session-persistence  x\n  --tools <tools...>  y\n"
            "  --setting-sources <sources>  z\n")
HELP_OLD = "  --no-session-persistence  x\n"
HELP_NEAR = "  --no-session-persistence  x\n  --tools-extra  y\n"
MSG = [{"role": "user", "content": "hi"}]


def _run(monkeypatch, command, help_text, tmp_path=None):
    monkeypatch.setattr(llm, "_claude_help_text", lambda exe: help_text)
    monkeypatch.setattr(llm.shutil, "which", lambda b: "/usr/bin/" + b)
    seen = {}

    def fake(argv, stdin_text, timeout, env, cwd):
        seen.update(argv=argv, env=env, cwd=cwd,
                    tmp_existed=os.path.isdir(env.get("CLAUDE_CODE_TMPDIR", "")))
        return 0, '{"result":"ok"}', ""
    monkeypatch.setattr(llm, "_run_command", fake)
    llm._chat_command(MSG, deadline=None,
                      resolved=(command, "json:result", "stdin"))
    return seen


def test_preset_gets_tools_and_settings_flags_when_listed(monkeypatch):
    seen = _run(monkeypatch, llm.CLAUDE_CLI.command, HELP_ALL)
    assert seen["argv"] == [
        "claude", "--tools=", "--setting-sources=", "--no-session-persistence",
        "-p", "--model", "haiku", "--output-format", "json",
        "--strict-mcp-config"]


@pytest.mark.parametrize("help_text", [HELP_OLD, HELP_NEAR])
def test_older_claude_is_unchanged(monkeypatch, help_text):
    seen = _run(monkeypatch, llm.CLAUDE_CLI.command, help_text)
    assert seen["argv"] == ["claude", "--no-session-persistence", "-p",
                            "--model", "haiku", "--output-format", "json",
                            "--strict-mcp-config"]


def test_each_flag_is_added_on_its_own(monkeypatch):
    help_text = HELP_OLD + "  --tools <tools...>  y\n"
    argv = _run(monkeypatch, llm.CLAUDE_CLI.command, help_text)["argv"]
    assert "--tools=" in argv and "--setting-sources=" not in argv


def test_probe_failure_adds_nothing(monkeypatch):
    def boom(exe):
        raise FileNotFoundError("no claude")
    monkeypatch.setattr(llm, "_claude_help_text", boom)
    monkeypatch.setattr(llm.shutil, "which", lambda b: "/usr/bin/" + b)
    argv = llm._isolate_argv(["claude", "-p"], llm.CLAUDE_CLI.command)
    assert argv == ["claude", "-p"]


def test_one_probe_serves_every_flag(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "_claude_help_text",
                        lambda exe: calls.append(exe) or HELP_ALL)
    monkeypatch.setattr(llm.shutil, "which", lambda b: "/usr/bin/" + b)
    cmd = llm.CLAUDE_CLI.command
    argv = llm._isolate_argv(llm._preset_argv(cmd.split()), cmd)
    assert "--tools=" in argv and "--no-session-persistence" in argv
    assert calls == ["/usr/bin/claude"]


def test_explicit_command_is_not_isolated(monkeypatch):
    seen = _run(monkeypatch, "claude -p --model sonnet", HELP_ALL)
    assert "--tools=" not in seen["argv"]
    assert "--setting-sources=" not in seen["argv"]
    assert "CLAUDE_CODE_TMPDIR" not in seen["env"]


def test_temp_dir_is_under_host_tmpdir_and_removed(monkeypatch, tmp_path):
    host = tmp_path / "host-tmp"
    host.mkdir()
    monkeypatch.setenv("TMPDIR", str(host))
    monkeypatch.setattr(llm.tempfile, "tempdir", None)
    seen = _run(monkeypatch, llm.CLAUDE_CLI.command, HELP_ALL)
    tmp = seen["env"]["CLAUDE_CODE_TMPDIR"]
    assert tmp.startswith(str(host) + os.sep)
    assert tmp.startswith(seen["cwd"] + os.sep)
    assert seen["tmp_existed"] is True
    assert not os.path.exists(seen["cwd"]) and not os.path.exists(tmp)


def test_effective_command_shows_isolation_for_the_preset_only(monkeypatch):
    monkeypatch.setattr(llm, "_claude_help_text", lambda exe: HELP_ALL)
    monkeypatch.setattr(llm.shutil, "which", lambda b: "/usr/bin/" + b)
    assert "--tools=" in llm.effective_command(llm.CLAUDE_CLI.command)
    assert "--tools=" not in llm.effective_command("claude -p")


def test_codex_row_has_no_isolation_flags_by_design():
    assert llm.CODEX_CLI.isolation_flags == ()
    assert llm.CODEX_CLI.tmpdir_env is None
