"""#616: serialize.log and backend-stderr.log inside the privacy contract.

`logs/*.log` was declared exempt-no-plaintext ("no item text by
construction") while two writers under the glob falsified the claim:

  * the quote-verification and outcome-grounding downgrade lines
    logged the item's OWN text (secret-shape redacted, not item-redacted),
    and the CLI routes those records into serialize.log;
  * llm._log_backend_stderr appends backend stderr/stdout, which CLI
    backends can seed with prompt fragments — transcript text (#141).

The fix keeps serialize.log's second job intact (it is the ledger `status`
parses for capture stats), so it is NOT purged wholesale like the #605
crash sink. Instead:

  * the downgrade writers log a CONTENT HASH — the same normalize.content_key
    a later `forget` of that text would tombstone — never the text;
  * `forget` scrubs LEGACY downgrade payloads by line shape (the two known
    warning prefixes), leaving ledger result lines untouched;
  * backend-stderr.log cannot be no-plaintext by construction, so it is
    declared plaintext=True and purged wholesale at forget, the crash-sink
    posture.

Canary style follows test_crash_log_privacy.py: distinctive synthetic
literals, never vendor-prefix shapes.
"""
import logging

from daimon_briefing import (cli, config, normalize, privacy, store, surfaces)
from daimon_briefing.cli import serialize as cli_serialize
from daimon_briefing.serialize import grounding
from daimon_briefing.surfaces import Writer
import pytest

pytestmark = pytest.mark.usefixtures("attended")

PROJECT = "/p/616-logs"
CANARY = "zqxlogcanary6161 the rollout gate is held by the blue worker"
CANARY_ECHO = "zqxlogcanary6162 echoed only in daimon output"
CANARY_OUTCOME = "zqxlogcanary6163 deploy succeeded on the green cluster"
KEEPER = "an unrelated decision that must survive"


def _serialize_log_path():
    return config.log_dir() / "serialize.log"


def _backend_log_path():
    return config.log_dir() / "backend-stderr.log"


def _write_checkpoint():
    store.write_checkpoint("S1", {
        "session_id": "S1", "created": "2026-08-01T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": CANARY, "trust": "inferred"},
            {"text": KEEPER, "trust": "inferred"}]},
    }, project_dir=PROJECT, writer=Writer.HUMAN)


def _seed_backend_log() -> object:
    path = _backend_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "--- 2026-08-06T00:00:00Z ---\n"
        "claude exited 1\n"
        f"prompt fragment echoed by the backend: {CANARY}\n",
        encoding="utf-8")
    return path


# ---- the writers stop persisting item text --------------------------------


def test_quote_downgrade_logs_hash_never_text(caplog):
    ckpt = {"working_context": {"recent_decisions": [
        {"text": CANARY, "trust": "verbatim",
         "quote": "this quote appears nowhere"}]}}
    with caplog.at_level(logging.WARNING, logger="daimon_briefing.serialize.grounding"):
        downgraded = grounding.verify_quotes(
            ckpt, "a transcript that contains none of the item")
    assert downgraded == 1
    assert CANARY not in caplog.text, \
        "the downgrade line is the leak #616 closes — no item text in logs"
    assert normalize.content_key(CANARY) in caplog.text, \
        "the content hash is the surviving diagnostic handle"


def test_outcome_downgrade_logs_hash_never_text(caplog):
    ckpt = {"working_context": {"recent_decisions": [
        {"text": CANARY_OUTCOME, "trust": "verbatim"}]}}
    with caplog.at_level(logging.WARNING, logger="daimon_briefing.serialize.grounding"):
        downgraded = grounding.ground_outcomes(ckpt, {"m-signal"})
    assert downgraded == 1
    assert CANARY_OUTCOME not in caplog.text
    assert normalize.content_key(CANARY_OUTCOME) in caplog.text


# ---- the registry stops lying about the two files -------------------------


def test_registry_declares_backend_stderr_log_reachable():
    s = surfaces.match("logs/backend-stderr.log")
    assert s is not None
    assert s.plaintext is True and s.delete == "wholesale-purge"
    assert s.walker == "forget"
    # serialize.log is its own row: current writers log hashes, and forget
    # scrubs the legacy payloads in place (it is also the ledger `status`
    # parses, so it is never purged wholesale).
    assert surfaces.match("logs/serialize.log").delete == "rewrite"
    assert surfaces.match("logs/other.log").delete == "exempt-no-plaintext"
    assert not any(x.issue == "#616" for x in surfaces.SURFACES), \
        "#616 is closed — no entry may still cite it as an open gap"


# ---- backend-stderr.log: purge on forget ----------------------------------


def test_forget_purges_backend_stderr_log(tmp_checkpoint_dir):
    path = _seed_backend_log()
    _write_checkpoint()
    assert cli.main(["forget", CANARY, "--project", PROJECT]) == 0
    assert not path.exists(), "backend echo daimon persisted must go"


def test_forget_dry_run_never_purges_backend_log(tmp_checkpoint_dir):
    path = _seed_backend_log()
    _write_checkpoint()
    assert cli.main(["forget", CANARY, "--project", PROJECT,
                     "--dry-run"]) == 0
    assert path.exists()


def test_a_refused_forget_never_purges_backend_log(tmp_checkpoint_dir):
    path = _seed_backend_log()
    _write_checkpoint()
    assert cli.main(["forget", "no such value here",
                     "--project", PROJECT]) == 1
    assert path.exists()


def test_backend_purge_reports_count_and_never_raises(tmp_checkpoint_dir):
    _seed_backend_log()
    assert store.purge_backend_stderr_log() == (1, None)
    assert store.purge_backend_stderr_log() == (0, None)


def test_backend_purge_never_unlinks_through_a_symlink(tmp_checkpoint_dir,
                                                       tmp_path):
    outside = tmp_path / "my-notes"
    outside.mkdir()
    kept = outside / "important.log"
    kept.write_text("a user file", encoding="utf-8")
    path = _backend_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(kept)
    purged, err = store.purge_backend_stderr_log()
    assert purged == 0
    assert err is not None
    assert kept.exists(), "unlinked a file daimon did not write"


def test_forget_survives_a_failed_backend_purge(tmp_checkpoint_dir,
                                                monkeypatch, capsys):
    _seed_backend_log()
    _write_checkpoint()
    monkeypatch.setattr(store, "purge_backend_stderr_log",
                        lambda: (0, "disk on fire"))
    # Not fatal, and not clean either: the step is unreached (exit 4) and the
    # purge's own error text never reaches the terminal.
    assert cli.main(["forget", CANARY, "--project", PROJECT]) == 4
    out = capsys.readouterr().out
    assert "unreached: backend stderr log " in out
    assert "disk on fire" not in out


def test_forget_survives_a_backend_purge_that_raises(tmp_checkpoint_dir,
                                                     monkeypatch, capsys):
    # The belt around the call site: a future bug in the purge must not take
    # the scrub down with it (the crash-sink posture).
    _seed_backend_log()
    _write_checkpoint()

    def boom():
        raise RuntimeError("backend purge exploded")

    monkeypatch.setattr(store, "purge_backend_stderr_log", boom)
    assert cli.main(["forget", CANARY, "--project", PROJECT]) == 4
    out = capsys.readouterr().out
    assert "unreached: backend stderr log could not be reached (RuntimeError)" in out
    assert "backend purge exploded" not in out


# ---- serialize.log: legacy downgrade payloads scrubbed at forget ----------


LEGACY_LOG = (
    "2026-08-01T00:00:00Z WARNING daimon_briefing.serializer: "
    f"quote verification: downgraded verbatim->inferred: {CANARY}\n"
    "2026-08-01T00:00:01Z WARNING daimon_briefing.serializer: "
    "quote verification: downgraded verbatim->inferred (echo-only: quote "
    "appears only in daimon's own injected output): "
    f"{CANARY_ECHO}\n"
    "2026-08-01T00:00:02Z WARNING daimon_briefing.serializer: "
    "outcome grounding: unwitnessed outcome claim downgraded "
    f"verbatim->inferred (no signal cited): {CANARY_OUTCOME}\n"
    "2026-08-01T00:00:03Z INFO daimon_briefing.serializer: "
    "quote verification: 2 verbatim item(s) downgraded to inferred "
    "(1 echo-only)\n"
    "wrote checkpoint: /tmp/x/2026-08-01.json (took 12s)\n"
    "2026-08-02T00:00:00Z WARNING daimon_briefing.serializer: "
    "quote verification: downgraded verbatim->inferred "
    "(content hash abc123def456)\n"
)


def _seed_serialize_log(text: str = LEGACY_LOG) -> object:
    path = _serialize_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_forget_scrubs_legacy_downgrade_payloads(tmp_checkpoint_dir):
    path = _seed_serialize_log()
    _write_checkpoint()
    assert cli.main(["forget", CANARY, "--project", PROJECT]) == 0
    text = path.read_text(encoding="utf-8")
    assert CANARY not in text
    assert CANARY_ECHO not in text
    assert CANARY_OUTCOME not in text
    # the ledger job survives: result lines and counts are what status parses
    assert "wrote checkpoint: /tmp/x/2026-08-01.json (took 12s)" in text
    assert "2 verbatim item(s) downgraded to inferred" in text
    # current-format hash lines are already clean and stay byte-identical
    assert "(content hash abc123def456)" in text


def test_scrub_drops_multiline_payload_continuations(tmp_checkpoint_dir):
    _seed_serialize_log(
        "2026-08-01T00:00:00Z WARNING daimon_briefing.serializer: "
        f"quote verification: downgraded verbatim->inferred: {CANARY}\n"
        f"second line of the same item body {CANARY_ECHO}\n"
        "2026-08-01T00:00:01Z INFO daimon_briefing.serializer: "
        "quote verification: 1 verbatim item(s) downgraded to inferred "
        "(0 echo-only)\n")
    scrubbed, err = store.scrub_serialize_log()
    assert err is None and scrubbed >= 1
    text = _serialize_log_path().read_text(encoding="utf-8")
    assert CANARY not in text
    assert CANARY_ECHO not in text, \
        "a multi-line payload's continuation lines must go with it"
    assert "1 verbatim item(s) downgraded to inferred" in text


def test_scrub_matches_a_legacy_payload_under_any_logger_name(
        tmp_checkpoint_dir):
    # The downgrade writers live in `serialize.grounding` now. The scrub keys
    # on the line's shape, so narrowing it to one logger would miss these.
    _seed_serialize_log(
        "2026-08-01T00:00:00Z WARNING daimon_briefing.serialize.grounding: "
        f"quote verification: downgraded verbatim->inferred: {CANARY}\n")
    scrubbed, err = store.scrub_serialize_log()
    assert (scrubbed, err) == (1, None)
    assert CANARY not in _serialize_log_path().read_text(encoding="utf-8")


def test_a_grounding_downgrade_reaches_serialize_log_as_a_hash(
        tmp_checkpoint_dir):
    # the real handler the CLI attaches, not caplog
    pkg_log = logging.getLogger("daimon_briefing")
    level, handlers = pkg_log.level, list(pkg_log.handlers)
    cli_serialize._attach_serialize_log_handler()
    try:
        grounding.ground_outcomes(
            {"working_context": {"recent_decisions": [
                {"text": CANARY_OUTCOME, "trust": "verbatim",
                 "quote": CANARY_OUTCOME}]}}, {"m-signal"})
    finally:
        for handler in list(pkg_log.handlers):
            if handler not in handlers:
                pkg_log.removeHandler(handler)
                handler.close()
        pkg_log.setLevel(level)
    text = _serialize_log_path().read_text(encoding="utf-8")
    assert "WARNING daimon_briefing.serialize.grounding: outcome grounding:" in text
    assert normalize.content_key(CANARY_OUTCOME) in text
    assert CANARY_OUTCOME not in text


def test_scrub_is_idempotent(tmp_checkpoint_dir):
    path = _seed_serialize_log()
    assert store.scrub_serialize_log()[1] is None
    first = path.read_text(encoding="utf-8")
    # A marker line is itself a payload shape — the second pass must neither
    # re-count it nor rewrite the file.
    assert store.scrub_serialize_log() == (0, None)
    assert path.read_text(encoding="utf-8") == first


def test_scrub_missing_log_is_a_clean_zero(tmp_checkpoint_dir):
    assert store.scrub_serialize_log() == (0, None)


def test_scrub_refuses_a_symlinked_log(tmp_checkpoint_dir, tmp_path):
    outside = tmp_path / "my-notes"
    outside.mkdir()
    kept = outside / "user.log"
    kept.write_text(LEGACY_LOG, encoding="utf-8")
    path = _serialize_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(kept)
    scrubbed, err = store.scrub_serialize_log()
    assert scrubbed == 0
    assert err is not None
    assert CANARY in kept.read_text(encoding="utf-8"), \
        "rewrote a file daimon did not create"


def test_forget_survives_a_failed_scrub(tmp_checkpoint_dir, monkeypatch,
                                        capsys):
    _seed_serialize_log()
    _write_checkpoint()
    monkeypatch.setattr(store, "scrub_serialize_log",
                        lambda: (0, "scrub exploded"))
    assert cli.main(["forget", CANARY, "--project", PROJECT]) == 4
    out = capsys.readouterr().out
    assert "unreached: serialize.log " in out
    assert "scrub exploded" not in out


def test_forget_survives_a_scrub_that_raises(tmp_checkpoint_dir, monkeypatch,
                                             capsys):
    _seed_serialize_log()
    _write_checkpoint()

    def boom():
        raise RuntimeError("scrub blew up")

    monkeypatch.setattr(store, "scrub_serialize_log", boom)
    assert cli.main(["forget", CANARY, "--project", PROJECT]) == 4
    out = capsys.readouterr().out
    assert "unreached: serialize.log could not be reached (RuntimeError)" in out
    assert "scrub blew up" not in out


def test_scrub_a_corrupt_env_file_fails_closed(monkeypatch, tmp_path):
    # Same net as the purge: a non-UTF-8 env file raises ValueError out of
    # config.log_dir(), past the OSError handlers — (0, err), no exception.
    monkeypatch.delenv("DAIMON_LOG_DIR", raising=False)
    env_file = tmp_path / "env"
    env_file.write_bytes(b"DAIMON_LOG_DIR=\xff\xfe broken\n")
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    scrubbed, err = store.scrub_serialize_log()
    assert scrubbed == 0
    assert err is not None


def test_scrub_a_log_dir_it_cannot_see_is_never_reported_clean(
        tmp_checkpoint_dir):
    path = _seed_serialize_log()
    path.parent.chmod(0o000)
    try:
        scrubbed, err = store.scrub_serialize_log()
    finally:
        path.parent.chmod(0o700)
    assert scrubbed == 0
    assert err is not None, "a blind scrub must not read as a clean one"
    assert CANARY in path.read_text(encoding="utf-8")


def test_scrub_refuses_a_directory_named_like_the_log(tmp_checkpoint_dir):
    decoy = _serialize_log_path()
    decoy.mkdir(parents=True)
    (decoy / "inside.txt").write_text("not daimon's to rewrite",
                                      encoding="utf-8")
    scrubbed, err = store.scrub_serialize_log()
    assert scrubbed == 0 and err is not None
    assert (decoy / "inside.txt").exists()


def test_scrub_reports_a_log_it_cannot_decode(tmp_checkpoint_dir):
    # A non-UTF-8 log is cannot-check, not clean and not a traceback.
    path = _serialize_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfe not text\n")
    scrubbed, err = store.scrub_serialize_log()
    assert scrubbed == 0
    assert err is not None


def test_scrub_reports_a_rewrite_it_could_not_complete(tmp_checkpoint_dir):
    # Readable file, unwritable dir: the temp-file write fails and the error
    # must surface for the forget warning to carry; the original survives.
    path = _seed_serialize_log()
    path.parent.chmod(0o500)
    try:
        scrubbed, err = store.scrub_serialize_log()
    finally:
        path.parent.chmod(0o700)
    assert scrubbed == 0
    assert err is not None
    assert CANARY in path.read_text(encoding="utf-8")


# ---- the audit reports what it can prove ----------------------------------


def test_audit_reports_backend_log_store(tmp_checkpoint_dir):
    _seed_backend_log()
    _write_checkpoint()
    result = privacy.audit_project(project_dir=PROJECT)
    assert result["backend_log"]["present"] is True
    assert result["backend_log"]["age_days"] is not None


def test_audit_reports_backend_log_absent(tmp_checkpoint_dir):
    _write_checkpoint()
    result = privacy.audit_project(project_dir=PROJECT)
    assert result["backend_log"]["present"] is False


def test_render_shows_the_backend_log_line(capsys):
    from daimon_briefing import render
    render.render_privacy_audit([{
        "slug": "-p-616-logs", "surfaces_scanned": 1, "zero_surfaces": False,
        "findings": [], "informational": [], "unscannable": [],
        "cache": {}, "windsurf": {},
        "backend_log": {"present": True, "age_days": 0.5},
    }])
    out = capsys.readouterr().out
    assert "backend stderr log: present" in out
    assert "wholesale on forget" in out
