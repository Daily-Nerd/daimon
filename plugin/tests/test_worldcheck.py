"""#365 slice 1 / #397 slice 2: deterministic external-state spot-check for
carried claims at briefing render.

Contract pinned here:
- claim extraction: conservative per class — slice 1 wants a repo-local "#N"
  ref PLUS a state word (never bare refs, never cross-repo refs, never
  conflicting words); slice 2's file-exists / branch-state /
  dependency-version classes hold the same bar, so a bare path mention, a
  branch name with no "branch" keyword, and a future-tense version bump are
  all non-claims.
- check: read-only probes under ONE aggregate budget and ONE probe cap shared
  by every class; confirmed items untouched, contradicted items stamped with
  a transient `_worldcheck` annotation, everything else skipped SILENTLY.
- budget fairness (#397): the cap is allocated in checkpoint order (no class
  privileged) and on-disk probes execute before the `gh` fan-out (a hanging
  network probe cannot starve them).
- rendering: the stamped item gains an ADDED flag line reusing the existing
  confirm/reject command surface (`daimon resolve` / `daimon reverify`) —
  existing pinned literals never change, and every class stamps the same
  {note, status} shape so the render path stays class-agnostic.
- CLI wiring: DAIMON_WORLDCHECK opt-in (default OFF: no probe runs, though the
  render still calls the pure claim_for to mark carried notes, #1182),
  cross-project (--slug) and global-fallback briefs never probe, and outcomes
  land in usage.log as worldcheck:<outcome> AND worldcheck:<class>:<outcome>.

#439 slice 3 adds receipt-validity, the first class whose subject is daimon's
OWN artifact: a carried item's ORIGIN checkpoint verified through the vitni CLI
(full signature + structure + binding, not the cheap byte match the briefing
already does). It samples ONE origin per day by rotation, and a FAILED
verification both flags the item and feeds the #376 rejection ledger — written
by the CLI, never by worldcheck, which still writes nothing to disk.

All gh probes in this suite hit a fake `gh` script on disk — zero network.
Slice 2's probes touch only tmp_path trees — zero network, zero subprocess.
Slice 3's probes hit the shared fake vitni CLI (tests/conftest.py) — a local
subprocess, still zero network.
"""

import collections
import functools
import json
import subprocess
import time
from pathlib import Path

import pytest

from daimon_briefing import briefing, cli, config, receipts, store, worldcheck
from daimon_briefing.surfaces import Writer


# ---- helpers ----------------------------------------------------------------


def _cp(texts, carried=True, with_ids=True):
    """Checkpoint whose open_questions carry the given texts."""
    items = []
    for i, text in enumerate(texts):
        item = {"text": text, "trust": "inferred"}
        if carried:
            item["carried_from"] = "S-prev"
        if with_ids:
            item["id"] = f"o-{i + 1:06x}"
        items.append(item)
    return {
        "session_id": "S-now",
        "working_context": {"open_questions": items},
        "epistemic_snapshot": {},
    }


@pytest.fixture(autouse=True)
def _generous_worldcheck_budget(monkeypatch):
    """#718: `check()`'s aggregate wall-clock budget (BUDGET_SECONDS, 0.8s in
    production) races REAL elapsed time — under a loaded or coverage-
    instrumented run, a probe that would ordinarily return well inside the
    budget can still get killed mid-flight by `_run_probes`'s deadline check,
    failing a test for a reason that has nothing to do with the semantics
    under test (observed: test_check_dedup_same_ref_probes_once_stamps_all).

    Every test in this module gets an effectively-infinite budget by
    default, so the deadline can never bind here. Tests that deliberately
    exercise the deadline CONTRACT ITSELF (search this file for
    `BUDGET_SECONDS`) set their own small value or a negative
    already-exhausted one inside the test body — that call simply overrides
    this fixture's default, the same monkeypatch-layering every other
    per-test override in this suite already relies on."""
    monkeypatch.setattr(worldcheck, "BUDGET_SECONDS", 300.0)


def _skip_sum_problems(stats, reasons):
    """#1181: the tagged skip lines of a class must add up to that class's
    untagged skipped count, and every tag must come from the closed
    vocabulary with no `unknown` among them. [] when the books balance."""
    problems = []
    tagged = collections.Counter(r.split(":skipped-")[0] for r in reasons)
    untagged = {k[:-len(":skipped")]: v for k, v in stats.items()
                if isinstance(k, str) and k.endswith(":skipped")}
    if dict(tagged) != untagged:
        problems.append(f"tagged {dict(tagged)} != untagged {untagged}")
    known = worldcheck.SKIP_REASONS - {"unknown"}
    for r in reasons:
        if r.split(":skipped-")[1] not in known:
            problems.append(f"reason outside the vocabulary: {r}")
    return problems


@pytest.fixture(autouse=True)
def _skip_reasons_sum_on_every_fixture(monkeypatch):
    """#1181 sum invariant over EVERY skip fixture in this module (and the
    CLI tests that reach check() through prepare): each check() call is
    wrapped to collect its skip reasons, and the books are balanced after
    the test. Recorded, not raised inside the wrapper: prepare swallows a
    raise from check() by design, which would hide a violation."""
    real = worldcheck.check
    violations: list = []

    @functools.wraps(real)
    def wrapped(checkpoint, project_dir, *, skip_reasons=None, probe=None):
        reasons = skip_reasons if skip_reasons is not None else []
        before = len(reasons)
        stats = real(checkpoint, project_dir, skip_reasons=reasons,
                     probe=probe)
        violations.extend(_skip_sum_problems(stats, reasons[before:]))
        return stats

    monkeypatch.setattr(worldcheck, "check", wrapped)
    yield
    assert violations == []


@pytest.fixture
def proj(tmp_path):
    """A real directory to act as the project root — Popen(cwd=...) needs it
    to exist (a nonexistent cwd is a spawn failure -> silent skip)."""
    d = tmp_path / "projroot"
    d.mkdir()
    return str(d)


@pytest.fixture
def fake_gh(tmp_path):
    """Executable fake `gh` + its invocation log. `body` is the shell that
    produces stdout; every call appends its argv (and cwd) to the log."""

    def make(body="echo '{\"state\":\"OPEN\"}'"):
        script = tmp_path / "fake-gh"
        log = tmp_path / "gh-calls.log"
        script.write_text(
            "#!/bin/sh\n"
            f'echo "$PWD|$@" >> "{log}"\n'
            f"{body}\n"
        )
        script.chmod(0o755)
        return str(script), log

    return make


def _enable_probes(monkeypatch, gh_path):
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: gh_path)
    monkeypatch.setattr(worldcheck, "_remote_state", lambda project: "github")


def _calls(log):
    if not log.exists():
        return []
    return [line for line in log.read_text().splitlines() if line.strip()]


# ---- claim extraction -------------------------------------------------------


def test_claim_pr_awaiting_review():
    claim = worldcheck.claim_of("PR #60 awaiting review")
    assert claim is not None
    assert claim.num == "60"
    assert claim.kind == "pr"
    assert claim.expected == frozenset({"OPEN"})


def test_claim_bare_ref_without_state_word_is_none():
    # "#48 slice 1" makes no state claim — nothing to check.
    assert worldcheck.claim_of("#48 slice 1 landed the cache") is None


def test_claim_cross_repo_ref_is_none():
    # gemini-cli#14715 belongs to ANOTHER repo — `gh` here would answer for
    # the wrong project. Never probe.
    assert worldcheck.claim_of("gemini-cli#14715 still open upstream") is None


def test_claim_issue_closed():
    claim = worldcheck.claim_of("issue #171 closed by the fix")
    assert claim is not None
    assert claim.num == "171"
    assert claim.kind == "issue"
    assert "CLOSED" in claim.expected


def test_claim_bare_merged_ref_is_pr():
    claim = worldcheck.claim_of("#60 merged last night")
    assert claim is not None
    assert claim.kind == "pr"
    assert claim.expected == frozenset({"MERGED"})


def test_claim_bare_open_ref_is_issue():
    claim = worldcheck.claim_of("#12 still open on the tracker")
    assert claim is not None
    assert claim.kind == "issue"
    assert claim.expected == frozenset({"OPEN"})


def test_claim_conflicting_state_words_is_none():
    # Both open-ish and done-ish vocabulary: the claim direction is ambiguous
    # and a wrong contradiction flag is worse than no check.
    assert worldcheck.claim_of("PR #60 was open, now merged") is None


def test_claim_state_word_without_ref_is_none():
    assert worldcheck.claim_of("awaiting review from the team") is None


def test_claim_explicit_kind_wins_over_state_heuristic():
    claim = worldcheck.claim_of("issue #9 awaiting triage")
    assert claim is not None
    assert claim.kind == "issue"


# ---- check(): probes, budget, stamping --------------------------------------


def test_check_confirmed_stamps_ground_not_contradiction(monkeypatch, fake_gh, proj):
    # #525: a confirmation earns a quiet transient stamp so the render can
    # mark solid ground; the contradiction surface stays absent.
    gh, log = fake_gh("echo '{\"state\":\"OPEN\"}'")
    _enable_probes(monkeypatch, gh)
    cp = _cp(["PR #60 awaiting review"])
    stats = worldcheck.check(cp, proj)
    assert stats.pop(worldcheck.LEDGER_KEY)[0][:3] == (
        "o-000001", "pr-state-ok", "claim-confirmed")
    assert stats == {"confirmed": 1, "contradicted": 0, "skipped": 0,
                     "pr-state:confirmed": 1}
    item = cp["working_context"]["open_questions"][0]
    assert "_worldcheck" not in item
    assert item["_worldcheck_confirmed"] is True
    assert len(_calls(log)) == 1


def test_check_contradicted_never_stamps_ground(monkeypatch, fake_gh, proj):
    gh, _log = fake_gh("echo '{\"state\":\"MERGED\",\"mergedAt\":\"2026-07-20T00:00:00Z\"}'")
    _enable_probes(monkeypatch, gh)
    cp = _cp(["PR #60 awaiting review"])
    worldcheck.check(cp, proj)
    item = cp["working_context"]["open_questions"][0]
    assert "_worldcheck_confirmed" not in item


def test_check_contradicted_stamps_item(monkeypatch, fake_gh, proj):
    gh, _log = fake_gh("echo '{\"state\":\"MERGED\",\"mergedAt\":\"2026-07-20T00:00:00Z\"}'")
    _enable_probes(monkeypatch, gh)
    cp = _cp(["PR #60 awaiting review"])
    stats = worldcheck.check(cp, proj)
    assert stats.pop(worldcheck.LEDGER_KEY)[0][:3] == (
        "o-000001", "pr-state", "claim-contradicted")
    assert stats == {"confirmed": 0, "contradicted": 1, "skipped": 0,
                     "pr-state:contradicted": 1}
    item = cp["working_context"]["open_questions"][0]
    assert item["_worldcheck"] == {"note": "#60 merged", "status": "merged"}


def test_check_gh_missing_skips_silently(monkeypatch):
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    monkeypatch.setattr(worldcheck, "_remote_state", lambda project: "github")
    cp = _cp(["PR #60 awaiting review"])
    stats = worldcheck.check(cp, "/p/A")
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "pr-state:skipped": 1}
    assert "_worldcheck" not in cp["working_context"]["open_questions"][0]


def test_check_no_github_remote_skips_without_probing(monkeypatch, fake_gh):
    gh, log = fake_gh()
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: gh)
    monkeypatch.setattr(worldcheck, "_remote_state", lambda project: "no-remote")
    cp = _cp(["PR #60 awaiting review"])
    stats = worldcheck.check(cp, "/p/A")
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "pr-state:skipped": 1}
    assert _calls(log) == []


def test_check_probe_failure_skips(monkeypatch, fake_gh, proj):
    gh, _log = fake_gh("exit 1")
    _enable_probes(monkeypatch, gh)
    cp = _cp(["PR #60 awaiting review"])
    stats = worldcheck.check(cp, proj)
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "pr-state:skipped": 1}


def test_check_bad_json_skips(monkeypatch, fake_gh, proj):
    gh, _log = fake_gh("echo 'not json at all'")
    _enable_probes(monkeypatch, gh)
    stats = worldcheck.check(_cp(["PR #60 awaiting review"]), proj)
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "pr-state:skipped": 1}


def test_check_unknown_state_vocabulary_skips(monkeypatch, fake_gh, proj):
    # Only OPEN/CLOSED/MERGED may reach the rendered flag (the note rides
    # into briefing text — bounded vocabulary, not a passthrough).
    gh, _log = fake_gh("echo '{\"state\":\"WEIRD\"}'")
    _enable_probes(monkeypatch, gh)
    cp = _cp(["PR #60 awaiting review"])
    stats = worldcheck.check(cp, proj)
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "pr-state:skipped": 1}
    assert "_worldcheck" not in cp["working_context"]["open_questions"][0]


def test_check_budget_kills_slow_probe(monkeypatch, fake_gh, proj):
    gh, _log = fake_gh("sleep 5\necho '{\"state\":\"OPEN\"}'")
    _enable_probes(monkeypatch, gh)
    monkeypatch.setattr(worldcheck, "BUDGET_SECONDS", 0.2)
    cp = _cp(["PR #60 awaiting review"])
    start = time.monotonic()
    stats = worldcheck.check(cp, proj)
    elapsed = time.monotonic() - start
    assert elapsed < 2.0  # never blocks anywhere near the hook budget
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "pr-state:skipped": 1}


def test_check_probe_cap(monkeypatch, fake_gh, proj):
    gh, log = fake_gh("echo '{\"state\":\"OPEN\"}'")
    _enable_probes(monkeypatch, gh)
    texts = [f"PR #{n} awaiting review" for n in range(101, 108)]  # 7 claims
    stats = worldcheck.check(_cp(texts), proj)
    assert len(_calls(log)) == worldcheck.MAX_PROBES == 5
    assert stats["confirmed"] == 5
    assert stats["skipped"] == 2


def test_check_non_carried_items_never_probed(monkeypatch, fake_gh):
    gh, log = fake_gh()
    _enable_probes(monkeypatch, gh)
    cp = _cp(["PR #60 awaiting review"], carried=False)
    stats = worldcheck.check(cp, "/p/A")
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 0}
    assert _calls(log) == []


def test_check_dedup_same_ref_probes_once_stamps_all(monkeypatch, fake_gh, proj):
    gh, log = fake_gh("echo '{\"state\":\"MERGED\"}'")
    _enable_probes(monkeypatch, gh)
    cp = _cp(["PR #60 awaiting review", "PR #60 review pending on Omar"])
    stats = worldcheck.check(cp, proj)
    assert len(_calls(log)) == 1
    assert stats["contradicted"] == 2
    for item in cp["working_context"]["open_questions"]:
        assert item["_worldcheck"]["note"] == "#60 merged"


def test_check_probes_run_in_project_cwd(monkeypatch, fake_gh, tmp_path):
    gh, log = fake_gh()
    _enable_probes(monkeypatch, gh)
    project = tmp_path / "projroot"
    project.mkdir()
    worldcheck.check(_cp(["PR #60 awaiting review"]), str(project))
    calls = _calls(log)
    assert len(calls) == 1
    cwd = calls[0].split("|", 1)[0]
    assert cwd == str(project.resolve())


def test_check_issue_claim_uses_issue_probe(monkeypatch, fake_gh, proj):
    gh, log = fake_gh("echo '{\"state\":\"CLOSED\"}'")
    _enable_probes(monkeypatch, gh)
    cp = _cp(["issue #171 still open"])
    stats = worldcheck.check(cp, proj)
    assert stats["contradicted"] == 1
    assert "issue view 171" in _calls(log)[0]
    assert cp["working_context"]["open_questions"][0]["_worldcheck"]["note"] == "#171 closed"


def test_github_repo_gate_against_real_git(tmp_path):
    def git(*args, cwd):
        subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)

    repo = tmp_path / "with-remote"
    repo.mkdir()
    git("init", cwd=repo)
    git("remote", "add", "origin", "https://github.com/example/example.git", cwd=repo)
    assert worldcheck._github_repo(str(repo)) is True

    bare = tmp_path / "no-remote"
    bare.mkdir()
    git("init", cwd=bare)
    assert worldcheck._github_repo(str(bare)) is False

    plain = tmp_path / "not-a-repo"
    plain.mkdir()
    assert worldcheck._github_repo(str(plain)) is False


def test_remote_state_tri_state(tmp_path):
    # #1181: git ANSWERED with no GitHub remote ("no-remote") is a different
    # fact from git failing ("git-failed"), which says nothing about remotes.
    def git(*args, cwd):
        subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)

    repo = tmp_path / "with-remote"
    repo.mkdir()
    git("init", cwd=repo)
    git("remote", "add", "origin", "https://github.com/example/example.git", cwd=repo)
    assert worldcheck._remote_state(str(repo)) == "github"

    bare = tmp_path / "no-remote"
    bare.mkdir()
    git("init", cwd=bare)
    assert worldcheck._remote_state(str(bare)) == "no-remote"

    gitlab = tmp_path / "gitlab"
    gitlab.mkdir()
    git("init", cwd=gitlab)
    git("remote", "add", "origin", "https://gitlab.com/example/example.git", cwd=gitlab)
    assert worldcheck._remote_state(str(gitlab)) == "no-remote"

    # git exits non-zero (not a repository): a failure, not an answer.
    plain = tmp_path / "not-a-repo"
    plain.mkdir()
    assert worldcheck._remote_state(str(plain)) == "git-failed"


@pytest.mark.parametrize("exc", [
    FileNotFoundError("git"),
    subprocess.TimeoutExpired(cmd="git", timeout=2),
])
def test_remote_state_git_missing_or_slow_is_git_failed(monkeypatch, exc):
    def boom(*_a, **_k):
        raise exc
    monkeypatch.setattr(worldcheck.subprocess, "run", boom)
    assert worldcheck._remote_state("/p/A") == "git-failed"
    assert worldcheck._github_repo("/p/A") is False


# ---- #397 slice 2: file-exists claims ---------------------------------------


def test_path_claim_present_vocabulary():
    claim = worldcheck.path_claim_of("the fix lives in plugin/daimon_briefing/carry.py")
    assert claim is not None
    assert claim.path == "plugin/daimon_briefing/carry.py"
    assert claim.expected == frozenset({"EXISTS"})


def test_path_claim_absent_vocabulary():
    claim = worldcheck.path_claim_of("the old shim was deleted — legacy/adapter.py is gone")
    assert claim is not None
    assert claim.path == "legacy/adapter.py"
    assert claim.expected == frozenset({"MISSING"})


def test_path_claim_bare_path_without_vocabulary_is_none():
    # A path MENTION is not a claim — same bar as slice 1's bare "#N".
    assert worldcheck.path_claim_of("see plugin/daimon_briefing/carry.py for context") is None


def test_path_claim_conflicting_vocabulary_is_none():
    assert worldcheck.path_claim_of("added then deleted src/tmp.py") is None


def test_path_claim_rejects_absolute_and_home_paths():
    # Outside the project root: `Path.exists()` here answers about the WRONG
    # tree, exactly like slice 1's cross-repo "#N" refusal.
    assert worldcheck.path_claim_of("the config lives in /etc/daimon/prod.toml") is None
    assert worldcheck.path_claim_of("the config lives in ~/.config/app/settings.json") is None


def test_path_claim_rejects_url_paths():
    assert worldcheck.path_claim_of(
        "the doc lives in https://example.com/docs/guide.md") is None


def test_path_claim_rejects_prose_abbreviations():
    # "e.g." is [word].[word] shaped; only whitelisted source extensions count.
    assert worldcheck.path_claim_of("added a guard, e.g. for the null case") is None


def test_path_claim_rejects_parent_traversal():
    assert worldcheck.path_claim_of("the fix lives in ../other-repo/main.py") is None


def test_path_claim_long_input_completes():
    # Scar 22: every capture-path regex gets a long-input completion test —
    # completion IS the signal, no timing assert.
    assert worldcheck.path_claim_of("lives in " + "a-b." * 12500) is None
    assert worldcheck.path_claim_of("lives in " + "x" * 50000) is None


def test_check_file_exists_confirmed(monkeypatch, tmp_path):
    project = tmp_path / "repo"
    (project / "src").mkdir(parents=True)
    (project / "src" / "fix.py").write_text("x = 1\n")
    # No gh, no GitHub remote: a deterministic disk probe must not need either.
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    monkeypatch.setattr(worldcheck, "_remote_state", lambda project: "no-remote")
    cp = _cp(["the fix lives in src/fix.py"])
    stats = worldcheck.check(cp, str(project))
    assert stats.pop(worldcheck.LEDGER_KEY)[0][:3] == (
        "o-000001", "file-exists-ok", "claim-confirmed")
    assert stats == {"confirmed": 1, "contradicted": 0, "skipped": 0,
                     "file-exists:confirmed": 1}
    assert "_worldcheck" not in cp["working_context"]["open_questions"][0]


def test_check_file_exists_contradicted_stamps_item(monkeypatch, tmp_path):
    project = tmp_path / "repo"
    (project / "src").mkdir(parents=True)
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    cp = _cp(["the fix lives in src/fix.py"])
    stats = worldcheck.check(cp, str(project))
    assert stats.pop(worldcheck.LEDGER_KEY)[0][:3] == (
        "o-000001", "file-exists", "claim-contradicted")
    assert stats == {"confirmed": 0, "contradicted": 1, "skipped": 0,
                     "file-exists:contradicted": 1}
    assert cp["working_context"]["open_questions"][0]["_worldcheck"] == {
        "note": "src/fix.py missing", "status": "missing"}


def test_check_file_absent_claim_contradicted_when_file_returned(monkeypatch, tmp_path):
    project = tmp_path / "repo"
    (project / "legacy").mkdir(parents=True)
    (project / "legacy" / "adapter.py").write_text("x = 1\n")
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    cp = _cp(["legacy/adapter.py was deleted in the cleanup"])
    stats = worldcheck.check(cp, str(project))
    assert stats["contradicted"] == 1
    assert cp["working_context"]["open_questions"][0]["_worldcheck"] == {
        "note": "legacy/adapter.py exists", "status": "exists"}


def test_check_file_exists_never_spawns_a_subprocess(monkeypatch, tmp_path):
    # Contract: file-exists is a pure Path.exists() probe (issue #397).
    project = tmp_path / "repo"
    (project / "src").mkdir(parents=True)

    def _boom(*a, **k):
        raise AssertionError("file-exists must never spawn a process")

    monkeypatch.setattr(worldcheck.subprocess, "Popen", _boom)
    monkeypatch.setattr(worldcheck.subprocess, "run", _boom)
    stats = worldcheck.check(_cp(["the fix lives in src/fix.py"]), str(project))
    assert stats["contradicted"] == 1


def test_check_file_exists_symlink_escape_is_skipped(monkeypatch, tmp_path):
    # A symlink whose target sits OUTSIDE the project root answers about
    # another tree — refuse rather than guess.
    project = tmp_path / "repo"
    project.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.py").write_text("x = 1\n")
    (project / "link").symlink_to(outside)
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    stats = worldcheck.check(_cp(["the fix lives in link/secret.py"]), str(project))
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "file-exists:skipped": 1}


# ---- file-exists / branch-state: the assertion must be ABOUT the target -----
#
# Root cause of a run of false "contradicted" outcomes: the claim readers paired
# a vocabulary word found ANYWHERE in the note with a path (or branch name)
# found ANYWHERE in it, so "added a guard in hosts.py" read as "the file
# hosts.py was added", and the probe then answered about the project root only.
# All fixtures below are synthetic shapes of the traced notes.


@pytest.mark.parametrize("text", [
    # an edit INSIDE a file is not the file's existence
    "added normalize_script() in narrate_voice.py applying a regex",
    "Fixed it in filter.ts:68 and added a new spec for the router",
    # the word is about something else in the sentence
    "added with_state to the rule, so check-retention.sh check 4 would not fail",
    "Boot read corpus/app/config.yaml before the clone landed; env FLAG missing",
    "Killed the draft (corpus/posts/a.yaml) and committed the missing record",
    "presence was missing from pyscript/config.yaml's apps: map",
    # a hedged mention
    "whether a smoke build exists elsewhere (tools/ci/build.sh, release jobs)",
])
def test_path_claim_requires_the_assertion_to_be_about_the_path(text):
    assert worldcheck.path_claim_of(text) is None


@pytest.mark.parametrize("text, path, expected", [
    ("the fix lives in src/a.py", "src/a.py", "EXISTS"),
    ("added src/a.py with the new probe", "src/a.py", "EXISTS"),
    ("created the file `src/a.py`", "src/a.py", "EXISTS"),
    ("src/a.py was deleted in the cleanup", "src/a.py", "MISSING"),
    ("`src/a.py` is gone", "src/a.py", "MISSING"),
    ("removed `legacy/x.py`", "legacy/x.py", "MISSING"),
    ("the loader (src/a.py) exists", "src/a.py", "EXISTS"),
    # the FIRST path is mentioned, the asserted one is the second
    ("see docs/a.md for context; added src/b.py", "src/b.py", "EXISTS"),
])
def test_path_claim_adjacent_assertion_still_reads(text, path, expected):
    claim = worldcheck.path_claim_of(text)
    assert claim is not None and claim.path == path
    assert claim.expected == frozenset({expected})


@pytest.mark.parametrize("text", [
    "Branch stays local and unpushed.",
    "affects a resolve-discarded nested branch inside an unresolved fork; active",
    "A feature branch must be created before any commit; current work is on main",
    "Remote branch bootstrap can be deleted by the owner",
])
def test_branch_claim_requires_the_assertion_to_be_about_the_branch(text):
    assert worldcheck.branch_claim_of(text) is None


@pytest.mark.parametrize("text, name, expected", [
    ("branch `feat/x` is gone", "feat/x", "MISSING"),
    ("deleted branch feat/y", "feat/y", "MISSING"),
    ("the unmerged branch feat/z", "feat/z", "EXISTS"),
    ("work continues on branch feat/q, active", "feat/q", "EXISTS"),
])
def test_branch_claim_adjacent_assertion_still_reads(text, name, expected):
    claim = worldcheck.branch_claim_of(text)
    assert claim is not None and claim.name == name
    assert claim.expected == frozenset({expected})


@pytest.mark.parametrize("text", [
    # the state word belongs to something else in the note
    "Open product question posed on #340: whether the export is audited",
    "Los hallazgos de #413 y #415 vienen de agentes de review",
    "scar lint: partial rot on scar #4 and firing-review on scars #9, #3",
    "Re-review de #430 por el agente rev-430-b: APROBADO",
    "Fix membresia PR #206 (src/x.py): the round is excused; review pending",
    # an instruction or a plan, not a state
    "Push the branch and open PR #57 on the main repo",
    "Create and open PR #7 (feat/x) after the cleanup",
    "PR #54 stays held; it should be merged only after the re-measure",
    "El usuario pidio no mergear #622 porque va a pedir review",
    # negated
    "PR #69 is not merged. Merge is deferred until the run",
    "did not merge #191 with the bypass; branch protection required a review",
])
def test_pr_claim_requires_the_state_word_to_be_about_the_ref(text):
    assert worldcheck.claim_of(text) is None


@pytest.mark.parametrize("text, num, kind, expected", [
    ("Release PR #1326 (0.67.1) is open and carries the three fixes",
     "1326", "pr", {"OPEN"}),
    ("PR #74 (fix/display-test-race) open: owner to merge", "74", "pr", {"OPEN"}),
    ("Opened issue #81 and merged PR #82 (02b5d3c) with four vectors",
     "82", "pr", {"MERGED"}),
    ("Issue #83 opened with a label; PR #84 merged by the owner",
     "84", "pr", {"MERGED"}),
    ("the open PR #12 needs a rebase", "12", "pr", {"OPEN"}),
])
def test_pr_claim_binds_to_the_ref_the_word_is_about(text, num, kind, expected):
    claim = worldcheck.claim_of(text)
    assert claim is not None
    assert (claim.num, claim.kind, claim.expected) == (num, kind, frozenset(expected))


@pytest.mark.parametrize("text", [
    "then the remote branch feat/x is deleted",
    "the user owns the merge, then branch feat/x is gone",
    "branch feat/x will be deleted after the merge",
])
def test_a_plan_marker_before_the_target_is_not_a_claim(text):
    assert worldcheck.branch_claim_of(text) is None


def test_a_plan_marker_applies_to_paths_and_refs_too():
    assert worldcheck.path_claim_of("then src/a.py is deleted") is None
    assert worldcheck.path_claim_of("will be removed src/a.py") is None
    assert worldcheck.claim_of("then PR #5 is merged") is None
    assert worldcheck.claim_of("PR #5 is merged") is not None


def test_binding_long_input_completes():
    # Scar 22: completion IS the signal. Many candidate targets, each with a
    # fixed-size binding window, must stay linear.
    assert worldcheck.path_claim_of("lives in " + "a/b.py " * 6000 + "x") is not None
    assert worldcheck.path_claim_of("gone " + "a/b.py, " * 6000) is not None
    assert worldcheck.branch_claim_of("unmerged " + "branch a/b " * 6000) is not None


@pytest.mark.parametrize("text", [
    "No handsal-report.json exists",
    "no src/gen.py exists yet, so the signer is blocked",
    "src/gen.py was not deleted",
    "never created src/gen.py",
])
def test_path_claim_negated_is_not_a_claim(text):
    # "No X exists" asserts the file is ABSENT; reading the word alone as a
    # present-claim flagged the very note the probe agreed with.
    assert worldcheck.path_claim_of(text) is None


def _no_net(monkeypatch):
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    monkeypatch.setattr(worldcheck, "_remote_state", lambda project: "no-remote")


def test_probe_path_unanchored_miss_is_unanswerable(tmp_path):
    # `shell/office.ts` and a bare `filter.ts` live deeper in the tree; the
    # root says nothing about them, so a miss is not an answer.
    (tmp_path / "ui" / "app" / "shell").mkdir(parents=True)
    (tmp_path / "ui" / "app" / "shell" / "office.ts").write_text("x\n")
    assert worldcheck._probe_path(tmp_path, "shell/office.ts") is None
    assert worldcheck._probe_path(tmp_path, "filter.ts") is None


def test_probe_path_anchored_miss_and_any_hit_still_answer(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "top.py").write_text("x\n")
    assert worldcheck._probe_path(tmp_path, "src/gone.py") == "MISSING"
    assert worldcheck._probe_path(tmp_path, "top.py") == "EXISTS"


def test_check_unanchored_path_is_skipped_not_contradicted(monkeypatch, tmp_path):
    _no_net(monkeypatch)
    (tmp_path / "ui" / "app" / "shell").mkdir(parents=True)
    (tmp_path / "ui" / "app" / "shell" / "office.ts").write_text("x\n")
    cp = _cp(["added the per-id map to readLast (shell/office.ts:138) for reads",
              "added shell/office.ts for the shell"])
    reasons: list = []
    stats = worldcheck.check(cp, str(tmp_path), skip_reasons=reasons)
    assert worldcheck.LEDGER_KEY not in stats
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "file-exists:skipped": 1}
    assert reasons == ["file-exists:skipped-unanswerable"]
    assert "_worldcheck" not in cp["working_context"]["open_questions"][1]


# ---- #397 slice 2: branch-state claims --------------------------------------


def test_branch_claim_present_vocabulary():
    claim = worldcheck.branch_claim_of("work continues on branch feat/397-slice-2, unmerged")
    assert claim is not None
    assert claim.name == "feat/397-slice-2"
    assert claim.expected == frozenset({"EXISTS"})


def test_branch_claim_absent_vocabulary():
    claim = worldcheck.branch_claim_of("branch feat/old was deleted after the merge")
    assert claim is not None
    assert claim.name == "feat/old"
    assert claim.expected == frozenset({"MISSING"})


def test_branch_claim_requires_the_branch_keyword():
    # Without an explicit "branch" keyword any token could be a branch name.
    assert worldcheck.branch_claim_of("feat/397 is still unmerged") is None


def test_branch_claim_without_vocabulary_is_none():
    assert worldcheck.branch_claim_of("opened from branch feat/397") is None


def test_branch_claim_strips_backticks():
    claim = worldcheck.branch_claim_of("branch `feat/x` is still current")
    assert claim is not None
    assert claim.name == "feat/x"


def test_branch_claim_rejects_traversal_names():
    # A name that would resolve outside refs/heads is never probed.
    assert worldcheck.branch_claim_of("branch ../../etc/passwd is gone") is None
    assert worldcheck.branch_claim_of("branch feat/../../../etc is gone") is None


def test_branch_claim_long_input_completes():
    assert worldcheck.branch_claim_of("branch " + "a/b." * 12500) is None


def _git_repo(path, branches=(), packed=()):
    """A minimal on-disk .git the branch probe can read without git itself."""
    git = path / ".git"
    (git / "refs" / "heads").mkdir(parents=True)
    for name in branches:
        ref = git / "refs" / "heads" / name
        ref.parent.mkdir(parents=True, exist_ok=True)
        ref.write_text("0" * 40 + "\n")
    if packed:
        (git / "packed-refs").write_text(
            "# pack-refs with: peeled fully-peeled sorted\n"
            + "".join(f"{'0' * 40} refs/heads/{n}\n" for n in packed))
    return path


def test_check_branch_present_confirmed(monkeypatch, tmp_path):
    project = _git_repo(tmp_path / "repo", branches=["feat/397-slice-2"])
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    cp = _cp(["work continues on branch feat/397-slice-2, unmerged"])
    stats = worldcheck.check(cp, str(project))
    assert stats.pop(worldcheck.LEDGER_KEY)[0][:3] == (
        "o-000001", "branch-state-ok", "claim-confirmed")
    assert stats == {"confirmed": 1, "contradicted": 0, "skipped": 0,
                     "branch-state:confirmed": 1}


def test_check_branch_gone_contradicted(monkeypatch, tmp_path):
    project = _git_repo(tmp_path / "repo", branches=["main"])
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    cp = _cp(["work continues on branch feat/397-slice-2, unmerged"])
    stats = worldcheck.check(cp, str(project))
    assert stats.pop(worldcheck.LEDGER_KEY)[0][:3] == (
        "o-000001", "branch-state", "claim-contradicted")
    assert stats == {"confirmed": 0, "contradicted": 1, "skipped": 0,
                     "branch-state:contradicted": 1}
    assert cp["working_context"]["open_questions"][0]["_worldcheck"] == {
        "note": "branch feat/397-slice-2 gone", "status": "gone"}


def test_check_branch_found_in_packed_refs(monkeypatch, tmp_path):
    # A branch with no loose ref file is NOT gone — packed-refs is the other
    # half of git's ref storage, and missing it would fabricate a
    # contradiction on every freshly cloned repo.
    project = _git_repo(tmp_path / "repo", packed=["feat/397-slice-2"])
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    cp = _cp(["work continues on branch feat/397-slice-2, unmerged"])
    stats = worldcheck.check(cp, str(project))
    assert stats["confirmed"] == 1


def test_check_branch_outside_git_repo_is_skipped(monkeypatch, tmp_path):
    project = tmp_path / "plain"
    project.mkdir()
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    cp = _cp(["work continues on branch feat/397-slice-2, unmerged"])
    stats = worldcheck.check(cp, str(project))
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "branch-state:skipped": 1}


def test_check_branch_dot_git_file_without_gitdir_pointer_is_skipped(
    monkeypatch, tmp_path
):
    project = tmp_path / "repo"
    project.mkdir()
    (project / ".git").write_text("something else entirely\n")
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    cp = _cp(["work continues on branch feat/397-slice-2, unmerged"])
    assert worldcheck.check(cp, str(project))["skipped"] == 1


def test_check_branch_probe_follows_relative_worktree_gitdir(monkeypatch, tmp_path):
    # `gitdir:` may be recorded relative to the worktree, not absolute.
    main = _git_repo(tmp_path / "main", branches=["feat/397-slice-2"])
    tree = tmp_path / "wt"
    gitdir = tree / "nested" / "gd"
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../../../main/.git\n")
    (tree / ".git").write_text("gitdir: nested/gd\n")
    assert main.exists()
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    cp = _cp(["work continues on branch feat/397-slice-2, unmerged"])
    assert worldcheck.check(cp, str(tree))["confirmed"] == 1


def test_check_branch_probe_follows_worktree_gitdir(monkeypatch, tmp_path):
    # In a git worktree `.git` is a FILE pointing at the worktree's gitdir,
    # whose refs live in the COMMON dir. Reading the wrong one reports every
    # branch gone for anyone working out of a worktree.
    main = _git_repo(tmp_path / "main", branches=["feat/397-slice-2"])
    common = main / ".git"
    wt_gitdir = common / "worktrees" / "wt"
    wt_gitdir.mkdir(parents=True)
    (wt_gitdir / "commondir").write_text("../..\n")
    tree = tmp_path / "wt"
    tree.mkdir()
    (tree / ".git").write_text(f"gitdir: {wt_gitdir}\n")
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    cp = _cp(["work continues on branch feat/397-slice-2, unmerged"])
    stats = worldcheck.check(cp, str(tree))
    assert stats["confirmed"] == 1


# ---- #397 slice 2: dependency-version claims --------------------------------


def test_dep_claim_pinned_to():
    claim = worldcheck.dep_claim_of("requests is pinned to 2.31.0 for the retry fix")
    assert claim is not None
    assert claim.name == "requests"
    assert claim.version == "2.31.0"


def test_dep_claim_operator_form():
    claim = worldcheck.dep_claim_of("we ship rich==13.7.1 in the pretty extra")
    assert claim is not None
    assert claim.name == "rich"
    assert claim.version == "13.7.1"


def test_dep_claim_bumped_strips_v_prefix():
    claim = worldcheck.dep_claim_of("bumped pytest to v8.2")
    assert claim is not None
    assert claim.name == "pytest"
    assert claim.version == "8.2"


def test_dep_claim_future_tense_is_none():
    # "should bump X to 2.1" is a PROPOSAL, not a state claim.
    assert worldcheck.dep_claim_of("we should bump requests to 2.31.0") is None


def test_dep_claim_without_a_name_is_none():
    assert worldcheck.dep_claim_of("pinned to 2.1 for now") is None


def test_dep_claim_long_input_completes():
    # Scar 22: completion IS the signal — three patterns scan this text.
    assert worldcheck.dep_claim_of("x" * 50000) is None
    assert worldcheck.dep_claim_of("a.b-" * 12500) is None
    assert worldcheck.dep_claim_of("rich==13.7.1 " + "y" * 50000) is not None


def test_check_dependency_version_confirmed(monkeypatch, tmp_path):
    project = tmp_path / "repo"
    project.mkdir()
    (project / "uv.lock").write_text(
        '[[package]]\nname = "requests"\nversion = "2.31.0"\n')
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    cp = _cp(["requests is pinned to 2.31.0 for the retry fix"])
    stats = worldcheck.check(cp, str(project))
    assert stats == {"confirmed": 1, "contradicted": 0, "skipped": 0,
                     "dependency-version:confirmed": 1}


def test_check_dependency_version_prefix_claim_is_satisfied(monkeypatch, tmp_path):
    # "pinned to 2.31" is satisfied by 2.31.0 — a coarser claim is not a
    # false one.
    project = tmp_path / "repo"
    project.mkdir()
    (project / "uv.lock").write_text(
        '[[package]]\nname = "requests"\nversion = "2.31.0"\n')
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    stats = worldcheck.check(_cp(["requests is pinned to 2.31"]), str(project))
    assert stats["confirmed"] == 1


def test_check_dependency_version_contradicted(monkeypatch, tmp_path):
    project = tmp_path / "repo"
    project.mkdir()
    (project / "uv.lock").write_text(
        '[[package]]\nname = "requests"\nversion = "2.32.4"\n')
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    cp = _cp(["requests is pinned to 2.31.0 for the retry fix"])
    stats = worldcheck.check(cp, str(project))
    assert stats["contradicted"] == 1
    assert cp["working_context"]["open_questions"][0]["_worldcheck"] == {
        "note": "requests 2.32.4 not 2.31.0", "status": "changed"}


def test_check_dependency_version_reads_package_json(monkeypatch, tmp_path):
    project = tmp_path / "repo"
    project.mkdir()
    (project / "package.json").write_text(
        '{"dependencies": {"react": "^18.3.1"}}\n')
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    stats = worldcheck.check(_cp(["react is pinned to 18.3.1"]), str(project))
    assert stats["confirmed"] == 1


def test_check_dependency_version_lockfile_wins_over_manifest(monkeypatch, tmp_path):
    # uv.lock is ground truth; pyproject's range would otherwise read as a
    # second, conflicting answer and skip every real Python project.
    project = tmp_path / "repo"
    project.mkdir()
    (project / "uv.lock").write_text(
        '[[package]]\nname = "requests"\nversion = "2.31.0"\n')
    (project / "pyproject.toml").write_text(
        '[project]\ndependencies = ["requests>=2.0"]\n')
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    stats = worldcheck.check(_cp(["requests is pinned to 2.31.0"]), str(project))
    assert stats["confirmed"] == 1


def test_check_dependency_version_ambiguous_answer_is_skipped(monkeypatch, tmp_path):
    # Two different versions for one name in the SAME file (transitive
    # duplicates in a lockfile): don't guess — skip, like slice 1's
    # conflicting-vocabulary refusal.
    project = tmp_path / "repo"
    project.mkdir()
    (project / "uv.lock").write_text(
        '[[package]]\nname = "requests"\nversion = "2.31.0"\n\n'
        '[[package]]\nname = "requests"\nversion = "2.32.4"\n')
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    stats = worldcheck.check(_cp(["requests is pinned to 2.31.0"]), str(project))
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "dependency-version:skipped": 1}


def test_check_dependency_version_unknown_name_is_skipped(monkeypatch, tmp_path):
    project = tmp_path / "repo"
    project.mkdir()
    (project / "uv.lock").write_text(
        '[[package]]\nname = "requests"\nversion = "2.31.0"\n')
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    stats = worldcheck.check(_cp(["nosuchpkg is pinned to 1.0"]), str(project))
    assert stats["skipped"] == 1


def test_check_dependency_version_unreadable_manifest_is_skipped(
    monkeypatch, tmp_path
):
    # Patched rather than chmod'd: a permission test passes trivially when
    # the suite runs as root, which it does in some CI images.
    project = tmp_path / "repo"
    project.mkdir()
    (project / "uv.lock").write_text(
        '[[package]]\nname = "requests"\nversion = "2.31.0"\n')
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)

    def _unreadable(self, *a, **k):
        raise OSError("nope")

    monkeypatch.setattr(worldcheck.Path, "read_text", _unreadable)
    stats = worldcheck.check(_cp(["requests is pinned to 2.31.0"]), str(project))
    assert stats["skipped"] == 1


def test_check_no_manifest_on_disk_is_skipped(monkeypatch, tmp_path):
    project = tmp_path / "repo"
    project.mkdir()
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    stats = worldcheck.check(_cp(["requests is pinned to 2.31.0"]), str(project))
    assert stats["skipped"] == 1


# ---- #397 slice 2: shared budget, cap, and class priority -------------------


def test_pr_state_claim_wins_over_slice_2_classes():
    # Fixed priority: an item making a PR/issue claim keeps its slice-1
    # reading even when a path also appears in the text.
    cls, claim = worldcheck.claim_for("PR #60 awaiting review, lives in src/fix.py")
    assert cls == "pr-state"
    assert claim.num == "60"


def test_claim_for_returns_none_when_no_class_matches():
    assert worldcheck.claim_for("we talked about the retry semantics") is None


def test_shared_probe_cap_is_allocated_in_item_order(monkeypatch, tmp_path):
    # MAX_PROBES is aggregate across ALL classes (#397). Allocation follows
    # checkpoint order so no class is privileged; the 6th claim skips.
    project = tmp_path / "repo"
    (project / "src").mkdir(parents=True)
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    texts = [f"the fix lives in src/f{n}.py" for n in range(worldcheck.MAX_PROBES + 1)]
    stats = worldcheck.check(_cp(texts), str(project))
    assert stats["contradicted"] == worldcheck.MAX_PROBES == 5
    assert stats["skipped"] == 1
    assert stats["file-exists:skipped"] == 1


def test_exhausted_budget_skips_local_probes(monkeypatch, tmp_path):
    # The aggregate wall-clock budget bounds every class, not just `gh`.
    project = tmp_path / "repo"
    project.mkdir()
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    monkeypatch.setattr(worldcheck, "BUDGET_SECONDS", -1.0)
    stats = worldcheck.check(_cp(["the fix lives in src/fix.py"]), str(project))
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "file-exists:skipped": 1}


def test_local_probes_survive_a_hanging_gh(monkeypatch, fake_gh, tmp_path):
    # Execution order protects the deterministic classes: a `gh` probe that
    # eats the whole budget must not starve a disk probe that costs nothing.
    project = tmp_path / "repo"
    (project / "src").mkdir(parents=True)
    gh, _log = fake_gh("sleep 5\necho '{\"state\":\"OPEN\"}'")
    _enable_probes(monkeypatch, gh)
    monkeypatch.setattr(worldcheck, "BUDGET_SECONDS", 0.2)
    cp = _cp(["PR #60 awaiting review", "the fix lives in src/fix.py"])
    stats = worldcheck.check(cp, str(project))
    assert stats["pr-state:skipped"] == 1
    assert stats["file-exists:contradicted"] == 1


def test_mixed_classes_report_per_class_counters(monkeypatch, tmp_path):
    project = _git_repo(tmp_path / "repo", branches=["feat/live"])
    (project / "src").mkdir()
    (project / "src" / "fix.py").write_text("x = 1\n")
    (project / "uv.lock").write_text(
        '[[package]]\nname = "requests"\nversion = "2.32.4"\n')
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    cp = _cp(["the fix lives in src/fix.py",
              "branch feat/live is still current",
              "requests is pinned to 2.31.0"])
    stats = worldcheck.check(cp, str(project))
    assert stats["confirmed"] == 2
    assert stats["contradicted"] == 1
    assert stats["file-exists:confirmed"] == 1
    assert stats["branch-state:confirmed"] == 1
    assert stats["dependency-version:contradicted"] == 1


def test_probe_failure_in_one_class_never_raises(monkeypatch, tmp_path):
    # Silent skip on ANY probe failure — the briefing is never blocked.
    project = tmp_path / "repo"
    project.mkdir()
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)

    def _boom(*a, **k):
        raise RuntimeError("disk exploded")

    monkeypatch.setattr(worldcheck, "_probe_path", _boom)
    stats = worldcheck.check(_cp(["the fix lives in src/fix.py"]), str(project))
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "file-exists:skipped": 1}


def test_check_rejects_a_torn_checkpoint_or_missing_project():
    # Fail-safe guard: nothing to iterate and nowhere to probe FROM.
    zero = {"confirmed": 0, "contradicted": 0, "skipped": 0}
    assert worldcheck.check(None, "/p/A") == zero
    assert worldcheck.check(_cp(["PR #60 awaiting review"]), "") == zero


def test_slice_2_claims_are_carried_only(monkeypatch, tmp_path):
    project = tmp_path / "repo"
    project.mkdir()
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    cp = _cp(["the fix lives in src/fix.py"], carried=False)
    assert worldcheck.check(cp, str(project)) == {
        "confirmed": 0, "contradicted": 0, "skipped": 0}


# ---- rendering: ADDED lines only --------------------------------------------


def test_line_renders_worldcheck_flag_with_confirm_reject():
    item = {"text": "PR #60 awaiting review", "trust": "inferred", "id": "o-abc123",
            "carried_from": "S-prev",
            "_worldcheck": {"note": "#60 merged", "status": "merged"}}
    line = briefing._line(item)
    # The pre-existing pinned prefix is untouched — the flag is an ADDED line.
    assert line.startswith("- [~ inferred] PR #60 awaiting review [carried]")
    assert "⚠ state changed since capture: #60 merged" in line
    assert "confirm: daimon resolve o-abc123 --status merged" in line
    assert "reject: daimon reverify o-abc123" in line


def test_line_without_id_renders_flag_only():
    item = {"text": "PR #60 awaiting review", "trust": "inferred",
            "carried_from": "S-prev",
            "_worldcheck": {"note": "#60 merged", "status": "merged"}}
    line = briefing._line(item)
    assert "⚠ state changed since capture: #60 merged" in line
    assert "daimon resolve" not in line
    assert "daimon reverify" not in line


def test_line_unstamped_item_byte_identical():
    item = {"text": "PR #60 awaiting review", "trust": "inferred",
            "carried_from": "S-prev"}
    assert briefing._line(item) == "- [~ inferred] PR #60 awaiting review [carried]"


def test_line_renders_slice_2_stamps_through_the_same_surface():
    # #397: new claim classes stamp the SAME {note,status} shape, so the
    # render path needs no per-class knowledge.
    item = {"text": "the fix lives in src/fix.py", "trust": "inferred",
            "id": "o-abc123", "carried_from": "S-prev",
            "_worldcheck": {"note": "src/fix.py missing", "status": "missing"}}
    line = briefing._line(item)
    assert "⚠ state changed since capture: src/fix.py missing" in line
    assert "confirm: daimon resolve o-abc123 --status missing" in line
    assert "reject: daimon reverify o-abc123" in line


# ---- config flag ------------------------------------------------------------


def test_worldcheck_flag_default_off(monkeypatch):
    monkeypatch.delenv("DAIMON_WORLDCHECK", raising=False)
    assert config.worldcheck_enabled() is False


def test_worldcheck_flag_opt_in(monkeypatch):
    monkeypatch.setenv("DAIMON_WORLDCHECK", "1")
    assert config.worldcheck_enabled() is True


# ---- CLI wiring -------------------------------------------------------------


def _write_claim_checkpoint(project="/p/A"):
    cp = _cp(["PR #60 awaiting review", "issue #12 still open"])
    store.write_checkpoint("S-now", cp, project_dir=project, writer=Writer.HUMAN)
    return cp


def _usage_lines(tmp_path):
    log = tmp_path / ".daimon" / "logs" / "usage.log"
    if not log.exists():
        return []
    return log.read_text().splitlines()


def test_cli_brief_flag_off_never_probes(monkeypatch, tmp_path, capsys):
    _write_claim_checkpoint()
    monkeypatch.delenv("DAIMON_WORLDCHECK", raising=False)

    def _boom(*a, **k):
        raise AssertionError("worldcheck.check must not run with the flag off")

    monkeypatch.setattr(worldcheck, "check", _boom)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["brief"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "state changed since capture" not in out
    assert not any("worldcheck" in ln for ln in _usage_lines(tmp_path))


def test_cli_brief_flag_on_flags_contradiction_and_counts(
    monkeypatch, tmp_path, capsys, fake_gh, proj
):
    # A real project dir: probes spawn with cwd=<project>, so it must exist.
    _write_claim_checkpoint(project=proj)
    body = (
        'case "$*" in\n'
        "  *\"pr view 60\"*) echo '{\"state\":\"MERGED\"}' ;;\n"
        "  *) echo '{\"state\":\"OPEN\"}' ;;\n"
        "esac"
    )
    gh, _log = fake_gh(body)
    _enable_probes(monkeypatch, gh)
    monkeypatch.setenv("DAIMON_WORLDCHECK", "1")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", proj)
    rc = cli.main(["brief"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "⚠ state changed since capture: #60 merged" in out
    assert "confirm: daimon resolve o-000001 --status merged" in out
    assert "reject: daimon reverify o-000001" in out
    usage = _usage_lines(tmp_path)
    assert sum(1 for ln in usage if ln.endswith(" worldcheck:contradicted")) == 1
    assert sum(1 for ln in usage if ln.endswith(" worldcheck:confirmed")) == 1
    # #397: the aggregate counters keep their slice-1 meaning AND every
    # outcome also lands under its class, so the fires-true rate is
    # measurable per class before any further expansion.
    assert _usage_count(usage, "worldcheck:pr-state:contradicted") == 1
    assert _usage_count(usage, "worldcheck:pr-state:confirmed") == 1


def test_cli_brief_emits_per_class_counters_for_slice_2(
    monkeypatch, tmp_path, capsys
):
    project = tmp_path / "repo"
    (project / "src").mkdir(parents=True)
    cp = _cp(["the fix lives in src/fix.py"])
    store.write_checkpoint("S-now", cp, project_dir=str(project), writer=Writer.HUMAN)
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    monkeypatch.setenv("DAIMON_WORLDCHECK", "1")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", str(project))
    rc = cli.main(["brief"])
    assert rc == 0
    assert "⚠ state changed since capture: src/fix.py missing" in capsys.readouterr().out
    usage = _usage_lines(tmp_path)
    assert _usage_count(usage, "worldcheck:file-exists:contradicted") == 1
    assert sum(1 for ln in usage if ln.endswith(" worldcheck:contradicted")) == 1


def test_cli_brief_class_tokens_name_the_project(monkeypatch, tmp_path, capsys):
    """#1184: the per-class lines end in the slug of the project's bucket; the
    aggregates stay machine-wide; every line keeps two whitespace fields."""
    project = tmp_path / "repo"
    (project / "src").mkdir(parents=True)
    cp = _cp(["the fix lives in src/fix.py"])
    store.write_checkpoint("S-now", cp, project_dir=str(project), writer=Writer.HUMAN)
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    monkeypatch.setenv("DAIMON_WORLDCHECK", "1")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", str(project))
    assert cli.main(["brief"]) == 0
    capsys.readouterr()
    slug = store.project_slug(str(project))
    usage = [ln for ln in _usage_lines(tmp_path) if "worldcheck:" in ln]
    commands = {ln.split(" ", 1)[1] for ln in usage}
    assert f"worldcheck:file-exists:contradicted:{slug}" in commands
    assert "worldcheck:contradicted" in commands
    assert all(len(ln.split()) == 2 for ln in usage)


@pytest.mark.usefixtures("attended")
def test_cli_brief_slug_path_never_probes(monkeypatch, capsys):
    _write_claim_checkpoint(project="/p/A")
    slug = store.project_slug("/p/A")
    monkeypatch.setenv("DAIMON_WORLDCHECK", "1")

    def _boom(*a, **k):
        raise AssertionError("--slug briefs must never probe (wrong repo context)")

    monkeypatch.setattr(worldcheck, "check", _boom)
    rc = cli.main(["brief", "--slug", slug])
    assert rc == 0
    assert "state changed since capture" not in capsys.readouterr().out


def test_cli_brief_global_fallback_never_probes(monkeypatch, capsys):
    # Global pointer belongs to ANOTHER project — probing this cwd's repo
    # against that checkpoint's claims would answer for the wrong repo.
    cp = _cp(["PR #60 awaiting review"])
    store.write_checkpoint("S-other", cp, writer=Writer.HUMAN)  # global pointer only
    monkeypatch.setenv("DAIMON_WORLDCHECK", "1")
    monkeypatch.setenv("DAIMON_BRIEF_GLOBAL_FALLBACK", "full")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/never-seen")

    def _boom(*a, **k):
        raise AssertionError("global-fallback briefs must never probe")

    monkeypatch.setattr(worldcheck, "check", _boom)
    rc = cli.main(["brief"])
    assert rc == 0
    assert "state changed since capture" not in capsys.readouterr().out


def test_cli_brief_worldcheck_failure_is_silent(monkeypatch, capsys):
    # A broken worldcheck must never take the briefing down (fail-open).
    _write_claim_checkpoint()
    monkeypatch.setenv("DAIMON_WORLDCHECK", "1")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")

    def _boom(*a, **k):
        raise RuntimeError("probe machinery exploded")

    monkeypatch.setattr(cli.worldcheck, "check", _boom)
    rc = cli.main(["brief"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "PR #60" in out  # briefing still rendered
    assert "state changed since capture" not in out


def test_stats_surfaces_worldcheck_counters(monkeypatch, tmp_path, capsys):
    # Counters ride the existing usage.log -> `daimon stats` aggregation.
    log_dir = tmp_path / ".daimon" / "logs"
    log_dir.mkdir(parents=True)
    (log_dir / "usage.log").write_text(
        "2026-07-21T00:00:00Z worldcheck:contradicted\n"
        "2026-07-21T00:00:01Z worldcheck:confirmed\n"
        "2026-07-21T00:00:02Z worldcheck:confirmed\n"
    )
    rc = cli.main(["stats", "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    usage = data.get("usage") or {}
    assert usage.get("worldcheck:contradicted") == 1
    assert usage.get("worldcheck:confirmed") == 2


def _unscoped(command):
    """#1184: a per-class token may end in its project's slug; the counts
    below are about the counter, so they compare the token without it."""
    parsed = worldcheck.parse_usage_token(command)
    return parsed.key if parsed is not None else command


def _usage_count(lines, token):
    """#1181: count usage lines whose COMMAND token is exactly `token`. Anchored
    at the end of the line with the separating space, because an unanchored
    count of `worldcheck:pr-state:skipped` also matches every tagged
    `...:skipped-<reason>` line and reads double."""
    return sum(1 for ln in lines if _unscoped(ln.split(" ", 1)[-1]) == token)


def test_cli_brief_no_gh_writes_reason_tagged_skips(
    monkeypatch, tmp_path, capsys, proj
):
    _write_claim_checkpoint(project=proj)  # one PR claim, one issue claim
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    monkeypatch.setenv("DAIMON_WORLDCHECK", "1")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", proj)
    assert cli.main(["brief"]) == 0
    capsys.readouterr()
    usage = _usage_lines(tmp_path)
    # The untagged lines keep their meaning...
    assert _usage_count(usage, "worldcheck:pr-state:skipped") == 2
    assert _usage_count(usage, "worldcheck:skipped") == 2
    # ...and each skip also says why.
    assert _usage_count(usage, "worldcheck:pr-state:skipped-no-gh") == 2
    # The counting rule: an unanchored match double counts.
    assert sum(1 for ln in usage if "worldcheck:pr-state:skipped" in ln) == 4
    # Two whitespace fields on every line, so the stats readers keep them all.
    assert all(len(ln.split()) == 2 for ln in usage if "worldcheck" in ln)


def test_usage_skip_lines_sum_per_class(monkeypatch, tmp_path, capsys):
    project = tmp_path / "repo"
    project.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / "link").symlink_to(outside)
    cp = _cp(["PR #60 awaiting review", "the fix lives in link/x.py"])
    store.write_checkpoint("S-now", cp, project_dir=str(project), writer=Writer.HUMAN)
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    monkeypatch.setenv("DAIMON_WORLDCHECK", "1")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", str(project))
    assert cli.main(["brief"]) == 0
    capsys.readouterr()
    usage = _usage_lines(tmp_path)
    for cls, reason in (("pr-state", "no-gh"), ("file-exists", "unanswerable")):
        assert _usage_count(usage, f"worldcheck:{cls}:skipped") == 1
        assert _usage_count(usage, f"worldcheck:{cls}:skipped-{reason}") == 1


def test_stats_counts_tagged_skips_beside_the_untagged_one(
    monkeypatch, tmp_path, capsys
):
    log_dir = tmp_path / ".daimon" / "logs"
    log_dir.mkdir(parents=True)
    (log_dir / "usage.log").write_text(
        "2026-07-21T00:00:00Z worldcheck:pr-state:skipped\n"
        "2026-07-21T00:00:00Z worldcheck:pr-state:skipped-no-gh\n"
        "2026-07-21T00:00:01Z worldcheck:pr-state:skipped\n"
        "2026-07-21T00:00:01Z worldcheck:pr-state:skipped-cap\n"
    )
    assert cli.main(["stats", "--json"]) == 0
    usage = json.loads(capsys.readouterr().out).get("usage") or {}
    assert usage["worldcheck:pr-state:skipped"] == 2
    assert usage["worldcheck:pr-state:skipped-no-gh"] == 1
    assert usage["worldcheck:pr-state:skipped-cap"] == 1


# ---- #439 slice 3: receipt-validity -----------------------------------------
#
# The first class whose subject is daimon's OWN artifact rather than the world
# around it: a carried item's ORIGIN checkpoint is verified through the vitni
# CLI (full signature + structure + binding, not just the cheap byte match the
# briefing already does). Everything the slice-1 contract promised still holds
# — one aggregate budget, one shared probe cap, silent skip on any failure,
# nothing written to disk from inside worldcheck.


def _cp_origins(origins, texts=None):
    """Checkpoint whose carried open_questions each name an origin session.
    `texts` defaults to a non-claim text per item, so the only claim available
    is the receipt one (the classes stay independently observable)."""
    texts = texts or [f"note {i}" for i in range(len(origins))]
    cp = _cp(texts)
    for item, origin in zip(cp["working_context"]["open_questions"], origins):
        if origin is not None:
            item["origin_session"] = origin
    return cp


def _two_axis_check(proj, monkeypatch, fake_gh, *, gh_state,
                    vitni_verdict=None, n=1):
    """Run check() over `n` carried items that each carry BOTH a text claim
    (PR #6<i> awaiting review — distinct probe targets) and a
    receipt-validity claim on ONE shared signed origin. The caller's
    `receipts_on` fixture supplies the vitni side; `gh_state` drives the
    text-claim probes and `vitni_verdict` (None = valid) the receipt one.
    Returns (stats, checkpoint). With n >= 6 the probe plan fills at
    MAX_PROBES before items 5+ plant their text probes — the #833
    starvation shape."""
    if vitni_verdict is not None:
        monkeypatch.setenv("FAKE_VITNI_VERDICT", vitni_verdict)
    gh, _log = fake_gh(f"echo '{{\"state\":\"{gh_state}\"}}'")
    _enable_probes(monkeypatch, gh)
    _signed_origin("S-origin", proj)
    cp = _cp_origins(["S-origin"] * n,
                     texts=[f"PR #6{i} awaiting review" for i in range(n)])
    return worldcheck.check(cp, proj), cp


def _pubkey_dir(tmp_path, monkeypatch):
    """A keys dir holding only the cached PUBLIC key — worldcheck verifies, it
    never signs, so the seed is deliberately absent."""
    kdir = tmp_path / "keys"
    kdir.mkdir(exist_ok=True)
    (kdir / "signing.pub.json").write_text(json.dumps(
        {"kty": "OKP", "crv": "Ed25519", "x": "A6EHv_POEL4dcN0Y50vAmWfk1jCbpQ1fHdyGZBJVMbg",
         "alg": "EdDSA", "status": "active"}))
    monkeypatch.setenv("DAIMON_KEYS_DIR", str(kdir))
    return kdir


def _signed_origin(session, project, *, sidecar=True, tamper=False,
                   receipts_era=True, slug=None):
    """Write a receipt-era origin checkpoint (+ its `.receipt` sidecar) exactly
    where store/receipts expect them. `tamper=True` signs OTHER bytes, which is
    what an edited-after-signing artifact looks like from brief time."""
    cp = {"session_id": session,
          "project_slug": slug if slug is not None else store.project_slug(project),
          "working_context": {}, "epistemic_snapshot": {}}
    if receipts_era:
        cp["receipts"] = True
    path = config.checkpoint_dir() / f"{session}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cp, indent=2), encoding="utf-8")
    if sidecar:
        signed = b"other bytes entirely" if tamper else path.read_bytes()
        # The JWS is session-derived so a test can tell WHICH origin was
        # verified from the CLI capture alone.
        path.with_suffix(".receipt").write_text(json.dumps({
            "jws": f"{session}.bbb.ccc",
            "receipt": {"outputs_hash": receipts._multibase_sha256(signed)},
            "kid": "daimon-1", "performer_id": "tester"}))
    return path


@pytest.fixture
def receipts_on(tmp_path, monkeypatch, fake_cli):
    """Receipt-validity fully armed: feature flag on, a fake vitni CLI on
    DAIMON_VITNI_CLI, a cached public key. Returns the CLI capture path — its
    NON-existence is how a test proves no subprocess ever ran."""
    monkeypatch.setenv("DAIMON_RECEIPTS", "1")
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    _pubkey_dir(tmp_path, monkeypatch)
    return fake_cli


def _vitni_calls(capture):
    if not capture.exists():
        return []
    return [json.loads(x) for x in capture.read_text().splitlines() if x.strip()]


def test_receipt_valid_confirms_and_leaves_item_untouched(receipts_on, proj):
    _signed_origin("S-origin", proj)
    cp = _cp_origins(["S-origin"])
    stats = worldcheck.check(cp, proj)
    # #839: a confirmed receipt now also emits a cure CANDIDATE under the
    # reserved key. Popped here exactly as the CLI pops it, so this stays an
    # assertion about the counters.
    stats.pop(worldcheck.LEDGER_KEY, None)
    assert stats == {"confirmed": 1, "contradicted": 0, "skipped": 0,
                     "receipt-validity:confirmed": 1}
    assert "_worldcheck" not in cp["working_context"]["open_questions"][0]
    calls = _vitni_calls(receipts_on)
    assert [c["cmd"] for c in calls] == ["verify"]


def test_receipt_cli_verify_payload_matches_the_receipts_contract(receipts_on, proj):
    # Same subcommand and same stdin shape `receipts._verify_receipt` builds —
    # only the runner differs (Popen under worldcheck's deadline instead of a
    # blocking subprocess.run with a 10s timeout).
    _signed_origin("S-origin", proj)
    worldcheck.check(_cp_origins(["S-origin"]), proj)
    sent = json.loads(_vitni_calls(receipts_on)[0]["stdin"])
    assert sent["signed_receipt"] == "S-origin.bbb.ccc"
    assert sent["policy"] == {"expected_binding": "local",
                              "expected_method": receipts.METHOD}
    assert list(sent["keys"]) == ["tester"]
    assert list(sent["keys"]["tester"]) == ["daimon-1"]


def test_receipt_cli_rejection_stamps_and_feeds_the_ledger(
    receipts_on, proj, monkeypatch
):
    monkeypatch.setenv("FAKE_VITNI_VERDICT", "signature_invalid")
    cp = _cp_origins(["S-origin"])
    _signed_origin("S-origin", proj)
    stats = worldcheck.check(cp, proj)
    assert stats["contradicted"] == 1
    assert stats["receipt-validity:contradicted"] == 1
    item = cp["working_context"]["open_questions"][0]
    # Bounded literals only: the note rides into briefing output and the
    # hook-injected LLM context, so no session id and no CLI text may reach it.
    assert item["_worldcheck"] == {
        "note": "signed receipt failed verification", "status": "unverified"}
    assert "S-origin" not in item["_worldcheck"]["note"]
    assert stats[worldcheck.LEDGER_KEY] == [("o-000001", "receipt", "receipt-invalid")]


def test_receipt_tampered_bytes_flag_without_any_subprocess(receipts_on, proj):
    # Phase (a) is FREE (sidecar + sha256, no exec). A byte mismatch is already
    # a terminal answer, so the CLI must never be spawned for it.
    _signed_origin("S-origin", proj, tamper=True)
    cp = _cp_origins(["S-origin"])
    stats = worldcheck.check(cp, proj)
    assert stats["receipt-validity:contradicted"] == 1
    assert cp["working_context"]["open_questions"][0]["_worldcheck"] == {
        "note": "signed receipt no longer matches checkpoint bytes",
        "status": "unverified"}
    assert stats[worldcheck.LEDGER_KEY] == [("o-000001", "receipt", "receipt-tampered")]
    assert _vitni_calls(receipts_on) == []


def test_receipt_era_origin_with_no_sidecar_is_tampered(receipts_on, proj):
    # Marked receipt-era but the receipt is gone: removed or lost, and
    # provenance cannot be confirmed — the same verdict verify-receipt gives.
    _signed_origin("S-origin", proj, sidecar=False)
    stats = worldcheck.check(_cp_origins(["S-origin"]), proj)
    assert stats["receipt-validity:contradicted"] == 1
    assert _vitni_calls(receipts_on) == []


def test_receipt_pre_receipt_origin_skips_silently(receipts_on, proj):
    # An origin written before receipts existed has nothing to verify. It is a
    # SKIP, not a contradiction — no retroactive downgrades (#204).
    _signed_origin("S-origin", proj, sidecar=False, receipts_era=False)
    cp = _cp_origins(["S-origin"])
    stats = worldcheck.check(cp, proj)
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "receipt-validity:skipped": 1}
    assert "_worldcheck" not in cp["working_context"]["open_questions"][0]
    assert _vitni_calls(receipts_on) == []


def test_receipt_item_without_origin_session_makes_no_claim(receipts_on, proj):
    # Pre-#268 carried items carry no origin binding — nothing to check, and
    # nothing to count either (the same bar a bare "#48" mention meets).
    stats = worldcheck.check(_cp_origins([None]), proj)
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 0}
    assert _vitni_calls(receipts_on) == []


def test_receipt_feature_off_makes_no_claim(receipts_on, proj, monkeypatch):
    monkeypatch.delenv("DAIMON_RECEIPTS", raising=False)
    _signed_origin("S-origin", proj)
    stats = worldcheck.check(_cp_origins(["S-origin"]), proj)
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 0}
    assert _vitni_calls(receipts_on) == []


def test_receipt_gc_d_origin_makes_no_claim(receipts_on, proj):
    # A GC'd origin is a NORMAL skip: the store keeps a bounded number of
    # per-session files, so an old origin being gone says nothing about the
    # claim. Never a contradiction.
    stats = worldcheck.check(_cp_origins(["S-gone"]), proj)
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 0}
    assert _vitni_calls(receipts_on) == []


def test_receipt_foreign_project_origin_makes_no_claim(receipts_on, proj):
    # A checkpoint that exists but belongs elsewhere cannot vouch for a claim
    # here — capture._origin_on_disk's rule, reused verbatim.
    _signed_origin("S-origin", proj, slug="some-other-project")
    stats = worldcheck.check(_cp_origins(["S-origin"]), proj)
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 0}
    assert _vitni_calls(receipts_on) == []


def test_receipt_missing_cli_skips_silently(receipts_on, proj, monkeypatch):
    monkeypatch.setenv("DAIMON_VITNI_CLI", "vitni-verify-that-does-not-exist")
    _signed_origin("S-origin", proj)
    cp = _cp_origins(["S-origin"])
    stats = worldcheck.check(cp, proj)
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "receipt-validity:skipped": 1}
    assert "_worldcheck" not in cp["working_context"]["open_questions"][0]


def test_receipt_missing_pubkey_skips_silently(receipts_on, proj, tmp_path,
                                               monkeypatch):
    monkeypatch.setenv("DAIMON_KEYS_DIR", str(tmp_path / "no-keys-here"))
    _signed_origin("S-origin", proj)
    stats = worldcheck.check(_cp_origins(["S-origin"]), proj)
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "receipt-validity:skipped": 1}
    assert _vitni_calls(receipts_on) == []


def test_receipt_garbage_cli_output_skips(receipts_on, proj, monkeypatch):
    # Unparseable output is not a rejection: a broken verifier must never be
    # read as "this receipt is bad" (don't-guess bias, the module's stance).
    monkeypatch.setenv("FAKE_VITNI_MODE", "garbage")
    _signed_origin("S-origin", proj)
    cp = _cp_origins(["S-origin"])
    stats = worldcheck.check(cp, proj)
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "receipt-validity:skipped": 1}
    assert "_worldcheck" not in cp["working_context"]["open_questions"][0]


def test_receipt_nonzero_rc_skips(receipts_on, proj, monkeypatch):
    monkeypatch.setenv("FAKE_VITNI_MODE", "rc1")
    _signed_origin("S-origin", proj)
    stats = worldcheck.check(_cp_origins(["S-origin"]), proj)
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "receipt-validity:skipped": 1}


def test_receipt_hanging_cli_is_killed_at_the_deadline(receipts_on, proj,
                                                       monkeypatch):
    # receipts._run_cli would wait _CLI_TIMEOUT=10s — twelve times the WHOLE
    # worldcheck budget. Under worldcheck's own deadline machinery it is killed
    # and skipped, and the render is never blocked.
    monkeypatch.setenv("FAKE_VITNI_MODE", "hang")
    monkeypatch.setattr(worldcheck, "BUDGET_SECONDS", 0.3)
    _signed_origin("S-origin", proj)
    start = time.monotonic()
    stats = worldcheck.check(_cp_origins(["S-origin"]), proj)
    assert time.monotonic() - start < 3.0
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "receipt-validity:skipped": 1}


def test_receipt_probes_one_origin_per_day_by_rotation(receipts_on, proj,
                                                       monkeypatch):
    # Day-bucket ROTATION, not a hash-modulo gate: a sha1(origin) % N scheme
    # leaves some origins deterministically never sampled (permanent blind
    # spots), while rotation covers every origin over consecutive days.
    _signed_origin("S-a", proj)
    _signed_origin("S-b", proj)
    monkeypatch.setattr(worldcheck, "_day_bucket", lambda: 4)  # 4 % 2 == 0
    worldcheck.check(_cp_origins(["S-a", "S-b"]), proj)
    assert len(_vitni_calls(receipts_on)) == 1
    monkeypatch.setattr(worldcheck, "_day_bucket", lambda: 5)  # 5 % 2 == 1
    stats = worldcheck.check(_cp_origins(["S-a", "S-b"]), proj)
    assert len(_vitni_calls(receipts_on)) == 2
    # One probe per brief either way: the other origin makes no claim at all.
    stats.pop(worldcheck.LEDGER_KEY, None)  # #839 cure candidate
    assert stats == {"confirmed": 1, "contradicted": 0, "skipped": 0,
                     "receipt-validity:confirmed": 1}


def test_receipt_rotation_reaches_every_origin_over_days(receipts_on, proj,
                                                         monkeypatch):
    _signed_origin("S-a", proj)
    _signed_origin("S-b", proj)
    _signed_origin("S-c", proj)
    for day in range(3):
        monkeypatch.setattr(worldcheck, "_day_bucket", lambda d=day: d)
        stats = worldcheck.check(_cp_origins(["S-a", "S-b", "S-c"]), proj)
        assert stats["receipt-validity:confirmed"] == 1  # exactly one per day
    # Three consecutive days, three distinct origins verified: no origin is
    # left permanently unsampled, which is the whole point of rotation.
    sent = {json.loads(c["stdin"])["signed_receipt"] for c in
            _vitni_calls(receipts_on)}
    assert sent == {"S-a.bbb.ccc", "S-b.bbb.ccc", "S-c.bbb.ccc"}


def test_receipt_one_probe_stamps_every_item_sharing_that_origin(
    receipts_on, proj, monkeypatch
):
    # Dedup by origin, same as slice 1 dedups by ref: ONE probe, every claim
    # naming that target scored against it.
    monkeypatch.setenv("FAKE_VITNI_VERDICT", "signature_invalid")
    _signed_origin("S-origin", proj)
    cp = _cp_origins(["S-origin", "S-origin"])
    stats = worldcheck.check(cp, proj)
    assert len(_vitni_calls(receipts_on)) == 1
    assert stats["receipt-validity:contradicted"] == 2
    assert len(stats[worldcheck.LEDGER_KEY]) == 2
    for item in cp["working_context"]["open_questions"]:
        assert item["_worldcheck"]["status"] == "unverified"


def test_receipt_never_overwrites_a_text_class_stamp(receipts_on, proj,
                                                     monkeypatch, fake_gh):
    # An item can carry BOTH a text claim and a receipt claim. The text stamp
    # is the more actionable one (it names what changed and drives a `daimon
    # resolve --status`), so it WINS — but the receipt outcome still counts and
    # still reaches the rejection ledger.
    stats, cp = _two_axis_check(proj, monkeypatch, fake_gh, gh_state="MERGED",
                                vitni_verdict="signature_invalid")
    item = cp["working_context"]["open_questions"][0]
    assert item["_worldcheck"] == {"note": "#60 merged", "status": "merged"}
    assert stats["pr-state:contradicted"] == 1
    assert stats["receipt-validity:contradicted"] == 1
    assert stats[worldcheck.LEDGER_KEY][0][:3] == (
        "o-000001", "pr-state", "claim-contradicted")
    assert stats[worldcheck.LEDGER_KEY][1:] == [("o-000001", "receipt", "receipt-invalid")]


def test_two_axis_item_counts_once_in_the_aggregates(receipts_on, proj,
                                                     monkeypatch, fake_gh):
    """#830: the three aggregates are counted per ITEM (the docstring's
    promise, and what cli's usage counters emit under), so an item carrying
    BOTH a text claim and a receipt-validity claim increments them once —
    while the per-class keys keep the per-claim detail."""
    stats, _cp_out = _two_axis_check(proj, monkeypatch, fake_gh,
                                     gh_state="MERGED",
                                     vitni_verdict="signature_invalid")
    assert (stats["confirmed"] + stats["contradicted"] + stats["skipped"]) == 1
    assert stats["contradicted"] == 1
    assert stats["pr-state:contradicted"] == 1
    assert stats["receipt-validity:contradicted"] == 1


def test_two_axis_rollup_contradiction_takes_precedence(receipts_on, proj,
                                                        monkeypatch, fake_gh):
    """#833 precedence rollup (supersedes the #832 first-outcome pin): a
    text-confirmed, receipt-contradicted item aggregates as CONTRADICTED —
    the aggregate agrees with the surface the item renders with, since a
    contradiction on any axis outranks the ground marker at render time.
    Per-claim surfaces are unchanged: per-class keys, both stamps, and the
    ledger row all stay."""
    stats, cp = _two_axis_check(proj, monkeypatch, fake_gh, gh_state="OPEN",
                                vitni_verdict="signature_invalid")
    assert stats["contradicted"] == 1
    assert stats["confirmed"] == 0
    assert stats["pr-state:confirmed"] == 1
    assert stats["receipt-validity:contradicted"] == 1
    assert stats[worldcheck.LEDGER_KEY][0][:3] == (
        "o-000001", "pr-state-ok", "claim-confirmed")
    assert stats[worldcheck.LEDGER_KEY][1:] == [
        ("o-000001", "receipt", "receipt-invalid")]
    item = cp["working_context"]["open_questions"][0]
    assert item["_worldcheck_confirmed"] is True
    assert item["_worldcheck"]["status"] == "unverified"


def test_starved_text_claim_does_not_swallow_a_receipt_contradiction(
        receipts_on, proj, monkeypatch, fake_gh):
    """#833: six items share one origin, so the probe plan fills at
    MAX_PROBES (items 1-4's text probes + the shared receipt key) and items
    5-6's text claims starve to "skipped" — while the shared receipt answer
    still lands and comes back invalid. Those items are stamped, rendered,
    and ledgered as contradicted; the aggregate must agree, never count
    them under the starved axis."""
    stats, _cp_out = _two_axis_check(proj, monkeypatch, fake_gh,
                                     gh_state="OPEN",
                                     vitni_verdict="signature_invalid", n=6)
    assert stats["pr-state:confirmed"] == 4
    assert stats["pr-state:skipped"] == 2          # the starved text claims
    assert stats["receipt-validity:contradicted"] == 6
    assert stats["contradicted"] == 6
    assert stats["confirmed"] == 0
    assert stats["skipped"] == 0


def test_starved_text_claim_does_not_swallow_a_receipt_confirmation(
        receipts_on, proj, monkeypatch, fake_gh):
    """#833 mirror case: text starved to "skipped", receipt confirmed — the
    item carries the solid-ground stamp, so the aggregate says confirmed,
    never skipped."""
    stats, cp = _two_axis_check(proj, monkeypatch, fake_gh, gh_state="OPEN",
                                n=6)
    assert stats["pr-state:skipped"] == 2
    assert stats["receipt-validity:confirmed"] == 6
    assert stats["confirmed"] == 6
    assert stats["skipped"] == 0
    for item in cp["working_context"]["open_questions"]:
        assert item["_worldcheck_confirmed"] is True


def test_single_axis_aggregates_are_unchanged(receipts_on, proj):
    """#830 regression guard: items with ONE claim keep counting exactly as
    before the per-item rollup."""
    _signed_origin("S-origin", proj)
    cp = _cp_origins(["S-origin", "S-origin"])
    stats = worldcheck.check(cp, proj)
    assert (stats["confirmed"], stats["contradicted"], stats["skipped"]) \
        == (2, 0, 0)
    assert stats["receipt-validity:confirmed"] == 2


def test_receipt_claims_are_carried_only(receipts_on, proj):
    _signed_origin("S-origin", proj)
    cp = _cp_origins(["S-origin"])
    for item in cp["working_context"]["open_questions"]:
        item.pop("carried_from")
    stats = worldcheck.check(cp, proj)
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 0}
    assert _vitni_calls(receipts_on) == []


def test_receipt_happy_path_emits_a_cure_candidate_and_all_int_counters(
        receipts_on, proj):
    # This asserted that the reserved key was ABSENT on the happy path, which
    # was a proxy for the property that actually matters: the counter dict the
    # CLI iterates stays all-ints. #839 made a confirmed receipt emit a cure
    # candidate, so the proxy no longer holds while the property still does
    # (the CLI pops the key before the counter loop, as this does).
    #
    # Emitting unconditionally is deliberate. worldcheck writes nothing to
    # disk by contract, so it reports what it found and the write boundary
    # decides whether a cure changes anything worth recording.
    _signed_origin("S-origin", proj)
    stats = worldcheck.check(_cp_origins(["S-origin"]), proj)
    rows = stats.pop(worldcheck.LEDGER_KEY, ())
    assert [(check, reason) for _ref, check, reason in rows] == [
        (worldcheck.LEDGER_CONFIRM_CHECK, "receipt-valid")]
    assert all(isinstance(v, int) for v in stats.values())


def test_receipt_idless_item_yields_no_ledger_row(receipts_on, proj, monkeypatch):
    # A ledger entry nobody can trace back is noise (serializer's rule).
    monkeypatch.setenv("FAKE_VITNI_VERDICT", "signature_invalid")
    _signed_origin("S-origin", proj)
    cp = _cp_origins(["S-origin"])
    cp["working_context"]["open_questions"][0].pop("id")
    stats = worldcheck.check(cp, proj)
    assert stats["receipt-validity:contradicted"] == 1
    assert worldcheck.LEDGER_KEY not in stats


def test_receipt_check_writes_nothing_to_disk(receipts_on, proj, monkeypatch):
    # worldcheck's hardest constraint: transient stamps only. The ledger write
    # is the CLI's job, precisely so this stays true.
    monkeypatch.setenv("FAKE_VITNI_VERDICT", "signature_invalid")
    _signed_origin("S-origin", proj)

    def _boom(*a, **k):
        raise AssertionError("worldcheck must never write to the ledger itself")

    monkeypatch.setattr(store, "append_verification", _boom)
    stats = worldcheck.check(_cp_origins(["S-origin"]), proj)
    assert stats["receipt-validity:contradicted"] == 1


# ---- #919: last-run receipt-probe telemetry ----------------------------------
#
# check()'s own return dict is asserted by exact equality all over this file,
# so the population facts #919 needs (how many origins were eligible, how many
# were actually sampled) ride a SEPARATE module-level record instead, read by
# the CLI right after check() returns. These tests pin that record directly.


def test_last_receipt_probe_counts_eligible_before_sampling_caps_it(
        receipts_on, proj, monkeypatch):
    # Two eligible origins, MAX_RECEIPT_PROBES caps the sample at one: the
    # whole point of exposing `eligible` separately from `attempted`.
    _signed_origin("S-a", proj)
    _signed_origin("S-b", proj)
    monkeypatch.setattr(worldcheck, "_day_bucket", lambda: 0)
    probe: dict = {}
    worldcheck.check(_cp_origins(["S-a", "S-b"]), proj, probe=probe)
    assert probe == {"attempted": 1, "eligible": 2}


def test_last_receipt_probe_zero_when_nothing_eligible(receipts_on, proj):
    # No signed origin on disk at all -> nothing eligible, nothing attempted.
    probe: dict = {}
    stats = worldcheck.check(_cp_origins(["S-ghost"]), proj, probe=probe)
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 0}
    assert probe == {"attempted": 0, "eligible": 0}


def test_last_receipt_probe_resets_on_a_checkpoint_with_nothing_carried(
        receipts_on, proj):
    # A dict a caller reuses still holds the last reading; a checkpoint with
    # nothing carried at all must overwrite it with zeros, never leave it.
    _signed_origin("S-origin", proj)
    probe: dict = {}
    worldcheck.check(_cp_origins(["S-origin"]), proj, probe=probe)
    assert probe["attempted"] == 1
    empty_cp = {"session_id": "S-now", "working_context": {}, "epistemic_snapshot": {}}
    stats = worldcheck.check(empty_cp, proj, probe=probe)
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 0}
    assert probe == {"attempted": 0, "eligible": 0}


def test_receipt_probe_is_not_module_state(receipts_on, proj):
    # A run that is given no `probe` leaves nothing behind for the next one
    # (the leak that failed unrelated tests depending on run order).
    _signed_origin("S-origin", proj)
    worldcheck.check(_cp_origins(["S-origin"]), proj)
    assert not hasattr(worldcheck, "last_receipt_probe")


def test_last_receipt_probe_zero_when_receipts_disabled(
        receipts_on, proj, monkeypatch):
    monkeypatch.delenv("DAIMON_RECEIPTS", raising=False)
    _signed_origin("S-origin", proj)
    probe: dict = {}
    worldcheck.check(_cp_origins(["S-origin"]), proj, probe=probe)
    assert probe == {"attempted": 0, "eligible": 0}


# ---- #439 fail-open branches ------------------------------------------------
#
# Every branch below is a SILENT SKIP by contract, which is exactly why each
# needs its own test: a fail-open `except` that quietly returns the wrong
# answer looks identical to one that works. The assertions pin the OUTCOME
# (all-zeros or a skipped counter, never a stamp, never a raise), not merely
# that nothing escaped.


def test_receipt_unknown_project_slug_makes_no_claim(receipts_on):
    # An unnameable project cannot be compared against an origin's
    # `project_slug`, so eligibility is unanswerable and nothing is claimed.
    # store.project_slug answers None for a blank dir — the same "unknown
    # project" the ledger and event writers refuse to write for.
    cp = _cp_origins(["S-origin"])
    stats = worldcheck.check(cp, "   ")
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 0}
    assert "_worldcheck" not in cp["working_context"]["open_questions"][0]
    assert _vitni_calls(receipts_on) == []


def test_receipt_eligibility_scan_stops_at_an_exhausted_budget(
    receipts_on, proj, monkeypatch
):
    # The scan reads one checkpoint per DISTINCT origin, so it runs UNDER the
    # aggregate deadline like every probe. An already-spent budget must stop
    # it before the first read, not merely discard the result afterwards.
    _signed_origin("S-a", proj)
    _signed_origin("S-b", proj)
    monkeypatch.setattr(worldcheck, "BUDGET_SECONDS", -1.0)

    def _boom(*a, **k):
        raise AssertionError("an exhausted budget must stop the scan cold")

    monkeypatch.setattr(store, "read_checkpoint", _boom)
    cp = _cp_origins(["S-a", "S-b"])
    stats = worldcheck.check(cp, proj)
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 0}
    assert "_worldcheck" not in cp["working_context"]["open_questions"][0]
    assert _vitni_calls(receipts_on) == []


def test_receipt_origin_gc_d_between_collection_and_probe_skips(
    receipts_on, proj, monkeypatch
):
    # Eligibility and the probe are two separate reads, and GC runs on its own
    # schedule between them. A checkpoint that was there at collection and
    # gone at probe time is a SKIP: its absence says nothing about the claim.
    _signed_origin("S-origin", proj)
    real = store.read_checkpoint
    calls = []

    def _vanishing(session_id):
        calls.append(session_id)
        return real(session_id) if len(calls) == 1 else None

    monkeypatch.setattr(store, "read_checkpoint", _vanishing)
    cp = _cp_origins(["S-origin"])
    stats = worldcheck.check(cp, proj)
    assert len(calls) == 2  # once for eligibility, once at probe time
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "receipt-validity:skipped": 1}
    assert "_worldcheck" not in cp["working_context"]["open_questions"][0]
    assert _vitni_calls(receipts_on) == []


def test_receipt_phase_a_failure_skips_without_spawning(receipts_on, proj,
                                                        monkeypatch):
    # Phase (a) is a file read plus a sha256, and either can fail on a torn
    # store. A raise there must not be read as tampering and must not fall
    # through to the CLI — an unanswerable check is a skip, not a verdict.
    _signed_origin("S-origin", proj)

    def _boom(_checkpoint):
        raise OSError("store went away mid-read")

    monkeypatch.setattr(receipts, "verbatim_degraded", _boom)
    cp = _cp_origins(["S-origin"])
    stats = worldcheck.check(cp, proj)
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "receipt-validity:skipped": 1}
    assert "_worldcheck" not in cp["working_context"]["open_questions"][0]
    assert _vitni_calls(receipts_on) == []


def test_receipt_unwritable_stdin_skips_without_leaking_the_payload(
    receipts_on, proj, monkeypatch
):
    # The child can die between spawn and write (a killed verifier, a full
    # pipe on a wedged host). The write raises, the probe answers nothing, and
    # the briefing renders — the payload simply never arrives.
    _signed_origin("S-origin", proj)
    real_popen = worldcheck.subprocess.Popen

    class _DeadStdin:
        def write(self, _payload):
            raise BrokenPipeError("child already gone")

        def close(self):
            raise AssertionError("close is unreachable once write raised")

    def _popen(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        if proc.stdin is not None:
            proc.stdin.close()  # hand the child EOF; the fake replaces the handle
            proc.stdin = _DeadStdin()
        return proc

    monkeypatch.setattr(worldcheck.subprocess, "Popen", _popen)
    cp = _cp_origins(["S-origin"])
    stats = worldcheck.check(cp, proj)
    assert stats == {"confirmed": 0, "contradicted": 0, "skipped": 1,
                     "receipt-validity:skipped": 1}
    assert "_worldcheck" not in cp["working_context"]["open_questions"][0]
    # The CLI ran but received NOTHING — proof the failure was the write, not
    # a rejection the verifier actually reached a conclusion about.
    assert [c["stdin"] for c in _vitni_calls(receipts_on)] == [""]


# ---- #439 CLI wiring --------------------------------------------------------


def _verification_rows(project):
    path = config.checkpoint_dir() / store.project_slug(project) / "verification.jsonl"
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def test_cli_brief_receipt_failure_appends_a_verification_row(
    monkeypatch, tmp_path, capsys, receipts_on, proj
):
    monkeypatch.setenv("FAKE_VITNI_VERDICT", "signature_invalid")
    _signed_origin("S-origin", proj)
    cp = _cp_origins(["S-origin"])
    store.write_checkpoint("S-now", cp, project_dir=proj, writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_WORLDCHECK", "1")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", proj)
    rc = cli.main(["brief"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "⚠ state changed since capture: signed receipt failed verification" in out
    rows = _verification_rows(proj)
    assert len(rows) == 1
    assert rows[0]["check"] == "receipt"
    assert rows[0]["reason"] == "receipt-invalid"
    assert rows[0]["item_ref"] == "o-000001"
    # A POINTER and a REASON CODE, never the item's text (#376).
    assert "note 0" not in json.dumps(rows[0])
    usage = _usage_lines(tmp_path)
    assert _usage_count(usage, "worldcheck:receipt-validity:contradicted") == 1
    assert sum(1 for ln in usage if ln.endswith(" worldcheck:contradicted")) == 1


def test_cli_brief_receipt_confirmed_writes_no_verification_row(
    monkeypatch, tmp_path, capsys, receipts_on, proj
):
    _signed_origin("S-origin", proj)
    store.write_checkpoint("S-now", _cp_origins(["S-origin"]), project_dir=proj, writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_WORLDCHECK", "1")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", proj)
    assert cli.main(["brief"]) == 0
    capsys.readouterr()
    assert _verification_rows(proj) == []
    usage = _usage_lines(tmp_path)
    assert _usage_count(usage, "worldcheck:receipt-validity:confirmed") == 1


# ---- #1181: why a claim was skipped ------------------------------------------


def _skips(cp, project):
    reasons: list = []
    stats = worldcheck.check(cp, project, skip_reasons=reasons)
    return stats, reasons


def test_skip_reasons_closed_vocabulary():
    assert worldcheck.SKIP_REASONS == frozenset({
        "cap", "deadline", "git-refused", "no-gh", "no-remote", "probe-error",
        "exit-nonzero", "unparseable", "unanswerable", "unknown"})


def test_check_return_unchanged_with_skip_reasons(monkeypatch, fake_gh, proj):
    gh, _log = fake_gh("exit 1")
    _enable_probes(monkeypatch, gh)
    (Path(proj) / "src").mkdir()
    texts = ["PR #60 awaiting review", "the fix lives in src/fix.py"]
    plain = worldcheck.check(_cp(texts), proj)
    stats, reasons = _skips(_cp(texts), proj)
    assert stats == plain
    assert "skip_reasons" not in stats
    assert reasons == ["pr-state:skipped-exit-nonzero"]


def test_no_skips_no_reasons(monkeypatch, fake_gh, proj):
    gh, _log = fake_gh()
    _enable_probes(monkeypatch, gh)
    stats, reasons = _skips(_cp(["PR #60 awaiting review"]), proj)
    assert stats["confirmed"] == 1
    assert reasons == []


def test_skip_reason_cap(monkeypatch, fake_gh, proj):
    gh, _log = fake_gh()
    _enable_probes(monkeypatch, gh)
    texts = [f"PR #{n} awaiting review" for n in range(101, 108)]
    _stats, reasons = _skips(_cp(texts), proj)
    assert reasons == ["pr-state:skipped-cap"] * 2


def test_skip_reason_is_per_claim_not_per_target(monkeypatch, fake_gh, proj):
    # Two items naming the same PR share one probe and one reason, but each
    # claim is its own skipped line (the per-class counter's unit).
    gh, _log = fake_gh("exit 1")
    _enable_probes(monkeypatch, gh)
    cp = _cp(["PR #60 awaiting review", "PR #60 still open"])
    stats, reasons = _skips(cp, proj)
    assert stats["pr-state:skipped"] == 2
    assert reasons == ["pr-state:skipped-exit-nonzero"] * 2


def test_skip_reason_deadline_local_probe(monkeypatch, tmp_path):
    project = tmp_path / "repo"
    project.mkdir()
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    monkeypatch.setattr(worldcheck, "BUDGET_SECONDS", -1.0)
    _stats, reasons = _skips(_cp(["the fix lives in src/fix.py"]), str(project))
    assert reasons == ["file-exists:skipped-deadline"]


def test_skip_reason_deadline_subprocess_probe(monkeypatch, fake_gh, proj):
    gh, _log = fake_gh("sleep 5\necho '{\"state\":\"OPEN\"}'")
    _enable_probes(monkeypatch, gh)
    monkeypatch.setattr(worldcheck, "BUDGET_SECONDS", 0.2)
    _stats, reasons = _skips(_cp(["PR #60 awaiting review"]), proj)
    assert reasons == ["pr-state:skipped-deadline"]


def test_skip_reason_no_gh(monkeypatch):
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    monkeypatch.setattr(worldcheck, "_remote_state", lambda project: "github")
    stats, reasons = _skips(_cp(["PR #60 awaiting review"]), "/p/A")
    assert stats["pr-state:skipped"] == 1
    assert reasons == ["pr-state:skipped-no-gh"]


def test_skip_reason_no_remote_from_a_real_git_repo(monkeypatch, fake_gh, tmp_path):
    gh, log = fake_gh()
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: gh)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    _stats, reasons = _skips(_cp(["PR #60 awaiting review"]), str(repo))
    assert reasons == ["pr-state:skipped-no-remote"]
    assert _calls(log) == []


def test_skip_reason_git_failure_is_probe_error_not_no_remote(
    monkeypatch, fake_gh, proj
):
    # `proj` is a plain directory: git exits non-zero. That says nothing about
    # remotes, so it must not be reported as "no-remote".
    gh, _log = fake_gh()
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: gh)
    _stats, reasons = _skips(_cp(["PR #60 awaiting review"]), proj)
    assert reasons == ["pr-state:skipped-probe-error"]


def test_skip_reason_git_timeout_is_probe_error(monkeypatch, fake_gh, proj):
    gh, _log = fake_gh()
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: gh)

    def slow(*_a, **_k):
        raise subprocess.TimeoutExpired(cmd="git", timeout=2)
    monkeypatch.setattr(worldcheck.subprocess, "run", slow)
    _stats, reasons = _skips(_cp(["PR #60 awaiting review"]), proj)
    assert reasons == ["pr-state:skipped-probe-error"]


def test_skip_reason_spawn_failure_is_probe_error(monkeypatch, fake_gh, proj):
    gh, _log = fake_gh()
    _enable_probes(monkeypatch, gh)

    def no_spawn(*_a, **_k):
        raise OSError("gh vanished")
    monkeypatch.setattr(worldcheck.subprocess, "Popen", no_spawn)
    _stats, reasons = _skips(_cp(["PR #60 awaiting review"]), proj)
    assert reasons == ["pr-state:skipped-probe-error"]


def test_skip_reason_local_probe_raising_is_probe_error(monkeypatch, tmp_path):
    project = tmp_path / "repo"
    project.mkdir()
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)

    def boom(*_a, **_k):
        raise RuntimeError("probe blew up")
    monkeypatch.setattr(worldcheck, "_local_probe", boom)
    _stats, reasons = _skips(_cp(["the fix lives in src/fix.py"]), str(project))
    assert reasons == ["file-exists:skipped-probe-error"]


def test_skip_reason_communicate_failing_after_a_normal_exit_is_probe_error(
    monkeypatch, fake_gh, proj
):
    gh, _log = fake_gh()
    _enable_probes(monkeypatch, gh)

    class _Exited:
        returncode = 0
        stdin = None

        def poll(self):
            return 0

        def communicate(self, timeout=None):
            raise subprocess.TimeoutExpired(cmd="gh", timeout=1)

    monkeypatch.setattr(worldcheck.subprocess, "Popen",
                        lambda *_a, **_k: _Exited())
    _stats, reasons = _skips(_cp(["PR #60 awaiting review"]), proj)
    assert reasons == ["pr-state:skipped-probe-error"]


def test_skip_reason_exit_nonzero(monkeypatch, fake_gh, proj):
    gh, _log = fake_gh("exit 1")
    _enable_probes(monkeypatch, gh)
    _stats, reasons = _skips(_cp(["PR #60 awaiting review"]), proj)
    assert reasons == ["pr-state:skipped-exit-nonzero"]


@pytest.mark.parametrize("body", [
    "echo 'not json at all'",
    "echo '{\"state\":\"WEIRD\"}'",
])
def test_skip_reason_unparseable(monkeypatch, fake_gh, proj, body):
    gh, _log = fake_gh(body)
    _enable_probes(monkeypatch, gh)
    _stats, reasons = _skips(_cp(["PR #60 awaiting review"]), proj)
    assert reasons == ["pr-state:skipped-unparseable"]


def test_skip_reason_unparseable_when_the_parser_raises(monkeypatch, fake_gh, proj):
    gh, _log = fake_gh()
    _enable_probes(monkeypatch, gh)
    # Patching the module attribute works because `_gh_probes` reads
    # `_parse_gh_state` when it builds each Probe, inside check(), after this
    # patch is in place. If probes ever bind the parser earlier (at import),
    # patch the Probe's `parse` field instead.

    def boom(_out):
        raise ValueError("parser bug")
    monkeypatch.setattr(worldcheck, "_parse_gh_state", boom)
    _stats, reasons = _skips(_cp(["PR #60 awaiting review"]), proj)
    assert reasons == ["pr-state:skipped-unparseable"]


def test_skip_reason_unanswerable_symlink_escape(monkeypatch, tmp_path):
    project = tmp_path / "repo"
    project.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.py").write_text("x = 1\n")
    (project / "link").symlink_to(outside)
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    _stats, reasons = _skips(_cp(["the fix lives in link/secret.py"]), str(project))
    assert reasons == ["file-exists:skipped-unanswerable"]


def test_skip_reason_unanswerable_branch_outside_git(monkeypatch, tmp_path):
    project = tmp_path / "plain"
    project.mkdir()
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    cp = _cp(["work continues on branch feat/397-slice-2, unmerged"])
    _stats, reasons = _skips(cp, str(project))
    assert reasons == ["branch-state:skipped-unanswerable"]


def test_skip_reason_unanswerable_unknown_dependency(monkeypatch, tmp_path):
    project = tmp_path / "repo"
    project.mkdir()
    (project / "uv.lock").write_text(
        '[[package]]\nname = "requests"\nversion = "2.31.0"\n')
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    _stats, reasons = _skips(_cp(["nosuchpkg is pinned to 1.0"]), str(project))
    assert reasons == ["dependency-version:skipped-unanswerable"]


def test_skip_reason_unanswerable_receipt_without_sidecar(receipts_on, proj):
    _signed_origin("S-origin", proj, sidecar=False, receipts_era=False)
    _stats, reasons = _skips(_cp_origins(["S-origin"]), proj)
    assert reasons == ["receipt-validity:skipped-unanswerable"]


def test_skip_reason_unanswerable_receipt_without_cli(receipts_on, proj, monkeypatch):
    monkeypatch.setenv("DAIMON_VITNI_CLI", "vitni-verify-that-does-not-exist")
    _signed_origin("S-origin", proj)
    _stats, reasons = _skips(_cp_origins(["S-origin"]), proj)
    assert reasons == ["receipt-validity:skipped-unanswerable"]


def test_skip_reason_unanswerable_receipt_checkpoint_vanished(
    receipts_on, proj, monkeypatch
):
    _signed_origin("S-origin", proj)
    real = store.read_checkpoint
    calls: list = []

    def vanishing(session_id):
        calls.append(session_id)
        return real(session_id) if len(calls) == 1 else None
    monkeypatch.setattr(store, "read_checkpoint", vanishing)
    _stats, reasons = _skips(_cp_origins(["S-origin"]), proj)
    assert reasons == ["receipt-validity:skipped-unanswerable"]


def test_skip_reason_receipt_collection_raising_is_probe_error(
    receipts_on, proj, monkeypatch
):
    _signed_origin("S-origin", proj)

    def boom(_checkpoint):
        raise OSError("store went away mid-read")
    monkeypatch.setattr(receipts, "verbatim_degraded", boom)
    _stats, reasons = _skips(_cp_origins(["S-origin"]), proj)
    assert reasons == ["receipt-validity:skipped-probe-error"]


def test_skip_reason_receipt_garbage_output_is_unparseable(
    receipts_on, proj, monkeypatch
):
    monkeypatch.setenv("FAKE_VITNI_MODE", "garbage")
    _signed_origin("S-origin", proj)
    _stats, reasons = _skips(_cp_origins(["S-origin"]), proj)
    assert reasons == ["receipt-validity:skipped-unparseable"]


def test_skip_reason_receipt_nonzero_exit(receipts_on, proj, monkeypatch):
    monkeypatch.setenv("FAKE_VITNI_MODE", "rc1")
    _signed_origin("S-origin", proj)
    _stats, reasons = _skips(_cp_origins(["S-origin"]), proj)
    assert reasons == ["receipt-validity:skipped-exit-nonzero"]


def test_skip_reason_receipt_hanging_cli_is_deadline(receipts_on, proj, monkeypatch):
    monkeypatch.setenv("FAKE_VITNI_MODE", "hang")
    monkeypatch.setattr(worldcheck, "BUDGET_SECONDS", 0.3)
    _signed_origin("S-origin", proj)
    _stats, reasons = _skips(_cp_origins(["S-origin"]), proj)
    assert reasons == ["receipt-validity:skipped-deadline"]


def test_skip_reason_unknown_is_the_sentinel_for_an_unexplained_skip(
    monkeypatch, tmp_path
):
    # Nothing in production should reach this: every branch that leaves a key
    # unanswered records why. The sentinel exists so a future branch that
    # forgets shows up as `unknown` (which the autouse sum fixture rejects)
    # instead of being silently relabelled. Call the unwrapped check().
    project = tmp_path / "repo"
    project.mkdir()
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    monkeypatch.setattr(worldcheck, "_run_local", lambda plan, *_a, **_k: {})
    reasons: list = []
    worldcheck.check.__wrapped__(
        _cp(["the fix lives in src/fix.py"]), str(project), skip_reasons=reasons)
    assert reasons == ["file-exists:skipped-unknown"]


def test_skip_reasons_mixed_classes_in_one_check(monkeypatch, fake_gh, tmp_path):
    project = tmp_path / "repo"
    (project / "src").mkdir(parents=True)
    gh, _log = fake_gh("exit 1")
    _enable_probes(monkeypatch, gh)
    cp = _cp(["PR #60 awaiting review", "the fix lives in src/fix.py",
              "PR #61 awaiting review"])
    stats, reasons = _skips(cp, str(project))
    assert stats["pr-state:skipped"] == 2
    assert sorted(reasons) == ["pr-state:skipped-exit-nonzero"] * 2


# ---- #1182: the text claim's own outcome, for the noted line ----------------


def test_text_outcome_is_stamped_per_text_class(monkeypatch, tmp_path):
    project = tmp_path / "repo"
    (project / "src").mkdir(parents=True)
    (project / "src" / "fix.py").write_text("x = 1\n")
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    monkeypatch.setattr(worldcheck, "_remote_state", lambda project: "no-remote")
    cp = _cp(["the fix lives in src/fix.py", "the fix lives in src/other.py",
              "PR #60 awaiting review"])
    worldcheck.check(cp, str(project))
    got = [i["_worldcheck_text"] for i in cp["working_context"]["open_questions"]]
    assert got == ["confirmed", "contradicted", "skipped"]


def test_text_outcome_is_never_stamped_for_receipt_validity(
        receipts_on, proj):
    _signed_origin("S-origin", proj)
    cp = _cp_origins(["S-origin"])
    worldcheck.check(cp, proj)
    item = cp["working_context"]["open_questions"][0]
    assert item["_worldcheck_confirmed"] is True
    assert "_worldcheck_text" not in item


def test_text_outcome_stays_skipped_when_only_the_receipt_confirmed(
        receipts_on, proj, monkeypatch, fake_gh):
    _stats, cp = _two_axis_check(proj, monkeypatch, fake_gh, gh_state="OPEN",
                                 n=6)
    items = cp["working_context"]["open_questions"]
    assert [i["_worldcheck_text"] for i in items] == (
        ["confirmed"] * 4 + ["skipped"] * 2)
    assert all(i["_worldcheck_confirmed"] is True for i in items)
