"""Opening a loop mid-session: the one owner of its limits, its checks and the
write.

Loop EXISTENCE belongs to the checkpoint chain, and the only way into the
chain is a whole-state write at the end of a session. Resolving, reopening and
forgetting a loop already have rows on `events.jsonl`; opening was the one
lifecycle act with no door. `open_loop` is that door: it appends ONE `opened`
row (`store.OPENED_KIND`) and nothing else. The row is pending while it is
newer than the latest checkpoint (`store.pending_opens`, computed, never
stored), the view shows it before any serialize (`view.with_pending`), and the
next checkpoint write absorbs it (`carry.absorb`, from
`capture.carry_forward`), after which the chain owns it like every other loop.

`daimon loops add` and `api.open_loop` call this function and differ only in
the tier of the row: the CLI writes what it observed of the terminal, the api
always writes agent tier, as `handoff.write` does. An agent's open can add
work; it can never close, withhold or verify anything.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import (channels, clock, config, display, focus, marks, pending, policy,
               requests, store, view)
from .surfaces import Writer

# A loop is a briefing line, not a paragraph: over-cap input is REFUSED, never
# truncated, because the author trims it.
MAX_CHARS = 500

# A `[o-...]` in the text would read as the loop's own handle to a parser that
# takes the last bracketed id of a briefing line.
_FORGED_HANDLE = re.compile(r"\[\s*" + focus.ITEM_ID_SHAPE.pattern + r"\s*\]")


class LoopTextRefused(ValueError):
    """The text cannot become a loop (empty, over the cap, more than one line,
    a control character, a forged handle, or a value that was forgotten).
    Nothing was written."""


class LoopParentRefused(ValueError):
    """The parent is not an id this project can parent a step on: malformed,
    a request this project did not accept or no longer owes, or a loop that
    is not live. Nothing was written."""


class LoopClosed(ValueError):
    """The loop this text names was closed (resolved or forgotten). Reopening
    it is `daimon reverify`, which wants evidence. Nothing was written."""


class LoopCapReached(RuntimeError):
    """The project already holds `config.carry_max()` loops that no checkpoint
    has absorbed yet. Nothing was written."""


class LoopBlockerRefused(ValueError):
    """A `blocked_by` referent the door will not take: malformed, unknown to
    this project, the loop itself, or one that would close a cycle. Nothing
    was written."""


class LoopNotRecorded(RuntimeError):
    """The row was not appended (daimon disabled or project unknown)."""


@dataclass(frozen=True)
class Opened:
    """What `open_loop` did: the loop's id, and whether it was already open (an
    idempotent repeat writes no row)."""

    loop_id: str
    already_open: bool
    parent: str | None = None


def validate(text) -> str:
    """The loop text as it will be stored: stripped. Raises `LoopTextRefused`
    for an empty one, one over `MAX_CHARS`, one with a line break or a control
    character, or one that carries an id-shaped bracket token."""
    text = (text or "").strip()
    if not text:
        raise LoopTextRefused("nothing to open: the loop text is empty")
    if len(text) > MAX_CHARS:
        raise LoopTextRefused(
            f"loop text is {len(text)} chars, over the {MAX_CHARS} limit: a "
            "loop is one line of work still owed; trim it")
    if any(c in text for c in "\n\r\t") or display.has_unprintable(text):
        raise LoopTextRefused(
            "loop text must be a single line without control characters")
    if _FORGED_HANDLE.search(text):
        raise LoopTextRefused(
            "loop text carries an id-shaped [token]; the handle is minted "
            "by daimon")
    return text


def _mint(text: str, project) -> tuple[str, str]:
    """`(loop_id, stored text)` as a checkpoint write would admit it: the same
    redaction, the same forget gate and the same content-hashed id, by running
    the one admission on a one-item checkpoint."""
    probe = {"working_context": {"open_questions": [
        {"text": text, "trust": "inferred"}]}}
    policy.admit_checkpoint(probe, store.forgotten_content_keys(project))
    items = probe["working_context"]["open_questions"]
    if not items:
        raise LoopTextRefused(
            "this value was forgotten for this project; it cannot be opened "
            "again")
    return items[0]["id"], items[0]["text"]


_REQUEST_ID = re.compile(marks.REQUEST_ID_PATTERN)
_LOOP_ID = re.compile(focus.ITEM_ID_SHAPE.pattern)


def _check_parent(parent: str, project, loop_id: str) -> str:
    """The parent as it will be stored, or `LoopParentRefused`. Checked once,
    here, at the one door a parent enters by: a request id must be owed by
    THIS project, a loop id must be live in it (pending ones count). A parent
    exists before its child, so no cycle can form."""
    parent = (parent or "").strip()
    if _REQUEST_ID.fullmatch(parent):
        if not requests.owes(parent, project_dir=project):
            raise LoopParentRefused(
                f"{parent} is not a request this project accepted and still "
                "owes (`daimon request inbox` lists them)")
        return parent
    if parent.startswith("o-") and _LOOP_ID.fullmatch(parent):
        if parent == loop_id or not view.match(project, parent,
                                               how="id").hits:
            raise LoopParentRefused(
                f"{parent} is not a live loop of this project "
                "(`daimon loops` lists them)")
        return parent
    raise LoopParentRefused(
        "a parent is a request id (q-...) this project owes or a live loop "
        "id (o-...)")


MAX_BLOCKERS = 8


def _live_loop(project, rows, resolutions, loop_id: str) -> bool:
    """Whether `loop_id` is a loop of this project that is still open: an
    owed one (an `opened` row) or one a checkpoint holds, and not closed."""
    if store.is_resolved(resolutions.get(loop_id)):
        return False
    return (loop_id in store.opened_loop_ids(rows)
            or bool(view.match(project, loop_id, how="id").hits))


def _live_target(project, rows, resolutions, target_id: str) -> bool:
    """Whether `target_id` is something of this project that can wait: a live
    loop, or a request this project accepted and still owes. Owed work has
    those two carriers (#1516); the link row is the same for both."""
    if _REQUEST_ID.fullmatch(target_id or ""):
        return requests.owes(target_id, project_dir=project)
    return (bool(_LOOP_ID.fullmatch(target_id or ""))
            and _live_loop(project, rows, resolutions, target_id))


def _reaches(edges: dict, start: str, goal: str) -> bool:
    seen, stack = set(), [start]
    while stack:
        node = stack.pop()
        if node == goal:
            return True
        if node in seen:
            continue
        seen.add(node)
        stack.extend(edges.get(node, ()))
    return False


def _check_blockers(blocked_by, project, rows, resolutions,
                    loop_id: str) -> tuple[str, ...]:
    """The blockers as they will be stored, or `LoopBlockerRefused`. Checked
    once, here, at the one door a link enters by: a request id this project
    knows (sent or owed), a live loop of this project, or an item waiting in
    its human queue. A loop never blocks on itself or around a cycle. A later
    read still fails closed on an id that stops resolving."""
    if isinstance(blocked_by, str) or not isinstance(blocked_by, (list, tuple)):
        raise LoopBlockerRefused("blocked_by is a list of ids")
    ids = tuple(dict.fromkeys(str(b or "").strip() for b in blocked_by))
    if len(ids) > MAX_BLOCKERS:
        raise LoopBlockerRefused(f"at most {MAX_BLOCKERS} blockers per loop")
    edges = {k: v[0] for k, v in store.loop_blockers(rows).items()}
    queue = None
    for ref in ids:
        if ref == loop_id:
            raise LoopBlockerRefused("a loop cannot block on itself")
        if _REQUEST_ID.fullmatch(ref):
            if requests.join(project).by_id.get(ref) is None:
                raise LoopBlockerRefused(
                    f"{ref} is not a request this project knows")
            if _reaches(edges, ref, loop_id):
                raise LoopBlockerRefused(
                    f"{ref} already waits on {loop_id}: that would be a cycle")
        elif ref.startswith("o-") and _LOOP_ID.fullmatch(ref):
            if not _live_loop(project, rows, resolutions, ref):
                raise LoopBlockerRefused(
                    f"{ref} is not a live loop of this project "
                    "(`daimon loops` lists them)")
            if _reaches(edges, ref, loop_id):
                raise LoopBlockerRefused(
                    f"{ref} already waits on {loop_id}: that would be a cycle")
        elif ref[:2] in ("r-", "a-") and _LOOP_ID.fullmatch(ref):
            if queue is None:
                queue = {r.get("id") for r in pending.queue_typed(
                    project_dir=project).rows}
            if ref not in queue:
                raise LoopBlockerRefused(
                    f"{ref} is not waiting in this project's decision queue")
        else:
            raise LoopBlockerRefused(
                "a blocker is a request id (q-...), a live loop id (o-...) "
                "or a decision id (r-... or a-...)")
    return ids


def _write_link(target, loop_id: str, ids, source: str) -> None:
    if not store.write_event(
            store.loop_link_ref(loop_id), "set", kind=store.LOOP_LINK_KIND,
            project_dir=target, source=source, writer=Writer.HUMAN,
            extra={"loop_id": loop_id, "blocked_by": list(ids),
                   "order": clock.now_ns()}):
        raise LoopNotRecorded(
            "blocked_by not recorded (daimon disabled or project unknown)")


def block(project, loop_id: str, blocked_by, *, source: str,
          channel: str) -> tuple:
    """Say what the loop `loop_id` of `project` is waiting on, replacing any
    earlier statement (an empty list clears it). Raises `LoopBlockerRefused`
    for a loop that is not live here or a referent the door refuses. `source` is
    the tier of the link row and `channel` the one of the note to a requester;
    the caller observed both (`cli/_observe.write_identity`), this module never
    derives one from the other."""
    target = config.resolve_project_dir_for_write(str(project),
                                                  allow_slug=False)
    path = store._events_path(store._resolved(target))
    rows = store.jsonl_rows(path)
    resolutions = store.fold_resolutions(rows)
    if not _live_target(target, rows, resolutions, loop_id):
        raise LoopBlockerRefused(
            f"{loop_id} is not a live loop of this project, nor a request "
            "it accepted and still owes")
    ids = _check_blockers(blocked_by, target, rows, resolutions, loop_id)
    if store.loop_blockers(rows).get(loop_id, ((), ""))[0] != ids:
        _write_link(target, loop_id, ids, source)
    if _REQUEST_ID.fullmatch(loop_id):
        _tell_requester(target, loop_id, ids, channel, rows)
    return ids


_NOTE_NONE = "no longer waiting on anything"
_NOTE_PREFIX = "waiting on "
# The told set is data on the reply (its evidence), never read back out of the
# note text: the text is for a person and may carry commas, brackets or ids.
_TOLD_PREFIX = "blockers:"
# A loop's text in the note is cut here: eight blockers of this length still
# fit the reply note limit with room to spare.
_NOTE_TEXT_CHARS = 120


def _told_marker(ids) -> str:
    return " ".join((_TOLD_PREFIX, *ids))


def _told_set(reply: dict) -> tuple | None:
    """The blocker set one reply told the requester, or None when the reply
    is not a blocker note. The structured marker wins; a note written before
    the marker existed is still read by its text."""
    marker = str(reply.get("evidence") or "")
    if marker.startswith(_TOLD_PREFIX):
        return tuple(marker[len(_TOLD_PREFIX):].split())
    note = str(reply.get("note") or "")
    if note == _NOTE_NONE:
        return ()
    if note.startswith(_NOTE_PREFIX):
        return tuple(i.strip() for i in note[len(_NOTE_PREFIX):].split(","))
    return None


def _noted_set(target, request_id: str) -> tuple:
    """The blocker set named by the LAST blocker note on the request (empty
    when there is none). The note is what the requester can see, so it, not
    the link, is what "did the sender hear this set" is compared against."""
    record = requests.recipient_join(project_dir=target).get(request_id) or {}
    for reply in reversed(record.get("replies") or []):
        told = _told_set(reply)
        if told is not None:
            return told
    return ()


def _loop_text(project, rows, loop_id: str) -> str | None:
    """The text of a live loop of this project as the requester may read it
    (one line, cut), or None for a loop whose text is withheld. A checkpoint
    copy is the current wording; an owed loop not yet in one has its opening
    row's."""
    found = view.match(project, loop_id, how="id")
    if found.hits:
        text = found.hits[0].item.get("text")
    elif found.withheld:
        return None
    else:
        text = next((r.get("item_text") for r in rows
                     if isinstance(r, dict) and r.get("kind") == store.OPENED_KIND
                     and r.get("loop_id") == loop_id), None)
    return display.shorten(text, _NOTE_TEXT_CHARS) if text else None


def _note_for(project, rows, ids) -> str:
    """The note a person reads: a loop blocker by id and text (the requester
    cannot read this project's loops), a request blocker by bare id (it can
    read its own requests)."""
    if not ids:
        return _NOTE_NONE
    named = []
    for i in ids:
        text = None if _REQUEST_ID.fullmatch(i) else _loop_text(project, rows, i)
        named.append(f"{i} ({text})" if text else i)
    return _NOTE_PREFIX + ", ".join(named)


def _tell_requester(target, request_id: str, ids, channel: str,
                    rows) -> None:
    """A recipient-side link is invisible to the requester (it cannot read
    this project's events ledger, scars 0055 and 0056), so the set is also
    said in a `replied` note: the one row that already crosses, with no new
    event type. Written only when the set differs from the one the last
    blocker note told, so a repeated block is not a second note, rewording a
    loop is not one either, and a block run again after a failed note write
    repairs the missed one."""
    if tuple(ids) == _noted_set(target, request_id):
        return
    note = _note_for(target, rows, ids)
    try:
        requests.reply(request_id, note, _told_marker(ids), channel=channel,
                       project_dir=target)
    except requests.RequestError as exc:
        raise LoopNotRecorded(
            f"blocked_by recorded, but the note to the requester was not: "
            f"{exc}; run the same command again to send it") from exc


def _link_after(target, loop_id: str, blockers, source: str) -> None:
    """The `blocked_by` an open names, written once the loop has its row (and
    only when it differs from what the ledger already says)."""
    if blockers is None:
        return
    rows = store.jsonl_rows(store._events_path(store._resolved(target)))
    if store.loop_blockers(rows).get(loop_id, ((), ""))[0] != blockers:
        _write_link(target, loop_id, blockers, source)


def open_loop(project, text: str, *, parent: str | None = None,
              blocked_by=None, session: str | None = None,
              source: str) -> Opened:
    """Open a loop in `project` (a path) from `text`, with `source` the tier
    of the row.

    Idempotent: a loop already live (in the checkpoint chain or pending)
    writes nothing and answers `already_open`. Raises what `validate` raises,
    `LoopParentRefused` for a parent that is not owed or not live,
    `LoopClosed` for the id of a closed loop, `LoopCapReached` when the
    project already owes `carry_max` loops (an opened loop is exempt from the
    carry's own cap, so the bound is here), `config.ProjectWriteRefused` for a project that only resolved
    elsewhere because home is a git repository, and `LoopNotRecorded` when
    nothing was appended."""
    text = validate(text)
    target = config.resolve_project_dir_for_write(str(project),
                                                  allow_slug=False)
    loop_id, stored = _mint(text, target)
    if parent is not None:
        parent = _check_parent(parent, target, loop_id)
    resolutions = store.resolutions(project_dir=target)
    blockers = None
    if blocked_by is not None:
        blockers = _check_blockers(
            blocked_by, target,
            store.jsonl_rows(store._events_path(store._resolved(target))),
            resolutions, loop_id)
    if store.is_resolved(resolutions.get(loop_id)):
        raise LoopClosed(
            f"{loop_id} was closed; `daimon reverify {loop_id} --evidence "
            "\"...\"` reopens it")
    body = store.read_latest_body(target, route=store.Route.OWN,
                                  admit=store.Admit.ANY)
    held = ((body or {}).get("working_context") or {}).get("open_questions")
    if any(isinstance(i, dict) and i.get("id") == loop_id
           for i in held or []):
        _link_after(target, loop_id, blockers, source)
        return Opened(loop_id, True, parent)
    path = store._events_path(store._resolved(target))
    rows = store.jsonl_rows(path)
    pending = store.pending_opens(
        rows, since_ns=store.created_ns((body or {}).get("created")) or 0,
        resolutions=resolutions)
    if any(i["id"] == loop_id for i in pending):
        _link_after(target, loop_id, blockers, source)
        return Opened(loop_id, True, parent)
    owed = store.live_opened_ids(rows, resolutions)
    if len(owed) >= config.carry_max():
        raise LoopCapReached(
            f"{len(owed)} loops are already owed and none is closed; "
            "an opened loop never decays, so resolve some first "
            "(`daimon loops` lists them)")
    extra = {"loop_id": loop_id, "session": session or None,
             "parent": parent, "order": clock.now_ns()}
    if not store.write_event(
            store.opened_ref(loop_id), "open", kind=store.OPENED_KIND,
            project_dir=target, item_text=stored, source=source,
            writer=Writer.HUMAN, extra=extra):
        raise LoopNotRecorded(
            "loop not recorded (daimon disabled or project unknown)")
    _link_after(target, loop_id, blockers, source)
    return Opened(loop_id, False, parent)


def write(project, text: str, *, parent: str | None = None,
          blocked_by=None, session: str | None = None) -> Opened:
    """`open_loop` for a host that holds no person at the keyboard: always the
    agent tier, whatever terminal the process happens to have. It never asks
    the terminal (`api.open_loop`)."""
    return open_loop(project, text, parent=parent, blocked_by=blocked_by,
                     session=session,
                     source=store.observed_event_source(False))


def block_write(project, loop_id: str, blocked_by) -> tuple:
    """`block` for a host with no person at the keyboard: always agent tier."""
    return block(project, loop_id, blocked_by,
                 source=store.observed_event_source(False),
                 channel=channels.AGENT_CHANNEL)


def children_json(children) -> list:
    """The open steps of a parent as `--json` carries them."""
    return [{"loop_id": str(c.get("id")),
             "text": display.one_line(c.get("text"))} for c in children]


def children_warning(parent: str, children) -> list:
    """The lines that say a parent was closed with steps still open: one
    header and one line per step. A warning, never a refusal: the steps are
    agent-authored, and an agent's open must not be able to block a close."""
    return ([f"warning: open steps under {parent}: still open, not closed "
             "by this"]
            + [f"  {c.get('id')}: {display.one_line(c.get('text'))}"
               for c in children])
