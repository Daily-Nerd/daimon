---
id: 0
type: landmine
title: config.checkpoint_dir_override is a ContextVar, so a thread started from the main thread does not see it
severity: medium
confidence: 0.9
created: 2026-12-08
authors: ["claude-code"]
anchors:
  - path: plugin/daimon_briefing/config.py
    # path anchor on purpose: the fact lives where the override is defined
evidence:
  - note: "supersedes active scar 0118, which was anchored to the removed viewer (plugin/daimon_ui/server.py, __main__.py; removed 2026-12-08). Its viewer-specific half is retired with the viewer; the general fact stays here for any future threaded host. The viewer's tests that proved it (tests/ui/test_server_routes.py) were deleted with it."
expires:
  condition: "config scopes the store by something other than a ContextVar"
  review_after: 2027-04-07
status: candidate
---

`config.checkpoint_dir_override` is a `ContextVar`. A thread started from the
main thread begins with an empty context, so it answers `config.checkpoint_dir()`
from the environment, not from the override the main thread set. An embedder
that serves each request in a fresh thread (the removed local viewer did) and
applies the override once at startup scopes nothing: the engines and the `view`
accessors read the default store.

Enter the override inside the worker, around the unit of work, so it lives
exactly as long as one request. A test of that must run the work in a real
thread with the main thread holding no override, or it passes vacuously.
