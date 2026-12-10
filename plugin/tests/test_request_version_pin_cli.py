"""`--expected-version` on the request verdict verbs maps 1:1 to the keyword
(see test_request_version_pin.py): a stale pin exits 1 and writes nothing."""

import pytest

from daimon_briefing import requests, store

SENDER = "/p/pin-sender"
RECIPIENT = "/p/pin-recipient"
ASK = "check the retry budget"
WHY = "it blocks the release"


@pytest.fixture(autouse=True)
def _own_project(monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", RECIPIENT)


@pytest.fixture
def offered(tmp_checkpoint_dir):
    return requests.open_request(
        to=store.project_slug(RECIPIENT), ask=ASK, why=WHY,
        channel="cli-agent", project_dir=SENDER)


def _seen(q_id):
    return requests.recipient_join(project_dir=RECIPIENT)[q_id][
        "updated_event_id"]


def _moved_by_sender(q_id):
    requests.revise(q_id, channel="cli-agent", ask="a different ask",
                    project_dir=SENDER)


def _ledger_bytes(project):
    path = requests._path(project)
    return path.read_bytes() if path is not None and path.exists() else b""


def _cli(argv, capsys, monkeypatch):
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    rc = cli.main(argv)
    return rc, capsys.readouterr().out


CLI_VERBS = (("accept", "accepted"), ("reject", "rejected"),
             ("needs-info", "needs_info"), ("suppress", "suppressed"))


@pytest.mark.parametrize("verb,event", CLI_VERBS)
def test_cli_a_pin_at_the_current_version_lands(offered, capsys, monkeypatch,
                                                verb, event):
    seen = _seen(offered)
    rc, out = _cli(["request", verb, offered, "--expected-version", seen,
                    "--project", RECIPIENT], capsys, monkeypatch)
    assert rc == 0, out
    (row,) = requests.events(project_dir=RECIPIENT)
    assert row["event"] == event and row["expected_version"] == seen


@pytest.mark.parametrize("verb,event", CLI_VERBS)
def test_cli_a_stale_pin_refuses_and_writes_nothing(offered, capsys,
                                                    monkeypatch, verb, event):
    seen = _seen(offered)
    _moved_by_sender(offered)
    rc, out = _cli(["request", verb, offered, "--expected-version", seen,
                    "--project", RECIPIENT], capsys, monkeypatch)
    assert rc == 1
    assert "moved" in out and "nothing was written" in out.lower()
    assert _ledger_bytes(RECIPIENT) == b""


def test_cli_done_takes_the_pin_too(offered, capsys, monkeypatch):
    seen = _seen(offered)
    _moved_by_sender(offered)
    rc, out = _cli(["request", "done", offered, "--evidence", "shipped",
                    "--expected-version", seen, "--project", RECIPIENT],
                   capsys, monkeypatch)
    assert rc == 1 and "moved" in out
    assert _ledger_bytes(RECIPIENT) == b""
    rc, out = _cli(["request", "done", offered, "--evidence", "shipped",
                    "--expected-version", _seen(offered),
                    "--project", RECIPIENT], capsys, monkeypatch)
    assert rc == 0, out


def test_cli_without_the_flag_writes_an_unpinned_row(offered, capsys,
                                                     monkeypatch):
    rc, _ = _cli(["request", "accept", offered, "--project", RECIPIENT],
                 capsys, monkeypatch)
    assert rc == 0
    (row,) = requests.events(project_dir=RECIPIENT)
    assert "expected_version" not in row
