"""`api.loops` (#1501): the owed loops of a project with a state derived at
read, never stored; and the `blocked_by` link row that feeds it."""
import pytest

from daimon_briefing import api, cli, clock, jsonl, loops, requests, store
from daimon_briefing.serialize import capture
from daimon_briefing.surfaces import Writer

pytestmark = pytest.mark.usefixtures("attended")

PROJECT = "/p/api-loops"
SENDER = "/p/api-loops-sender"
TEXT = "wire the retry logic into the uploader module"
OTHER = "rotate the signing keys before the audit window"


def _write(natives=(), sid="S1", carry=True, created=None):
    cp = {"session_id": sid,
          "working_context": {
              "active_topic": "t", "recent_decisions": [],
              "open_questions": [{"text": t, "trust": "inferred"}
                                 for t in natives]},
          "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []}}
    if created:
        cp["created"] = created
    if carry:
        cp = capture.carry_forward(cp, PROJECT)
    assert store.write_checkpoint(sid, cp, project_dir=PROJECT, admit=True,
                                  writer=Writer.ADMISSION)


def _open(text=TEXT, **kw):
    return api.open_loop(PROJECT, text, **kw)


def _states():
    return {r.loop_id: r.state for r in api.loops(PROJECT)}


def _tty(monkeypatch):
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)


def _events_path():
    return store._events_path(store._resolved(PROJECT))


def _owed_request():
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


def _hand_link(loop_id, blocked_by):
    """A link row as a hand-edited ledger could hold it."""
    store.write_event(store.loop_link_ref(loop_id), "set",
                      kind=store.LOOP_LINK_KIND, project_dir=PROJECT,
                      source="agent", writer=Writer.HUMAN,
                      extra={"loop_id": loop_id, "blocked_by": blocked_by,
                             "order": clock.now_ns()})


def test_an_opened_loop_reads_ready_with_closed_fields(tmp_checkpoint_dir):
    _write(["seed"], sid="S0")
    opened = _open()
    [row] = api.loops(PROJECT)
    assert (row.loop_id, row.state, row.text) == (opened.loop_id, "ready", TEXT)
    assert row.blocked_by == () and row.parent is None
    assert row.opened_at and row.closed_at is None
    assert row.opened_tier == "agent"


def test_an_agent_resolve_is_claimed_and_a_human_one_is_done(
        tmp_checkpoint_dir, monkeypatch):
    _write(["seed"], sid="S0")
    a, b = _open(), _open(OTHER)
    assert cli.main(["resolve", a.loop_id, "--by", "agent", "--evidence",
                     "it is done", "--project", PROJECT]) == 0
    _tty(monkeypatch)
    assert cli.main(["resolve", b.loop_id, "--project", PROJECT]) == 0
    assert _states() == {a.loop_id: "claimed", b.loop_id: "done"}
    done = [r for r in api.loops(PROJECT) if r.loop_id == b.loop_id][0]
    assert done.closed_at


def test_a_loop_lost_from_the_chain_reads_dropped_with_its_text(
        tmp_checkpoint_dir):
    _write(["seed"], sid="S0")
    opened = _open()
    # a checkpoint written without carry, as before this change did
    import time
    later = store.datetime.fromtimestamp(
        time.time() + 86400, store.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _write(["something else"], sid="S1", carry=False, created=later)
    [row] = [r for r in api.loops(PROJECT) if r.loop_id == opened.loop_id]
    assert row.state == "dropped" and row.text == TEXT


def test_a_blocker_request_releases_at_done_not_at_accepted(
        tmp_checkpoint_dir):
    _write(["seed"], sid="S0")
    q = _owed_request()
    opened = _open(blocked_by=[q])
    [row] = api.loops(PROJECT)
    assert row.state == "blocked"
    assert [(b.id, b.kind, b.state) for b in row.blocked_by] == [
        (q, "request", "accepted")]
    requests.done(q, channel="cli-tty", evidence="shipped", project_dir=PROJECT)
    [row] = api.loops(PROJECT)
    assert row.loop_id == opened.loop_id and row.state == "ready"
    assert row.blocked_by[0].state == "done"


def test_a_loop_blocker_releases_when_that_loop_closes(
        tmp_checkpoint_dir, monkeypatch):
    _write(["seed"], sid="S0")
    first = _open()
    second = _open(OTHER, blocked_by=[first.loop_id])
    assert _states() == {first.loop_id: "ready", second.loop_id: "blocked"}
    _tty(monkeypatch)
    assert cli.main(["resolve", first.loop_id, "--project", PROJECT]) == 0
    assert _states() == {first.loop_id: "done", second.loop_id: "ready"}


def test_a_blocker_added_later_is_one_link_row_and_can_be_cleared(
        tmp_checkpoint_dir):
    _write(["seed"], sid="S0")
    first, second = _open(), _open(OTHER)
    api.block_loop(PROJECT, second.loop_id, [first.loop_id])
    assert _states()[second.loop_id] == "blocked"
    api.block_loop(PROJECT, second.loop_id, [])
    assert _states()[second.loop_id] == "ready"


def test_an_unresolvable_referent_blocks_never_readies(tmp_checkpoint_dir):
    _write(["seed"], sid="S0")
    opened = _open()
    _hand_link(opened.loop_id, ["q-0123456789ab"])
    [row] = api.loops(PROJECT)
    assert row.state == "blocked"
    assert row.blocked_by[0].state == "unresolvable"


def test_a_cycle_in_a_hand_edited_ledger_reads_cycle(tmp_checkpoint_dir):
    _write(["seed"], sid="S0")
    a, b = _open(), _open(OTHER)
    _hand_link(a.loop_id, [b.loop_id])
    _hand_link(b.loop_id, [a.loop_id])
    assert _states() == {a.loop_id: "cycle", b.loop_id: "cycle"}


@pytest.mark.parametrize("bad", ["", "nonsense", "q-0123456789ab",
                                 "o-0123456789ab", "x-0123456789ab"])
def test_the_door_refuses_an_unknown_or_malformed_blocker(
        tmp_checkpoint_dir, bad):
    _write(["seed"], sid="S0")
    with pytest.raises(loops.LoopBlockerRefused):
        _open(blocked_by=[bad])
    assert api.loops(PROJECT) == ()


def test_the_door_refuses_a_cycle_and_a_self_block(tmp_checkpoint_dir):
    _write(["seed"], sid="S0")
    a = _open()
    b = _open(OTHER, blocked_by=[a.loop_id])
    with pytest.raises(loops.LoopBlockerRefused):
        api.block_loop(PROJECT, a.loop_id, [b.loop_id])
    with pytest.raises(loops.LoopBlockerRefused):
        api.block_loop(PROJECT, a.loop_id, [a.loop_id])
    with pytest.raises(loops.LoopBlockerRefused):
        api.block_loop(PROJECT, "o-ffffffffffff", [a.loop_id])


def test_the_link_row_resolves_nothing_for_an_old_reader(tmp_checkpoint_dir):
    _write(["seed"], sid="S0")
    a, b = _open(), _open(OTHER)
    api.block_loop(PROJECT, b.loop_id, [a.loop_id])
    rows = jsonl.read(_events_path()).rows
    link = [r for r in rows if r.get("kind") == store.LOOP_LINK_KIND]
    assert len(link) == 1 and link[0]["source"] == "agent"
    assert link[0]["item_ref"] == store.loop_link_ref(b.loop_id)
    blind = store.fold_resolutions([{**r, "kind": None} for r in link])
    assert set(blind) == {store.loop_link_ref(b.loop_id)}
    assert store.fold_resolutions(rows) == {}


def test_a_forgotten_loop_is_not_listed(tmp_checkpoint_dir, monkeypatch):
    _write(["seed"], sid="S0")
    opened = _open()
    _open(OTHER)
    _tty(monkeypatch)
    assert cli.main(["forget", opened.loop_id, "--project", PROJECT]) == 0
    assert opened.loop_id not in _states()


def test_another_projects_loops_are_never_listed(tmp_checkpoint_dir):
    _write(["seed"], sid="S0")
    mine = _open()
    other = "/p/api-loops-other"
    api.open_loop(other, "an unrelated owed thing for someone else")
    assert set(_states()) == {mine.loop_id}
    assert [r.text for r in api.loops(other)] == [
        "an unrelated owed thing for someone else"]


def test_a_project_with_no_loops_reads_empty(tmp_checkpoint_dir):
    assert api.loops(PROJECT) == ()


def test_the_cli_takes_blocked_by_and_refuses_an_unknown_one(
        tmp_checkpoint_dir, capsys):
    _write(["seed"], sid="S0")
    first = _open()
    assert cli.main(["loops", "add", OTHER, "--by", "agent",
                     "--blocked-by", first.loop_id, "--project", PROJECT]) == 0
    capsys.readouterr()
    assert sorted(r.state for r in api.loops(PROJECT)) == ["blocked", "ready"]
    assert cli.main(["loops", "add", "a third thing to do later", "--by",
                     "agent", "--blocked-by", "q-0123456789ab",
                     "--project", PROJECT]) == 1
    assert "not a request this project knows" in capsys.readouterr().err
    assert len(api.loops(PROJECT)) == 2


class _Queue:
    def __init__(self, ids):
        self.rows = [{"id": i} for i in ids]


def test_a_decision_blocks_while_it_waits_and_releases_when_it_leaves(
        tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import pending
    _write(["seed"], sid="S0")
    ruling = "r-0123456789ab"
    monkeypatch.setattr(pending, "queue_typed",
                        lambda **kw: _Queue([ruling]))
    opened = _open(blocked_by=[ruling])
    [row] = api.loops(PROJECT)
    assert (row.state, row.blocked_by[0].kind,
            row.blocked_by[0].state) == ("blocked", "decision", "pending")
    monkeypatch.setattr(pending, "queue_typed", lambda **kw: _Queue([]))
    [row] = api.loops(PROJECT)
    assert row.loop_id == opened.loop_id and row.state == "ready"
    assert row.blocked_by[0].state == "decided"


def test_a_decision_the_queue_does_not_hold_is_refused(
        tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import pending
    _write(["seed"], sid="S0")
    monkeypatch.setattr(pending, "queue_typed", lambda **kw: _Queue([]))
    with pytest.raises(loops.LoopBlockerRefused):
        _open(blocked_by=["a-0123456789ab"])


def test_the_door_refuses_a_bare_string_and_too_many_blockers(
        tmp_checkpoint_dir):
    _write(["seed"], sid="S0")
    with pytest.raises(loops.LoopBlockerRefused):
        _open(blocked_by="q-0123456789ab")
    with pytest.raises(loops.LoopBlockerRefused):
        _open(blocked_by=[f"o-{n:012x}" for n in range(9)])


def test_a_closed_loop_cannot_be_given_a_blocker_or_be_one(
        tmp_checkpoint_dir, monkeypatch):
    _write(["seed"], sid="S0")
    first, second = _open(), _open(OTHER)
    _tty(monkeypatch)
    assert cli.main(["resolve", first.loop_id, "--project", PROJECT]) == 0
    with pytest.raises(loops.LoopBlockerRefused):
        api.block_loop(PROJECT, second.loop_id, [first.loop_id])
    with pytest.raises(loops.LoopBlockerRefused):
        api.block_loop(PROJECT, first.loop_id, [second.loop_id])


def test_a_forgotten_blocker_loop_reads_closed_and_releases(
        tmp_checkpoint_dir, monkeypatch):
    _write(["seed"], sid="S0")
    first = _open()
    second = _open(OTHER, blocked_by=[first.loop_id])
    _tty(monkeypatch)
    assert cli.main(["forget", first.loop_id, "--project", PROJECT]) == 0
    [row] = api.loops(PROJECT)
    assert row.loop_id == second.loop_id and row.state == "ready"
    assert row.blocked_by[0].state == "closed"


def test_an_unreadable_ledger_raises_never_an_empty_answer(
        tmp_checkpoint_dir):
    _write(["seed"], sid="S0")
    _open()
    path = _events_path()
    path.chmod(0)
    try:
        with pytest.raises(api.LoopsUnreadable):
            api.loops(PROJECT)
    finally:
        path.chmod(0o600)


def test_a_shared_blocker_is_not_a_cycle(tmp_checkpoint_dir):
    """Two paths to one blocker (a diamond) is not a loop: the door and the
    read both accept it."""
    _write(["seed"], sid="S0")
    base = _open("the shared base work for the diamond")
    left = _open("the left side of the diamond", blocked_by=[base.loop_id])
    right = _open("the right side of the diamond", blocked_by=[base.loop_id])
    top = _open("the top of the diamond",
                blocked_by=[left.loop_id, right.loop_id])
    states = _states()
    assert states[base.loop_id] == "ready"
    assert {states[i.loop_id] for i in (left, right, top)} == {"blocked"}


def test_a_blocker_added_by_hand_with_a_shared_path_is_not_a_cycle(
        tmp_checkpoint_dir):
    _write(["seed"], sid="S0")
    a, b, c, d = (_open(f"owed work number {n} with its own words{n}")
                  for n in range(4))
    _hand_link(a.loop_id, [b.loop_id, c.loop_id])
    _hand_link(b.loop_id, [d.loop_id])
    _hand_link(c.loop_id, [d.loop_id])
    assert "cycle" not in _states().values()


def test_a_blocked_by_row_that_is_not_a_list_of_ids_says_nothing(
        tmp_checkpoint_dir):
    _write(["seed"], sid="S0")
    opened = _open()
    _hand_link(opened.loop_id, "q-0123456789ab")
    assert _states() == {opened.loop_id: "ready"}


def test_an_opened_row_that_names_another_ref_is_not_a_loop(
        tmp_checkpoint_dir):
    _write(["seed"], sid="S0")
    store.write_event("opened:o-0123456789ab", "open", kind=store.OPENED_KIND,
                      project_dir=PROJECT, item_text="a forged loop row",
                      source="agent", writer=Writer.HUMAN,
                      extra={"loop_id": "o-ffffffffffff",
                             "order": clock.now_ns()})
    assert api.loops(PROJECT) == ()


def test_a_loop_whose_value_was_forgotten_is_not_listed(
        tmp_checkpoint_dir, monkeypatch):
    _write(["seed"], sid="S0")
    _open()
    keep = _open(OTHER)
    _tty(monkeypatch)
    assert cli.main(["forget", TEXT, "--project", PROJECT]) == 0
    assert set(_states()) == {keep.loop_id}


def test_blocking_while_daimon_is_disabled_records_nothing(
        tmp_checkpoint_dir, monkeypatch):
    _write(["seed"], sid="S0")
    first, second = _open(), _open(OTHER)
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    with pytest.raises(loops.LoopNotRecorded):
        api.block_loop(PROJECT, second.loop_id, [first.loop_id])


def test_a_blocker_that_waits_on_two_paths_to_one_loop_is_walked_once(
        tmp_checkpoint_dir):
    _write(["seed"], sid="S0")
    w = _open("the shared work at the bottom of the walk")
    y = _open("the first path to the bottom", blocked_by=[w.loop_id])
    z = _open("the second path to the bottom", blocked_by=[w.loop_id])
    x = _open("the loop both paths hang from",
              blocked_by=[y.loop_id, z.loop_id])
    new = _open("a new loop that waits on the top one",
                blocked_by=[x.loop_id])
    assert _states()[new.loop_id] == "blocked"
    with pytest.raises(loops.LoopBlockerRefused):
        api.block_loop(PROJECT, w.loop_id, [new.loop_id])
