"""`api.received_requests(person)`: the openings a person's device reported,
closed tokens only, read from the peers fold (q-a7fbd7a9d0e1, surface 3).

Reported, not proven: a requester here is whoever the transport said sent the
opening. The read moves nothing and carries no remote prose."""
import json

import pytest

from daimon_briefing import api, peer_reports, transport_ledger
from tests.test_peer_messages import BASE, OPENED, canon
from tests.test_peer_reports import _row, answer, opened
from tests.test_transport_ledger import (_forgotten, _vector, _vector_body,
                                         forgot, ingest)  # noqa: F401

SENTINEL = "zq-sentinel-prose-9f31"
FIELDS = ("org", "requester", "addressee", "request_id", "revision")


def _put(*rows):
    """Rows straight into the peers ledger, for states a fold judges."""
    path = transport_ledger.ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as handle:
        for row in rows:
            handle.write(json.dumps(row).encode() + b"\n")


def _revised(revision, *, addressee="member-luis", envelope=None, **over):
    obj = {**OPENED, "type": "revised", "revision": revision,
           "addressee": addressee, "event_id": f"{revision:x}" * 32}
    return _row("daimon.request/1", obj, sender="member-ana",
                recipient=addressee,
                envelope=envelope or f"env-rev-{revision}", **over)


def _open(**over):
    return opened(sender="member-ana", recipient="member-luis", **over)


def test_a_valid_opening_is_returned_with_exactly_the_five_closed_fields():
    assert ingest().status == "ack"
    (ref,) = api.received_requests("member-ana")
    assert ref._fields == FIELDS
    assert ref == api.PeerRequestRef(
        org="org-marker", requester="member-ana", addressee="member-luis",
        request_id=BASE["request_id"], revision=1)


def test_another_requesters_openings_are_not_returned():
    ingest()
    assert api.received_requests("member-bea") == ()


def test_a_revised_opening_yields_its_highest_valid_revision_once():
    _put(_open(), _revised(2), _revised(3))
    (ref,) = api.received_requests("member-ana")
    assert ref.revision == 3


def test_a_revision_that_changes_the_addressee_is_invalid_and_not_counted():
    _put(_open(), _revised(2, addressee="member-eve"))
    (ref,) = api.received_requests("member-ana")
    assert (ref.revision, ref.addressee) == (1, "member-luis")


def test_a_report_from_someone_who_is_not_the_requester_is_not_returned():
    _put(opened(sender="mallory", recipient="member-luis"))
    assert api.received_requests("member-ana") == ()
    assert api.received_requests("mallory") == ()


def test_an_opening_two_bodies_claim_one_event_id_for_is_not_returned():
    other = {**OPENED, "ask": "a different ask"}
    _put(_open(), _row("daimon.request/1", other, sender="member-ana",
                       recipient="member-luis", envelope="env-2"))
    assert api.received_requests("member-ana") == ()


def test_conflicting_openings_naming_two_addressees_are_not_returned():
    other = {**OPENED, "addressee": "member-eve", "event_id": "9" * 32}
    _put(_open(), _row("daimon.request/1", other, sender="member-ana",
                       recipient="member-eve", envelope="env-2"))
    assert api.received_requests("member-ana") == ()


def test_a_report_whose_opening_has_not_arrived_is_not_an_opening():
    _put(answer("accepted"))
    assert api.received_requests("member-ana") == ()


def test_a_request_with_conflicting_verdicts_is_not_returned_as_answerable():
    _put(_open(), answer("accepted", 1, event_id="1" * 32),
         answer("rejected", 1, event_id="2" * 32, envelope="env-rej"))
    assert api.received_requests("member-ana") == ()


def test_a_request_with_one_verdict_is_still_returned():
    _put(_open(), answer("accepted", 1, event_id="1" * 32))
    assert [r.request_id for r in api.received_requests("member-ana")] == [
        BASE["request_id"]]


def test_two_orgs_with_one_request_id_are_two_requests():
    other = {**OPENED, "org": "org-second", "event_id": "6" * 32}
    _put(_open(), _row("daimon.request/1", other, sender="member-ana",
                       recipient="member-luis", org="org-second",
                       envelope="env-2"))
    got = api.received_requests("member-ana")
    assert [r.org for r in got] == ["org-marker", "org-second"]


def test_no_prose_reaches_the_result():
    ingest(canon({**OPENED, "ask": SENTINEL, "why": SENTINEL}))
    got = api.received_requests("member-ana")
    assert got and SENTINEL not in repr(got)


def test_a_forgotten_report_still_yields_its_closed_fields_and_no_prose(forgot):  # noqa: F811
    vector = _vector("prose the local person forgot")
    forgot |= _forgotten(vector)
    body = json.loads(_vector_body(vector))
    assert ingest(_vector_body(vector)).outcome == "forgotten"
    (ref,) = api.received_requests(body["requester"])
    assert ref._fields == FIELDS and ref.addressee == body["addressee"]
    assert body["ask"] not in repr(ref)


def test_a_tenant_scoped_host_is_refused(monkeypatch):
    ingest()
    monkeypatch.setenv("DAIMON_TENANT_SCOPED", "1")
    with pytest.raises(api.ReceivedRequestsError, match="tenant"):
        api.received_requests("member-ana")


@pytest.mark.parametrize("damage", (b"not json\n", b'{"torn'))
def test_an_unreadable_or_torn_ledger_raises_never_an_empty_tuple(damage):
    ingest()
    with transport_ledger.ledger_path().open("ab") as handle:
        handle.write(damage)
    with pytest.raises(api.ReceivedRequestsError, match="peers-inbound"):
        api.received_requests("member-ana")


def test_a_fold_that_raises_is_an_error_not_an_empty_tuple(monkeypatch):
    ingest()

    def boom(_rows):
        raise RuntimeError("secret detail")
    monkeypatch.setattr(peer_reports, "fold", boom)
    with pytest.raises(api.ReceivedRequestsError) as err:
        api.received_requests("member-ana")
    assert "RuntimeError" in str(err.value)
    assert "secret detail" not in str(err.value)


def test_an_absent_or_empty_healthy_ledger_is_an_empty_tuple():
    assert api.received_requests("member-ana") == ()
    transport_ledger.ledger_path().parent.mkdir(parents=True, exist_ok=True)
    transport_ledger.ledger_path().write_bytes(b"")
    assert api.received_requests("member-ana") == ()


def test_the_read_changes_nothing_on_disk():
    ingest()
    before = transport_ledger.ledger_path().read_bytes()
    api.received_requests("member-ana")
    assert transport_ledger.ledger_path().read_bytes() == before


def test_the_names_are_exported():
    for name in ("received_requests", "PeerRequestRef",
                 "ReceivedRequestsError"):
        assert name in api.__all__
