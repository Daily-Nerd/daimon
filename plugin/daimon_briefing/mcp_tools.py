"""#261: MCP tool handlers — thin shims over the existing library.

Each handler takes the tools/call `arguments` dict and returns the payload
TEXT for content[0]. Tool-level failures raise ToolError (rendered as
isError content, never a protocol error). Handlers own nothing semantic:
recall/brief/status/projects logic lives where it always lived (#255) —
this module owns argument validation and JSON/text serialization only.

Usage counters: every call notes `mcp:<tool>` through the same local ledger
as the CLI (#54) — the #257 demand counters must see MCP reads
distinguishably or the gate they measure goes blind. The line is an effect,
committed by `effects_commit` once the response is built, also when the
handler raises a ToolError (every attempt counts); a handler's own effects
(the recall telemetry row) commit the same way.

Delivery effects (#1402) are the other kind: a `surfaced` stamp says a card
reached an agent, so it is not committed when the response is built but
returned on `ToolResult.delivered` for `mcp_server.serve` to commit once the
response has been written. A handler called directly (a test) delivered
nothing and so stamps nothing.
"""
import dataclasses
import functools
import json
import time
from dataclasses import dataclass

from . import (briefing, config, display, effects_commit, loops_read,
               peer_messages, peer_reports, recall, recall_telemetry,
               requests, view)
from .effects import Effects, Telemetry
from .terms import salient_terms


class ToolError(Exception):
    """A tool-level failure the calling agent should read, not a crash."""


@dataclass(frozen=True)
class ToolResult:
    """What every handler returns: `text` is the payload (a recall's JSON, a
    briefing, a status object) and `notes` are advisory lines that ride after
    it as blocks of their own, so the payload stays exactly what its format
    says it is. Only recall's degraded notes use `notes`; the briefing format
    keeps its warnings inline because daimon owns it and hosts parse it."""

    text: str
    notes: tuple[str, ...] = ()
    delivered: Effects = Effects.none()


def _tool(name: str):
    """A handler `fn(arguments, fx)` as `fn(arguments)`: `mcp:<name>` usage is
    recorded up front and committed after the payload is built or the
    handler raised; whatever the handler adds to `fx` commits with it."""
    def deco(fn):
        @functools.wraps(fn)
        def run(arguments: dict) -> ToolResult:
            fx = effects_commit.Pending(f"mcp:{name}")
            try:
                # One scope per tool call, like `cli.main` per verb: a tool
                # that reports a refusal in band flips it through `_read`.
                with config.refusal_scope():
                    got = fn(arguments, fx)
                got = got if isinstance(got, ToolResult) else ToolResult(got)
                return dataclasses.replace(got, delivered=fx.delivery)
            finally:
                effects_commit.commit(fx.effects)
        return run
    return deco


def _read(arguments: dict, *, refusal_ok: bool = False) -> view.ModelRead:
    """The ONE place a handler turns its selector arguments into a read scope:
    `view.model_read` decides, and a refusal is a tool error the model reads.
    No handler tests a selector itself (#1223). A project whose checkout
    hostgit refused is a tool error naming the code, never an empty answer;
    the tools that report it in band (the briefing, the status) pass
    `refusal_ok`."""
    if refusal_ok:
        config.report_refusal()
    try:
        return view.model_read(
            slug=arguments.get("slug") or None,
            all_projects=bool(arguments.get("all_projects")),
            project=arguments.get("project") or None,
            refusal_ok=refusal_ok)
    except view.ScopeRefused as refused:
        raise ToolError(str(refused)) from None
    except config.ProjectRefused as refused:
        raise ToolError(f"project refused ({refused.code})") from None


@_tool("recall")
def _recall(arguments: dict, fx) -> ToolResult:
    query = str(arguments.get("query") or "").strip()
    if not query:
        raise ToolError("query is required")
    slug = arguments.get("slug") or None
    all_projects = bool(arguments.get("all_projects"))
    if slug and all_projects:
        # Same guard as the CLI: slug scopes to ONE project.
        raise ToolError("slug scopes to one project; drop it or drop "
                        "all_projects")
    # #899, #1223: a scope the host did not grant is refused out loud, never
    # narrowed in silence.
    read = _read({"slug": slug, "all_projects": all_projects})
    limit = arguments.get("limit")
    limit = 20 if not isinstance(limit, int) or limit < 1 else limit
    # #1053: the live session this pull should be attributed to, if the
    # caller (agent) names one — paired against recall-inject's own
    # `injected_into` so tool-form follow-through becomes measurable.
    # `clean_session` is the SAME validator the recall hint's session
    # clause goes through (cli._suggest_line): whatever the hint offers,
    # this accepts back.
    session = recall_telemetry.clean_session(arguments.get("session"))
    try:
        recalled = recall.query(query, project_dir=read.project,
                                slug=read.slug,
                                all_projects=read.all_projects, limit=limit)
    except recall.RecallError as e:
        raise ToolError(str(e))
    except Exception as e:  # noqa: BLE001 - a failed judge shows nothing
        raise ToolError("recall could not be read "
                        f"({type(e).__name__})") from e
    rows = recalled.rows
    # Best-effort (#1053): the row is committed after the payload is built,
    # and a telemetry failure must never take the tool call down with it —
    # the agent still gets its rows back. The rows are copied now, before
    # `status` is added below, so the recall-delivery ledger's row shape is
    # untouched.
    try:
        fx.add(Effects(telemetry=(Telemetry([dict(r) for r in rows], {
            "query_terms": salient_terms(query),
            "surface": "recall-search", "via": "mcp",
            "injected_into": session}),)))
    except Exception:  # noqa: BLE001 — see comment above
        pass
    # #1079: `status` in the SAME words `daimon recall` (text mode) prints
    # inside its `[...]` markers — None for a live row. A display field for
    # the agent reading this result, not a measurement.
    for row in rows:
        row["status"] = recall.describe_status(row)
    out = json.dumps(rows, ensure_ascii=False, indent=2)
    # A degraded read says so in a block of its own after the rows, so the
    # JSON above stays pure JSON.
    note = display.recall_note(recalled.notes)
    return ToolResult(out, (note,) if note else ())


@_tool("brief")
def _brief(arguments: dict, fx) -> str:
    slug = arguments.get("slug") or None
    project_arg = arguments.get("project") or None
    if slug and project_arg:
        raise ToolError('slug and project are two answers to "which bucket" '
                        "— pass one")
    read = _read({"slug": slug, "project": project_arg}, refusal_ok=True)
    from . import cli
    # Strictly scoped read (#94): never the global pointer. A named slug is
    # passed straight through; otherwise the resolved project's own bucket.
    target = read.slug or read.project
    # The body (Route.OWN, the same preparation the CLI and Hermes run, the
    # deterministic render) is `briefing.machine_brief`, shared with
    # `api.render_briefing`. A view that cannot be built is a tool error.
    # The `daimon loops` pointer only when that command would list this same
    # project: never for a named slug or a foreign --project.
    # #1279: world evidence (opt in with DAIMON_WORLDCHECK) only for a project
    # PATH. A slug names a bucket, and `gh` would answer for the server's
    # working directory repo, so a slug read never probes.
    #
    # #1402: the briefing carries the request panels of the caller's OWN
    # project. A read that leaves it (a slug, or a foreign `project` the host
    # granted) shows and stamps none: `read.own` is `view.model_read`'s own
    # answer. The stamps ride as delivery effects, committed once the response
    # is written.
    got = briefing.machine_brief(
        target, time.time(),
        loops_pointer=not read.slug and cli.loops_lists_project(target),
        worldcheck_project=None if read.slug else read.project,
        read=read)
    if got.state == "unavailable":
        raise ToolError(got.notes[0])
    fx.add(effects_commit.rendered_worldcheck_effects(read.project, got))
    fx.on_delivery(effects_commit.surfaced_effects(got.printed))
    return got.text


@_tool("projects")
def _projects(arguments: dict, fx) -> ToolResult:
    from . import cli

    # No selector to decide: the listing names and teases other buckets, so
    # without the host's grant it is the model's own bucket only (#1223).
    try:
        rows, notes = cli.projects_listing(
            None, own_only=not config.model_cross_project())
    except Exception as exc:
        raise ToolError("the projects could not be listed "
                        f"({type(exc).__name__})") from exc
    # The array stays the payload; the listing's notes ride as blocks.
    return ToolResult(json.dumps(rows, ensure_ascii=False, indent=2), notes)


@_tool("status")
def _status(arguments: dict, fx) -> str:
    from . import cli
    payload, _rc = cli.status_payload(_read(arguments, refusal_ok=True).project_arg)
    return json.dumps(payload, ensure_ascii=False, indent=2)


@_tool("requests_inbox")
def _requests_inbox(arguments: dict, fx) -> ToolResult:
    """Read-only pull (#694 PR 2): requests other projects have addressed to
    this one, the full listing. `daimon_brief` carries the capped panel of the
    same requests (#1402); this tool is how a client reads all of them, with
    the severity filter. Every write verb (open/revise/withdraw/accept/reject/needs-info/suppress/
    reply/done) stays CLI-only — no tool here mutates the ledger."""
    project = _read(arguments).project
    # #1348: the filter is the requests function's own keyword, the one the
    # CLI and the host API pass too; a level outside its table is refused
    # there, and the model reads the refusal.
    try:
        got = requests.inbox(
            project, min_severity=arguments.get("min_severity") or None)
    except requests.RequestError as refused:
        raise ToolError(str(refused)) from None
    # Every prose column is judged over the bucket's light snapshot (and the
    # snapshot of each bucket a row names) before it leaves this tool; the
    # fold stays raw. There is no id parameter here, by design.
    rows = view.masked(project, "requests.jsonl",
                       loops_read.with_blockers(got.rows, project))
    # A sender left out of the join is said in a block of its own, so the
    # payload stays exactly the JSON array it says it is. What other people's
    # machines sent rides the same way: its counts and ledger note, never a
    # word a sender wrote (D1, R7).
    return ToolResult(json.dumps(rows, ensure_ascii=False, indent=2),
                      (*got.notes, *peer_reports.brief_lines()))


@_tool("admission_epoch")
def _admission_epoch(arguments: dict, fx) -> str:
    """Read-only (#1461): the epoch peer admission stamps on its decisions,
    the one a transport that holds messages compares to offer them again."""
    return json.dumps({"admission_epoch": peer_messages.admission_epoch()})


HANDLERS = {
    "daimon_recall": _recall,
    "daimon_brief": _brief,
    "daimon_projects": _projects,
    "daimon_status": _status,
    "requests_inbox": _requests_inbox,
    "daimon_admission_epoch": _admission_epoch,
}
