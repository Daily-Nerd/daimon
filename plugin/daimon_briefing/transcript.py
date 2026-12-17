"""Transcript access. Two sources:

1. from_session(session_id) — reads hermes session history via SessionDB. The hermes
   import is guarded (hermes only available in-hermes); unavailable -> [] not raise.
2. from_file(path) — CLI/dogfood fallback. `.jsonl` parses as an agent session
   transcript; anything else as plain text/markdown. Includes a dedicated
   branch for Windsurf Cascade's native transcript (#70) and one for Kimi
   Code's `wire.jsonl` event log (#988).

Every admitted message has a role, content and authorship. A host-specific
id, when available, lets consumers locate the message again. Adapters emit a
host-authored tool_call message containing only the tool's bounded name.
A separate tool_result message carries the recorded output and its error
flag when available. Only results can ground outcome claims. Some hosts
supply calls alone. Both kinds can be marked daimon_output for downstream
consumers to suppress.
"""

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Mapping, NamedTuple

from . import config

# ---- #1458: who wrote a message, decided once, here ----
#
# Every admitted message carries `authored_by`, set by the host adapter that
# loads it and read by every consumer. Nothing downstream infers authorship
# from `role`: a user-role row is only the transcript position, and hosts
# write skill bodies, hook output, task notifications and teammate messages
# into user-role rows.
#
#   person   the host's own record says a person produced it (typed, queued,
#            accepted suggestion, ...)
#   host     the harness, a tool or the model produced it: injected context,
#            task notices, tool results, assistant turns. "host" means "not
#            the person", never "a specific component"
#   unknown  the host records no signal for this row. Consumers treat it as
#            not-person and fall back to shape-based stripping (#440)
PERSON = "person"
HOST = "host"
UNKNOWN = "unknown"
AUTHORED_BY = (PERSON, HOST, UNKNOWN)

# The explicit capability row per host (host parity: every host or none, with
# an unsupported row where a host cannot say). A new adapter adds its row here.
HOST_AUTHORSHIP = MappingProxyType({
    "claude-code": ("origin.kind human with promptSource typed, queued or "
                    "suggestion_accepted is person; any other origin kind, "
                    "or promptSource sdk or system, is host; no origin is "
                    "unknown"),
    "kimi": ("origin.kind user is person; injection, hook_result, "
             "system_trigger, task, skill_activation and shell_command are "
             "host; no origin is unknown"),
    "codex": ("a UserMessage item with a client_id is person; without one "
              "it is unknown (correlation, not documented)"),
    "windsurf": "the user_input line is person (built from the prompt payload)",
    "antigravity": ("source USER_EXPLICIT on a USER_INPUT row is person; "
                    "source SYSTEM or MODEL is host; any other source is "
                    "unknown"),
    "hermes": "unknown: SessionDB records no origin",
    "gemini": "unsupported: no transcript adapter, no authorship signal",
    "cursor": "unsupported: no transcript adapter, no authorship signal",
})


def make_message(role: str, content, authored_by: str, **extra) -> dict:
    """The one constructor of an admitted message. `authored_by` is required
    and checked here, so a loader cannot forget it and a typo cannot slip a
    fourth value into the store: the shape is enforced where it is built."""
    if authored_by not in AUTHORED_BY:
        raise ValueError(f"authored_by must be one of {AUTHORED_BY}, "
                         f"got {authored_by!r}")
    return {"role": role, "content": content, "authored_by": authored_by,
            **extra}


def authored_by_of(message) -> str:
    """The recorded authorship of a message, `unknown` for anything that
    does not carry a valid value (a dict built outside the loaders)."""
    if isinstance(message, dict):
        value = message.get("authored_by")
        if value in AUTHORED_BY:
            return value
    return UNKNOWN


def channel_of(message) -> str:
    """The channel a message speaks in, for quote attribution and labels:
    `assistant`, `tool` (or whatever other role a host names) as recorded,
    and for a user-role row what `authored_by` says, never the role itself:
    `user` is a PERSON's words only, `host` is text the harness put in a
    user row, `unknown` is a row the host gave no signal for."""
    role = str(message.get("role", "unknown")) if isinstance(
        message, dict) else "unknown"
    if role != "user":
        return role
    return {PERSON: "user", HOST: "host"}.get(authored_by_of(message),
                                              UNKNOWN)


def no_signal_authorship(role: object) -> str:
    """Authorship for a host that records no origin at all (markdown, plain
    text, Hermes): a user-role turn is `unknown`, and everything else is
    `host` because only a user-role turn can be the person's."""
    return UNKNOWN if role == "user" else HOST


_CLAUDE_PERSON_SOURCES = frozenset({"typed", "queued", "suggestion_accepted"})
_CLAUDE_HOST_SOURCES = frozenset({"sdk", "system"})
_KIMI_HOST_ORIGINS = frozenset({"hook_result", "system_trigger", "task",
                                "skill_activation", "shell_command",
                                "injection"})


def claude_authored_by(obj: dict, role: str) -> str:
    """Authorship of one Claude Code row, from the row's own `origin` and
    `promptSource`. The origin object also holds repo metadata on some rows
    (`host`, `remote`), so only `origin.kind` is read."""
    if role != "user":
        return HOST
    # isMeta rows are excluded before authorship is asked (excluded_reason).
    origin = obj.get("origin")
    kind = origin.get("kind") if isinstance(origin, dict) else None
    source = obj.get("promptSource")
    if source in _CLAUDE_HOST_SOURCES:
        return HOST
    if kind == "human":
        return PERSON if source in _CLAUDE_PERSON_SOURCES else UNKNOWN
    if isinstance(kind, str) and kind:
        return HOST
    return UNKNOWN


def kimi_authored_by(role: str, origin) -> str:
    """Authorship of one Kimi message from its `origin.kind`."""
    if role != "user":
        return HOST
    kind = origin.get("kind") if isinstance(origin, dict) else None
    if kind == "user":
        return PERSON
    if kind in _KIMI_HOST_ORIGINS:
        return HOST
    return UNKNOWN


def antigravity_authored_by(role: str, source: object) -> str:
    """Authorship of one Antigravity step from its `source` field."""
    if role != "user":
        return HOST
    if source == "USER_EXPLICIT":
        return PERSON
    if source in ("SYSTEM", "MODEL"):
        return HOST
    return UNKNOWN


def _load_session_db():
    """Return a SessionDB instance, or None if hermes is not importable.

    # VERIFIED website/docs/developer-guide/session-storage.md:
    #   from hermes_state import SessionDB
    #   db = SessionDB()  # defaults to ~/.hermes/state.db
    #   db.get_messages_as_conversation(session_id) -> [{"role","content"}, ...]
    """
    try:
        from hermes_state import SessionDB  # type: ignore
    except Exception:
        return None
    try:
        return SessionDB()
    except Exception:
        return None


class SessionRead(NamedTuple):
    """`from_session_detailed`'s answer. `status` says why `messages` is what
    it is: `ok` (messages read), `empty` (the store answered: no messages),
    `unavailable` (the host library is not importable here) or `failed` (the
    read raised). Only `empty` is a statement about the session; the other
    two are statements about the reader (#1292)."""
    messages: list
    status: str


def _tool_call_id(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _tool_arguments(value: object) -> dict | None:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return None
    return value if isinstance(value, dict) else None


def _hermes_call(raw: dict) -> dict | None:
    fn = raw.get("function")
    if not isinstance(fn, dict):
        return None
    name = fn.get("name")
    command = None
    if isinstance(name, str) and name.lower() in ("process", "execute_code"):
        # A process handle or a program can indirectly invoke a tool. Neither
        # identifies the command whose output the host returned.
        return None
    if isinstance(name, str) and name.lower() == "terminal":
        args = _tool_arguments(fn.get("arguments"))
        command = args.get("command") if args is not None else None
        if not isinstance(command, str) or not command.strip():
            return None
    return tool_call_message(name, daimon=is_daimon_tool_call(name, command))


def _hermes_ambiguous_ids(rows: list) -> set[str]:
    """A later conflicting declaration invalidates even an earlier result."""
    functions: dict[str, object] = {}
    ambiguous: set[str] = set()
    for row in rows:
        if not isinstance(row, dict) or row.get("role") != "assistant":
            continue
        calls = row.get("tool_calls")
        if not isinstance(calls, list):
            continue
        for raw in calls:
            if isinstance(raw, dict) and (cid := _tool_call_id(raw.get("id"))):
                fn = raw.get("function")
                if cid in functions and fn != functions[cid]:
                    ambiguous.add(cid)
                else:
                    functions[cid] = fn
    return ambiguous


def _hermes_messages(rows: list) -> list:
    messages = []
    ambiguous = _hermes_ambiguous_ids(rows)
    call_ids: dict[str, bool] = {}
    results: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        role, content = row.get("role"), row.get("content")
        if isinstance(content, list):
            text_blocks = [{"type": "text", "text": part["text"]} for part in content
                           if isinstance(part, dict) and part.get("type") == "text"
                           and isinstance(part.get("text"), str)]
            if text_blocks != content:
                content = text_blocks
        if role == "tool":
            call_id = _tool_call_id(row.get("tool_call_id"))
            if call_id not in call_ids or call_id in results:
                continue
            results.add(call_id)
            text = _text_of(content)
            msg = make_message("tool", text[:_TOOL_RESULT_MAX_CHARS] or "(no output)", HOST,
                               id=call_id, tool_result=True)
            if call_ids[call_id]:
                msg["daimon_output"] = True
            messages.append(msg)
            continue
        # Preserve text and block lists (scar 0007). SessionDB's additional
        # fields can contain raw function arguments, including repair metadata.
        calls = row.get("tool_calls")
        if isinstance(role, str) and _text_of(content):
            metadata = {key: row[key] for key in ("id", "said_by")
                        if isinstance(row.get(key), str)}
            messages.append(make_message(role, content, no_signal_authorship(role), **metadata))
        if role == "assistant" and isinstance(calls, list):
            for raw in calls:
                if not isinstance(raw, dict):
                    continue
                call_id = _tool_call_id(raw.get("id"))
                if call_id in call_ids or call_id in ambiguous:
                    continue
                call = _hermes_call(raw)
                if call is None:
                    continue
                messages.append(call)
                if call_id:
                    call_ids[call_id] = bool(call.get("daimon_output"))
    return messages


def from_session_detailed(session_id: str) -> SessionRead:
    """Read a session transcript by id and say why it came back empty, if it
    did. Never raises."""
    db = _load_session_db()
    if db is None:
        return SessionRead([], "unavailable")
    try:
        msgs = db.get_messages_as_conversation(session_id)
    except Exception:
        return SessionRead([], "failed")
    if not msgs:
        return SessionRead([], "empty")
    # #1458: SessionDB records no origin, so a user turn is `unknown`. The
    # content stays RAW (scar 0007: block arrays are flattened by consumers).
    return SessionRead(_hermes_messages(msgs), "ok")


def from_session(session_id: str) -> list[dict]:
    """Read a session transcript by id. Returns [] when hermes is
    unavailable/empty; `from_session_detailed` tells those apart."""
    return from_session_detailed(session_id).messages


def _text_of(content) -> str:
    """Flatten Claude Code message content to plain text.

    String content passes through; block arrays keep only `text` blocks —
    tool calls and results are extracted separately. Thinking stays private.
    """
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [b.get("text", "") for b in content
                 if isinstance(b, dict) and b.get("type") == "text"]
        return "\n".join(p for p in parts if isinstance(p, str) and p).strip()
    return ""


# #359: rendered tool output is a SIGNAL (exit status, test summary, error
# line), not conversation — the useful part lives at the head, and full
# payloads (a Read of a 2000-line file) would bloat the serialize prompt for
# nothing. Cap applies at parse time so every downstream consumer (chunking,
# rendering, quote verification) sees the same bounded text.
_TOOL_RESULT_MAX_CHARS = 500


# Which commands count as a daimon invocation is decided by the shell
# command classifier further down (`_command_runs_daimon`), one function for
# every host. A command is judged by what it RUNS, not by how its text reads.
# The measured trade-offs that shaped the older regex, kept here so the
# evidence survives it:
#   #512  a bare substring is wrong: `rg daimon cli.py` greps ABOUT daimon and
#         its output is a genuine witness (a blanket tool-row strip cost 9.5%
#         of the corpus's verifiable quotes; invocation-scoped detection 0.06%).
#   #781  a backtick is NOT a command substitution here: 127 of 127 corpus rows
#         flagged only by that delimiter were markdown prose, so a backtick span
#         stays literal text and only `$(...)` recurses.
#   #783  prose that starts a line with `daimon` (heredoc bodies, quoted
#         arguments) was ~2.3% of commands flagged only by prose. The scanner
#         closes it structurally: heredoc bodies and quoted strings are data.
#   #778  `timeout N daimon handoff` is the wrapper with real field usage.
#   #585  `sh -c '...'` puts a quote before the command; the script is read
#         from argv, so `rg "daimon" cli.py` stays data.
#   #591  provenance belongs on the message itself; until hosts supply it, this
#         inference is the interim.



_TOOL_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")


def tool_call_message(name, *, mid=None, daimon=False) -> dict | None:
    """Admit the host's bounded tool identifier. Arguments never enter the message."""
    if not isinstance(name, str) or not _TOOL_NAME.fullmatch(name):
        return None
    msg = make_message("tool", name, HOST, tool_call=True)
    if mid:
        msg["id"] = mid
    if daimon:
        msg["daimon_output"] = True
    return msg


def is_daimon_tool_call(name, *commands) -> bool:
    """Classify using only the host's tool name and actual command fields.

    A command is a string (every host) or an argv list (Codex events). Both go
    through the one classifier, so a spelling cannot hide an invocation on one
    host and not on another.
    """
    return ((isinstance(name, str) and "daimon" in name.lower())
            or any(_command_runs_daimon(cmd) for cmd in commands))


def _is_daimon_tool_use(block: dict) -> bool:
    inp = block.get("input")
    return is_daimon_tool_call(block.get("name"),
                               inp.get("command") if isinstance(inp, dict) else None)


def _content_blocks(obj: dict) -> list:
    msg = obj.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(content, str) and content.strip():
        return []  # The wrapped message owns this text.
    if not isinstance(content, list):
        content = obj.get("content")
    return content if isinstance(content, list) else []


def _daimon_tool_use_ids(objects: list[dict]) -> set[str]:
    """ids of every tool_use block that invokes daimon, across the file —
    the prepass that lets a tool_result row know its own provenance (#512).
    A tool result born from a daimon invocation is daimon's own output
    echoed back through the transcript; quote verification must never treat
    it as a witness, and keying on the INVOCATION (not the output shape)
    means every daimon subcommand — current or future — is covered without
    enumerating render formats."""
    ids: set[str] = set()
    for obj in objects:
        for block in _content_blocks(obj):
            if (isinstance(block, dict) and block.get("type") == "tool_use"
                    and _is_daimon_tool_use(block)):
                bid = str(block.get("id") or "").strip()
                if bid:
                    ids.add(bid)
    return ids


def _claude_messages(obj: dict, role: str, mid: str | None,
                     daimon_uses: set[str], delim: str | None) -> list[dict]:
    """Expand a physical row in order, preserving the UUID for its original
    text (or its first result on a result-only row). Additional block IDs
    refer to positions in this immutable row, never to an invocation's args."""
    blocks = _content_blocks(obj)
    messages: list[dict] = []
    pending_text: list[str] = []
    block_text = any(isinstance(block, dict) and block.get("type") == "text"
                     and isinstance(block.get("text"), str) and block["text"].strip()
                     for block in blocks)
    fallback_text = "" if block_text else _content_of(obj)
    text_seen = False
    speaker: str | None = None
    cut = False

    def flush_text(index: int) -> None:
        nonlocal text_seen, speaker, cut
        content = "\n".join(pending_text).strip()
        pending_text.clear()
        if not content:
            return
        if delim and role == "user" and not text_seen and not cut:
            speaker, content, cut = _split_speaker_line(content, delim)
            if not content:
                return
        msg = make_message(role, content, claude_authored_by(obj, role))
        if cut and not text_seen:
            msg["speaker_line"] = True
        if speaker:
            msg["said_by"] = speaker
        said = obj.get("said_by")
        if isinstance(said, str) and said.strip():
            msg["said_by"] = said.strip()
        if text_seen:
            msg["continues_turn"] = True
        if mid:
            msg["id"] = f"{mid}:text:{index}" if text_seen else mid
        text_seen = True
        messages.append(msg)

    for index, block in enumerate(blocks):
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text" and isinstance(block.get("text"), str):
            pending_text.append(block["text"])
            continue
        if kind == "tool_use" and role == "assistant":
            call = tool_call_message(block.get("name"),
                                    mid=f"{mid}:call:{index}" if mid else None,
                                    daimon=_is_daimon_tool_use(block))
            if call:
                flush_text(index)
                messages.append(call)
        elif kind == "tool_result" and mid:
            flush_text(index)
            result = make_message(
                "tool", _text_of(block.get("content"))[:_TOOL_RESULT_MAX_CHARS] or "(no output)",
                HOST, id=f"{mid}:result:{index}" if block_text or fallback_text or messages else mid,
                tool_result=True)
            if block.get("is_error"):
                result["tool_error"] = True
            if str(block.get("tool_use_id") or "").strip() in daimon_uses:
                result["daimon_output"] = True
            messages.append(result)

    if fallback_text:
        pending_text.append(fallback_text)
    flush_text(len(blocks))
    return messages


# #925: a host that serves several people through one session but does not
# author the transcript (the CLI writes the rows and drops unknown keys) has
# exactly one channel left for the sender: a line of its own at the head of
# the user message, delimited by a character it strips from user text first.
# Recognized ONLY when the host declared the delimiter out of band
# (DAIMON_SPEAKER_LINE), only at position zero, only on user rows, and cut
# from content before anything downstream sees it, so it can never be quoted
# as the person's words. `speaker_line` is a discriminating FIELD, set only
# where the cut happened (deadend #20), so undeclared hosts stay byte-identical.
_SPEAKER_KV_RE = re.compile(r'(\w+)=("([^"]*)"|\S+)')


def _split_speaker_line(content: str, delim: str) -> tuple[str | None, str, bool]:
    """(said_by, remaining content, cut?) for a user row's flattened text.

    The line is `<delim>k=v k="v v"...<delim>` followed by a newline (or end).
    `from=` gives the id, `name=` the label; said_by renders as `name (id)`,
    or the bare id, or nothing when the line names no sender. Any other key is
    the host's business and is dropped. A delimiter anywhere but position
    zero is inert."""
    if not delim or not content.startswith(delim):
        return None, content, False
    end = content.find(delim, len(delim))
    if end < 0:
        return None, content, False
    line = content[len(delim):end]
    if "\n" in line:
        return None, content, False
    rest = content[end + len(delim):]
    if rest.startswith("\n"):
        rest = rest[1:]
    fields: dict[str, str] = {}
    for m in _SPEAKER_KV_RE.finditer(line):
        fields[m.group(1).lower()] = (m.group(3) if m.group(3) is not None
                                      else m.group(2)).strip()
    sender = fields.get("from", "")
    name = fields.get("name", "")
    if sender and name:
        who: str | None = f"{name} ({sender})"
    elif sender:
        who = sender
    else:
        who = None
    return who, rest, True


# ---- #988: Kimi Code `wire.jsonl` ----
#
# Kimi Code does not persist a message list. It appends an EVENT log per agent
# at ~/.kimi-code/sessions/<workspace>/<session>/agents/<agent>/wire.jsonl and
# folds it into messages when it reads it back. Two consequences shape this
# branch, both measured on live 0.42.0 sessions (2026-09-09):
#
# 1. ONE prompt is written THREE times. `prompt.accepted`, `turn.prompt` and
#    `context.append_message` carry byte-identical text for the same prompt
#    (hash-compared across three real sessions, every prompt, no exceptions).
#    `context.append_message` is the canonical record — it is literally the
#    event that appends to context — so the other two are treated as mirrors
#    and suppressed. They are not simply ignored: a log cut off mid-turn keeps
#    the mirrors and loses the append, and losing the last prompt of a crashed
#    session is the opposite of what a crash-insurance capture is for.
#
# 2. ONE assistant turn arrives as a run of fragments. `content.part` events
#    carry `{"type": "text", "text": ...}` or `{"type": "think", "think": ...}`;
#    consecutive text fragments are one message, and thinking is dropped for
#    the same reason `_text_of` drops Claude Code's thinking blocks.
#
# Shapes relied on, redacted from real events:
#   {"type":"context.append_message","agentId":"main","message":{"role":"user",
#    "content":[{"type":"text","text":"..."}],"toolCalls":[],
#    "origin":{"kind":"user"}},"time":1788971099794}
#   {"type":"turn.prompt","agentId":"main","input":[{"type":"text","text":"..."}],
#    "origin":{"kind":"user"},"promptId":"...","time":...}
#   {"type":"context.append_loop_event","agentId":"main","event":{
#    "type":"tool.call","toolCallId":"...","name":"Bash",
#    "args":{"command":"..."},"display":{...}},"time":...}
#   {"type":"context.append_loop_event","agentId":"main","event":{
#    "type":"tool.result","parentUuid":"...","toolCallId":"...",
#    "result":{"output":"...","isError":true}},"time":...}
#
# Subagent logs (`agents/<other>/wire.jsonl`) are NOT merged in this slice. A
# parent's log holds only the Agent call and the returned result, so a
# subagent's own reasoning is absent from the main transcript; whether that is
# worth merging is a question for a real multi-agent session, not an
# assumption. Handed a subagent file directly, this branch folds it normally.
#
# `time` is epoch MILLISECONDS (verified: 1788971099794 -> 2026-09-09T16:24:59Z).
#
# 3. Message ids (#1064). Only `tool.call`/`tool.result` carry a native id
#    (`toolCallId`, used since #988). Neither the canonical
#    `context.append_message` row, its surviving mirror, nor a buffered
#    `content.part` run has one, so without an id `why --source` could never
#    bind a Kimi item to the message it quoted and always fell back to the
#    stored-quote disclosure. Every other folded message is now given
#    `kimi-L<n>`, `n` the 1-based PHYSICAL line of `wire.jsonl` it started on
#    (the row's own line for a single-line message; the FIRST contributing
#    `content.part`'s line for a buffered assistant run). Deliberately not a
#    content hash: two byte-identical messages on different lines must not
#    collide. Stable under append: `wire.jsonl` only grows, a line's number
#    never changes, and this module resolves ids at READ time — a checkpoint
#    captured before this landed carries no Kimi message ids and keeps
#    falling back; nothing here rewrites a receipt already on disk.

# Kimi's own scaffolding, appended to context by the host rather than by a
# person: a date-change notice, a permission-mode notice. The direct analogue
# of Claude Code's `isMeta` rows, which this parser has always dropped.
_KIMI_NOISE_ORIGINS = ("injection",)

# Lifecycle events that mirror a prompt already recorded by
# `context.append_message`. See note 1 above.
_KIMI_MIRROR_TYPES = ("prompt.accepted", "turn.prompt", "turn.steer")


def _is_kimi_wire(objects: list[dict]) -> bool:
    """True when the first object is a Kimi wire header. Keyed on the header
    that opens every log Kimi writes, not on a key count, so a
    protocol-widened header still selects the branch."""
    for obj in objects:
        return (obj.get("type") == "metadata"
                and "protocol_version" in obj)
    return False


def _is_kimi_wire_path(path: Path) -> bool:
    """True for `.../agents/<agentId>/wire.jsonl`. The header check above is
    the primary signal; this covers a log whose head was rotated or truncated
    away, which would otherwise fall through to the generic reader."""
    return (path.name == "wire.jsonl"
            and path.parent.parent.name == "agents")


_ANTIGRAVITY_STEP_TYPES = frozenset({
    "USER_INPUT", "PLANNER_RESPONSE", "SYSTEM_MESSAGE", "GENERIC",
})
_AGY_USER_REQUEST_RE = re.compile(
    r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>",
    re.DOTALL,
)


def _is_antigravity_row(obj: dict) -> bool:
    """Discriminating fields of an Antigravity `transcript.jsonl` step row
    (scar 0020: never a key count)."""
    step = obj.get("step_index")
    return (
        isinstance(step, int)
        and not isinstance(step, bool)
        and obj.get("type") in _ANTIGRAVITY_STEP_TYPES
    )


def _is_antigravity_transcript(objects: list[dict]) -> bool:
    return any(_is_antigravity_row(obj) for obj in objects)


def _is_antigravity_path(path: Path) -> bool:
    """True for `.../.system_generated/logs/transcript.jsonl` (or
    `transcript_full.jsonl`) under an Antigravity `brain/<id>/` directory."""
    return (
        path.name in ("transcript.jsonl", "transcript_full.jsonl")
        and path.parent.name == "logs"
        and path.parent.parent.name == ".system_generated"
    )


def _antigravity_user_text(raw: str) -> str:
    """Extract the user's words from an Antigravity USER_INPUT `content` field.

    Antigravity wraps user turns in `<USER_REQUEST>...</USER_REQUEST>` followed
    by `<ADDITIONAL_METADATA>` and optional `<USER_SETTINGS_CHANGE>` tags. The
    extracted substring stays a verbatim slice of the raw row while stripping
    host-injected clock and model-change furniture."""
    match = _AGY_USER_REQUEST_RE.search(raw)
    if match is not None:
        return match.group(1).strip()
    return raw.strip()


def _antigravity_id(obj: dict, line_no: int) -> str:
    step = obj.get("step_index")
    if isinstance(step, int) and not isinstance(step, bool) and step >= 0:
        return f"agy-S{step}"
    return f"agy-L{line_no}"


def _from_antigravity_jsonl(
    numbered: list[tuple[int, dict]],
    fates: dict[int, str],
) -> list[dict]:
    """Fold an Antigravity `transcript.jsonl` trajectory log into messages.

    Total for this format: `USER_INPUT` and `PLANNER_RESPONSE` rows carry the
    visible conversation (`thinking` on planner rows and `SYSTEM_MESSAGE` /
    `GENERIC` step rows are omitted so subagent/task wakeups and raw tool dumps
    are never misattributed to the user)."""
    messages: list[dict] = []
    for line_no, obj in numbered:
        typ = obj.get("type")
        if typ == "USER_INPUT":
            raw = obj.get("content")
            text = _antigravity_user_text(raw) if isinstance(raw, str) else ""
            if not text:
                fates[line_no] = _dropped("no-content")
                continue
            fates[line_no] = ADMITTED
            messages.append(make_message(
                "user",
                text,
                antigravity_authored_by("user", obj.get("source")),
                id=_antigravity_id(obj, line_no),
            ))
        elif typ == "PLANNER_RESPONSE":
            if str(obj.get("status") or "").upper() == "CANCELED":
                fates[line_no] = _dropped("no-content")
                continue
            raw = obj.get("content")
            text = raw.strip() if isinstance(raw, str) else ""
            mid = _antigravity_id(obj, line_no)
            start = len(messages)
            if text:
                messages.append(make_message("assistant", text, HOST, id=mid))
            calls = obj.get("tool_calls")
            if isinstance(calls, list):
                for idx, raw_call in enumerate(calls, 1):
                    if not isinstance(raw_call, dict):
                        continue
                    name, args = raw_call.get("name"), raw_call.get("args")
                    command = (args.get("CommandLine") if name == "run_command"
                               and isinstance(args, dict) else None)
                    call = tool_call_message(name, mid=f"{mid}-call-{idx}",
                                             daimon=is_daimon_tool_call(name, command))
                    if call is not None:
                        messages.append(call)
            fates[line_no] = ADMITTED if len(messages) > start else _dropped("no-content")
    return messages


def _kimi_text(parts) -> str:
    """Flatten a Kimi content-part list to plain text. Only `text` parts —
    `think` parts are the model's reasoning, noise for the serializer."""
    if not isinstance(parts, list):
        return ""
    out = [p.get("text", "") for p in parts
           if isinstance(p, dict) and p.get("type") == "text"]
    return "\n".join(t for t in out if t).strip()


def _kimi_appended_texts(objects: list[dict]) -> dict[str, int]:
    """Prepass: how many times each user text was recorded by the canonical
    `context.append_message`. A mirror whose text is in here is a duplicate;
    a mirror whose text is NOT is the only surviving copy of that prompt."""
    counts: dict[str, int] = {}
    for obj in objects:
        if obj.get("type") != "context.append_message":
            continue
        msg = obj.get("message")
        if not isinstance(msg, dict):
            continue
        text = _kimi_text(msg.get("content"))
        if text:
            counts[text] = counts.get(text, 0) + 1
    return counts


def _kimi_tool_message(event: dict, daimon_calls: set[str]) -> dict | None:
    """A `tool.result` event as a #359 tool message, or None when it carries
    no usable id. Grounding is pointer-based ([mN] marker -> host id), so an
    id-less row cannot be cited and is dropped rather than half-kept. Kimi's
    `toolCallId` is that id: it is stable, and it is what pairs the result
    with the call that produced it."""
    result = event.get("result")
    if not isinstance(result, dict):
        return None
    call_id = _tool_call_id(event.get("toolCallId"))
    if not call_id:
        return None
    output = result.get("output")
    text = (output.strip() if isinstance(output, str) else "")
    msg: dict = make_message(
        "tool", text[:_TOOL_RESULT_MAX_CHARS] or "(no output)", HOST,
        id=call_id, tool_result=True)
    if result.get("isError"):
        msg["tool_error"] = True
    # #512, same provenance rule as the Claude Code branch: a result born from
    # a daimon invocation is daimon's own output echoed back, never a witness.
    if call_id in daimon_calls:
        msg["daimon_output"] = True
    return msg


def _kimi_calls(numbered: list[tuple[int, dict]]) -> tuple[dict[int, dict], set[str], set[str]]:
    """Classify calls before admitting their results, including out-of-order results."""
    calls: dict[int, dict] = {}
    own: set[str] = set()
    opaque: set[str] = set()
    for line_no, obj in numbered:
        event = obj.get("event")
        if (obj.get("type") != "context.append_loop_event" or not isinstance(event, dict)
                or event.get("type") != "tool.call"):
            continue
        name = event.get("name")
        cid = _tool_call_id(event.get("toolCallId"))
        command = None
        if isinstance(name, str) and name.lower() in ("bash", "shell", "cmd"):
            args = _tool_arguments(event.get("args"))
            command = args.get("command") if args is not None else None
            if not isinstance(command, str) or not command.strip():
                if cid:
                    opaque.add(cid)
                continue
        is_own = is_daimon_tool_call(name, command)
        call = tool_call_message(name, mid=f"kimi-L{line_no}", daimon=is_own)
        if call is not None:
            calls[line_no] = call
            if is_own and cid:
                own.add(cid)
        elif cid:
            opaque.add(cid)
    return calls, own, opaque


def _from_kimi_wire(numbered: list[tuple[int, dict]], fates: dict[int, str]) -> list[dict]:
    """Fold a Kimi Code wire event log into conversation messages.

    `numbered` pairs each object with its 1-based PHYSICAL line in the raw
    log (see `_numbered_objects_of`) — the source of the `kimi-L<n>` ids
    stamped below (#1064, see the module-level Kimi note, point 3).

    Total for this format: an unrecognized event type contributes nothing and
    never raises, so a Kimi release that adds events keeps parsing. A log with
    no message-bearing events yields [] — never the raw-blob fallback.

    `fates` (#1292) is the row account: it receives the fate of each line
    this branch reads. A line it does not name is a row with no turn in it."""
    objects = [obj for _line, obj in numbered]
    messages: list[dict] = []
    appended = _kimi_appended_texts(objects)
    calls, daimon_calls, opaque = _kimi_calls(numbered)
    mirrored: set[str] = set()
    buf: list[str] = []
    buf_start_line: int | None = None

    def flush() -> None:
        nonlocal buf_start_line
        text = "\n".join(buf).strip()
        buf.clear()
        if text:
            msg: dict = make_message("assistant", text, HOST)
            if buf_start_line is not None:
                msg["id"] = f"kimi-L{buf_start_line}"
            messages.append(msg)
        buf_start_line = None

    for line_no, obj in numbered:
        typ = obj.get("type")
        if typ == "context.append_message":
            msg = obj.get("message")
            if not isinstance(msg, dict):
                continue
            origin = msg.get("origin")
            kind = origin.get("kind") if isinstance(origin, dict) else None
            if kind in _KIMI_NOISE_ORIGINS:
                continue
            role = str(msg.get("role") or "").lower()
            if role not in ("user", "assistant"):
                continue
            text = _kimi_text(msg.get("content"))
            if not text:
                fates[line_no] = _dropped("no-content")
                continue
            flush()
            fates[line_no] = ADMITTED
            messages.append(make_message(
                role, text, kimi_authored_by(role, origin),
                id=f"kimi-L{line_no}"))
        elif typ in _KIMI_MIRROR_TYPES:
            text = _kimi_text(obj.get("input") if "input" in obj
                              else obj.get("content"))
            if not text:
                fates[line_no] = _dropped("no-content")
                continue
            if appended.get(text):
                continue
            # `prompt.accepted` and `turn.prompt` mirror EACH OTHER too, so the
            # fallback keys on the prompt id both carry (text alone would drop
            # a prompt the user genuinely typed twice).
            key = str(obj.get("promptId") or text)
            if key in mirrored:
                continue
            mirrored.add(key)
            flush()
            fates[line_no] = ADMITTED
            # The mirror names its origin when the host wrote one on it.
            messages.append(make_message(
                "user", text, kimi_authored_by("user", obj.get("origin")),
                id=f"kimi-L{line_no}"))
        elif typ == "context.append_loop_event":
            event = obj.get("event")
            if not isinstance(event, dict):
                continue
            etype = event.get("type")
            if etype == "content.part":
                part = event.get("part")
                if isinstance(part, dict) and part.get("type") == "text":
                    text = str(part.get("text") or "").strip()
                    if text:
                        if not buf:
                            buf_start_line = line_no
                        buf.append(text)
                        fates[line_no] = ADMITTED
                    else:
                        fates[line_no] = _dropped("no-content")
            elif etype == "tool.call":
                call = calls.get(line_no)
                if call is None:
                    fates[line_no] = _dropped("tool-origin-unknown")
                    continue
                flush()
                messages.append(call)
                fates[line_no] = ADMITTED
            elif etype == "tool.result":
                flush()
                if _tool_call_id(event.get("toolCallId")) in opaque:
                    fates[line_no] = _dropped("tool-origin-unknown")
                    continue
                tool_msg = _kimi_tool_message(event, daimon_calls)
                if tool_msg is not None:
                    fates[line_no] = ADMITTED
                    messages.append(tool_msg)
                else:
                    fates[line_no] = _dropped("tool-result-without-id")
    flush()
    return messages


def _numbered_objects_of(text: str) -> list[tuple[int, dict]]:
    """Every parseable JSON object in a JSONL blob, paired with its 1-based
    index from `str.splitlines()` (every line counts, blank or malformed).
    This is the same splitting `_objects_of` has always used, and it matches
    `sed` line numbers for any log whose records contain no raw Unicode line
    separator (`splitlines()` also breaks on U+2028/U+2029/U+0085/\\x0b/
    \\x0c/\\x1c-\\x1e and bare \\r, which `sed -n 'Np'` would not treat as a
    line break; a record containing one of those unescaped inside a JSON
    string would split across two "lines" here and get dropped as malformed,
    the same pre-existing behavior `_objects_of` already had on main). A
    malformed line is skipped, never fatal: a log truncated mid-write by a
    crashed host is exactly the transcript most worth reading.

    Kimi's `kimi-L<n>` message ids (#1064) key off this number; every other
    reader only needs the objects (`_objects_of`, below)."""
    out: list[tuple[int, dict]] = []
    for n, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        out.append((n, obj))
    return out


def _objects_of(text: str) -> list[dict]:
    """Every parseable JSON object in a JSONL blob, in file order."""
    return [obj for _line, obj in _numbered_objects_of(text)]


# Cascade's native transcript and its hooks have different schemas. These
# are the measured transcript types and payload keys (#70).
_WINDSURF_TOOLS = {"run_command": "run_command", "grep_search_v2": "grep_search",
                   "list_directory": "list_directory"}


_ENV_NAME = re.compile(r"[A-Za-z_]\w*=")
_SHELLS = ("sh", "bash", "dash", "ksh", "zsh")
_MAX_WRAPPER_DEPTH = 8
_DURATION = re.compile(r"\d+(?:\.\d+)?[smhd]?")
# Flags that take no value / take one value, per wrapper. A flag outside both
# tables makes the whole call opaque: an unknown option can consume the word
# that would otherwise be read as the command.
_TIMEOUT_FLAGS = {"f": False, "p": False, "v": False, "k": True, "s": True}
_TIMEOUT_LONG = {"--foreground": False, "--preserve-status": False, "--verbose": False,
                 "--kill-after": True, "--signal": True}
_SUDO_FLAGS = {"E": False, "H": False, "n": False, "S": False, "b": False, "k": False,
               "P": False, "A": False, "B": False, "u": True, "g": True, "C": True,
               "D": True, "h": True, "p": True, "r": True, "t": True, "T": True,
               "U": True, "R": True}
_SUDO_LONG = {"--preserve-env": False, "--set-home": False, "--non-interactive": False,
              "--stdin": False, "--background": False, "--reset-timestamp": False,
              "--askpass": False, "--bell": False, "--user": True, "--group": True,
              "--close-from": True, "--chdir": True, "--host": True, "--prompt": True,
              "--role": True, "--type": True, "--command-timeout": True,
              "--other-user": True, "--chroot": True}
# `sudo -s` and `-i` hand the command to a login shell as one string, which this
# parser does not model; they are absent from the tables on purpose.
# From `uv --help`, `uv run --help` and `uv tool run --help` (uv 0.8): value flag
# -> True, bare flag -> False. Global options are legal before the subcommand and
# after it, so every table below is built on the global one.
_UV_GLOBAL_SHORT = {"n": False, "q": False, "v": False, "V": False, "h": False}
_UV_GLOBAL_LONG = {
    "--no-cache": False, "--managed-python": False, "--no-managed-python": False,
    "--no-python-downloads": False, "--quiet": False, "--verbose": False,
    "--native-tls": False, "--offline": False, "--no-progress": False,
    "--no-config": False, "--help": False, "--version": False, "--cache-dir": True,
    "--color": True, "--allow-insecure-host": True, "--directory": True,
    "--project": True, "--config-file": True}
_UV_COMMON_SHORT = {**_UV_GLOBAL_SHORT, "w": True, "i": True, "f": True, "P": True,
                    "C": True, "p": True, "U": False}
_UV_COMMON_LONG = {
    **_UV_GLOBAL_LONG,
    "--isolated": False, "--no-env-file": False, "--no-index": False,
    "--upgrade": False, "--no-sources": False, "--reinstall": False,
    "--compile-bytecode": False, "--no-build-isolation": False, "--no-build": False,
    "--no-binary": False, "--refresh": False,
    "--env-file": True, "--with": True, "--with-editable": True,
    "--with-requirements": True, "--python-platform": True, "--index": True,
    "--default-index": True, "--index-url": True, "--extra-index-url": True,
    "--find-links": True, "--index-strategy": True, "--keyring-provider": True,
    "--upgrade-package": True, "--resolution": True, "--prerelease": True,
    "--fork-strategy": True, "--exclude-newer": True, "--exclude-newer-package": True,
    "--reinstall-package": True, "--link-mode": True, "--config-setting": True,
    "--config-settings-package": True, "--no-build-isolation-package": True,
    "--no-build-package": True, "--no-binary-package": True,
    "--refresh-package": True, "--python": True}
_UV_RUN_SHORT = {**_UV_COMMON_SHORT, "s": False, "m": False}
_UV_RUN_LONG = {
    **_UV_COMMON_LONG,
    "--all-extras": False, "--no-dev": False, "--dev": False, "--only-dev": False,
    "--no-default-groups": False, "--all-groups": False, "--no-editable": False,
    "--exact": False, "--inexact": False, "--active": False, "--no-sync": False,
    "--locked": False, "--frozen": False, "--script": False, "--gui-script": False,
    "--all-packages": False, "--no-project": False, "--module": False,
    "--extra": True, "--no-extra": True, "--group": True, "--no-group": True,
    "--only-group": True, "--package": True}
# `uvx` is `uv tool run`.
_UV_TOOL_SHORT = {**_UV_COMMON_SHORT, "c": True, "b": True}
_UV_TOOL_LONG = {**_UV_COMMON_LONG, "--from": True, "--constraints": True,
                 "--build-constraints": True, "--overrides": True}
_PYTHON_SHORT = {letter: False for letter in "BEIPSObdqsuvVhRxi"} | {"X": True, "W": True}
_PYTHON_LONG = {"--version": False, "--help": False, "--help-env": False,
                "--help-xoptions": False, "--help-all": False,
                "--check-hash-based-pycs": True}


def _skip_flag(args, pos, short, long_, seen=None):
    """Position after the option at args[pos], or None when it is not in the tables.

    Understands `--name=value`, `--name value`, `-xVALUE`, `-x VALUE` and a cluster
    of no-value letters (`-nH`), where a value-taking letter ends the cluster.
    Every letter or long name consumed is added to `seen`.
    """
    word = args[pos]
    if word.startswith("--"):
        name, eq, _ = word.partition("=")
        needs = long_.get(name)
        if needs is None:
            return None
        if seen is not None:
            seen.add(name)
        return pos + (1 if eq or not needs else 2)
    for i, letter in enumerate(word[1:], 1):
        needs = short.get(letter)
        if needs is None:
            return None
        if seen is not None:
            seen.add(letter)
        if needs:
            return pos + (1 if i < len(word) - 1 else 2)
    return pos + 1


def _options_end(args, pos, short, long_, seen=None):
    """Position of the first operand after the options, `--` consumed; None if opaque."""
    while pos < len(args) and args[pos].startswith("-") and args[pos] != "-":
        if args[pos] == "--":
            return pos + 1
        pos = _skip_flag(args, pos, short, long_, seen)
        if pos is None:
            return None
    return pos


def _binary(word):
    """Program name as the OS resolves it: no directory (either separator), any
    case, no .exe. The one normalizer for every comparison and returned word."""
    return re.split(r"[\\/]", word)[-1].lower().removesuffix(".exe")


_NO_COMMAND = "no command left"  # sentinel: the wrappers peeled to nothing


def _unwrap_prefix(argv, pos, budget):
    """(position of the first non-wrapper word, budget left), `_NO_COMMAND` when
    the wrappers leave nothing to run (`env`, `FOO=1`, `env | cut`), or None
    when opaque (an option the tables do not know, spent budget).

    Wrappers are peeled iteratively, so any nesting of VAR=val, env, timeout
    and sudo ends at the program that actually runs. Nothing is re-quoted: a
    shell script stays the single argv word it was. Each layer spends budget.
    """
    while budget > 0:
        while pos < len(argv) and _ENV_NAME.match(argv[pos]):
            pos += 1
        if pos >= len(argv):
            return _NO_COMMAND
        if not argv[pos].strip():
            return None
        binary = _binary(argv[pos])
        pos += 1
        if binary == "env":
            while pos < len(argv):
                word = argv[pos]
                if word == "--":
                    pos += 1
                    break
                if word in ("-i", "--ignore-environment") or _ENV_NAME.match(word):
                    pos += 1
                elif word in ("-u", "--unset") and pos + 1 < len(argv):
                    pos += 2
                elif word.startswith("--unset="):
                    pos += 1
                elif word.startswith("-"):
                    return None  # e.g. env -S splits a new command string
                else:
                    break
        elif binary in ("timeout", "gtimeout", "sudo"):
            short, long_ = ((_TIMEOUT_FLAGS, _TIMEOUT_LONG) if binary != "sudo"
                            else (_SUDO_FLAGS, _SUDO_LONG))
            pos = _options_end(argv, pos, short, long_)
            if pos is None:
                return None
            if binary != "sudo":  # timeout's DURATION precedes the command
                if pos >= len(argv) or not _DURATION.fullmatch(argv[pos]):
                    return None
                pos += 1
        else:
            return pos - 1, budget
        budget -= 1
    return None


def _shell_parse(args):
    """(has -c, has -s, index of the first operand) of a POSIX shell's argv, or
    None when an option is outside the tables (it may consume the apparent
    script). A cluster holding `o` or `O` (`-eo pipefail`) takes one operand per
    such letter."""
    has_c = has_s = False
    pos = 0
    while pos < len(args):
        flag = args[pos]
        if flag in ("--noprofile", "--norc", "--login", "--posix"):
            pos += 1
        elif flag in ("--rcfile", "--init-file"):
            pos += 2  # option and its argument, neither is the script
        elif flag in ("--", "-"):
            pos += 1
            break
        elif not flag.startswith(("-", "+")):
            break
        elif re.fullmatch(r"[-+][acefhiklmnoOpstuvxBCEHPT]+", flag):
            has_c = has_c or (flag.startswith("-") and "c" in flag)
            has_s = has_s or (flag.startswith("-") and "s" in flag)
            pos += 1 + flag.count("o") + flag.count("O")
        else:
            return None
    return has_c, has_s, pos


def _shell_script(args):
    """The word a POSIX shell interprets as its -c script, else None.

    Options and `--` may follow -c, and the first operand after them is the
    script. Without -c the operand is a script file, which is data.
    """
    parsed = _shell_parse(args)
    if parsed is None:
        return None
    has_c, _has_s, pos = parsed
    if not has_c:
        return ""
    return args[pos] if pos < len(args) else None


def _shell_reads_stdin(args):
    """True when a bare shell takes its script from stdin: no -c, and either no
    operand or -s. `bash script.sh <<EOF` hands the body to the script as data.
    Called after `_shell_script`, which already refused an unparseable argv."""
    has_c, has_s, pos = _shell_parse(args)
    return not has_c and (has_s or pos >= len(args))


def _is_daimon_module(name):
    return name == "daimon_briefing" or name.startswith("daimon_briefing.")


def _python_module_run(args):
    """True for `python [options] -m daimon_briefing`, False for any other run,
    None for an option outside the table.

    `c` in a cluster ends option parsing and its value is inline code, which is
    data. `m` takes the rest of its cluster or the next word as the module.
    """
    pos = 0
    while pos < len(args) and args[pos].startswith("-") and args[pos] != "-":
        word = args[pos]
        if word == "--":
            return False  # the operand is a script file
        if word.startswith("--"):
            pos = _skip_flag(args, pos, _PYTHON_SHORT, _PYTHON_LONG)
            if pos is None:
                return None
            continue
        for i, letter in enumerate(word[1:], 1):
            if letter == "c":
                return False
            if letter == "m":
                module = word[i + 1:] or (args[pos + 1] if pos + 1 < len(args) else "")
                return _is_daimon_module(module)
            needs = _PYTHON_SHORT.get(letter)
            if needs is None:
                return None
            if needs:
                pos += 1 if i < len(word) - 1 else 2
                break
        else:
            pos += 1
    return False


def _uv_target(args, uvx=False):
    """The argv `uv run`, `uv tool run` or `uvx` launches, None when opaque.

    Read from argv so a quoted option value cannot hide the program, and returned
    whole so the caller classifies it like any other command (`uv run bash -c ...`).
    Other subcommands (sync, add, pip, lock) launch nothing: [].
    """
    pos = 0
    tool = uvx
    if uvx:
        short, long_ = _UV_TOOL_SHORT, _UV_TOOL_LONG
    else:
        pos = _options_end(args, 0, _UV_GLOBAL_SHORT, _UV_GLOBAL_LONG)
        if pos is None:
            return None
        if args[pos:pos + 1] == ["tool"]:
            pos = _options_end(args, pos + 1, _UV_GLOBAL_SHORT, _UV_GLOBAL_LONG)
            short, long_ = _UV_TOOL_SHORT, _UV_TOOL_LONG
            tool = True
            if pos is None:
                return None
        else:
            short, long_ = _UV_RUN_SHORT, _UV_RUN_LONG
        if args[pos:pos + 1] != ["run"]:
            return []
        pos += 1
    seen = set()
    pos = _options_end(args, pos, short, long_, seen)
    if pos is None:
        return None
    rest = args[pos:]
    if tool and rest:
        # `uvx daimon[extra]@1.0` and `daimon>=0.5` are requirement specifiers
        # (PEP 508 / 440), not part of the command name.
        rest = [re.split(r"[@\[<>=!~;\s]", rest[0], maxsplit=1)[0] or rest[0], *rest[1:]]
    # -m / --module make the operand a module name, run by the interpreter.
    return ["python", "-m", *rest] if seen & {"m", "--module"} else rest


# ---- #1580: one classifier for "did daimon run this shell command?" ----
#
# Every host hands its command field to `is_daimon_tool_call`, which asks
# `_command_runs_daimon`. A string is split into simple commands by `_scan_shell`
# (a bash-like scanner, not shlex: shlex cuts `#` mid-word and cannot see `$( )`
# or heredocs); an argv list (Codex events) skips the scan. Each simple command
# is unwrapped (VAR=val, env, timeout, sudo, uv, a shell's -c script) down to the
# program that actually runs, and only a program named `daimon` (or
# `python -m daimon_briefing`) counts. Ordinary arguments are data, so
# `rg daimon cli.py` is not an invocation and its output stays a witness.
#
# Scanner rules, each measured on the local corpus (173,514 command occurrences):
#   * quotes and heredoc bodies are data, so `git commit -m 'daimon brief'` and a
#     heredoc line that starts with `daimon` do not count. Exception: the body of
#     a heredoc consumed by a bare shell (`bash <<EOF`) is a script.
#   * `#` opens a comment only at the start of a word, as in bash.
#   * `; & | ( ) newline` end a command, and a leading `if then do while ! { }`
#     is skipped: the daimon-end checkpoint flow lives behind `then` and `do`.
#   * `$( )` recurses; a backtick span is literal (#781).
#   * a variable in the program word is opaque unless its tail is static
#     (`$HOME/.venv/bin/daimon`).
# `_Budget` bounds every kind of nesting (wrappers, `sh -c`, `$( )`) at once, so
# a hostile ladder ends as opaque instead of recursing.
#
# Opaque commands (an unknown option, an unterminated quote, a dynamic program
# word, spent budget) are NEVER dropped. They are flagged iff they name `daimon`
# as a standalone word, the same rule for every host. Measured: dropping would
# lose ~1,200 witnesses (0.7% of the corpus) to defend ~27 commands that name the
# word; flagging every mention would flag 177 directory names (`daimon-wt-x`).
# Residual: an obfuscated spelling inside an opaque command (`d""aimon`) is
# missed. That is adversarial, not accidental, and #591 is the real answer.
# Known gaps, measured at zero use: `nohup`, `nice`, `xargs`, `exec`, `eval`,
# `command`, and `D=.../daimon; $D x` (opaque, flagged only if the word shows).
_MAX_SHELL_NODES = 64
_RESERVED_WORDS = frozenset(("!", "{", "}", "if", "then", "else", "elif", "do", "while",
                             "until", "time", "fi", "done"))
_STANDALONE_DAIMON = re.compile(r"(?<![\w/.-])daimon(?![\w/.-])", re.IGNORECASE)
_PLAIN_RUN = re.compile(r"[^\\'\"$#\n \t<>&;|()]+")
_VAR_START = re.compile(r"[A-Za-z_{@*#?0-9]")
_DYNAMIC = ("\0", "\1")  # a `$( )` or a variable left inside a decoded word


class _Unparseable(Exception):
    """The command cannot be resolved to what it runs."""


class _Budget:
    __slots__ = ("nodes",)

    def __init__(self):
        self.nodes = _MAX_SHELL_NODES

    def spend(self):
        self.nodes -= 1
        if self.nodes < 0:
            raise _Unparseable("node budget")


def _quoted_end(text, i, close):
    """Index after the `close` quote of a literal that opened just before text[i]."""
    j = text.find(close, i)
    if j < 0:
        raise _Unparseable("unterminated quote")
    return j + 1


def _dollar_quote_end(text, i):
    """Index after a `$'...'` literal whose opener ends just before text[i]."""
    n = len(text)
    while i < n:
        if text[i] == "'":
            return i + 1
        i += 2 if text[i] == "\\" else 1
    raise _Unparseable("unterminated $'")


def _paren_end(text, i):
    """Index of the `)` closing a `$(` whose opener ends just before text[i]."""
    depth = 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "'":
            i = _quoted_end(text, i + 1, "'")
            continue
        if ch == '"':
            i = _double_quote_end(text, i + 1)
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise _Unparseable("unbalanced $(")


def _double_quote_end(text, i):
    """Index after the `"` closing a double-quoted string that opened before text[i]."""
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
        elif ch == '"':
            return i + 1
        elif ch == "$" and text.startswith("(", i + 1) and not text.startswith("((", i + 1):
            i = _paren_end(text, i + 2) + 1
        else:
            i += 1
    raise _Unparseable("unterminated double quote")


def _decode_double_quoted(body, subs):
    """The word a double-quoted body yields: escapes resolved, `$( )` collected
    into `subs`, variables left as a marker."""
    out = []
    k = 0
    while k < len(body):
        ch = body[k]
        if ch == "\\" and k + 1 < len(body):
            out.append(body[k + 1] if body[k + 1] in '"\\$`' else body[k:k + 2])
            k += 2
        elif ch == "$" and body.startswith("(", k + 1) and not body.startswith("((", k + 1):
            end = _paren_end(body, k + 2)
            subs.append(body[k + 2:end])
            out.append("\0")
            k = end + 1
        elif ch == "$" and _VAR_START.match(body[k + 1:k + 2] or " "):
            out.append("\1")
            k += 1
        else:
            out.append(ch)
            k += 1
    return "".join(out)


def _heredoc_body(text, i, delimiter, strip_tabs):
    """(body, index after the terminator line) for a heredoc whose body starts at
    text[i]. A missing terminator runs to the end, as in bash (which warns)."""
    n = len(text)
    start = i
    while i < n:
        j = text.find("\n", i)
        line = text[i:n if j < 0 else j]
        nxt = n if j < 0 else j + 1
        if (line.lstrip("\t") if strip_tabs else line) == delimiter:
            return text[start:i], nxt
        i = nxt
    return text[start:], n


def _scan_shell(text):
    """(simple commands, `$( )` scripts) of a shell script, or raise _Unparseable.

    A simple command is `(words, heredoc bodies)`. Words are decoded (quotes
    removed, so `"daimon"` and `d'ai'mon` are `daimon`); redirections and
    heredoc bodies leave the word list. One pass, linear in the text.
    """
    segments = []
    subs = []
    words = []
    bodies = []
    cur = []
    have = False
    skip = 0       # redirection targets still to swallow
    pending = []   # heredocs whose body starts at the next newline
    n = len(text)
    i = 0

    def end_word():
        nonlocal cur, have, skip
        if have:
            if skip:
                skip -= 1
            else:
                words.append("".join(cur))
        cur, have = [], False

    def end_command():
        nonlocal words, bodies
        end_word()
        if words:
            segments.append((words, bodies))
        words, bodies = [], []

    while i < n:
        ch = text[i]
        run = _PLAIN_RUN.match(text, i)
        if run:
            cur.append(run.group())
            have = True
            i = run.end()
        elif ch == "\\":
            if i + 1 >= n:
                cur.append("\\")
                have = True
                i += 1
            elif text[i + 1] == "\n":
                i += 2
            else:
                cur.append(text[i + 1])
                have = True
                i += 2
        elif ch == "'":
            end = _quoted_end(text, i + 1, "'")
            cur.append(text[i + 1:end - 1])
            have = True
            i = end
        elif ch == "$" and text.startswith("'", i + 1):
            end = _dollar_quote_end(text, i + 2)
            cur.append(text[i + 2:end - 1])
            have = True
            i = end
        elif ch == '"':
            end = _double_quote_end(text, i + 1)
            cur.append(_decode_double_quoted(text[i + 1:end - 1], subs))
            have = True
            i = end
        elif ch == "$" and text.startswith("((", i + 1):
            cur.append("\1")  # arithmetic: text, not a command
            have = True
            i = _paren_end(text, i + 2) + 1
        elif ch == "$" and text.startswith("(", i + 1):
            end = _paren_end(text, i + 2)
            subs.append(text[i + 2:end])
            cur.append("\0")
            have = True
            i = end + 1
        elif ch == "$" and text.startswith("{", i + 1) and "}" in text[i + 2:]:
            cur.append("\1")
            have = True
            i = text.index("}", i + 2) + 1
        elif ch == "$" and _VAR_START.match(text[i + 1:i + 2] or " "):
            cur.append("\1")
            have = True
            i += 1
        elif ch == "#" and not have:
            while i < n and text[i] != "\n":
                i += 1
        elif ch == "\n":
            end_command()
            i += 1
            while pending:
                delimiter, strip_tabs, sink = pending.pop(0)
                body, i = _heredoc_body(text, i, delimiter, strip_tabs)
                sink.append(body)
        elif ch in " \t":
            end_word()
            i += 1
        elif ch in "<>":
            # a file-descriptor number glued to the operator (`2>`) is not a word
            if have and "".join(cur).isdigit():
                cur, have = [], False
            else:
                end_word()
            if text.startswith("<<<", i):
                skip += 1
                i += 3
            elif text.startswith("<<", i):
                i += 2
                strip_tabs = text.startswith("-", i)
                i += strip_tabs
                while i < n and text[i] in " \t":
                    i += 1
                delimiter = []
                while i < n and text[i] not in " \t\n;&|()<>":
                    if text[i] in "'\"":
                        end = _quoted_end(text, i + 1, text[i])
                        delimiter.append(text[i + 1:end - 1])
                        i = end
                    elif text[i] == "\\":
                        delimiter.append(text[i + 1:i + 2])
                        i += 2
                    else:
                        delimiter.append(text[i])
                        i += 1
                if not delimiter:
                    raise _Unparseable("heredoc without delimiter")
                pending.append(("".join(delimiter), strip_tabs, bodies))
            elif text.startswith("(", i + 1):
                i += 1  # process substitution: the paren below ends a command
            else:
                i += 1
                while i < n and text[i] in "&|<>":
                    i += 1
                skip += 1
        elif ch == "&" and text.startswith(">", i + 1):
            end_word()
            i += 2 + text.startswith(">", i + 2)
            skip += 1
        elif ch in ";&|()":  # end a command
            end_command()
            i += 1
            while i < n and text[i] in ";&|" and ch in ";&|":
                i += 1
        else:  # a `#` inside a word, a lone `$`: ordinary characters
            cur.append(ch)
            have = True
            i += 1
    end_command()  # a heredoc opened on the last line has no body: nothing to read
    return segments, subs


def _run_argv(argv, bodies, budget, depth):
    """True when argv runs daimon, False when it does not, _Unparseable when it
    cannot be told."""
    if depth <= 0:
        raise _Unparseable("depth")
    unwrapped = _unwrap_prefix(argv, 0, depth)
    if unwrapped is None:
        raise _Unparseable("opaque wrapper")
    if unwrapped == _NO_COMMAND:
        return False
    start, depth = unwrapped
    program, *args = argv[start:]
    binary = _binary(program)
    if any(mark in binary for mark in _DYNAMIC):
        raise _Unparseable("dynamic program word")
    if binary == "daimon":
        return True
    if binary in _SHELLS:
        script = _shell_script(args)
        if script is None:
            raise _Unparseable("opaque shell option")
        if script:
            return _run_script(script, budget, depth - 1)
        if _shell_reads_stdin(args):
            return any([_run_script(body, budget, depth - 1) for body in bodies])
        return False
    if binary in ("uv", "uvx"):
        target = _uv_target(args, uvx=binary == "uvx")
        if target is None:
            raise _Unparseable("opaque uv option")
        return _run_argv(target, bodies, budget, depth - 1) if target else False
    if re.fullmatch(r"python[\d.]*t?", binary):
        module = _python_module_run(args)
        if module is None:
            raise _Unparseable("opaque python option")
        return module
    return False


def _run_script(text, budget, depth):
    """True when any command in the script runs daimon. A command that cannot be
    resolved matters only when no other proves a hit: then the script is opaque."""
    budget.spend()
    if depth <= 0:
        raise _Unparseable("depth")
    segments, subs = _scan_shell(text)
    hit = opaque = False
    for words, bodies in segments:
        while words and words[0] in _RESERVED_WORDS:
            words = words[1:]
        if not words:
            continue
        try:
            hit = _run_argv(words, bodies, budget, depth) or hit
        except _Unparseable:
            opaque = True
    for sub in subs:
        try:
            hit = _run_script(sub, budget, depth - 1) or hit
        except _Unparseable:
            opaque = True
    if opaque and not hit:
        raise _Unparseable("opaque command")
    return hit


def _command_runs_daimon(command) -> bool:
    """Did this host command run daimon? `command` is a string or an argv list.

    Anything else, an empty command included, runs nothing the host reported.
    """
    if isinstance(command, str):
        text = command
    elif isinstance(command, list) and command and all(isinstance(w, str) for w in command):
        text = " ".join(command)
    else:
        return False
    if not text.strip():
        return False
    try:
        if isinstance(command, str):
            return _run_script(command, _Budget(), _MAX_WRAPPER_DEPTH)
        return _run_argv(command, (), _Budget(), _MAX_WRAPPER_DEPTH)
    except (_Unparseable, RecursionError):
        # RecursionError: a hostile nest of quotes and `$( )` deeper than the
        # interpreter allows. It is opaque like any other unresolvable text.
        return bool(_STANDALONE_DAIMON.search(text))


def _codex_command(value):
    """The command a Codex shell call carries, or None when the host gave nothing
    usable (absent, empty, or not a string or list of strings): such a call names
    no command, so its output cannot be attributed and the row is dropped."""
    if isinstance(value, str):
        return value if value.strip() else None
    if isinstance(value, list) and value and all(isinstance(w, str) for w in value):
        return value
    return None


def _codex_response_call(payload):
    name = payload.get("name")
    namespace = payload.get("namespace")
    if not isinstance(name, str) or (namespace is not None and not isinstance(namespace, str)):
        return None
    # The code-mode wrapper can run several commands, each with its own
    # CommandExecution item and unrelated ID. Its JS and composite output
    # cannot establish which inner tool produced a given result. wait and
    # write_stdin carry a cell/session handle, not the originating call ID,
    # so their output can also be a continuation of a Daimon invocation.
    label = f"{namespace}.{name}" if namespace else name
    builtin = label.lower().removeprefix("functions.")
    # multi_tool_use.parallel fans out to inner calls whose outputs arrive as
    # one composite result, so no inner call can be attributed.
    if builtin in ("exec", "wait", "write_stdin", "multi_tool_use.parallel"):
        return None
    commands = ()
    if builtin in ("exec_command", "shell_command", "shell", "container.exec"):
        args = _tool_arguments(payload.get("arguments"))
        if args is None:
            return None
        commands = _codex_command(args.get("cmd", args.get("command")))
        if commands is None:
            return None
        commands = (commands,)
    # The result uses call_id. Only an independent response-item ID can
    # also bind the invocation without making two different messages share a citation.
    mid = _tool_call_id(payload.get("id"))
    if mid == _tool_call_id(payload.get("call_id")):
        mid = ""
    return tool_call_message(label, mid=mid, daimon=is_daimon_tool_call(label, *commands))


def _codex_output(value):
    """None for absent/unsupported evidence, empty string for a recorded empty result."""
    if isinstance(value, list):
        texts = [block["text"].strip() for block in value
                 if isinstance(block, dict) and block.get("type") == "input_text"
                 and isinstance(block.get("text"), str)]
        if value and not texts:
            return None
        value = "\n".join(texts)
    return value.strip()[:_TOOL_RESULT_MAX_CHARS] if isinstance(value, str) else None


def _codex_tool_rows(numbered):
    """Merge response items and completed command events by their host call ID.

    Keep independent call and result positions. Replays never create another
    witness. A known self-call from either spelling masks both messages.
    """
    rows = {}
    calls = {}
    results = {}
    evidence_rank = {}
    families = {}
    own = set()
    # Call ids with a declaration this parser refuses to attribute (opaque
    # command, composite tool, or a second declaration of another kind). The id
    # then names nothing trustworthy, so no row bearing it survives, whichever
    # order the declarations arrived in.
    opaque = set()
    for line, obj in numbered:
        if obj.get("type") not in ("event_msg", "response_item"):
            continue
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            continue
        kind = payload.get("type")
        call = None
        output = None
        code = None
        failed = False
        if obj.get("type") == "response_item":
            if kind not in ("function_call", "custom_tool_call",
                            "function_call_output", "custom_tool_call_output"):
                continue
            cid = _tool_call_id(payload.get("call_id"))
            if not cid:
                continue
            if kind.endswith("_output"):
                if families.get(cid) != kind.removesuffix("_output"):
                    continue
                output = _codex_output(payload.get("output"))
            else:
                if payload.get("status") not in (None, "completed"):
                    continue
                call = _codex_response_call(payload)
                if call is None or families.get(cid, kind) != kind:
                    opaque.add(cid)
                if call and cid not in families:
                    families[cid] = kind
                    # A completed event may precede its request mirror. Keep
                    # the original position but use the actual tool name and ID.
                    if cid in calls:
                        calls[cid].update(call)
        elif obj.get("type") == "event_msg" and kind == "item_completed":
            item = payload.get("item")
            if not isinstance(item, dict) or item.get("type") != "CommandExecution":
                continue
            if item.get("status") not in (None, "completed", "failed"):
                continue
            cid = _tool_call_id(item.get("id"))
            argv = item.get("command")
            commands = _codex_command(argv) if isinstance(argv, list) else None
            if not cid:
                continue
            if commands is None:
                opaque.add(cid)
                continue
            call = tool_call_message("CommandExecution",
                                     daimon=is_daimon_tool_call("CommandExecution", commands))
            output = _codex_output(item.get("aggregated_output"))
            code = item.get("exit_code")
            failed = item.get("status") == "failed" or (type(code) is int and code != 0)
        else:
            continue
        if call:
            if call.get("daimon_output"):
                own.add(cid)
            if cid not in calls:
                calls[cid] = call
                rows.setdefault(line, []).append(call)
        # A mirror can supply the real output after an exit status or an
        # explicitly empty result. Upgrade in place, at the first result's position.
        if output:
            rank, content = 3, output
        elif type(code) is int:
            rank, content = 2, f"exit code {code}"
        elif failed:
            rank, content = 1, "failed"
        elif output == "":
            rank, content = 0, "(no output)"
        else:
            continue
        if cid not in results:
            results[cid] = make_message("tool", content, HOST, id=cid, tool_result=True)
            rows.setdefault(line, []).append(results[cid])
            evidence_rank[cid] = rank
        elif rank > evidence_rank[cid]:
            results[cid]["content"] = content
            evidence_rank[cid] = rank
        if failed and cid in results:
            results[cid]["tool_error"] = True
    for cid in own:
        calls[cid]["daimon_output"] = True
        if cid in results:
            results[cid]["daimon_output"] = True
    dropped = {id(m) for cid in opaque for m in (calls.get(cid), results.get(cid)) if m}
    if dropped:
        rows = {line: kept for line, msgs in rows.items()
                if (kept := [m for m in msgs if id(m) not in dropped])}
    return rows


def _from_jsonl(text: str, speaker_line: str | None = None,
                kimi: bool = False,
                antigravity: bool = False) -> list[dict]:
    """The messages of `_from_jsonl_accounted`; see there."""
    return _from_jsonl_accounted(text, speaker_line, kimi, antigravity)[0]


def _from_jsonl_accounted(text: str, speaker_line: str | None = None,
                          kimi: bool = False,
                          antigravity: bool = False
                          ) -> tuple[list[dict], "RowAccount"]:
    """Parse a JSONL agent transcript into conversation messages, and account
    for every non-empty line of it (#1292).

    Claude Code exposes stable-enough user/assistant rows today. Codex also
    exposes a `transcript_path` to hooks, but its docs explicitly say the format
    is not stable, so this parser accepts a small set of role/content shapes and
    ignores everything else. A noise-only file returns [] — never the raw-blob
    fallback.

    `kimi` forces the Kimi Code branch for a file whose PATH says it is a wire
    log even though its header is gone (see `_is_kimi_wire_path`).

    The account is built in the same pass that builds the messages, by the
    branch that wins, and with the same `excluded_reason` the coverage
    sidecar uses (scar 0149): each branch records the fate of the lines it
    reads in `fates`, and `_row_account` buckets whatever it did not name as
    a row with no turn in it.
    """
    numbered = _numbered_objects_of(text)
    objects = [obj for _line, obj in numbered]
    nonempty = sum(1 for line in text.splitlines() if line.strip())

    def done(messages: list[dict], fates: dict[int, str]):
        return messages, _row_account(nonempty, numbered, fates)

    # #988: Kimi Code writes an event log, not a message list, so its branch
    # runs first and is total — a wire log must never fall through to the
    # generic reader below, which would read its `type` keys as roles.
    # #1064: the numbered form, not `objects` — `_from_kimi_wire` keys its
    # message ids on physical line number.
    if kimi or _is_kimi_wire(objects):
        fates: dict[int, str] = {}
        return done(_from_kimi_wire(numbered, fates), fates)

    if antigravity or _is_antigravity_transcript(objects):
        agy_fates: dict[int, str] = {}
        return done(_from_antigravity_jsonl(numbered, agy_fates), agy_fates)

    # Current Codex rollouts emit each visible turn twice: once as an
    # `event_msg` and once as a nested `response_item`. Prefer the event stream
    # when present so platform-injected developer context and duplicate turns
    # never reach the serializer.
    codex_tools = _codex_tool_rows(numbered)
    codex_speech: dict[int, list[dict]] = {}
    codex_fates: dict[int, str] = {}
    for line_no, obj in numbered:
        if obj.get("type") not in ("event_msg", "response_item"):
            continue
        if obj.get("type") != "event_msg":
            continue
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            continue
        payload_type = payload.get("type")
        role = {"user_message": "user", "agent_message": "assistant"}.get(
            str(payload_type or "")
        )
        content = payload.get("message")
        if role:
            codex_fates[line_no] = _dropped("no-content")
        if role and isinstance(content, str) and content.strip():
            codex_fates[line_no] = ADMITTED
            # The event stream carries no client_id: nothing says who typed it.
            codex_speech[line_no] = [make_message(
                role, content.strip(), no_signal_authorship(role))]
            continue
        # Codex CLI 0.147.0 (#622) dropped user_message/agent_message events:
        # visible turns now arrive as item_completed with a PascalCase
        # item.type and text as a content-block list. Block-type case differs
        # by role in the field (UserMessage blocks say "text", AgentMessage
        # blocks say "Text") — match it case-insensitively. AgentMessage
        # phases (commentary, final_answer) are both assistant content.
        if payload_type != "item_completed":
            continue
        item = payload.get("item")
        if not isinstance(item, dict):
            continue
        role = {"UserMessage": "user", "AgentMessage": "assistant"}.get(
            str(item.get("type") or "")
        )
        if role is None:
            continue
        codex_fates[line_no] = _dropped("no-content")
        blocks = item.get("content")
        if not isinstance(blocks, list):
            continue
        parts = []
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if str(block.get("type") or "").lower() != "text":
                continue
            block_text = block.get("text")
            if isinstance(block_text, str) and block_text.strip():
                parts.append(block_text.strip())
        joined = "\n".join(parts)
        if joined:
            codex_fates[line_no] = ADMITTED
            # A plain UserMessage carries the client's own `client_id`;
            # injected history does not. Correlation, not a documented
            # contract, so the absence is `unknown`, never `host`.
            if role == "user":
                by = PERSON if item.get("client_id") else UNKNOWN
            else:
                by = HOST
            codex_speech[line_no] = [make_message(role, joined, by)]
    if codex_speech:
        codex_fates.update(dict.fromkeys(codex_tools, ADMITTED))
        rows = {**codex_speech, **codex_tools}
        return done([msg for line in sorted(rows) for msg in rows[line]], codex_fates)

    # Windsurf Cascade's native transcript (#70): rows carry
    # {type, status, <payload-key>} and the payload key does NOT always equal
    # the type (grep_search_v2 keeps payload key grep_search) — so text
    # carriers are matched by type, never derived from it. The `status` key
    # (deliberately NOT a key count: a schema-widened row must still parse,
    # or the whole branch silently disables and the role-less fallback drops
    # every planner_response) is what distinguishes a genuine Cascade row
    # from other hosts' JSONL that happens to reuse a `user_input` key.
    # canceled lines are dropped; done AND error both serialize (a
    # failed-but-emitted response is still context).
    windsurf_messages: list[dict] = []
    windsurf_fates: dict[int, str] = {}
    for line_no, obj in numbered:
        obj_type = obj.get("type")
        if isinstance(obj_type, str) and obj_type in _WINDSURF_TOOLS:
            payload = obj.get(_WINDSURF_TOOLS[obj_type])
            if obj.get("status") in ("done", "error") and isinstance(payload, dict):
                cmd = payload.get("command") if obj_type == "run_command" else None
                if obj_type != "run_command" or isinstance(cmd, str):
                    call = tool_call_message(obj_type, daimon=is_daimon_tool_call(obj_type, cmd))
                    assert call is not None  # _WINDSURF_TOOLS contains literal tool identifiers
                    windsurf_messages.append(call)
                    windsurf_fates[line_no] = ADMITTED
            continue
        if obj_type not in ("user_input", "planner_response"):
            continue
        if "status" not in obj:
            continue
        windsurf_fates[line_no] = _dropped("no-content")
        if obj.get("status") == "canceled":
            continue
        role = "user" if obj_type == "user_input" else "assistant"
        payload = obj.get(obj_type)
        if not isinstance(payload, dict):
            continue
        text_key = "user_response" if obj_type == "user_input" else "response"
        payload_text = payload.get(text_key)
        if isinstance(payload_text, str) and payload_text.strip():
            windsurf_fates[line_no] = ADMITTED
            # The hook builds the user line from the pre-user-prompt payload:
            # it is what the person submitted.
            windsurf_messages.append(make_message(
                role, payload_text.strip(),
                PERSON if role == "user" else HOST))
    if windsurf_messages:
        return done(windsurf_messages, windsurf_fates)

    messages: list[dict] = []
    fates = {}
    daimon_uses = _daimon_tool_use_ids(objects)  # #512 provenance prepass
    delim = (speaker_line if speaker_line is not None
             else config.speaker_line_delimiter())
    for line_no, obj in numbered:
        if line_no in codex_tools:
            messages.extend(codex_tools[line_no])
            fates[line_no] = ADMITTED
            continue

        # The generic/Claude schema owns these flags. Native adapters use
        # their own event types and statuses, even when field names coincide.
        excluded = excluded_reason(obj)
        if excluded is not None:
            fates[line_no] = f"excluded:{excluded}"
            continue
        role = admitted_role(obj)
        if role is None:
            if _row_kind(obj) is not None:
                # A declared type the table does not name: never a turn.
                fates[line_no] = _dropped("unknown-row-type")
            continue  # else no fate named: no role (`_row_account`)
        # #358: Claude Code rows carry a stable per-message `uuid` —
        # keep it as the message id so verbatim items can bind to the
        # exact transcript entry their quote came from. A discriminating
        # FIELD, not a row shape (deadend #20): rows without a usable
        # string uuid omit the ID.
        raw_uuid = obj.get("uuid")
        mid = (raw_uuid.strip()
               if isinstance(raw_uuid, str) and raw_uuid.strip() else None)
        row_messages = _claude_messages(obj, role, mid, daimon_uses, delim)
        messages.extend(row_messages)
        fates[line_no] = (ADMITTED if row_messages
                          else _dropped(_empty_row_reason(obj, mid)))
    return done(messages, fates)


def _block_types(obj: dict) -> set[str]:
    """The `type` of every content block in a row, wherever the row keeps its
    content: under `message` (Claude Code's wrapper) or at the top level (a
    plain Messages-API row)."""
    kinds: set[str] = set()
    msg = obj.get("message")
    for holder in (msg if isinstance(msg, dict) else {}, obj):
        content = holder.get("content")
        if isinstance(content, list):
            kinds.update(str(b.get("type")) for b in content
                         if isinstance(b, dict))
    return kinds


def _empty_row_reason(obj: dict, mid: str | None) -> str:
    """Why a row with a role carried no admitted turn (#1292): a tool result
    that has no host id to be cited by (kept out by design, #359), a row of
    tool calls only, or nothing at all."""
    kinds = _block_types(obj)
    if "tool_result" in kinds and mid is None:
        return "tool-result-without-id"
    if "tool_use" in kinds:
        return "tool-use-only"
    return "no-content"


# #1178: the rows no capture reads, one stable code per rule, in check order.
# The codes are a contract: one may be added, never removed or renamed.
#
# #1292: the host's own bookkeeping rows are named too, one code per top-level
# `type`, and the code IS the type. They are the rows a Claude Code transcript
# holds that are not the conversation (read off the files on one machine, 951
# of them: a session that was opened and left holds nothing else). Naming them
# is what lets a file of only these rows be told apart from a file nobody
# could read: an unknown shape is dropped, never excluded.
_BOOKKEEPING_ROWS = {
    "session-owner": "who owns the session: account and organization ids",
    "file-history-snapshot": "a snapshot of the files the session touched",
    "file-history-delta": "a change to that file snapshot",
    "last-prompt": "the host's record of the last prompt typed",
    "ai-title": "the title the host generated for the session",
    "mode": "the host's mode switch",
    "permission-mode": "the host's permission mode switch",
    "queue-operation": "an operation on the host's prompt queue",
    "system": "a host notice, not a turn of the conversation",
    "summary": "the host's title row for a compacted session",
    "pr-link": "a pull request the session is linked to",
    "bridge-session": "the host's remote bridge session record",
    "cost-state": "the host's running cost counters",
    "tools-used": "the host's list of tools the session used",
    "atis-latch": "a host latch record",
    "api-request": "a record of a model API request",
    "api-request-blob": "the body of a recorded model API request",
    "api-request-shape": "the shape of a recorded model API request",
}
EXCLUDED_ROWS = MappingProxyType({
    "sidechain": "a row the host marks isSidechain (a sub-agent exchange)",
    "meta": "a row the host marks isMeta (host-written, not the person)",
    "attachment": ("a row whose top-level type is attachment, whatever its "
                   "inner type: hook and host injections"),
    "compact-summary": ("a row the host marks isCompactSummary: text the "
                        "model wrote, never credited to the person"),
    **{kind: f"a host bookkeeping row: {meaning}"
       for kind, meaning in _BOOKKEEPING_ROWS.items()},
})
EXCLUDED_CODES = tuple(EXCLUDED_ROWS)

# #1292: the rows a loader reads and does not admit, one stable code per
# reason. Together with EXCLUDED_ROWS they close the account: every non-empty
# line of a transcript is admitted, excluded (a code above) or dropped (a code
# here). The codes are a contract like the ones above: one may be added, never
# removed or renamed.
DROP_REASONS = MappingProxyType({
    "no-role": ("a row that carries no conversational turn for its adapter: "
                "no user or assistant role, or an event type the adapter "
                "does not read"),
    "unknown-row-type": ("a row whose top-level type the adapter does not "
                         "admit as a turn, whatever role it carries"),
    "no-content": "a row with a turn and no text in it",
    "tool-result-without-id": ("a tool result with no host id to be cited by "
                               "(kept out by design, #359)"),
    "tool-use-only": "a row with only tool-call blocks and no usable tool name",
    "tool-origin-unknown": "a tool invocation could not be classified, or a result belongs to it",
    "unparsable-line": "a non-empty line that is not a JSON object",
})
DROP_CODES = tuple(DROP_REASONS)
ADMITTED = "admitted"


def _dropped(reason: str) -> str:
    return f"dropped:{reason}"


class RowAccount(NamedTuple):
    """Where every non-empty line of a transcript went (#1292).

    `rows` is the number of non-empty lines; `admitted`, the values of
    `excluded` (keyed by an `EXCLUDED_ROWS` code) and the values of `dropped`
    (keyed by a `DROP_REASONS` code) sum to it. The loader builds it in the
    same pass that builds the messages, so nothing downstream has to guess
    whether an empty read was an empty file or a file nobody could read."""
    rows: int
    admitted: int
    excluded: Mapping[str, int]
    dropped: Mapping[str, int]

    def drop_notes(self) -> list[str]:
        """One `rows-dropped: <reason>=<n>` transcript note per reason that
        dropped a row, in `DROP_CODES` order."""
        return [f"rows-dropped: {code}={self.dropped[code]}"
                for code in DROP_CODES if self.dropped.get(code)]


def _row_account(rows: int, numbered: list[tuple[int, dict]],
                 fates: dict[int, str]) -> RowAccount:
    """Close the account of a JSONL transcript: the fate each branch named
    for a line, `no-role` for a parsed line it named none for, and
    `unparsable-line` for the non-empty lines that never became an object."""
    admitted = 0
    excluded = dict.fromkeys(EXCLUDED_CODES, 0)
    dropped = dict.fromkeys(DROP_CODES, 0)
    for line_no, _obj in numbered:
        kind, _, code = fates.get(line_no, _dropped("no-role")).partition(":")
        if kind == ADMITTED:
            admitted += 1
        elif kind == "excluded":
            excluded[code] += 1
        else:
            dropped[code] += 1
    dropped["unparsable-line"] += rows - len(numbered)
    return RowAccount(
        rows, admitted,
        MappingProxyType({k: n for k, n in excluded.items() if n}),
        MappingProxyType({k: n for k, n in dropped.items() if n}))


def _text_account(messages: list[dict],
                  lines: list[tuple[bool, str | None]]) -> RowAccount:
    """The account of a markdown or plain-text transcript. `lines` holds one
    `(has_content, role)` pair per non-empty line, where `role` is the turn
    the line sits in (None before the first role marker)."""
    admitted = no_role = no_content = 0
    for has_content, role in lines:
        if role is None:
            no_role += 1
        elif has_content:
            admitted += 1
        else:
            no_content += 1
    if messages and not admitted:
        # The blob fallback: no marker produced a turn, the whole text is one.
        admitted, no_role, no_content = len(lines), 0, 0
    dropped = {k: n for k, n in (("no-role", no_role),
                                 ("no-content", no_content)) if n}
    return RowAccount(len(lines), admitted, MappingProxyType({}),
                      MappingProxyType(dropped))

SUMMARY_FIRST_NOTE = "compact-summary-only-context"


def excluded_reason(obj: dict) -> str | None:
    """Why a transcript row never reaches a capture, or None when it may.

    THE single place that decides. The message loop and the coverage sidecar
    both call it: a summary row is `type: user`, so a rule known to only one
    of the two would leave the sidecar a row longer than the messages and
    flip every compacted session to `coverage_incomplete`. An attachment is
    excluded by its ROW TYPE, whatever its inner type and even when it also
    carries a `message`, because hooks (daimon's own briefing among them)
    write their output as attachments.
    """
    if obj.get("isSidechain"):
        return "sidechain"
    if obj.get("isMeta"):
        return "meta"
    if obj.get("type") == "attachment":
        return "attachment"
    if obj.get("isCompactSummary"):
        return "compact-summary"
    kind = obj.get("type")
    # A named bookkeeping type is excluded unconditionally: its rows are never
    # turns, even when one carries `message.role` for the shape of a recorded
    # request (#1458, #1292). Any other type is decided by `admitted_role`.
    if isinstance(kind, str) and kind in _BOOKKEEPING_ROWS:
        return kind
    return None


def _carries_conversation(obj: dict, delim: str | None) -> bool:
    """Whether the generic adapter can read conversation or tool activity here."""
    role = admitted_role(obj)
    if role is None:
        return False
    uuid = obj.get("uuid")
    mid = uuid.strip() if isinstance(uuid, str) else None
    return bool(_claude_messages(obj, role, mid, set(), delim))


def _summary_opens(objects: list[dict]) -> bool:
    """True when no message precedes the first compaction summary, so the
    capture starts without the context the summary was made from. Rows the
    loader drops anyway (sidechain, meta, attachment, empty rows) do not
    count as earlier context."""
    delim = config.speaker_line_delimiter()
    for obj in objects:
        reason = excluded_reason(obj)
        if reason == "compact-summary":
            return admitted_role(obj) is not None
        if reason is None and _carries_conversation(obj, delim):
            return False
    return False


# The generic adapter's allow-list: the top-level `type` (or `event`) a row
# must declare to be a turn, and the role it carries. A row never becomes a
# turn because it holds a role-shaped field. A type not named here is dropped
# as `unknown-row-type`; naming one here is how a new host row type is read.
ADMITTED_ROW_TYPES = MappingProxyType({
    "user": "user", "assistant": "assistant",
    "user_input": "user", "user_message": "user", "prompt": "user",
    "assistant_message": "assistant", "assistant_response": "assistant",
    "agent_message": "assistant", "response": "assistant",
})


def _row_kind(obj: dict) -> str | None:
    """The type a row declares: its `type`, else its `event`, else None."""
    for key in ("type", "event"):
        val = obj.get(key)
        if val is None or val == "":
            continue
        return val.lower() if isinstance(val, str) else "<non-string>"
    return None


def admitted_role(obj: dict) -> str | None:
    """The role of a row the generic adapter admits as a turn, else None.

    THE single admission rule: the message loop, the coverage sidecar and the
    conversation checks all call it. A row that declares a type is a turn only
    when `ADMITTED_ROW_TYPES` names it (the declared type wins over any role
    field). A row that declares none is a plain Messages row: its top-level
    `role`, else its `message.role`."""
    kind = _row_kind(obj)
    if kind is not None:
        return ADMITTED_ROW_TYPES.get(kind)
    msg = obj.get("message")
    for holder in (obj, msg if isinstance(msg, dict) else {}):
        val = str(holder.get("role") or "").lower()
        if val in ("user", "assistant"):
            return val
    return None


def _content_of(obj: dict) -> str:
    """Best-effort content extraction for known JSONL transcript shapes."""
    msg = obj.get("message")
    if isinstance(msg, dict):
        text = _text_of(msg.get("content"))
        if text:
            return text

    text = _text_of(obj.get("content"))
    if text:
        return text

    for key in ("text", "prompt", "response"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()

    user_input = obj.get("user_input")
    if isinstance(user_input, dict):
        for key in ("user_response", "prompt", "text", "content"):
            val = user_input.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()

    return ""


def _stamp_epoch(stamp) -> float | None:
    """Epoch seconds for a transcript row's `timestamp`, or None when absent or
    malformed. Accepts fractional seconds and a trailing Z (Claude Code rows emit
    e.g. `2026-07-01T10:05:30.500Z`), unlike store._created_epoch's strict
    checkpoint format — the two clocks carry different precisions on purpose."""
    if not isinstance(stamp, str):
        return None
    try:
        dt = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _kimi_epoch(stamp) -> float | None:
    """Epoch seconds for a Kimi wire event's `time`, which is epoch
    MILLISECONDS. None for anything that is not a number, and for a boolean:
    `bool` is an `int` in Python, so `True / 1000` reads as 0.001 seconds past
    the epoch. It never wins the max against a real stamp, but in a log whose
    only numeric `time` is a stray flag it is the only candidate, and the
    capture would report a 1970 end instead of falling back to the mtime."""
    if isinstance(stamp, bool) or not isinstance(stamp, (int, float)):
        return None
    return stamp / 1000.0


# How much of a transcript's end `last_timestamp` reads before it falls back
# to the whole file. Discovery (`importer.discover`, #1236) asks the stamp
# of every transcript of the project, so the cost per file must not grow
# with the file: 64 KB holds hundreds of rows on every host, and the last
# stamp is at the end by construction.
STAMP_TAIL_BYTES = 64 * 1024


def _head_and_tail(p: Path) -> tuple[str, str, bool]:
    """(first row, the rows in the last `STAMP_TAIL_BYTES`, whole) of a
    file, decoded strictly. `whole` is True when the file fit and the
    second element is the entire text (the first is then empty: every row
    is already in the second). For a larger file the first element is the
    opening row, read on its own so a Kimi wire header is still seen (it
    only selects a branch, so it decodes with replacement: a head that is
    not UTF-8 is not a header, and it is read no further than
    `STAMP_TAIL_BYTES`: a first row longer than that is not a header
    either), and the tail starts after the first newline past the cut, so
    a row the cut split (and any multibyte character it split) is dropped
    rather than decoded. The tail decodes strictly; raises OSError and
    UnicodeDecodeError like `read_text`. The read is bounded by twice
    `STAMP_TAIL_BYTES` whatever the file holds."""
    size = p.stat().st_size
    if size <= STAMP_TAIL_BYTES:
        return "", p.read_text(encoding="utf-8"), True
    with p.open("rb") as handle:
        head = handle.readline(STAMP_TAIL_BYTES)
        handle.seek(size - STAMP_TAIL_BYTES)
        handle.readline()
        tail = handle.read()
    return head.decode("utf-8", errors="replace"), tail.decode("utf-8"), False


def _max_stamp(objects, kimi: bool, antigravity: bool = False) -> float | None:
    best = None
    for obj in objects:
        if kimi:
            epoch = _kimi_epoch(obj.get("time"))
        elif antigravity or _is_antigravity_row(obj):
            raw_stamp = obj.get("timestamp") if "timestamp" in obj else obj.get("created_at")
            epoch = _stamp_epoch(raw_stamp)
        else:
            epoch = _stamp_epoch(obj.get("timestamp"))
        if epoch is not None and (best is None or epoch > best):
            best = epoch
    return best


def last_timestamp(path) -> str | None:
    """Session-end stamp for a `.jsonl` transcript: the max top-level `timestamp`
    across rows, normalized to the checkpoint `created` format (#123). The max —
    not the last row — so out-of-order rows can't report an early end. None for
    non-jsonl files, unreadable or undecodable files, or stamp-free
    transcripts; callers fall back (`capture.session_end_stamp` uses the
    file mtime).

    Reads the last `STAMP_TAIL_BYTES` first and takes the max stamp among
    those rows; only a tail with no stamp at all sends it back to the whole
    file (#1236). The max over the tail is the max over the file whenever
    the tail holds any stamp, since rows are appended in order: a session
    cannot have ended before its last written rows. A file that fits in
    the tail is read whole as before."""
    p = Path(path)
    if p.suffix != ".jsonl":
        return None
    try:
        head, tail, whole = _head_and_tail(p)
    except (OSError, UnicodeDecodeError):
        # A tail cut mid-character by a crashed host is still a transcript;
        # the caller's mtime fallback stands in for the stamp (#1236).
        return None
    # #988: Kimi stamps every event with `time` in epoch MILLISECONDS and has
    # no `timestamp` key at all, so without this branch every Kimi capture
    # reports no session-end stamp and the ledger falls back to file mtime.
    # The header that selects the branch is the file's first row, read on
    # its own when the file is larger than the tail.
    objects = _objects_of(tail)
    head_objs = _objects_of(head) or objects
    kimi = _is_kimi_wire(head_objs) or _is_kimi_wire_path(p)
    antigravity = _is_antigravity_transcript(head_objs) or _is_antigravity_path(p)
    best = _max_stamp(objects, kimi, antigravity)
    if best is None and not whole:
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        best = _max_stamp(_objects_of(text), kimi, antigravity)
    if best is None:
        return None
    return datetime.fromtimestamp(best, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def recorded_cwd(path) -> str | None:
    """The project directory a `.jsonl` transcript recorded, or None (#1236).

    Claude Code stamps `cwd` on every row; a Codex rollout carries it on its
    `session_meta` row, at the top level or under `payload`. The first
    non-empty string wins, read the same way `last_timestamp` reads its
    rows. `daimon import` checks it against `--project` before any spend,
    so a transcript of another repo is refused rather than filed into the
    wrong bucket. A host that records no directory (Windsurf, a markdown
    export) answers None; so does a non-jsonl, unreadable, undecodable or
    empty file. Never raises.

    Reads row by row and stops at the first answer, where `last_timestamp`
    reads the whole file: discovery (`importer.discover`) asks this of
    every transcript under every host root on the machine, most of which
    belong to other projects, and both hosts put the directory on the first
    row (Claude Code on every row, Codex on `session_meta`), so the usual
    cost is one line. The line split is the file's own (`\\n`, `\\r`), not
    `splitlines()`: a row holding a raw U+2028 inside a string parses here
    where the whole-file readers drop it. No host writes one unescaped,
    and the only way it could change the answer is a first row that both
    holds one and records a different directory from the rows after it."""
    p = Path(path)
    if p.suffix != ".jsonl":
        return None
    try:
        with p.open(encoding="utf-8") as handle:
            for line in handle:
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(obj, dict):
                    continue
                for holder in (obj, obj.get("payload")):
                    if not isinstance(holder, dict):
                        continue
                    raw = holder.get("cwd")
                    if isinstance(raw, str) and raw.strip():
                        return raw.strip()
    except (OSError, UnicodeDecodeError):
        return None
    return None


# Matches "**user**:", "user:", "**Assistant**:" etc. at line start.
_ROLE_RE = re.compile(r"^\s*\**\s*(user|assistant|system|tool)\s*\**\s*:\s*", re.IGNORECASE)


def file_sha256(path) -> str | None:
    """SHA-256 hex over a transcript file's RAW bytes (#125), or None when the
    file is unreadable. Binds a checkpoint to its source content, not just the
    filename stem, so a transcript later truncated, rotated, or edited is
    detectable. Hashes bytes, not decoded text — no encoding normalization can
    silently change the digest."""
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def from_file(path) -> list[dict]:
    """Parse a transcript file into OpenAI-format messages.

    `.jsonl` -> agent session transcript (user/assistant turns only).
    Markdown with role markers (**user**: / assistant: / ...) -> one message per turn.
    Plain text with no markers -> a single user message carrying the whole blob.
    """
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(p)
    text = p.read_text(encoding="utf-8")

    return _from_file_text(p, text)


def _from_file_text(p: Path, text: str) -> list[dict]:
    """Parse one already-read file snapshot."""
    return _read_snapshot(p, text)[0]


def _read_snapshot(p: Path, text: str) -> tuple[list[dict], RowAccount]:
    """Parse one already-read file snapshot into messages and the account of
    its non-empty lines (#1292): the one reader every file path goes through,
    so the account and the messages come from the same pass."""

    if p.suffix == ".jsonl":
        return _from_jsonl_accounted(
            text,
            kimi=_is_kimi_wire_path(p),
            antigravity=_is_antigravity_path(p),
        )

    messages: list[dict] = []
    lines: list[tuple[bool, str | None]] = []
    current_role = None
    buf: list[str] = []
    turn_lines = 0

    def flush():
        nonlocal turn_lines
        content = "\n".join(buf).strip()
        if current_role is not None and content:
            messages.append(make_message(
                current_role, content, no_signal_authorship(current_role)))
        lines.extend([(bool(content), current_role)] * turn_lines)
        turn_lines = 0

    for line in text.splitlines():
        m = _ROLE_RE.match(line)
        if m:
            flush()
            current_role = m.group(1).lower()
            buf = [line[m.end():]]
        else:
            buf.append(line)
        if line.strip():
            turn_lines += 1
    flush()

    if not messages:
        blob = text.strip()
        if blob:
            messages.append(make_message("user", blob, UNKNOWN))
    return messages, _text_account(messages, lines)


def _claude_coverage(text: str, messages: list[dict]) -> dict:
    """Return conservative parser metadata for the validated Claude shape."""
    objects = _objects_of(text)
    nonempty_lines = [line for line in text.splitlines() if line.strip()]
    malformed = len(objects) != len(nonempty_lines)
    if not any(obj.get("type") in ("user", "assistant") for obj in objects):
        return {"version": 1, "adapter": "claude-code", "available": False,
                "reason": "unsupported_adapter", "rows": []}
    delim = config.speaker_line_delimiter()
    rows = []
    seen = set()
    for obj in objects:
        if excluded_reason(obj) is not None:
            continue
        role = admitted_role(obj)
        if role is None:
            continue
        raw_uuid = obj.get("uuid")
        message_id = raw_uuid.strip() if isinstance(raw_uuid, str) else ""
        msg = obj.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        if not message_id or message_id in seen or not isinstance(content, (str, list)):
            return {"version": 1, "adapter": "claude-code", "available": False,
                    "reason": "coverage_incomplete", "rows": []}
        if isinstance(msg, dict) and msg.get("role") not in (None, role):
            return {"version": 1, "adapter": "claude-code", "available": False,
                    "reason": "coverage_incomplete", "rows": []}
        seen.add(message_id)
        for part in _claude_messages(obj, role, message_id, set(), delim):
            # Existing coverage records keep the host role on a result row.
            # A call is a tool observation and cannot source an assistant quote.
            rows.append({"id": part["id"], "role": "tool" if part.get("tool_call") else role,
                         "tool_result": bool(part.get("tool_result")),
                         "host_user_input": part["authored_by"] == PERSON})
    ids = [row["id"] for row in rows]
    if (malformed or len(set(ids)) != len(ids)
            or ids != [message.get("id") for message in messages]):
        return {"version": 1, "adapter": "claude-code", "available": False,
                "reason": "coverage_incomplete", "rows": []}
    return {"version": 1, "adapter": "claude-code", "available": True,
            "reason": None, "rows": rows}


def from_file_detailed(path) -> dict:
    """Read messages and same-snapshot coverage metadata for capture."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(p)
    text = p.read_text(encoding="utf-8")
    messages, account = _read_snapshot(p, text)
    notes: list[str] = []
    if p.suffix != ".jsonl":
        coverage = {"version": 1, "adapter": "generic", "available": False,
                    "reason": "unsupported_adapter", "rows": []}
    else:
        objects = _objects_of(text)
        if _is_kimi_wire(objects) or _is_kimi_wire_path(p):
            reason = "source_binding_unavailable"
            coverage = {"version": 1, "adapter": "kimi", "available": False,
                        "reason": reason, "rows": []}
        elif _is_antigravity_transcript(objects) or _is_antigravity_path(p):
            coverage = {"version": 1, "adapter": "antigravity",
                        "available": False,
                        "reason": "source_binding_unavailable", "rows": []}
        elif any(obj.get("type") in ("event_msg", "response_item") for obj in objects):
            coverage = {"version": 1, "adapter": "codex", "available": False,
                        "reason": "unsupported_adapter", "rows": []}
        elif any(obj.get("status") is not None and obj.get("type") in
                 ("user_input", "planner_response", *_WINDSURF_TOOLS) for obj in objects):
            coverage = {"version": 1, "adapter": "windsurf", "available": False,
                        "reason": "unsupported_adapter", "rows": []}
        else:
            coverage = _claude_coverage(text, messages)
            if _summary_opens(objects):
                notes.append(SUMMARY_FIRST_NOTE)
    notes.extend(account.drop_notes())
    return {"messages": messages, "coverage": coverage, "notes": notes,
            "account": account}


class Admitted(NamedTuple):
    """`admitted_messages`' answer: the messages a capture reads, each a
    read-only mapping, and the notes the read carries. A note is a code, or a
    code and its detail after a colon: `transcript-unreadable`,
    `coverage-unavailable: <reason>`, `compact-summary-only-context`. The
    mapping is read-only at the top level; a list or dict value inside a
    message is the loader's own object."""
    messages: tuple
    notes: tuple


def admitted_messages(path) -> Admitted:
    """Exactly the messages a capture reads from the transcript at `path`:
    what `from_file_detailed` returns after every rule in `EXCLUDED_ROWS` has
    dropped its rows. Never raises; a file that cannot be read gives no
    messages and the note `transcript-unreadable`."""
    try:
        detailed = from_file_detailed(path)
    except (OSError, ValueError, TypeError):
        return Admitted((), ("transcript-unreadable",))
    notes = []
    coverage = detailed["coverage"]
    if not coverage["available"]:
        notes.append(f"coverage-unavailable: {coverage['reason']}")
    notes.extend(detailed["notes"])
    return Admitted(tuple(MappingProxyType(dict(m))
                          for m in detailed["messages"]), tuple(notes))
