"""Relation verdicts: a person may reverse a verdict, but only over the
version they saw, and the fold decides what counts.

A confirm or reject lands over any live relation (reversal is intended);
every verdict on a retracted relation is refused until a fresh proposal. A
verdict pinned with `expected_version` counts only at that `history_count`.
"""

import pytest

from daimon_briefing import jsonl, policy, relations
from daimon_briefing.surfaces import Writer


@pytest.fixture
def bucket(tmp_path, monkeypatch):
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "checkpoints"))
    monkeypatch.delenv("DAIMON_DISABLE", raising=False)
    return "/repo/relation-guards"


def _propose(project):
    return relations.propose(
        type_="revision-of",
        from_endpoint={"session_id": "S2", "field": "recent_decisions",
                       "item_id": "r-abc123456789"},
        to_endpoint={"session_id": "S1", "field": "recent_decisions",
                     "item_id": "r-def123456789"},
        matched_by=["carry-absolute"], matcher_version="lineage-v1",
        channel="lab-import", project_dir=project)


def _get(project, rel_id):
    return relations.records(project_dir=project)[rel_id]


def _rows(project):
    return jsonl.read(relations._path(project)).rows


def _raw(project, rel_id, event, **extra):
    row = relations._stamp(event, rel_id, "cli-tty")
    row.update(extra)
    assert relations._append(row, project_dir=project, writer=Writer.HUMAN)
    return row["event_id"]


def test_transition_table_matches_the_verbs():
    t = relations.HUMAN_TRANSITIONS
    assert t["confirmed"] == t["rejected"] == {
        "candidate", "confirmed", "rejected"}
    assert t["retracted"] == relations.STATES


def test_reversal_with_a_matching_pin_lands(bucket):
    rel = _propose(bucket)
    relations.reject(rel, channel="cli-tty", project_dir=bucket)
    seen = _get(bucket, rel)["history_count"]
    relations.confirm(rel, channel="ui", project_dir=bucket,
                      expected_version=seen)
    record = _get(bucket, rel)
    assert record["state"] == "confirmed"
    (last,) = [e for e in record["row_effects"].values()
               if e["effect"] == "landed"][-1:]
    assert last["reason"] is None


def test_stale_pin_refuses_and_writes_nothing(bucket):
    rel = _propose(bucket)
    seen = _get(bucket, rel)["history_count"]
    relations.confirm(rel, channel="cli-tty", project_dir=bucket)
    before = len(_rows(bucket))
    with pytest.raises(relations.RelationMoved) as err:
        relations.reject(rel, channel="ui", project_dir=bucket,
                         expected_version=seen)
    assert err.value.expected_version == seen
    assert err.value.current_version == seen + 1
    assert err.value.current_state == "confirmed"
    assert len(_rows(bucket)) == before
    assert _get(bucket, rel)["state"] == "confirmed"


def test_typed_errors_are_relation_errors():
    assert issubclass(relations.RelationMoved, relations.RelationError)
    assert issubclass(relations.RelationClosed, relations.RelationError)


@pytest.mark.parametrize("bad", [0, -1, "2", 1.0, True])
def test_malformed_pin_refused(bucket, bad):
    rel = _propose(bucket)
    with pytest.raises(relations.RelationError):
        relations.confirm(rel, channel="ui", project_dir=bucket,
                          expected_version=bad)
    assert _get(bucket, rel)["state"] == "candidate"


@pytest.mark.parametrize("verb", ["confirm", "reject", "retract"])
def test_verdict_on_retracted_is_closed_for_confirm_and_reject(bucket, verb):
    rel = _propose(bucket)
    relations.retract(rel, channel="cli-tty", project_dir=bucket)
    if verb == "retract":
        relations.retract(rel, channel="cli-tty", project_dir=bucket)
        return
    with pytest.raises(relations.RelationClosed) as err:
        getattr(relations, verb)(rel, channel="cli-tty", project_dir=bucket)
    assert err.value.current_state == "retracted"
    assert "fresh proposal" in str(err.value)


@pytest.mark.parametrize("verb", ["confirm", "reject"])
def test_race_between_the_early_check_and_the_lock_is_caught(
        bucket, monkeypatch, verb):
    rel = _propose(bucket)
    seen = _get(bucket, rel)["history_count"]
    real_admit = policy.admit_row
    fired = []

    def admit_then_race(row, **kw):
        if not fired:
            fired.append(True)
            monkeypatch.setattr(policy, "admit_row", real_admit)
            relations.confirm(rel, channel="cli-tty", project_dir=bucket)
        return real_admit(row, **kw)

    monkeypatch.setattr(policy, "admit_row", admit_then_race)
    with pytest.raises(relations.RelationMoved):
        getattr(relations, verb)(rel, channel="ui", project_dir=bucket,
                                 expected_version=seen)
    assert fired
    assert _get(bucket, rel)["state"] == "confirmed"


def test_retract_racing_an_unpinned_confirm_is_closed(bucket, monkeypatch):
    rel = _propose(bucket)
    real_admit = policy.admit_row
    fired = []

    def admit_then_race(row, **kw):
        if not fired:
            fired.append(True)
            monkeypatch.setattr(policy, "admit_row", real_admit)
            relations.retract(rel, channel="cli-tty", project_dir=bucket)
        return real_admit(row, **kw)

    monkeypatch.setattr(policy, "admit_row", admit_then_race)
    with pytest.raises(relations.RelationClosed):
        relations.confirm(rel, channel="ui", project_dir=bucket)
    assert _get(bucket, rel)["state"] == "retracted"


def test_fold_ignores_a_verdict_on_a_retracted_relation(bucket):
    rel = _propose(bucket)
    relations.retract(rel, channel="cli-tty", project_dir=bucket)
    eid = _raw(bucket, rel, "confirmed")
    record = _get(bucket, rel)
    assert record["state"] == "retracted"
    assert relations.row_effect(record, eid) == {
        "effect": "ignored", "reason": "record_closed"}


def test_fold_ignores_a_pinned_row_over_a_moved_record(bucket):
    rel = _propose(bucket)
    seen = _get(bucket, rel)["history_count"]
    relations.confirm(rel, channel="cli-tty", project_dir=bucket)
    eid = _raw(bucket, rel, "rejected", expected_version=seen)
    record = _get(bucket, rel)
    assert record["state"] == "confirmed"
    assert relations.row_effect(record, eid)["reason"] == "expectation_moved"


def test_fold_lands_a_pinned_reversal_at_its_version(bucket):
    rel = _propose(bucket)
    relations.reject(rel, channel="cli-tty", project_dir=bucket)
    seen = _get(bucket, rel)["history_count"]
    eid = _raw(bucket, rel, "confirmed", expected_version=seen)
    record = _get(bucket, rel)
    assert record["state"] == "confirmed"
    assert relations.row_effect(record, eid) == {
        "effect": "landed", "reason": None}


def test_agent_channel_row_records_no_effect(bucket):
    rel = _propose(bucket)
    row = relations._stamp("confirmed", rel, "lab-import")
    assert relations._append(row, project_dir=bucket, writer=Writer.HUMAN)
    record = _get(bucket, rel)
    assert record["state"] == "candidate"
    assert relations.row_effect(record, row["event_id"]) is None


def test_cli_valid_verdicts_unchanged(bucket, capsys, monkeypatch):
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    rel = _propose(bucket)
    assert cli.main(["relations", "reject", rel, "--project", bucket]) == 0
    out_reject = capsys.readouterr().out
    assert cli.main(["relations", "confirm", rel, "--project", bucket]) == 0
    assert capsys.readouterr().out.replace("confirmed", "x") == \
        out_reject.replace("rejected", "x")


def test_an_ignored_verdict_row_does_not_move_history_count(bucket):
    rel = _propose(bucket)
    relations.retract(rel, channel="cli-tty", project_dir=bucket)
    before = _get(bucket, rel)
    count = before["history_count"]
    eid = _raw(bucket, rel, "confirmed",
               ts="2099-01-01T00:00:00Z")
    record = _get(bucket, rel)
    assert record["history_count"] == count
    assert record["updated_at"] == before["updated_at"]
    assert relations.row_effect(record, eid)["effect"] == "ignored"
