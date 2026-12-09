"""A directory that is not a git checkout reads its own bucket under the sealed
posture. Invariant: a read never answers empty for a REFUSED checkout, and a
directory with no checkout at all is not refused (nothing was refused): its
literal-path bucket is the right one and reading it runs no git.
"""

import json

import pytest

from daimon_briefing import api, cli, config, hostgit, refutations
from tests.test_hostgit_config_gate import _plain
from tests.test_hostgit_sealed import fake_repo

import shutil

pytestmark = pytest.mark.usefixtures("attended")

needs_git = pytest.mark.skipif(shutil.which("git") is None,
                               reason="git not installed")


@pytest.fixture
def plain(tmp_path, tmp_checkpoint_dir):
    root = tmp_path / "policy"
    root.mkdir()
    hostgit.configure(posture="sealed", ceiling=tmp_path)
    return root


def _ratified(project):
    return refutations.assert_ruling(
        subject="gate", verdict="gates fire", scope="rules",
        evidence=["issue:1"], channel="cli-tty", ratified=True,
        project_dir=str(project))


def test_the_code_set_is_closed_and_outside_ceiling_stays_refused():
    assert hostgit.NO_CHECKOUT_CODES == {"no-git-below-ceiling", "not-a-dir"}
    assert hostgit.Refused("no-git-below-ceiling").no_checkout
    assert not hostgit.Refused("outside-ceiling").no_checkout
    assert not hostgit.Refused("gitfile").no_checkout


def test_ruling_list_json_on_a_plain_directory_lists_its_rulings(
        plain, capsys):
    _ratified(plain)
    capsys.readouterr()
    rc = cli.main(["ruling", "list", "--json", "--state", "active",
                   "--project", str(plain)])
    out = capsys.readouterr().out
    assert rc == 0
    rows = json.loads(out)
    assert [r["verdict"] for r in rows] == ["gates fire"], rows


def test_library_readers_answer_for_a_plain_directory(plain):
    assert config.checkout_refusal(plain) is None
    assert config.resolve_read_project(str(plain)) == str(plain.resolve())
    assert api.loops(str(plain)) is not None


def test_a_plain_subdirectory_is_not_refused_either(plain):
    sub = plain / "nested"
    sub.mkdir()
    assert config.checkout_refusal(sub) is None


def test_a_plain_directory_is_writable_under_sealed(plain):
    assert config.resolve_project_dir_for_write(str(plain)) == str(
        plain.resolve())


def test_a_directory_outside_the_ceiling_is_still_refused(plain, tmp_path_factory):
    outside = tmp_path_factory.mktemp("elsewhere")
    with pytest.raises(config.ProjectRefused) as err:
        config.resolve_read_project(str(outside))
    assert err.value.code == "outside-ceiling"
    with pytest.raises(config.ProjectWriteRefused):
        config.resolve_project_dir_for_write(str(outside))


def test_a_gitfile_checkout_is_still_refused(plain):
    (plain / ".git").write_text("gitdir: /elsewhere\n", encoding="utf-8")
    with pytest.raises(config.ProjectRefused) as err:
        config.resolve_read_project(str(plain))
    assert err.value.code == "gitfile"
    with pytest.raises(config.ProjectWriteRefused):
        config.resolve_project_dir_for_write(str(plain))


def test_a_symlinked_dotgit_is_still_refused(plain, tmp_path):
    target = tmp_path / "real-git"
    target.mkdir()
    (plain / ".git").symlink_to(target)
    with pytest.raises(config.ProjectRefused) as err:
        config.resolve_read_project(str(plain))
    assert err.value.code == "symlink"


def test_an_odd_dotgit_entry_is_a_refusal_not_a_missing_checkout(plain):
    import os
    os.mkfifo(plain / ".git")
    with pytest.raises(config.ProjectRefused) as err:
        config.resolve_read_project(str(plain))
    assert err.value.code == "empty-gitdir"


@needs_git
def test_a_config_key_refusal_still_refuses_read_and_write(tmp_path,
                                                          tmp_checkpoint_dir):
    repo = fake_repo(tmp_path / "repo")
    hostgit.configure(posture="sealed", ceiling=tmp_path)
    assert _plain(repo, "config", "core.pager", "x").returncode == 0
    with pytest.raises(config.ProjectRefused) as err:
        config.resolve_read_project(str(repo))
    assert err.value.code == "config-key:core.pager"
    with pytest.raises(config.ProjectWriteRefused):
        config.resolve_project_dir_for_write(str(repo))
