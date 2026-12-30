"""The ONE capture pipeline (#432): serialize -> stamp -> carry+fold ->
bind_links -> supersede emission -> corroboration emission -> write ->
rejection ledger.

Both capture entry points — `cli._run_serialize` and `hooks.on_session_end` —
call `run`. They had drifted: the hook wrote checkpoints that skipped the
CLI-layer steps (created/transcript_hash stamps, carry.merge with the
resolved fold, bind_links, supersede-candidate emission with its #425
forgotten-filter, and the #376 rejection ledger), so what a checkpoint
contained depended on which door the session left through.
`tests/test_capture_parity.py` is the standing guard: any re-divergence
fails CI.

Error posture stays at the CALLER: this module raises `serializer`'s
TooShortError / SerializeError (and anything the store raises) upward —
the hook wraps everything in its never-raise contract, the CLI prints and
exits. The advisory sub-steps (carry, rejection ledger) fail open HERE,
identically for both doors, because a broken advisory feature must never
cost the checkpoint itself.

Intended per-door differences are explicit parameters, nothing else:
  - `escalate` (#360): only `daimon heal` may pass True — escalation cost
    scales with failure, not usage. The hook and plain `serialize` never do.
  - `transcript_path=None`: some hosts hand the hook no transcript FILE
    (messages arrive via transcript.from_session), so the session-end
    `created` stamp (#123) has no source and store.write_checkpoint's
    setdefault-now covers it. A host constraint, not pipeline drift —
    whenever a path exists, both doors stamp identically.
"""

import logging
import time
from pathlib import Path

from .. import (amendments, authority, config, identity, normalize,
                provenance, requests, schema, serializer, session_transcript,
                store, transcript)
from . import grounding
from ..surfaces import Writer
from . import carry

log = logging.getLogger(__name__)


def is_foreign_source(messages, transcript_path) -> bool:
    """Is the source file another tool's log, not a session (#1362)? Asked
    only when nothing read as conversation, so a real read never pays for the
    file probe. The rule is `session_transcript.not_a_transcript`, the one the
    catch-up sweep applies to the same folder."""
    if transcript_path is None or serializer.conversation_message_count(messages):
        return False
    host = provenance.infer_host(
        transcript_path, claude_projects=config.claude_projects_dir())[0]
    return session_transcript.not_a_transcript(transcript_path, host)


DOOR_IMPORT = schema.CAPTURE_DOOR_IMPORT
# #1236: the doors a caller may name. None is every live door (the SessionEnd
# hooks, `daimon serialize` by hand, heal's retry, the orphan sweep): they
# stamp nothing, so an old checkpoint and a new live one read the same.
# "import" is the bounded first fill, which stamps `capture_door` so the
# briefing says the record is history and not where the user left off
# (`view.open` reads the key, `briefing.prepare` words the note).
# A name outside this set is a caller bug and raises before any model call.
_DOORS = frozenset({None, DOOR_IMPORT})


def run(session_id: str, messages, *, project, chat, deadline,
        transcript_path=None, transcript_sha=None,
        escalate: bool = False, capture_host=None, coverage=None,
        door: str | None = None, account=None) -> Path | None:
    """Serialize `messages` into a checkpoint routed to `project` (used AS-IS;
    None => global pointer only — the caller decides routing, same contract
    as the old cli._run_serialize).

    `door` (#1236) names the capture door when it is not a live one: "import"
    stamps the code-owned `capture_door` on the checkpoint and changes
    nothing else in the pipeline (tests/test_capture_parity.py pins that).
    None, the default, stamps nothing. Any other value raises ValueError.

    `account` (#1292) is the loader's `transcript.RowAccount` for `messages`
    (None when the source keeps none). With it this function is the ONE place
    that tells a transcript nobody could read from a short one, for every
    door: rows and no conversation raise `serializer.UnreadableTranscript`,
    zero rows raise `serializer.EmptyTranscript`.

    Returns store.write_checkpoint's result: the checkpoint path, or None
    when the write boundary refused (kill switch, #421) — each caller renders
    its own skip/success line. Serializer failures propagate."""
    if door not in _DOORS:
        raise ValueError(f"unknown capture door: {door!r}")
    # D10.4: a session that is too short is a skip, whatever the ledger says;
    # then ONE read of this project's events ledger. An unproven one refuses
    # the admission HERE, before the model is called: the run would cost
    # tokens and then be refused at the write anyway, and a refusal must
    # cost nothing. `store.write_checkpoint` stays the enforcing point.
    serializer.require_readable(
        messages, account, foreign=is_foreign_source(messages, transcript_path))
    serializer.require_enough_messages(messages)
    store.admission_preflight(project)
    source_ref = provenance.capture_source_ref(
        session_id, transcript_path, author=config.author(),
        host_hint=capture_host or config.capture_host(),
        claude_projects=config.claude_projects_dir())
    # #604: compute the session-end stamp BEFORE serializing so quote
    # verification can stamp from it too. Every other time that lands on
    # disk is threaded from this clock (`created` below, carry's `now`);
    # verify_quotes read the wall clock instead, so two captures of one
    # transcript disagreed whenever they straddled a second boundary and a
    # re-serialize could not reproduce its own receipts. None (no transcript
    # file) leaves the serializer on its wall-clock fallback.
    session_end = (_session_end_stamp(transcript_path)
                   if transcript_path is not None else None)
    checkpoint = serializer.serialize_strict(
        session_id, messages, chat=chat, deadline=deadline, escalate=escalate,
        source_ref=source_ref, transcript_hash=transcript_sha,
        now=session_end, coverage=coverage)
    # `created` = when the SESSION ended, not when this write happens (#123).
    # Stamped here — not left to store's setdefault-now — so a heal/re-serialize
    # of an old transcript carries its true age and store's pointer guard can
    # keep it from stealing `latest` from a newer session. Needs a transcript
    # FILE; a hook host that provides none falls through to setdefault-now.
    if session_end is not None:
        checkpoint["created"] = session_end
    # Bind the checkpoint to its exact source content (#125). The sha is
    # computed by the caller at read time, before any LLM work; absent
    # (unreadable file / no file) means no stamp — readers tolerate that.
    if transcript_sha:
        checkpoint["transcript_hash"] = transcript_sha
    if source_ref is not None:
        checkpoint["source_ref"] = source_ref
    # Read by the loader from the same snapshot as `messages`. No account
    # means no transcript was read, so the key stays absent.
    if account is not None:
        checkpoint[schema.HOST_VERSIONS] = list(account.host_versions)
    # #1236: the import door marks its record as history. Stamped here, with
    # the other code-owned stamps and after strip_code_owned_keys ran on the
    # fresh parse, so a model naming the key never gets to claim or deny it.
    # Every live door leaves the key absent: absent means a live capture,
    # the same reading an old checkpoint already has.
    if door == DOOR_IMPORT:
        checkpoint[schema.CAPTURE_DOOR] = DOOR_IMPORT
    # #811: carry is part of writing a checkpoint, not a step capture happens
    # to perform. Shared with the introspection path via capture.carry_forward.
    checkpoint = carry_forward(checkpoint, project)
    # admit=True (#693): capture is one of the two admission paths — new
    # cognitive content passes the ruling echo filter here.
    out = store.write_checkpoint(session_id, checkpoint, project_dir=project,
                                 admit=True, writer=Writer.ADMISSION)
    if out is None:
        # #421: the write boundary refused (kill switch) — nothing landed, so
        # there is nothing to ledger rejections against either.
        return None
    # #480 slice 3: verify pending agent resolve candidates for THIS project
    # against THIS session's transcript. Independent of config.carry_enabled()
    # — an agent's claim can be confirmed even on a project's very first
    # serialize after the candidate landed. Its own try/except (not folded
    # into the carry block above): a broken verification pass must never cost
    # the checkpoint OR ride on carry being on.
    try:
        _verify_agent_resolutions(project, messages)
    except identity.LOUD:
        raise
    except Exception:
        log.warning("agent resolution verification pass failed", exc_info=True)
    # #691: same posture for pending agent amendments, as its own pass —
    # deliberately NOT folded into _verify_agent_resolutions (that function
    # has two other consumers, the view and cli._stats_resolutions,
    # whose populations must stay honestly apart). Same independence from
    # carry, same never-cost-the-checkpoint try/except.
    try:
        _verify_agent_amendments(project, messages)
    except identity.LOUD:
        raise
    except Exception:
        log.warning("agent amendment verification pass failed", exc_info=True)
    # #694 PR 3 (D8): same posture again — its own pass, deliberately NOT
    # folded into either pass above (each ledger's pending population must
    # stay honestly apart, same reasoning as the amendments/resolutions
    # split). Same independence from carry, same never-cost-the-checkpoint
    # try/except.
    try:
        _verify_agent_request_done(project, messages)
    except identity.LOUD:
        raise
    except Exception:
        log.warning("agent request-done verification pass failed",
                    exc_info=True)
    # #376: record what the checkers REJECTED, after write_checkpoint because
    # that is where item ids are guaranteed stamped (the merge branch above
    # only stamps when it runs). Its own append-only stream, never events.jsonl
    # — a rejection folded on item_ref would resolve the item and hide exactly
    # what it describes. Fail-open: an advisory counter never costs a capture.
    try:
        for row in grounding.verification_rejections(checkpoint):
            store.append_verification(row["item_ref"], row["check"],
                                      row["reason"], project_dir=project)
    except identity.LOUD:
        raise
    except Exception:
        pass
    return out


def _emit_supersede_candidates(pairs, events: dict, project,
                               forgotten=None) -> int:
    """Turn `carry.bind_links` triples into `supersede-candidate:*` events,
    gated so a machine SUGGESTION never overrides a human verdict (#14,
    human-speaks-once).

    `events` is the SAME `store.resolutions` fold the serialize block already
    fetched for `resolved` — reused, not re-read, so this stays consistent
    with the resolved set computed moments earlier in the same call.

    Gate per (old_id, new_id, old_text) triple:
    (a) prior = events.get(old_id) — the latest lifecycle fact for old_id.
    (b) prior exists and its source isn't "serializer" -> a HUMAN spoke
        (confirmed via superseded-by, rejected via reopened, or anything
        else typed by a person) -> skip, forever. The gate itself is why a
        latest-event check is enough for permanence: machine events only
        ever land through this function, and this function refuses to
        write over a non-serializer prior, so once a human event is latest
        no future serialize run can dethrone it — there is no path back to
        a machine-authored latest.
    (c) prior exists, is a serializer-authored candidate, and already points
        at this same new_id -> idempotent, skip (re-running serialize on an
        unchanged pair must not spam the log).
    (d) otherwise -> append. Covers both the fresh case (no prior) and the
        candidate-changed case (prior candidate names a DIFFERENT new_id —
        the carry target moved, so a fresh candidate replaces it as latest).

    The row names ids only: the old wording is NOT written (`item_text` is
    absent), because an id-shaped ref never reads it and an append-only file
    would otherwise hold a copy of a value a later forget has to scrub.

    Forget gate (#419): `old_text` is a PREV item's raw text, and this runs
    BEFORE write_checkpoint's forget gate — so a forgotten value surviving in
    the prev checkpoint under a never-tombstoned id (sibling-id shape, #418)
    must not get a candidate row at all, whatever the row carries. A pair
    whose old_text canonicalizes into the forgotten set (the same
    normalize.content_key keying store._drop_forgotten uses) is skipped
    entirely. Fail-safe direction: an events ledger that is not proven
    (TRANSIENT or any UNREADABLE) SKIPS every EMITTER write (#1132 PR 10b,
    the registry's write column), so nothing lands where the tombstones
    cannot be read: a missed suggestion costs a candidate event; a leaked
    value costs the deletion guarantee.

    `forgotten` (#268): the caller may INJECT that key set, so the pipeline
    reads the ledger once and both emitters gate on the identical answer.
    None means read it here — the fail-safe read above, unchanged, which is
    also what a direct caller gets.

    Returns the number of events actually appended."""
    appended = 0
    if forgotten is None:
        forgotten = store.forgotten_content_keys(project_dir=project)
    for old_id, new_id, old_text in pairs:
        if not new_id:
            continue  # defense-in-depth: never write a candidate with no
                      # target ("supersede-candidate:") — the wiring stamps
                      # ids before binding, but a caller that skips that
                      # step must not corrupt the event log
        if forgotten and normalize.is_forgotten(old_text or "", forgotten):
            continue  # #419: tombstoned VALUE — its text must never reach
                      # the append-only audit trail
        prior = events.get(old_id)
        if prior and str(prior.get("source") or "") != "serializer":
            continue  # human spoke — machine stays silent forever
        if prior and prior.get("status") == f"supersede-candidate:{new_id}":
            continue  # idempotent — same candidate already latest
        if store.append_event(old_id, f"supersede-candidate:{new_id}",
                              source="serializer", project_dir=project,
                              writer=Writer.EMITTER):
            appended += 1
    return appended


def _forgotten_item_ids(forgotten: set, *checkpoints) -> set:
    """The ids, across `checkpoints`, of items whose canonical VALUE has been
    tombstoned (#268 emission gate, #402 keying).

    The slice-2 triple carries an item id and an origin, no text — and the
    forget ledger is keyed on the VALUE, not on an id, precisely because one
    value can live under sibling ids (#418). Resolving one against the other
    needs the checkpoints the triples were derived from, which the caller
    already holds: the merged checkpoint (where the corroborated item ends up)
    and prev (where the value may still survive under a never-tombstoned id,
    the sibling shape #419 closed for the supersede stream).

    Ids, not texts, are what crosses into the emitter — so no forgotten value
    is ever carried near the append-only log, only the knowledge that an id
    must not be written about. Free when nothing was ever forgotten here."""
    out: set = set()
    if not forgotten:
        return out
    for cp in checkpoints:
        if not isinstance(cp, dict):
            continue  # no prev on a project's first serialize
        for item in serializer.iter_items(cp):
            if (item.get("id")
                    and normalize.is_forgotten(item.get("text") or "", forgotten)):
                out.add(item["id"])
    return out


def _origin_on_disk(origin_session: str, project) -> bool:
    """G7: does the session that FIRST wrote this claim still exist here?

    Slice 2's predicate can only read what the item CLAIMS about its origin
    (#268 S1 binds it at write time, and the serialize boundary strips any
    model-emitted binding — but a hand-edited or synced checkpoint can still
    assert an origin nobody can produce). A witness that cannot be produced is
    not a witness, so the claim is checked against the per-session checkpoint
    files store.write_checkpoint lands, and scoped to THIS project: a
    checkpoint that exists but belongs elsewhere cannot vouch for a claim
    here.

    Absent, unreadable, torn, GC'd, or foreign all answer the same way — no.
    store.read_checkpoint is total (it swallows the bad-path/torn-file cases
    itself), so there is nothing here to catch.

    #983 containment: a provisional (`/daimon-end`'s introspection
    checkpoint) is never a valid origin, full stop — same predicate
    (`source == "introspection"`) store.sessions_since_count already uses to
    exclude provisionals from baton/session counting, reused rather than
    invented a second time. This is the second line of defense behind the
    write-time fix (write-checkpoint now stamps the live session's REAL id,
    #983 change 1, so carry.py's G2 same-session guard fires directly): even
    if a stale skill install still invents a session id, or a future bug
    reopens the gap G2 closes, a provisional origin can never mint a
    corroboration. Blunter than strictly necessary — it also refuses the rare
    case where the origin session crashed before its own SessionEnd
    reconstruction ran and a genuinely DIFFERENT, later session independently
    agreed with the provisional's claim (accepted loss, tested) — but it
    refuses in the direction carry's own doctrine asks for: a missed
    observation costs one boost, a forged one costs the axis."""
    cp = store.read_checkpoint(origin_session)
    if not isinstance(cp, dict):
        return False
    if cp.get("source") == "introspection":
        return False
    return store.stamp_matches(cp.get("project_slug"),
                               store.bucket_of(project))


def _emit_corroborations(observed, events: dict, forgotten_ids: set, project,
                         observer: str) -> int:
    """Turn `carry.merge`'s observation triples into corroboration events
    (#268 slice 3) — the durable, auditable form of "somebody else's claim was
    independently restated here".

    The row is a POINTER and a WITNESS, nothing else:
      kind      "corroboration"
      item_ref  `store.corroboration_ref(item_id)` — NAMESPACED. Never the
                bare id: an older reader folds on item_ref alone and
                resolves nearly everything (scar 0025), so a bare-ref row
                would hide the item it supports there and would displace a
                human's superseded-by verdict as latest (#376).
      status    "corroborated-by:<observing session>"
      source    "serializer" — machine-authored, same as a supersede candidate.
    No `item_text`, ever: this log is append-only and never rewritten, so a
    value written here outlives every deletion the user can ask for (#419).

    Written through `store.append_event`, so redaction and the write-audit
    seam (#431) come free — this function opens no file of its own.

    Gates, each refusing in the same direction as the slice-2 predicate (a
    missed corroboration costs a boost; a forged one costs the axis):
      - unnameable witness -> nothing. The row's entire payload is WHO agreed.
      - idempotency: an (item, observing session) already on the record is
        skipped, and one call writes at most one row per item — every triple
        in a call shares the observer, so the rest are the same witness. Bound
        to `recorded` (every row ever written), never to `origins` (the rows
        that currently count): keying on the latter would let a demotion hand
        an existing witness a second vote.
      - forgotten: neither a value-tombstoned id (`forgotten_ids`, computed by
        _forgotten_item_ids) nor an id whose own latest lifecycle event is a
        tombstone may be written about at all.
      - G7 `_origin_on_disk`.
    An events ledger that is not proven means duplicates cannot be ruled
    out, so every row is SKIPPED at the write (the registry's EMITTER
    posture) and the call writes nothing.

    `events` is the SAME `store.resolutions` fold the serialize block already
    fetched, reused exactly as _emit_supersede_candidates reuses it.

    Returns the number of events actually appended."""
    if not observed or not observer:
        return 0
    recorded = store.corroborations(project_dir=project)
    appended = 0
    written: set = set()
    for item_id, origin, _origin_author in observed:
        if not item_id or item_id in written or item_id in forgotten_ids:
            continue
        prior = events.get(item_id)
        if prior and str(prior.get("status") or "").lower().startswith(
                store._FORGOTTEN_PREFIX):
            continue  # tombstoned by id — nothing to corroborate, ever
        if observer in recorded.get(item_id, {}).get("recorded", ()):
            continue  # this witness already spoke about this item
        if not _origin_on_disk(origin, project):
            continue
        written.add(item_id)
        if store.append_event(store.corroboration_ref(item_id),
                              f"corroborated-by:{observer}",
                              kind="corroboration", source="serializer",
                              project_dir=project, writer=Writer.EMITTER):
            appended += 1
    return appended


# ---- #480 slice 3: serialize-time verification of agent resolve candidates ----

# The confirming event's status. Deliberately does NOT start with
# "resolving-candidate" or "supersede-candidate" (store.is_resolved's and
# _tie_rank's exemption prefixes, scar 0025's shape) — a CONFIRMED claim must
# resolve and withhold like any ordinary human resolution (_tie_rank rank 1),
# never sit at rank 0 alongside the candidate it replaces. See
# tests/test_store.py's near-collision guard.
AGENT_VERIFIED_STATUS = "resolved-agent-verified"


def _pending_agent_candidates(events: dict) -> dict:
    """{item_ref: evidence quote} for every ref whose LATEST lifecycle event
    (store.resolutions' fold — already latest-by-ts, ties broken by content)
    is a still-pending agent resolve candidate (#480 slice 2). A ref
    superseded by ANY later event — a human resolve, a reopen, or this same
    pass's own prior confirming event — is not pending; the fold already
    resolves that, this only filters on the folded result. That is what
    makes both idempotence (a confirmed ref's latest event is no longer
    'resolving-candidate') and the human-reopen case (a later 'reopened'
    event is latest) come free, with no extra bookkeeping here."""
    out: dict = {}
    for ref, evt in events.items():
        if not isinstance(evt, dict):
            continue
        if str(evt.get("status") or "") != "resolving-candidate":
            continue
        if str(evt.get("source") or "") != "agent":
            continue
        evidence = evt.get("note")
        if isinstance(evidence, str) and evidence.strip():
            out[ref] = evidence
    return out


def _verify_agent_resolutions(project, messages) -> int:
    """#480 slice 3: byte-check every pending agent resolve candidate's
    evidence quote against THIS session's transcript — same matching stack
    verify_quotes already holds verbatim capture claims to (#125), reused,
    not duplicated: an agent's evidence meets the same bar a capture claim's
    quote meets.

    Quote found -> a confirming event, source="serializer",
    status=AGENT_VERIFIED_STATUS, note recording which role (if
    determinable) carried the quote. From here the item withholds like any
    ordinary resolution, credited as agent-verified. Quote not found ->
    nothing written; the candidate stands, exactly as live as before, for a
    human's resolve/reverify or a future serialize to settle.

    `events` is read fresh, scoped to `project` — store.resolutions reads
    that project's OWN events.jsonl (store._events_path keys on
    project_slug), so a candidate belonging to a different project can never
    be reached from here, let alone confirmed against this transcript (#480
    cross-project discipline: the store's per-project file layout does the
    isolating, this function never crosses it).

    Returns the number of confirming events appended. Callers wrap this in
    their own try/except (capture.run does) — a broken pass here must never
    fail the serialize itself."""
    events = store.resolutions(project_dir=project)
    pending = _pending_agent_candidates(events)
    if not pending:
        return 0
    haystack = grounding.stripped_transcript(messages) if messages else ""
    confirmed = 0
    for ref, evidence in pending.items():
        found, role = grounding.verify_agent_evidence(
            evidence, messages, haystack=haystack)
        if not found:
            continue
        if store.append_event(
                ref, AGENT_VERIFIED_STATUS,
                note=f"verified agent evidence (role: {role})",
                source="serializer", project_dir=project,
                writer=Writer.EMITTER):
            confirmed += 1
    return confirmed


def _verify_agent_amendments(project, messages) -> int:
    """#691: byte-check every pending agent amendment's evidence quote
    against THIS session's transcript — the same matching stack the resolve
    candidates and verbatim capture claims are held to (#125/#480), reused.

    Quote found -> amendments.verify appends a mechanical-channel `verified`
    event recording the speaker role; the amendment becomes render-worthy.
    Quote not found -> nothing written; the candidate stands, invisible to
    every render surface, for a human verdict or a future serialize to
    settle. Human proposals never reach here: they land ratified at propose
    time, and the pending filter below keys on the observed agent channel,
    never on a caller's claim.

    Scoped to `project` — the ledger path keys on project_slug, so a
    candidate belonging to a different project can never be confirmed
    against this transcript (the #480 cross-project discipline)."""
    pending = {
        a_id: record["evidence"]
        for a_id, record in amendments.records(project_dir=project).items()
        if record["state"] == "candidate"
        and authority.of_channel(
            "amendments", record.get("proposed_channel")) == "agent"
    }
    if not pending:
        return 0
    haystack = grounding.stripped_transcript(messages) if messages else ""
    confirmed = 0
    for a_id, evidence in sorted(pending.items()):
        found, role = grounding.verify_agent_evidence(
            evidence, messages, haystack=haystack)
        if not found:
            continue
        try:
            amendments.verify(a_id, role=str(role or "unknown"),
                              project_dir=project)
            confirmed += 1
        except amendments.AmendmentError:
            continue
    return confirmed


def _verify_agent_request_done(project, messages) -> int:
    """#694 PR 3 (D8): byte-check every un-verified agent `done` row's
    evidence quote against THIS session's transcript — the same matching
    stack the resolve candidates and amendments are held to (#125/#480/
    #691), reused, not duplicated.

    Reads RAW EVENTS, not `requests.records(project_dir=project)`: a `done`
    row this project wrote as the RECIPIENT of a FOREIGN ask (#694's mutual
    read-through — the recipient answers in its own bucket) is an ORPHAN in
    its own per-bucket fold, invisible to `records()`. The raw row is what
    this pass verifies; the sender's join is what makes the flag meaningful
    on the other side, with no foreign write.

    Quote found -> `requests.verify_done` appends a mechanical-channel
    `done_verified` row recording the speaker role; the fold clears
    `done_claimed` and the render drops the "(claimed, unverified)"
    qualifier. Quote not found -> nothing written; the claim stands exactly
    as before, for a human verdict or a future serialize to settle. Human
    `done` never reaches here: it was never claimed in the first place, and
    the pending filter below keys on the observed agent authority, never on
    a caller's claim."""
    rows = requests.events(project_dir=project)
    # A verification belongs to the `done` row it names: a completion is
    # skipped only when ITS OWN check is on file. A row written before the
    # field existed names nothing, so it covers the request's completions
    # that precede it, as it always did.
    verified_ids: set[str] = set()
    verified_before: dict[str, int] = {}
    for index, row in enumerate(rows):
        if row.get("event") != "done_verified":
            continue
        named = str(row.get("done_event_id") or "")
        if named:
            verified_ids.add(named)
        else:
            verified_before[str(row.get("request_id") or "")] = index
    # What the fold made of each `done` row: one it refused (a second `done`
    # on a request that is done) is not a completion, so it is not checked.
    # An orphan (a foreign ask answered here) has no record in this bucket
    # and is checked on the raw row, as before.
    folded = requests.records(project_dir=project)
    pending: dict[tuple[str, str], str] = {}
    for index, row in enumerate(rows):
        if row.get("event") != "done":
            continue
        rid = str(row.get("request_id") or "")
        event_id = str(row.get("event_id") or "")
        if not rid or event_id in verified_ids:
            continue
        if index < verified_before.get(rid, -1):
            continue
        if authority.of_row("requests", row) != "agent":
            continue
        effect = (folded.get(rid) or {}).get("row_effects", {}).get(event_id)
        if effect and effect.get("effect") == requests.EFFECT_IGNORED:
            continue
        evidence = str(row.get("evidence") or "").strip()
        if evidence:
            pending[(rid, event_id)] = evidence
    if not pending:
        return 0
    haystack = grounding.stripped_transcript(messages) if messages else ""
    confirmed = 0
    for (rid, event_id), evidence in sorted(pending.items()):
        found, role = grounding.verify_agent_evidence(
            evidence, messages, haystack=haystack)
        if not found:
            continue
        if requests.verify_done(rid, role=str(role or "unknown"),
                                done_event_id=event_id or None,
                                project_dir=project):
            confirmed += 1
    return confirmed


def session_end_stamp(path) -> str:
    """When the session in `path` ended, in checkpoint `created` format (#123):
    the transcript's last message timestamp, falling back to the file mtime
    (markdown/plain transcripts carry no per-row stamps), then to now.

    Public since #1236: the import plan orders sessions by this stamp, so
    the order it runs in is the order the `created` stamps will say."""
    stamp = transcript.last_timestamp(path)
    if stamp:
        return stamp
    try:
        mtime = Path(path).stat().st_mtime
    except OSError:
        mtime = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(mtime))


# The name `cli` re-exports as its stable seam (`cli._session_end_stamp`).
_session_end_stamp = session_end_stamp


def _absorb_opened(checkpoint: dict, project, *,
                   everything: bool = False) -> dict:
    """The one write-side reader of the `opened` rows: the loops opened since
    the stream's latest was created (inclusive of its second) and no later
    than this checkpoint's own second, folded into `checkpoint`. The window
    only grows forward because `latest` does (`store.regresses_latest`), so a
    row is absorbed by the first write that covers it, and re-feeding one a
    second time is idempotent by id.

    `everything` (#1501) drops the window: every loop with an `opened` row and
    no closing row that the checkpoint does not already hold by id is folded
    in. That is the safety net behind a write whose own absorption or carry
    failed, so an owed loop is owned by its ledger row and a lost copy in the
    chain is re-made from it."""
    rows = store.jsonl_rows(store._events_path(store._resolved(project)))
    if not any(isinstance(r, dict) and r.get("kind") == store.OPENED_KIND
               for r in rows):
        return checkpoint
    prev = store.read_latest_body(project, route=store.Route.OWN,
                                  admit=store.Admit.ANY)
    since = (0 if everything
             else store.created_ns((prev or {}).get("created")) or 0)
    upto_epoch = store._created_epoch(checkpoint.get("created"))
    upto = None if upto_epoch is None else (int(upto_epoch) + 1) * 1_000_000_000
    pending = store.pending_opens(rows, since_ns=since, upto_ns=upto)
    if everything:
        held = {i.get("id") for i in
                (checkpoint.get("working_context") or {}).get(
                    "open_questions") or [] if isinstance(i, dict)}
        pending = [p for p in pending if p["id"] not in held]
    return carry.absorb(checkpoint, pending)


def _absorb_advisory(checkpoint: dict, project, *,
                     everything: bool = False) -> dict:
    """`_absorb_opened` that a defect cannot turn into a lost checkpoint: the
    write goes ahead without the opened loops (the row stays on the ledger).
    The ledger problems that matter are the admission gate's, which runs
    inside write_checkpoint and refuses exactly as it always has
    (`jsonl.read` itself never raises), so the loud ones propagate."""
    try:
        return _absorb_opened(checkpoint, project, everything=everything)
    except identity.LOUD:
        raise
    except Exception:  # noqa: BLE001 — a defect here must not cost the write
        log.warning("absorbing opened loops failed for %s; checkpoint "
                    "written without them", checkpoint.get("session_id"),
                    exc_info=True)
        return checkpoint


def carry_forward(checkpoint: dict, project) -> dict:
    """Fold the project's previous checkpoint forward into `checkpoint` and
    emit the ledger rows that decision produces (#33 Phase 2, #14, #268).

    Extracted from `run` so it can be shared (#811). EVERY write path rotates
    the pointer chain (`store._rotate_pointers`), and `brief` renders `latest`
    alone and never walks prev-N, so a write that rotates without carrying
    silently ends the reachable history of whatever it displaced. With one
    session that is harmless — the displaced checkpoint is the same session's
    own earlier state. With two sessions sharing a bucket it orphans the other
    session's record outright, which is the field case #811 was filed from.
    Carry belongs with the rotation, not with one of its callers.

    Advisory: any raise inside costs the carried items and never the
    checkpoint (a briefing missing carried items beats no briefing at all).
    Returns the merged checkpoint, or `checkpoint` unchanged when carry is
    disabled or fails.

    Callers must run this AFTER their own provenance stripping. On the
    introspection path in particular, #511: carry's freeze prefers `verbatim`,
    so a model-claimed verbatim reaching this function before
    `serializer.downgrade_unverifiable_verbatim` would be preferred over
    genuinely extracted content.
    """
    # An explicit act, not a noise-budget item: absorbing the loops opened
    # mid-session is not behind the carry switch and not inside carry's
    # swallow. Its only read is events.jsonl, which the admission gate proves
    # before any byte lands (store.admission_gate), so an unproven ledger
    # refuses the write whether or not there is anything to absorb.
    checkpoint = _absorb_advisory(checkpoint, project)
    checkpoint = _carry_prev(checkpoint, project)
    # #1501: an owed loop's liveness is its ledger row, not a copy in the
    # chain. Whatever happened above (a raise in carry, carry switched off, a
    # failed absorption, a skipped fold), a loop still open and absent from
    # this checkpoint is made again from its row.
    return _absorb_advisory(checkpoint, project, everything=True)


def _carry_prev(checkpoint: dict, project) -> dict:
    """The advisory fold of the previous checkpoint into `checkpoint`
    (`carry_forward` documents the whole step)."""
    if not config.carry_enabled():
        return checkpoint
    # Deterministic carry (#33 Phase 2): fold the previous checkpoint's
    # unresolved items in BEFORE the write rotates it away. Clock = this
    # checkpoint's own stamp (scar: never default to wall clock when a
    # stamp exists), wall time only as fallback for stampless paths.
    # Advisory feature — a raise here must never cost us the checkpoint
    # itself (a briefing missing carried items is strictly better than
    # no briefing at all; same idiom as `run`'s rejection-ledger swallow).
    try:
        # Route.OWN (#94): on a project's first serialize there is no
        # per-project pointer, and the global pointer is another project's
        # checkpoint — carrying from it would write foreign items into
        # this project's bucket permanently. No prev -> no carry.
        prev = store.read_latest_body(project, route=store.Route.OWN,
                                      admit=store.Admit.ANY)
        # #1236: carry runs forward in session time, never backward. When
        # the stream's latest was created AFTER this checkpoint (an import
        # of an old transcript, a heal of an old session, the orphan sweep
        # catching up behind a live capture), the pointer guard in
        # store.write_checkpoint will keep this checkpoint off `latest`, and
        # by the same rule nothing of that newer latest may be folded into
        # it: a carried item would be born after the session that carries
        # it, and a corroboration from it would count the future as a
        # witness. Same predicate as the guard, so the two cannot disagree
        # in the harmful direction: this asks before the write and the
        # guard asks inside the pointer lock, and a newer write landing in
        # between can only make this fold an older prev forward.
        if store.regresses_latest(prev, checkpoint):
            log.info("carry: skipped for %s, the stream's latest (%s) is "
                     "newer than this session; nothing is folded backward",
                     checkpoint.get("session_id"),
                     (prev or {}).get("session_id"))
            return checkpoint
        now = store._created_epoch(checkpoint.get("created")) or time.time()
        events = store.resolutions(project_dir=project)
        resolved = frozenset(ref for ref, evt in events.items()
                             if store.is_resolved(evt))
        # #1501: loops someone opened on purpose are not noise-budget items.
        explicit = store.opened_loop_ids(store.jsonl_rows(
            store._events_path(store._resolved(project))))
        # #268: merge's observation sink — every prev/native pair that
        # clears the corroboration predicate, as (item_id, origin_session,
        # origin_author). merge only DECIDES; the ledger write is ours.
        observed: list = []
        checkpoint = carry.merge(checkpoint, prev, now,
                                 floor=config.carry_floor(),
                                 cap=config.carry_max(),
                                 resolved=resolved,
                                 observed=observed,
                                 explicit=explicit)
        # #14: text-target supersession links bound to prev-item ids ->
        # candidate events, gated so a human verdict is never overridden
        # (see _emit_supersede_candidates). Same fail-open try as merge
        # itself — a broken emission must never cost the checkpoint.
        # Stamp ids BEFORE binding: fresh natives are only stamped inside
        # write_checkpoint (after this block), so without this every new
        # item binds with new_id="" and the event carries no target.
        # Setdefault-idempotent — write_checkpoint's re-stamp no-ops.
        store._stamp_item_ids(checkpoint)
        pairs = carry.bind_links(checkpoint, prev)
        # ONE forgotten-keys read for both emitters (#268): each writes to
        # the same append-only log, each must refuse a tombstoned value,
        # and both must see the same ledger the `resolved` set above was
        # computed from. A raise here aborts BOTH emissions and keeps the
        # checkpoint — the fail-safe direction either emitter would take
        # on its own.
        forgotten = store.forgotten_content_keys(project_dir=project)
        # D10.4: ONE judgement of the events ledger for both emitters. An
        # unproven ledger SKIPS every machine row written to it, so there is
        # nothing to emit and nothing to pay a read for per row.
        if store.emitters_open(project):
            _emit_supersede_candidates(pairs, events, project,
                                       forgotten=forgotten)
            # Corroboration rows land AFTER the candidates, deliberately:
            # the same capture can suggest a supersession and record an
            # agreement about the same item, and the corroboration reader
            # measures its count against the LATEST contradiction, so the
            # candidate has to be on the log first for that comparison to
            # be honest.
            _emit_corroborations(
                observed, events,
                _forgotten_item_ids(forgotten, checkpoint, prev),
                project, str(checkpoint.get("session_id") or ""))
    except identity.LOUD:
        raise
    except Exception:  # keep the unmerged checkpoint, proceed to write
        pass
    return checkpoint
