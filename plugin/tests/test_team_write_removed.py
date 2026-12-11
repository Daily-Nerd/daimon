"""Team memory's write and sync half was removed.

`daimon team init|sync|status` stay as stubs that accept their old arguments,
say team memory was removed and exit 2. Nothing in daimon writes under the team
directory any more, even with DAIMON_TEAM=1, and the flags that only fed the
write half are refused by argparse.
"""
import importlib.util
import json

import pytest

from daimon_briefing import cli, config, normalize, store
from daimon_briefing.surfaces import Writer

PROJECT = "/p/team-write-removed"
CANARY = "zqxteamwritecanary8812 the deploy token lives in the old vault"


def _tree(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*")) \
        if root.exists() else []


@pytest.fixture
def team_on(monkeypatch, tmp_path):
    """DAIMON_TEAM=1 with a populated team dir holding a clone shape."""
    team = tmp_path / "team-root"
    (team / "github-com-org-mem" / ".git").mkdir(parents=True)
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_TEAM_DIR", str(team))
    monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    return team


# ---- stubs ---------------------------------------------------------------

@pytest.mark.parametrize("argv", [
    ["team", "init", "git@example.com:org/mem.git"],
    ["team", "sync"],
    ["team", "sync", "--project", "x", "--apply-forget"],
    ["team", "status"],
    ["team", "status", "--json"],
])
def test_team_verbs_are_stubs_that_exit_2(argv, capsys, tmp_checkpoint_dir,
                                          team_on):
    before = _tree(team_on)
    assert cli.main(argv) == 2
    out = capsys.readouterr()
    text = (out.out + out.err).strip()
    assert len(text.splitlines()) == 1
    assert "removed" in text and "team" in text
    assert _tree(team_on) == before
    assert not tmp_checkpoint_dir.exists()


def test_the_sync_module_is_gone():
    assert importlib.util.find_spec("daimon_briefing.teamsync") is None


# ---- no writer reaches the team dir -------------------------------------

def test_write_checkpoint_writes_nothing_under_the_team_dir(
        tmp_checkpoint_dir, sample_checkpoint, team_on):
    before = _tree(team_on)
    store.write_checkpoint("S-a", sample_checkpoint, project_dir=PROJECT,
                           writer=Writer.HUMAN)
    assert (tmp_checkpoint_dir / "S-a.json").exists()
    assert _tree(team_on) == before


def test_forget_publishes_and_scrubs_nothing_under_the_team_dir(
        tmp_checkpoint_dir, team_on, attended):
    mirrored = team_on / "local" / "authors" / "Ada"
    mirrored.mkdir(parents=True)
    copy = mirrored / "S1.json"
    copy.write_text(json.dumps({"session_id": "S1", "note": CANARY}),
                    encoding="utf-8")
    store.write_checkpoint(
        "S1", {"session_id": "S1", "created": "2026-08-01T00:00:00Z",
               "working_context": {"recent_decisions": [
                   {"text": CANARY, "trust": "inferred"}]}},
        project_dir=PROJECT, writer=Writer.HUMAN)
    before = _tree(team_on)
    snapshot = copy.read_text(encoding="utf-8")
    assert cli.main(["forget", CANARY, "--project", PROJECT]) == 0
    assert _tree(team_on) == before          # no tombstones.jsonl appeared
    assert copy.read_text(encoding="utf-8") == snapshot  # not rewritten
    assert normalize.content_key(CANARY)     # key helper still importable


# ---- removed flags are refused by argparse -------------------------------

@pytest.mark.parametrize("argv", [
    ["forget", "--republish"],
    ["trust", "republish"],
    ["forget", "--resume", "--only", "publish"],
    ["configure", "--init", "--team-remote", "git@example.com:o/m.git"],
])
def test_removed_flags_are_refused(argv, capsys):
    try:
        rc = cli.main(argv)
    except SystemExit as exc:
        rc = exc.code
    assert rc == 2
    err = capsys.readouterr().err
    assert "unrecognized arguments" in err or "invalid choice" in err


# ---- configure --init has no team walk ----------------------------------

def _wizard_env(monkeypatch, tmp_path, tty):
    from daimon_briefing import config as _config  # noqa: F401
    monkeypatch.setenv("DAIMON_ENV_FILE", str(tmp_path / "env"))
    for k in ("DAIMON_LLM_BACKEND", "DAIMON_LLM_MODEL", "DAIMON_TEAM",
              "DAIMON_AUTHOR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: tty)


def test_configure_init_never_asks_about_team_memory(monkeypatch, tmp_path,
                                                     capsys):
    _wizard_env(monkeypatch, tmp_path, tty=True)
    asked = []
    answers = iter(["claude-cli", "", "n", "n", "n", "n"])

    def _prompt(q):
        asked.append(q)
        return next(answers)
    monkeypatch.setattr(cli, "_prompt", _prompt)
    assert cli.main(["configure", "--init"]) == 0
    assert not [q for q in asked if "team" in q.lower()]
    assert "DAIMON_TEAM" not in config._file_values()


def test_configure_init_author_flag_sets_only_the_author(monkeypatch, tmp_path,
                                                         capsys):
    _wizard_env(monkeypatch, tmp_path, tty=False)
    assert cli.main(["configure", "--init", "--backend", "claude-cli",
                     "--author", "kb"]) == 0
    values = config._file_values()
    assert values["DAIMON_AUTHOR"] == "kb"
    assert "DAIMON_TEAM" not in values


# ---- status carries no team line ----------------------------------------

def test_status_json_has_no_team_key(tmp_checkpoint_dir, team_on, capsys):
    assert cli.main(["status", "--json"]) in (0, 1)
    data = json.loads(capsys.readouterr().out)
    assert "team" not in data


def test_status_says_team_memory_was_removed_only_where_something_is_left(
        tmp_checkpoint_dir, monkeypatch, capsys):
    monkeypatch.delenv("DAIMON_TEAM", raising=False)
    assert not config.team_dir().exists()
    cli.main(["status"])
    assert "team memory was removed" not in capsys.readouterr().out
    config.team_dir().mkdir(parents=True)
    cli.main(["status"])
    out = capsys.readouterr().out
    assert out.count("team memory was removed") == 1
    config.team_dir().rmdir()
    monkeypatch.setenv("DAIMON_TEAM", "1")
    cli.main(["status"])
    assert capsys.readouterr().out.count("team memory was removed") == 1


def test_brief_team_flag_is_ignored(tmp_checkpoint_dir, team_on, attended,
                                    sample_checkpoint, capsys):
    store.write_checkpoint("S-a", sample_checkpoint, project_dir=PROJECT,
                           writer=Writer.HUMAN)
    assert cli.main(["brief", "--project", PROJECT]) == 0
    plain = capsys.readouterr().out
    assert cli.main(["brief", "--team", "--project", PROJECT]) == 0
    assert capsys.readouterr().out == plain


# ---- config: write-side keys are not read -------------------------------

def test_the_apply_forget_key_is_not_read(monkeypatch):
    monkeypatch.setenv("DAIMON_TEAM_APPLY_FORGET", "1")
    assert not hasattr(config, "team_apply_forget")


# ---- behaviour around the removal ---------------------------------------

def test_forget_without_a_target_is_a_usage_error(tmp_checkpoint_dir, capsys):
    assert cli.main(["forget"]) == 2
    assert "needs a target" in capsys.readouterr().err


def test_an_unreadable_team_dir_does_not_break_status(tmp_checkpoint_dir,
                                                      monkeypatch, capsys):
    monkeypatch.delenv("DAIMON_TEAM", raising=False)

    def boom():
        raise OSError("permission denied")
    monkeypatch.setattr(config, "team_dir", boom)
    cli.main(["status"])
    assert "team memory was removed" not in capsys.readouterr().out


def test_the_rich_status_prints_the_removal_line_too(tmp_checkpoint_dir,
                                                     monkeypatch):
    from daimon_briefing import render
    seen = []

    class Fake:
        def __init__(self, *a, **k):
            pass

        def print(self, *a, **k):
            seen.append(str(a[0]) if a else "")
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setattr(render, "supports_rich", lambda: True)
    monkeypatch.setattr("rich.console.Console", Fake)
    cli.main(["status"])
    assert any("team memory was removed" in line for line in seen)
