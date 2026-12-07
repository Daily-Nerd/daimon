"""#1129: one set of helpers for foreign text shown in a title or a line.

Stdlib only. A record's text (an ask, a reason, a loop) is unbounded prose
written by someone else; every surface that shows it as a title bounds it
HERE, in its own lane, and never cuts a string it composed itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from . import marks, unsafe_text
from .invite import allows, invite
from .surfaces import ledger_hint as _ledger_hint

_SPACE_RE = re.compile(r"\s+")


def ledger_hint(name: str, state: str, detail: str = "",
                unscannable: str = "", *, on_status: bool = False) -> str:
    """The cure rule of the registry (`surfaces.ledger_hint`), with the
    commands this reader cannot run left out (#1502)."""
    return _ledger_hint(name, state, detail, unscannable,
                        on_status=on_status, can_run=allows)

# #1399: the characters that never display (what a terminal acts on, what
# reorders or hides text) live in `unsafe_text`, the one list. `printable` and
# `one_line` both apply it; `printable` keeps tab and newline, `one_line` none.
_UNSAFE_RE = unsafe_text.UNSAFE_RE


def has_unprintable(text) -> bool:
    """Whether `text` carries a control a terminal acts on (the write-time
    refusal of a baton). The format characters are not refused: every reader
    cleans them at render, whoever wrote the record."""
    return bool(unsafe_text.CONTROLS_RE.search(str(text or "")))


def printable(text):
    """`text` without the characters that never display (`_UNSAFE_RE`), for the
    few places that keep newlines (a baton's lines, a ceremony). Foreign text
    (a stored item, a ledger prose value, a baton) is data, and a reader's
    terminal must never take an instruction from it. A non-string is returned
    as it is. Tab and newline survive. A line renderer uses `one_line`."""
    if not isinstance(text, str):
        return text
    return _UNSAFE_RE.sub("", text)


def printable_tree(node):
    """`node` with `printable` applied to every string in it (dict values,
    list members), in place; returns `node`."""
    if isinstance(node, dict):
        for key, value in node.items():
            node[key] = (printable(value) if isinstance(value, str)
                         else printable_tree(value))
    elif isinstance(node, list):
        for index, member in enumerate(node):
            node[index] = (printable(member) if isinstance(member, str)
                           else printable_tree(member))
    return node


def line_tree(node, keep=()):
    """`node` with `one_line` applied to every string in it, in place, except
    the values of the dict keys named in `keep` (multi-line by design: they get
    `printable`). Flat is the default, so a field nobody declared cannot carry
    a line break to a renderer. Returns `node`."""
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(value, str):
                node[key] = printable(value) if key in keep else one_line(value)
            else:
                line_tree(value, keep)
    elif isinstance(node, list):
        for index, member in enumerate(node):
            if isinstance(member, str):
                node[index] = one_line(member)
            else:
                line_tree(member, keep)
    return node


_MIN_SENTENCE = 20
_SENTENCE_END_RE = re.compile(r"[.?!](?= [A-Z])")

# The cap on an evidence quote shown beside its item. One number with the
# agent-claim cap (`briefing._AGENT_CLAIM_EVIDENCE_CHARS`, pinned equal by a
# test): both are copy-pasted transcript spans shown as a skimmable hint.
QUOTE_CHARS = 120


def one_line(text) -> str:
    """Foreign `text` as one physical line made only of characters that
    display: every line break (what `str.splitlines` splits on) and whitespace
    run becomes one space, the characters in `_UNSAFE_RE` go, ends stripped.
    The breaks turn into spaces BEFORE the removal, so a carriage return
    never joins two words. Null-safe (`None` is the empty string)."""
    text = _SPACE_RE.sub(" ", str(text or ""))
    return _SPACE_RE.sub(" ", _UNSAFE_RE.sub("", text)).strip()


def shorten(text, limit: int, *, sentence: bool = False,
            hard: bool = False) -> str:
    """Bound `text` to `limit` characters on one line.

    The text is one-lined first and returned whole when it fits. Otherwise:

    - default: a cut at the last word boundary, taken only when it sits in
      the back half (else a hard cut), then `…`. The result INCLUDING the
      `…` never exceeds `limit`.
    - `sentence=True`: the first sentence when it fits and is not a stub,
      returned WITHOUT `…` (the one documented exception to "ends with `…`
      when cut"); else the default cut. This is the `requests.short_ask`
      shape, byte for byte.
    - `hard=True`: `text[:limit].rstrip() + "…"`, so `limit + 1` characters
      at most. The "never exceeds `limit`" promise belongs to the default
      mode only.
    """
    flat = one_line(text)
    if len(flat) <= limit:
        return flat
    if hard:
        return flat[:limit].rstrip() + "…"
    if sentence:
        first = _SENTENCE_END_RE.search(flat)
        if first and _MIN_SENTENCE <= first.end() <= limit:
            return flat[:first.end()]
    window = flat[:limit - 1]
    cut = window.rfind(" ") if flat[limit - 1] != " " else len(window)
    # A boundary in the first half would throw away most of the text (one
    # long token after a short prefix): hard cut instead.
    body = window[:cut] if cut >= limit // 2 else window
    return body.rstrip() + "…"


def quote_span(quote, text, limit: int = QUOTE_CHARS) -> str:
    """The quote as shown beside an item's text: "" when there is none or
    when the text already contains it (showing it twice is noise), else the
    quote on one line, cut to `limit` with `…`. Containment compares the
    one-lined forms; a word character at either edge of the quote must sit on
    a word edge in the text ("merge" is not contained in "merged"), while a
    punctuation edge needs no guard, so `(a, b)` is found inside `f(a, b)`.
    The caller passes the item's ORIGINAL text, never a budget-shortened
    copy. Display only: the stored quote is untouched."""
    flat = one_line(quote)
    if not flat:
        return ""
    head = r"(?<!\w)" if re.match(r"\w", flat[0]) else ""
    tail = r"(?!\w)" if re.match(r"\w", flat[-1]) else ""
    if re.search(head + re.escape(flat) + tail, one_line(text)):
        return ""
    return shorten(flat, limit)


# ---- #1132: how a withheld item is shown ----------------------------------

_WITHHELD_REASONS = ("forgotten", "quarantine", "closed")


def _check_reason(withheld) -> str:
    reason = withheld.reason
    if reason not in _WITHHELD_REASONS:
        raise ValueError(f"unknown withheld reason: {reason!r}")
    return reason


def withheld_marker(withheld) -> str:
    """The one-line marker for a `view.Withheld`: the reason, and for a
    quarantine its record id. Never the value, its key or the item id."""
    reason = _check_reason(withheld)
    if reason == "quarantine":
        suffix = f" {withheld.quarantine_id}" if withheld.quarantine_id else ""
        return f"[withheld: quarantine{suffix}]"
    if reason == "closed":
        return "[withheld: trust ledger unreadable]"
    return "[withheld: forgotten]"


def withheld_json(withheld) -> dict:
    """The JSON form: `{"state": "withheld"}` (the encoding `why` has always
    used) plus the reason, and a quarantine's record id."""
    out = {"state": "withheld", "reason": _check_reason(withheld)}
    if out["reason"] == "quarantine" and withheld.quarantine_id:
        out["quarantine_id"] = withheld.quarantine_id
    return out


# ---- #1132 PR 11b: the one candidate printer ---------------------------------


@dataclass(frozen=True)
class Candidate:
    """One row a binding verb could have bound. `verdict` is None for a row
    the reader may see and the `view.Withheld` for one it may not. `matched` is
    the value the query named when that differs from `text` (a record that
    holds several)."""

    id: str
    label: str
    text: str
    matched: str | None = None
    verdict: Any = None


def candidate_lines(rows, *, query, pointer, closed: bool = False,
                    hidden: int = 0) -> list[str]:
    """The lines a binding verb prints when it cannot bind. Visible rows print
    as `  <id>  [<label>] <text>` (with the matched value when it differs);
    quarantined and closed rows are counted in one line and never named; a
    forgotten row is absent. The count is not printed when the trust ledger is
    unreadable (`closed`): then every hit counts as withheld and the number
    would be a membership oracle, while the refusal the verb prints already
    says why. `hidden` adds withheld candidates the caller holds only as a
    count (`view.Match.withheld`). `pointer` is the verb's own "how to name it
    exactly" line."""
    visible = [r for r in rows if r.verdict is None]
    counted = 0 if closed else hidden + sum(
        1 for r in rows
        if r.verdict is not None and r.verdict.reason in ("quarantine", "closed"))
    lines: list[str] = []
    if visible:
        lines.append(f"ambiguous: matches {query!r}; candidates:")
        for r in visible:
            line = f"  {r.id}  [{r.label}] {r.text}"
            if r.matched is not None and r.matched != r.text:
                line += f" (matched: {r.matched})"
            lines.append(line)
    elif counted:
        lines.append(f"no visible item matches {query!r}")
    else:
        lines.append(f"no item matches {query!r}")
    if counted:
        lines.append(f"{counted} withheld item(s) also match; use the exact id "
                     "(daimon status --suppressed lists them)")
    lines.append(pointer)
    return lines


# ---- #1132 PR 9a: the one recall note ---------------------------------------

_RECALL_NOTES = {
    "stale": "the recall index could not be refreshed, so these results come "
             "from the last build and may be out of date",
    "closed": "part of this history is hidden because a trust ledger cannot "
              "be read",
}


def recall_note(notes) -> str | None:
    """The warning for the notes a recall carries, or None. The CLI, the MCP
    tool and the viewer all show recall's notes through this, so no surface
    words them differently. A note is a code; the lines name no project, no
    id and no count, so they cannot say how much is missing. `stale` and
    `closed` share one `recall:` line; `forget-incomplete` is the same line
    every other surface shows for it (a second line, same text)."""
    known = [_RECALL_NOTES[n] for n in ("stale", "closed") if n in notes]
    lines = [marks.warning("recall: " + "; ".join(known))] if known else []
    if "forget-incomplete" in notes:
        lines.append(forget_incomplete_note())
    if "author-skipped" in notes:
        lines.append(author_skipped_note())
    return "\n".join(lines) or None


# ---- #1132 PR 10: ledger-health notes, one presenter -------------------------
#
# A note is a CODE the readers carry and this module words. Every channel
# (briefing, status, recall, the projects verbs, the inbox, the viewer) shows
# the same line for the same code. A note names no slug, no id and no path; a
# count appears only outside tenant scope, because a count over buckets the
# caller may not list is enumeration.

NOTE_CAP = 5


def ledger_note(name: str, state: str, detail: str = "",
                unscannable: str = "") -> str:
    """`ledger:<name>:<state>`: the line for one ledger a reader read around."""
    shown = f" ({detail})" if detail else ""
    hint = ledger_hint(name, state, detail, unscannable)
    return marks.warning(f"{name} is {state}{shown}; {hint}")


def forget_incomplete_note() -> str:
    """`forget-incomplete`: some bucket's events ledger cannot be read, so the
    machine-wide forget set may be missing a tombstone."""
    return marks.warning("the forget set is incomplete: an events ledger "
                         "cannot be read"
                         + invite("daimon status", "; run: {}"))


def projects_closed_note(count: int, scoped: bool) -> str:
    """`projects-closed`: listed buckets whose trust ledger cannot be read."""
    if scoped:
        return marks.warning(
            "some projects have a trust ledger that cannot be read")
    return marks.warning(
        f"{count} project(s) have a trust ledger that cannot be read")


def stray_dirs_note(count: int, scoped: bool) -> str:
    """`stray-dirs`: directories in the store that are neither a bucket nor a
    known store-internal directory. Never read as buckets; named by count only,
    so the note cannot disclose a name."""
    if scoped:
        return marks.warning(
            "the store holds directories that are not a project")
    return marks.warning(
        f"{count} store directory(ies) are not a project and were not read")


def sender_skipped_note(count: int, scoped: bool) -> str:
    """`sender-skipped`: foreign buckets left out of an inbox join because
    their requests ledger is not proven."""
    if scoped:
        return marks.warning(
            "some senders skipped: a requests ledger cannot be read")
    return marks.warning(
        f"{count} sender(s) skipped: a requests ledger cannot be read")


def author_skipped_note() -> str:
    """`author-skipped`: a teammate's published ledger (forgets or
    quarantines) cannot be read, is over the size cap, or has a torn tail."""
    return marks.warning("a teammate's published forget or quarantine ledger "
                         "cannot be read; their checkpoints are not admitted")


def team_closed_note() -> str:
    """`team-closed`: this project's own events ledger cannot be read, so no
    teammate's checkpoint is shown (their copy of a value this project forgot
    could not be told from any other)."""
    return marks.warning("this project's events ledger cannot be read; "
                         "teammates' checkpoints are not shown"
                         + invite("daimon status", "; run: {}"))


def sender_degraded_note(count: int, scoped: bool) -> str:
    """`sender-degraded`: foreign requests ledgers with torn lines, read
    around."""
    if scoped:
        return marks.warning("some senders have a requests ledger with torn "
                             "lines; their asks may be incomplete")
    return marks.warning(f"{count} sender(s) have a requests ledger with "
                         "torn lines; their asks may be incomplete")


def elsewhere_skipped_note(count: int, scoped: bool) -> str:
    """`elsewhere-skipped`: other projects left out of a count or a listing
    because one of their ledgers cannot be read."""
    if scoped:
        return marks.warning("some other projects skipped: a ledger cannot "
                             "be read")
    return marks.warning(f"{count} other project(s) skipped: a ledger "
                         "cannot be read")


def elsewhere_degraded_note(count: int, scoped: bool) -> str:
    """`elsewhere-degraded`: other projects whose ledger has torn lines,
    counted around them."""
    if scoped:
        return marks.warning("some other projects have a ledger with torn "
                             "lines; their counts may be incomplete")
    return marks.warning(f"{count} other project(s) have a ledger with torn "
                         "lines; their counts may be incomplete")


def elsewhere_fold_failed_note(failures: list, scoped: bool) -> str:
    """`elsewhere-fold-failed` (#1338): requests from other projects whose
    fold raised and were left out of the count. Names each origin bucket and
    the error class, unless the home is tenant scoped (then only the count)."""
    if scoped:
        return marks.warning(
            f"{len(failures)} other project(s) have requests that could not "
            "be folded; their counts may be incomplete")
    named = ", ".join(f"{slug or '(local)'} ({err})" for slug, err in failures)
    return marks.warning(
        f"requests from {named} could not be folded and were skipped; "
        "their counts may be incomplete")


def pending_serialize_note() -> str:
    """#1328: a serialize of this project is live right now, so a fresher
    checkpoint is being written and the briefing may be one session behind.
    The one wording every briefing surface carries."""
    return marks.warning(
        "a serialize is in flight — this briefing may be one session "
        "behind"
        + (invite("daimon brief", "; re-run `{}` in a few minutes for the "
                                  "fresh one.")
           or "; a fresher one is ready in a few minutes."))


def admission_refused_note(count: int, state: str, hint: str) -> str:
    """`admission-refused`: sessions of THIS project that were not serialized
    because its events ledger is not proven. The caller's own project, so the
    count is allowed under tenant scope; it names no id, no path, no slug."""
    return marks.warning(
        f"{count} session(s) of this project not serialized: events.jsonl is "
        f"{state}; {hint}" + invite("daimon heal", ", then {}"))


def serialize_log_unreadable_note() -> str:
    """`log-unreadable`: serialize.log exists but could not be read, so no
    session's state was folded from it. Names no path."""
    return marks.warning("serialize.log could not be read; sessions that "
                         "depend on it are reported unknown")


def heartbeats_unreadable_note() -> str:
    """`heartbeats-unreadable`: the heartbeat directory could not be listed,
    so no session was seen as running from its stamp."""
    return marks.warning("the serialize heartbeat directory could not be "
                         "read; a running serialize may be reported unknown")


def serialize_outside_window_note() -> str:
    """`outside-window`: a requested session is older than the tail of
    serialize.log the read covers, so its state is unknown, not finished."""
    return marks.warning("some requested sessions are older than the window of "
                         "serialize.log that was read; their state is unknown")


def lost_sessions_line(n: int) -> str:
    """`status`: sessions that failed and whose transcript is gone. Nothing is
    left to capture, so they are counted apart from the outstanding failures."""
    return f"lost: {n} (never captured, transcript gone)"


def serialize_log_cut_line() -> str:
    """`status`: serialize.log is longer than the window that is read."""
    return ("serialize.log is longer than the window that is read; "
            "older lines are not read")


def heal_epoch_ignored_note() -> str:
    """`presumed_dead_before` was passed with a heal that names no single
    project (`everywhere=True`, or only `sessions`): the assertion is scoped to
    one project (D11), so it relaxed nothing."""
    return marks.warning("presumed_dead_before was ignored: it applies to one "
                         "named project, not to a machine-wide heal")


def heal_no_project_note() -> str:
    """A heal read named no project, no sessions and not `everywhere`: it
    plans nothing rather than widening itself to the whole machine."""
    return marks.warning("no project to heal: pass project_dir, sessions, or "
                         "everywhere=True; nothing was planned")


def heal_window_note() -> str:
    """The heal plan read only the tail of serialize.log (D5); a failure older
    than that window is not in it."""
    return marks.warning("the heal plan covers only the recent window of "
                         "serialize.log; older failures are not listed")


def heal_child_exit_note(code: int) -> str:
    """The waited-on `daimon heal --all` child exited non-zero; the outcomes
    beside it say which sessions did not heal."""
    return marks.warning(f"the heal child exited with status {code}; check "
                         "the outcomes for the sessions that did not heal")


def heal_launch_failed_note(error: str) -> str:
    """The heal child could not be started. `error` is the exception TYPE
    only; a message can carry a path."""
    return marks.warning(f"the heal child could not be started ({error})")


class Capped(tuple):
    """A tuple of note lines that has been capped, remembering every line it
    was capped from (`all`), so a later composition point can add its own
    notes and cap ONCE over the whole set instead of appending after a cap.
    Equal to the plain tuple it looks like."""

    all: tuple = ()


def cap_notes(lines, cap: int = NOTE_CAP) -> "Capped":
    """`lines` limited to `cap`, then `notes-capped` with the rest counted."""
    lines = tuple(lines)
    shown = lines if len(lines) <= cap else lines[:cap] + (marks.warning(
        f"and {len(lines) - cap} more notes"
        + invite("daimon status", "; run: {}")),)
    out = Capped(shown)
    out.all = lines
    return out


def all_notes(notes) -> tuple:
    """Every note line behind `notes`: what a `cap_notes` result was capped
    from, or the tuple itself when it was never capped."""
    return tuple(getattr(notes, "all", None) or notes)


def merge_notes(base, extra) -> "Capped":
    """`base` (capped or not) joined with `extra`, each line once, capped
    once: the one cap of a surface that composes notes from several reads."""
    return cap_notes(dict.fromkeys([*all_notes(base), *extra]))
