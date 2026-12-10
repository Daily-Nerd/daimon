"""A real race: a sender revises while a recipient's pinned verdict is written.

The two rows land in different buckets, each with its own lock, so no lock
can exclude the other. The fold decides by the stamped order, and the pin makes
the loser inert: the revise and the pinned verdict never both take effect.
Two processes, a barrier to start each round together, real ledgers.
"""

import itertools
import multiprocessing
import os
import random
import time


from daimon_briefing import requests, store

SENDER = "/p/race-sender"
RECIPIENT = "/p/race-recipient"
ROUNDS = int(os.environ.get("DAIMON_RACE_ROUNDS", "40"))


def _jitter(seed):
    time.sleep(random.Random(seed).random() / 1000)


def _sender(barrier, ids, seed, outcomes):
    """Each round ends in one allowed outcome, reported to the parent: the
    revise was written, or it was refused because the pinned verdict had
    already settled the request. Any other exception fails the child."""
    for n, q_id in enumerate(ids):
        barrier.wait(timeout=120)
        _jitter(seed + n)
        try:
            requests.revise(q_id, channel="cli-agent", ask="a different ask",
                            project_dir=SENDER)
            outcomes.put(("sender", q_id, "written"))
        except requests.RequestError:
            outcomes.put(("sender", q_id, "refused"))


def _recipient(barrier, ids, versions, seed, outcomes):
    for n, (q_id, version) in enumerate(zip(ids, versions)):
        barrier.wait(timeout=120)
        _jitter(seed + 7919 * n)
        verb = requests.accept if n % 2 == 0 else requests.reject
        try:
            verb(q_id, channel="cli-tty", project_dir=RECIPIENT,
                 expected_version=version)
            outcomes.put(("recipient", q_id, "written"))
        except requests.RequestMoved:
            outcomes.put(("recipient", q_id, "refused"))


def test_a_revise_and_a_pinned_verdict_never_both_take_effect(
        tmp_checkpoint_dir):
    ctx = multiprocessing.get_context("spawn")
    ids = [requests.open_request(
        to=store.project_slug(RECIPIENT), ask=f"check retry budget {n}",
        why="it blocks the release", channel="cli-agent",
        project_dir=SENDER) for n in range(ROUNDS)]
    versions = [requests.recipient_join(project_dir=RECIPIENT)[q][
        "updated_event_id"] for q in ids]
    barrier = ctx.Barrier(2)
    outcomes = ctx.Queue()
    procs = [ctx.Process(target=_sender, args=(barrier, ids, 1, outcomes)),
             ctx.Process(target=_recipient,
                         args=(barrier, ids, versions, 2, outcomes))]
    for proc in procs:
        proc.start()
    reported = []
    for _ in range(2 * ROUNDS):
        reported.append(outcomes.get(timeout=240))
    for proc in procs:
        proc.join(timeout=240)
        assert proc.exitcode == 0
    assert len(reported) == 2 * ROUNDS
    by_round = {}
    for who, q_id, what in reported:
        by_round.setdefault(q_id, {})[who] = what
    refused = {q for q, got in by_round.items()
               if got["recipient"] == "refused"}
    revise_refused = {q for q, got in by_round.items()
                      if got["sender"] == "refused"}

    joined = requests.recipient_join(project_dir=RECIPIENT)
    outcomes = {"revise_won": 0, "verdict_won": 0}
    for q_id in ids:
        record = joined[q_id]
        effects = record["row_effects"]
        verdict_rows = [r for r in requests.events(project_dir=RECIPIENT)
                        if r["request_id"] == q_id]
        landed_verdict = [r for r in verdict_rows
                          if effects[r["event_id"]]["effect"] == "landed"]
        revised = record["revision"] == 1
        assert not (revised and landed_verdict), (q_id, record["state"])
        if revised:
            outcomes["revise_won"] += 1
            assert record["state"] == "open"
            assert q_id not in revise_refused
            assert q_id in refused or all(
                effects[r["event_id"]]["reason"] == "expectation_moved"
                for r in verdict_rows)
        else:
            outcomes["verdict_won"] += 1
            assert len(landed_verdict) == 1
            assert q_id not in refused
            assert record["state"] in ("accepted", "rejected")
    assert sum(outcomes.values()) == ROUNDS


def test_two_pinned_verdicts_in_one_bucket_land_once(tmp_checkpoint_dir):
    """The same pin on two verdicts: the first in fold order lands and moves
    the version, so the second is ignored whatever order they were written."""
    q_id = requests.open_request(
        to=store.project_slug(RECIPIENT), ask="check the retry budget",
        why="it blocks the release", channel="cli-agent",
        project_dir=SENDER)
    seen = requests.recipient_join(project_dir=RECIPIENT)[q_id][
        "updated_event_id"]
    base = max(requests._row_order(r)
               for r in requests.events(project_dir=SENDER))
    rows = []
    for n, event in enumerate(("accepted", "needs_info")):
        row = requests._stamp(event, q_id, "cli-tty", now_ns=base + 1000 + n)
        row["expected_version"] = seen
        rows.append(row)
    for order in itertools.permutations(rows):
        for row in order:
            requests.append(dict(row), project_dir=RECIPIENT,
                            writer=requests.Writer.HUMAN)
        record = requests.recipient_join(project_dir=RECIPIENT)[q_id]
        assert record["state"] == "accepted"
        reasons = sorted(e["reason"] for e in record["row_effects"].values())
        assert "expectation_moved" in reasons
        path = requests._path(RECIPIENT)
        path.unlink()
