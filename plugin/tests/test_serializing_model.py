"""#1566: the serializing model is resolved ONCE (llm.requested_model) and every
reader that describes the serializing model uses it: the chunk cache key and
the checkpoint's llm_model stamp."""

import pytest

from daimon_briefing import config, serializer
from daimon_briefing.serialize import llm

from tests.conftest import make_messages


@pytest.fixture(autouse=True)
def _clean_model_env(monkeypatch):
    for var in ("DAIMON_LLM_MODEL", "LITELLM_MODEL", "DAIMON_LLM_COMMAND",
                "DAIMON_LLM_BACKEND", "DAIMON_LLM_API_KEY"):
        monkeypatch.delenv(var, raising=False)


def _command(monkeypatch, command):
    monkeypatch.setenv("DAIMON_LLM_COMMAND", command)


# ---- the one resolver ----

@pytest.mark.parametrize("command, expected", [
    ("claude -p --model sonnet --output-format json", "sonnet"),
    ("claude -p --model=sonnet", "sonnet"),
    ("claude -p --model 'claude sonnet 4'", "claude sonnet 4"),
    ('claude -p "--model=opus"', "opus"),
    ("claude -p --model", llm.UNSPECIFIED_MODEL),
    ("claude -p", llm.UNSPECIFIED_MODEL),
    ("claude -p --model 'unbalanced", llm.UNSPECIFIED_MODEL),
    # `-m` belongs to codex only; for other programs it is some other flag.
    ("python -m somemodule", llm.UNSPECIFIED_MODEL),
    ("codex exec -m gpt-5 -", "gpt-5"),
    ("codex exec --model gpt-5 -", "gpt-5"),
    ("codex exec --model=gpt-5 -", "gpt-5"),
    ('codex exec -c model="gpt-5" -', "gpt-5"),
    ("codex exec -c project_doc_max_bytes=0 -", llm.UNSPECIFIED_MODEL),
])
def test_command_model_flag_forms(monkeypatch, command, expected):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    _command(monkeypatch, command)
    assert llm.requested_model() == expected


def test_command_model_beats_the_model_setting(monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setenv("DAIMON_LLM_MODEL", "setting-model")
    _command(monkeypatch, "claude -p --model sonnet")
    assert llm.requested_model() == "sonnet"


def test_command_without_model_ignores_the_setting(monkeypatch):
    # The command never receives DAIMON_LLM_MODEL, so it cannot describe the run.
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setenv("DAIMON_LLM_MODEL", "setting-model")
    _command(monkeypatch, "mycli --stdin")
    assert llm.requested_model() == llm.UNSPECIFIED_MODEL


def test_command_without_model_and_setting_is_explicitly_unspecified(monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    _command(monkeypatch, "mycli --stdin")
    assert llm.requested_model() == "unspecified"


def test_claude_preset_default_model(monkeypatch):
    # No DAIMON_LLM_COMMAND, binary not on PATH: the answer is the preset's
    # command, never PATH-dependent.
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "claude-cli")
    monkeypatch.setattr(llm.shutil, "which", lambda _p: None)
    assert llm.requested_model() == "haiku"


def test_codex_preset_names_no_model(monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "codex-cli")
    assert llm.requested_model() == llm.UNSPECIFIED_MODEL


def test_codex_preset_ignores_the_setting(monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "codex-cli")
    monkeypatch.setenv("DAIMON_LLM_MODEL", "gpt-x")
    assert llm.requested_model() == llm.UNSPECIFIED_MODEL


@pytest.mark.parametrize("preset", llm.PRESETS, ids=lambda p: p.name)
def test_every_preset_resolves_to_a_string(monkeypatch, preset):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", preset.name)
    assert isinstance(llm.requested_model(), str) and llm.requested_model()


def test_http_backend_uses_the_setting(monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    monkeypatch.setenv("DAIMON_LLM_MODEL", "gw-alias")
    assert llm.requested_model() == "gw-alias"


def test_http_backend_without_model_is_unspecified(monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    assert llm.requested_model() == "unspecified"


def test_http_preset_default_model(monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "gemini-api")
    assert llm.requested_model() == config.llm_model()
    assert llm.requested_model() != llm.UNSPECIFIED_MODEL


# ---- readers ----

def test_chunk_cache_key_changes_with_only_the_command_model(monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    _command(monkeypatch, "claude -p --model haiku")
    haiku = serializer._chunk_cache_key("chunk text")
    _command(monkeypatch, "claude -p --model sonnet")
    assert serializer._chunk_cache_key("chunk text") != haiku
    _command(monkeypatch, "claude -p --model haiku")
    assert serializer._chunk_cache_key("chunk text") == haiku


def test_chunk_cache_key_ignores_the_model_setting_when_the_command_names_one(
        monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    _command(monkeypatch, "claude -p --model haiku")
    base = serializer._chunk_cache_key("chunk text")
    monkeypatch.setenv("DAIMON_LLM_MODEL", "unrelated")
    assert serializer._chunk_cache_key("chunk text") == base


def test_chunk_cache_key_ignores_the_setting_under_a_command_without_model(
        monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    _command(monkeypatch, "mycli --stdin")
    base = serializer._chunk_cache_key("chunk text")
    monkeypatch.setenv("DAIMON_LLM_MODEL", "other")
    assert serializer._chunk_cache_key("chunk text") == base


def test_other_models_cache_entry_is_a_miss_and_stamps_nothing(
        monkeypatch, tmp_checkpoint_dir):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    _command(monkeypatch, "claude -p --model haiku")
    llm.note_served("claude-haiku-real")
    old_key = serializer._chunk_cache_key("chunk text")
    serializer._save_chunk_cache(old_key, {"working_context": {"a": 1}})
    llm.reset_served_models()

    _command(monkeypatch, "claude -p --model sonnet")
    new_key = serializer._chunk_cache_key("chunk text")
    assert serializer._load_chunk_cache(new_key) is None
    assert llm.served_models() == []  # the old producer was not adopted


def test_checkpoint_llm_model_names_the_command_model(
        fake_chat_factory, monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setenv("DAIMON_LLM_MODEL", "haiku-label")
    _command(monkeypatch, "claude -p --model sonnet")
    chat = fake_chat_factory(_valid_json())
    ckpt = serializer.serialize("S1", make_messages(20), chat=chat)
    assert ckpt["llm_model"] == "sonnet"


def test_checkpoint_llm_model_is_explicit_when_nothing_names_one(
        fake_chat_factory, monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    _command(monkeypatch, "mycli")
    chat = fake_chat_factory(_valid_json())
    ckpt = serializer.serialize("S1", make_messages(20), chat=chat)
    assert ckpt["llm_model"] == "unspecified"


def test_checkpoint_llm_model_ignores_the_setting_under_a_command_without_model(
        fake_chat_factory, monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setenv("DAIMON_LLM_MODEL", "never-sent-to-the-command")
    _command(monkeypatch, "mycli")
    chat = fake_chat_factory(_valid_json())
    ckpt = serializer.serialize("S1", make_messages(20), chat=chat)
    assert ckpt["llm_model"] == "unspecified"


def _valid_json():
    from tests.test_serializer import _valid_checkpoint_json
    return _valid_checkpoint_json("S1")


def test_chunk_cache_key_survives_model_resolution_failure(monkeypatch):
    def _boom():
        raise RuntimeError("resolver exploded")

    monkeypatch.setattr(llm, "requested_model", _boom)
    assert serializer._chunk_cache_key("chunk text") == serializer._chunk_cache_key("chunk text")
