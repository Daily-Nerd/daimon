"""Refutation and ruling verdicts (ratify, overturn, retire) are decided in
the fold and guarded inside the ledger lock.

ratify needs a candidate, or an active record that is a refutation or a
ruling with a pending revision to accept; overturn and retire need a record
that is not already overturned. A verdict pinned with `expected_version`
counts only at that `history_count`.
"""

import pytest

from daimon_briefing import jsonl, policy, refutations
from daimon_briefing.surfaces import Writer

PROJECT = "/p/refutation-guards"


def _refutation(channel="cli-agent", ratified=False):
    return refutations.assert_refutation(
        subject="whole-file hashes", scope="receipt tiers",
        verdict="do not prove span-level claims",
        evidence=["measurement:566/623 origin misses"], anchors=["#502"],
        channel=channel, ratified=ratified, project_dir=PROJECT)


def _ruling(ratified=False):
    return refutations.assert_ruling(
        subject="release cadence", scope="all repos",
        verdict="cut a release only when a user-facing feature is stable",
        evidence=["issue:11"], channel="cli-tty", ratified=ratified,
        project_dir=PROJECT)


def _get(rid):
    return refutations.get(rid, project_dir=PROJECT)


def _rows():
    return jsonl.read(refutations._path(PROJECT)).rows


def _raw(rid, event, **extra):
    row = refutations._stamp(event, rid, "cli-tty")
    row.update(extra)
    assert refutations.append(row, project_dir=PROJECT, writer=Writer.HUMAN)
    return row["event_id"]


def test_transition_table_matches_the_verbs():
    t = refutations.HUMAN_TRANSITIONS
    assert t == {"ratified": {"candidate", "active"},
                 "overturned": {"candidate", "active"}}


def test_typed_errors_are_refutation_errors():
    assert issubclass(refutations.RefutationClosed, refutations.RefutationError)
    assert issubclass(refutations.RefutationMoved, refutations.RefutationError)


def test_matching_pin_lets_ratify_through(tmp_checkpoint_dir):
    rid = _refutation()
    seen = _get(rid)["history_count"]
    refutations.ratify(rid, channel="ui", project_dir=PROJECT,
                       expected_version=seen)
    record = _get(rid)
    assert record["state"] == "active"
    (eid,) = record["row_effects"]
    assert refutations.row_effect(record, eid)["effect"] == "landed"


@pytest.mark.parametrize("verb", ["ratify", "overturn"])
def test_stale_pin_refuses_and_writes_nothing(tmp_checkpoint_dir, verb):
    rid = _refutation()
    seen = _get(rid)["history_count"]
    refutations.revise(rid, channel="cli-tty", evidence=["issue:9"],
                       scope="receipt tiers v2", project_dir=PROJECT)
    before = len(_rows())
    with pytest.raises(refutations.RefutationMoved) as err:
        getattr(refutations, verb)(rid, channel="ui", project_dir=PROJECT,
                                   expected_version=seen)
    assert err.value.expected_version == seen
    assert err.value.current_version == seen + 1
    assert len(_rows()) == before
    assert _get(rid)["state"] == "candidate"


def test_stale_pin_refuses_retire(tmp_checkpoint_dir):
    rid = _ruling()
    seen = _get(rid)["history_count"]
    refutations.revise(rid, channel="cli-tty", evidence=["issue:12"],
                       scope="all repos and forks", project_dir=PROJECT)
    with pytest.raises(refutations.RefutationMoved):
        refutations.retire(rid, channel="ui", project_dir=PROJECT,
                           expected_version=seen)
    assert _get(rid)["state"] == "candidate"


@pytest.mark.parametrize("bad", [0, -1, "2", 1.0, True])
def test_malformed_pin_refused(tmp_checkpoint_dir, bad):
    rid = _refutation()
    with pytest.raises(refutations.RefutationError):
        refutations.ratify(rid, channel="ui", project_dir=PROJECT,
                           expected_version=bad)
    assert _get(rid)["state"] == "candidate"


def test_closed_errors_keep_todays_messages(tmp_checkpoint_dir):
    rid = _refutation()
    refutations.overturn(rid, channel="cli-tty", project_dir=PROJECT)
    with pytest.raises(refutations.RefutationClosed,
                       match="overturned refutation cannot be ratified"):
        refutations.ratify(rid, channel="cli-tty", project_dir=PROJECT)
    with pytest.raises(refutations.RefutationClosed,
                       match="already overturned"):
        refutations.overturn(rid, channel="cli-tty", project_dir=PROJECT)
    ruling = _ruling(ratified=True)
    with pytest.raises(refutations.RefutationClosed,
                       match="no pending revision"):
        refutations.ratify(ruling, channel="cli-tty", project_dir=PROJECT)
    refutations.retire(ruling, channel="cli-tty", project_dir=PROJECT)
    with pytest.raises(refutations.RefutationClosed, match="already retired"):
        refutations.retire(ruling, channel="cli-tty", project_dir=PROJECT)


def test_ratify_of_an_active_refutation_is_still_allowed(tmp_checkpoint_dir):
    rid = _refutation(channel="cli-tty", ratified=True)
    refutations.ratify(rid, channel="cli-tty", project_dir=PROJECT)
    assert _get(rid)["state"] == "active"


@pytest.mark.parametrize("verb", ["ratify", "overturn"])
def test_race_between_the_early_check_and_the_lock_is_caught(
        tmp_checkpoint_dir, monkeypatch, verb):
    rid = _refutation()
    real_admit = policy.admit_row
    fired = []

    def admit_then_race(row, **kw):
        if not fired:
            fired.append(True)
            monkeypatch.setattr(policy, "admit_row", real_admit)
            refutations.overturn(rid, channel="cli-tty", project_dir=PROJECT)
        return real_admit(row, **kw)

    monkeypatch.setattr(policy, "admit_row", admit_then_race)
    with pytest.raises(refutations.RefutationClosed):
        getattr(refutations, verb)(rid, channel="ui", project_dir=PROJECT)
    assert fired
    assert _get(rid)["state"] == "overturned"


def test_pinned_race_is_moved(tmp_checkpoint_dir, monkeypatch):
    rid = _refutation()
    seen = _get(rid)["history_count"]
    real_admit = policy.admit_row
    fired = []

    def admit_then_race(row, **kw):
        if not fired:
            fired.append(True)
            monkeypatch.setattr(policy, "admit_row", real_admit)
            refutations.ratify(rid, channel="cli-tty", project_dir=PROJECT)
        return real_admit(row, **kw)

    monkeypatch.setattr(policy, "admit_row", admit_then_race)
    with pytest.raises(refutations.RefutationMoved):
        refutations.overturn(rid, channel="ui", project_dir=PROJECT,
                             expected_version=seen)
    assert _get(rid)["state"] == "active"


def test_fold_ignores_a_ratify_on_an_overturned_record(tmp_checkpoint_dir):
    rid = _refutation()
    refutations.overturn(rid, channel="cli-tty", project_dir=PROJECT)
    count = _get(rid)["history_count"]
    eid = _raw(rid, "ratified")
    record = _get(rid)
    assert record["state"] == "overturned"
    assert record["history_count"] == count
    assert refutations.row_effect(record, eid) == {
        "effect": "ignored", "reason": "record_closed"}


def test_fold_ignores_an_overturn_on_an_overturned_record(tmp_checkpoint_dir):
    rid = _refutation()
    refutations.overturn(rid, channel="cli-tty", note="first",
                         project_dir=PROJECT)
    eid = _raw(rid, "overturned", note="late", reason="rejected")
    record = _get(rid)
    assert record["overturn_note"] == "first"
    assert refutations.row_effect(record, eid)["reason"] == "record_closed"


def test_fold_ignores_a_ratify_on_an_active_ruling_without_a_proposal(
        tmp_checkpoint_dir):
    rid = _ruling(ratified=True)
    stamp = _get(rid)["activated_at"]
    eid = _raw(rid, "ratified")
    record = _get(rid)
    assert record["activated_at"] == stamp
    assert refutations.row_effect(record, eid)["reason"] == "record_closed"


def test_fold_ignores_a_pinned_row_over_a_moved_record(tmp_checkpoint_dir):
    rid = _refutation()
    seen = _get(rid)["history_count"]
    refutations.revise(rid, channel="cli-tty", evidence=["issue:9"],
                       scope="receipt tiers v2", project_dir=PROJECT)
    eid = _raw(rid, "ratified", expected_version=seen)
    record = _get(rid)
    assert record["state"] == "candidate"
    assert refutations.row_effect(record, eid)["reason"] == "expectation_moved"


def test_fold_lands_a_pinned_row_at_its_version(tmp_checkpoint_dir):
    rid = _refutation()
    seen = _get(rid)["history_count"]
    eid = _raw(rid, "ratified", expected_version=seen)
    record = _get(rid)
    assert record["state"] == "active"
    assert refutations.row_effect(record, eid) == {
        "effect": "landed", "reason": None}


def test_accepting_a_pending_revision_still_lands(tmp_checkpoint_dir):
    rid = _ruling(ratified=True)
    refutations.revise(rid, channel="cli-agent", evidence=["issue:13"],
                       verdict="cut a release only when stable and confirmed",
                       project_dir=PROJECT)
    seen = _get(rid)["history_count"]
    refutations.ratify(rid, channel="cli-tty", project_dir=PROJECT,
                       expected_version=seen)
    record = _get(rid)
    assert record["verdict"].endswith("stable and confirmed")
    assert "revision_proposed" not in record


def test_agent_channel_row_records_no_effect(tmp_checkpoint_dir):
    rid = _refutation()
    row = refutations._stamp("ratified", rid, "cli-agent")
    assert refutations.append(row, project_dir=PROJECT, writer=Writer.HUMAN)
    record = _get(rid)
    assert record["state"] == "candidate"
    assert refutations.row_effect(record, row["event_id"]) is None


def test_matching_pin_lets_retire_through_and_is_stored(tmp_checkpoint_dir):
    rid = _ruling(ratified=True)
    seen = _get(rid)["history_count"]
    refutations.retire(rid, channel="ui", project_dir=PROJECT,
                       expected_version=seen)
    assert _get(rid)["state"] == "overturned"
    assert _rows()[-1]["expected_version"] == seen


# --- a human revision that activates takes a pin (#1613) ---------------------


def _revise_human(rid, *, expected_version=None, scope="receipt tiers v3"):
    refutations.revise(rid, channel="ui", evidence=["issue:21"], scope=scope,
                       ratified=True, project_dir=PROJECT,
                       expected_version=expected_version)


def test_matching_pin_lets_an_activating_revise_through(tmp_checkpoint_dir):
    rid = _refutation()
    seen = _get(rid)["history_count"]
    _revise_human(rid, expected_version=seen)
    record = _get(rid)
    assert record["state"] == "active"
    assert _rows()[-1]["expected_version"] == seen
    assert refutations.row_effect(
        record, _rows()[-1]["event_id"]) == {"effect": "landed",
                                              "reason": None}


def test_a_human_revise_of_an_active_ruling_takes_a_pin(tmp_checkpoint_dir):
    rid = _ruling(ratified=True)
    seen = _get(rid)["history_count"]
    refutations.revise(rid, channel="ui", evidence=["issue:22"],
                       scope="all repos and forks", project_dir=PROJECT,
                       expected_version=seen)
    assert _rows()[-1]["expected_version"] == seen
    with pytest.raises(refutations.RefutationMoved):
        refutations.revise(rid, channel="ui", evidence=["issue:23"],
                           scope="every repo", project_dir=PROJECT,
                           expected_version=seen)


def test_stale_pin_refuses_an_activating_revise_and_writes_nothing(
        tmp_checkpoint_dir):
    rid = _refutation()
    seen = _get(rid)["history_count"]
    refutations.revise(rid, channel="cli-tty", evidence=["issue:9"],
                       scope="receipt tiers v2", project_dir=PROJECT)
    before = len(_rows())
    with pytest.raises(refutations.RefutationMoved) as err:
        _revise_human(rid, expected_version=seen)
    assert err.value.expected_version == seen
    assert err.value.current_version == seen + 1
    assert len(_rows()) == before
    assert _get(rid)["state"] == "candidate"


@pytest.mark.parametrize("bad", [0, -1, "2", 1.0, True])
def test_malformed_pin_refused_on_revise(tmp_checkpoint_dir, bad):
    rid = _refutation()
    before = len(_rows())
    with pytest.raises(refutations.RefutationError):
        _revise_human(rid, expected_version=bad)
    assert len(_rows()) == before


def test_race_between_the_early_check_and_the_lock_is_caught_on_revise(
        tmp_checkpoint_dir, monkeypatch):
    rid = _refutation()
    seen = _get(rid)["history_count"]
    real_admit = policy.admit_row
    fired = []

    def admit_then_race(row, **kw):
        if not fired:
            fired.append(True)
            monkeypatch.setattr(policy, "admit_row", real_admit)
            refutations.revise(rid, channel="cli-tty", evidence=["issue:9"],
                               scope="receipt tiers v2", project_dir=PROJECT)
        return real_admit(row, **kw)

    monkeypatch.setattr(policy, "admit_row", admit_then_race)
    with pytest.raises(refutations.RefutationMoved):
        _revise_human(rid, expected_version=seen)
    assert fired
    assert _get(rid)["state"] == "candidate"
    assert _get(rid)["scope"] == "receipt tiers v2"


def test_a_ruling_retired_under_the_lock_is_moved_not_revived(
        tmp_checkpoint_dir, monkeypatch):
    rid = _ruling(ratified=True)
    seen = _get(rid)["history_count"]
    real_admit = policy.admit_row
    fired = []

    def admit_then_retire(row, **kw):
        if not fired:
            fired.append(True)
            monkeypatch.setattr(policy, "admit_row", real_admit)
            refutations.retire(rid, channel="cli-tty", project_dir=PROJECT)
        return real_admit(row, **kw)

    monkeypatch.setattr(policy, "admit_row", admit_then_retire)
    with pytest.raises(refutations.RefutationMoved):
        refutations.revise(rid, channel="ui", evidence=["issue:24"],
                           scope="x", project_dir=PROJECT,
                           expected_version=seen)
    assert _get(rid)["state"] == "overturned"


def test_fold_ignores_a_pinned_revise_over_a_moved_record(
        tmp_checkpoint_dir):
    rid = _refutation()
    seen = _get(rid)["history_count"]
    refutations.revise(rid, channel="cli-tty", evidence=["issue:9"],
                       scope="receipt tiers v2", project_dir=PROJECT)
    count = _get(rid)["history_count"]
    eid = _raw(rid, "revised", ratified=True, expected_version=seen,
               scope="receipt tiers v9", evidence=["issue:30"])
    record = _get(rid)
    assert record["state"] == "candidate"
    assert record["scope"] == "receipt tiers v2"
    assert record["history_count"] == count
    assert refutations.row_effect(record, eid)["reason"] == "expectation_moved"


def test_fold_lands_a_pinned_revise_at_its_version(tmp_checkpoint_dir):
    rid = _refutation()
    seen = _get(rid)["history_count"]
    eid = _raw(rid, "revised", ratified=True, expected_version=seen,
               scope="receipt tiers v9", evidence=["issue:30"])
    record = _get(rid)
    assert record["state"] == "active"
    assert record["scope"] == "receipt tiers v9"
    assert refutations.row_effect(record, eid)["effect"] == "landed"


def test_fold_does_not_judge_a_revise_that_does_not_activate(
        tmp_checkpoint_dir):
    rid = _refutation()
    eid = _raw(rid, "revised", expected_version=99, scope="receipt tiers v9",
               evidence=["issue:30"])
    record = _get(rid)
    assert record["scope"] == "receipt tiers v9"
    assert refutations.row_effect(record, eid) is None


def test_non_activating_revise_is_unchanged_and_refuses_a_pin(
        tmp_checkpoint_dir):
    rid = _refutation()
    seen = _get(rid)["history_count"]
    refutations.revise(rid, channel="cli-agent", evidence=["issue:9"],
                       scope="receipt tiers v2", project_dir=PROJECT)
    assert "expected_version" not in _rows()[-1]
    refutations.revise(rid, channel="ui", evidence=["issue:9"],
                       scope="receipt tiers v3", project_dir=PROJECT)
    assert "expected_version" not in _rows()[-1]
    assert _get(rid)["state"] == "candidate"
    before = len(_rows())
    for channel, ratified in (("cli-agent", False), ("ui", False)):
        with pytest.raises(refutations.RefutationError,
                           match="does not activate|does not"):
            refutations.revise(rid, channel=channel, evidence=["issue:9"],
                               scope="receipt tiers v4", ratified=ratified,
                               project_dir=PROJECT, expected_version=seen)
    assert len(_rows()) == before


def test_revise_without_a_pin_is_unchanged(tmp_checkpoint_dir):
    rid = _refutation()
    _revise_human(rid)
    assert _get(rid)["state"] == "active"
    assert "expected_version" not in _rows()[-1]
