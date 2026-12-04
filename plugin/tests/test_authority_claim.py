"""#1480 stage 1: a human row's claim level is derived from the proof stored on
the row and re-checked here, never read from a field the row states.

The scale is `agent < unproven < personal < proven`. The checker is faked: a
callable that answers like `handsal recheck-act` for the one act it knows.
"""
import copy

import pytest

from daimon_briefing import authority
from daimon_briefing.authority import Claim

from tests._handsal_acts import ACCEPTED_ACTS

ACT = ACCEPTED_ACTS["ok.approve"]


def _answer(reason="ok", *, rechecked=True):
    return {"class": "apple-se-bio", "not_proven": [], "reason": reason,
            "receipt_id": "x", "rechecked": rechecked}


def _checker(answer=None):
    """Answers for ACT only; any other bytes are not a valid act."""
    given = _answer() if answer is None else answer

    def check(act):
        if act == ACT:
            return given
        return _answer("bad_signature", rechecked=False)
    return check


def _row(channel="cli-tty", **extra):
    return {"request_id": "q-000000000001", "event": "accepted",
            "channel": channel, **extra}


def _proof(act=ACT, kind="handsal-act"):
    return {"kind": kind, "bytes": act}


def test_the_scale_is_ordered_agent_unproven_personal_proven():
    assert Claim.AGENT < Claim.UNPROVEN < Claim.PERSONAL < Claim.PROVEN


@pytest.mark.parametrize("field", ["claim", "level", "claim_level",
                                   "authority_level"])
def test_a_hand_written_level_field_folds_unproven(field):
    for stated in ("proven", "personal", 3, 2):
        row = _row(**{field: stated})
        assert authority.claim_of_row("requests", row, check=_checker()) \
            is Claim.UNPROVEN


def test_a_hand_written_level_does_not_lift_a_row_whose_proof_fails():
    row = _row(claim="proven", proof=_proof(ACT + "x"))
    assert authority.claim_of_row("requests", row, check=_checker()) \
        is Claim.UNPROVEN


def test_a_row_with_no_proof_folds_unproven():
    assert authority.claim_of_row("requests", _row(), check=_checker()) \
        is Claim.UNPROVEN


def test_tampered_proof_bytes_fold_unproven():
    row = _row(proof=_proof(ACT[:-2] + "AA"))
    assert authority.claim_of_row("requests", row, check=_checker()) \
        is Claim.UNPROVEN


def test_valid_proof_with_a_rechecking_checker_folds_proven():
    row = _row(proof=_proof())
    assert authority.claim_of_row("requests", row, check=_checker()) \
        is Claim.PROVEN


@pytest.mark.parametrize("answer", [
    _answer(rechecked=False),
    _answer("expired", rechecked=False),
    _answer("pin_missing", rechecked=False),
    {"reason": "ok"},
    {"error": "ok", "rechecked": True},
    "not an answer",
    authority.CheckerFailure.BINARY_MISSING,
])
def test_any_other_checker_answer_folds_unproven(answer):
    row = _row(proof=_proof())
    assert authority.claim_of_row("requests", row,
                                  check=_checker(answer)) is Claim.UNPROVEN


def test_with_no_checker_available_nothing_is_proven():
    row = _row(proof=_proof())
    assert authority.claim_of_row("requests", row) is Claim.UNPROVEN


@pytest.mark.parametrize("proof", [
    "a string", ["list"], {"kind": "handsal-act"}, {"bytes": ACT},
    {"kind": "handsal-act", "bytes": 5}, {"kind": 7, "bytes": ACT},
    {"kind": "no-such-verifier", "bytes": ACT},
])
def test_a_malformed_or_unknown_kind_of_proof_folds_unproven(proof):
    row = _row(proof=proof)
    assert authority.claim_of_row("requests", row, check=_checker()) \
        is Claim.UNPROVEN


@pytest.mark.parametrize("proof", [None, _proof(), {"kind": "x"}])
def test_an_agent_row_folds_agent_whatever_proof_it_carries(proof):
    row = _row("cli-agent", claim="proven")
    if proof is not None:
        row["proof"] = proof
    assert authority.claim_of_row("requests", row, check=_checker()) \
        is Claim.AGENT


def test_personal_has_no_verifier_so_personal_proof_folds_unproven():
    assert "personal" not in {
        claim.name.lower() for claim, _ in authority.VERIFIERS.values()}
    row = _row(proof=_proof(kind="person-keys"))
    assert authority.claim_of_row("requests", row, check=_checker()) \
        is Claim.UNPROVEN


def test_the_verifier_table_is_the_only_place_a_kind_is_decided():
    assert set(authority.VERIFIERS) == {"handsal-act"}
    claim, _verify = authority.VERIFIERS["handsal-act"]
    assert claim is Claim.PROVEN


def test_a_row_of_no_known_tier_has_no_claim():
    assert authority.claim_of_row("requests", {"channel": "nope"}) is None
    assert authority.claim_of_row("requests", {}) is None


def test_the_events_ledger_reads_its_source_not_a_channel():
    assert authority.claim_of_row(
        "events", {"source": "agent", "proof": _proof()},
        check=_checker()) is Claim.AGENT
    assert authority.claim_of_row(
        "events", {"source": "cli", "proof": _proof()},
        check=_checker()) is Claim.PROVEN


def test_human_means_at_least_unproven():
    assert not authority.is_human_claim(Claim.AGENT)
    for level in (Claim.UNPROVEN, Claim.PERSONAL, Claim.PROVEN):
        assert authority.is_human_claim(level)
    assert not authority.is_human_claim(None)


def test_only_a_proven_claim_counts_toward_an_org_decision():
    admitted = [level for level in Claim
                if authority.counts_toward_org(level)]
    assert admitted == [Claim.PROVEN]
    assert not authority.counts_toward_org(None)


def test_the_tier_answer_is_unchanged_by_proof():
    row = _row(proof=_proof())
    before = copy.deepcopy(row)
    assert authority.of_row("requests", row) == "human"
    authority.claim_of_row("requests", row, check=_checker())
    assert row == before
