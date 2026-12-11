"""`view.open`, `team`, `lookup` and `match` (#1132 PR 6a). Stores are
written by the real writers (`store.write_checkpoint`, `store.append_event`,
`trust.propose`)."""

import pytest

from daimon_briefing import config, normalize, schema, store, trust, view
from daimon_briefing.surfaces import Writer
from tests import _team_mirror as _mirror

PROJECT = "/p/view-projections"
S_TOPIC = "SENTINEL-topic the weekly sync cadence"
S_QUESTION = "SENTINEL-question who owns the migration"
S_DECISION = "SENTINEL-decision adopt the strangler pattern"
S_BELIEF = "SENTINEL-belief the cache is write through"
S_UNCERTAIN = "SENTINEL-uncertainty whether the index survives restarts"
S_BARE = "SENTINEL-bare contradiction stored as a plain string"
KEEP = "an unrelated decision that stays visible"


def _checkpoint(sid="S-1", created="2026-08-01T00:00:00Z", **texts):
    t = {"topic": S_TOPIC, "question": S_QUESTION, "decision": S_DECISION,
         "belief": S_BELIEF, "uncertainty": S_UNCERTAIN, "bare": S_BARE}
    t.update(texts)
    return {
        "session_id": sid, "created": created,
        "working_context": {
            "active_topic": {"text": t["topic"], "trust": "inferred"},
            "open_questions": [{"text": t["question"], "trust": "inferred"}],
            "recent_decisions": [{"text": t["decision"], "trust": "inferred"},
                                 {"text": KEEP, "trust": "inferred"}]},
        "epistemic_snapshot": {
            "strong_beliefs": [{"text": t["belief"], "trust": "inferred"}],
            "uncertainties": [{"text": t["uncertainty"], "trust": "inferred"}],
            "contradictions_flagged": [t["bare"]]},
    }


def _write(project=PROJECT, **kw):
    cp = _checkpoint(**kw)
    store.write_checkpoint(cp["session_id"], cp, project_dir=project, writer=Writer.HUMAN)
    return cp["session_id"]


def _raw_latest(project=PROJECT):
    return store.read_latest_body(project_dir=project, route=store.Route.OWN,
                                  admit=store.Admit.ANY)


def _all_texts(cp):
    out = []
    for _fld, item in schema.iter_items(cp, dicts_only=False):
        out.append(item if isinstance(item, str) else item.get("text"))
    return out


def _forget(text):
    key = normalize.content_key(text)
    store.append_event("i-gone", f"forgotten:{key}", kind="tombstone",
                       tombstone=True, project_dir=PROJECT, source="cli", writer=Writer.HUMAN)


def _quarantine(text, kind):
    return trust.propose(text=text, kind=kind, reason="fabricated finding",
                         evidence=["issue:1"], channel="cli-tty",
                         project_dir=PROJECT)


ALL = [("topic", S_TOPIC), ("question", S_QUESTION), ("decision", S_DECISION),
       ("belief", S_BELIEF), ("uncertainty", S_UNCERTAIN),
       ("contradiction", S_BARE)]


# ---- open -----------------------------------------------------------------


def test_open_requires_the_live_keyword(tmp_checkpoint_dir):
    with pytest.raises(TypeError):
        view.open(PROJECT)  # type: ignore[call-arg]


def test_open_with_no_checkpoint_returns_an_empty_opened(tmp_checkpoint_dir):
    got = view.open(PROJECT, live=False)
    assert got.checkpoint is None and got.withheld == () and got.suppressed == 0


def test_open_with_nothing_withheld_is_a_faithful_copy(tmp_checkpoint_dir):
    _write()
    raw = _raw_latest()
    got = view.open(PROJECT, live=False)
    assert got.checkpoint == raw and got.checkpoint is not raw
    assert got.withheld == ()
    got.checkpoint["working_context"]["open_questions"].clear()
    assert _raw_latest() == raw                       # nothing written, copy only


@pytest.mark.parametrize("kind,text", ALL, ids=[k for k, _ in ALL])
def test_a_forgotten_value_leaves_no_copy_in_any_field(
        tmp_checkpoint_dir, kind, text):
    _write()
    _forget(text)
    got = view.open(PROJECT, live=False)
    assert text not in _all_texts(got.checkpoint)
    assert [w.kind for w in got.withheld] == [kind]
    assert got.withheld[0].reason == "forgotten"
    assert KEEP in _all_texts(got.checkpoint)


@pytest.mark.parametrize("kind,text", ALL, ids=[k for k, _ in ALL])
def test_a_quarantine_withholds_only_its_own_kind(tmp_checkpoint_dir, kind, text):
    _write()
    q_id = _quarantine(text, kind)
    got = view.open(PROJECT, live=False)
    assert text not in _all_texts(got.checkpoint)
    assert [(w.kind, w.reason, w.quarantine_id) for w in got.withheld] == [
        (kind, "quarantine", q_id)]


def test_a_quarantine_of_another_kind_hides_nothing(tmp_checkpoint_dir):
    _write()
    _quarantine(S_DECISION, "belief")
    got = view.open(PROJECT, live=False)
    assert S_DECISION in _all_texts(got.checkpoint) and got.withheld == ()


def test_a_withheld_singleton_is_deleted_from_the_copy(tmp_checkpoint_dir):
    _write()
    _forget(S_TOPIC)
    got = view.open(PROJECT, live=False)
    assert "active_topic" not in got.checkpoint["working_context"]


def test_a_closed_snapshot_empties_every_field(tmp_checkpoint_dir):
    _write()
    _quarantine(S_DECISION, "decision")
    with open(config.checkpoint_dir() / store.project_slug(PROJECT)
              / "trust.jsonl", "ab") as handle:       # independent byte writer
        handle.write(b"<<<<<<< HEAD\n")
    got = view.open(PROJECT, live=False)
    assert got.snapshot.closed is True
    assert _all_texts(got.checkpoint) == []
    assert {w.reason for w in got.withheld} == {"closed"}
    assert len(got.withheld) == 7


def test_live_drops_resolved_loops_and_counts_them(tmp_checkpoint_dir):
    _write()
    item_id = _raw_latest()["working_context"]["open_questions"][0]["id"]
    store.append_event(item_id, "resolved", project_dir=PROJECT, source="cli", writer=Writer.HUMAN)
    kept = view.open(PROJECT, live=False)
    dropped = view.open(PROJECT, live=True)
    assert S_QUESTION in _all_texts(kept.checkpoint) and kept.suppressed == 0
    assert S_QUESTION not in _all_texts(dropped.checkpoint)
    assert dropped.suppressed == 1 and dropped.withheld == ()


def test_withheld_beats_suppressed(tmp_checkpoint_dir):
    _write()
    item_id = _raw_latest()["working_context"]["open_questions"][0]["id"]
    store.append_event(item_id, "resolved", project_dir=PROJECT, source="cli", writer=Writer.HUMAN)
    _forget(S_QUESTION)
    got = view.open(PROJECT, live=True)
    assert got.suppressed == 0
    assert [w.reason for w in got.withheld] == ["forgotten"]


def test_a_non_list_field_value_is_left_alone(tmp_checkpoint_dir):
    _write()
    path = config.checkpoint_dir() / store.project_slug(PROJECT) / "latest.json"
    import json
    cp = json.loads(path.read_text())
    cp["working_context"]["open_questions"] = "torn"
    cp["working_context"]["active_topic"] = "also torn"
    path.write_text(json.dumps(cp))
    got = view.open(PROJECT, live=False)
    assert got.checkpoint["working_context"]["open_questions"] == "torn"


# ---- team -----------------------------------------------------------------


def test_team_withholds_through_the_readers_own_ledgers(
        tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_AUTHOR", "grace")
    cp = _checkpoint(sid="g-1")
    _mirror.write_checkpoint(cp["session_id"], cp, PROJECT)
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    _quarantine(S_DECISION, "decision")
    got = view.team(PROJECT, live=False)
    assert [author for author, _o in got] == ["grace"]
    opened = got[0][1]
    assert S_DECISION not in _all_texts(opened.checkpoint)
    assert [w.reason for w in opened.withheld] == ["quarantine"]
    assert KEEP in _all_texts(opened.checkpoint)


def test_team_is_empty_without_teammates(tmp_checkpoint_dir):
    assert view.team(PROJECT, live=True) == ()


# ---- lookup ---------------------------------------------------------------


def _id_of(text, project=PROJECT):
    for _fld, item in schema.iter_items(_raw_latest(project)):
        if item.get("text") == text:
            return item["id"]
    raise AssertionError(text)


def test_lookup_finds_the_newest_copy_and_every_occurrence(tmp_checkpoint_dir):
    _write(sid="S-old", created="2026-08-01T00:00:00Z")
    _write(sid="S-new", created="2026-08-02T00:00:00Z")
    item_id = _id_of(KEEP)
    got = view.lookup(PROJECT, item_id)
    assert isinstance(got, view.Found)
    assert got.item["text"] == KEEP and got.field.kind == "decision"
    assert [sid for sid, _created in got.occurrences] == ["S-new", "S-old"]


def test_lookup_of_a_withheld_item_is_withheld_and_carries_no_text(
        tmp_checkpoint_dir):
    _write()
    item_id = _id_of(S_DECISION)
    _forget(S_DECISION)
    got = view.lookup(PROJECT, item_id)
    assert isinstance(got, view.Withheld) and got.reason == "forgotten"
    _quarantine(S_QUESTION, "question")
    q = view.lookup(PROJECT, _id_of(S_QUESTION))
    assert isinstance(q, view.Withheld) and q.reason == "quarantine"


def test_lookup_of_an_unknown_id_is_absent(tmp_checkpoint_dir):
    _write()
    assert isinstance(view.lookup(PROJECT, "o-ffffffffffff"), view.Absent)
    assert isinstance(view.lookup("/p/no-such-project", "o-ffffffffffff"),
                      view.Absent)


# ---- match ----------------------------------------------------------------


def test_match_by_exact_id(tmp_checkpoint_dir):
    _write()
    got = view.match(PROJECT, _id_of(KEEP))
    assert got.withheld == 0
    assert [h.item["text"] for h in got.hits] == [KEEP]
    assert got.hits[0].field.kind == "decision"


def test_match_by_text_binds_every_candidate_the_resolver_would(
        tmp_checkpoint_dir):
    _write()
    got = view.match(PROJECT, "adopt the strangler pattern")
    assert [h.item["text"] for h in got.hits] == [S_DECISION]


def test_match_withheld_candidates_are_counted_not_returned(tmp_checkpoint_dir):
    """A quarantined candidate is counted; a forgotten one is in no count
    (`tests/test_match.py` pins the rest)."""
    _write()
    _quarantine(S_DECISION, "decision")
    got = view.match(PROJECT, "adopt the strangler pattern")
    assert got.hits == () and got.withheld == 1
    _forget(S_BELIEF)
    assert view.match(PROJECT, "cache write through") == view.Match((), 0)


def test_match_with_no_checkpoint_or_no_candidate_is_empty(tmp_checkpoint_dir):
    assert view.match(PROJECT, "anything") == view.Match((), 0)
    _write()
    assert view.match(PROJECT, "zzz qqq www") == view.Match((), 0)


def _reset():
    import shutil
    root = config.checkpoint_dir()
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)


# ---- route and fell_back (PR 7a) -------------------------------------------

OTHER = "/p/view-projections-other"


def test_open_defaults_to_the_own_route_and_reports_no_fallback(
        tmp_checkpoint_dir):
    _write()
    got = view.open(PROJECT, live=False)
    assert got.route is store.Route.OWN
    assert got.fell_back is False


def test_own_else_global_serves_the_global_pointer_and_says_so(
        tmp_checkpoint_dir):
    _write(project=OTHER)
    got = view.open(PROJECT, live=False, route=store.Route.OWN_ELSE_GLOBAL)
    assert got.route is store.Route.OWN_ELSE_GLOBAL
    assert got.fell_back is True
    assert S_DECISION in _all_texts(got.checkpoint)


def test_own_else_global_prefers_the_own_bucket(tmp_checkpoint_dir):
    _write(project=OTHER)
    _write()
    got = view.open(PROJECT, live=False, route=store.Route.OWN_ELSE_GLOBAL)
    assert got.fell_back is False


def test_the_snapshot_of_a_fallback_is_the_readers_own(tmp_checkpoint_dir):
    _write(project=OTHER)
    _quarantine(S_TOPIC, "topic")
    got = view.open(PROJECT, live=False, route=store.Route.OWN_ELSE_GLOBAL)
    assert got.fell_back is True
    assert S_TOPIC not in _all_texts(got.checkpoint)
    assert [w.kind for w in got.withheld] == ["topic"]


def test_open_accepts_a_bare_slug_as_the_project(tmp_checkpoint_dir):
    _write()
    got = view.open(store.project_slug(PROJECT), live=False)
    assert S_DECISION in _all_texts(got.checkpoint)


def test_open_with_no_checkpoint_keeps_the_route_facts(tmp_checkpoint_dir):
    got = view.open(PROJECT, live=True, route=store.Route.OWN_ELSE_GLOBAL)
    assert got.checkpoint is None
    assert got.fell_back is False
    assert got.route is store.Route.OWN_ELSE_GLOBAL
    assert got.door is None


# ---- open: the import door (#1236) ------------------------------------------

NEWEST_IMPORT = "2026-10-14T10:00:00Z"


def _write_imported(sid, created, project=PROJECT):
    cp = _checkpoint(sid=sid, created=created)
    cp["capture_door"] = "import"
    store.write_checkpoint(sid, cp, project_dir=project, writer=Writer.HUMAN)


def test_open_reports_the_import_count_and_when_the_newest_ended(
        tmp_checkpoint_dir):
    # Oldest first, as `daimon import` writes them; the newest is latest.
    _write_imported("S-imp-1", "2026-10-09T10:00:00Z")
    _write_imported("S-imp-2", "2026-10-12T10:00:00Z")
    _write_imported("S-imp-3", NEWEST_IMPORT)
    # Another project's import is not this project's history.
    _write_imported("S-else", "2026-10-13T10:00:00Z", project=OTHER)
    opened = view.open(PROJECT, live=True)
    assert opened.door == "import"
    assert view.imported(opened) == view.Imported(
        count=3, created=NEWEST_IMPORT, live_seen=False)


def test_imported_says_when_a_live_capture_of_the_project_exists(
        tmp_checkpoint_dir):
    # A live capture older than the imports: the imports became latest, so
    # the note must not claim nothing live was ever captured here.
    _write(sid="S-live-old", created="2026-10-01T10:00:00Z")
    _write_imported("S-imp-1", "2026-10-09T10:00:00Z")
    _write_imported("S-imp-2", NEWEST_IMPORT)
    assert view.imported(view.open(PROJECT, live=True)) == view.Imported(
        count=2, created=NEWEST_IMPORT, live_seen=True)


def test_another_projects_live_file_is_not_this_projects_live_capture(
        tmp_checkpoint_dir):
    _write(sid="S-live-else", created="2026-10-01T10:00:00Z", project=OTHER)
    _write_imported("S-imp-1", NEWEST_IMPORT)
    assert view.imported(view.open(PROJECT, live=True)) == view.Imported(
        count=1, created=NEWEST_IMPORT, live_seen=False)


def test_open_reports_no_import_for_a_live_latest(tmp_checkpoint_dir):
    _write_imported("S-imp-1", NEWEST_IMPORT)
    _write(sid="S-live", created="2026-10-26T10:00:00Z")
    opened = view.open(PROJECT, live=True)
    assert opened.door is None
    assert view.imported(opened) is None


def test_open_reads_a_checkpoint_without_the_key_as_live(tmp_checkpoint_dir):
    _write(sid="S-old", created=NEWEST_IMPORT)
    assert view.imported(view.open(PROJECT, live=True)) is None


def test_open_does_not_walk_the_store_until_a_renderer_asks(
        tmp_checkpoint_dir, monkeypatch):
    _write_imported("S-imp-1", "2026-10-09T10:00:00Z")
    _write_imported("S-imp-2", NEWEST_IMPORT)
    calls = []
    real = store._session_files

    def counted(root):
        calls.append(root)
        return real(root)

    monkeypatch.setattr(store, "_session_files", counted)
    opened = view.open(PROJECT, live=True)
    assert calls == [], "open answers from the pointer alone"
    assert view.imported(opened).count == 2
    assert len(calls) == 1


def test_a_torn_session_file_in_the_store_is_skipped_by_the_walk(
        tmp_checkpoint_dir):
    _write_imported("S-imp-1", "2026-10-09T10:00:00Z")
    _write_imported("S-imp-2", NEWEST_IMPORT)
    (tmp_checkpoint_dir / "torn.json").write_text("{not json", encoding="utf-8")
    assert view.imported(view.open(PROJECT, live=True)) == view.Imported(
        count=2, created=NEWEST_IMPORT, live_seen=False)


def test_an_imported_body_with_no_slug_counts_only_itself():
    # Nothing to walk for: no bucket can be named, so the served body is the
    # whole count. No store is read.
    opened = view._opened({"capture_door": "import", "created": NEWEST_IMPORT},
                          view.Snapshot.empty(), False)
    assert view.imported(opened) == view.Imported(
        count=1, created=NEWEST_IMPORT, live_seen=False)
    assert view.imported(view._opened(None, view.Snapshot.empty(), False)) is None


def test_a_store_that_cannot_be_listed_still_counts_the_served_body(
        tmp_checkpoint_dir, monkeypatch):
    _write_imported("S-imp-1", "2026-10-09T10:00:00Z")
    _write_imported("S-imp-2", NEWEST_IMPORT)
    calls = []

    def listing_fails(root):
        calls.append(root)
        raise OSError("EACCES")

    monkeypatch.setattr(store, "_session_files", listing_fails)
    got = view.imported(view.open(PROJECT, live=True))
    assert calls, "the walk must have been attempted"
    assert got == view.Imported(count=1, created=NEWEST_IMPORT,
                                live_seen=False)
