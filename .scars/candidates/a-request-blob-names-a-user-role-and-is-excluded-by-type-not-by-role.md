---
id: 0
type: landmine
title: A request blob row names message.role user, so the role-less bookkeeping rule admits it as an id-less user turn
severity: high
confidence: 0.85
created: 2026-12-02
authors: ["claude-code"]
anchors:
  - path: plugin/daimon_briefing/transcript.py
  - pattern: "_REQUEST_BLOB_ROW"
evidence:
  - note: issue 1458. In one store about a third of admitted user rows since late October were api-request-blob rows (no uuid, message.role user, replaying skill bodies, hook context and system reminders). Excluding the type in excluded_reason, whatever the role, also stopped blob sessions reading coverage_incomplete.
  - note: archived 2026-12-02: folded into scar 0154 as its api-request-blob exception (by claude-code, explicit)
expires:
  condition: "the host stops writing api-request-blob rows, or writes them without a message role"
  review_after: 2027-06-02
status: archived
---

Scar 0154 says a bookkeeping type is excluded only while the row names no
role, so naming a type can never hide a turn. `api-request-blob` is the one
type where that rule is wrong: the row carries `message.role: "user"` as the
shape of the request it replays, not because anyone spoke, and the turns it
replays are already in the transcript as rows of their own. Under the
role-less rule it was admitted as an id-less user message, and the coverage
sidecar (which skips non-user/assistant types) then disagreed with the message
list and read `coverage_incomplete`.

`excluded_reason` now drops this type unconditionally. Do not widen that to the
other bookkeeping types without a real row that carries a role for a reason
other than being a turn: `system` and the rest keep the 0154 carve-out. Keep
`excluded_reason` the single place; the loader and the sidecar both call it.
