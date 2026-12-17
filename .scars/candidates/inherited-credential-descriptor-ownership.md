---
id: 0
type: landmine
title: A stale host descriptor number can refer to a file opened by Daimon
severity: high
confidence: 0.99
created: 2026-12-16
authors: ["codex"]
anchors:
  - path: plugin/daimon_briefing/credential_fd.py
  - path: plugin/daimon_briefing/cli/__init__.py
evidence:
  - pr: 1577
  - note: test_never_takes_ownership_of_a_process_local_descriptor verifies the file stays open at its original offset.
expires:
  condition: "The host credential no longer arrives as an inherited descriptor."
  review_after: 2027-06-16
status: candidate
---

The host supplies a descriptor number that can be reused when a file opens.
Claim the inherited descriptor before a consuming CLI command opens logs or locks.
Check inheritance before entering the block that closes the descriptor.
A Python-opened file normally has close-on-exec set. Reading or closing it here
can consume unrelated data and invalidate the descriptor its actual owner is using.
