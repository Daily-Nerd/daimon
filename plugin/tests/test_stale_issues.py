"""scripts/stale_issues.py: an open issue must change state within the window (#1447).

Records are fed in directly: no GitHub, no gh, no rg.
"""

import io
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

_SCRIPTS_DIR = Path(__file__).parents[2] / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import stale_issues as si  # noqa: E402

NOW = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)


def _rec(number: int, updated: str, title: str = "t") -> dict:
    return {"number": number, "title": title, "updatedAt": updated}


def test_exactly_sixty_days_old_is_not_stale():
    assert si.stale_issues([_rec(1, "2026-10-02T12:00:00Z")], NOW) == []


def test_one_second_past_sixty_days_is_stale():
    found = si.stale_issues([_rec(1, "2026-10-02T11:59:59Z")], NOW)
    assert [i.number for i in found] == [1]


def test_recent_issue_is_not_stale():
    assert si.stale_issues([_rec(1, "2026-11-30T00:00:00Z")], NOW) == []


def test_threshold_is_configurable():
    recs = [_rec(1, "2026-11-01T00:00:00Z")]
    assert si.stale_issues(recs, NOW, days=60) == []
    assert [i.number for i in si.stale_issues(recs, NOW, days=10)] == [1]


def test_stale_issues_sorted_oldest_first():
    recs = [
        _rec(3, "2026-08-01T00:00:00Z"),
        _rec(1, "2026-05-01T00:00:00Z"),
        _rec(2, "2026-06-01T00:00:00Z"),
    ]
    assert [i.number for i in si.stale_issues(recs, NOW)] == [1, 2, 3]


def test_format_line():
    issue = si.stale_issues([_rec(406, "2026-09-18T08:30:00Z", "bi-temporal")], NOW)[0]
    assert si.format_issue(issue) == "#406  last change 2026-09-18  bi-temporal"


def test_main_exits_1_and_lists_when_stale(capsys):
    data = json.dumps(
        [_rec(7, "2026-01-05T00:00:00Z", "old"), _rec(8, "2026-11-30T00:00:00Z")]
    )
    assert si.main([], now=NOW, stdin=io.StringIO(data)) == 1
    out = capsys.readouterr().out
    assert "#7  last change 2026-01-05  old" in out
    assert "#8" not in out


def test_main_exits_0_when_none_stale(capsys):
    data = json.dumps([_rec(8, "2026-11-30T00:00:00Z")])
    assert si.main([], now=NOW, stdin=io.StringIO(data)) == 0
    assert "#8" not in capsys.readouterr().out


def test_main_days_flag(capsys):
    data = json.dumps([_rec(8, "2026-11-01T00:00:00Z")])
    assert si.main(["--days", "10"], now=NOW, stdin=io.StringIO(data)) == 1


@pytest.mark.parametrize("bad", ["not json", '{"a": 1}', '[{"number": 1}]'])
def test_main_exits_2_on_unusable_input(bad, capsys):
    assert si.main([], now=NOW, stdin=io.StringIO(bad)) == 2
    assert "stale_issues:" in capsys.readouterr().err


def test_main_exits_2_when_list_may_be_truncated(capsys):
    recs = [_rec(n, "2026-11-30T00:00:00Z") for n in range(si.LIMIT)]
    assert si.main([], now=NOW, stdin=io.StringIO(json.dumps(recs))) == 2
    assert "truncated" in capsys.readouterr().err


def test_main_accepts_one_record_under_the_limit():
    recs = [_rec(n, "2026-11-30T00:00:00Z") for n in range(si.LIMIT - 1)]
    assert si.main([], now=NOW, stdin=io.StringIO(json.dumps(recs))) == 0
