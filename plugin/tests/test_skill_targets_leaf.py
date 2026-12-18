"""Host detection sits below skill install (#1587 stage 1).

`host_detect` decides which hosts a machine runs and whether daimon is already
installed there; `skill_install` writes skills and asks detection who serves a
host. The shared data (`HOSTS`, `installed_marker`) lives in `skill_targets`,
which imports neither, so the two never import each other.
"""

import ast
from pathlib import Path

import daimon_briefing

PKG = Path(daimon_briefing.__file__).parent


def _imported_names(path: Path) -> set:
    """Every module name an import in the file can reach, at any depth."""
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[-1] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                names.add(node.module.split(".")[-1])
            names |= {a.name for a in node.names}
    return names


def test_host_detect_does_not_import_skill_install():
    assert "skill_install" not in _imported_names(PKG / "hosts" / "host_detect.py")


def test_skill_targets_is_a_leaf_over_detection_and_install():
    reached = _imported_names(PKG / "hosts" / "skill_targets.py")
    assert not reached & {"host_detect", "skill_install", "skill_content"}


def test_the_targets_are_defined_once():
    from daimon_briefing.hosts import skill_install, skill_targets

    for name in ("HOSTS", "HostSpec", "BUNDLED_SKILLS", "installed_marker"):
        assert hasattr(skill_targets, name)
        assert not hasattr(skill_install, name), f"alias left: {name}"
