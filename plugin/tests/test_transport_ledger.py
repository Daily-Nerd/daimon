"""D1 slice 3: the transport ledger, `.peers/inbound.jsonl` (#1350).

An acknowledgement makes the transport delete its copy, so `ingest` answers
`ack` only after the row is on stable storage, and only for a `Custody`
decision. Everything else is a classed refusal (retry, hold, reject) and the
envelope stays with the transport. One module owns the file: ingest, the
forget step and the repair step all take the `.peers/` lock fail-closed.

Every test sets DAIMON_CHECKPOINT_DIR to a temp dir through the autouse
fixture in conftest, so nothing here touches the real store.
"""
import base64
import errno
import hashlib
import json

import pytest

from daimon_briefing import (config, forget, jsonl, ledger_repair, normalize,
                             peer_messages, scope, store, surfaces,
                             transport_ledger)
from daimon_briefing.jsonl import Health
from daimon_briefing.surfaces import ReadPosture, WritePosture, Writer
from tests.test_peer_messages import (OPENED, VECTORS, _forgotten,
                                      _vector_body, canon)

LEDGER = "peers-inbound"


def _path():
    return surfaces.machine_ledger_path(LEDGER, config.checkpoint_dir())


def _rows():
    path = _path()
    if not path.exists():
        return []
    return [json.loads(line) for line in jsonl.read_rows(path)]


def _raw():
    path = _path()
    return path.read_bytes() if path.exists() else b""


def _vector(name_start):
    for vector in VECTORS["vectors"]:
        if vector["name"].startswith(name_start):
            return vector
    raise KeyError(name_start)


def _who(body):
    """The identities a transport reports for a body that is a daimon
    message: the body's own, so a test that is not about identity is not
    rejected by the cross-check. Anything else gets fixed ones."""
    try:
        obj = json.loads(body)
    except (TypeError, ValueError):
        obj = None
    if not isinstance(obj, dict):
        obj = {}
    return (obj.get("org", "org-marker"), obj.get("requester", "member-ana"),
            obj.get("addressee", obj.get("requester", "luis")))


def ingest(body=None, *, content_type="daimon.request/1", **over):
    body = canon(OPENED) if body is None else body
    org, sender, recipient = _who(body)
    fields = dict(envelope_id="env-1", org=org,
                  sender_kid="K" * 43, sender_person=sender,
                  recipient_kid="R" * 43, recipient_person=recipient,
                  content_type=content_type, body=body)
    fields.update(over)
    return transport_ledger.ingest(**fields)


@pytest.fixture
def synced(monkeypatch):
    calls = []
    monkeypatch.setattr(jsonl, "_sync_fd", lambda fd: calls.append("fd"))
    monkeypatch.setattr(jsonl, "_sync_dir", lambda d: calls.append(("dir", d)))
    return calls


@pytest.fixture
def forgot(monkeypatch):
    """The local person's forgotten content keys, set by the test."""
    keys: set = set()
    monkeypatch.setattr(store, "all_forgotten_content_keys", lambda: set(keys))
    return keys


# ---- the registry row and the directory ----------------------------------

def test_the_peers_ledger_is_a_declared_durable_machine_ledger():
    row = surfaces.ledger(LEDGER)
    assert row.shape == "checkpoints/.peers/inbound.jsonl"
    assert row.owner == "transport_ledger.ingest"
    assert row.durable is True
    assert row.plaintext is True and row.audit_exempt is False
    assert row.delete == "rewrite" and row.walker == "forget"
    assert LEDGER not in surfaces.bucket_ledger_names()


def test_the_ingest_writer_proceeds_on_a_torn_tail_and_refuses_an_unproven_one():
    row = surfaces.ledger(LEDGER)
    assert surfaces.write_posture(
        row, Writer.INGEST, "degraded") is WritePosture.PROCEED
    for state in ("transient", "unreadable"):
        assert surfaces.write_posture(
            row, Writer.INGEST, state) is WritePosture.REFUSE
    with pytest.raises(LookupError):
        surfaces.write_posture(row, Writer.HUMAN, "ok")


def test_the_peers_ledger_reads_with_a_note_when_it_is_not_clean():
    row = surfaces.ledger(LEDGER)
    assert [surfaces.read_posture(row, s) for s in
            ("absent", "degraded", "transient", "unreadable")] == [
        ReadPosture.OPEN, ReadPosture.NOTE, ReadPosture.NOTE,
        ReadPosture.NOTE]


def test_the_forget_registry_names_a_machine_scoped_value_step():
    steps = [p for p in forget.STEPS
             if p.step.fn == "transport_ledger.forget_step"]
    assert len(steps) == 1
    step = steps[0].step
    assert (step.phase, step.scope, step.call) == ("value", "machine",
                                                   "value")
    assert steps[0].ledger is False       # `ledger repair` runs its own step


def test_peers_is_a_store_internal_directory_not_a_bucket_or_a_stray():
    assert ".peers" in scope.CURRENT_INTERNAL_DIRS
    assert scope.classify_dir(".peers") is scope.DirKind.INTERNAL


# ---- ingest: custody -----------------------------------------------------

def test_a_clean_body_is_stored_and_acknowledged(synced):
    got = ingest()
    assert got.to_dict() == {
        "envelope_id": "env-1", "status": "ack", "outcome": "bytes",
        "admission_epoch": peer_messages.ADMISSION_EPOCH}
    (row,) = _rows()
    body = canon(OPENED)
    assert row["event"] == "received" and row["outcome"] == "bytes"
    assert row["envelope_id"] == "env-1" and row["org"] == "org-marker"
    assert (row["sender_kid"], row["sender_person"]) == ("K" * 43, "member-ana")
    assert (row["recipient_kid"], row["recipient_person"]) == ("R" * 43,
                                                               "member-luis")
    assert row["content_type"] == "daimon.request/1"
    assert row["body_sha256"] == hashlib.sha256(body).hexdigest()
    assert base64.b64decode(row["body_b64"]) == body
    assert row["received_at"].endswith("Z")


def test_the_row_is_on_stable_storage_before_the_ack_is_returned(
        monkeypatch):
    file_syncs = []
    dir_syncs = []

    def spy(_fd):
        file_syncs.append(len(_raw()))
    monkeypatch.setattr(jsonl, "_sync_fd", spy)
    monkeypatch.setattr(jsonl, "_sync_dir", dir_syncs.append)
    assert ingest().status == "ack"
    assert file_syncs and file_syncs[0] > 0   # the row was there when it synced
    assert _path().parent in dir_syncs        # the created file's entry too


def test_the_peers_directory_is_created_durably_and_is_the_only_thing_made(
        synced):
    ingest()
    entries = {p.name for p in config.checkpoint_dir().iterdir()}
    assert entries == {".peers"}
    assert ("dir", config.checkpoint_dir()) in synced


def test_ingest_never_makes_or_writes_a_bucket(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("ingest must not touch a bucket")
    monkeypatch.setattr(store, "ensure_bucket", boom)
    monkeypatch.setattr(store, "append_event", boom)
    assert ingest().status == "ack"


def test_a_signed_acts_person_is_not_stored_because_the_transport_cannot_prove_it():
    vector = _vector("signed act, a real handsal act")
    got = ingest(_vector_body(vector), content_type="signed.act")
    assert got.status == "refused"
    (row,) = _rows()
    assert row["event"] == "held" and "sender_person" not in row
    assert row["sender_kid"] == "K" * 43


# ---- ingest: the one rule, I-ACK -----------------------------------------

@pytest.mark.parametrize("vector", VECTORS["vectors"],
                         ids=[v["name"] for v in VECTORS["vectors"]])
def test_an_ack_follows_custody_and_only_custody(vector, forgot):
    forgot |= _forgotten(vector)
    body = _vector_body(vector)
    expect = vector["expect"]["decision"]
    reported = vector.get("reported", {})
    got = ingest(body, content_type=vector["content_type"], **reported)
    assert got.status == ("ack" if expect == "custody" else "refused")
    if expect == "reject" and "reason" in vector["expect"]:
        assert got.reason == vector["expect"]["reason"]
    digest = hashlib.sha256(body).hexdigest()
    stored = [r for r in _rows() if r.get("body_sha256") == digest]
    if got.status == "ack":
        assert [r["event"] for r in stored] == ["received"]
    elif expect == "hold":
        assert [r["event"] for r in stored] == ["held"]
        assert "body_b64" not in stored[0]
    else:
        assert stored == [] and got.refusal_class == "reject"
    assert got.admission_epoch == peer_messages.ADMISSION_EPOCH


def test_a_refusal_names_its_class_and_reason():
    vector = _vector("extra field")
    got = ingest(_vector_body(vector))
    assert got.to_dict() == {
        "envelope_id": "env-1", "status": "refused", "class": "hold",
        "reason": "unsupported_body",
        "admission_epoch": peer_messages.ADMISSION_EPOCH}
    over = ingest(b"x" * 16385, envelope_id="env-2")
    assert (over.refusal_class, over.reason) == ("reject", "oversize")


def test_a_secret_pattern_is_held_by_field_name_and_its_text_is_never_written():
    vector = _vector("ask matching a redaction rule")
    body = _vector_body(vector)
    got = ingest(body)
    assert (got.status, got.refusal_class, got.reason) == (
        "refused", "hold", "secret_pattern")
    (row,) = _rows()
    assert row["event"] == "held" and row["reason"] == "secret_pattern"
    assert row["fields"] == vector["expect"]["fields"]
    assert row["admission_epoch"] == peer_messages.ADMISSION_EPOCH
    assert row["closed"]["addressee"] == "member-luis"
    secret = json.loads(body)["ask"].encode()
    assert secret not in _raw() and base64.b64encode(secret) not in _raw()


def test_a_value_the_local_person_forgot_is_acknowledged_with_closed_fields_only(
        forgot):
    vector = _vector("prose the local person forgot")
    forgot |= _forgotten(vector)
    got = ingest(_vector_body(vector))
    assert (got.status, got.outcome) == ("ack", "forgotten")
    (row,) = _rows()
    assert row["outcome"] == "forgotten" and "body_b64" not in row
    assert row["closed"]["addressee"]
    assert "ask" not in row["closed"] and "why" not in row["closed"]


def test_the_forgotten_set_is_read_under_the_lock_the_append_lands_under(
        monkeypatch):
    """A forget whose step waits on the `.peers/` lock then rewrites the row
    this ingest wrote: deciding custody before taking the lock would let a
    tombstone land in between and the bytes outlive it."""
    order = []
    real_lock = jsonl.dir_lock

    @__import__("contextlib").contextmanager
    def spy_lock(d):
        order.append("lock")
        with real_lock(d) as held:
            yield held
    monkeypatch.setattr(jsonl, "dir_lock", spy_lock)
    monkeypatch.setattr(store, "all_forgotten_content_keys",
                        lambda: order.append("read") or set())
    assert ingest().status == "ack"
    assert order == ["lock", "read"]


# ---- ingest: duplicates and held rows ------------------------------------

def test_a_duplicate_is_acknowledged_and_writes_nothing():
    assert ingest().outcome == "bytes"
    before = _raw()
    again = ingest()
    assert (again.status, again.outcome) == ("ack", "duplicate")
    assert _raw() == before


def test_a_duplicate_of_a_forgotten_row_does_not_bring_the_bytes_back(forgot):
    vector = _vector("prose the local person forgot")
    forgot |= _forgotten(vector)
    body = _vector_body(vector)
    assert ingest(body).outcome == "forgotten"
    forgot.clear()
    before = _raw()
    assert ingest(body).outcome == "duplicate"
    assert _raw() == before


def test_the_same_body_under_another_envelope_is_its_own_row():
    ingest()
    ingest(envelope_id="env-2")
    assert [r["envelope_id"] for r in _rows()] == ["env-1", "env-2"]


def test_a_hold_offered_again_in_the_same_epoch_writes_nothing_new():
    body = _vector_body(_vector("extra field"))
    first = ingest(body)
    before = _raw()
    again = ingest(body)
    assert (again.status, again.refusal_class, again.reason) == (
        first.status, first.refusal_class, first.reason)
    assert _raw() == before


def test_a_hold_offered_again_in_a_new_epoch_is_recorded_again(monkeypatch):
    body = _vector_body(_vector("extra field"))
    ingest(body)
    monkeypatch.setattr(peer_messages, "ADMISSION_EPOCH", "peer-admission-9")
    got = ingest(body)
    assert got.admission_epoch == "peer-admission-9"
    assert [r["admission_epoch"] for r in _rows()] == [
        "peer-admission-4", "peer-admission-9"]


def test_a_body_once_held_and_later_taken_gets_its_custody_row(monkeypatch):
    body = canon(OPENED)
    with monkeypatch.context() as patched:
        patched.setattr(peer_messages, "admit", lambda *a, **k: peer_messages.Hold(
            "unsupported_body", "peer-admission-1",
            hashlib.sha256(body).hexdigest()))
        assert ingest(body).status == "refused"
    assert ingest(body).outcome == "bytes"
    assert [r["event"] for r in _rows()] == ["held", "received"]


# ---- ingest: this machine's state ----------------------------------------

def test_a_lock_that_is_not_held_is_busy_and_nothing_is_written(monkeypatch):
    monkeypatch.setattr(jsonl, "_LOCK_TRIES", 2)
    monkeypatch.setattr(jsonl, "_LOCK_INTERVAL", 0.001)
    peers = _path().parent
    jsonl.ensure_dir_durable(peers)
    with jsonl.dir_lock(peers) as held:
        assert held
        got = ingest()
    assert (got.status, got.refusal_class, got.reason) == (
        "refused", "retry", "busy")
    assert _rows() == []


def test_a_disabled_daimon_refuses_and_writes_nothing(monkeypatch):
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    got = ingest()
    assert (got.status, got.refusal_class, got.reason) == (
        "refused", "retry", "disabled")
    assert not config.checkpoint_dir().exists() or not _path().exists()


def test_a_torn_tail_is_healed_by_the_append_and_the_row_lands():
    path = _path()
    jsonl.ensure_dir_durable(path.parent)
    path.write_bytes(b'{"event":"received","env')
    got = ingest()
    assert got.status == "ack"
    text = path.read_text()
    assert text.startswith('{"event":"received","env\n')
    assert json.loads(text.splitlines()[-1])["envelope_id"] == "env-1"


def test_an_unreadable_ledger_is_refused_with_the_repair_verb_and_not_touched():
    path = _path()
    jsonl.ensure_dir_durable(path.parent)
    path.write_bytes(b"not json at all\n")
    got = ingest()
    assert (got.status, got.refusal_class, got.reason) == (
        "refused", "retry", "ledger_unreadable")
    assert got.hint == "run: daimon ledger repair peers-inbound"
    assert got.to_dict()["hint"] == got.hint
    assert path.read_bytes() == b"not json at all\n"


def test_a_transient_read_failure_is_refused_and_retryable(monkeypatch):
    ingest(envelope_id="env-0")

    def boom(_path):
        raise OSError(errno.EAGAIN, "injected")
    monkeypatch.setattr(jsonl, "_read_bytes", boom)
    monkeypatch.setattr(jsonl.time, "sleep", lambda _s: None)
    got = ingest()
    assert (got.refusal_class, got.reason) == ("retry", "ledger_unreadable")


def test_a_sync_failure_is_an_io_error_and_never_an_ack(monkeypatch):
    def boom(_fd):
        raise OSError(errno.EIO, "injected")
    monkeypatch.setattr(jsonl, "_sync_fd", boom)
    got = ingest()
    assert (got.status, got.refusal_class, got.reason) == (
        "refused", "retry", "io_error")


def test_an_unmakeable_peers_directory_is_an_io_error(monkeypatch):
    def boom(_p):
        raise OSError(errno.EACCES, "injected")
    monkeypatch.setattr(jsonl, "ensure_dir_durable", boom)
    got = ingest()
    assert (got.refusal_class, got.reason) == ("retry", "io_error")


# ---- ingest: malformed input is rejected before anything is stored --------

@pytest.mark.parametrize("over", [
    {"envelope_id": ""}, {"envelope_id": "has space"}, {"org": "o" * 129},
    {"sender_kid": "bad kid"}, {"sender_person": "a/b"},
    {"recipient_kid": ""}, {"recipient_person": None},
    {"envelope_id": 7},
])
def test_a_malformed_identity_is_rejected_and_nothing_is_stored(over):
    got = ingest(**over)
    assert (got.status, got.refusal_class, got.reason) == (
        "refused", "reject", "malformed_input")
    assert not _path().exists()


def test_a_body_that_is_not_bytes_is_rejected():
    got = ingest("text, not bytes")
    assert (got.refusal_class, got.reason) == ("reject", "malformed_input")
    assert not _path().exists()


def test_a_missing_sender_person_is_allowed_for_a_transport_that_has_none():
    assert ingest(sender_person=None).status == "ack"
    assert "sender_person" not in _rows()[0]


# ---- the forget step -----------------------------------------------------

def _custody(content_type, body, **over):
    row = {"event": "received", "envelope_id": "e", "org": "o",
           "sender_kid": "K", "sender_person": "ana", "recipient_kid": "R",
           "recipient_person": "luis", "content_type": content_type,
           "received_at": "2026-12-02T00:00:00Z",
           "body_sha256": hashlib.sha256(body).hexdigest(),
           "outcome": "bytes",
           "body_b64": base64.b64encode(body).decode()}
    row.update(over)
    return row


def _seed(*rows):
    path = _path()
    jsonl.ensure_dir_durable(path.parent)
    path.write_text("".join(
        r if isinstance(r, str) else json.dumps(r) + "\n" for r in rows))


def test_the_forget_step_turns_a_row_holding_the_value_into_a_forgotten_row():
    body = canon(OPENED)
    other = canon({**OPENED, "ask": "something else", "event_id": "b" * 32})
    _seed(_custody("daimon.request/1", body, envelope_id="e1"),
          _custody("daimon.request/1", other, envelope_id="e2"))
    keep = _raw().splitlines()[1]
    got = transport_ledger.forget_step(normalize.content_key(OPENED["ask"]))
    assert got.reached and list(got) == ["e1"]
    first, second = _rows()
    assert first["outcome"] == "forgotten" and "body_b64" not in first
    assert first["closed"]["addressee"] == "member-luis"
    assert OPENED["ask"].encode() not in _raw()
    assert base64.b64encode(OPENED["ask"].encode()) not in _raw()
    assert _raw().splitlines()[1] == keep


def test_the_forget_step_matches_the_same_prose_leaves_admission_matches():
    body = canon(OPENED)
    _seed(_custody("daimon.request/1", body))
    got = transport_ledger.forget_step(normalize.content_key(OPENED["why"]))
    assert list(got) == ["e"]


def test_the_forget_step_leaves_closed_fields_and_holds_alone():
    hold = {"event": "held", "envelope_id": "h", "reason": "secret_pattern",
            "closed": {"addressee": "member-luis"}, "fields": ["ask"]}
    _seed(hold)
    got = transport_ledger.forget_step(normalize.content_key("member-luis"))
    assert got.reached and list(got) == []
    assert _rows() == [hold]


def test_the_forget_step_is_durable(synced):
    _seed(_custody("daimon.request/1", canon(OPENED)))
    transport_ledger.forget_step(normalize.content_key(OPENED["ask"]))
    assert synced and "fd" in synced and ("dir", _path().parent) in synced


def test_the_forget_step_finds_a_value_in_a_body_a_later_grammar_no_longer_parses():
    loose = canon({**OPENED, "an_added_field": "x"})
    _seed(_custody("daimon.request/1", loose))
    got = transport_ledger.forget_step(normalize.content_key(OPENED["ask"]))
    assert list(got) == ["e"]
    (row,) = _rows()
    assert row["outcome"] == "forgotten" and "body_b64" not in row
    assert row["closed"]["addressee"] == "member-luis"
    assert "ask" not in row["closed"]


def test_the_forget_step_finds_a_value_in_a_body_that_is_not_json_at_all():
    raw = ("the ask text " + OPENED["ask"]).encode()
    _seed(_custody("daimon.request/1", raw))
    got = transport_ledger.forget_step(normalize.content_key(
        "the ask text " + OPENED["ask"]))
    assert list(got) == ["e"]
    assert _rows()[0]["closed"] == {}


def test_the_forget_step_reduces_unparseable_lines_to_hash_markers():
    body = canon(OPENED)
    _seed(_custody("daimon.request/1", body, envelope_id="e1"),
          '{"event":"received","ask":"secret text\n', "garbage secret text\n",
          _custody("daimon.request/1", body, envelope_id="e2"))
    torn = b'{"event":"received","ask":"secret text'
    garbage = b"garbage secret text"
    got = transport_ledger.forget_step(normalize.content_key("no match"))
    assert got.reached
    raw = _raw()
    assert b"secret text" not in raw
    rows = _rows()
    assert [r["event"] for r in rows] == [
        "received", "unparseable", "unparseable", "received"]
    assert rows[1] == {"event": "unparseable", "kind": "torn",
                       "line_sha256": hashlib.sha256(torn).hexdigest(),
                       "length": len(torn)}
    assert rows[2]["kind"] == "garbage"
    assert rows[2]["line_sha256"] == hashlib.sha256(garbage).hexdigest()
    assert jsonl.read(_path()).health is Health.OK


def test_an_undecodable_line_becomes_a_marker_too():
    _seed(_custody("daimon.request/1", canon(OPENED)))
    with _path().open("ab") as handle:
        handle.write(b"\xff\xfe bytes\n")
    transport_ledger.forget_step(normalize.content_key("nothing"))
    assert b"\xff" not in _raw()
    assert _rows()[-1]["length"] == len(b"\xff\xfe bytes")


def test_a_clean_ledger_with_nothing_to_forget_is_not_rewritten():
    _seed(_custody("daimon.request/1", canon(OPENED)))
    before = _path().stat().st_mtime_ns, _raw()
    got = transport_ledger.forget_step(normalize.content_key("no match"))
    assert got.reached and list(got) == []
    assert (_path().stat().st_mtime_ns, _raw()) == before


def test_the_forget_step_on_an_absent_ledger_is_reached():
    got = transport_ledger.forget_step(normalize.content_key("x"))
    assert got.reached and got.state is Health.ABSENT
    assert not _path().exists()


def test_the_forget_step_without_the_lock_is_not_reached_and_changes_nothing(
        monkeypatch):
    _seed(_custody("daimon.request/1", canon(OPENED)))
    before = _raw()
    monkeypatch.setattr(jsonl, "_LOCK_TRIES", 2)
    monkeypatch.setattr(jsonl, "_LOCK_INTERVAL", 0.001)
    with jsonl.dir_lock(_path().parent):
        got = transport_ledger.forget_step(normalize.content_key(
            OPENED["ask"]))
    assert not got.reached and got.detail == "busy"
    assert _raw() == before


def test_the_forget_step_on_a_ledger_it_cannot_read_is_not_reached(
        monkeypatch):
    _seed(_custody("daimon.request/1", canon(OPENED)))

    def boom(_path):
        raise OSError(errno.EACCES, "injected")
    monkeypatch.setattr(jsonl, "_read_bytes", boom)
    got = transport_ledger.forget_step(normalize.content_key(OPENED["ask"]))
    assert not got.reached and got.state is Health.UNREADABLE


def test_a_forget_through_the_registry_reaches_the_peers_ledger():
    _seed(_custody("daimon.request/1", canon(OPENED)))
    key = normalize.content_key(OPENED["ask"])
    outcome = forget.run(forget.Target(key, source="agent"),
                         phases=("value",), approve_rulings=lambda _r: "")
    done = outcome.get("transport_ledger.forget_step")
    assert done is not None and done.reached
    assert _rows()[0]["outcome"] == "forgotten"


def test_a_write_to_the_machine_ledger_is_governed_by_the_registry_row():
    """The census of write exits: ingest judges the ledger as the INGEST
    writer and passes the durable column read from the row."""
    row = surfaces.ledger(LEDGER)
    assert any(w is Writer.INGEST for w, _ in row.write)
    assert row.durable


# ---- repair --------------------------------------------------------------

def test_repair_is_resolved_by_identity_and_reduces_unparseable_lines():
    assert ledger_repair.resolve_name("peers-inbound") == "peers-inbound"
    _seed(_custody("daimon.request/1", canon(OPENED)), "garbage line\n")
    report = ledger_repair.repair(None, "peers-inbound")
    assert (report.name, report.outcome) == ("peers-inbound", "repaired")
    assert report.garbage == 1 and report.sidecar == ""
    assert b"garbage line" not in _raw()
    assert not list(_path().parent.glob("*.quarantined-lines"))
    again = ledger_repair.repair(None, "peers-inbound")
    assert again.outcome == "nothing"


def test_repair_reports_a_torn_line_apart_from_a_garbage_line():
    _seed('{"event":"torn\n', "garbage\n")
    report = ledger_repair.repair(None, "peers-inbound")
    assert (report.torn, report.garbage) == (1, 1)


def test_repair_applies_what_the_local_person_forgot(forgot):
    _seed(_custody("daimon.request/1", canon(OPENED)))
    forgot.add(normalize.content_key(OPENED["why"]))
    report = ledger_repair.repair(None, "peers-inbound")
    assert report.outcome == "repaired" and report.rows == 1
    assert _rows()[0]["outcome"] == "forgotten"


def test_a_dry_run_repair_reports_and_writes_nothing():
    _seed("garbage line\n")
    before = _raw()
    report = ledger_repair.repair(None, "peers-inbound", dry_run=True)
    assert report.outcome == "repaired" and report.dry_run
    assert _raw() == before


def test_repair_of_an_absent_ledger_is_nothing_to_do():
    assert ledger_repair.repair(None, "peers-inbound").outcome == "nothing"


def test_repair_without_the_lock_refuses_and_changes_nothing(monkeypatch):
    _seed("garbage line\n")
    monkeypatch.setattr(jsonl, "_LOCK_TRIES", 2)
    monkeypatch.setattr(jsonl, "_LOCK_INTERVAL", 0.001)
    with jsonl.dir_lock(_path().parent):
        report = ledger_repair.repair(None, "peers-inbound")
    assert report.outcome == "error" and "busy" in report.error
    assert _raw() == b"garbage line\n"


def test_repair_of_a_transient_ledger_is_reported_and_not_touched(monkeypatch):
    _seed(_custody("daimon.request/1", canon(OPENED)))

    def boom(_path):
        raise OSError(errno.EAGAIN, "injected")
    monkeypatch.setattr(jsonl, "_read_bytes", boom)
    monkeypatch.setattr(jsonl.time, "sleep", lambda _s: None)
    report = ledger_repair.repair(None, "peers-inbound")
    assert report.outcome == "error" and "transient" in report.error


def test_repair_of_an_unreadable_ledger_is_reported_and_not_touched(
        monkeypatch):
    _seed(_custody("daimon.request/1", canon(OPENED)))

    def boom(_path):
        raise OSError(errno.EACCES, "injected")
    monkeypatch.setattr(jsonl, "_read_bytes", boom)
    report = ledger_repair.repair(None, "peers-inbound")
    assert report.outcome == "error" and "unreadable" in report.error


def test_a_failed_swap_is_an_error_and_the_ledger_is_as_it_was(monkeypatch):
    _seed("garbage line\n")

    def boom(_fd):
        raise OSError(errno.EIO, "injected")
    monkeypatch.setattr(jsonl, "_sync_fd", boom)
    report = ledger_repair.repair(None, "peers-inbound")
    assert report.outcome == "error" and "EIO" in report.error
    assert _raw() == b"garbage line\n"


def test_a_failed_forget_swap_is_not_reached(monkeypatch):
    _seed(_custody("daimon.request/1", canon(OPENED)))
    before = _raw()

    def boom(_fd):
        raise OSError(errno.EIO, "injected")
    monkeypatch.setattr(jsonl, "_sync_fd", boom)
    got = transport_ledger.forget_step(normalize.content_key(OPENED["ask"]))
    assert not got.reached
    assert _raw() == before


def test_every_machine_ledger_declares_a_repair_that_resolves():
    import importlib
    seen = 0
    for ident in surfaces.ledger_identities():
        row = surfaces.ledger(ident)
        if not row.ledger_id:
            assert row.repair == ""
            continue
        module, _, attr = row.repair.rpartition(".")
        assert callable(getattr(
            importlib.import_module(f"daimon_briefing.{module}"), attr))
        seen += 1
    assert seen == 1


def test_split_reads_a_non_object_json_body_as_prose():
    closed, prose = peer_messages.split("daimon.request/1",
                                        b'["a value", {"k": "nested"}]')
    assert closed == {} and prose == {"body": "a value\nnested"} or (
        closed == {} and set(prose) == {"body"})


def test_split_joins_several_strings_of_one_unknown_field():
    closed, prose = peer_messages.split(
        "daimon.request/1", b'{"v":1,"extra":["one","two"],"blank":" "}')
    assert closed == {"v": 1}
    assert prose == {"extra": "one\ntwo"}


def test_a_body_held_now_but_already_in_custody_is_a_duplicate_not_a_hold(
        monkeypatch):
    body = canon(OPENED)
    assert ingest(body).outcome == "bytes"
    before = _raw()
    with monkeypatch.context() as patched:
        patched.setattr(peer_messages, "admit", lambda *a, **k: peer_messages.Hold(
            "secret_pattern", "peer-admission-9",
            hashlib.sha256(body).hexdigest()))
        got = ingest(body)
    assert (got.status, got.outcome) == ("ack", "duplicate")
    assert _raw() == before


def test_a_custody_row_whose_body_is_not_base64_holds_no_prose_to_forget():
    _seed(_custody("daimon.request/1", b"x", body_b64="!!not base64!!"))
    got = transport_ledger.forget_step(normalize.content_key("x"))
    assert got.reached and list(got) == []


def test_a_ledger_that_vanishes_between_the_check_and_the_lock_is_absent(
        monkeypatch):
    _seed(_custody("daimon.request/1", canon(OPENED)))
    monkeypatch.setattr(jsonl, "read",
                        lambda _p, **_k: jsonl.Read(Health.ABSENT, []))
    got = transport_ledger.forget_step(normalize.content_key("x"))
    assert got.reached and got.state is Health.ABSENT


# ---- the state matrix of the machine ledger (the human copy of R2.3) --------

GOOD_ROW = b'{"event":"held","envelope_id":"seed"}\n'
STATE_CELLS = {
    # state: (how to damage, INGEST posture, does ingest land a row)
    "absent": (None, WritePosture.PROCEED, True),
    "ok": ("ok", WritePosture.PROCEED, True),
    "degraded-torn": ("torn", WritePosture.PROCEED, True),
    "transient": ("transient", WritePosture.REFUSE, False),
    "garbage": ("garbage", WritePosture.REFUSE, False),
    "undecodable": ("undecodable", WritePosture.REFUSE, False),
    "os-error": ("oserror", WritePosture.REFUSE, False),
}


def _damaged(monkeypatch, how):
    path = _path()
    jsonl.ensure_dir_durable(path.parent)
    if how is None:
        return path
    if how == "ok":
        path.write_bytes(GOOD_ROW)
    elif how == "torn":
        path.write_bytes(GOOD_ROW + b'{"torn": ')
    elif how == "garbage":
        path.write_bytes(GOOD_ROW + b"<<<<<<< conflict\n")
    elif how == "undecodable":
        path.write_bytes(GOOD_ROW + b'{"a": "\xff"}\n')
    else:
        path.write_bytes(GOOD_ROW)
        code = errno.EAGAIN if how == "transient" else errno.EACCES

        def boom(_p):
            raise OSError(code, "injected")
        monkeypatch.setattr(jsonl, "_read_bytes", boom)
        monkeypatch.setattr(jsonl.time, "sleep", lambda _s: None)
    return path


@pytest.mark.parametrize("state", sorted(STATE_CELLS))
def test_the_ingest_writer_does_what_the_registry_says_in_every_state(
        monkeypatch, state):
    how, posture, lands = STATE_CELLS[state]
    path = _damaged(monkeypatch, how)
    got = jsonl.posture(path, LEDGER, Writer.INGEST)
    assert got.write is posture
    before = path.read_bytes() if path.exists() else b""
    result = ingest()
    after = path.read_bytes() if path.exists() else b""
    if lands:
        assert result.status == "ack" and len(after) > len(before)
    else:
        assert (result.refusal_class, result.reason) == (
            "retry", "ledger_unreadable")
        assert after == before


@pytest.mark.parametrize("state", sorted(STATE_CELLS))
def test_a_cure_proceeds_on_the_machine_ledger_in_every_state(
        monkeypatch, state):
    how, _posture, _lands = STATE_CELLS[state]
    path = _damaged(monkeypatch, how)
    got = jsonl.posture(path, LEDGER, Writer.CURE)
    assert got.write is WritePosture.PROCEED


# ---- custody needs the whole forget set -------------------------------------

FORGET_HINT = ("run: daimon status to see which project, then in it: daimon "
               "ledger repair events")


def _unreadable_events_bucket():
    bucket = config.checkpoint_dir() / "some-project"
    bucket.mkdir(parents=True, exist_ok=True)
    (bucket / "events.jsonl").write_bytes(b"<<<<<<< conflict\n")
    assert store.forgotten_incomplete() == {"some-project"}


def test_no_custody_while_the_forget_set_cannot_be_known(forgot):
    """A forgotten value must never be acknowledged as bytes because the
    tombstone that names it sits in an events ledger this machine cannot read."""
    _unreadable_events_bucket()
    # the readable part of the set would not have caught it anyway
    got = ingest()
    assert (got.status, got.refusal_class, got.reason) == (
        "refused", "retry", "forget_set_incomplete")
    assert got.hint == FORGET_HINT
    assert not _path().exists()


def test_the_forget_set_incomplete_refusal_comes_before_admit(monkeypatch):
    _unreadable_events_bucket()
    called = []
    monkeypatch.setattr(peer_messages, "admit",
                        lambda *a: called.append(a))
    ingest()
    assert called == []


def test_a_complete_forget_set_still_takes_custody(forgot):
    assert store.forgotten_incomplete() == frozenset()
    assert ingest().status == "ack"


# ---- the residual-value audit reaches the peers ledger -----------------------

def _audited_project():
    from tests import _furniture_seed as seed
    seed.write_cp()
    return seed.PROJECT


def test_the_audit_reports_a_forgotten_value_left_in_the_peers_ledger(
        monkeypatch):
    from daimon_briefing import privacy
    project = _audited_project()
    assert ingest().status == "ack"
    key = normalize.content_key(OPENED["ask"])
    monkeypatch.setattr(store, "forgotten_content_keys",
                        lambda **_k: frozenset({key}))
    found = [f for f in privacy.audit_project(project)["findings"]
             if f["surface"] == "peers-inbound"]
    assert [(f["content_hash"], f["item_id"]) for f in found] == [
        (key, "env-1")]
    assert found[0]["path"] == str(_path())


def test_the_audit_is_clean_once_the_peers_forget_step_has_run(monkeypatch):
    from daimon_briefing import privacy
    project = _audited_project()
    ingest()
    key = normalize.content_key(OPENED["ask"])
    transport_ledger.forget_step(key)
    monkeypatch.setattr(store, "forgotten_content_keys",
                        lambda **_k: frozenset({key}))
    result = privacy.audit_project(project)
    assert [f for f in result["findings"]
            if f["surface"] == "peers-inbound"] == []
    assert str(_path()) not in result["unscannable"]


def test_a_peers_ledger_the_audit_cannot_read_is_unscannable_not_clean(
        monkeypatch):
    from daimon_briefing import privacy
    project = _audited_project()
    ingest()

    def boom(_p):
        raise OSError(errno.EACCES, "injected")
    real = jsonl._read_bytes
    monkeypatch.setattr(jsonl, "_read_bytes",
                        lambda p: boom(p) if p == _path() else real(p))
    assert str(_path()) in privacy.audit_project(project)["unscannable"]


def test_an_absent_peers_ledger_is_not_a_finding_or_a_blind_spot():
    from daimon_briefing import privacy
    result = privacy.audit_project(_audited_project())
    assert not [f for f in result["findings"]
                if f["surface"] == "peers-inbound"]
    assert str(_path()) not in result["unscannable"]


def test_row_content_keys_cover_custody_prose_and_nothing_else():
    body = canon(OPENED)
    row = {"event": "received", "outcome": "bytes",
           "content_type": "daimon.request/1",
           "body_b64": base64.b64encode(body).decode()}
    keys = transport_ledger.row_content_keys(row)
    assert normalize.content_key(OPENED["ask"]) in keys
    assert normalize.content_key(OPENED["why"]) in keys
    assert transport_ledger.row_content_keys(
        {**row, "outcome": "forgotten"}) == set()
    assert transport_ledger.row_content_keys({"event": "held"}) == set()


# ---- the transport's reported identities against the body (#1480) ---------
# The body's closed identity fields are the sender's claim; the flags are the
# transport's. Neither is proven, but they must agree before custody.

AGREE = dict(org="org-marker", sender_person="member-ana",
             recipient_person="member-luis")
BASE_WITHDRAWN = {"v": 1, "org": "org-marker", "requester": "member-ana",
                  "request_id": "q-0123456789ab", "revision": 1,
                  "event_id": "b" * 32, "type": "withdrawn"}


def _refused_and_nothing_written(result, reason):
    assert result.status == transport_ledger.REFUSED
    assert (result.refusal_class, result.reason) == (
        transport_ledger.REJECT, reason)
    assert not _path().exists() or _rows() == []


def test_a_body_org_that_differs_from_the_flag_is_rejected_and_writes_nothing():
    got = ingest(org="org-other", sender_person="member-ana",
                 recipient_person="member-luis")
    _refused_and_nothing_written(got, "org_mismatch")
    # The plain sentence names both values.
    assert "org-marker" in got.hint and "org-other" in got.hint


def test_matching_identities_are_taken_in_custody():
    got = ingest(**AGREE)
    assert got.status == transport_ledger.ACK and got.outcome == "bytes"


def test_a_sender_side_event_from_someone_else_is_rejected():
    got = ingest(**{**AGREE, "sender_person": "member-bob"})
    _refused_and_nothing_written(got, "sender_mismatch")
    assert "member-bob" in got.hint and "member-ana" in got.hint


def test_a_withdrawal_is_a_sender_side_event_too():
    body = canon({**BASE_WITHDRAWN})
    got = ingest(body, **{**AGREE, "sender_person": "member-bob"})
    _refused_and_nothing_written(got, "sender_mismatch")


def test_an_opening_addressed_to_neither_party_is_rejected():
    got = ingest(**{**AGREE, "recipient_person": "member-zed"})
    _refused_and_nothing_written(got, "recipient_mismatch")
    assert "member-zed" in got.hint and "member-luis" in got.hint


def test_an_unreported_sender_does_not_trip_the_sender_check():
    got = ingest(**{**AGREE, "sender_person": None})
    assert got.status == transport_ledger.ACK


def test_an_event_from_the_addressee_checks_the_org_only():
    # Its body names the requester and not the addressee, so which person
    # sent it is not in the bytes (peer_reports._check judges it against the
    # opening). The org is in every body.
    body = canon({**BASE_WITHDRAWN, "type": "accepted"})
    ok = ingest(body, content_type="daimon.answer/1",
                **{**AGREE, "sender_person": "member-luis"})
    assert ok.status == transport_ledger.ACK
    before = _raw()
    bad = ingest(body, content_type="daimon.answer/1",
                 **{**AGREE, "envelope_id": "env-2", "org": "org-x"})
    assert (bad.status, bad.refusal_class, bad.reason) == (
        transport_ledger.REFUSED, transport_ledger.REJECT, "org_mismatch")
    assert _raw() == before


def test_a_signed_act_is_not_cross_checked():
    # Opaque until verified; its sender person is not stored at all.
    vector = next(v for v in VECTORS["vectors"] if "body_act" in v)
    got = ingest(_vector_body(vector), content_type="signed.act",
                 **{**AGREE, "org": "org-whatever",
                    "sender_person": "member-bob"})
    assert got.reason == "awaits_verification"
