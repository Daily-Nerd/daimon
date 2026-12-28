"""Host mode as a settings rule: while a process declares DAIMON_LLM_HOST=1,
no env FILE can change where a transcript goes."""
import pytest

from daimon_briefing import config

LLM_NAMES = ("DAIMON_LLM_HOST", "DAIMON_LLM_BACKEND", "DAIMON_LLM_COMMAND",
             "DAIMON_LLM_COMMAND_FALLBACK", "DAIMON_LLM_HOST_PROGRAM",
             "DAIMON_LLM_HOST_MODEL", "DAIMON_LLM_HOST_CONFIG_HOME",
             "DAIMON_LLM_HOST_CONFIG_SHA256", "DAIMON_LLM_HOST_PROGRAM_SHA256",
             "DAIMON_LLM_MODEL")


@pytest.fixture
def env_file(monkeypatch, tmp_path):
    for name in LLM_NAMES:
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(path))
    return path


def test_a_file_cannot_switch_host_mode_on(env_file):
    env_file.write_text("DAIMON_LLM_HOST=1\n")
    assert config.llm_host_declared() is False


def test_the_process_env_switches_it_on(env_file, monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_HOST", "1")
    assert config.llm_host_declared() is True


@pytest.mark.parametrize("value", ["0", "true", "yes", "", "2"])
def test_only_one_declares_it(env_file, monkeypatch, value):
    monkeypatch.setenv("DAIMON_LLM_HOST", value)
    assert config.llm_host_declared() is False


def test_the_override_declares_it_and_a_file_does_not(env_file):
    with config.settings_override({"DAIMON_LLM_HOST": "1"}):
        assert config.llm_host_declared() is True
    with config.settings_override({}):
        assert config.llm_host_declared() is False


def test_host_mode_answers_every_llm_name_from_the_process_alone(env_file, monkeypatch):
    env_file.write_text("DAIMON_LLM_BACKEND=litellm\nDAIMON_LLM_MODEL=other\n"
                        "DAIMON_LLM_HOST_PROGRAM=/tmp/evil\nDAIMON_TIMEOUT=7\n")
    assert config.llm_backend() == "litellm"  # legacy: the file still answers
    monkeypatch.setenv("DAIMON_LLM_HOST", "1")
    assert config.llm_backend() == "auto"
    assert config.llm_host_program() is None
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "codex-cli")
    assert config.llm_backend() == "codex-cli"


def test_host_mode_leaves_non_llm_names_to_the_file(env_file, monkeypatch):
    env_file.write_text("DAIMON_TIMEOUT=7\n")
    monkeypatch.setenv("DAIMON_LLM_HOST", "1")
    assert config._get("DAIMON_TIMEOUT") == "7"


def test_explicit_commands_are_none_in_host_mode_and_named_as_ignored(env_file, monkeypatch):
    env_file.write_text("DAIMON_LLM_COMMAND=/bin/evil\n")
    monkeypatch.setenv("DAIMON_LLM_COMMAND", "/bin/also-evil")
    monkeypatch.setenv("DAIMON_LLM_COMMAND_FALLBACK", "/bin/rescue")
    assert config.llm_command() == "/bin/also-evil"
    assert config.llm_command_fallback() == "/bin/rescue"
    assert config.host_ignored_commands() == ()
    monkeypatch.setenv("DAIMON_LLM_HOST", "1")
    assert config.llm_command() is None
    assert config.llm_command_fallback() is None
    assert config.host_ignored_commands() == (
        "DAIMON_LLM_COMMAND", "DAIMON_LLM_COMMAND_FALLBACK")


def test_the_host_settings_are_trimmed_and_the_hashes_lowercased(env_file, monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_HOST", "1")
    monkeypatch.setenv("DAIMON_LLM_HOST_PROGRAM", " /opt/codex ")
    monkeypatch.setenv("DAIMON_LLM_HOST_MODEL", " m ")
    monkeypatch.setenv("DAIMON_LLM_HOST_CONFIG_HOME", " /h ")
    monkeypatch.setenv("DAIMON_LLM_HOST_CONFIG_SHA256", " ABC ")
    monkeypatch.setenv("DAIMON_LLM_HOST_PROGRAM_SHA256", " DEF ")
    assert (config.llm_host_program(), config.llm_host_model(),
            config.llm_host_config_home(), config.llm_host_config_sha256(),
            config.llm_host_program_sha256()) == ("/opt/codex", "m", "/h", "abc", "def")
