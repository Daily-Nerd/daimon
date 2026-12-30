import time as _time

import pytest

from daimon_briefing import briefing, view
from daimon_briefing.briefing import rulings

from ._prepared import qkeys, shown, synthetic


def test_render_none_for_empty_checkpoint():
    assert briefing.render(None) is None
    assert briefing.render({}) is None


def test_render_none_when_no_signal():
    empty = {
        "session_id": "S1",
        "working_context": {
            "active_topic": {"text": "", "trust": "inferred"},
            "open_questions": [],
            "recent_decisions": [],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []},
    }
    assert briefing.render(empty) is None


def test_external_state_items_surface_at_top(sample_checkpoint):
    text = briefing.render(sample_checkpoint)
    assert text is not None
    # #1128: the layout follows reader need, so Decisions sit above the
    # verify-before-trusting block in EVERY render; VERIFY still precedes
    # the open loops and everything after it.
    verify_idx = text.find("VERIFY BEFORE TRUSTING")
    decisions_idx = text.find("Decisions made:")
    open_idx = text.find("Open loops:")
    assert verify_idx != -1
    assert decisions_idx != -1
    assert decisions_idx < verify_idx
    if open_idx != -1:
        assert verify_idx < open_idx
    # The exact PR-merge gap item is present with its quote.
    assert "PR #6" in text


def test_decisions_before_open_loops(sample_checkpoint):
    # #1128: one section order (briefing.SECTION_ORDER), decisions first.
    text = briefing.render(sample_checkpoint)
    open_idx = text.find("Open loops:")
    dec_idx = text.find("Decisions made:")
    assert dec_idx < open_idx
    assert briefing.SECTION_ORDER[0] == "decisions"


def test_verify_marker_present_for_external_state(sample_checkpoint):
    text = briefing.render(sample_checkpoint)
    # The marker must explicitly tell the user to verify before trusting.
    assert "verify before trusting" in text.lower()


def test_trust_marking_in_output(sample_checkpoint):
    text = briefing.render(sample_checkpoint)
    # verbatim items should be visually marked distinctly from inferred ones.
    assert "verbatim" in text.lower() or "✓" in text or '"' in text


def test_render_without_external_state_still_works():
    ckpt = {
        "session_id": "S1",
        "working_context": {
            "active_topic": {"text": "refactor", "trust": "inferred"},
            "open_questions": [{"text": "rename or not", "trust": "inferred"}],
            "recent_decisions": [{"text": "use signals", "trust": "inferred"}],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []},
    }
    text = briefing.render(ckpt)
    assert text is not None
    assert "rename or not" in text
    assert "use signals" in text


def test_render_skips_empty_active_topic():
    # Counterpart of test_validate_allows_empty_active_topic_text: validate()
    # accepts an empty-text active_topic, render() must skip the section.
    ckpt = {
        "session_id": "S1",
        "working_context": {
            "active_topic": {"text": "  ", "trust": "inferred"},
            "open_questions": [{"text": "rename or not", "trust": "inferred"}],
            "recent_decisions": [],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []},
    }
    text = briefing.render(ckpt)
    assert text is not None
    assert "Active topic" not in text


def test_render_equals_render_plain_over_build(sample_checkpoint):
    b = briefing.build(sample_checkpoint)
    assert b is not None
    assert briefing.render(sample_checkpoint) == briefing.render_plain(b)


def test_build_partitions_external_state(sample_checkpoint):
    b = briefing.build(sample_checkpoint)
    assert any("PR #6" in i.get("text", "") for i in b["external"])
    assert all(not i.get("external_state") for i in b["open_loops"])


def test_build_returns_none_for_empty_checkpoint():
    assert briefing.build({}) is None
    assert briefing.build(None) is None


def test_llm_briefing_sends_configured_temperature(sample_checkpoint, monkeypatch):
    # Opt-in LLM rendering must not pin temperature at the call site —
    # DAIMON_LLM_TEMPERATURE flows into the request body via llm.chat.
    import io
    import json
    import urllib.request

    monkeypatch.setenv("DAIMON_LLM_BRIEFING", "1")
    monkeypatch.setenv("DAIMON_LLM_BASE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("DAIMON_LLM_API_KEY", "sk-test")
    monkeypatch.setenv("DAIMON_LLM_MODEL", "test-model")
    monkeypatch.setenv("DAIMON_LLM_TEMPERATURE", "1")
    captured = {}

    # The fake response must carry every verbatim quote — #30 post-validation
    # rejects an LLM render that loses one, and this test is about the
    # request body, not the validation gate.
    faithful = ('llm-rendered briefing: "I\'ll merge it myself later from the '
                'GitHub UI" / "do we chunk below 1200 lines or single-pass?" / '
                '"we adopt the D-007 prompt for the serializer"')

    def fake_urlopen(req, timeout=None):
        captured["body"] = json.loads(req.data)
        payload = {"choices": [{"message": {"content": faithful}}]}
        return io.BytesIO(json.dumps(payload).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert briefing.render(sample_checkpoint) == faithful
    assert captured["body"]["temperature"] == 1.0


def _decs(n):
    # n chronological inferred decisions: d0 (oldest) .. d(n-1) (newest)
    return [{"text": f"d{i}", "trust": "inferred"} for i in range(n)]


def test_select_caps_decisions_to_recent_tail(monkeypatch):
    # #1128: build() keeps every decision; select() applies the cap and
    # records "cap" as the reason for each one it takes out.
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "10")
    cp = {"working_context": {"recent_decisions": _decs(18)}, "epistemic_snapshot": {}}
    b = briefing.build(cp)
    assert len(b["decisions"]) == 18
    sel = briefing.select(b, None)
    assert len(sel.kept["decisions"]) == 10
    assert sel.reasons["decisions"] == ["cap"] * 8
    # newest kept, oldest dropped
    assert [d["text"] for d in sel.kept["decisions"]] == [f"d{i}" for i in range(8, 18)]


def test_build_no_overflow_when_under_cap(monkeypatch):
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "10")
    cp = {"working_context": {"recent_decisions": _decs(3)}, "epistemic_snapshot": {}}
    sel = briefing.select(briefing.build(cp), None)
    assert len(sel.kept["decisions"]) == 3
    assert sel.dropped["decisions"] == []


def test_build_zero_is_unbounded(monkeypatch):
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "0")
    cp = {"working_context": {"recent_decisions": _decs(18)}, "epistemic_snapshot": {}}
    sel = briefing.select(briefing.build(cp), None)
    assert len(sel.kept["decisions"]) == 18
    assert sel.dropped["decisions"] == []


def test_decision_note_text(monkeypatch):
    # #1128: one note per section, built from the selection manifest.
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "10")
    cp = {"working_context": {"recent_decisions": _decs(18)}, "epistemic_snapshot": {}}
    sel = briefing.select(briefing.build(cp), None)
    assert briefing.section_note(sel, "decisions") == \
        "  (10 of 18 shown; 8 over the 10-item cap)"
    assert briefing.section_note(sel, "beliefs") is None


def test_render_plain_shows_overflow_marker(monkeypatch):
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "10")
    cp = {"working_context": {"recent_decisions": _decs(18)}, "epistemic_snapshot": {}}
    out = briefing.render_plain(briefing.build(cp))
    assert "  (10 of 18 shown; 8 over the 10-item cap)" in out
    assert "earlier decisions" not in out


def test_render_plain_no_marker_when_under_cap(monkeypatch):
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "10")
    cp = {"working_context": {"recent_decisions": _decs(3)}, "epistemic_snapshot": {}}
    out = briefing.render_plain(briefing.build(cp))
    assert "shown;" not in out


# ---- #1034: the cap must not spend its room on carried decisions ----

_CARRY_NOW = 1_760_000_000.0


def _carry_iso(days_before_now):
    import datetime as dt
    t = dt.datetime.fromtimestamp(_CARRY_NOW - days_before_now * 86400,
                                  dt.timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _carry_cp(sid, created_days_ago, decisions):
    return {
        "session_id": sid,
        "created": _carry_iso(created_days_ago),
        "working_context": {
            "active_topic": {"text": f"topic {sid}", "trust": "inferred"},
            "open_questions": [],
            "recent_decisions": list(decisions),
        },
        "epistemic_snapshot": {
            "strong_beliefs": [], "uncertainties": [], "contradictions_flagged": [],
        },
    }


# Carried decision importances, in emission order: the heaviest two are
# cdec-03 and cdec-06, deliberately NOT at either end of the prev list, so a
# test that passes by slicing rather than by weight cannot pass by accident.
_CARRIED_IMPORTANCE = (4, 5, 3, 10, 6, 7, 9, 8)
_NATIVE_TEXTS = [f"ndec-{i:02d}" for i in range(13)]
_CARRIED_TEXTS = [f"cdec-{i:02d}" for i in range(8)]


def _merged_checkpoint():
    """A checkpoint whose decision list is 13 native then 8 carried, produced
    by the SHIPPING writer (carry.merge over two native checkpoints) so the
    fixture carries real `carried_from` stamps and carry's own tail append."""
    from daimon_briefing.serialize import carry

    prev = _carry_cp("S-prev", 1, [
        {"text": t, "trust": "inferred", "importance": imp,
         "first_seen": _carry_iso(3)}
        for t, imp in zip(_CARRIED_TEXTS, _CARRIED_IMPORTANCE)
    ])
    new = _carry_cp("S-new", 0, [
        {"text": t, "trust": "inferred", "importance": 5,
         "first_seen": _carry_iso(0)}
        for t in _NATIVE_TEXTS
    ])
    return carry.merge(new, prev, _CARRY_NOW)


def _texts(items):
    return [i.get("text") for i in items]


def test_merged_fixture_is_native_then_carried():
    # Pins the premise of the tests below: carry appends its (older) items at
    # the TAIL of recent_decisions, after every native one.
    cp = _merged_checkpoint()
    decisions = cp["working_context"]["recent_decisions"]
    assert _texts(decisions[:13]) == _NATIVE_TEXTS
    assert all(not d.get("carried_from") for d in decisions[:13])
    assert sorted(_texts(decisions[13:])) == sorted(_CARRIED_TEXTS)
    assert all(d.get("carried_from") == "S-prev" for d in decisions[13:])


def test_cap_spends_every_slot_on_native_decisions(monkeypatch):
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "10")
    sel = briefing.select(briefing.build(_merged_checkpoint(), now=_CARRY_NOW),
                          None, _CARRY_NOW)
    assert _texts(sel.kept["decisions"]) == _NATIVE_TEXTS[3:]
    assert all(not d.get("carried_from") for d in sel.kept["decisions"])
    assert len(sel.dropped["decisions"]) == 11


def test_carried_fill_the_room_native_leaves_heaviest_first(monkeypatch):
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "15")
    sel = briefing.select(briefing.build(_merged_checkpoint(), now=_CARRY_NOW),
                          None, _CARRY_NOW)
    # 13 native, chronological, then the two heaviest carried by #78 weight.
    assert _texts(sel.kept["decisions"])[:13] == _NATIVE_TEXTS
    assert _texts(sel.kept["decisions"])[13:] == ["cdec-03", "cdec-06"]
    assert len(sel.dropped["decisions"]) == 6


def test_budget_drops_carried_before_native_newest_stands_last(monkeypatch):
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "0")  # unbounded: all 21
    b = briefing.build(_merged_checkpoint(), now=_CARRY_NOW)
    assert len(b["decisions"]) == 21
    every = _NATIVE_TEXTS + _CARRIED_TEXTS

    # Explicit 0 (unbounded), never delenv: scar 0036 — an unset var still
    # resolves through ~/.daimon/env on a machine with daimon installed.
    monkeypatch.setenv("DAIMON_BRIEF_MAX_TOKENS", "0")
    baseline = briefing.estimate_tokens(briefing.render_plain(b))
    seen_single = False
    for budget in range(baseline, 0, -2):
        monkeypatch.setenv("DAIMON_BRIEF_MAX_TOKENS", str(budget))
        out = briefing.render_plain(b)
        present = [t for t in every if t in out]
        carried_left = [t for t in present if t in _CARRIED_TEXTS]
        native_left = [t for t in present if t in _NATIVE_TEXTS]
        # Carried go first, lightest first: none survives while a native is gone.
        if carried_left:
            assert native_left == _NATIVE_TEXTS, f"budget {budget}: {present}"
        # Native go oldest first, so the survivors are always a suffix.
        assert native_left == _NATIVE_TEXTS[len(_NATIVE_TEXTS) - len(native_left):], \
            f"budget {budget}: {present}"
        if len(present) == 1:
            seen_single = True
            assert present == ["ndec-12"], f"budget {budget}: {present}"
    assert seen_single, "no budget left exactly one decision standing"


def test_all_native_merge_still_renders_chronologically(monkeypatch):
    # The all-native case (nothing carried) keeps the chronological tail.
    from daimon_briefing.serialize import carry

    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "10")
    prev = _carry_cp("S-prev", 1, [])
    new = _carry_cp("S-new", 0, [
        {"text": t, "trust": "inferred", "importance": 5,
         "first_seen": _carry_iso(0)}
        for t in _NATIVE_TEXTS
    ])
    b = briefing.build(carry.merge(new, prev, _CARRY_NOW), now=_CARRY_NOW)
    sel = briefing.select(b, None, _CARRY_NOW)
    assert _texts(sel.kept["decisions"]) == _NATIVE_TEXTS[3:]
    assert len(sel.dropped["decisions"]) == 3


def test_render_plain_byte_identical_when_unbounded(monkeypatch):
    # N=0: the decisions section must be exactly the item lines, no marker appended.
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "0")
    cp = {"working_context": {"recent_decisions": _decs(3)}, "epistemic_snapshot": {}}
    out = briefing.render_plain(briefing.build(cp))
    assert "earlier decision" not in out
    # decisions section ends cleanly on the last item line
    assert out.rstrip().endswith("- [~ inferred] d2")


# --- Issue #101: contradictions_flagged renders as its own section ----------


def _ckpt_with_contradictions():
    return {
        "session_id": "S1",
        "working_context": {
            "active_topic": {"text": "schema cleanup", "trust": "inferred"},
            "open_questions": [],
            "recent_decisions": [],
        },
        "epistemic_snapshot": {
            "strong_beliefs": [],
            "uncertainties": [],
            "contradictions_flagged": [
                {
                    "text": "claimed the cache was cold, later said it was warm",
                    "trust": "verbatim",
                    "quote": "the cache was warm the whole time",
                },
                {"text": "estimate conflicts with the measured result", "trust": "inferred"},
            ],
        },
    }


def test_contradictions_render_as_own_section():
    text = briefing.render(_ckpt_with_contradictions())
    assert text is not None
    assert "Contradictions flagged:" in text
    assert "claimed the cache was cold, later said it was warm" in text
    assert '"the cache was warm the whole time"' in text  # verbatim quote carried


def test_contradictions_are_trust_tagged_like_other_sections():
    text = briefing.render(_ckpt_with_contradictions())
    # Same item format as every other section: [✓ verbatim] / [~ inferred] marks.
    assert "- [✓ verbatim] claimed the cache was cold" in text
    assert "- [~ inferred] estimate conflicts with the measured result" in text


def test_contradictions_empty_list_renders_nothing(sample_checkpoint):
    # sample_checkpoint carries contradictions_flagged: []
    text = briefing.render(sample_checkpoint)
    assert "Contradiction" not in text


def test_contradictions_missing_key_renders_nothing():
    ckpt = {
        "session_id": "S1",
        "working_context": {
            "active_topic": {"text": "refactor", "trust": "inferred"},
            "open_questions": [{"text": "rename or not", "trust": "inferred"}],
            "recent_decisions": [],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []},
    }
    text = briefing.render(ckpt)
    assert text is not None
    assert "Contradiction" not in text


def test_build_surfaces_contradictions():
    b = briefing.build(_ckpt_with_contradictions())
    assert b is not None
    assert len(b["contradictions"]) == 2


def test_build_briefs_when_only_contradictions_present():
    # A checkpoint whose ONLY signal is a flagged contradiction is still worth surfacing.
    ckpt = {
        "session_id": "S1",
        "working_context": {
            "active_topic": {"text": "", "trust": "inferred"},
            "open_questions": [],
            "recent_decisions": [],
        },
        "epistemic_snapshot": {
            "strong_beliefs": [],
            "uncertainties": [],
            "contradictions_flagged": [{"text": "X vs not-X", "trust": "inferred"}],
        },
    }
    b = briefing.build(ckpt)
    assert b is not None
    assert briefing.render(ckpt) is not None


def test_llm_briefing_prompt_enumerates_contradictions():
    # The opt-in LLM path enumerates sections in its ordering instruction —
    # contradictions must be part of that enumeration (#101).
    assert "contradiction" in briefing._RECONSTRUCT_SYS.lower()


def test_render_plain_handles_missing_overflow_key():
    # defensive: a hand-built b without decisions_overflow must not KeyError
    b = {"external": [], "open_loops": [],
         "decisions": [{"text": "x", "trust": "inferred"}],
         "active_topic": None, "beliefs": [], "uncertainties": []}
    out = briefing.render_plain(b)
    assert "earlier decision" not in out


# ---- #78: decay/recency ordering inside briefing sections ----

_NOW78 = 1_800_000_000.0


def _iso78(days_ago):
    return _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(_NOW78 - days_ago * 86400))


def _ckpt78(open_qs):
    return {
        "session_id": "S78",
        "working_context": {
            "active_topic": {"text": "t", "trust": "inferred"},
            "open_questions": open_qs,
            "recent_decisions": [
                {"text": "older decision", "trust": "inferred", "first_seen": _iso78(9)},
                {"text": "newer decision", "trust": "inferred", "first_seen": _iso78(1)},
            ],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                               "contradictions_flagged": []},
    }


def test_build_orders_open_loops_by_effective_weight():
    b = briefing.build(_ckpt78([
        {"text": "stale minor", "trust": "inferred", "first_seen": _iso78(80), "importance": 2},
        {"text": "fresh loadbearing", "trust": "inferred", "first_seen": _iso78(1), "importance": 9},
    ]), now=_NOW78)
    assert [i["text"] for i in b["open_loops"]] == ["fresh loadbearing", "stale minor"]


def test_build_keeps_decisions_chronological():
    # CHRONOLOGY is the serializer's contract and the tail-cap depends on it —
    # decisions are NEVER weight-reordered.
    b = briefing.build(_ckpt78([{"text": "q", "trust": "inferred"}]), now=_NOW78)
    assert [i["text"] for i in b["decisions"]] == ["older decision", "newer decision"]


def test_build_legacy_items_keep_original_order():
    # No stamps, no importance -> equal neutral weights -> stable sort preserves
    # serializer order (backward compatibility with pre-D-011 checkpoints).
    b = briefing.build(_ckpt78([
        {"text": "first as written", "trust": "inferred"},
        {"text": "second as written", "trust": "inferred"},
    ]), now=_NOW78)
    assert [i["text"] for i in b["open_loops"]] == ["first as written", "second as written"]


# ---- #79: token budget — section-preserving truncation ----


def test_estimate_tokens_is_len_over_four():
    assert briefing.estimate_tokens("x" * 400) == 100
    assert briefing.estimate_tokens("") == 0


def test_truncate_short_text_unchanged():
    assert briefing.truncate_preserving_sections("short", 200) == "short"


def test_truncate_preserves_labeled_sections():
    text = ("preamble filler " * 40
            + "\n**Root Cause:** the cache pinned bad responses\nmore detail\n"
            + "filler again " * 40
            + "\n**Fix:** nonce on retry bypasses the cache\ntrailing detail\n"
            + "outro filler " * 40)
    out = briefing.truncate_preserving_sections(text, 300)
    assert len(out) <= 300
    assert "Root Cause" in out and "cache pinned" in out
    assert "Fix" in out and "nonce" in out
    assert "preamble filler" not in out
    assert "…" in out or "..." in out or "truncated" in out


def test_truncate_without_sections_head_cuts_with_marker():
    text = "no labels here just words " * 50
    out = briefing.truncate_preserving_sections(text, 200)
    assert len(out) <= 200
    assert out.startswith("no labels here")
    assert "…" in out or "..." in out or "truncated" in out


def test_truncate_cuts_sections_not_preamble_when_sections_overflow():
    # #489: the blind head-cut is documented as the SECTION-LESS fallback, but
    # it also fired whenever the sections were found and did not fit — handing
    # back raw preamble and dropping every label. That is the inverse of the
    # contract, and it bites hardest on the longest, most structured items.
    preamble = "unlabeled preamble filler " * 20
    text = (preamble
            + "\n**Problem:** the serializer drops the tail\n"
            + "problem detail " * 20
            + "\n**Root Cause:** the throttle window closes early\n"
            + "cause detail " * 20
            + "\n**Fix:** flush before the window closes\n")
    budget = 400
    # Precondition: the sections alone are over budget, so the fit-branch
    # cannot fire and the fallback is what is under test.
    sections = "\n".join(briefing._SECTION_RE.findall(text))
    assert len(sections) + len(briefing._TRUNCATION_MARKER) > budget

    out = briefing.truncate_preserving_sections(text, budget)
    assert len(out) <= budget
    assert "**Problem:**" in out
    assert not out.startswith("unlabeled preamble")
    assert "…" in out or "..." in out or "truncated" in out


def _fat_checkpoint(n_beliefs=40, n_loops=6):
    def item(i, imp, kind):
        return {"text": f"{kind} number {i} " + "padding words " * 30,
                "trust": "inferred", "importance": imp,
                "first_seen": "2026-07-01T00:00:00Z"}
    return {
        "session_id": "S-fat",
        "working_context": {
            "active_topic": {"text": "the active topic", "trust": "inferred"},
            "open_questions": (
                [{"text": "verify the deploy state", "trust": "inferred",
                  "external_state": True}]
                + [item(i, 9, "loop") for i in range(n_loops)]),
            "recent_decisions": [item(i, 5, "decision") for i in range(10)],
        },
        "epistemic_snapshot": {
            "strong_beliefs": [item(i, 2, "belief") for i in range(n_beliefs)],
            "uncertainties": [item(i, 3, "doubt") for i in range(10)],
            "contradictions_flagged": [],
        },
    }


def test_render_plain_respects_token_budget(monkeypatch):
    monkeypatch.setenv("DAIMON_BRIEF_MAX_TOKENS", "800")
    b = briefing.build(_fat_checkpoint(), now=1_800_000_000.0)
    out = briefing.render_plain(b)
    assert briefing.estimate_tokens(out) <= 800
    # the load-bearing skeleton survives every cut
    assert "VERIFY BEFORE TRUSTING" in out and "verify the deploy state" in out
    assert "Active topic" in out
    assert "cut for budget" in out  # dropped content is announced, never silent


def test_render_plain_budget_zero_is_unbounded(monkeypatch):
    monkeypatch.setenv("DAIMON_BRIEF_MAX_TOKENS", "0")
    # #1044: this test is about the TOKEN budget's own zero-is-unbounded rule
    # in isolation. The fat checkpoint below is well past the byte ceiling's
    # default too, so that SEPARATE check is disabled here on purpose.
    monkeypatch.setenv("DAIMON_BRIEF_MAX_BYTES", "0")
    b = briefing.build(_fat_checkpoint(), now=1_800_000_000.0)
    out = briefing.render_plain(b)
    assert briefing.estimate_tokens(out) > 800  # nothing dropped
    assert "cut for budget" not in out


def test_render_plain_drops_low_weight_background_before_open_loops(monkeypatch):
    monkeypatch.setenv("DAIMON_BRIEF_MAX_TOKENS", "800")
    b = briefing.build(_fat_checkpoint(), now=1_800_000_000.0)
    out = briefing.render_plain(b)
    # importance-9 open loops survive; the importance-2 belief wall goes first
    assert "loop number 0" in out
    assert "belief number 39" not in out


def test_render_plain_under_budget_untouched(monkeypatch, sample_checkpoint):
    monkeypatch.setenv("DAIMON_BRIEF_MAX_TOKENS", "3000")
    b = briefing.build(sample_checkpoint, now=1_800_000_000.0)
    out = briefing.render_plain(b)
    assert "cut for budget" not in out and "PR #6" in out


# ---- #1044: hard byte ceiling on the FINAL rendered briefing ----
#
# A separate, LATER check than the #79 token budget above: applied to the
# whole assembled text (rulings + panels + cognitive body), measured in
# UTF-8 bytes, because bytes never undershoot the characters or UTF-16 units
# a host counts.

_CEILING_RULINGS = [
    rulings._RULING_HEADER,
    "- R-1: never let a briefing spill past the host's own preview limit.",
]


def _byte_ceiling_checkpoint():
    def item(i, kind, **extra):
        return {"text": f"{kind} {i} " + ("padding words " * 30),
                "trust": "inferred", "importance": 5,
                "first_seen": "2026-07-01T00:00:00Z", **extra}
    return {
        "session_id": "S-byte-ceiling",
        "working_context": {
            "active_topic": {"text": "byte ceiling stress test", "trust": "inferred"},
            "open_questions": (
                [item(i, "external fact", external_state=True) for i in range(6)]
                + [item(i, "loop") for i in range(6)]
            ),
            "recent_decisions": [item(i, "decision") for i in range(10)],
        },
        "epistemic_snapshot": {
            "strong_beliefs": [item(i, "belief") for i in range(20)],
            "uncertainties": [item(i, "doubt") for i in range(10)],
            "contradictions_flagged": [item(i, "contradiction") for i in range(5)],
        },
    }


def test_byte_ceiling_caps_output_and_preserves_rulings(monkeypatch):
    # Token budget disabled so only the byte ceiling is under test.
    monkeypatch.setenv("DAIMON_BRIEF_MAX_TOKENS", "0")
    monkeypatch.setenv("DAIMON_BRIEF_MAX_BYTES", "900")
    b = briefing.build(_byte_ceiling_checkpoint(), now=1_800_000_000.0)
    out = briefing.render_plain(b, furniture=briefing.Furniture(rulings=tuple(_CEILING_RULINGS)))
    # #1128: the rulings, the greeting and the newest decision are fixed
    # furniture, and here they alone exceed 900 bytes. Nothing is blindly cut
    # to force a fit: the render says by how much it is over, and keeps them.
    assert "bytes over the 900-byte budget" in out
    assert out.splitlines()[0].startswith("While you were away")
    for line in _CEILING_RULINGS:
        assert line in out
    # Where the fixed part fits, the ceiling holds and no marker appears.
    monkeypatch.setenv("DAIMON_BRIEF_MAX_BYTES", "2600")
    out = briefing.render_plain(b, furniture=briefing.Furniture(rulings=tuple(_CEILING_RULINGS)))
    assert len(out.encode("utf-8")) <= 2600
    assert "bytes over the" not in out
    for line in _CEILING_RULINGS:
        assert line in out


def test_byte_ceiling_drops_items_without_the_hard_backstop(monkeypatch):
    # A ceiling loose enough that dropping items (the same _DROP_ORDER the
    # token budget uses) is enough on its own. The raw tail-cut backstop
    # must never fire here.
    monkeypatch.setenv("DAIMON_BRIEF_MAX_TOKENS", "0")
    monkeypatch.setenv("DAIMON_BRIEF_MAX_BYTES", "15000")
    b = briefing.build(_byte_ceiling_checkpoint(), now=1_800_000_000.0)
    out = briefing.render_plain(b, furniture=briefing.Furniture(rulings=tuple(_CEILING_RULINGS)))
    assert len(out.encode("utf-8")) <= 15000
    assert "cut for budget" in out
    assert "bytes over the" not in out
    for line in _CEILING_RULINGS:
        assert line in out


def test_byte_ceiling_zero_disables(monkeypatch):
    monkeypatch.setenv("DAIMON_BRIEF_MAX_TOKENS", "0")
    monkeypatch.setenv("DAIMON_BRIEF_MAX_BYTES", "0")
    b = briefing.build(_byte_ceiling_checkpoint(), now=1_800_000_000.0)
    out = briefing.render_plain(b, furniture=briefing.Furniture(rulings=tuple(_CEILING_RULINGS)))
    assert len(out.encode("utf-8")) > 900
    assert "truncated" not in out


def test_byte_ceiling_leaves_small_briefings_untouched(monkeypatch, sample_checkpoint):
    monkeypatch.setenv("DAIMON_BRIEF_MAX_TOKENS", "3000")
    monkeypatch.delenv("DAIMON_BRIEF_MAX_BYTES", raising=False)  # real default (9728)
    b = briefing.build(sample_checkpoint, now=1_800_000_000.0)
    out = briefing.render_plain(b)
    assert "truncated" not in out and "PR #6" in out


def test_line_marks_carried_items():
    carried = {"text": "old loop", "trust": "inferred", "carried_from": "S-0"}
    native = {"text": "fresh loop", "trust": "inferred"}
    assert "[carried]" in briefing._line(carried)
    assert "[carried]" not in briefing._line(native)


def test_line_renders_because_clause():
    # F4: the decision travels WITH its reasoning — a decision whose why got
    # compacted away invites re-litigation.
    item = {"text": "soft-clip over hard clamp", "trust": "inferred",
            "because": "the clamp erased ordering in tied groups"}
    line = briefing._line(item)
    assert "— because the clamp erased ordering in tied groups" in line


def test_line_no_because_renders_clean():
    item = {"text": "soft-clip over hard clamp", "trust": "inferred"}
    assert "because" not in briefing._line(item)


def test_line_renders_world_checked_badge():
    # #525: trusted ground — the world agreed with this item moments ago.
    item = {"text": "PR #60 awaiting review", "trust": "inferred",
            "carried_from": "S-old", "_worldcheck_confirmed": True}
    assert "[✓ world-checked]" in briefing._line(item)


def test_line_no_badge_without_confirmation():
    item = {"text": "PR #60 awaiting review", "trust": "inferred",
            "carried_from": "S-old"}
    assert "world-checked" not in briefing._line(item)


def test_line_contradiction_suppresses_the_ground_badge():
    # An item confirmed on one axis and contradicted on another is NOT
    # ground — the contradiction is the louder, truer surface.
    item = {"text": "PR #60 awaiting review", "trust": "inferred",
            "carried_from": "S-old", "_worldcheck_confirmed": True,
            "_worldcheck": {"note": "#60 merged", "status": "merged"}}
    line = briefing._line(item)
    assert "world-checked" not in line
    assert "#60 merged" in line


def test_line_carried_marker_precedes_quote():
    item = {"text": "old decision", "trust": "verbatim",
            "quote": "the exact words", "carried_from": "S-0"}
    line = briefing._line(item)
    assert line.index("[carried]") < line.index("the exact words")


# ---- #480 slice 1: resolve handles on open-loop-class items ----


def test_line_renders_id_suffix_when_briefable():
    item = {"text": "chunk threshold unclear", "trust": "inferred", "id": "o-3f2a9c"}
    assert "[o-3f2a9c]" in briefing._line(item, briefable=True)


def test_line_omits_id_suffix_when_not_briefable():
    item = {"text": "adopt the D-007 prompt", "trust": "verbatim", "id": "r-aa11bb"}
    assert "[r-aa11bb]" not in briefing._line(item, briefable=False)


def test_line_legacy_item_without_id_unaffected_by_briefable_flag():
    # A legacy item (no id yet) must render identically whether or not its
    # section is briefable — no suffix, no crash.
    item = {"text": "old loop, no id yet", "trust": "inferred"}
    assert briefing._line(item, briefable=True) == briefing._line(item, briefable=False)


def test_render_plain_shows_handle_for_open_loop_item():
    cp = {"working_context": {"open_questions": [
              {"text": "chunk threshold unclear", "trust": "inferred", "id": "o-3f2a9c"}]},
          "epistemic_snapshot": {}}
    out = briefing.render_plain(briefing.build(cp))
    assert "[o-3f2a9c]" in out


def test_render_plain_shows_handle_for_uncertainty_item():
    cp = {"working_context": {}, "epistemic_snapshot": {"uncertainties": [
              {"text": "not sure retries are safe", "trust": "inferred", "id": "u-11aa22"}]}}
    out = briefing.render_plain(briefing.build(cp))
    assert "[u-11aa22]" in out


def test_render_plain_shows_handle_for_external_item():
    cp = {"working_context": {"open_questions": [
              {"text": "PR #6 state", "trust": "verbatim", "quote": "I'll merge it",
               "external_state": True, "id": "o-77bb88"}]},
          "epistemic_snapshot": {}}
    out = briefing.render_plain(briefing.build(cp))
    assert "[o-77bb88]" in out


def test_render_plain_never_suffixes_decisions_with_id():
    cp = {"working_context": {"recent_decisions": [
              {"text": "adopt D-007 prompt", "trust": "verbatim", "id": "r-abc123"}]},
          "epistemic_snapshot": {}}
    out = briefing.render_plain(briefing.build(cp))
    assert "[r-abc123]" not in out


def test_render_plain_never_suffixes_beliefs_with_id():
    cp = {"working_context": {}, "epistemic_snapshot": {"strong_beliefs": [
              {"text": "extractive pinning prevents fact loss", "trust": "inferred",
               "id": "s-99aa88"}]}}
    out = briefing.render_plain(briefing.build(cp))
    assert "[s-99aa88]" not in out


def test_render_plain_legacy_open_loop_without_id_renders_unchanged():
    cp = {"working_context": {"open_questions": [
              {"text": "chunk threshold unclear", "trust": "inferred"}]},
          "epistemic_snapshot": {}}
    out = briefing.render_plain(briefing.build(cp))
    lines = out.splitlines()
    assert "- [~ inferred] chunk threshold unclear" in lines


# ---- #134: null text/quote must render, not crash (torn/legacy checkpoint) ----


def test_line_tolerates_null_text_and_quote():
    # dict.get returns the stored None for a present-but-null key, so the old
    # .get("text", "").strip() raised AttributeError. Must not raise now.
    assert isinstance(briefing._line({"text": None, "trust": "inferred"}), str)
    assert isinstance(
        briefing._line({"text": None, "trust": "verbatim", "quote": None}), str)


def test_nonempty_tolerates_null_text():
    assert briefing._nonempty({"text": None, "trust": "inferred"}) is False


def test_build_drops_null_text_item_and_renders_good_ones():
    # End-to-end: one null-text item among good items must not take down the
    # whole render — the bad item drops, the good items still show.
    cp = {"working_context": {"recent_decisions": [
              {"text": None, "trust": "inferred"},
              {"text": "shipped the fix", "trust": "inferred"}]},
          "epistemic_snapshot": {}}
    out = briefing.render_plain(briefing.build(cp))
    assert "shipped the fix" in out


# ---- #30: trust-class integrity — the differentiator's own guarantees ----


def _llm_briefing_env(monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_BRIEFING", "1")
    monkeypatch.setenv("DAIMON_LLM_BASE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("DAIMON_LLM_API_KEY", "sk-test")
    monkeypatch.setenv("DAIMON_LLM_MODEL", "test-model")


def test_llm_render_rejected_when_verbatim_quote_missing(sample_checkpoint, monkeypatch):
    # The LLM path used to print whatever came back — a verbatim pin could be
    # silently dropped or reworded. A render that loses any verbatim quote is
    # rejected and the deterministic render takes over (#30).
    _llm_briefing_env(monkeypatch)
    from daimon_briefing.serialize import llm
    monkeypatch.setattr(llm, "chat",
                        lambda *a, **k: "a fluent briefing that quotes nothing")
    out = briefing.render(sample_checkpoint)
    # deterministic fallback: every verbatim quote is present, mechanically
    assert "I'll merge it myself later from the GitHub UI" in out
    assert "do we chunk below 1200 lines or single-pass?" in out


def test_llm_render_accepted_when_quotes_survive(sample_checkpoint, monkeypatch):
    _llm_briefing_env(monkeypatch)
    from daimon_briefing.serialize import llm
    faithful = (
        "While you were away: verify PR #6 first — "
        '"I\'ll merge it myself later from the GitHub UI". '
        'Open: "do we chunk below 1200 lines or single-pass?". '
        'Decided: "we adopt the D-007 prompt for the serializer".'
    )
    monkeypatch.setattr(llm, "chat", lambda *a, **k: faithful)
    assert briefing.render(sample_checkpoint) == faithful


def test_llm_render_rejected_when_topic_quote_missing(sample_checkpoint, monkeypatch):
    # active_topic is a singleton item, not a list, so it used to skip the
    # quote gate entirely — a dropped or reworded topic quote sailed through
    # while every list-section quote was checked (#161).
    _llm_briefing_env(monkeypatch)
    from daimon_briefing.serialize import llm
    sample_checkpoint["working_context"]["active_topic"] = {
        "text": "Wiring the on_session_end hook",
        "trust": "verbatim",
        "quote": "let's wire the on_session_end hook next",
    }
    unfaithful = (  # every LIST quote survives; only the topic quote is lost
        'Verify: "I\'ll merge it myself later from the GitHub UI". '
        'Open: "do we chunk below 1200 lines or single-pass?". '
        'Decided: "we adopt the D-007 prompt for the serializer".'
    )
    monkeypatch.setattr(llm, "chat", lambda *a, **k: unfaithful)
    out = briefing.render(sample_checkpoint)
    assert out != unfaithful  # rejected — deterministic fallback took over
    assert "Wiring the on_session_end hook" in out


def test_llm_render_accepted_when_topic_quote_survives(sample_checkpoint, monkeypatch):
    _llm_briefing_env(monkeypatch)
    from daimon_briefing.serialize import llm
    sample_checkpoint["working_context"]["active_topic"] = {
        "text": "Wiring the on_session_end hook",
        "trust": "verbatim",
        "quote": "let's wire the on_session_end hook next",
    }
    faithful = (
        'Topic: "let\'s wire the on_session_end hook next". '
        'Verify: "I\'ll merge it myself later from the GitHub UI". '
        'Open: "do we chunk below 1200 lines or single-pass?". '
        'Decided: "we adopt the D-007 prompt for the serializer".'
    )
    monkeypatch.setattr(llm, "chat", lambda *a, **k: faithful)
    assert briefing.render(sample_checkpoint) == faithful


def test_llm_render_tolerates_rewrapped_whitespace(sample_checkpoint, monkeypatch):
    # LLMs re-wrap lines; a quote split across a newline is still intact.
    _llm_briefing_env(monkeypatch)
    from daimon_briefing.serialize import llm
    rewrapped = (
        'Verify: "I\'ll merge it myself\nlater from the GitHub UI".\n'
        'Open: "do we chunk below 1200\nlines or single-pass?".\n'
        'Decided: "we adopt the D-007\nprompt for the serializer".'
    )
    monkeypatch.setattr(llm, "chat", lambda *a, **k: rewrapped)
    assert briefing.render(sample_checkpoint) == rewrapped


def test_budget_truncation_never_rewrites_verbatim_text(monkeypatch):
    # #23 froze verbatim text in carry; render must honor the same rule —
    # budget pressure truncates INFERRED items first, verbatim text stays
    # byte-intact (#30).
    monkeypatch.setenv("DAIMON_BRIEF_MAX_TOKENS", "400")
    long_verbatim = "the exact verbatim wording " + "alpha bravo " * 60
    long_inferred = "an inferred summary " + "charlie delta " * 60
    cp = {
        "session_id": "S-v",
        "working_context": {
            "active_topic": {"text": "topic", "trust": "inferred"},
            "open_questions": [
                {"text": long_verbatim, "trust": "verbatim", "importance": 9,
                 "first_seen": "2026-07-01T00:00:00Z"},
                {"text": long_inferred, "trust": "inferred", "importance": 9,
                 "first_seen": "2026-07-01T00:00:00Z"},
            ],
            "recent_decisions": [],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                               "contradictions_flagged": []},
    }
    b = briefing.build(cp, now=1_800_000_000.0)
    out = briefing.render_plain(b)
    # Verbatim: either byte-intact (render strips trailing whitespace) or
    # dropped whole — a rewritten-in-place verbatim text is the violation.
    assert (long_verbatim.strip() in out
            or "the exact verbatim wording" not in out), \
        "verbatim text was truncated in place — rewritten, not dropped"
    # Budget pressure DID land on the inferred item (proves the exemption is
    # doing work, not that the budget never fired).
    assert long_inferred.strip() not in out


def test_mark_untagged_trust_is_not_inferred():
    # An item with no trust class must not be presented as a confident
    # "~ inferred" — that is a classification it never earned (#30). The
    # recall CLI already says "untagged"; the briefing must agree.
    assert briefing._mark({"text": "x"}) == "? untagged"
    assert briefing._mark({"text": "x", "trust": ""}) == "? untagged"
    assert briefing._mark({"text": "x", "trust": "inferred"}) == "~ inferred"
    assert briefing._mark({"text": "x", "trust": "verbatim"}) == "✓ verbatim"


# ---- #103: closed loops leave the briefing, by the view ----
#
# #1132 PR 7b: these pinned `briefing.withhold`. The same rules now live in
# `view.closing_event` / `view.classify` (what the reader may see) and
# `briefing.stamp` (the machine-claim marks), over a snapshot of plain data.


def _res_evt(ref, status="resolved", text=""):
    e = {"ts": "2026-07-07T00:00:00Z", "kind": "resolution",
         "item_ref": ref, "status": status}
    if text:
        e["item_text"] = text
    return e


def test_resolved_by_exact_id():
    cp = {"working_context": {"open_questions": [
        {"text": "is the gateway stable", "id": "o-aaa"},
        {"text": "does carry hold", "id": "o-bbb"}]}}
    filtered, opened, candidates = shown(
        cp, synthetic({"o-aaa": _res_evt("o-aaa")}))
    texts = [i["text"] for i in filtered["working_context"]["open_questions"]]
    assert texts == ["does carry hold"]
    assert (opened.suppressed, opened.withheld) == (1, ())
    assert candidates == []
    assert len(cp["working_context"]["open_questions"]) == 2  # input untouched


def test_reopen_event_does_not_close_the_loop():
    cp = {"working_context": {"open_questions": [{"text": "x y z", "id": "o-aaa"}]}}
    filtered, opened, candidates = shown(
        cp, synthetic({"o-aaa": _res_evt("o-aaa", status="reopened")}))
    assert (opened.suppressed, opened.withheld) == (0, ())
    assert candidates == []
    assert filtered["working_context"]["open_questions"]


def test_legacy_idless_item_closed_by_item_text_fuzzy():
    cp = {"working_context": {"open_questions": [
        {"text": "release pipeline approval step still awaiting manual gate"}]}}  # no id
    ev = _res_evt("o-old01", text="release pipeline manual approval gate awaiting")
    filtered, opened, candidates = shown(cp, synthetic({"o-old01": ev}))
    assert filtered["working_context"]["open_questions"] == []
    assert opened.suppressed == 1
    assert candidates == []


def test_id_bearing_item_never_fuzzy_closed():
    cp = {"working_context": {"open_questions": [
        {"text": "release pipeline manual approval gate awaiting", "id": "o-live1"}]}}
    ev = _res_evt("o-old01", text="release pipeline manual approval gate awaiting")
    _filtered, opened, candidates = shown(cp, synthetic({"o-old01": ev}))
    assert opened.suppressed == 0  # exact text match but id-bearing: never fuzzy-bound
    assert candidates == []


def test_live_idless_item_survives_id_bearing_resolved_overlap():
    # #145: the resolved loop carries a REAL stamped id (kind initial + hex,
    # store._stamp_item_ids shape) — exact id match already covers it fully,
    # so its text must not sit in the fuzzy pool where a live id-less legacy
    # item that merely resembles it would be silently withheld.
    cp = {"working_context": {"open_questions": [
        {"text": "release pipeline approval step still awaiting manual gate"}]}}  # no id
    ev = _res_evt("o-3f2a9c", text="release pipeline manual approval gate awaiting")
    filtered, opened, candidates = shown(cp, synthetic({"o-3f2a9c": ev}))
    assert opened.suppressed == 0
    assert candidates == []
    assert filtered["working_context"]["open_questions"] == \
        cp["working_context"]["open_questions"]


def test_idless_resolution_still_fuzzy_suppresses_among_id_bearing_ones():
    # #145 pin: restricting the fuzzy pool to id-less resolutions must not
    # break genuine legacy suppression — a resolved item whose OWN ref is not
    # id-shaped still fuzzy-binds its id-less live twin, even when id-bearing
    # resolutions sit alongside it in the same resolutions fold.
    cp = {"working_context": {"open_questions": [
        {"text": "release pipeline approval step still awaiting manual gate"}]}}  # no id
    legacy_ev = _res_evt("pipeline gate loop",  # legacy ref: not id-shaped
                         text="release pipeline manual approval gate awaiting")
    id_ev = _res_evt("o-9bd41e", text="gateway retry budget confirmed stable")
    snap = synthetic({"pipeline gate loop": legacy_ev, "o-9bd41e": id_ev})
    filtered, opened, candidates = shown(cp, snap)
    assert filtered["working_context"]["open_questions"] == []
    assert opened.suppressed == 1
    item = cp["working_context"]["open_questions"][0]
    # bound to the legacy event, not the id one
    assert view.closing_event(item, snap) is legacy_ev
    assert candidates == []


def test_exact_id_suppression_unchanged_by_fuzzy_pool_restriction():
    # #145 pin: excluding an id-bearing resolution from the FUZZY pool must
    # not weaken its EXACT suppression — the item carrying that id still drops.
    cp = {"working_context": {"open_questions": [
        {"text": "release pipeline manual approval gate awaiting", "id": "o-3f2a9c"}]}}
    ev = _res_evt("o-3f2a9c", text="release pipeline manual approval gate awaiting")
    filtered, opened, candidates = shown(cp, synthetic({"o-3f2a9c": ev}))
    assert filtered["working_context"]["open_questions"] == []
    assert opened.suppressed == 1
    assert candidates == []


def test_nothing_resolved_or_quarantined_changes_nothing():
    cp = {"working_context": {"open_questions": [{"text": "x", "id": "o-a"}]}}
    filtered, opened, candidates = shown(cp, synthetic({}))
    assert filtered == cp
    assert (opened.suppressed, opened.withheld, candidates) == (0, (), [])


def test_resolved_covers_strong_beliefs():
    # #103 I2: the withhold pass used to iterate only carry._CARRIED_KINDS
    # (3 of 5 item kinds), so a resolved strong_beliefs id never suppressed —
    # even though `daimon resolve` accepts it. All five schema.ITEM_LISTS
    # kinds are covered; carry's own 3-kind carry policy is untouched.
    cp = {"epistemic_snapshot": {"strong_beliefs": [
        {"text": "extractive pinning prevents silent fact loss", "id": "b-aaa"}]}}
    filtered, opened, candidates = shown(
        cp, synthetic({"b-aaa": _res_evt("b-aaa")}))
    assert filtered["epistemic_snapshot"]["strong_beliefs"] == []
    assert opened.suppressed == 1
    assert candidates == []


def test_resolved_covers_contradictions_flagged():
    cp = {"epistemic_snapshot": {"contradictions_flagged": [
        {"text": "conflicting claims about the gateway", "id": "c-aaa"}]}}
    filtered, opened, candidates = shown(
        cp, synthetic({"c-aaa": _res_evt("c-aaa")}))
    assert filtered["epistemic_snapshot"]["contradictions_flagged"] == []
    assert opened.suppressed == 1
    assert candidates == []


# ---- #1109 PR 2: a human quarantine, value-keyed ----


_QVALUE = "the deploy key rotation runbook was fabricated by the agent"


def test_view_drops_quarantined_id_bearing_item():
    cp = {"working_context": {"recent_decisions": [
        {"text": _QVALUE, "id": "d-aaa"}]}}
    filtered, opened, candidates = shown(
        cp, synthetic(quarantine=qkeys(_QVALUE)))
    assert filtered["working_context"]["recent_decisions"] == []
    [w] = opened.withheld
    assert (w.item_id, w.reason, w.kind) == ("d-aaa", "quarantine", "decision")
    assert candidates == []


def test_view_drops_quarantined_id_less_item():
    # Unlike the resolved-events pool, quarantine has no id-bearing exemption
    # — surviving an id change (carry, re-extraction) is the whole point.
    cp = {"working_context": {"recent_decisions": [{"text": _QVALUE}]}}
    filtered, opened, _candidates = shown(
        cp, synthetic(quarantine=qkeys(_QVALUE)))
    assert filtered["working_context"]["recent_decisions"] == []
    assert len(opened.withheld) == 1


def test_quarantine_matches_quote_field_too():
    cp = {"working_context": {"recent_decisions": [
        {"text": "short label", "quote": _QVALUE, "id": "d-bbb"}]}}
    filtered, _opened, _candidates = shown(
        cp, synthetic(quarantine=qkeys(_QVALUE)))
    assert filtered["working_context"]["recent_decisions"] == []


def test_quarantine_scoped_by_kind():
    cp = {"working_context": {"recent_decisions": [{"text": _QVALUE, "id": "d-a"}]},
         "epistemic_snapshot": {"strong_beliefs": [{"text": _QVALUE, "id": "b-a"}]}}
    # Quarantined as a DECISION only — the identical-text belief survives.
    filtered, _opened, _candidates = shown(
        cp, synthetic(quarantine=qkeys(_QVALUE, kind="decision")))
    assert filtered["working_context"]["recent_decisions"] == []
    assert filtered["epistemic_snapshot"]["strong_beliefs"] == \
        cp["epistemic_snapshot"]["strong_beliefs"]


def test_quarantine_wins_over_supersede_candidate_stamp():
    # A quarantined item is dropped outright, never stamped as a live
    # suggestion — design §5: the view's decision wins over every machine
    # signal, because `stamp` only ever sees what the view kept.
    cp = {"working_context": {"open_questions": [
        {"text": _QVALUE, "id": "o-aaa"}]}}
    ev = _res_evt("o-aaa", status="supersede-candidate:o-3f2a9c11")
    filtered, opened, candidates = shown(
        cp, synthetic({"o-aaa": ev}, quarantine=qkeys(_QVALUE, kind="question")))
    assert filtered["working_context"]["open_questions"] == []
    assert candidates == []
    assert len(opened.withheld) == 1


def test_a_forgotten_value_is_dropped_and_not_listed():
    from daimon_briefing import normalize
    cp = {"working_context": {"recent_decisions": [
        {"text": _QVALUE, "id": "d-aaa"}]}}
    filtered, opened, _candidates = shown(
        cp, synthetic(forgotten={normalize.content_key(_QVALUE)}))
    assert filtered["working_context"]["recent_decisions"] == []
    # withheld, but as `forgotten`: it carries no text and no quarantine id
    assert [w.reason for w in opened.withheld] == ["forgotten"]


# ---- #14: supersede-candidate is a live SUGGESTION, stamped not dropped ----


def test_candidate_kept_and_stamped():
    cp = {"working_context": {"recent_decisions": [
        {"text": "use the old gateway timeout", "id": "r-old"}]}}
    resolutions = {"r-old": _res_evt("r-old", status="supersede-candidate:r-9f3a2b")}
    filtered, opened, candidates = shown(cp, synthetic(resolutions))
    # item PRESENT in filtered, and stamped on the returned copy only.
    kept = filtered["working_context"]["recent_decisions"]
    assert len(kept) == 1
    assert kept[0]["id"] == "r-old"
    assert kept[0]["_supersede_candidate"] == "r-9f3a2b"
    assert (opened.suppressed, opened.withheld) == (0, ())
    assert len(candidates) == 1
    assert candidates[0][0] == "recent_decisions"
    assert candidates[0][1]["id"] == "r-old"
    assert candidates[0][1]["_supersede_candidate"] == "r-9f3a2b"
    assert candidates[0][2]["status"] == "supersede-candidate:r-9f3a2b"
    # input checkpoint is never mutated — no transient field, ever.
    assert "_supersede_candidate" not in cp["working_context"]["recent_decisions"][0]


def test_candidate_malformed_new_id_never_stamped():
    # The status field is free-form by design, so a candidate's payload can
    # carry arbitrary text ("supersede-candidate:o-new1a; echo pwned"). That
    # text would ride verbatim into the rendered confirm-command suggestion
    # AND the hook-injected LLM context — an injection surface. Only an
    # id-shaped payload earns a stamp; a malformed machine claim earns no
    # surface at all: no stamp, no candidates entry, item stays live and
    # renders normally.
    cp = {"working_context": {"open_questions": [
        {"text": "is the gateway stable", "id": "o-aaa"}]}}
    filtered, opened, candidates = shown(cp, synthetic({"o-aaa": _res_evt(
        "o-aaa", status="supersede-candidate:o-new1a; echo pwned")}))
    assert (opened.suppressed, opened.withheld) == (0, ())
    assert candidates == []
    kept = filtered["working_context"]["open_questions"]
    assert len(kept) == 1
    assert "_supersede_candidate" not in kept[0]
    assert "pwned" not in briefing._line(kept[0])


def test_candidate_conforming_id_still_stamps():
    # Regression pair for the shape gate: a real serializer-shaped id
    # (kind initial + hex slice, optional counter suffix) must still stamp.
    cp = {"working_context": {"open_questions": [
        {"text": "is the gateway stable", "id": "o-aaa"}]}}
    filtered, opened, candidates = shown(cp, synthetic({"o-aaa": _res_evt(
        "o-aaa", status="supersede-candidate:o-1a2b3c-2")}))
    assert opened.withheld == ()
    assert len(candidates) == 1
    assert filtered["working_context"]["open_questions"][0][
        "_supersede_candidate"] == "o-1a2b3c-2"


def test_hard_supersede_still_drops():
    # Regression: a hard "superseded-by" (cli) resolution still drops the
    # item exactly as before, and candidates comes back empty.
    cp = {"working_context": {"open_questions": [
        {"text": "is the gateway stable", "id": "o-aaa"}]}}
    filtered, opened, candidates = shown(cp, synthetic({"o-aaa": _res_evt(
        "o-aaa", status="superseded-by:o-new")}))
    assert filtered["working_context"]["open_questions"] == []
    assert opened.suppressed == 1
    assert candidates == []


def test_line_renders_candidate_annotation():
    item = {"text": "use the old gateway timeout", "id": "r-old",
            "_supersede_candidate": "r-new"}
    line = briefing._line(item)
    assert "likely superseded by r-new" in line
    assert "daimon resolve r-old --status superseded-by:r-new" in line


def test_line_renders_candidate_reject_hint():
    # #111: a human who disagrees with the machine's guess needs a printed
    # path too — the reject command rides alongside the confirm command.
    item = {"text": "use the old gateway timeout", "id": "r-old",
            "_supersede_candidate": "r-new"}
    line = briefing._line(item)
    assert "reject: daimon reverify r-old" in line


def test_reopen_clears_candidate_flag():
    # A reopen event as the LATEST event means the item is neither resolved
    # nor a candidate — no drop, no stamp, no annotation.
    cp = {"working_context": {"recent_decisions": [
        {"text": "use the old gateway timeout", "id": "r-old"}]}}
    filtered, opened, candidates = shown(
        cp, synthetic({"r-old": _res_evt("r-old", status="reopened")}))
    assert (opened.suppressed, opened.withheld) == (0, ())
    assert candidates == []
    kept = filtered["working_context"]["recent_decisions"]
    assert "_supersede_candidate" not in kept[0]


# ---- #480 slice 4: a pending AGENT claim is stamped, not dropped ----


def _agent_evt(ref, evidence, text=""):
    e = {"ts": "2026-08-01T00:00:00Z", "kind": "resolution",
         "item_ref": ref, "status": "resolving-candidate", "source": "agent",
         "note": evidence}
    if text:
        e["item_text"] = text
    return e


def test_stamps_pending_agent_claim():
    cp = {"working_context": {"open_questions": [
        {"text": "does carry hold", "id": "o-aaa"}]}}
    resolutions = {"o-aaa": _agent_evt("o-aaa", "the PR merged clean")}
    filtered, opened, candidates = shown(cp, synthetic(resolutions))
    kept = filtered["working_context"]["open_questions"]
    assert len(kept) == 1
    assert kept[0]["_agent_claim"] == "the PR merged clean"
    assert (opened.suppressed, opened.withheld) == (0, ())
    # A pending agent claim is its own stamp, not a #14 supersede-candidate —
    # `candidates` (status --suppressed's subsection) must stay untouched.
    assert candidates == []
    # input checkpoint is never mutated — no transient field, ever.
    assert "_agent_claim" not in cp["working_context"]["open_questions"][0]


def test_agent_verified_item_is_dropped_like_ordinary_resolution():
    # #480 slice 3's confirming status ("resolved-agent-verified") is NOT one
    # of is_resolved's exempt prefixes — a verified claim closes the loop
    # exactly like any ordinary human resolution, no special-casing needed.
    cp = {"working_context": {"open_questions": [
        {"text": "does carry hold", "id": "o-aaa"}]}}
    evt = _res_evt("o-aaa", status="resolved-agent-verified")
    evt["source"] = "serializer"
    filtered, opened, candidates = shown(cp, synthetic({"o-aaa": evt}))
    assert filtered["working_context"]["open_questions"] == []
    assert opened.suppressed == 1
    assert candidates == []


def test_reopen_clears_agent_claim_stamp():
    cp = {"working_context": {"open_questions": [
        {"text": "does carry hold", "id": "o-aaa"}]}}
    filtered, opened, candidates = shown(
        cp, synthetic({"o-aaa": _res_evt("o-aaa", status="reopened")}))
    assert (opened.suppressed, opened.withheld) == (0, ())
    assert candidates == []
    kept = filtered["working_context"]["open_questions"]
    assert "_agent_claim" not in kept[0]


def test_line_renders_agent_claim_annotation():
    item = {"text": "release approved", "id": "o-aaa",
            "_agent_claim": "the user merged PR #6"}
    line = briefing._line(item)
    assert '⚠ agent claims resolved — unverified: "the user merged PR #6"' in line
    assert "confirm: daimon resolve o-aaa --status resolved" in line
    assert "reject: daimon reverify o-aaa" in line


def test_line_no_agent_claim_annotation_when_absent():
    item = {"text": "release approved", "id": "o-aaa"}
    line = briefing._line(item)
    assert "agent claims resolved" not in line


def test_line_truncates_long_agent_claim_evidence():
    long_quote = "x" * 200
    item = {"text": "release approved", "id": "o-aaa", "_agent_claim": long_quote}
    line = briefing._line(item)
    assert long_quote not in line
    assert "…" in line
    assert "x" * 121 not in line


def test_line_short_agent_claim_evidence_untruncated():
    quote = "shipped in v0.9"
    item = {"text": "release approved", "id": "o-aaa", "_agent_claim": quote}
    line = briefing._line(item)
    assert f'"{quote}"' in line
    assert "…" not in line


def test_corroboration_badge_suppressed_with_agent_claim():
    # Same philosophy as the #14/#365 suppressions just above: a witness
    # count printed beside "this claim is unverified" would read as support
    # for a claim that has not earned it.
    item = {"_corroborated": 3, "_agent_claim": "quote"}
    assert briefing.corroboration_badge(item) == ""


# ---- #215: staleness budget — stamp_stale_carried() ----
#
# Agreement between agent-written sources (a fresh checkpoint restating a
# carried item) is not corroboration. stamp_stale_carried flags carried items
# whose EFFECTIVE last-verified age — max of last_verified, the latest
# resolutions event ts, first_seen (fallback, in that priority) — exceeds
# threshold_days. Pure: now and threshold_days injected, no I/O (mirrors
# _status_health). `_stale` is its second return value, the stale items.

_NOW215 = 1_900_000_000  # whole seconds — round-trips exactly through the
                        # ISO-8601 stamp format (no sub-second precision).


def _ts215_secs(seconds_before_now):
    return _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(_NOW215 - seconds_before_now))


def _ts215(days_before_now):
    return _ts215_secs(days_before_now * 86400)


def _stale(checkpoint, resolutions):
    return briefing.stamp_stale_carried(
        checkpoint, resolutions, _NOW215, threshold_days=7.0)[1]


def _cp215(open_qs):
    return {
        "working_context": {
            "active_topic": {"text": "t", "trust": "inferred"},
            "open_questions": open_qs,
            "recent_decisions": [],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                               "contradictions_flagged": []},
    }


def test_stale_carried_flags_old_carried_item_by_first_seen():
    cp = _cp215([{"text": "old carried loop", "id": "o-old1",
                  "carried_from": "S-prev", "first_seen": _ts215(10)}])
    stale = _stale(cp, {})
    assert len(stale) == 1
    assert stale[0]["id"] == "o-old1"


def test_stale_carried_not_stale_when_within_threshold():
    cp = _cp215([{"text": "recent carried loop", "id": "o-recent",
                  "carried_from": "S-prev", "first_seen": _ts215(2)}])
    stale = _stale(cp, {})
    assert stale == []


def test_stale_carried_non_dict_checkpoint_returns_empty():
    # Fail-open guard: a torn/absent checkpoint (None, junk) yields [] —
    # the staleness budget must never be the thing that breaks a brief.
    assert _stale(None, {}) == []
    assert _stale("junk", {}) == []


def test_stale_carried_fresh_last_verified_overrides_old_first_seen():
    cp = _cp215([{"text": "old but re-verified", "id": "o-verif",
                  "carried_from": "S-prev", "first_seen": _ts215(30),
                  "last_verified": _ts215(1)}])
    stale = _stale(cp, {})
    assert stale == []


def test_stale_carried_recent_resolution_event_overrides_old_first_seen():
    cp = _cp215([{"text": "old but recently resolved", "id": "o-res",
                  "carried_from": "S-prev", "first_seen": _ts215(30)}])
    resolutions = {"o-res": {"ts": _ts215(1), "status": "resolved"}}
    stale = _stale(cp, resolutions)
    assert stale == []


def test_stale_carried_ignores_non_carried_items():
    cp = _cp215([{"text": "native old item", "id": "o-native",
                  "first_seen": _ts215(30)}])  # no carried_from
    stale = _stale(cp, {})
    assert stale == []


def test_stale_carried_unparseable_stamps_fail_open_not_stale():
    cp = _cp215([{"text": "torn stamp", "id": "o-torn",
                  "carried_from": "S-prev", "first_seen": "not-a-date"}])
    stale = _stale(cp, {})
    assert stale == []


def test_stale_carried_threshold_boundary_exact_is_not_stale():
    # Exactly at the threshold: NOT stale — only STRICTLY over triggers.
    cp = _cp215([{"text": "exactly at threshold", "id": "o-edge",
                  "carried_from": "S-prev", "first_seen": _ts215(7.0)}])
    stale = _stale(cp, {})
    assert stale == []


def test_stale_carried_threshold_boundary_just_over_is_stale():
    cp = _cp215([{"text": "just over threshold", "id": "o-over",
                  "carried_from": "S-prev",
                  "first_seen": _ts215_secs(7 * 86400 + 3600)}])
    stale = _stale(cp, {})
    assert len(stale) == 1


def test_stale_carried_default_threshold_reads_config():
    # No threshold_days passed -> falls back to config.stale_days() (#215
    # env knob), same "None -> config default" shape as other pure builders.
    cp = _cp215([{"text": "old carried loop", "id": "o-old2",
                  "carried_from": "S-prev", "first_seen": _ts215(10)}])
    stale = briefing.stamp_stale_carried(cp, {}, _NOW215)[1]
    assert len(stale) == 1  # default 7.0 days < 10 days old


# ---- #977: a stale carried item renders as unverified, not as its stored tag ----
#
# stamp_stale_carried is the render-time half of the #215 budget: it stamps a
# transient `_stale_carried_days` (the SAME effective-age number stale_carried
# classifies on, one shared helper) on the in-memory item, and _line turns the
# stamp into the `[? unverified]` mark plus the `(was <tag>, carried Nd)`
# suffix. The stored trust value is never rewritten; a recent resolutions
# event (the `daimon reverify` read path) makes the next brief render the
# stored tag again with no extra machinery.


def test_line_renders_stale_carried_as_unverified_with_suffix():
    cp = _cp215([{"text": "old carried loop", "id": "o-old9",
                  "trust": "verbatim", "carried_from": "S-prev",
                  "first_seen": _ts215(10)}])
    stamped, stale = briefing.stamp_stale_carried(
        cp, {}, _NOW215, threshold_days=7.0)
    assert len(stale) == 1
    item = stamped["working_context"]["open_questions"][0]
    line = briefing._line(item)
    assert line.startswith("- [? unverified] old carried loop")
    assert "(was verbatim, carried 10d)" in line
    # Render-time rule only: the stored trust value is NOT rewritten, and the
    # ORIGINAL checkpoint item never carries the transient stamp.
    assert item["trust"] == "verbatim"
    assert "_stale_carried_days" not in cp["working_context"]["open_questions"][0]


def test_line_renders_fresh_carried_item_with_stored_tag():
    cp = _cp215([{"text": "fresh carried loop", "id": "o-fresh9",
                  "trust": "verbatim", "carried_from": "S-prev",
                  "first_seen": _ts215(2)}])
    stamped, stale = briefing.stamp_stale_carried(
        cp, {}, _NOW215, threshold_days=7.0)
    assert stale == []
    assert stamped is cp  # nothing to stamp: returned UNCHANGED, no deep copy
    line = briefing._line(stamped["working_context"]["open_questions"][0])
    assert line.startswith("- [✓ verbatim] fresh carried loop")
    assert "unverified" not in line


def test_line_leaves_stale_native_item_untouched():
    # Native (this-session) items were just re-extracted; the budget only
    # questions carried claims, so an old native item keeps its stored tag.
    cp = _cp215([{"text": "old native loop", "id": "o-native9",
                  "trust": "verbatim", "first_seen": _ts215(30)}])
    stamped, stale = briefing.stamp_stale_carried(
        cp, {}, _NOW215, threshold_days=7.0)
    assert stale == []
    line = briefing._line(stamped["working_context"]["open_questions"][0])
    assert line.startswith("- [✓ verbatim] old native loop")


def test_reverify_event_restores_stored_tag_on_next_brief():
    # `daimon reverify <id>` writes a resolutions event; the newest-candidate
    # rule counts that event ts as the effective last-verified, so the item
    # drops out of the stale set and the next brief renders the stored tag
    # again. This is the existing #215 fold doing the work: no new machinery.
    cp = _cp215([{"text": "old carried loop", "id": "o-rev9",
                  "trust": "verbatim", "carried_from": "S-prev",
                  "first_seen": _ts215(30)}])
    resolutions = {"o-rev9": {"ts": _ts215(1), "status": "reopened"}}
    stamped, stale = briefing.stamp_stale_carried(
        cp, resolutions, _NOW215, threshold_days=7.0)
    assert stale == []
    line = briefing._line(stamped["working_context"]["open_questions"][0])
    assert line.startswith("- [✓ verbatim] old carried loop")


def test_stamp_stale_carried_reads_a_snapshot_mapping():
    # A `view.Snapshot` holds its resolutions as a MappingProxyType, not a
    # dict. An isinstance(dict) guard read it as empty and flagged an item a
    # recent reverify had cleared (#1132 PR 7b).
    from types import MappingProxyType
    cp = _cp215([{"text": "old carried loop", "id": "o-rev8",
                  "trust": "verbatim", "carried_from": "S-prev",
                  "first_seen": _ts215(30)}])
    resolutions = MappingProxyType(
        {"o-rev8": {"ts": _ts215(1), "status": "reopened"}})
    stamped, stale = briefing.stamp_stale_carried(
        cp, resolutions, _NOW215, threshold_days=7.0)
    assert stale == [] and stamped is cp
    old = MappingProxyType({})
    _, stale = briefing.stamp_stale_carried(
        cp, old, _NOW215, threshold_days=7.0)
    assert len(stale) == 1


def test_stamp_stale_carried_tolerates_torn_shapes():
    # Defensive seams in the stamp pass mirror iter_items' stance (#977): a
    # non-dict checkpoint, and a list slot holding a non-dict row, must
    # neither raise nor stamp. The torn checkpoint comes back unchanged; the
    # torn row is skipped while its well-formed sibling still stamps.
    out, stale = briefing.stamp_stale_carried("not a checkpoint", {}, _NOW215)
    assert out == "not a checkpoint"
    assert stale == []
    cp = _cp215([{"text": "old carried loop", "id": "o-torn-sib",
                  "trust": "verbatim", "carried_from": "S-prev",
                  "first_seen": _ts215(10)}, "torn row"])
    stamped, stale = briefing.stamp_stale_carried(
        cp, {}, _NOW215, threshold_days=7.0)
    assert len(stale) == 1
    assert stamped["working_context"]["open_questions"][1] == "torn row"
    line = briefing._line(stamped["working_context"]["open_questions"][0])
    assert line.startswith("- [? unverified]")


def test_render_never_prints_scene():
    # #317: scenes exist for retrieval, not display — the briefing must not
    # leak them into the rendered text
    cp = {
        "session_id": "S1",
        "working_context": {
            "active_topic": {"text": "wave plan", "trust": "inferred"},
            "open_questions": [
                {"text": "is the wave plan scaling right?", "trust": "inferred",
                 "scene": "SCENE-MARKER-NEVER-RENDERED"}],
            "recent_decisions": [],
        },
        "epistemic_snapshot": {
            "strong_beliefs": [],
            "uncertainties": [],
            "contradictions_flagged": [],
        },
    }
    out = briefing.render(cp)
    assert "SCENE-MARKER-NEVER-RENDERED" not in out


def test_truncate_agent_claim_renders_an_absent_claim_as_empty():
    # #842: the annotation said `str` while every call site fed it a `.get()`
    # result. Widening it to `str | None` makes the signature honest, and this
    # pins the behavior that makes the widening safe: an absent claim renders
    # as empty rather than as the string "None", which is what three render
    # paths have always relied on.
    assert briefing._truncate_agent_claim(None) == ""
    assert briefing._truncate_agent_claim("") == ""
    assert briefing._truncate_agent_claim("  spaced  ") == "spaced"


def test_truncate_agent_claim_caps_a_long_claim_with_an_ellipsis():
    long_claim = "x" * (briefing._AGENT_CLAIM_EVIDENCE_CHARS + 50)
    out = briefing._truncate_agent_claim(long_claim)
    assert len(out) == briefing._AGENT_CLAIM_EVIDENCE_CHARS + 1
    assert out.endswith("…")


# ---- #1182: a carried note that names a PR, branch, file or dependency says
# when it was noted ----
#
# `stamp_noted` is the render-time half: a transient `_noted` epoch from
# `first_seen`, only on carried items whose text gives a worldcheck claim.
# `noted_suffix` turns it into the one literal both renderers append. The time
# is capture, never state: nothing here probes anything.

_PR_TEXT = "PR #60 awaiting review"


def _noted_utc(seconds_before_now):
    stamp = _time.strftime("%Y-%m-%d %H:%M", _time.gmtime(
        _NOW215 - seconds_before_now))
    return f" (noted {stamp}Z, re-check before acting)"


def _noted_item(text=_PR_TEXT, *, snap=None, **over):
    item = {"text": text, "id": "o-n00001", "trust": "inferred",
            "carried_from": "S-prev", "first_seen": _ts215(2), **over}
    cp = _cp215([item])
    out = briefing.stamp(cp, snap or view.Snapshot.empty(), _NOW215)[0]
    return out["working_context"]["open_questions"][0]


def test_noted_line_on_a_carried_item_that_names_a_pr():
    item = _noted_item()
    suffix = _noted_utc(2 * 86400)
    assert briefing.noted_suffix(item) == suffix
    assert briefing._line(item).endswith("[carried]" + suffix)


@pytest.mark.parametrize("text", [
    "the fix lives in src/fix.py",
    "branch feat/live is still current",
    "requests is pinned to 2.31.0",
])
def test_noted_line_covers_every_text_claim_class(text):
    assert briefing.noted_suffix(_noted_item(text)) == _noted_utc(2 * 86400)


def test_noted_suffix_is_the_only_difference_the_line_gains():
    item = _noted_item()
    bare = {k: v for k, v in item.items() if k != "_noted"}
    assert briefing._line(item) == briefing._line(bare) + briefing.noted_suffix(item)


def test_noted_line_is_exactly_fifty_bytes():
    assert len(briefing.noted_suffix(_noted_item()).encode("utf-8")) == 50


def test_no_noted_line_on_a_native_item():
    item = _noted_item(carried_from=None)
    assert "_noted" not in item and "(noted" not in briefing._line(item)


def test_no_noted_line_on_a_carried_item_without_a_claim():
    item = _noted_item("we talked about the retry semantics")
    assert "_noted" not in item
    assert briefing._line(item).endswith("[carried]")


def test_noted_line_prints_first_seen_and_ignores_last_verified_and_events():
    snap = synthetic({"o-n00001": {"ts": _ts215(0.5)}})
    item = _noted_item(snap=snap, first_seen=_ts215(3),
                       last_verified=_ts215(1))
    assert briefing.noted_suffix(item) == _noted_utc(3 * 86400)


@pytest.mark.parametrize("stamp", [
    None, "", "not a time", _ts215(-1), 12345, {"x": 1}])
def test_a_missing_unparseable_or_future_first_seen_prints_nothing(stamp):
    item = _noted_item(first_seen=stamp)
    assert "_noted" not in item
    assert briefing.noted_suffix(item) == ""
    assert "(noted" not in briefing._line(item)


def test_a_first_seen_equal_to_now_is_not_future():
    item = _noted_item(first_seen=_ts215(0))
    assert briefing.noted_suffix(item) == _noted_utc(0)


def test_noted_line_is_left_off_when_the_text_claim_was_answered():
    for answered in ("confirmed", "contradicted"):
        item = _noted_item()
        item["_worldcheck_text"] = answered
        assert briefing.noted_suffix(item) == ""
        assert "(noted" not in briefing._line(item)


def test_noted_line_is_kept_when_the_text_claim_was_skipped():
    item = _noted_item()
    item["_worldcheck_text"] = "skipped"
    assert briefing.noted_suffix(item) == _noted_utc(2 * 86400)


def test_noted_line_is_kept_when_only_receipt_validity_confirmed():
    item = _noted_item()
    item["_worldcheck_confirmed"] = True
    line = briefing._line(item)
    assert "[✓ world-checked]" in line
    assert line.endswith(_noted_utc(2 * 86400))


def test_a_stale_item_keeps_its_suffix_byte_identical():
    item = _noted_item(trust="verbatim", first_seen=_ts215(10))
    line = briefing._line(item)
    assert line.startswith("- [? unverified] " + _PR_TEXT)
    assert "(was verbatim, carried 10d)" in line
    assert line.endswith("(was verbatim, carried 10d)" + _noted_utc(10 * 86400))


def test_noted_line_does_not_depend_on_the_worldcheck_flag(monkeypatch):
    from daimon_briefing import worldcheck
    monkeypatch.delenv("DAIMON_WORLDCHECK", raising=False)

    def boom(*_a, **_k):
        raise AssertionError("a probe ran")
    monkeypatch.setattr(worldcheck, "check", boom)
    assert briefing.noted_suffix(_noted_item()) == _noted_utc(2 * 86400)


def test_stamp_noted_is_copy_on_write():
    cp = _cp215([{"text": _PR_TEXT, "id": "o-n00001",
                  "carried_from": "S-prev", "first_seen": _ts215(2)}])
    out = briefing.stamp_noted(cp, _NOW215)
    assert out is not cp
    assert "_noted" not in cp["working_context"]["open_questions"][0]
    nothing = _cp215([{"text": "plain note", "carried_from": "S-prev",
                       "first_seen": _ts215(2)}])
    assert briefing.stamp_noted(nothing, _NOW215) is nothing
    assert briefing.stamp_noted("not a checkpoint", _NOW215) == "not a checkpoint"


def test_stamp_skips_the_noted_stamp_with_the_stale_switch_off():
    cp = _cp215([{"text": _PR_TEXT, "id": "o-n00001",
                  "carried_from": "S-prev", "first_seen": _ts215(2)}])
    out = briefing.stamp(cp, view.Snapshot.empty(), _NOW215, with_stale=False)[0]
    assert out is cp
