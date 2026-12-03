---
id: 195
type: landmine
title: Bumping HANDSAL_PIN can change the act bound, which changes peer admission, so the epoch and vectors move with it
severity: medium
confidence: 0.7
created: 2026-12-02
authors: ["claude-code"]
promoted_by: Kibukx
promoted_by_source: explicit
promoted_from: candidates/a-handsal-pin-bump-moves-the-act-bound-and-the-admission-epoch.md
anchors:
  - path: plugin/daimon_briefing/authority.py
  - path: plugin/daimon_briefing/peer_messages.py
  - path: plugin/daimon_briefing/_handsal/registry.json
evidence:
  - note: #1461, plugin/tests/test_peer_messages.py::test_the_act_bound_follows_handsals_max_payload_by_the_jws_formula
expires:
  condition: "a derived epoch replaces the hand-set ADMISSION_EPOCH, or admit stops bounding signed acts"
  review_after: 2027-06-02
status: active
---

`peer_messages.max_act_bytes()` is not chosen here. It is the compact-JWS length
of handsal's `MAX_PAYLOAD` (read from the vendored `_handsal/registry.json`,
hashed against `HANDSAL_PIN.registry_sha256`) plus the fixed 67-byte header
and 64-byte signature. The first version used a daimon constant for it and
rejected valid acts as `oversize`; a reject is final for the transport.

Moving the pin replaces two files and two hashes. If `MAX_PAYLOAD` changes the
bound moves, so what `admit` holds or rejects moves too: bump
`ADMISSION_EPOCH` (scar 0178) and the vectors in the same commit. The 22024 and
22025 byte vectors and the formula test fail on purpose until you do. Do not
"fix" them by loosening the test or by hard-coding a bound again.

The header size (67) comes from handsal's ACT-02 text, not from the registry,
so a header change in handsal is not caught by the hash: read the profile
when you bump.
