---
id: 197
type: fence
title: transport_ledger.ingest reads the forgotten set and calls admit AFTER taking the .peers lock, not before
severity: high
confidence: 0.85
created: 2026-12-02
authors: ["claude-code"]
promoted_by: Kibukx
promoted_by_source: explicit
promoted_from: candidates/ingest-decides-custody-under-the-peers-lock.md
anchors:
  - path: plugin/daimon_briefing/transport_ledger.py
evidence:
  - note: D1 slice 3; tests/test_transport_ledger.py::test_the_forgotten_set_is_read_under_the_lock_the_append_lands_under
expires:
  condition: "forget and ingest serialize on something other than the .peers directory lock"
  review_after: 2027-06-01
status: active
---

It looks cheaper to run `peer_messages.admit` first (it is pure) and take the
lock only for the append, and a reject would not need the lock at all. Do not.
`admit` takes the local person's forgotten keys as an argument. A forget writes
its tombstone and then runs `transport_ledger.forget_step`, which waits on the
same `.peers/` lock. If custody were decided before the lock, a tombstone could
land between the decision and the append: the step would run before the row
existed, the row would be written with its bytes, and a value the person
forgot would outlive the forget on disk, acknowledged. Deciding under the lock
means a forget either lands before the decision (the row becomes `forgotten`)
or after the append (its step rewrites the row). The price is that a message
that would be rejected still answers `busy` while the lock is held.
