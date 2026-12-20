# Host setup guides

The maintained guide for every host lives on the site: https://daily-nerd.github.io/daimon/docs/hosts/

Spanish: https://daily-nerd.github.io/daimon/es/docs/hosts/

Which host supports which capability (hooks, MCP, recall hint, briefing,
skills, session end, import, checks): the capability matrix on the same page.
It is generated from `plugin/daimon_briefing/hosts/host_caps.py`, the one table
of host capabilities, so edit that table and run
`UPDATE_DOCS_REFERENCE=1 uv run pytest tests/test_docs_generated.py` from
`plugin/` instead of editing the page.
