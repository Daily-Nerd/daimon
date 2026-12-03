"""The handsal pin check fires on the operations that depend on the registry
(admitting a signed act, the checker answers) and on nothing else.

Importing daimon_briefing, rendering a brief and the hook hosts never read the
vendored registry. A bad registry (here: wrong bytes) must therefore not break
them, while a signed act, which needs the act bound, must never be taken in
custody on top of it.
"""
import io
import os
import subprocess
import sys
import types

import pytest

from daimon_briefing import authority, cli, peer_messages, transport_ledger
from tests.test_peer_messages import OPENED, _act, canon

# Patched BEFORE the first import of the package, which is what the check is
# about: the registry is wrong from the first byte read.
BROKEN = ("import pathlib\n"
          "_real = pathlib.Path.read_bytes\n"
          "def _bad(self):\n"
          "    if self.name in ('registry.json', 'reason-classes.json'):\n"
          "        return b'not the pinned bytes'\n"
          "    return _real(self)\n"
          "pathlib.Path.read_bytes = _bad\n")


def _fresh(code: str, tmp_path):
    env = {**os.environ, "DAIMON_CHECKPOINT_DIR": str(tmp_path / "cp"),
           "DAIMON_LOG_DIR": str(tmp_path / "log"), "HOME": str(tmp_path),
           "DAIMON_PROJECT_DIR": str(tmp_path)}
    return subprocess.run([sys.executable, "-I", "-c", code], env=env,
                          capture_output=True, text=True, timeout=120,
                          cwd=str(tmp_path))


def test_importing_the_briefing_and_rendering_a_brief_never_reads_the_registry(
        tmp_path):
    code = BROKEN + (
        "import daimon_briefing.briefing, daimon_briefing.cli as cli\n"
        "import daimon_briefing.mcp_tools, daimon_briefing.api\n"
        "import sys\nsys.exit(cli.main(['brief']))\n")
    done = _fresh(code, tmp_path)
    assert done.returncode == 0, done.stderr[-600:]
    assert "does not match its pin" not in done.stderr


def test_the_pin_check_itself_is_still_loud_in_that_interpreter(tmp_path):
    code = BROKEN + ("from daimon_briefing import peer_messages\n"
                     "peer_messages.max_act_bytes()\n")
    done = _fresh(code, tmp_path)
    assert done.returncode != 0
    assert "does not match its pin" in done.stderr


@pytest.fixture
def broken_registry(monkeypatch):
    authority._load_registry.cache_clear()
    peer_messages.max_act_bytes.cache_clear()
    monkeypatch.setattr(authority, "registry_bytes", lambda: b"wrong bytes")
    yield
    authority._load_registry.cache_clear()
    peer_messages.max_act_bytes.cache_clear()


def _ingest(body, content_type):
    return transport_ledger.ingest(
        envelope_id="env-1", org="org-marker", sender_kid="K" * 43,
        sender_person="member-ana", recipient_kid="R" * 43,
        recipient_person="member-luis", content_type=content_type, body=body)


def test_a_signed_act_is_never_acknowledged_on_a_registry_that_fails_its_pin(
        broken_registry):
    act = _act(b"K" * 43, b'{"a":"x"}')
    with pytest.raises(RuntimeError, match="does not match its pin"):
        _ingest(act, "signed.act")
    assert not transport_ledger.ledger_path().exists() or (
        transport_ledger.ledger_path().read_bytes() == b"")


def test_the_verb_exits_2_with_no_answer_line_for_a_signed_act_then(
        broken_registry, monkeypatch, capsys):
    act = _act(b"K" * 43, b'{"a":"x"}')
    monkeypatch.setattr("sys.stdin", types.SimpleNamespace(
        buffer=io.BytesIO(act), isatty=lambda: False))
    rc = cli.main(["transport", "ingest", "--envelope-id", "e", "--org", "o",
                   "--sender-kid", "K" * 43, "--recipient-kid", "R" * 43,
                   "--recipient-person", "member-luis",
                   "--content-type", "signed.act"])
    out = capsys.readouterr()
    assert rc == 2 and out.out == ""
    assert "RuntimeError" in out.err


def test_a_daimon_message_does_not_need_the_registry(broken_registry):
    assert _ingest(canon(OPENED), "daimon.request/1").status == "ack"
