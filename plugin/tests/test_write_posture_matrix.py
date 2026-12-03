"""Every ledger x every health state x every writer class (#1132 PR 10b,
D10.9, write half).

The ledger is damaged with plain bytes where bytes can express the state
(torn tail, garbage line, undecodable byte) and with the `jsonl._read_bytes`
seam where they cannot (a transient failure, an OS error). The expected
postures are the human copy of R2.3 in `test_write_posture_registry`, applied
by hand here, never read off the registry. Each cell is asserted twice: the
posture `jsonl.posture` resolves, and what the real writer of that ledger
does with it (written, refused, or skipped).
"""

import errno
import json

import pytest

from daimon_briefing import (amendments, config, jsonl, refutations,
                             relations, requests, store, trust)
from daimon_briefing.surfaces import WritePosture as W
from daimon_briefing.surfaces import Writer
from tests.test_write_posture_registry import EXPECTED as REGISTRY_EXPECTED

_H = REGISTRY_EXPECTED["events.jsonl"][Writer.HUMAN]
# The registry test's table covers the bucket ledgers; the sidecar, the own
# team tombstones and the cure-only policy tombstones are added here.
EXPECTED = {
    **REGISTRY_EXPECTED,
    "events.quarantined-lines": {Writer.HUMAN: _H},
    "tombstones.jsonl": {Writer.HUMAN: (W.PROCEED, W.PROCEED, W.PROCEED)},
    "quarantines.jsonl": {Writer.HUMAN: (W.PROCEED, W.PROCEED, W.PROCEED)},
}

PROJECT = "/p/write-matrix"
GOOD = json.dumps({"item_ref": "i-1", "status": "resolved",
                   "ts": "2026-10-01T00:00:00Z"}).encode() + b"\n"

# state -> (how to damage the ledger, the column index it lands in or None for
# PROCEED-always)
STATES = {
    "absent": (None, None),
    "ok": ("ok", None),
    "degraded-torn": ("torn", 0),
    "transient": ("transient", 1),
    "garbage": ("garbage", 2),
    "undecodable": ("undecodable", 2),
    "os-error": ("oserror", 2),
}


TEAM_LEDGERS = ("tombstones.jsonl", "quarantines.jsonl")


@pytest.fixture(autouse=True)
def _team_grant(monkeypatch):
    """The env grant routes PROJECT into a fake sidecar clone (a `.git` entry
    is all the router looks for): `local` is never a publish target for a
    quarantine, so its ledger needs a clone to land in."""
    monkeypatch.setenv("DAIMON_TEAM_PROJECT", "squad/matrix")


def _path(name):
    if name in TEAM_LEDGERS:
        if name == "quarantines.jsonl":
            (config.team_dir() / "r1" / ".git").mkdir(parents=True,
                                                      exist_ok=True)
        [adir] = store._own_team_dirs(PROJECT)
        adir.mkdir(parents=True, exist_ok=True)
        return adir / name
    d = config.checkpoint_dir() / store.project_slug(PROJECT)
    d.mkdir(parents=True, exist_ok=True)
    return d / name


def _damage(monkeypatch, path, how):
    if how is None:
        return
    if how == "ok":
        path.write_bytes(GOOD)
    elif how == "torn":
        path.write_bytes(GOOD + b'{"torn": ')
    elif how == "garbage":
        path.write_bytes(GOOD + b"<<<<<<< conflict\n")
    elif how == "undecodable":
        path.write_bytes(GOOD + b'{"a": "\xff"}\n')
    elif how in ("transient", "oserror"):
        path.write_bytes(GOOD)
        code = errno.EAGAIN if how == "transient" else errno.EACCES
        real = jsonl._read_bytes

        def fake(p):
            if p == path:
                raise OSError(code, "injected")
            return real(p)
        monkeypatch.setattr(jsonl, "_read_bytes", fake)
        monkeypatch.setattr(jsonl.time, "sleep", lambda _s: None)


# Real-writer cells where the capped reader, not the posture, decides.
CAPPED_READER_REFUSES = {"garbage", "undecodable", "transient", "os-error"}


def _expected(name, writer, index):
    if writer is Writer.CURE or index is None:
        return W.PROCEED
    return EXPECTED[name][writer][index]


# One real writer per ledger: (callable(writer) -> bool "row landed").
ROW = {"event": "proposed", "item_id": "o-aaaaaaaaaaaa"}
QROW = {"version": 1, "ts": "2026-10-09T12:00:00Z", "order": 1,
        "event_id": "e" * 32, "quarantine_id": "tr-0123456789ab",
        "kind": "decision", "value_key": "0123456789abcdef", "state": "active",
        "author": "ada"}


def _writers():
    return {
        "events.jsonl": lambda w: store.append_event(
            "o-1", "resolved", project_dir=PROJECT, source="cli", writer=w),
        "trust.jsonl": lambda w: trust.append(
            dict(ROW), project_dir=PROJECT, writer=w),
        "refutations.jsonl": lambda w: refutations.append(
            dict(ROW), project_dir=PROJECT, writer=w),
        "amendments.jsonl": lambda w: amendments.append(
            dict(ROW), project_dir=PROJECT, writer=w),
        "requests.jsonl": lambda w: requests.append(
            dict(ROW), project_dir=PROJECT, writer=w),
        "relations.jsonl": lambda w: relations._append(
            dict(ROW), project_dir=PROJECT, writer=w),
        # The two counters take no writer: EMITTER is their only class.
        "verification.jsonl": lambda w: store.append_verification(
            "o-1", "quote", "missed", project_dir=PROJECT),
        "worldcheck-outcomes.jsonl": lambda w: store.append_world_outcomes(
            [("o-1", "pr-state", "confirmed", "a" * 64)], project_dir=PROJECT),
        "forget-hits.jsonl": lambda w: store.record_forget_hits(
            [{"text": "a value"}], project_dir=PROJECT),
        # The own team sidecar: PROCEED in every state by the registry, but
        # `publish_tombstone` also reads it through the capped reader, and a
        # ledger it cannot prove is a failure, never re-appended as absent.
        "tombstones.jsonl": lambda w: bool(store.publish_tombstone(
            "f" * 64, project_dir=PROJECT)),
        # The same for the published quarantine ledger (PR 13).
        "quarantines.jsonl": lambda w: bool(store.publish_quarantine(
            [QROW], project_dir=PROJECT)),
    }


# The cure-only policy tombstones declare no column: CURE is the only class.
CELLS = [(name, state, writer)
         for name in sorted([*EXPECTED, "request_policy_tombstones.jsonl"])
         for state in STATES
         for writer in list(EXPECTED.get(name, {})) + [Writer.CURE]]


@pytest.mark.parametrize("name,state,writer", CELLS)
def test_the_posture_of_every_cell(tmp_checkpoint_dir, monkeypatch,
                                   name, state, writer):
    how, index = STATES[state]
    path = _path(name)
    _damage(monkeypatch, path, how)
    got = jsonl.posture(path, name, writer)
    assert got.write is _expected(name, writer, index), (name, state, writer)


# The two counters take no writer (EMITTER is their only class), so a CURE
# real-writer row does not exist for them.
COUNTERS = {"verification.jsonl", "worldcheck-outcomes.jsonl",
            "forget-hits.jsonl"}


@pytest.mark.parametrize("name,state,writer", [
    c for c in CELLS
    if c[0] in _writers() and not (c[0] in COUNTERS and c[2] is Writer.CURE)])
def test_the_real_writer_does_what_its_posture_says(
        tmp_checkpoint_dir, monkeypatch, name, state, writer):
    if name in TEAM_LEDGERS:
        monkeypatch.setenv("DAIMON_TEAM", "1")
        monkeypatch.setenv("DAIMON_AUTHOR", "Ada")
    how, index = STATES[state]
    path = _path(name)
    _damage(monkeypatch, path, how)
    before = path.read_bytes() if path.exists() else b""
    posture = _expected(name, writer, index)
    write = _writers()[name]
    if name in COUNTERS:
        # Counters: the only class is EMITTER, so judge them as one.
        assert writer is Writer.EMITTER
    if name in TEAM_LEDGERS and state in CAPPED_READER_REFUSES:
        posture = W.SKIP  # not a posture: the capped reader's failure
    with jsonl.surface_refusals():
        if posture is W.REFUSE and writer is not Writer.CURE:
            with pytest.raises(jsonl.Refused):
                write(writer)
            landed = False
        else:
            landed = bool(write(writer))
    after = path.read_bytes() if path.exists() else b""
    if posture is W.PROCEED:
        assert landed and len(after) > len(before), (name, state, writer)
    else:
        assert not landed and after == before, (name, state, writer)


def test_a_cure_writes_every_ledger_in_every_state():
    cure = [c for c in CELLS if c[2] is Writer.CURE]
    assert {c[0] for c in cure} >= set(EXPECTED) | {
        "request_policy_tombstones.jsonl"}
    for name, state, _w in cure:
        assert _expected(name, Writer.CURE, STATES[state][1]) is W.PROCEED


def test_the_matrix_is_not_vacuous():
    assert len(CELLS) >= 180
    # Every ledger the registry declares for writes appears, and the cure-only
    # policy tombstones beside them.
    assert {c[0] for c in CELLS} == set(EXPECTED) | {
        "request_policy_tombstones.jsonl"}
    # And every state and every declared class.
    assert {c[1] for c in CELLS} == set(STATES)
    # INGEST has no bucket ledger: its one ledger is the machine ledger, whose
    # every state is pinned in test_transport_ledger.
    assert {c[2] for c in CELLS} | {Writer.INGEST} == set(Writer)
