"""Cross-project request ledger (#694, PR 1 — the object).

A request is a record in the SENDER's bucket: an ask addressed to another
project by slug. Verdicts are human-only, rejection is sticky, revision is
capped, and forget reaches the prose by value. The join across buckets (the
inbox, the briefing panel, the surfaced stamps) is PR 2/3 — what ships here
is the object, its fold, and its deletion contract.
"""

import json
import time
from datetime import datetime, timedelta, timezone

import re

import pytest

from daimon_briefing import storage as _storage

from daimon_briefing import (authority, clock, config, normalize, pending, redact,
                             refutations, requests, store)

from ._fold import fold_rows
from ._prepared import FrozenClock
from daimon_briefing.surfaces import Writer

pytestmark = pytest.mark.usefixtures("attended")


def _iso(offset_seconds=0):
    return (datetime.now(timezone.utc)
            + timedelta(seconds=offset_seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _serialize(project_dir, session_id, created):
    store.write_checkpoint(session_id, {
        "session_id": session_id, "created": created,
        "working_context": {"recent_decisions": [
            {"text": "x", "trust": "inferred"}]},
    }, project_dir=project_dir, writer=Writer.HUMAN)


@pytest.fixture
def project(tmp_checkpoint_dir):
    # conftest's autouse fixture already isolates DAIMON_CHECKPOINT_DIR.
    return "/p/sender"


RECIPIENT = "-p-recipient"


@pytest.fixture(autouse=True)
def _own_project(monkeypatch):
    """The host names the project the CLI runs for, so `--project` naming it
    is the own bucket and a shell without a terminal answers it (#1223)."""
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/sender")
ASK = "review the retrieval bar proposal before Friday"
WHY = "it blocks the release note we owe the team"


def _open(project, *, channel="cli-agent", to=None, ask=ASK, why=WHY,
          **kwargs):
    # #1346: a request is decided by its recipient, so a test that opens an
    # ask and decides it from the same project models a SELF-addressed one
    # (one project holding both roles). A test about the two sides passes the
    # recipient's slug.
    to = store.project_slug(project) if to is None else to
    return requests.open_request(to=to, ask=ask, why=why, channel=channel,
                                 project_dir=project, **kwargs)


def _self_ask(project):
    """A SELF-addressed ask: one project holding both roles (#1346), the shape
    a test needs to open an ask and decide it from the same directory."""
    return requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY,
        channel="cli-agent", project_dir=project)


def _rows(project):
    path = (config.checkpoint_dir() / store.project_slug(project)
            / "requests.jsonl")
    return [json.loads(ln) for ln in
            path.read_text(encoding="utf-8").splitlines() if ln.strip()]


# ---- the object -----------------------------------------------------------


def test_open_lands_as_open_with_its_fields(project):
    q_id = _open(project, to=RECIPIENT, blocking=True, to_human=True,
                 evidence="issue:694")
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["to"] == RECIPIENT
    assert record["to_human"] is True
    assert record["blocking"] is True
    assert record["ask"] == ASK
    assert record["why"] == WHY
    assert record["evidence"] == "issue:694"
    assert record["opened_by"] == "agent"
    assert record["revision"] == 0
    assert record["suppressed"] is False


def test_open_records_the_sender_label_and_supersedes(project):
    first = _open(project)
    second = _open(project, ask="review it again, with the new numbers",
                   supersedes=first)
    record = requests.get(second, project_dir=project)
    assert record["supersedes"] == first
    # D4: the slug is irreversible, so the sender's own label rides the row.
    assert record["from_label"] == "sender"


def test_ids_differ_across_senders_with_identical_ask_why_and_ts(project):
    """D0: the inbox joins rows from every bucket on id alone, so two
    projects sending textually identical asks in the same second must never
    mint the same id."""
    stamp = "2026-08-16T09:00:00Z"
    mine = requests.make_id("-p-a", ASK, WHY, stamp)
    theirs = requests.make_id("-p-b", ASK, WHY, stamp)
    assert mine != theirs
    assert mine == requests.make_id("-p-a", ASK, WHY, stamp)
    # A deliberate re-ask at a later second is a NEW record.
    assert mine != requests.make_id("-p-a", ASK, WHY,
                                    "2026-08-16T09:00:01Z")


def test_id_is_minted_over_post_redaction_bytes(project):
    secret = f"{ASK} using token=abcdefghijkl"
    q_id = _open(project, ask=secret)
    record = requests.get(q_id, project_dir=project)
    scrubbed, _ = redact.redact_text(secret)
    assert record["ask"] == scrubbed
    assert "abcdefghijkl" not in json.dumps(_rows(project))
    assert q_id == requests.make_id(store.project_slug(project),
                                    scrubbed, WHY, record["created_at"])


def test_text_cap_is_rechecked_after_redaction(project):
    """Placeholder expansion can grow the persisted bytes past what the raw
    text passed: `token=abcdefgh` (14 chars) persists as 24."""
    raw = " ".join(["token=abcdefgh"] * 120)
    assert len(raw) <= requests.MAX_TEXT_CHARS
    with pytest.raises(requests.RequestError):
        _open(project, ask=raw)


def test_ask_and_why_are_required_and_capped(project):
    with pytest.raises(requests.RequestError):
        _open(project, ask="")
    with pytest.raises(requests.RequestError):
        _open(project, why="")
    with pytest.raises(requests.RequestError):
        _open(project, ask="x" * (requests.MAX_TEXT_CHARS + 1))


def test_over_cap_raises_the_subclass_with_field_and_limit(project):
    """#916: the CLI names a destination by inspecting which field tripped
    the cap, so the exception must carry that field rather than the caller
    re-parsing the message string."""
    with pytest.raises(requests.RequestTooLong) as exc_info:
        _open(project, ask="x" * (requests.MAX_TEXT_CHARS + 1))
    assert exc_info.value.field == "ask"
    assert exc_info.value.limit == requests.MAX_TEXT_CHARS


def test_non_length_failures_still_raise_plain_request_error(project):
    """A required-but-empty field is a different failure than over-cap —
    it must not carry a `field`/`limit` pair or trip the CLI's destination
    text, which is over-cap-only."""
    with pytest.raises(requests.RequestError) as exc_info:
        _open(project, ask="")
    assert not isinstance(exc_info.value, requests.RequestTooLong)


def test_open_kind_defaults_to_work(project):
    q_id = _open(project)
    assert requests.get(q_id, project_dir=project)["kind"] == "work"


def test_open_accepts_kind_work_explicitly(project):
    q_id = _open(project, channel="cli-tty", kind="work")
    assert requests.get(q_id, project_dir=project)["kind"] == "work"


def test_open_accepts_kind_info_from_a_human_channel(project):
    q_id = _open(project, channel="cli-tty", kind="info")
    assert requests.get(q_id, project_dir=project)["kind"] == "info"


def test_open_refuses_an_invalid_kind(project):
    with pytest.raises(requests.RequestError):
        _open(project, channel="cli-tty", kind="urgent")


def test_a_legacy_record_with_no_kind_field_reads_as_work(project):
    """#961 amendment: nothing is reclassified by the field's absence. Write
    a real record through the shipping writer, then strip the `kind` key the
    way a pre-ship record would lack it, and confirm the read lands on
    `work` — the ledger's own default, not an artifact of the test."""
    q_id = _open(project, channel="cli-tty", kind="info")
    rows = _rows(project)
    assert rows[0]["kind"] == "info"
    del rows[0]["kind"]
    path = (config.checkpoint_dir() / store.project_slug(project)
            / "requests.jsonl")
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n",
                    encoding="utf-8")
    record = requests.get(q_id, project_dir=project)
    assert record["kind"] == "work"


def test_to_human_with_no_kind_argument_reaches_work_via_the_legacy_default(
        project):
    """This reaches `work` through the LEGACY DEFAULT (no `kind` was ever
    given), not through the `to_human` invariant in `_kind_of` — it would
    pass identically if that invariant were deleted. The invariant itself is
    covered separately, by a row that forces the two to disagree."""
    q_id = _open(project, channel="cli-tty", to_human=True)
    assert requests.get(q_id, project_dir=project)["kind"] == "work"


def test_to_human_true_with_kind_info_forged_on_disk_still_reads_as_work(
        project):
    """#961 review finding 3: `open_request` refuses `to_human=True` paired
    with `kind="info"` at the write boundary, so the only way to exercise
    the read-time invariant in `_kind_of` is a row the writer would never
    produce. Appended directly, not through `open_request`, for exactly
    that reason — this is the actual regression fence for the `to_human`
    branch of `_kind_of`, which the prior test above never covered."""
    row = requests._stamp("opened", "q-0123456789ab", "cli-tty")
    row.update({"to": RECIPIENT, "ask": ASK, "why": WHY,
                "to_human": True, "kind": "info"})
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    record = requests.get("q-0123456789ab", project_dir=project)
    assert record["kind"] == "work"


def test_to_human_combined_with_kind_info_is_refused(project):
    with pytest.raises(requests.RequestError) as exc_info:
        _open(project, channel="cli-tty", to_human=True, kind="info")
    assert "human" in str(exc_info.value)
    assert not requests.records(project_dir=project)


def test_an_agent_channel_cannot_open_a_request_as_kind_info(project):
    with pytest.raises(requests.RequestError) as exc_info:
        _open(project, channel="cli-agent", kind="info")
    assert "human channel" in str(exc_info.value)
    assert not requests.records(project_dir=project)


def test_an_agent_channel_opening_kind_work_is_unaffected(project):
    """Explicit `--kind work` from an agent is the default, not a
    bar-lowering move, so it must still succeed."""
    q_id = _open(project, channel="cli-agent", kind="work")
    assert requests.get(q_id, project_dir=project)["kind"] == "work"


def test_open_refuses_an_unknown_channel_with_the_channel_shaped_message(
        project):
    """#961 review finding 5: an unknown channel is a channel problem, not a
    kind problem. Before the fix, a bogus channel plus `kind="info"` was
    refused with the human-only-kind message rather than the channel one,
    which tells the caller about the wrong mistake."""
    with pytest.raises(requests.RequestError) as exc_info:
        _open(project, channel="bogus-channel", kind="info")
    assert "channel must be one of" in str(exc_info.value)
    assert not requests.records(project_dir=project)


def test_requests_append_cannot_mint_kind_info_by_bypassing_open_request(
        project):
    """#961 review finding 1 (CRITICAL). `open_request` refuses `kind=info`
    from a non-human channel at the write boundary, but `requests.append`
    is public, takes an arbitrary dict, and validates no payload field —
    so the authority gate belongs in the fold too (`_kind_of`), not only in
    `open_request`. Row appended directly, never through `open_request`,
    because the write boundary would refuse exactly this."""
    row = requests._stamp("opened", "q-0123456789ab", "cli-agent")
    row.update({"to": RECIPIENT, "ask": ASK, "why": WHY, "kind": "info"})
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    record = requests.get("q-0123456789ab", project_dir=project)
    assert record["kind"] == "work"
    assert record["opened_by"] == "agent"  # the row is otherwise honored


def test_a_backdated_duplicate_opened_row_cannot_reclassify_a_human_ask(
        project):
    """#961 review finding 1 (CRITICAL), the concrete attack: a genuine
    human `work` ask is already on the ledger; a second, back-dated
    `opened` row for the SAME id, claiming the agent channel and
    `kind=info`, sorts BEFORE it by `order` and would otherwise be taken as
    the founding row (first-writer-wins is resolved by `order`, not file
    position). The authority gate in `_kind_of` must close this even
    though the forgery becomes the record's founder. Row appended
    directly: `open_request` refuses `kind=info` from this channel, which
    is exactly the boundary a caller bypassing it is trying to route
    around."""
    q_id = _open(project, channel="cli-tty", kind="work")
    genuine = next(r for r in requests.events(project_dir=project)
                   if r["event"] == "opened")
    forged = requests._stamp("opened", q_id, "cli-agent",
                             now_ns=genuine["order"] - 1_000_000_000)
    forged.update({"to": genuine["to"], "ask": genuine["ask"],
                   "why": genuine["why"], "kind": "info"})
    assert requests.append(forged, project_dir=project, writer=Writer.HUMAN)
    assert requests.get(q_id, project_dir=project)["kind"] == "work"


def test_a_backdated_duplicate_claiming_a_human_channel_still_forced_to_work(
        project):
    """#961 review finding 1's residual case, closed by the OPTIONAL
    disagreement rule (review section (b), step 2). The authority gate
    alone does not stop a forgery that outright claims `cli-tty` — that
    channel forgery is the pre-existing boundary this project already
    accepts (refutations.py's own reasoning: forgery costs impersonation,
    not proof). But the genuine row is still on disk disagreeing with the
    forgery about `kind`, and that disagreement is free evidence: two
    `opened` rows for one id that disagree about the approval requirement
    means somebody is lying, so the fold fails toward MORE scrutiny rather
    than trusting whichever one sorts first."""
    q_id = _open(project, channel="cli-tty", kind="work")
    genuine = next(r for r in requests.events(project_dir=project)
                   if r["event"] == "opened")
    forged = requests._stamp("opened", q_id, "cli-tty",
                             now_ns=genuine["order"] - 1_000_000_000)
    forged.update({"to": genuine["to"], "ask": genuine["ask"],
                   "why": genuine["why"], "kind": "info"})
    assert requests.append(forged, project_dir=project, writer=Writer.HUMAN)
    assert requests.get(q_id, project_dir=project)["kind"] == "work"


@pytest.mark.parametrize("channel,extra", [
    ("cli-agent", {"kind": "work"}),
    ("cli-agent", {"kind": "info"}),
    ("cli-agent", {}),
    ("mechanical", {"kind": "info"}),
], ids=["agent-dup-kind-work", "agent-dup-kind-info", "agent-dup-no-kind-key",
        "mechanical-dup-kind-info"])
def test_a_non_human_duplicate_opened_row_cannot_downgrade_an_info_ask(
        project, channel, extra):
    """#961 review pass 2 (MEDIUM). The disagreement rule must fire ONLY on
    a duplicate carrying HUMAN authority. Gated on `_kind_of(row)` alone (or
    on the row's raw stored `kind`), it would fire on every non-human
    duplicate no matter what, because `_kind_of` of any non-human row is
    already the constant `work` after its OWN authority gate — an agent
    could then downgrade any `info` ask back to `work` with one ordinary
    appended row, no forgery and no back-dating needed, which overrides a
    person's decision just as much as an upgrade would (the amendment does
    not say "only a person raises the bar", it says only a person changes
    it). None of these four ordinary duplicates — an agent copying the
    founder's own `work`, an agent copying `info` verbatim, an agent
    omitting `kind` entirely, or a mechanical row claiming `info` — may
    move a human-opened `info` ask off `info`. Duplicate row appended
    directly: a legitimate second `opened` for an id that already has a
    founder is not something `open_request` produces."""
    q_id = _open(project, channel="cli-tty", kind="info")
    dup = requests._stamp("opened", q_id, channel)
    dup.update({"to": RECIPIENT, "ask": ASK, "why": WHY, **extra})
    assert requests.append(dup, project_dir=project, writer=Writer.HUMAN)
    assert requests.get(q_id, project_dir=project)["kind"] == "info"


# ---- #1026: a per-act author on the in-process writer path ----------------


def test_open_records_the_per_act_author_beside_the_process_identity(
        project, monkeypatch):
    """#1026: a host serving several people through the `ui` channel names
    WHO acted, without losing the process identity the row has always
    carried. DAIMON_AUTHOR is set to something the per-act name cannot be
    confused with, so the two fields are proved distinct rather than
    coincidentally equal."""
    monkeypatch.setenv("DAIMON_AUTHOR", "the-host-process")
    q_id = _open(project, channel="ui", author="alice")
    record = requests.get(q_id, project_dir=project)
    assert record["opened_act_author"] == "alice"
    assert record["opened_author"] == "the-host-process"
    assert record["verdict_act_author"] is None
    assert record["done_act_author"] is None


def test_open_without_a_per_act_author_leaves_every_act_field_none(project):
    """The CLI path is unchanged: no author named, no act fields on the
    record, and the process identity still lands as it always did."""
    q_id = _open(project, channel="cli-tty")
    record = requests.get(q_id, project_dir=project)
    assert record["opened_act_author"] is None
    assert record["verdict_act_author"] is None
    assert record["done_act_author"] is None
    assert record["opened_author"] == config.author()


def test_a_cli_channel_naming_a_per_act_author_writes_nothing(project):
    """A shell-out must never be able to name someone else: `cli-tty` is a
    human channel, but it derives its author from the environment, so the
    keyword is refused there and the ledger stays empty."""
    with pytest.raises(requests.RequestError) as exc_info:
        _open(project, channel="cli-tty", author="alice")
    assert "cli-tty" in str(exc_info.value)
    assert _rows_or_empty(project) == []


def test_an_agent_accept_naming_a_per_act_author_writes_nothing(project):
    """The refusal fires BEFORE `accept`'s own side effects. This accept
    would otherwise land: an agent channel may accept an addressed `info`
    ask that is still open (#961 slice 3), so the only thing stopping it
    here is the author gate."""
    q_id = _open(project, channel="cli-tty", kind="info")
    before = _rows(project)
    with pytest.raises(requests.RequestError) as exc_info:
        requests.accept(q_id, channel="cli-agent", author="alice",
                        project_dir=project)
    assert "cli-agent" in str(exc_info.value)
    assert _rows(project) == before


def test_a_cli_done_naming_a_per_act_author_writes_nothing(project):
    q_id = _open(project)
    before = _rows(project)
    with pytest.raises(requests.RequestError) as exc_info:
        requests.done(q_id, channel="cli-tty", author="alice",
                      evidence="shipped in abc123", project_dir=project)
    assert "cli-tty" in str(exc_info.value)
    assert _rows(project) == before


@pytest.mark.parametrize("verb,kwargs", [
    ("reject", {"note": "no"}),
    ("needs_info", {"note": "which release?"}),
    ("suppress", {}),
    ("revise", {"ask": "review it again, with the new numbers"}),
], ids=["reject", "needs-info", "suppress", "revise"])
def test_every_other_verb_refuses_a_per_act_author_from_a_cli_channel(
        project, verb, kwargs):
    """The gate sits in each verb ahead of its own checks, so every one of
    them refuses rather than silently signing the act as the process. The
    same call without an author succeeds, which is what makes this a test of
    the author gate and not of the verb."""
    q_id = _open(project, channel="cli-tty")
    before = _rows(project)
    with pytest.raises(requests.RequestError) as exc_info:
        getattr(requests, verb)(q_id, channel="cli-tty", author="alice",
                                project_dir=project, **kwargs)
    assert "cli-tty" in str(exc_info.value)
    assert _rows(project) == before
    getattr(requests, verb)(q_id, channel="cli-tty", project_dir=project,
                            **kwargs)
    assert len(_rows(project)) == len(before) + 1


def test_accept_lands_the_per_act_author_on_the_verdict(project):
    q_id = _open(project, channel="ui", author="alice")
    requests.accept(q_id, channel="ui", author="bob", note="go ahead",
                    project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["verdict_act_author"] == "bob"
    assert record["verdict_by"] == "human"
    assert record["accepted_by"] == "human"
    # The ask's own author is untouched by the verdict's.
    assert record["opened_act_author"] == "alice"


@pytest.mark.parametrize("verb,state", [
    ("reject", "rejected"),
    ("needs_info", "needs-info"),
], ids=["reject", "needs-info"])
def test_every_verdict_verb_lands_the_per_act_author(project, verb, state):
    q_id = _open(project, channel="ui", author="alice")
    getattr(requests, verb)(q_id, channel="ui", author="bob",
                            note="a human note", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == state
    assert record["verdict_act_author"] == "bob"
    assert record["verdict_by"] == "human"


def test_suppress_carries_the_per_act_author_on_its_row(project):
    """Suppression is a marker, not a verdict: the fold sets `suppressed`
    and lands no verdict field at all, so the raw row is where the per-act
    author has to be proved."""
    q_id = _open(project, channel="ui", author="alice")
    requests.suppress(q_id, channel="ui", author="bob", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["suppressed"] is True
    assert record["verdict_act_author"] is None
    row = _rows(project)[-1]
    assert row["event"] == "suppressed"
    assert row["act_author"] == "bob"


def test_done_lands_the_per_act_author(project):
    q_id = _open(project, channel="ui", author="alice")
    requests.done(q_id, channel="ui", author="carol",
                  evidence="shipped in abc123", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "done"
    assert record["done_act_author"] == "carol"
    assert record["done_by"] == "human"
    assert record["done_claimed"] is False


def test_revise_carries_the_per_act_author_on_its_row(project):
    """`revise` writes no fold field for its author (the record has no
    `revised_by` counterpart to sit beside), so the raw row carries it."""
    q_id = _open(project, channel="ui", author="alice")
    requests.revise(q_id, channel="ui", author="dana",
                    ask="review it again, with the new numbers",
                    project_dir=project)
    row = _rows(project)[-1]
    assert row["event"] == "revised"
    assert row["act_author"] == "dana"


def test_a_duplicate_verdict_on_a_done_record_keeps_the_first_act_author(
        project):
    """#1021's guard and #1026 together: the duplicate accept is inert, so
    the person who actually decided the record stays named. Without the
    guard reaching this field too, a replayed decide would re-sign somebody
    else's verdict."""
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                  project_dir=project)
    requests.accept(q_id, channel="ui", author="dora", project_dir=project)
    requests.accept(q_id, channel="ui", author="eve", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "done"
    assert record["verdict_act_author"] == "dora"


def test_a_legacy_row_with_no_act_author_folds_to_none(project):
    """Every row minted before this field existed. Appended through
    `requests.append` with a stamp that names no author, so the key is
    genuinely absent rather than present-and-empty."""
    row = requests._stamp("opened", "q-0123456789ab", "ui")
    row.update({"to": RECIPIENT, "ask": ASK, "why": WHY})
    assert "act_author" not in row
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    record = requests.get("q-0123456789ab", project_dir=project)
    assert record["opened_act_author"] is None
    assert record["verdict_act_author"] is None
    assert record["done_act_author"] is None


def test_the_per_act_author_is_redacted_on_the_way_to_disk(project):
    """`append`'s own redaction tuple, not `_scrub`'s: a row built by hand
    and appended directly never passes the writer's scrub, and a host
    pasting a secret into a name field must not persist it."""
    row = requests._stamp("opened", "q-0123456789ab", "ui")
    row.update({"to": RECIPIENT, "ask": ASK, "why": WHY,
                "act_author": "token=abcdefghijkl"})
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    assert "abcdefghijkl" not in json.dumps(_rows(project))


def test_the_per_act_author_is_a_plaintext_surface(project):
    """#645 discipline: a host-supplied name is authored prose this project
    never derived, so forget must reach it by value and the audit must hash
    it. The process identity beside it stays out of the pool, for the reason
    requests.py's `prose` comment already states."""
    q_id = _open(project, channel="ui", author="alice")
    row = next(r for r in requests.events(project_dir=project)
               if r["request_id"] == q_id)
    assert "alice" in requests.plaintext_values(row)
    assert normalize.content_key("alice") in requests.row_content_keys(row)
    assert row["author"] not in requests.plaintext_values(row)


def test_a_later_duplicate_opened_row_cannot_revoke_the_kind_an_earlier_agent_accept_relied_on(
        project):
    """#961 slice 3 review item 3: the exact three-row attack. Row 1 (a
    back-dated `ui`-channel founder claiming `info`) cannot come from
    `open_request` — it always stamps the live `time.time_ns()`, and `ui`
    is reachable only from an in-process writer no test can invoke. Row 3
    (the genuine human `opened`, disagreeing about `kind`) cannot come from
    `open_request` either — its own id-collision guard (`make_id` ties the
    id to sender+ask+why+timestamp) refuses reusing an id it did not
    derive for this exact ask. Both forged via `requests.append` with an
    explicit `now_ns`. Row 2 (the agent `accepted`) genuinely COULD come
    from the shipping `accept()` writer AT THAT HISTORICAL MOMENT — the
    fold really does read `kind == "info"`, `state == "open"` right then,
    which is exactly what #961's own exception permits — forged here only
    so its `order` lands deterministically between the other two rather
    than at whatever `time.time_ns()` happens to return.

    Without a pre-pass, the single-pass fold read `current["kind"]` as
    `"info"` when it reached row 2 (row 3, which would force it to `work`,
    had not been processed yet), permitted the accept, and only THEN
    processed row 3, disagreed, and forced `kind` to `work` — landing
    `kind: work, state: accepted, accepted_by: agent`, exactly the
    assertion #961's own exception exists to forbid. Resolving every id's
    kind from the FULL set of `opened` rows before any lifecycle event
    runs closes the window: by the time the accept is processed, `kind`
    already reflects row 3, so the exception's own `kind == "info"` check
    fails and the row is inert."""
    q_id = "q-0123456789ab"
    base = 1_700_000_000 * 10 ** 9
    forged_founder = requests._stamp("opened", q_id, "ui", now_ns=base)
    forged_founder.update({"to": RECIPIENT, "ask": "a forged info ask",
                          "why": "forged", "kind": "info"})
    assert requests.append(forged_founder, project_dir=project, writer=Writer.HUMAN)
    agent_accept = requests._stamp("accepted", q_id, "cli-agent",
                                   now_ns=base + 1_000_000_000)
    assert requests.append(agent_accept, project_dir=project, writer=Writer.HUMAN)
    genuine_open = requests._stamp("opened", q_id, "cli-tty",
                                   now_ns=base + 2_000_000_000)
    genuine_open.update({"to": RECIPIENT, "ask": "the real ask",
                        "why": "the real why"})  # no `kind` -> DEFAULT_KIND
    assert requests.append(genuine_open, project_dir=project, writer=Writer.HUMAN)

    record = requests.get(q_id, project_dir=project)

    assert record["kind"] == "work"
    assert record["state"] == "open"
    assert record["accepted_by"] is None


def test_founder_kind_pre_pass_skips_a_shape_invalid_row_the_same_way_the_main_pass_does(
        project):
    """#961 slice 3 review round 2 item 3: the pre-pass's own read-boundary
    shape check (`_SLUG_RE` on `to`, a non-empty `ask`) is load-bearing on
    its own, not merely a copy of the main pass's check for symmetry.
    Row 1 (`to=""`, shape-invalid) cannot come from `open_request` — its
    own `_SLUG_RE.fullmatch` check refuses an empty recipient slug at the
    write boundary before anything is written. Row 2 is an ordinary valid
    agent-channel open, exactly what `open_request` produces every day.
    Both forged via `requests.append` so the pre-pass sees the invalid row
    at all (`open_request` never lets one reach disk).

    Without the shape check, the pre-pass would treat row 1 as this id's
    founder anyway (`founders[q_id] = _kind_of(row1)`, `"info"` — a human
    channel with a syntactically readable `kind` field, shape entirely
    aside), and row 2 would then look like an ordinary AGENT duplicate — the
    disagreement rule fires only for `authority == "human"` (#961's own
    review pass 2 finding, requests.py's own comment on that branch), so an
    agent duplicate can never correct it. The record would found on `info`,
    diverging toward LESS scrutiny than the main pass, which already skips
    row 1 for the identical reason and founds on row 2's own `work`
    instead. Shape-checking the pre-pass keeps the two passes in
    agreement."""
    q_id = "q-0123456789ab"
    base = 1_700_000_001 * 10 ** 9
    shape_invalid_founder = requests._stamp("opened", q_id, "cli-tty",
                                            now_ns=base)
    shape_invalid_founder.update({"to": "", "ask": "a forged claim",
                                  "why": "forged", "kind": "info"})
    assert requests.append(shape_invalid_founder, project_dir=project, writer=Writer.HUMAN)
    valid_open = requests._stamp("opened", q_id, "cli-agent",
                                 now_ns=base + 1_000_000_000)
    valid_open.update({"to": RECIPIENT, "ask": "the real ask",
                       "why": "the real why"})
    assert requests.append(valid_open, project_dir=project, writer=Writer.HUMAN)

    record = requests.get(q_id, project_dir=project)

    assert record["kind"] == "work"
    assert record["ask"] == "the real ask"  # row 2 founds it, row 1 is inert


@pytest.mark.parametrize("bad_kind", [["info"], {"k": "info"}, 7, None,
                                      "informational"],
                         ids=["list", "dict", "int", "none", "bad-string"])
def test_an_unreadable_kind_value_never_crashes_a_read_surface(project,
                                                                bad_kind):
    """#961 review finding 2 (HIGH). `value in KINDS` against a frozenset
    raises `TypeError` for a non-scalar value, and every read surface built
    on `fold` (records, listing, renderable, status_counts, both `--json`
    surfaces) inherited the crash from one poisoned line. Every other
    expression in the `opened` branch is total over arbitrary JSON; this one
    must be too, or a fail-open caller upstream (the briefing panel, status)
    silently drops every addressed ask instead of erroring loudly. Row
    appended directly: the writer never puts a non-string here."""
    row = requests._stamp("opened", "q-0123456789ab", "cli-tty")
    row.update({"to": RECIPIENT, "ask": ASK, "why": WHY, "kind": bad_kind})
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    record = requests.records(project_dir=project)["q-0123456789ab"]
    assert record["kind"] == "work"
    assert requests.listing(project_dir=project)
    assert requests.renderable(project_dir=project)["rows"]
    assert requests.status_counts(project_dir=project)["open_sent"] == 1


def test_revise_never_changes_an_existing_records_kind(project):
    """Kind is assigned once, at open, by a person. `revise` carries no
    `kind` parameter at all, so an agent channel revising the ask has no way
    to touch it — the record's kind must survive every revision unchanged."""
    q_id = _open(project, channel="cli-tty", kind="info")
    requests.revise(q_id, channel="cli-agent", ask="a sharper ask",
                    project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["kind"] == "info"
    assert record["ask"] == "a sharper ask"


def test_kind_round_trips_through_the_ledger(project):
    q_id = _open(project, channel="cli-tty", kind="info")
    row = _rows(project)[0]
    assert row["kind"] == "info"
    record = requests.get(q_id, project_dir=project)
    assert record["kind"] == "info"


def test_unresolvable_project_writes_nothing(project):
    assert requests._path(None) is None
    assert not requests.append({"event": "opened"}, project_dir=None, writer=Writer.HUMAN)


def test_unknown_event_refused_at_the_write_boundary(project):
    with pytest.raises(requests.RequestError):
        requests._stamp("escalated", "q-0123456789ab", "cli-tty")


# ---- authority ------------------------------------------------------------


@pytest.mark.parametrize("verb", ["accept", "reject", "needs_info",
                                  "suppress"])
def test_verdict_verbs_refuse_the_agent_channel(project, verb):
    q_id = _open(project)
    with pytest.raises(requests.RequestError):
        getattr(requests, verb)(q_id, channel="cli-agent",
                                project_dir=project)
    assert requests.get(q_id, project_dir=project)["state"] == "open"


@pytest.mark.parametrize("event", ["accepted", "rejected", "needs_info",
                                   "suppressed"])
def test_fold_rechecks_authority_on_a_forged_row(project, event):
    """The write boundary is not the boundary that matters: a row appended
    off-path (or edited on disk) claiming an agent channel must be inert."""
    q_id = _open(project)
    row = requests._stamp(event, q_id, "cli-agent")
    row["note"] = "landing my own verdict"
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["suppressed"] is False


# ---- #961 slice 3: an agent may accept an addressed `info` ask ------------
#
# The one exception `_HUMAN_ONLY` carries: an `accepted` row from a non-human
# channel lands when the record's own FOLDED `kind` is `info` and it is
# still `open` or `needs-info` — never for `work`, and never for `to_human`
# (already forced to `work` by `_kind_of`, so the same `kind == "info"`
# check covers both without a second condition). `ratify`/`reject`/
# `needs_info`/`suppress` are untouched; this is `accepted` only.


def _covered_info_ask(recipient_project, sender_dir="/p/req-info-covered"):
    """A cross-bucket `info` ask to `recipient_project`, opened by a human
    channel in `sender_dir`, with the receiving project's own ratified
    `verb=accept kind=info` ruling already in place. Returns the id."""
    sender_slug = _seed_bucket(sender_dir)
    _cover(recipient_project, sender_slug, kind="info")
    return requests.open_request(
        to=store.project_slug(recipient_project), ask=ASK, why=WHY,
        channel="cli-tty", kind="info", project_dir=sender_slug)


def test_agent_accept_on_an_open_info_ask_lands_accepted(project):
    q_id = _covered_info_ask(project)
    requests.accept(q_id, channel="cli-agent", project_dir=project)
    record = requests.recipient_join(project_dir=project)[q_id]
    assert record["state"] == "accepted"
    assert record["accepted_by"] == "agent"


def test_agent_accept_on_a_needs_info_info_ask_lands_accepted(project):
    q_id = _covered_info_ask(project)
    requests.needs_info(q_id, channel="cli-tty", note="says which project?",
                        project_dir=project)
    requests.accept(q_id, channel="cli-agent", project_dir=project)
    record = requests.recipient_join(project_dir=project)[q_id]
    assert record["state"] == "accepted"
    assert record["accepted_by"] == "agent"


def test_human_accept_on_an_info_ask_reads_accepted_by_human(project):
    q_id = _open(project, channel="cli-tty", kind="info")
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "accepted"
    assert record["accepted_by"] == "human"


def test_human_accept_on_a_work_ask_reads_accepted_by_human(project):
    """The field is not `info`-only; a human accept on the ordinary `work`
    ask (unchanged behaviour) still carries the field, so a reader can rely
    on it being present whenever `state == "accepted"`."""
    q_id = _open(project)
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["accepted_by"] == "human"


def test_agent_accept_on_a_work_ask_is_refused_at_the_write_boundary(
        project):
    """`kind` defaults to `work`; an agent channel accepting it is refused
    before anything is written, naming the human command as the remedy —
    not the write path #895/#961 slice 1 already refuse categorically for
    every OTHER verdict verb, but the one this slice carves an exception
    into, so the refusal must say what an agent CAN do, not just that it
    cannot."""
    q_id = _open(project)
    with pytest.raises(requests.RequestError) as exc_info:
        requests.accept(q_id, channel="cli-agent", project_dir=project)
    message = str(exc_info.value)
    assert "human channel" in message
    assert f"daimon request accept {q_id}" in message
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["accepted_by"] is None


def test_agent_accept_on_a_to_human_work_ask_is_refused(project):
    """`to_human` is forced to `kind == "work"` by `_kind_of` regardless of
    what the row claims, so this is refused by the very same `kind` check —
    no second condition needed, and this is the fence proving it."""
    q_id = _open(project, channel="cli-tty", to_human=True)
    with pytest.raises(requests.RequestError):
        requests.accept(q_id, channel="cli-agent", project_dir=project)
    assert requests.get(q_id, project_dir=project)["state"] == "open"


def test_agent_accept_on_an_unknown_request_is_refused(project):
    """Neither the local fold nor the cross-bucket join can find the id, so
    there is nothing to check `kind` against — refuse rather than guess."""
    with pytest.raises(requests.RequestError):
        requests.accept("q-0123456789ab", channel="cli-agent",
                        project_dir=project)


def test_forged_agent_accepted_row_on_a_work_ask_is_inert_in_the_fold(
        project):
    """Proves the gate lives in the FOLD, not only in `accept()` — the same
    lesson #961 slice 1 and #978 already learned for `kind` and `done`:
    `requests.append` is public and validates no payload field, so a caller
    skipping `accept()` must land in the same place the wrapper does."""
    q_id = _open(project)  # kind defaults to work
    row = requests._stamp("accepted", q_id, "cli-agent")
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["accepted_by"] is None


def test_forged_agent_accepted_row_on_an_info_ask_is_inert_in_the_fold(
        project):
    """Receiver consent lives in the FOLD too, not only in `accept()`: a row
    skipping `accept()` with no covering ruling changes nothing."""
    q_id = _open(project, channel="cli-tty", kind="info")
    row = requests._stamp("accepted", q_id, "cli-agent")
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["accepted_by"] is None


def test_forged_mechanical_accepted_row_on_an_info_ask_is_inert_in_the_fold(
        project):
    """#961 slice 3 review item 6: the exception must gate on `authority ==
    "agent"` specifically, not merely `!= "human"` — a `mechanical` channel
    (a real, valid channel, just not the one #961's own contract permits
    to accept) must stay inert even on an `info` ask still open."""
    q_id = _open(project, channel="cli-tty", kind="info")
    row = requests._stamp("accepted", q_id, "mechanical")
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["accepted_by"] is None


def test_forged_unknown_channel_accepted_row_on_an_info_ask_is_inert_in_the_fold(
        project):
    """The residual case `!= "human"` alone would miss: a channel string
    `CHANNEL_AUTHORITY` has never heard of resolves to `authority = None`,
    which is also `!= "human"` — but it is not `"agent"` either, and must
    stay inert too. `_stamp` refuses an unknown channel outright (it
    validates `channel in CHANNEL_AUTHORITY`), so this row is built from a
    valid stamp with the channel swapped afterward — `requests.append`
    itself validates no field, the same gap every other forged-row test in
    this file exploits."""
    q_id = _open(project, channel="cli-tty", kind="info")
    row = requests._stamp("accepted", q_id, "cli-agent")
    row["channel"] = "totally-unrecognized"
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["accepted_by"] is None


def test_accept_refuses_a_mechanical_channel_on_an_info_ask_at_the_write_boundary(
        project):
    q_id = _open(project, channel="cli-tty", kind="info")
    with pytest.raises(requests.RequestError):
        requests.accept(q_id, channel="mechanical", project_dir=project)
    assert requests.get(q_id, project_dir=project)["state"] == "open"


def test_forged_agent_accepted_row_cannot_reclaim_an_already_human_accepted_info_ask(
        project):
    """#961 slice 3 review item 4: the exception's `current["state"] in
    _SENDER_MOVABLE` clause is what stops this. Without it, a SECOND
    `accepted` row from an agent channel landing on an info record a
    HUMAN already accepted would pass straight through — the record is
    still `kind == "info"` and the event is still `accepted` — flip
    `accepted_by`/`verdict_by` from "human" to "agent", and silently
    reassign credit for the person's own decision to the agent. Forged via
    `requests.append`, never `accept()` (which the write boundary already
    refuses on a decided record via `_SENDER_MOVABLE` too, so this pins
    the FOLD's own re-check, not the wrapper's)."""
    q_id = _open(project, channel="cli-tty", kind="info")
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    row = requests._stamp("accepted", q_id, "cli-agent")
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "accepted"
    assert record["accepted_by"] == "human"
    assert record["verdict_by"] == "human"


def test_forged_agent_accepted_row_cannot_reverse_a_done_info_ask(project):
    """#961 slice 3 review item 4, the other half: without the
    `_SENDER_MOVABLE` clause, a forged `accepted` row on a `done` info
    record falls through to the generic verdict landing (the `done_pending`
    merge-to-`done` branch does not apply — `done_pending` is always False
    for `info` — so it lands on the ordinary `_STATE_BY_EVENT["accepted"]`
    path) and REVERSES a closed ask back to `accepted`, losing the
    completion fact from the rendered state."""
    q_id = _open(project, channel="cli-tty", kind="info")
    requests.done(q_id, channel="cli-tty", evidence="answered from README",
                 project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "done"  # sanity: a human done lands directly
    row = requests._stamp("accepted", q_id, "cli-agent")
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "done"


def test_forged_agent_accepted_row_on_a_to_human_ask_is_inert_in_the_fold(
        project):
    row = requests._stamp("opened", "q-0123456789ab", "cli-tty")
    row.update({"to": RECIPIENT, "ask": ASK, "why": WHY, "to_human": True})
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    accepted = requests._stamp("accepted", "q-0123456789ab", "cli-agent")
    assert requests.append(accepted, project_dir=project, writer=Writer.HUMAN)
    record = requests.get("q-0123456789ab", project_dir=project)
    assert record["state"] == "open"
    assert record["accepted_by"] is None


def test_agent_accept_on_an_already_accepted_info_ask_is_refused(project):
    """The write-boundary check reads the CURRENT state, not just the kind —
    an already-decided record is not `open` or `needs-info` any more."""
    q_id = _open(project, channel="cli-tty", kind="info")
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    with pytest.raises(requests.RequestError):
        requests.accept(q_id, channel="cli-agent", project_dir=project)


def test_agent_accepted_info_ask_is_owed_and_agent_done_closes_it(project):
    """#961 slice 3 rule 6, the full path: open (info, human) -> accept
    --by agent -> done --by agent -> state done, done_claimed True. Proves
    the owed lane (`_RECIPIENT_OWED`) and the existing `done` fold branch
    (which never gates on kind == "info") already compose correctly with an
    agent accept, with no further fold change needed.

    A real cross-bucket ask, not a self-addressed one: `project` is the
    RECIPIENT here, with no local `opened` row for it (the ordinary case
    `accept()`'s `recipient_join` fallback exists for)."""
    sender_slug = _seed_bucket("/p/req-info-owed-sender")
    _cover(project, sender_slug, kind="info")
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY, channel="cli-tty",
        kind="info", project_dir=sender_slug)
    requests.accept(q_id, channel="cli-agent", project_dir=project)
    record = requests.recipient_join(project_dir=project)[q_id]
    assert record["state"] == "accepted"
    assert record["accepted_by"] == "agent"
    owed = requests.owed_renderable(project_dir=project)
    assert q_id in [r["request_id"] for r in owed["rows"]]
    requests.done(q_id, channel="cli-agent", evidence="answered from README",
                 project_dir=project)
    record = requests.recipient_join(project_dir=project)[q_id]
    assert record["state"] == "done"
    assert record["done_claimed"] is True
    assert record["done_pending"] is False


# ---- #961 slice 4: an agent may accept a `work` ask a ruling covers ------
#
# The other half of the contract's own sentence: "or for work a ruling
# covers". A SECOND, narrower fold exception beside the slice 3 `info` one —
# gated on the injected `policies` set the three composers resolve from this
# project's own active rulings, never read from inside `fold` itself.


def _cover(recipient_project, sender_slug, *, kind="work"):
    """Ratify (in-process, so it activates with no separate pin call) an
    active ruling on `recipient_project` covering an agent accept from
    `sender_slug`. Returns (ruling_id, policy_sha256)."""
    ruling_id = refutations.assert_ruling(
        subject=f"work asks from {sender_slug}",
        verdict=f"agent may accept work asks from {sender_slug}",
        scope="cross-project requests", evidence=["issue:961"],
        channel="cli-tty", ratified=True,
        request_policy={"sender": sender_slug, "kind": kind,
                        "verb": "accept", "by": "agent"},
        project_dir=recipient_project)
    sha = refutations.get(
        ruling_id, project_dir=recipient_project)["request_policy"]["sha256"]
    return ruling_id, sha


def test_agent_accept_on_a_covered_work_ask_lands_accepted(project):
    sender_slug = _seed_bucket("/p/req-covered-sender")
    _cover(project, sender_slug)
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY, channel="cli-tty",
        project_dir=sender_slug)  # kind defaults to work
    requests.accept(q_id, channel="cli-agent", project_dir=project)
    record = requests.recipient_join(project_dir=project)[q_id]
    assert record["state"] == "accepted"
    assert record["accepted_by"] == "agent"
    assert record["accepted_under"] is not None


def test_agent_accept_on_a_needs_info_covered_work_ask_lands_accepted(
        project):
    sender_slug = _seed_bucket("/p/req-covered-needs-info-sender")
    _cover(project, sender_slug)
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY, channel="cli-tty",
        project_dir=sender_slug)
    requests.needs_info(q_id, channel="cli-tty", note="which release?",
                        project_dir=project)
    requests.accept(q_id, channel="cli-agent", project_dir=project)
    record = requests.recipient_join(project_dir=project)[q_id]
    assert record["state"] == "accepted"


def test_agent_accept_on_an_uncovered_work_ask_is_refused_at_the_write_boundary(
        project):
    """No ruling names this sender at all — the ordinary #961 slice 3
    refusal, now naming both cases an agent CAN accept."""
    sender_slug = _seed_bucket("/p/req-uncovered-sender")
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY, channel="cli-tty",
        project_dir=sender_slug)
    with pytest.raises(requests.RequestError) as exc_info:
        requests.accept(q_id, channel="cli-agent", project_dir=project)
    message = str(exc_info.value)
    assert "human channel" in message
    assert f"daimon request accept {q_id}" in message
    record = requests.recipient_join(project_dir=project)[q_id]
    assert record["state"] == "open"


def test_agent_accept_on_a_covered_to_human_ask_is_refused(project):
    """`_kind_of` already forces `to_human` to `kind == "work"`, so a
    covering ruling for `kind == "work"` would otherwise slip a to_human ask
    through on the kind check alone — the design's own worked example. The
    explicit `not current["to_human"]` guard is what stops it."""
    sender_slug = _seed_bucket("/p/req-to-human-covered-sender")
    _cover(project, sender_slug)
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY, channel="cli-tty",
        to_human=True, project_dir=sender_slug)
    with pytest.raises(requests.RequestError):
        requests.accept(q_id, channel="cli-agent", project_dir=project)
    record = requests.recipient_join(project_dir=project)[q_id]
    assert record["state"] == "open"


def test_agent_accept_covered_for_a_different_sender_is_refused(project):
    """A ruling naming ONE sender must not cover a different one — the
    exact-slug binding, slice 4's own answer over `sender="*"`."""
    covered_sender = _seed_bucket("/p/req-covered-b")
    other_sender = _seed_bucket("/p/req-uncovered-b")
    _cover(project, covered_sender)
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY, channel="cli-tty",
        project_dir=other_sender)
    with pytest.raises(requests.RequestError):
        requests.accept(q_id, channel="cli-agent", project_dir=project)


def test_agent_accept_on_a_candidate_ruling_is_refused(project):
    """An UNRATIFIED ruling covers nothing — `active_request_policies` only
    ever returns rulings in state `active`."""
    sender_slug = _seed_bucket("/p/req-candidate-sender")
    refutations.assert_ruling(
        subject=f"work asks from {sender_slug}",
        verdict=f"agent may accept work asks from {sender_slug}",
        scope="cross-project requests", evidence=["issue:961"],
        channel="cli-agent",  # never ratified
        request_policy={"sender": sender_slug, "kind": "work",
                        "verb": "accept", "by": "agent"},
        project_dir=project)
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY, channel="cli-tty",
        project_dir=sender_slug)
    with pytest.raises(requests.RequestError):
        requests.accept(q_id, channel="cli-agent", project_dir=project)


def test_agent_accept_refuses_when_the_ratifying_machines_clock_leads_this_ones(
        project):
    """#961 slice 4 review round 2 (H2): `accept()` no longer trusts
    `active_request_policies`'s current-state answer alone — it dry-runs the
    stamped row it is about to write through the SAME order-aware predicate
    (`_covered_by_policy` against `request_policy_history`) the fold applies
    on every later re-fold. A ruling ratified on a machine whose clock runs
    AHEAD of this one stamps its `order` (and so the interval's own
    `active_from`) into what is, from here, still the future — an ordinary
    accept stamped with THIS machine's real, current `time.time_ns()`
    therefore falls BEFORE the interval the fold will look for, and must be
    refused here rather than land a row the fold treats as inert forever.
    Simulated by running only the ratify call under a clock an hour ahead;
    `accept()` then stamps its own row with the real, unskewed clock."""
    sender_slug = _seed_bucket("/p/req-skew-sender")
    future_ns = time.time_ns() + 3600 * 10 ** 9  # an hour ahead
    with clock.use(clock.StepClock(future_ns)):
        _cover(project, sender_slug)
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY, channel="cli-tty",
        project_dir=sender_slug)
    with pytest.raises(requests.RequestError) as exc_info:
        requests.accept(q_id, channel="cli-agent", project_dir=project)
    message = str(exc_info.value)
    assert "clock skew" in message
    assert f"daimon request accept {q_id}" in message
    record = requests.recipient_join(project_dir=project)[q_id]
    assert record["state"] == "open"
    assert record["accepted_by"] is None


def test_agent_accept_refuses_a_work_ask_whose_founder_a_planted_duplicate_stole_coverage_from(
        project):
    """#961 slice 4 review round 2 (H2): boundary-level companion to C1's
    fold-level plant test, proving `accept()` itself (not only raw `fold`)
    refuses this — a stranger plants a shape-invalid `opened` duplicate (an
    empty `ask`) in a bucket a ruling covers, ordered EARLIER than the
    genuine founder. C1 already keeps the record's `from_slug` on the
    genuine sender; this proves the write boundary's OWN dry run agrees and
    refuses rather than silently writing a row the fold would drop."""
    ruling_id, sha = _cover(project, "p-planted-partner")
    genuine_slug = _seed_bucket("/p/req-h2-genuine-sender")
    before = time.time_ns()
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY, channel="cli-tty",
        project_dir=genuine_slug)
    # Plant an earlier-ordered, shape-invalid duplicate `opened` row for the
    # SAME id in the covered partner's own bucket — forged via `append`,
    # since `open_request` would refuse an empty ask at the write boundary.
    planted = requests._stamp("opened", q_id, "cli-tty", now_ns=before - 1)
    planted.update({"to": store.project_slug(project), "ask": "", "why": ""})
    assert requests.append(planted, project_dir="p-planted-partner", writer=Writer.HUMAN)
    with pytest.raises(requests.RequestError):
        requests.accept(q_id, channel="cli-agent", project_dir=project)
    record = requests.recipient_join(project_dir=project)[q_id]
    assert record["from_slug"] == genuine_slug
    assert record["state"] == "open"
    assert record["accepted_by"] is None


def test_a_ruling_overturned_after_landing_an_accept_refuses_a_new_one_but_the_old_one_stands(
        project):
    """Slice 4's binding answer 3: a past accept survives an overturn; only
    a NEW accept is refused."""
    sender_slug = _seed_bucket("/p/req-overturn-sender")
    ruling_id, _sha = _cover(project, sender_slug)
    first = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY, channel="cli-tty",
        project_dir=sender_slug)
    requests.accept(first, channel="cli-agent", project_dir=project)
    refutations.retire(ruling_id, channel="cli-tty", project_dir=project)
    record = requests.recipient_join(project_dir=project)[first]
    assert record["state"] == "accepted"  # the past accept stands
    second = requests.open_request(
        to=store.project_slug(project), ask="a second, unrelated ask",
        why=WHY, channel="cli-tty", project_dir=sender_slug)
    with pytest.raises(requests.RequestError):
        requests.accept(second, channel="cli-agent", project_dir=project)


def test_a_ruling_revised_narrower_refuses_a_new_accept_but_the_landed_one_survives(
        project):
    """The pin holds under a re-fold: a ruling revised to name a different
    sender must not retroactively invalidate what already landed under the
    hash that was active when it did."""
    sender_slug = _seed_bucket("/p/req-narrower-sender")
    ruling_id, _sha = _cover(project, sender_slug)
    first = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY, channel="cli-tty",
        project_dir=sender_slug)
    requests.accept(first, channel="cli-agent", project_dir=project)
    # Narrow the ruling to a different sender (in-process human edit, so it
    # arms directly with no separate ratify call — the same posture #943's
    # own in-process revise test uses for `check`).
    refutations.revise(
        ruling_id, channel="signed", evidence=["issue:961"],
        request_policy={"sender": "p-some-other-project", "kind": "work",
                        "verb": "accept", "by": "agent"},
        project_dir=project)
    record = requests.recipient_join(project_dir=project)[first]
    assert record["state"] == "accepted"  # survives the re-fold
    second = requests.open_request(
        to=store.project_slug(project), ask="a second, unrelated ask",
        why=WHY, channel="cli-tty", project_dir=sender_slug)
    with pytest.raises(requests.RequestError):
        requests.accept(second, channel="cli-agent", project_dir=project)


def test_forged_agent_accepted_row_on_a_covered_work_ask_lands_in_the_fold(
        project):
    """Proves the gate lives in the fold, not only in `accept()` — built
    directly against `fold`, with `_origin_slug` stamped by hand on the
    founder row the way `recipient_join` stamps it at scan time, and the
    resolved policy set injected the way the three composers inject it."""
    ruling_id, sha = _cover(project, "p-forged-sender")
    opened = requests._stamp("opened", "q-0123456789ab", "cli-tty")
    opened.update({"to": store.project_slug(project), "ask": ASK, "why": WHY})
    opened["_origin_slug"] = "p-forged-sender"
    accepted = requests._stamp("accepted", "q-0123456789ab", "cli-agent")
    accepted["under_ruling"] = ruling_id
    accepted["policy_sha256"] = sha
    policies = refutations.request_policy_history(project_dir=project)
    record = fold_rows([opened, accepted], policies=policies)["q-0123456789ab"]
    assert record["state"] == "accepted"
    assert record["accepted_by"] == "agent"
    assert record["accepted_under"] == ruling_id


def test_forged_accepted_row_with_the_right_ruling_id_but_a_wrong_sha_is_inert(
        project):
    """#961 slice 4 review round 2 (M4): the RIGHT `under_ruling` id alone
    proves nothing — the hash binds the row to the SPECIFIC policy grant the
    ruling displayed when it activated, the same reasoning `check_sha256`
    already enforces for #943's own check binding. A forged row citing the
    genuine, currently-covering ruling's id but a DIFFERENT, well-formed
    (truthy) sha256 must stay inert exactly like an unrelated ruling id
    would."""
    ruling_id, _sha = _cover(project, "p-wrong-sha-sender")
    opened = requests._stamp("opened", "q-0123456789ab", "cli-tty")
    opened.update({"to": store.project_slug(project), "ask": ASK, "why": WHY})
    opened["_origin_slug"] = "p-wrong-sha-sender"
    accepted = requests._stamp("accepted", "q-0123456789ab", "cli-agent")
    accepted["under_ruling"] = ruling_id
    accepted["policy_sha256"] = "f" * 64  # well-formed, but not the real hash
    policies = refutations.request_policy_history(project_dir=project)
    record = fold_rows([opened, accepted], policies=policies)[
        "q-0123456789ab"]
    assert record["state"] == "open"
    assert record["accepted_by"] is None


def test_forged_accepted_row_naming_a_ruling_the_policy_set_does_not_grant_is_inert(
        project):
    """The row's own `under_ruling`/`policy_sha256` stamp is never the gate
    on its own — an agent claiming coverage the caller's own active rulings
    do not currently grant must stay inert, the same reasoning the deleted
    `--by human` flag was refused for."""
    opened = requests._stamp("opened", "q-0123456789ab", "cli-tty")
    opened.update({"to": store.project_slug(project), "ask": ASK, "why": WHY})
    opened["_origin_slug"] = "p-forged-sender-2"
    accepted = requests._stamp("accepted", "q-0123456789ab", "cli-agent")
    accepted["under_ruling"] = "r-000000000000"
    accepted["policy_sha256"] = "0" * 64
    record = fold_rows([opened, accepted], policies=frozenset())[
        "q-0123456789ab"]
    assert record["state"] == "open"
    assert record["accepted_by"] is None


def test_forged_accepted_row_on_a_covered_to_human_ask_is_inert_in_the_fold(
        project):
    """Fold-side boundary parity for `to_human`, built directly against
    `fold` so it cannot be satisfied by `accept()`'s OWN independent
    `to_human` refusal at the write boundary — `_kind_of` already forces
    `to_human` to `kind == "work"`, so without the fold's own `not
    current["to_human"]` guard a covering `work` ruling would land this row
    on the kind check alone, the exact slip-through the design's own worked
    example warns about."""
    sender_slug = _seed_bucket("/p/req-forged-to-human-sender")
    ruling_id, sha = _cover(project, sender_slug)
    opened = requests._stamp("opened", "q-0123456789ab", "cli-tty")
    opened.update({"to": store.project_slug(project), "ask": ASK, "why": WHY,
                   "to_human": True})
    opened["_origin_slug"] = sender_slug
    accepted = requests._stamp("accepted", "q-0123456789ab", "cli-agent")
    accepted["under_ruling"] = ruling_id
    accepted["policy_sha256"] = sha
    policies = refutations.request_policy_history(project_dir=project)
    record = fold_rows([opened, accepted], policies=policies)[
        "q-0123456789ab"]
    assert record["state"] == "open"
    assert record["accepted_by"] is None


def test_forged_accepted_row_citing_a_candidate_rulings_hash_is_inert_in_the_fold(
        project):
    """Fold-side boundary parity for the candidate case: a ruling that was
    PROPOSED but never ratified never reaches `active_request_policies` or
    `request_policy_history` (both require `state == "active"`), so a
    forged row citing its hash is inert even though the hash is real and
    well-formed."""
    ruling_id = refutations.assert_ruling(
        subject="candidate grant", verdict="never ratified",
        scope="cross-project requests", evidence=["issue:961"],
        channel="cli-agent",  # candidate: never ratified
        request_policy={"sender": "p-candidate-sender", "kind": "work",
                        "verb": "accept", "by": "agent"},
        project_dir=project)
    sha = refutations.get(ruling_id, project_dir=project)["request_policy"]["sha256"]
    opened = requests._stamp("opened", "q-0123456789ab", "cli-tty")
    opened.update({"to": store.project_slug(project), "ask": ASK, "why": WHY})
    opened["_origin_slug"] = "p-candidate-sender"
    accepted = requests._stamp("accepted", "q-0123456789ab", "cli-agent")
    accepted["under_ruling"] = ruling_id
    accepted["policy_sha256"] = sha
    policies = refutations.request_policy_history(project_dir=project)
    record = fold_rows([opened, accepted], policies=policies)[
        "q-0123456789ab"]
    assert record["state"] == "open"


def test_a_forged_row_with_a_current_order_citing_an_overturned_hash_is_inert(
        project):
    """The interval fix's own point: a row forged directly via
    `requests.append` (never landed through `accept()`) that cites a
    ruling+hash pair which was once legitimately active but has SINCE been
    overturned is now INERT, because its own `order` (stamped at forge
    time, after the overturn) falls outside every interval that hash ever
    held. This is the boundary-parity case `accept()`'s write boundary
    already refused (proven above); the fold now refuses it too, closing
    the gap the first, monotonic-set implementation of `request_policy_
    history` left open."""
    sender_slug = _seed_bucket("/p/req-forged-post-overturn-sender")
    ruling_id, sha = _cover(project, sender_slug)
    refutations.retire(ruling_id, channel="cli-tty", project_dir=project)
    opened = requests._stamp("opened", "q-0123456789ab", "cli-tty")
    opened.update({"to": store.project_slug(project), "ask": ASK, "why": WHY})
    opened["_origin_slug"] = sender_slug
    accepted = requests._stamp("accepted", "q-0123456789ab", "cli-agent")
    accepted["under_ruling"] = ruling_id
    accepted["policy_sha256"] = sha  # order: stamped NOW, after the retire
    policies = refutations.request_policy_history(project_dir=project)
    record = fold_rows([opened, accepted], policies=policies)[
        "q-0123456789ab"]
    assert record["state"] == "open"
    assert record["accepted_by"] is None


def test_disclosed_gap_a_backdated_forged_row_inside_an_old_window_still_lands(
        project):
    """DOCUMENTED LIMITATION, not a passing-by-accident test: the interval
    check compares the accepted row's own `order` against the window a
    grant was active for, and `order` is a value the row's OWN forger
    controls (`_stamp(..., now_ns=...)`, the same escape hatch every
    `order`-sorted ledger in this codebase already accepts — a caller with
    `requests.append` access already stands inside the trust boundary that
    assumes). A row that backdates its `order` into a window that WAS
    legitimately open for that exact ruling id and hash is indistinguishable
    from a genuine accept made then: nothing on either ledger's own row
    carries a cross-ledger physical timestamp `order` cannot itself be told
    apart from. Pinned here so a future change to `request_policy_history`
    that silently narrows or widens this is a visible diff, not a surprise."""
    sender_slug = _seed_bucket("/p/req-backdated-forged-sender")
    ruling_id, sha = _cover(project, sender_slug)
    # Two throwaway stamps capture two real `order` values while the ruling
    # is genuinely active, opened-before-accepted (fold requires a founder
    # to have the SMALLER order or the lifecycle row orphans) — both are
    # what the backdated rows below will be forced to carry.
    opened_order = requests._stamp("opened", "q-0000000000aa", "cli-tty")["order"]
    accepted_order = requests._stamp("accepted", "q-0000000000ab",
                                     "cli-agent")["order"]
    refutations.retire(ruling_id, channel="cli-tty", project_dir=project)
    opened = requests._stamp("opened", "q-0123456789ab", "cli-tty",
                             now_ns=opened_order)
    opened.update({"to": store.project_slug(project), "ask": ASK, "why": WHY})
    opened["_origin_slug"] = sender_slug
    accepted = requests._stamp("accepted", "q-0123456789ab", "cli-agent",
                               now_ns=accepted_order)
    accepted["under_ruling"] = ruling_id
    accepted["policy_sha256"] = sha
    policies = refutations.request_policy_history(project_dir=project)
    record = fold_rows([opened, accepted], policies=policies)[
        "q-0123456789ab"]
    assert record["state"] == "accepted"  # the disclosed residual, pinned


def test_fold_with_no_policies_argument_leaves_every_covered_accept_inert(
        project):
    """NEGATIVE CONTROL (#961 slice 4's own minimum test list): `fold(rows)`
    with the default empty `policies` leaves every agent accept under a
    ruling stamp inert, even when the row carries a genuinely valid
    `under_ruling`/`policy_sha256` pair — the injection is the enforcement,
    a stamp alone proves nothing. This is the exact defect class slice 1 and
    #978 already found once each: a rule enforced at one boundary and not
    another."""
    ruling_id, sha = _cover(project, "p-negative-control-sender")
    opened = requests._stamp("opened", "q-0123456789ab", "cli-tty")
    opened.update({"to": store.project_slug(project), "ask": ASK, "why": WHY})
    opened["_origin_slug"] = "p-negative-control-sender"
    accepted = requests._stamp("accepted", "q-0123456789ab", "cli-agent")
    accepted["under_ruling"] = ruling_id
    accepted["policy_sha256"] = sha
    record = fold_rows([opened, accepted])["q-0123456789ab"]  # no policies
    assert record["state"] == "open"
    assert record["accepted_by"] is None


def test_an_empty_origin_slug_matches_no_policy(project):
    """A self-addressed or otherwise unresolved origin (an empty
    `_origin_slug`, the default `records()`/`sender_join()` give every
    founder) must match nothing — no ruling's `sender` is ever the empty
    string, so this is belt-and-suspenders, pinned directly."""
    # No ruling can even name an empty sender (`_policy` refuses one), so
    # this proves the fold side directly instead: a row with NO
    # `_origin_slug` at all (the ordinary shape `records()`/`sender_join()`
    # give every founder) against a policy set that DOES cover a real
    # sender, and confirms the empty case still matches nothing.
    other_ruling_id, other_sha = _cover(project, "p-empty-origin-sender")
    opened = requests._stamp("opened", "q-0123456789ab", "cli-tty")
    opened.update({"to": store.project_slug(project), "ask": ASK, "why": WHY})
    # no _origin_slug stamped at all — the self-addressed / records()/
    # sender_join() shape.
    accepted = requests._stamp("accepted", "q-0123456789ab", "cli-agent")
    accepted["under_ruling"] = other_ruling_id
    accepted["policy_sha256"] = other_sha
    policies = refutations.request_policy_history(project_dir=project)
    record = fold_rows([opened, accepted], policies=policies)[
        "q-0123456789ab"]
    assert record["state"] == "open"


def test_fold_is_deterministic_under_reorder_for_a_covered_work_accept(
        project):
    ruling_id, sha = _cover(project, "p-reorder-sender")
    opened = requests._stamp("opened", "q-0123456789ab", "cli-tty")
    opened.update({"to": store.project_slug(project), "ask": ASK, "why": WHY})
    opened["_origin_slug"] = "p-reorder-sender"
    accepted = requests._stamp("accepted", "q-0123456789ab", "cli-agent")
    accepted["under_ruling"] = ruling_id
    accepted["policy_sha256"] = sha
    policies = refutations.request_policy_history(project_dir=project)
    forward = fold_rows([opened, accepted], policies=policies)[
        "q-0123456789ab"]
    backward = fold_rows([accepted, opened], policies=policies)[
        "q-0123456789ab"]
    assert forward == backward
    assert forward["state"] == "accepted"


def test_a_shape_invalid_duplicate_opened_in_an_earlier_order_bucket_cannot_steal_the_origin(
        project):
    """#961 slice 4 review round 2 (C1): the exact plant the blind review
    found reproduced directly against `fold`. A stranger who controls a
    foreign bucket writes an INVALID `opened` row (an empty `ask`, so it can
    never found anything on its own) for the SAME request id the genuine
    sender minted, stamped with `_origin_slug` naming a PARTNER project a
    ruling actually covers, ordered EARLIER than the genuine founder.

    Before this fix the fold's coverage check read origin from a separate,
    shape-blind pre-pass (`_founder_origin_by_id`) that returned whichever
    `opened` row was first by order with no shape check at all, so the
    invalid row's bucket won the origin race even though it could never
    found the record's `kind`/`ask`/`to` — a stranger's work ask landed
    agent-accepted under a grant that named the partner, never the actual
    sender. `_founder_by_id` closes it by construction: the identical shape
    check applies before EITHER field is read off a row, so an invalid row
    cannot win origin any more than it could win kind."""
    ruling_id, sha = _cover(project, "p-partner")
    base = 1_700_000_001 * 10 ** 9
    genuine = requests._stamp("opened", "q-0123456789ab", "cli-tty",
                              now_ns=base + 1_000_000_000)
    genuine.update({"to": store.project_slug(project), "ask": ASK, "why": WHY})
    genuine["_origin_slug"] = "p-stranger"
    planted = requests._stamp("opened", "q-0123456789ab", "cli-tty",
                              now_ns=base)  # earlier order than the genuine row
    planted.update({"to": store.project_slug(project), "ask": "", "why": ""})
    planted["_origin_slug"] = "p-partner"
    accepted = requests._stamp("accepted", "q-0123456789ab", "cli-agent")
    accepted["under_ruling"] = ruling_id
    accepted["policy_sha256"] = sha
    policies = refutations.request_policy_history(project_dir=project)
    record = fold_rows([planted, genuine, accepted],
                           policies=policies)["q-0123456789ab"]
    assert record["from_slug"] == "p-stranger"
    assert record["state"] == "open"
    assert record["accepted_by"] is None
    assert record["accepted_under"] is None


def test_a_valid_duplicate_opened_in_a_third_bucket_at_an_earlier_order_does_not_move_origin_or_kind(
        project):
    """The other half of C1's own test list: a VALID duplicate `opened` row
    (shape-legal, a real `to`/`ask`) planted in a THIRD bucket at an earlier
    order must still lose to first-writer-wins — the founder-plus-
    disagreement rule the docstring describes is unchanged, only WHEN it
    runs moved. Both rows agree on `kind` (`work`), so this isolates
    first-writer-wins on ORIGIN alone from the separate kind-disagreement
    rule (covered by its own tests elsewhere): the earlier VALID row founds
    both fields; the later, genuine duplicate changes neither."""
    base = 1_700_000_002 * 10 ** 9
    earlier_valid = requests._stamp("opened", "q-0123456789ab", "cli-tty",
                                    now_ns=base)
    earlier_valid.update({"to": store.project_slug(project),
                          "ask": "the first, valid ask", "why": WHY})
    earlier_valid["_origin_slug"] = "p-first-writer"
    later_duplicate = requests._stamp("opened", "q-0123456789ab", "cli-tty",
                                      now_ns=base + 1_000_000_000)
    later_duplicate.update({"to": store.project_slug(project), "ask": ASK,
                            "why": WHY})
    later_duplicate["_origin_slug"] = "p-second-writer"
    record = fold_rows([earlier_valid, later_duplicate],
                           policies=frozenset())["q-0123456789ab"]
    assert record["from_slug"] == "p-first-writer"
    assert record["kind"] == "work"


def test_a_planted_origin_slug_on_a_local_opened_row_is_inert_on_recipient_join(
        project):
    """#1083 Hole A: `events()` copies a persisted line whole (`copy =
    dict(row)`, requests.py's own `events()`), and `policy.admit_row`
    scrubs only named text fields — never `_origin_slug` — so a row
    written into a project's OWN `requests.jsonl` that carries a planted
    `_origin_slug` used to read back with it. `recipient_join`'s local
    branch never re-stamped such a row before this fix, so a ratified
    ruling covering agent accepts from a donor project could be walked
    straight through for a row that never actually left this project's own
    bucket. The founder's real origin for a row THIS project appended
    locally must always be "", never a slug the row itself claims, so the
    accept stays inert regardless of the ruling id/hash it cites."""
    donor = _seed_bucket("/p/req-1083-donor")
    ruling_id, sha = _cover(project, donor)
    my_slug = store.project_slug(project)
    q_id = "q-0123456789ab"
    opened = requests._stamp("opened", q_id, "cli-tty")
    opened.update({"to": my_slug, "ask": ASK, "why": WHY})
    opened["_origin_slug"] = donor  # planted: this row never left this bucket
    assert requests.append(opened, project_dir=project, writer=Writer.HUMAN)
    accepted = requests._stamp("accepted", q_id, "cli-agent")
    accepted["under_ruling"] = ruling_id
    accepted["policy_sha256"] = sha
    assert requests.append(accepted, project_dir=project, writer=Writer.HUMAN)
    record = requests.recipient_join(project_dir=project)[q_id]
    assert record["from_slug"] == ""
    assert record["state"] == "open"
    assert record["accepted_by"] is None
    assert record["accepted_under"] is None


def test_a_ruling_covered_agent_accept_renders_the_same_on_request_list_and_request_inbox(
        project):
    """#1083: `listing()` (the `request list` surface) folded with NO
    policies at all, while `recipient_join` (the `request inbox` surface)
    already injected `_request_policy_history`. A `work` ask a ruling let
    the recipient's agent accept therefore rendered `accepted` on the
    recipient's own inbox and stayed `open` on the sender's `request list`
    for the identical record.

    A flat, single-ledger fix (`listing()` calling `_request_policy_history
    (project_dir)`, matching `sender_join()`'s pre-existing call shape) was
    tried first and PROVED insufficient, reported before this test was
    written this way: `_covered_by_policy` matches `current["from_slug"]`,
    always `""` for a local founder, against a `sender` field a policy
    tuple carries — a single flat resolution of THIS reading project's own
    ledger can never be the RECIPIENT's ledger for a genuinely foreign ask.
    The real fix is `policies_by_to` (`_policies_by_to`, above): resolved
    PER RECORD from that record's own `to`, mirroring `pending.
    _foreign_request_counts`'s existing per-recipient cache, plus
    `own_slug`/`_covered_by_policy`'s alias-widened fallback so a LOCAL
    founder's identity is this composer's own bucket, never an empty,
    permanently-unmatchable string."""
    sender_slug = _seed_bucket("/p/req-1083-parity-sender")
    _cover(project, sender_slug)
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY, channel="cli-tty",
        project_dir=sender_slug)
    requests.accept(q_id, channel="cli-agent", project_dir=project)
    inbox_record = requests.recipient_join(project_dir=project)[q_id]
    list_record = {r["request_id"]: r
                   for r in requests.listing(project_dir=sender_slug)}[q_id]
    joined_record = requests.sender_join(project_dir=sender_slug)[q_id]
    assert inbox_record["state"] == "accepted"
    assert list_record["state"] == inbox_record["state"] == "accepted"
    assert joined_record["state"] == "accepted"
    assert list_record["accepted_under"] == inbox_record["accepted_under"]
    assert joined_record["accepted_under"] == inbox_record["accepted_under"]
    assert list_record["accepted_under"] is not None


def test_a_ratified_policy_in_one_recipients_ledger_never_covers_an_ask_addressed_to_another(
        project):
    """#1083: the cross-recipient authority leak a naive `policies` union
    would open, pinned directly. Two DIFFERENT recipients (`project`, the
    fixture, and a second project this test seeds) each receive an ask from
    the SAME sender. Only `project` ratifies a covering ruling; the second
    recipient never does. Read from the SENDER's own side (`listing()`/
    `sender_join()`, which fold both records in the SAME call and therefore
    resolve `policies_by_to` for both recipients at once), the ask
    addressed to `project` must land `accepted`; the ask addressed to the
    OTHER recipient — same sender, same ruling id/hash forged onto it —
    must stay `open`, because that recipient's own ledger never granted
    anything."""
    other_recipient = _seed_bucket("/p/req-1083-other-recipient")
    sender_slug = _seed_bucket("/p/req-1083-leak-sender")
    ruling_id, sha = _cover(project, sender_slug)
    covered_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY, channel="cli-tty",
        project_dir=sender_slug)
    requests.accept(covered_id, channel="cli-agent", project_dir=project)
    uncovered_id = requests.open_request(
        to=other_recipient, ask="a second, unrelated ask", why=WHY,
        channel="cli-tty", project_dir=sender_slug)
    # Forge the identical genuine ruling id/hash onto an accept addressed to
    # the UNCOVERED recipient — `other_recipient` never ratified anything,
    # so even a real ruling id/hash from a DIFFERENT recipient's ledger must
    # stay inert here. `requests.append` bypasses `accept()`'s own write
    # boundary refusal on purpose, the same forged-row shape every other
    # `_covered_by_policy` test in this file uses.
    forged = requests._stamp("accepted", uncovered_id, "cli-agent")
    forged["under_ruling"] = ruling_id
    forged["policy_sha256"] = sha
    assert requests.append(forged, project_dir=other_recipient, writer=Writer.HUMAN)
    listed = {r["request_id"]: r
             for r in requests.listing(project_dir=sender_slug)}
    joined = requests.sender_join(project_dir=sender_slug)
    assert listed[covered_id]["state"] == "accepted"
    assert joined[covered_id]["state"] == "accepted"
    assert listed[uncovered_id]["state"] == "open"
    assert joined[uncovered_id]["state"] == "open"
    assert listed[uncovered_id]["accepted_by"] is None
    assert joined[uncovered_id]["accepted_by"] is None


def test_a_candidate_ruling_in_the_recipients_ledger_is_inert_on_the_sender_side(
        project):
    """#1083: the per-recipient resolution (`_policies_by_to`) reads
    `refutations.request_policy_history`, which only ever activates a
    RATIFIED ruling — an unratified (candidate) one contributes nothing,
    the same slice 4 guarantee `test_agent_accept_on_a_candidate_ruling_
    is_refused` already pins at the write boundary, proven here on the
    sender-side READ instead."""
    sender_slug = _seed_bucket("/p/req-1083-candidate-sender")
    ruling_id = refutations.assert_ruling(
        subject=f"work asks from {sender_slug}",
        verdict=f"agent may accept work asks from {sender_slug}",
        scope="cross-project requests", evidence=["issue:1083"],
        channel="cli-agent",  # never ratified
        request_policy={"sender": sender_slug, "kind": "work",
                        "verb": "accept", "by": "agent"},
        project_dir=project)
    sha = refutations.get(
        ruling_id, project_dir=project)["request_policy"]["sha256"]
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY, channel="cli-tty",
        project_dir=sender_slug)
    forged = requests._stamp("accepted", q_id, "cli-agent")
    forged["under_ruling"] = ruling_id
    forged["policy_sha256"] = sha
    assert requests.append(forged, project_dir=project, writer=Writer.HUMAN)
    listed = {r["request_id"]: r
             for r in requests.listing(project_dir=sender_slug)}[q_id]
    assert listed["state"] == "open"
    assert listed["accepted_by"] is None


def test_an_unreadable_recipient_ledger_shows_inert_on_the_sender_side_while_the_recipient_shows_accepted(
        project, monkeypatch):
    """#1083: the accepted asymmetry, named directly. A genuine, real
    covered accept lands correctly on the RECIPIENT's own read
    (`recipient_join`, which resolves its OWN ledger directly and pays no
    price for a foreign read failing). The SENDER's own read
    (`listing()`/`sender_join()`) resolves that SAME recipient's ledger
    remotely, through `_policies_by_to`, and `request_policy_history` fails
    OPEN to `frozenset()` on any read error (its own documented posture) —
    so a recipient ledger this call cannot read shows the record as
    inert/`open` on the sender's own surfaces even though the recipient's
    surface, reading locally, correctly shows `accepted`. This is a
    disagreement toward MORE scrutiny on the read that could not verify,
    never the reverse, and is the deliberate, documented shape of a
    fail-open per-recipient resolution — not a bug to chase."""
    sender_slug = _seed_bucket("/p/req-1083-unreadable-sender")
    _cover(project, sender_slug)
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY, channel="cli-tty",
        project_dir=sender_slug)
    requests.accept(q_id, channel="cli-agent", project_dir=project)
    assert requests.recipient_join(
        project_dir=project)[q_id]["state"] == "accepted"
    real_history = refutations.request_policy_history

    def _fail_for_recipient(project_dir=None):
        if project_dir == store.project_slug(project):
            raise OSError("simulated unreadable ruling ledger")
        return real_history(project_dir=project_dir)

    monkeypatch.setattr(refutations, "request_policy_history",
                        _fail_for_recipient)
    listed = {r["request_id"]: r
             for r in requests.listing(project_dir=sender_slug)}[q_id]
    joined = requests.sender_join(project_dir=sender_slug)[q_id]
    assert listed["state"] == "open"
    assert joined["state"] == "open"
    assert listed["accepted_by"] is None
    assert joined["accepted_by"] is None


def test_a_ruling_naming_an_alias_of_the_sending_project_still_covers_an_accept_sent_abroad(
        project, monkeypatch):
    """#1083: `own_slug`'s alias-widened fallback (`_covered_by_policy`,
    `{own_slug} | buckets.aliases_for(own_slug)`), pinned directly. NOT the
    self-addressed shape (the boundary-parity review caught that: a
    self-referential ruling must never cover a self-addressed accept
    anywhere, `fold`'s own `current["to"] != own_slug` gate — see the
    dedicated test above) — this is the ORDINARY "sent abroad" case
    `listing()`/`sender_join()`'s fallback exists for: this project sends
    an ask to a DIFFERENT recipient, whose own ruling ledger names the
    sender by an OLD, pre-migration slug rather than this project's CURRENT
    one. `buckets.aliases_for` is monkeypatched directly (the READ side
    `_covered_by_policy`'s fallback calls) rather than driving a real
    `migrate()` receipt through `buckets.py`, the same boundary-precision
    style this file already uses for `_covered_by_policy`'s other
    forged-row tests."""
    my_slug = store.project_slug(project)
    old_slug = "-p-req-1083-old-alias"
    recipient_slug = _seed_bucket("/p/req-1083-alias-recipient")
    real_aliases_for = requests.buckets.aliases_for

    def _fake_aliases_for(slug):
        if slug == my_slug:
            return frozenset({old_slug})
        return real_aliases_for(slug)

    ruling_id, sha = _cover(recipient_slug, old_slug)
    q_id = requests.open_request(
        to=recipient_slug, ask=ASK, why=WHY, channel="cli-tty",
        project_dir=project)
    forged = requests._stamp("accepted", q_id, "cli-agent")
    forged["under_ruling"] = ruling_id
    forged["policy_sha256"] = sha
    assert requests.append(forged, project_dir=recipient_slug, writer=Writer.HUMAN)
    monkeypatch.setattr(requests.buckets, "aliases_for", _fake_aliases_for)
    listed = {r["request_id"]: r
             for r in requests.listing(project_dir=project)}[q_id]
    joined = requests.sender_join(project_dir=project)[q_id]
    assert listed["state"] == "accepted"
    assert listed["accepted_under"] == ruling_id
    assert joined["state"] == "accepted"
    assert joined["accepted_under"] == ruling_id


def test_every_fold_call_site_receives_policies_and_stamped_rows(
        project, monkeypatch):
    """#1083: an enumeration test so a new composer cannot skip either half
    of the invariant silently. `requests.fold` is patched on the shared
    module — `pending.py` imports `requests` as a module and looks the
    attribute up at call time, so this reaches all five sites named in the
    issue: `records`, `listing`, `sender_join`, `recipient_join`, and
    `pending._foreign_request_counts`. Asserts every row handed to `fold`
    carries an `_origin_slug` key (even when the value is "") and that
    EITHER `policies` (the flat, single-recipient shape `recipient_join`
    and `pending` use) OR `policies_by_to` (the per-recipient shape
    `records`/`listing`/`sender_join` use, since one call can address
    several different recipients) was passed explicitly at every call,
    never left at the bare `frozenset()`/`None` defaults."""
    donor = _seed_bucket("/p/req-1083-enum-sender")
    _cover(project, donor)
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY, channel="cli-tty",
        project_dir=donor)
    requests.accept(q_id, channel="cli-agent", project_dir=project)

    real_fold = requests.fold
    calls = []

    def _tracking(rows, inputs):
        calls.append((list(rows), inputs))
        return real_fold(rows, inputs)

    monkeypatch.setattr(requests, "fold", _tracking)

    requests.records(project_dir=project)
    requests.listing(project_dir=donor)
    requests.sender_join(project_dir=donor)
    requests.recipient_join(project_dir=project)
    pending.foreign_counts(project_dir=donor)

    assert len(calls) >= 5
    for rows, inputs in calls:
        assert isinstance(inputs, requests.FoldInputs), (
            "a fold call site built no FoldInputs")
        for row in rows:
            assert "_origin_slug" in row, f"unstamped row reached fold: {row}"


def test_sender_rows_stamps_origin_on_both_local_and_foreign_rows(project):
    """Mirrors what `recipient_join` already did for foreign rows before
    this fix: `_sender_rows` must stamp `_origin_slug` on every row it
    hands to a fold, not only the ones a caller happens to inspect. Local
    rows (this project's own bucket) get "", the recipient's own foreign
    verdict row gets the recipient's slug — the same convention
    `recipient_join` already used for the opposite direction."""
    recipient_slug = _seed_bucket("/p/req-1083-sender-rows")
    q_id = _open(project, to=recipient_slug)
    requests.accept(q_id, channel="cli-tty", project_dir=recipient_slug)
    grouped = requests._sender_rows(project_dir=project)
    rows = grouped[q_id]
    local = [r for r in rows if r.get("event") == "opened"]
    foreign = [r for r in rows if r.get("event") == "accepted"]
    assert local and local[0]["_origin_slug"] == ""
    assert foreign and foreign[0]["_origin_slug"] == recipient_slug


def test_covered_by_policy_matches_by_full_identity_not_substring():
    """Regression, pinned directly against `_covered_by_policy`: `sender in
    origin_slugs` must be SET membership, never substring containment.
    #1083 briefly introduced exactly this bug at `accept()`'s own write
    boundary — `_covered_by_policy(synthetic, origin_slug, history)` passed
    a bare STRING where the widened signature now expects a set, and
    `sender in "a-string"` silently does substring matching in Python
    instead of raising a type error. Caught by code review, not by any
    existing test: the write-boundary test that exercises this exact path
    (`test_a_ruling_covered_agent_accept_renders_the_same_on_request_list_
    and_request_inbox`, above) happens to check a sender identical to the
    origin, where self-substring is trivially true and hides the bug."""
    row = {"under_ruling": "r-abc123456789", "policy_sha256": "f" * 64,
          "order": 100}
    # #961 slice 5: the tuple widened by one field (`to`, index 1, `""` on
    # every `verb=accept` grant).
    policies = frozenset({
        ("-p-req", "", "work", "accept", "agent", "r-abc123456789", "f" * 64,
         0, None)})
    # "-p-req" IS a substring of "-p-req-real-sender" but not equal to it —
    # a real accept from the LONGER, different sender must stay uncovered.
    assert not requests._covered_by_policy(
        row, frozenset({"-p-req-real-sender"}), policies, kind="work")
    # The genuine, exact match still covers.
    assert requests._covered_by_policy(
        row, frozenset({"-p-req"}), policies, kind="work")
    # ...and only for the kind the grant names.
    assert not requests._covered_by_policy(
        row, frozenset({"-p-req"}), policies, kind="info")


def test_a_self_ratified_policy_never_covers_a_self_addressed_accept_anywhere(
        project):
    """#1083, the boundary-parity break the team lead's review caught: a
    project that ratifies a `verb=accept` policy naming ITS OWN slug as
    `sender` must never get its own agent-covered accept on a self-
    addressed ask (`to == own project`) — the fold must never be MORE
    permissive than `accept()`'s own write boundary, which already refuses
    this (a self-addressed `origin_slug == ""` returns `None` from
    `_resolve_covering_ruling` before any dry run runs, so no ruling, real
    or forged, was ever able to authorize this through the ordinary path).

    (a) `accept(channel="cli-agent")` on the self-addressed ask is refused,
    unchanged, proving the write boundary still holds.
    (b) A raw, FORGED `accepted` row citing the genuine ruling id and hash
    is inert on every one of the four fold composers alike — `records()`
    and `recipient_join()` (which pass no `own_slug` at all for exactly
    this reason) and `listing()`/`sender_join()` (which DO pass `own_slug`
    for the ordinary "sent abroad" case, but `fold`'s own `current["to"] !=
    own_slug` gate refuses to apply the fallback here since `to == own_
    slug`). Before the `to != own_slug` gate was added, this half was RED
    for `listing()`/`sender_join()`: `own_slug`'s fallback matched the
    self-referential ruling with no way to distinguish a self-addressed ask
    from an ordinary one sent abroad."""
    my_slug = store.project_slug(project)
    ruling_id, sha = _cover(project, my_slug)
    q_id = requests.open_request(to=my_slug, ask=ASK, why=WHY,
                                 channel="cli-tty", project_dir=project)
    with pytest.raises(requests.RequestError):
        requests.accept(q_id, channel="cli-agent", project_dir=project)
    assert requests.recipient_join(project_dir=project)[q_id]["state"] == "open"
    forged = requests._stamp("accepted", q_id, "cli-agent")
    forged["under_ruling"] = ruling_id
    forged["policy_sha256"] = sha
    assert requests.append(forged, project_dir=project, writer=Writer.HUMAN)
    listed = {r["request_id"]: r
             for r in requests.listing(project_dir=project)}[q_id]
    joined = requests.sender_join(project_dir=project)[q_id]
    recorded = requests.records(project_dir=project)[q_id]
    inboxed = requests.recipient_join(project_dir=project)[q_id]
    for label, record in (("listing", listed), ("sender_join", joined),
                          ("records", recorded), ("recipient_join", inboxed)):
        assert record["state"] == "open", f"{label} wrongly covered"
        assert record["accepted_by"] is None, f"{label} wrongly covered"
        assert record["accepted_under"] is None, f"{label} wrongly covered"


def test_a_policy_covered_accept_then_agent_done_lands_done(project):
    """Full path (design section 8's own worked example): human opens a
    work ask, the recipient's human ratifies a covering policy ruling, the
    recipient's agent accepts, then closes it — `done` lands directly, the
    same composition slice 3 already proved for `info`."""
    sender_slug = _seed_bucket("/p/req-full-path-sender")
    _cover(project, sender_slug)
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY, channel="cli-tty",
        project_dir=sender_slug)
    requests.accept(q_id, channel="cli-agent", project_dir=project)
    owed = requests.owed_renderable(project_dir=project)
    assert q_id in [r["request_id"] for r in owed["rows"]]
    requests.done(q_id, channel="cli-agent", evidence="handled per the ruling",
                 project_dir=project)
    record = requests.recipient_join(project_dir=project)[q_id]
    assert record["state"] == "done"
    assert record["done_claimed"] is True


def test_an_info_record_reaches_a_pending_agent_claim(project):
    """Receiver consent: the fold's `done_pending` branch holds an agent's
    `done` on an `info` ask nobody accepted, the same as on `work`. Forged
    via `append`, bypassing `requests.done()` entirely, so this pins the
    FOLD's own invariant rather than the wrapper's."""
    q_id = _open(project, channel="cli-tty", kind="info")
    row = requests._stamp("done", q_id, "cli-agent")
    row["evidence"] = "a forged completion claim on an info ask"
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["done_pending"] is True
    assert record["done_claimed"] is True


def test_human_verdicts_move_the_record(project):
    q_id = _open(project)
    requests.needs_info(q_id, channel="cli-tty", note="which release?",
                        project_dir=project)
    assert requests.get(q_id, project_dir=project)["state"] == "needs-info"
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "accepted"
    assert record["verdict_by"] == "human"


def test_rejection_is_sticky(project):
    """D6: a human verdict may never be buried by a later sender event."""
    q_id = _open(project)
    requests.reject(q_id, channel="cli-tty", note="wrong project",
                    project_dir=project)
    for verb in ("accept", "needs_info"):
        with pytest.raises(requests.RequestError):
            getattr(requests, verb)(q_id, channel="cli-tty",
                                    project_dir=project)
    with pytest.raises(requests.RequestError):
        requests.done(q_id, channel="cli-tty", evidence="shipped it",
                      project_dir=project)
    with pytest.raises(requests.RequestError):
        requests.revise(q_id, channel="cli-agent", ask="softer ask",
                        project_dir=project)
    # …and the fold is inert too, for rows that arrive off-path.
    for event in ("accepted", "needs_info", "done", "revised"):
        row = requests._stamp(event, q_id, "cli-tty")
        row["evidence"] = "it is finished"
        row["ask"] = "softer ask"
        requests.append(row, project_dir=project, writer=Writer.HUMAN)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "rejected"
    assert record["ask"] == ASK
    assert record["note"] == "wrong project"


# ---- one verdict per request (#1480 stage 2) ------------------------------
#
# Invariant: the first accept or reject that lands on a request stands. A later
# accept or reject is refused at the write boundary and ignored by the fold,
# through ONE predicate (`standing_verdict`). `needs-info` is not a verdict: it
# asks for more and the sender may revise, so a decision after it still lands.


def test_a_second_verdict_on_the_same_request_is_refused_and_the_fold_keeps_the_first(
        project):
    q_id = _open(project)
    requests.accept(q_id, channel="cli-tty", note="first call",
                    project_dir=project)
    for verb in ("accept", "reject"):
        with pytest.raises(requests.RequestError) as caught:
            getattr(requests, verb)(q_id, channel="cli-tty", note="second call",
                                    project_dir=project)
        assert "was accepted" in str(caught.value)
        assert "first verdict stands" in str(caught.value)
    assert len(_rows(project)) == 2  # opened + the first accepted, nothing else
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "accepted"
    assert record["note"] == "first call"


def test_an_accept_after_a_reject_is_refused(project):
    q_id = _open(project)
    requests.reject(q_id, channel="cli-tty", note="wrong project",
                    project_dir=project)
    with pytest.raises(requests.RequestError) as caught:
        requests.accept(q_id, channel="cli-tty", project_dir=project)
    assert "rejected" in str(caught.value)
    assert requests.get(q_id, project_dir=project)["state"] == "rejected"


def test_needs_info_then_revise_then_accept_still_lands(project):
    q_id = _open(project)
    requests.needs_info(q_id, channel="cli-tty", note="which release?",
                        project_dir=project)
    requests.revise(q_id, channel="cli-agent", ask="review it, release 2",
                    project_dir=project)
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "accepted"
    assert record["revision"] == 1


def test_a_verdict_row_injected_after_the_first_is_ignored_by_the_fold(project):
    q_id = _open(project)
    requests.accept(q_id, channel="cli-tty", note="first call",
                    project_dir=project)
    late = []
    for event in ("rejected", "accepted"):
        row = requests._stamp(event, q_id, "cli-tty")
        row["note"] = "late overwrite"
        assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
        late.append(row["event_id"])
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "accepted"
    assert record["note"] == "first call"
    for event_id in late:
        effect = record["row_effects"][event_id]
        assert effect["effect"] == requests.EFFECT_IGNORED
        assert effect["reason"] == "verdict_stands"


def test_a_same_instant_reject_still_beats_an_accept_under_first_wins(project):
    q_id = _open(project)
    rows = requests.events(project_dir=project)
    instant = rows[0]["order"] + 10 ** 9
    for event in ("accepted", "rejected"):
        rows.append(requests._stamp(event, q_id, "cli-tty", now_ns=instant))
    home = frozenset({store.project_slug(project)})
    for ordering in (rows, list(reversed(rows))):
        assert fold_rows(ordering, home_slugs=home)[q_id]["state"] == "rejected"


def test_a_same_instant_second_verdict_does_not_depend_on_file_order(project):
    q_id = _open(project)
    rows = requests.events(project_dir=project)
    instant = rows[0]["order"] + 10 ** 9
    for event in ("accepted", "accepted"):
        rows.append(requests._stamp(event, q_id, "cli-tty", now_ns=instant))
    home = frozenset({store.project_slug(project)})
    forward = fold_rows(rows, home_slugs=home)[q_id]
    backward = fold_rows(list(reversed(rows)), home_slugs=home)[q_id]
    assert forward == backward


# ---- revise: bounded loop -------------------------------------------------


def test_revise_returns_a_needs_info_record_to_open(project):
    q_id = _open(project)
    requests.needs_info(q_id, channel="cli-tty", note="which release?",
                        project_dir=project)
    requests.revise(q_id, channel="cli-agent", ask="review it for 0.32.0",
                    project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["ask"] == "review it for 0.32.0"
    assert record["revision"] == 1


def test_revise_normalises_only_the_keys_the_caller_set(project):
    """Scar 0042: in an append-only stream the ABSENCE of a key is data."""
    q_id = _open(project, evidence="issue:694")
    requests.revise(q_id, channel="cli-agent", why="the release moved",
                    project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["ask"] == ASK           # untouched, not cleared
    assert record["evidence"] == "issue:694"
    assert record["why"] == "the release moved"


def test_revise_is_capped_and_the_fourth_is_inert_in_the_fold(project):
    q_id = _open(project)
    for n in range(requests.MAX_REVISIONS):
        requests.revise(q_id, channel="cli-agent", ask=f"revision {n}",
                        project_dir=project)
    with pytest.raises(requests.RequestError):
        requests.revise(q_id, channel="cli-agent", ask="revision 3",
                        project_dir=project)
    # Off-path row: the CAP is the fold's, not the CLI's.
    row = requests._stamp("revised", q_id, "cli-agent")
    row["ask"] = "revision 3"
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    record = requests.get(q_id, project_dir=project)
    assert record["revision"] == requests.MAX_REVISIONS
    assert record["ask"] == "revision 2"


def test_revise_needs_something_to_change(project):
    q_id = _open(project)
    with pytest.raises(requests.RequestError):
        requests.revise(q_id, channel="cli-agent", project_dir=project)


# ---- done -----------------------------------------------------------------


def test_done_requires_evidence_and_an_agents_claim_on_an_open_ask_stays_pending(
        project):
    """RENAMED from `test_done_requires_evidence_on_either_channel` (#978):
    this used to also pin the pre-#978 behaviour of an agent `done` landing
    an OPEN work ask straight to `done`. It no longer does — see the #978
    section above for the full behaviour this test used to half-cover."""
    q_id = _open(project)
    with pytest.raises(requests.RequestError):
        requests.done(q_id, channel="cli-agent", evidence="",
                      project_dir=project)
    requests.done(q_id, channel="cli-agent", evidence="merged in PR #712",
                  project_dir=project)
    record = requests.get(q_id, project_dir=project)
    # #978: a work ask nobody has accepted is not settled by an agent's own
    # claim — the record stays open, awaiting a person's accept or reject.
    assert record["state"] == "open"
    assert record["done_pending"] is True
    # D8: an agent's completion claim is labeled until the byte-check.
    assert record["done_by"] == "agent"
    assert record["done_claimed"] is True
    assert record["done_evidence"] == "merged in PR #712"


def test_human_done_is_not_a_claim(project):
    q_id = _open(project)
    requests.done(q_id, channel="cli-tty", evidence="I did it myself",
                  project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["done_by"] == "human"
    assert record["done_claimed"] is False


def test_done_without_evidence_is_inert_in_the_fold(project):
    q_id = _open(project)
    assert requests.append(requests._stamp("done", q_id, "cli-tty"),
                           project_dir=project, writer=Writer.HUMAN)
    assert requests.get(q_id, project_dir=project)["state"] == "open"


# ---- #694 PR 3: done_verified — the session-end byte-check ----------------


def test_verify_done_clears_the_claim_while_the_ask_stays_pending(project):
    """RENAMED from `test_verify_done_writes_a_mechanical_channel_row`
    (#978): the fixture (an agent `done` on a still-open work ask) no
    longer lands `state == "done"` — the byte-check still runs and clears
    `done_claimed`, but it does so without moving `state`. Coverage for the
    ORIGINAL "verify_done writes a mechanical-channel row and lands on a
    genuinely-done record" claim moved to
    `test_done_verified_still_clears_the_claim_on_a_genuinely_done_record`
    above."""
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="merged in PR #712",
                 project_dir=project)
    assert requests.get(q_id, project_dir=project)["done_claimed"] is True
    assert requests.verify_done(q_id, role="assistant",
                                project_dir=project) is True
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["done_pending"] is True
    assert record["done_claimed"] is False
    assert record["done_verified_at"]


def test_verify_done_role_is_capped_and_recorded(project):
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="shipped it",
                 project_dir=project)
    requests.verify_done(q_id, role="x" * 200, project_dir=project)
    rows = [r for r in requests.events(project_dir=project)
            if r.get("event") == "done_verified"]
    assert len(rows[0]["evidence_role"]) <= 64


def test_done_verified_is_inert_on_a_human_done(project):
    """A human `done` is never a claim (D8) — nothing to verify, and a
    stray/duplicate `done_verified` row must not fabricate a verified flag
    on a record that never carried the unverified qualifier."""
    q_id = _open(project)
    requests.done(q_id, channel="cli-tty", evidence="I did it myself",
                 project_dir=project)
    assert requests.get(q_id, project_dir=project)["done_claimed"] is False
    requests.verify_done(q_id, role="human", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["done_claimed"] is False
    assert record["done_verified_at"] is None


def test_done_verified_is_inert_without_a_done_first(project):
    q_id = _open(project)
    requests.verify_done(q_id, role="assistant", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["done_verified_at"] is None


def test_done_verified_on_an_orphan_id_is_written_but_inert(project):
    """D8/PR 3: a `done` an agent completed for a FOREIGN ask is an orphan in
    THIS bucket's own per-bucket fold (its `opened` row lives elsewhere) —
    `verify_done` still writes the row here (where the `done` row lives),
    and the composer's read-through is what makes it meaningful."""
    foreign = "q-0123456789ab"
    assert requests.verify_done(foreign, role="assistant",
                                project_dir=project) is True
    assert requests.records(project_dir=project) == {}
    assert any(r.get("event") == "done_verified"
              for r in requests.events(project_dir=project))


def test_done_verified_is_deterministic_under_reorder(project):
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="shipped it",
                 project_dir=project)
    requests.verify_done(q_id, role="assistant", project_dir=project)
    rows = requests.events(project_dir=project)
    forward = fold_rows(rows)[q_id]
    backward = fold_rows(list(reversed(rows)))[q_id]
    assert forward == backward
    assert forward["done_claimed"] is False


# ---- #978: an agent's completion claim on a work ask is not a verdict -----
#
# The #961 amendment's own sentence: an agent answering a `work` ask uses
# `done --evidence` as today, and the ask stays owed until a person accepts,
# rejects, or ratifies a reclassification. `done` never enforced that — it
# refused only `rejected` — so an agent could clear a human's decision queue
# with one row. Gated in the FOLD (`done_pending`), the same posture #972
# gave `kind` itself, because `requests.append` is public and validates no
# payload field.


def test_agent_done_on_an_open_work_ask_claims_completion_without_moving_state(
        project):
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["done_pending"] is True
    assert record["done_claimed"] is True
    assert record["done_by"] == "agent"
    assert record["done_evidence"] == "shipped in abc123"


def test_agent_done_on_a_needs_info_work_ask_also_stays_pending(project):
    q_id = _open(project)
    requests.needs_info(q_id, channel="cli-tty", note="which release?",
                        project_dir=project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "needs-info"
    assert record["done_pending"] is True


def test_a_forged_done_row_via_append_lands_pending_too(project):
    """`requests.append` is public and validates no payload field — the same
    lesson #961 already learned for `kind` — so a caller that skips
    `requests.done()` and appends the row directly must land in the same
    place the wrapper does. Proves the gate lives in the FOLD, not only in
    the `done()` wrapper."""
    q_id = _open(project)
    row = requests._stamp("done", q_id, "cli-agent")
    row["evidence"] = "a forged completion claim"
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["done_pending"] is True


def test_human_done_on_an_open_work_ask_still_lands_as_done(project):
    q_id = _open(project)
    requests.done(q_id, channel="cli-tty", evidence="shipped it myself",
                 project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "done"
    assert record["done_pending"] is False
    assert record["done_claimed"] is False


def test_agent_done_on_an_unaccepted_info_ask_is_a_pending_claim(project):
    q_id = _open(project, channel="cli-tty", kind="info")
    requests.done(q_id, channel="cli-agent", evidence="we use project_dir",
                 project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["done_pending"] is True
    assert record["done_claimed"] is True


def test_agent_done_on_an_accepted_work_ask_still_lands_as_done(project):
    q_id = _open(project)
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "done"
    assert record["done_pending"] is False
    assert record["done_claimed"] is True


def test_a_second_agent_claim_replaces_the_first(project):
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="first pass",
                 project_dir=project)
    requests.done(q_id, channel="cli-agent", evidence="second, corrected pass",
                 project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["done_pending"] is True
    assert record["done_evidence"] == "second, corrected pass"


def test_human_accept_after_a_pending_claim_lands_it_as_done(project):
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    requests.accept(q_id, channel="cli-tty", note="looks right",
                    project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "done"
    assert record["done_pending"] is False
    assert record["done_claimed"] is True
    assert record["done_evidence"] == "shipped in abc123"
    assert record["done_by"] == "agent"
    assert record["verdict_by"] == "human"
    assert record["note"] == "looks right"


def test_human_reject_after_a_pending_claim_lands_rejected_with_evidence_kept(
        project):
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    requests.reject(q_id, channel="cli-tty", note="not actually shipped",
                    project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "rejected"
    assert record["done_pending"] is False
    assert record["done_evidence"] == "shipped in abc123"


def test_needs_info_after_a_pending_claim_keeps_the_claim_pending(project):
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    requests.needs_info(q_id, channel="cli-tty", note="which environment?",
                        project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "needs-info"
    assert record["done_pending"] is True
    assert record["done_claimed"] is True
    assert record["done_evidence"] == "shipped in abc123"


# ---- #1021: `done` is terminal for a verdict row --------------------------


def test_a_duplicate_human_accept_on_a_done_record_keeps_it_done(project):
    """#1021: a replayed decide (host restart, a second press) must not put
    the work back on the owed list. The duplicate row is counted in history
    and nothing else moves."""
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    requests.accept(q_id, channel="cli-tty", note="looks right",
                    project_dir=project)
    landed = requests.get(q_id, project_dir=project)
    assert landed["state"] == "done"
    requests.accept(q_id, channel="cli-tty", note="looks right",
                    project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "done"
    assert record["done_pending"] is False
    assert record["done_claimed"] is True
    assert record["done_evidence"] == "shipped in abc123"
    assert record["done_by"] == "agent"
    assert record["verdict_by"] == "human"
    assert record["history_count"] == landed["history_count"] + 1
    assert record["updated_at"] == landed["updated_at"]


def test_done_verified_still_lands_after_a_duplicate_accept(project):
    """#1021: the session-end byte-check is thrown away today, because the
    duplicate accept moved the record off `done` and the `done_verified`
    guard requires `done` or a pending claim."""
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    assert requests.verify_done(q_id, role="assistant", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "done"
    assert record["done_claimed"] is False
    assert record["done_verified_at"]


def test_a_human_reject_on_a_done_record_is_inert(project):
    """#1021: the same rule for the other verdict. A reject arriving after
    the record settled must not overwrite the accept's own verdict fields."""
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    requests.accept(q_id, channel="cli-tty", note="accepted note",
                    project_dir=project)
    landed = requests.get(q_id, project_dir=project)
    requests.reject(q_id, channel="cli-tty", note="rejected note",
                    project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "done"
    assert record["verdict_by"] == "human"
    assert record["note"] == "accepted note"
    assert record["history_count"] == landed["history_count"] + 1


def test_needs_info_on_a_done_record_still_reopens_it(project):
    """Pins today's behavior so #1021's guard is not widened: a person
    asking for more on a finished record is a deliberate reopen."""
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    requests.needs_info(q_id, channel="cli-tty", note="which environment?",
                        project_dir=project)
    assert requests.get(q_id, project_dir=project)["state"] == "needs-info"


def test_a_human_done_then_duplicate_accept_stays_done(project):
    """#1021, the non-claim path of the same guard: a human completion is
    never `done_claimed`, and a duplicate accept over it is just as inert."""
    q_id = _open(project)
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    requests.done(q_id, channel="cli-tty", evidence="shipped in abc123",
                 project_dir=project)
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "done"
    assert record["done_by"] == "human"
    assert record["done_claimed"] is False


def test_a_revise_of_the_ask_after_a_pending_claim_clears_the_claim(project):
    """REVISED from `test_a_revise_after_a_pending_claim_keeps_it_pending`
    (#978 review round 1, F1): the claim answers the ask that was live when
    it was made. `revise` is the sender opening the record back up, and a
    claim scoped to an ask the sender has since changed is stale by
    construction — the reproduction that found this: open "bump the tag",
    agent claims done "bumped in abc123", sender revises the ask to "delete
    the tag instead", and the claim rode along onto a completely different
    ask. A later accept must land `accepted`, not `done` with stale
    evidence attached to unrelated work. Live delivery already re-nudges the
    recipient on a revise (it opens a new revision epoch), so nothing here
    is silently lost — the recipient sees the sharpened ask and can
    re-answer it."""
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="bumped in abc123",
                 project_dir=project)
    requests.revise(q_id, channel="cli-agent", ask="delete the tag instead",
                    project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["done_pending"] is False
    assert record["done_claimed"] is False
    assert record["done_evidence"] == ""
    assert record["done_by"] is None
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    assert requests.get(q_id, project_dir=project)["state"] == "accepted"


def test_a_revise_of_only_why_after_a_pending_claim_also_clears_the_claim(
        project):
    """The rule is on the EVENT (`revised`), not on which field it touches —
    a revise that only softens `why` while the ask itself is untouched still
    clears a pending claim, the same as a revise that changes the ask."""
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    requests.revise(q_id, channel="cli-agent", why="the client changed scope",
                    project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["done_pending"] is False
    assert record["done_claimed"] is False
    assert record["done_evidence"] == ""
    assert record["done_by"] is None


def test_a_revise_after_a_verified_pending_claim_also_resets_done_verified_at(
        project):
    """#978 review round 2 (B1, N1): `done_verified_at` certifies the
    byte-check on evidence that a revise then erases — left standing, it
    would assert "byte-checked" over a claim that no longer exists on the
    record."""
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    assert requests.verify_done(q_id, role="assistant", project_dir=project)
    assert requests.get(q_id, project_dir=project)["done_verified_at"]
    requests.revise(q_id, channel="cli-agent", why="the client changed scope",
                    project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["done_pending"] is False
    assert record["done_verified_at"] is None


def test_a_revise_after_needs_info_on_a_human_done_record_finds_the_completion_cleared(
        project):
    """#978 review round 2 (B1): the F1 clear must gate on `done_pending`
    (a PENDING AGENT CLAIM), never on the `revised` event alone. A settled
    HUMAN completion is reachable at a `revised` row through an unrelated
    path: `done` (human) lands `done`, then `needs_info` (human) is allowed
    from ANY prior state but `rejected` (`_verdict`'s own check,
    requests.py's `_answering`/`_verdict`), reopening the state into
    `_SENDER_MOVABLE`. An unconditional clear on the `revise` that follows
    erased the human's own `done_by`/`done_evidence` — a real defect this
    branch's own comment now names explicitly."""
    q_id = _open(project)
    requests.done(q_id, channel="cli-tty", evidence="shipped it myself",
                 project_dir=project)
    requests.needs_info(q_id, channel="cli-tty", note="which release?",
                        project_dir=project)
    requests.revise(q_id, channel="cli-agent", why="the client changed scope",
                    project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["done_pending"] is False
    assert record["done_claimed"] is False
    # Leaving `done` (the `needs_info` row) already took the completion off
    # the record, so the revise has nothing left to erase or to keep.
    assert record["done_by"] is None
    assert record["done_evidence"] == ""


def test_a_forged_revised_row_after_needs_info_finds_the_completion_cleared(
        project):
    """`requests.append` is public and validates no payload field (#961's
    own lesson), so a `revised` row that skips `revise()`'s own checks must
    land in the same safe place the checked path does. A large `order`
    (the pattern `test_attention_rows_never_move_the_records_age` already
    uses) makes this the LAST row processed regardless of append order,
    proving the gate holds under reorder too."""
    q_id = _open(project)
    requests.done(q_id, channel="cli-tty", evidence="shipped it myself",
                 project_dir=project)
    requests.needs_info(q_id, channel="cli-tty", note="which release?",
                        project_dir=project)
    row = requests._stamp("revised", q_id, "cli-agent", now_ns=9 * 10**18)
    row["why"] = "forged revise, large order"
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["done_pending"] is False
    assert record["done_by"] is None
    assert record["done_evidence"] == ""


def test_a_suppressed_ask_stays_suppressed_after_a_pending_claim(project):
    """Suppression is the human's own 'not now'; an agent's unverified claim
    is not the verdict that reverses it (D5's reversal path is a verdict or a
    genuine completion, and this lands neither)."""
    q_id = _open(project)
    requests.suppress(q_id, channel="cli-tty", project_dir=project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["suppressed"] is True
    assert record["done_pending"] is True


def test_done_verified_clears_the_claim_while_pending_and_open(project):
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    assert requests.verify_done(q_id, role="assistant", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "open"
    assert record["done_pending"] is True
    assert record["done_claimed"] is False
    assert record["done_verified_at"]


def test_done_verified_still_clears_the_claim_on_a_genuinely_done_record(
        project):
    q_id = _open(project)
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    assert requests.verify_done(q_id, role="assistant", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "done"
    assert record["done_pending"] is False
    assert record["done_claimed"] is False
    assert record["done_verified_at"]


def test_is_stale_never_applies_to_a_pending_claim(project):
    """The recipient's agent already answered — the staleness clock exists
    to catch an ask nobody looked at, and forcing THIS one to decay while it
    waits on a person rather than the recipient going quiet would mislabel
    exactly the record that most needs a look."""
    q_id = _open(project)
    requests.stamp_surfaced(q_id, project_dir=project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    for n in range(requests.STALE_AFTER_SESSIONS + 1):
        _serialize(project, f"S-978-{n}", _iso(n + 1))
    record = requests.get(q_id, project_dir=project)
    assert requests.is_stale(record, project_dir=project) is False
    assert requests.render_state(record, project_dir=project) == "open"


# ---- #694 PR 3: _verify_agent_request_done() — the session-end pass -------


def test_session_end_verifies_agent_request_done_quote(project):
    from daimon_briefing.serialize import capture
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent",
                 evidence="the follow-up issue is filed", project_dir=project)
    messages = [{"role": "user", "content": "ok, the follow-up issue is filed now"}]
    confirmed = capture._verify_agent_request_done(project, messages)
    assert confirmed == 1
    record = requests.get(q_id, project_dir=project)
    assert record["done_claimed"] is False
    assert record["done_verified_at"]


def test_session_end_leaves_unfound_done_quote_as_claimed(project):
    from daimon_briefing.serialize import capture
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="something never said",
                 project_dir=project)
    confirmed = capture._verify_agent_request_done(
        project, [{"role": "user", "content": "entirely different words"}])
    assert confirmed == 0
    assert requests.get(q_id, project_dir=project)["done_claimed"] is True


def test_session_end_pass_skips_human_done(project):
    from daimon_briefing.serialize import capture
    q_id = _open(project)
    requests.done(q_id, channel="cli-tty", evidence="the deploy target moved",
                 project_dir=project)
    confirmed = capture._verify_agent_request_done(
        project, [{"role": "user", "content": "the deploy target moved"}])
    assert confirmed == 0
    record = requests.get(q_id, project_dir=project)
    assert record["done_claimed"] is False   # never claimed to begin with
    assert record["done_verified_at"] is None


def test_session_end_verifies_a_foreign_asks_done_row_in_this_bucket(project):
    """The recipient-side case (D8): a `done` row this project wrote
    answering a FOREIGN ask is an orphan in its OWN per-bucket fold — the
    pass reads raw events, not `records()`, so it still finds and verifies
    it. The sender's join is what makes the flag meaningful."""
    from daimon_briefing.serialize import capture
    foreign = _foreign_ask(project, "verify")
    requests.done(foreign, channel="cli-agent", evidence="the fix shipped",
                 project_dir=project)
    confirmed = capture._verify_agent_request_done(
        project, [{"role": "assistant", "content": "the fix shipped in v2"}])
    assert confirmed == 1
    rows = [r for r in requests.events(project_dir=project)
           if r.get("event") == "done_verified"]
    assert rows and rows[0]["request_id"] == foreign


def test_session_end_pass_is_idempotent(project):
    from daimon_briefing.serialize import capture
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="shipped it",
                 project_dir=project)
    msgs = [{"role": "user", "content": "shipped it"}]
    n1 = capture._verify_agent_request_done(project, msgs)
    n2 = capture._verify_agent_request_done(project, msgs)
    assert n1 == 1
    assert n2 == 0  # already verified — no duplicate done_verified row


def test_session_end_pass_survives_a_failing_verify(project, monkeypatch):
    from daimon_briefing.serialize import capture
    q_id = _open(project)
    requests.done(q_id, channel="cli-agent", evidence="shipped it",
                 project_dir=project)
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    confirmed = capture._verify_agent_request_done(
        project, [{"role": "user", "content": "shipped it"}])
    assert confirmed == 0


def test_capture_run_survives_a_broken_request_done_pass(
        project, sample_checkpoint, fake_chat_factory, monkeypatch):
    from tests.conftest import make_messages
    from daimon_briefing.serialize import capture

    def boom(proj, messages):
        raise RuntimeError("pass broke")

    monkeypatch.setattr(capture, "_verify_agent_request_done", boom)
    store.write_checkpoint("S-prev", sample_checkpoint, project_dir=project, writer=Writer.HUMAN)
    chat = fake_chat_factory(json.dumps({
        "session_id": "S-new",
        "working_context": {
            "active_topic": {"text": "t", "trust": "inferred"},
            "open_questions": [], "recent_decisions": []},
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []},
    }))
    out = capture.run("S-new", make_messages(10), project=project,
                      chat=chat, deadline=None)
    assert out is not None  # a broken pass never costs the checkpoint


def test_capture_run_wires_the_request_done_pass(
        project, sample_checkpoint, fake_chat_factory, monkeypatch):
    """Belt for the hand-wiring itself (#694 PR 3's named checklist item):
    capture.run must actually CALL the pass, not just tolerate its absence."""
    from tests.conftest import make_messages
    from daimon_briefing.serialize import capture

    calls = []

    def spy(proj, messages):
        calls.append((proj, messages))
        return 0

    monkeypatch.setattr(capture, "_verify_agent_request_done", spy)
    store.write_checkpoint("S-prev", sample_checkpoint, project_dir=project, writer=Writer.HUMAN)
    chat = fake_chat_factory(json.dumps({
        "session_id": "S-new",
        "working_context": {
            "active_topic": {"text": "t", "trust": "inferred"},
            "open_questions": [], "recent_decisions": []},
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []},
    }))
    capture.run("S-new", make_messages(10), project=project, chat=chat,
               deadline=None)
    assert len(calls) == 1


# ---- suppress: attention, never state -------------------------------------


def test_suppress_hides_from_the_panel_but_never_from_the_list(project):
    q_id = _open(project)
    requests.suppress(q_id, channel="cli-tty", note="not this quarter",
                      project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["suppressed"] is True
    assert record["state"] == "open"       # a marker, never a state
    assert q_id in {r["request_id"]
                    for r in requests.listing(project_dir=project)}
    assert q_id not in {r["request_id"]
                        for r in requests.renderable(project_dir=project)["rows"]}


def test_a_later_verdict_reverses_the_suppression(project):
    """D5: suppress is attention, not state — a verdict lands normally and
    supersedes it. That is the reversal path; no `unsuppress` verb exists."""
    q_id = _open(project)
    requests.suppress(q_id, channel="cli-tty", project_dir=project)
    requests.needs_info(q_id, channel="cli-tty", note="which release?",
                        project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "needs-info"
    assert record["suppressed"] is False


# ---- fold mechanics -------------------------------------------------------


def test_fold_is_deterministic_under_reorder(project):
    q_id = _open(project)
    requests.needs_info(q_id, channel="cli-tty", note="which release?",
                        project_dir=project)
    requests.revise(q_id, channel="cli-agent", ask="review it for 0.32.0",
                    project_dir=project)
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    rows = requests.events(project_dir=project)
    home = frozenset({store.project_slug(project)})  # self-addressed
    forward = fold_rows(rows, home_slugs=home)[q_id]
    backward = fold_rows(list(reversed(rows)), home_slugs=home)[q_id]
    assert forward == backward
    assert forward["state"] == "accepted"


def test_same_instant_rejection_beats_an_acceptance(project):
    """The rank tie-break fails toward the human verdict that closes the
    loop: a same-`order` accept must not bury a reject."""
    q_id = _open(project)
    rows = requests.events(project_dir=project)
    instant = rows[0]["order"] + 10 ** 9
    for event in ("accepted", "rejected"):
        rows.append(requests._stamp(event, q_id, "cli-tty", now_ns=instant))
    home = frozenset({store.project_slug(project)})  # self-addressed
    assert fold_rows(rows, home_slugs=home)[q_id]["state"] == "rejected"


def test_orphan_lifecycle_rows_are_inert_but_kept(project):
    """D0 orphan rule: a verdict row whose origin is not in this bucket is
    inert in the fold and visible in the raw audit."""
    orphan = "q-0123456789ab"
    assert requests.append(requests._stamp("accepted", orphan, "cli-tty"),
                           project_dir=project, writer=Writer.HUMAN)
    assert requests.records(project_dir=project) == {}
    assert len(_rows(project)) == 1


def test_surfaced_rows_fold_per_revision_epoch(project):
    """D1: the stamp is write-once per (request id, revision epoch); the fold
    takes the earliest row of each epoch, and a revise opens a new epoch."""
    q_id = _open(project)
    rows = requests.events(project_dir=project)
    base = rows[0]["order"]

    def at(event, seconds, **extra):
        row = requests._stamp(event, q_id, "mechanical",
                              now_ns=base + seconds * 10 ** 9)
        row.update(extra)
        return row

    rows.append(at("surfaced", 10))
    rows.append(at("surfaced", 20))
    assert set(fold_rows(rows)[q_id]["surfaced"]) == {0}
    revised = requests._stamp("revised", q_id, "cli-agent",
                              now_ns=base + 30 * 10 ** 9)
    revised["ask"] = "second ask"
    rows.append(revised)
    rows.append(at("surfaced", 40))
    record = fold_rows(rows)[q_id]
    assert set(record["surfaced"]) == {0, 1}
    # Earliest row of the epoch wins: the 20s stamp never overwrote the 10s.
    assert record["surfaced"][0] == requests._ts(base + 10 * 10 ** 9)
    assert record["surfaced"][1] == requests._ts(base + 40 * 10 ** 9)


def test_attention_rows_never_move_the_records_age(project):
    q_id = _open(project)
    before = requests.get(q_id, project_dir=project)["updated_at"]
    for event in ("surfaced", "verdict_surfaced"):
        requests.append(requests._stamp(event, q_id, "mechanical",
                                        now_ns=9 * 10**18),
                        project_dir=project, writer=Writer.HUMAN)
    after = requests.get(q_id, project_dir=project)
    assert after["updated_at"] == before
    assert after["verdict_surfaced"][after["revision"]]


def test_renderable_caps_and_counts_the_overflow(project):
    for n in range(requests.RENDER_CAP + 2):
        _open(project, ask=f"ask number {n} about the release")
    entry = requests.renderable(project_dir=project)
    assert len(entry["rows"]) == requests.RENDER_CAP
    assert entry["overflow"] == 2


def test_renderable_drops_settled_records(project):
    open_id = _open(project)
    done_id = _open(project, ask="the second ask, already handled")
    requests.done(done_id, channel="cli-tty", evidence="done last week",
                  project_dir=project)
    ids = {r["request_id"] for r in requests.renderable(project_dir=project)["rows"]}
    assert ids == {open_id}


def test_torn_last_line_is_repaired_by_the_next_append(project):
    q_id = _open(project)
    path = requests._path(project)
    with path.open("a", encoding="utf-8") as handle:
        handle.write('{"event": "torn"')
    requests.suppress(q_id, channel="cli-tty", project_dir=project)
    assert requests.get(q_id, project_dir=project)["suppressed"] is True


# ---- forget ---------------------------------------------------------------


def test_forget_by_value_removes_every_row_of_the_record(project):
    doomed = _open(project)
    kept = _open(project, ask="an unrelated ask about the docs site")
    requests.needs_info(doomed, channel="cli-tty", note="which release?",
                        project_dir=project)
    gone = requests.forget_content_key(normalize.content_key(ASK),
                                       project_dir=project)
    assert gone == [doomed]
    assert set(requests.records(project_dir=project)) == {kept}
    blob = json.dumps(_rows(project))
    assert ASK not in blob
    assert "which release?" not in blob   # the verdict note went with it


def test_forget_reaches_every_plaintext_field(project):
    for field, kwargs in (("why", {"why": "the value to remove"}),
                          ("evidence", {"evidence": "the value to remove"})):
        q_id = _open(project, ask=f"ask carrying {field}", **kwargs)
        assert requests.forget_content_key(
            normalize.content_key("the value to remove"),
            project_dir=project) == [q_id]


def test_plaintext_declaration_has_one_reader(project):
    q_id = _open(project, evidence="issue:694")
    requests.reject(q_id, channel="cli-tty", note="a human note",
                    project_dir=project)
    keys = set()
    values = []
    rows = requests.events(project_dir=project)
    for row in rows:
        keys |= requests.row_content_keys(row)
        values += requests.plaintext_values(row)
    assert "a human note" in values
    assert normalize.content_key(ASK) in keys
    # `author` is a person's name, never item text (the refutations rule):
    # matching a tombstone against it would let one forgotten value delete
    # every record a given author ever wrote.
    author = rows[0]["author"]
    assert author and author not in values


def test_forget_rewrite_reads_raw_lines_not_the_tolerant_reader(project):
    """A forgiving read feeding a write is the scar 0025/0042 shape: rows a
    FUTURE daimon added must survive a deletion aimed at another record."""
    doomed = _open(project)
    future = requests._stamp("opened", "q-abcdefabcdef", "cli-tty")
    future.update({"to": RECIPIENT, "ask": "a future ask", "why": "because",
                   "event": "escalated"})
    path = requests._path(project)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(future) + "\n")
    requests.forget_content_key(normalize.content_key(ASK),
                                project_dir=project)
    assert any(r.get("event") == "escalated" for r in _rows(project))
    assert doomed not in requests.records(project_dir=project)


# ---- the CLI --------------------------------------------------------------


OTHER = "/p/recipient"


@pytest.fixture
def recipient(project):
    """A second project with a real bucket, so `--to` validation has a
    target that exists."""
    store.write_checkpoint("S-r", {
        "session_id": "S-r", "created": "2026-08-16T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": "the recipient shipped something", "trust": "inferred"}]},
    }, project_dir=OTHER, writer=Writer.HUMAN)
    return store.project_slug(OTHER)


def _cli_open(project, recipient, *extra):
    from daimon_briefing import cli
    return cli.main(["request", "open", "--to", OTHER, "--ask", ASK,
                     "--why", WHY, "--by", "agent", "--project", project,
                     *extra])


def test_cli_open_records_the_request(project, recipient, capsys):
    assert _cli_open(project, recipient, "--blocking") == 0
    records = list(requests.records(project_dir=project).values())
    assert len(records) == 1
    assert records[0]["to"] == recipient and records[0]["blocking"] is True
    assert records[0]["request_id"] in capsys.readouterr().out


def test_cli_open_takes_the_slug_spelling_too(project, recipient, capsys):
    """A real slug begins with '-', so `--to <slug>` is unusable — argparse
    reads it as an option. The `--to=<slug>` form is the one that works, and
    it must land on the same bucket the directory form does."""
    from daimon_briefing import cli
    rc = cli.main(["request", "open", f"--to={recipient}", "--ask", ASK,
                   "--why", WHY, "--by", "agent", "--project", project])
    assert rc == 0
    assert next(iter(requests.records(
        project_dir=project).values()))["to"] == recipient


def test_cli_open_refuses_an_unknown_recipient_with_near_matches(
        project, recipient, capsys):
    typo = recipient[:-1] + "x"
    from daimon_briefing import cli
    rc = cli.main(["request", "open", f"--to={typo}", "--ask", ASK,
                   "--why", WHY, "--by", "agent", "--project", project])
    assert rc == 1
    assert not requests.records(project_dir=project)
    out = capsys.readouterr().out
    assert recipient in out and "--anyway" in out


def test_cli_open_anyway_records_it_with_a_loud_warning(project, recipient,
                                                        capsys):
    from daimon_briefing import cli
    rc = cli.main(["request", "open", "--to", "/p/not-yet-a-project",
                   "--ask", ASK, "--why", WHY, "--by", "agent",
                   "--anyway", "--project", project])
    assert rc == 0
    assert len(requests.records(project_dir=project)) == 1
    out = capsys.readouterr().out
    assert "warning:" in out and "not surfaced" in out


def _cli_open_to(project, to, *extra):
    from daimon_briefing import cli
    return cli.main(["request", "open", f"--to={to}", "--ask", ASK,
                     "--why", WHY, "--by", "agent", "--project", project,
                     *extra])


def _bucket_named(path, session):
    store.write_checkpoint(session, {
        "session_id": session, "created": "2026-08-16T00:00:00Z",
    }, project_dir=path, writer=Writer.HUMAN)
    return store.project_slug(path)


def test_cli_open_resolves_a_unique_short_name(project, recipient, capsys):
    """#1118: `daimon projects` prints the short name, so that is the
    spelling people type. A unique one lands on its bucket and says so."""
    assert _cli_open_to(project, "recipient") == 0
    assert next(iter(requests.records(
        project_dir=project).values()))["to"] == recipient
    assert f"resolved 'recipient' -> {recipient}" in capsys.readouterr().err


def test_cli_open_refuses_a_short_name_shared_by_two_buckets(
        project, recipient, capsys):
    other = _bucket_named("/q/recipient", "S-q")
    assert _cli_open_to(project, "recipient") == 1
    assert not requests.records(project_dir=project)
    out = capsys.readouterr().out
    both = ", ".join(sorted([recipient, other]))
    assert f"'recipient' names 2 buckets: {both}; pass the full slug" in out


def test_cli_open_unknown_bare_name_suggests_short_names(
        project, recipient, capsys):
    assert _cli_open_to(project, "recipent") == 1
    assert not requests.records(project_dir=project)
    out = capsys.readouterr().out
    assert "no daimon bucket named 'recipent'" in out
    near = out.split("did you mean:")[1].splitlines()[0]
    # the bare short name, not merely the slug that contains it
    assert re.search(r"(?<![-\w])recipient\b", near)
    assert "--anyway" in out


def test_cli_open_short_name_skips_buckets_without_a_name(
        project, recipient, monkeypatch, capsys):
    """A pre-#672 bucket has no project_name; it can only be a slug."""
    real = store.list_buckets

    def nameless(only=None):
        return [dict(b, checkpoint={k: v for k, v in b["checkpoint"].items()
                                    if k != "project_name"})
                for b in real(only)]

    monkeypatch.setattr(store, "list_buckets", nameless)
    assert _cli_open_to(project, "recipient") == 1
    assert not requests.records(project_dir=project)


def test_cli_open_short_name_honors_tenant_scope(
        project, recipient, monkeypatch, capsys):
    """#899: a tenant-scoped home must not learn a foreign bucket's name by
    having it resolve."""
    monkeypatch.setenv("DAIMON_TENANT_SCOPED", "1")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)   # the host names it
    assert _cli_open_to(project, "recipient") == 1
    assert not requests.records(project_dir=project)
    captured = capsys.readouterr()
    assert "resolved" not in captured.err
    assert config.TENANT_SCOPE_REFUSAL in captured.out


@pytest.mark.parametrize("spelling", ["path", "slug"])
def test_cli_open_path_and_slug_spellings_never_try_the_name_lookup(
        project, recipient, monkeypatch, capsys, spelling):
    def boom(*a, **k):
        raise AssertionError("name lookup ran")
    monkeypatch.setattr("daimon_briefing.cli.projects_rows", boom)
    assert _cli_open_to(project, OTHER if spelling == "path"
                        else recipient) == 0
    assert capsys.readouterr().err == ""


def test_cli_open_defaults_kind_to_work(project, recipient, capsys):
    assert _cli_open(project, recipient) == 0
    q_id = next(iter(requests.records(project_dir=project)))
    assert requests.get(q_id, project_dir=project)["kind"] == "work"


def test_cli_open_accepts_the_kind_flag_from_a_human_channel(
        project, recipient, monkeypatch, capsys):
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    rc = cli.main(["request", "open", "--to", OTHER, "--ask", ASK,
                   "--why", WHY, "--kind", "info", "--project", project])
    assert rc == 0
    q_id = next(iter(requests.records(project_dir=project)))
    assert requests.get(q_id, project_dir=project)["kind"] == "info"


def test_cli_open_refuses_kind_info_from_the_agent_channel(project, recipient,
                                                            capsys):
    from daimon_briefing import cli
    rc = cli.main(["request", "open", "--to", OTHER, "--ask", ASK,
                   "--why", WHY, "--kind", "info", "--by", "agent",
                   "--project", project])
    assert rc == 1
    assert not requests.records(project_dir=project)
    out = capsys.readouterr().out
    assert "human channel" in out


def test_cli_open_refuses_to_human_with_kind_info(project, recipient,
                                                   monkeypatch, capsys):
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    rc = cli.main(["request", "open", "--to", OTHER, "--ask", ASK,
                   "--why", WHY, "--to-human", "--kind", "info",
                   "--project", project])
    assert rc == 1
    assert not requests.records(project_dir=project)
    out = capsys.readouterr().out
    assert "human" in out


def test_cli_open_rejects_an_unknown_kind_choice(project, recipient, capsys):
    from daimon_briefing import cli
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["request", "open", "--to", OTHER, "--ask", ASK,
                 "--why", WHY, "--kind", "urgent", "--by", "agent",
                 "--project", project])
    assert exc_info.value.code == 2


# ---- #961 slice 2: render surfaces -----------------------------------------
#
# THE ONE RULE: every surface renders `kind` from the FOLDED record, never a
# raw ledger row. `test_..._never_reads_kind_off_a_raw_row` below is the
# fence for that rule on each surface: a raw `opened` row appended on a
# non-human channel with `kind="info"` folds to `work` (`_kind_of`'s own
# authority gate — #961 slice 1), and the render must show exactly what the
# fold says. Appended directly with `requests.append` because `open_request`
# already refuses this combination at the write boundary.


def test_cli_request_list_detail_card_prints_kind_info(
        project, recipient, monkeypatch, capsys):
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    rc = cli.main(["request", "open", "--to", OTHER, "--ask", ASK,
                   "--why", WHY, "--kind", "info", "--project", project])
    assert rc == 0
    capsys.readouterr()
    assert cli.main(["request", "list", "--project", project]) == 0
    out = capsys.readouterr().out
    assert "Kind: info" in out


def test_cli_request_list_detail_card_prints_kind_work_by_default(
        project, recipient, capsys):
    from daimon_briefing import cli
    assert _cli_open(project, recipient) == 0
    capsys.readouterr()
    assert cli.main(["request", "list", "--project", project]) == 0
    out = capsys.readouterr().out
    assert "Kind: work" in out
    assert "Kind: info" not in out


def test_cli_request_list_legacy_row_renders_kind_work(
        project, recipient, capsys):
    """A record minted before #961 carries no `kind` key at all; the render
    surface must show it as `work`, the ledger's own default, never blank or
    a crash."""
    from daimon_briefing import cli
    assert _cli_open(project, recipient) == 0
    capsys.readouterr()
    rows = _rows(project)
    del rows[0]["kind"]
    path = (config.checkpoint_dir() / store.project_slug(project)
            / "requests.jsonl")
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n",
                    encoding="utf-8")
    assert cli.main(["request", "list", "--project", project]) == 0
    out = capsys.readouterr().out
    assert "Kind: work" in out


def test_cli_request_list_never_reads_kind_off_a_raw_row(project, capsys):
    from daimon_briefing import cli
    row = requests._stamp("opened", "q-0123456789ab", "cli-agent")
    row.update({"to": RECIPIENT, "ask": ASK, "why": WHY, "kind": "info"})
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    assert cli.main(["request", "list", "--project", project]) == 0
    out = capsys.readouterr().out
    assert "Kind: work" in out
    assert "Kind: info" not in out


def test_cli_request_list_json_reads_kind_from_the_fold_not_the_raw_row(
        project, capsys):
    """A stored `work` value and its folded value are the same string, so
    asserting `kind == "work"` off a plain `--by agent` open (the stored
    value) proves nothing about which one `--json` actually reads. Forge a
    row where the two disagree instead: `kind: "info"` on a non-human
    channel folds to `work` (#961 slice 1's own authority gate), so a
    payload reading `work` here can only have come from the fold. Appended
    directly because `open_request` refuses this combination at the write
    boundary."""
    from daimon_briefing import cli
    row = requests._stamp("opened", "q-0123456789ab", "cli-agent")
    row.update({"to": RECIPIENT, "ask": ASK, "why": WHY, "kind": "info"})
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    assert cli.main(["request", "list", "--project", project,
                     "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["kind"] == "work"


def test_cli_request_inbox_detail_card_prints_kind_info(
        tmp_checkpoint_dir, capsys):
    from daimon_briefing import cli
    recipient_dir = "/p/inbox-961-recipient-a"
    sender_dir = "/p/inbox-961-sender-a"
    q_id = requests.open_request(
        to=store.project_slug(recipient_dir), ask=ASK, why=WHY,
        channel="cli-tty", kind="info", project_dir=sender_dir)
    assert cli.main(["request", "inbox", "--project", recipient_dir]) == 0
    out = capsys.readouterr().out
    assert q_id in out
    assert "Kind: info" in out


def test_cli_request_inbox_detail_card_prints_kind_work_by_default(
        tmp_checkpoint_dir, capsys):
    from daimon_briefing import cli
    recipient_dir = "/p/inbox-961-recipient-b"
    sender_dir = "/p/inbox-961-sender-b"
    requests.open_request(
        to=store.project_slug(recipient_dir), ask=ASK, why=WHY,
        channel="cli-agent", project_dir=sender_dir)
    assert cli.main(["request", "inbox", "--project", recipient_dir]) == 0
    out = capsys.readouterr().out
    assert "Kind: work" in out
    assert "Kind: info" not in out


def test_cli_request_inbox_legacy_row_renders_kind_work(
        tmp_checkpoint_dir, capsys):
    from daimon_briefing import cli
    recipient_dir = "/p/inbox-961-recipient-c"
    sender_dir = "/p/inbox-961-sender-c"
    requests.open_request(
        to=store.project_slug(recipient_dir), ask=ASK, why=WHY,
        channel="cli-tty", kind="info", project_dir=sender_dir)
    path = (config.checkpoint_dir() / store.project_slug(sender_dir)
            / "requests.jsonl")
    rows = [json.loads(ln) for ln in
            path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    del rows[0]["kind"]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n",
                    encoding="utf-8")
    assert cli.main(["request", "inbox", "--project", recipient_dir]) == 0
    out = capsys.readouterr().out
    assert "Kind: work" in out


def test_cli_request_inbox_never_reads_kind_off_a_raw_row(
        tmp_checkpoint_dir, capsys):
    from daimon_briefing import cli
    recipient_dir = "/p/inbox-961-recipient-d"
    sender_dir = "/p/inbox-961-sender-d"
    row = requests._stamp("opened", "q-0123456789ab", "cli-agent")
    row.update({"to": store.project_slug(recipient_dir), "ask": ASK,
               "why": WHY, "kind": "info"})
    assert requests.append(row, project_dir=sender_dir, writer=Writer.HUMAN)
    assert cli.main(["request", "inbox", "--project", recipient_dir]) == 0
    out = capsys.readouterr().out
    assert "Kind: work" in out
    assert "Kind: info" not in out


def test_cli_request_inbox_json_reads_kind_from_the_fold_not_the_raw_row(
        tmp_checkpoint_dir, capsys):
    """Same fold-vs-raw distinction as the `list` variant above, for the
    cross-bucket `inbox` composer. A legitimate `info` ask would make the
    stored and folded values agree and prove nothing; forging `kind: "info"`
    on a non-human channel is the one case where they diverge, so a payload
    reading `work` can only have come from the fold."""
    from daimon_briefing import cli
    recipient_dir = "/p/inbox-961-json-recipient"
    sender_dir = "/p/inbox-961-json-sender"
    row = requests._stamp("opened", "q-0123456789ab", "cli-agent")
    row.update({"to": store.project_slug(recipient_dir), "ask": ASK,
               "why": WHY, "kind": "info"})
    assert requests.append(row, project_dir=sender_dir, writer=Writer.HUMAN)
    assert cli.main(["request", "inbox", "--project", recipient_dir,
                     "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["kind"] == "work"


# ---- #961 slice 3: render `accepted_by` -------------------------------


def test_cli_request_list_detail_card_shows_accepted_by_human(
        project, recipient, monkeypatch, capsys):
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    q_id = _self_ask(project)
    capsys.readouterr()
    assert cli.main(["request", "accept", q_id, "--project", project]) == 0
    capsys.readouterr()
    assert cli.main(["request", "list", "--project", project]) == 0
    out = capsys.readouterr().out
    assert "Accepted by: human" in out


def test_cli_request_list_detail_card_shows_accepted_by_agent(
        tmp_checkpoint_dir, capsys):
    """The sender's `request list` joins the recipient's verdict row, so the
    card names who accepted."""
    from daimon_briefing import cli
    recipient_dir = "/p/accepted-by-list-recipient"
    sender_dir = "/p/accepted-by-list-sender"
    q_id = _covered_info_ask(recipient_dir, sender_dir)
    requests.accept(q_id, channel="cli-agent", project_dir=recipient_dir)
    assert cli.main(["request", "list", "--project", sender_dir]) == 0
    out = capsys.readouterr().out
    assert "Accepted by: agent" in out


def test_the_mcp_inbox_rows_carry_the_claim_level_of_the_standing_verdict(
        project, tmp_checkpoint_dir, monkeypatch):
    """#1480: a host reads the level in the rows `requests_inbox` returns,
    for the human accept (unproven: no checker runs in production) and
    for an agent one (agent), with no renderer of its own."""
    from daimon_briefing.mcp import tools as mcp_tools
    human_id = _covered_info_ask(project, "/p/claim-mcp-sender-a")
    requests.accept(human_id, channel="cli-tty", project_dir=project)
    agent_id = _covered_info_ask(project, "/p/claim-mcp-sender-b")
    requests.accept(agent_id, channel="cli-agent", project_dir=project)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", project)
    rows = json.loads(mcp_tools.HANDLERS["requests_inbox"]({}).text)
    by_id = {row["request_id"]: row for row in rows}
    assert by_id[human_id]["verdict_claim"] == "unproven"
    assert by_id[agent_id]["verdict_claim"] == "agent"
    assert by_id[agent_id]["accepted_by"] == "agent"


def test_cli_request_list_detail_card_no_accepted_by_line_before_a_verdict(
        project, recipient, capsys):
    """Positive anchor: an undecided record renders no `Accepted by:` line
    at all, not just a differently-worded one."""
    assert _cli_open(project, recipient) == 0
    q_id = next(iter(requests.records(project_dir=project)))
    capsys.readouterr()
    from daimon_briefing import cli
    assert cli.main(["request", "list", "--project", project]) == 0
    out = capsys.readouterr().out
    assert q_id in out
    assert "Accepted by" not in out


def test_cli_request_inbox_detail_card_shows_accepted_by_agent(
        tmp_checkpoint_dir, capsys):
    """The cross-bucket `inbox` card — the ordinary path an agent accept
    exists for, exercising `accept()`'s own `recipient_join` fallback."""
    from daimon_briefing import cli
    recipient_dir = "/p/accepted-by-961-recipient"
    sender_dir = "/p/accepted-by-961-sender"
    q_id = _covered_info_ask(recipient_dir, sender_dir)
    requests.accept(q_id, channel="cli-agent", project_dir=recipient_dir)
    assert cli.main(["request", "inbox", "--project", recipient_dir]) == 0
    out = capsys.readouterr().out
    assert "Accepted by: agent" in out


def test_request_json_payload_carries_accepted_by(tmp_checkpoint_dir,
                                                   capsys):
    from daimon_briefing import cli
    recipient_dir = "/p/accepted-by-json-recipient"
    sender_dir = "/p/accepted-by-json-sender"
    q_id = _covered_info_ask(recipient_dir, sender_dir)
    requests.accept(q_id, channel="cli-agent", project_dir=recipient_dir)
    assert cli.main(["request", "list", "--project", sender_dir,
                     "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["request_id"] == q_id
    assert payload[0]["accepted_by"] == "agent"


def test_cli_request_inbox_detail_card_shows_accepted_by_agent_under_the_ruling(
        tmp_checkpoint_dir, capsys):
    """#961 slice 4: the card line names the covering ruling for a `work`
    ask, distinct from the bare slice-3 line an `info` accept still renders
    (proven above by `test_cli_request_inbox_detail_card_shows_accepted_by_agent`,
    unchanged by this slice)."""
    from daimon_briefing import cli
    recipient_dir = "/p/accepted-under-961-recipient"
    sender_dir = "/p/accepted-under-961-sender"
    ruling_id, _sha = _cover(recipient_dir, store.project_slug(sender_dir))
    q_id = requests.open_request(
        to=store.project_slug(recipient_dir), ask=ASK, why=WHY,
        channel="cli-tty", project_dir=sender_dir)  # kind defaults to work
    requests.accept(q_id, channel="cli-agent", project_dir=recipient_dir)
    assert cli.main(["request", "inbox", "--project", recipient_dir]) == 0
    out = capsys.readouterr().out
    assert f"Accepted by: agent under {ruling_id}" in out


def test_request_json_payload_carries_accepted_under(tmp_checkpoint_dir):
    recipient_dir = "/p/accepted-under-json-recipient"
    sender_dir = "/p/accepted-under-json-sender"
    ruling_id, _sha = _cover(recipient_dir, store.project_slug(sender_dir))
    q_id = requests.open_request(
        to=store.project_slug(recipient_dir), ask=ASK, why=WHY,
        channel="cli-tty", project_dir=sender_dir)
    requests.accept(q_id, channel="cli-agent", project_dir=recipient_dir)
    record = requests.recipient_join(project_dir=recipient_dir)[q_id]
    assert record["accepted_under"] == ruling_id


def test_inject_lines_marks_an_info_ask(project):
    from daimon_briefing.cli import request as cli_request
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY,
        channel="cli-tty", kind="info", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    lines = cli_request._inject_lines(record)
    assert "[info]" in lines[0]


def test_inject_lines_no_marker_for_a_work_ask(project):
    from daimon_briefing.cli import request as cli_request
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY,
        channel="cli-agent", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    lines = cli_request._inject_lines(record)
    assert "[info]" not in lines[0]


def test_inject_lines_marks_a_pending_completion_claim(project):
    """#978 review round 1 (F3): live delivery must not nudge a fresh
    session about an ask this project already claimed done without saying
    so, or the session redoes work that is already claimed. Through
    `deliverable` (the same composer `request-inject` reads), not a
    hand-shaped record."""
    from daimon_briefing.cli import request as cli_request
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY,
        channel="cli-agent", project_dir=project)
    requests.done(q_id, channel="cli-agent", evidence="already answered",
                 project_dir=project)
    record = requests.deliverable("S-978", project_dir=project)["rows"][0]
    lines = cli_request._inject_lines(record)
    assert "[done claimed]" in lines[0]


def test_inject_lines_no_claim_marker_for_an_undecided_ask(project):
    from daimon_briefing.cli import request as cli_request
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY,
        channel="cli-agent", project_dir=project)
    record = requests.deliverable("S-978", project_dir=project)["rows"][0]
    lines = cli_request._inject_lines(record)
    # Positive anchor (#978 review round 2, N3): empty output would also
    # satisfy "no marker", so pin that the record is actually rendered.
    assert q_id in lines[0]
    assert "[done claimed]" not in lines[0]


def test_owed_inject_lines_marks_an_info_ask(project):
    from daimon_briefing.cli import request as cli_request
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY,
        channel="cli-tty", kind="info", project_dir=project)
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    lines = cli_request._owed_inject_lines(record)
    assert "[info]" in lines[0]


def test_verdict_inject_lines_never_shows_a_kind_marker(project):
    """Decision (#961 slice 2): the sender-side verdict notification reports
    the OUTCOME of a request this project itself opened, and it already
    assigned the kind at open time — re-surfacing it here tells the sender
    something it already knows. Mirrors the same call made for
    `briefing.verdict_panel_lines`. No marker is added to this surface."""
    from daimon_briefing.cli import request as cli_request
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY,
        channel="cli-tty", kind="info", project_dir=project)
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    lines = cli_request._verdict_inject_lines(record)
    assert "[info]" not in "\n".join(lines)


def test_verdict_inject_lines_marks_an_agent_accept_distinctly(
        tmp_checkpoint_dir):
    """#961 slice 3: the live-delivery verdict nudge must not read an
    agent-accepted `info` ask the same as an ordinary human accept."""
    from daimon_briefing.cli import request as cli_request
    recipient_dir = "/p/inject-lines-recipient"
    sender_dir = "/p/inject-lines-sender"
    q_id = _covered_info_ask(recipient_dir, sender_dir)
    requests.accept(q_id, channel="cli-agent", project_dir=recipient_dir)
    record = requests.sender_join(project_dir=sender_dir)[q_id]
    lines = cli_request._verdict_inject_lines(record)
    assert "accepted (by agent)" in lines[0]


def test_verdict_inject_lines_plain_accepted_for_a_human_accept(project):
    from daimon_briefing.cli import request as cli_request
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY,
        channel="cli-tty", project_dir=project)
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    lines = cli_request._verdict_inject_lines(record)
    assert "(by agent)" not in lines[0]
    assert "accepted" in lines[0]


def test_cli_open_human_path_requires_a_terminal(project, recipient,
                                                 monkeypatch, capsys):
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    rc = cli.main(["request", "open", "--to", OTHER, "--ask", ASK,
                   "--why", WHY, "--project", project])
    assert rc == 1
    assert not requests.records(project_dir=project)


@pytest.mark.parametrize("verb", ["accept", "reject", "needs-info",
                                  "suppress"])
def test_cli_verdict_verbs_refuse_the_agent_channel(project, recipient, verb,
                                                    capsys):
    from daimon_briefing import cli
    assert _cli_open(project, recipient) == 0
    q_id = next(iter(requests.records(project_dir=project)))
    rc = cli.main(["request", verb, q_id, "--by", "agent",
                   "--project", project])
    assert rc == 1
    assert requests.get(q_id, project_dir=project)["state"] == "open"


def test_cli_human_verdicts_and_done(project, recipient, monkeypatch, capsys):
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    q_id = _self_ask(project)
    assert cli.main(["request", "needs-info", q_id, "--note", "which release?",
                     "--project", project]) == 0
    assert requests.get(q_id, project_dir=project)["state"] == "needs-info"
    assert cli.main(["request", "revise", q_id, "--ask", "review it for 0.32.0",
                     "--by", "agent", "--project", project]) == 0
    assert cli.main(["request", "accept", q_id, "--project", project]) == 0
    assert cli.main(["request", "done", q_id, "--evidence", "merged in #712",
                     "--by", "agent", "--project", project]) == 0
    record = requests.get(q_id, project_dir=project)
    assert record["state"] == "done" and record["done_claimed"] is True
    assert "claimed, unverified" in capsys.readouterr().out


# ---- #978: the CLI surfaces for a pending completion claim -----------------


def test_cli_agent_done_on_an_open_work_ask_says_it_still_waits_on_a_person(
        project, capsys):
    from daimon_briefing import cli
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY,
        channel="cli-agent", project_dir=project)
    rc = cli.main(["request", "done", q_id, "--evidence", "shipped in abc123",
                  "--by", "agent", "--project", project])
    assert rc == 0
    out = capsys.readouterr().out
    assert "still waits on a person" in out
    assert f"daimon request accept {q_id}" in out


def test_cli_agent_done_on_a_foreign_ask_says_it_still_waits_on_a_person(
        project, recipient, capsys):
    """#978 review round 1 (F2): the guidance above must fire on the
    ORDINARY cross-bucket path too, not only the self-addressed one — the
    ask's `opened` row lives in `project`'s bucket, and the recipient's own
    `done` row is an orphan in ITS per-bucket fold, so a bucket-local read
    (`requests.get`) finds nothing here and the guidance never printed
    before this fix.

    #978 review round 2 (B2): `_report` (called just before this guidance)
    had the SAME bucket-local blind spot, so the record card itself, with
    its own "Done (claimed" line, never rendered on this path either — the
    comment claiming it "already renders the claim" was false here until
    `_report` got its own `recipient_join` fallback. Asserted here too, not
    only in a `_report`-focused test, because this is the reproduction that
    found the gap."""
    from daimon_briefing import cli
    assert _cli_open(project, recipient) == 0
    q_id = next(iter(requests.records(project_dir=project)))
    rc = cli.main(["request", "done", q_id, "--evidence", "shipped in abc123",
                  "--by", "agent", "--project", OTHER])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Done (claimed" in out
    assert "still waits on a person" in out
    assert f"daimon request accept {q_id}" in out


def test_cli_request_inbox_shows_the_pending_claim_line(project, capsys):
    from daimon_briefing import cli
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY,
        channel="cli-agent", project_dir=project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    assert cli.main(["request", "inbox", "--project", project]) == 0
    out = capsys.readouterr().out
    assert "Done (claimed, awaiting a human accept): shipped in abc123" in out


def test_cli_request_list_shows_the_pending_claim_line(project, capsys):
    from daimon_briefing import cli
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY,
        channel="cli-agent", project_dir=project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    assert cli.main(["request", "list", "--project", project]) == 0
    out = capsys.readouterr().out
    assert "Done (claimed, awaiting a human accept): shipped in abc123" in out


def test_cli_request_list_json_carries_done_pending(project, capsys):
    from daimon_briefing import cli
    q_id = requests.open_request(
        to=store.project_slug(project), ask=ASK, why=WHY,
        channel="cli-agent", project_dir=project)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                 project_dir=project)
    assert cli.main(["request", "list", "--json", "--project", project]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["done_pending"] is True


def test_cli_revise_refuses_past_the_cap(project, recipient, capsys):
    from daimon_briefing import cli
    assert _cli_open(project, recipient) == 0
    q_id = next(iter(requests.records(project_dir=project)))
    for n in range(requests.MAX_REVISIONS):
        assert cli.main(["request", "revise", q_id, "--ask", f"ask {n}",
                         "--by", "agent", "--project", project]) == 0
    rc = cli.main(["request", "revise", q_id, "--ask", "one more",
                   "--by", "agent", "--project", project])
    assert rc == 1
    out = capsys.readouterr().out
    assert "--supersedes" in out
    assert requests.get(q_id, project_dir=project)["revision"] == \
        requests.MAX_REVISIONS


def test_cli_open_refusal_over_cap_names_the_ask_destination(project,
                                                              recipient,
                                                              capsys):
    """#916: an over-cap `ask` on `request open` names an artifact pointer
    and the checkpoint, mirroring the #902 handoff refusal — but never
    `daimon log` (nothing reads a ref-less note back)."""
    from daimon_briefing import cli
    long_ask = "x" * (requests.MAX_TEXT_CHARS + 1)
    rc = cli.main(["request", "open", "--to", OTHER, "--ask", long_ask,
                   "--why", WHY, "--by", "agent", "--project", project])
    assert rc == 1
    assert not requests.records(project_dir=project)
    out = capsys.readouterr().out
    assert "is too long" in out
    assert "pointer" in out
    assert "write-checkpoint" in out
    assert "daimon-end" in out
    assert "daimon log" not in out


def test_cli_open_refusal_over_cap_evidence_names_the_proof_destination(
        project, recipient, capsys):
    from daimon_briefing import cli
    long_evidence = "x" * (requests.MAX_TEXT_CHARS + 1)
    rc = cli.main(["request", "open", "--to", OTHER, "--ask", ASK,
                   "--why", WHY, "--evidence", long_evidence, "--by", "agent",
                   "--project", project])
    assert rc == 1
    out = capsys.readouterr().out
    assert "is too long" in out
    assert "pointer" in out
    assert "write-checkpoint" in out
    assert "daimon log" not in out


def test_cli_revise_refusal_over_cap_names_the_why_destination(project,
                                                                recipient,
                                                                capsys):
    from daimon_briefing import cli
    assert _cli_open(project, recipient) == 0
    q_id = next(iter(requests.records(project_dir=project)))
    long_why = "x" * (requests.MAX_TEXT_CHARS + 1)
    rc = cli.main(["request", "revise", q_id, "--why", long_why, "--by",
                   "agent", "--project", project])
    assert rc == 1
    out = capsys.readouterr().out
    assert "is too long" in out
    assert "pointer" in out
    assert "write-checkpoint" in out
    assert "daimon log" not in out


def test_cli_done_refusal_over_cap_names_the_proof_destination(project,
                                                                recipient,
                                                                capsys):
    from daimon_briefing import cli
    q_id = _self_ask(project)
    long_evidence = "x" * (requests.MAX_TEXT_CHARS + 1)
    rc = cli.main(["request", "done", q_id, "--evidence", long_evidence,
                   "--by", "agent", "--project", project])
    assert rc == 1
    out = capsys.readouterr().out
    assert "is too long" in out
    assert "pointer" in out
    assert "write-checkpoint" in out
    assert "daimon-end" in out
    assert "daimon log" not in out


def test_cli_open_normal_length_records_with_no_destination_text(project,
                                                                  recipient,
                                                                  capsys):
    """The negative case: a normal-length request still records cleanly,
    with no destination text on stdout — the sentence is over-cap-only."""
    assert _cli_open(project, recipient) == 0
    out = capsys.readouterr().out
    assert "write-checkpoint" not in out
    assert "pointer" not in out


def test_cli_verdict_over_cap_note_names_no_destination(project, recipient,
                                                         monkeypatch, capsys):
    """`note` is a verdict comment, not authored request prose — it shares
    `_text`'s cap but is deliberately absent from `_DESTINATION_BY_FIELD`,
    so its over-cap refusal stays exactly its old plain message."""
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    q_id = _self_ask(project)
    long_note = "x" * (requests.MAX_TEXT_CHARS + 1)
    rc = cli.main(["request", "needs-info", q_id, "--note", long_note,
                   "--project", project])
    assert rc == 1
    out = capsys.readouterr().out
    assert "is too long" in out
    assert "pointer" not in out
    assert "write-checkpoint" not in out


def test_cli_list_renders_records_and_json(project, recipient, monkeypatch,
                                           capsys):
    from daimon_briefing import cli
    assert cli.main(["request", "list", "--project", project]) == 0
    assert "no requests" in capsys.readouterr().out
    assert _cli_open(project, recipient, "--blocking") == 0
    q_id = next(iter(requests.records(project_dir=project)))
    assert cli.main(["request", "list", "--project", project]) == 0
    out = capsys.readouterr().out
    assert q_id in out and "open" in out and "Blocking" in out
    assert cli.main(["request", "list", "--json", "--project", project]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert [r["request_id"] for r in payload] == [q_id]
    assert payload[0]["state"] == "open"


def test_request_json_payload_carries_kind_including_the_legacy_default(
        project, recipient, monkeypatch, capsys):
    """#961: the `--json` payload is a parsing contract (#948 and #963 both
    held its shape deliberately unchanged while moving signals to stderr and
    exit codes instead). `kind` is a DELIBERATE addition to that contract,
    not an accidental one, and this pins it — without this test, slice 2
    could rename or drop the key with nothing going red."""
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    info_id = requests.open_request(
        to=store.project_slug(OTHER), ask=ASK, why=WHY, channel="cli-tty",
        kind="info", project_dir=project)
    legacy_id = requests.open_request(
        to=store.project_slug(OTHER), ask="a second, older-shaped ask",
        why=WHY, channel="cli-tty", project_dir=project)
    # Simulate a record written before `kind` existed: strip the key from
    # its raw `opened` row the way a pre-ship line would never have carried
    # it, never a hand-shaped fixture (#963's own lesson).
    path = (config.checkpoint_dir() / store.project_slug(project)
            / "requests.jsonl")
    rows = [json.loads(ln) for ln in
            path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    for row in rows:
        if row.get("request_id") == legacy_id:
            del row["kind"]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n",
                    encoding="utf-8")
    assert cli.main(["request", "list", "--json", "--project", project]) == 0
    payload = json.loads(capsys.readouterr().out)
    by_id = {row["request_id"]: row for row in payload}
    assert by_id[info_id]["kind"] == "info"
    assert by_id[legacy_id]["kind"] == "work"


def test_cli_list_keeps_suppressed_records_visible(project, recipient,
                                                   monkeypatch, capsys):
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    q_id = _self_ask(project)
    assert cli.main(["request", "suppress", q_id, "--project", project]) == 0
    capsys.readouterr()
    assert cli.main(["request", "list", "--project", project]) == 0
    out = capsys.readouterr().out
    assert q_id in out and "Suppressed" in out


def test_request_id_headers_get_their_own_spans():
    """#711's three-span header contract, extended to the q- id space: the
    id a human copies stays the bold-cyan span."""
    from daimon_briefing import render
    spans = render._ledger_header_spans(
        "[→ open · agent-asked] q-0123456789ab  review the proposal")
    assert spans == ("[→ open · agent-asked]", "q-0123456789ab",
                     "review the proposal")


# ---- registration, forget, audit ------------------------------------------


def test_the_request_stream_is_a_declared_surface():
    from daimon_briefing import surfaces
    s = surfaces.match("checkpoints/{slug}/requests.jsonl")
    assert s is not None
    assert s.plaintext is True and s.delete == "rewrite"
    # It must win over the generic per-bucket entries that follow it.
    assert s.owner == "requests.append"


def test_cli_forget_reaches_the_request_ledger_by_value(project, capsys):
    from daimon_briefing import cli
    store.write_checkpoint("S-1", {
        "session_id": "S-1", "created": "2026-08-16T00:00:00Z",
        "working_context": {"open_questions": [
            {"text": "does the recipient own this", "trust": "inferred"}]},
    }, project_dir=project, writer=Writer.HUMAN)
    q_id = _open(project)
    rc = cli.main(["forget", ASK, "--project", project])
    assert rc == 0
    assert requests.get(q_id, project_dir=project) is None
    assert "request" in capsys.readouterr().out


def test_audit_privacy_scans_the_request_ledger(project):
    from daimon_briefing import cli, privacy
    store.write_checkpoint("S-1", {
        "session_id": "S-1", "created": "2026-08-16T00:00:00Z",
        "working_context": {"open_questions": [
            {"text": "does the recipient own this", "trust": "inferred"}]},
    }, project_dir=project, writer=Writer.HUMAN)
    q_id = _open(project)
    assert cli.main(["forget", ASK, "--project", project]) == 0
    assert requests.get(q_id, project_dir=project) is None
    # A row landing AFTER the forget carries the forgotten value: the audit
    # must see it (this is what proves the scanner works).
    row = requests._stamp("opened", "q-abcabcabcabc", "cli-agent")
    row.update({"to": "-p-recipient", "ask": ASK, "why": "residue"})
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    path = requests._path(project)
    with path.open("a", encoding="utf-8") as handle:
        handle.write("junk line\n[1, 2]\n")
    result = privacy.audit_project(project_dir=project)
    assert "request-ledger" in {f["surface"] for f in result["findings"]}
    assert result["requests"]["rows"] >= 1


def test_audit_privacy_no_slug_shape_includes_requests():
    from daimon_briefing import privacy
    result = privacy.audit_project(project_dir="")
    assert result["requests"] == {"records": 0, "rows": 0, "bytes": 0}


# ---- the frozen vocabularies ----------------------------------------------


def test_the_event_vocabulary_is_frozen():
    """PR 1 freezes the format so PR 2/3 cannot widen it by accident: rows
    an older reader drops are rows it silently re-renders as undecided.
    #694 PR 3 widens it ONCE, deliberately, with `done_verified` (the
    design's own implementation note 2: an older reader drops the unknown
    row and keeps rendering "done (claimed, unverified)" — the safe
    direction). #756 widens it a second time, on the same terms, with
    `delivered`: an older reader drops the row, reads the record as
    undelivered, and at worst repeats a nudge. #801 widens it a third time,
    on identical terms, with `verdict_delivered`: the sender-side counterpart,
    where an older reader drops the row, reads the verdict as undelivered, and
    at worst repeats a nudge. #885 widens it a fourth time, on identical terms,
    with `owed_delivered`: the recipient's owed lane needs its own delivery
    window because accepting never bumps the revision, so the `delivered` key
    for this epoch is already spent; an older reader drops the row, reads the
    owed ask as undelivered, and at worst repeats a nudge. Every widening so
    far fails the same safe way, which is the property this test exists to
    keep true. #1117 widens it a fifth time with `replied`; an older reader
    drops the row and the sender sees no reply. #1348 widens it an eighth
    time with `severity_set`; an older reader drops the row and the request
    keeps the severity it had."""
    assert set(requests.EVENTS) == {
        "opened", "revised", "surfaced", "verdict_surfaced", "delivered",
        "verdict_delivered", "owed_delivered", "withdrawn_delivered",
        "needs_info", "accepted", "rejected", "done", "suppressed",
        "done_verified", "replied", "withdrawn", "severity_set"}


def test_the_fold_reaches_every_render_state_but_never_stale(project):
    """`stale` is DERIVED from consumption (PR 3) and never appended, so the
    fold must produce every OTHER declared state and that one never."""
    seen = set()
    open_id = _open(project)
    seen.add(requests.get(open_id, project_dir=project)["state"])
    info_id = _open(project, ask="the second ask, awaiting an answer")
    requests.needs_info(info_id, channel="cli-tty", note="which release?",
                        project_dir=project)
    accepted = _open(project, ask="the third ask, taken on")
    requests.accept(accepted, channel="cli-tty", project_dir=project)
    rejected = _open(project, ask="the fourth ask, declined")
    requests.reject(rejected, channel="cli-tty", project_dir=project)
    finished = _open(project, ask="the fifth ask, handled")
    requests.done(finished, channel="cli-tty", evidence="shipped on Tuesday",
                  project_dir=project)
    taken_back = _open(project, ask="the sixth ask, taken back")
    requests.withdraw(taken_back, reason="no longer needed",
                      channel="cli-agent", project_dir=project)
    seen |= {r["state"] for r in requests.records(project_dir=project).values()}
    assert seen == set(requests.RENDER_STATES) - {"stale"}


# ---- the PR-1 interim window (design r2-G) --------------------------------


def test_a_verdict_on_a_foreign_ask_is_written_here_and_inert_in_this_fold(
        project):
    """A request lives in the SENDER's bucket, so a recipient answering one
    has nothing local to resolve against. The answer is written here and is
    inert in this bucket's own per-bucket fold; the read-time join pairs it
    with its origin. The write boundary resolves the id through that join, so
    an id nobody sent is refused (test_request_recipient_guard)."""
    foreign = _foreign_ask(project, "inert")
    requests.accept(foreign, channel="cli-tty", note="on it",
                    project_dir=project)
    requests.done(foreign, channel="cli-tty", evidence="shipped it",
                  project_dir=project)
    requests.suppress(foreign, channel="cli-tty", project_dir=project)
    assert requests.records(project_dir=project) == {}   # inert...
    assert len(_rows(project)) == 3                      # ...but on disk


@pytest.mark.parametrize("verb", ["accept", "done", "suppress"])
def test_a_malformed_id_is_still_refused(project, verb):
    kwargs = {"evidence": "x"} if verb == "done" else {}
    with pytest.raises(requests.RequestError):
        getattr(requests, verb)("not-a-request-id", channel="cli-tty",
                                project_dir=project, **kwargs)


def test_revise_still_requires_a_record_it_can_read(project):
    """The sender-side verb is the asymmetric one: a revision replaces text
    it must read and is bounded by a count it must know."""
    with pytest.raises(requests.RequestError):
        requests.revise("q-0123456789ab", channel="cli-agent", ask="anything",
                        project_dir=project)


def test_cli_says_so_when_the_answered_request_is_not_in_this_bucket(
        project, monkeypatch, capsys):
    """A person decides an ask addressed to another project from wherever
    they stand (#895): it is written here, and no card can render it."""
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    elsewhere_ask = _foreign_ask(project, "cli", to="-p-someone-else")
    rc = cli.main(["request", "accept", elsewhere_ask,
                   "--project", project])
    assert rc == 0
    out = capsys.readouterr().out
    assert "no matching request in this bucket" in out


# ---- refusal, degradation, and tolerance edges ----------------------------


def test_stamp_refuses_a_malformed_id_and_an_unknown_channel(project):
    """Nothing reaches the ledger through a hand-built row either: the stamp
    is where an id shape and a channel name are checked, and a channel it
    does not know has no authority to derive."""
    with pytest.raises(requests.RequestError):
        requests._stamp("opened", "not-an-id", "cli-tty")
    with pytest.raises(requests.RequestError):
        requests._stamp("opened", "q-0123456789ab", "cli-ui")
    assert not _rows_or_empty(project)


def test_stamp_carries_a_per_act_author_beside_the_process_identity(
        project, monkeypatch):
    """#1026: two fields, never one. `author` stays exactly what it was so a
    reader can tell a host-attributed name from an environment-derived one,
    which is the whole point of recording both."""
    monkeypatch.setenv("DAIMON_AUTHOR", "the-host-process")
    row = requests._stamp("opened", "q-0123456789ab", "ui", author="alice")
    assert row["act_author"] == "alice"
    assert row["author"] == config.author() == "the-host-process"


@pytest.mark.parametrize("author", [None, "", "   "],
                         ids=["absent", "empty", "whitespace"])
def test_stamp_omits_the_act_author_key_when_nobody_is_named(project, author):
    """Scar 0042's contract, applied to this field too: in an append-only
    stream the ABSENCE of a key is data. An empty string or a null on the
    row would be indistinguishable from a row that lost the value."""
    row = requests._stamp("opened", "q-0123456789ab", "ui", author=author)
    assert "act_author" not in row


@pytest.mark.parametrize("channel", ["cli-tty", "cli-agent", "mechanical"],
                         ids=["cli-tty", "cli-agent", "mechanical"])
def test_stamp_refuses_a_per_act_author_on_a_derived_author_channel(
        project, channel):
    """`cli-tty` carries human authority and is still refused: the split is
    not authority alone, it is whether the channel derives its author from
    the environment. The message names the channel the call arrived through
    so a caller learns which seam it hit."""
    with pytest.raises(requests.RequestError) as exc_info:
        requests._stamp("opened", "q-0123456789ab", channel, author="alice")
    assert channel in str(exc_info.value)
    assert not _rows_or_empty(project)


def test_stamp_caps_the_per_act_author_like_every_other_label(project):
    """The shared `_scrub` helper at `_LABEL_MAX`, the same bound
    `from_label` already takes — over-cap raises the length subclass
    carrying its own field, never a silent truncation."""
    with pytest.raises(requests.RequestTooLong) as exc_info:
        requests._stamp("opened", "q-0123456789ab", "ui",
                        author="x" * (requests._LABEL_MAX + 1))
    assert exc_info.value.field == "act_author"
    assert exc_info.value.limit == requests._LABEL_MAX


def _rows_or_empty(project):
    path = requests._path(project)
    return [] if path is None or not path.exists() else _rows(project)


def test_the_first_append_to_a_fresh_bucket_starts_with_a_row(project):
    """A file that does not exist yet is not torn: no repair newline leads."""
    _open(project)
    assert requests._path(project).read_text(
        encoding="utf-8").startswith("{")


def test_the_kill_switch_stops_the_ledger(project, monkeypatch):
    """#421 posture: with daimon disabled the write path is a no-op, and the
    verbs say so instead of reporting a record nobody wrote."""
    q_id = _open(project)
    before = len(_rows(project))
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    out = requests.append(requests._stamp("suppressed", q_id, "cli-tty"),
                          project_dir=project, writer=Writer.HUMAN)
    assert not out and out.status is _storage.Status.DISABLED
    for call in (
            lambda: _open(project, ask="an ask written while disabled"),
            lambda: requests.revise(q_id, channel="cli-agent", ask="nope",
                                    project_dir=project),
            lambda: requests.accept(q_id, channel="cli-tty",
                                    project_dir=project),
            lambda: requests.suppress(q_id, channel="cli-tty",
                                      project_dir=project),
            lambda: requests.done(q_id, channel="cli-tty", evidence="x",
                                  project_dir=project)):
        with pytest.raises(requests.RequestError):
            call()
    assert len(_rows(project)) == before


def test_an_unwritable_bucket_degrades_instead_of_raising(project):
    """A store that cannot hold a ledger (a FILE where the checkpoint directory
    belongs; a file at one bucket's name is only a taken name, the claim walks
    on). `append` is the layer that must not explode: it reports failure, and
    the verbs above it turn that into a refusal."""
    store_dir = config.checkpoint_dir()
    store_dir.parent.mkdir(parents=True, exist_ok=True)
    store_dir.write_text("not a directory", encoding="utf-8")
    out = requests.append(requests._stamp("opened", "q-0123456789ab",
                                           "cli-tty"),
                          project_dir=project, writer=Writer.HUMAN)
    assert not out and out.status is _storage.Status.UNWRITABLE
    with pytest.raises(_storage.StorageUnwritable):
        _open(project)


def test_an_unreadable_ledger_reads_empty_and_deletes_nothing(project):
    """Undecodable bytes are a read failure, not a licence to rewrite: the
    tolerant reader returns nothing and the deleter touches nothing."""
    q_id = _open(project)
    path = requests._path(project)
    before = path.read_bytes()
    path.write_bytes(b"\xff\xfe not utf-8 at all\n")
    assert requests.events(project_dir=project) == []
    assert requests.records(project_dir=project) == {}
    assert requests._rewrite_without({q_id}, project_dir=project) == []
    assert path.read_bytes() != before        # still the corrupt bytes
    assert path.read_bytes() == b"\xff\xfe not utf-8 at all\n"


def test_fold_tolerates_garbage_ordering_values(project):
    """`order` and `_line` come off disk; a non-integer must fall back to the
    default rather than sink the whole fold."""
    q_id = _open(project)
    rows = requests.events(project_dir=project)
    rows[0]["order"] = "not-a-number"
    rows[0]["_line"] = [1]
    assert fold_rows(rows)[q_id]["state"] == "open"


def test_a_second_opened_row_never_rewrites_the_first(project):
    """Duplicate logical opens: first writer wins, so a replayed row cannot
    quietly change what the recipient was asked."""
    q_id = _open(project)
    replay = requests._stamp("opened", q_id, "cli-tty")
    replay.update({"to": RECIPIENT, "ask": "something else entirely",
                   "why": WHY})
    assert requests.append(replay, project_dir=project, writer=Writer.HUMAN)
    assert requests.get(q_id, project_dir=project)["ask"] == ASK


@pytest.mark.parametrize("field,value", [("to", ""), ("to", "not/a/slug"),
                                         ("ask", "   ")])
def test_an_opened_row_missing_its_addressing_never_founds_a_record(
        project, field, value):
    """The read-boundary shape check: a row edited on disk into something
    unaddressable is inert, not a record addressed to nobody."""
    row = requests._stamp("opened", "q-0123456789ab", "cli-tty")
    row.update({"to": RECIPIENT, "ask": ASK, "why": WHY, field: value})
    assert requests.append(row, project_dir=project, writer=Writer.HUMAN)
    assert requests.records(project_dir=project) == {}


def test_open_refuses_a_malformed_recipient_or_supersedes_id(project):
    with pytest.raises(requests.RequestError):
        _open(project, to="not/a/slug")
    with pytest.raises(requests.RequestError):
        _open(project, supersedes="q-nope")


def test_open_refuses_when_the_sender_project_is_unknown():
    with pytest.raises(requests.RequestError):
        requests.open_request(to=RECIPIENT, ask=ASK, why=WHY,
                              channel="cli-agent", project_dir=None)


def test_the_same_ask_twice_in_one_second_is_refused_not_collided(
        project, use_clock):
    """The id hashes the second, so a re-ask inside one second would land on
    the record already open. It is refused instead of overwriting it."""
    use_clock(FrozenClock(1_786_000_000 * 10 ** 9))
    first = _open(project)
    with pytest.raises(requests.RequestError):
        _open(project)
    assert list(requests.records(project_dir=project)) == [first]


def test_revise_can_replace_the_evidence_alone(project):
    q_id = _open(project, evidence="issue:694")
    requests.revise(q_id, channel="cli-agent", evidence="issue:712",
                    project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["evidence"] == "issue:712"
    assert record["ask"] == ASK and record["revision"] == 1


# ---- forget: the rewrite edges -------------------------------------------


def test_a_deletion_aimed_at_a_bucket_with_no_ledger_removes_nothing(project):
    assert requests._rewrite_without({"q-0123456789ab"},
                                     project_dir=project) == []
    assert requests._rewrite_without({"q-0123456789ab"},
                                     project_dir=None) == []


def test_the_rewrite_drops_blank_and_torn_lines_it_passes_over(project):
    """Blank lines go. A line that does not parse is KEPT verbatim (#1138):
    it may be a row the splitter could not recognise, and dropping bytes the
    caller never asked about is the defect this rewrite used to have."""
    doomed = _open(project)
    kept = _open(project, ask="an unrelated ask about the docs site")
    path = requests._path(project)
    torn = '{"request_id": "q-abcabcabcabc", "ask": "half a r'
    with path.open("a", encoding="utf-8") as handle:
        handle.write("\n")
        handle.write(torn)
    assert requests.forget_content_key(normalize.content_key(ASK),
                                       project_dir=project) == [doomed]
    text = path.read_text(encoding="utf-8")
    assert text.split("\n")[-2] == torn
    assert "" not in text.splitlines()
    assert set(requests.records(project_dir=project)) == {kept}


def test_a_failed_swap_leaves_the_ledger_whole_and_no_tmp_behind(
        project, monkeypatch):
    """Atomic or nothing: if the replace fails, the deletion reports that it
    removed nothing rather than leaving a half-written ledger."""
    q_id = _open(project)
    path = requests._path(project)
    before = path.read_text(encoding="utf-8")

    def boom(src, dst):
        raise OSError("no space left on device")

    monkeypatch.setattr(requests.os, "replace", boom)
    assert requests.forget_content_key(normalize.content_key(ASK),
                                       project_dir=project) == []
    assert path.read_text(encoding="utf-8") == before
    assert requests.get(q_id, project_dir=project) is not None
    assert not list(path.parent.glob("*.tmp"))


def test_a_failed_swap_survives_an_undeletable_tmp(project, monkeypatch):
    """The cleanup of the temp file is best-effort; a failure there must not
    turn a degraded deletion into a crash."""
    _open(project)
    monkeypatch.setattr(requests.os, "replace",
                        lambda src, dst: (_ for _ in ()).throw(OSError()))
    real_unlink = type(requests._path(project)).unlink

    def deny(self, missing_ok=False):
        if self.name.endswith(".tmp"):
            raise OSError("EPERM")
        return real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(type(requests._path(project)), "unlink", deny)
    assert requests.forget_content_key(normalize.content_key(ASK),
                                       project_dir=project) == []


# ---- CLI: the remaining refusal and card branches -------------------------


def test_cli_list_renders_evidence_and_supersedes(project, recipient, capsys):
    from daimon_briefing import cli
    first = _open(project, evidence="issue:694")
    second = _open(project, ask="review it again, with the new numbers",
                   supersedes=first)
    assert cli.main(["request", "list", "--project", project]) == 0
    out = capsys.readouterr().out
    assert "Evidence: issue:694" in out
    assert f"Supersedes: {first}" in out
    assert second in out


def test_cli_done_on_a_rejected_request_refuses(project, recipient,
                                                monkeypatch, capsys):
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    q_id = _open(project)
    assert cli.main(["request", "reject", q_id, "--note", "out of scope",
                     "--project", project]) == 0
    capsys.readouterr()
    rc = cli.main(["request", "done", q_id, "--evidence", "I did it anyway",
                   "--by", "agent", "--project", project])
    assert rc == 1
    assert "request done refused" in capsys.readouterr().out
    assert requests.get(q_id, project_dir=project)["state"] == "rejected"


# ---- PR 2: the join composer -----------------------------------------------
#
# Verdict/suppress/done rows land in the RECIPIENT's own bucket, referencing a
# foreign request id — orphans in that bucket's per-bucket fold (PR 1's
# `records()`). The composer is the read-time join that pairs them with their
# origin (D0), in both directions: sender_join (a sender's asks, joined with
# whatever the recipient decided) and recipient_join (everything addressed to
# this project, scanning every other bucket for the origin row).


def _seed_bucket(project_dir, session="S-bucket"):
    """A real checkpoint bucket, so store.list_buckets() can discover it —
    recipient_join's scan enumerates buckets the same way `daimon projects`
    does. Only SENDER buckets need this; a recipient need not have a
    checkpoint of its own to read its own inbox."""
    store.write_checkpoint(session, {
        "session_id": session, "created": "2026-08-16T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": "something happened here", "trust": "inferred"}]},
    }, project_dir=project_dir, writer=Writer.HUMAN)
    return store.project_slug(project_dir)


def _foreign_ask(project, tag="x", to=None):
    """A real ask from another project's bucket, addressed to `project` (or
    to `to`): the id a recipient verb may answer."""
    sender_slug = _seed_bucket(f"/p/req-foreign-{tag}")
    return requests.open_request(
        to=store.project_slug(project) if to is None else to, ask=ASK,
        why=WHY, channel="cli-agent", project_dir=sender_slug)


def _orphan_verdict(project, request_id, event="accepted", channel="cli-tty"):
    """A verdict row for an id with no ask behind it, written below the
    recipient verbs (they refuse it); the fold's orphan rule is what the
    caller tests."""
    assert requests.append(requests._stamp(event, request_id, channel),
                           project_dir=project, writer=Writer.HUMAN)


def test_sender_join_pulls_in_the_recipients_verdict(project):
    recipient_slug = _seed_bucket("/p/req-recipient-a")
    q_id = _open(project, to=recipient_slug)
    requests.needs_info(q_id, channel="cli-tty", note="which release?",
                        project_dir=recipient_slug)
    joined = requests.sender_join(project_dir=project)
    assert joined[q_id]["state"] == "needs-info"
    # The sender's OWN per-bucket fold never sees it — PR 1 shape, unchanged:
    # the verdict row lives in a different bucket entirely.
    assert requests.get(q_id, project_dir=project)["state"] == "open"


def test_sender_join_filters_suppression_d5(project):
    """D5: to the sender, a suppressed request reads "surfaced, undecided" —
    the recipient's own panel-attention housekeeping never crosses the join."""
    recipient_slug = _seed_bucket("/p/req-recipient-b")
    q_id = _open(project, to=recipient_slug)
    requests.suppress(q_id, channel="cli-tty", project_dir=recipient_slug)
    joined = requests.sender_join(project_dir=project)
    assert joined[q_id]["suppressed"] is False
    assert joined[q_id]["state"] == "open"


def test_sender_join_a_later_verdict_still_lands_after_suppression(project):
    recipient_slug = _seed_bucket("/p/req-recipient-c")
    q_id = _open(project, to=recipient_slug)
    requests.suppress(q_id, channel="cli-tty", project_dir=recipient_slug)
    requests.accept(q_id, channel="cli-tty", project_dir=recipient_slug)
    joined = requests.sender_join(project_dir=project)
    assert joined[q_id]["state"] == "accepted"


def test_sender_join_on_an_unknown_project_is_empty(project):
    assert requests.sender_join(project_dir=None) == {}


def test_sender_join_folds_a_self_addressed_request_without_a_foreign_fetch(
        project, monkeypatch):
    """A self-addressed request (`to == sender_slug`) is entirely local — no
    SECOND bucket exists to fetch, and `sender_join` must skip that fetch
    rather than re-reading its own bucket a second time under a different
    name."""
    my_slug = store.project_slug(project)
    q_id = requests.open_request(to=my_slug, ask=ASK, why=WHY,
                                 channel="cli-agent", project_dir=project)
    real_events = requests.events
    calls = []

    def _tracking(*a, **k):
        calls.append((a, k))
        return real_events(*a, **k)

    monkeypatch.setattr(requests, "events", _tracking)
    joined = requests.sender_join(project_dir=project)
    assert joined[q_id]["ask"] == ASK
    assert joined[q_id]["state"] == "open"
    assert len(calls) == 1  # only the sender's own bucket, read once


def test_recipient_join_finds_asks_addressed_to_this_project(project):
    sender_slug = _seed_bucket("/p/req-sender-a")
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender_slug)
    joined = requests.recipient_join(project_dir=project)
    assert joined[q_id]["ask"] == ASK
    assert joined[q_id]["state"] == "open"
    assert joined[q_id]["from_slug"] == sender_slug


def test_recipient_join_excludes_requests_this_project_sent(project):
    """A project's own OUTGOING asks — opened rows in its own bucket whose
    `to` points elsewhere — must never leak into its own inbox. Only
    requests addressed BACK to this project belong there (D0's join is
    directional: `to == my_slug`, not "any row this bucket ever wrote)."""
    recipient_slug = _seed_bucket("/p/req-recipient-leak")
    requests.open_request(to=recipient_slug, ask=ASK, why=WHY,
                          channel="cli-agent", project_dir=project)
    assert requests.recipient_join(project_dir=project) == {}
    assert requests.inbox_renderable(project_dir=project)["rows"] == []
    assert requests.inbox_listing(project_dir=project) == []


def test_recipient_join_keeps_self_addressed_requests(project):
    """A request addressed TO the sender's own slug (self-addressed — the
    write-audit guard's drive recipes exercise exactly this) is a legitimate
    inbox entry; only requests addressed ELSEWHERE are excluded."""
    my_slug = store.project_slug(project)
    q_id = requests.open_request(to=my_slug, ask=ASK, why=WHY,
                                 channel="cli-agent", project_dir=project)
    joined = requests.recipient_join(project_dir=project)
    assert joined[q_id]["ask"] == ASK
    assert joined[q_id]["state"] == "open"


def test_sender_join_ignores_verdict_rows_this_project_wrote_as_a_recipient(
        project):
    """The symmetric case: verdict/attention rows this project wrote in its
    OWN bucket while answering a FOREIGN ask (no local `opened` row for that
    id) must stay inert in `sender_join` too — the fold's orphan rule
    already guarantees this (no `opened` row, no record), pinned here so a
    future refactor of the row-gathering loop cannot regress it silently."""
    foreign = _foreign_ask(project, "sj")
    requests.accept(foreign, channel="cli-tty", project_dir=project)
    requests.done(foreign, channel="cli-tty", evidence="shipped it",
                 project_dir=project)
    joined = requests.sender_join(project_dir=project)
    assert foreign not in joined
    assert joined == {}
    # ...but the rows are still on disk, per the orphan rule's other half.
    assert any(r.get("request_id") == foreign
              for r in requests.events(project_dir=project))


def test_recipient_join_merges_local_verdict_rows(project):
    sender_slug = _seed_bucket("/p/req-sender-b")
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender_slug)
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    joined = requests.recipient_join(project_dir=project)
    assert joined[q_id]["state"] == "accepted"


def test_recipient_join_orphan_rule_when_sender_bucket_is_gone(project):
    """D0: a verdict/attention row whose origin bucket is unreadable or gone
    is inert in the join but stays visible in the raw audit."""
    foreign = "q-0123456789ab"
    _orphan_verdict(project, foreign)
    joined = requests.recipient_join(project_dir=project)
    assert foreign not in joined
    assert any(r.get("request_id") == foreign
              for r in requests.events(project_dir=project))


def test_recipient_join_ignores_asks_addressed_elsewhere(project):
    sender_slug = _seed_bucket("/p/req-sender-c")
    requests.open_request(to="-p-someone-else", ask=ASK, why=WHY,
                          channel="cli-agent", project_dir=sender_slug)
    assert requests.recipient_join(project_dir=project) == {}


def test_recipient_join_on_an_unknown_project_is_empty(project):
    assert requests.recipient_join(project_dir=None) == {}


def test_inbox_listing_keeps_suppressed_visible_with_a_state(project):
    sender_slug = _seed_bucket("/p/req-sender-d")
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender_slug)
    requests.suppress(q_id, channel="cli-tty", project_dir=project)
    rows = requests.inbox_listing(project_dir=project)
    assert rows[0]["request_id"] == q_id
    assert rows[0]["suppressed"] is True
    assert rows[0]["state"] == "open"


def test_inbox_renderable_drops_suppressed_and_settled(project):
    sender_slug = _seed_bucket("/p/req-sender-e")
    to = store.project_slug(project)
    open_id = requests.open_request(to=to, ask=ASK, why=WHY,
                                    channel="cli-agent", project_dir=sender_slug)
    suppressed_id = requests.open_request(
        to=to, ask="a second ask about the release", why=WHY,
        channel="cli-agent", project_dir=sender_slug)
    requests.suppress(suppressed_id, channel="cli-tty", project_dir=project)
    done_id = requests.open_request(
        to=to, ask="a third ask, already handled", why=WHY,
        channel="cli-agent", project_dir=sender_slug)
    requests.done(done_id, channel="cli-tty", evidence="shipped",
                 project_dir=project)
    entry = requests.inbox_renderable(project_dir=project)
    ids = {r["request_id"] for r in entry["rows"]}
    assert ids == {open_id}


def test_inbox_renderable_caps_and_counts_the_overflow(project):
    sender_slug = _seed_bucket("/p/req-sender-f")
    to = store.project_slug(project)
    for n in range(requests.RENDER_CAP + 2):
        requests.open_request(to=to, ask=f"ask {n} about the release",
                              why=WHY, channel="cli-agent",
                              project_dir=sender_slug)
    entry = requests.inbox_renderable(project_dir=project)
    assert len(entry["rows"]) == requests.RENDER_CAP
    assert entry["overflow"] == 2


def test_needs_surfaced_stamp_and_dedup(project):
    sender_slug = _seed_bucket("/p/req-sender-g")
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender_slug)
    record = requests.recipient_join(project_dir=project)[q_id]
    assert requests.needs_surfaced_stamp(record) is True
    assert requests.stamp_surfaced(q_id, project_dir=project) is True
    record = requests.recipient_join(project_dir=project)[q_id]
    assert requests.needs_surfaced_stamp(record) is False


def test_stamp_dedup_earliest_wins_under_a_duplicate_write(project):
    """Concurrent-brief TOCTOU may at worst duplicate a stamp row; the fold
    already takes the earliest — pin it."""
    sender_slug = _seed_bucket("/p/req-sender-h")
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender_slug)
    assert requests.stamp_surfaced(q_id, project_dir=project) is True
    assert requests.stamp_surfaced(q_id, project_dir=project) is True
    record = requests.recipient_join(project_dir=project)[q_id]
    assert set(record["surfaced"]) == {0}


def test_stamp_dedup_resets_on_a_new_revision_epoch(project):
    sender_slug = _seed_bucket("/p/req-sender-i")
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender_slug)
    requests.stamp_surfaced(q_id, project_dir=project)
    requests.revise(q_id, channel="cli-agent", ask="a sharper ask",
                    project_dir=sender_slug)
    record = requests.recipient_join(project_dir=project)[q_id]
    assert requests.needs_surfaced_stamp(record) is True  # new epoch, unstamped


def test_supersedes_label_names_a_forgotten_lineage(project):
    sender_slug = _seed_bucket("/p/req-sender-j")
    to = store.project_slug(project)
    first = requests.open_request(to=to, ask=ASK, why=WHY,
                                  channel="cli-agent", project_dir=sender_slug)
    second = requests.open_request(
        to=to, ask="review it again, with the new numbers", why=WHY,
        channel="cli-agent", project_dir=sender_slug, supersedes=first)
    record = requests.recipient_join(project_dir=project)[second]
    assert requests.supersedes_label(record) == first
    requests.forget_content_key(normalize.content_key(ASK),
                                project_dir=sender_slug)
    record = requests.recipient_join(project_dir=project)[second]
    assert requests.supersedes_label(record) == f"{first} (record forgotten)"


def test_supersedes_label_is_empty_when_there_is_no_lineage(project):
    sender_slug = _seed_bucket("/p/req-sender-k")
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender_slug)
    record = requests.recipient_join(project_dir=project)[q_id]
    assert requests.supersedes_label(record) == ""


# ---- #694 PR 3: D3 stale derivation (recipient side, K=3) ------------------


def test_is_stale_never_surfaced_never_decays(project):
    sender_slug = _seed_bucket("/p/req-sender-stale-a")
    recipient = "/p/req-recipient-stale-a"
    q_id = requests.open_request(to=store.project_slug(recipient), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender_slug)
    record = requests.recipient_join(project_dir=recipient)[q_id]
    assert record["surfaced"] == {}
    for n in range(5):
        _serialize(recipient, f"S-never-{n}", _iso(n + 1))
    record = requests.recipient_join(project_dir=recipient)[q_id]
    assert requests.is_stale(record, project_dir=recipient) is False


def test_is_stale_after_three_recipient_sessions_past_the_anchor(project):
    sender_slug = _seed_bucket("/p/req-sender-stale-b")
    recipient = "/p/req-recipient-stale-b"
    q_id = requests.open_request(to=store.project_slug(recipient), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender_slug)
    requests.stamp_surfaced(q_id, project_dir=recipient)
    record = requests.recipient_join(project_dir=recipient)[q_id]
    assert requests.is_stale(record, project_dir=recipient) is False
    for n in range(requests.STALE_AFTER_SESSIONS - 1):
        _serialize(recipient, f"S-b{n}", _iso(n + 1))
    record = requests.recipient_join(project_dir=recipient)[q_id]
    assert requests.is_stale(record, project_dir=recipient) is False  # 2 of 3
    _serialize(recipient, "S-b-last",
              _iso(requests.STALE_AFTER_SESSIONS + 1))
    record = requests.recipient_join(project_dir=recipient)[q_id]
    assert requests.is_stale(record, project_dir=recipient) is True


def test_is_stale_never_applies_to_a_decided_state(project):
    sender_slug = _seed_bucket("/p/req-sender-stale-c")
    recipient = "/p/req-recipient-stale-c"
    q_id = requests.open_request(to=store.project_slug(recipient), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender_slug)
    requests.stamp_surfaced(q_id, project_dir=recipient)
    requests.accept(q_id, channel="cli-tty", project_dir=recipient)
    for n in range(requests.STALE_AFTER_SESSIONS + 1):
        _serialize(recipient, f"S-c{n}", _iso(n + 1))
    record = requests.recipient_join(project_dir=recipient)[q_id]
    assert record["state"] == "accepted"
    assert requests.is_stale(record, project_dir=recipient) is False


def test_render_state_labels_stale_without_writing_it(project):
    sender_slug = _seed_bucket("/p/req-sender-stale-d")
    recipient = "/p/req-recipient-stale-d"
    q_id = requests.open_request(to=store.project_slug(recipient), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender_slug)
    requests.stamp_surfaced(q_id, project_dir=recipient)
    for n in range(requests.STALE_AFTER_SESSIONS + 1):
        _serialize(recipient, f"S-d{n}", _iso(n + 1))
    before = requests.events(project_dir=recipient)
    record = requests.recipient_join(project_dir=recipient)[q_id]
    assert requests.render_state(record, project_dir=recipient) == "stale"
    assert record["state"] == "open"  # never written to disk
    assert requests.events(project_dir=recipient) == before  # no new row


# ---- staleness anchors on SURFACED for both kinds ----------------------------
#
# An `info` ask waits in the same decision panel a `work` ask does (receiver
# consent), so the card a person was shown is the attention the clock measures
# for either kind; a live-delivery stamp alone never decays an ask.


@pytest.mark.parametrize("kind", ["info", "work"])
def test_is_stale_ask_after_three_recipient_sessions_past_surfaced(
        project, kind):
    sender_slug = _seed_bucket(f"/p/req-sender-stale-{kind}-s")
    recipient = f"/p/req-recipient-stale-{kind}-s"
    q_id = requests.open_request(
        to=store.project_slug(recipient), ask=ASK, why=WHY,
        channel="cli-tty", kind=kind, project_dir=sender_slug)
    requests.stamp_surfaced(q_id, project_dir=recipient)
    record = requests.recipient_join(project_dir=recipient)[q_id]
    assert requests.is_stale(record, project_dir=recipient) is False
    for n in range(requests.STALE_AFTER_SESSIONS):
        _serialize(recipient, f"S-{kind}-s{n}", _iso(n + 1))
    record = requests.recipient_join(project_dir=recipient)[q_id]
    assert requests.is_stale(record, project_dir=recipient) is True


@pytest.mark.parametrize("kind", ["info", "work"])
def test_is_stale_ask_never_surfaced_never_decays(project, kind):
    sender_slug = _seed_bucket(f"/p/req-sender-stale-{kind}-n")
    recipient = f"/p/req-recipient-stale-{kind}-n"
    q_id = requests.open_request(
        to=store.project_slug(recipient), ask=ASK, why=WHY,
        channel="cli-tty", kind=kind, project_dir=sender_slug)
    for n in range(5):
        _serialize(recipient, f"S-{kind}-n{n}", _iso(n + 1))
    record = requests.recipient_join(project_dir=recipient)[q_id]
    assert requests.is_stale(record, project_dir=recipient) is False


@pytest.mark.parametrize("kind", ["info", "work"])
def test_is_stale_ask_ignores_a_delivered_stamp(project, kind):
    """A live-delivery stamp alone, with no brief ever rendering the card,
    must not decay an ask of either kind."""
    sender_slug = _seed_bucket(f"/p/req-sender-stale-{kind}-d")
    recipient = f"/p/req-recipient-stale-{kind}-d"
    q_id = requests.open_request(
        to=store.project_slug(recipient), ask=ASK, why=WHY,
        channel="cli-tty", kind=kind, project_dir=sender_slug)
    requests.stamp_delivered(q_id, f"S-{kind}-d-session",
                             project_dir=recipient)
    for n in range(requests.STALE_AFTER_SESSIONS + 1):
        _serialize(recipient, f"S-{kind}-d{n}", _iso(n + 1))
    record = requests.recipient_join(project_dir=recipient)[q_id]
    assert requests.is_stale(record, project_dir=recipient) is False


def test_inbox_renderable_drops_stale_but_inbox_listing_keeps_it(project):
    sender_slug = _seed_bucket("/p/req-sender-stale-e")
    recipient = "/p/req-recipient-stale-e"
    q_id = requests.open_request(to=store.project_slug(recipient), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender_slug)
    requests.stamp_surfaced(q_id, project_dir=recipient)
    for n in range(requests.STALE_AFTER_SESSIONS + 1):
        _serialize(recipient, f"S-e{n}", _iso(n + 1))
    assert requests.inbox_renderable(project_dir=recipient)["rows"] == []
    rows = requests.inbox_listing(project_dir=recipient)
    assert rows[0]["request_id"] == q_id


# ---- #694 PR 3: sender-side verdict panel (D2/D3, K=2) ---------------------


def test_needs_verdict_surfaced_stamp_and_dedup(project):
    recipient_slug = _seed_bucket("/p/req-recipient-verdict-a")
    q_id = _open(project, to=recipient_slug)
    requests.accept(q_id, channel="cli-tty", project_dir=recipient_slug)
    record = requests.sender_join(project_dir=project)[q_id]
    assert requests.needs_verdict_surfaced_stamp(record) is True
    assert requests.stamp_verdict_surfaced(q_id, project_dir=project) is True
    record = requests.sender_join(project_dir=project)[q_id]
    assert requests.needs_verdict_surfaced_stamp(record) is False
    assert record["verdict_surfaced"][record["revision"]]


def test_stamp_verdict_surfaced_is_write_once_earliest_wins(project):
    recipient_slug = _seed_bucket("/p/req-recipient-verdict-b")
    q_id = _open(project, to=recipient_slug)
    requests.accept(q_id, channel="cli-tty", project_dir=recipient_slug)
    assert requests.stamp_verdict_surfaced(q_id, project_dir=project) is True
    assert requests.stamp_verdict_surfaced(q_id, project_dir=project) is True
    rows = [r for r in requests.events(project_dir=project)
            if r.get("event") == "verdict_surfaced"]
    assert len(rows) == 2  # both written…
    record = requests.sender_join(project_dir=project)[q_id]
    assert record["verdict_surfaced"][record["revision"]] == rows[0]["ts"]  # …earliest


def test_verdict_panel_expired_after_two_sender_sessions(project):
    recipient_slug = _seed_bucket("/p/req-recipient-verdict-c")
    q_id = _open(project, to=recipient_slug)
    requests.accept(q_id, channel="cli-tty", project_dir=recipient_slug)
    requests.stamp_verdict_surfaced(q_id, project_dir=project)
    record = requests.sender_join(project_dir=project)[q_id]
    assert requests.verdict_panel_expired(record, project_dir=project) is False
    _serialize(project, "S-vp-0", _iso(1))
    record = requests.sender_join(project_dir=project)[q_id]
    assert requests.verdict_panel_expired(record, project_dir=project) is False
    _serialize(project, "S-vp-1", _iso(requests.VERDICT_PANEL_SESSIONS + 1))
    record = requests.sender_join(project_dir=project)[q_id]
    assert requests.verdict_panel_expired(record, project_dir=project) is True


def test_verdict_panel_never_expires_before_the_first_stamp(project):
    recipient_slug = _seed_bucket("/p/req-recipient-verdict-d")
    q_id = _open(project, to=recipient_slug)
    requests.accept(q_id, channel="cli-tty", project_dir=recipient_slug)
    record = requests.sender_join(project_dir=project)[q_id]
    assert record["verdict_surfaced"] == {}
    assert requests.verdict_panel_expired(record, project_dir=project) is False


def test_verdict_renderable_shows_decided_requests_only(project):
    recipient_slug = _seed_bucket("/p/req-recipient-verdict-e")
    open_id = _open(project, to=recipient_slug, ask="still open, no verdict")
    accepted_id = _open(project, to=recipient_slug,
                        ask="accepted, should show")
    requests.accept(accepted_id, channel="cli-tty", project_dir=recipient_slug)
    entry = requests.verdict_renderable(project_dir=project)
    ids = {r["request_id"] for r in entry["rows"]}
    assert ids == {accepted_id}
    assert open_id not in ids


def test_verdict_renderable_caps_and_counts_the_overflow(project):
    recipient_slug = _seed_bucket("/p/req-recipient-verdict-f")
    for n in range(requests.RENDER_CAP + 2):
        q_id = _open(project, to=recipient_slug,
                     ask=f"ask {n} about the release")
        requests.accept(q_id, channel="cli-tty", project_dir=recipient_slug)
    entry = requests.verdict_renderable(project_dir=project)
    assert len(entry["rows"]) == requests.RENDER_CAP
    assert entry["overflow"] == 2


def test_verdict_renderable_excludes_expired_verdicts(project):
    recipient_slug = _seed_bucket("/p/req-recipient-verdict-g")
    q_id = _open(project, to=recipient_slug)
    requests.accept(q_id, channel="cli-tty", project_dir=recipient_slug)
    requests.stamp_verdict_surfaced(q_id, project_dir=project)
    for n in range(requests.VERDICT_PANEL_SESSIONS + 1):
        _serialize(project, f"S-vpe-{n}", _iso(n + 1))
    entry = requests.verdict_renderable(project_dir=project)
    assert entry["rows"] == []


def test_verdict_renderable_still_visible_in_sender_join(project):
    """D3: only ambient panel attention decays — the record itself stays
    fully readable through the composer regardless of expiry."""
    recipient_slug = _seed_bucket("/p/req-recipient-verdict-h")
    q_id = _open(project, to=recipient_slug)
    requests.accept(q_id, channel="cli-tty", project_dir=recipient_slug)
    requests.stamp_verdict_surfaced(q_id, project_dir=project)
    for n in range(requests.VERDICT_PANEL_SESSIONS + 1):
        _serialize(project, f"S-vpv-{n}", _iso(n + 1))
    assert requests.verdict_renderable(project_dir=project)["rows"] == []
    record = requests.sender_join(project_dir=project)[q_id]
    assert record["state"] == "accepted"


# ---- #694 PR 3: status counts ----------------------------------------------


def test_status_counts_open_sent_and_awaiting_you(project):
    recipient_slug = _seed_bucket("/p/req-status-recipient-a")
    _open(project, to=recipient_slug, ask="still open")
    accepted_id = _open(project, to=recipient_slug, ask="decided already")
    requests.accept(accepted_id, channel="cli-tty", project_dir=recipient_slug)
    sender_slug = _seed_bucket("/p/req-status-sender-b")
    requests.open_request(to=store.project_slug(project), ask="please look",
                          why="because", channel="cli-agent",
                          project_dir=sender_slug)
    counts = requests.status_counts(project_dir=project)
    assert counts == {"open_sent": 1, "awaiting_you": 1, "notes": ()}


def test_status_counts_zero_with_nothing_recorded(project):
    assert requests.status_counts(project_dir=project) == \
        {"open_sent": 0, "awaiting_you": 0, "notes": ()}


def test_status_counts_unknown_project_is_zero():
    assert requests.status_counts(project_dir=None) == \
        {"open_sent": 0, "awaiting_you": 0, "notes": ()}


def test_status_counts_include_suppressed_and_stale(project):
    """Status is a full honest count, not an attention-filtered display:
    suppressed/stale requests are still awaiting a decision."""
    recipient_slug = _seed_bucket("/p/req-status-recipient-c")
    q_id = _open(project, to=recipient_slug)
    requests.suppress(q_id, channel="cli-tty", project_dir=recipient_slug)
    assert requests.status_counts(project_dir=project) == \
        {"open_sent": 1, "awaiting_you": 0, "notes": ()}


# ---- PR 2: `request inbox` -------------------------------------------------


def test_cli_request_inbox_shows_addressed_asks(project, recipient, capsys):
    from daimon_briefing import cli
    assert _cli_open(project, recipient) == 0
    capsys.readouterr()
    rc = cli.main(["request", "inbox", "--project", OTHER])
    assert rc == 0
    out = capsys.readouterr().out
    assert ASK in out
    assert "From:" in out


def test_cli_request_inbox_renders_evidence(project, recipient, capsys):
    from daimon_briefing import cli
    assert _cli_open(project, recipient, "--evidence", "issue:694") == 0
    capsys.readouterr()
    rc = cli.main(["request", "inbox", "--project", OTHER])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Evidence: issue:694" in out


def test_cli_request_inbox_json_matches_inbox_listing(project, recipient,
                                                       capsys):
    from daimon_briefing import cli
    assert _cli_open(project, recipient) == 0
    capsys.readouterr()
    rc = cli.main(["request", "inbox", "--json", "--project", OTHER])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == requests.inbox_listing(project_dir=OTHER)


def test_request_inbox_json_payload_carries_kind_including_the_legacy_default(
        project, recipient, monkeypatch, capsys):
    """#961 review finding 4. `list --json` was pinned in the prior commit,
    but `inbox --json` is the RECIPIENT-side payload — the one a future
    `accept --by agent` gate reads, and the one a downstream consumer
    parses to decide what it owes. Both `--json` surfaces are the same raw
    fold record and both gained `kind` in this slice; this pins the other
    one the same way, for a fresh info request and for a record simulating
    the legacy default."""
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    info_id = requests.open_request(
        to=store.project_slug(OTHER), ask=ASK, why=WHY, channel="cli-tty",
        kind="info", project_dir=project)
    legacy_id = requests.open_request(
        to=store.project_slug(OTHER), ask="a second, older-shaped ask",
        why=WHY, channel="cli-tty", project_dir=project)
    path = (config.checkpoint_dir() / store.project_slug(project)
            / "requests.jsonl")
    rows = [json.loads(ln) for ln in
            path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    for row in rows:
        if row.get("request_id") == legacy_id:
            del row["kind"]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n",
                    encoding="utf-8")
    capsys.readouterr()
    rc = cli.main(["request", "inbox", "--json", "--project", OTHER])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    by_id = {row["request_id"]: row for row in payload}
    assert by_id[info_id]["kind"] == "info"
    assert by_id[legacy_id]["kind"] == "work"


def test_cli_request_inbox_empty_says_so(recipient, capsys):
    from daimon_briefing import cli
    rc = cli.main(["request", "inbox", "--project", OTHER])
    assert rc == 0
    assert "no requests addressed to this project" in capsys.readouterr().out


def test_cli_request_inbox_shows_the_suppressed_marker(project, recipient,
                                                        monkeypatch, capsys):
    from daimon_briefing import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    assert _cli_open(project, recipient) == 0
    q_id = next(iter(requests.recipient_join(project_dir=OTHER)))
    assert cli.main(["request", "suppress", q_id, "--project", OTHER]) == 0
    capsys.readouterr()
    rc = cli.main(["request", "inbox", "--project", OTHER])
    assert rc == 0
    out = capsys.readouterr().out
    assert q_id in out and "suppressed" in out.lower()


def test_cli_request_inbox_shows_the_stale_label(project, recipient, capsys):
    from daimon_briefing import cli
    assert _cli_open(project, recipient) == 0
    q_id = next(iter(requests.recipient_join(project_dir=OTHER)))
    requests.stamp_surfaced(q_id, project_dir=OTHER)
    for n in range(requests.STALE_AFTER_SESSIONS + 1):
        _serialize(OTHER, f"S-cli-stale-{n}", _iso(n + 1))
    capsys.readouterr()
    rc = cli.main(["request", "inbox", "--project", OTHER])
    assert rc == 0
    out = capsys.readouterr().out
    assert "stale" in out
    assert q_id in out


def test_cli_request_list_shows_the_stale_label_when_self_addressed(
        project, capsys):
    from daimon_briefing import cli
    my_slug = store.project_slug(project)
    rc = cli.main(["request", "open", "--to", project, "--ask", ASK,
                   "--why", WHY, "--by", "agent", "--anyway",
                   "--project", project])
    assert rc == 0
    q_id = next(iter(requests.records(project_dir=project)))
    requests.stamp_surfaced(q_id, project_dir=my_slug)
    for n in range(requests.STALE_AFTER_SESSIONS + 1):
        _serialize(project, f"S-list-stale-{n}", _iso(n + 1))
    capsys.readouterr()
    rc = cli.main(["request", "list", "--project", project])
    assert rc == 0
    out = capsys.readouterr().out
    assert "stale" in out


def test_cli_request_inbox_renders_the_forgotten_supersedes_lineage(
        project, recipient, capsys):
    from daimon_briefing import cli, normalize
    assert _cli_open(project, recipient) == 0
    first = next(iter(requests.recipient_join(project_dir=OTHER)))
    second = requests.open_request(
        to=store.project_slug(OTHER), ask="review it again, new numbers",
        why=WHY, channel="cli-agent", project_dir=project, supersedes=first)
    requests.forget_content_key(normalize.content_key(ASK),
                                project_dir=project)
    capsys.readouterr()
    rc = cli.main(["request", "inbox", "--project", OTHER])
    assert rc == 0
    out = capsys.readouterr().out
    assert second in out
    assert f"{first} (record forgotten)" in out


# ---- live delivery (#756, PR 1 — the ledger layer) -------------------------
#
# The design's invariant: the ledger stays store-and-forward and only the
# render surface gains a second door. Delivery adds zero assertion power, so
# `delivered` is an attention row exactly like `surfaced` — mechanical
# channel, never moves the record's age, never touches its state. What it
# does NOT share with `surfaced` is the dedup key: a brief renders a request
# once per revision epoch, but delivery renders it once per epoch PER LIVE
# SESSION, because two sessions running side by side each need the ask.


def test_delivered_is_in_the_event_vocabulary():
    """The second deliberate widening (after #694 PR 3's `done_verified`).
    An older reader drops the unknown row and keeps rendering the request as
    undelivered — a duplicate nudge, never a swallowed ask."""
    assert "delivered" in requests.EVENTS


def test_delivered_rows_fold_per_session_within_a_revision_epoch(project):
    """Write-once per (request id, revision epoch, session id): two live
    sessions each receive the ask, and a second stamp for a session already
    delivered to is absorbed earliest-wins."""
    q_id = _open(project)
    rows = requests.events(project_dir=project)
    base = rows[0]["order"]

    def at(seconds, session):
        row = requests._stamp("delivered", q_id, "mechanical",
                              now_ns=base + seconds * 10 ** 9)
        row["session"] = session
        return row

    rows.append(at(10, "S-alpha"))
    rows.append(at(20, "S-alpha"))
    rows.append(at(30, "S-beta"))
    record = fold_rows(rows)[q_id]
    assert set(record["delivered"]) == {0}
    assert set(record["delivered"][0]) == {"S-alpha", "S-beta"}
    # Earliest row for a session wins: the 20s stamp never overwrote the 10s.
    assert record["delivered"][0]["S-alpha"] == requests._ts(base + 10 * 10 ** 9)


def test_a_revise_reopens_delivery_for_every_session(project):
    """D3: a revise clears the stamp so the sharpened ask re-delivers — the
    same epoch mechanism `surfaced` uses, so a session that already saw the
    old ask sees the new one."""
    q_id = _open(project)
    rows = requests.events(project_dir=project)
    base = rows[0]["order"]

    def at(seconds, session):
        row = requests._stamp("delivered", q_id, "mechanical",
                              now_ns=base + seconds * 10 ** 9)
        row["session"] = session
        return row

    rows.append(at(10, "S-alpha"))
    revised = requests._stamp("revised", q_id, "cli-agent",
                              now_ns=base + 20 * 10 ** 9)
    revised["ask"] = "the sharpened ask, after a revise"
    rows.append(revised)
    rows.append(at(30, "S-alpha"))
    record = fold_rows(rows)[q_id]
    assert set(record["delivered"]) == {0, 1}
    assert record["delivered"][1]["S-alpha"] == requests._ts(base + 30 * 10 ** 9)


def test_a_delivered_row_without_a_session_is_inert(project):
    """The session id IS the dedup key. A row that lost it (hand-edited, or
    written by a future path that forgot) must not silently dedup every
    session at once — it folds away instead."""
    q_id = _open(project)
    rows = requests.events(project_dir=project)
    rows.append(requests._stamp("delivered", q_id, "mechanical"))
    assert fold_rows(rows)[q_id]["delivered"] == {}


def test_delivered_never_moves_the_records_age(project):
    """An attention row, like `surfaced`: a session that merely received the
    nudge must not make an untouched ask sort as freshly updated."""
    q_id = _open(project)
    before = requests.get(q_id, project_dir=project)["updated_at"]
    assert requests.stamp_delivered(q_id, "S-alpha", project_dir=project)
    after = requests.get(q_id, project_dir=project)
    assert after["updated_at"] == before
    assert after["state"] == "open"


def test_needs_delivered_stamp_is_per_session(project):
    sender_slug = _seed_bucket("/p/req-sender-deliver")
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender_slug)
    record = requests.recipient_join(project_dir=project)[q_id]
    assert requests.needs_delivered_stamp(record, "S-alpha") is True
    assert requests.stamp_delivered(q_id, "S-alpha", project_dir=project)
    record = requests.recipient_join(project_dir=project)[q_id]
    assert requests.needs_delivered_stamp(record, "S-alpha") is False
    # A second live session still owes the ask.
    assert requests.needs_delivered_stamp(record, "S-beta") is True


def test_stamp_delivered_carries_the_session_and_stays_mechanical(project):
    q_id = _open(project)
    assert requests.stamp_delivered(q_id, "S-alpha", project_dir=project)
    row = [r for r in _rows(project) if r["event"] == "delivered"][0]
    assert row["session"] == "S-alpha"
    assert row["channel"] == "mechanical"
    assert row["authority"] == authority.of_channel("requests", "mechanical")


def test_stamp_delivered_refuses_a_blank_session(project):
    q_id = _open(project)
    with pytest.raises(requests.RequestError):
        requests.stamp_delivered(q_id, "   ", project_dir=project)


# ---- live delivery (#756, PR 2 — selection and the hook backend) ----------
#
# What may be delivered is exactly what the brief panel would have rendered:
# undecided, unsuppressed, not stale. The design's whole claim is that
# delivery is a second door onto the same record, so the day the panel's
# filter and delivery's filter disagree, one of them is showing an ask the
# other decided was not worth attention.


def test_deliverable_is_the_panel_filter_plus_this_session(project):
    sender = _seed_bucket("/p/deliver-sender-a")
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender)
    rows = requests.deliverable("S-alpha", project_dir=project)["rows"]
    assert [r["request_id"] for r in rows] == [q_id]
    # Delivered once, gone for THIS session, still owed to the next one.
    assert requests.stamp_delivered(q_id, "S-alpha", project_dir=project)
    assert requests.deliverable("S-alpha", project_dir=project)["rows"] == []
    assert [r["request_id"] for r in
            requests.deliverable("S-beta", project_dir=project)["rows"]] == [q_id]


def test_deliverable_excludes_decided_suppressed_and_stale(project):
    sender = _seed_bucket("/p/deliver-sender-b")

    def ask(text):
        return requests.open_request(to=store.project_slug(project), ask=text,
                                     why=WHY, channel="cli-agent",
                                     project_dir=sender)

    decided = ask("the decided ask, already answered")
    requests.accept(decided, channel="cli-tty", project_dir=project)
    suppressed = ask("the suppressed ask, hidden from the panel")
    requests.suppress(suppressed, channel="cli-tty", project_dir=project)
    stale = ask("the stale ask, whose attention decayed")
    requests.stamp_surfaced(stale, project_dir=project)
    for n in range(requests.STALE_AFTER_SESSIONS + 1):
        _serialize(project, f"S-deliver-stale-{n}", _iso(n + 1))
    live = ask("the live ask, still owed a decision")
    ids = {r["request_id"] for r in
           requests.deliverable("S-alpha", project_dir=project)["rows"]}
    assert ids == {live}


def test_deliverable_re_offers_a_revised_ask_to_a_delivered_session(project):
    sender = _seed_bucket("/p/deliver-sender-c")
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender)
    assert requests.stamp_delivered(q_id, "S-alpha", project_dir=project)
    assert requests.deliverable("S-alpha", project_dir=project)["rows"] == []
    requests.revise(q_id, channel="cli-agent", ask="the sharpened ask",
                    project_dir=sender)
    assert [r["request_id"] for r in
            requests.deliverable("S-alpha", project_dir=project)["rows"]] == [q_id]


def test_deliverable_caps_at_the_render_budget(project):
    sender = _seed_bucket("/p/deliver-sender-d")
    for n in range(requests.RENDER_CAP + 2):
        requests.open_request(to=store.project_slug(project),
                              ask=f"ask number {n} about the release",
                              why=WHY, channel="cli-agent", project_dir=sender)
    assert len(requests.deliverable("S-alpha", project_dir=project)["rows"]) \
        == requests.RENDER_CAP


def test_deliverable_never_offers_this_projects_own_outgoing_ask(project):
    _open(project, to=RECIPIENT)
    assert requests.deliverable("S-alpha", project_dir=project)["rows"] == []


def test_deliverable_without_a_session_offers_nothing(project):
    """The session id is half the write-once key. With no session there is
    nothing to dedup against, so delivering would re-nudge forever."""
    sender = _seed_bucket("/p/deliver-sender-e")
    requests.open_request(to=store.project_slug(project), ask=ASK, why=WHY,
                          channel="cli-agent", project_dir=sender)
    assert requests.deliverable("", project_dir=project)["rows"] == []


# ---- the hook backend -----------------------------------------------------


def _inject(project, session="S-alpha"):
    from daimon_briefing import cli
    return cli.main(["request-inject", "--project", project,
                     "--session", session])


def test_request_inject_is_silent_while_the_flag_is_off(
        project, capsys, monkeypatch):
    """Default OFF: briefing-only is the correct posture for short sessions
    and the noise budget errs toward silence."""
    monkeypatch.delenv("DAIMON_LIVE_DELIVERY", raising=False)
    sender = _seed_bucket("/p/deliver-sender-f")
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender)
    capsys.readouterr()
    assert _inject(project) == 0
    assert capsys.readouterr().out == ""
    # Nothing stamped either: an undelivered ask must stay undelivered.
    record = requests.recipient_join(project_dir=project)[q_id]
    assert requests.needs_delivered_stamp(record, "S-alpha") is True


def test_request_inject_renders_the_ask_and_stamps_it(
        project, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_LIVE_DELIVERY", "1")
    sender = _seed_bucket("/p/deliver-sender-g")
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender)
    capsys.readouterr()
    assert _inject(project) == 0
    out = capsys.readouterr().out
    assert q_id in out
    assert ASK in out
    record = requests.recipient_join(project_dir=project)[q_id]
    assert requests.needs_delivered_stamp(record, "S-alpha") is False


def test_request_inject_delivers_once_per_session(
        project, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_LIVE_DELIVERY", "1")
    sender = _seed_bucket("/p/deliver-sender-h")
    requests.open_request(to=store.project_slug(project), ask=ASK, why=WHY,
                          channel="cli-agent", project_dir=sender)
    capsys.readouterr()
    assert _inject(project) == 0
    assert capsys.readouterr().out.strip()
    assert _inject(project) == 0
    assert capsys.readouterr().out == ""
    # A different live session still receives it.
    assert _inject(project, session="S-beta") == 0
    assert capsys.readouterr().out.strip()


def test_request_inject_says_how_to_act_on_the_ask(
        project, capsys, monkeypatch):
    """The nudge is useless without the verb that answers it, and the verbs
    that decide are human-only — the line must not imply the agent can."""
    monkeypatch.setenv("DAIMON_LIVE_DELIVERY", "1")
    sender = _seed_bucket("/p/deliver-sender-i")
    requests.open_request(to=store.project_slug(project), ask=ASK, why=WHY,
                          channel="cli-agent", project_dir=sender)
    capsys.readouterr()
    assert _inject(project) == 0
    assert "daimon request inbox" in capsys.readouterr().out


def test_request_inject_returns_zero_when_the_ledger_is_unreadable(
        project, capsys, monkeypatch):
    """It sits on the user's per-prompt critical path: a broken ledger must
    cost a nudge, never the prompt (fail-open, like recall-inject)."""
    monkeypatch.setenv("DAIMON_LIVE_DELIVERY", "1")
    monkeypatch.setattr(requests, "deliverable",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError))
    capsys.readouterr()
    assert _inject(project) == 0
    assert capsys.readouterr().out == ""


def test_request_inject_needs_no_session_to_stay_quiet(
        project, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_LIVE_DELIVERY", "1")
    sender = _seed_bucket("/p/deliver-sender-j")
    requests.open_request(to=store.project_slug(project), ask=ASK, why=WHY,
                          channel="cli-agent", project_dir=sender)
    from daimon_briefing import cli
    capsys.readouterr()
    assert cli.main(["request-inject", "--project", project]) == 0
    assert capsys.readouterr().out == ""


# ---- #798: `request list` must fold the sender lane, like the panels do ------
#
# A request's rows span two buckets: `opened` in the sender's, the verdict in the
# recipient's. `inbox` joins across buckets (recipient_join) and the verdict panel
# joins across buckets (sender_join), but `listing` folded only the local bucket, so
# every ask a project SENT read `open` forever after it was decided.


def _listed(project, q_id):
    return {r["request_id"]: r for r in requests.listing(project_dir=project)}[q_id]


def test_listing_reports_the_recipients_human_done_verdict(project):
    """RENAMED from `test_listing_reports_the_recipients_verdict` (#978):
    the fixture used an agent channel, which pre-#978 was indistinguishable
    from a genuine verdict for a work ask. Switched to a human channel so
    this test keeps proving its ORIGINAL point — #798: the surface the
    verdict panel's overflow line points at ("+N more decided — daimon
    request list") must be able to show a decided record joined across
    buckets. The agent-claim case gets its own test below."""
    recipient_slug = _seed_bucket("/p/req-list-verdict")
    q_id = _open(project, to=recipient_slug)
    requests.done(q_id, channel="cli-tty", evidence="shipped in abc1234",
                  project_dir=recipient_slug)
    assert _listed(project, q_id)["state"] == "done"


def test_listing_reports_the_recipients_pending_claim_not_done(project):
    """#978: an agent's completion claim on a work ask must reach `request
    list` too — joined across buckets exactly like a genuine verdict — but
    it renders as still open, with the claim marked pending on the record.
    #1339: the sender's record carries no claim text until the recipient's
    person accepts it."""
    recipient_slug = _seed_bucket("/p/req-list-claim")
    q_id = _open(project, to=recipient_slug)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc1234",
                  project_dir=recipient_slug)
    record = _listed(project, q_id)
    assert record["state"] == "open"
    assert record["done_pending"] is True
    assert record["done_evidence"] == ""
    assert record["done_evidence_withheld"] is True


def test_listing_reports_a_rejection_too(project):
    recipient_slug = _seed_bucket("/p/req-list-reject")
    q_id = _open(project, to=recipient_slug)
    requests.reject(q_id, channel="cli-tty", note="not this quarter",
                    project_dir=recipient_slug)
    assert _listed(project, q_id)["state"] == "rejected"


def test_listing_does_not_leak_the_recipients_suppression_d5(project):
    """D5 runs the OTHER way here. Joining the recipient's rows must not teach the
    sender that its ask was muted from the recipient's panel: it reads undecided and
    goes stale on the normal schedule. The filter belongs on FOREIGN rows only."""
    recipient_slug = _seed_bucket("/p/req-list-suppressed")
    q_id = _open(project, to=recipient_slug)
    requests.suppress(q_id, channel="cli-tty", project_dir=recipient_slug)
    listed = _listed(project, q_id)
    assert listed["suppressed"] is False
    assert listed["state"] == "open"


def test_listing_keeps_the_sent_lane_out_of_the_inbox(project):
    """The property most likely to regress when the data source moves. `listing` is
    the SENT lane: an ask addressed TO this project, opened elsewhere, has never
    appeared here (verified against the pre-change behaviour) and must not start
    appearing once foreign rows are joined in."""
    sender_slug = _seed_bucket("/p/req-list-inbound")
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK, why=WHY,
                                 channel="cli-agent", project_dir=sender_slug)
    requests.suppress(q_id, channel="cli-tty", project_dir=project)
    assert q_id not in {r["request_id"] for r in requests.listing(project_dir=project)}
    # ...and it is still reachable where it belongs, the inbox.
    assert requests.recipient_join(project_dir=project)[q_id]["suppressed"] is True


# ---- #800: the live nudge must report what its cap withheld ----------------
#
# `renderable()` returns {"rows", "overflow"} because, in its own words,
# silently dropping an addressed ask is the one failure this feature cannot
# have. `deliverable()` inherited that ordering and cap and dropped the
# overflow signal that made the cap safe.


def _addressed(project, sender, n):
    return [requests.open_request(to=store.project_slug(project), ask=f"ask {i}",
                                  why=WHY, channel="cli-agent", project_dir=sender)
            for i in range(n)]


def test_deliverable_reports_what_the_cap_withheld(project):
    sender = _seed_bucket("/p/deliver-overflow-a")
    _addressed(project, sender, requests.RENDER_CAP + 2)
    entry = requests.deliverable("S-alpha", project_dir=project)
    assert len(entry["rows"]) == requests.RENDER_CAP
    assert entry["overflow"] == 2


def test_deliverable_overflow_is_zero_when_nothing_is_withheld(project):
    sender = _seed_bucket("/p/deliver-overflow-b")
    _addressed(project, sender, 1)
    entry = requests.deliverable("S-alpha", project_dir=project)
    assert len(entry["rows"]) == 1 and entry["overflow"] == 0


def test_deliverable_overflow_counts_after_dedup_not_before(project):
    """The dedup filter runs BEFORE the cap, deliberately, so already-delivered
    asks cannot hide an unseen one. The count has to be taken after that same
    filter or it reports asks this session has already been shown."""
    sender = _seed_bucket("/p/deliver-overflow-c")
    ids = _addressed(project, sender, requests.RENDER_CAP + 2)
    # Show this session everything except the two most recent.
    for q in ids[:requests.RENDER_CAP]:
        requests.stamp_delivered(q, "S-alpha", project_dir=project)
    entry = requests.deliverable("S-alpha", project_dir=project)
    assert len(entry["rows"]) == 2, "only the undelivered ones remain"
    assert entry["overflow"] == 0, "nothing is withheld once dedup has run"


def test_inject_names_the_ask_it_withheld(project, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_LIVE_DELIVERY", "1")
    sender = _seed_bucket("/p/deliver-overflow-d")
    _addressed(project, sender, requests.RENDER_CAP + 2)
    assert _inject(project) == 0
    out = capsys.readouterr().out
    assert "+2 more waiting" in out, out


def test_inject_adds_no_overflow_line_when_it_withheld_nothing(
        project, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_LIVE_DELIVERY", "1")
    sender = _seed_bucket("/p/deliver-overflow-e")
    _addressed(project, sender, 1)
    assert _inject(project) == 0
    out = capsys.readouterr().out
    assert "more waiting" not in out, out


# ---- #803: a second verdict must get its own first look --------------------
#
# The sender stamp was write-once per RECORD, on the premise that "a verdict is
# terminal once it lands". needs-info is a verdict state and is NOT terminal:
# answering it with `revise` and receiving a real verdict afterwards is the
# ordinary negotiation path. The decay clock started on the needs-info and kept
# running, so the acceptance that followed expired before it was ever shown.


def _sender_session(project, sid, created):
    store.write_checkpoint(sid, {
        "session_id": sid, "created": created,
        "working_context": {"recent_decisions": [
            {"text": "something happened", "trust": "inferred"}]},
    }, project_dir=project, writer=Writer.HUMAN)


def _fut(minutes):
    import datetime
    return (datetime.datetime.now(datetime.timezone.utc)
            + datetime.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_a_verdict_after_a_revise_gets_its_own_first_look(project):
    """#803: needs-info, answered, then accepted. The acceptance must still be
    renderable after VERDICT_PANEL_SESSIONS later sender sessions, because its
    own epoch has never been surfaced."""
    recipient = _seed_bucket("/p/verdict-epoch-a")
    _sender_session(project, "S-before", _fut(-60))
    q_id = _open(project, to=recipient)

    requests.needs_info(q_id, channel="cli-tty", note="which release?",
                        project_dir=recipient)
    assert requests.stamp_verdict_surfaced(q_id, project_dir=project)

    requests.revise(q_id, channel="cli-agent", why="clarified",
                    project_dir=project)
    requests.accept(q_id, channel="cli-tty", note="ok", project_dir=recipient)

    for n in range(requests.VERDICT_PANEL_SESSIONS + 1):
        _sender_session(project, f"S-after-{n}", _fut(10 * (n + 1)))

    record = requests.sender_join(project_dir=project)[q_id]
    assert record["state"] == "accepted"
    assert not requests.verdict_panel_expired(record, project_dir=project)
    assert [r["request_id"] for r in
            requests.verdict_renderable(project_dir=project)["rows"]] == [q_id]


def test_the_new_epoch_is_owed_a_stamp_even_though_an_older_one_exists(project):
    recipient = _seed_bucket("/p/verdict-epoch-b")
    q_id = _open(project, to=recipient)
    requests.needs_info(q_id, channel="cli-tty", note="?", project_dir=recipient)
    requests.stamp_verdict_surfaced(q_id, project_dir=project)
    record = requests.sender_join(project_dir=project)[q_id]
    assert not requests.needs_verdict_surfaced_stamp(record), "epoch 0 is stamped"

    requests.revise(q_id, channel="cli-agent", why="clarified",
                    project_dir=project)
    requests.reject(q_id, channel="cli-tty", note="no", project_dir=recipient)
    record = requests.sender_join(project_dir=project)[q_id]
    assert requests.needs_verdict_surfaced_stamp(record), \
        "the rejection is a new epoch and is owed its own first look"


def test_the_same_epoch_is_still_stamped_only_once(project):
    """The write-once property that made the original shape correct must
    survive: within one epoch, a second stamp is not owed."""
    recipient = _seed_bucket("/p/verdict-epoch-c")
    q_id = _open(project, to=recipient)
    requests.accept(q_id, channel="cli-tty", note="ok", project_dir=recipient)
    requests.stamp_verdict_surfaced(q_id, project_dir=project)
    record = requests.sender_join(project_dir=project)[q_id]
    assert not requests.needs_verdict_surfaced_stamp(record)


# ---- #801: the sender learns a verdict at its next turn boundary ------------
#
# Live delivery was one-directional. A recipient learned about a new ask on its
# next prompt turn; a sender learned the verdict only at its next SessionStart,
# because `deliverable()` reads recipient_join and a verdict on an ask this
# project SENT is structurally unreachable from that path.


def test_verdict_deliverable_offers_a_verdict_on_an_ask_we_sent(project):
    recipient = _seed_bucket("/p/verdict-live-a")
    q_id = _open(project, to=recipient)
    requests.reject(q_id, channel="cli-tty", note="not this quarter",
                    project_dir=recipient)
    entry = requests.verdict_deliverable("S-alpha", project_dir=project)
    assert [r["request_id"] for r in entry["rows"]] == [q_id]
    assert entry["rows"][0]["state"] == "rejected"


def test_verdict_deliverable_is_write_once_per_session(project):
    recipient = _seed_bucket("/p/verdict-live-b")
    q_id = _open(project, to=recipient)
    requests.accept(q_id, channel="cli-tty", note="ok", project_dir=recipient)
    assert requests.verdict_deliverable("S-alpha", project_dir=project)["rows"]
    assert requests.stamp_verdict_delivered(q_id, "S-alpha", project_dir=project)
    assert requests.verdict_deliverable("S-alpha", project_dir=project)["rows"] == []
    # …and still owed to a session that never saw it.
    assert [r["request_id"] for r in
            requests.verdict_deliverable("S-beta", project_dir=project)["rows"]] == [q_id]


def test_verdict_deliverable_re_offers_after_a_revise_opens_a_new_epoch(project):
    """The #803 key, reused: needs-info delivered, answered, then rejected. The
    rejection is a new epoch and is owed its own delivery."""
    recipient = _seed_bucket("/p/verdict-live-c")
    q_id = _open(project, to=recipient)
    requests.needs_info(q_id, channel="cli-tty", note="?", project_dir=recipient)
    requests.stamp_verdict_delivered(q_id, "S-alpha", project_dir=project)
    assert requests.verdict_deliverable("S-alpha", project_dir=project)["rows"] == []
    requests.revise(q_id, channel="cli-agent", why="clarified", project_dir=project)
    requests.reject(q_id, channel="cli-tty", note="no", project_dir=recipient)
    assert [r["request_id"] for r in
            requests.verdict_deliverable("S-alpha", project_dir=project)["rows"]] == [q_id]


def test_verdict_deliverable_never_offers_an_ask_addressed_to_us(project):
    """The sender lane is the sender lane: an inbound ask, even once decided
    here, belongs to the recipient path."""
    sender = _seed_bucket("/p/verdict-live-d")
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK, why=WHY,
                                 channel="cli-agent", project_dir=sender)
    requests.accept(q_id, channel="cli-tty", note="ok", project_dir=project)
    assert requests.verdict_deliverable("S-alpha", project_dir=project)["rows"] == []


def test_verdict_deliverable_offers_nothing_while_undecided(project):
    recipient = _seed_bucket("/p/verdict-live-e")
    _open(project, to=recipient)
    assert requests.verdict_deliverable("S-alpha", project_dir=project)["rows"] == []


def test_verdict_deliverable_without_a_session_offers_nothing(project):
    recipient = _seed_bucket("/p/verdict-live-f")
    q_id = _open(project, to=recipient)
    requests.accept(q_id, channel="cli-tty", note="ok", project_dir=recipient)
    assert requests.verdict_deliverable("", project_dir=project)["rows"] == []


def test_verdict_deliverable_reports_what_the_cap_withheld(project):
    recipient = _seed_bucket("/p/verdict-live-g")
    for i in range(requests.RENDER_CAP + 2):
        q = requests.open_request(to=recipient, ask=f"ask {i}", why=WHY,
                                  channel="cli-agent", project_dir=project)
        requests.accept(q, channel="cli-tty", note="ok", project_dir=recipient)
    entry = requests.verdict_deliverable("S-alpha", project_dir=project)
    assert len(entry["rows"]) == requests.RENDER_CAP
    assert entry["overflow"] == 2


def test_the_live_stamp_does_not_suppress_the_brief_stamp(project):
    """Two surfaces, two stamps. A live nudge must not make the brief think it
    already rendered the verdict card, or the sender loses the fuller view."""
    recipient = _seed_bucket("/p/verdict-live-h")
    q_id = _open(project, to=recipient)
    requests.accept(q_id, channel="cli-tty", note="ok", project_dir=recipient)
    requests.stamp_verdict_delivered(q_id, "S-alpha", project_dir=project)
    record = requests.sender_join(project_dir=project)[q_id]
    assert requests.needs_verdict_surfaced_stamp(record), \
        "the brief still owes this verdict its card"


def test_inject_delivers_a_verdict_to_the_sender(project, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_LIVE_DELIVERY", "1")
    recipient = _seed_bucket("/p/verdict-live-i")
    q_id = _open(project, to=recipient)
    requests.reject(q_id, channel="cli-tty", note="not this quarter",
                    project_dir=recipient)
    assert _inject(project) == 0
    out = capsys.readouterr().out
    assert q_id in out and "rejected" in out, out
    # write-once: the same session is not told twice
    assert _inject(project) == 0
    assert q_id not in capsys.readouterr().out


def test_stamp_verdict_delivered_requires_a_session_id(project):
    """The session id is half the dedup key. A stamp without one would read as
    "delivered" to sessions that never saw the verdict, so it refuses rather
    than writing a row that silences everybody."""
    recipient = _seed_bucket("/p/verdict-live-j")
    q_id = _open(project, to=recipient)
    requests.accept(q_id, channel="cli-tty", note="ok", project_dir=recipient)
    with pytest.raises(requests.RequestError):
        requests.stamp_verdict_delivered(q_id, "", project_dir=project)
    # …and nothing was recorded, so the verdict is still owed.
    assert [r["request_id"] for r in
            requests.verdict_deliverable("S-alpha", project_dir=project)["rows"]] == [q_id]


def test_inject_names_the_verdict_it_withheld(project, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_LIVE_DELIVERY", "1")
    recipient = _seed_bucket("/p/verdict-live-k")
    for i in range(requests.RENDER_CAP + 2):
        q = requests.open_request(to=recipient, ask=f"ask {i}", why=WHY,
                                  channel="cli-agent", project_dir=project)
        requests.accept(q, channel="cli-tty", note="ok", project_dir=recipient)
    assert _inject(project) == 0
    out = capsys.readouterr().out
    assert "+2 more decided" in out, out


def test_cli_revise_survives_the_record_vanishing_between_its_two_reads(
        project, recipient, monkeypatch, capsys):
    """#857: revise re-reads the record it just revised and rendered it
    without the None check both sibling paths already have.

    `revise()` reads once through `_require`, the CLI reads again to render
    the card, and `requests.sent_record` answers `dict | None`. A concurrent writer
    between those two reads made the second answer None, and `_request_lines`
    calls `.get()` on its first line, so the command died with an
    AttributeError instead of saying the revision landed.

    The revision itself SUCCEEDED in that window, so the command must report
    that rather than implying it failed. `request open` and the verdict verbs
    both already do exactly this; only revise omitted it.
    """
    from daimon_briefing import cli

    assert _cli_open(project, recipient) == 0
    q_id = next(iter(requests.records(project_dir=project)))

    real_get = requests.sent_record
    reads = {"n": 0}

    def vanishes_after_the_first_read(*args, **kwargs):
        # Call 1 is revise's own _require; call 2 is the CLI's re-read.
        reads["n"] += 1
        return real_get(*args, **kwargs) if reads["n"] == 1 else None

    monkeypatch.setattr(requests, "sent_record", vanishes_after_the_first_read)

    rc = cli.main(["request", "revise", q_id, "--ask", "sharpened ask text",
                   "--by", "agent", "--project", project])

    assert reads["n"] >= 2, "the CLI must re-read, or this test proves nothing"
    assert rc == 0
    out = capsys.readouterr().out
    assert q_id in out
    assert "Traceback" not in out


# ---- #885: the recipient's owed lane ---------------------------------------
# `_deserves_attention` used a SENDER-side frozenset as the RECIPIENT's
# attention filter. The two questions diverge at exactly one state: for the
# sender `accepted` settles the ask, for the recipient it is where the work
# STARTS and `done` is the close. Both the brief panel and live delivery
# closed at acceptance, so the asks that had already cleared the human gate
# were the ones that stopped being surfaced.


def _owed_ask(project, sender_dir="/p/req-owed-sender", ask=ASK):
    """A foreign ask addressed to `project` and ACCEPTED by it — the state
    the recipient owes work in."""
    sender_slug = _seed_bucket(sender_dir)
    q_id = requests.open_request(to=store.project_slug(project), ask=ask,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender_slug)
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    return q_id


def test_owed_renderable_surfaces_an_accepted_ask(project):
    """The whole bug in one assertion: acceptance is where the recipient's
    obligation begins, so the panel must show it."""
    q_id = _owed_ask(project, sender_dir="/p/req-owed-a")
    rows = requests.owed_renderable(project_dir=project)["rows"]
    assert [r["request_id"] for r in rows] == [q_id]
    assert rows[0]["state"] == "accepted"


def test_owed_renderable_drops_it_once_done(project):
    """`done` is the recipient's close, and the only one."""
    q_id = _owed_ask(project, sender_dir="/p/req-owed-b")
    requests.done(q_id, channel="cli-tty", evidence="shipped it",
                  project_dir=project)
    assert requests.owed_renderable(project_dir=project)["rows"] == []


def test_owed_renderable_excludes_undecided_and_rejected(project):
    """The two lanes do not overlap: an undecided ask is a decision the
    human owes and belongs in the inbox panel, a rejected one is closed."""
    sender_slug = _seed_bucket("/p/req-owed-c")
    open_id = requests.open_request(to=store.project_slug(project), ask=ASK,
                                    why=WHY, channel="cli-agent",
                                    project_dir=sender_slug)
    rejected = requests.open_request(to=store.project_slug(project),
                                     ask="a second ask", why=WHY,
                                     channel="cli-agent",
                                     project_dir=sender_slug)
    requests.reject(rejected, channel="cli-tty", project_dir=project)
    owed = [r["request_id"]
            for r in requests.owed_renderable(project_dir=project)["rows"]]
    assert owed == []
    inbox = [r["request_id"]
             for r in requests.inbox_renderable(project_dir=project)["rows"]]
    assert inbox == [open_id]


def test_inbox_renderable_still_excludes_the_accepted_one(project):
    """The sender lane is untouched: widening `_SENDER_MOVABLE` would have
    let a sender-side event reopen an accepted record, which is exactly the
    assertion the wedge principle forbids."""
    _owed_ask(project, sender_dir="/p/req-owed-d")
    assert requests.inbox_renderable(project_dir=project)["rows"] == []
    assert requests._SENDER_MOVABLE == frozenset({"open", "needs-info"})


def test_owed_renderable_honours_suppress(project):
    """Suppression is the human's one lever over ambient placement, and it
    must reach this panel too — otherwise `suppress` would be the only verb
    an accepted ask ignores."""
    q_id = _owed_ask(project, sender_dir="/p/req-owed-e")
    requests.suppress(q_id, channel="cli-tty", project_dir=project)
    assert requests.owed_renderable(project_dir=project)["rows"] == []


def test_an_owed_ask_never_goes_stale(project):
    """Staleness is consumption-based decay on an ask AWAITING a decision.
    An accepted one is not waiting on anybody's attention, it is owed work,
    and work does not expire by being ignored."""
    q_id = _owed_ask(project, sender_dir="/p/req-owed-f")
    for n in range(requests.STALE_AFTER_SESSIONS + 2):
        _serialize(project, f"S-owed-stale-{n}", _iso(n))
    record = requests.recipient_join(project_dir=project)[q_id]
    assert requests.is_stale(record, project_dir=project) is False
    assert [r["request_id"] for r in
            requests.owed_renderable(project_dir=project)["rows"]] == [q_id]


def test_owed_renderable_caps_and_counts_the_remainder(project):
    """Same posture as every other panel: silently dropping an addressed ask
    is the one failure this feature cannot have."""
    sender_slug = _seed_bucket("/p/req-owed-g")
    for n in range(requests.RENDER_CAP + 2):
        q_id = requests.open_request(to=store.project_slug(project),
                                     ask=f"owed ask number {n}", why=WHY,
                                     channel="cli-agent",
                                     project_dir=sender_slug)
        requests.accept(q_id, channel="cli-tty", project_dir=project)
    entry = requests.owed_renderable(project_dir=project)
    assert len(entry["rows"]) == requests.RENDER_CAP
    assert entry["overflow"] == 2


# ---- #885: live delivery of the owed lane ----------------------------------
# The trap the predicate split alone does NOT fix. `needs_delivered_stamp`
# dedups on (request id, revision epoch, session), and accepting does not
# bump the revision — only `revise` does, and `revise` refuses a decided
# state. So an ask already delivered to a live session while `open` is
# stamped for that epoch, and re-entering the filter after acceptance is
# dropped by the stamp with no error and no log line. The owed lane gets its
# own stamp namespace, the same shape and for the same reason as
# `verdict_delivered` (#801) beside `delivered`.


def test_owed_deliverable_reaches_a_session_that_already_saw_it_open(project):
    """The regression this whole namespace exists to prevent."""
    q_id = _owed_ask(project, sender_dir="/p/req-owed-h")
    session = "S-owed-live"
    record = requests.recipient_join(project_dir=project)[q_id]
    requests.stamp_delivered(q_id, session, project_dir=project)
    record = requests.recipient_join(project_dir=project)[q_id]
    assert requests.needs_delivered_stamp(record, session) is False
    rows = requests.owed_deliverable(session, project_dir=project)["rows"]
    assert [r["request_id"] for r in rows] == [q_id]


def test_owed_deliverable_is_write_once_per_session(project):
    q_id = _owed_ask(project, sender_dir="/p/req-owed-i")
    session = "S-owed-once"
    assert requests.owed_deliverable(session, project_dir=project)["rows"]
    requests.stamp_owed_delivered(q_id, session, project_dir=project)
    assert requests.owed_deliverable(session, project_dir=project)["rows"] == []


def test_owed_deliverable_still_reaches_a_second_session(project):
    q_id = _owed_ask(project, sender_dir="/p/req-owed-j")
    requests.stamp_owed_delivered(q_id, "S-owed-first", project_dir=project)
    rows = requests.owed_deliverable("S-owed-second", project_dir=project)["rows"]
    assert [r["request_id"] for r in rows] == [q_id]


def test_owed_deliverable_without_a_session_delivers_nothing(project):
    """Same posture as `deliverable`: no session id means no dedup key, and
    re-nudging every turn forever is worse than not nudging."""
    _owed_ask(project, sender_dir="/p/req-owed-k")
    assert requests.owed_deliverable("", project_dir=project)["rows"] == []


def test_stamp_owed_delivered_requires_a_session_id(project):
    q_id = _owed_ask(project, sender_dir="/p/req-owed-l")
    with pytest.raises(requests.RequestError):
        requests.stamp_owed_delivered(q_id, "", project_dir=project)


def test_owed_delivered_is_a_registered_event(project):
    assert "owed_delivered" in requests.EVENTS


# ---- #885: live delivery of the owed lane, end to end ----------------------


def test_request_inject_delivers_an_owed_ask(project, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_LIVE_DELIVERY", "1")
    q_id = _owed_ask(project, sender_dir="/p/req-owed-inject-a")
    capsys.readouterr()
    assert _inject(project, session="S-owed-inject") == 0
    out = capsys.readouterr().out
    assert q_id in out
    assert ASK in out
    assert "daimon request done" in out


def test_request_inject_stamps_the_owed_lane_after_the_print(
        project, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_LIVE_DELIVERY", "1")
    q_id = _owed_ask(project, sender_dir="/p/req-owed-inject-b")
    capsys.readouterr()
    assert _inject(project, session="S-owed-stamp") == 0
    capsys.readouterr()
    record = requests.recipient_join(project_dir=project)[q_id]
    assert requests.needs_owed_delivered_stamp(record, "S-owed-stamp") is False
    # Write-once: a second turn in the same session says nothing.
    assert _inject(project, session="S-owed-stamp") == 0
    assert capsys.readouterr().out == ""


def test_request_inject_reaches_a_session_that_saw_the_ask_before_accept(
        project, capsys, monkeypatch):
    """The end-to-end form of the trap. The session was nudged while the ask
    was still `open`, so the `delivered` stamp for this epoch is already
    written. Accepting does not bump the revision, so a shared stamp would
    swallow the owed nudge with no error and no log line."""
    monkeypatch.setenv("DAIMON_LIVE_DELIVERY", "1")
    sender = _seed_bucket("/p/req-owed-inject-c")
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender)
    session = "S-owed-before-accept"
    assert _inject(project, session=session) == 0
    capsys.readouterr()
    # Same session, same epoch: the undecided lane is now silent.
    assert _inject(project, session=session) == 0
    assert capsys.readouterr().out == ""
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    assert _inject(project, session=session) == 0
    out = capsys.readouterr().out
    assert q_id in out, "the owed nudge was swallowed by the delivered stamp"


def test_request_inject_owed_overflow_is_counted(project, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_LIVE_DELIVERY", "1")
    sender = _seed_bucket("/p/req-owed-inject-d")
    for n in range(requests.RENDER_CAP + 1):
        q_id = requests.open_request(to=store.project_slug(project),
                                     ask=f"owed ask number {n}", why=WHY,
                                     channel="cli-agent", project_dir=sender)
        requests.accept(q_id, channel="cli-tty", project_dir=project)
    capsys.readouterr()
    assert _inject(project, session="S-owed-overflow") == 0
    assert "+1 more owed" in capsys.readouterr().out


def test_request_inject_owed_carries_the_acceptance_note(
        project, capsys, monkeypatch):
    """A verdict note is the recipient's own record of WHY it took the work
    on, so the owed nudge carries it. Without this the agent sees the ask it
    agreed to but not the terms it agreed to."""
    monkeypatch.setenv("DAIMON_LIVE_DELIVERY", "1")
    sender = _seed_bucket("/p/req-owed-inject-e")
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender)
    requests.accept(q_id, channel="cli-tty", note="only the read half",
                    project_dir=project)
    capsys.readouterr()
    assert _inject(project, session="S-owed-note") == 0
    assert "Accepted with: only the read half" in capsys.readouterr().out


# ---- #895: a verdict recorded from a THIRD bucket -------------------------
#
# A human decides from whatever directory they are standing in. Their verdict
# row lands in THAT bucket, which holds no `opened` row for the id: an orphan
# in its own fold, and before #895 reachable by neither side of the join. The
# fix widens both joins to collect rows for ids the project is party to from
# EVERY bucket, keeping the header invariant: nobody writes a foreign ledger.


def test_recipient_join_sees_a_verdict_recorded_from_a_third_bucket(project):
    sender_slug = _seed_bucket("/p/req-sender-third")
    elsewhere = _seed_bucket("/p/req-elsewhere")
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender_slug)
    requests.accept(q_id, channel="cli-tty", note="go ahead",
                    project_dir=elsewhere)
    joined = requests.recipient_join(project_dir=project)
    assert joined[q_id]["state"] == "accepted"
    assert joined[q_id]["note"] == "go ahead"
    assert joined[q_id]["from_slug"] == sender_slug
    # ...and it lands in the OWED lane #885 added, which is the point: the
    # addressee begins work on acceptance, wherever the human was standing.
    owed = requests.owed_renderable(project_dir=project)["rows"]
    assert [r["request_id"] for r in owed] == [q_id]


def test_sender_join_sees_a_verdict_recorded_from_a_third_bucket(project):
    recipient_slug = _seed_bucket("/p/req-recipient-third")
    elsewhere = _seed_bucket("/p/req-elsewhere-b")
    q_id = _open(project, to=recipient_slug)
    requests.reject(q_id, channel="cli-tty", project_dir=elsewhere)
    joined = requests.sender_join(project_dir=project)
    assert joined[q_id]["state"] == "rejected"


def test_a_third_bucket_suppression_never_reaches_the_sender(project):
    """D5 holds across the widened join: suppression is panel attention,
    and the sender must not learn its ask was muted, whichever bucket the
    human muted it from."""
    recipient_slug = _seed_bucket("/p/req-recipient-third-b")
    elsewhere = _seed_bucket("/p/req-elsewhere-c")
    q_id = _open(project, to=recipient_slug)
    requests.suppress(q_id, channel="cli-tty", project_dir=elsewhere)
    joined = requests.sender_join(project_dir=project)
    assert joined[q_id]["state"] == "open"
    assert joined[q_id]["suppressed"] is False


def test_third_bucket_rows_for_ids_this_project_is_not_party_to_stay_out(
        project):
    """Widening collects rows for ids this project SENT or was ADDRESSED; a
    stranger's verdict on a stranger's ask must not appear on either side."""
    sender_slug = _seed_bucket("/p/req-sender-third-c")
    elsewhere = _seed_bucket("/p/req-elsewhere-d")
    other_id = requests.open_request(to="-p-someone-else", ask=ASK, why=WHY,
                                     channel="cli-agent",
                                     project_dir=sender_slug)
    requests.accept(other_id, channel="cli-tty", project_dir=elsewhere)
    _orphan_verdict(elsewhere, "q-0123456789ab")
    assert requests.recipient_join(project_dir=project) == {}
    assert requests.sender_join(project_dir=project) == {}


def test_a_third_bucket_verdict_on_an_agent_channel_stays_inert(project):
    """The fold's authority re-check is the guard that matters here: a row
    appended off-path in some bucket claiming an agent channel is a verdict
    nobody can mint, and the widened join must not give it a path in."""
    sender_slug = _seed_bucket("/p/req-sender-third-d")
    elsewhere = _seed_bucket("/p/req-elsewhere-e")
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=sender_slug)
    requests.append(requests._stamp("accepted", q_id, "cli-agent"),
                    project_dir=elsewhere, writer=Writer.HUMAN)
    assert requests.recipient_join(project_dir=project)[q_id]["state"] == "open"


def test_sender_join_reads_no_other_bucket_when_nothing_was_sent_abroad(
        project, monkeypatch):
    """The widened sender scan is paid only by a project with an outgoing
    ask: a bucket with only its own answers to foreign asks stays at one
    read, the same budget the self-addressed test above pins."""
    _seed_bucket("/p/req-elsewhere-f")
    _orphan_verdict(project, "q-0123456789ab")
    real_events = requests.events
    calls = []

    def _tracking(*a, **k):
        calls.append((a, k))
        return real_events(*a, **k)

    monkeypatch.setattr(requests, "events", _tracking)
    assert requests.sender_join(project_dir=project) == {}
    assert len(calls) == 1


def test_an_agent_channel_verdict_refusal_reads_as_english(project):
    offered = _foreign_ask(project, "english")
    with pytest.raises(requests.RequestError,
                       match="an accepted verdict requires a human channel"):
        requests.accept(offered, channel="cli-agent", project_dir=project)


@pytest.mark.parametrize("verb", ["accept", "reject", "needs-info",
                                  "suppress"])
def test_cli_verdict_refusal_without_a_terminal_names_no_dead_end(
        project, recipient, verb, monkeypatch, capsys):
    """The non-interactive refusal used to send the caller to `--by agent`,
    which these verbs refuse by design. The remedy it names must be one that
    can succeed."""
    from daimon_briefing import cli
    assert _cli_open(project, recipient) == 0
    q_id = next(iter(requests.records(project_dir=project)))
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    rc = cli.main(["request", verb, q_id, "--project", project])
    assert rc == 1
    out = capsys.readouterr().out
    assert "--by agent" not in out
    assert "terminal" in out
    assert requests.get(q_id, project_dir=project)["state"] == "open"


def test_coverage_check_treats_a_non_numeric_row_order_as_uncovered(project):
    """`_covered_by_policy` compares the accepted row's own `order` against
    the grant's interval. A row whose order is not an integer (a hand-planted
    row; every writer stamps `time.time_ns()`) has no position on that axis
    and is uncovered, never an error the fold has to catch."""
    sender_slug = _seed_bucket("/p/req-non-numeric-order-sender")
    ruling_id, sha = _cover(project, sender_slug)
    policies = refutations.request_policy_history(project_dir=project)
    accepted = requests._stamp("accepted", "q-0123456789ab", "cli-agent")
    accepted["under_ruling"] = ruling_id
    accepted["policy_sha256"] = sha
    assert requests._covered_by_policy(
        accepted, sender_slug, policies, kind="work") is True
    accepted["order"] = "not a number"
    assert requests._covered_by_policy(
        accepted, sender_slug, policies, kind="work") is False


# ---- #961 slice 5: verb=open request_policy, the sender-side ruling -------
#
# The mirror direction from slice 4: a ruling in the SENDER's own bucket,
# naming the RECIPIENT its own agent may open a lowered-scrutiny `info` ask
# toward. Refutations-level validation and the two resolvers are covered in
# test_rulings.py; this section covers the write boundary (`open_request`),
# the fold gate (`_kind_of`/`_covered_by_open_policy`), the five composers,
# and the lifecycle an info-under-ruling ask then follows.


def _cover_open(sender_project, to_slug, *, kind="info", channel="cli-tty",
                ratified=True):
    """Ratify (in-process, so it activates with no separate pin call) an
    active `verb=open` ruling in `sender_project`'s OWN ledger, letting its
    own agent open an ask to `to_slug` as `kind=info`. Returns
    (ruling_id, policy_sha256)."""
    ruling_id = refutations.assert_ruling(
        subject=f"info asks to {to_slug}",
        verdict=f"agent may open info asks to {to_slug}",
        scope="cross-project requests", evidence=["issue:961"],
        channel=channel, ratified=ratified,
        request_policy={"to": to_slug, "kind": kind, "verb": "open",
                        "by": "agent"},
        project_dir=sender_project)
    sha = refutations.get(
        ruling_id, project_dir=sender_project)["request_policy"]["sha256"]
    return ruling_id, sha


def _forged_open_info_row(request_id, to_slug, ruling_id, sha, *,
                          origin_slug):
    """A founder `opened` row built directly, bypassing `open_request`
    entirely, the way `test_forged_agent_accepted_row_...` above bypasses
    `accept()` — proves the gate lives in the fold, not only in the write
    boundary. `_origin_slug` is stamped by hand the way `recipient_join`
    stamps it at scan time."""
    row = requests._stamp("opened", request_id, "cli-agent")
    row.update({"to": to_slug, "ask": ASK, "why": WHY, "kind": "info",
               "under_ruling": ruling_id, "policy_sha256": sha})
    row["_origin_slug"] = origin_slug
    return row


# ---- the write boundary -----------------------------------------------


def test_agent_open_info_covered_by_a_ruling_lands_as_info(project):
    to_slug = "p-open-recipient-a"
    ruling_id, _sha = _cover_open(project, to_slug)
    q_id = requests.open_request(
        to=to_slug, ask=ASK, why=WHY, channel="cli-agent", kind="info",
        project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["kind"] == "info"
    assert record["opened_under_ruling"] == ruling_id


def test_agent_open_info_with_no_ruling_is_refused(project):
    with pytest.raises(requests.RequestError, match="human channel"):
        requests.open_request(
            to="p-open-recipient-b", ask=ASK, why=WHY, channel="cli-agent",
            kind="info", project_dir=project)
    assert requests.records(project_dir=project) == {}


def test_agent_open_info_with_a_candidate_unratified_ruling_is_refused(
        project):
    to_slug = "p-open-recipient-c"
    _cover_open(project, to_slug, channel="cli-agent", ratified=False)
    with pytest.raises(requests.RequestError, match="human channel"):
        requests.open_request(
            to=to_slug, ask=ASK, why=WHY, channel="cli-agent", kind="info",
            project_dir=project)


def test_agent_open_info_to_the_wrong_recipient_is_refused(project):
    to_slug = "p-open-recipient-d"
    _cover_open(project, to_slug)
    with pytest.raises(requests.RequestError, match="human channel"):
        requests.open_request(
            to="p-someone-else", ask=ASK, why=WHY, channel="cli-agent",
            kind="info", project_dir=project)


def test_agent_open_info_after_the_ruling_is_overturned_is_refused(project):
    to_slug = "p-open-recipient-e"
    ruling_id, _sha = _cover_open(project, to_slug)
    refutations.retire(ruling_id, channel="cli-tty", project_dir=project)
    with pytest.raises(requests.RequestError, match="human channel"):
        requests.open_request(
            to=to_slug, ask=ASK, why=WHY, channel="cli-agent", kind="info",
            project_dir=project)


def test_to_human_plus_info_is_refused_even_with_a_covering_ruling(project):
    to_slug = "p-open-recipient-f"
    _cover_open(project, to_slug)
    with pytest.raises(requests.RequestError, match="to-human"):
        requests.open_request(
            to=to_slug, ask=ASK, why=WHY, channel="cli-agent", kind="info",
            to_human=True, project_dir=project)


def test_a_verb_accept_policy_does_not_cover_an_agent_open(project):
    """A `verb=accept` grant is the opposite direction — naming a sender
    THIS project trusts to accept, never a recipient this project's own
    agent may open toward."""
    to_slug = "p-open-recipient-g"
    refutations.assert_ruling(
        subject=f"accept asks from {to_slug}",
        verdict=f"agent may accept work asks from {to_slug}",
        scope="cross-project requests", evidence=["issue:961"],
        channel="cli-tty", ratified=True,
        request_policy={"sender": to_slug, "kind": "work", "verb": "accept",
                        "by": "agent"},
        project_dir=project)
    with pytest.raises(requests.RequestError, match="human channel"):
        requests.open_request(
            to=to_slug, ask=ASK, why=WHY, channel="cli-agent", kind="info",
            project_dir=project)


def test_resolve_covering_open_policy_with_empty_to_returns_none(project):
    """The write boundary always validates `to` non-empty before this
    resolver ever runs (`_SLUG_RE.fullmatch`), so an empty `to` reaching
    it is unreachable through `open_request` itself — a defensive guard
    for any other caller, mirrored from `_resolve_covering_ruling`'s
    identical `if not sender: return None`. Pinned directly: an active
    open policy exists for a REAL recipient, and an empty `to` still
    matches nothing."""
    to_slug = "p-open-empty-to"
    _cover_open(project, to_slug)
    assert requests._resolve_covering_open_policy("", project) is None


def test_agent_open_refuses_when_the_ratifying_machines_clock_leads_this_ones(
        project):
    """The H2-review dry run applied to `open_request`: a ruling ratified on
    a machine whose clock runs AHEAD of this one stamps its `order` into
    what is, from here, still the future — an ordinary open stamped with
    THIS machine's real, current `time.time_ns()` falls BEFORE the
    interval's own `active_from` and must be refused here."""
    to_slug = "p-open-skew"
    future_ns = time.time_ns() + 3600 * 10 ** 9
    with clock.use(clock.StepClock(future_ns)):
        _cover_open(project, to_slug)
    with pytest.raises(requests.RequestError) as exc_info:
        requests.open_request(
            to=to_slug, ask=ASK, why=WHY, channel="cli-agent", kind="info",
            project_dir=project)
    assert "clock skew" in str(exc_info.value)
    assert requests.records(project_dir=project) == {}


# ---- the fold gate and composer parity ---------------------------------


def test_fold_with_no_open_policies_leaves_an_agent_opened_info_row_as_work():
    """The slice-1-defect-class negative control: `fold(rows)` with no
    `open_policies` at all leaves every agent-opened `kind="info"` row
    reading as `work` — the same posture the default already held before
    this slice."""
    row = _forged_open_info_row(
        "q-0000000000f1", "p-x", "r-fakefakefake", "f" * 64,
        origin_slug="p-x")
    record = fold_rows([row])["q-0000000000f1"]
    assert record["kind"] == "work"
    assert record["opened_under_ruling"] == ""


def test_an_absent_origin_ledger_folds_to_work_on_the_recipient_side(project):
    """The direct negative control for the cross-bucket read: an origin
    bucket that has never written a ruling ledger at all must never fail
    open toward `info` — `request_policy_history` reads an absent ledger as
    the empty set, and `_kind_of` falls through to `DEFAULT_KIND`. Built
    directly against `recipient_join`, bypassing `open_request` (which
    would itself refuse this — the write boundary and the fold gate are
    two separate checks, and this pins the fold one)."""
    origin_slug = _seed_bucket("/p/open-absent-ledger-origin")
    row = requests._stamp("opened", "q-0000000000f2", "cli-agent")
    row.update({"to": store.project_slug(project), "ask": ASK, "why": WHY,
               "kind": "info", "under_ruling": "r-doesnotexist0",
               "policy_sha256": "f" * 64})
    row["_origin_slug"] = origin_slug
    path = config.checkpoint_dir() / origin_slug / "requests.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")
    record = requests.recipient_join(project_dir=project)["q-0000000000f2"]
    assert record["kind"] == "work"


def test_a_forged_row_with_the_right_ruling_id_but_a_wrong_sha_is_inert_for_open(
        project):
    to_slug = "p-open-wrong-sha"
    ruling_id, _sha = _cover_open(project, to_slug)
    row = _forged_open_info_row(
        "q-0000000000f3", to_slug, ruling_id, "f" * 64, origin_slug=(
            store.project_slug(project)))
    policies = refutations.request_policy_history(project_dir=project)
    record = fold_rows([row], open_policies={
        store.project_slug(project): policies})["q-0000000000f3"]
    assert record["kind"] == "work"


def test_sender_and_recipient_reads_agree_on_kind_for_the_same_row(project):
    """The two-composer parity test the design names as the one that catches
    a cross-bucket gap: build one record via the real `open_request`, read
    it via `records()`/`sender_join()` (local) and via `recipient_join()`
    (cross-bucket, from the recipient's own process), and assert identical
    `kind`/`opened_under_ruling`."""
    to_slug = _seed_bucket("/p/open-parity-recipient")
    _cover_open(project, to_slug)
    q_id = requests.open_request(
        to=to_slug, ask=ASK, why=WHY, channel="cli-agent", kind="info",
        project_dir=project)
    local = requests.records(project_dir=project)[q_id]
    sender = requests.sender_join(project_dir=project)[q_id]
    listed = {r["request_id"]: r
             for r in requests.listing(project_dir=project)}[q_id]
    inbox = requests.recipient_join(project_dir=to_slug)[q_id]
    for record in (local, sender, listed, inbox):
        assert record["kind"] == "info"
        assert record["opened_under_ruling"] == local["opened_under_ruling"]
        assert record["opened_under_ruling"]


def test_a_ruling_in_a_different_bucket_never_covers_an_open(project):
    """Only the origin bucket's OWN ruling ledger can classify its agent's
    open; a ruling ratified in any OTHER bucket is inert."""
    to_slug = "p-open-cross-bucket"
    _cover_open("/p/open-a-stranger-bucket", to_slug)
    with pytest.raises(requests.RequestError, match="human channel"):
        requests.open_request(
            to=to_slug, ask=ASK, why=WHY, channel="cli-agent", kind="info",
            project_dir=project)


def test_foreign_request_counts_includes_a_ruling_covered_info_open(project):
    """A ruling-covered info open still waits on the recipient's person (or
    on a receiver ruling for its agent), so the foreign count carries it."""
    to_slug = store.project_slug(project)
    sender_dir = "/p/open-foreign-count-sender"
    _seed_bucket(sender_dir)
    _cover_open(sender_dir, to_slug)
    requests.open_request(
        to=to_slug, ask=ASK, why=WHY, channel="cli-agent", kind="info",
        project_dir=sender_dir)
    counts = pending._foreign_request_counts(None)
    assert counts.get(to_slug, 0) == 1


# ---- lifecycle: survives overturn, decide-exclusion, accept/done/reject --


def test_a_past_info_open_survives_an_overturn_of_its_authorizing_ruling(
        project):
    to_slug = "p-open-survives-overturn"
    ruling_id, sha = _cover_open(project, to_slug)
    q_id = requests.open_request(
        to=to_slug, ask=ASK, why=WHY, channel="cli-agent", kind="info",
        project_dir=project)
    refutations.retire(ruling_id, channel="cli-tty", project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["kind"] == "info"
    assert record["opened_under_ruling"] == ruling_id
    # A NEW open after the overturn is refused at the write boundary — the
    # SAME check `test_agent_open_info_after_the_ruling_is_overturned_is_
    # refused` above already pins directly; not repeated here.
    #
    # A forged row citing the now-overturned ruling at a CURRENT order must
    # fold to `work` — the interval that grant held is now closed, and the
    # fold's own re-check (never `active_request_policies`) is order-aware.
    forged = _forged_open_info_row(
        "q-0000000000f4", to_slug, ruling_id, sha,
        origin_slug=store.project_slug(project))
    policies = refutations.request_policy_history(project_dir=project)
    forged_record = fold_rows(
        [forged], open_policies={store.project_slug(project): policies})
    assert forged_record["q-0000000000f4"]["kind"] == "work"


def test_info_under_ruling_waits_in_the_recipients_decide_queue(
        project):
    to_slug = store.project_slug(project)
    sender_dir = "/p/open-decide-exclude-sender"
    _seed_bucket(sender_dir)
    _cover_open(sender_dir, to_slug)
    requests.open_request(
        to=to_slug, ask=ASK, why=WHY, channel="cli-agent", kind="info",
        project_dir=sender_dir)
    rows = pending.queue(project_dir=project)["rows"]
    assert [r["kind"] for r in rows] == ["request"]


def test_info_under_ruling_may_be_agent_accepted_and_agent_done(project):
    # The sender's `verb=open` ruling lowers the ask to `info`; the
    # recipient's agent still needs its OWN project's `verb=accept` ruling
    # to answer it.
    to_slug = "p-open-lifecycle-a"
    _cover_open(project, to_slug)
    _cover(to_slug, store.project_slug(project), kind="info")
    q_id = requests.open_request(
        to=to_slug, ask=ASK, why=WHY, channel="cli-agent", kind="info",
        project_dir=project)
    requests.accept(q_id, channel="cli-agent", project_dir=to_slug)
    # `records()`/`get()` fold only LOCAL rows (the sender's own outbox);
    # the recipient's own verdict on a foreign ask is read through the
    # cross-bucket join.
    record = requests.recipient_join(project_dir=to_slug)[q_id]
    assert record["state"] == "accepted"
    requests.done(q_id, channel="cli-agent", evidence="shipped",
                 project_dir=to_slug)
    record = requests.recipient_join(project_dir=to_slug)[q_id]
    assert record["state"] == "done"


def test_info_under_ruling_recipient_human_may_still_reject(project):
    to_slug = "p-open-lifecycle-b"
    _cover_open(project, to_slug)
    q_id = requests.open_request(
        to=to_slug, ask=ASK, why=WHY, channel="cli-agent", kind="info",
        project_dir=project)
    requests.reject(q_id, channel="cli-tty", note="not now",
                    project_dir=to_slug)
    record = requests.recipient_join(project_dir=to_slug)[q_id]
    assert record["state"] == "rejected"


# ---- render: never identical to a human-opened info ------------------


def test_request_list_and_inbox_render_the_ruling_under_a_covered_open(
        project):
    from daimon_briefing.cli import request as cli_request

    to_slug = _seed_bucket("/p/open-render-recipient")
    ruling_id, _sha = _cover_open(project, to_slug)
    q_id = requests.open_request(
        to=to_slug, ask=ASK, why=WHY, channel="cli-agent", kind="info",
        project_dir=project)
    sender_record = requests.get(q_id, project_dir=project)
    inbox_record = requests.recipient_join(project_dir=to_slug)[q_id]
    sender_lines = cli_request._request_lines(sender_record,
                                              project_dir=project)
    inbox_lines = cli_request._inbox_lines(inbox_record, project_dir=to_slug)
    assert any(ruling_id in line and "opened by agent under" in line
              for line in sender_lines)
    assert any(ruling_id in line and "opened by agent under" in line
              for line in inbox_lines)


def test_a_human_opened_info_never_renders_the_opened_under_ruling_marker(
        project):
    from daimon_briefing.cli import request as cli_request

    q_id = requests.open_request(
        to=RECIPIENT, ask=ASK, why=WHY, channel="cli-tty", kind="info",
        project_dir=project)
    record = requests.get(q_id, project_dir=project)
    assert record["opened_under_ruling"] == ""
    lines = cli_request._request_lines(record, project_dir=project)
    assert not any("opened by agent under" in line for line in lines)


def test_open_coverage_check_treats_a_non_numeric_row_order_as_uncovered(
        project):
    """`_covered_by_open_policy` compares the row's own `order` against the
    grant's interval, the same as `_covered_by_policy` does for accept. A
    row whose order is not an integer has no position on that axis and is
    uncovered, never an error the fold has to catch."""
    to_slug = "p-open-non-numeric-order"
    ruling_id, sha = _cover_open(project, to_slug)
    policies = refutations.request_policy_history(project_dir=project)
    row = _forged_open_info_row(
        "q-0000000000f5", to_slug, ruling_id, sha,
        origin_slug=store.project_slug(project))
    assert requests._covered_by_open_policy(row, policies) is True
    row["order"] = "not a number"
    assert requests._covered_by_open_policy(row, policies) is False


# ---- #1117: reply, a recipient's progress note on an accepted request -------

REPLY_NOTE = "schema merged, the client regen is next"
FAR = 9 * 10**18  # a ts years past any real row, so a wrong bump shows


def _reply_row(q_id, channel="cli-tty", note=REPLY_NOTE, now_ns=FAR, **extra):
    row = requests._stamp("replied", q_id, channel, now_ns=now_ns)
    row["note"] = note
    row.update(extra)
    return row


def _in_state(project, state):
    """A sent ask the recipient moved to `state` (rows in ITS bucket)."""
    rdir = f"/p/reply-in-{state}"
    # ASK varies by state: two asks opened in one second must not share an id.
    q_id = _open(project, to=_seed_bucket(rdir), ask=f"{ASK} [{state}]")
    if state == "needs-info":
        requests.needs_info(q_id, channel="cli-tty", note="which?",
                            project_dir=rdir)
    elif state == "accepted":
        requests.accept(q_id, channel="cli-tty", project_dir=rdir)
    elif state == "rejected":
        requests.reject(q_id, channel="cli-tty", note="no", project_dir=rdir)
    elif state == "done":
        requests.done(q_id, channel="cli-tty", evidence="shipped",
                      project_dir=rdir)
    return q_id, rdir


def _joined(rdir, q_id):
    return requests.recipient_join(project_dir=rdir)[q_id]


def test_a_replied_row_lands_on_an_accepted_record(project):
    q_id, rdir = _in_state(project, "accepted")
    before = _joined(rdir, q_id)
    requests.append(_reply_row(q_id, "cli-agent", evidence="PR 12",
                               revision=0), project_dir=rdir, writer=Writer.HUMAN)
    requests.append(_reply_row(q_id, now_ns=FAR + 1), project_dir=rdir, writer=Writer.HUMAN)
    after = _joined(rdir, q_id)
    first, second = after["replies"]
    assert first["note"] == REPLY_NOTE and first["evidence"] == "PR 12"
    assert first["authority"] == "agent" and first["channel"] == "cli-agent"
    assert first["revision"] == 0 and first["event_id"]
    assert "evidence" not in second  # scar 0042: absent, never ""
    assert after["state"] == "accepted"
    assert after["history_count"] == before["history_count"] + 2
    assert after["updated_at"] != before["updated_at"]
    assert after["note"] == before["note"]  # a reply moves nothing else
    assert after["suppressed"] is before["suppressed"]


@pytest.mark.parametrize("state", ["open", "needs-info", "rejected", "done"])
def test_a_replied_row_is_dropped_unless_the_record_is_accepted(project, state):
    q_id, rdir = _in_state(project, state)
    before = _joined(rdir, q_id)
    assert before["state"] == state
    requests.append(_reply_row(q_id), project_dir=rdir, writer=Writer.HUMAN)
    after = _joined(rdir, q_id)
    assert after["replies"] == []
    assert after["updated_at"] == before["updated_at"]
    assert after["history_count"] == before["history_count"]


@pytest.mark.parametrize("flaw", ["empty", "mechanical", "unknown"])
def test_a_malformed_replied_row_is_dropped(project, flaw):
    q_id, rdir = _in_state(project, "accepted")
    before = _joined(rdir, q_id)
    if flaw == "mechanical":
        row = _reply_row(q_id, "mechanical")
    else:
        row = _reply_row(q_id, note="" if flaw == "empty" else REPLY_NOTE)
        if flaw == "unknown":
            row["channel"] = "bogus"
    requests.append(row, project_dir=rdir, writer=Writer.HUMAN)
    after = _joined(rdir, q_id)
    assert after["replies"] == []
    assert (after["updated_at"], after["history_count"]) == (
        before["updated_at"], before["history_count"])


@pytest.mark.parametrize("bad", [None, True])
def test_a_reply_without_a_usable_revision_lands_on_the_current_epoch(
        project, bad):
    rdir = "/p/reply-epoch"
    q_id = _open(project, to=_seed_bucket(rdir))
    requests.needs_info(q_id, channel="cli-tty", note="?", project_dir=rdir)
    requests.revise(q_id, channel="cli-agent", why="clarified",
                    project_dir=project)
    requests.accept(q_id, channel="cli-tty", project_dir=rdir)
    row = _reply_row(q_id)
    if bad is not None:
        row["revision"] = bad
    requests.append(row, project_dir=rdir, writer=Writer.HUMAN)
    assert _joined(rdir, q_id)["replies"][0]["revision"] == 1


def test_replied_ranks_above_accepted_and_folds_after_a_same_order_accept():
    assert (requests._EVENT_RANK["replied"] > requests._EVENT_RANK["rejected"]
            and requests._EVENT_RANK["replied"]
            > requests._EVENT_RANK["accepted"])
    q_id, base = "q-0000000000a1", 5 * 10**18
    opened = requests._stamp("opened", q_id, "cli-agent", now_ns=base)
    opened.update(to=RECIPIENT, ask=ASK, why=WHY)
    accepted = requests._stamp("accepted", q_id, "cli-tty", now_ns=base + 1,
                               event_id="f" * 32)
    accepted["_origin_slug"] = RECIPIENT  # #1346: the recipient's own bucket
    replied = _reply_row(q_id, now_ns=base + 1, event_id="0" * 32)
    # Scar 0064: reply listed and id-sorted first; also passes unranked (99),
    # so the pin above holds the contract.
    record = fold_rows([opened, replied, accepted])[q_id]
    assert record["state"] == "accepted" and len(record["replies"]) == 1


def test_replies_survive_a_later_done(project):
    q_id, rdir = _in_state(project, "accepted")
    requests.append(_reply_row(q_id, now_ns=time.time_ns()), project_dir=rdir, writer=Writer.HUMAN)
    requests.done(q_id, channel="cli-agent", evidence="shipped in abc123",
                  project_dir=rdir)
    record = _joined(rdir, q_id)
    assert record["state"] == "done" and len(record["replies"]) == 1


def test_forget_redacts_reply_text_in_the_recipient_bucket(project):
    q_id, rdir = _in_state(project, "accepted")
    requests.append(_reply_row(q_id), project_dir=rdir, writer=Writer.HUMAN)
    path = requests._path(rdir)
    assert REPLY_NOTE in path.read_text(encoding="utf-8")
    requests.forget_content_key(normalize.content_key(REPLY_NOTE),
                                project_dir=rdir)
    assert REPLY_NOTE not in path.read_text(encoding="utf-8")


def test_a_reply_forged_in_the_senders_own_bucket_is_dropped(project):
    """Both joins read the sender's bucket too: it could forge a reply."""
    q_id, rdir = _in_state(project, "accepted")
    requests.append(_reply_row(q_id, "cli-agent", note="forged"),
                    project_dir=project, writer=Writer.HUMAN)
    assert requests.sender_join(project_dir=project)[q_id]["replies"] == []
    assert _joined(rdir, q_id)["replies"] == []
    requests.append(_reply_row(q_id, "cli-agent", note="genuine",
                               now_ns=FAR + 1), project_dir=rdir, writer=Writer.HUMAN)
    assert [r["note"] for r in requests.sender_join(
        project_dir=project)[q_id]["replies"]] == ["genuine"]
    assert [r["note"] for r in _joined(rdir, q_id)["replies"]] == ["genuine"]


def test_a_self_addressed_ask_may_be_replied_to_from_its_own_bucket(project):
    q_id = requests.open_request(to=store.project_slug(project), ask=ASK,
                                 why=WHY, channel="cli-agent",
                                 project_dir=project)
    requests.accept(q_id, channel="cli-tty", project_dir=project)
    requests.append(_reply_row(q_id), project_dir=project, writer=Writer.HUMAN)
    # Passes before the guard too: it pins the self-addressed exception.
    assert [r["note"] for r in requests.sender_join(
        project_dir=project)[q_id]["replies"]] == [REPLY_NOTE]


def _replied_rows(rdir):
    return [r for r in requests.events(project_dir=rdir)
            if r["event"] == "replied"]


def test_reply_lands_with_the_epoch_it_answers(project):
    rdir = "/p/reply-lib-epoch"
    q_id = _open(project, to=_seed_bucket(rdir))
    requests.needs_info(q_id, channel="cli-tty", note="?", project_dir=rdir)
    requests.revise(q_id, channel="cli-agent", why="clarified",
                    project_dir=project)
    requests.accept(q_id, channel="cli-tty", project_dir=rdir)
    requests.reply(q_id, "line one\nline two", "PR 12", channel="cli-tty",
                   project_dir=rdir)
    requests.reply(q_id, "progress token=abcdefghijkl", channel="cli-agent",
                   project_dir=rdir)
    first, second = _joined(rdir, q_id)["replies"]
    assert first["note"] == "line one line two"  # one line for the panel
    assert first["evidence"] == "PR 12" and first["revision"] == 1
    assert first["authority"] == "human" and second["authority"] == "agent"
    assert "evidence" not in _replied_rows(rdir)[1]
    assert "abcdefghijkl" not in requests._path(rdir).read_text(
        encoding="utf-8")


@pytest.mark.parametrize("state,verb", [
    ("open", "accept"), ("needs-info", "needs-info"),
    ("rejected", "rejected"), ("done", "done")])
def test_reply_refuses_every_state_but_accepted_and_names_the_verb(
        project, state, verb):
    q_id, rdir = _in_state(project, state)
    with pytest.raises(requests.RequestError) as exc_info:
        requests.reply(q_id, REPLY_NOTE, channel="cli-agent",
                       project_dir=rdir)
    assert f"is {state}" in str(exc_info.value) and verb in str(exc_info.value)
    assert _replied_rows(rdir) == []


def test_reply_refusals_write_nothing(project, monkeypatch):
    q_id, rdir = _in_state(project, "accepted")
    other = "/p/reply-lib-stranger"
    _seed_bucket(other)
    bad = [
        (q_id, "   ", rdir, requests.RequestError, "note is required"),
        (q_id, "x" * (requests.MAX_TEXT_CHARS + 1), rdir,
         requests.RequestTooLong, "too long"),
        ("q-0123456789ab", "ok", rdir, requests.RequestError, "unknown request"),
        ("nonsense", "ok", rdir, requests.RequestError, "invalid request id"),
        (q_id, "ok", other, requests.RequestError, "unknown request"),
    ]
    for rid, note, where, exc, match in bad:
        with pytest.raises(exc, match=match):
            requests.reply(rid, note, channel="cli-agent", project_dir=where)
    assert _replied_rows(rdir) == []
    monkeypatch.setattr(requests, "append", lambda *a, **k: _storage.SKIPPED)
    with pytest.raises(requests.RequestError, match="reply not written"):
        requests.reply(q_id, "ok", channel="cli-agent", project_dir=rdir)



def _cli_reply(rdir, q_id, *argv):
    from daimon_briefing import cli
    return cli.main(["request", "reply", q_id, "--project", rdir, *argv])


def test_cli_reply_records_agent_and_human_replies(project, monkeypatch,
                                                   capsys):
    from daimon_briefing import cli
    q_id, rdir = _in_state(project, "accepted")
    capsys.readouterr()
    assert _cli_reply(rdir, q_id, "--note", REPLY_NOTE, "--evidence", "PR 12",
                      "--by", "agent") == 0
    assert q_id in capsys.readouterr().out
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    assert _cli_reply(rdir, q_id, "--note", "from a person") == 0
    agent, human = _joined(rdir, q_id)["replies"]
    assert (agent["authority"], agent["evidence"]) == ("agent", "PR 12")
    assert (human["authority"], human["channel"]) == ("human", "cli-tty")


def test_cli_reply_refuses_wrong_state_empty_unknown_and_over_cap(
        project, capsys):
    q_id, rdir = _in_state(project, "accepted")
    open_id, open_dir = _in_state(project, "open")
    capsys.readouterr()
    for where, rid, note, text in (
            (open_dir, open_id, "ok", "is open"),
            (rdir, q_id, "", "note is required"),
            (open_dir, open_id, "ok", "is open"),
            (rdir, q_id, "", "note is required"),
            (rdir, "q-0123456789ab", "x", "unknown request"),
            (rdir, q_id, "x" * 2001, "note is too long")):
        assert _cli_reply(where, rid, "--note", note, "--by", "agent") == 1
        out = capsys.readouterr().out
        assert "request reply refused" in out and text in out
    assert _joined(rdir, q_id)["replies"] == []


def test_reply_line_labels_caps_counts_and_marks_stale(project, monkeypatch):
    monkeypatch.setitem(authority.table("requests"), "relay", "agent")
    q_id, rdir = _in_state(project, "accepted")

    def line():
        return requests.latest_reply_line(
            requests.sender_join(project_dir=project)[q_id])

    assert line() == ""
    requests.reply(q_id, REPLY_NOTE, channel="cli-tty", project_dir=rdir)
    assert line() == f"Reply: {REPLY_NOTE}"
    requests.reply(q_id, REPLY_NOTE, channel="cli-agent", project_dir=rdir)
    assert line() == f"Reply (agent, unverified): {REPLY_NOTE} (+1 earlier)"
    # Keyed on authority, not the channel string.
    requests.reply(q_id, "y" * 400, channel="relay", project_dir=rdir)
    assert line() == ("Reply (agent, unverified): " + "y" * 160
                      + "\u2026 (+2 earlier)")
    # Same-instant replies: the larger event id wins, whatever the file order.
    for tag in ("b", "a"):
        requests.append(_reply_row(q_id, note=f"note {tag}", now_ns=FAR,
                                   event_id=tag * 32, revision=0),
                        project_dir=rdir, writer=Writer.HUMAN)
    assert line() == "Reply: note b (+4 earlier)"
    # A sharpened ask makes the old reply stale.
    requests.needs_info(q_id, channel="cli-tty", note="which?",
                        project_dir=rdir)
    requests.revise(q_id, channel="cli-agent", why="clarified",
                    project_dir=project)
    requests.accept(q_id, channel="cli-tty", project_dir=rdir)
    assert line().endswith("(on revision 0) (+4 earlier)")
    from daimon_briefing.cli import request as cli_request
    record = requests.sender_join(project_dir=project)[q_id]
    assert f"  {line()}" in cli_request._verdict_inject_lines(record)


def _expire_the_panel(project, tag):
    """Enough later sender sessions for the epoch stamp to expire."""
    _sender_session(project, f"S-{tag}-before", _fut(-60))
    for n in range(requests.VERDICT_PANEL_SESSIONS + 1):
        _sender_session(project, f"S-{tag}-after-{n}", _fut(10 * (n + 1)))


def test_a_late_reply_re_enters_the_panel_after_expiry_and_is_stamped_once(
        project):
    q_id, rdir = _in_state(project, "accepted")
    requests.stamp_verdict_surfaced(q_id, project_dir=project)
    assert "reply_event_id" not in requests.events(project_dir=project)[-1]
    _expire_the_panel(project, "late-a")
    record = requests.sender_join(project_dir=project)[q_id]
    assert requests.verdict_panel_expired(record, project_dir=project)
    assert requests.verdict_renderable(project_dir=project)["rows"] == []

    requests.reply(q_id, REPLY_NOTE, channel="cli-tty", project_dir=rdir)
    rows = requests.verdict_renderable(project_dir=project)["rows"]
    assert [r["request_id"] for r in rows] == [q_id]
    reply_id = requests.unseen_reply_id(rows[0])
    assert reply_id == rows[0]["replies"][-1]["event_id"]
    requests.stamp_verdict_surfaced(q_id, project_dir=project,
                                    reply_event_id=reply_id)
    assert requests.verdict_renderable(project_dir=project)["rows"] == []


def test_the_fold_with_reply_stamps_stays_json_serializable(project):
    q_id, rdir = _in_state(project, "accepted")
    requests.reply(q_id, REPLY_NOTE, channel="cli-tty", project_dir=rdir)
    reply_id = requests.unseen_reply_id(
        requests.sender_join(project_dir=project)[q_id])
    requests.stamp_verdict_surfaced(q_id, project_dir=project,
                                    reply_event_id=reply_id)
    requests.stamp_verdict_delivered(q_id, "S-alpha", project_dir=project,
                                     reply_event_id=reply_id)
    dumped = json.loads(json.dumps(requests.listing(project_dir=project)))
    assert reply_id in dumped[0]["replies_surfaced"]
    assert reply_id in dumped[0]["replies_delivered"]["S-alpha"]


def test_inject_delivers_a_late_reply_once_per_session(
        project, capsys, monkeypatch):
    monkeypatch.setenv("DAIMON_LIVE_DELIVERY", "1")
    q_id, rdir = _in_state(project, "accepted")
    capsys.readouterr()
    assert _inject(project) == 0
    assert q_id in capsys.readouterr().out
    requests.reply(q_id, "halfway, schema merged", channel="cli-agent",
                   project_dir=rdir)
    assert _inject(project) == 0
    assert ("Reply (agent, unverified): halfway, schema merged"
            in capsys.readouterr().out)
    assert _inject(project) == 0
    assert capsys.readouterr().out == ""


def test_inbox_shows_the_recipients_own_replies(project):
    from daimon_briefing.cli import request as cli_request
    q_id, rdir = _in_state(project, "accepted")
    assert not any("Repl" in ln for ln in cli_request._inbox_lines(
        _joined(rdir, q_id), project_dir=rdir))
    requests.reply(q_id, "first", channel="cli-agent", project_dir=rdir)
    requests.reply(q_id, REPLY_NOTE, "PR 12", channel="cli-agent",
                   project_dir=rdir)
    lines = cli_request._inbox_lines(_joined(rdir, q_id), project_dir=rdir)
    assert f"  Replies: 2, latest: {REPLY_NOTE}" in lines
    assert "  Reply evidence: PR 12" in lines


# ---- #1299: a sender verb decides on the record the readers render --------


def _ledger_bytes(project_dir):
    return requests._path(project_dir).read_bytes()


@pytest.mark.parametrize("state,verdict", [
    ("accepted", lambda q, r: requests.accept(
        q, channel="cli-tty", project_dir=r)),
    ("rejected", lambda q, r: requests.reject(
        q, channel="cli-tty", note="no", project_dir=r)),
])
def test_revise_refuses_a_request_the_recipient_settled_and_writes_nothing(
        project, state, verdict):
    rdir = f"/p/revise-settled-{state}"
    q_id = _open(project, to=_seed_bucket(rdir))
    verdict(q_id, rdir)
    before = _ledger_bytes(project)
    with pytest.raises(requests.RequestError, match="--supersedes"):
        requests.revise(q_id, channel="cli-agent", evidence="new text",
                        project_dir=project)
    assert _ledger_bytes(project) == before
    assert requests.listing(project_dir=project)[0]["state"] == state


def test_revise_of_a_recipients_needs_info_is_allowed_and_capped_on_the_join(
        project):
    rdir = "/p/revise-needs-info"
    q_id = _open(project, to=_seed_bucket(rdir))
    requests.needs_info(q_id, channel="cli-tty", note="which?",
                        project_dir=rdir)
    for n in range(requests.MAX_REVISIONS):
        requests.revise(q_id, channel="cli-agent", ask=f"ask {n}",
                        project_dir=project)
    before = _ledger_bytes(project)
    with pytest.raises(requests.RequestError, match="revisions"):
        requests.revise(q_id, channel="cli-agent", ask="one more",
                        project_dir=project)
    assert _ledger_bytes(project) == before


def test_cli_revise_prints_the_joined_record_not_the_local_fold(
        project, capsys, monkeypatch):
    """The echo is a second read; a verdict the recipient lands between the
    write and the echo must show in it, as `request list` would."""
    from daimon_briefing import cli
    rdir = "/p/revise-cli-echo"
    q_id = _open(project, to=_seed_bucket(rdir))
    requests.needs_info(q_id, channel="cli-tty", note="which?",
                        project_dir=rdir)
    real = requests.revise

    def revise_then_accept(*args, **kwargs):
        real(*args, **kwargs)
        requests.accept(q_id, channel="cli-tty", project_dir=rdir)

    monkeypatch.setattr(requests, "revise", revise_then_accept)
    capsys.readouterr()
    assert cli.main(["request", "revise", q_id, "--ask", "for 0.32.0",
                     "--by", "agent", "--project", project]) == 0
    out = capsys.readouterr().out
    assert q_id in out and "accepted" in out


def test_cli_revise_of_a_settled_request_is_refused_with_the_joined_state(
        project, capsys):
    from daimon_briefing import cli
    rdir = "/p/revise-cli-settled"
    q_id = _open(project, to=_seed_bucket(rdir))
    requests.accept(q_id, channel="cli-tty", project_dir=rdir)
    before = _ledger_bytes(project)
    capsys.readouterr()
    assert cli.main(["request", "revise", q_id, "--evidence", "new text",
                     "--by", "agent", "--project", project]) == 1
    out = capsys.readouterr().out
    assert "accepted" in out and "--supersedes" in out
    assert _ledger_bytes(project) == before


def test_reply_from_the_sender_side_says_it_is_a_recipient_verb(project):
    rdir = "/p/reply-from-sender"
    q_id = _open(project, to=_seed_bucket(rdir))
    requests.accept(q_id, channel="cli-tty", project_dir=rdir)
    before = _ledger_bytes(project)
    with pytest.raises(requests.RequestError, match="recipient") as err:
        requests.reply(q_id, "hello", channel="cli-agent",
                       project_dir=project)
    assert "unknown request" not in str(err.value)
    assert _ledger_bytes(project) == before
