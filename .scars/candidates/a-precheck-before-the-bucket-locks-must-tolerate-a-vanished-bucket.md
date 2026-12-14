---
id: 0
type: landmine
title: A check that runs before the bucket locks must treat a vanished bucket as an answer, never as an error
severity: medium
confidence: 0.8
created: 2026-12-13
authors: ["claude-code"]
anchors:
  - path: plugin/daimon_briefing/buckets.py
evidence:
  - commit: f53a4068
expires:
  condition: "merge_buckets stops running any filesystem check before taking both bucket locks"
  review_after: 2027-06-13
status: candidate
---

`merge_buckets` has to run the aliasing check before it takes the two bucket
locks (two names for one directory would wait on one sidecar). That makes it
the one filesystem step of a destructive merge that another merge can race: an
opposite merge may fold either bucket away at any point of it. An `exists()`
followed by a `stat()` leaves a gap, and the stat escaped as a raw
FileNotFoundError in a threaded test that passed on neighbouring commits.

Anything that runs before the locks must read a bucket that vanished as
"not that case" and let the locks decide which side went (a source is a no-op,
a target is a refusal naming it). Everything after the locks is stable: a lock
is only reported held on a sidecar the path names, so both directories exist.
Do not add a stat, listdir or open of a bucket path above the lock loop
without catching OSError. The deterministic test is
`test_a_bucket_folded_away_before_the_aliasing_check_is_a_refusal`.
