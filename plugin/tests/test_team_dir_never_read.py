"""Nothing reads the old team directory.

Team memory was removed, so no code opens, lists or walks a team directory.
The one place that names it is the `status` line that says it can be
deleted, and that only checks that the directory exists (one stat).

Two guards: a census over the source (no module names the team directory or
its removed environment keys except the status line) and a canary that runs
the readers against a populated directory and fails on any access to it.
"""

import ast
import builtins
import json
import os
from pathlib import Path

import pytest

from daimon_briefing import (cli, daimon_home, ledger_census, privacy, recall,
                             store)
from daimon_briefing.surfaces import Writer

from .test_read_layers import PLUGIN, modules

PROJECT = "/p/team-never-read"

# (module, function) -> why it may name the old team directory.
ALLOWED: dict[tuple[str, str], str] = {
    ("daimon_briefing/cli/status.py", "_team_removed_line"):
        "stats the directory to say it can be deleted; opens nothing",
}

_REMOVED_KEYS = ("DAIMON_TEAM", "DAIMON_TEAM_DIR", "DAIMON_TEAM_PROJECT",
                 "DAIMON_TEAM_APPLY_FORGET", "DAIMON_TEAM_RETENTION_DAYS")


def _sites():
    sites = set()
    for rel in modules():
        tree = ast.parse((PLUGIN / rel).read_text(encoding="utf-8"),
                         filename=rel)

        def walk(node, func):
            for child in ast.iter_child_nodes(node):
                name = (child.name if isinstance(
                    child, (ast.FunctionDef, ast.AsyncFunctionDef)) else func)
                if isinstance(child, ast.Constant) and child.value in (
                        "team", *_REMOVED_KEYS):
                    sites.add((rel, func))
                if isinstance(child, ast.Attribute) and child.attr in (
                        "team_dir", "team_read_dir", "team_enabled"):
                    sites.add((rel, func))
                walk(child, name)

        walk(tree, "<module>")
    return sites


def _is_cli_stub(site) -> bool:
    return site[0] == "daimon_briefing/cli/team.py"


def test_only_the_status_line_names_the_team_dir():
    found = {s for s in _sites() if not _is_cli_stub(s)}
    listed = set(ALLOWED)
    # The stub verb's classification row and the docs sidebar group name.
    found.discard(("daimon_briefing/skill_content.py", "<module>"))
    found.discard(("daimon_briefing/_docgen.py", "<module>"))
    assert found - listed == set(), "an unlisted site names the team dir"
    assert listed - found == set(), "a listed site no longer exists"


@pytest.fixture
def populated(monkeypatch, tmp_path):
    monkeypatch.setenv("DAIMON_HOME", str(tmp_path / "home"))
    root = daimon_home.sub("team")
    adir = root / "github-com-org-mem" / "authors" / "grace"
    adir.mkdir(parents=True)
    (root / "github-com-org-mem" / ".git").mkdir()
    (adir / "S-g.json").write_text(json.dumps(
        {"session_id": "S-g", "author": "grace"}), encoding="utf-8")
    (adir / "tombstones.jsonl").write_text("{}\n", encoding="utf-8")
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_TEAM_DIR", str(root))
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    return root


def _guard(monkeypatch, root: Path):
    """Fail the test on any open, scan or walk of a path under `root`."""
    inside = str(root)
    hits: list = []

    def check(path):
        try:
            text = os.fspath(path)
        except TypeError:
            return
        if isinstance(text, str) and text.startswith(inside):
            hits.append(text)

    real_open, real_scandir, real_walk = builtins.open, os.scandir, os.walk
    real_listdir = os.listdir

    def guarded_open(file, *a, **k):
        check(file)
        return real_open(file, *a, **k)

    def guarded_scandir(path=".", *a, **k):
        check(path)
        return real_scandir(path, *a, **k)

    def guarded_walk(top, *a, **k):
        check(top)
        return real_walk(top, *a, **k)

    def guarded_listdir(path=".", *a, **k):
        check(path)
        return real_listdir(path, *a, **k)

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(os, "scandir", guarded_scandir)
    monkeypatch.setattr(os, "walk", guarded_walk)
    monkeypatch.setattr(os, "listdir", guarded_listdir)
    return hits


def test_the_readers_never_touch_the_team_dir(tmp_checkpoint_dir, populated,
                                              monkeypatch, capsys, attended,
                                              sample_checkpoint):
    store.write_checkpoint("S-own", sample_checkpoint, project_dir=PROJECT,
                           writer=Writer.HUMAN)
    hits = _guard(monkeypatch, populated)
    recall.rebuild()
    recall.search("hook", all_projects=True)
    privacy.audit_project(project_dir=PROJECT)
    ledger_census.census_machine()
    store.forgotten_stamp()
    store.all_forgotten_content_keys()
    for argv in (["brief", "--team", "--project", PROJECT],
                 ["status", "--project", PROJECT],
                 ["audit", "privacy", "--project", PROJECT],
                 ["trust", "list", "--project", PROJECT]):
        cli.main(argv)
    capsys.readouterr()
    assert hits == []


def test_status_says_the_old_directory_can_be_deleted(tmp_checkpoint_dir,
                                                      populated, capsys):
    cli.main(["status"])
    out = capsys.readouterr().out
    assert out.count("team memory was removed") == 1


def test_status_is_silent_without_the_old_directory(tmp_checkpoint_dir,
                                                    monkeypatch, capsys,
                                                    tmp_path):
    monkeypatch.setenv("DAIMON_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DAIMON_TEAM", "1")
    cli.main(["status"])
    assert "team memory was removed" not in capsys.readouterr().out


@pytest.mark.parametrize("rich", [False, True])
def test_both_status_renders_print_the_removal_line(monkeypatch, capsys, rich):
    from daimon_briefing import render
    monkeypatch.setattr(render, "supports_rich", lambda: rich)
    render.render_status({
        "project": "/p/A", "proj": {"exists": False}, "glob": {"exists": False},
        "last": None, "team_removed": "team memory was removed: gone"})
    assert "team memory was removed: gone" in capsys.readouterr().out
