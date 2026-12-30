---
description: "Which agent hosts daimon supports and how deep each goes: capture and briefing injection on Claude Code, Codex, Kimi Code, Gemini CLI and Windsurf."
---

# Host setup guides

Daimon closes a capture -> inject loop around whatever agent host you use: a
session-end hook writes a checkpoint, a session-start (or per-prompt) hook
turns the latest checkpoint into a briefing. Support depth varies by what
hook events each host actually exposes.

| Host | Install | Capture | Briefing injection | Import | Status |
|---|---|---|---|---|---|
| [Claude Code](./claude-code.md) | Plugin (`/plugin install daimon@daimon`) or manual `hook/daimon-hooks.py install` | `SessionEnd` hook spawns `daimon serialize` detached | `SessionStart` hook injects the briefing; `UserPromptSubmit` hook adds proactive recall (plugin only) | automatic: `~/.claude/projects/<slug>/*.jsonl`, matched on the recorded cwd | live-validated daily |
| [Codex](./codex.md) | `daimon hooks install codex` | `SessionEnd` hook serializes on graceful end; throttled `Stop` hook covers everything else | `SessionStart` hook injects via `additionalContext` | automatic: `$CODEX_HOME/sessions` and `archived_sessions`, matched on the `session_meta` cwd | live-validated capture (since 2026-08-06) |
| [Gemini CLI](./gemini.md) | Manual `hook/gemini-hooks.py install` (from a clone) | `SessionEnd` hook spawns `daimon serialize` once `transcript_path` is non-empty (gemini-cli v0.21.0 or later; the `gemini-cli#14715` stub is fixed there) | `SessionStart` hook injects via `additionalContext` | unsupported (no registered root) | capture unverified: no real Gemini session run through serialize since the upstream fix |
| [Windsurf (Cascade)](./windsurf.md) | `daimon hooks install windsurf` | Throttled serialize on `pre_user_prompt` / `post_cascade_response(_with_transcript)` | None: Cascade has no session-start-equivalent event; the skill instructs the agent to run `daimon brief` in the terminal at session start | path-given (records no project, pass `--transcript`) | live-validated |
| [Kimi Code](./kimi.md) | `daimon hooks install kimi` | `SessionEnd` hook serializes on interactive exit; throttled `Stop` hook is the only path in print mode | `UserPromptSubmit` hook injects with your first prompt (no session-start channel) | path-given (records no project, pass `--transcript`) | measured on one live session (2026-09-09) |
| [Antigravity](./antigravity.md) | `daimon hooks install antigravity` | Throttled `Stop` hook spawns `daimon serialize` detached (skipping subagent logs); `SessionStart` catch-up sweep covers throttled tail turns | `SessionStart` hook injects via `injectSteps` (`systemMessage`) | path-given (records no project, pass `--transcript`) | live-validated on Antigravity CLI 1.5.27 (2026-12-09) |
| Cursor | `daimon skill install cursor` (skill only; no hook adapter) | None: no hook adapter | None: no hook adapter, so nothing injects a briefing | unsupported (no registered root) | skill target only; no capture or injection |

The Import column is what `daimon import` does with a host's past sessions,
the bounded first fill in
[Import past sessions](../guides/import-past-sessions.md).
An `automatic` host is discovered from `--project` alone. A `path-given` host
goes in by `--transcript`, because nothing in its file names the project. An
`unsupported` host has no transcript root daimon registers, so import reaches
it neither way; Hermes, which has no page here, sits on that side with Gemini
CLI.

## Capability matrix

One row per host, one state per capability: `supported` (daimon's adapter
exists and the claim is what the code does or was measured), `unverified`
(an adapter exists and delivery is documented, but nobody measured it on a
live host) and `unsupported` (daimon ships no adapter, or the host lacks the
feature). The reason for any cell that is not `supported` is kept next to it
in the code (`hosts/host_caps.py`) and on the host's own page. This block is
generated from that table; do not edit it by hand. Cursor has no hook,
MCP or briefing adapter; it is only a skill target. The Check columns are the per-intent
state of the ruling checks; an intent that reads `unverified` can still run
in a weaker mode than the ruling asks for.

{/* generated:host-matrix:all (daimon_briefing._docgen) */}

| Host | Hooks | MCP registration | Recall hint tool form | Briefing | Machine status | Skill (global) | Skill (project) | Session end | Import | Check: enforce | Check: warn | Check: record-only |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Claude Code | supported | supported | supported | supported | supported | supported | supported | supported | supported | supported | unverified | unverified |
| Codex | supported | supported | supported | supported | supported | supported | supported | supported | supported | supported | unverified | unverified |
| Kimi Code | supported | supported | supported | supported | supported | supported | supported | supported | supported | unsupported | unsupported | unsupported |
| Antigravity | supported | supported | unsupported | supported | supported | supported | supported | supported | supported | unsupported | unsupported | unsupported |
| Gemini CLI | supported | supported | unsupported | supported | supported | supported | supported | supported | unsupported | unsupported | unsupported | unsupported |
| Cursor | unsupported | unsupported | unsupported | unsupported | unsupported | supported | supported | unsupported | unsupported | unsupported | unsupported | unsupported |
| Windsurf (Cascade) | supported | supported | unsupported | unsupported | supported | supported | unverified | supported | supported | unverified | unverified | unverified |
| Hermes | supported | unsupported | unsupported | supported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported |
| Check relay | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | supported | supported | supported |

{/* end generated:host-matrix:all */}

## Serialize backend per host

A host that runs its own model CLI can have the serialize call run on that CLI
by naming a backend in `DAIMON_LLM_BACKEND`. Not every host has one.

| Host | Named backend | Notes |
|---|---|---|
| Claude Code | `claude-cli` | Zero-config preset. |
| Codex | `codex-cli` | Reports a rejected credential as a distinct cause; see [Codex](./codex.md#serialize-on-the-codex-cli). |
| Kimi Code | none | Unsupported. Use `DAIMON_LLM_COMMAND` for a CLI of your choice. |
| Gemini CLI | none | Unsupported. Use `DAIMON_LLM_COMMAND`. |
| Antigravity | none | Unsupported. Use `DAIMON_LLM_COMMAND` (or `claude-cli` / `codex-cli` / `litellm`). |
| Windsurf (Cascade) | none | Unsupported. Use `DAIMON_LLM_COMMAND`. |

## What the extractor sees from tools

A tool call contributes its name. Arguments, including command lines and paths, stay out of the call message. A separate result can contain up to 500 characters of the recorded output. An attempt alone cannot support a claim that the operation succeeded.

| Transcript source | Tool activity the loader recognizes |
|---|---|
| Claude Code | Named calls, including those without a message ID. Results require a row with a message ID. Both retain transcript order. |
| Codex | Named function and custom tool calls. A matching output supplies a result. Completed command records can supply both. Opaque wrappers and continuations supply neither. Alternate records with the same call ID count once per call and once per result. |
| Kimi Code | Named wire calls and recorded tool results. A shell call and its linked result contribute only when the recorded command can be identified. |
| Hermes SessionDB | Assistant function calls and one result per call ID. The loader omits `process` and `execute_code` because their output can come from another invocation. |
| Windsurf Cascade | Native command, grep and directory-listing steps supply names. The text-only hook transcript supplies conversation alone. |
| Antigravity | Planner tool calls supply names. Generic steps carry no verified link to a call. |
| Plain text and Markdown | Conversation only. |
| Gemini CLI and Cursor | No dedicated tool-event adapter. |

Each visible call and each recorded result counts toward `DAIMON_MIN_MESSAGES` once. Capture also requires a conversation turn. Daimon's own recognized calls and their results are hidden from the extractor and the count. Unknown records stay in the dropped-row report. A source row that yields several messages still counts as one row in the loader report.

## Who wrote a message

A user-role row in a transcript is only a position. Hosts also write skill
bodies, hook output, task notices and teammate messages into user rows, so
the loader records who produced each admitted message once, as `authored_by`:
`person`, `host` or `unknown`. Quote attribution, `daimon stats` (the quote
roles line counts "user only" for a person's words alone), amendment labels,
the session speaker and the tool-context boundary read that field and never
the role. Where a host gives no signal the value is `unknown`, which is never
treated as a person.

| Host | A person's message is | Without a signal |
|---|---|---|
| Claude Code | `origin.kind` human with a `promptSource` of typed, queued or suggestion_accepted | `unknown` (slash-command and shell rows, teammate messages) |
| Kimi Code | `origin.kind` user | `unknown` |
| Codex | a user message that carries a `client_id` | `unknown` (a correlation, not a documented contract) |
| Windsurf (Cascade) | the `user_input` line | not applicable |
| Antigravity | a `USER_INPUT` step with `source` set to `USER_EXPLICIT` | `unknown` (`SYSTEM` and `MODEL` steps are recorded as `host`) |
| Hermes | no signal | `unknown` |
| Gemini CLI, Cursor | unsupported: no transcript adapter | not applicable |

Request blobs (`api-request-blob` rows, which replay a whole model request)
are never read as messages, whatever role they carry.

## What every briefing carries

Whatever route delivers it, a briefing carries the same furniture around the
body: the baton, the standing rulings, the decision count, the four request
panels (requests waiting on you, decisions on requests you sent, requests you
owe, requests nobody is moving), a format-version warning and the withheld
trailer. One composer writes it, so the bytes match; see
[Briefing format](../reference/briefing-format.md).

| Route | Hosts | Request furniture |
|---|---|---|
| `daimon brief` run by a hook | Claude Code, Codex, Gemini CLI, Antigravity (session start), Kimi Code (first prompt) | Supported. Anchor drift is also a CLI-only extra. |
| MCP `daimon_brief` | Windsurf (no briefing hook, the agent calls the tool), and any other MCP host | Supported. Marked as seen once the response is written. |
| Hermes in-process hook | Hermes | Supported. |
| Python API `render_briefing` | Embedding hosts | Supported. Marked as seen on return; `preview_briefing` marks nothing. |

The panels belong to a project's own briefing. A read of another project (a
slug, `daimon brief --project` naming another project, or a path under the
cross-project grant) shows none of them and marks
nothing as seen for that project.

## Project registration

A project is known to daimon once its bucket exists, which does not wait for
its first checkpoint. At session start the hook runs `daimon register-project`,
which creates the bucket and records the project directory in it and writes
nothing else: no checkpoint, no ledger row, nothing recall or the briefing can
return. Until then `daimon projects` has no row for the project and another
project cannot address a request to it without `--anyway`. After it the row
reads `(no checkpoint yet)`. The kill switch skips it, and a store that cannot
be written never fails the session (`daimon status` reports `store writable`).

| Host | Registers at | Notes |
|---|---|---|
| Claude Code | `SessionStart` hook | |
| Codex | `SessionStart` hook | |
| Gemini CLI | `SessionStart` hook | |
| Antigravity | `SessionStart` hook | |
| Kimi Code | first prompt of a session | Kimi has no session-start channel. |
| Windsurf (Cascade) | unsupported | Cascade has no session-start-equivalent event. The project becomes known when its first checkpoint or first request is written. |

## Three moving parts

Every host setup combines up to three pieces, installed independently:

- **Hooks** capture your sessions and (where the host supports it) inject the
  briefing as context. Claude Code gets a packaged plugin; other hosts install
  standalone hook scripts via `daimon hooks install <host>` (Windsurf,
  Codex, Kimi Code) or the manual lifecycle scripts under `hook/` (Gemini, and
  Claude Code without the plugin).
- **The skill** (`daimon skill install <host>`) teaches the agent on the other
  side of the hook how to use what the hooks capture — read the briefing at
  session start (pulling it with `daimon brief` when the host injects
  nothing, e.g. Windsurf), treat `verbatim` items as immutable quotes, verify
  stale-looking claims before repeating them.
- **The `daimon` CLI** is the single source of truth every hook shells out to
  for serialization, rendering, and storage — install it once
  (`uv tool install 'daimon-briefing[pretty]'`) and every host's hooks share
  the same checkpoint store.

Pick your host above for the full setup walkthrough. A runtime that is not
listed can still feed daimon: see [Any other runtime](./any-runtime.md).
