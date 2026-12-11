"""Real git against a repository whose config names programs to run.

The repository's own config sets `core.fsmonitor` and `core.hooksPath` (and a
hooks directory holding every hook) to scripts that drop a marker file. Run
through hostgit's project reads none of them may fire; run through plain git,
they do, which is what makes the absence mean something. Tests use tmp dirs
only.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from daimon_briefing import hostgit

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

HOOKS = ("pre-commit", "prepare-commit-msg", "commit-msg", "post-commit",
         "pre-merge-commit", "post-merge", "post-checkout", "pre-push",
         "reference-transaction", "pre-auto-gc", "post-rewrite")


def _git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True,
                          text=True, timeout=60, env=env)


def _script(path: Path, markers: Path, name: str) -> Path:
    path.write_text(f"#!/bin/sh\ntouch '{markers}/{name}'\n", encoding="utf-8")
    path.chmod(0o755)
    return path


@pytest.fixture
def armed(tmp_path):
    """(sidecar, remote, markers): a sidecar clone whose config would run
    marker scripts, with one commit already on its branch."""
    markers = tmp_path / "markers"
    markers.mkdir()
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(remote))
    sidecar = tmp_path / "sidecar"
    sidecar.mkdir()
    sidecar.chmod(0o755)
    for step in (("init", "-q", "-b", "main"),
                 ("config", "user.name", "T"), ("config", "user.email", "t@x"),
                 ("remote", "add", "origin", str(remote))):
        assert _git(sidecar, *step).returncode == 0
    (sidecar / "a.txt").write_text("a\n", encoding="utf-8")
    assert _git(sidecar, "add", "a.txt").returncode == 0
    assert _git(sidecar, "commit", "-q", "-m", "seed").returncode == 0
    assert _git(sidecar, "push", "-q", "-u", "origin", "main").returncode == 0
    # Arm the config only after the seed history exists.
    hooks = tmp_path / "armed-hooks"
    hooks.mkdir()
    for name in HOOKS:
        _script(hooks / name, markers, name)
    fsmon = _script(tmp_path / "fsmon", markers, "fsmonitor")
    assert _git(sidecar, "config", "core.hooksPath", str(hooks)).returncode == 0
    assert _git(sidecar, "config", "core.fsmonitor", str(fsmon)).returncode == 0
    for m in markers.iterdir():
        m.unlink()
    return sidecar, remote, markers


def _fired(markers: Path) -> list[str]:
    return sorted(p.name for p in markers.iterdir())


def test_the_armed_config_does_fire_under_plain_git(armed):
    # The control: without it, "no marker" below proves nothing.
    sidecar, _remote, markers = armed
    (sidecar / "b.txt").write_text("b\n", encoding="utf-8")
    _git(sidecar, "status", "--porcelain")
    _git(sidecar, "add", "b.txt")
    _git(sidecar, "commit", "-q", "-m", "b", "--", "b.txt")
    fired = _fired(markers)
    assert "fsmonitor" in fired
    assert "pre-commit" in fired


def test_project_reads_fire_nothing_through_hostgit(armed):
    sidecar, _remote, markers = armed
    assert hostgit.project(sidecar) == hostgit.Checkout(
        root=str(sidecar.resolve()))
    assert hostgit.branch(sidecar) == "main"
    assert hostgit.origin_url(sidecar)
    assert hostgit.remote_listing(sidecar)
    assert _fired(markers) == []


