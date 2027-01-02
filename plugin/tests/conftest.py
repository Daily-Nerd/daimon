import atexit
import os
import shutil
import tempfile
from pathlib import Path

import pytest

# #1264: the whole run lives under a throwaway HOME. The package derives dozens
# of paths from Path.home() / expanduser("~"); redirecting them one variable at a
# time (see _isolate_daimon_home) only covers the paths someone remembered. Doing
# it here, at conftest import, runs before any daimon_briefing or hook/ module is
# imported, so paths computed at import time and in child processes land under it
# too. A parent process that already redirected (pytest-xdist workers inherit the
# controller's environment) keeps its home instead of stacking another one.
_RUN_HOME_MARK = "DAIMON_TEST_RUN_HOME"


def _redirect_home_for_run() -> None:
    mark = os.environ.get(_RUN_HOME_MARK)
    if mark and mark == os.environ.get("HOME"):
        return
    home = Path(tempfile.mkdtemp(prefix="daimon-test-home-")).resolve()
    atexit.register(shutil.rmtree, home, ignore_errors=True)
    os.environ["HOME"] = str(home)
    os.environ["USERPROFILE"] = str(home)  # Path.home() on Windows
    os.environ[_RUN_HOME_MARK] = str(home)
    # #1495: a developer's own DAIMON_HOME would point every default at their
    # real instance. Tests that need a root set it themselves.
    os.environ.pop("DAIMON_HOME", None)


_redirect_home_for_run()

FIXTURES = Path(__file__).parent / "fixtures"


# #1414: `status` reads the handsal checker at one administrator path, with no
# setting to move it, and a developer machine may have one installed. No test
# may run it or read its organizations. Set once at import, not per test: a
# module-scoped fixture runs `status` before any function fixture, and
# `monkeypatch.undo()` in a test would give the real path back.
from daimon_briefing import machine_status  # noqa: E402 - after HOME moves

machine_status.CHECKER_PATH = os.path.join(
    os.sep, "nonexistent", "daimon-tests", "handsal-check")


@pytest.fixture(autouse=True)
def _isolate_daimon_home(tmp_path, monkeypatch):
    """Total isolation: no test may read or write the developer's real ~/.daimon.

    HOME itself is redirected once for the whole run (module top, #1264); this
    fixture gives each test its own directory per known path on top of that.
    Redirects the env file, checkpoint dir, AND serialize-log dir under tmp, and
    clears host overrides. Isolation is automatic (autouse) — the opt-in fixtures
    below just expose these paths — so a serialize test that forgets a fixture
    still cannot leak its result line into the real ledger (issue #54)."""
    home = tmp_path / ".daimon"
    monkeypatch.delenv("DAIMON_HOME", raising=False)
    monkeypatch.setenv("DAIMON_ENV_FILE", str(home / "no-such-env-file"))
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(home / "checkpoints"))
    monkeypatch.setenv("DAIMON_LOG_DIR", str(home / "logs"))
    # Redirect the #112 recall index too — a recall test must never rebuild or
    # read the developer's real derived index (which scans the real history).
    monkeypatch.setenv("DAIMON_RECALL_DB", str(home / "recall.db"))
    # And the #125 per-session suggestion-cooldown state, same reasoning.
    monkeypatch.setenv("DAIMON_RECALL_SEEN_DIR", str(home / "recall_seen"))
    # #607: the Windsurf adapter's own transcript store — no test may read or
    # write the developer's real ~/.daimon/windsurf, and the purge/reap paths
    # DELETE, so an unredirected default would destroy real host state.
    monkeypatch.setenv("DAIMON_WINDSURF_DIR", str(home / "windsurf"))
    # #943: the check manifest and the materialized 0o500 bodies. The
    # run-wide HOME redirect above is the backstop; this gives each test its own.
    monkeypatch.setenv("DAIMON_CHECKS_DIR", str(home / "checks"))
    monkeypatch.delenv("DAIMON_AUTHOR", raising=False)
    # #896: and the host-declared per-session speaker — a developer who exports
    # it in their own shell must not silently attribute every derived item.
    monkeypatch.delenv("DAIMON_SESSION_SPEAKER", raising=False)
    # #899: a developer's own tenant flags must not narrow or widen the suite.
    monkeypatch.delenv("DAIMON_TENANT_SCOPED", raising=False)
    monkeypatch.delenv("DAIMON_EXTRA_READ_SLUGS", raising=False)
    # #948: and the project-root memo, same reasoning. It is keyed on the raw
    # directory string, and tmp_path differs per test, but a test that git-inits
    # a directory another test already resolved would otherwise read the stale
    # answer — and the order that exposes it is not the order anyone runs.
    from daimon_briefing import config as _config
    _config.resolve_project_root.cache_clear()
    # #1203: and the git user-name memo, same reasoning as #948. It is keyed on
    # the working directory, so a test that monkeypatches the git answer or
    # chdirs into a repo another test already looked up would read it stale.
    _config._git_user_name_in.cache_clear()
    # and the shared parse of request and ruling ledgers, a process-wide table:
    # a read count must not depend on what an earlier test parsed.
    from daimon_briefing import jsonl as _jsonl
    _jsonl._SHARED.clear()
    # hostgit holds no memo of its own, only a configured posture; a test that
    # configures one must not leak it into the next.
    from daimon_briefing import hostgit as _hostgit
    _hostgit._reset()
    monkeypatch.delenv(_hostgit.POSTURE_ENV, raising=False)
    # Clear kill switch / overrides that may leak from the host env.
    monkeypatch.delenv("DAIMON_DISABLE", raising=False)
    monkeypatch.delenv("DAIMON_MIN_MESSAGES", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CONFIG_HOME", raising=False)
    for _http_preset in _config.HTTP_PRESETS:
        for _key_var in _http_preset.key_env_vars:
            monkeypatch.delenv(_key_var, raising=False)
    monkeypatch.setenv("DAIMON_PLAIN", "1")  # tests assert plain output deterministically
    return home


@pytest.fixture(autouse=True)
def _claude_help_probe_stub(monkeypatch):
    """#1261: the claude-cli preset reads `claude --help` once per executable.
    No test may exec a real claude for it: the probe seam answers with a help
    listing that carries the flag, and the per-process cache starts empty."""
    from daimon_briefing.serialize import llm
    llm._claude_flag_cache.clear()
    monkeypatch.setattr(llm, "_claude_help_text",
                        lambda exe: "  --no-session-persistence  Disable\n")
    # #1440: the codex preset reads `codex exec --help` the same way.
    llm._codex_flag_cache.clear()
    monkeypatch.setattr(llm, "_codex_help_text",
                        lambda exe: "      --ephemeral\n          Run without persisting\n")


@pytest.fixture(autouse=True)
def _reset_llm_module_state():
    """#458/#461: llm keeps per-context per-unit-of-work state (the #28
    fallback flag, the #458 served-model collector) — every test gets a fresh
    scope and drops it after. Without that, test_llm's fallback tests leak a
    fallback marker into any later chunk-cache test in the same process and
    `_save_chunk_cache` refuses writes: the file-pair run
    `pytest tests/test_llm.py tests/test_serializer.py` failed 7 tests
    while the full suite happened to dodge the ordering (#461)."""
    from daimon_briefing.serialize import llm
    # #1255: a write outside a scope raises, so a test that calls llm.chat(),
    # _chat_command() or _note_call_usage() directly needs one open. A test
    # that wants none sets llm._CURRENT_CALL_STATE to None itself.
    with llm.call_scope():
        yield


# ---- fake vitni CLI (#204 receipts, #439 worldcheck receipt-validity) -------
#
# CI has NO node and NO vitni CLI, so every test that needs the signer/verifier
# stubs it with this fake executable (a python script echoing canned JSON and
# capturing the stdin it received, so the input contract can be asserted).
# Lifted here from test_receipts.py when #439 gave worldcheck a second consumer
# — the CLI contract is ONE contract, and two divergent copies of the fake
# would let the two call sites drift apart silently.

_FAKE_CLI_SRC = r'''#!/usr/bin/env python3
import sys, json, os
cmd = sys.argv[1] if len(sys.argv) > 1 else ""
raw = sys.stdin.read()
cap = os.environ.get("FAKE_VITNI_CAPTURE")
if cap:
    with open(cap, "a") as f:
        f.write(json.dumps({"cmd": cmd, "stdin": raw}) + "\n")
mode = os.environ.get("FAKE_VITNI_MODE", "ok")
if mode == "garbage":
    sys.stdout.write("not json at all")
    sys.exit(0)
if mode == "rc1":
    sys.stderr.write("boom")
    sys.exit(1)
if mode == "hang":
    import time
    time.sleep(30)
try:
    data = json.loads(raw)
except ValueError:
    print(json.dumps({"error": "invalid_json"})); sys.exit(0)
if cmd == "sign":
    print(json.dumps({"signed_receipt": os.environ.get("FAKE_VITNI_JWS", "aaa.bbb.ccc")}))
elif cmd == "verify":
    verdict = os.environ.get("FAKE_VITNI_VERDICT", "ok")
    if verdict == "ok":
        print(json.dumps({"valid": True, "reason": "ok"}))
    else:
        print(json.dumps({"valid": False, "reason": verdict}))
elif cmd == "keygen":
    kmode = os.environ.get("FAKE_VITNI_KEYGEN_MODE", "ok")
    if kmode == "unknown":          # simulate an old CLI without keygen
        print(json.dumps({"error": "unknown_command"})); sys.exit(0)
    if kmode == "error":            # {"error"} on exit 0 — never rc
        print(json.dumps({"error": "invalid_seed"})); sys.exit(0)
    if kmode == "nojwk":            # malformed output shape
        print(json.dumps({"private_key_b64": data.get("seed_b64", "")})); sys.exit(0)
    seed = data.get("seed_b64")
    if seed == "":                 # present-but-empty != absent -> invalid_seed
        print(json.dumps({"error": "invalid_seed"})); sys.exit(0)
    PROBE = "nWGxne/9WmC6hEr0kuwsxERJxWl7MmkZcDusAxyuf2A="
    PROBE_X = "11qYAYKxCrfVS_7TyWQHOg7hcvPapiMlrwIaaPcHURo"
    if seed == PROBE:
        x = os.environ.get("FAKE_VITNI_PROBE_X", PROBE_X)
    else:
        x = os.environ.get("FAKE_VITNI_KEYGEN_X",
                           "Kg2fakeKEYGENxKg2fakeKEYGENxKg2fakeKEYGENxK")
    print(json.dumps({"jwk": {"alg": "EdDSA", "crv": "Ed25519", "kty": "OKP",
                              "status": "active", "x": x},
                      "private_key_b64": seed}))
else:
    print(json.dumps({"error": "unknown_command"}))
sys.exit(0)
'''


@pytest.fixture
def fake_cli_src():
    """The fake CLI's source, for tests that need to install it themselves
    (e.g. two distinct binaries to prove a per-binary cache)."""
    return _FAKE_CLI_SRC


@pytest.fixture
def fake_cli(tmp_path, monkeypatch):
    """Install a fake vitni CLI on DAIMON_VITNI_CLI + capture file. Returns the
    capture-path so a test can assert what daimon actually sent on stdin (and,
    by its absence, that the CLI was never invoked at all)."""
    script = tmp_path / "fake-vitni"
    script.write_text(_FAKE_CLI_SRC)
    script.chmod(0o755)
    capture = tmp_path / "vitni-capture.jsonl"
    monkeypatch.setenv("DAIMON_VITNI_CLI", str(script))
    monkeypatch.setenv("FAKE_VITNI_CAPTURE", str(capture))
    return capture


@pytest.fixture
def attended(monkeypatch):
    """A person at a terminal: the CLI grants a read that leaves the own
    project to one (`view.cli_read`, #1223). A shell without a terminal, the
    pytest default, is refused unless the host set the grant."""
    import sys
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)


@pytest.fixture
def tmp_checkpoint_dir(tmp_path):
    # The autouse fixture already points DAIMON_CHECKPOINT_DIR here; expose the path.
    return tmp_path / ".daimon" / "checkpoints"


@pytest.fixture
def sample_checkpoint():
    """A valid checkpoint with an external-state open question (the PR-merge gap)."""
    return {
        "session_id": "S-prev",
        "working_context": {
            "active_topic": {"text": "Wiring the on_session_end hook", "trust": "inferred"},
            "open_questions": [
                {
                    "text": "PR #6 state — user said they'd merge it from the GitHub UI",
                    "trust": "verbatim",
                    "quote": "I'll merge it myself later from the GitHub UI",
                    "external_state": True,
                },
                {
                    "text": "Chunk threshold for the serializer",
                    "trust": "verbatim",
                    "quote": "do we chunk below 1200 lines or single-pass?",
                },
            ],
            "recent_decisions": [
                {
                    "text": "Adopt the D-007 prompt for the serializer",
                    "trust": "verbatim",
                    "quote": "we adopt the D-007 prompt for the serializer",
                },
                {"text": "Single-pass for Slice 1, chunking is Slice 2", "trust": "inferred"},
            ],
        },
        "epistemic_snapshot": {
            "strong_beliefs": [
                {"text": "Extractive pinning prevents silent fact loss", "trust": "inferred"}
            ],
            "uncertainties": [],
            "contradictions_flagged": [],
        },
        "worker_queue": [{"task": "Wire on_session_end hook", "status": "pending"}],
    }


class FakeChat:
    """Injectable replacement for llm.chat — records calls, returns a canned response.

    response may be a list: one response per call, in order (for multi-call flows
    like chunked serialization). A list entry that is an Exception is raised.
    """

    def __init__(self, response):
        self._response = response
        self.calls = []

    def __call__(self, messages, **kwargs):
        self.calls.append({"messages": messages, "kwargs": kwargs})
        response = self._response
        if isinstance(response, list):
            if len(self.calls) > len(response):
                raise AssertionError("FakeChat: more calls than scripted responses")
            response = response[len(self.calls) - 1]
        if isinstance(response, Exception):
            raise response
        return response


@pytest.fixture
def fake_chat_factory():
    return FakeChat


def bare(messages):
    """Messages without their `authored_by`: for tests that pin a loader's
    other keys (ids, speakers, tool flags) and leave authorship to
    tests/test_authorship.py."""
    return [{k: v for k, v in m.items() if k != "authored_by"}
            for m in messages]


def fenced_parts(content):
    """(data, text_after_the_end_line) of the one fence in a prompt body: the
    exact lines between the begin and end markers (`daimon_briefing.fence`)."""
    import re
    begin = re.findall(r"^<<<DAIMON-DATA-BEGIN ([0-9a-f]{32}):", content,
                       re.M)
    assert len(begin) == 1, "expected exactly one fenced block"
    end = f"<<<DAIMON-DATA-END {begin[0]}>>>"
    lines = content.split("\n")
    assert lines.count(end) == 1
    first = next(i for i, ln in enumerate(lines)
                 if ln.startswith(f"<<<DAIMON-DATA-BEGIN {begin[0]}"))
    last = lines.index(end)
    return "\n".join(lines[first + 1:last]), "\n".join(lines[last + 1:])


def make_messages(n):
    """n alternating user/assistant messages with quotable content."""
    out = []
    for i in range(n):
        role = "user" if i % 2 == 0 else "assistant"
        out.append({"role": role, "content": f"line {i} from {role}"})
    return out


@pytest.fixture
def use_clock():
    """`use_clock(clock)` makes `clock` the active ledger clock for the rest
    of the test, then restores the previous one."""
    import contextlib

    from daimon_briefing import clock as _clock
    with contextlib.ExitStack() as stack:
        yield lambda active: stack.enter_context(_clock.use(active))


@pytest.fixture
def locked():
    """Make directories unwritable for the test and restore them after: the
    way a test makes a real write fail, never a patched raise. Call it with a
    directory (a file's permission does not stop an atomic replace)."""
    import os
    import stat
    held = []

    def lock(path):
        held.append((path, path.stat().st_mode))
        os.chmod(path, stat.S_IRUSR | stat.S_IXUSR)

    yield lock
    for path, mode in held:
        os.chmod(path, mode)
