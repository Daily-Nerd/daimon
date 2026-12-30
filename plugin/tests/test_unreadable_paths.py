"""A path daimon may not look at is never reported as absent, clean or done.

Real modes, restored in a `finally`. From Python 3.14 `Path.exists`,
`is_file` and `is_dir` answer False for such a path, and `glob` and the
`os.path` twins always did.
"""
from contextlib import contextmanager
from pathlib import Path

import pytest

from daimon_briefing import (config, ledger_repair, normalize, privacy,
                             storage, store, transport_ledger)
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

