"""Request blockers (#1516): an owed REQUEST can say what it waits on, in the
same `loop-link` row a loop uses, derived by the same one function."""
import json

import pytest

from daimon_briefing import api, channels, cli, loops, loops_read, requests, store
from daimon_briefing.surfaces import Writer

PROJECT = "/p/req-blockers"


@pytest.fixture(autouse=True)
def _own_project(monkeypatch):
    """The host names the project the CLI runs for, so `--project` naming it
    is the own bucket and a shell without a terminal answers it (#1223)."""
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
SENDER = "/p/req-blockers-sender"


def _seed(project, sid):
    store.write_checkpoint(sid, {
        "session_id": sid, "created": "2026-08-01T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": "x", "trust": "inferred"}]}, "epistemic_snapshot": {}},
        project_dir=project, writer=Writer.HUMAN)


def _owed(ask="port the model"):
    q = requests.open_request(
        to=store.project_slug(PROJECT), ask=ask, why="needed",
        channel="cli-agent", project_dir=SENDER)
    requests.accept(q, channel="cli-tty", project_dir=PROJECT)
    return q


@pytest.fixture
def world(tmp_checkpoint_dir):
    _seed(SENDER, "S-s")
    _seed(PROJECT, "S-p")
    return tmp_checkpoint_dir


def _links():
    rows = store.jsonl_rows(store._events_path(store._resolved(PROJECT)))
    return [r for r in rows if r.get("kind") == store.LOOP_LINK_KIND]


def _inbox():
    """What `request inbox` and the MCP tool list: the ledger rows with the
    blockers a reader derives (a ledger may not import a reader)."""
    return loops_read.with_blockers(requests.inbox_listing(PROJECT), PROJECT)


def _block(target, by, source="agent"):
    return loops.block(PROJECT, target, by, source=source,
                       channel=channels.AGENT_CHANNEL)


def test_a_request_can_be_blocked_on_a_request(world):
    a, b = _owed("ask a"), _owed("ask b")
    assert _block(a, [b]) == (b,)
    [row] = _links()
    assert row["item_ref"] == "loopblock:" + a and row["blocked_by"] == [b]
    assert store.loop_blockers(store.jsonl_rows(
        store._events_path(store._resolved(PROJECT))))[a][0] == (b,)


def test_clearing_a_request_blocker_writes_an_empty_link(world):
    a, b = _owed("ask a"), _owed("ask b")
    _block(a, [b])
    assert _block(a, []) == ()
    assert _links()[-1]["blocked_by"] == []


@pytest.mark.parametrize("why", ["done", "unknown", "sent", "self", "cycle"])
def test_a_request_block_the_door_refuses_writes_nothing(world, why):
    a, b = _owed("ask a"), _owed("ask b")
    if why == "done":
        requests.done(a, channel="cli-tty", evidence="shipped",
                      project_dir=PROJECT)
        target, by = a, [b]
    elif why == "unknown":
        target, by = "q-" + "0" * 12, [b]
    elif why == "sent":
        sent = requests.open_request(
            to=store.project_slug(SENDER), ask="mine", why="w",
            channel="cli-agent", project_dir=PROJECT)
        target, by = sent, [b]
    elif why == "self":
        target, by = a, [a]
    else:
        _block(b, [a])
        target, by = a, [b]
    before = len(_links())
    with pytest.raises(loops.LoopBlockerRefused):
        _block(target, by)
    assert len(_links()) == before


def test_a_loop_cannot_close_a_cycle_through_a_request(world):
    a = _owed("ask a")
    loop = api.open_loop(PROJECT, "wire the retry logic into the uploader",
                         blocked_by=[a])
    before = len(_links())
    with pytest.raises(loops.LoopBlockerRefused):
        _block(a, [loop.loop_id])
    assert len(_links()) == before


def _referent_table(world):
    """One blocker of every kind and state a derivation can name."""
    r_open = requests.open_request(
        to=store.project_slug(PROJECT), ask="still open", why="w",
        channel="cli-agent", project_dir=SENDER)
    r_acc = _owed("accepted one")
    r_done = _owed("done one")
    requests.done(r_done, channel="cli-tty", evidence="shipped",
                  project_dir=PROJECT)
    loop = api.open_loop(PROJECT, "rotate the signing keys before the audit")
    return [r_open, r_acc, r_done, "q-" + "0" * 12, loop.loop_id]


def test_loops_and_requests_derive_blockers_with_one_function(world):
    refs = _referent_table(world)
    holder = api.open_loop(PROJECT, "wire the retry logic into the uploader",
                           blocked_by=[refs[0], refs[1], refs[2], refs[4]])
    target = _owed("the blocked ask")
    _block(target, [refs[0], refs[1], refs[2], refs[4]])
    by_id = loops_read.blockers_of(PROJECT)
    [row] = [r for r in api.loops(PROJECT) if r.loop_id == holder.loop_id]
    assert by_id[target] == row.blocked_by == by_id[holder.loop_id]
    assert [(b.kind, b.state) for b in by_id[target]] == [
        ("request", "open"), ("request", "accepted"), ("request", "done"),
        ("loop", "open")]
    assert loops_read.waiting(by_id[target]) is True


def test_a_request_blocker_that_stops_resolving_fails_closed(world):
    a = _owed("ask a")
    _block(a, [_owed("ask b")])
    # a hand-edited ledger names an id nothing resolves
    store.write_event(store.loop_link_ref(a), "set", kind=store.LOOP_LINK_KIND,
                      project_dir=PROJECT, source="agent", writer=Writer.HUMAN,
                      extra={"loop_id": a, "blocked_by": ["q-" + "f" * 12],
                             "order": 2 ** 62})
    [b] = loops_read.blockers_of(PROJECT)[a]
    assert b.state == "unresolvable" and loops_read.waiting((b,)) is True


def _row(rows, q):
    return next(r for r in rows if r["request_id"] == q)


def test_inbox_rows_carry_blocked_by_with_a_closed_state_word(world):
    a, b = _owed("ask a"), _owed("ask b")
    _block(a, [b])
    row = _row(_inbox(), a)
    assert row["blocked_by"] == [
        {"id": b, "kind": "request", "state": "accepted", "tier": "agent"}]
    assert row["waiting"] is True
    requests.done(b, channel="cli-tty", evidence="shipped", project_dir=PROJECT)
    row = _row(_inbox(), a)
    assert row["blocked_by"][0]["state"] == "done" and row["waiting"] is False


def test_an_unblocked_request_row_gains_no_key(world):
    a, b = _owed("ask a"), _owed("ask b")
    _block(a, [b])
    rows = _inbox()
    plain = _row(rows, b)
    assert "blocked_by" not in plain and "waiting" not in plain
    assert set(_row(rows, a)) - set(plain) == {"blocked_by", "waiting"}


def test_the_mcp_inbox_carries_blocked_by(world, monkeypatch):
    from daimon_briefing.mcp import tools as mcp_tools
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    a, b = _owed("ask a"), _owed("ask b")
    _block(a, [b])
    got = json.loads(mcp_tools.HANDLERS["requests_inbox"](
        {"project": PROJECT}).text)
    assert _row(got, a)["blocked_by"][0]["id"] == b
    assert "blocked_by" not in _row(got, b)


def test_listing_a_blocked_request_writes_nothing(world):
    a = _owed("ask a")
    _block(a, [_owed("ask b")])
    ledgers = [store._events_path(store._resolved(PROJECT))]
    before = [p.read_bytes() for p in ledgers]
    _inbox()
    requests.owed_renderable(PROJECT)
    assert [p.read_bytes() for p in ledgers] == before


def _replies(q):
    row = _row(requests.listing(SENDER), q)
    return [r["note"] for r in row["replies"]]


def test_a_blocker_change_tells_the_requester_once(world):
    a, b, c = _owed("ask a"), _owed("ask b"), _owed("ask c")
    _block(a, [b, c])
    assert _replies(a) == [f"waiting on {b}, {c}"]
    _block(a, [b, c])                      # unchanged: no second note
    assert len(_replies(a)) == 1
    _block(a, [b])
    assert _replies(a)[-1] == f"waiting on {b}"
    _block(a, [])
    assert _replies(a)[-1] == "no longer waiting on anything"
    assert _replies(b) == [] and _replies(c) == []


def _evidence(q):
    row = _row(requests.listing(SENDER), q)
    return [r.get("evidence") for r in row["replies"]]


def test_a_loop_blocker_note_carries_the_loop_text(world):
    q = _owed("ask a")
    other = _owed("ask b")
    loop = api.open_loop(PROJECT, "the founding release ships")
    _block(q, [loop.loop_id, other])
    assert _replies(q) == [
        f"waiting on {loop.loop_id} (the founding release ships), {other}"]


def test_the_told_set_travels_as_evidence_not_as_note_text(world):
    q = _owed("ask a")
    loop = api.open_loop(PROJECT, "gate: a, b (c) and " + "q-" + "0" * 12)
    _block(q, [loop.loop_id])
    _block(q, [loop.loop_id])             # same set: nothing new, whatever the text
    assert len(_replies(q)) == 1
    assert _evidence(q) == [f"blockers: {loop.loop_id}"]


def test_a_loop_text_with_commas_parentheses_and_ids_cannot_change_the_set(
        world):
    q = _owed("ask a")
    other = _owed("ask b")
    loop = api.open_loop(PROJECT, f"one, two (three), {other} and more")
    _block(q, [loop.loop_id])
    _block(q, [loop.loop_id])
    assert len(_replies(q)) == 1
    _block(q, [loop.loop_id, other])
    assert len(_replies(q)) == 2


def test_an_old_format_note_still_counts_as_the_told_set(world):
    q, b = _owed("ask a"), _owed("ask b")
    requests.reply(q, f"waiting on {b}", channel=channels.AGENT_CHANNEL,
                   project_dir=PROJECT)
    _block(q, [b])                        # told the old way: same set
    assert _replies(q) == [f"waiting on {b}"]
    _block(q, [])
    assert _replies(q)[-1] == "no longer waiting on anything"


def test_rewording_a_loop_does_not_send_a_new_note(world, monkeypatch):
    q = _owed("ask a")
    loop = api.open_loop(PROJECT, "first wording of the gate")
    _block(q, [loop.loop_id])
    real = loops._loop_text
    monkeypatch.setattr(loops, "_loop_text",
                        lambda *a, **k: "a different wording")
    _block(q, [loop.loop_id])
    monkeypatch.setattr(loops, "_loop_text", real)
    assert len(_replies(q)) == 1


def test_long_loop_texts_keep_the_note_inside_the_limit(world):
    q = _owed("ask a")
    ids = [api.open_loop(PROJECT, f"gate {n} " + "word " * 80).loop_id
           for n in range(loops.MAX_BLOCKERS)]
    _block(q, ids)
    [note] = _replies(q)
    assert len(note) <= requests.MAX_TEXT_CHARS
    assert all(i in note for i in ids)
    assert "\n" not in note


def test_clearing_twice_and_a_plain_reply_between_do_not_repeat_the_note(
        world):
    q, b = _owed("ask a"), _owed("ask b")
    _block(q, [b])
    _block(q, [])
    requests.reply(q, "still on it", channel=channels.AGENT_CHANNEL,
                   project_dir=PROJECT)
    _block(q, [])                         # the plain reply is not a blocker note
    assert _replies(q)[-2:] == ["no longer waiting on anything", "still on it"]
    assert _evidence(q)[1] == "blockers:"
    _block(q, [b])
    assert _replies(q)[-1] == f"waiting on {b}"


def test_a_withheld_loop_is_named_by_id_only(world, monkeypatch):
    from daimon_briefing import view
    q = _owed("ask a")
    loop = api.open_loop(PROJECT, "text the reader may not see")
    real = view.match
    monkeypatch.setattr(view, "match", lambda p, i, **k: (
        view.Match((), 1) if i == loop.loop_id else real(p, i, **k)))
    _block(q, [loop.loop_id])
    assert _replies(q) == [f"waiting on {loop.loop_id}"]


def test_an_owed_loop_no_body_holds_yet_is_named_by_its_opening_text(
        world, monkeypatch):
    from daimon_briefing import view
    q = _owed("ask a")
    loop = api.open_loop(PROJECT, "opened this session, not in a body yet")
    real = view.match
    monkeypatch.setattr(view, "match", lambda p, i, **k: (
        view.Match((), 0) if i == loop.loop_id else real(p, i, **k)))
    _block(q, [loop.loop_id])
    assert _replies(q) == [
        f"waiting on {loop.loop_id} (opened this session, not in a body yet)"]


def test_an_old_none_note_counts_as_the_empty_set(world):
    q = _owed("ask a")
    requests.reply(q, "no longer waiting on anything",
                   channel=channels.AGENT_CHANNEL, project_dir=PROJECT)
    _block(q, [])
    assert len(_replies(q)) == 1


def test_a_loop_block_sends_no_note(world):
    q = _owed("ask a")
    loop = api.open_loop(PROJECT, "wire the retry logic into the uploader")
    api.block_loop(PROJECT, loop.loop_id, [q])
    assert _replies(q) == []


def test_an_external_event_is_a_placeholder_loop_releasing_every_dependent(
        world, monkeypatch):
    a, b = _owed("ask a"), _owed("ask b")
    gate = api.open_loop(PROJECT, "handsal founding signed by the owner")
    _block(a, [gate.loop_id])
    _block(b, [gate.loop_id])
    rows = _inbox()
    assert _row(rows, a)["waiting"] and _row(rows, b)["waiting"]
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)
    assert cli.main(["resolve", gate.loop_id, "--project", PROJECT]) == 0
    rows = _inbox()
    for q in (a, b):
        assert _row(rows, q)["waiting"] is False
        assert _row(rows, q)["blocked_by"][0]["state"] == "done"


def test_the_owed_panel_marks_a_waiting_request_and_not_a_released_one(world):
    from daimon_briefing import briefing
    a, b = _owed("ask a"), _owed("ask b")
    _block(a, [b])
    text = "\n".join(briefing.owed_panel_lines(PROJECT))
    [line_a] = [ln for ln in text.splitlines() if ln.startswith(f"✓ {a}")]
    [line_b] = [ln for ln in text.splitlines() if ln.startswith(f"✓ {b}")]
    assert line_a.endswith(f"[waiting on {b}]") and "waiting" not in line_b
    requests.done(b, channel="cli-tty", evidence="shipped", project_dir=PROJECT)
    text = "\n".join(briefing.owed_panel_lines(PROJECT))
    assert "waiting on" not in text


def test_the_mcp_brief_shows_the_waiting_mark(world, monkeypatch):
    from daimon_briefing.mcp import tools as mcp_tools
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    a, b = _owed("ask a"), _owed("ask b")
    _block(a, [b])
    got = mcp_tools.HANDLERS["daimon_brief"]({})
    assert f"[waiting on {b}]" in got.text


def _cli(*argv):
    return cli.main(["loops", "block", *argv, "--project", PROJECT])


def test_loops_block_writes_one_link_and_clear_clears(world, capsys):
    a, b = _owed("ask a"), _owed("ask b")
    assert _cli(a, "--blocked-by", b) == 0
    assert len(_links()) == 1 and _links()[0]["blocked_by"] == [b]
    assert _cli(a, "--clear") == 0
    assert _links()[-1]["blocked_by"] == []
    capsys.readouterr()


def test_loops_block_works_on_an_owed_loop(world, capsys):
    q = _owed("ask a")
    loop = api.open_loop(PROJECT, "wire the retry logic into the uploader")
    assert _cli(loop.loop_id, "--blocked-by", q) == 0
    [row] = api.loops(PROJECT)
    assert row.state == "blocked" and row.blocked_by[0].id == q
    capsys.readouterr()


def test_loops_block_refuses_with_nothing_written(world, capsys):
    a = _owed("ask a")
    assert _cli(a, "--blocked-by", a) == 1
    assert _cli(a, "--blocked-by", "q-" + "0" * 12) == 1
    assert _cli(a) == 2                      # neither --by nor --clear
    assert _links() == []
    assert "error:" in capsys.readouterr().err


def test_the_inbox_card_names_what_it_waits_on(world, capsys):
    a, b = _owed("ask a"), _owed("ask b")
    _block(a, [b])
    assert cli.main(["request", "inbox", "--project", PROJECT]) == 0
    out = capsys.readouterr().out
    assert f"Waiting on: {b} (accepted)" in out
    assert out.count("Waiting on:") == 1


def test_loops_block_json_names_the_target_and_its_blockers(world, capsys):
    a, b = _owed("ask a"), _owed("ask b")
    assert _cli(a, "--blocked-by", b, "--json") == 0
    assert json.loads(capsys.readouterr().out) == {"id": a, "blocked_by": [b]}


def test_an_unreadable_ledger_adds_nothing_to_the_listing(world, monkeypatch):
    a = _owed("ask a")
    _block(a, [_owed("ask b")])

    def unreadable(*_a, **_k):
        raise loops_read.LoopsUnreadable("x")

    monkeypatch.setattr(loops_read, "blockers_of", unreadable)
    assert "blocked_by" not in _row(_inbox(), a)


def test_the_owed_panel_survives_a_blocker_read_that_fails(world, monkeypatch):
    from daimon_briefing import briefing
    a = _owed("ask a")
    _block(a, [_owed("ask b")])

    def boom(*_a, **_k):
        raise RuntimeError("x")

    monkeypatch.setattr(loops_read, "with_blockers", boom)
    text = "\n".join(briefing.owed_panel_lines(PROJECT))
    assert a in text and "waiting on" not in text


def test_a_note_that_cannot_be_written_is_said_after_the_link(world,
                                                              monkeypatch):
    a, b = _owed("ask a"), _owed("ask b")

    def refuse(*_a, **_k):
        raise requests.RequestError("nope")

    monkeypatch.setattr(requests, "reply", refuse)
    with pytest.raises(loops.LoopNotRecorded, match="note to the requester"):
        _block(a, [b])
    assert _links()[-1]["blocked_by"] == [b]


def test_a_missed_note_is_sent_by_running_the_same_block_again(world,
                                                               monkeypatch):
    a, b = _owed("ask a"), _owed("ask b")
    real = requests.reply
    monkeypatch.setattr(requests, "reply", lambda *x, **k: (_ for _ in ()).throw(
        requests.RequestError("nope")))
    with pytest.raises(loops.LoopNotRecorded):
        _block(a, [b])
    assert _replies(a) == []
    monkeypatch.setattr(requests, "reply", real)
    _block(a, [b])                       # same set: the link is unchanged
    assert _replies(a) == [f"waiting on {b}"]
    _block(a, [b])
    assert _replies(a) == [f"waiting on {b}"]


def _note_channel(q):
    row = _row(requests.listing(SENDER), q)
    return row["replies"][-1]["channel"]


def test_the_note_carries_the_channel_the_reply_verb_would(world, monkeypatch):
    """`loops block` takes its channel from the same observation `request
    reply` does (`_observe.channel`): an agent run is agent, a terminal run is
    human, and the library never decides it from a source string."""
    a, b = _owed("ask a"), _owed("ask b")
    assert _cli(a, "--blocked-by", b, "--by", "agent") == 0
    assert _note_channel(a) == "cli-agent"
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)
    assert _cli(a, "--clear") == 0
    assert _note_channel(a) == "cli-tty"
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False, raising=False)
    assert _cli(a, "--blocked-by", b) == 0      # no terminal: never human
    assert _note_channel(a) == "cli-agent"


def test_the_api_block_writes_its_note_at_the_agent_channel(world):
    a, b = _owed("ask a"), _owed("ask b")
    api.block_loop(PROJECT, a, [b])
    assert _note_channel(a) == "cli-agent"
