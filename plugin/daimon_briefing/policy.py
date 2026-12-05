"""Checkpoint admission policy (#421) — the ordered write-boundary pipeline.

Pure by the same contract carry.py documents: no file I/O, no env, no clock —
the caller (store.write_checkpoint) reads the forgotten-keys set off disk and
injects it, so this module owns the ORDER of the gates and nothing else. The
order is load-bearing and must not change:

1. redact_checkpoint — capture-time secret redaction (#104) runs FIRST, so
2. drop_forgotten — the value-keyed forget gate (#402) compares against the
   STORED (post-redaction) text the forget command keyed its tombstone on —
   a raw re-extraction of a redacted-then-forgotten sentence only folds to
   the tombstoned key because redaction already ran;
3. bind_origin — write-time origin binding (#268) runs after the forget gate
   for the same reason id-stamping does: a dropped item is never bound to an
   origin it will not reach disk under; and
4. stamp_item_ids — ids (#102) are stamped LAST, so they hash redacted text
   and a dropped item is never minted an id at all.

Like the helpers it absorbed, every function mutates its checkpoint argument
IN PLACE (the established store.py contract — callers rely on it).

#423 adds the INBOUND twin: admit_foreign runs where a teammate's synced
checkpoint enters local surfaces (read_team, the recall scan) — scope, local
re-redaction, the local forget gate, and the foreign verbatim->inferred
trust clamp. Same purity contract: membership, the forgotten set, and the
redact function are all injected by the caller.
"""

import hashlib
import math
import re

from . import ids, normalize, redact, schema

# The five list sections that hold checkpoint items, from the shared schema
# (#146 — one definition; serializer/recall/carry derive theirs from the same
# table). active_topic is a single per-session dict and never needs an id (it
# does not carry, #33).


def redact_checkpoint(checkpoint: dict, redact_fn=None) -> None:
    """Capture-time secret redaction (#104): runs before this module's own
    stamp_item_ids call below, so ids stamped HERE hash redacted text. On
    the serialize path the cli stamps ids earlier (before bind_links, #14),
    so ids there hash pre-redaction text — no leak (sha1 slices are not
    reversible) and no consumer recomputes ids from text, but identity for
    secret-bearing items differs between the two paths.
    Covers text AND quote on every list item plus active_topic — verbatim
    quotes are the likeliest secret carriers. Stamps a visible
    checkpoint["redactions"] counter only when something was scrubbed.
    `redact_fn` (#423) lets the inbound gate inject the scrub function;
    the write path keeps the module-level default."""
    counts: dict = {}
    if redact_fn is None:
        redact_fn = redact.redact_text

    def _scrub(d: dict, field: str) -> None:
        val = d.get(field)
        red, c = redact_fn(val)
        if c:
            d[field] = red
            for k, n in c.items():
                counts[k] = counts.get(k, 0) + n

    for section, key in schema.ITEM_LISTS:
        items = (checkpoint.get(section) or {}).get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict):
                _scrub(item, "text")
                _scrub(item, "quote")
                _scrub(item, "scene")
                links = item.get("links")
                if isinstance(links, list):
                    for link in links:
                        if isinstance(link, dict) and isinstance(link.get("target"), str):
                            _scrub(link, "target")
    topic = (checkpoint.get("working_context") or {}).get("active_topic")
    if isinstance(topic, dict):
        _scrub(topic, "text")
        _scrub(topic, "quote")
        _scrub(topic, "scene")
    if counts:
        # MERGE, never overwrite: a re-write (anchor --attach reads, mutates,
        # writes the same dict) only re-matches NEW secrets — old markers don't
        # match the patterns again, so overwriting would drop kinds still
        # physically present in the checkpoint.
        merged = dict(checkpoint.get("redactions") or {})
        for k, n in counts.items():
            merged[k] = merged.get(k, 0) + n
        checkpoint["redactions"] = merged


def drop_forgotten(checkpoint: dict, forgotten_keys: set) -> list:
    """Value-keyed re-capture gate (#402): drop every item whose canonicalized
    text hashes into the injected forgotten set BEFORE it reaches the
    checkpoint on disk. This is what makes "a forgotten value stays gone" hold
    across a fresh re-extraction of the same sentence — not merely a
    render-time withhold, which leaves the value sitting on disk. Returns the
    dropped items so the caller can account the suppression hit (#404).

    The set comes from the CALLER (store.forgotten_content_keys reads the
    ledger — the one I/O dependency this module refuses to own). Fail-safe:
    over-suppresses on a hash collision (via the bounded content key) — a
    forgotten value re-appearing is the worse failure. A no-op with zero cost
    when nothing was ever forgotten here."""
    return scrub_forgotten_payload(checkpoint, forgotten_keys)[0]


def scrub_forgotten_payload(checkpoint: dict,
                            forgotten_keys: set) -> tuple[list, bool]:
    """drop_forgotten's full-enumeration body (#599): covers the same
    plaintext-bearing CLASS redact_checkpoint enumerates — every list item's
    text/quote/scene and links[].target, plus the active_topic singleton
    (outside schema.ITEM_LISTS, so a list-only walk indexes it for retrieval while
    leaving it unreachable by deletion). Returns (dropped_items, changed) —
    `changed` also covers field-level scrubs that drop nothing, so a caller
    rewriting files knows whether bytes moved."""
    if not forgotten_keys:
        return [], False
    dropped: list = []
    changed = False
    for section, key in schema.ITEM_LISTS:
        block = checkpoint.get(section)
        if not isinstance(block, dict):
            continue
        lst = block.get(key)
        if not isinstance(lst, list):
            continue
        kept = []
        for item in lst:
            if (isinstance(item, dict)
                    and normalize.is_forgotten(item.get("text") or "", forgotten_keys)):
                dropped.append(item)
            else:
                if (isinstance(item, dict)
                        and scrub_forgotten_fields(item, forgotten_keys)):
                    changed = True
                kept.append(item)
        if len(kept) != len(lst):
            block[key] = kept
            changed = True
    # The dict guard leads (#842). It was expressed on `topic`, which implies
    # the same thing to a reader (topic is non-None only when wc is a dict)
    # but not to a checker, so the `del wc[...]` below read as a delete on a
    # possible None. Guarding the container the delete actually touches is
    # both provable and the narrower claim.
    wc = checkpoint.get("working_context")
    if isinstance(wc, dict):
        topic = wc.get("active_topic")
        if isinstance(topic, dict):
            if normalize.is_forgotten(topic.get("text") or "", forgotten_keys):
                del wc["active_topic"]
                dropped.append(topic)
                changed = True
            elif scrub_forgotten_fields(topic, forgotten_keys):
                changed = True
    return dropped, changed


# A quote that leaves an item takes its verification claim with it: a stale
# receipt would keep carry._capture_verified answering True (corroboration G3
# trusts the receipt over the flat flag), and `trust=verbatim` with no quote
# fails serializer revalidation ("trust=verbatim item has no quote").
_QUOTE_CLAIM_KEYS = ("quote_provenance", "quote_verified", "last_verified",
                     "source_message_ids", "preceding_tool_context")


def scrub_forgotten_fields(item: dict, forgotten_keys: set) -> bool:
    """Field-level twin of drop_forgotten (#599): an item whose TEXT folds
    into the forgotten set is dropped whole, but an item that merely carries
    the value in `quote` or `scene` loses that FIELD, not its own text.
    Whole-field equality under the same canonical key the tombstone uses —
    the same granularity `daimon audit privacy` detects at. A scrubbed quote
    downgrades trust to "inferred" (the verify_quotes miss posture); a
    scrubbed scene touches nothing else. Returns whether the item changed."""
    changed = False
    for field in ("quote", "scene"):
        value = item.get(field)
        if (isinstance(value, str) and value
                and normalize.is_forgotten(value, forgotten_keys)):
            del item[field]
            changed = True
            if field == "quote":
                for stale in _QUOTE_CLAIM_KEYS:
                    item.pop(stale, None)
                if item.get("trust") == "verbatim":
                    item["trust"] = "inferred"
    # links[].target copies another item's WHOLE text (the serializer's
    # supersedes contract) until bind_links resolves it to an id — a link
    # whose target folds to a forgotten key points at removed content, so
    # the element goes (never a marker: a marker target would fuzzy-bind
    # to nothing and read as a live supersession claim).
    links = item.get("links")
    if isinstance(links, list):
        kept_links = [
            link for link in links
            if not (isinstance(link, dict)
                    and isinstance(link.get("target"), str)
                    and link["target"]
                    and normalize.is_forgotten(link["target"], forgotten_keys))]
        if len(kept_links) != len(links):
            changed = True
            if kept_links:
                item["links"] = kept_links
            else:
                del item["links"]
    return changed


def stamp_item_ids(checkpoint: dict) -> None:
    """Stable per-item ids (#102): sha1 of kind:text, 12 hex chars, prefixed
    with the kind's initial. setdefault semantics — an item that already
    carries an id (a carried twin, a re-write) is never re-stamped, so
    identity survives rotation and re-serialization. Collisions within one
    checkpoint widen the slice; identical-text twins fall through to a
    counter suffix (same text, same kind, still two loops).

    #487: the slice is 12 hex, not 6, because the id is a PROJECT-GLOBAL key
    (store.resolutions folds events by bare ref, the view binds on
    exact equality, recall's rebuild scrub updates bucket-wide) while `seen`
    below is scoped to ONE checkpoint — so a cross-session collision is
    undetectable here by construction. At 6 hex that is ~2.4% over ~2k
    distinct texts per project and grows quadratically; the consequence is a
    `resolve` or `forget` silently withholding an unrelated live memory, which
    the view's classify docstring names as the worst failure it can have.
    Narrowing the hash is free, so the width carries the guarantee instead.
    Ids already stamped keep their width forever and both shapes coexist:
    every consumer regex accepts {6,} (briefing's bounds it at {6,40})."""
    seen: set = set()
    for section, key in schema.ITEM_LISTS:
        items = (checkpoint.get(section) or {}).get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict) or not str(item.get("text") or "").strip():
                continue
            if item.get("id"):
                seen.add(item["id"])
                continue
            digest = hashlib.sha1(
                f"{key}:{item['text']}".encode("utf-8")).hexdigest()
            cand = ""
            widths = (12, 16, 24, 40)
            for width in widths:
                cand = f"{key[0]}-{digest[:width]}"
                if cand not in seen:
                    break
            n = 2
            while cand in seen:
                # The counter base must be the FIRST rung, not a narrower
                # slice: a fallback that mints a shorter id would reintroduce
                # the collision surface the width exists to remove, and it
                # would do it on the twins path where ids are least distinct.
                cand = f"{key[0]}-{digest[:widths[0]]}-{n}"
                n += 1
            item["id"] = cand
            seen.add(cand)


def bind_origin(checkpoint: dict) -> None:
    """Write-time origin binding (#268 slice 1): stamp each item with the
    session and author that FIRST wrote it.

    `carried_from` cannot answer this. It names the session an item was
    copied from on its LAST hop, and on the twin path (a session restating a
    carried claim in its own words) it is not even that — the reworded native
    is not a copy, so the next carry stamps it with the restating session.
    Corroboration counting needs the first writer: two checkpoints agreeing
    because one copied the other are one witness, not two, and without a
    first-writer stamp a claim re-asserted across N sessions looks like N
    independent agreements. That is the manufactured-corroboration failure
    mode, so origin must be bound where the claim is born, not derived later
    from a chain that has already lost the answer.

    setdefault semantics, the rail `id` and `first_seen` already ride: a
    carried copy arrives bound and is never re-bound, so re-writes
    (anchor --attach's read-mutate-write), rotation, and re-serialization
    are all idempotent. The corollary is that a value present here is
    honored forever — which is why the serialize boundary strips any
    model-emitted binding before this ever runs (serializer's
    _CODE_OWNED_ITEM_KEYS), the same discipline as `grounded`/`pinned`.

    Only non-empty string fields bind. An empty origin would read as a real
    witness with an unnameable source; absent = unknown is the project
    convention (project_slug, git_branch). Walks schema.ITEM_LISTS, so
    active_topic is excluded for the same reason stamp_item_ids excludes it:
    it is per-session by definition and never carries (#33)."""
    session = checkpoint.get("session_id")
    author = checkpoint.get("author")
    stamps = [(key, val) for key, val in (("origin_session", session),
                                          ("origin_author", author))
              if isinstance(val, str) and val.strip()]
    if not stamps:
        return
    for section, key in schema.ITEM_LISTS:
        block = checkpoint.get(section)
        if not isinstance(block, dict):
            continue  # torn/legacy blob — drop_forgotten's tolerance, not
            #           redact_checkpoint's `or {}`, which trips on a str
        items = block.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            for field, val in stamps:
                item.setdefault(field, val)


def drop_matching_items(checkpoint: dict, keys: set) -> list:
    """#693: whole-item-only twin of drop_forgotten, for the ruling echo
    filter. A ruling carries no deletion promise, so everything the forget
    gate does BEYOND the whole-item drop is out of bounds here: no
    quote/scene scrubs, no trust downgrades, and the active_topic singleton
    (working context, not a decaying belief copy) is untouched. An item is
    either an exact echo copy — text folds into `keys` — dropped whole for
    the caller to count, or it is not touched at all. Pure, in place,
    returns the dropped items."""
    if not keys:
        return []
    dropped: list = []
    for section, key in schema.ITEM_LISTS:
        block = checkpoint.get(section)
        if not isinstance(block, dict):
            continue
        lst = block.get(key)
        if not isinstance(lst, list):
            continue
        kept = []
        for item in lst:
            if (isinstance(item, dict)
                    and normalize.is_forgotten(item.get("text") or "", keys)):
                dropped.append(item)
            else:
                kept.append(item)
        if len(kept) != len(lst):
            block[key] = kept
    return dropped


def admit_checkpoint(checkpoint: dict, forgotten_keys: set) -> list:
    """Run the full admission pipeline, in the only valid order (module
    docstring): redact, then the forget gate, then origin binding, then
    id-stamping. Mutates `checkpoint` in place; returns the forget-dropped
    items for the caller's hit accounting (#404).

    bind_origin (#268) sits AFTER the forget gate so a dropped item is never
    bound to an origin it will not reach disk under — the same reason ids are
    stamped after it. Its position relative to stamp_item_ids is free (they
    touch disjoint fields and neither reads the other's output); it runs
    first only so id-stamping keeps its documented place as the LAST gate.

    One later gate lives OUTSIDE this pipeline: store's #693 ruling echo
    filter (admission callers only) runs after it, so echo-dropped items are
    briefly bound and id-stamped before dropping — harmless (both stamps are
    pure in-place) but stated here so "the only valid order" stays honest."""
    redact_checkpoint(checkpoint)
    dropped = drop_forgotten(checkpoint, forgotten_keys)
    bind_origin(checkpoint)
    stamp_item_ids(checkpoint)
    return dropped


def admit_row(row: dict, redact_fields: tuple = (), redact_fn=None) -> dict:
    """#431: the ledger-row admission gate — the seam an append-only
    belief-bearing row (events.jsonl, verification.jsonl) passes through
    before store appends it. Scrubs the named free-text fields with the
    injected redact function (default redact.redact_text — same #141
    defence-in-depth the appenders applied inline before this seam
    existed), IN PLACE, and returns the SAME dict: callers must write the
    returned object, so the write-audit architecture guard
    (tests/test_write_audit_guard.py) can correlate the row that landed on
    disk with this admission. Pure by the module contract: no I/O, no
    clock — `ts` is stamped by the caller."""
    if redact_fn is None:
        redact_fn = redact.redact_text
    for field in redact_fields:
        val = row.get(field)
        if isinstance(val, str) and val:
            scrubbed, _ = redact_fn(val)
            row[field] = scrubbed
    return row


def clamp_foreign_trust(checkpoint: dict) -> None:
    """#423: a foreign `verbatim` claim is structurally unverifiable on this
    machine — receipt verification resolves against the LOCAL checkpoint dir —
    so repeated foreign assertion must never read as verified capture (the
    manufactured-corroboration failure mode). Clamp the trust class to
    `inferred` (also the #413 authority ceiling the recall index scores by)
    and stamp `foreign_verbatim_claim` so the Teammates render can state both
    facts visibly: claimed verbatim, unverifiable here. Items that never
    claimed verbatim are left untouched — no marker they never earned."""
    def _clamp(item) -> None:
        if isinstance(item, dict) and item.get("trust") == "verbatim":
            item["trust"] = "inferred"
            item["foreign_verbatim_claim"] = True

    for section, key in schema.ITEM_LISTS:
        items = (checkpoint.get(section) or {}).get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            _clamp(item)
    _clamp((checkpoint.get("working_context") or {}).get("active_topic"))


def admit_foreign(checkpoint, *, member: bool, forgotten_keys: set,
                  redact_fn):
    """#423 inbound gate: the read/index-time twin of admit_checkpoint, run
    where FOREIGN content (a synced teammate's checkpoint) enters local
    surfaces. In-memory only — sidecar files and the git layer are never
    rewritten. Order mirrors the write pipeline where it overlaps:

    1. scope    — `member` is the caller's teamproject.in_scope answer for
                  the sidecar this checkpoint came from; not a member -> None
                  (caller skips the checkpoint entirely, default closed);
    2. redact   — the injected local redact_fn re-scrubs text/quote/scene
                  (+ active_topic): a teammate on an older daimon with fewer
                  secret patterns must not seed a durable cleartext copy here;
    3. forget   — items whose canonicalized text hashes into the injected
                  LOCAL forgotten set are dropped, so a teammate's checkpoint
                  cannot re-assert a value forgotten on this machine
                  (redaction first, same load-bearing order as the write side);
    4. trust    — clamp_foreign_trust above.

    Pure by the module contract: the caller injects membership, the forgotten
    set, and the redact function. Mutates `checkpoint` in place and returns
    it, or None when the checkpoint must not be admitted. Tolerant of
    legacy/malformed foreign blobs (missing sections, junk items) — the only
    hard rejection is a non-dict, which fails CLOSED rather than admit what
    the gate cannot inspect."""
    if not member:
        return None
    if not isinstance(checkpoint, dict):
        return None  # cannot inspect it -> cannot vouch for it
    redact_checkpoint(checkpoint, redact_fn)
    drop_forgotten(checkpoint, forgotten_keys)
    clamp_foreign_trust(checkpoint)
    return checkpoint


# ---- PR 13 (D6): a teammate's published quarantine claims ----

# `trust._EVENT_RANK` for the events a published row can stand for. The
# ledger's own tie rule, restated because trust imports this module and a
# test pins equality (tests/test_quarantine_fold.py): a same-order tie ends
# `released`, the way the local fold ends it.
_EVENT_RANK = {"quarantined": 0, "confirmed": 1, "released": 2}
# A published row says `active` or `released`; `active` is a quarantined or
# a confirmed event, and both rank below `released`.
_STATE_RANK = {"active": _EVENT_RANK["quarantined"],
               "released": _EVENT_RANK["released"]}
_PUBLISHED_KINDS = frozenset(f.kind for f in schema.ITEM_FIELDS)
_PUBLISHED_KEY_RE = re.compile(r"[0-9a-f]{8,64}")
_PUBLISHED_ID_RE = re.compile(r"tr-[0-9a-f]{12}")


_PUBLISHED_TS_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
_PUBLISHED_EVENT_RE = re.compile(r"[\w-]{1,64}")
_PUBLISHED_AUTHOR_RE = re.compile(r"[\w.-]{1,128}")
_PUBLISHER_EVENT_RE = re.compile(ids.EVENT_ID_PATTERN)


def _published_order(row: dict) -> int:
    """The row's `order` as an int, 0 when it is missing or not a finite
    number. `json` accepts `Infinity`, `-Infinity`, `NaN` and `1e999`, and a
    bool, a string or a list is not an order: none may raise out of the fold
    or sort a forged row ahead of the real ones."""
    value = row.get("order")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    if isinstance(value, float):
        if not math.isfinite(value):
            return 0
        return int(value)
    return value


def _optional_shape_ok(row: dict) -> bool:
    """The optional fields of a published row, when present, have their one
    shape (hashes, enums, a timestamp, a directory-name-like author): a field
    that carries anything else marks a row a reader ignores."""
    for name, rx in (("ts", _PUBLISHED_TS_RE),
                     ("event_id", _PUBLISHED_EVENT_RE),
                     ("author", _PUBLISHED_AUTHOR_RE)):
        if name in row and not (isinstance(row[name], str)
                                and rx.fullmatch(row[name])):
            return False
    version = row.get("version")
    return "version" not in row or version == PUBLISHED_VERSION and (
        not isinstance(version, bool))


# The only published row version this reader knows. A row that names another
# integer version is a shape it cannot read: the fold ignores it, and the
# reader marks that author unproven (`has_unknown_version`) so it never
# silently stops withholding when a later version (signed rows) arrives.
PUBLISHED_VERSION = 1


def has_unknown_version(rows) -> bool:
    """Does any row of one author's published file carry an integer version
    other than the one this reader knows? A missing or non-integer version is
    not this: it keeps the ordinary rule (a non-integer one is an off-shape
    row, ignored)."""
    return any(isinstance(row, dict)
               and isinstance(row.get("version"), int)
               and not isinstance(row.get("version"), bool)
               and row["version"] != PUBLISHED_VERSION
               for row in rows)


def strict_published_row(row) -> bool:
    """The full shape a PUBLISHER may write (version 1, the only version known
    here): every field present and in its one shape. The fold reads leniently (D6 minimal rows still fold); the
    writer never emits anything but this."""
    if not isinstance(row, dict) or not _optional_shape_ok(row):
        return False
    order = row.get("order")
    ident = row.get("quarantine_id")
    event_id = row.get("event_id")
    return (isinstance(order, int) and not isinstance(order, bool)
            and row.get("version") == PUBLISHED_VERSION
            and isinstance(row.get("ts"), str)
            and isinstance(row.get("author"), str)
            and isinstance(event_id, str)
            and bool(_PUBLISHER_EVENT_RE.fullmatch(event_id))
            and isinstance(ident, str) and bool(_PUBLISHED_ID_RE.fullmatch(ident))
            and row.get("kind") in _PUBLISHED_KINDS
            and row.get("state") in _STATE_RANK
            and isinstance(row.get("value_key"), str)
            and bool(_PUBLISHED_KEY_RE.fullmatch(row["value_key"])))


def fold_published_quarantines(rows) -> frozenset:
    """The `(kind, value_key)` pairs ONE author's published file still claims.

    A row is `{kind, value_key, state}` plus optional `quarantine_id`,
    `order` and `event_id` (hashes and enums, never prose). Rows that are not
    objects, name a kind outside the item vocabulary, carry a value key that
    is not 8 to 64 lowercase hex characters, or state anything but `active`
    or `released` are ignored.

    Per quarantine id the rows sort by `(order, rank, event_id, line)` and the
    id is active when its last row says `active`; a row with no well-formed
    id is its own `(kind, value_key)` identity. A pair is active when ANY of
    its ids is: one author who quarantined the same text in two projects has
    two ids, and releasing one must not lift the other. A missing `order`
    reads 0, and so does one that is not a finite number; a row whose ts,
    event id, author or version is not its one shape is ignored. The caller
    unions the result across authors and files: a
    release retracts only its own author's claim. Pure: no I/O."""
    by_id: dict = {}
    for line, row in enumerate(rows):
        if not isinstance(row, dict) or not _optional_shape_ok(row):
            continue
        kind, key, state = row.get("kind"), row.get("value_key"), row.get("state")
        if not (isinstance(kind, str) and isinstance(state, str)
                and isinstance(key, str)):
            continue
        if (kind not in _PUBLISHED_KINDS or state not in _STATE_RANK
                or not _PUBLISHED_KEY_RE.fullmatch(key)):
            continue
        tid = row.get("quarantine_id")
        ident = (tid if isinstance(tid, str) and _PUBLISHED_ID_RE.fullmatch(tid)
                 else (kind, key))
        event_id = row.get("event_id")
        sort = (_published_order(row), _STATE_RANK[state],
                event_id if isinstance(event_id, str) else "", line)
        by_id.setdefault(ident, []).append((sort, kind, key, state))
    active: set = set()
    for entries in by_id.values():
        _sort, kind, key, state = max(entries, key=lambda e: e[0])
        if state == "active":
            active.add((kind, key))
    return frozenset(active)
