"""The verb renderers live in `render.verbs` and `render` re-exports the same
objects; the gate and the shared line printer stay defined in `render`, and the
forwarders in `render.verbs` look them up at call time (#1587 stage 3c)."""
from daimon_briefing import render
from daimon_briefing.render import verbs as render_verbs

_PUBLIC = (
    "render_skill_list", "render_skill_lines", "render_projects",
    "render_recall_lines", "render_history_lines", "render_hooks_list",
    "render_hooks_install", "render_hooks_status", "render_install_summary",
    "render_privacy_audit", "render_relations_list", "render_relation",
    "render_skill_status",
)


def test_the_verb_renderers_are_defined_in_render_verbs():
    for name in _PUBLIC:
        assert getattr(render_verbs, name).__module__ == \
            "daimon_briefing.render.verbs", name


def test_render_re_exports_the_same_objects():
    for name in _PUBLIC:
        assert getattr(render, name) is getattr(render_verbs, name), name


def test_the_gate_and_the_line_printer_stay_defined_in_render():
    assert render.supports_rich.__module__ == "daimon_briefing.render"
    assert render._render_lines.__module__ == "daimon_briefing.render"


def test_a_patch_on_the_render_gate_reaches_the_moved_code(monkeypatch, capsys):
    monkeypatch.setattr(render, "supports_rich", lambda: False)
    render.render_skill_lines(["a line"], footer=["a footer"])
    assert capsys.readouterr().out == "a line\n\na footer\n"
    seen = []
    monkeypatch.setattr(render, "_render_lines",
                        lambda lines, footer=None: seen.append((lines, footer)))
    render.render_skill_lines(["x"])
    assert seen == [(["x"], None)]
