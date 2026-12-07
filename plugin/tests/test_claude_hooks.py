"""Subprocess-level tests for the standalone Claude Code hook scripts in hook/.

The scripts are not importable modules (dashed names, standalone); they are
exercised the way Claude Code runs them: payload JSON on stdin, controlled env.
The brief hook shells out to the REAL installed `daimon` CLI from this
repo's venv (the venv bin dir is prepended to PATH), so these are end-to-end:
hook -> CLI -> store, against a tmp DAIMON_CHECKPOINT_DIR.
"""

import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

from daimon_briefing import refutations, store
from tests.conftest import FIXTURES
from daimon_briefing.surfaces import Writer

HOOK_DIR = Path(__file__).parents[2] / "hook"
BRIEF_HOOK = HOOK_DIR / "daimon-session-brief.py"
END_HOOK = HOOK_DIR / "daimon-session-end.py"
MANAGER = HOOK_DIR / "daimon-hooks.py"
LIB_NAME = "_daimon_hook_lib.py"
VENV_BIN = Path(sys.executable).parent  # holds the `daimon` console script

# Direct import of the (non-hyphenated) shared lib for unit-level sweep tests
# (#185) — same technique test_windsurf_hooks.py uses for its hyphenated
# sibling: the subprocess-level tests below exercise the real JSON-in/exit-0
# contract, this covers sweep_orphans' internal branches without spawning a
# real child process for every case.
if str(HOOK_DIR) not in sys.path:
    sys.path.insert(0, str(HOOK_DIR))
import _daimon_hook_lib as lib  # noqa: E402


def _manager(tmp_path, *args) -> subprocess.CompletedProcess:
    env = {
        **os.environ,
        "PATH": f"{VENV_BIN}{os.pathsep}{os.environ.get('PATH', '')}",
        "HOME": str(tmp_path),
    }
    return subprocess.run(
        [sys.executable, str(MANAGER), *args],
        input="", capture_output=True, text=True, env=env, timeout=30,
    )


def _copy_without_lib(script: Path, tmp_path) -> Path:
    """Copy a hook into a lib-less dir — the stale/partial-install shape where
    _daimon_hook_lib.py never landed. The same-dir import then fails."""
    stray = tmp_path / "stray"
    stray.mkdir(exist_ok=True)
    dst = stray / script.name
    dst.write_text(script.read_text(encoding="utf-8"), encoding="utf-8")
    # The resolver that tells the fallback breadcrumb where the daimon home
    # is (#1495) is a separate file: "no library" means no library, and the
    # breadcrumb still has somewhere to go.
    (stray / "daimon_home.py").write_bytes(
        (script.parent / "daimon_home.py").read_bytes())
    return dst


def _run(script: Path, payload, tmp_path, extra_env=None,
         argv=()) -> subprocess.CompletedProcess:
    env = {
        **os.environ,
        "PATH": f"{VENV_BIN}{os.pathsep}{os.environ.get('PATH', '')}",
        "HOME": str(tmp_path),  # keep logs/CLI-fallback out of the real home
    }
    if extra_env:
        env.update(extra_env)
    stdin = json.dumps(payload) if isinstance(payload, dict) else (payload or "")
    return subprocess.run(
        [sys.executable, str(script), *argv],
        input=stdin,
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


# ---- daimon-session-brief.py ----


def test_brief_hook_uses_project_checkpoint(tmp_checkpoint_dir, sample_checkpoint, tmp_path):
    cwd = "/Users/x/projA"
    mine = json.loads(json.dumps(sample_checkpoint))
    mine["session_id"] = "S-mine"
    store.write_checkpoint("S-mine", mine, project_dir=cwd, writer=Writer.HUMAN)
    # A later session in ANOTHER project takes over the global latest.
    store.write_checkpoint("S-other", {**sample_checkpoint, "session_id": "S-other"}, writer=Writer.HUMAN)

    proc = _run(BRIEF_HOOK, {"cwd": cwd, "session_id": "S-new"}, tmp_path)
    assert proc.returncode == 0
    assert "checkpoint: S-mine" in proc.stdout
    assert "global fallback" not in proc.stdout


def test_brief_hook_forwards_its_own_host_so_an_enforce_ruling_renders_compact(
        tmp_checkpoint_dir, sample_checkpoint, tmp_path):
    """#1089: `daimon brief` only renders a code-enforced ruling compact when
    it knows which host is asking (`config.capture_host()`). This hook is
    Claude Code's own — same claim `daimon-session-end.py` already makes for
    capture (`project_env(cwd, "claude-code")`) — so its `daimon brief`
    subprocess must carry the identical host tag, not just the cwd."""
    cwd = "/Users/x/projA"
    store.write_checkpoint("S-mine", {**sample_checkpoint, "session_id": "S-mine"},
                          project_dir=cwd, writer=Writer.HUMAN)
    ruling_id = refutations.assert_ruling(
        subject="a public post rule", verdict="the rule for a public post rule",
        scope="publishing", evidence=["issue:1089"], channel="cli-tty",
        ratified=True,
        check={"match": "gh pr create", "body": "#!/bin/sh\nexit 0\n",
              "intent": "enforce"},
        project_dir=cwd)
    proc = _run(BRIEF_HOOK, {"cwd": cwd, "session_id": "S-new"}, tmp_path)
    assert proc.returncode == 0
    assert f"§ enforced: a public post rule (daimon ruling show {ruling_id})" \
        in proc.stdout
    assert "the rule for a public post rule" not in proc.stdout


def test_brief_hook_age_from_created_not_mtime(tmp_checkpoint_dir, sample_checkpoint, tmp_path):
    # #93: age comes from the written `created` stamp, not file mtime — rotation
    # rewrites prev pointers, moving mtime to rotation time. created ~2h ago while
    # the freshly written latest.json has mtime = now.
    old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 2 * 3600))
    ck = {**sample_checkpoint, "session_id": "S-old", "created": old}
    store.write_checkpoint("S-old", ck, project_dir="/p/A", writer=Writer.HUMAN)
    proc = _run(BRIEF_HOOK, {"cwd": "/p/A", "session_id": "S-new"}, tmp_path)
    assert proc.returncode == 0
    assert "checkpoint: S-old" in proc.stdout
    assert "written 2.0h ago" in proc.stdout


def test_brief_hook_labels_global_fallback(tmp_checkpoint_dir, sample_checkpoint, tmp_path):
    # Project is known but has no checkpoint of its own; the operator opted in
    # to the global pointer -> global, visibly labeled by the CLI (#1223).
    store.write_checkpoint("S-global", {**sample_checkpoint, "session_id": "S-global"}, writer=Writer.HUMAN)
    proc = _run(BRIEF_HOOK, {"cwd": "/p/never-seen", "session_id": "S-new"}, tmp_path,
                extra_env={"DAIMON_BRIEF_GLOBAL_FALLBACK": "1"})
    assert proc.returncode == 0
    assert "checkpoint: S-global" in proc.stdout
    assert "global fallback" in proc.stdout


def test_brief_hook_no_cwd_does_not_pick_the_global_pointer(tmp_checkpoint_dir, sample_checkpoint, tmp_path):
    # #1223: the hook decides nothing; the CLI resolves the project and a
    # project with no checkpoint of its own is not handed another one.
    store.write_checkpoint("S-global", {**sample_checkpoint, "session_id": "S-global"}, writer=Writer.HUMAN)
    proc = _run(BRIEF_HOOK, {"session_id": "S-new"}, tmp_path)
    assert proc.returncode == 0
    assert "checkpoint: S-global" not in proc.stdout
    assert "global fallback" not in proc.stdout


def test_brief_hook_says_only_the_unbound_notice_when_no_checkpoint_anywhere(
        tmp_checkpoint_dir, tmp_path):
    """A folder no bucket is bound to has nothing to brief and one thing to
    say: the notice, never the CLI's own "No checkpoint yet" pointer. Silent
    again under tenant scope and SEALED (tests/test_hook_brief_text.py)."""
    from daimon_briefing import identity, marks
    proc = _run(BRIEF_HOOK, {"cwd": "/p/never-seen"}, tmp_path)
    assert proc.returncode == 0
    assert proc.stdout.strip() == marks.warning(identity.UNBOUND_NOTICE)


def test_brief_hook_hints_install_when_cli_missing(tmp_checkpoint_dir, tmp_path):
    # Plugin-install onboarding (#91): the plugin ships the hooks but not the
    # binary, so the very first session can run with no `daimon` anywhere.
    # The hook must exit 0 with a one-line install hint — not silence (user
    # thinks daimon is broken) and not a stack trace.
    empty_bin = tmp_path / "emptybin"
    empty_bin.mkdir()
    proc = _run(
        BRIEF_HOOK,
        {"cwd": "/Users/x/projA", "session_id": "S-new"},
        tmp_path,
        extra_env={"PATH": str(empty_bin)},
    )
    assert proc.returncode == 0
    assert "uv tool install" in proc.stdout
    assert len(proc.stdout.strip().splitlines()) == 1


def test_brief_hook_fail_open_on_garbage_stdin(tmp_checkpoint_dir, sample_checkpoint, tmp_path):
    store.write_checkpoint("S-global", {**sample_checkpoint, "session_id": "S-global"}, writer=Writer.HUMAN)
    proc = _run(BRIEF_HOOK, "{not json!", tmp_path)
    assert proc.returncode == 0
    assert "checkpoint: S-global" not in proc.stdout  # degraded, never to another project


def _fake_cli_recording(tmp_path) -> tuple[Path, Path]:
    """A fake `daimon` that appends each invocation's first arg, so a
    test can observe the SessionStart hook spawning `heal` (#26)."""
    fake_bin = tmp_path / "fakebin"
    fake_bin.mkdir()
    capture = tmp_path / "invocations.txt"
    script = fake_bin / "daimon"
    script.write_text(f"#!/bin/sh\nprintf 'invoked %s\\n' \"$1\" >> \"{capture}\"\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return fake_bin, capture


def test_brief_hook_spawns_heal_detached(tmp_path, tmp_checkpoint_dir):
    # #26: SessionStart opportunistically fires `daimon heal` detached.
    fake_bin, capture = _fake_cli_recording(tmp_path)
    proc = _run(
        BRIEF_HOOK,
        {"cwd": "/Users/x/projA", "session_id": "S-new"},
        tmp_path,
        extra_env={"PATH": str(fake_bin)},
    )
    assert proc.returncode == 0
    content = _wait_for_text(capture, "invoked heal")
    assert "invoked heal" in content


def test_brief_hook_resolves_deprecated_alias(tmp_path, tmp_checkpoint_dir):
    # Deprecated-alias transition: only `daimon-briefing` is on PATH (no `daimon`).
    # The hook must still resolve and spawn it (preferred-then-fallback resolution).
    fake_bin = tmp_path / "fakebin"
    fake_bin.mkdir()
    capture = tmp_path / "invocations.txt"
    script = fake_bin / "daimon-briefing"
    script.write_text(f"#!/bin/sh\nprintf 'invoked %s\\n' \"$1\" >> \"{capture}\"\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    proc = _run(
        BRIEF_HOOK,
        {"cwd": "/Users/x/projA", "session_id": "S-new"},
        tmp_path,
        extra_env={"PATH": str(fake_bin)},
    )
    assert proc.returncode == 0
    content = _wait_for_text(capture, "invoked heal")
    assert "invoked heal" in content


def _fake_team_dir(tmp_path) -> Path:
    """A team dir holding one sidecar-shaped entry (a subdir with .git) — the
    cheap remote-presence marker the hook gates the sync spawn on. No real git
    needed: the hook never runs git itself."""
    team = tmp_path / "team"
    (team / "github-com-org-mem" / ".git").mkdir(parents=True)
    return team


def test_brief_hook_spawns_team_sync_when_remote_present(tmp_path, tmp_checkpoint_dir):
    # #113: SessionStart opportunistically fires `daimon team sync` detached,
    # but ONLY when the team dir holds a real remote clone.
    fake_bin, capture = _fake_cli_recording(tmp_path)
    proc = _run(
        BRIEF_HOOK,
        {"cwd": "/Users/x/projA", "session_id": "S-new"},
        tmp_path,
        extra_env={"PATH": str(fake_bin),
                   "DAIMON_TEAM_DIR": str(_fake_team_dir(tmp_path))},
    )
    assert proc.returncode == 0
    content = _wait_for_text(capture, "invoked team")
    assert "invoked team" in content
    assert "invoked heal" in content  # heal still fires — sync is additive


def test_brief_hook_no_team_sync_without_remote(tmp_path, tmp_checkpoint_dir):
    # Team feature unused (no sidecar clone) -> no spawn, zero overhead.
    fake_bin, capture = _fake_cli_recording(tmp_path)
    empty_team = tmp_path / "team"
    (empty_team / "local").mkdir(parents=True)  # Phase 1 local mirror only
    proc = _run(
        BRIEF_HOOK,
        {"cwd": "/Users/x/projA", "session_id": "S-new"},
        tmp_path,
        extra_env={"PATH": str(fake_bin), "DAIMON_TEAM_DIR": str(empty_team)},
    )
    assert proc.returncode == 0
    _wait_for_text(capture, "invoked heal")  # hook ran to completion
    time.sleep(0.3)  # give a (wrongly) spawned sync a chance to record
    assert "invoked team" not in capture.read_text()


def test_brief_hook_disable_suppresses_heal(tmp_path, tmp_checkpoint_dir):
    fake_bin, capture = _fake_cli_recording(tmp_path)
    proc = _run(
        BRIEF_HOOK,
        {"cwd": "/Users/x/projA"},
        tmp_path,
        extra_env={"PATH": str(fake_bin), "DAIMON_DISABLE": "1"},
    )
    assert proc.returncode == 0
    time.sleep(0.3)  # give any (wrongly) spawned child a chance to record
    assert not capture.exists()


def _fake_cli_argv_recording(tmp_path) -> tuple[Path, Path]:
    """A fake `daimon` that appends each invocation's full argv to a capture
    file (one line per call) and prints a briefing body — lets a test observe
    exactly which flags `_emit_briefing` passed and how many times it retried."""
    fake_bin = tmp_path / "fakebin"
    fake_bin.mkdir()
    capture = tmp_path / "argv.txt"
    script = fake_bin / "daimon"
    script.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{capture}"\n'
        "echo briefing-body\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return fake_bin, capture


def test_brief_hook_passes_auto_flag(tmp_path, tmp_checkpoint_dir, sample_checkpoint):
    # #100: `daimon brief --auto` (Task 1) is only useful if the hook sends it.
    store.write_checkpoint("S-global", {**sample_checkpoint, "session_id": "S-global"}, writer=Writer.HUMAN)
    fake_bin, capture = _fake_cli_argv_recording(tmp_path)
    proc = _run(
        BRIEF_HOOK,
        {"cwd": "/Users/x/projA", "session_id": "S-new"},
        tmp_path,
        extra_env={"PATH": str(fake_bin)},
    )
    assert proc.returncode == 0
    recorded = capture.read_text()
    assert "--auto" in recorded


def _fake_cli_preflag(tmp_path) -> tuple[Path, Path]:
    """A fake `daimon` shaped like a CLI installed before the --auto flag
    shipped: the plugin (and this hook) update independently of the CLI via
    uv/pip, so a newer hook meeting an older CLI on PATH is a real field
    scenario. It rejects --auto with argparse's exit code 2 but briefs fine
    without it. Records each invocation to let a test count the retry."""
    fake_bin = tmp_path / "fakebin"
    fake_bin.mkdir()
    capture = tmp_path / "argv.txt"
    script = fake_bin / "daimon"
    script.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{capture}"\n'
        'case "$*" in *--auto*) exit 2;; esac\n'
        "echo briefing-body\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return fake_bin, capture


def test_brief_hook_retries_without_auto_on_preflag_cli(tmp_path, tmp_checkpoint_dir, sample_checkpoint):
    # #100: exit 2 (argparse rejection) from a pre-flag CLI must degrade to a
    # plain retry, never a lost briefing.
    store.write_checkpoint("S-global", {**sample_checkpoint, "session_id": "S-global"}, writer=Writer.HUMAN)
    fake_bin, capture = _fake_cli_preflag(tmp_path)
    proc = _run(
        BRIEF_HOOK,
        {"cwd": "/Users/x/projA", "session_id": "S-new"},
        tmp_path,
        extra_env={"PATH": str(fake_bin)},
    )
    assert proc.returncode == 0
    assert "briefing-body" in proc.stdout  # briefing survived the mismatch

    # Filter to `brief` invocations only: main() also opportunistically spawns
    # `daimon heal` detached against this same fake CLI, and that line must not
    # be mistaken for the retry.
    brief_calls = [
        line for line in capture.read_text().splitlines()
        if line.split()[:1] == ["brief"]
    ]
    # --auto --label first, then --auto alone, then plain (#1223)
    assert len(brief_calls) == 3
    assert "--auto" in brief_calls[0] and "--label" in brief_calls[0]
    assert "--auto" in brief_calls[1] and "--label" not in brief_calls[1]
    assert "--auto" not in brief_calls[2]


# ---- daimon-session-end.py ----


def _fake_cli(tmp_path) -> tuple[Path, Path]:
    """A fake `daimon` that records its env + args, so the detached
    child spawn can be observed (same capture idiom as the serialize.log smoke)."""
    fake_bin = tmp_path / "fakebin"
    fake_bin.mkdir()
    capture = tmp_path / "capture.txt"
    script = fake_bin / "daimon"
    script.write_text(
        "#!/bin/sh\n"
        f'printf "DAIMON_PROJECT_DIR=%s\\nDAIMON_CAPTURE_HOST=%s\\nargs=%s\\n" '
        f'"$DAIMON_PROJECT_DIR" "$DAIMON_CAPTURE_HOST" "$*" > "{capture}"\n'
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return fake_bin, capture


def _wait_for(path: Path, timeout=10.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return path.read_text()
        time.sleep(0.05)
    raise AssertionError(f"capture file never appeared: {path}")


def test_session_end_passes_project_dir_to_child(tmp_path, tmp_checkpoint_dir):
    fake_bin, capture = _fake_cli(tmp_path)
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}\n")
    payload = {
        "session_id": "S-end",
        "transcript_path": str(transcript),
        "cwd": "/Users/x/projA",
        "reason": "exit",
    }
    proc = _run(END_HOOK, payload, tmp_path, extra_env={"PATH": str(fake_bin)})
    assert proc.returncode == 0
    captured = _wait_for(capture)
    assert "DAIMON_PROJECT_DIR=/Users/x/projA" in captured
    assert "DAIMON_CAPTURE_HOST=claude-code" in captured
    assert str(transcript) in captured


def _fake_cli_stdout(tmp_path, sentinel: str) -> Path:
    """A fake `daimon` that prints a sentinel result line to stdout, so
    a test can assert the hook does NOT route child stdout into serialize.log."""
    fake_bin = tmp_path / "fakebin"
    fake_bin.mkdir()
    script = fake_bin / "daimon"
    script.write_text(f"#!/bin/sh\necho '{sentinel} wrote checkpoint: /x (took 1s)'\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return fake_bin


def _wait_for_text(path: Path, needle: str, timeout=10.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists() and needle in path.read_text():
            return path.read_text()
        time.sleep(0.05)
    raise AssertionError(f"{needle!r} never appeared in {path}")


def test_session_end_does_not_route_child_stdout_into_log(tmp_path, tmp_checkpoint_dir):
    # FR #27: the CLI now logs result lines first-class, so the hook must NOT
    # capture the child's stdout into serialize.log (that double-logged results).
    # serialize.log gets only the hook's own spawn line.
    sentinel = "CHILD-STDOUT-SENTINEL"
    fake_bin = _fake_cli_stdout(tmp_path, sentinel)
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}\n")
    payload = {
        "session_id": "S-end",
        "transcript_path": str(transcript),
        "cwd": "/Users/x/projA",
        "reason": "exit",
    }
    proc = _run(END_HOOK, payload, tmp_path, extra_env={"PATH": str(fake_bin)})
    assert proc.returncode == 0
    log = tmp_path / ".daimon" / "logs" / "serialize.log"
    content = _wait_for_text(log, "spawned serialize for S-end")
    # spawn line lands exactly as before; child stdout never reaches the log.
    time.sleep(0.3)  # give the detached child a chance to (not) leak its stdout
    content = log.read_text()
    assert "session-end: spawned serialize for S-end" in content
    assert sentinel not in content


def test_session_end_no_cwd_keeps_project_unset_but_passes_host(
    tmp_path, tmp_checkpoint_dir
):
    fake_bin, capture = _fake_cli(tmp_path)
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}\n")
    payload = {"session_id": "S-end", "transcript_path": str(transcript), "reason": "exit"}
    proc = _run(END_HOOK, payload, tmp_path, extra_env={"PATH": str(fake_bin)})
    assert proc.returncode == 0
    captured = _wait_for(capture)
    assert "DAIMON_PROJECT_DIR=\n" in captured
    assert "DAIMON_CAPTURE_HOST=claude-code" in captured


# ---- daimon-session-end.py: continued-in redirect (#923) ----


def _continued(parent: Path, child: Path) -> None:
    """Write a parent transcript whose LAST line is the host's continuation
    pointer, the shape Claude Code leaves when a session is continued into a
    new session id (the parent keeps the bridge, the child does the work)."""
    parent.write_text(
        '{"type":"user","message":{"role":"user","content":"hi"}}\n'
        '{"type":"cost-state","totalCostUSD":1.0}\n'
        f'{{"type":"continued-in","sessionId":"{parent.stem}",'
        f'"continuedInSessionId":"{child.stem}"}}\n'
    )


def _end_payload(transcript: Path) -> dict:
    return {
        "session_id": transcript.stem,
        "transcript_path": str(transcript),
        "cwd": "/Users/x/projA",
        "reason": "other",
    }


def test_session_end_follows_continued_in_to_the_child(tmp_path, tmp_checkpoint_dir):
    # #923: the host reports the PARENT at SessionEnd; the work is in the child.
    fake_bin, capture = _fake_cli(tmp_path)
    parent = tmp_path / "P-parent.jsonl"
    child = tmp_path / "C-child.jsonl"
    child.write_text('{"type":"user","message":{"role":"user","content":"work"}}\n')
    _continued(parent, child)
    proc = _run(END_HOOK, _end_payload(parent), tmp_path, extra_env={"PATH": str(fake_bin)})
    assert proc.returncode == 0
    captured = _wait_for(capture)
    assert str(child) in captured
    assert str(parent) not in captured
    log = (tmp_path / ".daimon" / "logs" / "serialize.log").read_text()
    # Ledger-shaped spawn line names the CHILD, so status/heal pair its result.
    assert "session-end: spawned serialize for C-child" in log
    assert f"(transcript: {child})" in log
    # And a breadcrumb explains why the payload's session is not the one spawned.
    assert "session-end: continued-in P-parent -> C-child" in log


def test_session_end_keeps_the_parent_when_the_child_is_missing(tmp_path, tmp_checkpoint_dir):
    fake_bin, capture = _fake_cli(tmp_path)
    parent = tmp_path / "P-parent.jsonl"
    child = tmp_path / "C-gone.jsonl"  # never written
    _continued(parent, child)
    proc = _run(END_HOOK, _end_payload(parent), tmp_path, extra_env={"PATH": str(fake_bin)})
    assert proc.returncode == 0
    captured = _wait_for(capture)
    assert str(parent) in captured
    log = (tmp_path / ".daimon" / "logs" / "serialize.log").read_text()
    assert "session-end: spawned serialize for P-parent" in log


def test_session_end_follows_a_continuation_chain_to_its_end(tmp_path, tmp_checkpoint_dir):
    fake_bin, capture = _fake_cli(tmp_path)
    parent = tmp_path / "P-parent.jsonl"
    middle = tmp_path / "M-middle.jsonl"
    leaf = tmp_path / "L-leaf.jsonl"
    leaf.write_text('{"type":"user","message":{"role":"user","content":"work"}}\n')
    _continued(middle, leaf)
    _continued(parent, middle)
    proc = _run(END_HOOK, _end_payload(parent), tmp_path, extra_env={"PATH": str(fake_bin)})
    assert proc.returncode == 0
    captured = _wait_for(capture)
    assert str(leaf) in captured
    assert str(middle) not in captured


def test_session_end_stops_on_a_continuation_cycle(tmp_path, tmp_checkpoint_dir):
    fake_bin, capture = _fake_cli(tmp_path)
    parent = tmp_path / "P-parent.jsonl"
    child = tmp_path / "C-child.jsonl"
    _continued(parent, child)
    _continued(child, parent)  # child points back at the parent
    proc = _run(END_HOOK, _end_payload(parent), tmp_path, extra_env={"PATH": str(fake_bin)})
    assert proc.returncode == 0
    captured = _wait_for(capture)
    # Followed once, then the already-seen parent ends the walk: the child spawns.
    assert str(child) in captured
    assert str(parent) not in captured


# ---- sweep_orphans (#185): session-start catch-up sweep, unit-level ----


def _age(path: Path, seconds: float) -> None:
    past = time.time() - seconds
    os.utime(path, (past, past))


def test_sweep_orphans_spawns_for_uncaptured_transcript(tmp_path, monkeypatch):
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "checkpoints"))
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))  # a spawn also logs a breadcrumb
    transcripts = tmp_path / "proj"
    transcripts.mkdir()
    current = transcripts / "S-new.jsonl"
    current.write_text("{}\n")
    orphan = transcripts / "S-orphan.jsonl"
    orphan.write_text("{}\n")
    _age(orphan, 3600)  # 1h old, no checkpoint anywhere -> orphan

    calls = []
    monkeypatch.setattr(lib, "spawn_serialize", lambda cli, path, env: calls.append(path))
    lib.sweep_orphans("daimon", "/p/A", "S-new", str(current))
    assert calls == [str(orphan)]


def test_sweep_orphans_skips_a_transcript_whose_serialize_is_in_flight(tmp_path, monkeypatch):
    # #545: the sweep classified an IN-FLIGHT serialize as an orphan. Its
    # idempotency argument ("the spawned serialize hits the #185
    # identical-bytes guard and no-ops if the transcript actually WAS
    # captured") compares against an EXISTING checkpoint — an unfinished
    # serialize has not written one yet, so the guard cannot fire. The second
    # run then overwrote the first's checkpoint with a worse one.
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "checkpoints"))
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))
    transcripts = tmp_path / "proj"
    transcripts.mkdir()
    current = transcripts / "S-new.jsonl"
    current.write_text("{}\n")
    orphan = transcripts / "S-orphan.jsonl"
    orphan.write_text("{}\n")
    _age(orphan, 3600)

    beats = tmp_path / "logs" / "heartbeats"
    beats.mkdir(parents=True)
    (beats / "S-orphan").write_text("some-project-slug")  # fresh: serialize live

    calls = []
    monkeypatch.setattr(lib, "spawn_serialize", lambda cli, path, env: calls.append(path))
    lib.sweep_orphans("daimon", "/p/A", "S-new", str(current))
    assert calls == []


def test_sweep_orphans_still_spawns_when_the_heartbeat_is_stale(tmp_path, monkeypatch):
    # A crashed serialize leaves its stamp behind forever. Treating a stale
    # stamp as "in flight" would make the transcript permanently unsweepable —
    # strictly worse than the double-spawn this fixes. Same liveness bar the
    # package uses.
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "checkpoints"))
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))
    transcripts = tmp_path / "proj"
    transcripts.mkdir()
    current = transcripts / "S-new.jsonl"
    current.write_text("{}\n")
    orphan = transcripts / "S-orphan.jsonl"
    orphan.write_text("{}\n")
    _age(orphan, 3600)

    beats = tmp_path / "logs" / "heartbeats"
    beats.mkdir(parents=True)
    stamp = beats / "S-orphan"
    stamp.write_text("some-project-slug")
    _age(stamp, 4000)  # past the 1800s hung ceiling

    calls = []
    monkeypatch.setattr(lib, "spawn_serialize", lambda cli, path, env: calls.append(path))
    lib.sweep_orphans("daimon", "/p/A", "S-new", str(current))
    assert calls == [str(orphan)]


def test_sweep_orphans_in_flight_check_is_per_session_not_per_project(tmp_path, monkeypatch):
    # A live serialize for ONE session must not starve a genuinely orphaned
    # sibling. The heartbeat FILENAME is the session id, so the filter is
    # per-candidate rather than the project-level question `daimon brief` asks.
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "checkpoints"))
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))
    transcripts = tmp_path / "proj"
    transcripts.mkdir()
    current = transcripts / "S-new.jsonl"
    current.write_text("{}\n")
    busy = transcripts / "S-busy.jsonl"
    busy.write_text("{}\n")
    _age(busy, 1800)          # newer candidate, but its serialize is running
    orphan = transcripts / "S-orphan.jsonl"
    orphan.write_text("{}\n")
    _age(orphan, 3600)

    beats = tmp_path / "logs" / "heartbeats"
    beats.mkdir(parents=True)
    (beats / "S-busy").write_text("some-project-slug")

    calls = []
    monkeypatch.setattr(lib, "spawn_serialize", lambda cli, path, env: calls.append(path))
    lib.sweep_orphans("daimon", "/p/A", "S-new", str(current))
    assert calls == [str(orphan)]


def test_sweep_orphans_survives_a_missing_heartbeat_dir(tmp_path, monkeypatch):
    # Fail-open, same rule as _failed_session_stems: no heartbeat dir must
    # never block the genuine #185/#188 recovery sweep.
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "checkpoints"))
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))
    transcripts = tmp_path / "proj"
    transcripts.mkdir()
    current = transcripts / "S-new.jsonl"
    current.write_text("{}\n")
    orphan = transcripts / "S-orphan.jsonl"
    orphan.write_text("{}\n")
    _age(orphan, 3600)

    calls = []
    monkeypatch.setattr(lib, "spawn_serialize", lambda cli, path, env: calls.append(path))
    lib.sweep_orphans("daimon", "/p/A", "S-new", str(current))
    assert calls == [str(orphan)]


def test_hook_lib_hung_ceiling_stays_in_sync_with_config():
    # Same drift-lock treatment as the #521 slug/created_epoch pair. The hook
    # lib cannot import daimon_briefing, so the ceiling is a second copy; if
    # the two disagree, the sweep and `daimon status` disagree about what
    # "still running" means and the #545 double-spawn returns silently.
    # Behavioral equality over inputs chosen to discriminate plausible drifts.
    from daimon_briefing import config

    # Locks the PROCESS-env axis, which is the only one the hook lib reads:
    # config also consults ~/.daimon/env, a documented boundary stated in
    # lib.hung_after_seconds' own docstring.
    for raw in (None, "", "   ", "1800", "60", "0", "-5", "not-an-int", "12.5"):
        os.environ.pop("DAIMON_HUNG_AFTER", None)
        if raw is not None:
            os.environ["DAIMON_HUNG_AFTER"] = raw
        try:
            assert lib.hung_after_seconds() == config.hung_after_seconds(), raw
        finally:
            os.environ.pop("DAIMON_HUNG_AFTER", None)


def test_project_env_none_without_cwd_host_or_extra():
    # Unchanged contract: no cwd, no host, no extra override -> None, so a
    # caller with nothing to add still gets subprocess.run's own "inherit the
    # parent env" behavior rather than a needless copy.
    assert lib.project_env("", None) is None


def test_project_env_extra_kwargs_merge_into_the_child_env(monkeypatch):
    # #1036 parity: the flag-delivery mechanism is an extra env override on
    # top of project_env's existing cwd/host overrides, not a second
    # accessor — one function, one place a caller can get this wrong.
    monkeypatch.setenv("SOME_INHERITED_VAR", "keep-me")
    env = lib.project_env("", None, DAIMON_MCP_TOOL_AVAILABLE="1")
    assert env["DAIMON_MCP_TOOL_AVAILABLE"] == "1"
    assert env["SOME_INHERITED_VAR"] == "keep-me"  # still a copy of os.environ


def test_project_env_extra_kwargs_compose_with_cwd_and_host():
    env = lib.project_env("/repo/x", "codex", DAIMON_MCP_TOOL_AVAILABLE="1")
    assert env["DAIMON_PROJECT_DIR"] == "/repo/x"
    assert env["DAIMON_CAPTURE_HOST"] == "codex"
    assert env["DAIMON_MCP_TOOL_AVAILABLE"] == "1"


def test_sweep_orphans_spawns_only_the_newest_candidate(tmp_path, monkeypatch):
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "checkpoints"))
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))  # a spawn also logs a breadcrumb
    transcripts = tmp_path / "proj"
    transcripts.mkdir()
    current = transcripts / "S-new.jsonl"
    current.write_text("{}\n")
    older = transcripts / "S-old.jsonl"
    older.write_text("{}\n")
    _age(older, 7200)
    newer = transcripts / "S-newer.jsonl"
    newer.write_text("{}\n")
    _age(newer, 60)

    calls = []
    monkeypatch.setattr(lib, "spawn_serialize", lambda cli, path, env: calls.append(path))
    lib.sweep_orphans("daimon", "/p/A", "S-new", str(current))
    assert calls == [str(newer)]


def test_sweep_orphans_excludes_current_session(tmp_path, monkeypatch):
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "checkpoints"))
    transcripts = tmp_path / "proj"
    transcripts.mkdir()
    current = transcripts / "S-new.jsonl"
    current.write_text("{}\n")
    _age(current, 3600)  # old + no checkpoint, but IS the current session

    calls = []
    monkeypatch.setattr(lib, "spawn_serialize", lambda cli, path, env: calls.append(path))
    lib.sweep_orphans("daimon", "/p/A", "S-new", str(current))
    assert calls == []


def test_sweep_orphans_skips_when_checkpoint_is_newer_than_transcript(tmp_path, monkeypatch):
    ckpt_dir = tmp_path / "checkpoints"
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(ckpt_dir))
    transcripts = tmp_path / "proj"
    transcripts.mkdir()
    current = transcripts / "S-new.jsonl"
    current.write_text("{}\n")
    captured = transcripts / "S-captured.jsonl"
    captured.write_text("{}\n")
    _age(captured, 3600)  # 1h old transcript
    ckpt_dir.mkdir(parents=True)
    (ckpt_dir / "S-captured.json").write_text("{}\n")  # checkpoint written NOW -> newer

    calls = []
    monkeypatch.setattr(lib, "spawn_serialize", lambda cli, path, env: calls.append(path))
    lib.sweep_orphans("daimon", "/p/A", "S-new", str(current))
    assert calls == []


def test_sweep_orphans_ignores_transcripts_older_than_14_days(tmp_path, monkeypatch):
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "checkpoints"))
    transcripts = tmp_path / "proj"
    transcripts.mkdir()
    current = transcripts / "S-new.jsonl"
    current.write_text("{}\n")
    stale = transcripts / "S-ancient.jsonl"
    stale.write_text("{}\n")
    _age(stale, 15 * 24 * 3600)  # 15 days old, no checkpoint -> still ignored

    calls = []
    monkeypatch.setattr(lib, "spawn_serialize", lambda cli, path, env: calls.append(path))
    lib.sweep_orphans("daimon", "/p/A", "S-new", str(current))
    assert calls == []


def test_sweep_orphans_skips_transcript_with_recorded_failure(tmp_path, monkeypatch):
    # #299: a transcript that already FAILED to serialize is heal's job (capped
    # at one retry, #15/#26), not an un-attempted orphan — the sweep must not
    # re-spawn it just because no checkpoint landed.
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "checkpoints"))
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log_dir))
    transcripts = tmp_path / "proj"
    transcripts.mkdir()
    current = transcripts / "S-new.jsonl"
    current.write_text("{}\n")
    failed = transcripts / "S-failed.jsonl"
    failed.write_text("{}\n")
    _age(failed, 3600)  # no checkpoint -> would look like an orphan candidate

    log_dir.mkdir(parents=True)
    (log_dir / "serialize.log").write_text(
        "2026-07-09T18:00:00Z session-start: spawned serialize for S-failed "
        f"(reason: catch-up-orphan, project: /p/A) (transcript: {failed})\n"
        f"error: boom (transcript: {failed}) after 12s\n",
        encoding="utf-8",
    )

    calls = []
    monkeypatch.setattr(lib, "spawn_serialize", lambda cli, path, env: calls.append(path))
    lib.sweep_orphans("daimon", "/p/A", "S-new", str(current))
    assert calls == []


def test_sweep_orphans_still_sweeps_transcript_absent_from_ledger(tmp_path, monkeypatch):
    # #185/#188 recovery must survive the #299 fix: a transcript with NO ledger
    # entry at all (genuinely never attempted) is still swept, even when the
    # log has unrelated entries for other sessions.
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "checkpoints"))
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log_dir))
    transcripts = tmp_path / "proj"
    transcripts.mkdir()
    current = transcripts / "S-new.jsonl"
    current.write_text("{}\n")
    orphan = transcripts / "S-orphan.jsonl"
    orphan.write_text("{}\n")
    _age(orphan, 3600)

    log_dir.mkdir(parents=True)
    (log_dir / "serialize.log").write_text(
        "2026-07-01T00:00:00Z session-end: spawned serialize for S-unrelated "
        "(reason: exit, project: /p/B) (transcript: /tmp/S-unrelated.jsonl)\n"
        "wrote checkpoint: /home/u/.daimon/checkpoints/S-unrelated.json (took 5s)\n",
        encoding="utf-8",
    )

    calls = []
    monkeypatch.setattr(lib, "spawn_serialize", lambda cli, path, env: calls.append(path))
    lib.sweep_orphans("daimon", "/p/A", "S-new", str(current))
    assert calls == [str(orphan)]


def test_sweep_orphans_still_sweeps_when_ledger_read_raises(tmp_path, monkeypatch):
    # Fail-open contract: a broken ledger (unreadable serialize.log) must not
    # disable the genuine #185/#188 recovery path.
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "checkpoints"))
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log_dir))
    transcripts = tmp_path / "proj"
    transcripts.mkdir()
    current = transcripts / "S-new.jsonl"
    current.write_text("{}\n")
    orphan = transcripts / "S-orphan.jsonl"
    orphan.write_text("{}\n")
    _age(orphan, 3600)

    log_dir.mkdir(parents=True)
    (log_dir / "serialize.log").mkdir()  # a directory where a file is expected -> read raises

    calls = []
    monkeypatch.setattr(lib, "spawn_serialize", lambda cli, path, env: calls.append(path))
    lib.sweep_orphans("daimon", "/p/A", "S-new", str(current))  # must not raise
    assert calls == [str(orphan)]


def test_hook_lib_failure_regexes_stay_in_sync_with_ledger():
    # #299: _daimon_hook_lib._failed_session_stems() duplicates three of
    # ledger.py's line-shape regexes (this module is stdlib-only and cannot
    # import the package). scripts/sync_hooks.py --check only enforces
    # byte-identity between the TWO HOOK-LIB COPIES; nothing enforces this
    # module against its ledger.py source. If ledger's shapes drift silently,
    # _failed_session_stems() returns an empty set, sweep_orphans reverts to
    # the exact unbounded retry #299 exists to fix, and no test fails — the
    # fail-open design makes a drifted regex indistinguishable from a clean
    # ledger. Lock the three duplicated patterns to their source of truth.
    from daimon_briefing import ledger

    assert lib._LOG_RESULT_ERR_RE.pattern == ledger._RESULT_ERR_RE.pattern
    assert lib._LOG_RESULT_OK_RE.pattern == ledger._LEDGER_OK_RE.pattern
    assert lib._LOG_ERR_TRANSCRIPT_RE.pattern == ledger._HEAL_TRANSCRIPT_RE.pattern


def test_hook_lib_created_epoch_stays_in_sync_with_store():
    # #510: same risk class as the #299 regexes, same treatment. created_epoch
    # decides staleness rendering, and a drift degrades silently, so behavioral
    # equality is locked over inputs chosen to discriminate plausible drifts:
    # timestamp format tightening, non-string input. (The hook lib's `slug`
    # copy, formerly locked here, had no caller and was deleted: hooks never
    # compute a bucket name.) Behavioral, not byte, equality: the copies may legitimately
    # differ in style while agreeing in result — the contract is agreement.
    from daimon_briefing import store

    epoch_samples = (
        "2026-08-02T10:00:00Z", "2026-08-02T10:00:00",       # missing Z
        "2026-08-02T10:00:00.123Z",                          # fractional
        "2026-08-02 10:00:00Z", "not-a-date", "", None,
        1754128800, 1754128800.5,                            # non-string
    )
    for sample in epoch_samples:
        assert lib.created_epoch(sample) == store._created_epoch(sample), sample


def test_failed_session_stems_matches_real_serialize_failure_output(
    tmp_path, monkeypatch, tmp_checkpoint_dir, fake_chat_factory
):
    # Belt to the pattern-lock test's suspenders: drive the ACTUAL cli.py
    # writer path (not hand-built log strings) so this also catches a
    # writer-format change that doesn't touch ledger's regexes directly.
    # A genuinely failed `daimon serialize` must land the same session id in
    # lib._failed_session_stems() as ledger._session_ledger() classifies as
    # "error" — the two consumers of serialize.log must agree.
    from daimon_briefing import cli, ledger

    log_dir = tmp_path / ".daimon" / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log_dir))  # one seam for the CLI and the hook lib
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setattr(cli, "_chat", fake_chat_factory("prose, definitely not JSON"))

    transcript = FIXTURES / "sample_transcript.md"
    rc = cli.main(["serialize", str(transcript)])
    assert rc != 0

    stems = lib._failed_session_stems()
    assert transcript.stem in stems

    log_text = (log_dir / "serialize.log").read_text(encoding="utf-8")
    led = ledger._session_ledger(log_text, time.time())
    assert led[transcript.stem]["result_kind"] == "error"


def test_sweep_orphans_logs_breadcrumb_on_spawn(tmp_path, monkeypatch):
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "checkpoints"))
    # The hook lib resolves its log dir per call through DAIMON_LOG_DIR, the
    # same seam config.log_dir() reads (#1234), so the env var is the switch.
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))
    transcripts = tmp_path / "proj"
    transcripts.mkdir()
    current = transcripts / "S-new.jsonl"
    current.write_text("{}\n")
    orphan = transcripts / "S-orphan.jsonl"
    orphan.write_text("{}\n")
    _age(orphan, 3600)

    monkeypatch.setattr(lib, "spawn_serialize", lambda cli, path, env: None)
    lib.sweep_orphans("daimon", "/p/A", "S-new", str(current))
    log_text = (tmp_path / "logs" / "serialize.log").read_text(encoding="utf-8")
    # Ledger-shaped spawn line (ledger._SPAWN_RE), same shape as the session-end
    # adapter's, with the trailing (transcript: ...) group (#28) so a crashed
    # catch-up child stays healable rather than invisible.
    assert (
        "session-start: spawned serialize for S-orphan "
        f"(reason: catch-up-orphan, project: /p/A) (transcript: {orphan})"
    ) in log_text


def test_sweep_orphans_spawn_line_project_unknown_placeholder(tmp_path, monkeypatch):
    # No cwd known -> the project group logs '?' exactly like daimon-session-end.py.
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "checkpoints"))
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))
    transcripts = tmp_path / "proj"
    transcripts.mkdir()
    current = transcripts / "S-new.jsonl"
    current.write_text("{}\n")
    orphan = transcripts / "S-orphan.jsonl"
    orphan.write_text("{}\n")
    _age(orphan, 3600)

    monkeypatch.setattr(lib, "spawn_serialize", lambda cli, path, env: None)
    lib.sweep_orphans("daimon", "", "S-new", str(current))
    log_text = (tmp_path / "logs" / "serialize.log").read_text(encoding="utf-8")
    assert "(reason: catch-up-orphan, project: ?)" in log_text


# ---- #185: the catch-up spawn line is a first-class ledger citizen ----

_CATCH_UP_SPAWN = (
    "2026-07-09T18:00:00Z session-start: spawned serialize for S-orphan "
    "(reason: catch-up-orphan, project: /p/A) (transcript: /tmp/S-orphan.jsonl)"
)
_CATCH_UP_NOW = time.mktime((2026, 7, 9, 18, 0, 30, 0, 0, 0))  # ~30s after the stamp


def test_catch_up_spawn_line_registers_in_session_ledger():
    from daimon_briefing import ledger

    entry = ledger._session_ledger(_CATCH_UP_SPAWN + "\n", _CATCH_UP_NOW).get("S-orphan")
    assert entry is not None
    assert entry["spawned"] is True
    assert entry["project"] == "/p/A"
    assert entry["transcript"] == "/tmp/S-orphan.jsonl"
    assert entry["retried"] is False  # 'spawned', not the #26 one-retry marker


def test_catch_up_spawn_without_result_is_outstanding_and_healable():
    # Heal coverage: a catch-up child that hangs/crashes past the ceiling must
    # surface as outstanding — and be healable while its transcript survives.
    from daimon_briefing import ledger

    led = ledger._session_ledger(_CATCH_UP_SPAWN + "\n", _CATCH_UP_NOW)
    out = ledger._outstanding_failures(
        led, _CATCH_UP_NOW,
        has_checkpoint=lambda sid: False,
        ceiling=10,  # spawn is ~30s old -> past the hung ceiling
        transcript_exists=lambda p: True,
    )
    assert [f["sid"] for f in out] == ["S-orphan"]
    assert out[0]["class"] == "healable"


def test_catch_up_spawn_resolved_by_hash_match_skip():
    # spawn -> hash-match skip: the pair must resolve, never stuck outstanding.
    from daimon_briefing import ledger

    text = (_CATCH_UP_SPAWN + "\n"
            "skipped serialize for S-orphan: transcript unchanged since checkpoint (hash match)\n")
    led = ledger._session_ledger(text, _CATCH_UP_NOW)
    assert led["S-orphan"]["result_kind"] == "skipped"
    out = ledger._outstanding_failures(
        led, _CATCH_UP_NOW,
        has_checkpoint=lambda sid: False,
        ceiling=10,
        transcript_exists=lambda p: True,
    )
    assert out == []


def test_catch_up_spawn_resolved_by_success():
    # spawn -> wrote checkpoint: resolves the same way a session-end spawn does.
    from daimon_briefing import ledger

    text = (_CATCH_UP_SPAWN + "\n"
            "wrote checkpoint: /home/u/.daimon/checkpoints/S-orphan.json (took 42s)\n")
    led = ledger._session_ledger(text, _CATCH_UP_NOW)
    assert led["S-orphan"]["result_kind"] == "success"
    out = ledger._outstanding_failures(
        led, _CATCH_UP_NOW,
        has_checkpoint=lambda sid: False,
        ceiling=10,
        transcript_exists=lambda p: True,
    )
    assert out == []


def test_catch_up_spawn_not_counted_in_host_capture_stats(tmp_path, monkeypatch):
    # _STATS_HOST_RE deliberately excludes session-start spawns (they also carry
    # the #26 retry marker) — a catch-up spawn must not inflate per-host counts,
    # and its child's single result line is what stats tally (no double count).
    from daimon_briefing import ledger

    log_dir = tmp_path / "stats-logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log_dir))
    log_dir.mkdir(parents=True)
    (log_dir / "serialize.log").write_text(
        _CATCH_UP_SPAWN + "\n"
        "skipped serialize for S-orphan: transcript unchanged since checkpoint (hash match)\n",
        encoding="utf-8",
    )
    stats = ledger._stats_capture()
    assert stats["hosts"] == {}
    assert stats["skipped"] == 1
    assert stats["errors"] == 0


def test_sweep_orphans_noop_without_cli(tmp_path, monkeypatch):
    transcripts = tmp_path / "proj"
    transcripts.mkdir()
    current = transcripts / "S-new.jsonl"
    current.write_text("{}\n")
    orphan = transcripts / "S-orphan.jsonl"
    orphan.write_text("{}\n")
    _age(orphan, 3600)

    calls = []
    monkeypatch.setattr(lib, "spawn_serialize", lambda cli, path, env: calls.append(path))
    lib.sweep_orphans(None, "/p/A", "S-new", str(current))
    assert calls == []


def test_sweep_orphans_noop_without_transcript_path(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(lib, "spawn_serialize", lambda cli, path, env: calls.append(path))
    lib.sweep_orphans("daimon", "/p/A", "S-new", "")
    assert calls == []


def test_sweep_orphans_never_raises_when_spawn_serialize_explodes(tmp_path, monkeypatch):
    # Fail-open (#185): a sweep error must never propagate into the hook —
    # the briefing has already printed by the time this runs.
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "checkpoints"))
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))
    transcripts = tmp_path / "proj"
    transcripts.mkdir()
    current = transcripts / "S-new.jsonl"
    current.write_text("{}\n")
    orphan = transcripts / "S-orphan.jsonl"
    orphan.write_text("{}\n")
    _age(orphan, 3600)

    def _boom(*_a, **_k):
        raise OSError("spawn failed")

    monkeypatch.setattr(lib, "spawn_serialize", _boom)
    lib.sweep_orphans("daimon", "/p/A", "S-new", str(current))  # must not raise
    log_text = (tmp_path / "logs" / "serialize.log").read_text(encoding="utf-8")
    assert "session-start: catch-up sweep failed" in log_text


def test_sweep_orphans_never_raises_when_directory_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "checkpoints"))
    calls = []
    monkeypatch.setattr(lib, "spawn_serialize", lambda cli, path, env: calls.append(path))
    lib.sweep_orphans("daimon", "/p/A", "S-new", str(tmp_path / "gone" / "S-new.jsonl"))
    assert calls == []


# ---- daimon-session-brief.py: orphan sweep wired end-to-end (#185) ----


def test_brief_hook_spawns_catch_up_serialize_for_orphaned_transcript(tmp_path, tmp_checkpoint_dir):
    fake_bin, capture = _fake_cli_argv_recording(tmp_path)
    transcripts = tmp_path / "proj"
    transcripts.mkdir()
    current = transcripts / "S-new.jsonl"
    current.write_text("{}\n")
    orphan = transcripts / "S-orphan.jsonl"
    orphan.write_text("{}\n")
    _age(orphan, 3600)

    proc = _run(
        BRIEF_HOOK,
        {"cwd": "/Users/x/projA", "session_id": "S-new", "transcript_path": str(current)},
        tmp_path,
        extra_env={"PATH": str(fake_bin)},
    )
    assert proc.returncode == 0
    content = _wait_for_text(capture, "serialize")
    serialize_calls = [
        line for line in content.splitlines() if line.split()[:1] == ["serialize"]
    ]
    assert len(serialize_calls) == 1
    assert str(orphan) in serialize_calls[0]


def test_brief_hook_no_catch_up_spawn_without_orphan(tmp_path, tmp_checkpoint_dir):
    fake_bin, capture = _fake_cli_argv_recording(tmp_path)
    transcripts = tmp_path / "proj"
    transcripts.mkdir()
    current = transcripts / "S-new.jsonl"
    current.write_text("{}\n")

    proc = _run(
        BRIEF_HOOK,
        {"cwd": "/Users/x/projA", "session_id": "S-new", "transcript_path": str(current)},
        tmp_path,
        extra_env={"PATH": str(fake_bin)},
    )
    assert proc.returncode == 0
    _wait_for_text(capture, "heal")  # heal always fires — confirms the child had time to run
    content = capture.read_text()
    serialize_calls = [
        line for line in content.splitlines() if line.split()[:1] == ["serialize"]
    ]
    assert serialize_calls == []


def test_brief_hook_sweep_never_breaks_briefing_output(
    tmp_path, tmp_checkpoint_dir, sample_checkpoint
):
    # No transcript_path in the payload at all -> sweep can't act, briefing is
    # unaffected (matches every pre-#185 brief-hook test's payload shape).
    store.write_checkpoint("S-global", {**sample_checkpoint, "session_id": "S-global"}, writer=Writer.HUMAN)
    proc = _run(BRIEF_HOOK, {"cwd": "/p/never-seen", "session_id": "S-new"}, tmp_path,
                extra_env={"DAIMON_BRIEF_GLOBAL_FALLBACK": "1"})
    assert proc.returncode == 0
    assert "checkpoint: S-global" in proc.stdout


# ---- lib-missing fail-open (#108) ----


def test_brief_hook_fail_open_when_lib_missing(tmp_path, tmp_checkpoint_dir):
    # Stale/partial install: the hook is present but _daimon_hook_lib.py is not.
    # It must fail open (exit 0) with a one-line diagnostic, never a traceback.
    script = _copy_without_lib(BRIEF_HOOK, tmp_path)
    proc = _run(script, {"cwd": "/Users/x/projA", "session_id": "S-new"}, tmp_path)
    assert proc.returncode == 0
    assert "hook library missing" in proc.stdout
    assert proc.stderr.strip() == ""  # no traceback
    assert len(proc.stdout.strip().splitlines()) == 1


def test_session_end_fail_open_when_lib_missing(tmp_path, tmp_checkpoint_dir):
    script = _copy_without_lib(END_HOOK, tmp_path)
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}\n")
    payload = {
        "session_id": "S-end",
        "transcript_path": str(transcript),
        "cwd": "/Users/x/projA",
        "reason": "exit",
    }
    proc = _run(script, payload, tmp_path)
    assert proc.returncode == 0
    assert proc.stdout.strip() == ""  # SessionEnd never prints
    assert proc.stderr.strip() == ""  # no traceback
    log = tmp_path / ".daimon" / "logs" / "serialize.log"
    content = _wait_for_text(log, "hook library missing")
    assert "session-end: hook library missing" in content


# ---- daimon-hooks.py: shared-library install/uninstall (#108) ----


def _seed_claude_settings(tmp_path) -> None:
    # Seed an empty settings.json to exercise the common in-the-wild state
    # (Claude Code usually ships one). The no-settings fresh-install path is
    # covered separately by test_claude_hooks_fresh_install_without_settings_json.
    claude = tmp_path / ".claude"
    claude.mkdir(parents=True, exist_ok=True)
    (claude / "settings.json").write_text("{}\n")


def test_claude_hooks_fresh_install_without_settings_json(tmp_path):
    # #109: a fresh machine has no ~/.claude/settings.json; save_settings used to
    # back it up unconditionally and crash. Install must succeed and write it.
    (tmp_path / ".claude").mkdir(parents=True, exist_ok=True)
    proc = _manager(tmp_path, "install")
    assert proc.returncode == 0, proc.stderr
    settings = tmp_path / ".claude" / "settings.json"
    assert settings.exists()
    assert "hooks" in json.loads(settings.read_text(encoding="utf-8"))


def test_claude_hooks_install_copies_lib_uninstall_removes_it(tmp_path):
    _seed_claude_settings(tmp_path)
    hooks_dir = tmp_path / ".claude" / "hooks"
    lib = hooks_dir / LIB_NAME

    assert _manager(tmp_path, "install").returncode == 0
    assert lib.exists()  # copied alongside the scripts
    status = _manager(tmp_path, "status")
    assert LIB_NAME in status.stdout
    assert "not installed" not in status.stdout

    assert _manager(tmp_path, "uninstall").returncode == 0
    assert not lib.exists()  # removed once no daimon hook remains
    assert not (hooks_dir / "daimon-session-brief.py").exists()


def test_claude_hooks_uninstall_keeps_lib_when_foreign_daimon_hook_present(tmp_path):
    _seed_claude_settings(tmp_path)
    hooks_dir = tmp_path / ".claude" / "hooks"
    assert _manager(tmp_path, "install").returncode == 0
    # Another tool's daimon-* hook lives in the same dir and still needs the lib.
    (hooks_dir / "daimon-other-tool.py").write_text("# not ours\n")
    assert _manager(tmp_path, "uninstall").returncode == 0
    assert (hooks_dir / LIB_NAME).exists()  # kept: a foreign daimon hook remains


# ---- daimon-prompt-recall.py (#125) ----

PROMPT_HOOK = HOOK_DIR / "daimon-prompt-recall.py"


def _seed_prompt_history(cwd):
    store.write_checkpoint(
        "S-old",
        {"session_id": "S-old", "created": "2026-06-20T00:00:00Z",
         "working_context": {
             "active_topic": {"text": "gateway debugging", "trust": "inferred"},
             "open_questions": [{
                 "text": "LiteLLM gateway response cache pins identical bad responses",
                 "trust": "verbatim", "quote": "cache answers instantly",
                 "importance": 9, "first_seen": "2026-06-20T00:00:00Z"}],
             "recent_decisions": []},
         "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                                "contradictions_flagged": []}},
        project_dir=cwd, writer=Writer.HUMAN
    )
    store.write_checkpoint(
        "S-latest",
        {"session_id": "S-latest", "created": "2026-06-28T00:00:00Z",
         "working_context": {
             "active_topic": {"text": "unrelated newer work", "trust": "inferred"},
             "open_questions": [], "recent_decisions": []},
         "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                                "contradictions_flagged": []}},
        project_dir=cwd, writer=Writer.HUMAN
    )


def test_prompt_hook_injects_prior_work(tmp_checkpoint_dir, tmp_path):
    cwd = "/Users/x/projR"
    _seed_prompt_history(cwd)
    proc = _run(PROMPT_HOOK,
                {"cwd": cwd, "session_id": "S-now",
                 "prompt": "debugging the litellm gateway cache pinning again"},
                tmp_path)
    assert proc.returncode == 0
    assert "daimon recall:" in proc.stdout
    assert "S-old" in proc.stdout


def test_prompt_hook_silent_on_slash_command(tmp_checkpoint_dir, tmp_path):
    cwd = "/Users/x/projR"
    _seed_prompt_history(cwd)
    proc = _run(PROMPT_HOOK,
                {"cwd": cwd, "session_id": "S-now",
                 "prompt": "/recall litellm gateway cache pinning"},
                tmp_path)
    assert proc.returncode == 0 and proc.stdout.strip() == ""


def test_prompt_hook_silent_on_empty_prompt(tmp_checkpoint_dir, tmp_path):
    proc = _run(PROMPT_HOOK, {"cwd": "/Users/x/projR", "session_id": "S-now",
                              "prompt": "  "}, tmp_path)
    assert proc.returncode == 0 and proc.stdout.strip() == ""


def test_prompt_hook_silent_when_cli_missing(tmp_checkpoint_dir, tmp_path):
    cwd = "/Users/x/projR"
    _seed_prompt_history(cwd)
    proc = _run(PROMPT_HOOK,
                {"cwd": cwd, "session_id": "S-now",
                 "prompt": "debugging the litellm gateway cache pinning again"},
                tmp_path, extra_env={"PATH": "/usr/bin:/bin"})
    assert proc.returncode == 0 and proc.stdout.strip() == ""


def test_prompt_hook_names_the_mcp_tool_when_invoked_with_the_flag(
        tmp_checkpoint_dir, tmp_path):
    # #1036 parity: an argv flag, not a shell env-var prefix — a host that
    # execs argv without a shell would treat `VAR=1` as the program name and
    # this hook would never even start. `--mcp-tool` works under every exec
    # model, and the hook exports the env var into the CLI's own env itself.
    # #1062: the exact name is Claude Code's own — plugin-prefixed, not the
    # generic `daimon_recall` fallback — since this hook knows it registered
    # the MCP server under the plugin's `mcpServers.daimon` manifest key.
    cwd = "/Users/x/projR"
    _seed_prompt_history(cwd)
    proc = _run(PROMPT_HOOK,
                {"cwd": cwd, "session_id": "S-now",
                 "prompt": "debugging the litellm gateway cache pinning again"},
                tmp_path, argv=["--mcp-tool"])
    assert proc.returncode == 0
    assert ("call the mcp__plugin_daimon_daimon__daimon_recall tool with "
           "query" in proc.stdout)
    assert 'daimon recall "' not in proc.stdout


def _fake_cli_env_capture(tmp_path, var: str):
    """A `daimon` on PATH that appends one var's value (or `<unset>`) per
    invocation to a file, so a test can prove what env this hook's own
    subprocess call actually carried rather than only what argv it built.
    Same idiom as test_kimi_hook_scripts.py's helper of the same name."""
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    capture = tmp_path / "env-capture.txt"
    script = bin_dir / "daimon"
    script.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "${{{var}:-<unset>}}" >> "{capture}"\n'
        "exit 0\n", encoding="utf-8")
    script.chmod(0o755)
    return bin_dir, capture


def test_mcp_tool_flag_forwards_claude_codes_own_tool_name_into_recall_inject(
        tmp_path):
    # #1062: pins that the hook exports the plugin-prefixed name explicitly,
    # independent of whatever text the real CLI would go on to render.
    bin_dir, capture = _fake_cli_env_capture(tmp_path, "DAIMON_MCP_TOOL_NAME")
    proc = _run(
        PROMPT_HOOK,
        {"cwd": "/Users/x/projR", "session_id": "S-now",
         "prompt": "debugging the litellm gateway cache pinning again"},
        tmp_path,
        extra_env={"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"},
        argv=["--mcp-tool"],
    )
    assert proc.returncode == 0
    lines = capture.read_text(encoding="utf-8").splitlines()
    assert "mcp__plugin_daimon_daimon__daimon_recall" in lines


def test_without_the_flag_recall_inject_sees_no_mcp_tool_name_var(tmp_path):
    bin_dir, capture = _fake_cli_env_capture(tmp_path, "DAIMON_MCP_TOOL_NAME")
    proc = _run(
        PROMPT_HOOK,
        {"cwd": "/Users/x/projR", "session_id": "S-now",
         "prompt": "debugging the litellm gateway cache pinning again"},
        tmp_path,
        extra_env={"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"},
    )
    assert proc.returncode == 0
    lines = capture.read_text(encoding="utf-8").splitlines()
    assert lines and all(ln == "<unset>" for ln in lines)


def test_prompt_hook_keeps_the_shell_form_without_the_flag(
        tmp_checkpoint_dir, tmp_path):
    cwd = "/Users/x/projR"
    _seed_prompt_history(cwd)
    proc = _run(PROMPT_HOOK,
                {"cwd": cwd, "session_id": "S-now",
                 "prompt": "debugging the litellm gateway cache pinning again"},
                tmp_path)
    assert proc.returncode == 0
    assert 'More: daimon recall "' in proc.stdout
    assert "call the daimon_recall tool" not in proc.stdout


def test_prompt_hook_silent_when_lib_missing(tmp_checkpoint_dir, tmp_path):
    stray = _copy_without_lib(PROMPT_HOOK, tmp_path)
    proc = _run(stray, {"cwd": "/Users/x/projR", "session_id": "S-now",
                        "prompt": "debugging the litellm gateway cache again"},
                tmp_path)
    assert proc.returncode == 0 and proc.stdout.strip() == ""


def test_session_end_spawn_line_records_transcript(tmp_path, tmp_checkpoint_dir):
    # #28: the spawn line must carry the transcript path — a child that
    # crashes before writing a result line leaves no other pointer to it,
    # and heal needs it to classify the hung session as healable.
    fake_bin, _capture = _fake_cli(tmp_path)
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}\n")
    payload = {
        "session_id": "S-tr",
        "transcript_path": str(transcript),
        "cwd": "/Users/x/projA",
        "reason": "exit",
    }
    proc = _run(END_HOOK, payload, tmp_path, extra_env={"PATH": str(fake_bin)})
    assert proc.returncode == 0
    log = tmp_path / ".daimon" / "logs" / "serialize.log"
    content = _wait_for_text(log, "spawned serialize for S-tr")
    assert f"(transcript: {transcript})" in content


def test_windsurf_probe_captures_payload_and_transcript_sample(tmp_path):
    # #35: the probe must dump the raw payload, parsed JSON, and a head sample
    # of any on-disk *path* field — and always exit 0.
    import subprocess
    probe = Path(__file__).resolve().parents[2] / "hook" / "daimon-windsurf-probe.py"
    transcript = tmp_path / "trajectory.jsonl"
    transcript.write_text('{"type":"user_prompt","status":"done"}\n' * 3)
    payload = {"trajectory_id": "T1", "transcript_path": str(transcript)}
    proc = subprocess.run(
        [sys.executable, str(probe)], input=json.dumps(payload),
        capture_output=True, text=True,
        env={**os.environ, "HOME": str(tmp_path)},
    )
    assert proc.returncode == 0
    out_dir = tmp_path / "daimon-windsurf-probe"
    files = {p.name.split("-", 1)[0] + Path(p.name).suffix for p in out_dir.iterdir()}
    assert any(f.startswith("payload") and f.endswith(".json") for f in files)
    samples = list(out_dir.glob("sample-transcript_path-*.txt"))
    assert samples and "user_prompt" in samples[0].read_text()


def test_windsurf_probe_non_json_stdin_still_exits_zero(tmp_path):
    import subprocess
    probe = Path(__file__).resolve().parents[2] / "hook" / "daimon-windsurf-probe.py"
    proc = subprocess.run(
        [sys.executable, str(probe)], input="not json at all",
        capture_output=True, text=True,
        env={**os.environ, "HOME": str(tmp_path)},
    )
    assert proc.returncode == 0
    assert list((tmp_path / "daimon-windsurf-probe").glob("payload-*.raw"))


def test_windsurf_probe_scan_vscdb_finds_trajectory_key(tmp_path):
    # #35: Windsurf stores Cascade state in VS Code-style sqlite (state.vscdb,
    # ItemTable). The scan mode must report which key holds a given trajectory
    # WITHOUT shipping whole conversation blobs — key names, sizes, and a
    # small head of the matching value only.
    import sqlite3
    probe = Path(__file__).resolve().parents[2] / "hook" / "daimon-windsurf-probe.py"
    db = tmp_path / "state.vscdb"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value BLOB)")
    traj = "b0ba5494-dce6-47a2-8da0-a7c11b18d392"
    blob = json.dumps({"trajectories": [{"id": traj, "turns": [
        {"role": "user", "text": "hola"},
        {"role": "assistant", "text": "### Planner Response\n\nHola!"}]}]})
    conn.execute("INSERT INTO ItemTable VALUES (?, ?)",
                 ("windsurf.cascadeState", blob.encode()))
    conn.execute("INSERT INTO ItemTable VALUES (?, ?)",
                 ("editor.fontSize", b"14"))
    conn.commit()
    conn.close()

    proc = subprocess.run(
        [sys.executable, str(probe), "--scan-vscdb", traj, "--db", str(db)],
        capture_output=True, text=True,
        env={**os.environ, "HOME": str(tmp_path)},
    )
    assert proc.returncode == 0
    reports = list((tmp_path / "daimon-windsurf-probe").glob("vscdb-scan-*.txt"))
    assert reports, "scan report not written"
    report = reports[0].read_text()
    assert "windsurf.cascadeState" in report          # the key that matched
    assert traj in report
    assert "hola" in report                            # head sample present
    assert "editor.fontSize" not in report or "MATCH" not in report.split("editor.fontSize")[1][:40]


def test_windsurf_probe_scan_vscdb_missing_db_exits_zero(tmp_path):
    import subprocess
    probe = Path(__file__).resolve().parents[2] / "hook" / "daimon-windsurf-probe.py"
    proc = subprocess.run(
        [sys.executable, str(probe), "--scan-vscdb", "whatever",
         "--db", str(tmp_path / "absent.vscdb")],
        capture_output=True, text=True,
        env={**os.environ, "HOME": str(tmp_path)},
    )
    assert proc.returncode == 0


def test_windsurf_probe_hunt_finds_id_in_arbitrary_files(tmp_path):
    # #35: state.vscdb turned out to hold UI state only — the hunt walks
    # bounded roots and reports every file containing the trajectory id
    # (paths + sizes + small context head, never whole files).
    import subprocess
    probe = Path(__file__).resolve().parents[2] / "hook" / "daimon-windsurf-probe.py"
    traj = "b0ba5494-dce6-47a2-8da0-a7c11b18d392"
    root = tmp_path / "store"
    (root / "deep" / "nested").mkdir(parents=True)
    hit = root / "deep" / "nested" / "conv.leveldb-log"
    hit.write_bytes(b"\x00binary\x01" + f'{{"trajectory_id":"{traj}","turns":["hola"]}}'.encode() + b"\x02")
    (root / "noise.txt").write_text("nothing here")
    proc = subprocess.run(
        [sys.executable, str(probe), "--hunt", traj, "--root", str(root)],
        capture_output=True, text=True,
        env={**os.environ, "HOME": str(tmp_path)},
    )
    assert proc.returncode == 0
    reports = list((tmp_path / "daimon-windsurf-probe").glob("hunt-*.txt"))
    assert reports, "hunt report not written"
    report = reports[0].read_text()
    assert "conv.leveldb-log" in report
    assert "hola" in report          # context head around the match
    assert "noise.txt" not in report


# ---- live request delivery on the same hook (#756) ------------------------
#
# Delivery rides the UserPromptSubmit hook that already exists rather than a
# second hook entry. A second entry would spawn a second interpreter on every
# prompt for every user (~36ms measured) to serve a feature that ships OFF,
# so the flag is read in-process and the ledger is only reached when it is on.


def _seed_addressed_request(cwd):
    """One undecided ask addressed to `cwd`'s project, from another bucket."""
    from daimon_briefing import requests, store as _store
    store.write_checkpoint(
        "S-sender-seed",
        {"session_id": "S-sender-seed", "created": "2026-06-20T00:00:00Z",
         "working_context": {"recent_decisions": [
             {"text": "x", "trust": "inferred"}]}},
        project_dir="/Users/x/projSender", writer=Writer.HUMAN)
    return requests.open_request(
        to=_store.project_slug(cwd),
        ask="confirm the delivery stamp lands before Friday",
        why="the sender is blocked on it", channel="cli-agent",
        project_dir="/Users/x/projSender")


def test_prompt_hook_does_not_deliver_while_the_flag_is_off(
        tmp_checkpoint_dir, tmp_path):
    cwd = "/Users/x/projDeliver"
    q_id = _seed_addressed_request(cwd)
    proc = _run(PROMPT_HOOK, {"cwd": cwd, "session_id": "S-now",
                              "prompt": "what should I look at next?"},
                tmp_path)
    assert proc.returncode == 0
    assert q_id not in proc.stdout


def test_prompt_hook_delivers_an_addressed_request_when_enabled(
        tmp_checkpoint_dir, tmp_path):
    cwd = "/Users/x/projDeliver"
    q_id = _seed_addressed_request(cwd)
    proc = _run(PROMPT_HOOK, {"cwd": cwd, "session_id": "S-now",
                              "prompt": "what should I look at next?"},
                tmp_path, extra_env={"DAIMON_LIVE_DELIVERY": "1"})
    assert proc.returncode == 0
    assert q_id in proc.stdout
    assert "confirm the delivery stamp lands before Friday" in proc.stdout


def test_prompt_hook_delivers_even_on_a_slash_command(
        tmp_checkpoint_dir, tmp_path):
    """The recall gate skips slash commands because a host directive is
    nobody asking for prior work. An ask addressed to this project is owed
    regardless of what the user typed, so delivery does not share that gate."""
    cwd = "/Users/x/projDeliver"
    q_id = _seed_addressed_request(cwd)
    proc = _run(PROMPT_HOOK, {"cwd": cwd, "session_id": "S-now",
                              "prompt": "/status"},
                tmp_path, extra_env={"DAIMON_LIVE_DELIVERY": "1"})
    assert proc.returncode == 0
    assert q_id in proc.stdout
    assert "daimon recall:" not in proc.stdout


def test_prompt_hook_delivers_once_per_session(tmp_checkpoint_dir, tmp_path):
    cwd = "/Users/x/projDeliver"
    q_id = _seed_addressed_request(cwd)
    env = {"DAIMON_LIVE_DELIVERY": "1"}
    payload = {"cwd": cwd, "session_id": "S-now", "prompt": "anything new?"}
    first = _run(PROMPT_HOOK, payload, tmp_path, extra_env=env)
    assert q_id in first.stdout
    second = _run(PROMPT_HOOK, payload, tmp_path, extra_env=env)
    assert second.returncode == 0 and q_id not in second.stdout


# ---- #813: the in-flight guard belongs with the spawn, not in one caller ----


def _spy_popen(monkeypatch, calls):
    """Replace Popen inside the lib so spawn_serialize is exercised for real."""
    class _P:
        def __init__(self, argv, **kw):
            calls.append(argv[-1])
    monkeypatch.setattr(lib.subprocess, "Popen", _P)


def test_spawn_serialize_skips_when_that_transcript_is_already_in_flight(
    tmp_path, monkeypatch
):
    """#813: Stop forks a detached child, SessionEnd fires seconds later, and
    both serialize the same transcript. #545 built exactly this check
    (_in_flight_stems) but wired it to sweep_orphans alone, so the two hook
    spawn paths never consult it. Putting it in spawn_serialize means every
    caller inherits it instead of each one remembering."""
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))
    transcript = tmp_path / "S-live.jsonl"
    transcript.write_text("{}\n")

    beats = tmp_path / "logs" / "heartbeats"
    beats.mkdir(parents=True)
    (beats / "S-live").write_text("some-project-slug")  # fresh: serialize live

    calls = []
    _spy_popen(monkeypatch, calls)
    assert lib.spawn_serialize("daimon", str(transcript), {}) is False
    assert calls == []


def test_spawn_serialize_keys_the_guard_on_the_transcript_stem(
    tmp_path, monkeypatch
):
    """The trap this guard dies on if it is written the obvious way.

    `daimon serialize` derives its session id from the TRANSCRIPT FILENAME
    (`cli/__init__.py:233`, `session_id = path.stem`), and that is the name
    ledger.touch_heartbeat stamps. A Codex hook's payload `session_id` is a
    DIFFERENT string: the field trace on #813 logs `spawned serialize for
    01a04bd2-...` while the checkpoint lands as
    `rollout-2026-08-28T22-41-50-01a04bd2-....json`.

    Key the check on the payload id and it matches no heartbeat, ever, and the
    guard is a silent no-op that still looks implemented."""
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))
    transcript = tmp_path / "rollout-2026-08-28T22-41-50-01a04bd2.jsonl"
    transcript.write_text("{}\n")

    beats = tmp_path / "logs" / "heartbeats"
    beats.mkdir(parents=True)
    # Stamped under the STEM, which is what the serializer actually writes.
    (beats / "rollout-2026-08-28T22-41-50-01a04bd2").write_text("slug")
    # The payload id a Codex hook would have used. Must not be what we consult.
    (beats / "01a04bd2").write_text("slug")

    calls = []
    _spy_popen(monkeypatch, calls)
    assert lib.spawn_serialize("daimon", str(transcript), {}) is False
    assert calls == []


def test_spawn_serialize_still_spawns_when_the_heartbeat_is_stale(
    tmp_path, monkeypatch
):
    """A crashed serialize leaves its stamp behind. Treating a stale stamp as
    in-flight would make that session permanently un-serializable, which is
    strictly worse than the double spawn. Same liveness bar #545 set for the
    sweep."""
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))
    transcript = tmp_path / "S-stale.jsonl"
    transcript.write_text("{}\n")

    beats = tmp_path / "logs" / "heartbeats"
    beats.mkdir(parents=True)
    stamp = beats / "S-stale"
    stamp.write_text("slug")
    _age(stamp, lib.hung_after_seconds() + 60)

    calls = []
    _spy_popen(monkeypatch, calls)
    assert lib.spawn_serialize("daimon", str(transcript), {}) is not False
    assert calls == [str(transcript)]


def test_spawn_serialize_spawns_when_nothing_is_in_flight(tmp_path, monkeypatch):
    """The liveness control: the guard must not swallow the ordinary case."""
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))
    transcript = tmp_path / "S-quiet.jsonl"
    transcript.write_text("{}\n")

    calls = []
    _spy_popen(monkeypatch, calls)
    assert lib.spawn_serialize("daimon", str(transcript), {}) is not False
    assert calls == [str(transcript)]
