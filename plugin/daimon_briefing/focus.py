"""What a session's own words name: PR and issue numbers, item, request and
ruling ids, repo-relative source paths.

The briefing ranks by what an item is (flag, age, weight) and never by what
the session is about. The session says what it is about in two places it
writes itself, the baton and the active topic; `of` reads the identifiers out
of that text and `names` asks whether an item mentions one of them. Pure and
deterministic: regexes over bounded text, no I/O, no scoring.

This module owns the patterns for a repo-local "#N", for a repo-relative path
and for the shape of an id; `worldcheck` and `briefing` read the same objects
for their own checks.
"""

import re


# Repo-LOCAL ref: "#N" optionally preceded by an explicit "PR"/"pull
# request"/"issue" kind word. The lookbehind rejects any word char (or
# '/', '#', '-') butting up against the '#', so cross-repo refs like
# "gemini-cli#14715" or "owner/repo#12" NEVER match: `gh` would answer for
# the wrong repository. Bounded quantifiers throughout: it scans checkpoint
# text, which is attacker-adjacent.
REF_RE = re.compile(
    r"(?i)(?:\b(?P<kind>pr|pull request|issue)\s+)?(?<![\w/#-])#(?P<num>\d{1,6})\b")

# A repo-relative source path. Segments are [\w-] ONLY, so the single literal
# dot before the extension is the only ambiguous split point in the whole
# pattern: no overlapping prefix class, no quadratic backtracking (scar 22).
# The extension is a WHITELIST rather than \w{1,8}: prose abbreviations
# ("e.g.", "i.e.") are word.word shaped and would otherwise read as files.
_PATH_EXT = ("tsx|jsx|toml|yaml|json|html|java|lock|yml|txt|cfg|ini|sql|css|"
             "md|py|js|ts|go|rs|sh|rb|c|h")

# The lookbehind rejects any '/', '~', '.' or word char butting up against the
# first segment, which is what keeps ABSOLUTE paths (/etc/x.toml), HOME paths
# (~/.config/x.json), URLs (https://host/docs/x.md) and parent traversal
# (../other/x.py) from ever matching: every candidate start inside them is
# preceded by one of those characters. Probing them would answer about a tree
# that is not this project, the same refusal as the cross-repo refs.
PATH_RE = re.compile(
    r"(?<![\w/~.-])(?P<path>(?:[\w-]{1,40}/){0,6}[\w-]{1,40}"
    r"\.(?:" + _PATH_EXT + r"))\b")

# The shape of every id daimon mints (an item, a request, a ruling): a kind
# letter, a hex run and the `-N` twin counter. Bounded: it fullmatches event
# text, which is attacker-adjacent. `briefing` gates a supersede-candidate's
# payload with it.
ITEM_ID_SHAPE = re.compile(r"[a-z]-[0-9a-f]{6,40}(-\d+)?")

# An id standing alone: no word char or hyphen on either side, so a longer
# hex run or a hyphenated word never yields a prefix of itself.
_ID_RE = re.compile(r"(?<![\w-])" + ITEM_ID_SHAPE.pattern + r"(?![\w-])")

# What one text may contribute and how many identifiers the session's own
# words may name. Text past the clip is not read: the baton and the topic
# are short by construction, and an item's own text is clipped to the same
# bound before it is searched.
MAX_TEXT = 4096
MAX_ANCHORS = 16


def of(*texts, limit: int | None = MAX_ANCHORS) -> frozenset:
    """The identifiers `texts` name, canonical: "#206", a lowercased id, a
    repo-relative path. The first `limit` in reading order (None: all); each
    text is read up to `MAX_TEXT` characters."""
    found: list[str] = []
    for raw in texts:
        text = str(raw or "")[:MAX_TEXT]
        hits = [(m.start(), "#" + m.group("num"))
                for m in REF_RE.finditer(text)]
        hits += [(m.start(), m.group(0).lower())
                 for m in _ID_RE.finditer(text)]
        hits += [(m.start(), m.group("path"))
                 for m in PATH_RE.finditer(text)]
        found.extend(tok for _, tok in sorted(hits))
    ordered = list(dict.fromkeys(found))
    return frozenset(ordered if limit is None else ordered[:limit])


def names(item, anchors: frozenset) -> bool:
    """Whether `item` names one of `anchors`: its own id, or an identifier in
    its text or its evidence quote."""
    if not anchors or not isinstance(item, dict):
        return False
    own = item.get("id")
    if isinstance(own, str) and own.lower() in anchors:
        return True
    return bool(of(item.get("text"), item.get("quote"), limit=None) & anchors)
