"""A path daimon may not look at is never reported as absent, clean or done.

Real modes, restored in a `finally`. From Python 3.14 `Path.exists`,
`is_file` and `is_dir` answer False for such a path, and `glob` and the
`os.path` twins always did.
"""
import json
from contextlib import contextmanager
from pathlib import Path

import pytest

from daimon_briefing import (checks, cli, config, ledger_repair, normalize,
                             privacy, receipts, recall, refutations,
                             requests, storage, store, surfaces,
                             transport_ledger, view, worldcheck)
from daimon_briefing.store import chunk_cache
from daimon_briefing.surfaces import Writer

PROJECT = "/p/unreadable"
VALUE = "zqx canary rotate the signing key before the next deploy"
KEY = next(iter(normalize.content_keys(VALUE)))
NO_ACCESS = 0o000
NO_SEARCH = 0o400      # names can be listed, nothing under them can be stat-ed


@contextmanager
def _mode(path: Path, mode: int):
    old = path.stat().st_mode
    path.chmod(mode)
    try:
        yield
    finally:
        path.chmod(old)


@pytest.fixture
def bucket(tmp_checkpoint_dir):
    store.write_checkpoint("S1", {
        "session_id": "S1",
        "working_context": {"recent_decisions": [{"text": "a kept item"}]},
    }, project_dir=PROJECT, writer=Writer.HUMAN)
    return tmp_checkpoint_dir / store.bucket_of(PROJECT)


# ---- the owner ---------------------------------------------------------------

def test_presence_tells_the_three_answers_apart(tmp_path):
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "f").write_text("x")
    assert storage.presence(tmp_path / "d" / "f") is storage.Presence.PRESENT
    assert storage.presence(tmp_path / "gone") is storage.Presence.ABSENT
    assert storage.presence(tmp_path / "d" / "f" / "under-a-file") \
        is storage.Presence.ABSENT
    with _mode(tmp_path / "d", NO_ACCESS):
        assert storage.presence(tmp_path / "d" / "f") \
            is storage.Presence.UNREADABLE


@pytest.mark.parametrize("mode", [NO_ACCESS, NO_SEARCH])
def test_listing_never_drops_what_it_could_not_judge(tmp_path, mode):
    d = tmp_path / "d"
    d.mkdir()
    (d / "f").write_text("x")
    with _mode(d, mode):
        got = storage.listing(d)
    assert not got.files
    assert got.unjudged == ((d,) if mode == NO_ACCESS else (d / "f",))


def test_listing_keeps_a_dangling_link_and_a_missing_directory_is_empty(tmp_path):
    (tmp_path / "link").symlink_to(tmp_path / "nowhere")
    assert storage.listing(tmp_path).others == (tmp_path / "link",)
    assert storage.listing(tmp_path / "gone") == storage.Listing()


# ---- forget ------------------------------------------------------------------

def _scrub():
    got = store.scrub_content_key(KEY, project_dir=PROJECT)
    return got.reached


def _chunk_purge():
    return chunk_cache.purge_chunk_cache()[1] is None


def _windsurf_purge():
    return store.purge_windsurf_state()[1] is None


def _forget_set():
    return not store.forgotten_incomplete()


def _transport():
    return transport_ledger.forget_step(KEY, project_dir=PROJECT).reached


def _sidecars():
    got = ledger_repair.forget_quarantined_lines(KEY, project_dir=PROJECT)
    return not got.unreached


def _cache_dir(bucket):
    d = bucket.parent / ".chunk-cache"
    d.mkdir(exist_ok=True)
    (d / "a.json").write_text("{}")
    return d


def _windsurf_dir(bucket):
    d = config.windsurf_state_dir() / "transcripts"
    d.mkdir(parents=True, exist_ok=True)
    (d / "t.md").write_text(VALUE)
    return d


def _peers_dir(bucket):
    path = transport_ledger.ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("")
    return path.parent


# (what forget runs, the directory that gets locked, its mode)
FORGET = {
    "scrub, own bucket": (_scrub, lambda b: b, NO_ACCESS),
    "scrub, own bucket unsearchable": (_scrub, lambda b: b, NO_SEARCH),
    "scrub, checkpoint dir": (_scrub, lambda b: b.parent, NO_ACCESS),
    "forget set, checkpoint dir": (_forget_set, lambda b: b.parent, NO_ACCESS),
    "forget set, unsearchable": (_forget_set, lambda b: b.parent, NO_SEARCH),
    "quarantine sidecars": (_sidecars, lambda b: b, NO_ACCESS),
    "chunk cache": (_chunk_purge, _cache_dir, NO_ACCESS),
    "windsurf transcripts": (_windsurf_purge, _windsurf_dir, NO_ACCESS),
    "peers ledger": (_transport, _peers_dir, NO_ACCESS),
}


@pytest.mark.parametrize("case", FORGET)
def test_a_forget_that_could_not_look_does_not_say_done(bucket, case):
    forgets, locked, mode = FORGET[case]
    directory = locked(bucket)
    with _mode(directory, mode):
        assert forgets() is False


@pytest.mark.parametrize("case", FORGET)
def test_a_forget_over_a_merely_missing_path_is_done(tmp_checkpoint_dir, case):
    forgets = FORGET[case][0]
    assert forgets() is True


# ---- audit -------------------------------------------------------------------

def _recall_dir(bucket):
    d = config.recall_db().parent
    d.mkdir(parents=True, exist_ok=True)
    return d


AUDIT = {
    "own bucket unsearchable": (lambda b: b, NO_SEARCH),
    "chunk cache": (_cache_dir, NO_ACCESS),
    "windsurf transcripts": (_windsurf_dir, NO_ACCESS),
    "index directory": (_recall_dir, NO_ACCESS),
}


@pytest.mark.parametrize("case", AUDIT)
def test_an_audit_that_could_not_look_cannot_prove(bucket, monkeypatch, case):
    locked, mode = AUDIT[case]
    if case == "index directory":
        d = bucket.parent.parent / "index"
        monkeypatch.setenv("DAIMON_RECALL_DB", str(d / "recall.db"))
    with _mode(locked(bucket), mode):
        result = privacy.audit_project(project_dir=PROJECT)
    assert privacy.exit_code([result]) == 3, result["unscannable"]


@pytest.mark.parametrize("mode", [NO_ACCESS, NO_SEARCH])
def test_an_audit_of_all_projects_that_could_not_list_cannot_prove(bucket, mode):
    with _mode(bucket.parent, mode):
        results = privacy.audit_all()
    assert privacy.exit_code(results) == 3, results


def test_an_audit_whose_windsurf_walk_raises_cannot_prove(bucket, monkeypatch):
    def boom():
        raise OSError("walk failed")

    monkeypatch.setattr(store, "_windsurf_text_files", boom)
    result = privacy.audit_project(project_dir=PROJECT)
    assert str(config.windsurf_state_dir()) in result["unscannable"]
    assert privacy.exit_code([result]) == 3


def test_an_audit_does_not_count_a_cached_file_gone_before_its_stat(
        bucket, monkeypatch):
    cache = _cache_dir(bucket)
    real = storage.listing

    def listing(directory):
        got = real(directory)
        if Path(directory) != cache:
            return got
        return got._replace(files=(*got.files, cache / "already-reaped.json"))

    monkeypatch.setattr(storage, "listing", listing)
    result = privacy.audit_project(project_dir=PROJECT)
    on_disk = len([p for p in cache.iterdir() if p.is_file()])
    assert result["cache"]["entries"] == on_disk
    assert privacy.exit_code([result]) == 0, result["unscannable"]



# ---- readers -----------------------------------------------------------------

def test_a_locked_repo_file_is_not_called_missing(tmp_path):
    (tmp_path / "src" / "locked").mkdir(parents=True)
    (tmp_path / "src" / "locked" / "a.py").write_text("x")
    assert worldcheck._probe_path(tmp_path, "src/locked/a.py") == "EXISTS"
    with _mode(tmp_path / "src" / "locked", NO_ACCESS):
        assert worldcheck._probe_path(tmp_path, "src/locked/a.py") is None
    assert worldcheck._probe_path(tmp_path, "src/gone.py") == "MISSING"


def test_a_branch_in_locked_refs_is_not_called_missing(tmp_path):
    heads = tmp_path / ".git" / "refs" / "heads" / "topic"
    heads.mkdir(parents=True)
    (heads / "x").write_text("0" * 40)
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    assert worldcheck._probe_branch(tmp_path, "topic/x") == "EXISTS"
    with _mode(heads, NO_ACCESS):
        assert worldcheck._probe_branch(tmp_path, "topic/x") is None
    assert worldcheck._probe_branch(tmp_path, "topic/gone") == "MISSING"


def test_a_firing_log_behind_a_locked_dir_is_unreadable_not_absent(
        tmp_checkpoint_dir):
    path = Path(checks.log_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    assert checks._firing_summary(PROJECT).log_state == "absent"
    path.write_text("")
    with _mode(path.parent, NO_ACCESS):
        assert checks._firing_summary(PROJECT).log_state == "unreadable"


def test_repairing_a_locked_bucket_is_an_error_not_no_ledger(bucket):
    with _mode(bucket.parent, NO_ACCESS):
        got = ledger_repair.repair(project_dir=PROJECT, ledger="events.jsonl")
    assert got.outcome == "error", got


def test_verifying_a_receipt_it_cannot_reach_does_not_say_no_checkpoint(bucket):
    with _mode(bucket.parent, NO_ACCESS):
        code, lines = receipts._verify_receipt("S1")
    assert code == 2 and lines[0].startswith("unable to verify"), lines
    assert receipts._verify_receipt("S9")[1][0].startswith("no checkpoint")


def test_a_session_file_it_cannot_reach_is_not_missing(bucket):
    slug = bucket.name
    with _mode(bucket.parent, NO_ACCESS):
        assert view._session_state("S1", slug) == "torn"
        assert view.bucket_exists(slug, slug)
    assert view._session_state("S9", slug) == "missing"
    assert not view.bucket_exists("-p-nowhere", None)


def test_a_locked_bucket_is_still_a_sender_to_read(bucket):
    (bucket / "requests.jsonl").write_text("")
    with _mode(bucket, NO_ACCESS):
        assert bucket.name in requests._bucket_slugs()


def test_a_transcript_it_cannot_reach_is_not_gone(tmp_path):
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "t.jsonl").write_text("{}")
    with _mode(locked, NO_ACCESS):
        assert storage.may_exist(locked / "t.jsonl")
    assert not storage.may_exist(tmp_path / "gone.jsonl")
    assert not storage.may_exist("")


def test_the_index_fingerprint_sees_past_a_locked_bucket(tmp_checkpoint_dir):
    for project in ("/p/aaa", "/p/zzz"):
        store.append_events(
            [{"item_ref": "d-000001", "status": "resolved", "kind": "x",
              "source": "test"}], project_dir=project, writer=store.Writer.HUMAN)
    # whichever the walk meets first is the one locked
    mine = {store.bucket_of("/p/aaa"), store.bucket_of("/p/zzz")}
    first, last = [p for p in config.checkpoint_dir().iterdir() if p.name in mine]
    with _mode(first, NO_ACCESS):
        before = recall._fingerprint()
        with (last / "events.jsonl").open("a") as handle:
            handle.write(json.dumps({"item_ref": "d-000002"}) + "\n")
        assert recall._fingerprint() != before


# ---- paths that name nothing -------------------------------------------------

def test_a_path_that_names_nothing_is_absent():
    assert storage.presence("a\0b") is storage.Presence.ABSENT
    assert not storage.may_exist("a\0b")


@pytest.mark.parametrize("winerror, expected", [
    (123, storage.Presence.ABSENT),        # no file can have this name
    (21, storage.Presence.UNREADABLE),     # the drive is not ready
    (1921, storage.Presence.UNREADABLE),   # a link loop, like ELOOP
])
def test_the_windows_errors_are_told_apart(monkeypatch, winerror, expected):
    def stat(path):
        error = OSError(22, "windows")
        error.winerror = winerror
        raise error

    with monkeypatch.context() as patched:
        patched.setattr(storage.os, "stat", stat)
        seen = storage.presence("whatever")
    assert seen is expected


# ---- the real verbs ----------------------------------------------------------

def _locked_ledger(tmp_path, bucket, ledger):
    """`ledger` of the bucket as a link into a folder the test then locks, so
    that one ledger cannot be looked at and the rest of the bucket can."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    row = {field: VALUE for field in surfaces.scalar_prose_fields(ledger)}
    (elsewhere / ledger).write_text(json.dumps(row) + "\n", encoding="utf-8")
    (bucket / ledger).symlink_to(elsewhere / ledger)
    return elsewhere


@pytest.fixture
def forgettable(tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_MODEL_CROSS_PROJECT", "1")
    store.write_checkpoint("S1", {
        "session_id": "S1",
        "working_context": {"recent_decisions": [{"text": VALUE}]},
    }, project_dir=PROJECT, writer=Writer.HUMAN)
    return tmp_checkpoint_dir / store.bucket_of(PROJECT)


@pytest.mark.parametrize("ledger", ["amendments.jsonl", "requests.jsonl",
                                    "refutations.jsonl"])
def test_forget_reports_a_ledger_it_cannot_look_at(tmp_path, capsys,
                                                   forgettable, ledger):
    elsewhere = _locked_ledger(tmp_path, forgettable, ledger)
    with _mode(elsewhere, NO_ACCESS):
        code = cli.main(["forget", VALUE, "--project", PROJECT])
    out = capsys.readouterr().out
    assert code == 4, out
    assert f"unreached: {ledger}" in out


def test_forget_does_nothing_while_the_trust_ledger_cannot_be_looked_at(
        tmp_path, capsys, forgettable):
    elsewhere = _locked_ledger(tmp_path, forgettable, "trust.jsonl")
    with _mode(elsewhere, NO_ACCESS):
        code = cli.main(["forget", VALUE, "--project", PROJECT])
    assert code == 1
    assert "the trust ledger cannot be read" in capsys.readouterr().out
    assert VALUE in (config.checkpoint_dir() / "S1.json").read_text(encoding="utf-8")


def test_an_unreadable_tombstone_file_grants_nothing(tmp_path,
                                                     tmp_checkpoint_dir):
    store.ensure_bucket(PROJECT)
    path = refutations._tombstone_path(PROJECT)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / path.name).write_text(json.dumps({
        "sender": "a", "to": "b", "kind": "info", "verb": "open",
        "by": "agent", "ruling_id": "r", "policy_sha256": "s",
        "active_from": 1, "active_until": 2}) + "\n", encoding="utf-8")
    path.symlink_to(elsewhere / path.name)
    assert len(refutations.request_policy_history(project_dir=PROJECT)) == 1
    with _mode(elsewhere, NO_ACCESS):
        assert refutations.request_policy_history(
            project_dir=PROJECT) == frozenset()


def test_heal_tries_a_transcript_it_cannot_read_once_and_says_why(
        tmp_path, capsys, attended):
    folder = tmp_path / "locked"
    folder.mkdir()
    path = folder / "S-1.jsonl"
    path.write_text("{}\n")
    log = config.log_dir() / "serialize.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(
        "2026-08-01T00:00:00Z session-end: spawned serialize for S-1 "
        f"(reason: exit, project: /p/A) (transcript: {path})\n"
        f"error: boom (transcript: {path}) after 3s\n", encoding="utf-8")
    with _mode(folder, NO_ACCESS):
        codes = [cli.main(["heal", "--all"]) for _ in range(3)]
    text = log.read_text(encoding="utf-8")
    assert codes == [1, 0, 0]
    assert "transcript cannot be read (PermissionError)" in text
    assert "not found" not in text
    assert text.count("retry serialize for S-1") == 1
