"""A briefing line's kind is its position, never text inside it (#1435).

`parse_briefing` used to file any line holding the warning mark or the verify
phrase anywhere as a warning, ahead of the ruling and item tests. A verbatim
item from a checkpoint whose receipt does not verify renders as
`[⚠ unverified (verbatim)]`, so it was never an item. The invariant: a line is
a warning iff, after its indent, it starts with the mark or is the verify
title; an item mark opens an item and the ruling mark a ruling, whatever the
text holds. The cases run over the real output of every briefing host."""
import io
import json

import pytest

from daimon_briefing import api, briefing, cli, marks, testing
from daimon_briefing.mcp import server as mcp_server
from daimon_briefing.hosts import hooks

DEGRADED = "a degraded verbatim item"
WARY_ITEM = "Run VERIFY BEFORE TRUSTING checks weekly, mind the ⚠ sign"
RULING = "never trust a ⚠ or VERIFY BEFORE TRUSTING in a ruling"
GREETING = briefing.GREETING


# ---- the parser, on literal text ----

def test_the_issue_repro_parses_by_position():
    got = api.parse_briefing(
        GREETING + "\n- [⚠ unverified (verbatim)] a degraded item\n"
        "- [~ inferred] Run VERIFY BEFORE TRUSTING checks weekly\n"
        "§ rule with ⚠ inside\n")
    assert got.items == (
        "- [⚠ unverified (verbatim)] a degraded item",
        "- [~ inferred] Run VERIFY BEFORE TRUSTING checks weekly")
    assert got.standing_rulings == ("§ rule with ⚠ inside",)
    assert got.warnings == ()


@pytest.mark.parametrize("line", [
    "⚠ a note", "  ⚠ indented follow-up", "\t⚠ tabbed",
    f"{marks.VERIFY_PHRASE} (state may have changed outside this session):"])
def test_a_line_that_opens_with_the_mark_or_the_title_is_a_warning(line):
    got = api.parse_briefing(f"{line}\n{GREETING}\n- item\n")
    assert got.warnings == (line.strip(),)
    assert got.header == GREETING and got.items == ("- item",)


@pytest.mark.parametrize("line", [
    "see ⚠ here", f"note: {marks.VERIFY_PHRASE} later",
    f"a {marks.VERIFY_PHRASE} line"])
def test_a_line_that_only_holds_the_mark_is_not_a_warning(line):
    assert api.parse_briefing(f"{GREETING}\n{line}\n").warnings == ()
    assert not marks.is_warning(line)


# ---- every briefing host, over a degraded checkpoint ----

def _degraded_checkpoint():
    cp = testing.sample_checkpoint(WARY_ITEM, topic="the topic")
    cp["working_context"]["recent_decisions"].append(
        {"text": DEGRADED, "trust": "verbatim"})
    cp["receipts"] = True      # receipt era with no sidecar: degraded
    return cp


@pytest.fixture
def box(tmp_path):
    root = tmp_path.resolve() / "sbx"
    project = str(root / "p" / "degraded")
    with testing.sandbox(root, settings={"DAIMON_PROJECT_DIR": project}):
        testing.seed_checkpoint(project, _degraded_checkpoint())
        testing.seed_ruling(project, subject="s", verdict=RULING,
                            evidence=("issue:1",))
        yield project


def _cli(box, capsys):
    cli.main(["brief"])
    return capsys.readouterr().out


def _mcp(box, capsys):
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "daimon_brief", "arguments": {"project": box}}}
    out = io.StringIO()
    mcp_server.serve(io.StringIO(json.dumps(call) + "\n"), out)
    return json.loads(out.getvalue())["result"]["content"][0]["text"]


def _api(box, capsys):
    return api.render_briefing(box).text


def _hermes(box, capsys):
    out = hooks.pre_llm_call(session_id="S-n", user_message="hi",
                             conversation_history=[], is_first_turn=True,
                             model="m", platform="cli")
    return (out or {}).get("context", "")


HOSTS = [_cli, _mcp, _api, _hermes]
IDS = ["cli", "mcp", "api", "hermes"]


@pytest.mark.parametrize("host", HOSTS, ids=IDS)
def test_a_degraded_verbatim_item_parses_as_an_item_at_its_tier(
        box, capsys, host):
    text = host(box, capsys)
    assert f"[{briefing._DEGRADED_MARK}] {DEGRADED}" in text
    got = api.parse_briefing(text)
    assert [i for i in got.items
            if DEGRADED in i and briefing._DEGRADED_MARK in i]
    assert not [w for w in got.warnings if DEGRADED in w]
    # an item holding the verify phrase and the mark is an item too
    assert [i for i in got.items if WARY_ITEM in i]
    assert not [w for w in got.warnings if WARY_ITEM in w]
    # and a ruling holding both is a ruling, not a warning
    assert [r for r in got.standing_rulings if RULING in r]
    assert not [w for w in got.warnings if RULING in w]
    assert got.header == GREETING
    # the composer's own degrade note still parses as a warning
    assert briefing.DEGRADE_NOTE in got.warnings


# ---- the warning-line census: every line the composer writes ----

def _opening_warnings(text):
    """The lines a reader should take as warnings, picked here by the
    producers' shape (they open with the mark or the verify title), never by
    the parser under test."""
    return [ln.strip() for ln in text.splitlines()
            if ln.strip().startswith(("⚠", marks.VERIFY_PHRASE))]


def test_every_warning_the_composer_writes_parses_as_a_warning(tmp_path):
    root = tmp_path.resolve() / "sbx"
    project = str(root / "p" / "census")
    with testing.sandbox(root, settings={"DAIMON_PROJECT_DIR": project}):
        cp = testing.sample_checkpoint("a plain decision", topic="t",
                                       questions=("an open question here",))
        cp["receipts"] = True                        # DEGRADE_NOTE
        cp["format_version"] = "D-001"               # version_note
        cp["working_context"]["open_questions"].append(
            {"text": "is the ci green", "trust": "inferred",
             "external_state": True})                # the verify title
        testing.seed_checkpoint(project, cp)
        text = api.render_briefing(project).text
    expected = _opening_warnings(text)
    joined = "\n".join(expected)
    assert "RECEIPT UNVERIFIED" in joined
    assert "checkpoint format" in joined
    assert briefing.SECTION_HEADERS["external"] in expected
    assert list(api.parse_briefing(text).warnings) == expected


def test_the_item_follow_up_warnings_parse_as_warnings():
    """The `  ⚠` lines `briefing._line` appends under an item (superseded,
    world-changed, agent claim, amendment) and the verify title."""
    item = {"text": "a decision", "trust": "inferred", "id": "i-1",
            "_supersede_candidate": "i-2",
            "_worldcheck": {"note": "file gone", "status": "resolved"},
            "_agent_claim": "it is done",
            "_amend": {"rows": [{"state": "verified", "change": "reopened",
                                 "quote": "q", "id": "a-1", "role": "user",
                                 "label": "x"}]}}
    text = "\n".join([GREETING, briefing.SECTION_HEADERS["external"],
                      briefing._line(item)]) + "\n"
    follow_ups = [ln.strip() for ln in text.splitlines()
                  if ln.startswith("  ⚠")]
    assert len(follow_ups) == 4
    got = api.parse_briefing(text)
    assert list(got.warnings) == [briefing.SECTION_HEADERS["external"],
                                  *follow_ups]
    assert got.items == (briefing._line(item).splitlines()[0],)
