"""`daimon handoff` and `daimon log`: the baton and the freeform timeline event (moved out of cli/__init__.py, #1132 PR 5).

Every name is re-exported from `cli`, which stays the seam.
"""

import sys

import daimon_briefing.cli as _cli

from .. import display, handoff, render, store
from ..surfaces import Writer
from . import _observe


# #523: a baton is small on purpose — "do X first, beware Y", not a second
# checkpoint. Over-cap input is REFUSED, never silently truncated: it is an
# authored artifact and the author trims it.
_HANDOFF_MAX_CHARS = handoff.MAX_CHARS


def _cmd_handoff(args) -> int:
    """Leave (or retract) the project's baton (#523). Ref-less by contract —
    scar 0025: an older daimon folds an event kind carrying an item_ref as
    that item's resolution, so a handoff must never name one. The resolutions
    fold ignores ref-less lines and the handoff kind (guarded by
    test_handoff_event_never_resolves_an_item)."""
    _cli._note_usage("handoff")
    project = _cli._resolve_project(args.project)
    # The tier is the observed write path (a terminal is `cli-tty`, none is
    # `agent`); `--by agent` narrows a terminal session to the agent tier.
    source = _observe.event_source(agent=getattr(args, "by", None) == "agent")
    if args.clear:
        if args.text:
            print("error: --clear takes no text", file=sys.stderr)
            return 1
        if not _recorded(store.append_event_outcome(
                "", "cleared", note="", kind="handoff", project_dir=project,
                writer=Writer.HUMAN, source=source)):
            return 1
        render.render_lifecycle_lines(["handoff cleared"])
        return 0
    if not (args.text or "").strip():
        print("error: nothing to hand off — pass the baton text or --clear",
              file=sys.stderr)
        return 1
    try:
        text = handoff.validate(args.text)
    except handoff.HandoffUnprintable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except handoff.HandoffTooLong as exc:
        # #902: a refusal that names no destination sends the trimmed content
        # to whatever store is nearest, which for an agent is the harness's
        # own memory file, where daimon never sees it. Name the daimon-side
        # homes. NOT `daimon log`: nothing reads a ref-less note back, so it
        # would be a void with a command name.
        over = (f"{exc.length} chars" if exc.length > exc.limit
                else f"{exc.size} bytes")
        print(f"error: baton exceeds {_HANDOFF_MAX_CHARS} chars / "
              f"{handoff.MAX_BYTES} bytes ({over}) — a handoff is \"do X "
              "first, beware Y\", not a second "
              "checkpoint; trim it. The trimmed facts belong in a "
              "checkpoint (the /daimon-end skill, `daimon write-checkpoint`), "
              "and a rule that must never decay in "
              "`daimon ruling propose --by agent`", file=sys.stderr)
        return 1
    # #571: latest-wins stays the contract, but replacing a baton no session
    # has consumed yet must not be silent — the superseded text never
    # surfaces again (ref-less events sit outside ranking/recall/carry).
    # active_handoff already encodes "unconsumed" (None after two distinct
    # non-introspection serializes) and is fail-open, so a broken read warns
    # about nothing rather than blocking the write.
    prior = store.active_handoff(project)
    if prior:
        print("warning: superseding an unconsumed baton — its text below "
              "never surfaces again; fold anything still relevant into the "
              f"new baton:\n  {display.printable(prior['note'])}",
              file=sys.stderr)
    if not _recorded(store.append_event_outcome(
            "", "active", note=text, kind="handoff", project_dir=project,
            writer=Writer.HUMAN, source=source)):
        return 1
    render.render_lifecycle_lines(
        ["handoff recorded — will lead the next briefing for this project."])
    return 0


def _recorded(outcome) -> bool:
    """True when the baton landed. A store that cannot be written raises the
    typed error `main` answers once (one `error:` line, its own exit code);
    every other cause is named here."""
    if outcome:
        return True
    if outcome.error is not None:
        raise outcome.error
    print(f"error: handoff not recorded: {outcome.cause}", file=sys.stderr)
    return False


def _cmd_log(args) -> int:
    """Freeform zero-LLM event append (#102): a timeline fact worth keeping
    that is not tied to one item. The fold ignores ref-less lines; readers
    of the raw log get the audit trail."""
    if store.is_tombstone_status(args.status):
        print("a forgotten: status is a tombstone and only `daimon forget` "
              "writes one (it also removes the value) — refused, nothing "
              "written")
        return 1
    project = _cli._resolve_project(args.project)
    outcome = store.append_event_outcome(
        "", args.status, note=args.text, kind=args.kind, project_dir=project,
        writer=Writer.HUMAN, source=_observe.event_source())
    if not outcome:
        if outcome.error is not None:
            raise outcome.error
        print(f"event not written: {outcome.cause}")
        return 1
    render.render_lifecycle_lines([f"logged [{args.kind}] {args.text}"])
    return 0


def register(sub, fmt) -> None:
    """Register this family's parsers on the top-level subparsers."""
    p_handoff = sub.add_parser(
        "handoff",
        help="leave an authored baton for the next session: renders above "
             "everything in its next briefing (#523)",
    )
    p_handoff.add_argument("text", nargs="?", default=None,
                           help="the baton: imperative, small: what to do "
                                "first and what to beware")
    p_handoff.add_argument("--clear", action="store_true",
                           help="retract the active baton")
    p_handoff.add_argument("--by", choices=["agent"], default=None,
                           help="write the baton as agent text even at a "
                                "terminal: it renders as written by an "
                                "agent, unverified")
    p_handoff.add_argument("--project", help="project directory (default: "
                           "DAIMON_PROJECT_DIR, then cwd)")
    p_handoff.set_defaults(func=_cmd_handoff)

    p_log = sub.add_parser(
        "log", help="append a freeform timeline event (zero-LLM) to this project's event log (#102)",
    )
    p_log.add_argument("--text", required=True, help="what happened")
    p_log.add_argument("--kind", default="note", help="event kind (default: note)")
    p_log.add_argument("--status", default="", help="optional free-form status")
    p_log.add_argument("--project", help="project directory (default: DAIMON_PROJECT_DIR, then cwd)")
    p_log.set_defaults(func=_cmd_log)
