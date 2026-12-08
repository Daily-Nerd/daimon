"""Reads of the team dir are gated by DAIMON_TEAM, exactly like the writes.

`config.team_read_dir()` is the one door a reader goes through: the team dir
when DAIMON_TEAM=1, None otherwise. With team off, a populated team dir
(a stray mirror, a leftover clone) must surface nothing: no briefing line, no
recall hit, no foreign tombstone, no census row. Forgetting is the one
exception (it must still reach a mirror the user switched off), so the
deletion walkers keep reading the raw `config.team_dir()`.

The census at the bottom fails when a module reaches for the team dir
without going through the door and without a listed reason.
"""

import ast
import json


from daimon_briefing import config, ledger_census, recall, store

from .test_read_layers import PLUGIN, modules


def _cp(sid, text):
    return {
        "session_id": sid,
        "created": "2099-01-01T00:00:00Z",
        "epistemic_snapshot": {
            "strong_beliefs": [{"text": text, "trust": "inferred"}],
            "uncertainties": [],
            "contradictions_flagged": [],
        },
    }


def _teammate(project_dir="/repo/x", text="Zoneless flamingo pipelines are stable"):
    """A teammate's mirrored checkpoint plus a published tombstone, in the
    machine-local mirror (the layout `_dual_write_team` produces)."""
    adir = config.team_dir() / "local" / "authors" / "grace"
    adir.mkdir(parents=True, exist_ok=True)
    blob = _cp("S-g", text)
    blob["author"] = "grace"
    blob["project_slug"] = store.project_slug(project_dir)
    (adir / "S-g.json").write_text(json.dumps(blob), encoding="utf-8")
    (adir / "tombstones.jsonl").write_text(
        json.dumps({"key": "k" * 64, "ts": "2099-01-01T00:00:00Z"}) + "\n",
        encoding="utf-8")


def test_door_is_none_when_team_off(tmp_checkpoint_dir):
    assert config.team_read_dir() is None


def test_door_is_the_team_dir_when_team_on(tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_TEAM", "1")
    assert config.team_read_dir() == config.team_dir()


def test_read_team_shows_nothing_when_team_off(tmp_checkpoint_dir):
    _teammate()
    assert store.read_team(project_dir="/repo/x") == []


def test_read_team_unchanged_when_team_on(tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_TEAM", "1")
    _teammate()
    assert [a for a, _ in store.read_team(project_dir="/repo/x")] == ["grace"]


def test_recall_indexes_no_teammate_when_team_off(tmp_checkpoint_dir):
    _teammate()
    recall.rebuild()
    assert recall.search("flamingo", all_projects=True) == []


def test_recall_indexes_teammate_when_team_on(tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_TEAM", "1")
    _teammate()
    recall.rebuild()
    assert [h["author"] for h in recall.search("flamingo", all_projects=True)] \
        == ["grace"]


def test_recall_drops_a_built_team_row_when_team_is_switched_off(
        tmp_checkpoint_dir, monkeypatch):
    # The index is a derived copy: switching team off must not keep serving
    # rows that were read while it was on.
    monkeypatch.setenv("DAIMON_TEAM", "1")
    _teammate()
    recall.rebuild()
    assert recall.search("flamingo", all_projects=True)
    monkeypatch.delenv("DAIMON_TEAM")
    assert recall.search("flamingo", all_projects=True) == []


def _foreign_tombstone():
    """A teammate's published tombstone inside a synced clone."""
    adir = config.team_dir() / "team-a" / "authors" / "grace"
    adir.mkdir(parents=True)
    (config.team_dir() / "team-a" / ".git").mkdir()
    (adir / "tombstones.jsonl").write_text(
        json.dumps({"key": "k" * 64, "ts": "2099-01-01T00:00:00Z"}) + "\n",
        encoding="utf-8")


def test_foreign_tombstones_unread_when_team_off(tmp_checkpoint_dir):
    _foreign_tombstone()
    assert store.foreign_tombstones().keys == set()


def test_foreign_tombstones_read_when_team_on(tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_TEAM", "1")
    _foreign_tombstone()
    assert store.foreign_tombstones().keys == {"k" * 64}


def test_census_lists_no_team_ledger_when_team_off(tmp_checkpoint_dir):
    _teammate()
    assert not [k for k in ledger_census.census_machine()
                if k.startswith("team/")]


def test_census_lists_team_ledger_when_team_on(tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_TEAM", "1")
    _teammate()
    assert [k for k in ledger_census.census_machine()
            if k.startswith("team/")]


# ---- census: who may name the team dir ----

# (module, function) -> why it may name the raw team dir. Everything else
# reads through `config.team_read_dir()`.
ALLOWED: dict[tuple[str, str], str] = {
    ("daimon_briefing/config.py", "team_dir"): "the path itself",
    ("daimon_briefing/config.py", "team_read_dir"): "the gated door",
    ("daimon_briefing/config.py", "recall_store"):
        "names the index identity, reads no file",
    ("daimon_briefing/testing.py", "sandbox"): "redirects the dir into the sandbox",
    ("daimon_briefing/testing.py", "_refuse_root"):
        "refuses a sandbox that shares the real team dir",
    ("daimon_briefing/privacy.py", "_scan_team_dir"):
        "deletion audit: must find a forgotten value in a switched-off mirror",
    ("daimon_briefing/store.py", "_own_team_files"):
        "forget scrubs this author's own mirror files, team on or off",
    ("daimon_briefing/store.py", "_own_author_dirs_everywhere"):
        "release retracts an earlier published tombstone",
    ("daimon_briefing/store.py", "_own_team_dirs"): "publish target (write)",
    ("daimon_briefing/store.py", "_dual_write_team"): "mirror write",
    ("daimon_briefing/store.py", "_team_write_slugs"): "mirror write routing",
    ("daimon_briefing/store.py", "publish_quarantine"): "publish (write)",
    ("daimon_briefing/store.py", "_remote_of"):
        "names a path's remote from its text, reads no file",
    ("daimon_briefing/teamproject.py", "_config_entries"):
        "routing for writes and deletion; never shown to a reader",
    ("daimon_briefing/teamproject.py", "read_candidates"):
        "cache key only",
    ("daimon_briefing/teamsync.py", "init"): "sync (write half)",
    ("daimon_briefing/teamsync.py", "list_remotes"): "sync (write half)",
}


def _team_dir_sites():
    sites = set()
    for rel in modules():
        tree = ast.parse((PLUGIN / rel).read_text(encoding="utf-8"), filename=rel)

        def walk(node, func):
            for child in ast.iter_child_nodes(node):
                name = (child.name if isinstance(
                    child, (ast.FunctionDef, ast.AsyncFunctionDef)) else func)
                if (isinstance(child, ast.Attribute) and child.attr == "team_dir") \
                        or (isinstance(child, ast.Name) and child.id == "team_dir") \
                        or (isinstance(child, ast.Constant)
                            and child.value == "DAIMON_TEAM_DIR"):
                    sites.add((rel, func))
                walk(child, name)

        walk(tree, "<module>")
    return sites


def test_only_listed_sites_name_the_raw_team_dir():
    found = _team_dir_sites()
    listed = set(ALLOWED)
    assert found - listed == set(), "unlisted raw team dir use (go through config.team_read_dir)"
    assert listed - found == set(), "listed site no longer exists"
