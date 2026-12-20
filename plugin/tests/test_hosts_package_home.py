"""The host config writers live in `daimon_briefing.hosts` (#1587 stage 1).

All nine modules are internal (tier T2): nobody outside this repo imports
them, so the old top-level paths are gone and leave no alias behind. A stale
`from daimon_briefing import skill_install` must fail loudly at import.
"""

import importlib

import pytest

HOSTS = ("codex_hooks", "kimi_hooks", "antigravity_hooks", "host_detect",
         "host_mcp_caps", "host_caps", "skill_install", "skill_content", "skill_targets", "hooks")


@pytest.mark.parametrize("name", HOSTS)
def test_module_imports_from_hosts(name):
    mod = importlib.import_module(f"daimon_briefing.hosts.{name}")
    assert mod.__name__ == f"daimon_briefing.hosts.{name}"


@pytest.mark.parametrize("name", HOSTS)
def test_old_top_level_path_is_gone(name):
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(f"daimon_briefing.{name}")


def test_bundled_skills_still_resolve():
    from daimon_briefing.hosts import skill_install

    assert skill_install._BUNDLED_DIR.is_dir()
    assert skill_install._BUNDLED_DIR.parent.name == "daimon_briefing"
    assert any(skill_install._BUNDLED_DIR.iterdir())
