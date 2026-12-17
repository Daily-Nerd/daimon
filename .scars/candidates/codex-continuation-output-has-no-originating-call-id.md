---
id: 0
type: fence
title: Codex continuation output has no originating call ID
severity: medium
confidence: 0.95
created: 2026-12-16
authors: ["codex"]
anchors:
  - path: plugin/daimon_briefing/transcript.py
evidence:
  - note: "Issue #1500 and the continuation regression in plugin/tests/test_transcript.py"
expires:
  condition: "The host supplies a verified link between continuation output and its originating invocation"
  review_after: 2027-06-16
status: candidate
---

A Codex wait or write_stdin response has its own call ID even when its
output came from an earlier shell command. Treating that response as new
evidence can feed Daimon's prior briefing back into the next checkpoint.
The regression for issue #1500 exercises an opaque wrapper and continuation,
alongside a namespaced tool with the same short name.
Keep the built-in continuation out of extraction until the loader can
attribute its output using a host record.
