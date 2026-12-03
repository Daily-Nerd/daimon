"""D1 slice 4: `daimon transport ingest`, `daimon request peer list` and
`daimon request peer show`.

`ingest` is the one machine verb: one message per call, the body on stdin,
the answer one JSON line on stdout. The two `peer` verbs are read-only and
print remote prose only to a person at a terminal (R7)."""
import io
import json
import types

import pytest

from daimon_briefing import cli, peer_messages, transport_ledger
from daimon_briefing.cli import _observe
from tests.test_peer_messages import OPENED, canon

ARGS = ["transport", "ingest", "--envelope-id", "env-1", "--org", "org-marker",
        "--sender-kid", "K" * 43, "--sender-person", "member-ana",
        "--recipient-kid", "R" * 43, "--recipient-person", "member-luis",
        "--content-type", "daimon.request/1"]


def _stdin(monkeypatch, body: bytes, *, tty=False):
    fake = types.SimpleNamespace(buffer=io.BytesIO(body), isatty=lambda: tty)
    monkeypatch.setattr("sys.stdin", fake)


def _ingest(monkeypatch, capsys, body=None, extra=(), args=ARGS):
    _stdin(monkeypatch, canon(OPENED) if body is None else body)
    rc = cli.main([*args, *extra])
    return rc, capsys.readouterr()


# ---- transport ingest -------------------------------------------------------

def test_ingest_acks_a_clean_body_with_one_json_line_and_exit_zero(
        monkeypatch, capsys):
    rc, out = _ingest(monkeypatch, capsys)
    assert rc == 0 and out.err == ""
    assert out.out.count("\n") == 1
    assert json.loads(out.out) == {
        "envelope_id": "env-1", "status": "ack", "outcome": "bytes",
        "admission_epoch": peer_messages.ADMISSION_EPOCH}


def test_ingest_answers_a_refusal_as_json_with_its_class_and_exit_one(
        monkeypatch, capsys):
    rc, out = _ingest(monkeypatch, capsys, b"{}")
    assert rc == 1
    got = json.loads(out.out)
    assert (got["status"], got["class"], got["reason"]) == (
        "refused", "hold", "unsupported_body")


def test_ingest_answers_a_malformed_identity_as_a_reject(monkeypatch, capsys):
    args = [a if a != "env-1" else "has space" for a in ARGS]
    rc, out = _ingest(monkeypatch, capsys, args=args)
    assert rc == 1
    got = json.loads(out.out)
    assert (got["class"], got["reason"]) == ("reject", "malformed_input")


def test_ingest_without_a_sender_person_stores_none(monkeypatch, capsys):
    args = [a for i, a in enumerate(ARGS)
            if a != "--sender-person" and ARGS[i - 1] != "--sender-person"]
    rc, out = _ingest(monkeypatch, capsys, args=args)
    assert rc == 0
    assert "sender_person" not in transport_ledger.read().rows[0]


def test_ingest_reads_at_most_the_largest_act_and_calls_the_rest_oversize(
        monkeypatch, capsys):
    big = b"x" * (peer_messages.max_act_bytes() + 5000)
    rc, out = _ingest(monkeypatch, capsys, big)
    got = json.loads(out.out)
    assert rc == 1 and (got["class"], got["reason"]) == ("reject", "oversize")


def test_ingest_requires_every_identity_flag(monkeypatch, capsys):
    for flag in ("--envelope-id", "--org", "--sender-kid", "--recipient-kid",
                 "--recipient-person", "--content-type"):
        args = []
        skip = False
        for a in ARGS:
            if skip:
                skip = False
                continue
            if a == flag:
                skip = True
                continue
            args.append(a)
        _stdin(monkeypatch, canon(OPENED))
        with pytest.raises(SystemExit) as exit_:
            cli.main(args)
        assert exit_.value.code == 2
        capsys.readouterr()


def test_ingest_never_prints_the_body_or_an_exception_message(
        monkeypatch, capsys):
    rc, out = _ingest(monkeypatch, capsys)
    assert OPENED["ask"] not in out.out + out.err


def test_ingest_is_not_a_project_verb_and_needs_no_project(
        monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("DAIMON_PROJECT_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    rc, _out = _ingest(monkeypatch, capsys)
    assert rc == 0


def test_ingest_notes_its_usage(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(cli, "_note_usage", seen.append)
    _ingest(monkeypatch, capsys)
    assert "transport:ingest" in seen


# ---- request peer list / show ------------------------------------------------

def _seed(monkeypatch, capsys):
    _ingest(monkeypatch, capsys)
    _ingest(monkeypatch, capsys, b"{}", args=[
        a if a != "env-1" else "env-held" for a in ARGS])


def _run(monkeypatch, capsys, argv, *, tty):
    monkeypatch.setattr(_observe, "attended", lambda: tty)
    rc = cli.main(argv)
    return rc, capsys.readouterr().out


def test_peer_list_prints_the_ask_free_listing_to_a_human_with_titles(
        monkeypatch, capsys):
    titled = {**OPENED, "title": "Review the proposal"}
    _ingest(monkeypatch, capsys, canon(titled))
    rc, out = _run(monkeypatch, capsys, ["request", "peer", "list"], tty=True)
    assert rc == 0 and "Review the proposal" in out
    assert "titles and bodies are shown to a human only" not in out


def test_peer_list_off_the_terminal_prints_no_remote_prose(
        monkeypatch, capsys):
    titled = {**OPENED, "title": "Review the proposal"}
    _ingest(monkeypatch, capsys, canon(titled))
    rc, out = _run(monkeypatch, capsys, ["request", "peer", "list"],
                   tty=False)
    assert rc == 0
    for prose in ("Review the proposal", OPENED["ask"], OPENED["why"]):
        assert prose not in out
    assert out.splitlines()[-1] == "titles and bodies are shown to a human only"


def test_peer_list_json_is_metadata_only_on_either_channel(
        monkeypatch, capsys):
    _seed(monkeypatch, capsys)
    for tty in (True, False):
        rc, out = _run(monkeypatch, capsys,
                       ["request", "peer", "list", "--json"], tty=tty)
        got = json.loads(out)
        assert rc == 0
        assert got["counts"]["taken"] == 1 and got["counts"]["held"] == 1
        assert OPENED["ask"] not in out and OPENED["why"] not in out
        assert got["groups"][0]["reports"][0]["event"] == "opened"
        assert got["held"][0]["reasons"] == ["unsupported_body"]


def test_peer_list_with_nothing_says_so(monkeypatch, capsys):
    rc, out = _run(monkeypatch, capsys, ["request", "peer", "list"], tty=True)
    assert rc == 0 and "no messages from other people" in out


def test_peer_show_prints_the_full_report_to_a_human(monkeypatch, capsys):
    _seed(monkeypatch, capsys)
    rc, out = _run(monkeypatch, capsys,
                   ["request", "peer", "show", "env-1"], tty=True)
    assert rc == 0 and OPENED["ask"] in out and OPENED["why"] in out


def test_peer_show_off_the_terminal_is_metadata_only(monkeypatch, capsys):
    _seed(monkeypatch, capsys)
    for ref in ("env-1", "env-held",
                "member-ana/" + OPENED["request_id"]):
        rc, out = _run(monkeypatch, capsys,
                       ["request", "peer", "show", ref], tty=False)
        assert rc == 0
        assert OPENED["ask"] not in out and OPENED["why"] not in out
        assert out.splitlines()[-1].startswith("titles and bodies")


def test_peer_show_of_an_unknown_reference_is_an_error(monkeypatch, capsys):
    rc = cli.main(["request", "peer", "show", "nope"])
    captured = capsys.readouterr()
    assert rc == 1 and "no message" in captured.err + captured.out


def test_peer_verbs_note_their_usage(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(cli, "_note_usage", seen.append)
    cli.main(["request", "peer", "list"])
    cli.main(["request", "peer", "show", "x"])
    assert "request:peer-list" in seen and "request:peer-show" in seen


def test_the_peer_verbs_are_read_only(monkeypatch, capsys):
    _seed(monkeypatch, capsys)
    before = transport_ledger.ledger_path().read_bytes()
    _run(monkeypatch, capsys, ["request", "peer", "list"], tty=True)
    _run(monkeypatch, capsys, ["request", "peer", "show", "env-1"], tty=True)
    assert transport_ledger.ledger_path().read_bytes() == before


def test_the_peers_ledger_note_is_said_after_a_list_and_a_show_and_on_stderr_for_json(
        monkeypatch, capsys):
    _seed(monkeypatch, capsys)
    with transport_ledger.ledger_path().open("ab") as handle:
        handle.write(b'{"torn')
    note = "peers-inbound is degraded (torn); run: daimon ledger repair"
    _rc, out = _run(monkeypatch, capsys, ["request", "peer", "list"],
                    tty=True)
    assert note in out
    _rc, out = _run(monkeypatch, capsys,
                    ["request", "peer", "show", "env-1"], tty=True)
    assert note in out
    monkeypatch.setattr(_observe, "attended", lambda: True)
    cli.main(["request", "peer", "list", "--json"])
    captured = capsys.readouterr()
    assert note in captured.err and note not in captured.out
    json.loads(captured.out)


def test_peer_show_of_an_ambiguous_short_reference_names_the_orgs(
        monkeypatch, capsys):
    _ingest(monkeypatch, capsys)
    other = {**OPENED, "org": "org-second", "event_id": "6" * 32}
    args = [a if a != "org-marker" else "org-second" for a in ARGS]
    args = [a if a != "env-1" else "env-2" for a in args]
    _ingest(monkeypatch, capsys, canon(other), args=args)
    short = "member-ana/" + OPENED["request_id"]
    rc = cli.main(["request", "peer", "show", short])
    err = capsys.readouterr().err
    assert rc == 1 and "org-marker" in err and "org-second" in err
    rc = cli.main(["request", "peer", "show", "org-second/" + short])
    assert rc == 0
