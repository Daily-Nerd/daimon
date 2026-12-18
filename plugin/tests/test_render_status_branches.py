"""Status and verb lines that only print when their input is present.

Each test feeds one optional field and checks the line it should produce, so
a moved or reworded branch cannot go silent without a failure.
"""

import pytest

from daimon_briefing import render
from tests.test_render import _identity_status_data

IDENT = {"cwd": "/a/b", "git_root": "/a", "slug": "-a"}
FRESH = {"ok": True, "verdict": "✓ fresh", "warnings": []}


def test_a_hung_healable_session_points_at_heal():
    lines = render.status._outstanding_lines([{
        "sid": "S1", "age_str": "3h", "kind": "hung", "class": "healable"}])
    assert len(lines) == 1
    assert "S1" in lines[0] and "3h" in lines[0] and "daimon heal" in lines[0]


def test_rich_status_prints_the_optional_failure_lines(capsys):
    pytest.importorskip("rich")
    data = _identity_status_data(IDENT, FRESH)
    data.update({
        "crash": {"age": "2m", "last_line": "ValueError: boom",
                  "path": "/logs/crash.log"},
        "recall_error": {"age": "5m", "last_line": "recall failed"},
        "skipped_recent": 3,
        "rescue_posture": "none", "rescue_window_errors": 1,
    })
    render.status._rich_status(data)
    out = capsys.readouterr().out
    assert "last serialize crash:" in out and "ValueError: boom" in out
    assert "/logs/crash.log" in out
    assert "last recall error:" in out and "recall failed" in out
    assert "too short to serialize" in out and "3" in out
    assert "no rescue path" in out


def test_rich_status_stays_quiet_without_the_optional_fields(capsys):
    pytest.importorskip("rich")
    render.status._rich_status(_identity_status_data(IDENT, FRESH))
    out = capsys.readouterr().out
    assert "last serialize crash:" not in out
    assert "last recall error:" not in out
    assert "no rescue path" not in out


def test_relations_list_counts_withheld_edges(capsys):
    render.render_relations_list([], {}, 2)
    out = capsys.readouterr().out
    assert "no relations for this project" in out
    assert "2 edge(s) withheld" in out
