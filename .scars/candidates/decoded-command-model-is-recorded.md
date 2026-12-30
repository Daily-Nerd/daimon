---
id: 0
type: landmine
title: The model name in decoded command output reaches the usage record
severity: high
confidence: 1.0
created: 2026-12-16
authors: ["codex"]
anchors:
  - path: plugin/daimon_briefing/serialize/llm.py
  - pattern: "_payload_model"
evidence:
  - note: "PR 1577, command credential output regression tests"
expires:
  condition: "Command responses cease supplying model names to usage records."
  review_after: 2027-06-16
status: candidate
---

A successful command's JSON can carry a model name separately from its response text.
Daimon accepts both the model field and the single key of the modelUsage map.
That decoded string reaches the usage record even when the response text is ordinary.
When checking command output for an echoed credential, check the decoded fields
that leave the command boundary before storing usage or returning the response.
