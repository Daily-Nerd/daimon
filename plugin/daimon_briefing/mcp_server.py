"""#261: opt-in, read-only MCP server over stdio — pure stdlib.

Newline-delimited JSON-RPC 2.0 on stdin/stdout (one message per line, no
embedded newlines); logging goes to stderr via the package logger, never to
stdout — a stray print would corrupt the protocol stream.

Deliberately NOT the official MCP SDK: daimon's zero-runtime-dependency
contract is a product claim, and a tools-only stdio server needs exactly five
methods of the spec. The tool registry (TOOLS/_HANDLERS) is decoupled from the
transport loop so a future migration to the SDK — if daimon ever needs
resources/prompts/HTTP — replaces serve() mechanically.

Every tool is a thin shim over the existing library (#255: one owner per
semantic rule — this module owns serialization to MCP shapes, nothing else).
"""
import json
import logging

from . import config, effects_commit, requests
from .effects import Effects
from .invite import invite

log = logging.getLogger(__name__)

# Newest first. Unknown client versions are answered with our latest: the
# client may then disconnect if it cannot speak it (spec-sanctioned behavior).
SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2024-11-05")

_PARSE_ERROR = -32700
_METHOD_NOT_FOUND = -32601
_INVALID_PARAMS = -32602


def _tool_descriptors():
    """Static tools/list payload. Input schemas are hand-written dicts —
    they describe the shim's arguments, not the library's internals.

    A selector that addresses another bucket (`slug`, `all_projects`, a
    `project` path) is offered only when the host granted cross-project reads
    (`config.model_cross_project`, #1223): a model that is never told it can
    ask does not spend a call on a refusal, and the refusal still stands for a
    model that asks anyway (`view.model_read`)."""
    cross = config.model_cross_project()
    project_path = {"type": "string", "description": "project directory path"}
    recall_props = {
        "query": {"type": "string", "description": "search terms"},
        "limit": {"type": "integer", "default": 20},
        "session": {"type": "string",
                    "description": ("the live session id this pull should be "
                                    "attributed to, if known")},
    }
    brief_props: dict = {}
    if cross:
        recall_props["all_projects"] = {"type": "boolean",
                                        "description": "search every project"}
        recall_props["slug"] = {
            "type": "string",
            "description": "search one other project by slug"}
        brief_props["slug"] = {"type": "string",
                               "description": "read another project by slug"}
        brief_props["project"] = project_path
    return [
        {
            "name": "daimon_recall",
            "description": (
                "Search daimon's cross-session memory. Rows carry provenance: "
                "trust class (verbatim = exact quote, inferred = model "
                "conclusion), author, origin project slug, and a `status` "
                "field in plain words when a row is resolved, superseded or "
                "contradicted (null for a live row). "
                + ("Cross-project search only via all_projects/slug, never "
                   "implicit." if cross else
                   "Searches this project only.")),
            "inputSchema": {
                "type": "object",
                "properties": recall_props,
                "required": ["query"],
            },
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "daimon_brief",
            "description": (
                "The latest briefing for this project: what the last session "
                "was doing, decisions, open loops, trust-tagged. Strictly "
                "project-scoped: no checkpoint here answers 'none', never "
                "another project's content"
                + (" (pass slug to read one explicitly)." if cross else ".")
                + " It records which request cards it delivered."),
            "inputSchema": {"type": "object", "properties": brief_props},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "daimon_projects",
            "description": (
                "Every project daimon has memory for: slug, age, last topic. "
                "Use a slug with daimon_brief/daimon_recall for explicit "
                "cross-project reads." if cross else
                "This project's own entry: slug, age, last topic."),
            "inputSchema": {"type": "object", "properties": {}},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "daimon_status",
            "description": ("Capture health for this project: checkpoint "
                            "freshness, last serialize result, outstanding "
                            "failures, alarms."),
            "inputSchema": {
                "type": "object",
                "properties": {"project": project_path} if cross else {},
            },
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "requests_inbox",
            "description": (
                "Requests other daimon projects have addressed to this one "
                "(the cross-project ask ledger, #694), the full listing. "
                "daimon_brief carries the capped panel of the same "
                "requests; this tool reads all of them, with the severity "
                "filter. When other people's machines sent messages, a note "
                "block carries their counts (never their text). Read-only: "
                "opening, answering, or deciding a request is CLI-only"
                + (invite("daimon request open", " (`daimon request ...`)")
                   or " and not offered here") + "."),
            "inputSchema": {
                "type": "object",
                "properties": {
                    **({"project": project_path} if cross else {}),
                    "min_severity": {
                        "type": "string",
                        "enum": list(requests.SEVERITIES),
                        "description": (
                            "only requests at this severity or a more "
                            "severe one")},
                },
            },
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "daimon_admission_epoch",
            "description": (
                "The admission epoch of peer messages (#1461): the constant "
                "daimon stamps on every admit decision. A transport that "
                "holds messages offers them again when it changes. "
                "Read-only, no arguments."),
            "inputSchema": {"type": "object", "properties": {}},
            "annotations": {"readOnlyHint": True},
        },
    ]


def _response(id_, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": id_}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = result
    return msg


def _handle_initialize(params):
    client_version = str((params or {}).get("protocolVersion") or "")
    version = (client_version if client_version in SUPPORTED_PROTOCOL_VERSIONS
               else SUPPORTED_PROTOCOL_VERSIONS[0])
    from . import __version__
    return {
        "protocolVersion": version,
        "capabilities": {"tools": {}},
        "serverInfo": {"name": "daimon", "version": __version__},
    }


def _handle_tools_call(params):
    """The result of one tool call (`_call_tool` without the delivery
    effects, for a caller that delivers nothing)."""
    return _call_tool(params)[0]


def _call_tool(params):
    """Dispatch one tool call as `(result, delivered)`: the tools/call result
    and the effects that wait for the response to be written (#1402).
    Tool-level failures come back as isError content (the agent can read
    them); only an unknown tool is a protocol error — that's a client bug,
    not a daimon state."""
    from . import mcp_tools
    name = str((params or {}).get("name") or "")
    arguments = (params or {}).get("arguments") or {}
    handler = mcp_tools.HANDLERS.get(name)
    if handler is None:
        raise _UnknownTool(name)
    from . import identity
    try:
        # One operation per call: every resolution it makes shares one scan.
        with identity.operation():
            result = handler(arguments)
    except mcp_tools.ToolError as e:
        return {"content": [{"type": "text", "text": str(e)}],
                "isError": True}, Effects.none()
    # The payload is block 1; each note is a block of its own after it.
    blocks = [{"type": "text", "text": result.text},
              *({"type": "text", "text": note} for note in result.notes)]
    return {"content": blocks, "isError": False}, result.delivered


class _UnknownTool(Exception):
    pass


def serve(in_stream=None, out_stream=None) -> int:
    """Blocking request loop. Returns 0 on clean EOF.

    Rules the loop lives by:
    - never respond to a message without an `id` (notifications);
    - never write anything but protocol JSON to out_stream;
    - one bad line never kills the loop (parse errors get -32700, id null).
    """
    import sys
    in_stream = in_stream if in_stream is not None else sys.stdin
    out_stream = out_stream if out_stream is not None else sys.stdout

    if config.is_disabled():
        # Kill switch: refuse to serve, but exit clean — a disabled daimon
        # must never break a host's MCP startup (printed to stderr via log).
        log.warning("daimon disabled (DAIMON_DISABLE) — mcp serve exiting")
        return 0

    def emit(msg):
        out_stream.write(json.dumps(msg, ensure_ascii=False) + "\n")
        out_stream.flush()

    for line in in_stream:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            emit(_response(None, error={"code": _PARSE_ERROR,
                                        "message": "parse error"}))
            continue
        if not isinstance(req, dict):
            emit(_response(None, error={"code": _PARSE_ERROR,
                                        "message": "parse error"}))
            continue
        method = str(req.get("method") or "")
        has_id = "id" in req
        id_ = req.get("id")
        delivered = Effects.none()
        try:
            if method == "initialize":
                result = _handle_initialize(req.get("params"))
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": _tool_descriptors()}
            elif method == "tools/call":
                result, delivered = _call_tool(req.get("params"))
            else:
                if has_id:
                    emit(_response(id_, error={
                        "code": _METHOD_NOT_FOUND,
                        "message": f"method not found: {method}"}))
                continue  # notifications (known or unknown): silence
        except _UnknownTool as e:
            if has_id:
                emit(_response(id_, error={
                    "code": _INVALID_PARAMS,
                    "message": f"unknown tool: {e}"}))
            continue
        if has_id:
            emit(_response(id_, result=result))
            # #1402: the response is on the wire, so the cards it carried have
            # been delivered: commit their `surfaced` stamps now. A write that
            # raised never reaches here, so a response the host did not get
            # stamps nothing (the card shows again, the safe direction).
            effects_commit.commit(delivered)
    return 0
