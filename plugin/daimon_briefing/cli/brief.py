"""`daimon brief` and `daimon anchor` (moved out of cli/__init__.py, #1132 PR 5).

The briefing renderer (one body for the plain and rich paths and the
worldcheck/receipt probes it triggers) and the anchor
resolver. Names tests patch (`_note_usage`, `_write_worldcheck_ledger`,
`_note_receipt_probe_usage`) are reached as `_cli.<name>` by
`effects_commit`, which writes them after the output. Every name is
re-exported from `cli`.
"""

import argparse
import json
import sys
import time

import daimon_briefing.cli as _cli

from . import _observe

from .. import (
    anchor,
    briefing,
    config,
    display,
    effects_commit,
    recall,
    render,
    store,
    view,
)
from ..effects import Effects
from ..ledger import _format_age


@_cli.guarded(writes=True)
def _cmd_anchor(args) -> int:
    project = _cli._resolve_project(args.project)
    a = anchor.resolve(project, args.file, args.symbol)
    if a is None:
        print(f"error: could not resolve {args.file}::{args.symbol} under {project}",
              file=sys.stderr)
        return 1
    if not args.attach:
        print(json.dumps(a, indent=2))
        return 0
    # --attach (#102): patch the anchor into the latest checkpoint's single
    # matching cognitive item and re-write through the NORMAL store path, so
    # rotation + stamping apply — the attached state becomes latest, the
    # pre-attach state is retained as prev-1.
    # #789: this caller PERSISTS what it reads, so it takes Route.OWN, the
    # route named for exactly that class (#94). With the global
    # fallback left on, a project with no bucket of its own re-wrote ANOTHER
    # project's checkpoint into its bucket under that project's session_id, and
    # the project that owns the item never received the anchor while the command
    # reported success. Refusing is the correct outcome: there is nothing here to
    # attach to, and the message below already says so.
    # The match is `view.match(how="substring")`: visible items only, so a
    # withheld item is neither named nor counted here (a substring plus a count
    # would be a character oracle). The write is `store.attach_anchor`, which
    # patches the raw body by position and keeps every withheld byte in place.
    found = view.match(project, args.attach, how="substring")
    if not found.hits:
        if found.closed:
            print("error: items are withheld (trust ledger unreadable); "
                  "daimon trust repair", file=sys.stderr)
            return 2
        if view.open(project, live=False).checkpoint is None:
            print(f"error: no checkpoint found for {project}; nothing to "
                  "attach to", file=sys.stderr)
            return 1
        print(f"error: no cognitive item text contains {args.attach!r} "
              "in the latest checkpoint", file=sys.stderr)
        return 1
    if len(found.hits) > 1:
        print(f"error: {len(found.hits)} items match {args.attach!r}; "
              "narrow the match:", file=sys.stderr)
        for hit in found.hits:
            print(f"  - {display.one_line(hit.item.get('text'))}",
                  file=sys.stderr)
        return 1
    hit = found.hits[0]
    try:
        written = store.attach_anchor(project, hit.at, a,
                                      text=str(hit.item.get("text", "")))
    except LookupError:
        print("error: the checkpoint changed while matching; run it again",
              file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if written is None:
        # #421: write boundary refused (kill switch) — nothing was attached
        print("error: daimon disabled (DAIMON_DISABLE) — checkpoint not written",
              file=sys.stderr)
        return 1
    render.render_anchor_attach(
        [f"attached {a['qualified_name']} to: "
         f"{display.one_line(hit.item.get('text'))}"])
    recall.warm()  # #246: the re-write staled the index; freshen off the read path
    return 0


def _render_briefing_body(annotated, route, fx, *,
                          worldcheck_project=None,
                          loops_pointer=True, lead=()) -> int:
    """Shared tail of `brief` and `brief --slug`: render, footnotes,
    and the effects (worldcheck bookkeeping, surfaced stamps) recorded into
    `fx` once the output is written; `effects_commit` writes them after it
    flushes stdout. `annotated` is `briefing.prepare`'s result (the
    checkpoint is already through the view and stamped). `route` is whatever
    the events ledger should be keyed by — a project dir on the normal path, a
    bare slug on the --slug path (the store's slug munging is idempotent, so a
    slug rides through project_dir-shaped APIs unchanged; guarded by
    test_project_slug_is_idempotent_on_slugs).
    Anchor drift is `annotated.drift`, read once by `briefing.prepare` for
    the caller's own checked-out project (a slug, a foreign path and a
    fallback body get none: anchor paths are relative to the origin
    project's root).
    `worldcheck_project=None` skips the #365 external-state spot-check for the
    same reason drift skips: --slug and global-fallback briefs render ANOTHER
    project's checkpoint, and `gh` probes resolve against THIS cwd's repo —
    the wrong repo context for those claims.
    `lead` is the lines this verb prints above the briefing (label, warnings).
    They ride into `render_brief` so they count against the one byte budget:
    everything a host hook captures is stdout, not just the body."""
    checkpoint = annotated.checkpoint if annotated else None

    # #523: the baton leads the briefing. `briefing.prepare` read it (fail-open);
    # this host only renders it.
    trailer = briefing.withheld_trailer(annotated)
    # One cap over every note this brief carries: the #1236 import note of
    # the body rendered here, the snapshot's and the request joins' (merged in
    # `briefing.prepare`).
    #
    # #1128: the notes ride INTO render_brief so they are charged to the same
    # byte budget as the body and HANDOFF. `printed` is what the
    # budgeted brief actually showed of each panel.
    printed = render.render_brief(annotated, trailer=trailer,
                                  loops_pointer=loops_pointer, lead=lead)

    # #1128: worldcheck (#365/#397/#439) ran inside briefing.prepare. Every
    # briefing path opts in explicitly (#1279: this CLI, the MCP tool, the
    # host API and the Hermes hook; a named slug never does). It is opt-in,
    # budget-bounded and read-only; it only RETURNED its counters and ledger
    # rows. They are
    # recorded here, where the project route is resolved and the output is
    # already written, and committed after the flush (`worldcheck_effects`).
    if checkpoint and annotated.worldcheck is not None:
        fx.add(effects_commit.worldcheck_effects(
            worldcheck_project, route, annotated.worldcheck,
            annotated.ledger_rows, annotated.worldcheck_skips,
            annotated.worldcheck_probe))
    # #694 PR 2 (D1): the surfaced stamps, AFTER the render+print pipeline
    # above completes — the card has already reached the terminal, so a
    # crash before the commit just re-renders it next brief (the safe
    # direction) rather than a false "surfaced". `printed` is the manifest of
    # cards `render_brief` printed in full, taken from the one read that
    # built the panels: a row the budget cut (its panel collapsed to a count
    # line) never reached the reader, so it is not stamped, and no manifest
    # means nothing is known to have been shown. The gate is the furniture's
    # own (`printed.project`, #1402): a slug prints no panel and so has no
    # card. The stamps go through `requests.stamp_surfaced` /
    # `stamp_verdict_surfaced`, the `_stamp` chokepoint (#961 slice 3: the
    # request cards are the panel's own, `decision_renderable`, which
    # excludes `kind == "info"`).
    fx.add(effects_commit.surfaced_effects(printed))
    # #1128: the standing ">N days unverified" footer is gone. The stale
    # items carry [? unverified] marks in the body, and a section that hid
    # stale carried items says so in its own note, so the footer repeated
    # (and sometimes contradicted) what the sections already state.
    return 0


def _prepared(project, route, worldcheck_project=None, read=None):
    """`briefing.prepare` for a CLI verb, or None after printing the one error
    line (rc 2): when the view cannot be built no briefing renders at all,
    never an unfiltered one."""
    try:
        return briefing.prepare(project, time.time(), route=route,
                                worldcheck_project=worldcheck_project,
                                read=read)
    except Exception as exc:  # noqa: BLE001 — reported, never rendered around
        print("error: the briefing could not be prepared "
              f"({type(exc).__name__}); nothing was rendered", file=sys.stderr)
        return None


def _checkpoint_label(checkpoint: dict, fallback_used: bool) -> str:
    """The one line a host hook puts above the briefing (`brief --label`): the
    session and age of the checkpoint THIS read rendered, and whether it came
    off the global pointer. The hook prints it as given; it has no second
    opinion on which checkpoint that was (#1223)."""
    sid = checkpoint.get("session_id") or "?"
    epoch = store._created_epoch(checkpoint.get("created"))
    written = ""
    if epoch is not None:
        secs = max(0.0, time.time() - epoch)
        if secs < 3600:
            age = f"{int(secs // 60)}m"
        elif secs < 86400:
            age = f"{secs / 3600:.1f}h"
        else:
            age = f"{secs / 86400:.1f}d"
        written = f", written {age} ago"
    suffix = (" (global fallback - checkpoint may be from another project)"
              if fallback_used else "")
    return f"DAIMON BRIEFING (checkpoint: {sid}{written}){suffix}"


@effects_commit.committing
def _cmd_brief(args, fx) -> int:
    # Every attempt counts, a refused one included: the usage line is
    # committed when the verb returns, whatever the exit code.
    fx.add(Effects(usage=(
        "brief:auto" if getattr(args, "auto", False) else "brief",)))
    slug = getattr(args, "slug", None)
    if _cli._refuses_caller_scope(
            slug, global_fallback=bool(getattr(args, "global_fallback", False))):
        return 2
    if slug:
        # Deliberate cross-project read (#243). Explicit-never-automatic is
        # the #94/#95 lesson, so: no global-pointer fallback (the target was
        # named — somebody else's checkpoint is never an answer), and a provenance header so this can never
        # masquerade as the current project's briefing.
        if args.project:
            print("error: --slug and --project are two answers to \"which "
                  "bucket\" — pass one", file=sys.stderr)
            return 2
        # `slug` is a bare slug string, not a path — this survives because
        # project_slug is idempotent on slugs (pinned by its own test).
        annotated = _prepared(slug, store.Route.OWN)
        if annotated is None:
            return 2
        if not isinstance(annotated.checkpoint, dict):
            render.render_brief_line([
                f"no checkpoint bucket for slug {slug} — "
                "`daimon projects` lists what exists"])
            return 1
        # A named bucket is somebody else's listing: no `daimon loops` pointer.
        return _render_briefing_body(
            annotated, slug, fx,
            loops_pointer=False,
            lead=render.brief_note_lines(
                [f"cross-project briefing — project: {slug}"]))
    # Route like status/serialize: --project, else DAIMON_PROJECT_DIR, else cwd.
    # read_latest still falls back to the global pointer if the project has none.
    project = _cli._resolve_project(args.project, refusal_ok=True)
    # #787/#795: whether the fallback fired is what the read DID, not what the
    # filesystem shows — the route fact is READ off the result (`fell_back`,
    # scar 0058's class), never reconstructed from a second look. Under
    # Admit.ANY nothing is ever refused, so fell_back=True implies a
    # checkpoint exists; and brief cannot be identity-less, because
    # _resolve_project returns str(Path(...).resolve()) — never empty — and
    # resolve_project_root ends `return top or raw`.
    # #365: worldcheck never probes a fallback body (the global pointer may
    # belong to ANOTHER project and `gh` resolves against THIS cwd's repo);
    # `prepare` enforces that from `fell_back`.
    # #1402: the panels are the caller's OWN project's. `view.cli_read` is
    # the one decision of whether this read stays inside the own bucket (a
    # `--project` naming another one does not): a foreign path shows no panel
    # and stamps nothing, as on the MCP surface.
    annotated = _prepared(project, store.Route.OWN_ELSE_GLOBAL,
                          worldcheck_project=project,
                          read=view.cli_read(project=args.project,
                                             attended=_observe.attended()))
    if annotated is None:
        return 2
    checkpoint = annotated.checkpoint
    fallback_used = annotated.fell_back
    if fallback_used and not (getattr(args, "global_fallback", False)
                              or config.brief_global_fallback()):
        # Header-only fallback (#96): the foreign body is suppressed — one
        # warning line above a hundred foreign lines does not read as a
        # warning. Orient (where the activity actually is) and exit clean;
        # `daimon status` still shows the full pointer table.
        # `checkpoint` is a dict here: see the Admit.ANY reasoning above.
        slug = str(checkpoint.get("project_slug") or "").strip() or "another project"  # type: ignore[union-attr]
        epoch = store._created_epoch(checkpoint.get("created"))  # type: ignore[union-attr]
        age = f"{_format_age(time.time() - epoch)} ago" if epoch else "age unknown"
        # #740: a baton left for a checkpoint-less project is the only
        # orientation it has — status says "waiting baton"; brief must not
        # swallow it on the header-only path. Read-only: consumption stays
        # serialize-count-based in store.active_handoff.
        render.render_handoff(annotated.handoff)
        render.render_brief_note(list(annotated.notes))
        # #1402: the panels read this project's own ledgers, whichever body
        # the read fell back to, so a request addressed to a project with no
        # checkpoint of its own is still shown, and stamped as shown.
        fx.add(effects_commit.surfaced_effects(
            render.render_furniture(annotated.furniture)))
        render.render_brief_line([
            "No briefing for this project yet — the first serialized session "
            "will create one.",
            f"(Most recent activity elsewhere: {slug}, {age}.)",
            "Use --global-fallback or DAIMON_BRIEF_GLOBAL_FALLBACK=full to "
            "view that checkpoint here.",
        ])
        return 0
    # The lines above the briefing are collected, not printed: `render_brief`
    # charges them to the byte budget the host's output limit is measured on.
    lead: list[str] = []
    if getattr(args, "label", False) and isinstance(checkpoint, dict):
        lead.append(_checkpoint_label(checkpoint, fallback_used))
    # Label the global-pointer fallback (#29): status calls the same situation
    # "global checkpoint (fallback)"; brief must not present another project's
    # state as this project's without saying so.
    if fallback_used:
        lead += render.brief_note_lines(
            ["no checkpoint for this project — showing the global "
             "checkpoint (fallback), possibly another project's."])
    # #534, #1328: a live serialize of this project says so through the
    # notes `briefing.prepare` returns, on every route and every host.
    return _render_briefing_body(annotated, project, fx,
                                 worldcheck_project=None if fallback_used
                                 else project,
                                 loops_pointer=(not fallback_used
                                                and _cli.loops_lists_project(project)),
                                 lead=lead)


def register(sub, fmt) -> None:
    """Register this family's parsers on the top-level subparsers."""
    p_brief = sub.add_parser(
        "brief", help="render the briefing from the latest checkpoint",
        epilog="Examples:\n  daimon brief\n  daimon brief --project .\n  DAIMON_PLAIN=1 daimon brief\n",
    )
    p_brief.add_argument(
        "--project",
        help="project directory to brief (default: DAIMON_PROJECT_DIR, then cwd)",
    )
    # Accepted and ignored: host rule files installed before team memory was
    # removed still tell the agent to run `daimon brief --team`.
    p_brief.add_argument(
        "--team", action="store_true", help=argparse.SUPPRESS,
    )
    p_brief.add_argument(
        "--slug", metavar="SLUG",
        help="brief another project's bucket by its slug (see `daimon "
             "projects`): deliberate cross-project read, provenance-labeled, "
             "no fallback (#243)",
    )
    p_brief.add_argument(
        "--global-fallback", action="store_true",
        help="when this project has no checkpoint, render the full global "
             "checkpoint (possibly another project's) instead of the "
             "header-only note (#96)",
    )
    p_brief.add_argument(
        "--auto", action="store_true",
        help="mark this render as hook-driven (SessionStart) so `daimon stats` "
             "can separate automatic briefings from deliberate re-reads (#54)",
    )
    p_brief.add_argument(
        "--label", action="store_true",
        help="print one `DAIMON BRIEFING (checkpoint: ...)` line above the "
             "briefing, naming the checkpoint this read rendered and whether "
             "it came off the global pointer; host hooks print it as given "
             "(#1223)",
    )
    p_brief.set_defaults(func=_cmd_brief)

    p_anchor = sub.add_parser(
        "anchor", help="resolve a code symbol to an anchor block for a cognitive item",
        epilog="Examples:\n  daimon anchor daimon_briefing/cli.py _cmd_brief\n"
               "  daimon anchor pkg/mod.py MyClass.method --project .\n"
               "  daimon anchor pkg/mod.py fn --attach 'auth decision'\n",
    )
    p_anchor.add_argument("file", help="repo-relative path to the source file")
    p_anchor.add_argument("symbol", help="symbol name or Class.method")
    p_anchor.add_argument(
        "--project", help="project root the file is relative to (default: cwd)"
    )
    p_anchor.add_argument(
        "--attach", metavar="TEXT-MATCH",
        help="attach the anchor to the one checkpoint item whose text contains "
             "TEXT-MATCH (case-insensitive), re-writing the latest checkpoint",
    )
    p_anchor.set_defaults(func=_cmd_anchor)
