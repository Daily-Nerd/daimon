"""Edges of the opened-loop paths: what a malformed row, a legacy row, a bucket
refusal, a refused text and a close with open steps each do."""
import json

import pytest

from daimon_briefing import api, cli, identity, store, view
from daimon_briefing.serialize import capture
from daimon_briefing.surfaces import Writer

PROJECT = "/p/open-loop-edges"
TEXT = "wire the retry logic into the uploader module"


def _seed():
    cp = {"session_id": "S0",
          "working_context": {"active_topic": "t", "recent_decisions": [],
                              "open_questions": [
                                  {"text": "seed", "trust": "inferred"}]},
          "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []}}
    assert store.write_checkpoint("S0", capture.carry_forward(cp, PROJECT),
                                  project_dir=PROJECT, admit=True,
                                  writer=Writer.ADMISSION)


def _raw_row(**fields):
    base = {"item_ref": "opened:o-0123456789ab", "status": "open",
            "kind": "opened"}
    base.update(fields)
    ref = base.pop("item_ref")
    assert store.append_event(
        ref, base.pop("status"), kind=base.pop("kind"),
        item_text=base.pop("item_text", ""), project_dir=PROJECT,
        source="agent", writer=Writer.HUMAN, extra=base)


def _pending():
    path = store._events_path(store._resolved(PROJECT))
    return store.pending_opens(store.jsonl_rows(path))


@pytest.mark.parametrize("fields", [
    {"item_text": TEXT},                                    # no loop_id
    {"item_text": TEXT, "loop_id": "o-0123456789ab",
     "item_ref": "opened:o-ffffffffffff"},                  # ref names another
    {"item_text": "   ", "loop_id": "o-0123456789ab"},     # no text
])
def test_a_malformed_opened_row_is_never_a_pending_loop(tmp_checkpoint_dir,
                                                        fields):
    _raw_row(**fields)
    assert _pending() == []


def test_the_recency_key_is_the_order_then_the_second_then_nothing():
    assert store.order_ns("not a row") == 0
    assert store.order_ns({"order": 7, "ts": "2026-12-01T00:00:00Z"}) == 7
    legacy = store.order_ns({"ts": "2026-12-01T00:00:00Z"})
    assert legacy == int(store._created_epoch("2026-12-01T00:00:00Z")) * 10**9
    assert store.order_ns({"order": "junk",
                           "ts": "2026-12-01T00:00:00Z"}) == legacy
    assert store.order_ns({"order": "junk"}) == 0


def test_a_project_with_no_checkpoint_merges_nothing(tmp_checkpoint_dir):
    assert view.with_pending(PROJECT, None) is None


def test_lookup_answers_only_the_ids_asked_for(tmp_checkpoint_dir):
    _seed()
    one = api.open_loop(PROJECT, TEXT)
    two = api.open_loop(PROJECT, "a second step nobody asked about")
    got = view.lookup_many(PROJECT, [one.loop_id])
    assert list(got) == [one.loop_id]
    assert got[one.loop_id].item["text"] == TEXT
    assert two.loop_id not in got


def test_a_bucket_refusal_in_absorption_still_stops_the_write(
        tmp_checkpoint_dir, monkeypatch):
    """Only a defect is absorbed: a disagreement about which bucket a write
    belongs to is let through, as it is everywhere else."""
    _seed()

    def refuse(*a, **k):
        raise identity.BucketMismatch("moved")
    monkeypatch.setattr(capture, "_absorb_opened", refuse)
    with pytest.raises(identity.BucketMismatch):
        capture.carry_forward({"session_id": "S1"}, PROJECT)


# ---- the CLI ---------------------------------------------------------------

def _loops_add(capsys, monkeypatch, *argv):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    rc = cli.main(["loops", "add", *argv, "--by", "agent"])
    out = capsys.readouterr()
    return rc, out.out, out.err


def test_loops_add_says_opened_then_already_open(tmp_checkpoint_dir,
                                                 monkeypatch, capsys):
    rc, out, _ = _loops_add(capsys, monkeypatch, TEXT)
    assert rc == 0 and out.startswith("opened o-")
    rc, out, _ = _loops_add(capsys, monkeypatch, TEXT)
    assert rc == 0 and "already open" in out


def test_loops_add_refuses_a_bad_text_with_exit_1(tmp_checkpoint_dir,
                                                  monkeypatch, capsys):
    rc, out, err = _loops_add(capsys, monkeypatch, "x" * 501)
    assert rc == 1 and out == "" and "500" in err


def test_loops_add_json_carries_the_parent(tmp_checkpoint_dir, monkeypatch,
                                           capsys):
    _seed()
    parent = api.open_loop(PROJECT, "the parent step")
    rc, out, _ = _loops_add(capsys, monkeypatch, TEXT, "--json", "--parent",
                            parent.loop_id)
    assert rc == 0
    assert json.loads(out)["parent"] == parent.loop_id


def test_loops_add_refuses_a_bad_parent(tmp_checkpoint_dir, monkeypatch,
                                        capsys):
    _seed()
    rc, _, err = _loops_add(capsys, monkeypatch, TEXT, "--parent",
                            "o-0123456789ab")
    assert rc == 1 and "not a live loop" in err


# ---- resolve --json with and without open steps ----------------------------

def _resolve_json(capsys, monkeypatch, loop_id):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    assert cli.main(["resolve", loop_id, "--by", "agent", "--evidence",
                     "done", "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def test_resolve_json_lists_the_open_steps_under_the_loop(
        tmp_checkpoint_dir, monkeypatch, capsys):
    _seed()
    parent = api.open_loop(PROJECT, "the parent step")
    child = api.open_loop(PROJECT, TEXT, parent=parent.loop_id)
    out = _resolve_json(capsys, monkeypatch, parent.loop_id)
    assert [c["loop_id"] for c in out["open_children"]] == [child.loop_id]


def test_resolve_json_has_no_children_key_without_steps(
        tmp_checkpoint_dir, monkeypatch, capsys):
    _seed()
    lone = api.open_loop(PROJECT, TEXT)
    assert "open_children" not in _resolve_json(capsys, monkeypatch,
                                                lone.loop_id)

