"""A lookup masks only the items it was asked for, and answers exactly what the
whole-checkpoint filter answers. `view._filter` is the one definition of
masking; `view._SUBSET_LOOKUPS = False` is the oracle that runs it whole."""

import copy
import dataclasses
import json
import random

import pytest

from daimon_briefing import (amendments, api, config, display, normalize,
                             pending, recall, schema, store, trust, view)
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


# ---- the property: the subset filter is the whole filter, restricted --------

_IDS = ["r-aaaaaaaaaaaa", "o-bbbbbbbbbbbb", PADDED, "r-padded000001", CONTROL,
        "r-control00001", "x\ny", "x y", 5, "5", 0, "", None]
_TEXTS = [m.VISIBLE, m.FORGOTTEN, m.QUARANTINED, "two\nlines\x1b[2J", "", None]
_ENVELOPE = ["session_id", "created", "author", "project_name", "git_branch",
             "unknown_key"]


def _random_item(rng, tag):
    item = {"text": rng.choice(_TEXTS), "origin_session": tag,
            "extra": [rng.choice(_TEXTS)]}
    item_id = rng.choice(_IDS)
    if item_id is not None:
        item["id"] = item_id
    if rng.random() < 0.3:
        item["quote"] = rng.choice(_TEXTS)
    return item


def _random_doc(rng):
    doc = {name: rng.choice(_TEXTS) for name in _ENVELOPE
           if rng.random() < 0.7}
    doc["nested_envelope"] = {"list": [rng.choice(_TEXTS), {"k": "a\nb"}]}
    tag = 0
    for field in schema.ITEM_FIELDS:
        block = doc.setdefault(field.section, {"block_note": "a\nnote\x07"})
        if rng.random() < 0.15:
            block[field.key] = rng.choice(["torn\x1b", 7, None])
            continue
        if field.singleton:
            tag += 1
            block[field.key] = _random_item(rng, f"t{tag}")
            continue
        entries = []
        for _ in range(rng.randrange(5)):
            tag += 1
            entries.append(_random_item(rng, f"t{tag}") if rng.random() < 0.9
                           else rng.choice(_TEXTS[:3]))
        block[field.key] = entries
    return doc


def _asked(item, only):
    """An id matches a lookup as it is stored (a withheld copy names it so) or
    as a reader's copy spells it (a visible copy is matched after cleaning)."""
    if not isinstance(item, dict):
        return False
    raw = item.get("id")
    return bool((isinstance(raw, str) and display.one_line(raw) in only)
                or (raw and str(raw) in only))


def _restrict(doc, whole, only):
    """What the whole-checkpoint result says about the asked items of `doc`."""
    copy_, withheld, _suppressed = whole
    tags = {item["origin_session"]
            for _field, item in schema.iter_items(doc) if _asked(item, only)}
    expected = json.loads(json.dumps(copy_))
    for field, value in schema.iter_fields(expected):
        block = expected[field.section]
        if field.singleton:
            if isinstance(value, dict) and value["origin_session"] not in tags:
                del block[field.key]
        elif isinstance(value, list):
            block[field.key] = [i for i in value if isinstance(i, dict)
                                and i["origin_session"] in tags]
    return expected, tuple(v for v in withheld
                           if v.receipt
                           and v.receipt["origin_session"] in tags)


@pytest.mark.parametrize("closed", [False, True])
def test_the_subset_filter_is_the_whole_filter_restricted(closed):
    key = normalize.content_key
    snap = dataclasses.replace(
        view.Snapshot.empty(), closed=closed,
        forgotten=frozenset({key(m.FORGOTTEN)}),
        forgotten_ids=frozenset({"o-bbbbbbbbbbbb", "5"}),
        quarantined=frozenset({("decision", key(m.QUARANTINED)),
                               ("question", key(m.QUARANTINED))}),
        quarantine_ids={("decision", key(m.QUARANTINED)): "q-1"})
    rng = random.Random(1676)
    asked_any = withheld_any = 0
    for _ in range(400):
        doc = _random_doc(rng)
        before = json.dumps(doc)
        only = frozenset(str(i) for i in rng.sample(
            [i for i in _IDS if i], rng.randrange(1, 6)))
        got_copy, got_withheld, got_suppressed = view._filter(
            doc, snap, False, only=only)
        expected, expected_withheld = _restrict(
            doc, view._filter(doc, snap, False), only)
        assert json.dumps(got_copy) == json.dumps(expected), only
        assert got_withheld == expected_withheld, only
        assert got_suppressed == 0
        assert json.dumps(doc) == before            # the input is not touched
        asked_any += sum(1 for _f, i in schema.iter_items(got_copy))
        withheld_any += len(got_withheld)
    assert withheld_any and (asked_any or closed)


def test_a_subset_cannot_be_asked_for_with_live_only():
    """Twin collapse and closed loops are judged over siblings."""
    with pytest.raises(ValueError):
        view._filter({}, view.Snapshot.empty(), True, only=frozenset({"o-1"}))


# ---- cost: nothing else is copied or classified ----------------------------


def test_the_queue_copies_and_classifies_only_the_loops_it_asks_for(
        tmp_checkpoint_dir, monkeypatch):
    bystanders = [{"id": f"r-bystander{n:03d}", "text": f"bystander {n}"}
                  for n in range(8)]
    _write("S-1", "2026-08-01T00:00:00Z",
           questions=[{"id": LOOP, "text": "the amended loop"}],
           decisions=bystanders)
    for n in (2, 3, 4):
        _write(f"S-{n}", f"2026-08-0{n}T00:00:00Z", decisions=bystanders)
    recall.rebuild()
    aid = amendments.propose(item_id=LOOP, change="progressed",
                             evidence="half done", channel="cli-agent",
                             project_dir=m.PROJECT)
    amendments.verify(aid, role="assistant", project_dir=m.PROJECT)

    classified, copied = [], []
    real_classify, real_deepcopy = view.classify, copy.deepcopy

    def classify(field, item, snap):
        classified.append(item)
        return real_classify(field, item, snap)

    def deepcopy(value, *args, **kwargs):
        if isinstance(value, dict):
            copied.append(value.get("id"))
        return real_deepcopy(value, *args, **kwargs)

    monkeypatch.setattr(view, "classify", classify)
    monkeypatch.setattr(copy, "deepcopy", deepcopy)
    rows = _amendment_rows()
    assert "the amended loop" in json.dumps(rows)
    assert classified and {i.get("id") for i in classified} == {LOOP}
    assert not [i for i in copied if str(i).startswith("r-bystander")]


def test_without_only_every_item_of_the_body_is_there(tmp_checkpoint_dir):
    """`pointers` and `open_sessions` hand out whole checkpoints unless a
    caller names ids."""
    decisions = [{"id": f"r-whole{n:07d}", "text": f"decision {n}"}
                 for n in range(3)]
    _write("S-1", "2026-08-01T00:00:00Z", decisions=decisions)
    one = frozenset({"r-whole0000001"})
    for whole, narrowed in (
            (view.pointers(m.PROJECT)[0].opened,
             view.pointers(m.PROJECT, only=one)[0].opened),
            (view.open_sessions(m.PROJECT, ["S-1"], live=False)["S-1"],
             view.open_sessions(m.PROJECT, ["S-1"], live=False,
                                only=one)["S-1"])):
        ids = [i.get("id") for _f, i in schema.iter_items(whole.checkpoint)]
        assert [d["id"] for d in decisions] == [i for i in ids if i
                                                and i.startswith("r-")]
        assert [i["id"] for _f, i in schema.iter_items(narrowed.checkpoint)
                ] == ["r-whole0000001"]
