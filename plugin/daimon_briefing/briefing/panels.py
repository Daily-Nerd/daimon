"""The request panels of a briefing and the furniture that carries them.

The four peer-request panels (waiting on you, decided, still owed, overdue),
each as `(lines, cards)`, and the `Card`, `PanelBlock`, `Furniture` and
`Printed` types a composed briefing is built from. `briefing` builds the
furniture and lays it out; this module never imports it.
"""

from typing import NamedTuple

from .. import clock, display, loops_read, marks, requests
from ..invite import invite, pick
from ..marks import WARNING_MARK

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
    nothing (a slug, a foreign path). Rulings keep their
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


# ---- #694 PR 2: the recipient-side request panel ---------------------------

# Ruling-shaped (D2): always-present, skeleton furniture, capped and loud on
# overflow — never a section budget pressure is allowed to quietly thin out.
_REQUEST_PANEL_HEADER = marks.REQUEST_PANEL_HEADER

# An `ask` can be up to `requests.MAX_TEXT_CHARS` (2000 chars); the panel line is
# meant to be skimmable, not the full record — `daimon request inbox` has the
# rest. Same display-cap idiom as `briefing._truncate_agent_claim`, and the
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
    from .. import view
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
