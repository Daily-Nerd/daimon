"""The `codex-cli` named backend and the credential-rejected cause (#1440).

The Codex CLI is never run for real here: every test that needs the program
puts a stand-in `codex` script first on PATH. The stand-in records what the
child received (argv, stdin, the credential env vars) so the contract "the host
env reaches the child unchanged, the prompt arrives on stdin" is read from the
child's side.
"""

import json
import os
import re
import shlex
import stat
import time

import pytest

from daimon_briefing import (cli, configure, ledger, render,
                             serializer)
from daimon_briefing.serialize import serialize_liveness
from daimon_briefing.serialize import llm
from daimon_briefing.hosts import hooks
from daimon_briefing.cli import configure_cmd
from daimon_briefing.cli import serialize as cli_serialize

pytestmark = pytest.mark.usefixtures("attended")

# Captured from Codex 0.171.0 (#1440): the three ways a call fails on a bad
# credential, with cf-ray, request ids and session ids scrubbed and the line
# structure kept. Tracing lines (timestamp first) come from background tasks;
# the CLI's own verdict lines start with "ERROR: " at column 0.
_HEADER = (
    "OpenAI Codex v0.171.0\n--------\nworkdir: /tmp/work\nmodel: m\n"
    "provider: openai\napproval: never\nsandbox: read-only\n"
    "session id: SESSION-ID\n--------\nuser\nReply with exactly the word OK.\n")

NOT_LOGGED_IN = (
    _HEADER
    + "2026-11-30T22:01:45.151761Z ERROR codex_api::endpoint::responses_websocket: "
      "failed to connect to Responses WebSocket stage=Unknown\n"
    + "ERROR: Reconnecting... 2/5\n"
    + "warning: Falling back from WebSockets to HTTPS transport. unexpected status "
      "401 Unauthorized: Missing bearer or basic authentication in header, url: "
      "wss://api.openai.com/v1/responses, cf-ray: CF-RAY\n"
    + "ERROR: Reconnecting... 1/5\nERROR: Reconnecting... 5/5\n"
    + "ERROR: unexpected status 401 Unauthorized: Missing bearer or basic "
      "authentication in header, url: https://api.openai.com/v1/responses, "
      "cf-ray: CF-RAY, request id: REQ-ID\n"
    + "ERROR: unexpected status 401 Unauthorized: Missing bearer or basic "
      "authentication in header, url: https://api.openai.com/v1/responses, "
      "cf-ray: CF-RAY, request id: REQ-ID\n")

REFRESH_BLOCKED = (
    "2026-11-30T22:02:01.220525Z ERROR codex_login::auth::manager: Failed to "
    "refresh token: error sending request for url (http://127.0.0.1:9/oauth/token)\n"
    + _HEADER
    + "2026-11-30T22:02:01.535195Z ERROR rmcp::transport::worker: worker quit with "
      "fatal: Transport channel closed, when UnexpectedServerResponse(\"HTTP 451: "
      "{\\\"message\\\":\\\"no_biscuit_no_service\\\"}\")\n"
    + "2026-11-30T22:02:01.550251Z ERROR codex_models_manager::manager: failed to "
      "refresh available models: unexpected status 401 Unauthorized: "
      "{\"detail\":\"Could not parse your authentication token. Please try "
      "signing in again.\"}, url: https://chatgpt.com/backend-api/codex/models"
      "?client_version=0.171.0, cf-ray: CF-RAY, request id: REQ-ID\n"
    + "ERROR: Reconnecting... 2/5\n"
    + "warning: Falling back from WebSockets to HTTPS transport. workspace routing "
      "discovery unauthorized (401)\n"
    + "ERROR: Reconnecting... 1/5\n"
    + "ERROR: workspace routing discovery unauthorized (401)\n"
    + "ERROR: workspace routing discovery unauthorized (401)\n")

REFRESH_REVOKED = (
    "2026-11-30T22:02:28.516766Z ERROR codex_models_manager::manager: failed to "
    "refresh available models: unexpected status 401 Unauthorized: Encountered "
    "invalidated oauth token for user, failing request, url: "
    "https://chatgpt.com/backend-api/codex/models?client_version=0.171.0, "
    "cf-ray: CF-RAY, request id: REQ-ID, auth error: 401, auth error code: "
    "token_revoked\n"
    + _HEADER
    + "2026-11-30T22:02:29.064946Z ERROR codex_login::auth::manager: Failed to "
      "refresh token status=401 Unauthorized\n"
    + "ERROR: Your access token could not be refreshed because your refresh token "
      "was revoked. Please log out and sign in again.\n"
    + "ERROR: Your access token could not be refreshed because your refresh token "
      "was revoked. Please log out and sign in again.\n")

CAPTURED_AUTH_FAILURES = (NOT_LOGGED_IN, REFRESH_BLOCKED, REFRESH_REVOKED)
RECORDED_AUTH_FAILURE = NOT_LOGGED_IN  # the end-to-end tests' stderr

# Background tracing lines say 401 while the call dies of something else: the
# verdict line, not the log, decides.
BACKGROUND_401_OTHER_VERDICT = (
    _HEADER
    + "2026-11-30T22:02:01.550251Z ERROR codex_models_manager::manager: failed to "
      "refresh available models: unexpected status 401 Unauthorized: x\n"
    + "2026-11-30T22:02:01.664875Z ERROR rmcp::transport::worker: worker quit with "
      "fatal: UnexpectedServerResponse(\"HTTP 401: x\")\n"
    + "ERROR: Reconnecting... 3/5\n"
    + "ERROR: stream disconnected before completion\n")
UNRELATED_FAILURE = "error: unknown option '--frobnicate'"

SID = "s1"
MSG = [{"role": "user", "content": "hello"}]
CHECKPOINT = {"session_id": "S", "summary": "ok"}


# ---- the stand-in codex ------------------------------------------------------

STAND_IN = r"""#!/bin/sh
# Records what the child saw, then behaves as the test asked.
out="$STAND_IN_DIR"
echo "$@" >> "$out/calls"
if [ "$1" = "exec" ] && [ "$2" = "--help" ]; then
  echo "      --ephemeral"
  exit 0
fi
printf '%s' "$CODEX_HOME" > "$out/codex_home"
printf '%s' "$HOME" > "$out/home"
printf '%s' "$CODEX_REFRESH_TOKEN_URL_OVERRIDE" > "$out/refresh_override"
printf '%s' "$DAIMON_DISABLE" > "$out/disable"
cat > "$out/stdin"
pwd > "$out/cwd"
if [ -f "$out/stderr" ]; then cat "$out/stderr" >&2; fi
if [ -f "$out/exit" ]; then exit "$(cat "$out/exit")"; fi
cat "$out/stdout"
"""


def _script(path, body):
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


@pytest.fixture
def stand_in(tmp_path, monkeypatch):
    """A `codex` first on PATH. Returns the directory it records into; a test
    writes `stdout`, `stderr` or `exit` there to script the child."""
    record = tmp_path / "record"
    record.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _script(bin_dir / "codex", STAND_IN)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("STAND_IN_DIR", str(record))
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "codex-cli")
    for var in ("DAIMON_LLM_COMMAND", "DAIMON_LLM_COMMAND_FALLBACK"):
        monkeypatch.delenv(var, raising=False)
    return record


def _calls(record):
    path = record / "calls"
    return path.read_text().splitlines() if path.exists() else []


# ---- resolution: only by name ------------------------------------------------

@pytest.fixture
def clean(monkeypatch):
    for var in ("DAIMON_LLM_BACKEND", "DAIMON_LLM_COMMAND",
                "DAIMON_LLM_COMMAND_FALLBACK", "DAIMON_LLM_API_KEY",
                "LITELLM_API_KEY", "DAIMON_CAPTURE_HOST"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(llm.shutil, "which", lambda b: f"/usr/bin/{b}")
    return monkeypatch


def test_codex_cli_resolves_when_named_and_codex_is_on_path(clean):
    clean.setenv("DAIMON_LLM_BACKEND", "codex-cli")
    cmd = llm._resolve_command()
    assert cmd is not None
    assert shlex.split(cmd[0])[:2] == ["codex", "exec"]
    assert (cmd[1], cmd[2]) == ("text", "stdin")
    assert llm._label_of(cmd) == "codex-cli"
    assert llm.resolve_backend() == {"backend": "codex-cli", "source": "explicit"}


def test_codex_cli_does_not_resolve_without_codex_on_path(clean):
    clean.setenv("DAIMON_LLM_BACKEND", "codex-cli")
    clean.setattr(llm.shutil, "which", lambda b: None)
    assert llm._resolve_command() is None


def test_auto_never_resolves_codex_even_with_codex_on_path(clean):
    assert llm._resolve_command() is None
    assert llm.resolve_backend()["backend"] == "litellm"


def test_capture_host_codex_does_not_imply_the_backend(clean):
    clean.setenv("DAIMON_CAPTURE_HOST", "codex")
    assert llm._resolve_command() is None


def test_naming_one_preset_never_resolves_the_other(clean):
    clean.setenv("DAIMON_LLM_BACKEND", "claude-cli")
    cmd = llm._resolve_command()
    assert shlex.split(cmd[0])[0] == "claude" and llm._label_of(cmd) == "claude-cli"
    clean.setenv("DAIMON_LLM_BACKEND", "codex-cli")
    assert shlex.split(llm._resolve_command()[0])[0] == "codex"


# ---- the command line: where --ephemeral goes ---------------------------------

PRESET_ARGV = ["codex", "exec", "--ephemeral", "--ignore-user-config",
               "--ignore-rules", "--skip-git-repo-check", "-s", "read-only",
               "-c", "project_doc_max_bytes=0", "-"]


def test_the_preset_command_line_carries_ephemeral_right_after_exec(clean):
    clean.setenv("DAIMON_LLM_BACKEND", "codex-cli")
    assert shlex.split(llm.effective_command(llm._resolve_command()[0])) == PRESET_ARGV


def test_the_preset_pins_no_model(clean):
    for flag in ("-m", "--model"):
        assert flag not in llm.CODEX_CLI.command.split()


@pytest.mark.parametrize("help_text", ["Usage: codex exec\n", None])
def test_ephemeral_is_omitted_unless_the_help_lists_it(clean, help_text):
    def probe(exe):
        if help_text is None:
            raise FileNotFoundError("no codex")
        return help_text
    clean.setattr(llm, "_codex_help_text", probe)
    assert llm._preset_argv(["codex", "exec", "-"]) == ["codex", "exec", "-"]
    state = "unsupported" if help_text else "unverified"
    assert llm._session_flag(llm.CODEX_CLI, "/usr/bin/codex")[0] == state


def test_ephemeral_is_not_duplicated(clean):
    argv = ["codex", "exec", "--ephemeral", "-"]
    assert llm._preset_argv(argv) == argv
    clean.setattr(llm, "_codex_help_text",
                  lambda exe: pytest.fail("a command with the flag needs no probe"))
    assert llm._preset_argv(argv) == argv


def test_an_explicit_codex_command_gets_the_flag_after_exec(clean):
    assert llm._preset_argv(["codex", "-c", "x=1", "exec", "-"]) == [
        "codex", "-c", "x=1", "exec", "--ephemeral", "-"]
    assert llm._preset_argv(["/opt/bin/codex", "exec", "--", "p"]) == [
        "/opt/bin/codex", "exec", "--ephemeral", "--", "p"]


def test_an_empty_command_names_no_preset():
    assert llm._preset_of([]) is None
    assert llm._preset_argv([]) == []


def test_codex_without_the_exec_subcommand_is_returned_as_written(clean):
    argv = ["codex", "login", "status"]
    assert llm._preset_argv(argv) == argv


def test_a_program_that_is_not_codex_is_returned_as_written_and_never_probed(clean):
    clean.setattr(llm, "_codex_help_text",
                  lambda exe: pytest.fail("must not probe a non-codex program"))
    argv = ["kimi", "exec", "-p"]
    assert llm._preset_argv(argv) == argv


def test_the_codex_help_probe_runs_the_exec_help(clean):
    seen = []
    clean.undo()  # drop the conftest stub of the seam under test
    clean.setattr(llm, "_run_command",
                  lambda argv, *a: seen.append(argv) or (0, "--ephemeral", ""))
    assert llm._codex_help_text("/x/codex") == "--ephemeral"
    assert seen == [["/x/codex", "exec", "--help"]]
    clean.setattr(llm, "_run_command", lambda *a: (2, "", "bad"))
    with pytest.raises(RuntimeError):
        llm._codex_help_text("/x/codex")


def test_the_codex_probe_is_cached_per_executable(clean):
    calls = []
    clean.setattr(llm, "_codex_help_text",
                  lambda exe: calls.append(exe) or "--ephemeral")
    for _ in range(4):
        llm._preset_argv(["codex", "exec", "-"])
    assert len(calls) == 1


# ---- running it: env passthrough, stdin, output -------------------------------

def test_the_child_receives_the_host_env_unchanged_and_the_prompt_on_stdin(
        stand_in, monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", "/hosts/life-7/codex")
    monkeypatch.setenv("HOME", "/hosts/life-7")
    monkeypatch.setenv("CODEX_REFRESH_TOKEN_URL_OVERRIDE", "http://127.0.0.1:0/oauth/token")
    (stand_in / "stdout").write_text("done")
    assert llm._chat_command(MSG, None) == "done"
    assert (stand_in / "codex_home").read_text() == "/hosts/life-7/codex"
    assert (stand_in / "home").read_text() == "/hosts/life-7"
    assert (stand_in / "refresh_override").read_text() == "http://127.0.0.1:0/oauth/token"
    assert (stand_in / "disable").read_text() == "1"
    assert (stand_in / "stdin").read_text() == llm._flatten_messages(MSG)
    call = [c for c in _calls(stand_in) if "--help" not in c]
    assert shlex.split(call[0]) == PRESET_ARGV[1:]
    # the throwaway working directory the command backend always uses
    assert "daimon-cli-" in (stand_in / "cwd").read_text()


def test_daimon_adds_nothing_that_writes_credentials(stand_in, monkeypatch):
    for var in ("CODEX_HOME", "CODEX_REFRESH_TOKEN_URL_OVERRIDE"):
        monkeypatch.delenv(var, raising=False)
    (stand_in / "stdout").write_text("done")
    llm._chat_command(MSG, None)
    assert (stand_in / "codex_home").read_text() == ""
    assert (stand_in / "refresh_override").read_text() == ""


@pytest.mark.parametrize("body", [
    json.dumps(CHECKPOINT),
    "Here is the checkpoint:\n" + json.dumps(CHECKPOINT) + "\nDone.",
    "```json\n" + json.dumps(CHECKPOINT) + "\n```",
])
def test_the_final_message_on_stdout_yields_a_checkpoint(stand_in, body):
    (stand_in / "stdout").write_text(body)
    assert llm.extract_json(llm.chat(MSG)) == CHECKPOINT


# ---- the credential-rejected cause --------------------------------------------

@pytest.mark.parametrize("captured", CAPTURED_AUTH_FAILURES,
                         ids=["not_logged_in", "refresh_blocked", "refresh_revoked"])
def test_each_captured_rejection_classifies_auth(captured):
    assert llm.classify_failure(["codex", "exec"], captured) == "auth"


def test_a_401_in_background_log_lines_is_not_the_verdict():
    assert llm.classify_failure(
        ["codex", "exec"], BACKGROUND_401_OTHER_VERDICT) is None


def test_reconnect_noise_alone_is_not_a_verdict():
    assert llm.classify_failure(
        ["codex", "exec"], "ERROR: Reconnecting... 401/5\n") is None


def test_the_classifier_reads_the_recorded_message_by_program():
    assert llm.classify_failure(["codex", "exec"], RECORDED_AUTH_FAILURE) == "auth"
    assert llm.classify_failure(["codex", "exec"], UNRELATED_FAILURE) is None
    assert llm.classify_failure(["codex", "exec"], "") is None
    assert llm.classify_failure(["kimi", "-p"], RECORDED_AUTH_FAILURE) is None
    # claude has no patterns yet: its failures stay ordinary
    assert llm.classify_failure(["claude", "-p"], RECORDED_AUTH_FAILURE) is None


def test_a_rejected_credential_raises_the_auth_error_and_is_logged(stand_in):
    (stand_in / "stderr").write_text(RECORDED_AUTH_FAILURE)
    (stand_in / "exit").write_text("1")
    with pytest.raises(llm.ChatAuthError) as exc:
        llm._chat_command(MSG, None)
    assert isinstance(exc.value, llm.ChatError)
    assert "backend-stderr.log" in str(exc.value)


def test_an_unrelated_failure_stays_an_ordinary_chat_error(stand_in):
    (stand_in / "stderr").write_text(UNRELATED_FAILURE)
    (stand_in / "exit").write_text("1")
    with pytest.raises(llm.ChatError) as exc:
        llm._chat_command(MSG, None)
    assert not isinstance(exc.value, llm.ChatAuthError)


def _rescue_stand_in(tmp_path, monkeypatch):
    """A configured rescue command that records every run."""
    ran = tmp_path / "rescue-ran"
    rescue = tmp_path / "bin" / "rescue"
    _script(rescue, f"#!/bin/sh\necho ran >> {ran}\ncat >/dev/null\necho '{json.dumps(CHECKPOINT)}'\n")
    monkeypatch.setenv("DAIMON_LLM_COMMAND_FALLBACK", str(rescue))
    monkeypatch.setenv("DAIMON_LLM_FALLBACK", "1")
    return ran


def test_a_rejected_credential_is_never_handed_to_a_rescue(
        stand_in, monkeypatch, tmp_path):
    ran = _rescue_stand_in(tmp_path, monkeypatch)
    (stand_in / "stderr").write_text(RECORDED_AUTH_FAILURE)
    (stand_in / "exit").write_text("1")
    with pytest.raises(llm.ChatAuthError):
        llm.chat(MSG)
    assert not ran.exists()


def test_an_unrelated_failure_still_reaches_the_rescue(
        stand_in, monkeypatch, tmp_path):
    ran = _rescue_stand_in(tmp_path, monkeypatch)
    (stand_in / "stderr").write_text(UNRELATED_FAILURE)
    (stand_in / "exit").write_text("1")
    assert llm.extract_json(llm.chat(MSG)) == CHECKPOINT
    assert ran.exists()


# ---- end to end: the result line, the ledger, the host's row ------------------

@pytest.fixture
def run(tmp_path, monkeypatch, stand_in):
    """`daimon serialize` over a transcript, on the stand-in codex."""
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.delenv("DAIMON_CAPTURE_HOST", raising=False)
    d = tmp_path / "codex" / SID
    d.mkdir(parents=True)
    wire = d / "wire.jsonl"
    rows = [{"role": "user" if i % 2 == 0 else "assistant",
             "content": f"line {i}"} for i in range(8)]
    wire.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    proj = tmp_path / "proj"
    proj.mkdir()
    project = cli._resolve_project(str(proj))
    log_dir = tmp_path / ".daimon" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 120))
    with open(log_dir / "serialize.log", "a", encoding="utf-8") as f:
        f.write(f"{stamp} codex-stop: spawned serialize for {SID} "
                f"(reason: x, project: {project}) (transcript: {wire})\n")

    def go():
        rc = cli.main(["serialize", str(wire), "--project", project,
                       "--session", SID])
        text = (log_dir / "serialize.log").read_text(encoding="utf-8")
        return rc, text.strip().splitlines()[-1], text
    return go


def _row(text):
    got = serialize_liveness.serialize_rows_core(text, time.time(), sessions=[SID])
    return got.rows[0]


def test_a_rejected_credential_is_a_distinct_cause_end_to_end(
        run, stand_in, monkeypatch, tmp_path):
    ran = _rescue_stand_in(tmp_path, monkeypatch)
    (stand_in / "stderr").write_text(RECORDED_AUTH_FAILURE)
    (stand_in / "exit").write_text("1")
    rc, last, text = run()
    assert rc == 1
    assert re.match(r"^error: \[cause=auth\] LLM call failed on .* \(session: s1\) "
                    r"\(transcript: .+\) after \d+s$", last)
    row = _row(text)
    assert (row.state, row.cause) == ("failed", "auth")
    # one call: no parse retry, and no rescue on another credential
    assert len([c for c in _calls(stand_in) if "--help" not in c]) == 1
    assert not ran.exists()


def test_an_unrelated_failure_carries_no_cause(run, stand_in):
    (stand_in / "stderr").write_text(UNRELATED_FAILURE)
    (stand_in / "exit").write_text("1")
    rc, last, text = run()
    assert rc == 1
    assert "[cause=" not in last
    row = _row(text)
    assert row.state == "failed" and row.cause is None


def test_a_row_that_did_not_fail_has_no_cause():
    row = serialize_liveness.SerializeRow("s", None, "succeeded", "result",
                                          None, None, False)
    assert row.cause is None


def test_a_new_attempt_clears_the_previous_attempts_cause(run, stand_in):
    (stand_in / "stderr").write_text(RECORDED_AUTH_FAILURE)
    (stand_in / "exit").write_text("1")
    _, _, text = run()
    assert _row(text).cause == "auth"
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    retry = f"{stamp} session-end: retry serialize for {SID} (reason: heal-retry)\n"
    assert _row(text + retry).cause is None


def test_the_in_process_capture_writes_the_same_token(tmp_path, monkeypatch):
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log_dir))
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}\n")
    hooks._ledger_failure("s9", serializer.LLMAuthError("LLM call failed"), 3,
                          str(transcript))
    text = (log_dir / "serialize.log").read_text()
    assert "error: [cause=auth] LLM call failed (session: s9)" in text
    assert ledger._session_ledger(text, time.time())["s9"]["cause"] == "auth"
    hooks._ledger_failure("s8", RuntimeError("boom"), 3, str(transcript))
    text = (log_dir / "serialize.log").read_text()
    assert ledger._session_ledger(text, time.time())["s8"]["cause"] is None


def test_status_shows_the_cause_in_the_failure_text():
    line = "error: [cause=auth] LLM call failed on x (transcript: /t) after 3s"
    assert render.status._failure_cause(line).startswith("[cause=auth] LLM call failed")


# ---- one table: every site agrees --------------------------------------------

@pytest.mark.parametrize("name", [*llm.backend_names(), "frobnicate"])
def test_every_site_that_asks_agrees_for_every_preset_name(
        name, monkeypatch):
    for var in ("DAIMON_LLM_COMMAND", "DAIMON_LLM_COMMAND_FALLBACK",
                "DAIMON_LLM_API_KEY", "LITELLM_API_KEY", "DAIMON_LLM_MODEL",
                "LITELLM_MODEL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(llm.shutil, "which", lambda b: f"/usr/bin/{b}")
    monkeypatch.setenv("DAIMON_LLM_BACKEND", name)
    expected = name == "command" or name in {p.name for p in llm.PRESETS}

    assert llm.is_command_backend(name) is expected
    assert llm.resolve_backend()["backend"] == name
    # rescue posture: a command primary never reads as a litellm-family state
    assert (llm.rescue_posture() in ("none", "covered", "disabled")) is expected
    # configure: the doctor's ready flag
    if name != "command":
        assert configure.status()["ready"] is expected
    # the serialize pre-flight asks for no key from a command backend
    path = __import__("pathlib").Path("/t.jsonl")
    if name != "command":  # a bare `command` has no command to run (#1502)
        assert (cli_serialize._preflight_error(path) is None) is expected
    # the prompt-size limits list the primary exactly when it is a command
    primary = [x for x in llm.input_limits() if x["role"] == "primary"]
    assert bool(primary) is (expected and name != "command")
    # the renderer words a ready command backend as a command backend
    if expected and name != "command":
        line = render._explain(configure.status())
        assert line.startswith(f"backend: {name} (")
    # configure --backend accepts exactly the tables' names
    assert (name in llm.backend_names()) is (expected or llm.is_http_backend(name))


def test_configure_backend_choices_are_the_tables_names():
    import argparse
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers()
    configure_cmd.register(sub, None)
    action = next(a for a in sub.choices["configure"]._actions
                  if "--backend" in a.option_strings)
    assert tuple(action.choices) == llm.backend_names()
    assert "codex-cli" in action.choices


# ---- the doctor ---------------------------------------------------------------

def test_the_doctor_reports_the_codex_preset_and_its_no_save_flag(clean):
    clean.setenv("DAIMON_LLM_BACKEND", "codex-cli")
    st = configure.status()
    assert st["ready"] and st["command_source"] == "codex-cli"
    assert st["command_path"] == "/usr/bin/codex"
    assert "--ephemeral" in st["command"]
    assert st["session_persistence"] == ("supported", "")
    assert st["session_persistence_by"]["program"] == "codex"
    assert render._explain(st) == (
        "backend: codex-cli (codex CLI from PATH: /usr/bin/codex, zero-config)")


def test_the_doctor_warns_when_this_codex_would_save_each_call(clean):
    clean.setenv("DAIMON_LLM_BACKEND", "codex-cli")
    clean.setattr(llm, "_codex_help_text", lambda exe: "Usage: codex exec\n")
    warnings = render._configure_warnings(configure.status())
    assert any("codex has no --ephemeral" in w and "Codex session" in w
               for w in warnings)


def test_the_doctor_warns_when_codex_runs_behind_a_wrapper(clean):
    clean.setenv("DAIMON_LLM_COMMAND", "env FOO=1 codex exec -")
    warnings = render._configure_warnings(configure.status())
    assert any("runs codex through another program" in w and "--ephemeral" in w
               for w in warnings)
    assert llm.claude_flag_unapplied("env FOO=1 codex exec -") is False
