"""Minimal OpenAI-compatible chat client. Stdlib only (urllib). Config via env
(see config.py): DAIMON_LLM_* falling back to LITELLM_*. Reuses the Track-A
pattern from research/experiments/lib/llm.py — clean copy inside the package."""

import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import NamedTuple

from .. import config, host_mode, redact

log = logging.getLogger(__name__)


class _CallState:
    def __init__(self) -> None:
        self.fallback_used = False
        self.served_models: list[str] = []
        self.usage_records: list[dict] = []


_CURRENT_CALL_STATE: ContextVar[_CallState | None] = ContextVar(
    "daimon_llm_call_state", default=None)


def _call_state() -> _CallState:
    state = _CURRENT_CALL_STATE.get()
    if state is None:
        raise RuntimeError(
            "llm call state used outside a call scope: open llm.call_scope() "
            "around the unit of work that owns these collectors (#1255)")
    return state


@contextmanager
def call_scope() -> Iterator[None]:
    """Give one unit of work its own collectors in this context.

    #1255: every collector read and write needs an open scope, and what the
    unit learned about itself leaves through its own result, never through
    state read after the scope closed. Worker threads that run in a copy of
    this context (serializer._map_in_context) share the scope's collectors.
    A nested scope starts empty and does not merge into its outer one.
    """
    token = _CURRENT_CALL_STATE.set(_CallState())
    try:
        yield
    finally:
        _CURRENT_CALL_STATE.reset(token)


def _run_command(argv, stdin_text, timeout, env, cwd, *, pass_fds=()):
    """Run a CLI, piping stdin_text to its stdin. Returns (rc, stdout, stderr).
    The ONLY subprocess boundary — tests monkeypatch this. Raises
    FileNotFoundError (missing binary) / subprocess.TimeoutExpired."""
    proc = subprocess.run(
        argv, input=stdin_text, capture_output=True, text=True,
        timeout=timeout, env=env, cwd=cwd, pass_fds=pass_fds,
    )
    return proc.returncode, proc.stdout, proc.stderr


class ChatError(RuntimeError):
    """A chat call failed after retries. Callers catch this to give up gracefully."""


class ChatAuthError(ChatError):
    """The command backend's model call failed because its credential was
    rejected (#1440). A ChatError subclass so every `except ChatError` caller
    keeps working, distinguishable because an auth failure is a fact about the
    credential and not about the call: it must never be handed to a rescue
    command (that would run the transcript on a DIFFERENT credential) and a
    parse retry cannot help it. Raised only when the program's preset
    classifier recognises the failure; anything it does not recognise stays a
    plain ChatError."""


class HostPresetRefused(host_mode.HostPresetRefused, ChatAuthError):
    """Host mode (DAIMON_LLM_HOST=1) refused to run a command preset (see
    host_mode.HostPresetRefused). A ChatAuthError on purpose: chat() re-raises
    that class before any rescue and no parse retry can fix it, so a refusal
    is never handed to another backend. ONE message argument, because _rescue
    rebuilds `type(exc)(message)`."""


class DeadlineExhausted(ChatError):
    """The shared serialize budget ran out — daimon's own clock, not a backend
    failure (#533). A ChatError subclass so every `except ChatError` caller is
    unaffected; distinguishable so chat()'s fallback branch can log budget
    expiry as budget expiry instead of blaming a healthy gateway."""


class NoRescueAvailable(ChatError):
    """rescue_unparseable() was asked for a fallback and none is configured.

    A ChatError subclass so a caller that only wants "the rescue did not
    produce anything" can catch broadly, but distinguishable so a caller can
    tell NOTHING WAS TRIED apart from THE RESCUE ALSO FAILED. The serializer
    needs that distinction to decide whether its own OutputParseError is
    still the honest thing to raise (#663)."""


class EmptyOutputError(ChatError):
    """The command backend returned rc=0 with empty (or whitespace-only) stdout.

    A ChatError subclass so existing `except ChatError` callers (llm.chat's
    litellm->command fallback) are unaffected, but distinguishable so the
    serializer's parse-retry loop can treat it like an empty HTTP 200 body
    from a gateway — both are "the backend said nothing", not a transport
    failure (#225)."""


# Read granularity for _read_within_deadline (#298): urlopen's `timeout=`
# bounds a single blocking socket read, not the call as a whole — a response
# that keeps delivering bytes never trips it, so a single r.read() can run
# past `deadline` while every individual read stays under attempt_timeout.
# read1() returns after at most one such read, so checking `deadline` between
# calls bounds total elapsed to roughly deadline + one attempt_timeout instead
# of leaving it unbounded.
_READ_CHUNK_BYTES = 65536


def _read_within_deadline(r, deadline, attempt, last):
    """Read `r` (an HTTPResponse) to EOF via read1(), checking `deadline`
    between reads so a slow-but-live response can't run past the total
    budget the way one blocking r.read() does (#298)."""
    chunks = []
    while True:
        if deadline is not None and time.monotonic() >= deadline:
            raise DeadlineExhausted(f"LLM deadline exhausted after {attempt} tries: {last}")
        chunk = r.read1(_READ_CHUNK_BYTES)
        if not chunk:
            break
        chunks.append(chunk)
    return b"".join(chunks)


def _looks_like_sse(raw: bytes) -> bool:
    """True when a response body is an SSE stream rather than one JSON object.

    Sniffs the first non-blank line for the two things a stream can open with:
    a `data:` field or a `:` comment (gateways send `: ping` keep-alives).
    Sniffing the body instead of trusting a Content-Type header keeps the
    fake-response test seam (io.BytesIO, no headers) and misbehaving gateways
    on the same honest path."""
    for line in raw.split(b"\n"):
        s = line.strip()
        if not s:
            continue
        return s.startswith(b"data:") or s.startswith(b":")
    return False


def _parse_sse(raw: bytes):
    """Fold an OpenAI-style SSE body into (content, served_model, usage).

    `content` is the concatenated `choices[0].delta.content` across frames,
    or None when no frame carried any (distinct from "" — callers must treat
    a content-free stream as an error, not an answer). `served_model` is the
    first frame's `model` field; `usage` the last frame that carried one
    (stream_options.include_usage delivers it in a trailing frame with no
    choices). Torn or non-JSON frames are skipped — one bad frame must not
    sink a call whose remaining frames carry the completion."""
    parts = []
    served = None
    usage = {}
    saw_content = False
    for line in raw.decode("utf-8", errors="replace").split("\n"):
        line = line.strip()
        if not line.startswith("data:"):
            continue  # blank separators and `:` comment lines
        payload = line[len("data:"):].strip()
        if payload == "[DONE]":
            break
        try:
            frame = json.loads(payload)
        except json.JSONDecodeError:
            continue
        if not isinstance(frame, dict):
            continue
        if served is None:
            m = frame.get("model")
            if isinstance(m, str) and m.strip():
                served = m
        if frame.get("usage"):
            usage = frame["usage"]
        choices = frame.get("choices") or []
        if choices:
            delta = choices[0].get("delta") or {}
            piece = delta.get("content")
            if isinstance(piece, str):
                parts.append(piece)
                saw_content = True
    return ("".join(parts) if saw_content else None), served, usage


def _provider_field_flags(usage: dict) -> str:
    """#535: name which provider-specific usage fields the response carried.

    The served-model stamp is a gateway alias and proves nothing (scar 0032);
    Anthropic-served responses carry usage fields typical local
    OpenAI-compatible servers do not. Logging their PRESENCE (never their
    values — presence is the discriminator) makes a silent model substitution
    catchable from the log with one grep: an alias claiming an Anthropic
    model whose calls all say `provider_fields=none` was not served by one.
    Absence must be stated explicitly ("none") — the signal cannot be
    expressed by omission."""
    present = []
    if "cache_creation_input_tokens" in usage:
        present.append("cache_creation")
    if "cache_read_input_tokens" in usage:
        present.append("cache_read")
    if "reasoning_tokens" in (usage.get("completion_tokens_details") or {}):
        present.append("reasoning")
    return ",".join(present) if present else "none"


def _chat_completions_url(base: str) -> str:
    """Build the chat-completions endpoint URL from `base` (#1541).

    - Full `.../chat/completions` URLs pass through unchanged.
    - Pre-versioned OpenAI-compatible roots ending in `/openai`, `/openapi`,
      or `/v1` append `/chat/completions` (Google Gemini `/v1beta/openai`,
      Vertex AI `.../endpoints/openapi`, `https://api.openai.com/v1`).
    - Bare gateway roots (e.g. `http://localhost:4000`) keep
      `<base>/v1/chat/completions`.
    """
    b = base.rstrip("/")
    path = urllib.parse.urlsplit(b).path.rstrip("/")
    if path.endswith("/chat/completions"):
        return b
    if path.endswith(("/openai", "/openapi", "/v1")):
        return b + "/chat/completions"
    return b + "/v1/chat/completions"


def _expected_api_key_vars(backend: str, base_url: str) -> tuple[str, ...]:
    """The env vars that can supply the API key for `backend` at `base_url`,
    derived from the HTTP preset table so `_chat_litellm` and `readiness()`
    always name the exact same settings."""
    preset = config.http_preset_named(backend)
    if preset is not None:
        return preset.accepted_key_vars(base_url)
    return ("DAIMON_LLM_API_KEY", "LITELLM_API_KEY")


def _format_var_choices(names: tuple[str, ...]) -> str:
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} or {names[1]}"
    return f"{', '.join(names[:-1])}, or {names[-1]}"


def _chat_litellm(messages, model=None, temperature=None, timeout=None, retries=3, deadline=None):
    """POST chat completions to an OpenAI-compatible HTTP endpoint. Returns the
    assistant message content (str).

    Retries transient failures (timeout, connection, 5xx) with backoff; 4xx fails
    fast. Raises ChatError on giving up. Signature is callable-compatible with the
    fake injected in tests: _chat_litellm(messages, **kwargs) -> str.

    `temperature=None` (the default) resolves config.llm_temperature()
    (DAIMON_LLM_TEMPERATURE, default 0.0). An explicit argument always wins.

    `deadline` (time.monotonic() seconds) is a TOTAL budget across all attempts
    AND within a single in-flight call: each attempt's socket timeout is capped
    to the remaining time, retrying stops once the deadline would be exceeded,
    and the response body is read in a loop that re-checks the deadline
    between reads — a single call that keeps delivering bytes cannot outrun
    the budget the way one blocking read() could (#298).

    Error messages NEVER include the HTTP response body — error payloads can echo
    request contents/secrets, and hooks log these messages.
    """
    if config.llm_host_declared():
        host_plan()
        raise _host_refusal("backend-not-preset", "host mode serves command presets only")
    base = config.llm_base_url()
    key = config.llm_api_key()
    backend_label = resolve_backend()["backend"]
    if not is_http_backend(backend_label):
        backend_label = "litellm"
    if not key:
        expected = _format_var_choices(_expected_api_key_vars(backend_label, base))
        raise ChatError(f"No LLM API key (set {expected}).")
    mdl = model or config.llm_model()
    if not mdl:
        raise ChatError("No LLM model (set DAIMON_LLM_MODEL or LITELLM_MODEL).")
    if timeout is None:
        timeout = config.timeout_seconds()
    if temperature is None:
        temperature = config.llm_temperature()

    # temperature is always sent explicitly — some upstreams reject requests
    # that omit it or send a value other than the one they pin.
    payload = {"model": mdl, "messages": messages, "temperature": temperature}
    if config.llm_no_cache():
        # LiteLLM per-request cache bypass. Opt-in only: strict upstreams may
        # reject unknown fields, so the default body must stay unchanged.
        payload["cache"] = {"no-cache": True}
    if config.llm_stream():
        # #531: without streaming the server emits zero bytes until the whole
        # completion is done, so urlopen's socket timeout becomes a hard
        # ceiling on total generation time — merge-sized completions cross it
        # at normal throughput and get killed healthy. Streamed, the socket
        # timeout bounds the inter-frame gap (measured max 0.31s on a live
        # gateway) and guards what it was always meant to: a dead connection.
        # stream_options keeps the usage block arriving (in a trailing
        # frame), so the per-call spend log line below stays lit.
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": True}
    body = json.dumps(payload).encode()
    endpoint = _chat_completions_url(base)
    last = None
    credential = config.inherited_credential()
    for attempt in range(retries):
        attempt_timeout = timeout
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DeadlineExhausted(f"LLM deadline exhausted after {attempt} tries: {last}")
            attempt_timeout = min(timeout, remaining)
        req = urllib.request.Request(
            endpoint,
            data=body,
            headers={"Content-Type": "application/json"},
        )
        if credential is not None:
            # The host supplies UTF-8 and authorizes only the configured endpoint.
            req.add_unredirected_header("Authorization", f"Bearer {key}".encode("utf-8"))
        else:
            req.add_header("Authorization", f"Bearer {key}")
        try:
            with urllib.request.urlopen(req, timeout=attempt_timeout) as r:
                raw = _read_within_deadline(r, deadline, attempt, last)
            if _looks_like_sse(raw):
                content, served, usage = _parse_sse(raw)
                if content is None:
                    # A stream that closed having delivered no content is the
                    # SSE twin of an empty HTTP 200 body — never return "".
                    raise ChatError("LLM stream closed with no content (body suppressed)")
            else:
                # Plain JSON — either streaming is off, or the gateway ignored
                # `stream: true` and answered with one object. Serve it.
                data = json.loads(raw)
                content = data["choices"][0]["message"]["content"]
                served = data.get("model")
                usage = data.get("usage") or {}
            if credential is not None:
                if not isinstance(content, str):
                    raise ChatError("LLM response content is not text (body suppressed)")
                served = served if isinstance(served, str) else None
                _reject_credential_echo(credential, content, served)
                if isinstance(usage, dict) and usage:
                    # The three raw counters below go straight to the log.
                    # Only integer counts may cross that boundary.
                    for field in ("total_tokens", "prompt_tokens", "completion_tokens"):
                        usage[field] = _int_or_none(usage.get(field))
                    if not isinstance(usage.get("completion_tokens_details"), dict):
                        usage.pop("completion_tokens_details", None)
                else:
                    usage = {}
            # #458 / scar 0032: record the model the response SAYS served this
            # call — the requested `mdl` is a gateway alias and proves nothing.
            # list.append is atomic under the GIL, so concurrent chunk threads
            # record safely; served_models() dedupes/sorts on read. Absent or
            # non-string field -> record nothing (honest absence, no guessing).
            if isinstance(served, str) and served.strip():
                note_served(served.strip())
            # Log the usage block as the wire sent it (raw keys, so an
            # Anthropic-only block says prompt=None here). The RECORD of this
            # call's spend is the normalized _note_call_usage entry below,
            # which the serializer folds into the checkpoint (#1235).
            if usage:
                log.info("LLM usage model=%s served=%s total_tokens=%s prompt=%s completion=%s provider_fields=%s",
                         mdl, served, usage.get("total_tokens"),
                         usage.get("prompt_tokens"), usage.get("completion_tokens"),
                         _provider_field_flags(usage))
            # #1235: the record behind that log line. An HTTP backend never
            # prices a call, so cost_usd is None here, not 0.
            _note_call_usage(
                backend_label,
                served.strip() if isinstance(served, str) and served.strip() else None,
                _normalize_usage(usage), None)
            return content
        except urllib.error.HTTPError as e:
            if 500 <= e.code < 600 and attempt < retries - 1:
                last = f"HTTP {e.code}"
            else:
                raise ChatError(f"LLM HTTP {e.code} (response body suppressed)")
        except (TimeoutError, urllib.error.URLError) as e:
            last = getattr(e, "reason", e)
            if attempt == retries - 1:
                raise ChatError(f"LLM unreachable/timeout after {retries} tries at {base}: {last}")
        backoff = 3 * (attempt + 1)
        if deadline is not None and time.monotonic() + backoff >= deadline:
            raise DeadlineExhausted(f"LLM deadline exhausted after {attempt + 1} tries: {last}")
        # `last` is "HTTP <code>" or the transport reason — never the response
        # body (it can echo request contents/secrets; see docstring).
        log.warning("LLM %s (attempt %d/%d), backing off %ds",
                    last, attempt + 1, retries, backoff)
        time.sleep(backoff)
    raise ChatError(f"LLM failed after {retries} tries: {last}")


# #28: the silent-fallback flag is sticky across calls within one capture so
# the caller can stamp that the weaker fallback backend produced the result.


def fallback_used() -> bool:
    return _call_state().fallback_used


def note_fallback_used() -> None:
    _call_state().fallback_used = True


def reset_fallback() -> None:
    _call_state().fallback_used = False


# #458 / scar 0032: the requested model name is ROUTING CONFIG, not provenance.
# Behind an OpenAI-compatible gateway it is an alias, and gateways run silent
# fallback chains — the call succeeds, a different model serves it, no error
# is raised (2026-07-30 live: the configured alias was served by a local
# Qwen3-30B; the response's own `model` field said so). That field is the only
# per-call truth, so _chat_litellm records it below. Module-sticky accessors
# deliberately mirror the #28 fallback pattern above: chat()'s `-> str`
# contract is consumed by every injectable-chat seam (serializer, cli, bench,
# test fakes) and must not change shape. reset_served_models() at the start of
# a capture; served_models() when stamping. The command backend exposes NO
# served-model info and records nothing — honest absence, never the requested
# name copied into the served slot.


def served_models() -> list:
    """Distinct served-model names observed since the last reset, sorted —
    deterministic stamp order regardless of chunk-thread completion order."""
    return sorted(set(_call_state().served_models))


def reset_served_models() -> None:
    _call_state().served_models.clear()


def note_served(name) -> None:
    """Record a served-model observation that did not come off this process's
    wire — today only #465's chunk-cache replay.

    A replayed cached chunk's recorded producer is a genuine observation of
    "a model whose output is in this checkpoint": the content joins the
    serialize exactly like a live call's would. Folding it into the same
    collector makes the EXISTING mixed-run detection (the serializer's
    substitution WARNING + `serialize:model-substituted` counter +
    `llm_model_served` stamp) cover replay-then-live-substitution with no new
    stamp logic. Same append-under-GIL contract as _chat_litellm's record; same
    honest-absence rule — a non-string or blank name records NOTHING rather
    than guessing (scar 0032)."""
    if isinstance(name, str) and name.strip():
        _call_state().served_models.append(name.strip())


# #1235: what each call cost. Capture-local records preserve chat()'s `-> str`
# contract while separating concurrent serialize calls.
# One record per SUCCESSFUL call (content returned), on every backend path,
# whether or not the backend reported usage, so the fold below can tell "every
# call reported" from "some did": a sum over a subset is a floor dressed as a
# total, and the stamp withholds counts rather than print one. A failed call
# records nothing: no content reached the checkpoint, and a retry's own
# successful call records its own spend. reset_usage() at the start of a unit
# of work; capture_cost() when stamping.


def _int_or_none(value):
    # bool is an int subclass; a usage field that says `true` is not a count.
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _normalize_usage(usage) -> dict | None:
    """Fold a backend's `usage` object into {prompt, completion, total} or
    None when it carries no complete count in either dialect.

    Two dialects exist on the wire. OpenAI-style (every /v1/chat/completions
    gateway): `prompt_tokens`, `completion_tokens`, `total_tokens`. Anthropic-
    style (`claude -p --output-format json`, measured 2026-10-26): `input_tokens`
    is the UNCACHED input only, beside `cache_creation_input_tokens` and
    `cache_read_input_tokens`, with `output_tokens` for the completion. The
    prompt is the documented sum of the three input parts; reading
    `input_tokens` alone said 2 for a 42k-token prompt. A gateway in front of
    Anthropic carries both dialects in one block (#535 keys on exactly that),
    and the OpenAI base keys are authoritative there.

    No guessing: a non-integer or missing count in the dialect's required
    fields yields None for the whole block. `total_tokens` is the only derived
    figure, and only as arithmetic over two present parts."""
    if not isinstance(usage, dict):
        return None
    prompt = _int_or_none(usage.get("prompt_tokens"))
    completion = _int_or_none(usage.get("completion_tokens"))
    if prompt is not None and completion is not None:
        total = _int_or_none(usage.get("total_tokens"))
        if total is None:
            total = prompt + completion
        return {"prompt_tokens": prompt, "completion_tokens": completion,
                "total_tokens": total}
    uncached = _int_or_none(usage.get("input_tokens"))
    output = _int_or_none(usage.get("output_tokens"))
    if uncached is None or output is None:
        return None
    # Absent cache fields mean no cache activity on that call, not unknown:
    # the dialect reports them whenever a cache was touched.
    written = _int_or_none(usage.get("cache_creation_input_tokens")) or 0
    read = _int_or_none(usage.get("cache_read_input_tokens")) or 0
    prompt = uncached + written + read
    return {"prompt_tokens": prompt, "completion_tokens": output,
            "total_tokens": prompt + output}


def _payload_model(payload) -> str | None:
    """The model a command backend's JSON object names, or None. A top-level
    `model` string first (OpenAI-shaped CLIs); else the single key of the
    claude CLI's `modelUsage` map. Two or more keys mean two models served
    one call, and no single name is honest."""
    if not isinstance(payload, dict):
        return None
    name = payload.get("model")
    if isinstance(name, str) and name.strip():
        return name.strip()
    per_model = payload.get("modelUsage")
    if isinstance(per_model, dict) and len(per_model) == 1:
        (name,) = per_model
        if isinstance(name, str) and name.strip():
            return name.strip()
    return None


def _payload_cost(payload) -> float | None:
    """`total_cost_usd` as the claude CLI prints it, or None."""
    if not isinstance(payload, dict):
        return None
    cost = payload.get("total_cost_usd")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool):
        return float(cost)
    return None


def _note_call_usage(backend, model, usage, cost_usd) -> None:
    """Record one successful call. `usage` is a _normalize_usage() result or
    None (the backend said nothing); `cost_usd` a float or None."""
    record = {"backend": backend, "model": model, "prompt_tokens": None,
              "completion_tokens": None, "total_tokens": None,
              "cost_usd": cost_usd}
    if usage is not None:
        record.update(usage)
    _call_state().usage_records.append(record)


def usage_records() -> list:
    """Copies of the per-call records since the last reset, in call order."""
    return [dict(r) for r in _call_state().usage_records]


def reset_usage() -> None:
    _call_state().usage_records.clear()


def capture_cost() -> dict:
    """Fold this unit of work's call records into the `capture_cost` stamp.

    Counts are the sum over every call, and only when every call reported;
    one silent call withholds all three (None) and logs which share went
    unreported. `cost_usd` likewise sums only when every call was priced.
    Zero calls is a measured zero (a full chunk-cache replay, or an injected
    chat), not an unknown, so the counts are 0 and cost 0.0 with no backend
    and no model to name. `backend` and `model` follow the llm_model_served
    convention: one distinct value is a string, more than one a sorted
    list, none at all is None.

    `calls` (#1236) is the number of records: every call a backend answered
    in this unit of work, a validation resample, a parse retry and a rescue
    on the fallback backend included; a call that raised before an answer
    is not a record. Never withheld, since a silent backend still answered.
    `daimon import` bounds its run on this count, not on its plan."""
    records = list(_call_state().usage_records)
    cost: dict = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
                  "cost_usd": 0.0, "backend": None, "model": None,
                  "calls": len(records)}
    backends = sorted({r["backend"] for r in records if r["backend"]})
    models = sorted({r["model"] for r in records if r["model"]})
    if backends:
        cost["backend"] = backends[0] if len(backends) == 1 else backends
    if models:
        cost["model"] = models[0] if len(models) == 1 else models
    silent = sum(1 for r in records if r["total_tokens"] is None)
    if silent:
        log.warning("capture cost withheld: %d of %d LLM calls reported no usage",
                    silent, len(records))
        cost.update(prompt_tokens=None, completion_tokens=None,
                    total_tokens=None, cost_usd=None)
        return cost
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        cost[key] = sum(r[key] for r in records)
    if all(r["cost_usd"] is not None for r in records):
        cost["cost_usd"] = float(sum(r["cost_usd"] for r in records))
    else:
        cost["cost_usd"] = None
    return cost


def resolve_backend() -> dict:
    """The single source of truth for which backend serves a chat() call.

    {"backend": "litellm"|"command"|<a preset name from PRESETS>,
     "source": "explicit"|"auto-key"|"auto-command"|"auto-none"}

    chat() calls this instead of re-deriving the "auto" cascade inline —
    daimon#475's rescue-posture code calls it too, and any other caller must,
    rather than re-implementing the decision a second time (two copies of
    one decision drift the moment either changes).

    Mirrors chat()'s dispatch exactly:
    - config.llm_backend() returns an explicit value ("litellm", "command",
      or a preset name) -> that backend, source "explicit".
    - "auto" + config.llm_api_key() truthy -> "litellm", source "auto-key".
    - "auto" + no key + _resolve_command() resolves -> "command", source
      "auto-command".
    - "auto" + no key + nothing resolves -> "litellm", source "auto-none".
      This is the branch where litellm is picked ONLY so _chat_litellm
      raises its helpful no-key error — `source` is what lets callers tell
      this apart from a real litellm install, and is the whole reason
      `source` exists. Do not collapse it.
    """
    backend, source = config.backend_cascade(lambda: _resolve_command() is not None)
    return {"backend": backend, "source": source}


def rescue_posture() -> str:
    """Whether a rescue path exists for the CURRENTLY CONFIGURED primary
    (daimon#475 part 2) — derived from resolve_backend(), never re-derived.

    Field evidence: a `command`-backend install ran a 78% capture error rate
    for 14 days while `daimon stats` showed `attempted 0, succeeded 0` —
    indistinguishable from "a rescue existed and was never needed". Posture
    is the missing fact: `chat()` returns from `_chat_command` at the top of
    its dispatch, before the litellm/fallback try block even exists, so a
    `command` primary has NO rescue direction by construction — no flag can
    conjure one.

    Five states, checked in this order (order matters):
    - "none": the resolved backend is a command backend ("command" or a
      preset, see is_command_backend) — all dispatch through _chat_command, which has no fallback branch at all.
      Checked FIRST because a command backend needs no credentials, so the
      no-backend test below must not claim it. An unknown backend string
      (config.llm_backend() is free text) is NOT a command backend,
      so it falls through to the litellm-family checks below — mirroring
      chat()'s own dispatch, which treats any other string as the litellm
      branch. Same rule, same edge case, same answer: no crash, no sixth
      state.
    - "no-backend": litellm family with neither credentials nor a resolvable
      command — nothing can serve a call, so there is no rescue question to
      answer and this must NOT nag about a missing fallback.

      This deliberately does NOT key on resolve_backend()'s "auto-none"
      source, which covers only the `auto` route to that state. Explicit
      `DAIMON_LLM_BACKEND=litellm` with no key reaches the identical reality
      by a different route, and keying on the source alone reported it as
      "gap" — advising the operator to install a fallback when what they
      actually lack is an API key. Verified against every backend/key/
      fallback/command combination: the source-only test changed
      rescue_gap's answer on real configurations, this one does not.
    - "disabled": litellm family, but config.llm_fallback() is off — the
      operator turned rescue off deliberately.
    - "covered": litellm family, fallback on, and a command backend
      resolves — a rescue path exists.
    - "gap": litellm family, fallback on, nothing resolves — the #341
      warning case.
    """
    resolved = resolve_backend()
    fallback = _resolve_fallback_command()
    # #747: resolving is not existing. DAIMON_LLM_COMMAND_FALLBACK=1 made the
    # rescue binary a program named `1` and posture read "covered" — an exec
    # that can only fail is no rescue, so both edges below must see no
    # fallback. The doctor names the missing binary (configure.status()).
    if fallback is not None and (_missing_binary(fallback[0])
                                 or not _credential_usable("command", fallback)):
        fallback = None
    if is_command_backend(resolved["backend"]):
        # #475: a command primary DOES have a rescue direction now, but only
        # when one is configured. Absent a fallback this must still read
        # "none" — #479 shipped that honesty and a chain of unverified CLIs
        # reading as "covered" would undo it.
        if not config.llm_fallback():
            return "disabled"
        return "covered" if fallback is not None else "none"
    if not config.llm_api_key() and _resolve_command() is None:
        return "no-backend"
    if not config.llm_fallback():
        return "disabled"
    if fallback is not None:
        return "covered"
    return "gap"


class Readiness(NamedTuple):
    """Whether a serialize call can reach a model, and by which path (#1502)."""
    ready: bool
    backend: str            # resolve_backend()["backend"], the configured primary
    served_by: str | None   # "primary" | "rescue" | None when not ready
    reason: str | None      # None when ready; no-api-key | no-model |
                            # no-command | binary-missing | host-preset
    detail: str | None      # the sentence a human reads; None when ready

    def payload(self) -> dict:
        """The flat JSON shape `configure --check` and `status --json` share."""
        return {"ready": self.ready, "resolved_backend": self.backend,
                "served_by": self.served_by, "reason": self.reason,
                "detail": self.detail}


_FD_UNUSABLE = "credential-fd-unusable"


def _fd_channels(command, backend=None):
    """The (credential name, fd variable) pairs the program takes by descriptor
    on this host, read from the pure table in `config.fd_channels`."""
    return config.fd_channels(backend, None if command is None else command[0])


def _fd_channel(command, backend, name):
    """The fd variable the program reads credential `name` from, or None."""
    return next((variable for n, variable in _fd_channels(command, backend)
                 if n == name), None)


def _credential_usable(backend, command=None):
    credential = config.inherited_credential()
    if credential is None:
        return True
    if credential.value is None:
        return False
    if is_http_backend(backend):
        return bool(config.llm_api_key())
    return _fd_channel(command, backend, credential.name) is not None


def _primary_credential_usable(backend):
    if config.inherited_credential() is None:
        return True
    cmd = _resolve_command() if is_command_backend(backend) else None
    return _credential_usable(backend, cmd)


def _rescue_usable() -> bool:
    """Whether _rescue would actually run a command now: fallback enabled, a
    rescue resolves, and its binary exists (the same three tests _rescue makes)."""
    fallback = _resolve_fallback_command()
    return bool(config.llm_fallback() and fallback is not None
                and not _missing_binary(fallback[0])
                and _credential_usable("command", fallback))


def readiness() -> Readiness:
    """THE answer to "can chat() serve a call under this config", judged
    without a model call and without running any program: only env, the env
    file and PATH lookups are read. The serialize pre-flight, the doctor,
    `configure --check` and `status --json` all read this, so they cannot
    disagree (derived from the resolvers chat() dispatches on, never
    re-derived)."""
    backend = resolve_backend()["backend"]
    try:
        host_plan()
    except HostPresetRefused as refused:
        return Readiness(False, backend, None, "host-preset", str(refused))
    if not _primary_credential_usable(backend):
        return Readiness(False, backend, None, _FD_UNUSABLE, _FD_UNUSABLE)
    if is_command_backend(backend):
        cmd = _resolve_command()
        if cmd is not None:
            missing = _missing_binary(cmd[0])
            if not missing:
                return Readiness(True, backend, "primary", None, None)
            reason, detail = "binary-missing", (
                f"command backend binary not found on PATH: {missing}")
        else:
            preset = preset_named(backend)
            if preset is not None:
                reason, detail = "binary-missing", (
                    f"{backend} backend binary not found on PATH: "
                    f"{preset.program}")
            else:
                reason, detail = "no-command", (
                    "no command backend: set DAIMON_LLM_COMMAND to the CLI "
                    "that should receive the transcript")
    else:
        if config.llm_api_key() and config.llm_model():
            return Readiness(True, backend, "primary", None, None)
        if not config.llm_api_key():
            preset = config.http_preset_named(backend)
            if preset is not None:
                expected = _format_var_choices(
                    preset.accepted_key_vars(config.llm_base_url()))
                reason, detail = "no-api-key", (
                    f"no LLM API key \u2014 set {expected} "
                    "(env or ~/.daimon/env)")
            else:
                reason, detail = "no-api-key", (
                    "no LLM API key \u2014 set DAIMON_LLM_API_KEY "
                    "(env or ~/.daimon/env)")
        else:
            reason, detail = "no-model", (
                "no LLM model \u2014 set DAIMON_LLM_MODEL "
                "(env or ~/.daimon/env)")
    if _rescue_usable():  # #383: a rescue-only configuration serves the call
        return Readiness(True, backend, "rescue", None, None)
    return Readiness(False, backend, None, reason, detail)


def _rescue(messages, deadline, exc, primary_label):
    """Hand a failed primary to THE configured fallback command, or re-raise.

    Shared by both dispatch edges (#475) so the three things that must travel
    together can never drift apart: the ledger-matched log literal, the
    capture's fallback flag, and the #341 deadline re-arm."""
    fallback = _resolve_fallback_command()
    if not (config.llm_fallback() and fallback is not None):
        raise exc
    if not _credential_usable("command", fallback):
        raise exc  # no rescue can run, so the primary diagnostic still applies
    missing = _missing_binary(fallback[0])
    if missing:
        # #747 coherence: posture already reads this config as none/gap, so
        # runtime must not attempt the doomed exec — that would log the
        # ledger-counted attempt literal, set the fallback flag, and bury the
        # primary's diagnostic under "binary not found" (#748 field case).
        # The primary error surfaces untouched instead.
        log.warning("llm.rescue skipped: fallback binary not found (%s)", missing)
        raise exc
    # #533: budget expiry is daimon's own clock, not a backend error — the
    # label decides which of two very different things gets debugged.
    reason = ("serialize deadline expired"
              if isinstance(exc, DeadlineExhausted) else primary_label)
    # The "llm.fallback backend=command" prefix is a ledger contract
    # (ledger.py counts attempts by matching this literal). Extend it, never
    # reword it — a rescue that logs anything else counts as zero attempts
    # and reproduces the "attempted 0" unreadability #475 was filed about.
    log.warning("llm.fallback backend=command (%s)", reason)
    note_fallback_used()
    if deadline is not None:
        # #341: the primary just drained the shared budget retrying the very
        # failure the fallback exists to rescue — handing the fallback the
        # remainder kills it on arrival. Re-arm to at least the configured
        # floor; a healthy remaining budget is never shrunk.
        deadline = max(deadline,
                       time.monotonic() + config.fallback_min_seconds())
    try:
        return _chat_command(messages, deadline, resolved=fallback)
    except ChatError as rescue_exc:
        # #748: the rescue's own failure must not destroy the primary's
        # diagnostic (field case: "binary not found: 1" buried the real "No
        # LLM model" error). Chain both — exception TEXT only, never payloads
        # (#744 redaction rule). Re-raised as the SAME type so
        # EmptyOutputError keeps its serializer retry class. `exc` is a
        # NoRescueAvailable placeholder on the rescue_unparseable path, where
        # `reason` is the honest primary description.
        primary = reason if isinstance(exc, NoRescueAvailable) else str(exc)
        raise type(rescue_exc)(
            f"rescue failed: {rescue_exc}; primary: {primary}"
        ) from rescue_exc


def rescue_unparseable(messages, deadline):
    """Hand a SUCCESSFUL-but-unusable primary response to the fallback (#663).

    chat()'s rescue only fires from its two `except ChatError` branches, so it
    covers everything that goes wrong INSIDE chat() — transport failures, a
    non-zero exit, and rc=0-with-empty-stdout, which is a content failure that
    reaches the rescue because EmptyOutputError subclasses ChatError. What it
    cannot see is a response that arrives intact and turns out to be unusable:
    by then chat() has already returned a string, and the caller discovers the
    problem on its own. The field case was a backend returning `rc=0`,
    `is_error: false`, `subtype: success` and prose where JSON belonged; the
    session stayed unserializable across repeated heals while a configured
    fallback sat unused.

    Same one hop as chat()'s rescue, and deliberately routed through _rescue
    so the three things that must travel together cannot drift: the
    ledger-matched log literal, the capture's fallback flag, and the #341 deadline
    re-arm. Raises NoRescueAvailable when no fallback resolves, so the caller
    can tell "nothing was tried" from "the rescue also failed".
    """
    host_plan()
    if not _primary_credential_usable(resolve_backend()["backend"]):
        raise ChatAuthError(_FD_UNUSABLE)
    return _rescue(
        messages, deadline,
        NoRescueAvailable("no rescue configured for unparseable output"),
        "primary returned unparseable output",
    )


def chat(messages, model=None, temperature=None, timeout=None, retries=3, deadline=None):
    """Dispatch to the configured backend. Either primary falls back to THE
    configured rescue command (DAIMON_LLM_COMMAND_FALLBACK) on ChatError when
    fallback is enabled and one resolves — one hop, never a chain (#475)."""
    host_plan()  # host mode: refuse before any backend is chosen
    backend = resolve_backend()["backend"]
    if not _primary_credential_usable(backend):
        raise ChatAuthError(_FD_UNUSABLE)
    if is_command_backend(backend):
        try:
            return _chat_command(messages, deadline)
        except ChatAuthError:
            # #1440: a rejected credential is never handed to a rescue command,
            # which would run the transcript on another credential. Raised as
            # is; the serializer turns it into the distinct cause.
            raise
        except ChatError as e:
            return _rescue(messages, deadline, e, "command backend failed")
    try:
        return _chat_litellm(messages, model=model, temperature=temperature,
                             timeout=timeout, retries=retries, deadline=deadline)
    except ChatAuthError:
        raise
    except ChatError as e:
        return _rescue(messages, deadline, e, "litellm failed")


def extract_json(text):
    """Pull a JSON object/array out of a model response, tolerating ```json
    fences ANYWHERE in the text — not only at the start (#311: a model that
    continues the transcript as prose and buries the payload in a mid-response
    fence still gets its JSON recovered).

    Order: whole string, then each fenced block in order (first parseable
    wins), then a raw_decode scan over every `{`/`[` start taking the LONGEST
    parseable span. Longest — not first — because prose can carry tiny inline
    objects, and first-{-to-last-} (the pre-#311 heuristic) dies whenever the
    prose contains template braces ({{ jinja }}), which any transcript
    touching templates or shell will produce.

    Raises json.JSONDecodeError when nothing parseable is found.
    """
    t = text.strip()
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        pass
    # Every fenced block, wherever it sits. split("```") puts fence interiors
    # at odd indices, including an unterminated trailing fence (old behavior
    # for a leading ``` with no closer — kept).
    parts = t.split("```")
    for k in range(1, len(parts), 2):
        block = parts[k]
        if block[:4].lower() == "json":
            block = block[4:]
        try:
            return json.loads(block.strip())
        except json.JSONDecodeError:
            continue
    # Balanced scan: try a strict decode at every plausible start, keep the
    # longest span that parses. raw_decode fails in O(1) on template braces.
    decoder = json.JSONDecoder()
    best = None
    best_len = -1
    for i, ch in enumerate(t):
        if ch not in "{[":
            continue
        try:
            obj, end = decoder.raw_decode(t, i)
        except json.JSONDecodeError:
            continue
        if end - i > best_len:
            best, best_len = obj, end - i
    if best_len >= 0:
        return best
    raise json.JSONDecodeError("no JSON object/array found in response", t, 0)


# ---- the command-backend preset table (#1440) -------------------------------
#
# ONE owner of what a NAMED command backend is. `name` is the value of
# DAIMON_LLM_BACKEND that selects it (never PATH presence, #546), `program` is
# the CLI it runs, and the row owns the facts that are about the PROGRAM and
# nothing else: how it runs without saving state, how its help says so, and
# how it reports a rejected credential. Every "is this a command backend",
# "does this program persist a session" and "was this a rejected credential"
# question is answered here, so a new host CLI is one row and no other file.

_HELP_PROBE_TIMEOUT = 15


def _help_text(exe, args):
    """`<exe> <args>` output. The one probe, going through _run_command like
    every other child; raises on exec failure or timeout."""
    credential = config.inherited_credential()
    plan = _host_plan_quiet()
    env = (_command_env(credential, plan)
           if credential is not None or plan is not None else None)
    rc, out, err = _run_command([exe, *args], None, _HELP_PROBE_TIMEOUT,
                                env, None)
    if rc != 0:
        raise RuntimeError(f"`{exe} {' '.join(args)}` exited {rc}")
    return out + err


def _claude_help_text(exe):
    """`claude --help`. A seam per program: tests replace it by name."""
    return _help_text(exe, CLAUDE_CLI.help_args)


def _codex_help_text(exe):
    """`codex exec --help`: --ephemeral is an option of `exec`, so that is the
    help that lists it."""
    return _help_text(exe, CODEX_CLI.help_args)


# resolved executable -> (state, detail); state is "supported", "unsupported"
# (the help listed no such flag) or "unverified" (the probe itself failed).
# One cache per preset: the answer is a property of the installed binary,
# learned once per process and never retried per call (#1261).
_claude_flag_cache: dict = {}
_codex_flag_cache: dict = {}


@dataclass(frozen=True)
class CommandPreset:
    name: str            # the DAIMON_LLM_BACKEND value that selects it
    program: str         # argv[0] basename it runs; what the rules key on
    command: str         # the command as written (the no-save flag is added later)
    output: str          # output spec (see _extract_output)
    input: str           # input spec (see _apply_input_spec)
    host: str            # what saves a session, for the doctor's wording
    no_save_flag: str    # the option that keeps a call out of the host's session store
    no_save_after: str | None  # argv word the flag goes right after; None = the program word
    help_args: tuple     # args that print the help which lists the flag
    help_text: Callable  # exe -> help text that lists the flag (late-bound probe seam)
    flag_cache: dict
    # Patterns matched against the part of the failed call's stderr that
    # carries the CLI's own verdict, meaning "the credential was rejected".
    # Empty = this program has no classifier yet, so every failure is an
    # ordinary one.
    auth_patterns: tuple = field(default_factory=tuple)
    # stderr -> the text the patterns run on. Each program mixes its verdict
    # with other output in its own way, so the row owns the extraction. The
    # default is the whole text.
    verdict_text: Callable = lambda err: err
    # How this program names the model it runs (#1566): option words that
    # take the model as their value (`--model x`, `--model=x`).
    model_flags: tuple = ("--model",)
    # Options whose value is a `key=value` override (codex `-c model="x"`).
    config_flags: tuple = ()
    # Isolation (#1606): options that give the call an empty value, so the
    # child reads text and writes JSON with nothing else in reach. Each is added
    # as `--flag=` only when the same help probe that answers the no-save flag
    # lists it. Applied to the preset's own command only (see _isolate_argv).
    isolation_flags: tuple = ()
    # The env variable this program reads its own temp dir from, when it
    # ignores TMPDIR. _call_env points it at the call's own directory.
    tmpdir_env: str | None = None
    # Host mode (DAIMON_LLM_HOST=1): what a host may declare for this row,
    # owned by host_mode.SPECS so the read surface can answer without llm.
    host_spec: host_mode.HostSpec | None = None


# #1077: the child still loads the user's plugins under DAIMON_DISABLE=1,
# including daimon's own MCP server. That launcher sees DAIMON_DISABLE and
# exits 0 before starting the server, the right call for the child, but
# Claude Code records that early exit as CONNECTION_CLOSED in its shared,
# machine-wide MCP failure cache, keyed by server name. For the next 15
# minutes every new session on the machine skips that server. The serializer
# only turns text into JSON and never needs an MCP tool, so
# --strict-mcp-config with no --mcp-config makes the child load none, and it
# never touches the shared cache.
#
# #1261: the call runs in a throwaway cwd, and Claude Code saves each call as a
# session under ~/.claude/projects/<temp-slug>/. The call is daimon's
# implementation detail, not a user session, so the row asks the host not to
# persist it. A Claude Code older than the flag exits on an unknown option, so
# the flag is added only when `claude --help` lists it.
#
# #1606: the call reads a whole transcript, which is untrusted text, to turn it
# into JSON. It needs no tool and no user setting, so the row also asks for
# `--tools=` (no built-in tool: nothing to steer into reading a local file) and
# `--setting-sources=` (no user, project or local settings: no hooks, no
# CLAUDE.md). Each is added only when `claude --help` lists it. The CLI keeps
# its own temp files under CLAUDE_CODE_TMPDIR (default /tmp, TMPDIR ignored,
# measured on 2.1.332), so that variable is pointed at the call's own dir.
CLAUDE_CLI = CommandPreset(
    name="claude-cli", program="claude",
    command="claude -p --model haiku --output-format json --strict-mcp-config",
    output="json:result", input="stdin", host="Claude Code",
    no_save_flag="--no-session-persistence", no_save_after=None,
    help_args=("--help",),
    help_text=lambda exe: _claude_help_text(exe),
    flag_cache=_claude_flag_cache,
    isolation_flags=("--tools", "--setting-sources"),
    tmpdir_env="CLAUDE_CODE_TMPDIR",
    host_spec=host_mode.SPECS["claude-cli"],
)

# #1440: the Codex CLI on its own runtime and credential. The call:
#   exec                      non-interactive; the prompt is stdin (`-`)
#   --ephemeral               (added by _preset_argv) no rollout file under
#                             CODEX_HOME/sessions, which the Codex sweep would
#                             read back as a user session and serialize again
#   --ignore-user-config      no config.toml (notify program, MCP servers);
#                             auth still resolves from CODEX_HOME
#   --ignore-rules            no execpolicy .rules
#   --skip-git-repo-check     the cwd is a throwaway temp dir
#   -s read-only              the call needs no tool, so the narrowest sandbox
#   -c project_doc_max_bytes=0  no AGENTS.md project docs
# No model is pinned in this legacy command: the Codex default stands. The host
# env (CODEX_HOME, HOME, any refresh-endpoint override) reaches the child
# unchanged and daimon adds nothing that writes or refreshes credentials.
# Host mode (DAIMON_LLM_HOST=1, see host_plan) replaces the whole command: a
# pinned program, -m <model>, the host's config.toml (no --ignore-user-config)
# and --strict-config.
#
# Failure classification, from a capture against Codex 0.171.0. Codex stderr
# mixes two kinds of line: tracing lines from background tasks (timestamp
# first: models refresh, MCP connector workers, token refresh) and the CLI's
# own verdict lines, which start with "ERROR: " at column 0. Background lines
# can say 401 or 451 in a call that dies of something else, so only verdict
# lines are classified; "ERROR: Reconnecting... N/5" is retry noise, not one.
# The verdicts captured: "unexpected status 401 Unauthorized" (not logged in),
# "workspace routing discovery unauthorized (401)" (broken token, refresh
# blocked) and "refresh token was revoked ... sign in again" (revoked).
# UNVERIFIED, so deliberately absent: the wording for an expired or reused
# refresh token was never captured. Such a message classifies as an ordinary
# failure until it is.
_CODEX_AUTH_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"\b401\b",
    r"refresh token was revoked",
    r"sign in again",
))


def _codex_verdict_text(err):
    """The CLI's own verdict lines of a Codex stderr: column-0 `ERROR: `
    lines, minus the `Reconnecting...` retry noise."""
    return "\n".join(
        line for line in (err or "").splitlines()
        if line.startswith("ERROR: ")
        and not line.startswith("ERROR: Reconnecting..."))


CODEX_CLI = CommandPreset(
    name="codex-cli", program="codex",
    command=("codex exec --ignore-user-config --ignore-rules "
             "--skip-git-repo-check -s read-only -c project_doc_max_bytes=0 -"),
    output="text", input="stdin", host="Codex",
    no_save_flag="--ephemeral", no_save_after="exec",
    # #1606: no isolation_flags and no tmpdir_env, on purpose. The row already
    # ships the equivalents (-s read-only = no tool reaches a file,
    # --ignore-user-config, --ignore-rules, project_doc_max_bytes=0), and
    # codex has no option naming its temp dir: it uses the process TMPDIR, which
    # the call already inherits from the host.
    help_args=("exec", "--help"),
    help_text=lambda exe: _codex_help_text(exe),
    flag_cache=_codex_flag_cache,
    auth_patterns=_CODEX_AUTH_PATTERNS,
    verdict_text=_codex_verdict_text,
    model_flags=("--model", "-m"), config_flags=("-c", "--config"),
    host_spec=host_mode.SPECS["codex-cli"],
)

PRESETS = (CLAUDE_CLI, CODEX_CLI)

# Kept for the doctor's and the tests' read of the claude row.
_CLAUDE_PRESET = (CLAUDE_CLI.command, CLAUDE_CLI.output)


HTTP_PRESETS = config.HTTP_PRESETS
http_preset_named = config.http_preset_named


def backend_names() -> tuple:
    """Every value DAIMON_LLM_BACKEND takes, from the tables."""
    return (
        "litellm",
        "command",
        *(p.name for p in PRESETS),
        *(p.name for p in HTTP_PRESETS),
    )


def preset_named(name):
    """The preset a DAIMON_LLM_BACKEND value names, or None."""
    return next((p for p in PRESETS if p.name == name), None)


# ---- host mode for the command presets ---------------------------------------
#
# host_mode.plan validates what a host declared; here it is called at both
# transcript sinks (_chat_command, _chat_litellm) and at the entries above them
# (chat, rescue_unparseable, readiness), so no route reaches a backend without
# it, and a refusal becomes a ChatAuthError. _resolve_command stays total (a
# tuple or None): only host_plan raises.

HOST_PRESET_REASONS = host_mode.HOST_PRESET_REASONS
HostPlan = host_mode.HostPlan


def _host_refusal(reason, detail):
    return HostPresetRefused(f"host mode refused: {reason} ({detail})", reason)


def host_plan(*, verify_program=False):
    """host_mode.plan with its refusal raised as the ChatAuthError the chat
    path never retries or rescues; None when host mode is not declared."""
    try:
        return host_mode.plan(config.host_declaration(), verify_program=verify_program)
    except host_mode.HostPresetRefused as refused:
        raise HostPresetRefused(str(refused), refused.reason) from None


def _host_plan_quiet():
    """host_plan() for the readers that describe a configuration (doctor,
    requested_model) and must not crash on a refused one: None then."""
    try:
        return host_plan()
    except HostPresetRefused:
        return None


def preset_command(preset):
    """The command a preset runs: the host plan's in host mode, else the row's."""
    plan = _host_plan_quiet()
    return plan.command if plan is not None and plan.backend == preset.name else preset.command


def host_program(preset):
    """The pinned program a preset runs in host mode, or None."""
    plan = _host_plan_quiet()
    return plan.program if plan is not None and plan.backend == preset.name else None


def is_http_backend(name) -> bool:
    """The one answer to "does this backend talk HTTP": `litellm` or any HTTP
    preset in `HTTP_PRESETS`."""
    return name == "litellm" or http_preset_named(name) is not None


# What the model is called when nothing names one: an explicit word, never
# another value borrowed in its place (#1566).
UNSPECIFIED_MODEL = "unspecified"


def _model_in_argv(argv, preset):
    """The model a command's own options name, or None."""
    flags = preset.model_flags if preset else ("--model",)
    config_flags = preset.config_flags if preset else ()
    for i, word in enumerate(argv):
        value = None
        for flag in flags:
            if word == flag:
                value = argv[i + 1] if i + 1 < len(argv) else None
            elif word.startswith(flag + "=") and flag.startswith("--"):
                value = word[len(flag) + 1:]
        if word in config_flags and i + 1 < len(argv):
            key, _, raw = argv[i + 1].partition("=")
            if key.strip() == "model":
                value = raw.strip().strip("\"'")
        if value and value.strip():
            return value.strip()
    return None


def requested_model() -> str:
    """THE answer to "which model was asked to serialize" (#1566).

    A command backend runs the model its own command names, so that flag is
    the truth, not DAIMON_LLM_MODEL (two declarations that can disagree). The
    effective command is the operator's DAIMON_LLM_COMMAND, else the named
    preset's own command (the host plan's command in host mode, which names
    the declared model), read from the string so PATH plays no part. When the
    command names no model, the model setting is the next word, and when that
    is empty too the answer is UNSPECIFIED_MODEL. An HTTP backend asks for the
    model setting (or its preset default). Every reader that DESCRIBES the
    serializing model (cache key, checkpoint stamp) calls this; the HTTP call
    itself reads config.llm_model() because there the setting IS the request.

    This is the REQUESTED name (scar 0032): the served name is a receipt."""
    backend = resolve_backend()["backend"]
    if is_command_backend(backend):
        command = config.llm_command()
        if not command:
            preset = preset_named(backend)
            command = preset_command(preset) if preset else None
        argv = _split_command(command) if command else None
        named = _model_in_argv(argv, _preset_of(argv)) if argv else None
        return named or UNSPECIFIED_MODEL
    return config.llm_model() or UNSPECIFIED_MODEL


def is_command_backend(name) -> bool:
    """The one answer to "does this backend run a command": `command` (an
    operator-written string) or any preset in the table."""
    return name == "command" or preset_named(name) is not None


def _preset_of(argv):
    """The preset whose program `argv` runs, or None."""
    if not argv:
        return None
    base = os.path.basename(argv[0])
    return next((p for p in PRESETS if p.program == base), None)


def _session_flag(preset, exe):
    """(state, detail) for whether the program at `exe` takes the preset's
    no-save flag. An unverified probe (exec failure, timeout, bad exit) leaves
    the flag off, so the call still runs as before; the state stays visible for
    the doctor instead of being swallowed."""
    return _probe(preset, exe)[0]


def _lists_flag(text, flag):
    """True when the help `text` lists option `flag` as a whole word, so
    `--tools` does not match `--tools-foo`."""
    return re.search(rf"(?<![\w-]){re.escape(flag)}(?![\w-])", text) is not None


def _probe(preset, exe):
    """((state, detail), listed) for the program at `exe`: the no-save flag's
    state and the set of isolation flags its help lists. THE one help probe,
    run once per binary per process; an unverified probe lists nothing, so
    nothing is added and the call runs as before."""
    cache = preset.flag_cache
    if exe not in cache:
        try:
            text = preset.help_text(exe)
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            cache[exe] = (("unverified", f"{type(exc).__name__}: {exc}"),
                          frozenset())
        else:
            state = (("supported", "") if preset.no_save_flag in text
                     else ("unsupported", ""))
            cache[exe] = (state, frozenset(
                f for f in preset.isolation_flags if _lists_flag(text, f)))
    return cache[exe]


def claude_session_flag(exe):
    """(state, detail) for the claude at `exe` (see _session_flag)."""
    return _session_flag(CLAUDE_CLI, exe)


def _exe_of(argv) -> str:
    """The executable the argv will actually run: the same lookup exec does."""
    return shutil.which(argv[0]) or argv[0]


def _preset_argv(argv):
    """#1360: THE owner of how daimon runs a preset program without saving a
    session.

    Whether a model call is saved is a fact about the program, not about which
    setting named it, so the rule applies to every argv whose program is a
    preset's (the preset, DAIMON_LLM_COMMAND, the fallback). The flag is added
    only when the capability probe says "supported" and the argv lacks it; any
    other program, and every other probe state, returns the argv as written.

    The flag goes right after the word the row names: the program word, or for
    Codex the `exec` subcommand that owns the option. Its position then depends
    on nothing after it: not an operator's `--` terminator (an option placed
    after `--` would become the prompt), not the input mode's trailing prompt
    or file flag, not any argument the operator adds later."""
    preset = _preset_of(argv)
    if preset is None or preset.no_save_flag in argv:
        return argv
    if preset.no_save_after is None:
        at = 1
    elif preset.no_save_after in argv[1:]:
        at = argv.index(preset.no_save_after, 1) + 1
    else:
        return argv  # not the subcommand that owns the option
    if _session_flag(preset, _exe_of(argv))[0] == "supported":
        return [*argv[:at], preset.no_save_flag, *argv[at:]]
    return argv


def _isolate_argv(argv, command):
    """#1606: THE owner of the preset child's isolation. Only the preset's own
    command string is isolated: an operator-written DAIMON_LLM_COMMAND keeps
    the tools and settings its author chose. Each flag is added right after the
    program word as one `--flag=` token (an empty value, and no variadic option
    can swallow the prompt that follows), only when the probe listed it and the
    argv does not already carry the option."""
    preset = _preset_of(argv)
    if preset is None or not preset.isolation_flags or command != preset_command(preset):
        return argv
    listed = _probe(preset, _exe_of(argv))[1]
    add = [f"{f}=" for f in preset.isolation_flags if f in listed
           and not any(a == f or a.startswith(f"{f}=") for a in argv)]
    return [argv[0], *add, *argv[1:]] if add else argv


def _call_env(argv, env, call_dir, command):
    """#1606: `env` for a call whose own directory is `call_dir`. The preset's
    program keeps temp files under its own variable (CLAUDE_CODE_TMPDIR), so it
    is pointed at a subdirectory of `call_dir`: under the host's TMPDIR, and
    removed with the call. Set only for the preset's own command."""
    preset = _preset_of(argv)
    if preset is None or preset.tmpdir_env is None or command != preset_command(preset):
        return env
    tmp = os.path.join(call_dir, "tmp")
    os.makedirs(tmp, exist_ok=True)
    return {**env, preset.tmpdir_env: tmp}


def _split_command(command_str):
    """`command_str` as an argv, or None when shlex cannot split it (an
    unbalanced quote). The one place the doctor's helpers read a command
    string, so they agree on what an unreadable command is."""
    try:
        return shlex.split(command_str)
    except ValueError:
        return None


def unapplied_preset(command_str):
    """#1360: the preset whose program the command runs through a program
    daimon cannot classify (`env claude`, `npx codex`, `timeout 60 claude`,
    `sh -c "claude ..."`), so the no-save flag was NOT applied; None otherwise.
    Detection feeds a notice only: daimon never rewrites a command it did not
    recognise, because a wrong guess would hand an unknown option to someone
    else's program and fail every model call. A command already carrying the
    flag, or whose program is the preset's, is not reported."""
    argv = _split_command(command_str)
    if not argv or _preset_of(argv) is not None:
        return None
    for preset in PRESETS:
        if any(preset.no_save_flag in a for a in argv):
            continue
        shell = re.compile(rf"(?:^|[\s;&|(])(?:\S*/)?{re.escape(preset.program)}"
                           r"(?=\s|$)")
        for word in argv[1:]:
            if any(c.isspace() for c in word):
                if shell.search(word):
                    return preset
            elif os.path.basename(word) == preset.program:
                return preset
    return None


def claude_flag_unapplied(command_str) -> bool:
    return unapplied_preset(command_str) is CLAUDE_CLI


def effective_command(command_str) -> str:
    """`command_str` as it will really run (the doctor's view): the same
    _preset_argv the exec path applies, so the two cannot disagree. A string
    shlex cannot split is returned unchanged."""
    argv = _split_command(command_str)
    if argv is None:
        return command_str
    out = _isolate_argv(_preset_argv(argv), command_str)
    return command_str if out is argv else shlex.join(out)


def command_session_info(command_str):
    """(preset, (state, detail)) of the no-save flag for `command_str`, or None
    when its program is no preset's. A command that already carries the flag is
    "supported" without a probe."""
    argv = _split_command(command_str)
    preset = _preset_of(argv) if argv else None
    if preset is None:
        return None
    if preset.no_save_flag in argv:
        return preset, ("supported", "")
    return preset, _session_flag(preset, _exe_of(argv))


def claude_command_flag_state(command_str):
    """(state, detail) of the no-save flag for a claude `command_str`, or None
    when its program is not claude."""
    info = command_session_info(command_str)
    return info[1] if info and info[0] is CLAUDE_CLI else None


def classify_failure(argv, err):
    """The credential-rejected cause of a failed call of `argv`, or None.

    Keyed by the PROGRAM that ran (the same lookup the no-save rule uses), so a
    preset, an explicit DAIMON_LLM_COMMAND and a rescue are classified alike.
    Unknown text is an ordinary failure, never auth."""
    preset = _preset_of(argv)
    if preset is None or not preset.auth_patterns:
        return None
    verdict = preset.verdict_text(err or "")
    if any(p.search(verdict) for p in preset.auth_patterns):
        return "auth"
    return None


def _flatten_messages(messages):
    """Format messages for CLI input: role in caps, one newline between role and content,
    two newlines between messages."""
    return "\n\n".join(f"{m['role'].upper()}:\n{m['content']}" for m in messages)


class _Resolved(tuple):
    """A resolved (command, output_spec, input_spec) triple that also carries
    the variable that chose its input mode, so the arg-cap error and the
    doctor name the setting actually in effect without inferring it from the
    caller (#1220), and the label its spend is recorded under (#1235): the
    resolver that picked the triple is the one owner of that name. Still an
    ordinary 3-tuple everywhere it is unpacked."""
    input_setting: str
    label: str

    def __new__(cls, triple, input_setting, label):
        obj = super().__new__(cls, triple)
        obj.input_setting = input_setting
        obj.label = label
        return obj


def _setting_of(resolved) -> str:
    return getattr(resolved, "input_setting", "DAIMON_LLM_COMMAND_INPUT")


def _label_of(resolved) -> str:
    # A plain tuple (a test's monkeypatched resolver) is an explicit command.
    return getattr(resolved, "label", "command")


def _resolve_command():
    """Resolve the command backend (command_str, output_spec, input_spec) or
    None.

    Order: explicit DAIMON_LLM_COMMAND, else a preset from the table ONLY when
    the operator asked for that backend by name, else None. A preset always
    stays on stdin, so the input axis (#58) only matters for explicit
    commands.

    #546: the preset used to resolve on PATH presence alone, which handed the
    full transcript to whichever `claude` happened to be first on PATH with no
    opt-in anywhere. The asymmetry gave it away: how the prompt is delivered
    (DAIMON_LLM_COMMAND_INPUT) and how output is read
    (DAIMON_LLM_COMMAND_OUTPUT) both require explicit configuration, while the
    identity of the process RECEIVING the transcript did not.

    DAIMON_LLM_BACKEND=claude-cli (or codex-cli, #1440) is a named, deliberate
    choice, so it keeps the zero-config preset — that backend has no other
    implementation, and the consent is the naming. `auto` and the litellm rescue are not choices at
    all (PATH picked, not the operator), so they now require naming a
    command."""
    if config.llm_host_declared():
        # Host mode: the plan's pinned program, never PATH. A refused plan
        # resolves to nothing; the sinks raise the refusal itself.
        plan = _host_plan_quiet()
        if plan is None:
            return None
        preset = preset_named(plan.backend)
        return _Resolved((plan.command, preset.output, preset.input),
                         "DAIMON_LLM_COMMAND_INPUT", preset.name)
    cmd = config.llm_command()
    if cmd:
        return _Resolved((cmd, (config.llm_command_output() or "text"),
                          config.llm_command_input()),
                         "DAIMON_LLM_COMMAND_INPUT", "command")
    preset = preset_named(config.llm_backend().strip())
    if preset is not None and shutil.which(preset.program):
        # The RAW preset command: _chat_command applies _preset_argv at exec
        # time and effective_command() shows it to the doctor, so resolving
        # stays free of side effects (no `--help` probe of the program).
        return _Resolved((preset.command, preset.output, preset.input),
                         "DAIMON_LLM_COMMAND_INPUT", preset.name)
    return None


def _resolve_fallback_command():
    """Resolve THE rescue command (command_str, output_spec, input_spec) or
    None — one fallback per config, for every backend (#475).

    Explicit DAIMON_LLM_COMMAND_FALLBACK wins. Failing that, a compat shim:
    a litellm-family primary keeps falling back to _resolve_command(), which
    is what DAIMON_LLM_COMMAND meant before this existed. Without the shim,
    upgrading would silently delete the rescue path of every install that
    already had one (field data on one such install: 30 attempts, 6 rescues).

    The shim deliberately does NOT apply to a `command` primary: there
    DAIMON_LLM_COMMAND is the thing that just failed, and re-running the
    identical invocation is a retry wearing a rescue's clothes. That
    asymmetry is the whole reason the overload had to be split."""
    cmd = config.llm_command_fallback()
    if cmd:
        return _Resolved((cmd,
                          (config.llm_command_fallback_output() or "text"),
                          config.llm_command_fallback_input()),
                         "DAIMON_LLM_COMMAND_FALLBACK_INPUT", "fallback")
    if not is_command_backend(resolve_backend()["backend"]):
        primary = _resolve_command()
        if primary is None:
            return None
        # The shim runs the primary's triple AS the rescue: same command,
        # same input setting, recorded under the rescue's label (#1235).
        return _Resolved(tuple(primary), _setting_of(primary), "fallback")
    return None


def _missing_binary(command_str) -> str | None:
    """argv[0] of `command_str` when exec would refuse it, else None (#747).

    Splits with the same shlex.split _chat_command execs through, so this can
    never disagree with the exec about what argv[0] IS. shutil.which honours
    both PATH lookups and explicit paths; an unsplittable or empty command
    string cannot exec either, so it reports as its own missing name.

    ADVISORY: the check runs under the CALLING process's PATH — a detached
    hook child's PATH can differ, so exec can still fail after a None here
    (accepted limitation; the #748 chain covers that path)."""
    try:
        argv = shlex.split(command_str)
    except ValueError:
        return command_str
    if not argv:
        return command_str
    return None if shutil.which(argv[0]) else argv[0]


def fallback_missing_binary() -> str | None:
    """The resolved rescue's argv[0] when it does not exist, else None —
    the doctor's #747 surface, derived from the same resolution _rescue runs."""
    fallback = _resolve_fallback_command()
    return _missing_binary(fallback[0]) if fallback else None


def command_missing_binary() -> str | None:
    """#747 half two: the resolved PRIMARY command's argv[0] when it does not
    exist, else None. Same advisory seam as fallback_missing_binary — the
    doctor warns, ready semantics stay untouched (changing them ripples)."""
    cmd = _resolve_command()
    return _missing_binary(cmd[0]) if cmd else None


def prompt_bytes(messages) -> int:
    """The size of the prompt a command backend receives for `messages`: the
    same flatten and the same utf-8 byte count _apply_input_spec checks, so a
    caller sizing a prompt and the exec-time cap can never measure differently."""
    return len(_flatten_messages(messages).encode("utf-8"))


def input_limits() -> list:
    """Every command backend in the CONFIGURED chain with its prompt-size limit.

    One dict per backend that can actually run: {"role": "primary"|"rescue",
    "command": the command string, "setting": the variable that chose its input mode,
    "input": the mode, "limit": bytes | None}. arg mode is bounded by
    _ARG_MAX_BYTES; stdin and file:<flag> are not (None). A non-command primary
    (litellm) has no entry. The rescue is listed only when _rescue would run it
    (fallback enabled, resolves, binary exists), derived from the same
    resolution _rescue and rescue_posture() use, never re-derived (#1220)."""
    def _limit(spec):
        return _ARG_MAX_BYTES if spec == "arg" else None

    out = []
    if is_command_backend(resolve_backend()["backend"]):
        cmd = _resolve_command()
        if cmd is not None:
            out.append({"role": "primary", "command": cmd[0],
                        "setting": _setting_of(cmd),
                        "input": cmd[2], "limit": _limit(cmd[2])})
    fallback = _resolve_fallback_command()
    if (config.llm_fallback() and fallback is not None
            and not _missing_binary(fallback[0]) and _credential_usable("command", fallback)):
        out.append({"role": "rescue",
                    "command": fallback[0],
                    "setting": _setting_of(fallback),
                    "input": fallback[2], "limit": _limit(fallback[2])})
    return out


def _limit_for(role: str):
    for x in input_limits():
        if x["role"] == role and x["limit"] is not None:
            return x
    return None


def primary_prompt_limit():
    """The primary's bounded input limit ({"limit", "setting", "command", ...})
    or None. A HARD cap: a prompt over it cannot be served by the backend that
    runs first, so nothing can serve it (#1220)."""
    return _limit_for("primary")


def rescue_prompt_limit():
    """The rescue's bounded input limit or None (unbounded, or no rescue that
    would run). A SOFT cap: a prompt over it still runs on the primary, it
    just has no rescue. Prompts a caller can choose the size of (merges) are
    sized to it (#1220)."""
    return _limit_for("rescue")


def _extract_output(stdout, output_spec):
    """Extract the LLM response from command output as (text, payload).

    output_spec format:
    - "text": (stripped stdout, None); a bare string can carry no usage
    - "json:<key>": (obj[key], obj); the whole object travels with the text
      so the caller can read `usage` and the claude CLI's cost beside the
      answer (#1235) without parsing stdout twice
    """
    if output_spec.startswith("json:"):
        key = output_spec[len("json:"):]
        obj = json.loads(stdout)
        return obj[key], obj
    return stdout.strip(), None


# Conservative byte ceiling for arg-mode prompts. Linux caps a single argv
# element well under this (MAX_ARG_STRLEN, 128KiB) and the total argv+environ
# against ARG_MAX (typically a few hundred KiB to a few MiB depending on OS);
# 100_000 bytes leaves headroom under the tightest of those limits across
# platforms so a chunked/merge-sized prompt fails loud with a named ChatError
# — pointing at file:/stdin mode — instead of a raw OSError E2BIG from the
# kernel exec() call.
_ARG_MAX_BYTES = 100_000


def _apply_input_spec(argv, prompt_text, input_spec, cwd,
                      setting="DAIMON_LLM_COMMAND_INPUT"):
    """Wire `prompt_text` into argv/stdin per `input_spec`. Returns
    (argv, stdin_text) for `_run_command`.

    - "stdin": argv unchanged, prompt piped via stdin (original behavior).
    - "arg": prompt appended as ONE final raw argv element — never
      string-interpolated into the command template, so it can never reach a
      shell (preserves _run_command's never-touches-shell contract). Guarded
      by _ARG_MAX_BYTES.
    - "file:<flag>": prompt written to a 0600 tempfile inside `cwd` (the
      same per-call tempdir the caller already tempfile.mkdtemp()s and
      shutil.rmtree()s in a finally — covers cleanup on success, failure,
      AND timeout), then "<flag> <path>" appended to argv.

    Any input_spec other than "arg"/"file:..." is treated as "stdin" —
    config.llm_command_input() already fails unrecognized values open to
    "stdin" before this is ever called, so this is a defensive default only.
    """
    if input_spec == "arg":
        size = len(prompt_text.encode("utf-8"))
        if size > _ARG_MAX_BYTES:
            raise ChatError(
                f"prompt too large for arg-mode command input ({size} bytes "
                f"> {_ARG_MAX_BYTES}-byte limit) — switch "
                f"{setting} to file:<flag> or the stdin default"
            )
        return [*argv, prompt_text], ""
    if input_spec.startswith("file:"):
        # config.llm_command_input() already normalizes the flag, but strip
        # again here so a spec that reaches this boundary directly (tests,
        # future callers) can't smuggle whitespace padding into argv — a
        # silent misconfiguration most CLIs won't match.
        flag = input_spec[len("file:"):].strip()
        if not flag:  # empty-flag spec is unusable — same treatment as stdin
            return argv, prompt_text
        path = os.path.join(cwd, "prompt.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(prompt_text)
        os.chmod(path, 0o600)
        return [*argv, flag, path], ""
    return argv, prompt_text


# #474 reverses #56's truncate-per-run rule on field evidence: 143 lifetime
# errors left exactly ONE line, and a question about them stayed open nine days
# while every new failure erased the evidence for the last. The log is now a
# BOUNDED APPEND — a byte cap trimmed oldest-first, chosen over rotation
# because rotation is more machinery (numbering, N-file cleanup, a second path
# every reader has to know about) for the same "cannot grow without limit"
# guarantee. 512 KiB is thousands of entries and rounding error next to one
# transcript.
_STDERR_LOG_MAX_BYTES = 512 * 1024


def _log_backend_stderr(argv0, err, header, out=None) -> str:
    """Append redacted command-backend diagnostics to backend-stderr.log and
    return a hint embeddable in a ChatError message: the log path on success,
    "stderr suppressed" on any OSError — logging must never mask the real
    failure (fail-open on the logging seam, #225).

    The log is an ARCHIVE bounded to the last _STDERR_LOG_MAX_BYTES, each entry
    UTC-stamped so it correlates with serialize.log and checkpoint ages. It was
    truncate-per-run — "the last failure", not an archive — until the field
    showed a repeating failure destroying its own history exactly when the
    repetition IS the diagnosis (#56, reversed on evidence by #474).

    `out` is the backend's stdout, appended under a label AFTER stderr:
    agent-style CLIs (claude among them) report errors on stdout with an
    empty stderr, so a stderr-only log was a bare header exactly when the
    user most needed the cause (#250). Both streams are the user's own disk,
    same trust domain as the transcript — scrubbed, never on any wire."""
    hint = "stderr suppressed"
    try:
        d = config.log_dir()
        d.mkdir(parents=True, exist_ok=True)
        p = d / "backend-stderr.log"
        # CLI backends can echo prompt fragments (transcript text) into
        # either stream — scrub before it persists (#141).
        err_logged, _ = redact.redact_text(err or "")
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        body = f"--- {stamp} ---\n{header}\n{err_logged}\n"
        if out is not None:
            out_logged, _ = redact.redact_text(out)
            body += f"--- stdout ---\n{out_logged}\n"
        try:
            prior = p.read_bytes()
        except OSError:
            prior = b""  # absent (first failure) or unreadable: still log this one
        raw = prior + body.encode("utf-8")
        if len(raw) > _STDERR_LOG_MAX_BYTES:
            raw = raw[-_STDERR_LOG_MAX_BYTES:]
            # The tail slice can land mid-character; dropping through the first
            # newline discards those bytes with the half entry they belong to.
            nl = raw.find(b"\n")
            raw = raw[nl + 1:] if nl != -1 else b""
        p.write_bytes(raw)
        hint = f"stderr: {p}"
    except OSError:
        pass
    return hint


def _command_env(credential, plan=None):
    env = {**os.environ, "DAIMON_DISABLE": "1"}
    if plan is not None:
        # Host mode: the child sees the declared config dir and none of the
        # ambient settings the program reads its own config or login from.
        spec = host_mode.SPECS[plan.backend]
        for name in [n for n in env if n.startswith(spec.env_drop)]:
            del env[name]
        if plan.config_home is not None:
            env[spec.config_env] = plan.config_home
    if credential is not None:
        for name in (credential.name, "DAIMON_CREDENTIAL_FD", "DAIMON_CREDENTIAL_NAME"):
            env.pop(name, None)
    return env


@contextmanager
def _credential_pipe(value):
    """Give one model call an independent stream ending at the credential's EOF."""
    finished = threading.Event()
    failed = threading.Event()

    def feed(writer):
        try:
            data = memoryview(value.encode("utf-8"))
            while data and not finished.is_set():
                try:
                    data = data[os.write(writer, data):]
                except BlockingIOError:
                    # A child may never read. Wake promptly when its call ends.
                    finished.wait(0.01)
        except OSError:
            failed.set()
        finally:
            os.close(writer)

    # Pipe capacity may be smaller than a valid credential. Run the writer
    # alongside the child, closing both ends even on failed exec or timeout.
    with ExitStack() as cleanup:
        try:
            reader, writer = os.pipe()
            cleanup.callback(os.close, reader)
            with ExitStack() as setup:
                setup.callback(os.close, writer)
                os.set_blocking(writer, False)
                thread = threading.Thread(target=feed, args=(writer,))
                thread.start()
                setup.pop_all()  # the running writer now owns this descriptor
        except (AttributeError, OSError, RuntimeError):
            raise ChatAuthError(_FD_UNUSABLE) from None
        cleanup.callback(thread.join)
        cleanup.callback(finished.set)
        yield reader
    if failed.is_set():
        raise ChatAuthError(_FD_UNUSABLE)


def _reject_credential_echo(credential, *fields):
    if credential is not None and any(
            isinstance(field, str) and credential.value in field for field in fields):
        raise ChatAuthError("backend echoed credential (output suppressed)")


def _require_host_flags(preset, argv):
    """Host mode: the flags that keep the call from saving a session or
    reading user settings are required, not best effort. The help probe that
    decides them runs at exec, so this is raised here and not in host_plan."""
    if preset.host_spec.requires_no_save and preset.no_save_flag not in argv:
        raise _host_refusal("ephemeral-unavailable",
                            f"{preset.program} does not list {preset.no_save_flag}")
    for flag in preset.isolation_flags:
        if f"{flag}=" not in argv:
            raise _host_refusal("isolation-unavailable",
                                f"{preset.program} does not list {flag}")


def _chat_command(messages, deadline, resolved=None):
    """Serialize via a headless LLM CLI. Prompt reaches it per the resolved
    input spec — stdin by default, or arg/file:<flag> for CLIs that don't
    read stdin (DAIMON_LLM_COMMAND_INPUT, #58); runs isolated
    (DAIMON_DISABLE=1, temp cwd). Raises ChatError on any failure — never
    echoes prompt/stdout/stderr (they can carry secrets).

    `resolved` lets the caller supply an already-resolved
    (command, output_spec, input_spec) triple instead of re-deriving the
    primary — that is how the #475 rescue runs the FALLBACK's own specs
    rather than the primary's.

    The arg-cap error names the variable the resolved triple carries: the one
    that chose THIS backend's input mode (#1220)."""
    plan = host_plan(verify_program=True)
    if plan is not None:
        # Host mode: the program is the pinned one whoever resolved what.
        preset = preset_named(plan.backend)
        resolved = _Resolved((plan.command, preset.output, preset.input),
                             "DAIMON_LLM_COMMAND_INPUT", preset.name)
    elif resolved is None:
        resolved = _resolve_command()
    if not resolved:
        raise ChatError(
            "No command backend: set DAIMON_LLM_COMMAND to the CLI that should "
            "receive the transcript, or set DAIMON_LLM_BACKEND to a named preset "
            f"({', '.join(p.name for p in PRESETS)}). Since #546 a CLI on PATH "
            "is no longer adopted implicitly.")
    command, output_spec, input_spec = resolved
    credential = config.inherited_credential()
    if not _credential_usable("command", resolved):
        raise ChatAuthError(_FD_UNUSABLE)
    argv = _isolate_argv(_preset_argv(shlex.split(command)), command)
    if plan is not None:
        _require_host_flags(preset, argv)
    prompt_text = _flatten_messages(messages)
    timeout = config.timeout_seconds()
    if deadline is not None:
        timeout = min(timeout, max(0.0, deadline - time.monotonic()))
        if timeout <= 0:
            raise DeadlineExhausted("LLM deadline exhausted before command backend")
    env = _command_env(credential, plan)
    cwd = tempfile.mkdtemp(prefix="daimon-cli-")
    try:
        argv, stdin_text = _apply_input_spec(
            argv, prompt_text, input_spec, cwd, _setting_of(resolved))
        env = _call_env(argv, env, cwd, command)
        try:
            if credential is None:
                rc, out, err = _run_command(argv, stdin_text, timeout, env, cwd)
            else:
                fd_variable = _fd_channel(resolved, None, credential.name)
                with _credential_pipe(credential.value) as fd:
                    env[fd_variable] = str(fd)
                    rc, out, err = _run_command(
                        argv, stdin_text, timeout, env, cwd, pass_fds=(fd,))
                _reject_credential_echo(credential, err, out)
        except FileNotFoundError:
            raise ChatError(f"command backend binary not found: {argv[0]}")
        except subprocess.TimeoutExpired:
            raise ChatError("command backend timed out")
        if rc != 0:
            # stderr stays OFF every wire, but the user's own disk is the same
            # trust domain as the transcript being serialized — discarding it
            # locally turned every backend failure into guesswork (#56, exit
            # 101 in the field with zero diagnostics). Bounded append: a
            # repeating failure must not erase its own history (#474).
            hint = "output suppressed" if credential is not None else _log_backend_stderr(
                argv[0], err, f"command backend exit {rc} (argv0: {argv[0]})",
                out=out)
            if classify_failure(argv, err) == "auth":
                # #1440: the program's own classifier says its credential was
                # rejected. Same message and same log as any other exit, plus
                # the type that keeps it away from a rescue and a parse retry.
                raise ChatAuthError(
                    f"command backend exited {rc}: credential rejected ({hint})")
            raise ChatError(f"command backend exited {rc} ({hint})")
        try:
            text, payload = _extract_output(out, output_spec)
        except (json.JSONDecodeError, KeyError, TypeError):
            raise ChatError("command backend output unparseable (body suppressed)")
        # JSON escaping can hide an echo in stdout until its strings are decoded.
        model = _payload_model(payload)
        _reject_credential_echo(credential, text, model)
        if not text or not text.strip():
            # rc=0 with nothing to show for it (#225, field incident: 4+ full
            # serialize runs died on this with zero diagnostics — same
            # blind spot #56 fixed for non-zero exits). Same local stderr
            # log, a distinguishable header, and a distinguishable exception
            # type so the serializer can retry it like an empty HTTP 200 body.
            hint = "output suppressed" if credential is not None else _log_backend_stderr(
                argv[0], err, f"command backend empty output (argv0: {argv[0]})",
                out=out)
            raise EmptyOutputError(f"command backend returned empty output ({hint})")
        log.info("LLM command backend ok argv0=%s", argv[0])
        # #1235: a `json:<key>` object may carry `usage` (and, from the claude
        # CLI, a dollar cost and the served model); `text` carries nothing and
        # records a call that said nothing, never a guessed count.
        usage = _normalize_usage(payload.get("usage")) if isinstance(payload, dict) else None
        _note_call_usage(_label_of(resolved), model, usage,
                         _payload_cost(payload))
        return text
    finally:
        shutil.rmtree(cwd, ignore_errors=True)
