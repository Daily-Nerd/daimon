import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from daimon_briefing import config, credential_fd


@pytest.fixture(autouse=True)
def fresh_invocation(monkeypatch, tmp_path):
    monkeypatch.setattr(credential_fd, "_credential", None)
    monkeypatch.delenv("DAIMON_CREDENTIAL_FD", raising=False)
    monkeypatch.setenv("DAIMON_ENV_FILE", str(tmp_path / "env"))
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")


def configure_descriptor(monkeypatch, tmp_path, data, name):
    path = tmp_path / "test-input"
    path.write_bytes(data)
    fd = os.open(path, os.O_RDONLY)
    monkeypatch.setenv("DAIMON_CREDENTIAL_FD", str(fd))
    monkeypatch.setenv("DAIMON_CREDENTIAL_NAME", name)
    return fd


@pytest.mark.parametrize("data, expected", [
    (b"", None), (b"k" * 16384, "k" * 16384), (b"k" * 16385, None),
    (b"two\nlines", None), (b"line\n", None), (b"line\r", None),
    (b"key\x00", None), (b"\xff", None), ("vålue".encode(), "vålue"),
], ids=["empty", "limit", "oversize", "multiline", "newline", "cr", "nul",
        "invalid-utf8", "utf8"])
def test_value_contract(monkeypatch, tmp_path, data, expected):
    (tmp_path / "env").write_text("LITELLM_API_KEY=saved\n")
    fd = configure_descriptor(monkeypatch, tmp_path, data, "LITELLM_API_KEY")
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(lambda _: config.llm_api_key(), range(8))) == [expected] * 8
    with pytest.raises(OSError):
        os.fstat(fd)
    if expected:
        assert expected not in repr(config.inherited_credential())


@pytest.mark.parametrize("raw_fd", ["", "-1", "bad", "0", "1", "2", "9999999999999"])
def test_invalid_descriptor(monkeypatch, raw_fd):
    monkeypatch.setenv("DAIMON_CREDENTIAL_FD", raw_fd)
    monkeypatch.setenv("DAIMON_LLM_API_KEY", "other")
    assert config.llm_api_key() is None


def test_closed_descriptor(monkeypatch, tmp_path):
    fd = configure_descriptor(monkeypatch, tmp_path, b"ok", "DAIMON_LLM_API_KEY")
    os.close(fd)
    assert config.inherited_credential().value is None


def test_invalid_name_closes_descriptor(monkeypatch, tmp_path):
    fd = configure_descriptor(monkeypatch, tmp_path, b"ok", "invalid-name")
    assert config.inherited_credential().value is None
    with pytest.raises(OSError):
        os.fstat(fd)


def test_gemini_key_obeys_target_restriction(monkeypatch, tmp_path):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "gemini-api")
    monkeypatch.setenv("DAIMON_LLM_API_KEY", "other")
    monkeypatch.delenv("DAIMON_LLM_BASE_URL", raising=False)
    configure_descriptor(monkeypatch, tmp_path, b"fd-key", "GOOGLE_API_KEY")
    assert config.llm_api_key() == "fd-key"
    monkeypatch.setenv("DAIMON_LLM_BASE_URL", "https://example.org")
    assert config.llm_api_key() is None


def test_descriptor_is_never_loaded_from_env_file(tmp_path):
    (tmp_path / "env").write_text(
        "DAIMON_CREDENTIAL_FD=1\nDAIMON_CREDENTIAL_NAME=LITELLM_API_KEY\n"
        "LITELLM_API_KEY=saved\n")
    assert config.inherited_credential() is None
    assert config.llm_api_key() == "saved"
