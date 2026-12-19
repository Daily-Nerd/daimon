"""Amendment verdicts are guarded inside the ledger lock.

A ratify or reject is written only if, under the ledger's write lock, the
amendment is still open (candidate or verified) and, when the caller pins a
version, still at the `history_count` the caller read.
"""

import pytest

from daimon_briefing import amendments, jsonl, policy

from ._prepared import synthetic  # noqa: F401  (census imports stay uniform)

pytestmark = pytest.mark.usefixtures("attended")

ITEM = "o-1234567890ab"


@pytest.fixture
def project(tmp_checkpoint_dir):
    return "/p/A"


def _propose(project, evidence="the PR merged this morning"):
    return amendments.propose(item_id=ITEM, change="progressed",
                              evidence=evidence, channel="cli-agent",
                              project_dir=project)


def _rows(project):
    return jsonl.read(amendments._path(project)).rows


def test_reject_after_ratify_is_refused(project):
    a_id = _propose(project)
    amendments.ratify(a_id, channel="cli-tty", project_dir=project)
    before = len(_rows(project))
    with pytest.raises(amendments.AmendmentClosed) as err:
        amendments.reject(a_id, channel="cli-tty", project_dir=project)
    assert err.value.current_state == "ratified"
    assert err.value.amendment_id == a_id
    assert len(_rows(project)) == before
    assert amendments.get(a_id, project_dir=project)["state"] == "ratified"


def test_reject_twice_and_ratify_after_reject_refused(project):
    a_id = _propose(project)
    amendments.reject(a_id, channel="cli-tty", project_dir=project)
    with pytest.raises(amendments.AmendmentClosed):
        amendments.reject(a_id, channel="cli-tty", project_dir=project)
    with pytest.raises(amendments.AmendmentClosed):
        amendments.ratify(a_id, channel="cli-tty", project_dir=project)


def test_closed_is_still_an_amendment_error(project):
    assert issubclass(amendments.AmendmentClosed, amendments.AmendmentError)
    assert issubclass(amendments.AmendmentMoved, amendments.AmendmentError)


def test_matching_pin_lets_the_verdict_through(project):
    a_id = _propose(project)
    version = amendments.get(a_id, project_dir=project)["history_count"]
    amendments.reject(a_id, channel="ui", note="no", project_dir=project,
                      expected_version=version)
    assert amendments.get(a_id, project_dir=project)["state"] == "rejected"


@pytest.mark.parametrize("verb", ["ratify", "reject"])
def test_stale_pin_refuses_and_writes_nothing(project, verb):
    a_id = _propose(project)
    seen = amendments.get(a_id, project_dir=project)["history_count"]
    amendments.verify(a_id, role="user", project_dir=project)  # it moved
    before = len(_rows(project))
    with pytest.raises(amendments.AmendmentMoved) as err:
        getattr(amendments, verb)(a_id, channel="ui", project_dir=project,
                                  expected_version=seen)
    assert err.value.expected_version == seen
    assert err.value.current_version == seen + 1
    assert err.value.current_state == "verified"
    assert len(_rows(project)) == before


@pytest.mark.parametrize("bad", [0, -1, "2", 1.0, True])
def test_malformed_pin_refused(project, bad):
    a_id = _propose(project)
    with pytest.raises(amendments.AmendmentError):
        amendments.ratify(a_id, channel="ui", project_dir=project,
                          expected_version=bad)
    assert amendments.get(a_id, project_dir=project)["state"] == "candidate"


@pytest.mark.parametrize("verb", ["ratify", "reject"])
def test_verdict_landing_between_read_and_write_is_caught(
        project, monkeypatch, verb):
    """The race: the up-front check passes, then another verdict lands before
    this one takes the lock. Only a check under the lock sees it."""
    a_id = _propose(project)
    seen = amendments.get(a_id, project_dir=project)["history_count"]
    real_admit = policy.admit_row
    fired = []

    def admit_then_race(row, **kw):
        if not fired:
            fired.append(True)
            monkeypatch.setattr(policy, "admit_row", real_admit)
            amendments.ratify(a_id, channel="cli-tty", project_dir=project)
        return real_admit(row, **kw)

    monkeypatch.setattr(policy, "admit_row", admit_then_race)
    before_state = None
    with pytest.raises(amendments.AmendmentMoved):
        getattr(amendments, verb)(a_id, channel="ui", project_dir=project,
                                  expected_version=seen)
    assert fired
    record = amendments.get(a_id, project_dir=project)
    assert record["state"] == "ratified"
    assert record["history_count"] == seen + 1
    assert before_state is None


def test_unpinned_race_on_reject_is_closed_not_overwritten(project,
                                                           monkeypatch):
    a_id = _propose(project)
    real_admit = policy.admit_row
    fired = []

    def admit_then_race(row, **kw):
        if not fired:
            fired.append(True)
            amendments.ratify(a_id, channel="cli-tty", project_dir=project)
        return real_admit(row, **kw)

    monkeypatch.setattr(policy, "admit_row", admit_then_race)
    with pytest.raises(amendments.AmendmentClosed):
        amendments.reject(a_id, channel="cli-tty", project_dir=project)
    assert amendments.get(a_id, project_dir=project)["state"] == "ratified"


def test_reject_many_refuses_a_closed_id_and_writes_nothing(project):
    a = _propose(project)
    b = _propose(project, evidence="another quote entirely")
    amendments.ratify(b, channel="cli-tty", project_dir=project)
    before = len(_rows(project))
    with pytest.raises(amendments.AmendmentError, match="bad id"):
        amendments.reject_many([a, b], channel="cli-tty", project_dir=project)
    assert len(_rows(project)) == before
    assert amendments.get(a, project_dir=project)["state"] == "candidate"


def test_cli_normal_verdicts_unchanged(project, capsys, monkeypatch):
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    a = _propose(project)
    b = _propose(project, evidence="another quote entirely")
    assert cli.main(["amend", "ratify", a, "--project", project]) == 0
    assert f"{a}: ratified" in capsys.readouterr().out
    assert cli.main(["amend", "reject", b, "--note", "n",
                     "--project", project]) == 0
    assert f"{b}: rejected" in capsys.readouterr().out


def test_cli_reject_of_ratified_is_refused(project, capsys, monkeypatch):
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    a = _propose(project)
    amendments.ratify(a, channel="cli-tty", project_dir=project)
    assert cli.main(["amend", "reject", a, "--project", project]) == 1
    assert "refused" in capsys.readouterr().out
    assert amendments.get(a, project_dir=project)["state"] == "ratified"


def _raw_verdict(project, a_id, event, **extra):
    row = amendments._stamp(event, a_id, "cli-tty")
    row.update(extra)
    jsonl.append(amendments._path(project), row,
                 posture=jsonl.WritePosture.PROCEED)
    return row["event_id"]


def test_fold_ignores_a_reject_written_after_ratify(project):
    """A row that never came through the verbs (another writer, an older
    build) cannot reopen a closed amendment: the fold decides."""
    a_id = _propose(project)
    amendments.ratify(a_id, channel="cli-tty", project_dir=project)
    eid = _raw_verdict(project, a_id, "rejected", note="late")
    record = amendments.get(a_id, project_dir=project)
    assert record["state"] == "ratified"
    assert amendments.row_effect(record, eid) == {
        "effect": "ignored", "reason": "record_closed"}


def test_fold_ignores_a_pinned_row_over_a_moved_record(project):
    a_id = _propose(project)
    seen = amendments.get(a_id, project_dir=project)["history_count"]
    amendments.verify(a_id, role="user", project_dir=project)
    eid = _raw_verdict(project, a_id, "ratified", expected_version=seen)
    record = amendments.get(a_id, project_dir=project)
    assert record["state"] == "verified"
    assert amendments.row_effect(record, eid)["reason"] == "expectation_moved"


def test_landed_verdict_is_reported_landed(project):
    a_id = _propose(project)
    seen = amendments.get(a_id, project_dir=project)["history_count"]
    amendments.ratify(a_id, channel="ui", project_dir=project,
                      expected_version=seen)
    record = amendments.get(a_id, project_dir=project)
    (eid,) = record["row_effects"]
    assert amendments.row_effect(record, eid)["effect"] == "landed"


def test_moved_error_names_the_amendment(project):
    a_id = _propose(project)
    seen = amendments.get(a_id, project_dir=project)["history_count"]
    amendments.verify(a_id, role="user", project_dir=project)
    with pytest.raises(amendments.AmendmentMoved) as err:
        amendments.ratify(a_id, channel="ui", project_dir=project,
                          expected_version=seen)
    assert err.value.amendment_id == a_id


def test_an_ignored_verdict_row_does_not_move_history_count(project):
    """One rule across the ledgers (`verdicts`): a row the fold ignores is
    kept and explained in `row_effects`, and moves no version a caller pins."""
    a_id = _propose(project)
    amendments.ratify(a_id, channel="cli-tty", project_dir=project)
    before = amendments.get(a_id, project_dir=project)
    count = before["history_count"]
    closed = _raw_verdict(project, a_id, "rejected", note="late")
    stale = _raw_verdict(project, a_id, "ratified", expected_version=1)
    record = amendments.get(a_id, project_dir=project)
    assert record["history_count"] == count
    assert (record["updated_at"], record["updated_order"]) == (
        before["updated_at"], before["updated_order"])
    assert amendments.row_effect(record, closed)["effect"] == "ignored"
    assert amendments.row_effect(record, stale)["effect"] == "ignored"
