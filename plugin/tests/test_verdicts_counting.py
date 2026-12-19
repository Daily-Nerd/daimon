"""The one counting rule for a human verdict row, held in `verdicts.settle`:
a row that counts moves the record's `history_count` by one, a row the fold
ignores moves nothing the caller pins against."""

from daimon_briefing import verdicts


def _record(count=3):
    return {"history_count": count}


def test_a_landed_verdict_counts_once():
    record = _record()
    assert verdicts.settle(record, {"event_id": "e1"}, allowed=True)
    assert record["history_count"] == 4


def test_a_stale_pin_does_not_count():
    record = _record()
    row = {"event_id": "e1", "expected_version": 2}
    assert not verdicts.settle(record, row, allowed=True)
    assert record["history_count"] == 3
    assert record["row_effects"]["e1"]["reason"] == verdicts.MOVED


def test_a_closed_record_does_not_count():
    record = _record()
    assert not verdicts.settle(record, {"event_id": "e1"}, allowed=False)
    assert record["history_count"] == 3
    assert record["row_effects"]["e1"]["reason"] == verdicts.CLOSED


def test_a_pin_is_judged_against_the_version_before_the_row():
    record = _record()
    assert verdicts.settle(record, {"event_id": "e1", "expected_version": 3},
                           allowed=True)
    assert record["history_count"] == 4
