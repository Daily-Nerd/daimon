"""The briefing composer lives in `daimon_briefing.briefing` (#1587 stage 6).

`briefing/__init__.py` is the old `briefing.py`, moved with git mv and not
split. `from daimon_briefing import briefing` and every `briefing.X` name,
private ones that tests patch included, still resolve to a definition in that
file, so a patch keeps landing where the name is defined.
"""

import importlib
from pathlib import Path

from daimon_briefing import briefing


def test_briefing_is_a_package_whose_init_is_the_old_module():
    mod = importlib.import_module("daimon_briefing.briefing")
    assert mod is briefing
    assert Path(mod.__file__).as_posix().endswith("daimon_briefing/briefing/__init__.py")
    assert mod.__name__ == "daimon_briefing.briefing"


def test_the_old_flat_file_is_gone():
    pkg = Path(briefing.__file__).parent.parent
    assert not (pkg / "briefing.py").exists()


def test_the_pinned_names_stay_defined_in_the_package_init():
    for name in ("build", "prepare", "compose", "render", "machine_brief",
                 "handoff_block"):
        obj = getattr(briefing, name)
        assert obj.__module__ == "daimon_briefing.briefing", name
    for name in ("SECTION_ORDER", "_REQUEST_PANEL_HEADER", "_OWED_PANEL_HEADER",
                 "_VERDICT_PANEL_HEADER", "_OVERDUE_PANEL_HEADER"):
        assert hasattr(briefing, name), name


def test_the_rulings_read_lives_in_briefing_rulings_and_is_re_exported_as_the_same_objects():
    from daimon_briefing.briefing import rulings

    for name in ("RulingsRead", "rulings_read", "active_rulings", "ruling_lines"):
        home = getattr(rulings, name)
        assert home.__module__ == "daimon_briefing.briefing.rulings", name
        assert getattr(briefing, name) is home, name
    assert "briefing/rulings.py" in Path(rulings.__file__).as_posix()


def test_the_rulings_module_never_imports_its_parent_package():
    import ast

    from daimon_briefing.briefing import rulings

    tree = ast.parse(Path(rulings.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        # `from . import x` / `from .x import y` reach the parent package or a
        # sibling of it; `from .. import briefing` reaches the parent itself.
        assert node.level != 1, node.lineno
        if node.level == 2:
            assert "briefing" not in {a.name for a in node.names}, node.lineno


PANEL_NAMES = (
    "Card", "PanelBlock", "Furniture", "Printed",
    "request_panel", "request_panel_lines", "owed_panel", "owed_panel_lines",
    "verdict_panel", "verdict_panel_lines", "overdue_panel",
    "overdue_panel_lines", "drop_repeated_notes", "_truncate_request_ask",
)
PANEL_VALUES = (
    "_REQUEST_PANEL_HEADER", "_OWED_PANEL_HEADER", "_VERDICT_PANEL_HEADER",
    "_OVERDUE_PANEL_HEADER", "_REQUEST_ASK_CHARS",
)


def test_the_panels_live_in_briefing_panels_and_are_re_exported_as_the_same_objects():
    from daimon_briefing.briefing import panels

    for name in PANEL_NAMES:
        home = getattr(panels, name)
        assert home.__module__ == "daimon_briefing.briefing.panels", name
        assert getattr(briefing, name) is home, name
    for name in PANEL_VALUES:
        assert getattr(briefing, name) is getattr(panels, name), name
    assert "briefing/panels.py" in Path(panels.__file__).as_posix()


def test_the_panels_module_never_imports_its_parent_package():
    import ast

    from daimon_briefing.briefing import panels

    parent = "daimon_briefing.briefing"
    tree = ast.parse(Path(panels.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name != parent, node.lineno
        if not isinstance(node, ast.ImportFrom):
            continue
        assert node.level != 1, node.lineno
        names = {a.name for a in node.names}
        if node.level == 2:
            assert "briefing" not in names, node.lineno
            assert (node.module or "").split(".")[0] != "briefing", node.lineno
        if node.level == 0:
            assert node.module != parent, node.lineno
            assert not (node.module == "daimon_briefing"
                        and "briefing" in names), node.lineno
