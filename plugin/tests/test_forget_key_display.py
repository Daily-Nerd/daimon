"""#1434: the forget key folds every character the display hides.

A reader sees a record through `display.one_line`; `daimon forget "<what the
reader saw>"` must reach it. So `content_key(one_line(s)) == content_key(s)`
for every s, and a tombstone written before the key changed still hides its
value afterwards (the ledger keeps hashes, so the old key stays a way to ask).
"""
import random
from datetime import datetime, timezone

from daimon_briefing import (briefing, cli, display, forget, normalize,
                             recall, store)
from daimon_briefing.surfaces import Writer
import pytest

pytestmark = pytest.mark.usefixtures("attended")

_NOW = datetime(2026, 8, 1, tzinfo=timezone.utc).timestamp()
PROJECT = "/p/forget-key-display"
HIDDEN = "ad‮min"          # prints as "admin"
SHOWN = "admin"


def _codepoints():
    return [cp for cp in range(0x110000) if not 0xD800 <= cp <= 0xDFFF]


# ---- the invariant ----------------------------------------------------------

def test_key_of_the_shown_line_equals_key_of_the_text_for_every_code_point():
    bad = []
    for cp in _codepoints():
        c = chr(cp)
        for s in ("ad" + c + "min", c + "x", "x" + c, "e" + c + "\u0301",
                  "a " + c + " b", "a" + c + c + "b"):
            if normalize.content_key(display.one_line(s)) != normalize.content_key(s):
                bad.append((hex(cp), s))
                break
    assert not bad, bad[:10]


def test_the_invariant_holds_on_random_mixed_strings():
    rng = random.Random(1434)
    pool = [chr(c) for c in _codepoints() if c < 0x3000 or c > 0xFE00]
    pool += list("ab \t\n\r\x1b") + ["‮", "‍", "́", "­"]
    for _ in range(20000):
        s = "".join(rng.choice(pool) for _ in range(rng.randint(0, 8)))
        assert (normalize.content_key(display.one_line(s))
                == normalize.content_key(s)), repr(s)


def test_the_hidden_characters_fold_to_nothing_and_stay_folded():
    # (canonical_text is not a fixed point for a few unrelated letters such
    # as U+0390, whose confusable fold recomposes: true before #1434 too.)
    for cp in _codepoints():
        c = chr(cp)
        if display.one_line("a" + c + "b") == "ab":
            once = normalize.canonical_text("a" + c + "b")
            assert once == "ab" and normalize.canonical_text(once) == once, hex(cp)


def test_the_key_still_folds_what_the_display_keeps():
    for c in ("‌", "‍", "︎", "️", "￼", "�"):
        assert normalize.content_key("ad" + c + "min") == normalize.content_key(SHOWN)


def test_the_hidden_set_is_the_display_set():
    # one list: every character the display removes, the key folds.
    for cp in _codepoints():
        c = chr(cp)
        if c not in "\t\n" and display.one_line("a" + c + "b") == "ab":
            assert normalize.content_key("a" + c + "b") == normalize.content_key("ab"), hex(cp)


# ---- the pinned key of the old gap -------------------------------------------

def test_a_hidden_character_no_longer_changes_the_key():
    assert normalize.content_key(HIDDEN) == normalize.content_key(SHOWN)
    assert normalize.content_key(SHOWN) == "8c6976e5b5410415"


# ---- old keys stay a way to ask ----------------------------------------------

def test_the_old_key_of_a_hidden_value_is_one_of_its_keys():
    assert normalize.legacy_content_key(HIDDEN) == "44cfb7234f83cbfa"
    assert normalize.content_keys(HIDDEN) == {
        normalize.content_key(HIDDEN), "44cfb7234f83cbfa"}
    assert normalize.is_forgotten(HIDDEN, {"44cfb7234f83cbfa"})
    assert not normalize.is_forgotten(SHOWN, {"44cfb7234f83cbfa"})


def test_a_text_with_no_hidden_character_has_one_key_equal_to_the_old_one():
    assert normalize.content_keys(SHOWN) == {normalize.content_key(SHOWN)}
    assert normalize.legacy_content_key(SHOWN) == normalize.content_key(SHOWN)


def test_old_and_new_key_agree_unless_a_hidden_character_is_present():
    for cp in _codepoints():
        c = chr(cp)
        s = "ad" + c + "min"
        if len(normalize.content_keys(s)) == 1:
            assert normalize.legacy_content_key(s) == normalize.content_key(s), hex(cp)
        else:
            assert normalize.legacy_content_key(s) in normalize.content_keys(s)


# ---- end to end ---------------------------------------------------------------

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


def test_a_forget_of_the_shown_text_removes_a_record_holding_a_hidden_char(
        tmp_checkpoint_dir, monkeypatch, capsys):
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    _seed(HIDDEN)
    assert [display.one_line(t) for t in _brief_texts()].count(SHOWN) == 1
    assert cli.main(["forget", SHOWN, "--project", PROJECT]) == 0
    texts = [display.one_line(t) for t in _brief_texts()]
    assert SHOWN not in texts
    assert "an unrelated decision that stays" in texts
    recall.rebuild()
    assert not [h for h in recall.search("admin", project_dir=PROJECT)
                if display.one_line(h["text"]) == SHOWN]


def test_a_tombstone_written_with_the_old_key_still_hides_its_value(
        tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    old_key = "44cfb7234f83cbfa"          # what `forget` wrote for HIDDEN before
    _seed(SHOWN)
    stored = store.read_latest_body(project_dir=PROJECT, route=store.Route.OWN,
                                    admit=store.Admit.ANY)
    item_id = stored["working_context"]["recent_decisions"][0]["id"]
    target = forget.Target(old_key, item_id, (item_id,), PROJECT,
                           source="cli-tty")
    assert forget.write_tombstones(target).reached
    assert old_key in store.forgotten_content_keys(PROJECT)
    # the value re-asserted, holding the hidden character: capture drops it
    _seed(HIDDEN)
    assert SHOWN not in [display.one_line(t) for t in _brief_texts()]
    raw = store.read_latest_body(project_dir=PROJECT, route=store.Route.OWN,
                                 admit=store.Admit.ANY)
    assert HIDDEN not in [i["text"] for i in
                          raw["working_context"]["recent_decisions"]]
    recall.rebuild()
    assert not [h for h in recall.search("admin", project_dir=PROJECT)
                if display.one_line(h["text"]) == SHOWN]
    # the other direction: a peer's old key still scrubs a record on disk
    assert normalize.is_forgotten(HIDDEN, store.forgotten_content_keys(PROJECT))
