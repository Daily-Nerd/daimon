"""The optional `parent` of an opened loop (S2): validated once at entry,
stored on the opened row only, rendered before the handle, and `request done`
and `resolve` warn about open children without ever refusing."""
import json
import re

import pytest

from daimon_briefing import api, cli, jsonl, loops, requests, store
from daimon_briefing.serialize import capture
from daimon_briefing.surfaces import Writer

PROJECT = "/p/loop-parent"
SENDER = "/p/loop-parent-sender"
TEXT = "wire the retry logic into the uploader module"
HANDLE = re.compile(r"\[([a-z]-[0-9a-f]{6,40})\]")


def _seed_checkpoint(natives=("seed question",)):
    cp = {"session_id": "S0",
          "working_context": {
              "active_topic": "t", "recent_decisions": [],
              "open_questions": [{"text": t, "trust": "inferred"}
                                 for t in natives]},
          "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []}}
    cp = capture.carry_forward(cp, PROJECT)
    assert store.write_checkpoint("S0", cp, project_dir=PROJECT, admit=True,
                                  writer=Writer.ADMISSION)


def _owed():
    """A request PROJECT accepted and still owes."""
    store.write_checkpoint("S-s", {
        "session_id": "S-s", "created": "2026-08-01T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": "x", "trust": "inferred"}]}, "epistemic_snapshot": {}},
        project_dir=SENDER, writer=Writer.HUMAN)
    q = requests.open_request(
        to=store.project_slug(PROJECT), ask="port the model", why="needed",
        channel="cli-agent", project_dir=SENDER)
    requests.accept(q, channel="cli-tty", project_dir=PROJECT)
    return q


def _events():
    return jsonl.read(store._events_path(store._resolved(PROJECT))).rows


def _opened_rows():
    return [r for r in _events() if r.get("kind") == "opened"]


def _open(text=TEXT, **kw):
    return api.open_loop(PROJECT, text, **kw)


def _brief(capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    assert cli.main(["brief"]) == 0
    return capsys.readouterr().out


# ---- validation at entry ----------------------------------------------------

def test_an_owed_request_is_a_parent_and_lands_on_the_row_only(
        tmp_checkpoint_dir):
    _seed_checkpoint()
    q = _owed()
    opened = _open(parent=q)
    [row] = _opened_rows()
    assert row["parent"] == q and row["loop_id"] == opened.loop_id
    # no checkpoint field, no format change: absorb it and look
    cp = {"session_id": "S1", "working_context": {
        "active_topic": "t", "open_questions": [], "recent_decisions": []},
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []}}
    cp = capture.carry_forward(cp, PROJECT)
    store.write_checkpoint("S1", cp, project_dir=PROJECT, admit=True,
                           writer=Writer.ADMISSION)
    body = store.read_latest_body(PROJECT, route=store.Route.OWN,
                                  admit=store.Admit.ANY)
    [mine] = [i for i in body["working_context"]["open_questions"]
              if i["text"] == TEXT]
    assert "parent" not in mine


def test_a_live_loop_is_a_parent_checkpointed_or_pending(tmp_checkpoint_dir):
    _seed_checkpoint(["a question already in the checkpoint"])
    held = store.read_latest_body(
        PROJECT, route=store.Route.OWN, admit=store.Admit.ANY)[
        "working_context"]["open_questions"][0]["id"]
    first = _open("first step", parent=held)
    second = _open("second step", parent=first.loop_id)
    rows = {r["loop_id"]: r["parent"] for r in _opened_rows()}
    assert rows == {first.loop_id: held, second.loop_id: first.loop_id}


@pytest.mark.parametrize("parent", [
    "q-0123456789ab",          # unknown request
    "o-0123456789ab",          # unknown loop
    "x-0123456789ab", "q-12", "o-", "not an id", "q-0123456789ab extra"])
def test_an_unknown_or_malformed_parent_is_refused(tmp_checkpoint_dir, parent):
    _seed_checkpoint()
    with pytest.raises(loops.LoopParentRefused):
        _open(parent=parent)
    assert _opened_rows() == []


def test_a_request_that_is_not_owed_is_refused(tmp_checkpoint_dir):
    _seed_checkpoint()
    q = _owed()
    requests.done(q, channel="cli-tty", evidence="shipped",
                  project_dir=PROJECT)
    with pytest.raises(loops.LoopParentRefused):
        _open(parent=q)
    assert _opened_rows() == []


def test_a_request_owed_by_another_project_is_refused(tmp_checkpoint_dir):
    _seed_checkpoint()
    _owed()
    other = "/p/loop-parent-other"
    store.write_checkpoint("S-o", {
        "session_id": "S-o", "created": "2026-08-01T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": "x", "trust": "inferred"}]}, "epistemic_snapshot": {}},
        project_dir=other, writer=Writer.HUMAN)
    foreign = requests.open_request(
        to=store.project_slug(other), ask="their work", why="needed",
        channel="cli-agent", project_dir=SENDER)
    requests.accept(foreign, channel="cli-tty", project_dir=other)
    with pytest.raises(loops.LoopParentRefused):
        _open(parent=foreign)


def test_a_resolved_loop_is_not_a_parent(tmp_checkpoint_dir, monkeypatch):
    _seed_checkpoint()
    dead = _open("finished step")
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)
    assert cli.main(["resolve", dead.loop_id, "--project", PROJECT]) == 0
    with pytest.raises(loops.LoopParentRefused):
        _open(parent=dead.loop_id)


def test_a_repeat_with_a_parent_writes_no_second_row(tmp_checkpoint_dir):
    _seed_checkpoint()
    q = _owed()
    _open(parent=q)
    assert _open(parent=q).already_open is True
    assert len(_opened_rows()) == 1


# ---- the briefing line -------------------------------------------------------

def test_the_parent_renders_before_the_handle_and_never_bracketed(
        tmp_checkpoint_dir, monkeypatch, capsys):
    _seed_checkpoint()
    q = _owed()
    opened = _open(parent=q)
    out = _brief(capsys, monkeypatch)
    [line] = [ln for ln in out.splitlines() if TEXT in ln]
    assert f"(step of {q})" in line
    assert line.index(f"(step of {q})") < line.index(f"[{opened.loop_id}]")
    # a sibling host takes the LAST bracketed id of a line as the item's own
    assert HANDLE.findall(line)[-1] == opened.loop_id
    assert f"[{q}]" not in line


def test_a_loop_parented_on_a_loop_keeps_its_own_handle_last(
        tmp_checkpoint_dir, monkeypatch, capsys):
    _seed_checkpoint()
    parent = _open("the parent loop")
    child = _open("the child loop", parent=parent.loop_id)
    out = _brief(capsys, monkeypatch)
    [line] = [ln for ln in out.splitlines() if "the child loop" in ln]
    assert f"(step of {parent.loop_id})" in line
    assert HANDLE.findall(line)[-1] == child.loop_id


def test_the_parent_survives_absorption(tmp_checkpoint_dir, monkeypatch,
                                        capsys):
    _seed_checkpoint()
    q = _owed()
    _open(parent=q)
    _seed_checkpoint(["an unrelated native"])
    assert f"(step of {q})" in _brief(capsys, monkeypatch)


# ---- done and resolve warn, never refuse -------------------------------------

def test_request_done_warns_about_open_steps_and_still_writes(
        tmp_checkpoint_dir, monkeypatch, capsys):
    _seed_checkpoint()
    q = _owed()
    step = _open(parent=q)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    assert cli.main(["request", "done", q, "--evidence", "shipped",
                     "--by", "agent"]) == 0
    out = capsys.readouterr().out
    assert f"open steps under {q}" in out
    assert step.loop_id in out and TEXT in out
    assert requests.recipient_join(project_dir=PROJECT)[q].get("done_claimed")


def test_request_done_json_carries_open_children(tmp_checkpoint_dir,
                                                 monkeypatch, capsys):
    _seed_checkpoint()
    q = _owed()
    step = _open(parent=q)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    assert cli.main(["request", "done", q, "--evidence", "shipped",
                     "--by", "agent", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert [c["loop_id"] for c in out["open_children"]] == [step.loop_id]


def test_request_done_without_steps_says_nothing_extra(
        tmp_checkpoint_dir, monkeypatch, capsys):
    _seed_checkpoint()
    q = _owed()
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    assert cli.main(["request", "done", q, "--evidence", "shipped",
                     "--by", "agent", "--json"]) == 0
    assert "open_children" not in json.loads(capsys.readouterr().out)


def test_a_resolved_step_is_not_an_open_child(tmp_checkpoint_dir,
                                              monkeypatch, capsys):
    _seed_checkpoint()
    q = _owed()
    step = _open(parent=q)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)
    assert cli.main(["resolve", step.loop_id, "--project", PROJECT]) == 0
    capsys.readouterr()
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    assert cli.main(["request", "done", q, "--evidence", "shipped",
                     "--by", "agent"]) == 0
    assert "open steps" not in capsys.readouterr().out


def test_resolving_a_parent_loop_warns_about_open_children(
        tmp_checkpoint_dir, monkeypatch, capsys):
    _seed_checkpoint()
    parent = _open("the parent loop")
    child = _open("the child loop", parent=parent.loop_id)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)
    assert cli.main(["resolve", parent.loop_id, "--project", PROJECT]) == 0
    out = capsys.readouterr().out
    assert f"open steps under {parent.loop_id}" in out
    assert child.loop_id in out
    assert store.is_resolved(
        store.resolutions(project_dir=PROJECT).get(parent.loop_id))
