"""scripts/release_pr_closes_check.py: a release PR body must not close an
open issue (#1590). release-please renders a `Refs #N` footer as
`closes [#N](...)`, which GitHub treats as a closing keyword on merge.
The state lookup is injected; nothing here touches the network.
"""

import sys
from pathlib import Path

import pytest

_SCRIPTS_DIR = Path(__file__).parents[2] / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import release_pr_closes_check as rpc  # noqa: E402

REPO = "Daily-Nerd/daimon"
LINK = "closes [#1587](https://github.com/Daily-Nerd/daimon/issues/1587)"


@pytest.mark.parametrize(
    "body, expected",
    [
        (f"* **serialize:** a thing ([abc](u)), {LINK}", [1587]),
        ("Closes #12", [12]),
        ("fixes: #7 and Resolved #8", [7, 8]),
        ("CLOSED #3", [3]),
        ("closes #4, closes #4", [4]),
        ("Refs #9", []),
        ("see #9 and refs [#10](https://github.com/Daily-Nerd/daimon/issues/10)", []),
        ("`closes #5` in a code span", []),
        ("```\ncloses #6\n```", []),
        ("https://example.com/disclose #11", []),
        ("unclosed #13 and prefixes #14", []),
        ("closes Other/repo#15", []),
        ("closes [#16](https://github.com/Other/repo/issues/16)", []),
        ("closes Daily-Nerd/daimon#17", [17]),
        ("closes https://github.com/Daily-Nerd/daimon/issues/18", [18]),
    ],
)
def test_closing_issues_parse(body, expected):
    assert rpc.closing_issues(body, REPO) == expected


def test_open_issue_is_reported_closed_issue_is_not():
    body = f"{LINK}\nCloses #12\nRefs #9"
    states = {1587: "open", 12: "closed"}
    seen = []

    def lookup(repo, number):
        seen.append((repo, number))
        return states[number]

    assert rpc.open_closing_issues(body, REPO, lookup) == [1587]
    assert seen == [(REPO, 1587), (REPO, 12)]


def test_refs_only_never_looks_anything_up():
    def lookup(repo, number):
        raise AssertionError("no lookup expected")

    assert rpc.open_closing_issues("Refs #9", REPO, lookup) == []


def test_lookup_failure_propagates():
    def lookup(repo, number):
        raise OSError("network down")

    with pytest.raises(OSError):
        rpc.open_closing_issues("Closes #1", REPO, lookup)


def test_unexpected_state_fails_closed():
    with pytest.raises(ValueError):
        rpc.open_closing_issues("Closes #1", REPO, lambda r, n: "weird")


def _patch(monkeypatch, body, lookup):
    monkeypatch.setattr(rpc, "gh_pr_body", lambda repo, pr: body)
    monkeypatch.setattr(rpc, "gh_state", lookup)


def test_main_blocks_and_names_the_issue(monkeypatch, capsys):
    _patch(monkeypatch, LINK, lambda r, n: "open")
    assert rpc.main(["--repo", REPO, "--pr", "1589"]) == 1
    out = capsys.readouterr().out
    assert "#1587" in out and "refs" in out


def test_main_passes_when_all_closed(monkeypatch, capsys):
    _patch(monkeypatch, LINK, lambda r, n: "closed")
    assert rpc.main(["--repo", REPO, "--pr", "1589"]) == 0


def test_main_exits_2_when_state_unreadable(monkeypatch, capsys):
    def boom(repo, number):
        raise OSError("no gh")

    _patch(monkeypatch, LINK, boom)
    assert rpc.main(["--repo", REPO, "--pr", "1589"]) == 2
    assert "no gh" in capsys.readouterr().err
