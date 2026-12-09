"""`api.received_request_text(...)`: the prose of one received opening, behind
a declared act and a durable read receipt.

The act is declared by the host, never proven by daimon: the receipt says so.
Nothing is returned unless the receipt row is on disk first."""
import hashlib
import json

import pytest

from daimon_briefing import (api, authority, jsonl, peer_reports,
                             transport_ledger)
from daimon_briefing.surfaces import WritePosture
from tests.test_peer_messages import BASE, OPENED, canon
from tests.test_peer_reports import _row, answer
from tests.test_transport_ledger import (_forgotten, _vector, _vector_body,
                                         forgot, ingest)  # noqa: F401

ORG, WHO, ID = "org-marker", "member-ana", BASE["request_id"]
ACT = "host-act-0001"


def _put(*rows):
    path = transport_ledger.ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as handle:
        for row in rows:
            handle.write(json.dumps(row).encode() + b"\n")


def _rows():
    return jsonl.read(transport_ledger.ledger_path()).rows


def _receipts():
    return [r for r in _rows() if r.get("event") == "read"]


def _revised(revision, ask, *, event_id=None, envelope=None):
    obj = {**OPENED, "type": "revised", "revision": revision, "ask": ask,
           "event_id": event_id or f"{revision:x}" * 32}
    return _row("daimon.request/1", obj, sender=WHO, recipient="member-luis",
                envelope=envelope or f"env-rev-{revision}")


def _read(revision=1, act=ACT, *, org=ORG, requester=WHO, request_id=ID):
    return api.received_request_text(org, requester, request_id, revision,
                                     act=act)


def _reason(**kw):
    with pytest.raises(api.ReceivedTextError) as err:
        _read(**kw)
    return err.value.reason


# ---- the read ----------------------------------------------------------------

def test_the_exact_prose_of_that_revision_is_returned_with_its_digest():
    ingest()
    got = _read()
    assert got.org == ORG and got.requester == WHO and got.request_id == ID
    assert got.revision == 1 and got.event == "opened"
    assert dict(got.fields) == {"ask": OPENED["ask"], "why": OPENED["why"]}
    assert got.body_sha256 == hashlib.sha256(canon(OPENED)).hexdigest()


def test_fields_are_read_only_and_carry_no_closed_field():
    ingest()
    got = _read()
    with pytest.raises(TypeError):
        got.fields["ask"] = "changed"  # type: ignore[index]
    assert not set(got.fields) & {"org", "requester", "addressee",
                                  "request_id", "revision", "event_id"}


def test_a_revision_reads_its_own_text_not_the_highest():
    _put(_row("daimon.request/1", OPENED, sender=WHO, recipient="member-luis"),
         _revised(2, "the second ask"))
    assert _read(1).fields["ask"] == OPENED["ask"]
    second = _read(2)
    assert (second.event, second.fields["ask"]) == ("revised",
                                                    "the second ask")


def test_one_durable_receipt_names_the_act_and_what_was_read():
    ingest()
    got = _read()
    (receipt,) = _receipts()
    assert receipt["act"] == ACT
    assert (receipt["org"], receipt["requester"], receipt["request_id"],
            receipt["revision"]) == (ORG, WHO, ID, 1)
    assert receipt["body_sha256"] == got.body_sha256
    assert "ts" in receipt
    assert OPENED["ask"] not in json.dumps(receipt)


def test_the_receipt_claims_only_that_the_host_declared_the_act():
    """The growth point: today the claim is "declared", always. A signed act
    checked through `authority.VERIFIERS` will write a level here; rows
    written today stay valid as they are."""
    ingest()
    _read()
    assert _receipts()[0]["claim"] == "declared"
    assert peer_reports.act_claim(ACT) == "declared"


@pytest.mark.parametrize("kind", sorted(authority.VERIFIERS))
def test_an_act_that_names_a_verifier_kind_is_refused_until_it_is_checked(kind):
    ingest()
    assert _reason(act=f"{kind}:abc") == "bad_act"
    assert _receipts() == []


# ---- refusals: a closed reason, no text, no receipt -------------------------

def _damage():
    ingest()
    with transport_ledger.ledger_path().open("ab") as handle:
        handle.write(b"not json\n")


def _conflict():
    _put(_row("daimon.request/1", OPENED, sender=WHO, recipient="member-luis"),
         answer("accepted", 1, event_id="1" * 32),
         answer("rejected", 1, event_id="2" * 32, envelope="env-rej"))


def _ambiguous():
    other = {**OPENED, "ask": "a different ask", "event_id": "9" * 32}
    _put(_row("daimon.request/1", OPENED, sender=WHO, recipient="member-luis"),
         _row("daimon.request/1", other, sender=WHO,
              recipient="member-luis", envelope="env-2"))


def _inconsistent():
    other = {**OPENED, "ask": "a different ask"}
    _put(_row("daimon.request/1", OPENED, sender=WHO, recipient="member-luis"),
         _row("daimon.request/1", other, sender=WHO,
              recipient="member-luis", envelope="env-2"))


def _tenant(monkeypatch):
    ingest()
    monkeypatch.setenv("DAIMON_TENANT_SCOPED", "1")


@pytest.mark.parametrize("reason,arrange,call", (
    ("tenant_scoped", _tenant, {}),
    ("ledger_unreadable", lambda mp: _damage(), {}),
    ("no_such_request", lambda mp: ingest(), {"request_id": "q-missing"}),
    ("no_such_request", lambda mp: ingest(), {"org": "org-other"}),
    ("no_such_request", lambda mp: None, {}),
    ("no_such_revision", lambda mp: ingest(), {"revision": 9}),
    ("no_such_revision", lambda mp: ingest(), {"revision": "1"}),
    ("conflict", lambda mp: _conflict(), {}),
    ("ambiguous", lambda mp: _ambiguous(), {}),
    ("ambiguous", lambda mp: _inconsistent(), {}),
    ("bad_act", lambda mp: ingest(), {"act": ""}),
    ("bad_act", lambda mp: ingest(), {"act": "has space"}),
    ("bad_act", lambda mp: ingest(), {"act": "x" * 129}),
    ("bad_act", lambda mp: ingest(), {"act": None}),
    ("bad_act", lambda mp: ingest(), {"act": 7}),
))
def test_each_refusal_has_its_reason_and_writes_no_receipt(
        reason, arrange, call, monkeypatch):
    arrange(monkeypatch)
    path = transport_ledger.ledger_path()
    before = path.read_bytes() if path.exists() else None
    assert _reason(**call) == reason
    after = path.read_bytes() if path.exists() else None
    assert after == before


def test_a_forgotten_opening_has_no_text_to_give(forgot):  # noqa: F811
    vector = _vector("prose the local person forgot")
    forgot |= _forgotten(vector)
    body = json.loads(_vector_body(vector))
    assert ingest(_vector_body(vector)).outcome == "forgotten"
    path = transport_ledger.ledger_path()
    before = path.read_bytes()
    with pytest.raises(api.ReceivedTextError) as err:
        api.received_request_text(body["org"], body["requester"],
                                  body["request_id"], body["revision"],
                                  act=ACT)
    assert err.value.reason == "forgotten"
    assert path.read_bytes() == before


def test_the_error_is_a_received_requests_error():
    assert issubclass(api.ReceivedTextError, api.ReceivedRequestsError)


# ---- fail closed -------------------------------------------------------------

def test_a_receipt_that_cannot_be_written_returns_no_text(monkeypatch):
    ingest()
    path = transport_ledger.ledger_path()
    before = path.read_bytes()

    def boom(*a, **k):
        raise OSError(28, "no space")
    monkeypatch.setattr(jsonl, "append", boom)
    assert _reason() == "receipt_failed"
    assert path.read_bytes() == before


def test_a_ledger_lock_that_cannot_be_taken_returns_no_text(monkeypatch):
    ingest()
    import contextlib

    @contextlib.contextmanager
    def busy(_path):
        yield False
    monkeypatch.setattr(jsonl, "dir_lock", busy)
    assert _reason() == "receipt_failed"
    assert _receipts() == []


# ---- what a receipt must not disturb -----------------------------------------

def test_read_rows_change_no_fold_list_or_metadata_output():
    ingest()
    folded = peer_reports.fold(_rows())
    meta, line = peer_reports.metadata(folded), peer_reports.count_line(folded)
    refs = api.received_requests(WHO)
    for _ in range(2):
        _read()
    assert len(_receipts()) == 2
    after = peer_reports.fold(_rows())
    assert peer_reports.metadata(after) == meta
    assert peer_reports.count_line(after) == line
    assert api.received_requests(WHO) == refs
    assert peer_reports.status_fact()["taken"] == 1


def test_repair_leaves_read_rows_alone():
    ingest()
    _read()
    before = transport_ledger.ledger_path().read_bytes()
    report = transport_ledger.repair()
    assert report.outcome == "nothing"
    assert transport_ledger.ledger_path().read_bytes() == before


def test_forget_keeps_read_rows_and_scrubs_the_prose_row():
    ingest()
    _read()
    from daimon_briefing import normalize
    key = next(iter(normalize.content_keys(OPENED["ask"])))
    transport_ledger.forget_step(key)
    rows = _rows()
    assert [r["event"] for r in rows].count("read") == 1
    (custody,) = [r for r in rows if r["event"] == "received"]
    assert custody["outcome"] == "forgotten"
    assert _reason() == "forgotten"


def test_a_fold_that_raises_is_ledger_unreadable_and_leaks_nothing(monkeypatch):
    ingest()

    def boom(_rows):
        raise RuntimeError("secret detail")
    monkeypatch.setattr(peer_reports, "fold", boom)
    with pytest.raises(api.ReceivedTextError) as err:
        _read()
    assert err.value.reason == "ledger_unreadable"
    assert "secret detail" not in str(err.value)
    assert _receipts() == []


def test_an_opening_with_no_prose_is_never_returned_as_empty_text():
    bare = {k: v for k, v in OPENED.items() if k not in ("ask", "why")}
    _put(_row("daimon.request/1", bare, sender=WHO, recipient="member-luis"))
    assert _reason() == "no_such_revision"
    assert _receipts() == []


def test_a_ledger_the_ingest_writer_may_not_append_to_returns_no_text(monkeypatch):
    ingest()
    real = jsonl.posture

    def refused(*a, **k):
        return real(*a, **k)._replace(write=WritePosture.REFUSE)
    monkeypatch.setattr(jsonl, "posture", refused)
    assert _reason() == "receipt_failed"
    assert _receipts() == []
