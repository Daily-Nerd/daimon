"""Checkpoint -> 'while you were away' briefing text.

Default rendering is a DETERMINISTIC template over the checkpoint JSON — no LLM call.
Rationale: injection happens on the user's critical path (latency matters), and the
checkpoint is already the trusted extract (D-006); re-narrating via LLM reintroduces
generation risk for zero recall gain. LLM rendering is opt-in via DAIMON_LLM_BRIEFING.

Ordering is load-bearing: external-state items (the user-acted-outside-AI gap) come
FIRST under a 'verify before trusting' marker, then open loops, then decisions, then
beliefs, then uncertainties, then contradictions flagged. Verbatim items are marked
distinctly from inferred ones.
"""

import copy
import logging
import os
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple

# store/carry import graph checked (#103): neither store, carry, recall,
# scoring, nor serializer imports briefing — no cycle, so this stays a normal
# module-level import (contrast carry.py's own local-import notes, which
# don't apply here). checks_runtime is the #943 stdlib-only runtime module —
# it imports nothing from this package, so it carries no cycle risk either
# (#1093: the manifest-derived enforce lines read it directly).
from . import (anchor, capture, carry, checks_host, checks_runtime, clock, config, display, fence, focus,
               hostgit, identity, ledger,
               llm, loops_read, marks, pending, peer_reports, receipts, refutations, requests, schema,
               scoring, serializer, store)
# Imported as constants, not as the module.
from .amendments import CHANGES as _AMEND_CHANGES
from .amendments import RENDER_STATES as _AMEND_RENDER_STATES
from .amendments import found_label as _amend_found_label
from .invite import invite, pick
from .marks import (GREETING, HANDOFF_LINE_MARK, ITEM_MARKS, RULING_MARK,
                    VERIFY_PHRASE, WARNING_MARK, handoff_title)

log = logging.getLogger("daimon.briefing")

_VERBATIM_MARK = "✓ verbatim"
_INFERRED_MARK = "~ inferred"
_UNTAGGED_MARK = "? untagged"
# #977: a carried item whose EFFECTIVE last-verified age exceeds the
# staleness budget (#215) renders as unverified INSTEAD of its stored trust
# tag; the tag and age ride in a trailing suffix. Render-time only: the
# stored trust value is never rewritten, and `daimon reverify` restores the
# tag on the next brief via the resolutions fold (a fresh event ts is the
# newest age candidate, same rule stamp_stale_carried applies).
_STALE_CARRIED_MARK = "? unverified"
# #204: when a receipt-era checkpoint's provenance can't be locally confirmed at
# brief time, a `verbatim` label has NOT earned its checkmark — the stored bytes
# may have been edited. Degrade it visibly rather than assert integrity we can't
# prove. Inferred/untagged never claimed integrity, so they never degrade.
_DEGRADED_MARK = "⚠ unverified (verbatim)"
_DEGRADE_HEAD = (
    "⚠ RECEIPT UNVERIFIED — this checkpoint claims signed provenance, but its "
    "receipt is missing or no longer matches the stored bytes. The 'verbatim' "
    "quotes below are shown UNVERIFIED")
DEGRADE_NOTE = _DEGRADE_HEAD + " (run `daimon verify-receipt`)."


def degrade_note() -> str:
    """DEGRADE_NOTE as this reader may read it: the verify command only when
    the host says the reader can run it (#1502)."""
    return (_DEGRADE_HEAD
            + invite("daimon verify-receipt", " (run `{}`)") + ".")
# #423: a teammate's `verbatim` claim cannot be verified on this machine —
# receipts resolve against the LOCAL checkpoint dir — so the inbound gate
# clamps it to inferred and marks it; render states BOTH facts visibly.
FOREIGN_VERBATIM_NOTE = "[teammate claims verbatim — unverifiable here]"


def receipt_degraded(checkpoint) -> bool:
    """Cheap brief-time provenance check (#204), fail-open. Delegates to
    receipts.verbatim_degraded — sidecar presence + outputs_hash byte match only,
    never the vitni CLI (full crypto is `daimon verify-receipt`)."""
    try:
        return receipts.verbatim_degraded(checkpoint)
    except Exception:
        return False


def _mark(item, degraded: bool = False) -> str:
    # A missing/empty trust class renders as "untagged", never as a confident
    # "inferred" the item never earned (#30) — the recall CLI already agrees.
    trust = item.get("trust")
    if trust == "verbatim":
        return _DEGRADED_MARK if degraded else _VERBATIM_MARK
    if trust:
        return _INFERRED_MARK
    return _UNTAGGED_MARK


def _trust_label(item) -> str:
    # #977: the stored trust class as a plain word ("verbatim" / "inferred" /
    # "untagged"), the same three-way vocabulary _mark and render._trust_key
    # already agree on, without the mark glyphs. Used by the stale-carried
    # suffix ("was verbatim") so the rendered line names what the tag was
    # before the render-time substitution.
    trust = item.get("trust")
    if trust == "verbatim":
        return "verbatim"
    return "inferred" if trust else "untagged"


# #268: how many independent sightings a claim needs before the render says
# so. The origin of record is the first, so ONE corroborating session clears
# the bar — and a lone unwitnessed claim stays silent rather than announcing
# "×1", which would read as evidence where there is none.
CORROBORATION_MIN = 2


def corroboration_badge(item) -> str:
    """The ` [≈ corroborated ×N]` annotation for an item, or "" (#268 slice 4).

    A SEPARATE axis from the trust class — `_mark` says what KIND of evidence
    backs the claim, this says how many independent sessions have witnessed
    it. A corroborated inferred item is still inferred.

    Four suppressions, one rule: a pending machine claim or a contradiction
    never co-renders with a well-witnessed badge — the amend axis joins on
    the same footing as the #480 agent claim (both are agent-initiated
    assertions the witness count would appear to endorse).

    The original two, same rule: a contradiction never co-renders with a
    well-witnessed badge. An item flagged as likely superseded (#14) or
    contradicted by the world (#365) shows the contradiction ALONE — a witness
    count printed beside "this is probably wrong" reads as support for the
    claim, inverting the very signal corroboration exists to carry. Silence
    costs a boost; the inversion costs the axis.

    One literal, shared by the plain path (_line) and the rich panel
    (render._rich_brief), so the two can never drift."""
    n = item.get("_corroborated")
    if not isinstance(n, int) or n < CORROBORATION_MIN:
        return ""
    if (item.get("_supersede_candidate") or item.get("_worldcheck")
            or item.get("_agent_claim") or item.get("_amend")):
        return ""
    return f" [≈ corroborated ×{n}]"


# ---- #480 slice 4: the pending agent-claim flavor — never withheld, rendered ----

# Evidence quotes can be arbitrarily long (they are copy-pasted transcript
# spans); the brief line is meant to be skimmable, not a full transcript
# replay — the checkpoint keeps the full text, this is a display cap only.
_AGENT_CLAIM_EVIDENCE_CHARS = 120


def _truncate_agent_claim(evidence: str | None) -> str:
    # The annotation was the lie, not the callers (#842). Every call site
    # feeds this a `.get()` result, and the body has always coped with a
    # missing one through `or ""` — an absent claim renders as empty, which is
    # the behavior three render paths depend on. Declaring `str` described a
    # contract the function never enforced and no caller ever kept.
    return display.shorten(evidence, _AGENT_CLAIM_EVIDENCE_CHARS, hard=True)


# ---- #480 slice 1: resolve handles on open-loop-class items ----

# BRIEFABLE_SECTIONS (build()'s section keys that render a resolve handle) is
# derived from ItemField.briefable beside SECTION_ORDER below.


# What a parent link may name: a request or a loop id. The only shape a
# stamped `_parent` can have, so nothing free-form rides into a briefing line.
_PARENT_ID_SHAPE = re.compile(r"[qo]-[0-9a-f]{6,40}")


def _parent_suffix(item) -> str:
    """` (step of <id>)`, plain text BEFORE the handle and never bracketed: a
    sibling host reads the LAST bracketed id of a line as the item's own, so a
    bracketed parent would be taken for it."""
    parent = item.get("_parent")
    if isinstance(parent, str) and _PARENT_ID_SHAPE.fullmatch(parent):
        return f" (step of {parent})"
    return ""


def _handle_suffix(item, briefable: bool) -> str:
    """The compact ` [id]` handle appended to a briefable item's rendered
    line — the read side of the #480 write path: an agent (or a human via
    `daimon loops`) needs something to pass to `daimon resolve`. A legacy
    item with no id renders unchanged (empty string), and a non-briefable
    item (decision/belief/contradiction) never earns one in this slice
    regardless of whether it happens to carry an id."""
    if not briefable:
        return ""
    item_id = item.get("id")
    return f" [{item_id}]" if item_id else ""


def item_quote(item, text: str, full_quotes: bool = False) -> str:
    """#1129: the quote shown beside an item, one rule for the plain line and
    the rich panel. A bounded span, hidden when the item's text already holds
    it. A budget-shortened copy (select stage 1) carries the verdict taken
    against its ORIGINAL text in `_quote_in_text`, so shortening never brings
    a quote back. `full_quotes` (the LLM path's sizing) charges the stored
    quote whole."""
    if full_quotes:
        return str(item.get("quote") or "").strip()
    if item.get("_quote_in_text"):
        return ""
    return display.quote_span(item.get("quote"), text)


def _line(item, degraded: bool = False, briefable: bool = False,
          full_quotes: bool = False) -> str:
    # #134: dict.get returns the stored None for a present-but-null key (the
    # default only fires for an ABSENT key), so a torn/legacy checkpoint could
    # crash the whole render here. Use the codebase's str(x or "") idiom
    # (store.py, carry.py) — tolerant of null, same as iter_items' stance.
    text = display.one_line(item.get("text"))
    quote = item_quote(item, text, full_quotes)
    mark = _mark(item, degraded)
    stale_days = item.get("_stale_carried_days")
    was_label = None
    if isinstance(stale_days, (int, float)) and not isinstance(stale_days, bool):
        # #977: past the staleness budget, the stored tag must not read as
        # fresh evidence: render unverified, name the stored tag and the
        # age in a trailing suffix. The stamp is transient (stamp_stale_carried),
        # so this never rewrites the stored trust value.
        was_label = _trust_label(item)
        mark = _STALE_CARRIED_MARK
    base = f'{ITEM_MARKS[0]} [{mark}] {text}'
    if item.get("carried_from"):
        # Epistemic honesty, same philosophy as trust marks: a loop carried
        # from an older session must not read as fresh context (#33 Phase 2).
        base += " [carried]"
    if item.get("foreign_verbatim_claim"):
        # #423: the inbound gate clamped a teammate's verbatim claim to
        # inferred; state both facts — claimed verbatim, unverifiable here.
        base += f" {FOREIGN_VERBATIM_NOTE}"
    base += corroboration_badge(item)
    because = str(item.get("because") or "").strip()
    if because:
        # F4 (#527): the decision travels with its stated reasoning — a
        # decision whose why got compacted away invites re-litigation.
        base += f" — because {because}"
    if item.get("_worldcheck_confirmed") and not item.get("_worldcheck"):
        # #525: trusted ground — worldcheck agreed with this claim during
        # THIS brief. A separate axis from the trust class (how it was
        # captured) and from corroboration (how many sessions witnessed it):
        # this says the world itself just agreed. A contradiction on any
        # other axis suppresses it — quicksand outranks ground.
        base += " [✓ world-checked]"
    if quote:
        base += f': "{quote}"'
    if briefable:
        base += _parent_suffix(item)
    base += _handle_suffix(item, briefable)
    if was_label is not None:
        base += f" (was {was_label}, carried {stale_days:.0f}d)"
    base += noted_suffix(item)
    candidate = item.get("_supersede_candidate")
    if candidate:
        # #14: a machine-suggested (unconfirmed) supersession — never
        # withheld, just flagged with a one-command confirm path.
        item_id = item.get("id") or "?"
        base += (f"\n  ⚠ likely superseded by {candidate}"
                 + invite(f"daimon resolve {item_id} --status "
                          f"superseded-by:{candidate}", " — confirm: {}")
                 + invite(f"daimon reverify {item_id}",
                          "\n    reject: {}"))
    wc = item.get("_worldcheck")
    if isinstance(wc, dict) and wc.get("note"):
        # #365: worldcheck contradiction — the world moved off-session. Same
        # philosophy as the #14 candidate flag above (a machine observation
        # is surfaced, never suppressed), reusing the same resolve/reverify
        # confirm/reject command surface. The note/status vocabulary is
        # bounded at the stamp site (worldcheck._KNOWN_STATES), so nothing
        # free-form rides into this line. ADDED lines only — the pinned
        # prefix above never changes.
        base += f"\n  ⚠ state changed since capture: {wc['note']}"
        item_id = item.get("id")
        if item_id:
            # Confirming writes a human resolution event (source=cli), which
            # withholds the item from future briefs; rejecting keeps it live.
            base += (invite(f"daimon resolve {item_id} --status "
                            f"{wc.get('status') or 'resolved'}",
                            " — confirm: {}")
                     + invite(f"daimon reverify {item_id}",
                              "\n    reject: {}"))
    claim = item.get("_agent_claim")
    if claim:
        # #480 slice 4: a still-pending agent resolve candidate (#480 slice
        # 2/3) — same never-withheld, always-flagged philosophy as the #14/
        # #365 blocks above, its own confirm/reject pair. ADDED lines only;
        # the pinned prefix above never changes.
        item_id = item.get("id") or "?"
        base += (f'\n  ⚠ agent claims resolved — unverified: '
                 f'"{_truncate_agent_claim(claim)}"'
                 + invite(f"daimon resolve {item_id} --status resolved",
                          "\n    confirm: {}")
                 + invite(f"daimon reverify {item_id}",
                          "\n    reject: {}"))
    amends = item.get("_amend")
    if isinstance(amends, dict):
        # #691: the item stays open; its state advanced. Two frames, decided
        # by who confirmed: a HUMAN-ratified amendment renders as settled
        # (`↷ amended`), still naming an agent proposer; a merely quote-
        # VERIFIED one renders as a flagged, agent-attributed, UNCONFIRMED
        # claim with the #14/#365/#480 confirm/reject shape — the byte-check
        # certifies transcription, not truth, and an agent can manufacture
        # the quote by speaking it. Every part is re-bounded at the stamp
        # site (_machine_stamps): closed change vocab, clipped role, truncated
        # quote/note. ADDED lines only; the pinned prefix never changes.
        rows = amends.get("rows")
        for amend in rows if isinstance(rows, list) else []:
            if not isinstance(amend, dict):
                continue
            change = str(amend.get("change") or "")
            quote = _truncate_agent_claim(amend.get("quote"))
            a_id = amend.get("id") or "?"
            if amend.get("state") == "ratified":
                by = ", agent-proposed" if amend.get("by") == "agent" else ""
                base += (f'\n  ↷ amended — {change} '
                         f'({amend.get("label")}{by}): "{quote}"')
                note = str(amend.get("note") or "").strip()
                if note:
                    base += f"\n    note: {_truncate_agent_claim(note)}"
            else:
                role = str(amend.get("role") or "").strip()
                # #1087: an ADDED line — the pinned prefix above (through
                # "unconfirmed: ...") never changes. `found` says WHERE the
                # quote was found, never WHO said it: a plain-text `daimon
                # serialize <file>` turns any file into one role="user"
                # message, so a role alone can never honestly claim a human
                # spoke.
                base += (f'\n  ⚠ agent-proposed amendment — {change} '
                         f'(quote-verified, role: {role}), unconfirmed: '
                         f'"{quote}"'
                         f"\n    found: {_amend_found_label(role)}"
                         + invite(f"daimon amend ratify {a_id}",
                                  "\n    confirm: {}")
                         + invite(f"daimon amend reject {a_id}",
                                  "\n    reject: {}"))
        overflow = amends.get("overflow")
        if isinstance(overflow, int) and overflow > 0:
            base += (f"\n    … {overflow} earlier amendment(s)"
                     + invite("daimon amend list", " — {}"))
    return base


def _nonempty(item) -> bool:
    # #134: null-safe — a present-but-null text must read as empty, not crash.
    return bool(item and isinstance(item, dict) and str(item.get("text") or "").strip())


def _by_weight(items, item_type, now):
    """Sort a section by #78 effective weight, heaviest first. sorted() is stable,
    so legacy items (no first_seen / no importance -> equal neutral weights) keep
    their serializer order — pre-D-011 checkpoints render exactly as before."""
    return sorted(items, key=lambda i: scoring.effective_weight(i, item_type, now),
                  reverse=True)


def _is_carried(item) -> bool:
    """#1034: a decision inherited from the previous checkpoint. carry.merge
    stamps `carried_from` on every copy it appends; a native item — one this
    session actually produced — never has it."""
    return bool(isinstance(item, dict) and item.get("carried_from"))


def _order_decisions(decisions, now):
    """The native block stays chronological (the serializer's CHRONOLOGY
    contract), then carried decisions by #78 effective weight, heaviest first
    (#1034). carry.merge appends the previous checkpoint's older items at the
    TAIL of the same list, so the raw order is not the render order."""
    native = [i for i in decisions if not _is_carried(i)]
    carried = [i for i in decisions if _is_carried(i)]
    return native + _by_weight(carried, "recent_decision", now)


def build(checkpoint, now=None) -> dict | None:
    """Structured briefing sections, or None if nothing is worth surfacing.
    Deterministic and pure — no LLM, no I/O; `now` is injectable for tests.
    Sections order by #78 effective weight EXCEPT recent_decisions, whose
    NATIVE block stays chronological; carried decisions follow it, by weight.
    Nothing is capped or dropped here (#1128): `select` applies the decision
    cap and the byte budget, with a reason recorded for every item it drops."""
    if not checkpoint or not isinstance(checkpoint, dict):
        return None
    if now is None:
        now = time.time()

    wc = checkpoint.get("working_context") or {}
    es = checkpoint.get("epistemic_snapshot") or {}

    # #1502: look-alike verify items are shown once. Display only: the store
    # keeps every item and id, and `view` closes the group when any member is
    # resolved. Never applied to loops.
    open_qs = carry.collapse_twins(
        _by_weight([i for i in (wc.get("open_questions") or []) if _nonempty(i)],
                   "open_question", now))
    decisions = [i for i in (wc.get("recent_decisions") or []) if _nonempty(i)]
    beliefs = _by_weight([i for i in (es.get("strong_beliefs") or []) if _nonempty(i)],
                         "strong_belief", now)
    uncertainties = _by_weight([i for i in (es.get("uncertainties") or []) if _nonempty(i)],
                               "uncertainty", now)
    contradictions = [i for i in (es.get("contradictions_flagged") or []) if _nonempty(i)]
    active = wc.get("active_topic")

    if not (open_qs or decisions or beliefs or uncertainties or contradictions
            or _nonempty(active)):
        return None

    return {
        "external": [i for i in open_qs if i.get("external_state")],
        "open_loops": [i for i in open_qs if not i.get("external_state")],
        "decisions": _order_decisions(decisions, now),
        "active_topic": active if _nonempty(active) else None,
        "beliefs": beliefs,
        "uncertainties": uncertainties,
        "contradictions": contradictions,
        "now": now,
        # #1236: set by `prepare` when the view said the body is imported
        # history; the active topic label carries the qualifier from it.
        "imported": _IMPORT_AGE_KEY in checkpoint,
        "import_age_days": checkpoint.get(_IMPORT_AGE_KEY),
    }


# ---- #103: event-resolved items and machine claims at render time ----

# #14 shape gate for a supersede-candidate's new-id payload: kind initial +
# hex slice (+ optional collision counter), same shape store._stamp_item_ids
# emits and carry._ID_SHAPE recognizes. Bounded, unlike carry's ({6,}),
# because it fullmatches attacker-adjacent event text.
# Also gates the fuzzy pool (#145): a resolution ref of this shape belongs
# to a stamped item, whose suppression is exact-id-only.
# The pattern itself lives in `focus`, which also finds ids in the baton.
_CANDIDATE_ID_SHAPE = focus.ITEM_ID_SHAPE


def injection_read_route(project) -> "store.Route":
    """The ONE display-policy route shared by the two briefing-injection
    surfaces (#784, #795): fall back to the global pointer only when the
    operator opted in, for a project that has an identity. A project with no
    identity is `view.Denied` (#1223): `store` reads nothing for it on either
    route, and a host with no project identity (Hermes) gets no briefing
    rather than the newest checkpoint of any project. Display callers only:
    the persist path (store.write_checkpoint) must never consult this, or an
    env var could change what carry writes (#126)."""
    if config.brief_global_fallback():
        return store.Route.OWN_ELSE_GLOBAL
    return store.Route.OWN


def _machine_stamps(checkpoint: dict, snap) -> tuple:
    """The machine-claim annotations, pure over a `view.Snapshot`: returns
    `(checkpoint, candidates)`; the input UNCHANGED (same object) and `[]`
    when nothing is stamped, so the common case costs nothing. Nothing is
    ever dropped here: what the reader may not see is `view`'s decision.

    #14: a "supersede-candidate:<new-id>" latest event is a machine
    SUGGESTION, not a resolution (`store.is_resolved` says so: the loop stays
    live). The item gets a transient `_supersede_candidate = "<new-id>"`;
    id-bearing only, by construction.

    #480 slice 4: a still-pending agent resolve candidate (latest event
    `resolving-candidate`, source="agent") gets `_agent_claim = "<evidence
    quote>"`, via `capture._pending_agent_candidates` so the fold that decides
    idempotence stays in one place. Kept OUT of `candidates` on purpose: that
    list is #14's own "likely superseded (unconfirmed)" subsection, a
    different suggestion with a different confirm/reject pair.

    #691: `snap.amendments` is `amendments.render_groups`' shape (verified or
    ratified ONLY). The item gets a transient `_amend` list of bounded
    payloads, re-checked HERE (change vocabulary, render state, role clipped,
    quote truncated at render): a row edited on disk must not ride into the
    injected context. A resolved item takes no annotation: it dies with the
    loop. An item can carry a candidate AND an amendment."""
    resolutions = snap.resolutions
    resolved_refs = snap.resolved_refs
    candidate_refs: dict[str, str] = {}
    for ref, evt in resolutions.items():
        if not isinstance(evt, dict):
            continue
        status = str(evt.get("status") or "")
        if status.lower().startswith("supersede-candidate") and ":" in status:
            new_id = status.split(":", 1)[1].strip()
            # Shape gate: the status field is free-form by design, so the
            # payload after the colon can be ANY text, and it rides verbatim
            # into the rendered confirm-command suggestion and the hook-
            # injected LLM context (an injection surface). Only an id-shaped
            # payload earns a stamp; a malformed machine claim earns no
            # surface at all. Mirrors carry._ID_SHAPE, with the hex run
            # bounded (fullmatch on attacker-adjacent input wants bounded
            # quantifiers).
            if new_id and _CANDIDATE_ID_SHAPE.fullmatch(new_id):
                candidate_refs[ref] = new_id
    agent_claim_refs = capture._pending_agent_candidates(resolutions)
    amend_refs = snap.amendments
    # The link an opened loop was born with (`loops add --parent`), read off
    # its row by loop id and shape-gated here as every machine claim is: only
    # a request or loop id earns a stamp.
    parent_refs = {loop: parent for loop, parent in store.opened_parents(
        snap.opened_rows).items() if _PARENT_ID_SHAPE.fullmatch(parent)}
    if (not candidate_refs and not agent_claim_refs and not amend_refs
            and not parent_refs):
        return checkpoint, []

    to_stamp = []  # [(section, key, index, event, new_id)]
    to_stamp_claim = []  # [(section, key, index, evidence)]
    to_stamp_amend = []  # [(section, key, index, payloads)]
    to_stamp_parent = []  # [(section, key, index, parent id)]
    for section, key in schema.ITEM_LISTS:
        items = (checkpoint.get(section) or {}).get(key)
        if not isinstance(items, list):
            continue
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            item_id = item.get("id")
            if not item_id:
                continue
            if item_id in parent_refs:
                to_stamp_parent.append((section, key, idx,
                                        parent_refs[item_id]))
            if item_id in candidate_refs:
                to_stamp.append((section, key, idx, resolutions[item_id],
                                 candidate_refs[item_id]))
            elif item_id in agent_claim_refs:
                to_stamp_claim.append(
                    (section, key, idx, agent_claim_refs[item_id]))
            entry = amend_refs.get(item_id)
            if entry is None or item_id in resolved_refs:
                continue
            rows = (entry.get("rows") if isinstance(entry, dict) else entry)
            payloads = [
                {"id": str(rec.get("amendment_id") or ""),
                 "change": str(rec.get("change") or ""),
                 "quote": str(rec.get("evidence") or ""),
                 "label": str(rec.get("verdict_label") or ""),
                 "role": str(rec.get("evidence_role") or "")[:32],
                 "state": str(rec.get("state") or ""),
                 "by": str(rec.get("proposed_by") or ""),
                 "note": str(rec.get("note") or "")}
                for rec in (rows if isinstance(rows, list) else [])
                if isinstance(rec, dict)
                and str(rec.get("change") or "") in _AMEND_CHANGES
                and str(rec.get("state") or "") in _AMEND_RENDER_STATES]
            overflow = (entry.get("overflow", 0)
                        if isinstance(entry, dict) else 0)
            if payloads:
                to_stamp_amend.append(
                    (section, key, idx,
                     {"rows": payloads,
                      "overflow": overflow if isinstance(overflow, int)
                      else 0}))
    if (not to_stamp and not to_stamp_claim and not to_stamp_amend
            and not to_stamp_parent):
        return checkpoint, []

    out = copy.deepcopy(checkpoint)
    candidates = []
    for section, key, idx, evt, new_id in to_stamp:
        item = out[section][key][idx]
        item["_supersede_candidate"] = new_id
        candidates.append((key, item, evt))
    for section, key, idx, evidence in to_stamp_claim:
        out[section][key][idx]["_agent_claim"] = evidence
    for section, key, idx, payload in to_stamp_amend:
        out[section][key][idx]["_amend"] = payload
    for section, key, idx, parent in to_stamp_parent:
        out[section][key][idx]["_parent"] = parent
    return out, candidates


def stamp(checkpoint, snap, now, *, with_stale: bool = True) -> tuple:
    """#1132 PR 7a: every transient annotation the renderers read, pure over a
    `view.Snapshot`: the machine claims (`_supersede_candidate`,
    `_agent_claim`, `_amend`), the #268 witness count (`_corroborated`), the
    #977 stale mark (`_stale_carried_days`) and the #1182 capture time
    (`_noted`). Returns `(checkpoint,
    candidates, stale_items)`; `checkpoint` is a copy when anything is
    stamped, the input otherwise. It reads no ledger and drops nothing: the
    checkpoint a caller hands in has already been through `view`."""
    if not isinstance(checkpoint, dict):
        return checkpoint, [], []
    out, candidates = _machine_stamps(checkpoint, snap)
    out = mark_corroborated(out, snap.corroborations)
    stale: list = []
    if with_stale:
        out, stale = stamp_stale_carried(out, snap.resolutions, now)
        out = stamp_noted(out, now)
    return out, candidates, stale


# ---- #268: corroboration — independent sightings, stamped for the render ----


def mark_corroborated(checkpoint, corroborations: dict):
    """Stamp corroborated items with a transient `_corroborated = N` count and
    return the result; pure, no I/O — the caller does the read
    (`view.snapshot` folds it once, #268 slice 4).

    `corroborations` is `store.corroborations()`'s shape, keyed by bare item
    id. N = 1 + the EFFECTIVE origins: the origin of record is the claim's
    first sighting, and every session in `origins` is one more. `recorded` is
    deliberately not counted — a witness discounted by a later contradiction
    stays on the record without paying, and re-deriving that verdict here
    would be a second opinion about a question the fold already answered.
    Below `CORROBORATION_MIN` nothing is stamped at all, so an uncorroborated
    item is byte-identical to its pre-#268 render.

    Transient like the machine-claim stamps and worldcheck's flags: the
    count lives in events.jsonl, and a `_corroborated` key on a stored
    checkpoint would be a second, forgeable copy of it. Nothing here writes.

    No corroborations, or a non-dict checkpoint -> the input UNCHANGED, same
    no-op idiom as `stamp`/carry.merge: no copy unless something is actually
    stamped, so the common case (nothing witnessed yet) costs nothing."""
    if not isinstance(checkpoint, dict) or not corroborations:
        return checkpoint

    # Dry run over the ORIGINAL, then one deepcopy — `_machine_stamps`' shape.
    to_stamp = []  # [(section, key, index, n)]
    for section, key in schema.ITEM_LISTS:
        items = (checkpoint.get(section) or {}).get(key)
        if not isinstance(items, list):
            continue
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            entry = corroborations.get(item.get("id"))
            if not isinstance(entry, dict):
                continue
            # #983 change 3: an item whose first writer was a provisional
            # never accrues the badge, even against a ledger row that
            # predates this fix — store.corroboration_origins_for reads the
            # item's own origin_session, already in hand here, no extra I/O.
            n = 1 + len(store.corroboration_origins_for(item, entry))
            if n >= CORROBORATION_MIN:
                to_stamp.append((section, key, idx, n))

    if not to_stamp:
        return checkpoint

    out = copy.deepcopy(checkpoint)
    for section, key, idx, n in to_stamp:
        out[section][key][idx]["_corroborated"] = n
    return out


# ---- #215: staleness budget — carried items nobody has world-checked ----


def _carried_age_days(item, resolutions, now):
    """#977: the EFFECTIVE last-verified age in days for a CARRIED item, or
    None when the item is not carried or has no parseable stamp at all
    (fail-open: an unparseable stamp is never itself a false alarm). Single
    source for the newest-of-candidates rule so the render stamp
    (stamp_stale_carried) and the loops listing age (`listing_age_days`) can
    never disagree about an age.

    `resolutions` is a `{item_ref: latest_event}` mapping, the fold
    `view.Snapshot.resolutions` holds."""
    if not isinstance(item, dict) or not item.get("carried_from"):
        return None
    candidates = []
    lv = store._created_epoch(item.get("last_verified"))
    if lv is not None:
        candidates.append(lv)
    evt = resolutions.get(item.get("id"))
    if isinstance(evt, dict):
        evt_ts = store._created_epoch(evt.get("ts"))
        if evt_ts is not None:
            candidates.append(evt_ts)
    fs = store._created_epoch(item.get("first_seen"))
    if fs is not None:
        candidates.append(fs)
    if not candidates:
        return None  # no parseable stamp at all: fail open, not stale
    # #1128: a stamp in the future (clock skew, a teammate's machine) clamps
    # to age 0, never a negative age that a threshold compare or a sort key
    # would have to special-case.
    return max(0.0, (now - max(candidates)) / 86400.0)


def listing_age_days(item, resolutions, now):
    """#1128: the age `daimon loops` prints per row, from the same rule the
    stale classification uses. A carried item gets its effective last-verified
    age (`_carried_age_days`); a native one has no carry history, so its age
    is time since `first_seen`. None when nothing parses (fail-open, the row
    prints no age)."""
    if item.get("carried_from"):
        return _carried_age_days(item, resolutions, now)
    born = store._created_epoch(item.get("first_seen"))
    return None if born is None else max(0.0, (now - born) / 86400.0)


def stamp_stale_carried(checkpoint, resolutions: Mapping, now,
                        threshold_days=None):
    """#977: the render-time half of the staleness budget. Returns
    (checkpoint, stale_items) where every carried item past the threshold
    carries a transient `_stale_carried_days` stamp (its effective age in
    days) that `_line` / render._rich_brief turn into the `[? unverified]`
    mark plus the `(was <tag>, carried Nd)` suffix.

    A carried item's age is the NEWEST of `last_verified`, the latest
    resolutions event `ts` for its id (`resolutions` may be any Mapping: a
    `view.Snapshot` holds a read-only one) and `first_seen`; an unparseable
    stamp contributes nothing, and an item with none is never stale. Transient
    like mark_corroborated's count: the stamp rides the IN-MEMORY item only,
    deep-copied when something is stamped and returned UNCHANGED otherwise, so
    the stored trust value is never rewritten and a no-stale brief costs
    nothing."""
    if threshold_days is None:
        threshold_days = config.stale_days()
    if not isinstance(checkpoint, dict):
        return checkpoint, []
    resolutions = resolutions if isinstance(resolutions, Mapping) else {}
    to_stamp = []  # [(section, key, index, age_days)]
    for section, key in schema.ITEM_LISTS:
        items = (checkpoint.get(section) or {}).get(key)
        if not isinstance(items, list):
            continue
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            age_days = _carried_age_days(item, resolutions, now)
            if age_days is not None and age_days > threshold_days:
                to_stamp.append((section, key, idx, age_days))
    if not to_stamp:
        return checkpoint, []
    out = copy.deepcopy(checkpoint)
    stale = []
    for section, key, idx, age_days in to_stamp:
        item = out[section][key][idx]
        item["_stale_carried_days"] = age_days
        stale.append(item)
    return out, stale


# ---- #1182: when a carried note that names something in the world was noted ----


def stamp_noted(checkpoint, now):
    """#1182: stamp a transient `_noted` epoch, the item's `first_seen`, on
    every CARRIED item whose text gives a checkable claim (a PR or issue, a
    branch, a file or a dependency version: `worldcheck.claim_for`, a pure
    regex function, so no probe runs and `DAIMON_WORLDCHECK` plays no part).

    `first_seen` is the one stamp that means one thing: when the note was
    first captured. A missing, unparseable or future one stamps nothing and
    is not clamped to `now`, since "noted <now>" would state a capture time
    nobody recorded. Copy-on-write like `stamp_stale_carried`: the input is
    returned UNCHANGED when nothing is stamped."""
    if not isinstance(checkpoint, dict):
        return checkpoint
    from . import worldcheck
    to_stamp = []  # [(section, key, index, epoch)]
    for section, key in schema.ITEM_LISTS:
        items = (checkpoint.get(section) or {}).get(key)
        if not isinstance(items, list):
            continue
        for idx, item in enumerate(items):
            if not isinstance(item, dict) or not item.get("carried_from"):
                continue
            born = store._created_epoch(item.get("first_seen"))
            if born is None or born > now:
                continue
            if worldcheck.claim_for(item.get("text")) is None:
                continue
            to_stamp.append((section, key, idx, born))
    if not to_stamp:
        return checkpoint
    out = copy.deepcopy(checkpoint)
    for section, key, idx, born in to_stamp:
        out[section][key][idx]["_noted"] = born
    return out


def noted_suffix(item) -> str:
    """#1182: the one literal both renderers append after a carried item's
    other suffixes, in UTC. Empty without a `_noted` stamp, and when worldcheck
    answered the item's TEXT claim in this brief (`_worldcheck_text` confirmed
    or contradicted): the brief already shows the answer. It stays when only
    the receipt was confirmed or the text claim was skipped, since nothing then
    checked what the note says. The time is capture, not state."""
    born = item.get("_noted")
    if not isinstance(born, (int, float)) or isinstance(born, bool):
        return ""
    if item.get("_worldcheck_text") in ("confirmed", "contradicted"):
        return ""
    when = time.strftime("%Y-%m-%d %H:%M", time.gmtime(born))
    return f" (noted {when}Z, re-check before acting)"


# ---- #1402: the request furniture, built once --------------------------------


class Card(NamedTuple):
    """One request card a panel printed: the id, whether showing it owes a
    `surfaced` / `verdict_surfaced` stamp row (decided on the row the panel
    itself rendered), and for a verdict card the late reply it showed. The
    owed and overdue panels carry cards too (`stamp` False: they have no
    `surfaced` stamp), so every panel counts what it printed the same way."""
    request_id: str
    stamp: bool
    reply_event_id: str | None = None


class PanelBlock(NamedTuple):
    """One request panel as printed: `name` is `request`, `verdict`, `owed`
    or `overdue`; `lines` the block (header first, then each card's lines, the
    overflow line, the close rule, and the join notes) and `cards` one per
    card, in print order."""
    name: str
    lines: tuple[str, ...]
    cards: tuple[Card, ...]


class Furniture(NamedTuple):
    """What a briefing prints besides its body, built once by `prepare`:
    the standing rulings, the decision count (its line first, then its
    notes) and the request panels in print order, empty ones omitted.

    `project` is the gate (I2): the project whose own ledgers the panels were
    read from, None when this read shows no panels, no count and stamps
    nothing (a slug, a foreign path, a teammate block). Rulings keep their
    wider gate: every briefing read has them."""
    project: str | None = None
    rulings: tuple[str, ...] = ()
    decision_count: tuple[str, ...] = ()
    panels: tuple[PanelBlock, ...] = ()

    def block(self, name: str) -> PanelBlock | None:
        return next((p for p in self.panels if p.name == name), None)

    def lines(self, name: str) -> list[str]:
        block = self.block(name)
        return list(block.lines) if block else []

    def cards(self, name: str) -> tuple[Card, ...]:
        block = self.block(name)
        return block.cards if block else ()

    def count_line(self) -> str | None:
        return "\n".join(self.decision_count) or None

    def printed(self) -> "Printed":
        """Every card, for a render that prints each panel whole."""
        return Printed(self.project, self.cards("request"),
                       self.cards("verdict"))


class Printed(NamedTuple):
    """The cards a render printed whole: the manifest an entry point commits
    as `surfaced` stamps at its delivery boundary (`effects_commit.
    surfaced_effects`). `project` is whose bucket the stamps go to (the
    furniture's gate). Empty means nothing is known to have been shown."""
    project: str | None = None
    request: tuple[Card, ...] = ()
    verdict: tuple[Card, ...] = ()


class Composed(NamedTuple):
    """A composed briefing: its `text` and the `printed` manifest."""
    text: str
    printed: Printed


# ---- #1128: the one annotation step every host shares ----


class Annotated(NamedTuple):
    """What `prepare` hands a host: the checkpoint after the view and the
    stamps (None when there is none), and the facts the host reports.
    `withheld` is `Opened.withheld` (what `view` removed, never its text),
    `events` the resolution fold, `suppressed` the loops a resolution closed
    and `quarantined` the items a human quarantine removed (a forgotten item
    is counted nowhere: it must read as absent). `snapshot` is the reader's
    own, whichever body was served, and `notes` its health lines, each
    starting with a warning sign. `import_note` (#1236) is the one line a
    BODY renderer prints first among the notes when the served body is
    imported history; it is a fact about the body, never a reader note, so
    a surface that prints `notes` without the body (the header-only
    fallback, the no-checkpoint orientation) never prints it. `body_notes`
    is the two joined through the one cap."""
    checkpoint: Any
    withheld: Any
    events: Any
    stale_items: list
    # worldcheck.check's counters (LEDGER_KEY popped) or None when it did not
    # run; `ledger_rows` are the rejection-ledger rows the CALLER writes
    # (worldcheck itself writes nothing, by contract).
    worldcheck: dict | None
    ledger_rows: list
    opened: Any = None
    snapshot: Any = None
    suppressed: int = 0
    quarantined: int = 0
    notes: tuple = ()
    fell_back: bool = False
    # #1181: "<class>:skipped-<reason>" per claim worldcheck skipped, for the
    # CALLER to record beside the counters; () when it did not run.
    worldcheck_skips: tuple = ()
    import_note: str | None = None
    # #523: the project's active baton (`store.active_handoff`: ts, note and
    # the authority `tier` of the row), or None. Read here, once, so every
    # host renders the same section and none reads the events ledger for it
    # on its own. The teammate blocks (`stamps=False`) carry none.
    handoff: dict | None = None
    # #1402: the rulings, decision count and request panels every host
    # prints, and the format-version note (one `⚠` line, "" when there is
    # nothing to say), both built here so no host builds its own.
    furniture: Furniture = Furniture()
    version_note: str = ""
    # #1402 stage 2: the anchored items whose code drifted, as
    # `anchor.drifted` returns them, read here once for the caller's OWN
    # checked-out project path (`_drift`). () for every other read.
    drift: tuple = ()
    # #919: the receipt-probe population of the world check, as (attempted,
    # eligible); (0, 0) when it did not run. For the CALLER to record.
    worldcheck_probe: tuple = (0, 0)

    @property
    def body_notes(self) -> tuple:
        """The notes a renderer that prints the BODY puts in the head: the
        import note first, then the reader's notes, capped once."""
        return head_notes(self.import_note, self.notes)


# ---- #1236: the head note for an imported latest ----


def head_notes(import_note: str | None, notes) -> tuple:
    """`notes` with `import_note` in front, capped once over every line
    behind `notes` (a capped tuple remembers what it was capped from), so
    the "and N more" count stays right. `notes` itself when there is no
    import note."""
    if import_note is None:
        return notes
    return display.cap_notes((import_note, *display.all_notes(notes)))

# The transient envelope stamp `prepare` writes when the view says the body
# is imported history: the age in days of the newest imported session, on
# the briefing's own clock (`now`, the one the stale marks use). `build`
# copies it into the sections dict and the renderers word the active topic
# qualifier from it. Never persisted: a renderer mark, like `_stale_carried_days`.
_IMPORT_AGE_KEY = "_import_age_days"


def import_age_days(created, now) -> float | None:
    """Days from the checkpoint `created` stamp to `now`, None when the stamp
    is absent or malformed (a hand-planted file; capture always stamps)."""
    epoch = store._created_epoch(created)
    if epoch is None:
        return None
    return max(0.0, (now - epoch) / 86400.0)


def _import_age_label(days: float | None) -> str:
    """`12d ago` for a whole day or more, `today` under one, `on an unknown
    date` when the stamp could not be read."""
    if days is None:
        return "on an unknown date"
    if days < 1.0:
        return "today"
    return f"{int(days)}d ago"


def import_note(count: int, days: float | None, created, *,
                live_seen: bool, here: bool) -> str:
    """The one head line for an imported latest (#1236 design 4c): how many
    past sessions are on disk from the import, when the newest ended (age on
    the briefing's clock, the date off the `created` stamp), and how it
    stands to live capture, which is CHECKED, not assumed: with no live file
    of the project on disk, the design's sentence; with one, the import is
    newer than it (the pointer guard refuses an older latest) and was
    serialized after the fact, and the line says that instead. `here` is
    False when the body was served off the global pointer, so the project
    named is "that project", not the reader's. One line, so a machine reader
    keeps it whole as one warning (`api.parse_briefing` drops a continuation
    line)."""
    when = _import_age_label(days)
    if isinstance(created, str) and store._created_epoch(created) is not None:
        when += f" ({created[:10]})"
    if count == 1:
        sessions = f"1 past session, which ended {when}"
    else:
        sessions = f"{count} past sessions, the newest ended {when}"
    where = "here" if here else "in that project"
    if live_seen:
        standing = (f"newer than daimon's last live capture {where} and "
                    "serialized after the fact")
    else:
        standing = f"before daimon captured anything live {where}"
    return marks.warning(
        f"Imported history: {sessions}, {standing}. Check it before acting "
        "on it.")


def topic_qualifier(days: float | None, *, imported: bool) -> str:
    """` (imported, 12d ago)` after the active topic label of an imported
    latest, "" for a live one. Shared by the plain and the rich render."""
    return f" (imported, {_import_age_label(days)})" if imported else ""


def pending_serialize_note(project, now=None) -> str | None:
    """#1328: the note a briefing carries while a serialize of its own project
    is live, or None. ONE liveness source: `serialize_liveness.serializes`
    rows in `LIVE_STATES` (a stamped run, a repair, or a spawn whose child
    has not stamped yet), the same fold `api.serializes` and heal read. A run
    past the hung ceiling is not live (heal's case), and another project's
    run never counts. Reads only: no stamp, no flag, no reap.

    `project` is whatever the briefing was prepared for (a path or a bucket
    slug), and the note is about THAT bucket: the serialize that would write
    the checkpoint the reader is looking at. Who may read a named bucket is
    decided before the briefing is built (the MCP read scope, the CLI's
    explicit `--slug`), so the liveness read adds no scope of its own and
    never resolves the process's working directory (a sealed host's checkout
    diagnostic stays unqueried on a named-bucket read)."""
    from . import serialize_liveness
    rows = serialize_liveness.serializes(project, now=now).rows
    if any(r.state in serialize_liveness.LIVE_STATES for r in rows):
        return display.pending_serialize_note()
    return None


def coverage_note(checkpoint) -> str | None:
    """The one head line for a checkpoint whose serialize dropped extraction
    calls (CAPTURE_DROPPED_PARTIALS, q-741c17a4d3be), or None. A dropped chunk
    is a stretch of the session the briefing cannot speak for, so the line
    says so instead of letting a gap read as "nothing happened there"; a
    dropped perspective pass only thins one angle. The field sits on disk and
    is code-owned, but a reader never trusts its shape: anything that is not
    a {kind, label} row is ignored. One line, like every head note."""
    rows = checkpoint.get(schema.CAPTURE_DROPPED_PARTIALS)
    if not isinstance(rows, list):
        return None
    chunks = [r["label"] for r in rows
              if isinstance(r, dict) and r.get("kind") == "chunk"
              and isinstance(r.get("label"), str)]
    passes = [r for r in rows
              if isinstance(r, dict) and r.get("kind") == "perspective"]
    sentences = []
    if chunks:
        n = len(chunks)
        shown = ", ".join(chunks[:3]) + (f", and {n - 3} more" if n > 3 else "")
        sentences.append(
            f"{n} transcript chunk{'s' if n != 1 else ''} could not be read "
            f"({shown}); " + ("that stretch" if n == 1 else "those stretches")
            + f" of the session {'is' if n == 1 else 'are'} missing.")
    if passes:
        m = len(passes)
        sentences.append(f"{m} extra reading pass{'es' if m != 1 else ''} "
                         "failed; coverage is thinner.")
    if not sentences:
        return None
    return marks.warning(" ".join(sentences))


def prepare_view(project, now, *, live: bool = True, worldcheck_project=None,
                 route=None, stamps: bool = True, opened=None) -> Annotated:
    """#1132 PR 7a: the preparation every reader of a checkpoint shares (the
    CLI brief, the MCP tool, the Hermes hook, `daimon loops` and the
    teammates): `view.open` (what the reader may see), then `stamp` (the
    transient marks the renderers read), then the optional worldcheck. It
    returns no furniture: `prepare` adds that for the hosts that print a
    briefing, and a reader that lists items (`daimon loops`) stops here, so it
    pays for no ledger it does not show.

    `route` is the store route (default `Route.OWN`; the CLI brief asks for
    OWN_ELSE_GLOBAL and reads `fell_back` off the result). `live=False`
    keeps loops a resolution closed. `stamps=False` skips the stamps (the
    teammate blocks never carried them). `opened` hands in an `Opened` the
    caller already has (`view.team`) instead of opening `project`.
    `worldcheck_project` means one thing: run world evidence.

    No try blocks: a ledger that cannot be read is a health value in the
    snapshot (an unreadable trust ledger CLOSES the view), and a raise from
    `view` is a bug the host reports. Sealed checkout admission is queried
    for this project's diagnostic even without a checkpoint. Worldcheck
    runs only when `worldcheck_project` is set and the flag is on, never
    on a global-fallback body (its `gh` probes would answer for the wrong
    repo), only RETURNS its stats and ledger rows, and stays fail-open."""
    from . import view
    if opened is None:
        opened = view.open(project, live=live,
                           route=route if route is not None
                           else store.Route.OWN)
    snap = opened.snapshot
    checkpoint = opened.checkpoint
    stale_items: list = []
    if stamps and isinstance(checkpoint, dict):
        checkpoint, _candidates, stale_items = stamp(checkpoint, snap, now)
    notes = snap.notes()
    note: str | None = None
    if isinstance(checkpoint, dict):
        # #1236: the age stamp is a renderer mark this function owns. A copy
        # planted on disk under the same name is dropped here, for every
        # body, so the qualifier can only come from the view's own reading
        # of the code-owned door (the serializer applies the same rule to
        # `capture_door` itself).
        checkpoint = {k: v for k, v in checkpoint.items()
                      if k != _IMPORT_AGE_KEY}
        imported = view.imported(opened) if stamps else None
        if imported is not None and build(checkpoint, now) is not None:
            # A body with nothing worth surfacing renders the no-checkpoint
            # orientation on every surface; the note describes a body the
            # reader is shown, so it is set only once `build` has one.
            # The view said the body is imported history. The age is read
            # once here, on the clock the stale marks use, stamped for the
            # active topic qualifier, and worded into `import_note`, which
            # only a body renderer prints (first among the head notes, so
            # one accounting charges it: never a drop candidate, a warning
            # to a machine reader). A live capture that becomes latest has
            # no door, so all of this ends with it and nothing is left to
            # clean up. `stamps=False` is the teammate path: no walk, no
            # note, as it carries no other stamp either.
            age = import_age_days(imported.created, now)
            checkpoint = {**checkpoint, _IMPORT_AGE_KEY: age}
            note = import_note(imported.count, age, imported.created,
                               live_seen=imported.live_seen,
                               here=not opened.fell_back)
    wc_stats = None
    ledger_rows: list = []
    skips: list = []
    probe: dict = {}
    if (isinstance(checkpoint, dict) and worldcheck_project
            and not opened.fell_back and config.worldcheck_enabled()):
        try:
            from . import worldcheck
            wc_stats = dict(worldcheck.check(
                checkpoint, worldcheck_project, skip_reasons=skips,
                probe=probe))
            ledger_rows = list(wc_stats.pop(worldcheck.LEDGER_KEY, ()))
        except Exception:
            wc_stats = None
            ledger_rows = []
            skips = []
            probe = {}
    # D10.4: sessions of THIS project that were refused for an unproven events
    # ledger and are waiting on a repair. Own bucket only; silent once the
    # ledger reads again, when they are ordinary healable failures.
    try:
        admission = ledger.admission_notes(
            store.project_bucket(project) or "")
    except Exception:  # noqa: BLE001 - a log it cannot read is no note
        admission = ()
    if admission:
        notes = display.merge_notes(notes, admission)
    # #1328: a serialize of this project is live, so a fresher checkpoint is
    # being written. It is a fact about the project's store, not about one
    # route, so it rides the preparation every entrance shares. The teammate
    # blocks (`stamps=False`) print no notes of their own. Fail-open like the
    # admission note: an advisory line never costs the briefing.
    if stamps:
        try:
            pending = pending_serialize_note(project, now)
        except Exception:  # noqa: BLE001 - a liveness read it cannot make is no note
            pending = None
        if pending:
            notes = display.merge_notes(notes, (pending,))
    if stamps:
        # A location no bucket is bound to: a moved project and a new one look
        # the same from here, so the one fixed line says so and sends the
        # question to the user. Fail-open like the other advisory lines.
        try:
            unbound = identity.is_unbound(project)
        except Exception:  # noqa: BLE001 - an advisory line never costs the briefing
            unbound = False
        if unbound:
            notes = display.merge_notes(
                notes, (marks.warning(identity.UNBOUND_NOTICE),))
        try:
            split = identity.has_split_bucket(project)
        except Exception:  # noqa: BLE001 - advisory, like the line above
            split = False
        if split:
            notes = display.merge_notes(
                notes, (marks.warning(identity.SPLIT_NOTICE),))
    if stamps and isinstance(checkpoint, dict):
        # The gap a dropped extraction call left is a fact about the body the
        # reader is shown, so it rides the same notes as the other head lines.
        gap = coverage_note(checkpoint)
        if gap:
            notes = display.merge_notes(notes, (gap,))
    # Query this response's checkout, never the process-wide refusal history.
    # The requested project owns this diagnostic even when its memory body
    # falls back to another project. Named buckets have no checkout to query.
    if hostgit.posture() is hostgit.Posture.SEALED:
        project_dir = config.resolve_project_dir(project)
        if project_dir and os.path.isabs(project_dir):
            checkout = hostgit.project(project_dir)
            if isinstance(checkout, hostgit.Refused):
                # repr escapes controls in config subsections and paths.
                # Bound foreign fields before charging this protected note
                # to the shared allocator. Put it before the note cap so a
                # busy ledger cannot hide unavailable Git evidence.
                room = display.shorten(repr(project_dir), 120)
                reason = display.shorten(repr(checkout.reason), 200)
                warning = marks.warning(
                    f"Git-backed reads unavailable for {room}: "
                    f"checkout refused ({reason}).")
                notes = display.merge_notes((warning,), display.all_notes(notes))
    handoff = None
    if stamps:
        # Fail-open like the view's reads: a broken events file must never
        # take the briefing down. Keyed on the REQUESTED project, not on the
        # body served (a global-fallback body is another project's).
        try:
            handoff = store.active_handoff(project)
        except Exception:  # noqa: BLE001 - the baton is advisory, never the briefing
            handoff = None
    return Annotated(
        checkpoint, opened.withheld, snap.resolutions, stale_items, wc_stats,
        ledger_rows, opened, snap, opened.suppressed,
        sum(1 for w in opened.withheld if w.reason == "quarantine"),
        notes, opened.fell_back, tuple(skips), note, handoff,
        worldcheck_probe=(probe.get("attempted", 0), probe.get("eligible", 0)))


def prepare(project, now, *, live: bool = True, worldcheck_project=None,
            route=None, stamps: bool = True, opened=None,
            read=None) -> Annotated:
    """The one preparation every briefing host shares (the CLI brief, the MCP
    tool, the Hermes hook, `api.render_briefing`): `prepare_view`, plus the
    furniture every plain host prints.

    #1402: `Annotated.furniture` (rulings, the decision count, the four
    request panels) and `version_note` are built here, once. The panels' gate
    (I2) is "a briefing read (`stamps`) of a project PATH that is the caller's
    own bucket", whatever body was served: a fallback changes which BODY
    prints, never whose LEDGER the panels read. A slug names another bucket
    and a `read` that is not `own` is the read of a foreign path
    (`view.model_read` decides, `ModelRead.own`); neither shows or stamps
    another project's panels. `read` is that decision (`ModelRead`: `own` and
    `cross`); without one the read fails closed, with no panel, no count and no
    stamp, so no entry point can grant by forgetting. A teammate block
    (`stamps=False`) has none. The panels read the same joins, and a sender left out or read around is a note
    of the brief: it joins the notes here, so the brief caps them once."""
    annotated = prepare_view(project, now, live=live,
                             worldcheck_project=worldcheck_project,
                             route=route, stamps=stamps, opened=opened)
    if not stamps:
        return annotated
    gate = (project if read is not None and read.own and project
            and not _is_slug_input(project) else None)
    notes = annotated.notes
    if gate is not None:
        # Fail-open like the panels.
        try:
            notes = display.merge_notes(
                notes, (*requests.join(gate).notes,
                        *requests.sent(gate).notes))
        except Exception:  # noqa: BLE001
            pass
    return annotated._replace(
        notes=notes,
        furniture=_furniture(project, gate, annotated.snapshot, notes, now,
                             cross=bool(read and read.cross)),
        version_note=version_note(annotated.checkpoint),
        drift=_drift(gate, annotated))


def _drift(gate, annotated) -> tuple:
    """The anchored items of the body whose code drifted, or () (#1402 stage 2).

    An anchor is a path relative to the root of the project that wrote it, so
    drift is only meaningful against that project's own checkout. The gate is
    the panels' (I2, `prepare`'s `gate`: a project PATH the read decision
    says is the caller's own) and the body must be that project's, not a
    global-fallback one. It needs a real checkout at the path: a directory git
    does not know is not a place anchors were made against. The checkout is
    asked only once an item carries an anchor, so an ordinary briefing spawns
    nothing. Fail-open like the panels: advisory, never the briefing."""
    checkpoint = annotated.checkpoint
    if (gate is None or annotated.fell_back
            or not isinstance(checkpoint, dict)
            or not anchor.has_anchor(checkpoint)
            or not os.path.isdir(gate)):
        return ()
    try:
        if isinstance(hostgit.project(gate), hostgit.Refused):
            return ()
        return tuple(anchor.drifted(checkpoint, gate))
    except Exception:  # noqa: BLE001
        return ()


def drift_parts(entry) -> tuple[str, str, str]:
    """`(tag, text, name)` of one drifted item, the one place foreign text
    becomes printable: the item text and the anchor name (a checkpoint is
    hand-editable) lose the characters a terminal acts on and sit on one line,
    so a line of the block is always one physical line and a parser can tell
    where it ends. The plain block and the rich panel both print this triple."""
    tag = marks.DRIFT_GONE if entry["kind"] == "hard" else marks.DRIFT_CHANGED
    text = display.one_line(entry["item"].get("text"))
    name = (display.one_line(entry["anchor"].get("qualified_name"))
            or marks.DRIFT_UNANCHORED)
    return tag, text, name


def drift_line(entry) -> str:
    """One drifted item as the block prints it."""
    tag, text, name = drift_parts(entry)
    return f"- [{tag}] {text}  ({name})"


def drift_block(drift) -> str:
    """The plain CODE DRIFT block every plain host prints after the body
    (#1044): a blank line, the title and one line per item, "" when nothing
    drifted. Fixed text, `reserved` against the one budget."""
    if not drift:
        return ""
    return "\n".join(["", marks.DRIFT_TITLE,
                      *(drift_line(d) for d in drift)]) + "\n"


def _furniture(project, gate, snap, notes, now, cross=False) -> Furniture:
    """The one builder of what a briefing prints besides its body (I1):
    the standing rulings (every briefing read, a slug included), and, when
    `gate` names the caller's own project path, the decision count and the
    four request panels with the cards each printed. The sibling joins' notes
    were merged into `notes` already, so a warning the brief carries is said
    once: `drop_repeated_notes` keeps each at its first appearance. Every
    age reads `now` (I8). `cross` is the read's grant to look at other buckets
    (`ModelRead.cross`): the "elsewhere" count is a fact about them, so it is
    only counted with it."""
    rulings = tuple(ruling_lines(project, snap=snap))
    if gate is None:
        return Furniture(None, rulings)
    count = decision_count_line(gate, cross=cross)
    request_lines, request_cards = request_panel(gate, snap=snap)
    verdict_lines, verdict_cards = verdict_panel(gate, snap=snap)
    owed_lines, owed_cards = owed_panel(gate, snap=snap)
    overdue_lines, overdue_cards = overdue_panel(
        gate, snap=snap, shown_ids={c.request_id for c in verdict_cards},
        now_ns=int(now * 1e9))
    request_lines, verdict_lines, owed_lines, overdue_lines = \
        drop_repeated_notes(request_lines, verdict_lines, owed_lines,
                            overdue_lines, notes=notes)
    panels = tuple(PanelBlock(name, tuple(lines), cards)
                   for name, lines, cards in (
                       ("request", request_lines, request_cards),
                       ("verdict", verdict_lines, verdict_cards),
                       ("owed", owed_lines, owed_cards),
                       ("overdue", overdue_lines, overdue_cards)) if lines)
    # The peers line rides in the decision-count block: the same gate (this
    # project's own brief), the same host paths, carrying counts and a ledger
    # note and never a sender's word.
    counted = (tuple(count.split("\n")) if count else ()) + (
        peer_reports.brief_lines())
    return Furniture(gate, rulings, counted, panels)


def version_note(checkpoint) -> str:
    """The format-version drift note (#1044) as one `⚠` line, "" when there
    is nothing to say. Legacy checkpoints (no format_version) render silently
    — nothing to compare (#93). #294: older-than-code is routine schema drift
    (#93); newer-than-code is impossible by construction (PROMPT_VERSION is a
    source constant) and gets distinct wording — see cli._status_health's
    sibling check for the full reasoning. Unparseable versions fail soft into
    the older-style wording. The stamp is a checkpoint field, so it is made
    one printable line and bounded (I6)."""
    fv = (checkpoint or {}).get("format_version") \
        if isinstance(checkpoint, dict) else None
    # `is not None`, not truthy: an absent key (legacy checkpoint, #93) stays
    # silent, but an explicitly stamped "" is a garbage value that still
    # deserves the fail-soft fallback wording below (#294).
    if fv is None or fv == serializer.PROMPT_VERSION:
        return ""
    order = schema.compare_format_versions(fv, serializer.PROMPT_VERSION)
    shown = display.shorten(display.printable(str(fv)), 40)
    if order is not None and order > 0:
        return (f"⚠ checkpoint format {shown} claims a version newer than "
                f"this daimon's {serializer.PROMPT_VERSION} — a checkpoint "
                f"cannot be newer than the code that wrote it, so the stamp "
                f"is unreliable (check for a second daimon install writing "
                f"to this checkpoint dir, or a downgraded install).")
    return (f"⚠ checkpoint format {shown} != current "
            f"{serializer.PROMPT_VERSION} — schema changed; some sections "
            f"may render partially.")


def withheld_trailer(own, team=None) -> list:
    """The advisory lines about what the briefing withheld. Resolved loops
    keep their count and wording; a quarantined item gets its own line, only
    when there is one. `own` is the `Annotated` of the reader's briefing (or
    None), `team` the CLI's teammate counts (`resolved`, `quarantined`) or
    None: teammates are an opt-in CLI fact, so every other host passes none."""
    resolved = (own.suppressed if own else 0) + (team.resolved if team else 0)
    quarantined = ((own.quarantined if own else 0)
                   + (team.quarantined if team else 0))
    trailer = []
    if resolved:
        # #981: the count covers the Teammates section too, and says how
        # many were a teammate's, since `status --suppressed` lists only the
        # reader's own checkpoint.
        note = f"{resolved} {marks.WITHHELD_RESOLVED}"
        if team and team.resolved:
            note += marks.WITHHELD_TEAM.format(n=team.resolved)
        trailer.append(note + invite("daimon status --suppressed",
                                     " — `{}` to list"))
    if quarantined:
        note = f"{quarantined} {marks.WITHHELD_QUARANTINED}"
        if team and team.quarantined:
            note += marks.WITHHELD_TEAM.format(n=team.quarantined)
        trailer.append(note + invite("daimon trust list",
                                     " — `{}` shows them"))
    return trailer


# ---- #79: token budget — section-preserving truncation ----

# A bold-labeled section (**Problem:** / **Root Cause:** / **Fix:** ...) plus
# its immediate continuation line — the load-bearing shape ACB's truncation
# preserved (hierarchical_content_generator:774), without its per-label list:
# any **Label:** counts, so user vocabularies survive too.
_SECTION_RE = re.compile(r"\*\*[^*\n]+:\*\*[^\n]*(?:\n(?![*\s])[^\n]+)?")

_TRUNCATION_MARKER = " …[truncated — full text in checkpoint]"

# When a briefing is over budget, single items longer than this get
# section-preserving truncation before anything is dropped outright.
_ITEM_TRUNCATE_CHARS = 400


def estimate_tokens(text: str) -> int:
    """Honest chars//4 estimate (#79) — no tokenizer dependency, and the error
    margin is fine for a budget whose point is order-of-magnitude control."""
    return len(text) // 4


def _byte_len(text: str) -> int:
    """UTF-8 byte length (#1044): the budget unit. Hosts count characters or
    UTF-16 units, which a byte count never undershoots. A char count
    under-counts: the render carries multi-byte glyphs (section
    signs, arrows, ellipses) that are 2-3 bytes each in UTF-8."""
    return len(text.encode("utf-8"))


def _log_render_size(text: str, budget) -> None:
    """#1044: the rendered byte size and its token estimate, logged at the
    place the budget is applied, so the next drift between "under budget" and
    "still spills" is visible in the log instead of discovered from a host's
    truncated preview. `budget` is the EFFECTIVE byte budget this call used
    (`effective_budget`; a caller such as `render.render_brief` may have
    passed a reduced `max_bytes`), or None when unbounded."""
    log.debug("daimon: briefing rendered %d bytes (~%d tokens estimated, "
              "byte budget %s)", _byte_len(text), estimate_tokens(text),
              budget)


def truncate_preserving_sections(text: str, max_len: int, *, measure=len) -> str:
    """Cut `text` to max_len (per `measure`), keeping **Label:** sections over
    filler: if the labeled sections alone fit, they ARE the truncation; when
    they do not fit the cut still lands INSIDE them, and only a section-less
    text falls back to a blind head-cut of the raw text. Always appends a
    visible marker — silent truncation reads as 'this is everything' when it
    isn't.

    `measure` defaults to `len` (characters, #79's own unit). #1044's final
    byte ceiling passes `measure=_byte_len` instead: same algorithm, same
    marker, counted in UTF-8 bytes so a cut lands where the host's own byte
    count says it should, not a char count away from it. The cut point is
    found by search over `measure(body[:k])` rather than direct index math
    (safe for either unit; the char case still recovers today's exact split
    because `measure=len` is additive one-char-at-a-time).

    #489: the over-budget case used to fall through to the raw head-cut, which
    returned unlabeled preamble and dropped every section it had just found —
    the inverse of the contract, and worst on the longest, most structured
    items. Cutting the joined sections degrades predictably instead: the
    leading label survives, and what is lost is the tail rather than all of it.
    """
    if measure(text) <= max_len:
        return text
    parts = _SECTION_RE.findall(text)
    body = "\n".join(parts) if parts else text
    marker_len = measure(_TRUNCATION_MARKER)
    if parts and measure(body) + marker_len <= max_len:
        return body + _TRUNCATION_MARKER
    limit = max(0, max_len - marker_len)
    lo, hi = 0, len(body)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure(body[:mid]) <= limit:
            lo = mid
        else:
            hi = mid - 1
    return body[:lo] + _TRUNCATION_MARKER


# ---- #693: standing rulings — the always-present positive-polarity section ----

# The section renders at the TOP of the briefing, outside the drop order: a
# ruling is a human-ratified standing constraint, and budget pressure must
# never silently drop the one section whose whole point is that it cannot
# fade. Worst case (a full cap of maximum-length rulings) costs ~17-20% of
# the default 3000-token budget — pinned by test.
_RULING_HEADER = marks.RULINGS_HEADER


class RulingsRead(NamedTuple):
    """The result of one attempt to read standing rulings (#962). `state` is
    exactly one of "unresolved", "no-bucket", "unreadable", "read" — see
    `rulings_read`. `rows` is `[]` for every state but "read". `path` is the
    resolved refutations.jsonl path, or None exactly when `state` is
    "unresolved" — no other combination occurs.

    `rulings_read` never raises; it always returns one of the four states.
    `active_rulings` never raises either, and returns a plain list — a host
    that only wants "do I have anything to enforce" wraps that one, a host
    that must react to WHY an answer came back empty reads this one."""
    rows: list[dict]
    state: str
    path: Path | None


def rulings_read(project_dir=None, *, read=None) -> RulingsRead:
    """The pinned in-process read for standing rulings, sub-0.1ms against
    100ms+ for a `daimon ruling list --json` subprocess (#962). Every row
    matches `active_rulings`'s order: newest-activated first, ties broken on
    refutation_id (the fold keeps no finer stamp).

    `active_rulings` is reimplemented on top of this — the two cannot drift.
    Where it collapsed four distinct facts into one empty list, this names
    them:

    - "unresolved": `refutations._path` returned None, or raised, before a
      ledger path was ever produced — the project could not be identified at
      all (an unrouted call, or `config` itself failing to resolve, e.g. a
      corrupt `~/.daimon/env` file). `path` is None. Checked FIRST: nothing
      downstream is attempted once this fires.
    - "no-bucket": the path resolved, but the project's bucket directory
      does not exist — a mis-resolved `--project`, never written from.
    - "unreadable": the path resolved and the bucket exists, but the read
      could not be vouched for (`jsonl.Read.cannot_scan`: an OS error such as
      permissions, a symlink loop or a directory in the ledger's place, a
      transient failure that outlasted the retries, an undecodable byte), or
      the fold/sort raised over hand-edited
      rows (a stray non-list `anchors`/`evidence` on a hand-built row is one
      way to land here — known, not fixed by this function). `rows` is [].
    - "read": a successful read, including a bucket that simply carries no
      ledger yet (a clean empty read per `bucket_exists`'s own docstring)
      and a ledger whose malformed lines stay skipped and invisible, same
      as always.

    `read` is the `jsonl.read` result of this ledger when the caller (the
    view's snapshot) already holds it, so the file is read once.
    """
    try:
        path = refutations._path(project_dir)
    except Exception:
        return RulingsRead(rows=[], state="unresolved", path=None)
    if path is None:
        return RulingsRead(rows=[], state="unresolved", path=None)
    try:
        if not refutations.bucket_exists(project_dir):
            return RulingsRead(rows=[], state="no-bucket", path=path)
        got = refutations.read_events(project_dir, read=read)
        if got.unscannable:
            return RulingsRead(rows=[], state="unreadable", path=path)
        records = refutations.fold(got.rows)
        rows = [r for r in records.values()
                if r.get("state") == "active" and r.get("polarity") == "ruling"]
        rows.sort(key=lambda r: (int(r.get("activated_order") or 0),
                                 str(r.get("refutation_id") or "")),
                  reverse=True)
    except Exception:
        return RulingsRead(rows=[], state="unreadable", path=path)
    return RulingsRead(rows=rows, state="read", path=path)


class LayerRead(NamedTuple):
    """One layer's ruling read (#1093), in the same four-state vocabulary
    `rulings_read` documents for a project's own bucket ("unresolved",
    "no-bucket", "unreadable", "read"). `layer` is the absolute owning
    directory `config.layer_scopes` named — never a slug, since
    `layer_scopes` only ever names real ancestor directories."""
    layer: str
    rows: list[dict]
    state: str


class LayerRulingsRead(NamedTuple):
    """Per-layer reads for every eligible ancestor of `project_dir` (#1093),
    GLOBAL FIRST (farthest from the project), then progressively nearer —
    the render order `active_rulings` and `ruling_lines` both use.
    `config.layer_scopes` itself returns nearest-first (the order enforcement
    reasons about); this reverses it, once, here.

    Empty for a project with no eligible layers: `config.layer_scopes`
    returned [] (a slug or non-existent path, a tenant-scoped home, a
    project outside home, or simply no ancestor layer at all). Never raises:
    `layer_scopes` already never raises, and the guard here means a future
    change to it cannot reintroduce a crash on this read path either."""
    layers: list[LayerRead]


def layer_rulings_read(project_dir=None) -> LayerRulingsRead:
    try:
        scopes = config.layer_scopes(project_dir)
    except Exception:
        return LayerRulingsRead(layers=[])
    layers = []
    for layer in reversed(scopes):  # nearest-first -> global-first
        read = rulings_read(layer)
        layers.append(LayerRead(layer=layer, rows=read.rows, state=read.state))
    return LayerRulingsRead(layers=layers)


def _own_read(snap):
    """The project's own `RulingsRead` out of a snapshot, so a briefing reads
    the refutations ledger once. None (no snapshot) means "read it"; a
    snapshot whose fold raised (rulings None) reads as unreadable."""
    if snap is None:
        return None
    if snap.rulings is None:
        return RulingsRead(rows=[], state="unreadable", path=None)
    return snap.rulings


def active_rulings(project_dir=None, own=None) -> list[dict]:
    """Every active ruling for the briefing section: every eligible layer's
    active rulings (#1093), global first then progressively nearer, followed
    by the project's OWN active rulings — within each group, newest-
    activated first (ties break on refutation_id — the fold keeps no finer
    stamp). This is the SECTION's order, chosen so the cap slice in
    ruling_lines keeps the newest ratifications within each group;
    `daimon ruling list` and the viewer lane keep refutations.listing's own
    presentation order.

    Every row carries `inherited_from` (#1093): the absolute owning layer
    directory for a layer row, `None` for the project's own row. This is an
    IN-MEMORY tag only — nothing is ever written back into any ledger. A
    layer row carrying a `request_policy` is dropped entirely: the request
    fold and write boundary read only the project's OWN bucket
    (`requests.active_request_policies`), so rendering an inherited policy
    would tell the agent it may do something the write boundary refuses. The
    merged view is deduped by refutation_id, OWN ROW WINS (a ruling promoted
    from a layer into the project itself renders once, with no inherited
    tag) — the project's own read runs LAST here specifically so it always
    overwrites a same-id layer entry already in the merge.

    Fail-open: ANY error — path resolution, read, fold, or sort over
    hand-edited rows, a missing bucket, an unreadable ledger, a layer-walk
    failure — yields [] rather than costing the briefing. `rulings_read` and
    `layer_rulings_read` already catch all of these themselves, but the
    guard here is repeated on purpose: this is the pinned fail-open API
    (#940), and a future change to either sibling must not be able to
    reintroduce a crash here by accident. A host that needs to tell the
    failures apart reads `rulings_read` (own bucket) or `layer_rulings_read`
    (per layer) instead (#962, #1093)."""
    try:
        return _merged_active_rulings(project_dir, own=own)
    except Exception:
        return []


def _merged_active_rulings(project_dir=None, own=None) -> list[dict]:
    combined: dict = {}
    order: list = []

    def _add(row, inherited_from):
        rid = row.get("refutation_id")
        if not rid:
            return
        tagged = dict(row)
        tagged["inherited_from"] = inherited_from
        if rid not in combined:
            order.append(rid)
        combined[rid] = tagged  # last write wins; own is added last below

    for layer in layer_rulings_read(project_dir).layers:
        for row in layer.rows:
            if isinstance(row.get("request_policy"), dict):
                continue  # #1093: an inherited policy grants nothing here
            _add(row, layer.layer)
    for row in (own if own is not None else rulings_read(project_dir)).rows:
        _add(row, None)
    return [combined[rid] for rid in order]


# ---- #1089: code-enforced rulings render as one compact line -------------
#
# A ruling whose authority lives in daimon's own code — a `request_policy`
# the request fold and write boundary enforce (#961 slices 4-5), or an
# `enforce` check the pre-action hook denies against (#943) — costs the same
# render bytes as a prose ruling the agent must actually read, for no
# reason: the agent is bound by it either way. Only these two classes get a
# compact line, built from their own fields, never the human verdict; every
# other ruling (and either of these two when its fields cannot be read
# cleanly) renders its prose exactly as before — the header, the `§ `
# prefix, the over-cap note and the `[<authority>-written]` suffix are
# frozen for that path.

_POLICY_LEGEND = ("  info: answerable from existing artifacts, asks for no "
                  "change or effort; anything else stays work")


def _slug_label(slug) -> str:
    """A short, human-shaped display name for a `request_policy` slug —
    never the raw slug itself (#1089). Reads the same bucket listing
    `daimon projects` does: a stamped `project_name` (#672) when this
    slug's bucket has one. Absent that (a torn bucket, a pre-#672
    checkpoint, or a policy naming a project with no bucket here yet), a
    `store.project_slug`-shaped slug is always a flattened absolute path
    (leading '-', since every real project directory starts with '/'), so
    its last '-'-joined token is at least bounded and human-shaped even
    when it doesn't recover the real directory name; anything else (a
    short mnemonic slug — `_POLICY_SLUG_RE` allows one, and a hand-ratified
    grant may name one directly) is already a label and passes through."""
    slug = str(slug or "")
    for row in store.list_buckets():
        if row.get("slug") != slug:
            continue
        name = (row.get("checkpoint") or {}).get("project_name")
        if isinstance(name, str) and name.strip():
            return name.strip()
        break
    if not slug.startswith("-"):
        return slug
    return slug.rsplit("-", 1)[-1] or slug


def _policy_line(policy) -> str | None:
    """One compact line for a `request_policy`-carrying ruling, or None when
    its fields don't parse as one of the two ratified shapes (#961) — the
    caller falls back to prose rather than rendering nothing."""
    verb = policy.get("verb")
    kind = policy.get("kind")
    by = policy.get("by")
    if by != "agent" or not kind:
        return None
    if verb == "open":
        to = policy.get("to")
        if not to:
            return None
        return f"{RULING_MARK} policy: agent may open {kind} asks → {_slug_label(to)}"
    if verb == "accept":
        sender = policy.get("sender")
        if not sender:
            return None
        return (f"{RULING_MARK} policy: {_slug_label(sender)}'s agent may accept "
                f"{kind} asks here")
    return None


def _check_line(row, check) -> str | None:
    """One compact line for an `enforce` check-carrying ruling, but only
    when THIS briefed host actually delivers `enforce` for it — otherwise
    None, so the caller falls back to the full prose (#1089).

    The host is read from `config.capture_host()`, the same trusted hint
    capture already forwards (#594) — a capture-invoking hook now tags the
    `daimon brief` subprocess with its own host name the identical way it
    already tags its own session-end capture. `checks_host.PROFILES.get`
    on an unknown or absent host, and `mode_for` on a missing profile, both
    resolve to `unsupported` by construction — Windsurf (`unsupported`),
    Kimi (no profile at all) and an undeterminable host all fall through
    to prose here with no special-casing."""
    if check.get("intent") != "enforce":
        return None
    profile = checks_host.PROFILES.get(config.capture_host() or "")
    if checks_host.mode_for(profile, "enforce") != "enforce":
        return None
    subject = str(row.get("subject") or "").strip()
    ruling_id = str(row.get("refutation_id") or "").strip()
    if not subject or not ruling_id:
        return None
    return (f"{RULING_MARK} enforced: {subject}"
            + invite(f"daimon ruling show {ruling_id}", " ({})"))


def _compact_line(row):
    """`(line, class)` for a code-enforced ruling that rendered compact, or
    `(None, None)` to fall back to its prose. Policy first, then an
    enforced check (a ruling is not expected to carry both, but nothing
    here assumes it can't); either lookup failing outright — a malformed
    hand-edited field, a filesystem read inside `_slug_label`, a broken
    host lookup — is caught here so ONE ruling's bad data degrades to its
    own prose line rather than dropping the whole section (#940's fail-open
    posture, held per-row instead of per-section for this one path)."""
    policy = row.get("request_policy")
    if isinstance(policy, dict):
        try:
            line = _policy_line(policy)
        except Exception:
            line = None
        if line is not None:
            return line, "policy"
    check = row.get("check")
    if isinstance(check, dict):
        try:
            line = _check_line(row, check)
        except Exception:
            line = None
        if line is not None:
            return line, "check"
    return None, None


def _layer_suffix(row) -> str:
    """The `[from ~/work]` render tag for an inherited row (#1093), in the
    style of the existing `[<authority>-written]` suffix — "" for a project's
    own row (`inherited_from` is `None`). When both suffixes apply they
    render in a PINNED order, authority first: `§ verdict  [agent-written]
    [from ~/work]` — a future change to this order must update both this
    function and the echo filter's key-building in store.py, which mirrors
    it exactly."""
    inherited_from = row.get("inherited_from")
    if not inherited_from:
        return ""
    return f"  [from {config.home_relative(inherited_from)}]"


def _is_slug_input(project_dir) -> bool:
    """True when `project_dir` names a bucket SLUG rather than a directory
    path (#1093) — `brief --slug` and MCP `daimon_brief(slug=...)` pass a
    bare slug straight through as `project_dir`.

    Mirrors `config.resolve_project_dir`'s own `looks_like_path` test (a
    path SEPARATOR, not disk existence): a real `store.project_slug`-shaped
    slug never contains one (it is a flattened absolute path, `os.sep`
    replaced throughout), while every directory path does, whether or not it
    exists on THIS filesystem. Existence cannot be the test — the suite (and
    production callers routing by an as-yet-uncreated project path) pass
    plenty of well-formed absolute paths that name no real directory, and
    `layer_scopes` already answers [] for those on its own terms without
    this function calling them a slug. Never raises (an `os` failure reads
    as "not a slug", the same silence every other layer-read failure gets
    here)."""
    if not project_dir:
        return False
    try:
        text = str(project_dir)
        looks_like_path = (os.sep in text
                           or (os.altsep is not None and os.altsep in text))
        return not looks_like_path
    except Exception:
        return False


def _inherited_notes(project_dir) -> list[str]:
    """The loud, but never section-costing, notes about the layer walk
    (#1093): a slug can never resolve one (`layer_scopes` always answers []
    for a slug, and a silent [] would read as "no layers exist" rather than
    "layers were never even asked"); an unreadable layer ledger costs that
    layer's rows but is never silent either. Both render ONLY when the
    caller already decided the section renders at all — an empty section
    stays empty furniture-free, per #940."""
    if _is_slug_input(project_dir):
        return ["  (inherited rulings not resolved for a slug)"]
    try:
        layers = layer_rulings_read(project_dir).layers
    except Exception:
        return []
    notes = []
    for layer in layers:
        if layer.state not in ("read", "no-bucket"):
            notes.append(f"  (inherited rulings from "
                        f"{config.home_relative(layer.layer)} unreadable)")
    return notes


def _manifest_enforce_lines(project_dir, rendered_ids: set) -> list[str]:
    """One compact line per `checks_runtime.armed_for(project_dir)` manifest
    entry whose ruling id is not already in `rendered_ids` (#1093).

    Returns EVERY matching entry, uncapped — the caller (`ruling_lines`)
    gives these lines only the room left under `DAIMON_RULING_CAP` after the
    ledger rows and folds the rest into the same over-cap count: a manifest
    line is still one ruling in force against the cap, not a bonus outside
    it.

    This is the worktree case: `config.layer_scopes` never treats anything
    inside a git working tree as a layer, so a worktree's ledger walk never
    sees the parent repo's rulings at all — but the pre-action hook still
    enforces them there, because `armed_for` matches by directory PREFIX,
    with no git awareness. Reading the manifest directly is how this section
    stays honest about what actually fires in a worktree, without re-walking
    layers (`refutations.listing` — and therefore `checks_sync._wanted` — must
    keep its own un-widened default, or a child sync would arm the same
    check a second time under its own root).

    Gated on the SAME host check `_check_line` uses (`config.capture_host()`
    delivering `enforce` per `checks_host`): a manifest entry carries no
    verdict prose to fall back to, only structural fields (`match`,
    `project_dir`, `ruling_id`) that were always meant for a hook to read,
    so a host that does not deliver `enforce` sees no line here at all,
    never a fallback. Filtered to `intent == "enforce"` — a `warn` or
    `record-only` check blocks nothing, so a worktree missing one is lower
    stakes than the enforce case this exists for. Fail-open throughout: `[]`
    on any failure, and one bad entry is skipped rather than dropping the
    rest."""
    try:
        if not isinstance(project_dir, str) or not project_dir:
            return []
        if not (os.path.isabs(project_dir) and os.path.isdir(project_dir)):
            return []
        profile = checks_host.PROFILES.get(config.capture_host() or "")
        if checks_host.mode_for(profile, "enforce") != "enforce":
            return []
        # The path resolved through config, not left to checks_runtime: the
        # runtime has its own env reader (a hook mirror) that knows nothing of
        # a settings override, so under a sandbox it would read the real dir.
        manifest = checks_runtime.load_manifest(
            config.checks_dir() / checks_runtime.MANIFEST_NAME)
        entries = checks_runtime.armed_for(project_dir, manifest)
    except Exception:
        return []
    lines = []
    for entry in entries:
        try:
            if not isinstance(entry, dict) or entry.get("intent") != "enforce":
                continue
            ruling_id = str(entry.get("ruling_id") or "")
            if not ruling_id or ruling_id in rendered_ids:
                continue
            match = display.one_line(entry.get("match"))
            root = display.one_line(entry.get("project_dir"))
            if not match or not root:
                continue
            lines.append(f"{RULING_MARK} enforced from {config.home_relative(root)}: "
                        f"{match}  [{ruling_id}]")
            rendered_ids.add(ruling_id)
        except Exception:
            continue
    return lines


def ruling_lines(project_dir=None, *, snap=None) -> list[str]:
    """The section's rendered lines ([] when there is nothing at all to show
    — the section is skeleton furniture, but empty furniture is noise).
    Verdict, never subject, for a PROSE ruling: the verdict IS the rule text
    (cli._print_ruling's contract, one vocabulary across surfaces). A
    code-enforced ruling (#1089: a `request_policy` or an `enforce` check
    this host delivers) renders a compact line from its own fields instead
    — see `_compact_line` — plus one fixed legend line, once, when at least
    one policy ruling rendered compact.

    #1093: layer rulings (`active_rulings` — global first, then
    progressively nearer, then the project's own) render before the
    project's own, each layer row suffixed `[from ~/work]` (`_layer_suffix`)
    — an inherited `request_policy` row never reaches here at all
    (`active_rulings` drops it). After the ledger rows, one compact line per
    manifest entry `checks_runtime.armed_for` finds for this directory whose
    id was not already rendered (`_manifest_enforce_lines`) — this is what
    keeps a WORKTREE (never a layer) honest about a parent repo's enforce
    checks even though its ledger walk cannot see them. A manifest line is
    still one ruling against DAIMON_RULING_CAP: it gets only the room left
    after the ledger rows, and whatever does not fit folds into the same
    over-cap count as a withheld ledger row, never rendered as a free bonus
    outside the cap. The section renders when EITHER the ledger rows or the
    manifest lines are non-empty — a worktree with an empty ledger but an
    armed parent check is not "nothing to show" — and only then do the
    loud-but-non-costing notes (`_inherited_notes`: an unreadable layer, or
    a slug that resolves no layers at all) get a line.

    Backstops, both LOUD: more actives than DAIMON_RULING_CAP — a
    hand-edited ledger, or simply LOWERING the cap after activations, a
    supported move the cap guard's own error text invites — renders the
    cap's worth PLUS a note naming how many were withheld, ledger rows and
    manifest lines combined (a silent truncation of human-ratified
    constraints, or of what actually fires in a worktree, is the one
    failure this section must never have; the note points at `daimon ruling
    list --inherited`, the flag #1095 ships, since the withheld count can
    include inherited rows too); a hand-edited verdict longer than the
    write-time bound is clipped with a visible marker; an empty verdict
    renders nothing. Non-human `text_authored_by` is labeled with its own
    AUTHORITY word (agent / mechanical — CHANNEL_AUTHORITY's vocabulary,
    cli._print_ruling's own label) even after human ratification — who
    wrote the words survives who approved them. Neither the authority
    suffix, the layer suffix, nor the cap counts the code-enforced classes
    any differently: a compact ruling is still one ruling against the cap."""
    rows = [r for r in active_rulings(
                project_dir, own=_own_read(snap))
            if str(r.get("verdict") or "").strip()]
    if rows:
        # The one mask policy: the standing rulings are human-ratified
        # furniture, so a closed trust ledger does not blank them (the
        # refutations columns are `False` in view.MASK_POLICY), but a whole
        # value that is forgotten is blank and a quarantined one the marker.
        # The empty-verdict filter above looks at the raw rule, so a forgotten
        # verdict leaves its row in place, blank.
        from . import view
        rows = view.masked(project_dir, "refutations.jsonl", rows, snap=snap)
        # A ruling line is one physical line whatever the row holds: the
        # masked rows are copies, flattened once here for every column the
        # lines below print (verdict, subject, policy kind).
        rows = [display.line_tree(row) for row in rows]
    try:
        cap = config.ruling_cap()
    except Exception:
        return []
    shown, over = rows[:cap], rows[cap:]
    rendered_ids = {str(row.get("refutation_id")) for row in shown}
    manifest_all = _manifest_enforce_lines(project_dir, rendered_ids)
    if not shown and not manifest_all:
        return []
    # The manifest lines share the SAME cap as the ledger rows: they get
    # whatever room the ledger rows left, and anything past that room folds
    # into the over-cap count below rather than rendering uncapped.
    room = max(0, cap - len(shown))
    manifest_lines, manifest_over = manifest_all[:room], manifest_all[room:]
    total_over = len(over) + len(manifest_over)
    lines = [_RULING_HEADER]
    lines.extend(_inherited_notes(project_dir))
    policy_rendered = False
    for row in shown:
        # a withheld enforcement value must not read as a complete rule
        ratified_tag = ("  [not as ratified]"
                        if row.get("as_ratified") is False else "")
        suffix = ratified_tag + _layer_suffix(row)
        compact, cls = _compact_line(row)
        if compact is not None:
            lines.append(compact + suffix)
            if cls == "policy":
                policy_rendered = True
            continue
        verdict = str(row.get("verdict") or "")
        if len(verdict) > refutations._MAX_RULING_TEXT:
            verdict = verdict[:refutations._MAX_RULING_TEXT] + "…"
        authored = row.get("text_authored_by")
        authored_suffix = (f"  [{authored}-written]"
                          if authored and authored != "human" else "")
        lines.append(f"{RULING_MARK} {verdict}{authored_suffix}{suffix}")
    if policy_rendered:
        lines.append(_POLICY_LEGEND)
    lines.extend(manifest_lines)
    if total_over:
        plural = "s" if total_over != 1 else ""
        lines.append(f"  (+{total_over} active ruling{plural} over cap"
                     + invite("daimon ruling list --inherited",
                              " — {} shows all") + ")")
    return lines


# ---- #766 slice 5: the one-line decision count ------------------------------
#
# Registered as its own governed public string family — not a heading, not a
# panel: "N decisions waiting on you here (M elsewhere) - daimon decide".
# `here` is exactly what bare `daimon decide` lists (`pending.queue`);
# `elsewhere` is the sum of `pending.foreign_counts` — an INTEGER fold, never
# `foreign_queues` (the text path scar 0055 forbids on this surface). Frozen
# tokens: "decisions waiting on you", "here", "elsewhere", "- daimon decide".

_DECISION_COUNT_LINE_PLURAL = marks.DECISION_COUNT_PLURAL
_DECISION_COUNT_LINE_SINGULAR = marks.DECISION_COUNT_SINGULAR


def decision_count_line(project_dir=None, *, cross: bool = False) -> str | None:
    """The #766 slice 5 count line, or None when there is nothing to say.

    `here` reads `pending.queue` (this project's own backlog); `elsewhere`
    reads `pending.foreign_counts`, SKIPPED ENTIRELY unless the read's grant
    to look at other buckets (`cross`, `ModelRead.cross`) is set: a tenant
    scoped home grants none, and a model surface grants it only with
    DAIMON_MODEL_CROSS_PROJECT, so a host that must not learn that other
    buckets exist never has the call made, not merely its rendering. Zero-both is silence: both counts zero renders no line; a
    zero `here` with a nonzero `elsewhere` still renders. Fail-open like the
    panels around it, each half INDEPENDENTLY: a broken `here` read yields
    None (the line has nothing honest to say without it), but a broken
    `elsewhere` read degrades to 0 rather than discarding a perfectly good
    `here` count — one lane's failure must not blank the whole line.

    `project_dir` here follows the panels' gate, not the rulings section's:
    `_furniture` passes the gate project (#1402, I2), so this line is absent
    on a slug and on a read of another project's bucket — same posture as
    every panel in this family (this is content ABOUT another bucket's
    existence, just as a count, not a record read directly off it).

    The line's exact wording and scope are frozen; a change to either routes
    through the project's public-vocabulary process, not a local edit here.
    """
    if project_dir is None:
        return None
    try:
        # A count of rows, no text rendered: the lanes skip the prose masking
        # (and the judge) so a masker that fails can never break the briefing
        # count, and this path takes no new judge call.
        here = len(pending.queue(project_dir=project_dir,
                                 masked=False)["rows"])
    except Exception:
        return None
    elsewhere = 0
    notes: tuple = ()
    if cross:
        try:
            got = pending.foreign_counts_typed(project_dir=project_dir)
            elsewhere, notes = sum(got.counts.values()), got.notes
        except Exception:
            elsewhere = 0
    if here == 0 and elsewhere == 0:
        # #1132 PR 10a: other projects left out are said even when nothing
        # was counted (the note stands alone).
        return "\n".join(notes) or None
    suffix = (marks.DECISION_ELSEWHERE.format(n=elsewhere)
              if elsewhere else "")
    template = (_DECISION_COUNT_LINE_SINGULAR if here == 1
                else _DECISION_COUNT_LINE_PLURAL)
    template = pick(template, (marks.DECISION_COUNT_SINGULAR_BARE if here == 1
                               else marks.DECISION_COUNT_PLURAL_BARE),
                    "daimon decide")
    return "\n".join([template.format(n=here, elsewhere=suffix), *notes])


# ---- #694 PR 2: the recipient-side request panel ---------------------------

# Ruling-shaped (D2): always-present, skeleton furniture, capped and loud on
# overflow — never a section budget pressure is allowed to quietly thin out.
_REQUEST_PANEL_HEADER = marks.REQUEST_PANEL_HEADER

# An `ask` can be up to `requests.MAX_TEXT_CHARS` (2000 chars); the panel line is
# meant to be skimmable, not the full record — `daimon request inbox` has the
# rest. Same display-cap idiom as `_truncate_agent_claim` above, and the
# reason the worst-case-cap test can bound the section's cost at all.
# #1127: the bound and the cut live in `requests.short_ask` so the decide
# headline and the hook inject lines share this single limit.
_REQUEST_ASK_CHARS = requests.ASK_CHARS


def _truncate_request_ask(ask: str) -> str:
    return requests.short_ask(ask)


def _field(value) -> str:
    """A foreign field as one printable physical line (I6): a panel prints
    text a peer (or an edited ledger line) wrote, and a line break inside it
    would let that text start a line of its own, a ruling, an item or a
    header, in any reader of the briefing. Bounded here, at the one place
    every panel line is built, so no panel carries its own."""
    return display.one_line(value)


def request_panel_lines(project_dir=None, *, snap=None) -> list[str]:
    """The lines of `request_panel`; see it."""
    return request_panel(project_dir, snap=snap)[0]


def _masked_rows(project_dir, ledger: str, rows, snap) -> list:
    """The panel's rows as a reader may see them, through the one policy
    (`view.masked`): a forgotten whole value is blank, a quarantined one the
    withheld marker, and a request row is also judged by the buckets it names.
    Read once, here, so no panel has a mask of its own."""
    from . import view
    return view.masked(project_dir, ledger, rows, snap=snap)


def request_panel(project_dir=None, *, snap=None):
    """The recipient-side panel as `(lines, cards)`: its rendered lines ([]
    when nothing is addressed to this project, or `project_dir` is None — the section is
    skeleton furniture, but empty furniture is noise).

    Fail-open like `ruling_lines`: ANY error from the composer yields []
    rather than costing the briefing. `project_dir` is the project whose
    ledger is read: `_furniture` is the one caller and decides whether this
    read is the caller's own bucket (#1402, I2); this function never
    inspects route or surface on its own.

    #961 slice 3: sourced from `requests.decision_renderable`, not
    `inbox_renderable` — this panel's own header calls it "Requests waiting
    on you", and `decision_renderable` composes exactly the asks that wait
    on a person (an `info` ask included: its recipient's agent may answer it
    only after an accept its own person consented to). `inbox_renderable`
    itself has no production
    caller left as of review round 1: `request inbox` reads
    `requests.inbox_listing`, and the cards this returns are exactly the
    rows it printed, so the brief stamps `surfaced` for those and no other
    (stamping a card that was never actually shown would give `is_stale` a
    phantom anchor). `inbox_renderable` is kept as
    the unfiltered, every-kind composer several tests still exercise
    directly, and for a future consumer that wants every kind capped
    without the decision-only narrowing."""
    if project_dir is None:
        return [], ()
    try:
        entry = requests.decision_renderable(project_dir=project_dir)
    except Exception:
        return [], ()
    rows = entry.get("rows") or []
    # #1132 PR 10a: `sender-skipped`, the one note of the join, ends this
    # panel (and stands alone when every sender was left out).
    notes = list(entry.get("notes") or ())
    if not rows:
        return notes, ()
    cards = [Card(row["request_id"], requests.needs_surfaced_stamp(row))
             for row in rows]
    rows = _masked_rows(project_dir, "requests.jsonl", rows, snap)
    lines = [_REQUEST_PANEL_HEADER]
    for row in rows:
        # An `info` ask waits here too, until a person accepts it or a
        # ruling of this project lets its agent; the marker says which kind.
        marker = "  [blocking]" if row.get("blocking") else ""
        if row.get("kind") == "info":
            marker = "  [info]" + marker
        # #978: read from the folded row only, placed after the truncated
        # ask so the id stays in its own span.
        claim_marker = "  [done claimed]" if row.get("done_pending") else ""
        lines.append(f"→ {row['request_id']}  "
                     f"{requests.headline(row)}"
                     f"{marker}{claim_marker}")
        lines.append(f"  From: {_field(row.get('from_label')) or 'an unnamed project'}")
        severity = requests.severity_line(row)
        if severity:  # #1348: nothing at all for a default severity
            lines.append(severity)
    overflow = entry.get("overflow") or 0
    if overflow:
        plural = "s" if overflow != 1 else ""
        lines.append(f"  (+{overflow} more waiting{plural}"
                     + invite("daimon request inbox", " — {}") + ")")
    lines.extend(notes)
    return lines, tuple(cards)


# ---- #885: the recipient-side owed panel ------------------------------------

# Registered and frozen the same way the two headings above are (§3 amendment
# 2026-08-27). The wording says OWE deliberately: an item here is not a
# decision waiting on the human, it is work this project already agreed to.
_OWED_PANEL_HEADER = marks.OWED_PANEL_HEADER


def owed_panel_lines(project_dir=None, *, snap=None) -> list[str]:
    """The lines of `owed_panel`; see it."""
    return owed_panel(project_dir, snap=snap)[0]


def owed_panel(project_dir=None, *, snap=None):
    """#885: the recipient's OWED panel as `(lines, cards)` ([] when this
    project owes nothing, or `project_dir` is None). Same posture as the two
    panels around it: fail-open, skeleton furniture, never silently
    truncated over RENDER_CAP. The cards carry no `surfaced` stamp (`stamp`
    False): an owed ask has its own per-session `owed_delivered`, written by
    request-inject.

    A third panel rather than more rows in `request_panel_lines`, because the
    verb differs and the reader must not have to infer which from a glyph: an
    undecided ask offers accept and reject, an owed one offers `done`. The
    closing line names that verb for the same reason the inbox panel names
    its own surface."""
    if project_dir is None:
        return [], ()
    try:
        entry = requests.owed_renderable(project_dir=project_dir)
    except Exception:
        return [], ()
    rows = entry.get("rows") or []
    notes = list(entry.get("notes") or ())
    if not rows:
        return notes, ()
    cards = tuple(Card(row["request_id"], False) for row in rows)
    try:
        rows = loops_read.with_blockers(rows, project_dir)
    except Exception:  # fail-open furniture: the panel without the mark
        pass
    rows = _masked_rows(project_dir, "requests.jsonl", rows, snap)
    lines = [_OWED_PANEL_HEADER]
    for row in rows:
        # #961 slice 2: same marker, same posture as `request_panel_lines`.
        kind_marker = "  [info]" if row.get("kind") == "info" else ""
        marker = "  [blocking]" if row.get("blocking") else ""
        # #1516: what this project itself waits on before it can do the
        # ask, derived at read (`requests.owed_renderable`); only the
        # unreleased blockers are named, so a released one leaves no mark.
        waits = [b["id"] for b in row.get("blocked_by") or ()
                 if b["state"] not in loops_read.RELEASED_STATES]
        if waits:
            marker += f"  [waiting on {', '.join(waits)}]"
        lines.append(f"✓ {row['request_id']}  "
                     f"{requests.headline(row)}"
                     f"{kind_marker}{marker}")
        lines.append(f"  From: {_field(row.get('from_label')) or 'an unnamed project'}")
        severity = requests.severity_line(row)
        if severity:  # #1348: nothing at all for a default severity
            lines.append(severity)
    overflow = entry.get("overflow") or 0
    if overflow:
        lines.append(f"  (+{overflow} more owed"
                     + invite("daimon request inbox", " — {}") + ")")
    lines.append("  " + pick(requests.CLOSE_RULE_SHORT, marks.OWED_CLOSE_BARE,
                               "daimon request done"))
    lines.extend(notes)
    return lines, cards


# ---- #694 PR 3: the sender-side verdict panel -------------------------------

_VERDICT_PANEL_HEADER = marks.VERDICT_PANEL_HEADER

# Mirrors cli/request.py's _MARKS glyph-per-state — a separate small table
# rather than an import, because briefing.py must not depend on the cli
# package (the dependency runs the other way: cli imports briefing/render).
_VERDICT_MARKS = {"needs-info": "?", "accepted": "✓", "rejected": "×",
                  "done": "✔"}


def verdict_panel_lines(project_dir=None, *, snap=None) -> list[str]:
    """The lines of `verdict_panel`; see it."""
    return verdict_panel(project_dir, snap=snap)[0]


def verdict_panel(project_dir=None, *, snap=None):
    """The sender-side panel as `(lines, cards)`: its rendered lines ([] when
    nothing this project sent has been decided yet, or `project_dir` is None). Same posture as
    `request_panel_lines`: fail-open, skeleton furniture, never silently
    truncated over RENDER_CAP. `project_dir` is the project whose ledger is
    read, the same caller contract (`_furniture`, I2).

    #961 slice 2: deliberately carries no `kind` marker. This panel reports
    the OUTCOME of a request this project itself sent, and it already chose
    the kind at open time — unlike the two panels above, nothing here is
    deciding how much scrutiny an ask deserves. Mirrors the same call made
    for `cli/request.py`'s `_verdict_inject_lines`."""
    if project_dir is None:
        return [], ()
    try:
        entry = requests.verdict_renderable(project_dir=project_dir)
    except Exception:
        return [], ()
    rows = entry.get("rows") or []
    notes = list(entry.get("notes") or ())
    if not rows:
        return notes, ()
    cards = []
    for row in rows:
        # #1117: one stamp row carries whichever of the epoch and the late
        # reply the brief shows. Decided on the raw row, before the mask: a
        # card is owed for a row the panel rendered, and one renders for every
        # row.
        reply_id = requests.unseen_reply_id(row)
        cards.append(Card(row["request_id"],
                          bool(requests.needs_verdict_surfaced_stamp(row)
                               or reply_id), reply_id))
    rows = _masked_rows(project_dir, "requests.jsonl", rows, snap)
    lines = [_VERDICT_PANEL_HEADER]
    for row in rows:
        state = str(row.get("state") or "")
        mark = _VERDICT_MARKS.get(state, "?")
        # #961 slice 3: an agent-landed accept reads distinctly from a human
        # one on the surface that reports the OUTCOME of an ask this
        # project sent — unlike the `kind` marker slice 2 deliberately left
        # off this panel (the sender already chose the kind), WHO accepted
        # is new information the sender has not seen yet. Read from the
        # folded row's own `accepted_by`, never derived here.
        state_label = requests.verdict_state_label(row, _field(state))
        lines.append(f"{mark} {state_label}  {row['request_id']}  "
                     f"{requests.headline(row)}")
        lines.append(f"  To: {_field(row.get('to')) or '?'}")
        note = str(row.get("note") or "").strip()
        if note:
            lines.append(f"  Note: {_truncate_request_ask(note)}")
        done_evidence = str(row.get("done_evidence") or "").strip()
        if row.get("done_evidence_withheld"):
            lines.append(f"  {requests.WITHHELD_CLAIM_LINE}")
        elif done_evidence:
            lines.append(
                f"  Done: {_truncate_request_ask(done_evidence)}")
        # #1117: ONE capped line (skeleton the trimmer keeps).
        reply_line = requests.latest_reply_line(row)
        if reply_line:
            lines.append(f"  {reply_line}")
    overflow = entry.get("overflow") or 0
    if overflow:
        plural = "s" if overflow != 1 else ""
        lines.append(f"  (+{overflow} more decided{plural}"
                     + invite("daimon request list", " — {}") + ")")
    lines.extend(notes)
    return lines, tuple(cards)


# ---- #1281: the sender-side overdue panel ----------------------------------

_OVERDUE_PANEL_HEADER = marks.OVERDUE_PANEL_HEADER


def overdue_panel_lines(project_dir=None, *, snap=None,
                        shown_ids=frozenset(), now_ns=None) -> list[str]:
    """The lines of `overdue_panel`; see it."""
    return overdue_panel(project_dir, snap=snap, shown_ids=shown_ids,
                         now_ns=now_ns)[0]


def overdue_panel(project_dir=None, *, snap=None, shown_ids=frozenset(),
                  now_ns=None):
    """#1281: the sender's OVERDUE panel as `(lines, cards)` ([] when nothing
    this project sent has sat still past `DAIMON_REQUEST_OVERDUE_DAYS`, or
    `project_dir` is None). Fail-open skeleton furniture like its siblings,
    capped at RENDER_CAP with a counted overflow, ONE line per ask. Its cards
    carry no stamp: the age is derived on read, so it needs none.

    `shown_ids` are the requests the verdict panel printed in this same brief
    (its cards' ids): an accepted or needs-info ask already there is not
    repeated. The line carries the sender's own headline and the recipient's
    slug, the same two things the verdict panel prints; it adds no
    recipient-written text (scar 0055). `now_ns` is the briefing's own clock
    (I8), so the age on the line and the rows chosen read one instant; None
    reads the injected clock."""
    if project_dir is None:
        return [], ()
    now = clock.now_ns() if now_ns is None else now_ns
    try:
        entry = requests.overdue_renderable(project_dir=project_dir,
                                            shown_ids=shown_ids, now_ns=now)
    except Exception:
        return [], ()
    rows = entry.get("rows") or []
    notes = list(entry.get("notes") or ())
    if not rows:
        return notes, ()
    cards = tuple(Card(row["request_id"], False) for row in rows)
    rows = _masked_rows(project_dir, "requests.jsonl", rows, snap)
    lines = [_OVERDUE_PANEL_HEADER]
    for row in rows:
        age = requests.age_seconds(row, now)
        days = int(age // 86_400) if age is not None else 0
        lines.append(f"! {row['request_id']}  {requests.headline(row)}  "
                     f"[{_field(row.get('state')) or 'open'}, {days}d, "
                     f"to {_field(row.get('to')) or '?'}]")
    overflow = entry.get("overflow") or 0
    if overflow:
        lines.append(f"  (+{overflow} more overdue"
                     + invite("daimon request list", " — {}") + ")")
    lines.extend(notes)
    return lines, cards


def drop_repeated_notes(*blocks, notes=()) -> list:
    """The panel blocks with each warning line kept once, at its first
    appearance: the three request panels read the same joins, so a sender
    left out would otherwise be said up to three times in one brief. A
    warning the brief's own `notes` already carry (`prepare` merges the
    joins' notes into them) is dropped from the panels too."""
    seen: set = set(display.all_notes(notes)) | set(notes)
    out = []
    for block in blocks:
        kept = []
        for line in block:
            if line.startswith(WARNING_MARK):
                if line in seen:
                    continue
                seen.add(line)
            kept.append(line)
        out.append(kept)
    return out


def render_plain(b: dict, degraded: bool = False,
                 furniture: Furniture = Furniture(), *,
                 max_bytes: int | None = None,
                 loops_pointer: bool = True, notes=(),
                 reserved: int = 0, handoff=None) -> str:
    """The deterministic briefing text: a thin wrapper over `select` and
    `render_selection` (#1128), kept so its many call sites keep working.

    Under budget this is the full briefing (the decision cap aside). Over it,
    long non-verbatim items shorten first (#30: verbatim is never rewritten),
    then whole candidates drop in the one global order `select` documents,
    each section announcing what it lost. `degraded` (#204) downgrades every
    verbatim label and adds one header note when the receipt is unverifiable.
    The `furniture` (the rulings, the decision count of #766 slice 5 and the
    request panels) is protected.

    One budget: `effective_budget(max_bytes)`, min(brief_max_bytes,
    brief_max_tokens * 4) in UTF-8 bytes, a unit no host limit
    counts fewer of (#1044).
    `max_bytes` overrides the byte side for this call only;
    `render.render_brief` passes the room left once the blocks printed beside
    the body are counted."""
    budget = effective_budget(max_bytes)
    sel = select(b, budget, degraded=degraded, furniture=furniture,
                 loops_pointer=loops_pointer, notes=notes, reserved=reserved,
                 handoff=baton_note(handoff))
    text = render_selection(sel)
    _log_render_size(text, budget)
    return text



# Printed in place of the body when the view is CLOSED (the trust ledger cannot
# be read, so no item can be proven safe to show): the greeting, the ledger
# note and the standing furniture still render, and this line says why the
# items do not.
CLOSED_LINE = ("(daimon: this project's items are withheld while a ledger "
               "above cannot be read.)")


class RenderedBriefing(NamedTuple):
    """The machine briefing and what a host needs to act on it. `state` is
    `briefing` (items rendered), `closed` (the view is closed: greeting,
    notes and rulings, no items), `no-checkpoint` (orientation only), `empty`
    (a checkpoint with nothing worth surfacing) or `unavailable` (the text is
    empty and `notes` names the exception type). `notes` are the ledger-health
    lines and the #1236 imported-history note the text already carries, each
    starting with the warning mark.

    #1279: `worldcheck`, `ledger_rows` and `worldcheck_skips` are what
    `prepare` returned when the caller asked for world evidence (None, () and
    () when it did not run). They are the CALLER's to record: `check` writes
    nothing, so a host that wants the ledger rows commits them through
    `effects_commit.rendered_worldcheck_effects`.

    #1402: `printed` is the manifest of request cards the text printed whole
    (`Printed`), the CALLER's to commit as `surfaced` stamps once the text has
    been delivered (`effects_commit.surfaced_effects`). Nothing is stamped by
    building the text."""
    text: str
    state: str
    notes: tuple
    worldcheck: dict | None = None
    ledger_rows: tuple = ()
    worldcheck_skips: tuple = ()
    worldcheck_probe: tuple = (0, 0)
    printed: Printed = Printed()


def _unavailable(exc: BaseException) -> RenderedBriefing:
    return RenderedBriefing(
        "", "unavailable",
        (f"the briefing could not be prepared ({type(exc).__name__})",))


def _world(annotated) -> dict:
    """The worldcheck fields of a `RenderedBriefing`, from what `prepare`
    returned."""
    return {"worldcheck": annotated.worldcheck,
            "ledger_rows": tuple(annotated.ledger_rows),
            "worldcheck_skips": tuple(annotated.worldcheck_skips),
            "worldcheck_probe": tuple(annotated.worldcheck_probe)}


def handoff_lines(handoff) -> tuple[str, list[str]]:
    """The baton as it is shown: its title (without the colon) and its lines,
    one per non-blank line of the note, every one through `display.printable`
    (a baton is foreign text; a stored row may predate the write-time check).
    The plain block, the rich panel and the parser's inverse all read these."""
    title = handoff_title(handoff.get("tier"),
                          display.one_line(handoff["ts"]))
    lines = [ln.strip() for ln in display.printable(
        str(handoff["note"])).splitlines() if ln.strip()]
    return title, lines


def baton_note(handoff) -> str:
    """The text of the baton as `select` reads it for what the session
    names, "" when there is none."""
    return str(handoff.get("note") or "") if isinstance(handoff, dict) else ""


def handoff_block(handoff) -> str:
    """The baton block every plain host prints first (#523): the title that
    says who wrote it (`marks.handoff_title`), one arrow line per line of the
    baton, and a blank line. "" when there is no baton. The CLI, the MCP tool,
    `api.render_briefing` and the Hermes hook all write it here, and
    `api.parse_briefing` reads it back."""
    if not handoff:
        return ""
    title, lines = handoff_lines(handoff)
    parts = [f"{title}:"]
    parts.extend(f"{HANDOFF_LINE_MARK} {line}" for line in lines)
    return "\n".join(parts) + "\n\n"


# #1402: which entry prints which section of a briefing, one row per section.
# The CLI is `daimon brief` (and so the Claude Code, Codex, Kimi and Gemini
# hooks, which run it), `mcp` the `daimon_brief` tool, `api` the host API's
# `render_briefing` and `hermes` the Hermes hook. A cell says `supported`,
# `opt-in (...)` or `unsupported (...)` with the reason, the way
# `host_mcp_caps.MCP_HOST_CAPS` does for hosts: the explicit row a host-facing
# change owes every entry. A parity test reads both tables, so a section added
# without a row fails.
_ALL = {"cli": "supported", "mcp": "supported", "api": "supported",
        "hermes": "supported"}
_CLI_ONLY = "unsupported (opt-in, CLI only)"
SECTION_CAPS: dict[str, dict[str, str]] = {
    "baton": dict(_ALL),
    "rulings": dict(_ALL),
    "decision_count": dict(_ALL),
    "peers": dict(_ALL),
    "request": dict(_ALL),
    "verdict": dict(_ALL),
    "owed": dict(_ALL),
    "overdue": dict(_ALL),
    "version_note": dict(_ALL),
    "withheld": dict(_ALL),
    "surfaced_stamps": {
        "cli": "supported", "mcp": "supported (after the response is written)",
        "api": "supported (at return; preview_briefing writes none)",
        "hermes": "supported"},
    "anchor_drift": dict(_ALL),
    "teammates": {"cli": "opt-in (--team)", "mcp": _CLI_ONLY,
                  "api": _CLI_ONLY, "hermes": _CLI_ONLY},
}


def machine_brief(target, now, *, loops_pointer: bool, read,
                  worldcheck_project=None) -> RenderedBriefing:
    """The briefing a machine consumer reads (the MCP tool, `render_briefing`):
    the strictly scoped read of `target`, always the deterministic render,
    never the LLM one and never anything a terminal changes.

    Route.OWN is a DECISION here, not a leftover: an agent tool result
    carrying another project's briefing is contamination, and a pre-routing
    store stays read-only for project-scoped surfaces. #1132 PR 7a: the same
    preparation the CLI and Hermes run, so an agent consumer reads the world
    the human brief states. #1279: `worldcheck_project` is the caller's
    explicit opt-in to world evidence (`prepare` still runs it only when
    DAIMON_WORLDCHECK is on, and never on a global-fallback body). Pass it
    only for a read of a project PATH: a named slug has no path, and `gh`
    would answer for the working directory's repo. The stats, ledger rows and
    skips come back on the result for the caller to commit. A view that
    cannot be built is `unavailable`, never an unfiltered briefing; any later
    failure propagates to the caller.

    #1402: the text is `compose`, the layout every plain host shares, so the
    request panels, the decision count, the version note and the withheld
    trailer ride every state. They read `target`'s own ledgers only when it is
    a project path and `read.own` (the read decision, `ModelRead`: a foreign
    path is not own, and `read` has no default, so no entry can grant by
    forgetting). The render is always the deterministic one: the machine paths
    never send a checkpoint to a provider, whatever DAIMON_LLM_BRIEFING says. This commits nothing: `printed` names
    the cards the text showed whole, for the caller to stamp once the text has
    been delivered.

    `loops_pointer` adds the note's `daimon loops` pointer, honest only when
    that command would list this same project: never for a named slug or a
    foreign project."""
    try:
        annotated = prepare(target, now, route=store.Route.OWN,
                            worldcheck_project=worldcheck_project,
                            read=read)
    except Exception as exc:
        return _unavailable(exc)
    checkpoint = annotated.checkpoint
    snap = annotated.snapshot
    if checkpoint is None:
        state = "no-checkpoint"
    elif build(checkpoint) is not None:
        state = "briefing"
    else:
        state = "closed" if snap.closed else "empty"
    # Orientation without content: name the explicit path, leak nothing (#96,
    # machine edition). #899, #1223: the count and the remedy the hint names
    # (daimon_projects, then a slug) are cross-project reads, offered only
    # when the host granted them; otherwise the hint says nothing of other
    # projects.
    orientation = Orientation()
    if state == "no-checkpoint":
        cross = read.cross
        others = len(store.list_buckets()) if cross else 0
        hint = (f"daimon knows {others} project(s) — call daimon_projects "
                "and pass a slug to read one explicitly."
                if others else
                "no projects have checkpoints yet — the first serialized "
                "session creates one." if cross else
                "the first serialized session creates one.")
        orientation = Orientation(
            no_checkpoint=f"no checkpoint for this project. {hint}")
    elif state == "empty":
        orientation = Orientation(
            empty="checkpoint exists but has nothing worth surfacing.")
    composed = compose(annotated, orientation=orientation,
                       loops_pointer=loops_pointer)
    return RenderedBriefing(composed.text, state, annotated.body_notes,
                            printed=composed.printed, **_world(annotated))


@config.reports_refusal
def _read_briefing(project_dir, now, loops_pointer):
    """The shared read of `render_briefing` and `preview_briefing`: the
    resolved target and the machine briefing, never raising."""
    # The read decision is made here, once, from the path as given: own only
    # for the process's own project, so another project's path shows and
    # stamps no panel.
    from . import view
    with identity.operation():  # one scan of the recorded roots per read
        read = view.host_read(None if project_dir is None else str(project_dir))
        target = read.project
        got = machine_brief(target, time.time() if now is None else now,
                            loops_pointer=loops_pointer, read=read,
                            worldcheck_project=target)
    return target, got


def render_briefing(project_dir=None, *, now=None,
                    loops_pointer: bool = False) -> RenderedBriefing:
    """`machine_brief` for a host: resolves `project_dir`, runs the same
    preparation and never raises. A host-facing read answers with a state, so
    every failure becomes `unavailable` with a note naming the exception type.
    `project_dir=None` means DAIMON_PROJECT_DIR, else the working directory.

    This read RECORDS DELIVERY: a host API has no post-write seam, so the
    return is its delivery boundary and the bookkeeping is committed here,
    best effort, after the text is built. With DAIMON_WORLDCHECK on it runs
    world evidence on the resolved project (#1279) and writes the verification
    ledger rows and usage counters; and it stamps `surfaced` on the request and
    verdict cards the text printed whole (#1402), so the sender sees that the
    card reached an agent. A caller that only looks, and will not hand the text
    to an agent, uses `preview_briefing`.

    The bytes are stable under the conditions `api.render_briefing` lists."""
    try:
        target, got = _read_briefing(project_dir, now, loops_pointer)
    except Exception as exc:  # noqa: BLE001 — host reads never raise: the failure is the `unavailable` state
        return _unavailable(exc)
    try:
        from . import effects_commit
        effects_commit.commit(effects_commit.rendered_effects(target, got))
    except Exception:  # noqa: BLE001 — the commit is bookkeeping, never the answer
        pass
    return got


def preview_briefing(project_dir=None, *, now=None,
                     loops_pointer: bool = False) -> RenderedBriefing:
    """`render_briefing` that writes nothing: the same text, the same state
    and the same `printed` manifest, but no `surfaced` stamp and no world
    evidence rows. For a caller that reads a briefing without delivering it to
    an agent. Never raises."""
    try:
        return _read_briefing(project_dir, now, loops_pointer)[1]
    except Exception as exc:  # noqa: BLE001 — host reads never raise
        return _unavailable(exc)


def briefing_text(project_dir=None, *, now=None) -> str:
    """The text of `render_briefing(project_dir, now=now)`, so it records
    delivery too (see there)."""
    return render_briefing(project_dir, now=now).text


def _head_lines(degraded: bool, rulings, notes=()) -> list[str]:
    """The greeting, the #204 degrade note, the notes (#1132 PR 7a: the
    ledger-health lines, and since #1236 the imported-history note first;
    each already starts with a warning sign) and the standing rulings
    block:
    the portion of the render that comes before decision/request/verdict/owed
    panels and the cognitive body. #1044's byte ceiling protects exactly this
    prefix: it is the closest this render gets to a human-ratified constraint
    (rulings) plus the one line every render opens with, and the ceiling must
    never silently eat either. Shared with `render_selection` so the two can
    never drift apart on what "the head" is."""
    parts = [GREETING]
    if degraded:
        # One header note (#204), embedded in the text so the hook-injected
        # briefing carries it too — not just the human-facing CLI render.
        parts.append("")
        parts.append(degrade_note())
    if notes:
        # Charged with the head like the rulings: never a drop candidate, and
        # a machine reader keeps every line as a warning because each starts
        # with the warning sign (the greeting stays the header).
        parts.append("")
        parts.extend(notes)
    if rulings:
        # #693: skeleton furniture at the top, never a drop candidate — the
        # budget loops re-render with the same lines and can only trim the
        # sections below.
        parts.append("")
        parts.extend(rulings)
    return parts


# ---- #1128: one ranked budget — select, then render ----
#
# The briefing used to have a per-section drop order, an unexplained
# never-trimmed set, and a text-level backstop that knew about neither. This
# is the replacement allocation model (design: "Briefing Budget Allocation
# (#1128)", revision 3):
#   * `select` is a PURE function of (annotated items, budget, now). It
#     returns a `Selection`: what is kept, what is dropped, and WHY.
#   * `render_selection` turns a Selection into text; plain and rich output
#     share its section order and its notes.
#   * One byte budget, min(brief_max_bytes, brief_max_tokens * 4).

# Reader-need order, shared by the plain and rich renders (one constant, so
# the two can never drift). Decisions sit above VERIFY in EVERY render.
SECTION_ORDER = ("decisions", "external", "open_loops", "beliefs",
                 "uncertainties", "active_topic", "contradictions")

# The one hand-written map from a presentation section to the checkpoint field
# that feeds it: (section, key) of schema.ITEM_FIELDS. build() splits ONE
# field (open_questions) into "external" and "open_loops" by the
# external_state flag, so both name it. Everything keyed by section that a
# field row can answer is derived from this (and a census test pins that every
# field is reached and every briefable one maps into SECTION_ORDER).
SECTION_FIELD = {
    "decisions": ("working_context", "recent_decisions"),
    "external": ("working_context", "open_questions"),
    "open_loops": ("working_context", "open_questions"),
    "beliefs": ("epistemic_snapshot", "strong_beliefs"),
    "uncertainties": ("epistemic_snapshot", "uncertainties"),
    "active_topic": ("working_context", "active_topic"),
    "contradictions": ("epistemic_snapshot", "contradictions_flagged"),
}

_FIELD_OF = {(f.section, f.key): f for f in schema.ITEM_FIELDS}


def _section_field(section: str) -> schema.ItemField:
    return _FIELD_OF[SECTION_FIELD[section]]


# The item-bearing sections: SECTION_ORDER minus the singleton's section.
_ITEM_SECTIONS = tuple(s for s in SECTION_ORDER
                       if not _section_field(s).singleton)

# build()'s section keys that render a resolve handle — the single source of
# truth both render paths (plain _line below, rich render._rich_brief) and
# `daimon loops` key off of: the sections whose field is briefable.
# Decisions/beliefs/contradictions are valid `daimon resolve` targets too
# (resolve accepts any item id), but are not loop-shaped: stamping a handle
# there would invite resolving settled facts, which is out of this slice's
# scope.
BRIEFABLE_SECTIONS = frozenset(s for s in SECTION_ORDER
                               if _section_field(s).briefable)

SECTION_HEADERS = {
    "decisions": "Decisions made:",
    "external": f"{VERIFY_PHRASE} (state may have changed outside "
                "this session):",
    "open_loops": "Open loops:",
    "beliefs": "Beliefs held:",
    "uncertainties": "Was uncertain about:",
    "contradictions": "Contradictions flagged:",
}

# #78 weights are only ever compared INSIDE a section, never across types.
# A field with no scoring type (contradictions_flagged) falls back to its kind
# word, which is not a TYPE_RULES key, so scoring resolves it to the default
# rules exactly as the hand-kept table did.
_WEIGHT_TYPE = {s: _section_field(s).scoring_type or _section_field(s).kind
                for s in _ITEM_SECTIONS}

# Background content goes before actionable content within a tier.
_BACKGROUND = frozenset({"beliefs", "uncertainties"})

# Where a hidden-items note points. beliefs/uncertainties have no listing
# command, so their notes carry no pointer. `daimon loops --stale` lists what
# the stale rule hid (the `prepare` stale set); a note that also lost items
# for plain budget points at the whole listing, whose rows carry an age.
_NOTE_POINTER = {"external": "daimon loops", "open_loops": "daimon loops"}
_STALE_POINTER_SUFFIX = " --stale"

# When two candidates tie on every key above (equal percentile), the section
# the reader needs least goes first: the old drop order, kept as the tie-break.
_TIE_SECTION_RANK = {"beliefs": 0, "uncertainties": 1, "decisions": 2,
                     "open_loops": 3, "external": 4, "contradictions": 5}

_DECISION_FLOOR = 3
_TEAMMATE_FLOOR = 2
# The panels in print order, with the command that lists what a collapsed
# panel hid.
_PANEL_POINTERS = {"request": "daimon request inbox",
                   "verdict": "daimon request list",
                   "owed": "daimon request inbox",
                   "overdue": "daimon request list"}


def _decision_floor(cap: int) -> int:
    """How many of the newest native decisions are protected: min(3, cap).
    cap == 0 is unbounded, so the plain 3. Protected because the decisions the
    session just made are what a resumed session most needs, and a budget that
    is spent on older carried items must never be allowed to eat them."""
    return _DECISION_FLOOR if not cap else min(_DECISION_FLOOR, cap)


def _is_flagged(item) -> bool:
    """An item carrying an ACTION flag: the reader has something to do about
    it (confirm or reject a claim, a supersede, an amendment, a state change
    worldcheck saw). Flagged items form the top candidate tier: they drop
    last among candidates and never silently. `_worldcheck_confirmed` is not
    a flag, it asks nothing of the reader."""
    if not isinstance(item, dict):
        return False
    wc = item.get("_worldcheck")
    return bool(item.get("_agent_claim") or item.get("_supersede_candidate")
                or item.get("_amend")
                or (isinstance(wc, dict) and wc.get("note")))


def _stale_days_of(item):
    value = item.get("_stale_carried_days") if isinstance(item, dict) else None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _is_anchored(item, anchors) -> bool:
    """An item that names what the session names and is not stale carried:
    a stale item keeps the 7-day rule, so the reader's own words never lift
    an unverified claim past it."""
    return _stale_days_of(item) is None and focus.names(item, anchors)


def _item_age_days(item, now) -> float:
    """Age for the drop key's tie-break only. A stamped stale age wins; else
    first_seen; no parseable stamp (or a future one) is age 0, never an
    error."""
    stale = _stale_days_of(item)
    if stale is not None:
        return stale
    epoch = store._created_epoch(item.get("first_seen"))
    if epoch is None:
        return 0.0
    return max(0.0, (now - epoch) / 86400.0)


def _rank_pcts(items, section, now) -> list[float]:
    """Within-section rank percentile of each item's #78 effective weight,
    0.0 = lightest. Ties share a percentile, so equal weights fall through to
    the age and ordinal keys instead of an arbitrary order."""
    weights = [scoring.effective_weight(i, _WEIGHT_TYPE[section], now)
               for i in items]
    n = len(weights)
    return [sum(1 for other in weights if other < w) / n for w in weights]


class Selection:
    """What `select` decided. `kept` maps each section to its kept items
    (active_topic to its item or None); `dropped` and `reasons` are parallel
    per-section lists, a reason being "cap" (over the decision cap) or
    "budget". `order` is every droppable candidate in drop order, so the
    dropped-for-budget candidates are always a prefix of it. The rest is what
    `render_selection` needs to print the same thing `select` measured."""

    def __init__(self, kept, dropped, reasons, *, order, totals, cap,
                 stale_days, budget, degraded, furniture, panels,
                 overage, now, reserved=0,
                 teammate_blocks=(), teammate_header="", kept_teammates=(),
                 collapsed=False, loops_pointer=True, full_quotes=False,
                 notes=(), imported=False, import_age_days=None,
                 anchors=frozenset()):
        self.kept = kept
        # What the baton and the active topic name (`focus.of`): the items
        # that name one of these were ranked ahead of the flagged tier.
        self.anchors = anchors
        self.notes = tuple(notes)
        # #1236: the body is imported history, and how old its newest
        # session is; the active topic label says so on both renders.
        self.imported = imported
        self.import_age_days = import_age_days
        self.dropped = dropped
        self.reasons = reasons
        self.order = order
        self.totals = totals
        self.cap = cap
        self.stale_days = stale_days
        self.budget = budget
        self.degraded = degraded
        self.furniture = furniture
        self.rulings = list(furniture.rulings)
        self.count_line = furniture.count_line()
        # the panels' lines as printed (collapsed to a count under budget)
        self.panels = panels
        self.overage = overage
        self.now = now
        # parallel to `panels`: "request" / "verdict" / "owed" / "overdue".
        # `printed()` reads what was printed from here, so `surfaced` follows
        # the print.
        self.panel_names = [p.name for p in furniture.panels]
        # the panels printed with their cards, i.e. not collapsed to a count
        self.panel_names_whole = [] if collapsed else list(self.panel_names)
        # Bytes the caller prints beside the body (HANDOFF, version note,
        # drift block, withheld note), charged to the same budget.
        self.reserved = reserved
        self.teammate_blocks = list(teammate_blocks)
        self.teammate_header = teammate_header
        self.kept_teammates = list(kept_teammates)
        # False on any route where `daimon loops` would list a DIFFERENT
        # project than the one briefed (global fallback, --slug): the note
        # then carries no pointer at all.
        self.loops_pointer = loops_pointer
        # The opt-in LLM path must reproduce verbatim quotes whole, so its
        # sizing charges them whole; the deterministic render shows a span.
        self.full_quotes = full_quotes
        # #1132 PR 7b-2: the request and verdict cards of the one read that
        # built the panel lines. What the brief stamps as surfaced follows
        # from `printed()`.
        self.cards = {"request": furniture.cards("request"),
                      "verdict": furniture.cards("verdict")}
        self._lines: dict = {}

    def printed(self) -> Printed:
        """The cards of the panels printed whole: a panel collapsed to a
        count line showed no card, so none of its cards is owed a stamp
        (I4)."""
        whole = {name: (cards if name in self.panel_names_whole else ())
                 for name, cards in self.cards.items()}
        return Printed(self.furniture.project, whole["request"],
                       whole["verdict"])

    def dropped_for(self, section, reason=None):
        return [i for i, r in zip(self.dropped.get(section, []),
                                  self.reasons.get(section, []))
                if reason is None or r == reason]


def effective_budget(max_bytes=None) -> int | None:
    """The ONE byte budget: min(brief_max_bytes, brief_max_tokens * 4). The
    token figure is a chars//4 estimate and bytes are never fewer than chars,
    so a single byte figure is never looser than the token budget it replaces.
    0 or None on a side means that side is unbounded; both unbounded is None.
    `max_bytes` overrides the byte side for one call (a caller that prints
    other blocks beside the body passes the room it has left)."""
    byte_side = config.brief_max_bytes() if max_bytes is None else max_bytes
    token_side = config.brief_max_tokens() * 4
    sides = [s for s in (byte_side, token_side) if s]
    return min(sides) if sides else None


def _collapse_panel(block, pointer) -> list[str]:
    """A request panel reduced to its frozen header and one count line. The
    count is the panel's cards (a join note is not one). A block with no card
    is only notes: there is nothing to cut, so it stays as it is."""
    if not block.cards:
        return list(block.lines)
    return [block.lines[0],
            f"  ({len(block.cards)} cut for budget"
            + invite(pointer, ", see: {}") + ")"]


def _split_decisions(decisions, cap, now, anchors=frozenset()):
    """Apply the decision cap (the per-section limit that used to live in
    build): this session's own decisions first (the chronological tail), the
    room left to carried ones by #78 weight. A decision that names what the
    session names (`anchors`, see `focus`) is taken before the rest of its
    class: after the newest `_decision_floor` natives, which stay protected,
    anchored natives fill the room newest first, then the other natives; the
    room left to carried ones goes to the anchored ones first. With no
    anchors this is the plain tail. Returns (kept_entries, capped_entries),
    each a list of (index, item). cap == 0 is unbounded."""
    entries = list(enumerate(decisions))
    native = [(i, d) for i, d in entries if not _is_carried(d)]
    carried = [(i, d) for i, d in entries if _is_carried(d)]
    if not cap or len(decisions) <= cap:
        return native + carried, []
    floor_n = _decision_floor(cap)
    protected = native[len(native) - floor_n:] if floor_n else []
    older = native[:len(native) - len(protected)]
    by_claim = sorted(reversed(older),
                      key=lambda e: not _is_anchored(e[1], anchors))
    kept_native = sorted(protected + by_claim[:cap - len(protected)])
    room = cap - len(kept_native)
    kept_carried = []
    if room > 0:
        ranked = sorted(carried, key=lambda e: (
            _is_anchored(e[1], anchors), scoring.effective_weight(
                e[1], "recent_decision", now)), reverse=True)
        kept_carried = ranked[:room]
    kept = kept_native + kept_carried
    kept_idx = {i for i, _ in kept}
    capped = [(i, d) for i, d in entries if i not in kept_idx]
    return kept, capped


def select(b: dict, budget, now=None, *, degraded: bool = False,
           furniture: Furniture = Furniture(), reserved: int = 0,
           teammate_blocks=(), teammate_header: str = "",
           loops_pointer: bool = True, full_quotes: bool = False,
           notes=(), handoff: str = "") -> Selection:
    """#1128: decide what the briefing shows. Pure: a function of the
    annotated items in `b`, the byte `budget` (None = unbounded: the decision
    cap still applies, nothing else is dropped) and `now`.

    Protected, charged first and never dropped (they give way only in a fixed
    order when they alone exceed the budget, see below): the greeting, the
    degrade note, the ledger-health `notes`, the `furniture` (standing
    rulings, the decision count and the four request panels, each bounded by
    its own render cap), the
    active topic, the `min(3, cap)` newest native decisions, and the
    per-section count lines. Everything else is a candidate. Candidates drop
    lowest key first, whole items only, in one global order:
      0. items that name what the session names last (`handoff`, the baton's
         text, and the active topic: PR numbers, ids, paths, see `focus`),
         unless stale carried: the reader's own words outrank a flag, and the
         7-day trust rule outranks the reader's words;
      1. action-flagged items last (they ask something of the reader);
      2. stale carried before everything else;
      3. background sections (beliefs, uncertainties) before actionable ones;
      4. carried before native;
      5. within-section #78 weight percentile, lightest first;
      6. on a tie, the section the reader needs least (the old drop order),
         then older first, then position, so output is deterministic.

    Over-budget protected set, in this order: panels collapse to count lines,
    the decision floor drops to one, then one marker line names the overage.
    Greeting, degrade note and rulings are never cut.

    One allocator for everything `daimon brief` prints: `budget` bounds the
    body, `reserved` bytes (HANDOFF, version note, drift block, withheld note,
    never cut) and the teammates block together. `teammate_blocks` are the
    pre-rendered per-teammate texts, newest first; the first two are protected
    (a floor of two, plus the header) and the rest are candidates in the
    background class, dropped before anything actionable and announced.

    Quote length (#1129): the deterministic render shows an evidence quote
    as a bounded span (`display.quote_span`), so that is what it costs. The
    opt-in LLM path must reproduce verbatim quotes whole, so it passes
    `full_quotes=True` and is charged the stored quote. The two paths differ
    in quote length on purpose; this stays pure, no config read."""
    if now is None:
        now = b.get("now") if isinstance(b.get("now"), (int, float)) \
            else time.time()
    cap = config.max_briefing_decisions()
    stale_days = config.stale_days()
    active = b.get("active_topic")
    active = active if isinstance(active, dict) else None
    anchors = focus.of(handoff, active.get("text") if active else None)
    dropped: dict[str, list] = {s: [] for s in _ITEM_SECTIONS}
    reasons: dict[str, list] = {s: [] for s in _ITEM_SECTIONS}
    totals = {}
    entries = {}
    for s in _ITEM_SECTIONS:
        raw = [i for i in (b.get(s) or []) if isinstance(i, dict)]
        totals[s] = len(raw)
        entries[s] = list(enumerate(raw))
    kept_entries, capped_entries = _split_decisions(
        [it for _, it in entries["decisions"]], cap, now, anchors)
    for _, d in capped_entries:
        dropped["decisions"].append(d)
        reasons["decisions"].append("cap")
    entries["decisions"] = kept_entries

    floor_n = _decision_floor(cap)
    native_kept = [(i, d) for i, d in kept_entries if not _is_carried(d)]
    floor_order = [i for i, _ in native_kept[-floor_n:]] if floor_n else []
    floor_ids = set(floor_order)

    # Candidates, with their drop key. `ordinal` keeps the order stable: a
    # section's earlier items drop first for decisions (chronological, oldest
    # first), its tail first elsewhere (sorted heaviest-first by build()).
    cands: list[tuple] = []
    for s in _ITEM_SECTIONS:
        pool = [(i, it) for i, it in entries[s]
                if not (s == "decisions" and i in floor_ids)]
        if not pool:
            continue
        pcts = _rank_pcts([it for _, it in pool], s, now)
        for (idx, it), pct in zip(pool, pcts):
            ordinal = idx if s == "decisions" else -idx
            key = (1 if _is_anchored(it, anchors) else 0,
                   1 if _is_flagged(it) else 0,
                   0 if _stale_days_of(it) is not None else 1,
                   0 if s in _BACKGROUND else 1,
                   0 if _is_carried(it) else 1,
                   pct,
                   _TIE_SECTION_RANK[s],
                   -_item_age_days(it, now),
                   ordinal,
                   SECTION_ORDER.index(s))
            cands.append((key, s, idx, it))
    blocks = list(teammate_blocks)
    floor_teammates = min(_TEAMMATE_FLOOR, len(blocks))
    for ti in range(floor_teammates, len(blocks)):
        # Background class, lightest of all: later (older) teammates first.
        cands.append(((0, 0, 1, 0, 1, -1.0, -1, 0.0, -ti, len(SECTION_ORDER)),
                      "teammates", ti, None))
    cands.sort(key=lambda c: c[0])

    line_cache: dict = {}
    panel_blocks = list(furniture.panels)

    def build_selection(n_dropped, floor_keep, collapse, overage=0):
        seq = cands
        if floor_keep < floor_n:
            # The floor gave way, so every older decision candidate goes
            # before any other candidate: a newer decision never gives way
            # to an older one.
            seq = sorted(cands, key=lambda c: 0 if c[1] == "decisions" else 1)
        drop_ids = {(s, idx) for _, s, idx, _ in seq[:n_dropped]}
        floor_cut = set(floor_order[:max(0, len(floor_order) - floor_keep)])
        kept = {}
        d = {s: list(dropped[s]) for s in _ITEM_SECTIONS}
        r = {s: list(reasons[s]) for s in _ITEM_SECTIONS}
        for s in _ITEM_SECTIONS:
            keep = []
            for idx, it in entries[s]:
                if (s, idx) in drop_ids or (s == "decisions"
                                            and idx in floor_cut):
                    d[s].append(it)
                    r[s].append("budget")
                else:
                    keep.append(it)
            kept[s] = keep
        kept["active_topic"] = active
        panels = [_collapse_panel(blk, _PANEL_POINTERS[blk.name])
                  if collapse else list(blk.lines) for blk in panel_blocks]
        kept_team = [ti for ti in range(len(blocks))
                     if ("teammates", ti) not in drop_ids]
        sel = Selection(kept, d, r,
                        order=[(s, it) for _, s, _, it in seq],
                        totals=totals, cap=cap,
                        stale_days=stale_days, budget=budget,
                        degraded=degraded, furniture=furniture,
                        panels=panels, overage=overage, now=now,
                        reserved=reserved, teammate_blocks=blocks,
                        teammate_header=teammate_header,
                        kept_teammates=kept_team, collapsed=collapse,
                        loops_pointer=loops_pointer, full_quotes=full_quotes,
                        notes=notes,
                        imported=bool(b.get("imported")),
                        import_age_days=b.get("import_age_days"),
                        anchors=anchors)
        sel._lines = line_cache  # the search below re-renders many times
        return sel

    full = len(cands)
    if budget is None:
        return build_selection(0, floor_n, False)

    def size(sel):
        # Everything printed: the body, the blocks beside it, the teammates.
        return (_byte_len(render_selection(sel)) + reserved
                + _byte_len(teammates_text(sel)))

    # Stage 1 (kept from #79): shorten monster non-verbatim items before any
    # item is dropped; verbatim text is never rewritten (#30).
    if size(build_selection(0, floor_n, False)) > budget:
        for s in _ITEM_SECTIONS:
            entries[s] = [
                (idx, it if it.get("trust") == "verbatim" else
                 {**it, "text": truncate_preserving_sections(
                     it.get("text", ""), _ITEM_TRUNCATE_CHARS),
                  # #1129: decided against the text as stored
                  "_quote_in_text": bool(it.get("quote")) and not
                  display.quote_span(it.get("quote"), it.get("text"))})
                for idx, it in entries[s]]
        lookup = {s: dict(entries[s]) for s in _ITEM_SECTIONS}
        cands = [(k, s, idx, it if s == "teammates" else lookup[s][idx])
                 for k, s, idx, it in cands]

    # Pick the protection level: full panels and the full floor; collapsed
    # panels; floor of one. The first that fits with EVERY candidate dropped
    # wins, and candidates then keep as many as fit.
    levels = [(floor_n, False), (floor_n, True), (min(1, floor_n), True)]
    for floor_keep, collapse in levels:
        if size(build_selection(full, floor_keep, collapse)) <= budget:
            # A lowered floor means every older decision goes first, whole:
            # a newer decision never gives way to an older one.
            start = (sum(1 for c in cands if c[1] == "decisions")
                     if floor_keep < floor_n else 0)
            for n_dropped in range(start, full + 1):
                sel = build_selection(n_dropped, floor_keep, collapse)
                if size(sel) <= budget:
                    return sel
    floor_keep, collapse = levels[-1]
    base = build_selection(full, floor_keep, collapse)
    over = size(base) - budget
    return build_selection(full, floor_keep, collapse, overage=max(over, 1))


def section_note(sel: Selection, section: str) -> str | None:
    """The one note line for a section that lost items, generated from the
    manifest alone (so its counts cannot disagree with it). None when
    nothing was lost. Shared by the plain render, the rich render and the
    teammates block."""
    lost = sel.dropped.get(section) or []
    if not lost:
        return None
    reasons = sel.reasons[section]
    shown = len(sel.kept.get(section) or [])
    total = shown + len(lost)
    flagged = sum(1 for i in lost if _is_flagged(i))
    if section == "decisions":
        native_budget = sum(1 for i, r in zip(lost, reasons)
                            if r == "budget" and not _is_carried(i))
        native_cap = sum(1 for i, r in zip(lost, reasons)
                         if r == "cap" and not _is_carried(i))
        older = sum(1 for i in lost if _is_carried(i))
        parts = []
        if native_budget:
            parts.append(f"{native_budget} from the last session cut for budget")
        if native_cap:
            parts.append(f"{native_cap} over the {sel.cap}-item cap")
        if older:
            parts.append(f"{older} older not shown")
    else:
        stale = sum(1 for i in lost if _stale_days_of(i) is not None)
        other = len(lost) - stale
        noun = "checks" if section == "external" else "items"
        parts = []
        if stale:
            parts.append(f"{stale} carried {noun} unverified over "
                         f"{sel.stale_days:g}d hidden")
        if other:
            parts.append(f"{other} cut for budget")
    body = f"{shown} of {total} shown; " + ", ".join(parts)
    if flagged:
        body += f"; {flagged} flagged item{'s' if flagged != 1 else ''} hidden"
    pointer = _NOTE_POINTER.get(section) if sel.loops_pointer else None
    if pointer:
        if stale and not other:
            pointer += _STALE_POINTER_SUFFIX
        body += invite(pointer, ". See: {}")
    return f"  ({body})"


def teammates_text(sel: Selection) -> str:
    """The Teammates block for a Selection: the header, the kept per-teammate
    blocks, and one line saying how many were left out for budget. "" when
    there are no teammates. Each block starts with a blank line, so the
    composed text is byte-identical to the old single-pass formatter when
    nothing is dropped."""
    if not sel.teammate_blocks:
        return ""
    out = "\n" + sel.teammate_header
    out += "".join(sel.teammate_blocks[i] for i in sel.kept_teammates)
    lost = len(sel.teammate_blocks) - len(sel.kept_teammates)
    if lost:
        out += (f"\n\n  ({lost} more teammate{'s' if lost != 1 else ''} "
                "not shown for budget)")
    return out + "\n"


def _sel_line(sel: Selection, section: str, item) -> str:
    key = id(item)
    line = sel._lines.get(key)
    if line is None:
        line = _line(item, sel.degraded, section in BRIEFABLE_SECTIONS,
                     sel.full_quotes)
        sel._lines[key] = line
    return line


def active_topic_label(sel: Selection) -> str:
    """`Active topic`, with the #1236 ` (imported, 12d ago)` qualifier when
    the body is imported history. The plain line and the rich panel title
    share it, so the two renders cannot drift on the one line that names
    the latest session's topic."""
    return "Active topic" + topic_qualifier(sel.import_age_days,
                                            imported=sel.imported)


def render_selection(sel: Selection) -> str:
    """The deterministic briefing text for a Selection. The head (greeting,
    degrade note, notes, rulings) comes first, then the decision count and
    the panels, then the sections in `SECTION_ORDER`, each followed by its
    note when it lost items; a final marker line when the protected set
    alone was over budget."""
    parts = _head_lines(sel.degraded, sel.rulings, sel.notes)
    if sel.count_line:
        parts.append("")
        parts.append(sel.count_line)
    for panel in sel.panels:
        parts.append("")
        parts.extend(panel)
    for section in SECTION_ORDER:
        if section == "active_topic":
            if sel.kept.get("active_topic"):
                parts.append("")
                parts.append(active_topic_label(sel) + ": "
                             + display.one_line(sel.kept["active_topic"].get("text")))
            continue
        items = sel.kept.get(section) or []
        note = section_note(sel, section)
        if not items and not note:
            continue
        parts.append("")
        parts.append(SECTION_HEADERS[section])
        parts.extend(_sel_line(sel, section, i) for i in items)
        if note:
            parts.append(note)
    if sel.overage:
        parts.append("")
        parts.append(f"(daimon: the fixed sections alone are {sel.overage} "
                     f"bytes over the {sel.budget}-byte budget; "
                     "DAIMON_BRIEF_MAX_BYTES raises it)")
    return "\n".join(parts)


def _iter_trusted_quotes(checkpoint):
    """Yield every verbatim item's quote across the cognitive sections.
    Sections come from schema.ITEM_FIELDS so a field added there is validated
    here without another hand-kept list (#146 drift class; #161 added the
    active_topic singleton this way)."""
    for _field, item in schema.iter_items(checkpoint):
        if (item.get("trust") == "verbatim"
                and str(item.get("quote") or "").strip()):
            yield str(item["quote"]).strip()


def _kept_checkpoint(sel: Selection) -> dict:
    """A checkpoint-shaped view of ONLY what the Selection kept (#1128), the
    one thing the LLM briefing path is allowed to narrate or be validated
    against. Item dicts are passed through untouched."""
    kept = sel.kept
    return {
        "working_context": {
            "active_topic": kept.get("active_topic"),
            "open_questions": list(kept.get("external") or [])
            + list(kept.get("open_loops") or []),
            "recent_decisions": list(kept.get("decisions") or []),
        },
        "epistemic_snapshot": {
            "strong_beliefs": list(kept.get("beliefs") or []),
            "uncertainties": list(kept.get("uncertainties") or []),
            "contradictions_flagged": list(kept.get("contradictions") or []),
        },
    }


def _validate_llm_render(rendered: str, checkpoint) -> bool:
    """The mechanical check the deterministic render gets for free (#30): every
    verbatim quote must survive the LLM's prose INTACT. Whitespace-normalized
    on both sides — LLMs re-wrap lines, and a re-wrapped quote is still the
    exact wording. Any lost or mutated quote fails the whole render; the
    verbatim/inferred distinction is a guarantee, not a request."""
    haystack = re.sub(r"\s+", " ", rendered)
    for quote in _iter_trusted_quotes(checkpoint):
        if re.sub(r"\s+", " ", quote) not in haystack:
            return False
    return True


class Body(NamedTuple):
    """The body of a briefing, rendered: its `text`, what it `printed`
    whole (the manifest, I4: taken from the branch that actually printed)
    and the `teammates` text that follows it (budgeted with the body on the
    deterministic render, whole after an LLM narrative)."""
    text: str
    printed: Printed
    teammates: str = ""


def _teammates_whole(blocks, header: str) -> str:
    """The Teammates section with nothing dropped; "" when there are none.
    The budgeted render composes the same bytes through `teammates_text`."""
    if not blocks:
        return ""
    return "\n" + header + "".join(blocks) + "\n"


def skeleton_blocks(snap, notes, furniture: Furniture) -> list[list[str]]:
    """The day-one skeleton every host prints around (or instead of) a body
    (#693/#694/#766): the greeting when the view is closed, the notes, the
    standing rulings, the decision count and the panels, one block each, empty
    blocks left out. A ruling ratified, a request addressed or a verdict
    decided exists before the first checkpoint does, so it must reach the
    reader whether or not a body renders."""
    closed = snap is not None and snap.closed
    return [blk for blk in ([GREETING] if closed else [], list(notes),
                            list(furniture.rulings),
                            list(furniture.decision_count),
                            *(list(p.lines) for p in furniture.panels))
            if blk]


def render_body(b: dict, checkpoint: dict, furniture: Furniture, *,
                degraded: bool, notes=(), loops_pointer: bool = True,
                reserved: int = 0, snap=None, teammate_blocks=(),
                teammate_header: str = "", llm: bool = False,
                handoff=None) -> Body:
    """The body of a briefing that has one. LLM rendering is the ENTRY's
    choice (`llm`, from DAIMON_LLM_BRIEFING at the entries that offer it: the
    CLI and the Hermes hook; the machine paths never do), post-validated for
    verbatim quote integrity, and falls back to the deterministic render on
    any doubt. Nothing below the entry reads that flag.

    One allocator (#1128): `reserved` bytes the caller prints beside the body
    (and the teammates block) share the one budget. The LLM narrates only what
    `select` kept (the rulings and panels it is handed are charged as
    protected furniture) and the verbatim-quote check runs over that same set.
    The manifest comes from the branch that printed (I4): an LLM narrative
    prints every panel whole (they are prepended verbatim, never narrated),
    the deterministic render only the ones the budget did not collapse, so a
    fallback that collapses the panels stamps nothing it did not show."""
    if llm:
        sel = select(b, effective_budget(), degraded=degraded,
                     reserved=reserved, furniture=furniture,
                     loops_pointer=loops_pointer, full_quotes=True,
                     notes=notes, handoff=baton_note(handoff))
        kept_checkpoint = _kept_checkpoint(sel)
        rendered = _render_llm(kept_checkpoint)
        if rendered:
            if _validate_llm_render(rendered, kept_checkpoint):
                # The LLM render carries no per-item marks to degrade; the one
                # header note stays FIRST on every path (#204 — the loudest
                # line never moves below another section). #693/#694: the LLM
                # narrates the CHECKPOINT; rulings and the request panels
                # live outside it, so the deterministic sections are
                # prepended verbatim after the note — never re-narrated,
                # never trusted to a generative pass. `notes` ride in the
                # skeleton blocks, first.
                parts = ([degrade_note()] if degraded else [])
                parts.extend("\n".join(blk) for blk in
                             skeleton_blocks(snap, notes, furniture))
                parts.append(rendered)
                return Body("\n\n".join(parts), furniture.printed(),
                            _teammates_whole(teammate_blocks,
                                             teammate_header))
            log.warning("llm briefing dropped a verbatim quote — "
                        "falling back to the deterministic render")
    sel = select(b, effective_budget(), degraded=degraded, reserved=reserved,
                 furniture=furniture, loops_pointer=loops_pointer,
                 notes=notes, teammate_blocks=teammate_blocks,
                 teammate_header=teammate_header,
                 handoff=baton_note(handoff))
    text = render_selection(sel)
    _log_render_size(text, sel.budget)
    return Body(text, sel.printed(), teammates_text(sel))


class Orientation(NamedTuple):
    """The one line a briefing with no body ends with, per state: the entry
    point's own wording (the CLI points at `daimon serialize`, the machine
    tool at `daimon_projects`). "" prints none."""
    no_checkpoint: str = ""
    empty: str = ""


def _lines_text(lines) -> str:
    return "".join(f"{ln}\n" for ln in lines)


def compose(annotated: Annotated, *, orientation: Orientation = Orientation(),
            lead: str = "", teammate_blocks=(),
            teammate_header: str = "", trailer=None, extra_notes=(),
            loops_pointer: bool = True, llm: bool = False) -> Composed:
    """The plain text of a briefing and the cards it printed whole (I3): the
    one layout every plain host prints, so the panels and the furniture around
    them are the same bytes on each by construction. Layout, in order: `lead`
    (the CLI's label and warnings), the baton, the format-version note, the
    body (or, with none, the skeleton and the entry `orientation`), the
    drift block (`annotated.drift`), the teammates and the withheld `trailer` (None: the lines
    `withheld_trailer` words for this briefing alone; the CLI passes its own,
    which add the teammates' counts).

    The fixed text is `reserved` against the one budget and is never cut; the
    body and the teammates share what is left. `extra_notes` are notes only
    the caller knows (the teammates' own), capped once with the rest. A
    composed text is never written to disk and never commits anything: the
    caller commits `printed` at its own delivery boundary."""
    checkpoint = annotated.checkpoint
    furniture = annotated.furniture
    snap = annotated.snapshot
    b = build(checkpoint) if checkpoint is not None else None
    # The body's notes lead with the imported-history note; a briefing with no
    # body prints the reader's notes alone (it describes a body not shown).
    notes = display.merge_notes(
        annotated.body_notes if b is not None else annotated.notes,
        extra_notes)
    baton = handoff_block(annotated.handoff)
    trailer_text = _lines_text(withheld_trailer(annotated)
                               if trailer is None else trailer)
    if b is None:
        blocks = skeleton_blocks(snap, notes, furniture)
        if snap is not None and snap.closed:
            pointer = CLOSED_LINE
        elif checkpoint is None:
            pointer = orientation.no_checkpoint
        else:
            pointer = orientation.empty
        text = "\n\n".join("\n".join(blk) for blk in blocks)
        if pointer:
            text = f"{text}\n\n{pointer}" if text else pointer
        if text:
            text += "\n"
        return Composed(
            lead + baton + text
            + _teammates_whole(teammate_blocks, teammate_header)
            + trailer_text, furniture.printed())
    version = annotated.version_note + "\n" if annotated.version_note else ""
    drift = drift_block(annotated.drift)
    # One allocator (#1128). Fixed text first: the lead, baton, version note,
    # drift block and trailer are never cut, so they are `reserved` bytes of
    # the one budget. +1 for the newline printed after the body: a byte this
    # composition always spends, reserved here rather than left for the
    # body's share to absorb.
    reserved = _byte_len(lead + baton + version + drift + trailer_text) + 1
    body = render_body(b, checkpoint, furniture,
                       degraded=receipt_degraded(checkpoint), notes=notes,
                       loops_pointer=loops_pointer, reserved=reserved,
                       snap=snap, teammate_blocks=teammate_blocks,
                       teammate_header=teammate_header, llm=llm,
                       handoff=annotated.handoff)
    return Composed(lead + baton + version + body.text + "\n" + drift
                    + body.teammates + trailer_text, body.printed)


def render(checkpoint: dict, project_dir=None, loops_pointer: bool = True,
           snap=None, notes=(), handoff=None,
           furniture: Furniture | None = None) -> str | None:
    """The body of a briefing for a checkpoint in hand (LLM opt-in or
    deterministic, see `render_body`), led by the baton, or None if there is
    nothing worth surfacing. No host calls it: every host composes through
    `compose`. It is the entry for a hand-built checkpoint, and it adds
    nothing to the layout: `project_dir` (#693) scopes the standing rulings
    through `_furniture`, the one builder (None skips the read), and a
    `furniture` handed in is used as it is. `handoff` (#523) is
    `Annotated.handoff`: its block leads the text and is charged to the byte
    budget."""
    baton = handoff_block(handoff)
    b = build(checkpoint)
    if furniture is None:
        furniture = (_furniture(project_dir, None, snap, notes, time.time())
                     if project_dir is not None else Furniture())
    if b is None:
        blocks = skeleton_blocks(snap, notes, furniture)
        if snap is not None and snap.closed:
            blocks.append([CLOSED_LINE])
        if not blocks:
            return baton.rstrip("\n") or None
        return baton + "\n\n".join("\n".join(blk) for blk in blocks)
    body = render_body(b, checkpoint, furniture,
                       degraded=receipt_degraded(checkpoint), notes=notes,
                       loops_pointer=loops_pointer,
                       reserved=_byte_len(baton), snap=snap,
                       llm=config.llm_briefing(), handoff=handoff)
    return baton + body.text


# Seeded from research/experiments/track-a/prompts/02-reconstruct.md, tuned for a
# skimmable briefing rather than a two-part reconstruction.
_RECONSTRUCT_SYS = """You are resuming a work session. Your only memory of the previous session is the cognitive checkpoint below. You do NOT have the original transcript.

Write a <30-second, skimmable "while you were away / here's where we left off" briefing.
ORDER IT: items flagged external_state FIRST under a clear "verify before trusting" heading
(their state may have changed outside the session); then open loops; then decisions; then beliefs;
then any contradictions_flagged (as their own "contradictions flagged" section — omit it when empty).
Mark each item as verbatim or inferred.

CRITICAL: base every claim ONLY on the checkpoint. Do NOT add plausible-sounding detail that is
not in the checkpoint. If the checkpoint is thin, the briefing should be thin. Do not embellish."""


def _render_llm(checkpoint) -> str | None:
    import json

    try:
        # #1255: its own unit of work; nothing reads what the call records.
        with llm.call_scope():
            return llm.chat(
                [
                    {"role": "system", "content": _RECONSTRUCT_SYS},
                    {"role": "user", "content": fence.fence(
                        "CHECKPOINT", json.dumps(checkpoint, indent=2),
                        what="a saved session checkpoint").block()},
                ],
                # temperature comes from config (default 0.0 for determinism;
                # DAIMON_LLM_TEMPERATURE overrides).
            )
    except Exception:
        return None
