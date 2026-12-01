"""#694 PR 2 deliverable 5: combined scan-cost measurement, with a stated
budget, for the composer + panel + stamp `daimon brief` now performs.

The inbox/panel scans every bucket's requests.jsonl (`requests._bucket_slugs`
via `recipient_join`), and PR 3's stale derivation will scan each rendered
card's session pointers (cap 3, D3) in the SAME brief cycle. PR 3 is not
built here, so this measures what PR 2 actually adds to a brief — the
composer scan, the panel's cap/sort, and the post-print surfaced stamp — over
a realistic multi-bucket store, and folds in a STAND-IN per-card read of the
same SHAPE the future stale scan will cost (one `store.list_buckets()` call
per rendered card, capped at 3), so the budget is not measuring a rosier
feature than the one that will actually ship once PR 3 lands.

#766 slice 5 folds `pending.queue` and `pending.foreign_counts` into this
SAME measurement too: `daimon brief` now pays both fleet-wide scans in the
same cycle as the panel scan above, and each already has its own isolated
budget test below — this one is what a real brief actually costs when every
scan it triggers runs together, not the sum of the isolated numbers.
"""
import time
from collections import Counter

from daimon_briefing import (jsonl, pending, refutations, requests, store,
                             view)
from daimon_briefing.surfaces import Writer

RECIPIENT = "/p/scan-cost-recipient"
N_BUCKETS = 50          # "a realistic multi-bucket store" per the PR brief
N_ADDRESSED = 8         # buckets that actually address RECIPIENT


def _seed(n_buckets=N_BUCKETS, n_addressed=N_ADDRESSED):
    to = store.project_slug(RECIPIENT)
    for i in range(n_buckets):
        project_dir = f"/p/scan-cost-sender-{i}"
        store.write_checkpoint(f"S-scan-{i}", {
            "session_id": f"S-scan-{i}", "created": "2026-08-16T00:00:00Z",
            "working_context": {"recent_decisions": [
                {"text": "x", "trust": "inferred"}]},
        }, project_dir=project_dir, writer=Writer.HUMAN)
        slug = store.project_slug(project_dir)
        if i < n_addressed:
            requests.open_request(
                to=to, ask=f"ask {i} about the release", why="because",
                channel="cli-agent", project_dir=slug)
        else:
            # A bucket with SOME request traffic, none of it addressed to
            # RECIPIENT — the composer must still open and skim it, the same
            # cost profile as an unrelated project sending elsewhere.
            requests.open_request(
                to="-p-someone-else", ask=f"unrelated ask {i}", why="why",
                channel="cli-agent", project_dir=slug)


def _d3_shaped_stub_scan(rows) -> None:
    """Stand-in for PR 3's per-card session-pointer scan (D3), capped at 3,
    same SHAPE (one directory read per card). Not built here — folded in so
    this measurement does not understate what the feature costs once PR 3
    ships the real one."""
    for _row in rows[:3]:
        store.list_buckets()


def _count_ledger_reads(monkeypatch):
    """`jsonl.read` per file name, the one reader every ledger goes through
    (the same seam tests/test_view_judge.py counts). What a scan costs is how
    many ledger files it opens, which is the same on every machine."""
    reads = Counter()
    real = jsonl.read

    def counting(path, *a, **k):
        reads[path.name] += 1
        return real(path, *a, **k)

    monkeypatch.setattr(jsonl, "read", counting)
    return reads


def test_combined_brief_cost_has_the_algorithmic_shape_we_pin(
        tmp_checkpoint_dir, capsys, monkeypatch):
    """The combined pass is pinned by what it DOES, not by the clock: the
    wall-clock budget this test used to assert tripped on a CI runner at
    157ms against 150ms while the same branch measures ~83ms locally (the
    same class of flake the deep-ruling test below already moved off the
    clock; see also the structural bound in tests/test_why_cost.py, #1132
    PR 11a). The timing is still printed, and nothing asserts on it.

    Derived from the code, then measured: `pending.queue` takes one
    `view.judge` for the own bucket (before any lane runs) and its request
    lane asks `view.named_snapshots` for each DISTINCT sender bucket of the
    joined rows it masks, so at most 1 + N_ADDRESSED judges, and the 42
    buckets that address nobody are never judged. `inbox_renderable` and
    `foreign_counts` judge nothing. No part of the pass walks the bucket
    directory (`store.list_buckets`) except the D3 stand-in, once per
    rendered card, capped at 3."""
    _seed()
    judged = []
    real_judge = view.judge
    monkeypatch.setattr(
        view, "judge",
        lambda slug, **kw: judged.append(slug) or real_judge(slug, **kw))
    listed = []
    real_list = store.list_buckets
    monkeypatch.setattr(
        store, "list_buckets",
        lambda *a, **kw: listed.append(1) or real_list(*a, **kw))

    start = time.perf_counter()
    entry = requests.inbox_renderable(project_dir=RECIPIENT)
    for row in entry["rows"]:
        if requests.needs_surfaced_stamp(row):
            requests.stamp_surfaced(row["request_id"], project_dir=RECIPIENT)
    _d3_shaped_stub_scan(entry["rows"])
    stub_listings = len(listed)
    judged_before_decide = len(judged)
    # #766 slice 5: the count line's two fleet-wide reads ride in the SAME
    # brief cycle as the panel scan above.
    decide_result = pending.queue(project_dir=RECIPIENT)
    judged_by_decide = list(judged[judged_before_decide:])
    foreign_result = pending.foreign_counts(project_dir=RECIPIENT)
    elapsed_ms = (time.perf_counter() - start) * 1000

    assert entry["rows"], "measurement is void if nothing was addressed here"
    assert decide_result["rows"], "measurement is void if decide has nothing"
    assert foreign_result, "measurement is void if nothing waits elsewhere"
    with capsys.disabled():
        print(f"\n#694 PR 2 combined scan cost: {elapsed_ms:.2f}ms over "
              f"{N_BUCKETS} buckets ({N_ADDRESSED} addressed), "
              f"{len(judged)} judges, {len(listed)} bucket listings "
              f"(timing is not asserted)")
    # the panel scan judges nothing; the queue judges the own bucket and each
    # distinct addressing sender once; the foreign counts judge nothing
    assert judged_before_decide == 0
    assert len(judged_by_decide) <= 1 + N_ADDRESSED
    assert len(set(judged_by_decide)) == len(judged_by_decide), (
        "a bucket was judged twice in one queue call")
    assert len(judged) == len(judged_by_decide), (
        "foreign_counts must add no judge call")
    assert store.project_slug(RECIPIENT) in judged_by_decide
    # no bucket walk beyond the stand-in's own (<= 3 rendered cards)
    assert len(listed) == stub_listings <= 3


# The fix for the polarity bug: `daimon decide`'s request lane now sources
# from `requests.recipient_join` (see `pending._request_rows`) instead of
# the per-bucket `requests.records`, so it pays the same fleet-scan
# `_bucket_slugs` walks. On top of that, the append-order tiebreak
# (`pending._order_key`) reads each ADDRESSED bucket's `events()` a second
# time to seat the `seq` a foreign record has no local index for — one extra
# read per addressed bucket, not per fleet bucket.
#
#
# Pinned by COUNTING ledger reads, not by the clock. The request lane pays the
# fleet walk once per bucket (N_BUCKETS reads of requests.jsonl) plus the one
# extra read per ADDRESSED bucket for the `seq`: N_BUCKETS + N_ADDRESSED. A
# regression that re-read every bucket for `seq` would read 2 x N_BUCKETS. The
# 150ms budget this used to assert tripped on loaded CI runners against bytes
# that had not changed.
_DECIDE_REQUEST_READS = N_BUCKETS + N_ADDRESSED


def test_decide_queue_reads_each_request_ledger_once_plus_the_addressed_seq(
        tmp_checkpoint_dir, capsys, monkeypatch):
    _seed()
    reads = _count_ledger_reads(monkeypatch)
    start = time.perf_counter()
    result = pending.queue(project_dir=RECIPIENT)
    elapsed_ms = (time.perf_counter() - start) * 1000

    assert result["rows"], "measurement is void if nothing was addressed here"
    with capsys.disabled():
        print(f"\n#766 decide request-lane scan: {dict(reads)} over "
              f"{N_BUCKETS} buckets ({N_ADDRESSED} addressed), "
              f"{elapsed_ms:.2f}ms (timing is not asserted)")
    assert reads["requests.jsonl"] == _DECIDE_REQUEST_READS, (
        f"pending.queue read requests.jsonl {reads['requests.jsonl']} times; "
        f"one per bucket plus one per addressed bucket is "
        f"{_DECIDE_REQUEST_READS}")
    # nothing else grows faster than the fleet
    assert all(n <= 2 * N_BUCKETS + N_ADDRESSED for n in reads.values()), reads


# #766 slice 3: `pending.foreign_counts` reads every bucket's requests ledger
# in ONE fleet-wide pass (grouped by request_id, folded once per group) plus
# one direct read of refutations.jsonl and amendments.jsonl per foreign
# bucket — deliberately NOT `pending.queue(project_dir=foreign_slug)` called
# once per foreign project, which would each pay `recipient_join`'s own
# fleet scan and turn the whole thing O(N^2) (and it only gets worse as the
# fleet grows).
#
#
# Pinned by COUNTING ledger reads, not by the clock: the fleet-wide pass reads
# each bucket's requests.jsonl exactly once (N_BUCKETS) and each bucket's
# amendments ledger once. The O(N^2) shape this function exists to avoid, a
# `queue()` per foreign project, would read requests.jsonl about N_BUCKETS^2
# times. The 150ms budget this used to assert is a coin flip on a shared CI
# runner.
def test_foreign_counts_reads_each_bucket_ledger_once(tmp_checkpoint_dir,
                                                       capsys, monkeypatch):
    _seed()
    reads = _count_ledger_reads(monkeypatch)
    start = time.perf_counter()
    result = pending.foreign_counts(project_dir=RECIPIENT)
    elapsed_ms = (time.perf_counter() - start) * 1000

    assert result, "measurement is void if nothing waits elsewhere"
    with capsys.disabled():
        print(f"\n#766 slice 3 foreign-counts scan: {dict(reads)} over "
              f"{N_BUCKETS} buckets, {elapsed_ms:.2f}ms "
              f"(timing is not asserted)")
    assert reads["requests.jsonl"] == N_BUCKETS, (
        f"foreign_counts read requests.jsonl {reads['requests.jsonl']} times "
        f"over {N_BUCKETS} buckets; one fleet pass is exactly {N_BUCKETS}")
    assert reads["amendments.jsonl"] <= N_BUCKETS
    assert all(n <= 2 * N_BUCKETS + 2 for n in reads.values()), reads


# ---- #961 slice 4 review round 2 (H3): foreign_counts at 25 recipients x --
# ---- 200 rows of ruling ledger each --------------------------------------
#
# `_foreign_request_counts` resolves `refutations.request_policy_history`
# once per DISTINCT RECIPIENT among the asks it groups (cached in
# `policies_by_recipient`) — the fleet-scan shape above (`_seed`, N_BUCKETS
# senders x 1 recipient) never stresses that resolver's own cost, since it
# only ever has ONE recipient's ruling ledger to read, and that ledger has
# no revision depth at all. A first build of `request_policy_history` was
# O(n^2) in EACH ruling ledger's own row count; on a fleet with several
# recipients each carrying a deep, much-revised ruling this multiplies by
# the recipient count too. Measured at 425ms across 25 recipients x 200
# rows each before the fix — this is that exact
# shape, pinned so a regression back to the quadratic resolver fails this
# not only the isolated single-ledger test above.

_N_POLICY_RECIPIENTS = 25
_POLICY_ROWS_PER_RECIPIENT = 199  # + the founding row each = 200 total

# The linear bound is pinned by COUNTING fold steps, not by the clock.
# `foreign_counts` folds each recipient's ruling ledger through
# `refutations._fold_row` exactly TWICE: once in `request_policy_history`
# (this slice's resolver, one running state over one ordered pass) and once
# in `refutations.records` inside `_foreign_ledger_counts` (#766 slice 3's
# candidate-ruling tally over every other bucket, a separate lane that
# predates this slice). Two passes over 5,000 rows is 10,000 steps; the
# quadratic build re-folded every prefix of each ledger, n(n+1)/2 = 20,100
# steps per ledger, 502,500 across the fleet plus the tally's 5,000 — a gap
# no runner speed can blur. A THIRD pass would trip this too, and should:
# every linear read of a ruling ledger has to be accounted for here by name.
# The first cut of this test asserted 150ms and tripped on CI at 159ms and
# 280ms (55-80ms locally); a later sanity ceiling was a clock assert too, so
# the time is only printed now.
_POLICY_FOLD_PASSES = 2


def _seed_policy_recipients(n=_N_POLICY_RECIPIENTS,
                            rows_each=_POLICY_ROWS_PER_RECIPIENT):
    """`n` recipient projects, each addressed by its own sender bucket and
    each carrying its OWN `rows_each`-row-deep, much-revised ruling ledger —
    unrelated to the sender it happens to be covering, since only the READ
    cost of `request_policy_history` matters here, not whether the grant
    would ever actually authorize an accept."""
    for i in range(n):
        recipient_dir = f"/p/policy-scan-recipient-{i}"
        recipient_slug = store.project_slug(recipient_dir)
        sender_dir = f"/p/policy-scan-sender-{i}"
        store.write_checkpoint(f"S-policy-scan-{i}", {
            "session_id": f"S-policy-scan-{i}", "created": "2026-08-16T00:00:00Z",
            "working_context": {"recent_decisions": [
                {"text": "x", "trust": "inferred"}]},
        }, project_dir=sender_dir, writer=Writer.HUMAN)
        sender_slug = store.project_slug(sender_dir)
        requests.open_request(
            to=recipient_slug, ask=f"ask {i} about the release", why="because",
            channel="cli-agent", project_dir=sender_slug)
        ruling_id = refutations.assert_ruling(
            subject=f"policy scan cost {i}", verdict="agent may accept",
            scope="cross-project requests", evidence=["issue:961"],
            channel="cli-tty", ratified=True,
            request_policy={"sender": sender_slug, "kind": "work",
                            "verb": "accept", "by": "agent"},
            project_dir=recipient_dir)
        for j in range(rows_each):
            other = f"p-policy-scan-other-{i}" if j % 2 == 0 else sender_slug
            refutations.revise(
                ruling_id, channel="signed", evidence=["issue:961"],
                request_policy={"sender": other, "kind": "work",
                                "verb": "accept", "by": "agent"},
                ratified=True, project_dir=recipient_dir)


def test_foreign_counts_at_deep_ruling_ledgers_folds_each_row_once(
        tmp_checkpoint_dir, monkeypatch, capsys):
    _seed_policy_recipients()
    real_fold_row = refutations._fold_row
    steps = {"n": 0}

    def counting_fold_row(out, row):
        steps["n"] += 1
        return real_fold_row(out, row)

    monkeypatch.setattr(refutations, "_fold_row", counting_fold_row)
    start = time.perf_counter()
    result = pending.foreign_counts(project_dir="/p/policy-scan-viewer")
    elapsed_ms = (time.perf_counter() - start) * 1000

    assert len(result) == _N_POLICY_RECIPIENTS, (
        "measurement is void unless every recipient's ask was counted")
    rows_total = _N_POLICY_RECIPIENTS * (_POLICY_ROWS_PER_RECIPIENT + 1)
    quadratic = _N_POLICY_RECIPIENTS * (
        (_POLICY_ROWS_PER_RECIPIENT + 1) * (_POLICY_ROWS_PER_RECIPIENT + 2) // 2)
    with capsys.disabled():
        print(f"\n#961 slice 4 review round 2 (H3) foreign-counts at deep "
              f"ruling ledgers: {steps['n']} fold steps over "
              f"{_N_POLICY_RECIPIENTS} recipients x "
              f"{_POLICY_ROWS_PER_RECIPIENT + 1} rows each (linear = "
              f"{_POLICY_FOLD_PASSES} x {rows_total}, quadratic adds "
              f"{quadratic}), {elapsed_ms:.2f}ms (timing is not asserted)")
    assert steps["n"] == _POLICY_FOLD_PASSES * rows_total, (
        f"foreign_counts applied _fold_row {steps['n']} times over "
        f"{rows_total} ledger rows; {_POLICY_FOLD_PASSES} passes (the policy "
        f"history and the candidate tally) is the linear bound, and "
        f"{quadratic} is what the prefix re-fold this test guards against "
        f"would add")
