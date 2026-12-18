"""#1495: one daimon home root that every store derives from.

`daimon_home.root()` is the only place that knows where daimon's home is.
These tests pin the resolver itself: its precedence, its refusal of a
relative root, and that its three copies (package, packaged hooks, hook/) are
byte-identical. Which accessors derive from it is pinned further down.
"""
import sys
from pathlib import Path

import pytest

from daimon_briefing import daimon_home

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
from sync_hooks import SYNC_PAIRS  # noqa: E402


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("DAIMON_HOME", raising=False)
    return home


# ---- the resolver ----


def test_unset_root_is_the_old_default(fake_home):
    assert daimon_home.root() == fake_home / ".daimon"


def test_empty_root_is_unset(fake_home, monkeypatch):
    monkeypatch.setenv("DAIMON_HOME", "")
    assert daimon_home.root() == fake_home / ".daimon"


def test_the_root_moves_when_daimon_home_is_set(fake_home, tmp_path, monkeypatch):
    monkeypatch.setenv("DAIMON_HOME", str(tmp_path / "work"))
    assert daimon_home.root() == tmp_path / "work"


def test_a_tilde_root_expands(fake_home, monkeypatch):
    monkeypatch.setenv("DAIMON_HOME", "~/instances/work")
    assert daimon_home.root() == fake_home / "instances" / "work"


def test_sub_is_the_root_joined_with_the_name(fake_home, tmp_path, monkeypatch):
    assert daimon_home.sub("logs") == fake_home / ".daimon" / "logs"
    monkeypatch.setenv("DAIMON_HOME", str(tmp_path / "work"))
    assert daimon_home.sub("logs") == tmp_path / "work" / "logs"


def test_the_root_is_resolved_per_call_not_at_import(fake_home, tmp_path,
                                                     monkeypatch):
    first = daimon_home.root()
    monkeypatch.setenv("DAIMON_HOME", str(tmp_path / "later"))
    assert daimon_home.root() != first


@pytest.mark.parametrize("raw", ["relative/dir", ".", "..", "work"])
def test_a_relative_root_is_refused_loudly(fake_home, monkeypatch, raw):
    monkeypatch.setenv("DAIMON_HOME", raw)
    with pytest.raises(daimon_home.DaimonHomeError) as err:
        daimon_home.root()
    assert "DAIMON_HOME" in str(err.value)
    assert raw in str(err.value)
    with pytest.raises(daimon_home.DaimonHomeError):
        daimon_home.sub("logs")


def test_the_root_is_read_from_the_process_env_only(fake_home, tmp_path,
                                                    monkeypatch):
    # The env file lives UNDER the root, so a DAIMON_HOME written in it would
    # be circular. Point the env file somewhere that names a root: it is
    # ignored.
    env_file = tmp_path / "env"
    env_file.write_text(f"DAIMON_HOME={tmp_path / 'from-file'}\n")
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    assert daimon_home.root() == fake_home / ".daimon"


# ---- the copies ----


def test_the_module_is_stdlib_only():
    import ast
    tree = ast.parse(Path(daimon_home.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "a relative import cannot run standalone"
            imported.add((node.module or "").split(".")[0])
    assert imported <= set(sys.stdlib_module_names)


def test_the_module_is_shipped_beside_the_hooks_by_the_sync_mechanism():
    dests = {dst for src, dst in SYNC_PAIRS
             if src == "plugin/daimon_briefing/daimon_home.py"}
    assert dests == {"plugin/daimon_briefing/_hooks/daimon_home.py",
                     "hook/daimon_home.py"}


@pytest.mark.parametrize("rel", [
    "plugin/daimon_briefing/_hooks/daimon_home.py", "hook/daimon_home.py"])
def test_the_copies_are_byte_identical(rel):
    assert (REPO / rel).read_bytes() == Path(daimon_home.__file__).read_bytes()


# ---- every installer ships the resolver beside the library that loads it ----


@pytest.mark.parametrize("manager,hooks_dir", [
    ("daimon-hooks.py", ".claude/hooks"), ("codex-hooks.py", ".codex/hooks"),
    ("gemini-hooks.py", ".gemini/hooks")])
def test_a_standalone_manager_installs_the_resolver(tmp_path, manager,
                                                    hooks_dir):
    import os
    import subprocess
    env = {**os.environ, "HOME": str(tmp_path)}
    env.pop("DAIMON_HOME", None)
    proc = subprocess.run(
        [sys.executable, str(REPO / "hook" / manager), "install"],
        capture_output=True, text=True, env=env, timeout=60)
    assert proc.returncode == 0, proc.stderr
    installed = tmp_path / hooks_dir / "daimon_home.py"
    assert installed.read_bytes() == Path(daimon_home.__file__).read_bytes()


@pytest.mark.parametrize("host", ["windsurf", "codex", "kimi"])
def test_a_packaged_install_ships_the_resolver(tmp_path, monkeypatch, host):
    from daimon_briefing import cli
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("DAIMON_HOME", raising=False)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("KIMI_CODE_HOME", raising=False)
    assert "daimon_home.py" in cli._HOOK_HOSTS[host]["files"]
    assert cli.main(["hooks", "install", host]) == 0
    spec = cli._HOOK_HOSTS[host]
    installed = cli._host_install_dir(spec, tmp_path) / "daimon_home.py"
    assert installed.read_bytes() == Path(daimon_home.__file__).read_bytes()


@pytest.mark.parametrize("module", ["hosts.codex_hooks", "hosts.kimi_hooks"])
def test_the_host_installers_list_the_resolver_as_a_module(module):
    import importlib
    mod = importlib.import_module(f"daimon_briefing.{module}")
    assert "daimon_home.py" in mod.MODULES
