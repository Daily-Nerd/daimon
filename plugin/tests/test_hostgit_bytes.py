"""hostgit sealed byte reads: one pin dict, bounded byte capture, verified
object reads (#1551). Real temporary git repositories; skipped without git.
Tests use tmp dirs only."""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from daimon_briefing import hostgit
from tests.test_hostgit_config_gate import _plain, needs_git, spy  # noqa: F401, F811
from tests.test_hostgit_sealed import SEALED, SealedRecorder, fake_repo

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


# ---- the text helper: run() keeps today's decoding ------------------------

_EMIT = "import sys; sys.stdout.buffer.write(bytes.fromhex(sys.argv[1]))"


def _legacy_text(raw: bytes):
    """What the old `subprocess.run(text=True)` seam made of these bytes."""
    try:
        return subprocess.run([sys.executable, "-c", _EMIT, raw.hex()],
                              capture_output=True, text=True).stdout
    except UnicodeDecodeError:
        return UnicodeDecodeError


@pytest.mark.parametrize("raw", [
    b"", b"plain\n", b"one\r\ntwo\r\n", b"lone\rcr",
    "caf\u00e9 \u20ac\n".encode("utf-8"), b"\xff\x80", b"\x81\x8d\x8f\x90\x9d"])
def test_text_helper_matches_subprocess_text(raw):
    try:
        got = hostgit._text(raw)
    except UnicodeDecodeError:
        got = UnicodeDecodeError
    assert got == _legacy_text(raw)


@needs_git
def test_run_text_is_unchanged(world):
    repo, co, facts = world
    assert hostgit.run(co, "cat-file", "blob", facts["crlf"]).stdout == "one\ntwo\n"
    bad = repo / "bad"
    bad.write_bytes(b"\x81\x8d\x8f\x90\x9d\xff")
    oid = _plain(repo, "hash-object", "-w", str(bad)).stdout.strip()
    with pytest.raises(UnicodeDecodeError):
        hostgit.run(co, "cat-file", "blob", oid)


# ---- run_bytes and max_output ---------------------------------------------


@needs_git
def test_run_bytes_keeps_exact_bytes_after_head_moves_and_repack(world):
    repo, co, facts = world
    for name, want in (("crlf", CRLF), ("bin", BIN)):
        got = hostgit.run_bytes(co, "cat-file", "blob", facts[name])
        assert got.returncode == 0 and got.stdout == want
        assert isinstance(got.stdout, bytes) and isinstance(got.stderr, bytes)


@needs_git
def test_run_bytes_output_over_max_output_is_rc_126_and_empty(world):
    repo, co, facts = world
    big = _plain(repo, "rev-parse", "HEAD:bin").stdout.strip()
    got = hostgit.run_bytes(co, "cat-file", "blob", big, max_output=100)
    assert got.returncode == hostgit.OUTPUT_LIMIT_RC == 126
    assert got.stdout == b"" and b"output exceeded 100 bytes" in got.stderr
    text = hostgit.run(co, "cat-file", "blob", big, max_output=100)
    assert text.returncode == 126 and text.stdout == ""
    assert hostgit.run_bytes(co, "cat-file", "blob", big,
                             max_output=1 << 20).returncode == 0


@pytest.mark.parametrize("bad", [0, -1, 1.5, "9", None, True])
def test_max_output_must_be_a_positive_int(tmp_path, monkeypatch, bad):
    rec = SealedRecorder()
    monkeypatch.setattr(hostgit, "_spawn", rec)
    hostgit.configure(posture=SEALED, ceiling=tmp_path)
    co = hostgit.project(fake_repo(tmp_path / "r"))
    rec.calls.clear()
    for fn in (hostgit.run, hostgit.run_bytes):
        with pytest.raises(ValueError, match="max_output"):
            fn(co, "status", max_output=bad)
    assert rec.calls == []


def test_the_default_output_cap_is_64_mib():
    assert hostgit.MAX_OUTPUT == 64 * 1024 * 1024
    assert hostgit.STDERR_CAP == 64 * 1024


# ---- run_bytes keeps run's contract ---------------------------------------


@pytest.fixture
def seam(tmp_path, monkeypatch):
    rec = SealedRecorder()
    monkeypatch.setattr(hostgit, "_spawn", rec)
    hostgit.configure(posture=SEALED, ceiling=tmp_path)
    co = hostgit.project(fake_repo(tmp_path / "r"))
    assert isinstance(co, hostgit.Checkout)
    rec.listings.clear()
    return rec, co


def test_run_and_run_bytes_always_pass_a_capture_and_text_calls_do_not(seam):
    rec, co = seam
    hostgit.run(co, "status")
    hostgit.run_bytes(co, "status", max_output=5)
    run_call, bytes_call = rec.calls
    assert run_call["capture"] == hostgit.Capture(limit=hostgit.MAX_OUTPUT)
    assert bytes_call["capture"] == hostgit.Capture(limit=5)
    rec.calls.clear()
    other = hostgit.project(fake_repo(Path(co.root).parent / "r2"))
    rec.listings.clear()
    hostgit.fetch_local(co, other, "main", "m")
    assert rec.calls and all(c["capture"] is None for c in rec.calls)


def test_run_bytes_returns_bytes_with_the_same_rc_codes(seam):
    rec, co = seam
    rec.answer(stdout="caf\u00e9", rc=3, stderr="warn")
    got = hostgit.run_bytes(co, "status")
    assert (got.returncode, got.stdout, got.stderr) == (
        3, "caf\u00e9".encode("utf-8"), b"warn")
    rec.raises = subprocess.TimeoutExpired("git", 9)
    got = hostgit.run_bytes(co, "status", timeout=9)
    assert got.returncode == 124 and got.stdout == b""
    assert b"timed out after 9s" in got.stderr
    rec.raises = hostgit._OutputLimit()
    got = hostgit.run_bytes(co, "status")
    assert got.returncode == 126 and got.stdout == b""


def test_run_bytes_refuses_a_changed_checkout_with_rc_125_and_no_spawn(
        tmp_path, spy):  # noqa: F811
    ceiling = tmp_path / "home"
    ceiling.mkdir()
    hostgit.configure(posture=SEALED, ceiling=ceiling)
    repo = fake_repo(ceiling / "r")
    co = hostgit.project(repo)
    assert isinstance(co, hostgit.Checkout)
    cfg = repo / ".git" / "config"
    cfg.write_text(cfg.read_text(encoding="utf-8")
                   + "[core]\n\tfsmonitor = /bin/false\n", encoding="utf-8")
    spy.calls.clear()
    got = hostgit.run_bytes(co, "status")
    assert got.returncode == 125 and got.stdout == b""
    assert got.stderr.startswith(b"refused: config-key:core.fsmonitor")
    assert spy.calls == spy.listings  # the gate's listing, nothing else


def test_run_bytes_guards_match_run(seam, tmp_path):
    rec, co = seam
    with pytest.raises(ValueError, match="RUN_FAMILIES"):
        hostgit.run_bytes(co, "push")
    with pytest.raises(TypeError):
        hostgit.run_bytes("/some/path", "status")
    hostgit.configure(posture=hostgit.Posture.AMBIENT)
    with pytest.raises(RuntimeError, match="sealed"):
        hostgit.run_bytes(co, "status")


# ---- the capture seam (real child processes) ------------------------------


def _child(code: str):
    return [sys.executable, "-c", code]


def _cap(limit, **kw):
    return hostgit.Capture(limit=limit, **kw)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_a_stdout_flood_is_cut_at_the_cap_and_the_child_is_killed(tmp_path):
    pidfile = tmp_path / "pid"
    code = ("import os,sys\n"
            f"open({str(pidfile)!r},'w').write(str(os.getpid()))\n"
            "chunk=b'x'*65536\n"
            "while True:\n    sys.stdout.buffer.write(chunk)\n"
            "    sys.stdout.buffer.flush()\n")
    with pytest.raises(hostgit._OutputLimit):
        hostgit._spawn(_child(code), dict(os.environ), None, 30,
                       stdin=subprocess.DEVNULL, capture=_cap(1000))
    if sys.platform != "win32":
        deadline = time.monotonic() + 5
        pid = int(pidfile.read_text())
        while _alive(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not _alive(pid)


def test_a_stderr_flood_does_not_deadlock_and_is_kept_to_its_cap():
    code = ("import sys\n"
            "sys.stderr.write('e'*2000000); sys.stderr.flush()\n"
            "sys.stdout.buffer.write(b'o'*200000)\n")
    done = hostgit._spawn(_child(code), dict(os.environ), None, 30,
                          stdin=subprocess.DEVNULL, capture=_cap(1 << 20))
    assert done.returncode == 0
    assert done.stdout == b"o" * 200000
    assert done.stderr == b"e" * hostgit.STDERR_CAP


def test_a_hang_raises_timeout_and_the_bounded_wrapper_maps_it_to_124():
    code = "import time; time.sleep(60)"
    with pytest.raises(subprocess.TimeoutExpired):
        hostgit._spawn(_child(code), dict(os.environ), None, 0.5,
                       stdin=subprocess.DEVNULL, capture=_cap(10))
    done = hostgit._spawn_bounded(_child(code), dict(os.environ), None, 0.5,
                                  capture=_cap(10))
    assert done.returncode == 124 and done.stdout == b""
    assert b"timed out after 0.5s" in done.stderr


def test_capture_input_is_written_once_and_stdin_closed():
    code = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"
    done = hostgit._spawn(_child(code), dict(os.environ), None, 30,
                          capture=_cap(100, input=b"hello\n"))
    assert done.stdout == b"hello\n"


def test_a_child_that_never_reads_its_input_does_not_hang_the_writer():
    code = "pass"
    done = hostgit._spawn(_child(code), dict(os.environ), None, 30,
                          capture=_cap(100, input=b"x" * 200000))
    assert done.returncode == 0


def test_exit_code_and_output_come_back_for_a_failing_child():
    code = "import sys; sys.stdout.write('o'); sys.stderr.write('e'); sys.exit(7)"
    done = hostgit._spawn(_child(code), dict(os.environ), None, 30,
                          stdin=subprocess.DEVNULL, capture=_cap(100))
    assert (done.returncode, done.stdout, done.stderr) == (7, b"o", b"e")
