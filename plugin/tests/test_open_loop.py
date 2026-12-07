"""Opening a loop mid-session (S1): one `opened` row, visible before any
serialize, absorbed by the next checkpoint write, never duplicated or lost."""
import json

import pytest

from daimon_briefing import (api, authority, capture, cli, clock, config, jsonl,
                             loops, store)
from daimon_briefing.surfaces import Writer

PROJECT = "/p/open-loop"
TEXT = "wire the retry logic into the uploader module"
S = 1_800_000_000  # a whole second, as the checkpoint chain writes it


def _iso(epoch):
    return store.datetime.fromtimestamp(
        epoch, store.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _tty(monkeypatch, value):
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: value, raising=False)


def _write(natives=(), sid="S1", created=None):
    """The real write path of a serialize: carry_forward, then the admitted
    checkpoint write."""
    cp = {"session_id": sid,
          "working_context": {
              "active_topic": "t", "recent_decisions": [],
              "open_questions": [{"text": t, "trust": "inferred"}
                                 for t in natives]},
          "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []}}
    if created:
        cp["created"] = created
    cp = capture.carry_forward(cp, PROJECT)
    assert store.write_checkpoint(sid, cp, project_dir=PROJECT, admit=True,
                                  writer=Writer.ADMISSION)


def _latest_questions():
    body = store.read_latest_body(PROJECT, route=store.Route.OWN,
                                  admit=store.Admit.ANY)
    return body["working_context"]["open_questions"]


def _rows(kind="opened"):
    path = store._events_path(store._resolved(PROJECT))
    return [r for r in jsonl.read(path).rows if r.get("kind") == kind]


def _open(text=TEXT, **kw):
    return api.open_loop(PROJECT, text, **kw)


def _at(monkeypatch, ns):
    monkeypatch.setattr(clock, "now_ns", lambda: ns)


# (a) the loop survives a serialize whose natives never mention it
def test_open_then_serialize_keeps_the_loop_with_its_id(tmp_checkpoint_dir):
    _write(["something else entirely"], sid="S0")
    opened = _open()
    _write(["an unrelated native"], sid="S1")
    mine = [q for q in _latest_questions() if q["text"] == TEXT]
    assert [q["id"] for q in mine] == [opened.loop_id]


# (b) a native that restates it is ONE loop, under the opened id
def test_a_reworded_native_is_one_loop_with_the_opened_id(tmp_checkpoint_dir):
    _write(["seed"], sid="S0")
    opened = _open()
    _write(["Wire retry logic into uploader module"], sid="S1")
    questions = _latest_questions()
    twins = [q for q in questions if "uploader" in q["text"]]
    assert len(twins) == 1
    assert twins[0]["id"] == opened.loop_id


# (c) before any serialize: brief and loops show it, resolve binds it
def test_a_pending_loop_is_visible_and_resolvable_before_a_serialize(
        tmp_checkpoint_dir, monkeypatch, capsys):
    _write(["seed"], sid="S0")
    opened = _open()
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    assert cli.main(["brief"]) == 0
    assert TEXT in capsys.readouterr().out
    assert cli.main(["loops"]) == 0
    assert opened.loop_id in capsys.readouterr().out
    assert cli.main(["resolve", opened.loop_id, "--by", "agent",
                     "--evidence", "it is done"]) == 0
    capsys.readouterr()
    rows = [r for r in jsonl.read(
        store._events_path(store._resolved(PROJECT))).rows
        if r.get("item_ref") == opened.loop_id]
    assert [r["status"] for r in rows] == ["resolving-candidate"]


# (d) the same second: the row and the checkpoint share one, nothing is lost
# and nothing is doubled, in the view and after the absorbing write
def test_a_row_in_the_checkpoints_own_second_is_pending_once(
        tmp_checkpoint_dir, monkeypatch):
    _write(["seed"], sid="S0", created=_iso(S))
    _at(monkeypatch, S * 1_000_000_000 + 500_000_000)
    opened = _open()
    body = store.read_latest_body(PROJECT, route=store.Route.OWN,
                                  admit=store.Admit.ANY)
    from daimon_briefing import view
    merged = view.with_pending(PROJECT, dict(body))
    texts = [q["text"] for q in merged["working_context"]["open_questions"]]
    assert texts.count(TEXT) == 1
    _write(["native"], sid="S1", created=_iso(S))
    after = [q for q in _latest_questions() if q["text"] == TEXT]
    assert [q["id"] for q in after] == [opened.loop_id]
    again = view.with_pending(PROJECT, store.read_latest_body(
        PROJECT, route=store.Route.OWN, admit=store.Admit.ANY))
    assert [q["text"] for q in again["working_context"]["open_questions"]
            ].count(TEXT) == 1


def test_a_row_after_the_second_of_a_write_waits_for_the_next_write(
        tmp_checkpoint_dir, monkeypatch):
    _write(["seed"], sid="S0", created=_iso(S))
    _at(monkeypatch, (S + 5) * 1_000_000_000)
    _open()
    _write(["native"], sid="S1", created=_iso(S + 1))
    assert all(q["text"] != TEXT for q in _latest_questions())
    _write(["native two"], sid="S2", created=_iso(S + 9))
    assert [q["text"] for q in _latest_questions()].count(TEXT) == 1


# (e) an older daimon folds kind-blind: the row must resolve nothing
def test_an_old_reader_folding_the_row_resolves_nothing(tmp_checkpoint_dir):
    _write(["seed"], sid="S0")
    opened = _open()
    blind = [{**r, "kind": None} for r in _rows()]
    folded = store.fold_resolutions(blind)
    assert opened.loop_id not in folded
    assert set(folded) == {store.opened_ref(opened.loop_id)}
    assert store.fold_resolutions(_rows()) == {}


# (f) forget leaves no plaintext, by value and by id, before any serialize
@pytest.mark.parametrize("by", ["value", "id"])
def test_forget_reaches_a_pending_loop(tmp_checkpoint_dir, monkeypatch, by):
    _write(["seed"], sid="S0")
    opened = _open()
    _tty(monkeypatch, True)
    target = TEXT if by == "value" else opened.loop_id
    assert cli.main(["forget", target, "--project", PROJECT]) == 0
    path = store._events_path(store._resolved(PROJECT))
    assert TEXT not in path.read_text(encoding="utf-8")
    _write(["native"], sid="S1")
    assert all(q["text"] != TEXT for q in _latest_questions())


def test_forget_reaches_a_pending_loop_with_no_checkpoint_yet(
        tmp_checkpoint_dir, monkeypatch):
    opened = _open()
    _tty(monkeypatch, True)
    assert cli.main(["forget", opened.loop_id, "--project", PROJECT]) == 0
    path = store._events_path(store._resolved(PROJECT))
    assert TEXT not in path.read_text(encoding="utf-8")


# (g) the CLI and the api write the same row, modulo tier and stamps
def test_cli_and_api_write_the_same_row(tmp_checkpoint_dir, monkeypatch,
                                        capsys):
    _tty(monkeypatch, False)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    assert cli.main(["loops", "add", TEXT, "--session", "SX", "--json"]) == 0
    cli_out = json.loads(capsys.readouterr().out)
    api_out = _open("a second loop for the api", session="SX")
    cli_row, api_row = _rows()
    assert cli_out == {"loop_id": cli_row["loop_id"], "already_open": False}
    assert api_out.loop_id == api_row["loop_id"]
    assert authority.of_row("events", cli_row) == "agent"
    assert authority.of_row("events", api_row) == "agent"
    keep = ("kind", "status", "session")
    assert {k: cli_row[k] for k in keep} == {k: api_row[k] for k in keep}
    assert cli_row["item_ref"] == store.opened_ref(cli_row["loop_id"])


def test_the_api_is_agent_tier_whatever_the_terminal(tmp_checkpoint_dir,
                                                     monkeypatch):
    _tty(monkeypatch, True)
    _open()
    assert authority.of_row("events", _rows()[0]) == "agent"


# (h) refusals write nothing
@pytest.mark.parametrize("text", [
    "", "   ", "x" * (loops.MAX_CHARS + 1), "two\nlines", "tab\tinside",
    "esc \x1b[31m red", "looks like a handle [o-0123456789ab]",
    "or a request [q-0123456789ab]"])
def test_bad_text_is_refused_and_nothing_is_written(tmp_checkpoint_dir, text):
    with pytest.raises(loops.LoopTextRefused):
        _open(text)
    assert _rows() == []


def test_the_limit_is_exact(tmp_checkpoint_dir):
    _open("x" * loops.MAX_CHARS)
    assert len(_rows()[0]["item_text"]) == loops.MAX_CHARS


def test_a_repeat_is_idempotent(tmp_checkpoint_dir):
    first = _open()
    second = _open()
    assert first.already_open is False
    assert second.loop_id == first.loop_id
    assert second.already_open is True
    assert len(_rows()) == 1


def test_a_loop_already_in_the_checkpoint_is_not_opened_again(
        tmp_checkpoint_dir):
    _write([TEXT], sid="S0")
    opened = _open()
    assert opened.already_open is True
    assert _rows() == []


def test_the_pending_cap_refuses_past_carry_max(tmp_checkpoint_dir,
                                                monkeypatch):
    monkeypatch.setenv("DAIMON_CARRY_MAX", "2")
    _open("one")
    _open("two")
    with pytest.raises(loops.LoopCapReached):
        _open("three")
    assert len(_rows()) == 2


def test_a_forgotten_value_is_refused(tmp_checkpoint_dir, monkeypatch):
    _write([TEXT], sid="S0")
    _tty(monkeypatch, True)
    assert cli.main(["forget", TEXT, "--project", PROJECT]) == 0
    with pytest.raises(loops.LoopTextRefused):
        _open()


def test_a_resolved_id_is_refused_and_names_reverify(tmp_checkpoint_dir,
                                                     monkeypatch):
    _write([TEXT], sid="S0")
    loop_id = _latest_questions()[0]["id"]
    _tty(monkeypatch, True)
    assert cli.main(["resolve", loop_id, "--project", PROJECT]) == 0
    with pytest.raises(loops.LoopClosed) as caught:
        _open()
    assert "reverify" in str(caught.value)


def test_nothing_is_recorded_when_daimon_is_disabled(tmp_checkpoint_dir,
                                                     monkeypatch):
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    with pytest.raises(loops.LoopNotRecorded):
        _open()


def test_the_opened_row_is_in_no_lifecycle_fold(tmp_checkpoint_dir):
    _open()
    assert not store.is_lifecycle_kind(_rows()[0])
    assert store.resolutions(project_dir=PROJECT) == {}


def test_a_secret_in_the_text_is_redacted_in_the_row_and_the_id(
        tmp_checkpoint_dir):
    secret = "rotate the key sk-ant-api03-" + "A" * 40 + " before friday"
    opened = _open(secret)
    row = _rows()[0]
    assert "AAAAAAAA" not in row["item_text"]
    assert row["loop_id"] == opened.loop_id


# ---- review round: resurrection, failure parity, team mirror, why ----------

def _view_texts():
    from daimon_briefing import view
    body = view.open(PROJECT, live=True).checkpoint
    return [q["text"] for q in body["working_context"]["open_questions"]]


def test_a_loop_closed_in_its_checkpoints_own_second_stays_closed(
        tmp_checkpoint_dir, monkeypatch, capsys):
    _write(["seed"], sid="S0", created=_iso(S))
    _at(monkeypatch, S * 1_000_000_000 + 500_000_000)
    opened = _open()
    _write(["native"], sid="S1", created=_iso(S))      # absorbs it, same second
    assert TEXT in [q["text"] for q in _latest_questions()]
    _tty(monkeypatch, True)
    assert cli.main(["resolve", opened.loop_id, "--project", PROJECT]) == 0
    capsys.readouterr()
    # the row is inside the inclusive window again, and must stay inert
    assert TEXT not in _view_texts()
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    assert cli.main(["brief"]) == 0
    assert TEXT not in capsys.readouterr().out
    assert cli.main(["loops"]) == 0
    assert opened.loop_id not in capsys.readouterr().out


def test_a_loop_closed_before_the_write_is_not_absorbed(tmp_checkpoint_dir,
                                                         monkeypatch, capsys):
    _write(["seed"], sid="S0", created=_iso(S))
    _at(monkeypatch, S * 1_000_000_000 + 500_000_000)
    opened = _open()
    _tty(monkeypatch, True)
    assert cli.main(["resolve", opened.loop_id, "--project", PROJECT]) == 0
    _write(["native"], sid="S1", created=_iso(S))
    assert TEXT not in [q["text"] for q in _latest_questions()]
    assert TEXT not in _view_texts()


def _break_ledger():
    path = store._events_path(store._resolved(PROJECT))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write("this is not json\n")


def _cp(sid="S1"):
    return {"session_id": sid,
            "working_context": {"active_topic": "t", "recent_decisions": [],
                                "open_questions": [
                                    {"text": "native", "trust": "inferred"}]},
            "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []}}


@pytest.mark.parametrize("opened", [False, True])
def test_a_broken_ledger_fails_the_write_exactly_as_the_gate_does(
        tmp_checkpoint_dir, opened):
    """store.admission_gate (store.py) already refuses an ADMISSION write over
    an unproven events ledger; absorbing adds no failure of its own: carry
    never raises on it, and the refusal is the gate's, with or without an
    opened row."""
    _write(["seed"], sid="S0")
    if opened:
        _open()
    _break_ledger()
    cp = capture.carry_forward(_cp(), PROJECT)          # must not raise
    with pytest.raises(jsonl.Refused):
        store.write_checkpoint("S1", cp, project_dir=PROJECT, admit=True,
                               writer=Writer.ADMISSION)
    assert store.read_checkpoint("S1") is None


def test_a_defect_in_absorption_cannot_cost_the_checkpoint(
        tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import carry
    _write(["seed"], sid="S0")
    _open()

    def boom(*a, **k):
        raise RuntimeError("defect")
    monkeypatch.setattr(carry, "absorb", boom)
    _write(["native"], sid="S1")                        # still written
    assert store.read_checkpoint("S1") is not None


def test_opening_a_loop_writes_nothing_to_the_team_mirror(
        tmp_checkpoint_dir, monkeypatch):
    """events.jsonl is not mirrored (only checkpoint copies and the hash-only
    tombstone and quarantine ledgers are): a pending loop has no copy there."""
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    _write(["seed"], sid="S0")
    before = {p: p.read_bytes() for p in config.team_dir().rglob("*")
              if p.is_file()}
    _open()
    after = {p: p.read_bytes() for p in config.team_dir().rglob("*")
             if p.is_file()}
    assert after == before
    assert not any(TEXT.encode() in b for b in after.values())


def test_an_absorbed_loop_in_the_mirror_is_redacted_and_forgettable(
        tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    secret = "rotate the key sk-ant-api03-" + "B" * 40 + " before friday"
    _write(["seed"], sid="S0")
    opened = _open(secret)
    _write(["native"], sid="S1")
    mirror = [p for p in config.team_dir().rglob("*.json")]
    texts = "".join(p.read_text() for p in mirror)
    assert "rotate the key" in texts and "BBBBBBBB" not in texts
    _tty(monkeypatch, True)
    assert cli.main(["forget", opened.loop_id, "--project", PROJECT]) == 0
    assert "rotate the key" not in "".join(
        p.read_text() for p in config.team_dir().rglob("*.json"))


def test_lookup_and_why_see_a_pending_loop_through_the_view(
        tmp_checkpoint_dir, monkeypatch, capsys):
    from daimon_briefing import view
    _write(["seed"], sid="S0")
    opened = _open()
    found = view.lookup(PROJECT, opened.loop_id)
    assert isinstance(found, view.Found) and found.item["text"] == TEXT
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    assert cli.main(["why", opened.loop_id]) == 0
    assert TEXT in capsys.readouterr().out


# ---- #1501: an owed loop is not a noise-budget item ----

def _days_from_now(n):
    import time
    return _iso(int(time.time()) + n * 86400)


def test_an_owed_loop_survives_hops_past_the_decay_floor(tmp_checkpoint_dir):
    _write(["seed"], sid="S0")
    opened = _open()
    for n, sid in enumerate(("S1", "S2", "S3", "S4"), start=1):
        _write([f"native {sid} subject{n}"], sid=sid,
               created=_days_from_now(40 * n))
    assert [q["id"] for q in _latest_questions()
            if q["text"] == TEXT] == [opened.loop_id]


def test_an_owed_loop_survives_a_pile_of_loops_past_the_cap(
        tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_CARRY_MAX", "3")
    _write(["seed"], sid="S0")
    ids = [_open(f"owed{n} alpha{n} beta{n} gamma{n} delta{n}").loop_id
           for n in range(3)]
    for n, sid in enumerate(("S1", "S2", "S3"), start=1):
        _write([f"native{n}{m} unrelated{n}{m} words{n}{m} here{n}{m}"
                for m in range(5)], sid=sid, created=_days_from_now(n))
    assert set(ids) <= {q["id"] for q in _latest_questions()}


def test_a_failed_merge_cannot_drop_an_owed_loop_for_good(
        tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import carry
    _write(["seed"], sid="S0")
    opened = _open()
    _write(["native one"], sid="S1", created=_days_from_now(1))
    real = carry.merge

    def boom(*a, **k):
        raise RuntimeError("defect")
    monkeypatch.setattr(carry, "merge", boom)
    _write(["native two"], sid="S2",
           created=_days_from_now(2))     # written, carry swallowed
    monkeypatch.setattr(carry, "merge", real)
    _write(["native three"], sid="S3", created=_days_from_now(3))
    assert opened.loop_id in {q["id"] for q in _latest_questions()}


def test_a_failed_absorption_cannot_drop_an_owed_loop_for_good(
        tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import carry
    _write(["seed"], sid="S0")
    opened = _open()
    real = carry.absorb

    def boom(*a, **k):
        raise RuntimeError("defect")
    monkeypatch.setattr(carry, "absorb", boom)
    _write(["native one"], sid="S1", created=_days_from_now(1))  # lost
    _write(["native two"], sid="S2", created=_days_from_now(2))  # window past
    monkeypatch.setattr(carry, "absorb", real)
    _write(["native three"], sid="S3", created=_days_from_now(3))
    assert opened.loop_id in {q["id"] for q in _latest_questions()}


def test_the_door_counts_owed_loops_the_chain_already_holds(
        tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_CARRY_MAX", "2")
    _open("one thing alpha beta")
    _open("two thing gamma delta")
    _write(["native"], sid="S1", created=_days_from_now(1))  # none pending
    with pytest.raises(loops.LoopCapReached):
        _open("three thing epsilon zeta")


def test_closing_an_owed_loop_frees_a_place_at_the_door(
        tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_CARRY_MAX", "1")
    _write(["seed"], sid="S0")
    first = _open("one thing alpha beta")
    with pytest.raises(loops.LoopCapReached):
        _open("two thing gamma delta")
    _tty(monkeypatch, True)
    assert cli.main(["resolve", first.loop_id, "--project", PROJECT]) == 0
    assert _open("two thing gamma delta").already_open is False


def test_an_owed_loop_survives_with_the_carry_switched_off(
        tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_CARRY", "0")
    _write(["seed"], sid="S0")
    opened = _open()
    _write(["native one"], sid="S1", created=_days_from_now(1))
    _write(["native two"], sid="S2", created=_days_from_now(2))
    assert opened.loop_id in {q["id"] for q in _latest_questions()}
