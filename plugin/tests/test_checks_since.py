"""`api.ruling_checks` counted past the log's cap: the reader of the counter
the trim keeps (`checks-totals.json`).

The writer side is pinned in test_checks_counter.py. Everything here runs on
the autouse temp log dir, never the real one.
"""

import json
import threading
from pathlib import Path

import pytest

from daimon_briefing import (api, checks, checks_read, checks_runtime, cli,
                             config)
from tests.test_checks_surfaces import _arm, _write_log, _row

CC = "claude-code"


@pytest.fixture(autouse=True)
def _attended(attended):
    return attended


def _log():
    return config.log_dir() / "checks.jsonl"


def _counter_path():
    return config.log_dir() / "checks-totals.json"


def _stamp(i):
    day, rem = divmod(i, 86400)
    return "2026-%02d-%02dT%02d:%02d:%02dZ" % (
        1 + day // 28, 1 + day % 28, rem // 3600, rem % 3600 // 60, rem % 60)


def _fired(rid, i, host=CC, outcome="clean", deny=False):
    return {"ts": _stamp(i), "ruling_id": rid, "host": host, "mode": "warn",
            "outcome": outcome, "cause": "",
            "decision_emitted": "deny" if deny else "allow", "duration_ms": 1}


def _fill(rid, count, start=0, **kw):
    path = _log()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for i in range(start, start + count):
            handle.write(json.dumps(_fired(rid, i, **kw)) + "\n")


def _row_of(result, rid, host=CC):
    return next(r for r in result.rows
                if r.ruling_id == rid and r.host == host)


def _in_file():
    return sum(1 for line in _log().read_text().splitlines() if line.strip())


def _stale_trim():
    """What an installed hook older than the counter does: cut the head in
    place and fold nothing."""
    data = _log().read_bytes()
    tail = data[len(data) // 2:]
    _log().write_bytes(tail[tail.find(b"\n") + 1:])


def _fold_once(rid, count=3000, start=0):
    _fill(rid, count, start=start)
    assert checks_runtime.trim_firing_log(_log()) == checks_runtime.TRIM_COUNTED


# ---- the contract ----------------------------------------------------------


def test_the_new_fields_are_appended_with_defaults():
    row = checks_read.RulingCheckRow._fields
    assert row[-5:] == ("since_fired", "since_clean", "since_violation",
                        "since_unresolved", "since_denied")
    assert checks_read.RulingChecks._fields[-2:] == (
        "counted_since", "since_complete")
    old_row = checks_read.RulingCheckRow(*range(13))
    assert old_row[13:] == (0, 0, 0, 0, 0)
    old = checks_read.RulingChecks("read", "", (), ())
    assert (old.counted_since, old.since_complete) == ("", True)


# ---- C4: no counter --------------------------------------------------------


def test_with_no_counter_the_since_counts_are_the_window(tmp_path):
    rid = _arm(tmp_path)
    _write_log(
        _row(ruling_id=rid, outcome="clean", ts="2026-09-06T08:00:00Z"),
        _row(ruling_id=rid, outcome="violation", decision_emitted="deny"),
        _row(ruling_id=rid, outcome="unresolved"),
        _row(ruling_id=rid, outcome="odd-word"))
    result = api.ruling_checks(str(tmp_path))
    row = _row_of(result, rid)
    assert (row.since_fired, row.since_clean, row.since_violation,
            row.since_unresolved, row.since_denied) == (4, 1, 1, 1, 1)
    assert result.counted_since == result.window_since == "2026-09-06T08:00:00Z"
    assert result.since_complete is True


def test_an_absent_log_with_no_counter_is_complete_and_uncounted(tmp_path):
    rid = _arm(tmp_path)
    result = api.ruling_checks(str(tmp_path))
    assert _row_of(result, rid).since_fired == 0
    assert (result.counted_since, result.since_complete) == ("", True)


# ---- C1, C2: counts past the cap -------------------------------------------


def test_every_firing_is_counted_after_several_trims(tmp_path):
    rid = _arm(tmp_path)
    for i in range(10000):
        checks_runtime.log_firing(_fired(
            rid, i, outcome=("clean", "violation")[i % 2], deny=i % 4 == 0))
    result = api.ruling_checks(str(tmp_path))
    row = _row_of(result, rid)
    assert json.loads(_counter_path().read_text())["trims"] >= 3
    assert row.fired < 10000
    assert (row.since_fired, row.since_clean, row.since_violation,
            row.since_denied) == (10000, 5000, 5000, 2500)
    assert result.counted_since == _stamp(0)
    assert result.since_complete is True


def test_concurrent_writers_are_never_counted_above_the_truth(tmp_path):
    rid = _arm(tmp_path)
    workers, each = 8, 1200
    start = threading.Barrier(workers)

    def work(n):
        start.wait()
        for i in range(each):
            checks_runtime.log_firing(_fired(rid, n * each + i))

    threads = [threading.Thread(target=work, args=(n,)) for n in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    seen = _row_of(api.ruling_checks(str(tmp_path)), rid).since_fired
    assert workers * each * 0.9 <= seen <= workers * each


# ---- C3, C9, C11: what is known to be missing ------------------------------


def test_a_crash_between_the_cut_and_the_count_reads_incomplete(
        tmp_path, monkeypatch):
    rid = _arm(tmp_path)
    _fold_once(rid)
    _fill(rid, 3000, start=3000)

    def die(*args, **kwargs):
        raise RuntimeError("killed")

    monkeypatch.setattr(checks_runtime, "_count_head", die)
    assert checks_runtime.trim_firing_log(_log()) == checks_runtime.TRIM_ERROR
    result = api.ruling_checks(str(tmp_path))
    assert _row_of(result, rid).since_fired < 6000
    assert result.since_complete is False


def test_a_truncate_that_fails_leaves_the_since_counts_on_the_window(
        tmp_path, monkeypatch):
    rid = _arm(tmp_path)
    _fill(rid, 3000)

    def refuse(handle, size):
        raise OSError("no truncate today")

    monkeypatch.setattr(checks_runtime, "_truncate", refuse)
    assert checks_runtime.trim_firing_log(
        _log()) == checks_runtime.TRIM_RESTORED
    result = api.ruling_checks(str(tmp_path))
    assert _row_of(result, rid).since_fired == 3000
    assert result.since_complete is True


def test_a_counter_that_could_not_be_replaced_reads_incomplete(
        tmp_path, monkeypatch):
    rid = _arm(tmp_path)
    _fold_once(rid)
    _fill(rid, 3000, start=3000)

    def refuse(staged, target):
        raise PermissionError("open elsewhere")

    monkeypatch.setattr(checks_runtime, "_replace_file", refuse)
    monkeypatch.setattr(checks_runtime.time, "sleep", lambda s: None)
    assert checks_runtime.trim_firing_log(
        _log()) == checks_runtime.TRIM_UNCOUNTED
    result = api.ruling_checks(str(tmp_path))
    assert _row_of(result, rid).since_fired < 6000
    assert result.since_complete is False


def test_a_trim_by_an_older_hook_is_detected(tmp_path):
    rid = _arm(tmp_path)
    _fold_once(rid)
    assert api.ruling_checks(str(tmp_path)).since_complete is True
    _stale_trim()
    result = api.ruling_checks(str(tmp_path))
    assert _row_of(result, rid).since_fired < 3000
    assert result.since_complete is False


def test_a_log_that_is_gone_after_a_fold_reads_incomplete(tmp_path):
    rid = _arm(tmp_path)
    _fold_once(rid)
    _log().unlink()
    result = api.ruling_checks(str(tmp_path))
    assert result.log_state == "absent"
    assert _row_of(result, rid).since_fired > 0
    assert result.since_complete is False


def test_a_reader_between_the_cut_and_the_count_sees_a_flagged_dip(
        tmp_path, monkeypatch):
    rid = _arm(tmp_path)
    _fold_once(rid)
    _fill(rid, 3000, start=3000)
    before = _row_of(api.ruling_checks(str(tmp_path)), rid).since_fired
    inside = []
    real = checks_runtime._count_head

    def read_in_the_gap(*args, **kwargs):
        inside.append(api.ruling_checks(str(tmp_path)))
        return real(*args, **kwargs)

    monkeypatch.setattr(checks_runtime, "_count_head", read_in_the_gap)
    assert checks_runtime.trim_firing_log(
        _log()) == checks_runtime.TRIM_COUNTED
    (gap,) = inside
    assert _row_of(gap, rid).since_fired < before
    assert gap.since_complete is False
    after = api.ruling_checks(str(tmp_path))
    assert _row_of(after, rid).since_fired == before == 6000
    assert after.since_complete is True


# ---- a trim that lands while the read is under way -------------------------


def test_a_trim_during_the_read_is_read_again(tmp_path, monkeypatch):
    rid = _arm(tmp_path)
    _fold_once(rid)
    _fill(rid, 3000, start=3000)
    real = checks.fold_log
    calls = []

    def fold_then_trim(path, mine):
        got = real(path, mine)
        calls.append(1)
        if len(calls) == 1:
            assert checks_runtime.trim_firing_log(
                _log()) == checks_runtime.TRIM_COUNTED
        return got

    monkeypatch.setattr(checks, "fold_log", fold_then_trim)
    result = api.ruling_checks(str(tmp_path))
    assert len(calls) == 2
    assert _row_of(result, rid).since_fired == 6000
    assert result.since_complete is True


def test_a_counter_that_never_holds_still_reads_incomplete_not_raising(
        tmp_path, monkeypatch):
    rid = _arm(tmp_path)
    _fold_once(rid)
    real = checks.fold_log
    written = [3000]
    calls = []

    def fold_then_trim(path, mine):
        got = real(path, mine)
        calls.append(1)
        _fill(rid, 3000, start=written[0])
        written[0] += 3000
        assert checks_runtime.trim_firing_log(
            _log()) == checks_runtime.TRIM_COUNTED
        return got

    monkeypatch.setattr(checks, "fold_log", fold_then_trim)
    result = api.ruling_checks(str(tmp_path))
    assert len(calls) == 3
    assert result.since_complete is False
    assert _row_of(result, rid).since_fired <= written[0]


# ---- C5: whose rows come back ----------------------------------------------


def test_a_host_only_the_counter_remembers_gets_a_row(tmp_path):
    rid = _arm(tmp_path)
    _fill(rid, 20, host="gone-host", outcome="violation")
    _fold_once(rid, start=20)
    assert "gone-host" not in _log().read_text()
    result = api.ruling_checks(str(tmp_path))
    row = _row_of(result, rid, "gone-host")
    assert row.mode == "unknown" and row.lifecycle == "armed"
    assert (row.fired, row.clean, row.violation, row.unresolved, row.other,
            row.denied, row.last_fired) == (0, 0, 0, 0, 0, 0, "")
    assert (row.since_fired, row.since_violation) == (20, 20)


def test_the_counter_never_returns_a_foreign_or_machine_row(tmp_path):
    rid = _arm(tmp_path)
    _fill("r-aaaaaaaaaaaa", 20, host="foreign-host")
    _fill("", 20, start=20)
    _fold_once(rid, start=40)
    keys = json.loads(_counter_path().read_text())["keys"]
    assert {"r-aaaaaaaaaaaa|foreign-host", "|claude-code"} <= set(keys)
    result = api.ruling_checks(str(tmp_path))
    assert {row.ruling_id for row in result.rows} == {rid}
    assert "foreign-host" not in json.dumps(result)


# ---- C7: the counter as input ----------------------------------------------


@pytest.mark.parametrize("raw", [
    b"{not json", b"\xff\xfe", b"[1]", b'{"v": 0}', b'{"v": "2"}',
    json.dumps({**checks_runtime._counter_empty(), "trims": -1}).encode(),
    b"[" * 100000,
], ids=["torn", "undecodable", "list", "v0", "v-text", "bad-int", "deep"])
def test_a_corrupt_counter_raises_never_zero(tmp_path, raw):
    _arm(tmp_path)
    _counter_path().parent.mkdir(parents=True, exist_ok=True)
    _counter_path().write_bytes(raw)
    with pytest.raises(api.RulingChecksUnreadable,
                       match="counter cannot be read"):
        api.ruling_checks(str(tmp_path))


def test_a_counter_that_cannot_be_opened_raises(tmp_path):
    _arm(tmp_path)
    _counter_path().mkdir(parents=True)
    with pytest.raises(api.RulingChecksUnreadable,
                       match="counter cannot be read"):
        api.ruling_checks(str(tmp_path))


def test_a_counter_from_a_newer_daimon_says_so(tmp_path):
    _arm(tmp_path)
    _counter_path().parent.mkdir(parents=True, exist_ok=True)
    _counter_path().write_text(json.dumps({"v": 2}))
    with pytest.raises(api.RulingChecksUnreadable, match="newer daimon"):
        api.ruling_checks(str(tmp_path))


def test_the_three_outcomes_of_the_counter_read(tmp_path):
    assert checks.read_totals(_counter_path()) is None
    rid = "r-0123456789ab"
    _fold_once(rid)
    totals = checks.read_totals(_counter_path())
    assert totals.keys[(rid, CC)]["fired"] > 0 and totals.since == _stamp(0)
    _counter_path().write_text("{")
    with pytest.raises(ValueError):
        checks.read_totals(_counter_path())


def test_the_cli_verb_never_reads_the_counter(tmp_path, capsys):
    rid = _arm(tmp_path)
    _write_log(_row(ruling_id=rid, outcome="clean"))
    argv = ["ruling", "checks", "--project", str(tmp_path), "--json"]
    assert cli.main(argv) == 0
    clean = capsys.readouterr().out
    _counter_path().write_text("{not json")
    assert cli.main(argv) == 0
    assert capsys.readouterr().out == clean
    assert "since_fired" not in clean and "counted_since" not in clean


# ---- C8: the words ---------------------------------------------------------


_SITE = Path(__file__).parents[2] / "website"
_DOCS = [_SITE / "docs/reference/python-api.md",
         _SITE / "i18n/es/docusaurus-plugin-content-docs/current/"
                 "reference/python-api.md"]


def _sections():
    doc = api.__doc__
    part = doc[doc.index("Ruling checks (`ruling_checks`)"):]
    yield "api", part[:part.index("\n\nHandoff ")]
    for path in _DOCS:
        text = path.read_text(encoding="utf-8")
        text = text[text.index("`api.ruling_checks("):]
        yield path.parts[-6], text[:text.index("\n## ")]
    for named in (checks_read, checks_read.RulingCheckRow,
                  checks_read.RulingChecks, checks_read.read):
        yield named.__name__, named.__doc__


def test_no_count_is_called_a_lifetime_or_a_total():
    for where, text in _sections():
        for word in ("lifetime", "total", "histórico"):
            # The counter's file and reader are identifiers, not a label for
            # a count.
            prose = text.lower().replace("checks-totals", "").replace(
                "read_totals", "")
            assert word not in prose, (where, word)


def test_every_text_names_the_since_fields():
    for where, text in _sections():
        if where in ("RulingCheckRow", "daimon_briefing.checks_read", "read"):
            continue
        if where == "RulingChecks":
            assert "counted_since" in text and "since_complete" in text
            continue
        for word in ("since_fired", "counted_since", "since_complete"):
            assert word in text, (where, word)


# ---- a counter with no room left -------------------------------------------


@pytest.mark.parametrize("keys, spilled, complete", [
    (checks_runtime.COUNTER_MAX_KEYS, 1, False),
    (checks_runtime.COUNTER_MAX_KEYS, 0, True),
    # With slots free, only rows that are not ruling-shaped reach overflow.
    (3, 1, True),
], ids=["full-and-spilled", "full", "junk-with-room"])
def test_a_full_counter_that_spilled_reads_incomplete(
        tmp_path, keys, spilled, complete):
    _arm(tmp_path)
    counter = checks_runtime._counter_empty()
    counter["keys"] = {"r-%012x|claude-code" % i: checks_runtime.empty_fold()
                       for i in range(keys)}
    counter["overflow"]["fired"] = spilled
    _counter_path().parent.mkdir(parents=True, exist_ok=True)
    _counter_path().write_text(json.dumps(counter))
    assert api.ruling_checks(str(tmp_path)).since_complete is complete
