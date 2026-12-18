"""`daimon hooks install kimi` — the TOML registration path (#988).

Every shipped host manager so far writes JSON and can re-serialize the whole
file safely. Kimi Code reads a TOML `config.toml` that its own login flow
populates with provider credentials and model tables, and it has a trap the
JSON hosts do not: a `[[hooks]]` entry with a FIFTH field fails the WHOLE
config load, not just that entry. Two rules follow, and these tests are what
holds them.

1. Never re-serialize. The installer appends and removes TEXT BLOCKS, so
   everything it did not write comes back byte-identical, comments and key
   order included. A round trip (install then remove) is the assertion.
2. Exactly four fields per entry, always.

Measured against Kimi Code 0.42.0 on 2026-09-09; the probe notes carry the
payloads and the config shape.
"""

import json
import stat
import sys
from pathlib import Path

import pytest

from daimon_briefing.hosts import kimi_hooks

REPO = Path(__file__).resolve().parents[2]
PKG_HOOKS = REPO / "plugin" / "daimon_briefing" / "_hooks"

# A config.toml shaped like the one Kimi's login flow writes: provider tables,
# an OAuth sub-table, a comment, and no hooks at all. Nothing daimon owns.
BASE_CONFIG = """\
# Kimi Code configuration.
model = "kimi-code/kimi-for-coding"

[services.moonshot]
api_key = "REDACTED"

[services.moonshot_fetch.oauth]
storage = "file"
key = "oauth/kimi-code"
"""


def _home(tmp_path) -> Path:
    home = tmp_path / "home"
    (home / ".kimi-code").mkdir(parents=True)
    return home


def _write_config(home: Path, text: str) -> Path:
    path = home / ".kimi-code" / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def _install(home: Path, env=None):
    return kimi_hooks.install(PKG_HOOKS, home, env=env if env is not None else {})


# ---- where things go ----

def test_the_config_home_defaults_to_the_dot_directory(tmp_path):
    home = _home(tmp_path)
    assert kimi_hooks.config_home(home, env={}) == home / ".kimi-code"


def test_kimi_code_home_overrides_the_default(tmp_path):
    """Kimi documents `KIMI_CODE_HOME` for its user scope. Honouring it is what
    lets a test, and a person with a relocated config, install somewhere that
    is not the real `~/.kimi-code`."""
    elsewhere = tmp_path / "relocated"
    home = _home(tmp_path)
    env = {"KIMI_CODE_HOME": str(elsewhere)}
    assert kimi_hooks.config_home(home, env=env) == elsewhere
    assert kimi_hooks.config_path(home, env=env) == elsewhere / "config.toml"


def test_install_copies_every_file_and_marks_the_scripts_executable(tmp_path):
    home = _home(tmp_path)
    _write_config(home, BASE_CONFIG)
    _install(home)
    hooks_dir = kimi_hooks.hooks_dir(home, env={})
    for name in kimi_hooks.FILES:
        dest = hooks_dir / name
        assert dest.exists(), f"{name} was not installed"
        assert dest.read_bytes() == (PKG_HOOKS / name).read_bytes()
        executable = bool(dest.stat().st_mode & stat.S_IXUSR)
        # The shared modules are imported by same-dir lookup, never executed.
        assert executable is (name not in kimi_hooks.MODULES), name


# ---- the four-field rule ----

def test_every_written_entry_carries_exactly_the_four_allowed_fields(tmp_path):
    """The trap this whole module is shaped around. A fifth field does not
    degrade the entry, it fails the entire config load, so a `statusMessage`
    copied over from the Codex manager would silently unhook the host."""
    home = _home(tmp_path)
    _write_config(home, BASE_CONFIG)
    _install(home)
    blocks = kimi_hooks._hook_blocks(kimi_hooks.config_path(home, env={})
                                     .read_text(encoding="utf-8"))
    assert len(blocks) == len(kimi_hooks.HOOKS)
    for block in blocks:
        assert set(block.fields) == {"event", "matcher", "command", "timeout"}


def test_the_timeout_written_is_inside_the_hosts_accepted_range(tmp_path):
    home = _home(tmp_path)
    _write_config(home, BASE_CONFIG)
    _install(home)
    for block in kimi_hooks._hook_blocks(
            kimi_hooks.config_path(home, env={}).read_text(encoding="utf-8")):
        assert 1 <= int(block.fields["timeout"]) <= 600


def test_the_three_measured_events_are_registered(tmp_path):
    """No `SessionStart`: its stdout is dropped by the host, so registering it
    would spawn an interpreter per session to write to a closed pipe. No
    `PreToolUse`: the deny channel is unmeasured, so no check profile ships."""
    home = _home(tmp_path)
    _write_config(home, BASE_CONFIG)
    _install(home)
    events = {b.fields["event"] for b in kimi_hooks._hook_blocks(
        kimi_hooks.config_path(home, env={}).read_text(encoding="utf-8"))}
    assert events == {"UserPromptSubmit", "SessionEnd", "Stop"}


def test_each_command_points_at_the_installed_script_by_absolute_path(tmp_path):
    """Kimi runs the command as given, from the session's cwd. A relative path
    would resolve against the project the person happens to be in."""
    home = _home(tmp_path)
    _write_config(home, BASE_CONFIG)
    _install(home)
    hooks_dir = kimi_hooks.hooks_dir(home, env={})
    commands = {b.fields["command"] for b in kimi_hooks._hook_blocks(
        kimi_hooks.config_path(home, env={}).read_text(encoding="utf-8"))}
    assert len(commands) == len(kimi_hooks.HOOKS)
    for command in commands:
        assert str(hooks_dir) in command
        # index 1, not -1 (#1036 parity): the UserPromptSubmit command may
        # carry a trailing --mcp-tool argument after the script path.
        script = command.split()[1]
        assert Path(script).is_absolute()
        assert Path(script).exists()


# ---- never disturb what we do not own ----

def test_everything_above_our_blocks_survives_byte_for_byte(tmp_path):
    home = _home(tmp_path)
    path = _write_config(home, BASE_CONFIG)
    _install(home)
    after = path.read_text(encoding="utf-8")
    assert after.startswith(BASE_CONFIG), (
        "the installer rewrote content it does not own")


def test_install_then_remove_restores_the_file_byte_for_byte(tmp_path):
    """The round trip is the real guard. It catches a re-serializing writer,
    a dropped comment, a reordered key, and blank lines accumulating across
    repeated install/remove cycles, none of which a field-level assertion
    would notice."""
    home = _home(tmp_path)
    path = _write_config(home, BASE_CONFIG)
    for _ in range(3):
        _install(home)
        kimi_hooks.remove(home, env={})
        assert path.read_text(encoding="utf-8") == BASE_CONFIG


def test_a_crlf_config_keeps_its_line_endings_across_install_and_remove(tmp_path):
    """A config.toml that passed through a Windows editor ends every line in
    CRLF. Reading it with universal newlines and writing LF back would rewrite
    every line the installer does not own, which is the exact thing "never
    re-serialize" exists to prevent. The installer's own lines follow the
    file's convention so the result is not a mixed-ending file either."""
    home = _home(tmp_path)
    path = home / ".kimi-code" / "config.toml"
    crlf = BASE_CONFIG.replace("\n", "\r\n").encode("utf-8")
    path.write_bytes(crlf)
    _install(home)
    after = path.read_bytes()
    assert after.startswith(crlf)
    assert b"\n" not in after.replace(b"\r\n", b""), (
        "the installer's own lines must match the file's line endings")
    kimi_hooks.remove(home, env={})
    assert path.read_bytes() == crlf


def test_a_config_without_a_trailing_newline_gains_exactly_one(tmp_path):
    """The one byte the round trip does not restore, pinned so the docs can
    say exactly that instead of "byte for byte". A last line with no newline
    needs one before a block can be appended, and remove has no way to tell
    that newline from one the person wrote."""
    home = _home(tmp_path)
    bare = BASE_CONFIG.rstrip("\n")
    path = _write_config(home, bare)
    _install(home)
    kimi_hooks.remove(home, env={})
    assert path.read_text(encoding="utf-8") == bare + "\n"


def test_a_foreign_hooks_entry_is_never_touched(tmp_path):
    """Someone else's `[[hooks]]` block is the case where "remove our entries"
    and "remove the hooks array" differ, and only one of them is correct."""
    foreign = BASE_CONFIG + """
[[hooks]]
event = "PreToolUse"
matcher = "Bash"
command = "python3 /home/someone/my-own-linter.py"
timeout = 5
"""
    home = _home(tmp_path)
    path = _write_config(home, foreign)
    _install(home)
    kimi_hooks.remove(home, env={})
    assert path.read_text(encoding="utf-8") == foreign


def test_install_is_idempotent(tmp_path):
    home = _home(tmp_path)
    path = _write_config(home, BASE_CONFIG)
    _install(home)
    once = path.read_text(encoding="utf-8")
    lines = _install(home)
    assert path.read_text(encoding="utf-8") == once
    assert any("already registered" in line for line in lines)


def test_a_stale_registration_is_refreshed_rather_than_duplicated(tmp_path):
    """A person who installed under an older path, or moved KIMI_CODE_HOME,
    has a daimon block pointing at a script that is no longer there. It must
    end up corrected, not doubled: two `UserPromptSubmit` entries mean two
    briefings in one prompt."""
    stale = BASE_CONFIG + """
[[hooks]]
event = "UserPromptSubmit"
matcher = ".*"
command = "python3 /old/path/daimon-kimi-user-prompt-submit.py"
timeout = 10
"""
    home = _home(tmp_path)
    path = _write_config(home, stale)
    _install(home)
    text = path.read_text(encoding="utf-8")
    blocks = [b for b in kimi_hooks._hook_blocks(text)
              if b.fields.get("event") == "UserPromptSubmit"]
    assert len(blocks) == 1
    assert "/old/path/" not in text


def test_the_existing_file_is_backed_up_before_the_first_write(tmp_path):
    home = _home(tmp_path)
    _write_config(home, BASE_CONFIG)
    _install(home)
    backups = list((home / ".kimi-code").glob("config.toml.daimon-backup-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == BASE_CONFIG


def test_a_missing_config_is_created_rather_than_refused(tmp_path):
    """`hooks install` before the first `kimi` login. Nothing to preserve, so
    nothing to back up, and the file we write is ours alone."""
    home = _home(tmp_path)
    lines = _install(home)
    path = kimi_hooks.config_path(home, env={})
    assert path.exists()
    assert len(kimi_hooks._hook_blocks(path.read_text(encoding="utf-8"))) == 3
    assert not list((home / ".kimi-code").glob("config.toml.daimon-backup-*"))
    assert any("registered" in line for line in lines)


def test_remove_on_a_config_with_no_daimon_blocks_writes_nothing(tmp_path):
    home = _home(tmp_path)
    path = _write_config(home, BASE_CONFIG)
    before = path.stat().st_mtime_ns
    kimi_hooks.remove(home, env={})
    assert path.read_text(encoding="utf-8") == BASE_CONFIG
    assert path.stat().st_mtime_ns == before, "a no-op still rewrote the file"


def test_remove_without_a_config_file_is_not_an_error(tmp_path):
    home = _home(tmp_path)
    lines = kimi_hooks.remove(home, env={})
    assert lines and not kimi_hooks.config_path(home, env={}).exists()


# ---- the block parser itself ----

def test_a_block_ends_at_the_next_table_header(tmp_path):
    text = """\
[[hooks]]
event = "Stop"
command = "python3 /x/daimon-kimi-stop.py"

[services.other]
key = "value"
"""
    blocks = kimi_hooks._hook_blocks(text)
    assert len(blocks) == 1
    assert "services.other" not in "\n".join(
        text.splitlines()[blocks[0].start:blocks[0].end])


def test_the_parser_reads_indented_and_commented_entries(tmp_path):
    """Not a shape daimon writes, but one a person can hand-edit into the file.
    A parser that misses it would leave a duplicate behind on the next
    install."""
    text = """\
  [[hooks]]
  event = "Stop"   # fires per turn
  matcher = ".*"
  command = "python3 /x/hooks/daimon-kimi-stop.py"
  timeout = 10
"""
    blocks = kimi_hooks._hook_blocks(text)
    assert len(blocks) == 1
    assert blocks[0].fields["event"] == "Stop"
    assert blocks[0].fields["command"].endswith("daimon-kimi-stop.py")
    assert kimi_hooks._is_ours(blocks[0])


def test_a_command_naming_no_daimon_script_is_not_ours():
    text = """\
[[hooks]]
event = "Stop"
matcher = ".*"
command = "python3 /x/daimon-ish-but-not-ours.py"
timeout = 10
"""
    assert not kimi_hooks._is_ours(kimi_hooks._hook_blocks(text)[0])


def test_an_unreadable_hooks_entry_refuses_rather_than_clobbers(tmp_path):
    """The case that matters: a `[[hooks]]` entry holding a line this parser
    cannot read. It cannot tell where that block ends or whether daimon owns
    it, so removing or replacing it would be a guess, and the file it would be
    guessing inside holds the person's provider credentials. Refusing leaves
    them with a working host and a message."""
    home = _home(tmp_path)
    path = _write_config(home, BASE_CONFIG + """
[[hooks]]
event = "Stop"
command = [ "python3", "/x/y.py" ]
""")
    before = path.read_text(encoding="utf-8")
    with pytest.raises(kimi_hooks.ConfigError):
        _install(home)
    assert path.read_text(encoding="utf-8") == before


def test_a_file_that_is_not_toml_at_all_is_still_appended_to(tmp_path):
    """The deliberate limit of the refusal above, stated so it is a decision
    rather than an oversight. This module is not a TOML validator, and it does
    not need to be: a file the HOST cannot parse is already not loading, the
    append preserves every existing byte, and once the person fixes their typo
    their hooks are there. Refusing here would block a repair, not protect
    anything."""
    home = _home(tmp_path)
    broken = "[[hooks]\nevent = broken\n"
    path = _write_config(home, broken)
    _install(home)
    assert path.read_text(encoding="utf-8").startswith(broken)


@pytest.mark.skipif(sys.version_info < (3, 11), reason="tomllib is 3.11+")
def test_what_the_installer_writes_is_valid_toml(tmp_path):
    """The kernel floor is 3.10, so the installer cannot depend on `tomllib`
    and hand-rolls its block parser. The TEST is free to use it, and this is
    the assertion that the hand-rolled writer produces something the real
    parser accepts."""
    import tomllib

    home = _home(tmp_path)
    path = _write_config(home, BASE_CONFIG)
    _install(home)
    parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    assert parsed["services"]["moonshot"]["api_key"] == "REDACTED"
    assert len(parsed["hooks"]) == 3
    for entry in parsed["hooks"]:
        assert set(entry) == {"event", "matcher", "command", "timeout"}
        assert isinstance(entry["timeout"], int)


# ---- registration status, the audit `daimon hooks status` reads ----

def test_registration_status_reports_the_three_states(tmp_path):
    home = _home(tmp_path)
    _write_config(home, BASE_CONFIG)
    assert kimi_hooks.registration_status(home, env={}) == "UNREGISTERED"
    _install(home)
    assert kimi_hooks.registration_status(home, env={}) == "REGISTERED"
    kimi_hooks.remove(home, env={})
    assert kimi_hooks.registration_status(home, env={}) == "UNREGISTERED"


def test_a_partial_registration_is_reported_as_partial(tmp_path):
    """The shape a half-finished hand edit leaves behind. Reporting it as
    REGISTERED would tell someone their sessions are being captured when one
    of the two capture events is gone."""
    home = _home(tmp_path)
    path = _write_config(home, BASE_CONFIG)
    _install(home)
    text = path.read_text(encoding="utf-8")
    blocks = [b for b in kimi_hooks._hook_blocks(text)
              if b.fields["event"] == "Stop"]
    lines = text.splitlines(keepends=True)
    del lines[blocks[0].start:blocks[0].end]
    path.write_text("".join(lines), encoding="utf-8")
    assert kimi_hooks.registration_status(home, env={}) == "PARTIAL"


def test_an_unreadable_config_reports_unregistered_not_a_crash(tmp_path):
    home = _home(tmp_path)
    _write_config(home, "[[hooks]\nbroken")
    assert kimi_hooks.registration_status(home, env={}) == "UNREGISTERED"


# A `[[hooks]]` entry daimon's locator cannot read: the line inside the block
# is neither a comment nor `key = value`. `_hook_blocks` raises ConfigError on
# it, which is the case every verb below has to survive without writing.
BROKEN_CONFIG = BASE_CONFIG + "\n[[hooks]]\nthis line is not an assignment\n"


def test_a_config_the_locator_cannot_read_reports_unregistered(tmp_path):
    """Distinct from a config that merely holds no `[[hooks]]`: this one makes
    the locator RAISE, and status has to swallow that into UNREGISTERED the
    same way it swallows an unreadable file."""
    home = _home(tmp_path)
    _write_config(home, BROKEN_CONFIG)
    with pytest.raises(kimi_hooks.ConfigError):
        kimi_hooks._hook_blocks(BROKEN_CONFIG)
    assert kimi_hooks.registration_status(home, env={}) == "UNREGISTERED"


# ---- wiring into the shipped CLI ----

def _cli_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("KIMI_CODE_HOME", raising=False)
    (tmp_path / ".kimi-code").mkdir(parents=True, exist_ok=True)
    return tmp_path


def test_cli_install_kimi_registers_and_reports(tmp_path, monkeypatch, capsys):
    from daimon_briefing import cli

    home = _cli_home(tmp_path, monkeypatch)
    assert cli.main(["hooks", "install", "kimi"]) == 0
    assert kimi_hooks.registration_status(home, env={}) == "REGISTERED"
    out = capsys.readouterr().out
    assert "registered daimon-kimi-user-prompt-submit.py" in out
    assert "Start a NEW session" in out


def test_cli_install_kimi_refuses_a_config_it_cannot_read(tmp_path, monkeypatch,
                                                         capsys):
    """The one place a traceback would read as "daimon broke my config": the
    verb reports the file by name and exit 1, and writes nothing, not even a
    backup, because there was nothing safe to write."""
    from daimon_briefing import cli

    home = _cli_home(tmp_path, monkeypatch)
    path = _write_config(home, BROKEN_CONFIG)
    before = path.read_bytes()
    assert cli.main(["hooks", "install", "kimi"]) == 1
    err = capsys.readouterr().err
    assert "could not be read safely, so nothing was written" in err
    assert str(path) in err
    assert path.read_bytes() == before
    assert not list(path.parent.glob("config.toml.daimon-backup-*"))


def test_cli_remove_kimi_unregisters_and_leaves_the_scripts(tmp_path, monkeypatch,
                                                            capsys):
    from daimon_briefing import cli

    home = _cli_home(tmp_path, monkeypatch)
    assert cli.main(["hooks", "install", "kimi"]) == 0
    capsys.readouterr()
    assert cli.main(["hooks", "remove", "kimi"]) == 0
    assert "removed 3 daimon entr" in capsys.readouterr().out
    assert kimi_hooks.registration_status(home, env={}) == "UNREGISTERED"
    # The hook scripts (and the shared lib) stay, inert once unregistered,
    # and deleting them would break another registration pointing at the
    # same files. #1045: the MCP wrapper is different. It is what the
    # mcpServers.daimon table pointed at, and is removed below.
    for name in kimi_hooks.FILES:
        if name == kimi_hooks.MCP_SCRIPT:
            continue
        assert (kimi_hooks.hooks_dir(home, env={}) / name).exists()
    assert not (kimi_hooks.hooks_dir(home, env={})
               / kimi_hooks.MCP_SCRIPT).exists()


def test_cli_remove_kimi_refuses_a_config_it_cannot_read(tmp_path, monkeypatch,
                                                        capsys):
    from daimon_briefing import cli

    home = _cli_home(tmp_path, monkeypatch)
    path = _write_config(home, BROKEN_CONFIG)
    before = path.read_bytes()
    assert cli.main(["hooks", "remove", "kimi"]) == 1
    assert "could not be read safely" in capsys.readouterr().err
    assert path.read_bytes() == before


def test_cli_remove_refuses_a_host_daimon_did_not_register(tmp_path, monkeypatch,
                                                          capsys):
    """Windsurf's hooks registration is a pasted snippet daimon never wrote,
    so it stays unremovable through this verb, and the error names what IS,
    so the person does not go looking for a flag. (#1036 parity: codex moved
    OFF this list — it is now removable for its MCP registration, though its
    hooks.json entries still are not; see test_codex_mcp.py.)"""
    from daimon_briefing import cli

    _cli_home(tmp_path, monkeypatch)
    assert cli.main(["hooks", "remove", "windsurf"]) == 2
    err = capsys.readouterr().err
    assert "does not own the hook registration for 'windsurf'" in err
    assert "Removable: antigravity, codex, kimi" in err


def test_cli_remove_names_an_unknown_host(tmp_path, monkeypatch, capsys):
    from daimon_briefing import cli

    _cli_home(tmp_path, monkeypatch)
    assert cli.main(["hooks", "remove", "nosuchhost"]) == 2
    err = capsys.readouterr().err
    assert "unknown host 'nosuchhost'" in err
    assert "kimi" in err



def test_kimi_is_a_known_hooks_host():
    from daimon_briefing import cli

    spec = cli._HOOK_HOSTS.get("kimi")
    assert spec is not None, "`daimon hooks install kimi` has no host entry"
    assert spec["register"] == "kimi"
    assert set(spec["files"]) == set(kimi_hooks.FILES), (
        "the status audit walks `files`; a file the install writes and this "
        "list omits goes stale invisibly")
    assert set(spec["events"]) == {"UserPromptSubmit", "SessionEnd", "Stop"}


def test_the_status_audit_looks_inside_the_kimi_config_directory(tmp_path):
    from daimon_briefing import cli

    home = _home(tmp_path)
    spec = cli._HOOK_HOSTS["kimi"]
    assert cli._host_install_dir(spec, home) == home / ".kimi-code" / "hooks"


def test_the_ledger_can_attribute_both_new_capture_tags():
    """A host adapter whose spawn lines the ledger cannot parse is invisible to
    `daimon status`, to hung detection, and to `heal`."""
    from daimon_briefing import ledger

    ts = "2026-09-09T17:05:49Z"
    for tag in ("kimi-session-end", "kimi-stop"):
        line = f"{ts} {tag}: spawned serialize for session_abc (transcript: /t.jsonl)"
        assert ledger._SPAWN_RE.match(line), f"{tag} spawns are invisible"
        assert ledger._SPAWN_RE.match(line).group(2) == "session_abc"
        assert ledger._STATS_HOST_RE.match(line).group(1) == tag


def test_the_new_scripts_are_in_the_sync_manifest():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "sync_hooks_kimi", REPO / "scripts" / "sync_hooks.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sources = {src for src, _dst in mod.SYNC_PAIRS}
    for script in (h.script for h in kimi_hooks.HOOKS):
        assert f"hook/{script}" in sources, (
            f"{script} is hand-copied outside SYNC_PAIRS and drifts silently")


def test_no_check_profile_ships_for_kimi_yet():
    """Deliberate, and asserted so it cannot be added by reflex. Kimi's deny
    channel (exit 2, and the JSON permission decision) has never been seen to
    block a command on a live session. A profile would put `enforce` in the
    ladder for an enforcement daimon has not watched land."""
    from daimon_briefing import checks_host

    assert "kimi" not in checks_host.PROFILES


# ---- the agent skill (`daimon skill install kimi`) ----

def test_kimi_is_a_known_skill_host(tmp_path):
    """Kimi's skill contract is Claude's, measured against 0.42.0: a directory
    form `<scope>/skills/<name>/SKILL.md` with `name` and `description`
    frontmatter, scanned from `~/.kimi-code/skills/` and the project's
    `.kimi-code/skills/`, with a LISTING injected at session start and the
    body loaded only on invocation. So it takes the `owned`/`full` shape, not
    the always-injected compact block the rules-file hosts need."""
    from daimon_briefing.hosts import skill_targets

    spec = skill_targets.HOSTS.get("kimi")
    assert spec is not None
    for scope in ("global", "project"):
        row = spec[scope]
        assert row is not None
        assert tuple(row[:3]) == (".kimi-code/skills/daimon/SKILL.md", "owned",
                                  "full")
        assert row.skills_root == ".kimi-code/skills"


def test_installing_the_skill_for_kimi_writes_a_usable_skill_file(tmp_path):
    from daimon_briefing.hosts import skill_install

    skill_install.install("kimi", project=False, home=tmp_path, cwd=tmp_path)
    path = tmp_path / ".kimi-code" / "skills" / "daimon" / "SKILL.md"
    text = path.read_text(encoding="utf-8")
    # The host requires both frontmatter fields in directory form, and skips a
    # skill whose `name` does not match its directory.
    assert text.startswith("---")
    assert "name: daimon" in text
    assert "description:" in text


# ---- #1036 parity: the read-only MCP server registration -------------------
#
# Kimi's MCP config is a SEPARATE file from config.toml: ~/.kimi-code/mcp.json
# (or $KIMI_CODE_HOME/mcp.json), plain JSON, shape {"mcpServers": {name: {...}}}
# — confirmed live against a real installed Kimi Code (0.4x) on this machine:
# its own ~/.kimi-code/mcp.json already carries a working "obsidian" entry in
# exactly this shape. This repo's docs previously claimed a project-root
# .mcp.json in "the same format Claude Code uses" — the shape claim held, the
# PATH claim did not, and this is the correction.


def test_install_mcp_writes_the_wrapper_and_registers_the_server(tmp_path):
    home = _home(tmp_path)
    lines = kimi_hooks.install_mcp(PKG_HOOKS, home, env={})
    wrapper = kimi_hooks.hooks_dir(home, env={}) / "daimon-mcp-serve.py"
    assert wrapper.is_file()
    data = json.loads(kimi_hooks.mcp_config_path(home, env={})
                      .read_text(encoding="utf-8"))
    assert data["mcpServers"]["daimon"]["command"] == "python3"
    assert data["mcpServers"]["daimon"]["args"] == [str(wrapper)]
    assert any("registered" in ln for ln in lines)


def test_install_mcp_preserves_other_servers(tmp_path):
    home = _home(tmp_path)
    mcp_path = home / ".kimi-code" / "mcp.json"
    mcp_path.write_text(json.dumps({
        "mcpServers": {"obsidian": {"url": "http://127.0.0.1:27123/mcp/"}}}),
        encoding="utf-8")
    kimi_hooks.install_mcp(PKG_HOOKS, home, env={})
    data = json.loads(mcp_path.read_text(encoding="utf-8"))
    assert data["mcpServers"]["obsidian"]["url"] == "http://127.0.0.1:27123/mcp/"
    assert "daimon" in data["mcpServers"]


def test_install_mcp_is_idempotent(tmp_path):
    home = _home(tmp_path)
    kimi_hooks.install_mcp(PKG_HOOKS, home, env={})
    mcp_path = home / ".kimi-code" / "mcp.json"
    first = mcp_path.read_text(encoding="utf-8")
    lines = kimi_hooks.install_mcp(PKG_HOOKS, home, env={})
    assert mcp_path.read_text(encoding="utf-8") == first
    assert any("already registered" in ln for ln in lines)


def test_mcp_registered_reports_state(tmp_path):
    home = _home(tmp_path)
    assert kimi_hooks.mcp_registered(home, env={}) is False
    kimi_hooks.install_mcp(PKG_HOOKS, home, env={})
    assert kimi_hooks.mcp_registered(home, env={}) is True


def test_remove_mcp_deletes_only_the_daimon_entry(tmp_path):
    home = _home(tmp_path)
    mcp_path = home / ".kimi-code" / "mcp.json"
    mcp_path.write_text(json.dumps({
        "mcpServers": {"obsidian": {"url": "http://127.0.0.1:27123/mcp/"}}}),
        encoding="utf-8")
    kimi_hooks.install_mcp(PKG_HOOKS, home, env={})
    lines = kimi_hooks.remove_mcp(home, env={})
    data = json.loads(mcp_path.read_text(encoding="utf-8"))
    assert "daimon" not in data["mcpServers"]
    assert "obsidian" in data["mcpServers"]
    assert any("removed" in ln for ln in lines)


def test_remove_mcp_without_a_config_file_is_not_an_error(tmp_path):
    home = _home(tmp_path)
    lines = kimi_hooks.remove_mcp(home, env={})
    assert any("does not exist" in ln for ln in lines)


def test_install_mcp_refuses_a_config_it_cannot_read(tmp_path):
    home = _home(tmp_path)
    mcp_path = home / ".kimi-code" / "mcp.json"
    mcp_path.write_text("{not json", encoding="utf-8")
    with pytest.raises(kimi_hooks.ConfigError):
        kimi_hooks.install_mcp(PKG_HOOKS, home, env={})
    assert mcp_path.read_text(encoding="utf-8") == "{not json"


def test_install_registers_mcp_and_flags_the_prompt_hook(tmp_path):
    # The prompt-submit hook is the only recall-hint surface on this host, so
    # once install() has also registered the MCP server, its own rendered
    # command carries --mcp-tool; the other two hooks never do.
    home = _home(tmp_path)
    _write_config(home, BASE_CONFIG)
    _install(home)
    assert kimi_hooks.mcp_registered(home, env={}) is True
    blocks = kimi_hooks._hook_blocks(
        kimi_hooks.config_path(home, env={}).read_text(encoding="utf-8"))
    by_event = {b.fields["event"]: b.fields["command"] for b in blocks}
    assert by_event["UserPromptSubmit"].endswith("--mcp-tool")
    assert "--mcp-tool" not in by_event["SessionEnd"]
    assert "--mcp-tool" not in by_event["Stop"]


def test_cli_install_kimi_also_registers_mcp(tmp_path, monkeypatch):
    from daimon_briefing import cli

    home = _cli_home(tmp_path, monkeypatch)
    assert cli.main(["hooks", "install", "kimi"]) == 0
    assert kimi_hooks.mcp_registered(home, env={}) is True


def test_install_mcp_treats_a_blank_mcp_json_as_empty(tmp_path):
    home = _home(tmp_path)
    (home / ".kimi-code" / "mcp.json").write_text("   \n", encoding="utf-8")
    kimi_hooks.install_mcp(PKG_HOOKS, home, env={})
    assert kimi_hooks.mcp_registered(home, env={}) is True


def test_install_mcp_refuses_a_json_array_at_the_top_level(tmp_path):
    home = _home(tmp_path)
    (home / ".kimi-code" / "mcp.json").write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(kimi_hooks.ConfigError):
        kimi_hooks.install_mcp(PKG_HOOKS, home, env={})


def test_install_mcp_wraps_an_os_error_reading_mcp_json_as_config_error(tmp_path):
    home = _home(tmp_path)
    # A directory where the installer expects a file: read_text raises
    # IsADirectoryError, an OSError subclass.
    (home / ".kimi-code" / "mcp.json").mkdir()
    with pytest.raises(kimi_hooks.ConfigError):
        kimi_hooks.install_mcp(PKG_HOOKS, home, env={})


def test_mcp_registered_is_false_on_a_corrupt_mcp_json(tmp_path):
    home = _home(tmp_path)
    (home / ".kimi-code" / "mcp.json").write_text("{not json", encoding="utf-8")
    assert kimi_hooks.mcp_registered(home, env={}) is False


def test_remove_mcp_when_the_file_exists_but_has_no_daimon_entry(tmp_path):
    home = _home(tmp_path)
    (home / ".kimi-code" / "mcp.json").write_text(json.dumps({
        "mcpServers": {"obsidian": {"url": "http://127.0.0.1:27123/mcp/"}}}),
        encoding="utf-8")
    lines = kimi_hooks.remove_mcp(home, env={})
    assert any("no daimon entry found" in ln for ln in lines)


def test_cli_remove_kimi_also_removes_mcp(tmp_path, monkeypatch):
    from daimon_briefing import cli

    home = _cli_home(tmp_path, monkeypatch)
    assert cli.main(["hooks", "install", "kimi"]) == 0
    assert cli.main(["hooks", "remove", "kimi"]) == 0
    assert kimi_hooks.mcp_registered(home, env={}) is False
    # #1045: and the wrapper the table pointed at is gone too.
    assert not (kimi_hooks.hooks_dir(home, env={})
               / kimi_hooks.MCP_SCRIPT).exists()


def test_remove_mcp_also_deletes_the_installed_wrapper(tmp_path):
    home = _home(tmp_path)
    kimi_hooks.install_mcp(PKG_HOOKS, home, env={})
    wrapper = kimi_hooks.hooks_dir(home, env={}) / kimi_hooks.MCP_SCRIPT
    assert wrapper.is_file()
    lines = kimi_hooks.remove_mcp(home, env={})
    assert not wrapper.exists()
    assert any("removed" in ln and kimi_hooks.MCP_SCRIPT in ln for ln in lines)
