"""A read through a sealed checkout hostgit refused is refused out loud, never
answered as an empty project (#1512).

Invariant: a read keyed by a project path never answers for a checkout hostgit
refused as though that project had no data. The one place a caller's project
argument becomes a read is `config.resolve_read_project`; it refuses there, so
a verb cannot forget. Verbs that report a refusal in band (the briefing, the
status, the hook backends) opt out by name, in ONE constant the tree walk reads.
"""

import argparse
import io
import json
import shutil

import pytest

from daimon_briefing import (cli, config, hooks, hostgit, mcp_tools, refutations)
from tests import _leaves
from tests.test_hostgit_config_gate import _plain
from tests.test_hostgit_sealed import fake_repo

pytestmark = pytest.mark.usefixtures("attended")

needs_git = pytest.mark.skipif(shutil.which("git") is None,
                               reason="git not installed")

CODE = "config-key:core.pager"


@pytest.fixture
def repo(tmp_path):
    root = fake_repo(tmp_path / "repo")
    hostgit.configure(posture="sealed", ceiling=tmp_path)
    return root


def refuse(root):
    assert _plain(root, "config", "core.pager", "value").returncode == 0


def repair(root):
    assert _plain(root, "config", "--unset", "core.pager").returncode == 0


def run(capsys, *argv):
    capsys.readouterr()
    rc = cli.main(list(argv))
    out = capsys.readouterr()
    return rc, out.out, out.err


# ---- the verb the host named ------------------------------------------------


@needs_git
def test_ruling_list_json_on_a_refused_checkout_exits_2_with_a_refused_object(
        repo, capsys):
    refuse(repo)
    rc, out, err = run(capsys, "ruling", "list", "--json", "--project",
                       str(repo))
    assert rc == 2
    assert json.loads(out) == {"refused": {
        "code": CODE,
        "config": {"section": "core", "name": "pager", "subsection": None},
        "path": str(repo.resolve())}}
    assert CODE in err


@needs_git
def test_the_refusal_without_json_names_the_code_on_stderr_only(repo, capsys):
    refuse(repo)
    rc, out, err = run(capsys, "ruling", "list", "--project", str(repo))
    assert rc == 2 and out == ""
    assert f"project refused ({CODE})" in err


@needs_git
def test_a_structured_lfs_refusal_reaches_the_json(repo, capsys):
    assert _plain(repo, "config", "filter.lfs.smudge", "x").returncode == 0
    rc, out, _ = run(capsys, "ruling", "list", "--json", "--project",
                     str(repo))
    assert rc == 2
    got = json.loads(out)["refused"]
    assert got["code"] == "config-key:filter.smudge"
    assert got["config"] == {"section": "filter", "name": "smudge",
                             "subsection": "lfs"}


@needs_git
def test_a_zero_ruling_project_still_exits_0_with_an_empty_list(repo, capsys):
    path = refutations._path(str(repo))
    path.parent.mkdir(parents=True, exist_ok=True)
    rc, out, _ = run(capsys, "ruling", "list", "--json", "--project",
                     str(repo))
    assert rc == 0 and json.loads(out) == []


@needs_git
def test_a_refused_subdirectory_is_refused_too(repo, capsys):
    refuse(repo)
    sub = repo / "nested"
    sub.mkdir()
    rc, out, _ = run(capsys, "ruling", "list", "--json", "--project", str(sub))
    assert rc == 2 and json.loads(out)["refused"]["code"] == CODE


@needs_git
def test_a_repaired_config_answers_in_the_same_process(repo, capsys):
    refuse(repo)
    assert run(capsys, "ruling", "list", "--json", "--project",
               str(repo))[0] == 2
    repair(repo)
    path = refutations._path(str(repo))
    path.parent.mkdir(parents=True, exist_ok=True)
    rc, out, _ = run(capsys, "ruling", "list", "--json", "--project",
                     str(repo))
    assert rc == 0 and json.loads(out) == []


@needs_git
def test_ambient_posture_is_untouched(repo, capsys):
    refuse(repo)
    hostgit.configure(posture="ambient")
    path = refutations._path(str(repo))
    path.parent.mkdir(parents=True, exist_ok=True)
    rc, out, _ = run(capsys, "ruling", "list", "--json", "--project",
                     str(repo))
    assert rc == 0 and json.loads(out) == []


# ---- the boundary itself ----------------------------------------------------


@needs_git
def test_the_read_boundary_raises_for_a_refusal_and_opt_out_reads_through(repo):
    refuse(repo)
    with pytest.raises(config.ProjectRefused) as err:
        config.resolve_read_project(str(repo))
    assert err.value.code == CODE and err.value.path == str(repo.resolve())
    assert err.value.config == hostgit.ConfigKey("core", "pager", None)
    assert config.resolve_read_project(str(repo), refusal_ok=True) == str(
        repo.resolve())


def test_a_write_refusal_is_a_project_refusal(repo):
    assert issubclass(config.ProjectWriteRefused, config.ProjectRefused)


@needs_git
def test_a_non_directory_or_a_slug_is_not_a_checkout_to_refuse(repo):
    refuse(repo)
    assert config.resolve_project_dir("-some-slug") == "-some-slug"
    config.resolve_read_project("/no/such/dir/anywhere")


# ---- MCP and hooks ----------------------------------------------------------


@needs_git
def test_mcp_tools_that_read_refuse_and_the_briefing_tools_answer(repo,
                                                                  monkeypatch):
    refuse(repo)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", str(repo))
    for name, args in (("daimon_recall", {"query": "x"}),
                       ("requests_inbox", {})):
        with pytest.raises(mcp_tools.ToolError) as err:
            mcp_tools.HANDLERS[name](args)
        assert CODE in str(err.value)
    assert CODE in mcp_tools.HANDLERS["daimon_brief"]({}).text
    mcp_tools.HANDLERS["daimon_status"]({})


@needs_git
def test_the_prompt_hook_never_raises_and_says_the_code(repo, monkeypatch):
    refuse(repo)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", str(repo))
    ctx = hooks.pre_llm_call(session_id="new", user_message="hi",
                             conversation_history=[], is_first_turn=True,
                             model="m", platform="cli")
    assert ctx and CODE in ctx["context"]


# ---- every CLI verb ---------------------------------------------------------


# Verbs that touch hostgit without reading a project's data, each with why.
NOT_A_PROJECT_READ = {
    ("team", "init"): "clones a remote into the team sidecar; the project only "
                      "scopes the new team",
    ("skill", "uninstall"): "removes files under the repository root; reads "
                            "no bucket",
    ("skill", "status"): "reports files under the repository root; reads no "
                         "bucket",
    ("skill", "install"): "writes files under the repository root; reads no "
                          "bucket",
}


def _fill(parser) -> list[str]:
    """argv that satisfies the parser's required arguments: the refusal fires
    where the project resolves, and parsing must get that far."""
    out = []
    for a in parser._actions:
        if isinstance(a, (argparse._HelpAction, argparse._SubParsersAction)):
            continue
        if a.option_strings and not a.required:
            continue
        value = "1" if a.choices is None else str(next(iter(a.choices)))
        if a.nargs in ("+", "*") or (a.nargs and a.nargs not in ("?",)):
            value = [value]
        elif a.nargs == 0:
            value = []
        parts = value if isinstance(value, list) else [value]
        out += ([a.option_strings[0]] if a.option_strings else []) + parts
    return out


@needs_git
def test_every_cli_verb_refuses_a_refused_checkout_or_opts_out_by_name(
        repo, monkeypatch, capsys):
    refuse(repo)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", str(repo))
    monkeypatch.chdir(repo)
    resolved: list[str] = []
    real = hostgit.project

    def spy(path):
        resolved.append(str(path))
        return real(path)

    monkeypatch.setattr(hostgit, "project", spy)
    leaves = _leaves.leaf_parsers(cli.build_parser())
    refused, opted, no_project = set(), set(), set()
    unnamed: list = []
    write_refused: set = set()
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    for leaf, parser in leaves.items():
        if parser.get_default("long_running"):
            continue  # a server verb blocks until killed
        resolved.clear()
        config.resolve_project_root.cache_clear()
        try:
            rc = cli.main([*leaf, *_fill(parser)])
        except SystemExit:
            continue  # a verb that cannot run headless (serve, a prompt)
        except config.ProjectRefused:
            # Only a verb that opts out can reach here, and it must have said
            # the refusal in band, never let it escape past `main`.
            raise AssertionError(f"{leaf} let a refusal escape past main")
        except Exception:  # noqa: BLE001 - a crash is not this test's subject
            rc = None
        seen = capsys.readouterr()
        err = seen.err
        if rc == 2 and f"project refused ({CODE})" in err:
            assert leaf not in cli.REFUSAL_OPT_OUT, leaf
            refused.add(leaf)
        elif f"checkout refused ({CODE})" in seen.out + err:
            write_refused.add(leaf)  # the write path's own refusal (rc 1)
        elif resolved and leaf in NOT_A_PROJECT_READ:
            continue
        elif resolved:
            # It resolved a project through hostgit and was not refused: it
            # must have said so by name.
            if leaf in cli.REFUSAL_OPT_OUT:
                opted.add(leaf)
            else:
                unnamed.append((leaf, rc, err.strip()[:80]))
        else:
            no_project.add(leaf)
    assert not unnamed, unnamed
    assert {("ruling", "propose")} <= write_refused
    assert set(NOT_A_PROJECT_READ) <= set(leaves)
    assert cli.REFUSAL_OPT_OUT <= set(leaves)
    assert opted <= cli.REFUSAL_OPT_OUT
    assert {("ruling", "list"), ("recall",), ("loops",)} <= refused, sorted(refused)
    assert len(refused) >= 25, sorted(refused)
    assert {("brief",), ("status",)} <= opted


@needs_git
@pytest.mark.parametrize("argv", [["status"], ["status", "--json"],
                                  ["projects"], ["stats"], ["brief"],
                                  ["hooks", "status"], ["team", "status"]])
def test_an_opt_out_verb_answers_on_a_refused_checkout(repo, monkeypatch,
                                                       capsys, argv):
    refuse(repo)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", str(repo))
    monkeypatch.chdir(repo)
    rc = cli.main(argv)
    assert rc in (0, 1) and "project refused" not in capsys.readouterr().err


# ---- the in-band callers keep reading when the marker could be dropped -------


@needs_git
@pytest.mark.parametrize("argv, stdin", [
    (["brief"], ""), (["status"], ""), (["status", "--json"], ""),
    (["recall-inject", "--session", "s1"], "how did we fix the failing build"),
    (["request-inject", "--session", "s1"], ""),
    (["action-recall", "--session", "s1"], "pytest -q tests"),
    (["heal"], ""), (["serialize", "/no/such/transcript.jsonl"], ""),
])
def test_no_refusal_is_raised_anywhere_inside_an_in_band_caller(
        repo, monkeypatch, capsys, argv, stdin):
    """Run each in-band caller from a SUBDIRECTORY of the refused checkout with
    DAIMON_PROJECT_DIR set, and watch the gate itself: a
    refusal raised and swallowed deep inside (a hook backend catches
    everything) would otherwise be invisible."""
    refuse(repo)
    sub = repo / "nested"
    sub.mkdir()
    monkeypatch.setenv("DAIMON_PROJECT_DIR", str(repo))
    monkeypatch.chdir(sub)
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    raised: list = []
    real = config.require_checkout

    def watch(path):
        try:
            real(path)
        except config.ProjectRefused as exc:
            raised.append((str(path), exc.code))
            raise

    monkeypatch.setattr(config, "require_checkout", watch)
    rc = cli.main(argv)
    out = capsys.readouterr()
    assert not raised, raised
    assert "project refused" not in out.err
    if argv[0] != "serialize":  # a missing transcript is serialize's own rc 2
        assert rc in (0, 1)
    if argv == ["brief"]:
        assert CODE in out.out


@needs_git
def test_the_mcp_and_hook_in_band_callers_raise_no_refusal_either(
        repo, monkeypatch):
    refuse(repo)
    sub = repo / "nested"
    sub.mkdir()
    monkeypatch.setenv("DAIMON_PROJECT_DIR", str(repo))
    monkeypatch.chdir(sub)
    raised: list = []
    real = config.require_checkout

    def watch(path):
        try:
            real(path)
        except config.ProjectRefused as exc:
            raised.append((str(path), exc.code))
            raise

    monkeypatch.setattr(config, "require_checkout", watch)
    assert CODE in mcp_tools.HANDLERS["daimon_brief"]({}).text
    assert not raised, ("brief", raised)
    mcp_tools.HANDLERS["daimon_status"]({})
    assert not raised, ("status", raised)
    ctx = hooks.pre_llm_call(session_id="new", user_message="hi",
                             conversation_history=[], is_first_turn=True,
                             model="m", platform="cli")
    assert ctx and CODE in ctx["context"]
    assert not raised, raised
