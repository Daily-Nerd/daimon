"""Team memory's read half was removed.

Nothing in daimon reads a team directory any more, even with DAIMON_TEAM=1 and
a populated directory: recall, the briefing, the privacy audit, the ledger
census and the forgotten set all see only the local store. `brief --team` is
still accepted (installed host rule files say it) and does nothing.
"""
import importlib.util
import json
import pytest

from daimon_briefing import cli, config, normalize, policy, privacy, recall, store
from daimon_briefing.surfaces import Writer

PROJECT = "/p/team-read-removed"
CANARY = "zqxteamreadcanary7741 the rollout plan lives in the old mirror"
LOCAL_TEXT = "Kestrel gateway retries are capped at three"


def _team_checkpoint(author, sid, text, slug):
    return {"session_id": sid, "author": author, "project_slug": slug,
            "created": "2026-08-01T00:00:00Z",
            "working_context": {
                "active_topic": {"text": text, "trust": "inferred"},
                "recent_decisions": [{"text": text, "trust": "inferred",
                                      "id": f"i-{sid}"}]}}


@pytest.fixture
def mirror(monkeypatch, tmp_path):
    """DAIMON_TEAM=1 and a team directory populated in every layout era."""
    root = tmp_path / "old-team"
    slug = store.project_slug(PROJECT)
    flat = root / "local" / "authors" / "grace"
    nested = root / "github-com-org-mem" / "projects" / "a" / "b" / "authors" / "grace"
    for d, sid in ((flat, "G-flat"), (nested, "G-nested")):
        d.mkdir(parents=True)
        (d / f"{sid}.json").write_text(
            json.dumps(_team_checkpoint("grace", sid, CANARY, slug)),
            encoding="utf-8")
    (root / "github-com-org-mem" / ".git").mkdir(parents=True)
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_TEAM_DIR", str(root))
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    return root


def test_recall_never_indexes_the_team_dir(tmp_checkpoint_dir, mirror):
    recall.rebuild()
    assert recall.search("zqxteamreadcanary7741", all_projects=True) == []


def test_a_published_tombstone_in_the_team_dir_withholds_nothing_local(
        tmp_checkpoint_dir, mirror):
    store.write_checkpoint(
        "S-own", {"session_id": "S-own", "created": "2026-08-02T00:00:00Z",
                  "working_context": {"recent_decisions": [
                      {"text": LOCAL_TEXT, "trust": "inferred",
                       "id": "i-own"}]}},
        project_dir=PROJECT, writer=Writer.HUMAN)
    adir = mirror / "github-com-org-mem" / "authors" / "grace"
    adir.mkdir(parents=True)
    ledger = adir / "tombstones.jsonl"
    ledger.write_text(json.dumps(
        {"ts": "2026-08-01T00:00:00Z", "author": "grace",
         "key": normalize.content_key(LOCAL_TEXT)}) + "\n", encoding="utf-8")
    recall.rebuild()
    assert recall.search("Kestrel", all_projects=True)


def test_the_privacy_audit_scans_no_team_copy(tmp_checkpoint_dir, mirror):
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli",
                       writer=Writer.HUMAN)
    result = privacy.audit_project(project_dir=PROJECT)
    assert not any(f["surface"] == "team-copy" for f in result["findings"])


def test_brief_team_is_accepted_and_changes_nothing(
        tmp_checkpoint_dir, mirror, capsys, sample_checkpoint, attended):
    store.write_checkpoint("S-own", sample_checkpoint, project_dir=PROJECT,
                           writer=Writer.HUMAN)
    assert cli.main(["brief", "--project", PROJECT]) == 0
    plain = capsys.readouterr().out
    assert cli.main(["brief", "--team", "--project", PROJECT]) == 0
    flagged = capsys.readouterr().out
    assert flagged == plain
    assert "Teammates" not in flagged and "zqxteamreadcanary7741" not in flagged


def test_trust_list_team_is_refused(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["trust", "list", "--team"])
    assert exc.value.code == 2


@pytest.mark.parametrize("name", [
    "team_enabled", "team_dir", "team_read_dir", "team_project",
    "team_retention_days"])
def test_config_exposes_no_team_key(name):
    assert not hasattr(config, name)


def test_the_inbound_gate_and_the_scope_module_are_gone():
    assert importlib.util.find_spec("daimon_briefing.teamproject") is None
    assert not hasattr(policy, "admit_foreign")
    assert not hasattr(policy, "fold_published_quarantines")
    for name in ("read_team", "foreign_team", "foreign_tombstones",
                 "_team_ledger_paths"):
        assert not hasattr(store, name)
