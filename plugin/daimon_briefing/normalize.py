"""#403: one shared, stdlib-only text-normalization function.

Every path that compares memory text — the forget-ledger value key (#402) and
any render-time comparison — folds through `canonical_text` so a value blocked
on one path cannot leak on another. If two callers each rolled their own
normalization they would drift, and a forgotten value suppressed at capture
would re-surface at render (or vice versa).

Sound normalization, not the partial patch prior art commonly ships:

  1. NFKC — fold compatibility forms (fullwidth, ligatures, ...).
  2. Strip the FULL invisible-character range set (not a partial list): the
     zero-width block, word-joiner / invisible-operator block, bidi isolates,
     BOM/ZWNBSP, soft hyphen, combining grapheme joiner, Mongolian free
     variation selectors, variation selectors, the tag block, and the
     object/replacement placeholders.
  3. Collapse every control + whitespace run to a single space; strip ends.
  4. casefold().
  5. Fold a small Latin/Cyrillic/Greek confusables skeleton so a letter and its
     look-alike twin key the same value.
  6. Compose (NFC), once, last (#1438): steps 1-5 work on decomposed text so a
     fold never splits a letter from its mark.

stdlib only (`unicodedata`, `re`, `hashlib`) — no new dependency, ADR-clean.
Every regex obeys the house bounded-quantifier rule (scar 0022): the capture
path runs on every text of every item on every checkpoint write, and Python
`re` has no timeout, so a quadratic backtrack would freeze the write with no
exception to catch. A character-class `+` has no alternation overlap and is
linear; the mandated large-input completion test in test_normalize.py guards
it regardless.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata

from . import unsafe_text

# #1434: what the key folds away is what the display hides, read from the ONE
# list (`unsafe_text`), so the key and the display cannot drift apart. A
# reader sees a record through `display.one_line`; a forget names the text the
# reader saw, so `content_key(one_line(s)) == content_key(s)` must hold for
# every s. The key may fold MORE than the display (ZWJ, ZWNJ, the two
# presentation selectors and the two placeholders show, but a forget of the
# same words must still reach them: over-matching is the fail-safe direction
# for a deletion), never less.
_FOLD_ONLY = "\u200c\u200d\ufe0e\ufe0f\ufffc\ufffd"
_INVISIBLE = unsafe_text.FORMAT + _FOLD_ONLY
_INVISIBLE_RE = re.compile("[" + _INVISIBLE + "]+")

# The same two steps `display.one_line` takes first: every whitespace run
# becomes one space, then every character in `unsafe_text` goes. Order matters:
# a carriage return must never join two words.
_WS_RE = re.compile(r"\s+")

# A small Latin/Cyrillic/Greek confusables skeleton: look-alike letters that
# render (near-)identically fold onto one Latin representative. Applied AFTER
# casefold, so only lowercase forms need entries. Deliberately small — the
# common homoglyph-attack letters, not a full Unicode confusables table.
_CONFUSABLES = {
    # Cyrillic -> Latin
    "а": "a",  # CYRILLIC SMALL LETTER A
    "е": "e",  # IE
    "о": "o",  # O
    "р": "p",  # ER
    "с": "c",  # ES
    "у": "y",  # U
    "х": "x",  # HA
    "і": "i",  # BYELORUSSIAN-UKRAINIAN I
    "ј": "j",  # JE
    "һ": "h",  # SHHA
    "ԁ": "d",  # KOMI DE
    "ѕ": "s",  # DZE
    "т": "t",  # TE
    "м": "m",  # EM (visually close in some faces)
    # Greek -> Latin
    "ο": "o",  # SMALL OMICRON
    "α": "a",  # SMALL ALPHA
    "ι": "i",  # SMALL IOTA
    "ν": "v",  # SMALL NU
    "ρ": "p",  # SMALL RHO
    "χ": "x",  # SMALL CHI
    "υ": "u",  # SMALL UPSILON
    "κ": "k",  # SMALL KAPPA
}
_CONFUSABLE_TABLE = {ord(k): v for k, v in _CONFUSABLES.items()}

# Bound the canonical text before hashing. A pathological input can never
# balloon the key computation, and — the deliberate trade — two inputs sharing
# a long common prefix key IDENTICALLY, so the ledger OVER-blocks on a prefix
# collision. Over-suppression is the fail-safe direction for a deletion
# guarantee (a forgotten value re-appearing is the worse failure).
_MAX_KEY_INPUT = 4096

# Hash-prefix length for the ledger key. >= the legacy 12 the tombstone printed,
# so an already-canonical value's key still contains the old sha256[:12] prefix.
_KEY_HEX_LEN = 16


def _text(text) -> str:
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    return text


def compat_fold(text) -> str:
    """NFKC + hidden-character strip, and NOTHING that changes case (#660).

    Split out of `canonical_text` for scanners whose patterns are anchored on
    uppercase ASCII: `redact.py` classes like aws-key and jwt stop matching if
    the text is casefolded first, which is the #647 failure one layer up. A
    compatibility form (fullwidth, mathematical alphanumeric) walks past every
    such pattern, so a scanner must fold BEFORE it looks, then decide for
    itself whether to keep the folded text.

    The strip runs on both sides of the NFKC (#1434): a hidden character
    between a letter and a combining mark must not change how the two
    compose. Pure, stdlib-only, total, idempotent."""
    text = _INVISIBLE_RE.sub("", _text(text))
    return _INVISIBLE_RE.sub("", unicodedata.normalize("NFKC", text))


def _decomposed(text: str) -> str:
    """NFKD with the hidden characters stripped on both sides: every letter
    and its marks as separate code points, in canonical order. Unlike NFKC
    this never composes, so a later step that rewrites a letter (casefold, the
    confusable fold) cannot leave it next to a mark it should have joined."""
    text = _INVISIBLE_RE.sub("", text)
    return _INVISIBLE_RE.sub("", unicodedata.normalize("NFKD", text))


def canonical_text(text) -> str:
    """Fold `text` to a comparison-stable canonical form. Pure, stdlib-only,
    total — never raises for any input; a non-str is coerced first.

    It starts with what the display does (#1434: `display.one_line`), so a
    text and the line a reader sees of it fold to the same form.

    #1438: a fixed point, `canonical_text(canonical_text(s)) == canonical_text(s)`
    for every s, by construction. Every rewrite (casefold, the confusable fold)
    runs on DECOMPOSED text, where a letter and its marks are separate code
    points, so a rewrite can never leave a letter apart from the mark it
    composes with (Greek capital alpha + U+0308 and Latin A-diaeresis fold to
    the same text). Composition happens ONCE, last (NFC). A second call
    decomposes that output back to the very text the last rewrite produced,
    and the rewrites are idempotent on their own output, so nothing moves.
    Casefold runs between two decompositions, Unicode's own recipe for
    caseless matching, because a case fold can introduce compatibility
    characters."""
    text = _WS_RE.sub(" ", _text(text))
    text = _decomposed(unsafe_text.UNSAFE_RE.sub("", text))
    text = _WS_RE.sub(" ", text).strip()
    text = _decomposed(text.casefold())
    text = text.translate(_CONFUSABLE_TABLE)
    return unicodedata.normalize("NFC", text)


def _digest(canon: str) -> str:
    canon = canon[:_MAX_KEY_INPUT]
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:_KEY_HEX_LEN]


def content_key(text) -> str:
    """Bounded canonical hash key for the forget ledger. The canonical form is
    length-bounded (`_MAX_KEY_INPUT`) before hashing and the digest truncated
    to `_KEY_HEX_LEN` hex chars — a prefix collision over-blocks, the fail-safe
    direction for a deletion guarantee."""
    return _digest(canonical_text(text))


# ---- tombstones written before #1434 ------------------------------------
#
# The forget ledger keeps a HASH of the value, never the value (removal means
# the text leaves the audit trail too). A tombstone written before #1434 for a
# value holding a character the old key folded differently (a control, a bidi
# override, an interlinear mark, ...) holds the OLD key, and no text survives
# to hash again. So the old key stays a way to ask, forever: `content_keys`
# is every key a stored text may be known by, and every question of the form
# "is this text forgotten" asks it. A key that is WRITTEN (a new tombstone, a
# handle) is always `content_key`.

_LEGACY_INVISIBLE_RE = re.compile(
    "[\u00ad\u034f\u180b-\u180d\u200b-\u200f\u2060-\u2064\u2066-\u2069"
    "\ufe00-\ufe0f\ufeff\ufffc\ufffd\U000e0000-\U000e007f]+")
_LEGACY_WS_RE = re.compile(r"[\s\x00-\x1f\x7f-\x9f]+")


def legacy_content_key(text) -> str:
    """The key `content_key` returned before #1434. Frozen: only ever used to
    recognise a tombstone written before the change."""
    text = unicodedata.normalize("NFKC", _text(text))
    text = _LEGACY_INVISIBLE_RE.sub("", text)
    text = _LEGACY_WS_RE.sub(" ", text).strip().casefold()
    return _digest(text.translate(_CONFUSABLE_TABLE))


def content_keys(text) -> frozenset:
    """Every key `text` may be tombstoned under: `content_key(text)` and the
    pre-#1434 key (`legacy_content_key`), the one key generation released
    installs wrote. Use it to ASK (is this text forgotten, does this row hold
    the value a forget names); use `content_key` to WRITE.

    Both keys, always (#1438): the two differ for a text with a hidden
    character AND for a text a fold used to split from its mark, and a
    shortcut that guessed which texts differ would be a second list to keep in
    step with the folds. A text the two keys fold alike has one key (the set
    dedups). The extra hash is the cost; it is measured in the #1438 PR."""
    return frozenset((content_key(text), legacy_content_key(text)))


def is_forgotten(text, keys) -> bool:
    """Whether any key `text` may be known by is in `keys`."""
    return not keys.isdisjoint(content_keys(text))


_STRING_LITERAL = re.compile(r'"((?:[^"\\]|\\.)*)"')


def literal_content_keys(text: str) -> set[str]:
    """Canonical keys of the JSON string literals inside `text`.

    For a line no parser will take (a torn row, a fragment): the value a
    forget names was a JSON string in the row that tore, and a string that
    closed inside the fragment still decodes. A literal that cannot be
    decoded is keyed as written. A string the tear cut short has no closing
    quote and is not found: a partial value is not the value."""
    keys: set[str] = set()
    for match in _STRING_LITERAL.finditer(text):
        try:
            value = json.loads('"' + match.group(1) + '"')
        except ValueError:
            value = match.group(1)
        keys |= content_keys(value)
    return keys
