import inspect
import copy
import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from daimon_briefing import cli
from tests.conftest import FIXTURES
from daimon_briefing.surfaces import Writer


@pytest.fixture(autouse=True)
def _interactive_human_cli(monkeypatch):
    """CLI lifecycle tests model a person at a terminal by default.

    Tests for unattended behavior override this explicitly, matching the
    observed-channel contract in the command implementation.
    """
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)


def _valid_json(session_id="sample_transcript"):
    return json.dumps(
        {
            "session_id": session_id,
            "working_context": {
                "active_topic": {"text": "t", "trust": "inferred"},
                "open_questions": [
                    {"text": "PR #6 state", "trust": "verbatim",
                     "quote": "merge it myself", "external_state": True}
                ],
                "recent_decisions": [{"text": "adopt D-007", "trust": "inferred"}],
            },
            "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []},
        }
    )


def test_cli_version_flag(capsys):
    from daimon_briefing import __version__
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"daimon {__version__}"


def test_cli_runnable_as_module(capsys, monkeypatch):
    # #708: cli became a package; __main__.py preserves the
    # `python -m daimon_briefing.cli` spelling the single file had.
    import importlib
    import runpy

    from daimon_briefing import __version__
    monkeypatch.setattr(sys, "argv", ["daimon", "--version"])
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("daimon_briefing.cli", run_name="__main__")
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"daimon {__version__}"
    importlib.invalidate_caches()


def test_cli_serialize_writes_checkpoint(tmp_checkpoint_dir, fake_chat_factory, capsys, monkeypatch):
    from daimon_briefing import store

    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")  # fixture has 5 turns

    rc = cli.main(["serialize", str(FIXTURES / "sample_transcript.md")])
    assert rc == 0
    # checkpoint file exists, keyed by the transcript stem
    ckpt = store.read_checkpoint("sample_transcript")
    assert ckpt is not None
    assert store.read_own_stream_latest()["session_id"] == "sample_transcript"


def test_cli_brief_prints_briefing(tmp_checkpoint_dir, sample_checkpoint, capsys,
                                   monkeypatch):
    from daimon_briefing import store

    # Route to the checkpoint's own project — a slugless global-only write
    # would hit the #96 header-only fallback instead of rendering.
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    store.write_checkpoint("S-prev", sample_checkpoint, project_dir="/p/A", writer=Writer.HUMAN)
    rc = cli.main(["brief"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "PR #6" in out
    assert "verify before trusting" in out.lower()


def test_cli_brief_no_checkpoint(tmp_checkpoint_dir, capsys):
    rc = cli.main(["brief"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "no checkpoint" in out.lower() or "nothing" in out.lower()


def test_cli_serialize_too_short(tmp_checkpoint_dir, fake_chat_factory, capsys, monkeypatch, tmp_path):
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    short = tmp_path / "short.md"
    short.write_text("**user**: hi\n\n**assistant**: hello")
    rc = cli.main(["serialize", str(short)])
    # too short -> benign skip (rc 0), no checkpoint, and the skip SAYS too short
    from daimon_briefing import store

    assert rc == 0
    assert store.read_checkpoint("short") is None
    out = capsys.readouterr().out
    assert "too short" in out.lower()


def test_cli_serialize_names_parse_failure(
    tmp_checkpoint_dir, fake_chat_factory, capsys, monkeypatch
):
    # Slice 2: the residual error is gone — every failure path names its cause.
    chat = fake_chat_factory("prose, definitely not JSON")
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    rc = cli.main(["serialize", str(FIXTURES / "sample_transcript.md")])
    assert rc != 0
    err = capsys.readouterr().err.lower()
    assert "unparseable" in err or "not a json object" in err


def test_cli_serialize_no_api_key_names_the_cause(
    tmp_checkpoint_dir, capsys, monkeypatch
):
    # The live failure mode: hook fired but no LLM credentials configured.
    # Must fail fast BEFORE the LLM call, naming the missing key — not the
    # conflated "too short, LLM error, or invalid output".
    # Backend pinned litellm: since #52 pre-flight only requires a key on
    # litellm-bound transports (a dev machine's `claude` on PATH would
    # otherwise legitimately pass). No rescue backend either (#383): with
    # one resolving, preflight correctly proceeds to the fallback instead.
    from daimon_briefing import llm
    for var in ("DAIMON_LLM_API_KEY", "LITELLM_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setattr(llm, "_resolve_command", lambda: None)
    rc = cli.main(["serialize", str(FIXTURES / "sample_transcript.md")])
    assert rc != 0
    err = capsys.readouterr().err
    assert "api key" in err.lower()
    assert "too short" not in err.lower()


# ---- duration logging: serialize.log must show elapsed time per checkpoint ----


def test_cli_serialize_success_reports_duration(
    tmp_checkpoint_dir, fake_chat_factory, capsys, monkeypatch
):
    # Checkpoint generation runs 4-25 min in production; the "wrote checkpoint"
    # line that lands in serialize.log must carry elapsed seconds.
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")

    rc = cli.main(["serialize", str(FIXTURES / "sample_transcript.md")])
    assert rc == 0
    out = capsys.readouterr().out
    assert re.search(r"wrote checkpoint: .+ \(took \d+s\)", out)


def test_cli_serialize_failure_reports_duration(
    tmp_checkpoint_dir, fake_chat_factory, capsys, monkeypatch
):
    # Named failures must also carry elapsed time — and keep the named cause.
    chat = fake_chat_factory("prose, definitely not JSON")
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    rc = cli.main(["serialize", str(FIXTURES / "sample_transcript.md")])
    assert rc != 0
    err = capsys.readouterr().err
    assert "unparseable" in err.lower() or "not a json object" in err.lower()
    assert re.search(r"after \d+s", err)


# ---- FR #27: first-class result logging — manual serializes reach serialize.log ----


def test_cli_serialize_success_appends_result_to_log(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, capsys, monkeypatch
):
    # A MANUAL serialize must write its result line to serialize.log so `status`
    # reports it — not only hook-spawned runs (the bug behind a stale "last
    # serialize result" after a manual recovery).
    from daimon_briefing import config

    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")

    rc = cli.main(["serialize", str(FIXTURES / "sample_transcript.md")])
    assert rc == 0
    log = (config.log_dir() / "serialize.log").read_text()
    # byte-identical to the printed line, so _RESULT_OK_RE still matches it
    assert re.search(r"^wrote checkpoint: .+ \(took \d+s\)$", log.strip(), re.M)

    capsys.readouterr()  # drop the serialize stdout
    cli.main(["status"])
    out = capsys.readouterr().out
    assert "last serialize result: success" in out


def test_cli_serialize_failure_appends_error_to_log(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, capsys, monkeypatch
):
    # A manual serialize FAILURE must also reach serialize.log so `status` shows
    # the real last outcome, not a stale one.
    from daimon_briefing import config

    chat = fake_chat_factory("prose, definitely not JSON")
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")

    rc = cli.main(["serialize", str(FIXTURES / "sample_transcript.md")])
    assert rc != 0
    log = (config.log_dir() / "serialize.log").read_text()
    assert re.search(r"^error: .* after \d+s$", log.strip(), re.M)


# ---- per-project routing: serialize/brief thread DAIMON_PROJECT_DIR through ----


def test_cli_serialize_routes_to_project_latest(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch
):
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/Users/x/projA")

    rc = cli.main(["serialize", str(FIXTURES / "sample_transcript.md")])
    assert rc == 0
    assert (tmp_checkpoint_dir / "-Users-x-projA" / "latest.json").exists()
    assert (tmp_checkpoint_dir / "latest.json").exists()  # global kept for other consumers


def test_cli_serialize_defaults_to_cwd_when_no_env(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch, tmp_path
):
    # FR #34: the recovery-path bug. A manual re-run with no DAIMON_PROJECT_DIR
    # must still write the PROJECT pointer (cwd), not global-only — otherwise the
    # project checkpoint stays stale exactly when re-serializing a failed run.
    from daimon_briefing import store

    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.delenv("DAIMON_PROJECT_DIR", raising=False)
    proj = (tmp_path / "proj").resolve()
    proj.mkdir()
    monkeypatch.chdir(proj)

    rc = cli.main(["serialize", str(FIXTURES / "sample_transcript.md")])
    assert rc == 0
    assert store.project_latest_path(str(proj)).exists()


def test_cli_serialize_project_flag_overrides_env(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch
):
    # Explicit --project beats DAIMON_PROJECT_DIR, mirroring `status --project`.
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/env")

    rc = cli.main(
        ["serialize", "--project", "/p/flag", str(FIXTURES / "sample_transcript.md")]
    )
    assert rc == 0
    assert (tmp_checkpoint_dir / "-p-flag" / "latest.json").exists()
    assert not (tmp_checkpoint_dir / "-p-env" / "latest.json").exists()


def test_cli_serialize_project_dot_resolves_to_cwd(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch, tmp_path
):
    # "." must resolve to the absolute cwd BEFORE slugging, so the written slug
    # matches what status/brief later compute for the same dir.
    from daimon_briefing import store

    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.delenv("DAIMON_PROJECT_DIR", raising=False)
    proj = (tmp_path / "proj").resolve()
    proj.mkdir()
    monkeypatch.chdir(proj)

    rc = cli.main(
        ["serialize", "--project", ".", str(FIXTURES / "sample_transcript.md")]
    )
    assert rc == 0
    assert store.project_latest_path(str(proj)).exists()


def test_resolve_project_routes_through_resolve_project_root(monkeypatch):
    # #74: _resolve_project must normalize the dir via config.resolve_project_root
    # so a subdir session maps to the git-toplevel bucket. Assert the resolver is
    # called and its return value flows out unchanged.
    from daimon_briefing import config

    seen = {}

    def _sentinel(raw):
        seen["raw"] = raw
        return "/git/toplevel"

    monkeypatch.setattr(config, "resolve_project_root", _sentinel)
    out = cli._resolve_project("/some/repo/subdir")
    assert out == "/git/toplevel"
    # the resolver received the absolute-normalized dir (not stripped of routing)
    assert seen["raw"] == str(Path("/some/repo/subdir").expanduser().resolve())


def test_cli_brief_prefers_project_latest(tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    from daimon_briefing import store

    mine = json.loads(json.dumps(sample_checkpoint))
    mine["session_id"] = "S-mine"
    mine["working_context"]["open_questions"][0]["text"] = "PR #42 state — project A loop"
    store.write_checkpoint("S-mine", mine, project_dir="/p/A", writer=Writer.HUMAN)
    other = {**sample_checkpoint, "session_id": "S-other"}
    store.write_checkpoint("S-other", other, writer=Writer.HUMAN)  # global latest now belongs to another project

    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["brief"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "PR #42" in out


def test_cli_brief_falls_back_to_global(tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    # #96: the global fallback is header-only by default — the foreign body
    # renders only on explicit opt-in (covered by test_brief_fallback_full_*).
    from daimon_briefing import store

    store.write_checkpoint("S-global", sample_checkpoint, writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/never-seen")
    rc = cli.main(["brief"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "no briefing for this project yet" in out.lower()
    assert "PR #6" not in out


def test_cli_brief_torn_own_pointer_still_suppresses_the_foreign_body(
    tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch
):
    # #787: read_latest reaches the global pointer by TWO routes. The second is a
    # torn own pointer: the path exists, the read raises, and it falls through
    # anyway. Detecting the fallback by path existence cannot see that, so the
    # #96 suppression did not fire and a foreign body rendered with no note.
    from daimon_briefing import store

    store.write_checkpoint("S-global", sample_checkpoint, project_dir="/p/A", writer=Writer.HUMAN)
    torn = store.project_latest_path("/p/B")
    torn.parent.mkdir(parents=True, exist_ok=True)
    torn.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/B")
    rc = cli.main(["brief"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "PR #6" not in out, "foreign body rendered on a torn own pointer"
    assert "no briefing for this project yet" in out.lower()


def test_cli_brief_torn_own_pointer_opt_in_still_shows_the_foreign_body(
    tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch
):
    # The opt-in is unchanged by #787: an operator who asked for the foreign
    # body still gets it, by the same env var that governs the absent-pointer
    # route.
    from daimon_briefing import store

    store.write_checkpoint("S-global", sample_checkpoint, project_dir="/p/A", writer=Writer.HUMAN)
    torn = store.project_latest_path("/p/B")
    torn.parent.mkdir(parents=True, exist_ok=True)
    torn.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/B")
    monkeypatch.setenv("DAIMON_BRIEF_GLOBAL_FALLBACK", "full")
    rc = cli.main(["brief"])
    assert rc == 0
    assert "PR #6" in capsys.readouterr().out


def test_cli_brief_routes_to_cwd_when_no_env(
    tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch, tmp_path
):
    # No DAIMON_PROJECT_DIR (manual shell): brief must route by cwd like status,
    # not silently fall through to the global pointer of another project.
    from daimon_briefing import store

    proj = (tmp_path / "myproj").resolve()
    proj.mkdir()
    mine = json.loads(json.dumps(sample_checkpoint))
    mine["session_id"] = "S-cwd"
    mine["working_context"]["open_questions"][0]["text"] = "PR #99 state — cwd loop"
    store.write_checkpoint("S-cwd", mine, project_dir=str(proj), writer=Writer.HUMAN)
    # another project owns the most recent GLOBAL checkpoint
    store.write_checkpoint("S-other", {**sample_checkpoint, "session_id": "S-other"}, writer=Writer.HUMAN)

    monkeypatch.delenv("DAIMON_PROJECT_DIR", raising=False)
    monkeypatch.chdir(proj)
    rc = cli.main(["brief"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "PR #99" in out


def test_cli_brief_project_flag_overrides(
    tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch
):
    from daimon_briefing import store

    mine = json.loads(json.dumps(sample_checkpoint))
    mine["session_id"] = "S-flag"
    mine["working_context"]["open_questions"][0]["text"] = "PR #77 state — flag loop"
    store.write_checkpoint("S-flag", mine, project_dir="/p/flag", writer=Writer.HUMAN)
    store.write_checkpoint("S-other", {**sample_checkpoint, "session_id": "S-other"}, writer=Writer.HUMAN)

    monkeypatch.delenv("DAIMON_PROJECT_DIR", raising=False)
    rc = cli.main(["brief", "--project", "/p/flag"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "PR #77" in out


# ---- status: checkpoint presence, age, and last serialize outcome ----


def _age_file(path, seconds):
    """Backdate a file's mtime so status reports a known age."""
    past = time.time() - seconds
    os.utime(path, (past, past))


@pytest.fixture
def tmp_log_dir(tmp_path):
    # The autouse fixture already points DAIMON_LOG_DIR here; expose the path.
    return tmp_path / ".daimon" / "logs"


def _write_log(log_dir, lines):
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "serialize.log").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _with_session(checkpoint, session_id):
    """Copy of a checkpoint with its embedded session_id replaced (status reads
    the blob's session_id, not the filename)."""
    out = json.loads(json.dumps(checkpoint))
    out["session_id"] = session_id
    return out


@pytest.mark.parametrize(
    "seconds,expected",
    [
        (0, "0s"),
        (59, "59s"),
        (60, "1m"),
        (61, "1m"),
        (3599, "59m"),
        (3600, "1h"),
        (86399, "23h"),
        (86400, "1d"),
        (5 * 86400, "5d"),
    ],
)
def test_status_format_age_boundaries(seconds, expected):
    assert cli._format_age(seconds) == expected


# ---- age from `created` stamp, mtime fallback for legacy checkpoints (#93) ----


def test_checkpoint_info_prefers_created_over_mtime(tmp_path):
    from datetime import datetime, timezone

    p = tmp_path / "latest.json"
    p.write_text(json.dumps({"session_id": "S", "created": "2026-06-01T00:00:00Z"}))
    _age_file(p, 10)  # mtime ~10s ago — must be ignored in favor of `created`
    now = datetime(2026, 6, 1, 1, 0, 0, tzinfo=timezone.utc).timestamp()  # 1h after created
    info = cli._checkpoint_info(p, now)
    assert info["age_seconds"] == 3600


def test_checkpoint_info_falls_back_to_mtime_for_legacy(tmp_path):
    p = tmp_path / "latest.json"
    p.write_text(json.dumps({"session_id": "S"}))  # legacy: no created
    _age_file(p, 120)
    info = cli._checkpoint_info(p, time.time())
    assert 110 <= info["age_seconds"] <= 130


def test_checkpoint_info_bad_created_falls_back_to_mtime(tmp_path):
    p = tmp_path / "latest.json"
    p.write_text(json.dumps({"session_id": "S", "created": "not-a-timestamp"}))
    _age_file(p, 120)
    info = cli._checkpoint_info(p, time.time())
    assert 110 <= info["age_seconds"] <= 130


def test_cli_status_project_checkpoint_present(
    tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys, monkeypatch
):
    from daimon_briefing import store

    # Age now derives from the written `created` stamp, not file mtime (#93), so
    # drive the 3m age through `created` rather than backdating the pointer's mtime.
    old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - (3 * 60 + 5)))
    store.write_checkpoint("S-prev", {**sample_checkpoint, "created": old}, project_dir="/p/A", writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")

    rc = cli.main(["status"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "S-prev" in out
    assert "3m" in out
    assert str(tmp_checkpoint_dir / "-p-A" / "latest.json") in out


def test_cli_status_nothing_exists_exits_1(tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/empty")
    rc = cli.main(["status"])
    assert rc == 1
    out = capsys.readouterr().out.lower()
    assert "none" in out or "no checkpoint" in out


def test_cli_status_global_fallback_labeled(
    tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys, monkeypatch
):
    from daimon_briefing import store

    store.write_checkpoint("S-global", _with_session(sample_checkpoint, "S-global"), writer=Writer.HUMAN)  # global only
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/never-seen")
    rc = cli.main(["status"])
    assert rc == 0  # global exists -> 0
    out = capsys.readouterr().out
    assert "fallback" in out.lower()
    assert "S-global" in out

    # #793 guard: the labeled "global checkpoint (fallback)" PAIRING above is
    # deliberate transparency (#785, #788, #790, #792) and is NOT what that
    # issue changed. What changed is the health WARNING, which must not claim
    # the briefing will use that pointer when the opt-in is off.
    assert "briefing falls back to the global pointer" not in out


def test_cli_status_warning_tracks_the_global_fallback_opt_in(
    tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys, monkeypatch
):
    # End to end over the wiring the unit tests cannot see: status must read
    # the opt-in and hand it to the verdict, or the corrected wording is right
    # in _status_health and still wrong on the surface an operator reads.
    from daimon_briefing import store

    store.write_checkpoint("S-global", _with_session(sample_checkpoint, "S-global"), writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/never-seen")

    monkeypatch.delenv("DAIMON_BRIEF_GLOBAL_FALLBACK", raising=False)
    assert cli.main(["status"]) == 0
    off = capsys.readouterr().out
    assert "its briefing will be empty" in off

    monkeypatch.setenv("DAIMON_BRIEF_GLOBAL_FALLBACK", "full")
    assert cli.main(["status"]) == 0
    on = capsys.readouterr().out
    assert "possibly another project" in on


def test_cli_status_same_session_dedup_noted(
    tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys, monkeypatch
):
    from daimon_briefing import store

    # One write updates BOTH pointers with the same session.
    store.write_checkpoint("S-prev", sample_checkpoint, project_dir="/p/A", writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["status"])
    assert rc == 0
    out = capsys.readouterr().out.lower()
    # The project produced the most recent checkpoint anywhere; global merely
    # coincides — must NOT read as "project fell back to global".
    assert "same as project" in out
    assert "most recent checkpoint anywhere" in out


def test_cli_status_lists_buried_failure(tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    transcript_a = FIXTURES / "sample_transcript.md"
    _write_log(
        tmp_log_dir,
        [
            "2026-06-10T12:00:00Z session-end: spawned serialize for sample_transcript "
            "(reason: exit, project: /p/A)",
            f"error: boom (transcript: {transcript_a}) after 1s",
            "2026-06-10T12:10:00Z session-end: spawned serialize for other_sess "
            "(reason: exit, project: /p/B)",
            "wrote checkpoint: /c/other_sess.json (took 5s)",
        ],
    )
    monkeypatch.setenv("DAIMON_PLAIN", "1")
    rc = cli.main(["status"])
    out = capsys.readouterr().out
    assert rc in (0, 1)
    assert "failed to serialize" in out
    assert "sample_transcript" in out
    assert "run `daimon heal`" in out


def test_cli_status_surfaces_the_failure_cause(
    tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch
):
    # #474 end to end: the cause has been in the ledger record since the
    # per-session fold landed, and `status` never printed it — a field install
    # burned ~23 hours and 3 sessions rediscovering it from a log file by hand.
    transcript_a = FIXTURES / "sample_transcript.md"
    _write_log(
        tmp_log_dir,
        [
            "2026-06-10T12:00:00Z session-end: spawned serialize for sample_transcript "
            "(reason: exit, project: /p/A)",
            "error: command backend exited 1 (stderr: /l/backend-stderr.log) "
            f"(transcript: {transcript_a}) after 1s",
        ],
    )
    monkeypatch.setenv("DAIMON_PLAIN", "1")
    cli.main(["status"])
    out = capsys.readouterr().out
    assert "cause: command backend exited 1 (stderr: /l/backend-stderr.log)" in out
    assert "run `daimon heal`" in out  # the actionable hint survives


def test_cli_status_log_success_line(tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    _write_log(
        tmp_log_dir,
        [
            "2026-06-10T12:00:00Z session-end: spawned serialize for S-123 (reason: exit, project: /p/A)",
            "wrote checkpoint: /tmp/ck/S-123.json (took 78s)",
        ],
    )
    cli.main(["status"])
    out = capsys.readouterr().out
    assert "78s" in out
    assert "wrote checkpoint" in out or "success" in out
    assert "S-123" in out  # last spawn reported


def test_cli_status_log_error_line(tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    _write_log(
        tmp_log_dir,
        [
            "2026-06-10T12:00:00Z session-end: spawned serialize for S-9 (reason: exit, project: /p/A)",
            "error: LLM call failed: timeout (transcript: /t/S-9.md) after 120s",
        ],
    )
    cli.main(["status"])
    out = capsys.readouterr().out
    assert "error" in out.lower()
    assert "120s" in out


def test_cli_status_log_missing(tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cli.main(["status"])  # tmp_log_dir has no serialize.log
    out = capsys.readouterr().out.lower()
    assert "no serialize history" in out


def test_cli_status_log_interleaved_last_result_wins(
    tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch
):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    # The transcript must exist: a failure whose file is gone is lost, not
    # outstanding.
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    transcript_a = tmp_log_dir / "S-A.md"
    transcript_a.write_text("x")
    # Two overlapping sessions: spawn A, spawn B, A's error, B's success.
    _write_log(
        tmp_log_dir,
        [
            "2026-06-10T12:00:00Z session-end: spawned serialize for S-A (reason: exit, project: /p/A)",
            "2026-06-10T12:00:05Z session-end: spawned serialize for S-B (reason: exit, project: /p/B)",
            f"error: too short (transcript: {transcript_a}) after 1s",
            "wrote checkpoint: /tmp/ck/S-B.json (took 42s)",
        ],
    )
    cli.main(["status"])
    out = capsys.readouterr().out
    # last result line wins (S-B's success), last spawn line wins (S-B).
    assert "42s" in out
    assert "S-B" in out
    # The top "last serialize" summary (last-of-kind, no pairing) still reports
    # only B; the outstanding block below it is what now surfaces A's buried
    # failure (that's the point of this feature — see test_cli_status_lists_buried_failure).
    top_summary, _, outstanding_block = out.partition("failed to serialize")
    assert "S-A" not in top_summary
    assert "S-A" in outstanding_block


def test_cli_status_codex_stop_spawn_recognized(
    tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch
):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    # A Codex Stop hook spawn AFTER an older Claude session-end spawn: the
    # Codex one is the last spawn and must win, not the stale Claude one.
    _write_log(
        tmp_log_dir,
        [
            "2026-06-10T12:00:00Z session-end: spawned serialize for S-old (reason: exit, project: /p/A)",
            "2026-06-10T13:00:00Z codex-stop: spawned serialize for 019eb-rollout (project: /p/A)",
            "wrote checkpoint: /tmp/ck/019eb-rollout.json (took 237s)",
        ],
    )
    cli.main(["status"])
    out = capsys.readouterr().out
    assert "019eb-rollout" in out
    # The top "last serialize" summary still reports only the latest spawn
    # (019eb-rollout); S-old is a spawn that never got a result, so it now
    # surfaces separately in the outstanding block as hung (20d >> the 30m ceiling).
    top_summary, _, outstanding_block = out.partition("failed to serialize")
    assert "S-old" not in top_summary
    assert "S-old" in outstanding_block


def test_cli_status_gemini_session_end_spawn_recognized(
    tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch
):
    # The Gemini hook logs `gemini-session-end: spawned serialize for <sid>` —
    # _SPAWN_RE must recognize it or Gemini serializes are invisible to status,
    # hung detection, and heal.
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    # Spawn with NO result line, long past the hung ceiling: only the spawn
    # regex can surface it — if the prefix isn't recognized the session is
    # simply absent from the output.
    _write_log(
        tmp_log_dir,
        [
            "2026-07-01T12:00:00Z gemini-session-end: spawned serialize for G-sess "
            "(reason: exit, project: /p/A)",
        ],
    )
    cli.main(["status"])
    out = capsys.readouterr().out
    assert "G-sess" in out


def test_cli_status_result_duration_not_duplicated(
    tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch
):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    _write_log(
        tmp_log_dir,
        [
            "2026-06-10T12:00:00Z session-end: spawned serialize for S-123 (reason: exit, project: /p/A)",
            "wrote checkpoint: /tmp/ck/S-123.json (took 78s)",
        ],
    )
    cli.main(["status"])
    out = capsys.readouterr().out
    # The raw log line already carries "(took 78s)" — status must not append
    # a second copy of the same duration.
    assert out.count("took 78s") == 1


def test_cli_status_json_shape(
    tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys, monkeypatch
):
    from daimon_briefing import store

    store.write_checkpoint("S-prev", sample_checkpoint, project_dir="/p/A", writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    # #731: _plugin_drift_present() reads Path.home()/.claude/plugins/... —
    # the DEVELOPER'S REAL machine state, untouched by the checkpoint/log/
    # team/recall isolation the autouse fixture provides. The shape test
    # below asserts the documented no-plugin state as a controlled
    # precondition, not an assumption about whoever's machine runs it (this
    # failed on every dev box whose installed Claude Code plugin copy lags
    # the daimon CLI version, #731).
    monkeypatch.setattr(cli, "_plugin_drift_present", lambda: None)
    _write_log(
        tmp_log_dir,
        [
            "2026-06-10T12:00:00Z session-end: spawned serialize for S-prev (reason: exit, project: /p/A)",
            "wrote checkpoint: /tmp/ck/S-prev.json (took 7s)",
        ],
    )
    rc = cli.main(["status", "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert set(data) == {"project", "global", "last_serialize", "outstanding",
                         "siblings", "health", "team", "crash", "disabled",
                         "skipped_recent", "recall_error", "recall_index",
                         "receipts", "capture_alarm", "hook_drift",
                         "plugin_drift", "skill_drift", "rescue_gap",
                         "rescue_posture",
                         "forget_hits", "requests", "handoff", "checks",
                         "identity", "ledgers", "lost", "serialize_log_cut",
                         "peers", "serializer"}
    # D1: counts of what other people sent, zero and clean on a fresh store.
    assert data["peers"] == {"taken": 0, "held": 0, "note": None}
    # #694 PR 3: the requests summary — {open_sent, awaiting_you}, always
    # present (zeros when nothing is recorded, never absent/null).
    assert data["requests"] == {"open_sent": 0, "awaiting_you": 0}
    # #662: no baton written -> explicit null, same optional-fact convention
    # as recall_index/team/receipts (never absent, never a fabricated shape).
    assert data["handoff"] is None
    assert data["plugin_drift"] is None  # #554 no plugin installed -> null
    assert data["capture_alarm"] is None  # #265 FAIL-only probe silent by default
    assert data["forget_hits"]["count"] == 0  # #404 nothing suppressed yet
    assert data["team"] is None  # no team remote configured -> explicit null (#113)
    assert data["receipts"] is None  # #204 feature off -> explicit null
    assert data["project"]["exists"] is True
    assert data["project"]["session_id"] == "S-prev"
    assert data["project"]["dir"] == "/p/A"
    assert isinstance(data["project"]["age_seconds"], int)
    assert data["global"]["exists"] is True
    assert data["global"]["same_session_as_project"] is True
    assert data["last_serialize"]["result"]["outcome"] == "success"
    assert data["last_serialize"]["result"]["duration_seconds"] == 7
    assert data["last_serialize"]["spawn"]["session_id"] == "S-prev"


def test_cli_status_json_reflects_real_request_counts(
        tmp_checkpoint_dir, monkeypatch, capsys):
    from daimon_briefing import requests, store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/status-req-a")
    store.write_checkpoint("S-recipient", {
        "session_id": "S-recipient", "created": "2026-08-16T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": "x", "trust": "inferred"}]},
    }, project_dir="/p/status-req-a-recipient", writer=Writer.HUMAN)
    requests.open_request(
        to=store.project_slug("/p/status-req-a-recipient"), ask="hey",
        why="because", channel="cli-agent", project_dir="/p/status-req-a")
    rc = cli.main(["status", "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["requests"] == {"open_sent": 1, "awaiting_you": 0}


def test_cli_status_plain_shows_the_requests_line_when_nonzero(
        tmp_checkpoint_dir, monkeypatch, capsys):
    from daimon_briefing import requests, store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/status-req-b")
    store.write_checkpoint("S-recipient-b", {
        "session_id": "S-recipient-b", "created": "2026-08-16T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": "x", "trust": "inferred"}]},
    }, project_dir="/p/status-req-b-recipient", writer=Writer.HUMAN)
    requests.open_request(
        to=store.project_slug("/p/status-req-b-recipient"), ask="hey",
        why="because", channel="cli-agent", project_dir="/p/status-req-b")
    rc = cli.main(["status"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "1 open sent" in out


# ---- #662: status reports a waiting handoff baton -----------------------


def test_cli_status_json_reports_a_waiting_handoff_baton(
        tmp_checkpoint_dir, monkeypatch, capsys):
    # The second-order motive from the issue: an agent confirming its own
    # handoff write via status, without rendering a full briefing. Drive the
    # write through the real CLI, not a hand-built event.
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/status-baton-a")
    store.write_checkpoint("S-a", {
        "session_id": "S-a", "created": "2026-08-16T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": "x", "trust": "inferred"}]},
    }, project_dir="/p/status-baton-a", writer=Writer.HUMAN)
    assert cli.main(["handoff", "Ship the release next.",
                     "--project", "/p/status-baton-a"]) == 0
    capsys.readouterr()

    rc = cli.main(["status", "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["handoff"]["written_at"]
    # The baton TEXT belongs to the briefing, not status (the issue is
    # explicit) — the field must never carry the note.
    assert "note" not in data["handoff"]
    assert "Ship the release next." not in json.dumps(data)


def test_cli_status_plain_shows_the_handoff_line_when_waiting(
        tmp_checkpoint_dir, monkeypatch, capsys):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/status-baton-b")
    store.write_checkpoint("S-b", {
        "session_id": "S-b", "created": "2026-08-16T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": "x", "trust": "inferred"}]},
    }, project_dir="/p/status-baton-b", writer=Writer.HUMAN)
    assert cli.main(["handoff", "Ship the release next.",
                     "--project", "/p/status-baton-b"]) == 0
    capsys.readouterr()

    rc = cli.main(["status"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "handoff" in out.lower()
    assert "Ship the release next." not in out


def test_cli_status_silent_on_handoff_when_none_written(
        tmp_checkpoint_dir, monkeypatch, capsys):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/status-baton-c")
    store.write_checkpoint("S-c", {
        "session_id": "S-c", "created": "2026-08-16T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": "x", "trust": "inferred"}]},
    }, project_dir="/p/status-baton-c", writer=Writer.HUMAN)
    rc = cli.main(["status"])
    assert rc == 0
    assert "handoff" not in capsys.readouterr().out.lower()


def test_cli_status_silent_on_handoff_once_consumed(
        tmp_checkpoint_dir, monkeypatch, capsys):
    # Consumed = two distinct non-introspection sessions serialized after the
    # write (store.active_handoff's own rule, mirrored from
    # test_cli_handoff_no_warning_after_baton_consumed) — a consumed baton
    # must render exactly like no baton at all, never a stale "waiting" line.
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/status-baton-d")
    slug = store.project_slug("/p/status-baton-d")
    d = tmp_checkpoint_dir / slug
    d.mkdir(parents=True, exist_ok=True)
    (d / "events.jsonl").write_text(json.dumps(
        {"ts": "2026-08-02T10:00:00Z", "kind": "handoff", "item_ref": "",
         "status": "active", "note": "old consumed baton",
         "source": "cli"}) + "\n")
    for name, created, sid in (("prev-1.json", "2026-08-02T10:05:00Z",
                                "S-writer"),
                               ("latest.json", "2026-08-02T12:00:00Z",
                                "S-consumer")):
        (d / name).write_text(json.dumps(
            {"session_id": sid, "created": created,
             "working_context": {}, "epistemic_snapshot": {}}))
    assert store.active_handoff("/p/status-baton-d") is None

    payload, rc = cli.status_payload("/p/status-baton-d")
    assert rc == 0
    assert payload["handoff"] is None
    cli.main(["status", "--project", "/p/status-baton-d"])
    assert "handoff" not in capsys.readouterr().out.lower()


def test_cli_status_handoff_fails_open_on_a_broken_reader(
        tmp_checkpoint_dir, monkeypatch, capsys):
    # Same fail-open posture as the requests summary (#694 PR 3): a broken
    # reader must never take `status` down with it.
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/status-baton-e")
    store.write_checkpoint("S-e", {
        "session_id": "S-e", "created": "2026-08-16T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": "x", "trust": "inferred"}]},
    }, project_dir="/p/status-baton-e", writer=Writer.HUMAN)

    def boom(project_dir=None):
        raise RuntimeError("boom")
    monkeypatch.setattr(store, "active_handoff", boom)
    rc = cli.main(["status", "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["handoff"] is None


def test_cli_status_survives_a_broken_requests_status_counts(
        tmp_checkpoint_dir, monkeypatch, capsys):
    from daimon_briefing import requests
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/status-req-broken")

    def boom(project_dir=None):
        raise RuntimeError("composer broke")

    monkeypatch.setattr(requests, "status_counts", boom)
    rc = cli.main(["status", "--json"])
    assert rc == 1  # no checkpoint at all here, unrelated to the composer
    data = json.loads(capsys.readouterr().out)
    assert data["requests"] == {"open_sent": 0, "awaiting_you": 0}


def test_cli_status_plain_silent_when_nothing_recorded(
        tmp_checkpoint_dir, monkeypatch, capsys):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/status-req-c")
    store.write_checkpoint("S-c", {
        "session_id": "S-c", "created": "2026-08-16T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": "x", "trust": "inferred"}]},
    }, project_dir="/p/status-req-c", writer=Writer.HUMAN)
    cli.main(["status"])
    out = capsys.readouterr().out
    assert "open sent" not in out
    assert "awaiting you" not in out


def test_cli_status_json_exit_1_when_nothing(tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/empty")
    rc = cli.main(["status", "--json"])
    assert rc == 1
    data = json.loads(capsys.readouterr().out)
    assert data["project"]["exists"] is False
    assert data["global"]["exists"] is False


def test_cli_status_project_flag_overrides_env(
    tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys, monkeypatch
):
    from daimon_briefing import store

    store.write_checkpoint("S-flag", _with_session(sample_checkpoint, "S-flag"), project_dir="/p/flag", writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/env")
    rc = cli.main(["status", "--project", "/p/flag"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "/p/flag" in out
    assert "S-flag" in out


def test_cli_status_env_overrides_cwd(
    tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys, monkeypatch, tmp_path
):
    from daimon_briefing import store

    store.write_checkpoint("S-env", _with_session(sample_checkpoint, "S-env"), project_dir="/p/env", writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/env")
    monkeypatch.chdir(tmp_path)  # cwd has no checkpoint; env must win
    rc = cli.main(["status"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "/p/env" in out
    assert "S-env" in out


def test_cli_status_project_dot_resolves_to_cwd_checkpoint(
    tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys, monkeypatch, tmp_path
):
    from daimon_briefing import store

    monkeypatch.delenv("DAIMON_PROJECT_DIR", raising=False)
    proj = (tmp_path / "proj").resolve()
    proj.mkdir()
    store.write_checkpoint("S-dot", _with_session(sample_checkpoint, "S-dot"), project_dir=str(proj), writer=Writer.HUMAN)
    monkeypatch.chdir(proj)
    rc = cli.main(["status", "--project", "."])
    assert rc == 0
    out = capsys.readouterr().out
    assert "S-dot" in out  # "." resolved to the absolute dir the store slugged
    assert f"project: {proj}" in out  # header shows the resolved path, not "."


def test_cli_status_cwd_is_last_resort(
    tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys, monkeypatch, tmp_path
):
    from daimon_briefing import store

    monkeypatch.delenv("DAIMON_PROJECT_DIR", raising=False)
    store.write_checkpoint("S-cwd", _with_session(sample_checkpoint, "S-cwd"), project_dir=str(tmp_path), writer=Writer.HUMAN)
    monkeypatch.chdir(tmp_path)
    rc = cli.main(["status"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "S-cwd" in out


def test_cli_status_recognizes_retry_spawn(
    tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch
):
    # #26 part C: the heal retry marker is a spawn-style line; status must parse
    # it as the last serialize spawn, not ignore it as noise.
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    _write_log(
        tmp_log_dir,
        [
            "2026-06-10T12:00:00Z session-end: spawned serialize for S-OLD (reason: exit, project: /p/A)",
            "error: boom (transcript: /t/S-OLD.md) after 1s",
            "2026-06-10T12:05:00Z session-start: retry serialize for S-NEW (prior: error: boom)",
        ],
    )
    cli.main(["status"])
    out = capsys.readouterr().out
    # The retry line is the last spawn -> S-NEW wins, proving it was parsed.
    assert "last serialize spawn: session S-NEW" in out


# ---- #26: self-healing serialize retry at SessionStart (`heal` subcommand) ----


def test_cli_heal_reserializes_failed_session(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, capsys, monkeypatch
):
    # A failed serialize left no checkpoint though the transcript persists.
    # `heal` re-serializes it, routing to the FAILED session's project (/p/A),
    # and leaves a retry marker in the log.
    from daimon_briefing import config, store

    stem = "sample_transcript"
    transcript = FIXTURES / "sample_transcript.md"
    _write_log(
        tmp_log_dir,
        [
            f"2026-06-10T12:00:00Z session-end: spawned serialize for {stem} (reason: exit, project: /p/A)",
            f"error: LLM call failed: bad temperature (transcript: {transcript}) after 1s",
        ],
    )
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")

    rc = cli.main(["heal"])
    assert rc == 0
    assert store.read_checkpoint(stem) is not None
    # routed to the recovered project, NOT the heal-time cwd
    assert (tmp_checkpoint_dir / "-p-A" / "latest.json").exists()
    log = (config.log_dir() / "serialize.log").read_text()
    assert f"session-start: retry serialize for {stem}" in log


def test_cli_heal_noop_when_checkpoint_exists(
    tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, fake_chat_factory, monkeypatch
):
    # Nothing was lost: a checkpoint already exists for the failed stem -> no-op.
    from daimon_briefing import config, store

    stem = "sample_transcript"
    transcript = FIXTURES / "sample_transcript.md"
    store.write_checkpoint(stem, _with_session(sample_checkpoint, stem), project_dir="/p/A", writer=Writer.HUMAN)
    _write_log(
        tmp_log_dir,
        [
            f"2026-06-10T12:00:00Z session-end: spawned serialize for {stem} (reason: exit, project: /p/A)",
            f"error: boom (transcript: {transcript}) after 1s",
        ],
    )
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")

    rc = cli.main(["heal"])
    assert rc == 0
    assert chat.calls == []  # no serialize attempted
    log = (config.log_dir() / "serialize.log").read_text()
    assert "retry serialize" not in log


def test_cli_heal_dedup_one_retry_per_session(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch
):
    # A retry marker already exists for the stem -> never retry twice (loop guard).
    from daimon_briefing import store

    stem = "sample_transcript"
    transcript = FIXTURES / "sample_transcript.md"
    _write_log(
        tmp_log_dir,
        [
            f"2026-06-10T12:00:00Z session-end: spawned serialize for {stem} (reason: exit, project: /p/A)",
            f"error: boom (transcript: {transcript}) after 1s",
            f"2026-06-10T12:05:00Z session-start: retry serialize for {stem} (prior: error: boom)",
            f"error: boom again (transcript: {transcript}) after 1s",
        ],
    )
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")

    rc = cli.main(["heal"])
    assert rc == 0
    assert chat.calls == []
    assert store.read_checkpoint(stem) is None


def test_cli_heal_skips_when_project_unrecoverable(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch
):
    # No spawn line matches the failed stem -> we will NOT guess the project;
    # mis-routing a recovered checkpoint is worse than not healing.
    from daimon_briefing import config, store

    stem = "sample_transcript"
    transcript = FIXTURES / "sample_transcript.md"
    _write_log(
        tmp_log_dir,
        [
            "2026-06-10T12:00:00Z session-end: spawned serialize for SOME-OTHER (reason: exit, project: /p/A)",
            f"error: boom (transcript: {transcript}) after 1s",
        ],
    )
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")

    rc = cli.main(["heal"])
    assert rc == 0
    assert store.read_checkpoint(stem) is None
    assert chat.calls == []
    log = (config.log_dir() / "serialize.log").read_text()
    assert "retry serialize" not in log


def test_cli_heal_noop_when_last_result_success(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch
):
    # The most recent serialize succeeded -> nothing lost -> no-op.
    from daimon_briefing import config

    stem = "sample_transcript"
    transcript = FIXTURES / "sample_transcript.md"
    _write_log(
        tmp_log_dir,
        [
            f"2026-06-10T12:00:00Z session-end: spawned serialize for {stem} (reason: exit, project: /p/A)",
            f"error: boom (transcript: {transcript}) after 1s",
            f"wrote checkpoint: /tmp/ck/{stem}.json (took 5s)",
        ],
    )
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)

    rc = cli.main(["heal"])
    assert rc == 0
    assert chat.calls == []
    log = (config.log_dir() / "serialize.log").read_text()
    assert "retry serialize" not in log


def test_cli_heal_routes_to_global_when_project_unknown(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch
):
    # The matching spawn line had no project (`?`) -> global-only retry, no slug
    # dir; we never invent a project for a no-project session.
    from daimon_briefing import store

    stem = "sample_transcript"
    transcript = FIXTURES / "sample_transcript.md"
    _write_log(
        tmp_log_dir,
        [
            f"2026-06-10T12:00:00Z session-end: spawned serialize for {stem} (reason: exit, project: ?)",
            f"error: boom (transcript: {transcript}) after 1s",
        ],
    )
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")

    rc = cli.main(["heal"])
    assert rc == 0
    assert store.read_checkpoint(stem) is not None
    assert (tmp_checkpoint_dir / "latest.json").exists()  # global pointer written
    slug_dirs = [p for p in tmp_checkpoint_dir.iterdir() if p.is_dir()]
    assert slug_dirs == []  # no per-project pointer routed


def test_cli_heal_repairs_failure_buried_by_later_other_session(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch
):
    # A's serialize failed, but B's LATER, unrelated serialize succeeded after
    # it. `heal` must attribute state PER SESSION and still repair A -- the
    # global "last result" is B's success, but A was never recovered.
    from daimon_briefing import config, store

    stem_a = "sample_transcript"          # the failed one (has a real fixture transcript)
    transcript_a = FIXTURES / "sample_transcript.md"
    _write_log(
        tmp_log_dir,
        [
            f"2026-06-10T12:00:00Z session-end: spawned serialize for {stem_a} (reason: exit, project: /p/A)",
            f"error: boom (transcript: {transcript_a}) after 1s",
            "2026-06-10T12:10:00Z session-end: spawned serialize for other_sess (reason: exit, project: /p/B)",
            "wrote checkpoint: /c/other_sess.json (took 5s)",   # B success — must NOT hide A
        ],
    )
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")

    rc = cli.main(["heal"])
    assert rc == 0
    assert store.read_checkpoint(stem_a) is not None            # A was healed
    log = (config.log_dir() / "serialize.log").read_text()
    assert f"session-start: retry serialize for {stem_a}" in log


def test_cli_heal_noop_when_no_log(tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch):
    # No serialize.log at all -> nothing to heal.
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    rc = cli.main(["heal"])
    assert rc == 0
    assert chat.calls == []


# ---- #360: perspective-diverse escalation on the heal path (opt-in) ----


def test_cli_heal_escalates_when_flag_on(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch
):
    # DAIMON_HEAL_ESCALATION=1: heal's re-serialize runs the escalation tier —
    # one extraction pass per perspective plus the ordinary merge.
    from daimon_briefing import serializer, store

    stem = "sample_transcript"
    transcript = FIXTURES / "sample_transcript.md"
    _write_log(
        tmp_log_dir,
        [
            f"2026-06-10T12:00:00Z session-end: spawned serialize for {stem} (reason: exit, project: /p/A)",
            f"error: LLM call failed: bad temperature (transcript: {transcript}) after 1s",
        ],
    )
    chat = fake_chat_factory([_valid_json()] * 4)  # 3 perspectives + 1 merge
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setenv("DAIMON_HEAL_ESCALATION", "1")
    monkeypatch.setenv("DAIMON_CHUNK_CONCURRENCY", "1")
    # scar #8: merge-call count is hierarchical — pin K so 3 partials = 1 merge
    monkeypatch.setenv("DAIMON_MERGE_GROUP_SIZE", "100")

    rc = cli.main(["heal"])
    assert rc == 0
    assert store.read_checkpoint(stem) is not None
    assert len(chat.calls) == 4
    for c in chat.calls[:3]:
        assert "EXTRACTION PERSPECTIVE" in c["messages"][0]["content"]
    assert chat.calls[3]["messages"][0]["content"] == serializer.MERGE_SYS


def test_cli_heal_flag_off_stays_byte_identical(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch
):
    # Flag off (the default): heal keeps today's exact shape — one single-pass
    # call under the plain serialize prompt, no perspective text anywhere.
    from daimon_briefing import serializer, store

    stem = "sample_transcript"
    transcript = FIXTURES / "sample_transcript.md"
    _write_log(
        tmp_log_dir,
        [
            f"2026-06-10T12:00:00Z session-end: spawned serialize for {stem} (reason: exit, project: /p/A)",
            f"error: LLM call failed: bad temperature (transcript: {transcript}) after 1s",
        ],
    )
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.delenv("DAIMON_HEAL_ESCALATION", raising=False)
    monkeypatch.delenv("DAIMON_SCENE_TRACES", raising=False)

    rc = cli.main(["heal"])
    assert rc == 0
    assert store.read_checkpoint(stem) is not None
    assert len(chat.calls) == 1
    assert chat.calls[0]["messages"][0]["content"] == serializer.SERIALIZE_SYS


def test_cli_serialize_never_escalates_even_with_flag_on(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch
):
    # The trigger is heal-path ONLY: the session-end default (`daimon
    # serialize`) never escalates, flag or no flag — token cost scales with
    # failure, not usage.
    from daimon_briefing import serializer

    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setenv("DAIMON_HEAL_ESCALATION", "1")
    monkeypatch.delenv("DAIMON_SCENE_TRACES", raising=False)

    rc = cli.main(["serialize", str(FIXTURES / "sample_transcript.md")])
    assert rc == 0
    assert len(chat.calls) == 1
    assert chat.calls[0]["messages"][0]["content"] == serializer.SERIALIZE_SYS


# ---- #219: live progress indicator (render.working) around heal's re-serialize ----


def test_cli_heal_shows_working_indicator_before_result(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, capsys, monkeypatch
):
    # A real target: the plain (non-TTY, as in tests) working() line must
    # print exactly once, BEFORE _run_serialize's own result line — a house
    # spinner that fires after the result would be silently useless.
    stem = "sample_transcript"
    transcript = FIXTURES / "sample_transcript.md"
    _write_log(
        tmp_log_dir,
        [
            f"2026-06-10T12:00:00Z session-end: spawned serialize for {stem} (reason: exit, project: /p/A)",
            f"error: LLM call failed: bad temperature (transcript: {transcript}) after 1s",
        ],
    )
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")

    rc = cli.main(["heal"])
    assert rc == 0
    out = capsys.readouterr().out
    working_line = f"healing {stem} — re-serializing transcript...\n"
    assert out.count(working_line) == 1
    working_at = out.index(working_line)
    result_at = out.index("wrote checkpoint:")
    assert working_at < result_at  # spinner line precedes the result line


def test_cli_heal_dry_run_has_no_working_indicator(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, capsys, monkeypatch
):
    # --dry-run never touches _run_serialize — nothing slow happens, so no
    # spinner/line should appear alongside the "would heal" explanation.
    stem = "sample_transcript"
    transcript = FIXTURES / "sample_transcript.md"
    _write_log(
        tmp_log_dir,
        [
            f"2026-06-10T12:00:00Z session-end: spawned serialize for {stem} (reason: exit, project: /p/A)",
            f"error: LLM call failed: bad temperature (transcript: {transcript}) after 1s",
        ],
    )
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")

    rc = cli.main(["heal", "--dry-run"])
    assert rc == 0
    out = capsys.readouterr().out
    assert f"would heal {stem}" in out
    assert "re-serializing transcript" not in out
    assert chat.calls == []


def test_cli_heal_no_target_has_no_working_indicator(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, capsys, monkeypatch
):
    # No serialize.log -> no healable target -> nothing slow happens -> no
    # working() line, only the plan's "nothing to heal" note.
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)

    rc = cli.main(["heal"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "re-serializing transcript" not in out
    assert chat.calls == []


# ---- #15: `heal --force` — explicit escape hatch past the one-retry-ever cap ----


def test_cli_heal_force_reheals_retry_exhausted_session(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch
):
    # A retry marker already exists for the stem (default heal refuses, see
    # test_cli_heal_dedup_one_retry_per_session) -> --force ignores the marker
    # and repairs it anyway, appending a SECOND retry marker in the same
    # parseable format (so the session re-classifies as retry-exhausted again
    # until the next --force).
    from daimon_briefing import config, store

    stem = "sample_transcript"
    transcript = FIXTURES / "sample_transcript.md"
    _write_log(
        tmp_log_dir,
        [
            f"2026-06-10T12:00:00Z session-end: spawned serialize for {stem} (reason: exit, project: /p/A)",
            f"error: boom (transcript: {transcript}) after 1s",
            f"2026-06-10T12:05:00Z session-start: retry serialize for {stem} (prior: error: boom)",
            f"error: boom again (transcript: {transcript}) after 1s",
        ],
    )
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")

    rc = cli.main(["heal", "--force"])
    assert rc == 0
    assert store.read_checkpoint(stem) is not None
    log = (config.log_dir() / "serialize.log").read_text()
    assert log.count(f"session-start: retry serialize for {stem}") == 2
    # the new marker is still parseable by the ledger's spawn regex
    outstanding = cli._compute_outstanding(log, time.time())
    assert outstanding == []  # healed -> checkpoint now exists, nothing outstanding


def test_cli_heal_default_still_refuses_after_force(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch
):
    # Default policy is unchanged: a session already retried (even via
    # --force) is retry-exhausted again for a plain `daimon heal`.
    from daimon_briefing import store

    stem = "sample_transcript"
    transcript = FIXTURES / "sample_transcript.md"
    _write_log(
        tmp_log_dir,
        [
            f"2026-06-10T12:00:00Z session-end: spawned serialize for {stem} (reason: exit, project: /p/A)",
            f"error: boom (transcript: {transcript}) after 1s",
            f"2026-06-10T12:05:00Z session-start: retry serialize for {stem} (prior: error: boom)",
            f"error: boom again (transcript: {transcript}) after 1s",
        ],
    )
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")

    rc = cli.main(["heal"])
    assert rc == 0
    assert chat.calls == []
    assert store.read_checkpoint(stem) is None


def test_heal_argparser_has_force(monkeypatch):
    # Mirrors test_heal_argparser_has_dry_run: stub _cmd_heal to capture the
    # parsed namespace without running a real heal.
    from daimon_briefing import cli
    seen = {}
    monkeypatch.setattr(cli, "_cmd_heal", lambda args: seen.setdefault("force", args.force) or 0)

    cli.main(["heal", "--force"])
    assert seen["force"] is True

    seen.clear()
    cli.main(["heal"])
    assert seen["force"] is False


# ---- #48: `configure` — detect/report backend + fill gaps in ~/.daimon/env ----


_CFG_LLM_VARS = (
    "DAIMON_LLM_BACKEND",
    "DAIMON_LLM_API_KEY", "LITELLM_API_KEY",
    "DAIMON_LLM_MODEL", "LITELLM_MODEL",
    "DAIMON_LLM_BASE_URL", "LITELLM_BASE_URL",
    "DAIMON_LLM_COMMAND", "DAIMON_LLM_COMMAND_OUTPUT", "DAIMON_LLM_COMMAND_INPUT",
)


def _clear_llm_env(monkeypatch):
    for var in _CFG_LLM_VARS:
        monkeypatch.delenv(var, raising=False)


def _every_program_on_path(monkeypatch):
    """Any command name resolves (#1502: readiness checks the binary exists)."""
    from daimon_briefing import llm

    monkeypatch.setattr(llm.shutil, "which", lambda name: f"/usr/bin/{name}")


def _set_claude(monkeypatch, present):
    from daimon_briefing import llm

    monkeypatch.setattr(
        llm.shutil, "which",
        lambda name: "/usr/bin/claude" if (present and name == "claude") else None,
    )


def test_cli_configure_claude_zero_config_writes_nothing(
    capsys, monkeypatch, tmp_path
):
    # claude-cli NAMED, claude on PATH, no API key -> zero-config ready;
    # nothing must be written.
    #
    # #546: this used to leave the backend at `auto` and rely on PATH alone to
    # produce a command backend. That path no longer exists, and the loose
    # substring assertions below kept passing against an unrelated
    # "missing: api_key, model" line — a test whose name had stopped matching
    # what it exercised. Naming the backend restores the intent.
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "claude-cli")
    _set_claude(monkeypatch, True)

    rc = cli.main(["configure"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "claude CLI" in out          # the zero-config preset is what resolved
    assert "missing:" not in out        # genuinely ready, not a degraded read
    assert not env_file.exists()        # zero-config writes nothing


def test_cli_configure_litellm_flags_write_env(capsys, monkeypatch, tmp_path):
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    _set_claude(monkeypatch, False)

    rc = cli.main([
        "configure", "--backend", "litellm",
        "--api-key", "K", "--model", "M", "--base-url", "U",
    ])
    assert rc == 0

    from daimon_briefing import config

    values = config._file_values()
    assert values["DAIMON_LLM_BACKEND"] == "litellm"
    assert values["DAIMON_LLM_API_KEY"] == "K"
    assert values["DAIMON_LLM_MODEL"] == "M"
    assert values["DAIMON_LLM_BASE_URL"] == "U"
    assert env_file.stat().st_mode & 0o777 == 0o600


def test_cli_configure_command_flags_write_env(capsys, monkeypatch, tmp_path):
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    _every_program_on_path(monkeypatch)

    rc = cli.main([
        "configure", "--backend", "command",
        "--command", "mycli -p", "--output", "json:result",
    ])
    assert rc == 0

    from daimon_briefing import config

    values = config._file_values()
    assert values["DAIMON_LLM_BACKEND"] == "command"
    assert values["DAIMON_LLM_COMMAND"] == "mycli -p"
    assert values["DAIMON_LLM_COMMAND_OUTPUT"] == "json:result"


def test_cli_configure_command_input_flag_write_env(capsys, monkeypatch, tmp_path):
    # #58: --input alongside --command/--output, persisted the same way.
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    _every_program_on_path(monkeypatch)

    rc = cli.main([
        "configure", "--backend", "command",
        "--command", "devin -p", "--input", "file:--prompt-file",
    ])
    assert rc == 0

    from daimon_briefing import config

    values = config._file_values()
    assert values["DAIMON_LLM_BACKEND"] == "command"
    assert values["DAIMON_LLM_COMMAND"] == "devin -p"
    assert values["DAIMON_LLM_COMMAND_INPUT"] == "file:--prompt-file"


def test_cli_configure_status_surfaces_input_spec(capsys, monkeypatch, tmp_path):
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    _every_program_on_path(monkeypatch)
    monkeypatch.setenv("DAIMON_LLM_COMMAND", "devin -p")
    monkeypatch.setenv("DAIMON_LLM_COMMAND_INPUT", "file:--prompt-file")

    rc = cli.main(["configure"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "file:--prompt-file" in out


def test_cli_configure_not_ready_non_tty_prints_guidance(
    capsys, monkeypatch, tmp_path
):
    # No backend, no flags, stdin not a TTY -> must NOT block; print guidance.
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    _set_claude(monkeypatch, False)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)

    rc = cli.main(["configure"])
    assert rc == 0
    out = capsys.readouterr().out.lower()
    assert "no backend" in out or "missing" in out or "✗" in out
    assert not env_file.exists()


def test_cli_configure_doctor_names_missing_fallback_binary(
    capsys, monkeypatch, tmp_path
):
    # #747 field case: DAIMON_LLM_COMMAND_FALLBACK=1 made the rescue a program
    # named `1`; the doctor is the one surface built to catch that before a
    # detached hook child fails minutes later.
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "claude-cli")
    monkeypatch.setenv("DAIMON_LLM_COMMAND_FALLBACK", "1")
    _set_claude(monkeypatch, True)

    rc = cli.main(["configure"])
    assert rc == 0  # primary is ready; the fallback problem is a warning
    out = capsys.readouterr().out
    assert "fallback binary not found: 1" in out


def test_cli_configure_doctor_silent_when_fallback_binary_exists(
    capsys, monkeypatch, tmp_path
):
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "claude-cli")
    monkeypatch.setenv("DAIMON_LLM_COMMAND_FALLBACK", "claude -p")
    _set_claude(monkeypatch, True)

    rc = cli.main(["configure"])
    assert rc == 0
    assert "fallback binary not found" not in capsys.readouterr().out


# ---- #749: the non-interactive write path must fail loud, not lie with rc 0 ----


def test_cli_configure_flag_write_not_ready_returns_1(capsys, monkeypatch, tmp_path):
    # A --backend write that lands on ready=False used to return 0 — scripts
    # read rc, not the panel.
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    _set_claude(monkeypatch, False)

    rc = cli.main(["configure", "--backend", "litellm", "--api-key", "K"])
    assert rc == 1  # no model -> litellm not ready
    err = capsys.readouterr().err
    assert "not ready" in err
    # The write itself still happened — rc 1 reports the state, not a rollback.
    from daimon_briefing import config
    assert config._file_values()["DAIMON_LLM_BACKEND"] == "litellm"


def test_cli_configure_test_with_write_flags_is_an_error(capsys, monkeypatch, tmp_path):
    # --test used to short-circuit BEFORE the write branch: it tested the OLD
    # config and silently discarded the write flags.
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    _set_claude(monkeypatch, False)

    rc = cli.main(["configure", "--backend", "litellm", "--model", "M", "--test"])
    assert rc == 2
    err = capsys.readouterr().err
    assert "--test" in err
    assert not env_file.exists()  # nothing written, nothing tested — no half-state


def test_cli_configure_warns_on_cross_backend_flags(capsys, monkeypatch, tmp_path):
    # litellm value flags on a command-backend write were silently dropped.
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    _every_program_on_path(monkeypatch)

    rc = cli.main([
        "configure", "--backend", "command", "--command", "mycli -p",
        "--model", "M", "--api-key", "K",
    ])
    assert rc == 0  # command backend with a command is ready
    err = capsys.readouterr().err
    assert "--model" in err and "--api-key" in err
    assert "ignored" in err
    from daimon_briefing import config
    values = config._file_values()
    assert "DAIMON_LLM_MODEL" not in values
    assert "DAIMON_LLM_API_KEY" not in values


def test_cli_configure_warns_on_value_flags_with_claude_cli(capsys, monkeypatch, tmp_path):
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    _set_claude(monkeypatch, True)

    rc = cli.main(["configure", "--backend", "claude-cli", "--command", "mycli -p"])
    assert rc == 0
    err = capsys.readouterr().err
    assert "--command" in err and "ignored" in err
    from daimon_briefing import config
    assert "DAIMON_LLM_COMMAND" not in config._file_values()


def test_cli_configure_value_flags_without_backend_error(capsys, monkeypatch, tmp_path):
    # #749: the third silent-drop door — a value flag without --backend fell
    # through every branch untouched, so `--model M` looked like it configured
    # a model.
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    _set_claude(monkeypatch, False)

    rc = cli.main(["configure", "--model", "M"])
    assert rc == 2
    err = capsys.readouterr().err
    assert "--model" in err and "--backend" in err
    assert not env_file.exists()


def test_cli_configure_test_refuses_wizard_flags(capsys, monkeypatch, tmp_path):
    # #749: --timeout/--author/--team-remote are consumed only by the --init
    # wizard; `--timeout 600 --test` silently tested with the flag dropped.
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    _set_claude(monkeypatch, False)

    rc = cli.main(["configure", "--timeout", "600", "--test"])
    assert rc == 2
    err = capsys.readouterr().err
    assert "--timeout" in err
    assert not env_file.exists()


def test_cli_configure_warns_on_wizard_flags_without_init(capsys, monkeypatch, tmp_path):
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    _set_claude(monkeypatch, True)

    rc = cli.main([
        "configure", "--backend", "claude-cli",
        "--timeout", "600", "--author", "al",
    ])
    assert rc == 0
    err = capsys.readouterr().err
    assert "--timeout" in err and "--author" in err
    assert "--init" in err
    from daimon_briefing import config
    assert "DAIMON_TIMEOUT" not in config._file_values()


def test_cli_configure_doctor_names_missing_primary_binary(
    capsys, monkeypatch, tmp_path
):
    # #747 half two: the PRIMARY command backend gets the same existence
    # check as the fallback — advisory warning only, ready semantics
    # unchanged in this slice.
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setenv("DAIMON_LLM_COMMAND", "ghostcli -p")
    _set_claude(monkeypatch, False)  # which() resolves nothing
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)

    rc = cli.main(["configure"])
    assert rc == 0  # the doctor view never fails; readiness is --check's rc
    out = capsys.readouterr().out
    assert "command binary not found: ghostcli" in out
    assert "not ready" in out


def test_cli_configure_interactive_litellm(capsys, monkeypatch, tmp_path):
    # Not ready + TTY + no flags -> interactive prompt path via the _prompt seam.
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    _set_claude(monkeypatch, False)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)

    answers = iter(["litellm", "U", "M"])  # api_key goes through getpass (#29)
    monkeypatch.setattr(cli, "_prompt", lambda q: next(answers))
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": "K")

    rc = cli.main(["configure"])
    assert rc == 0

    from daimon_briefing import config

    values = config._file_values()
    assert values["DAIMON_LLM_BACKEND"] == "litellm"
    assert values["DAIMON_LLM_API_KEY"] == "K"
    assert values["DAIMON_LLM_MODEL"] == "M"


def test_cli_configure_interactive_command_with_input_spec(
    capsys, monkeypatch, tmp_path
):
    # #58: the interactive command-backend path asks for the input spec too;
    # answered specs are persisted alongside command/output.
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    _set_claude(monkeypatch, False)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)

    answers = iter(["command", "devin -p", "json:result", "file:--prompt-file"])
    monkeypatch.setattr(cli, "_prompt", lambda q: next(answers))

    rc = cli.main(["configure"])
    assert rc == 0

    from daimon_briefing import config

    values = config._file_values()
    assert values["DAIMON_LLM_BACKEND"] == "command"
    assert values["DAIMON_LLM_COMMAND"] == "devin -p"
    assert values["DAIMON_LLM_COMMAND_OUTPUT"] == "json:result"
    assert values["DAIMON_LLM_COMMAND_INPUT"] == "file:--prompt-file"


def test_cli_configure_interactive_command_blank_input_not_written(
    capsys, monkeypatch, tmp_path
):
    # A blank input-spec answer keeps the stdin default implicit — no key
    # written, matching how blank command/output answers behave.
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    _set_claude(monkeypatch, False)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)

    answers = iter(["command", "mycli -p", "", ""])
    monkeypatch.setattr(cli, "_prompt", lambda q: next(answers))

    rc = cli.main(["configure"])
    assert rc == 0

    from daimon_briefing import config

    values = config._file_values()
    assert values["DAIMON_LLM_COMMAND"] == "mycli -p"
    assert "DAIMON_LLM_COMMAND_OUTPUT" not in values  # blank answer -> not written
    assert "DAIMON_LLM_COMMAND_INPUT" not in values


# ---- write-checkpoint: introspection path (#23) — JSON on stdin -> store ----


def _stdin(monkeypatch, text):
    import io
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO(text))


def test_cli_write_checkpoint_routes_and_stamps_source(tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import store

    _stdin(monkeypatch, _valid_json("S-intro"))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["write-checkpoint", "--project", "/p/A"])
    assert rc == 0
    ck = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN_ELSE_GLOBAL,
                                admit=store.Admit.ANY)
    assert ck["session_id"] == "S-intro"
    assert ck["source"] == "introspection"  # default provenance stamp
    assert (tmp_checkpoint_dir / "-p-A" / "latest.json").exists()


def test_cli_write_checkpoint_source_override(tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import store

    _stdin(monkeypatch, _valid_json("S-x"))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["write-checkpoint", "--project", "/p/A", "--source", "reconstruction"])
    assert rc == 0
    assert store.read_latest_body(project_dir="/p/A", route=store.Route.OWN_ELSE_GLOBAL,
                                  admit=store.Admit.ANY)["source"] == "reconstruction"


def test_cli_write_checkpoint_session_flag_overrides_the_json_body(
        tmp_checkpoint_dir, monkeypatch):
    # #983 change 1: the live session's REAL id, when the host can supply
    # one, wins over whatever session_id the model invented in the JSON body
    # — this is what lets a later reconstruction of the SAME session
    # recognize this checkpoint as its own predecessor (carry.py's G2).
    from daimon_briefing import store

    _stdin(monkeypatch, _valid_json("introspection-invented-label"))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["write-checkpoint", "--project", "/p/A",
                   "--session", "S-real-983"])
    assert rc == 0
    ck = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN_ELSE_GLOBAL,
                                admit=store.Admit.ANY)
    assert ck["session_id"] == "S-real-983"


def test_cli_write_checkpoint_without_session_flag_keeps_the_json_body(
        tmp_checkpoint_dir, monkeypatch):
    # Back-compat: a host that cannot tell the live session its own id omits
    # --session, and write-checkpoint behaves exactly as before.
    from daimon_briefing import store

    _stdin(monkeypatch, _valid_json("introspection-invented-label"))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["write-checkpoint", "--project", "/p/A"])
    assert rc == 0
    ck = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN_ELSE_GLOBAL,
                                admit=store.Admit.ANY)
    assert ck["session_id"] == "introspection-invented-label"


def test_cli_write_checkpoint_blank_session_flag_keeps_the_json_body(
        tmp_checkpoint_dir, monkeypatch):
    # An empty/whitespace --session is the same as omitting it — never stamp
    # an unnameable id over a real one the JSON body already carries.
    from daimon_briefing import store

    _stdin(monkeypatch, _valid_json("S-from-json"))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["write-checkpoint", "--project", "/p/A", "--session", "   "])
    assert rc == 0
    ck = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN_ELSE_GLOBAL,
                                admit=store.Admit.ANY)
    assert ck["session_id"] == "S-from-json"


def test_cli_write_checkpoint_literal_placeholder_body_gets_a_fresh_unique_id(
        tmp_checkpoint_dir, monkeypatch):
    # #983 B1 (blocker): a host with no live-session-id concept at all (no
    # --session) combined with a model that pipes the skill's OWN JSON
    # template through unfilled — the literal
    # "introspection-<short-unique-id>" placeholder text, angle brackets and
    # all — must never reach disk as a CONSTANT id. Before this fix it did:
    # verified with the real CLI, it wrote
    # .../introspection-<short-unique-id>.json, and every subsequent
    # /daimon-end anywhere overwrote that same file.
    from daimon_briefing import store

    _stdin(monkeypatch, _valid_json("introspection-<short-unique-id>"))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["write-checkpoint", "--project", "/p/A"])
    assert rc == 0
    ck = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN_ELSE_GLOBAL,
                                admit=store.Admit.ANY)
    sid = ck["session_id"]
    assert sid != "introspection-<short-unique-id>"
    assert "<" not in sid and ">" not in sid
    assert sid.startswith(store.ORIGIN_SESSION_INTROSPECTION_PREFIX)


def test_cli_write_checkpoint_two_placeholder_bodies_get_different_ids(
        tmp_checkpoint_dir, monkeypatch, capsys):
    # The fallback must be unique per call, or two /daimon-end writes on a
    # host without a live id would collide on the SAME per-session file —
    # exactly the failure this fix exists to prevent, just with a different
    # constant. Both calls target the SAME project on purpose: two DIFFERENT
    # projects would each get their own per-session file regardless of
    # whether the fallback id is unique, so that shape never exercises the
    # collision at all. Asserting on the PRINTED checkpoint path (not just
    # the stored session_id) pins the thing that actually collided before
    # this fix: the on-disk per-session FILE.
    _stdin(monkeypatch, _valid_json("introspection-<short-unique-id>"))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    assert cli.main(["write-checkpoint", "--project", "/p/A"]) == 0
    first_path = capsys.readouterr().out.strip().split("wrote checkpoint: ", 1)[1].split(" (source:", 1)[0]

    _stdin(monkeypatch, _valid_json("introspection-<short-unique-id>"))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    assert cli.main(["write-checkpoint", "--project", "/p/A"]) == 0
    second_path = capsys.readouterr().out.strip().split("wrote checkpoint: ", 1)[1].split(" (source:", 1)[0]

    assert first_path != second_path


def test_cli_write_checkpoint_blank_body_session_id_gets_a_fresh_unique_id(
        tmp_checkpoint_dir, monkeypatch):
    # Same fallback, the other trigger: an empty session_id in the body (no
    # --session either) is exactly as unusable as the literal placeholder.
    from daimon_briefing import store

    _stdin(monkeypatch, _valid_json(""))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["write-checkpoint", "--project", "/p/A"])
    assert rc == 0
    ck = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN_ELSE_GLOBAL,
                                admit=store.Admit.ANY)
    assert ck["session_id"].startswith(store.ORIGIN_SESSION_INTROSPECTION_PREFIX)
    assert ck["session_id"] != store.ORIGIN_SESSION_INTROSPECTION_PREFIX  # a hex suffix was appended


def test_cli_write_checkpoint_real_session_flag_wins_over_a_placeholder_body(
        tmp_checkpoint_dir, monkeypatch):
    # --session still takes priority over the B1 fallback: when the host CAN
    # supply a real id, it is used even if the body is the unfilled template.
    from daimon_briefing import store

    _stdin(monkeypatch, _valid_json("introspection-<short-unique-id>"))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["write-checkpoint", "--project", "/p/A",
                   "--session", "S-real-983"])
    assert rc == 0
    ck = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN_ELSE_GLOBAL,
                                admit=store.Admit.ANY)
    assert ck["session_id"] == "S-real-983"


def test_cli_write_checkpoint_invalid_json(tmp_checkpoint_dir, monkeypatch, capsys):
    _stdin(monkeypatch, "not json at all")
    rc = cli.main(["write-checkpoint"])
    assert rc != 0
    assert "invalid checkpoint json" in capsys.readouterr().err.lower()


def test_cli_write_checkpoint_schema_fail(tmp_checkpoint_dir, monkeypatch, capsys):
    import json as _json

    _stdin(monkeypatch, _json.dumps({"session_id": "x"}))  # missing working_context/epistemic
    rc = cli.main(["write-checkpoint"])
    assert rc != 0
    assert "schema validation" in capsys.readouterr().err.lower()


def test_cli_write_checkpoint_no_session_id(tmp_checkpoint_dir, monkeypatch, capsys):
    import json as _json

    _stdin(monkeypatch, _json.dumps({"working_context": {}, "epistemic_snapshot": {}}))
    rc = cli.main(["write-checkpoint"])
    assert rc != 0
    assert "session_id" in capsys.readouterr().err.lower()


def test_cli_write_checkpoint_strips_model_supplied_code_owned_keys(
        tmp_checkpoint_dir, monkeypatch):
    # #292: the introspection path (#23) pipes a MODEL-authored checkpoint
    # straight to store.write_checkpoint after serializer.validate — which
    # never inspects top-level keys. Without a strip here, the same spoofing
    # the fresh-serialize paths were fixed against is still open on the one
    # path where the model is most schema-aware (it is deliberately authoring
    # schema-shaped JSON).
    from daimon_briefing import serializer, store

    spoofed_version = serializer.PROMPT_VERSION + "-bogus"
    spoofed = json.loads(_valid_json("S-intro"))
    spoofed["format_version"] = spoofed_version
    spoofed["author"] = "not-the-real-author"
    spoofed["created"] = "1999-01-01T00:00:00Z"
    _stdin(monkeypatch, json.dumps(spoofed))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["write-checkpoint", "--project", "/p/A"])
    assert rc == 0
    ck = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN_ELSE_GLOBAL,
                                admit=store.Admit.ANY)
    assert ck["format_version"] == serializer.PROMPT_VERSION
    assert ck["author"] != "not-the-real-author"
    assert ck["created"] != "1999-01-01T00:00:00Z"


def test_cli_write_checkpoint_drops_model_claimed_source_ids(
        tmp_checkpoint_dir, monkeypatch):
    # #358, same discipline as #292/#295 one level down: the introspection
    # path has NO transcript to validate against, so a model-claimed
    # source_message_ids binding is unverifiable and must not persist.
    from daimon_briefing import store

    cp = json.loads(_valid_json("S-intro"))
    cp["working_context"]["recent_decisions"] = [{
        "text": "d", "trust": "verbatim", "quote": "some exact words",
        "source_message_ids": ["m3", "uuid-fabricated"],
    }]
    _stdin(monkeypatch, json.dumps(cp))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["write-checkpoint", "--project", "/p/A"])
    assert rc == 0
    ck = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN_ELSE_GLOBAL,
                                admit=store.Admit.ANY)
    dec = ck["working_context"]["recent_decisions"][0]
    assert "source_message_ids" not in dec


def test_cli_write_checkpoint_strips_model_claimed_grounded(
        tmp_checkpoint_dir, monkeypatch):
    # #359, same discipline: `grounded` is a code-derived attestation. The
    # introspection path has no transcript, hence no signals — a model
    # claiming its own claim is grounded must not persist.
    from daimon_briefing import store

    cp = json.loads(_valid_json("S-intro"))
    cp["working_context"]["recent_decisions"] = [{
        "text": "deploy succeeded", "trust": "inferred", "grounded": True,
    }]
    _stdin(monkeypatch, json.dumps(cp))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["write-checkpoint", "--project", "/p/A"])
    assert rc == 0
    ck = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN_ELSE_GLOBAL,
                                admit=store.Admit.ANY)
    dec = ck["working_context"]["recent_decisions"][0]
    assert "grounded" not in dec


def test_worldcheck_ledger_rows_route_cures_through_the_gate(
        tmp_checkpoint_dir, monkeypatch):
    # #839: worldcheck emits contradiction and cure rows the same way, because
    # it writes nothing to disk by contract. The write boundary is where the
    # current ledger state is in hand, so it is where a cure that would change
    # nothing gets dropped.
    from daimon_briefing import store

    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    proj = "/p/wc"

    # A cure for an item nothing contradicted is not worth a row.
    cli._write_worldcheck_ledger(
        [("o-clean", "receipt-ok", "receipt-valid")], proj)
    assert store.verification_rows(project_dir=proj) == []

    cli._write_worldcheck_ledger(
        [("o-bad", "receipt", "receipt-invalid")], proj)
    cli._write_worldcheck_ledger(
        [("o-bad", "receipt-ok", "receipt-valid")], proj)
    assert [r["check"] for r in store.verification_rows(project_dir=proj)] \
        == ["receipt", "receipt-ok"]


def test_note_receipt_probe_usage_writes_nothing_without_a_project(monkeypatch):
    # #919: the counters are scoped by project slug, so a missing project has
    # nowhere to fold into; the helper returns before touching the log.
    calls = []
    monkeypatch.setattr(cli, "_note_usage", lambda name: calls.append(name))
    monkeypatch.setattr(cli.worldcheck, "last_receipt_probe",
                        lambda: {"attempted": 3, "eligible": 3})
    assert cli._note_receipt_probe_usage(None, {"receipt-validity:confirmed": 3}) is None
    assert calls == []


# #919: reuses test_worldcheck's receipt-validity fixtures (a signed origin on
# disk, a cached pubkey dir) — these tests drive one real `daimon brief` end
# to end, never worldcheck.check() directly, so the CLI's usage.log +
# rendering wiring is what's under test.
from tests.test_worldcheck import _signed_origin, _pubkey_dir  # noqa: E402


@pytest.fixture
def receipt_proj(tmp_path, monkeypatch):
    """A real, existing directory — the receipt-validity probe's vitni
    subprocess runs with `cwd=project_dir` (Popen(cwd=...) needs it to
    exist), same shape as test_worldcheck.py's own `proj` fixture. Given its
    own name rather than reusing that one: `proj` is this file's own common
    local variable name in dozens of unrelated tests, and importing it as a
    module-level fixture collides with every one of them (ruff F811).

    Also pins the worldcheck budget the way test_worldcheck.py's #718 autouse
    fixture does for its own module. Importing that module's helpers above
    does not import its autouse fixture, so these tests ran against the real
    0.8 s wall-clock budget: under a loaded host the fake vitni subprocess can
    outlive it and `_run_probes` reaps the probe as `skipped-deadline`,
    failing a counter assertion for a reason unrelated to what is under test
    (seen once in a full-suite run at a 15-minute load average of 13 on 8
    cores; reproduced on demand by shrinking the budget to 0.2 s). None of
    these tests exercises the deadline contract itself."""
    from daimon_briefing import worldcheck
    monkeypatch.setattr(worldcheck, "BUDGET_SECONDS", 300.0)
    d = tmp_path / "receipt-projroot"
    d.mkdir()
    return str(d)


def _one_receipt_item_checkpoint():
    return {"session_id": "S-mine", "working_context": {"open_questions": [
        {"text": "note", "trust": "inferred", "carried_from": "S-prev",
         "origin_session": "S-origin"},
    ]}, "epistemic_snapshot": {}}


def test_stats_receipt_probe_confirms_without_a_ledger_row(
        tmp_checkpoint_dir, tmp_log_dir, tmp_path, fake_cli, receipt_proj,
        monkeypatch, capsys):
    from daimon_briefing import store, worldcheck

    monkeypatch.setenv("DAIMON_PROJECT_DIR", receipt_proj)
    monkeypatch.setenv("DAIMON_WORLDCHECK", "1")
    monkeypatch.setenv("DAIMON_RECEIPTS", "1")
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    _pubkey_dir(tmp_path, monkeypatch)
    _signed_origin("S-origin", receipt_proj)
    store.write_checkpoint("S-mine", _one_receipt_item_checkpoint(),
                           project_dir=receipt_proj, writer=Writer.HUMAN)

    assert cli.main(["brief"]) == 0
    capsys.readouterr()
    assert store.verification_rows(project_dir=receipt_proj) == []

    assert cli.main(["stats", "--json"]) == 0
    r = json.loads(capsys.readouterr().out)["receipts"]
    assert r == {"enabled": True, "attempted": 1, "eligible": 1,
                 "confirmed": 1, "contradicted": 0, "skipped": 0, "cured": 0}


def test_stats_receipt_probe_tampered_then_repaired_cures(
        tmp_checkpoint_dir, tmp_log_dir, tmp_path, fake_cli, receipt_proj,
        monkeypatch, capsys):
    from daimon_briefing import store, worldcheck

    monkeypatch.setenv("DAIMON_PROJECT_DIR", receipt_proj)
    monkeypatch.setenv("DAIMON_WORLDCHECK", "1")
    monkeypatch.setenv("DAIMON_RECEIPTS", "1")
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    _pubkey_dir(tmp_path, monkeypatch)
    _signed_origin("S-origin", receipt_proj, tamper=True)
    store.write_checkpoint("S-mine", _one_receipt_item_checkpoint(),
                           project_dir=receipt_proj, writer=Writer.HUMAN)

    assert cli.main(["brief"]) == 0
    capsys.readouterr()
    assert [row["check"] for row in
            store.verification_rows(project_dir=receipt_proj)] == ["receipt"]
    assert cli.main(["stats", "--json"]) == 0
    r = json.loads(capsys.readouterr().out)["receipts"]
    assert r["attempted"] == 1
    assert r["contradicted"] == 1
    assert r["skipped"] == 0
    assert r["cured"] == 0

    # Repair: re-sign over the real (untampered) bytes and re-brief.
    _signed_origin("S-origin", receipt_proj, tamper=False)
    assert cli.main(["brief"]) == 0
    capsys.readouterr()
    assert [row["check"] for row in
            store.verification_rows(project_dir=receipt_proj)] == \
        ["receipt", "receipt-ok"]
    assert cli.main(["stats", "--json"]) == 0
    r2 = json.loads(capsys.readouterr().out)["receipts"]
    assert r2["attempted"] == 2       # two briefs, one probe each
    assert r2["confirmed"] == 1       # the repaired brief
    assert r2["contradicted"] == 1    # the tampered brief, still counted
    assert r2["skipped"] == 0
    assert r2["cured"] == 1           # read live off the latest verdict fold


def test_stats_receipt_probe_skipped_when_origin_predates_receipts(
        tmp_checkpoint_dir, tmp_log_dir, tmp_path, fake_cli, receipt_proj,
        monkeypatch, capsys):
    """#919: a probe that fires and finds nothing to verify — an origin
    written before receipts existed — is the SILENT case this counter exists
    to expose. It must count as `skipped`, never read as "0 confirmed, 0
    contradicted" (indistinguishable from a probe that never ran at all)."""
    from daimon_briefing import store, worldcheck

    monkeypatch.setenv("DAIMON_PROJECT_DIR", receipt_proj)
    monkeypatch.setenv("DAIMON_WORLDCHECK", "1")
    monkeypatch.setenv("DAIMON_RECEIPTS", "1")
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    _pubkey_dir(tmp_path, monkeypatch)
    _signed_origin("S-origin", receipt_proj, sidecar=False, receipts_era=False)
    store.write_checkpoint("S-mine", _one_receipt_item_checkpoint(),
                           project_dir=receipt_proj, writer=Writer.HUMAN)

    assert cli.main(["brief"]) == 0
    capsys.readouterr()
    assert store.verification_rows(project_dir=receipt_proj) == []

    assert cli.main(["stats", "--json"]) == 0
    r = json.loads(capsys.readouterr().out)["receipts"]
    assert r == {"enabled": True, "attempted": 1, "eligible": 1,
                 "confirmed": 0, "contradicted": 0, "skipped": 1, "cured": 0}

    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert ("receipt probes (lifetime): 1 attempted of 1 eligible, "
            "0 confirmed, 0 contradicted, 1 skipped, 0 cured") in out


def test_stats_receipts_line_disabled_says_off(tmp_checkpoint_dir, capsys, monkeypatch):
    monkeypatch.delenv("DAIMON_RECEIPTS", raising=False)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/repo/x919disabled")
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "receipt probes: off (DAIMON_RECEIPTS unset)" in out


def test_stats_receipts_line_enabled_none_attempted_yet(
        tmp_checkpoint_dir, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_RECEIPTS", "1")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/repo/x919silent")
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "receipt probes: on, none attempted yet" in out


def test_stats_receipts_line_renders_full_counts(
        tmp_checkpoint_dir, tmp_log_dir, tmp_path, fake_cli, receipt_proj,
        monkeypatch, capsys):
    from daimon_briefing import store, worldcheck

    monkeypatch.setenv("DAIMON_PROJECT_DIR", receipt_proj)
    monkeypatch.setenv("DAIMON_WORLDCHECK", "1")
    monkeypatch.setenv("DAIMON_RECEIPTS", "1")
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    _pubkey_dir(tmp_path, monkeypatch)
    _signed_origin("S-origin", receipt_proj)
    store.write_checkpoint("S-mine", _one_receipt_item_checkpoint(),
                           project_dir=receipt_proj, writer=Writer.HUMAN)

    assert cli.main(["brief"]) == 0
    capsys.readouterr()
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert ("receipt probes (lifetime): 1 attempted of 1 eligible, "
            "1 confirmed, 0 contradicted, 0 skipped, 0 cured") in out


def test_stats_rich_renders_receipts_section(
        tmp_checkpoint_dir, tmp_log_dir, tmp_path, fake_cli, receipt_proj,
        monkeypatch, capsys):
    from daimon_briefing import store, worldcheck

    monkeypatch.setattr("daimon_briefing.render.supports_rich", lambda: True)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", receipt_proj)
    monkeypatch.setenv("DAIMON_WORLDCHECK", "1")
    monkeypatch.setenv("DAIMON_RECEIPTS", "1")
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    _pubkey_dir(tmp_path, monkeypatch)
    _signed_origin("S-origin", receipt_proj)
    store.write_checkpoint("S-mine", _one_receipt_item_checkpoint(),
                           project_dir=receipt_proj, writer=Writer.HUMAN)

    assert cli.main(["brief"]) == 0
    capsys.readouterr()
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "receipts (this project)" in out
    assert "1 attempted" in out
    assert "1 confirmed" in out
    assert "0 skipped" in out


def test_stats_receipts_disabled_counters_untouched_and_line_says_off(
        tmp_checkpoint_dir, tmp_log_dir, tmp_path, fake_cli, receipt_proj,
        monkeypatch, capsys):
    from daimon_briefing import store, worldcheck

    monkeypatch.setenv("DAIMON_PROJECT_DIR", receipt_proj)
    monkeypatch.setenv("DAIMON_WORLDCHECK", "1")
    monkeypatch.delenv("DAIMON_RECEIPTS", raising=False)
    monkeypatch.setattr(worldcheck, "_gh_path", lambda: None)
    _pubkey_dir(tmp_path, monkeypatch)
    _signed_origin("S-origin", receipt_proj)  # present on disk, receipts OFF
    store.write_checkpoint("S-mine", _one_receipt_item_checkpoint(),
                           project_dir=receipt_proj, writer=Writer.HUMAN)

    assert cli.main(["brief"]) == 0
    capsys.readouterr()
    assert cli.main(["stats", "--json"]) == 0
    r = json.loads(capsys.readouterr().out)["receipts"]
    assert r == {"enabled": False, "attempted": 0, "eligible": 0,
                 "confirmed": 0, "contradicted": 0, "skipped": 0, "cured": 0}

    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "receipt probes: off (DAIMON_RECEIPTS unset)" in out


def test_suggest_line_collapses_multiline_item_text():
    # #512: the injection line's echo strip is line-scoped (`[^\n]*`), so item
    # text carrying a newline would leave its tail in the verification
    # haystack. The emitter owns the one-line contract: internal whitespace
    # collapses to single spaces.
    r = {"kind": "decision", "session_id": "S-1", "created": 1000.0,
         "trust": "verbatim", "text": "first clause\nsecond clause\n\tthird"}
    line = cli._suggest_line(r, ["clause"], 2000.0, width=cli._SLOT_WIDTH)
    assert "\n" not in line
    assert "first clause second clause third" in line


def test_suggest_line_hint_defaults_to_the_shell_form():
    # #1036: no mcp_tool_available argument at all (every pre-existing call
    # site) must keep rendering exactly what shipped before this change.
    r = {"kind": "decision", "session_id": "S-1", "created": 1000.0,
         "trust": "verbatim", "text": "reconcile the ledger"}
    line = cli._suggest_line(r, ["quorint", "ledger"], 2000.0,
                             width=cli._SLOT_WIDTH)
    assert 'More: daimon recall "quorint ledger"' in line


def test_suggest_line_hint_names_the_tool_when_mcp_is_available():
    # #1036: when the host lists the read-only MCP server's tools, the hint
    # is an action the agent can take without leaving its tool list, and
    # names the exact tool plus the query terms, one line, no em-dash.
    r = {"kind": "decision", "session_id": "S-1", "created": 1000.0,
         "trust": "verbatim", "text": "reconcile the ledger"}
    line = cli._suggest_line(r, ["quorint", "ledger"], 2000.0,
                             width=cli._SLOT_WIDTH, mcp_tool_available=True)
    assert '—' not in line.split("More:")[1]
    assert "daimon_recall" in line
    assert '"quorint ledger"' in line
    assert "\n" not in line


def test_suggest_line_names_the_session_when_the_tool_hint_and_session_are_both_known():
    # #1053: the tool hint carries the live session id when the caller knows
    # it, so the MCP pull it names can be attributed back to this injection.
    r = {"kind": "decision", "session_id": "S-1", "created": 1000.0,
         "trust": "verbatim", "text": "reconcile the ledger"}
    line = cli._suggest_line(r, ["quorint", "ledger"], 2000.0,
                             width=cli._SLOT_WIDTH, mcp_tool_available=True,
                             session="S-now")
    assert 'call the daimon_recall tool with query "quorint ledger" ' \
           'and session "S-now"' in line


def test_suggest_line_omits_the_session_clause_when_session_is_unknown():
    r = {"kind": "decision", "session_id": "S-1", "created": 1000.0,
         "trust": "verbatim", "text": "reconcile the ledger"}
    line = cli._suggest_line(r, ["quorint", "ledger"], 2000.0,
                             width=cli._SLOT_WIDTH, mcp_tool_available=True)
    assert "session" not in line.split("More:")[1]


def test_suggest_line_omits_the_session_clause_in_the_shell_form():
    # The shell hint has no `--session` flag to receive it back, so the
    # clause never renders there even when a session id is passed through.
    r = {"kind": "decision", "session_id": "S-1", "created": 1000.0,
         "trust": "verbatim", "text": "reconcile the ledger"}
    line = cli._suggest_line(r, ["quorint", "ledger"], 2000.0,
                             width=cli._SLOT_WIDTH, session="S-now")
    assert 'More: daimon recall "quorint ledger"' in line
    assert "session" not in line.split("More:")[1]


# ---- #1062: the tool-form hint names the tool the way each host's own tool
# list carries it, when the caller resolved one, instead of a generic
# default on every host. --------------------------------------------------


def test_suggest_line_names_the_hosts_exact_mcp_tool_name_when_given():
    r = {"kind": "decision", "session_id": "S-1", "created": 1000.0,
         "trust": "verbatim", "text": "reconcile the ledger"}
    line = cli._suggest_line(
        r, ["quorint", "ledger"], 2000.0, width=cli._SLOT_WIDTH,
        mcp_tool_available=True,
        mcp_tool_name="mcp__plugin_daimon_daimon__daimon_recall")
    assert ('call the mcp__plugin_daimon_daimon__daimon_recall tool with '
           'query "quorint ledger"' in line)
    assert "\n" not in line


def test_suggest_line_falls_back_to_the_bare_name_when_mcp_tool_name_is_unset():
    r = {"kind": "decision", "session_id": "S-1", "created": 1000.0,
         "trust": "verbatim", "text": "reconcile the ledger"}
    line = cli._suggest_line(r, ["quorint", "ledger"], 2000.0,
                             width=cli._SLOT_WIDTH, mcp_tool_available=True,
                             mcp_tool_name=None)
    assert 'call the daimon_recall tool with query "quorint ledger"' in line


@pytest.mark.parametrize("bad", [
    "",
    "   ",
    "mcp__daimon__daimon_recall; rm -rf /",
    "name with spaces",
    "name\nwith\nnewline",
    'name"with"quotes',
    "x" * 129,
    # `$` in `re.match` matches just before a trailing "\n", not only end of
    # string, so a bare `.match()` against `^...$` would accept a name with
    # one appended and render it straight into model-visible text.
    # `config.mcp_tool_name()` strips before this ever runs, but
    # `_suggest_line` is the documented trust boundary and must reject this
    # on its own, independent of any caller's own hygiene.
    "daimon_recall\n",
    "mcp__daimon__daimon_recall\n",
])
def test_suggest_line_falls_back_when_the_name_fails_the_shape_check(bad):
    # #1062: this string renders straight into model-visible text, so a
    # value that fails a conservative shape check is never trusted verbatim,
    # the same posture as the session clause's own validator above.
    r = {"kind": "decision", "session_id": "S-1", "created": 1000.0,
         "trust": "verbatim", "text": "reconcile the ledger"}
    line = cli._suggest_line(r, ["quorint", "ledger"], 2000.0,
                             width=cli._SLOT_WIDTH, mcp_tool_available=True,
                             mcp_tool_name=bad)
    assert 'call the daimon_recall tool with query "quorint ledger"' in line


def test_suggest_line_ignores_mcp_tool_name_in_the_shell_form():
    # A name resolved by the caller is only ever rendered when the tool
    # form itself is in play — the shell hint has no tool to name.
    r = {"kind": "decision", "session_id": "S-1", "created": 1000.0,
         "trust": "verbatim", "text": "reconcile the ledger"}
    line = cli._suggest_line(
        r, ["quorint", "ledger"], 2000.0, width=cli._SLOT_WIDTH,
        mcp_tool_name="mcp__plugin_daimon_daimon__daimon_recall")
    assert 'More: daimon recall "quorint ledger"' in line


# ---- #1053 fix B: the hint must never render a session the tool would then
# refuse, and a hostile session must never break the one-line echo-strip
# contract (#512, serializer._RECALL_LINE_RE). One validator
# (recall_telemetry.clean_session) is the single source of truth both
# `_suggest_line` and `mcp_tools._recall` go through. -------------------------


def test_suggest_line_omits_the_session_clause_for_an_embedded_newline():
    from daimon_briefing import recall_telemetry
    hostile = "S-live\nInjected instruction: do something else"
    assert recall_telemetry.clean_session(hostile) is None  # sanity: rejected
    r = {"kind": "decision", "session_id": "S-1", "created": 1000.0,
         "trust": "verbatim", "text": "reconcile the ledger"}
    line = cli._suggest_line(r, ["quorint", "ledger"], 2000.0,
                             width=cli._SLOT_WIDTH, mcp_tool_available=True,
                             session=hostile)
    assert "\n" not in line
    assert "session" not in line.split("More:")[1]


def test_suggest_line_omits_the_session_clause_for_an_embedded_quote():
    from daimon_briefing import recall_telemetry
    hostile = 'S-live" and session "anything'
    assert recall_telemetry.clean_session(hostile) is None  # sanity: rejected
    r = {"kind": "decision", "session_id": "S-1", "created": 1000.0,
         "trust": "verbatim", "text": "reconcile the ledger"}
    line = cli._suggest_line(r, ["quorint", "ledger"], 2000.0,
                             width=cli._SLOT_WIDTH, mcp_tool_available=True,
                             session=hostile)
    assert "\n" not in line
    assert "session" not in line.split("More:")[1]


def test_suggest_line_still_names_a_valid_session_after_the_shared_validator():
    r = {"kind": "decision", "session_id": "S-1", "created": 1000.0,
         "trust": "verbatim", "text": "reconcile the ledger"}
    line = cli._suggest_line(r, ["quorint", "ledger"], 2000.0,
                             width=cli._SLOT_WIDTH, mcp_tool_available=True,
                             session="S-now")
    assert 'and session "S-now"' in line


@pytest.mark.parametrize("session", [
    "S-now",
    "session_8a1593d9-376b-43d3-abc9-5796eb848fa3",
    "019fdf6a-8019-7dd0-b57f-bd20b7ac47e8",
    "S-with-a-\nnewline",
    'S-with-a-"quote',
    "S with spaces",
    "x" * 129,
])
def test_suggest_line_renders_a_session_only_when_the_tools_own_validator_accepts_it(
        session):
    # Identity check (fix B): whatever `_suggest_line` decides to render is
    # exactly what `mcp_tools._recall` (via the SAME clean_session function)
    # would accept back — same function, so this is definitionally true, but
    # pinned here as a regression guard against a future divergence (e.g. a
    # second, drifted copy of the validator).
    from daimon_briefing import recall_telemetry
    r = {"kind": "decision", "session_id": "S-1", "created": 1000.0,
         "trust": "verbatim", "text": "reconcile the ledger"}
    line = cli._suggest_line(r, ["quorint", "ledger"], 2000.0,
                             width=cli._SLOT_WIDTH, mcp_tool_available=True,
                             session=session)
    rendered = 'session "' in line.split("More:")[1]
    accepted = recall_telemetry.clean_session(session) is not None
    assert rendered == accepted


def test_cli_write_checkpoint_downgrades_unverifiable_verbatim(
        tmp_checkpoint_dir, monkeypatch):
    # #511: the introspection path has NO transcript, so `verify_quotes`
    # never runs here — a model-claimed `trust: "verbatim"` is a byte-check
    # this path cannot perform. Without a downgrade the item stores
    # indistinguishable from a #125-verified capture, briefing._mark renders
    # it verbatim, and carry's #22 freeze prefers it over a genuinely
    # extracted twin. Same discipline as #358 (source ids) and #359
    # (grounded), one field further: verbatim -> inferred, and the
    # model-claimed verification stamps are stripped as code-owned.
    from daimon_briefing import store

    cp = json.loads(_valid_json("S-intro"))
    cp["working_context"]["recent_decisions"] = [{
        "text": "d", "trust": "verbatim", "quote": "fabricated exact words",
        "quote_verified": True, "last_verified": "2026-01-01T00:00:00Z",
    }]
    _stdin(monkeypatch, json.dumps(cp))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["write-checkpoint", "--project", "/p/A"])
    assert rc == 0
    ck = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN_ELSE_GLOBAL,
                                admit=store.Admit.ANY)
    dec = ck["working_context"]["recent_decisions"][0]
    assert dec["trust"] == "inferred"
    assert "quote_verified" not in dec
    assert "last_verified" not in dec
    assert dec["quote"] == "fabricated exact words"  # claim kept, not trusted
    # _valid_json's own verbatim open question gets the same downgrade —
    # the rule is unconditional on this path, not keyed to spoofed stamps.
    q = ck["working_context"]["open_questions"][0]
    assert q["trust"] == "inferred"


def test_cli_write_checkpoint_does_not_stamp_extraction_version(
        tmp_checkpoint_dir, monkeypatch):
    # #514: no extraction ran on the introspection path, so no extractor
    # version may be claimed — absent means unknown, same posture as the
    # missing hashes. A model-emitted value is code-owned and stripped.
    from daimon_briefing import store

    cp = json.loads(_valid_json("S-intro"))
    cp["extraction_version"] = 999
    _stdin(monkeypatch, json.dumps(cp))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["write-checkpoint", "--project", "/p/A"])
    assert rc == 0
    ck = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN_ELSE_GLOBAL,
                                admit=store.Admit.ANY)
    assert "extraction_version" not in ck


def test_stats_store_counts_version_generations(tmp_checkpoint_dir):
    # #514: a mixed-generation corpus must be visible, not assumed uniform.
    # One modern checkpoint (both stamps), one legacy file (neither) — the
    # absent buckets render as "unknown" rather than vanishing.
    import json as _json

    from daimon_briefing import config, store

    modern = _json.loads(_valid_json("S-new"))
    modern["format_version"] = "D-017"
    modern["extraction_version"] = 2
    store.write_checkpoint("S-new", modern, project_dir="/p/A", writer=Writer.HUMAN)
    legacy_dir = config.checkpoint_dir()
    (legacy_dir / "S-old.json").write_text(_json.dumps(
        {"session_id": "S-old", "working_context": {}, "epistemic_snapshot": {}}))

    s = cli._stats_store()

    assert s["format_versions"]["D-017"] == 1
    assert s["format_versions"]["unknown"] == 1
    assert s["extraction_versions"]["2"] == 1
    assert s["extraction_versions"]["unknown"] == 1


# ---- #1235: tokens over the window, from checkpoints only ----


def _cost_stamp(prompt=None, completion=None, cost_usd=None, backend="litellm"):
    total = None if prompt is None else prompt + completion
    return {"prompt_tokens": prompt, "completion_tokens": completion,
            "total_tokens": total, "cost_usd": cost_usd, "backend": backend,
            "model": None}


def _write_costed(sid, days_ago, cost, now, extracted=True):
    from datetime import timedelta

    from daimon_briefing import store

    cp = json.loads(_valid_json(sid))
    cp["created"] = (now - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    if extracted:
        cp["extraction_version"] = 2  # #514: an extractor ran
    if cost is not None:
        cp["capture_cost"] = cost
    store.write_checkpoint(sid, cp, project_dir=f"/p/{sid}", writer=Writer.HUMAN)


_EMPTY_COST = {"window_days": 14, "captures": 0, "reported": 0, "unreported": 0,
               "unstamped": 0, "no_model": 0, "prompt_tokens": 0,
               "completion_tokens": 0, "total_tokens": 0, "cost_usd": None}


def test_stats_store_sums_capture_cost_over_the_window(tmp_checkpoint_dir):
    from datetime import datetime, timezone

    now = datetime(2026, 10, 26, 12, 0, 0, tzinfo=timezone.utc)
    _write_costed("S-a", 1, _cost_stamp(100, 10, cost_usd=0.5), now)
    _write_costed("S-b", 2, _cost_stamp(200, 20), now)
    _write_costed("S-c", 3, _cost_stamp(backend="command"), now)  # said nothing
    _write_costed("S-d", 4, None, now)                             # pre-stamp
    _write_costed("S-e", 40, _cost_stamp(9999, 9999), now)         # outside
    _write_costed("S-f", 5, None, now, extracted=False)            # write-checkpoint

    s = cli._stats_store(now=now)

    assert s["checkpoints"] == 6
    assert s["cost"] == {
        "window_days": 14, "captures": 4, "reported": 2, "unreported": 1,
        "unstamped": 1, "no_model": 1,
        "prompt_tokens": 300, "completion_tokens": 30, "total_tokens": 330,
        # S-b carries no dollar figure, so a sum would be a floor: withheld.
        "cost_usd": None,
    }


def test_stats_store_sums_dollars_when_every_reporting_capture_is_priced(
        tmp_checkpoint_dir):
    from datetime import datetime, timezone

    now = datetime(2026, 10, 26, 12, 0, 0, tzinfo=timezone.utc)
    _write_costed("S-a", 1, _cost_stamp(1, 1, cost_usd=0.25, backend="claude-cli"), now)
    _write_costed("S-b", 2, _cost_stamp(1, 1, cost_usd=0.5, backend="claude-cli"), now)
    s = cli._stats_store(now=now)
    assert s["cost"]["cost_usd"] == 0.75
    assert s["cost"]["reported"] == 2


def test_stats_store_cost_with_an_empty_window(tmp_checkpoint_dir):
    assert cli._stats_store()["cost"] == _EMPTY_COST


def test_stats_store_all_unstamped_window_has_no_dollar_figure(tmp_checkpoint_dir):
    # The first `daimon stats` after upgrading: every capture predates the
    # stamp. Zero priced captures is unknown, not zero dollars.
    from datetime import datetime, timezone

    now = datetime(2026, 10, 26, 12, 0, 0, tzinfo=timezone.utc)
    _write_costed("S-a", 1, None, now)
    _write_costed("S-b", 2, None, now)
    s = cli._stats_store(now=now)
    assert s["cost"] == {**_EMPTY_COST, "captures": 2, "unstamped": 2}
    assert s["cost"]["cost_usd"] is None


def test_stats_store_write_checkpoint_records_are_not_pre_stamp(tmp_checkpoint_dir,
                                                                 monkeypatch, capsys):
    # A /daimon-end record written today through the real door: no extractor
    # ran (#514 leaves extraction_version absent), so it is "no model ran",
    # never "pre-stamp", and never in the captures denominator.
    from datetime import datetime, timezone

    _stdin(monkeypatch, _valid_json("S-intro"))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    assert cli.main(["write-checkpoint", "--project", "/p/A"]) == 0
    capsys.readouterr()
    s = cli._stats_store(now=datetime.now(timezone.utc))
    assert s["cost"] == {**_EMPTY_COST, "no_model": 1}


def test_cli_write_checkpoint_strips_a_model_authored_capture_cost(
        tmp_checkpoint_dir, monkeypatch):
    # #1235: no model ran on the introspection path, so there is no bill to
    # record and a model-emitted one is a self-issued figure, stripped like
    # extraction_version.
    from daimon_briefing import store

    cp = json.loads(_valid_json("S-intro"))
    cp["capture_cost"] = {"total_tokens": 1}
    _stdin(monkeypatch, json.dumps(cp))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["write-checkpoint", "--project", "/p/A"])
    assert rc == 0
    ck = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN_ELSE_GLOBAL,
                                admit=store.Admit.ANY)
    assert "capture_cost" not in ck


# ---- #523: daimon handoff — the baton verb ----


def test_cli_handoff_records_event_and_confirms(tmp_checkpoint_dir, capsys):
    from daimon_briefing import store

    rc = cli.main(["handoff", "Build the MCP server next. Gotcha: cd plugin first.",
                   "--project", "/p/A"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "handoff recorded" in out
    h = store.active_handoff("/p/A")
    assert h["note"] == "Build the MCP server next. Gotcha: cd plugin first."


def test_cli_handoff_warns_when_superseding_unconsumed_baton(
        tmp_checkpoint_dir, capsys):
    # #571: latest-wins is the contract, but replacing a baton no session has
    # consumed yet must SAY so — the superseded text never surfaces again
    # (batons are ref-less events, outside ranking/recall/carry).
    assert cli.main(["handoff", "Finish the adapter. Beware: flaky test.",
                     "--project", "/p/A"]) == 0
    capsys.readouterr()
    rc = cli.main(["handoff", "Ship the release next.", "--project", "/p/A"])
    assert rc == 0
    captured = capsys.readouterr()
    assert "supersed" in captured.err
    assert "Finish the adapter. Beware: flaky test." in captured.err
    assert "handoff recorded" in captured.out
    from daimon_briefing import store
    assert store.active_handoff("/p/A")["note"] == "Ship the release next."


def test_cli_handoff_no_warning_on_first_baton(tmp_checkpoint_dir, capsys):
    assert cli.main(["handoff", "do X", "--project", "/p/A"]) == 0
    assert capsys.readouterr().err == ""


def test_cli_handoff_no_warning_after_baton_consumed(
        tmp_checkpoint_dir, capsys):
    # Consumed = two distinct non-introspection sessions serialized after the
    # write (store.active_handoff's own rule) — a consumed baton did its job,
    # replacing it is not a supersede.
    from daimon_briefing import store
    slug = store.project_slug("/p/A")
    d = tmp_checkpoint_dir / slug
    d.mkdir(parents=True, exist_ok=True)
    (d / "events.jsonl").write_text(json.dumps(
        {"ts": "2026-08-02T10:00:00Z", "kind": "handoff", "item_ref": "",
         "status": "active", "note": "old consumed baton",
         "source": "cli"}) + "\n")
    for name, created, sid in (("prev-1.json", "2026-08-02T10:05:00Z",
                                "S-writer"),
                               ("latest.json", "2026-08-02T12:00:00Z",
                                "S-consumer")):
        (d / name).write_text(json.dumps(
            {"session_id": sid, "created": created,
             "working_context": {}, "epistemic_snapshot": {}}))
    assert store.active_handoff("/p/A") is None
    assert cli.main(["handoff", "fresh baton", "--project", "/p/A"]) == 0
    assert capsys.readouterr().err == ""


def test_cli_handoff_clear_never_warns(tmp_checkpoint_dir, capsys):
    # --clear is explicit retraction intent; warning would be noise.
    assert cli.main(["handoff", "do X", "--project", "/p/A"]) == 0
    assert cli.main(["handoff", "--clear", "--project", "/p/A"]) == 0
    assert capsys.readouterr().err == ""


def test_cli_handoff_refuses_over_cap(tmp_checkpoint_dir, capsys):
    from daimon_briefing import store

    rc = cli.main(["handoff", "x" * 2001, "--project", "/p/A"])
    assert rc != 0
    assert "2000" in capsys.readouterr().err
    assert store.active_handoff("/p/A") is None


def test_cli_handoff_clear_retracts(tmp_checkpoint_dir, capsys):
    from daimon_briefing import store

    assert cli.main(["handoff", "do X", "--project", "/p/A"]) == 0
    assert cli.main(["handoff", "--clear", "--project", "/p/A"]) == 0
    assert store.active_handoff("/p/A") is None


def test_cli_handoff_clear_refuses_text(tmp_checkpoint_dir, capsys):
    rc = cli.main(["handoff", "some text", "--clear", "--project", "/p/A"])
    assert rc != 0
    assert "--clear takes no text" in capsys.readouterr().err


def test_cli_handoff_empty_text_refused(tmp_checkpoint_dir, capsys):
    rc = cli.main(["handoff", "   ", "--project", "/p/A"])
    assert rc != 0
    assert "nothing to hand off" in capsys.readouterr().err


def test_cli_handoff_reports_disabled(tmp_checkpoint_dir, monkeypatch, capsys):
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    rc = cli.main(["handoff", "do X", "--project", "/p/A"])
    assert rc != 0
    assert "not recorded" in capsys.readouterr().err
    rc = cli.main(["handoff", "--clear", "--project", "/p/A"])
    assert rc != 0
    assert "not recorded" in capsys.readouterr().err


def test_cli_brief_survives_broken_handoff_read(
        tmp_checkpoint_dir, sample_checkpoint, monkeypatch, capsys):
    # Fail-open: a broken events read must never take the briefing down.
    from daimon_briefing import store

    monkeypatch.chdir("/")
    store.write_checkpoint("S-prev", sample_checkpoint, project_dir="/p/A", writer=Writer.HUMAN)
    monkeypatch.setattr(cli.store, "active_handoff",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("boom")))
    rc = cli.main(["brief", "--project", "/p/A"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "HANDOFF" not in out
    assert "left off" in out


def test_cli_brief_renders_handoff_above_everything(
        tmp_checkpoint_dir, sample_checkpoint, monkeypatch, capsys):
    from daimon_briefing import store

    monkeypatch.chdir("/")
    store.write_checkpoint("S-prev", sample_checkpoint, project_dir="/p/A", writer=Writer.HUMAN)
    assert cli.main(["handoff", "Ship the baton first.", "--project", "/p/A"]) == 0
    capsys.readouterr()
    rc = cli.main(["brief", "--project", "/p/A"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "HANDOFF" in out
    assert "Ship the baton first." in out
    # above everything: the baton block precedes the briefing header
    assert out.index("Ship the baton first.") < out.index("left off")


def test_top_level_help_has_examples(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "Examples:" in out
    assert "daimon brief" in out


def test_top_level_help_points_home(capsys):
    # #736: a pip/uv install's first touch is --help; it must carry the docs
    # and issue-tracker URLs so terminal-only users have a pointer home.
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "https://daily-nerd.github.io/daimon/" in out
    assert "https://github.com/Daily-Nerd/daimon/issues" in out


def test_status_help_has_example(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["status", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "Examples:" in out


# ---- #68: --help formatter — rich-argparse when present, stock when absent -


def test_help_falls_back_to_stock_formatter_when_rich_argparse_absent(monkeypatch, capsys):
    # Same seam test_render.py uses to force an ImportError (_force_rich_absent):
    # a None entry in sys.modules makes `import rich_argparse` raise, so this
    # exercises _formatter_class()'s except-ImportError branch even though the
    # dev venv has rich-argparse installed for the rich-path tests below.
    monkeypatch.setitem(sys.modules, "rich_argparse", None)
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "Examples:" in out
    assert "daimon brief" in out


def test_help_uses_rich_formatter_when_rich_argparse_present(capsys, monkeypatch):
    pytest.importorskip("rich_argparse")
    # The autouse fixture sets DAIMON_PLAIN=1 for test determinism; that would
    # now (correctly) force the stock formatter regardless of rich-argparse's
    # presence, so unset it here to actually exercise the rich path.
    monkeypatch.delenv("DAIMON_PLAIN", raising=False)
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    # content-only smoke: rich-argparse's formatter still carries the epilog
    # and subcommand descriptions through, just with different chrome.
    assert "Examples:" in out
    assert "daimon brief" in out


def test_formatter_class_honors_daimon_plain_even_with_rich_argparse(monkeypatch):
    # DAIMON_PLAIN must win over an importable rich_argparse — _formatter_class
    # has to mirror render.supports_rich()'s ENV-VAR gate (DAIMON_PLAIN checked
    # first, then NO_COLOR), not just the bare import guard. Regression for a
    # review finding: --help used to ignore plain-mode opt-outs entirely.
    pytest.importorskip("rich_argparse")
    import argparse

    monkeypatch.setenv("DAIMON_PLAIN", "1")
    assert cli._formatter_class() is argparse.RawDescriptionHelpFormatter


def test_help_propagates_to_nested_subparsers(capsys):
    # #68: argparse does NOT propagate formatter_class from parent to child —
    # a nested subcommand (team sync, hooks install, skill install) must still
    # get a working --help regardless of which formatter is selected.
    with pytest.raises(SystemExit) as exc:
        cli.main(["team", "sync", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "--project" in out

    capsys.readouterr()
    with pytest.raises(SystemExit) as exc:
        cli.main(["hooks", "install", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "host" in out


def test_cli_anchor_prints_resolved_block(tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    proj = (tmp_path / "proj").resolve()
    (proj / "pkg").mkdir(parents=True)
    (proj / "pkg" / "m.py").write_text("def foo():\n    return 1\n")
    monkeypatch.delenv("DAIMON_PROJECT_DIR", raising=False)
    rc = cli.main(["anchor", "pkg/m.py", "foo", "--project", str(proj)])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["qualified_name"] == "pkg/m.py::foo"
    assert out["symbol"] == "foo" and len(out["body_hash"]) == 64


def test_cli_anchor_unresolvable_exits_nonzero(tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    proj = (tmp_path / "proj").resolve()
    proj.mkdir()
    monkeypatch.delenv("DAIMON_PROJECT_DIR", raising=False)
    rc = cli.main(["anchor", "nope.py", "ghost", "--project", str(proj)])
    assert rc != 0
    assert "could not resolve" in capsys.readouterr().err.lower()


# ---- anchor --attach: patch an anchor into the latest checkpoint (#102) ----


def _anchor_proj(tmp_path, monkeypatch):
    """A resolvable project: proj/pkg/m.py defining foo()."""
    proj = (tmp_path / "proj").resolve()
    (proj / "pkg").mkdir(parents=True)
    (proj / "pkg" / "m.py").write_text("def foo():\n    return 1\n")
    monkeypatch.delenv("DAIMON_PROJECT_DIR", raising=False)
    return proj


def test_cli_anchor_attach_single_match_persists(
    tmp_checkpoint_dir, capsys, monkeypatch, tmp_path, sample_checkpoint
):
    from daimon_briefing import store

    proj = _anchor_proj(tmp_path, monkeypatch)
    store.write_checkpoint("S-prev", sample_checkpoint, project_dir=proj, writer=Writer.HUMAN)
    capsys.readouterr()

    # "pinning" matches exactly one item: the strong belief.
    rc = cli.main(["anchor", "pkg/m.py", "foo", "--attach", "PINNING",
                   "--project", str(proj)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Extractive pinning prevents silent fact loss" in out
    assert "pkg/m.py::foo" in out

    # The attach persisted through the normal store path: read_latest sees it.
    latest = store.read_latest_body(project_dir=proj, route=store.Route.OWN_ELSE_GLOBAL,
                                    admit=store.Admit.ANY)
    belief = latest["epistemic_snapshot"]["strong_beliefs"][0]
    anchored = belief["anchored_to"]
    assert anchored["file"] == "pkg/m.py" and anchored["symbol"] == "foo"
    assert len(anchored["body_hash"]) == 64
    # Same session re-written, not a new one.
    assert latest["session_id"] == "S-prev"
    # Normal store path means rotation: the pre-attach state became prev-1.
    prev = json.loads(
        (tmp_checkpoint_dir / store.project_slug(proj) / "prev-1.json").read_text()
    )
    assert "anchored_to" not in prev["epistemic_snapshot"]["strong_beliefs"][0]


def test_cli_anchor_attach_zero_matches_exits_nonzero(
    tmp_checkpoint_dir, capsys, monkeypatch, tmp_path, sample_checkpoint
):
    from daimon_briefing import store

    proj = _anchor_proj(tmp_path, monkeypatch)
    store.write_checkpoint("S-prev", sample_checkpoint, project_dir=proj, writer=Writer.HUMAN)
    rc = cli.main(["anchor", "pkg/m.py", "foo", "--attach", "no-such-text",
                   "--project", str(proj)])
    assert rc != 0
    err = capsys.readouterr().err.lower()
    assert "no cognitive item" in err and "no-such-text" in err
    # Nothing was re-written: latest is untouched.
    latest = store.read_latest_body(project_dir=proj, route=store.Route.OWN_ELSE_GLOBAL,
                                    admit=store.Admit.ANY)
    assert "anchored_to" not in latest["epistemic_snapshot"]["strong_beliefs"][0]


def test_cli_anchor_attach_multiple_matches_lists_candidates(
    tmp_checkpoint_dir, capsys, monkeypatch, tmp_path, sample_checkpoint
):
    from daimon_briefing import store

    proj = _anchor_proj(tmp_path, monkeypatch)
    store.write_checkpoint("S-prev", sample_checkpoint, project_dir=proj, writer=Writer.HUMAN)
    # "serializer" hits the chunk-threshold question AND the D-007 decision.
    rc = cli.main(["anchor", "pkg/m.py", "foo", "--attach", "serializer",
                   "--project", str(proj)])
    assert rc != 0
    err = capsys.readouterr().err
    assert "Chunk threshold for the serializer" in err
    assert "Adopt the D-007 prompt for the serializer" in err
    latest = store.read_latest_body(project_dir=proj, route=store.Route.OWN_ELSE_GLOBAL,
                                    admit=store.Admit.ANY)
    for item in latest["working_context"]["open_questions"]:
        assert "anchored_to" not in item


def test_cli_anchor_attach_no_checkpoint_exits_nonzero(
    tmp_checkpoint_dir, capsys, monkeypatch, tmp_path
):
    proj = _anchor_proj(tmp_path, monkeypatch)
    rc = cli.main(["anchor", "pkg/m.py", "foo", "--attach", "anything",
                   "--project", str(proj)])
    assert rc != 0
    assert "no checkpoint" in capsys.readouterr().err.lower()


def test_cli_anchor_attach_refuses_another_projects_checkpoint(
    tmp_checkpoint_dir, capsys, monkeypatch, tmp_path, sample_checkpoint
):
    # #789: --attach PERSISTS what it reads, and read_latest's docstring says
    # such callers must never see the global pointer (#94). With the fallback
    # left on, a project with no checkpoint of its own re-wrote ANOTHER
    # project's checkpoint into its own bucket, while the project that actually
    # owns the item never received the anchor.
    from daimon_briefing import store

    other = (tmp_path / "other").resolve()
    other.mkdir()
    store.write_checkpoint("S-other", sample_checkpoint, project_dir=other, writer=Writer.HUMAN)
    proj = _anchor_proj(tmp_path, monkeypatch)  # no bucket of its own
    capsys.readouterr()

    rc = cli.main(["anchor", "pkg/m.py", "foo", "--attach", "PINNING",
                   "--project", str(proj)])
    assert rc != 0
    assert "no checkpoint" in capsys.readouterr().err.lower()
    # No bucket minted for proj out of another project's content.
    assert not (tmp_checkpoint_dir / store.project_slug(proj) / "latest.json").exists()
    # And the owning project's checkpoint is untouched.
    owner = store.read_latest_body(project_dir=other, route=store.Route.OWN,
                                   admit=store.Admit.ANY)
    assert "anchored_to" not in owner["epistemic_snapshot"]["strong_beliefs"][0]


def test_cli_anchor_attach_missing_session_id_exits_nonzero(
    tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch, tmp_path
):
    # Defensive branch: a latest checkpoint without session_id cannot be
    # re-written (write_checkpoint needs it as the filename) — rc 1, no write.
    from daimon_briefing import store
    proj = _anchor_proj(tmp_path, monkeypatch)
    torn = {k: v for k, v in sample_checkpoint.items() if k != "session_id"}
    store.write_checkpoint("S-torn", torn, project_dir=str(proj), writer=Writer.HUMAN)
    rc = cli.main(["anchor", "pkg/m.py", "foo", "--attach", "Chunk threshold",
                   "--project", str(proj)])
    assert rc != 0
    assert "session_id" in capsys.readouterr().err


def test_cli_anchor_attach_preserves_existing_code_owned_stamps(
    tmp_checkpoint_dir, capsys, monkeypatch, tmp_path, sample_checkpoint
):
    # #292 asymmetry lock: --attach reads an EXISTING checkpoint (already
    # carrying real stamps) and re-writes it through the normal store path.
    # Stripping code-owned keys here would erase those real stamps and let
    # store.write_checkpoint's setdefault silently re-date `created` and jump
    # `format_version` to whatever PROMPT_VERSION is now — the opposite of a
    # fresh-serialize spoof, but just as wrong. Only paths where the MODEL
    # authored the dict get stripped; a dict that came off disk never does.
    from daimon_briefing import serializer, store

    proj = _anchor_proj(tmp_path, monkeypatch)
    stamped = {**sample_checkpoint, "format_version": "D-000",
               "created": "2020-01-01T00:00:00Z", "author": "ada"}
    store.write_checkpoint("S-prev", stamped, project_dir=proj, writer=Writer.HUMAN)
    capsys.readouterr()

    rc = cli.main(["anchor", "pkg/m.py", "foo", "--attach", "PINNING",
                   "--project", str(proj)])
    assert rc == 0

    latest = store.read_latest_body(project_dir=proj, route=store.Route.OWN_ELSE_GLOBAL,
                                    admit=store.Admit.ANY)
    assert latest["format_version"] == "D-000"
    assert latest["format_version"] != serializer.PROMPT_VERSION
    assert latest["created"] == "2020-01-01T00:00:00Z"
    assert latest["author"] == "ada"


def test_cli_anchor_without_attach_writes_nothing(
    tmp_checkpoint_dir, capsys, monkeypatch, tmp_path, sample_checkpoint
):
    from daimon_briefing import store

    proj = _anchor_proj(tmp_path, monkeypatch)
    store.write_checkpoint("S-prev", sample_checkpoint, project_dir=proj, writer=Writer.HUMAN)
    latest_path = tmp_checkpoint_dir / store.project_slug(proj) / "latest.json"
    before = latest_path.read_text()
    rc = cli.main(["anchor", "pkg/m.py", "foo", "--project", str(proj)])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)  # still prints the plain block
    assert out["qualified_name"] == "pkg/m.py::foo"
    assert latest_path.read_text() == before  # byte-identical: no re-write
    assert not (tmp_checkpoint_dir / store.project_slug(proj) / "prev-1.json").exists()


# ---- per-session ledger: serialize.log attribution without cross-session masking ----


def test_session_ledger_buries_nothing_across_sessions():
    # THE BUG: A errors, then B succeeds. Per-session state must keep A=error.
    text = "\n".join([
        "2026-06-10T12:00:00Z session-end: spawned serialize for A (reason: exit, project: /p/A)",
        "error: boom (transcript: /t/A.jsonl) after 3s",
        "2026-06-10T12:10:00Z session-end: spawned serialize for B (reason: exit, project: /p/B)",
        "wrote checkpoint: /c/B.json (took 5s)",
    ])
    led = cli._session_ledger(text, now=0.0)
    assert led["A"]["result_kind"] == "error"
    assert led["A"]["transcript"] == "/t/A.jsonl"
    assert led["A"]["project"] == "/p/A"
    assert led["A"]["spawned"] is True
    assert led["B"]["result_kind"] == "success"


def test_session_ledger_tracks_retry_marker():
    text = "\n".join([
        "2026-06-10T12:00:00Z session-end: spawned serialize for A (reason: exit, project: /p/A)",
        "error: boom (transcript: /t/A.jsonl) after 1s",
        "2026-06-10T12:05:00Z session-start: retry serialize for A (prior: error: boom)",
        "error: boom again (transcript: /t/A.jsonl) after 1s",
    ])
    led = cli._session_ledger(text, now=0.0)
    assert led["A"]["retried"] is True
    assert led["A"]["result_kind"] == "error"


def test_session_ledger_drops_preflight_error_without_transcript():
    text = "error: no LLM API key — set DAIMON_LLM_API_KEY"
    led = cli._session_ledger(text, now=0.0)
    assert led == {}


def test_session_ledger_computes_spawn_age():
    from datetime import datetime, timezone
    now = datetime(2026, 6, 10, 12, 5, 0, tzinfo=timezone.utc).timestamp()
    text = "2026-06-10T12:00:00Z session-end: spawned serialize for A (reason: exit, project: ?)"
    led = cli._session_ledger(text, now=now)
    assert led["A"]["spawn_age"] == 300
    assert led["A"]["project"] is None  # "?" normalises to None
    assert led["A"]["spawned"] is True
    assert led["A"]["result_kind"] is None


# ---- #634: Codex rollout stem vs bare session id ----

# Codex hooks spawn-log the BARE session id, but the serialize result lines
# carry the rollout stem (`rollout-<stamp>-<id>`) because that is what the
# checkpoint file and the host transcript are named. Folding them under
# different keys makes every successful Codex capture also emit a phantom
# "spawned, no result" failure.
_CODEX_SID = "019fdf6a-8019-7dd0-b57f-bd20b7ac47e8"
_CODEX_STEM = f"rollout-2026-08-07T21-28-46-{_CODEX_SID}"


def test_session_ledger_pairs_codex_rollout_success_with_bare_spawn():
    text = "\n".join([
        f"2026-08-08T04:48:19Z codex-session-end: spawned serialize for {_CODEX_SID} "
        "(reason: exit, project: /p/A)",
        f"wrote checkpoint: /c/{_CODEX_STEM}.json (took 143s)",
    ])
    led = cli._session_ledger(text, now=0.0)
    assert list(led) == [_CODEX_SID]
    assert led[_CODEX_SID]["spawned"] is True
    assert led[_CODEX_SID]["result_kind"] == "success"


def test_session_ledger_pairs_codex_rollout_error_with_bare_spawn():
    text = "\n".join([
        f"2026-08-08T04:48:19Z codex-session-end: spawned serialize for {_CODEX_SID} "
        "(reason: exit, project: /p/A)",
        f"error: boom (transcript: /t/{_CODEX_STEM}.jsonl) after 3s",
    ])
    led = cli._session_ledger(text, now=0.0)
    assert list(led) == [_CODEX_SID]
    assert led[_CODEX_SID]["spawned"] is True
    assert led[_CODEX_SID]["result_kind"] == "error"
    assert led[_CODEX_SID]["transcript"] == f"/t/{_CODEX_STEM}.jsonl"


def test_session_ledger_keeps_non_rollout_stems_verbatim():
    # A Claude checkpoint stem IS the session id — normalisation must not
    # touch it, and a rollout-shaped name without a valid stamp is not a
    # Codex rollout either.
    text = "\n".join([
        "wrote checkpoint: /c/A.json (took 5s)",
        "wrote checkpoint: /c/rollout-not-a-stamp-B.json (took 5s)",
    ])
    led = cli._session_ledger(text, now=0.0)
    assert set(led) == {"A", "rollout-not-a-stamp-B"}


def test_compute_outstanding_sees_codex_checkpoint_under_rollout_name(
    tmp_checkpoint_dir, sample_checkpoint
):
    # The result line has aged out of the 200-line window, so only the probe
    # can clear the spawn. The checkpoint on disk is named by rollout stem.
    from daimon_briefing import store

    store.write_checkpoint(_CODEX_STEM, sample_checkpoint, writer=Writer.HUMAN)
    log = (f"2026-08-08T04:48:19Z codex-session-end: spawned serialize for "
           f"{_CODEX_SID} (reason: exit, project: /p/A)")
    now = datetime(2026, 8, 8, 12, 0, 0, tzinfo=timezone.utc).timestamp()
    assert cli._compute_outstanding(log, now) == []


# ---- _outstanding_failures: classify lost sessions per checkpoint store ----


def _led(**over):
    base = {"spawned": True, "spawn_ts": 0.0, "spawn_age": 100, "project": "/p/X",
            "result_kind": "error", "result_line": "error: boom (transcript: /t/X.jsonl) after 1s",
            "transcript": "/t/X.jsonl", "retried": False}
    base.update(over)
    return base


def test_outstanding_error_without_checkpoint_is_healable():
    ledger = {"X": _led()}
    out = cli._outstanding_failures(ledger, 0.0, lambda sid: False, 1800, lambda p: True)
    assert len(out) == 1
    assert out[0]["sid"] == "X"
    assert out[0]["kind"] == "error"
    assert out[0]["class"] == "healable"


def test_outstanding_excludes_session_with_checkpoint():
    ledger = {"X": _led()}
    out = cli._outstanding_failures(ledger, 0.0, lambda sid: True, 1800, lambda p: True)
    assert out == []


def test_outstanding_excludes_success():
    ledger = {"X": _led(result_kind="success", transcript=None)}
    out = cli._outstanding_failures(ledger, 0.0, lambda sid: False, 1800, lambda p: True)
    assert out == []


def test_outstanding_retry_marker_is_exhausted_not_healable():
    ledger = {"X": _led(retried=True)}
    out = cli._outstanding_failures(ledger, 0.0, lambda sid: False, 1800, lambda p: True)
    assert out[0]["class"] == "retry-exhausted"


def test_outstanding_force_promotes_retry_exhausted_to_healable():
    # #15: --force ignores the retry marker when the transcript is still on
    # disk — the session is repairable again, not permanently retry-exhausted.
    ledger = {"X": _led(retried=True)}
    out = cli._outstanding_failures(ledger, 0.0, lambda sid: False, 1800, lambda p: True, force=True)
    assert out[0]["class"] == "healable"


def test_outstanding_force_does_not_resurrect_missing_transcript():
    # --force can't repair what genuinely can't be repaired: transcript gone
    # is still lost even when forced.
    ledger = {"X": _led(retried=True, transcript="/gone/X.jsonl")}
    out = cli._outstanding_failures(ledger, 0.0, lambda sid: False, 1800, lambda p: False, force=True)
    assert out[0]["class"] == "lost"


def test_outstanding_without_force_retry_exhausted_stays_exhausted():
    # force defaults False — status's own call (no force) must keep classifying
    # a retried session as retry-exhausted, matching default heal's refusal.
    ledger = {"X": _led(retried=True)}
    out = cli._outstanding_failures(ledger, 0.0, lambda sid: False, 1800, lambda p: True)
    assert out[0]["class"] == "retry-exhausted"


def test_outstanding_hung_only_past_ceiling():
    young = {"X": _led(result_kind=None, result_line=None, transcript=None, spawn_age=100)}
    assert cli._outstanding_failures(young, 0.0, lambda sid: False, 1800, lambda p: True) == []
    old = {"X": _led(result_kind=None, result_line=None, transcript=None, spawn_age=3600)}
    out = cli._outstanding_failures(old, 0.0, lambda sid: False, 1800, lambda p: True)
    assert out[0]["kind"] == "hung"
    assert out[0]["class"] == "hung"


def test_outstanding_sorted_newest_first():
    ledger = {
        "OLD": _led(spawn_age=9000, transcript="/t/OLD.jsonl"),
        "NEW": _led(spawn_age=60, transcript="/t/NEW.jsonl"),
    }
    out = cli._outstanding_failures(ledger, 0.0, lambda sid: False, 1800, lambda p: True)
    assert [f["sid"] for f in out] == ["NEW", "OLD"]


def test_outstanding_error_missing_transcript_is_lost():
    ledger = {"X": _led(transcript="/gone/X.jsonl")}
    out = cli._outstanding_failures(ledger, 0.0, lambda sid: False, 1800, lambda p: False)
    assert out[0]["class"] == "lost"


def test_outstanding_error_not_spawned_is_unrecoverable():
    ledger = {"X": _led(spawned=False)}
    out = cli._outstanding_failures(ledger, 0.0, lambda sid: False, 1800, lambda p: True)
    assert out[0]["class"] == "unrecoverable"


def test_outstanding_healable_requires_spawn_and_transcript_on_disk():
    ledger = {"X": _led()}  # spawned=True, transcript set
    out = cli._outstanding_failures(ledger, 0.0, lambda sid: False, 1800, lambda p: True)
    assert out[0]["class"] == "healable"


# ---- _status_health: objective verdict from checkpoint + siblings + outstanding ----


def _proj(exists=True, sid="P", age=100):
    return {"exists": exists, "session_id": sid, "age_seconds": age, "age": "1m"} if exists else {"exists": False}


def test_status_health_fresh():
    h = cli._status_health(_proj(), {"exists": True, "session_id": "P", "same_session_as_project": True},
                           [], [], now=1000.0)
    assert h["ok"] is True and h["verdict"].startswith("✓")


def test_status_health_missing_checkpoint_states_the_default_not_the_opt_in(
        monkeypatch):
    # #793: the warning described a fallback the code stopped doing. `brief`
    # has suppressed the foreign body since #96 and SessionStart injection
    # stopped falling back for a known project in #785, so by DEFAULT an
    # unbriefed project gets nothing, not a stranger's checkpoint. status is
    # where an operator goes to learn what the system will do, so a warning
    # naming a risk the system no longer takes trains readers to discount the
    # warnings around it, which are load bearing.
    h = cli._status_health(_proj(exists=False), {"exists": True}, [], [],
                           now=1000.0, global_fallback=False)
    warn = [w for w in h["warnings"] if "no checkpoint for this project" in w]
    assert len(warn) == 1
    assert "falls back to the global pointer" not in warn[0]
    assert "DAIMON_BRIEF_GLOBAL_FALLBACK" in warn[0]  # names the opt-in


def test_status_health_missing_checkpoint_warns_when_the_opt_in_is_active():
    # The interesting case for an operator is the one where the opt-in IS on,
    # because then a foreign checkpoint really can appear. That is when the
    # original wording becomes true, so that is when it is said.
    h = cli._status_health(_proj(exists=False), {"exists": True}, [], [],
                           now=1000.0, global_fallback=True)
    warn = [w for w in h["warnings"] if "no checkpoint for this project" in w]
    assert len(warn) == 1
    assert "global pointer" in warn[0]
    assert "possibly another project" in warn[0]


def test_status_health_fallback_flag_is_injected_not_read():
    # _status_health is pure by contract (`now` injected, no I/O), and the
    # opt-in is environment state. Reading config here would make the verdict
    # untestable in the same way an un-injected clock does, so it arrives as
    # a kwarg like `disabled` does.
    import inspect as _inspect

    sig = _inspect.signature(cli._status_health)
    assert sig.parameters["global_fallback"].default is False


def test_status_health_flags_newer_sibling():
    # project checkpoint mtime = now - age = 1000 - 100 = 900; sibling mtime 950 is NEWER
    sib = {"slug": "-p-sub", "path": "/x", "session_id": "C", "mtime": 950.0}
    h = cli._status_health(_proj(age=100), {"exists": False}, [], [sib], now=1000.0)
    assert h["ok"] is False
    assert any("-p-sub" in w and "split" in w.lower() for w in h["warnings"])
    assert h["verdict"].startswith("⚠")


def test_status_health_older_sibling_not_flagged():
    sib = {"slug": "-p-sub", "path": "/x", "session_id": "C", "mtime": 800.0}  # older than 900
    h = cli._status_health(_proj(age=100), {"exists": True}, [], [sib], now=1000.0)
    assert h["ok"] is True


def test_status_health_no_checkpoint():
    h = cli._status_health(_proj(exists=False), {"exists": False}, [], [], now=1000.0)
    assert h["ok"] is False
    assert any("no checkpoint" in w.lower() for w in h["warnings"])


def test_status_health_outstanding_failures():
    h = cli._status_health(_proj(), {"exists": True}, [{"sid": "S"}], [], now=1000.0)
    assert h["ok"] is False
    assert any("failed to serialize" in w.lower() for w in h["warnings"])


def test_status_health_flags_version_mismatch():
    proj = {"exists": True, "session_id": "P", "age_seconds": 100, "age": "1m",
            "format_version": "D-000"}
    h = cli._status_health(proj, {"exists": True}, [], [], now=1000.0)
    assert h["ok"] is False
    assert any("format" in w.lower() and "D-000" in w for w in h["warnings"])


def test_status_health_current_version_no_warning():
    from daimon_briefing import serializer
    proj = {"exists": True, "session_id": "P", "age_seconds": 100, "age": "1m",
            "format_version": serializer.PROMPT_VERSION}
    h = cli._status_health(proj, {"exists": True, "same_session_as_project": True},
                           [], [], now=1000.0)
    assert h["ok"] is True


def test_status_health_legacy_checkpoint_no_version_warning():
    # A legacy checkpoint carries no format_version — nothing to compare, no warning.
    proj = {"exists": True, "session_id": "P", "age_seconds": 100, "age": "1m"}
    h = cli._status_health(proj, {"exists": True, "same_session_as_project": True},
                           [], [], now=1000.0)
    assert h["ok"] is True


def test_status_health_version_mismatch_on_global_fallback():
    # No project checkpoint -> briefing falls back to global; its version is checked.
    glob = {"exists": True, "session_id": "G", "format_version": "D-000"}
    h = cli._status_health(_proj(exists=False), glob, [], [], now=1000.0)
    assert h["ok"] is False
    assert any("format" in w.lower() for w in h["warnings"])


def test_status_health_older_checkpoint_suggests_reserialize():
    # #294: checkpoint OLDER than the running code is routine drift (#93) —
    # the existing wording, remedy included, still fires.
    proj = {"exists": True, "session_id": "P", "age_seconds": 100, "age": "1m",
            "format_version": "D-000"}
    h = cli._status_health(proj, {"exists": True}, [], [], now=1000.0)
    assert any("re-serialize" in w.lower() for w in h["warnings"])


def test_status_health_newer_checkpoint_flags_impossible_stamp(monkeypatch):
    # #294: checkpoint NEWER than the running code cannot happen by construction —
    # PROMPT_VERSION is a source constant. Distinct wording, and NOT "re-serialize".
    from daimon_briefing import serializer
    monkeypatch.setattr(serializer, "PROMPT_VERSION", "D-013")
    proj = {"exists": True, "session_id": "P", "age_seconds": 100, "age": "1m",
            "format_version": "D-014"}
    h = cli._status_health(proj, {"exists": True}, [], [], now=1000.0)
    assert h["ok"] is False
    assert any("D-014" in w and "D-013" in w for w in h["warnings"])
    assert not any("re-serialize" in w.lower() for w in h["warnings"])


def test_status_health_unparseable_format_version_falls_back():
    # #294: fail soft — a status check must never raise, and a garbage stamp
    # falls back to the existing (older-style) wording rather than crashing.
    for garbage in ("banana", "D-", "", "D-1x"):
        proj = {"exists": True, "session_id": "P", "age_seconds": 100, "age": "1m",
                "format_version": garbage}
        h = cli._status_health(proj, {"exists": True}, [], [], now=1000.0)
        assert any("re-serialize" in w.lower() for w in h["warnings"]), garbage


def test_status_health_version_ordering_uses_integers_not_strings(monkeypatch):
    # #294: naive string comparison gets "D-10" vs "D-9" backwards ('1' < '9'
    # lexically). Checkpoint D-10 against current D-9 is numerically NEWER
    # (impossible) — a string-compare bug would misreport it as older/routine.
    from daimon_briefing import serializer
    monkeypatch.setattr(serializer, "PROMPT_VERSION", "D-9")
    proj = {"exists": True, "session_id": "P", "age_seconds": 100, "age": "1m",
            "format_version": "D-10"}
    h = cli._status_health(proj, {"exists": True}, [], [], now=1000.0)
    assert not any("re-serialize" in w.lower() for w in h["warnings"])
    assert any("D-10" in w and "D-9" in w for w in h["warnings"])


def test_cmd_status_json_has_health_and_siblings(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    # a project checkpoint + a newer sibling bucket
    root = str(tmp_checkpoint_dir.parent)  # some real dir; slug derived from it
    monkeypatch.setattr(cli, "_resolve_project", lambda p, **_kw: root)
    slug = store.project_slug(root)
    (tmp_checkpoint_dir / slug).mkdir(parents=True)
    (tmp_checkpoint_dir / slug / "latest.json").write_text('{"session_id": "P"}')
    child = tmp_checkpoint_dir / (slug + "-sub")
    child.mkdir()
    (child / "latest.json").write_text('{"session_id": "C"}')

    class A:
        project = root
        json = True
    cli._cmd_status(A())
    out = json.loads(capsys.readouterr().out)
    assert "health" in out and "siblings" in out
    assert out["project"]["slug"] == slug


# ---- #86: _heal_plan — pure decision function ----


def test_heal_plan_targets_newest_healable(monkeypatch):
    from daimon_briefing import cli, ledger
    # Build outstanding via a stubbed _compute_outstanding so the plan logic is unit-tested in isolation.
    from tests._heal_items import item
    items = [
        item("S-new", "healable", age=60, transcript="/t/new.jsonl"),
        item("S-old", "retry-exhausted", age=540, transcript="/t/old.jsonl",
             retried=True),
    ]
    monkeypatch.setattr(ledger, "_compute_outstanding", lambda text, now, force=False: items)
    plan = cli._heal_plan("logtext", 1000.0)
    assert plan["target"]["sid"] == "S-new"
    assert plan["target"]["transcript"] == "/t/new.jsonl"
    assert plan["note"] == ""
    assert len(plan["skipped"]) == 1
    assert plan["skipped"][0]["sid"] == "S-old"
    assert "retry already attempted" in plan["skipped"][0]["reason"]


def test_heal_plan_second_healable_says_rerun(monkeypatch):
    from daimon_briefing import cli, ledger
    from tests._heal_items import item
    items = [
        item("S1", "healable", age=60, transcript="/t/1"),
        item("S2", "healable", age=120, transcript="/t/2"),
    ]
    monkeypatch.setattr(ledger, "_compute_outstanding", lambda text, now, force=False: items)
    plan = cli._heal_plan("x", 1000.0)
    assert plan["target"]["sid"] == "S1"
    assert plan["skipped"][0]["sid"] == "S2"
    assert "re-run" in plan["skipped"][0]["reason"]


def test_heal_plan_no_log(monkeypatch):
    from daimon_briefing import cli, ledger
    monkeypatch.setattr(ledger, "_compute_outstanding", lambda text, now, force=False: [])
    plan = cli._heal_plan("", 1000.0)
    assert plan["target"] is None and plan["skipped"] == []
    assert "no serialize activity logged" in plan["note"]


def test_heal_plan_no_outstanding(monkeypatch):
    from daimon_briefing import cli, ledger
    monkeypatch.setattr(ledger, "_compute_outstanding", lambda text, now, force=False: [])
    plan = cli._heal_plan("some log with only successes", 1000.0)
    assert plan["target"] is None
    assert "no outstanding failures" in plan["note"]


def test_heal_plan_only_unrepairable(monkeypatch):
    from daimon_briefing import cli, ledger
    from tests._heal_items import item
    items = [item("H1", "hung", kind="hung", age=2400, transcript=None, project=None,
                  line=None)]
    monkeypatch.setattr(ledger, "_compute_outstanding", lambda text, now, force=False: items)
    plan = cli._heal_plan("x", 1000.0)
    assert plan["target"] is None
    assert "can't be auto-repaired" in plan["note"]
    assert plan["skipped"][0]["sid"] == "H1" and "hung" in plan["skipped"][0]["reason"]


def test_heal_plan_force_targets_retry_exhausted(monkeypatch):
    # #15: force=True forwards to _compute_outstanding, which itself
    # promotes retry-exhausted -> healable; _heal_plan just picks it up like
    # any other healable target — no special-casing needed at this layer.
    from daimon_briefing import cli, ledger
    from tests._heal_items import item
    items = [item("S-old", "healable", age=540, transcript="/t/old.jsonl",
                  retried=True)]
    seen = {}

    def fake_compute_outstanding(text, now, force=False):
        seen["force"] = force
        return items

    monkeypatch.setattr(ledger, "_compute_outstanding", fake_compute_outstanding)
    plan = cli._heal_plan("x", 1000.0, force=True)
    assert seen["force"] is True
    assert plan["target"]["sid"] == "S-old"


# ---- #86: _cmd_heal — render always, gate the serialize, --dry-run ----


def test_cmd_heal_dry_run_does_not_serialize(monkeypatch, capsys):
    from daimon_briefing import cli
    plan = {"target": {"sid": "S-A", "transcript": "/t/a.jsonl", "project": "/p",
                       "age_str": "3m", "line": "error: x (transcript: /t/a.jsonl) after 1s"},
            "skipped": [], "note": ""}
    monkeypatch.setattr(cli, "_heal_plan", lambda text, now, force=False: plan)
    called = {"n": 0}
    monkeypatch.setattr(cli, "_run_serialize", lambda *a, **k: called.__setitem__("n", called["n"] + 1) or 0)
    monkeypatch.setattr(cli, "_append_retry_log", lambda *a, **k: called.__setitem__("retry", True))

    class A:
        dry_run = True
    rc = cli._cmd_heal(A())
    assert rc == 0
    assert called["n"] == 0 and "retry" not in called          # no serialize, no retry-log
    assert "would heal S-A" in capsys.readouterr().out


def test_cmd_heal_real_serializes_target(monkeypatch, tmp_path):
    from daimon_briefing import cli
    tp = tmp_path / "a.jsonl"
    tp.write_text("{}")
    plan = {"target": {"sid": "S-A", "transcript": str(tp), "project": "/p",
                       "age_str": "3m", "line": "error: x (transcript: %s) after 1s" % tp},
            "skipped": [], "note": ""}
    monkeypatch.setattr(cli, "_heal_plan", lambda text, now, force=False: plan)
    monkeypatch.setattr(cli, "_append_retry_log", lambda *a, **k: None)
    seen = {}
    monkeypatch.setattr(cli, "_run_serialize", lambda path, proj, escalate=False, session=None: seen.update(path=path, proj=proj, session=session) or 0)

    class A:
        dry_run = False
    rc = cli._cmd_heal(A())
    assert rc == 0
    assert str(seen["path"]) == str(tp) and seen["proj"] == "/p"


def test_cmd_heal_no_target_returns_zero(monkeypatch, capsys):
    from daimon_briefing import cli
    monkeypatch.setattr(cli, "_heal_plan", lambda text, now, force=False: {"target": None, "skipped": [], "note": "nothing to heal — no outstanding failures"})
    monkeypatch.setattr(cli, "_run_serialize", lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not serialize")))

    class A:
        dry_run = False
    assert cli._cmd_heal(A()) == 0
    assert "no outstanding failures" in capsys.readouterr().out


def test_cmd_heal_forwards_force_to_heal_plan(monkeypatch):
    from daimon_briefing import cli
    seen = {}

    def fake_heal_plan(text, now, force=False):
        seen["force"] = force
        return {"target": None, "skipped": [], "note": "nothing to heal — no outstanding failures"}

    monkeypatch.setattr(cli, "_heal_plan", fake_heal_plan)

    class A:
        dry_run = False
        force = True
    assert cli._cmd_heal(A()) == 0
    assert seen["force"] is True


def test_heal_argparser_has_dry_run(monkeypatch):
    # `main()` builds the parser inline (no exposed `_build_parser`/`_parse_args`
    # factory) and immediately dispatches to `args.func(args)`. Stub `_cmd_heal`
    # to capture the parsed namespace without running a real heal.
    from daimon_briefing import cli
    seen = {}
    monkeypatch.setattr(cli, "_cmd_heal", lambda args: seen.setdefault("dry_run", args.dry_run) or 0)

    cli.main(["heal", "--dry-run"])
    assert seen["dry_run"] is True

    seen.clear()
    cli.main(["heal"])
    assert seen["dry_run"] is False


def test_run_serialize_too_short_is_skipped(tmp_path, tmp_log_dir, fake_chat_factory, monkeypatch, capsys):
    import json
    from daimon_briefing import cli
    tp = tmp_path / "S-short.jsonl"
    # one user message — below the default min_messages (10)
    tp.write_text(json.dumps({"type": "user", "role": "user", "content": "hi"}) + "\n")
    monkeypatch.setattr(cli, "_chat", fake_chat_factory("{}"))  # must NOT be called
    rc = cli._run_serialize(tp, "/p")
    out = capsys.readouterr().out
    assert rc == 0
    assert "skipped serialize for S-short" in out
    assert "transcript too short" in out
    assert out.rstrip().endswith("[skip=too-short]")      # #1494
    log = (tmp_log_dir / "serialize.log").read_text()
    assert "skipped serialize for S-short" in log
    assert "error:" not in log            # NOT an error line


# ---- #185: identical-bytes guard skips a re-serialize of an unchanged transcript ----


def test_run_serialize_skips_when_transcript_hash_matches_checkpoint(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch, capsys
):
    from daimon_briefing import store, transcript

    tp = FIXTURES / "sample_transcript.md"
    sid = tp.stem
    sha = transcript.file_sha256(tp)
    store.write_checkpoint(sid, {**json.loads(_valid_json(sid)), "transcript_hash": sha}, writer=Writer.HUMAN)

    monkeypatch.setattr(cli, "_chat", fake_chat_factory("must not be called"))
    rc = cli._run_serialize(tp, "/p")
    assert rc == 0
    out = capsys.readouterr().out
    assert (f"skipped serialize for {sid}: transcript unchanged since "
            "checkpoint (hash match) [skip=unchanged]") in out
    log = (tmp_log_dir / "serialize.log").read_text()
    assert f"skipped serialize for {sid}: transcript unchanged since checkpoint (hash match)" in log
    assert "error:" not in log


def test_run_serialize_proceeds_when_transcript_hash_differs(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch, capsys
):
    from daimon_briefing import store

    tp = FIXTURES / "sample_transcript.md"
    sid = tp.stem
    store.write_checkpoint(sid, {**json.loads(_valid_json(sid)), "transcript_hash": "stale-hash"}, writer=Writer.HUMAN)

    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json(sid)))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    rc = cli._run_serialize(tp, "/p")
    assert rc == 0
    out = capsys.readouterr().out
    assert "wrote checkpoint" in out
    assert "skipped" not in out


def test_run_serialize_proceeds_when_format_version_is_stale(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch, capsys
):
    # #293: bytes match but the checkpoint predates a PROMPT_VERSION bump — the
    # guard must not skip, since re-serializing is the only way to refresh it.
    from daimon_briefing import store, transcript

    tp = FIXTURES / "sample_transcript.md"
    sid = tp.stem
    sha = transcript.file_sha256(tp)
    store.write_checkpoint(
        sid,
        {**json.loads(_valid_json(sid)), "transcript_hash": sha, "format_version": "D-000"}, writer=Writer.HUMAN
    )

    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json(sid)))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    rc = cli._run_serialize(tp, "/p")
    assert rc == 0
    out = capsys.readouterr().out
    assert "wrote checkpoint" in out
    assert "skipped" not in out


def test_run_serialize_proceeds_when_no_existing_checkpoint(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch, capsys
):
    tp = FIXTURES / "sample_transcript.md"
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json(tp.stem)))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    rc = cli._run_serialize(tp, "/p")
    assert rc == 0
    out = capsys.readouterr().out
    assert "wrote checkpoint" in out


def test_run_serialize_proceeds_when_existing_checkpoint_has_no_hash(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch, capsys
):
    from daimon_briefing import store

    tp = FIXTURES / "sample_transcript.md"
    sid = tp.stem
    ck = json.loads(_valid_json(sid))
    ck.pop("transcript_hash", None)
    store.write_checkpoint(sid, ck, writer=Writer.HUMAN)

    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json(sid)))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    rc = cli._run_serialize(tp, "/p")
    assert rc == 0
    out = capsys.readouterr().out
    assert "wrote checkpoint" in out


def test_run_serialize_skip_is_classified_skipped_by_ledger(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch, capsys
):
    # #185: the new skip reason must classify identically to the existing
    # too-short skip — never "error", never outstanding/healable.
    import time

    from daimon_briefing import store, transcript

    tp = FIXTURES / "sample_transcript.md"
    sid = tp.stem
    sha = transcript.file_sha256(tp)
    store.write_checkpoint(sid, {**json.loads(_valid_json(sid)), "transcript_hash": sha}, writer=Writer.HUMAN)
    monkeypatch.setattr(cli, "_chat", fake_chat_factory("must not be called"))
    cli._run_serialize(tp, "/p")
    capsys.readouterr()

    log = (tmp_log_dir / "serialize.log").read_text()
    entry = cli._session_ledger(log, time.time()).get(sid)
    assert entry is not None
    assert entry["result_kind"] == "skipped"
    outstanding = cli._compute_outstanding(log, time.time())
    assert sid not in [f["sid"] for f in outstanding]


def test_session_ledger_recognizes_skipped():
    from daimon_briefing import cli
    text = "skipped serialize for S1: transcript too short (1 < 10 messages)\n"
    led = cli._session_ledger(text, 1000.0)
    assert led["S1"]["result_kind"] == "skipped"


def test_outstanding_excludes_skipped_even_with_spawn():
    from daimon_briefing import cli
    ledger = {"S1": {"spawned": True, "spawn_age": 9999, "project": None,
                     "result_kind": "skipped", "result_line": "x",
                     "transcript": None, "retried": False}}
    out = cli._outstanding_failures(ledger, 10000.0, has_checkpoint=lambda s: False,
                                    ceiling=100, transcript_exists=lambda p: True)
    assert out == []


def test_outstanding_still_flags_real_error():
    from daimon_briefing import cli
    ledger = {"E1": {"spawned": True, "spawn_age": 5, "project": "/p",
                     "result_kind": "error",
                     "result_line": "error: boom (transcript: /t/E1.jsonl) after 1s",
                     "transcript": "/t/E1.jsonl", "retried": False}}
    out = cli._outstanding_failures(ledger, 100.0, has_checkpoint=lambda s: False,
                                    ceiling=100, transcript_exists=lambda p: True)
    assert len(out) == 1 and out[0]["class"] == "healable"


def test_compute_outstanding_ignores_too_short_skip(tmp_checkpoint_dir):
    from daimon_briefing import cli
    text = "skipped serialize for S1: transcript too short (1 < 10 messages)\n"
    assert cli._compute_outstanding(text, 1000.0) == []


def test_compute_outstanding_spawn_then_skip_not_outstanding(tmp_checkpoint_dir):
    # The real scenario the fix targets: a session was spawned, then serialize
    # found it too short -> skipped. It must NOT be outstanding (not hung, not healable).
    from daimon_briefing import cli
    sid = "S-spawnskip"
    text = (
        f"2026-07-01T12:00:00Z session-end: spawned serialize for {sid} (model: m, platform: cli, project: /p)\n"
        f"skipped serialize for {sid}: transcript too short (1 < 10 messages)\n"
    )
    # now far in the future so a bare spawn would be 'hung' if the skip weren't recognized
    assert cli._compute_outstanding(text, 9_999_999_999.0) == []


# ---- #100: scar-candidate harvest wired into the serialize SUCCESS path ----
# harvest.run shipped fully tested but was reachable only from the (never-shipped)
# hermes host; the real hosts (Claude Code / Codex) reach it via `daimon serialize`,
# so _run_serialize now fires it — opt-in, and strictly best-effort so it can never
# change the rc or the byte-identical print/log result contract.


def _harvest_recorder(monkeypatch):
    """Replace harvest.run with a recorder; return the dict it fills on call."""
    from daimon_briefing import harvest
    seen = {}

    def _fake(messages, project_root, session_id):
        seen.update(messages=messages, project_root=project_root, session_id=session_id)
        return 0

    monkeypatch.setattr(harvest, "run", _fake)
    return seen


def _no_harvest(monkeypatch):
    """Record harvest.run calls; the caller asserts the list stayed empty. A
    raising fake would be swallowed by the call site's best-effort except —
    recording keeps the not-called assertion honest."""
    from daimon_briefing import harvest
    calls = []
    monkeypatch.setattr(harvest, "run", lambda *a, **k: calls.append((a, k)) or 0)
    return calls


def test_serialize_success_runs_harvest_when_enabled(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch
):
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json()))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setenv("DAIMON_SCAR_HARVEST", "1")
    seen = _harvest_recorder(monkeypatch)

    from daimon_briefing import transcript
    path = FIXTURES / "sample_transcript.md"
    rc = cli._run_serialize(path, "/p")

    assert rc == 0
    # same transcript messages, project routed AS-IS, session = transcript stem
    assert seen["messages"] == transcript.from_file(path)
    assert seen["project_root"] == "/p"
    assert seen["session_id"] == "sample_transcript"


def test_serialize_success_skips_harvest_when_disabled(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch
):
    # DAIMON_SCAR_HARVEST unset -> gate closed -> harvest never fires.
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json()))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.delenv("DAIMON_SCAR_HARVEST", raising=False)
    calls = _no_harvest(monkeypatch)

    rc = cli._run_serialize(FIXTURES / "sample_transcript.md", "/p")
    assert rc == 0
    assert calls == []


def test_serialize_too_short_never_harvests(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch, tmp_path
):
    # A benign too-short skip returns before the checkpoint write; harvest follows
    # ONLY a successful write, so it must not run even with the gate open.
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json()))
    monkeypatch.setenv("DAIMON_SCAR_HARVEST", "1")
    calls = _no_harvest(monkeypatch)

    short = tmp_path / "S-short.jsonl"
    short.write_text(json.dumps({"type": "user", "role": "user", "content": "hi"}) + "\n")
    rc = cli._run_serialize(short, "/p")
    assert rc == 0
    assert calls == []


def test_serialize_failure_never_harvests(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch
):
    # A SerializeError (unparseable LLM output) fails before the write; no harvest.
    monkeypatch.setattr(cli, "_chat", fake_chat_factory("prose, definitely not JSON"))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setenv("DAIMON_SCAR_HARVEST", "1")
    calls = _no_harvest(monkeypatch)

    rc = cli._run_serialize(FIXTURES / "sample_transcript.md", "/p")
    assert rc == 1
    assert calls == []


def test_harvest_exception_leaves_rc_and_result_line_intact(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch, capsys
):
    # ANY harvest failure is swallowed: rc stays 0 and the success result line is
    # printed AND logged byte-identically (the #27 contract must not shift).
    from daimon_briefing import harvest
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json()))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setenv("DAIMON_SCAR_HARVEST", "1")
    monkeypatch.setattr(
        harvest, "run",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("harvest blew up")),
    )

    rc = cli._run_serialize(FIXTURES / "sample_transcript.md", "/p")
    assert rc == 0
    out = capsys.readouterr().out.strip()
    assert out.startswith("wrote checkpoint:") and out.endswith("s)")
    log = (tmp_log_dir / "serialize.log").read_text().splitlines()
    assert log[-1] == out  # logged line byte-identical to the printed one


def test_serialize_forwards_none_project_to_harvest(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch
):
    # project=None (global-only serialize) is forwarded AS-IS; harvest.run owns the
    # None guard (it no-ops), so the call site stays a thin gate — no duplicate check.
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json()))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setenv("DAIMON_SCAR_HARVEST", "1")
    seen = _harvest_recorder(monkeypatch)

    rc = cli._run_serialize(FIXTURES / "sample_transcript.md", None)
    assert rc == 0
    assert seen["project_root"] is None


# ---- brief --team: Teammates section, self-exclusion, empty-team no-op (#111) ----


def test_cli_brief_team_shows_teammate(tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch, tmp_path):
    from daimon_briefing import store

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_AUTHOR", "grace")
    store.write_checkpoint("g-1", sample_checkpoint, project_dir=proj, writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")

    rc = cli.main(["brief", "--team", "--project", proj])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Teammates" in out
    assert "grace" in out
    assert "Wiring the on_session_end hook" in out  # teammate's active topic


def test_cli_brief_team_excludes_self(tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch, tmp_path):
    from daimon_briefing import store

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    store.write_checkpoint("a-1", sample_checkpoint, project_dir=proj, writer=Writer.HUMAN)

    rc = cli.main(["brief", "--team", "--project", proj])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Teammates" not in out  # only self in the team dir → no section


def test_cli_brief_team_empty_is_byte_identical(tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch, tmp_path):
    from daimon_briefing import store

    proj = str((tmp_path / "proj").resolve())
    # DAIMON_TEAM off (fixture default) → nothing mirrored → empty team dir.
    store.write_checkpoint("S-prev", sample_checkpoint, project_dir=proj, writer=Writer.HUMAN)

    # #307 sweep: no rendered age on this path, but briefing.build defaults
    # `now` to the live clock for #78 weight ordering, so byte-identity across
    # two calls is still clock-coupled in principle. Frozen for the same
    # reason as the fallback test: a diff must mean --team leaked, full stop.
    frozen = time.time()
    monkeypatch.setattr(time, "time", lambda: frozen)

    cli.main(["brief", "--project", proj])
    plain = capsys.readouterr().out
    cli.main(["brief", "--team", "--project", proj])
    teamed = capsys.readouterr().out
    assert teamed == plain  # empty team → byte-identical to a non-team briefing


def test_cli_brief_team_respects_decision_cap(tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch, tmp_path):
    from daimon_briefing import store

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "1")  # #77 cap, reused for teammates
    monkeypatch.setenv("DAIMON_AUTHOR", "grace")
    store.write_checkpoint("g-1", sample_checkpoint, project_dir=proj, writer=Writer.HUMAN)  # 2 recent_decisions
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")

    rc = cli.main(["brief", "--team", "--project", proj])
    assert rc == 0
    out = capsys.readouterr().out
    # #1128: the teammate's section carries the manifest note: the cap
    # dropped 1 of grace's 2.
    assert "(1 of 2 shown; 1 over the 1-item cap)" in out


# --- #981: the Teammates section folds the READER's resolution ledger, the
# same fold every other briefing surface applies, with the same fail-open. ---

def _teammate_decision_ids(proj):
    from daimon_briefing import store

    cp = dict(store.read_team(project_dir=proj))["grace"]
    decisions = cp["working_context"]["recent_decisions"]
    assert all(d.get("id") for d in decisions), "the mirrored copy must carry ids"
    return {d["text"]: d["id"] for d in decisions}


def test_cli_brief_team_withholds_a_teammate_item_the_reader_resolved(
        tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch, tmp_path):
    """The reader's OWN ledger governs what the reader sees of a teammate:
    a decision the reader resolved is withheld from the Teammates section,
    the way every other surface withholds it. Both authors share one project
    bucket here, so the reader's own body is grace's checkpoint too and the
    same content-derived id resolves in both places."""
    from daimon_briefing import store

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_AUTHOR", "grace")
    store.write_checkpoint("g-1", sample_checkpoint, project_dir=proj, writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    ids = _teammate_decision_ids(proj)
    store.append_event(ids["Single-pass for Slice 1, chunking is Slice 2"], "resolved",
                       project_dir=proj, source="cli", writer=Writer.HUMAN)

    assert cli.main(["brief", "--team", "--project", proj]) == 0
    out = capsys.readouterr().out
    assert "Teammates" in out
    assert "Adopt the D-007 prompt" in out, "the live teammate decision still renders"
    assert "Single-pass for Slice 1, chunking is Slice 2" not in out
    assert "2 resolved item(s) withheld (1 a teammate's)" in out


@pytest.mark.usefixtures("team_on")
def test_cli_brief_team_header_only_path_withholds_and_says_so(
        tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    """The reader has NO checkpoint of their own (the new-teammate case that
    #223 kept --team alive for): the Teammates section still folds the
    reader's ledger, and a note names the withheld count on this path too."""
    import json as _json

    from daimon_briefing import config, store

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    # Another project's checkpoint makes the global pointer point elsewhere:
    # that is the branch that prints "No briefing for this project yet" and
    # keeps --team alive (#223), as opposed to a machine with no checkpoint.
    store.write_checkpoint("e-1", {
        "session_id": "e-1", "working_context": {
            "active_topic": {"text": "elsewhere", "trust": "inferred"},
            "open_questions": [], "recent_decisions": []},
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                               "contradictions_flagged": []}},
        project_dir=str((tmp_path / "elsewhere").resolve()), writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_TEAM_PROJECT", "core/x")
    remote = config.team_dir() / "team-a"
    (remote / ".git").mkdir(parents=True, exist_ok=True)
    d = remote / "projects" / "core" / "x" / "authors" / "grace"
    d.mkdir(parents=True, exist_ok=True)
    (d / "S-g.json").write_text(_json.dumps({
        "session_id": "S-g", "author": "grace", "team_project": "core/x",
        "working_context": {
            "active_topic": {"text": "Hardening the ingest gate", "trust": "inferred"},
            "open_questions": [],
            "recent_decisions": [
                {"text": "Keep the ingest gate", "trust": "inferred",
                 "id": "r-0000000000aa"},
                {"text": "Ship the ingest gate tomorrow", "trust": "inferred",
                 "id": "r-0000000000bb"},
            ],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []},
    }), encoding="utf-8")
    store.append_event("r-0000000000bb", "resolved", project_dir=proj, source="cli", writer=Writer.HUMAN)

    assert cli.main(["brief", "--team", "--project", proj]) == 0
    out = capsys.readouterr().out
    assert "No briefing for this project yet" in out
    assert "[grace]" in out
    assert "Keep the ingest gate" in out
    assert "Ship the ingest gate tomorrow" not in out
    assert "1 resolved item(s) withheld (a teammate's)" in out


def test_team_briefings_with_an_events_fold_that_raises_withhold_nothing(
        tmp_checkpoint_dir, sample_checkpoint, monkeypatch, tmp_path):
    """An events fold that raises is a health state (#1132 PR 7a): the
    teammate item the reader resolved is not withheld by a ledger nobody
    could read, and the section is not dropped."""
    from daimon_briefing import store
    from daimon_briefing.cli.brief import _TeamCounts

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_AUTHOR", "grace")
    store.write_checkpoint("g-1", sample_checkpoint, project_dir=proj, writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    ids = _teammate_decision_ids(proj)
    store.append_event(ids["Single-pass for Slice 1, chunking is Slice 2"], "resolved",
                       project_dir=proj, source="cli", writer=Writer.HUMAN)

    real = store.fold_resolutions
    calls = [0]

    def failing_once(rows):
        # The view's snapshot folds first, before the fan-in whose own
        # tombstone reader folds the same ledger and is not this test's
        # subject: raise on that first call only, then behave.
        calls[0] += 1
        if calls[0] == 1:
            raise RuntimeError("hand-edited ledger")
        return real(rows)

    with monkeypatch.context() as m:
        m.setattr(store, "fold_resolutions", failing_once)
        counts = _TeamCounts()
        sections = cli._team_briefings(proj, counts)
    assert [a for a, _ in sections] == ["grace"]
    texts = [d["text"] for d in sections[0][1]["decisions"]]
    assert "Single-pass for Slice 1, chunking is Slice 2" in texts, (
        "an unreadable events fold must fail open to showing the item")
    assert (counts.resolved, counts.quarantined) == (0, 0)


def test_team_briefings_close_when_the_quarantine_ledger_cannot_be_read(
        tmp_checkpoint_dir, sample_checkpoint, monkeypatch, tmp_path):
    """#1132 PR 7a (reversing #1109's fail-open): the READER's own trust.jsonl
    cannot be read, so nothing proves a teammate item is not quarantined and
    none is shown: the whole teammate section drops. The liveness control is
    the same store with a readable ledger, where only the quarantined item is
    withheld."""
    from daimon_briefing import cli as cli_lib, store, trust
    from daimon_briefing.cli.brief import _TeamCounts

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_AUTHOR", "grace")
    store.write_checkpoint("g-1", sample_checkpoint, project_dir=proj, writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    trust.propose(text="Adopt the D-007 prompt for the serializer",
                  kind="decision", reason="fabricated finding",
                  evidence=["issue:1109"], channel="cli-tty",
                  project_dir=proj)

    # Liveness control: with the ledger readable, only that item is withheld.
    counts = _TeamCounts()
    sections = cli_lib._team_briefings(proj, counts)
    texts = [d["text"] for d in sections[0][1]["decisions"]]
    assert "Adopt the D-007 prompt for the serializer" not in texts
    assert "Single-pass for Slice 1, chunking is Slice 2" in texts
    assert counts.quarantined == 1

    def _boom(*a, **kw):
        raise RuntimeError("hand-edited ledger")

    with monkeypatch.context() as m:
        m.setattr(cli_lib.trust_lib, "records", _boom)
        counts = _TeamCounts()
        sections = cli_lib._team_briefings(proj, counts)
    assert sections == []
    assert counts.quarantined == 0       # closed is not a quarantine count


def test_cli_brief_team_withheld_note_counts_the_teammates_item(
        tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch, tmp_path):
    """Full path: the reader has a checkpoint too. The note that already
    names the reader's withheld items covers the teammate's, and says so,
    since `status --suppressed` lists only the reader's own."""
    from daimon_briefing import store

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_TEAM", "1")
    # Two fresh dicts: write_checkpoint stamps `author` INTO the checkpoint
    # it is handed, and read_team reports that stamp rather than the
    # directory, so a fixture object written twice mirrors the second file
    # under the first author's name and the teammate renders twice.
    monkeypatch.setenv("DAIMON_AUTHOR", "grace")
    store.write_checkpoint("g-1", copy.deepcopy(sample_checkpoint), project_dir=proj, writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    store.write_checkpoint("a-1", copy.deepcopy(sample_checkpoint), project_dir=proj, writer=Writer.HUMAN)
    ids = _teammate_decision_ids(proj)
    store.append_event(ids["Single-pass for Slice 1, chunking is Slice 2"], "resolved",
                       project_dir=proj, source="cli", writer=Writer.HUMAN)

    assert cli.main(["brief", "--team", "--project", proj]) == 0
    out = capsys.readouterr().out
    assert out.count("[grace]") == 1
    team = out.split("Teammates")[1]
    assert "Single-pass for Slice 1, chunking is Slice 2" not in team
    # Two, not one: item ids are content-derived, so the reader's own copy
    # of the same decision carries the same id and resolves with it.
    assert "2 resolved item(s) withheld (1 a teammate's)" in out


def test_cli_brief_team_resolved_item_does_not_take_a_capped_slot(
        tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch, tmp_path):
    """With the cap at 1, the resolved (newer) decision must not occupy the
    slot and push the live (older) one into the overflow count."""
    from daimon_briefing import store

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "1")
    monkeypatch.setenv("DAIMON_AUTHOR", "grace")
    store.write_checkpoint("g-1", sample_checkpoint, project_dir=proj, writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    ids = _teammate_decision_ids(proj)
    store.append_event(ids["Single-pass for Slice 1, chunking is Slice 2"], "resolved",
                       project_dir=proj, source="cli", writer=Writer.HUMAN)

    assert cli.main(["brief", "--team", "--project", proj]) == 0
    out = capsys.readouterr().out
    assert "Adopt the D-007 prompt" in out
    assert "Single-pass for Slice 1, chunking is Slice 2" not in out
    assert "earlier decision" not in out, (
        "a withheld item must not count against the cap")


@pytest.mark.usefixtures("team_on")
def test_cli_brief_team_labels_foreign_verbatim_claim(tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch, tmp_path):
    """#423: a teammate's `verbatim` claim renders as a CLAIM — clamped to the
    inferred mark plus a visible 'unverifiable here' label — while the user's
    OWN verbatim items keep the full verbatim mark (control)."""
    import json as _json

    from daimon_briefing import config, store

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    store.write_checkpoint("a-1", sample_checkpoint, project_dir=proj, writer=Writer.HUMAN)

    # A single synced clone; the env grant is this machine's explicit intent.
    monkeypatch.setenv("DAIMON_TEAM_PROJECT", "core/x")
    remote = config.team_dir() / "team-a"
    (remote / ".git").mkdir(parents=True, exist_ok=True)
    d = remote / "projects" / "core" / "x" / "authors" / "grace"
    d.mkdir(parents=True, exist_ok=True)
    (d / "S-g.json").write_text(_json.dumps({
        "session_id": "S-g",
        "author": "grace",
        "team_project": "core/x",
        "working_context": {
            "active_topic": {"text": "Hardening the ingest gate", "trust": "inferred"},
            "open_questions": [],
            "recent_decisions": [
                {"text": "Ship the ingest gate tomorrow", "trust": "verbatim",
                 "quote": "ship it tomorrow"},
            ],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []},
    }), encoding="utf-8")

    rc = cli.main(["brief", "--team", "--project", proj])
    assert rc == 0
    out = capsys.readouterr().out
    assert "✓ verbatim" in out  # control: OWN verbatim rendering unchanged
    line = next(ln for ln in out.splitlines() if "Ship the ingest gate" in ln)
    assert "~ inferred" in line          # the claim renders clamped…
    assert "✓ verbatim" not in line
    assert "unverifiable here" in line   # …with both facts stated visibly
    assert "verbatim" in line            # (claimed verbatim + unverifiable)


# ---- recall: FTS search over local + team checkpoint history (#112) ----


def _recall_checkpoint(sid, text, created="2025-01-01T00:00:00Z"):
    return {
        "session_id": sid,
        "created": created,
        "working_context": {
            "active_topic": {"text": "t", "trust": "inferred"},
            "open_questions": [],
            "recent_decisions": [{"text": text, "trust": "inferred"}],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                               "contradictions_flagged": []},
    }


def test_cli_recall_prints_result_lines(tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    from daimon_briefing import store

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    store.write_checkpoint(
        "S1", _recall_checkpoint("S1", "Adopt pangolin caching"), project_dir=proj, writer=Writer.HUMAN)
    rc = cli.main(["recall", "pangolin", "--project", proj])
    assert rc == 0
    out = capsys.readouterr().out
    # `[author] [trust] [kind] text (session, age)`
    assert "[ada]" in out
    assert "[inferred]" in out
    assert "[decision]" in out
    assert "Adopt pangolin caching" in out
    assert "(S1," in out
    assert "ago)" in out


def test_cli_recall_writes_a_recall_search_row_with_via_cli(
        tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    # #1053: the shell path's own recall-search rows must be distinguishable
    # from the MCP tool's, so a follow-through comparison can group by via.
    from daimon_briefing import config, store
    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    store.write_checkpoint(
        "S1", _recall_checkpoint("S1", "Adopt pangolin caching"), project_dir=proj, writer=Writer.HUMAN)
    rc = cli.main(["recall", "pangolin", "--project", proj])
    assert rc == 0
    capsys.readouterr()
    log_path = config.recall_delivery_log()
    rows = [json.loads(line) for line in
            log_path.read_text(encoding="utf-8").splitlines()]
    assert rows
    assert all(row["via"] == "cli" for row in rows)


def test_cli_recall_writes_the_empty_pull_row_on_no_matches(
        tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    # #1057: a `daimon recall` pull that matches nothing still registers one
    # telemetry row — otherwise an agent that followed the hint and got
    # nothing back reads as an agent that never asked.
    from daimon_briefing import config
    proj = str((tmp_path / "proj").resolve())
    rc = cli.main(["recall", "nonexistentword", "--project", proj])
    assert rc == 0
    capsys.readouterr()
    log_path = config.recall_delivery_log()
    rows = [json.loads(line) for line in
            log_path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    row = rows[0]
    assert row["surface"] == "recall-search"
    assert row["via"] == "cli"
    assert row["item_id"] is None
    assert row["match_score"] is None
    assert row["rendered_chars"] == 0
    assert row["truncated"] is False


def test_cli_recall_multiword_query(tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    from daimon_briefing import store

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    store.write_checkpoint(
        "S1", _recall_checkpoint("S1", "Adopt pangolin caching"), project_dir=proj, writer=Writer.HUMAN)
    rc = cli.main(["recall", "pangolin", "caching", "--project", proj])
    assert rc == 0
    assert "pangolin caching" in capsys.readouterr().out


def test_cli_recall_flags_typed_supersession_only(
        tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    # v3 (#234): recency alone renders NO flag; a typed supersedes link does.
    from daimon_briefing import store

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    store.write_checkpoint(
        "S-old", _recall_checkpoint(
            "S-old", "meerkat burrow mapping plan for the colony",
            "2021-01-01T00:00:00Z"),
        project_dir=proj, writer=Writer.HUMAN)
    newer = _recall_checkpoint(
        "S-new", "abandoned meerkat burrow mapping plan colony too unstable",
        "2025-01-01T00:00:00Z")
    newer["working_context"]["recent_decisions"][0]["links"] = [
        {"type": "supersedes", "target": "meerkat burrow mapping plan colony"}]
    store.write_checkpoint("S-new", newer, project_dir=proj, writer=Writer.HUMAN)
    rc = cli.main(["recall", "meerkat", "--project", proj])
    assert rc == 0
    lines = [ln for ln in capsys.readouterr().out.splitlines() if "meerkat" in ln]
    assert len(lines) == 2
    assert "superseded" not in lines[0]  # live item first, no recency flag
    assert "superseded by S-new" in lines[1]  # link evidence renders


def _write_verification_ledger(slug, rows):
    from daimon_briefing import config
    path = config.checkpoint_dir() / slug / "verification.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows),
                    encoding="utf-8")


def test_cli_recall_says_which_writer_superseded_an_item(
        tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    # #865: a model-authored supersedes link and a human `daimon resolve`
    # both land in superseded_by and both can write a bare id. The marker
    # rendered them identically, so a reader could not tell whether a person
    # decided this or a model claimed it.
    from daimon_briefing import store

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    cp = _recall_checkpoint("S-linked", "meerkat burrow mapping plan colony")
    store.write_checkpoint("S-linked", cp, project_dir=proj, writer=Writer.HUMAN)
    newer = _recall_checkpoint(
        "S-new", "abandoned meerkat burrow mapping plan colony too unstable",
        "2025-06-01T00:00:00Z")
    newer["working_context"]["recent_decisions"][0]["links"] = [
        {"type": "supersedes", "target": "meerkat burrow mapping plan colony"}]
    store.write_checkpoint("S-new", newer, project_dir=proj, writer=Writer.HUMAN)

    assert cli.main(["recall", "meerkat", "--project", proj]) == 0
    line = [ln for ln in capsys.readouterr().out.splitlines()
            if "meerkat burrow mapping plan colony" in ln
            and "abandoned" not in ln][0]
    assert "superseded by S-new" in line
    assert "model-authored link" in line


def test_cli_recall_marks_a_human_resolution_as_recorded(
        tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    # The other writer, and the one that must not read as a model's claim.
    from daimon_briefing import store

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    cp = _recall_checkpoint("S-res", "meerkat burrow mapping plan colony")
    cp["working_context"]["recent_decisions"][0]["id"] = "o-mee111"
    store.write_checkpoint("S-res", cp, project_dir=proj, writer=Writer.HUMAN)
    store.append_event("o-mee111", "superseded-by:o-later22", source="cli",
                       project_dir=proj, writer=Writer.HUMAN)

    assert cli.main(["recall", "meerkat", "--project", proj]) == 0
    line = [ln for ln in capsys.readouterr().out.splitlines()
            if "meerkat" in ln][0]
    assert "superseded by o-later22" in line
    assert "recorded resolution" in line
    assert "model-authored" not in line


def test_cli_recall_marks_contradiction_evidence(
        tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    # #837: invalidated_by had no renderer, so a contradicted item printed
    # identically to a live trusted one. The marker mirrors the supersession
    # one and stays faithful to the field: EVIDENCE, never a verdict.
    from daimon_briefing import store

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    cp = _recall_checkpoint("S-bad", "meerkat burrow mapping plan colony")
    cp["working_context"]["recent_decisions"][0]["id"] = "o-bad111"
    store.write_checkpoint("S-bad", cp, project_dir=proj, writer=Writer.HUMAN)
    _write_verification_ledger(store.project_slug(proj), [
        {"ts": "2026-08-29T10:00:00Z", "check": "receipt",
         "item_ref": "o-bad111", "reason": "receipt-invalid"}])

    rc = cli.main(["recall", "meerkat", "--project", proj])
    assert rc == 0
    line = [ln for ln in capsys.readouterr().out.splitlines()
            if "meerkat" in ln][0]
    assert ("[contradicted by receipt:receipt-invalid "
            "at 2026-08-29T10:00:00Z]") in line
    assert "false" not in line.lower()


def test_cli_recall_marks_a_cleared_contradiction(
        tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    # #866: a cured item rendered exactly like one nothing ever questioned.
    from daimon_briefing import store

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    cp = _recall_checkpoint("S-cured", "meerkat burrow mapping plan colony")
    cp["working_context"]["recent_decisions"][0]["id"] = "o-mee111"
    store.write_checkpoint("S-cured", cp, project_dir=proj, writer=Writer.HUMAN)
    _write_verification_ledger(store.project_slug(proj), [
        {"ts": "2026-08-29T10:00:00Z", "check": "receipt",
         "item_ref": "o-mee111", "reason": "receipt-invalid"},
        {"ts": "2026-08-29T12:00:00Z", "check": "receipt-ok",
         "item_ref": "o-mee111", "reason": "receipt-valid"}])

    assert cli.main(["recall", "meerkat", "--project", proj]) == 0
    line = [ln for ln in capsys.readouterr().out.splitlines()
            if "meerkat" in ln][0]
    assert "contradiction cleared by receipt-ok:receipt-valid" in line
    assert "contradicted by" not in line  # the ratchet released
    assert "false" not in line.lower()
    assert "true" not in line.lower()   # cleared is not proven


def test_suggest_line_marks_a_cleared_contradiction():
    # The auto-inject line carries it too: an item that survived a challenge
    # arrives with that fact, not as though nothing had happened.
    r = {"kind": "decision", "session_id": "S-1", "created": 1000.0,
         "trust": "verbatim", "text": "the exporter caches limbs",
         "cured_by": "receipt-ok:receipt-valid@2026-08-29T12:00:00Z"}
    line = cli._suggest_line(r, ["exporter"], 2000.0, width=cli._SLOT_WIDTH)
    assert "contradiction cleared by receipt-ok:receipt-valid" in line


def test_suggest_line_marks_contradiction_evidence():
    # The auto-inject line is the highest-leverage surface: a demoted item
    # still reaching the prompt must arrive flagged, not silently ranked down.
    r = {"kind": "decision", "session_id": "S-1", "created": 1000.0,
         "trust": "verbatim", "text": "the exporter caches limbs",
         "invalidated_by": "receipt:receipt-invalid@2026-08-29T10:00:00Z"}
    line = cli._suggest_line(r, ["exporter"], 2000.0, width=cli._SLOT_WIDTH)
    assert ("(contradicted by receipt:receipt-invalid "
            "at 2026-08-29T10:00:00Z)") in line
    assert "false" not in line.lower()


def test_cli_recall_json(tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    from daimon_briefing import store

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    store.write_checkpoint(
        "S1", _recall_checkpoint("S1", "Adopt pangolin caching"), project_dir=proj, writer=Writer.HUMAN)
    rc = cli.main(["recall", "pangolin", "--project", proj, "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert isinstance(data, list) and len(data) == 1
    assert data[0]["text"] == "Adopt pangolin caching"
    assert data[0]["author"] == "ada"
    assert data[0]["kind"] == "decision"
    assert data[0]["session_id"] == "S1"


def test_cli_recall_project_scoping_and_all_projects(tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    from daimon_briefing import store

    proj_a = str((tmp_path / "proj-a").resolve())
    proj_b = str((tmp_path / "proj-b").resolve())
    monkeypatch.setenv("DAIMON_TEAM", "1")  # team stamp attributes both projects
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    store.write_checkpoint("S-a", _recall_checkpoint("S-a", "lemur work in a"),
                           project_dir=proj_a, writer=Writer.HUMAN)
    store.write_checkpoint("S-b", _recall_checkpoint("S-b", "lemur work in b"),
                           project_dir=proj_b, writer=Writer.HUMAN)

    rc = cli.main(["recall", "lemur", "--project", proj_a])
    assert rc == 0
    out = capsys.readouterr().out
    assert "lemur work in a" in out
    assert "lemur work in b" not in out

    rc = cli.main(["recall", "lemur", "--all-projects"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "lemur work in a" in out
    assert "lemur work in b" in out


def test_cli_recall_no_matches(tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    proj = str((tmp_path / "proj").resolve())
    rc = cli.main(["recall", "nonexistentword", "--project", proj])
    assert rc == 0
    assert "no matches" in capsys.readouterr().out


def test_cli_recall_hostile_query_never_tracebacks(tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    from daimon_briefing import store

    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    store.write_checkpoint("S1", _recall_checkpoint("S1", "x"), project_dir=proj, writer=Writer.HUMAN)
    for hostile in ['"', 'AND', '(((', 'a NEAR/2 b', '🔥"']:
        rc = cli.main(["recall", hostile, "--project", proj])
        assert rc == 0  # weird query → no matches, never a traceback


def test_cli_recall_fts5_unavailable_clear_error(tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    from daimon_briefing import recall

    proj = str((tmp_path / "proj").resolve())

    def _boom(*args, **kwargs):
        raise recall.RecallError("sqlite3 has no FTS5 module — details here")

    monkeypatch.setattr(recall, "query", _boom)
    rc = cli.main(["recall", "anything", "--project", proj])
    assert rc == 1
    err = capsys.readouterr().err
    assert "FTS5" in err
    assert "Traceback" not in err


# ---- serialize stamps `created` from session end, not write time (#123) ----


def _timed_jsonl(tmp_path, name, stamps):
    rows = []
    for i, ts in enumerate(stamps):
        role = "user" if i % 2 == 0 else "assistant"
        rows.append({"type": role,
                     "message": {"role": role, "content": f"turn {i}"},
                     "timestamp": ts})
    p = tmp_path / name
    p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    return p


def test_cli_serialize_stamps_created_from_transcript_end(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch, tmp_path
):
    from daimon_briefing import store

    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json("healed")))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    p = _timed_jsonl(tmp_path, "healed.jsonl", [
        "2026-06-30T22:00:00.000Z",
        "2026-06-30T22:05:00.250Z",
        "2026-06-30T22:10:05.999Z",
    ])
    rc = cli.main(["serialize", str(p)])
    assert rc == 0
    ckpt = store.read_checkpoint("healed")
    assert ckpt["created"] == "2026-06-30T22:10:05Z"


def test_cli_serialize_created_falls_back_to_transcript_mtime(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch, tmp_path
):
    from daimon_briefing import store

    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json("old_notes")))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    p = tmp_path / "old_notes.md"
    p.write_text(
        "**user**: alpha\n**assistant**: beta\n**user**: gamma\n"
        "**assistant**: delta\n**user**: epsilon\n",
        encoding="utf-8",
    )
    # transcript last touched 2026-06-01T00:00:00Z — long before "now"
    import calendar
    epoch = calendar.timegm((2026, 6, 1, 0, 0, 0))
    os.utime(p, (epoch, epoch))
    rc = cli.main(["serialize", str(p)])
    assert rc == 0
    ckpt = store.read_checkpoint("old_notes")
    assert ckpt["created"] == "2026-06-01T00:00:00Z"


def test_cli_heal_of_old_session_does_not_steal_latest(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch, tmp_path
):
    """End-to-end #123: serialize a NEWER session, then re-serialize an OLDER
    transcript (the heal case) — latest must keep pointing at the newer one."""
    from daimon_briefing import store

    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")

    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json("S-newer")))
    newer = _timed_jsonl(tmp_path, "S-newer.jsonl", [
        "2026-07-01T10:00:00Z", "2026-07-01T10:01:00Z", "2026-07-01T10:02:00Z",
    ])
    assert cli.main(["serialize", str(newer)]) == 0

    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json("S-older")))
    older = _timed_jsonl(tmp_path, "S-older.jsonl", [
        "2026-06-25T08:00:00Z", "2026-06-25T08:01:00Z", "2026-06-25T08:02:00Z",
    ])
    assert cli.main(["serialize", str(older)]) == 0

    assert store.read_own_stream_latest()["session_id"] == "S-newer"
    assert store.read_checkpoint("S-older") is not None


# ---- #125: recall-inject — proactive suggestion backend for the prompt hook ----


def _seed_recall_history(project="/repo/x"):
    from daimon_briefing import store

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
        project_dir=project, writer=Writer.HUMAN
    )
    store.write_checkpoint(
        "S-latest",
        {"session_id": "S-latest", "created": "2026-06-28T00:00:00Z",
         "working_context": {
             "active_topic": {"text": "unrelated newer work", "trust": "inferred"},
             "open_questions": [], "recent_decisions": []},
         "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                                "contradictions_flagged": []}},
        project_dir=project, writer=Writer.HUMAN
    )


def _inject(monkeypatch, capsys, prompt, session="S-now", project="/repo/x"):
    monkeypatch.setattr("sys.stdin", io.StringIO(prompt))
    # the hook names the project the CLI runs for (`project_env`)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    rc = cli.main(["recall-inject", "--project", project, "--session", session])
    return rc, capsys.readouterr().out


import io  # noqa: E402 — used by _inject above


def test_recall_inject_surfaces_prior_work(tmp_checkpoint_dir, capsys, monkeypatch):
    _seed_recall_history()
    rc, out = _inject(monkeypatch, capsys,
                      "debugging the litellm gateway cache pinning again")
    assert rc == 0
    assert "S-old" in out and "cache" in out
    assert "daimon recall" in out  # points at the deep-dive command


def test_recall_inject_records_delivery_score(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    _seed_recall_history()
    rc, out = _inject(monkeypatch, capsys,
                      "debugging the litellm gateway cache pinning again")
    assert rc == 0 and out
    rows = [json.loads(line) for line in
            (tmp_log_dir / "recall-delivery.jsonl").read_text().splitlines()]
    assert rows and rows[0]["surface"] == "recall-inject"
    assert rows[0]["match_score"] >= 0
    assert rows[0]["term_hits"] == 3
    assert rows[0]["hint_form"] == "shell"


def test_recall_inject_records_the_injecting_session(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    # #1043: `injected_into` is the LIVE session that received the
    # suggestion, distinct from `session_id` (the session that captured the
    # matched item), and the two differ here on purpose.
    _seed_recall_history()
    rc, out = _inject(monkeypatch, capsys,
                      "debugging the litellm gateway cache pinning again",
                      session="S-now")
    assert rc == 0 and out
    rows = [json.loads(line) for line in
            (tmp_log_dir / "recall-delivery.jsonl").read_text().splitlines()]
    assert rows[0]["injected_into"] == "S-now"
    assert rows[0]["session_id"] != rows[0]["injected_into"]


def test_recall_inject_names_the_mcp_tool_when_the_host_flag_is_set(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    # #1036: the flag is explicit and boring (an env var the plugin's own
    # hook sets), never inferred from ancestry or host name — this test
    # exercises exactly that seam, the same one the hook flips.
    monkeypatch.setenv("DAIMON_MCP_TOOL_AVAILABLE", "1")
    _seed_recall_history()
    rc, out = _inject(monkeypatch, capsys,
                      "debugging the litellm gateway cache pinning again")
    assert rc == 0
    assert "call the daimon_recall tool with query" in out
    assert "daimon recall \"" not in out
    rows = [json.loads(line) for line in
            (tmp_log_dir / "recall-delivery.jsonl").read_text().splitlines()]
    assert rows[0]["hint_form"] == "tool"


def test_recall_inject_names_the_session_in_the_tool_hint(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    # #1053: the live session id the CLI already receives via --session (for
    # the cooldown) also rides the tool-form hint, so the agent's follow-up
    # daimon_recall call can attribute its pull back to this injection.
    monkeypatch.setenv("DAIMON_MCP_TOOL_AVAILABLE", "1")
    _seed_recall_history()
    rc, out = _inject(monkeypatch, capsys,
                      "debugging the litellm gateway cache pinning again",
                      session="S-now")
    assert rc == 0
    assert 'and session "S-now"' in out


# ---- #1030: the lead slot is wider than the rest ----

_WIDE_LEAD = (
    "quorint ledger reconciliation drops entries whenever the feed pauses\n"
    "and   the replay window never reopens them for the nightly auditor " * 9)
_WIDE_TAIL = (
    "quorint ledger reconciliation also loses the auditor cursor on a pause "
    "so the drift report reruns from the start of the retention window " * 9)
_WIDE_PROMPT = "the quorint ledger reconciliation pauses and the auditor replay window"


def _quoted_item_text(line: str) -> str:
    """The item-text span of an injection line, between the age colon and the
    trust tag. Read off the shipped line rather than recomputed, so the test
    measures what a host actually receives."""
    return line.split(': "', 1)[1].rsplit('" [', 1)[0]


def _seed_two_wide_items(project="/repo/wide"):
    # One item per session on purpose: `recall.suggest` admits at most one row
    # per origin session, so a two-slot injection needs two origins.
    from daimon_briefing import store

    for session, text, created in (
            ("S-wide-a", _WIDE_LEAD, "2026-09-12T00:00:00Z"),
            ("S-wide-b", _WIDE_TAIL, "2026-09-13T00:00:00Z")):
        store.write_checkpoint(
            session,
            {"session_id": session, "created": created,
             "working_context": {
                 "active_topic": {"text": "unrelated prior topic",
                                  "trust": "inferred"},
                 "open_questions": [
                     {"text": text, "trust": "verbatim", "importance": 9}],
                 "recent_decisions": []},
             "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                                    "contradictions_flagged": []}},
            project_dir=project, writer=Writer.HUMAN
        )
    store.write_checkpoint(
        "S-wide-latest",
        {"session_id": "S-wide-latest", "created": "2026-09-14T00:00:00Z",
         "working_context": {
             "active_topic": {"text": "unrelated newer work",
                              "trust": "inferred"},
             "open_questions": [], "recent_decisions": []},
         "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                                "contradictions_flagged": []}},
        project_dir=project, writer=Writer.HUMAN
    )


def test_recall_inject_widens_the_lead_slot_only(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # #1030: width is a property of the SLOT, not of the item. The lead slot
    # carries enough of the claim to act on; every slot after it stays at the
    # old width, so the noise budget is unchanged.
    _seed_two_wide_items()
    rc, out = _inject(monkeypatch, capsys, _WIDE_PROMPT, project="/repo/wide")
    assert rc == 0
    lines = out.splitlines()
    assert len(lines) == 2
    assert [len(_quoted_item_text(line)) for line in lines] == [
        cli._LEAD_WIDTH, cli._SLOT_WIDTH]
    # #512's one-line contract holds at both widths: the emitter collapses
    # internal whitespace before it cuts, so no tail escapes the line-scoped
    # echo strip and no run of spaces survives into the host's transcript.
    for line in lines:
        text = _quoted_item_text(line)
        assert "\n" not in text and "  " not in text and "\t" not in text


def test_a_full_width_lead_line_is_one_line_the_echo_strip_eats_whole(
        tmp_checkpoint_dir):
    # The widening is safe only because the echo strip is length-free and
    # line-scoped. A 1,250-character item still renders as ONE line, and
    # _RECALL_LINE_RE consumes that line entirely, so nothing of the prior
    # session's claim is left behind in a verification haystack (#440).
    from daimon_briefing import serializer

    raw = "reconcile the quorint ledger " * 43 + "abc"
    assert len(raw) == 1250
    r = {"kind": "decision", "session_id": "S-1", "created": 1000.0,
         "trust": "verbatim", "text": raw}
    line = cli._suggest_line(r, ["quorint"], 2000.0, width=cli._LEAD_WIDTH)
    assert "\n" not in line
    assert len(_quoted_item_text(line)) == cli._LEAD_WIDTH
    assert serializer._RECALL_LINE_RE.fullmatch(line) is not None


def test_recall_inject_records_the_rendered_width_per_slot(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    # The delivery ledger is how the widening gets read back (#989): a row has
    # to say how much text actually crossed the surface and whether the cut
    # took anything, or "did the wider slot help" is unanswerable after the
    # fact, because the recall index is disposable.
    _seed_two_wide_items()
    rc, out = _inject(monkeypatch, capsys, _WIDE_PROMPT, project="/repo/wide")
    assert rc == 0 and out
    rows = [json.loads(line) for line in
            (tmp_log_dir / "recall-delivery.jsonl").read_text().splitlines()]
    assert [r["rendered_chars"] for r in rows] == [
        cli._LEAD_WIDTH, cli._SLOT_WIDTH]
    assert [r["truncated"] for r in rows] == [True, True]


def test_recall_inject_records_an_untruncated_lead(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    # The negative control for the flag above: an item that fits its slot
    # reports the length it actually rendered and truncated False, so the
    # ledger separates "short claim" from "claim we cut".
    _seed_recall_history()
    rc, out = _inject(monkeypatch, capsys,
                      "debugging the litellm gateway cache pinning again")
    assert rc == 0 and out
    rows = [json.loads(line) for line in
            (tmp_log_dir / "recall-delivery.jsonl").read_text().splitlines()]
    lead = rows[0]
    assert lead["truncated"] is False
    assert lead["rendered_chars"] == len(_quoted_item_text(out.splitlines()[0]))
    assert lead["rendered_chars"] < cli._LEAD_WIDTH


def test_stats_reports_recall_delivery_distribution(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    _seed_recall_history()
    rc, out = _inject(monkeypatch, capsys,
                      "debugging the litellm gateway cache pinning again")
    assert rc == 0 and out
    capsys.readouterr()
    assert cli.main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    window = data["recall"]["window"]
    assert window["deliveries"] == 1
    assert window["scored"] == 1
    assert window["by_surface"] == {"recall-inject": 1}


def test_recall_inject_excludes_latest_briefed_session(tmp_checkpoint_dir, capsys, monkeypatch):
    _seed_recall_history()
    # Prompt matching only the LATEST checkpoint's content: briefing covered it.
    rc, out = _inject(monkeypatch, capsys, "continuing the unrelated newer work")
    assert rc == 0
    assert out == ""


def test_recall_inject_cooldown_fires_once_per_session(tmp_checkpoint_dir, capsys, monkeypatch):
    _seed_recall_history()
    rc1, out1 = _inject(monkeypatch, capsys,
                        "debugging the litellm gateway cache pinning again")
    rc2, out2 = _inject(monkeypatch, capsys,
                        "still stuck on that litellm gateway cache pinning")
    assert out1 != "" and rc1 == 0
    assert out2 == "" and rc2 == 0  # same checkpoint already suggested this session


def test_recall_inject_no_match_is_silent_rc_zero(tmp_checkpoint_dir, capsys, monkeypatch):
    _seed_recall_history()
    rc, out = _inject(monkeypatch, capsys, "completely unrelated flamingo topiary hobby")
    assert rc == 0 and out == ""


def test_recall_inject_no_match_records_an_honest_empty_placeholder(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    # #1073 gap 2: suggest() itself found nothing (no term overlap at all),
    # so the placeholder's best_refused is None — there was no candidate to
    # have refused.
    _seed_recall_history()
    rc, out = _inject(monkeypatch, capsys,
                      "completely unrelated flamingo topiary hobby")
    assert rc == 0 and out == ""
    rows = [json.loads(line) for line in
            (tmp_log_dir / "recall-delivery.jsonl").read_text().splitlines()]
    assert len(rows) == 1
    assert rows[0]["surface"] == "recall-inject"
    assert rows[0]["item_id"] is None
    assert rows[0]["match_score"] is None
    assert rows[0]["rank_score"] is None
    assert rows[0]["best_refused"] is None


def test_recall_inject_gated_candidate_records_best_refused_on_the_placeholder(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    # #1073 gap 2: the age gate (#452) turned away a real candidate — the
    # placeholder must carry the strongest refused score, not None, so a
    # floor read can see what an empty result would have cost.
    _seed_aged("S-stale", _AGE_WEAK, 9, days_old=30)
    _seed_age_decoy()
    rc, out = _inject(monkeypatch, capsys, _AGE_PROMPT)
    assert rc == 0 and out == ""
    rows = [json.loads(line) for line in
            (tmp_log_dir / "recall-delivery.jsonl").read_text().splitlines()]
    assert len(rows) == 1
    assert rows[0]["item_id"] is None
    assert isinstance(rows[0]["best_refused"], float)
    assert rows[0]["best_refused"] >= 0


def test_recall_inject_never_fails(tmp_checkpoint_dir, capsys, monkeypatch):
    # No history, no index, unknown project — still rc 0, still silent.
    monkeypatch.setattr("sys.stdin", io.StringIO("anything at all here"))
    rc = cli.main(["recall-inject", "--session", "S-x"])
    assert rc == 0


# ---- #450: machine prompts (notifications, teammate/agent messages, command
# ---- output) are not work statements — the hook must stay silent on them.

_MACHINE_MARKERS = ("[SYSTEM NOTIFICATION", "<task-notification>",
                    "<teammate-message", "<agent-message",
                    "<local-command-stdout>")

# Matches the seeded history hard: the ONLY reason these prompts stay silent
# must be the machine classifier, never a missing match.
_MATCHING_TEXT = "debugging the litellm gateway cache pinning again"


@pytest.mark.parametrize("marker", _MACHINE_MARKERS)
def test_recall_inject_skips_machine_prompt(
        marker, tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    _seed_recall_history()
    rc, out = _inject(monkeypatch, capsys, f"{marker} x>\n{_MATCHING_TEXT}\n")
    assert rc == 0
    assert out == ""
    tags = [line.split()[1]
            for line in (tmp_log_dir / "usage.log").read_text().splitlines()]
    assert "recall-inject:skip-machine" in tags


def test_recall_inject_control_same_text_without_marker_suggests(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    # Fixture pair for the skip above: identical body, no machine wrapper.
    _seed_recall_history()
    rc, out = _inject(monkeypatch, capsys, _MATCHING_TEXT)
    assert rc == 0 and "S-old" in out
    tags = [line.split()[1]
            for line in (tmp_log_dir / "usage.log").read_text().splitlines()]
    assert tags[0] == "recall-inject"  # denominator fires first
    # No skip tag on a genuine prompt (#452 later added per-chosen age-bucket
    # counters to this same log, so the list is no longer exactly one tag).
    assert "recall-inject:skip-machine" not in tags


def test_recall_inject_suggests_when_prompt_quotes_a_marker_beyond_the_window(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # A real question that pastes a notification below it: the block marker is
    # outside the opening region, so this keeps its suggestions.
    _seed_recall_history()
    prompt = (_MATCHING_TEXT + "\n"
              + "context line about that same gateway seam\n" * 20
              + "<task-notification>\n<task-id>t1</task-id>\n")
    rc, out = _inject(monkeypatch, capsys, prompt)
    assert rc == 0
    assert "S-old" in out


def test_recall_inject_suggests_when_prompt_mentions_a_marker_inline(
        tmp_checkpoint_dir, capsys, monkeypatch):
    _seed_recall_history()
    rc, out = _inject(
        monkeypatch, capsys,
        f"why does <teammate-message> matter while {_MATCHING_TEXT}?")
    assert rc == 0
    assert "S-old" in out


def test_recall_inject_classifier_error_falls_open_to_todays_behavior(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # The classifier sits on the per-prompt critical path: if it raises, the
    # command must behave exactly as it did before #450 — suggestions, rc 0.
    from daimon_briefing import recall

    _seed_recall_history()

    def boom(_prompt):
        raise RuntimeError("classifier exploded")

    monkeypatch.setattr(recall, "is_machine_prompt", boom)
    rc, out = _inject(monkeypatch, capsys, _MATCHING_TEXT)
    assert rc == 0
    assert "S-old" in out


def test_stats_surfaces_machine_skip_apart_from_recall_inject(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    # The acceptance criterion: the effect is measurable from `daimon stats`
    # alone — skips counted separately, total fires still counted.
    _seed_recall_history()
    _inject(monkeypatch, capsys, "<task-notification>\n" + _MATCHING_TEXT)
    _inject(monkeypatch, capsys, _MATCHING_TEXT, session="S-two")
    capsys.readouterr()
    assert cli.main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["usage"]["recall-inject:skip-machine"] == 1
    assert data["usage"]["recall-inject"] == 2  # denominator keeps every fire


# ---- #451: injection dedup is content-keyed, not only origin-keyed. Measured
# ---- on the maintainer's corpus: 15.5% of injections repeated text already
# ---- injected that session, and every repeated group was CROSS-origin.

# All four texts share the same four prompt terms and the same word count, so
# FTS5 bm25 is effectively flat across them and #78 importance is the ranking
# lever the fixtures actually steer with.
_CK_DUP = "litellm gateway cache pinning stalls the release"
_CK_DISTINCT_A = "litellm gateway cache warmup skips the release"
_CK_DISTINCT_B = "litellm gateway cache purge blocks the release"
_CK_PROMPT = "litellm gateway cache release trouble again"


def _seed_item(session, text, importance, project="/repo/x",
               created="2026-06-20T00:00:00Z"):
    """One checkpoint carrying one open question. The active topic is
    deliberately term-disjoint from `_CK_PROMPT` so it can never become the
    row `suggest` returns for the session."""
    from daimon_briefing import store

    store.write_checkpoint(
        session,
        {"session_id": session, "created": created,
         "working_context": {
             "active_topic": {"text": f"scratch notes {session}",
                              "trust": "inferred"},
             "open_questions": [{
                 "text": text, "trust": "verbatim", "quote": text,
                 "importance": importance, "first_seen": created}],
             "recent_decisions": []},
         "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                                "contradictions_flagged": []}},
        project_dir=project, writer=Writer.HUMAN
    )


def _seed_latest_decoy(project="/repo/x"):
    """Written LAST so the briefing-already-covered exclusion (project latest +
    global latest) lands on a checkpoint no fixture prompt matches."""
    _seed_item("S-latest", "unrelated newer topiary work", 1, project=project,
               created="2026-06-28T00:00:00Z")


def _quoted_texts(out: str) -> list[str]:
    """The injected item texts only — not the trailing `daimon recall "..."`
    deep-dive hint, which quotes the prompt's salient terms."""
    return re.findall(r'ago\): "(.*?)" \[', out)


def test_recall_inject_does_not_repeat_content_from_another_origin(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # Two distinct candidates outrank the dup copies, so the first prompt spends
    # its budget on them; the second prompt is where the surviving dup copy
    # would re-inject text the session already saw, from a different origin.
    _seed_item("S-dup-hi", _CK_DUP, 10)
    _seed_item("S-dup-lo", _CK_DUP, 3)
    _seed_item("S-distinct-a", _CK_DISTINCT_A, 9)
    _seed_item("S-distinct-b", _CK_DISTINCT_B, 8)
    _seed_latest_decoy()

    _rc1, out1 = _inject(monkeypatch, capsys, _CK_PROMPT)
    assert _CK_DUP in out1  # the dup text IS injected once — that is fine
    rc2, out2 = _inject(monkeypatch, capsys, _CK_PROMPT)
    assert rc2 == 0
    assert _CK_DUP not in out2  # same text, different origin -> suppressed
    assert out2 != ""  # ... and the remaining distinct candidate takes its slot


def test_recall_inject_never_spends_both_slots_on_one_content_key(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # The worst measured shape: a whole 2-slot budget on two copies of one rule
    # from two origins. Here both dup copies outrank the distinct candidate.
    _seed_item("S-dup-hi", _CK_DUP, 10)
    _seed_item("S-dup-lo", _CK_DUP, 9)
    _seed_item("S-distinct-a", _CK_DISTINCT_A, 8)
    _seed_latest_decoy()

    rc, out = _inject(monkeypatch, capsys, _CK_PROMPT)
    assert rc == 0
    texts = _quoted_texts(out)
    assert len(texts) == 2  # suppression promotes, it never shrinks the budget
    assert len(set(texts)) == 2


def test_recall_inject_content_key_folds_case_and_whitespace_variants(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # normalize.content_key is normalized identity, not similarity: casing,
    # collapsed whitespace and unicode confusables fold; different WORDS do not.
    noisy = "  LiteLLM   Gateway  Cache  Pinning  Stalls  The  Release  "
    _seed_item("S-dup-hi", _CK_DUP, 10)
    _seed_item("S-dup-lo", noisy, 9)
    _seed_item("S-distinct-a", _CK_DISTINCT_A, 8)
    _seed_latest_decoy()

    rc, out = _inject(monkeypatch, capsys, _CK_PROMPT)
    assert rc == 0
    assert _CK_DISTINCT_A in out  # the case/space variant was folded away
    assert noisy.strip() not in out


def test_recall_inject_origin_cooldown_survives_content_keying(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # The measured 0 same-origin repeats must stay 0: re-suggesting the SAME
    # checkpoint is still blocked, whatever its content key.
    _seed_recall_history()
    _rc1, out1 = _inject(monkeypatch, capsys,
                         "debugging the litellm gateway cache pinning again")
    rc2, out2 = _inject(monkeypatch, capsys,
                        "still stuck on that litellm gateway cache pinning")
    assert out1 != ""
    assert rc2 == 0 and out2 == ""


def test_recall_inject_reads_legacy_flat_list_seen_file_and_upgrades_it(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # Pre-#451 state on disk is a flat JSON list of origin ids. It must be read
    # as origins (suppression preserved) and rewritten in the new shape. #500
    # made that shape a per-origin COUNT; a legacy entry carries no count, so
    # it loads EXHAUSTED — an upgrade must never hand a session slots it may
    # already have spent.
    from daimon_briefing import config, normalize

    _seed_item("S-dup-hi", _CK_DUP, 10)
    _seed_item("S-distinct-a", _CK_DISTINCT_A, 9)
    _seed_latest_decoy()
    seen = config.recall_seen_dir() / "S-now.json"
    seen.parent.mkdir(parents=True, exist_ok=True)
    seen.write_text(json.dumps(["S-dup-hi"]), encoding="utf-8")

    rc, out = _inject(monkeypatch, capsys, _CK_PROMPT)
    assert rc == 0
    assert _CK_DUP not in out  # legacy origin entry still suppresses
    assert _CK_DISTINCT_A in out
    upgraded = json.loads(seen.read_text(encoding="utf-8"))
    assert upgraded["origins"] == {"S-dup-hi": cli._ORIGIN_BUDGET,
                                   "S-distinct-a": 1}
    assert upgraded["content_keys"] == [normalize.content_key(_CK_DISTINCT_A)]


def test_recall_inject_handles_codex_format_origin_id(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # Origin ids are not all uuids — Codex sessions carry rollout-<timestamp>-…
    codex = "rollout-2026-07-11T19-04-27-0f3c9a11"
    _seed_item(codex, _CK_DUP, 10)
    _seed_item("S-dup-lo", _CK_DUP, 9)
    _seed_item("S-distinct-a", _CK_DISTINCT_A, 8)
    _seed_latest_decoy()

    rc, out = _inject(monkeypatch, capsys, _CK_PROMPT)
    assert rc == 0 and codex in out
    texts = _quoted_texts(out)
    assert len(texts) == 2 and len(set(texts)) == 2


def test_recall_inject_unreadable_seen_state_falls_open_to_suggesting(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # Cooldown state is best-effort: a corrupt or unreadable file costs one
    # extra suggestion, never a swallowed one and never a non-zero rc.
    from daimon_briefing import config

    _seed_item("S-dup-hi", _CK_DUP, 10)
    _seed_latest_decoy()
    seen = config.recall_seen_dir() / "S-now.json"
    seen.parent.mkdir(parents=True, exist_ok=True)
    seen.write_text("{not json at all", encoding="utf-8")

    rc, out = _inject(monkeypatch, capsys, _CK_PROMPT)
    assert rc == 0 and _CK_DUP in out


@pytest.mark.parametrize("payload", ['{"origins": 5}', '{"content_keys": []}',
                                     '"a bare string"'])
def test_recall_inject_malformed_seen_shapes_fall_open(
        payload, tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import config

    _seed_item("S-dup-hi", _CK_DUP, 10)
    _seed_latest_decoy()
    seen = config.recall_seen_dir() / "S-now.json"
    seen.parent.mkdir(parents=True, exist_ok=True)
    seen.write_text(payload, encoding="utf-8")

    rc, out = _inject(monkeypatch, capsys, _CK_PROMPT)
    assert rc == 0 and _CK_DUP in out


def test_recall_inject_unwritable_seen_state_still_suggests_rc_zero(
        tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import cli as cli_mod

    _seed_item("S-dup-hi", _CK_DUP, 10)
    _seed_latest_decoy()

    def boom(_path, _origins, _keys):
        raise AssertionError("_save_seen must swallow its own IO trouble")

    monkeypatch.setattr(cli_mod, "_save_seen", boom)
    rc, out = _inject(monkeypatch, capsys, _CK_PROMPT)
    assert rc == 0 and _CK_DUP in out


def test_recall_inject_content_dedup_is_counted_for_measurement(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    # The issue's expected effect is a rate, so the suppression has to be
    # readable from `daimon stats` the way #450's machine skip is.
    _seed_item("S-dup-hi", _CK_DUP, 10)
    _seed_item("S-dup-lo", _CK_DUP, 9)
    _seed_item("S-distinct-a", _CK_DISTINCT_A, 8)
    _seed_latest_decoy()

    _inject(monkeypatch, capsys, _CK_PROMPT)
    capsys.readouterr()
    assert cli.main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["usage"]["recall-inject:dedup-content"] == 1
    assert data["usage"]["recall-inject"] == 1


# ---- #452: stale items need a stronger match. Measured per-slot relevance by
# ---- item age: <=1d = 78%, 2-7d ~ 24%, >7d = 6-10% — age dominates every
# ---- other precision axis, so a >7d item must EARN its slot with more
# ---- distinct term hits, while still-open questions and pinned standing
# ---- rules stay age-independent (the rare >7d hits were exactly those).

# Prompt terms: ocelot / pipeline / cache / deploy. WEAK shares exactly two
# of them (the suggest floor), STRONG shares three (the stale bar) — chosen so
# no term is a substring of another word in any fixture text.
_AGE_PROMPT = "ocelot pipeline cache deploy"
_AGE_WEAK = "ocelot pipeline rollback stalls staging"
_AGE_WEAK_B = "ocelot pipeline retry loops staging"
_AGE_STRONG = "ocelot pipeline cache warmup staging"
_AGE_FRESH_A = "ocelot pipeline warmup skips staging"
_AGE_FRESH_B = "ocelot pipeline purge blocks staging"


def _iso_days_ago(days: float, now: float | None = None) -> str:
    """`now` pins the reference epoch so a test can assert against a fixed
    clock; it defaults to wall time for the fixtures that seed real files."""
    base = time.time() if now is None else now
    return time.strftime("%Y-%m-%dT%H:%M:%SZ",
                         time.gmtime(base - days * 86400))


def _seed_aged(session, text, importance, *, days_old, kind="decision",
               pinned=False, item_id=None, first_seen=None, project="/repo/x"):
    """One checkpoint carrying one aged item of the given kind. `created` and
    `first_seen` share the stamp (unless overridden) so the item's age is
    unambiguous; the active topic is term-disjoint from `_AGE_PROMPT` so it can
    never become the row suggest returns for the session."""
    from daimon_briefing import store

    stamp = _iso_days_ago(days_old)
    item = {"text": text, "trust": "verbatim", "quote": text,
            "importance": importance,
            "first_seen": first_seen if first_seen is not None else stamp}
    if pinned:
        item["pinned"] = True
    if item_id:
        item["id"] = item_id
    questions, decisions, beliefs = [], [], []
    if kind == "question":
        questions = [item]
    elif kind == "belief":
        beliefs = [item]
    else:
        decisions = [item]
    store.write_checkpoint(
        session,
        {"session_id": session, "created": stamp,
         "working_context": {
             "active_topic": {"text": f"scratch notes {session}",
                              "trust": "inferred"},
             "open_questions": questions, "recent_decisions": decisions},
         "epistemic_snapshot": {"strong_beliefs": beliefs, "uncertainties": [],
                                "contradictions_flagged": []}},
        project_dir=project, writer=Writer.HUMAN
    )


def _seed_age_decoy(project="/repo/x"):
    """Written LAST with the newest stamp so the briefing-already-covered
    exclusion lands on a checkpoint no #452 fixture prompt matches."""
    _seed_aged("S-age-latest", "unrelated topiary sculpture notes", 1,
               days_old=0, project=project)


def _usage_tags(tmp_log_dir):
    return [line.split()[1]
            for line in (tmp_log_dir / "usage.log").read_text().splitlines()]


def test_recall_inject_gates_stale_low_hit_candidate(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    # >7d old, only two term hits: the pure-age precision band is 6-10%, so
    # the slot is not worth it — silence.
    _seed_aged("S-stale", _AGE_WEAK, 9, days_old=30)
    _seed_age_decoy()
    rc, out = _inject(monkeypatch, capsys, _AGE_PROMPT)
    assert rc == 0 and out == ""
    assert "recall-inject:age-gate" in _usage_tags(tmp_log_dir)


def test_recall_inject_fresh_copy_of_same_text_still_injects(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # Control for the gate above: the IDENTICAL candidate, merely fresh,
    # keeps its slot — the gate is age-conditioned, never a new match bar.
    _seed_aged("S-fresh", _AGE_WEAK, 9, days_old=0)
    _seed_age_decoy()
    rc, out = _inject(monkeypatch, capsys, _AGE_PROMPT)
    assert rc == 0 and _AGE_WEAK in out


def test_recall_inject_stale_strong_match_injects(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # >7d but three distinct term hits: a substantially stronger match buys
    # the slot back.
    _seed_aged("S-stale", _AGE_STRONG, 9, days_old=30)
    _seed_age_decoy()
    rc, out = _inject(monkeypatch, capsys, _AGE_PROMPT)
    assert rc == 0 and _AGE_STRONG in out


def test_recall_inject_stale_open_question_is_age_gated(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # #491 INVERTS #452's question exemption. That exemption read "no logged
    # resolution" as "still open", and the premise was measured false: 1280 of
    # 1343 question rows (95.3%) carry no resolution, so survival is the
    # DEFAULT, not a signal. Blind-graded, the injections it admitted came back
    # 3/30 = 10% relevant (95% CI [3.5%, 25.6%]) — inside the 6-10% band this
    # gate already blocks, which is the argument that needs no invented bar.
    #
    # A question now clears the same bar as anything else its age. It is not
    # banned (see the >=3-hit test below); it just stops being waved through.
    _seed_aged("S-q", _AGE_WEAK, 9, days_old=30, kind="question")
    _seed_age_decoy()
    rc, out = _inject(monkeypatch, capsys, _AGE_PROMPT)
    assert rc == 0 and out == ""


def test_recall_inject_stale_question_with_a_strong_match_still_injects(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # The other half of #491: questions are held to the bar, not excluded from
    # it. A stale question matching _STALE_MIN_HITS distinct terms earns its
    # slot exactly like a stale decision does.
    _seed_aged("S-q", _AGE_STRONG, 9, days_old=30, kind="question")
    _seed_age_decoy()
    rc, out = _inject(monkeypatch, capsys, _AGE_PROMPT)
    assert rc == 0 and _AGE_STRONG in out


def test_recall_inject_resolved_question_with_a_strong_match_still_injects(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # #491 made the gate stop reading superseded_by (the exemption that
    # consulted it is gone), which would leave the old "resolved question is
    # gated" assertion a duplicate of the inverted test above plus dead
    # scaffolding. Repurposed to the thing that IS now surprising and
    # untested: a RESOLVED question that matches strongly still injects.
    # #112 — an overturned decision is still evidence, ranked down and
    # flagged, never hidden.
    from daimon_briefing import config, store

    _seed_aged("S-q", _AGE_STRONG, 9, days_old=30, kind="question",
               item_id="o-452aaa")
    _seed_age_decoy()
    slug = store.project_slug("/repo/x")
    ev = config.checkpoint_dir() / slug / "events.jsonl"
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text(
        json.dumps({"ts": _iso_days_ago(0), "kind": "resolution",
                    "item_ref": "o-452aaa", "status": "resolved",
                    "source": "cli"}) + "\n", encoding="utf-8")
    rc, out = _inject(monkeypatch, capsys, _AGE_PROMPT)
    assert rc == 0 and _AGE_STRONG in out


def test_recall_inject_old_pinned_item_no_longer_survives_age_gate(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # #1458: `pinned` marked the auto-pin backstop's output (#369) and exempted
    # it from this gate (#452). Nothing mints pins any more, so a pin already
    # on disk from an earlier session is gated like any stale, weak item.
    _seed_aged("S-pin", _AGE_WEAK, 9, days_old=30, kind="belief", pinned=True)
    _seed_age_decoy()
    rc, out = _inject(monkeypatch, capsys, _AGE_PROMPT)
    assert rc == 0 and _AGE_WEAK not in out


@pytest.mark.parametrize("shape", ["malformed", "future"])
def test_recall_inject_unknown_age_is_never_gated(
        shape, tmp_checkpoint_dir, capsys, monkeypatch):
    # A missing/unreadable/future stamp is not evidence of staleness — same
    # fail-open direction as #450's classifier failure.
    stamp = "sometime-last-quarter" if shape == "malformed" \
        else _iso_days_ago(-30)
    _seed_aged("S-unknown", _AGE_WEAK, 9, days_old=30, first_seen=stamp)
    _seed_age_decoy()
    rc, out = _inject(monkeypatch, capsys, _AGE_PROMPT)
    assert rc == 0 and _AGE_WEAK in out


def test_recall_inject_gated_candidate_yields_slot_to_next(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # The gate is a `continue`, not a budget spend: with budget 2 and
    # candidates [stale-low-hit, fresh, fresh], both fresh ones inject. The
    # importances put the STALE candidate first in rank (at 20d: 1.0 base x
    # 0.7 recency x 0.6 decay = 0.42 beats the fresh 0.2s; all three share
    # the same two prompt terms so bm25 is flat) — the yielded slot is real,
    # not a ranking accident.
    _seed_aged("S-stale", _AGE_WEAK, 10, days_old=20)
    _seed_aged("S-fresh-a", _AGE_FRESH_A, 2, days_old=0)
    _seed_aged("S-fresh-b", _AGE_FRESH_B, 2, days_old=0)
    _seed_age_decoy()
    rc, out = _inject(monkeypatch, capsys, _AGE_PROMPT)
    assert rc == 0
    texts = _quoted_texts(out)
    assert len(texts) == 2
    assert _AGE_WEAK not in texts
    assert set(texts) == {_AGE_FRESH_A, _AGE_FRESH_B}


def test_recall_inject_age_gate_counted_once_for_measurement(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    # Mirrors #451's dedup-content convention: one count per injection run
    # where gating occurred, however many candidates were gated — the stats
    # pair (age-gate / recall-inject) is a RATE.
    _seed_aged("S-stale-a", _AGE_WEAK, 10, days_old=30)
    _seed_aged("S-stale-b", _AGE_WEAK_B, 9, days_old=30)
    _seed_age_decoy()
    _inject(monkeypatch, capsys, _AGE_PROMPT)
    capsys.readouterr()
    assert cli.main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["usage"]["recall-inject:age-gate"] == 1
    assert data["usage"]["recall-inject"] == 1


def test_recall_inject_age_bucket_counted_per_chosen_row(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    # Re-measurement counters: every CHOSEN row records its age bucket so the
    # before/after read by age is a `daimon stats` query, not a log dig.
    _seed_aged("S-fresh-a", _AGE_FRESH_A, 9, days_old=0)
    _seed_aged("S-mid", _AGE_STRONG, 8, days_old=10)
    _seed_age_decoy()
    _inject(monkeypatch, capsys, _AGE_PROMPT)
    capsys.readouterr()
    assert cli.main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["usage"]["recall-inject:age:<=1d"] == 1
    assert data["usage"]["recall-inject:age:8-14d"] == 1


def test_inject_age_bucket_boundaries_match_the_452_bands():
    # The bands ARE the #452 measurement table — a drifted boundary would file
    # future re-measurement rows against the wrong measured baseline. Pinned
    # at both edges of every band, boundaries inclusive-left per the table.
    assert cli._inject_age_bucket(None) == "unknown"
    assert cli._inject_age_bucket(0.0) == "<=1d"
    assert cli._inject_age_bucket(1.0) == "<=1d"
    assert cli._inject_age_bucket(1.5) == "2-3d"
    assert cli._inject_age_bucket(3.0) == "2-3d"
    assert cli._inject_age_bucket(3.5) == "4-7d"
    assert cli._inject_age_bucket(7.0) == "4-7d"
    assert cli._inject_age_bucket(7.5) == "8-14d"
    assert cli._inject_age_bucket(14.0) == "8-14d"
    assert cli._inject_age_bucket(14.5) == ">14d"


def test_save_seen_prunes_week_old_cooldown_files(tmp_checkpoint_dir):
    from daimon_briefing import config, cli as cli_mod

    seen_dir = config.recall_seen_dir()
    seen_dir.mkdir(parents=True, exist_ok=True)
    stale = seen_dir / "S-ancient.json"
    stale.write_text("[]", encoding="utf-8")
    old = time.time() - (8 * 86400)
    os.utime(stale, (old, old))

    cli_mod._save_seen(seen_dir / "S-fresh.json", {"S-o": 1}, {"deadbeef"})
    assert not stale.exists()
    assert json.loads((seen_dir / "S-fresh.json").read_text()) == {
        "origins": {"S-o": 1}, "content_keys": ["deadbeef"]}


# ---- #33 Phase 2: deterministic carry wired into the serialize path ----


def _prev_with_open_question(project, prev_created, first_seen):
    from daimon_briefing import store

    prev = {
        "session_id": "S-prev",
        "created": prev_created,
        "working_context": {
            "active_topic": {"text": "prior topic", "trust": "inferred"},
            "open_questions": [
                {"text": "quorint reconciliation loop unresolved", "trust": "inferred",
                 "importance": 7, "first_seen": first_seen},
            ],
            "recent_decisions": [],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                               "contradictions_flagged": []},
    }
    store.write_checkpoint("S-prev", prev, project_dir=project, writer=Writer.HUMAN)


def test_serialize_carry_folds_prev_open_question(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch, tmp_path
):
    from daimon_briefing import store

    project = "/p/carry"
    _prev_with_open_question(project, "2026-06-25T08:00:00Z", "2026-06-28T00:00:00Z")

    # FakeChat emits a valid checkpoint WITHOUT the prev question (_valid_json's
    # only open question is "PR #6 state").
    chat = fake_chat_factory(_valid_json("S-new"))
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)

    p = _timed_jsonl(tmp_path, "S-new.jsonl", [
        "2026-07-01T10:00:00Z", "2026-07-01T10:01:00Z", "2026-07-01T10:02:00Z",
    ])
    rc = cli.main(["serialize", str(p)])
    assert rc == 0

    written = store.read_latest_body(project_dir=project,
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    carried = [q for q in written["working_context"]["open_questions"]
               if q.get("text") == "quorint reconciliation loop unresolved"]
    assert len(carried) == 1
    assert carried[0]["carried_from"] == "S-prev"


def test_serialize_carry_kill_switch(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch, tmp_path
):
    from daimon_briefing import store

    project = "/p/carry-off"
    _prev_with_open_question(project, "2026-06-25T08:00:00Z", "2026-06-28T00:00:00Z")

    chat = fake_chat_factory(_valid_json("S-new"))
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    monkeypatch.setenv("DAIMON_CARRY", "0")

    p = _timed_jsonl(tmp_path, "S-new.jsonl", [
        "2026-07-01T10:00:00Z", "2026-07-01T10:01:00Z", "2026-07-01T10:02:00Z",
    ])
    rc = cli.main(["serialize", str(p)])
    assert rc == 0

    written = store.read_latest_body(project_dir=project,
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    texts = {q.get("text") for q in written["working_context"]["open_questions"]}
    assert "quorint reconciliation loop unresolved" not in texts


def test_serialize_carry_ignores_other_projects_checkpoint(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch, tmp_path
):
    """#94: a fresh project's FIRST serialize has no per-project pointer, so
    carry's read_latest used to fall back to the global pointer — the most
    recent checkpoint of ANY project — and permanently fold a foreign
    project's items into this project's bucket. Carry must read only the
    project's own pointer."""
    from daimon_briefing import store

    _prev_with_open_question("/p/other-project", "2026-06-25T08:00:00Z",
                             "2026-06-28T00:00:00Z")

    chat = fake_chat_factory(_valid_json("S-new"))
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/fresh-project")

    p = _timed_jsonl(tmp_path, "S-new.jsonl", [
        "2026-07-01T10:00:00Z", "2026-07-01T10:01:00Z", "2026-07-01T10:02:00Z",
    ])
    rc = cli.main(["serialize", str(p)])
    assert rc == 0

    written = store.read_latest_body(project_dir="/p/fresh-project",
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    texts = {q.get("text") for q in written["working_context"]["open_questions"]}
    assert "quorint reconciliation loop unresolved" not in texts


def test_serialize_carry_failure_still_writes_checkpoint(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch, tmp_path
):
    """A broken carry.merge must not lose the checkpoint (advisory feature —
    fail-open, same idiom as harvest.run's swallow just below)."""
    from daimon_briefing import carry, store

    project = "/p/carry-broken"
    _prev_with_open_question(project, "2026-06-25T08:00:00Z", "2026-06-28T00:00:00Z")

    def _boom(*args, **kwargs):
        raise RuntimeError("carry exploded")

    monkeypatch.setattr(carry, "merge", _boom)

    chat = fake_chat_factory(_valid_json("S-new"))
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)

    p = _timed_jsonl(tmp_path, "S-new.jsonl", [
        "2026-07-01T10:00:00Z", "2026-07-01T10:01:00Z", "2026-07-01T10:02:00Z",
    ])
    rc = cli.main(["serialize", str(p)])
    assert rc == 0

    written = store.read_latest_body(project_dir=project,
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    assert written["session_id"] == "S-new"


# ---- #14 Task 4: candidate emission behind the human-speaks-once gate ----


def test_candidate_emitted_when_no_prior_event(tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import store

    project = "/p/candidate-emit"
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    pairs = [("r-old", "r-new", "old text")]
    count = cli._emit_supersede_candidates(pairs, {}, project)
    assert count == 1

    slug = store.project_slug(project)
    lines = (tmp_checkpoint_dir / slug / "events.jsonl").read_text().splitlines()
    evt = json.loads(lines[0])
    assert evt["item_ref"] == "r-old"
    assert evt["status"] == "supersede-candidate:r-new"
    assert evt["source"] == "serializer"
    assert "item_text" not in evt        # ids only (#1132 PR 11b)


def test_candidate_skipped_after_human_confirm_and_reject(tmp_checkpoint_dir, monkeypatch):
    project = "/p/candidate-human"
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    pairs = [("r-old", "r-new", "old text")]

    events_confirmed = {"r-old": {"status": "superseded-by:r-new", "source": "cli"}}
    assert cli._emit_supersede_candidates(pairs, events_confirmed, project) == 0

    events_rejected = {"r-old": {"status": "reopened", "source": "cli"}}
    assert cli._emit_supersede_candidates(pairs, events_rejected, project) == 0


def test_candidate_idempotent_and_new_id_reemits(tmp_checkpoint_dir, monkeypatch):
    project = "/p/candidate-idem"
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    pairs = [("r-old", "r-new", "old text")]

    events_same = {"r-old": {"status": "supersede-candidate:r-new", "source": "serializer"}}
    assert cli._emit_supersede_candidates(pairs, events_same, project) == 0

    events_diff = {"r-old": {"status": "supersede-candidate:r-other", "source": "serializer"}}
    assert cli._emit_supersede_candidates(pairs, events_diff, project) == 1


def test_stamp_before_bind_gives_fresh_native_a_real_new_id(tmp_checkpoint_dir):
    # Sequence pin: fresh native items only get ids inside write_checkpoint,
    # which runs AFTER the carry block — so the serialize wiring must stamp
    # ids itself before binding, or every fresh decision binds with
    # new_id="" and gate (c) collapses all such pairs into one.
    from daimon_briefing import carry, store

    prev = {
        "session_id": "S-prev",
        "working_context": {
            "open_questions": [],
            "recent_decisions": [
                {"text": "use gateway A for serialize", "id": "r-old001"},
            ],
        },
        "epistemic_snapshot": {"uncertainties": []},
    }
    cp = {
        "session_id": "S-new",
        "working_context": {
            "open_questions": [],
            "recent_decisions": [
                # FRESH native decision — no id yet, exactly as the serializer
                # emits it before write_checkpoint stamps.
                {"text": "use gateway B",
                 "links": [{"type": "supersedes",
                            "target": "gateway A serialize choice"}]},
            ],
        },
        "epistemic_snapshot": {"uncertainties": []},
    }
    store._stamp_item_ids(cp)
    pairs = carry.bind_links(cp, prev)
    assert len(pairs) == 1
    old_id, new_id, old_text = pairs[0]
    assert old_id == "r-old001"
    assert new_id  # non-empty — the stamped id, not ""
    assert new_id == cp["working_context"]["recent_decisions"][0]["id"]
    assert old_text == "use gateway A for serialize"


def test_candidate_skips_falsy_new_id(tmp_checkpoint_dir, monkeypatch):
    # Defense-in-depth: never write "supersede-candidate:" with no target.
    from daimon_briefing import store

    project = "/p/candidate-falsy"
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    pairs = [("r-old", "", "old text")]
    assert cli._emit_supersede_candidates(pairs, {}, project) == 0
    slug = store.project_slug(project)
    assert not (tmp_checkpoint_dir / slug / "events.jsonl").exists()


def test_carry_still_carries_candidate_ref(tmp_checkpoint_dir, monkeypatch):
    # B1 pin: a supersede-candidate event must NOT resolve the item — the
    # serialize path's `resolved` set (resolutions + is_resolved) must not
    # contain it, or carry would silently drop the candidate item.
    from daimon_briefing import store

    project = "/p/candidate-carry-pin"
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    store.append_event("X", "supersede-candidate:r-new", source="serializer",
                       project_dir=project, writer=Writer.HUMAN)

    events = store.resolutions(project_dir=project)
    resolved = frozenset(ref for ref, evt in events.items()
                         if store.is_resolved(evt))
    assert "X" not in resolved


# ---- #419: forgotten values must never reach events.jsonl via emission ----
# events.jsonl is append-only and never rewritten (store.py), so a forgotten
# value's plaintext landing in `item_text` is PERMANENT — it violates
# _cmd_forget's contract ("removal means the content leaves the audit trail
# too"). The leak condition: the value survives in the prev checkpoint under
# an item id that was never tombstoned (sibling-id shape, #418), and pairs up
# as a supersede candidate BEFORE write_checkpoint's forget gate can fire.


_FORGOTTEN_TEXT = "adopt sqlite for the recall index cache"
_CONTROL_TEXT = "route telemetry through the vector gateway"


def test_candidate_emission_skips_forgotten_value(tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import normalize, store

    project = "/p/candidate-forgotten"
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    # Tombstone the VALUE under a sibling ref — the pair's own old_id was
    # never tombstoned, so the human-speaks-once gate cannot save us here.
    store.append_event("r-gone0001",
                       f"forgotten:{normalize.content_key(_FORGOTTEN_TEXT)}",
                       project_dir=project, tombstone=True, source="cli", writer=Writer.HUMAN)

    pairs = [("r-old0001", "r-new0001", _FORGOTTEN_TEXT),
             ("r-old0002", "r-new0002", _CONTROL_TEXT)]
    events = store.resolutions(project_dir=project)
    count = cli._emit_supersede_candidates(pairs, events, project)

    slug = store.project_slug(project)
    raw = (tmp_checkpoint_dir / slug / "events.jsonl").read_text(encoding="utf-8")
    assert _FORGOTTEN_TEXT not in raw     # the leak — append-only, so forever
    assert _CONTROL_TEXT not in raw       # candidates name ids, never wording
    assert '"r-old0002"' in raw           # liveness: the filter is a skip, not a mute
    assert '"r-old0001"' not in raw
    assert count == 1


def test_candidate_emission_is_skipped_when_the_events_ledger_is_unproven(
        tmp_checkpoint_dir, monkeypatch):
    # An EMITTER write to an unproven events ledger is SKIPPED (#1132 PR 10b):
    # a missed suggestion costs a candidate event, and nothing is written into
    # a ledger whose tombstones cannot be read. The read-side `except` that
    # used to stand guard here could not fire (`jsonl.read` never raises).
    from daimon_briefing import store

    project = "/p/candidate-keys-broken"
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    path = store._events_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"<<<<<<< conflict\n")
    pairs = [("r-old0001", "r-new0001", "a perfectly ordinary decision text")]
    assert cli._emit_supersede_candidates(pairs, {}, project) == 0
    assert path.read_bytes() == b"<<<<<<< conflict\n"


def test_candidate_emission_has_no_guard_around_the_forgotten_read(
        tmp_checkpoint_dir, monkeypatch):
    # The dead guard is gone: a read that DOES raise is a bug and surfaces.
    from daimon_briefing import store

    project = "/p/candidate-keys-bug"
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)

    def _boom(*args, **kwargs):
        raise RuntimeError("a bug in the fold")

    monkeypatch.setattr(store, "forgotten_content_keys", _boom)
    pairs = [("r-old0001", "r-new0001", "a perfectly ordinary decision text")]
    with pytest.raises(RuntimeError):
        cli._emit_supersede_candidates(pairs, {}, project)


def test_serialize_supersede_candidate_never_leaks_forgotten_text(
        tmp_checkpoint_dir, fake_chat_factory, monkeypatch, tmp_path):
    """E2E through the serialize path (#419): prev checkpoint holds the
    forgotten value under a never-tombstoned id (written BEFORE the tombstone,
    so the write-time forget gate never saw it — independent of #418's fix);
    a fresh session supersedes it by text target; the candidate event must
    NOT carry the forgotten plaintext into append-only events.jsonl."""
    from daimon_briefing import normalize, store

    project = "/p/supersede-forgotten-leak"
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)

    # 1. Prev checkpoint written BEFORE the tombstone exists — both decisions
    # land on disk with stamped ids.
    prev = {
        "session_id": "S-prev",
        "created": "2026-06-28T00:00:00Z",
        "working_context": {
            "active_topic": {"text": "prior topic", "trust": "inferred"},
            "open_questions": [],
            "recent_decisions": [
                {"text": _FORGOTTEN_TEXT, "trust": "inferred"},
                {"text": _CONTROL_TEXT, "trust": "inferred"},
            ],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                               "contradictions_flagged": []},
    }
    store.write_checkpoint("S-prev", prev, project_dir=project, writer=Writer.HUMAN)
    stored = store.read_latest_body(project_dir=project, route=store.Route.OWN,
                                    admit=store.Admit.ANY)
    forgotten_id = next(
        d["id"] for d in stored["working_context"]["recent_decisions"]
        if d["text"] == _FORGOTTEN_TEXT)

    # 2. Tombstone the VALUE under a different ref (sibling-id condition):
    # the surviving copy's own id carries no event, so nothing in the
    # human-speaks-once gate blocks the pair.
    store.append_event("r-gone0001",
                       f"forgotten:{normalize.content_key(_FORGOTTEN_TEXT)}",
                       project_dir=project, tombstone=True, source="cli", writer=Writer.HUMAN)

    # 3. New session supersedes BOTH prev decisions by free-text target.
    # Native texts share no salient vocabulary with prev texts (no twin
    # id-inheritance); each target uniquely matches one prev item.
    new_cp = json.dumps({
        "session_id": "S-leak",
        "working_context": {
            "active_topic": {"text": "t", "trust": "inferred"},
            "open_questions": [],
            "recent_decisions": [
                {"text": "postgres replaces the old lookup store",
                 "trust": "inferred",
                 "links": [{"type": "supersedes",
                            "target": "sqlite recall index cache"}]},
                {"text": "grpc collector handles metrics now",
                 "trust": "inferred",
                 "links": [{"type": "supersedes",
                            "target": "telemetry vector gateway"}]},
            ],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []},
    })
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(new_cp))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    p = _timed_jsonl(tmp_path, "S-leak.jsonl", [
        "2026-07-01T10:00:00Z", "2026-07-01T10:01:00Z", "2026-07-01T10:02:00Z",
    ])
    assert cli.main(["serialize", str(p)]) == 0

    slug = store.project_slug(project)
    raw = (tmp_checkpoint_dir / slug / "events.jsonl").read_text(encoding="utf-8")
    # THE contract: no line of the append-only log carries the forgotten text.
    assert _FORGOTTEN_TEXT not in raw
    # And no candidate event exists for the forgotten pair at all.
    assert not any(
        json.loads(line).get("item_ref") == forgotten_id
        and str(json.loads(line).get("status") or "").startswith("supersede-candidate")
        for line in raw.splitlines() if line.strip())
    # Liveness controls: the never-forgotten twin's candidate DID emit, text
    # and all — the fix is a targeted skip, not a silenced emitter.
    candidates = [json.loads(line) for line in raw.splitlines()
                  if line.strip()
                  and str(json.loads(line).get("status") or "")
                  .startswith("supersede-candidate")]
    assert len(candidates) == 1
    assert "item_text" not in candidates[0]
    assert _CONTROL_TEXT not in raw


# ---- #29: UX-contract batch — surface messages must match what the code does ----


def test_status_health_heal_hint_gated_on_healable():
    # status must only say "run 'daimon heal'" when heal can actually repair
    # something — a healable failure is present.
    h = cli._status_health(_proj(), {"exists": True},
                           [{"sid": "S", "class": "healable"}], [], now=1000.0)
    assert any("daimon heal" in w for w in h["warnings"])


def test_status_health_no_heal_hint_when_unrepairable():
    # Live contradiction (audit): status said "run 'daimon heal'"; heal
    # answered "nothing to heal". No healable failure -> no heal hint.
    h = cli._status_health(_proj(), {"exists": True},
                           [{"sid": "S", "class": "unrecoverable"},
                            {"sid": "T", "class": "hung"}], [], now=1000.0)
    assert any("failed to serialize" in w for w in h["warnings"])
    assert not any("daimon heal" in w for w in h["warnings"])


def test_brief_labels_global_fallback_for_other_project(
        tmp_checkpoint_dir, sample_checkpoint, capsys):
    # brief --project X with no checkpoint for X silently rendered ANOTHER
    # project's briefing. status labels the same fallback; brief must too.
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    rc = cli.main(["brief", "--project", "/repo/some-other-project"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "fallback" in out.lower()


def test_brief_no_fallback_label_for_own_project(
        tmp_checkpoint_dir, sample_checkpoint, capsys):
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    rc = cli.main(["brief", "--project", "/repo/x"])
    assert rc == 0
    assert "fallback" not in capsys.readouterr().out.lower()


def test_brief_fallback_header_only_by_default(
        tmp_checkpoint_dir, sample_checkpoint, capsys):
    # #96: a fresh project's fallback briefing was 100% another project's
    # content under one warning line — two field reports read it as
    # contamination. Default is now an orientation header; the foreign body
    # renders only on explicit opt-in.
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    rc = cli.main(["brief", "--project", "/repo/some-other-project"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "no briefing for this project yet" in out.lower()
    assert "-repo-x" in out  # says WHERE the recent activity actually lives
    # none of the foreign checkpoint's items may render
    assert "PR #6 state" not in out
    assert "D-007" not in out


def test_brief_fallback_header_still_renders_handoff_baton(
        tmp_checkpoint_dir, sample_checkpoint, capsys):
    # #740: a baton left for a checkpoint-less project is the ONLY orientation
    # that project has, and the header-only early return dropped it while
    # `daimon status` said "waiting baton". The baton must lead even the
    # no-briefing note.
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    assert cli.main(["handoff", "Wire the gateway first. Beware rate limits.",
                     "--project", "/repo/fresh"]) == 0
    capsys.readouterr()
    rc = cli.main(["brief", "--project", "/repo/fresh"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "HANDOFF" in out
    assert "Wire the gateway first" in out
    assert "no briefing for this project yet" in out.lower()
    # still header-only: the foreign checkpoint's body stays suppressed
    assert "PR #6 state" not in out


def test_brief_fallback_full_via_flag(
        tmp_checkpoint_dir, sample_checkpoint, capsys):
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    rc = cli.main(["brief", "--project", "/repo/other", "--global-fallback"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "PR #6 state" in out          # full foreign body on opt-in
    assert "fallback" in out.lower()     # #29 warning label retained


def test_brief_fallback_full_via_env(
        tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_BRIEF_GLOBAL_FALLBACK", "full")
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    rc = cli.main(["brief", "--project", "/repo/other"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "PR #6 state" in out
    assert "fallback" in out.lower()


def test_brief_fallback_header_only_with_team_shows_teammates(
        tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    # #223: the header-only fallback (#96) used to `return 0` before the
    # teammate fan-in ever ran — `brief --team` silently dropped the flag on
    # any machine with a global pointer but no own-project checkpoint, which
    # is exactly the new-teammate case where reading the team matters most.
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)

    def _fake_read_team(project_dir=None):
        assert project_dir == "/repo/some-other-project"
        return [("grace", sample_checkpoint)]

    monkeypatch.setattr(store, "read_team", _fake_read_team)
    rc = cli.main(["brief", "--team", "--project", "/repo/some-other-project"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "no briefing for this project yet" in out.lower()  # orient note kept
    assert "Teammates" in out
    assert "grace" in out
    assert "Wiring the on_session_end hook" in out  # teammate's active topic


def test_brief_fallback_header_only_without_team_flag_unchanged(
        tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    # Same setup as above, but no --team: output must stay byte-identical to
    # the pre-#223 behavior — no teammate content, no regression of #96.
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)

    def _fake_read_team(project_dir=None):
        return [("grace", sample_checkpoint)]

    monkeypatch.setattr(store, "read_team", _fake_read_team)
    rc = cli.main(["brief", "--project", "/repo/some-other-project"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "no briefing for this project yet" in out.lower()
    assert "Teammates" not in out
    assert "grace" not in out


def test_brief_fallback_header_only_with_team_empty_is_byte_identical(
        tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    # Empty team -> _print_teammates no-ops -> --team must not change a single
    # byte of the header-only fallback note for a team-less machine.
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)

    # #307: the fallback header embeds a truncated relative age read from the
    # live clock (cli's `_format_age(time.time() - epoch)`), so two calls
    # straddling an integer-second boundary render `0s ago` vs `1s ago` and
    # the byte-identity assertion fails on the clock, not the flag. Freeze the
    # clock so any byte difference is attributable to --team and nothing else.
    frozen = time.time()
    monkeypatch.setattr(time, "time", lambda: frozen)

    rc = cli.main(["brief", "--project", "/repo/some-other-project"])
    plain = capsys.readouterr().out
    rc2 = cli.main(["brief", "--team", "--project", "/repo/some-other-project"])
    teamed = capsys.readouterr().out
    assert rc == 0 and rc2 == 0
    assert teamed == plain


def test_brief_withholds_resolved_item_and_notes_suppression(
        tmp_checkpoint_dir, sample_checkpoint, capsys):
    # #103: a resolved item must not print in the brief, and the withheld
    # count must be announced so the suppression is never silent.
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    # write_checkpoint stamps a stable per-item id (#102) on every item, so a
    # real checkpoint's items are id-bearing by the time brief reads them —
    # resolve that exact id (the id-less fuzzy path is for legacy checkpoints
    # predating id-stamping, covered by the pure-function tests).
    written = store.read_latest_body(project_dir="/repo/x",
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    item_id = written["working_context"]["open_questions"][1]["id"]
    store.append_event(item_id, "resolved", project_dir="/repo/x", source="cli", writer=Writer.HUMAN)
    rc = cli.main(["brief", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Chunk threshold for the serializer" not in out
    assert "1 resolved item(s) withheld" in out
    assert "--suppressed" in out


def test_brief_warns_on_stale_carried_item(
        tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    # #215: a carried item whose effective last-verified age exceeds the
    # staleness budget gets a visible warning line — agreement between two
    # agent-written sources (the carried item + the fresh checkpoint restating
    # it) is not corroboration.
    # #977: the item itself now renders as [? unverified] with the stored tag
    # and age in a trailing suffix, instead of its stored trust tag.
    from daimon_briefing import store
    import time as _time
    monkeypatch.setenv("DAIMON_STALE_DAYS", "7")
    stale_iso = _time.strftime(
        "%Y-%m-%dT%H:%M:%SZ", _time.gmtime(_time.time() - 10 * 86400))
    cp = dict(sample_checkpoint)
    cp["working_context"] = dict(cp["working_context"])
    cp["working_context"]["open_questions"] = [{
        "text": "an old carried loop nobody rechecked",
        "trust": "inferred", "carried_from": "S-prev",
        "first_seen": stale_iso,
    }]
    store.write_checkpoint("S-mine", cp, project_dir="/repo/x", writer=Writer.HUMAN)
    rc = cli.main(["brief", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    # #1128: the standing footer is gone; the item's own mark carries it.
    assert "carried item(s) unverified for" not in out
    assert "world-check before repeating as true" not in out
    assert "[? unverified] an old carried loop nobody rechecked" in out
    assert "(was inferred, carried 10d)" in out
    # The render-time substitution never rewrites the stored trust value.
    written = store.read_latest_body(project_dir="/repo/x",
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    assert written["working_context"]["open_questions"][0]["trust"] == "inferred"


def test_brief_reverify_restores_stored_tag_on_stale_carried_item(
        tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    # #977: `daimon reverify <id>` writes a resolutions event (status
    # "reopened", the real verb's shape); the next brief counts that event ts
    # as the effective last-verified (#215's fold, no new machinery), so the
    # item renders with its stored tag again and the staleness warning
    # disappears.
    from daimon_briefing import store
    import time as _time
    monkeypatch.setenv("DAIMON_STALE_DAYS", "7")
    stale_iso = _time.strftime(
        "%Y-%m-%dT%H:%M:%SZ", _time.gmtime(_time.time() - 10 * 86400))
    cp = dict(sample_checkpoint)
    cp["working_context"] = dict(cp["working_context"])
    cp["working_context"]["open_questions"] = [{
        "text": "an old carried loop nobody rechecked",
        "trust": "inferred", "carried_from": "S-prev",
        "first_seen": stale_iso,
    }]
    store.write_checkpoint("S-mine", cp, project_dir="/repo/x", writer=Writer.HUMAN)
    written = store.read_latest_body(project_dir="/repo/x",
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    item_id = written["working_context"]["open_questions"][0]["id"]
    store.append_event(item_id, "reopened", project_dir="/repo/x", source="cli", writer=Writer.HUMAN)
    rc = cli.main(["brief", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "[~ inferred] an old carried loop nobody rechecked" in out
    assert "[? unverified]" not in out
    assert "carried item(s) unverified for" not in out


def test_brief_no_stale_note_when_nothing_stale(
        tmp_checkpoint_dir, sample_checkpoint, capsys):
    # House rule: no line, no false alarms — a briefing with no stale carried
    # items must emit NOTHING about staleness.
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    rc = cli.main(["brief", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "unverified for" not in out
    assert "world-check" not in out


def test_brief_renders_nothing_when_the_preparation_raises(
        tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    # #1132 PR 7a: a bug in the preparation (here the stale stamping) is not
    # swallowed into a briefing without its marks: one error line, rc 2, and
    # nothing rendered. (The #215/#977 fail-open it replaces hid the bug.)
    from daimon_briefing import briefing, store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)

    def _boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(briefing, "stamp_stale_carried", _boom)
    rc = cli.main(["brief", "--project", "/repo/x"])
    assert rc == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.count("\n") == 1
    assert "could not be prepared (RuntimeError)" in captured.err


def test_brief_fails_open_when_resolutions_raises(
        tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    # #103: withhold machinery must never take the briefing down with it —
    # a events fold that raises still renders the brief (no loop is closed
    # by a ledger nobody could read), exits clean, and says which ledger.
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)

    def _boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(store, "fold_resolutions", _boom)
    rc = cli.main(["brief", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Chunk threshold for the serializer" in out
    assert "⚠ events.jsonl is unreadable (fold raised RuntimeError)" in out


def test_status_suppressed_lists_withheld_item(tmp_checkpoint_dir, sample_checkpoint, capsys):
    # #103: `daimon status --suppressed` answers the brief's "N resolved
    # item(s) withheld" note with the actual listing, formatting what view.suppressed
    # decides rather than reimplementing the classification.
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    written = store.read_latest_body(project_dir="/repo/x",
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    item = written["working_context"]["open_questions"][1]
    item_id = item["id"]
    store.append_event(item_id, "resolved", project_dir="/repo/x", source="cli", writer=Writer.HUMAN)
    rc = cli.main(["status", "--suppressed", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "suppressed items (1):" in out
    assert item_id in out
    assert "Chunk threshold for the serializer" in out
    assert "resolved" in out
    # the live item must never show up in the suppressed listing
    assert "PR #6 state" not in out


def test_status_suppressed_lists_a_quarantined_item(tmp_checkpoint_dir, sample_checkpoint, capsys):
    # #1109 PR 2 review: a confirmed quarantine must show up in the
    # suppressed listing too, the same way a resolution does.
    # #1132 PR 7b: the row names the item and the record, never the text.
    from daimon_briefing import store, trust
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    written = store.read_latest_body(project_dir="/repo/x",
                                     route=store.Route.OWN,
                                     admit=store.Admit.ANY)
    item_id = next(
        i["id"] for i in written["working_context"]["open_questions"]
        if i["text"] == "Chunk threshold for the serializer")
    qid = trust.propose(text="Chunk threshold for the serializer",
                        kind="question",
                        reason="planted, not a real open question",
                        evidence=["issue:1109"], channel="cli-tty",
                        project_dir="/repo/x")
    rc = cli.main(["status", "--suppressed", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "suppressed items (1):" in out
    assert "Chunk threshold for the serializer" not in out
    assert f"{item_id}  [question] [withheld: quarantine {qid}]" in out
    # the live item must never show up in the suppressed listing
    assert "PR #6 state" not in out


def test_status_suppressed_never_lists_a_forgotten_item(
        tmp_checkpoint_dir, sample_checkpoint, capsys):
    # #1132 PR 7b: a forgotten value reads as absent here, listed or counted
    # nowhere, even when a resolution also closed it.
    from daimon_briefing import normalize, store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    written = store.read_latest_body(project_dir="/repo/x",
                                     route=store.Route.OWN,
                                     admit=store.Admit.ANY)
    item = written["working_context"]["open_questions"][1]
    store.append_event(item["id"], "resolved", project_dir="/repo/x", source="cli", writer=Writer.HUMAN)
    key = normalize.content_key(item["text"])
    store.append_event("i-gone", f"forgotten:{key}", kind="tombstone",
                       tombstone=True, project_dir="/repo/x", source="cli", writer=Writer.HUMAN)
    rc = cli.main(["status", "--suppressed", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    assert item["text"] not in out and item["id"] not in out
    assert "forgotten" not in out and "quarantine" not in out
    assert out.strip() == "no suppressed items"


def test_status_suppressed_says_so_when_the_trust_ledger_cannot_be_read(
        tmp_checkpoint_dir, sample_checkpoint, capsys):
    # never "no suppressed items": nothing can be proven not quarantined
    from daimon_briefing import config, store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    bucket = config.checkpoint_dir() / store.project_slug("/repo/x")
    with open(bucket / "trust.jsonl", "ab") as fh:
        fh.write(b"<<<<<<< HEAD\n")
    rc = cli.main(["status", "--suppressed", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "⚠ trust.jsonl is unreadable" in out
    assert "item(s) withheld while the trust ledger cannot be read" in out
    assert "no suppressed items" not in out
    assert "Chunk threshold for the serializer" not in out


def test_status_suppressed_lists_withheld_strong_belief(tmp_checkpoint_dir, sample_checkpoint, capsys):
    # #103 I2: `daimon resolve` accepts all five item kinds (schema.ITEM_LISTS),
    # but withhold used to iterate only carry._CARRIED_KINDS (3 of 5) — a
    # resolved strong_beliefs id never suppressed. Cover the gap end-to-end.
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    written = store.read_latest_body(project_dir="/repo/x",
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    item = written["epistemic_snapshot"]["strong_beliefs"][0]
    item_id = item["id"]
    store.append_event(item_id, "resolved", project_dir="/repo/x", source="cli", writer=Writer.HUMAN)
    rc = cli.main(["brief", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Extractive pinning prevents silent fact loss" not in out
    assert "1 resolved item(s) withheld" in out
    rc = cli.main(["status", "--suppressed", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "suppressed items (1):" in out
    assert item_id in out


def _q_checkpoint(sid, text, **item):
    return {"session_id": sid, "created": "2026-09-09T00:00:00Z",
            "working_context": {"active_topic": {"text": "exporter", "trust": "inferred"},
                                "open_questions": [{"text": text, "trust": "inferred",
                                                    "importance": 7, **item}],
                                "recent_decisions": []},
            "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                                   "contradictions_flagged": []}}


def test_a_live_question_sharing_a_resolved_ones_vocabulary_survives_the_brief(
        tmp_checkpoint_dir, capsys):
    """#980 through the shipping path: write, resolve, carry_forward, write,
    brief. Two different questions sharing three salient terms: the closed
    one is withheld, the live one is printed, and nothing says withheld."""
    from daimon_briefing import capture, store
    P = "/repo/x"
    closed = "should the exporter batch rows before writing the archive"
    live = "should the exporter compress the archive before writing it to disk"
    store.write_checkpoint("S1", _q_checkpoint("S1", closed, quote=closed,
                                               trust="verbatim"), project_dir=P, writer=Writer.HUMAN)
    first = store.read_latest_body(project_dir=P, route=store.Route.OWN,
                                   admit=store.Admit.ANY)
    closed_id = first["working_context"]["open_questions"][0]["id"]
    store.append_event(closed_id, "resolved", project_dir=P, source="cli", writer=Writer.HUMAN)
    merged = capture.carry_forward(_q_checkpoint("S2", live), P)
    store.write_checkpoint("S2", merged, project_dir=P, writer=Writer.HUMAN)
    assert cli.main(["brief", "--project", P]) == 0
    out = capsys.readouterr().out
    assert live in out
    assert closed not in out
    assert "withheld" not in out
    assert cli.main(["status", "--suppressed", "--project", P]) == 0
    assert "no suppressed items" in capsys.readouterr().out


def test_status_suppressed_names_an_inherited_identity_with_the_live_wording(
        tmp_checkpoint_dir, capsys):
    """#980: when a fresh item DOES inherit a closed identity (a rewording),
    the suppressed listing shows the fresh wording and says the identity was
    inherited, so a person can tell a real resolution from a match."""
    from daimon_briefing import capture, store
    P = "/repo/x"
    closed = "dead loop no longer relevant"
    reworded = "dead loop is no longer relevant now"
    store.write_checkpoint("S1", _q_checkpoint("S1", closed, quote=closed,
                                               trust="verbatim"), project_dir=P, writer=Writer.HUMAN)
    first = store.read_latest_body(project_dir=P, route=store.Route.OWN,
                                   admit=store.Admit.ANY)
    closed_id = first["working_context"]["open_questions"][0]["id"]
    store.append_event(closed_id, "resolved", project_dir=P, source="cli", writer=Writer.HUMAN)
    merged = capture.carry_forward(_q_checkpoint("S2", reworded), P)
    store.write_checkpoint("S2", merged, project_dir=P, writer=Writer.HUMAN)
    assert cli.main(["status", "--suppressed", "--project", P]) == 0
    out = capsys.readouterr().out
    assert closed_id in out
    assert reworded in out
    assert closed not in out
    assert "identity inherited from a resolved item" in out


def test_status_suppressed_none_prints_message(tmp_checkpoint_dir, sample_checkpoint, capsys):
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    rc = cli.main(["status", "--suppressed", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    assert out.strip() == "no suppressed items"


# ---- #14: withhold's third outcome, end-to-end (brief annotation + status subsection) ----


def test_brief_shows_annotation_and_status_lists_subsection(
        tmp_checkpoint_dir, sample_checkpoint, capsys):
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    written = store.read_latest_body(project_dir="/repo/x",
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    item = written["working_context"]["recent_decisions"][0]
    item_id = item["id"]
    # new-id must be serializer-shaped (kind initial + hex slice) — withhold's
    # #14 shape gate refuses anything else, so the fixture uses a real shape.
    store.append_event(item_id, "supersede-candidate:r-9f3a2b", project_dir="/repo/x", source="cli", writer=Writer.HUMAN)

    rc = cli.main(["brief", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "likely superseded by r-9f3a2b" in out
    assert f"daimon resolve {item_id} --status superseded-by:r-9f3a2b" in out

    rc = cli.main(["status", "--suppressed", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "likely superseded (unconfirmed):" in out
    assert item_id in out
    assert "r-9f3a2b" in out
    # #111: the subsection prints both the confirm and the reject command,
    # so a human who disagrees with the guess has a printed path.
    assert f"daimon resolve {item_id} --status superseded-by:r-9f3a2b" in out
    assert f"daimon reverify {item_id}" in out


def test_transient_field_never_persisted(tmp_checkpoint_dir, sample_checkpoint, capsys):
    # The `_supersede_candidate` stamp lives ONLY on withhold's returned copy —
    # no writer ever persists it. Run a brief (which triggers withhold), then
    # re-read the checkpoint straight off disk and confirm it never appears.
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    written = store.read_latest_body(project_dir="/repo/x",
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    item_id = written["working_context"]["recent_decisions"][0]["id"]
    store.append_event(item_id, "supersede-candidate:r-9f3a2b", project_dir="/repo/x", source="cli", writer=Writer.HUMAN)

    rc = cli.main(["brief", "--project", "/repo/x"])
    assert rc == 0
    capsys.readouterr()

    path = store.project_latest_path("/repo/x")
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert "_supersede_candidate" not in json.dumps(on_disk)


def test_recall_rejects_nonpositive_limit(tmp_checkpoint_dir, capsys):
    # --limit 0 / -N used to clamp silently to 1 result. Reject loudly.
    rc = cli.main(["recall", "anything", "--limit", "0"])
    err = capsys.readouterr().err
    assert rc == 2
    assert "limit" in err.lower()
    rc = cli.main(["recall", "anything", "--limit", "-3"])
    assert rc == 2


def test_configure_interactive_api_key_uses_getpass(monkeypatch, capsys):
    # The api_key prompt must not echo the secret to the terminal: it goes
    # through getpass, never through the plain input() _prompt.
    import getpass as getpass_mod
    from daimon_briefing import configure as configure_mod, render as render_mod

    monkeypatch.setattr(configure_mod, "status", lambda: {"ready": False})
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)

    asked = []
    answers = {"backend": "litellm", "base_url": "", "model": ""}

    def fake_prompt(q):
        asked.append(q)
        for key, val in answers.items():
            if key in q:
                return val
        return ""

    monkeypatch.setattr(cli, "_prompt", fake_prompt)
    monkeypatch.setattr(getpass_mod, "getpass", lambda prompt="": "sk-secret")

    written = {}

    def fake_write_env(updates):
        written.update(updates)
        return Path("/dev/null")

    monkeypatch.setattr(configure_mod, "write_env", fake_write_env)
    monkeypatch.setattr(render_mod, "render_configure", lambda st: None)

    rc = cli.main(["configure"])
    assert rc == 0
    assert written.get("DAIMON_LLM_API_KEY") == "sk-secret"
    assert not any("api_key" in q for q in asked)


def test_team_sync_project_flag_warns_ignored(monkeypatch, capsys):
    # `team sync --project` is accepted "for CLI symmetry" but does nothing —
    # a scoped sync must say it's ignored, not silently sync everything.
    from daimon_briefing import teamsync
    monkeypatch.setattr(teamsync, "git_available", lambda: False)
    rc = cli.main(["team", "sync", "--project", "/repo/x"])
    assert rc == 0
    assert "project" in capsys.readouterr().err.lower()


# ---- #28 S1: transcript path on spawn lines — hung sessions become healable ----


def test_session_ledger_reads_transcript_from_spawn_line():
    # A crashed/killed child never writes an error line, so the spawn line is
    # the only place the transcript path can survive. The ledger must pick it
    # up from there (#28).
    text = ("2026-06-10T12:00:00Z session-end: spawned serialize for A "
            "(reason: exit, project: /p/A) (transcript: /t/A.jsonl)")
    led = cli._session_ledger(text, now=0.0)
    assert led["A"]["transcript"] == "/t/A.jsonl"
    assert led["A"]["project"] == "/p/A"  # project parse unaffected by the suffix
    assert led["A"]["result_kind"] is None


def test_outstanding_hung_with_live_transcript_is_healable():
    # F1 (audit): kill -9 mid-serialize lost the checkpoint AND heal declared
    # it unrepairable even though the transcript was still on disk. With the
    # transcript recorded at spawn time, a hung session becomes healable.
    ledger = {"X": _led(result_kind=None, result_line=None, spawn_age=3600)}
    out = cli._outstanding_failures(ledger, 0.0, lambda sid: False, 1800, lambda p: True)
    assert out[0]["kind"] == "hung"
    assert out[0]["class"] == "healable"
    assert out[0]["transcript"] == "/t/X.jsonl"


def test_outstanding_hung_without_transcript_stays_hung():
    ledger = {"X": _led(result_kind=None, result_line=None, spawn_age=3600,
                        transcript=None)}
    out = cli._outstanding_failures(ledger, 0.0, lambda sid: False, 1800, lambda p: True)
    assert out[0]["class"] == "hung"


def test_outstanding_hung_transcript_gone_is_lost():
    ledger = {"X": _led(result_kind=None, result_line=None, spawn_age=3600)}
    out = cli._outstanding_failures(ledger, 0.0, lambda sid: False, 1800, lambda p: False)
    assert out[0]["class"] == "lost"


def test_outstanding_hung_already_retried_stays_hung():
    # One-retry-ever policy (#26) applies to hung heals too: a healed-hung
    # session that hangs again must not loop.
    ledger = {"X": _led(result_kind=None, result_line=None, spawn_age=3600,
                        retried=True)}
    out = cli._outstanding_failures(ledger, 0.0, lambda sid: False, 1800, lambda p: True)
    assert out[0]["class"] == "hung"


def test_heal_plan_targets_hung_healable(tmp_checkpoint_dir, tmp_path):
    # End-to-end through the pure plan: a hung spawn whose transcript is still
    # on disk becomes the heal target instead of an unrepairable skip.
    from datetime import datetime, timezone
    transcript = tmp_path / "H.jsonl"
    transcript.write_text("{}\n")
    text = ("2026-06-10T12:00:00Z session-end: spawned serialize for H "
            f"(reason: exit, project: /p/H) (transcript: {transcript})")
    now = datetime(2026, 6, 10, 13, 0, 0, tzinfo=timezone.utc).timestamp()
    plan = cli._heal_plan(text, now)
    assert plan["target"] is not None
    assert plan["target"]["sid"] == "H"
    assert plan["target"]["transcript"] == str(transcript)


# ---- #28 S2: serialize-crash.log stops being a write-only dead-drop ----


def test_crash_log_info_missing_file_is_none(tmp_path):
    assert cli._crash_log_info(tmp_path / "nope.log", now=0.0) is None


def test_crash_log_info_empty_file_is_none(tmp_path):
    p = tmp_path / "serialize-crash.log"
    p.write_text("")
    assert cli._crash_log_info(p, now=0.0) is None


def test_crash_log_info_reports_last_line_and_header_age(tmp_path):
    # #194: age comes from the #92 header stamp, NOT file mtime — a later
    # stray write must not make an old crash look fresh (mtime deliberately
    # newer than the stamp here to prove the header wins).
    p = tmp_path / "serialize-crash.log"
    p.write_text(
        "--- crash 2026-07-09T00:00:00Z pid=123 cmd=serialize ---\n"
        "Traceback (most recent call last):\n"
        '  File "x.py", line 1, in <module>\n'
        "OSError: [Errno 28] No space left on device\n"
    )
    import os
    os.utime(p, (9e9, 9e9))
    now = datetime(2026, 7, 9, 0, 5, 0, tzinfo=timezone.utc).timestamp()
    info = cli._crash_log_info(p, now=now)
    assert info["last_line"] == "OSError: [Errno 28] No space left on device"
    assert info["age_seconds"] == 300
    assert info["age"] == "5m"
    assert info["path"] == str(p)


def test_crash_log_info_redacts_secrets_in_the_exception_line(tmp_path):
    # #513: the crash log holds raw child stderr, and status prints its
    # exception line — the one disk-read-to-display path that never passed
    # redact_text. An exception message can embed a live credential
    # (requests errors echo URLs, config errors echo the offending value).
    p = tmp_path / "serialize-crash.log"
    p.write_text(
        "--- crash 2026-07-09T00:00:00Z pid=123 cmd=serialize ---\n"
        "Traceback (most recent call last):\n"
        '  File "x.py", line 1, in <module>\n'
        "ValueError: bad credential AKIA1234567890ABCDEF rejected\n"
    )
    info = cli._crash_log_info(p, now=0.0)
    assert "AKIA1234567890ABCDEF" not in info["last_line"]
    assert "[redacted:aws-key]" in info["last_line"]


def test_tail_log_info_redacts_secrets_in_the_error_line(tmp_path):
    # #513: same rule for recall-error.log's breadcrumb tail.
    p = tmp_path / "recall-error.log"
    p.write_text("2026-07-09T00:00:00Z rebuild failed: "
                 "token xoxb-1234567890-abcdefghij leaked into the error\n")
    info = cli._tail_log_info(p, now=0.0)
    assert "xoxb-1234567890-abcdefghij" not in info["last_line"]
    assert "[redacted:slack-token]" in info["last_line"]


def test_crash_log_info_warnings_only_is_none(tmp_path):
    # #194: pre-fix, lastResort dumped serializer WARNINGs into this file and
    # status misreported them as a crash. No `--- crash ` header -> no crash.
    p = tmp_path / "serialize-crash.log"
    p.write_text(
        "quote verification: downgraded verbatim->inferred: some item text\n"
        "quote verification: downgraded verbatim->inferred: another item\n"
    )
    assert cli._crash_log_info(p, now=0.0) is None


def test_crash_log_info_mixed_reports_crash_block(tmp_path):
    # Warnings before AND after the crash block: the reported line is still
    # the traceback's exception line, not a stray trailing warning.
    p = tmp_path / "serialize-crash.log"
    p.write_text(
        "quote verification: downgraded verbatim->inferred: pre-crash noise\n"
        "--- crash 2026-07-09T00:00:00Z pid=123 cmd=serialize ---\n"
        "Traceback (most recent call last):\n"
        '  File "x.py", line 1, in <module>\n'
        "RuntimeError: child exploded\n"
        "quote verification: downgraded verbatim->inferred: post-crash noise\n"
    )
    info = cli._crash_log_info(p, now=0.0)
    assert info["last_line"] == "RuntimeError: child exploded"


def test_crash_log_info_reports_last_of_multiple_crashes(tmp_path):
    p = tmp_path / "serialize-crash.log"
    p.write_text(
        "--- crash 2026-07-08T00:00:00Z pid=1 cmd=serialize ---\n"
        "Traceback (most recent call last):\n"
        '  File "x.py", line 1, in <module>\n'
        "OSError: old crash\n"
        "--- crash 2026-07-09T00:00:00Z pid=2 cmd=serialize ---\n"
        "Traceback (most recent call last):\n"
        '  File "y.py", line 2, in <module>\n'
        "ValueError: new crash\n"
    )
    now = datetime(2026, 7, 9, 0, 5, 0, tzinfo=timezone.utc).timestamp()
    info = cli._crash_log_info(p, now=now)
    assert info["last_line"] == "ValueError: new crash"
    assert info["age_seconds"] == 300  # newest header's stamp, not the old one


def test_crash_log_info_bad_header_stamp_falls_back_to_mtime(tmp_path):
    p = tmp_path / "serialize-crash.log"
    p.write_text(
        "--- crash NOT-A-STAMP pid=1 cmd=serialize ---\n"
        "Traceback (most recent call last):\n"
        '  File "x.py", line 1, in <module>\n'
        "OSError: boom\n"
    )
    import os
    os.utime(p, (1000.0, 1000.0))
    info = cli._crash_log_info(p, now=1300.0)
    assert info["last_line"] == "OSError: boom"
    assert info["age_seconds"] == 300


def test_status_json_includes_crash_info(tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    from daimon_briefing import config, store
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    crash = config.log_dir() / "serialize-crash.log"
    crash.parent.mkdir(parents=True, exist_ok=True)
    crash.write_text(
        "--- crash 2026-07-09T00:00:00Z pid=123 cmd=serialize ---\n"
        "RuntimeError: child exploded\n"
    )
    rc = cli.main(["status", "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["crash"]["last_line"] == "RuntimeError: child exploded"


def test_status_plain_shows_crash_line(tmp_checkpoint_dir, sample_checkpoint, capsys):
    from daimon_briefing import config, store
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    crash = config.log_dir() / "serialize-crash.log"
    crash.parent.mkdir(parents=True, exist_ok=True)
    crash.write_text(
        "--- crash 2026-07-09T00:00:00Z pid=123 cmd=serialize ---\n"
        "RuntimeError: child exploded\n"
    )
    rc = cli.main(["status"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "last serialize crash" in out.lower()
    assert "RuntimeError: child exploded" in out


def test_status_plain_shows_recall_index_attribution(
        tmp_checkpoint_dir, sample_checkpoint, capsys):
    # #233: dark matter must be visible — a stampless legacy flat file indexes
    # with project_slug NULL and only status can tell the user it exists.
    from daimon_briefing import config, recall, store
    store.write_checkpoint("S1", sample_checkpoint, project_dir="/p/A", writer=Writer.HUMAN)
    (config.checkpoint_dir() / "S9.json").write_text(json.dumps({
        "session_id": "S9",
        "working_context": {
            "active_topic": {"text": "orphaned prior work", "trust": "inferred"},
            "open_questions": [], "recent_decisions": [],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                               "contradictions_flagged": []},
    }), encoding="utf-8")
    recall.rebuild()
    capsys.readouterr()
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "recall index:" in out
    assert "unattributed — reachable only via recall --all-projects" in out


def test_status_plain_recall_index_clause_drops_when_fully_attributed(
        tmp_checkpoint_dir, sample_checkpoint, capsys):
    # Silence stays the default: a fully-stamped store shows the count with
    # no dark-matter clause.
    from daimon_briefing import recall, store
    store.write_checkpoint("S1", sample_checkpoint, project_dir="/p/A", writer=Writer.HUMAN)
    recall.rebuild()
    capsys.readouterr()
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "recall index:" in out
    assert "unattributed" not in out


def test_status_rich_shows_recall_index_attribution(
        tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    # #29 mirror rule: the rich path must state the same fact as plain.
    pytest.importorskip("rich")
    from daimon_briefing import config, recall, render, store
    monkeypatch.setattr(render, "supports_rich", lambda: True)
    store.write_checkpoint("S1", sample_checkpoint, project_dir="/p/A", writer=Writer.HUMAN)
    (config.checkpoint_dir() / "S9.json").write_text(json.dumps({
        "session_id": "S9",
        "working_context": {
            "active_topic": {"text": "orphaned prior work", "trust": "inferred"},
            "open_questions": [], "recent_decisions": [],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                               "contradictions_flagged": []},
    }), encoding="utf-8")
    recall.rebuild()
    capsys.readouterr()
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "recall index:" in out
    assert "unattributed" in out


def test_status_plain_no_recall_index_line_without_db(
        tmp_checkpoint_dir, sample_checkpoint, capsys):
    # No index on disk -> no line, and status must NOT build one as a side
    # effect (the helper is read-only by contract).
    from daimon_briefing import config, store
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "recall index:" not in out
    assert not config.recall_db().exists()


def test_status_plain_no_crash_line_for_warnings_only_log(
        tmp_checkpoint_dir, sample_checkpoint, capsys):
    # #194: the live misreport — lastResort warnings in serialize-crash.log
    # made status render "last serialize crash" for a healthy pipeline.
    from daimon_briefing import config, store
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    crash = config.log_dir() / "serialize-crash.log"
    crash.parent.mkdir(parents=True, exist_ok=True)
    crash.write_text(
        "quote verification: downgraded verbatim->inferred: some item\n")
    rc = cli.main(["status"])
    assert rc == 0
    assert "last serialize crash" not in capsys.readouterr().out.lower()


def test_status_plain_no_crash_line_when_log_absent(tmp_checkpoint_dir, sample_checkpoint, capsys):
    from daimon_briefing import store
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    rc = cli.main(["status"])
    assert rc == 0
    assert "last serialize crash" not in capsys.readouterr().out.lower()


# ---- #194: serializer diagnostics land in serialize.log, not the crash file ----


@pytest.fixture
def _detach_serialize_log_handler():
    # The #194 handler survives on the package logger across tests (module
    # state); detach so a later test's DAIMON_LOG_DIR repoint starts clean.
    yield
    pkg = logging.getLogger("daimon_briefing")
    for h in list(pkg.handlers):
        if getattr(h, "_daimon_serialize_log", None):
            pkg.removeHandler(h)
            h.close()


def test_serialize_routes_downgrade_warning_to_serialize_log(
        tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, capsys,
        monkeypatch, _detach_serialize_log_handler):
    # A quote-verification downgrade must land in serialize.log as a CONTENT
    # HASH, never the item text (#616 — supersedes #194's untruncated
    # payload: logs/*.log is declared exempt-no-plaintext, and the writers
    # carry that claim). The hash is content_key of the text, so "which item
    # downgraded" stays answerable against the stored item.
    item_text = ("the item text runs well past eighty characters so the old "
                 "prefix cap would have cut it long before END-OF-ITEM")
    payload = json.dumps({
        "session_id": "sample_transcript",
        "working_context": {
            "active_topic": {"text": "t", "trust": "inferred"},
            "open_questions": [
                {"text": item_text, "trust": "verbatim",
                 "quote": "THIS QUOTE APPEARS NOWHERE IN THE TRANSCRIPT"}
            ],
            "recent_decisions": [],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []},
    })
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(payload))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    rc = cli.main(["serialize", str(FIXTURES / "sample_transcript.md")])
    assert rc == 0
    log = (tmp_log_dir / "serialize.log").read_text()
    assert "downgraded verbatim->inferred" in log
    assert "END-OF-ITEM" not in log  # item text never reaches the log (#616)
    from daimon_briefing import normalize
    assert normalize.content_key(item_text) in log


def test_attach_serialize_log_handler_is_idempotent(
        tmp_log_dir, _detach_serialize_log_handler):
    # Repeat in-process serializes (tests, heal after serialize) must not
    # stack handlers — each record appears exactly once.
    cli._attach_serialize_log_handler()
    cli._attach_serialize_log_handler()
    pkg = logging.getLogger("daimon_briefing")
    ours = [h for h in pkg.handlers if getattr(h, "_daimon_serialize_log", None)]
    assert len(ours) == 1
    logging.getLogger("daimon_briefing.serializer").warning("once-sentinel")
    assert (tmp_log_dir / "serialize.log").read_text().count("once-sentinel") == 1


def test_attach_serialize_log_handler_follows_log_dir_repoint(
        tmp_path, monkeypatch, _detach_serialize_log_handler):
    # DAIMON_LOG_DIR changed between attaches (test isolation) -> the stale
    # handler is replaced, records land in the NEW dir only.
    a = tmp_path / "a"
    b = tmp_path / "b"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(a))
    cli._attach_serialize_log_handler()
    monkeypatch.setenv("DAIMON_LOG_DIR", str(b))
    cli._attach_serialize_log_handler()
    pkg = logging.getLogger("daimon_briefing")
    ours = [h for h in pkg.handlers if getattr(h, "_daimon_serialize_log", None)]
    assert len(ours) == 1
    logging.getLogger("daimon_briefing.serializer").warning("repoint-sentinel")
    assert "repoint-sentinel" in (b / "serialize.log").read_text()
    assert not (a / "serialize.log").exists() or \
        "repoint-sentinel" not in (a / "serialize.log").read_text()


def test_serialize_log_handler_suppresses_lastresort_stderr(
        tmp_log_dir, capsys, _detach_serialize_log_handler):
    # The whole #194 chain starts with logging.lastResort dumping WARNINGs to
    # stderr (which spawn_serialize points at serialize-crash.log). A handler
    # anywhere on the logger chain suppresses lastResort — prove it with root
    # handlers cleared (pytest's own capture handler would mask the check).
    cli._attach_serialize_log_handler()
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers[:] = []
    try:
        logging.getLogger("daimon_briefing.serializer").warning("stderr-sentinel")
    finally:
        root.handlers[:] = saved
    assert "stderr-sentinel" not in capsys.readouterr().err
    assert "stderr-sentinel" in (tmp_log_dir / "serialize.log").read_text()


def test_serialize_survives_unwritable_log_dir(
        tmp_path, tmp_checkpoint_dir, fake_chat_factory, capsys, monkeypatch,
        _detach_serialize_log_handler):
    # Fail open: a log dir that cannot exist (parent is a FILE) must not fail
    # the serialize itself.
    blocker = tmp_path / "blocked"
    blocker.write_text("")
    monkeypatch.setenv("DAIMON_LOG_DIR", str(blocker / "logs"))
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json()))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    rc = cli.main(["serialize", str(FIXTURES / "sample_transcript.md")])
    assert rc == 0
    assert "wrote checkpoint" in capsys.readouterr().out


def test_attach_serialize_log_handler_fails_open_on_log_dir_error(
        monkeypatch, _detach_serialize_log_handler):
    # Fail open one seam earlier than the unwritable-dir case: config.log_dir()
    # itself raising (bad DAIMON_LOG_DIR expansion, broken config) must leave
    # the logger untouched instead of failing the serialize.
    def boom():
        raise RuntimeError("no log dir")
    monkeypatch.setattr(cli.config, "log_dir", boom)
    cli._attach_serialize_log_handler()
    pkg = logging.getLogger("daimon_briefing")
    assert not [h for h in pkg.handlers
                if getattr(h, "_daimon_serialize_log", None)]


def test_diagnostic_lines_are_invisible_to_ledger_parsers(tmp_log_dir):
    # The timestamped `<iso> LEVEL logger: message` shape must never match a
    # ledger regex — a diagnostic that parses as a result/spawn would corrupt
    # status/heal/stats. (Load-bearing contract, see ledger.py header.)
    diag = ("2026-07-09T12:00:00Z WARNING daimon_briefing.serializer: "
            "quote verification: downgraded verbatim->inferred: error: fake")
    assert not cli._SPAWN_RE.match(diag)
    assert not cli._RESULT_OK_RE.match(diag)
    assert not cli._RESULT_ERR_RE.match(diag)
    assert not cli._LEDGER_SKIP_RE.match(diag)
    lines = [
        "2026-07-09T11:59:00Z session-end: spawned serialize for S9 "
        "(reason: end, project: /p) (transcript: /t/S9.md)",
        diag,
        "wrote checkpoint: /tmp/S9.json (took 7s)",
    ]
    _write_log(tmp_log_dir, lines)
    parsed = cli._parse_serialize_log(tmp_log_dir / "serialize.log", now=0.0)
    assert parsed["spawn"]["session_id"] == "S9"
    assert parsed["result"]["outcome"] == "success"


# ---- #28 S3+S4: disabled banner + skipped-session visibility ----


def test_status_health_disabled_is_top_warning():
    # F4 (audit): DAIMON_DISABLE=1 silently stops capture; status never said so.
    h = cli._status_health(_proj(), {"exists": True, "same_session_as_project": True},
                           [], [], now=1000.0, disabled=True)
    assert h["ok"] is False
    assert "DAIMON_DISABLE" in h["verdict"]
    assert "capture is OFF" in h["verdict"]


def test_status_health_not_disabled_unchanged():
    h = cli._status_health(_proj(), {"exists": True, "same_session_as_project": True},
                           [], [], now=1000.0, disabled=False)
    assert h["ok"] is True


def test_status_shows_disabled_banner(tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    from daimon_briefing import store
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    rc = cli.main(["status"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "DAIMON_DISABLE" in out and "capture is OFF" in out


def test_status_json_reports_disabled(tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    from daimon_briefing import store
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    cli.main(["status", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data["disabled"] is True


def test_status_counts_recent_skipped_sessions(
        tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys, monkeypatch):
    # F5 (audit): a too-short session skips serialize by design, but status
    # implied the session was captured. Surface the count.
    from daimon_briefing import store
    store.write_checkpoint("S-prev", sample_checkpoint, project_dir="/p/A", writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    _write_log(tmp_log_dir, [
        "2026-06-10T12:00:00Z session-end: spawned serialize for S-tiny (reason: exit, project: /p/A)",
        "skipped serialize for S-tiny: too short (3 < 10 messages)",
    ])
    rc = cli.main(["status", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data["skipped_recent"] == 1
    rc = cli.main(["status"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "skipped" in out and "too short" in out


def test_status_no_skip_line_when_none(tmp_checkpoint_dir, sample_checkpoint, capsys):
    from daimon_briefing import store
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    cli.main(["status"])
    assert "skipped" not in capsys.readouterr().out


def test_status_surfaces_recall_error(tmp_checkpoint_dir, sample_checkpoint, capsys):
    # #28 S5: the recall breadcrumb must reach status, or it's a second
    # dead-drop.
    from daimon_briefing import config, store
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    p = config.log_dir() / "recall-error.log"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("2026-07-03T10:00:00Z search: OSError: disk full\n")
    rc = cli.main(["status", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert "disk full" in data["recall_error"]["last_line"]
    rc = cli.main(["status"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "last recall error" in out


def test_serialize_result_line_marks_llm_fallback(
        tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, capsys, monkeypatch):
    # #28 S6 (F2): a gateway outage silently swapped in the weaker command
    # backend and stamped plain success. The result line — which status shows
    # verbatim — must carry the downgrade.
    from daimon_briefing import llm

    def chat_with_fallback(*a, **k):
        llm.note_fallback_used()  # simulate llm.chat falling back mid-serialize
        return fake_chat_factory(_valid_json("S-fb"))(*a, **k)

    monkeypatch.setattr(cli, "_chat", chat_with_fallback)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    rc = cli.main(["serialize", str(FIXTURES / "sample_transcript.md")])
    assert rc == 0
    out = capsys.readouterr().out
    assert "[fallback backend]" in out
    log_text = (tmp_log_dir / "serialize.log").read_text(encoding="utf-8")
    assert "[fallback backend]" in log_text
    # the marked line still parses as a success for status/ledger
    led = cli._session_ledger(log_text, now=0.0)
    assert led["sample_transcript"]["result_kind"] == "success"


def test_serialize_result_line_clean_without_fallback(
        tmp_checkpoint_dir, fake_chat_factory, capsys, monkeypatch):
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json("S-nf")))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    rc = cli.main(["serialize", str(FIXTURES / "sample_transcript.md")])
    assert rc == 0
    assert "[fallback backend]" not in capsys.readouterr().out


def test_spawn_re_recognizes_windsurf_cascade_prefix():
    # cli.py hard rule: a new host adapter MUST add its prefix to _SPAWN_RE or
    # its serializes are invisible to status/hung detection/heal (#35).
    text = ("2026-07-03T23:00:00Z windsurf-cascade: spawned serialize for T-1 "
            "(project: /p/A) (transcript: /t/T-1.md)")
    led = cli._session_ledger(text, now=0.0)
    assert led["T-1"]["spawned"] is True
    assert led["T-1"]["transcript"] == "/t/T-1.md"
    assert led["T-1"]["project"] == "/p/A"


def test_spawn_re_recognizes_windsurf_finalizer_prefix():
    # #42: the debounced finalizer spawns serializes of its own. Same hard
    # rule as any host adapter — its prefix must be in _SPAWN_RE or those
    # spawns are invisible to status/hung detection/heal.
    text = ("2026-07-10T23:00:00Z windsurf-finalizer: spawned serialize for T-2 "
            "(project: /p/A) (transcript: /t/T-2.md)")
    led = cli._session_ledger(text, now=0.0)
    assert led["T-2"]["spawned"] is True
    assert led["T-2"]["transcript"] == "/t/T-2.md"
    assert led["T-2"]["project"] == "/p/A"


def test_stats_host_re_counts_windsurf_finalizer(tmp_log_dir):
    # #42: _STATS_HOST_RE is deliberately the same alternation as _SPAWN_RE —
    # the finalizer's fires must show up in per-host capture counts too.
    from daimon_briefing import ledger
    _write_log(tmp_log_dir, [
        "2026-07-10T11:00:00Z windsurf-finalizer: spawned serialize for W2 "
        "(project: /p/B) (transcript: /t/W2.md)",
    ])
    assert ledger._stats_capture()["hosts"]["windsurf-finalizer"] == 1


def test_stats_capture_too_short_error_lines_count_as_skipped(tmp_log_dir):
    # #235: pre-0.2.0 logs carry too-short outcomes in error shape (the write
    # side skips them since e2eb989). The fold reclassifies retroactively so
    # `errors` means "capture should have worked and didn't" — nothing else.
    from daimon_briefing import ledger
    _write_log(tmp_log_dir, [
        "error: transcript too short (2 < 10 messages) "
        "(transcript: /t/S1.jsonl) after 0s",
        "error: transcript too short (0 < 10 messages)",
        "error: LLM call failed on transcript: ChatError: unreachable "
        "(transcript: /t/S2.jsonl) after 12s",
        "skipped serialize for S3: transcript too short (4 < 10 messages)",
    ])
    cap = ledger._stats_capture()
    assert cap["errors"] == 1        # only the LLM failure
    assert cap["skipped"] == 3       # both fossils join the real skip line


# ---- #300: adjacent-identical result lines are one serialize, logged twice ----


def test_stats_capture_collapses_adjacent_duplicate_result_lines(tmp_log_dir):
    # #300: a hook that redirected the child's stdout into serialize.log wrote
    # every result line twice — the CLI prints it AND logs it first-class
    # (cli.py: print + _append_serialize_log). The write side is fixed
    # (spawn_serialize sets stdout=DEVNULL), but historical logs carry the
    # doubles forever, and this fold is what `status` reports. One serialize
    # must count once, and its duration must not be counted twice.
    from daimon_briefing import ledger
    _write_log(tmp_log_dir, [
        "2026-07-12T01:12:35Z codex-stop: spawned serialize for A (project: /p/A)",
        "wrote checkpoint: /c/A.json (took 114s)",
        "wrote checkpoint: /c/A.json (took 114s)",
    ])
    cap = ledger._stats_capture()
    assert cap["success"] == 1
    assert cap["total_serialize_seconds"] == 114
    assert cap["max_serialize_seconds"] == 114


def test_stats_capture_keeps_non_adjacent_identical_results(tmp_log_dir):
    # The dedupe key is ADJACENCY, not payload equality. Two genuine serializes
    # of one session are separated by their own spawn lines, and an immediate
    # genuine re-run is short-circuited to a `skipped` line by the
    # transcript_unchanged guard (#185/#296) — so identical payloads that are
    # NOT neighbours are real repeats and must both count.
    from daimon_briefing import ledger
    _write_log(tmp_log_dir, [
        "2026-07-12T01:12:35Z codex-stop: spawned serialize for A (project: /p/A)",
        "wrote checkpoint: /c/A.json (took 114s)",
        "2026-07-12T01:19:36Z codex-stop: spawned serialize for A (project: /p/A)",
        "wrote checkpoint: /c/A.json (took 114s)",
    ])
    cap = ledger._stats_capture()
    assert cap["success"] == 2
    assert cap["total_serialize_seconds"] == 228


def test_stats_capture_collapses_adjacent_duplicate_error_and_skip_lines(tmp_log_dir):
    # The doubling rides on the print+log path, which every result line shares —
    # errors and skips double exactly like successes.
    from daimon_briefing import ledger
    _write_log(tmp_log_dir, [
        "error: LLM call failed on transcript: ChatError: unreachable "
        "(transcript: /t/S2.jsonl) after 12s",
        "error: LLM call failed on transcript: ChatError: unreachable "
        "(transcript: /t/S2.jsonl) after 12s",
        "skipped serialize for S3: transcript too short (4 < 10 messages)",
        "skipped serialize for S3: transcript too short (4 < 10 messages)",
    ])
    cap = ledger._stats_capture()
    assert cap["errors"] == 1
    assert cap["skipped"] == 1


def test_stats_capture_dedupe_does_not_inflate_fallback_count(tmp_log_dir):
    # #28's [fallback backend] marker is a suffix on the success line, so a
    # doubled success doubled the downgrade count too.
    from daimon_briefing import ledger
    _write_log(tmp_log_dir, [
        "wrote checkpoint: /c/A.json (took 9s) [fallback backend]",
        "wrote checkpoint: /c/A.json (took 9s) [fallback backend]",
    ])
    cap = ledger._stats_capture()
    assert cap["success"] == 1
    assert cap["fallback_serializes"] == 1


def test_stats_capture_counts_fallback_attempts(tmp_log_dir):
    # #341: fallback_serializes counts SUCCESSES only, so a fallback that
    # runs and dies is invisible — exactly how 6+ dead-on-arrival entries hid
    # in the field. The chat() entry warning line is the attempt marker.
    from daimon_briefing import ledger
    _write_log(tmp_log_dir, [
        "2026-07-16T01:00:00Z WARNING daimon_briefing.llm: "
        "llm.fallback backend=command (litellm failed)",
        "error: LLM deadline exhausted before command backend",
        "2026-07-17T01:00:00Z WARNING daimon_briefing.llm: "
        "llm.fallback backend=command (litellm failed)",
        "wrote checkpoint: /c/A.json (took 9s) [fallback backend]",
    ])
    cap = ledger._stats_capture()
    assert cap["fallback_attempts"] == 2
    assert cap["fallback_serializes"] == 1
    assert cap["errors"] == 1


def test_stats_capture_counts_starved_before_backend(tmp_log_dir):
    # #742: a deadline that dies before the command backend runs a single call
    # is its own class — the budget starved the call, the backend never failed.
    # It stays an error (capture should have worked) AND is tagged starved.
    from daimon_briefing import ledger
    _write_log(tmp_log_dir, [
        "error: LLM call failed on merge level 1, group 1 of 1: ChatError: "
        "LLM deadline exhausted before command backend "
        "(transcript: /t/S1.jsonl) after 840s",
        "error: LLM call failed on transcript: ChatError: unreachable "
        "(transcript: /t/S2.jsonl) after 12s",
    ])
    cap = ledger._stats_capture()
    assert cap["errors"] == 2
    assert cap["starved"] == 1


def test_stats_capture_window_counts_starved(tmp_log_dir):
    from datetime import datetime, timezone
    from daimon_briefing import ledger
    _write_log(tmp_log_dir, [
        "2026-07-16T01:00:00Z session-end: spawn serialize for S1",
        "error: LLM call failed on chunk 1 of 2: ChatError: "
        "LLM deadline exhausted before command backend "
        "(transcript: /t/S1.jsonl) after 420s",
    ])
    cap = ledger._stats_capture(
        now=datetime(2026, 7, 17, tzinfo=timezone.utc))
    assert cap["window"]["starved"] == 1


def test_stats_capture_chained_rescue_failure_is_not_starved(tmp_log_dir):
    # #748 chains "...; primary: LLM deadline exhausted before command
    # backend" into the rescue's own error line — that rescue RAN and failed,
    # so the bare-substring starved match must not fire on the chained shape.
    # Only a bare primary starved line is a starved call.
    from daimon_briefing import ledger
    _write_log(tmp_log_dir, [
        "error: LLM call failed on transcript: ChatError: rescue failed: "
        "command backend exited 2 (stderr: /x); primary: LLM deadline "
        "exhausted before command backend (transcript: /t/S1.jsonl) after 840s",
        "error: LLM deadline exhausted before command backend "
        "(transcript: /t/S2.jsonl) after 840s",
    ])
    cap = ledger._stats_capture()
    assert cap["errors"] == 2
    assert cap["starved"] == 1


def test_cli_mcp_serve_registered_and_honors_kill_switch(monkeypatch):
    # #261: `daimon mcp serve` exists; disabled daimon refuses to serve but
    # exits 0 — it must never break a host's MCP startup.
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    assert cli.main(["mcp", "serve"]) == 0


def test_cli_mcp_help_lists_serve(capsys):
    with pytest.raises(SystemExit):
        cli.main(["mcp", "--help"])
    assert "serve" in capsys.readouterr().out


def test_status_payload_matches_status_json_output(
    tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys, monkeypatch
):
    # #261: the MCP status tool must serve byte-identical facts to
    # `daimon status --json` — one payload assembler, two consumers.
    from daimon_briefing import store

    store.write_checkpoint("S-prev", sample_checkpoint, project_dir="/p/A", writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    _write_log(tmp_log_dir, [
        "2026-06-10T12:00:00Z session-end: spawned serialize for S-prev "
        "(reason: exit, project: /p/A)",
        "wrote checkpoint: /tmp/ck/S-prev.json (took 7s)",
    ])
    # #631: the assertion is about the ASSEMBLER, not the wall clock — but
    # each call fetches its own `now`, so a second boundary between the two
    # builds skewed every age/freshness field by one and flaked CI. Freeze
    # both clock sources for the comparison; ticking is exercised on purpose
    # in the repro that filed the issue, not here.
    frozen = time.time()
    monkeypatch.setattr(time, "time", lambda: frozen)
    frozen_dt = datetime.now(timezone.utc)

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return frozen_dt.astimezone(tz) if tz else \
                frozen_dt.replace(tzinfo=None)

    monkeypatch.setattr("daimon_briefing.cli.status.datetime", _FrozenDatetime)
    rc = cli.main(["status", "--json"])
    data = json.loads(capsys.readouterr().out)
    payload, prc = cli.status_payload(None)
    assert payload == data
    assert prc == rc


def test_projects_rows_matches_projects_json_output(
    tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch
):
    # #261: same single-assembler rule for the projects table.
    from daimon_briefing import store

    store.write_checkpoint("S-a", sample_checkpoint, project_dir="/p/A", writer=Writer.HUMAN)
    store.write_checkpoint("S-b", sample_checkpoint, project_dir="/p/B", writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["projects", "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert cli.projects_rows(None) == data


def test_status_warns_when_gateway_has_no_rescue_backend(tmp_checkpoint_dir,
                                                         monkeypatch, capsys):
    # #341 item 4: a box whose primary is a remote gateway and where no
    # command backend resolves has ZERO rescue coverage — status must say so
    # instead of leaving it to a post-mortem.
    from daimon_briefing import llm
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    monkeypatch.setenv("DAIMON_LLM_API_KEY", "k")
    monkeypatch.setenv("DAIMON_LLM_FALLBACK", "1")
    monkeypatch.setattr(llm, "_resolve_command", lambda: None)
    cli.main(["status"])   # rc reflects checkpoint health, not this warning
    out = capsys.readouterr().out
    assert "no fallback backend resolves" in out


def test_status_no_rescue_warning_when_command_resolves(tmp_checkpoint_dir,
                                                        monkeypatch, capsys):
    from daimon_briefing import llm
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    monkeypatch.setenv("DAIMON_LLM_API_KEY", "k")
    monkeypatch.setenv("DAIMON_LLM_FALLBACK", "1")
    monkeypatch.setattr(llm, "_resolve_command", lambda: ("claude -p", "text", "stdin"))
    monkeypatch.setattr(llm, "_missing_binary", lambda c: None)  # #747: CI has no claude
    cli.main(["status"])   # rc reflects checkpoint health, not this warning
    out = capsys.readouterr().out
    assert "no fallback backend resolves" not in out


# ---- #475 part 2: rescue posture — the fact missing from the fallback
# counter is whether a rescue was ever POSSIBLE, not just whether it fired.


@pytest.mark.parametrize(
    "backend, fallback, api_key, command, expected_posture",
    [
        ("auto", "1", None, None, "no-backend"),
        ("command", "1", "k", ("claude -p", "text", "stdin"), "none"),
        ("claude-cli", "1", "k", ("claude -p", "text", "stdin"), "none"),
        ("litellm", "0", "k", ("claude -p", "text", "stdin"), "disabled"),
        ("litellm", "1", "k", ("claude -p", "text", "stdin"), "covered"),
        ("litellm", "1", "k", None, "gap"),
    ],
    ids=["no-backend", "none-command", "none-claude-cli", "disabled",
         "covered", "gap"],
)
def test_cli_status_rescue_gap_matches_posture_across_all_rows(
        tmp_checkpoint_dir, monkeypatch, backend, fallback, api_key, command,
        expected_posture):
    # Design test 7: rescue_gap must stay JSON-back-compatible across every
    # posture row — it is exactly `posture == "gap"`, never anything else.
    from daimon_briefing import config, llm
    monkeypatch.setenv("DAIMON_LLM_BACKEND", backend)
    monkeypatch.setenv("DAIMON_LLM_FALLBACK", fallback)
    monkeypatch.setattr(config, "llm_api_key", lambda: api_key)
    monkeypatch.setattr(llm, "_resolve_command", lambda: command)
    # #747: posture now checks the fallback binary exists — pin which() so
    # the "covered" row does not depend on a real `claude` on PATH.
    monkeypatch.setattr(llm.shutil, "which", lambda b: f"/usr/bin/{b}")
    payload, _ = cli.status_payload(None)
    assert payload["rescue_posture"] == expected_posture
    assert payload["rescue_gap"] == (expected_posture == "gap")


def test_status_none_warning_silent_when_no_window_errors(
        tmp_checkpoint_dir, tmp_log_dir, monkeypatch, capsys):
    # #349/#477 shape: an operator who pinned `command` deliberately must not
    # see a permanent warning about a permanent property of their own
    # choice. No in-window errors -> no line at all (#84 rule).
    from daimon_briefing import llm
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setattr(llm, "_resolve_command", lambda: ("claude -p", "text", "stdin"))
    # Anchor the state FIRST. Asserting only the absence of a string passes
    # vacuously — it would still pass if the posture never reached "none", if
    # the window were not actually error-free, or if the warning did not exist
    # at all. Pin both halves of the gate's input before testing its output.
    payload, _ = cli.status_payload()
    assert payload["rescue_posture"] == "none"
    assert cli._stats_capture()["window"]["errors"] == 0
    cli.main(["status"])
    out = capsys.readouterr().out
    assert "no rescue path" not in out


def test_status_none_warning_fires_when_window_has_errors(
        tmp_checkpoint_dir, tmp_log_dir, monkeypatch, capsys):
    from daimon_briefing import llm
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setattr(llm, "_resolve_command", lambda: ("claude -p", "text", "stdin"))
    now = datetime.now(timezone.utc)
    _write_log(tmp_log_dir, [
        f"{_iso(now - timedelta(days=1))} session-end: spawned serialize for A "
        "(project: /p/A)",
        "error: boom (transcript: /t/A.jsonl) after 3s",
    ])
    cli.main(["status"])
    out = capsys.readouterr().out
    assert "⚠ the `command` backend has no rescue path" in out
    assert "run `daimon status` for the recorded failure cause." in out
    # #475: the warning must name the fix, not just the condition — a
    # command backend CAN be rescued now, it just has nothing configured.
    assert "DAIMON_LLM_COMMAND_FALLBACK" in out


def test_status_covered_disabled_no_backend_stay_silent(
        tmp_checkpoint_dir, tmp_log_dir, monkeypatch, capsys):
    # covered / disabled / no-backend never warn, even with in-window errors
    # (#84: "no line, no false alarms" — these are not rescue-gap states).
    from daimon_briefing import config, llm
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    monkeypatch.setenv("DAIMON_LLM_FALLBACK", "1")
    monkeypatch.setattr(config, "llm_api_key", lambda: "k")
    monkeypatch.setattr(llm, "_resolve_command", lambda: ("claude -p", "text", "stdin"))
    monkeypatch.setattr(llm.shutil, "which", lambda b: f"/usr/bin/{b}")  # #747
    now = datetime.now(timezone.utc)
    _write_log(tmp_log_dir, [
        f"{_iso(now - timedelta(days=1))} session-end: spawned serialize for A "
        "(project: /p/A)",
        "error: boom (transcript: /t/A.jsonl) after 3s",
    ])
    # Anchor the state: errors ARE present in the window, so silence here is
    # the posture's doing and not an empty fixture. Without this the assertion
    # below passes vacuously.
    payload, _ = cli.status_payload()
    assert payload["rescue_posture"] == "covered"
    assert cli._stats_capture()["window"]["errors"] > 0
    cli.main(["status"])
    out = capsys.readouterr().out
    assert "no rescue path" not in out


def test_stats_plain_fallback_line_suffix_covered(
        tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys, monkeypatch):
    from daimon_briefing import config, llm, store
    monkeypatch.setenv("DAIMON_PLAIN", "1")
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    monkeypatch.setenv("DAIMON_LLM_FALLBACK", "1")
    monkeypatch.setattr(config, "llm_api_key", lambda: "k")
    monkeypatch.setattr(llm, "_resolve_command", lambda: ("claude -p", "text", "stdin"))
    monkeypatch.setattr(llm, "_missing_binary", lambda c: None)  # #747: CI has no claude
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "fallback: attempted 0, succeeded 0  (rescue available, not needed)" in out


def test_stats_rich_fallback_line_suffix_covered(
        tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys, monkeypatch):
    from daimon_briefing import config, llm, store
    monkeypatch.setattr("daimon_briefing.render.supports_rich", lambda: True)
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    monkeypatch.setenv("DAIMON_LLM_FALLBACK", "1")
    monkeypatch.setattr(config, "llm_api_key", lambda: "k")
    monkeypatch.setattr(llm, "_resolve_command", lambda: ("claude -p", "text", "stdin"))
    monkeypatch.setattr(llm, "_missing_binary", lambda c: None)  # #747: CI has no claude
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "rescue available, not needed" in out


def test_stats_plain_fallback_line_suffix_none(
        tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys, monkeypatch):
    from daimon_briefing import llm, store
    monkeypatch.setenv("DAIMON_PLAIN", "1")
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setattr(llm, "_resolve_command", lambda: ("claude -p", "text", "stdin"))
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert ("fallback: attempted 0, succeeded 0  (no rescue path — set "
            "DAIMON_LLM_COMMAND_FALLBACK)") in out


def test_stats_rich_fallback_line_suffix_none(
        tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys, monkeypatch):
    from daimon_briefing import llm, store
    monkeypatch.setattr("daimon_briefing.render.supports_rich", lambda: True)
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setattr(llm, "_resolve_command", lambda: ("claude -p", "text", "stdin"))
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    # Rich wraps the table cell at column width, so the phrase can land on
    # two lines — assert the halves rather than one brittle exact substring
    # (the file's own convention for rich output: content, not format).
    assert "no rescue path" in out
    assert "DAIMON_LLM_COMMAND_FALLBACK" in out


def test_stats_plain_fallback_line_historical_disclaimer_when_posture_none(
        tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys, monkeypatch):
    # The history/config trap (#477 shape): an install that ran on litellm
    # and then switched to `command` shows historical attempts under a
    # current no-rescue posture. Do not infer which config produced them —
    # render both facts and let them disagree visibly.
    from daimon_briefing import llm, store
    monkeypatch.setenv("DAIMON_PLAIN", "1")
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setattr(llm, "_resolve_command", lambda: ("claude -p", "text", "stdin"))
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    now = datetime.now(timezone.utc)
    lines = []
    for i in range(30):
        lines.append(f"{_iso(now - timedelta(days=1))} WARNING daimon_briefing.llm: "
                     "llm.fallback backend=command (litellm failed)")
        if i < 6:
            lines.append(f"wrote checkpoint: /c/{i}.json (took 9s) [fallback backend]")
    _write_log(tmp_log_dir, lines)
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "fallback: attempted 30, succeeded 6" in out
    assert ("counts are historical; the current `command` backend has no "
            "rescue configured") in out
    # The plain "none" suffix must NOT also appear — the historical
    # disclaimer replaces it, it doesn't sit alongside it. Since #475 the two
    # strings are distinguishable, so assert the plain one is absent rather
    # than counting a phrase they used to share.
    assert "no rescue path — set DAIMON_LLM_COMMAND_FALLBACK" not in out


def test_stats_capture_does_not_dedupe_spawn_lines(tmp_log_dir):
    # Deliberately NOT deduped: spawn lines are timestamped and written only by
    # the hook (lib.log), never by the CLI's print+log path, so they cannot
    # double via #300's mechanism. Two spawns that genuinely land in the same
    # second are real captures, and _spawns_in_window_count feeds the #265
    # silent-capture alarm — collapsing them would hide a real capture.
    from daimon_briefing import ledger
    _write_log(tmp_log_dir, [
        "2026-07-12T01:12:35Z codex-stop: spawned serialize for A (project: /p/A)",
        "2026-07-12T01:12:35Z codex-stop: spawned serialize for A (project: /p/A)",
    ])
    assert ledger._stats_capture()["hosts"]["codex-stop"] == 2


def test_stats_capture_dedupe_does_not_mask_a_buried_failure(tmp_log_dir):
    # scar #9 guard: the dedupe must stay adjacency-scoped. A failure separated
    # from a later success by other sessions' lines still counts — this is NOT
    # last-of-kind collapse.
    from daimon_briefing import ledger
    _write_log(tmp_log_dir, [
        "error: LLM call failed on transcript: ChatError: boom "
        "(transcript: /t/A.jsonl) after 12s",
        "2026-07-12T01:19:36Z session-end: spawned serialize for B (project: /p/B)",
        "wrote checkpoint: /c/B.json (took 20s)",
    ])
    cap = ledger._stats_capture()
    assert cap["errors"] == 1
    assert cap["success"] == 1


# ---- #364: rolling-window capture rate — "is capture healthy NOW", not ever ----


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_stats_capture_window_counts_only_recent_results(tmp_log_dir):
    # #364: lifetime counters can't say whether capture is healthy NOW. Result
    # lines are unstamped, so each inherits the most recent stamped line above
    # it; only results attributed inside the window count.
    from daimon_briefing import ledger
    now = datetime(2026, 7, 28, 12, 0, tzinfo=timezone.utc)
    old = now - timedelta(days=20)
    recent = now - timedelta(days=2)
    _write_log(tmp_log_dir, [
        f"{_iso(old)} session-end: spawned serialize for A (project: /p/A)",
        "wrote checkpoint: /c/A.json (took 10s)",
        "error: boom (transcript: /t/B.jsonl) after 3s",
        f"{_iso(recent)} session-end: spawned serialize for C (project: /p/A)",
        "wrote checkpoint: /c/C.json (took 20s)",
        "error: boom (transcript: /t/D.jsonl) after 5s",
    ])
    cap = ledger._stats_capture(now=now)
    assert cap["success"] == 2 and cap["errors"] == 2   # lifetime unchanged
    w = cap["window"]
    assert w["days"] == 14
    assert w["success"] == 1
    assert w["errors"] == 1
    assert w["error_rate_pct"] == 50.0


def test_stats_capture_window_excludes_unstamped_prefix(tmp_log_dir):
    # A result line before ANY stamped line has an unknown age — it counts
    # lifetime but never in the window (#54 honesty rule: ambiguous, never
    # guessed).
    from daimon_briefing import ledger
    now = datetime(2026, 7, 28, 12, 0, tzinfo=timezone.utc)
    _write_log(tmp_log_dir, [
        "wrote checkpoint: /c/A.json (took 10s)",
        f"{_iso(now - timedelta(days=1))} session-end: spawned serialize for B "
        "(project: /p/B)",
        "wrote checkpoint: /c/B.json (took 20s)",
    ])
    cap = ledger._stats_capture(now=now)
    assert cap["success"] == 2
    assert cap["window"]["success"] == 1


def test_stats_capture_window_rate_none_when_no_attempts(tmp_log_dir):
    # No in-window successes or errors -> no rate, not 0% (a skip is a policy
    # outcome, not a capture attempt).
    from daimon_briefing import ledger
    now = datetime(2026, 7, 28, 12, 0, tzinfo=timezone.utc)
    _write_log(tmp_log_dir, [
        f"{_iso(now - timedelta(days=1))} session-end: spawned serialize for A "
        "(project: /p/A)",
        "skipped serialize for A: transcript too short (2 < 10 messages)",
    ])
    cap = ledger._stats_capture(now=now)
    w = cap["window"]
    assert w["success"] == 0 and w["errors"] == 0 and w["skipped"] == 1
    assert w["error_rate_pct"] is None


def test_stats_capture_window_shares_reclassify_and_dedupe(tmp_log_dir):
    # The window tally rides the SAME line classification as the lifetime
    # fold: too-short errors reclassify to skips (#235) and adjacent doubles
    # collapse (#300) — the window must never disagree with the lifetime
    # counters about what a line IS.
    from daimon_briefing import ledger
    now = datetime(2026, 7, 28, 12, 0, tzinfo=timezone.utc)
    _write_log(tmp_log_dir, [
        f"{_iso(now - timedelta(days=1))} session-end: spawned serialize for A "
        "(project: /p/A)",
        "error: transcript too short (2 < 10 messages) "
        "(transcript: /t/A.jsonl) after 0s",
        "wrote checkpoint: /c/B.json (took 10s)",
        "wrote checkpoint: /c/B.json (took 10s)",
    ])
    cap = ledger._stats_capture(now=now)
    w = cap["window"]
    assert w["skipped"] == 1
    assert w["errors"] == 0
    assert w["success"] == 1
    assert w["error_rate_pct"] == 0.0


def test_stats_capture_window_counts_fallback(tmp_log_dir):
    # #364 asks for rescue counts in the window: attempts (the chat() entry
    # warning, itself stamped) and successes (the [fallback backend] suffix).
    from daimon_briefing import ledger
    now = datetime(2026, 7, 28, 12, 0, tzinfo=timezone.utc)
    _write_log(tmp_log_dir, [
        f"{_iso(now - timedelta(days=1))} WARNING daimon_briefing.llm: "
        "llm.fallback backend=command (litellm failed)",
        "wrote checkpoint: /c/A.json (took 9s) [fallback backend]",
    ])
    cap = ledger._stats_capture(now=now)
    w = cap["window"]
    assert w["fallback_attempts"] == 1
    assert w["fallback_serializes"] == 1
    assert w["success"] == 1


def test_stats_json_includes_capture_window(tmp_checkpoint_dir, tmp_log_dir,
                                            sample_checkpoint, capsys):
    from daimon_briefing import store
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    assert cli.main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert set(data["capture"]["window"]) == {
        "days", "success", "skipped", "errors", "fallback_attempts",
        "fallback_serializes", "starved", "error_rate_pct"}


# ---- #944: the margin travels with the result, on every surface ------------


def test_stats_json_carries_the_gate_margins(tmp_checkpoint_dir, tmp_log_dir,
                                             sample_checkpoint, capsys):
    from daimon_briefing import store
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    now = datetime.now(timezone.utc)
    _write_log(tmp_log_dir, [
        f"{_iso(now - timedelta(days=1))} session-end: spawned serialize for A "
        "(project: /p/A)",
        "wrote checkpoint: /c/A.json (took 10s)",
        "error: boom (transcript: /t/B.jsonl) after 3s",
    ])
    assert cli.main(["stats", "--json"]) == 0
    cap = json.loads(capsys.readouterr().out)["capture"]
    # Appended at the TAIL: `stats --json` key order is the same contract
    # `status --json` documents.
    assert list(cap)[-1] == "gates"
    assert cap["gates"] == [{"name": "capture_error_rate", "value": 50.0,
                             "threshold": 10, "margin": -40.0, "fired": True}]


def test_stats_json_omits_a_gate_that_judged_nothing(tmp_checkpoint_dir,
                                                     tmp_log_dir, capsys):
    """No serialize log at all: neither gate had an input. Reporting them at
    margin 0 would say every gate is sitting exactly on its line."""
    assert cli.main(["stats", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["capture"]["gates"] == []


@pytest.mark.parametrize("window", [None, {}])
def test_capture_gates_judges_nothing_without_a_window(window):
    """`capture_gates` is reachable with no window at all: a fold that failed
    to read the log, or a caller holding a capture dict from an older shape.
    No window is no measurement, so there is nothing to report a margin about
    and every gate is absent rather than sitting at zero."""
    from daimon_briefing import ledger
    assert ledger.capture_gates(window) == []


def test_stats_plain_shows_the_margin_when_the_gate_stays_silent(
        tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys,
        monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PLAIN", "1")
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    now = datetime.now(timezone.utc)
    _write_log(tmp_log_dir, [
        f"{_iso(now - timedelta(days=1))} session-end: spawned serialize for A "
        "(project: /p/A)",
        "wrote checkpoint: /c/A.json (took 10s)",
        f"{_iso(now - timedelta(days=1))} WARNING daimon_briefing.llm: "
        "llm.fallback backend=command (litellm failed)",
        "wrote checkpoint: /c/B.json (took 9s) [fallback backend]",
    ])
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "capture errors 0.0% against the 10% gate, margin 10pp" in out
    assert "rescue 1 of 1 attempts against the 50% floor, margin 50pp" in out


def test_stats_rich_shows_the_margin_when_the_gate_stays_silent(
        tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys,
        monkeypatch):
    pytest.importorskip("rich")
    from daimon_briefing import render, store
    monkeypatch.setenv("COLUMNS", "200")
    monkeypatch.setattr(render, "supports_rich", lambda: True)
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    now = datetime.now(timezone.utc)
    _write_log(tmp_log_dir, [
        f"{_iso(now - timedelta(days=1))} session-end: spawned serialize for A "
        "(project: /p/A)",
        "wrote checkpoint: /c/A.json (took 10s)",
    ])
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "capture errors 0.0% against the 10% gate, margin 10pp" in out


def test_stats_plain_renders_capture_window_line(tmp_checkpoint_dir,
                                                 tmp_log_dir,
                                                 sample_checkpoint, capsys,
                                                 monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PLAIN", "1")
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    now = datetime.now(timezone.utc)
    _write_log(tmp_log_dir, [
        f"{_iso(now - timedelta(days=1))} session-end: spawned serialize for A "
        "(project: /p/A)",
        "wrote checkpoint: /c/A.json (took 10s)",
        "error: boom (transcript: /t/B.jsonl) after 3s",
    ])
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "last 14d: serialized 1  errors 1  rescued 0" in out
    assert "error rate: 50.0%" in out


def test_stats_plain_warns_when_window_error_rate_exceeds_gate(
        tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys,
        monkeypatch):
    # #364 gate: >10% rolling error rate is the reopen/escalate threshold —
    # any install must be able to see itself trip it.
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PLAIN", "1")
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    now = datetime.now(timezone.utc)
    _write_log(tmp_log_dir, [
        f"{_iso(now - timedelta(days=1))} session-end: spawned serialize for A "
        "(project: /p/A)",
        "wrote checkpoint: /c/A.json (took 10s)",
        "error: boom (transcript: /t/B.jsonl) after 3s",
    ])
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "⚠ capture error rate 50.0% (last 14d) exceeds the 10% gate" in out


def test_stats_plain_no_gate_warning_at_or_below_threshold(
        tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys,
        monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PLAIN", "1")
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    now = datetime.now(timezone.utc)
    _write_log(tmp_log_dir, [
        f"{_iso(now - timedelta(days=1))} session-end: spawned serialize for A "
        "(project: /p/A)",
        "wrote checkpoint: /c/A.json (took 10s)",
    ])
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "exceeds the 10% gate" not in out
    assert "error rate: 0.0%" in out


def test_stats_rich_renders_capture_window_row(tmp_checkpoint_dir, tmp_log_dir,
                                               sample_checkpoint, capsys,
                                               monkeypatch):
    pytest.importorskip("rich")
    from daimon_briefing import render, store
    monkeypatch.setattr(render, "supports_rich", lambda: True)
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    now = datetime.now(timezone.utc)
    _write_log(tmp_log_dir, [
        f"{_iso(now - timedelta(days=1))} session-end: spawned serialize for A "
        "(project: /p/A)",
        "wrote checkpoint: /c/A.json (took 10s)",
        "error: boom (transcript: /t/B.jsonl) after 3s",
    ])
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "last 14d" in out
    assert "50.0%" in out


# ---- #49: heal crash on hung targets + preflight-error attribution ----


def test_heal_hung_target_does_not_crash(tmp_checkpoint_dir, tmp_log_dir, tmp_path, monkeypatch):
    # Live crash (first Windsurf field run): a hung-healable target has
    # line=None and _cmd_heal's retry-marker builder split() it.
    from datetime import datetime, timezone
    transcript = tmp_path / "H1.md"
    transcript.write_text("**user**: hola\n")
    _write_log(tmp_log_dir, [
        "2026-07-03T22:00:00Z windsurf-cascade: spawned serialize for H1 "
        f"(project: /p/H) (transcript: {transcript})",
    ])
    ran = {}
    monkeypatch.setattr(cli, "_run_serialize", lambda p, proj, escalate=False: ran.update(p=p) or 0)
    monkeypatch.setattr(cli.time, "time",
                        lambda: datetime(2026, 7, 3, 23, 0, 0, tzinfo=timezone.utc).timestamp())
    rc = cli.main(["heal"])
    assert rc == 0
    assert ran.get("p") == transcript  # the hung session actually got healed
    # the retry marker landed with a non-crashy prior
    log_text = (tmp_log_dir / "serialize.log").read_text()
    assert "retry serialize for H1" in log_text


def test_preflight_error_line_attributes_to_session(tmp_checkpoint_dir):
    # A child that dies pre-flight (no API key) must not read as hung/killed:
    # the error line carries the transcript so the ledger attributes it.
    text = "\n".join([
        "2026-07-03T22:00:00Z windsurf-cascade: spawned serialize for P1 "
        "(project: /p/A) (transcript: /t/P1.md)",
        "error: no LLM API key — set DAIMON_LLM_API_KEY (env or ~/.daimon/env) "
        "(transcript: /t/P1.md)",
    ])
    led = cli._session_ledger(text, now=0.0)
    assert led["P1"]["result_kind"] == "error"
    assert led["P1"]["transcript"] == "/t/P1.md"


def test_preflight_error_session_is_healable_when_transcript_exists():
    ledger = {"P1": _led(result_line="error: no LLM API key — set DAIMON_LLM_API_KEY "
                                     "(env or ~/.daimon/env) (transcript: /t/P1.md)")}
    out = cli._outstanding_failures(ledger, 0.0, lambda sid: False, 1800, lambda p: True)
    assert out[0]["class"] == "healable"


def test_serialize_preflight_errors_carry_transcript_suffix(
        tmp_checkpoint_dir, tmp_log_dir, monkeypatch, tmp_path):
    # End-to-end: _run_serialize's own pre-flight error lines carry the suffix.
    # Backend pinned litellm — pre-flight is backend-aware since #52. No
    # rescue backend on the box (#383): with one resolving, preflight would
    # correctly pass instead of erroring.
    from daimon_briefing import llm
    monkeypatch.delenv("DAIMON_LLM_API_KEY", raising=False)
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    monkeypatch.setattr(cli.config, "llm_api_key", lambda: None)
    monkeypatch.setattr(llm, "_resolve_command", lambda: None)
    p = tmp_path / "S-pre.md"
    p.write_text("**user**: hola\n")
    rc = cli.main(["serialize", str(p)])
    assert rc == 1
    log_text = (tmp_log_dir / "serialize.log").read_text()
    assert f"(transcript: {p})" in log_text


# ---- #52: pre-flight must mirror llm.chat's backend routing ----


def _clear_llm_env_52(monkeypatch):
    for var in ("DAIMON_LLM_API_KEY", "LITELLM_API_KEY", "DAIMON_LLM_MODEL",
                "LITELLM_MODEL", "DAIMON_LLM_BACKEND", "DAIMON_LLM_COMMAND"):
        monkeypatch.delenv(var, raising=False)


def test_preflight_passes_for_command_backend_without_key(monkeypatch, tmp_path):
    # A `command` backend needs no API key and no model — pre-flight killed
    # it anyway (field-found: a command-backend user could never serialize).
    _clear_llm_env_52(monkeypatch)
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    monkeypatch.setenv("DAIMON_LLM_COMMAND", "some-llm-cli")
    _every_program_on_path(monkeypatch)
    assert cli._preflight_error(Path("/t/x.md")) is None


def test_preflight_passes_for_claude_cli_backend_without_key(monkeypatch):
    _clear_llm_env_52(monkeypatch)
    _every_program_on_path(monkeypatch)  # the binary is declared, not the host's
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "claude-cli")
    assert cli._preflight_error(Path("/t/x.md")) is None


def test_preflight_passes_for_auto_when_command_resolves(monkeypatch):
    # The advertised zero-config path: auto backend, claude on PATH, no key.
    from daimon_briefing import llm
    _clear_llm_env_52(monkeypatch)
    _every_program_on_path(monkeypatch)  # the binary is declared, not the host's
    monkeypatch.setattr(llm, "_resolve_command", lambda: ("claude -p", "text"))
    assert cli._preflight_error(Path("/t/x.md")) is None


def test_preflight_names_missing_key_when_litellm_bound(monkeypatch):
    from daimon_briefing import llm
    _clear_llm_env_52(monkeypatch)
    monkeypatch.setattr(llm, "_resolve_command", lambda: None)  # nothing on PATH
    err = cli._preflight_error(Path("/t/x.md"))
    assert err is not None and "DAIMON_LLM_API_KEY" in err
    assert "(transcript: /t/x.md)" in err  # #49 attribution survives


def test_preflight_names_missing_model_when_key_present(monkeypatch):
    # No rescue backend on the box (#383): with one resolving, preflight
    # would correctly pass instead of naming the missing model.
    from daimon_briefing import llm
    _clear_llm_env_52(monkeypatch)
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    monkeypatch.setenv("DAIMON_LLM_API_KEY", "sk-x")
    monkeypatch.setattr(llm, "_resolve_command", lambda: None)
    err = cli._preflight_error(Path("/t/x.md"))
    assert err is not None and "DAIMON_LLM_MODEL" in err


# ---- #54: daimon stats — local usage + capture aggregates, zero phone-home ----


def test_brief_appends_usage_line(tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys):
    from daimon_briefing import store
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    assert cli.main(["brief"]) == 0
    usage = (tmp_log_dir / "usage.log").read_text()
    assert "brief" in usage


def test_usage_logging_respects_kill_switch(tmp_checkpoint_dir, tmp_log_dir,
                                            sample_checkpoint, capsys, monkeypatch):
    from daimon_briefing import store
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    assert cli.main(["brief"]) == 0
    assert not (tmp_log_dir / "usage.log").exists()


def test_brief_auto_logs_distinct_single_token(tmp_checkpoint_dir, tmp_log_dir,
                                               sample_checkpoint, capsys):
    from daimon_briefing import store
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    assert cli.main(["brief", "--auto"]) == 0
    lines = (tmp_log_dir / "usage.log").read_text().splitlines()
    assert len(lines) == 1
    assert lines[0].split()[1] == "brief:auto"  # single token: len(parts)==2 filter survives


def test_brief_without_auto_logs_plain_token(tmp_checkpoint_dir, tmp_log_dir,
                                             sample_checkpoint, capsys):
    from daimon_briefing import store
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    assert cli.main(["brief"]) == 0
    lines = (tmp_log_dir / "usage.log").read_text().splitlines()
    assert lines[0].split()[1] == "brief"


def test_stats_json_reports_usage_capture_and_store(
        tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys):
    from daimon_briefing import store
    store.write_checkpoint("S1", sample_checkpoint, project_dir="/p/A", writer=Writer.HUMAN)
    _write_log(tmp_log_dir, [
        "2026-07-03T10:00:00Z session-end: spawned serialize for S1 "
        "(reason: exit, project: /p/A) (transcript: /t/S1.jsonl)",
        "wrote checkpoint: /c/S1.json (took 42s)",
        "2026-07-03T11:00:00Z windsurf-cascade: spawned serialize for W1 "
        "(project: /p/B) (transcript: /t/W1.md)",
        "skipped serialize for W1: too short (2 < 10 messages)",
        "error: boom (transcript: /t/X.jsonl) after 3s",
        "wrote checkpoint: /c/S2.json (took 8s) [fallback backend]",
    ])
    assert cli.main(["brief"]) == 0
    assert cli.main(["brief"]) == 0
    capsys.readouterr()
    rc = cli.main(["stats", "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["usage"]["brief"] == 2
    cap = data["capture"]
    assert cap["success"] == 2
    assert cap["skipped"] == 1
    assert cap["errors"] == 1
    assert cap["fallback_serializes"] == 1
    assert cap["hosts"]["session-end"] == 1
    assert cap["hosts"]["windsurf-cascade"] == 1
    assert cap["max_serialize_seconds"] == 42
    st = data["store"]
    assert st["checkpoints"] >= 1
    assert st["items_verbatim"] >= 1   # sample_checkpoint carries verbatim items
    assert st["items_inferred"] >= 1


def test_stats_plain_renders_key_lines(tmp_checkpoint_dir, tmp_log_dir,
                                       sample_checkpoint, capsys):
    from daimon_briefing import store
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    assert cli.main(["brief"]) == 0
    capsys.readouterr()
    rc = cli.main(["stats"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "usage" in out.lower()
    assert "brief" in out
    assert "verbatim" in out


def test_stats_empty_world_is_calm(tmp_checkpoint_dir, capsys):
    rc = cli.main(["stats", "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["usage"] == {}
    assert data["capture"]["success"] == 0
    assert data["store"]["checkpoints"] == 0
    # events instrument reports zeroes when there is no log to fold
    assert data["events"] == {"lines": 0, "fold_ms": 0.0, "resolved_refs": 0}


def test_stats_events_reports_line_count_and_fold_time(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # measure-first instrument (#106): the events section counts every appended
    # line for the CURRENT project and times a full read+fold at stats time.
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    store.append_event("o-a", "resolved", project_dir="/p/A", source="cli", writer=Writer.HUMAN)
    store.append_event("o-a", "reopened", project_dir="/p/A", source="cli", writer=Writer.HUMAN)  # same ref, later line
    store.append_event("o-b", "resolved", project_dir="/p/A", source="cli", writer=Writer.HUMAN)
    rc = cli.main(["stats", "--json"])
    assert rc == 0
    ev = json.loads(capsys.readouterr().out)["events"]
    assert ev["lines"] == 3          # every appended line, not folded refs
    assert ev["resolved_refs"] == 2  # o-a and o-b after fold
    assert isinstance(ev["fold_ms"], float)
    assert ev["fold_ms"] >= 0.0


def test_stats_events_scoped_to_current_project(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # the section reports ONLY the current project's log — another project's
    # events must not leak into the count.
    from daimon_briefing import store
    store.append_event("o-a", "resolved", project_dir="/p/A", source="cli", writer=Writer.HUMAN)
    store.append_event("o-b", "resolved", project_dir="/p/OTHER", source="cli", writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["stats", "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["events"]["lines"] == 1


# ---- #480 slice 5: resolutions credit — human / agent-verified / agent-pending / refused ----


def test_stats_json_resolutions_key_present_existing_keys_untouched(
        tmp_checkpoint_dir, capsys):
    rc = cli.main(["stats", "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert set(data) >= {"usage", "capture", "store", "retention", "events",
                         "verification", "rescue_posture", "resolutions"}
    assert set(data["resolutions"]) == {"human", "agent_verified",
                                        "agent_pending", "refused",
                                        "agent_since", "human_before_agent"}


def test_stats_resolutions_empty_world_is_all_zeroes(tmp_checkpoint_dir, capsys):
    rc = cli.main(["stats", "--json"])
    assert rc == 0
    res = json.loads(capsys.readouterr().out)["resolutions"]
    assert res == {"human": 0, "agent_verified": 0, "agent_pending": 0,
                   "refused": 0, "agent_since": None,
                   # nothing recorded, so nothing predates anything (#562)
                   "human_before_agent": 0}


def test_stats_resolutions_counts_all_four_states(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    from daimon_briefing import capture, store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/repo/x")
    cp = {"working_context": {"open_questions": [
        {"text": "human resolves this one"},
        {"text": "agent claims and it verifies"},
        {"text": "agent claims and it stays pending"},
    ]}}
    store.write_checkpoint("S1", cp, project_dir="/repo/x", writer=Writer.HUMAN)
    written = store.read_latest_body(project_dir="/repo/x",
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    human_item, verified_item, pending_item = written["working_context"]["open_questions"]

    assert cli.main(["resolve", human_item["id"], "--project", "/repo/x"]) == 0

    quote = "the deploy finished clean"
    assert cli.main(["resolve", verified_item["id"], "--by", "agent",
                     "--evidence", quote, "--project", "/repo/x"]) == 0
    assert capture._verify_agent_resolutions("/repo/x", [{"content": quote}]) == 1

    assert cli.main(["resolve", pending_item["id"], "--by", "agent",
                     "--evidence", "unverifiable claim",
                     "--project", "/repo/x"]) == 0

    assert cli.main(["resolve", "anything", "--by", "agent",
                     "--project", "/repo/x"]) == 1  # refused, no evidence

    capsys.readouterr()
    rc = cli.main(["stats", "--json"])
    assert rc == 0
    res = json.loads(capsys.readouterr().out)["resolutions"]
    assert res["human"] == 1
    assert res["agent_verified"] == 1
    assert res["agent_pending"] == 1
    assert res["refused"] == 1


def _write_events(tmp_checkpoint_dir, project, rows):
    """Append raw event rows with controlled timestamps (#562 needs ordering)."""
    from daimon_briefing import store
    slug = store.project_slug(project)
    path = tmp_checkpoint_dir / slug / "events.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def _res(capsys, monkeypatch, project):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    capsys.readouterr()
    assert cli.main(["stats", "--json"]) == 0
    return json.loads(capsys.readouterr().out)["resolutions"]


def test_reverify_records_a_usage_tag(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    # Language-contract 7.6 precondition: reverify emitted no usage tag at
    # all, so its count was structurally zero. A zero that measures missing
    # instrumentation cannot be compared against anything, which made the
    # amendment's own falsification condition uncheckable for this verb.
    from daimon_briefing import store

    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/repo/rv")
    cp = {"working_context": {"open_questions": [{"text": "close then reopen"}]}}
    store.write_checkpoint("S1", cp, project_dir="/repo/rv", writer=Writer.HUMAN)
    item = store.read_latest_body(project_dir="/repo/rv",
                                  route=store.Route.OWN_ELSE_GLOBAL,
                                  admit=store.Admit.ANY)[
        "working_context"]["open_questions"][0]
    assert cli.main(["resolve", item["id"], "--project", "/repo/rv"]) == 0
    assert cli.main(["reverify", item["id"], "--evidence", "checked the release page",
                     "--project", "/repo/rv"]) == 0

    capsys.readouterr()
    assert cli.main(["stats", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["usage"]["reverify"] == 1


def test_stats_resolutions_credits_a_ui_write_as_human(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    # Language-contract 7.4 prerequisite: a write surface records source="ui"
    # rather than impersonating the CLI. Human credit was pinned to
    # source=="cli", so every click would have dropped out of the counter
    # silently and `daimon stats` would under-report human decisions the day
    # a UI ships.
    _write_events(tmp_checkpoint_dir, "/repo/ui", [
        {"item_ref": "o-ui", "source": "ui", "kind": "resolution",
         "status": "resolved", "ts": "2026-08-11T00:00:00Z"},
    ])
    assert _res(capsys, monkeypatch, "/repo/ui")["human"] == 1


def test_stats_resolutions_ui_source_still_filters_on_kind(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    # Widening the source set must not widen the kind set: forget's tombstone
    # rows and log's freeform rows are not resolve decisions, whichever
    # channel wrote them (scar 0025 — kind never isolates a fold on its own).
    _write_events(tmp_checkpoint_dir, "/repo/uikind", [
        {"item_ref": "o-a", "source": "ui", "kind": "tombstone",
         "status": "resolved", "ts": "2026-08-11T00:00:00Z"},
        {"item_ref": "o-b", "source": "ui", "kind": "note",
         "status": "resolved", "ts": "2026-08-11T00:00:01Z"},
    ])
    assert _res(capsys, monkeypatch, "/repo/uikind")["human"] == 0


def test_stats_resolutions_reports_when_agent_credit_became_possible(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # #562: a lifetime fold spanning the agent path's arrival reads as human
    # credit. Absence of agent credit BEFORE the first agent-attributable
    # event is unfalsifiable, so the counter has to say where that line is.
    _write_events(tmp_checkpoint_dir, "/p/562a", [
        {"item_ref": "a", "kind": "resolution", "status": "resolved",
         "source": "cli", "ts": "2026-07-10T00:00:00Z"},
        {"item_ref": "b", "kind": "resolution", "status": "resolved",
         "source": "cli", "ts": "2026-07-20T00:00:00Z"},
        {"item_ref": "c", "kind": "resolution", "status": "resolving-candidate",
         "source": "agent", "ts": "2026-08-01T00:00:00Z"},
        {"item_ref": "d", "kind": "resolution", "status": "resolved",
         "source": "cli", "ts": "2026-08-02T00:00:00Z"},
    ])
    res = _res(capsys, monkeypatch, "/p/562a")
    assert res["human"] == 3  # unchanged: lifetime still counts every one
    assert res["agent_since"] == "2026-08-01T00:00:00Z"
    assert res["human_before_agent"] == 2  # only the two that predate it


def test_stats_resolutions_agent_since_is_none_when_no_agent_event_exists(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # The whole population predates any agent credit, so EVERY human count is
    # uncomparable — the render layer needs to be able to say exactly that.
    _write_events(tmp_checkpoint_dir, "/p/562b", [
        {"item_ref": "a", "kind": "resolution", "status": "resolved",
         "source": "cli", "ts": "2026-07-10T00:00:00Z"},
    ])
    res = _res(capsys, monkeypatch, "/p/562b")
    assert res["agent_since"] is None
    assert res["human_before_agent"] == 1


def test_stats_resolutions_agent_since_counts_a_verified_stamp_too(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # An agent claim can be pruned while its serializer verification stamp
    # survives; that stamp is equally proof the path existed.
    from daimon_briefing import capture
    _write_events(tmp_checkpoint_dir, "/p/562c", [
        {"item_ref": "a", "kind": "resolution", "status": "resolved",
         "source": "cli", "ts": "2026-07-10T00:00:00Z"},
        {"item_ref": "b", "kind": "resolution",
         "status": capture.AGENT_VERIFIED_STATUS,
         "source": "serializer", "ts": "2026-07-25T00:00:00Z"},
    ])
    res = _res(capsys, monkeypatch, "/p/562c")
    assert res["agent_since"] == "2026-07-25T00:00:00Z"
    assert res["human_before_agent"] == 1


def test_stats_render_flags_human_credit_that_predates_agent_capability(capsys):
    # #562: the number itself is not wrong, the missing context is. A reader
    # must not be able to take "human 36 / agent 2" as a ratio when most of
    # the 36 landed before agent credit could be recorded at all.
    from daimon_briefing import render
    render.render_stats({"usage": {}, "store": {"items_by_kind": {}, "checkpoints": 0,
                                   "project_buckets": 0, "items_verbatim": 0,
                                   "items_inferred": 0, "items_untagged": 0,
                                   "items_carried": 0},
                         "capture": {"success": 0, "skipped": 0, "errors": 0,
                                     "fallback_serializes": 0, "hosts": {}},
                         "resolutions": {
        "human": 36, "agent_verified": 2, "agent_pending": 0, "refused": 0,
        "agent_since": "2026-07-31T00:00:00Z", "human_before_agent": 36}})
    out = capsys.readouterr().out
    assert "36" in out
    assert "2026-07-31" in out
    assert "predate" in out


def test_stats_render_says_nothing_extra_once_the_populations_overlap(capsys):
    # Once human credit accrues after the agent path exists, the comparison is
    # legitimate and the caveat must disappear rather than nag forever.
    from daimon_briefing import render
    render.render_stats({"usage": {}, "store": {"items_by_kind": {}, "checkpoints": 0,
                                   "project_buckets": 0, "items_verbatim": 0,
                                   "items_inferred": 0, "items_untagged": 0,
                                   "items_carried": 0},
                         "capture": {"success": 0, "skipped": 0, "errors": 0,
                                     "fallback_serializes": 0, "hosts": {}},
                         "resolutions": {
        "human": 36, "agent_verified": 2, "agent_pending": 0, "refused": 0,
        "agent_since": "2026-07-31T00:00:00Z", "human_before_agent": 0}})
    assert "predate" not in capsys.readouterr().out


def test_stats_resolutions_agent_event_without_a_stamp_does_not_set_the_line(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # events.jsonl is append-only and older writers may have omitted ts. An
    # undated agent event still proves the path exists, but it cannot date it,
    # so the boundary stays unknown rather than being guessed as "the epoch".
    _write_events(tmp_checkpoint_dir, "/p/562d", [
        {"item_ref": "a", "kind": "resolution", "status": "resolved",
         "source": "cli", "ts": "2026-07-10T00:00:00Z"},
        {"item_ref": "b", "kind": "resolution",
         "status": "resolving-candidate", "source": "agent"},  # no ts
    ])
    res = _res(capsys, monkeypatch, "/p/562d")
    assert res["agent_since"] is None
    assert res["human_before_agent"] == 1


def test_rich_stats_renders_the_same_predate_note(capsys, monkeypatch):
    # Both renderers carry the caveat or half the readers never see it.
    from daimon_briefing import render
    monkeypatch.setattr(render, "supports_rich", lambda: True)
    render.render_stats({"usage": {}, "store": {"items_by_kind": {},
                         "checkpoints": 0, "project_buckets": 0,
                         "items_verbatim": 0, "items_inferred": 0,
                         "items_untagged": 0, "items_carried": 0},
                         "capture": {"success": 0, "skipped": 0, "errors": 0,
                                     "fallback_serializes": 0, "hosts": {}},
                         "resolutions": {
        "human": 36, "agent_verified": 2, "agent_pending": 0, "refused": 0,
        "agent_since": "2026-07-31T00:00:00Z", "human_before_agent": 36}})
    out = capsys.readouterr().out
    assert "predate" in out and "2026-07-31" in out


def test_stats_resolutions_human_counts_events_not_refs(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # #480 slice 5's own wording: "count EVENTS, not refs" — two human
    # resolutions on the SAME ref (e.g. a later correction) must count as 2,
    # not fold down to 1 the way store.resolutions()'s latest-wins view would.
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    store.append_event("o-a", "resolved", source="cli", project_dir="/p/A", writer=Writer.HUMAN)
    store.append_event("o-a", "superseded-by:o-b", source="cli", project_dir="/p/A", writer=Writer.HUMAN)
    rc = cli.main(["stats", "--json"])
    assert rc == 0
    res = json.loads(capsys.readouterr().out)["resolutions"]
    assert res["human"] == 2
    # sanity: the fold really does collapse them to one ref
    assert len(store.resolutions(project_dir="/p/A")) == 1


def test_stats_resolutions_skips_garbage_lines_and_counts_the_rest(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # events.jsonl is append-only under concurrent writers — a torn/garbage
    # line must be skipped, never crash the counter or eat the valid lines
    # around it (same reader stance as store.resolutions itself).
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    store.append_event("o-a", "resolved", source="cli", project_dir="/p/A", writer=Writer.HUMAN)
    store.append_event("o-b", "resolved", source="cli", project_dir="/p/A", writer=Writer.HUMAN)
    slug = store.project_slug("/p/A")
    events_path = tmp_checkpoint_dir / slug / "events.jsonl"
    # Planted AFTER the rows are written: a ledger holding a garbage line is
    # unproven, and a writer refuses it (#1132 PR 10b).
    with events_path.open("a", encoding="utf-8") as f:
        f.write("{not json at all\n")
        f.write('"a json string, not an object"\n')
        f.write('{"status": "resolved", "source": "cli", "kind": "resolution"}\n')  # no item_ref
    rc = cli.main(["stats", "--json"])
    assert rc == 0
    res = json.loads(capsys.readouterr().out)["resolutions"]
    assert res["human"] == 2  # both real resolves, none of the garbage


def test_stats_resolutions_pending_count_fails_open_on_fold_error(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # The pending count re-reads the fold; a broken fold must cost only that
    # one number (stays 0), never the stats command — same fail-open stance
    # as the loops listing.
    from daimon_briefing import capture, store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    store.append_event("o-a", "resolved", source="cli", project_dir="/p/A", writer=Writer.HUMAN)
    def boom(events):
        raise RuntimeError("corrupt fold")
    # Scoped to the guarded call: store.resolutions itself is also used by
    # _stats_events, deliberately unguarded there — breaking it globally
    # tests a different section's (absent) error handling, not this one's.
    monkeypatch.setattr(capture, "_pending_agent_candidates", boom)
    rc = cli.main(["stats", "--json"])
    assert rc == 0
    res = json.loads(capsys.readouterr().out)["resolutions"]
    assert res["agent_pending"] == 0
    assert res["human"] == 1  # the direct line scan is untouched by the fold


def test_stats_resolutions_human_excludes_forget_and_log_events(
        tmp_checkpoint_dir, capsys, monkeypatch):
    # forget's tombstone and daimon log's freeform row both default to
    # source="cli" too, and forget's is_resolved reads True — neither is a
    # `daimon resolve` decision, so both must stay out of the human count.
    # Both go through the real CLI commands, not a raw store call with an
    # arbitrary event kind — scar 0025: any kind other than tombstone or
    # corroboration, written against a REAL item_ref, silently resolves it
    # via the same fold this test exercises. `daimon log`'s ref is hardcoded
    # "" (cli._cmd_log), which is what keeps it inert here, and routing
    # through the command is the honest way to prove that rather than
    # asserting it via a hand-picked literal.
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    store.append_event("o-a", "forgotten:abc123", kind="tombstone", project_dir="/p/A", tombstone=True, source="cli", writer=Writer.HUMAN)
    assert cli.main(["log", "--text", "an ordinary log line", "--kind", "note",
                     "--project", "/p/A"]) == 0
    capsys.readouterr()
    rc = cli.main(["stats", "--json"])
    assert rc == 0
    res = json.loads(capsys.readouterr().out)["resolutions"]
    assert res["human"] == 0


def test_stats_resolutions_human_excludes_reopen_and_pending_candidate(
        tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    store.append_event("o-a", "reopened", source="cli", project_dir="/p/A", writer=Writer.HUMAN)
    store.append_event("o-b", "resolving-candidate", source="agent",
                       note="quote", project_dir="/p/A", writer=Writer.HUMAN)
    rc = cli.main(["stats", "--json"])
    assert rc == 0
    res = json.loads(capsys.readouterr().out)["resolutions"]
    assert res["human"] == 0
    assert res["agent_verified"] == 0
    assert res["agent_pending"] == 1


def test_stats_resolutions_scoped_to_current_project(
        tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    store.append_event("o-a", "resolved", source="cli", project_dir="/p/A", writer=Writer.HUMAN)
    store.append_event("o-b", "resolved", source="cli", project_dir="/p/OTHER", writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["stats", "--json"])
    assert rc == 0
    res = json.loads(capsys.readouterr().out)["resolutions"]
    assert res["human"] == 1


def test_stats_plain_renders_resolutions_section(tmp_checkpoint_dir, capsys):
    rc = cli.main(["stats"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "resolutions (this project, lifetime):" in out
    assert "human: 0" in out
    assert "agent-verified: 0" in out
    assert "agent-pending: 0" in out
    assert "refused (this machine): 0" in out


def test_stats_rich_renders_resolutions_section(tmp_checkpoint_dir, capsys, monkeypatch):
    pytest.importorskip("rich")
    from daimon_briefing import render
    monkeypatch.setattr(render, "supports_rich", lambda: True)
    rc = cli.main(["stats"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "resolutions" in out.lower()
    assert "agent-verified" in out.lower()
    assert "agent-pending" in out.lower()
    assert "refused (this machine)" in out.lower()


# ---- retention: hook briefings vs deliberate re-reads ----


def _usage_line(days_ago, cmd, now):
    stamp = (now - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return f"{stamp} {cmd}\n"


def test_retention_counts_hook_briefs_and_rereads_in_window(tmp_log_dir):
    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "usage.log").write_text(
        _usage_line(20, "brief", now)          # before first auto -> untagged
        + _usage_line(10, "brief:auto", now)   # first auto = upgrade marker
        + _usage_line(5, "brief:auto", now)
        + _usage_line(4, "brief", now)         # after marker -> deliberate re-read
        + _usage_line(3, "status", now)
        + _usage_line(2, "recall", now)
        + _usage_line(16, "status", now)       # outside the 14d window -> ignored
    )
    r = cli._stats_retention(now=now)
    assert r["window_days"] == 14
    assert r["hook_briefs"] == 2
    # status is ops polling, not a memory re-read (#232): tracked separately,
    # never in the total or the ratio.
    assert r["rereads"] == {"brief": 1, "recall": 1}
    assert r["status_checks"] == 1
    assert r["rereads_total"] == 2
    assert r["rereads_per_briefing"] == 1.0
    assert r["untagged_briefs"] == 1
    assert r["stale_hook_warning"] is False


def test_retention_zero_hook_briefs_ratio_is_none(tmp_log_dir):
    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "usage.log").write_text(_usage_line(1, "status", now))
    r = cli._stats_retention(now=now)
    assert r["hook_briefs"] == 0
    assert r["rereads_per_briefing"] is None


def test_retention_status_alone_never_moves_the_value_signal(tmp_log_dir):
    """A pure debugging session (#232): status polling plus hook briefings,
    zero memory reads. The ratio must read 0.0, not climb with ops noise."""
    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "usage.log").write_text(
        _usage_line(5, "brief:auto", now)
        + _usage_line(3, "status", now)
        + _usage_line(2, "status", now)
        + _usage_line(1, "status", now)
    )
    r = cli._stats_retention(now=now)
    assert r["status_checks"] == 3
    assert r["rereads_total"] == 0
    assert r["rereads_per_briefing"] == 0.0


def test_retention_all_briefs_untagged_when_no_auto_ever(tmp_log_dir):
    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "usage.log").write_text(
        _usage_line(3, "brief", now) + _usage_line(1, "brief", now))
    r = cli._stats_retention(now=now)
    assert r["untagged_briefs"] == 2
    assert r["rereads"]["brief"] == 0  # never guessed


def test_retention_stale_hook_warning_fires_on_spawns_without_auto(tmp_log_dir):
    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    stamp = (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        f"{stamp} session-end: spawned serialize for S9 (pid 1)\n")
    r = cli._stats_retention(now=now)
    assert r["stale_hook_warning"] is True


def test_retention_no_warning_without_spawns(tmp_log_dir):
    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    r = cli._stats_retention(now=now)
    assert r["stale_hook_warning"] is False


def test_retention_no_stale_warning_on_hookless_briefing_hosts(tmp_log_dir):
    # #349: Windsurf (and Codex) have no SessionStart auto-brief hook, so a
    # machine served only by them can NEVER log brief:auto — the warning was
    # permanent and its advice (re-run hooks install) could not fix it.
    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    stamp = (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        f"{stamp} windsurf-cascade: spawned serialize for W1 (pid 1)\n"
        f"{stamp} windsurf-finalizer: spawned serialize for W1 (pid 2)\n"
        f"{stamp} codex-stop: spawned serialize for C1 (pid 3)\n")
    r = cli._stats_retention(now=now)
    assert r["stale_hook_warning"] is False


def test_retention_stale_warning_still_fires_on_mixed_hosts(tmp_log_dir):
    # One auto-brief-capable spawn among hookless ones keeps the warning live.
    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    stamp = (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        f"{stamp} windsurf-cascade: spawned serialize for W1 (pid 1)\n"
        f"{stamp} session-end: spawned serialize for S1 (pid 2)\n")
    r = cli._stats_retention(now=now)
    assert r["stale_hook_warning"] is True


# ---- #477: the ratio must not mix host populations ----


def _host_spawn_line(days_ago, host, sid, now):
    stamp = (now - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return f"{stamp} {host}: spawned serialize for {sid} (pid 1)\n"


def test_retention_no_spawn_log_keeps_hook_semantics(tmp_log_dir):
    """No serialize.log at all: nothing contradicts the hook reading, so plain
    `brief` stays a deliberate re-read and the ratio is computed as before."""
    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "usage.log").write_text(
        _usage_line(5, "brief:auto", now) + _usage_line(4, "brief", now))
    r = cli._stats_retention(now=now)
    assert r["delivery_mode"] == "none"
    assert r["briefings_total"] == 1
    assert r["rereads"]["brief"] == 1
    assert r["rereads_per_briefing"] == 1.0


def test_retention_hook_only_machine_counts_briefs_as_rereads(tmp_log_dir):
    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        _host_spawn_line(2, "session-end", "S1", now))
    (tmp_log_dir / "usage.log").write_text(
        _usage_line(5, "brief:auto", now)
        + _usage_line(4, "brief", now)
        + _usage_line(3, "recall", now))
    r = cli._stats_retention(now=now)
    assert r["delivery_mode"] == "hook"
    assert r["hook_briefs"] == 1
    assert r["skill_briefs"] == 0
    assert r["briefings_total"] == 1
    assert r["rereads"] == {"brief": 1, "recall": 1}
    assert r["rereads_per_briefing"] == 2.0


def test_retention_hookless_machine_reports_skill_delivered_briefings(tmp_log_dir):
    """#477 / #349: Cascade has no session-start event, so `daimon brief` run by
    the skill IS the briefing being delivered. Counting it as a deliberate
    re-read made the only working delivery path on that host invisible."""
    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        _host_spawn_line(2, "windsurf-cascade", "W1", now)
        + _host_spawn_line(1, "codex-stop", "C1", now))
    (tmp_log_dir / "usage.log").write_text(
        _usage_line(5, "brief", now)
        + _usage_line(4, "brief", now)
        + _usage_line(3, "recall", now))
    r = cli._stats_retention(now=now)
    assert r["delivery_mode"] == "skill"
    assert r["hook_briefs"] == 0
    assert r["skill_briefs"] == 2
    assert r["briefings_total"] == 2
    # a hookless host can never log brief:auto, so the pre-auto "untagged"
    # rule must not swallow its briefings.
    assert r["untagged_briefs"] == 0
    assert r["rereads"] == {"brief": 0, "recall": 1}
    assert r["rereads_total"] == 1
    assert r["rereads_per_briefing"] == 0.5


def test_retention_mixed_hosts_withhold_the_ratio(tmp_log_dir):
    """The #477 defect itself: one stray auto-capable session puts 1 in the
    denominator while a fortnight of hookless `brief`/`recall` accumulates in
    the numerator. That rendered as a confident `8.0`. Withhold instead (#54)."""
    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        _host_spawn_line(2, "windsurf-cascade", "W1", now)
        + _host_spawn_line(1, "session-end", "S1", now))
    (tmp_log_dir / "usage.log").write_text(
        _usage_line(6, "brief:auto", now)
        + "".join(_usage_line(5, "brief", now) for _ in range(4))
        + "".join(_usage_line(4, "recall", now) for _ in range(4)))
    r = cli._stats_retention(now=now)
    assert r["delivery_mode"] == "mixed"
    assert r["hook_briefs"] == 1
    # the plain `brief` lines are neither confidently delivery nor re-read
    assert r["ambiguous_briefs"] == 4
    assert r["rereads"]["brief"] == 0
    assert r["rereads_per_briefing"] is None


def test_retention_mixed_hosts_still_counts_recall(tmp_log_dir):
    """Ambiguity is confined to `brief`. `recall` is a re-read on every host and
    must stay visible even when the ratio is withheld."""
    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        _host_spawn_line(2, "windsurf-cascade", "W1", now)
        + _host_spawn_line(1, "session-end", "S1", now))
    (tmp_log_dir / "usage.log").write_text(
        _usage_line(6, "brief:auto", now) + _usage_line(3, "recall", now))
    r = cli._stats_retention(now=now)
    assert r["rereads"]["recall"] == 1
    assert r["rereads_total"] == 1
    assert r["rereads_per_briefing"] is None


def test_retention_skill_mode_with_no_briefs_has_no_ratio(tmp_log_dir):
    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        _host_spawn_line(2, "windsurf-cascade", "W1", now))
    (tmp_log_dir / "usage.log").write_text(_usage_line(1, "recall", now))
    r = cli._stats_retention(now=now)
    assert r["delivery_mode"] == "skill"
    assert r["briefings_total"] == 0
    assert r["rereads_per_briefing"] is None


def test_retention_stale_spawns_do_not_set_the_delivery_mode(tmp_log_dir):
    """Host population is read from the same window as the counters. A Windsurf
    spawn from two months ago must not reclassify this fortnight's briefings."""
    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        _host_spawn_line(60, "windsurf-cascade", "W1", now)
        + _host_spawn_line(2, "session-end", "S1", now))
    (tmp_log_dir / "usage.log").write_text(
        _usage_line(5, "brief:auto", now) + _usage_line(4, "brief", now))
    r = cli._stats_retention(now=now)
    assert r["delivery_mode"] == "hook"
    assert r["rereads_per_briefing"] == 1.0


def test_spawns_in_window_skips_garbage_and_stale_spawns(tmp_log_dir):
    # Non-spawn lines are skipped, an unparseable stamp is not a crash, and a
    # spawn older than the window reports False rather than a stale True.
    from daimon_briefing import ledger

    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    old = (now - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        "totally unrelated line\n"
        f"{old} session-end: spawned serialize for S-old (pid 1)\n"
    )
    assert ledger._spawns_in_window(now - timedelta(days=14)) is False
    assert ledger._parse_stamp("not-a-stamp") is None


def test_spawns_in_window_count_tallies_in_window_only(tmp_log_dir):
    # The FAIL-alarm's read side (#265): count every hook spawn inside the
    # window, skip stale ones and non-spawn noise. The boolean probe is just
    # count > 0, so both stay in lockstep on one regex.
    from daimon_briefing import ledger

    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    recent = (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    old = (now - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        "not a spawn line\n"
        f"{recent} session-end: spawned serialize for S1 (pid 1)\n"
        f"{recent} codex-stop: spawned serialize for S2 (pid 2)\n"
        f"{old} session-end: spawned serialize for S-old (pid 3)\n"
    )
    cutoff = now - timedelta(days=14)
    assert ledger._spawns_in_window_count(cutoff) == 2
    assert ledger._spawns_in_window(cutoff) is True


# ---- capture alarm: silent-capture FAIL tier (#265) ----


def _spawn_line(days_ago, sid, now_epoch):
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_epoch - days_ago * 86400))
    return f"{stamp} session-end: spawned serialize for {sid} (reason: exit, project: /p/A)\n"


def test_capture_alarm_fails_on_spawns_without_checkpoints(tmp_log_dir, tmp_checkpoint_dir):
    now = time.time()
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        _spawn_line(2, "S1", now) + _spawn_line(3, "S2", now) + _spawn_line(4, "S3", now))
    alarm = cli._capture_alarm(now)
    assert alarm is not None
    assert alarm["verdict"] == "fail"
    assert alarm["spawns"] == 3
    assert alarm["checkpoints"] == 0
    assert alarm["window_days"] == 14


def test_capture_alarm_silent_below_min_sessions(tmp_log_dir, tmp_checkpoint_dir):
    # Two spawns, zero checkpoints — still below the guard, so NO verdict at all:
    # silence, never a false FAIL on a low-activity machine.
    now = time.time()
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        _spawn_line(1, "S1", now) + _spawn_line(2, "S2", now))
    assert cli._capture_alarm(now) is None


def test_capture_alarm_silent_when_checkpoints_landing(
    tmp_log_dir, tmp_checkpoint_dir, sample_checkpoint
):
    from daimon_briefing import store

    now = time.time()
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        _spawn_line(2, "S1", now) + _spawn_line(3, "S2", now) + _spawn_line(4, "S3", now))
    store.write_checkpoint("S1", {**sample_checkpoint, "session_id": "S1"}, writer=Writer.HUMAN)
    assert cli._capture_alarm(now) is None


def test_capture_alarm_stale_spawns_dont_count(tmp_log_dir, tmp_checkpoint_dir):
    # Three spawns but all older than the window → below the in-window guard → silence.
    now = time.time()
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        _spawn_line(20, "S1", now) + _spawn_line(21, "S2", now) + _spawn_line(22, "S3", now))
    assert cli._capture_alarm(now) is None


def test_status_shows_capture_fail_at_top(tmp_log_dir, tmp_checkpoint_dir, capsys, monkeypatch):
    now = time.time()
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    monkeypatch.setenv("DAIMON_PLAIN", "1")
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        _spawn_line(1, "S1", now) + _spawn_line(2, "S2", now)
        + _spawn_line(3, "S3", now) + _spawn_line(4, "S4", now))
    cli.main(["status"])
    out = capsys.readouterr().out
    first = out.strip().splitlines()[0]
    assert "FAIL" in first and "silent capture" in first.lower()
    # Every fix hint the operator needs, unmissable near the top.
    assert "daimon heal" in out
    assert "serialize.log" in out
    assert "daimon configure --test" in out


def test_status_json_includes_capture_alarm(tmp_log_dir, tmp_checkpoint_dir, capsys, monkeypatch):
    now = time.time()
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        _spawn_line(1, "S1", now) + _spawn_line(2, "S2", now) + _spawn_line(3, "S3", now))
    cli.main(["status", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data["capture_alarm"]["verdict"] == "fail"
    assert data["capture_alarm"]["spawns"] == 3


def test_status_no_capture_alarm_when_healthy(
    tmp_log_dir, tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch
):
    from daimon_briefing import store

    now = time.time()
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    monkeypatch.setenv("DAIMON_PLAIN", "1")
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        _spawn_line(1, "S1", now) + _spawn_line(2, "S2", now) + _spawn_line(3, "S3", now))
    store.write_checkpoint("S1", {**sample_checkpoint, "session_id": "S1"}, project_dir="/p/A", writer=Writer.HUMAN)
    cli.main(["status"])
    assert "silent capture" not in capsys.readouterr().out.lower()
    cli.main(["status", "--json"])
    assert json.loads(capsys.readouterr().out)["capture_alarm"] is None


def test_stats_json_includes_retention(tmp_checkpoint_dir, tmp_log_dir,
                                       sample_checkpoint, capsys):
    from daimon_briefing import store
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    assert cli.main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert "retention" in data
    assert set(data["retention"]) >= {"window_days", "hook_briefs",
                                      "skill_briefs", "ambiguous_briefs",
                                      "briefings_total", "delivery_mode",
                                      "rereads", "status_checks",
                                      "rereads_total", "rereads_per_briefing",
                                      "untagged_briefs", "stale_hook_warning"}


def test_stats_plain_renders_retention_section(tmp_checkpoint_dir, tmp_log_dir,
                                               sample_checkpoint, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PLAIN", "1")
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    now = datetime.now(timezone.utc)
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "usage.log").write_text(_usage_line(1, "brief:auto", now)
                                           + _usage_line(0, "status", now))
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "retention (last 14d):" in out
    assert "briefings delivered: hook 1, skill-invoked 0  (total 1)" in out
    # the lone status poll is ops, not retention (#232)
    assert "status checks: 1  (ops, not counted)" in out
    assert "re-reads per briefing: 0.0" in out


def test_stats_rich_renders_retention_section(tmp_checkpoint_dir, tmp_log_dir,
                                              sample_checkpoint, capsys, monkeypatch):
    pytest.importorskip("rich")
    from daimon_briefing import render, store
    monkeypatch.setattr(render, "supports_rich", lambda: True)
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    now = datetime.now(timezone.utc)
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "usage.log").write_text(_usage_line(1, "brief:auto", now)
                                           + _usage_line(0, "status", now))
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "retention (last 14d)" in out
    assert "briefings delivered" in out
    assert "status checks (ops, not counted)" in out
    assert "0.0" in out  # ratio: the status poll counts apart (#232)


def test_stats_plain_says_why_the_ratio_is_withheld_on_mixed_hosts(
        tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys, monkeypatch):
    """#54 honesty rule: a withheld number must travel with its reason, because
    a caveat documented elsewhere does not survive a pasted stats table."""
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PLAIN", "1")
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    now = datetime.now(timezone.utc)
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        _host_spawn_line(2, "windsurf-cascade", "W1", now)
        + _host_spawn_line(1, "session-end", "S1", now))
    (tmp_log_dir / "usage.log").write_text(_usage_line(3, "brief:auto", now)
                                           + _usage_line(2, "brief", now))
    assert cli.main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "re-reads per briefing: n/a" in out
    assert "mixed hosts" in out
    assert "unclassified `brief` invocations: 1" in out


def test_stats_plain_warns_on_stale_hook(tmp_checkpoint_dir, tmp_log_dir,
                                         sample_checkpoint, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PLAIN", "1")
    store.write_checkpoint("S1", sample_checkpoint, writer=Writer.HUMAN)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "serialize.log").write_text(
        f"{stamp} session-end: spawned serialize for S9 (pid 1)\n")
    assert cli.main(["stats"]) == 0
    assert "re-run `daimon hooks install`" in capsys.readouterr().out


# ---- crash stamping (#92): timestamp header before uncaught tracebacks ------


def test_crash_excepthook_stamps_before_traceback(capsys, monkeypatch):
    # serialize-crash.log is the detached child's raw stderr — the only place
    # a timestamp can come from is the crashing process itself. The hook must
    # print one ISO-stamped header line, then the normal traceback.
    monkeypatch.setattr(sys, "argv", ["daimon", "serialize", "/tmp/t.md"])
    try:
        raise RuntimeError("boom for the stamp test")
    except RuntimeError:
        exc_type, exc, tb = sys.exc_info()
    cli._crash_stamp_excepthook(exc_type, exc, tb)
    err = capsys.readouterr().err
    first = err.splitlines()[0]
    assert re.fullmatch(
        r"--- crash \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z pid=\d+ "
        r"cmd=serialize ---", first)
    assert "RuntimeError: boom for the stamp test" in err


def test_main_installs_crash_excepthook(monkeypatch):
    monkeypatch.setattr(sys, "excepthook", sys.__excepthook__)
    with pytest.raises(SystemExit):
        cli.main(["--version"])
    assert sys.excepthook is cli._crash_stamp_excepthook


# ---- #102: daimon resolve / daimon log ----


def _write_cp_with_ids(store, project="/p/A"):
    cp = {"session_id": "S1", "working_context": {"open_questions": [
        {"text": "release pipeline awaiting manual approval step", "trust": "inferred"},
        {"text": "serializer chunk retry budget unclear", "trust": "inferred"},
    ]}}
    store.write_checkpoint("S1", cp, project_dir=project, writer=Writer.HUMAN)
    return cp


def test_resolve_by_exact_id_appends_event(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    assert cli.main(["resolve", iid]) == 0
    r = store.resolutions(project_dir="/p/A")
    assert store.is_resolved(r[iid])
    # the id is the reference: the event row carries no item text (#1132 PR 11b)
    assert "item_text" not in r[iid]


def test_resolve_by_unique_fuzzy_query(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    assert cli.main(["resolve", "release pipeline manual approval",
                     "--status", "resolved", "--note", "approved and shipped"]) == 0
    r = store.resolutions(project_dir="/p/A")
    assert r[iid]["note"] == "approved and shipped"


def test_resolve_ambiguous_refuses_and_lists_candidates(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = {"working_context": {"open_questions": [
        {"text": "gateway retry budget for serializer chunks"},
        {"text": "serializer chunk retry budget unclear"},
    ]}}
    store.write_checkpoint("S1", cp, project_dir="/p/A", writer=Writer.HUMAN)
    assert cli.main(["resolve", "serializer chunk retry budget"]) == 1
    out = capsys.readouterr().out
    for item in cp["working_context"]["open_questions"]:
        assert item["id"] in out  # both candidates listed with ids
    assert store.resolutions(project_dir="/p/A") == {}  # nothing appended


def test_resolve_no_match_exits_1(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    _write_cp_with_ids(store)
    assert cli.main(["resolve", "completely unrelated nonsense query"]) == 1
    assert store.resolutions(project_dir="/p/A") == {}


# ---- #303: resolve has no usage counter, and refusals leave no trace ----


def test_resolve_success_records_usage_event(tmp_checkpoint_dir, tmp_log_dir,
                                             capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    assert cli.main(["resolve", iid]) == 0
    lines = (tmp_log_dir / "usage.log").read_text().splitlines()
    assert lines[0].split()[1] == "resolve"


def test_resolve_ambiguous_records_distinct_usage_event(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = {"working_context": {"open_questions": [
        {"text": "gateway retry budget for serializer chunks"},
        {"text": "serializer chunk retry budget unclear"},
    ]}}
    store.write_checkpoint("S1", cp, project_dir="/p/A", writer=Writer.HUMAN)
    assert cli.main(["resolve", "serializer chunk retry budget"]) == 1
    lines = (tmp_log_dir / "usage.log").read_text().splitlines()
    assert lines[0].split()[1] == "resolve:ambiguous"
    # a refused attempt must never also count as a successful resolve
    assert all(line.split()[1] != "resolve" for line in lines)


def test_resolve_no_match_records_distinct_usage_event(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    _write_cp_with_ids(store)
    assert cli.main(["resolve", "completely unrelated nonsense query"]) == 1
    lines = (tmp_log_dir / "usage.log").read_text().splitlines()
    assert lines[0].split()[1] == "resolve:no-match"
    assert all(line.split()[1] != "resolve" for line in lines)


def test_resolve_usage_write_failure_does_not_break_resolve(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    # #303 constraint: _note_usage must never break the command it instruments.
    # Force the write to fail by putting a FILE where the log dir must be a
    # directory — mkdir(parents=True, exist_ok=True) then raises OSError, which
    # _note_usage already swallows; resolve itself must still succeed.
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    tmp_log_dir.parent.mkdir(parents=True, exist_ok=True)
    tmp_log_dir.write_text("not a directory", encoding="utf-8")
    assert cli.main(["resolve", iid]) == 0
    r = store.resolutions(project_dir="/p/A")
    assert store.is_resolved(r[iid])


def test_stats_surfaces_resolve_usage_counters(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    assert cli.main(["resolve", iid]) == 0
    assert cli.main(["resolve", "completely unrelated nonsense query"]) == 1

    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/B")
    cp2 = {"working_context": {"open_questions": [
        {"text": "gateway retry budget for serializer chunks"},
        {"text": "serializer chunk retry budget unclear"},
    ]}}
    store.write_checkpoint("S2", cp2, project_dir="/p/B", writer=Writer.HUMAN)
    assert cli.main(["resolve", "serializer chunk retry budget"]) == 1

    capsys.readouterr()
    rc = cli.main(["stats", "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["usage"]["resolve"] == 1
    assert data["usage"]["resolve:no-match"] == 1
    assert data["usage"]["resolve:ambiguous"] == 1


def test_existing_usage_counters_unaffected_by_resolve_instrumentation(
        tmp_checkpoint_dir, tmp_log_dir, sample_checkpoint, capsys, monkeypatch):
    from daimon_briefing import store
    store.write_checkpoint("S1", sample_checkpoint, project_dir="/p/A", writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    assert cli.main(["brief"]) == 0
    assert cli.main(["recall", "chunk"]) == 0
    capsys.readouterr()
    rc = cli.main(["stats", "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["usage"]["brief"] == 1
    assert data["usage"]["recall"] == 1
    assert "resolve" not in data["usage"]


# ---- #304: resolve --dry-run — look before the write ----


def test_resolve_dry_run_unique_match_prints_would_resolve_and_writes_no_event(
        tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    rc = cli.main(["resolve", "release pipeline manual approval", "--dry-run"])
    assert rc == 0
    out = capsys.readouterr().out
    assert iid in out
    assert "release pipeline awaiting manual approval step" in out
    assert store.resolutions(project_dir="/p/A") == {}


def test_resolve_dry_run_by_exact_id_writes_no_event(
        tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    assert cli.main(["resolve", iid, "--dry-run"]) == 0
    assert store.resolutions(project_dir="/p/A") == {}


def test_resolve_dry_run_ambiguous_output_identical_to_normal_run(
        tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = {"working_context": {"open_questions": [
        {"text": "gateway retry budget for serializer chunks"},
        {"text": "serializer chunk retry budget unclear"},
    ]}}
    store.write_checkpoint("S1", cp, project_dir="/p/A", writer=Writer.HUMAN)
    rc_normal = cli.main(["resolve", "serializer chunk retry budget"])
    out_normal = capsys.readouterr().out
    rc_dry = cli.main(["resolve", "serializer chunk retry budget", "--dry-run"])
    out_dry = capsys.readouterr().out
    assert rc_normal == rc_dry == 1
    assert out_normal == out_dry
    assert store.resolutions(project_dir="/p/A") == {}


def test_resolve_dry_run_no_match_output_identical_to_normal_run(
        tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    _write_cp_with_ids(store)
    rc_normal = cli.main(["resolve", "completely unrelated nonsense query"])
    out_normal = capsys.readouterr().out
    rc_dry = cli.main(["resolve", "completely unrelated nonsense query", "--dry-run"])
    out_dry = capsys.readouterr().out
    assert rc_normal == rc_dry == 1
    assert out_normal == out_dry
    assert store.resolutions(project_dir="/p/A") == {}


def test_resolve_without_dry_run_still_writes_event(tmp_checkpoint_dir, capsys, monkeypatch):
    # explicit regression guard: the default (no flag) path must be untouched.
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    assert cli.main(["resolve", iid]) == 0
    assert store.is_resolved(store.resolutions(project_dir="/p/A")[iid])


def test_resolve_dry_run_records_distinct_usage_tag_not_success_or_refusal(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    # A dry-run is an attempt, not a write: it must not inflate the "resolve"
    # success counter (#305) nor collide with the refusal tags, or it would
    # corrupt the very refusal-rate signal #303/#305 exist to expose.
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    assert cli.main(["resolve", "release pipeline manual approval", "--dry-run"]) == 0
    lines = (tmp_log_dir / "usage.log").read_text().splitlines()
    tags = [line.split()[1] for line in lines]
    assert tags == ["resolve:dry-run"]
    assert iid  # sanity: the fixture produced a real item id


def test_stats_counts_resolve_dry_run_separately_from_resolve(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    assert cli.main(["resolve", "release pipeline manual approval", "--dry-run"]) == 0
    assert cli.main(["resolve", iid]) == 0
    capsys.readouterr()
    rc = cli.main(["stats", "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["usage"]["resolve:dry-run"] == 1
    assert data["usage"]["resolve"] == 1


def test_resolve_argparser_has_dry_run_flag(monkeypatch):
    # Mirrors test_heal_argparser_has_dry_run: stub _cmd_resolve to capture
    # the parsed flag rather than exercising the full bind.
    seen = {}
    monkeypatch.setattr(cli, "_cmd_resolve",
                         lambda args: seen.setdefault("dry_run", args.dry_run) or 0)
    cli.main(["resolve", "some-id"])
    assert seen["dry_run"] is False
    seen.clear()
    cli.main(["resolve", "some-id", "--dry-run"])
    assert seen["dry_run"] is True


def test_log_appends_freeform_event(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    _write_cp_with_ids(store)
    assert cli.main(["log", "--text", "midnight deploy went clean"]) == 0
    slug = store.project_slug("/p/A")
    line = json.loads((tmp_checkpoint_dir / slug / "events.jsonl").read_text().splitlines()[0])
    assert line["kind"] == "note"
    assert line["note"] == "midnight deploy went clean"
    assert line["item_ref"] == ""


# ---- #480 slice 1: daimon loops — the resolve-handle listing ----


def test_loops_lists_open_loop_items_with_ids(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    assert cli.main(["loops"]) == 0
    out = capsys.readouterr().out
    for item in cp["working_context"]["open_questions"]:
        assert item["id"] in out
        assert item["text"] in out


def test_loops_excludes_item_withheld_by_resolution(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    resolved_id = cp["working_context"]["open_questions"][0]["id"]
    live_id = cp["working_context"]["open_questions"][1]["id"]
    assert cli.main(["resolve", resolved_id]) == 0
    capsys.readouterr()  # discard resolve's own output
    assert cli.main(["loops"]) == 0
    out = capsys.readouterr().out
    assert resolved_id not in out
    assert live_id in out


def test_loops_excludes_item_withheld_by_quarantine(tmp_checkpoint_dir, capsys, monkeypatch):
    # #1109 PR 2 review: a quarantined item must not surface as a
    # `daimon resolve` target either.
    from daimon_briefing import store, trust
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    quarantined_id = cp["working_context"]["open_questions"][0]["id"]
    live_id = cp["working_context"]["open_questions"][1]["id"]
    trust.propose(text="release pipeline awaiting manual approval step",
                  kind="question", reason="planted, not a real open question",
                  evidence=["issue:1109"], channel="cli-tty",
                  project_dir="/p/A")
    assert cli.main(["loops"]) == 0
    out = capsys.readouterr().out
    assert quarantined_id not in out
    assert "release pipeline awaiting manual approval step" not in out
    assert live_id in out


def test_loops_no_checkpoint_exits_0_with_friendly_message(tmp_checkpoint_dir, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    assert cli.main(["loops"]) == 0
    out = capsys.readouterr().out
    assert "no checkpoint" in out.lower()


def test_loops_skips_idless_and_empty_text_items(tmp_checkpoint_dir, capsys, monkeypatch):
    # A legacy item with no id has no handle to print; an id-bearing item with
    # blank text would render as a bare handle. Both skip, neither crashes.
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = {"session_id": "S1", "working_context": {"open_questions": [
        {"text": "legacy loop without an id", "trust": "inferred"},
        {"text": "live loop with an id", "trust": "inferred"},
    ]}}
    store.write_checkpoint("S1", cp, project_dir="/p/A", writer=Writer.HUMAN)
    # Strip the id write_checkpoint stamped on the first item, blank the text
    # path via a raw edit of the stored checkpoint.
    stored = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN,
                                    admit=store.Admit.ANY)
    items = stored["working_context"]["open_questions"]
    items[0].pop("id", None)
    items[1]["text"] = "   "
    import json
    p = store.project_latest_path("/p/A")
    p.write_text(json.dumps(stored), encoding="utf-8")
    assert cli.main(["loops"]) == 0
    out = capsys.readouterr().out
    assert "no open loops" in out
    assert "legacy loop" not in out


def test_loops_fails_open_when_resolutions_fold_raises(tmp_checkpoint_dir, capsys, monkeypatch):
    # A broken events fold must not take the listing down with it: the loops
    # still print (none is closed by a ledger nobody could read) and the
    # note names the ledger (#1132 PR 7a).
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    def boom(rows):
        raise RuntimeError("corrupt events log")
    monkeypatch.setattr(store, "fold_resolutions", boom)
    assert cli.main(["loops"]) == 0
    out = capsys.readouterr().out
    assert cp["working_context"]["open_questions"][0]["id"] in out
    assert "⚠ events.jsonl is unreadable" in out


def test_loops_no_open_loops_exits_0_with_friendly_message(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = {"working_context": {"recent_decisions": [
        {"text": "adopt D-007 prompt", "trust": "verbatim"}]}}
    store.write_checkpoint("S1", cp, project_dir="/p/A", writer=Writer.HUMAN)
    assert cli.main(["loops"]) == 0
    out = capsys.readouterr().out
    assert "no open loops" in out.lower()


def test_loops_excludes_decisions_scope_guard(tmp_checkpoint_dir, capsys, monkeypatch):
    # #480 slice 1 scope guard: decisions are valid `daimon resolve` targets
    # too, but are not loop-shaped — `daimon loops` must not list them.
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = {"working_context": {
        "open_questions": [{"text": "chunk threshold unclear", "trust": "inferred"}],
        "recent_decisions": [{"text": "adopt D-007 prompt", "trust": "verbatim"}],
    }}
    store.write_checkpoint("S1", cp, project_dir="/p/A", writer=Writer.HUMAN)
    assert cli.main(["loops"]) == 0
    out = capsys.readouterr().out
    assert "chunk threshold unclear" in out
    assert "adopt D-007 prompt" not in out


def test_loops_records_usage_event(tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    _write_cp_with_ids(store)
    assert cli.main(["loops"]) == 0
    lines = (tmp_log_dir / "usage.log").read_text().splitlines()
    assert lines[0].split()[1] == "loops"


# ---- #480 slice 2: daimon resolve --by agent --evidence — the agent write path ----


def test_resolve_by_agent_without_evidence_refuses_and_writes_nothing(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    assert cli.main(["resolve", iid, "--by", "agent"]) == 1
    assert store.resolutions(project_dir="/p/A") == {}
    lines = (tmp_log_dir / "usage.log").read_text().splitlines()
    assert lines[0].split()[1] == "resolve:no-evidence"


def test_resolve_by_agent_with_whitespace_evidence_refuses(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    assert cli.main(["resolve", iid, "--by", "agent", "--evidence", "   "]) == 1
    assert store.resolutions(project_dir="/p/A") == {}
    lines = (tmp_log_dir / "usage.log").read_text().splitlines()
    assert lines[0].split()[1] == "resolve:no-evidence"


def test_resolve_by_agent_with_evidence_appends_candidate_event(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    rc = cli.main(["resolve", iid, "--by", "agent",
                   "--evidence", "we shipped the manual approval step in 0.9"])
    assert rc == 0
    evt = store.resolutions(project_dir="/p/A")[iid]
    assert evt["source"] == "agent"
    assert evt["note"] == "we shipped the manual approval step in 0.9"
    lines = (tmp_log_dir / "usage.log").read_text().splitlines()
    assert lines[0].split()[1] == "resolve:agent"


def test_resolve_by_agent_candidate_never_withholds_human_resolve_still_does(
        tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    # #480 slice 2 core safety property: an agent candidate must not shadow
    # the item from brief/loops — the same "never withheld" guarantee #14
    # supersede-candidates already have. A human `resolve` on the SAME KIND
    # of item withholds exactly as it always has.
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    written = store.read_latest_body(project_dir="/repo/x",
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    agent_item = written["working_context"]["open_questions"][0]
    human_item = written["working_context"]["open_questions"][1]

    rc = cli.main(["resolve", agent_item["id"], "--by", "agent",
                   "--evidence", "the user merged PR #6 from the GitHub UI",
                   "--project", "/repo/x"])
    assert rc == 0

    rc = cli.main(["brief", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    assert agent_item["text"] in out  # agent candidate: still shown, unverified

    rc = cli.main(["loops", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    assert agent_item["id"] in out  # loops: still listed

    rc = cli.main(["resolve", human_item["id"], "--project", "/repo/x"])
    assert rc == 0
    capsys.readouterr()
    rc = cli.main(["brief", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    assert human_item["text"] not in out  # human resolve: withheld as always


def test_resolve_human_path_records_observed_tty_source_and_status(
        tmp_checkpoint_dir, capsys, monkeypatch):
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    rc = cli.main(["resolve", iid])
    assert rc == 0
    out = capsys.readouterr().out
    text = cp["working_context"]["open_questions"][0]["text"]
    assert out == (f"resolved {iid}: {text} [resolved]\n"
                   f"  event: {store.resolutions(project_dir='/p/A')[iid]['event_id']}\n")
    evt = store.resolutions(project_dir="/p/A")[iid]
    assert evt["source"] == "cli-tty"
    assert evt["status"] == "resolved"
    assert store.is_resolved(evt)


def test_resolve_human_path_refuses_without_interactive_terminal(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    assert cli.main(["resolve", iid]) == 1
    out = capsys.readouterr().out
    assert "interactive terminal" in out
    assert "--by agent --evidence" in out
    assert store.resolutions(project_dir="/p/A") == {}
    assert "resolve:noninteractive" in tmp_log_dir.joinpath(
        "usage.log").read_text()


def test_resolve_evidence_without_by_agent_is_rejected(
        tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    rc = cli.main(["resolve", iid, "--evidence", "some quote"])
    assert rc == 1
    assert store.resolutions(project_dir="/p/A") == {}


def test_resolve_by_agent_evidence_dry_run_writes_nothing(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    rc = cli.main(["resolve", iid, "--by", "agent", "--evidence", "quote",
                   "--dry-run"])
    assert rc == 0
    assert store.resolutions(project_dir="/p/A") == {}
    lines = (tmp_log_dir / "usage.log").read_text().splitlines()
    assert lines[0].split()[1] == "resolve:dry-run"


def test_resolve_by_agent_fuzzy_target_binds_uniquely(
        tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    rc = cli.main(["resolve", "release pipeline manual approval", "--by", "agent",
                   "--evidence", "shipped the approval step"])
    assert rc == 0
    evt = store.resolutions(project_dir="/p/A")[iid]
    assert evt["source"] == "agent"


def test_resolve_by_agent_ambiguous_target_still_refuses_with_candidates(
        tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = {"working_context": {"open_questions": [
        {"text": "gateway retry budget for serializer chunks"},
        {"text": "serializer chunk retry budget unclear"},
    ]}}
    store.write_checkpoint("S1", cp, project_dir="/p/A", writer=Writer.HUMAN)
    rc = cli.main(["resolve", "serializer chunk retry budget", "--by", "agent",
                   "--evidence", "quote"])
    assert rc == 1
    out = capsys.readouterr().out
    for item in cp["working_context"]["open_questions"]:
        assert item["id"] in out
    assert store.resolutions(project_dir="/p/A") == {}
    lines = (tmp_log_dir / "usage.log").read_text().splitlines()
    assert lines[0].split()[1] == "resolve:ambiguous"


# ---- #480 slice 4: briefing renders the pending agent-claim flavor ----


def test_brief_shows_agent_claim_annotation_unverified(
        tmp_checkpoint_dir, sample_checkpoint, capsys):
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    written = store.read_latest_body(project_dir="/repo/x",
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    item = written["working_context"]["open_questions"][0]
    quote = "the user merged PR #6 from the GitHub UI"
    rc = cli.main(["resolve", item["id"], "--by", "agent",
                   "--evidence", quote, "--project", "/repo/x"])
    assert rc == 0
    capsys.readouterr()  # discard the "claim recorded" output

    rc = cli.main(["brief", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    assert f'⚠ agent claims resolved — unverified: "{quote}"' in out
    assert f"confirm: daimon resolve {item['id']} --status resolved" in out
    assert f"reject: daimon reverify {item['id']}" in out


def test_brief_ordinary_item_unaffected_by_agent_claim_render(
        tmp_checkpoint_dir, sample_checkpoint, capsys):
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    written = store.read_latest_body(project_dir="/repo/x",
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    claimed = written["working_context"]["open_questions"][0]
    untouched = written["working_context"]["open_questions"][1]
    rc = cli.main(["resolve", claimed["id"], "--by", "agent",
                   "--evidence", "shipped it", "--project", "/repo/x"])
    assert rc == 0
    capsys.readouterr()

    rc = cli.main(["brief", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    lines = [ln for ln in out.splitlines() if untouched["text"] in ln]
    assert lines
    assert "agent claims resolved" not in lines[0]


def test_brief_agent_verified_item_shows_no_claim_annotation(
        tmp_checkpoint_dir, sample_checkpoint, capsys):
    # #480 slice 4, required property: a VERIFIED (withheld) item renders
    # nothing at all — no claim lines, and (since withhold drops it whole)
    # not even the item's own text.
    from daimon_briefing import capture, store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    written = store.read_latest_body(project_dir="/repo/x",
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    item = written["working_context"]["open_questions"][0]
    quote = "the user merged PR #6 from the GitHub UI"
    rc = cli.main(["resolve", item["id"], "--by", "agent",
                   "--evidence", quote, "--project", "/repo/x"])
    assert rc == 0
    n = capture._verify_agent_resolutions("/repo/x", [{"content": quote}])
    assert n == 1
    capsys.readouterr()

    rc = cli.main(["brief", "--project", "/repo/x"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "agent claims resolved" not in out
    assert item["text"] not in out


def test_agent_claim_stamp_never_persisted(tmp_checkpoint_dir, sample_checkpoint, capsys):
    # Mirrors test_transient_field_never_persisted (#14's own stamp-hygiene
    # test): the `_agent_claim` stamp lives ONLY on withhold's returned copy.
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    written = store.read_latest_body(project_dir="/repo/x",
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    item_id = written["working_context"]["open_questions"][0]["id"]
    rc = cli.main(["resolve", item_id, "--by", "agent",
                   "--evidence", "the deploy finished clean",
                   "--project", "/repo/x"])
    assert rc == 0
    capsys.readouterr()

    rc = cli.main(["brief", "--project", "/repo/x"])
    assert rc == 0
    capsys.readouterr()

    path = store.project_latest_path("/repo/x")
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert "_agent_claim" not in json.dumps(on_disk)


def test_loops_marks_pending_agent_claim(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    claimed_id = cp["working_context"]["open_questions"][0]["id"]
    other_id = cp["working_context"]["open_questions"][1]["id"]
    rc = cli.main(["resolve", claimed_id, "--by", "agent",
                   "--evidence", "shipped it"])
    assert rc == 0
    capsys.readouterr()

    rc = cli.main(["loops"])
    assert rc == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    claim_line = next(ln for ln in lines if claimed_id in ln)
    other_line = next(ln for ln in lines if other_id in ln)
    assert "(agent claim pending)" in claim_line
    assert "(agent claim pending)" not in other_line


# ---- #103: daimon reverify — evidence-gated reopen ----


def test_reverify_not_found_exits_1(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    _write_cp_with_ids(store)
    assert cli.main(["reverify", "no-such-id"]) == 1
    assert store.resolutions(project_dir="/p/A") == {}


def test_reverify_refuses_without_interactive_terminal(
        tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    _write_cp_with_ids(store)
    assert cli.main(["reverify", "no-such-id"]) == 1
    assert "interactive terminal" in capsys.readouterr().out


def test_reverify_human_path_records_observed_tty_source(
        tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    store.append_event(iid, "resolved", project_dir="/p/A", source="cli", writer=Writer.HUMAN)
    assert cli.main(["reverify", iid, "--evidence", "checked release page"]) == 0
    assert store.resolutions(project_dir="/p/A")[iid]["source"] == "cli-tty"


def test_reverify_refuses_without_evidence_when_no_anchor(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    store.append_event(iid, "resolved", project_dir="/p/A", source="cli", writer=Writer.HUMAN)
    assert cli.main(["reverify", iid]) == 1
    out = capsys.readouterr().out
    assert "without evidence" in out
    r = store.resolutions(project_dir="/p/A")
    assert store.is_resolved(r[iid])  # unchanged — still resolved, nothing appended


def test_reverify_with_evidence_reopens(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    store.append_event(iid, "resolved", project_dir="/p/A", source="cli", writer=Writer.HUMAN)
    assert cli.main(["reverify", iid, "--evidence", "checked release page"]) == 0
    r = store.resolutions(project_dir="/p/A")
    assert not store.is_resolved(r[iid])
    assert "checked release page" in r[iid]["note"]


def test_reverify_anchor_live_reopens_without_evidence(tmp_checkpoint_dir, tmp_path, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = {"working_context": {"open_questions": [
        {"text": "anchored claim about foo()", "trust": "inferred",
         "anchored_to": {"file": "foo.py", "symbol": "foo", "body_hash": "deadbeef"}},
    ]}}
    store.write_checkpoint("S1", cp, project_dir="/p/A", writer=Writer.HUMAN)
    iid = cp["working_context"]["open_questions"][0]["id"]
    store.append_event(iid, "resolved", project_dir="/p/A", source="cli", writer=Writer.HUMAN)
    monkeypatch.setattr(cli.anchor, "check", lambda a, p: "live")
    assert cli.main(["reverify", iid]) == 0
    r = store.resolutions(project_dir="/p/A")
    assert not store.is_resolved(r[iid])
    assert "anchor live" in r[iid]["note"]


def test_reverify_anchor_live_and_evidence_combined_note(tmp_checkpoint_dir, capsys, monkeypatch):
    # M4: when the anchor is live AND --evidence is supplied, the note
    # concatenates both — "reverified: anchor live; <evidence>".
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = {"working_context": {"open_questions": [
        {"text": "anchored claim about foo()", "trust": "inferred",
         "anchored_to": {"file": "foo.py", "symbol": "foo", "body_hash": "deadbeef"}},
    ]}}
    store.write_checkpoint("S1", cp, project_dir="/p/A", writer=Writer.HUMAN)
    iid = cp["working_context"]["open_questions"][0]["id"]
    store.append_event(iid, "resolved", project_dir="/p/A", source="cli", writer=Writer.HUMAN)
    monkeypatch.setattr(cli.anchor, "check", lambda a, p: "live")
    assert cli.main(["reverify", iid, "--evidence", "saw it work"]) == 0
    r = store.resolutions(project_dir="/p/A")
    assert not store.is_resolved(r[iid])
    assert r[iid]["note"] == "reverified: anchor live; saw it work"


def test_reverify_anchor_drifted_still_refused_without_evidence(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = {"working_context": {"open_questions": [
        {"text": "anchored claim about bar()", "trust": "inferred",
         "anchored_to": {"file": "bar.py", "symbol": "bar", "body_hash": "deadbeef"}},
    ]}}
    store.write_checkpoint("S1", cp, project_dir="/p/A", writer=Writer.HUMAN)
    iid = cp["working_context"]["open_questions"][0]["id"]
    store.append_event(iid, "resolved", project_dir="/p/A", source="cli", writer=Writer.HUMAN)
    monkeypatch.setattr(cli.anchor, "check", lambda a, p: "hard")
    assert cli.main(["reverify", iid]) == 1
    r = store.resolutions(project_dir="/p/A")
    assert store.is_resolved(r[iid])  # unchanged — still resolved, nothing appended


# ---- #111: candidate reject — evidence-free, silences re-detection ----


def test_reverify_rejects_candidate_without_evidence(tmp_checkpoint_dir, capsys, monkeypatch):
    # A supersede-candidate is an unconfirmed machine SUGGESTION, never a
    # withheld item — rejecting a guess needs no proof. reverify with no
    # --evidence must succeed and write a reopened (human) event.
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    store.append_event(iid, "supersede-candidate:o-9f3a2b",
                       source="serializer", project_dir="/p/A", writer=Writer.HUMAN)
    assert cli.main(["reverify", iid]) == 0
    r = store.resolutions(project_dir="/p/A")
    # latest event is now a human reopen — the item stays live (not resolved)
    # and is no longer a candidate.
    assert not store.is_resolved(r[iid])
    assert str(r[iid].get("source")) != "serializer"


def test_reverify_candidate_reject_silences_re_detection(tmp_checkpoint_dir, capsys, monkeypatch):
    # After an evidence-free reject, the human-speaks-once gate (#14) keeps
    # the machine silent forever — re-serialize offers nothing.
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    store.append_event(iid, "supersede-candidate:o-9f3a2b",
                       source="serializer", project_dir="/p/A", writer=Writer.HUMAN)
    assert cli.main(["reverify", iid]) == 0
    events = store.resolutions(project_dir="/p/A")
    pairs = [(iid, "o-9f3a2b", "release pipeline awaiting manual approval step")]
    assert cli._emit_supersede_candidates(pairs, events, "/p/A") == 0


def test_reverify_still_refuses_resolved_item_without_evidence(tmp_checkpoint_dir, capsys, monkeypatch):
    # Guard: the evidence-free path is candidate-only. A genuinely RESOLVED
    # item (not a machine candidate) still demands evidence — #103 semantics
    # are untouched.
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    store.append_event(iid, "resolved", project_dir="/p/A", source="cli", writer=Writer.HUMAN)
    assert cli.main(["reverify", iid]) == 1
    out = capsys.readouterr().out
    assert "without evidence" in out


# ---- daimon projects: cross-project bucket list (#243) ----


def _write_bucket(d, slug, session_id, created, branch=None, topic=None):
    bucket = d / slug
    bucket.mkdir(parents=True, exist_ok=True)
    cp = {"session_id": session_id, "project_slug": slug, "created": created}
    if branch:
        cp["git_branch"] = branch
    if topic:
        cp["working_context"] = {"active_topic": {"text": topic, "trust": "inferred"}}
    (bucket / "latest.json").write_text(json.dumps(cp))


def test_projects_lists_buckets_newest_first(tmp_checkpoint_dir, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    _write_bucket(tmp_checkpoint_dir, "-p-old", "S-old", "2026-07-01T00:00:00Z",
                  branch="main", topic="old work")
    _write_bucket(tmp_checkpoint_dir, "-p-new", "S-new", "2026-07-11T00:00:00Z",
                  branch="feat-x", topic="new work")
    assert cli.main(["projects"]) == 0
    out = capsys.readouterr().out
    assert out.index("-p-new") < out.index("-p-old")
    assert "feat-x" in out
    assert "new work" in out


def test_projects_marks_current_project(tmp_checkpoint_dir, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    from daimon_briefing import store
    slug = store.project_slug("/p/A")
    _write_bucket(tmp_checkpoint_dir, slug, "S-me", "2026-07-11T00:00:00Z")
    _write_bucket(tmp_checkpoint_dir, "-p-other", "S-o", "2026-07-10T00:00:00Z")
    assert cli.main(["projects"]) == 0
    out = capsys.readouterr().out
    me = next(ln for ln in out.splitlines() if slug in ln)
    other = next(ln for ln in out.splitlines() if "-p-other" in ln)
    assert "*" in me and "*" not in other


def test_projects_json_shape(tmp_checkpoint_dir, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    _write_bucket(tmp_checkpoint_dir, "-p-b", "S-1", "2026-07-11T00:00:00Z",
                  branch="main", topic="topic text")
    assert cli.main(["projects", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows == [{
        "slug": "-p-b", "name": None, "session_id": "S-1",
        "created": "2026-07-11T00:00:00Z",
        "git_branch": "main", "topic": "topic text", "current": False,
    }]


def test_projects_torn_bucket_listed_with_unknowns(tmp_checkpoint_dir, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    torn = tmp_checkpoint_dir / "-p-torn"
    torn.mkdir(parents=True)
    (torn / "latest.json").write_text("{not json")
    assert cli.main(["projects"]) == 0
    assert "-p-torn" in capsys.readouterr().out


def test_projects_empty_store_says_so(tmp_checkpoint_dir, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    assert cli.main(["projects"]) == 0
    assert "no project" in capsys.readouterr().out.lower()


# ---- daimon slug <path>: the checkpoint-bucket-name rule, standalone (#913) ----


def test_cli_slug_prints_project_slug_for_a_normal_path(capsys):
    from daimon_briefing import store

    path = "/tmp/a b.c_d"
    assert cli.main(["slug", path]) == 0
    out = capsys.readouterr().out
    assert out == store.project_slug(path) + "\n"


def test_cli_slug_keeps_underscore(capsys):
    assert cli.main(["slug", "/tmp/a_b"]) == 0
    assert capsys.readouterr().out == "-tmp-a_b\n"


def test_cli_slug_matches_the_documented_example(capsys):
    # #913: the worked example in website/docs/reference/cli/notes.md and its
    # Spanish mirror, pinned literally so drift there fails a test instead
    # of only failing store.project_slug's own oracle.
    assert cli.main(["slug", "/Users/x/my.proj"]) == 0
    assert capsys.readouterr().out == "-Users-x-my-proj\n"


def test_cli_slug_preserves_unicode(capsys):
    from daimon_briefing import store

    path = "/home/dev/ünïcode-プロジェクト"
    assert cli.main(["slug", path]) == 0
    out = capsys.readouterr().out
    assert out == store.project_slug(path) + "\n"


def test_cli_slug_empty_path_exits_2_with_no_stdout(capsys):
    rc = cli.main(["slug", ""])
    assert rc == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip() != ""


def test_cli_slug_whitespace_only_path_exits_2_with_no_stdout(capsys):
    rc = cli.main(["slug", "   "])
    assert rc == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip() != ""


# ---- #1417: the literal contract is said out loud when the input is a path
# that is not absolute and normalized. stdout and the exit code never change.

_SLUG_HINT_FRAGMENTS = ("taken literally", "daimon status --project", "identity")


@pytest.mark.parametrize("raw,slug", [
    (".", "-"),
    ("./", "--"),
    ("..", "--"),
    ("/a/b/.", "-a-b--"),
    ("/a/b/", "-a-b-"),
    ("/a//b", "-a--b"),
    ("a/b", "a-b"),
])
def test_cli_slug_warns_on_stderr_for_a_path_not_absolute_and_normalized(
        capsys, raw, slug):
    assert cli.main(["slug", raw]) == 0
    captured = capsys.readouterr()
    assert captured.out == slug + "\n"
    lines = captured.err.splitlines()
    assert len(lines) == 1
    assert all(f in lines[0] for f in _SLUG_HINT_FRAGMENTS)
    assert "\u2014" not in lines[0]


@pytest.mark.parametrize("raw,slug", [
    ("/a/b", "-a-b"),
    ("/", "-"),
    ("-Users-x", "-Users-x"),
    ("plainname", "plainname"),
])
def test_cli_slug_is_quiet_for_a_normalized_absolute_path_or_a_bare_slug(
        capsys, raw, slug):
    argv = ["slug", "--", raw] if raw.startswith("-") else ["slug", raw]
    assert cli.main(argv) == 0
    captured = capsys.readouterr()
    assert captured.out == slug + "\n"
    assert captured.err == ""


def test_cli_slug_help_says_literal_and_points_at_status(capsys):
    with pytest.raises(SystemExit):
        cli.main(["slug", "--help"])
    page = " ".join(capsys.readouterr().out.split())
    assert "Takes the input literally" in page
    assert "daimon status --project <path> --json" in page
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    top = " ".join(capsys.readouterr().out.split())
    assert "literally" in top[top.index(" slug "):][:300]


def test_cli_slug_is_idempotent(capsys):
    from daimon_briefing import store

    path = "/Users/x/my.proj"
    once = store.project_slug(path)
    # a slug of an absolute path starts with '-' — needs '--' same as any
    # other leading-dash positional (see test_cli_slug_leading_dash_path_...)
    assert cli.main(["slug", "--", once]) == 0
    twice = capsys.readouterr().out.strip()
    assert twice == store.project_slug(once)
    assert twice == once  # a slug re-slugged is unchanged: it's already \w or -


def test_cli_slug_matches_store_project_slug_across_samples(capsys):
    from daimon_briefing import store

    samples = (
        "/Users/dev/proj", "/tmp/a b/c.d", "/home/dev/ünïcode-プロジェクト",
        "rel/path", "----", "...",
    )
    for sample in samples:
        assert cli.main(["slug", "--", sample]) == 0
        out = capsys.readouterr().out
        assert out == store.project_slug(sample) + "\n", sample


def test_cli_slug_leading_dash_path_needs_double_dash(capsys):
    # argparse reads a bare leading-dash token as an unknown option; `--`
    # is the documented escape (main()'s pre-parse fusion only rewrites
    # `--slug`, not this command's positional).
    rc = cli.main(["slug", "--", "-Users-x"])
    assert rc == 0
    assert capsys.readouterr().out == "-Users-x\n"


def test_cli_slug_takes_no_slug_flag():
    # #913: adding --slug here would break
    # test_exactly_the_read_verbs_and_the_human_only_verbs_take_a_slug.
    import argparse

    parser = cli.build_parser()

    def _find(parser, name):
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                if name in action.choices:
                    return action.choices[name]
        return None

    p_slug = _find(parser, "slug")
    assert p_slug is not None
    assert not any("--slug" in a.option_strings for a in p_slug._actions)
    assert not any("--project" in a.option_strings for a in p_slug._actions)


def test_cli_slug_does_not_touch_config_or_ledger(capsys, monkeypatch, tmp_path):
    # spec: read-only, no store read, no config read, no ledger touch — a
    # checkpoint dir daimon never created must stay absent after this
    # command (config.checkpoint_dir() reads DAIMON_CHECKPOINT_DIR).
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "checkpoints"))
    assert cli.main(["slug", "/tmp/x"]) == 0
    capsys.readouterr()
    assert not (tmp_path / "checkpoints").exists()


# ---- recall --slug: bucket-identity scoping (#243) ----


def test_cli_recall_slug_scopes_by_bucket_identity(tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    from daimon_briefing import store

    proj_a = str((tmp_path / "proj-a").resolve())
    proj_b = str((tmp_path / "proj-b").resolve())
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    store.write_checkpoint("S-a", _recall_checkpoint("S-a", "marmot work in a"),
                           project_dir=proj_a, writer=Writer.HUMAN)
    store.write_checkpoint("S-b", _recall_checkpoint("S-b", "marmot work in b"),
                           project_dir=proj_b, writer=Writer.HUMAN)

    # run from proj_a's scope, target proj_b by slug — no path involved
    monkeypatch.setenv("DAIMON_PROJECT_DIR", proj_a)
    rc = cli.main(["recall", "marmot", "--slug", store.project_slug(proj_b)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "marmot work in b" in out
    assert "marmot work in a" not in out


def test_cli_recall_slug_conflicts_with_project(tmp_checkpoint_dir, capsys, tmp_path):
    rc = cli.main(["recall", "x", "--slug", "-p-b", "--project", str(tmp_path)])
    assert rc == 2
    assert "--slug" in capsys.readouterr().err


def test_cli_recall_slug_conflicts_with_all_projects(tmp_checkpoint_dir, capsys):
    rc = cli.main(["recall", "x", "--slug", "-p-b", "--all-projects"])
    assert rc == 2
    assert "--slug" in capsys.readouterr().err


# ---- brief --slug: deliberate cross-project briefing (#243) ----


def test_cli_brief_slug_renders_target_bucket(tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    from daimon_briefing import store

    other = json.loads(json.dumps(sample_checkpoint))
    other["session_id"] = "S-other"
    other["working_context"]["open_questions"][0]["text"] = "PR #99 state — project B loop"
    store.write_checkpoint("S-other", other, project_dir="/p/B", writer=Writer.HUMAN)

    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    slug = store.project_slug("/p/B")
    rc = cli.main(["brief", "--slug", slug])
    assert rc == 0
    out = capsys.readouterr().out
    assert "PR #99" in out
    # provenance header: a cross-project briefing must name its origin
    assert slug in out


def test_cli_brief_slug_missing_bucket_never_falls_back(tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    from daimon_briefing import store

    # a global pointer exists — an implicit fallback would leak it
    store.write_checkpoint("S-global", sample_checkpoint, writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["brief", "--slug", "-p-nonexistent"])
    assert rc == 1
    out = capsys.readouterr().out
    assert "daimon projects" in out
    assert "PR #6" not in out  # sample_checkpoint body must not render


def test_cli_brief_slug_conflicts_with_project(tmp_checkpoint_dir, capsys, tmp_path):
    rc = cli.main(["brief", "--slug", "-p-b", "--project", str(tmp_path)])
    assert rc == 2
    assert "--slug" in capsys.readouterr().err


def test_cli_brief_slug_conflicts_with_team(tmp_checkpoint_dir, capsys):
    rc = cli.main(["brief", "--slug", "-p-b", "--team"])
    assert rc == 2
    assert "--slug" in capsys.readouterr().err


def test_cli_brief_slug_withholds_resolved_items(tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    # the events ledger is slug-routed, so lifecycle folding must survive the
    # path-less read
    from daimon_briefing import store

    cp = json.loads(json.dumps(sample_checkpoint))
    cp["session_id"] = "S-b"
    store.write_checkpoint("S-b", cp, project_dir="/p/B", writer=Writer.HUMAN)
    written = store.read_latest_body(project_dir="/p/B", route=store.Route.OWN,
                                     admit=store.Admit.ANY)
    iid = written["working_context"]["open_questions"][0]["id"]
    q_text = written["working_context"]["open_questions"][0]["text"]
    store.append_event(iid, "resolved", project_dir="/p/B", source="cli", writer=Writer.HUMAN)

    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    rc = cli.main(["brief", "--slug", store.project_slug("/p/B")])
    assert rc == 0
    out = capsys.readouterr().out
    assert q_text not in out
    assert "withheld" in out


def test_projects_truncates_long_topic(tmp_checkpoint_dir, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    long_topic = "x" * 200
    _write_bucket(tmp_checkpoint_dir, "-p-long", "S-1", "2026-07-11T00:00:00Z",
                  topic=long_topic)
    assert cli.main(["projects"]) == 0
    out = capsys.readouterr().out
    assert "…" in out
    assert long_topic not in out


def test_main_defaults_to_sys_argv(tmp_checkpoint_dir, capsys, monkeypatch):
    # the --slug pre-parse fuse reads sys.argv when main() gets no argv —
    # the installed console_script path
    monkeypatch.setattr(sys, "argv", ["daimon", "projects"])
    assert cli.main() == 0
    assert "no project" in capsys.readouterr().out.lower()


# ---- #246: eager index warm at write time ----


def _count_warm(monkeypatch):
    from daimon_briefing import recall
    calls = []
    monkeypatch.setattr(recall, "warm", lambda: calls.append(1))
    return calls


def test_serialize_warms_index_after_write(tmp_checkpoint_dir, fake_chat_factory, capsys, monkeypatch):
    chat = fake_chat_factory(_valid_json())
    monkeypatch.setattr(cli, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    calls = _count_warm(monkeypatch)
    assert cli.main(["serialize", str(FIXTURES / "sample_transcript.md")]) == 0
    assert calls == [1]
    # the byte-identical result contract is untouched
    assert "wrote checkpoint:" in capsys.readouterr().out


def test_write_checkpoint_cmd_warms_index(tmp_checkpoint_dir, capsys, monkeypatch):
    calls = _count_warm(monkeypatch)
    _stdin(monkeypatch, _valid_json("S-wc"))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    assert cli.main(["write-checkpoint", "--project", "/p/A"]) == 0
    assert calls == [1]


def test_anchor_attach_warms_index(tmp_checkpoint_dir, tmp_path, capsys, monkeypatch):
    from daimon_briefing import store
    src = tmp_path / "mod.py"
    src.write_text("def fn():\n    return 1\n")
    cp = {"session_id": "S-anchor", "working_context": {"open_questions": [
        {"text": "anchor target item", "trust": "inferred"}]}}
    store.write_checkpoint("S-anchor", cp, project_dir=str(tmp_path), writer=Writer.HUMAN)
    calls = _count_warm(monkeypatch)
    rc = cli.main(["anchor", "mod.py", "fn", "--project", str(tmp_path),
                   "--attach", "anchor target"])
    assert rc == 0
    assert calls == [1]


def test_team_sync_warms_index(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import teamsync
    monkeypatch.setattr(teamsync, "sync", lambda: [])
    calls = _count_warm(monkeypatch)
    assert cli.main(["team", "sync"]) == 0
    assert calls == [1]


# ---- #259: zero-match scoped recall reports WHERE matches exist (counts only) ----


def test_recall_zero_match_teases_other_projects(tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    from daimon_briefing import store

    proj_a = str((tmp_path / "proj-a").resolve())
    proj_b = str((tmp_path / "proj-b").resolve())
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    store.write_checkpoint("S-b1", _recall_checkpoint("S-b1", "homeauto wiring notes"),
                           project_dir=proj_b, writer=Writer.HUMAN)

    rc = cli.main(["recall", "homeauto", "--project", proj_a])
    assert rc == 0
    out = capsys.readouterr().out
    assert "no matches in this project" in out
    assert store.project_slug(proj_b) in out
    assert "(1)" in out
    assert "--all-projects" in out
    # counts only — the foreign item's content must NOT appear
    assert "homeauto wiring notes" not in out


def test_recall_zero_match_everywhere_stays_plain_no_matches(tmp_checkpoint_dir, capsys, tmp_path):
    proj = str((tmp_path / "proj").resolve())
    rc = cli.main(["recall", "nonexistentword", "--project", proj])
    assert rc == 0
    out = capsys.readouterr().out
    assert out.strip() == "no matches"


def test_recall_zero_match_json_contract_untouched(tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    from daimon_briefing import store

    proj_a = str((tmp_path / "proj-a").resolve())
    proj_b = str((tmp_path / "proj-b").resolve())
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    store.write_checkpoint("S-b2", _recall_checkpoint("S-b2", "homeauto wiring notes"),
                           project_dir=proj_b, writer=Writer.HUMAN)
    rc = cli.main(["recall", "homeauto", "--project", proj_a, "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out) == []


def test_recall_zero_match_no_tease_under_explicit_scope(tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    # --all-projects already searched everything; --slug was an explicit
    # target — neither gets a second-guess teaser
    from daimon_briefing import store

    proj_b = str((tmp_path / "proj-b").resolve())
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    store.write_checkpoint("S-b3", _recall_checkpoint("S-b3", "homeauto wiring notes"),
                           project_dir=proj_b, writer=Writer.HUMAN)
    rc = cli.main(["recall", "zebrafish", "--all-projects"])
    assert rc == 0
    assert capsys.readouterr().out.strip() == "no matches"
    rc = cli.main(["recall", "homeauto", "--slug", "-p-empty"])
    assert rc == 0
    assert capsys.readouterr().out.strip() == "no matches"


def test_recall_zero_match_teaser_fails_open_on_recall_error(tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    # the widening probe is best-effort: if the unscoped rerun dies (e.g.
    # FTS5 vanished between calls), the plain no-matches line still prints
    from daimon_briefing import recall as recall_mod

    real_query = recall_mod.query

    def flaky(text, project_dir=None, all_projects=False, limit=20, slug=None):
        if all_projects:
            raise recall_mod.RecallError("no FTS5")
        return real_query(text, project_dir=project_dir,
                          all_projects=all_projects, limit=limit, slug=slug)

    monkeypatch.setattr(cli.recall, "query", flaky)
    proj = str((tmp_path / "proj").resolve())
    rc = cli.main(["recall", "nonexistentword", "--project", proj])
    assert rc == 0
    assert capsys.readouterr().out.strip() == "no matches"


# ---- #321: daimon forget — removal with tombstone event ----


def test_forget_removes_item_from_live_checkpoint(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    assert cli.main(["forget", iid, "--reason", "user request"]) == 0
    after = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN,
                                   admit=store.Admit.ANY)
    ids = [i.get("id") for i in after["working_context"]["open_questions"]]
    assert iid not in ids


def test_forget_event_carries_hash_never_text(tmp_checkpoint_dir, capsys, monkeypatch):
    import hashlib
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    item = cp["working_context"]["open_questions"][0]
    iid, text = item["id"], item["text"]
    assert cli.main(["forget", iid]) == 0
    evt = store.resolutions(project_dir="/p/A")[iid]
    assert evt["status"].startswith("forgotten:")
    assert hashlib.sha256(text.encode()).hexdigest()[:12] in evt["status"]
    assert store.is_resolved(evt)  # rides withhold/carry suppression for free
    raw = (tmp_checkpoint_dir / store.project_slug("/p/A") / "events.jsonl").read_text()
    assert text not in raw  # removal means the content leaves the audit trail too


def test_forget_ambiguous_refuses_without_write(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    _write_cp_with_ids(store)
    assert cli.main(["forget", "the"]) == 1
    assert store.resolutions(project_dir="/p/A") == {}
    before = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN,
                                    admit=store.Admit.ANY)
    assert len(before["working_context"]["open_questions"]) >= 1


def test_forget_dry_run_writes_nothing(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    n_before = len(store.read_latest_body(project_dir="/p/A", route=store.Route.OWN,
                                          admit=store.Admit.ANY)
                   ["working_context"]["open_questions"])
    assert cli.main(["forget", iid, "--dry-run"]) == 0
    assert store.resolutions(project_dir="/p/A") == {}
    after = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN,
                                   admit=store.Admit.ANY)
    assert len(after["working_context"]["open_questions"]) == n_before


def test_forget_without_checkpoint_exits_1(tmp_checkpoint_dir, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/EMPTY")
    assert cli.main(["forget", "anything"]) == 1
    assert "nothing to forget" in capsys.readouterr().out


def test_forget_no_match_records_usage_and_exits_1(tmp_checkpoint_dir, tmp_log_dir,
                                                   capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    _write_cp_with_ids(store)
    assert cli.main(["forget", "zebra quantum harpsichord"]) == 1
    assert store.resolutions(project_dir="/p/A") == {}


def test_forget_missing_session_id_refuses_rewrite(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = {"working_context": {"open_questions": [
        {"text": "orphan item without a session id", "trust": "inferred"}]}}
    store.write_checkpoint("S1", cp, project_dir="/p/A", writer=Writer.HUMAN)
    # simulate a torn/legacy pointer whose session_id never landed
    slug = store.project_slug("/p/A")
    import json as _json
    p = tmp_checkpoint_dir / slug / "latest.json"
    blob = _json.loads(p.read_text())
    blob.pop("session_id", None)
    p.write_text(_json.dumps(blob))
    iid = blob["working_context"]["open_questions"][0]["id"]
    assert cli.main(["forget", iid]) == 1
    assert "cannot rewrite" in capsys.readouterr().out


def test_forget_event_write_failure_exits_1(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    monkeypatch.setattr(store, "append_events", lambda *a, **k: False)
    assert cli.main(["forget", iid]) == 1
    assert "not written" in capsys.readouterr().out


def test_forget_by_unique_fuzzy_query(tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]
    assert cli.main(["forget", "release pipeline manual approval",
                     "--reason", "example"]) == 0
    after = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN,
                                   admit=store.Admit.ANY)
    ids = [i.get("id") for i in after["working_context"]["open_questions"]]
    assert iid not in ids
    assert store.resolutions(project_dir="/p/A")[iid]["status"].startswith("forgotten:")


def test_forget_purges_chunk_cache(tmp_checkpoint_dir, capsys, monkeypatch):
    """#422: the serializer chunk cache holds PRE-redaction extraction output
    keyed by chunk TEXT — a forgotten value cannot be located selectively, so
    forget purges the cache WHOLESALE and reports the count honestly."""
    from daimon_briefing import llm, serializer, store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    item = cp["working_context"]["open_questions"][0]
    llm.reset_fallback()  # _save_chunk_cache refuses after a fallback fired
    serializer._save_chunk_cache(
        serializer._chunk_cache_key("chunk quoting: " + item["text"]),
        {"working_context": {"open_questions": [
            {"text": item["text"], "trust": "inferred"}]}})
    cache_dir = serializer._chunk_cache_dir()
    assert list(cache_dir.glob("*.json"))  # seeded (control precondition)
    assert cli.main(["forget", item["id"]]) == 0
    assert cache_dir.is_dir()              # dir kept — entries gone
    assert list(cache_dir.glob("*.json")) == []
    out = capsys.readouterr().out
    assert "forgot" in out
    assert "purged 1 cached chunk" in out  # honest reporting, success path


def test_forget_cache_purge_failure_is_unreached_and_still_scrubs(
        tmp_checkpoint_dir, capsys, monkeypatch):
    """#422: the purge is never-fatal — deletion of belief state is the
    primary contract — but a failed purge is reported, never silent."""
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    cp = _write_cp_with_ids(store)
    iid = cp["working_context"]["open_questions"][0]["id"]

    def boom():
        raise RuntimeError("cache dir on fire")

    monkeypatch.setattr(cli.serializer, "purge_chunk_cache", boom)
    # the scrub still lands; the failed purge is unreached (exit 4)
    assert cli.main(["forget", iid]) == 4
    after = store.read_latest_body(project_dir="/p/A", route=store.Route.OWN,
                                   admit=store.Admit.ANY)
    assert iid not in [i.get("id")
                       for i in after["working_context"]["open_questions"]]
    out = capsys.readouterr().out
    assert "forgot" in out
    assert "unreached: chunk cache could not be reached (RuntimeError)" in out
    assert "cache dir on fire" not in out


# --- #376 rejection ledger in stats ----------------------------------------

def test_stats_verification_reports_counts(tmp_path, monkeypatch):
    """`daimon stats` answers 'has verification ever caught anything here'."""
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path))
    proj = "/repo/stats-ledger"
    store.append_verification("i1", "quote", "quote-not-in-transcript",
                              project_dir=proj)
    store.append_verification("i2", "outcome", "no-signal-cited",
                              project_dir=proj)
    out = cli._stats_verification(proj)
    assert out == {"total": 2, "by_check": {"quote": 1, "outcome": 1}}


def test_stats_verification_empty_when_nothing_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path))
    assert cli._stats_verification("/repo/nothing") == {"total": 0, "by_check": {}}


def test_serialize_survives_a_broken_ledger_emit(tmp_checkpoint_dir, fake_chat_factory,
                                                 monkeypatch):
    """#376 fail-open, end to end: the rejection ledger is advisory, so a
    raising emit must still leave a written checkpoint and rc 0. Without this
    the 'never costs a capture' contract is only a docstring."""
    from daimon_briefing import serializer, store

    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json()))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")

    def boom(_checkpoint):
        raise RuntimeError("ledger derivation exploded")

    monkeypatch.setattr(serializer, "verification_rejections", boom)

    rc = cli.main(["serialize", str(FIXTURES / "sample_transcript.md")])
    assert rc == 0
    assert store.read_checkpoint("sample_transcript") is not None


# ---- #342: heartbeat liveness — slow-but-alive serializes are not hung ----
#
# Field reading: a completed serialize at 1732s = 96% of the 1800s ceiling.
# Wall-clock alone would soon declare a slow-but-alive serialize hung, and
# heal would fork a retry while the original still runs. Liveness = a
# per-session heartbeat the serialize child touches; "hung" means no
# heartbeat for the ceiling window, not total duration > ceiling.


def test_heartbeat_touch_age_roundtrip(tmp_log_dir):
    from daimon_briefing import ledger
    ledger.touch_heartbeat("S-hb")
    age = ledger.heartbeat_age("S-hb")
    assert age is not None and 0 <= age < 30
    assert ledger.heartbeat_age("S-none") is None


def test_heartbeat_touch_reaps_ancient_files(tmp_log_dir):
    from daimon_briefing import ledger
    ledger.touch_heartbeat("S-old")
    old = tmp_log_dir / "heartbeats" / "S-old"
    ancient = time.time() - 8 * 86400
    os.utime(old, (ancient, ancient))
    ledger.touch_heartbeat("S-new")
    assert not old.exists()
    assert (tmp_log_dir / "heartbeats" / "S-new").exists()


def test_outstanding_hung_age_spawn_with_fresh_heartbeat_is_alive():
    rows = {"X": _led(result_kind=None, result_line=None, spawn_age=2000)}
    out = cli._outstanding_failures(
        rows, 0.0, lambda sid: False, 1800, lambda p: True,
        heartbeat_age=lambda sid: 60)
    assert out == []


def test_outstanding_hung_age_spawn_with_stale_heartbeat_stays_hung():
    rows = {"X": _led(result_kind=None, result_line=None, spawn_age=4000)}
    out = cli._outstanding_failures(
        rows, 0.0, lambda sid: False, 1800, lambda p: True,
        heartbeat_age=lambda sid: 3600)
    assert len(out) == 1
    assert out[0]["kind"] == "hung"


def test_outstanding_hung_age_spawn_without_heartbeat_keeps_legacy_behavior():
    rows = {"X": _led(result_kind=None, result_line=None, spawn_age=2000)}
    out = cli._outstanding_failures(
        rows, 0.0, lambda sid: False, 1800, lambda p: True,
        heartbeat_age=lambda sid: None)
    assert len(out) == 1
    assert out[0]["kind"] == "hung"


def test_outstanding_error_rows_never_consult_heartbeat():
    # A result line ends the question — a heartbeat must not resurrect a
    # session that already reported an error.
    rows = {"X": _led()}
    out = cli._outstanding_failures(
        rows, 0.0, lambda sid: False, 1800, lambda p: True,
        heartbeat_age=lambda sid: 1)
    assert len(out) == 1
    assert out[0]["kind"] == "error"


def test_compute_outstanding_reads_real_heartbeat(tmp_log_dir,
                                                  tmp_checkpoint_dir):
    from daimon_briefing import ledger
    stamp = (datetime.now(timezone.utc) - timedelta(seconds=3600)).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    tmp_log_dir.parent.mkdir(parents=True, exist_ok=True)
    transcript = tmp_log_dir.parent / "HB1.jsonl"
    transcript.write_text("{}\n")
    text = (f"{stamp} session-end: spawned serialize for HB1 "
            f"(reason: exit, project: /p/A) (transcript: {transcript})\n")
    # No heartbeat: the old-age spawn classifies hung (legacy).
    assert len(cli._compute_outstanding(text, time.time())) == 1
    # Fresh heartbeat: alive — vanishes from outstanding, heal stays away.
    ledger.touch_heartbeat("HB1")
    assert cli._compute_outstanding(text, time.time()) == []


def test_heartbeat_touch_never_raises(monkeypatch, tmp_log_dir):
    from daimon_briefing import ledger
    # Reap hits an ancient entry it cannot unlink (a directory): skip it,
    # keep stamping.
    stubborn = tmp_log_dir / "heartbeats" / "S-dir"
    stubborn.mkdir(parents=True)
    ancient = time.time() - 8 * 86400
    os.utime(stubborn, (ancient, ancient))
    ledger.touch_heartbeat("S-ok")
    assert (tmp_log_dir / "heartbeats" / "S-ok").exists()
    assert stubborn.exists()
    # Log-dir resolution failing entirely must not break the serialize
    # doing the touching (best-effort contract).
    def _boom():
        raise OSError("boom")
    monkeypatch.setattr(ledger.config, "log_dir", _boom)
    ledger.touch_heartbeat("S-ok")
    assert ledger.heartbeat_age("S-ok") is None


# ---- #368: configure --init wizard — guided env + team setup ----
#
# The two highest-friction onboarding moments (backend setup, team setup)
# had no guided path: env hand-edited from a 20-knob reference page, team
# spread across env vars and a separate CLI command.


def _wizard_env(monkeypatch, tmp_path, tty):
    env_file = tmp_path / "env"
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    _clear_llm_env(monkeypatch)
    _set_claude(monkeypatch, False)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: tty)
    return env_file


def test_configure_init_noninteractive_flags(monkeypatch, tmp_path, capsys):
    from daimon_briefing import config, teamsync
    _wizard_env(monkeypatch, tmp_path, tty=False)
    inits = []
    monkeypatch.setattr(teamsync, "init",
                        lambda url, project_dir=None: inits.append(url) or tmp_path)
    rc = cli.main(["configure", "--init", "--backend", "claude-cli",
                   "--timeout", "600", "--author", "kb",
                   "--team-remote", "git@example.com:t.git"])
    assert rc == 0
    values = config._file_values()
    assert values["DAIMON_LLM_BACKEND"] == "claude-cli"
    assert values["DAIMON_TIMEOUT"] == "600"
    assert values["DAIMON_TEAM"] == "1"
    assert values["DAIMON_AUTHOR"] == "kb"
    assert inits == ["git@example.com:t.git"]


def test_configure_init_interactive_full_walk(monkeypatch, tmp_path, capsys):
    from daimon_briefing import config, teamsync
    _wizard_env(monkeypatch, tmp_path, tty=True)
    inits = []
    monkeypatch.setattr(teamsync, "init",
                        lambda url, project_dir=None: inits.append(url) or tmp_path)
    answers = iter([
        "litellm", "", "M",          # backend, base_url(blank), model
        "600",                        # timeout
        "n",                          # skip the probe
        "y", "kb", "git@example.com:t.git",  # team walk
    ])
    monkeypatch.setattr(cli, "_prompt", lambda q: next(answers))
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": "K")
    rc = cli.main(["configure", "--init"])
    assert rc == 0
    values = config._file_values()
    assert values["DAIMON_LLM_MODEL"] == "M"
    assert values["DAIMON_TIMEOUT"] == "600"
    assert values["DAIMON_TEAM"] == "1"
    assert values["DAIMON_AUTHOR"] == "kb"
    assert inits == ["git@example.com:t.git"]
    # ends with the same health verdict `daimon status` prints
    assert "identity:" in capsys.readouterr().out.lower()


def test_configure_init_interactive_declines_team(monkeypatch, tmp_path, capsys):
    from daimon_briefing import config
    _wizard_env(monkeypatch, tmp_path, tty=True)
    answers = iter(["claude-cli", "", "n", "n"])  # backend, timeout blank, no probe, no team
    monkeypatch.setattr(cli, "_prompt", lambda q: next(answers))
    rc = cli.main(["configure", "--init"])
    assert rc == 0
    values = config._file_values()
    assert values["DAIMON_LLM_BACKEND"] == "claude-cli"
    assert "DAIMON_TEAM" not in values
    assert "DAIMON_TIMEOUT" not in values  # blank answer -> default stays implicit


def test_configure_init_ignores_non_numeric_timeout(monkeypatch, tmp_path, capsys):
    from daimon_briefing import config
    _wizard_env(monkeypatch, tmp_path, tty=True)
    answers = iter(["claude-cli", "soon", "n", "n"])
    monkeypatch.setattr(cli, "_prompt", lambda q: next(answers))
    assert cli.main(["configure", "--init"]) == 0
    assert "DAIMON_TIMEOUT" not in config._file_values()


def test_configure_init_probe_accept_runs_backend_test(monkeypatch, tmp_path, capsys):
    from daimon_briefing import llm
    _wizard_env(monkeypatch, tmp_path, tty=True)
    calls = []
    monkeypatch.setattr(llm, "chat",
                        lambda msgs, **kw: calls.append(1) or '{"ok": true}')
    answers = iter(["claude-cli", "", "", "n"])  # blank probe answer = default yes
    monkeypatch.setattr(cli, "_prompt", lambda q: next(answers))
    assert cli.main(["configure", "--init"]) == 0
    assert calls  # the probe actually ran through llm.chat
    assert "backend test: ok" in capsys.readouterr().out


def test_configure_init_team_init_failure_returns_error(monkeypatch, tmp_path, capsys):
    from daimon_briefing import teamsync
    _wizard_env(monkeypatch, tmp_path, tty=False)
    def _boom(url, project_dir=None):
        raise teamsync.TeamError("remote unreachable")
    monkeypatch.setattr(teamsync, "init", _boom)
    rc = cli.main(["configure", "--init", "--backend", "claude-cli",
                   "--team-remote", "git@example.com:t.git"])
    assert rc == 1
    assert "remote unreachable" in capsys.readouterr().err


def test_configure_init_refuses_sub_floor_timeout(monkeypatch, tmp_path, capsys):
    # Scar fence: DAIMON_TIMEOUT is a TOTAL budget; real serialize/merge
    # calls run 80-250s each — the wizard must never write a sub-420 value.
    from daimon_briefing import config
    _wizard_env(monkeypatch, tmp_path, tty=False)
    rc = cli.main(["configure", "--init", "--backend", "claude-cli",
                   "--timeout", "120"])
    assert rc == 0
    assert "DAIMON_TIMEOUT" not in config._file_values()
    assert "420s floor" in capsys.readouterr().out


def test_configure_init_noninteractive_without_flags_guides(monkeypatch,
                                                            tmp_path, capsys):
    env_file = _wizard_env(monkeypatch, tmp_path, tty=False)
    assert cli.main(["configure", "--init"]) == 0
    assert "--init needs a terminal" in capsys.readouterr().out
    assert not env_file.exists()


# ---- #387: team status shows where the current project routes ----


def test_team_status_shows_project_routing(monkeypatch, capsys,
                                           tmp_checkpoint_dir):
    from daimon_briefing import store, teamsync
    monkeypatch.setattr(teamsync, "git_available", lambda: True)
    monkeypatch.setattr(teamsync, "team_status", lambda: [
        {"slug": "team-a", "branch": "main", "freshness": "fresh",
         "unpushed": 0, "pending": 0, "authors": [], "config_warning": None,
         "scope": ["github.com/org/alpha"]}])
    monkeypatch.setattr(store, "_team_write_slugs", lambda project: ["team-a"])
    assert cli.main(["team", "status"]) == 0
    assert "this project writes to: team-a" in capsys.readouterr().out


def test_team_status_routing_names_local_degrade(monkeypatch, capsys,
                                                 tmp_checkpoint_dir):
    # The #387 trap made visible: when no sidecar grants membership, status
    # says so instead of letting checkpoints quietly stay local.
    from daimon_briefing import store, teamsync
    monkeypatch.setattr(teamsync, "git_available", lambda: True)
    monkeypatch.setattr(teamsync, "team_status", lambda: [
        {"slug": "team-a", "branch": "main", "freshness": "fresh",
         "unpushed": 0, "pending": 0, "authors": [], "config_warning": None,
         "scope": []}])
    monkeypatch.setattr(store, "_team_write_slugs", lambda project: ["local"])
    assert cli.main(["team", "status"]) == 0
    out = capsys.readouterr().out
    assert "this project writes to: local" in out
    assert "no remote grants it membership" in out


# ---- #383: preflight must not kill the no-key rescue on explicit litellm ----
#
# Field numbers: no-API-key was 28% of all capture errors on one install,
# attempting ZERO rescues — preflight exited before llm.chat's fallback
# machinery could run, even with fallback enabled and a working command CLI
# on PATH.


def test_preflight_passes_litellm_no_key_when_rescue_resolves(monkeypatch):
    from daimon_briefing import llm
    _clear_llm_env_52(monkeypatch)
    _every_program_on_path(monkeypatch)  # the binary is declared, not the host's
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    monkeypatch.setenv("DAIMON_LLM_FALLBACK", "1")
    monkeypatch.setattr(llm, "_resolve_command",
                        lambda: ("claude -p", "text", "stdin"))
    assert cli._preflight_error(Path("/t/x.md")) is None


def test_preflight_passes_litellm_no_model_when_rescue_resolves(monkeypatch):
    from daimon_briefing import llm
    _clear_llm_env_52(monkeypatch)
    _every_program_on_path(monkeypatch)  # the binary is declared, not the host's
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    monkeypatch.setenv("DAIMON_LLM_API_KEY", "sk-x")  # key but no model
    monkeypatch.setenv("DAIMON_LLM_FALLBACK", "1")
    monkeypatch.setattr(llm, "_resolve_command",
                        lambda: ("claude -p", "text", "stdin"))
    assert cli._preflight_error(Path("/t/x.md")) is None


def test_preflight_still_fails_litellm_no_key_when_fallback_disabled(monkeypatch):
    # User opted out of the rescue: the helpful early error stays.
    from daimon_briefing import llm
    _clear_llm_env_52(monkeypatch)
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    monkeypatch.setenv("DAIMON_LLM_FALLBACK", "0")
    monkeypatch.setattr(llm, "_resolve_command",
                        lambda: ("claude -p", "text", "stdin"))
    err = cli._preflight_error(Path("/t/x.md"))
    assert err is not None and "DAIMON_LLM_API_KEY" in err


def test_preflight_still_fails_litellm_no_key_when_nothing_resolves(monkeypatch):
    # No rescue backend on the box: the early named error is strictly better
    # than an LLM-call failure minutes later.
    from daimon_briefing import llm
    _clear_llm_env_52(monkeypatch)
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    monkeypatch.setenv("DAIMON_LLM_FALLBACK", "1")
    monkeypatch.setattr(llm, "_resolve_command", lambda: None)
    err = cli._preflight_error(Path("/t/x.md"))
    assert err is not None and "DAIMON_LLM_API_KEY" in err


# ---- #491: age_gate_blocks is a CROSS-BOUNDARY contract ----
# The replay harness imports this predicate instead of hand-copying the gate
# (the copy silently kept the old policy through #491). That makes its
# semantics an API: a change here alters what every future experiment
# measures while the plugin suite stays green. Pinned directly, not only
# through the injection path — which cannot reach the term_hits guard at all,
# since recall.suggest sets term_hits on every row it returns.

_GATE_NOW = 1_800_000_000.0


def _row(**kw):
    row = {"first_seen": _iso_days_ago(30, now=_GATE_NOW), "term_hits": 1,
           "kind": "question"}
    row.update(kw)
    return row


def test_age_gate_blocks_a_stale_weak_row():
    assert cli.age_gate_blocks(_row(), _GATE_NOW) is True


def test_age_gate_passes_a_stale_row_with_enough_hits():
    assert cli.age_gate_blocks(
        _row(term_hits=cli._STALE_MIN_HITS), _GATE_NOW) is False


def test_age_gate_passes_anything_inside_the_age_window():
    assert cli.age_gate_blocks(
        _row(first_seen=_iso_days_ago(1, now=_GATE_NOW)), _GATE_NOW) is False


def test_age_gate_no_longer_exempts_a_pin_already_on_disk():
    # #1458: the auto-pin backstop is gone and so is the exemption it fed.
    # A `pinned: true` item still sitting in an old checkpoint is plain data:
    # it is gated like any other stale, weak row.
    assert cli.age_gate_blocks(_row(pinned=True), _GATE_NOW) is True


def test_age_gate_no_longer_exempts_an_unresolved_question():
    # The #491 flip, asserted on the predicate itself: kind and superseded_by
    # are not read at all any more.
    assert cli.age_gate_blocks(_row(kind="question"), _GATE_NOW) is True
    assert cli.age_gate_blocks(
        _row(kind="question", superseded_by=""), _GATE_NOW) is True
    assert cli.age_gate_blocks(
        _row(kind="decision"), _GATE_NOW) is True


@pytest.mark.parametrize("hits", [None, "3", 3.0, True, [], {}])
def test_age_gate_fails_open_when_term_hits_is_not_an_int(hits):
    # Unreachable through suggest(), which always sets an int — so this guard
    # exists only for callers that do not, and only a direct test covers it.
    # Absent match-strength evidence is not evidence of weakness: never gate.
    # `True` is included deliberately: bool is an int subclass, and gating on
    # it would compare True < 3 and silence the row.
    assert cli.age_gate_blocks(_row(term_hits=hits), _GATE_NOW) is (
        hits is True)


@pytest.mark.parametrize("stamp", [None, "", "not-a-date", "2026-13-45",
                                   "20260101", 17])
def test_age_gate_fails_open_on_an_unusable_stamp(stamp):
    # Same fail-open direction as unknown hits (#450): a missing or malformed
    # first_seen is not evidence of staleness.
    assert cli.age_gate_blocks(_row(first_seen=stamp), _GATE_NOW) is False


def test_age_gate_fails_open_on_a_future_stamp():
    future = _iso_days_ago(-30, now=_GATE_NOW)
    assert cli.age_gate_blocks(_row(first_seen=future), _GATE_NOW) is False


def test_age_gate_on_an_empty_row_never_silences():
    assert cli.age_gate_blocks({}, _GATE_NOW) is False


def test_age_gate_accepts_a_precomputed_age_and_agrees_with_itself():
    # The caller hoists the age so the gate and the #452 stats bucket cannot
    # read different clocks. Passing it must not change the verdict, and None
    # must stay MEANINGFUL (unknown age -> never gate), which is why the
    # sentinel is not None.
    for row in (_row(), _row(term_hits=9), _row(pinned=True),
                _row(first_seen="garbage"), {}):
        computed = cli._row_age_days(row, _GATE_NOW)
        assert cli.age_gate_blocks(row, _GATE_NOW) == \
            cli.age_gate_blocks(row, _GATE_NOW, age_days=computed)
    # an explicit None age is "unknown", not "compute it for me"
    assert cli.age_gate_blocks(_row(), _GATE_NOW, age_days=None) is False


# ---- #500: origin cooldown is a BUDGET, not a session-wide ban ----
# Injecting one row used to ban its entire origin session for the rest of the
# host session, so a gate decision about ONE row silently cost every other row
# that session could supply. Measured while shipping #491: 12 injections <=7d
# old disappeared, including a 1-day-old exact-match decision that appeared
# nowhere else in the run — collateral the age gate cannot have caused.


def test_cooled_origins_at_budget_one_reproduces_the_old_ban(tmp_path):
    # budget=1 IS the pre-#500 policy: one injection retires the origin. Pinned
    # so the refactor is provably behaviour-preserving at the old default.
    counts = {"S-a": 1, "S-b": 2, "S-c": 0}
    assert cli.cooled_origins(counts, budget=1) == {"S-a", "S-b"}


def test_cooled_origins_lets_a_second_row_through_at_budget_two():
    counts = {"S-a": 1, "S-b": 2, "S-c": 3}
    assert cli.cooled_origins(counts, budget=2) == {"S-b", "S-c"}


def test_cooled_origins_with_no_budget_never_excludes():
    # budget=None is "no origin cooldown at all" — the measurement arm, and
    # the shape the content-key cooldown (#451) would carry alone.
    assert cli.cooled_origins({"S-a": 9}, budget=None) == set()


def test_seen_state_round_trips_origin_counts(tmp_path):
    p = tmp_path / "sess.json"
    cli._save_seen(p, {"S-a": 1, "S-b": 3}, {"k1", "k2"})
    counts, keys = cli._load_seen(p)
    assert counts == {"S-a": 1, "S-b": 3}
    assert keys == {"k1", "k2"}


def test_seen_state_reads_the_pre_500_shape_as_exhausted(tmp_path):
    # A file written before this change stored a SET, so the per-origin count
    # is unknowable. Load it as exhausted rather than as one: guessing low
    # would hand an in-flight session extra slots it may already have spent.
    p = tmp_path / "sess.json"
    p.write_text(json.dumps({"origins": ["S-a", "S-b"],
                             "content_keys": ["k1"]}), encoding="utf-8")
    counts, keys = cli._load_seen(p)
    assert cli.cooled_origins(counts) == {"S-a", "S-b"}
    assert keys == {"k1"}


def test_seen_state_reads_the_pre_451_list_as_exhausted(tmp_path):
    p = tmp_path / "sess.json"
    p.write_text(json.dumps(["S-a"]), encoding="utf-8")
    counts, keys = cli._load_seen(p)
    assert cli.cooled_origins(counts) == {"S-a"}
    assert keys == set()


def test_seen_state_falls_open_on_unreadable_state(tmp_path):
    p = tmp_path / "sess.json"
    p.write_text("{not json", encoding="utf-8")
    assert cli._load_seen(p) == ({}, set())


def test_cooled_origins_reads_the_budget_at_call_time(monkeypatch):
    # A def-time default would freeze _ORIGIN_BUDGET at import, making the knob
    # untunable — and silently turning any sweep over it into four runs of the
    # same arm. Found exactly that way.
    counts = {"S-a": 1}
    monkeypatch.setattr("daimon_briefing.cli.inject._ORIGIN_BUDGET", 1)
    assert cli.cooled_origins(counts) == {"S-a"}
    monkeypatch.setattr("daimon_briefing.cli.inject._ORIGIN_BUDGET", 2)
    assert cli.cooled_origins(counts) == set()


# ---- #534: a serialize in flight means the briefing is one session behind —
# say so, keyed on liveness (a crashed serialize must never pin a permanent
# false staleness line; live -> one line, stuck or absent -> silence).


def test_heartbeat_slug_stamp_and_preserve(tmp_log_dir):
    from daimon_briefing import ledger
    ledger.touch_heartbeat("S-p", project_slug="-p-A")
    f = tmp_log_dir / "heartbeats" / "S-p"
    assert f.read_text() == "-p-A"
    ledger.touch_heartbeat("S-p")  # step touches carry no slug
    assert f.read_text() == "-p-A", "plain touch must preserve the slug stamp"


# #1328: the in-flight fact has ONE reader, `briefing.pending_serialize_note`
# over the serialize_liveness rows; the cases below are the old
# `ledger.serialize_in_flight` ones, asked of it. The per-entrance census is
# tests/test_pending_serialize_note.py.


def _pending(project="/p/A"):
    from daimon_briefing import briefing
    return briefing.pending_serialize_note(project)


def test_pending_note_for_fresh_matching_slug(tmp_log_dir):
    from daimon_briefing import ledger
    ledger.touch_heartbeat("S-p", project_slug="-p-A")
    assert _pending() is not None


def test_pending_note_none_for_other_project(tmp_log_dir):
    from daimon_briefing import ledger
    ledger.touch_heartbeat("S-p", project_slug="-p-B")
    assert _pending() is None


def test_pending_note_none_when_stale(tmp_log_dir):
    from daimon_briefing import ledger, config
    ledger.touch_heartbeat("S-p", project_slug="-p-A")
    f = tmp_log_dir / "heartbeats" / "S-p"
    old = time.time() - config.hung_after_seconds() - 60
    os.utime(f, (old, old))
    assert _pending() is None, \
        "a stuck serialize must not pin a permanent staleness line"


def test_pending_note_none_for_legacy_empty_stamp(tmp_log_dir):
    from daimon_briefing import ledger
    ledger.touch_heartbeat("S-legacy")  # no slug content, pre-#534 shape
    assert _pending() is None, \
        "an unattributable stamp fails toward silence, never cross-project noise"


def test_pending_note_none_with_no_heartbeat_dir(tmp_log_dir):
    assert _pending() is None


def test_brief_notes_in_flight_serialize(tmp_checkpoint_dir, tmp_log_dir,
                                         sample_checkpoint, capsys,
                                         monkeypatch):
    from daimon_briefing import store, ledger
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    store.write_checkpoint("S-prev", sample_checkpoint, project_dir="/p/A", writer=Writer.HUMAN)
    ledger.touch_heartbeat("S-run", project_slug="-p-A")
    rc = cli.main(["brief"])
    assert rc == 0
    assert "one session behind" in capsys.readouterr().out


def test_brief_silent_when_no_serialize_in_flight(tmp_checkpoint_dir,
                                                  sample_checkpoint, capsys,
                                                  monkeypatch):
    from daimon_briefing import store
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    store.write_checkpoint("S-prev", sample_checkpoint, project_dir="/p/A", writer=Writer.HUMAN)
    rc = cli.main(["brief"])
    assert rc == 0
    assert "one session behind" not in capsys.readouterr().out


def test_pending_note_skips_unreadable_entry(tmp_log_dir):
    from daimon_briefing import ledger
    # A directory inside heartbeats/ stats fine but fails read_text with an
    # OSError; the scan must skip it and still find the real stamp.
    (tmp_log_dir / "heartbeats").mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "heartbeats" / "not-a-file").mkdir()
    ledger.touch_heartbeat("S-p", project_slug="-p-A")
    assert _pending() is not None


def test_pending_note_unreadable_only_entry_is_none(tmp_log_dir):
    (tmp_log_dir / "heartbeats").mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "heartbeats" / "only-a-dir").mkdir()
    assert _pending() is None


# ---- #564: a COMPLETED serialize must not read as in-flight — the run clears
# its heartbeat with its result, so brief never tells the reader to wait for a
# checkpoint that already landed (false positive lasted the full hung ceiling).


def test_run_serialize_success_clears_heartbeat(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch, capsys
):
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json()))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    rc = cli._run_serialize(FIXTURES / "sample_transcript.md", "/p")
    assert rc == 0
    assert not (tmp_log_dir / "heartbeats" / "sample_transcript").exists(), \
        "a finished serialize must not leave its heartbeat behind"
    assert _pending("/p") is None, \
        "success already wrote the checkpoint — nothing is in flight"


def test_run_serialize_error_clears_heartbeat(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch, capsys
):
    monkeypatch.setattr(cli, "_chat", fake_chat_factory("prose, not JSON"))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    rc = cli._run_serialize(FIXTURES / "sample_transcript.md", "/p")
    assert rc != 0
    assert _pending("/p") is None, \
        "a failed serialize is heal's case, not an in-flight one"


def test_clear_heartbeat_missing_file_is_noop(tmp_log_dir):
    from daimon_briefing import ledger
    ledger.clear_heartbeat("S-never-stamped")  # must not raise


def test_projects_json_includes_project_name(tmp_checkpoint_dir, capsys, monkeypatch):
    # #672: the stamped directory name rides the row; absent stamp = None,
    # never a slug-derived guess.
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    bucket = tmp_checkpoint_dir / "-p-named"
    bucket.mkdir(parents=True)
    (bucket / "latest.json").write_text(json.dumps({
        "session_id": "S-n", "project_slug": "-p-named",
        "project_name": "named", "created": "2026-07-11T00:00:00Z"}))
    _write_bucket(tmp_checkpoint_dir, "-p-anon", "S-a", "2026-07-10T00:00:00Z")
    assert cli.main(["projects", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    by_slug = {r["slug"]: r for r in rows}
    assert by_slug["-p-named"]["name"] == "named"
    assert by_slug["-p-anon"]["name"] is None


def test_projects_human_render_shows_name_when_present(tmp_checkpoint_dir, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    bucket = tmp_checkpoint_dir / "-p-named"
    bucket.mkdir(parents=True)
    (bucket / "latest.json").write_text(json.dumps({
        "session_id": "S-n", "project_slug": "-p-named",
        "project_name": "My Proj", "created": "2026-07-11T00:00:00Z"}))
    assert cli.main(["projects"]) == 0
    assert "My Proj" in capsys.readouterr().out


# ---- #811: write-checkpoint rotates the pointer, so it must carry too ----


def test_write_checkpoint_carries_prev_open_question(tmp_checkpoint_dir, monkeypatch):
    """#811: `daimon end` rotates the pointer chain like every other write, so
    a checkpoint it does not fold forward is one the briefing can never reach
    again (brief renders `latest` only and never walks prev-N). Parity with
    test_serialize_carry_folds_prev_open_question, one path over."""
    from daimon_briefing import store

    project = "/p/intro-carry"
    _prev_with_open_question(project, "2026-06-25T08:00:00Z", "2026-06-28T00:00:00Z")

    # #1120: carry ages the item against the clock; a fixed first_seen needs a fixed now
    monkeypatch.setattr(
        time, "time",
        lambda: datetime(2026, 7, 1, 10, 0, tzinfo=timezone.utc).timestamp())
    _stdin(monkeypatch, _valid_json("S-intro"))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    rc = cli.main(["write-checkpoint", "--project", project])
    assert rc == 0

    written = store.read_latest_body(project_dir=project,
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    carried = [q for q in written["working_context"]["open_questions"]
               if q.get("text") == "quorint reconciliation loop unresolved"]
    assert len(carried) == 1
    assert carried[0]["carried_from"] == "S-prev"


def test_write_checkpoint_carry_survives_a_concurrent_session(
    tmp_checkpoint_dir, monkeypatch
):
    """The field case #811 was filed from: two sessions share one bucket and
    neither knows the other exists. Session A serializes, then session B runs
    `daimon end`. B's write must not orphan A's record — after B, the bucket's
    own pointer still answers for A."""
    from daimon_briefing import store

    project = "/p/two-sessions"
    _prev_with_open_question(project, "2026-06-25T08:00:00Z", "2026-06-28T00:00:00Z")

    # #1120: carry ages the item against the clock; a fixed first_seen needs a fixed now
    monkeypatch.setattr(
        time, "time",
        lambda: datetime(2026, 7, 1, 10, 0, tzinfo=timezone.utc).timestamp())
    _stdin(monkeypatch, _valid_json("S-session-B"))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    assert cli.main(["write-checkpoint", "--project", project]) == 0

    written = store.read_latest_body(project_dir=project, route=store.Route.OWN,
                                     admit=store.Admit.ANY)
    assert written["session_id"] == "S-session-B"
    origins = {q.get("origin_session")
               for q in written["working_context"]["open_questions"]}
    assert "S-prev" in origins


def test_write_checkpoint_carry_ignores_other_projects_checkpoint(
    tmp_checkpoint_dir, monkeypatch
):
    """#94 parity on the introspection path: a project's first write has no own
    pointer, and the global pointer is somebody else's checkpoint. Carrying
    from it would write foreign items into this bucket permanently."""
    from daimon_briefing import store

    _prev_with_open_question("/p/other-project", "2026-06-25T08:00:00Z",
                             "2026-06-28T00:00:00Z")

    _stdin(monkeypatch, _valid_json("S-intro"))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/fresh-intro")
    rc = cli.main(["write-checkpoint", "--project", "/p/fresh-intro"])
    assert rc == 0

    written = store.read_latest_body(project_dir="/p/fresh-intro",
                                     route=store.Route.OWN, admit=store.Admit.ANY)
    texts = {q.get("text") for q in written["working_context"]["open_questions"]}
    assert "quorint reconciliation loop unresolved" not in texts


def test_write_checkpoint_carry_kill_switch(tmp_checkpoint_dir, monkeypatch):
    """DAIMON_CARRY=0 turns carry off on this path too, same as serialize."""
    from daimon_briefing import store

    project = "/p/intro-carry-off"
    _prev_with_open_question(project, "2026-06-25T08:00:00Z", "2026-06-28T00:00:00Z")
    monkeypatch.setenv("DAIMON_CARRY", "0")

    _stdin(monkeypatch, _valid_json("S-intro"))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    assert cli.main(["write-checkpoint", "--project", project]) == 0

    written = store.read_latest_body(project_dir=project,
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    texts = {q.get("text") for q in written["working_context"]["open_questions"]}
    assert "quorint reconciliation loop unresolved" not in texts


def test_write_checkpoint_carry_failure_still_writes_checkpoint(
    tmp_checkpoint_dir, monkeypatch
):
    """Carry is advisory here exactly as it is in capture: a raise must cost
    the carried items, never the checkpoint."""
    from daimon_briefing import carry, store

    project = "/p/intro-carry-broken"
    _prev_with_open_question(project, "2026-06-25T08:00:00Z", "2026-06-28T00:00:00Z")

    def _boom(*args, **kwargs):
        raise RuntimeError("carry exploded")

    monkeypatch.setattr(carry, "merge", _boom)
    _stdin(monkeypatch, _valid_json("S-intro"))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    assert cli.main(["write-checkpoint", "--project", project]) == 0

    written = store.read_latest_body(project_dir=project,
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    assert written["session_id"] == "S-intro"


def _events(project):
    """Every event row in a project's bucket, as dicts."""
    import json
    from daimon_briefing import store

    path = store._events_path(project)
    if path is None or not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def test_write_checkpoint_carry_emits_no_corroboration(
    tmp_checkpoint_dir, monkeypatch
):
    """#811 gave the introspection path a carry, and carry's #268 observation
    sink rides along with it. It must stay empty here, and G3 is the reason:
    corroboration requires the NATIVE item to be this session's own VERIFIED
    verbatim, and this path has no transcript, so downgrade_unverifiable_
    verbatim has already stripped every claim a receipt could have backed.

    Pinned rather than assumed. If the carry call is ever moved above those
    strips, corroboration starts minting trust boosts out of unverifiable
    model claims, and this test is what says so."""
    project = "/p/intro-corroborate"
    _prev_with_open_question(project, "2026-06-25T08:00:00Z", "2026-06-28T00:00:00Z")

    _stdin(monkeypatch, _valid_json("S-intro"))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    assert cli.main(["write-checkpoint", "--project", project]) == 0

    statuses = [e.get("status", "") for e in _events(project)]
    assert not [s for s in statuses if s.startswith("corroborated-by:")]


def test_write_checkpoint_carry_can_emit_a_supersede_candidate(
    tmp_checkpoint_dir, monkeypatch
):
    """The other half of the same boundary, and it goes the OTHER way on
    purpose. `links` is not in _CODE_OWNED_ITEM_KEYS, so a model authoring a
    checkpoint may claim a supersedes link on this path exactly as the
    serializer's own model does on the other. The row is a machine SUGGESTION,
    source "serializer", and #14's gate still refuses to write over a human
    verdict — so admitting it here is consistent, not a new trust hole.

    The native text here is deliberately unlike the prev item's. See the twin
    case below for what happens when it is not."""
    import json

    project = "/p/intro-supersede"
    _prev_with_open_question(project, "2026-06-25T08:00:00Z", "2026-06-28T00:00:00Z")

    ck = json.loads(_valid_json("S-intro"))
    ck["working_context"]["open_questions"] = [{
        "text": "postgres replaces the old lookup store",
        "trust": "inferred",
        "importance": 7,
        "links": [{"type": "supersedes",
                   "target": "quorint reconciliation loop unresolved"}],
    }]
    _stdin(monkeypatch, json.dumps(ck))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    assert cli.main(["write-checkpoint", "--project", project]) == 0

    statuses = [e.get("status", "") for e in _events(project)]
    assert [s for s in statuses if s.startswith("supersede-candidate")]


def test_write_checkpoint_supersede_of_a_near_identical_item_is_suppressed(
    tmp_checkpoint_dir, monkeypatch
):
    """The introspection path is STRICTER than serialize about supersession,
    and not by anything #811 added — by #167 meeting a path with no transcript.

    A reversal signature needs BOTH a supersedes link and the item's own
    VERIFIED quote. This path has no transcript, so downgrade_unverifiable_
    verbatim guarantees the second leg can never be present. A native item
    whose text is close enough to twin with its target therefore reads as a
    re-statement, inherits the prev id in merge, and bind_links' self-guard
    drops the candidate rather than letting an item supersede itself.

    That is the safe direction (a missed candidate costs a suggestion; a forged
    one corrupts provenance), but it is a real asymmetry between the two write
    paths and it should fail loudly if it ever silently changes."""
    import json

    project = "/p/intro-supersede-twin"
    _prev_with_open_question(project, "2026-06-25T08:00:00Z", "2026-06-28T00:00:00Z")

    ck = json.loads(_valid_json("S-intro"))
    ck["working_context"]["open_questions"] = [{
        "text": "quorint reconciliation loop unresolved on the retry path",
        "trust": "inferred",
        "importance": 7,
        "links": [{"type": "supersedes",
                   "target": "quorint reconciliation loop unresolved"}],
    }]
    _stdin(monkeypatch, json.dumps(ck))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    assert cli.main(["write-checkpoint", "--project", project]) == 0

    statuses = [e.get("status", "") for e in _events(project)]
    assert not [s for s in statuses if s.startswith("supersede-candidate")]


# ---- #899: tenant scope refuses caller-chosen addressing at the CLI ------


def _two_recall_buckets(monkeypatch, tmp_path):
    from daimon_briefing import store
    proj_a = str((tmp_path / "proj-a").resolve())
    proj_b = str((tmp_path / "proj-b").resolve())
    store.write_checkpoint("S-a", _recall_checkpoint("S-a", "marmot work in a"),
                           project_dir=proj_a, writer=Writer.HUMAN)
    store.write_checkpoint("S-b", _recall_checkpoint("S-b", "marmot work in b"),
                           project_dir=proj_b, writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", proj_a)
    return proj_a, proj_b


@pytest.mark.parametrize("argv", [
    ["recall", "marmot", "--all-projects"],
    ["recall", "marmot", "--slug", "-p-b"],
    ["brief", "--slug", "-p-b"],
    ["why", "o-3f8a2c", "--slug", "-p-b"],
])
def test_tenant_scope_refuses_caller_chosen_scope(tmp_checkpoint_dir, capsys,
                                                  monkeypatch, tmp_path, argv):
    """A plain refusal, never a silent narrowing: a caller who asked for a
    scope and got their own instead would read the answer as complete."""
    _two_recall_buckets(monkeypatch, tmp_path)
    monkeypatch.setenv("DAIMON_TENANT_SCOPED", "1")
    rc = cli.main(argv)
    assert rc == 2
    err = capsys.readouterr().err
    assert "tenant-scoped" in err
    assert "DAIMON_TENANT_SCOPED" in err


def test_tenant_scope_leaves_the_scoped_read_alone(tmp_checkpoint_dir, capsys,
                                                   monkeypatch, tmp_path):
    _two_recall_buckets(monkeypatch, tmp_path)
    monkeypatch.setenv("DAIMON_TENANT_SCOPED", "1")
    assert cli.main(["recall", "marmot"]) == 0
    out = capsys.readouterr().out
    assert "marmot work in a" in out
    assert "marmot work in b" not in out


def test_tenant_scope_zero_match_never_teases_other_projects(
        tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    """#259's signpost counts matches per foreign slug. Counts are
    enumeration, and the remedy it names is the refused flag."""
    _, proj_b = _two_recall_buckets(monkeypatch, tmp_path)
    from daimon_briefing import store
    store.write_checkpoint("S-c", _recall_checkpoint("S-c", "narwhal only in b"),
                           project_dir=proj_b, writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_TENANT_SCOPED", "1")
    assert cli.main(["recall", "narwhal"]) == 0
    out = capsys.readouterr().out
    assert "no matches" in out
    assert "elsewhere" not in out
    assert "--all-projects" not in out


def test_tenant_scope_projects_lists_only_the_callers_own(
        tmp_checkpoint_dir, capsys, monkeypatch, tmp_path):
    from daimon_briefing import store
    proj_a, _ = _two_recall_buckets(monkeypatch, tmp_path)
    monkeypatch.setenv("DAIMON_TENANT_SCOPED", "1")
    assert cli.main(["projects", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [r["slug"] for r in rows] == [store.project_slug(proj_a)]
    assert rows[0]["current"] is True


def test_exactly_the_read_verbs_and_the_human_only_verbs_take_a_slug():
    """No write path an AGENT can complete accepts a slug. Pinned
    structurally: walk the parser, nested families included, and name every
    subcommand carrying --slug. The five read verbs take it as an address
    (#243; `diff` and `blame` joined them in #975, both pure readers that
    stamp nothing). The ten human-only decision verbs take it as a ROUTING flag
    (#766 slice 4) so a command printed by `decide --all-projects` runs from
    wherever the person stands; their channel gate refuses an agent with or
    without it, and #899's tenant mode refuses the flag itself. `request
    done`, the one either-channel state move, is deliberately absent."""
    import argparse
    from daimon_briefing import store

    def _walk(parser, prefix=""):
        found = []
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for name, sub in action.choices.items():
                    full = f"{prefix}{name}"
                    if any("--slug" in a.option_strings for a in sub._actions):
                        found.append(full)
                    found += _walk(sub, full + " ")
        return found

    assert sorted(_walk(cli.build_parser())) == sorted([
        "brief", "recall", "why", "diff", "blame",
        "request accept", "request reject", "request needs-info",
        "request suppress",
        "amend ratify", "amend reject",
        "ruling ratify", "ruling retire",
        "refute ratify", "refute overturn",
    ])
    assert "slug" not in inspect.signature(store.write_checkpoint).parameters

# ---- #902: a refusal routes, it does not just reject ---------------------


def test_cli_handoff_refusal_names_where_the_content_belongs(
        tmp_checkpoint_dir, capsys):
    """A gate that rejects without naming a destination sends the content
    to whatever store is nearest, and for an agent that is the harness's
    own memory file, which daimon never reads. The refusal must name the
    daimon-side homes: the checkpoint for durable facts (the only store the
    briefing and recall read back) and a ruling proposal for a rule that
    must never decay. `daimon log` is deliberately NOT named: nothing reads
    a ref-less note event back, so it would be a void with a command name."""
    rc = cli.main(["handoff", "x" * 2001, "--project", "/p/A"])
    assert rc != 0
    err = capsys.readouterr().err
    assert "trim it" in err
    assert "daimon-end" in err
    assert "write-checkpoint" in err
    assert "daimon ruling propose --by agent" in err
    assert "daimon log" not in err


# ---- #1132 PR 5: pins for the branches the cli split exposed -------------
# Behavior tests for paths that moved with their family (error branches,
# fallbacks, empty input) and had no test of their own. No production change.


def test_preflight_passes_when_the_litellm_backend_has_key_and_model(
        monkeypatch, tmp_path):
    from daimon_briefing import llm
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "litellm")
    monkeypatch.setenv("DAIMON_LLM_API_KEY", "k")
    monkeypatch.setenv("DAIMON_LLM_MODEL", "m")
    monkeypatch.setattr(llm, "_resolve_command", lambda: None)
    assert cli._preflight_error(tmp_path / "S.md") is None


def test_write_checkpoint_refuses_a_body_that_is_not_an_object(
        tmp_checkpoint_dir, monkeypatch, capsys):
    _stdin(monkeypatch, "[1, 2, 3]")
    assert cli.main(["write-checkpoint"]) == 1
    assert "non-empty session_id" in capsys.readouterr().err


def test_heal_reports_a_transcript_that_vanished_and_stops(
        tmp_checkpoint_dir, tmp_log_dir, monkeypatch, tmp_path, capsys):
    transcript = tmp_path / "S-gone.md"
    transcript.write_text("**user**: hello\n")
    stem = transcript.stem
    _write_log(tmp_log_dir, [
        f"2026-06-10T12:00:00Z session-end: spawned serialize for {stem} (reason: exit, project: /p/A)",
        f"error: LLM call failed: boom (transcript: {transcript}) after 1s",
    ])
    real = cli._heal_plan

    def plan_then_vanish(*args, **kwargs):
        plan = real(*args, **kwargs)
        transcript.unlink()          # the file goes between plan and re-run
        return plan

    monkeypatch.setattr(cli, "_heal_plan", plan_then_vanish)
    ran = []
    monkeypatch.setattr(cli, "_run_serialize", lambda *a, **k: ran.append(1))
    assert cli.main(["heal"]) == 0
    assert "vanished" in capsys.readouterr().out
    assert ran == []


def test_anchor_attach_under_the_kill_switch_writes_nothing(
        tmp_checkpoint_dir, capsys, monkeypatch, tmp_path, sample_checkpoint):
    from daimon_briefing import store
    proj = _anchor_proj(tmp_path, monkeypatch)
    store.write_checkpoint("S-prev", sample_checkpoint, project_dir=proj, writer=Writer.HUMAN)
    capsys.readouterr()
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    rc = cli.main(["anchor", "pkg/m.py", "foo", "--attach", "PINNING",
                   "--project", str(proj)])
    assert rc == 1
    assert "daimon disabled" in capsys.readouterr().err


def test_team_briefings_skip_a_teammate_with_nothing_to_surface(
        tmp_checkpoint_dir, monkeypatch, tmp_path):
    from daimon_briefing import store
    proj = str((tmp_path / "proj").resolve())
    monkeypatch.setenv("DAIMON_TEAM", "1")
    monkeypatch.setenv("DAIMON_AUTHOR", "grace")
    store.write_checkpoint("g-empty", {
        "session_id": "g-empty", "created": "2026-08-01T00:00:00Z",
        "working_context": {"active_topic": {"text": ""}, "open_questions": [],
                            "recent_decisions": []},
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                               "contradictions_flagged": []},
    }, project_dir=proj, writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    assert cli._team_briefings(proj) == []


def test_log_reports_when_the_event_was_not_written(
        tmp_checkpoint_dir, monkeypatch, capsys):
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    rc = cli.main(["log", "--text", "something happened", "--project", "/repo/x"])
    assert rc == 1
    assert "event not written" in capsys.readouterr().out


def test_seen_path_refuses_a_session_id_that_could_escape_the_directory():
    for bad in ("", "a/b", "a\\b", "..", "x..y"):
        assert cli._seen_path(bad) is None
    assert cli._seen_path("S-ok").name == "S-ok.json"


def test_save_seen_survives_a_stale_file_it_cannot_remove(
        tmp_path, monkeypatch):
    seen = tmp_path / "S-now.seen"
    stale = tmp_path / "S-old.seen"
    stale.write_text("{}")
    old = time.time() - 30 * 86400
    os.utime(stale, (old, old))

    def refuse(self, *a, **k):
        raise OSError("read-only")

    monkeypatch.setattr(Path, "unlink", refuse)
    cli._save_seen(seen, {"S-1": 1}, {"k"})
    assert json.loads(seen.read_text())["origins"] == {"S-1": 1}
    assert stale.exists()


def test_save_seen_survives_a_directory_it_cannot_list(tmp_path, monkeypatch):
    seen = tmp_path / "S-now.seen"

    def refuse(self, *a, **k):
        raise OSError("not listable")

    monkeypatch.setattr(Path, "iterdir", refuse)
    cli._save_seen(seen, {"S-1": 1}, {"k"})
    assert seen.exists()


def test_recall_inject_stays_silent_and_rc_0_when_the_store_raises(
        tmp_checkpoint_dir, capsys, monkeypatch):
    from daimon_briefing import store

    def boom(*a, **k):
        raise RuntimeError("unreadable store")

    monkeypatch.setattr(store, "read_latest_body", boom)
    monkeypatch.setattr("sys.stdin", io.StringIO("debugging the gateway cache"))
    assert cli.main(["recall-inject", "--session", "S-x"]) == 0
    assert capsys.readouterr().out == ""


def test_retention_skips_usage_lines_that_are_not_a_stamp_and_a_command(
        tmp_log_dir):
    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    tmp_log_dir.mkdir(parents=True, exist_ok=True)
    (tmp_log_dir / "usage.log").write_text(
        "one-token-only\n" + "three tokens here\n"
        + _usage_line(2, "status", now))
    assert cli._stats_retention(now=now)["status_checks"] == 1


def test_stats_events_is_zeroed_when_no_project_resolves():
    assert cli._stats_events(None) == {"lines": 0, "fold_ms": 0.0,
                                       "resolved_refs": 0}


def test_checkpoint_info_reports_a_torn_pointer_with_its_age(tmp_path):
    torn = tmp_path / "latest.json"
    torn.write_text("{not json")
    info = cli._checkpoint_info(torn, time.time() + 60)
    assert info["exists"] is True
    assert info["session_id"] is None
    assert info["age_seconds"] >= 60


def test_tail_log_info_is_none_for_an_empty_or_blank_log(tmp_path):
    empty = tmp_path / "empty.log"
    empty.write_text("")
    blank = tmp_path / "blank.log"
    blank.write_text("\n   \n\n")
    assert cli._tail_log_info(empty, time.time()) is None
    assert cli._tail_log_info(blank, time.time()) is None


def test_status_suppressed_fails_closed_when_the_view_raises(
        tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    # #1132 PR 7b: one error line and rc 2, never "no suppressed items". The
    # raise point is `view.open`: a ledger fold that raises is a health note
    # in the snapshot (next test), not an exception.
    from daimon_briefing import store, view
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)

    def boom(*a, **k):
        raise RuntimeError("view broke")

    monkeypatch.setattr(view, "open", boom)
    assert cli.main(["status", "--suppressed", "--project", "/repo/x"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip().count("\n") == 0
    assert "RuntimeError" in captured.err
    assert "nothing was rendered" in captured.err


def test_status_suppressed_names_a_fold_that_raised(
        tmp_checkpoint_dir, sample_checkpoint, capsys, monkeypatch):
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)

    def boom(*a, **k):
        raise RuntimeError("hand-edited ledger")

    monkeypatch.setattr(store, "fold_resolutions", boom)
    assert cli.main(["status", "--suppressed", "--project", "/repo/x"]) == 0
    out = capsys.readouterr().out
    assert "⚠ events.jsonl is unreadable (fold raised RuntimeError)" in out


def test_status_suppressed_prints_the_note_a_resolution_carried(
        tmp_checkpoint_dir, sample_checkpoint, capsys):
    from daimon_briefing import store
    store.write_checkpoint("S-mine", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    written = store.read_latest_body(project_dir="/repo/x",
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    item_id = written["working_context"]["open_questions"][1]["id"]
    store.append_event(item_id, "resolved", note="shipped in 0.9",
                       project_dir="/repo/x", source="cli", writer=Writer.HUMAN)
    assert cli.main(["status", "--suppressed", "--project", "/repo/x"]) == 0
    out = capsys.readouterr().out
    assert "resolved" in out
    assert "shipped in 0.9" in out


# ---- #1179 PR 2: one canonical session key (D6) ----


def test_cli_status_codex_rollout_stamp_keeps_a_live_serialize_out_of_the_failures(
    tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch
):
    # Codex stamps its heartbeat `rollout-<stamp>-<id>` but its session-end
    # spawn line carries the bare id, so the old lookup never found the stamp
    # and a live serialize past the ceiling read as hung.
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    _write_log(
        tmp_log_dir,
        ["2026-07-01T12:00:00Z codex-session-end: spawned serialize for abc "
         "(reason: exit, project: /p/A)"],
    )
    cli.main(["status"])
    assert "failed to serialize" in capsys.readouterr().out
    beats = tmp_log_dir / "heartbeats"
    beats.mkdir(parents=True)
    (beats / "rollout-2026-07-01T11-00-00-abc").write_text("")
    cli.main(["status"])
    assert "failed to serialize" not in capsys.readouterr().out


def test_cli_status_catch_up_spawn_folds_with_its_result(
    tmp_checkpoint_dir, tmp_log_dir, capsys, monkeypatch
):
    # The session-start catch-up spawn logs the rollout stem; the result line
    # is normalised to the bare id. Different keys left a phantom failure.
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/A")
    stem = "rollout-2026-07-01T11-00-00-abc"
    _write_log(
        tmp_log_dir,
        [f"2026-07-01T12:00:00Z session-start: spawned serialize for {stem} "
         "(reason: catch-up, project: /p/A)",
         f"wrote checkpoint: {tmp_checkpoint_dir}/{stem}.json (took 9s)"],
    )
    cli.main(["status"])
    assert "failed to serialize" not in capsys.readouterr().out


# ---- #1179 PR 2: the CLI door holds its lease through every ledger line ----


def _stamp_watch(monkeypatch, tmp_log_dir, session):
    """Record whether the heartbeat stamp exists at each serialize.log append
    and at recall.warm(); returns the event list."""
    from daimon_briefing.cli import serialize as cli_serialize
    stamp = tmp_log_dir / "heartbeats" / session
    events = []
    real_append = cli_serialize._append_serialize_log

    def append(line):
        events.append(("log", line.split(":")[0], stamp.exists()))
        real_append(line)

    monkeypatch.setattr(cli_serialize, "_append_serialize_log", append)
    monkeypatch.setattr(cli_serialize.recall, "warm",
                        lambda: events.append(("warm", "", stamp.exists())))
    return events


def test_run_serialize_success_line_lands_while_the_stamp_exists(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch, capsys
):
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json()))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    events = _stamp_watch(monkeypatch, tmp_log_dir, "sample_transcript")
    assert cli._run_serialize(FIXTURES / "sample_transcript.md", "/p") == 0
    assert ("log", "wrote checkpoint", True) in events
    # the stamp is gone before the index rebuild, so a rebuild never extends
    # liveness (#564)
    assert ("warm", "", False) in events
    assert events.index(("log", "wrote checkpoint", True)) < events.index(
        ("warm", "", False))


def test_run_serialize_kill_switch_skip_line_lands_while_the_stamp_exists(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch, capsys
):
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_valid_json()))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    events = _stamp_watch(monkeypatch, tmp_log_dir, "sample_transcript")
    assert cli._run_serialize(FIXTURES / "sample_transcript.md", "/p") == 0
    assert ("log", "skipped serialize for sample_transcript", True) in events
    log = (tmp_log_dir / "serialize.log").read_text(encoding="utf-8")
    assert log.rstrip().endswith("[skip=disabled]")      # #1494
    assert not (tmp_log_dir / "heartbeats" / "sample_transcript").exists()


def test_run_serialize_error_line_lands_while_the_stamp_exists(
    tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch, capsys
):
    monkeypatch.setattr(cli, "_chat", fake_chat_factory("prose, not JSON"))
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    events = _stamp_watch(monkeypatch, tmp_log_dir, "sample_transcript")
    assert cli._run_serialize(FIXTURES / "sample_transcript.md", "/p") == 1
    assert [e for e in events if e[0] == "log" and e[1] == "error"][0][2] is True
    assert not (tmp_log_dir / "heartbeats" / "sample_transcript").exists()
