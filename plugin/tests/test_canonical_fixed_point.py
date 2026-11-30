"""#1438: `canonical_text` is a fixed point, so look-alike text has one key.

The folds after NFKC (casefold, the confusable table) used to leave a letter
apart from the combining mark it composes with, so Greek capital alpha + U+0308
and Latin A-diaeresis got two keys. The fold now works on decomposed text and
composes once at the end. A tombstone written with the key released installs
used (`legacy_content_key`) still hides these texts.
"""
import random
import unicodedata
from datetime import datetime, timezone

import pytest

from daimon_briefing import briefing, display, forget, normalize, recall, store
from daimon_briefing.surfaces import Writer

_NOW = datetime(2026, 8, 1, tzinfo=timezone.utc).timestamp()
PROJECT = "/p/canonical-fixed-point"
MARKS = [chr(c) for c in range(0x300, 0x370)]

PAIRS = [
    ("Α̈", "Ä"),
    ("GrΟ̈ße", "Größe"),
    ("Κ́", "Ḱ"),
    ("straß́", "strasś"),
]


def _codepoints():
    return [cp for cp in range(0x110000) if not 0xD800 <= cp <= 0xDFFF]


def _fold_sensitive(c: str) -> bool:
    """A code point a fold can rewrite: the only ones whose result can
    differ by whether a mark follows. Derived from the data, not listed."""
    return (unicodedata.normalize("NFKC", c) != c or c.casefold() != c
            or ord(c) in normalize._CONFUSABLE_TABLE
            or bool(unicodedata.decomposition(c)))


def _fixed(s: str) -> bool:
    once = normalize.canonical_text(s)
    return normalize.canonical_text(once) == once


def test_every_code_point_alone_is_a_fixed_point():
    bad = [hex(cp) for cp in _codepoints() if not _fixed(chr(cp))]
    assert not bad, bad[:20]


def test_every_code_point_with_each_combining_mark_is_a_fixed_point():
    bad = []
    for cp in _codepoints():
        c = chr(cp)
        if not _fold_sensitive(c):
            continue
        for m in MARKS:
            if not _fixed(c + m):
                bad.append((hex(cp), hex(ord(m))))
    assert not bad, bad[:20]


def test_a_mark_before_a_letter_and_hidden_characters_between_stay_fixed():
    # a hidden character between a letter and its mark must not matter either
    hidden = ["​", "­", "‍", "⁠", "️"]
    bad = []
    for c in "ΑβΐßΚκΟᾳǅẞA":
        for m in MARKS[:12]:
            for h in hidden:
                for s in (m + c, c + h + m, c + m + h + m):
                    if not _fixed(s):
                        bad.append(s)
    assert not bad, [x.encode("unicode_escape") for x in bad[:10]]


def test_random_mixed_strings_are_fixed_points():
    rng = random.Random(1438)
    pool = [chr(c) for c in range(0x20, 0x250)] + MARKS + [
        chr(c) for c in range(0x370, 0x500)] + [
        "​", "­", "\n", "ﬁ", "Ａ", "ẞ"]
    for _ in range(20000):
        s = "".join(rng.choices(pool, k=rng.randint(1, 8)))
        assert _fixed(s), s.encode("unicode_escape")


@pytest.mark.parametrize("a,b", PAIRS)
def test_look_alike_texts_share_one_key(a, b):
    assert normalize.canonical_text(a) == normalize.canonical_text(b)
    assert normalize.content_key(a) == normalize.content_key(b)


def test_the_display_invariant_holds_for_the_split_prone_texts():
    for a, b in PAIRS:
        for s in (a, b):
            assert (normalize.content_key(display.one_line(s))
                    == normalize.content_key(s))


# ---- the key released installs wrote stays a way to ask ----------------------

def test_the_legacy_key_is_frozen_and_always_asked():
    a = PAIRS[0][0]
    assert normalize.legacy_content_key(a) != normalize.content_key(a)
    assert normalize.content_keys(a) == {
        normalize.content_key(a), normalize.legacy_content_key(a)}
    assert normalize.is_forgotten(a, {normalize.legacy_content_key(a)})


def test_a_plain_text_still_has_one_key():
    assert len(normalize.content_keys("admin")) == 1


# ---- end to end: briefing and recall -----------------------------------------

def _seed(text):
    store.write_checkpoint("S1", {
        "session_id": "S1", "created": "2026-08-01T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": text, "trust": "inferred"},
            {"text": "an unrelated decision that stays", "trust": "inferred"}]},
    }, project_dir=PROJECT, writer=Writer.HUMAN)


def _brief_texts():
    cp = store.read_latest_body(project_dir=PROJECT, route=store.Route.OWN,
                                admit=store.Admit.ANY)
    b = briefing.build(cp, now=_NOW)
    return [d["text"] for d in (b["decisions"] if b else [])]


@pytest.mark.parametrize("a,b", PAIRS)
def test_a_legacy_tombstone_still_hides_the_value_in_briefing_and_recall(
        tmp_checkpoint_dir, monkeypatch, a, b):
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    old_key = normalize.legacy_content_key(a)   # what a released forget wrote
    _seed(b)
    stored = store.read_latest_body(project_dir=PROJECT, route=store.Route.OWN,
                                    admit=store.Admit.ANY)
    item_id = stored["working_context"]["recent_decisions"][0]["id"]
    target = forget.Target(old_key, item_id, (item_id,), PROJECT,
                           source="cli-tty")
    assert forget.write_tombstones(target).reached
    # the text the tombstone was written for, re-asserted: dropped
    _seed(a)
    assert a not in _brief_texts()
    assert "an unrelated decision that stays" in _brief_texts()
    raw = store.read_latest_body(project_dir=PROJECT, route=store.Route.OWN,
                                 admit=store.Admit.ANY)
    assert a not in [i["text"] for i in
                     raw["working_context"]["recent_decisions"]]
    recall.rebuild()
    assert not [h for h in recall.search(a, project_dir=PROJECT)
                if h["text"] == a]
