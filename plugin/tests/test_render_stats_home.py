"""The stats family lives in `render.stats`; `render.render_stats` only
dispatches on the single `supports_rich` gate (#1582)."""
from daimon_briefing import render
from daimon_briefing.render import stats as render_stats


def test_the_two_stats_renderers_are_defined_in_render_stats():
    assert render_stats._plain_stats.__module__ == "daimon_briefing.render.stats"
    assert render_stats._rich_stats.__module__ == "daimon_briefing.render.stats"


def test_the_dispatcher_stays_in_render_and_asks_the_gate_there(monkeypatch):
    calls = []
    monkeypatch.setattr(render_stats, "_plain_stats", lambda d: calls.append("p"))
    monkeypatch.setattr(render_stats, "_rich_stats", lambda d: calls.append("r"))
    assert render.render_stats.__module__ == "daimon_briefing.render"
    monkeypatch.setattr(render, "supports_rich", lambda: True)
    render.render_stats({})
    monkeypatch.setattr(render, "supports_rich", lambda: False)
    render.render_stats({})
    assert calls == ["r", "p"]
