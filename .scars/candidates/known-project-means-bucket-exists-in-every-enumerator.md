---
id: 0
type: landmine
title: A project is known when its bucket exists; three enumerators and the hook lib must agree on that
severity: medium
confidence: 0.8
created: 2026-12-12
authors: ["claude-code"]
anchors:
  - path: plugin/daimon_briefing/store/__init__.py
  - path: plugin/daimon_briefing/view.py
  - path: hook/_daimon_hook_lib.py
evidence:
  - note: 1560 fix, found while making a new project listable before its first checkpoint
expires:
  condition: "bucket_dirs, list_buckets and view._is_bucket collapse into one predicate"
  review_after: 2027-06-12
status: candidate
---

"Known project" was decided by `latest.json` in two places that look
independent: `store.list_buckets` and `view._is_bucket` (which backs
`view.buckets` and `view.bucket_exists`). `store.bucket_dirs` already meant
"the directory exists under a valid name". Changing only one of them leaves a
new project registered but invisible, because `daimon projects` and the
request recipient lookup go through the view, not the store.

If you touch what counts as a bucket, change `bucket_dirs`, `list_buckets`
and `view._is_bucket` together, and keep `list_buckets` rows for a
pointerless bucket at `checkpoint=None, pointer=False`: every reader of
`b["checkpoint"]` already treats None as "unreadable", so do not invent a
separate list.

Session-start registration (`daimon register-project`) lives in
`hook/_daimon_hook_lib.register_project` and is mirrored to
`plugin/daimon_briefing/_hooks/` by `scripts/sync_hooks.py`. Every host hook
that reads its own session start must call it; the host census is
`plugin/tests/test_session_start_registration.py`.
