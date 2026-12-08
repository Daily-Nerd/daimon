---
id: 202
type: landmine
title: Ingest can only cross-check the identities the body names, so an event from the addressee is judged at read time
severity: medium
confidence: 0.8
created: 2026-12-04
authors: ["claude-code"]
promoted_by: Kibukx
promoted_by_source: git-config-interactive
promoted_from: candidates/ingest-checks-only-the-identities-the-bytes-name.md
anchors:
  - path: plugin/daimon_briefing/peer_messages.py
  - path: plugin/daimon_briefing/peer_reports.py
evidence:
  - note: #1480 stage 4, plugin/tests/test_peer_messages.py::test_every_event_has_an_identity_binding_that_follows_the_tables
expires:
  condition: "the body of an answer, reply or done names its sender, or admit reads the opening from the ledger"
  review_after: 2027-06-04
status: active
---

`admit` rejects a daimon body whose org, sender or recipient contradicts what
the transport reported (`IDENTITY_BINDINGS`). It can only compare what the
bytes name. Every body names `org` and `requester`; only an opening or a
revision names `addressee`. So an event sent by the addressee (accepted,
rejected, needs_info, replied, done) is checked on its org alone: who the
addressee is lives in the opening, a ledger fact, and `peer_reports._check`
judges those events against it when the report is read.

Do not "complete" the table by guessing the addressee, by letting a recipient
event be sender-checked against the requester, or by moving the ledger lookup
into `admit` (it is pure, and the decision runs under the peers lock, scar
0197). A request's recipient may be either party, as in `_check`; tightening
that here makes ingest reject what the read side accepts. Any change to the
table or to `_check` moves `ADMISSION_EPOCH` (scar 0178).
