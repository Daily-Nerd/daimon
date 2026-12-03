---
id: 196
type: landmine
title: A machine ledger (peers-inbound) is resolved by its ledger_id, never by its file name; lazy_posture's default name is the file name and raises
severity: medium
confidence: 0.85
created: 2026-12-02
authors: ["claude-code"]
promoted_by: Kibukx
promoted_by_source: explicit
promoted_from: candidates/a-machine-ledger-is-resolved-by-identity-never-by-file-name.md
anchors:
  - path: plugin/daimon_briefing/surfaces.py
  - path: plugin/daimon_briefing/transport_ledger.py
evidence:
  - note: D1 slice 1 (surfaces.ledger, write_row skips rows that declare a ledger_id) and slice 3; tests/test_ledger_identity.py::test_a_machine_ledger_is_not_found_by_its_file_name
expires:
  condition: "jsonl.posture and lazy_posture take a ledger identity instead of a file name"
  review_after: 2027-06-01
status: active
---

A bucket ledger is named by its file name ("trust.jsonl"), so `jsonl.posture`
and `lazy_posture(path, writer)` default the registry key to `path.name`. A
declared machine ledger (a row with `ledger_id`, today `peers-inbound` at
`checkpoints/.peers/inbound.jsonl`) is resolved by that id only: `write_row`
and `surfaces.ledger` never match it by the name of its file, on purpose, so a
bucket file that happened to be called `inbound.jsonl` could never be taken for
it. Calling `lazy_posture(path, writer)` on the peers file therefore raises
LookupError. Pass the identity (`jsonl.posture(path, "peers-inbound", writer)`)
and the durable column from the row (`surfaces.ledger(id).durable`); the
machine ledger is also not in `bucket_ledger_names()`, so no bucket walk looks
for it in every project.
