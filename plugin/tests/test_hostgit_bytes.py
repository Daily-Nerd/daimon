"""hostgit sealed byte reads: one pin dict, bounded byte capture, verified
object reads (#1551). Real temporary git repositories; skipped without git.
Tests use tmp dirs only."""

import os

import pytest

from daimon_briefing import hostgit
from tests.test_hostgit_config_gate import _plain, needs_git
from tests.test_hostgit_sealed import SEALED

CRLF = b"one\r\ntwo\r\n"
BIN = b"\x00\xff\x80"


def _write(path, data: bytes):
    path.write_bytes(data)


def _commit(repo, msg):
    assert _plain(repo, "add", "-A").returncode == 0
    done = _plain(repo, "commit", "-q", "-m", msg)
    assert done.returncode == 0, done.stderr
    return _plain(repo, "rev-parse", "HEAD").stdout.strip()


def _blob(repo, rev_path):
    return _plain(repo, "rev-parse", rev_path).stdout.strip()


@pytest.fixture
def world(tmp_path):
    """(repo path, sealed Checkout, facts): two commits over a CRLF file and a
    binary file, repacked, sealed posture with the ceiling at tmp."""
    ceiling = tmp_path / "home"
    ceiling.mkdir()
    repo = ceiling / "repo"
    repo.mkdir()
    assert _plain(repo, "init", "-q", "-b", "main").returncode == 0
    _write(repo / "crlf", CRLF)
    _write(repo / "bin", BIN)
    c1 = _commit(repo, "one")
    facts = {"c1": c1, "crlf": _blob(repo, "HEAD:crlf"),
             "bin": _blob(repo, "HEAD:bin")}
    _write(repo / "crlf", CRLF + b"three\r\n")
    _write(repo / "bin", BIN + os.urandom(4096))
    facts["c2"] = _commit(repo, "two")
    assert _plain(repo, "repack", "-q", "-a", "-d").returncode == 0
    hostgit.configure(posture=SEALED, ceiling=ceiling)
    co = hostgit.project(repo)
    assert isinstance(co, hostgit.Checkout)
    return repo, co, facts


# ---- one pin dict: replace refs and grafts -------------------------------


@needs_git
def test_sealed_env_ignores_replace_refs(world):
    repo, co, facts = world
    other = repo / "other"
    _write(other, b"zzzzzzzzzz")
    victim = facts["crlf"]
    sub_oid = _plain(repo, "hash-object", "-w", str(other)).stdout.strip()
    assert _plain(repo, "replace", "-f", victim, sub_oid).returncode == 0
    # control: plain git now answers with the substitute
    assert _plain(repo, "cat-file", "-s", victim).stdout.strip() == "10"
    got = hostgit.run(co, "cat-file", "-s", victim)
    assert got.stdout.strip() == str(len(CRLF))
    # a replaced commit does not change the listing sealed git sees
    before = hostgit.run(co, "ls-tree", "-r", "--full-tree", facts["c1"]).stdout
    assert _plain(repo, "replace", "-f", facts["c1"], facts["c2"]).returncode == 0
    assert hostgit.run(co, "ls-tree", "-r", "--full-tree",
                       facts["c1"]).stdout == before


@needs_git
def test_sealed_env_ignores_grafts(world):
    repo, co, facts = world
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "grafts").write_text(facts["c2"] + "\n",
                                                   encoding="utf-8")
    assert len(_plain(repo, "rev-list", "HEAD").stdout.split()) == 1  # control
    assert len(hostgit.run(co, "rev-list", "HEAD").stdout.split()) == 2


def test_both_env_builders_carry_every_shared_pin(tmp_path):
    co = hostgit.Checkout(str(tmp_path), str(tmp_path / ".git"))
    hostgit._scratch_root()
    pins = hostgit._SEALED_PINS
    assert {"GIT_NO_REPLACE_OBJECTS", "GIT_GRAFT_FILE",
            "GIT_NO_LAZY_FETCH"} <= set(pins)
    for env in (hostgit._sealed_env(co), hostgit._listing_env()):
        for key, value in pins.items():
            assert env[key] == value
