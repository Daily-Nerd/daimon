---
id: 191
type: fence
title: authored_by is decided by the host adapter alone, and unknown must never be read as person
severity: high
confidence: 0.8
created: 2026-12-02
authors: ["claude-code"]
promoted_by: Kibukx
promoted_by_source: explicit
promoted_from: candidates/authored-by-is-set-by-the-adapter-and-unknown-is-never-a-person.md
anchors:
  - path: plugin/daimon_briefing/transcript.py
evidence:
  - note: issue 1458. Every consumer used role == "user" as "the person said it", and the host writes skill bodies, hook output, pasted blocks and teammate messages into user rows. The auto-pin backstop built on that guess pinned fragments and daimon's own hook output as strong beliefs.
expires:
  condition: "a host records a documented authorship field for every row and the unknown value stops existing"
  review_after: 2027-06-02
status: active
---

Every admitted message is built through `transcript.make_message`, which
requires `authored_by` in person, host or unknown. Only a host adapter sets it,
from that host's own signal (Claude `origin.kind` and `promptSource`, Kimi
`origin.kind`, Codex `client_id`, the Windsurf user_input line). Consumers read
`channel_of` or `authored_by_of`, never `role`.

Two traps. First, a user row with no signal is `unknown`, and `unknown` is not
a person: the session-speaker fallback, the `user_only` stats bucket and the
tool-context boundary all count person rows only, so a test or a new adapter
that builds user rows without an origin gets `unknown` and silently loses
those. Build fixtures the way the host writes them. Second, `strip_injected`
(#440) is still applied to every row's verification text, person rows
included: Kimi folds inline hook parts into a typed prompt, so authorship
decides the channel but not what counts as a witness.
