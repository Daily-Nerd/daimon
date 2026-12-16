---
# COPY THIS FILE — do not edit the template itself.
# New scars: write to .scars/candidates/<slug>.md with status: candidate.
# A human reviewer promotes to .scars/NNNN-<slug>.<type>.md with status: active.
id: 0                      # assigned at promotion (next free NNNN)
type: landmine              # deadend = tried+failed | fence = looks wrong, intentional | landmine = touching A breaks B
title: An explicit credential fd must be checked before returning unchanged-transcript success
severity: high           # low | medium | high | critical
confidence: 1.0            # 0..1 — how sure are we this still holds
created: 2026-12-16
authors: ["codex"]   # add the human reviewer at promotion
anchors:
  - path: plugin/daimon_briefing/cli/serialize.py      # file or directory this protects
  - pattern: "transcript_unchanged"       # optional: fires when matching code appears in ANY new/edited file
evidence:
  - note: "q-b168586b4d4d, plugin/tests/test_credential_fd_host.py::test_host_serializes_with_only_an_inherited_credential"        # at least one receipt: commit, pr, incident, or note
expires:
  condition: "The host protocol no longer promises nonzero exit for an unusable credential descriptor."
  review_after: 2027-06-16 # force a freshness look even if condition never triggers
status: candidate           # candidate | active | challenged | archived  (template = never parsed)
---

A repeated serialize can return success without making a model call.
The unchanged-transcript check runs before ordinary model preflight.
Running the descriptor check there too would hide a broken host credential
whenever the input matches an existing checkpoint. For explicit fd auth,
validate before the unchanged return. Keep the ordinary shortcut for callers
with no fd. The host test repeats the same transcript with an empty descriptor.
