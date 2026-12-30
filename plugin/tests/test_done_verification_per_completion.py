"""Verification belongs to the completion it checked.

An agent `done` lands as "claimed, unverified" until the session-end byte-check
confirms its evidence quote. That confirmation is a fact about ONE `done` row,
so a `done_verified` row names the completion it checked, the fold applies it
only to the current completion, and the byte-check skips only completions that
already have their own. A request that is `done` takes no second `done` (the
first stands, as for the other verdicts); leaving `done` clears the completion
fields so the next completion starts clean.
"""

import json
from pathlib import Path

import pytest

from daimon_briefing import requests, store
from daimon_briefing.serialize import capture
from daimon_briefing.surfaces import Writer

from . import _one_completion_ledger as golden_ledger
from ._fold import fold_rows

pytestmark = pytest.mark.usefixtures("attended")

HUMAN, AGENT = "cli-tty", "cli-agent"
COMPLETION_FIELDS = ("done_evidence", "done_by", "done_verified_at",
                     "done_event_id")


@pytest.fixture
def project(tmp_checkpoint_dir):
    return "/p/sender"


@pytest.fixture(autouse=True)
def _own_project(monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/sender")


def _open(project):
    return requests.open_request(
        to=store.project_slug(project), ask="ship the thing",
        why="it blocks the release", channel=AGENT, project_dir=project)


def _record(q_id, project):
    return requests.get(q_id, project_dir=project)


def _done_ids(q_id, project):
    return [r["event_id"] for r in requests.events(project_dir=project)
            if r.get("event") == "done" and r.get("request_id") == q_id]


def _accepted_then_agent_done(project, evidence="first quote"):
    q_id = _open(project)
    requests.accept(q_id, channel=HUMAN, project_dir=project)
    first = requests.done(q_id, channel=AGENT, evidence=evidence,
                          project_dir=project)
    return q_id, first


def _reopen_and_complete_again(q_id, project, evidence="second quote"):
    requests.needs_info(q_id, channel=HUMAN, note="not what I asked",
                        project_dir=project)
    requests.accept(q_id, channel=HUMAN, project_dir=project)
    return requests.done(q_id, channel=AGENT, evidence=evidence,
                         project_dir=project)


def _ledger_bytes(project):
    path = requests._path(project)
    return path.read_bytes() if path is not None and path.exists() else b""


# ---- the fold: a verification is for one completion -----------------------


def test_a_verification_names_the_completion_it_checked(project):
    q_id, first = _accepted_then_agent_done(project)
    assert requests.verify_done(q_id, role="assistant", done_event_id=first,
                                project_dir=project)
    (row,) = [r for r in requests.events(project_dir=project)
              if r.get("event") == "done_verified"]
    assert row["done_event_id"] == first
    record = _record(q_id, project)
    assert record["done_event_id"] == first
    assert record["done_claimed"] is False
    assert record["done_verified_at"]


def test_the_second_completion_is_unverified_until_its_own_byte_check(project):
    q_id, first = _accepted_then_agent_done(project)
    requests.verify_done(q_id, role="assistant", done_event_id=first,
                         project_dir=project)
    second = _reopen_and_complete_again(q_id, project)

    record = _record(q_id, project)
    assert record["state"] == "done"
    assert record["done_evidence"] == "second quote"
    assert record["done_event_id"] == second
    # The old verification time belongs to the first completion.
    assert record["done_claimed"] is True
    assert record["done_verified_at"] is None

    # A late verification of the FIRST completion must not verify the second.
    requests.verify_done(q_id, role="assistant", done_event_id=first,
                         project_dir=project)
    record = _record(q_id, project)
    assert record["done_claimed"] is True
    assert record["done_verified_at"] is None

    assert requests.verify_done(q_id, role="assistant", done_event_id=second,
                                project_dir=project)
    record = _record(q_id, project)
    assert record["done_claimed"] is False
    assert record["done_verified_at"]
    assert record["row_effects"][
        [r for r in requests.events(project_dir=project)
         if r["event"] == "done_verified"][-1]["event_id"]
    ]["reason"] == "claim_verified"


def test_a_verification_row_without_a_completion_id_still_applies(project):
    """Rows written before the field existed carry no `done_event_id`; the
    absence is data (scar 0042), so they keep the meaning they always had."""
    q_id, _first = _accepted_then_agent_done(project)
    assert requests.verify_done(q_id, role="assistant", project_dir=project)
    record = _record(q_id, project)
    assert record["done_claimed"] is False
    assert record["done_verified_at"]


def test_a_verification_naming_no_current_completion_changes_nothing(project):
    q_id, _first = _accepted_then_agent_done(project)
    requests.verify_done(q_id, role="assistant", done_event_id="f" * 32,
                         project_dir=project)
    record = _record(q_id, project)
    assert record["done_claimed"] is True
    assert record["done_verified_at"] is None


def test_a_pending_claim_is_verified_by_its_own_completion_id(project):
    q_id = _open(project)
    claim = requests.done(q_id, channel=AGENT, evidence="pending quote",
                          project_dir=project)
    requests.verify_done(q_id, role="assistant", done_event_id="e" * 32,
                         project_dir=project)
    assert _record(q_id, project)["done_claimed"] is True
    requests.verify_done(q_id, role="assistant", done_event_id=claim,
                         project_dir=project)
    record = _record(q_id, project)
    assert record["state"] == "open" and record["done_pending"] is True
    assert record["done_claimed"] is False


# ---- a request that is done takes no second done ---------------------------


def test_a_second_done_on_a_done_request_is_refused_and_writes_nothing(project):
    q_id, first = _accepted_then_agent_done(project)
    before = _ledger_bytes(project)
    with pytest.raises(requests.RequestError) as raised:
        requests.done(q_id, channel=AGENT, evidence="a different quote",
                      project_dir=project)
    assert q_id in str(raised.value) and "already done" in str(raised.value)
    assert first in str(raised.value)  # names the completion that stands
    assert _ledger_bytes(project) == before
    record = _record(q_id, project)
    assert record["done_evidence"] == "first quote"
    assert record["done_event_id"] == first


def test_a_late_agent_done_cannot_replace_a_human_completion(project):
    q_id = _open(project)
    human = requests.done(q_id, channel=HUMAN, evidence="I did it",
                          project_dir=project)
    with pytest.raises(requests.RequestError):
        requests.done(q_id, channel=AGENT, evidence="agent says so",
                      project_dir=project)
    record = _record(q_id, project)
    assert record["done_by"] == "human"
    assert record["done_evidence"] == "I did it"
    assert record["done_claimed"] is False
    assert record["done_event_id"] == human


def test_the_fold_ignores_a_second_done_row_whoever_wrote_it(project):
    """The write boundary is the early refusal; `append` is public, and a row
    from an older build or another writer meets the same rule in the fold."""
    q_id, first = _accepted_then_agent_done(project)
    row = requests._stamp("done", q_id, AGENT)
    row["evidence"] = "smuggled in"
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    record = _record(q_id, project)
    assert record["done_evidence"] == "first quote"
    assert record["done_event_id"] == first
    effect = record["row_effects"][row["event_id"]]
    assert effect["effect"] == requests.EFFECT_IGNORED
    assert effect["reason"] == "done_stands"
    assert first in requests.effect_line(q_id, effect)


def test_the_fold_keeps_the_first_done_in_every_row_order(project):
    q_id, _first = _accepted_then_agent_done(project)
    row = requests._stamp("done", q_id, AGENT)
    row["evidence"] = "late"
    requests.append(row, project_dir=project, writer=Writer.HUMAN)
    rows = requests.events(project_dir=project)
    home = frozenset({store.project_slug(project)})
    forward = fold_rows(rows, home_slugs=home)[q_id]
    backward = fold_rows(list(reversed(rows)), home_slugs=home)[q_id]
    assert forward == backward
    assert forward["done_evidence"] == "first quote"


def test_a_second_pending_claim_still_replaces_the_first(project):
    """Only a request that is `done` refuses a second done. Two claims on an
    ask nobody has decided are still latest-wins, as they were."""
    q_id = _open(project)
    requests.done(q_id, channel=AGENT, evidence="one", project_dir=project)
    second = requests.done(q_id, channel=AGENT, evidence="two",
                           project_dir=project)
    record = _record(q_id, project)
    assert record["done_evidence"] == "two"
    assert record["done_event_id"] == second
    assert record["done_pending"] is True


def test_a_second_done_across_buckets_is_refused_the_same_way(
        tmp_checkpoint_dir):
    sender, recipient = "/p/pair-sender", "/p/pair-recipient"
    q_id = requests.open_request(
        to=store.project_slug(recipient), ask="ship it", why="release",
        channel=AGENT, project_dir=sender)
    requests.accept(q_id, channel=HUMAN, project_dir=recipient)
    first = requests.done(q_id, channel=AGENT, evidence="first",
                          project_dir=recipient)
    before = _ledger_bytes(recipient)
    with pytest.raises(requests.RequestError) as raised:
        requests.done(q_id, channel=AGENT, evidence="second",
                      project_dir=recipient)
    assert first in str(raised.value)
    assert _ledger_bytes(recipient) == before
    seen = requests.sent_record(q_id, project_dir=sender)
    assert seen["done_evidence"] == "first" and seen["done_event_id"] == first


# ---- leaving done clears the completion -----------------------------------


@pytest.mark.parametrize("by", [AGENT, HUMAN])
def test_needs_info_on_a_done_request_clears_the_completion(project, by):
    q_id = _open(project)
    requests.accept(q_id, channel=HUMAN, project_dir=project)
    requests.done(q_id, channel=by, evidence="first", project_dir=project)
    requests.verify_done(q_id, role="assistant", project_dir=project)
    requests.needs_info(q_id, channel=HUMAN, note="more", project_dir=project)
    requests.accept(q_id, channel=HUMAN, project_dir=project)
    record = _record(q_id, project)
    assert record["state"] == "accepted"
    assert record["done_evidence"] == ""
    assert record["done_by"] is None
    assert record["done_claimed"] is False
    assert record["done_verified_at"] is None
    assert record["done_event_id"] is None
    assert record["done_pending"] is False


def test_needs_info_on_a_pending_claim_leaves_the_claim_standing(project):
    q_id = _open(project)
    requests.done(q_id, channel=AGENT, evidence="claim", project_dir=project)
    requests.needs_info(q_id, channel=HUMAN, note="more", project_dir=project)
    record = _record(q_id, project)
    assert record["state"] == "needs-info"
    assert record["done_pending"] is True
    assert record["done_evidence"] == "claim"


def test_a_completion_after_the_reopen_is_a_fresh_one(project):
    q_id, first = _accepted_then_agent_done(project)
    requests.verify_done(q_id, role="assistant", done_event_id=first,
                         project_dir=project)
    second = _reopen_and_complete_again(q_id, project, evidence="again")
    record = _record(q_id, project)
    assert (record["done_evidence"], record["done_event_id"]) == (
        "again", second)


# ---- the session-end byte-check -------------------------------------------


def _transcript(*quotes):
    return [{"role": "assistant", "content": " ".join(quotes)}]


def test_the_byte_check_verifies_a_second_completion(project):
    q_id, first = _accepted_then_agent_done(project, evidence="quote alpha")
    assert capture._verify_agent_request_done(
        project, _transcript("quote alpha")) == 1
    second = _reopen_and_complete_again(q_id, project, evidence="quote beta")
    assert _record(q_id, project)["done_claimed"] is True

    assert capture._verify_agent_request_done(
        project, _transcript("quote beta")) == 1
    record = _record(q_id, project)
    assert record["done_event_id"] == second
    assert record["done_claimed"] is False
    assert record["done_verified_at"]
    named = [r["done_event_id"] for r in requests.events(project_dir=project)
             if r.get("event") == "done_verified"]
    assert named == [first, second]


def test_the_byte_check_skips_only_completions_that_have_their_own(project):
    q_id, first = _accepted_then_agent_done(project, evidence="quote alpha")
    assert capture._verify_agent_request_done(
        project, _transcript("quote alpha")) == 1
    assert capture._verify_agent_request_done(
        project, _transcript("quote alpha")) == 0
    rows = [r for r in requests.events(project_dir=project)
            if r.get("event") == "done_verified"]
    assert len(rows) == 1 and rows[0]["done_event_id"] == first


def test_a_verification_written_before_the_field_existed_still_skips(project):
    q_id, _first = _accepted_then_agent_done(project, evidence="quote alpha")
    requests.verify_done(q_id, role="assistant", project_dir=project)
    assert capture._verify_agent_request_done(
        project, _transcript("quote alpha")) == 0


def test_the_byte_check_does_not_verify_a_refused_done_row(project):
    q_id, first = _accepted_then_agent_done(project, evidence="quote alpha")
    row = requests._stamp("done", q_id, AGENT)
    row["evidence"] = "quote smuggled"
    requests.append(row, project_dir=project, writer=Writer.HUMAN)
    assert capture._verify_agent_request_done(
        project, _transcript("quote smuggled")) == 0
    assert not [r for r in requests.events(project_dir=project)
                if r.get("event") == "done_verified"]


# ---- the CLI refusal ------------------------------------------------------


def test_cli_a_second_done_exits_1_names_the_completion_and_writes_nothing(
        project, capsys, monkeypatch):
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    q_id = _open(project)
    assert cli.main(["request", "done", q_id, "--evidence", "first",
                     "--project", project]) == 0
    capsys.readouterr()
    (first,) = _done_ids(q_id, project)
    before = _ledger_bytes(project)
    rc = cli.main(["request", "done", q_id, "--evidence", "second",
                   "--project", project])
    out = capsys.readouterr().out
    assert rc == 1
    assert "request done refused" in out and "already done" in out
    assert first in out
    assert _ledger_bytes(project) == before


# ---- a ledger with at most one completion per request is unchanged --------


def test_a_ledger_with_one_completion_per_request_folds_as_it_always_did(
        use_clock, monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", golden_ledger.PROJECT)
    monkeypatch.setenv("DAIMON_AUTHOR", golden_ledger.AUTHOR)
    use_clock(golden_ledger.Ticker())
    golden_ledger.build()
    expected = json.loads(
        (Path(__file__).parent / "golden"
         / "requests_one_completion_fold.json").read_text(encoding="utf-8"))
    got = json.loads(json.dumps(golden_ledger.folded(), default=str))
    assert got == expected["records"]
