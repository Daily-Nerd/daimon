#!/usr/bin/env python3
"""Fail while an open issue has gone too long without a change.

Invariant: every open issue changed state (a comment, a label, a linked PR,
which all move ``updatedAt``) within the last 60 days, or it is closed.
Parking an issue means closing it as "not planned" with a comment (#1447).

    gh issue list --state open --limit 500 --json number,title,updatedAt \\
        | python3 scripts/stale_issues.py --stdin
    python3 scripts/stale_issues.py --days 90      # runs gh itself

Prints ``#N  last change YYYY-MM-DD  title`` for each stale issue, oldest
first. Exit 0 when none is stale, 1 when any is, 2 on unusable input, a gh error, or
a list as long as the gh limit (it may be truncated, so it proves nothing). Read only: it never closes, labels or comments.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TextIO

DEFAULT_DAYS = 60
# gh stops at --limit without saying so, so a list this long may be cut short.
LIMIT = 500


@dataclass(frozen=True)
class Issue:
    number: int
    title: str
    updated_at: datetime


def _parse(record: dict) -> Issue:
    stamp = record["updatedAt"].replace("Z", "+00:00")
    return Issue(
        int(record["number"]), str(record["title"]), datetime.fromisoformat(stamp)
    )


def stale_issues(
    records: list[dict], now: datetime, days: int = DEFAULT_DAYS
) -> list[Issue]:
    """Issues last updated strictly more than ``days`` before ``now``, oldest first."""
    cutoff = now - timedelta(days=days)
    found = [i for i in map(_parse, records) if i.updated_at < cutoff]
    return sorted(found, key=lambda i: (i.updated_at, i.number))


def format_issue(issue: Issue) -> str:
    return f"#{issue.number}  last change {issue.updated_at:%Y-%m-%d}  {issue.title}"


def _gh_records() -> str:
    return subprocess.run(
        [
            "gh",
            "issue",
            "list",
            "--state",
            "open",
            "--limit",
            str(LIMIT),
            "--json",
            "number,title,updatedAt",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def main(
    argv: list[str] | None = None,
    *,
    now: datetime | None = None,
    stdin: TextIO | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS)
    parser.add_argument(
        "--stdin", action="store_true", help="read the gh JSON from stdin, not gh"
    )
    args = parser.parse_args(argv)
    now = now or datetime.now(timezone.utc)
    stream = stdin if stdin is not None else (sys.stdin if args.stdin else None)
    try:
        raw = stream.read() if stream is not None else _gh_records()
        records = json.loads(raw)
        if not isinstance(records, list):
            raise ValueError("expected a JSON list of issues")
        if len(records) >= LIMIT:
            raise ValueError(
                f"got {len(records)} issues, the gh limit: the list may be truncated"
            )
        stale = stale_issues(records, now, args.days)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.CalledProcessError,
    ) as exc:
        detail = getattr(exc, "stderr", "") or ""
        sys.stderr.write(f"stale_issues: {exc!r} {detail}\n")
        return 2
    if stale:
        print(f"{len(stale)} open issue(s) unchanged for more than {args.days} days:")
        for issue in stale:
            print(format_issue(issue))
        print(
            "Close each as not planned with a comment saying why, or change its state."
        )
        return 1
    print(f"ok: every open issue changed within {args.days} days")
    return 0


if __name__ == "__main__":
    sys.exit(main())
