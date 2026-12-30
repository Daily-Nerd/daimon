"""#1502 part B: look-alike VERIFY BEFORE TRUSTING items collapse to one."""
import datetime as dt

from daimon_briefing import api, briefing, store
from daimon_briefing.serialize import capture, carry
from daimon_briefing.surfaces import Writer

NOW = 1_760_000_000.0

A = "quorint ledger reconciliation loop drops entries nightly"
A2 = "quorint ledger reconciliation loop dropping entries nightly again"
A3 = "the quorint ledger reconciliation drops entries on the nightly loop"
B = "handsal founding mail never reaches daimon ingest pipeline"


def _iso(days):
    t = dt.datetime.fromtimestamp(NOW - days * 86400, dt.timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _ext(text, days=2, **kw):
    return {"text": text, "trust": "inferred", "importance": 7,
            "first_seen": _iso(days), "external_state": True, **kw}


def _loop(text, days=2, **kw):
    return {"text": text, "trust": "inferred", "importance": 7,
            "first_seen": _iso(days), **kw}


def _cp(questions):
    return {"session_id": "S", "created": _iso(0),
            "working_context": {"active_topic": {"text": "t",
                                                 "trust": "inferred"},
                                "open_questions": list(questions),
                                "recent_decisions": []},
            "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                                   "contradictions_flagged": []}}


def test_pairwise_twins_collapse_to_one():
    out = carry.collapse_twins([_ext(A), _ext(A2), _ext(A3)])
    assert len(out) == 1


def test_unrelated_items_stay():
    out = carry.collapse_twins([_ext(A), _ext(B)])
    assert [i["text"] for i in out] == [A, B]


def test_survivor_keeps_oldest_first_seen_and_an_id():
    older = _ext(A, days=9)
    newer = _ext(A2, days=1, id="o-abc123")
    (out,) = carry.collapse_twins([newer, older])
    assert out["first_seen"] == _iso(9)
    assert out["id"] == "o-abc123"


def test_verbatim_wins_over_inferred_twin():
    verbatim = _ext(A, trust="verbatim", quote="q")
    inferred = _ext(A2)
    (out,) = carry.collapse_twins([inferred, verbatim])
    assert out["trust"] == "verbatim" and out["quote"] == "q"


def test_quantity_conflict_pair_stays_two():
    a = _ext("quorint ledger reconciliation drops 3 entries nightly")
    b = _ext("quorint ledger reconciliation drops 4 entries nightly")
    assert len(carry.collapse_twins([a, b])) == 2


def test_order_of_the_rest_is_kept():
    out = carry.collapse_twins([_ext(B), _ext(A), _ext(A2)])
    assert [i["text"] for i in out][0] == B and len(out) == 2


def test_owed_loops_are_never_collapsed():
    loops = [_loop(A, id="o-111111"), _loop(A2, id="o-222222")]
    assert carry.collapse_twins(loops) == loops
    mixed = [_loop(A, id="o-111111"), _ext(A2), _ext(A3)]
    out = carry.collapse_twins(mixed)
    assert [i.get("id") for i in out][0] == "o-111111"
    assert len([i for i in out if not i.get("external_state")]) == 1
    assert len([i for i in out if i.get("external_state")]) == 1


def test_inputs_are_not_mutated():
    items = [_ext(A, days=1), _ext(A2, days=9)]
    snapshot = [dict(i) for i in items]
    carry.collapse_twins(items)
    assert items == snapshot


def test_briefing_build_collapses_already_written_twins():
    cp = _cp([_ext(A), _ext(A2), _ext(A3), _ext(B)])
    built = briefing.build(cp, NOW)
    assert len(built["external"]) == 2


def test_capture_never_collapses_so_every_id_stays_in_the_store():
    assert not hasattr(capture, "collapse_external_twins")


PROJECT = "/p/twins-project"


def _stored(tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    cp = _cp([_ext(A, days=3), _ext(A2, days=2), _ext(A3, days=1), _ext(B)])
    store.write_checkpoint("S", cp, project_dir=PROJECT, writer=Writer.HUMAN)
    body = store.read_latest_body(project_dir=PROJECT, route=store.Route.OWN,
                                  admit=store.Admit.ANY)
    return body["working_context"]["open_questions"]


def test_every_twin_keeps_its_id_in_the_store(tmp_checkpoint_dir, monkeypatch):
    qs = _stored(tmp_checkpoint_dir, monkeypatch)
    assert len([q for q in qs if q.get("external_state")]) == 4
    assert all(q.get("id") for q in qs)


def test_the_brief_shows_the_twins_once(tmp_checkpoint_dir, monkeypatch):
    _stored(tmp_checkpoint_dir, monkeypatch)
    text = api.render_briefing(PROJECT).text
    assert sum(1 for t in (A, A2, A3) if t in text) == 1
    assert B in text


def test_a_resolution_against_a_hidden_twin_closes_the_group(
        tmp_checkpoint_dir, monkeypatch):
    qs = _stored(tmp_checkpoint_dir, monkeypatch)
    shown = api.render_briefing(PROJECT).text
    hidden = next(q for q in qs if q["text"] in (A, A2, A3)
                  and q["text"] not in shown)
    store.append_event(hidden["id"], "resolved", project_dir=PROJECT,
                       source="cli", writer=Writer.HUMAN)
    text = api.render_briefing(PROJECT).text
    assert not any(t in text for t in (A, A2, A3))
    assert B in text


def test_any_resolved_twin_closes_the_group_even_if_it_was_the_shown_one(
        tmp_checkpoint_dir, monkeypatch):
    qs = _stored(tmp_checkpoint_dir, monkeypatch)
    shown = api.render_briefing(PROJECT).text
    first = next(q for q in qs if q["text"] in shown and q["text"] in (A, A2, A3))
    store.append_event(first["id"], "resolved", project_dir=PROJECT,
                       source="cli", writer=Writer.HUMAN)
    text = api.render_briefing(PROJECT).text
    assert not any(t in text for t in (A, A2, A3))
