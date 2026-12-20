"""scripts/commit_issue_refs_check.py: a branch commit must not name an issue.

PRs merge with a merge commit, so each branch commit reaches main as itself.
GitHub closes an issue named with a closing keyword in a commit that lands on
the default branch, and release-please renders a footer reference as
`closes [#N](...)` in the release PR body. Either way merging closes an issue
that may have work left. The reference belongs in the PR body.
"""

import sys
from pathlib import Path

import pytest

_SCRIPTS_DIR = Path(__file__).parents[2] / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import commit_issue_refs_check as circ  # noqa: E402


@pytest.mark.parametrize(
    "message, expected",
    [
        ("fix(x): thing\n\nRefs #12", ["#12"]),
        ("fix(x): thing\n\nCloses #12", ["#12"]),
        ("fix(x): thing\n\nFixes: #12", ["#12"]),
        ("fix(x): thing (#12)", ["#12"]),
        ("fix(x): thing\n\nsee #12, and #13.", ["#12", "#13"]),
        ("fix(x): thing\n\nRefs #12\nRefs #12", ["#12"]),
        ("fix(x): thing\n\nCloses Other/repo#12", ["Other/repo#12"]),
        (
            "fix(x): thing\n\nCloses https://github.com/Daily-Nerd/daimon/issues/12",
            ["https://github.com/Daily-Nerd/daimon/issues/12"],
        ),
        # Not a reference: nothing here names an issue.
        ("fix(x): thing", []),
        ("fix(x): thing\n\nRefs v8:8940", []),
        ("fix(x): thing\n\ncolor #fff and #a1b2c3", []),
        ("fix(x): thing\n\nsee https://example.com/page#12 and file.py#L12", []),
        ("fix(x): thing\n\nentity &#123; here", []),
        ("fix(x): thing\n\nissue number 12 without a hash", []),
        ("fix(x): thing\n\nheading ## 12", []),
        ("fix(x): thing\n\nhttps://github.com/o/r/pull/12", []),
        ("fix(x): thing\n\nhttps://example.com/issues/12", []),
    ],
)
def test_references_in(message, expected):
    assert circ.references_in(message) == expected


def _commits(tmp_path, *messages):
    d = tmp_path / "commits"
    d.mkdir()
    for n, message in enumerate(messages, 1):
        (d / f"{n:04d}-abc{n:04d}.txt").write_text(message, encoding="utf-8")
    return d


def test_a_clean_branch_passes(tmp_path, capsys):
    d = _commits(tmp_path, "feat(x): one", "fix(x): two\n\nbody")
    assert circ.main([str(d)]) == 0
    assert "::error::" not in capsys.readouterr().out


def test_an_offending_commit_fails_naming_sha_subject_and_the_fix(tmp_path, capsys):
    d = _commits(tmp_path, "feat(x): one", "fix(x): two (#9)\n\nRefs #10")
    assert circ.main([str(d)]) == 1
    out = capsys.readouterr().out
    assert "::error::commit abc0002 (fix(x): two (#9))" in out
    assert "#9" in out and "#10" in out
    assert "PR body" in out
    assert "—" not in out


def test_every_offender_is_reported_not_only_the_first(tmp_path, capsys):
    d = _commits(tmp_path, "fix(x): one (#1)", "fix(x): two\n\nCloses #2")
    assert circ.main([str(d)]) == 1
    out = capsys.readouterr().out
    assert out.count("::error::") == 2


def test_no_commit_files_is_an_error_not_a_pass(tmp_path, capsys):
    d = tmp_path / "commits"
    d.mkdir()
    assert circ.main([str(d)]) == 2
    assert circ.main([str(tmp_path / "missing")]) == 2


def test_wrong_argument_count_is_a_usage_error(capsys):
    assert circ.main([]) == 2
    assert "usage" in capsys.readouterr().err
