#!/usr/bin/env python3
"""Fail when a branch commit message names an issue.

Invariant: no commit on a PR branch names an issue. The issue reference lives
in the PR body, where the issue-first gates read it.

PRs merge with a merge commit, so each branch commit reaches main as itself.
GitHub closes an issue named with a closing keyword in a commit that lands on
the default branch, and release-please renders a footer reference as
``closes [#N](...)`` in the release PR body whatever word the commit used
(release PR for the still-open issue behind scripts/release_pr_closes_check.py).
Merging then closes an issue that may have work left. The release-side check
catches that after the reference is on main; this gate stops it at the PR.

    python3 scripts/commit_issue_refs_check.py "$RUNNER_TEMP/commits"

The argument is the directory the "Collect branch commits" step fills, one
file per commit named NNNN-<short sha>.txt. Exit 0 when no commit names an
issue, 1 when one does, 2 when there is nothing to read: an empty check is not
a pass.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# What counts as naming an issue, widest first reading of the two systems that
# act on it:
#   - `#N`: the issue prefix release-please and GitHub both use. It must start
#     a token, so `docs/page#12` (URL fragment), `&#123;` (HTML entity) and a
#     hex color such as `#a1b2c3` (not all digits) are not references.
#   - `owner/repo#N`: a cross-repository reference GitHub also acts on. The
#     owner is a GitHub login (no dots), so `https://example.com/page#12` is a
#     URL fragment, not a reference. A bare `docs/page#12` is read the way
#     GitHub reads it, as a reference, and the author rewords it.
#   - a github.com `/issues/N` URL: GitHub closes on a keyword followed by one.
# A pull request URL is not matched: it names a PR, not an issue to close.
_REFERENCE_RE = re.compile(
    r"https://github\.com/[\w.-]+/[\w.-]+/issues/\d+(?![\w])"
    r"|(?<![\w./&#-])[A-Za-z0-9-]+/[\w.-]+#\d+(?![\w])"
    r"|(?<![\w&#/])#\d+(?![\w])"
)


def references_in(message: str) -> list[str]:
    """The distinct issue references in ``message``, in order of appearance."""
    found: list[str] = []
    for m in _REFERENCE_RE.finditer(message):
        if m.group(0) not in found:
            found.append(m.group(0))
    return found


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        sys.stderr.write("usage: commit_issue_refs_check.py COMMITS_DIR\n")
        return 2
    files = sorted(Path(args[0]).glob("*.txt"))
    if not files:
        print(f"::error::no commit files in {args[0]}. The gate has nothing to read, "
              "and an empty check is not a pass.")
        return 2
    failed = False
    for f in files:
        message = f.read_text(encoding="utf-8")
        refs = references_in(message)
        if not refs:
            continue
        sha = f.stem.split("-", 1)[-1]
        subject = message.split("\n", 1)[0]
        print(f"::error::commit {sha} ({subject}) names {', '.join(refs)}. "
              "Each branch commit reaches main as itself, and GitHub or "
              "release-please would turn that reference into a closing keyword "
              "when the change is released, closing an issue that may have "
              "work left. Move the reference to the PR body (Closes or Refs "
              "followed by the number) and reword this commit so its subject "
              "and body name no issue.")
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
