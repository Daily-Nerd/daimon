"""D1 slice 4: the fold of what other people's machines sent, and its display.

The fold reads `.peers/inbound.jsonl` rows only and moves nothing: a report is
what a device said, reported through the transport and not proven. Its meaning
is a pure function of the stored set (R2), so every test that builds a fold
also builds it in the reverse arrival order. Remote prose reaches a reader
only on the human channel (R7): every renderer takes `human` with no default.
"""
import base64
import hashlib
import itertools
import json

import pytest

from daimon_briefing import peer_messages, peer_reports, requests
from tests.test_peer_messages import BASE, OPENED, canon

REPORTED = "(reported through daimon transport, not proven)"
ASK = OPENED["ask"]
WHY = OPENED["why"]


def _row(content_type, obj, *, sender="ana", envelope="env-1", recipient="luis",
         org="org-marker", outcome="bytes", closed=None, received="2026-12-02T10:00:00Z",
         sender_kid="K" * 43):
    body = canon(obj)
    row = {"event": "received", "envelope_id": envelope, "org": org,
           "sender_kid": sender_kid, "recipient_kid": "R" * 43,
           "recipient_person": recipient, "content_type": content_type,
           "received_at": received,
           "body_sha256": hashlib.sha256(body).hexdigest(),
           "outcome": outcome}
    if sender is not None:
        row["sender_person"] = sender
    if outcome == "bytes":
        row["body_b64"] = base64.b64encode(body).decode()
    else:
        row["closed"] = closed
    return row


def opened(**over):
    return _row("daimon.request/1", {**OPENED, **over.pop("obj", {})}, **over)


def answer(kind, revision=1, *, note=None, sender="member-luis",
           recipient="member-ana",
           envelope=None, event_id=None, **over):
    obj = {**BASE, "type": kind, "revision": revision,
           "event_id": event_id or ("c" * 31 + str(revision))}
    if note:
        obj["note"] = note
    return _row("daimon.answer/1", obj, sender=sender, recipient=recipient,
                envelope=envelope or f"env-{kind}-{revision}", **over)


def done(evidence="the proof", revision=1, *, sender="member-luis",
         recipient="member-ana"):
    obj = {**BASE, "type": "done", "revision": revision, "evidence": evidence,
           "event_id": "d" * 32}
    return _row("daimon.done/1", obj, sender=sender, recipient=recipient,
                envelope="env-done")


def held(envelope="env-h", reason="secret_pattern", **over):
    row = {"event": "held", "envelope_id": envelope, "org": "org-marker",
           "sender_kid": "K" * 43, "sender_person": "ana",
           "recipient_kid": "R" * 43, "recipient_person": "luis",
           "content_type": "daimon.request/1",
           "received_at": "2026-12-02T09:00:00Z",
           "body_sha256": "f" * 64, "reason": reason,
           "admission_epoch": "peer-admission-2", "closed": {
               "addressee": "member-luis"}, "fields": ["ask"]}
    row.update(over)
    return row


def fold(*rows):
    return peer_reports.fold(list(rows))


def only_group(folded):
    (group,) = folded.groups
    return group


def reasons(group):
    return {(r.event, r.revision): (r.state, r.reason) for r in group.reports}


# ---- order never matters (R2) ---------------------------------------------

def test_any_arrival_order_folds_the_same():
    rows = [opened(), answer("needs_info", 1), answer("accepted", 2),
            done(revision=2), held(), opened(envelope="env-dup")]
    base = peer_reports.fold(rows)
    for perm in itertools.islice(itertools.permutations(rows), 40):
        assert peer_reports.fold(list(perm)) == base


# ---- identity, custody beats hold, forgotten beats bytes ------------------

def test_the_same_body_under_two_envelopes_is_one_report():
    folded = fold(opened(envelope="e1"), opened(envelope="e2"))
    group = only_group(folded)
    (report,) = group.reports
    assert report.envelopes == ("e1", "e2")
    assert folded.taken == 1


def test_custody_beats_a_hold_of_the_same_envelope_and_body():
    body = canon(OPENED)
    digest = hashlib.sha256(body).hexdigest()
    folded = fold(opened(), held(envelope="env-1", body_sha256=digest))
    assert folded.held == () and folded.taken == 1


def test_a_hold_of_another_envelope_stays_visible():
    folded = fold(opened(), held(envelope="other"))
    assert [h.envelope_id for h in folded.held] == ["other"]
    assert folded.taken == 1 and len(folded.held) == 1


def test_a_hold_seen_in_two_epochs_is_one_held_message_with_both_reasons():
    folded = fold(held(reason="secret_pattern"),
                  held(reason="unsupported_body",
                       admission_epoch="peer-admission-9",
                       received_at="2026-12-03T09:00:00Z"))
    (one,) = folded.held
    assert one.reasons == ("secret_pattern", "unsupported_body")
    assert one.received_at == "2026-12-02T09:00:00Z"
    assert one.epochs == ("peer-admission-2", "peer-admission-9")


def test_forgotten_beats_bytes_for_one_report():
    body = canon(OPENED)
    forgotten = _row("daimon.request/1", OPENED, outcome="forgotten",
                     envelope="e2", closed={
                         k: v for k, v in OPENED.items()
                         if k not in ("ask", "why")})
    folded = fold(opened(envelope="e1"), forgotten)
    (report,) = only_group(folded).reports
    assert report.outcome == "forgotten" and report.prose == {}
    assert report.closed["addressee"] == "member-luis"
    assert hashlib.sha256(body).hexdigest() == report.identity[1]


def test_a_forgotten_row_keeps_the_addressee_so_it_is_still_judged():
    forgotten = _row("daimon.request/1", OPENED, outcome="forgotten",
                     sender="member-ana", recipient="member-luis",
                     closed={k: v for k, v in OPENED.items()
                             if k not in ("ask", "why")})
    group = only_group(fold(forgotten, answer(
        "accepted", sender="member-luis", recipient="member-ana")))
    states = reasons(group)
    assert states[("opened", 1)][0] == "valid"


# ---- validity follows EVENT_ROLE ------------------------------------------

def test_every_daimon_event_type_has_a_role_in_the_one_table():
    for events in peer_messages.CONTENT_TYPES.values():
        for event in events:
            assert event in requests.EVENT_ROLE


def test_a_sender_role_event_is_valid_only_from_the_requester():
    good = only_group(fold(opened(sender="member-ana",
                                  recipient="member-luis")))
    assert good.reports[0].state == "valid"
    bad = only_group(fold(opened(sender="mallory")))
    assert bad.reports[0].state == "invalid"
    assert "requester" in bad.reports[0].reason


def test_a_recipient_role_event_is_valid_only_from_the_addressee():
    rows = [opened(sender="member-ana", recipient="member-luis"),
            answer("accepted", sender="member-luis", recipient="member-ana")]
    group = only_group(fold(*rows))
    assert reasons(group)[("accepted", 1)] == ("valid", "")
    bad = only_group(fold(opened(sender="member-ana", recipient="member-luis"),
                          answer("accepted", sender="member-ana",
                                 recipient="member-ana")))
    state, reason = reasons(bad)[("accepted", 1)]
    assert state == "invalid" and "addressee" in reason


def test_an_either_role_event_is_valid_from_either_party_and_no_one_else():
    def reply(sender):
        obj = {**BASE, "type": "replied", "revision": 1, "note": "n",
               "event_id": "e" * 32}
        return _row("daimon.reply/1", obj, sender=sender,
                    envelope=f"r-{sender}", recipient="member-luis")
    group = only_group(fold(opened(sender="member-ana",
                                   recipient="member-luis"),
                            reply("member-ana"), reply("member-luis"),
                            reply("mallory")))
    got = {r.sender_person: r.state for r in group.reports
           if r.event == "replied"}
    assert got == {"member-ana": "valid", "member-luis": "valid",
                   "mallory": "invalid"}


def test_a_report_for_a_request_whose_opening_has_not_arrived_is_waiting():
    group = only_group(fold(answer("accepted", sender="member-luis",
                                   recipient="member-ana")))
    (report,) = group.reports
    assert report.state == "waiting" and group.addressee is None


def test_a_receiver_who_is_neither_party_is_invalid():
    group = only_group(fold(opened(sender="member-ana",
                                   recipient="stranger")))
    state, reason = reasons(group)[("opened", 1)]
    assert state == "invalid" and "not addressed" in reason


def test_a_body_whose_org_is_not_the_envelopes_is_invalid():
    group = only_group(fold(opened(sender="member-ana",
                                   org="another-org")))
    state, reason = reasons(group)[("opened", 1)]
    assert state == "invalid" and "org" in reason


def test_a_report_with_no_reported_sender_is_invalid():
    group = only_group(fold(opened(sender=None)))
    assert group.reports[0].state == "invalid"


def test_an_addressee_changed_by_a_revision_is_invalid():
    revised = {**OPENED, "type": "revised", "revision": 2,
               "addressee": "member-eve", "event_id": "b" * 32}
    group = only_group(fold(
        opened(sender="member-ana", recipient="member-luis"),
        _row("daimon.request/1", revised, sender="member-ana",
             recipient="member-luis", envelope="env-rev")))
    state, reason = reasons(group)[("revised", 2)]
    assert state == "invalid" and "addressee changed by a revision" in reason
    assert group.addressee == "member-luis"


def test_a_revision_that_keeps_the_addressee_is_valid():
    revised = {**OPENED, "type": "revised", "revision": 2,
               "event_id": "b" * 32}
    group = only_group(fold(
        opened(sender="member-ana", recipient="member-luis"),
        _row("daimon.request/1", revised, sender="member-ana",
             recipient="member-luis", envelope="env-rev")))
    assert reasons(group)[("revised", 2)] == ("valid", "")


def test_two_openings_that_name_different_addressees_leave_the_request_open_to_question():
    other = {**OPENED, "addressee": "member-eve", "event_id": "9" * 32}
    group = only_group(fold(
        opened(sender="member-ana", recipient="member-ana"),
        _row("daimon.request/1", other, sender="member-ana",
             recipient="member-ana", envelope="env-2")))
    assert group.addressee is None
    assert {r.state for r in group.reports} == {"invalid"}
    assert all("conflicting" in r.reason for r in group.reports)


# ---- event inconsistency and verdict conflict -----------------------------

def test_two_bodies_under_one_sender_and_event_id_are_both_shown_and_neither_counts():
    a = opened(sender="member-ana", recipient="member-luis")
    other = {**OPENED, "ask": "a different ask"}
    b = _row("daimon.request/1", other, sender="member-ana",
             recipient="member-luis", envelope="env-2")
    folded = fold(a, b)
    group = only_group(folded)
    assert {r.state for r in group.reports} == {"inconsistent"}
    (inc,) = folded.inconsistencies
    assert inc.sender_person == "member-ana" and len(inc.reports) == 2


def _accept(revision, event_id, note=None):
    return answer("accepted", revision, sender="member-luis",
                  recipient="member-ana", event_id=event_id, note=note,
                  envelope=f"env-{event_id}")


def _open_for_verdicts():
    return opened(sender="member-ana", recipient="member-luis")


def test_two_different_verdicts_on_one_revision_are_a_conflict_that_moves_nothing():
    folded = fold(_open_for_verdicts(), _accept(1, "1" * 32),
                  answer("rejected", 1, sender="member-luis",
                         recipient="member-ana", event_id="2" * 32,
                         envelope="env-rej"))
    (conflict,) = folded.conflicts
    assert (conflict.revision, conflict.person) == (1, "member-luis")
    assert len(conflict.reports) == 2
    group = only_group(folded)
    assert {r.state for r in group.reports if r.event != "opened"} == {
        "conflict"}


def test_needs_info_then_revise_then_accept_is_no_conflict():
    revised = {**OPENED, "type": "revised", "revision": 2,
               "event_id": "b" * 32}
    folded = fold(
        _open_for_verdicts(),
        answer("needs_info", 1, sender="member-luis", recipient="member-ana",
               event_id="3" * 32, envelope="env-ni"),
        _row("daimon.request/1", revised, sender="member-ana",
             recipient="member-luis", envelope="env-rev"),
        _accept(2, "4" * 32))
    assert folded.conflicts == ()
    assert all(r.state == "valid" for r in only_group(folded).reports)


def test_the_same_verdict_resent_under_one_event_id_is_one_report_not_a_conflict():
    folded = fold(_open_for_verdicts(), _accept(1, "1" * 32),
                  dict(_accept(1, "1" * 32), envelope_id="env-again"))
    assert folded.conflicts == ()


def test_verdicts_of_two_requests_never_conflict_with_each_other():
    other_base = {**BASE, "request_id": "q-ffffffffffff"}
    other_open = _row("daimon.request/1", {**OPENED, **other_base,
                                           "event_id": "7" * 32},
                      sender="member-ana", recipient="member-luis",
                      envelope="env-o2")
    other_accept = _row("daimon.answer/1",
                        {**other_base, "type": "accepted", "revision": 1,
                         "event_id": "8" * 32},
                        sender="member-luis", recipient="member-ana",
                        envelope="env-a2")
    folded = fold(_open_for_verdicts(), _accept(1, "1" * 32), other_open,
                  other_accept)
    assert folded.conflicts == () and len(folded.groups) == 2


# ---- pending claims (the #1342 reader half) -------------------------------

def test_a_done_with_no_accept_is_pending_and_its_evidence_is_never_kept():
    folded = fold(_open_for_verdicts(), done("the secret proof"))
    report = [r for r in only_group(folded).reports if r.event == "done"][0]
    assert report.pending_claim is True
    assert report.prose == {}
    assert "secret proof" not in repr(folded)


def test_a_done_after_a_valid_accept_of_that_revision_shows_its_evidence():
    folded = fold(_open_for_verdicts(), _accept(1, "1" * 32), done("proof"))
    report = [r for r in only_group(folded).reports if r.event == "done"][0]
    assert report.pending_claim is False and report.prose == {
        "evidence": "proof"}


def test_an_accept_of_another_revision_does_not_release_the_claim():
    folded = fold(_open_for_verdicts(), _accept(1, "1" * 32),
                  done("proof", revision=2))
    report = [r for r in only_group(folded).reports if r.event == "done"][0]
    assert report.pending_claim is True


def test_the_pending_rule_is_the_one_the_sender_fold_uses():
    assert requests.claim_withheld_from_sender(accepted=False)
    assert not requests.claim_withheld_from_sender(accepted=True)
    assert not requests.claim_withheld_from_sender(accepted=False,
                                                   self_addressed=True)


# ---- unreadable bodies and markers ----------------------------------------

def test_a_body_a_later_grammar_no_longer_parses_is_still_a_report_read_loosely():
    loose = {**OPENED, "an_added_field": "x"}
    group = only_group(fold(_row("daimon.request/1", loose,
                                 sender="member-ana")))
    (report,) = group.reports
    assert report.closed["addressee"] == "member-luis"
    assert "an_added_field" in report.prose


def test_a_row_whose_body_has_no_request_identity_is_set_aside_not_dropped():
    odd = _row("daimon.request/1", {"v": 1, "text": "not a request"})
    folded = fold(odd)
    assert folded.groups == () and folded.unplaced == 1


def test_markers_and_foreign_rows_are_counted_and_never_reports():
    folded = fold({"event": "unparseable", "kind": "torn",
                   "line_sha256": "0" * 64, "length": 3},
                  {"event": "something-new"})
    assert folded.groups == () and folded.held == ()
    assert folded.markers == 1 and folded.taken == 0


def test_a_row_with_a_bad_body_is_set_aside():
    row = opened()
    row["body_b64"] = "!!"
    assert fold(row).unplaced == 1


# ---- counts and the brief line --------------------------------------------

def test_the_counts_are_distinct_reports_taken_and_distinct_messages_held():
    folded = fold(opened(), opened(envelope="again"), answer("accepted"),
                  held(), held(envelope="h2"))
    assert (folded.taken, len(folded.held)) == (2, 2)


def test_the_line_is_silent_with_nothing_and_fixed_otherwise():
    assert peer_reports.count_line(fold()) is None
    line = peer_reports.count_line(fold(opened(), held()))
    assert line == ("Messages from other people: 1 taken, 1 held at the "
                    "relay (reported through daimon transport, not proven). "
                    "A human can read them: daimon request peer list. "
                    "Answering through daimon is not available yet.")


def test_the_line_carries_no_sender_word():
    line = peer_reports.count_line(fold(opened(sender="member-ana"), held()))
    assert "ana" not in line and ASK not in line


# ---- the display: one render helper, prose only on the human channel -------

def lines(folded, human, ref=None):
    if ref is None:
        return peer_reports.list_lines(folded, human=human)
    return peer_reports.show_lines(folded, ref, human=human)


def _text(folded, human, ref=None):
    return "\n".join(lines(folded, human, ref))


def _rich():
    revised = {**OPENED, "type": "revised", "revision": 2,
               "title": "Review the proposal", "event_id": "b" * 32}
    return fold(
        _row("daimon.request/1", {**OPENED, "title": "Review the proposal"},
             sender="member-ana", recipient="member-luis", envelope="env-o"),
        _row("daimon.request/1", revised, sender="member-ana",
             recipient="member-luis", envelope="env-rev"),
        answer("accepted", 2, note="will do by friday", sender="member-luis",
               recipient="member-ana", event_id="5" * 32),
        done("the proof text", revision=2),
        held())


def test_every_remote_party_is_named_by_the_one_render_helper():
    text = _text(_rich(), human=True)
    assert "a device reported as member-luis's" in text
    assert REPORTED in text
    for line in text.splitlines():
        if "member-luis" in line or "member-ana" in line:
            assert REPORTED in line or "device reported as" in line, line


def test_the_list_shows_titles_on_the_human_channel_only():
    folded = _rich()
    human = _text(folded, True)
    other = _text(folded, False)
    assert "Review the proposal" in human
    assert "Review the proposal" not in other
    assert other.splitlines()[-1] == "titles and bodies are shown to a human only"
    assert "titles and bodies" not in human


def test_no_sender_prose_leaves_the_list_off_the_human_channel():
    other = _text(_rich(), False)
    for prose in (ASK, WHY, "will do by friday", "the proof text",
                  "Review the proposal"):
        assert prose not in other


def test_a_pending_claim_prints_the_withheld_line_not_its_text():
    text = _text(fold(_open_for_verdicts(), done("the proof text")), True)
    assert requests.WITHHELD_CLAIM_LINE in text
    assert "the proof text" not in text


def test_a_hold_names_its_reason_since_when_and_what_happens_next():
    text = _text(fold(held()), False)
    assert "secret_pattern" in text
    assert "2026-12-02T09:00:00Z" in text
    assert "again when the admission epoch changes" in text
    assert "expires" in text


def test_a_signed_acts_hold_shows_the_device_and_no_person():
    row = held(content_type="signed.act", reason="awaits_verification",
               closed={"kid": "K" * 43})
    row.pop("sender_person")
    text = _text(fold(row), True)
    assert "Sender: not proven" in text
    assert "K" * 43 in text
    assert "ana" not in text


def test_a_conflict_is_one_sentence_naming_each_answer():
    folded = fold(_open_for_verdicts(), _accept(1, "1" * 32),
                  answer("rejected", 1, sender="member-luis",
                         recipient="member-ana", event_id="2" * 32,
                         envelope="env-rej"))
    text = _text(folded, True)
    assert ("member-luis reported 2 different answers for revision 1 "
            + REPORTED) in text


def test_show_by_envelope_and_by_request_prints_the_full_report_for_a_human():
    folded = _rich()
    by_env = _text(folded, True, "env-o")
    by_key = _text(folded, True, "member-ana/" + BASE["request_id"])
    assert ASK in by_env and WHY in by_env
    assert by_key.count(ASK) >= 1 and "will do by friday" in by_key


def test_show_off_the_human_channel_is_metadata_only():
    folded = _rich()
    for ref in ("env-o", "member-ana/" + BASE["request_id"], "env-h"):
        text = _text(folded, False, ref)
        for prose in (ASK, WHY, "will do by friday", "the proof text",
                      "Review the proposal"):
            assert prose not in text
        assert "shown to a human only" in text


def test_show_of_a_held_message_has_no_bytes_to_print():
    text = _text(_rich(), True, "env-h")
    assert "secret_pattern" in text and "no text is kept" in text


def test_show_of_an_unknown_reference_is_an_error():
    with pytest.raises(LookupError):
        lines(_rich(), True, "env-nope")
    with pytest.raises(LookupError):
        lines(_rich(), True, "member-ana/q-000000000000")


def test_a_forgotten_report_says_its_text_was_forgotten():
    forgotten = _row("daimon.request/1", OPENED, outcome="forgotten",
                     sender="member-ana", recipient="member-luis",
                     closed={k: v for k, v in OPENED.items()
                             if k not in ("ask", "why")})
    text = _text(fold(forgotten), True, "env-1")
    assert "forgotten here" in text and ASK not in text


def test_nothing_taken_or_held_says_so():
    assert "no messages" in _text(fold(), True)


def test_the_marker_count_is_said_when_lines_were_set_aside():
    folded = fold({"event": "unparseable", "kind": "garbage",
                   "line_sha256": "0" * 64, "length": 3})
    assert "1 unreadable line" in _text(folded, True)


def test_unplaced_rows_are_said():
    odd = _row("daimon.request/1", {"v": 1, "text": "not a request"})
    assert "1 message could not be placed" in _text(fold(odd), True)


# ---- every renderer takes the channel explicitly --------------------------

def test_no_renderer_has_a_default_channel():
    import inspect
    for fn in (peer_reports.list_lines, peer_reports.show_lines):
        param = inspect.signature(fn).parameters["human"]
        assert param.default is inspect.Parameter.empty
        assert param.kind is inspect.Parameter.KEYWORD_ONLY


def test_the_folded_set_is_json_safe_for_counts_only_surfaces():
    counts = peer_reports.counts(_rich())
    assert counts == {"taken": 4, "held": 1, "groups": 1, "conflicts": 0,
                      "invalid": 0, "waiting": 0, "inconsistent": 0}
    json.dumps(counts)


# ---- the corners the fold must judge, not skip -----------------------------

def test_an_event_this_version_has_no_role_for_is_invalid(monkeypatch):
    monkeypatch.setattr(requests, "EVENT_ROLE", {
        k: v for k, v in requests.EVENT_ROLE.items() if k != "accepted"})
    group = only_group(fold(opened(sender="member-ana",
                                   recipient="member-luis"),
                            answer("accepted")))
    state, reason = reasons(group)[("accepted", 1)]
    assert state == "invalid" and "does not know" in reason


def test_a_sender_role_event_from_the_wrong_person_is_invalid_even_before_the_opening():
    revised = {**OPENED, "type": "revised", "revision": 2,
               "event_id": "b" * 32}
    group = only_group(fold(_row("daimon.request/1", revised,
                                 sender="mallory", recipient="member-luis")))
    state, reason = reasons(group)[("revised", 2)]
    assert state == "invalid" and "requester" in reason


def test_a_later_report_for_a_receiver_who_is_neither_party_is_invalid():
    group = only_group(fold(
        opened(sender="member-ana", recipient="member-luis"),
        answer("accepted", sender="member-luis", recipient="stranger")))
    state, reason = reasons(group)[("accepted", 1)]
    assert state == "invalid" and "not addressed" in reason


def test_a_report_with_a_loose_prose_field_prints_it_to_a_human_only():
    loose = {**OPENED, "an_added_field": "added text"}
    folded = fold(_row("daimon.request/1", loose, sender="member-ana",
                       recipient="member-luis"))
    assert "added text" in _text(folded, True, "env-1")
    assert "added text" not in _text(folded, False, "env-1")


def test_an_inconsistency_is_said_in_the_list():
    a = opened(sender="member-ana", recipient="member-luis")
    b = _row("daimon.request/1", {**OPENED, "ask": "different"},
             sender="member-ana", recipient="member-luis", envelope="env-2")
    text = _text(fold(a, b), True)
    assert ("member-ana reported 2 different bodies under one event id "
            + REPORTED + "; neither counts") in text


def test_a_status_fact_for_a_fold_that_raises_is_a_note(monkeypatch):
    def boom(_rows):
        raise RuntimeError("secret detail")
    monkeypatch.setattr(peer_reports, "fold", boom)
    got = peer_reports.status_fact()
    assert (got["taken"], got["held"]) == (0, 0)
    assert "fold raised RuntimeError" in got["note"]
    assert "secret detail" not in got["note"]


def test_the_metadata_has_no_prose_and_names_conflicts_and_holds():
    folded = fold(_open_for_verdicts(), _accept(1, "1" * 32),
                  answer("rejected", 1, sender="member-luis",
                         recipient="member-ana", event_id="2" * 32,
                         envelope="env-rej"), held())
    meta = peer_reports.metadata(folded)
    text = json.dumps(meta)
    assert ASK not in text and WHY not in text
    assert meta["conflicts"] == [{"requester": "member-ana",
                                  "request_id": BASE["request_id"],
                                  "revision": 1, "person": "member-luis",
                                  "answers": 2}]
    assert meta["held"][0]["reasons"] == ["secret_pattern"]


# ---- a request is named by its org too --------------------------------------

def _two_orgs():
    other_org = "org-second"
    other = {**OPENED, "org": other_org, "event_id": "6" * 32}
    return fold(
        opened(sender="member-ana", recipient="member-luis"),
        _row("daimon.request/1", other, sender="member-ana",
             recipient="member-luis", org=other_org, envelope="env-2"))


def test_the_group_header_in_a_full_view_names_its_org():
    text = _text(_two_orgs(), True, f"org-marker/member-ana/{BASE['request_id']}")
    assert "org org-marker" in text and "org-second" not in text


def test_the_exact_form_names_one_org_and_prints_only_that_group():
    short = f"member-ana/{BASE['request_id']}"
    text = _text(_two_orgs(), True, f"org-second/{short}")
    assert text.count(ASK) == 1 and "org org-second" in text


def test_the_short_form_in_two_orgs_is_ambiguous_and_names_them():
    short = f"member-ana/{BASE['request_id']}"
    with pytest.raises(peer_reports.AmbiguousReference) as err:
        lines(_two_orgs(), True, short)
    assert isinstance(err.value, LookupError)
    message = str(err.value)
    assert "org-marker" in message and "org-second" in message
    assert f"org-marker/{short}" in message


def test_the_short_form_in_one_org_still_works():
    short = f"member-ana/{BASE['request_id']}"
    assert ASK in _text(_rich(), True, short)


def test_the_list_header_is_the_reference_show_takes_unchanged():
    folded = _two_orgs()
    text = _text(folded, True)
    refs = [f"{g.key[0]}/{g.key[1]}/{g.key[2]}" for g in folded.groups]
    assert len(set(refs)) == 2
    for ref in refs:
        assert f"request {ref}: " in text
        assert ASK in _text(folded, True, ref)


def test_each_list_header_pastes_into_show_and_prints_that_group_only():
    folded = _two_orgs()
    for line in _text(folded, False).splitlines():
        if line.startswith("request "):
            ref = line[len("request "):].split(":", 1)[0]
            shown = _text(folded, True, ref)
            assert shown.count("request ") >= 1
            assert f"(org {ref.split('/')[0]})" in shown
