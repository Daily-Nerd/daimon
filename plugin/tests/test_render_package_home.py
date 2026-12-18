"""The human and rich renderers live in `daimon_briefing.render` (#1587 stage 3a).

`render/__init__.py` is the old `render.py` (so `from daimon_briefing import
render` and every `render.X` patch site keep working) and `render/stats.py` is
the old `render_stats.py`. Both are internal (tier T2): the old
`render_stats` path is gone and leaves no alias behind. A stale
`from daimon_briefing import render_stats` must fail loudly at import.
"""

import importlib

import pytest

from daimon_briefing import cli, render


def test_stats_module_imports_from_render():
    mod = importlib.import_module("daimon_briefing.render.stats")
    assert mod.__name__ == "daimon_briefing.render.stats"


def test_old_render_stats_path_is_gone():
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("daimon_briefing.render_stats")


def test_the_gate_and_entry_points_stay_defined_in_the_package_init():
    for name in ("supports_rich", "_isatty", "render_brief"):
        assert getattr(render, name).__module__ == "daimon_briefing.render"


def test_the_cli_render_seam_is_the_same_object():
    assert cli.render is render
