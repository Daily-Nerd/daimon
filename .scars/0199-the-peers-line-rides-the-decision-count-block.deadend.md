---
id: 199
type: deadend
title: The peers briefing line is part of Furniture.decision_count, not its own Furniture field or a panel
severity: low
confidence: 0.7
created: 2026-12-02
authors: ["claude-code"]
promoted_by: Kibukx
promoted_by_source: explicit
promoted_from: candidates/the-peers-line-rides-the-decision-count-block.md
anchors:
  - path: plugin/daimon_briefing/briefing/__init__.py
  - pattern: "peer_reports[.]brief_lines"
evidence:
  - note: D1 slice 4; tests/test_peers_surfaces.py (one parity test over the four briefing hosts)
expires:
  condition: "the decision count block is split per host or Furniture is rebuilt"
  review_after: 2027-06-01
status: active
---

The briefing's furniture is printed by five paths (the plain composer, the
header-only fallback, the rich brief, the budget allocator's protected block,
and the Hermes/MCP/API composers). `Furniture.decision_count` is the one tuple
all of them already print, in the same order, under the same gate (the
caller's own project, never a slug or a foreign path). A new Furniture field
needed a new edit in each path and a new reading in `api.parse_briefing`; a
`PanelBlock` would have been collapsed to a count under a tight byte budget and
stamped as a card. So the peers line (counts and a ledger note, never sender
text) is appended to the decision-count tuple, and `api.parse_briefing` reads it
into `peers` (format 7). Do not turn it into a panel: a panel's lines are
request cards.
