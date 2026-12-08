"""`daimon audit privacy` — read-only tombstone residue audit.

The audit proves forget's contract instead of trusting it: for every
tombstoned content key, no plaintext copy may survive on any surface —
including the `quote`/`scene` fields forget itself does not yet reach,
and files forget's walk does not recognise.
"""
import json
import sqlite3

import pytest

from daimon_briefing import cli, config, normalize, privacy, render, store
from daimon_briefing.surfaces import Writer


PROJECT = "/p/audit-privacy"
CANARY = "zqxprivcanary4431 rotate the signing key before the next deploy"
KEEPER = "an unrelated decision that must not be reported"


def _write(session_id, *texts, project_dir=PROJECT):
    store.write_checkpoint(session_id, {
        "session_id": session_id,
        "created": f"2026-08-0{session_id[-1]}T00:00:00Z",
        "working_context": {
            "recent_decisions": [{"text": t, "trust": "inferred"} for t in texts]},
    }, project_dir=project_dir, writer=Writer.HUMAN)


@pytest.fixture(autouse=True)
def _human(monkeypatch):
    """Finishing the deletion of an id whose tombstone already stands is a
    person's call, by exact id (#1132 PR 11b)."""
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)


def _forget(value):
    target = next((item["id"] for _p, _s, _k, item in
                   store.items_for_project(PROJECT) if item["text"] == value),
                  value)
    assert cli.main(["forget", target, "--project", PROJECT]) == 0


def test_hashes_covers_text_quote_and_scene():
    item = {"text": "a", "quote": "b", "scene": "c", "id": "i-1"}
    assert privacy._hashes(item) == {
        normalize.content_key("a"),
        normalize.content_key("b"),
        normalize.content_key("c"),
    }


def test_residue_in_prev_n_detected(tmp_checkpoint_dir):
    _write("S1", CANARY, KEEPER)
    _write("S2", KEEPER)          # rotation: S1 state now sits in prev-1
    # Tombstone WITHOUT scrubbing: append the ledger event directly, so the
    # plaintext demonstrably remains and the audit must find it.
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    result = privacy.audit_project(project_dir=PROJECT)
    hits = [f for f in result["findings"] if f["content_hash"] == key]
    assert hits
    # Pin the SURFACE, not just the hash: the rotated pointer is the #583 hole
    # (forget reasoned about the live checkpoint only), so a finding that came
    # from anywhere else would silently pass this test.
    assert any(f["path"].endswith("prev-1.json") for f in hits), \
        f"expected a prev-1.json finding, got {[f['path'] for f in hits]}"


def test_residue_in_quote_field_detected(tmp_checkpoint_dir):
    store.write_checkpoint("S1", {
        "session_id": "S1", "created": "2026-08-01T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": KEEPER, "quote": CANARY, "trust": "verbatim"}]},
    }, project_dir=PROJECT, writer=Writer.HUMAN)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    result = privacy.audit_project(project_dir=PROJECT)
    assert any(f["content_hash"] == key for f in result["findings"])


def test_residue_in_active_topic_detected(tmp_checkpoint_dir):
    """#599 class finding: active_topic is a singleton outside _ITEM_LISTS —
    indexed for retrieval (schema.KIND_SOURCES) but invisible to an auditor
    iterating the list sections only. An audit blind to it certifies exit 0
    over live plaintext."""
    store.write_checkpoint("S1", {
        "session_id": "S1", "created": "2026-08-01T00:00:00Z",
        "working_context": {
            "active_topic": {"text": KEEPER, "quote": CANARY,
                             "trust": "verbatim"},
            "recent_decisions": [{"text": KEEPER, "trust": "inferred"}]},
    }, project_dir=PROJECT, writer=Writer.HUMAN)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    result = privacy.audit_project(project_dir=PROJECT)
    assert any(f["content_hash"] == key for f in result["findings"]), \
        "active_topic residue must be detected"


def test_residue_in_link_target_detected(tmp_checkpoint_dir):
    """#599 class finding: links[].target copies another item's whole text
    (the serializer's supersedes contract) and redact_checkpoint scrubs it —
    so it is a plaintext carrier the audit must hash too."""
    store.write_checkpoint("S1", {
        "session_id": "S1", "created": "2026-08-01T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": KEEPER, "trust": "inferred",
             "links": [{"type": "supersedes", "target": CANARY}]}]},
    }, project_dir=PROJECT, writer=Writer.HUMAN)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    result = privacy.audit_project(project_dir=PROJECT)
    assert any(f["content_hash"] == key for f in result["findings"]), \
        "links[].target residue must be detected"


def test_clean_tree_reports_nothing(tmp_checkpoint_dir):
    _write("S1", KEEPER)
    result = privacy.audit_project(project_dir=PROJECT)
    assert result["findings"] == []
    assert result["unscannable"] == []
    assert result["surfaces_scanned"] > 0


def test_a_reopened_legacy_tombstone_is_not_flagged(tmp_checkpoint_dir):
    """The one-row tombstone shape from before the key row existed: a reopen
    on its id is the latest event, so the key lifts and the value is allowed."""
    _write("S1", CANARY)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    store.append_event("i-x", "reopened", project_dir=PROJECT, source="cli", writer=Writer.HUMAN)
    result = privacy.audit_project(project_dir=PROJECT)
    assert not any(f["content_hash"] == key for f in result["findings"])


def test_a_reopened_new_format_tombstone_still_flags_the_value(
        tmp_checkpoint_dir):
    """A forget now writes the key on a ref of its own, so a reopen on the id
    does not lift it: the value on a surface is still residue."""
    from daimon_briefing import forget
    _write("S1", CANARY)
    key = normalize.content_key(CANARY)
    assert forget.write_tombstones(
        forget.Target(key, "i-x", ("i-x",), PROJECT, source="cli-tty")).reached
    store.append_event("i-x", "reopened", project_dir=PROJECT, source="cli", writer=Writer.HUMAN)
    result = privacy.audit_project(project_dir=PROJECT)
    assert any(f["content_hash"] == key for f in result["findings"])


def test_other_projects_residue_not_flagged(tmp_checkpoint_dir):
    other = "/p/other-project"
    _write("S1", CANARY, project_dir=other)
    _write("S2", KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)   # tombstoned HERE, lives THERE
    result = privacy.audit_project(project_dir=PROJECT)
    assert not any(f["content_hash"] == key for f in result["findings"])


def test_unknown_file_in_bucket_is_unscannable(tmp_checkpoint_dir):
    _write("S1", KEEPER)
    slug = store.project_slug(PROJECT)
    bak = tmp_checkpoint_dir / slug / "latest.json.bak-123"
    bak.write_text("{}", encoding="utf-8")
    result = privacy.audit_project(project_dir=PROJECT)
    assert str(bak) in result["unscannable"]


def test_zero_surfaces_is_not_clean(tmp_checkpoint_dir):
    # No checkpoint ever written for this project — scar 0023 class.
    result = privacy.audit_project(project_dir="/p/never-existed")
    assert result["zero_surfaces"] is True


def _make_recall_db(tmp_path, rows, fingerprint):
    """Build a minimal real recall.db shape at the isolated test location.

    Rows can be 2-tuple (text, slug) or 3-tuple (text, slug, author)."""
    db = config.recall_db()
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db)
    conn.executescript(
        "CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);"
        "CREATE TABLE items(id INTEGER PRIMARY KEY, text TEXT NOT NULL,"
        " quote TEXT, scene TEXT, trust TEXT, kind TEXT, author TEXT,"
        " project_slug TEXT, session_id TEXT, created REAL,"
        " superseded_by TEXT, invalidated_by TEXT, importance INTEGER,"
        " first_seen TEXT, item_id TEXT,"
        " pinned INTEGER NOT NULL DEFAULT 0,"
        " frontier INTEGER NOT NULL DEFAULT 0);")
    conn.execute("INSERT INTO meta VALUES ('fingerprint', ?)", (fingerprint,))
    for row in rows:
        if len(row) == 2:
            text, slug = row
            author = None
        else:
            text, slug, author = row
        conn.execute(
            "INSERT INTO items(text, project_slug, item_id, author) VALUES (?, ?, 'i-r', ?)",
            (text, slug, author))
    conn.commit()
    conn.close()
    return db


def test_recall_residue_with_current_fingerprint_is_a_finding(tmp_checkpoint_dir):
    from daimon_briefing import recall
    _write("S1", KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    slug = store.project_slug(PROJECT)
    _make_recall_db(tmp_checkpoint_dir, [(CANARY, slug)], recall._fingerprint())
    result = privacy.audit_project(project_dir=PROJECT)
    assert any(f["surface"] == "recall-index-residue"
               and f["content_hash"] == key for f in result["findings"])


def test_recall_residue_with_stale_fingerprint_is_informational(tmp_checkpoint_dir):
    _write("S1", KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    slug = store.project_slug(PROJECT)
    _make_recall_db(tmp_checkpoint_dir, [(CANARY, slug)], "stale-fp")
    result = privacy.audit_project(project_dir=PROJECT)
    assert not any(f["surface"] == "recall-index-residue"
                   for f in result["findings"])
    assert any(f["surface"] == "stale-index-pending-rebuild"
               and f["content_hash"] == key for f in result["informational"])


def test_null_slug_row_reported_as_unattributed(tmp_checkpoint_dir):
    from daimon_briefing import recall
    _write("S1", KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    _make_recall_db(tmp_checkpoint_dir, [(CANARY, None)], recall._fingerprint())
    result = privacy.audit_project(project_dir=PROJECT)
    assert any(f["surface"] == "unattributed"
               and f["content_hash"] == key for f in result["findings"])


def test_missing_recall_db_is_not_created_by_audit(tmp_checkpoint_dir):
    _write("S1", KEEPER)
    db = config.recall_db()
    assert not db.exists()
    privacy.audit_project(project_dir=PROJECT)
    assert not db.exists(), "audit must never create the recall db"


def test_foreign_author_row_with_matching_tombstone_is_residue(tmp_checkpoint_dir):
    from daimon_briefing import recall
    _write("S1", KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    # Foreign author (different from self_author project slug)
    _make_recall_db(tmp_checkpoint_dir, [(CANARY, "other-slug", "foreign@example.com")],
                    recall._fingerprint())
    result = privacy.audit_project(project_dir=PROJECT)
    # Foreign author rows answer to machine-global union, so a global tombstone
    # creates a finding
    assert any(f["surface"] == "recall-index-residue"
               and f["content_hash"] == key for f in result["findings"])


def test_different_local_project_row_not_flagged(tmp_checkpoint_dir):
    from daimon_briefing import recall
    other = "/p/other-project"
    _write("S1", KEEPER)
    _write("S2", KEEPER, project_dir=other)
    key = normalize.content_key(CANARY)
    # Tombstone in THIS project
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    # But the row belongs to the OTHER local project with a local author
    other_slug = store.project_slug(other)
    local_author = config.author()  # local author
    _make_recall_db(tmp_checkpoint_dir, [(CANARY, other_slug, local_author)],
                    recall._fingerprint())
    result = privacy.audit_project(project_dir=PROJECT)
    # Other local project's row should not be flagged by this project's audit
    assert not any(f["content_hash"] == key for f in result["findings"])


def test_null_slug_row_with_stale_fingerprint_is_informational(tmp_checkpoint_dir):
    _write("S1", KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    # NULL slug row with stale fingerprint
    _make_recall_db(tmp_checkpoint_dir, [(CANARY, None)], "stale-fp")
    result = privacy.audit_project(project_dir=PROJECT)
    # Should appear in informational, not findings
    assert not any(f["surface"] == "unattributed" and f["content_hash"] == key
                   for f in result["findings"])
    assert any(f["surface"] == "stale-index-pending-rebuild"
               and f["content_hash"] == key for f in result["informational"])


def test_residue_in_orphan_tmp_detected(tmp_checkpoint_dir):
    from daimon_briefing import recall
    _write("S1", KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    slug = store.project_slug(PROJECT)
    db = _make_recall_db(tmp_checkpoint_dir, [(CANARY, slug)],
                         recall._fingerprint())
    orphan = db.with_name("recall.db.99999.tmp")
    db.rename(orphan)          # the crashed-write shape: full snapshot, tmp name
    result = privacy.audit_project(project_dir=PROJECT)
    assert any(f["surface"] == "orphan-tmp" and f["content_hash"] == key
               for f in result["findings"])


def test_token_named_orphan_snapshot_is_scanned_like_any_other(
        tmp_checkpoint_dir):
    """A rebuild stages into `recall.db.<pid>.tmp.<token>`; a crashed one
    strands that name, and the audit scans it the same way."""
    from daimon_briefing import recall
    _write("S1", KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    slug = store.project_slug(PROJECT)
    db = _make_recall_db(tmp_checkpoint_dir, [(CANARY, slug)],
                         recall._fingerprint())
    db.rename(db.with_name("recall.db.99999.tmp.a1b2c3d4e5f6"))
    result = privacy.audit_project(project_dir=PROJECT)
    assert any(f["surface"] == "orphan-tmp" and f["content_hash"] == key
               for f in result["findings"])


def test_corrupt_orphan_is_unscannable_not_crash(tmp_checkpoint_dir):
    _write("S1", KEEPER)
    orphan = config.recall_db().with_name("recall.db.11111.tmp")
    orphan.parent.mkdir(parents=True, exist_ok=True)
    orphan.write_bytes(b"not a sqlite file")
    result = privacy.audit_project(project_dir=PROJECT)
    assert str(orphan) in result["unscannable"]


def test_residue_in_team_copy_detected(tmp_checkpoint_dir):
    _write("S1", KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    slug = store.project_slug(PROJECT)
    team_file = (config.team_dir() / "github-com-example-memories" / "projects"
                 / "x" / "y" / "authors" / "someone" / "S9.json")
    team_file.parent.mkdir(parents=True, exist_ok=True)
    team_file.write_text(json.dumps({
        "session_id": "S9", "project_slug": slug,
        "working_context": {"recent_decisions": [
            {"text": CANARY, "id": "i-t", "trust": "inferred"}]},
    }), encoding="utf-8")
    result = privacy.audit_project(project_dir=PROJECT)
    assert any(f["surface"] == "team-copy" and f["content_hash"] == key
               for f in result["findings"])


def test_team_cross_project_leak_prevented(tmp_checkpoint_dir):
    """Team file under author dir NAMED the project slug, but different payload slug → not flagged."""
    _write("S1", KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    slug = store.project_slug(PROJECT)
    other_slug = "different-project-slug"
    # Author dir named SAME as audited project's slug, but payload is different project
    team_file = (config.team_dir() / "github-com-example-memories" / "projects"
                 / "x" / "y" / "authors" / slug / "S9.json")
    team_file.parent.mkdir(parents=True, exist_ok=True)
    team_file.write_text(json.dumps({
        "session_id": "S9", "project_slug": other_slug,
        "working_context": {"recent_decisions": [
            {"text": CANARY, "id": "i-t", "trust": "inferred"}]},
    }), encoding="utf-8")
    result = privacy.audit_project(project_dir=PROJECT)
    # Must NOT be in findings (payload slug is different, so team file is not this project's)
    assert not any(f["surface"] == "team-copy" and f["content_hash"] == key
                   for f in result["findings"])


def test_corrupt_team_file_is_unscannable(tmp_checkpoint_dir):
    """Malformed JSON in team dir → path in unscannable, not a crash."""
    _write("S1", KEEPER)
    corrupt_file = config.team_dir() / "github-com-example-memories" / "projects" / "a" / "b"
    corrupt_file.mkdir(parents=True, exist_ok=True)
    (corrupt_file / "corrupt.json").write_text("{this is not valid json", encoding="utf-8")
    result = privacy.audit_project(project_dir=PROJECT)
    assert str(corrupt_file / "corrupt.json") in result["unscannable"]


def test_team_findings_dont_count_toward_surfaces_scanned(tmp_checkpoint_dir):
    """Team surfaces don't move surfaces_scanned/zero_surfaces; those are checkpoint-only metrics."""
    # Project with NO local checkpoints, one matching team file
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    slug = store.project_slug(PROJECT)
    team_file = (config.team_dir() / "github-com-example-memories" / "projects"
                 / "x" / "y" / "authors" / "someone" / "S9.json")
    team_file.parent.mkdir(parents=True, exist_ok=True)
    team_file.write_text(json.dumps({
        "session_id": "S9", "project_slug": slug,
        "working_context": {"recent_decisions": [
            {"text": CANARY, "id": "i-t", "trust": "inferred"}]},
    }), encoding="utf-8")
    result = privacy.audit_project(project_dir=PROJECT)
    # surfaces_scanned should be 0 (no local checkpoints)
    assert result["surfaces_scanned"] == 0
    # zero_surfaces should be True (no local checkpoints)
    assert result["zero_surfaces"] is True
    # But team finding should still be present
    assert any(f["surface"] == "team-copy" and f["content_hash"] == key
               for f in result["findings"])


def test_verbatim_note_detected(tmp_checkpoint_dir):
    _write("S1", KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-y", "resolved", note=CANARY, project_dir=PROJECT, source="cli", writer=Writer.HUMAN)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    result = privacy.audit_project(project_dir=PROJECT)
    found = [f for f in result["findings"]
             if f["surface"] == "events-note" and f["content_hash"] == key]
    assert len(found) > 0, "events-note finding not detected"
    assert found[0]["item_id"] == "i-y", "item_id must match event's item_ref"


def test_chunk_cache_reported_at_store_level(tmp_checkpoint_dir):
    _write("S1", KEEPER)
    cache = tmp_checkpoint_dir / ".chunk-cache"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "abc123.json").write_text("{}", encoding="utf-8")
    result = privacy.audit_project(project_dir=PROJECT)
    assert result["cache"]["entries"] == 1
    assert result["cache"]["oldest_days"] is not None


def test_tombstone_own_note_detected(tmp_checkpoint_dir):
    """Regression: tombstone's reason field (note) carrying the value must be caught."""
    _write("S1", KEEPER)
    key = normalize.content_key(CANARY)
    # User pasted the value as --reason when forgetting
    store.append_event("i-x", f"forgotten:{key}", note=CANARY, kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    result = privacy.audit_project(project_dir=PROJECT)
    found = [f for f in result["findings"]
             if f["surface"] == "events-note" and f["content_hash"] == key]
    assert len(found) > 0, "tombstone note containing value must be detected"
    assert found[0]["item_id"] == "i-x", "item_id must match tombstone event's id"


def test_exit_code_semantics():
    clean = {"findings": [], "informational": [], "unscannable": [],
             "surfaces_scanned": 3, "zero_surfaces": False, "cache": {}}
    residue = dict(clean, findings=[{"path": "p", "item_id": None,
                                     "content_hash": "h",
                                     "surface": "checkpoint"}])
    unscan = dict(clean, unscannable=["p"])
    zero = dict(clean, zero_surfaces=True, surfaces_scanned=0)
    stale_only = dict(clean, informational=[{"path": "p", "item_id": None,
                                             "content_hash": "h",
                                             "surface": "stale-index-pending-rebuild"}])
    assert privacy.exit_code([clean]) == 0
    assert privacy.exit_code([residue]) == 1
    assert privacy.exit_code([unscan]) == 3
    assert privacy.exit_code([zero]) == 3
    assert privacy.exit_code([residue, unscan]) == 1   # residue dominates
    assert privacy.exit_code([]) == 3   # empty set = unaudited = cannot-prove
    assert privacy.exit_code([stale_only]) == 0   # informational never affects exit code


def test_audit_all_uses_per_project_tombstones(tmp_checkpoint_dir):
    # CANARY legitimately lives in project B; forgotten only in project A.
    # A per-bucket audit must NOT read that as B's residue (the global union
    # would — that is the false positive the reviewer refuted).
    _write("S1", KEEPER)                       # project A (PROJECT)
    other = "/p/other-project"
    _write("S3", CANARY, project_dir=other)    # project B
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    results = privacy.audit_all()
    b = next(r for r in results
             if r["slug"] == store.project_slug(other))
    assert not any(f["content_hash"] == key for f in b["findings"])


def test_render_never_prints_plaintext(tmp_checkpoint_dir, capsys):
    _write("S1", CANARY)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    result = privacy.audit_project(project_dir=PROJECT)
    assert result["findings"], "fixture must produce residue"
    render.render_privacy_audit([result])
    out = capsys.readouterr().out
    assert CANARY not in out
    assert key in out


def _daimon_home_snapshot():
    """(relative_path, bytes) for everything under ~/.daimon except logs/."""
    home = config.checkpoint_dir().parent
    out = {}
    for p in sorted(home.rglob("*")):
        if p.is_file() and "logs" not in p.relative_to(home).parts:
            out[str(p.relative_to(home))] = p.read_bytes()
    return out


def test_cli_audit_privacy_runs_and_exits_by_contract(tmp_checkpoint_dir):
    _write("S1", CANARY)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    assert cli.main(["audit", "privacy", "--project", PROJECT]) == 1
    # After the scrub forget runs (a standing tombstone is not a forget
    # target any more), audit proves clean.
    store.scrub_content_key(key, project_dir=PROJECT)
    assert cli.main(["audit", "privacy", "--project", PROJECT]) == 0


def test_cli_audit_is_read_only_outside_logs(tmp_checkpoint_dir):
    """Byte-identical AND sidecar-free: every scannable surface shape must be
    on disk before the snapshot, or the assertion has nothing to bite on. A
    `mode=ro` open of a WAL-mode sqlite file still CREATES `-shm`/`-wal`, so
    the orphan snapshots are opened `immutable=1` — asserted here."""
    from daimon_briefing import recall
    _write("S1", CANARY)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    slug = store.project_slug(PROJECT)
    db = _make_recall_db(tmp_checkpoint_dir, [(CANARY, slug)],
                         recall._fingerprint())
    orphan = db.with_name("recall.db.4242.tmp")
    orphan.write_bytes(db.read_bytes())      # crashed-rebuild snapshot
    conn = sqlite3.connect(orphan)           # ...left in WAL mode by the crash
    conn.execute("PRAGMA journal_mode=WAL")
    conn.commit()
    conn.close()                             # clean close removes -wal/-shm
    _team_file(("acme", "backend"), "someone", "S9", slug, CANARY)
    before = _daimon_home_snapshot()
    assert cli.main(["audit", "privacy", "--project", PROJECT]) == 1, \
        "fixture must exercise the residue path, not the empty path"
    assert _daimon_home_snapshot() == before
    for sidecar in ("recall.db-wal", "recall.db-shm",
                    "recall.db.4242.tmp-wal", "recall.db.4242.tmp-shm"):
        assert not (db.parent / sidecar).exists(), \
            f"audit created {sidecar} — the read must leave no sqlite sidecar"


# ---- C1: the event ledger carries plaintext in THREE fields, not one ----


def test_event_item_text_carrying_value_detected(tmp_checkpoint_dir):
    """`daimon resolve` / `reopen` pass the item's full text as `item_text`
    (store.append_event) with no forget gate, and events.jsonl is never
    rewritten — so resolve-then-forget leaves the value on disk."""
    _write("S1", KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-y", "resolved", item_text=CANARY, project_dir=PROJECT, source="cli", writer=Writer.HUMAN)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    result = privacy.audit_project(project_dir=PROJECT)
    found = [f for f in result["findings"]
             if f["surface"] == "events-note" and f["content_hash"] == key]
    assert found, "item_text residue in the event ledger must be detected"
    assert found[0]["item_id"] == "i-y"


def test_event_status_carrying_value_detected(tmp_checkpoint_dir):
    """`status` is free-form by design (readers prefix-match), so a user's own
    resolution wording can BE the forgotten value."""
    _write("S1", KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-y", CANARY, project_dir=PROJECT, source="cli", writer=Writer.HUMAN)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    result = privacy.audit_project(project_dir=PROJECT)
    found = [f for f in result["findings"]
             if f["surface"] == "events-note" and f["content_hash"] == key]
    assert found, "status residue in the event ledger must be detected"
    assert found[0]["item_id"] == "i-y"


def test_tombstone_status_never_self_reports(tmp_checkpoint_dir):
    """The tombstone's own status is `forgotten:<hash>` — hashing that STRING
    can never equal the key it names, so no special case is needed and none
    may be faked into existence either."""
    _write("S1", KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    result = privacy.audit_project(project_dir=PROJECT)
    assert result["findings"] == []
    assert privacy.exit_code([result]) == 0


def test_non_utf8_events_ledger_is_unscannable(tmp_checkpoint_dir):
    """A non-UTF-8 ledger raises UnicodeDecodeError (a ValueError) out of
    read_text — cannot-check, never a crash and never silent-clean."""
    _write("S1", KEEPER)
    events = tmp_checkpoint_dir / store.project_slug(PROJECT) / "events.jsonl"
    events.parent.mkdir(parents=True, exist_ok=True)
    events.write_bytes(b"\xff\xfe garbage")
    result = privacy.audit_project(project_dir=PROJECT)
    assert str(events) in result["unscannable"]
    assert privacy.exit_code([result]) == 3


_SCANNED_LEDGERS = ["events.jsonl", "refutations.jsonl", "relations.jsonl",
                    "amendments.jsonl", "requests.jsonl", "trust.jsonl",
                    "trust.quarantined-lines"]


@pytest.mark.parametrize("name", _SCANNED_LEDGERS)
def test_an_undecodable_byte_makes_any_scanned_ledger_unscannable(
        name, tmp_checkpoint_dir):
    _write("S1", KEEPER)
    path = tmp_checkpoint_dir / store.project_slug(PROJECT) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'{"a": 1}\n\xff\xfe garbage\n')
    result = privacy.audit_project(project_dir=PROJECT)
    assert str(path) in result["unscannable"]
    assert privacy.exit_code([result]) == 3


@pytest.mark.parametrize("name", _SCANNED_LEDGERS)
def test_a_stray_text_line_leaves_a_scanned_ledger_scannable(
        name, tmp_checkpoint_dir):
    _write("S1", KEEPER)
    path = tmp_checkpoint_dir / store.project_slug(PROJECT) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"<<<<<<< HEAD\nnot json at all\n")
    result = privacy.audit_project(project_dir=PROJECT)
    assert str(path) not in result["unscannable"]


def test_the_good_rows_around_an_undecodable_byte_are_still_scanned(
        tmp_checkpoint_dir):
    """Unscannable says the file cannot be vouched for; it does not hide the
    residue that the readable rows around the bad byte do carry."""
    _write("S1", KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    store.append_event("i-y", "resolved", note=CANARY, project_dir=PROJECT, source="cli", writer=Writer.HUMAN)
    events = tmp_checkpoint_dir / store.project_slug(PROJECT) / "events.jsonl"
    with events.open("ab") as f:
        f.write(b"\xff\xfe not utf-8\n")
    result = privacy.audit_project(project_dir=PROJECT)
    assert str(events) in result["unscannable"]
    assert any(f["surface"] == "events-note" and f["item_id"] == "i-y"
               for f in result["findings"])


def test_torn_and_non_dict_event_lines_are_skipped(tmp_checkpoint_dir):
    """The ledger is append-only and can be torn mid-write. A junk line is a
    line, not a reason to stop reading the rest of the file."""
    _write("S1", KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    # The rows go in through the writer BEFORE the junk: a ledger holding a
    # garbage line is unproven and a writer refuses it (#1132 PR 10b).
    store.append_event("i-y", "resolved", note=CANARY, project_dir=PROJECT, source="cli", writer=Writer.HUMAN)
    events = tmp_checkpoint_dir / store.project_slug(PROJECT) / "events.jsonl"
    with events.open("a", encoding="utf-8") as f:
        f.write('{"kind": "resolution", "item_ref": "i-t\n')   # torn
        f.write('"a bare string, not a row"\n')                # non-dict
    result = privacy.audit_project(project_dir=PROJECT)
    assert any(f["surface"] == "events-note" and f["item_id"] == "i-y"
               for f in result["findings"])
    assert str(events) not in result["unscannable"]


def test_non_dict_item_in_a_checkpoint_list_is_skipped(tmp_checkpoint_dir):
    _write("S1", KEEPER)
    odd = tmp_checkpoint_dir / store.project_slug(PROJECT) / "S9.json"
    odd.write_text(json.dumps({
        "session_id": "S9", "project_slug": store.project_slug(PROJECT),
        "working_context": {"recent_decisions": ["not an item", None]},
    }), encoding="utf-8")
    result = privacy.audit_project(project_dir=PROJECT)
    assert str(odd) not in result["unscannable"]
    assert result["findings"] == []


def test_team_segments_only_reads_the_nested_layout(tmp_path):
    root = tmp_path / "team"
    nested = root / "remote" / "projects" / "acme" / "backend" / "authors" / "me" / "S1.json"
    assert privacy._team_segments(root, nested) == ("acme", "backend")
    flat = root / "remote" / "authors" / "me" / "S1.json"
    assert privacy._team_segments(root, flat) is None
    assert privacy._team_segments(root, tmp_path / "elsewhere" / "S1.json") is None


def test_unreadable_index_location_is_unscannable(tmp_path):
    """`Path.exists()` raises (not returns False) when the parent dir denies
    access — a stat we cannot do is cannot-prove, never vacuously clean."""
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "recall.db").write_bytes(b"x")
    locked.chmod(0o000)
    try:
        _res, _info, readable = privacy._scan_recall_db(
            locked / "recall.db", "slug", set())
    finally:
        locked.chmod(0o755)
    assert readable is None


def test_walks_that_raise_degrade_instead_of_crashing(
        tmp_checkpoint_dir, monkeypatch):
    """The orphan glob and the team rglob are best-effort. A filesystem that
    raises mid-walk must degrade to "nothing found there", never abort the
    audit — and pathlib's globs swallow EACCES, so the error is injected."""
    _write("S1", KEEPER)

    def boom(*_a, **_kw):
        raise OSError("walk exploded")

    monkeypatch.setattr(privacy.Path, "glob", boom)
    monkeypatch.setattr(privacy.Path, "rglob", boom)
    result = privacy.audit_project(project_dir=PROJECT)
    assert result["findings"] == []
    assert result["surfaces_scanned"] > 0


def test_unreadable_bucket_dir_is_unscannable(tmp_checkpoint_dir):
    _write("S1", KEEPER)
    bucket = tmp_checkpoint_dir / store.project_slug(PROJECT)
    bucket.chmod(0o000)
    try:
        result = privacy.audit_project(project_dir=PROJECT)
    finally:
        bucket.chmod(0o755)
    assert str(bucket) in result["unscannable"]
    assert privacy.exit_code([result]) == 3


# ---- C2: known plaintext-free sidecars are not "unknown" ----


def test_known_sidecar_files_are_not_unscannable(tmp_checkpoint_dir):
    """Every one of these is plaintext-free BY CONSTRUCTION (receipts hold
    hashes+JWS, verification.jsonl a pointer+reason code, forget-hits.jsonl
    {ts,key}, the lock file is empty, .DS_Store is Finder metadata). Reporting
    them made exit 0 unreachable on a real install."""
    _write("S1", KEEPER)
    bucket = tmp_checkpoint_dir / store.project_slug(PROJECT)
    for d in (bucket, tmp_checkpoint_dir):
        (d / "S1.receipt").write_text("{}", encoding="utf-8")
        (d / "verification.jsonl").write_text('{"item_ref": "i-1"}\n',
                                              encoding="utf-8")
        (d / "forget-hits.jsonl").write_text('{"key": "h"}\n', encoding="utf-8")
        (d / "worldcheck-outcomes.jsonl").write_text('{"item_ref": "i-1"}\n',
                                                     encoding="utf-8")
        (d / ".DS_Store").write_bytes(b"\x00\x01")
        (d / store._LOCK_NAME).write_text("", encoding="utf-8")
    result = privacy.audit_project(project_dir=PROJECT)
    assert result["unscannable"] == []
    assert privacy.exit_code([result]) == 0


# ---- I1: an unknown file belongs to ITS bucket's audit ----


def test_unknown_file_in_another_bucket_does_not_taint_this_project(
        tmp_checkpoint_dir):
    _write("S1", KEEPER)
    other = "/p/other-project"
    _write("S2", KEEPER, project_dir=other)
    bak = tmp_checkpoint_dir / store.project_slug(other) / "latest.json.bak-9"
    bak.write_text("{}", encoding="utf-8")
    result = privacy.audit_project(project_dir=PROJECT)
    assert str(bak) not in result["unscannable"]
    assert privacy.exit_code([result]) == 0
    # ...but it IS that project's problem.
    other_result = privacy.audit_project(project_dir=other)
    assert str(bak) in other_result["unscannable"]


def test_unknown_file_in_flat_dir_taints_every_project(tmp_checkpoint_dir):
    """The flat dir is shared — `latest.json` there may hold ANY project's
    session, so an unrecognised file beside it is every audit's blind spot."""
    _write("S1", KEEPER)
    stray = tmp_checkpoint_dir / "latest.json.bak-7"
    stray.write_text("{}", encoding="utf-8")
    result = privacy.audit_project(project_dir=PROJECT)
    assert str(stray) in result["unscannable"]


def test_nested_dir_inside_bucket_is_unscannable(tmp_checkpoint_dir):
    """A directory the walk does not descend into is exactly the `.bak` class:
    unknown shape, unread contents. Report it, never skip it."""
    _write("S1", KEEPER)
    nested = tmp_checkpoint_dir / store.project_slug(PROJECT) / "archive"
    nested.mkdir(parents=True, exist_ok=True)
    result = privacy.audit_project(project_dir=PROJECT)
    assert str(nested) in result["unscannable"]


# ---- I2: a teammate's copy is stamped with the WRITER's slug ----


def _team_file(segs, author, sid, payload_slug, text, remote="github-com-x"):
    path = config.team_dir().joinpath(
        remote, "projects", *segs, "authors", author, f"{sid}.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "session_id": sid, "project_slug": payload_slug,
        "working_context": {"recent_decisions": [
            {"text": text, "id": "i-t", "trust": "inferred"}]},
    }), encoding="utf-8")
    return path


def test_teammate_copy_under_shared_project_path_detected(tmp_checkpoint_dir):
    """The spec's motivating case. A teammate's mirror of THIS project stamps
    the writer's own path-derived slug, so payload-slug membership skipped it
    entirely. The `projects/<segs>/` subtree is the project identity (the same
    thing store.read_team filters on) — and this machine's own dual-written
    copy in that subtree is what proves the subtree is ours."""
    _write("S1", KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    slug = store.project_slug(PROJECT)
    segs = ("acme", "backend")
    mine = store.project_slug(config.author()) or "me"
    _team_file(segs, mine, "S1", slug, KEEPER)         # my own mirror
    theirs = _team_file(segs, "other-author", "S9",
                        "-home-them-checkouts-backend", CANARY)
    result = privacy.audit_project(project_dir=PROJECT)
    assert any(f["surface"] == "team-copy" and f["content_hash"] == key
               and f["path"] == str(theirs) for f in result["findings"])


def test_teammate_copy_under_resolved_team_path_detected(
        tmp_checkpoint_dir, monkeypatch):
    """No local mirror in the subtree at all: the logical path resolves from
    DAIMON_TEAM_PROJECT (teamproject tier 1), exactly as read_team resolves it."""
    monkeypatch.setenv("DAIMON_TEAM_PROJECT", "acme/backend")
    _write("S1", KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    theirs = _team_file(("acme", "backend"), "other-author", "S9",
                        "-home-them-checkouts-backend", CANARY)
    result = privacy.audit_project(project_dir=PROJECT)
    assert any(f["surface"] == "team-copy" and f["path"] == str(theirs)
               for f in result["findings"])


# ---- I5: best-effort branches must be proven, not assumed ----


def test_residue_in_scene_field_detected(tmp_checkpoint_dir):
    """`scene` is episodic narrative forget does not reach — the audit does."""
    store.write_checkpoint("S1", {
        "session_id": "S1", "created": "2026-08-01T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": KEEPER, "scene": CANARY, "trust": "inferred"}]},
    }, project_dir=PROJECT, writer=Writer.HUMAN)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    result = privacy.audit_project(project_dir=PROJECT)
    assert any(f["content_hash"] == key and f["surface"] == "checkpoint"
               for f in result["findings"])


def test_non_dict_checkpoint_payload_is_unscannable(tmp_checkpoint_dir):
    _write("S1", KEEPER)
    odd = tmp_checkpoint_dir / store.project_slug(PROJECT) / "S9.json"
    odd.write_text("[1, 2, 3]", encoding="utf-8")
    assert str(odd) in privacy.audit_project(
        project_dir=PROJECT)["unscannable"]


def test_corrupt_local_checkpoint_is_unscannable(tmp_checkpoint_dir):
    _write("S1", KEEPER)
    torn = tmp_checkpoint_dir / store.project_slug(PROJECT) / "S9.json"
    torn.write_text("{this is not valid json", encoding="utf-8")
    assert str(torn) in privacy.audit_project(
        project_dir=PROJECT)["unscannable"]


def test_corrupt_recall_db_is_unscannable(tmp_checkpoint_dir):
    _write("S1", KEEPER)
    db = config.recall_db()
    db.parent.mkdir(parents=True, exist_ok=True)
    db.write_bytes(b"not a sqlite file")
    result = privacy.audit_project(project_dir=PROJECT)
    assert str(db) in result["unscannable"]
    assert privacy.exit_code([result]) == 3


def test_audit_all_with_unreadable_checkpoint_dir_is_cannot_prove(
        tmp_path, monkeypatch):
    dud = tmp_path / "checkpoints-is-a-file"
    dud.write_text("not a directory", encoding="utf-8")
    monkeypatch.setattr(config, "checkpoint_dir", lambda: dud)
    results = privacy.audit_all()
    assert results == []
    assert privacy.exit_code(results) == 3


def test_audit_without_a_project_is_cannot_prove(tmp_checkpoint_dir):
    """No slug = nothing to scope a scan to. Never "clean"."""
    for no_project in (None, ""):
        result = privacy.audit_project(project_dir=no_project)
        assert result["slug"] is None
        assert result["zero_surfaces"] is True
        assert result["cache"] == {"entries": 0, "oldest_days": None}
        assert privacy.exit_code([result]) == 3


# ---- render: every line shape, hashes only ----


def test_render_covers_every_line_shape(capsys):
    render.render_privacy_audit([{
        "slug": None, "surfaces_scanned": 0, "zero_surfaces": True,
        "findings": [{"path": "/t/S9.json", "item_id": "i-t",
                      "content_hash": "hteam", "surface": "team-copy"}],
        "informational": [{"path": "/t/recall.db", "item_id": "i-r",
                           "content_hash": "hstale",
                           "surface": "stale-index-pending-rebuild"}],
        "unscannable": ["/t/latest.json.bak-1"],
        "cache": {"entries": 2, "oldest_days": 3.0},
    }])
    out = capsys.readouterr().out
    assert "(unknown project)" in out
    assert "WARNING: zero surfaces" in out
    assert "RESIDUE [team-copy] hash hteam" in out
    assert "may also exist upstream" in out
    assert "stale [stale-index-pending-rebuild] hash hstale" in out
    assert "UNSCANNABLE /t/latest.json.bak-1" in out
    assert "chunk cache: 2 entr(y/ies), oldest 3.0d" in out


def test_render_cache_age_unknown_line(capsys):
    render.render_privacy_audit([{
        "slug": "p", "surfaces_scanned": 1, "zero_surfaces": False,
        "findings": [], "informational": [], "unscannable": [],
        "cache": {"entries": 4, "oldest_days": None},
    }])
    out = capsys.readouterr().out
    assert "chunk cache: 4 entr(y/ies) — age unknown" in out
    assert "clean — no tombstoned value found" in out


# ---- CLI surface ----


def test_cli_all_and_project_are_mutually_exclusive(tmp_checkpoint_dir):
    with pytest.raises(SystemExit) as exc:
        cli.main(["audit", "privacy", "--all", "--project", PROJECT])
    assert exc.value.code == 2


def test_usage_tag_distinguishes_the_three_outcomes(tmp_checkpoint_dir):
    """`daimon stats` must be able to tell "ran the auditor" from "the auditor
    found residue" from "the auditor could not prove anything"."""
    usage = config.log_dir() / "usage.log"
    _write("S1", CANARY)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    assert cli.main(["audit", "privacy", "--project", PROJECT]) == 1
    assert usage.read_text(encoding="utf-8").rstrip().endswith(
        "audit-privacy:residue")
    assert cli.main(["audit", "privacy", "--project", "/p/never-existed"]) == 3
    assert usage.read_text(encoding="utf-8").rstrip().endswith(
        "audit-privacy:unproven")
    store.scrub_content_key(key, project_dir=PROJECT)
    assert cli.main(["audit", "privacy", "--project", PROJECT]) == 0
    assert usage.read_text(encoding="utf-8").rstrip().endswith("audit-privacy")


def test_audit_quotes_moved_and_alias_deprecated(tmp_checkpoint_dir, capsys):
    _write("S1", KEEPER)
    # rc 3 both ways (#944): this fixture has no checkable quote. What is
    # under test here is the move and the alias, and both spellings must
    # reach the same command and report the same thing about it.
    assert cli.main(["audit", "quotes", "--project", PROJECT]) == 3
    capsys.readouterr()
    assert cli.main(["audit-quotes", "--project", PROJECT]) == 3
    assert "deprecated" in capsys.readouterr().out.lower()


def test_cli_audit_all_flag(tmp_checkpoint_dir):
    # One bucket, one clean checkpoint, nothing unknown on disk: the ONLY
    # honest answer is 0. `in (0, 3)` would have passed with the auditor
    # reporting cannot-prove for a tree it fully scanned.
    _write("S1", KEEPER)
    assert cli.main(["audit", "privacy", "--all"]) == 0


# ---- #620 item 2: suppressed-but-present (foreign tombstone, local plaintext) --
#
# A teammate's forget SUPPRESSES this machine's reads of the value by
# default (admit_foreign) but never rewrites local plaintext unless
# DAIMON_TEAM_APPLY_FORGET is on (store.apply_foreign_tombstones). Before
# this class existed, that value audited exactly like a clean tree: it is
# not in `forgotten_content_keys` (this project's OWN tombstone set), so
# `findings` never saw it.


def _publish_foreign_tombstone(key, remote="team-a", author="grace"):
    """A teammate's sidecar as it lands here after a pull: a hash-only
    tombstone row for `key`, published by someone who is not this machine's
    own author (own-author dirs are excluded from the foreign set on
    purpose — store.foreign_forgotten_content_keys) and under a REAL remote
    name, never `local` (the machine-local mirror never syncs and is
    excluded for the same reason)."""
    adir = config.team_dir() / remote / "authors" / author
    adir.mkdir(parents=True, exist_ok=True)
    (adir / store._TOMBSTONE_NAME).write_text(
        json.dumps({"ts": "2026-08-02T00:00:00Z", "key": key,
                    "author": author}) + "\n", encoding="utf-8")


def test_foreign_tombstone_plaintext_audits_clean_under_findings(
        tmp_checkpoint_dir):
    """Pins the gap this item exists to close: a value only a TEAMMATE
    forgot answers a different question than "did this project's own
    forget promise hold" — it must never land in `findings`, which is
    reserved for THIS project's own tombstone set."""
    _write("S1", CANARY, KEEPER)
    _publish_foreign_tombstone(normalize.content_key(CANARY))
    result = privacy.audit_project(project_dir=PROJECT)
    key = normalize.content_key(CANARY)
    assert not any(f["content_hash"] == key for f in result["findings"])


@pytest.mark.usefixtures("team_on")
def test_foreign_tombstone_in_active_topic_is_named_suppressed_present(
        tmp_checkpoint_dir):
    """The active_topic singleton sits outside _ITEM_LISTS (#599 class
    finding) — a suppressed-but-present scan blind to it would miss exactly
    the surface the residue scan above already had to be taught to see."""
    store.write_checkpoint("S1", {
        "session_id": "S1", "created": "2026-08-01T00:00:00Z",
        "working_context": {
            "active_topic": {"text": KEEPER, "quote": CANARY,
                             "trust": "verbatim"},
            "recent_decisions": [{"text": KEEPER, "trust": "inferred"}]},
    }, project_dir=PROJECT, writer=Writer.HUMAN)
    key = normalize.content_key(CANARY)
    _publish_foreign_tombstone(key)
    result = privacy.audit_project(project_dir=PROJECT)
    assert any(f["content_hash"] == key for f in result["suppressed_present"])


@pytest.mark.usefixtures("team_on")
def test_foreign_tombstone_plaintext_is_named_suppressed_present(
        tmp_checkpoint_dir):
    _write("S1", CANARY, KEEPER)
    key = normalize.content_key(CANARY)
    _publish_foreign_tombstone(key)
    result = privacy.audit_project(project_dir=PROJECT)
    hits = [f for f in result["suppressed_present"] if f["content_hash"] == key]
    assert hits, "a foreign-tombstoned plaintext survivor must be named"


def test_suppressed_present_never_double_counts_a_local_tombstone(
        tmp_checkpoint_dir):
    """A value BOTH this project's own forget AND a teammate's forget named
    is a genuine residue finding (this project's own contract failed) —
    reporting it a second time as merely "suppressed" would understate it."""
    _write("S1", CANARY, KEEPER)
    key = normalize.content_key(CANARY)
    store.append_event("i-x", f"forgotten:{key}", kind="tombstone",
                       project_dir=PROJECT, tombstone=True, source="cli", writer=Writer.HUMAN)
    _publish_foreign_tombstone(key)
    result = privacy.audit_project(project_dir=PROJECT)
    assert any(f["content_hash"] == key for f in result["findings"])
    assert not any(f["content_hash"] == key
                   for f in result["suppressed_present"])


def test_suppressed_present_does_not_change_exit_code(tmp_checkpoint_dir):
    """Opt-in scrub not having run yet is not a broken promise of THIS
    project's own forget contract — it must not turn a clean audit into
    residue (exit 1) or cannot-prove (exit 3)."""
    _write("S1", CANARY, KEEPER)
    _publish_foreign_tombstone(normalize.content_key(CANARY))
    result = privacy.audit_project(project_dir=PROJECT)
    assert privacy.exit_code([result]) == 0


def test_suppressed_present_is_absent_with_no_foreign_tombstone(
        tmp_checkpoint_dir):
    _write("S1", KEEPER)
    result = privacy.audit_project(project_dir=PROJECT)
    assert result["suppressed_present"] == []


@pytest.mark.usefixtures("team_on")
def test_render_privacy_audit_names_suppressed_present(
        tmp_checkpoint_dir, capsys):
    _write("S1", CANARY, KEEPER)
    key = normalize.content_key(CANARY)
    _publish_foreign_tombstone(key)
    result = privacy.audit_project(project_dir=PROJECT)
    render.render_privacy_audit([result])
    out = capsys.readouterr().out
    assert "SUPPRESSED" in out
    assert key in out
