"""A new project is known before its first checkpoint, and an unwritable store
says so (#1560).

Invariants under test:
  I1  a project whose bucket exists is known (listing, `request open --to`).
  I2  a failed write names its cause: disabled / project unknown / storage not
      writable (path and errno), and storage-unwritable has its own exit code.
"""

import errno
import os
import pathlib
import sys

import pytest

from daimon_briefing import (amendments, cli, config, identity, refutations,
                             relations, requests, store, trust)
from daimon_briefing.surfaces import Writer

pytestmark = pytest.mark.usefixtures("attended")

NEW = "/p/brand-new"
OTHER = "/p/other-sender"
LEGACY_TEXT = "daemon disabled, project unknown, or ledger unwritable"

needs_perms = pytest.mark.skipif(
    sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="a mode bit stops no write on Windows or for root")


@pytest.fixture
def readonly_store(tmp_checkpoint_dir):
    """The checkpoint dir exists and cannot be written (EACCES)."""
    tmp_checkpoint_dir.mkdir(parents=True, exist_ok=True)
    tmp_checkpoint_dir.chmod(0o555)
    yield tmp_checkpoint_dir
    tmp_checkpoint_dir.chmod(0o755)


def _slug(path):
    return store.bucket_of(path)


def _open(capsys, *extra, to="somewhere", project=OTHER):
    rc = cli.main(["request", "open", f"--to={to}", "--ask", "do a thing",
                   "--why", "because", "--project", project, *extra])
    out = capsys.readouterr()
    return rc, out.out, out.err


# ---- I1: identity registration and "known" -------------------------------

def test_register_identity_creates_bucket_and_root_and_nothing_else(
        tmp_checkpoint_dir):
    assert store.register_identity(NEW) is not None
    bucket = tmp_checkpoint_dir / _slug(NEW)
    assert sorted(p.name for p in bucket.iterdir()) == ["root"]
    assert not list(tmp_checkpoint_dir.glob("*.json"))


def test_register_identity_under_the_kill_switch_creates_nothing(
        tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    assert store.register_identity(NEW) is None
    assert not tmp_checkpoint_dir.exists() or not any(tmp_checkpoint_dir.iterdir())


@needs_perms
def test_register_identity_on_an_unwritable_store_never_raises(
        readonly_store):
    assert store.register_identity(NEW) is None


def test_a_bucket_without_a_checkpoint_is_listed_with_no_checkpoint(
        tmp_checkpoint_dir):
    store.register_identity(NEW)
    rows = [b for b in store.list_buckets() if b["slug"] == _slug(NEW)]
    assert len(rows) == 1
    assert rows[0]["checkpoint"] is None
    assert rows[0]["pointer"] is False


def test_projects_prints_a_new_project_as_no_checkpoint_yet(
        tmp_checkpoint_dir, capsys):
    store.register_identity(NEW)
    assert cli.main(["projects", "--project", NEW]) == 0
    out = capsys.readouterr().out
    assert _slug(NEW) in out
    assert "(no checkpoint yet)" in out
    assert "no project buckets yet" not in out


def test_projects_json_marks_the_checkpointless_bucket(
        tmp_checkpoint_dir, capsys):
    import json
    store.register_identity(NEW)
    assert cli.main(["projects", "--json", "--project", NEW]) == 0
    rows = json.loads(capsys.readouterr().out)
    (row,) = [r for r in rows if r["slug"] == _slug(NEW)]
    assert row["checkpointed"] is False
    assert row["topic"] is None


def test_request_open_into_a_pointerless_bucket_is_not_refused(
        tmp_checkpoint_dir, capsys):
    store.register_identity(NEW)
    rc, out, err = _open(capsys, to=_slug(NEW))
    assert rc == 0, out + err
    assert "never serialized" not in out
    assert "has no bucket on this machine" not in out


def test_request_open_by_short_name_reaches_a_pointerless_bucket(
        tmp_checkpoint_dir, capsys):
    store.register_identity(NEW)
    rc, out, err = _open(capsys, to="brand-new")
    assert rc == 0, out + err
    assert "never serialized" not in out


def test_a_truly_unknown_recipient_is_still_refused(
        tmp_checkpoint_dir, capsys):
    rc, out, _ = _open(capsys, to="-no-such-bucket")
    assert rc == 1
    assert "no daimon bucket named" in out


# ---- I2: the cause of a failed write ---------------------------------------

@needs_perms
def test_request_open_on_an_unwritable_store_names_path_and_errno(
        readonly_store, capsys):
    rc, out, err = _open(capsys, "--anyway")
    assert rc == cli.EXIT_STORAGE_UNWRITABLE, err
    lines = [ln for ln in err.splitlines() if ln.strip()]
    assert len(lines) == 1 and lines[0].startswith("error: ")
    assert str(readonly_store) in lines[0]
    assert f"errno {errno.EACCES}" in lines[0]
    assert "Traceback" not in err
    assert LEGACY_TEXT not in out + err


def test_an_eperm_from_a_sandbox_reaches_the_message(
        tmp_checkpoint_dir, capsys, monkeypatch):
    tmp_checkpoint_dir.mkdir(parents=True)
    real = pathlib.Path.mkdir

    def deny(self, *a, **k):
        if str(self).startswith(str(tmp_checkpoint_dir)) and self != tmp_checkpoint_dir:
            raise PermissionError(errno.EPERM, "Operation not permitted",
                                  str(self))
        return real(self, *a, **k)

    monkeypatch.setattr(pathlib.Path, "mkdir", deny)
    rc, out, err = _open(capsys, "--anyway")
    assert rc == cli.EXIT_STORAGE_UNWRITABLE, err
    assert f"errno {errno.EPERM}" in err
    assert "Operation not permitted" in err


def test_request_open_with_an_unknown_project_names_the_project(
        tmp_checkpoint_dir, capsys, monkeypatch):
    monkeypatch.setattr(requests, "_path", lambda *a, **k: None)
    rc, out, err = _open(capsys, "--anyway")
    assert rc == 1
    assert "project unknown" in out
    assert "storage not writable" not in out + err
    assert "disabled" not in out


def test_request_open_when_disabled_names_the_kill_switch(
        tmp_checkpoint_dir, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    rc, out, err = _open(capsys, "--anyway")
    assert rc == 1
    assert "DAIMON_DISABLE" in out
    assert "storage not writable" not in out + err


@needs_perms
def test_write_checkpoint_on_an_unwritable_store_is_one_error_line(
        readonly_store, capsys, monkeypatch, sample_checkpoint):
    import io
    import json
    monkeypatch.setattr(sys, "stdin",
                        io.StringIO(json.dumps(sample_checkpoint)))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", NEW)
    rc = cli.main(["write-checkpoint"])
    err = capsys.readouterr().err
    assert rc == cli.EXIT_STORAGE_UNWRITABLE, err
    lines = [ln for ln in err.splitlines() if ln.strip()]
    assert len(lines) == 1 and lines[0].startswith("error: ")
    assert str(readonly_store) in lines[0] and f"errno {errno.EACCES}" in lines[0]
    assert "Traceback" not in err


def test_a_refused_birth_rename_is_storage_unwritable_not_a_claim_failure(
        tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import storage
    stage = tmp_checkpoint_dir / ".birth" / "x"
    stage.mkdir(parents=True)

    def refuse(src, dst):
        raise PermissionError(errno.EPERM, "Operation not permitted", str(dst))

    monkeypatch.setattr(os, "rename", refuse)
    with pytest.raises(storage.StorageUnwritable) as got:
        identity._publish(stage, tmp_checkpoint_dir / "-p-x")
    assert got.value.errno == errno.EPERM


def test_claim_failed_is_only_for_every_name_held(tmp_checkpoint_dir):
    assert issubclass(identity.BucketClaimFailed, Exception)
    assert not issubclass(identity.BucketClaimFailed, OSError)


# ---- the ledger family shares one typed outcome ----------------------------

def _family():
    return [
        pytest.param(lambda **k: requests.append(
            {"event": "opened"}, writer=Writer.HUMAN, **k), id="requests"),
        pytest.param(lambda **k: refutations.append(
            {"event": "asserted"}, writer=Writer.HUMAN, **k),
            id="refutations"),
        pytest.param(lambda **k: amendments.append(
            {"event": "proposed"}, writer=Writer.HUMAN, **k),
            id="amendments"),
        pytest.param(lambda **k: relations._append(
            {"event": "proposed"}, writer=Writer.HUMAN, **k),
            id="relations"),
        pytest.param(lambda **k: trust.append(
            {"event": "quarantined"}, writer=Writer.HUMAN, **k), id="trust"),
        pytest.param(lambda **k: store.append_event_outcome(
            "", "active", note="x", kind="handoff", source="cli",
            writer=Writer.HUMAN, **k), id="events-handoff"),
    ]


@needs_perms
@pytest.mark.parametrize("call", _family())
def test_every_appender_says_unwritable_with_path_and_errno(
        call, readonly_store):
    from daimon_briefing import storage
    out = call(project_dir=NEW)
    assert out.status is storage.Status.UNWRITABLE
    assert not out
    assert str(readonly_store) in str(out.error)
    assert out.error.errno == errno.EACCES


@pytest.mark.parametrize("call", _family())
def test_every_appender_says_disabled(call, tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import storage
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    assert call(project_dir=NEW).status is storage.Status.DISABLED


@pytest.mark.parametrize("call", _family())
def test_every_appender_says_unknown_project(
        call, tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import storage
    for mod in (requests, refutations, amendments, relations, trust, store):
        for name in ("_path", "_events_path"):
            if hasattr(mod, name):
                monkeypatch.setattr(mod, name, lambda *a, **k: None)
    assert call(project_dir=NEW).status is storage.Status.UNKNOWN_PROJECT


def test_a_landed_write_is_ok_and_truthy(tmp_checkpoint_dir):
    from daimon_briefing import storage
    out = requests.append({"event": "opened"}, project_dir=NEW,
                          writer=Writer.HUMAN)
    assert out.status is storage.Status.OK and out


def test_no_module_still_carries_the_legacy_guess():
    import pathlib
    root = pathlib.Path(config.__file__).parent
    hits = [p.name for p in root.rglob("*.py")
            if "project unknown, or" in p.read_text(encoding="utf-8")]
    assert hits == []


# ---- daimon status ---------------------------------------------------------

def test_status_reports_a_writable_store_and_leaves_no_probe_file(
        tmp_checkpoint_dir, capsys):
    tmp_checkpoint_dir.mkdir(parents=True)
    before = sorted(p.name for p in tmp_checkpoint_dir.iterdir())
    cli.main(["status", "--project", NEW])
    out = capsys.readouterr().out
    assert "store writable: yes" in out
    assert sorted(p.name for p in tmp_checkpoint_dir.iterdir()) == before


@needs_perms
def test_status_reports_an_unwritable_store(readonly_store, capsys):
    cli.main(["status", "--project", NEW])
    out = capsys.readouterr().out
    assert "store writable: no" in out
    assert str(readonly_store) in out and f"errno {errno.EACCES}" in out


# ---- the pieces -------------------------------------------------------------

def test_storage_unwritable_message_names_path_errno_and_reason():
    from daimon_briefing import storage
    err = storage.StorageUnwritable("/s/ck", errno.EPERM, "Operation not permitted")
    assert str(err) == ("storage not writable: /s/ck "
                        "(errno 1: Operation not permitted)")
    assert "errno unknown" in str(storage.StorageUnwritable("/s", None))
    assert storage.unwritable(err, "/other") is err
    plain = storage.unwritable(PermissionError(errno.EACCES, "no", "/f"), "/d")
    assert plain.filename == "/f" and plain.errno == errno.EACCES
    assert storage.unwritable(OSError(), "/d").filename == "/d"


def test_an_outcome_raises_its_typed_error_or_the_callers_own(tmp_path):
    from daimon_briefing import storage
    storage.OK.raise_for(ValueError, "thing")
    with pytest.raises(ValueError, match="thing not written: project unknown"):
        storage.UNKNOWN_PROJECT.raise_for(ValueError, "thing")
    with pytest.raises(ValueError, match="DAIMON_DISABLE"):
        storage.DISABLED.raise_for(ValueError, "thing")
    with pytest.raises(ValueError, match="daimon status"):
        storage.SKIPPED.raise_for(ValueError, "thing")
    failed = storage.failed(PermissionError(errno.EACCES, "no", "/f"), "/d")
    with pytest.raises(storage.StorageUnwritable):
        failed.raise_for(ValueError, "thing")


def test_the_probe_checks_the_nearest_existing_ancestor(tmp_path):
    from daimon_briefing import storage
    assert storage.probe(tmp_path / "not" / "yet" / "there") is None
    assert not [p for p in tmp_path.iterdir()]


def test_the_probe_reports_a_refused_create(tmp_path, monkeypatch):
    from daimon_briefing import storage

    def deny(*a, **k):
        raise PermissionError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(os, "open", deny)
    err = storage.probe(tmp_path)
    assert err.errno == errno.EPERM and err.filename == str(tmp_path)


def test_register_project_verb_is_silent_and_exits_0(
        tmp_checkpoint_dir, capsys):
    assert cli.main(["register-project", "--project", NEW]) == 0
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", "")
    assert (tmp_checkpoint_dir / _slug(NEW) / "root").is_file()


def test_register_project_says_so_once_when_every_name_is_held(
        tmp_checkpoint_dir, capsys, monkeypatch):
    def held(project):
        raise identity.BucketClaimFailed("every name is held")

    monkeypatch.setattr(store, "register_identity", held)
    assert cli.main(["register-project", "--project", NEW]) == 2
    assert capsys.readouterr().err == "error: every name is held\n"


def test_register_project_never_blocks_on_an_unresolvable_project(
        tmp_checkpoint_dir, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no project")

    monkeypatch.setattr(cli, "_resolve_project", boom)
    assert cli.main(["register-project"]) == 0


@needs_perms
def test_handoff_on_an_unwritable_store_is_the_storage_error(
        readonly_store, capsys):
    rc = cli.main(["handoff", "ship it", "--project", NEW])
    err = capsys.readouterr().err
    assert rc == cli.EXIT_STORAGE_UNWRITABLE
    assert err.startswith("error: storage not writable: ")


def test_handoff_when_disabled_names_the_kill_switch(
        tmp_checkpoint_dir, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    assert cli.main(["handoff", "ship it", "--project", NEW]) == 1
    assert "DAIMON_DISABLE" in capsys.readouterr().err
    assert cli.main(["handoff", "--clear", "--project", NEW]) == 1
    assert "DAIMON_DISABLE" in capsys.readouterr().err


def test_log_when_disabled_names_the_kill_switch(
        tmp_checkpoint_dir, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    assert cli.main(["log", "--text", "x", "--kind", "note",
                     "--project", NEW]) == 1
    assert "event not written: daimon is disabled" in capsys.readouterr().out


@needs_perms
def test_log_on_an_unwritable_store_is_the_storage_error(
        readonly_store, capsys):
    rc = cli.main(["log", "--text", "x", "--kind", "note", "--project", NEW])
    assert rc == cli.EXIT_STORAGE_UNWRITABLE
    assert "storage not writable" in capsys.readouterr().err


def test_a_checkpointless_bucket_is_named_by_its_root_folder(
        tmp_checkpoint_dir):
    from daimon_briefing import view
    store.register_identity(NEW)
    (row,) = [b for b in view.projects(None) if b.slug == _slug(NEW)]
    assert row.name == "brand-new" and row.checkpointed is False
    (tmp_checkpoint_dir / _slug(NEW) / "root").unlink()
    (row,) = [b for b in view.projects(None) if b.slug == _slug(NEW)]
    assert row.name is None


def test_the_project_listing_shows_checkpointless_projects_to_a_tenant_only_for_itself(
        tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import view
    store.register_identity(NEW)
    store.register_identity(OTHER)
    monkeypatch.setenv("DAIMON_TENANT_SCOPED", "1")
    assert view.buckets(_slug(NEW)) == (_slug(NEW),)


def test_the_hook_lib_registration_is_detached_and_fail_open(
        tmp_path, monkeypatch):
    hook_dir = pathlib.Path(__file__).resolve().parents[2] / "hook"
    monkeypatch.syspath_prepend(str(hook_dir))
    import _daimon_hook_lib as lib
    assert lib.register_project(None, "/p/x") is None
    seen = {}

    class Child:
        pass

    def popen(argv, **kw):
        seen.update(argv=argv, **kw)
        return Child()

    monkeypatch.setattr(lib.subprocess, "Popen", popen)
    assert isinstance(lib.register_project("daimon", "/p/x", "codex"), Child)
    assert seen["argv"] == ["daimon", "register-project"]
    assert seen["start_new_session"] is True
    assert seen["env"]["DAIMON_CAPTURE_HOST"] == "codex"
    assert "timeout" not in seen

    def missing(*a, **k):
        raise FileNotFoundError("daimon")

    monkeypatch.setattr(lib.subprocess, "Popen", missing)
    assert lib.register_project("daimon", "/p/x") is None


def test_status_survives_a_probe_that_raises(tmp_checkpoint_dir, capsys,
                                             monkeypatch):
    from daimon_briefing import storage

    def boom(path):
        raise RuntimeError("probe")

    monkeypatch.setattr(storage, "probe", boom)
    assert cli.main(["status", "--project", NEW, "--json"]) in (0, 1)
    import json
    out = json.loads(capsys.readouterr().out)
    assert out["store"]["writable"] is False
    assert out["store"]["reason"] == "probe failed"


def test_register_identity_swallows_a_store_that_refuses_the_claim(
        tmp_checkpoint_dir, monkeypatch):
    def refuse(project):
        raise PermissionError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(identity, "claim", refuse)
    assert store.register_identity(NEW) is None


def test_a_status_without_a_store_fact_renders_no_store_line():
    from daimon_briefing import render
    assert render.status._store_line({}) == ""


def test_a_tombstone_status_is_skipped_not_written(tmp_checkpoint_dir):
    from daimon_briefing import storage
    out = store.append_event_outcome(
        "i-1", "forgotten:abc", project_dir=NEW, source="cli",
        writer=Writer.HUMAN)
    assert out.status is storage.Status.SKIPPED


def test_a_bucket_that_vanishes_mid_listing_is_not_listed(
        tmp_checkpoint_dir, monkeypatch):
    ghost = tmp_checkpoint_dir / _slug(NEW)
    monkeypatch.setattr(store, "bucket_dirs",
                        lambda: store.BucketDirs((ghost,), ()))
    assert store.list_buckets() == []


# ---- the remaining event writers ---------------------------------------------

def _loop(project=NEW):
    from daimon_briefing import loops
    return loops.open_loop(project, "write the thing", source="cli-tty")


def _an_item(sample_checkpoint):
    import copy
    cp = copy.deepcopy(sample_checkpoint)
    store.write_checkpoint("S1", cp, project_dir=NEW, writer=Writer.HUMAN)
    return cp["working_context"]["open_questions"][0]["id"]


def test_resolve_on_an_unwritable_store_is_the_storage_error(
        tmp_checkpoint_dir, capsys, monkeypatch, sample_checkpoint):
    from daimon_briefing import storage
    iid = _an_item(sample_checkpoint)
    refused = storage.failed(
        PermissionError(errno.EACCES, "Permission denied", "/ck/x"), "/ck")
    monkeypatch.setattr(store, "write_event_outcome",
                        lambda *a, **k: (refused, ""))
    rc = cli.main(["resolve", iid, "--status", "resolved", "--project", NEW])
    assert rc == cli.EXIT_STORAGE_UNWRITABLE
    assert "storage not writable: /ck/x" in capsys.readouterr().err


@needs_perms
def test_loops_on_an_unwritable_store_raise_the_storage_error(
        readonly_store):
    from daimon_briefing import loops, storage
    with pytest.raises(storage.StorageUnwritable):
        loops.open_loop(NEW, "write the thing", source="cli-tty")


def test_write_event_outcome_names_each_cause(tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import storage
    ok, event_id = store.write_event_outcome(
        "i-1", "resolved", project_dir=NEW, source="cli", writer=Writer.HUMAN)
    assert ok and event_id
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    off, none = store.write_event_outcome(
        "i-1", "resolved", project_dir=NEW, source="cli", writer=Writer.HUMAN)
    assert off.status is storage.Status.DISABLED and none == ""
    assert store.write_event("i-1", "resolved", project_dir=NEW, source="cli",
                             writer=Writer.HUMAN) == ""


def test_resolve_when_disabled_names_the_kill_switch(
        tmp_checkpoint_dir, capsys, monkeypatch, sample_checkpoint):
    iid = _an_item(sample_checkpoint)
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    assert cli.main(["resolve", iid, "--status", "resolved",
                     "--project", NEW]) == 1
    assert "DAIMON_DISABLE" in capsys.readouterr().out


def test_a_loop_when_disabled_says_why(tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import loops
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    with pytest.raises(loops.LoopNotRecorded, match="DAIMON_DISABLE"):
        _loop()


def test_reverify_names_why_the_event_was_not_written(
        tmp_checkpoint_dir, capsys, monkeypatch, sample_checkpoint):
    from daimon_briefing import storage
    iid = _an_item(sample_checkpoint)
    store.append_event(iid, "resolved", project_dir=NEW, source="cli",
                       writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", NEW)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(store, "append_event_outcome",
                        lambda *a, **k: storage.UNKNOWN_PROJECT)
    assert cli.main(["reverify", iid, "--evidence", "checked it"]) == 1
    assert "event not written: project unknown" in capsys.readouterr().out
    refused = storage.failed(PermissionError(errno.EACCES, "no", "/ck/x"), "/ck")
    monkeypatch.setattr(store, "append_event_outcome",
                        lambda *a, **k: refused)
    assert cli.main(["reverify", iid, "--evidence", "checked it"]) == \
        cli.EXIT_STORAGE_UNWRITABLE
    capsys.readouterr()


def test_an_ok_outcome_has_no_cause_and_the_probe_ignores_a_stuck_unlink(
        tmp_path, monkeypatch):
    from daimon_briefing import storage
    assert storage.OK.cause == ""

    def stuck(path):
        raise OSError(errno.EBUSY, "busy")

    monkeypatch.setattr(os, "unlink", stuck)
    assert storage.probe(tmp_path) is None
