"""A lookup masks only the items it was asked for, and answers exactly what the
whole-checkpoint filter answers. `view._filter` is the one definition of
masking; `view._SUBSET_LOOKUPS = False` is the oracle that runs it whole."""

import json

import pytest

from daimon_briefing import (amendments, api, config, pending, recall, store,
                             trust, view)
from daimon_briefing.surfaces import Writer
from tests import _masking as m

LOOP = "o-0123456789ab"


def _write(sid, created, *, questions=(), decisions=(), project=m.PROJECT):
    store.write_checkpoint(sid, {
        "session_id": sid, "created": created, "author": "ada",
        "working_context": {
            "active_topic": {"text": f"topic of {sid}", "trust": "inferred"},
            "open_questions": [dict(q, trust="inferred") for q in questions],
            "recent_decisions": [dict(d, trust="inferred") for d in decisions]},
        "epistemic_snapshot": {}}, project_dir=project, writer=Writer.HUMAN)


# ---- an amendment whose loop text sits in a session file -------------------


def _aged_out_amendment(text):
    """The amended loop left the pointer window: its text is in `S-1` only."""
    _write("S-1", "2026-08-01T00:00:00Z",
           questions=[{"id": LOOP, "text": text}])
    for n in (2, 3, 4):
        _write(f"S-{n}", f"2026-08-0{n}T00:00:00Z")
    recall.rebuild()
    aid = amendments.propose(item_id=LOOP, change="progressed",
                             evidence="shipped the first half",
                             channel="cli-agent", project_dir=m.PROJECT)
    amendments.verify(aid, role="assistant", project_dir=m.PROJECT)


def _amendment_rows():
    return [r for r in pending.queue(project_dir=m.PROJECT)["rows"]
            if r["kind"] == "amendment"]


@pytest.mark.parametrize("text, mask", [
    (m.FORGOTTEN, lambda: m.forget()),
    (m.QUARANTINED, lambda: m.quarantine(m.QUARANTINED, kind="question")),
])
def test_loop_text_read_from_a_session_file_is_masked(
        tmp_checkpoint_dir, text, mask):
    _aged_out_amendment(text)
    latest = config.checkpoint_dir() / m.SLUG / "latest.json"
    assert LOOP not in latest.read_text()
    assert "SECRET" in json.dumps(_amendment_rows())      # not masked yet
    mask()
    rows = _amendment_rows()
    assert rows and "SECRET" not in json.dumps(rows)


# ---- the differential harness ----------------------------------------------

DIRTY_AUTHOR = "ada\x1b[2J\nroot"
PADDED = "r-padded000001 "            # stored with stray whitespace
CONTROL = "r-con\x07trol00001"        # stored with a control character


def _edit(sid, change):
    """Apply `change` to the session file and every pointer copy of `sid`, the
    way a hand edit or a foreign writer leaves them."""
    paths = [config.checkpoint_dir() / f"{sid}.json",
             *sorted((config.checkpoint_dir() / m.SLUG).glob("*.json"))]
    for path in paths:
        body = json.loads(path.read_text())
        if body.get("session_id") == sid:
            change(body)
            path.write_text(json.dumps(body))


def _item(item_id, text, **extra):
    return {"id": item_id, "text": text, "trust": "inferred", **extra}


def _corpus():
    """Returns the ids to ask for. Window is S-6, S-5, S-4."""
    every = _item("r-everywhere01", "adopt the strangler pattern")
    _write("S-1", "2026-08-01T00:00:00Z",
           questions=[{"id": "o-agedout00001", "text": "who owns the rollout"},
                      {"id": "o-gonefile0001", "text": "held by no later file"}],
           decisions=[every])
    for n in (2, 3):
        _write(f"S-{n}", f"2026-08-0{n}T00:00:00Z", decisions=[every])
    _write("S-4", "2026-08-04T00:00:00Z", decisions=[every])
    _write("S-5", "2026-08-05T00:00:00Z", decisions=[every])
    _write("S-6", "2026-08-06T00:00:00Z", decisions=[every])

    def dirty(body):
        body["author"] = DIRTY_AUTHOR
        body["project_name"] = "name\nwith a break"
        body["git_branch"] = "main\x1b[31m"
        decisions = body["working_context"]["recent_decisions"]
        decisions += [_item(PADDED, "padded id decision"),
                      _item(CONTROL, "control id decision"),
                      _item("r-multiline001", "line one\nline two",
                            quote="a\nquote")]

    _edit("S-6", dirty)
    _edit("S-1", dirty)

    def twice(body):
        # one id held twice in one file: a withheld copy and a visible one
        context = body["working_context"]
        context["open_questions"] = [_item("o-twice0000001", m.QUARANTINED)]
        context["recent_decisions"].append(
            _item("o-twice0000001", "the visible copy"))
        context["recent_decisions"] += [
            _item("r-forgotten001", m.FORGOTTEN),
            _item("r-quarantine01", m.QUARANTINED)]

    _edit("S-6", twice)
    _edit("S-1", twice)

    def same_stamp(text):
        def change(body):
            body["created"] = "2026-08-07T00:00:00Z"
            body["working_context"]["recent_decisions"].append(
                _item("r-samecreated1", text))
        return change

    _edit("S-5", same_stamp("the later generation"))
    _edit("S-4", same_stamp("the earlier generation"))
    recall.rebuild()
    (config.checkpoint_dir() / "S-1.json").unlink()      # index-only rows

    # a loop that lives only in an `opened` events row
    waiting = api.open_loop(m.PROJECT, "a loop nobody serialized yet").loop_id
    m.forget()
    m.quarantine(m.QUARANTINED, kind="decision")
    trust.propose(text=m.QUARANTINED, kind="question", reason="r",
                  evidence=["issue:1"], channel="cli-tty",
                  project_dir=m.PROJECT)
    return ["r-everywhere01", "o-agedout00001", "o-gonefile0001",
            "r-padded000001", PADDED, "r-control00001", CONTROL,
            "r-multiline001", "o-twice0000001", "r-forgotten001",
            "r-quarantine01", "r-samecreated1", waiting, "o-absent000001"]


def _both_ways(monkeypatch, ids):
    subset = view.lookup_many(m.PROJECT, ids)
    monkeypatch.setattr(view, "_SUBSET_LOOKUPS", False, raising=False)
    whole = view.lookup_many(m.PROJECT, ids)
    monkeypatch.undo()
    return subset, whole


def test_lookup_answers_match_the_whole_checkpoint_filter(
        tmp_checkpoint_dir, monkeypatch):
    ids = _corpus()
    subset, whole = _both_ways(monkeypatch, ids)
    assert list(subset) == list(whole) == ids
    for item_id in ids:
        assert subset[item_id] == whole[item_id], item_id
        assert repr(subset[item_id]) == repr(whole[item_id]), item_id
    # the corpus reaches what it claims to reach
    kinds = {type(answer).__name__ for answer in whole.values()}
    assert kinds == {"Found", "Withheld", "Absent"}
    sources = {a.source for a in whole.values() if isinstance(a, view.Found)}
    assert sources == {"pointer", "index", "pending"}
    assert whole["r-samecreated1"].item["text"] == "the later generation"
    assert whole["o-twice0000001"].item["text"] == "the visible copy"
    assert whole["r-padded000001"].item["id"] == "r-padded000001"
    # the exact stored spelling matches no checkpoint copy, only its index row
    assert whole[PADDED].source == "index"
    assert "\x1b" not in whole["r-everywhere01"].meta.author
    assert whole["r-forgotten001"].reason == "forgotten"
    assert whole["r-quarantine01"].reason == "quarantine"


def test_lookups_match_when_only_session_files_hold_the_ids(
        tmp_checkpoint_dir, monkeypatch):
    """The session tier: nothing the asked ids need is left in the window."""
    ids = _corpus()
    for path in (config.checkpoint_dir() / m.SLUG).glob("prev-*.json"):
        path.unlink()
    (config.checkpoint_dir() / m.SLUG / "latest.json").write_text("{torn")
    subset, whole = _both_ways(monkeypatch, ids)
    assert subset == whole and repr(subset) == repr(whole)
    assert "session" in {a.source for a in whole.values()
                         if isinstance(a, view.Found)}
