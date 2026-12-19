---
id: 58
type: landmine
title: Detecting read_latest's global fallback by path existence misses the torn own-pointer
severity: high
confidence: 0.95
created: 2026-08-28
authors: ["claude-code", "Kibukx"]
anchors:
  - path: plugin/daimon_briefing/store/__init__.py
  - path: plugin/daimon_briefing/hosts/hooks.py
  - path: plugin/daimon_briefing/cli/__init__.py
violation: "project_latest_path\([^)]*\)[^\n]*exists\(\)"
evidence:
  - note: #787 — brief rendered a foreign body on a torn own pointer
  - note: #784 — the SessionStart injection rendered another project's checkpoint
expires:
  condition: "no caller reconstructs the route; read_latest_result is the only source of fell_back, and the legacy fallback= surface is deleted (#795 stage 4)"
  review_after: 2027-02-28
status: archived
---

> Archived at #795 stage 4 (2026-08-29): the rewritten expiry is met. brief
> reads `fell_back` off `read_latest_result` (the only source), no caller
> reconstructs the route, and the legacy `fallback=` surface is deleted. The
> route-reconstruction hazard for body-only callers is carried forward by the
> candidate scar `own-else-global-banned-in-own-only-modules` and the frozen
> migration manifest test.

`store.read_latest()` falls back to the global pointer (the most recent checkpoint
of ANY project) in TWO different cases, and they do not look alike from outside.
The obvious one is a project with no bucket, where its `latest.json` does not
exist. The second is a project whose own pointer EXISTS but fails to parse: the
torn-pointer branch treats it as absent and falls through to the global pointer
anyway (`store.py:1376-1403`).

So the natural detection, comparing `store.project_latest_path(project)` against
`.exists()`, is blind to the second case. It concludes the checkpoint is local
while the caller is in fact holding another project's data. `daimon brief` shipped
that detection and its #96 foreign-body suppression therefore did not fire on a
torn own-pointer (#787); both call sites now decide before the read instead.

Do NOT reintroduce that detection in a new caller. Since #795 stage 2 the route
fact is RETURNED: `store.read_latest_result(...).fell_back` is the only honest
source, and `brief` reads it instead of reconstructing it. Every other caller
holds a body with no route fact ON PURPOSE — a body-only caller that suddenly
needs to know how its value arrived must switch to `read_latest_result`, never
reach for `project_latest_path(...).exists()`, which is this scar's violation
pattern verbatim. Route policy is named per caller (`Route.OWN` /
`Route.OWN_ELSE_GLOBAL`, or `briefing.injection_read_route` on the injection
surfaces). The policy's second half still binds: when the project is UNKNOWN
the fallback must stay ON, because there is no per-project pointer to prefer
and nothing is foreign to a session with no project identity. A fix that
suppresses the fallback unconditionally passes the leak test and silently
removes the briefing from every pre-routing host; the full suite caught
exactly that. This scar stays ACTIVE until #795 stage 4 deletes the legacy
`fallback=` surface — the split fix leaves 17 body-only callers for whom the
path-existence check is the cheapest wrong answer on the shelf.
