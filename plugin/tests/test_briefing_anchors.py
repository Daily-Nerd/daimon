"""What the session's own statement of intent names (its HANDOFF and active
topic) is not cut for items unrelated to it: `select` ranks an item that names
the same identifier first, above the flagged tier, deterministically."""

import datetime as dt
import hashlib

import pytest

from daimon_briefing import briefing

from . import _prepared as prep
from .test_briefing_select import _annotated_b, _sel

NOW = 1_800_000_000.0
TARGET = "o-0000000de520"

# sha256 of the plain render of test_briefing_select's fixture at budgets
# None, 9728, 6000, 3000, taken on 0.77.0 before this change: with no id in
# the active topic or the baton the order must not move by one byte.
_NO_ANCHOR_GOLDEN = (
    "db32506b3ea36a4bf56358dc63483f2882a12aac606c6f7768498053b938d440")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("DAIMON_BRIEF_MAX_TOKENS", "0")
    monkeypatch.setenv("DAIMON_BRIEF_MAX_BYTES", "0")
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "0")
    monkeypatch.setenv("DAIMON_STALE_DAYS", "7")


def _iso(days):
    t = dt.datetime.fromtimestamp(NOW - days * 86400, dt.timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _item(n, text, **kw):
    return {"id": f"o-{n:012x}", "text": text, "trust": "verbatim",
            "quote": "q", "importance": 6, "first_seen": _iso(2),
            "last_verified": _iso(1), **kw}


def _flagged(n, text, **kw):
    return _item(n, text, external_state=True, carried_from="S-prev",
                 _agent_claim="agent says merged", **kw)


def _b(items, active="the active topic", section="external",
       decisions=()):
    out = {s: [] for s in briefing._ITEM_SECTIONS}
    out[section] = list(items)
    out["decisions"] = list(decisions)
    out["active_topic"] = {"text": active, "trust": "verbatim"}
    out.update(now=NOW, imported=False, import_age_days=None)
    return out


def _tight(b, cut_items=5, **kw):
    """A budget that forces about `cut_items` cuts out of an unbounded
    selection."""
    full = len(briefing.render_selection(_sel(b, None, **kw)).encode())
    return full - cut_items * 150


def _kept(sel, section="external"):
    return {i["id"] for i in sel.kept[section]}


def _rivals(k=12, text="PR #%d stacked on #168, rebase it."):
    return [_flagged(0x100 + i, text % (100 + i)) for i in range(k)]


def test_an_item_naming_the_active_topics_pr_beats_flagged_unrelated_items():
    target = _item(0xde520, "Review and merge PR #206 before the release.",
                   importance=10, external_state=True)
    b = _b([target] + _rivals(), active="PR #206 waits for the review")
    sel = _sel(b, _tight(b))
    assert sel.dropped["external"], "the fixture must force cuts"
    assert TARGET in _kept(sel)


def test_the_baton_alone_names_the_item_by_id():
    target = _item(0xde520, "Review the membership excuse fix.",
                   external_state=True)
    b = _b([target] + _rivals())
    budget = _tight(b)
    assert TARGET not in _kept(_sel(b, budget))
    sel = _sel(b, budget, handoff=f"Start with {TARGET}, then rebase.")
    assert TARGET in _kept(sel)


def test_the_baton_reaches_select_through_compose():
    target = _item(0xde520, "Review and merge PR #206.", importance=10,
                   external_state=True)
    cp = {"session_id": "S-a", "working_context": {
        "active_topic": {"text": "the active topic", "trust": "inferred"},
        "open_questions": [target] + _rivals(),
        "recent_decisions": []}, "epistemic_snapshot": {
            "strong_beliefs": [], "uncertainties": [],
            "contradictions_flagged": []}}
    plain = briefing.compose(prep.annotated_of(cp))
    body = len(plain.text.encode())
    import os
    os.environ["DAIMON_BRIEF_MAX_BYTES"] = str(body - 6 * 150)
    baton = {"note": "Merge #206 first.", "ts": "2026-11-18T03:00:00Z",
             "tier": "agent"}
    without = briefing.compose(prep.annotated_of(cp, handoff={**baton,
                                                              "note": "Rest."}))
    named = briefing.compose(prep.annotated_of(cp, handoff=baton))
    assert TARGET not in without.text
    assert TARGET in named.text


def test_an_older_decision_naming_the_topic_survives_the_decision_cap(
        monkeypatch):
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "4")
    decs = [_item(0x500 + i, f"decision {i} about the launcher.",
                  first_seen=_iso(10 - i)) for i in range(9)]
    decs[0]["text"] = "Merged PR #206 after two rounds."
    b = _b([], active="PR #206 waits", section="open_loops", decisions=decs)
    sel = _sel(b, None)
    assert decs[0]["id"] in _kept(sel, "decisions")


def test_a_stale_carried_decision_is_not_promoted_for_the_cap(monkeypatch):
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "4")
    native = [_item(0x600 + i, f"native decision {i}.", first_seen=_iso(1))
              for i in range(3)]
    stale = _item(0x700, "Merged PR #206 long ago.", importance=2,
                  carried_from="S-prev", _stale_carried_days=16.0)
    fresh = _item(0x701, "Unrelated carried decision.", importance=9,
                  carried_from="S-prev")
    b = _b([], active="PR #206 waits", section="open_loops",
           decisions=native + [stale, fresh])
    kept = _kept(_sel(b, None), "decisions")
    assert fresh["id"] in kept and stale["id"] not in kept


def test_a_stale_carried_item_is_not_promoted_by_naming_the_topic():
    stale = _item(0xde520, "Review and merge PR #206.", importance=10,
                  external_state=True, carried_from="S-prev",
                  _stale_carried_days=16.0)
    b = _b([stale] + _rivals(), active="PR #206 waits")
    sel = _sel(b, _tight(b))
    assert TARGET not in _kept(sel)


def test_among_anchored_items_the_flagged_one_goes_first():
    plain = _item(0xa1, "Plain note on PR #206.", external_state=True)
    flag = _flagged(0xa2, "Flagged note on PR #206.")
    b = _b([plain, flag] + _rivals(6), active="PR #206 waits")
    sel = _sel(b, _tight(b, 7))
    assert "o-0000000000a2" in _kept(sel)


def test_a_cut_flagged_item_is_still_counted_in_the_note():
    target = _item(0xde520, "Merge PR #206.", external_state=True)
    b = _b([target] + _rivals(), active="PR #206 waits")
    sel = _sel(b, _tight(b))
    assert "flagged item" in briefing.section_note(sel, "external")


def test_without_an_id_in_topic_or_baton_the_render_does_not_move():
    b = _annotated_b()
    h = hashlib.sha256()
    for budget in (None, 9728, 6000, 3000):
        h.update(briefing.render_selection(_sel(b, budget)).encode())
    assert h.hexdigest() == _NO_ANCHOR_GOLDEN


@pytest.mark.parametrize("text,expected", [
    ("PR #206 is green", {"#206"}),
    ("owner/repo#12 and gemini-cli#14715", set()),
    ("ask q-9cdbfa65ed4c about o-de520d4f820d",
     {"q-9cdbfa65ed4c", "o-de520d4f820d"}),
    ("see r-ac8d58e19d72-2 now", {"r-ac8d58e19d72-2"}),
    ("edit plugin/daimon_briefing/briefing/__init__.py today",
     {"plugin/daimon_briefing/briefing/__init__.py"}),
    ("edit /etc/hosts.toml and ~/x.json", set()),
    ("", set()),
])
def test_focus_of_reads_refs_ids_and_repo_paths(text, expected):
    from daimon_briefing import focus
    assert focus.of(text) == frozenset(expected)


def test_focus_is_capped_and_clipped():
    from daimon_briefing import focus
    many = " ".join(f"#{n}" for n in range(1, 60))
    assert len(focus.of(many)) == 16
    assert focus.of("x " * 5000 + "#7") == frozenset()  # past the clip


def test_hostile_input_reads_only_the_clipped_text():
    from daimon_briefing import focus
    hostile = "a/" * 2000 + "#" * 2000 + "o-" + "f" * 4000
    assert focus.of(hostile) == focus.of(hostile[:focus.MAX_TEXT])


def test_worldcheck_and_focus_share_one_pattern_object():
    from daimon_briefing import focus, worldcheck
    assert worldcheck._REF_RE is focus.REF_RE
    assert worldcheck._PATH_RE is focus.PATH_RE
