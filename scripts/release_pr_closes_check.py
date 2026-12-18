#!/usr/bin/env python3
"""Fail when a release PR body would close an issue that is still open.

Invariant: merging a release PR closes no open issue. An issue is closed by
the PR that finishes it, so by release time every issue the body names with a
closing keyword is already closed.

release-please renders every issue reference in a commit, including a
``Refs #N`` footer, as ``closes [#N](...)`` in the release PR body, and GitHub
treats that as a closing keyword when the PR merges (#1590, release PR #1589
for the still-open #1587). We do not control that rendering, so this is the
gate. It blocks the merge and leaves the edit to the maintainer, because
release-please rewrites the body on every push to main.

    python3 scripts/release_pr_closes_check.py --repo OWNER/REPO --pr 1589

Exit 0 when nothing open would be closed, 1 when something would be, 2 when
the body or an issue state cannot be read. An unreadable state fails the check:
a gate that passes on error is not a gate.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable

_KEYWORD = r"(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?)"
# A keyword at a word start (not inside a word, path or URL), an optional
# colon, then the reference GitHub accepts: #N, owner/repo#N, an issue URL, or
# the markdown link release-please writes, [#N](url).
_CLOSING_RE = re.compile(
    r"(?<![\w/#.-])" + _KEYWORD + r":?\s+"
    r"(?:"
    r"\[(?:(?P<lrepo>[\w.-]+/[\w.-]+))?#(?P<lnum>\d+)\]\((?P<lurl>[^)\s]*)\)"
    r"|(?P<repo>[\w.-]+/[\w.-]+)?#(?P<num>\d+)"
    r"|https://github\.com/(?P<urepo>[\w.-]+/[\w.-]+)/issues/(?P<unum>\d+)"
    r")",
    re.IGNORECASE,
)
_ISSUE_URL_RE = re.compile(r"^https://github\.com/([\w.-]+/[\w.-]+)/(?:issues|pull)/(\d+)")
_FENCE_RE = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
_SPAN_RE = re.compile(r"`[^`\n]*`")

StateLookup = Callable[[str, int], str]


def closing_issues(body: str, repo: str) -> list[int]:
    """Issue numbers in ``repo`` that GitHub would close when ``body`` merges.

    Code blocks and code spans are ignored (GitHub ignores them too). A
    reference to another repository is not ours to judge and is skipped.
    """
    text = _SPAN_RE.sub(" ", _FENCE_RE.sub(" ", body))
    found: list[int] = []
    for m in _CLOSING_RE.finditer(text):
        if m.group("lnum"):
            number = int(m.group("lnum"))
            target = m.group("lrepo") or repo
            url = _ISSUE_URL_RE.match(m.group("lurl"))
            if url:
                target, number = url.group(1), int(url.group(2))
        elif m.group("num"):
            number, target = int(m.group("num")), m.group("repo") or repo
        else:
            number, target = int(m.group("unum")), m.group("urepo")
        if target.lower() == repo.lower() and number not in found:
            found.append(number)
    return found


def open_closing_issues(body: str, repo: str, lookup: StateLookup) -> list[int]:
    """The subset of ``closing_issues`` whose state ``lookup`` reports open.

    ``lookup(repo, number)`` returns the GitHub state, "open" or "closed".
    Any other answer, or an exception, propagates: unknown is not closed.
    """
    open_ones = []
    for number in closing_issues(body, repo):
        state = lookup(repo, number)
        if state not in ("open", "closed"):
            raise ValueError(f"#{number}: unexpected state {state!r}")
        if state == "open":
            open_ones.append(number)
    return open_ones


def _gh(*args: str) -> str:
    return subprocess.run(
        ["gh", *args], capture_output=True, text=True, check=True
    ).stdout


def gh_state(repo: str, number: int) -> str:
    return json.loads(_gh("api", f"repos/{repo}/issues/{number}"))["state"]


def gh_pr_body(repo: str, pr: int) -> str:
    return json.loads(_gh("api", f"repos/{repo}/pulls/{pr}"))["body"] or ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--repo", required=True, help="OWNER/REPO of the release PR")
    parser.add_argument("--pr", required=True, type=int, help="release PR number")
    args = parser.parse_args(argv)
    try:
        body = gh_pr_body(args.repo, args.pr)
        blocked = open_closing_issues(body, args.repo, gh_state)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        detail = getattr(exc, "stderr", "") or ""
        sys.stderr.write(f"release_pr_closes_check: {exc} {detail}\n")
        return 2
    if blocked:
        print(f"BLOCKED: merging PR #{args.pr} would close {len(blocked)} open issue(s):")
        for number in blocked:
            print(f"  #{number}")
        print("release-please renders every issue reference in a commit, even a")
        print("'Refs #N' footer, as 'closes [#N](...)' (#1590). For each issue above,")
        print("change 'closes' to 'refs' in the release PR body before merging.")
        print("release-please rewrites the body on every push to main, so redo the")
        print("edit if the body is regenerated; the check re-runs on each edit.")
        return 1
    print(f"ok: PR #{args.pr} closes no open issue")
    return 0


if __name__ == "__main__":
    sys.exit(main())
