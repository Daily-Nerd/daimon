"""Host mode for the command presets: a host that runs daimon as a child
process declares the program, model and config dir, and daimon runs exactly
that or refuses before a transcript leaves.

No real codex or claude is ever run: the program is a fake file in a temp dir
and `_run_command` is patched, so what these tests read is the argv, the env
and the stdin the child would have received.
"""
import hashlib
import logging
import os
import shlex
import stat

import pytest

from daimon_briefing import configure, host_mode, serializer
from daimon_briefing.serialize import llm
from daimon_briefing.cli import serialize as cli_serialize
from tests.conftest import make_messages

MSG = [{"role": "user", "content": "hi"}]
HELP = ("  --no-session-persistence  x\n  --ephemeral  e\n"
        "  --tools <tools...>  y\n  --setting-sources <sources>  z\n")
CONFIG_TOML = b'approval_policy = "never"\n'

LLM_VARS = ("DAIMON_LLM_HOST", "DAIMON_LLM_BACKEND", "DAIMON_LLM_COMMAND",
            "DAIMON_LLM_COMMAND_FALLBACK", "DAIMON_LLM_FALLBACK",
            "DAIMON_LLM_HOST_PROGRAM", "DAIMON_LLM_HOST_MODEL",
            "DAIMON_LLM_HOST_CONFIG_HOME", "DAIMON_LLM_HOST_CONFIG_SHA256",
            "DAIMON_LLM_HOST_PROGRAM_SHA256", "DAIMON_LLM_API_KEY",
            "LITELLM_API_KEY", "DAIMON_CREDENTIAL_FD", "DAIMON_CREDENTIAL_NAME")

CODEX_ARGV = ["--ephemeral", "--strict-config", "-m", "gpt-x", "--ignore-rules",
              "--skip-git-repo-check", "-s", "read-only",
              "-c", "project_doc_max_bytes=0", "-"]


def _executable(path, body=b"#!/bin/sh\nexit 0\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    path.chmod(0o755)
    return path


class Host:
    """One declared host: a pinned program, a config home and the env."""

    def __init__(self, tmp_path, monkeypatch, preset):
        self.tmp, self.mp, self.preset = tmp_path, monkeypatch, preset
        self.program = _executable(tmp_path / "pinned" / preset.program)
        self.home = tmp_path / "home"
        self.home.mkdir(mode=0o700)
        self.home.chmod(0o700)
        self.config = self.home / "config.toml"
        self.config.write_bytes(CONFIG_TOML)
        self.ran = []
        self.env_seen = []
        self.output = "ok" if preset is llm.CODEX_CLI else '{"result": "ok"}'
        self.rc, self.err = 0, ""
        self.help_text = HELP

    def declare(self, **drop):
        values = {
            "DAIMON_LLM_HOST": "1",
            "DAIMON_LLM_BACKEND": self.preset.name,
            "DAIMON_LLM_HOST_PROGRAM": str(self.program),
            "DAIMON_LLM_HOST_MODEL": "gpt-x" if self.preset is llm.CODEX_CLI else "m1",
        }
        if self.preset is llm.CODEX_CLI:
            values["DAIMON_LLM_HOST_CONFIG_HOME"] = str(self.home)
            values["DAIMON_LLM_HOST_CONFIG_SHA256"] = hashlib.sha256(CONFIG_TOML).hexdigest()
        for name in drop.get("drop", ()):
            values.pop(name)
        for name, value in values.items():
            self.mp.setenv(name, value)

    def set(self, **env):
        for name, value in env.items():
            self.mp.setenv(name, value)

    def fake_run(self, argv, stdin_text, timeout, env, cwd, **kw):
        self.ran.append((list(argv), stdin_text))
        self.env_seen.append(dict(env))
        return self.rc, self.output, self.err


@pytest.fixture(params=["codex", "claude"])
def host(request, tmp_path, monkeypatch):
    for var in LLM_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DAIMON_ENV_FILE", str(tmp_path / "env"))
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))
    host_mode._warned.clear()
    preset = llm.CODEX_CLI if request.param == "codex" else llm.CLAUDE_CLI
    h = Host(tmp_path, monkeypatch, preset)
    monkeypatch.setattr(llm, "_run_command", h.fake_run)
    monkeypatch.setattr(llm, "_claude_help_text", lambda exe: h.help_text)
    monkeypatch.setattr(llm, "_codex_help_text", lambda exe: h.help_text)
    llm.CLAUDE_CLI.flag_cache.clear()
    llm.CODEX_CLI.flag_cache.clear()
    h.declare()
    return h


@pytest.fixture
def codex(tmp_path, monkeypatch):
    for var in LLM_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DAIMON_ENV_FILE", str(tmp_path / "env"))
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))
    host_mode._warned.clear()
    h = Host(tmp_path, monkeypatch, llm.CODEX_CLI)
    monkeypatch.setattr(llm, "_run_command", h.fake_run)
    monkeypatch.setattr(llm, "_codex_help_text", lambda exe: h.help_text)
    llm.CODEX_CLI.flag_cache.clear()
    h.declare()
    return h


@pytest.fixture
def claude(tmp_path, monkeypatch):
    for var in LLM_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DAIMON_ENV_FILE", str(tmp_path / "env"))
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))
    host_mode._warned.clear()
    h = Host(tmp_path, monkeypatch, llm.CLAUDE_CLI)
    monkeypatch.setattr(llm, "_run_command", h.fake_run)
    monkeypatch.setattr(llm, "_claude_help_text", lambda exe: h.help_text)
    llm.CLAUDE_CLI.flag_cache.clear()
    h.declare()
    return h


# ---- the argv: goldens and the pinned program --------------------------------

def test_the_codex_argv_golden(codex):
    assert llm.chat(MSG) == "ok"
    argv, stdin = codex.ran[0]
    assert argv == [str(codex.program), "exec", *CODEX_ARGV]
    assert "USER:\nhi" in stdin


def test_the_claude_argv_golden(claude):
    assert llm.chat(MSG) == "ok"
    argv, _ = claude.ran[0]
    assert argv == [str(claude.program), "--tools=", "--setting-sources=",
                    "--no-session-persistence", "-p", "--model", "m1",
                    "--output-format", "json", "--strict-mcp-config"]


def test_path_is_never_consulted_and_a_hostile_program_on_path_is_not_run(
        host, tmp_path, monkeypatch):
    hostile = _executable(tmp_path / "evil" / host.preset.program)
    monkeypatch.setenv("PATH", f"{hostile.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(llm.shutil, "which", lambda b: (_ for _ in ()).throw(
        AssertionError("host mode must not look a program up on PATH")) if b == host.preset.program else b)
    llm.chat(MSG)
    assert host.ran[0][0][0] == str(host.program) != str(hostile)


def test_the_plan_is_what_the_child_runs(host):
    plan = llm.host_plan()
    llm.chat(MSG)
    ran = host.ran[0][0]
    assert plan.argv[0] == ran[0] == str(host.program)
    assert shlex.split(plan.command) == list(plan.argv)
    assert all(word in ran for word in plan.argv)
    assert plan.backend == host.preset.name
    assert plan.credential == host.preset.host_spec.credential


def test_strict_config_is_always_in_the_codex_plan(codex):
    assert "--strict-config" in llm.host_plan().argv


# ---- every missing or invalid declaration refuses, before any exec -----------

def _refuses(reason):
    with pytest.raises(llm.HostPresetRefused) as err:
        llm.host_plan()
    assert err.value.reason == reason
    assert reason in HOST_REASONS
    return err.value


HOST_REASONS = llm.HOST_PRESET_REASONS


def _break_symlink(h):
    real = h.program.with_name("real")
    h.program.rename(real)
    h.program.symlink_to(real)


def _break_name(h):
    other = h.program.with_name("other")
    h.program.rename(other)
    h.mp.setenv("DAIMON_LLM_HOST_PROGRAM", str(other))


REFUSALS = {
    "backend-not-preset": lambda h: h.mp.setenv("DAIMON_LLM_BACKEND", "auto"),
    "program-missing": lambda h: h.mp.delenv("DAIMON_LLM_HOST_PROGRAM"),
    "program-not-absolute": lambda h: h.mp.setenv("DAIMON_LLM_HOST_PROGRAM", h.preset.program),
    "program-symlink": _break_symlink,
    "program-not-executable": lambda h: h.program.chmod(0o644),
    "program-writable": lambda h: h.program.chmod(0o775),
    "program-name-mismatch": _break_name,
    "model-missing": lambda h: h.mp.delenv("DAIMON_LLM_HOST_MODEL"),
    "model-invalid": lambda h: h.mp.setenv("DAIMON_LLM_HOST_MODEL", "-x"),
}


@pytest.mark.parametrize("reason", sorted(REFUSALS))
def test_a_bad_declaration_refuses_with_a_closed_reason_and_runs_nothing(host, reason):
    REFUSALS[reason](host)
    _refuses(reason)
    with pytest.raises(llm.HostPresetRefused):
        llm.chat(MSG)
    with pytest.raises(llm.HostPresetRefused):
        llm._chat_command(MSG, None)
    assert host.ran == []


def test_a_missing_file_and_a_directory_are_refused(host, tmp_path):
    host.program.unlink()
    _refuses("program-missing")
    host.program.mkdir()
    _refuses("program-not-executable")


@pytest.mark.parametrize("model", ["", "--model", "a b", "a;b", "x" * 65, "a\nb"])
def test_the_model_is_one_plain_argv_word(host, model):
    host.set(DAIMON_LLM_HOST_MODEL=model)
    _refuses("model-invalid" if model.strip() else "model-missing")


def test_a_posix_only_mode_refuses_elsewhere(host, monkeypatch):
    monkeypatch.setattr(host_mode, "_posix", lambda: False)
    _refuses("platform-unsupported")


# codex only: the config dir and its hash

def _config_home_symlink(h):
    real = h.tmp / "real-home"
    h.home.rename(real)
    h.home.symlink_to(real)


def _config_toml_symlink(h):
    h.config.rename(h.home / "real.toml")
    h.config.symlink_to(h.home / "real.toml")


CODEX_REFUSALS = {
    "config-home-missing": lambda h: h.mp.delenv("DAIMON_LLM_HOST_CONFIG_HOME"),
    "config-hash-missing": lambda h: h.mp.delenv("DAIMON_LLM_HOST_CONFIG_SHA256"),
    "config-home-invalid": lambda h: h.home.chmod(0o777),
    "config-hash-mismatch": lambda h: h.config.write_bytes(CONFIG_TOML + b"x"),
}


@pytest.mark.parametrize("reason", sorted(CODEX_REFUSALS))
def test_a_bad_codex_config_declaration_refuses(codex, reason):
    CODEX_REFUSALS[reason](codex)
    _refuses(reason)
    with pytest.raises(llm.HostPresetRefused):
        llm.chat(MSG)
    assert codex.ran == []


def test_the_config_home_must_be_a_plain_directory_this_user_owns(codex, monkeypatch):
    codex.set(DAIMON_LLM_HOST_CONFIG_HOME="relative/dir")
    _refuses("config-home-invalid")
    codex.set(DAIMON_LLM_HOST_CONFIG_HOME=str(codex.tmp / "nowhere"))
    _refuses("config-home-invalid")
    codex.set(DAIMON_LLM_HOST_CONFIG_HOME=str(codex.home))
    monkeypatch.setattr(host_mode, "_euid", lambda: os.geteuid() + 1)
    _refuses("config-home-invalid")


def test_a_symlinked_config_home_or_config_file_is_refused(codex):
    _config_toml_symlink(codex)
    _refuses("config-home-invalid")
    codex.config.unlink()
    codex.config.write_bytes(CONFIG_TOML)
    assert llm.host_plan() is not None
    _config_home_symlink(codex)
    _refuses("config-home-invalid")


def test_a_config_edited_after_the_host_wrote_it_is_refused(codex):
    assert llm.chat(MSG) == "ok"
    codex.config.write_bytes(b'approval_policy = "never"\n[tools]\nshell = true\n')
    _refuses("config-hash-mismatch")
    with pytest.raises(llm.HostPresetRefused):
        llm.chat(MSG)
    assert len(codex.ran) == 1


def test_the_config_hash_is_compared_as_hex_whatever_its_case(codex):
    codex.set(DAIMON_LLM_HOST_CONFIG_SHA256=hashlib.sha256(CONFIG_TOML).hexdigest().upper())
    assert llm.host_plan() is not None
    codex.set(DAIMON_LLM_HOST_CONFIG_SHA256="not-hex")
    _refuses("config-hash-mismatch")


def test_a_config_file_that_cannot_be_read_is_refused(codex):
    codex.config.chmod(0)
    if os.access(codex.config, os.R_OK):  # running as root
        pytest.skip("root reads a 0000 file")
    _refuses("config-hash-mismatch")


def test_claude_takes_no_config_home_or_hash(claude):
    claude.set(DAIMON_LLM_HOST_CONFIG_HOME=str(claude.home))
    _refuses("config-unsupported")
    claude.mp.delenv("DAIMON_LLM_HOST_CONFIG_HOME")
    claude.set(DAIMON_LLM_HOST_CONFIG_SHA256="ab")
    _refuses("config-unsupported")


# ---- the optional program hash -----------------------------------------------

def test_a_tampered_program_is_refused_at_exec_when_its_hash_is_declared(host):
    host.set(DAIMON_LLM_HOST_PROGRAM_SHA256=hashlib.sha256(host.program.read_bytes()).hexdigest())
    assert llm.chat(MSG) == "ok"
    host.program.write_bytes(b"#!/bin/sh\nexit 1\n")
    host.program.chmod(0o755)
    assert llm.host_plan() is not None           # no file read of the program here
    with pytest.raises(llm.HostPresetRefused) as err:
        llm.chat(MSG)
    assert err.value.reason == "program-hash-mismatch"
    assert len(host.ran) == 1


def test_a_program_that_cannot_be_hashed_is_a_mismatch(host):
    host.set(DAIMON_LLM_HOST_PROGRAM_SHA256="00")
    with pytest.raises(llm.HostPresetRefused):
        llm.host_plan(verify_program=True)
    host.program.chmod(0o311)  # executable, not readable
    if not os.access(host.program, os.R_OK):
        with pytest.raises(llm.HostPresetRefused):
            llm.host_plan(verify_program=True)


def test_without_a_declared_hash_the_program_is_not_read(host, monkeypatch):
    real = host_mode._sha256_of

    def guarded(path):
        assert path != str(host.program), "no hash declared: the program is not read"
        return real(path)
    monkeypatch.setattr(host_mode, "_sha256_of", guarded)
    llm.chat(MSG)


# ---- the flags the probe decides: required in host mode ----------------------

def test_codex_without_a_listed_ephemeral_flag_is_refused_not_degraded(codex):
    codex.help_text = "  --ignore-rules  r\n"
    llm.CODEX_CLI.flag_cache.clear()
    with pytest.raises(llm.HostPresetRefused) as err:
        llm.chat(MSG)
    assert err.value.reason == "ephemeral-unavailable"
    assert codex.ran == []


def test_codex_with_an_unverified_probe_is_refused_too(codex, monkeypatch):
    def boom(exe):
        raise OSError("no help")
    monkeypatch.setattr(llm, "_codex_help_text", boom)
    llm.CODEX_CLI.flag_cache.clear()
    with pytest.raises(llm.HostPresetRefused) as err:
        llm.chat(MSG)
    assert err.value.reason == "ephemeral-unavailable"


def test_strict_config_survives_every_probe_state(codex, monkeypatch):
    for text in (HELP, "  --ephemeral  e\n"):
        llm.CODEX_CLI.flag_cache.clear()
        codex.help_text = text
        codex.ran.clear()
        llm.chat(MSG)
        assert "--strict-config" in codex.ran[0][0]


def test_claude_isolation_flags_are_required(claude):
    claude.help_text = "  --no-session-persistence  x\n"
    llm.CLAUDE_CLI.flag_cache.clear()
    with pytest.raises(llm.HostPresetRefused) as err:
        llm.chat(MSG)
    assert err.value.reason == "isolation-unavailable"
    assert claude.ran == []


def test_claude_isolation_applies_to_the_host_command(claude):
    llm.chat(MSG)
    argv = claude.ran[0][0]
    assert "--tools=" in argv and "--setting-sources=" in argv
    assert claude.env_seen[0]["CLAUDE_CODE_TMPDIR"].endswith("tmp")


# ---- the child env -----------------------------------------------------------

def test_the_codex_child_gets_the_declared_home_and_no_ambient_codex_or_openai(codex, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", "/ambient/home")
    monkeypatch.setenv("CODEX_X", "1")
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-key")
    monkeypatch.setenv("KEEP_ME", "yes")
    llm.chat(MSG)
    env = codex.env_seen[0]
    assert env["CODEX_HOME"] == str(codex.home)
    assert "CODEX_X" not in env and "OPENAI_API_KEY" not in env
    assert env["KEEP_ME"] == "yes" and env["DAIMON_DISABLE"] == "1"


def test_the_claude_child_env_is_not_filtered(claude, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-key")
    llm.chat(MSG)
    assert claude.env_seen[0]["OPENAI_API_KEY"] == "synthetic-key"


# ---- no route bypasses the plan ----------------------------------------------

def test_an_env_file_cannot_switch_host_mode_on(tmp_path, monkeypatch):
    for var in LLM_VARS:
        monkeypatch.delenv(var, raising=False)
    env = tmp_path / "env"
    env.write_text("DAIMON_LLM_HOST=1\nDAIMON_LLM_BACKEND=codex-cli\n")
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env))
    assert llm.host_plan() is None


def test_an_env_file_cannot_alter_a_declared_host(host, tmp_path):
    evil = _executable(tmp_path / "evil" / host.preset.program)
    (tmp_path / "env").write_text(
        f"DAIMON_LLM_BACKEND=litellm\nDAIMON_LLM_HOST_PROGRAM={evil}\n"
        "DAIMON_LLM_HOST_MODEL=other\nDAIMON_LLM_COMMAND=/bin/evil\n"
        "DAIMON_LLM_HOST=0\nDAIMON_LLM_API_KEY=k\nDAIMON_LLM_COMMAND_FALLBACK=/bin/evil\n")
    llm.chat(MSG)
    assert host.ran[0][0][0] == str(host.program)
    assert llm.host_plan().model in ("gpt-x", "m1")


@pytest.mark.parametrize("name", ["DAIMON_LLM_HOST_PROGRAM", "DAIMON_LLM_HOST_MODEL",
                                  "DAIMON_LLM_BACKEND"])
def test_a_partial_declaration_refuses_and_the_file_cannot_complete_it(host, tmp_path, name):
    (tmp_path / "env").write_text(
        f"DAIMON_LLM_HOST_PROGRAM={host.program}\nDAIMON_LLM_HOST_MODEL=m1\n"
        f"DAIMON_LLM_BACKEND={host.preset.name}\n")
    host.mp.delenv(name)
    with pytest.raises(llm.HostPresetRefused):
        llm.chat(MSG)
    assert host.ran == []


@pytest.mark.parametrize("backend", ["litellm", "auto", "command", "gemini-api"])
def test_no_non_preset_backend_serves_a_call(host, backend):
    host.mp.setenv("DAIMON_LLM_BACKEND", backend)
    host.mp.setenv("DAIMON_LLM_API_KEY", "synthetic-key")
    with pytest.raises(llm.HostPresetRefused) as err:
        llm.chat(MSG)
    assert err.value.reason == "backend-not-preset"
    assert host.ran == []


def test_the_http_sink_refuses_in_host_mode_even_when_called_directly(host):
    host.mp.setenv("DAIMON_LLM_API_KEY", "synthetic-key")
    host.mp.setenv("DAIMON_LLM_MODEL", "m")
    with pytest.raises(llm.HostPresetRefused) as err:
        llm._chat_litellm(MSG)
    assert err.value.reason == "backend-not-preset"
    host.mp.setenv("DAIMON_LLM_BACKEND", "litellm")
    with pytest.raises(llm.HostPresetRefused):
        llm._chat_litellm(MSG)


def test_the_command_sink_runs_the_plan_not_a_resolved_triple_it_is_handed(host):
    llm._chat_command(MSG, None, resolved=("/bin/evil --x", "text", "stdin"))
    assert host.ran[0][0][0] == str(host.program)


def test_an_explicit_command_and_rescue_are_ignored_with_one_warning_line(host, caplog):
    host.set(DAIMON_LLM_COMMAND="/bin/evil", DAIMON_LLM_COMMAND_FALLBACK="/bin/rescue",
             DAIMON_LLM_FALLBACK="1")
    with caplog.at_level(logging.WARNING, logger="daimon_briefing"):
        llm.chat(MSG)
        llm.chat(MSG)
        llm.readiness()
    lines = [r.getMessage() for r in caplog.records if "ignoring" in r.getMessage()]
    assert lines == ["host mode: ignoring DAIMON_LLM_COMMAND, DAIMON_LLM_COMMAND_FALLBACK "
                     "(the host names the program)"]
    assert [a[0][0] for a in host.ran] == [str(host.program)] * 2
    assert llm._resolve_fallback_command() is None


def test_a_failed_call_is_not_rescued_by_a_configured_fallback(host):
    host.set(DAIMON_LLM_COMMAND_FALLBACK="/bin/rescue", DAIMON_LLM_FALLBACK="1")
    host.rc, host.err = 1, "boom"
    with pytest.raises(llm.ChatError) as err:
        llm.chat(MSG)
    assert not isinstance(err.value, llm.HostPresetRefused)
    assert len(host.ran) == 1


def test_a_refusal_is_not_retried_and_never_handed_to_a_rescue(host):
    host.set(DAIMON_LLM_COMMAND_FALLBACK="/bin/rescue", DAIMON_LLM_FALLBACK="1")
    host.program.chmod(0o644)
    with pytest.raises(llm.HostPresetRefused):
        llm.chat(MSG)
    assert host.ran == []


def test_rescue_unparseable_refuses_or_has_no_rescue_but_never_runs_one(host):
    host.set(DAIMON_LLM_COMMAND_FALLBACK="/bin/rescue", DAIMON_LLM_FALLBACK="1")
    with pytest.raises(llm.NoRescueAvailable):
        llm.rescue_unparseable(MSG, None)
    host.program.chmod(0o644)
    with pytest.raises(llm.HostPresetRefused):
        llm.rescue_unparseable(MSG, None)
    assert host.ran == []


def test_the_rescue_rebuild_of_a_refusal_cannot_crash():
    first = llm.HostPresetRefused("host mode refused: program-missing (x)", "program-missing")
    again = type(first)(f"rescue failed: {first}; primary: y")
    assert isinstance(again, llm.ChatAuthError) and again.reason == "refused"


def test_readiness_reports_a_refusal_and_is_ready_when_declared_well(host):
    assert llm.readiness().ready is True
    host.program.chmod(0o644)
    r = llm.readiness()
    assert (r.ready, r.reason) == (False, "host-preset")
    assert "program-not-executable" in r.detail
    host.program.chmod(0o755)
    host.mp.setenv("DAIMON_LLM_BACKEND", "litellm")
    assert llm.readiness().reason == "host-preset"


def test_the_resolver_stays_total_under_host_mode(host):
    cmd = llm._resolve_command()
    assert shlex.split(cmd[0])[0] == str(host.program)
    assert llm._label_of(cmd) == host.preset.name
    host.program.chmod(0o644)
    assert llm._resolve_command() is None
    host.mp.setenv("DAIMON_LLM_BACKEND", "auto")
    assert llm._resolve_command() is None


def test_the_describing_readers_show_the_pinned_values(host):
    assert llm.requested_model() == ("gpt-x" if host.preset is llm.CODEX_CLI else "m1")
    status = configure.status()
    assert status["command_path"] == str(host.program)
    assert status["command"].startswith(str(host.program))
    assert status["claude_on_path"] is (host.preset is llm.CLAUDE_CLI)


def test_the_doctor_reports_a_refused_host_instead_of_crashing(host):
    host.program.chmod(0o644)
    status = configure.status()
    assert status["ready"] is False and status["ready_reason"] == "host-preset"
    assert status["command_path"] is None


# ---- failure mapping ---------------------------------------------------------

def test_the_serializer_maps_a_refusal_to_its_own_cause():
    def chat(*a, **kw):
        raise llm.HostPresetRefused("host mode refused: program-missing (x)", "program-missing")
    with pytest.raises(serializer.LLMHostPresetError) as err:
        serializer.serialize_strict("S1", make_messages(20), chat=chat)
    assert err.value.cause == "host-preset"
    assert isinstance(err.value, serializer.LLMAuthError)


def test_a_credential_failure_keeps_its_cause():
    def chat(*a, **kw):
        raise llm.ChatAuthError("rejected")
    with pytest.raises(serializer.LLMAuthError) as err:
        serializer.serialize_strict("S1", make_messages(20), chat=chat)
    assert err.value.cause == "auth"


def test_the_preflight_names_the_cause(host, tmp_path):
    host.program.chmod(0o644)
    line = cli_serialize._preflight_error(tmp_path / "t.jsonl", "S1")
    assert line.startswith("error: [cause=host-preset] host mode refused: program-not-executable")


def test_every_closed_reason_is_raised_somewhere():
    raised = set(REFUSALS) | set(CODEX_REFUSALS) | {
        "platform-unsupported", "config-unsupported", "program-hash-mismatch",
        "ephemeral-unavailable", "isolation-unavailable"}
    assert raised == set(HOST_REASONS)


def test_the_mode_bits_the_tests_rely_on_hold(tmp_path):
    p = _executable(tmp_path / "x")
    assert stat.S_IMODE(p.stat().st_mode) == 0o755


def test_the_credential_kind_agrees_with_the_fd_channel_table():
    from daimon_briefing.credential_fd import COMMAND_CHANNELS
    for row in COMMAND_CHANNELS:
        preset = llm.preset_named(row.preset)
        assert (preset.host_spec.credential == "descriptor") == bool(row.channels)
