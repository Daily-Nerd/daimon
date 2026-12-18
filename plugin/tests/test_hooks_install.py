"""#43: hook scripts ship in the package; `daimon hooks install <host>` puts
them at a stable path so registration survives every upgrade."""

import json
import stat
import sys
from pathlib import Path

import pytest

from daimon_briefing import cli
from daimon_briefing.hosts import codex_hooks

REPO_HOOK_DIR = Path(__file__).parents[2] / "hook"
PKG_HOOKS_DIR = Path(__file__).parents[1] / "daimon_briefing" / "_hooks"

_SCRIPTS_DIR = Path(__file__).parents[2] / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
from sync_hooks import SYNC_PAIRS  # noqa: E402

# Derived from the one shared manifest — the names copied into the packaged
# _hooks/ dir — so this list can never drift from what the sync script ships.
_PKG_HOOKS_REL = "plugin/daimon_briefing/_hooks/"
_SHIPPED = tuple(
    Path(dst).name for _, dst in SYNC_PAIRS if dst.startswith(_PKG_HOOKS_REL)
)

_WINDSURF_FILES = cli._HOOK_HOSTS["windsurf"]["files"]
# Derived from the installer's own manifest rather than restated here: a
# second list would let the install ship a file no test looks at. Scripts are
# what Codex executes; MODULES are imported by same-dir lookup (#943).
_CODEX_FILES = codex_hooks.FILES
_CODEX_SCRIPTS = tuple(n for n in _CODEX_FILES if n not in codex_hooks.MODULES)


@pytest.mark.parametrize("name", _SHIPPED)
def test_packaged_hook_matches_repo_copy(name):
    # Drift guard: the packaged copy IS the repo script, byte for byte. If
    # you edited hook/<name>, copy it into daimon_briefing/_hooks/ too.
    repo = (REPO_HOOK_DIR / name).read_bytes()
    packaged = (PKG_HOOKS_DIR / name).read_bytes()
    assert repo == packaged, f"{name}: repo hook/ and packaged _hooks/ differ"


def test_shipped_redact_matches_canonical_module():
    # #109: the standalone hooks scrub secrets with a redact.py shipped next to
    # them (they cannot import the venv-only package). It MUST stay byte-
    # identical to the canonical module, so patterns — and scar 0022's long-
    # input backtracking guarantee — live in ONE place and never drift.
    canonical = (Path(__file__).parents[1] / "daimon_briefing" / "redact.py").read_bytes()
    shipped = (PKG_HOOKS_DIR / "redact.py").read_bytes()
    assert shipped == canonical, "hook-shipped redact.py drifted from the canonical module"


def test_shipped_checks_runtime_matches_canonical_module():
    # #943: the pre-action hook runs the check runtime standalone and cannot
    # import the venv-only package, so a copy ships beside it. Same direction
    # as redact.py (scar 0049): the PACKAGE module is canonical. Hand-written
    # for the same reason redact's is — the parametrized test above joins
    # REPO_HOOK_DIR, which is the wrong end of this pair.
    canonical = (Path(__file__).parents[1] / "daimon_briefing"
                 / "checks_runtime.py").read_bytes()
    shipped = (PKG_HOOKS_DIR / "checks_runtime.py").read_bytes()
    assert shipped == canonical, \
        "hook-shipped checks_runtime.py drifted from the canonical module"


def test_shipped_checks_host_matches_canonical_module():
    # #943 slice 3: the adapter core ships beside the runtime, same direction
    # (scar 0049, the PACKAGE module is canonical). The parametrized guard
    # above compares hook/ against _hooks/; this one is the third side of the
    # triangle, and without it both copies could drift together.
    canonical = (Path(__file__).parents[1] / "daimon_briefing"
                 / "checks_host.py").read_bytes()
    shipped = (PKG_HOOKS_DIR / "checks_host.py").read_bytes()
    assert shipped == canonical, \
        "hook-shipped checks_host.py drifted from the canonical module"


def test_the_adapter_core_ships_to_both_standalone_dirs():
    # A host script loads checks_host.py as a same-dir sibling. Missing from
    # either destination is a hook that finds nothing and allows in silence,
    # on the plugin path or the installed path depending on which copy is
    # absent, which is the half-broken shape nobody reproduces.
    dests = {dst for src, dst in SYNC_PAIRS
             if src == "plugin/daimon_briefing/checks_host.py"}
    assert dests == {"plugin/daimon_briefing/_hooks/checks_host.py",
                     "hook/checks_host.py"}


def test_hooks_install_windsurf_writes_stable_executable_copies(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    rc = cli.main(["hooks", "install", "windsurf"])
    assert rc == 0
    target = tmp_path / ".daimon" / "hooks"
    for name in _WINDSURF_FILES:
        p = target / name
        assert p.is_file(), f"{name} not installed"
        assert p.stat().st_mode & stat.S_IXUSR, f"{name} not executable"
        assert p.read_bytes() == (PKG_HOOKS_DIR / name).read_bytes()
    out = capsys.readouterr().out
    # the registration snippet points at the STABLE installed path
    assert str(target / "daimon-windsurf-hooks.py") in out
    assert "pre_user_prompt" in out and "post_cascade_response" in out


def test_hooks_install_windsurf_prints_an_mcp_snippet(tmp_path, monkeypatch, capsys):
    # #1036 parity: Windsurf has no recall-hint hook (no --mcp-tool anywhere
    # here), and daimon does not write Cascade's own config — same posture as
    # the hooks registration snippet above this one, printed rather than
    # written, for the same file family (~/.codeium/windsurf/mcp_config.json).
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cli.main(["hooks", "install", "windsurf"]) == 0
    out = capsys.readouterr().out
    wrapper = tmp_path / ".daimon" / "hooks" / "daimon-mcp-serve.py"
    assert wrapper.is_file()
    assert "mcp_config.json" in out
    assert '"mcpServers"' in out
    assert '"daimon"' in out
    assert str(wrapper) in out
    assert "--mcp-tool" not in out


def test_hooks_install_is_idempotent_refresh(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cli.main(["hooks", "install", "windsurf"]) == 0
    stale = tmp_path / ".daimon" / "hooks" / "daimon-windsurf-hooks.py"
    stale.write_text("# stale old version")
    assert cli.main(["hooks", "install", "windsurf"]) == 0
    assert stale.read_bytes() == (PKG_HOOKS_DIR / "daimon-windsurf-hooks.py").read_bytes()


def test_hooks_install_unknown_host_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    rc = cli.main(["hooks", "install", "emacs"])
    assert rc == 2
    assert "emacs" in capsys.readouterr().err


def test_hooks_list_names_windsurf(capsys):
    rc = cli.main(["hooks", "list"])
    assert rc == 0
    assert "windsurf" in capsys.readouterr().out


# ---- codex: two scripts, two events, real hooks.json registration (#262) ----


def test_codex_host_files_match_the_installers_own_manifest():
    # #1045: mirrors test_kimi_hooks_install.py::test_kimi_is_a_known_hooks_host.
    # `_hooks_status_report` walks `_HOOK_HOSTS["codex"]["files"]`, not
    # `codex_hooks.FILES` directly, so a file the install writes and this list
    # omits goes stale invisibly, including the MCP wrapper.
    spec = cli._HOOK_HOSTS["codex"]
    assert set(spec["files"]) == set(codex_hooks.FILES)


def test_codex_scripts_are_packaged_and_drift_guarded():
    # The drift guard (test_packaged_hook_matches_repo_copy) parametrizes over
    # _SHIPPED, so proving the codex scripts are in _SHIPPED proves they are
    # both packaged AND covered by the byte-identity drift test.
    for name in _CODEX_FILES:
        assert name in _SHIPPED, f"{name} not shipped via sync_hooks manifest"


def test_hooks_list_names_codex_with_events(capsys):
    assert cli.main(["hooks", "list"]) == 0
    out = capsys.readouterr().out
    assert "codex" in out
    assert "SessionStart" in out and "Stop" in out
    assert "PreToolUse" in out


def test_the_codex_modules_are_shipped_but_never_registered(tmp_path,
                                                            monkeypatch):
    # #943: the modules ride along because the scripts load them by same-dir
    # lookup. They are imported, never run, and nothing registers them as a
    # hook — a module in the HOOKS manifest would be a command Codex tries to
    # execute on an event.
    assert set(codex_hooks.MODULES) <= set(codex_hooks.FILES)
    assert not (set(codex_hooks.MODULES)
                & {spec["script"] for spec in codex_hooks.HOOKS})
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cli.main(["hooks", "install", "codex"]) == 0
    cfg = json.loads((tmp_path / ".codex" / "hooks.json").read_text())["hooks"]
    commands = [h["command"] for groups in cfg.values() for g in groups
                for h in g["hooks"]]
    for name in codex_hooks.MODULES:
        assert not any(name in c for c in commands), f"{name} registered"


def test_hooks_install_codex_copies_scripts_and_lib_to_codex_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cli.main(["hooks", "install", "codex"]) == 0
    hooks_dir = tmp_path / ".codex" / "hooks"
    for name in _CODEX_FILES:
        p = hooks_dir / name
        assert p.is_file(), f"{name} not installed"
        assert p.read_bytes() == (PKG_HOOKS_DIR / name).read_bytes()
    # Codex executes the scripts directly, so they must be executable.
    for name in _CODEX_SCRIPTS:
        assert (hooks_dir / name).stat().st_mode & stat.S_IXUSR, f"{name} not executable"


def test_hooks_install_codex_registers_every_event(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cli.main(["hooks", "install", "codex"]) == 0
    cfg = json.loads((tmp_path / ".codex" / "hooks.json").read_text())["hooks"]

    assert "SessionStart" in cfg and "Stop" in cfg
    ss = cfg["SessionStart"][0]
    assert ss["matcher"] == "startup|resume"
    ss_hook = ss["hooks"][0]
    assert "daimon-codex-session-start.py" in ss_hook["command"]
    assert ss_hook["timeout"] == 10
    assert ss_hook["statusMessage"] == "Reading daimon briefing..."

    stop_hook = cfg["Stop"][0]["hooks"][0]
    assert "daimon-codex-stop.py" in stop_hook["command"]
    assert stop_hook["statusMessage"] == "Writing daimon checkpoint..."

    # #943: the pre-action check, kept to shell actions by its matcher and
    # carrying no statusMessage — it fires before every command, not once a
    # session.
    pre = cfg["PreToolUse"][0]
    assert pre["matcher"] == "Bash|shell"
    assert "daimon-codex-pre-action.py" in pre["hooks"][0]["command"]
    assert pre["hooks"][0]["timeout"] == 10
    assert "statusMessage" not in pre["hooks"][0]


def test_hooks_install_codex_preserves_unrelated_entries(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    codex = tmp_path / ".codex"
    codex.mkdir()
    (codex / "hooks.json").write_text(json.dumps({
        "hooks": {
            # a foreign entry under an event daimon ALSO uses
            "SessionStart": [
                {"hooks": [{"type": "command", "command": "python3 /other/thing.py"}]}
            ],
            # a foreign entry under the event #943 added
            "PreToolUse": [
                {"hooks": [{"type": "command", "command": "echo hi"}]}
            ],
        }
    }))
    assert cli.main(["hooks", "install", "codex"]) == 0
    cfg = json.loads((codex / "hooks.json").read_text())["hooks"]

    ss_cmds = [h["command"] for g in cfg["SessionStart"] for h in g["hooks"]]
    assert "python3 /other/thing.py" in ss_cmds  # foreign entry untouched
    assert any("daimon-codex-session-start.py" in c for c in ss_cmds)  # ours added
    pre_cmds = [h["command"] for g in cfg["PreToolUse"] for h in g["hooks"]]
    assert "echo hi" in pre_cmds  # foreign entry untouched
    assert any("daimon-codex-pre-action.py" in c for c in pre_cmds)  # ours added


def test_hooks_install_codex_recovers_corrupt_hooks_json(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    codex = tmp_path / ".codex"
    codex.mkdir()
    (codex / "hooks.json").write_text("{not json", encoding="utf-8")
    assert cli.main(["hooks", "install", "codex"]) == 0
    cfg = json.loads((codex / "hooks.json").read_text())["hooks"]
    assert any("daimon-codex-session-start.py" in h["command"]
               for g in cfg["SessionStart"] for h in g["hooks"])
    # the corrupt original is preserved as a backup, not silently destroyed
    backups = list(codex.glob("hooks.json.daimon-backup-*"))
    assert backups and backups[0].read_text(encoding="utf-8") == "{not json"


def test_hooks_install_codex_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cli.main(["hooks", "install", "codex"]) == 0
    assert cli.main(["hooks", "install", "codex"]) == 0  # re-run must not duplicate
    cfg = json.loads((tmp_path / ".codex" / "hooks.json").read_text())["hooks"]
    for spec in codex_hooks.HOOKS:
        # Counted per SCRIPT, not per event: #1031 put a second registration
        # under PreToolUse, so an event now legitimately carries more than one
        # group and only a duplicate of the same script is the bug here.
        ours = [g for g in cfg[spec["event"]]
                if codex_hooks._is_ours(g, spec["script"])]
        assert len(ours) == 1, spec["script"]


def test_hooks_install_codex_refreshes_stale_script(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cli.main(["hooks", "install", "codex"]) == 0
    stale = tmp_path / ".codex" / "hooks" / "daimon-codex-stop.py"
    stale.write_text("# stale old version")
    assert cli.main(["hooks", "install", "codex"]) == 0
    assert stale.read_bytes() == (PKG_HOOKS_DIR / "daimon-codex-stop.py").read_bytes()


def test_hooks_install_codex_registers_user_prompt_submit(tmp_path, monkeypatch):
    # #1042: the per-prompt recall injection hook.
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cli.main(["hooks", "install", "codex"]) == 0
    cfg = json.loads((tmp_path / ".codex" / "hooks.json").read_text())["hooks"]
    assert "UserPromptSubmit" in cfg
    ups_hook = cfg["UserPromptSubmit"][0]["hooks"][0]
    assert "daimon-codex-user-prompt-submit.py" in ups_hook["command"]
    assert (tmp_path / ".codex" / "hooks"
           / "daimon-codex-user-prompt-submit.py").is_file()


def test_hooks_install_codex_output_tells_user_to_trust(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cli.main(["hooks", "install", "codex"]) == 0
    out = capsys.readouterr().out
    assert "/hooks" in out
    assert "trust" in out.lower()


def test_hooks_install_codex_is_lifecycle_not_skill(tmp_path, monkeypatch):
    # `daimon hooks install codex` installs LIFECYCLE hooks (scripts + hooks.json).
    # It must NOT write the agent skill — ~/.codex/AGENTS.md is the skill's file.
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cli.main(["hooks", "install", "codex"]) == 0
    assert (tmp_path / ".codex" / "hooks.json").exists()
    assert not (tmp_path / ".codex" / "AGENTS.md").exists()


def test_skill_install_codex_is_not_lifecycle_hooks(tmp_path, monkeypatch):
    # Converse: `daimon skill install codex` teaches the agent (AGENTS.md) and
    # must NOT register lifecycle hooks — no hooks.json.
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cli.main(["skill", "install", "codex"]) == 0
    assert (tmp_path / ".codex" / "AGENTS.md").exists()
    assert not (tmp_path / ".codex" / "hooks.json").exists()


# ---- #943: installing the hook also materializes what it reads ------------


def _arm_a_check(project):
    """A ruling with a check, armed the way a human arms one."""
    import hashlib

    from daimon_briefing import refutations
    body = "#!/bin/sh\nexit 0\n"
    ruling_id = refutations.assert_ruling(
        subject="public posts", verdict="the rule for public posts",
        scope="publishing", evidence=["issue:943"], channel="cli-agent",
        check={"match": "gh pr create", "body": body, "intent": "warn"},
        project_dir=str(project))
    refutations.ratify(
        ruling_id, channel="ui",
        check_sha256=hashlib.sha256(body.encode("utf-8")).hexdigest(),
        project_dir=str(project))
    return ruling_id


@pytest.mark.parametrize("host", ["codex", "windsurf"])
def test_hooks_install_reports_what_is_armed_for_this_project(
        host, tmp_path, monkeypatch, capsys):
    """Installing the hook and materializing what it reads are one step. Left
    apart, the supported install ends with a hook in place and an empty
    checks directory, which reads on every surface as "armed, nothing fired"
    rather than "never wired"."""
    project = tmp_path / "proj"
    project.mkdir()
    _arm_a_check(project)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(project)
    assert cli.main(["hooks", "install", host]) == 0
    out = capsys.readouterr().out
    assert "checks: 1 armed for " in out


def test_hooks_install_says_zero_when_the_project_arms_nothing(
        tmp_path, monkeypatch, capsys):
    """Not silence. "Nothing is armed here" is the ordinary state and it is
    the one a reader most needs told apart from "the sync did not run"."""
    project = tmp_path / "proj"
    project.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(project)
    assert cli.main(["hooks", "install", "codex"]) == 0
    assert "checks: 0 armed for " in capsys.readouterr().out


def test_a_failed_check_sync_is_information_and_not_a_failed_install(
        tmp_path, monkeypatch, capsys):
    """The hook files landed and the registration landed. Returning non-zero
    would report that as a failed install and send the operator looking for a
    problem in the half that worked."""
    from daimon_briefing import config
    project = tmp_path / "proj"
    project.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(project)
    base = config.checks_dir()
    base.mkdir(parents=True, exist_ok=True)
    (base / "manifest.json").write_text("{not json", encoding="utf-8")

    assert cli.main(["hooks", "install", "codex"]) == 0
    out = capsys.readouterr().out
    assert "checks: " in out
    assert "disarm" in out  # the refusal's own words, not a rewrite
    assert (tmp_path / ".codex" / "hooks.json").exists()


def test_hooks_install_grows_no_slug_flag(capsys):
    """`--slug` reaches ten human-only decision verbs and is refused on a
    tenant-scoped home. Widening it to a verb that materializes executables
    would hand bucket-choosing power past the check that gates it (#899,
    #948)."""
    with pytest.raises(SystemExit):
        cli.main(["hooks", "install", "codex", "--slug", "somewhere"])


# ---- #1012: the rich install summary -----------------------------------------
#
# Plain install output is pinned byte-for-byte by the tests above; rich
# groups the same lines under Installed / Registration / Next steps so the
# two lifecycle installs read as one product.


def test_hooks_install_rich_groups_a_manual_registration_host(
        tmp_path, monkeypatch, capsys):
    from daimon_briefing import render

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(render, "supports_rich", lambda: True)
    assert cli.main(["hooks", "install", "windsurf"]) == 0
    out = capsys.readouterr().out
    assert "daimon hooks install windsurf" in out
    assert "Installed" in out
    assert "Next steps" in out
    # the manual registration snippet is content, not rewritten (#1012);
    # assert the short anchors - the tmp paths fold under the 80-col test
    # console, and the plain test above pins them byte for byte
    assert "command: python3" in out
    assert "pre_user_prompt" in out and "post_cascade_response" in out
    assert "checks: " in out


def test_hooks_install_rich_groups_a_self_registering_host(
        tmp_path, monkeypatch, capsys):
    from daimon_briefing import render

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(render, "supports_rich", lambda: True)
    assert cli.main(["hooks", "install", "codex"]) == 0
    out = capsys.readouterr().out
    assert "daimon hooks install codex" in out
    assert "Installed" in out
    assert "Registration" in out
    assert "SessionStart: registered" in out
    assert "trust" in out.lower()
    assert "checks: " in out


def test_hooks_install_plain_output_is_unchanged_by_the_summary(
        tmp_path, monkeypatch, capsys):
    """The grouping is rich-only: a pipe still reads the exact pre-#1012
    lines, group headers included in nothing."""
    monkeypatch.setenv("HOME", str(tmp_path))
    capsys.readouterr()
    assert cli.main(["hooks", "install", "codex"]) == 0
    out = capsys.readouterr().out
    assert "installed" in out and "registered" in out
    assert "Installed" not in out and "Registration" not in out
    assert "Next steps" not in out
