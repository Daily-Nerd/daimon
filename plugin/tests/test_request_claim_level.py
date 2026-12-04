"""#1480 stage 3: the request fold derives the claim level of the verdict that
stands, by calling `authority.claim_of_row`, and every renderer reads it."""
import json

import pytest

from daimon_briefing import authority, requests
from daimon_briefing.authority import Claim

from ._fold import fold_rows
from .test_authority_claim import ACT, REQUEST, _checker, _proof

Q_ID = REQUEST["request_id"]
ASK = REQUEST["ask"]


def _opened():
    row = requests._stamp("opened", Q_ID, "cli-tty")
    row.update({"to": "p-recipient", "ask": ASK, "why": "because"})
    row["order"] = 1  # before every verdict, whatever order they are built in
    return row


def _verdict(event="accepted", channel="cli-tty", **extra):
    row = requests._stamp(event, Q_ID, channel)
    row.update(extra)
    return row


def _fold(*rows, check=None):
    # One project holding both roles (#1346): the ask is addressed to the
    # composer's own bucket, so its own verdict rows are the recipient's.
    return fold_rows([_opened(), *rows], check=check,
                     home_slugs=frozenset({"p-recipient"}))[Q_ID]


def test_a_hand_written_level_field_folds_unproven():
    for field in ("claim", "level", "claim_level", "verdict_claim"):
        record = _fold(_verdict(**{field: "proven"}), check=_checker())
        assert record["verdict_claim"] == "unproven", field


def test_a_hand_written_level_does_not_lift_a_row_whose_proof_fails():
    record = _fold(_verdict(claim="proven", proof=_proof(ACT + "x")),
                   check=_checker())
    assert record["verdict_claim"] == "unproven"


def test_tampered_proof_bytes_fold_unproven():
    record = _fold(_verdict(proof=_proof(ACT[:-2] + "AA")), check=_checker())
    assert record["verdict_claim"] == "unproven"


def test_valid_proof_through_the_injected_checker_folds_proven():
    record = _fold(_verdict(proof=_proof()), check=_checker())
    assert record["verdict_claim"] == "proven"


def test_with_no_checker_even_valid_proof_folds_unproven():
    assert _fold(_verdict(proof=_proof()))["verdict_claim"] == "unproven"


def test_proof_signed_for_the_accept_does_not_prove_a_reject():
    record = _fold(_verdict("rejected", proof=_proof()), check=_checker())
    assert record["state"] == "rejected"
    assert record["verdict_claim"] == "unproven"


def test_an_agent_verdict_the_fold_does_not_land_shows_no_level():
    record = _fold(_verdict(channel="cli-agent", claim="proven",
                            proof=_proof()), check=_checker())
    assert record["state"] == "open"
    assert record["verdict_claim"] is None


def test_a_personal_row_never_counts_toward_an_org_decision(monkeypatch):
    monkeypatch.setitem(authority.VERIFIERS, "person-keys",
                        (Claim.PERSONAL, lambda act, decision, check: True))
    personal = _fold(_verdict(proof=_proof(kind="person-keys")))
    proven = _fold(_verdict(proof=_proof()), check=_checker())
    assert personal["verdict_claim"] == "personal"
    assert not authority.counts_toward_org(
        Claim[personal["verdict_claim"].upper()])
    assert authority.counts_toward_org(Claim[proven["verdict_claim"].upper()])


def test_the_level_shown_is_that_of_the_verdict_that_stands():
    first = _verdict(proof=_proof(), note="first")
    late = _verdict("accepted", note="late")
    late["order"] = first["order"] + 10
    record = _fold(first, late, check=_checker())
    assert record["note"] == "first"
    assert record["verdict_claim"] == "proven"


def test_the_level_is_folded_json_text_not_a_number():
    record = _fold(_verdict())
    assert json.loads(json.dumps(record))["verdict_claim"] == "unproven"


# ---- renderers read the folded value --------------------------------------

def _record(claim, by="human"):
    return {"request_id": Q_ID, "state": "accepted", "accepted_by": by,
            "verdict_claim": claim, "to": "p-recipient", "ask": ASK,
            "why": "w", "kind": "work"}


@pytest.mark.parametrize("claim, by, text", [
    ("unproven", "human", "human (unproven)"),
    ("personal", "human", "human (personal)"),
    ("proven", "human", "human (proven)"),
    ("agent", "agent", "agent"),
])
def test_the_one_label(claim, by, text):
    assert requests.accepted_label(_record(claim, by)) == text


def _folded(**extra):
    return _fold(_verdict(**extra), check=_checker())


def test_request_list_card_says_the_level_of_a_human_accept():
    from daimon_briefing.cli import request as cli_request
    plain = "\n".join(cli_request._request_lines(_fold(_verdict())))
    assert "  Accepted by: human (unproven)" in plain
    proven = "\n".join(cli_request._request_lines(_folded(proof=_proof())))
    assert "  Accepted by: human (proven)" in proven


def test_inbox_card_says_the_level_of_a_human_accept():
    from daimon_briefing.cli import request as cli_request
    card = "\n".join(cli_request._inbox_lines(_fold(_verdict())))
    assert "  Accepted by: human (unproven)" in card


def test_inject_verdict_line_says_the_level_of_a_human_accept():
    from daimon_briefing.cli import request as cli_request
    head = cli_request._verdict_inject_lines(_fold(_verdict()))[0]
    assert "accepted (by human, unproven)" in head
    head = cli_request._verdict_inject_lines(_folded(proof=_proof()))[0]
    assert "accepted (by human, proven)" in head


def test_the_agent_label_never_carries_a_human_level():
    record = _record("agent", "agent")
    assert requests.verdict_state_label(record, "accepted") \
        == "accepted (by agent)"
    assert requests.accepted_label(record) == "agent"


def test_a_rejected_record_keeps_its_plain_state_word():
    record = _fold(_verdict("rejected"))
    assert requests.verdict_state_label(record, "rejected") == "rejected"
    assert record["verdict_claim"] == "unproven"


def test_the_json_rows_a_host_reads_carry_the_folded_level():
    """`requests_inbox` returns the folded rows as JSON, so a host reads the
    same `verdict_claim` the CLI card prints, with no renderer of its own."""
    row = json.loads(json.dumps(_fold(_verdict())))
    assert row["verdict_claim"] == "unproven"
    assert requests.accepted_label(row) == "human (unproven)"
