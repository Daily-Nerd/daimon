"""Which credential names a backend takes by descriptor (#1592).

The answer lives in one place per backend kind (the command preset's channel
table, the HTTP preset's key variables) and `api.credential_fd_names()` reads
it, so a host never keeps a copy. These tests derive the expectation from the
preset tables, never from a hand list.
"""
import os

import pytest

from daimon_briefing import api, config, credential_fd
from daimon_briefing.serialize import llm
from daimon_briefing.credential_fd import COMMAND_CHANNELS, InheritedCredential


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("DAIMON_ENV_FILE", str(tmp_path / "env"))
    for var in ("DAIMON_LLM_COMMAND", "DAIMON_LLM_BASE_URL", "DAIMON_CREDENTIAL_FD",
                "DAIMON_CREDENTIAL_NAME"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(llm.shutil, "which", lambda program: str(tmp_path / program))


def _credential(monkeypatch, name, value="synthetic-names-canary"):
    credential = InheritedCredential(name, value)
    monkeypatch.setattr(config, "inherited_credential", lambda: credential)
    return credential


def test_the_table_has_one_row_per_command_preset():
    assert [(r.preset, r.program) for r in COMMAND_CHANNELS] == [
        (p.name, p.program) for p in llm.PRESETS]


@pytest.mark.parametrize("row", COMMAND_CHANNELS, ids=lambda r: r.preset)
def test_command_preset_names_match_its_channels(monkeypatch, row):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", row.preset)
    assert api.credential_fd_names() == tuple(n for n, _ in row.channels)


@pytest.mark.parametrize("preset", llm.PRESETS, ids=lambda p: p.name)
def test_serialize_accepts_exactly_the_published_names(monkeypatch, preset):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", preset.name)
    names = api.credential_fd_names()
    for name in (*names, "OPENAI_API_KEY"):
        _credential(monkeypatch, name)
        assert llm.readiness().ready is (name in names), name


def test_claude_cli_lists_the_oauth_token_and_the_api_key():
    assert config.fd_channels("claude-cli", None) == (
        ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR"),
        ("ANTHROPIC_API_KEY", "CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR"),
    )


def test_http_names_are_what_the_key_reader_accepts(monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    assert api.credential_fd_names() == ("DAIMON_LLM_API_KEY", "LITELLM_API_KEY")
    for preset in config.HTTP_PRESETS:
        monkeypatch.setenv("DAIMON_LLM_BACKEND", preset.name)
        monkeypatch.delenv("DAIMON_LLM_BASE_URL", raising=False)
        names = api.credential_fd_names()
        assert names == preset.accepted_key_vars(preset.base_url)
        monkeypatch.setenv("DAIMON_LLM_BASE_URL", "https://example.org")
        assert api.credential_fd_names() == ("DAIMON_LLM_API_KEY",)
        monkeypatch.delenv("DAIMON_LLM_BASE_URL")
        for name in (*names, "ANTHROPIC_API_KEY"):
            _credential(monkeypatch, name)
            assert bool(config.llm_api_key()) is (name in names), name


def test_a_backend_without_a_channel_publishes_nothing(monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setenv("DAIMON_LLM_COMMAND", "unrecognized-cli")
    assert api.credential_fd_names() == ()
    monkeypatch.delenv("DAIMON_LLM_COMMAND")
    assert api.credential_fd_names() == ()


def test_unsupported_platform_publishes_nothing(monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "claude-cli")
    monkeypatch.setattr(credential_fd, "fd_supported", lambda: False)
    assert api.credential_fd_names() == ()


@pytest.mark.parametrize("name, variable, other", [
    ("ANTHROPIC_API_KEY", "CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR",
     "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR"),
    ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR",
     "CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR"),
])
def test_the_named_pair_delivers_and_the_value_never_reaches_the_env(
        monkeypatch, name, variable, other):
    credential = _credential(monkeypatch, name)
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "claude-cli")
    monkeypatch.setenv("DAIMON_CREDENTIAL_FD", "42")
    monkeypatch.setenv(name, credential.value)  # the host's own env copy
    seen = []

    def run(argv, stdin_text, timeout, env, cwd, *, pass_fds=()):
        if "--help" in argv:
            return 0, "--no-session-persistence", ""
        fd, = pass_fds
        with os.fdopen(os.dup(fd), "rb") as pipe:
            seen.append((dict(env), pipe.read()))
        return 0, '{"result": "ok"}', ""

    monkeypatch.setattr(llm, "_run_command", run)
    llm._chat_command([], None)
    (env, delivered), = seen
    assert delivered == credential.value.encode()
    assert env[variable].isdigit()
    assert other not in env
    assert credential.value not in env.values()
    assert name not in env and "DAIMON_CREDENTIAL_FD" not in env
