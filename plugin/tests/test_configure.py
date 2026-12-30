import os

import pytest

from daimon_briefing import configure, render
from daimon_briefing.serialize import llm


_LLM_VARS = (
    "DAIMON_LLM_BACKEND",
    "DAIMON_LLM_API_KEY", "LITELLM_API_KEY",
    "DAIMON_LLM_MODEL", "LITELLM_MODEL",
    "DAIMON_LLM_BASE_URL", "LITELLM_BASE_URL",
    "DAIMON_LLM_COMMAND", "DAIMON_LLM_COMMAND_OUTPUT", "DAIMON_LLM_COMMAND_INPUT",
    "DAIMON_LLM_COMMAND_FALLBACK", "DAIMON_LLM_COMMAND_FALLBACK_OUTPUT",
    "DAIMON_LLM_COMMAND_FALLBACK_INPUT",
)


@pytest.fixture
def clean_llm_env(monkeypatch):
    """Start from a known-empty LLM config so the host env can't leak in.
    The autouse conftest fixture already points DAIMON_ENV_FILE at a
    nonexistent path, so only process env needs clearing."""
    for var in _LLM_VARS:
        monkeypatch.delenv(var, raising=False)
    return monkeypatch


def _set_claude(monkeypatch, present):
    """Patch shutil.which as seen by both configure and llm (same module obj)."""
    monkeypatch.setattr(
        llm.shutil, "which",
        lambda name: "/usr/bin/claude" if (present and name == "claude") else None,
    )


# ---- resolved_backend / status detection matrix (mirrors llm.chat() `auto`) ----


def test_named_claude_cli_backend_resolves_the_zero_config_preset(clean_llm_env):
    # #546: naming the backend IS the consent, so claude-cli keeps resolving
    # the preset off PATH with no further configuration.
    clean_llm_env.setenv("DAIMON_LLM_BACKEND", "claude-cli")
    _set_claude(clean_llm_env, True)
    assert configure.resolved_backend() == "claude-cli"
    st = configure.status()
    assert st["resolved_backend"] == "claude-cli"
    assert st["ready"] is True
    assert st["claude_on_path"] is True
    assert st["command_source"] == "claude-cli"
    assert st["command"] == "claude --no-session-persistence " + llm._CLAUDE_PRESET[0].removeprefix("claude ")
    assert st["session_persistence"] == ("supported", "")


def test_claude_on_path_alone_no_longer_resolves_a_command_backend(clean_llm_env):
    # #546: the (b) population. `auto` with no key and a claude on PATH used
    # to become a command backend nobody chose. It now reports the real
    # problem — no credentials — instead of silently adopting a binary.
    _set_claude(clean_llm_env, True)
    assert configure.resolved_backend() == "litellm"
    st = configure.status()
    assert st["ready"] is False
    assert st["claude_on_path"] is True      # still REPORTED, just not adopted
    assert st["command"] is None
    assert st["command_source"] is None


def test_api_key_and_model_no_claude_resolves_litellm(clean_llm_env):
    _set_claude(clean_llm_env, False)
    clean_llm_env.setenv("DAIMON_LLM_API_KEY", "sk-test")
    clean_llm_env.setenv("DAIMON_LLM_MODEL", "kimi-k2.6")
    assert configure.resolved_backend() == "litellm"
    st = configure.status()
    assert st["resolved_backend"] == "litellm"
    assert st["ready"] is True
    assert st["has_api_key"] is True
    assert st["has_model"] is True


def test_api_key_without_model_resolves_litellm_not_ready(clean_llm_env):
    _set_claude(clean_llm_env, False)
    clean_llm_env.setenv("DAIMON_LLM_API_KEY", "sk-test")
    assert configure.resolved_backend() == "litellm"
    st = configure.status()
    assert st["resolved_backend"] == "litellm"
    assert st["ready"] is False
    assert st["has_api_key"] is True
    assert st["has_model"] is False


def test_nothing_configured_resolves_litellm_not_ready(clean_llm_env):
    _set_claude(clean_llm_env, False)
    assert configure.resolved_backend() == "litellm"
    st = configure.status()
    assert st["resolved_backend"] == "litellm"
    assert st["ready"] is False
    assert st["claude_on_path"] is False
    assert st["command"] is None
    assert st["command_source"] is None


def test_explicit_backend_overrides_auto(clean_llm_env):
    # claude on PATH would auto-resolve to command, but an explicit setting wins.
    _set_claude(clean_llm_env, True)
    clean_llm_env.setenv("DAIMON_LLM_BACKEND", "litellm")
    assert configure.resolved_backend() == "litellm"
    st = configure.status()
    assert st["resolved_backend"] == "litellm"
    # litellm needs both key and model; neither is set -> not ready.
    assert st["ready"] is False


def test_explicit_command_source(clean_llm_env):
    clean_llm_env.setattr(llm.shutil, "which", lambda b: f"/usr/bin/{b}")
    clean_llm_env.setenv("DAIMON_LLM_COMMAND", "mycli -p")
    st = configure.status()
    assert st["resolved_backend"] == "command"
    assert st["ready"] is True
    assert st["command"] == "mycli -p"
    assert st["command_source"] == "explicit"


# ---- #58: DAIMON_LLM_COMMAND_INPUT surfaced in status() ----


def test_status_names_the_path_resolved_binary(clean_llm_env):
    # #546 surfacing half: naming the backend is consent, but the operator
    # still never chose WHICH claude. Report the resolved path so "zero-config"
    # is auditable without shelling out to `which`.
    clean_llm_env.setenv("DAIMON_LLM_BACKEND", "claude-cli")
    _set_claude(clean_llm_env, True)
    st = configure.status()
    assert st["command_path"] == "/usr/bin/claude"
    assert "/usr/bin/claude" in render._explain(st)
    assert "zero-config" in render._explain(st)


def test_status_command_path_absent_for_an_explicit_command(clean_llm_env):
    # An explicitly named command needs no PATH provenance — the operator
    # wrote the string themselves.
    clean_llm_env.setenv("DAIMON_LLM_BACKEND", "command")
    clean_llm_env.setenv("DAIMON_LLM_COMMAND", "mycli -p")
    _set_claude(clean_llm_env, True)
    st = configure.status()
    assert st["command_path"] is None
    assert "from PATH" not in render._explain(st)


def test_status_input_defaults_to_stdin_for_claude_cli(clean_llm_env):
    clean_llm_env.setenv("DAIMON_LLM_BACKEND", "claude-cli")  # #546: named intent
    _set_claude(clean_llm_env, True)
    st = configure.status()
    assert st["input"] == "stdin"


def test_status_input_defaults_to_stdin_for_explicit_command(clean_llm_env):
    _set_claude(clean_llm_env, False)
    clean_llm_env.setenv("DAIMON_LLM_COMMAND", "mycli -p")
    st = configure.status()
    assert st["input"] == "stdin"


def test_status_input_reflects_explicit_spec(clean_llm_env):
    _set_claude(clean_llm_env, False)
    clean_llm_env.setenv("DAIMON_LLM_COMMAND", "devin -p")
    clean_llm_env.setenv("DAIMON_LLM_COMMAND_INPUT", "file:--prompt-file")
    st = configure.status()
    assert st["input"] == "file:--prompt-file"


def test_status_input_none_when_no_backend_resolves(clean_llm_env):
    _set_claude(clean_llm_env, False)
    st = configure.status()
    assert st["command"] is None
    assert st["input"] is None


# ---- #747: the doctor names a fallback binary that does not exist ----


def test_status_names_a_missing_fallback_binary(clean_llm_env):
    # Field case: DAIMON_LLM_COMMAND_FALLBACK=1 — the rescue binary is a
    # program named `1`, which exists nowhere.
    clean_llm_env.setenv("DAIMON_LLM_BACKEND", "claude-cli")
    clean_llm_env.setenv("DAIMON_LLM_COMMAND_FALLBACK", "1")
    _set_claude(clean_llm_env, True)
    st = configure.status()
    assert st["fallback_command"] == "1"
    assert st["fallback_missing_binary"] == "1"


def test_status_fallback_missing_binary_none_when_it_exists(clean_llm_env):
    clean_llm_env.setenv("DAIMON_LLM_BACKEND", "litellm")
    clean_llm_env.setenv("DAIMON_LLM_COMMAND_FALLBACK", "claude -p")
    _set_claude(clean_llm_env, True)  # which() resolves only `claude`
    st = configure.status()
    assert st["fallback_missing_binary"] is None


def test_status_fallback_missing_binary_none_without_a_fallback(clean_llm_env):
    _set_claude(clean_llm_env, False)
    st = configure.status()
    assert st["fallback_command"] is None
    assert st["fallback_missing_binary"] is None


# ---- #1360: the doctor shows the command as it will run, and the flag state,
# for an explicit or fallback claude command too ----


def test_status_reports_flag_for_explicit_and_fallback_claude(clean_llm_env):
    clean_llm_env.setenv("DAIMON_LLM_COMMAND", "claude -p --model sonnet")
    clean_llm_env.setenv("DAIMON_LLM_COMMAND_FALLBACK", "claude -p --model haiku")
    _set_claude(clean_llm_env, True)
    st = configure.status()
    assert st["command"] == "claude --no-session-persistence -p --model sonnet"
    assert st["session_persistence"] == ("supported", "")
    assert st["fallback_command"] == "claude --no-session-persistence -p --model haiku"
    assert st["fallback_session_persistence"] == ("supported", "")


def test_status_and_warnings_name_a_wrapped_claude_for_primary_and_rescue(clean_llm_env):
    from daimon_briefing import render
    clean_llm_env.setenv("DAIMON_LLM_COMMAND", "env FOO=1 claude -p")
    clean_llm_env.setenv("DAIMON_LLM_COMMAND_FALLBACK", 'sh -c "claude -p"')
    _set_claude(clean_llm_env, True)
    st = configure.status()
    assert st["flag_unapplied"] is True
    assert st["fallback_flag_unapplied"] is True
    ws = render._configure_warnings(st)
    assert sum("--no-session-persistence" in w and "not applied" in w for w in ws) == 2


def test_status_no_unapplied_notice_for_plain_commands(clean_llm_env):
    clean_llm_env.setenv("DAIMON_LLM_COMMAND", "kimi -p")
    _set_claude(clean_llm_env, True)
    st = configure.status()
    assert st["flag_unapplied"] is False
    assert st["fallback_flag_unapplied"] is False


def test_status_flag_state_is_none_for_other_programs(clean_llm_env):
    clean_llm_env.setenv("DAIMON_LLM_COMMAND", "kimi -p")
    _set_claude(clean_llm_env, True)
    st = configure.status()
    assert st["command"] == "kimi -p"
    assert st["session_persistence"] is None
    assert st["fallback_session_persistence"] is None


def test_status_names_a_missing_primary_command_binary(clean_llm_env):
    # #747 half two: the PRIMARY command backend gets the same existence
    # check. #1502: a command that cannot exec is not ready, in the doctor
    # and the pre-flight alike.
    clean_llm_env.setenv("DAIMON_LLM_BACKEND", "command")
    clean_llm_env.setenv("DAIMON_LLM_COMMAND", "ghostcli -p")
    _set_claude(clean_llm_env, False)  # which() resolves nothing
    st = configure.status()
    assert st["ready"] is False
    assert st["ready_reason"] == "binary-missing"
    assert st["command_missing_binary"] == "ghostcli"


def test_status_command_missing_binary_none_when_it_exists(clean_llm_env):
    clean_llm_env.setenv("DAIMON_LLM_BACKEND", "command")
    clean_llm_env.setenv("DAIMON_LLM_COMMAND", "claude -p")
    _set_claude(clean_llm_env, True)  # which() resolves only `claude`
    st = configure.status()
    assert st["command_missing_binary"] is None


# ---- write_env: merge, preserve, chmod 600, no-empty-file ----


def test_write_env_merges_and_preserves(tmp_path, monkeypatch):
    env_file = tmp_path / "env"
    env_file.write_text(
        "DAIMON_CHECKPOINT_DIR=/keep/me\nDAIMON_LLM_MODEL=old\n", encoding="utf-8"
    )
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))

    out = configure.write_env({"DAIMON_LLM_MODEL": "new", "DAIMON_LLM_API_KEY": "sk-1"})
    assert out == env_file

    from daimon_briefing import config

    values = config._file_values()
    assert values["DAIMON_CHECKPOINT_DIR"] == "/keep/me"  # unrelated key preserved
    assert values["DAIMON_LLM_MODEL"] == "new"            # overridden
    assert values["DAIMON_LLM_API_KEY"] == "sk-1"         # added


def test_write_env_chmod_600(tmp_path, monkeypatch):
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    configure.write_env({"DAIMON_LLM_API_KEY": "sk-1"})
    mode = env_file.stat().st_mode & 0o777
    assert mode == 0o600


def test_write_env_creates_parent_dir(tmp_path, monkeypatch):
    env_file = tmp_path / "nested" / "dir" / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    configure.write_env({"DAIMON_LLM_API_KEY": "sk-1"})
    assert env_file.exists()


def test_write_env_empty_updates_no_file(tmp_path, monkeypatch):
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    out = configure.write_env({})
    assert not env_file.exists()  # nothing to persist -> no empty file created
    assert out == env_file


def test_write_env_fsyncs_temp_file_before_replace(tmp_path, monkeypatch):
    # Durability: without an fsync before os.replace, a power cut can leave a
    # truncated/empty env file — silently unconfiguring the backend on next boot.
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))

    events = []
    real_fsync, real_replace = os.fsync, os.replace

    def spy_fsync(fd):
        events.append("fsync")
        return real_fsync(fd)

    def spy_replace(src, dst):
        events.append("replace")
        return real_replace(src, dst)

    monkeypatch.setattr(configure.os, "fsync", spy_fsync)
    monkeypatch.setattr(configure.os, "replace", spy_replace)

    configure.write_env({"DAIMON_LLM_API_KEY": "sk-1"})

    assert "fsync" in events, "temp file must be fsynced before it replaces the env file"
    assert "replace" in events
    assert events.index("fsync") < events.index("replace")
    assert env_file.read_text(encoding="utf-8") == "DAIMON_LLM_API_KEY=sk-1\n"


def test_write_env_sorted_lines(tmp_path, monkeypatch):
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    configure.write_env({"B_KEY": "2", "A_KEY": "1"})
    lines = [ln for ln in env_file.read_text().splitlines() if ln]
    assert lines == ["A_KEY=1", "B_KEY=2"]


# ---- #56: configure --test — prove the backend works AT SETUP ----


def test_configure_test_passes_with_working_backend(monkeypatch, capsys, tmp_path):
    from daimon_briefing import cli
    from daimon_briefing.serialize import llm
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setenv("DAIMON_LLM_COMMAND", "fake-cli")
    # #59: --test now requires extractable JSON, same bar as serialization.
    monkeypatch.setattr(llm, "_run_command", lambda *a, **k: (0, '{"ok": true}', ""))
    rc = cli.main(["configure", "--test"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "backend test: ok" in out


def test_configure_test_fails_loud_with_broken_backend(monkeypatch, capsys, tmp_path):
    from daimon_briefing import cli
    from daimon_briefing.serialize import llm
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setenv("DAIMON_LLM_COMMAND", "failing-cli")
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setattr(llm, "_run_command",
                        lambda *a, **k: (101, "", "panic: no prompt"))
    rc = cli.main(["configure", "--test"])
    err = capsys.readouterr().err
    assert rc == 1
    assert "backend test: FAILED" in err
    assert "backend-stderr.log" in err


# ---- #59: --test proves JSON-extraction fitness, not just transport ----


def test_configure_test_fails_when_backend_cannot_produce_json(monkeypatch, capsys):
    # Field case: an agent-harness CLI chats politely but never emits JSON —
    # transport-only smoke test said ok while every serialize failed.
    from daimon_briefing import cli
    from daimon_briefing.serialize import llm
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setenv("DAIMON_LLM_COMMAND", "chatty-agent")
    monkeypatch.setattr(llm, "_run_command",
                        lambda *a, **k: (0, "Sure! Let me think about that...", ""))
    rc = cli.main(["configure", "--test"])
    err = capsys.readouterr().err
    assert rc == 1
    assert "extractable JSON" in err


def test_configure_test_passes_with_json_capable_backend(monkeypatch, capsys):
    from daimon_briefing import cli
    from daimon_briefing.serialize import llm
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setenv("DAIMON_LLM_COMMAND", "good-cli")
    monkeypatch.setattr(llm, "_run_command",
                        lambda *a, **k: (0, 'Here you go: {"ok": true}', ""))
    rc = cli.main(["configure", "--test"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "backend test: ok" in out


# ---- #58: --test exercises the resolved DAIMON_LLM_COMMAND_INPUT automatically ----


def test_configure_test_exercises_arg_mode_input(monkeypatch, capsys):
    # --test goes through the same llm.chat() -> _chat_command() path as a
    # real serialize, so a resolved arg-mode input spec must be exercised
    # automatically — proven here by asserting the prompt actually landed in
    # argv, not just that the call succeeded.
    from daimon_briefing import cli
    from daimon_briefing.serialize import llm
    seen = {}
    def fake_run(argv, stdin_text, timeout, env, cwd):
        seen["argv"] = argv
        return 0, '{"ok": true}', ""
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setenv("DAIMON_LLM_COMMAND", "devin -p")
    monkeypatch.setenv("DAIMON_LLM_COMMAND_INPUT", "arg")
    monkeypatch.setattr(llm, "_run_command", fake_run)
    rc = cli.main(["configure", "--test"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "backend test: ok" in out
    assert seen["argv"][:2] == ["devin", "-p"]
    assert seen["argv"][-1].strip().endswith("}")  # the prompt landed as argv


def test_configure_test_exercises_file_mode_input(monkeypatch, capsys):
    from daimon_briefing import cli
    from daimon_briefing.serialize import llm
    seen = {}
    def fake_run(argv, stdin_text, timeout, env, cwd):
        seen["argv"] = argv
        seen["file_contents"] = open(argv[-1], encoding="utf-8").read()
        return 0, '{"ok": true}', ""
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setenv("DAIMON_LLM_COMMAND", "devin -p")
    monkeypatch.setenv("DAIMON_LLM_COMMAND_INPUT", "file:--prompt-file")
    monkeypatch.setattr(llm, "_run_command", fake_run)
    rc = cli.main(["configure", "--test"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "backend test: ok" in out
    assert seen["argv"][-2] == "--prompt-file"
    assert "Reply with exactly this JSON" in seen["file_contents"]


def test_configure_test_catches_broken_input_spec(monkeypatch, capsys):
    # A command that panics without an argv prompt (the field-found Devin
    # bug) must surface as a FAILED --test, not a silent transport success —
    # this is the exact regression #58 exists to prevent.
    from daimon_briefing import cli
    from daimon_briefing.serialize import llm

    def fake_run(argv, stdin_text, timeout, env, cwd):
        if "--prompt-file" not in argv:
            return 101, "", "panic: no prompt provided"
        return 0, '{"ok": true}', ""

    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setenv("DAIMON_LLM_COMMAND", "devin -p")
    # input spec left at the (wrong-for-this-CLI) stdin default -> broken.
    monkeypatch.delenv("DAIMON_LLM_COMMAND_INPUT", raising=False)
    monkeypatch.setattr(llm, "_run_command", fake_run)
    rc = cli.main(["configure", "--test"])
    err = capsys.readouterr().err
    assert rc == 1
    assert "backend test: FAILED" in err
