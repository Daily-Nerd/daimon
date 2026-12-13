---
id: 0
type: landmine
title: The serializing model is llm.requested_model(); config.llm_model() is only the HTTP request
severity: medium
confidence: 0.8
created: 2026-12-12
authors: ["claude-code"]
anchors:
  - path: plugin/daimon_briefing/serializer.py
  - pattern: config\.llm_model\(\)
evidence:
  - note: "issue 1566: cache key and checkpoint label read DAIMON_LLM_MODEL while the command backend runs the --model in its own command"
expires:
  condition: "the command backend stops carrying the model inside its command string"
  review_after: 2027-06-12
status: candidate
---

A command backend runs the model its own command names (`--model haiku` in the
claude-cli preset, `-m`/`-c model=` for codex). DAIMON_LLM_MODEL is a second
declaration that can disagree. Anything that DESCRIBES which model serialized
(the chunk cache key, the checkpoint `llm_model`, a bench stamp) must call
`llm.requested_model()`. Reading `config.llm_model()` there replays chunks
extracted by an old model and labels a session with a model that never served
it. `config.llm_model()` stays correct only where the setting IS the request:
the HTTP call and HTTP readiness checks. A command that names no model and an
empty setting yields the word "unspecified", never another value.
