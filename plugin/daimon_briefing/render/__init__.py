"""Presentation layer for human-facing CLI output.

Single capability gate (`supports_rich`) decides plain vs rich. `rich` is an
OPTIONAL dependency (`daimon[pretty]`) imported lazily inside the rich branch,
so this module is import-safe with rich absent and the hook/serialize path —
which is non-TTY — always renders plain.
"""

import os
import re
import sys
from contextlib import contextmanager

from .. import (briefing, config, display, marks)
from ..serialize import llm
from . import stats as _stats_impl
from . import status as _status_impl
from .verbs import (
    render_history_lines as render_history_lines,
    render_hooks_install as render_hooks_install,
    render_hooks_list as render_hooks_list,
    render_hooks_status as render_hooks_status,
    render_install_summary as render_install_summary,
    render_privacy_audit as render_privacy_audit,
    render_projects as render_projects,
    render_recall_lines as render_recall_lines,
    render_relation as render_relation,
    render_relations_list as render_relations_list,
    render_skill_lines as render_skill_lines,
    render_skill_list as render_skill_list,
    render_skill_status as render_skill_status,
)
from ..amendments import found_label as _amend_found_label

_TRUTHY = ("1", "true", "yes", "on")


def _isatty() -> bool:
    # Seam: tests monkeypatch this rather than the captured stdout object.
    return sys.stdout.isatty()


def supports_rich() -> bool:
    """True iff we should render with rich: it is installed, stdout is a real
    terminal, and the user has not opted out via NO_COLOR / DAIMON_PLAIN."""
    if os.environ.get("DAIMON_PLAIN", "").strip().lower() in _TRUTHY:
        return False
    if os.environ.get("NO_COLOR") is not None:
        return False
    if not _isatty():
        return False
    try:
        import rich  # noqa: F401
    except ImportError:
        return False
    return True


_TRUST_STYLE = {"verbatim": "bold green", "inferred": "yellow", "untagged": "dim"}


@contextmanager
def working(message: str):
    """Live 'this is running' indicator around a slow call (#182).

    Rich + TTY: an animated status spinner for the duration of the body —
    the first thing a new user runs (`configure --test`) is a ~15s silent
    LLM roundtrip, and dead terminal at that moment reads as hung. Plain
    path prints the message once and returns (hook/log-safe, exact-format
    testable). Body exceptions propagate untouched either way.

    #219: `daimon heal`'s re-serialize is the second call site, and unlike
    `configure --test` its body (`_run_serialize`) prints its own result line
    from inside the `with`, not after. That's safe here — rich's Status is a
    Live display with stdout redirection enabled, so a plain `print()` during
    the spinner is captured and rendered cleanly above the live line rather
    than garbling it (verified with a manual check: `Console(force_terminal=
    True).status(...)` wrapping a body that calls `print()` mid-spin)."""
    if not supports_rich():
        print(f"{message}...", flush=True)
        yield
        return
    from rich.console import Console
    with Console().status(f"{message}..."):
        yield


def _trust_key(item) -> str:
    """Three-way trust class for styling (#30): missing/empty trust is
    "untagged", never presented as a confident "inferred"."""
    trust = item.get("trust")
    if trust == "verbatim":
        return "verbatim"
    return "inferred" if trust else "untagged"

# Titles and colours only: the ORDER lives in briefing.SECTION_ORDER (#1128),
# shared with the plain render.
_SECTIONS = [
    ("decisions", "Decisions made", "green"),
    ("external", f"{marks.WARNING_MARK} {marks.VERIFY_PHRASE}", "red"),
    ("open_loops", "Open loops", "cyan"),
    ("beliefs", "Beliefs held", "blue"),
    ("uncertainties", "Was uncertain about", "magenta"),
    ("contradictions", "Contradictions flagged", "yellow"),
]


def _handoff_title(handoff) -> str:
    """The baton's header, shared by both render paths and the machine brief
    (`marks.handoff_title`): a human-tier row keeps the original wording,
    anything else reads as agent text, named and unverified."""
    return briefing.handoff_lines(handoff)[0]


def _format_handoff(handoff) -> str:
    """Plain-path text for the baton block (#523, #1044), the one
    `briefing.handoff_block` writes for every host, so `render_brief`'s
    byte-ceiling accounting can measure it before the body renders. ""
    when there is no handoff (nothing to reserve or print)."""
    return briefing.handoff_block(handoff)


def _print_handoff(handoff) -> None:
    """The baton block (#523): authored, imperative, rendered ABOVE every
    briefing section on both render paths — it must never lose position to
    ambient sections. Multi-line batons keep one arrow per line.

    #566: on the rich path the baton gets a bordered panel like every ambient
    section below it — bare stdout above the panels inverted the visual
    hierarchy for the one block a person may have written deliberately (the
    title says who wrote it: `_handoff_title`). Magenta border:
    distinct from red (drift/external warnings) so "read this first" never
    reads as "something is wrong". The plain path stays byte-identical — it is
    a compatibility surface for non-TTY hosts and hook briefings."""
    if not handoff:
        return
    if supports_rich():
        lines = briefing.handoff_lines(handoff)[1]
        from rich.console import Console
        from rich.panel import Panel
        from rich.text import Text

        body = Text("\n".join(f"→ {ln}" for ln in lines), style="bold")
        Console().print(Panel(
            body,
            title=_handoff_title(handoff),
            border_style="magenta", title_align="left",
        ))
        return
    print(_format_handoff(handoff), end="")


def render_handoff(handoff) -> None:
    """Public seam for the baton block alone (#740): the no-checkpoint brief
    path never reaches render_brief, but a baton left for a fresh project is
    the only orientation that project has and must still lead the output."""
    _print_handoff(handoff)


# The orientation line of a briefing with no body, as the CLI words it: point
# at the real flow (#29), checkpoints come from the hooks and bare `serialize`
# dead-ends (it needs a transcript path).
CLI_ORIENTATION = briefing.Orientation(
    no_checkpoint=("No checkpoint yet — nothing to brief. Checkpoints are "
                   "written automatically at session end; to backfill one "
                   "manually, run `daimon serialize <transcript>`."),
    empty=("No checkpoint yet — nothing to brief. Checkpoints are written "
           "automatically at session end; to backfill one manually, run "
           "`daimon serialize <transcript>`."))


def render_brief(annotated, trailer=None, loops_pointer: bool = True,
                 lead=()) -> briefing.Printed:
    """Print `annotated` (`briefing.prepare`'s result: the checkpoint after
    the view and the stamps, and the furniture every host shares) and return
    the `Printed` manifest of the cards it showed in full. The caller stamps
    `surfaced` from it at its delivery boundary, never by searching the
    printed text or reading the ledger again: every card on the rich and
    no-body paths (panels print whole there), the LLM narrative's panels
    (prepended whole), and only the uncollapsed ones on the budgeted path.
    A gate that is off (`furniture.project` None: a slug) prints no panel and
    returns no card.

    #1044: the non-rich branch is the one every SessionStart-shaped host
    reaches, through `daimon brief`'s subprocess capture. Claude Code,
    Codex, Gemini, and Kimi all shell out to that CLI and capture its whole
    stdout. That stdout has to fit under `config.brief_max_bytes()`, not just
    the body, so it is ONE composition, `briefing.compose` (#1128, #1402): the
    lead, baton, version note, drift block (`annotated.drift`) and `trailer` (advisory lines
    printed last, e.g. the withheld count) are fixed and counted first, and
    the body gets what is left. The rich branch is
    TTY-interactive, never captured or spilled by a host, so the byte ceiling
    does not apply to it.

    `lead` is the lines the CLI puts above everything else (the `--label`
    line, the fallback and serialize-in-flight warnings, the cross-project
    mark). They are stdout too, so they are fixed text charged to the same
    budget as the trailer and are printed here, in front of the baton, rather
    than by the caller before this call.

    `loops_pointer=False` drops the "See: daimon loops" pointer from the
    section notes: the caller sets it on a route where that command would list
    a different project than the one briefed (global fallback, --slug)."""
    if not supports_rich():
        composed = briefing.compose(
            annotated, orientation=CLI_ORIENTATION,
            lead="".join(f"{ln}\n" for ln in lead),
            trailer=trailer or (), loops_pointer=loops_pointer,
            llm=config.llm_briefing())
        print(composed.text, end="")
        return composed.printed
    checkpoint = annotated.checkpoint
    furniture = annotated.furniture
    notes = display.merge_notes(annotated.body_notes, ())
    if lead:
        _render_lines(list(lead))
    _print_handoff(annotated.handoff)
    b = briefing.build(checkpoint) if checkpoint is not None else None
    if b is None:
        blocks = briefing.skeleton_blocks(annotated.snapshot, notes, furniture)
        snap = annotated.snapshot
        if snap is not None and snap.closed:
            pointer = briefing.CLOSED_LINE
        else:
            pointer = CLI_ORIENTATION.no_checkpoint
        if blocks:
            # #693/#694: standing rulings, addressed requests, and
            # decided verdicts exist before the first checkpoint does —
            # a day-one ratification, or the first ask/verdict this
            # project ever sees, must not wait for a session to end.
            print("\n\n".join("\n".join(blk) for blk in blocks))
            print("")
        print(pointer)
        _print_trailer(trailer)
        return furniture.printed()
    if annotated.version_note:
        print(annotated.version_note)
    # Honor the opt-in LLM briefing (DAIMON_LLM_BRIEFING) — same source
    # of truth as the hermes hook. Free-form LLM text can't be sectioned
    # into rich panels, so when it is active we print its narrative
    # regardless of TTY.
    if config.llm_briefing():
        body = briefing.render_body(
            b, checkpoint, furniture,
            degraded=briefing.receipt_degraded(checkpoint), notes=notes,
            loops_pointer=loops_pointer, snap=annotated.snapshot, llm=True,
            handoff=annotated.handoff)
        print(body.text)
        _print_drift(annotated.drift)
        _print_trailer(trailer)
        return body.printed
    # #204: degrade verbatim labels when the receipt can't be locally
    # confirmed. Cheap check (sidecar + byte match).
    degraded = briefing.receipt_degraded(checkpoint)
    _rich_brief(b, degraded, list(furniture.rulings),
                furniture.lines("request"), furniture.lines("verdict"),
                furniture.lines("owed"), furniture.count_line(),
                loops_pointer, notes,
                overdue_lines=furniture.lines("overdue"),
                handoff=annotated.handoff)
    _print_drift(annotated.drift)
    _print_trailer(trailer)
    return furniture.printed()


def _print_trailer(trailer) -> None:
    """The advisory lines `render_brief` prints last (the withheld count)."""
    if trailer:
        _render_lines(list(trailer))


def _print_drift(drift) -> None:
    if not drift:
        return
    if not supports_rich():
        print(briefing.drift_block(drift), end="")
        return
    from rich.console import Console
    from rich.text import Text
    from rich.panel import Panel

    body = Text()
    for d in drift:
        tag, text, name = briefing.drift_parts(d)
        body.append(f"[{tag}] {text}\n",
                    style="red" if d["kind"] == "hard" else "yellow")
        body.append(f"    {name}\n", style="dim")
    Console().print(
        Panel(body, title="⚠ CODE DRIFT — verify before trusting",
              border_style="red", title_align="left")
    )


def _rich_brief(b: dict, degraded: bool = False, rulings=(),
                request_lines=(), verdict_lines=(), owed_lines=(),
                decision_count: str | None = None,
                loops_pointer: bool = True, notes=(),
                overdue_lines=(), handoff=None) -> None:
    from rich.console import Console
    from rich.panel import Panel
    from rich.text import Text

    console = Console()
    console.print(Text(briefing.GREETING, style="bold"))
    if degraded:
        # One header note (#204), parity with the plain path's embedded note.
        console.print(Text(briefing.DEGRADE_NOTE, style="bold red"))
    for note in notes:
        # #1132 PR 7a: ledger-health notes, parity with the plain head.
        console.print(Text(note, style="bold yellow"))
    if rulings:
        # #693: parity with the plain path's top section — same lines, same
        # order (rulings[0] is the header, promoted to the panel title).
        body = Text()
        for line in rulings[1:]:
            body.append(f"{line}\n", style="bold")
        console.print(Panel(body, title=rulings[0], border_style="cyan",
                            title_align="left"))
    if decision_count:
        # #766 slice 5: a count line, not a heading or a card — a
        # one-line block has no body, so it renders as plain Text (the same
        # degrade-note idiom above), never a Panel.
        console.print(Text(decision_count, style="bold"))
    if request_lines:
        # #694 PR 2: same shape as the rulings panel above, its own border
        # color so the two skeleton sections read as distinct at a glance.
        body = Text()
        for line in request_lines[1:]:
            body.append(f"{line}\n", style="bold")
        console.print(Panel(body, title=request_lines[0],
                            border_style="blue", title_align="left"))
    if verdict_lines:
        # #694 PR 3: same shape, its own border color — three skeleton
        # sections must each read as distinct at a glance.
        body = Text()
        for line in verdict_lines[1:]:
            body.append(f"{line}\n", style="bold")
        console.print(Panel(body, title=verdict_lines[0],
                            border_style="green", title_align="left"))
    if owed_lines:
        # #885: the fourth skeleton section, its own border color for the
        # same reason the three above have theirs — each must read as
        # distinct at a glance.
        body = Text()
        for line in owed_lines[1:]:
            body.append(f"{line}\n", style="bold")
        console.print(Panel(body, title=owed_lines[0],
                            border_style="magenta", title_align="left"))
    if overdue_lines:
        # #1281: the sender's overdue asks, the same shape as the panels
        # above and its own border color for the same reason.
        body = Text()
        for line in overdue_lines[1:]:
            body.append(f"{line}\n", style="bold")
        console.print(Panel(body, title=overdue_lines[0],
                            border_style="yellow", title_align="left"))
    # #1128: the rich path runs the same select as the plain one, with no
    # budget (a TTY is never captured or spilled), so it gets the same
    # section order, the same decision cap and the same notes.
    sel = briefing.select(b, None, degraded=degraded,
                          loops_pointer=loops_pointer,
                          handoff=briefing.baton_note(handoff))
    section_style = {k: (t, s) for k, t, s in _SECTIONS}
    for key in briefing.SECTION_ORDER:
        if key == "active_topic":
            if sel.kept.get("active_topic"):
                console.print(
                    Panel(
                        Text(display.one_line(sel.kept["active_topic"].get("text"))),
                        # #1236: the plain line's label, qualifier included.
                        title=briefing.active_topic_label(sel),
                        border_style="white", title_align="left",
                    )
                )
            continue
        title, style = section_style[key]
        items = sel.kept.get(key) or []
        note = briefing.section_note(sel, key)
        if not items and not note:
            continue
        body = Text()
        # #480 slice 1: whether THIS section's items earn a resolve handle —
        # same set briefing._line's plain path keys off of, so the two
        # renders agree on which items are actionable.
        briefable = key in briefing.BRIEFABLE_SECTIONS
        for i in items:
            trust = _trust_key(i)
            text = display.one_line(i.get("text"))
            stale_days = i.get("_stale_carried_days")
            if isinstance(stale_days, (int, float)) \
                    and not isinstance(stale_days, bool):
                # #977: parity with briefing._line: a carried item past the
                # staleness budget renders as unverified instead of its
                # stored trust color; yellow states "needs a world-check"
                # without borrowing the verbatim green (the stored tag is
                # named in the suffix instead).
                body.append(f"• [? unverified] {text}"
                            f"{briefing.corroboration_badge(i)}"
                            f" (was {trust}, carried {stale_days:.0f}d)"
                            f"{briefing.noted_suffix(i)}",
                            style="yellow")
                item_style = "yellow"
            else:
                # Degrade a verbatim item's confident green: its integrity is
                # unverified (#204). Inferred/untagged never claimed it, so untouched.
                item_style = "bold red" if (degraded and trust == "verbatim") \
                    else _TRUST_STYLE[trust]
                # #268: the corroboration badge rides the text line here, the same
                # position it holds on the plain path (after the annotations,
                # before the quote): one shared literal, so the two renders state
                # the witness count in identical bytes.
                # #1182: parity with briefing._line: the carried marker and
                # the noted line (plain prints both, rich printed neither).
                carried = " [carried]" if i.get("carried_from") else ""
                body.append(f"• {text}{carried}"
                            f"{briefing.corroboration_badge(i)}"
                            f"{briefing.noted_suffix(i)}", style=item_style)
            # #480 slice 1: the id handle, dim like the quote below — it is
            # a supplementary resolve target, not part of the claim itself.
            handle = briefing._handle_suffix(i, briefable)
            if handle:
                body.append(handle, style="dim")
            body.append("\n", style=item_style)
            quote = briefing.item_quote(i, text)
            if quote:
                body.append(f'    "{quote}"\n', style="dim italic")
            candidate = i.get("_supersede_candidate")
            if candidate:
                # #14: parity with briefing._line's plain-path annotation —
                # this panel builds its own Text body rather than routing
                # through _line, so the flag has to be repeated here.
                item_id = i.get("id") or "?"
                body.append(
                    f"    ⚠ likely superseded by {candidate} — confirm: "
                    f"daimon resolve {item_id} --status superseded-by:{candidate}\n"
                    f"    reject: daimon reverify {item_id}\n",
                    style="yellow")
            wc = i.get("_worldcheck")
            if isinstance(wc, dict) and wc.get("note"):
                # #365: parity with briefing._line's worldcheck flag, same
                # repeated-here reasoning as the candidate block above.
                flag = f"    ⚠ state changed since capture: {wc['note']}"
                item_id = i.get("id")
                if item_id:
                    flag += (f" — confirm: daimon resolve {item_id} "
                             f"--status {wc.get('status') or 'resolved'}\n"
                             f"    reject: daimon reverify {item_id}")
                body.append(flag + "\n", style="yellow")
            claim = i.get("_agent_claim")
            if claim:
                # #480 slice 4: parity with briefing._line's agent-claim flag,
                # same repeated-here reasoning as the candidate/worldcheck
                # blocks above (this panel builds its own Text body).
                item_id = i.get("id") or "?"
                quote = briefing._truncate_agent_claim(claim)
                body.append(
                    f'    ⚠ agent claims resolved — unverified: "{quote}"\n'
                    f"    confirm: daimon resolve {item_id} --status resolved\n"
                    f"    reject: daimon reverify {item_id}\n",
                    style="yellow")
            amends = i.get("_amend")
            if isinstance(amends, dict):
                # #691: parity with briefing._line's amend annotation, same
                # repeated-here reasoning as the blocks above. Two frames:
                # human-ratified renders settled, quote-verified renders as
                # a flagged unconfirmed agent claim with confirm/reject.
                rows = amends.get("rows")
                for amend in rows if isinstance(rows, list) else []:
                    if not isinstance(amend, dict):
                        continue
                    change = str(amend.get("change") or "")
                    aq = briefing._truncate_agent_claim(amend.get("quote"))
                    a_id = amend.get("id") or "?"
                    if amend.get("state") == "ratified":
                        by = (", agent-proposed"
                              if amend.get("by") == "agent" else "")
                        flag = (f'    ↷ amended — {change} '
                                f'({amend.get("label")}{by}): "{aq}"\n')
                        amend_note = str(amend.get("note") or "").strip()
                        if amend_note:
                            nq = briefing._truncate_agent_claim(amend_note)
                            flag += f"    note: {nq}\n"
                        body.append(flag, style="cyan")
                    else:
                        role = str(amend.get("role") or "").strip()
                        # #1087: parity with briefing._line's added `found`
                        # line, same repeated-here reasoning as every other
                        # block in this panel. The pinned prefix through
                        # "unconfirmed: ..." never changes.
                        body.append(
                            f'    ⚠ agent-proposed amendment — {change} '
                            f'(quote-verified, role: {role}), unconfirmed: '
                            f'"{aq}"\n'
                            f"    found: {_amend_found_label(role)}\n"
                            f"    confirm: daimon amend ratify {a_id}\n"
                            f"    reject: daimon amend reject {a_id}\n",
                            style="yellow")
                overflow = amends.get("overflow")
                if isinstance(overflow, int) and overflow > 0:
                    body.append(
                        f"    … {overflow} earlier amendment(s) — "
                        f"daimon amend list\n", style="dim")
        if note:
            body.append(f"{note.strip()}\n", style="dim")
        console.print(Panel(body, title=title, border_style=style, title_align="left"))


def _explain(st: dict) -> str:
    """One-line human explanation of a configure.status() snapshot."""
    rb = st["resolved_backend"]
    if llm.is_command_backend(rb):
        if st["ready"]:
            src = st["command_source"]
            preset = llm.preset_named(src)
            if preset is not None:
                # #546: name the binary PATH resolved. "zero-config" is a
                # feature, but the operator should be able to see WHICH CLI
                # is about to receive the transcript without running `which`.
                path = st.get("command_path")
                where = f" from PATH: {path}" if path else ""
                return f"backend: {rb} ({preset.program} CLI{where}, zero-config)"
            base = f"backend: {rb} ({st['command']})"
            # #58: only note the input spec when it's not the stdin default —
            # keeps the common case's one-liner unchanged.
            input_spec = st.get("input")
            if input_spec and input_spec != "stdin":
                base += f" [input: {input_spec}]"
            return base
        return "no backend — install the claude CLI or set litellm creds"
    # HTTP backend (litellm or named HTTP preset)
    if st["ready"]:
        return f"backend: {rb}"
    missing = []
    if not st["has_api_key"]:
        missing.append("api_key")
    if not st["has_model"]:
        missing.append("model")
    if missing:
        return f"backend: {rb} — missing: {', '.join(missing)}"
    return "no backend — install the claude CLI or set litellm creds"


def render_configure(st: dict) -> None:
    if supports_rich():
        _rich_configure(st)
    else:
        _plain_configure(st)


def _command_binary_warning(st: dict) -> str | None:
    """#747 half two: the PRIMARY command's binary can be missing too — the
    doctor warns and names it; ready semantics stay untouched in this slice.
    A missing primary implies an explicit DAIMON_LLM_COMMAND: the claude-cli
    preset only resolves when its binary is on PATH."""
    missing = st.get("command_missing_binary")
    if not missing:
        return None
    return (f"⚠ command binary not found: {missing} — the configured backend "
            f"({st.get('command')}) cannot run; fix DAIMON_LLM_COMMAND")


def _fallback_binary_warning(st: dict) -> str | None:
    """#747: the doctor line for a rescue whose binary does not exist — the
    posture already refuses to read "covered", but only this view can NAME the
    binary (field case: DAIMON_LLM_COMMAND_FALLBACK=1). The fix advice names
    the knob the rescue actually resolved from: the #475 legacy shim reads
    DAIMON_LLM_COMMAND, not the fallback variable."""
    missing = st.get("fallback_missing_binary")
    if not missing:
        return None
    knob = ("DAIMON_LLM_COMMAND"
            if st.get("fallback_source") == "legacy-command"
            else "DAIMON_LLM_COMMAND_FALLBACK")
    return (f"⚠ fallback binary not found: {missing} — the configured rescue "
            f"({st.get('fallback_command')}) cannot run; fix {knob}")


_CLAUDE_FACTS = {"program": "claude", "flag": "--no-session-persistence",
                 "host": "Claude Code", "probe": "claude --help"}


def _session_persistence_warning(st: dict, key: str = "session_persistence",
                                 role: str = "") -> str | None:
    """#1261/#1360: a preset program's command (preset, explicit or rescue)
    keeps its calls out of the host's session store only when that program
    takes its no-save flag. Say so when it does not, or when the probe that
    decides it could not run. `role` names the rescue when it is the subject.
    The program, flag and host come from the status snapshot (llm's table)."""
    state = st.get(key)
    if not state or state[0] == "supported":
        return None
    by = st.get(key + "_by") or _CLAUDE_FACTS
    which = f"{role} " if role else ""
    if state[0] == "unsupported":
        return (f"⚠ this {which}{by['program']} has no {by['flag']}: each "
                f"daimon model call is saved as a {by['host']} session; "
                f"update {by['program']}")
    return (f"⚠ could not read `{by['probe']}` ({state[1]}): daimon {which}model "
            f"calls may be saved as {by['host']} sessions")


def _flag_unapplied_warning(st: dict, key: str, role: str) -> str | None:
    """#1360: a preset program behind a wrapper is not recognised, so daimon
    did not add its no-save flag; the operator has to."""
    if not st.get(key):
        return None
    by = st.get(key + "_by") or _CLAUDE_FACTS
    return (f"⚠ the {role} command runs {by['program']} through another program: "
            f"{by['flag']} was not applied, so its model calls may "
            f"be saved as {by['host']} sessions; add it to the command yourself")


def _prompt_limit_warnings(st: dict) -> list:
    """#1220: a command backend that takes its prompt as an argument cannot
    serve a large one. One line per such backend, saying what that means for
    its role: the primary's limit is a hard cap on every prompt; the rescue's
    only sizes merges, a larger prompt runs on the primary without a rescue.
    Every number comes from the status snapshot (llm's own limits), never a
    second derivation here."""
    out = []
    for x in st.get("prompt_limits") or []:
        if x.get("limit") is None:
            continue
        if x["role"] == "primary":
            effect = (f"every prompt is limited to {x['limit']} bytes and a "
                      f"larger one fails before any call")
        else:
            effect = (f"merges are sized to {x['limit']} bytes; a larger "
                      f"prompt runs without a rescue")
        out.append(f"⚠ {x['role']} command ({x['command']}) is in arg mode: "
                   f"{effect}; set {x['setting']} to file:<flag> or stdin "
                   f"to lift it")
    return out


def _configure_warnings(st: dict) -> list:
    return [w for w in (_command_binary_warning(st),
                        _fallback_binary_warning(st),
                        _session_persistence_warning(st),
                        _session_persistence_warning(
                            st, "fallback_session_persistence", "rescue"),
                        _flag_unapplied_warning(st, "flag_unapplied", "primary"),
                        _flag_unapplied_warning(
                            st, "fallback_flag_unapplied", "rescue")) if w
            ] + _prompt_limit_warnings(st)


def _plain_configure(st: dict) -> None:
    mark = "✓" if st["ready"] else "✗"
    state = "ready" if st["ready"] else "not ready"
    print(f"{mark} {state} — {_explain(st)}")
    print(f"  env file: {st['env_file']}")
    for warning in _configure_warnings(st):
        print(f"  {warning}")


def _rich_configure(st: dict) -> None:
    from rich.console import Console
    from rich.panel import Panel

    console = Console()
    style = "green" if st["ready"] else "red"
    state = "ready" if st["ready"] else "not ready"
    body = f"[{style}]{state}[/{style}] — {_explain(st)}\nenv file: [dim]{st['env_file']}[/dim]"
    for warning in _configure_warnings(st):
        body += f"\n[yellow]{warning}[/yellow]"
    console.print(Panel(body, title="daimon configure", border_style=style, title_align="left"))


def render_status(data: dict) -> None:
    if supports_rich():
        _status_impl._rich_status(data)
    else:
        _status_impl._plain_status(data)


def render_heal(plan: dict, *, dry_run: bool, force: bool = False) -> None:
    """Plain explanation of a heal decision. No rich — heal output is procedural.
    `force` (#15) gets its own wording ("force-heal") so the operator can tell
    a --force run apart from an ordinary heal at a glance."""
    t = plan["target"]
    if t:
        verb = "force-heal" if force else "heal"
        if dry_run:
            print(f"would {verb} {t['sid']} (failed {t['age_str']} ago, transcript {t['transcript']})")
        else:
            print(f"{verb}ing {t['sid']} (failed {t['age_str']} ago)…")
    elif plan["note"]:
        print(plan["note"])
    for s in plan["skipped"]:
        print(f"  - {s['sid']}  ({s['age_str']} ago) — {s['reason']}")


def render_heal_all(plan, *, dry_run: bool, force: bool = False) -> None:
    """What `daimon heal --all` is about to do: the targets the serial runner
    will take, then the failures it cannot repair. A dry run lists each target
    (the real run announces each as it starts, through `render_heal`). Plain,
    like `render_heal`. `plan` is a `heal.HealPlan`."""
    verb = "force-heal" if force else "heal"
    n = len(plan.targets)
    if n:
        noun = f"{n} session{'s' if n != 1 else ''}, one at a time:"
        print(f"would {verb} {noun}" if dry_run else f"{verb}ing {noun}")
        if dry_run:
            for t in plan.targets:
                print(f"would {verb} {t.session_id} (failed {t.age_str} ago, "
                      f"transcript {t.transcript})")
    elif plan.skipped:
        k = len(plan.skipped)
        print(f"nothing to heal — {k} failure{'s' if k != 1 else ''} "
              "can't be auto-repaired:")
    else:
        print("nothing to heal — no outstanding failures")
    for s in plan.skipped:
        print(f"  - {s.session_id}  ({s.age_str} ago) — {s.detail}")


def render_heal_summary(attempted: int, failed: int) -> None:
    """The closing line of a `daimon heal --all` run."""
    print(f"heal --all: {attempted} attempted, {failed} failed")


def render_heal_busy() -> None:
    """Another heal holds the machine-wide lock; this one is a no-op."""
    print("another heal is running")


def _render_lines(lines, *, footer=None) -> None:
    """Shared "print a list of pre-formatted lines" primitive behind
    render_skill_lines/render_recall_lines/render_hooks_*: the
    plain path is a bare print loop (byte-identical to each command's
    pre-#68 output); the rich path upgrades "warning:"- and "⚠"-prefixed
    lines to yellow. `markup=False` is load-bearing — recall lines contain literal
    "[author]"/"[trust]"/"[kind]" brackets, which rich's Console would
    otherwise parse as (invalid, silently-dropped) style tags, eating the
    content. `footer`, if given, prints after a blank-line separator."""
    if not supports_rich():
        for ln in lines:
            print(ln)
        if footer:
            print("")
            for ln in footer:
                print(ln)
        return
    from rich.console import Console

    console = Console()
    for ln in lines:
        style = "yellow" if ln.startswith(("warning:", "⚠")) else None
        console.print(ln, style=style, markup=False)
    if footer:
        console.print("")
        for ln in footer:
            console.print(ln, markup=False)


# ---- residual command results (#75) ------------------------------------------


def render_write_checkpoint(lines) -> None:
    """`daimon write-checkpoint` success line. Validation errors stay plain on
    stderr and never route through here."""
    _render_lines(lines)


def render_anchor_attach(lines) -> None:
    """`daimon anchor --attach` success line. The no-attach JSON dump and all
    error paths stay plain unconditionally."""
    _render_lines(lines)


def render_configure_lines(lines) -> None:
    """`daimon configure` result lines: backend-test ok, "wrote <env path>",
    and the non-interactive not-ready guidance. The resolved-state block
    renders via render_configure; FAILED paths stay plain on stderr."""
    _render_lines(lines)


def brief_note_lines(lines) -> list:
    """The `render_brief_note` lines with the warning mark applied, for a
    caller that hands them to `render_brief` (`lead`) instead of printing."""
    return [marks.warning(ln) for ln in lines]


def render_brief_note(lines) -> None:
    """`daimon brief` advisory WARNINGS (the global fallback, a serialize in
    flight, a cross-project read). Each line gets the warning mark here, once,
    so a caller passes plain text and a machine reader of the briefing keeps
    the note as a warning instead of taking it for the header. A line that is
    not a warning goes through `render_brief_line`."""
    _render_lines(brief_note_lines(lines))


def render_furniture(furniture) -> briefing.Printed:
    """The decision count and the request panels of `furniture`, as blocks
    with a blank line after them, for the header-only fallback: that path
    prints no body, but the panels read the requested project's own ledgers
    (the gate is the project, not the body), so a request addressed to a
    fresh project still reaches it. Returns the manifest of what it printed
    (every card, the blocks print whole)."""
    blocks = [list(furniture.decision_count),
              *(list(p.lines) for p in furniture.panels)]
    blocks = [blk for blk in blocks if blk]
    if blocks:
        _render_lines(["\n\n".join("\n".join(blk) for blk in blocks), ""])
    return furniture.printed()


def render_brief_line(lines) -> None:
    """`daimon brief` orientation lines that are not warnings ("no briefing
    for this project yet", "no checkpoint bucket for slug ..."), printed as
    they are."""
    _render_lines(lines)


def render_heal_abort(lines) -> None:
    """`daimon heal` abort notice (target transcript vanished)."""
    _render_lines(lines)


# ---- ledger: refute/ruling/amend record cards (#707) -------------------------


def _ledger_style(ln: str) -> str | None:
    """Per-line style for a ledger record card. Header lines are literal
    bracketed text (`[§ active · …] r-… <verdict>`), so styling keys off the
    state token INSIDE the line — never off rich markup. Restraint on purpose:
    the polarity glyph carries the meaning (§ standing law, ✗ negative guard),
    color only echoes the state."""
    if ln.startswith("["):
        if "✗ active" in ln:
            return "red"
        if "§ active" in ln:
            return "green"
        if "? candidate" in ln:
            return "yellow"
        # both spellings: untagged "[× retired …" and tagged
        # "[refutation × overturned …" / "[ruling × retired …"
        if re.match(r"\[(?:\w+ )?× ", ln):
            return "dim"
        return None
    if ln.startswith(("  Pending", "  Overturn proposed")):
        return "yellow"
    if ln.startswith("  (evidence sources"):
        return "dim"
    if ln.startswith("over cap:"):
        return "yellow"
    if ln.startswith("warning:"):
        # #694: `request open --anyway` records an ask no bucket can surface.
        # Same lowercase register _lifecycle_style uses for a degraded
        # outcome, and the same colour, so one word means one thing across
        # both families.
        return "yellow"
    return None


# #694 widened the id class from r- to the ledger id space (r- rulings and
# refutations, q- requests): the three-span header is a per-LINE shape, not
# a per-ledger one, and a request card that fell back to whole-line styling
# would bury the id a human copies.
# #766 adds a- (amendments), which `decide` renders beside the other two.
# The failure this prevents is silent: the plain path is byte-identical
# either way, so only the rich path loses the id it was meant to highlight.
_LEDGER_HEADER_RE = re.compile(r"^(\[[^\]]*\]) ([rqa]-[0-9a-f]{12})  (.*)$")


def _ledger_header_spans(ln: str):
    """Split a record header into (state bracket, id, text) for span styling,
    or None for any other line shape."""
    m = _LEDGER_HEADER_RE.match(ln)
    return m.groups() if m else None


def _print_ledger_line(console, ln: str) -> None:
    """One ledger line on the rich path. A record header gets three spans —
    state bracket in the state's color (quiet metadata), the id bold cyan
    (the handle a human copies), the verdict/subject in the default color
    (prose reads as prose). A uniformly colored header buried all three
    (#707 stage 1 feedback). Every other line keeps whole-line styling; the
    recomposition prints exactly the plain line's characters."""
    spans = _ledger_header_spans(ln)
    if spans is None:
        console.print(ln, style=_ledger_style(ln), markup=False)
        return
    from rich.text import Text

    bracket, record_id, rest = spans
    text = Text()
    text.append(bracket, style=_ledger_style(bracket) or "dim")
    text.append(" ")
    text.append(record_id, style="bold cyan")
    text.append("  ")
    text.append(rest)
    console.print(text)


def _lifecycle_style(ln: str) -> str | None:
    """Per-line style for the lifecycle/report surfaces. The forget report
    interleaves successes with per-store degradations; the two failure
    registers stay visually distinct — a lowercase `warning:` is a degraded
    cleanup (yellow, the register _render_lines already uses), an uppercase
    `WARNING` discloses removal of an ACTIVE ruling (red, the same weight the
    active-refutation header carries)."""
    if ln.startswith("WARNING"):
        return "red"
    if ln.startswith(("warning:", "⚠")):
        return "yellow"
    return None


def render_lifecycle_lines(lines) -> None:
    """Human-facing result lines of the item-lifecycle and report verbs
    (#707 stage 2): resolve, forget (dry-run preview and success report),
    reverify, loops, handoff, log, verify-receipt, and the quote audit.
    Plain path is the bare print loop these commands always had
    (byte-identical); rich styles the two warning registers. `markup=False`
    is load-bearing — loops rows carry literal [key] [mark] brackets.
    Refusals and error lines stay plain, the render_anchor_attach contract."""
    if not supports_rich():
        for ln in lines:
            print(ln)
        return
    from rich.console import Console

    console = Console()
    for ln in lines:
        console.print(ln, style=_lifecycle_style(ln), markup=False)


def _checks_manifest_header(m: dict) -> str:
    """One line for the state of the file the hooks actually read.

    The four states are kept apart the way `load_manifest` keeps them: an
    install that armed nothing, a manifest daimon can no longer parse, a
    manifest that no longer matches the ledger, and one that does. Folding
    any two of them reports a fresh machine as a broken one, or the reverse."""
    state = m.get("state")
    if state == "unreadable":
        return "manifest unreadable"
    if state == "absent":
        return "no manifest"
    if m.get("drift"):
        return "manifest drifted, run daimon check sync"
    return f"armed {len(m.get('have') or [])} of {len(m.get('wanted') or [])} wanted"


def checks_table_lines(payload: dict) -> list:
    """`daimon ruling checks` (#943 slice 5), one host per line under each
    ruling that carries a check.

    A row with no liveness cell simply ENDS after its mode. A `never fired`
    there would claim a wiring that does not exist — nothing is armed for a
    proposed or disarmed check, and a host whose column reads `unsupported`
    has no channel to fire through."""
    lines = [_checks_manifest_header(payload.get("manifest") or {})]
    log = payload.get("log") or {}
    since = str(payload.get("window_since") or "")
    if since:
        # #955: the log is capped, so the counts below start somewhere. The
        # full stamp here, beside the other stamps this table prints, rather
        # than the date the one-line stats summary carries.
        lines.append(f"firing log since {since}")
    if log.get("state") == "unreadable":
        # Beside the manifest header, and for the same reason: the liveness
        # cells below are blank because daimon could not read the log, not
        # because nothing ran.
        lines.append(f"firing log unreadable at {log.get('path', '')}")
    for host, seen in sorted((payload.get("hosts") or {}).items()):
        # `(any project)`: these rows carry no project, so the line is about
        # the machine. Printed unqualified under a project heading it reads
        # as this project's liveness and quietly shows another one's.
        lines.append(
            f"hook seen on {host} (any project), last {seen['last_ts']}")
    rows = payload.get("rows") or []
    if not rows:
        lines.append("no rulings carry a check")
        return lines
    current = None
    for row in rows:
        # #1103: keyed on (ruling_id, inherited_from), not ruling_id alone.
        # `_checks_payload` can emit two groups for the same id (a
        # project's own retired/candidate copy, then a layer's active
        # copy), and a key of ruling_id alone would fold the second group's
        # header into the first's, hiding its own lifecycle and `[from
        # ...]` tag and stranding its host rows under the wrong header.
        key = (row["ruling_id"], row.get("inherited_from"))
        if key != current:
            current = key
            shown = ("proposed, not armed" if row["lifecycle"] == "proposed"
                     else row["lifecycle"])
            header = f"{row['ruling_id']}  {shown} · intent {row['intent']}"
            # #1095: a row `_checks_payload` built from a layer's active
            # check carries `inherited_from` (absolute path); named here in
            # the briefing's own `[from ~/work]` convention so `ruling
            # checks` on an inherited id reads the same as everywhere else.
            inherited_from = row.get("inherited_from")
            if inherited_from:
                header += f"  [from {config.home_relative(inherited_from)}]"
            lines.append(header)
        line = f"  {row['host']:<14}{row['mode']}"
        if row["fired"] is not None:
            live = f"last fired {row['last_fired']}" if row["fired"] \
                else "never fired"
            # No `lifetime` word: the header names the window every count
            # in this table covers, and repeating a claim the capped log
            # cannot support on each row would undo it (#955).
            counts = (f" · {row['clean']} clean, "
                      f"{row['violation']} violation, "
                      f"{row['unresolved']} unresolved"
                      if row["fired"] else "")
            line = f"  {row['host']:<14}{row['mode']:<14}{live}{counts}"
        lines.append(line.rstrip())
    for host in payload.get("no_hook_script") or []:
        lines.append(f"{host} has no hook script to install: it calls the "
                     "check core itself")
    return lines


def render_ledger_records(records) -> None:
    """A sequence of record cards (each a list of pre-formatted lines) —
    `ruling list`, `refute list`, `refute search`. Plain path prints them
    flat, byte-identical to the single-list form; rich separates records
    with one blank line so wrapped verdicts don't read as a wall."""
    if not supports_rich():
        for lines in records:
            for ln in lines:
                print(ln)
        return
    from rich.console import Console

    console = Console()
    for i, lines in enumerate(records):
        if i:
            console.print("")
        for ln in lines:
            _print_ledger_line(console, ln)


def render_ledger_lines(lines) -> None:
    """Refutation/ruling/amendment record cards and their advisory notes
    (#707). Plain path is the bare print loop the ledger verbs always had
    (byte-identical); rich upgrades header lines by state and dims the
    boilerplate. `markup=False` is load-bearing — the state header is literal
    bracketed text rich would otherwise parse as a (silently dropped) style
    tag. Refusal/error lines never route through here; they stay plain, the
    same contract render_anchor_attach documents."""
    if not supports_rich():
        for ln in lines:
            print(ln)
        return
    from rich.console import Console

    console = Console()
    for ln in lines:
        _print_ledger_line(console, ln)


# ---- stats: `daimon stats` (#68) --------------------------------------------


def render_stats(data: dict) -> None:
    if supports_rich():
        _stats_impl._rich_stats(data)
    else:
        _stats_impl._plain_stats(data)

