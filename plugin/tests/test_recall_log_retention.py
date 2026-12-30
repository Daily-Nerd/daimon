"""Age retention for the recall delivery log: `record()` trims what it owns.

Every test runs against a temp DAIMON_LOG_DIR. Most lower TRIM_FLOOR_BYTES so a
small file can exercise the trim; the floor and gate tests use real values."""
import json
import threading
from datetime import datetime, timedelta, timezone

import pytest

from daimon_briefing import cli, jsonl, recall_telemetry as rt

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)


def _stamp(days_ago, now=NOW):
    return (now - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _row(days_ago, tag="x", now=NOW, pad=120):
    return json.dumps({"at": _stamp(days_ago, now), "surface": "recall-inject",
                       "item_id": f"o-{tag}-{days_ago}", "pad": "p" * pad},
                      separators=(",", ":"))


@pytest.fixture
def log(tmp_path, monkeypatch):
    logs = tmp_path / "logs"
    logs.mkdir()
    monkeypatch.setenv("DAIMON_LOG_DIR", str(logs))
    return logs / "recall-delivery.jsonl"


@pytest.fixture
def low_floor(monkeypatch):
    monkeypatch.setattr(rt, "TRIM_FLOOR_BYTES", 0)


def _rec(now=NOW):
    rt.record([{"item_id": "o-new", "match_score": 0.5}], query_terms=["a"],
              surface="recall-inject", now=now)


def _lines(path):
    return path.read_text(encoding="utf-8").splitlines()


def _fresh_filler(count=400):
    # Over 64 KiB of recent rows so the posture tail sees only valid rows and
    # head-side junk never degrades the ledger.
    return [_row(1 + i % 5, tag=f"f{i}") for i in range(count)]


def test_retention_covers_the_stats_window():
    assert rt.RETENTION_DAYS >= rt.WINDOW_DAYS
    assert (rt.RETENTION_DAYS, rt.RETENTION_SLACK_DAYS) == (90, 14)
    assert rt.TRIM_FLOOR_BYTES == 1 << 20


# C1
def test_trim_drops_only_aged_rows_and_keeps_the_rest_verbatim(log, low_floor):
    junk = "not json at all"
    unstamped = json.dumps({"surface": "recall-inject", "item_id": "o-nots"})
    old = [_row(d, "old") for d in (200, 150, 120, 91)]
    keep = [_row(d, "keep") for d in (89, 60, 30)]
    body = [junk, unstamped] + old + keep + _fresh_filler()
    log.write_text("\n".join(body) + "\n", encoding="utf-8")
    _rec()
    out = _lines(log)
    assert out[:2] == [junk, unstamped]
    assert out[2:2 + len(keep)] == keep
    assert out[2 + len(keep):-1] == _fresh_filler()
    assert json.loads(out[-1])["item_id"] == "o-new"
    assert not any("-old-" in line for line in out)
    assert len(out) == len(body) - len(old) + 1


def test_a_row_inside_the_slack_is_not_trimmed_until_the_head_ages_out(
        log, low_floor):
    body = [_row(100, "slack")] + _fresh_filler()
    log.write_text("\n".join(body) + "\n", encoding="utf-8")
    before = log.read_bytes()
    _rec()
    assert log.read_bytes().startswith(before)


# C2
def _failing_os(fail):
    import os as real

    class Proxy:
        def __getattr__(self, name):
            return getattr(real, name)

        def replace(self, src, dst):
            if fail == "replace":
                raise OSError("injected replace failure")
            return real.replace(src, dst)
    return Proxy()


def test_a_failed_swap_leaves_the_old_file_and_no_stage_file(
        log, low_floor, monkeypatch):
    body = [_row(200, "old")] + _fresh_filler()
    log.write_text("\n".join(body) + "\n", encoding="utf-8")
    monkeypatch.setattr(jsonl, "os", _failing_os("replace"))
    _rec()
    monkeypatch.undo()
    out = _lines(log)
    assert out[:len(body)] == body
    assert json.loads(out[-1])["item_id"] == "o-new"
    assert not list(log.parent.glob("*.tmp"))


def test_a_failed_stage_write_leaves_the_old_file(log, low_floor, monkeypatch):
    body = [_row(200, "old")] + _fresh_filler()
    log.write_text("\n".join(body) + "\n", encoding="utf-8")
    # A directory squatting on the stage name makes the stage write fail.
    squat = log.parent / f"{log.name}.1.squat.tmp"
    squat.mkdir()
    monkeypatch.setattr(jsonl, "stage_path", lambda path: squat)
    _rec()
    assert _lines(log)[:len(body)] == body
    assert json.loads(_lines(log)[-1])["item_id"] == "o-new"


# C3
def _forbid(monkeypatch):
    """The append judges a bounded tail; a whole-file read or a rewrite on
    the hot path is the failure."""
    real = jsonl.read

    def read(path, **kw):
        if kw.get("tail_bytes") is None:
            raise AssertionError("full parse on the hot path")
        return real(path, **kw)

    def nope(*a, **k):
        raise AssertionError("rewrite on the hot path")
    monkeypatch.setattr(jsonl, "read", read)
    monkeypatch.setattr(jsonl, "rewrite", nope)


def test_a_small_log_costs_no_parse(log, monkeypatch):
    log.write_text(_row(500, "old") + "\n", encoding="utf-8")
    _forbid(monkeypatch)
    _rec()
    assert "o-old-500" in log.read_text()


def test_an_over_floor_log_with_a_fresh_head_costs_no_parse(log, monkeypatch):
    monkeypatch.setattr(rt, "TRIM_FLOOR_BYTES", 2048)
    log.write_text("\n".join(_fresh_filler(60)) + "\n", encoding="utf-8")
    assert log.stat().st_size > 2048
    _forbid(monkeypatch)
    _rec()


@pytest.mark.parametrize("head", [
    ["garbage line"] * 400,
    [json.dumps({"surface": "recall-inject", "item_id": f"o-{i}"})
     for i in range(100)],
])
def test_an_unjudgeable_head_is_never_trimmed(log, low_floor, head):
    body = head + [_row(300, "old")] + _fresh_filler()
    log.write_text("\n".join(body) + "\n", encoding="utf-8")
    _rec()
    assert _lines(log)[:len(body)] == body


def test_a_head_line_longer_than_the_chunk_is_not_judged(log, low_floor):
    huge = json.dumps({"at": _stamp(300), "blob": "z" * 6000})
    log.write_text(huge + "\n" + "\n".join(_fresh_filler()) + "\n",
                   encoding="utf-8")
    _rec()
    assert _lines(log)[0] == huge


# C6
def _daily(days):
    # Wide rows, so the file passes the 64 KiB posture tail on its own and
    # every stamped row counts in the 50% guard.
    return [_row(d, "d", pad=700) for d in range(days, 0, -1)]


@pytest.mark.parametrize("jump,expect", [(0, "trimmed"), (30, "bounded"),
                                         (60, "skipped"), (120, "limit")])
def test_a_forward_clock_jump_cannot_drop_over_half_the_log(
        log, low_floor, jump, expect):
    body = _daily(110)
    log.write_text("\n".join(body) + "\n", encoding="utf-8")
    _rec(NOW + timedelta(days=jump))
    out = _lines(log)
    stamped_before = len(body)
    kept_old = [line for line in out if "-d-" in line]
    if expect == "skipped":
        assert out[:len(body)] == body
    elif expect == "limit":
        # Documented limit: a jump of RETENTION_DAYS or more looks like an
        # idle machine, so the trim is allowed and drops all the aged rows.
        assert len(out) < stamped_before / 2
    else:
        assert len(out) >= stamped_before / 2
        assert len(kept_old) < 110
    assert json.loads(out[-1])["item_id"] == "o-new"


def test_a_stale_file_trims_past_the_guard(log, low_floor):
    body = [_row(d, "idle") for d in range(400, 150, -10)]
    log.write_text("\n".join(body) + "\n", encoding="utf-8")
    _rec()
    out = _lines(log)
    assert len(out) == 1 and json.loads(out[0])["item_id"] == "o-new"


# C7
def test_an_append_landing_during_the_rewrite_is_the_only_loss(log, low_floor,
                                                                monkeypatch):
    body = [_row(200, "old")] + _fresh_filler()
    log.write_text("\n".join(body) + "\n", encoding="utf-8")
    real = jsonl.rewrite
    landed = []

    def racing(path, transform, **kw):
        def wrapped(line, row):
            if not landed:
                landed.append(1)
                with path.open("a", encoding="utf-8") as handle:
                    handle.write(_row(0, "race") + "\n")
            return transform(line, row)
        return real(path, wrapped, **kw)

    monkeypatch.setattr(jsonl, "rewrite", racing)
    _rec()
    out = _lines(log)
    assert all(json.loads(line) for line in out)
    assert not any("-race-" in line for line in out)
    assert len(out) == len(body)  # old row gone, new row in, racer lost


def test_threads_racing_a_trim_always_leave_a_parseable_log(log, low_floor):
    body = [_row(d, "old") for d in (300, 200, 150)] + _fresh_filler()
    log.write_text("\n".join(body) + "\n", encoding="utf-8")
    threads = [threading.Thread(target=lambda: [_rec() for _ in range(4)])
               for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # Read as every reader does: an unlocked append may leave a blank line.
    read = jsonl.read(log)
    assert read.health is jsonl.Health.OK
    out = jsonl.split_rows(log.read_text(encoding="utf-8"))
    assert all(json.loads(line) for line in out)
    assert not any("-old-" in line for line in out)
    assert 1 <= sum("o-new" in line for line in out) <= 24
    assert not list(log.parent.glob("*.tmp"))


def test_an_append_that_saw_a_half_written_row_leaves_only_a_blank_line(
        log, monkeypatch):
    """The log is appended without a lock. On Linux an appender can look at
    the tail while another process's row is partly written, take it for torn
    and start its own bytes with a newline. The other row is whole by then, so
    the result is one blank line, which is not a row and not damage."""
    log.write_text(_row(1, "a") + "\n", encoding="utf-8")
    monkeypatch.setattr(jsonl, "_unterminated", lambda path: True)
    _rec()
    text = log.read_text(encoding="utf-8")
    assert text.count("\n\n") == 1
    read = jsonl.read(log)
    assert read.health is jsonl.Health.OK
    assert (read.torn, read.split, read.garbage) == (0, 0, 0)
    assert [row["item_id"] for row in read.rows] == [
        json.loads(line)["item_id"] for line in text.split("\n") if line]
    assert len(read.rows) == 2


# C8
def test_no_trim_when_the_ledger_posture_is_not_proceed(
        log, low_floor, monkeypatch):
    body = [_row(200, "old")] + _fresh_filler()
    log.write_text("\n".join(body) + "\n", encoding="utf-8")
    real = jsonl.lazy_posture
    calls = []

    def lazy(path, writer, *a, **kw):
        calls.append(1)
        if len(calls) == 1:
            return real(path, writer, *a, **kw)
        return lambda: jsonl.Posture(jsonl.Health.DEGRADED, "", 0,
                                     jsonl.WritePosture.SKIP)

    monkeypatch.setattr(jsonl, "lazy_posture", lazy)
    _rec()
    assert len(calls) == 2
    assert _lines(log)[:len(body)] == body


def test_the_stage_file_shape_is_declared():
    from daimon_briefing import surfaces
    row = surfaces.match("logs/recall-delivery.jsonl.4242.tmp")
    assert row is not None and row.plaintext is False
    assert surfaces.match("logs/recall-delivery.jsonl.bak.tmp") is None


# C4 / C5
def _stats_json(capsys):
    assert cli.main(["stats", "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def test_stats_json_pins_the_recall_keys_and_appends_the_since_key(
        log, capsys):
    log.write_text("\n".join([_row(40, "a"), _row(3, "b")]) + "\n",
                   encoding="utf-8")
    data = _stats_json(capsys)
    assert list(data["recall"]) == ["window_days", "lifetime", "window"]
    keys = list(data)
    assert keys[-2:] == ["roles", "recall_log_since"]
    assert data["recall_log_since"] == _stamp(40)


def test_stats_json_since_is_empty_without_a_valid_stamp(log, capsys):
    log.write_text("junk\n" + json.dumps({"surface": "x"}) + "\n",
                   encoding="utf-8")
    assert _stats_json(capsys)["recall_log_since"] == ""


def test_the_plain_stats_line_names_where_the_log_starts(log, capsys):
    log.write_text(_row(2, "a") + "\n", encoding="utf-8")
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert f"recall delivery (last 7d, log since {_stamp(2)[:10]}):" in out


def test_log_since_is_the_minimum_even_out_of_order(log):
    log.write_text("\n".join([_row(3), _row(50), _row(9)]) + "\n",
                   encoding="utf-8")
    assert rt.log_since() == _stamp(50)


# C9
def test_the_log_row_privacy_contract_is_unchanged():
    from daimon_briefing import surfaces
    row = surfaces.match("logs/recall-delivery.jsonl")
    assert (row.plaintext, row.delete, row.walker) == (
        False, "exempt-no-plaintext", "none")
