"""Pins what runs the transcript, before any host mode exists.

Two facts the host mode of the command presets builds on, so a change to
either shows up here first:

* the argv each preset really runs (probe answering "supported"), and
* the set of functions in llm.py that send a transcript anywhere.
"""
import ast
from pathlib import Path

import pytest

from daimon_briefing.serialize import llm

MSG = [{"role": "user", "content": "hi"}]
HELP_ALL = ("  --no-session-persistence  x\n  --ephemeral  e\n"
            "  --tools <tools...>  y\n  --setting-sources <sources>  z\n")

CLAUDE_ARGV = ["claude", "--tools=", "--setting-sources=", "--no-session-persistence",
               "-p", "--model", "haiku", "--output-format", "json",
               "--strict-mcp-config"]
CODEX_ARGV = ["codex", "exec", "--ephemeral", "--ignore-user-config",
              "--ignore-rules", "--skip-git-repo-check", "-s", "read-only",
              "-c", "project_doc_max_bytes=0", "-"]


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("DAIMON_ENV_FILE", str(tmp_path / "env"))
    for var in ("DAIMON_LLM_COMMAND", "DAIMON_LLM_COMMAND_FALLBACK",
                "DAIMON_LLM_HOST", "DAIMON_CREDENTIAL_FD"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(llm, "_claude_help_text", lambda exe: HELP_ALL)
    monkeypatch.setattr(llm, "_codex_help_text", lambda exe: HELP_ALL)
    monkeypatch.setattr(llm.shutil, "which", lambda b: "/usr/bin/" + b)
    llm.CLAUDE_CLI.flag_cache.clear()
    llm.CODEX_CLI.flag_cache.clear()


@pytest.mark.parametrize("backend, output, expected", [
    ("claude-cli", '{"result":"ok"}', CLAUDE_ARGV),
    ("codex-cli", "ok", CODEX_ARGV),
])
def test_the_preset_argv_golden(monkeypatch, backend, output, expected):
    monkeypatch.setenv("DAIMON_LLM_BACKEND", backend)
    seen = {}

    def fake(argv, stdin_text, timeout, env, cwd, **kw):
        seen.update(argv=argv, stdin=stdin_text)
        return 0, output, ""
    monkeypatch.setattr(llm, "_run_command", fake)
    assert llm.chat(MSG) == "ok"
    assert seen["argv"] == expected
    assert "USER:\nhi" in seen["stdin"]


def _callers(tree, is_sink):
    """Names of the functions whose body holds a call `is_sink` accepts."""
    found = set()
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if any(isinstance(n, ast.Call) and is_sink(n) for n in ast.walk(fn)):
                found.add(fn.name)
    return found


def _is_exec_or_post(call):
    f = call.func
    return ((isinstance(f, ast.Name) and f.id == "_run_command")
            or (isinstance(f, ast.Attribute) and f.attr == "urlopen"))


# Every function that puts bytes on a process or a socket. `_help_text` runs
# `<exe> --help`: no transcript. A new entry here is a new way for a
# transcript to leave: it must be added deliberately, and (host mode) gated.
TRANSCRIPT_SINKS = {"_chat_command", "_chat_litellm"}
NO_TRANSCRIPT = {"_help_text"}


def test_the_transcript_sinks_are_exactly_these():
    tree = ast.parse(Path(llm.__file__).read_text(encoding="utf-8"))
    assert _callers(tree, _is_exec_or_post) == TRANSCRIPT_SINKS | NO_TRANSCRIPT


def _is_host_plan(call):
    f = call.func
    return isinstance(f, ast.Name) and f.id == "host_plan"


def test_every_transcript_sink_and_entry_asks_the_host_plan_first():
    """Host mode: the two sinks and the entries above them all call
    host_plan(), so a route that skips a reader still meets the refusal."""
    tree = ast.parse(Path(llm.__file__).read_text(encoding="utf-8"))
    gated = _callers(tree, _is_host_plan)
    assert TRANSCRIPT_SINKS <= gated
    assert {"chat", "rescue_unparseable", "readiness"} <= gated
    assert NO_TRANSCRIPT.isdisjoint(gated)
