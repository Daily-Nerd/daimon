"""Team sidecar sync (#113): init/sync/status against REAL git and LOCAL bare
remotes under tmp (fast, deterministic — the same two-clones-one-bare shape the
sync spike used). No test ever talks to a network remote.

The autouse conftest fixture already points DAIMON_TEAM_DIR under tmp, so no
test can touch the developer's real ~/.daimon/team.
"""

import json
import os
import subprocess
import time

import pytest

from daimon_briefing import cli, config, hostgit, store, teamproject, teamsync
from daimon_briefing.surfaces import Writer

pytestmark = pytest.mark.usefixtures("attended")


def _git(cwd, *args) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True, capture_output=True, text=True, timeout=30,
    )


@pytest.fixture(autouse=True)
def _git_isolation(monkeypatch):
    """Keep the host's git config (signing, hooks, odd defaults) out of every
    repo these tests create — commits must be deterministic everywhere."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")


@pytest.fixture
def bare_remote(tmp_path):
    """A LOCAL bare repo standing in for the private team sidecar remote."""
    bare = tmp_path / "origin" / "team-mem.git"
    bare.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "init", "--bare", "-b", "main", str(bare)],
        check=True, capture_output=True, timeout=30,
    )
    return bare


def _seed_remote(bare, tmp_path) -> None:
    """Give the bare remote a root commit (a non-empty remote to clone)."""
    seed = tmp_path / "seed-clone"
    subprocess.run(["git", "clone", str(bare), str(seed)],
                   check=True, capture_output=True, timeout=30)
    (seed / "README.md").write_text("seeded\n", encoding="utf-8")
    _git(seed, "add", "README.md")
    _git(seed, "-c", "user.name=Seed", "-c", "user.email=seed@x", "commit", "-m", "seed")
    _git(seed, "push", "origin", "HEAD")


def _bare_files(bare) -> set:
    """Paths present in the remote's HEAD tree."""
    proc = subprocess.run(
        ["git", "-C", str(bare), "ls-tree", "-r", "--name-only", "HEAD"],
        capture_output=True, text=True, timeout=30,
    )
    return set(proc.stdout.split())


# ---- remote_slug ----


def test_remote_slug_munges_scheme_and_git_suffix():
    assert teamsync.remote_slug("https://github.com/org/team-mem.git") == \
        "github-com-org-team-mem"


def test_remote_slug_handles_scp_style():
    assert teamsync.remote_slug("git@github.com:org/x.git") == "git-github-com-org-x"


def test_remote_slug_rejects_empty():
    with pytest.raises(teamsync.TeamError):
        teamsync.remote_slug("   ")


# ---- daimon team init ----


def test_init_clones_seeded_remote(bare_remote, tmp_path, monkeypatch):
    _seed_remote(bare_remote, tmp_path)
    dest = teamsync.init(str(bare_remote))
    assert dest == config.team_dir() / teamsync.remote_slug(str(bare_remote))
    assert (dest / ".git").exists()
    assert (dest / "README.md").read_text(encoding="utf-8") == "seeded\n"


def test_init_empty_remote_seeds_root_commit_and_pushes(bare_remote):
    dest = teamsync.init(str(bare_remote))
    # unborn-branch handling: a README stub root commit exists locally AND on
    # the remote, so every later sync has a branch to ls-remote against.
    assert (dest / "README.md").exists()
    assert "README.md" in _bare_files(bare_remote)


def test_init_existing_dir_errors_with_hint(bare_remote):
    slug = teamsync.remote_slug(str(bare_remote))
    dest = config.team_dir() / slug
    dest.mkdir(parents=True)
    with pytest.raises(teamsync.TeamError, match="already"):
        teamsync.init(str(bare_remote))


def test_init_bad_clone_target_errors(tmp_path):
    with pytest.raises(teamsync.TeamError, match="clone failed"):
        teamsync.init(str(tmp_path / "no-such-remote.git"))


# ---- daimon team sync: commit own files, push, graceful no-ops ----


def _write_team_file(sidecar, author_slug, name, payload=None):
    d = sidecar / "authors" / author_slug
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(
        json.dumps(payload or {"session_id": name, "author": author_slug}),
        encoding="utf-8",
    )


def test_sync_commits_and_pushes_own_new_files(bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_team_file(sidecar, "Ada", "S1.json")
    r = teamsync.sync_remote(sidecar)
    assert r["committed"] == 1
    assert r["pushed"] is True
    assert "authors/Ada/S1.json" in _bare_files(bare_remote)
    # mechanical commit message
    subject = _git(sidecar, "log", "-1", "--format=%s").stdout.strip()
    assert subject == "sync: Ada 1 checkpoint(s)"


def test_sync_publishes_a_forget_rewrite_of_an_own_file(
        bare_remote, monkeypatch):
    """#600 slice A: store.scrub_team_copies rewrites own mirror files in
    place; the NEXT sync must publish that modification like any own-file
    change (`git add` on the own-author pathspec stages modifications, not
    only additions). Pin it so a future 'new files only' optimization
    cannot silently strand scrubbed state locally."""
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_team_file(sidecar, "Ada", "S1.json",
                     {"session_id": "S1", "author": "Ada",
                      "secret": "the payroll token"})
    assert teamsync.sync_remote(sidecar)["pushed"] is True
    # forget-time rewrite of the same file (scrub in place, no delete)
    path = sidecar / "authors" / "Ada" / "S1.json"
    path.write_text(json.dumps({"session_id": "S1", "author": "Ada",
                                "secret": "[gone]"}), encoding="utf-8")
    r = teamsync.sync_remote(sidecar)
    assert r["committed"] == 1 and r["pushed"] is True
    blob = subprocess.run(
        ["git", "-C", str(bare_remote), "show", "HEAD:authors/Ada/S1.json"],
        capture_output=True, text=True, timeout=30).stdout
    assert "payroll token" not in blob
    assert "[gone]" in blob


def test_sync_never_touches_other_authors_paths(bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_team_file(sidecar, "Ada", "S1.json")
    _write_team_file(sidecar, "Bob", "S9.json")  # a stray foreign file
    r = teamsync.sync_remote(sidecar)
    assert r["committed"] == 1
    # Bob's file was neither committed nor pushed — still untracked.
    status = _git(sidecar, "status", "--porcelain").stdout
    assert "?? authors/Bob/" in status
    assert "authors/Bob/S9.json" not in _bare_files(bare_remote)


def test_sync_commit_excludes_prestaged_unrelated_paths(bare_remote, monkeypatch):
    # #144: a bare `git commit` sweeps EVERYTHING in the index. If anything
    # unrelated was pre-staged in the sidecar when a sync fires, it must NOT be
    # published to the team branch, must NOT inflate the reported count, and
    # must still be staged (exactly as the user left it) after the sync.
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    (sidecar / "notes.txt").write_text("not for the team\n", encoding="utf-8")
    _git(sidecar, "add", "--", "notes.txt")
    _write_team_file(sidecar, "Ada", "S1.json")
    r = teamsync.sync_remote(sidecar)
    assert r["committed"] == 1        # own-dir count, not index-wide
    committed = set(
        _git(sidecar, "diff", "--name-only", "HEAD~1", "HEAD").stdout.split()
    )
    assert committed == {"authors/Ada/S1.json"}
    assert "notes.txt" not in _bare_files(bare_remote)
    staged = _git(sidecar, "diff", "--cached", "--name-only").stdout.split()
    assert staged == ["notes.txt"]    # pre-staged entry survives untouched


def _write_nested_team_file(sidecar, logical, author_slug, name, payload=None):
    """Lay down a #200 nested-era file: projects/<logical…>/authors/<slug>/<name>."""
    d = sidecar.joinpath("projects", *logical.split("/"), "authors", author_slug)
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(
        json.dumps(payload or {"session_id": name, "author": author_slug}),
        encoding="utf-8",
    )


def test_sync_stages_own_files_in_both_eras(bare_remote, monkeypatch):
    # #200: own files land flat (legacy era) AND nested at any depth under
    # projects/ — sync must commit both, and never another author's files.
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_team_file(sidecar, "Ada", "S1.json")
    _write_nested_team_file(sidecar, "core/api", "Ada", "S2.json")
    _write_nested_team_file(sidecar, "core/cosmo/dusters/finance-1", "Ada", "S3.json")
    _write_nested_team_file(sidecar, "core/api", "Bob", "S9.json")
    r = teamsync.sync_remote(sidecar)
    assert r["committed"] == 3
    published = _bare_files(bare_remote)
    assert "authors/Ada/S1.json" in published
    assert "projects/core/api/authors/Ada/S2.json" in published
    assert "projects/core/cosmo/dusters/finance-1/authors/Ada/S3.json" in published
    # Bob's nested file was neither committed nor pushed — still untracked.
    status = _git(sidecar, "status", "--porcelain").stdout
    assert "?? projects/core/api/authors/Bob/" in status
    assert "projects/core/api/authors/Bob/S9.json" not in published


def test_sync_nested_only_no_flat_dir(bare_remote, monkeypatch):
    # A sidecar born after #200 may have NO flat authors/ dir at all.
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_nested_team_file(sidecar, "core/api", "Ada", "S1.json")
    r = teamsync.sync_remote(sidecar)
    assert r["committed"] == 1
    assert "projects/core/api/authors/Ada/S1.json" in _bare_files(bare_remote)


def test_sync_failed_add_aborts_commit(bare_remote, monkeypatch):
    # #144: if staging the own dir fails, committing would publish whatever
    # stale state the index happens to hold — abort instead.
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_team_file(sidecar, "Ada", "S1.json")
    real_git = teamsync._git

    def failing_add(cwd, *args, **kwargs):
        if args and args[0] == "add":
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="add failed")
        return real_git(cwd, *args, **kwargs)

    monkeypatch.setattr(teamsync, "_git", failing_add)
    r = teamsync.sync_remote(sidecar)
    assert r["committed"] == 0


def test_sync_nothing_to_do_is_clean_noop(bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_team_file(sidecar, "Ada", "S1.json")
    teamsync.sync_remote(sidecar)
    r = teamsync.sync_remote(sidecar)  # second run: nothing new anywhere
    assert r["committed"] == 0
    assert r["pushed"] is False
    assert r["warnings"] == []


def test_sync_offline_commits_locally_and_degrades(bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_team_file(sidecar, "Ada", "S1.json")
    # Simulate going offline: the remote vanishes out from under the clone.
    offline = bare_remote.with_name("gone.git")
    bare_remote.rename(offline)
    r = teamsync.sync_remote(sidecar)
    assert r["committed"] == 1        # local commit still lands
    assert r["pushed"] is False
    assert any("offline" in n for n in r["notes"])
    assert r["warnings"] == []        # offline is a note, not an alarm


def test_cli_team_sync_no_remotes_rc0(capsys):
    assert cli.main(["team", "sync"]) == 0
    out = capsys.readouterr().out
    assert "nothing to sync" in out


# ---- #620 item 1: --apply-forget's refusal precedes any sync side effect ---


def test_apply_forget_refusal_precedes_commit_and_push(
        bare_remote, monkeypatch, capsys):
    """The gate used to be checked AFTER `teamsync.sync()` had already
    committed and pushed this machine's own pending files, so a caller could
    not tell "refused" from "applied, nothing new" — both looked like an
    ordinary sync plus a stderr warning at rc 0. The refusal must now land
    before sync runs at all: the pending own file stays uncommitted and
    unpushed, and the CLI returns a distinct non-zero code."""
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    monkeypatch.delenv("DAIMON_TEAM_APPLY_FORGET", raising=False)
    sidecar = teamsync.init(str(bare_remote))
    _write_team_file(sidecar, "Ada", "S1.json")
    rc = cli.main(["team", "sync", "--apply-forget"])
    assert rc != 0, "a refusal must not report success"
    err = capsys.readouterr().err
    assert "DAIMON_TEAM_APPLY_FORGET" in err
    status = _git(sidecar, "status", "--porcelain", "-uall").stdout
    assert "authors/Ada/S1.json" in status, \
        "the own pending file must still be uncommitted — sync must not " \
        "have run at all"
    assert "authors/Ada/S1.json" not in _bare_files(bare_remote), \
        "nothing may have reached the remote before the refusal"


# ---- two authors, one bare remote (the spike's clone topology) ----


def _author_sidecar(bare, tmp_path, monkeypatch, author, dirname):
    """Switch identity to `author` (own team dir + DAIMON_AUTHOR) and return
    their sidecar clone, initializing it on first call."""
    monkeypatch.setenv("DAIMON_TEAM_DIR", str(tmp_path / dirname))
    monkeypatch.setenv("DAIMON_AUTHOR", author)
    sidecar = config.team_dir() / teamsync.remote_slug(str(bare))
    if not sidecar.exists():
        return teamsync.init(str(bare))
    return sidecar


def test_two_authors_converge_via_freshness_gate(bare_remote, tmp_path, monkeypatch):
    ada = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "team-a")
    bob = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")

    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "team-a")
    _write_team_file(ada, "Ada", "S1.json")
    assert teamsync.sync_remote(ada)["pushed"] is True

    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")
    _write_team_file(bob, "Bob", "S2.json")
    r = teamsync.sync_remote(bob)
    # Bob's tracking ref is stale -> gate mismatch -> fetch+merge -> push.
    assert r["fetched"] is True
    assert r["pushed"] is True
    assert r["warnings"] == []  # honest authors: no mismatch alarm
    files = _bare_files(bare_remote)
    assert {"authors/Ada/S1.json", "authors/Bob/S2.json"} <= files
    # Ada's checkpoint is now local to Bob's sidecar (visible to read_team).
    assert (bob / "authors" / "Ada" / "S1.json").exists()


def test_push_reject_fetch_merge_push_retry(bare_remote, tmp_path, monkeypatch):
    ada = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "team-a")
    bob = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")

    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "team-a")
    _write_team_file(ada, "Ada", "S1.json")
    assert teamsync.sync_remote(ada)["pushed"] is True

    # Simulate the gate-vs-push race: the gate reports "unchanged" (stale
    # tracking hash) so sync goes straight to push and gets REJECTED, forcing
    # the reject -> fetch+merge -> push retry path.
    real_rev = teamsync._rev
    monkeypatch.setattr(
        teamsync, "_ls_remote",
        lambda sidecar, branch: ("ok", real_rev(sidecar, f"refs/remotes/origin/{branch}")),
    )
    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")
    _write_team_file(bob, "Bob", "S2.json")
    r = teamsync.sync_remote(bob)
    assert r["fetched"] is True   # the reject forced an integrate
    assert r["pushed"] is True    # and the retry landed
    assert {"authors/Ada/S1.json", "authors/Bob/S2.json"} <= _bare_files(bare_remote)


def test_ls_remote_gate_skips_fetch_when_remote_unchanged(bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_team_file(sidecar, "Ada", "S1.json")
    teamsync.sync_remote(sidecar)
    r = teamsync.sync_remote(sidecar)  # remote unchanged since our own push
    assert r["fetched"] is False
    # No object transfer EVER happened: fetch is what creates FETCH_HEAD.
    assert not (sidecar / ".git" / "FETCH_HEAD").exists()


# ---- guard rails ----


def test_remote_history_rewrite_warns_and_touches_nothing(bare_remote, tmp_path, monkeypatch):
    ada = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "team-a")
    _write_team_file(ada, "Ada", "S1.json")
    assert teamsync.sync_remote(ada)["pushed"] is True
    bob = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")

    # Someone rewrites shared history: drop Ada's checkpoint commit and
    # force-push a replacement (daimon itself never does this).
    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "team-a")
    _git(ada, "reset", "--hard", "HEAD~1")
    _write_team_file(ada, "Ada", "S1-rewritten.json")
    _git(ada, "add", "--", "authors/Ada")
    _git(ada, "-c", "user.name=Ada", "-c", "user.email=a@x", "commit", "-m", "rewrite")
    _git(ada, "push", "--force", "origin", "HEAD")
    rewritten_head = subprocess.run(
        ["git", "-C", str(bare_remote), "rev-parse", "HEAD"],
        capture_output=True, text=True, timeout=30,
    ).stdout.strip()

    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")
    before = _git(bob, "rev-parse", "HEAD").stdout.strip()
    r = teamsync.sync_remote(bob)
    assert any("REWRITTEN" in w for w in r["warnings"])
    assert r["pushed"] is False
    # No auto-repair in either direction: Bob's local copy is untouched AND
    # the remote was not "fixed" by a (force-)push from Bob.
    assert _git(bob, "rev-parse", "HEAD").stdout.strip() == before
    assert (bob / "authors" / "Ada" / "S1.json").exists()
    after = subprocess.run(
        ["git", "-C", str(bare_remote), "rev-parse", "HEAD"],
        capture_output=True, text=True, timeout=30,
    ).stdout.strip()
    assert after == rewritten_head


def test_author_vs_committer_mismatch_warns(bare_remote, tmp_path, monkeypatch):
    mallory = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Mallory", "team-m")
    bob = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")

    # Mallory stamps someone ELSE's name into the checkpoint JSON but the git
    # commit (free provenance) says Mallory.
    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Mallory", "team-m")
    _write_team_file(mallory, "Mallory", "S1.json",
                     payload={"session_id": "S1", "author": "Ada"})
    assert teamsync.sync_remote(mallory)["pushed"] is True

    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")
    r = teamsync.sync_remote(bob)
    assert any(
        "author mismatch" in w and "Ada" in w and "Mallory" in w
        for w in r["warnings"]
    )
    # Surfaced, not blocked: the file still arrived.
    assert (bob / "authors" / "Mallory" / "S1.json").exists()


# ---- dual-write routing (#111 -> #113): one real remote takes over 'local' ----


def _checkpoint(session_id):
    return {"session_id": session_id, "working_context": {"active_topic":
            {"text": "t", "trust": "inferred"}, "open_questions": [],
            "recent_decisions": []}}


def test_dual_write_routes_into_single_remote_sidecar(bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    monkeypatch.setenv("DAIMON_TEAM", "1")
    # #279: membership is default-closed — explicit DAIMON_TEAM_PROJECT intent
    # grants it (and, as tier-1 resolution, also names the nested path).
    monkeypatch.setenv("DAIMON_TEAM_PROJECT", "repo-x")
    sidecar = teamsync.init(str(bare_remote))
    store.write_checkpoint("S-r", _checkpoint("S-r"), project_dir="/repo/x", writer=Writer.HUMAN)
    assert (sidecar / "projects" / "repo-x" / "authors" / "Ada" / "S-r.json").exists()
    assert not (config.team_dir() / "local").exists()


def test_dual_write_multiple_remotes_keeps_local(bare_remote, tmp_path, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    monkeypatch.setenv("DAIMON_TEAM", "1")
    teamsync.init(str(bare_remote))
    second = tmp_path / "origin" / "other.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(second)],
                   check=True, capture_output=True, timeout=30)
    teamsync.init(str(second))
    store.write_checkpoint("S-l", _checkpoint("S-l"), project_dir="/repo/x", writer=Writer.HUMAN)
    # Ambiguous routing -> the documented 'local' fallback, not a guess.
    assert (config.team_dir() / "local" / "authors" / "Ada" / "S-l.json").exists()


# ---- CLI: team init/status + the ONE team line in `daimon status` ----


def test_cli_team_init_rc1_on_existing_dir(bare_remote, capsys):
    assert cli.main(["team", "init", str(bare_remote)]) == 0
    assert cli.main(["team", "init", str(bare_remote)]) == 1
    assert "already initialized" in capsys.readouterr().err


def test_cli_team_status_freshness_unpushed_authors(bare_remote, monkeypatch, capsys):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_team_file(sidecar, "Ada", "S1.json")
    _git(sidecar, "add", "--", "authors/Ada")
    _git(sidecar, "-c", "user.name=Ada", "-c", "user.email=a@x",
         "commit", "-m", "unpushed")
    assert cli.main(["team", "status"]) == 0
    out = capsys.readouterr().out
    assert teamsync.remote_slug(str(bare_remote)) in out
    assert "fresh" in out              # ls-remote hash matches tracking ref
    assert "1 unpushed" in out
    assert "Ada" in out
    assert "pending" not in out        # nothing uncommitted: wording unchanged


# ---- pending checkpoints: uncommitted own-author files (#217) --------------
#
# #217: `_unpushed_count` only sees commits ahead of tracking. A checkpoint
# JSON dual-written into the sidecar sits uncommitted (own-author files are
# staged+committed later, by `_commit_own`) and was invisible to both `daimon
# team status` and the `daimon status` team line — "fresh, 0 unpushed" while a
# file sat on disk unaccounted for. `_pending_count` closes that gap by
# counting `git status --porcelain` entries under the own-author dirs.


def test_pending_count_zero_when_no_own_dir(bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    assert teamsync._pending_count(sidecar) == 0


def test_pending_count_counts_uncommitted_own_files(bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_team_file(sidecar, "Ada", "S1.json")
    _write_team_file(sidecar, "Ada", "S2.json")
    assert teamsync._pending_count(sidecar) == 2


def test_pending_count_counts_nested_era_files(bare_remote, monkeypatch):
    # #200: nested-era files (projects/**/authors/<own>/) count too.
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_nested_team_file(sidecar, "core/api", "Ada", "S1.json")
    assert teamsync._pending_count(sidecar) == 1


def test_pending_count_ignores_other_authors_files(bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_team_file(sidecar, "Bob", "S9.json")
    assert teamsync._pending_count(sidecar) == 0


def test_pending_count_zero_after_commit(bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_team_file(sidecar, "Ada", "S1.json")
    teamsync.sync_remote(sidecar)  # _commit_own lands it
    assert teamsync._pending_count(sidecar) == 0


def test_pending_count_fails_open_on_git_error(bare_remote, monkeypatch):
    # Fail-open (matches the rest of the module's style): a git error must
    # never surface as a crash or a false alarm.
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_team_file(sidecar, "Ada", "S1.json")
    real_git = teamsync._git

    def failing_status(cwd, *args, **kwargs):
        if args and args[0] == "status":
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="status failed")
        return real_git(cwd, *args, **kwargs)

    monkeypatch.setattr(teamsync, "_git", failing_status)
    assert teamsync._pending_count(sidecar) == 0


def test_team_status_row_includes_pending(bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_team_file(sidecar, "Ada", "S1.json")
    rows = teamsync.team_status()
    assert rows[0]["pending"] == 1


def test_status_line_includes_pending_only_when_nonzero(bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    assert "pending" not in teamsync.status_line()
    _write_team_file(sidecar, "Ada", "S1.json")
    assert "1 pending" in teamsync.status_line()


def test_cli_team_status_reports_pending_checkpoints(bare_remote, monkeypatch, capsys):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_team_file(sidecar, "Ada", "S1.json")  # uncommitted: pending, not unpushed
    assert cli.main(["team", "status"]) == 0
    out = capsys.readouterr().out
    assert "0 unpushed" in out
    assert "1 pending checkpoint(s)" in out
    assert "daimon team sync" in out


def test_status_authors_seen_includes_nested(bare_remote, monkeypatch):
    # #200: authors who only ever wrote in the nested era must still count.
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_team_file(sidecar, "Ada", "S1.json")
    _write_nested_team_file(sidecar, "core/api", "Bob", "S2.json")
    rows = teamsync.team_status()
    assert rows[0]["authors"] == ["Ada", "Bob"]


def test_team_status_warns_on_broken_config(bare_remote, monkeypatch, capsys):
    # #200: a broken daimon-team.toml fails open (config treated as absent),
    # but the parse error must surface in `daimon team status`.
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    (sidecar / "daimon-team.toml").write_text("[projects.\nbroken", encoding="utf-8")
    rows = teamsync.team_status()
    assert rows[0]["config_warning"]
    assert cli.main(["team", "status"]) == 0
    assert "daimon-team.toml" in capsys.readouterr().out


def test_team_status_no_warning_on_valid_or_missing_config(bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    rows = teamsync.team_status()
    assert rows[0]["config_warning"] is None  # missing file: no false alarm
    (sidecar / "daimon-team.toml").write_text(
        '[projects."core/x"]\nrepos = ["https://github.com/org/x"]\n',
        encoding="utf-8",
    )
    rows = teamsync.team_status()
    assert rows[0]["config_warning"] is None


def test_cli_team_status_no_remote(capsys):
    assert cli.main(["team", "status"]) == 0
    assert "no team remote configured" in capsys.readouterr().out


def test_daimon_status_gains_team_line_when_remote_exists(bare_remote, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    teamsync.init(str(bare_remote))
    cli.main(["status", "--project", str(tmp_path)])
    out = capsys.readouterr().out
    team_lines = [ln for ln in out.splitlines() if ln.startswith("team: ")]
    assert len(team_lines) == 1        # exactly ONE objective line
    assert "1 remote" in team_lines[0]
    assert "0 unpushed" in team_lines[0]


# ---- #620 item 3: the standing --apply-forget consent is an armed, ---------
# ---- irreversible, machine-wide state and appears in no status surface ----


def test_status_line_silent_on_apply_forget_by_default(bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    teamsync.init(str(bare_remote))
    monkeypatch.delenv("DAIMON_TEAM_APPLY_FORGET", raising=False)
    assert "APPLY_FORGET" not in teamsync.status_line()


def test_status_line_flags_apply_forget_armed(bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    teamsync.init(str(bare_remote))
    monkeypatch.setenv("DAIMON_TEAM_APPLY_FORGET", "1")
    assert "DAIMON_TEAM_APPLY_FORGET" in teamsync.status_line()


def test_daimon_status_team_line_flags_armed_apply_forget(
        bare_remote, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    monkeypatch.setenv("DAIMON_TEAM_APPLY_FORGET", "1")
    teamsync.init(str(bare_remote))
    cli.main(["status", "--project", str(tmp_path)])
    out = capsys.readouterr().out
    team_lines = [ln for ln in out.splitlines() if ln.startswith("team: ")]
    assert len(team_lines) == 1
    assert "DAIMON_TEAM_APPLY_FORGET" in team_lines[0]


def test_cli_team_status_shows_armed_apply_forget(bare_remote, monkeypatch, capsys):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    monkeypatch.setenv("DAIMON_TEAM_APPLY_FORGET", "1")
    teamsync.init(str(bare_remote))
    assert cli.main(["team", "status"]) == 0
    assert "DAIMON_TEAM_APPLY_FORGET" in capsys.readouterr().out


def test_cli_team_status_silent_when_apply_forget_not_armed(
        bare_remote, monkeypatch, capsys):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    monkeypatch.delenv("DAIMON_TEAM_APPLY_FORGET", raising=False)
    teamsync.init(str(bare_remote))
    assert cli.main(["team", "status"]) == 0
    assert "DAIMON_TEAM_APPLY_FORGET" not in capsys.readouterr().out


def test_cli_team_status_names_a_sidecar_that_fails_the_ownership_check(
        bare_remote, capsys):
    dest = teamsync.init(str(bare_remote))
    assert cli.main(["team", "status"]) == 0
    assert "writable by group or others" not in capsys.readouterr().out
    (dest / ".git").chmod(0o775)
    assert cli.main(["team", "status"]) == 0
    out = capsys.readouterr().out
    assert f"warning: sidecar .git {dest / '.git'} is writable by group or others" in out
    rows = teamsync.team_status()
    assert "writable" in rows[0]["ownership_warning"]


def test_cli_team_status_shows_armed_even_with_no_git(monkeypatch, capsys):
    """The env var is machine-wide and does not depend on git being on
    PATH, so this early-return branch must carry the armed line too."""
    monkeypatch.setenv("DAIMON_TEAM_APPLY_FORGET", "1")
    monkeypatch.setattr(teamsync, "git_available", lambda: False)
    assert cli.main(["team", "status"]) == 0
    out = capsys.readouterr().out
    assert "git not found on PATH" in out
    assert "DAIMON_TEAM_APPLY_FORGET" in out


def test_cli_team_status_shows_armed_even_with_no_remote(monkeypatch, capsys):
    """The consent is a machine-wide env var, independent of whether a
    remote is configured yet — it stays dangerous even then, because
    `apply_foreign_tombstones` reads whatever remotes show up later."""
    monkeypatch.setenv("DAIMON_TEAM_APPLY_FORGET", "1")
    assert cli.main(["team", "status"]) == 0
    out = capsys.readouterr().out
    assert "no team remote configured" in out
    assert "DAIMON_TEAM_APPLY_FORGET" in out


def test_daimon_status_silent_when_team_unused(tmp_path, capsys):
    cli.main(["status", "--project", str(tmp_path)])
    out = capsys.readouterr().out
    assert "team:" not in out          # no remote -> no line, no false alarms


def test_cli_team_sync_git_absent_rc0(monkeypatch, capsys):
    monkeypatch.setattr(hostgit.shutil, "which", lambda _name: None)
    assert cli.main(["team", "sync"]) == 0
    assert "git not found" in capsys.readouterr().out


# ---- review hardening: URL injection + wedged-sidecar recovery ----


@pytest.mark.parametrize("url", [
    "-owned", "--upload-pack=/tmp/evil", "ext::sh -c whoami", "fd::17",
])
def test_init_rejects_option_and_transport_injection(url, monkeypatch):
    # Option-shaped URLs reach `git clone` argv where git parses them as flags
    # (--upload-pack is the classic RCE shape); ext::/fd:: transports execute
    # arbitrary commands. init must reject them BEFORE any subprocess runs.
    def no_subprocess(*a, **k):
        raise AssertionError("subprocess must not run for a rejected URL")
    monkeypatch.setattr(teamsync.subprocess, "run", no_subprocess)
    with pytest.raises(teamsync.TeamError):
        teamsync.init(url)


def test_sync_recovers_from_leftover_merge_state(bare_remote, tmp_path):
    # A timeout mid-merge leaves MERGE_HEAD behind; every later sync used to
    # fail on it forever. sync_remote must recover (abort) or surface a manual
    # hint — never raise, never stay silently wedged.
    _seed_remote(bare_remote, tmp_path)
    dest = teamsync.init(str(bare_remote))
    head = subprocess.run(["git", "-C", str(dest), "rev-parse", "HEAD"],
                          capture_output=True, text=True, timeout=30).stdout.strip()
    (dest / ".git" / "MERGE_HEAD").write_text(head + "\n", encoding="utf-8")
    (dest / ".git" / "MERGE_MSG").write_text("wedged\n", encoding="utf-8")
    report = teamsync.sync_remote(dest)
    assert not (dest / ".git" / "MERGE_HEAD").exists() or any(
        "merge" in w.lower() for w in report["warnings"]
    ), "wedged merge state neither recovered nor surfaced"


def test_sync_removes_stale_index_lock_keeps_fresh(bare_remote, tmp_path):
    _seed_remote(bare_remote, tmp_path)
    dest = teamsync.init(str(bare_remote))
    lock = dest / ".git" / "index.lock"

    # Stale lock (ancient mtime): a crashed git left it — remove and note.
    lock.write_text("", encoding="utf-8")
    os.utime(lock, (time.time() - 3600, time.time() - 3600))
    report = teamsync.sync_remote(dest)
    assert not lock.exists(), "stale index.lock not cleaned"

    # Fresh lock (live concurrent sync, scar 0002): must NOT be deleted.
    lock.write_text("", encoding="utf-8")
    report = teamsync.sync_remote(dest)
    assert lock.exists(), "live index.lock must not be stolen"
    assert isinstance(report, dict)  # degraded, never raised


# ---- #136: git timeouts degrade offline, non-interactive credentials ----


def test_git_timeout_returns_failed_completedprocess_not_raise(tmp_path, monkeypatch):
    # TimeoutExpired subclasses SubprocessError (NOT OSError), so it would slip
    # past every caller's OSError catch. _git must convert it into the same
    # rc != 0 shape the offline/TeamError paths already handle — never raise.
    def boom(argv, *a, **k):
        raise subprocess.TimeoutExpired(cmd=argv, timeout=k.get("timeout", 1))
    monkeypatch.setattr(teamsync.subprocess, "run", boom)
    proc = teamsync._git(tmp_path, "ls-remote", "origin")
    assert isinstance(proc, subprocess.CompletedProcess)
    assert proc.returncode != 0
    assert "timed out" in (proc.stderr or "")


def test_git_calls_are_non_interactive(tmp_path, monkeypatch):
    # A private remote with no cached creds must fail fast, not block on git's
    # interactive credential prompt until the timeout fires.
    captured = {}
    real_run = subprocess.run

    def spy(argv, *a, **k):
        captured.update(k)
        captured["argv"] = argv
        return real_run(argv, *a, **k)

    monkeypatch.setattr(teamsync.subprocess, "run", spy)
    teamsync._git(tmp_path, "rev-parse", "HEAD")
    assert captured["env"]["GIT_TERMINAL_PROMPT"] == "0"
    assert captured["stdin"] is subprocess.DEVNULL
    assert captured["capture_output"] is True  # existing kwargs preserved, not clobbered
    assert captured["text"] is True


def test_sync_remote_offline_on_timeout_never_raises(bare_remote, monkeypatch):
    # The "never raises / lands offline" contract must hold under a hung remote,
    # not just under a clean rc != 0 (which the offline test already covers).
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    _write_team_file(sidecar, "Ada", "S1.json")

    def timeout_run(argv, *a, **k):
        raise subprocess.TimeoutExpired(cmd=argv, timeout=k.get("timeout", 1))

    monkeypatch.setattr(teamsync.subprocess, "run", timeout_run)
    r = teamsync.sync_remote(sidecar)  # must NOT raise
    assert isinstance(r, dict)
    assert any("offline" in n for n in r["notes"])
    assert r["pushed"] is False


def test_cli_team_sync_rc0_on_timeout(bare_remote, monkeypatch):
    # End-to-end: a hung remote degrades to rc 0, never a traceback + crash.
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    teamsync.init(str(bare_remote))

    def timeout_run(argv, *a, **k):
        raise subprocess.TimeoutExpired(cmd=argv, timeout=k.get("timeout", 1))

    monkeypatch.setattr(teamsync.subprocess, "run", timeout_run)
    assert cli.main(["team", "sync"]) == 0


def test_init_clone_timeout_surfaces_teamerror(tmp_path, monkeypatch):
    # init's contract is a clean TeamError on failure — a clone timeout must
    # surface there, not as a raw TimeoutExpired traceback.
    real_run = subprocess.run

    def maybe_timeout(argv, *a, **k):
        if "clone" in argv:
            raise subprocess.TimeoutExpired(cmd=argv, timeout=k.get("timeout", 1))
        return real_run(argv, *a, **k)

    monkeypatch.setattr(teamsync.subprocess, "run", maybe_timeout)
    with pytest.raises(teamsync.TeamError, match="clone failed"):
        teamsync.init(str(tmp_path / "some-remote.git"))


def test_merge_works_without_any_git_identity(bare_remote, tmp_path, monkeypatch):
    # CI runners have NO git identity and auto-detect fails ("(none)" hostname);
    # macOS auto-detects, which masked this locally. Reproduce CI exactly:
    # a global config that forbids auto-detection and carries no identity.
    # The integrate merge must fall back to a daimon-derived identity like
    # _commit does — otherwise every fetch+merge fails only on CI.
    strict = tmp_path / "strict-gitconfig"
    strict.write_text("[user]\n\tuseConfigOnly = true\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(strict))

    _seed_remote(bare_remote, tmp_path)
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    ada = teamsync.init(str(bare_remote))
    # Someone else pushes → ada's tracking ref goes stale → her sync must
    # fetch + MERGE (a commit needing identity) and then push.
    seed = tmp_path / "seed-clone"
    (seed / "poke.txt").write_text("x\n", encoding="utf-8")
    _git(seed, "add", "poke.txt")
    _git(seed, "-c", "user.name=Seed", "-c", "user.email=seed@x", "commit", "-m", "poke")
    _git(seed, "push", "origin", "HEAD")

    (ada / "authors" / "ada").mkdir(parents=True, exist_ok=True)
    (ada / "authors" / "ada" / "S1.json").write_text(
        json.dumps({"session_id": "S1", "author": "ada"}), encoding="utf-8")
    report = teamsync.sync_remote(ada)
    assert report["pushed"] is True, report


# ---- #279: init seeds the scope config; team status surfaces scope ----


def _project_with_origin(tmp_path, origin):
    proj = tmp_path / "proj"
    proj.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(proj)],
                   check=True, capture_output=True, timeout=30)
    if origin:
        subprocess.run(["git", "-C", str(proj), "remote", "add", "origin", origin],
                       check=True, capture_output=True, timeout=30)
    return proj


def test_init_seeds_scope_config_from_project_origin(bare_remote, tmp_path):
    # A FRESH team (empty remote) is born scoped to the project that ran
    # `daimon team init` — new setups stay zero-touch under default-closed.
    proj = _project_with_origin(tmp_path, "https://github.com/org/alpha")
    dest = teamsync.init(str(bare_remote), project_dir=proj)
    toml_path = dest / teamproject.CONFIG_NAME
    assert toml_path.exists()
    assert "github.com/org/alpha" in toml_path.read_text(encoding="utf-8").lower()
    assert teamproject.CONFIG_NAME in _bare_files(bare_remote)  # rode the seed push


def test_init_without_origin_seeds_scope_template(bare_remote, tmp_path):
    proj = tmp_path / "no-origin-proj"
    proj.mkdir()
    dest = teamsync.init(str(bare_remote), project_dir=proj)
    text = (dest / teamproject.CONFIG_NAME).read_text(encoding="utf-8")
    assert "[scope]" in text  # template — the human fills repos in


def test_init_established_remote_keeps_architect_config(bare_remote, tmp_path):
    # Joining an ESTABLISHED sidecar must never overwrite (or add) config —
    # the architect owns daimon-team.toml after birth.
    seed = tmp_path / "seed-clone2"
    subprocess.run(["git", "clone", str(bare_remote), str(seed)],
                   check=True, capture_output=True, timeout=30)
    (seed / teamproject.CONFIG_NAME).write_text(
        '[scope]\nrepos = ["https://github.com/org/established"]\n',
        encoding="utf-8")
    _git(seed, "add", teamproject.CONFIG_NAME)
    _git(seed, "-c", "user.name=Arch", "-c", "user.email=a@x", "commit", "-m", "cfg")
    _git(seed, "push", "origin", "HEAD")
    proj = _project_with_origin(tmp_path, "https://github.com/me/other")
    dest = teamsync.init(str(bare_remote), project_dir=proj)
    text = (dest / teamproject.CONFIG_NAME).read_text(encoding="utf-8")
    assert "org/established" in text
    assert "me/other" not in text


def test_team_status_row_includes_scope(bare_remote, monkeypatch, tmp_path):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    proj = _project_with_origin(tmp_path, "https://github.com/org/alpha")
    teamsync.init(str(bare_remote), project_dir=proj)
    rows = teamsync.team_status()
    assert rows[0]["scope"] == ["github.com/org/alpha"]


def test_cli_team_status_warns_when_scope_empty(bare_remote, monkeypatch, capsys):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    teamsync.init(str(bare_remote))  # no project: template config, empty scope
    assert cli.main(["team", "status"]) == 0
    out = capsys.readouterr().out
    assert "scope" in out
    assert "receives no checkpoints" in out


def test_cli_team_status_lists_scope_repos(bare_remote, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    proj = _project_with_origin(tmp_path, "https://github.com/org/alpha")
    teamsync.init(str(bare_remote), project_dir=proj)
    assert cli.main(["team", "status"]) == 0
    assert "github.com/org/alpha" in capsys.readouterr().out


def test_init_refuses_a_project_path_with_the_reserved_segment(
        bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_TEAM_PROJECT", "squad/authors/census")
    with pytest.raises(teamsync.TeamError, match="authors"):
        teamsync.init(str(bare_remote), project_dir=bare_remote.parent)
    assert not (config.team_dir() / teamsync.remote_slug(str(bare_remote))).exists()


# ---- PR 13 (D6): a quarantine crosses the sidecar and comes back ----


def test_a_quarantine_is_published_synced_withheld_and_released(
        bare_remote, tmp_path, monkeypatch):
    """Ada quarantines through the real verb, sync pushes Ada's author
    directory with the new ledger and no protocol change, Bob's sync pulls it
    and Bob's judge withholds the value; Ada releases, the two syncs repeat and
    it reads again. Bob's recall fingerprint moves both times."""
    from daimon_briefing import normalize, recall, schema, trust, view
    value = "the staging vault password is in the old runbook"
    key = normalize.content_key(value)
    decision = next(f for f in schema.ITEM_FIELDS if f.kind == "decision")
    item = {"text": value, "id": "d-aaaaaa"}
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_TEAM_PROJECT", "squad/census")

    ada = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "team-a")
    bob = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")

    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "team-a")
    tid = trust.propose(text=value, kind="decision", reason="not true",
                        evidence=["issue:1"], channel="cli-tty",
                        project_dir="/p/ada-q")
    assert len(tid.published) == 1 and tid.published.failed == ()
    ledger = ("projects/squad/census/authors/Ada/quarantines.jsonl")
    assert (ada / ledger).exists()
    assert teamsync.sync_remote(ada)["pushed"] is True
    assert ledger in _bare_files(bare_remote), \
        "_commit_own must carry the new ledger with no protocol change"

    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")
    before = recall._fingerprint()
    assert teamsync.sync_remote(bob)["fetched"] is True
    assert (bob / ledger).exists()
    assert store.foreign_quarantines() == {("decision", key)}
    verdict = view.judge(None).verdict(decision, item)
    assert isinstance(verdict, view.Withheld) and verdict.quarantine_id is None
    activated = recall._fingerprint()
    assert activated != before

    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "team-a")
    released = trust.release(tid, channel="cli-tty", project_dir="/p/ada-q")
    assert len(released) == 1 and released.failed == ()
    assert teamsync.sync_remote(ada)["pushed"] is True

    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")
    assert teamsync.sync_remote(bob)["fetched"] is True
    assert store.foreign_quarantines() == frozenset()
    assert isinstance(view.judge(None).verdict(decision, item), view.Visible)
    assert recall._fingerprint() not in (before, activated)


def test_commit_own_stages_the_quarantine_ledger(bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    own = sidecar / "authors" / "Ada"
    own.mkdir(parents=True)
    (own / "quarantines.jsonl").write_text("{}\n", encoding="utf-8")
    report = {"committed": 0, "warnings": []}
    teamsync._commit_own(sidecar, report)
    assert report["committed"] == 1
    assert "authors/Ada/quarantines.jsonl" in _git(
        sidecar, "ls-tree", "-r", "--name-only", "HEAD").stdout.split()


# ---- PR 13 (H5): a published ledger changed by someone else is flagged ------


def _plant_by(sidecar, committer, rel, line):
    """Append `line` to `rel` and commit it as `committer` (a plain git commit,
    the way a member with write access would)."""
    path = sidecar / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "ab") as handle:
        handle.write(line)
    _git(sidecar, "add", "--", rel)
    _git(sidecar, "-c", f"user.name={committer}", "-c", "user.email=m@x",
         "commit", "-m", "edit")


@pytest.mark.parametrize("name", ["quarantines.jsonl", "tombstones.jsonl"])
def test_a_ledger_added_or_edited_by_another_committer_warns(
        bare_remote, tmp_path, monkeypatch, name):
    rel = f"authors/Ada/{name}"
    ada = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "team-a")
    bob = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")
    mallory = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Mallory",
                              "team-m")

    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "team-a")
    _plant_by(ada, "Ada", rel, b'{"ts": "x", "key": "abcd1234"}\n')
    assert teamsync.sync_remote(ada)["pushed"] is True

    # Bob arrives at the honest history: the first pull has no arrival window
    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")
    teamsync.sync_remote(bob)

    # Mallory edits Ada's file (a modification, not an addition)
    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Mallory", "team-m")
    teamsync.sync_remote(mallory)
    _plant_by(mallory, "Mallory", rel, b'{"ts": "y", "key": "ffff0000"}\n')
    assert teamsync.sync_remote(mallory)["pushed"] is True

    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")
    r = teamsync.sync_remote(bob)
    assert any(rel in w and "Ada" in w and "Mallory" in w
               and "not authenticated" in w for w in r["warnings"]), \
        r["warnings"]
    assert (bob / rel).exists(), "a warning, never a block"


def test_a_ledger_published_by_its_owner_never_warns(bare_remote, tmp_path,
                                                     monkeypatch):
    ada = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "team-a")
    bob = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")
    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")
    teamsync.sync_remote(bob)           # arrive before anything exists

    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "team-a")
    rel = "projects/squad/census/authors/Ada/quarantines.jsonl"
    _plant_by(ada, "Ada", rel, b'{"state": "active"}\n')
    assert teamsync.sync_remote(ada)["pushed"] is True
    _plant_by(ada, "Ada", rel, b'{"state": "released"}\n')   # an append
    assert teamsync.sync_remote(ada)["pushed"] is True

    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")
    r = teamsync.sync_remote(bob)
    assert r["fetched"] is True and r["warnings"] == []


def test_a_merge_commit_is_not_blamed_for_the_files_it_carries(
        bare_remote, tmp_path, monkeypatch):
    ada = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "team-a")
    bob = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")
    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")
    teamsync.sync_remote(bob)

    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "team-a")
    _plant_by(ada, "Ada", "authors/Ada/quarantines.jsonl", b'{"a": 1}\n')
    assert teamsync.sync_remote(ada)["pushed"] is True
    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")
    _plant_by(bob, "Bob", "authors/Bob/quarantines.jsonl", b'{"b": 1}\n')
    r = teamsync.sync_remote(bob)       # Bob merges Ada's, pushes the merge
    assert r["warnings"] == []

    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "team-a")
    r = teamsync.sync_remote(ada)       # Ada pulls Bob's file and the merge
    assert r["fetched"] is True and r["warnings"] == []


def test_the_ledger_check_is_quiet_without_a_window_or_on_a_git_failure(
        bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    report = {"warnings": []}
    teamsync._check_ledger_authorship(sidecar, None, "HEAD", report)
    teamsync._check_ledger_authorship(sidecar, "deadbeef", "cafebabe", report)
    assert report["warnings"] == []

    real = teamsync._git
    _plant_by(sidecar, "Mallory", "authors/Ada/quarantines.jsonl", b"{}\n")

    def broken_log(sidecar_, *args, **kw):
        out = real(sidecar_, *args, **kw)
        if args and args[0] == "log":
            return subprocess.CompletedProcess(args, 1, "", "boom")
        return out

    monkeypatch.setattr(teamsync, "_git", broken_log)
    teamsync._check_ledger_authorship(sidecar, "HEAD~1", "HEAD", report)
    assert report["warnings"] == []


def test_a_non_ascii_ledger_path_is_still_checked(bare_remote, tmp_path,
                                                  monkeypatch):
    rel = "authors/Ädä/quarantines.jsonl"
    ada = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ädä", "team-a")
    bob = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")
    mallory = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Mallory",
                              "team-m")
    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ädä", "team-a")
    _plant_by(ada, "Ädä", rel, b'{"a": 1}\n')
    assert teamsync.sync_remote(ada)["pushed"] is True
    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")
    teamsync.sync_remote(bob)
    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Mallory", "team-m")
    teamsync.sync_remote(mallory)
    _plant_by(mallory, "Mallory", rel, b'{"a": 2}\n')
    assert teamsync.sync_remote(mallory)["pushed"] is True
    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Bob", "team-b")
    r = teamsync.sync_remote(bob)
    assert any("Mallory" in w and "Ädä" in w for w in r["warnings"]), \
        r["warnings"]


# ---- #1174: the published ledgers merge by union ----------------------------
#
# Both ledgers are append-only and every author writes only their own file, so
# the one conflict two machines of ONE author can produce is an end-of-file
# one: both appended a line after the same base. git's default driver marks
# that as a conflict and leaves `<<<<<<<` markers, which the reader classifies
# as a torn tail and skips the author. `merge=union` keeps both lines, the
# fold's own semantics. The rule lives in the clone because the conflict
# happens inside the merge `team sync` runs.

_LEDGER = "authors/ada/quarantines.jsonl"


def _raw_clone(bare, path):
    subprocess.run(["git", "clone", "-q", str(bare), str(path)],
                   check=True, capture_output=True, timeout=30)
    return path


def _append_and_commit(clone, rel, line, who="ada"):
    path = clone / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line)
    _git(clone, "add", "--", rel)
    _git(clone, "-c", f"user.name={who}", "-c", "user.email=a@x",
         "commit", "-q", "-m", f"append {rel}")


@pytest.mark.parametrize("with_rule", [True, False])
def test_two_appends_after_one_base_merge_cleanly_only_with_union(
        bare_remote, tmp_path, with_rule):
    """The mechanism, not the file: two clones of one bare remote each append
    one line to the same ledger after the same base. With the rule the merge
    keeps both lines and no markers; without it git reports a conflict (the
    control arm proves the rule is what makes the difference)."""
    seed = _raw_clone(bare_remote, tmp_path / "seed")
    (seed / "README.md").write_text("seeded\n", encoding="utf-8")
    seeds = ["README.md"]
    if with_rule:
        (seed / ".gitattributes").write_text(
            "".join(f"{g} merge=union\n" for g in teamsync.LEDGER_UNION_GLOBS),
            encoding="utf-8")
        seeds.append(".gitattributes")
    _append_and_commit(seed, _LEDGER, '{"event_id": "base"}\n')
    _git(seed, "add", "--", *seeds)
    _git(seed, "-c", "user.name=Seed", "-c", "user.email=s@x",
         "commit", "-q", "-m", "seed")
    _git(seed, "push", "-q", "origin", "HEAD")

    a = _raw_clone(bare_remote, tmp_path / "machine-a")
    b = _raw_clone(bare_remote, tmp_path / "machine-b")
    _append_and_commit(a, _LEDGER, '{"event_id": "from-a"}\n')
    _git(a, "push", "-q", "origin", "HEAD")
    _append_and_commit(b, _LEDGER, '{"event_id": "from-b"}\n')
    _git(b, "fetch", "-q", "origin")
    merge = subprocess.run(
        ["git", "-C", str(b), "-c", "user.name=b", "-c", "user.email=b@x",
         "merge", "--no-edit", "origin/main"],
        capture_output=True, text=True, timeout=30)
    text = (b / _LEDGER).read_text(encoding="utf-8")
    if with_rule:
        assert merge.returncode == 0, merge.stdout + merge.stderr
        assert "<<<<<<<" not in text
        assert sorted(json.loads(ln)["event_id"]
                      for ln in text.splitlines() if ln) == [
            "base", "from-a", "from-b"]
    else:
        assert merge.returncode != 0
        assert "<<<<<<<" in text


def test_init_writes_the_union_rules_and_seeds_them(bare_remote):
    dest = teamsync.init(str(bare_remote))
    text = (dest / ".gitattributes").read_text(encoding="utf-8")
    assert text == "".join(
        f"{g} merge=union\n" for g in teamsync.UNION_RULE_GLOBS)
    assert text.endswith("/.gitattributes merge=union\n")  # the file itself
    assert teamsync.missing_union_rules(dest) == []
    assert ".gitattributes" in _bare_files(bare_remote)  # rode the seed push


def test_init_appends_only_the_missing_rules_to_an_existing_file(
        bare_remote, tmp_path):
    seed = _raw_clone(bare_remote, tmp_path / "seed")
    kept = ("# architect's rules\n*.json text eol=lf\n"
            "authors/*/tombstones.jsonl merge=union\n")
    (seed / ".gitattributes").write_text(kept, encoding="utf-8")
    (seed / "README.md").write_text("seeded\n", encoding="utf-8")
    _git(seed, "add", "--", ".gitattributes", "README.md")
    _git(seed, "-c", "user.name=Seed", "-c", "user.email=s@x",
         "commit", "-q", "-m", "seed")
    _git(seed, "push", "-q", "origin", "HEAD")
    dest = teamsync.init(str(bare_remote))
    text = (dest / ".gitattributes").read_text(encoding="utf-8")
    assert text.startswith(kept)
    assert text == kept + "".join(
        f"{g} merge=union\n" for g in teamsync.UNION_RULE_GLOBS
        if g != "authors/*/tombstones.jsonl")
    assert teamsync.missing_union_rules(dest) == []
    # init only writes (the architect's file is tracked, so this is a
    # modification); `team sync` owns the commit, so the clone converges
    # with the team on its next pass and the file reaches the remote
    assert _git(dest, "status", "--porcelain").stdout.strip() == "M .gitattributes"
    report = teamsync.sync_remote(dest)
    assert report["warnings"] == [] and report["pushed"] is True
    assert "committed the merge=union rules for the published ledgers" in report["notes"]
    assert _git(dest, "status", "--porcelain").stdout.strip() == ""
    assert ".gitattributes" in _bare_files(bare_remote)
    assert teamsync.sync_remote(dest)["notes"] == []  # nothing to commit twice


def test_init_on_a_remote_that_already_has_the_rules_writes_nothing(
        bare_remote, tmp_path):
    first = teamsync.init(str(bare_remote))
    head = _head_of(first)
    second_dir = tmp_path / "second-team"
    os.environ["DAIMON_TEAM_DIR"] = str(second_dir)
    try:
        dest = teamsync.init(str(bare_remote))
    finally:
        del os.environ["DAIMON_TEAM_DIR"]
    assert teamsync.missing_union_rules(dest) == []
    assert _head_of(dest) == head
    assert _git(dest, "status", "--porcelain").stdout.strip() == ""


def _head_of(clone):
    return _git(clone, "rev-parse", "HEAD").stdout.strip()


def test_missing_union_rules_reads_the_file_not_a_memory(tmp_path):
    clone = tmp_path / "clone"
    clone.mkdir()
    assert teamsync.missing_union_rules(clone) == list(
        teamsync.UNION_RULE_GLOBS)
    (clone / ".gitattributes").write_text(
        "# comment authors/*/quarantines.jsonl merge=union\n"
        "authors/*/quarantines.jsonl  diff=json   merge=union\n"
        "authors/*/tombstones.jsonl merge=ours\n"
        "/.gitattributes merge=union\n", encoding="utf-8")
    assert teamsync.missing_union_rules(clone) == [
        "authors/*/tombstones.jsonl",
        "projects/**/authors/*/tombstones.jsonl",
        "projects/**/authors/*/quarantines.jsonl"]


def test_team_status_row_names_the_missing_rules(bare_remote, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    assert teamsync.team_status()[0]["union_rules_missing"] == []
    (sidecar / ".gitattributes").unlink()
    assert teamsync.team_status()[0]["union_rules_missing"] == list(
        teamsync.UNION_RULE_GLOBS)


def test_cli_team_status_reports_a_clone_without_the_rule(
        bare_remote, monkeypatch, capsys):
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    sidecar = teamsync.init(str(bare_remote))
    assert cli.main(["team", "status"]) == 0
    assert "merge=union" not in capsys.readouterr().out
    (sidecar / ".gitattributes").write_text(
        "authors/*/tombstones.jsonl merge=union\n", encoding="utf-8")
    assert cli.main(["team", "status"]) == 0
    out = capsys.readouterr().out
    assert "warning: .gitattributes lacks merge=union for 4" in out
    assert "run `daimon team sync`" in out
    assert "by hand" not in out and str(sidecar / ".gitattributes") not in out


def test_sync_of_two_machines_of_one_author_keeps_both_rows(
        bare_remote, tmp_path, monkeypatch):
    """The real path: `team init` on two machines of the same author, one
    row appended to the author's ledger on each after the same base, the
    second sync's push is rejected, integrates by union and pushes."""
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    rel = "authors/Ada/quarantines.jsonl"
    home = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "home")
    _plant_by(home, "Ada", rel, b'{"event_id": "base"}\n')
    assert teamsync.sync_remote(home)["pushed"] is True
    work = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "work")
    assert (work / rel).read_text(encoding="utf-8") == '{"event_id": "base"}\n'

    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "home")
    _plant_by(home, "Ada", rel, b'{"event_id": "from-home"}\n')
    assert teamsync.sync_remote(home)["pushed"] is True
    _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "work")
    _plant_by(work, "Ada", rel, b'{"event_id": "from-work"}\n')
    report = teamsync.sync_remote(work)
    assert report["warnings"] == [] and report["pushed"] is True
    text = (work / rel).read_text(encoding="utf-8")
    assert "<<<<<<<" not in text
    assert sorted(json.loads(ln)["event_id"] for ln in text.splitlines()
                  if ln) == ["base", "from-home", "from-work"]


def test_init_survives_an_unwritable_attributes_file(bare_remote, monkeypatch,
                                                     capsys):
    def refuse(_sidecar):
        raise OSError(13, "Permission denied")
    monkeypatch.setattr(teamsync, "_ensure_union_rules", refuse)
    dest = teamsync.init(str(bare_remote))
    assert dest.exists() and (dest / "README.md").exists()
    assert ".gitattributes" not in _bare_files(bare_remote)
    out = capsys.readouterr().out
    assert "could not write .gitattributes" in out
    assert "daimon team status" in out


def test_sync_warns_when_the_union_rules_commit_fails(bare_remote, tmp_path,
                                                      monkeypatch):
    _seed_remote(bare_remote, tmp_path)
    dest = teamsync.init(str(bare_remote))
    real_commit = teamsync._commit

    def failing_commit(sidecar, message, pathspecs):
        if "union" in message:
            return subprocess.CompletedProcess(
                ["git"], 1, stdout="", stderr="fatal: no identity")
        return real_commit(sidecar, message, pathspecs)
    monkeypatch.setattr(teamsync, "_commit", failing_commit)
    report = teamsync.sync_remote(dest)
    assert any("could not commit .gitattributes" in w for w in report["warnings"])
    assert teamsync.missing_union_rules(dest) == []  # the file still governs


def test_sync_warns_when_the_union_rules_cannot_be_written(
        bare_remote, tmp_path, monkeypatch):
    _seed_remote(bare_remote, tmp_path)
    dest = teamsync.init(str(bare_remote))

    def refuse(_sidecar):
        raise OSError(13, "Permission denied")
    monkeypatch.setattr(teamsync, "_ensure_union_rules", refuse)
    report = teamsync.sync_remote(dest)
    assert any("could not write .gitattributes" in w for w in report["warnings"])


# ---- the commit owner is `team sync`: old clones converge on their next pass --


def _old_clone(bare, tmp_path, monkeypatch, dirname):
    """A clone made before the rule existed: a raw `git clone` of the seeded
    remote, placed where list_remotes finds it. No .gitattributes anywhere."""
    monkeypatch.setenv("DAIMON_TEAM_DIR", str(tmp_path / dirname))
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    dest = config.team_dir() / teamsync.remote_slug(str(bare))
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "clone", "-q", str(bare), str(dest)],
                   check=True, capture_output=True, timeout=30)
    return dest


def test_sync_adopts_a_hand_written_untracked_attributes_file(
        bare_remote, tmp_path, monkeypatch):
    """The reviewer's repro: a teammate's `team init` plus sync committed
    .gitattributes to the remote; an old clone where the owner added the
    same lines by hand holds an UNTRACKED copy, and a plain merge refuses
    with 'untracked working tree files would be overwritten'. Sync adopts
    the copy (add + commit) before it merges, so the pass is clean."""
    _seed_remote(bare_remote, tmp_path)
    old = _old_clone(bare_remote, tmp_path, monkeypatch, "old-machine")
    new = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "new-machine")
    assert teamsync.sync_remote(new)["pushed"] is True
    assert ".gitattributes" in _bare_files(bare_remote)

    monkeypatch.setenv("DAIMON_TEAM_DIR", str(tmp_path / "old-machine"))
    (old / ".gitattributes").write_text(
        "".join(f"{g} merge=union\n" for g in teamsync.LEDGER_UNION_GLOBS),
        encoding="utf-8")
    report = teamsync.sync_remote(old)
    assert report["warnings"] == [], report
    assert report["fetched"] is True
    assert _git(old, "status", "--porcelain").stdout.strip() == ""
    assert teamsync.missing_union_rules(old) == []


def test_sync_converges_when_the_attributes_file_itself_differs(
        bare_remote, tmp_path, monkeypatch):
    """The residual wedge: an old clone's hand-written .gitattributes (a
    comment, the rules in another order) and the remote's committed plain
    file are an add/add conflict on the attributes file itself. Without a
    rule for that file the markers land in it, git then parses them as
    attributes, and every later pass ends "push still rejected". The file
    union-merges itself: both sides' lines survive, no markers, and the next
    pass has nothing left to push."""
    _seed_remote(bare_remote, tmp_path)
    old = _old_clone(bare_remote, tmp_path, monkeypatch, "old-machine")
    new = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "new-machine")
    assert teamsync.sync_remote(new)["pushed"] is True

    monkeypatch.setenv("DAIMON_TEAM_DIR", str(tmp_path / "old-machine"))
    (old / ".gitattributes").write_text(
        "# my note\n" + "".join(
            f"{g} merge=union\n" for g in reversed(teamsync.LEDGER_UNION_GLOBS)),
        encoding="utf-8")
    report = teamsync.sync_remote(old)
    assert report["warnings"] == [], report
    assert report["pushed"] is True
    text = (old / ".gitattributes").read_text(encoding="utf-8")
    assert "<<<<<<<" not in text and "# my note" in text
    assert teamsync.missing_union_rules(old) == []
    assert _git(old, "status", "--porcelain").stdout.strip() == ""
    again = teamsync.sync_remote(old)
    assert again["warnings"] == [] and again["notes"] == []
    assert teamsync._unpushed_count(old, teamsync._branch(old)) == 0
    assert _git(old, "check-attr", "merge", "--", ".gitattributes").stdout.strip() \
        == ".gitattributes: merge: union"


def test_sync_gives_an_old_clone_the_rules_and_appends_then_merge_by_union(
        bare_remote, tmp_path, monkeypatch):
    _seed_remote(bare_remote, tmp_path)
    rel = "authors/Ada/quarantines.jsonl"
    old = _old_clone(bare_remote, tmp_path, monkeypatch, "old-machine")
    assert teamsync.missing_union_rules(old) == list(teamsync.UNION_RULE_GLOBS)
    _plant_by(old, "Ada", rel, b'{"event_id": "base"}\n')
    report = teamsync.sync_remote(old)
    assert report["warnings"] == [] and report["pushed"] is True
    assert teamsync.missing_union_rules(old) == []
    assert ".gitattributes" in _bare_files(bare_remote)

    other = _author_sidecar(bare_remote, tmp_path, monkeypatch, "Ada", "other-machine")
    assert (other / rel).exists() and teamsync.missing_union_rules(other) == []
    _plant_by(other, "Ada", rel, b'{"event_id": "from-other"}\n')
    assert teamsync.sync_remote(other)["pushed"] is True

    monkeypatch.setenv("DAIMON_TEAM_DIR", str(tmp_path / "old-machine"))
    _plant_by(old, "Ada", rel, b'{"event_id": "from-old"}\n')
    report = teamsync.sync_remote(old)
    assert report["warnings"] == [] and report["pushed"] is True
    text = (old / rel).read_text(encoding="utf-8")
    assert "<<<<<<<" not in text
    assert sorted(json.loads(ln)["event_id"] for ln in text.splitlines()
                  if ln) == ["base", "from-old", "from-other"]
