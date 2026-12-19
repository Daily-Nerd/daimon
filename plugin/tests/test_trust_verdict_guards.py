"""Trust verdicts are decided in the fold and guarded inside the ledger lock.

confirm and dismiss need a candidate quarantine, release needs an active one.
A verdict pinned with `expected_version` counts only at that `history_count`.
"""

import pytest

from daimon_briefing import jsonl, policy, trust
from daimon_briefing.surfaces import Writer

pytestmark = pytest.mark.usefixtures("attended")

VALUE = "the deploy key rotation runbook was fabricated by the agent"
ITEM = "o-1234567890ab"


@pytest.fixture
def project(tmp_checkpoint_dir):
    return "/p/A"


def _propose(project, text=VALUE):
    return trust.propose(text=text, kind="decision", reason="fabricated",
                         evidence=["issue:1109"], channel="cli-agent",
                         item_id=ITEM, project_dir=project)


def _get(project, tid):
    return trust.get(tid, project_dir=project)


def _rows(project):
    return jsonl.read(trust._path(project)).rows


def _raw(project, tid, event, **extra):
    row = trust._stamp(event, tid, "cli-tty")
    row.update(extra)
    assert trust.append(row, project_dir=project, writer=Writer.HUMAN)
    return row["event_id"]


def test_transition_table_matches_the_verbs():
    assert trust.HUMAN_TRANSITIONS == {
        "confirmed": {"candidate"}, "dismissed": {"candidate"},
        "released": {"active"}}


def test_typed_errors_are_trust_errors():
    assert issubclass(trust.TrustClosed, trust.TrustError)
    assert issubclass(trust.TrustMoved, trust.TrustError)


def test_matching_pin_lets_the_verdict_through(project):
    tid = _propose(project)
    seen = _get(project, tid)["history_count"]
    trust.confirm(tid, channel="ui", project_dir=project,
                  expected_version=seen)
    record = _get(project, tid)
    assert record["state"] == "active"
    (eid,) = record["row_effects"]
    assert trust.row_effect(record, eid)["effect"] == "landed"


def test_stale_pin_refuses_and_writes_nothing(project):
    tid = _propose(project)
    seen = _get(project, tid)["history_count"]
    trust.confirm(tid, channel="cli-tty", project_dir=project)
    before = len(_rows(project))
    with pytest.raises(trust.TrustMoved) as err:
        trust.release(tid, channel="ui", project_dir=project,
                      expected_version=seen)
    assert err.value.expected_version == seen
    assert err.value.current_version == seen + 1
    assert err.value.current_state == "active"
    assert len(_rows(project)) == before


@pytest.mark.parametrize("bad", [0, -1, "2", 1.0, True])
def test_malformed_pin_refused(project, bad):
    tid = _propose(project)
    with pytest.raises(trust.TrustError):
        trust.confirm(tid, channel="ui", project_dir=project,
                      expected_version=bad)
    assert _get(project, tid)["state"] == "candidate"


def test_disallowed_transitions_raise_closed_with_todays_messages(project):
    tid = _propose(project)
    with pytest.raises(trust.TrustClosed, match="only an active"):
        trust.release(tid, channel="cli-tty", project_dir=project)
    trust.confirm(tid, channel="cli-tty", project_dir=project)
    with pytest.raises(trust.TrustClosed, match="only a candidate"):
        trust.confirm(tid, channel="cli-tty", project_dir=project)
    with pytest.raises(trust.TrustClosed, match="lifted with release"):
        trust.dismiss(tid, channel="cli-tty", project_dir=project)


@pytest.mark.parametrize("verb", ["confirm", "dismiss"])
def test_race_between_the_early_check_and_the_lock_is_caught(
        project, monkeypatch, verb):
    tid = _propose(project)
    real_admit = policy.admit_row
    fired = []

    def admit_then_race(row, **kw):
        if not fired:
            fired.append(True)
            monkeypatch.setattr(policy, "admit_row", real_admit)
            trust.dismiss(tid, channel="cli-tty", project_dir=project)
        return real_admit(row, **kw)

    monkeypatch.setattr(policy, "admit_row", admit_then_race)
    with pytest.raises(trust.TrustClosed):
        getattr(trust, verb)(tid, channel="ui", project_dir=project)
    assert fired
    assert _get(project, tid)["state"] == "dismissed"


def test_pinned_race_is_moved(project, monkeypatch):
    tid = _propose(project)
    seen = _get(project, tid)["history_count"]
    real_admit = policy.admit_row
    fired = []

    def admit_then_race(row, **kw):
        if not fired:
            fired.append(True)
            monkeypatch.setattr(policy, "admit_row", real_admit)
            trust.confirm(tid, channel="cli-tty", project_dir=project)
        return real_admit(row, **kw)

    monkeypatch.setattr(policy, "admit_row", admit_then_race)
    with pytest.raises(trust.TrustMoved):
        trust.dismiss(tid, channel="ui", project_dir=project,
                      expected_version=seen)
    assert _get(project, tid)["state"] == "active"


def test_fold_ignores_a_verdict_the_table_does_not_allow(project):
    tid = _propose(project)
    trust.confirm(tid, channel="cli-tty", project_dir=project)
    eid = _raw(project, tid, "dismissed")
    record = _get(project, tid)
    assert record["state"] == "active"
    assert trust.row_effect(record, eid) == {
        "effect": "ignored", "reason": "record_closed"}


def test_fold_ignores_a_pinned_row_over_a_moved_record(project):
    tid = _propose(project)
    seen = _get(project, tid)["history_count"]
    trust.confirm(tid, channel="cli-tty", project_dir=project)
    eid = _raw(project, tid, "released", expected_version=seen)
    record = _get(project, tid)
    assert record["state"] == "active"
    assert trust.row_effect(record, eid)["reason"] == "expectation_moved"


def test_agent_channel_row_records_no_effect(project):
    tid = _propose(project)
    row = trust._stamp("confirmed", tid, "cli-agent")
    assert trust.append(row, project_dir=project, writer=Writer.HUMAN)
    record = _get(project, tid)
    assert record["state"] == "candidate"
    assert trust.row_effect(record, row["event_id"]) is None


def test_cli_valid_verdicts_unchanged(project, capsys, monkeypatch):
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    tid = _propose(project)
    assert cli.main(["trust", "confirm", tid, "--project", project]) == 0
    first = capsys.readouterr().out
    assert tid in first
    assert cli.main(["trust", "release", tid, "--project", project]) == 0
    assert tid in capsys.readouterr().out


# --- reopening a dismissed or released record takes a pin (#1613) ------------


def _reopen(project, *, expected_version=None, text=VALUE):
    return trust.propose(text=text, kind="decision", reason="again",
                         evidence=["issue:1110"], channel="ui",
                         item_id=ITEM, project_dir=project,
                         expected_version=expected_version)


def _dismissed(project):
    tid = _propose(project)
    trust.dismiss(tid, channel="cli-tty", project_dir=project)
    return tid


def test_matching_pin_lets_a_reopen_through(project):
    tid = _dismissed(project)
    seen = _get(project, tid)["history_count"]
    assert _reopen(project, expected_version=seen) == tid
    record = _get(project, tid)
    assert record["state"] == "active"
    assert _rows(project)[-1]["expected_version"] == seen
    assert trust.row_effect(
        record, _rows(project)[-1]["event_id"])["effect"] == "landed"


def test_stale_pin_refuses_a_reopen_and_writes_nothing(project):
    tid = _dismissed(project)
    seen = _get(project, tid)["history_count"]
    _reopen(project)  # another call reopens it
    trust.release(tid, channel="cli-tty", project_dir=project)
    before = len(_rows(project))
    with pytest.raises(trust.TrustMoved) as err:
        _reopen(project, expected_version=seen)
    assert err.value.expected_version == seen
    assert err.value.current_version == seen + 2
    assert len(_rows(project)) == before
    assert _get(project, tid)["state"] == "released"


@pytest.mark.parametrize("bad", [0, -1, "2", 1.0, True])
def test_malformed_pin_refused_on_reopen(project, bad):
    _dismissed(project)
    before = len(_rows(project))
    with pytest.raises(trust.TrustError):
        _reopen(project, expected_version=bad)
    assert len(_rows(project)) == before


def test_first_time_quarantine_refuses_a_pin(project):
    with pytest.raises(trust.TrustError, match="no version to hold to"):
        _reopen(project, expected_version=1)
    assert _rows(project) == []


def test_agent_reopen_refuses_a_pin(project):
    tid = _dismissed(project)
    seen = _get(project, tid)["history_count"]
    before = len(_rows(project))
    with pytest.raises(trust.TrustError, match="agent proposal"):
        trust.propose(text=VALUE, kind="decision", reason="again",
                      evidence=["issue:1110"], channel="cli-agent",
                      project_dir=project, expected_version=seen)
    assert len(_rows(project)) == before


def test_pinned_reopen_of_a_live_record_refuses_like_today(project):
    tid = _propose(project)
    with pytest.raises(trust.TrustError, match="already exists"):
        _reopen(project, expected_version=_get(project, tid)["history_count"])


def test_pinned_race_on_reopen_is_moved(project, monkeypatch):
    tid = _dismissed(project)
    seen = _get(project, tid)["history_count"]
    real_admit = policy.admit_row
    fired = []

    def admit_then_race(row, **kw):
        if not fired:
            fired.append(True)
            monkeypatch.setattr(policy, "admit_row", real_admit)
            _reopen(project)
        return real_admit(row, **kw)

    monkeypatch.setattr(policy, "admit_row", admit_then_race)
    with pytest.raises(trust.TrustMoved):
        _reopen(project, expected_version=seen)
    assert fired
    assert _get(project, tid)["state"] == "active"


def test_pinned_race_changing_the_state_is_moved(project, monkeypatch):
    tid = _dismissed(project)
    seen = _get(project, tid)["history_count"]
    real_admit = policy.admit_row
    fired = []

    def admit_then_candidate(row, **kw):
        if not fired:
            fired.append(True)
            monkeypatch.setattr(policy, "admit_row", real_admit)
            trust.propose(text=VALUE, kind="decision", reason="x",
                          evidence=["issue:1"], channel="cli-agent",
                          project_dir=project)
        return real_admit(row, **kw)

    monkeypatch.setattr(policy, "admit_row", admit_then_candidate)
    with pytest.raises(trust.TrustMoved):
        _reopen(project, expected_version=seen)
    assert fired
    assert _get(project, tid)["state"] == "candidate"


def test_fold_ignores_a_pinned_reopen_over_a_moved_record(project):
    tid = _dismissed(project)
    seen = _get(project, tid)["history_count"]
    trust.propose(text=VALUE, kind="decision", reason="again",
                  evidence=["issue:1"], channel="cli-agent",
                  project_dir=project)  # reopens as candidate
    record = _get(project, tid)
    assert record["state"] == "candidate"
    trust.dismiss(tid, channel="cli-tty", project_dir=project)
    count = _get(project, tid)["history_count"]
    record_before = _get(project, tid)
    row = trust._stamp("quarantined", tid, "cli-tty")
    row.update({"value_key": record["value_key"], "item_id": ITEM,
                "kind": "decision", "scope_slug": record["scope_slug"],
                "reason": "late", "evidence": ["issue:2"], "ratified": True,
                "expected_version": seen})
    assert trust.append(row, project_dir=project, writer=Writer.HUMAN)
    after = _get(project, tid)
    assert after["state"] == "dismissed"
    assert after["reason"] == record["reason"]
    assert after["history_count"] == count
    assert (after["updated_at"], after["updated_order"]) == (
        record_before["updated_at"], record_before["updated_order"])
    assert trust.row_effect(after, row["event_id"])["reason"] == (
        "expectation_moved")


def test_fold_lands_a_pinned_reopen_and_keeps_earlier_effects(project):
    tid = _propose(project)
    eid = _raw(project, tid, "released", expected_version=1)  # ignored: not active
    seen = _get(project, tid)["history_count"] + 0
    trust.dismiss(tid, channel="cli-tty", project_dir=project)
    seen = _get(project, tid)["history_count"]
    _reopen(project, expected_version=seen)
    record = _get(project, tid)
    assert record["state"] == "active"
    assert trust.row_effect(record, eid)["effect"] == "ignored"


def test_unpinned_reopen_and_agent_reopen_are_unchanged(project):
    tid = _dismissed(project)
    _reopen(project)
    assert _get(project, tid)["state"] == "active"
    assert "expected_version" not in _rows(project)[-1]


def test_an_ignored_verdict_row_does_not_move_history_count(project):
    tid = _propose(project)
    trust.confirm(tid, channel="cli-tty", project_dir=project)
    before = _get(project, tid)
    count = before["history_count"]
    eid = _raw(project, tid, "dismissed")
    record = _get(project, tid)
    assert record["history_count"] == count
    assert (record["updated_at"], record["updated_order"]) == (
        before["updated_at"], before["updated_order"])
    assert trust.row_effect(record, eid)["effect"] == "ignored"
