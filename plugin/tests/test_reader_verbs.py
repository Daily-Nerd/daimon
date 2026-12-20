"""#1502 part B: DAIMON_READER_VERBS and the one door for CLI invitations."""
import re

import pytest

from daimon_briefing import api, briefing, cli, config, invite
from daimon_briefing.mcp import tools as mcp_tools
from daimon_briefing.cli._surface import children
from tests import _furniture_seed as seed

_VERBS = sorted({name for name, _h, _p in children(cli.build_parser())},
                key=len, reverse=True)
INVITES = re.compile(r"\bdaimon (?!transport,)(?:"
                     + "|".join(map(re.escape, _VERBS)) + r")\b")


@pytest.fixture
def declared(monkeypatch):
    def set_(value):
        monkeypatch.setenv("DAIMON_READER_VERBS", value)
    return set_


# ---- the declaration --------------------------------------------------------

def test_unset_means_every_verb(monkeypatch):
    monkeypatch.delenv("DAIMON_READER_VERBS", raising=False)
    assert config.reader_verbs() is None
    assert invite.allows("daimon decide")


def test_the_list_is_parsed(declared):
    declared(" Brief, recall ,request inbox ,, ")
    assert config.reader_verbs() == {"brief", "recall", "request inbox"}


def test_none_declares_a_reader_with_no_shell(declared):
    declared("none")
    assert config.reader_verbs() == frozenset()
    assert not invite.allows("daimon status")


def test_a_bare_verb_allows_its_subcommands_and_a_pair_allows_only_itself(declared):
    declared("status,request inbox")
    assert invite.allows("daimon status --suppressed")
    assert invite.allows("daimon request inbox")
    assert not invite.allows("daimon request done <id>")
    assert not invite.allows("daimon decide")


def test_invite_drops_the_whole_clause(declared):
    assert invite.invite("daimon decide", " - {}") == " - daimon decide"
    declared("status")
    assert invite.invite("daimon decide", " - {}") == ""
    assert invite.invite("daimon status", " ({})") == " (daimon status)"


# ---- every item line --------------------------------------------------------

def _stamped_item():
    return {
        "text": "the cache guard holds", "trust": "inferred", "id": "o-abc123",
        "_supersede_candidate": "o-def456",
        "_worldcheck": {"note": "PR merged", "status": "resolved"},
        "_agent_claim": "done in PR 9",
        "_amend": {"rows": [{"id": "a-1", "change": "reword",
                             "state": "proposed", "role": "user",
                             "quote": "q"}], "overflow": 2},
    }


def test_item_lines_carry_their_commands_when_undeclared(monkeypatch):
    monkeypatch.delenv("DAIMON_READER_VERBS", raising=False)
    line = briefing._line(_stamped_item(), briefable=True)
    for command in ("daimon resolve o-abc123", "daimon reverify o-abc123",
                    "daimon amend ratify a-1", "daimon amend reject a-1",
                    "daimon amend list"):
        assert command in line


def test_item_lines_invite_no_command_for_a_reader_with_none(declared):
    declared("none")
    line = briefing._line(_stamped_item(), briefable=True)
    assert not INVITES.search(line), line
    assert "likely superseded by o-def456" in line
    assert "state changed since capture: PR merged" in line
    assert "agent claims resolved" in line


# ---- the furniture ----------------------------------------------------------

def _brief(monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", seed.PROJECT)
    return api.render_briefing(seed.PROJECT, loops_pointer=True).text


def test_the_composed_brief_is_unchanged_when_undeclared(
        tmp_checkpoint_dir, monkeypatch):
    seed.seed()
    monkeypatch.delenv("DAIMON_READER_VERBS", raising=False)
    text = _brief(monkeypatch)
    assert "daimon decide" in text and "daimon status --suppressed" in text
    monkeypatch.setenv("DAIMON_READER_VERBS", ",".join(_VERBS))
    assert _brief(monkeypatch) == text


def test_no_line_of_the_brief_invites_a_command_for_a_reader_with_none(
        tmp_checkpoint_dir, monkeypatch, declared):
    seed.seed()
    declared("none")
    text = _brief(monkeypatch)
    assert not INVITES.findall(text), [
        ln for ln in text.splitlines() if INVITES.search(ln)]
    assert "decision" in text and briefing._REQUEST_PANEL_HEADER in text


def test_mcp_only_reader_keeps_the_commands_it_declared(
        tmp_checkpoint_dir, monkeypatch, declared):
    seed.seed()
    declared("brief,recall,status,projects,request inbox")
    text = _brief(monkeypatch)
    assert "daimon status --suppressed" in text
    assert "daimon decide" not in text
    assert "daimon request done" not in text


def test_the_parser_reads_a_brief_without_commands(
        tmp_checkpoint_dir, monkeypatch, declared):
    seed.seed()
    declared("none")
    parsed = api.parse_briefing(_brief(monkeypatch))
    assert parsed.decisions is not None and parsed.decisions.here >= 1
    assert parsed.owed.cards and parsed.requests.cards
    assert parsed.owed.cards[0].request_id


def test_mcp_outputs_invite_no_command_for_a_reader_with_none(
        tmp_checkpoint_dir, monkeypatch, declared):
    seed.seed()
    declared("none")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", seed.PROJECT)
    seen = []
    for name in ("daimon_brief", "daimon_status", "requests_inbox"):
        got = mcp_tools.HANDLERS[name]({"project": seed.PROJECT})
        text, notes = got.text, got.notes
        seen += [ln for ln in (str(text) + "\n" + "\n".join(notes)).splitlines()
                 if INVITES.search(ln)]
    assert not seen, seen


# ---- one door: no model-facing literal carries a command around it ---------

_DOOR_MODULES = ("briefing/__init__.py", "display.py", "peer_reports.py",
                 "cli/status.py")
# Tables of commands that are PASSED to the door by their reader, and the
# registered public wordings whose bare twin sits beside them in marks.
_TABLES = {"_NOTE_POINTER", "_PANEL_POINTERS", "_DEGRADE_HEAD", "DEGRADE_NOTE",
           "_DECISION_COUNT_LINE_PLURAL", "_DECISION_COUNT_LINE_SINGULAR"}


def _stray_invitations(path):
    import ast
    import pathlib
    import daimon_briefing
    root = pathlib.Path(daimon_briefing.__file__).parent
    tree = ast.parse((root / path).read_text(encoding="utf-8"))
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    stray = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and INVITES.search(node.value)):
            continue
        up, door, doc, table = parents.get(node), False, False, False
        while up is not None:
            if (isinstance(up, ast.Call)
                    and getattr(up.func, "id", getattr(up.func, "attr", ""))
                    in ("invite", "pick")):
                door = True
            if (isinstance(up, ast.Expr) and isinstance(up.value, ast.Constant)
                    and up.value is node):
                doc = True
            if isinstance(up, ast.Assign) and any(
                    getattr(t, "id", None) in _TABLES for t in up.targets):
                table = True
            up = parents.get(up)
        if not (door or doc or table):
            stray.append((path, node.lineno, node.value[:70]))
    return stray


@pytest.mark.parametrize("path", _DOOR_MODULES)
def test_every_command_in_model_facing_text_goes_through_the_door(path):
    stray = _stray_invitations(path)
    if path == "display.py":
        # `candidate_lines` is the error text of the binding verbs (resolve,
        # why, ...): output of a command the reader is already running.
        stray = [s for s in stray if "withheld item(s) also match" not in s[2]]
    if path == "cli/status.py":
        # The CLI's own help and listings print commands to a person who runs
        # them; only the health strings ride into `status --json`.
        stray = [s for s in stray if "heal" in s[2]]
    assert not stray, stray


def test_the_parser_reads_every_bare_wording():
    from daimon_briefing import marks
    text = "\n".join([
        marks.GREETING, "",
        marks.DECISION_COUNT_PLURAL_BARE.format(n=3, elsewhere=" (2 elsewhere)"),
        marks.PEERS_LINE_BARE.format(taken=4, held=1), "",
        marks.OWED_PANEL_HEADER, "q-0123456789ab port it",
        "  " + marks.OWED_CLOSE_BARE, "  (2 cut for budget)", ""])
    parsed = api.parse_briefing(text)
    assert (parsed.decisions.here, parsed.decisions.elsewhere) == (3, 2)
    assert (parsed.peers.taken, parsed.peers.held) == (4, 1)
    assert parsed.owed.cut == 2 and len(parsed.owed.cards) == 1
    assert parsed.owed.cards[0].detail == ()


def test_the_cli_brief_a_session_start_hook_runs_honors_the_declaration(
        tmp_checkpoint_dir, monkeypatch, capsys, declared):
    """Every host's SessionStart hook runs `daimon brief`, the MCP tool and the
    host API call the same composer: one declaration covers all of them."""
    seed.seed()
    monkeypatch.setenv("DAIMON_PROJECT_DIR", seed.PROJECT)
    declared("none")
    assert cli.main(["brief"]) == 0
    out = capsys.readouterr().out
    assert "decision" in out
    assert not [ln for ln in out.splitlines() if INVITES.search(ln)]


def test_the_ledger_cure_names_no_command_the_reader_cannot_run(declared):
    from daimon_briefing import display
    declared("none")
    for name in ("events.jsonl", "trust.jsonl"):
        assert not INVITES.search(display.ledger_hint(name, "degraded"))
    declared("ledger")
    assert "daimon ledger repair events" in display.ledger_hint(
        "events.jsonl", "degraded")
