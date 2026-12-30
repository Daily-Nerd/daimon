"""#1502 part A: one serializer-readiness answer, read by every caller."""
import itertools
import json
import pathlib
import subprocess

import pytest

from daimon_briefing import cli, configure
from daimon_briefing.serialize import llm
from daimon_briefing.cli import serialize as cs

_LLM_VARS = (
    "DAIMON_LLM_BACKEND", "DAIMON_LLM_API_KEY", "LITELLM_API_KEY",
    "DAIMON_LLM_MODEL", "LITELLM_MODEL", "DAIMON_LLM_BASE_URL",
    "LITELLM_BASE_URL", "DAIMON_LLM_COMMAND", "DAIMON_LLM_COMMAND_OUTPUT",
    "DAIMON_LLM_COMMAND_INPUT", "DAIMON_LLM_COMMAND_FALLBACK",
    "DAIMON_LLM_COMMAND_FALLBACK_OUTPUT", "DAIMON_LLM_COMMAND_FALLBACK_INPUT",
    "DAIMON_LLM_FALLBACK",
)
_PATH = pathlib.Path("/t.jsonl")


@pytest.fixture
def env(monkeypatch):
    """Empty LLM config, `claude` on PATH (and nothing else)."""
    for var in _LLM_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(llm.shutil, "which",
                        lambda b: "/usr/bin/claude" if b == "claude" else None)
    return monkeypatch


def _configure(mp, backend, key, model, cmd, fbcmd, fallback):
    mp.setenv("DAIMON_LLM_BACKEND", backend)
    if key:
        mp.setenv("DAIMON_LLM_API_KEY", "k")
    if model:
        mp.setenv("DAIMON_LLM_MODEL", "m")
    if cmd:
        mp.setenv("DAIMON_LLM_COMMAND", "claude -p")
    if fbcmd:
        mp.setenv("DAIMON_LLM_COMMAND_FALLBACK", "claude -p")
    mp.setenv("DAIMON_LLM_FALLBACK", fallback)


_MATRIX = list(itertools.product(
    ["auto", "litellm", "gemini-api", "command", "claude-cli", "codex-cli"],
    [0, 1], [0, 1], [0, 1], [0, 1], ["1", "0"]))


@pytest.mark.parametrize("cfg", _MATRIX, ids=lambda c: "-".join(map(str, c)))
def test_every_caller_gives_the_same_readiness_answer(env, cfg):
    _configure(env, *cfg)
    status_ready = configure.status()["ready"]
    preflight_ok = cs._preflight_error(_PATH) is None
    assert status_ready == preflight_ok, "status() and the pre-flight disagree"


@pytest.mark.parametrize("cfg", _MATRIX, ids=lambda c: "-".join(map(str, c)))
def test_readiness_is_the_one_answer(env, cfg):
    _configure(env, *cfg)
    r = llm.readiness()
    assert r.ready == (cs._preflight_error(_PATH) is None)
    assert r.ready == configure.status()["ready"]
    if r.ready:
        assert r.served_by in ("primary", "rescue") and r.reason is None
    else:
        assert r.served_by is None and r.reason and r.detail


def test_command_backend_without_a_command_is_not_ready(env):
    env.setenv("DAIMON_LLM_BACKEND", "command")
    r = llm.readiness()
    assert (r.ready, r.reason) == (False, "no-command")
    assert cs._preflight_error(_PATH) is not None


def test_preset_whose_binary_is_missing_is_not_ready(env):
    env.setenv("DAIMON_LLM_BACKEND", "codex-cli")
    r = llm.readiness()
    assert (r.ready, r.reason) == (False, "binary-missing")
    assert "codex" in r.detail
    assert cs._preflight_error(_PATH) is not None


def test_auto_with_key_and_no_model_and_fallback_off_is_not_ready(env):
    _configure(env, "auto", 1, 0, 1, 0, "0")
    r = llm.readiness()
    assert (r.ready, r.reason) == (False, "no-model")
    assert cs._preflight_error(_PATH) is not None


def test_rescue_only_configuration_is_ready(env):
    _configure(env, "litellm", 0, 0, 1, 0, "1")
    r = llm.readiness()
    assert (r.ready, r.served_by, r.backend) == (True, "rescue", "litellm")
    assert cs._preflight_error(_PATH) is None


def test_explicit_fallback_command_alone_is_a_rescue(env):
    _configure(env, "litellm", 0, 0, 0, 1, "1")
    r = llm.readiness()
    assert (r.ready, r.served_by) == (True, "rescue")
    assert cs._preflight_error(_PATH) is None


def test_missing_key_is_named_when_nothing_rescues(env):
    env.setenv("DAIMON_LLM_BACKEND", "litellm")
    r = llm.readiness()
    assert (r.ready, r.reason) == (False, "no-api-key")
    assert r.detail.startswith("no LLM API key")
    env.setenv("DAIMON_LLM_API_KEY", "k")
    assert llm.readiness().reason == "no-model"


def test_readiness_runs_nothing(env):
    """The check never executes the configured program: no subprocess, no
    command seam, no `--help` probe."""
    def boom(*a, **k):
        raise AssertionError("readiness started a program")
    env.setattr(subprocess, "run", boom)
    env.setattr(subprocess, "Popen", boom)
    env.setattr(llm, "_run_command", boom)
    env.setattr(llm, "_claude_help_text", boom)
    env.setattr(llm, "_codex_help_text", boom)
    for backend in ("claude-cli", "codex-cli", "command", "auto"):
        env.setenv("DAIMON_LLM_BACKEND", backend)
        env.setattr(llm.shutil, "which", lambda b: f"/usr/bin/{b}")
        llm.readiness()


def test_resolve_command_returns_the_raw_preset_command(env):
    env.setenv("DAIMON_LLM_BACKEND", "claude-cli")
    env.setattr(llm, "_claude_help_text",
                lambda exe: pytest.fail("resolving must not probe"))
    cmd, _, _ = llm._resolve_command()
    assert cmd == llm.preset_named("claude-cli").command


# ---- the CLI ----------------------------------------------------------------

def _run(argv, capsys):
    rc = cli.main(argv)
    out = capsys.readouterr()
    return rc, out.out, out.err


def test_check_exit_0_when_ready(env, capsys):
    env.setenv("DAIMON_LLM_BACKEND", "claude-cli")
    rc, out, _ = _run(["configure", "--check"], capsys)
    assert rc == 0
    assert out.startswith("serializer: ready") and "claude-cli" in out


def test_check_exit_1_when_not_ready(env, capsys):
    env.setenv("DAIMON_LLM_BACKEND", "litellm")
    rc, out, _ = _run(["configure", "--check"], capsys)
    assert rc == 1 and "NOT ready" in out and "no LLM API key" in out


def test_check_json_keys(env, capsys):
    env.setenv("DAIMON_LLM_BACKEND", "litellm")
    rc, out, _ = _run(["configure", "--check", "--json"], capsys)
    data = json.loads(out)
    assert rc == 1
    assert list(data) == ["ready", "resolved_backend", "served_by", "reason",
                          "detail"]
    assert data["ready"] is False and data["reason"] == "no-api-key"
    assert data["resolved_backend"] == "litellm" and data["served_by"] is None
    env.setenv("DAIMON_LLM_BACKEND", "claude-cli")
    rc, out, _ = _run(["configure", "--check", "--json"], capsys)
    data = json.loads(out)
    assert rc == 0 and data["ready"] is True
    assert data["served_by"] == "primary" and data["reason"] is None


def test_check_writes_nothing_and_never_prompts(env, capsys, tmp_path):
    env_file = tmp_path / "envfile"
    env.setenv("DAIMON_ENV_FILE", str(env_file))
    env.setenv("DAIMON_LLM_BACKEND", "litellm")
    env.setattr("sys.stdin.isatty", lambda: True, raising=False)
    env.setattr("builtins.input",
                lambda *a: pytest.fail("--check must never prompt"))
    before = sorted(p.name for p in tmp_path.rglob("*"))
    rc, _, _ = _run(["configure", "--check"], capsys)
    assert rc == 1
    assert not env_file.exists()
    assert sorted(p.name for p in tmp_path.rglob("*")) == before


@pytest.mark.parametrize("extra", [["--backend", "litellm"], ["--test"],
                                   ["--init"], ["--model", "x"]])
def test_check_refuses_other_flags_with_exit_2(env, capsys, extra):
    rc, _, err = _run(["configure", "--check", *extra], capsys)
    assert rc == 2 and "--check" in err


def test_json_requires_check(env, capsys):
    rc, _, err = _run(["configure", "--json"], capsys)
    assert rc == 2 and "--json" in err


def test_status_json_carries_the_same_serializer_answer(env, capsys):
    env.setenv("DAIMON_LLM_BACKEND", "claude-cli")
    rc, out, _ = _run(["status", "--json"], capsys)
    ser = json.loads(out)["serializer"]
    r = llm.readiness()
    assert ser == {"ready": r.ready, "resolved_backend": r.backend,
                   "served_by": r.served_by, "reason": r.reason,
                   "detail": r.detail}
