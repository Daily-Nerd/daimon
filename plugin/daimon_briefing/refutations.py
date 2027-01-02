"""Project-scoped negative-knowledge ledger (#573).

Refutations are not checkpoint items.  They describe approaches that lost
under named evidence and scope, so their lifetime cannot depend on checkpoint
carry, ranking, or an LLM re-emitting the wording.  This module owns a separate
append-only stream and a deterministic lifecycle fold.

The write path is deliberately zero-LLM.  Agent assertions remain candidates;
only explicit human ratification (or a future typed mechanical verifier) makes
one active.

Evidence is CITED, not verified (#576).  `_evidence` validates the shape of a
`kind:payload` source and nothing else: it does not resolve the reference, does
not check that the measurement or artifact exists, and cannot establish that it
entails the verdict.  That is why evidence text alone never activates a
permanent negative guard, and why every surface that renders a source says so.

#693 widened this ledger, deliberately, to BOTH polarities: rulings are
human-ratified standing constraints — positive records — sharing the id
space, fields, deletion, and audit machinery.  Polarity lives in the founding
event name (`ruled` vs `asserted`), derived at fold time, never in a
caller-supplied field, and the lifecycle is polarity-asymmetric: no agent
path changes what a ruling renders.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import NamedTuple

from . import (channels, clock, config, identity, jsonl, normalize, policy,
               redact, scope, storage, store, surfaces, verdicts)
from .authority import channels as known_channels
from .authority import of_channel, of_row, signable_problem
from .authority import table as authority_table
from .surfaces import WritePosture, Writer


VERSION = 1
EVENTS = frozenset({
    "asserted", "ratified", "activated", "revised",
    "overturn-proposed", "overturned",
    # #693: polarity lives in the FOUNDING EVENT NAME. An older reader's
    # events() drops unknown names and its fold treats the orphan lifecycle
    # rows as inert, so an old install never renders a ruling as a
    # refutation — it simply does not see it.
    "ruled", "revision-proposed",
})
STATES = frozenset({"candidate", "active", "overturned"})
# The human transitions, by the row that records them: the states each may be
# given in. A ratify of an ACTIVE ruling is further held to a pending revision
# to accept (`_ratify_open`). The fold and the verbs' checks both read this one
# table.
HUMAN_TRANSITIONS = {
    "ratified": frozenset({"candidate", "active"}),
    "overturned": frozenset({"candidate", "active"}),
}
# #943: the lifecycle of a record's check, DERIVED from its state in `fold`
# and never stored. `proposed` is not a mode: a candidate's check never
# reaches a host. A state this table does not know reads as `proposed`.
CHECK_LIFECYCLES = {"candidate": "proposed", "active": "armed",
                    "overturned": "disarmed"}
# #1238: why a record left its state, stamped on the `overturned` and
# `overturn-proposed` rows. "rejected" = it was a candidate that never earned
# ratification; "retired" = it was active and stopped applying. A label, not
# a state: STATES is unchanged because every consumer gates on those three
# values, and the fold reaches `overturned` either way. Derived from the
# record at write time by `_close_reason`, never accepted from a caller.
OVERTURN_REASONS = frozenset({"rejected", "retired"})
AUTHORITIES = frozenset({"agent", "human", "mechanical"})
# Authority is a property of the WRITE PATH, never a caller's claim about
# itself. `--by human` was a flag whose only function was to let the caller
# assert its own authority, which is the echo-defense hole (#512) and the
# self-assigned-identity hole (scar 0032) one layer up: an actor acting as
# witness for its own claim.
#
# A channel is OBSERVED by the writer and recorded on every row, so authority
# follows from it rather than from an argument. The CLI can observe only two of
# these. `ui` and `signed` are reachable exclusively from an in-process writer,
# which is what forces a future UI to be a WRITER rather than a wrapper around
# the deleted flag: if the CLI could emit `ui`, an agent shelling out could too.
#
# Nothing local is unforgeable. A caller with machine access can allocate a pty
# or drive a UI. The claim this earns is not proof but provenance: forgery costs
# deliberate impersonation instead of one word, and the channel stays auditable
# afterwards. That is strictly more than the zero bits recorded before.
#
# #1109 Slice 0: the shared four channels (`cli-agent`/`cli-tty`/`ui`/
# `signed`) and `CHANNEL_LABEL` now live in `channels.py`, imported
# unchanged — this module's effective mapping is identical to before, plus
# the `mechanical` tier `channels.py` itself does not carry (#581's future
# automatic activation; `relations.py` never needed it and does not gain it
# for free by importing the same base).
#
# #1301: the table itself lives in `authority.py`, the one owner of the tier a
# row carries. These two names stay bound to it for importers that pin them;
# nothing in the package reads a tier through them.
CHANNEL_AUTHORITY = authority_table("refutations")
CHANNELS = known_channels("refutations")
CHANNEL_LABEL = channels.CHANNEL_LABEL


def _channel_of(row: dict) -> str:
    """A row's channel as a lookup key for CHANNEL_LABEL.

    Rows are read off disk, so the field can be absent or non-str. Neither map
    carries an empty-string key, so an unusable channel misses on "" exactly
    as a None missed before, and the lookup still yields None. Deriving the
    key here keeps that reasoning in one place rather than at twelve call
    sites.
    """
    return str(row.get("channel") or "")


_EVENT_RANK = {
    # Same-order ambiguity fails toward less authority: ratification before a
    # revision leaves the revision candidate; overturn remains last.
    # `revision-proposed` ties with `overturn-proposed` deliberately and the
    # tie is meaningless — they write different fold keys, and rank only
    # breaks same-`order` ties (same-nanosecond and test clocks).
    "asserted": 0,
    "ruled": 0,
    "ratified": 1,
    "activated": 1,
    "revised": 2,
    "revision-proposed": 3,
    "overturn-proposed": 3,
    "overturned": 4,
}
_REF_ID_RE = re.compile(r"r-[0-9a-f]{12}")
_ISSUE_RE = re.compile(r"(?:issue:|#)(\d+)\b", re.IGNORECASE)
# #928: `receipt` is a signed receipt reference (a ratification or an
# enforcement action signed out of band). Recorded like every other kind:
# cited, not verified; resolving pointers is #581's territory.
_EVIDENCE_KINDS = frozenset({
    "message", "transcript", "artifact", "issue", "measurement", "url",
    "receipt",
})
_SPACE_RE = re.compile(r"\s+")
_MAX_TEXT = 2000
_MAX_ANCHORS = 24
_MAX_EVIDENCE = 24
# #693: a standing rule needing more is a document, not a ruling — capped at
# WRITE time so the render never has to truncate one (a clipped conditional
# rule is a different rule). Creates two validation regimes in one id space;
# a ruling can never be minted to collide with a long-subject refutation.
_MAX_RULING_TEXT = 280
# Best-effort growth containment for the two agent-writable proposal
# channels on a ruling (append is unlocked, so this is not an invariant;
# read-side boundedness comes from latest-wins in the fold).
_MAX_OPEN_PROPOSALS = 3

# #943: a ruling may carry a CHECK, a script the host runs before the action
# the ruling governs. The body is stored in the row so the check travels with
# the ruling (constraint 5); a host-local path is refused because a path is
# invisible to every other host the same human uses. The hash is computed
# by the writer over the stored bytes and never accepted from a caller:
# ratify pins it the way `verdict_key` pins the rule text.
CHECK_INTENTS = frozenset({"enforce", "warn", "record-only"})
_MAX_CHECK_BODY = 8192
_MAX_CHECK_MATCH = 200
_CHECK_PATH_RE = re.compile(r"\s*(?:~|/|\./)[^\s]*\s*")
# #943 slice 2, widening the rule above from the whole body to each LINE.
# The bare-path refusal catches `~/.claude/voicegate.sh` as an entire body; a
# body that merely CALLS one passes it, and then the check travels to another
# machine as a script whose real content is a file that is not there. The
# runner does observe that (sh exits 127) but only after the ruling is
# ratified and every host has started reporting unresolved. Refusing at
# propose time is the same constraint one step earlier.
#
# Roots only, each with its separator, so `/rooted-thing` and a bare `$HOME`
# comparison do not trip it. A relative path travels with the repo and is
# deliberately allowed.
_CHECK_HOST_ROOT_RE = re.compile(r"(?:^|[^\w/])(?:~/|\$HOME/|\$\{HOME\}/|"
                                 r"/Users/|/home/|/root/)")

# #961 slice 4: a ruling may carry a `request_policy`, permission for another
# project's AGENT to record `accept` on a `work` ask this project owes it —
# the ruling hook the #961 contract's own words name ("policy by ruling, not
# by flag"). Same doctrine as `check` just above: validated on the way in by
# `_policy`, stored on the founding row, pinned at ratify by `policy_sha256`
# mirroring `check_sha256`, gated in the fold the identical way. `requests.py`
# owns `KINDS` (`{"info", "work"}`), which this module cannot import
# (`requests.py` already imports `CHANNEL_LABEL` from here,
# so the reverse import would be a cycle), so it is mirrored here. The
# sender-slug shape is not mirrored: `scope.parse_bucket` owns it for both
# modules (#1294). `by` has exactly one member today (`requests.py` grants no other
# actor a write boundary this ruling could cover) but stays a set, not a
# literal comparison, so the CLI's own error text and this module's agree on
# one vocabulary.
_POLICY_KINDS = frozenset({"info", "work"})
# #961 slice 5: `verb=open` covers exactly `kind=info` — the ONLY thing a
# sender-side ruling can lower is its own agent's approval bar on an ask it
# is about to send, and `work` is already `DEFAULT_KIND`, so a `verb=open,
# kind=work` policy would authorize nothing a ratify would ever need to grant.
_POLICY_OPEN_KINDS = frozenset({"info"})
_POLICY_VERBS = frozenset({"accept", "open"})
_POLICY_BY = frozenset({"agent"})
# Verb-branched: `accept` (slice 4) names the SENDER this project trusts;
# `open` (slice 5) names the RECIPIENT the ruling's own bucket — unambiguously
# the sender for that verb — may open a lowered-scrutiny ask toward. A single
# unified shape with both fields present-but-optional would let a caller
# supply both, or neither, with no refusal to explain what they meant — the
# same totality-over-shape posture `_check` already holds this ledger to.
_POLICY_KEYS_ACCEPT = frozenset({"sender", "kind", "verb", "by"})
_POLICY_KEYS_OPEN = frozenset({"to", "kind", "verb", "by"})

# Every field of a ledger row that can hold ITEM plaintext, flat then nested
# (#645), is the `prose` column of this ledger's registry row. One
# declaration, two consumers: `forget_content_key` below decides which records
# a deletion reaches, and `privacy.audit_project` decides which fields it
# hashes when proving the deletion happened. Hand-maintaining those two lists
# separately is the exact shape #601 built the surface registry to stop — a
# field the auditor reports but forget cannot reach is a permanent exit 1, and
# a field forget reaches but the auditor ignores is a silent exit 0 over live
# plaintext.
#
# `author` is deliberately absent: it is a person's name, not item text, and
# matching a tombstone against it would let one forgotten value delete every
# record a given author ever wrote. #943: the check's body and match are
# script text an author wrote, so they are in it, nested.
_LEDGER = "refutations.jsonl"


class RefutationError(ValueError):
    """A requested ledger transition is invalid or cannot be persisted."""


class RefutationClosed(verdicts.VerdictClosed, RefutationError):
    """A verdict found the record in a state that does not take it (an
    overturned record, or an active ruling with nothing to accept). Nothing
    was written. Carries `record_id` and `current_state`."""


class RefutationMoved(verdicts.VerdictMoved, RefutationError):
    """A verdict pinned to `expected_version` found the record at another
    version. Nothing was written. Carries `record_id`, `expected_version`,
    `current_version` and `current_state`."""


row_effect = verdicts.row_effect


class RefutationTooLong(RefutationError):
    """The over-cap branch of `_text`, and ONLY that branch — a required-but-
    empty field stays a plain `RefutationError`. Carries `field` and `limit`
    so the CLI boundary can name a field-appropriate destination (#920,
    mirrors the #916 request-ledger fix) without re-parsing the message
    string. A caller matching on `RefutationError` still catches this by
    construction."""

    def __init__(self, message: str, *, field: str, limit: int):
        super().__init__(message)
        self.field = field
        self.limit = limit


def _path(project_dir=None):
    # #948: resolve BEFORE slugging, the same way the CLI resolves --project.
    # Without this a host calling in with "<repo>/plugin" wrote a bucket the
    # CLI's read of the same path never looked at. A bucket slug handed in by
    # `--slug` routing or a bucket-iterating reader passes through untouched.
    return store.ledger_file(project_dir, "refutations.jsonl")


def _tombstone_path(project_dir=None):
    """#961 slice 5: the plaintext-free interval record `forget_content_key`
    leaves behind for a forgotten ruling that carried a `request_policy`.

    Mirrors `_path`, but a SEPARATE file rather than a row shape inside
    `refutations.jsonl` — `events()` only accepts rows whose `event` is a
    known lifecycle event and whose `refutation_id` names a record `fold`
    can build, and this file exists precisely BECAUSE forget stops that
    ruling id from being a live record at all; growing the main ledger's own
    event vocabulary for one dead record's interval is not worth it."""
    return store.ledger_file(project_dir, "request_policy_tombstones.jsonl")


def _write_policy_tombstones(doomed, *, project_dir=None) -> None:
    """#961 slice 5, ratified 2026-09-22 section 11: `forget_content_key`
    removes every row of a matched ruling, which would otherwise erase that
    ruling's activation interval too — and because `kind` is re-derived on
    every fold (`requests._kind_of`), a past `info` ask opened under that
    ruling would silently flip to `work` the instant its authorizing text
    was forgotten. This writes one tombstone row per interval `doomed` ever
    held, read from `request_policy_history` BEFORE the caller rewrites the
    ledger, each carrying the SAME nine fields `request_policy_history`
    already returns — so the merge `request_policy_history` does at read
    time is a plain union, never a special case. All six grant fields are
    structural (a bucket slug, closed-enum strings, an opaque id, a hash),
    none of them in the ledger's `prose` column.

    A still-OPEN interval (`active_until is None`) is closed at the
    forget's own `order` here, never left open: `overturn`/`retire` both
    refuse a forgotten record, so an open tombstone would be a permanent
    grant a forged future row could ride forever. An already-CLOSED
    interval is written unchanged — its true close point is already known
    and must not be pushed later than it really was. Best-effort: a write
    failure here is disclosed nowhere else, the same posture `_sync_checks`
    already holds for its own post-forget bookkeeping."""
    if not doomed:
        return
    project_dir = identity.claim(project_dir) or project_dir
    path = _tombstone_path(project_dir)
    if path is None:
        return
    try:
        history = request_policy_history(project_dir=project_dir)
    except Exception:
        history = frozenset()
    forget_order = clock.now_ns()
    rows = []
    for entry in history:
        sender, to, kind, verb, by, ruling_id, sha, since, until = entry
        if ruling_id not in doomed:
            continue
        until = forget_order if until is None else until
        rows.append({
            "sender": sender, "to": to, "kind": kind, "verb": verb, "by": by,
            "ruling_id": ruling_id, "policy_sha256": sha,
            "active_from": since, "active_until": until,
        })
    if not rows:
        return
    try:
        store.ensure_bucket(project_dir)  # #1337: dir + root
        # A forget is a cure: it writes the tombstone whatever the ledger's
        # health, so the posture is PROCEED and no read is made.
        jsonl.append_lines(
            path, [json.dumps(row, ensure_ascii=False) for row in rows],
            posture=WritePosture.PROCEED)
    except OSError:
        pass


def _read_policy_tombstones(project_dir=None, *, rows=None) -> frozenset:
    """#961 slice 5: every tombstoned interval for this project's forgotten
    rulings, as the SAME 9-field tuples `request_policy_history` returns.
    Merged into that function's result there — a plain union, since the
    ledger fold can never produce an entry for a ruling id `forget` has
    already removed every row of. Fail-open to the empty set on any read
    error, the same posture every reader in this module holds for the
    ledger it belongs to. `rows` hands in the rows of a read the caller
    already did (the snapshot's), so the file is not read twice."""
    if rows is None:
        path = _tombstone_path(project_dir)
        if path is None or not path.exists():
            return frozenset()
        rows = jsonl.read(path).rows
    out = set()
    for row in rows:
        active_from_raw = row.get("active_from")
        active_until_raw = row.get("active_until")
        try:
            active_from = int(active_from_raw)  # type: ignore[arg-type]
            active_until = (None if active_until_raw is None
                            else int(active_until_raw))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        out.add((
            str(row.get("sender") or ""), str(row.get("to") or ""),
            row.get("kind"), row.get("verb"), row.get("by"),
            str(row.get("ruling_id") or ""),
            str(row.get("policy_sha256") or ""),
            active_from, active_until))
    return frozenset(out)


def bucket_exists(project_dir=None) -> bool:
    """Has anything ever been written from this project? #948.

    A reporting read that comes back empty has two very different causes: the
    project has no records of this kind, or the path routes to a bucket that
    does not exist because nothing was ever written from it. The second is
    what a mis-resolved `--project` looks like, and reported as the first it
    reads like a successful read of an empty ledger.

    The question is about the project's bucket DIRECTORY, not this ledger's
    file: a bucket holding only checkpoints has been written from, it simply
    carries no ledger yet, and that is a clean empty read.
    """
    path = _path(project_dir)
    if path is None:
        return False
    try:
        return path.parent.is_dir()
    except OSError:
        return False


def _text(name: str, value, *, required: bool = True) -> str:
    out = _SPACE_RE.sub(" ", str(value or "")).strip()
    if required and not out:
        raise RefutationError(f"{name} is required")
    if len(out) > _MAX_TEXT:
        raise RefutationTooLong(
            f"{name} is too long ({len(out)} > {_MAX_TEXT} characters)",
            field=name, limit=_MAX_TEXT)
    return out


def _stored_form(value) -> str:
    """The bytes a ruling's `subject`, `verdict` or `scope` is stored as:
    whitespace collapsed, then secret-shaped text redacted. The one place that
    states the rule, so the write paths and the size guard (which measures
    "the text as stored", and what a person later signs) cannot drift apart.

    Pure: no validation and no field name. Write paths call it on the output
    of `_text` (collapse is idempotent, so the bytes are the same); the guard
    calls it on the raw value, before the write path's own checks run. It is
    a fixed point: applying it to its own output changes nothing."""
    stored, _ = redact.redact_text(_SPACE_RE.sub(" ", str(value)).strip())
    return stored


def canonical_anchor(value) -> str:
    """Canonical, display-safe anchor used by exact proactive matching."""
    anchor = _text("anchor", value).casefold()
    issue = _ISSUE_RE.fullmatch(anchor)
    if issue:
        return f"issue:{issue.group(1)}"
    # URLs to GitHub issues are a common authored spelling.  Collapsing them
    # to issue:N lets a later '#N' prompt hit without fuzzy semantics.
    url_issue = re.search(r"/issues/(\d+)(?:\b|$)", anchor)
    if url_issue:
        return f"issue:{url_issue.group(1)}"
    return anchor


def _anchors(values) -> list[str]:
    """Canonical anchor set, scrubbed BEFORE it is canonicalized (#647).

    `canonical_anchor` casefolds, and several of redact.py's pattern classes
    are uppercase-dependent (aws-key, google-key, jwt), so `append`'s later
    scrub of the nested array no longer matched what the transform had already
    lowered. The fix is the ORDERING, not either function: the scrub runs on
    the raw text, then canonicalization runs on the redacted result.

    Both sides of the guard comparison come through here, so an anchor a user
    can type still matches the redacted anchor that was stored.
    """
    out = []
    seen = set()
    for raw in values or []:
        clean, _ = redact.redact_text(str(raw or ""))
        anchor = canonical_anchor(clean)
        if anchor not in seen:
            seen.add(anchor)
            out.append(anchor)
    if len(out) > _MAX_ANCHORS:
        raise RefutationError(
            f"too many anchors ({len(out)} > {_MAX_ANCHORS})")
    return out


def _evidence(values, *, required: bool = True) -> list[str]:
    out = []
    seen = set()
    for raw in values or []:
        value = _text("evidence", raw)
        kind, separator, payload = value.partition(":")
        if (not separator or kind.casefold() not in _EVIDENCE_KINDS
                or not payload.strip()):
            raise RefutationError(
                f"invalid evidence source {value!r}; use a typed source such as "
                "message:<id>, transcript:<session>, artifact:<path>, "
                "issue:<number>, measurement:<receipt>, receipt:<id>, or "
                "url:<source>")
        if value not in seen:
            seen.add(value)
            out.append(value)
    if required and not out:
        raise RefutationError(
            "at least one --evidence source is required; name the measurement, "
            "artifact, issue, or transcript span cited for the verdict")
    if len(out) > _MAX_EVIDENCE:
        raise RefutationError(
            f"too many evidence sources ({len(out)} > {_MAX_EVIDENCE})")
    return out


def _check(value) -> dict | None:
    """Validate and normalize a ruling's `check` (#943), or None.

    Returns the dict that is STORED: `match`, `intent`, `body`, and a
    `sha256` over the stored body.

    Redaction does NOT run over a check the way it runs over ruling text.
    Everywhere else a secret-shaped literal is scrubbed and the surrounding
    prose still means what it meant; here the value IS the program, and
    replacing it with a placeholder ships an altered script under a hash the
    author never saw. So a check that redaction would touch is refused
    instead, and the stored bytes are always the authored bytes: what the
    ceremony displays, what the pin covers, and what the host would run are
    one string. `match` is stripped (surrounding whitespace in a regex is a
    typo, not intent); `body` is stored exactly as given, whitespace and all,
    because a script's bytes are its meaning.
    """
    if value is None:
        return None
    if not isinstance(value, dict):
        raise RefutationError("check must be an object with match and body")
    match = str(value.get("match") or "").strip()
    body = str(value.get("body") or "")
    intent = str(value.get("intent") or "warn")
    if not match.strip():
        raise RefutationError("check match is required")
    if not body.strip():
        raise RefutationError("check body is required")
    if len(match.encode("utf-8")) > _MAX_CHECK_MATCH:
        raise RefutationError(
            f"check match is too long ({len(match.encode('utf-8'))} > "
            f"{_MAX_CHECK_MATCH} bytes)")
    try:
        re.compile(match)
    except re.error as exc:
        raise RefutationError(f"check match is not a valid regex: {exc}")
    if intent not in CHECK_INTENTS:
        raise RefutationError(
            f"check intent must be one of: {', '.join(sorted(CHECK_INTENTS))}")
    if "\n" not in body.strip() and _CHECK_PATH_RE.fullmatch(body):
        raise RefutationError(
            "check body must be the script itself, not a path to one: a "
            "path is invisible to every other host and machine")
    # Checked after the bare-path rule so the older, more specific message
    # wins for a body that IS a path — that one explains what a body is,
    # which is the more useful thing to hear.
    for number, line in enumerate(body.splitlines(), start=1):
        if _CHECK_HOST_ROOT_RE.search(line):
            raise RefutationError(
                f"check body line {number} names a host-local path; the "
                "check travels with the ruling, so anything outside the body "
                "is missing on every other host and machine, and the ruling "
                "reports unresolved there forever")
    for field, text in (("match", match), ("body", body)):
        scrubbed, _ = redact.redact_text(text)
        if scrubbed != text:
            raise RefutationError(
                f"check {field} contains a secret-shaped literal that daimon "
                "would redact; match a secret by pattern, never by value")
    if len(body.encode("utf-8")) > _MAX_CHECK_BODY:
        raise RefutationError(
            f"check body is too long ({len(body.encode('utf-8'))} > "
            f"{_MAX_CHECK_BODY} bytes)")
    return {
        "match": match,
        "intent": intent,
        "body": body,
        "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
    }


def _policy(value) -> dict | None:
    """Validate and normalize a ruling's `request_policy`, or None.

    Verb-branched, not one shape with optional fields (#961 slice 5): a
    caller supplying both `sender` and `to`, or neither, would otherwise get
    no refusal explaining what they meant, the same totality-over-shape
    posture `_check` already holds this ledger to.

    `verb == "accept"` (slice 4): `{"sender": "<slug>", "kind": "info"|
    "work", "verb": "accept", "by": "agent"}` — the party THIS project
    trusts to record an accept on its behalf.

    `verb == "open"` (slice 5): `{"to": "<slug>", "kind": "info", "verb":
    "open", "by": "agent"}` — the recipient this ruling's OWN bucket (the
    sender, unambiguously) may open a lowered-scrutiny ask toward. `kind` is
    restricted to the single member `info`: `work` is already `DEFAULT_KIND`,
    so a `verb=open, kind=work` policy would authorize nothing — the same
    reasoning the reclassification design gives for refusing an agent
    proposal targeting `work`. `to` is an EXACT bucket slug, never a
    wildcard (ratified 2026-09-22: a sender-side wildcard would spend other
    projects' oversight without their consent, since `info` removes an ask
    from the RECIPIENT's own decision queue).

    `kind: "info"` on a `verb=accept` policy is the receiving project's
    consent to expose what it knows: it is what lets that project's agent
    accept an `info` ask from `sender`, checked by the same predicate at
    `accept()`'s write boundary and in `requests.fold` as a `work` policy.

    Returns the dict that is STORED, plus a `sha256` over its own canonical
    four fields: the same role `check`'s embedded hash plays for `ratify`'s
    content-binding pin (`policy_sha256`, mirroring `check_sha256`).
    """
    if value is None:
        return None
    if not isinstance(value, dict):
        raise RefutationError(
            "request_policy must be an object with verb, kind, by, and "
            "either sender (verb=accept) or to (verb=open)")
    # `verb` decides which key set applies below, so a MISSING `verb` is
    # checked on its own, before the value check — otherwise a caller who
    # dropped `verb` entirely would see "must be one of: accept, open"
    # rather than the "missing" wording every other missing key gets, the
    # same totality-over-shape posture `_check` already holds this ledger
    # to (a missing key is silently narrower than the ceremony would show).
    if "verb" not in value:
        raise RefutationError(
            "request_policy is missing verb; must carry exactly sender, "
            "kind, verb, and by (verb=accept) or to, kind, verb, and by "
            "(verb=open)")
    verb = value.get("verb")
    if verb not in _POLICY_VERBS:
        raise RefutationError(
            "request_policy verb must be one of: "
            f"{', '.join(sorted(_POLICY_VERBS))}")
    if verb == "accept":
        expected_keys = _POLICY_KEYS_ACCEPT
        field_name = "sender"
        allowed_kinds = _POLICY_KINDS
    else:
        expected_keys = _POLICY_KEYS_OPEN
        field_name = "to"
        allowed_kinds = _POLICY_OPEN_KINDS
    keys = frozenset(value.keys())
    if keys != expected_keys:
        missing = sorted(expected_keys - keys)
        extra = sorted(keys - expected_keys)
        detail = []
        if missing:
            detail.append(f"missing {', '.join(missing)}")
        if extra:
            detail.append(f"unexpected {', '.join(extra)}")
        raise RefutationError(
            f"a verb={verb!r} request_policy must carry exactly "
            f"{', '.join(sorted(expected_keys))} ({'; '.join(detail)})")
    field_value = str(value.get(field_name) or "")
    kind = value.get("kind")
    by = value.get("by")
    if not field_value or scope.parse_bucket(field_value) is None:
        raise RefutationError(
            f"request_policy {field_name} must be an exact bucket slug; "
            "wildcards are not permitted"
            + (" in slice 4" if verb == "accept" else ""))
    if kind not in allowed_kinds:
        raise RefutationError(
            "request_policy kind must be one of: "
            f"{', '.join(sorted(allowed_kinds))}")
    if by not in _POLICY_BY:
        raise RefutationError(
            f"request_policy by must be one of: {', '.join(sorted(_POLICY_BY))}")
    canonical = json.dumps(
        {field_name: field_value, "kind": kind, "verb": verb, "by": by},
        sort_keys=True)
    return {
        field_name: field_value,
        "kind": kind,
        "verb": verb,
        "by": by,
        "sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    }


def make_id(subject: str, scope: str) -> str:
    """Stable logical id from the redacted subject+scope identity."""
    raw = f"{_text('subject', subject).casefold()}\0{_text('scope', scope).casefold()}"
    return "r-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def prospective_id(subject: str, scope: str) -> str:
    """The id a ruling or refutation with this raw subject and scope is minted
    under. Identity derives from the stored form, never the raw text, so the
    write paths and any caller that previews an id (a warning before the
    write) get the same answer, secret-bearing text included."""
    return make_id(_stored_form(_text("subject", subject)),
                   _stored_form(_text("scope", scope)))


def _identity_id(record: dict) -> str:
    """The id this record's CURRENT subject+scope would mint, or "".

    The stored `refutation_id` answers a different question. It is minted once,
    at assertion, and a `revise` may replace the subject without re-deriving it
    — deliberately, because the id is the ledger's join key and every appended
    row, anchor reference and `forget` target names it. So identity has two
    faces after a revision, and the duplicate check needs the one that reflects
    what the record SAYS now (#646).
    """
    try:
        return make_id(record.get("subject") or "", record.get("scope") or "")
    except RefutationError:
        return ""      # a row too damaged to name an identity claims none


def _identity_holder(ref_id: str, *, exclude: str = "",
                     project_dir=None) -> dict | None:
    """The record already occupying `ref_id`, by stored id or by what it now
    says. `exclude` is the record being revised — every record collides with
    itself under a current-subject check."""
    existing = get(ref_id, project_dir=project_dir)
    if existing is not None and existing.get("refutation_id") != exclude:
        return existing
    for record in records(project_dir=project_dir).values():
        if record.get("refutation_id") == exclude:
            continue
        if _identity_id(record) == ref_id:
            return record
    return None


def _stamp(event: str, refutation_id: str, channel: str,
           *, now_ns: int | None = None, event_id: str | None = None) -> dict:
    if event not in EVENTS:
        raise RefutationError(f"unknown refutation event: {event}")
    if not _REF_ID_RE.fullmatch(str(refutation_id or "")):
        raise RefutationError(f"invalid refutation id: {refutation_id!r}")
    if channel not in CHANNELS:
        raise RefutationError(
            f"channel must be one of: {', '.join(sorted(CHANNELS))}")
    # Derived, never accepted: there is no way to name one channel and claim
    # the authority of another.
    authority = of_channel("refutations", channel)
    order, event_id = clock.stamp_identity(now_ns, event_id)
    ts = datetime.fromtimestamp(order / 1_000_000_000, timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    return {
        "version": VERSION,
        "ts": ts,
        "order": order,
        "event_id": event_id,
        "event": event,
        "refutation_id": refutation_id,
        "channel": channel,
        "authority": authority,
        "author": config.author(),
    }


def _scrub_list(values: list[str]) -> list[str]:
    out = []
    for value in values:
        clean, _ = redact.redact_text(value)
        out.append(clean)
    return out


def append(row: dict, project_dir=None, *, writer: Writer,
           precondition=None) -> storage.Outcome:
    """Append one admitted lifecycle row.  Never mutates another ledger. A
    `precondition(project_dir)` runs under the ledger lock right before the
    write; an exception it raises refuses the row and propagates."""
    if config.is_disabled():
        return storage.DISABLED
    project_dir = identity.claim(project_dir) or project_dir
    path = _path(project_dir)
    if path is None:
        return storage.UNKNOWN_PROJECT
    # Nested free-text arrays are scrubbed before the flat row crosses the
    # policy seam.  The admitted row object itself is the one written, keeping
    # the write-audit correlation exact.
    #
    # Only keys the caller actually set are scrubbed.  `revise` uses absence to
    # mean "unchanged" and `fold` reads key presence as "replace", so forging
    # an empty list here would silently clear the field on every revision that
    # did not name it — which is how an active guard loses its anchors.
    for key in ("anchors", "evidence"):
        if key in row:
            row[key] = _scrub_list(list(row[key] or []))
    admitted = policy.admit_row(
        row,
        redact_fields=(
            "subject", "verdict", "scope", "revisit_when", "note", "author"),
    )
    try:
        store.ensure_bucket(project_dir)  # #1337: dir + root
        gate = ((lambda: precondition(project_dir))
                if precondition is not None else None)
        return storage.landed(jsonl.append_as(
            path, admitted, writer, precondition=gate))
    except jsonl.Refused:
        raise  # only when the run surfaces refusals (jsonl.append_as)
    except OSError as exc:
        return storage.failed(exc, path)


def plaintext_values(row: dict) -> list[str]:
    """Every scalar plaintext value this row carries (#698).

    The forget TARGETING pool reads this (cli._cmd_forget) instead of
    hand-reading `subject` — the same one-declaration discipline
    `row_content_keys` below gives the deleter and the auditor. Scalars only:
    `anchors`/`evidence` are bounded typed tokens shared across records, so
    offering one as a by-value target would show a single record in the
    dry-run while the deleter removes every record carrying the token — the
    same reasoning that keeps `author` out of the declared set entirely.

    A ruling's `check.match` and `check.body` (#943) are held out for both
    halves of that reasoning: a trigger pattern is shared across records the
    way a token is, so offering one by value would understate the deleter's
    reach, and a multi-line script makes poor selector text besides.
    `row_content_keys` still reaches them, so a deletion aimed at the body's
    own text lands — only the by-value MENU declines to suggest it."""
    return surfaces.prose_values(surfaces.bucket_ledger(_LEDGER).prose, row,
                                 scalars_only=True)


def row_content_keys(row: dict) -> set[str]:
    """Canonical keys for every plaintext field this row carries (#645).

    The one reader of the registry's `prose` column, so the deleter below
    and `privacy.audit_project` cannot drift apart about what counts as
    plaintext on this surface.
    """
    return {key for value in surfaces.prose_values(
        surfaces.bucket_ledger(_LEDGER).prose, row)
        for key in normalize.content_keys(value)}


def active_rulings_reached(keys, *, item_ids=(), project_dir=None) -> list[str]:
    """Ids of the ACTIVE rulings a forget of `keys` would remove (#693).

    A ruling goes when any row of it holds one of the canonical `keys` in a
    plaintext field, or when its own id is in `item_ids` (the item a forget
    named may itself be a ruling). Shared by `daimon forget` and `daimon
    ledger repair`, so both put the same human gate in front of the same
    deletion. Sorted; empty when nothing active is reached."""
    wanted = set(keys)
    ids = {str(i) for i in item_ids}
    ids |= {str(row.get("refutation_id") or "")
            for row in events(project_dir=project_dir)
            if wanted & row_content_keys(row)}
    folded = records(project_dir=project_dir)
    return sorted(
        rid for rid in ids
        if (folded.get(rid) or {}).get("polarity") == "ruling"
        and folded[rid].get("state") == "active")


@jsonl.reaching(_path, lambda row, key: key in row_content_keys(row))
def forget_content_key(content_key: str, *, project_dir=None) -> list[str]:
    """Remove every record holding `content_key` in a plaintext field (#578).

    The ONE path that rewrites this ledger rather than appending to it, and it
    exists because `forget` promises the content leaves the audit trail (#321,
    restated in `cli._cmd_forget`).  Daimon sorts its stores by whether they
    hold PLAINTEXT, not by whether they are append-only: events.jsonl is never
    rewritten because it carries hashes, and #419 was filed as a defect the
    moment plaintext reached it.  This ledger carries plaintext by design, so
    it is in the checkpoint's category and a removal must reach the bytes.

    Matches on the SAME canonical key the checkpoint splice uses, never on
    substring containment: `forget` removes a value, and has never claimed to
    scrub a phrase out of records that were not targeted.

    Every plaintext field is matched, not the subject alone (#645).  The audit
    hashes them all, so a value surviving in a `verdict` or a `note` would be
    reported as residue on a surface no deletion could reach — a permanent
    exit 1.  Whole-VALUE equality after canonicalization keeps that honest: a
    record goes when a field IS the forgotten value, never when one mentions it.

    Every row of a matched record goes, not only the row that matched.  A
    revision rewrites the subject, so an earlier row can hold an older subject
    the folded record no longer renders; keeping it would leave forgotten text
    on disk in a row nothing displays.

    No kill-switch check: forget is the ratified deletion exemption (#421), so
    the write that makes the deletion real must run while daimon is disabled.

    Atomic or nothing.  A half-written rewrite would truncate history, which is
    strictly worse than the value surviving, so the replacement is staged in the
    same directory and swapped with os.replace.  Returns the ids removed, or []
    when nothing matched, the ledger is absent, or the rewrite failed.
    """
    path = _path(project_dir)
    if path is None or not path.exists():
        return []
    # #693: the doomed set derives from RAW LINES, never from `events()` —
    # that reader drops rows whose event name this install does not know, and
    # a deleter inheriting the filter would leave exactly those rows on disk
    # while the audit (which reads raw lines) reports them as residue: the
    # permanent exit 1 this module forbids. Version-proof for any future
    # event name; the rewrite below already walks raw lines for this reason.
    doomed = set()
    # Not on jsonl.read: a deleter must see every line, and `read` drops a
    # line holding an undecodable byte, so a forgotten value sitting in a row
    # next to one would stay on disk. read_rows round-trips those bytes.
    try:
        lines = jsonl.read_rows(path)
    except OSError:
        return []
    for line in lines:
        try:
            row = json.loads(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(row, dict):
            continue
        if content_key in row_content_keys(row):
            ref_id = str(row.get("refutation_id") or "")
            if _REF_ID_RE.fullmatch(ref_id):
                doomed.add(ref_id)
    if not doomed:
        return []
    # #961 slice 5: read the interval BEFORE the rewrite below removes every
    # row a doomed ruling ever wrote — `request_policy_history` reads the
    # ledger fresh, so this must run while the rows it needs are still on
    # disk. Tombstones only a ruling's OWN interval; a doomed record with no
    # `request_policy` at all resolves to no rows here and costs nothing.
    _write_policy_tombstones(doomed, project_dir=project_dir)
    # Rewrite RAW LINES, never `events()` output. That reader is deliberately
    # tolerant — it drops malformed lines and rows whose `event` it does not
    # recognise, and it stamps a `_line` key onto what it returns. Round-tripping
    # through it would silently delete every row a future daimon added and write
    # `_line` into the ledger. Scars 0025 and 0042 are both this shape: a
    # forgiving read feeding a write. `lines` is the single read above — the
    # doomed set and the rewrite see the same bytes.
    #
    # #1138: split on "\n" only. `splitlines()` also breaks on U+2028/U+2029/
    # U+0085, which this ledger writes raw, so a row holding one used to be
    # torn into two "unparseable" fragments and DROPPED by an unrelated
    # forget. jsonl.rewrite writes every other line back BYTE-IDENTICAL,
    # including rows this version cannot interpret and lines that do not
    # parse at all.
    def drop(line, row):
        if (isinstance(row, dict)
                and str(row.get("refutation_id") or "") in doomed):
            return None
        return line

    try:
        jsonl.rewrite(path, drop)
    except OSError:
        return []
    # A forgotten ruling's check must leave the disk with it. The dropped
    # records are already gone from the ledger here, so the manifest is
    # rebuilt unconditionally rather than from a record that no longer
    # exists to be inspected.
    _sync_checks(project_dir, force=bool(doomed), writer=Writer.CURE)
    return sorted(doomed)


class Events(NamedTuple):
    """`read_events`'s answer: the valid lifecycle rows and why a scan cannot
    vouch for the file ("" when it can; `jsonl.Read.cannot_scan`)."""
    rows: list
    unscannable: str


def _valid_events(raw_rows) -> list[dict]:
    """The lifecycle rows among the rows `jsonl.read` returned, each with its
    read-order `_line`. Malformed rows never sink a read."""
    rows = []
    for index, row in enumerate(raw_rows):
        if (not isinstance(row, dict)
                or row.get("event") not in EVENTS
                or not _REF_ID_RE.fullmatch(str(row.get("refutation_id") or ""))):
            continue
        # #970: `fold` does `list(row.get("anchors") or [])` and the same for
        # `evidence`; a hand-edited scalar there raised inside the fold and
        # `rulings_read` reported the whole ledger as UNREADABLE, the one
        # state a host is meant to refuse enforcement on, about a file it
        # read fine. A malformed list field is a malformed ROW, dropped here
        # like a bad `event` or `refutation_id`, so the read succeeds and the
        # remaining rows are returned. Absent and null stay allowed: the fold
        # reads both as an empty list.
        if any(row.get(key) is not None and not isinstance(row.get(key), list)
               for key in ("anchors", "evidence")):
            continue
        copy = dict(row)
        # `_line` is the row's index among the rows `jsonl.read` returned
        # (torn and garbage lines do not count); it is only a read-order
        # tie-break, so its absolute value is not part of any contract.
        copy["_line"] = index
        rows.append(copy)
    return rows


def read_events(project_dir=None, *, read: jsonl.Read | None = None) -> Events:
    """The valid ledger rows plus whether the read could be vouched for.

    `read` hands in the `jsonl.read` result a caller (the view's snapshot)
    already holds, so the file is read once; without it the ledger is read
    here. An unresolvable project has no events and nothing unscannable.
    A ledger that is simply ABSENT is no events, never unscannable."""
    if read is None:
        path = _path(project_dir)
        if path is None:
            return Events([], "")
        read = jsonl.shared_read(path)
    return Events(_valid_events(read.rows), read.cannot_scan)


def events(project_dir=None, *, rows=None) -> list[dict]:
    """Read valid ledger rows best-effort; malformed lines never sink reads.

    `rows` hands in the raw rows of a `jsonl.read` the caller already did
    (the snapshot's single read of this ledger); they are filtered exactly as
    a fresh read would be. A caller that must tell "could not read" from
    "genuinely has none" asks `read_events` for `unscannable`."""
    if rows is not None:
        return _valid_events(rows)
    return read_events(project_dir).rows


def _fold_row(out: dict, row: dict) -> None:
    """Apply ONE lifecycle row's transition onto a running fold state `out`
    (keyed by refutation_id), mutating it in place — factored out of `fold`
    itself (#961 slice 4 review round 2, H3) so a caller that needs the
    fold's own state AT EVERY POINT along an ordered pass (`request_policy_
    history` below) can maintain ONE running `out` across that pass, rather
    than re-folding every PREFIX of the ledger from scratch on every row —
    the O(n^2) `fold(prefix)`-per-row shape the first build of that resolver
    used. This function IS the state machine both `fold` and
    `request_policy_history` now call, never a second copy that could
    silently drift out of sync with it: the identical transition rules
    apply either way, only how many times each is invoked differs.

    The caller owns iteration ORDER — this trusts `row` arrives in the
    caller's own deterministic sort and applies exactly one transition,
    nothing more. Also trusts `row` carries `refutation_id`/`event` (every
    caller reads these off an already-ordered, already-shaped row; a row
    missing either is a caller bug, not a data condition to tolerate here)."""
    ref_id = row["refutation_id"]
    event = row["event"]
    current = out.get(ref_id)
    if event in ("asserted", "ruled"):
        if current is not None:
            return  # duplicate logical assertion, first writer wins
        state = (
            "active" if row.get("ratified") is True
            and of_row("refutations", row) == "human" else "candidate")
        out[ref_id] = {
            "refutation_id": ref_id,
            # #693: polarity is DERIVED from the founding event name at
            # fold time, never read from a caller-supplied field.
            "polarity": "ruling" if event == "ruled" else "refutation",
            "state": state,
            "subject": str(row.get("subject") or ""),
            "verdict": str(row.get("verdict") or ""),
            "scope": str(row.get("scope") or ""),
            "anchors": list(row.get("anchors") or []),
            "revisit_when": str(row.get("revisit_when") or ""),
            "evidence": list(row.get("evidence") or []),
            "asserted_by": of_row("refutations", row),
            "asserted_author": row.get("author"),
            # Who authored the CURRENT text — distinct from asserted_by
            # so human-ratified agent prose renders as exactly that.
            # DERIVED from the channel, never read from the row's own
            # authority claim: this is a rendered authority label.
            "text_authored_by": of_row("refutations", row),
            "activation": (CHANNEL_LABEL.get(_channel_of(row))
                           if state == "active" else None),
            "activation_channel": (row.get("channel")
                                   if state == "active" else None),
            "activation_author": (
                row.get("author") if state == "active" else None),
            "activated_at": row.get("ts") if state == "active" else None,
            "activated_order": (
                _row_order(row) if state == "active" else None),
            "created_at": row.get("ts"),
            "updated_at": row.get("ts"),
            "updated_order": _row_order(row),
            "revision": 1,
            "history_count": 1,
        }
        if isinstance(row.get("check"), dict):  # #943
            out[ref_id]["check"] = dict(row["check"])
        if isinstance(row.get("request_policy"), dict):  # #961 slice 4
            out[ref_id]["request_policy"] = dict(row["request_policy"])
        return
    if current is None:
        return  # orphan lifecycle event: visible in raw audit, inert here
    is_ruling = current.get("polarity") == "ruling"
    # #693: fold-enforced, not CLI convention — no agent path changes
    # what a ruling renders. An agent-authority `revised` row on an
    # active ruling is fully inert, and a retired ruling cannot be
    # resurrected by revise; both stay visible in the raw audit.
    if is_ruling and event == "revised" and (
            (current["state"] == "active"
             and of_row("refutations", row) != "human")
            or current["state"] == "overturned"):
        return
    # #1090: a `ratified` row on a ruling that is ALREADY active and carries
    # a pending agent `revision_proposed` is accepting THAT proposal, not
    # re-stamping activation or activating a candidate. The content binding
    # below must then check the pins against what the proposal carries, not
    # against the record's own (unchanged, still-active) text/check/policy —
    # checking against `current` here would make a ratify that displays and
    # pins the PROPOSED text fold as a mismatch against the OLD text nearly
    # every time.
    #
    # The human-channel requirement is checked HERE, in the fold, and not
    # only at the `ratify()` writer: `ratify()` refuses a non-human caller,
    # but the fold is the authority for any row that reaches the ledger by
    # another route (a hand-edited ledger, a forged `append`), same as the
    # `revised` gate immediately above this one already enforces for that
    # exact reason. Without this, a `ratified` row wearing an agent channel
    # — even one that correctly pins the proposal's own content hashes —
    # would apply the proposal and arm its check with agent authority: a
    # content-bound row is still not a human verdict.
    applies_proposal = (
        is_ruling and event == "ratified" and current["state"] == "active"
        and isinstance(current.get("revision_proposed"), dict)
        and of_row("refutations", row) == "human")
    if applies_proposal:
        proposal = current["revision_proposed"]
        proposed_verdict = str(proposal.get("verdict") or "")
        # #693: same doctrine as the candidate path below — a content-bound
        # ratify whose displayed text no longer matches the CURRENT proposal
        # is fully inert, refused before the bump.
        if (proposed_verdict
                and str(row.get("verdict_key") or "")
                and str(row.get("verdict_key")) not in
                normalize.content_keys(proposed_verdict)):
            return
        proposed_check = (proposal.get("check")
                          if isinstance(proposal.get("check"), dict) else None)
        # #943: check binding, against the PROPOSED check.
        if (proposed_check is not None
                and str(row.get("check_sha256") or "")
                and str(row.get("check_sha256"))
                != str(proposed_check.get("sha256") or "")):
            return
        # #943: the unbound half — a proposal carrying a check may not be
        # armed by a ratify that pinned nothing.
        if proposed_check is not None and not str(row.get("check_sha256") or ""):
            return
        proposed_policy = (proposal.get("request_policy")
                           if isinstance(proposal.get("request_policy"), dict)
                           else None)
        # #961 slice 4: request_policy binding, against the PROPOSED policy.
        if (proposed_policy is not None
                and str(row.get("policy_sha256") or "")
                and str(row.get("policy_sha256"))
                != str(proposed_policy.get("sha256") or "")):
            return
        if (proposed_policy is not None
                and not str(row.get("policy_sha256") or "")):
            return
    else:
        # #693: a content-bound ratify whose displayed text no longer matches
        # is fully inert — refused BEFORE the bump, consistent with the other
        # pre-bump gates, so a rejected activation moves nothing rendered.
        if (event == "ratified"
                and str(row.get("verdict_key") or "")
                and str(row.get("verdict_key")) not in
                normalize.content_keys(current.get("verdict") or "")):
            return
        # #943: check binding: a ratify row carrying check_sha256 activates
        # only the body it displayed; a mismatch is inert, the same rule
        # verdict_key already applies to the rule text.
        if (event == "ratified"
                and str(row.get("check_sha256") or "")
                and str(row.get("check_sha256"))
                != str((current.get("check") or {}).get("sha256") or "")):
            return
        # #943: the other half of that binding. A check is an executable, and
        # an UNBOUND ratify may not arm one: the human who confirmed a row
        # carrying no pin was shown no check, so a check that arrived during
        # the confirm window would be armed unseen. No pre-#943 row can carry
        # a check, so every old unbound ratify still activates.
        if (event == "ratified"
                and not str(row.get("check_sha256") or "")
                and isinstance(current.get("check"), dict)):
            return
        # #961 slice 4: request_policy binding, same doctrine as check_sha256
        # just above — a policy is consumed as an authorization at another
        # project's write boundary, so an UNBOUND ratify may not arm one the
        # human never saw pinned.
        if (event == "ratified"
                and str(row.get("policy_sha256") or "")
                and str(row.get("policy_sha256"))
                != str((current.get("request_policy") or {}).get("sha256") or "")):
            return
        if (event == "ratified"
                and not str(row.get("policy_sha256") or "")
                and isinstance(current.get("request_policy"), dict)):
            return
    # The fold, not the writer, decides which human verdict counts (see
    # `verdicts`): a row that lost a race, or that another writer appended
    # directly, is kept and ignored. Judged after the content bindings above
    # (a bound row that no longer matches is inert, as before). `settle`
    # counts a verdict that lands, and an ignored row moves nothing,
    # `history_count` included.
    judged = False
    if (event in HUMAN_TRANSITIONS
            and of_row("refutations", row) == "human"):
        if not verdicts.settle(
                current, row, allowed=_accepts(event, current)):
            return
        judged = True
    # A human revision that activates is a verdict on the version its author
    # read, so it is judged like the ones above: pinned to a version the
    # record has moved past, it is ignored and moves nothing. Unpinned, it
    # lands as it always did. A revision that does not activate carries no
    # pin and is not judged.
    if _activating_revise(row):
        if not verdicts.settle(current, row, allowed=True):
            return
        judged = True
    if not judged:
        current["history_count"] += 1
    # #693: an agent proposal must not move a ruling's rendered age or
    # its list/search order. Ruling polarity only — changing the shipped
    # refutation ordering is its own decision.
    if not (is_ruling and event in ("revision-proposed",
                                    "overturn-proposed")):
        current["updated_at"] = row.get("ts") or current["updated_at"]
        current["updated_order"] = _row_order(row)
    if event == "ratified":
        if applies_proposal:
            # #1090: accepting a PENDING PROPOSAL on a ruling that never
            # stopped being active — apply its fields the same way a human
            # `revised` row would, and clear the proposal it consumed.
            # `activated_at` is left untouched (the ruling never stopped
            # being active), the same posture `revised` already holds when
            # it touches an already-active record.
            #
            # #42: read PRESENCE for keys `revision_proposed` always forges
            # (`subject`/`verdict` default to "" when the proposer never
            # touched them, same trap #42 already names) would silently
            # blank a field the proposal never meant to change — truthiness,
            # not presence, since a ruling's subject/verdict can never
            # legitimately be proposed as empty text (`_guard_ruling_text`).
            proposal = current["revision_proposed"]
            if proposal.get("subject"):
                current["subject"] = proposal["subject"]
            if proposal.get("verdict"):
                current["verdict"] = proposal["verdict"]
            current["evidence"] = list(proposal.get("evidence") or [])
            if isinstance(proposal.get("check"), dict):
                current["check"] = dict(proposal["check"])
            if isinstance(proposal.get("request_policy"), dict):
                current["request_policy"] = dict(proposal["request_policy"])
            # #693: re-stamped ONLY when the proposal carries a text key —
            # human-ratified agent prose renders as exactly that, the same
            # rule a direct `revised` row already applies.
            if proposal.get("verdict") or proposal.get("subject"):
                current["text_authored_by"] = proposal.get("by")
            current["activation"] = CHANNEL_LABEL.get(_channel_of(row))
            current["activation_channel"] = row.get("channel")
            current["activation_author"] = row.get("author")
            current["revision"] += 1
            current.pop("revision_proposed", None)
            current.pop("overturn_proposed", None)
        # Content binding (#693) is checked pre-bump above: a ratify row
        # carrying a verdict_key activates only the text it displayed; a
        # row with NO key is unbound and activates normally (every
        # pre-existing ledger row is absent-key).
        elif current["state"] != "overturned" and of_row("refutations", row) == "human":
            current["state"] = "active"
            current["activation"] = CHANNEL_LABEL.get(_channel_of(row))
            current["activation_channel"] = row.get("channel")
            current["activation_author"] = row.get("author")
            current["activated_at"] = row.get("ts")
            current["activated_order"] = _row_order(row)
    elif event == "activated":
        # #693: mechanical activation is a refutation concept (#581);
        # a mechanical row on a ruling stays in the raw audit, inert.
        if (current["state"] != "overturned"
                and current.get("polarity") != "ruling"
                and of_row("refutations", row) == "mechanical"):
            current["state"] = "active"
            current["activation"] = "mechanically-activated"
            current["activation_channel"] = "mechanical"
            current["activation_author"] = row.get("author")
            current["activated_at"] = row.get("ts")
            current["activated_order"] = _row_order(row)
    elif event == "revised":
        for key in ("subject", "verdict", "scope", "revisit_when"):
            if key in row:
                current[key] = str(row.get(key) or "")
        if "anchors" in row:
            current["anchors"] = list(row.get("anchors") or [])
        if "evidence" in row:
            # Replacement, not accrual.  A folded record states what is
            # believed NOW, so `evidence` names the citations backing the
            # CURRENT verdict; the founding citation is not lost, it is
            # in the append-only stream that `events()` returns.
            # Accrual shipped first and was wrong twice over: reviving an
            # overturned record carried forward the very citation whose
            # invalidity justified the overturn, and merging across
            # revisions walked straight through the per-row _MAX_EVIDENCE
            # cap (74 sources against a limit of 24).
            current["evidence"] = list(row.get("evidence") or [])
        if isinstance(row.get("check"), dict):  # #943
            current["check"] = dict(row["check"])
        # #961 slice 4: presence, not truthiness — `--no-request-policy`
        # writes the key with a JSON `null` to CLEAR it, and the absence
        # of the key (an ordinary revise that never touched policy) must
        # leave whatever the record already carries untouched. Reading
        # truthiness here would treat that clearing `null` exactly like
        # an absent key and silently keep the retired grant alive.
        if "request_policy" in row:
            current["request_policy"] = (
                dict(row["request_policy"])
                if isinstance(row.get("request_policy"), dict) else None)
        # #693: re-stamped ONLY when the row carries a text key — the
        # replace-by-key-presence contract above means a human revising
        # only scope must not relabel agent-authored text as human.
        if "verdict" in row or "subject" in row:
            current["text_authored_by"] = of_row("refutations", row)
        was_active = current["state"] == "active"
        current["state"] = (
            "active" if row.get("ratified") is True
            and of_row("refutations", row) == "human" else "candidate")
        current["activation"] = (
            CHANNEL_LABEL.get(_channel_of(row))
            if current["state"] == "active" else None)
        current["activation_channel"] = (
            row.get("channel") if current["state"] == "active" else None)
        current["activation_author"] = (
            row.get("author") if current["state"] == "active" else None)
        if current["state"] == "active" and not was_active:
            current["activated_at"] = row.get("ts")
            current["activated_order"] = _row_order(row)
        elif current["state"] != "active":
            current["activated_at"] = None
            current["activated_order"] = None
        current["revision"] += 1
        current.pop("overturn_proposed", None)
        current.pop("revision_proposed", None)
    elif event == "revision-proposed":
        # #693: latest-wins; the active text and its render are untouched.
        if current["state"] == "active":
            current["revision_proposed"] = {
                "by": of_row("refutations", row),
                "evidence": list(row.get("evidence") or []),
                "note": str(row.get("note") or ""),
                "subject": str(row.get("subject") or ""),
                "verdict": str(row.get("verdict") or ""),
            }
            if isinstance(row.get("check"), dict):  # #943
                current["revision_proposed"]["check"] = dict(row["check"])
            if isinstance(row.get("request_policy"), dict):  # #961 slice 4
                current["revision_proposed"]["request_policy"] = dict(
                    row["request_policy"])
    elif event == "overturn-proposed":
        if current["state"] == "active":
            current["overturn_proposed"] = {
                "by": of_row("refutations", row),
                "evidence": list(row.get("evidence") or []),
                "note": str(row.get("note") or ""),
            }
    elif event == "overturned":
        if of_row("refutations", row) == "human":
            current["state"] = "overturned"
            current["activation"] = None
            current["activation_channel"] = None
            current["activation_author"] = None
            current["overturned_by"] = "human"
            current["overturned_author"] = row.get("author")
            current["overturn_evidence"] = list(row.get("evidence") or [])
            current["overturn_note"] = str(row.get("note") or "")
            # #1238: rows written before the reason existed fold to None;
            # the printers then show the label they always showed. Nothing
            # is inferred for them: the state the row closed is not in the
            # row, and guessing it from neighbouring rows would be a claim.
            reason = row.get("reason")
            current["overturn_reason"] = (
                reason if reason in OVERTURN_REASONS else None)
            current.pop("overturn_proposed", None)


def _ratify_open(current: dict) -> bool:
    """Whether a ratify has anything to do on `current`: a candidate, an
    active refutation, or an active ruling with a revision waiting to be
    accepted. A ruling that is active with no pending revision has nothing
    for a ratify to do."""
    return not (current.get("polarity") == "ruling"
                and current["state"] == "active"
                and current.get("revision_proposed") is None)


def _activating_revise(row: dict) -> bool:
    """Whether `row` is a revision a human activated in the same call: the
    only `revised` row that is a verdict, and so the only one that may
    carry `expected_version`."""
    return (row.get("event") == "revised" and row.get("ratified") is True
            and of_row("refutations", row) == "human")


def _accepts(event: str, current: dict) -> bool:
    """The one question the fold and the verbs ask: does the transition table
    allow this human `event` on `current`?"""
    return (current["state"] in HUMAN_TRANSITIONS[event]
            and (event != "ratified" or _ratify_open(current)))


def _verdict_guard(event: str, refutation_id: str,
                   expected_version: int | None, project_dir, closed_text):
    """The check a human verdict must pass (`verdicts.guard`), run by the
    verbs up front and by `append` under the ledger lock. `closed_text`
    words the refusal for the verb (ratify, overturn, retire)."""
    return verdicts.guard(
        lambda claimed: get(
            refutation_id,
            project_dir=claimed if claimed is not None else project_dir),
        record_id=refutation_id, noun="refutation", error=RefutationError,
        expected_version=expected_version,
        verb={"ratified": "ratify", "overturned": "overturn"}[event],
        accepts=lambda current: _accepts(event, current),
        closed_text=closed_text, closed=RefutationClosed,
        moved=RefutationMoved)


def _row_order(row: dict) -> int:
    """The row's nanosecond `order`; a row written before the stamp existed
    (or with an unreadable one) counts as 0. `ts` is this value rendered at
    second resolution, so recency is compared on this, never on `ts`."""
    try:
        return int(row.get("order") or 0)
    except (TypeError, ValueError):
        return 0


def fold(rows: list[dict]) -> dict[str, dict]:
    """Fold lifecycle facts into current records, deterministic under
    reorder. The state machine itself lives in `_fold_row` (#961 slice 4
    review round 2, H3) — this sorts once and applies it row by row, then
    derives the render-only `check_lifecycle` field from each record's
    final state."""
    def _integer(row, key, default=0):
        try:
            return int(row.get(key) or default)
        except (TypeError, ValueError):
            return default

    ordered = sorted(rows, key=lambda row: (
        _row_order(row),
        _EVENT_RANK.get(str(row.get("event") or ""), 99),
        str(row.get("event_id") or ""),
        _integer(row, "_line"),
    ))
    out: dict[str, dict] = {}
    for row in ordered:
        _fold_row(out, row)
    # #943: lifecycle is DERIVED from state, never stored. `proposed` is not
    # a mode: a candidate's check never reaches a host.
    for current in out.values():
        if "check" not in current:
            continue
        current["check_lifecycle"] = CHECK_LIFECYCLES.get(
            current["state"], "proposed")
    return out


def records(project_dir=None, *, rows=None) -> dict[str, dict]:
    return fold(events(project_dir=project_dir, rows=rows))


def get(refutation_id: str, project_dir=None) -> dict | None:
    return records(project_dir=project_dir).get(refutation_id)


def _policy_tuple(ruling: dict):
    """The `(sender, to, kind, verb, by, ruling_id, sha256)` 7-tuple for one
    ACTIVE-shaped ruling record, or None when its `request_policy` is
    missing or malformed (a hand-edited ledger — the fold gate already
    refuses any ratify that would leave a mismatched or unpinned policy on
    a record read through the ordinary writers, so this is read-boundary
    defense, not the enforcement itself). Shared by `active_request_
    policies` and `request_policy_history` so the two can never disagree
    about what counts as a well-formed grant.

    #961 slice 5: widened by one field, not duplicated per verb. `sender` is
    `""` for a `verb=open` policy, `to` is `""` for a `verb=accept` one —
    never a real slug for either verb (`_policy` refuses an empty `sender`
    or `to` at the write boundary), so a matcher reading only its own verb's
    field can never accidentally match the other verb's empty string."""
    policy = ruling.get("request_policy")
    if not isinstance(policy, dict):
        return None
    sha = str(policy.get("sha256") or "")
    verb = policy.get("verb")
    kind = policy.get("kind")
    by = policy.get("by")
    if verb == "accept":
        sender = str(policy.get("sender") or "")
        to = ""
        allowed_kinds = _POLICY_KINDS
        valid_field = bool(sender)
    elif verb == "open":
        sender = ""
        to = str(policy.get("to") or "")
        allowed_kinds = _POLICY_OPEN_KINDS
        valid_field = bool(to)
    else:
        return None
    if (not sha or not valid_field or kind not in allowed_kinds
            or by not in _POLICY_BY):
        return None
    return (sender, to, kind, verb, by, str(ruling.get("refutation_id") or ""),
            sha)


def active_request_policies(project_dir=None) -> frozenset:
    """#961 slice 4: every request-accept grant currently in force for this
    project, as `(sender, kind, verb, by, ruling_id, policy_sha256)` tuples —
    the CURRENT-STATE question `requests.accept()`'s write boundary asks
    (`requests._resolve_covering_ruling`): does an active ruling grant this
    RIGHT NOW. Fail-open to the empty set, the same posture `briefing.
    active_rulings` already holds (#940): an unreadable ruling ledger must
    read as NO policy, the direction of more scrutiny, never less.

    NOT what `requests.fold`'s own re-check of an ALREADY-LANDED `accepted`
    row consults — that is `request_policy_history` below, a different
    question with a different answer under overturn. See its docstring.
    """
    try:
        rulings = [r for r in records(project_dir=project_dir).values()
                  if r.get("state") == "active"
                  and r.get("polarity") == "ruling"]
    except Exception:
        return frozenset()
    out = {tup for tup in (_policy_tuple(r) for r in rulings) if tup}
    return frozenset(out)


def request_policy_history(project_dir=None, *, rows=None,
                           tombstone_rows=None,
                           unscannable: str = "") -> frozenset:
    """#961 slice 4: every request-accept grant this project's ruling ledger
    has EVER activated, as `(sender, kind, verb, by, ruling_id, sha256,
    active_from, active_until)` INTERVALS in `order` units — the question
    `requests.fold`'s own re-check of an ALREADY-LANDED `accepted` row asks,
    injected by the same three composers that inject `active_request_
    policies` (a DIFFERENT question, resolved separately and passed as a
    DIFFERENT set — `requests.fold` never reads a ruling ledger itself).
    `active_until` is `None` while the grant is (or was, at the end of this
    ledger's history) still active — an open interval, not "forever".

    Both `refutations._stamp` and `requests._stamp` compute `order =
    time.time_ns()` (or the caller's own `now_ns`, still nanosecond-epoch)
    — ONE clock, ONE unit, verified here rather than assumed, so an
    `accepted` row's own `order` is directly comparable against a ruling's
    activation window with no conversion at the boundary.

    Binding answer 3 ("a past accept survives an overturn... each read
    computes the same past") means the fold's re-check of a row that
    already landed while a ruling was genuinely active must not depend on
    that ruling's CURRENT state — `active_request_policies` alone would
    make a legitimately-landed accept flip back to inert the moment the
    ruling that authorized it is later overturned or revised narrower,
    which is exactly the "one ledger's state depending on another ledger's
    current value" the design's own words refuse. A first build answered
    this with a MONOTONIC set (once a hash was ever active it counted
    forever); that read a forged row's OWN order as irrelevant, so a row
    forged directly via `requests.append` — the exact door #961's own
    doctrine and #978 both closed for every other verdict — citing a
    once-active, since-overturned ruling id/hash landed unconditionally.
    This is the fix: the ROW's own `order` must fall inside the interval
    during which that exact grant was active, so a forged row with a
    CURRENT order citing an overturned hash is inert (its order postdates
    every interval that hash ever held), while a genuine accept made while
    the ruling was active keeps the order it was stamped with at write
    time and still falls inside the interval that was open then.

    Built by folding the project's ordered ruling-ledger rows through
    `_fold_row` ITSELF, ONE RUNNING PASS (never a duplicated state machine,
    so this can never diverge from what `fold` would say was active at any
    given moment — `fold` and this both call the identical transition
    function, `fold` once per row over a fresh `out`, this the same, once
    per row, over the SAME running `out` carried across the whole ordered
    list): after applying a row this only re-reads that row's OWN ruling
    id's record and compares it against what it was fingerprinted as before
    the row landed. A change closes whatever interval was open (at THIS
    row's own order — the ruling's state is understood to hold as of the
    row that set it) and opens a new one when the new fingerprint grants
    something.

    #961 slice 4 review round 2 (H3): a first build called `fold(prefix)` —
    a FRESH re-fold of every row seen so far — once per row, which re-walked
    the entire growing prefix on every iteration: O(n^2) in this ledger's
    own row count, measured at 425ms at 200 rows x 25 buckets on the fleet
    read path against a 150ms budget (`tests/test_requests_scan_cost.py`
    pins the linear bound this replaced it with). `_fold_row` mutating ONE
    running `out` in place is what makes the single ordered pass sufficient
    — each row's effect on `out` is already permanent once applied, so
    there is nothing a fresh re-fold of the growing prefix would ever tell
    this that the running `out` does not already reflect.

    Residual, disclosed rather than hidden: a row that ALSO BACKDATES its
    own `order` (via a forged `_stamp(..., now_ns=...)`, the same escape
    hatch every `order`-sorted ledger in this codebase already accepts) to
    fall inside an old, since-closed window is indistinguishable from a
    genuine accept made then — `_line` (this file's own read-order tie
    breaker) is a physical hint but never crosses ledgers, so it cannot
    settle which of two DIFFERENT files' rows came first in wall-clock
    time. Closing this needs a cross-ledger physical ordering primitive
    this codebase does not have; see
    `tests.test_requests.test_disclosed_gap_a_backdated_forged_row_inside_an_old_window_still_lands`
    for what a caller who controls both `order` and the grant it names can
    still do.

    O(n) in this project's total refutations-ledger row count — read-time
    cost, paid by the three composers, not the write boundary. Fail-open to
    the empty set on any read error (including one raised mid-pass by a
    malformed row reaching `_fold_row`), same posture as
    `active_request_policies`.
    """
    def _integer(row, key, default=0):
        try:
            return int(row.get(key) or default)
        except (TypeError, ValueError):
            return default

    try:
        if rows is None:
            got = read_events(project_dir)
            rows, unscannable = got.rows, got.unscannable
        else:
            rows = _valid_events(rows)
        if unscannable:
            # A ledger that cannot be vouched for (an OS error, a transient
            # failure, an undecodable byte) grants nothing: fail toward more
            # scrutiny, never less.
            return frozenset()
        ordered = sorted(rows, key=lambda row: (
            _integer(row, "order"),
            _EVENT_RANK.get(str(row.get("event") or ""), 99),
            str(row.get("event_id") or ""),
            _integer(row, "_line")))
        # Per ruling id: the grant tuple its currently-open interval covers
        # (or None when nothing is open) and the order that interval
        # started at. `state` is the ONE running fold, mutated in place by
        # `_fold_row` across the whole ordered pass — never rebuilt.
        state: dict[str, dict] = {}
        open_grant: dict[str, tuple | None] = {}
        open_since: dict[str, int] = {}
        out: set = set()
        for row in ordered:
            order = _integer(row, "order")
            ref_id = str(row.get("refutation_id") or "")
            _fold_row(state, row)
            record = state.get(ref_id)
            current = None
            if (record is not None and record.get("polarity") == "ruling"
                    and record.get("state") == "active"):
                current = _policy_tuple(record)
            previous = open_grant.get(ref_id)
            if current == previous:
                continue  # this row did not change what (if anything) is open
            if previous is not None:
                out.add(previous + (open_since[ref_id], order))
            if current is not None:
                open_since[ref_id] = order
            open_grant[ref_id] = current
        for ref_id, current in open_grant.items():
            if current is not None:
                out.add(current + (open_since[ref_id], None))
        # #961 slice 5: a forgotten ruling's own rows are gone from `events`
        # above by the time this runs again, so its interval would otherwise
        # vanish entirely rather than merely close — `_write_policy_
        # tombstones` (called from `forget_content_key`, before the rewrite)
        # is the only remaining source for it. Tuple-identical, so this is a
        # plain set union, never a special case downstream.
        return frozenset(out) | _read_policy_tombstones(
            project_dir=project_dir, rows=tombstone_rows)
    except Exception:
        return frozenset()


def assert_refutation(*, subject: str, verdict: str, scope: str,
                      evidence, channel: str, anchors=(), revisit_when: str = "",
                      ratified: bool = False, project_dir=None) -> str:
    # Identity derives from the bytes that can actually persist.  Computing
    # the id before redaction would leave a stable hash of secret-bearing raw
    # text and make a later revision/search over the redacted record disagree.
    subject = _stored_form(_text("subject", subject))
    verdict = _stored_form(_text("verdict", verdict))
    scope = _stored_form(_text("scope", scope))
    revisit_when = _text("revisit_when", revisit_when, required=False)
    evidence = _evidence(evidence)
    anchors = _anchors(anchors)
    if ratified and of_channel("refutations", channel) != "human":
        raise RefutationError(
            "activating with --ratify requires a human channel; this call "
            f"arrived through {channel!r}")
    ref_id = prospective_id(subject, scope)
    holder = _identity_holder(ref_id, project_dir=project_dir)
    if holder is not None:
        held = holder.get("refutation_id") or ref_id
        # #693: polarity-aware — a collision against a ruling must not send
        # the user to a verb that will refuse the id.
        verb = ("ruling" if holder.get("polarity") == "ruling" else "refute")
        raise RefutationError(
            f"{held} already exists for this subject and scope; use "
            f"`daimon {verb} revise {held}`")
    row = _stamp("asserted", ref_id, channel)
    row.update({
        "subject": subject,
        "verdict": verdict,
        "scope": scope,
        "anchors": anchors,
        "revisit_when": revisit_when,
        "evidence": evidence,
    })
    if ratified:
        row["ratified"] = True
    append(row, project_dir=project_dir,
        writer=Writer.HUMAN).raise_for(
        RefutationError, "refutation")
    return ref_id


def inherited_active(project_dir) -> list[dict]:
    """#1094: every ACTIVE ruling a layer above `project_dir` holds, nearest
    layer first, deduped by id (nearest wins), tagged with `inherited_from`
    (the absolute owning layer directory).

    Read-only, and deliberately NOT what `checks_sync._wanted` or `listing()`
    read: this must never widen what a host arms, only what a child's
    ceremony discloses and its cap guard counts. `request_policy` rows are
    DROPPED — they never render into a child (the briefing's own ruling-
    echo filter drops them at that boundary) and must not count against a
    child's render-budget cap either, since a row that never renders here
    has no budget to spend.

    Never raises; [] on any failure (an unresolvable `layer_scopes`, a
    corrupt layer ledger, ...) — the same fail-open posture
    `active_request_policies` already holds for this ledger."""
    try:
        return _inherited_active(project_dir, strict=False)
    except Exception:
        return []


def inherited_checked_strict(project_dir) -> list[dict]:
    """Every ruling a layer above `project_dir` holds that carries a check,
    in ANY state (`check_lifecycle` says armed, disarmed or proposed),
    tagged with `inherited_from`. Raises like `inherited_active_strict`.

    For the check-liveness readers (`checks.ruling_scope`): retiring a ruling
    disarms its check, it does not un-fire what already ran, so a layer's
    retired ruling keeps its firings visible below it, as an own retired
    ruling does. Nothing is armed from this read; what a host arms is read
    elsewhere. A record that is active in any layer wins over a non-active
    copy of the same id; otherwise the nearest layer wins."""
    return _inherited_active(project_dir, strict=True, any_state=True)


def _inherited_active(project_dir, *, strict: bool,
                      any_state: bool = False) -> list[dict]:
    chosen: dict = {}
    for layer in config.layer_scopes(project_dir):
        if strict:
            got = read_events(layer)
            if got.unscannable:
                raise RefutationError(
                    f"a layer ledger cannot be read: {got.unscannable}")
            layer_records = fold(got.rows)
        else:
            layer_records = records(project_dir=layer)
        for record in layer_records.values():
            if record.get("polarity") != "ruling":
                continue
            if any_state:
                if not isinstance(record.get("check"), dict):
                    continue
            elif record.get("state") != "active":
                continue
            if isinstance(record.get("request_policy"), dict):
                continue
            ref_id = record.get("refutation_id")
            held = chosen.get(ref_id)
            if not ref_id or (held is not None
                              and (held["state"] == "active"
                                   or record.get("state") != "active")):
                continue
            tagged = dict(record)
            tagged["inherited_from"] = layer
            chosen[ref_id] = tagged
    return list(chosen.values())


def own_active_ruling_ids(project_dir=None) -> set:
    """#1102: the set of this project's OWN ACTIVE ruling ids — the exact
    "own wins" test `briefing._merged_active_rulings` already applies (via
    `rulings_read`'s `state == "active"` filter), shared here so a
    check-liveness surface (`ruling checks`, `status`, `stats`) cannot drift
    from the briefing's own answer.

    Before this helper existed, each of those three surfaces built its
    own-id exclusion set from EVERY own state — `refutations.listing()`'s
    default is every state, not just "active" — so a ruling promoted to a
    layer and then retired, overturned, or left a candidate in this
    project's own bucket still shadowed the layer's active copy: the own
    row (correctly shown as disarmed/proposed) hid the inherited row from
    ever being counted or rendered, while the briefing rendered it fine.
    Building this set from `listing(states={"active"}, ...)` closes that
    gap; the row-building loops in those three surfaces still iterate over
    every own state unchanged, so a disarmed or proposed own copy stays
    visible on purpose.

    Fail-open: [] on any failure (an unresolvable project, an unreadable
    ledger, ...), the same posture `inherited_active` already holds for the
    other half of this comparison — a broken own bucket must not crash a
    check-liveness surface, and failing toward "exclude nothing" is the
    safe direction (an inherited copy renders rather than one vanishing)."""
    try:
        return {row["refutation_id"] for row in
                listing(states={"active"}, polarity="ruling",
                       project_dir=project_dir)}
    except Exception:
        return set()


def resolve_ruling(ruling_id: str, project_dir=None) -> tuple:
    """#1095: resolve `ruling_id` across the MERGED view a check-liveness
    surface (`ruling show`, `ruling checks`, `check dry-run`, `status`,
    `stats`) is allowed to name: this project's own bucket first, then
    layers above it, nearest first (`inherited_active` already gives that
    order and already drops `request_policy` rows).

    Returns `(record, inherited_from)`: `inherited_from` is `""` for an own
    ruling (even one that is not currently active — `get` answers for any
    state, same as every other reader of it) and the absolute owning layer
    directory for one found only through a layer, where it can only be an
    ACTIVE ruling (`inherited_active`'s own contract). `record` is `None`
    when no bucket in the chain holds the id at all.

    Read-only, same posture as `get` (every other caller of it, `ruling
    show` included, trusts it not to raise for an ordinary lookup) and
    `inherited_active` (fail-open to `[]` on its own): an id this cannot
    resolve reads as unknown, never as a crash reaching a reporting
    surface."""
    own = get(ruling_id, project_dir=project_dir)
    if own is not None:
        return own, ""
    for record in inherited_active(project_dir):
        if record.get("refutation_id") == ruling_id:
            return record, str(record.get("inherited_from") or "")
    return None, ""


def _guard_layer_only_id(ruling_id: str, project_dir) -> None:
    """#1094: refuse when `ruling_id` names nothing in THIS bucket but a
    layer above `project_dir` holds it as a ruling — `retire`, `ratify` and
    `revise` would otherwise answer "unknown" for a ruling the briefing
    just rendered (or will render, once ratified) as in force here. No
    write ever lands in the layer's bucket from here; the pointer sends the
    human there instead."""
    if not ruling_id:
        return
    for layer in config.layer_scopes(project_dir):
        holder = get(ruling_id, project_dir=layer)
        if holder is not None and holder.get("polarity") == "ruling":
            home = config.home_relative(layer)
            raise RefutationError(
                f"{ruling_id} inherited from {home}; run with --project {home}")


def _guard_layer_active_collision(ref_id: str, project_dir) -> None:
    """#1094: a child may not FOUND (propose), ACTIVATE (ratify), or RENAME
    INTO (revise) an id that a layer above it already holds ACTIVE. A
    same-id collision is the only conflict code can detect — a prose
    contradiction between a child's own ruling and a layer's is a human
    judgement the ceremony discloses but does not adjudicate."""
    if not ref_id:
        return
    for layer in config.layer_scopes(project_dir):
        holder = get(ref_id, project_dir=layer)
        if (holder is not None and holder.get("polarity") == "ruling"
                and holder.get("state") == "active"):
            home = config.home_relative(layer)
            raise RefutationError(
                f"{ref_id} is already active, inherited from {home}; a "
                "child ruling cannot take over a layer's identity")


def _guard_ruling_cap(project_dir=None, exclude: str = "") -> None:
    """#693: one chokepoint for every path that activates a ruling.

    Enforced at activation, never at render, so the always-present briefing
    section can never silently truncate. Candidates are never counted.

    #1094: at a child, the cap also counts inherited rulings (layers above
    it, active, non-policy, deduped) — a project with 7 own rulings today
    gains inherited rows tomorrow, and the render would truncate routinely,
    which the cap exists to make impossible. The own-id list in the
    refusal is unchanged; a second clause names which inherited ids fill
    the remaining slots."""
    cap = config.ruling_cap()
    active = sorted(
        r["refutation_id"] for r in records(project_dir=project_dir).values()
        if r.get("polarity") == "ruling" and r["state"] == "active"
        and r["refutation_id"] != exclude)
    active_set = set(active)
    # #1094 review: the promotion window — the SAME id can be active in
    # BOTH this bucket's own ledger and a layer above it (this bucket
    # ratifies it, then the layer independently founds and ratifies the
    # identical subject+scope; nothing checks descendants when a layer
    # founds its own ruling, only the reverse direction is guarded). An id
    # already counted in `active` must not ALSO be counted as inherited, or
    # the same slot is spent twice and the guard refuses one activation
    # early.
    inherited_ids = sorted({
        r["refutation_id"] for r in inherited_active(project_dir)
        if r.get("refutation_id") and r["refutation_id"] != exclude
        and r["refutation_id"] not in active_set})
    if len(active) + len(inherited_ids) >= cap:
        inherited_note = (f", {len(inherited_ids)} inherited: "
                          f"{', '.join(inherited_ids)}") if inherited_ids else ""
        raise RefutationError(
            f"ruling cap reached ({cap} active{inherited_note}): "
            f"{', '.join(active)} — retire one first, or raise "
            "DAIMON_RULING_CAP deliberately")


def _guard_open_proposals(refutation_id: str, event: str,
                          project_dir=None) -> None:
    """#693: best-effort growth containment for the agent-writable proposal
    channels (append is unlocked; read-side boundedness is latest-wins)."""
    def _order(row):
        try:
            return int(row.get("order") or 0)
        except (TypeError, ValueError):
            return 0

    rows = [r for r in events(project_dir=project_dir)
            if r.get("refutation_id") == refutation_id]
    # Only a HUMAN-authority verdict resets the bound — an agent-channel row
    # wearing a verdict event name is inert in the fold and must not launder
    # the counter either. A content-bound ratify whose displayed key no
    # longer matches the current verdict is inert in the fold too, and the
    # adversary controls when that happens (revise during the confirm
    # window), so it must not hand back a proposal slot. Best-effort mirror:
    # the record's verdict may have moved again since the row, but the
    # reachable lever is the fresh-mismatch case this catches.
    current_keys: frozenset = frozenset()
    current_check_sha = None
    record = get(refutation_id, project_dir=project_dir)
    if record is not None:
        current_keys = normalize.content_keys(record.get("verdict") or "")
        current_check_sha = str(
            (record.get("check") or {}).get("sha256") or "")
    verdicts = [r for r in rows
                if of_row("refutations", r) == "human"
                and r.get("event") in ("ratified", "overturned", "revised")
                and not (r.get("event") == "ratified"
                         and str(r.get("verdict_key") or "")
                         and str(r.get("verdict_key")) not in current_keys)
                # #943: check binding is inert in the fold when it doesn't
                # match the current check; it must not reset the proposal cap.
                and not (r.get("event") == "ratified"
                         and str(r.get("check_sha256") or "")
                         and str(r.get("check_sha256")) != current_check_sha)
                # #943: and the unbound case, for the same reason. A ratify
                # carrying no pin is inert in the fold once the record has a
                # check, and the adversary controls when that happens — it
                # adds the check during the confirm window — so the inert row
                # must not hand back a proposal slot either.
                and not (r.get("event") == "ratified"
                         and not str(r.get("check_sha256") or "")
                         and current_check_sha)]
    since = max((_order(r) for r in verdicts), default=-1)
    pending = [r for r in rows
               if r.get("event") == event and _order(r) > since]
    if len(pending) >= _MAX_OPEN_PROPOSALS:
        raise RefutationError(
            f"{refutation_id} already has {len(pending)} open "
            f"{event} row(s) awaiting a human verdict")


def _guard_ruling_text(subject, verdict) -> None:
    # Measured on what would actually be STORED: whitespace collapsed and
    # redaction applied (a short secret can lengthen into its placeholder).
    # Derived once per field; both checks below measure that one string.
    stored = {}
    for name, value in (("subject", subject), ("verdict", verdict)):
        if value is None:
            continue
        stored[name] = _stored_form(value)
        if len(stored[name]) > _MAX_RULING_TEXT:
            raise RefutationError(
                f"ruling {name} exceeds {_MAX_RULING_TEXT} chars — a "
                "standing rule that long is a document, not a ruling")
    # The verdict is the text a person signs when they ratify the ruling, so
    # it must also be showable whole at signing (`authority`). The subject is
    # a label and is not signed.
    if "verdict" in stored:
        problem = signable_problem(stored["verdict"], what="verdict")
        if problem is not None:
            raise RefutationError(f"ruling cannot be recorded: {problem}")


def assert_ruling(*, subject: str, verdict: str, scope: str,
                  evidence, channel: str, anchors=(), revisit_when: str = "",
                  ratified: bool = False, check=None, request_policy=None,
                  project_dir=None) -> str:
    """#693: found a positive-polarity record. Same row schema, same id
    space, same identity-collision refusal as a refutation — the polarity is
    the founding event name (`ruled`), derived at fold time.

    `check` (#943) is the raw dict `_check` validates — `{match, body,
    intent}` — or None. Only a ruling may carry one, which is why this
    function takes it and `assert_refutation` does not. A check founded on a
    candidate is `proposed` and reaches no host until the ruling activates.

    `request_policy` (#961 slice 4) is the raw dict `_policy` validates —
    `{sender, kind, verb, by}` — or None, on the same terms as `check`: only
    a ruling may carry one, and a policy founded on a candidate authorizes
    nothing until the ruling activates.
    """
    _guard_ruling_text(subject, verdict)
    subject = _stored_form(_text("subject", subject))
    verdict = _stored_form(_text("verdict", verdict))
    scope = _stored_form(_text("scope", scope))
    revisit_when = _text("revisit_when", revisit_when, required=False)
    evidence = _evidence(evidence)
    anchors = _anchors(anchors)
    check = _check(check)  # #943
    request_policy = _policy(request_policy)  # #961 slice 4
    if ratified and of_channel("refutations", channel) != "human":
        raise RefutationError(
            "activating with --ratify requires a human channel; this call "
            f"arrived through {channel!r}")
    if ratified:
        _guard_ruling_cap(project_dir=project_dir)
    ref_id = prospective_id(subject, scope)
    holder = _identity_holder(ref_id, project_dir=project_dir)
    if holder is not None:
        held = holder.get("refutation_id") or ref_id
        verb = ("ruling" if holder.get("polarity") == "ruling" else "refute")
        raise RefutationError(
            f"{held} already exists for this subject and scope; use "
            f"`daimon {verb} revise {held}`")
    # #1094: a child may not FOUND an id a layer above it already holds
    # ACTIVE — the only conflict code can detect (see the guard's own
    # docstring for why a prose contradiction is not this check's job).
    _guard_layer_active_collision(ref_id, project_dir)
    row = _stamp("ruled", ref_id, channel)
    row.update({
        "subject": subject,
        "verdict": verdict,
        "scope": scope,
        "anchors": anchors,
        "revisit_when": revisit_when,
        "evidence": evidence,
    })
    if check is not None:  # #943
        row["check"] = check
    if request_policy is not None:  # #961 slice 4
        row["request_policy"] = request_policy
    if ratified:
        row["ratified"] = True
    append(row, project_dir=project_dir,
        writer=Writer.HUMAN).raise_for(
        RefutationError, "ruling")
    if ratified:
        # #1094: `propose --ratify` activates through this exact call, and
        # before this it never reached `_sync_checks` at all — a check
        # given here stayed "armed" in the ledger's own view but absent
        # from the manifest until someone ran `check sync` by hand. `ratify`
        # and `revise` already sync after every write that could carry one;
        # this closes the one activation path that did not.
        _sync_checks(project_dir, row=row, writer=Writer.HUMAN)
    return ref_id


class _CheckSyncFailure(NamedTuple):
    """Stands in for a `checks_sync.SyncReport` when the writer could not even be
    reached. Same field names, so the caller reads one shape."""
    reason: str
    ok: bool = False
    armed: int = 0
    slug: str = ""


_last_check_sync = None


def last_check_sync():
    """The report from the most recent writer-triggered manifest sync, or
    None when the last write carried no check.

    The ledger writers return their own things (an event name, an id,
    nothing), and a bookkeeping failure must not change any of them. So the
    report is left here for the caller that just made the write to pick up
    and render. Every writer that can touch a check assigns it, None
    included, so a caller reading it straight after its own call cannot see
    a previous verb's answer."""
    return _last_check_sync


def _load_checks():
    """Imported at call time, not at module scope: `checks_sync` reads this
    module to build the manifest, and a top-level import would be a cycle."""
    from . import checks_sync
    return checks_sync


def _sync_checks(project_dir=None, *, record=None, row=None,
                 force: bool = False, writer: Writer) -> None:
    """Rebuild the armed-check manifest after a write that could change it.

    Skipped when nothing in sight carries a check. `checks_sync.sync` re-folds the
    whole ledger, and every refutation ratify in the tree paying for a
    manifest that cannot have changed is a cost with no reader.

    Never raises. It runs after an append that already landed, so a failure
    here is bookkeeping, not a failed write, and the caller reports it
    through `last_check_sync()`."""
    global _last_check_sync
    _last_check_sync = None
    carries = force or any(
        isinstance(source, dict) and source.get("check") is not None
        for source in (record, row))
    if not carries:
        return
    try:
        _last_check_sync = _load_checks().sync(project_dir, writer=writer)
    except Exception as exc:  # noqa: BLE001 — a report, never a raise
        _last_check_sync = _CheckSyncFailure(f"{type(exc).__name__}: {exc}")


def sync_armed_checks(*, project_dir=None) -> "jsonl.Reached":
    """The forget registry's derived step for the armed-check manifest and
    its scripts (#943): a forgotten ruling's check leaves the disk by
    re-deriving both from the ledger the forget just rewrote.

    `refutations.forget_content_key` already re-derives them when it removed a
    ruling that carries a check; this reports whether that derivation held
    (`last_check_sync`), and re-runs it when the report is a failure, so a
    rerun after a repair finishes the job. A failure names its exception TYPE
    only."""
    report = last_check_sync()
    if report is not None and not report.ok:
        _sync_checks(project_dir, force=True, writer=Writer.CURE)
        report = last_check_sync()
    if report is None or report.ok:
        return jsonl.Reached(())
    detail = ("not updated" if not isinstance(report, _CheckSyncFailure)
              else str(report.reason).split(":", 1)[0])
    return jsonl.Reached((), reached=False, detail=detail)


def _close_reason(current: dict) -> str:
    """#1238: the one place the reason on an `overturned` /
    `overturn-proposed` row is decided. It is read off the record's state at
    write time, so a caller cannot label a rejection a retirement or the
    other way round. Both verbs refuse an already-overturned record before
    reaching here, so the lookup is total over the states that remain."""
    return {"candidate": "rejected", "active": "retired"}[current["state"]]


def retire(ruling_id: str, *, channel: str, evidence=(), note: str = "",
           project_dir=None, expected_version: int | None = None) -> str:
    """#693: end a ruling. A candidate ends as `rejected` (it never earned
    ratification); an active ruling ends as `retired` (it applied for a
    while and stopped). The row records which (#1238). Human channels
    retire directly; an agent channel gets a proposal and the ruling
    stands. Evidence is OPTIONAL in both cases: a rule that simply stopped
    applying has no citation, and requiring one manufactures fake
    evidence."""
    current = get(ruling_id, project_dir=project_dir)
    if current is None:
        _guard_layer_only_id(ruling_id, project_dir)  # #1094
        raise RefutationError(f"unknown ruling: {ruling_id}")
    if current.get("polarity") != "ruling":
        raise RefutationError(
            f"{ruling_id} is a refutation; use `daimon refute overturn`")
    pin = verdicts.pin(expected_version, RefutationError)
    guard = _verdict_guard(
        "overturned", ruling_id, pin, project_dir,
        lambda record: f"{ruling_id} is already retired")
    guard()
    event = ("overturned" if of_channel("refutations", channel) == "human"
             else "overturn-proposed")
    if event == "overturn-proposed":
        _guard_open_proposals(ruling_id, event, project_dir=project_dir)
    row = _stamp(event, ruling_id, channel)
    row["reason"] = _close_reason(current)
    row["evidence"] = _evidence(evidence, required=False)
    row["note"] = _text("note", note, required=False)
    if pin is not None and event == "overturned":
        row["expected_version"] = pin
    append(row, project_dir=project_dir, writer=Writer.HUMAN,
           precondition=guard).raise_for(
        RefutationError, "retirement")
    _sync_checks(project_dir, record=current, writer=Writer.HUMAN)
    return event


def ratify(refutation_id: str, *, channel: str, note: str = "",
           verdict_key: str = "", check_sha256: str = "",
           policy_sha256: str = "", project_dir=None,
           expected_version: int | None = None) -> None:
    """Ratify a candidate, or accept a ruling's pending revision.
    `expected_version` (optional) is the `history_count` the caller read on
    the record: `RefutationMoved` when it has moved, `RefutationClosed` when
    the record is overturned or has nothing to accept; both checked under the
    ledger lock, nothing written on a refusal."""
    # Ratification is the transition that makes a record load-bearing, so it
    # is the one that must not be self-declarable.  The caller names the
    # channel it OBSERVED; authority is derived from that, so an agent cannot
    # reach this state by describing itself differently.
    if of_channel("refutations", channel) != "human":
        raise RefutationError(
            "ratification requires a human channel; this call arrived "
            f"through {channel!r}")
    current = get(refutation_id, project_dir=project_dir)
    if current is None:
        _guard_layer_only_id(refutation_id, project_dir)  # #1094
        raise RefutationError(f"unknown refutation: {refutation_id}")
    # #1090: a ruling that never stopped being active, with no pending agent
    # revision, has nothing for a ratify to do: refused BEFORE appending
    # anything, rather than write a `ratified` row the fold ignores.
    # Refutations are unchanged: `revision_proposed` is ruling-only (#693).
    pin = verdicts.pin(expected_version, RefutationError)

    def _closed_text(record: dict) -> str:
        if record["state"] == "overturned":
            return ("an overturned refutation cannot be ratified; revise it "
                    "with new evidence first")
        return (f"ruling {refutation_id} is already active and has no "
                "pending revision to accept")

    guard = _verdict_guard("ratified", refutation_id, pin, project_dir,
                           _closed_text)
    guard()
    if (current.get("polarity") == "ruling"
            and current["state"] != "active"):
        # #1094: activating this CANDIDATE must not take over an id a layer
        # above it already holds active — checked before the cap, on the
        # same terms `assert_ruling` checks it at founding time.
        _guard_layer_active_collision(refutation_id, project_dir)
        _guard_ruling_cap(project_dir=project_dir, exclude=refutation_id)
    row = _stamp("ratified", refutation_id, channel)
    row["note"] = _text("note", note, required=False)
    # #693: content-bound ratification — the CLI records the key of the
    # verdict it DISPLAYED, and the fold refuses to activate any other text.
    # A hash, never plaintext, and absent means unbound.
    if verdict_key:
        row["verdict_key"] = str(verdict_key)
    # #943: the check is an executable, so the ceremony pins the body the
    # human SAW. A hash, never the body; absent means unbound.
    if check_sha256:
        row["check_sha256"] = str(check_sha256)
    # #961 slice 4: the request_policy is an authorization another project's
    # write boundary will consume, so the ceremony pins the grant the human
    # SAW, the same reasoning check_sha256 carries just above.
    if policy_sha256:
        row["policy_sha256"] = str(policy_sha256)
    if pin is not None:
        row["expected_version"] = pin
    append(row, project_dir=project_dir, writer=Writer.HUMAN,
           precondition=guard).raise_for(
        RefutationError, "ratification")
    # #1090: `current` was fetched BEFORE this row landed, so a proposal
    # that is ADDING a check for the first time is not yet on `current`
    # itself — it is on `current["revision_proposed"]`. Passing that dict
    # too widens `_sync_checks`'s "does this write carry a check" gate to
    # cover exactly that case; without it, a newly-armed check via an
    # accepted proposal never reaches `checks_sync.sync` at all (the literal
    # `armed 0 of 0 wanted` symptom this issue reported).
    _sync_checks(project_dir, record=current,
                row=current.get("revision_proposed"),
                 writer=Writer.HUMAN)


def revise(refutation_id: str, *, channel: str, evidence,
           subject=None, verdict=None, scope=None, anchors=None,
           revisit_when=None, ratified: bool = False, check=None,
           request_policy=None, clear_request_policy: bool = False,
           project_dir=None, expected_version: int | None = None) -> None:
    """Replace fields on an existing record; absent kwargs are untouched.

    `expected_version` (optional) is the `history_count` the caller read on
    the record, for the revision that ACTIVATES (a human channel with
    `ratified=True`, or a human revising an active ruling): `RefutationMoved`
    when the record has moved, checked under the ledger lock with nothing
    written on a refusal. A revision that does not activate is not a
    verdict and takes no pin: passing one there is a `RefutationError`.

    `check` (#943) is the raw dict `_check` validates — `{match, body,
    intent}` — or None, and only a ruling may carry one. Where it lands
    depends on the channel and the state, like every other field here: an
    agent revising an ACTIVE ruling writes a proposal that leaves the armed
    body alone, while a human channel replaces it and it arms as given. That
    last path has no pin because the caller authored the body in the same
    call; `ratify` pins a hash because there the human is confirming content
    someone else wrote.

    `request_policy` (#961 slice 4) is the raw dict `_policy` validates, on
    the identical terms as `check` — same channel/state routing, same
    unpinned direct-edit-by-a-human path. `clear_request_policy` is the one
    thing `check` has no equivalent for: it writes the key with an explicit
    `None` so the fold can tell "this revise touched policy and removed it"
    apart from "this revise never mentioned policy at all" (absence is data
    in an append-only stream — a truthiness read here would treat the two
    the same and silently keep a retired grant alive). Passing both is
    refused: a caller asking to set and clear the same field in the same
    call named a contradiction, not an ambiguity a default can resolve.
    """
    if request_policy is not None and clear_request_policy:
        raise RefutationError(
            "revise cannot both set and clear request_policy in the same call")
    pin = verdicts.pin(expected_version, RefutationError)
    current = get(refutation_id, project_dir=project_dir)
    if current is None:
        _guard_layer_only_id(refutation_id, project_dir)  # #1094
        raise RefutationError(f"unknown refutation: {refutation_id}")
    if ratified and of_channel("refutations", channel) != "human":
        raise RefutationError(
            "activating a revision requires a human channel; this call "
            f"arrived through {channel!r}")
    event = "revised"
    if current.get("polarity") == "ruling":
        # #693: the lifecycle is polarity-asymmetric. A retired ruling is
        # not resurrectable by revise; an agent revising an ACTIVE ruling
        # writes a proposal that leaves the render untouched; a human
        # revising an active ruling keeps it active — demotion is never a
        # side effect of editing (only ratify and retire change render
        # membership). The ceremony boundary is WHAT RENDERS: human edits
        # to scope/anchors/revisit_when on an active ruling apply without a
        # confirm because they do not move the rendered text; verdict and
        # subject edits go through the CLI's display-and-confirm.
        _guard_ruling_text(subject, verdict)
        if current["state"] == "overturned":
            raise RefutationError(
                f"{refutation_id} is retired; propose a new ruling instead "
                "of reviving it")
        if current["state"] == "active":
            if of_channel("refutations", channel) != "human":
                event = "revision-proposed"
                _guard_open_proposals(refutation_id, event,
                                      project_dir=project_dir)
            else:
                ratified = True
        elif ratified:
            # Module-enforced, same reasoning as overturn(): in-process
            # writers reach this function directly, and activating a
            # candidate ruling here would be the revise --ratify side door
            # one layer down — no ceremony, no content binding. The only
            # activation paths are ratify() and found-with-ratify.
            raise RefutationError(
                f"a candidate ruling activates only through ratify(); "
                f"revise {refutation_id} first, then ratify it")
    guard = None
    if pin is not None:
        if not (ratified and of_channel("refutations", channel) == "human"):
            raise RefutationError(
                "expected_version pins a revision that activates; this one "
                "does not (it needs a human channel and ratified=True), so "
                "there is no verdict to hold to a version. Nothing written")
        guard = verdicts.guard(
            lambda claimed: get(
                refutation_id,
                project_dir=claimed if claimed is not None else project_dir),
            record_id=refutation_id, noun="refutation",
            error=RefutationError, expected_version=pin, verb="revise",
            # Every change to a record bumps its version, so a pinned
            # revise that finds the record changed is always `moved`; the
            # state the early checks above judge can never differ at the
            # version the caller saw.
            accepts=lambda record: True,
            closed_text=lambda record: "", closed=RefutationClosed,
            moved=RefutationMoved)
        guard()
    row = _stamp(event, refutation_id, channel)
    row["evidence"] = _evidence(evidence)
    if subject is not None:
        row["subject"] = _stored_form(_text("subject", subject))
    if verdict is not None:
        row["verdict"] = _stored_form(_text("verdict", verdict))
    if scope is not None:
        row["scope"] = _stored_form(_text("scope", scope))
    if anchors is not None:
        row["anchors"] = _anchors(anchors)
    if revisit_when is not None:
        row["revisit_when"] = _text(
            "revisit_when", revisit_when, required=False)
    if check is not None:  # #943
        if current.get("polarity") != "ruling":
            raise RefutationError("only a ruling carries a check")
        row["check"] = _check(check)
    if request_policy is not None:  # #961 slice 4
        if current.get("polarity") != "ruling":
            raise RefutationError("only a ruling carries a request_policy")
        row["request_policy"] = _policy(request_policy)
    if clear_request_policy:  # #961 slice 4
        if current.get("polarity") != "ruling":
            raise RefutationError("only a ruling carries a request_policy")
        row["request_policy"] = None
    if not any(key in row for key in (
            "subject", "verdict", "scope", "anchors", "revisit_when", "check",
            "request_policy")):
        raise RefutationError(
            "revision changes nothing; provide a new subject, verdict, scope, "
            "anchor set, revisit condition, or request_policy")
    # #646 from the revise side: a revision that moves this record onto another
    # record's subject+scope is the same defect as asserting a duplicate, and
    # the render would drop one of the two ratified verdicts either way.
    # Redacted first, because that is what will be stored and therefore what a
    # later assertion's identity is computed from.
    if "subject" in row or "scope" in row:
        new_id = prospective_id(
            row.get("subject", current.get("subject") or ""),
            row.get("scope", current.get("scope") or ""))
        holder = _identity_holder(new_id,
                                  exclude=refutation_id,
                                  project_dir=project_dir)
        if holder is not None:
            held = holder.get("refutation_id")
            raise RefutationError(
                f"{held} already exists for that subject and scope; a "
                "revision cannot take over another record's identity")
        if current.get("polarity") == "ruling":
            # #1094: the identical mint refusal, one ledger further out — a
            # revision cannot rename its way into an id a layer above it
            # already holds active, unconditionally (an agent's PROPOSAL
            # never touches the active text, but it still names an
            # identity, and that identity still cannot be a layer's).
            _guard_layer_active_collision(
                new_id, project_dir)
    if ratified:
        row["ratified"] = True
        if pin is not None:
            row["expected_version"] = pin
    append(row, project_dir=project_dir, writer=Writer.HUMAN,
           precondition=guard).raise_for(
        RefutationError, "revision")
    # Either side can carry it: the record may already be armed, and this
    # row may be what arms it.
    _sync_checks(project_dir, record=current, row=row,
                 writer=Writer.HUMAN)


def overturn(refutation_id: str, *, channel: str, evidence=(), note: str = "",
             project_dir=None, expected_version: int | None = None) -> str:
    """End a refutation. A candidate ends as `rejected` (it never earned
    ratification) and needs no evidence: there is nothing to cite against a
    verdict that was never in force, and requiring a source would
    manufacture one. An active refutation ends as `retired` and evidence
    against it is REQUIRED. The row records which (#1238). Human channels
    overturn directly; an agent channel gets a proposal and the guard
    stands. Enforced here, not in the CLI: in-process writers reach this
    function directly."""
    current = get(refutation_id, project_dir=project_dir)
    if current is None:
        raise RefutationError(f"unknown refutation: {refutation_id}")
    if current.get("polarity") == "ruling":
        # #693: module-enforced, not CLI convention — in-process writers
        # (ui/signed) reach this function directly, and retire() carries the
        # ruling guards (polarity, proposal bound, optional evidence).
        raise RefutationError(
            f"{refutation_id} is a ruling; use retire()")
    pin = verdicts.pin(expected_version, RefutationError)
    guard = _verdict_guard(
        "overturned", refutation_id, pin, project_dir,
        lambda record: f"{refutation_id} is already overturned")
    guard()
    event = ("overturned" if of_channel("refutations", channel) == "human"
             else "overturn-proposed")
    row = _stamp(event, refutation_id, channel)
    row["reason"] = _close_reason(current)
    row["evidence"] = _evidence(evidence, required=row["reason"] == "retired")
    row["note"] = _text("note", note, required=False)
    if pin is not None and event == "overturned":
        row["expected_version"] = pin
    append(row, project_dir=project_dir, writer=Writer.HUMAN,
           precondition=guard).raise_for(
        RefutationError, "overturn event")
    # Inert by construction today: this function refuses rulings outright,
    # and only a ruling carries a check. Wired so the seam is one set of
    # writers rather than four plus an exception.
    _sync_checks(project_dir, record=current, writer=Writer.HUMAN)
    return event


def listing(*, states=None, polarity=None, project_dir=None) -> list[dict]:
    """Every record in `refute list` order: active first, then most recently
    updated, ties broken by id. This sort is the CLI's presentation contract;
    it lives here so the viewer's lane and the CLI cannot drift apart.

    `polarity` (#693): None returns everything; "refutation"/"ruling" scopes
    the lane — `refute list` and `ruling list` never mix polarities."""
    wanted = set(states or STATES)
    unknown = wanted - STATES
    if unknown:
        raise RefutationError(f"unknown state: {', '.join(sorted(unknown))}")
    return ordered(row for row in records(project_dir=project_dir).values()
                   if row["state"] in wanted
                   and (polarity is None or row.get("polarity") == polarity))


def ordered(rows) -> list[dict]:
    """`rows` in `refute list` order (see `listing`): the one sort, so a
    reader that folds the ledger itself lists in the order the CLI does."""
    return sorted(rows, key=lambda row: (row.get("state") != "active",
                                         row.get("updated_order") or 0,
                                         row["refutation_id"]))
