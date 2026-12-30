"""On the CLI, as on MCP, the host or an attached person chooses a read scope,
never the caller.

`view.cli_read` grants a request that leaves the own bucket only when the
invocation OBSERVED a terminal (`cli._observe.attended()`) or the host set
DAIMON_MODEL_CROSS_PROJECT; DAIMON_TENANT_SCOPED refuses it whatever the
terminal says. A shell an agent drives has no terminal, so `--all-projects`,
`--slug` and a `--project` elsewhere stop being levers it can pull.

This is a guardrail, not isolation: the last test documents that the process
environment (and the store files themselves) stay reachable by a same-user
shell."""
import ast
import json
from pathlib import Path

import pytest

from daimon_briefing import cli, config, store, view
from daimon_briefing.hosts import skill_content
from daimon_briefing.cli import _observe
from daimon_briefing.surfaces import Writer

MINE = "/repo/mine"
OTHER = "/repo/other-tenant"
THIRD = "/repo/third-asker"
TERM = "walrusprobe"
MARK = f"the {TERM} gateway reverts every manual edit"
OWN_SLUG = store.project_slug(MINE)
OTHER_SLUG = store.project_slug(OTHER)
GRANT_ENV = "DAIMON_MODEL_CROSS_PROJECT"
PKG = Path(config.__file__).parent


def _checkpoint(session, text):
    return {
        "session_id": session, "created": "2026-08-01T00:00:00Z",
        "working_context": {
            "active_topic": {"text": text, "trust": "inferred"},
            "recent_decisions": [{"text": text, "trust": "inferred"}]},
        "epistemic_snapshot": {}}


@pytest.fixture
def world(tmp_checkpoint_dir, monkeypatch):
    store.write_checkpoint("S-mine", _checkpoint("S-mine", "own plain notes"),
                           project_dir=MINE, writer=Writer.HUMAN)
    store.write_checkpoint("S-other", _checkpoint("S-other", MARK),
                           project_dir=OTHER, writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", MINE)
    monkeypatch.delenv(GRANT_ENV, raising=False)
    monkeypatch.delenv("DAIMON_TENANT_SCOPED", raising=False)


def _tty(monkeypatch, value):
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: value, raising=False)


@pytest.fixture
def no_tty(world, monkeypatch):
    _tty(monkeypatch, False)


@pytest.fixture
def at_tty(world, monkeypatch):
    _tty(monkeypatch, True)


REACHING = [
    ["recall", TERM, "--all-projects"],
    ["recall", TERM, f"--slug={OTHER_SLUG}"],
    ["recall", TERM, "--project", OTHER],
    ["brief", f"--slug={OTHER_SLUG}"],
    ["brief", "--project", OTHER],
    ["audit", "privacy", "--all"],
]


# ---- criteria 1, 2: a shell without a terminal is refused ----------------


@pytest.mark.parametrize("argv", REACHING, ids=lambda a: " ".join(a))
def test_a_shell_without_a_terminal_cannot_choose_a_scope(no_tty, capsys, argv):
    rc = cli.main(argv)
    cap = capsys.readouterr()
    assert rc == 2
    assert config.CLI_SCOPE_REFUSAL in cap.err
    assert TERM not in cap.out and OTHER_SLUG not in cap.out


def test_the_refusal_names_both_ways_out():
    text = config.CLI_SCOPE_REFUSAL
    assert "terminal" in text
    assert GRANT_ENV in text


@pytest.mark.parametrize("argv", REACHING[:3] + REACHING[5:],
                         ids=lambda a: " ".join(a))
def test_a_person_at_a_terminal_is_answered_as_before(at_tty, capsys, argv):
    rc = cli.main(argv)
    cap = capsys.readouterr()
    assert config.CLI_SCOPE_REFUSAL not in cap.err
    assert rc in (0, 1, 3)
    assert TERM in cap.out or OTHER_SLUG in cap.out


@pytest.mark.parametrize("argv", [
    ["recall", "own"], ["recall", "own", "--project", MINE], ["brief"],
    ["brief", "--project", MINE], ["audit", "privacy"],
    ["decide"], ["projects", "--json"],
], ids=lambda a: " ".join(a))
def test_own_project_reads_are_the_same_with_and_without_a_terminal(
        world, monkeypatch, capsys, argv):
    outs = []
    for tty in (True, False):
        _tty(monkeypatch, tty)
        rc = cli.main(argv)
        cap = capsys.readouterr()
        assert config.CLI_SCOPE_REFUSAL not in cap.err
        outs.append((rc, cap.out if argv[0] != "projects" else ""))
    assert outs[0] == outs[1]


def test_projects_without_a_terminal_lists_only_the_own_bucket(
        no_tty, capsys):
    assert cli.main(["projects", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [r["slug"] for r in rows] == [OWN_SLUG]


def test_projects_at_a_terminal_lists_every_bucket(at_tty, capsys):
    assert cli.main(["projects", "--json"]) == 0
    slugs = {r["slug"] for r in json.loads(capsys.readouterr().out)}
    assert {OWN_SLUG, OTHER_SLUG} <= slugs


# ---- criterion 3: the host's grant, never under tenant scope --------------


@pytest.mark.parametrize("argv", REACHING, ids=lambda a: " ".join(a))
def test_the_hosts_grant_opens_the_shell_without_a_terminal(
        no_tty, monkeypatch, capsys, argv):
    monkeypatch.setenv(GRANT_ENV, "1")
    cli.main(argv)
    cap = capsys.readouterr()
    assert config.CLI_SCOPE_REFUSAL not in cap.err
    assert TERM in cap.out or OTHER_SLUG in cap.out


def test_the_hosts_grant_lists_every_bucket_without_a_terminal(
        no_tty, monkeypatch, capsys):
    monkeypatch.setenv(GRANT_ENV, "1")
    assert cli.main(["projects", "--json"]) == 0
    slugs = {r["slug"] for r in json.loads(capsys.readouterr().out)}
    assert {OWN_SLUG, OTHER_SLUG} <= slugs


@pytest.mark.parametrize("tty", [True, False])
@pytest.mark.parametrize("grant", [False, True])
@pytest.mark.parametrize("argv", REACHING, ids=lambda a: " ".join(a))
def test_tenant_scope_refuses_whatever_the_terminal_and_the_grant(
        world, monkeypatch, capsys, argv, grant, tty):
    monkeypatch.setenv("DAIMON_TENANT_SCOPED", "1")
    if grant:
        monkeypatch.setenv(GRANT_ENV, "1")
    _tty(monkeypatch, tty)
    rc = cli.main(argv)
    cap = capsys.readouterr()
    assert rc == 2
    assert config.TENANT_SCOPE_REFUSAL in cap.err
    assert TERM not in cap.out


def test_the_grant_decision_is_one_function_of_terminal_grant_and_tenant(
        world, monkeypatch):
    for tty in (True, False):
        for grant in (False, True):
            for tenant in (False, True):
                monkeypatch.setenv(GRANT_ENV, "1" if grant else "0")
                monkeypatch.setenv("DAIMON_TENANT_SCOPED",
                                   "1" if tenant else "0")
                want = (not tenant) and (tty or grant)
                assert view.cli_grant(tty) is want
                if want:
                    assert view.cli_read(all_projects=True, attended=tty).cross
                else:
                    with pytest.raises(view.ScopeRefused):
                        view.cli_read(all_projects=True, attended=tty)


# ---- criterion 4: the text addressed to agents ----------------------------


def test_the_skill_never_tells_an_agent_to_choose_another_scope():
    """Every paragraph that names the caller-chosen scope flags addresses the
    user (who reads at a terminal) or forbids the move; none instructs the
    agent to run them, and the route it is given is a request."""
    joined = "\n".join(t for t in vars(skill_content).values()
                       if isinstance(t, str))
    assert "daimon request" in joined
    for para in joined.split("\n\n"):
        low = para.lower()
        if "--all-projects" in low or "--slug" in low:
            assert any(w in low for w in (
                "ask the user", "user, who", "never", "refus")), para
    for gone in ("add `--all-projects` when", "`recall --all-projects` all",
                 "when you don't know which project has the answer"):
        assert gone not in joined


# ---- criterion 5: census --------------------------------------------------


def _calls(tree, name):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            fn = f.attr if isinstance(f, ast.Attribute) else getattr(
                f, "id", None)
            if fn == name:
                yield node


def test_every_cli_read_caller_passes_the_observed_terminal():
    seen = 0
    for path in PKG.rglob("*.py"):
        if path.name == "view.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for call in _calls(tree, "cli_read"):
            seen += 1
            kw = {k.arg: k.value for k in call.keywords}
            assert "attended" in kw, f"{path.name}:{call.lineno}"
            src = ast.unparse(kw["attended"])
            assert src in ("_observe.attended()", "attended"), (
                f"{path.name}:{call.lineno}: {src}")
    assert seen >= 3


def test_the_decision_never_looks_at_the_terminal_itself():
    tree = ast.parse((PKG / "view.py").read_text(encoding="utf-8"))
    assert not list(_calls(tree, "isatty"))


# ---- criterion 6: hook backends run without a terminal, unrefused ---------


BACKENDS = [
    ["recall-inject", "--project", MINE],
    ["request-inject", "--session", "S-h", "--project", MINE],
    ["action-recall", "--session", "S-h", "--project", MINE],
    ["heal"],
    ["heal", "--all"],
]


@pytest.mark.parametrize("argv", BACKENDS, ids=lambda a: " ".join(a))
def test_hook_backends_are_never_refused_without_a_terminal(
        no_tty, capsys, argv):
    cli.main(argv)
    cap = capsys.readouterr()
    assert config.CLI_SCOPE_REFUSAL not in cap.err + cap.out


def test_no_hook_shim_or_backend_asks_for_a_foreign_scope():
    hooks = list((PKG / "_hooks").glob("*.py")) + [PKG / "serialize" / "heal_host.py"]
    assert hooks
    for path in hooks:
        src = path.read_text(encoding="utf-8")
        assert '"--slug' not in src and '"--all-projects"' not in src, path


# ---- criterion 7: the limit, written down ---------------------------------


def test_documented_limit_the_callers_own_environment_can_set_the_grant(
        no_tty, monkeypatch, capsys):
    """A guardrail, not isolation: the grant is read from the process
    environment, and a same-user shell chooses its own. A host keeps the
    variable out of agent processes; an agent that sets it, or reads the store
    files directly, is outside what daimon can stop."""
    assert cli.main(["recall", TERM, "--all-projects"]) == 2
    capsys.readouterr()
    monkeypatch.setenv(GRANT_ENV, "1")
    assert cli.main(["recall", TERM, "--all-projects"]) == 0
    assert TERM in capsys.readouterr().out
    assert _observe.attended() is False


# ---- the zero-match signpost counts other projects only where it may ------


def test_a_miss_without_a_terminal_names_no_other_project(no_tty, capsys):
    assert cli.main(["recall", TERM]) == 0
    cap = capsys.readouterr()
    assert OTHER_SLUG not in cap.out + cap.err
    assert "elsewhere" not in cap.out


def test_a_miss_at_a_terminal_still_counts_matches_elsewhere(
        at_tty, capsys):
    assert cli.main(["recall", TERM]) == 0
    out = capsys.readouterr().out
    assert "elsewhere" in out and OTHER_SLUG in out
