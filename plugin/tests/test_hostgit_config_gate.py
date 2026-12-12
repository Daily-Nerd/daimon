"""hostgit SEALED posture: the repository config allowlist gate (#1308, slice 1).

Invariant: a sealed project takes nothing executable from the repository's
config. `project()` lists the one-file config before it hands out a Checkout and
refuses on the first key outside CONFIG_ALLOWLIST. Marker tests use real git and
scripts that drop a file when run; a control proves plain git fires them. Tests
use tmp dirs only.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from daimon_briefing import hostgit
from tests.test_hostgit import Recorder
from tests.test_hostgit_sealed import SEALED, fake_repo

needs_git = pytest.mark.skipif(shutil.which("git") is None,
                               reason="git not installed")

IDENT = {"GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@x",
         "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@x"}


class Spy:
    """Wraps the real `_spawn`, recording every call."""

    def __init__(self, real):
        self.real = real
        self.calls: list[dict] = []

    def __call__(self, argv, env, cwd, timeout, stdin=None, *, capture=None):
        self.calls.append({"argv": list(argv), "env": env, "cwd": cwd,
                           "timeout": timeout, "capture": capture})
        return self.real(argv, env, cwd, timeout, stdin, capture=capture)

    @property
    def listings(self):
        return [c for c in self.calls if "--list" in c["argv"]]


@pytest.fixture
def spy(monkeypatch):
    spy = Spy(hostgit._spawn)
    monkeypatch.setattr(hostgit, "_spawn", spy)
    return spy


def _plain(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(IDENT)
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True,
                          text=True, timeout=60, env=env)


def _marker_script(path: Path, markers: Path, name: str, body="") -> Path:
    path.write_text(f"#!/bin/sh\ntouch '{markers}/{name}'\n{body}\n",
                    encoding="utf-8")
    path.chmod(0o755)
    return path


DRIVERS = ("clean", "smudge", "textconv", "external", "merge")


def _driver_config(tmp_path: Path, markers: Path) -> str:
    s = tmp_path / "scripts"
    s.mkdir(exist_ok=True)
    clean = _marker_script(s / "clean", markers, "clean", "cat")
    smudge = _marker_script(s / "smudge", markers, "smudge", "cat")
    textconv = _marker_script(s / "textconv", markers, "textconv", 'cat "$1"')
    external = _marker_script(s / "external", markers, "external")
    merge = _marker_script(s / "merge", markers, "merge")
    return (f'[filter "m"]\n\tclean = {clean}\n\tsmudge = {smudge}\n'
            f'[diff "t"]\n\ttextconv = {textconv}\n'
            f'[diff]\n\texternal = {external}\n'
            f'[merge "d"]\n\tdriver = {merge} %O %A %B\n')


def _fired(markers: Path) -> list[str]:
    return sorted(p.name for p in markers.iterdir())


def _clear(markers: Path):
    for m in markers.iterdir():
        m.unlink()


@pytest.fixture
def lab(tmp_path):
    """(ceiling, repo, markers, drivers): a real repo below a tmp ceiling with a
    `.gitattributes` binding *.txt to filter/diff/merge drivers, one commit,
    and the driver config text (not yet written anywhere)."""
    ceiling = tmp_path / "home"
    ceiling.mkdir()
    markers = tmp_path / "markers"
    markers.mkdir()
    repo = ceiling / "repo"
    repo.mkdir()
    assert _plain(repo, "init", "-q", "-b", "main").returncode == 0
    (repo / ".gitattributes").write_text("*.txt filter=m diff=t merge=d\n",
                                         encoding="utf-8")
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    assert _plain(repo, "add", ".gitattributes", "a.txt").returncode == 0
    assert _plain(repo, "commit", "-q", "-m", "seed").returncode == 0
    assert _plain(repo, "remote", "add", "origin",
                  "https://github.com/acme/widget.git").returncode == 0
    drivers = _driver_config(tmp_path, markers)
    hostgit.configure(posture=SEALED, ceiling=ceiling)
    return ceiling, repo, markers, drivers


def _arm_via_include(tmp_path, repo, drivers):
    extra = tmp_path / "drivers.cfg"
    extra.write_text(drivers, encoding="utf-8")
    cfg = repo / ".git" / "config"
    cfg.write_text(cfg.read_text(encoding="utf-8")
                   + f"[include]\n\tpath = {extra}\n", encoding="utf-8")


def _arm_directly(repo, drivers):
    cfg = repo / ".git" / "config"
    cfg.write_text(cfg.read_text(encoding="utf-8") + drivers, encoding="utf-8")


def _exercise_plain(repo):
    (repo / "a.txt").write_text("changed\n", encoding="utf-8")
    _plain(repo, "add", "a.txt")
    _plain(repo, "diff", "--cached")
    _plain(repo, "show", "HEAD", "--", "a.txt")
    (repo / "a.txt").write_text("changed again\n", encoding="utf-8")
    _plain(repo, "diff")


# ---- marker tests ----------------------------------------------------------


@needs_git
def test_control_plain_git_fires_the_drivers_an_included_config_defines(
        tmp_path, lab):
    _ceiling, repo, markers, drivers = lab
    _arm_via_include(tmp_path, repo, drivers)
    _clear(markers)
    _exercise_plain(repo)
    fired = _fired(markers)
    assert {"clean", "textconv", "external"} <= set(fired), fired


@needs_git
def test_an_included_config_is_refused_before_anything_but_the_listing_runs(
        tmp_path, lab, spy):
    _ceiling, repo, markers, drivers = lab
    _arm_via_include(tmp_path, repo, drivers)
    _clear(markers)
    got = hostgit.project(repo)
    assert got == hostgit.Refused("config-key:include.path")
    assert hostgit.origin_url(repo) is None
    assert hostgit.branch(repo) is None
    assert len(spy.calls) == 1 and spy.calls == spy.listings  # the listing, once
    assert _fired(markers) == []


@needs_git
def test_drivers_written_straight_into_the_config_refuse_on_the_first_key(
        tmp_path, lab, spy):
    _ceiling, repo, markers, drivers = lab
    _arm_directly(repo, drivers)
    _clear(markers)
    assert hostgit.project(repo) == hostgit.Refused("config-key:filter.clean")
    assert len(spy.calls) == len(spy.listings) == 1
    assert _fired(markers) == []


@needs_git
def test_an_allowlisted_config_passes_and_no_driver_exists_to_fire(
        tmp_path, lab, spy):
    _ceiling, repo, markers, _drivers = lab
    assert _plain(repo, "config", "user.name", "T").returncode == 0
    _clear(markers)
    co = hostgit.project(repo)
    assert isinstance(co, hostgit.Checkout)
    assert hostgit.origin_url(repo) == "https://github.com/acme/widget.git"
    # A sealed spawn built the way run() will build it, on a repository whose
    # .gitattributes still names the drivers:
    (repo / "a.txt").write_text("edited\n", encoding="utf-8")
    argv = hostgit._argv("diff", "--no-ext-diff", "--no-textconv")
    done = hostgit._spawn(argv, hostgit._sealed_env(co), co.root, 30)
    assert done.returncode == 0, done.stderr
    assert _fired(markers) == []


# ---- the allowlist, as a table ----------------------------------------------

ACCEPTED = [
    "core.repositoryformatversion", "core.filemode", "core.bare",
    "core.logallrefupdates", "core.ignorecase", "core.precomposeunicode",
    "core.symlinks", "user.name", "user.email", "pull.rebase",
    "init.defaultbranch",
    "core.fscache", "core.preloadindex", "core.untrackedcache",
    "feature.manyfiles", "commit.gpgsign", "user.signingkey",
    "remote.origin.url", "remote.origin.fetch", "remote.origin.pushurl",
    "remote.up.stream.url",
    "branch.main.remote", "branch.main.merge", "branch.main.rebase",
    "branch.feat/x.merge",
]

REFUSED = [
    "include.path", "includeif.gitdir:/x.path", "extensions.worktreeconfig",
    "filter.x.clean", "diff.x.textconv", "merge.x.driver",
    "core.sshcommand", "core.pager", "core.fsmonitor", "core.hookspath",
    "credential.helper", "alias.x", "uploadpack.packobjectshook",
    "remote.origin.uploadpack", "url.x.insteadof", "gpg.program",
    # the rest of the issue's "refused by not being listed" families
    "core.editor", "core.askpass", "core.gitproxy", "core.alternaterefscommand",
    "core.worktree", "diff.external", "receive.denycurrentbranch",
    "remote.origin.receivepack", "remote.origin.proxy", "remote.origin.vcs",
    "sequence.editor", "difftool.x.cmd", "mergetool.x.cmd",
    "protocol.ext.allow", "transfer.fsckobjects", "fetch.fsckobjects",
    "http.proxy", "ssh.variant", "branch.main.description", "core.abbrev",
    "remote.url", "branch.merge", "tag.gpgsign", "gpg.format",
    "gpg.ssh.program", "commit.template",
]


def _config_text(key: str, value="1") -> str:
    section, _, rest = key.partition(".")
    sub, dot, name = rest.rpartition(".")
    if not dot:
        sub, name = "", rest
    head = f'[{section} "{sub}"]' if sub else f"[{section}]"
    return f"{head}\n\t{name} = {value}\n"


def _repo_with(ceiling: Path, key: str) -> Path:
    repo = fake_repo(ceiling / "r", url=None)
    cfg = repo / ".git" / "config"
    cfg.write_text(cfg.read_text(encoding="utf-8") + _config_text(key),
                   encoding="utf-8")
    return repo


@pytest.fixture
def home(tmp_path):
    ceiling = tmp_path / "home"
    ceiling.mkdir()
    hostgit.configure(posture=SEALED, ceiling=ceiling)
    return ceiling


@needs_git
def test_the_allowlist_table_is_printed_whole():
    print("\nCONFIG_ALLOWLIST exact keys:")
    for key in hostgit.CONFIG_ALLOWLIST:
        print(f"  {key}")
    print("CONFIG_ALLOWLIST patterns:")
    for pattern in hostgit.CONFIG_ALLOWLIST_PATTERNS:
        print(f"  {pattern}")
    assert len(hostgit.CONFIG_ALLOWLIST_EXACT) == 17
    assert len(hostgit.CONFIG_ALLOWLIST_PATTERNS) == 7


@needs_git
@pytest.mark.parametrize("key", ACCEPTED)
def test_every_listed_key_and_pattern_passes(home, key):
    repo = _repo_with(home, key)
    assert isinstance(hostgit.project(repo), hostgit.Checkout)


@needs_git
@pytest.mark.parametrize("key", REFUSED)
def test_a_key_outside_the_allowlist_is_refused_with_its_code(home, key):
    repo = _repo_with(home, key)
    code = f"config-key:{key.split('.')[0]}.{key.rsplit('.', 1)[1]}"
    assert hostgit.project(repo) == hostgit.Refused(code)
    assert (str(repo), code) in hostgit.refusals()


def test_the_matcher_and_the_constant_agree():
    for key in ACCEPTED:
        assert hostgit.config_key_allowed(key), key
    for key in REFUSED:
        assert not hostgit.config_key_allowed(key), key
    assert not hostgit.config_key_allowed("")
    assert not hostgit.config_key_allowed("core")


# ---- the table states why each key is safe ---------------------------------


def test_every_allowed_key_states_a_reason_from_the_closed_set():
    assert set(hostgit.CONFIG_ALLOWLIST_REASONS.values()) == {"inert", "pinned"}
    assert hostgit.CONFIG_ALLOWLIST == tuple(hostgit.CONFIG_ALLOWLIST_REASONS)


def test_a_pinned_key_has_a_matching_override_in_hardening():
    pinned = [k for k, why in hostgit.CONFIG_ALLOWLIST_REASONS.items()
              if why == "pinned"]
    assert pinned, "the table has no pinned key"
    argv = hostgit._hardening()
    overrides = {a.split("=", 1)[0].lower()
                 for i, a in enumerate(argv) if i and argv[i - 1] == "-c"}
    for key in pinned:
        assert key in overrides, f"{key} is pinned but not overridden"


def test_the_signing_switches_are_pinned_off_for_every_call():
    argv = hostgit._hardening()
    assert "commit.gpgsign=false" in argv and "tag.gpgsign=false" in argv
    assert hostgit.CONFIG_ALLOWLIST_REASONS["commit.gpgsign"] == "pinned"
    assert hostgit.CONFIG_ALLOWLIST_REASONS["user.signingkey"] == "inert"


# ---- a refusal code carries no repository text ---------------------------------

SECRET = "u:TOKEN123"
TEXT_KEYS = [
    f"credential.https://{SECRET}@host.helper",
    f"url.https://{SECRET}@h/.insteadof",
]


@pytest.mark.parametrize("key, code", [
    ("credential.https://u:T@host.helper", "config-key:credential.helper"),
    ("url.https://u:T@h/.insteadof", "config-key:url.insteadof"),
    ("filter.m.clean", "config-key:filter.clean"),
    ("core.pager", "config-key:core.pager"),
])
def test_the_config_code_keeps_section_and_name_only(key, code):
    assert hostgit._config_refusal(key).reason == code


@needs_git
@pytest.mark.parametrize("key", TEXT_KEYS)
def test_no_sink_of_a_refusal_carries_the_subsection(home, caplog, key):
    repo = _repo_with(home, key)
    with caplog.at_level("WARNING", logger=hostgit.log.name):
        got = hostgit.project(repo)
    assert isinstance(got, hostgit.Refused)
    sinks = [got.reason, *(c for _, c in hostgit.refusals()),
             *(r.getMessage() for r in caplog.records)]
    assert any(got.reason in s for s in sinks)
    for sink in sinks:
        assert SECRET not in sink and "TOKEN123" not in sink


@needs_git
@pytest.mark.parametrize("key", TEXT_KEYS)
def test_run_stderr_of_a_regated_checkout_carries_no_subsection(home, key):
    repo = fake_repo(home / "r")
    co = hostgit.project(repo)
    assert isinstance(co, hostgit.Checkout)
    cfg = repo / ".git" / "config"
    cfg.write_text(cfg.read_text(encoding="utf-8") + _config_text(key),
                   encoding="utf-8")
    done = hostgit.run(co, "status")
    assert done.returncode == 125 and "config-key:" in done.stderr
    assert "TOKEN123" not in done.stderr


# ---- files next to the config ------------------------------------------------


@pytest.mark.parametrize("relpath, code", [
    ("config.worktree", "worktree-config"),
    ("objects/info/alternates", "alternates"),
])
def test_worktree_config_and_alternates_refuse_without_a_listing(
        home, relpath, code, monkeypatch):
    repo = fake_repo(home / "r")
    target = repo / ".git" / relpath
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("[user]\n\tname = x\n", encoding="utf-8")
    rec = Recorder()
    monkeypatch.setattr(hostgit, "_spawn", rec)
    assert hostgit.project(repo) == hostgit.Refused(code)
    assert rec.calls == []
    assert (str(repo), code) in hostgit.refusals()


# ---- the listing spawn itself ---------------------------------------------------


def test_the_listing_runs_outside_the_repository_with_a_pinned_env(home,
                                                                  monkeypatch):
    repo = fake_repo(home / "r")
    rec = Recorder()
    monkeypatch.setattr(hostgit, "_spawn", rec)
    co = hostgit.project(repo)
    assert isinstance(co, hostgit.Checkout)
    (call,) = rec.calls
    cfg = str(repo.resolve() / ".git" / "config")
    assert call["argv"][:9] == ["git", "-c", "core.fsmonitor=false", "-c",
                                f"core.hooksPath={hostgit._hooks_dir()}",
                                "-c", "commit.gpgsign=false",
                                "-c", "tag.gpgsign=false"]
    assert call["argv"][9:] == ["config", "--file", cfg, "--no-includes",
                                "--list", "-z"]
    scratch = hostgit._scratch_root()
    env = call["env"]
    assert not {"GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE"} & set(env)
    assert env["GIT_CEILING_DIRECTORIES"] == scratch
    for pin, want in (("GIT_CONFIG_NOSYSTEM", "1"),
                      ("GIT_CONFIG_GLOBAL", os.devnull),
                      ("GIT_ATTR_NOSYSTEM", "1"), ("GIT_TERMINAL_PROMPT", "0"),
                      ("GIT_OPTIONAL_LOCKS", "0")):
        assert env[pin] == want
    assert set(env) <= (set(hostgit._SEALED_PASS)
                        | {"GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL",
                           "GIT_ATTR_NOSYSTEM", "GIT_TERMINAL_PROMPT",
                           "GIT_OPTIONAL_LOCKS", "GIT_CEILING_DIRECTORIES",
                           "GIT_NO_REPLACE_OBJECTS", "GIT_GRAFT_FILE",
                           "GIT_NO_LAZY_FETCH"})
    assert call["cwd"] != str(repo.resolve())
    assert os.path.commonpath([call["cwd"], scratch]) == scratch
    assert os.listdir(call["cwd"]) == []  # dedicated and empty


@needs_git
def test_the_listing_works_on_a_valid_repo_from_the_scratch_cwd(lab, spy):
    _ceiling, repo, _markers, _drivers = lab
    assert isinstance(hostgit.project(repo), hostgit.Checkout)
    (call,) = spy.listings
    assert "GIT_DIR" not in call["env"]
    assert call["cwd"] != str(repo.resolve())


@needs_git
def test_a_poisoned_ambient_git_dir_cannot_redirect_the_listing(lab, monkeypatch):
    _ceiling, repo, _markers, drivers = lab
    _arm_directly(repo, drivers)
    elsewhere = repo.parent / "other"
    elsewhere.mkdir()
    assert _plain(elsewhere, "init", "-q").returncode == 0
    monkeypatch.setenv("GIT_DIR", str(elsewhere / ".git"))
    assert hostgit.project(repo) == hostgit.Refused("config-key:filter.clean")


@pytest.mark.parametrize("how", ["rc", "timeout", "oserror"])
def test_a_listing_that_fails_refuses_as_unreadable(home, monkeypatch, how):
    repo = fake_repo(home / "r")
    rec = Recorder()
    if how == "rc":
        rec.answer("", rc=128, stderr="fatal: bad config")
    elif how == "timeout":
        rec.raises = subprocess.TimeoutExpired("git", 2)
    else:
        rec.raises = FileNotFoundError("git")
    monkeypatch.setattr(hostgit, "_spawn", rec)
    assert hostgit.project(repo) == hostgit.Refused("config-unreadable")
    assert len(rec.calls) == 1


def test_the_first_offending_key_in_file_order_names_the_refusal(home,
                                                                 monkeypatch):
    repo = fake_repo(home / "r")
    rec = Recorder()
    rec.answer("core.filemode\ntrue\0user.name\nT\0core.sshcommand\nx\0"
               "filter.m.clean\ny\0")
    monkeypatch.setattr(hostgit, "_spawn", rec)
    assert hostgit.project(repo) == hostgit.Refused("config-key:core.sshcommand")


def test_a_valueless_key_is_still_a_key(home, monkeypatch):
    # `-z` prints `key\0` (no newline) for a boolean-by-presence entry.
    repo = fake_repo(home / "r")
    rec = Recorder()
    rec.answer("core.filemode\ntrue\0core.pager\0")
    monkeypatch.setattr(hostgit, "_spawn", rec)
    assert hostgit.project(repo) == hostgit.Refused("config-key:core.pager")


@needs_git
def test_a_config_that_does_not_parse_fails_closed(home):
    repo = fake_repo(home / "r")
    cfg = repo / ".git" / "config"
    cfg.write_text("[core\n\trepositoryformatversion = 0\n", encoding="utf-8")
    assert hostgit.project(repo) == hostgit.Refused("config-unreadable")


@needs_git
def test_a_malformed_value_of_an_allowed_key_is_not_the_gates_to_judge(home):
    # Listed from outside the repository, git does not validate values; the
    # key is allowed, and every later sealed git call fails on the value itself.
    repo = fake_repo(home / "r")
    cfg = repo / ".git" / "config"
    cfg.write_text("[core]\n\trepositoryformatversion = banana\n",
                   encoding="utf-8")
    assert isinstance(hostgit.project(repo), hostgit.Checkout)


# ---- memo ---------------------------------------------------------------------------


@needs_git
def test_an_unchanged_config_is_listed_once_and_a_changed_one_again(home, spy):
    repo = fake_repo(home / "r")
    assert isinstance(hostgit.project(repo), hostgit.Checkout)
    assert isinstance(hostgit.project(repo), hostgit.Checkout)
    assert len(spy.listings) == 1
    cfg = repo / ".git" / "config"
    cfg.write_text(cfg.read_text(encoding="utf-8")
                   + '[core]\n\tpager = /bin/evil\n', encoding="utf-8")
    assert hostgit.project(repo) == hostgit.Refused("config-key:core.pager")
    assert len(spy.listings) == 2


@needs_git
def test_a_refusal_verdict_is_memoized_too_and_reset_clears_the_memo(home, spy):
    repo = _repo_with(home, "core.pager")
    assert hostgit.project(repo) == hostgit.Refused("config-key:core.pager")
    assert hostgit.project(repo) == hostgit.Refused("config-key:core.pager")
    assert len(spy.listings) == 1
    hostgit._reset()
    hostgit.configure(posture=SEALED, ceiling=home)
    assert hostgit.project(repo) == hostgit.Refused("config-key:core.pager")
    assert len(spy.listings) == 2


@needs_git
def test_a_config_swapped_for_a_different_file_of_the_same_size_regates(home,
                                                                       spy):
    repo = fake_repo(home / "r", url=None)
    cfg = repo / ".git" / "config"
    assert isinstance(hostgit.project(repo), hostgit.Checkout)
    stat = cfg.stat()
    evil = "[core]\n\tpager = "
    evil += "a" * (stat.st_size - len(evil) - 1) + "\n"
    assert len(evil) == stat.st_size
    swap = cfg.with_name("config.new")  # a fresh inode, same size, same mtime
    swap.write_text(evil, encoding="utf-8")
    os.utime(swap, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    swap.replace(cfg)
    assert hostgit.project(repo) == hostgit.Refused("config-key:core.pager")
    assert len(spy.listings) == 2


# ---- ambient posture is untouched ----------------------------------------------------


@needs_git
def test_ambient_never_runs_the_gate(tmp_path, spy):
    repo = _repo_with(tmp_path, "core.pager")
    hostgit.configure(posture=hostgit.Posture.AMBIENT)
    hostgit.project(repo)
    assert spy.listings == []


# ---- failure branches of the gate ----------------------------------------------


def test_no_scratch_directory_fails_the_gate_closed(home, monkeypatch):
    repo = fake_repo(home / "r")
    rec = Recorder()
    monkeypatch.setattr(hostgit, "_spawn", rec)
    monkeypatch.setattr(hostgit, "_scratch_root", lambda: None)
    assert hostgit.project(repo) == hostgit.Refused("config-unreadable")
    assert rec.calls == []  # nothing runs from a directory we could not make


def test_a_scratch_cwd_that_cannot_be_made_fails_the_gate_closed(home,
                                                                monkeypatch):
    repo = fake_repo(home / "r")
    rec = Recorder()
    monkeypatch.setattr(hostgit, "_spawn", rec)
    real = os.makedirs

    def deny(path, *args, **kwargs):
        if os.fspath(path).endswith("config-cwd"):
            raise PermissionError("no")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(hostgit.os, "makedirs", deny)
    assert hostgit.project(repo) == hostgit.Refused("config-unreadable")
    assert rec.calls == []


@needs_git
def test_a_gitdir_without_a_config_file_passes_with_no_listing(home, spy):
    repo = fake_repo(home / "r")
    (repo / ".git" / "config").unlink()
    assert isinstance(hostgit.project(repo), hostgit.Checkout)
    assert spy.listings == []


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0,
                    reason="needs a user that permissions apply to")
def test_a_sibling_entry_that_cannot_be_inspected_refuses_as_unreadable(
        home, monkeypatch):
    repo = fake_repo(home / "r")
    rec = Recorder()
    monkeypatch.setattr(hostgit, "_spawn", rec)
    info = repo / ".git" / "objects" / "info"
    info.mkdir()
    info.chmod(0)
    try:
        assert hostgit.project(repo) == hostgit.Refused("unreadable")
    finally:
        info.chmod(0o755)
    assert rec.calls == []


@needs_git
def test_the_memo_is_bounded_and_an_evicted_config_is_listed_again(
        home, spy, monkeypatch):
    monkeypatch.setattr(hostgit, "_CONFIG_MEMO_CAP", 2)
    repos = [fake_repo(home / f"r{i}") for i in range(3)]
    for repo in repos:
        assert isinstance(hostgit.project(repo), hostgit.Checkout)
    assert len(spy.listings) == 3
    assert len(hostgit._gate_memo) <= 2
    assert isinstance(hostgit.project(repos[0]), hostgit.Checkout)
    assert len(spy.listings) == 4  # evicted, so gated again


# ---- a refusal carries its config key as structure (#1512) ----------------


def test_the_closed_subsection_vocabulary_lives_next_to_the_allowlist():
    assert hostgit.CONFIG_SUBSECTIONS == {"filter": frozenset({"lfs"})}


@pytest.mark.parametrize("key, want", [
    ("filter.lfs.smudge", hostgit.ConfigKey("filter", "smudge", "lfs")),
    ("filter.lfs.clean", hostgit.ConfigKey("filter", "clean", "lfs")),
    ("filter.x.smudge", hostgit.ConfigKey("filter", "smudge", None)),
    ("core.pager", hostgit.ConfigKey("core", "pager", None)),
    ("credential.https://u:T@host.helper",
     hostgit.ConfigKey("credential", "helper", None)),
    ("url.https://u:T@h/.insteadof",
     hostgit.ConfigKey("url", "insteadof", None)),
    ("lfs.https://u:T@h/x.access", hostgit.ConfigKey("lfs", "access", None)),
])
def test_a_refusal_names_section_name_and_only_a_vocabulary_subsection(key,
                                                                       want):
    got = hostgit._config_refusal(key)
    assert got.config == want
    assert got.reason == f"config-key:{want.section}.{want.name}"


@pytest.mark.parametrize("key", ["core", "Core.pager", "a b.c", ".pager",
                                 "core.", "x/y.z"])
def test_a_key_outside_git_vocabulary_yields_a_code_and_no_structure(key):
    assert hostgit._config_refusal(key).config is None


def test_equality_ignores_the_detail_so_the_code_alone_still_compares():
    assert (hostgit.Refused("config-key:filter.smudge",
                            hostgit.ConfigKey("filter", "smudge", "lfs"))
            == hostgit.Refused("config-key:filter.smudge"))
    assert hostgit.Refused("symlink").config is None


def test_as_dict_is_the_json_shape():
    got = hostgit.Refused("config-key:filter.smudge",
                          hostgit.ConfigKey("filter", "smudge", "lfs"))
    assert got.as_dict() == {"code": "config-key:filter.smudge",
                             "config": {"section": "filter", "name": "smudge",
                                        "subsection": "lfs"}}
    assert hostgit.Refused("symlink").as_dict() == {"code": "symlink",
                                                    "config": None}


@pytest.mark.parametrize("key", TEXT_KEYS)
def test_no_sink_carries_the_userinfo_subsection_of_a_structured_refusal(
        home, caplog, key, monkeypatch):
    repo = fake_repo(home / "r")
    rec = Recorder()
    rec.answer(f"{key}\nx\0")
    monkeypatch.setattr(hostgit, "_spawn", rec)
    with caplog.at_level("WARNING", logger=hostgit.log.name):
        got = hostgit.project(repo)
    assert isinstance(got, hostgit.Refused) and got.config is not None
    assert got.config.subsection is None
    sinks = [repr(got), str(got.as_dict()), *(c for _, c in hostgit.refusals()),
             *(r.getMessage() for r in caplog.records)]
    for sink in sinks:
        assert SECRET not in sink and "TOKEN123" not in sink


def test_a_lfs_subsection_is_in_the_vocabulary_and_survives_the_gate(home,
                                                                     monkeypatch):
    repo = fake_repo(home / "r")
    rec = Recorder()
    rec.answer("filter.lfs.smudge\ngit-lfs smudge\0")
    monkeypatch.setattr(hostgit, "_spawn", rec)
    got = hostgit.project(repo)
    assert got.config == hostgit.ConfigKey("filter", "smudge", "lfs")
    assert got.reason == "config-key:filter.smudge"


# ---- a transient listing failure is not a verdict --------------------------------


def test_a_failed_listing_is_not_memoized_so_the_next_call_asks_git_again(
        home, monkeypatch):
    repo = fake_repo(home / "r")
    rec = Recorder()
    rec.answer("", rc=128, stderr="fatal: busy")
    monkeypatch.setattr(hostgit, "_spawn", rec)
    assert hostgit.project(repo) == hostgit.Refused("config-unreadable")
    rec.answer("core.filemode\ntrue\0")
    assert isinstance(hostgit.project(repo), hostgit.Checkout)
    assert len(rec.calls) == 2


def test_a_timeout_is_not_memoized_either(home, monkeypatch):
    repo = fake_repo(home / "r")
    rec = Recorder()
    rec.raises = subprocess.TimeoutExpired("git", 2)
    monkeypatch.setattr(hostgit, "_spawn", rec)
    assert hostgit.project(repo) == hostgit.Refused("config-unreadable")
    rec.raises = None
    assert isinstance(hostgit.project(repo), hostgit.Checkout)
