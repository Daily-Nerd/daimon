---
id: 0
type: landmine
title: Claude coverage must expand mixed tool blocks with the loader
severity: medium
confidence: 0.95
created: 2026-12-16
authors: ["codex"]
anchors:
  - path: plugin/daimon_briefing/transcript.py
evidence:
  - note: "Issue #1500 and plugin/tests/test_claude_tool_calls.py"
expires:
  condition: "The coverage sidecar reads normalized messages directly"
  review_after: 2027-06-16
status: candidate
---

A Claude source row can contain text, a tool result and another text block.
The row account records one fate, but the extractor and the coverage sidecar
need a separate, matching ID for each admitted message. A speaker header
can also disappear during normalization, shifting a hand-counted marker.
Expand the same blocks with the same speaker delimiter in both readers.
Check a host-injected user-role row as well as a typed one before treating
a split text message as a person’s input boundary.

Keep Claude's exclusions inside its adapter and sidecar. Applying that
predicate to every host before dispatch dropped valid Kimi and Windsurf
turns that carried similarly named fields. The host-specific regression
cases in test_transcript_exclusions.py exercise this boundary.
