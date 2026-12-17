---
id: 0
type: landmine
title: Preserve the shell script argument when classifying Codex tool output
severity: high
confidence: 0.95
created: 2026-12-16
authors: ["codex"]
anchors:
  - path: plugin/daimon_briefing/transcript.py
evidence:
  - commit: 230917a1
  - note: "PR #1579 Codex argv and tool provenance regressions"
expires:
  condition: "The host supplies trustworthy tool-output provenance directly"
  review_after: 2027-06-16
status: candidate
---

Codex can record a shell invocation only as an argument vector.
Reconstructing one printable command with shlex.join quotes the shell script.
At 230917a1 those quotes changed how the classifier saw an invocation inside
the script. Its result became available as evidence for a new checkpoint.
Inspect the argument the shell actually interprets as its script. Keep
ordinary data arguments out of that check so a search for a tool name
can still supply a genuine result.
