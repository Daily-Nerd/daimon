---
id: 203
type: landmine
title: The generic loader admits a row only by its declared type, so a role field alone never makes a turn
severity: medium
confidence: 0.8
created: 2026-12-07
authors: ["claude-code"]
promoted_by: Kibukx
promoted_by_source: git-config-interactive
promoted_from: candidates/the-generic-loader-admits-by-declared-row-type-never-by-a-role-field.md
anchors:
  - path: plugin/daimon_briefing/transcript.py
  - pattern: "ADMITTED_ROW_TYPES"
evidence:
  - note: issue 1503. Read-only census of local Claude Code transcripts (732 files): the only rows whose top-level type is not user or assistant yet carry a user or assistant role are api-request-blob rows, already excluded by type. No other row changes fate.
  - note: amends scar 0154. A named bookkeeping type is now excluded unconditionally, not only while the row names no role.
expires:
  condition: "the host's row types are read from a declared host schema instead of a table in transcript.py"
  review_after: 2027-06-07
status: active
---

`transcript.admitted_role` is the one admission rule of the generic JSONL
loader. The message loop, `_claude_coverage`, `_carries_conversation` and
`_summary_opens` all call it, so the message list and the coverage sidecar
cannot disagree about a row (scar 0149 for exclusions, this for admission).

A row that declares a type (`type`, else `event`) is a turn only when
`ADMITTED_ROW_TYPES` names it; the declared type wins over any `role` or
`message.role` field. A declared type the table does not name is dropped as
`unknown-row-type`: never admitted, never excluded, so a file of only such rows
still fails as unreadable (scars 0045, 0154). A row that declares no type is a
plain Messages row and is read by its role.

Amendment to scar 0154: named bookkeeping types in `_BOOKKEEPING_ROWS` are
excluded whatever role they carry. The old "excluded only while the row names no
role" rule and the `api-request-blob` special case collapse into this one
rule, because the table already refuses to admit a type it does not name.

When a host adds a row type that is a real turn, add it to the table. Do not
admit by role shape and do not turn the table into a list of inner types to
drop (scar 0147): the next new type would be admitted by default.
