---
id: 201
type: deadend
title: A human row's claim level is derived from proof, never stored or declared by a writer
severity: high
confidence: 0.8
created: 2026-12-04
authors: ["claude-code"]
promoted_by: Kibukx
promoted_by_source: git-config-interactive
promoted_from: candidates/human-claim-level-never-stored.md
anchors:
  - path: plugin/daimon_briefing/authority.py
evidence:
  - pr: 1480
  - note: "owner-approved design A-prime 2026-12-04 (issue #1480); first draft A rejected in session"
expires:
  condition: "human rows can only be written by a process an agent cannot reach, so the channel itself becomes proof"
  review_after: 2027-06-01
status: active
---

Tried in design, rejected before code (issue #1480): letting the host (office,
CLI, api) write a claim level (proven / personal / unproven) onto a human
verdict row, and a variant that stored the host-declared level next to the
level daimon verified and rendered both ("host says personal, unverified").
Both store a conclusion that any process running as the same user can write,
so the level would carry no information, and the second variant is two sources
of truth plus a temporary branch tied to another project's release date.
Instead: a row stores proof only (signed bytes plus verifier kind);
authority.py re-checks it at fold through one verifier table and derives
agent < unproven < personal < proven. A level field found on a row is ignored
and the row folds unproven. Do not add a writer-supplied level, and do not stub
a verifier that returns success for a kind with no real checker.
