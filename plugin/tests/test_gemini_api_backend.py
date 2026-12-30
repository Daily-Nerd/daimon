"""Explicit opt-in `gemini-api` HTTP preset and pre-versioned OpenAI URL routing (#1541)."""
import io
import json

import pytest

from daimon_briefing import cli, config, configure
from daimon_briefing.serialize import llm

_LLM_VARS = (
    "DAIMON_LLM_BACKEND", "DAIMON_LLM_API_KEY", "LITELLM_API_KEY",
    "DAIMON_LLM_MODEL", "LITELLM_MODEL", "DAIMON_LLM_BASE_URL",
    "LITELLM_BASE_URL", "DAIMON_LLM_COMMAND", "DAIMON_LLM_COMMAND_FALLBACK",
    "DAIMON_LLM_FALLBACK", "GEMINI_API_KEY", "GOOGLE_API_KEY",
)


@pytest.fixture
def clean(monkeypatch):
    for var in _LLM_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(llm.shutil, "which", lambda _b: None)
    return monkeypatch


class _FakeHTTPResponse:
    def __init__(self, payload: dict):
        self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

    def read1(self, n=-1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


# ---- URL path routing -------------------------------------------------------

@pytest.mark.parametrize("base,expected", [
    ("http://localhost:4000", "http://localhost:4000/v1/chat/completions"),
    ("http://localhost:4000/", "http://localhost:4000/v1/chat/completions"),
    ("https://proxy.example.com/litellm",
     "https://proxy.example.com/litellm/v1/chat/completions"),
    # Hostname containing "openai" must NOT be mistaken for a /openai path.
    ("https://openai.example.com",
     "https://openai.example.com/v1/chat/completions"),
    ("https://api.openai.com/v1",
     "https://api.openai.com/v1/chat/completions"),
    ("https://api.openai.com/v1/",
     "https://api.openai.com/v1/chat/completions"),
    ("https://generativelanguage.googleapis.com/v1beta/openai",
     "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"),
    ("https://generativelanguage.googleapis.com/v1beta/openai/",
     "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"),
    ("https://us-central1-aiplatform.googleapis.com/v1/projects/p/locations/us-central1/endpoints/openapi",
     "https://us-central1-aiplatform.googleapis.com/v1/projects/p/locations/us-central1/endpoints/openapi/chat/completions"),
    ("https://example.com/v1/chat/completions",
     "https://example.com/v1/chat/completions"),
    ("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
     "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"),
])
def test_chat_completions_url_routing(base, expected):
    assert llm._chat_completions_url(base) == expected


# ---- Opt-in isolation and host-scoped key fallback --------------------------

@pytest.mark.parametrize("backend", ["auto", "litellm"])
@pytest.mark.parametrize("env_var", ["GEMINI_API_KEY", "GOOGLE_API_KEY"])
def test_google_keys_never_adopted_outside_gemini_api(clean, backend, env_var):
    clean.setenv("DAIMON_LLM_BACKEND", backend)
    clean.setenv(env_var, "AIza-secret")
    assert config.llm_api_key() is None
    r = llm.readiness()
    assert r.ready is False
    assert r.reason == "no-api-key"


def test_gemini_api_defaults_and_key_precedence(clean):
    clean.setenv("DAIMON_LLM_BACKEND", "gemini-api")
    assert config.llm_base_url() == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert config.llm_model() == "gemini-2.5-flash"
    assert config.llm_api_key() is None

    clean.setenv("GOOGLE_API_KEY", "google-key")
    assert config.llm_api_key() == "google-key"

    clean.setenv("GEMINI_API_KEY", "gemini-key")
    assert config.llm_api_key() == "gemini-key"

    clean.setenv("DAIMON_LLM_API_KEY", "daimon-key")
    assert config.llm_api_key() == "daimon-key"

    clean.setenv("DAIMON_LLM_MODEL", "gemini-2.5-pro")
    assert config.llm_model() == "gemini-2.5-pro"


def test_gemini_api_ignores_legacy_litellm_vars(clean):
    clean.setenv("DAIMON_LLM_BACKEND", "gemini-api")
    clean.setenv("LITELLM_BASE_URL", "http://localhost:4000")
    clean.setenv("LITELLM_API_KEY", "litellm-key")
    clean.setenv("LITELLM_MODEL", "claude-3-5-sonnet")
    assert config.llm_base_url() == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert config.llm_api_key() is None
    assert config.llm_model() == "gemini-2.5-flash"


@pytest.mark.parametrize("custom_url", [
    "https://us-central1-aiplatform.googleapis.com/v1/projects/p/locations/us-central1/endpoints/openapi",
    "http://localhost:4000",
    "https://generativelanguage.googleapis.com.evil.com/v1beta/openai",
    "https://evil.com/generativelanguage.googleapis.com",
    "http://generativelanguage.googleapis.com/v1beta/openai",
])
def test_gemini_api_refuses_google_key_fallback_for_other_hosts(clean, custom_url):
    clean.setenv("DAIMON_LLM_BACKEND", "gemini-api")
    clean.setenv("DAIMON_LLM_BASE_URL", custom_url)
    clean.setenv("GEMINI_API_KEY", "gemini-secret")
    clean.setenv("GOOGLE_API_KEY", "google-secret")

    assert config.llm_api_key() is None
    r = llm.readiness()
    assert (r.ready, r.reason) == (False, "no-api-key")
    assert "DAIMON_LLM_API_KEY" in r.detail
    assert "GEMINI_API_KEY" not in r.detail

    with llm.call_scope(), pytest.raises(llm.ChatError) as exc_info:
        llm._chat_litellm([{"role": "user", "content": "hi"}], retries=1)
    assert "DAIMON_LLM_API_KEY" in str(exc_info.value)
    assert "GEMINI_API_KEY" not in str(exc_info.value)


def test_gemini_api_with_custom_vertex_url_and_explicit_key(clean):
    vertex = "https://us-central1-aiplatform.googleapis.com/v1/projects/p/locations/us-central1/endpoints/openapi"
    clean.setenv("DAIMON_LLM_BACKEND", "gemini-api")
    clean.setenv("DAIMON_LLM_BASE_URL", vertex)
    clean.setenv("DAIMON_LLM_API_KEY", "vertex-access-token")
    clean.setenv("DAIMON_LLM_MODEL", "google/gemini-2.5-flash")

    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["auth"] = req.get_header("Authorization")
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return _FakeHTTPResponse({
            "model": "google/gemini-2.5-flash",
            "choices": [{"message": {"content": '{"ok": true}'}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
        })

    clean.setattr(llm.urllib.request, "urlopen", fake_urlopen)
    with llm.call_scope():
        out = llm.chat([{"role": "user", "content": "hi"}], retries=1)
        cost = llm.capture_cost()

    assert out == '{"ok": true}'
    assert captured["url"] == vertex + "/chat/completions"
    assert captured["auth"] == "Bearer vertex-access-token"
    assert captured["body"]["model"] == "google/gemini-2.5-flash"
    assert cost["backend"] == "gemini-api"


def test_gemini_api_default_request_uses_google_endpoint_and_key(clean):
    clean.setenv("DAIMON_LLM_BACKEND", "gemini-api")
    clean.setenv("GEMINI_API_KEY", "gemini-live-key")

    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["auth"] = req.get_header("Authorization")
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return _FakeHTTPResponse({
            "model": "gemini-2.5-flash",
            "choices": [{"message": {"content": '{"ok": true}'}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
        })

    clean.setattr(llm.urllib.request, "urlopen", fake_urlopen)
    with llm.call_scope():
        out = llm.chat([{"role": "user", "content": "hi"}], retries=1)
        cost = llm.capture_cost()

    assert out == '{"ok": true}'
    assert captured["url"] == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert captured["auth"] == "Bearer gemini-live-key"
    assert captured["body"]["model"] == "gemini-2.5-flash"
    assert cost["backend"] == "gemini-api"


def test_litellm_missing_key_error_names_litellm_vars(clean):
    clean.setenv("DAIMON_LLM_BACKEND", "litellm")
    with llm.call_scope(), pytest.raises(llm.ChatError) as exc_info:
        llm._chat_litellm([{"role": "user", "content": "hi"}], retries=1)
    assert "DAIMON_LLM_API_KEY or LITELLM_API_KEY" in str(exc_info.value)


def test_unknown_backend_dispatches_to_litellm_and_labels_litellm(clean):
    clean.setenv("DAIMON_LLM_BACKEND", "custom-gateway")
    clean.setenv("DAIMON_LLM_API_KEY", "k")
    clean.setenv("DAIMON_LLM_MODEL", "m")
    clean.setattr(
        llm.urllib.request, "urlopen",
        lambda req, timeout=None: _FakeHTTPResponse({
            "model": "m",
            "choices": [{"message": {"content": '{"ok": true}'}}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 2, "total_tokens": 4},
        }),
    )
    with llm.call_scope():
        out = llm.chat([{"role": "user", "content": "hi"}], retries=1)
        cost = llm.capture_cost()
    assert out == '{"ok": true}'
    assert cost["backend"] == "litellm"


# ---- Table-driven extensibility ---------------------------------------------

def test_http_preset_table_drives_all_callers(clean):
    custom = config.HttpPreset(
        name="custom-api",
        base_url="https://api.custom.example/v1",
        key_env_vars=("CUSTOM_API_KEY",),
        default_model="custom-small",
    )
    clean.setattr(config, "HTTP_PRESETS", (*config.HTTP_PRESETS, custom))
    clean.setattr(llm, "HTTP_PRESETS", config.HTTP_PRESETS)

    assert "custom-api" in llm.backend_names()
    assert llm.is_http_backend("custom-api") is True

    clean.setenv("DAIMON_LLM_BACKEND", "custom-api")
    assert config.llm_base_url() == "https://api.custom.example/v1"
    assert config.llm_model() == "custom-small"
    assert llm.readiness().ready is False
    assert "CUSTOM_API_KEY" in llm.readiness().detail

    clean.setenv("CUSTOM_API_KEY", "secret-custom")
    r = llm.readiness()
    assert (r.ready, r.backend, r.served_by) == (True, "custom-api", "primary")
    assert configure.status()["ready"] is True


# ---- CLI integration --------------------------------------------------------

def test_configure_backend_gemini_api_and_check(clean, tmp_path, capsys):
    env_file = tmp_path / "env"
    clean.setenv("DAIMON_ENV_FILE", str(env_file))
    clean.setenv("GEMINI_API_KEY", "gemini-key")

    rc = cli.main(["configure", "--backend", "gemini-api"])
    out = capsys.readouterr()
    assert rc == 0
    assert "backend: gemini-api" in out.out
    assert out.err == ""
    assert "DAIMON_LLM_BACKEND=gemini-api" in env_file.read_text(encoding="utf-8")

    rc = cli.main(["configure", "--check", "--json"])
    out = capsys.readouterr()
    data = json.loads(out.out)
    assert rc == 0
    assert data == {
        "ready": True,
        "resolved_backend": "gemini-api",
        "served_by": "primary",
        "reason": None,
        "detail": None,
    }


def test_configure_backend_gemini_api_accepts_http_flags_without_warning(clean, tmp_path, capsys):
    env_file = tmp_path / "env"
    clean.setenv("DAIMON_ENV_FILE", str(env_file))

    rc = cli.main([
        "configure", "--backend", "gemini-api",
        "--api-key", "k123",
        "--model", "gemini-2.5-pro",
        "--base-url", "https://generativelanguage.googleapis.com/v1beta/openai",
    ])
    out = capsys.readouterr()
    assert rc == 0
    assert "warning:" not in out.err
    text = env_file.read_text(encoding="utf-8")
    assert "DAIMON_LLM_BACKEND=gemini-api" in text
    assert "DAIMON_LLM_API_KEY=k123" in text
    assert "DAIMON_LLM_MODEL=gemini-2.5-pro" in text
    assert "DAIMON_LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai" in text
