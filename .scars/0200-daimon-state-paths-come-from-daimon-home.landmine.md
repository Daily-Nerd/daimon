---
id: 200
type: landmine
title: A daimon store path built from the home directory instead of daimon_home silently splits one instance from another
severity: high
confidence: 0.9
created: 2026-12-07
authors: ["claude-code"]
promoted_by: Kibukx
promoted_by_source: git-config-interactive
promoted_from: candidates/daimon-state-paths-come-from-daimon-home.md
anchors:
  - path: plugin/daimon_briefing/daimon_home.py
  - path: plugin/daimon_briefing/config.py
  - path: hook/_daimon_hook_lib.py
evidence:
  - commit: bfb7879f
  - note: #1495, plugin/tests/test_daimon_home_static.py::test_no_daimon_home_literal_outside_the_resolver. Before the change 57 sites built the root as Path.home() / ".daimon" on their own (nine in config.py, four in recall.py, provenance, the install dir, six hook scripts, the hook library, the check runtime), so a per-store variable moved one store while the rest stayed under HOME.
expires:
  condition: "the home is no longer a directory under which every store lives, or daimon_home.py stops being the single owner"
  review_after: 2027-06-07
status: active
---

Every store daimon owns is `daimon_home.sub(name)`: `DAIMON_HOME` if set, else
`~/.daimon`. A new accessor, a hook script or a test helper that spells
`Path.home() / ".daimon" / x` builds a path that ignores `DAIMON_HOME`, so a
second instance of the same OS user reads or writes the first one's store, and
nothing fails: the directory exists and is just the wrong one.

`DAIMON_HOME` comes from the process environment only. The env file lives at
`<root>/env`, so a root named inside it is circular. The hook side loads the
same `daimon_home.py` from beside the library (the package copy is canonical,
`scripts/sync_hooks.py` mirrors it), and an unresolvable home must read as an
unreachable directory (OSError in the hook library, `manifest-unreadable` in
the check runtime), never as a fallback to `~/.daimon`, which would write one
instance's state into another's.

Paths that point at other tools' config (`~/.codex`, `~/.kimi-code`,
`~/.claude`, `~/.gemini`) are not daimon state and stay on `$HOME`. The static
test is the guard; extend its rule rather than allow-listing a new literal.
