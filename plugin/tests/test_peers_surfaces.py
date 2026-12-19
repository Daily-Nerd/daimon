"""D1 slice 4: every surface shows what was taken or held, by construction.

The verb that can `ack` ships only together with the surfaces that show what
it took (I-ACK, visibility). The briefing line, `daimon status`, the MCP tool
and the host API carry counts and notes and never a word a sender wrote (R7).
The briefing hosts are held to byte-identical output the way the request
furniture is (`test_request_furniture_hosts`).
"""
import json

import pytest

from daimon_briefing import (api, briefing, cli, marks, peer_reports, store,
                             transport_ledger)
from daimon_briefing.mcp import tools as mcp_tools
from tests import _furniture_seed as seed
from tests.test_peer_messages import OPENED, canon
from tests.test_request_furniture_hosts import (HOSTS, IDS, _cli, _env, _serve,
                                                _state)

LINE = ("Messages from other people: {taken} taken, {held} held at the relay "
        "(reported through daimon transport, not proven). A human can read "
        "them: daimon request peer list. Answering through daimon is not "
        "available yet.")
SECRET_WORDS = (OPENED["ask"], OPENED["why"], "member-ana", "member-luis")


def _ingest(body=None, **over):
    fields = dict(envelope_id="env-1", org="org-marker", sender_kid="K" * 43,
                  sender_person="member-ana", recipient_kid="R" * 43,
                  recipient_person="member-luis",
                  content_type="daimon.request/1",
                  body=canon(OPENED) if body is None else body)
    fields.update(over)
    return transport_ledger.ingest(**fields)


def _taken_and_held(tmp_checkpoint_dir):
    ids = _state("briefing", tmp_checkpoint_dir)
    assert _ingest().status == "ack"
    assert _ingest(b"{}", envelope_id="env-held").status == "refused"
    return ids


# ---- the briefing: one line on every host ---------------------------------

@pytest.mark.parametrize("host", HOSTS, ids=IDS)
def test_every_host_prints_the_peers_line(
        tmp_checkpoint_dir, monkeypatch, capsys, host):
    _taken_and_held(tmp_checkpoint_dir)
    text = host(monkeypatch, capsys)
    assert LINE.format(taken=1, held=1) in text.splitlines()


def test_the_peers_line_is_byte_identical_across_the_hosts(
        tmp_checkpoint_dir, monkeypatch, capsys):
    _taken_and_held(tmp_checkpoint_dir)
    found = [[ln for ln in h(monkeypatch, capsys).splitlines()
              if ln.startswith("Messages from other people")]
             for h in HOSTS]
    assert found[0] and found[0] == found[1] == found[2] == found[3]


@pytest.mark.parametrize("host", HOSTS, ids=IDS)
def test_nothing_taken_or_held_prints_no_line(
        tmp_checkpoint_dir, monkeypatch, capsys, host):
    _state("briefing", tmp_checkpoint_dir)
    assert "Messages from other people" not in host(monkeypatch, capsys)


@pytest.mark.parametrize("host", HOSTS, ids=IDS)
def test_no_host_carries_a_word_a_sender_wrote(
        tmp_checkpoint_dir, monkeypatch, capsys, host):
    _taken_and_held(tmp_checkpoint_dir)
    text = host(monkeypatch, capsys)
    for word in SECRET_WORDS:
        assert word not in text


@pytest.mark.parametrize("state", ["briefing", "no-checkpoint", "empty"])
def test_the_hosts_parse_to_the_same_peers_counts(
        tmp_checkpoint_dir, monkeypatch, capsys, state):
    _state(state, tmp_checkpoint_dir)
    assert _ingest().status == "ack"
    assert _ingest(b"{}", envelope_id="env-held").status == "refused"
    parsed = [api.parse_briefing(h(monkeypatch, capsys)) for h in HOSTS]
    assert {p.peers for p in parsed} == {api.PeerCount(taken=1, held=1)}


def test_a_briefing_without_the_line_parses_to_no_peers(
        tmp_checkpoint_dir, monkeypatch, capsys):
    _state("briefing", tmp_checkpoint_dir)
    assert api.parse_briefing(_cli(monkeypatch, capsys)).peers is None


def test_the_line_is_not_taken_for_the_header_and_not_an_item():
    text = "\n".join([LINE.format(taken=2, held=0), marks.GREETING,
                      "- an item"])
    got = api.parse_briefing(text)
    assert got.header == marks.GREETING
    assert got.items == ("- an item",)
    assert got.peers == api.PeerCount(taken=2, held=0)


def test_a_repeat_of_the_line_is_swallowed_not_a_second_reading():
    text = "\n".join([LINE.format(taken=1, held=0), marks.GREETING,
                      LINE.format(taken=99, held=99)])
    assert api.parse_briefing(text).peers == api.PeerCount(1, 0)


def test_a_slug_read_shows_no_peers_line(
        tmp_checkpoint_dir, monkeypatch, capsys):
    _taken_and_held(tmp_checkpoint_dir)
    slug = store.project_slug(seed.PROJECT)
    monkeypatch.setenv("DAIMON_MODEL_CROSS_PROJECT", "1")
    assert "Messages from other people" not in _serve(
        monkeypatch, {"slug": slug})
    _env(monkeypatch)
    assert cli.main(["brief", "--slug", slug]) == 0
    assert "Messages from other people" not in capsys.readouterr().out


def test_a_degraded_peers_ledger_shows_its_note_on_every_host(
        tmp_checkpoint_dir, monkeypatch, capsys):
    _taken_and_held(tmp_checkpoint_dir)
    with transport_ledger.ledger_path().open("ab") as handle:
        handle.write(b'{"event":"received","torn')
    for host in HOSTS:
        text = host(monkeypatch, capsys)
        assert ("peers-inbound is degraded (torn); "
                "run: daimon ledger repair peers-inbound") in text
        assert LINE.format(taken=1, held=1) in text


def test_the_peers_line_is_not_in_live_inject():
    """The inject paths print what the model should know mid-session; the
    peers fold belongs to no such path (R7)."""
    import ast
    from pathlib import Path
    pkg = Path(store.__file__).parent.parent
    for name in ("inject.py", "action_recall.py"):
        for path in pkg.rglob(name):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} \
                | {n.attr for n in ast.walk(tree)
                   if isinstance(n, ast.Attribute)}
            assert "peer_reports" not in used and "transport_ledger" not in used


def test_the_section_caps_say_every_host_shows_the_peers_line():
    assert briefing.SECTION_CAPS["peers"] == {
        "cli": "supported", "mcp": "supported", "api": "supported",
        "hermes": "supported"}


# ---- daimon status --------------------------------------------------------

def test_status_carries_counts_and_a_note_and_no_prose(
        tmp_checkpoint_dir, monkeypatch):
    _taken_and_held(tmp_checkpoint_dir)
    _env(monkeypatch)
    payload, _rc = cli.status_payload(seed.PROJECT)
    assert payload["peers"] == {"taken": 1, "held": 1, "note": None}
    for word in SECRET_WORDS:
        assert word not in json.dumps(payload)


def test_status_says_the_peers_ledger_note_when_it_is_not_clean(
        tmp_checkpoint_dir, monkeypatch):
    _taken_and_held(tmp_checkpoint_dir)
    transport_ledger.ledger_path().write_bytes(b"not json\n")
    _env(monkeypatch)
    payload, _rc = cli.status_payload(seed.PROJECT)
    assert "peers-inbound is unreadable (garbage)" in payload["peers"]["note"]
    assert payload["peers"]["taken"] == 0


def test_the_status_text_prints_the_peers_line(
        tmp_checkpoint_dir, monkeypatch, capsys):
    _taken_and_held(tmp_checkpoint_dir)
    _env(monkeypatch)
    cli.main(["status"])
    assert LINE.format(taken=1, held=1) in capsys.readouterr().out


def test_the_mcp_status_tool_carries_the_same_counts(
        tmp_checkpoint_dir, monkeypatch):
    _taken_and_held(tmp_checkpoint_dir)
    _env(monkeypatch)
    out = json.loads(mcp_tools.HANDLERS["daimon_status"](
        {"project": seed.PROJECT}).text)
    assert out["peers"] == {"taken": 1, "held": 1, "note": None}


# ---- the MCP inbox and the host API: counts and notes only ----------------

def test_the_mcp_inbox_says_the_peers_counts_as_a_note_block(
        tmp_checkpoint_dir, monkeypatch):
    _taken_and_held(tmp_checkpoint_dir)
    _env(monkeypatch)
    result = mcp_tools.HANDLERS["requests_inbox"]({"project": seed.PROJECT})
    assert isinstance(json.loads(result.text), list)
    assert LINE.format(taken=1, held=1) in result.notes
    for word in SECRET_WORDS:
        assert word not in result.text
        assert not any(word in block for block in result.notes)


def test_the_mcp_inbox_has_no_peers_block_when_there_is_nothing(
        tmp_checkpoint_dir, monkeypatch):
    _state("briefing", tmp_checkpoint_dir)
    _env(monkeypatch)
    result = mcp_tools.HANDLERS["requests_inbox"]({"project": seed.PROJECT})
    assert not any("Messages from other people" in b for b in result.notes)


def test_the_host_api_reads_the_peers_counts_and_note(tmp_checkpoint_dir):
    _taken_and_held(tmp_checkpoint_dir)
    got = api.peer_counts()
    assert got == {"taken": 1, "held": 1, "note": None}
    assert "peer_counts" in api.__all__ and "PeerCount" in api.__all__
    transport_ledger.ledger_path().write_bytes(b"x\n")
    assert api.peer_counts()["note"].startswith("⚠ peers-inbound is unreadable")


def test_the_host_api_carries_no_remote_prose(tmp_checkpoint_dir):
    _taken_and_held(tmp_checkpoint_dir)
    assert not any(word in json.dumps(api.peer_counts())
                   for word in SECRET_WORDS)


# ---- the brief line module ------------------------------------------------

def test_brief_lines_carry_the_line_then_the_note(tmp_checkpoint_dir):
    _taken_and_held(tmp_checkpoint_dir)
    assert peer_reports.brief_lines() == (LINE.format(taken=1, held=1),)
    with transport_ledger.ledger_path().open("ab") as handle:
        handle.write(b'{"torn')
    lines = peer_reports.brief_lines()
    assert lines[0] == LINE.format(taken=1, held=1)
    assert "degraded" in lines[1] and len(lines) == 2


def test_a_fold_that_raises_is_a_note_not_a_blank_briefing(
        tmp_checkpoint_dir, monkeypatch):
    _state("briefing", tmp_checkpoint_dir)

    def boom(_rows):
        raise RuntimeError("secret detail")
    monkeypatch.setattr(peer_reports, "fold", boom)
    lines = peer_reports.brief_lines()
    assert lines == ("⚠ peers-inbound is unreadable (fold raised "
                     "RuntimeError); run: daimon status",)
    assert "secret detail" not in lines[0]


# ---- agent-facing text: the same on every skill surface ---------------------

def _skill_texts():
    from pathlib import Path

    from daimon_briefing.hosts import skill_content
    repo = Path(__file__).resolve().parents[2]
    return {"full": skill_content.render_full(),
            "plugin": (repo / "skills" / "daimon-briefing" / "SKILL.md")
            .read_text(encoding="utf-8")}


@pytest.mark.parametrize("surface", ["full", "plugin"])
def test_every_skill_surface_teaches_the_peers_line_and_its_limit(surface):
    text = _skill_texts()[surface]
    assert "Messages from other people:" in text
    assert "daimon request peer list" in text
    assert "never proven" in text
    flat = " ".join(text.split())
    assert "Do not look for the text" in flat
    assert "answering through daimon is not available yet" in flat.lower()


def test_the_transport_verb_is_declared_not_agent_facing():
    from daimon_briefing.hosts import skill_content
    assert "transport" in skill_content.NOT_AGENT_FACING


# ---- the status render, plain and rich --------------------------------------

def test_the_status_peers_lines_are_the_line_then_the_note_and_silent_when_clean():
    from daimon_briefing import render
    assert render.status._peers_lines({}) == []
    assert render.status._peers_lines(
        {"peers": {"taken": 0, "held": 0, "note": None}}) == []
    assert render.status._peers_lines({"peers": {
        "taken": 0, "held": 2, "note": "⚠ peers-inbound is degraded"}}) == [
        LINE.format(taken=0, held=2), "⚠ peers-inbound is degraded"]


def test_the_rich_status_prints_the_peers_lines_too(monkeypatch, capsys):
    from daimon_briefing import render
    seen = []

    class Fake:
        def __init__(self, *a, **k):
            pass

        def print(self, *a, **k):
            seen.append(str(a[0]) if a else "")
    monkeypatch.setattr(render, "supports_rich", lambda: True)
    monkeypatch.setattr("rich.console.Console", Fake)
    data = _status_data(monkeypatch)
    data["peers"] = {"taken": 3, "held": 0, "note": None}
    render.render_status(data)
    assert LINE.format(taken=3, held=0) in seen


def _status_data(monkeypatch):
    import tempfile
    from pathlib import Path
    project = tempfile.mkdtemp()
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    payload = cli.status_payload(str(Path(project)))[0]
    world = cli._status_world(project)
    return {k: world[k] for k in (
        "project", "proj", "glob", "same", "last", "outstanding", "identity",
        "health", "crash", "recall_error", "recall_index", "receipts",
        "capture_alarm", "hook_drift", "rescue_gap", "rescue_posture",
        "rescue_window_errors", "forget_hits", "requests", "handoff",
        "checks", "ledgers", "lost", "serialize_log_cut")} | {
        "skipped_recent": world["skipped_recent"], "payload": payload}
