---
id: 204
type: fence
title: Untrusted text in a model prompt is wrapped by fence.py with a marker derived from the text, never a fixed or random one
severity: medium
confidence: 0.8
created: 2026-12-07
authors: ["claude-code"]
promoted_by: Kibukx
promoted_by_source: git-config-interactive
promoted_from: candidates/untrusted-text-in-a-prompt-is-wrapped-by-the-fence-helper-with-a-derived-marker.md
anchors:
  - path: plugin/daimon_briefing/fence.py
  - pattern: "fence[.]fence"
evidence:
  - note: issue 1503. The five prompt sites (single-pass, chunked and escalated extraction, the partials merge, the LLM briefing render) build their data boundary through one helper.
expires:
  condition: "the llm backends carry data and instructions in separate channels the model cannot confuse"
  review_after: 2027-06-07
status: active
---

The begin and end markers of `fence.fence` carry a value derived from a
domain-separated sha256 of the wrapped text. Do not replace it with a fixed
string (the text can contain it) or with a random value per call (a retried
request would no longer be byte-identical to attempt 1, which gateway replay
relies on, #314). The helper checks the marker does not occur in the text and
re-derives with a counter if it does.

The system prompts stay constant. The sentence that names the markers lives in
the user content next to the data, and the restated output contract still
follows the end line (scar 0052: position, not role, steers the model). Context
injected into the host model (brief, recall, request lines) is not fenced; that
model is its intended reader. A fence is a mitigation: the code-owned keys,
quote verification and trust classes stay the hard defences.
