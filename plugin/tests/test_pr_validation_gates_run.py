"""The PR validation commit gates, run for real against a throwaway repo.

test_pr_template_matches_gates.py pins the workflow TEXT. That catches a gate
that goes back to reading the PR body, but not a gate that keeps the right
words and loses the behaviour: a collector that splits on newline instead of
NUL still contains the format string, and a deleted `exit 1` on the empty
range leaves every pin intact. So each step's `run:` block is extracted from
the workflow byte-for-byte and executed with bash, the way GitHub runs it,
over commits made in a temporary repository.

The parse gate needs node and the pinned @conventional-commits/parser. The
test never reaches the network for it: the parser is taken from the local npm
cache, and the case is skipped with a reason when it is not there.
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest


REPO = Path(__file__).resolve().parents[2]
WORKFLOW = REPO / ".github/workflows/pr-validation.yml"
PARSER = "@conventional-commits/parser@0.4.1"

pytestmark = pytest.mark.skipif(
    shutil.which("git") is None or shutil.which("bash") is None,
    reason="the gates are bash over git; both must be on PATH")


def _run_block(step):
    """The dedented `run: |` block of one named workflow step."""
    lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
    i = next(n for n, ln in enumerate(lines) if ln.strip() == f"- name: {step}")
    while lines[i].strip() != "run: |":
        i += 1
    indent = len(lines[i]) - len(lines[i].lstrip()) + 2
    out = []
    for ln in lines[i + 1:]:
        if ln.strip() == "":
            out.append("")
            continue
        if len(ln) - len(ln.lstrip()) < indent:
            break
        out.append(ln[indent:])
    return "\n".join(out).rstrip("\n") + "\n"


def test_the_extractor_finds_the_three_commit_gates():
    # If a step is renamed the extractor raises StopIteration; this names it.
    assert "git log -z" in _run_block("Collect branch commits")
    assert "BREAKING" in _run_block("Check Breaking-Change Marker")
    assert "parser(" in _run_block("Check Release-Please Can Parse")


class Repo:
    """A fresh repository, isolated from the developer's git configuration."""

    def __init__(self, path):
        self.path = path
        path.mkdir()
        self.env = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
        }
        self.git("init", "-q", "-b", "main")
        self.commit("chore: root")

    def git(self, *args):
        return subprocess.run(
            ["git", "-c", "commit.gpgsign=false", *args], cwd=self.path,
            env=self.env, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, subject, body=None):
        args = ["commit", "-q", "--allow-empty", "-m", subject]
        if body is not None:
            args += ["-m", body]
        self.git(*args)
        return self.git("rev-parse", "HEAD")

    def branch(self, name):
        self.git("checkout", "-q", "-b", name, "main")

    def head(self):
        return self.git("rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path / "repo")


@pytest.fixture
def runner(tmp_path, repo):
    """Run one gate step the way Actions does: bash -eo pipefail, CI env."""
    runner_temp = tmp_path / "runner_temp"
    runner_temp.mkdir()
    scripts = tmp_path / "steps"
    scripts.mkdir()

    def run(step, base, head, extra_env=None):
        script = scripts / (step.replace(" ", "_") + ".sh")
        script.write_text(_run_block(step), encoding="utf-8")
        env = {**repo.env, "RUNNER_TEMP": str(runner_temp),
               "BASE_SHA": base, "HEAD_SHA": head, **(extra_env or {})}
        return subprocess.run(
            ["bash", "-eo", "pipefail", str(script)], cwd=repo.path, env=env,
            capture_output=True, text=True)

    run.commits = runner_temp / "commits"
    run.temp = runner_temp
    return run


def _main(repo):
    return repo.git("rev-parse", "main")


def test_a_body_with_blank_lines_is_collected_as_one_message(repo, runner):
    repo.branch("d")
    message = ("feat(x): paragraphs\n\nFirst paragraph.\n\n"
               "Second paragraph after a blank line.\n\nRefs #2")
    sha = repo.commit("feat(x): paragraphs", message.split("\n\n", 1)[1])
    res = runner("Collect branch commits", _main(repo), repo.head())
    assert res.returncode == 0, res.stdout + res.stderr
    files = sorted(runner.commits.iterdir())
    assert [f.name for f in files] == [f"0001-{sha[:7]}.txt"]
    assert files[0].read_text(encoding="utf-8") == message + "\n"


def test_history_order_and_merge_commits_skipped(repo, runner):
    repo.branch("f")
    first = repo.commit("feat(f): the change")
    repo.git("checkout", "-q", "main")
    repo.commit("chore: main moved on")
    repo.git("checkout", "-q", "f")
    repo.git("merge", "-q", "--no-edit", "main")
    second = repo.commit("fix(f): after the merge")
    res = runner("Collect branch commits", _main(repo), repo.head())
    assert res.returncode == 0, res.stdout + res.stderr
    assert [f.name for f in sorted(runner.commits.iterdir())] == [
        f"0001-{first[:7]}.txt", f"0002-{second[:7]}.txt"]


def test_zero_commits_in_range_fails_instead_of_passing(repo, runner):
    res = runner("Collect branch commits", _main(repo), _main(repo))
    assert res.returncode == 1
    assert "no commits found" in res.stdout
    assert "::error::" in res.stdout


def test_missing_history_is_named_as_the_cause(repo, runner):
    # A shallow or stale checkout lacks the base commit. git log then fails
    # inside the collector; the step must say so rather than blame the branch.
    absent = "deadbeef" * 5
    res = runner("Collect branch commits", absent, repo.head())
    assert res.returncode == 1
    assert "::error::" in res.stdout
    assert "history" in res.stdout and absent in res.stdout
    assert "no commits found" not in res.stdout


def _collect(repo, runner):
    res = runner("Collect branch commits", _main(repo), repo.head())
    assert res.returncode == 0, res.stdout + res.stderr


def test_a_breaking_mention_with_no_marker_fails_naming_the_commit(repo, runner):
    repo.branch("b")
    repo.commit("docs: harmless")
    sha = repo.commit("feat(api): rename the verb",
                      "This is a breaking change for every caller.")
    _collect(repo, runner)
    res = runner("Check Breaking-Change Marker", _main(repo), repo.head())
    assert res.returncode == 1
    assert f"::error::commit {sha[:7]} (feat(api): rename the verb)" in res.stdout
    assert "no '!'" in res.stdout


@pytest.mark.parametrize("subject,body", [
    ("feat(api)!: rename the verb", "This is a breaking change for every caller."),
    ("fix(api): drop the alias",
     "Breaking change for scripts.\n\nBREAKING CHANGE: the alias is gone."),
    ("feat(api): nothing breaks", "Plain body."),
])
def test_a_marked_or_harmless_commit_passes_the_marker_gate(repo, runner, subject, body):
    repo.branch("e")
    repo.commit(subject, body)
    _collect(repo, runner)
    res = runner("Check Breaking-Change Marker", _main(repo), repo.head())
    assert res.returncode == 0, res.stdout + res.stderr


@pytest.fixture(scope="module")
def parser_prefix(tmp_path_factory):
    """The pinned parser installed from the local npm cache only, or a skip."""
    if shutil.which("node") is None or shutil.which("npm") is None:
        pytest.skip("node and npm are needed to run the parse gate")
    prefix = tmp_path_factory.mktemp("parser")
    res = subprocess.run(
        ["npm", "install", "--prefix", str(prefix), "--no-save", "--no-audit",
         "--no-fund", "--silent", "--offline", PARSER],
        capture_output=True, text=True, timeout=120)
    if res.returncode != 0:
        pytest.skip(f"{PARSER} is not in the local npm cache; the parse gate "
                    "cannot run without the network")
    return prefix


def _parse(repo, runner, parser_prefix):
    # The step installs into $RUNNER_TEMP/rp itself; seed that directory from
    # the cache-only install and keep npm offline so the step cannot reach out.
    rp = runner.temp / "rp"
    shutil.copytree(parser_prefix / "node_modules", rp / "node_modules")
    return runner("Check Release-Please Can Parse", _main(repo), repo.head(),
                  {"npm_config_offline": "true"})


def test_a_commit_the_parser_rejects_fails_naming_it(repo, runner, parser_prefix):
    repo.branch("c")
    repo.commit("docs: fine")
    sha = repo.commit("fix(scope): one owner",
                      "foo(bar(x)) was the old call and it is gone.")
    _collect(repo, runner)
    res = _parse(repo, runner, parser_prefix)
    assert res.returncode == 1, res.stdout + res.stderr
    assert f"::error::release-please cannot parse commit {sha[:7]} (fix(scope): one owner)" in res.stdout
    assert "scar 0065" in res.stdout


def test_conventional_commits_with_blank_line_bodies_parse(repo, runner, parser_prefix):
    repo.branch("a")
    repo.commit("feat(cli): add the thing")
    repo.commit("fix(store): close the bucket",
                "First paragraph.\n\nSecond paragraph.\n\nRefs #1")
    _collect(repo, runner)
    res = _parse(repo, runner, parser_prefix)
    assert res.returncode == 0, res.stdout + res.stderr


# #1285: the merge commit body is the PR title (merge_commit_message=PR_TITLE),
# and release-please splits that body on a blank line followed by a type. A
# title that parses therefore lists the change a second time. The gate rejects
# every title shaped like a conventional commit header.
TITLE_STEP = "Check PR Title Is Not A Conventional Commit"


@pytest.fixture
def title_gate(tmp_path, repo, runner):
    """Run the title step with a stand-in `gh` that returns a chosen title.

    HEAD_REF is the PR's head branch, which the workflow passes in as env the
    same way the branch-name step receives it.
    """
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "gh"
    fake.write_text('#!/bin/sh\nprintf \'%s\\n\' "$FAKE_TITLE"\n', encoding="utf-8")
    fake.chmod(0o755)

    def run(title, head_ref="fix/some-change"):
        return runner(TITLE_STEP, _main(repo), _main(repo), {
            "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
            "FAKE_TITLE": title, "PR": "1", "REPO": "o/r",
            "HEAD_REF": head_ref})

    return run


@pytest.mark.parametrize("title", [
    "feat(serialize): record capture cost (#1243)",
    "fix: honour DAIMON_LOG_DIR",
    "ci(pr-validation)!: reject parseable titles",
    "Fix: mixed case type",
    "FEAT(Scope): shouting",
    "chore(deps-dev): bump a thing",
    "wibble: any word before a colon parses as a header",
])
def test_a_title_shaped_like_a_conventional_commit_fails(title_gate, title):
    res = title_gate(title)
    assert res.returncode == 1, res.stdout + res.stderr
    assert "::error::" in res.stdout
    assert "type:*" in res.stdout and "label" in res.stdout


@pytest.mark.parametrize("title", [
    "Request overdue state for open requests (#1281)",
    "Require PR titles that release-please cannot parse (#1285)",
    "Fix the overdue state: requests no longer vanish",
    "feat is not a prefix here (#2)",
    "(scope): not a type word",
    "",
])
def test_a_plain_title_passes(title_gate, title):
    res = title_gate(title)
    assert res.returncode == 0, res.stdout + res.stderr


# #1288: Dependabot owns its PR title (its commit message, prefix `ci` from
# .github/dependabot.yml, rewritten on every rebase), exactly as it owns its
# branch name. A gate may only judge text a person can change, so the title
# step skips dependabot/* branches. A human branch with the same title still
# fails: the exemption is the branch owner, not the title shape.
DEPENDABOT_BRANCH = "dependabot/github_actions/github-actions-0a1b2c3d4e"


@pytest.mark.parametrize("title", [
    "ci: bump astral-sh/setup-uv from 6 to 7",
    "ci(deps): bump the github-actions group with 2 updates",
    "Bump a thing (#1)",
])
def test_a_dependabot_branch_passes_whatever_the_title(title_gate, title):
    res = title_gate(title, head_ref=DEPENDABOT_BRANCH)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "::error::" not in res.stdout


@pytest.mark.parametrize("head_ref", [
    "fix/x",
    "ci/bump-a-thing",
    "not-dependabot/x",
    "dependabot",
    "feat/dependabot/x",
])
def test_a_human_branch_with_a_ci_title_still_fails(title_gate, head_ref):
    res = title_gate("ci: bump a thing", head_ref=head_ref)
    assert res.returncode == 1, res.stdout + res.stderr
    assert "::error::" in res.stdout


# The commit-message issue-reference gate: a branch commit must not name an
# issue, because the reference reaches main as part of the commit and can
# close the issue (via GitHub on the push, or via the release PR body).
ISSUE_REF_STEP = "Check Branch Commits Name No Issue"


@pytest.fixture
def issue_ref_gate(repo, runner):
    """Collect the branch commits, then run the gate from the repo checkout.

    The step calls scripts/ at the workspace root, as it does in Actions, so
    the test runs it with the real checkout as the working directory.
    """

    def run(head_ref="fix/some-change"):
        res = runner("Collect branch commits", _main(repo), repo.head())
        assert res.returncode == 0, res.stdout + res.stderr
        script = runner.temp / "issue_ref_step.sh"
        script.write_text(_run_block(ISSUE_REF_STEP), encoding="utf-8")
        return subprocess.run(
            ["bash", "-eo", "pipefail", str(script)], cwd=REPO,
            env={**repo.env, "RUNNER_TEMP": str(runner.temp),
                 "HEAD_REF": head_ref},
            capture_output=True, text=True)

    return run


def test_a_commit_naming_an_issue_fails_the_branch(repo, issue_ref_gate):
    repo.branch("i")
    repo.commit("feat(x): fine")
    sha = repo.commit("fix(x): half done", "Refs #1587")
    res = issue_ref_gate()
    assert res.returncode == 1, res.stdout + res.stderr
    assert f"::error::commit {sha[:7]} (fix(x): half done)" in res.stdout
    assert "PR body" in res.stdout


def test_a_subject_naming_an_issue_fails_the_branch(repo, issue_ref_gate):
    repo.branch("j")
    repo.commit("fix(x): half done (#1587)")
    res = issue_ref_gate()
    assert res.returncode == 1, res.stdout + res.stderr


def test_a_branch_without_references_passes(repo, issue_ref_gate):
    repo.branch("k")
    repo.commit("feat(x): fine", "Body with a color #fff and a path a/b#L12.")
    res = issue_ref_gate()
    assert res.returncode == 0, res.stdout + res.stderr


def test_a_dependabot_branch_is_exempt_a_human_branch_is_not(repo, issue_ref_gate):
    # Dependabot copies upstream release notes, full of (#N), into its commit
    # body and owns that text; it cannot be edited, so a gate can only fail it.
    repo.branch("l")
    repo.commit("ci: bump a thing", "Release notes mention (#123).")
    ok = issue_ref_gate(head_ref=DEPENDABOT_BRANCH)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    res = issue_ref_gate(head_ref="ci/bump-a-thing")
    assert res.returncode == 1, res.stdout + res.stderr
