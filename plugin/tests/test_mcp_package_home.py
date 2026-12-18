"""The MCP server and its tool handlers live in `daimon_briefing.mcp` (#1587 stage 2).

Both modules are internal (tier T2): nobody outside this repo imports them, so
the old top-level paths are gone and leave no alias behind. A stale
`from daimon_briefing import mcp_server` must fail loudly at import.
"""

import importlib

import pytest

MOVED = {"mcp_server": "server", "mcp_tools": "tools"}


@pytest.mark.parametrize("new", sorted(MOVED.values()))
def test_module_imports_from_mcp(new):
    mod = importlib.import_module(f"daimon_briefing.mcp.{new}")
    assert mod.__name__ == f"daimon_briefing.mcp.{new}"


@pytest.mark.parametrize("old", sorted(MOVED))
def test_old_top_level_path_is_gone(old):
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(f"daimon_briefing.{old}")

