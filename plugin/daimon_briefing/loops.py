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

from . import clock, config, display, focus, policy, store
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


class LoopClosed(ValueError):
    """The loop this text names was closed (resolved or forgotten). Reopening
    it is `daimon reverify`, which wants evidence. Nothing was written."""


class LoopCapReached(RuntimeError):
    """The project already holds `config.carry_max()` loops that no checkpoint
    has absorbed yet. Nothing was written."""


class LoopNotRecorded(RuntimeError):
    """The row was not appended (daimon disabled or project unknown)."""


@dataclass(frozen=True)
class Opened:
    """What `open_loop` did: the loop's id, and whether it was already open (an
    idempotent repeat writes no row)."""

    loop_id: str
    already_open: bool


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


def open_loop(project, text: str, *, session: str | None = None,
              source: str) -> Opened:
    """Open a loop in `project` (a path) from `text`, with `source` the tier
    of the row.

    Idempotent: a loop already live (in the checkpoint chain or pending)
    writes nothing and answers `already_open`. Raises what `validate` raises,
    `LoopClosed` for the id of a closed loop, `LoopCapReached` past the
    pending cap, `config.ProjectWriteRefused` for a project that only resolved
    elsewhere because home is a git repository, and `LoopNotRecorded` when
    nothing was appended."""
    text = validate(text)
    target = config.resolve_project_dir_for_write(str(project),
                                                  allow_slug=False)
    loop_id, stored = _mint(text, target)
    resolutions = store.resolutions(project_dir=target)
    if store.is_resolved(resolutions.get(loop_id)):
        raise LoopClosed(
            f"{loop_id} was closed; `daimon reverify {loop_id} --evidence "
            "\"...\"` reopens it")
    body = store.read_latest_body(target, route=store.Route.OWN,
                                  admit=store.Admit.ANY)
    held = ((body or {}).get("working_context") or {}).get("open_questions")
    if any(isinstance(i, dict) and i.get("id") == loop_id
           for i in held or []):
        return Opened(loop_id, True)
    path = store._events_path(store._resolved(target))
    rows = store.jsonl_rows(path)
    pending = store.pending_opens(
        rows, since_ns=store.created_ns((body or {}).get("created")) or 0,
        resolutions=resolutions)
    if any(i["id"] == loop_id for i in pending):
        return Opened(loop_id, True)
    if len(pending) >= config.carry_max():
        raise LoopCapReached(
            f"{len(pending)} opened loops are waiting for a checkpoint; "
            "resolve some or let a session serialize first")
    extra = {"loop_id": loop_id, "session": session or None,
             "order": clock.now_ns()}
    if not store.write_event(
            store.opened_ref(loop_id), "open", kind=store.OPENED_KIND,
            project_dir=target, item_text=stored, source=source,
            writer=Writer.HUMAN, extra=extra):
        raise LoopNotRecorded(
            "loop not recorded (daimon disabled or project unknown)")
    return Opened(loop_id, False)


def write(project, text: str, *, session: str | None = None) -> Opened:
    """`open_loop` for a host that holds no person at the keyboard: always the
    agent tier, whatever terminal the process happens to have. It never asks
    the terminal (`api.open_loop`)."""
    return open_loop(project, text, session=session,
                     source=store.observed_event_source(False))
