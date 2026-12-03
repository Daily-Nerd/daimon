---
id: 198
type: landmine
title: A file hashed against a pin must be -text in .gitattributes, or a Windows autocrlf checkout rewrites it to CRLF and the pin never matches
severity: high
confidence: 0.9
created: 2026-12-03
authors: ["claude-code"]
promoted_by: Kibukx
promoted_by_source: explicit
promoted_from: candidates/pinned-bytes-need-a-non-text-gitattribute.md
anchors:
  - path: plugin/daimon_briefing/_handsal/
  - path: plugin/daimon_briefing/authority.py
evidence:
  - note: PR 1467 Windows job: RuntimeError the packaged handsal registry does not match its pin, once peer_messages read MAX_ACT_BYTES at import; tests/test_pinned_bytes_attributes.py
expires:
  condition: "authority pins a digest of the parsed value instead of the file bytes"
  review_after: 2027-06-01
status: active
---

`authority` hashes the vendored handsal `registry.json` and `reason-classes.json`
as bytes and refuses to load them on a mismatch. The repo had no `.gitattributes`,
so a checkout with `core.autocrlf=true` (the GitHub Windows runner default, and a
Windows user installing from source) turned both into CRLF and the digest could
never match. It stayed latent while nothing on the import path read the
registry. Mark every pinned file `-text` in the root `.gitattributes`; do not
normalise line endings before hashing, that weakens the pin. A new pinned file
needs its own rule: the census in `tests/test_pinned_bytes_attributes.py` names
the pinned files.
