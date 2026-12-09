"""Item lifecycle verbs — `resolve`, `forget`, `reverify`, `loops`, `decide`.

Shared helpers that remain in the package `__init__` are reached through the
module object (`_cli.<name>`) so the `cli.<name>` seam tests and hosts patch
keeps working on moved code.
"""

import argparse
import datetime
import json
import sys
import textwrap
import time

import daimon_briefing.cli as _cli

from .. import (
    amendments,
    anchor,
    briefing,
    carry,
    config,
    display,
    effects_commit,
    forget,
    jsonl,
    loops,
    normalize,
    pending,
    refutations,
    render,
    requests,
    schema,
    store,
    trust,
    view,
)
from ..effects import Effects
from ..surfaces import PHASES, Writer
from . import _observe
from ._ledger import refuse_teammate_pair


def _human_cli_channel(verb: str, *, agent_path: bool = False) -> str | None:
    """Return the observed human channel, or refuse an unattended write."""
    channel = _observe.channel()
    if channel is None:
        _cli._note_usage(f"{verb}:noninteractive")
        recovery = (
            "pass --by agent --evidence \"<verbatim transcript quote>\""
            if agent_path else "run it from a terminal"
        )
        print(
            f"{verb} is a human verdict and requires an interactive terminal; "
            f"{recovery}"
        )
        return None
    return channel


def _withheld_reason(withheld) -> str:
    """`quarantine tr-…` / `forgotten`: the marker without its brackets."""
    return display.withheld_marker(withheld)[len("[withheld: "):-1]


@_cli.guarded(writes=True)
def _cmd_resolve(args) -> int:
    """Append a resolution event for ONE checkpoint item (#102). Exact id
    first; else a fuzzy query that must match uniquely — an ambiguous bind
    is refused with candidates listed, because a wrong bind silently
    suppresses a live memory (the false-merge lesson, #13).

    `--dry-run` runs this SAME bind and stops right before the event write
    (#304) — the matcher a preview would use is otherwise inherently
    different from the one doing the write (recall: FTS5 over history
    across checkpoints; resolve: carry._same_item over this checkpoint
    only), and a preview that disagrees with the writer is worse than none.
    Ambiguous/no-match refusals return before this point either way, so
    their output is identical with or without the flag.

    #480 slice 2 — the agent write path: `--by agent --evidence "<quote>"`
    appends a `resolving-candidate` event, `source="agent"`, instead of the
    human path's immediate `resolved`/`source="cli"`. Evidence is mandatory
    with `--by agent` (mirrors #103 reverify's evidence gate on the reopen
    side) — a call without it is refused before any checkpoint I/O, nothing
    written, logged as `resolve:no-evidence` (extends #303). `--evidence`
    without `--by agent` is rejected too: it is not a `--note` synonym on
    the human path. The bind (exact id, unique fuzzy match, ambiguous/
    no-match refusal, --dry-run) is identical on both paths — only what gets
    written at the end differs. `resolving-candidate` is deliberately NOT
    'resolved': store.is_resolved/_tie_rank exempt it exactly as they exempt
    #14's supersede-candidate, so an agent's claim never withholds the item
    on its own (the #13 false-merge lesson) until slice 3's serializer
    verifies the quote or a human confirms.

    The bind goes through `view.match` and nothing else: a forgotten id is not
    a target on any channel, a quarantined exact id binds on a human channel
    only (no echo, no stored text), a closed one is refused on every channel,
    and a visible hit beside a withheld one is ambiguous, never a guess. The
    event row carries no item text (the id is the reference)."""
    by_agent = getattr(args, "by", None) == "agent"
    raw_evidence = getattr(args, "evidence", None)
    if raw_evidence is not None and not by_agent:
        print("--evidence requires --by agent — the human path vouches by "
              "calling resolve directly, no evidence needed")
        return 1
    evidence = (raw_evidence or "").strip()
    if by_agent and not evidence:
        # Same #303 stance as the ambiguous/no-match refusals below: a
        # refused attempt must leave its own trace, so "no agent ever tried"
        # and "an agent tried and was refused for lacking evidence" stay
        # distinguishable in `daimon stats`.
        _cli._note_usage("resolve:no-evidence")
        print("--by agent requires --evidence \"<verbatim transcript quote>\" "
              "— refused, nothing written")
        return 1
    if not by_agent and store.is_tombstone_status(args.status):
        # #1138: a `forgotten:` status is a tombstone, and only `forget`
        # writes one AND scrubs the value. Free-form here it would hide the
        # item while leaving the value on disk.
        print("a forgotten: status is a tombstone and only `daimon forget` "
              "writes one (it also removes the value) — refused, nothing "
              "written")
        return 1
    if by_agent:
        event_source = "agent"
    else:
        human_channel = _human_cli_channel("resolve", agent_path=True)
        if human_channel is None:
            return 1
        event_source = human_channel
    project = _cli._resolve_project(args.project)
    dry_run = getattr(args, "dry_run", False)
    if not dry_run:
        # R3.10 #12: a ledger that cannot be read must not answer "no match"
        # or take a verdict it cannot fold. A dry run writes nothing.
        _cli.require_ledger(project, "events.jsonl")
    found = view.match(project, args.target)
    target = found.sole
    bound = None                       # the quarantined exact id a person binds
    if target is None and found.exact is not None:
        if found.exact.reason == "closed":
            _cli._note_usage("resolve:withheld")
            print(f"error: {found.exact.item_id} is withheld (trust ledger "
                  "unreadable); daimon trust repair", file=sys.stderr)
            return 2
        if refuse_teammate_pair("resolve", found.exact,
                                str(found.exact.item_id)):
            return 2
        if by_agent:
            _cli._note_usage("resolve:withheld")
            print(f"error: {found.exact.item_id} is withheld "
                  f"({_withheld_reason(found.exact)}); a person must judge a "
                  "value an agent cannot see", file=sys.stderr)
            return 2
        bound = found.exact
    elif target is None:
        # #303: a refused attempt must leave its own trace, otherwise
        # "no agent ever tried resolve" and "an agent tried and was
        # refused" are indistinguishable in `daimon stats`, and the two
        # have opposite fixes (teaching vs UX).
        _cli._note_usage("resolve:no-match"
                         if not (found.hits or found.withheld)
                         else "resolve:ambiguous")
        if (not (found.hits or found.withheld)
                and view.open(project, live=False).checkpoint is None):
            print("no checkpoint for this project yet, nothing to resolve")
            return 1
        rows = [display.Candidate(h.item["id"], h.field.key,
                                  str(h.item.get("text") or ""))
                for h in found.hits]
        for line in display.candidate_lines(
                rows, query=args.target, closed=found.closed,
                hidden=found.withheld,
                pointer="resolve by exact id: daimon resolve <id>; "
                        "daimon loops lists the open items"):
            print(line)
        if found.closed:
            print("the trust ledger cannot be read, so no item can be "
                  "judged; daimon trust repair")
        return 1
    # #480 slice 2: the agent path writes a candidate status, credited to
    # source="agent" — NOT args.status/"cli". Human writes carry the observed
    # "cli-tty" source; legacy "cli" rows remain human when folded.
    effective_status = "resolving-candidate" if by_agent else args.status
    if bound is not None:
        item_id = str(bound.item_id)
        shown = (f"{item_id} [{bound.kind}] "
                 f"{display.withheld_marker(bound)}")
    else:
        assert target is not None      # the branches above returned otherwise
        item_id = str(target.item["id"])
        shown = f"{item_id}: {display.one_line(target.item.get('text'))}"
    if dry_run:
        # A distinct tag, not "resolve": nothing was written, so folding this
        # into the success counter would inflate it with attempts that never
        # touched the ledger — corrupting the exact refusal-rate signal #303
        # exists to expose. Not silent either: the tag still shows up in
        # `daimon stats` usage counts, just apart from resolve/resolve:*.
        _cli._note_usage("resolve:dry-run")
        render.render_lifecycle_lines(
            [f"would resolve {shown} [{effective_status}]"])
        return 0
    event_id = store.write_event(
        item_id, effective_status,
        note=(evidence if by_agent else (args.note or "")),
        source=event_source,
        project_dir=project, writer=Writer.HUMAN)
    if not event_id:
        print("event not written (daimon disabled or project unknown)")
        return 1
    _cli._note_usage("resolve:agent" if by_agent else "resolve")
    children = view.open_children(project, item_id)
    if args.json:
        out = {"item_id": item_id, "status": effective_status,
               "event_id": event_id}
        if children:
            out["open_children"] = loops.children_json(children)
        print(json.dumps(out, ensure_ascii=False))
        return 0
    if by_agent:
        render.render_lifecycle_lines(
            [f"claim recorded {shown} "
             "— pending verification at session end"])
    else:
        render.render_lifecycle_lines([f"resolved {shown} [{args.status}]"])
    render.render_lifecycle_lines([f"  event: {event_id}"])
    if children:
        render.render_lifecycle_lines(loops.children_warning(item_id, children))
    return 0

def _unreached_line(u) -> str:
    """One line for a surface forget could not vouch for (D10.5): which
    ledger, why, and the cure. The human channel names the file."""
    stem = u.name.removesuffix(".jsonl")
    if u.name == "armed-check manifest":
        # a forgotten ruling's check leaves the disk by re-deriving the
        # manifest; when that fails the body is still armed
        return ("armed-check manifest could not be updated; a forgotten "
                "ruling's check may still be armed on this host; run: "
                "daimon check sync")
    if not u.name.endswith((".jsonl", ".quarantined-lines")):
        # a surface that is not a ledger (a cache, a log, the live checkpoint)
        shown = f" ({u.detail})" if u.detail else ""
        return (f"{u.name} could not be reached{shown}; the value may still "
                "be in it; fix the cause, then run: daimon forget --resume")
    if u.name.endswith(".quarantined-lines"):
        return (f"{u.name} holds {u.torn or 'a'} line(s) forget cannot read "
                f"({u.state.value}); review that file by hand")
    if u.state is jsonl.Health.DEGRADED and u.torn:
        return (f"{u.name} has {u.torn} torn line(s) that forget cannot "
                f"read; run: daimon ledger repair {stem}, which moves them "
                f"to {stem}.quarantined-lines and re-scrubs by key; a value "
                "fused into a torn row needs manual review of that sidecar")
    if u.state in (jsonl.Health.OK, jsonl.Health.DEGRADED):
        return (f"{u.name} could not be rewritten; the value may still be "
                "in it")
    shown = f" ({u.detail})" if u.detail else ""
    hint = display.ledger_hint(u.name, u.state.value, u.detail, u.unscannable)
    return f"{u.name} is {u.state.value}{shown}; {hint}"


def _published_lines(published) -> list:
    return [f"warning: forget not published to the team ({why}); fix that "
            f"file ({path}), then run: daimon forget --republish"
            for path, why in published.failed]


def _cmd_forget_republish(args) -> int:
    """`forget --republish` (D10.5): publish every standing local tombstone
    the own team sidecar is missing, the cure for a failed publish. No heal
    does this on its own."""
    project = _cli._resolve_project(args.project)
    # The keys come from the events ledger. Unproven, its forgotten fold is
    # empty, and "republished 0" would be a claim about a ledger nobody read.
    _cli.require_ledger(project, "events.jsonl")
    if not config.team_enabled():
        print("no team is enabled; nothing to republish")
        return 0
    if getattr(args, "dry_run", False):
        keys = store.forgotten_content_keys(project)
        print(f"would publish up to {len(keys)} standing tombstone(s) the "
              "team sidecar is missing; nothing was written")
        return 0
    published = store.republish_tombstones(project_dir=project)
    lines = [f"republished {len(published.keys)} tombstone(s) to the team "
             "sidecar"] + _published_lines(published)
    render.render_lifecycle_lines(lines)
    return 4 if published.failed else 0


def forget_phases() -> tuple:
    """The phases a resume can run, in the order they run."""
    return tuple(p for p in PHASES if p != "tombstone")


def _cmd_forget_resume(args) -> int:
    """`forget --resume`: finish every phase for every standing tombstone of
    this project. A forget that could not reach a surface, one that stopped
    after its first write, and every forget made before the key row existed
    all leave a tombstone with work behind it, and this is the one verb that
    does it. Idempotent: a surface already clean is reached again at no cost.

    A standing tombstone with no key row gets one (the old shape was an id row
    alone), and the receipt counts them in one line: from then on only
    `daimon unforget` lifts the forget, a reopen on the id no longer does.
    Human only, because that last step makes a liftable forget stricter and
    the run may remove an ACTIVE ruling, which asks first like forget does."""
    if _human_cli_channel("forget --resume") is None:
        return 1
    project = _cli._resolve_project(args.project)
    events_path = store._events_path(store._resolved(project))
    if events_path is not None:
        jsonl.require_writable(events_path, Writer.HUMAN)
    only = getattr(args, "only", None)
    dry_run = getattr(args, "dry_run", False)
    if only == "publish":
        return _cmd_forget_republish(args)
    standing = store.project_standing(project)
    if not standing:
        print("no standing forget in this project; nothing to finish")
        return 0
    phases = {"publish", "value", "id", "wholesale", "derived"}
    if only:
        phases = {only}
    legacy = [k for k, held in standing.items()
              if held.ids and not held.key_refs]
    doomed: tuple = ()
    if "value" in phases:
        doomed = tuple(refutations.active_rulings_reached(
            set(standing),
            item_ids={i for held in standing.values() for i in held.ids},
            project_dir=project))
    if dry_run:
        # A real preview: nothing runs, no row is written, nobody is asked.
        lines = [f"would finish {len(standing)} standing forget(s); nothing "
                 "was written"]
        if only is None and legacy:
            lines.append(f"would write the key row for {len(legacy)} "
                         "standing tombstone(s)")
        lines.append("phases that would run: " + ", ".join(
            p for p in forget_phases() if p in phases))
        if doomed:
            lines.append("would remove ACTIVE ruling(s): " + ", ".join(doomed))
        render.render_lifecycle_lines(lines)
        return 0
    from .ledger_cmd import _approve_rulings
    if doomed:
        refusal = _approve_rulings(list(doomed))
        if refusal:
            print(refusal)
            return 1
    unreached: dict = {}
    upgraded = 0
    for key, held in standing.items():
        # the key-row upgrade is a tombstone-phase write: `--only` skips it
        if only is None and held.ids and not held.key_refs:
            wrote = forget.write_tombstones(
                forget.Target(key, held.ids[0], held.ids, project,
                              source=_observe.event_source()))
            if wrote.reached:
                upgraded += 1
            else:
                unreached.setdefault("tombstone key row", forget.Unreached(
                    "tombstone key row", jsonl.Health.OK, 0, True,
                    "could not be written"))
    totals: dict = {}
    published_failed = 0
    ledger_fns = {p.step.fn for p in forget.STEPS if p.ledger}
    steps = {p.step.fn: p.step for p in forget.STEPS}
    reached_all: dict = {}
    for key, held in store.project_standing(project).items():
        ids = tuple(held.ids)
        outcome = forget.run(
            forget.Target(key, ids[0] if ids else "", ids, project,
                          source=_observe.event_source()),
            phases=phases, approve_rulings=lambda _rulings: "")
        for item in outcome.done:
            fn = item.step.fn
            totals[fn] = totals.get(fn, 0) + item.n
            reached_all[fn] = reached_all.get(fn, True) and item.reached
            if item.step.phase == "publish":
                published_failed += len(getattr(item.result, "failed", ()))
                continue
            for u in item.unreached:
                unreached.setdefault(u.name, u)
    lines = []
    if upgraded:
        lines.append(
            f"wrote the key row for {upgraded} standing tombstone(s); from "
            "now only `daimon unforget` lifts them, a reopen on the id no "
            "longer does")
    rows = sum(n for fn, n in totals.items() if fn in ledger_fns)
    lines.append(f"finished {len(standing)} standing forget(s): {rows} "
                 "record(s) removed or redacted in the ledgers")
    for fn, step in steps.items():
        if step.done and fn in totals and reached_all.get(fn):
            lines.append(step.done.format(n=totals[fn]))
    for u in unreached.values():
        lines.append(
            f"unreached: {_unreached_line(u)}" if u.plaintext else
            f"note: {_unreached_line(u)}; it holds no plaintext, so this "
            "does not block forget")
    failing = [u for u in unreached.values() if u.plaintext]
    if published_failed:
        lines.append(f"warning: {published_failed} team sidecar(s) could not "
                     "be written; fix them, then run this again")
    if failing or published_failed:
        lines.append(
            "forget scrubbed everything it could read; "
            f"{len(failing) + published_failed} surface(s) were not reached "
            "(exit 4)")
    _cli._note_usage("forget:resume")
    render.render_lifecycle_lines(lines)
    return 4 if (failing or published_failed) else 0


def _approve_forget(rulings: list) -> str:
    """The #693 gate forget holds: it takes no --by and asks no confirmation,
    so without this it is an agent path that un-renders a human-ratified
    standing constraint. A human at a terminal may say y (deletion stays the
    user's call, #421); a non-interactive caller is pointed at the human.
    Returns "" to proceed, else the refusal."""
    if not _observe.attended():
        return ("refused: this would remove ACTIVE ruling(s) "
                + ", ".join(rulings)
                + " — a human decision. Run it from a terminal, or ask the "
                "user; `daimon ruling retire` records the verdict instead.")
    # Deleting what renders is strictly more power than rewriting it, and
    # rewriting confirms.
    render.render_lifecycle_lines(
        ["WARNING — this removes ACTIVE ruling(s): " + ", ".join(rulings)])
    answer = input("Remove? [y/N]: ").strip().casefold()
    return "" if answer in ("y", "yes") else "not removed"


@_cli.guarded(writes=True)
def _cmd_forget(args) -> int:
    """Deliberate item removal (#321): append a tombstone event whose status
    carries a content HASH, never the text — removal means the content leaves
    the audit trail too — then rewrite the live checkpoint without the value.
    Tombstone first (#418): the rewrite's _drop_forgotten reads the ledger, so
    the key must land before the write scrubs sibling ids of the same value.
    Binding is _cmd_resolve's never-guess contract verbatim: exact id
    first, else a fuzzy query that must match exactly one item. The tombstone
    rides the resolutions fold, so withhold, carry suppression, and the
    recall index deletion all inherit it with no new plumbing. The rewritten
    checkpoint re-mints its receipt, so the post-removal state is signed."""
    only = getattr(args, "only", None)
    if only and not (getattr(args, "resume", False)
                     or getattr(args, "republish", False)):
        print("error: --only goes with --resume", file=sys.stderr)
        return 2
    if getattr(args, "resume", False):
        if args.target:
            print("error: --resume takes no target; it finishes the forgets "
                  "already recorded", file=sys.stderr)
            return 2
        return _cmd_forget_resume(args)
    if getattr(args, "republish", False):
        # the publish phase of a resume, kept as its own flag for one release
        if args.target:
            print("error: --republish takes no target; it publishes the "
                  "forgets already recorded", file=sys.stderr)
            return 2
        return _cmd_forget_republish(args)
    if not args.target:
        print("error: forget needs a target (an item id or a query), or "
              "--republish", file=sys.stderr)
        return 2
    project = _cli._resolve_project(args.project)
    checkpoint = store.read_latest_body(project_dir=project, route=store.Route.OWN,
                                        admit=store.Admit.ANY)
    # #578: the refutation ledger is a second plaintext store, so a value can
    # live there with no checkpoint at all. Bailing on a missing checkpoint
    # would leave that value permanently unreachable.
    # Every plaintext value the record has EVER carried, not only the folded
    # ones: a revision rewrites fields, so the forgotten value can sit in an
    # earlier row that nothing renders. #698: the field walk is the module's
    # OWN declaration (plaintext_values, scalars only — a shared anchor or
    # evidence token must never become a by-value target), never a hand-read
    # `subject`. One entry per record, so a record whose old and new values
    # both match is one hit; `text` stays the latest subject for display.
    ledger_texts: dict[str, list[str]] = {}
    ledger_display: dict[str, str] = {}
    for row in refutations.events(project_dir=project):
        ref_id = str(row.get("refutation_id") or "")
        if not ref_id:
            continue
        for value in refutations.plaintext_values(row):
            ledger_texts.setdefault(ref_id, [])
            if value not in ledger_texts[ref_id]:
                ledger_texts[ref_id].append(value)
        subject = str(row.get("subject") or "")
        if subject:
            ledger_display[ref_id] = subject
    # #693: the ledger holds BOTH polarities; every forget surface (pool
    # label, dry-run, gate, receipt) names a ruling as a ruling. Snapshot
    # taken BEFORE any deletion.
    ledger_meta = {
        rid: (rec.get("polarity") or "refutation", rec.get("state"))
        for rid, rec in refutations.records(project_dir=project).items()}
    ledger = [
        (None, ledger_meta.get(ref_id, ("refutation", None))[0],
         {"id": ref_id,
          "text": ledger_display.get(ref_id, texts[0]),
          "_texts": texts})
        for ref_id, texts in ledger_texts.items()
    ]
    # #691: the amendment ledger is another plaintext store — evidence quotes
    # and human notes. Same every-row posture as the refutation subjects
    # above: a value can sit in any historical row of a record. The field
    # walk is the module's OWN declaration (plaintext_values), never a
    # hand-copied tuple, and `text` is the FIRST value (evidence before
    # note) — the content hash downstream must never key on a note when the
    # user named the evidence. `_target` carries the amended item's id so
    # the fuzzy branch can drop amendment hits that merely orbit an item
    # the query already matched.
    amend_texts: dict[str, list[str]] = {}
    amend_targets: dict[str, str] = {}
    for row in amendments.events(project_dir=project):
        # events() admits only rows whose amendment_id matched the id shape,
        # so the key is present and non-empty by contract.
        a_id = str(row["amendment_id"])
        target_id = str(row.get("item_id") or "")
        if target_id:
            amend_targets.setdefault(a_id, target_id)
        for value in amendments.plaintext_values(row):
            amend_texts.setdefault(a_id, [])
            if value not in amend_texts[a_id]:
                amend_texts[a_id].append(value)
    amend_pool = [
        (None, "amendment", {"id": a_id, "text": texts[0], "_texts": texts,
                             "_target": amend_targets.get(a_id, "")})
        for a_id, texts in amend_texts.items()
    ]
    # #694: the request ledger is the fifth plaintext store — an ask, its
    # rationale, a verdict note, a completion quote. Same every-row posture
    # as the two pools above (a revision rewrites `ask`, so the forgotten
    # wording can sit in a row nothing renders), and the field walk is again
    # the module's OWN declaration. No `_target`: a request names a PROJECT,
    # never a checkpoint item, so there is no orbiting-hit class to drop.
    request_texts: dict[str, list[str]] = {}
    for row in requests.events(project_dir=project):
        # events() admits only rows whose request_id matched the id shape.
        q_id = str(row["request_id"])
        for value in requests.plaintext_values(row):
            request_texts.setdefault(q_id, [])
            if value not in request_texts[q_id]:
                request_texts[q_id].append(value)
    request_pool = [
        (None, "request", {"id": q_id, "text": texts[0], "_texts": texts})
        for q_id, texts in request_texts.items()
    ]
    # A loop opened mid-session and not yet written into a checkpoint is a
    # surface too: reachable by id, as by value, before any serialize.
    pending = view.pending_loops(project, checkpoint)
    if (not isinstance(checkpoint, dict) and not ledger and not amend_pool
            and not request_pool and not pending):
        print("no checkpoint for this project yet — nothing to forget")
        return 1
    # Every surface this project holds, not just the live checkpoint (#419
    # scope): a value that had been superseded still sits in prev-N and in its
    # session file, and resolving only against `latest` made forget answer "no
    # item matches" about plaintext that was demonstrably on disk.
    seen_ids: set[str] = set()
    items = []
    for _path, section, key, item in store.items_for_project(project):
        if item["id"] in seen_ids:
            continue          # one item, several surfaces — not several items
        seen_ids.add(item["id"])
        items.append((section, key, item))
    for item in pending:
        if item["id"] not in seen_ids:
            seen_ids.add(item["id"])
            items.append(("working_context", "open_questions", item))
    # Refutation ids and checkpoint `recent_decisions` ids SHARE the namespace
    # `r-<12 hex>`, so an exact-id lookup can legitimately hit both surfaces.
    # forget's never-guess contract decides it: an ambiguous id is refused, not
    # resolved by preferring a store.
    candidates = items + ledger + amend_pool + request_pool
    # What the reader may see of each candidate is judged ONCE, before any
    # deletion, by the view's light snapshot (forgotten set, quarantines,
    # closed). `human` is the observed channel: a quarantined target is a
    # person's call, a closed one is not (the deletion promise outranks the
    # outage, H6).
    snap = view.judge(store.project_bucket(project)).snap
    human = _observe.attended()
    exact = [it for _, _, it in candidates if it["id"] == args.target]
    target = exact[0] if len(exact) == 1 else None
    verdict = None              # the Withheld a bound exact id carries
    shown_kind = ""
    if target is not None:
        bound_row = next((s_, k_, it_, None) for s_, k_, it_ in candidates
                         if it_ is target)
        cand = view.label(project, bound_row, snap)
        verdict, shown_kind = cand.verdict, cand.label
        # A teammate's pair: the human exemption below exists for the owner of
        # a quarantine, so this is refused on every channel (H8).
        if refuse_teammate_pair("forget", verdict, args.target):
            return 2
        if verdict is not None and verdict.reason == "quarantine" and not human:
            _cli._note_usage("forget:withheld")
            print(f"error: {args.target} is withheld "
                  f"({_withheld_reason(verdict)}); a person must judge a "
                  "value an agent cannot see", file=sys.stderr)
            return 2
        if verdict is not None and verdict.reason == "forgotten":
            # a tombstoned id is never a target and never named, on any
            # channel: it reads as no match
            target = None
            exact = []
    if target is None:
        # `_generic_terms` is a DOCUMENT-FREQUENCY statistic over texts "of one
        # kind" (carry.py's own wording): terms shared by >= _GENERIC_DF of them
        # are that kind's boilerplate and are subtracted from the matcher.
        # Counting the checkpoint and the ledger together mixes two corpora, so
        # recording refutations inflated the frequency until the query's own
        # terms read as generic — and `forget "<text>"` stopped reaching a
        # checkpoint item it had deleted a moment earlier, reporting "no item
        # matches" about plaintext on disk. Each store is counted on its own
        # and each candidate matched against its own store's vocabulary.
        def _texts_of(it):
            return it.get("_texts") or [str(it.get("text") or "")]

        # #698 review: document frequency is per CANDIDATE, never per field.
        # A record's subject/verdict/scope restate each other by construction,
        # so counting them as separate documents lets one record push its own
        # terms over the generic threshold and hide itself from its exact
        # subject. One concatenated document per candidate keeps the statistic
        # meaning what carry.py says it means: terms shared by >= k ITEMS.
        pools = [(pool, carry._generic_terms(
            [" ".join(_texts_of(it)) for _, _, it in pool]))
            for pool in (items, ledger, amend_pool, request_pool)]
        query_key = normalize.content_key(args.target)

        def _matched_value(it, generic):
            # The value the QUERY named. The exact canonical match is a rail
            # the GENERIC FILTER can never subtract, no matter how common the
            # value's terms have become (#698 review) — the never-guess
            # ambiguity gate below may still refuse it when several values
            # match. The fuzzy fallback matches each value against the
            # candidate's own store vocabulary.
            for t in _texts_of(it):
                if normalize.content_key(t) == query_key:
                    return t
            for t in _texts_of(it):
                if carry._same_item(args.target, t, generic):
                    return t
            return None

        # Hits carry the value they matched IN the tuple — a side table keyed
        # on object identity would silently degrade to display text if a
        # refactor ever copied a candidate dict (#698 review).
        if len(exact) > 1:
            hits = [(s, k, it, None) for s, k, it in candidates
                    if it["id"] == args.target]
        else:
            hits = [(s, k, it, value)
                    for pool, generic in pools
                    for s, k, it in pool
                    for value in [_matched_value(it, generic)]
                    if value is not None]
        # #691: an amendment's evidence is by construction ABOUT its item, so
        # a query matching the item routinely fuzzy-matches the amendment too
        # — a false-ambiguity surface, not a real second value. When an item
        # hit exists, amendment hits that merely target one of the hit items
        # are dropped: forgetting the item removes its amendments anyway
        # (forget_item_id below), so nothing becomes unreachable.
        item_hit_ids = {it["id"] for _, k, it, _ in hits
                        if k not in ("refutation", "ruling", "amendment",
                                     "request")}
        if item_hit_ids:
            hits = [(s, k, it, m) for s, k, it, m in hits
                    if not (k == "amendment"
                            and it.get("_target") in item_hit_ids)]
        # What each hit is to the reader: a forgotten one is absent (named and
        # counted nowhere), a quarantined or closed one is counted, only a
        # visible one is printed and only a visible, sole value is bound.
        judged = [(h, view.label(project, h, snap)) for h in hits]
        judged = [(h, c) for h, c in judged
                  if c.verdict is None or c.verdict.reason != "forgotten"]
        hits = [h for h, _c in judged]
        # Ambiguity is about distinct MATCHED values, not hit count and never
        # the display text. The same sentence carried by sibling ids, held on
        # several surfaces, or held in both the checkpoint and the refutation
        # ledger is one thing to forget; #418 already splices sibling ids from
        # a single key. But two records matched on DIFFERENT values behind one
        # shared display subject are two things — collapsing them over the
        # display text silently under-deleted (#698 review). Only genuinely
        # different matched values leave the user a choice, and there
        # never-guess still refuses. A withheld hit beside a visible one is a
        # second thing too: binding the visible one would guess about a value
        # the reader cannot see.
        distinct = {normalize.content_key(
            m if m is not None else str(it.get("text") or ""))
            for _, _, it, m in hits}
        if len(distinct) == 1 and all(c.verdict is None for _h, c in judged):
            _, _, target, matched = hits[0]
            # #691: a record can hold several values (evidence, note,
            # historical rows). The tombstone must key on the value the QUERY
            # named, never on an arbitrary field — rebind `text` to the
            # matched value before the hash below derives from it.
            if matched is not None and matched != target.get("text"):
                target = dict(target, text=matched)
        else:
            _cli._note_usage("forget:no-match" if not hits else "forget:ambiguous")
            # A never-guess refusal is only useful if the user can make the
            # choice: when the matched value differs from the display text,
            # show it, or two candidates separated by their verdicts render
            # as identical lines (#698 review). Visible rows only; the
            # withheld ones are one count (never the pools, never a name).
            for line in display.candidate_lines(
                    [c for _h, c in judged], query=args.target,
                    closed=snap.closed,
                    pointer="forget by exact id: daimon forget <id>"):
                print(line)
            if snap.closed:
                print("the trust ledger cannot be read, so no item can be "
                      "judged; daimon trust repair")
            return 1
    if getattr(args, "dry_run", False):
        _cli._note_usage("forget:dry-run")
        # #698 review: forget is irreversible and this preview is the only
        # pre-deletion check. The deleters reach EVERY record whose any
        # declared field folds to the value's key — including list fields the
        # selector deliberately never offers — so the preview enumerates that
        # reach non-destructively instead of naming only the selected target.
        value_key = normalize.content_key(str(target.get("text") or ""))
        # The checkpoint splice takes every item holding the value, whatever
        # its id — and amendments die with their item BY ID, carrying prose
        # that is not the forgotten value, so both must be previewed too
        # (#698 review). Same computation as the destructive path below,
        # against the in-memory checkpoint, writing nothing — INCLUDING the
        # seed: a target superseded out of the live checkpoint (or ledger-
        # only) never appears in the walk, but its own id still reaches the
        # amendments keyed on it.
        spliced = {str(target["id"] or "")}
        if isinstance(checkpoint, dict):
            for section, key in schema.ITEM_LISTS:
                for i in (checkpoint.get(section) or {}).get(key) or []:
                    if isinstance(i, dict) and (
                            i.get("id") == target["id"]
                            or normalize.content_key(i.get("text") or "")
                            == value_key):
                        spliced.add(str(i.get("id") or ""))
        spliced.discard("")
        ref_reach = sorted({str(row.get("refutation_id") or "")
                            for row in refutations.events(project_dir=project)
                            if value_key in refutations.row_content_keys(row)})
        amend_reach = sorted({
            str(row.get("amendment_id") or "")
            for row in amendments.events(project_dir=project)
            if value_key in amendments.row_content_keys(row)
            or str(row.get("item_id") or "") in spliced})
        request_reach = sorted({
            str(row.get("request_id") or "")
            for row in requests.events(project_dir=project)
            if value_key in requests.row_content_keys(row)})
        if verdict is not None:
            preview = [f"would forget {target['id']} [{shown_kind}] "
                       f"{display.withheld_marker(verdict)}"]
        else:
            preview = [f"would forget {target['id']}: "
                       f"{display.one_line(target.get('text'))}"]
        active_rulings = refutations.active_rulings_reached(
            {value_key}, item_ids={str(target["id"])}, project_dir=project)
        if active_rulings:
            preview.append("WARNING — this removes ACTIVE ruling(s): "
                           + ", ".join(active_rulings))
        sibling_ids = sorted(spliced - {str(target["id"])})
        if sibling_ids:
            preview.append("also removed — checkpoint siblings holding the "
                           "value: " + ", ".join(sibling_ids))
        also = [rid for rid in ref_reach + amend_reach + request_reach
                if rid and rid != target["id"]]
        if also:
            preview.append("also removed — ledger records reached by value "
                           "or by doomed item id: " + ", ".join(also))
        quarantines = trust.redact_content_key(value_key, project_dir=project,
                                               dry_run=True)
        if quarantines:
            preview.append(
                f"would redact prose in {len(quarantines)} quarantine(s) "
                f"({', '.join(quarantines)}); records kept, the quarantine "
                "still withholds")
        render.render_lifecycle_lines(preview)
        return 0
    # D10.5 / R2.9: ONE explicit preflight on events.jsonl, before anything is
    # asked or written. The tombstone is the record that makes the deletion
    # real everywhere else (the write gate, the recall index, the team), so a
    # forget that cannot record it is refused outright (exit 2, nothing
    # touched) instead of scrubbing surfaces and then failing to say so. A
    # dry run above wrote nothing and needs no proven ledger.
    events_path = store._events_path(store._resolved(project))
    if events_path is not None:
        jsonl.require_writable(events_path, Writer.HUMAN)
    # #402: key the tombstone on the CANONICAL value (normalize.content_key),
    # not the raw bytes — so a later re-extraction of the same claim (different
    # case, invisible chars, a look-alike glyph) folds to the same key and is
    # suppressed at capture. Still a hash, never the text: removal means the
    # content leaves the audit trail too (#321).
    content_hash = normalize.content_key(target.get("text") or "")
    sid = str((checkpoint or {}).get("session_id") or "")
    # A checkpoint-bearing project still needs its session id to rewrite. A
    # ledger-only value has no checkpoint to rewrite, so the missing id is not
    # an error there.
    if isinstance(checkpoint, dict) and not sid:
        print("checkpoint has no session_id — cannot rewrite")
        return 1
    # Every id that held the value, from every surface the project holds, is
    # read BEFORE any scrub: afterwards there is nothing left to find, and the
    # id-keyed ledgers (relations, amendments) need all of them (#418, #691).
    ids = forget.siblings(project, content_hash, str(target["id"]))
    # The registry runs every step in phase order: the tombstone first (#418:
    # write_checkpoint's forget gate consults the ledger, so the key must land
    # before the rewrite), then the team publish, the value-keyed scrubs, the
    # id-keyed ones, the wholesale purges and the derived caches. One that
    # fails or raises is reported and never stops the ones after it.
    outcome = forget.run(forget.Target(
        content_hash, str(target["id"]), ids, project,
        str(target.get("text") or ""),
        checkpoint if isinstance(checkpoint, dict) else None, sid,
        args.reason or "", source=_observe.event_source()),
        approve_rulings=_approve_forget)
    if outcome.refusal:
        print(outcome.refusal)
        return 1
    if outcome.refused:
        print("tombstone event not written (project unknown or ledger unwritable)")
        return 1
    _cli._note_usage("forget")
    return _forget_report(outcome, target, content_hash, checkpoint,
                          ledger_meta)


@_cli.guarded(writes=True)
def _cmd_unforget(args) -> int:
    """Lift a forget on this machine (human only). Binds by the exact id the
    forget receipt printed and lifts the forget on EVERY ref that carries its
    key, in one append; it restores nothing, because the value was removed from
    every surface. It proves the lift or exits 4: the value counts as lifted
    only when no other project, no teammate's published row and no ledger it
    could not prove still withholds it. The published row stays: a published
    tombstone has no retraction."""
    # The gate comes first and looks at nothing: an unknown id, a forgotten one
    # and a dry run all meet the same refusal on an agent channel, so the verb
    # cannot be used to ask whether an id was forgotten.
    if _human_cli_channel("unforget") is None:
        return 1
    project = _cli._resolve_project(args.project)
    events_path = store._events_path(store._resolved(project))
    if events_path is not None:
        jsonl.require_writable(events_path, Writer.HUMAN)
    # The view's snapshot must be buildable before a person lifts anything: a
    # lift is judged against what the view withholds, never against a guess.
    view.judge(store.project_bucket(project))
    key = forget.key_of(project, args.target)
    if not key:
        print("no forgotten item with that id in this project")
        return 1
    if key not in store.project_standing(project):
        # nothing in this project withholds it any more; the verdict still
        # proves the rest, so a retry after an exit 4 cannot turn green
        # without the cause being fixed
        return _lift_verdict(key, 0, wrote=False,
                             held=key in view.machine_sets()[0])
    dry_run = getattr(args, "dry_run", False)
    lifted = forget.lift(project, key, reason=args.reason or "",
                         source=_observe.event_source(), dry_run=dry_run)
    if dry_run:
        print(f"would lift {len(lifted.refs)} ref(s) on this machine; "
              "nothing was written")
        return 0
    if not lifted.written:
        print("lift not written (daimon disabled or ledger unwritable)")
        return 1
    _cli._note_usage("unforget")
    return _lift_verdict(key, len(lifted.refs), wrote=True,
                         held=key in view.machine_sets()[0])


def _lift_verdict(key: str, n: int, *, wrote: bool, held: bool) -> int:
    """Say what the lift did and prove it. Exit 0 only when the key is absent
    from the machine-wide set (`held` False) and no ledger was left unproven;
    otherwise exit 4 with the CLASS of what still withholds it, never a project
    or an author. Every exit 0 of the verb passes through here."""
    unproven = bool(store.forgotten_incomplete()
                    or store.foreign_tombstones().unproven)
    lines = []
    if wrote:
        lines.append(f"lifted the forget on this machine: {n} ref(s) written")
        lines.append("nothing was restored: the value was removed from every "
                     "surface, so only a new capture can bring it back")
    else:
        lines.append("already lifted here: nothing in this project "
                     "withholds that value")
    reasons = []
    if held:
        # the machine-wide set is the local projects' keys plus what teammates
        # published, so a key held by no local project is a teammate's
        if key in store.all_forgotten_content_keys():
            reasons.append("still withheld by another project on this machine")
        else:
            reasons.append("withheld by a teammate's published row; they "
                           "lift it")
    if unproven:
        reasons.append("a ledger could not be proven; run daimon status")
    lines.append("the row your teammates already folded stays: a published "
                 "tombstone has no retraction")
    lines.extend(f"not fully lifted: {why}" for why in reasons)
    render.render_lifecycle_lines(lines)
    return 4 if reasons else 0


def _removed(outcome, *fns) -> list:
    """The ids the named steps removed, sorted and de-duplicated."""
    got: set = set()
    for fn in fns:
        item = outcome.get(fn)
        if item is not None:
            got.update(str(r) for r in item.removed)
    return sorted(got)


def _forget_report(outcome, target, content_hash, checkpoint,
                   ledger_meta) -> int:
    """What a forget did, one line per thing, and the exit code: 0 when every
    surface was reached, 4 when something that holds plaintext was not."""
    forgotten_refutations = _removed(outcome, "refutations.forget_content_key")
    forgotten_relations = _removed(outcome, "relations.forget_item_id")
    forgotten_amendments = _removed(outcome, "amendments.forget_content_key",
                                    "amendments.forget_item_id")
    forgotten_requests = _removed(outcome, "requests.forget_content_key")
    redacted_quarantines = _removed(outcome, "trust.redact_content_key")
    team_scrubbed = _removed(outcome, "store.scrub_team_copies")
    events = outcome.get("store.scrub_event_fields")
    events_scrubbed = events.n if events else 0
    lines = outcome.get("ledger_repair.forget_quarantined_lines")
    purged_lines = lines.n if lines else 0
    kept_lines = lines.kept if lines else 0
    surfaces = []
    if isinstance(checkpoint, dict):
        surfaces.append("the live checkpoint")
    if forgotten_refutations:
        gone_rulings = [r for r in forgotten_refutations
                        if ledger_meta.get(r, ("refutation", None))[0]
                        == "ruling"]
        gone_refuts = [r for r in forgotten_refutations
                       if r not in gone_rulings]
        if gone_refuts:
            surfaces.append(f"{len(gone_refuts)} refutation(s) "
                            f"({', '.join(gone_refuts)})")
        if gone_rulings:
            surfaces.append(f"{len(gone_rulings)} ruling(s) "
                            f"({', '.join(gone_rulings)})")
    if forgotten_relations:
        surfaces.append(f"{len(forgotten_relations)} relation(s) "
                        f"({', '.join(forgotten_relations)})")
    if forgotten_amendments:
        surfaces.append(f"{len(forgotten_amendments)} amendment(s) "
                        f"({', '.join(forgotten_amendments)})")
    if forgotten_requests:
        surfaces.append(f"{len(forgotten_requests)} request(s) "
                        f"({', '.join(forgotten_requests)})")
    report = [f"forgot {target['id']} (content hash {content_hash}) — "
              f"removed from {' and '.join(surfaces) or 'no store'}; "
              "tombstone recorded"]
    if team_scrubbed:
        report.append(
            f"scrubbed {len(team_scrubbed)} own team-mirror cop(y/ies) — "
            "run `daimon team sync` to publish; teammates' copies and "
            "upstream git history remain until tombstone propagation")
    if events_scrubbed:
        report.append(f"redacted {events_scrubbed} event-ledger field(s) "
                      "carrying the value (rows kept, field replaced)")
    if redacted_quarantines:
        report.append(f"redacted prose in {len(redacted_quarantines)} "
                      f"quarantine(s) ({', '.join(redacted_quarantines)}); "
                      "records kept, the quarantine still withholds")
    if purged_lines or kept_lines:
        report.append(
            f"purged {purged_lines} quarantined line(s) carrying "
            f"the value; kept {kept_lines} unrelated one(s)")
    # A count line for every wholesale step that reached its store, even at
    # zero: a silent zero is how a deleter and a writer that disagree about a
    # directory stay invisible. The scope note rides in the registry's text.
    for item in outcome.done:
        if item.step.done and item.reached:
            report.append(item.step.done.format(n=item.n))
    # D10.5: what forget could not vouch for. A surface that holds plaintext
    # and was not reached makes the exit 4 ("scrubbed, with unreached
    # surfaces"); one that holds none is only noted. A failed team publish
    # keeps its own line, with the cure, from the publish itself.
    published = outcome.get("store.publish_tombstone")
    for item in outcome.done:
        if item.step.phase == "publish":
            continue
        for u in item.unreached:
            report.append(
                f"unreached: {_unreached_line(u)}" if u.plaintext else
                f"note: {_unreached_line(u)}; it holds no plaintext, so this "
                "does not block forget")
    if published is not None:
        report.extend(_published_lines(published.result))
    failing = [u for item in outcome.done if item.step.phase != "publish"
               for u in item.unreached if u.plaintext]
    failed_publishes = (len(published.result.failed)
                        if published is not None else 0)
    if failing or failed_publishes:
        report.append(
            f"forget scrubbed everything it could read; "
            f"{len(failing) + failed_publishes} surface(s) were not "
            "reached (exit 4)")
    render.render_lifecycle_lines(report)
    return 4 if (failing or failed_publishes) else 0

def _is_supersede_candidate(item_id: str, project) -> bool:
    """True when the item's LATEST lifecycle event is a serializer-authored
    supersede-candidate — an unconfirmed machine SUGGESTION (#14) that has
    never withheld anything. This is the one reopen target that needs no
    evidence: rejecting a guess is not vouching for a claim (#111). The
    source gate mirrors `_emit_supersede_candidates` — only the serializer
    ever writes candidates, so a human verdict already latest reads as
    not-a-candidate and keeps the evidence gate. Fails closed: a broken
    events fold means 'not a candidate', so the evidence gate still applies."""
    try:
        prior = store.resolutions(project_dir=project).get(item_id)
    except Exception:
        return False
    if not isinstance(prior, dict):
        return False
    status = str(prior.get("status") or "").lower()
    source = str(prior.get("source") or "")
    return status.startswith("supersede-candidate") and source == "serializer"

@_cli.guarded(writes=True)
def _cmd_reverify(args) -> int:
    """Evidence-gated reopen (#103): re-stamping a resolved item without
    evidence would mark an unchecked claim verified — the one thing this
    tool must never do to its own audit trail. Reopen is allowed only when
    the original anchor still checks out live (the code proved itself) or
    the caller supplies --evidence (a human vouches for it); otherwise the
    refusal appends nothing. Exact id only — no fuzzy match, because
    reopening is a deliberate act; find ids via `daimon status --suppressed`.

    #111 exception: when the target is an unconfirmed supersede CANDIDATE
    (a machine guess that has never withheld anything), reopen is allowed
    with no evidence — rejecting a suggestion is not vouching for a claim.
    The reopened event is a human verdict, so re-detection stays silent."""
    human_channel = _human_cli_channel("reverify")
    if human_channel is None:
        return 1
    project = _cli._resolve_project(args.project)
    # R3.10 #12: a ledger that cannot be read must not answer "no item found".
    _cli.require_ledger(project, "events.jsonl")
    found = view.match(project, args.target, how="id")
    evidence = args.evidence or ""
    bound = None                       # the quarantined id a person binds
    item = None
    if found.exact is not None:
        if found.exact.reason == "closed":
            _cli._note_usage("reverify:withheld")
            print(f"error: {found.exact.item_id} is withheld (trust ledger "
                  "unreadable); daimon trust repair", file=sys.stderr)
            return 2
        if refuse_teammate_pair("reverify", found.exact,
                                str(found.exact.item_id)):
            return 2
        bound = found.exact
        # no anchor shortcut and no candidate shortcut: the value is not
        # readable here, so only a person's evidence vouches for it
        if not evidence:
            print("re-stamping without evidence would mark an unchecked "
                  "claim verified; supply --evidence")
            return 1
        note = f"evidence: {evidence}"
        item_id = str(bound.item_id)
        shown = f"{item_id} [{bound.kind}] {display.withheld_marker(bound)}"
    else:
        found_item = found.sole
        if found_item is None:
            if (not found.withheld
                    and view.open(project, live=False).checkpoint is None):
                print("no checkpoint for this project yet, nothing to "
                      "reverify")
                return 1
            print(f"no item found with id {args.target!r}")
            return 1
        item = found_item.item
        item_id = str(item["id"])
        shown = f"{item_id}: {display.one_line(item.get('text'))}"
        a = item.get("anchored_to")
        if isinstance(a, dict) and anchor.check(a, project) == "live":
            note = "reverified: anchor live"
            if evidence:
                note += "; " + evidence
        elif evidence:
            note = f"evidence: {evidence}"
        elif _is_supersede_candidate(item_id, project):
            # #111: the target is an unconfirmed machine SUGGESTION, never a
            # withheld/suppressed item, so rejecting a guess needs no proof. The
            # reopened event below is a human verdict, so the human-speaks-once
            # gate (#14) silences re-detection of this candidate permanently.
            note = "candidate rejected"
        else:
            print("re-stamping without evidence would mark an unchecked claim "
                  "verified; supply --evidence, or fix the anchored code "
                  "and retry")
            return 1
    ok = store.append_event(item_id, "reopened", note=note,
                            source=human_channel, project_dir=project,
                            writer=Writer.HUMAN)
    if not ok:
        print("event not written (daimon disabled or project unknown)")
        return 1
    # A typed baseline for this verb. Without it reverify's count is
    # structurally zero, and a zero that measures missing instrumentation
    # cannot be compared against a UI channel's count later.
    _cli._note_usage("reverify")
    render.render_lifecycle_lines([f"reopened {shown}"])
    return 0

@effects_commit.committing
def _cmd_loops(args, fx) -> int:
    """`daimon loops` (#480 slice 1): list open, briefable loop items with
    ids for this project — the read-only counterpart to the id handles
    briefing._line now renders inline (an agent, or a human, needs something
    to pass to `daimon resolve`).

    Reuses the SAME item walk `_cmd_resolve` builds (schema.ITEM_LISTS over
    the latest checkpoint) and the SAME preparation the briefing runs
    (briefing.prepare_view: the view's withheld and closed items, then the stamps)
    — the resolved/live split must stay in exactly one place, or this listing
    could show an item the briefing itself would withhold (an agent would
    then "resolve" a ghost).

    Briefable = the ItemField.briefable fields (open_questions — external and
    non-external both — plus uncertainties). Decisions/beliefs/
    contradictions are valid `daimon resolve` targets too, but are not
    loop-shaped; listing them here would invite resolving settled facts
    (#480 scope guard, mirrors briefing._line's new suffix)."""
    fx.add(Effects(usage=("loops",)))
    project = _cli._resolve_project(args.project)
    # Route.OWN is a DECISION here, not a leftover: a pre-routing store is
    # read-only for project-scoped commands. If loops listed items off an
    # un-routed checkpoint, the user would copy an id, run `daimon resolve`,
    # and be refused — every scoped WRITE is own-only, and a listing that
    # hands out handles nothing can act on is worse than an honest refusal.
    # (Making un-routed checkpoints adoptable is a feature, out of #795's scope.)
    # #1132 PR 7a: the shared preparation (the view's withheld values and
    # closed loops, amendments, corroboration, stale stamps), so the listing
    # and the briefing cannot disagree about which items are open or stale.
    now = time.time()
    try:
        annotated = briefing.prepare_view(project, now,
                                         route=store.Route.OWN)
    except Exception as exc:  # noqa: BLE001 — reported, never listed around
        print("error: the loops could not be listed "
              f"({type(exc).__name__}); nothing was rendered", file=sys.stderr)
        return 2
    checkpoint = annotated.checkpoint
    if not isinstance(checkpoint, dict):
        print("no checkpoint for this project yet — nothing to list")
        return 0
    # #1236: the listing is the body's loops, so the body's import note
    # leads the notes here as it does in the brief.
    if annotated.body_notes:
        render.render_lifecycle_lines(list(annotated.body_notes))
    stale_ids = {id(i) for i in annotated.stale_items}
    rows = []
    for field in schema.ITEM_FIELDS:
        if not field.briefable:
            continue
        for item in ((checkpoint.get(field.section) or {}).get(field.key)
                     or []):
            if not isinstance(item, dict) or not item.get("id"):
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            if item.get("_agent_claim"):
                # #480 slice 4: the listing agrees with the briefing — an
                # item carrying a still-pending, unverified agent claim
                # (the transient `_agent_claim` stamp) is marked here too.
                text += " (agent claim pending)"
            amend_stamp = item.get("_amend")
            if isinstance(amend_stamp, dict):
                n = (len(amend_stamp.get("rows") or [])
                     + (amend_stamp.get("overflow") or 0))
                if n:
                    text += f" (amended ×{n})"
            stale = id(item) in stale_ids
            if args.stale and not stale:
                continue
            age = briefing.listing_age_days(item, annotated.events, now)
            age_label = "" if age is None else f"{age:.0f}d"
            if stale:
                age_label = f"{age_label} stale".strip()
            rows.append((item["id"], field.key, text, briefing._mark(item),
                         age_label))
    if not rows:
        render.render_lifecycle_lines(
            ["no stale carried loops" if args.stale else "no open loops"])
        return 0
    render.render_lifecycle_lines(
        [f"  {item_id}  [{key}] [{mark}] [{age}] {text}" if age else
         f"  {item_id}  [{key}] [{mark}] {text}"
         for item_id, key, text, mark, age in rows])
    return 0


def _cmd_loops_add(args) -> int:
    """`daimon loops add "<text>"`: open ONE loop mid-session. A thin wrapper:
    parse, call `loops.open_loop`, render. The row's tier is what this
    invocation observed (`--by agent` narrows a terminal to the agent tier);
    nothing a person alone may do is done here, so no terminal is required."""
    _cli._note_usage("loops:add")
    project = _cli._resolve_project(args.project)
    source = _observe.event_source(agent=getattr(args, "by", None) == "agent")
    try:
        opened = loops.open_loop(
            project, args.text, parent=args.parent,
            blocked_by=getattr(args, "blocked_by", None) or None,
            session=args.session, source=source)
    except (loops.LoopTextRefused, loops.LoopParentRefused, loops.LoopClosed,
            loops.LoopCapReached, loops.LoopNotRecorded,
            loops.LoopBlockerRefused,
            config.ProjectWriteRefused) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        out = {"loop_id": opened.loop_id, "already_open": opened.already_open}
        if opened.parent:
            out["parent"] = opened.parent
        print(json.dumps(out))
    else:
        render.render_lifecycle_lines(
            [f"{opened.loop_id} already open" if opened.already_open
             else f"opened {opened.loop_id}"])
    return 0


def _cmd_loops_block(args) -> int:
    """`daimon loops block <id> --blocked-by <id> [...] | --clear`: say what
    an owed loop (o-...) or an accepted request (q-...) waits on. A thin
    wrapper over `loops.block`; the door refuses what it cannot hold and
    nothing is written then. `--blocked-by` is the flag `loops add` already
    uses, and `--by agent` stays the tier flag it is everywhere else."""
    _cli._note_usage("loops:block")
    blockers = list(getattr(args, "blocker", None) or [])
    if bool(blockers) == bool(args.clear):
        print("error: name what it waits on with --blocked-by ID (repeatable), or "
              "pass --clear to say it waits on nothing", file=sys.stderr)
        return 2
    project = _cli._resolve_project(args.project)
    source, channel = _observe.write_identity(
        agent=getattr(args, "by", None) == "agent")
    try:
        ids = loops.block(project, args.target, blockers, source=source,
                          channel=channel)
    except (loops.LoopBlockerRefused, loops.LoopNotRecorded,
            config.ProjectWriteRefused) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps({"id": args.target, "blocked_by": list(ids)}))
    else:
        render.render_lifecycle_lines(
            [f"{args.target} waits on {', '.join(ids)}" if ids
             else f"{args.target} waits on nothing"])
    return 0


# Pinned by tests/test_cli_decide.py, deliberately: this is the string a
# reader learns to scan for, and the sibling of the brief's already-registered
# "Decisions on requests you sent:". Change the registration before the string.
_DECIDE_HEADER = "Decisions waiting on you:"


def _decide_age(waiting_since: str) -> str:
    """Coarse age for the header bracket. Days once there is a day to show,
    hours before that: a backlog is read in days, and false precision on a
    record that has waited three weeks helps nobody."""
    try:
        started = datetime.datetime.strptime(
            waiting_since, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=datetime.timezone.utc)
    except (ValueError, TypeError):
        return ""
    delta = datetime.datetime.now(datetime.timezone.utc) - started
    hours = int(delta.total_seconds() // 3600)
    return f"{hours // 24}d" if hours >= 24 else f"{hours}h"


def _foreign_footer_lines(counts: dict) -> list:
    """Slice 3 footer: how much waits on the human in every OTHER project,
    counts only. Follows the shipped counts-by-project precedent
    (`cli/__init__.py`'s zero-match `recall` retry) — render the number and
    the owning slug, count-descending, and tell the operator how to act,
    never the record itself.
    """
    if not counts:
        return []
    total = sum(counts.values())
    lines = [f"{total} more waiting in other projects:"]
    lines += [f"  {slug} ({n})" for slug, n in
              sorted(counts.items(), key=lambda kv: -kv[1])]
    lines.append("open that project to act on them")
    return lines


def _generic_card(row: dict) -> list:
    """One card for a request/ruling/refutation queue row: header line with
    the kind, age and id, an optional context line, then the closing
    commands. The amendment lane builds its own card shape (`_amendment_card`
    / `_amendment_fanout_card`) — #1087 gave it a judgeable multi-line row
    instead of the bare `id  quote` header this shape still uses."""
    age = _decide_age(row.get("waiting_since") or "")
    tag = row["kind"] + (f" · {age}" if age else "")
    blocking = " [blocking: the sender says it is waiting]" if row.get(
        "blocking") else ""
    # #961 slice 2 gave the request lane's approval-requirement kind
    # (info/work) its own queue-row field, `approval`, split from
    # `row["kind"]` (the queue LANE this card's tag already names) for
    # exactly the reason `pending.py`'s own queue-row builder still
    # documents: overloading `kind` would make a request-lane row that
    # happens to be `info` say `[info]` in the tag instead of
    # `[request]`, silently hiding which lane it is. Slice 3 excluded
    # `kind == "info"` from `pending._request_rows` before it ever
    # built a row, which made `approval` unreadable as an `info` value
    # through the shipped pipeline (review round 1 removed the marker
    # this card once rendered from it); review round 2 removed the
    # field itself, since nothing anywhere read it any more.
    # Two spaces after the id: `render._LEDGER_HEADER_RE` reads that shape
    # to give the id its own span, because it is what a human copies.
    card = [f"[{tag}] {row['id']}  {row['headline']}{blocking}"]
    if row.get("context"):
        card.append(f"  {row['context']}")
    # #1348: nothing for a default severity, so every lane that carries the
    # default (all but the request lane) prints exactly what it did.
    severity = requests.severity_line(row)
    if severity:
        card.append(severity)
    # #1127/#1129: the header carries the bounded headline; each shortened
    # field is a labeled line under it ("Ask: ..."), wrapped with a hanging
    # indent under its label. Header shape unchanged.
    for line in (row.get("detail") or "").split("\n"):
        if not line:
            continue
        hang = " " * (len(line.split(": ", 1)[0]) + 2)
        card.extend(textwrap.wrap(line, width=76, initial_indent="  ",
                                  subsequent_indent="  " + hang))
    # #978: `row["claimed"]` is the request lane's `done_pending`, from
    # the FOLDED record — same guard shape the LANE split above already
    # established (a non-request lane never carries this), and a
    # separate CARD LINE rather than a header addition, so
    # `render._ledger_header_spans` keeps isolating the id the way it
    # already does around the `blocking` suffix.
    if row.get("kind") == "request" and row.get("claimed"):
        # #978 review round 1 (F4): a claim under a needs-info reads
        # differently from one under a plain open ask — the person
        # already asked the sender for more, so the wording says the
        # claim predates that and that a sender revise (not a decision
        # here) is what clears it, rather than offering the same
        # accept/reject framing twice.
        if row.get("request_state") == "needs-info":
            card.append(
                "  completion claimed by the agent before you asked "
                "for more; a sender revise clears the claim")
        else:
            card.append("  completion claimed by the agent; accept "
                        "lands it as done, reject sends it back")
    card += [f"    {label}: {command}"
             for label, command in row.get("commands") or []]
    return card


def _quote_lines(evidence) -> list:
    """#1129: the amendment quote, wrapped to the card width with a hanging
    indent under the quote text. Never cut: the human judges the quote here."""
    return textwrap.wrap(f'"{display.one_line(evidence)}"', width=76,
                         initial_indent="  quote  ",
                         subsequent_indent=" " * 11)


def _amendment_card(row: dict) -> list:
    """#1087: a judgeable amendment row — the loop it targets, its current
    state and the claimed change, the quote, and a neutral `found` line
    saying WHERE the quote was found (never who said it). Replaces the old
    bare `id  quote` + `on <item_id> · claims <change>` shape, which the
    module docstring always said was undecidable by construction."""
    age = _decide_age(row.get("waiting_since") or "")
    tag = row["kind"] + (f" · {age}" if age else "")
    amend = row.get("amend") or {}
    card = [f"[{tag}] {row['id']}"]
    card.append(f"  loop   {amend.get('loop_id') or '?'}  "
               f"\"{display.one_line(amend.get('loop_text')) or '(loop text unavailable)'}\"")
    card.append(f"  state  {amend.get('state_from') or '?'} → "
               f"{amend.get('state_to') or '?'}")
    card += _quote_lines(amend.get("evidence"))
    card.append(f"  found  {amend.get('found') or ''}")
    if amend.get("note"):
        card.append(f"  note   {display.one_line(amend['note'])}")
    card += [f"    {label}: {command}"
             for label, command in row.get("commands") or []]
    return card


def _amendment_fanout_card(group: list) -> list:
    """#1087: rows sharing identical evidence text render as ONE card — the
    quote and `found` line shown once, then one line per loop with its own
    confirm command, and a single pre-assembled `reject all`. Deliberately
    no pre-assembled `confirm all`: the card exists to force the question
    "does one quote really close these N things?", so it must never hand
    over a one-paste yes — if the human decides yes, they type the ids.
    Display only: the ids stay separate in the store."""
    first = group[0]
    age = _decide_age(first.get("waiting_since") or "")
    tag = f"{first['kind']} · fan-out of {len(group)}"
    if age:
        tag += f" · {age}"
    amend0 = first.get("amend") or {}
    card = [f"[{tag}]"]
    card += _quote_lines(amend0.get("evidence"))
    card.append(f"  found  {amend0.get('found') or ''}")
    for row in group:
        amend = row.get("amend") or {}
        confirm = next((cmd for label, cmd in row.get("commands") or []
                        if label == "confirm"), "")
        card.append(f"    {row['id']}  {amend.get('state_from') or '?'} "
                   f"→ {amend.get('state_to') or '?'}  "
                   f"\"{amend.get('loop_text') or '(loop text unavailable)'}\"")
        card.append(f"      confirm: {confirm}")
    reject_ids = " ".join(row["id"] for row in group)
    card.append(f"    reject all: daimon amend reject {reject_ids}")
    return card


def _decide_cards(rows: list) -> list:
    """One card per queue row, grouping amendment rows that share identical
    evidence text (`amend.evidence`) into a single fan-out card (#1087). Every other lane keeps
    its existing one-row-one-card shape (`_generic_card`)."""
    amend_groups: dict[str, list] = {}
    for row in rows:
        if row.get("kind") == "amendment":
            amend_groups.setdefault((row.get("amend") or {}).get("evidence") or "", []).append(row)
    emitted: set = set()
    cards = []
    for row in rows:
        if row.get("kind") != "amendment":
            cards.append(_generic_card(row))
            continue
        key = (row.get("amend") or {}).get("evidence") or ""
        if key in emitted:
            continue  # already emitted as part of this group's card
        emitted.add(key)
        group = amend_groups.get(key) or [row]
        cards.append(_amendment_fanout_card(group) if len(group) > 1
                     else _amendment_card(row))
    return cards


@_cli.guarded
def _cmd_decide(args) -> int:
    """`decide` — everything waiting on a HUMAN, with the command that closes it.

    The mirror of `loops`: that lists what the agent still owes, this lists what
    you still owe. A pure reader — it stamps nothing, so opening your own queue
    can never age an ask out of the agent's panel (`is_stale` measures against
    the `surfaced` anchor, and this never writes one).

    Scoped to this project — except the request lane, which is an inbox: an
    ask addressed here has its `opened` row in the SENDER's bucket, so it is
    read cross-bucket via `requests.recipient_join` (rendering your own mail,
    not scar 0055's violation). Other projects' OWN record text arrives as
    counts by default (slice 3's footer, `pending.foreign_counts`), because
    printing another bucket's record text would copy it into THIS project's
    checkpoint where its owner's `forget` cannot reach it (scar 0055).

    `--all-projects` (slice 4) is the person asking for that text: each
    foreign bucket is composed by its own `pending.queue` and rendered under
    its own heading, every command routed with `--slug=<slug>`. Refused on a
    tenant-scoped home (#899), where a caller choosing a bucket is the
    primitive that mode removes.
    """
    _cli._note_usage("decide")
    everywhere = bool(getattr(args, "all_projects", False))
    if everywhere and _cli._refuses_caller_scope(all_projects=True):
        return 2
    project = _cli._resolve_project(args.project)
    result, lane_notes = pending.queue_with_notes(project_dir=project)
    rows = result.get("rows") or []
    suppressed = (result.get("excluded") or {}).get("suppressed") or 0
    # #1132 PR 10a: a lane whose ledger cannot be read is omitted from the
    # rows; the notes say so, in the words every other surface uses.
    for note in lane_notes:
        print(note)
    # With the text itself on screen the counts footer is redundant.
    # #1338: the counts come with their notes, so another project whose
    # requests could not be folded is named here, never dropped silently. A
    # tenant-scoped home reads nothing abroad (#1223), as `foreign_counts`.
    foreign: dict = {}
    abroad_notes: tuple = ()
    abroad: list = []
    if not everywhere and view.cli_grant(_observe.attended()):
        counted = pending.foreign_counts_typed(project_dir=project)
        foreign, abroad_notes = counted.counts, counted.notes
    if everywhere:
        typed = pending.foreign_queues_typed(project_dir=project)
        abroad, abroad_notes = typed.queues, typed.notes
    if not rows:
        if everywhere and not abroad and not suppressed:
            render.render_ledger_lines(["nothing waiting on you in any project"])
            for note in abroad_notes:
                print(note)
            return 0
        # "nothing waiting" would be a false claim while records sit
        # suppressed: the human set those aside, they did not go away.
        lines = (["nothing waiting on you in this project"] if not suppressed
                  else [f"nothing listed for you in this project "
                        f"({suppressed} suppressed — daimon request inbox)"])
        # Same false-claim risk one level up: an empty LOCAL queue must not
        # read as an empty queue everywhere.
        lines += _foreign_footer_lines(foreign)
        render.render_ledger_lines(lines)
    else:
        render.render_ledger_lines([_DECIDE_HEADER])
        render.render_ledger_records(_decide_cards(rows))
        if suppressed:
            # Counted, never listed: `suppress` is human-only, so this is the
            # owner's own "not now" — but a queue that hid the fact would be
            # claiming a completeness it does not have.
            render.render_ledger_lines(
                [f"  ({suppressed} suppressed — daimon request inbox)"])
        footer = _foreign_footer_lines(foreign)
        if footer:
            render.render_ledger_lines(footer)
    for bucket, bucket_result in abroad:
        render.render_ledger_lines([f"Decisions waiting on you in {bucket}:"])
        bucket_rows = bucket_result.get("rows") or []
        if bucket_rows:
            render.render_ledger_records(_decide_cards(bucket_rows))
        bucket_suppressed = (bucket_result.get("excluded") or {}).get(
            "suppressed") or 0
        if bucket_suppressed:
            render.render_ledger_lines(
                [f"  ({bucket_suppressed} suppressed there)"])
    # #1132 PR 10a: other projects left out or read around, said last.
    for note in abroad_notes:
        print(note)
    return 0


def register(sub, fmt) -> None:
    """Register the `lifecycle` parser family on the top-level subparsers."""
    p_resolve = sub.add_parser(
        "resolve", help="mark a checkpoint item resolved: append-only event, "
        "folds at read so the item stops carrying (#102)",
        epilog="Examples:\n  daimon resolve o-3f8a2c\n"
               "  daimon resolve \"release pipeline approval\" --note \"shipped in 0.9\"\n",
    )
    p_resolve.add_argument("target", help="item id (exact) or a query that must match exactly one item")
    p_resolve.add_argument("--status", default="resolved",
                           help="free-form lifecycle status (default: resolved; "
                                "a status starting with 'reopen' revives the item)")
    p_resolve.add_argument("--note", help="optional context recorded on the event")
    p_resolve.add_argument(
        "--by", choices=["agent"],
        help="declare an agent-initiated claim (requires --evidence); "
             "omit for the human path (default)")
    p_resolve.add_argument(
        "--evidence",
        help="verbatim transcript quote proving the claim: required with "
             "--by agent, rejected without it")
    p_resolve.add_argument("--project", help="project directory (default: DAIMON_PROJECT_DIR, then cwd)")
    p_resolve.add_argument(
        "--dry-run", action="store_true",
        help="show what would resolve without writing an event: look before the write (#304)")
    p_resolve.add_argument(
        "--json", action="store_true",
        help="print {item_id, status, event_id} instead of the sentence; the "
             "event_id is the one `why --json` shows as lifecycle_event.event_id")
    p_resolve.set_defaults(func=_cli._cmd_resolve)

    p_forget = sub.add_parser(
        "forget", help="remove ONE item from the live checkpoint and record a "
        "signed-state tombstone: content leaves disk and index; the event "
        "carries only a hash (#321)",
        epilog="Examples:\n  daimon forget o-3f8a2c --reason \"contains client name\"\n"
               "  daimon forget \"wrong belief about retry nonce\" --dry-run\n",
    )
    p_forget.add_argument("target", nargs="?", default=None,
                          help="item id (exact) or a query that must match exactly one item")
    p_forget.add_argument("--reason", help="recorded on the tombstone event (redacted like any note)")
    p_forget.add_argument("--project", help="project directory (default: DAIMON_PROJECT_DIR, then cwd)")
    p_forget.add_argument(
        "--dry-run", action="store_true",
        help="show what would be forgotten without writing: look before a destructive op")
    p_forget.add_argument(
        "--resume", action="store_true",
        help="finish every phase for every forget already recorded: the cure "
             "for a surface that could not be reached; a person at a "
             "terminal, takes no target")
    p_forget.add_argument(
        "--only", choices=["publish", "value", "id", "wholesale", "derived"],
        help="with --resume, run only this phase")
    p_forget.add_argument(
        "--republish", action="store_true",
        help="publish every local forget the team sidecar is missing "
             "(the cure for a publish that failed); takes no target; the "
             "same as --resume --only publish")
    p_forget.set_defaults(func=_cli._cmd_forget)

    p_unforget = sub.add_parser(
        "unforget", help="lift a forget on this machine, from a terminal: the "
        "value is not restored, a new capture is admitted again",
        epilog="Examples:\n  daimon unforget o-3f8a2c --reason \"forgot the "
               "wrong one\"\n  daimon unforget o-3f8a2c --dry-run\n",
    )
    p_unforget.add_argument(
        "target", help="the item id the forget receipt printed (exact only)")
    p_unforget.add_argument("--reason", help="recorded on the lift rows (redacted like any note)")
    p_unforget.add_argument("--project", help="project directory (default: DAIMON_PROJECT_DIR, then cwd)")
    p_unforget.add_argument(
        "--dry-run", action="store_true",
        help="count the refs that would be lifted without writing")
    p_unforget.set_defaults(func=_cli._cmd_unforget)

    p_reverify = sub.add_parser(
        "reverify", help="evidence-gated human reopen of a resolved item (#103): "
        "requires an interactive terminal and refuses without proof",
        epilog="Examples:\n"
               "  daimon reverify o-3f8a2c --evidence \"checked release page\"\n"
               "  daimon reverify o-3f8a2c   # reopens only if the anchor still checks live\n"
               "  daimon reverify o-3f8a2c   # rejects an unconfirmed supersede candidate: no evidence needed\n",
    )
    p_reverify.add_argument("target", help="item id (exact only: reverify is deliberate, no fuzzy match)")
    p_reverify.add_argument("--evidence", help="why this claim can be trusted again")
    p_reverify.add_argument("--project", help="project directory (default: DAIMON_PROJECT_DIR, then cwd)")
    p_reverify.set_defaults(func=_cli._cmd_reverify)

    p_loops = sub.add_parser(
        "loops", help="list open, briefable loop items with ids for this "
        "project (#480): the read counterpart to daimon resolve's write path",
        epilog="Examples:\n  daimon loops\n  daimon loops --stale\n"
               "  daimon loops --project .\n",
    )
    p_loops.add_argument("--project", help="project directory (default: DAIMON_PROJECT_DIR, then cwd)")
    p_loops.add_argument(
        "--stale", action="store_true",
        help="list only the carried items past the staleness budget, the set "
             "the briefing may drop")
    p_loops.set_defaults(func=_cli._cmd_loops)
    loops_sub = p_loops.add_subparsers(dest="loops_cmd", required=False,
                                       metavar="<action>")
    p_loops_add = loops_sub.add_parser(
        "add", help="open one loop now, mid-session: it shows in the next "
        "brief and `daimon loops` before any serialize and joins the "
        "checkpoint at the next write",
        epilog="Examples:\n  daimon loops add \"wire the retry into the "
               "uploader\" --by agent\n  daimon loops add \"...\" --json\n")
    p_loops_add.add_argument(
        "text", help="the work still owed: one line, up to 500 characters")
    p_loops_add.add_argument(
        "--parent", help="what this step belongs to: a request id (q-...) "
        "this project accepted and still owes, or a live loop id (o-...)")
    p_loops_add.add_argument(
        "--blocked-by", action="append", metavar="ID",
        help="what this loop waits on: a request id (q-...) this project "
        "knows, a live loop id (o-...) or a decision id (r-.../a-...); "
        "repeat for several. A request releases it when it is done")
    p_loops_add.add_argument(
        "--session", help="the opening session's id (optional)")
    p_loops_add.add_argument(
        "--by", choices=["agent"], default=None,
        help="write the row at the agent tier even at a terminal")
    p_loops_add.add_argument("--json", action="store_true",
                             help="machine-readable output")
    p_loops_add.add_argument(
        "--project", default=argparse.SUPPRESS,
        help="project directory (default: DAIMON_PROJECT_DIR, then cwd)")
    p_loops_add.set_defaults(func=_cmd_loops_add)
    p_loops_block = loops_sub.add_parser(
        "block", help="say what an owed loop (o-...) or an accepted request "
        "(q-...) waits on, or clear it: the blocker shows in `request inbox`, "
        "the owed panel and the requester's next brief",
        epilog="Examples:\n  daimon loops block q-81560f0954c7 "
               "--blocked-by q-a6c788474f92\n  daimon loops block "
               "q-81560f0954c7 --blocked-by o-3f8a2c --blocked-by o-91b0d4\n"
               "  daimon loops block o-3f8a2c --clear\nAn event with no id (a signature, a deploy) is a "
               "loop: `daimon loops add \"handsal founding signed\"`, block "
               "on it, and resolve it when it happens.\n")
    p_loops_block.add_argument(
        "target", help="the loop id (o-...) or request id (q-...) that waits; "
        "a request must be one this project accepted and still owes")
    p_loops_block.add_argument(
        "--blocked-by", dest="blocker", action="append", metavar="ID",
        help="what it waits on: a request id (q-...) this project knows, a "
        "live loop id (o-...) or a decision id (r-.../a-...); repeat for "
        "several. Replaces any earlier statement")
    p_loops_block.add_argument(
        "--clear", action="store_true", help="say it waits on nothing")
    p_loops_block.add_argument(
        "--by", choices=["agent"], default=None,
        help="write the row at the agent tier even at a terminal")
    p_loops_block.add_argument("--json", action="store_true",
                               help="machine-readable output")
    p_loops_block.add_argument(
        "--project", default=argparse.SUPPRESS,
        help="project directory (default: DAIMON_PROJECT_DIR, then cwd)")
    p_loops_block.set_defaults(func=_cmd_loops_block)

    p_decide = sub.add_parser(
        "decide", help="list what is waiting on YOU with the command that "
        "closes each (#766): the human-side mirror of daimon loops",
        epilog="Examples:\n  daimon decide\n  daimon decide --project .\n",
    )
    p_decide.add_argument("--project", help="project directory (default: DAIMON_PROJECT_DIR, then cwd)")
    p_decide.add_argument(
        "--all-projects", action="store_true",
        help="also list every other project's queue as text, composed per "
             "project, each command routed with --slug=<slug> so it runs from "
             "here; refused on a tenant-scoped home (#766, #899)")
    p_decide.set_defaults(func=_cli._cmd_decide)
