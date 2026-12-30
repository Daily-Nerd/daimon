"""Quote verification and outcome grounding, split out of `serializer` (#1587).

The transcript as the model saw it (rendered lines, message ids, speakers,
tool-result signals), the validation and sanitizing of the items the model
returns, and the two passes that judge them against that transcript:
`verify_quotes` and `ground_outcomes`. `serializer` conducts the run and calls
in here; this module never imports it.
"""

import logging
import re
from datetime import datetime, timezone

from .. import config, marks, normalize, provenance, schema, transcript
from . import field_table

log = logging.getLogger(__name__)


def _message_text(m) -> str:
    content = m.get("content", "")
    if isinstance(content, list):  # tool/multipart content -> flatten text parts
        content = " ".join(
            p.get("text", "") for p in content if isinstance(p, dict)
        )
    return content


def _message_id(m) -> str | None:
    """The host-stable per-message id transcript.py attached (#358), or None."""
    if not isinstance(m, dict):
        return None
    mid = m.get("id")
    if isinstance(mid, str) and mid.strip():
        return mid.strip()
    return None


def _message_said_by(m) -> str | None:
    """WHO said this message, as the host recorded it (#893), or None.

    Distinct from `role`, which is the transcript position (user/assistant).
    A long-lived host observing several people sets this per message; a host
    that has no such concept sets nothing and every item stays unattributed.
    """
    if not isinstance(m, dict):
        return None
    who = m.get("said_by")
    if isinstance(who, str) and who.strip():
        return who.strip()
    return None


def _render_line(i, m, content) -> str:
    """One message's transcript line — the per-message unit of every rendered
    surface (#831: factored out of _render_transcript so the stitching
    attribution can see EXACTLY the line verification matched against)."""
    role = m.get("role", "unknown")
    # #359: a failed tool result renders its error status inline — the
    # extractor must see WHICH way the signal points, not just that one
    # exists. The adapter distinguishes a call from a recorded result.
    if m.get("tool_call"):
        role = "tool call"
    elif m.get("tool_result") and m.get("tool_error"):
        role = f"{role} (error)"
    # #358: a bracketed [mN] marker names an identified message so the
    # extractor can cite where each verbatim quote came from. Id-less
    # messages (hosts without stable ids) render byte-identical to the
    # pre-#358 format — no marker, no behavior change.
    if _message_id(m) is not None:
        return f"[m{i + 1}] {role}: {content}"
    return f"{role}: {content}"


def _render_transcript(messages) -> str:
    return "\n\n".join(_render_line(i, m, _message_text(m))
                       for i, m in enumerate(messages))


def message_id_map(messages) -> dict[str, str]:
    """Rendered marker ("m3") -> host message id, for messages carrying one.

    Positional 1-based numbering over the FULL message list, matching the
    markers _render_transcript emits — stable under transcript growth for the
    unchanged prefix, which is what lets #48 cached chunk extractions keep
    citing valid markers."""
    out: dict[str, str] = {}
    for i, m in enumerate(messages or []):
        mid = _message_id(m)
        if mid is not None:
            out[f"m{i + 1}"] = mid
    return out


def message_texts_by_id(messages) -> dict[str, str]:
    """Host message id -> flattened message text, for id-scoped quote checks."""
    out: dict[str, str] = {}
    for m in messages or []:
        mid = _message_id(m)
        if mid is not None:
            out[mid] = _message_text(m)
    return out


def message_speakers_by_id(messages, session_speaker=None) -> dict[str, str]:
    """Host message id -> speaker, for messages the host attributed (#893).

    The host half of the `stated_by` join. It states a fact about an artifact
    it received ("message u1 came from ana"), never a claim about an item's
    content, which is what keeps this an observation rather than an assertion.
    Empty for hosts that record no speaker, the same degradation
    signal_message_ids has for hosts that surface no tool rows.

    #896: `session_speaker` is the host's out-of-band declaration that ONE
    person owns this whole session (config.session_speaker). Per message,
    precise first: a row's own `said_by` always wins; a USER row with none
    takes the session speaker; a non-user row with none is OMITTED. The role
    gate lives in what the map contains, on purpose. An item's bindings
    usually point at assistant messages (a verbatim quote is normally the
    assistant's words), so a session default applied blindly would put the
    human's name on the assistant's sentences, which is the misattribution
    the field exists to prevent. Leaving those ids out makes derive_stated_by's
    unanimity rule refuse any item that cites one, with no new branch there."""
    fallback = None
    if isinstance(session_speaker, str) and session_speaker.strip():
        fallback = session_speaker.strip()
    out: dict[str, str] = {}
    for m in messages or []:
        mid = _message_id(m)
        if mid is None:
            continue
        who = _message_said_by(m)
        if (who is None and fallback is not None
                and transcript.authored_by_of(m) == transcript.PERSON):
            who = fallback
        if who is not None:
            out[mid] = who
    return out


def speaker_line_count(messages) -> int:
    """User rows whose speaker came from the host's declared line (#925), the
    loader's `speaker_line` flag. Logged once per capture so a host whose line
    shape changes sees the count drop instead of a silent return to absent."""
    return sum(1 for m in messages or []
               if isinstance(m, dict) and m.get("speaker_line") is True)


def note_speaker_lines(messages) -> int | None:
    """Log the per-capture speaker-line count when the host declared a
    delimiter; None (and silence) otherwise, so undeclared installs never see
    the line. `daimon stats` sums the logged counts lifetime (#925)."""
    if config.speaker_line_delimiter() is None:
        return None
    n = speaker_line_count(messages)
    log.info("speaker line: %d user row(s) attributed by the host's "
             "declared line", n)
    return n


def signal_message_ids(messages) -> set[str]:
    """Host ids of signal-bearing messages: tool results (#359).

    Keyed on the `tool_result` flag transcript.py sets, never on the role
    string — a markdown transcript's "tool:" role row has no tool payload
    behind it and must not count as evidence. Attempts and blanked self-output
    are never witnesses."""
    out: set[str] = set()
    for m in messages or []:
        if not (isinstance(m, dict) and m.get("tool_result")) or m.get("daimon_output"):
            continue
        mid = _message_id(m)
        if mid is not None:
            out.add(mid)
    return out


def _item_reason(item) -> str | None:
    """None when the item is valid, else WHICH predicate rejected it (#555).

    Names the predicate only. Never the item's text, quote, or trust value —
    the reason is logged verbatim and the payload is exactly what the boundary
    is refusing to vouch for.

    #827: the predicates (and their exact strings — they ship in
    SchemaValidationError and the #743 retry note) are generated from
    field_table.ITEM_RULES, the declarative source of truth this function's
    hand-written checks moved into. The per-predicate history lives on the
    table rows: #134 (present-but-null text crashed briefing.render — reject
    at the boundary; empty str stays valid, active_topic MAY carry empty
    text), D-006 (a verbatim claim without a real quote is an unpinned
    claim), F4/#527 (because), and the anchored_to shape.
    """
    return field_table.item_reason(item)


def _valid_item(item) -> bool:
    return _item_reason(item) is None


def iter_items(checkpoint):
    """Yield every schema item dict in a checkpoint: active_topic plus the five
    item lists, exactly the fields schema.ITEM_FIELDS declares (#146). Single
    source for cross-cutting per-item passes (#126) — store's first_seen
    stamping and sanitize_importance both walk exactly this set. The walk
    itself is `schema.iter_items` (tolerant of absent keys and non-dict
    entries: torn/legacy checkpoints, and contradictions_flagged whose item
    shape varies); this is its items-only view."""
    for _field, item in schema.iter_items(checkpoint):
        yield item


def sanitize_importance(checkpoint) -> None:
    """Normalize LLM-emitted `importance` in place: ints clamp to 1..10, anything
    else (strings, floats, bools, None) is dropped. Malformed importance must
    NEVER fail a serialize — a new failure class here would recreate the #119
    heal-starvation incident for a purely advisory field."""
    # #827: the 1..10 clamp and the drop-everything-else disposition are
    # generated from field_table's `importance` row — the same row the
    # published schema document renders for consumers.
    for item in iter_items(checkpoint):
        field_table.normalize_field(item, "importance")


def sanitize_scene(checkpoint) -> None:
    """Normalize LLM-emitted `scene` (#317) in place: strings are stripped and
    capped at _SCENE_MAX_CHARS; anything else (lists, dicts, numbers, None,
    empty/whitespace) is dropped. Same philosophy as sanitize_importance: a
    malformed advisory field must NEVER fail a serialize — and it runs flag or
    no flag, because a model can hallucinate the key without being asked."""
    # #827: strip/cap/drop dispositions generated from field_table's `scene`
    # row (its max_chars is pinned equal to _SCENE_MAX_CHARS by test).
    for item in iter_items(checkpoint):
        field_table.normalize_field(item, "scene")


def validation_reason(checkpoint) -> str | None:
    """None when the checkpoint is valid, else WHICH predicate rejected it.

    Light validation: required keys + trust-class integrity (D-006). Not full
    JSON-schema validation — just enough to refuse garbage before storing.

    Contract: active_topic MAY have empty text (sessions without a single clear
    topic); briefing.render() skips the empty section. Trust rules still apply.

    #555: the bool this used to return threw away the one fact a failure is
    diagnosed by. The causes are not equivalent — a bad trust class means the
    model ignored an instruction, a verbatim item with no quote means D-006
    caught a genuinely unpinned claim (the machinery working), a non-str text
    means junk arrived from upstream. Predicate order is unchanged, so the
    accept/reject verdict is byte-identical to the bool version.

    #827: generated from field_table.ENVELOPE_RULES — the declarative source
    of truth the hand-written section walk moved into, and the same rows the
    published schema document renders. Predicate order and reason strings
    are pinned byte-identical by tests/test_field_table.py (matrix) and
    tests/test_field_table_corpus.py (the real on-disk corpus).
    """
    return field_table.checkpoint_reason(checkpoint)


def validate(checkpoint) -> bool:
    """True when the checkpoint passes validation_reason()'s predicates."""
    return validation_reason(checkpoint) is None


# ---- #358: verbatim items bind to transcript message ids ----
#
# Capture-time binding: the extractor cites, per verbatim item, the [mN]
# marker of the message its quote came from (rule 19). The parse boundary
# below translates markers to host ids and drops anything the actual
# transcript cannot vouch for — the same code-owned-key discipline as
# #292/#295, one level down: the model proposes, only ids the code resolved
# survive. Ids ride inside the item payload, so receipts cover them with no
# receipt-machinery change.

SOURCE_IDS_KEY = "source_message_ids"


def derive_stated_by(checkpoint, speakers) -> None:
    """Fill each item's `stated_by` from its validated bindings (#893).

    Runs AFTER sanitize_source_ids (so every id is one the transcript vouched
    for) and AFTER strip_code_owned_keys (so a model-supplied value is already
    gone and cannot survive by being right). daimon owns this join: the host
    supplies message-to-speaker, the code supplies item-to-message, and neither
    side ever asserts the other's half.

    ABSENT MEANS UNKNOWN, and ambiguity counts as absent. An item whose
    bindings name two different speakers, or name one speaker and one unknown
    message, gets nothing: picking a winner would manufacture exactly the
    misattribution the field exists to prevent. Only unanimous, fully-known
    attribution is recorded.

    Never fatal, same philosophy as sanitize_source_ids: an advisory field must
    never fail a serialize."""
    if not isinstance(speakers, dict) or not speakers:
        return
    for item in iter_items(checkpoint):
        ids = item.get(SOURCE_IDS_KEY)
        if not isinstance(ids, list) or not ids:
            continue
        named = {speakers.get(i) for i in ids if isinstance(i, str)}
        # A single non-None speaker across every binding, or nothing. `None` in
        # the set means one cited message had no recorded speaker, which makes
        # the whole attribution partial and therefore unknown.
        if len(named) == 1:
            who = named.pop()
            if isinstance(who, str) and who:
                item["stated_by"] = who


def sanitize_source_ids(checkpoint, id_map, signal_ids=frozenset()) -> None:
    """Validate model-emitted source message ids in place (#358).

    `id_map` maps rendered markers ("m3") to host message ids
    (message_id_map). Per item: a bare string becomes a one-entry list;
    marker entries (brackets tolerated) translate to their host id; entries
    already equal to a known host id pass through (merged/cached partials);
    everything else — unknown ids, non-strings, ids on inferred or
    quote-less items — is dropped, and the key is removed when nothing valid
    remains. Same never-fatal philosophy as sanitize_importance: an advisory
    field must never fail a serialize. Callers with no transcript to
    validate against (cli's #23 write-checkpoint path) pass {} — every
    claimed binding drops.

    #359 widens "bindable" by exactly one case: an id resolving into
    `signal_ids` (host ids of tool-result messages, signal_message_ids) is a
    SIGNAL pointer — an outcome claim's evidence — and is kept on ANY item,
    inferred and quote-less included. Non-signal ids on inferred items still
    drop: the quote-binding rule is unchanged."""
    id_map = id_map or {}
    signal_ids = set(signal_ids or ())
    known_hosts = set(id_map.values())
    for item in iter_items(checkpoint):
        if SOURCE_IDS_KEY not in item:
            continue
        raw = item[SOURCE_IDS_KEY]
        if isinstance(raw, str):
            raw = [raw]
        out: list[str] = []
        quote = item.get("quote")
        bindable = (item.get("trust") == "verbatim"
                    and isinstance(quote, str) and quote.strip())
        if isinstance(raw, list):
            for entry in raw:
                if not isinstance(entry, str):
                    continue
                marker = entry.strip().strip("[]")
                host = id_map.get(marker)
                if host is None and entry.strip() in known_hosts:
                    host = entry.strip()
                if host is None or host in out:
                    continue
                if bindable or host in signal_ids:
                    out.append(host)
        if out:
            item[SOURCE_IDS_KEY] = out
        else:
            del item[SOURCE_IDS_KEY]


def scoped_haystack(item, texts_by_id, exclude=frozenset()) -> str | None:
    """The id-scoped haystack for an item's bound message(s), or None.

    None means "no usable binding" — ids absent, or ANY cited id missing from
    `texts_by_id` (old checkpoints, moved/truncated transcripts, carried
    items from another session) — and the caller falls back to the
    whole-transcript scan, exactly today's behavior. An unresolvable id is
    not a disproven one.

    `exclude` (#359): ids to leave OUT of the haystack — verify_quotes passes
    the session's signal ids, because a tool-result pointer asserts "this
    evidences the outcome", not "the quote lives here". An item whose cited
    ids are ALL excluded has no quote-source claim at all -> None."""
    ids = item.get(SOURCE_IDS_KEY) if isinstance(item, dict) else None
    if not (isinstance(ids, list) and ids and texts_by_id):
        return None
    ids = [i for i in ids if not (isinstance(i, str) and i in exclude)]
    if not ids:
        return None
    # #831 finding 8: a duplicated citation must not duplicate its message's
    # text in the haystack — a quote repeating a sentence could otherwise
    # verify against the duplication artifact, and the verification view
    # would disagree with the receipt's deduped message_ids. First
    # occurrence wins; non-str entries keep their existing behavior (the
    # text lookup below refuses the whole binding).
    seen: set = set()
    deduped = []
    for i in ids:
        if isinstance(i, str):
            if i in seen:
                continue
            seen.add(i)
        deduped.append(i)
    parts = []
    for mid in deduped:
        text = texts_by_id.get(mid) if isinstance(mid, str) else None
        if text is None:
            return None
        parts.append(text)
    return "\n\n".join(parts)


# ---- #125: deterministic verbatim-quote verification ----
#
# The `verbatim` trust class promises the quote appears in the transcript, but
# nothing ever checked it — it was LLM self-report. These functions verify at
# serialize time, against the SAME rendered text the extractor read, using a
# fixed normalization stack ("tier f", measured in #125): the checker must be
# dumber than the thing it checks, so it is pure string ops, no LLM.

_MIN_FRAGMENT = 8   # an ellipsis fragment shorter than this after normalization
                    # is too generic to pin — dropped (a quote with none left is
                    # unverifiable, which fails conservatively).
_ELLIPSIS_RE = re.compile(r"\.\.\.|…")
_REDACTED_RE = re.compile(r"\[redacted:[^\]]*\]")
# Leading list markers ("- ", "* ", "1. ") anchored per line, stripped before
# whitespace folding collapses the newlines they depend on.
_LIST_MARKER_RE = re.compile(r"^[ \t]*(?:[-*+]\s+|\d+\.\s+)", re.MULTILINE)
_MD_MARKER_RE = re.compile(r"[*`_~]")
_WS_RE = re.compile(r"\s+")
# Unicode punctuation folded to its ASCII look-alike before any stripping:
# extraction models routinely swap curly/straight quote glyphs and dash widths
# inside otherwise byte-faithful quotes (#208). U+2026 (…) is deliberately NOT
# folded — quote_matches splits the RAW quote on it as an elision marker before
# fragments reach this normalization.
_PUNCT_FOLD = str.maketrans({
    "‘": "'", "’": "'",   # curly single quotes / apostrophe
    "“": '"', "”": '"',   # curly double quotes
    "–": "-", "—": "-",   # en dash / em dash
    "\u00a0": " ",             # non-breaking space (escaped: invisible in source)
})
# List markers that survive line-anchored stripping because they sit mid-string
# (a quote reflowing "- item" list lines into one line, #208). After whitespace
# folding, a marker token is one bounded by spaces (or string start) — bounding
# keeps hyphenated words ("re-verify") and decimals ("3.14") intact.
_INLINE_MARKER_RE = re.compile(r"(?:^|(?<= ))(?:[-*+]|\d+\.) ")


def _normalize_for_match(text: str) -> str:
    """Tier-f normalization shared by both sides of a quote match: fold unicode
    punctuation look-alikes to ASCII, strip markdown markers (list markers +
    emphasis chars) BEFORE folding whitespace so `**text**` equals `text`, then
    collapse whitespace, strip the space-bounded list markers the fold exposes
    mid-string, and casefold. Applied identically to quote and haystack, so
    symmetric folding/stripping never manufactures a match the raw text
    wouldn't support under the same fold."""
    text = text.translate(_PUNCT_FOLD)
    text = _LIST_MARKER_RE.sub("", text)
    text = _MD_MARKER_RE.sub("", text)
    text = _WS_RE.sub(" ", text).strip()
    text = _INLINE_MARKER_RE.sub("", text)
    return text.casefold()


def quote_matches(quote, haystack) -> bool:
    """True when `quote` appears in `haystack` under tier-f normalization.

    Splits the quote on ellipsis into ordered fragments (an author eliding a
    span), drops fragments shorter than _MIN_FRAGMENT chars after normalization,
    and requires every surviving fragment to appear IN ORDER — each searched
    from the previous fragment's match end. A quote left with no usable fragment
    is unverifiable and returns False (conservative: never auto-pass).

    A `[redacted:...]` marker is a fragment boundary, exactly like an ellipsis
    (#505). Stored quotes are redacted at capture while the transcript still
    holds the real secret, so the marker stands where bytes we cannot reproduce
    used to be — the same situation as an elided span. DELETING it instead
    (the pre-#505 behavior) joined two spans that are not adjacent in the
    source, so any quote with a secret in the MIDDLE could never match: the
    contract the docstring described was only ever met at the quote's edges."""
    if not isinstance(quote, str) or not isinstance(haystack, str):
        return False
    fragments = _quote_fragments(quote)
    if not fragments:
        return False
    return _fragments_in_order(fragments, _normalize_for_match(haystack))


def _quote_fragments(quote: str) -> list:
    """The ordered, normalized, length-filtered fragments quote_matches scans
    for — split on ellipsis and redaction markers (#505). Factored out (#829)
    so stitching attribution replays the SAME fragment view the matcher used,
    never a second parse that could drift."""
    fragments = []
    for raw in _ELLIPSIS_RE.split(quote):
        for piece in _REDACTED_RE.split(raw):
            frag = _normalize_for_match(piece)
            if len(frag) >= _MIN_FRAGMENT:
                fragments.append(frag)
    return fragments


def _fragments_in_order(fragments, hay: str) -> bool:
    """Every fragment appears in `hay` IN ORDER, each searched from the
    previous fragment's match end — quote_matches' scan, over an
    already-normalized haystack."""
    pos = 0
    for frag in fragments:
        idx = hay.find(frag, pos)
        if idx < 0:
            return False
        pos = idx + len(frag)
    return True


def _attribution_views(rows) -> tuple:
    """(per_message, role_joins) attribution haystacks from (role, raw_text)
    rows in transcript order: each message's raw view normalized alone, and
    each role's raw views joined with the verification surfaces' own "\\n\\n"
    and THEN normalized (#831: join-then-normalize, the same convention
    scoped_haystack and stripped_transcript render with, so seam behavior is
    exactly what the matcher itself would accept — never a seam the join
    convention manufactured or destroyed)."""
    per_message = [(role, _normalize_for_match(text)) for role, text in rows]
    by_role: dict = {}
    for role, text in rows:
        by_role.setdefault(role, []).append(text)
    role_joins = {role: _normalize_for_match("\n\n".join(texts))
                  for role, texts in by_role.items()}
    return per_message, role_joins


def _stitching_flags(fragments, per_message, role_joins) -> dict | None:
    """The #829 stitching record for a VERIFIED quote, or None when
    attribution is impossible (no usable fragments, or no per-message text
    survived stripping). `fragments` is the SAME parsed fragment list the
    match used (#831: passed in, never re-split); `per_message`/`role_joins`
    come from _attribution_views over the views verification vouched
    against.

    Necessity semantics, deliberately: a flag is True only when NO single
    message (cross_message) or no single role's messages, joined in
    transcript order (cross_role), can account for every matched fragment —
    never merely because the flat-haystack scan happened to satisfy a
    fragment across a boundary it did not need to cross. Which occurrence a
    flat scan matched is ambiguous by construction; whether ONE message
    could have said the whole quote is not. cross_message=False is NOT
    short-circuited into cross_role=False: containment of one message's
    normalized view inside its role's join-then-normalized haystack is
    near-certain but not provable across every seam normalization, and the
    joins are cached, so both are computed. Recording only: rule 17
    (SERIALIZE_SYS) stays doctrine, verification outcomes are untouched, and
    the follow-up enforcement is gated on the violation rate this measures
    (#829)."""
    usable = [norm for _role, norm in per_message if norm]
    if not fragments or not usable:
        return None
    cross_message = not any(
        _fragments_in_order(fragments, norm) for norm in usable)
    cross_role = not any(
        _fragments_in_order(fragments, join)
        for join in role_joins.values() if join)
    return {"cross_message": cross_message, "cross_role": cross_role}


def _scan_roles(fragments, per_message, role_joins) -> list | None:
    """The message roles behind a transcript-scan verified quote (#1237), or
    None when attribution is impossible (the same None _stitching_flags
    returns: no usable fragments, or no per-message text survived
    stripping).

    A flat scan names no row, so the row it "matched" is ambiguous by
    construction (see _stitching_flags). What is not ambiguous is which
    channels can account for the quote, and that is what is recorded, at
    the narrowest level that accounts for every fragment, in the same order
    the stitching verdict asks its questions:

    1. every role with ONE message that holds the whole quote (the quote
       was said in that channel; two channels here means both said it, an
       echo across channels, and the stats fold reads it as mixed);
    2. failing that, every role whose messages joined in transcript order
       hold the whole quote (a quote stitched across turns of one channel);
    3. failing that, a quote stitched across channels: every role with a
       message that holds at least one fragment, the channels the pieces
       came from. The item is demoted by #974 in this case; the roles say
       where the pieces were found.

    None, never an empty list, when no row holds even one fragment on its
    own (a fragment that only matched across a line seam): the receipt
    stays roles-less and the stats fold reports it beside the mix.

    This is why a quote of tool output can report `tool` at all: every
    shipped parser flags its tool rows `tool_result`, #359 keeps those ids
    out of quote bindings, so such a quote always verifies by scan. The
    same path is what gives `daimon serialize <file>` quotes a role, since
    file transcripts carry no message ids."""
    usable = [(role, norm) for role, norm in per_message if norm]
    if not fragments or not usable:
        return None
    singles = {role for role, norm in usable
               if _fragments_in_order(fragments, norm)}
    if singles:
        return sorted(singles)
    joins = {role for role, join in role_joins.items()
             if join and _fragments_in_order(fragments, join)}
    if joins:
        return sorted(joins)
    touched = {role for role, norm in usable
               if any(frag in norm for frag in fragments)}
    return sorted(touched) if touched else None


# ---- #440: daimon's own injected output is not a witness ----
#
# The recall hook (`daimon recall: prior work — ...`) and the SessionStart
# briefing (`DAIMON BRIEFING ...`) print INTO the host's transcript, and
# transcript.py flattens hook stdout byte-identically into the user turn that
# carried it — under the SAME message id as the user's own prose (whole-turn
# granularity, #358). A quote copied out of that echo used to pass
# verification and store as trust="verbatim", quote_verified: true: a PRIOR
# session's item laundered as freshly witnessed in THIS one.
#
# The strip is applied to the verification haystacks ONLY. `_render_transcript`
# deliberately keeps feeding the extractor the raw text: the brief legitimately
# informs the model, and #48 chunk-cache keys derive from the chunk text, so
# stripping there would invalidate every cached extraction on every install.
# The laundering happens at verification, so it is fixed at verification.

# Injected scaffolding rides inside user turns wrapped in <system-reminder>.
# Quoting it back is daimon vouching for its own output (the self-reference
# loop, parked 07-15).
_SYSTEM_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>",
                                 re.DOTALL | re.IGNORECASE)
# Line-scoped: a recall injection is exactly one line and never spans a
# newline, so a genuine user sentence on the next line keeps its witness.
_RECALL_LINE_RE = re.compile(r"daimon recall: prior work —[^\n]*")
# Message-scoped: the briefing is a multi-line render with no terminator, so
# everything from its first marker to the end of the MESSAGE goes. Either
# marker fires on its own — a host that swallows the hook's `DAIMON BRIEFING`
# header still emits the render's own first line. A deliberate
# over-approximation: over-stripping costs a downgrade to inferred,
# under-stripping mints a false `verbatim`, and only one of those is a
# security bug.
def _greeting_pattern(greeting: str) -> str:
    # The greeting text is defined once, in marks; a host that re-typesets the
    # apostrophe still has to match.
    return re.escape(greeting).replace("'", "['’]")


# The baton block leads a briefing, above the greeting, so its title is a
# marker too: an agent's baton text must not survive as a witness because the
# strip started at the greeting below it.
_HANDOFF_HEAD = (re.escape(marks.HANDOFF_LEAD) + "(?:"
                 + re.escape(marks.HANDOFF_BY_HUMAN) + "|"
                 + re.escape(marks.HANDOFF_BY_AGENT) + "), ")

_BRIEF_HEAD_RE = re.compile(
    "(?:DAIMON BRIEFING |" + _HANDOFF_HEAD + "|"
    + "|".join(_greeting_pattern(g)
               for g in (marks.GREETING, *marks.LEGACY_GREETINGS))
    + ").*", re.DOTALL)

# Code-owned, absent-never-False (#292 discipline, same as `grounded`): set
# only where verify_quotes proves the quote lives in injected output and
# nowhere else, so `verification_rejections` can ledger it under its own
# reason code and the echo rate becomes an endogenous measurement.
ECHO_ONLY_KEY = "quote_echo_only"


def strip_injected(text: str) -> str:
    """`text` minus daimon's own injected spans — ONE message's text.

    The briefing rule truncates to end of string, which is end of MESSAGE by
    contract: every caller hands this a single message body. The
    whole-transcript haystack goes through `stripped_transcript`, which strips
    per message and re-renders, so a briefing never swallows the turns after
    it. Non-str input yields "" — an unusable haystack fails closed."""
    if not isinstance(text, str):
        return ""
    text = _SYSTEM_REMINDER_RE.sub(" ", text)
    text = _RECALL_LINE_RE.sub("", text)
    return _BRIEF_HEAD_RE.sub("", text)


def daimon_output_ids(messages) -> set:
    """Ids of rows transcript.py flagged as daimon's own tool output (#512):
    a tool result born from a daimon invocation (CLI or MCP), resolved by
    provenance at parse time. Verification must never read these as
    witnesses — same principle as strip_injected, keyed on the invocation
    instead of the render shape, so every daimon subcommand present or
    future is covered without pattern enumeration."""
    return {mid for m in (messages or [])
            if isinstance(m, dict) and m.get("daimon_output")
            and (mid := _message_id(m)) is not None}


def extraction_messages(messages):
    """Messages as the EXTRACTOR should see them: daimon's own tool output
    blanked (#577).

    Until this existed the two halves disagreed. `stripped_transcript` blanked
    a `daimon_output` row so quote verification could not accept daimon as a
    witness for its own claim, while the extractor kept reading the same rows
    raw. Verification is quote-scoped, so an item could carry a real assistant
    sentence in `quote` and daimon's own output in `text`/`because`/`scene`,
    and arrive at `verbatim` with content the defense was built to keep out.
    Measured on #575's guard: one derived belief was correctly downgraded to
    `inferred`, one derived decision landed `verbatim`.

    Blanked, never dropped: `[mN]` markers are positional over the full list,
    so removing a row would renumber every later citation.

    What this costs, measured rather than assumed. Chunk-cache keys derive from
    chunk text (#48), so blanking shifts chunk boundaries and invalidates
    entries: 28.6% of chunks over 1,166 real transcripts, against a cache that
    reaps itself every `chunk_cache_days` (3). It is a one-time re-extraction
    of a store that fully rotates twice a week.

    What it does NOT cost: content. Of 616 items across 12 checkpoint chains,
    156 had text appearing verbatim in the brief rendered from their own prior
    checkpoint, and 156 of 156 were already stored in that bucket. Nothing here
    is the only copy of anything. Carry works off checkpoint data, not off the
    extractor's input, so carried items are untouched either way.

    Open and deliberately not claimed: whether the brief as CONTEXT helps the
    extractor interpret the session's own content. Substring matching cannot
    see reworded reuse, and no retrospective can measure a context effect.
    """
    return [dict(m, content="") if isinstance(m, dict) and m.get("daimon_output")
            else m for m in (messages or [])]


def stripped_transcript(messages) -> str:
    """`_render_transcript`'s text with every message's injected spans removed
    — the whole-transcript VERIFICATION haystack (#440).

    Renders shallow message copies whose flattened text has been stripped, so
    markers, role labels and joins stay byte-identical to the haystack
    verification read before this fix: only the injected bytes go missing.
    #512: a daimon-output tool row is BLANKED, never dropped — [mN] markers
    are positional over the full list and a dropped row would renumber every
    later citation.

    No non-dict guard on purpose: `serialize_strict` renders the SAME list
    through `_render_transcript` before verification runs, and that raises on
    any non-dict row — so a message list that reaches here has already proven
    itself dict-shaped. A guard would only move a crash that already
    happened.

    #831: derived from stripped_message_views — the ONE per-message builder
    every verification surface (this haystack, the id-scoped map, and the
    #829 stitching attribution) reads, so the surfaces cannot hand-sync
    apart."""
    return "\n\n".join(
        line for _mid, _role, _text, line in stripped_message_views(messages))


def stripped_message_views(messages) -> list:
    """Per-message stripped views: [(mid, role, text, line)] in transcript
    order — the ONE builder behind every per-message verification surface
    (#831 review). `text` is the bare stripped flattened text (what
    message_texts_by_id + strip_injected produced for the id-scoped checks);
    `line` is the message's rendered transcript line with the SAME stripping
    applied (what stripped_transcript joins into the whole-transcript
    haystack). The #829 stitching attribution reads these same views, so its
    verdicts are computed against exactly what verification witnessed —
    never a third hand-synced spelling of the strip.

    `role` is str()-coerced: the render path tolerates any role shape via
    f-string, and attribution GROUPS by role, so grouping must tolerate it
    the same way instead of raising on an unhashable value at
    receipt-stamping time. #512: a daimon-output row is blanked, never
    dropped. Same no-non-dict-guard contract as stripped_transcript."""
    views = []
    for i, m in enumerate(messages or []):
        text = ("" if m.get("daimon_output")
                else strip_injected(_message_text(m)))
        views.append((_message_id(m), transcript.channel_of(m), text,
                      _render_line(i, m, text)))
    return views


def verify_quotes(checkpoint, transcript_text: str, messages=None, *,
                  source_ref=None, transcript_hash=None, now=None) -> int:
    """Verify every verbatim item's quote against the rendered transcript, in
    place (#125). On a hit the item gets `quote_verified: true` AND a
    `last_verified` ISO-8601 UTC stamp (#215: the staleness-budget's freshest
    signal — a carried item's world-check age is measured from here). On a
    miss it is downgraded to trust="inferred" with `quote_verified: false` and
    the downgrade is logged (count + content hash — never the text: the line
    lands in serialize.log, which is exempt-no-plaintext; #141, #616). Items
    already trust="inferred" are left untouched — no stamp, either field.
    Runs ONCE at serialize, PRE-redaction, so the quote is still the raw text
    (a quote whose secret redaction will later mask still verifies here
    against the raw rendered text). Returns the count of quotes that FAILED
    the byte check — never the #974 stitching demotions, which passed it (see
    stamp_receipt) and are logged on their own line.

    #358: when `messages` is given, an item bound to source message id(s) is
    checked against JUST those messages first — resolve id, compare bytes. A
    scoped hit keeps the binding; a scoped MISS falls back to the
    whole-transcript scan so the verdict is byte-identical to today's, but a
    real-quote-in-the-wrong-message binding (scar #10's item-identity
    ambiguity, disproven direction) is dropped rather than stored as false
    provenance. Unresolvable ids (not in `messages`) are not disproven —
    fallback rules, binding left alone. Without `messages` (legacy two-arg
    callers) bindings are neither used nor touched.

    `last_verified` is checkpoint-append-only by design (#215): it is stamped
    ONLY here, at serialize time. No other code path may rewrite it — user
    resolve/reverify actions live in events.jsonl and are folded in at READ
    time (briefing.stamp_stale_carried), never written back onto the item.

    No injected `now` here (unlike briefing.build's now=None idiom): this
    function's signature is called from exactly one production site
    (serialize_strict, itself not now-aware), and datetime.now(...) inline
    matches store.append_event's own stamping idiom (store.py) rather than
    threading a new param through a call chain that has no other use for
    it.

    #440: both haystacks are stripped of daimon's OWN injected output first
    (see strip_injected) — a quote copied out of a recall line or a briefing
    block is an echo, not a witness, and must never earn `verbatim`. A miss
    is re-checked against the unstripped text so an echoed quote is ledgered
    under `echo-only` rather than the generic absent-quote reason.

    #829: every verified receipt additionally records a `stitching` verdict —
    whether the matched fragments could have come from one message / one role
    (_stitching_flags' necessity semantics) — when `messages` provides a
    per-message view.

    #974 is the enforcement that record was gated on. A verified quote whose
    verdict carries either flag is DEMOTED to trust="inferred": rule 17's
    no-stitching doctrine (SERIALIZE_SYS) now binds the tag. The outcome is
    untouched — the receipt still says `verified`, `quote_verified` stays
    True, the quote and its binding survive — because the bytes WERE
    witnessed and only the one-contiguous-span claim was not. An absent
    verdict is unknown and never demotes."""
    # #440: the RAW pair survives alongside the stripped haystacks, read on
    # the failure path only — to tell an echoed quote from an absent one.
    # #512: daimon-output tool rows are blanked in the STRIPPED map (their
    # bytes are daimon's own, not a witness) but kept raw, so a quote living
    # only there downgrades under the honest `echo-only` reason code.
    # #831: both stripped surfaces derive from stripped_message_views — ONE
    # strip pass, and the same views the stitching attribution reads.
    raw_texts_by_id = message_texts_by_id(messages) if messages else {}
    views = stripped_message_views(messages) if messages else []
    texts_by_id = {mid: text for mid, _role, text, _line in views
                   if mid is not None}
    haystack = ("\n\n".join(line for _mid, _role, _text, line in views)
                if messages else strip_injected(transcript_text))
    # #359: signal pointers (tool-result ids) are outcome evidence, not
    # quote-source claims — they never scope the quote check, and a scoped
    # MISS must not execute them for the quote-id's crime.
    signals = signal_message_ids(messages) if messages else set()
    downgraded = echoed = stitched = 0
    digest = provenance.source_digest(transcript_hash, transcript_text)
    # #604: ONE stamp for the whole pass, threaded from the caller's clock —
    # the session-end stamp `created` also uses. Reading the wall clock per
    # item made two captures of the same transcript differ whenever they
    # straddled a second boundary (the capture-parity flake), and left a
    # re-serialize unable to reproduce its own receipts. Scar 0016's rule:
    # a now-consumer takes the clock, it does not fetch one. Wall clock
    # stays the fallback for callers with no transcript stamp to thread.
    stamp = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # #829/#831: stitching attribution, derived lazily from the SAME
    # per-message views the verification haystacks above are built from,
    # per path: a transcript-scan hit matched the rendered LINES, a scoped
    # hit matched the bare cited TEXTS. Role haystacks join in TRANSCRIPT
    # order (never citation order — byte-identical quotes must get
    # byte-identical verdicts) with the surfaces' own "\n\n" join. A session
    # with no verbatim hit never pays the normalization pass. Without
    # `messages` there is no per-message view, so receipts stay
    # stitching-less — absent = unknown, the project convention.
    view_at = {mid: idx for idx, (mid, _r, _t, _l) in enumerate(views)
               if mid is not None}
    scan_attr: tuple | None = None

    def _scan_attribution():
        nonlocal scan_attr
        if scan_attr is None:
            scan_attr = _attribution_views(
                [(role, line) for _mid, role, _text, line in views])
        return scan_attr

    def _scoped_attribution(ids):
        rows = [views[i] for i in sorted({view_at[mid] for mid in ids
                                          if mid in view_at})]
        return _attribution_views(
            [(role, text) for _mid, role, text, _line in rows])

    def _binding_roles(ids):
        # #1237: the roles behind a message-ids binding, read off the SAME
        # views the scoped check matched against, so the receipt's roles and
        # its message_ids describe one set of messages. Sorted and
        # de-duplicated here, once, at the only place the ids resolve; stats
        # reads the receipt and never re-opens a transcript. Role is the
        # message channel (user, assistant, tool), not a human identity.
        #
        # Indexed, not filtered: a message-ids binding is stamped only after
        # scoped_haystack resolved EVERY cited id in texts_by_id, and
        # texts_by_id and view_at are built from the same views with the same
        # `mid is not None` rule, so an id that fails to resolve here is a
        # broken invariant and raises, rather than silently shrinking the
        # list to one the validator then refuses (which would drop the whole
        # receipt from a quote_verified item without a word in the log).
        return sorted({views[view_at[mid]][1] for mid in ids})

    def stamp_receipt(item, outcome, checked_at, binding_mode, message_ids=()):
        # #831 finding 10: stitching is derived HERE, keyed on the outcome,
        # fully self-contained — the fragments are re-parsed from the item's
        # own quote with the same _quote_fragments parse the match used, so
        # no call site can opt out or silently shrink the measurement
        # denominator by forgetting an argument. The re-parse is a few regex
        # splits on one short quote, once per verified receipt; the costly
        # haystack normalization is what the attribution caches hold.
        #
        # #1237: the roles ride the same two branches. A message-ids binding
        # reads them off its ids; a transcript-scan binding, which names no
        # message, reads them off the scan's own attribution views, the
        # necessity semantics _stitching_flags already applies (see
        # _scan_roles). Without `messages` there is no per-message view and
        # the receipt stays roles-less: absent = cannot tell.
        nonlocal stitched
        stitching = None
        roles = None
        if outcome == "verified" and messages:
            fragments = _quote_fragments(item.get("quote") or "")
            if binding_mode == "message-ids":
                per_message, role_joins = _scoped_attribution(message_ids)
                roles = _binding_roles(message_ids)
            else:
                per_message, role_joins = _scan_attribution()
                roles = _scan_roles(fragments, per_message, role_joins)
            stitching = _stitching_flags(fragments, per_message, role_joins)
        receipt = provenance.quote_receipt(
            source_ref, digest, outcome=outcome, checked_at=checked_at,
            binding_mode=binding_mode, message_ids=message_ids,
            stitching=stitching, roles=roles)
        if receipt is not None:
            item["quote_provenance"] = receipt
        # #974: rule 17 says a verbatim quote is ONE contiguous span of ONE
        # message. #829 measured the violation and left the tag alone; this
        # is where the tag finally answers to the rule.
        #
        # Demote, never drop: the text, the quote, the binding and the
        # receipt are all left exactly as recorded, and `quote_verified`
        # stays True — the BYTES were witnessed, and only the contiguity
        # claim `verbatim` carries was not. Flipping quote_verified would
        # file this under `quote-not-in-transcript` in the rejection ledger
        # (verification_rejections), a fabrication reason code a witnessed
        # quote does not belong to. Same shape as ground_outcomes' downgrade,
        # which also keeps the quote and moves only the class.
        #
        # Keyed on the VERDICT, not on the stored receipt: a source_ref
        # quote_receipt refuses leaves the stitching fact just as true, and
        # keeping `verbatim` there would mint the false tag this exists to
        # stop. Absent stitching (pre-D-019, transcript-less, attribution
        # impossible) is UNKNOWN and never demotes.
        if stitching and (stitching["cross_message"]
                          or stitching["cross_role"]):
            item["trust"] = "inferred"
            stitched += 1
            # Content hash, never the text (#616): this line lands in
            # serialize.log, which is declared exempt-no-plaintext.
            log.warning("quote verification: downgraded verbatim->inferred "
                        "(stitched across %s) (content hash %s)",
                        "speakers" if stitching["cross_role"] else "turns",
                        normalize.content_key(item.get("text") or ""))
    # The model never gets a vote on the echo verdict (#292 discipline, same
    # as `grounded`): any model-emitted value is dropped before the
    # checker re-derives it.
    for item in iter_items(checkpoint):
        item.pop(ECHO_ONLY_KEY, None)
        item.pop("quote_provenance", None)
    # #831: the whole-transcript haystacks are constant across items —
    # normalize each once, not once per verbatim item inside quote_matches.
    norm_haystack = _normalize_for_match(haystack)
    norm_raw = (_normalize_for_match(transcript_text)
                if isinstance(transcript_text, str) else None)
    for item in iter_items(checkpoint):
        if item.get("trust") != "verbatim":
            continue
        quote = item.get("quote")
        if not isinstance(quote, str) or not quote.strip():
            continue
        # One fragment parse per item (#831): every match check below and
        # the stitching attribution share it. `_matches` is quote_matches
        # with the parse hoisted — verdicts stay byte-identical.
        fragments = _quote_fragments(quote)

        def _matches(hay, _fragments=fragments) -> bool:
            return (bool(_fragments) and isinstance(hay, str)
                    and _fragments_in_order(_fragments,
                                            _normalize_for_match(hay)))

        # #831 finding 8: dedup the cited ids ONCE, first occurrence wins —
        # scoped_haystack dedups identically, so the verification view, the
        # attribution view, and the receipt's message_ids agree on one set.
        quote_ids = list(dict.fromkeys(
            i for i in item.get(SOURCE_IDS_KEY) or []
            if isinstance(i, str) and i not in signals))
        scoped = scoped_haystack(item, texts_by_id, exclude=signals)
        if scoped is not None and _matches(scoped):
            checked_at = stamp
            item["quote_verified"] = True
            item["last_verified"] = checked_at
            stamp_receipt(item, "verified", checked_at, "message-ids",
                          quote_ids)
        elif fragments and _fragments_in_order(fragments, norm_haystack):
            if scoped is not None:
                # Resolved AND mismatched: the quote is real but not in its
                # cited message — drop the disproven QUOTE binding (signal
                # pointers survive, #359), keep the pre-#358 verdict.
                kept = [i for i in item.get(SOURCE_IDS_KEY) or []
                        if isinstance(i, str) and i in signals]
                if kept:
                    item[SOURCE_IDS_KEY] = kept
                else:
                    item.pop(SOURCE_IDS_KEY, None)
                log.warning("quote verification: quote not found in its cited "
                            "message(s) — binding dropped, verified via "
                            "whole-transcript scan (#358)")
            checked_at = stamp
            item["quote_verified"] = True
            item["last_verified"] = checked_at
            stamp_receipt(item, "verified", checked_at, "transcript-scan")
        else:
            # #440: a second pass over the UNSTRIPPED text separates "present
            # only in daimon's own injected output" from "absent entirely".
            # Same downgrade either way — an echo is not a witness — but the
            # distinct reason code turns the echo rate into something the
            # rejection ledger can count.
            raw_scoped = scoped_haystack(item, raw_texts_by_id, exclude=signals)
            if ((raw_scoped is not None and _matches(raw_scoped))
                    or (norm_raw is not None and fragments
                        and _fragments_in_order(fragments, norm_raw))):
                item[ECHO_ONLY_KEY] = True
                echoed += 1
            item["trust"] = "inferred"
            item["quote_verified"] = False
            # A downgraded quote is not evidence; a binding for it is noise.
            item.pop(SOURCE_IDS_KEY, None)
            checked_at = stamp
            stamp_receipt(item, "not-verified", checked_at,
                          "transcript-scan")
            downgraded += 1
            # #616 (supersedes #194's untruncated payload): item ids are not
            # stamped until store-save, so the CONTENT HASH is the diagnostic
            # handle — the same normalize.content_key a later `forget` of this
            # text would tombstone, so "which item downgraded" stays
            # answerable. The text itself must never reach serialize.log: the
            # CLI routes this line there, and logs/*.log is declared
            # exempt-no-plaintext (surfaces.py) — a claim these writers carry.
            key = normalize.content_key(item.get("text") or "")
            if item.get(ECHO_ONLY_KEY):
                log.warning("quote verification: downgraded verbatim->inferred "
                            "(echo-only: quote appears only in daimon's own "
                            "injected output) (content hash %s)", key)
            else:
                log.warning("quote verification: downgraded verbatim->inferred "
                            "(content hash %s)", key)
    if downgraded:
        log.info("quote verification: %d verbatim item(s) downgraded to inferred"
                 " (%d echo-only)", downgraded, echoed)
    if stitched:
        # #974: counted and reported APART from the line above. Those items
        # failed the byte check; these passed it and failed rule 17, and one
        # summed number would make the echo-only breakdown stop adding up.
        log.info("quote verification: %d verified item(s) downgraded to "
                 "inferred (stitched across turns or speakers)", stitched)
    return downgraded


# ---- #480 slice 3: agent resolve-candidate evidence, verified at serialize ----
#
# `daimon resolve --by agent --evidence "<quote>"` (#482, slice 2) appends a
# `resolving-candidate` event that never withholds anything on its own — the
# quote is only a CLAIM until this pass byte-checks it against the session's
# own transcript, at serialize time, the same way verify_quotes byte-checks a
# verbatim capture claim. Deliberately the SAME matching stack (quote_matches,
# strip_injected/stripped_transcript) rather than a second one: an agent's
# evidence meets the identical bar a capture claim's quote meets.

def verify_agent_evidence(evidence, messages, haystack=None) -> tuple:
    """Byte-check ONE agent resolve-candidate's evidence quote against a
    transcript. Returns (found, role).

    `found` is whether the quote's bytes are present in the (stripped)
    transcript, under quote_matches' tier-f normalization. `role` is the
    `role` of the single message whose own stripped text contains the quote,
    when exactly that is determinable; "unknown" when the quote isn't found
    at all, when no single message's text contains it (e.g. real bytes but
    only found once messages are joined into the whole-transcript haystack),
    or when the carrying message has no usable role. Per the design doc's
    self-quotation section: this is labeling, not gating — an assistant-only
    quote is exactly as trustworthy as any other assistant assertion, and the
    caller records the role rather than hiding or blocking on it.

    `haystack` lets a caller checking several candidates against the SAME
    session's transcript build the stripped whole-transcript haystack once
    (stripped_transcript is O(messages)) instead of once per candidate; omit
    it to have this function build it.

    Blank/non-str evidence never matches — mirrors verify_quotes' own
    "no usable quote" guard, conservative by construction."""
    if not isinstance(evidence, str) or not evidence.strip():
        return False, "unknown"
    if haystack is None:
        haystack = stripped_transcript(messages) if messages else ""
    if not quote_matches(evidence, haystack):
        return False, "unknown"
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        if quote_matches(evidence, strip_injected(_message_text(m))):
            channel = transcript.channel_of(m).strip()
            return True, channel or "unknown"
    return True, "unknown"


# ---- #359: outcome claims ground in tool-result signals ----
#
# The hard trust-class gap (#185/#194 lineage): the model concludes X, X is
# false, the transcript faithfully records the model saying X — verbatim
# matching certifies TRANSCRIPTION, not truth. For claims that assert an
# OUTCOME (succeeded/failed/merged/deployed/tests green), the transcript
# usually holds a concrete signal — a tool result, an exit status — and
# rule 20 asks the extractor to cite it. `grounded` is the code-derived
# verdict over the validated pointers: True = cites a real signal message,
# False = outcome-shaped claim in a signal-bearing session with no citation
# (stored inferred — an unwitnessed outcome is a report, not a fact).
# Deliberately NO new trust class and NO new rendered tag: briefing trust
# literals are pinned (skill-distribution scar), so this ships as an
# additive advisory field the briefing can surface later. Items only ever
# carry the POINTER (message id) — never the signal payload, so redaction
# semantics are untouched.

GROUNDED_KEY = "grounded"

# Conservative, English outcome lexicon: past-tense/state assertions about
# completion. A curated, BOUNDED-regex allowlist (scar 22: no unbounded prefix
# before a keyword alternation) — never stemming, never an LLM call.
_OUTCOME_RE = re.compile(
    r"(?:\b(?:succeeded|successfully)\b"
    r"|\btests?\s+(?:all\s+|are\s+|now\s+)*(?:pass(?:ed|ing)?|green)\b"
    r"|\b(?:build|suite|ci|pipeline|deploy(?:ment)?)\s+"
    r"(?:is\s+|now\s+)*(?:pass(?:ed|ing)?|green|succeeded|failed|completed)\b"
    r"|\b(?:merged|deployed|released|published|shipped|landed)\b"
    r"|\ball\s+(?:\d+\s+)?tests?\s+pass(?:ed)?\b)",
    re.IGNORECASE)
# Spanish outcome lexicon (#401): the project is bilingual end to end (docs, es
# briefings), but this gate was English-only, so a Spanish "los tests pasan"
# sailed through ungrounded while its English twin was downgraded. Same shape
# as the English lexicon above and the same house rules — a curated, bounded
# allowlist, NOT stemming, NOT an LLM. Participles carry Spanish gender/number
# agreement through a bounded (?:o|a|os|as) suffix; still fully bounded.
_OUTCOME_ES_RE = re.compile(
    r"(?:\bexitosamente\b"
    r"|\bcon\s+[eé]xito\b"
    r"|\b(?:los\s+|las\s+)?(?:tests?|pruebas)\s+"
    r"(?:ya\s+|ahora\s+|todas\s+)*(?:pasan|pasaron)\b"
    r"|\b(?:el\s+|la\s+)?(?:build|suite|ci|pipeline|despliegue|compilaci[oó]n)"
    r"\s+(?:ya\s+|ahora\s+)*(?:pas[oó]|complet[oó]|termin[oó]|fall[oó]|"
    r"en\s+verde)\b"
    r"|\b(?:mergead|fusionad|desplegad|publicad|lanzad|liberad|completad|"
    r"resuelt|arreglad|solucionad)(?:o|a|os|as)\b"
    r"|\bfall(?:[oó]|aron|id[oa]s?)\b"
    r"|\ben\s+verde\b"
    r"|\btodas\s+(?:las\s+)?(?:\d+\s+)?pruebas\s+pas(?:an|aron)\b)",
    re.IGNORECASE)
# Hedge/future/plan markers: "will be merged" is a plan, "whether the deploy
# succeeded" is a question — neither ASSERTS the outcome. When one of these
# is present the claim is not an outcome assertion and stays untouched
# (when in doubt, keep today's behavior).
_HEDGE_RE = re.compile(
    r"\b(?:will|would|should|shall|going\s+to|to\s+be|not\s+yet|pending|"
    r"plan(?:ned|s|ning)?|todo|must|needs?\s+to|about\s+to|once|when|"
    r"if|whether|did|does|can|could|may|might)\b",
    re.IGNORECASE)
# Spanish hedge markers (#401), mirror of _HEDGE_RE: future ("se va a mergear"),
# plan ("planeo", "pendiente", "falta"), condition/question ("si", "cuando").
_HEDGE_ES_RE = re.compile(
    r"\b(?:se\s+van?\s+a|van?\s+a|vamos\s+a|ser[aá]n?|"
    r"plane(?:o|as|amos|ad[oa]s?)|pendiente|"
    r"todav[ií]a\s+no|a[uú]n\s+no|falta[nr]?|hay\s+que|hace\s+falta|"
    r"deber[ií]an?|debe[n]?|podr[ií]an?|quiz[aá]s?|tal\s+vez|"
    r"si|cuando|una\s+vez|acaso|a\s+punto\s+de|por\s+hacer)\b",
    re.IGNORECASE)


def _asserts_outcome(text: str) -> bool:
    """True when `text` ASSERTS a completed outcome (narrow; English + Spanish).

    Mirrors both language lexicons: a claim asserts an outcome only when a
    curated verb matches AND no hedge (either language) is present — a Spanish
    hedge blocks an English claim too, which is the conservative default."""
    if not isinstance(text, str):
        return False
    if _HEDGE_RE.search(text) or _HEDGE_ES_RE.search(text):
        return False
    return bool(_OUTCOME_RE.search(text) or _OUTCOME_ES_RE.search(text))


def verification_rejections(checkpoint) -> list:
    """Every rejection the checkers made on this checkpoint, as ledger rows
    (#376): [{item_ref, check, reason}].

    Derived from the finished checkpoint rather than observed at the call
    site, because `serialize_strict` has no project context and the ledger
    write needs one. That is sound, not a shortcut: `quote_verified: False`
    is written ONLY where verify_quotes downgrades (a passing item gets
    True, an already-inferred item is left untouched with neither field),
    and `grounded: False` ONLY where ground_outcomes downgrades. The stored
    state is therefore a faithful record of both rejection acts.

    An item with no `id` yields no row: a ledger entry nobody can trace back
    is noise. Never raises — this feeds an advisory counter."""
    out = []
    for item in iter_items(checkpoint):
        ref = item.get("id")
        if not isinstance(ref, str) or not ref:
            continue
        if item.get("quote_verified") is False:
            # #440: the two ways a quote fails are worth telling apart —
            # "nowhere in the session" is a fabrication signal, "only inside
            # daimon's own injected output" is the echo rate.
            out.append({"item_ref": ref, "check": "quote",
                        "reason": ("echo-only"
                                   if item.get(ECHO_ONLY_KEY) is True
                                   else "quote-not-in-transcript")})
        if item.get(GROUNDED_KEY) is False:
            out.append({"item_ref": ref, "check": "outcome",
                        "reason": "no-signal-cited"})
    return out


def ground_outcomes(checkpoint, signal_ids) -> int:
    """Derive the code-owned `grounded` verdict in place (#359). Returns the
    number of verbatim outcome claims downgraded to inferred.

    Runs AFTER sanitize_source_ids (only code-validated pointers exist) and
    AFTER verify_quotes (which may drop disproven bindings — grounding must
    judge the surviving set, or a dropped pointer could leave a stale True).

    Per item, in order:
    - the model never gets a vote: any model-emitted `grounded` is stripped
      first (#292 discipline), then re-derived or left absent;
    - a validated pointer into `signal_ids` -> grounded: true (the claim
      cites a concrete tool-result signal in this session);
    - otherwise, IF this session surfaced signals at all AND the item is
      trust="verbatim" AND its `text` asserts an outcome -> trust becomes
      "inferred", grounded: false. The quote (and its quote_verified stamp)
      stays: transcription remains honestly attested — it is the OUTCOME
      that is unwitnessed;
    - everything else is untouched. Sessions without an identifiable tool result never downgrade:
      grounding is impossible there, and absence of evidence about the HOST
      is not evidence against the claim.

    Same never-fatal philosophy as sanitize_importance: pure dict walking,
    an advisory field must never fail a serialize."""
    signal_ids = set(signal_ids or ())
    downgraded = 0
    for item in iter_items(checkpoint):
        item.pop(GROUNDED_KEY, None)
        ids = item.get(SOURCE_IDS_KEY)
        if (isinstance(ids, list)
                and any(isinstance(i, str) and i in signal_ids for i in ids)):
            item[GROUNDED_KEY] = True
            continue
        if not signal_ids:
            continue
        if item.get("trust") != "verbatim":
            continue
        if not _asserts_outcome(item.get("text") or ""):
            continue
        item["trust"] = "inferred"
        item[GROUNDED_KEY] = False
        downgraded += 1
        # Same #616 rule as verify_quotes' downgrade line: hash, never text.
        key = normalize.content_key(item.get("text") or "")
        log.warning("outcome grounding: unwitnessed outcome claim downgraded "
                    "verbatim->inferred (no signal cited) (content hash %s)",
                    key)
    if downgraded:
        log.info("outcome grounding: %d outcome claim(s) downgraded to inferred",
                 downgraded)
    return downgraded
