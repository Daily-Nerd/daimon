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
                 "active_rulings", "rulings_read", "owed_panel_lines"):
        obj = getattr(briefing, name)
        assert obj.__module__ == "daimon_briefing.briefing", name
    for name in ("SECTION_ORDER", "_REQUEST_PANEL_HEADER", "_OWED_PANEL_HEADER",
                 "_VERDICT_PANEL_HEADER", "_OVERDUE_PANEL_HEADER"):
        assert hasattr(briefing, name), name
