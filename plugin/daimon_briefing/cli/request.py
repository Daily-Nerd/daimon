"""`daimon request` verbs — one project's ask of another (#694, PR 1).

The object and its verbs. The inbox (`request inbox`, the briefing panel,
the surfaced stamps) is PR 2, so what this family gives today is the
pull-only view: open an ask, revise it, list what this bucket holds, and
land the human verdicts.

Shared helpers that live in the package `__init__` are reached through the
module object (`_cli.<name>`) so the `cli.<name>` seam tests and hosts patch
keeps working, the same contract the amend/ruling families follow.
"""

import argparse
import difflib
import functools
import json
import sys

import daimon_briefing.cli as _cli

from .. import (clock, config, loops, loops_read, peer_reports, recipient_hint, render,
                requests, scope, store, view)
from . import _observe
from ._ledger import _snap

# Verdicts land under their own verb names; the ledger's event vocabulary
# spells one of them with an underscore.
_EXPECTED_VERSION_HELP = (
    "write the decision only if the request is still at this version (the "
    "`updated_event_id` you read on `request list|inbox --json`); if it "
    "moved, nothing is written and the command exits 1")
_VERDICT_CALLS = {
    "accept": "accept",
    "reject": "reject",
    "needs-info": "needs_info",
    "suppress": "suppress",
}
_MARKS = {"open": "→", "needs-info": "?", "accepted": "✓",
          "rejected": "×", "done": "✔", "stale": "⏳", "withdrawn": "↩"}
# Near-match budget for an unknown `--to`: enough to catch a typo, few
# enough that the refusal stays a refusal rather than a project directory.
_SUGGESTIONS = 3
# #916: over-cap `ask`/`why`/`evidence` name where the overflow belongs, in
# the voice of the #902 handoff refusal. Fields not listed here (`note`,
# `from_label`, the verify_done `role`) get no destination sentence — they
# are a verdict comment or an internal label, not authored request prose,
# so naming a destination for them would be advice for a case that never
# meaningfully arises. Deliberately never `daimon log`: nothing reads a
# ref-less note back (scar carried from #902).
_DESTINATION_BY_FIELD = {
    "ask": (
        " — the long form belongs in an artifact the recipient can open "
        "(a file in the repo, an issue, a document); the request carries "
        "the pointer and the one-paragraph version."
    ),
    "why": (
        " — the long form belongs in an artifact the recipient can open "
        "(a file in the repo, an issue, a document); the request carries "
        "the pointer and the one-paragraph version."
    ),
    "evidence": (
        " — evidence is a pointer to the proof (a commit, a PR, a path, a "
        "verbatim line), not the proof itself."
    ),
}
_CHECKPOINT_HINT = (
    " Durable facts learned while composing this belong in a checkpoint "
    "(the daimon-end skill, `daimon write-checkpoint`), not in the request."
)


def _masked(project, rows, *, snap=None) -> list:
    """`rows` of the requests ledger as a reader may see them (11c): every
    prose column judged over the bucket's snapshot, and a join row also by the
    buckets it names. `snap` is the one a write verb took before it appended."""
    return view.masked(project, "requests.jsonl", rows, snap=snap)


def _refusal_message(prefix: str, exc: requests.RequestError) -> str:
    """`prefix: str(exc)`, plus a destination sentence when `exc` is the
    over-cap subclass on a field that has one. Every other RequestError
    (required-but-empty, state, revision cap, unknown recipient shape...)
    keeps exactly its old plain message."""
    dest = ""
    if isinstance(exc, requests.RequestTooLong):
        dest = _DESTINATION_BY_FIELD.get(exc.field, "")
        if dest:
            dest += _CHECKPOINT_HINT
    return f"{prefix}: {exc}{dest}"


def _request_channel(args, *, human_only: bool = False) -> str:
    """The channel this invocation actually arrived through — the
    `_refute_channel` contract restated for the request ledger (same
    doctrine, its own error type so refusals stay per-surface).

    #895: a verdict verb refuses `--by agent` by design, so its refusal must
    not name that flag as the remedy; the only path that can succeed there
    is a terminal."""
    channel = _observe.channel(agent=getattr(args, "by", None) == "agent")
    if channel is None:
        if human_only:
            raise requests.RequestError(
                "this verb is human-only and there is no interactive "
                "terminal; run it from a terminal")
        raise requests.RequestError(
            "this is the human path and there is no interactive terminal; "
            "pass --by agent to record it as an agent, or run it from a "
            "terminal")
    return channel


def _state_label(record: dict, project_dir=None) -> str:
    """#694 D8: an agent's completion claim is never rendered as fact — the
    session-end byte-check drops the qualifier once `verify_done` clears
    `done_claimed`. D3: an open/needs-info record whose surfaced anchor has
    aged past STALE_AFTER_SESSIONS renders `stale` instead — never written
    to disk, recomputed fresh on every call via `requests.render_state`."""
    if record.get("state") == "done" and record.get("done_claimed"):
        return "done (claimed, unverified)"
    return requests.render_state(record, project_dir=project_dir)


def _note_lines(record: dict) -> list[str]:
    """The note line of a record card. On a withdrawn request the note is the
    sender's reason (#1346), so it is named as that and not as a verdict
    comment; the header's bracket says `withdrawn` without a verdict label."""
    note = record.get("note")
    if not note:
        return []
    if record.get("state") == "withdrawn":
        return [f"  Withdrawn by the sender: {note}"]
    return [f"  Note: {note}"]


def _claim_lines(record: dict) -> list[str]:
    """The completion-claim lines of a record card, shared by `list` and
    `inbox` so the two cannot drift (#1333): the pending claim, or the
    landed completion, then every claim a revision discarded."""
    lines = []
    if record.get("done_evidence_withheld"):
        # #1339: the sender's view of an unaccepted claim. The fold withheld
        # the text; this surface only says that a completion is pending.
        lines.append(f"  {requests.WITHHELD_CLAIM_LINE}")
    elif record.get("done_pending"):
        # #978: the state glyph above stays the open one — a claim is not a
        # verdict — so this line is the only place the claim itself shows.
        lines.append("  Done (claimed, awaiting a human accept): "
                     f"{record.get('done_evidence', '')}")
    elif record.get("done_evidence"):
        lines.append(f"  Done: {record['done_evidence']}")
    for claim in record.get("superseded_claims") or []:
        quote = ("(withheld, the recipient never accepted it)"
                 if claim.get("withheld") else claim.get("evidence", ""))
        lines.append(
            "  Superseded claim (answered revision "
            f"{claim.get('revision', 0)}, discarded by a later revision): "
            f"{quote}")
    return lines


def _severity_lines(record: dict) -> list[str]:
    """#1348: the severity line of a card or inject block, from the one
    renderer, as a list so a normal request adds nothing."""
    line = requests.severity_line(record)
    return [line] if line else []


def _request_lines(record: dict, project_dir=None) -> list:
    """One request as a record card. The header follows the #711 three-span
    shape (state bracket, id, prose); the body carries the two-party facts a
    one-liner would drop — who it is addressed to, why, and whether the
    sender is blocked on it."""
    state = requests.render_state(record, project_dir=project_dir)
    who = record.get("verdict_label") or f"{record.get('opened_by', '?')}-asked"
    lines = _card_header(
        record, f"[{_MARKS.get(state, '?')} "
                f"{_state_label(record, project_dir=project_dir)} · {who}] ")
    to = record.get("to", "")
    lines.append(f"  To: {to}" + (" (for a human)" if record.get("to_human")
                                  else ""))
    # #961 slice 2: the approval requirement, always printed on the detail
    # card — this is a record view, not the compact one-liners below, which
    # mark `info` only to keep the common `work` case quiet. Read from the
    # FOLDED record only (THE ONE RULE): `record.get("kind")` here is
    # whatever `requests.fold`'s `_kind_of` already decided, never a raw row.
    # #961 slice 5: "opened by agent under r-..." only when
    # `opened_under_ruling` is set — a human-opened `info` (or any `work`
    # ask) carries none, so this never renders identically to one (#766's
    # own "rendering is a write" reasoning, applied here as a disclosure the
    # sender is owed too: no person approved this ask's own approval bar).
    opened_ruling = record.get("opened_under_ruling")
    lines.append(
        f"  Kind: {record.get('kind') or requests.DEFAULT_KIND}"
        + (f" (opened by agent under {opened_ruling})" if opened_ruling
           else ""))
    if record.get("state") == "accepted":
        # #961 slice 3: who landed THIS accept — "agent" only for the one
        # case the fold permits (an addressed `info` ask), "human" for
        # every other accepted record, including every one that predates
        # this field (see `requests.fold`'s own comment on `accepted_by`:
        # derived fresh from the row's authority, never a legacy default).
        # Absent entirely before a verdict lands — a positive line, not a
        # blank one, so its absence on an undecided record is its own
        # signal.
        #
        # #961 slice 4: "under r-..." only when `accepted_under` is set —
        # the slice-3 `info` exception carries no ruling, and neither does a
        # human accept, so most agent-accepted rows still print the bare
        # slice-3 line.
        under = record.get("accepted_under")
        lines.append(
            f"  Accepted by: {requests.accepted_label(record)}"
            + (f" under {under}" if under else ""))
    if record.get("from_label"):
        lines.append(f"  From: {record['from_label']}")
    lines.append(f"  Why: {record.get('why', '')}")
    lines.extend(_severity_lines(record))
    if record.get("evidence"):
        lines.append(f"  Evidence: {record['evidence']}")
    if record.get("supersedes"):
        lines.append(f"  Supersedes: {record['supersedes']}")
    if record.get("blocking"):
        lines.append("  Blocking: the sender is waiting on this")
    if record.get("suppressed"):
        # D5: say what suppression did and did not take away, on the surface
        # that proves it — the record is right here.
        lines.append("  Suppressed from the briefing panel; still listed "
                     "here, and any verdict reverses it")
    lines.extend(_note_lines(record))
    lines.extend(_claim_lines(record))
    if record.get("revision"):
        lines.append(f"  Revisions: {record['revision']} of "
                     f"{requests.MAX_REVISIONS}")
    return lines


def _inbox_lines(record: dict, project_dir=None) -> list:
    """One inbox entry as a record card — same three-span header shape as
    `_request_lines`, labeled with the foreign SENDER (`From:`) instead of
    the local `to`, since every row here was addressed to THIS project."""
    state = requests.render_state(record, project_dir=project_dir)
    lines = _card_header(
        record, f"[{_MARKS.get(state, '?')} "
                f"{_state_label(record, project_dir=project_dir)}] ")
    lines.append(f"  From: {record.get('from_label') or '?'}"
                 + (" (for a human)" if record.get("to_human") else ""))
    # #961 slice 2: same posture as `_request_lines` — always printed, read
    # from the folded record only.
    #
    # #961 slice 5: the recipient is exactly the party whose oversight
    # `info` spends, so this render stays here even though the ruling id
    # crosses a bucket boundary — the same bare-id-only shape `accepted_
    # under` already ships on `_request_lines` above (#961 slice 4).
    opened_ruling = record.get("opened_under_ruling")
    lines.append(
        f"  Kind: {record.get('kind') or requests.DEFAULT_KIND}"
        + (f" (opened by agent under {opened_ruling})" if opened_ruling
           else ""))
    if record.get("state") == "accepted":
        # #961 slice 3/4: same posture as `_request_lines` above.
        under = record.get("accepted_under")
        lines.append(
            f"  Accepted by: {requests.accepted_label(record)}"
            + (f" under {under}" if under else ""))
    lines.append(f"  Why: {record.get('why', '')}")
    lines.extend(_severity_lines(record))
    if record.get("evidence"):
        lines.append(f"  Evidence: {record['evidence']}")
    if record.get("supersedes"):
        lines.append(f"  Supersedes: {requests.supersedes_label(record)}")
    if record.get("blocking"):
        lines.append("  Blocking: the sender is waiting on this")
    if record.get("blocked_by"):
        # #1516: derived at read (`requests.inbox`); never on a row we fold.
        lines.append("  Waiting on: " + ", ".join(
            f"{b['id']} ({b['state']})" for b in record["blocked_by"]))
    if record.get("suppressed"):
        lines.append("  Suppressed from the briefing panel; still listed "
                     "here, and any verdict reverses it")
    lines.extend(_note_lines(record))
    lines.extend(_claim_lines(record))
    replies = record.get("replies") or []
    if replies:
        # #1117: count plus the latest in full (the author's own text).
        latest = replies[-1]
        lines.append(f"  Replies: {len(replies)}, latest: "
                     f"{latest.get('note', '')}")
        if latest.get("evidence"):
            lines.append(f"  Reply evidence: {latest['evidence']}")
    if record.get("revision"):
        lines.append(f"  Revisions: {record['revision']} of "
                     f"{requests.MAX_REVISIONS}")
    return lines


@_cli.guarded
def _cmd_request_inbox(args) -> int:
    project = _cli._resolve_project(args.project)
    got = requests.inbox(project, min_severity=args.min_severity)
    rows = _masked(project, loops_read.with_blockers(got.rows, project))
    _cli._note_usage("request:inbox")
    return _print_listing(args, rows, got.notes,
                          "no requests addressed to this project",
                          lambda row: _inbox_lines(row, project_dir=project))


@_cli.guarded
def _cmd_request_admission_epoch(args) -> int:
    """#1461: read-only. The epoch is the module's constant, so there is no
    project to resolve and no ledger to read."""
    from .. import peer_messages
    epoch = peer_messages.admission_epoch()
    _cli._note_usage("request:admission-epoch")
    if args.json:
        print(json.dumps({"admission_epoch": epoch}))
    else:
        print(epoch)
    return 0


@_cli.guarded
def _cmd_request_peer_list(args) -> int:
    """D1: what other people's machines sent this person, read-only. A person
    at a terminal reads titles; anything else gets structure and no sender
    text (R7). `--json` is structure on either channel."""
    folded, got = peer_reports.load()
    _cli._note_usage("request:peer-list")
    if args.json:
        print(json.dumps(peer_reports.metadata(folded), indent=2))
        if (note := peer_reports.note(got)):
            print(note, file=sys.stderr)
        return 0
    render.render_ledger_lines(
        peer_reports.list_lines(folded, human=_observe.attended()))
    if (note := peer_reports.note(got)):
        print(note)
    return 0


@_cli.guarded
def _cmd_request_peer_show(args) -> int:
    """D1: one message from another person in full. The text of a report is
    printed only to a person at a terminal."""
    folded, got = peer_reports.load()
    _cli._note_usage("request:peer-show")
    try:
        lines = peer_reports.show_lines(folded, args.ref,
                                        human=_observe.attended())
    except peer_reports.AmbiguousReference as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except LookupError:
        print(f"error: no message {args.ref!r} (see: daimon request peer "
              "list)", file=sys.stderr)
        return 1
    render.render_ledger_lines(lines)
    if (note := peer_reports.note(got)):
        print(note)
    return 0


def _list_lines(row: dict, project, now_ns: int) -> list:
    """`_request_lines` plus the #1281 age line: when the record last moved,
    and OVERDUE once the sender-side threshold has passed."""
    lines = _request_lines(row, project_dir=project)
    age = requests.age_seconds(row, now_ns)
    if age is not None:
        flag = " (OVERDUE)" if requests.is_overdue(row, now_ns) else ""
        after_header = 2 if row.get("title") else 1
        lines.insert(after_header,
                     f"  Age: last moved {int(age // 86_400)}d ago{flag}")
    return lines


def _print_listing(args, rows, notes, empty_line, lines_of) -> int:
    """A request listing and the notes of the read behind it. `--json` keeps
    stdout a JSON array and sends every note to stderr (the `recall --json`
    precedent); the text form ends with the notes."""
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        for note in notes:
            print(note, file=sys.stderr)
        return 0
    if not rows:
        render.render_ledger_lines([empty_line])
    else:
        render.render_ledger_records([lines_of(row) for row in rows])
    for note in notes:
        print(note)
    return 0


def _ask_line(ask) -> str:
    """#1127: the bounded `Ask:` line for the inject surfaces, with a pointer
    to the full text when it was shortened."""
    short = requests.short_ask(ask)
    line = f"  Ask: {short}"
    if short != str(ask or "").strip():
        line += " (full text: daimon request inbox)"
    return line


def _ask_lines(record: dict) -> list[str]:
    """#1131: the inject surfaces' ask lines. A sender-set title leads on its
    own line and the bounded ask follows, because this is what an agent
    acts on and the title alone would hide the request."""
    lines = [_ask_line(record.get("ask"))]
    title = requests.headline(record) if record.get("title") else ""
    if title:
        lines.insert(0, f"  Title: {title}")
    return lines


def _card_header(record: dict, prefix: str) -> list[str]:
    """#1131: a list/inbox card's header line, plus the full ask on its own
    line when a title took the header's place. Without a title the header
    carries the ask exactly as before."""
    if record.get("title"):
        return [f"{prefix}{record['request_id']}  {requests.headline(record)}",
                f"  Ask: {record.get('ask', '')}"]
    return [f"{prefix}{record['request_id']}  {record.get('ask', '')}"]


def _inject_lines(record: dict) -> list[str]:
    """One delivered ask, compressed to what decides it. Deliberately
    thinner than `_inbox_lines`: this lands mid-session on the agent's
    context budget, not on a surface someone opened to read."""
    lines = [f"daimon request: {record['request_id']} from "
             f"{record.get('from_label') or '?'}"
             + (" (for a human)" if record.get("to_human") else "")
             # #961 slice 2: marked only for `info`, since `work` is the
             # default and the legacy reading — printing it on every line
             # would be noise on a surface built to be thin.
             + (" [info]" if record.get("kind") == "info" else "")
             + (" [blocking: the sender is waiting]"
                if record.get("blocking") else "")
             # #978 review round 1 (F3): without this, a fresh session gets
             # nudged mid-turn about an ask this project already answered
             # and redoes the work — same placement rule as the two markers
             # above, read from the folded record only.
             + (" [done claimed]" if record.get("done_pending") else "")]
    lines.extend(_ask_lines(record))
    lines.extend(_severity_lines(record))
    if record.get("why"):
        lines.append(f"  Why: {record['why']}")
    return lines


_INJECT_VERDICT_MARKS = {"needs-info": "?", "accepted": "✓",
                         "rejected": "×", "done": "✔"}


def _verdict_inject_lines(record: dict) -> list[str]:
    """One delivered verdict, compressed to what the sender acts on. Same
    posture as `_inject_lines`: this lands mid-session on the agent's context
    budget. The note is the recipient's answer to THIS project's own ask, so
    it is this project's mail rather than a foreign record being rendered.

    #961 slice 2: deliberately carries no `kind` marker. This is the sender
    reading the OUTCOME of a request it opened itself, and it already chose
    the kind at open time — the render surfaces that need the marker are the
    ones where a reader is deciding how much scrutiny an ask deserves, and
    that decision is already behind this one. Mirrors the same call made for
    `briefing.verdict_panel_lines`.

    #961 slice 3: DOES carry an agent-accept marker, on the same reasoning
    `briefing.verdict_panel_lines` uses — who accepted is new information
    the sender has not seen yet, unlike `kind`, which it already chose."""
    state = str(record.get("state") or "")
    mark = _INJECT_VERDICT_MARKS.get(state, "?")
    state_label = requests.verdict_state_label(record, state)
    lines = [f"daimon verdict: {mark} {state_label}  {record['request_id']} "
             f"(to {record.get('to') or '?'})"]
    lines.extend(_ask_lines(record))
    note = str(record.get("note") or "").strip()
    if note:
        lines.append(f"  Note: {note}")
    evidence = str(record.get("done_evidence") or "").strip()
    if record.get("done_evidence_withheld"):
        lines.append(f"  {requests.WITHHELD_CLAIM_LINE}")
    elif evidence:
        lines.append(f"  Done: {evidence}")
    reply_line = requests.latest_reply_line(record)
    if reply_line:
        lines.append(f"  {reply_line}")
    return lines


def _withdrawn_inject_lines(record: dict) -> list[str]:
    """#1346: one delivered withdrawal of an ask this project had accepted.
    The sender's reason is its own text, so it passes the same masking as every
    other lane (`_masked`) before it reaches here."""
    lines = [f"daimon withdrawn: {record['request_id']} from "
             f"{record.get('from_label') or '?'}"]
    lines.extend(_ask_lines(record))
    lines.append(f"  withdrawn by the sender: {record.get('note', '')}")
    return lines


def _owed_inject_lines(record: dict) -> list[str]:
    """#885: one delivered OWED ask — work this project accepted and has not
    closed. Same thinness as `_inject_lines`, different verb: the undecided
    lane points at `daimon request inbox` because the verbs that decide are
    human-only (D8), but `done` is the one either-channel move, so an agent
    reading this can actually close it."""
    lines = [f"daimon owed: {record['request_id']} to "
             f"{record.get('from_label') or '?'}"
             # #961 slice 2: same marker, same posture as `_inject_lines`.
             + (" [info]" if record.get("kind") == "info" else "")
             + (" [blocking: the sender is waiting]"
                if record.get("blocking") else "")]
    lines.extend(_ask_lines(record))
    lines.extend(_severity_lines(record))
    note = str(record.get("note") or "").strip()
    if note:
        lines.append(f"  Accepted with: {note}")
    return lines


def _cmd_request_inject(args) -> int:
    """Print the undecided asks this session has not been shown, or nothing.

    rc 0 ALWAYS. This sits on the user's per-prompt critical path, exactly
    like `recall-inject`, and a nudge is never worth blocking a prompt on —
    every failure below is silent by design.

    The stamp is written AFTER the render, the same ordering the brief's
    `surfaced` stamp uses: a crash between printing and stamping re-delivers
    next turn (a duplicate nudge) rather than recording a delivery that
    never reached anyone."""
    if not config.live_delivery_enabled():
        return 0
    session = str(getattr(args, "session", None) or "").strip()
    if not session:
        return 0
    _cli._note_usage("request-inject")
    try:
        project = _cli._resolve_project(args.project, refusal_ok=True)
        entry = requests.deliverable(session, project_dir=project)
        verdicts = requests.verdict_deliverable(session, project_dir=project)
        owed = requests.owed_deliverable(session, project_dir=project)
        withdrawn = requests.withdrawn_deliverable(session, project_dir=project)
        rows = entry["rows"]
        if (not rows and not verdicts["rows"] and not owed["rows"]
                and not withdrawn["rows"]):
            return 0
        # Judged before anything is rendered, so a judge that fails prints
        # nothing and stamps nothing. One call for the three lanes, over the
        # light snapshot of the bucket (never a full fold on this path).
        every = _masked(project, [*verdicts["rows"], *rows, *owed["rows"],
                                  *withdrawn["rows"]])
        shown_verdicts = every[:len(verdicts["rows"])]
        shown_rows = every[len(verdicts["rows"]):len(verdicts["rows"]) + len(rows)]
        shown_owed = every[len(verdicts["rows"]) + len(rows):
                           len(verdicts["rows"]) + len(rows)
                           + len(owed["rows"])]
        shown_withdrawn = every[len(every) - len(withdrawn["rows"]):]
        out = []
        for record in shown_verdicts:
            out.extend(_verdict_inject_lines(record))
        if verdicts["overflow"]:
            plural = "s" if verdicts["overflow"] != 1 else ""
            out.append(f"(+{verdicts['overflow']} more decided{plural}, "
                       "not shown here)")
        for record in shown_rows:
            out.extend(_inject_lines(record))
        # #800: name what the cap withheld, in the panel's own words. Without
        # it a fourth addressed ask is dropped and reads as an absence, which
        # is the one failure this feature cannot have.
        overflow = entry["overflow"]
        if overflow:
            plural = "s" if overflow != 1 else ""
            out.append(f"(+{overflow} more waiting{plural}, not shown here)")
        # The verbs that decide are human-only (D8); the line names the
        # surface that lists them rather than a verb the agent cannot run.
        # Only when there ARE undecided asks: a delivery carrying nothing but
        # verdicts has nothing awaiting a decision to point at.
        if rows:
            out.append("Undecided. Full records: `daimon request inbox`")
        for record in shown_owed:
            out.extend(_owed_inject_lines(record))
        if owed["overflow"]:
            out.append(f"(+{owed['overflow']} more owed, not shown here)")
        # `done` is the one either-channel state move (D8), so unlike the
        # undecided lane above this names a verb the agent can actually run.
        if owed["rows"]:
            out.append(requests.CLOSE_RULE_SHORT)
        for record in shown_withdrawn:
            out.extend(_withdrawn_inject_lines(record))
        if withdrawn["overflow"]:
            out.append(f"(+{withdrawn['overflow']} more withdrawn, not shown "
                       "here)")
        print("\n".join(out))
        for record in verdicts["rows"]:
            requests.stamp_verdict_delivered(
                record["request_id"], session, project_dir=project,
                reply_event_id=requests.unseen_reply_id(record, session))
        for record in rows:
            requests.stamp_delivered(record["request_id"], session,
                                     project_dir=project)
        for record in owed["rows"]:
            requests.stamp_owed_delivered(record["request_id"], session,
                                          project_dir=project)
        for record in withdrawn["rows"]:
            requests.stamp_withdrawn_delivered(record["request_id"], session,
                                               project_dir=project)
    except Exception:  # noqa: BLE001 — per-prompt path: never block a prompt
        return 0
    return 0


def _resolve_to(raw) -> str:
    """The recipient slug, from either spelling the user can type.

    `store.project_slug` munges every non-word char to '-', so a REAL slug
    always begins with one — and argparse reads a leading dash as an option,
    which makes `--to <slug>` unusable for exactly the values that exist
    (`--to=<slug>` still works, and the help says so). Accepting the project
    DIRECTORY is the spelling that survives a bare space: the transform is
    idempotent, so a slug passed here comes back unchanged and a path comes
    back as its slug.
    """
    return scope.segment(str(raw or "").strip()) or ""


def _is_bare_word(raw) -> bool:
    """A value that could be the short name `daimon projects` prints: no path
    separator and no leading dash (a leading dash is a slug's signature)."""
    text = str(raw or "").strip()
    return bool(text) and not text.startswith("-") and not any(
        sep in text for sep in ("/", "\\"))


@_cli.guarded(writes=True)
def _cmd_request_open(args) -> int:
    project = _cli._resolve_project(args.project)
    _cli.require_ledger(project, "requests.jsonl")
    snap = _snap(project)
    to = _resolve_to(args.to)
    known = {b["slug"] for b in store.list_buckets()}
    names: set = set()
    if to not in known and _is_bare_word(args.to):
        # #1118: the short name is what `daimon projects` shows. The lookup
        # goes through projects_rows so a tenant-scoped home sees only its own
        # bucket, and it feeds `--to` on `open` ONLY, never write routing
        # (scar 0071). Only names and slugs are printed (scar 0055).
        value = str(args.to).strip()
        rows = [r for r in _cli.projects_rows(args.project) if r["name"]]
        hits = sorted(r["slug"] for r in rows if r["name"] == value)
        if len(hits) > 1:
            _cli._note_usage("request:open:ambiguous-to")
            print(f"{value!r} names {len(hits)} buckets: "
                  f"{', '.join(hits)}; pass the full slug")
            return 1
        if hits:
            to = hits[0]
            print(f"resolved {value!r} -> {to}", file=sys.stderr)
        else:
            names = {r["name"] for r in rows}
    if not requests.recipient_in_scope(to, store.bucket_of(project) or ""):
        # Tenant-scoped home: the recipient is outside this caller's scope.
        # Refused before the unknown-bucket suggestions below, which would
        # otherwise list other tenants' buckets.
        _cli._note_usage("request:open:refused")
        print(f"request not recorded: {config.TENANT_SCOPE_REFUSAL}")
        return 1
    if to not in known and not args.anyway:
        # D4: an unknown slug is not a typo the ledger can absorb silently —
        # such a record renders "never surfaced" forever and never decays,
        # so the refusal names the shape before the write, not after.
        _cli._note_usage("request:open:unknown-to")
        print(f"no daimon bucket named {to!r} — no session has started or "
              "written in that project on this machine")
        near = difflib.get_close_matches(
            to, sorted(known | names), n=_SUGGESTIONS)
        if near:
            print(f"  did you mean: {', '.join(near)}")
        print("  or re-run with --anyway to record the ask regardless")
        return 1
    try:
        q_id = requests.open_request(
            to=to, ask=args.ask, why=args.why, channel=_request_channel(args),
            blocking=bool(args.blocking), to_human=bool(args.to_human),
            evidence=args.evidence or "", supersedes=args.supersedes or "",
            kind=args.kind, title=args.title or "",
            severity=args.severity, severity_reason=args.severity_reason or "",
            project_dir=project)
    except requests.RequestError as exc:
        _cli._note_usage("request:open:refused")
        print(_refusal_message("request not recorded", exc))
        return 1
    _cli._note_usage("request:open:agent"
                     if getattr(args, "by", None) == "agent"
                     else "request:open")
    if to not in known:
        render.render_ledger_lines(
            [f"warning: {to} has no bucket on this machine yet, so this ask "
             "is not surfaced anywhere until a session starts or writes in "
             "that project; it stays in `daimon request list` meanwhile"])
    record = requests.sent_record(q_id, project_dir=project)
    render.render_ledger_lines(
        _request_lines(_masked(project, [record], snap=snap)[0],
                       project_dir=project) if record else
        [f"request {q_id} recorded"])
    # #1424: advisory only, after the ask is written; the ask's own output and
    # exit code are unchanged. The rule lives in recipient_hint so a future
    # open verb on another surface calls the same function.
    try:
        found = recipient_hint.hint(to, store.bucket_of(project) or "")
        if found:
            render.render_ledger_lines(recipient_hint.note_lines(found))
    except Exception:  # noqa: BLE001
        # The ask is already written. A hint is advisory, so a failure in it
        # must not become `guarded`'s exit 2 after a durable write. The only
        # trace is a local usage.log counter, the CLI's one diagnostic line.
        _cli._note_usage("request:open:hint-error")
    return 0


@_cli.guarded(writes=True)
def _cmd_request_revise(args) -> int:
    project = _cli._resolve_project(args.project)
    _cli.require_ledger(project, "requests.jsonl")
    snap = _snap(project)
    try:
        event_id = requests.revise(
            args.request_id, channel=_request_channel(args),
            ask=args.ask, why=args.why, evidence=args.evidence,
            title=args.title, project_dir=project)
    except requests.RequestError as exc:
        _cli._note_usage("request:revise:refused")
        print(_refusal_message("request not revised", exc))
        return 1
    _cli._note_usage("request:revise")
    # #857: `revise()` above read the record through _require, and this is a
    # SECOND read, through the same sender join (#1299). A writer between the two makes it None, and rendering a
    # card from None dies inside render_state rather than saying anything.
    # Both sibling paths already handle this; only revise did not.
    #
    # The revision itself landed before the record went, so the line reports
    # that. Saying nothing, or failing, would describe the wrong half of what
    # happened.
    record = requests.sent_record(args.request_id, project_dir=project)
    if record is None:
        render.render_ledger_lines(
            [f"{args.request_id}: revision recorded in this project's ledger",
             "  the record is not readable from this bucket right now — the "
             "revision is on the ledger and renders with the request"])
        _say_event(event_id)
        return 0
    render.render_ledger_lines(_request_lines(
        _masked(project, [record], snap=snap)[0], project_dir=project))
    _say_effect(args.request_id, event_id, project, record)
    return 0


@_cli.guarded(writes=True)
def _cmd_request_withdraw(args) -> int:
    project = _cli._resolve_project(args.project)
    _cli.require_ledger(project, "requests.jsonl")
    snap = _snap(project)
    try:
        event_id = requests.withdraw(
            args.request_id, reason=args.reason,
            channel=_request_channel(args), project_dir=project)
    except requests.RequestError as exc:
        _cli._note_usage("request:withdraw:refused")
        print(_refusal_message("request not withdrawn", exc))
        return 1
    _cli._note_usage("request:withdraw")
    record = requests.sent_record(args.request_id, project_dir=project)
    if record is None:
        render.render_ledger_lines(
            [f"{args.request_id}: withdrawal recorded in this project's "
             "ledger"])
        _say_event(event_id)
        return 0
    render.render_ledger_lines(_request_lines(
        _masked(project, [record], snap=snap)[0], project_dir=project))
    _say_effect(args.request_id, event_id, project, record)
    return 0


@_cli.guarded(writes=True)
def _cmd_request_severity(args) -> int:
    project = _cli._resolve_project(args.project)
    _cli.require_ledger(project, "requests.jsonl")
    snap = _snap(project)
    try:
        event_id = requests.set_severity(
            args.request_id, args.level, reason=args.reason or "",
            channel=_request_channel(args), project_dir=project)
    except requests.RequestError as exc:
        _cli._note_usage("request:severity:refused")
        print(_refusal_message("request severity refused", exc))
        return 1
    _cli._note_usage("request:severity")
    record = requests.sent_record(args.request_id, project_dir=project)
    if record is None:
        render.render_ledger_lines(
            [f"{args.request_id}: severity recorded in this project's "
             "ledger"])
        _say_event(event_id)
        return 0
    render.render_ledger_lines(_request_lines(
        _masked(project, [record], snap=snap)[0], project_dir=project))
    _say_effect(args.request_id, event_id, project, record)
    return 0


@_cli.guarded(writes=True)
def _cmd_request_verdict(args) -> int:
    project, rc = _cli._slug_route(args)
    if rc:
        return rc
    _cli.require_ledger(project, "requests.jsonl")
    snap = _snap(project)
    verb = args.request_cmd
    try:
        channel = _request_channel(args, human_only=True)
        event_id = getattr(requests, _VERDICT_CALLS[verb])(
            args.request_id, channel=channel, note=args.note or "",
            project_dir=project, expected_version=args.expected_version)
    except requests.RequestError as exc:
        _cli._note_usage(f"request:{verb}:refused")
        print(_refusal_message(f"request {verb} refused", exc))
        return 1
    _cli._note_usage(f"request:{verb}")
    _report(args.request_id, project, verb, snap, event_id)
    return 0


def _say_effect(request_id: str, event_id: str, project, record=None) -> None:
    """Print the one line naming what the row just written did (#1333). The
    words come from the fold's effect for that row (`requests.effect_line`);
    nothing here compares states or looks at a verb name."""
    line = requests.written_effect_line(request_id, event_id,
                                        project_dir=project, record=record)
    if line:
        render.render_ledger_lines([line])
    _say_event(event_id)


def _say_event(event_id: str) -> None:
    """The id of the row a write verb just wrote. For a row that moves the
    record (open, revise, accept, reject, needs-info, done, reply, withdraw)
    it is the record's `updated_event_id` on `request list`/`inbox --json`.
    Suppress and severity are attention rows: they never move the record, so
    their id is on the ledger row and in the record's `row_effects` only."""
    render.render_ledger_lines([f"  event: {event_id}"])


def _written_json(request_id: str, event: str, event_id: str,
                  open_children=()) -> None:
    """`--json` for a write verb: the request, the event kind and the id of
    the row written (and, for `done`, the steps still open under it), and
    nothing else (no card to parse around)."""
    out = {"request_id": request_id, "event": event, "event_id": event_id}
    if open_children:
        out["open_children"] = open_children
    print(json.dumps(out, ensure_ascii=False))


def _report(request_id: str, project, verb: str, snap, event_id: str) -> None:
    """Print the answered record, or say plainly that this bucket cannot see
    it. A recipient's answer to a foreign ask is written here and pairs with
    its origin only at the read-time join (PR 2).

    #978 review round 2 (B2): the LOCAL per-bucket fold (`requests.get`)
    misses on the ORDINARY cross-bucket path, not only the truly-orphaned
    one — a recipient answering a foreign ask has no local `opened` row for
    it by construction, so `get()` returning None there was never "the
    record is not resolvable yet", it was "this fold cannot see it". Before
    printing the fallback line, `recipient_join` (the composer `request
    inbox` reads through) gets a second look; a hit renders through
    `_inbox_lines`, the recipient-facing card shape, since this bucket is
    answering someone else's ask rather than reading its own `to`. Only a
    request neither fold can resolve at all (a foreign id whose origin
    bucket is itself unreadable or gone) still prints the plain line below."""
    record = requests.get(request_id, project_dir=project)
    if record is not None:
        render.render_ledger_lines(_request_lines(
            _masked(project, [record], snap=snap)[0], project_dir=project))
        _say_effect(request_id, event_id, project, record)
        return
    record = requests.recipient_join(project_dir=project).get(request_id)
    if record is not None:
        render.render_ledger_lines(_inbox_lines(
            _masked(project, [record], snap=snap)[0], project_dir=project))
        _say_effect(request_id, event_id, project, record)
        return
    render.render_ledger_lines(
        [f"{request_id}: {verb} recorded in this project's ledger",
         "  no matching request in this bucket — an answer to another "
         "project's ask joins its origin at read time, and until then "
         "it renders nowhere"])
    _say_event(event_id)


@_cli.guarded(writes=True)
def _cmd_request_done(args) -> int:
    project = _cli._resolve_project(args.project)
    _cli.require_ledger(project, "requests.jsonl")
    snap = _snap(project)
    try:
        event_id = requests.done(
            args.request_id, channel=_request_channel(args),
            evidence=args.evidence, project_dir=project,
            expected_version=args.expected_version)
    except requests.RequestError as exc:
        _cli._note_usage("request:done:refused")
        print(_refusal_message("request done refused", exc))
        return 1
    _cli._note_usage("request:done")
    # Steps opened under this request that are still open: said, never a
    # reason to refuse (an agent's open must not be able to block a close).
    children = view.open_children(project, args.request_id)
    if args.json:
        _written_json(args.request_id, "done", event_id,
                      loops.children_json(children))
        return 0
    # #1333: the line that says whether this closed it (a held claim still
    # waits on a person, #978) is the fold's word for the row just written,
    # printed by `_report` on the local AND the cross-bucket path alike. It
    # used to be a second, hand-built read of `done_pending` here.
    _report(args.request_id, project, "done", snap, event_id)
    if children:
        render.render_ledger_lines(
            loops.children_warning(args.request_id, children))
    return 0


@_cli.guarded(writes=True)
def _cmd_request_reply(args) -> int:
    # #1117: routed like `done` (`_resolve_project`), NOT the human-only
    # verdict verbs' `_slug_route`. No `--slug`.
    project = _cli._resolve_project(args.project)
    _cli.require_ledger(project, "requests.jsonl")
    snap = _snap(project)
    try:
        event_id = requests.reply(
            args.request_id, args.note, args.evidence,
            channel=_request_channel(args), project_dir=project)
    except requests.RequestError as exc:
        _cli._note_usage("request:reply:refused")
        print(_refusal_message("request reply refused", exc))
        return 1
    _cli._note_usage("request:reply")
    if args.json:
        _written_json(args.request_id, "replied", event_id)
        return 0
    _report(args.request_id, project, "reply", snap, event_id)
    return 0


@_cli.guarded
def _cmd_request_list(args) -> int:
    project = _cli._resolve_project(args.project)
    got = requests.listed(project, min_severity=args.min_severity)
    _cli._note_usage("request:list")
    # #1281: liveness is derived here, on read, from one clock reading shared
    # by every row, so the rows of a listing agree on what "now" is. The three
    # keys are additions; every existing field keeps its value and shape.
    now = clock.now_ns()
    rows = [{**row, **requests.liveness(row, now)}
            for row in _masked(project, got.rows)]
    return _print_listing(args, rows, got.notes,
                          "no requests for this project",
                          lambda row: _list_lines(row, project, now))


def register(sub, fmt) -> None:
    """Register the `request` parser family on the top-level subparsers."""
    p_request = sub.add_parser(
        "request",
        help="ask another project for something, and answer what it asks "
             "(#694)",
        epilog="Examples:\n"
               "  daimon request open --to ~/code/api "
               "--ask 'publish the 0.32 schema' "
               "--why 'the client cannot ship without it' --by agent\n"
               "  daimon request list\n"
               "  daimon request accept q-9c24d7\n",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    request_sub = p_request.add_subparsers(dest="request_cmd", required=True)
    request_sub.add_parser = functools.partial(
        request_sub.add_parser, formatter_class=fmt)

    def _common(parser):
        parser.add_argument(
            "--project",
            help="project directory (default: DAIMON_PROJECT_DIR, then cwd)")

    rq_open = request_sub.add_parser(
        "open", help="open a request addressed to another project's slug")
    rq_open.add_argument(
        "--to", required=True, metavar="PROJECT",
        help="recipient project directory, or its slug written as "
             "--to=<slug> (a slug starts with '-', which a bare --to would "
             "read as an option); `daimon projects` lists both")
    rq_open.add_argument("--ask", required=True,
                         help="what you are asking that project to do "
                              "(refused when it is too long to be shown "
                              "whole to a person signing it)")
    rq_open.add_argument("--why", required=True,
                         help="why it matters; the recipient reads this first")
    rq_open.add_argument(
        "--title",
        help="optional headline of a few words (80 characters at most) that "
             "leads wherever the request is listed; the ask stays the full "
             "text")
    rq_open.add_argument(
        "--to-human", action="store_true",
        help="the ask is for that project's human, not its agent")
    rq_open.add_argument(
        "--kind", choices=sorted(requests.KINDS), default=requests.DEFAULT_KIND,
        help="approval requirement: work (default) waits on a person, info "
             "is answerable from the recipient's own artifacts; only a "
             "human channel may open one as info")
    rq_open.add_argument(
        "--blocking", action="store_true",
        help="mark the sender as blocked on it; a flag on the record, never "
             "a claim on the recipient's time")
    rq_open.add_argument(
        "--severity", choices=requests.SEVERITIES,
        default=requests.DEFAULT_SEVERITY,
        help="how much the outcome matters to you, which is not --blocking "
             "(whether you are stalled): the recipient's lists sort by it. "
             "Any level but the default needs --severity-reason")
    rq_open.add_argument(
        "--severity-reason", metavar="REASON",
        help=f"one line, {requests.SEVERITY_REASON_CHARS} characters at "
             "most (refused past that, never cut), shown with the level; "
             "required with every level but the default")
    rq_open.add_argument(
        "--evidence",
        help="optional source backing the ask; recorded, never resolved")
    rq_open.add_argument(
        "--supersedes", metavar="REQUEST_ID",
        help="the earlier q-… this ask replaces; the lineage renders always")
    rq_open.add_argument(
        "--anyway", action="store_true",
        help="record the ask even when the recipient slug has no bucket yet; "
             "it is surfaced there once a session starts or writes in that "
             "project")
    rq_open.add_argument("--by", choices=["agent"], default=None,
                         help="declare yourself an agent; omit it only from "
                              "an interactive terminal, which is the human path")
    _common(rq_open)
    rq_open.set_defaults(func=_cli._cmd_request_open)

    rq_revise = request_sub.add_parser(
        "revise", help="answer a needs-info or sharpen an open ask; capped "
                       f"at {requests.MAX_REVISIONS} revisions per record")
    rq_revise.add_argument("request_id", help="exact q-… id")
    rq_revise.add_argument("--ask", help="replacement ask (same size rule as --ask)")
    rq_revise.add_argument("--why", help="replacement rationale")
    rq_revise.add_argument("--evidence", help="replacement source")
    rq_revise.add_argument(
        "--title", help="replacement title; --title '' removes it, and "
                        "leaving it out keeps the current one")
    rq_revise.add_argument("--by", choices=["agent"], default=None,
                           help="declare yourself an agent; omit it only from "
                                "an interactive terminal")
    _common(rq_revise)
    rq_revise.set_defaults(func=_cli._cmd_request_revise)

    rq_withdraw = request_sub.add_parser(
        "withdraw", help="take back a request this project sent; an agent "
                         "may, because it is the sender's own ask and not a "
                         "verdict. Final for that record: open a new one "
                         "with --supersedes")
    rq_withdraw.add_argument("request_id", help="exact q-… id")
    rq_withdraw.add_argument(
        "--reason", required=True,
        help="why the ask no longer stands; the recipient reads it")
    rq_withdraw.add_argument(
        "--by", choices=["agent"], default=None,
        help="declare yourself an agent; omit it only from an interactive "
             "terminal")
    _common(rq_withdraw)
    rq_withdraw.set_defaults(func=_cli._cmd_request_withdraw)

    rq_severity = request_sub.add_parser(
        "severity", help="change how much a request you sent matters to you; "
                         "an agent may. It moves no state and re-sends "
                         "nothing: the new level shows on the recipient's "
                         "next brief, inbox and decide. It is not --blocking")
    rq_severity.add_argument("request_id", help="exact q-… id")
    rq_severity.add_argument(
        "level", choices=requests.SEVERITIES,
        help="the new level; the default level clears a raised one")
    rq_severity.add_argument(
        "--reason", metavar="REASON",
        help=f"one line, {requests.SEVERITY_REASON_CHARS} characters at "
             "most, shown with the level; required with every level but the "
             "default")
    rq_severity.add_argument(
        "--by", choices=["agent"], default=None,
        help="declare yourself an agent; omit it only from an interactive "
             "terminal")
    _common(rq_severity)
    rq_severity.set_defaults(func=_cli._cmd_request_severity)

    # #961 slice 3: `accept` is the one verdict verb with a non-categorical
    # `--by agent` story — permitted for an addressed `info` ask still open
    # or needs-info, refused (naming the human command) for `work`. Every
    # other verb stays categorically human-only, so only `accept`'s help
    # text differs from the shared one below.
    _BY_AGENT_HELP = {
        "accept": (
            "declare yourself an agent; permitted only for an addressed "
            "ask (`info` or `work`) an active ruling of this project covers "
            "for its sender; otherwise it needs `daimon request accept` "
            "from a human channel"),
    }
    _BY_AGENT_HELP_DEFAULT = (
        "declare yourself an agent; the call then refuses, because this "
        "verb requires a human channel")
    for verb, blurb in (
            ("accept", "accept an addressed request; a human decision, or "
                       "an agent under a ruling that covers its sender"),
            ("reject", "reject it with a reason; rejection is final for that "
                       "record, and the sender can open a new one citing it"),
            ("needs-info", "ask the sender for more before deciding"),
            ("suppress", "drop it out of the briefing panel; it stays in "
                         "`request list`, and any later verdict reverses it")):
        parser = request_sub.add_parser(verb, help=blurb)
        parser.add_argument("request_id", help="exact q-… id")
        parser.add_argument("--note", help="kept on the record")
        parser.add_argument("--expected-version", metavar="EVENT_ID",
                            help=_EXPECTED_VERSION_HELP)
        parser.add_argument(
            "--by", choices=["agent"], default=None,
            help=_BY_AGENT_HELP.get(verb, _BY_AGENT_HELP_DEFAULT))
        _common(parser)
        parser.add_argument("--slug", metavar="SLUG", help=_cli.SLUG_ROUTE_HELP)
        parser.set_defaults(func=_cli._cmd_request_verdict)

    rq_done = request_sub.add_parser(
        "done", help="report the ask as satisfied; an agent claim renders as "
                     "claimed-and-unverified until the byte-check",
        description=requests.CLOSE_RULE_HELP)
    rq_done.add_argument("request_id", help="exact q-… id")
    rq_done.add_argument("--evidence", required=True,
                         help="what settles it; a verbatim quote from an "
                              "agent is byte-checked at session end")
    rq_done.add_argument("--expected-version", metavar="EVENT_ID",
                         help=_EXPECTED_VERSION_HELP)
    rq_done.add_argument("--by", choices=["agent"], default=None,
                         help="declare yourself an agent; omit it only from "
                              "an interactive terminal")
    rq_done.add_argument("--json", action="store_true",
                         help="print {request_id, event, event_id} instead "
                              "of the card")
    _common(rq_done)
    rq_done.set_defaults(func=_cli._cmd_request_done)

    rq_reply = request_sub.add_parser(
        "reply", help="send the sender a progress note on a request you "
                      "accepted; it moves no state, and the request stays "
                      "owed until `done`")
    rq_reply.add_argument("request_id", help="exact q-… id")
    rq_reply.add_argument("--note", required=True,
                          help="the update the sender reads; 2000 characters")
    rq_reply.add_argument("--evidence",
                          help="optional pointer to what backs the update")
    rq_reply.add_argument("--by", choices=["agent"], default=None,
                          help="declare yourself an agent; omit it only from "
                               "an interactive terminal. An agent reply "
                               "reaches the sender labeled unverified")
    rq_reply.add_argument("--json", action="store_true",
                          help="print {request_id, event, event_id} instead "
                               "of the card")
    _common(rq_reply)
    rq_reply.set_defaults(func=_cli._cmd_request_reply)

    rq_list = request_sub.add_parser(
        "list", help="list this project's requests, undecided first")
    rq_list.add_argument("--json", action="store_true",
                         help="machine-readable output")
    rq_list.add_argument(
        "--min-severity", choices=requests.SEVERITIES, default=None,
        help="only requests at this severity or a more severe one")
    _common(rq_list)
    rq_list.set_defaults(func=_cli._cmd_request_list)

    rq_inbox = request_sub.add_parser(
        "inbox", help="requests addressed TO this project, from every "
                      "sender, undecided first")
    rq_inbox.add_argument("--json", action="store_true",
                          help="machine-readable output")
    rq_inbox.add_argument(
        "--min-severity", choices=requests.SEVERITIES, default=None,
        help="only requests at this severity or a more severe one")
    _common(rq_inbox)
    rq_inbox.set_defaults(func=_cli._cmd_request_inbox)

    rq_peer = request_sub.add_parser(
        "peer", help="read what other people's machines sent this person "
                     "(reported through the transport, not proven)")
    peer_sub = rq_peer.add_subparsers(dest="peer_cmd", required=True)
    peer_sub.add_parser = functools.partial(
        peer_sub.add_parser, formatter_class=fmt)
    pr_list = peer_sub.add_parser(
        "list", help="the messages taken and held, grouped by request; "
                     "titles are printed to a person at a terminal only")
    pr_list.add_argument("--json", action="store_true",
                         help="structure and counts only, no sender text")
    pr_list.set_defaults(func=_cli._cmd_request_peer_list)
    pr_show = peer_sub.add_parser(
        "show", help="one message in full: its text is printed to a person "
                     "at a terminal only")
    pr_show.add_argument(
        "ref", help="an envelope id, or <org>/<requester>/<request id> (the "
             "short <requester>/<request id> works when one org holds it)")
    pr_show.set_defaults(func=_cli._cmd_request_peer_show)

    rq_epoch = request_sub.add_parser(
        "admission-epoch",
        help="print the peer admission epoch (read-only)")
    rq_epoch.add_argument("--json", action="store_true",
                          help="print {admission_epoch} instead of the bare "
                               "value")
    rq_epoch.set_defaults(func=_cli._cmd_request_admission_epoch)
