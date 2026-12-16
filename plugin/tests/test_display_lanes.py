"""#1129 PR A: the decide queue's lane registry and per-lane text bounds.

Every lane that shows a foreign record's text as a headline bounds that text
in its own lane (never by cutting a composed string), and the full text
reaches the card either as the headline or as a labeled detail line.
"""

import pytest

from daimon_briefing import (
    amendments,
    cli,
    display,
    pending,
    refutations,
    requests,
    store,
    trust,
)
from daimon_briefing.cli import lifecycle
from daimon_briefing.surfaces import Writer

ITEM = "o-1234567890ab"
LONG_ASK = ("Please review the release plan and tell me what is missing.\n"
            + "The rollout touches every host and every adapter. " * 12)
LONG_SUBJECT = ("what the retired idf weighting does to recall on a long tail "
                "of project names " * 6).strip()
LONG_REASON = "the agent claims a fact nothing in the repo supports " * 8
LONG_LOOP = "ship the fix for the flaky adapter on every host " * 4


@pytest.fixture
def project(tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    return "/p/A"


def _seed_every_kind(bucket, *, sender="/p/X"):
    """One owed row of every lane kind in `bucket`, with long foreign text."""
    requests.open_request(
        to=store.project_slug(bucket), ask=LONG_ASK, why="needed",
        channel="cli-agent", project_dir=sender)
    refutations.assert_ruling(
        subject="release", verdict="never bump without a human call",
        scope="repo", evidence=["issue:766"], channel="cli-agent",
        project_dir=bucket)
    refutations.assert_refutation(
        subject=LONG_SUBJECT, verdict="does not improve recall",
        scope="repo", evidence=["measurement:n=50"], channel="cli-agent",
        project_dir=bucket)
    trust.propose(
        text="a fabricated runbook step", kind="decision",
        reason=LONG_REASON, evidence=["issue:1109"], channel="cli-agent",
        project_dir=bucket)
    store.write_checkpoint("S-1", {
        "session_id": "S-1",
        "working_context": {
            "active_topic": {"text": "t", "trust": "inferred"},
            "open_questions": [
                {"id": ITEM, "text": LONG_LOOP, "trust": "inferred"}],
            "recent_decisions": [],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []},
    }, project_dir=bucket, writer=Writer.HUMAN)
    a_id = amendments.propose(
        item_id=ITEM, change="progressed", evidence="the PR merged",
        channel="cli-agent", project_dir=bucket)
    amendments.verify(a_id, role="assistant", project_dir=bucket)


def _all_rows(project):
    rows = list(pending.queue(project_dir=project)["rows"])
    for _slug, result in pending.foreign_queues(project_dir=project):
        rows += result["rows"]
    return rows


# --- the registry ---------------------------------------------------------

def test_headline_chars_is_pinned_to_the_ask_bound():
    assert pending.HEADLINE_CHARS == requests.ASK_CHARS == 160


def test_kind_rank_is_derived_from_the_lane_registry():
    registry_kinds = {kind for _source, ranks in pending._LANES
                      for kind in ranks}
    assert set(pending._KIND_RANK) == registry_kinds
    assert pending._KIND_RANK["request"] < pending._KIND_RANK["amendment"]
    assert pending._KIND_RANK["amendment"] < pending._KIND_RANK["trust"]


def test_fixture_kinds_equal_registry_kinds(project):
    _seed_every_kind(project)
    seen = {row["kind"] for row in pending.queue(project_dir=project)["rows"]}
    assert seen == set(pending._KIND_RANK)


def test_every_emitted_row_has_a_registered_kind_local_and_foreign(project):
    _seed_every_kind(project)
    _seed_every_kind("/p/B", sender="/p/Y")
    foreign = pending.foreign_queues(project_dir=project)
    assert foreign
    rows = _all_rows(project)
    assert {row["kind"] for row in rows} == set(pending._KIND_RANK)
    for row in rows:
        assert row["kind"] in pending._KIND_RANK


def test_every_headline_is_one_line_and_bounded(project):
    _seed_every_kind(project)
    _seed_every_kind("/p/B", sender="/p/Y")
    for row in _all_rows(project):
        assert "\n" not in row["headline"], row["kind"]
        assert len(row["headline"]) <= pending.HEADLINE_CHARS, row["kind"]


# --- the amendment lane ----------------------------------------------------

def _amend(**over):
    base = {"loop_id": ITEM, "loop_text": "x" * 120, "state_from": "progressed",
            "state_to": "progressed", "role": "assistant",
            "found": amendments.found_label("assistant")}
    base.update(over)
    return base


def test_amendment_headline_keeps_the_full_suffix_and_the_bound():
    amend = _amend(state_from="blocked", state_to="progressed")
    headline = pending._amendment_headline(amend)
    suffix = ": blocked to progressed (found: agent's own words ⚠)"
    assert len(headline) <= pending.HEADLINE_CHARS
    assert headline.endswith(suffix)
    assert headline.startswith("x" * 50)


def test_amendment_headline_bounds_a_very_long_loop_id_fallback():
    amend = _amend(loop_text="(loop text unavailable)", loop_id="o-" + "a" * 400)
    headline = pending._amendment_headline(amend)
    assert len(headline) <= pending.HEADLINE_CHARS
    assert headline.endswith("(found: agent's own words ⚠)")
    assert ": progressed to progressed" in headline


def test_amendment_headline_short_loop_is_unchanged():
    amend = _amend(loop_text="ship it", role="")
    assert pending._amendment_headline(amend) == (
        "ship it: progressed to progressed")


def test_amendment_row_keeps_loop_text_capped_for_the_card(project):
    _seed_every_kind(project)
    row = next(r for r in pending.queue(project_dir=project)["rows"]
               if r["kind"] == "amendment")
    assert len(row["amend"]["loop_text"]) <= pending._LOOP_TEXT_CAP
    assert row["amend"]["loop_text"].endswith("…")
    card = "\n".join(lifecycle._amendment_card(row))
    assert row["amend"]["loop_text"] in card


def _seed_loop(project, text):
    store.write_checkpoint("S-1", {
        "session_id": "S-1",
        "working_context": {
            "active_topic": {"text": "t", "trust": "inferred"},
            "open_questions": [
                {"id": ITEM, "text": text, "trust": "inferred"}],
            "recent_decisions": [],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []},
    }, project_dir=project, writer=Writer.HUMAN)


def _verified_amendment(project, *, change="progressed", role="assistant"):
    a_id = amendments.propose(
        item_id=ITEM, change=change, evidence="the PR merged",
        channel="cli-agent", project_dir=project)
    amendments.verify(a_id, role=role, project_dir=project)


def _amendment_row(project):
    return next(r for r in pending.queue(project_dir=project)["rows"]
                if r["kind"] == "amendment")


def test_loop_over_cap_carries_the_full_text_in_detail(project):
    _seed_loop(project, LONG_LOOP)
    _verified_amendment(project)
    row = _amendment_row(project)
    assert row["detail"] == "Loop: " + display.one_line(LONG_LOOP)
    assert len(row["headline"]) <= pending.HEADLINE_CHARS
    assert len(row["amend"]["loop_text"]) <= pending._LOOP_TEXT_CAP
    assert row["amend"]["loop_text"].endswith("\u2026")


def test_loop_under_cap_cut_by_the_suffix_carries_detail(project):
    text = "y" * 119
    _seed_loop(project, text)
    _verified_amendment(project)
    row = _amendment_row(project)
    assert row["amend"]["loop_text"] == text  # not cut by the 120 cap
    assert row["headline"].endswith("\u2026" + ": open to progressed "
                                    "(found: agent's own words \u26a0)")
    assert len(row["headline"]) <= pending.HEADLINE_CHARS
    assert row["detail"] == "Loop: " + text


def test_short_loop_not_cut_has_no_detail(project):
    _seed_loop(project, "ship the fix")
    _verified_amendment(project)
    row = _amendment_row(project)
    assert row["headline"].startswith("ship the fix: open to progressed")
    assert row["detail"] is None


def test_unavailable_loop_has_no_detail_and_row_stays(project):
    _verified_amendment(project)  # no checkpoint behind the id
    row = _amendment_row(project)
    assert row["amend"]["loop_text"] == "(loop text unavailable)"
    assert row["detail"] is None


def test_blank_loop_has_no_detail_and_row_stays(project):
    _seed_loop(project, "   ")
    _verified_amendment(project)
    row = _amendment_row(project)
    assert row["amend"]["loop_text"] == "(loop text unavailable)"
    assert row["detail"] is None


def test_loop_texts_returns_the_full_one_lined_text(monkeypatch):
    monkeypatch.setattr(pending.view, "lookup_many",
                        lambda project, ids, **kw: {
                            i: pending.view.Found(
                                {"text": "a\n" + "x" * 300}, None, ())
                            for i in ids})
    assert pending._loop_texts([ITEM], "/p/x") == {
        ITEM: "a " + "x" * 300}


def _loop_detail_lines(card, indent):
    """The `Loop:` block of a card: the first line and its hanging lines."""
    start = next(i for i, line in enumerate(card)
                 if line.startswith(indent + "Loop: "))
    block = [card[start]]
    for line in card[start + 1:]:
        if not line.startswith(indent + " " * len("Loop: ")):
            break
        block.append(line)
    return block


def _unwrapped(block):
    return " ".join(line.strip() for line in block)


def test_amendment_card_shows_the_full_loop_wrapped(project):
    _seed_loop(project, LONG_LOOP)
    _verified_amendment(project)
    row = _amendment_row(project)
    card = lifecycle._amendment_card(row)
    block = _loop_detail_lines(card, "  ")
    assert len(block) > 1
    assert all(len(line) <= 76 for line in block)
    assert _unwrapped(block) == "Loop: " + display.one_line(LONG_LOOP)
    # directly under the loop line
    loop_at = next(i for i, line in enumerate(card)
                   if line.startswith("  loop   "))
    assert card[loop_at + 1] == block[0]


def test_amendment_card_short_loop_has_no_loop_line(project):
    _seed_loop(project, "ship the fix")
    _verified_amendment(project)
    card = lifecycle._amendment_card(_amendment_row(project))
    assert not any("Loop: " in line for line in card)


def test_fanout_card_shows_each_rows_full_loop_under_its_row(project):
    import copy
    _seed_loop(project, LONG_LOOP)
    _verified_amendment(project)
    first = _amendment_row(project)
    second = copy.deepcopy(first)
    second["id"] = "a-ffffffffffff"
    card = lifecycle._amendment_fanout_card([first, second])
    blocks = [i for i, line in enumerate(card)
              if line.startswith("      Loop: ")]
    assert len(blocks) == 2
    for at in blocks:
        assert card[at - 1].startswith("    ")  # sits under its row line
        assert " to " not in card[at]
    assert _unwrapped(_loop_detail_lines(card, "      ")) == (
        "Loop: " + display.one_line(LONG_LOOP))


def test_fanout_card_short_loops_have_no_loop_line(project):
    import copy
    _seed_loop(project, "ship the fix")
    _verified_amendment(project)
    first = _amendment_row(project)
    second = copy.deepcopy(first)
    second["id"] = "a-ffffffffffff"
    card = lifecycle._amendment_fanout_card([first, second])
    assert not any("Loop: " in line for line in card)


def test_cards_do_not_repeat_a_loop_their_own_line_shows_whole(project):
    import copy
    text = "y" * 119  # fits the card's loop line; the headline suffix cut it
    _seed_loop(project, text)
    _verified_amendment(project)
    first = _amendment_row(project)
    assert first["detail"] == "Loop: " + text  # detail itself is unchanged
    second = copy.deepcopy(first)
    second["id"] = "a-ffffffffffff"
    single = lifecycle._amendment_card(first)
    fanout = lifecycle._amendment_fanout_card([first, second])
    for card in (single, fanout):
        assert not any("Loop: " in line for line in card)
        assert any(text in line for line in card)


# --- census: a shortened headline always has its full text in detail ------

def test_every_lane_row_with_a_shortened_headline_carries_detail(project):
    long_ruling = LONG_SUBJECT[:240].rstrip()
    # The long source text each lane shortens into its headline, keyed by
    # the registry's kinds: a lane added to `_LANES` without an entry here
    # fails the equality below, so no lane can skip the contract.
    sources = {
        "request": LONG_ASK,
        "ruling": long_ruling,
        "refutation": LONG_SUBJECT,
        "trust": LONG_REASON,
        "amendment": LONG_LOOP,
    }
    assert set(sources) == set(pending._KIND_RANK)
    _seed_every_kind(project)
    refutations.assert_ruling(
        subject=long_ruling, verdict="short rule", scope="repo",
        evidence=["issue:767"], channel="cli-agent", project_dir=project)
    rows = pending.queue(project_dir=project)["rows"]
    for kind, source in sources.items():
        full = display.one_line(source)
        carrying = [r for r in rows
                    if r["kind"] == kind and full in (r["detail"] or "")]
        assert carrying, kind
        for row in carrying:
            assert row["headline"] != full, kind
            assert len(row["headline"]) <= pending.HEADLINE_CHARS, kind


# --- labeled detail --------------------------------------------------------

def test_detail_helper_is_none_when_nothing_was_shortened():
    assert pending._detail(("Ask", "a  b", "a b")) is None


def test_detail_helper_labels_only_shortened_fields():
    out = pending._detail(("Ask", "one\ntwo  three", "one…"),
                          ("Reason", "same", "same"))
    assert out == "Ask: one two three"


def test_request_row_detail_is_a_labeled_string(project):
    _seed_every_kind(project)
    row = next(r for r in pending.queue(project_dir=project)["rows"]
               if r["kind"] == "request")
    assert isinstance(row["detail"], str)
    assert row["detail"] == "Ask: " + display.one_line(LONG_ASK)


def test_trust_row_headline_is_shortened_and_reason_is_detail(project):
    _seed_every_kind(project)
    row = next(r for r in pending.queue(project_dir=project)["rows"]
               if r["kind"] == "trust")
    assert row["headline"] == display.shorten(
        LONG_REASON, pending.HEADLINE_CHARS)
    assert row["detail"] == "Reason: " + display.one_line(LONG_REASON)


def test_short_trust_reason_has_no_detail(project):
    trust.propose(
        text="a fabricated runbook step", kind="decision",
        reason="no matching PR", evidence=["issue:1109"],
        channel="cli-agent", project_dir=project)
    row = pending.queue(project_dir=project)["rows"][0]
    assert row["headline"] == "no matching PR"
    assert row["detail"] is None


def test_multiple_labeled_lines_render_one_per_line_with_hanging_indent():
    row = {"kind": "request", "id": "q-abc", "headline": "h",
           "detail": "Ask: " + "word " * 40 + "\nReason: short",
           "severity": requests.DEFAULT_SEVERITY, "severity_reason": "",
           "commands": []}
    card = lifecycle._generic_card(row)
    assert card[0].startswith("[request] q-abc  h")
    body = card[1:]
    assert body[0].startswith("  Ask: ")
    assert all(line.startswith(" " * 7) for line in body[1:-1])
    assert body[-1] == "  Reason: short"
    assert all(len(line) <= 76 for line in body)


@pytest.mark.parametrize("kind,full", [
    ("request", LONG_ASK), ("trust", LONG_REASON)])
def test_every_foreign_field_reaches_the_card_whole(project, kind, full):
    _seed_every_kind(project)
    row = next(r for r in pending.queue(project_dir=project)["rows"]
               if r["kind"] == kind)
    text = " ".join("\n".join(lifecycle._generic_card(row)).split())
    assert " ".join(full.split()) in text


def test_decide_prints_the_labeled_ask_line(project, capsys):
    _seed_every_kind(project)
    assert cli.main(["decide"]) == 0
    out = capsys.readouterr().out
    assert "  Ask: Please review the release plan" in out
    assert "  Reason: the agent claims a fact" in out


# --- ruling and refutation rows (#1129 PR D) --------------------------------

LONG_VERDICT = ("Never cut a release without a human reading the diff first, "
                "and never reuse a tag once it has been published.\n"
                "Applies to every host.")


def _lane_row(project, kind):
    return next(r for r in pending.queue(project_dir=project)["rows"]
                if r["kind"] == kind)


def test_ruling_row_is_titled_by_subject_and_shows_the_verdict_under_it(
        project):
    refutations.assert_ruling(
        subject="release tags", verdict=LONG_VERDICT, scope="repo",
        evidence=["issue:766"], channel="cli-agent", project_dir=project)
    row = _lane_row(project, "ruling")
    assert row["headline"] == "release tags"
    assert row["detail"] == "Verdict: " + display.one_line(LONG_VERDICT)


def test_ruling_card_prints_subject_header_then_the_verdict_line(project):
    refutations.assert_ruling(
        subject="release tags", verdict=LONG_VERDICT, scope="repo",
        evidence=["issue:766"], channel="cli-agent", project_dir=project)
    card = lifecycle._generic_card(_lane_row(project, "ruling"))
    assert card[0].endswith("  release tags")
    assert card[1].startswith("  Verdict: Never cut a release")
    assert LONG_VERDICT.split(".")[0] in " ".join(
        line.strip() for line in card)


def test_long_ruling_subject_is_bounded_and_kept_whole_in_detail(project):
    subject = LONG_SUBJECT[:240].rstrip()  # a ruling subject caps at 280
    refutations.assert_ruling(
        subject=subject, verdict="short rule", scope="repo",
        evidence=["issue:766"], channel="cli-agent", project_dir=project)
    row = _lane_row(project, "ruling")
    assert len(row["headline"]) <= pending.HEADLINE_CHARS
    assert row["headline"].endswith("…")
    assert row["detail"].splitlines() == [
        "Subject: " + subject, "Verdict: short rule"]


def test_long_refutation_subject_is_bounded_and_kept_whole_in_detail(project):
    refutations.assert_refutation(
        subject=LONG_SUBJECT, verdict="does not improve recall",
        scope="repo", evidence=["measurement:n=50"], channel="cli-agent",
        project_dir=project)
    row = _lane_row(project, "refutation")
    assert len(row["headline"]) <= pending.HEADLINE_CHARS
    assert row["detail"] == "Subject: " + display.one_line(LONG_SUBJECT)


def test_short_refutation_subject_has_no_detail(project):
    refutations.assert_refutation(
        subject="idf recall", verdict="does not improve recall",
        scope="repo", evidence=["measurement:n=50"], channel="cli-agent",
        project_dir=project)
    row = _lane_row(project, "refutation")
    assert row["headline"] == "idf recall"
    assert row["detail"] is None
