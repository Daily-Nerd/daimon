"""D1 slice 1: a ledger identity, and durability as a property of it.

A bucket ledger is named by its file name ("trust.jsonl"); a declared machine
ledger (one file under the checkpoint dir that belongs to no project) is named
by an identity the registry row declares ("peers-inbound"). Every consumer
that resolves a ledger by name (read posture, write posture, the cure hint,
repair) resolves it through the registry, so a ledger that is not a bucket
file never raises LookupError just for being one.

The first block pins what bucket ledgers do today and must keep doing. The
second block is the red half: a machine ledger resolves everywhere a bucket
ledger does. The third is durability: a ledger whose row says `durable` has
its file and its directory entries on stable storage before a write returns.
"""
import errno

import pytest

from daimon_briefing import jsonl, ledger_repair, surfaces, view
from daimon_briefing.jsonl import Health
from daimon_briefing.surfaces import ReadPosture, WritePosture, Writer

BUCKET_NAMES = (
    "events.jsonl", "refutations.jsonl", "amendments.jsonl", "requests.jsonl",
    "verification.jsonl", "worldcheck-outcomes.jsonl", "forget-hits.jsonl",
    "relations.jsonl", "trust.jsonl", "request_policy_tombstones.jsonl")

STATES = ("absent", "degraded", "transient", "unreadable")


# ---- pinned first: bucket ledgers behave exactly as before ----------------

def test_the_bucket_ledger_names_are_pinned_in_order():
    assert surfaces.bucket_ledger_names() == BUCKET_NAMES


@pytest.mark.parametrize("name", BUCKET_NAMES)
def test_a_bucket_ledger_resolves_to_its_registry_row_in_every_health_state(
        name):
    row = surfaces.bucket_ledger(name)
    for health in Health:
        assert view.posture(name, health) == surfaces.read_posture(
            row, health.value)
        if row.foreign_read:
            assert view.posture(name, health, foreign=True) == (
                surfaces.read_posture(row, health.value, foreign=True))


@pytest.mark.parametrize("name", BUCKET_NAMES)
def test_a_bucket_ledger_write_row_is_its_registry_row(name):
    assert surfaces.write_row(name) is surfaces.bucket_ledger(name)


def test_the_quarantine_sidecar_write_row_is_still_found_by_file_name():
    row = surfaces.write_row("events.quarantined-lines")
    assert row.shape == "checkpoints/{slug}/*.quarantined-lines"


def test_an_undeclared_name_still_raises_lookup_error_everywhere():
    with pytest.raises(LookupError):
        surfaces.bucket_ledger("nonesuch.jsonl")
    with pytest.raises(LookupError):
        surfaces.write_row("nonesuch.jsonl")
    with pytest.raises(LookupError):
        view.posture("nonesuch.jsonl", Health.OK)


def test_repair_names_resolve_to_the_declared_bucket_file_name():
    assert ledger_repair.declared_names() == BUCKET_NAMES
    assert ledger_repair.resolve_name("events") == "events.jsonl"
    assert ledger_repair.resolve_name("events.jsonl") == "events.jsonl"
    assert ledger_repair.resolve_name("nonesuch") is None


def test_a_bucket_ledger_hint_names_its_repair_verb():
    assert (surfaces.ledger_hint("trust.jsonl", "degraded")
            == "run: daimon trust repair")
    assert (surfaces.ledger_hint("events.jsonl", "degraded")
            == "run: daimon ledger repair events")


# ---- red: a declared machine ledger is a ledger identity ------------------

def test_no_bucket_ledger_is_durable():
    assert not any(surfaces.bucket_ledger(n).durable for n in BUCKET_NAMES)


@pytest.fixture
def machine(monkeypatch):
    row = surfaces.Surface(
        "checkpoints/.peers/inbound.jsonl", "x.ingest", True, "rewrite",
        "forget", ledger_id="peers-inbound", durable=True,
        read=(ReadPosture.OPEN, ReadPosture.NOTE, ReadPosture.CLOSED,
              ReadPosture.CLOSED),
        write=((Writer.EMITTER, (WritePosture.PROCEED, WritePosture.REFUSE,
                                 WritePosture.REFUSE)),))
    monkeypatch.setattr(surfaces, "SURFACES", surfaces.SURFACES + (row,))
    return row


def test_a_machine_ledger_resolves_by_its_declared_identity(machine):
    assert surfaces.ledger("peers-inbound") is machine
    assert surfaces.ledger("trust.jsonl") is surfaces.bucket_ledger(
        "trust.jsonl")
    with pytest.raises(LookupError):
        surfaces.ledger("nonesuch")


def test_a_machine_ledger_is_not_a_bucket_ledger(machine):
    """Every walk over `bucket_ledger_names` reads `checkpoints/{slug}/<name>`:
    a machine ledger in that list would be looked for in every bucket."""
    assert "peers-inbound" not in surfaces.bucket_ledger_names()
    assert "inbound.jsonl" not in surfaces.bucket_ledger_names()
    assert surfaces.bucket_ledger_names() == BUCKET_NAMES
    with pytest.raises(LookupError):
        surfaces.bucket_ledger("peers-inbound")
    with pytest.raises(LookupError):
        surfaces.bucket_ledger("inbound.jsonl")


def test_a_machine_ledger_resolves_its_read_posture_without_lookup_error(
        machine):
    got = {h: view.posture("peers-inbound", h) for h in Health}
    assert got[Health.OK] is ReadPosture.OPEN
    assert got[Health.DEGRADED] is ReadPosture.NOTE
    assert got[Health.TRANSIENT] is ReadPosture.CLOSED
    assert got[Health.UNREADABLE] is ReadPosture.CLOSED


def test_a_machine_ledger_resolves_its_write_posture_by_identity(
        machine, tmp_path):
    path = tmp_path / "inbound.jsonl"
    path.write_bytes(b'{"a": 1}\n{"torn\n')
    judged = jsonl.posture(path, "peers-inbound", Writer.EMITTER)
    assert judged.health is Health.DEGRADED
    assert judged.write is WritePosture.PROCEED
    assert judged.name == "peers-inbound"
    path.write_bytes(b'{"a": 1}\nnot json\n')
    assert jsonl.posture(path, "peers-inbound",
                         Writer.EMITTER).write is WritePosture.REFUSE


def test_a_machine_ledger_is_not_found_by_its_file_name(machine):
    with pytest.raises(LookupError):
        surfaces.write_row("inbound.jsonl")


def test_a_machine_ledger_refusal_names_the_repair_verb_by_identity(machine):
    refused = jsonl.Posture(Health.UNREADABLE, "garbage", 0,
                            WritePosture.REFUSE, "peers-inbound").refusal()
    assert str(refused) == ("peers-inbound is unreadable (garbage); "
                            "run: daimon ledger repair peers-inbound")
    assert (surfaces.ledger_hint("peers-inbound", "degraded")
            == "run: daimon ledger repair peers-inbound")


def test_a_machine_ledger_is_a_repair_name_by_identity(machine):
    assert ledger_repair.resolve_name("peers-inbound") == "peers-inbound"
    assert "peers-inbound" in ledger_repair.declared_names()
    assert ledger_repair.declared_names()[:len(BUCKET_NAMES)] == BUCKET_NAMES


def test_a_machine_ledger_lives_under_the_checkpoint_dir_not_a_bucket(
        machine, tmp_path):
    assert (surfaces.machine_ledger_path("peers-inbound", tmp_path)
            == tmp_path / ".peers" / "inbound.jsonl")
    with pytest.raises(LookupError):
        surfaces.machine_ledger_path("trust.jsonl", tmp_path)


def test_a_machine_ledger_shape_must_be_one_fixed_file_under_the_checkpoints(
        monkeypatch):
    bad = surfaces.Surface("checkpoints/{slug}/x.jsonl", "x.y", True,
                           "rewrite", "forget", ledger_id="bad")
    monkeypatch.setattr(surfaces, "SURFACES", surfaces.SURFACES + (bad,))
    with pytest.raises(ValueError, match="machine ledger"):
        surfaces.ledger("bad")


# ---- red: durability is honoured by every writer of the ledger ------------

@pytest.fixture
def synced(monkeypatch):
    calls = []
    monkeypatch.setattr(jsonl, "_sync_fd", lambda fd: calls.append(("fd", fd)))
    monkeypatch.setattr(jsonl, "_sync_dir",
                        lambda d: calls.append(("dir", d)))
    return calls


def test_a_durable_append_syncs_the_file_and_the_directory_it_created_it_in(
        tmp_path, synced):
    path = tmp_path / "inbound.jsonl"
    n = jsonl.append_lines(path, ['{"a":1}'], posture=WritePosture.PROCEED,
                           lock=False, durable=True)
    assert n == 1
    assert [kind for kind, _ in synced] == ["fd", "dir"]
    assert synced[1][1] == tmp_path


def test_a_durable_append_to_an_existing_file_syncs_only_the_file(
        tmp_path, synced):
    path = tmp_path / "inbound.jsonl"
    path.write_text('{"a":1}\n')
    jsonl.append_lines(path, ['{"b":2}'], posture=WritePosture.PROCEED,
                       lock=False, durable=True)
    assert [kind for kind, _ in synced] == ["fd"]


def test_a_non_durable_append_syncs_nothing(tmp_path, synced):
    jsonl.append_lines(tmp_path / "x.jsonl", ['{"a":1}'],
                       posture=WritePosture.PROCEED, lock=False)
    assert synced == []


def test_a_durable_append_that_fails_to_sync_raises_after_writing(
        tmp_path, monkeypatch):
    def boom(_fd):
        raise OSError(errno.EIO, "injected")
    monkeypatch.setattr(jsonl, "_sync_fd", boom)
    with pytest.raises(OSError):
        jsonl.append_lines(tmp_path / "x.jsonl", ['{"a":1}'],
                           posture=WritePosture.PROCEED, lock=False,
                           durable=True)


def test_a_refused_durable_append_syncs_nothing(tmp_path, synced):
    n = jsonl.append_lines(tmp_path / "x.jsonl", ['{"a":1}'],
                           posture=WritePosture.SKIP, lock=False,
                           durable=True)
    assert n == 0
    assert synced == []


def test_a_durable_replace_syncs_the_staged_file_then_the_directory(
        tmp_path, synced):
    path = tmp_path / "inbound.jsonl"
    path.write_text('{"a":1}\n')
    jsonl.replace(path, '{"b":2}\n', lock=False, durable=True)
    assert path.read_text() == '{"b":2}\n'
    assert [kind for kind, _ in synced] == ["fd", "dir"]
    assert synced[1][1] == tmp_path


def test_a_durable_rewrite_syncs_and_a_plain_one_does_not(tmp_path, synced):
    path = tmp_path / "inbound.jsonl"
    path.write_text('{"a":1}\n{"a":2}\n')
    dropped = jsonl.rewrite(
        path, lambda line, row: None if row["a"] == 1 else line,
        lock=False, durable=True)
    assert dropped == 1
    assert [kind for kind, _ in synced] == ["fd", "dir"]
    synced.clear()
    jsonl.rewrite(path, lambda line, row: None, lock=False)
    assert synced == []


def test_a_durable_stage_that_cannot_sync_leaves_the_old_file_and_no_temp(
        tmp_path, monkeypatch):
    path = tmp_path / "inbound.jsonl"
    path.write_text('{"a":1}\n')

    def boom(_fd):
        raise OSError(errno.EIO, "injected")
    monkeypatch.setattr(jsonl, "_sync_fd", boom)
    with pytest.raises(OSError):
        jsonl.replace(path, '{"b":2}\n', lock=False, durable=True)
    assert path.read_text() == '{"a":1}\n'
    assert [p.name for p in tmp_path.iterdir()] == ["inbound.jsonl"]


def test_durable_with_a_caller_supplied_stager_is_refused(tmp_path):
    """A custom stager cannot be made durable from here; saying `durable` and
    getting a plain write would be a promise nobody kept."""
    with pytest.raises(ValueError, match="durable"):
        jsonl.replace(tmp_path / "x.jsonl", "a\n", lock=False, durable=True,
                      write=lambda p, t: None)


def test_ensure_dir_durable_creates_and_syncs_the_parent_of_each_new_dir(
        tmp_path, synced):
    target = tmp_path / "a" / "b"
    jsonl.ensure_dir_durable(target)
    assert target.is_dir()
    assert synced == [("dir", tmp_path), ("dir", tmp_path / "a")]


def test_ensure_dir_durable_on_an_existing_dir_syncs_nothing(tmp_path, synced):
    jsonl.ensure_dir_durable(tmp_path)
    assert synced == []


def test_sync_fd_prefers_a_full_sync_where_the_platform_has_one(monkeypatch):
    seen = []

    class FakeFcntl:
        F_FULLFSYNC = 51

        @staticmethod
        def fcntl(fd, op):
            seen.append((fd, op))

    monkeypatch.setattr(jsonl, "_fcntl", FakeFcntl)
    monkeypatch.setattr(jsonl.os, "fsync",
                        lambda fd: seen.append(("fsync", fd)))
    jsonl._sync_fd(7)
    assert seen == [(7, 51)]


def test_sync_fd_falls_back_to_fsync_when_the_full_sync_is_unsupported(
        monkeypatch):
    seen = []

    class FakeFcntl:
        F_FULLFSYNC = 51

        @staticmethod
        def fcntl(fd, op):
            raise OSError(errno.ENOTSUP, "no full sync here")

    monkeypatch.setattr(jsonl, "_fcntl", FakeFcntl)
    monkeypatch.setattr(jsonl.os, "fsync",
                        lambda fd: seen.append(("fsync", fd)))
    jsonl._sync_fd(7)
    assert seen == [("fsync", 7)]


def test_sync_fd_uses_fsync_where_there_is_no_full_sync(monkeypatch):
    seen = []
    monkeypatch.setattr(jsonl, "_fcntl", None)
    monkeypatch.setattr(jsonl.os, "fsync",
                        lambda fd: seen.append(("fsync", fd)))
    jsonl._sync_fd(9)
    assert seen == [("fsync", 9)]


def test_sync_dir_opens_the_directory_and_syncs_it(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(jsonl, "_sync_fd", lambda fd: seen.append(fd))
    jsonl._sync_dir(tmp_path)
    assert len(seen) == 1 and isinstance(seen[0], int)


def test_sync_dir_is_a_no_op_where_a_directory_cannot_be_opened(
        tmp_path, monkeypatch):
    """Windows has no directory fsync: opening one is refused outright."""
    monkeypatch.setattr(jsonl.os, "name", "nt")
    seen = []
    monkeypatch.setattr(jsonl, "_sync_fd", lambda fd: seen.append(fd))
    jsonl._sync_dir(tmp_path)
    assert seen == []


def test_sync_fd_does_not_swallow_a_real_io_error_from_the_full_sync(
        monkeypatch):
    class FakeFcntl:
        F_FULLFSYNC = 51

        @staticmethod
        def fcntl(fd, op):
            raise OSError(errno.EIO, "disk")

    monkeypatch.setattr(jsonl, "_fcntl", FakeFcntl)
    with pytest.raises(OSError) as err:
        jsonl._sync_fd(7)
    assert err.value.errno == errno.EIO


def test_append_passes_durable_through_to_the_append(tmp_path, synced):
    jsonl.append(tmp_path / "x.jsonl", {"a": 1}, posture=WritePosture.PROCEED,
                 lock=False, durable=True)
    assert [kind for kind, _ in synced] == ["fd", "dir"]
