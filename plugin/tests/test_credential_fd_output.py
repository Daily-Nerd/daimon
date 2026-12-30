"""Credential checks apply to backend JSON after decoding and before recording use."""
import io
import json

import pytest

from daimon_briefing import config
from daimon_briefing.serialize import llm
from daimon_briefing.credential_fd import InheritedCredential


@pytest.mark.parametrize("field", ["result", "model", "modelUsage"])
def test_decoded_command_echo_is_never_returned_or_recorded(monkeypatch, field):
    credential = InheritedCredential("CLAUDE_CODE_OAUTH_TOKEN", "synthetic-é")
    payload = {"result": "ok", field: credential.value}
    if field == "modelUsage":
        payload[field] = {credential.value: {"inputTokens": 1}}
    output = json.dumps(payload, ensure_ascii=True)
    assert credential.value not in output
    monkeypatch.setattr(config, "inherited_credential", lambda: credential)
    monkeypatch.setattr(llm, "_preset_argv", lambda argv: argv)
    monkeypatch.setattr(llm, "_run_command", lambda *a, **kw: (0, output, ""))
    before = llm.usage_records()
    with pytest.raises(llm.ChatAuthError, match="output suppressed") as exc:
        llm._chat_command([], None, ("claude -p", "json:result", "stdin"))
    assert credential.value not in str(exc.value)
    assert llm.usage_records() == before


@pytest.fixture
def http_response(monkeypatch):
    credential = InheritedCredential("DAIMON_LLM_API_KEY", "synthetic-é")
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    monkeypatch.setenv("DAIMON_LLM_MODEL", "test-model")
    monkeypatch.setattr(config, "inherited_credential", lambda: credential)
    return credential


def _serve_response(monkeypatch, wire, *, content, model, usage):
    if wire == "sse":
        # A credential appearing across frames is visible only after assembly.
        pieces = [content[:3], content[3:]]
        frames = [{"model": model, "choices": [{"delta": {"content": part}}]}
                  for part in pieces] + [{"usage": usage, "choices": []}]
        raw = "\n".join(f"data: {json.dumps(f)}" for f in frames)
    else:
        raw = json.dumps({"model": model, "choices": [{"message": {"content": content}}],
                          "usage": usage})
    monkeypatch.setattr(llm.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(raw.encode()))


@pytest.mark.parametrize("wire", ["json", "sse"])
@pytest.mark.parametrize("field", ["content", "model"])
def test_http_echo_precedes_state_log_and_rescue(
        monkeypatch, http_response, caplog, wire, field):
    fields = {"content": "answer", "model": "served", field: http_response.value}
    _serve_response(monkeypatch, wire, **fields, usage={"total_tokens": 5})
    monkeypatch.setattr(llm, "_rescue", lambda *a: pytest.fail("unexpected rescue"))
    caplog.set_level("INFO", logger=llm.__name__)
    with pytest.raises(llm.ChatAuthError, match="output suppressed") as exc:
        llm.chat([])
    assert http_response.value not in str(exc.value) + caplog.text
    assert not llm.served_models() and not llm.usage_records()


@pytest.mark.parametrize("wire", ["json", "sse"])
def test_http_usage_log_handles_only_typed_fields(monkeypatch, http_response, caplog, wire):
    secret = http_response.value
    usage = {"total_tokens": secret, "prompt_tokens": [secret], "completion_tokens": 2,
             "cache_read_input_tokens": 0, "completion_tokens_details": 4}
    _serve_response(monkeypatch, wire, content="answer", model={"bogus": secret}, usage=usage)
    caplog.set_level("INFO", logger=llm.__name__)
    assert llm.chat([]) == "answer"
    assert secret not in caplog.text
    assert "served=None total_tokens=None prompt=None completion=2 provider_fields=cache_read" in caplog.text
    assert not llm.served_models()
    assert llm.usage_records()[0]["model"] is None


def test_http_nontext_message_is_suppressed_before_recording(monkeypatch, http_response):
    _serve_response(monkeypatch, "json", content=[http_response.value],
                    model="served", usage={"total_tokens": 1})
    with pytest.raises(llm.ChatError, match="body suppressed") as exc:
        llm._chat_litellm([])
    assert http_response.value not in str(exc.value)
    assert not llm.served_models() and not llm.usage_records()


@pytest.mark.parametrize("inherited", [True, False], ids=["descriptor", "env"])
def test_only_initial_http_request_gets_inherited_authorization(monkeypatch, inherited):
    key = "test-only-key"
    credential = InheritedCredential("DAIMON_LLM_API_KEY", key) if inherited else None
    monkeypatch.setattr(config, "inherited_credential", lambda: credential)
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    monkeypatch.setenv("DAIMON_LLM_API_KEY", key)
    monkeypatch.setenv("DAIMON_LLM_BASE_URL", "https://configured.example")
    monkeypatch.setenv("DAIMON_LLM_MODEL", "test")
    first_auth = f"Bearer {key}".encode() if inherited else f"Bearer {key}"

    def redirect(req, timeout):
        assert req.get_header("Authorization") == first_auth
        handler = llm.urllib.request.HTTPRedirectHandler()
        redirected = handler.redirect_request(
            req, None, 302, "Found", {}, "https://redirected.example/result")
        assert redirected.get_header("Authorization") == (None if inherited else first_auth)
        return io.BytesIO(b'{"choices":[{"message":{"content":"ok"}}]}')

    monkeypatch.setattr(llm.urllib.request, "urlopen", redirect)
    assert llm._chat_litellm([]) == "ok"


def test_http_fd_preserves_valid_model_counts_and_provider_flags(monkeypatch, http_response, caplog):
    usage = {"total_tokens": 5, "prompt_tokens": 3, "completion_tokens": 2,
             "completion_tokens_details": {"reasoning_tokens": 1}}
    _serve_response(monkeypatch, "json", content="answer", model="served", usage=usage)
    caplog.set_level("INFO", logger=llm.__name__)
    assert llm.chat([]) == "answer"
    assert "served=served total_tokens=5 prompt=3 completion=2 provider_fields=reasoning" in caplog.text
    assert llm.served_models() == ["served"]
    assert llm.usage_records()[0] == {
        "backend": "litellm", "model": "served", "total_tokens": 5,
        "prompt_tokens": 3, "completion_tokens": 2, "cost_usd": None}
