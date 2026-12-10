"""A verdict can be pinned to the version of the request the person saw.

`expected_version` is the `updated_event_id` the host read on the record. The
write boundary refuses a stale pin with `RequestMoved` and writes nothing; the
fold, which every writer meets, ignores a stale pinned row with the reason
`expectation_moved`, whichever bucket holds it and whichever order the files
are read in. A caller that passes no pin is unchanged.
"""

import itertools
import json

import pytest

from daimon_briefing import requests, store
from daimon_briefing.surfaces import Writer

SENDER = "/p/pin-sender"
RECIPIENT = "/p/pin-recipient"
ELSEWHERE = "/p/pin-elsewhere"
ASK = "check the retry budget"
WHY = "it blocks the release"
OTHER_VERSION = "b" * 32
VERBS = ("accept", "reject", "needs_info", "suppress", "done")


@pytest.fixture(autouse=True)
def _own_project(monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", RECIPIENT)


def _call(verb, q_id, project, **kw):
    if verb == "done":
        return requests.done(q_id, channel="cli-tty", evidence="shipped",
                             project_dir=project, **kw)
    return getattr(requests, verb)(q_id, channel="cli-tty",
                                   project_dir=project, **kw)


def _ledger_bytes(project):
    path = requests._path(project)
    return path.read_bytes() if path is not None and path.exists() else b""


@pytest.fixture
def offered(tmp_checkpoint_dir):
    return requests.open_request(
        to=store.project_slug(RECIPIENT), ask=ASK, why=WHY,
        channel="cli-agent", project_dir=SENDER)


def _seen(q_id):
    """The version a host read from the inbox."""
    return requests.recipient_join(project_dir=RECIPIENT)[q_id][
        "updated_event_id"]


def _moved_by_sender(q_id):
    requests.revise(q_id, channel="cli-agent", ask="a different ask",
                    project_dir=SENDER)


def _record(q_id):
    return requests.recipient_join(project_dir=RECIPIENT)[q_id]


# ---- the write boundary ----------------------------------------------------


@pytest.mark.parametrize("verb", VERBS)
def test_a_stale_pin_raises_request_moved_and_writes_nothing(offered, verb):
    seen = _seen(offered)
    _moved_by_sender(offered)
    before = _ledger_bytes(RECIPIENT)
    with pytest.raises(requests.RequestMoved) as raised:
        _call(verb, offered, RECIPIENT, expected_version=seen)
    moved = raised.value
    assert isinstance(moved, requests.RequestError)
    assert moved.request_id == offered
    assert moved.expected_version == seen
    assert moved.current_version == _seen(offered) != seen
    assert moved.current_state == "open"
    assert moved.current_revision == 1
    assert _ledger_bytes(RECIPIENT) == before


@pytest.mark.parametrize("verb", VERBS)
def test_a_pin_at_the_current_version_lands_and_says_so(offered, verb):
    _seen_before_write = _seen(offered)
    event_id = _call(verb, offered, RECIPIENT,
                     expected_version=_seen_before_write)
    record = _record(offered)
    assert record["row_effects"][event_id]["effect"] == "landed"
    row = [r for r in requests.events(project_dir=RECIPIENT)
           if r["event_id"] == event_id][0]
    assert row["expected_version"] == _seen_before_write


def test_an_unpinned_row_carries_no_pin_key(offered):
    requests.accept(offered, channel="cli-tty", project_dir=RECIPIENT)
    (row,) = requests.events(project_dir=RECIPIENT)
    assert "expected_version" not in row


@pytest.mark.parametrize("bad", [5, "abc", "A" * 32, "", "a" * 31, "g" * 32])
@pytest.mark.parametrize("verb", VERBS)
def test_a_malformed_pin_is_a_plain_refusal_that_writes_nothing(
        offered, verb, bad):
    before = _ledger_bytes(RECIPIENT)
    with pytest.raises(requests.RequestError) as raised:
        _call(verb, offered, RECIPIENT, expected_version=bad)
    assert not isinstance(raised.value, requests.RequestMoved)
    assert _ledger_bytes(RECIPIENT) == before


@pytest.mark.parametrize("verb", VERBS)
def test_a_pin_on_a_request_with_no_version_is_refused(
        tmp_checkpoint_dir, verb):
    q_id = requests.open_request(
        to=store.project_slug(RECIPIENT), ask=ASK, why=WHY,
        channel="cli-agent", project_dir=RECIPIENT)
    path = requests._path(RECIPIENT)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    for row in rows:
        row.pop("event_id")
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert requests.get(q_id, project_dir=RECIPIENT)["updated_event_id"] is None
    before = path.read_bytes()
    with pytest.raises(requests.RequestError, match="no version") as raised:
        _call(verb, q_id, RECIPIENT, expected_version="a" * 32)
    assert not isinstance(raised.value, requests.RequestMoved)
    assert path.read_bytes() == before


def test_a_stale_pin_on_a_self_addressed_ask_is_judged_too(
        tmp_checkpoint_dir):
    q_id = requests.open_request(
        to=store.project_slug(SENDER), ask=ASK, why=WHY,
        channel="cli-agent", project_dir=SENDER)
    seen = requests.get(q_id, project_dir=SENDER)["updated_event_id"]
    requests.accept(q_id, channel="cli-tty", project_dir=SENDER)
    before = _ledger_bytes(SENDER)
    with pytest.raises(requests.RequestMoved) as raised:
        requests.needs_info(q_id, channel="cli-tty", project_dir=SENDER,
                            expected_version=seen)
    assert raised.value.current_state == "accepted"
    assert _ledger_bytes(SENDER) == before


@pytest.mark.parametrize("verb", VERBS)
def test_a_person_deciding_from_a_third_bucket_is_pinned_on_the_joined_record(
        offered, verb):
    seen = _seen(offered)
    _moved_by_sender(offered)
    before = _ledger_bytes(ELSEWHERE)
    with pytest.raises(requests.RequestMoved) as raised:
        _call(verb, offered, ELSEWHERE, expected_version=seen)
    assert raised.value.current_state == "open"
    assert _ledger_bytes(ELSEWHERE) == before
    current = requests.sent_record(offered, project_dir=SENDER)[
        "updated_event_id"]
    event_id = _call(verb, offered, ELSEWHERE, expected_version=current)
    assert event_id


def test_a_pin_on_an_id_nobody_sent_is_still_unknown(tmp_checkpoint_dir):
    with pytest.raises(requests.RequestError, match="unknown request"):
        requests.accept("q-" + "0123456789ab", channel="cli-tty",
                        project_dir=RECIPIENT, expected_version="a" * 32)


def test_the_two_perspectives_agree_on_the_version(offered):
    requests.accept(offered, channel="cli-tty", project_dir=RECIPIENT)
    assert (requests.sent_record(offered, project_dir=SENDER)[
        "updated_event_id"] == _seen(offered))


def test_a_pending_claim_moves_the_version_that_state_and_revision_miss(
        offered):
    seen = _seen(offered)
    requests.done(offered, channel="cli-agent", evidence="shipped",
                  project_dir=RECIPIENT)
    record = _record(offered)
    assert record["state"] == "open" and record["revision"] == 0
    with pytest.raises(requests.RequestMoved):
        requests.accept(offered, channel="cli-tty", project_dir=RECIPIENT,
                        expected_version=seen)


def test_an_agent_accept_under_a_ruling_carries_and_honours_the_pin(
        offered, monkeypatch):
    seen = _seen(offered)
    _moved_by_sender(offered)
    monkeypatch.setattr(
        requests, "_resolve_covering_ruling",
        lambda sender, kind, project_dir: ("r-synthetic", "0" * 64))
    monkeypatch.setattr(requests, "_covered_by_policy",
                        lambda *a, **k: True)
    before = _ledger_bytes(RECIPIENT)
    with pytest.raises(requests.RequestMoved):
        requests.accept(offered, channel="cli-agent", project_dir=RECIPIENT,
                        expected_version=seen)
    assert _ledger_bytes(RECIPIENT) == before
    current = _seen(offered)
    event_id = requests.accept(offered, channel="cli-agent",
                               project_dir=RECIPIENT, expected_version=current)
    row = [r for r in requests.events(project_dir=RECIPIENT)
           if r["event_id"] == event_id][0]
    assert row["expected_version"] == current
    assert row["under_ruling"] == "r-synthetic"


# ---- the fold ---------------------------------------------------------------


def _self_ask():
    return requests.open_request(
        to=store.project_slug(SENDER), ask=ASK, why=WHY,
        channel="cli-agent", project_dir=SENDER)


def _pinned_row(event, q_id, version, order_after, channel="cli-tty"):
    row = requests._stamp(event, q_id, channel, now_ns=order_after)
    row["expected_version"] = version
    if event == "done":
        row["evidence"] = "shipped"
    return row


def _last_order(project):
    return max(requests._row_order(r) for r in requests.events(project))


def test_a_stale_pinned_row_written_straight_through_append_is_ignored(
        tmp_checkpoint_dir):
    q_id = _self_ask()
    seen = requests.get(q_id, project_dir=SENDER)["updated_event_id"]
    requests.accept(q_id, channel="cli-tty", project_dir=SENDER)
    row = _pinned_row("needs_info", q_id, seen,
                      _last_order(SENDER) + 1000)
    assert requests.append(row, project_dir=SENDER, writer=Writer.HUMAN)
    record = requests.get(q_id, project_dir=SENDER)
    assert record["state"] == "accepted"
    effect = record["row_effects"][row["event_id"]]
    assert effect["effect"] == "ignored"
    assert effect["reason"] == "expectation_moved"
    assert "read it again" in requests.effect_line(q_id, effect)


@pytest.mark.parametrize("verb_event", ["accepted", "rejected", "needs_info",
                                        "suppressed", "done"])
def test_every_pinned_event_is_ignored_when_stale(tmp_checkpoint_dir,
                                                  verb_event):
    q_id = _self_ask()
    seen = requests.get(q_id, project_dir=SENDER)["updated_event_id"]
    requests.revise(q_id, channel="cli-agent", ask="changed",
                    project_dir=SENDER)
    row = _pinned_row(verb_event, q_id, seen, _last_order(SENDER) + 1000)
    requests.append(row, project_dir=SENDER, writer=Writer.HUMAN)
    record = requests.get(q_id, project_dir=SENDER)
    assert record["row_effects"][row["event_id"]]["reason"] == \
        "expectation_moved"
    assert record["state"] == "open" and record["suppressed"] is False


def test_a_pinned_row_at_the_current_version_lands(tmp_checkpoint_dir):
    q_id = _self_ask()
    seen = requests.get(q_id, project_dir=SENDER)["updated_event_id"]
    row = _pinned_row("needs_info", q_id, seen, _last_order(SENDER) + 1000)
    requests.append(row, project_dir=SENDER, writer=Writer.HUMAN)
    record = requests.get(q_id, project_dir=SENDER)
    assert record["state"] == "needs-info"
    assert record["updated_event_id"] == row["event_id"]


def test_an_ignored_pinned_row_does_not_move_the_version(tmp_checkpoint_dir):
    q_id = _self_ask()
    requests.accept(q_id, channel="cli-tty", project_dir=SENDER)
    before = requests.get(q_id, project_dir=SENDER)
    row = _pinned_row("needs_info", q_id, OTHER_VERSION,
                      _last_order(SENDER) + 1000)
    requests.append(row, project_dir=SENDER, writer=Writer.HUMAN)
    after = requests.get(q_id, project_dir=SENDER)
    assert after["updated_event_id"] == before["updated_event_id"]
    assert after["updated_order"] == before["updated_order"]
    assert after["history_count"] == before["history_count"]


def test_a_pin_never_widens_what_a_row_may_do(tmp_checkpoint_dir):
    q_id = _self_ask()
    seen = requests.get(q_id, project_dir=SENDER)["updated_event_id"]
    row = _pinned_row("accepted", q_id, seen, _last_order(SENDER) + 1000,
                      channel="cli-agent")
    requests.append(row, project_dir=SENDER, writer=Writer.HUMAN)
    record = requests.get(q_id, project_dir=SENDER)
    assert record["state"] == "open"
    assert record["row_effects"][row["event_id"]]["reason"] == \
        "needs_human_channel"


def test_the_fold_is_identical_for_every_physical_order_of_the_rows(
        tmp_checkpoint_dir):
    q_id = _self_ask()
    seen = requests.get(q_id, project_dir=SENDER)["updated_event_id"]
    requests.accept(q_id, channel="cli-tty", project_dir=SENDER)
    base = _last_order(SENDER)
    stale = _pinned_row("needs_info", q_id, seen, base + 1000)
    requests.append(stale, project_dir=SENDER, writer=Writer.HUMAN)
    rows = requests.events(project_dir=SENDER)
    assert len(rows) == 3
    results = set()
    for perm in itertools.permutations(rows):
        stamped = [dict(r, _origin_slug="") for r in perm]
        folded = requests.fold(stamped, requests.fold_inputs(
            stamped, perspective=requests.Perspective.LOCAL,
            project_dir=SENDER))
        record = folded[q_id]
        results.add(json.dumps(
            {k: record[k] for k in ("state", "updated_event_id",
                                    "history_count", "row_effects")},
            sort_keys=True))
    assert len(results) == 1
    (only,) = results
    assert json.loads(only)["state"] == "accepted"
    assert "expectation_moved" in only


def test_unpinned_rows_fold_exactly_as_before(tmp_checkpoint_dir):
    q_id = _self_ask()
    requests.accept(q_id, channel="cli-tty", project_dir=SENDER)
    requests.needs_info(q_id, channel="cli-tty", project_dir=SENDER)
    assert requests.get(q_id, project_dir=SENDER)["state"] == "needs-info"


def test_the_reason_is_in_the_closed_table_as_an_ignored_effect():
    effect, line = requests._EFFECT_REASONS["expectation_moved"]
    assert effect == requests.EFFECT_IGNORED
    assert "{id}" in line


def test_the_predicate_is_the_one_both_layers_ask():
    assert requests.version_holds({"updated_event_id": "a" * 32}, "a" * 32)
    assert not requests.version_holds({"updated_event_id": "a" * 32},
                                      "b" * 32)
    assert not requests.version_holds({"updated_event_id": None}, "")
    assert not requests.version_holds({"updated_event_id": None}, None)
    assert not requests.version_holds({"updated_event_id": ""}, "")


def test_a_pin_is_refused_when_no_ledger_resolves_the_request(
        offered, monkeypatch):
    """A person deciding from a third bucket, with the origin ledger no
    longer provable by the time the pin is judged: there is nothing to check
    the pin against, so nothing is written."""
    real = requests._origin_bucket
    calls = []

    def origin_once(*a, **k):
        calls.append(1)
        return real(*a, **k) if len(calls) == 1 else None

    monkeypatch.setattr(requests, "_origin_bucket", origin_once)
    before = _ledger_bytes(ELSEWHERE)
    with pytest.raises(requests.RequestError,
                       match="cannot verify the version") as raised:
        requests.accept(offered, channel="cli-tty", project_dir=ELSEWHERE,
                        expected_version="a" * 32)
    assert not isinstance(raised.value, requests.RequestMoved)
    assert _ledger_bytes(ELSEWHERE) == before
