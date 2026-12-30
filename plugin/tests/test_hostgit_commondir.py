"""The sealed shape check and `.git/commondir`.

A host that keeps a project's `.git` out of a sandbox's reach can mount a
read-only `commondir` that names its own gitdir. Exactly that content passes;
every other commondir is refused as `commondir`. Tmp dirs only.
"""
# ruff: noqa: F811 - pytest fixtures are imported, then named as arguments

import os
import threading

import pytest

from daimon_briefing import hostgit
from tests.test_hostgit_config_gate import (  # noqa: F401  (fixtures)
    _plain, needs_git, spy)
from tests.test_hostgit_sealed import (  # noqa: F401  (fixtures)
    AMBIENT, SEALED, fake_repo, rec)

pytestmark = pytest.mark.usefixtures("attended")

ORIGIN = "https://github.com/acme/widget.git"
ACCEPTED = [b".", b".\n"]
REFUSED = hostgit.Refused("commondir")


@pytest.fixture
def ceiling(tmp_path):
    top = tmp_path / "home"
    top.mkdir()
    hostgit.configure(posture=SEALED, ceiling=top)
    return top


def _commit_repo(path):
    path.mkdir()
    assert _plain(path, "init", "-q", "-b", "main").returncode == 0
    (path / "a.txt").write_text("a\n", encoding="utf-8")
    for args in (("add", "a.txt"), ("commit", "-q", "-m", "seed"),
                 ("remote", "add", "origin", ORIGIN)):
        assert _plain(path, *args).returncode == 0
    return path


def _bounded(call):
    """`call()` on a daemon thread: an open that blocks fails the test instead
    of hanging the run."""
    out = []
    worker = threading.Thread(target=lambda: out.append(call()), daemon=True)
    worker.start()
    worker.join(30)
    assert not worker.is_alive(), "the gate blocked"
    return out[0]


# ---- accepted: the same answers with and without the file ----------------------


def _answers(repo):
    co = hostgit.project(repo)
    assert isinstance(co, hostgit.Checkout), co
    head = hostgit.run(co, "rev-parse", "HEAD")
    listed = hostgit.run_bytes(co, "for-each-ref")
    return (co, hostgit.origin_url(repo), hostgit.branch(repo),
            hostgit.refs_dir(repo), (head.returncode, head.stdout),
            (listed.returncode, listed.stdout),
            hostgit.read_object(co, head.stdout.strip(), max_bytes=4096,
                                kind="commit"))


@needs_git
@pytest.mark.parametrize("linked", [False, True], ids=["alone", "worktree"])
@pytest.mark.parametrize("content", ACCEPTED, ids=["dot", "dot-newline"])
def test_a_commondir_naming_its_own_gitdir_changes_no_answer(
        ceiling, content, linked):
    repo = _commit_repo(ceiling / "repo")
    if linked:
        assert _plain(repo, "worktree", "add", "-q", str(ceiling / "wt"),
                      "-b", "wt").returncode == 0
    without = _answers(repo)
    (repo / ".git" / "commondir").write_bytes(content)
    assert _answers(repo) == without
    assert without[1:3] == (ORIGIN, "main")


@needs_git
def test_the_second_gate_adds_no_spawn_on_an_unchanged_config(ceiling, spy):
    repo = _commit_repo(ceiling / "repo")
    (repo / ".git" / "commondir").write_bytes(b".")
    co = hostgit.project(repo)
    spy.calls.clear()
    assert hostgit.run(co, "rev-parse", "HEAD").returncode == 0
    assert len(spy.calls) == 1


# ---- refused, with nothing spawned ---------------------------------------------


def _write(content):
    def build(path, tmp):
        path.write_bytes(content)
    return build


def _own_path(path, tmp):
    path.write_bytes(os.fsencode(str(path.parent)) + b"\n")


def _symlink(target_content):
    def build(path, tmp):
        target = tmp / "pointed-at"
        target.write_bytes(target_content)
        try:
            path.symlink_to(target)
        except OSError:
            pytest.skip("this platform refuses symlinks here")
    return build


def _directory(path, tmp):
    path.mkdir()


def _fifo(path, tmp):
    if not hasattr(os, "mkfifo"):
        pytest.skip("no named pipes on this platform")
    os.mkfifo(path)


def _unreadable(path, tmp):
    if not hasattr(os, "geteuid") or os.geteuid() == 0:
        pytest.skip("permission bits do not stop this user reading")
    path.write_bytes(b".")
    path.chmod(0)


CASES = {
    "empty": _write(b""),
    "absolute": _write(b"/elsewhere/.git\n"),
    "own-absolute": _own_path,
    "parent": _write(b".."),
    "dot-slash": _write(b"./"),
    "dot-slash-x": _write(b"./x"),
    "crlf": _write(b".\r\n"),
    "two-newlines": _write(b".\n\n"),
    "leading-space": _write(b" ."),
    "nul": _write(b".\x00"),
    "extra-bytes": _write(b".\nx"),
    "newline-only": _write(b"\n"),
    "large": _write(b".\n" + b"x" * 1_000_000),
    "symlink": _symlink(b"../victim/.git\n"),
    "symlink-to-dot": _symlink(b"."),
    "directory": _directory,
    "fifo": _fifo,
    "unreadable": _unreadable,
}


@pytest.mark.parametrize("name", CASES)
def test_any_other_commondir_is_refused_and_spawns_nothing(
        ceiling, tmp_path, rec, name):
    repo = fake_repo(ceiling / "repo")
    CASES[name](repo / ".git" / "commondir", tmp_path)
    assert _bounded(lambda: hostgit.project(repo)) == REFUSED
    assert rec.calls == [] and rec.listings == []


def test_an_entry_that_cannot_be_inspected_is_refused(ceiling, rec,
                                                      monkeypatch):
    repo = fake_repo(ceiling / "repo")
    real = os.lstat

    def lstat(path, *a, **kw):
        if str(path).endswith("commondir"):
            raise PermissionError(13, "denied")
        return real(path, *a, **kw)
    monkeypatch.setattr(os, "lstat", lstat)
    assert hostgit.project(repo) == REFUSED
    assert rec.calls == [] and rec.listings == []


# ---- the file swapped between the lstat and the open ---------------------------


def _swap_to_file(path, tmp):
    other = tmp / "other"
    other.write_bytes(b".")
    os.replace(other, path)


def _swap_to_symlink(path, tmp):
    path.unlink()
    _symlink(b".")(path, tmp)


def _swap_to_fifo(path, tmp):
    path.unlink()
    _fifo(path, tmp)


def _rewrite_in_place(path, tmp):
    path.write_bytes(b"../victim/.git\n")


SWAPS = {"another-file": _swap_to_file, "symlink": _swap_to_symlink,
         "fifo": _swap_to_fifo, "rewritten": _rewrite_in_place}


@pytest.mark.parametrize("name", SWAPS)
def test_a_commondir_swapped_before_the_open_is_refused(
        ceiling, tmp_path, rec, monkeypatch, name):
    if name in ("fifo", "symlink") and os.name == "nt":
        pytest.skip("POSIX file types")
    repo = fake_repo(ceiling / "repo")
    target = repo / ".git" / "commondir"
    target.write_bytes(b".")
    real = os.open
    swapped = []

    def open_(path, *a, **kw):
        if str(path) == str(target.resolve().parent / "commondir") \
                and not swapped:
            swapped.append(True)
            SWAPS[name](target, tmp_path)
        return real(path, *a, **kw)
    monkeypatch.setattr(os, "open", open_)
    assert _bounded(lambda: hostgit.project(repo)) == REFUSED
    assert swapped and rec.calls == [] and rec.listings == []


# ---- a pointer that appears while git runs -------------------------------------


@needs_git
@pytest.mark.parametrize("before", [None, b"."], ids=["absent", "dot"])
@pytest.mark.parametrize("verb", [hostgit.run, hostgit.run_bytes],
                         ids=["run", "run_bytes"])
def test_a_commondir_that_appears_while_git_runs_gives_no_output(
        ceiling, monkeypatch, verb, before):
    repo = _commit_repo(ceiling / "repo")
    pointer = repo / ".git" / "commondir"
    if before is not None:
        pointer.write_bytes(before)
    co = hostgit.project(repo)
    real = hostgit._spawn

    def spawn(argv, *a, **kw):
        done = real(argv, *a, **kw)
        if "rev-parse" in argv:
            pointer.write_bytes(b"../victim/.git\n")
        return done
    monkeypatch.setattr(hostgit, "_spawn", spawn)
    got = verb(co, "rev-parse", "HEAD")
    assert got.returncode == 125
    assert not got.stdout
    stderr = got.stderr if isinstance(got.stderr, str) else got.stderr.decode()
    assert stderr == "refused: commondir"


# ---- ambient is unchanged ------------------------------------------------------


@needs_git
def test_ambient_reads_a_linked_worktree_of_a_main_with_the_file(tmp_path):
    hostgit.configure(posture=AMBIENT)
    repo = _commit_repo(tmp_path / "main")
    tree = tmp_path / "wt"
    assert _plain(repo, "worktree", "add", "-q", str(tree),
                  "-b", "wt").returncode == 0
    without = (hostgit.refs_dir(tree), hostgit.linked_main(tree))
    (repo / ".git" / "commondir").write_bytes(b".\n")
    assert (hostgit.refs_dir(tree), hostgit.linked_main(tree)) == without
    assert without == ((repo / ".git").resolve(), str(repo.resolve()))
