---
id: 0
type: landmine
title: A done_verified row is a fact about ONE done row; keying the byte-check or the fold by request id lets a later completion inherit it
severity: medium
confidence: 0.8
created: 2026-12-12
authors: ["claude-code"]
anchors:
  - path: plugin/daimon_briefing/serialize/capture.py
  - path: plugin/daimon_briefing/requests.py
evidence:
  - note: "issue #1564; a second agent done after a verified one kept the old done_verified_at and was never byte-checked"
expires:
  condition: "completions get an identity the fold and the byte-check share in one helper"
  review_after: 2027-06-12
status: candidate
---

The session-end byte-check reads one `done` row's evidence quote, so the
`done_verified` row it writes names that row in `done_event_id`. Two readers
must agree on it: `requests.fold` applies the row only while that `done` is
the current completion (`done_event_id` on the record), and
`capture._verify_agent_request_done` skips a `done` only when ITS OWN id is
verified. Keying either by request id (the old shape) lets a second
completion inherit the first one's verification time and never be checked.

Two more couplings. A `done` on a request that is already `done` is refused
in `requests.done` and ignored in the fold (`done_stands`), and the byte-check
skips rows the fold ignored, so a refused row is never "verified". And
`needs_info` on a `done` request clears the whole completion
(`_clear_completion`), so the next `done` starts clean; a pending claim is not
a completion and keeps standing. A `done_verified` row without
`done_event_id` predates the field and keeps its old meaning (scar 0042: the
absence of a key is data), so do not make the field required.
