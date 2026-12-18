"""The status family lives in `render.status`; `render.render_status` only
dispatches on the single `supports_rich` gate (#1587 stage 3b)."""
from daimon_briefing import render
from daimon_briefing.render import status as render_status

_MOVED = (
    "_plain_status", "_rich_status", "_outstanding_lines", "_ledger_lines",
    "_peers_lines", "_requests_line", "_store_line", "_failure_cause",
    "_ledger_window_lines", "_migrated_lines", "_checks_status_line",
)


def test_the_status_family_is_defined_in_render_status():
    for name in _MOVED:
        assert getattr(render_status, name).__module__ == \
            "daimon_briefing.render.status", name


def test_the_moved_names_are_not_left_behind_in_render():
    for name in _MOVED:
        assert not hasattr(render, name), name


def test_the_dispatcher_stays_in_render_and_asks_the_gate_there(monkeypatch):
    calls = []
    monkeypatch.setattr(render_status, "_plain_status", lambda d: calls.append("p"))
    monkeypatch.setattr(render_status, "_rich_status", lambda d: calls.append("r"))
    assert render.render_status.__module__ == "daimon_briefing.render"
    monkeypatch.setattr(render, "supports_rich", lambda: True)
    render.render_status({})
    monkeypatch.setattr(render, "supports_rich", lambda: False)
    render.render_status({})
    assert calls == ["r", "p"]


def test_the_heal_printers_stay_in_render():
    for name in ("render_heal", "render_heal_all", "render_heal_summary",
                 "render_heal_busy"):
        assert getattr(render, name).__module__ == "daimon_briefing.render"
