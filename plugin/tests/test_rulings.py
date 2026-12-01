"""#693: pinned rulings — positive-polarity records on the refutation ledger.

Polarity lives in the FOUNDING EVENT NAME (`ruled` vs `asserted`), never in a
caller-supplied field: an older reader's `events()` drops unknown event names
and its fold treats the orphan lifecycle rows as inert, so an old install
never renders a ruling as a refutation. The lifecycle is deliberately
polarity-asymmetric: for a refutation, demotion fails toward LESS constraint;
for a ruling the identical mechanic would remove a standing human constraint
at agent initiative, so agents get proposal events and only human channels
change what renders.
"""
import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest

import time as _time

from daimon_briefing import (clock, config, redact, refutation_guard, refutations, store,
                           surfaces)
from daimon_briefing.surfaces import Writer


PROJECT = "/p/rulings"


def _rule(*, channel="cli-agent", ratified=False, **overrides):
    values = {
        "subject": "public posts",
        "verdict": "internal numbers never appear in public posts",
        "scope": "publishing",
        "evidence": ["issue:693"],
        "channel": channel,
        "ratified": ratified,
        "project_dir": PROJECT,
    }
    values.update(overrides)
    return refutations.assert_ruling(**values)


def _refute(**overrides):
    values = {
        "subject": "single-pass migration",
        "verdict": "it deadlocked under concurrent writes",
        "scope": "migrations",
        "evidence": ["measurement:deadlock"],
        "channel": "cli-agent",
        "project_dir": PROJECT,
    }
    values.update(overrides)
    return refutations.assert_refutation(**values)


def test_ruled_founds_a_candidate_with_ruling_polarity(tmp_checkpoint_dir):
    ruling_id = _rule()
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "candidate"
    assert record["polarity"] == "ruling"


def test_refutations_fold_with_refutation_polarity(tmp_checkpoint_dir):
    ref_id = _refute()
    record = refutations.get(ref_id, project_dir=PROJECT)
    assert record["polarity"] == "refutation"


def test_human_founding_with_ratify_activates_and_stamps_activated_at(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "active"
    assert record["activated_at"]


def test_an_old_reader_drops_ruled_rows_and_their_lifecycle_is_inert(
        tmp_checkpoint_dir, monkeypatch):
    # An old install's EVENTS has no `ruled`: the founding row is dropped at
    # admission and the later human ratify becomes an orphan the fold skips.
    ruling_id = _rule()
    refutations.ratify(ruling_id, channel="cli-tty", project_dir=PROJECT)
    old_events = frozenset(e for e in refutations.EVENTS if e not in (
        "ruled", "revision-proposed"))
    monkeypatch.setattr(refutations, "EVENTS", old_events)
    assert refutations.get(ruling_id, project_dir=PROJECT) is None


def test_human_ratify_activates_a_ruling(tmp_checkpoint_dir):
    ruling_id = _rule()
    refutations.ratify(ruling_id, channel="cli-tty", project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "active"
    assert record["activated_at"]


def test_mechanical_activated_is_inert_on_a_ruling(tmp_checkpoint_dir):
    ruling_id = _rule()
    row = refutations._stamp("activated", ruling_id, "mechanical")
    assert refutations.append(row, project_dir=PROJECT, writer=Writer.HUMAN)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "candidate"


def test_agent_revised_row_is_inert_on_an_active_ruling(tmp_checkpoint_dir):
    # Fold-enforced, not CLI convention: a hand-appended agent-authority
    # `revised` row must not demote or rewrite an active ruling.
    ruling_id = _rule(channel="cli-tty", ratified=True)
    row = refutations._stamp("revised", ruling_id, "cli-agent")
    row["verdict"] = "the opposite of the standing rule"
    assert refutations.append(row, project_dir=PROJECT, writer=Writer.HUMAN)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "active"
    assert record["verdict"] == "internal numbers never appear in public posts"


def test_a_retired_ruling_cannot_be_resurrected_by_ratified_revise(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.retire(ruling_id, channel="cli-tty", project_dir=PROJECT)
    with pytest.raises(refutations.RefutationError):
        refutations.revise(
            ruling_id, channel="cli-tty", evidence=["issue:693"],
            verdict="revived text", ratified=True, project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "overturned"


def test_ruling_text_is_capped_at_write_time(tmp_checkpoint_dir):
    with pytest.raises(refutations.RefutationError):
        _rule(verdict="x" * 281)


def test_human_retire_needs_no_evidence(tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.retire(ruling_id, channel="cli-tty", project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "overturned"


def test_agent_retire_leaves_the_ruling_active(tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.retire(ruling_id, channel="cli-agent", project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "active"
    assert record.get("overturn_proposed")


def test_ratify_bound_to_a_stale_verdict_key_does_not_activate(
        tmp_checkpoint_dir):
    # The confirm-window attack: an agent revision lands between the print
    # and the append. The ratify row carries the key of the text it
    # DISPLAYED; the fold refuses to activate any other text.
    from daimon_briefing import normalize
    ruling_id = _rule()
    displayed_key = normalize.content_key(
        "internal numbers never appear in public posts")
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:693"],
        verdict="the opposite rule entirely", project_dir=PROJECT)
    refutations.ratify(ruling_id, channel="cli-tty",
                       verdict_key=displayed_key, project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "candidate"


def test_ratify_with_matching_verdict_key_activates(tmp_checkpoint_dir):
    from daimon_briefing import normalize
    ruling_id = _rule()
    refutations.ratify(
        ruling_id, channel="cli-tty",
        verdict_key=normalize.content_key(
            "internal numbers never appear in public posts"),
        project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "active"


def test_absent_key_ratify_rows_activate_normally(tmp_checkpoint_dir):
    # Backward compat: every pre-existing ledger row is absent-key.
    ref_id = _refute()
    refutations.ratify(ref_id, channel="cli-tty", project_dir=PROJECT)
    assert refutations.get(ref_id, project_dir=PROJECT)["state"] == "active"


def test_the_cap_refuses_activation_past_n_active_rulings(
        tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_RULING_CAP", "2")
    for n in range(2):
        _rule(subject=f"area {n}", verdict=f"standing rule number {n}",
              scope=f"scope-{n}", channel="cli-tty", ratified=True)
    third = _rule(subject="area 2", verdict="standing rule number 2",
                  scope="scope-2")
    with pytest.raises(refutations.RefutationError):
        refutations.ratify(third, channel="cli-tty", project_dir=PROJECT)
    # Candidates are never counted or blocked.
    _rule(subject="area 3", verdict="standing rule number 3", scope="scope-3")


def test_revise_ratify_path_is_also_cap_guarded(
        tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_RULING_CAP", "1")
    _rule(subject="area a", verdict="rule a", scope="scope-a",
          channel="cli-tty", ratified=True)
    second = _rule(subject="area b", verdict="rule b", scope="scope-b")
    with pytest.raises(refutations.RefutationError):
        refutations.revise(
            second, channel="cli-tty", evidence=["issue:693"],
            verdict="rule b sharpened", ratified=True, project_dir=PROJECT)


def test_agent_revise_on_an_active_ruling_becomes_a_proposal(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:693"],
        verdict="a sharper phrasing of the rule", project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "active"
    assert record["verdict"] == "internal numbers never appear in public posts"
    assert record["revision_proposed"]["verdict"] == (
        "a sharper phrasing of the rule")


def test_a_fourth_open_proposal_is_refused(tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    for n in range(3):
        refutations.revise(
            ruling_id, channel="cli-agent", evidence=["issue:693"],
            verdict=f"proposal number {n}", project_dir=PROJECT)
    with pytest.raises(refutations.RefutationError):
        refutations.revise(
            ruling_id, channel="cli-agent", evidence=["issue:693"],
            verdict="proposal number 3", project_dir=PROJECT)



def test_text_authored_by_tracks_the_text_not_the_touch(tmp_checkpoint_dir):
    ruling_id = _rule()  # agent-authored text
    refutations.ratify(ruling_id, channel="cli-tty", project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["text_authored_by"] == "agent"
    # A human edit that carries no text key must not relabel the text.
    refutations.revise(
        ruling_id, channel="cli-tty", evidence=["issue:693"],
        scope="publishing widened", project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["text_authored_by"] == "agent"
    # A human edit that rewrites the text does.
    refutations.revise(
        ruling_id, channel="cli-tty", evidence=["issue:693"],
        verdict="the human phrasing of the rule", project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["text_authored_by"] == "human"



def test_guard_never_returns_rulings(tmp_checkpoint_dir):
    _rule(channel="cli-tty", ratified=True,
          subject="guard subject shared", scope="scope-r",
          anchors=["issue:693"])
    hits = refutation_guard.guard("does issue:693 allow this",
                             project_dir=PROJECT)
    assert hits == []


def test_forget_doomed_set_derives_from_raw_lines(
        tmp_checkpoint_dir, monkeypatch):
    # A reader whose EVENTS predates `ruled` must still DELETE ruled rows:
    # the doomed set comes from raw lines, not the events() admission filter.
    from daimon_briefing import normalize
    ruling_id = _rule()
    old_events = frozenset(e for e in refutations.EVENTS if e not in (
        "ruled", "revision-proposed"))
    monkeypatch.setattr(refutations, "EVENTS", old_events)
    removed = refutations.forget_content_key(
        normalize.content_key("internal numbers never appear in public posts"),
        project_dir=PROJECT)
    assert ruling_id in removed
    path = refutations._path(PROJECT)
    assert "internal numbers" not in (
        path.read_text(encoding="utf-8") if path.exists() else "")


# --- CLI surface -----------------------------------------------------------

from daimon_briefing import cli  # noqa: E402


@pytest.fixture
def _tty(monkeypatch):
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)


def test_cli_propose_records_a_candidate_without_escalation_hint(
        tmp_checkpoint_dir, capsys):
    rc = cli.main([
        "ruling", "propose", "--subject", "public posts",
        "--verdict", "internal numbers never appear in public posts",
        "--scope", "publishing", "--evidence", "issue:693",
        "--by", "agent", "--project", PROJECT])
    assert rc == 0
    out = capsys.readouterr().out
    assert "candidate" in out
    assert "ruling ratify" not in out


def test_cli_propose_refuses_a_write_that_escapes_to_a_git_repo_home(
        tmp_path, tmp_checkpoint_dir, monkeypatch, capsys):
    """#1092: a `--project` naming a plain subdirectory of HOME must not
    silently write to the home bucket just because someone `git init`ed
    their dotfiles at `~`."""
    tmp_home = tmp_path / "home"
    tmp_home.mkdir()
    subprocess.run(["git", "init", "-q", str(tmp_home)], check=True)
    monkeypatch.setenv("HOME", str(tmp_home))
    work = tmp_home / "work"
    work.mkdir()

    rc = cli.main([
        "ruling", "propose", "--subject", "public posts",
        "--verdict", "internal numbers never appear in public posts",
        "--scope", "publishing", "--evidence", "issue:693",
        "--by", "agent", "--project", str(work)])

    assert rc == 1
    out = capsys.readouterr().out
    assert str(work) in out
    assert str(tmp_home) in out
    assert not refutations.bucket_exists(str(tmp_home))
    assert not refutations.bucket_exists(str(work))


def test_cli_propose_refusal_over_cap_scope_names_the_artifact_destination(
        tmp_checkpoint_dir, capsys):
    """#920: an over-cap `scope` on `ruling propose` names an artifact
    pointer and the checkpoint, the same shape #916 gave `request open` —
    but never `daimon log` (nothing reads a ref-less note back).

    `scope` is the field to exercise here, not `subject`/`verdict`: a
    ruling's subject and verdict are ALSO bound by `_guard_ruling_text`'s
    280-char `_MAX_RULING_TEXT` (#693, "a standing rule that long is a
    document, not a ruling"), which is stricter than and fires before the
    general 2000-char `_text` cap this fix targets — so the over-cap
    `RefutationTooLong` branch is unreachable for those two fields on a
    RULING specifically (it is still reachable for a plain refutation via
    `refute add`, which has no such guard; see test_refutations.py)."""
    long_scope = "x" * (refutations._MAX_TEXT + 1)
    rc = cli.main([
        "ruling", "propose", "--subject", "public posts",
        "--verdict", "internal numbers never appear in public posts",
        "--scope", long_scope,
        "--evidence", "issue:693", "--by", "agent", "--project", PROJECT])
    assert rc == 1
    out = capsys.readouterr().out
    assert "is too long" in out
    assert "pointer" in out
    assert "write-checkpoint" in out
    assert "daimon-end" in out
    assert "daimon log" not in out


def test_cli_propose_normal_length_records_with_no_destination_text(
        tmp_checkpoint_dir, capsys):
    rc = cli.main([
        "ruling", "propose", "--subject", "public posts",
        "--verdict", "internal numbers never appear in public posts",
        "--scope", "publishing", "--evidence", "issue:693",
        "--by", "agent", "--project", PROJECT])
    assert rc == 0
    out = capsys.readouterr().out
    assert "pointer" not in out
    assert "write-checkpoint" not in out


def test_cli_ratify_prints_text_discloses_render_and_confirms(
        tmp_checkpoint_dir, _tty, monkeypatch, capsys):
    ruling_id = _rule()
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    rc = cli.main(["ruling", "ratify", ruling_id, "--project", PROJECT])
    assert rc == 0
    out = capsys.readouterr().out
    assert "internal numbers never appear in public posts" in out
    assert "render into every future session" in out
    assert refutations.get(ruling_id, project_dir=PROJECT)["state"] == "active"


def test_cli_ratify_declined_leaves_the_candidate(
        tmp_checkpoint_dir, _tty, monkeypatch, capsys):
    ruling_id = _rule()
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    rc = cli.main(["ruling", "ratify", ruling_id, "--project", PROJECT])
    assert rc == 1
    assert refutations.get(
        ruling_id, project_dir=PROJECT)["state"] == "candidate"


def test_cli_ratify_is_loud_when_the_text_changed_mid_confirmation(
        tmp_checkpoint_dir, _tty, monkeypatch, capsys):
    ruling_id = _rule()

    def _inject_revision(prompt=""):
        refutations.revise(
            ruling_id, channel="cli-agent", evidence=["issue:693"],
            verdict="the opposite rule entirely", project_dir=PROJECT)
        return "y"

    monkeypatch.setattr("builtins.input", _inject_revision)
    rc = cli.main(["ruling", "ratify", ruling_id, "--project", PROJECT])
    assert rc == 1
    out = capsys.readouterr().out
    assert "changed during confirmation" in out
    assert refutations.get(
        ruling_id, project_dir=PROJECT)["state"] == "candidate"


def test_cli_refute_verbs_refuse_ruling_ids(
        tmp_checkpoint_dir, _tty, capsys):
    ruling_id = _rule()
    rc = cli.main(["refute", "ratify", ruling_id, "--project", PROJECT])
    assert rc == 1
    assert "daimon ruling" in capsys.readouterr().out


def test_cli_lists_are_polarity_scoped(tmp_checkpoint_dir, capsys):
    _rule(channel="cli-tty", ratified=True)
    _refute()
    assert cli.main(["refute", "list", "--project", PROJECT]) == 0
    refute_out = capsys.readouterr().out
    assert "single-pass migration" in refute_out
    assert "internal numbers" not in refute_out
    assert cli.main(["ruling", "list", "--project", PROJECT]) == 0
    ruling_out = capsys.readouterr().out
    assert "internal numbers" in ruling_out
    assert "single-pass migration" not in ruling_out


def test_cli_search_returns_both_polarities_labelled(
        tmp_checkpoint_dir, capsys):
    _rule(channel="cli-tty", ratified=True,
          subject="shared area", scope="scope-r",
          verdict="the standing rule about the shared area")
    _refute(subject="shared area findings",
            verdict="the shared area approach deadlocked", scope="scope-f")
    assert cli.main(["refute", "search", "shared", "area",
                     "--project", PROJECT]) == 0
    out = capsys.readouterr().out
    assert "the standing rule about the shared area" in out
    assert "shared area findings" in out


def test_cli_show_renders_a_retired_ruling_as_retired(
        tmp_checkpoint_dir, _tty, capsys):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.retire(ruling_id, channel="cli-tty", project_dir=PROJECT)
    assert cli.main(["ruling", "show", ruling_id, "--project", PROJECT]) == 0
    out = capsys.readouterr().out
    assert "retired" in out
    assert "overturned" not in out


# --- review round 1 findings ----------------------------------------------


def test_viewer_refutations_lane_excludes_rulings(tmp_checkpoint_dir):
    # The lane renders `refute list`; the polarity parameter exists so the
    # viewer and the CLI cannot drift apart. PR2 adds a rulings lane; the
    # FILTER belongs to the commit that shipped the polarity. Asserts on the
    # ROWS the endpoint payload serves — a source grep passed with the bug
    # reintroduced (review round 2, mutation-proved).
    from daimon_ui import server as ui_server
    ruling_id = _rule(channel="cli-tty", ratified=True)
    ref_id = _refute()
    payload = ui_server._refutations_payload(PROJECT)
    ids = {r["refutation_id"] for r in payload["rows"]}
    assert ref_id in ids
    assert ruling_id not in ids


def test_cli_ruling_revise_refuses_ratify_on_a_candidate(
        tmp_checkpoint_dir, _tty, capsys):
    # The ratification ceremony (full text, disclosure, confirm, key binding)
    # lives in `ruling ratify`; `revise --ratify` walking around it would
    # activate text the human was never shown.
    ruling_id = _rule()
    rc = cli.main(["ruling", "revise", ruling_id,
                   "--verdict", "sharpened text", "--evidence", "issue:693",
                   "--ratify", "--project", PROJECT])
    assert rc == 1
    out = capsys.readouterr().out
    assert "ruling ratify" in out
    assert refutations.get(
        ruling_id, project_dir=PROJECT)["state"] == "candidate"


def test_cli_revising_an_active_rulings_text_requires_confirmation(
        tmp_checkpoint_dir, _tty, monkeypatch, capsys):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    rc = cli.main(["ruling", "revise", ruling_id,
                   "--verdict", "a different rule", "--evidence", "issue:693",
                   "--project", PROJECT])
    assert rc == 1
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["verdict"] == "internal numbers never appear in public posts"
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    rc = cli.main(["ruling", "revise", ruling_id,
                   "--verdict", "a different rule", "--evidence", "issue:693",
                   "--project", PROJECT])
    assert rc == 0
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["verdict"] == "a different rule"
    assert record["state"] == "active"


def test_forget_refuses_an_active_ruling_without_a_terminal(
        tmp_checkpoint_dir, monkeypatch, capsys):
    # `forget` takes no --by and no confirm; without this gate it is an
    # agent path that un-renders a human-ratified standing constraint.
    from daimon_briefing import store
    ruling_id = _rule(channel="cli-tty", ratified=True)
    store.write_checkpoint("S1", {
        "session_id": "S1", "created": "2026-07-01T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": "unrelated", "trust": "inferred"}]},
    }, project_dir=PROJECT, writer=Writer.HUMAN)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False,
                        raising=False)
    rc = cli.main(["forget", "internal numbers never appear in public posts",
                   "--project", PROJECT])
    assert rc == 1
    assert "ruling" in capsys.readouterr().out
    assert refutations.get(ruling_id, project_dir=PROJECT) is not None


def test_forget_from_a_terminal_still_reaches_a_ruling(
        tmp_checkpoint_dir, _tty, monkeypatch, capsys):
    from daimon_briefing import store
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    ruling_id = _rule(channel="cli-tty", ratified=True)
    store.write_checkpoint("S1", {
        "session_id": "S1", "created": "2026-07-01T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": "unrelated", "trust": "inferred"}]},
    }, project_dir=PROJECT, writer=Writer.HUMAN)
    rc = cli.main(["forget", "internal numbers never appear in public posts",
                   "--project", PROJECT])
    assert rc == 0
    out = capsys.readouterr().out
    assert "ruling" in out  # the receipt names what it removed
    assert refutations.get(ruling_id, project_dir=PROJECT) is None


def test_search_lines_carry_the_polarity_word(tmp_checkpoint_dir, capsys):
    _rule(channel="cli-tty", ratified=True,
          subject="shared area", scope="scope-r",
          verdict="the standing rule about the shared area")
    _refute(subject="shared area findings",
            verdict="the shared area approach deadlocked", scope="scope-f")
    assert cli.main(["refute", "search", "shared", "area",
                     "--project", PROJECT]) == 0
    out = capsys.readouterr().out
    assert "[ruling" in out
    assert "[refutation" in out


def test_module_overturn_refuses_a_ruling_id(tmp_checkpoint_dir):
    # Fold-and-module-enforced, not CLI convention: in-process writers reach
    # overturn() directly.
    ruling_id = _rule(channel="cli-tty", ratified=True)
    with pytest.raises(refutations.RefutationError):
        refutations.overturn(
            ruling_id, channel="cli-tty", evidence=["issue:693"],
            project_dir=PROJECT)


def test_age_and_order_survive_proposals_across_real_seconds(
        tmp_checkpoint_dir, use_clock):
    # The earlier assertions all wrote inside one second, so they compared
    # X == X regardless of the code. Step the clock so they bite.
    base = _time.time_ns()
    use_clock(clock.StepClock(base + 2_000_000_000, step_ns=2_000_000_000))
    ruling_id = _rule(channel="cli-tty", ratified=True)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    before_updated, before_activated = (
        record["updated_at"], record["activated_at"])
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:693"],
        verdict="a proposal", project_dir=PROJECT)
    refutations.retire(ruling_id, channel="cli-agent", project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["updated_at"] == before_updated
    assert record["activated_at"] == before_activated
    refutations.revise(
        ruling_id, channel="cli-tty", evidence=["issue:693"],
        scope="publishing widened", project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["updated_at"] != before_updated
    assert record["activated_at"] == before_activated


def test_ruling_list_surfaces_over_cap_state(
        tmp_checkpoint_dir, monkeypatch, capsys):
    monkeypatch.setenv("DAIMON_RULING_CAP", "3")
    for n in range(3):
        _rule(subject=f"area {n}", verdict=f"standing rule number {n}",
              scope=f"scope-{n}", channel="cli-tty", ratified=True)
    monkeypatch.setenv("DAIMON_RULING_CAP", "2")
    assert cli.main(["ruling", "list", "--project", PROJECT]) == 0
    assert "over cap" in capsys.readouterr().out


def test_module_revise_never_activates_a_candidate_ruling(tmp_checkpoint_dir):
    # In-process writers reach revise() directly; activation without the
    # ceremony would be the revise --ratify side door one layer down. The
    # only activation paths are ratify() and found-with-ratify.
    ruling_id = _rule()
    with pytest.raises(refutations.RefutationError):
        refutations.revise(
            ruling_id, channel="cli-tty", evidence=["issue:693"],
            verdict="activated with no ceremony", ratified=True,
            project_dir=PROJECT)
    assert refutations.get(
        ruling_id, project_dir=PROJECT)["state"] == "candidate"


def test_destructive_forget_of_an_active_ruling_confirms_at_the_tty(
        tmp_checkpoint_dir, _tty, monkeypatch, capsys):
    # Deleting what renders is strictly more power than rewriting it, and
    # rewriting confirms. Declining writes nothing.
    from daimon_briefing import store
    ruling_id = _rule(channel="cli-tty", ratified=True)
    store.write_checkpoint("S1", {
        "session_id": "S1", "created": "2026-07-01T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": "unrelated", "trust": "inferred"}]},
    }, project_dir=PROJECT, writer=Writer.HUMAN)
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    rc = cli.main(["forget", "internal numbers never appear in public posts",
                   "--project", PROJECT])
    assert rc == 1
    assert refutations.get(ruling_id, project_dir=PROJECT) is not None
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    rc = cli.main(["forget", "internal numbers never appear in public posts",
                   "--project", PROJECT])
    assert rc == 0
    assert refutations.get(ruling_id, project_dir=PROJECT) is None


def test_an_inert_key_mismatched_ratify_does_not_reset_the_proposal_bound(
        tmp_checkpoint_dir):
    # The adversary controls when a human ratify lands inert (revise during
    # the confirm window); an inert verdict must not hand back a proposal
    # slot. An honoured ratify still resets the bound.
    from daimon_briefing import normalize
    ruling_id = _rule(channel="cli-tty", ratified=True)
    for n in range(3):
        refutations.revise(
            ruling_id, channel="cli-agent", evidence=["issue:693"],
            verdict=f"proposal number {n}", project_dir=PROJECT)
    stale_key = normalize.content_key("a text that was never displayed")
    refutations.ratify(ruling_id, channel="cli-tty",
                       verdict_key=stale_key, project_dir=PROJECT)
    with pytest.raises(refutations.RefutationError):
        refutations.revise(
            ruling_id, channel="cli-agent", evidence=["issue:693"],
            verdict="a fourth proposal", project_dir=PROJECT)
    refutations.ratify(ruling_id, channel="cli-tty", project_dir=PROJECT)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:693"],
        verdict="a proposal after an honoured verdict", project_dir=PROJECT)


# --- error, json, and printer paths (patch coverage) -----------------------


def test_propose_collision_points_at_the_holding_polarity(tmp_checkpoint_dir):
    _rule()
    with pytest.raises(refutations.RefutationError, match="ruling revise"):
        _rule()
    _refute()
    with pytest.raises(refutations.RefutationError, match="refute revise"):
        refutations.assert_ruling(
            subject="single-pass migration", verdict="a rule",
            scope="migrations", evidence=["issue:693"],
            channel="cli-agent", project_dir=PROJECT)


def test_module_retire_error_paths(tmp_checkpoint_dir):
    with pytest.raises(refutations.RefutationError, match="unknown ruling"):
        refutations.retire("r-000000000000", channel="cli-tty",
                           project_dir=PROJECT)
    ref_id = _refute()
    with pytest.raises(refutations.RefutationError, match="refute overturn"):
        refutations.retire(ref_id, channel="cli-tty", project_dir=PROJECT)
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.retire(ruling_id, channel="cli-tty", project_dir=PROJECT)
    with pytest.raises(refutations.RefutationError, match="already retired"):
        refutations.retire(ruling_id, channel="cli-tty", project_dir=PROJECT)


def test_module_write_failures_surface(tmp_checkpoint_dir, monkeypatch):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    monkeypatch.setattr(refutations, "append", lambda *a, **k: False)
    with pytest.raises(refutations.RefutationError, match="not written"):
        refutations.retire(ruling_id, channel="cli-tty", project_dir=PROJECT)
    with pytest.raises(refutations.RefutationError, match="not written"):
        refutations.assert_ruling(
            subject="another area", verdict="another rule", scope="elsewhere",
            evidence=["issue:693"], channel="cli-agent", project_dir=PROJECT)


def test_listing_refuses_unknown_states(tmp_checkpoint_dir):
    with pytest.raises(refutations.RefutationError, match="unknown state"):
        refutations.listing(states={"bogus"}, project_dir=PROJECT)


def test_guard_open_proposals_tolerates_bad_order_values(tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    row = refutations._stamp("revision-proposed", ruling_id, "cli-agent")
    row["order"] = "not-a-number"
    assert refutations.append(row, project_dir=PROJECT, writer=Writer.HUMAN)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:693"],
        verdict="a proposal", project_dir=PROJECT)


def test_ruling_cap_env_falls_back_on_garbage(monkeypatch):
    from daimon_briefing import config
    monkeypatch.setenv("DAIMON_RULING_CAP", "not-a-number")
    assert config.ruling_cap() == 7


def test_forget_doomed_scan_skips_unparseable_rows(
        tmp_checkpoint_dir):
    from daimon_briefing import normalize
    ruling_id = _rule()
    path = refutations._path(PROJECT)
    with path.open("a", encoding="utf-8") as fh:
        fh.write("not json\n")
        fh.write('"a json string, not a dict"\n')
    removed = refutations.forget_content_key(
        normalize.content_key("internal numbers never appear in public posts"),
        project_dir=PROJECT)
    assert ruling_id in removed


def test_cli_error_and_json_paths(tmp_checkpoint_dir, _tty, monkeypatch,
                                  capsys):
    # Unknown ids and cross-verb pointers on every ruling verb.
    assert cli.main(["ruling", "ratify", "r-000000000000",
                     "--project", PROJECT]) == 1
    assert cli.main(["ruling", "show", "r-000000000000",
                     "--project", PROJECT]) == 1
    assert cli.main(["ruling", "revise", "r-000000000000",
                     "--evidence", "issue:693", "--project", PROJECT]) == 1
    ref_id = _refute()
    assert cli.main(["ruling", "ratify", ref_id, "--project", PROJECT]) == 1
    assert cli.main(["ruling", "show", ref_id, "--project", PROJECT]) == 1
    assert cli.main(["ruling", "revise", ref_id, "--evidence", "issue:693",
                     "--project", PROJECT]) == 1
    assert cli.main(["refute", "revise", "--evidence", "issue:693",
                     "--verdict", "it deadlocked again", ref_id,
                     "--project", PROJECT]) == 0
    capsys.readouterr()
    # Cross-verb gates on the remaining refute verbs.
    ruling_id = _rule()
    assert cli.main(["refute", "revise", ruling_id, "--evidence", "issue:693",
                     "--project", PROJECT]) == 1
    assert cli.main(["refute", "overturn", ruling_id, "--evidence",
                     "issue:693", "--project", PROJECT]) == 1
    assert cli.main(["refute", "show", ruling_id, "--project", PROJECT]) == 1
    # Agent ratify path prints its refusal directly.
    assert cli.main(["ruling", "ratify", ruling_id, "--by", "agent",
                     "--project", PROJECT]) == 1
    assert "human channel" in capsys.readouterr().out
    # Propose failure surfaces (duplicate), --json success, escalation hint.
    assert cli.main(["ruling", "propose", "--subject", "public posts",
                     "--verdict", "x", "--scope", "publishing",
                     "--evidence", "issue:693", "--by", "agent",
                     "--project", PROJECT]) == 1
    assert cli.main(["ruling", "propose", "--subject", "json area",
                     "--verdict", "a json rule", "--scope", "json-scope",
                     "--evidence", "issue:693", "--by", "agent", "--json",
                     "--project", PROJECT]) == 0
    capsys.readouterr()
    human_id = _rule(subject="human area", verdict="a human proposed rule",
                     scope="human-scope", channel="cli-tty")
    assert cli.main(["ruling", "show", human_id, "--project", PROJECT]) == 0
    capsys.readouterr()


def test_cli_detail_json_and_ceremony_paths(tmp_checkpoint_dir, _tty,
                                            monkeypatch, capsys):
    ruling_id = _rule(channel="cli-tty", ratified=True,
                      anchors=["issue:693"],
                      revisit_when="when the policy changes")
    refutations.revise(  # pending revision proposal for the printer
        ruling_id, channel="cli-agent", evidence=["issue:693"],
        verdict="a pending proposal", project_dir=PROJECT)
    refutations.retire(  # pending retirement proposal for the printer
        ruling_id, channel="cli-agent", project_dir=PROJECT)
    assert cli.main(["ruling", "show", ruling_id, "--project", PROJECT]) == 0
    out = capsys.readouterr().out
    assert "Anchors:" in out
    assert "Revisit when:" in out
    assert "Pending revision proposal" in out
    assert "Pending retirement proposal" in out
    assert cli.main(["ruling", "show", ruling_id, "--json",
                     "--project", PROJECT]) == 0
    capsys.readouterr()
    # revise ceremony with a subject change, module refusal after confirm
    # (cap), retire --json, list --json over-cap stderr.
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    assert cli.main(["ruling", "revise", ruling_id,
                     "--subject", "public posts widened",
                     "--evidence", "issue:693", "--project", PROJECT]) == 0
    capsys.readouterr()
    assert cli.main(["ruling", "retire", ruling_id, "--json",
                     "--project", PROJECT]) == 0
    capsys.readouterr()
    second = _rule(subject="second area", verdict="second rule",
                   scope="second-scope", channel="cli-tty", ratified=True)
    monkeypatch.setenv("DAIMON_RULING_CAP", "1")
    third = _rule(subject="third area", verdict="third rule",
                  scope="third-scope")
    assert cli.main(["ruling", "ratify", third, "--project", PROJECT]) == 1
    assert "not ratified" in capsys.readouterr().out
    assert cli.main(["ruling", "list", "--json", "--project", PROJECT]) == 0
    captured = capsys.readouterr()
    assert "second rule" in captured.out
    # ratify --json sends the ceremony to stderr and JSON to stdout
    monkeypatch.setenv("DAIMON_RULING_CAP", "7")
    assert cli.main(["ruling", "ratify", third, "--json",
                     "--project", PROJECT]) == 0
    captured = capsys.readouterr()
    assert "render into every future session" in captured.err
    assert '"refutation_id"' in captured.out
    assert second  # silence unused warning


def test_cli_remaining_ruling_paths(tmp_checkpoint_dir, _tty, monkeypatch,
                                    capsys):
    # Human propose escalation hint; empty list; channel errors off-tty.
    # Nothing has been written from PROJECT yet, so the empty list is the
    # "no bucket" answer: same stdout, exit 1 and a stderr line since #948.
    assert cli.main(["ruling", "list", "--project", PROJECT]) == 1
    captured = capsys.readouterr()
    assert "no rulings" in captured.out
    assert "no bucket" in captured.err
    assert cli.main(["ruling", "propose", "--subject", "human area",
                     "--verdict", "a human proposed rule",
                     "--scope", "human-scope", "--evidence", "issue:693",
                     "--project", PROJECT]) == 0
    out = capsys.readouterr().out
    assert "Next: daimon ruling ratify" in out
    # Agent CLI revise on an active ruling records a proposal, with --json
    # and plain variants; agent retire note; already-retired error; candidate
    # revision note; ratify/revise channel errors without a terminal.
    active_id = _rule(channel="cli-tty", ratified=True)
    assert cli.main(["ruling", "revise", active_id, "--by", "agent",
                     "--verdict", "an agent counterproposal",
                     "--evidence", "issue:693", "--project", PROJECT]) == 0
    assert "Proposal recorded" in capsys.readouterr().out
    assert cli.main(["ruling", "revise", active_id, "--by", "agent",
                     "--verdict", "another counterproposal", "--json",
                     "--evidence", "issue:693", "--project", PROJECT]) == 0
    capsys.readouterr()
    cand = _rule(subject="cand area", verdict="cand rule", scope="cand-scope")
    assert cli.main(["ruling", "revise", cand, "--verdict", "cand rule v2",
                     "--evidence", "issue:693", "--project", PROJECT]) == 0
    assert "not load-bearing" in capsys.readouterr().out
    assert cli.main(["ruling", "retire", active_id, "--by", "agent",
                     "--project", PROJECT]) == 0
    assert "Retirement proposed" in capsys.readouterr().out
    assert cli.main(["ruling", "retire", active_id,
                     "--project", PROJECT]) == 0
    assert cli.main(["ruling", "retire", active_id,
                     "--project", PROJECT]) == 1
    assert "already retired" in capsys.readouterr().out
    # Post-ceremony module refusal: human revise steals another identity.
    a = _rule(subject="ident a", verdict="rule a", scope="scope-a",
              channel="cli-tty", ratified=True)
    b = _rule(subject="ident b", verdict="rule b", scope="scope-b",
              channel="cli-tty", ratified=True)
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    assert cli.main(["ruling", "revise", b, "--subject", "ident a",
                     "--scope", "scope-a", "--evidence", "issue:693",
                     "--project", PROJECT]) == 1
    assert "not revised" in capsys.readouterr().out
    assert a
    # Channel errors: no terminal and no --by flag.
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False,
                        raising=False)
    assert cli.main(["ruling", "ratify", cand, "--project", PROJECT]) == 1
    assert cli.main(["ruling", "revise", cand, "--verdict", "x",
                     "--evidence", "issue:693", "--project", PROJECT]) == 1
    capsys.readouterr()


# ---- "no rulings" and "no bucket" are different answers (#948) ----


def test_ruling_list_separates_an_empty_project_from_an_unwritten_one(
        tmp_checkpoint_dir, capsys):
    """A path that has never been written from is the shape a mis-resolved
    --project takes. Reporting it as "no rulings for this project" at exit 0
    is what let the #948 routing defect stay invisible: the read looked
    successful. stdout is unchanged so scripts parsing it keep working; the
    diagnosis goes to stderr and the exit code, matching `daimon status`."""
    from daimon_briefing import cli

    assert cli.main(["ruling", "list", "--project", PROJECT]) == 1
    captured = capsys.readouterr()
    assert "no rulings for this project" in captured.out
    assert store.project_slug(PROJECT) in captured.err
    assert "no bucket" in captured.err


def test_ruling_list_json_on_an_unwritten_project_still_prints_an_empty_list(
        tmp_checkpoint_dir, capsys):
    from daimon_briefing import cli

    assert cli.main(["ruling", "list", "--json", "--project", PROJECT]) == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out) == []
    assert store.project_slug(PROJECT) in captured.err


def test_ruling_list_on_a_bucket_with_no_ledger_is_a_clean_empty_read(
        tmp_checkpoint_dir, capsys):
    """The bucket exists, so the project HAS written; it simply holds no
    rulings. That is a successful empty read, exit 0."""
    from daimon_briefing import cli

    (tmp_checkpoint_dir / (store.project_slug(PROJECT) or "")).mkdir(
        parents=True)

    assert cli.main(["ruling", "list", "--project", PROJECT]) == 0
    assert "no rulings for this project" in capsys.readouterr().out


def test_ruling_list_on_a_ledger_holding_only_refutations_is_exit_zero(
        tmp_checkpoint_dir, capsys):
    from daimon_briefing import cli

    _refute()
    capsys.readouterr()

    assert cli.main(["ruling", "list", "--project", PROJECT]) == 0
    assert "no rulings for this project" in capsys.readouterr().out


# ---- #962: an unreadable ledger is a THIRD answer, never "no rulings" ----
#
# `bucket_exists` only proves the project's bucket DIRECTORY is there; it
# never opens refutations.jsonl. A ledger replaced by a directory, with its
# read permission pulled, or stuck in a symlink loop, used to degrade to the
# same empty read as a project that genuinely has no active rulings — the
# one case #948 left open. `briefing.rulings_read` is the shared reader that
# must tell all four facts apart (a fourth, "unresolved", covers the ledger
# path itself never getting worked out), and `active_rulings`/`ruling list`
# both sit on it now.


def _break_ledger_as_a_directory():
    path = refutations._path(PROJECT)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.mkdir()


def _break_ledger_by_permission():
    _rule(channel="cli-tty", ratified=True)
    refutations._path(PROJECT).chmod(0o000)


def _break_ledger_with_a_symlink_loop():
    """#962 F2: `Path.exists()` swallows ELOOP into a bare False the same
    way it swallows ENOENT, so a ledger stuck in a symlink loop used to read
    as "no ledger yet" even when asked for `unscannable` — the read never happened,
    so there was nothing to re-raise."""
    path = refutations._path(PROJECT)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.symlink_to(path)
    except OSError:
        pytest.skip("platform refuses a self-referential symlink")


_LEDGER_BREAKERS = [
    pytest.param(_break_ledger_as_a_directory, id="directory-in-its-place"),
    pytest.param(
        _break_ledger_by_permission, id="chmod-000",
        marks=pytest.mark.skipif(
            hasattr(os, "geteuid") and os.geteuid() == 0,
            reason="root reads a 000 file, so the branch is unreachable")),
    pytest.param(_break_ledger_with_a_symlink_loop, id="symlink-loop"),
]


@pytest.mark.parametrize("break_ledger", _LEDGER_BREAKERS)
def test_rulings_read_reports_unreadable_never_no_bucket_or_a_clean_empty(
        break_ledger, tmp_checkpoint_dir):
    from daimon_briefing import briefing

    break_ledger()
    read = briefing.rulings_read(PROJECT)
    assert read.state == "unreadable"
    assert read.rows == []
    assert read.path == refutations._path(PROJECT)


@pytest.mark.parametrize("break_ledger", _LEDGER_BREAKERS)
def test_active_rulings_still_fails_open_on_an_unreadable_ledger(
        break_ledger, tmp_checkpoint_dir):
    from daimon_briefing import briefing

    break_ledger()
    assert briefing.active_rulings(PROJECT) == []


@pytest.mark.parametrize("break_ledger", _LEDGER_BREAKERS)
def test_events_default_still_swallows_an_unreadable_ledger(
        break_ledger, tmp_checkpoint_dir):
    """`events()` is the fail-open reader: a caller that must tell "could not
    read" from "has none" asks `read_events` for `unscannable` instead."""
    break_ledger()
    assert refutations.events(PROJECT) == []


@pytest.mark.parametrize("break_ledger", _LEDGER_BREAKERS)
def test_read_events_reports_unscannable_instead_of_swallowing(
        break_ledger, tmp_checkpoint_dir):
    break_ledger()
    got = refutations.read_events(PROJECT)
    assert got.rows == [] and got.unscannable


# ---- #962 F1/F3: "unresolved" is its own fourth state, never "no-bucket" ----
#
# `bucket_exists` and the read below both need a resolved path FIRST.
# `refutations._path` can come back None (no project identifies at all) or
# RAISE (a `config` failure — a corrupt `~/.daimon/env` byte reaching
# `config.checkpoint_dir()` is one real way in). Either must report
# "unresolved" with `path=None`, never fall through to "no-bucket" (which
# would name a path that was never actually produced) and never escape as a
# bare exception out of `active_rulings`, the pinned fail-open API.


@pytest.mark.parametrize("project_dir", [None, ""])
def test_rulings_read_state_unresolved_when_no_project_identifies_at_all(
        project_dir, tmp_checkpoint_dir):
    from daimon_briefing import briefing

    read = briefing.rulings_read(project_dir)
    assert read.state == "unresolved"
    assert read.path is None
    assert read.rows == []


def test_rulings_read_state_unresolved_when_path_resolution_raises(
        tmp_checkpoint_dir, monkeypatch):
    """The real #962 F1 shape: a bad byte in `~/.daimon/env` reaches
    `config.checkpoint_dir()` through `refutations._path`, as a
    `UnicodeDecodeError`, not an `OSError` — `config._file_values` only
    catches the latter. `_path` itself never catches anything."""
    from daimon_briefing import briefing

    def boom(*args, **kwargs):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad byte")

    monkeypatch.setattr(refutations, "_path", boom)
    read = briefing.rulings_read(PROJECT)
    assert read.state == "unresolved"
    assert read.path is None
    assert read.rows == []


def test_rulings_read_path_is_none_iff_state_is_unresolved(
        tmp_checkpoint_dir, monkeypatch):
    """The four-state contract's own invariant, pinned directly: every other
    state always carries a real path, and only "unresolved" ever carries
    None."""
    from daimon_briefing import briefing

    cases = [briefing.rulings_read(None)]  # unresolved
    cases.append(briefing.rulings_read(PROJECT))  # no-bucket
    (tmp_checkpoint_dir / (store.project_slug(PROJECT) or "")).mkdir(
        parents=True)
    cases.append(briefing.rulings_read(PROJECT))  # read (empty)
    _rule(channel="cli-tty", ratified=True)
    cases.append(briefing.rulings_read(PROJECT))  # read (rows)
    for read in cases:
        assert (read.path is None) == (read.state == "unresolved"), read


def test_active_rulings_fails_open_when_path_resolution_raises(
        tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import briefing

    def boom(*args, **kwargs):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad byte")

    monkeypatch.setattr(refutations, "_path", boom)
    assert briefing.active_rulings(PROJECT) == []


def test_active_rulings_fails_open_even_if_rulings_read_itself_forgets_to(
        tmp_checkpoint_dir, monkeypatch):
    """#962 F1: `active_rulings` carries its OWN guard, independent of
    `rulings_read`'s, so a future bug in the strict sibling cannot silently
    turn the pinned fail-open API into a crasher."""
    from daimon_briefing import briefing

    def boom(*args, **kwargs):
        raise RuntimeError("rulings_read itself broke")

    monkeypatch.setattr(briefing, "rulings_read", boom)
    assert briefing.active_rulings(PROJECT) == []


def test_rulings_read_state_no_bucket_for_an_unwritten_project(
        tmp_checkpoint_dir):
    from daimon_briefing import briefing

    read = briefing.rulings_read(PROJECT)
    assert read.state == "no-bucket"
    assert read.rows == []


def test_rulings_read_state_read_for_a_bucket_with_no_ledger_yet(
        tmp_checkpoint_dir):
    """A bucket holding only checkpoints has been written from; it simply
    carries no ledger, and that is a clean empty read, never "unreadable"."""
    from daimon_briefing import briefing

    (tmp_checkpoint_dir / (store.project_slug(PROJECT) or "")).mkdir(
        parents=True)

    read = briefing.rulings_read(PROJECT)
    assert read.state == "read"
    assert read.rows == []


def test_rulings_read_state_read_matches_active_rulings(tmp_checkpoint_dir):
    from daimon_briefing import briefing

    ruling_id = _rule(channel="cli-tty", ratified=True)
    read = briefing.rulings_read(PROJECT)
    assert read.state == "read"
    assert [r["refutation_id"] for r in read.rows] == [ruling_id]
    # #1093: active_rulings additionally tags every row with `inherited_from`
    # (None for the project's OWN rows, which is all `rulings_read` ever
    # returns) — the two stay in lockstep on every other field.
    merged = briefing.active_rulings(PROJECT)
    assert [dict(r, inherited_from=None) for r in read.rows] == merged


def test_rulings_read_is_unreadable_for_an_undecodable_byte(
        tmp_checkpoint_dir):
    from daimon_briefing import briefing

    _rule(channel="cli-tty", ratified=True)
    path = refutations._path(PROJECT)
    with path.open("ab") as fh:
        fh.write(b"\xff\xfe not utf-8 at all\n")

    read = briefing.rulings_read(PROJECT)
    assert read.state == "unreadable"
    assert read.rows == []


def test_rulings_read_keeps_the_good_rows_around_a_stray_text_line(
        tmp_checkpoint_dir):
    """A conflict marker or stray text is skipped, as it always was: only an
    undecodable byte or a failed read makes the ledger unreadable."""
    from daimon_briefing import briefing

    ruling_id = _rule(channel="cli-tty", ratified=True)
    path = refutations._path(PROJECT)
    with path.open("ab") as fh:
        fh.write(b"<<<<<<< HEAD\n=======\n>>>>>>> other\n")

    read = briefing.rulings_read(PROJECT)
    assert read.state == "read"
    assert [r["refutation_id"] for r in read.rows] == [ruling_id]


def test_rulings_read_skips_malformed_lines_and_keeps_the_good_rows(
        tmp_checkpoint_dir):
    from daimon_briefing import briefing

    ruling_id = _rule(channel="cli-tty", ratified=True)
    path = refutations._path(PROJECT)
    with path.open("a", encoding="utf-8") as fh:
        fh.write("not json\n")
        fh.write('"a json string, not a dict"\n')

    read = briefing.rulings_read(PROJECT)
    assert read.state == "read"
    assert [r["refutation_id"] for r in read.rows] == [ruling_id]


def test_cli_ruling_list_reports_an_unreadable_ledger_distinctly(
        tmp_checkpoint_dir, capsys):
    _break_ledger_as_a_directory()

    rc = cli.main(["ruling", "list", "--project", PROJECT])
    captured = capsys.readouterr()
    assert rc == 1
    # #948/scar 0057's contract holds: stdout is unchanged either way.
    assert "no rulings for this project" in captured.out
    assert str(refutations._path(PROJECT)) in captured.err


def test_cli_ruling_list_json_still_prints_its_payload_on_an_unreadable_ledger(
        tmp_checkpoint_dir, capsys):
    _break_ledger_as_a_directory()

    rc = cli.main(["ruling", "list", "--json", "--project", PROJECT])
    captured = capsys.readouterr()
    assert rc == 1
    assert json.loads(captured.out) == []
    assert str(refutations._path(PROJECT)) in captured.err


def test_cli_ruling_list_no_bucket_case_is_unregressed(tmp_checkpoint_dir,
                                                       capsys):
    """The pre-existing #948 branch (no bucket at all) must still fire on
    its own message, not fall through to the new #962 wording."""
    rc = cli.main(["ruling", "list", "--project", PROJECT])
    captured = capsys.readouterr()
    assert rc == 1
    assert "no bucket for" in captured.err
    assert "cannot read" not in captured.err


def test_cli_ruling_list_reports_unresolved_without_naming_a_path(
        tmp_checkpoint_dir, capsys, monkeypatch):
    """A `_path` raise is caught inside `rulings_read` itself and never
    surfaces this far as an exception, so the CLI branch is proven directly
    against the shared reader's own contract: "unresolved" has no path to
    report, and the stderr line must not pretend otherwise."""
    from daimon_briefing import briefing

    monkeypatch.setattr(
        briefing, "rulings_read",
        lambda project_dir=None: briefing.RulingsRead(
            rows=[], state="unresolved", path=None))
    rc = cli.main(["ruling", "list", "--project", PROJECT])
    captured = capsys.readouterr()
    assert rc == 1
    assert "no rulings for this project" in captured.out
    assert "None" not in captured.err
    assert "cannot resolve" in captured.err


def test_cli_list_json_over_cap_goes_to_stderr(tmp_checkpoint_dir,
                                               monkeypatch, capsys):
    for n in range(2):
        _rule(subject=f"cap area {n}", verdict=f"cap rule {n}",
              scope=f"cap-scope-{n}", channel="cli-tty", ratified=True)
    monkeypatch.setenv("DAIMON_RULING_CAP", "1")
    assert cli.main(["ruling", "list", "--json", "--project", PROJECT]) == 0
    captured = capsys.readouterr()
    assert "over cap" in captured.err
    assert "over cap" not in captured.out


def test_module_agent_cannot_found_ratified(tmp_checkpoint_dir):
    with pytest.raises(refutations.RefutationError, match="human channel"):
        _rule(ratified=True)  # channel defaults to cli-agent


def test_dry_run_warns_about_active_rulings(tmp_checkpoint_dir, _tty,
                                            capsys):
    from daimon_briefing import store
    ruling_id = _rule(channel="cli-tty", ratified=True)
    store.write_checkpoint("S1", {
        "session_id": "S1", "created": "2026-07-01T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": "unrelated", "trust": "inferred"}]},
    }, project_dir=PROJECT, writer=Writer.HUMAN)
    rc = cli.main(["forget", "internal numbers never appear in public posts",
                   "--dry-run", "--project", PROJECT])
    assert rc == 0
    assert "removes ACTIVE ruling" in capsys.readouterr().out
    assert refutations.get(ruling_id, project_dir=PROJECT) is not None


# --- #860: the post-write re-read ------------------------------------------
#
# Every ruling verb that WRITES then re-reads the record to render it. The
# lookup verbs (show, and the pre-write guards) already check for absence,
# because a user-supplied id may name nothing. The write verbs did not, and
# the reason is a reasonable one: the record was written a moment earlier, so
# it must be there.
#
# It must be there unless a competing writer removes it in between, which is
# the window #857 confirmed reachable in the request ledger. In that window
# the write SUCCEEDED and only the render could not resolve, so the command
# has to report that rather than dying on a None.


def _vanishes_after_the_write(monkeypatch, write_name):
    """Model a competing writer between a verb's write and its own re-read.

    Sharper than a call counter: it is pinned to the write actually
    completing, so it stays faithful no matter how many reads a given verb
    makes on its way there.
    """
    real_write = getattr(refutations, write_name)
    real_get = refutations.get
    state = {"written": False}

    def wrapped_write(*args, **kwargs):
        out = real_write(*args, **kwargs)
        state["written"] = True
        return out

    def wrapped_get(*args, **kwargs):
        return None if state["written"] else real_get(*args, **kwargs)

    monkeypatch.setattr(refutations, write_name, wrapped_write)
    monkeypatch.setattr(refutations, "get", wrapped_get)
    return state


_RULING_WRITE_VERBS = [
    ("propose", "assert_ruling", [
        "ruling", "propose", "--subject", "public posts",
        "--verdict", "internal numbers never appear in public posts",
        "--scope", "publishing", "--evidence", "issue:693", "--by", "agent"]),
    ("ratify", "ratify", ["ruling", "ratify", "RULING_ID"]),
    ("revise", "revise", [
        "ruling", "revise", "RULING_ID",
        "--verdict", "internal numbers never ship in public posts",
        "--evidence", "issue:693"]),
    ("retire", "retire", ["ruling", "retire", "RULING_ID"]),
]


@pytest.mark.parametrize("verb,write_name,argv", _RULING_WRITE_VERBS,
                         ids=[v[0] for v in _RULING_WRITE_VERBS])
@pytest.mark.parametrize("as_json", [False, True], ids=["text", "json"])
def test_cli_ruling_write_verbs_survive_the_record_vanishing(
        verb, write_name, argv, as_json, tmp_checkpoint_dir, _tty,
        monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    # `propose` CREATES; pre-seeding the same subject/scope would collide and
    # the verb would refuse before writing anything, which the `written`
    # assertion below catches rather than letting the test pass vacuously.
    ruling_id = ("" if verb == "propose"
                 else _rule(ratified=(verb in {"revise", "retire"}),
                            channel=("cli-tty" if verb in {"revise", "retire"}
                                     else "cli-agent")))
    capsys.readouterr()

    state = _vanishes_after_the_write(monkeypatch, write_name)
    args = [ruling_id if a == "RULING_ID" else a for a in argv]
    args += ["--project", PROJECT]
    if as_json:
        args.append("--json")

    rc = cli.main(args)

    assert state["written"], "the write never ran, so this proves nothing"
    assert rc == 0
    out = capsys.readouterr().out
    assert "Traceback" not in out
    assert out.strip(), "a vanished record must still report what happened"


# ---- #927: the in-process host surface, pinned ----


def test_a_library_side_signed_ratification_activates_and_says_so(tmp_checkpoint_dir):
    """A host that verified an operator out of band writes the record itself
    through the library, never through a CLI flag. The rendered tier is the
    honest part: "ratified (signed)", never "human-ratified" unqualified."""
    rid = _rule(anchors=["chat:user:123"])
    refutations.ratify(rid, channel="signed", note="operator role verified",
                       project_dir=PROJECT)
    (row,) = refutations.listing(states={"active"}, polarity="ruling",
                                 project_dir=PROJECT)
    assert row["refutation_id"] == rid
    assert row["activation_channel"] == "signed"
    assert row["activation"] == "ratified (signed)"
    assert "human-ratified" not in row["activation"]


def test_a_ui_ratification_is_a_human_channel_too(tmp_checkpoint_dir):
    rid = _rule()
    refutations.ratify(rid, channel="ui", project_dir=PROJECT)
    (row,) = refutations.listing(states={"active"}, polarity="ruling",
                                 project_dir=PROJECT)
    assert row["activation"] == "ratified (ui)"


def test_an_unmapped_channel_name_is_refused_at_ratify(tmp_checkpoint_dir):
    """Authority is derived from the channel the caller observed and only the
    mapped names count; a host cannot invent a human channel by naming one."""
    rid = _rule()
    with pytest.raises(refutations.RefutationError, match="requires a human channel"):
        refutations.ratify(rid, channel="chat-admin", project_dir=PROJECT)
    assert refutations.get(rid, project_dir=PROJECT)["state"] == "candidate"


def test_active_rulings_carries_the_anchors_a_host_matches_on(tmp_checkpoint_dir):
    from daimon_briefing import briefing
    rid = _rule(anchors=["chat:user:123", "chat:channel:9"])
    refutations.ratify(rid, channel="signed", project_dir=PROJECT)
    (row,) = briefing.active_rulings(PROJECT)
    assert row["refutation_id"] == rid
    assert row["anchors"] == ["chat:user:123", "chat:channel:9"]
    assert row["verdict"] == "internal numbers never appear in public posts"


# ---- #940: what a host may rely on, and where a change becomes visible ----

# The keys the CLI reference promises a host process can read. The doc says
# them in PROSE, because the reader-facing vocabulary gate is line-level and
# rejects one of these names outright (scar 0069). So this list is the
# machine-checkable half of that promise: rename or drop a key here and the
# published contract is broken, whatever the page still says.
DOCUMENTED_HOST_KEYS = frozenset({
    "refutation_id", "state", "subject", "scope", "anchors",
    "activation", "activation_channel", "evidence", "verdict",
})


def test_listing_carries_every_key_the_reference_promises(tmp_checkpoint_dir):
    rid = _rule(anchors=["chat:user:123"])
    refutations.ratify(rid, channel="signed", project_dir=PROJECT)
    (row,) = refutations.listing(states={"active"}, polarity="ruling",
                                 project_dir=PROJECT)
    assert DOCUMENTED_HOST_KEYS <= row.keys(), \
        DOCUMENTED_HOST_KEYS - row.keys()


def test_active_rulings_carries_them_too(tmp_checkpoint_dir):
    """The reference tells a host these two readers agree. If they diverge, a
    host that switched readers on our advice would silently read fewer fields
    rather than fail."""
    from daimon_briefing import briefing
    rid = _rule()
    refutations.ratify(rid, channel="signed", project_dir=PROJECT)
    (row,) = briefing.active_rulings(PROJECT)
    assert DOCUMENTED_HOST_KEYS <= row.keys(), \
        DOCUMENTED_HOST_KEYS - row.keys()


def test_the_reference_states_where_a_change_to_this_surface_shows_up(
        tmp_checkpoint_dir):
    """daimon is pre-1.0 with bump-minor-pre-major, so a break ships as a
    MINOR release and the version number alone will not warn anyone. The
    promise we can keep is that the change is VISIBLE, so the page must keep
    saying where. Both language mirrors, because a host reading the Spanish
    page is owed the same warning."""
    root = Path(__file__).parent.parent.parent
    pages = [
        root / "website/docs/reference/cli/index.md",
        root / ("website/i18n/es/docusaurus-plugin-content-docs"
                "/current/reference/cli/index.md"),
    ]
    for page in pages:
        text = page.read_text(encoding="utf-8")
        assert "CHANGELOG.md" in text, f"{page} stopped naming the changelog"
        assert "1.0" in text, f"{page} stopped saying daimon is pre-1.0"


def test_the_reference_names_the_resolver_a_host_shares_with_the_cli(
        tmp_checkpoint_dir):
    """#948: a host passing `project_dir` gets the CLI's resolution, and the
    page has to say so, or a host standing in a subdirectory writes a bucket
    its own `daimon ruling list` never reads. Both language mirrors, because a
    host reading the Spanish page is owed the same contract."""
    root = Path(__file__).parent.parent.parent
    pages = [
        root / "website/docs/reference/python-api.md",
        root / ("website/i18n/es/docusaurus-plugin-content-docs"
                "/current/reference/python-api.md"),
    ]
    for page in pages:
        text = page.read_text(encoding="utf-8")
        assert "resolve_project_dir" in text, \
            f"{page} stopped naming the shared resolver"
        assert "git" in text, f"{page} stopped saying where a path resolves to"


def test_the_reference_names_all_four_rulings_read_states(tmp_checkpoint_dir):
    """#962: `rulings_read`'s four states are pinned prose, not just code —
    a host reading either language page must see every state name it can
    get back, or one of them can drift silently out of the doc."""
    root = Path(__file__).parent.parent.parent
    pages = [
        root / "website/docs/reference/python-api.md",
        root / ("website/i18n/es/docusaurus-plugin-content-docs"
                "/current/reference/python-api.md"),
    ]
    states = ('"unresolved"', '"no-bucket"', '"unreadable"', '"read"')
    for page in pages:
        text = page.read_text(encoding="utf-8")
        assert "rulings_read" in text, f"{page} dropped the sibling reader"
        for state in states:
            assert state in text, f"{page} is missing state {state}"


def _check(**overrides):
    values = {
        "match": r"\bgh (pr|issue|release) (create|edit|comment)\b",
        "body": "#!/bin/sh\nrg -q -- '\\u2014' \"$DAIMON_CHECK_SUBJECT\" && exit 1\nexit 0\n",
    }
    values.update(overrides)
    return values


def test_check_validator_computes_sha_over_the_stored_body():
    out = refutations._check(_check())
    assert out["intent"] == "warn"
    assert out["sha256"] == hashlib.sha256(
        out["body"].encode("utf-8")).hexdigest()
    assert set(out) == {"match", "intent", "body", "sha256"}


def test_check_validator_returns_none_for_none():
    assert refutations._check(None) is None


def test_check_validator_ignores_a_caller_supplied_sha():
    out = refutations._check({**_check(), "sha256": "deadbeef"})
    assert out["sha256"] != "deadbeef"


@pytest.mark.parametrize("body", [
    "~/.claude/voicegate.sh",
    "/usr/local/bin/gate",
    "./scripts/gate.sh",
])
def test_check_body_that_is_a_path_is_refused(body):
    with pytest.raises(refutations.RefutationError, match="must be the script"):
        refutations._check(_check(body=body))


def test_check_body_over_cap_is_refused():
    with pytest.raises(refutations.RefutationError, match="8192"):
        refutations._check(_check(body="x" * (refutations._MAX_CHECK_BODY + 1)))


_SECRET_BODY = (
    "grep -q 'AKIAIOSFODNN7EXAMPLE' \"$DAIMON_CHECK_SUBJECT\" && exit 1\n"
    "exit 0\n")


def test_the_secret_shaped_body_this_module_uses_really_does_redact():
    """Guards the two refusal tests below: if redact ever stops catching this
    shape they must fail loudly, not pass because nothing was detected."""
    scrubbed, counts = redact.redact_text(_SECRET_BODY)
    assert scrubbed != _SECRET_BODY
    assert counts


def test_check_body_with_a_secret_literal_is_refused():
    with pytest.raises(refutations.RefutationError, match="secret-shaped"):
        refutations._check(_check(body=_SECRET_BODY))


def test_check_match_with_a_secret_literal_is_refused():
    with pytest.raises(refutations.RefutationError, match="secret-shaped"):
        refutations._check(_check(match="AKIAIOSFODNN7EXAMPLE"))


def test_check_match_is_stored_stripped():
    out = refutations._check(_check(match="  gh pr create  "))
    assert out["match"] == "gh pr create"


def test_check_body_is_stored_exactly_as_given():
    body = "#!/bin/sh\n  echo   spaced\nexit 0\n"
    out = refutations._check(_check(body=body))
    assert out["body"] == body


def test_check_match_must_compile():
    with pytest.raises(refutations.RefutationError, match="not a valid regex"):
        refutations._check(_check(match="gh (pr"))


def test_check_match_over_cap_is_refused():
    with pytest.raises(refutations.RefutationError, match="200"):
        refutations._check(_check(match="a" * (refutations._MAX_CHECK_MATCH + 1)))


def test_check_intent_outside_the_set_is_refused():
    with pytest.raises(refutations.RefutationError, match="intent"):
        refutations._check(_check(intent="block"))


def test_check_requires_both_match_and_body():
    with pytest.raises(refutations.RefutationError, match="match"):
        refutations._check({"body": "exit 0\n"})
    with pytest.raises(refutations.RefutationError, match="body"):
        refutations._check({"match": "gh"})


def test_candidate_check_lifecycle_is_proposed(tmp_checkpoint_dir):
    ruling_id = _rule(check=_check())
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["check"]["match"] == _check()["match"]
    assert record["check"]["sha256"]
    assert record["check_lifecycle"] == "proposed"


def test_ruling_without_check_has_no_lifecycle_key(tmp_checkpoint_dir):
    ruling_id = _rule()
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert "check" not in record
    assert "check_lifecycle" not in record


def test_human_founding_with_ratify_arms_the_check(tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True, check=_check())
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "active"
    assert record["check_lifecycle"] == "armed"


def test_agent_revise_of_a_candidate_replaces_the_check(tmp_checkpoint_dir):
    ruling_id = _rule(check=_check())
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:943"],
        check=_check(body="exit 0\n"), project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["check"]["body"] == "exit 0\n"
    assert record["check_lifecycle"] == "proposed"


def test_agent_revise_of_an_active_ruling_leaves_the_armed_check(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True, check=_check())
    armed_sha = refutations.get(ruling_id, project_dir=PROJECT)["check"]["sha256"]
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:943"],
        check=_check(body="exit 0\n"), project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["check"]["sha256"] == armed_sha
    assert record["check_lifecycle"] == "armed"
    assert record["revision_proposed"]["check"]["body"] == "exit 0\n"


def test_human_revise_of_an_active_ruling_replaces_and_stays_armed(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True, check=_check())
    refutations.revise(
        ruling_id, channel="cli-tty", evidence=["issue:943"],
        check=_check(body="exit 0\n"), project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "active"
    assert record["check"]["body"] == "exit 0\n"
    assert record["check_lifecycle"] == "armed"


def test_human_in_process_revise_arms_the_supplied_check_without_a_pin(
        tmp_checkpoint_dir):
    """#943: pinning the in-process contract. `ratify` binds a check to the
    hash the ceremony DISPLAYED because the human is confirming content
    someone else wrote. An in-process human channel supplied the body in the
    same call, so there is no display-then-swap window to close and no pin to
    demand: it arms as given, and the host owns that confirmation."""
    ruling_id = _rule(channel="cli-tty", ratified=True, check=_check())
    refutations.revise(
        ruling_id, channel="signed", evidence=["issue:943"],
        check=_check(body="exit 0\n"), project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "active"
    assert record["check"]["body"] == "exit 0\n"
    assert record["check_lifecycle"] == "armed"


def test_retired_ruling_check_is_disarmed(tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True, check=_check())
    refutations.retire(ruling_id, channel="cli-tty", project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["check_lifecycle"] == "disarmed"


def test_revise_with_only_a_check_is_a_change(tmp_checkpoint_dir):
    ruling_id = _rule()
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:943"],
        check=_check(), project_dir=PROJECT)
    assert refutations.get(ruling_id, project_dir=PROJECT)["check_lifecycle"] == "proposed"


def test_revise_refuses_a_check_on_a_refutation(tmp_checkpoint_dir):
    ref_id = _refute()
    before = refutations.get(ref_id, project_dir=PROJECT)
    with pytest.raises(refutations.RefutationError, match="only a ruling"):
        refutations.revise(
            ref_id, channel="cli-agent", evidence=["issue:943"],
            check=_check(), project_dir=PROJECT)
    after = refutations.get(ref_id, project_dir=PROJECT)
    assert after["revision"] == before["revision"]
    assert "check" not in after


def test_ratify_pinned_to_the_current_check_hash_activates(tmp_checkpoint_dir):
    ruling_id = _rule(check=_check())
    sha = refutations.get(ruling_id, project_dir=PROJECT)["check"]["sha256"]
    refutations.ratify(ruling_id, channel="cli-tty", check_sha256=sha,
                       project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "active"
    assert record["check_lifecycle"] == "armed"


def test_ratify_pinned_to_a_stale_check_hash_is_inert(tmp_checkpoint_dir):
    ruling_id = _rule(check=_check())
    stale = refutations.get(ruling_id, project_dir=PROJECT)["check"]["sha256"]
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:943"],
        check=_check(body="rm -rf / # never\n"), project_dir=PROJECT)
    refutations.ratify(ruling_id, channel="cli-tty", check_sha256=stale,
                       project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "candidate"
    assert record["check_lifecycle"] == "proposed"


def test_ratify_without_a_pin_is_inert_when_the_record_carries_a_check(
        tmp_checkpoint_dir):
    ruling_id = _rule(check=_check())
    refutations.ratify(ruling_id, channel="cli-tty", project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "candidate"
    assert record["check_lifecycle"] == "proposed"


def test_ratify_without_a_pin_still_activates_a_ruling_with_no_check(
        tmp_checkpoint_dir):
    ruling_id = _rule()
    refutations.ratify(ruling_id, channel="cli-tty", project_dir=PROJECT)
    assert refutations.get(ruling_id, project_dir=PROJECT)["state"] == "active"


def test_unbound_ratify_does_not_reset_the_proposal_cap_on_a_checked_ruling(
        tmp_checkpoint_dir):
    """#943: the containment half of the unbound-ratify gate. A ratify row
    with NO pin is inert on a ruling that carries a check, and an inert row
    must not hand back a proposal slot — the adversary controls when it
    happens, by adding the check during the confirm window."""
    ruling_id = _rule(channel="cli-tty", ratified=True, check=_check())
    for i in range(3):
        refutations.revise(
            ruling_id, channel="cli-agent", evidence=["issue:943"],
            check=_check(body=f"exit 0 # {i}\n"), project_dir=PROJECT)
    with pytest.raises(refutations.RefutationError, match="open"):
        refutations.revise(
            ruling_id, channel="cli-agent", evidence=["issue:943"],
            check=_check(body="exit 0 # 3\n"), project_dir=PROJECT)
    refutations.ratify(ruling_id, channel="cli-tty", project_dir=PROJECT)
    with pytest.raises(refutations.RefutationError, match="open"):
        refutations.revise(
            ruling_id, channel="cli-agent", evidence=["issue:943"],
            check=_check(body="exit 0 # 4\n"), project_dir=PROJECT)


def test_unbound_ratify_still_resets_the_proposal_cap_with_no_check(
        tmp_checkpoint_dir):
    """The silent half: with no check on the record an unbound ratify is a
    real human verdict, so it still clears the counter."""
    ruling_id = _rule(channel="cli-tty", ratified=True)
    for i in range(3):
        refutations.revise(
            ruling_id, channel="cli-agent", evidence=["issue:943"],
            verdict=f"internal numbers never appear in posts {i}",
            project_dir=PROJECT)
    with pytest.raises(refutations.RefutationError, match="open"):
        refutations.revise(
            ruling_id, channel="cli-agent", evidence=["issue:943"],
            verdict="internal numbers never appear in posts 3",
            project_dir=PROJECT)
    refutations.ratify(ruling_id, channel="cli-tty", project_dir=PROJECT)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:943"],
        verdict="internal numbers never appear in posts 4",
        project_dir=PROJECT)


def test_stale_check_pin_ratify_does_not_reset_the_proposal_cap(tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True, check=_check())
    # Create three revision-proposed rows
    for i in range(3):
        refutations.revise(
            ruling_id, channel="cli-agent", evidence=["issue:943"],
            check=_check(body=f"exit 0 # {i}\n"), project_dir=PROJECT)
    # Fourth revision should fail (cap reached)
    with pytest.raises(refutations.RefutationError, match="open"):
        refutations.revise(
            ruling_id, channel="cli-agent", evidence=["issue:943"],
            check=_check(body="exit 0 # 3\n"), project_dir=PROJECT)
    # Apply a stale check pin (fold-inert because it doesn't match current check)
    refutations.ratify(ruling_id, channel="cli-tty", check_sha256="0" * 64,
                       project_dir=PROJECT)
    # Fourth revision should STILL fail (stale pin doesn't reset cap)
    with pytest.raises(refutations.RefutationError, match="open"):
        refutations.revise(
            ruling_id, channel="cli-agent", evidence=["issue:943"],
            check=_check(body="exit 0 # 4\n"), project_dir=PROJECT)


def test_check_validator_refuses_a_non_object():
    with pytest.raises(refutations.RefutationError, match="must be an object"):
        refutations._check("exit 0")


# ---- #943 slice 2: a body that reaches outside itself ---------------------
#
# The slice 1 refusal above catches a body that IS a bare path. A multi-line
# body that merely CALLS one passes it, and the check then travels to another
# machine as a script whose real content is a file that is not there. The
# runner sees that as exit 127, which is honest but late: the ruling was
# already ratified and every host reports unresolved forever.


@pytest.mark.parametrize("body", [
    "#!/bin/sh\nsh ~/.claude/voicegate.sh \"$DAIMON_CHECK_SUBJECT\"\n",
    "#!/bin/sh\nexec $HOME/gate \"$DAIMON_CHECK_SUBJECT\"\n",
    "#!/bin/sh\n. /Users/someone/lib/rules.sh\nexit 0\n",
    "#!/bin/sh\n/home/someone/gate || exit 1\n",
    "#!/bin/sh\ntest -f /root/allowlist && exit 0\nexit 1\n",
    "#!/bin/sh\nexit 0  # see ~/notes/why.md\n",
])
def test_a_check_body_line_reaching_a_host_local_root_is_refused(body):
    with pytest.raises(refutations.RefutationError,
                       match="host-local path"):
        refutations._check(_check(body=body))


@pytest.mark.parametrize("body", [
    "#!/bin/sh\nsh ./scripts/gate.sh \"$DAIMON_CHECK_SUBJECT\"\nexit 0\n",
    "#!/bin/sh\ngrep -q FORBIDDEN \"$DAIMON_CHECK_SUBJECT\" && exit 1\nexit 0\n",
    "#!/bin/sh\ntest -x /usr/bin/grep || exit 0\nexit 0\n",
    "#!/bin/sh\necho \"$DAIMON_CHECK_COMMAND\" | grep -q gh && exit 1\nexit 0\n",
    "#!/bin/sh\nmktemp -d /tmp/check.XXXX >/dev/null\nexit 0\n",
])
def test_a_body_that_stays_inside_itself_is_accepted(body):
    assert refutations._check(_check(body=body))["body"] == body


def test_the_refusal_names_the_line_it_found(_capture=None):
    """A body is up to 8192 bytes. "somewhere in here" is not a fix."""
    body = "#!/bin/sh\nexit 0\nsh ~/gate.sh\n"
    with pytest.raises(refutations.RefutationError) as excinfo:
        refutations._check(_check(body=body))
    assert "line 3" in str(excinfo.value)


def test_the_single_token_path_refusal_still_says_what_it_always_said():
    """The two rules overlap and the older, more specific one must win: a
    bare path gets the message that explains what a body IS."""
    with pytest.raises(refutations.RefutationError, match="must be the script"):
        refutations._check(_check(body="~/.claude/voicegate.sh"))


# ---- #961 slice 4: request_policy, the ruling hook ------------------------
#
# A ruling may carry a `request_policy`, permission for another project's
# agent to record `accept` on a `work` ask this project owes it. Same
# doctrine as `check` (#943): validated on the way in, stored on the
# founding row, pinned at ratify by `policy_sha256`, gated in the fold
# identically. The consuming side (requests.fold's widened exception,
# requests.accept's write boundary) is covered in test_requests.py; this
# section is the refutations-ledger half — validation, storage, the pin,
# and refutations.active_request_policies.


def _policy(**overrides):
    values = {"sender": "p-sender", "kind": "work", "verb": "accept",
             "by": "agent"}
    values.update(overrides)
    return values


def test_policy_validator_accepts_the_documented_shape():
    out = refutations._policy(_policy())
    assert out["sender"] == "p-sender"
    assert out["kind"] == "work"
    assert out["verb"] == "accept"
    assert out["by"] == "agent"
    assert len(out["sha256"]) == 64


def test_policy_validator_accepts_kind_info_as_a_no_op_shape():
    """#961 slice 4 design decision: info is a genuine, if inert, policy —
    refused nowhere, since it can never be the thing that authorizes an
    accept (an info ask needs no ruling in the first place)."""
    out = refutations._policy(_policy(kind="info"))
    assert out["kind"] == "info"


def test_policy_validator_returns_none_for_none():
    assert refutations._policy(None) is None


def test_policy_validator_refuses_a_non_object():
    with pytest.raises(refutations.RefutationError, match="must be an object"):
        refutations._policy("sender=p-sender")


@pytest.mark.parametrize("missing", ["sender", "kind", "verb", "by"])
def test_policy_validator_refuses_a_missing_key(missing):
    values = _policy()
    del values[missing]
    with pytest.raises(refutations.RefutationError, match="missing"):
        refutations._policy(values)


def test_policy_validator_refuses_an_extra_key():
    with pytest.raises(refutations.RefutationError, match="unexpected"):
        refutations._policy(_policy(extra="nope"))


def test_policy_validator_refuses_a_wildcard_sender():
    """Slice 4's own binding answer: sender="*" is not permitted."""
    with pytest.raises(refutations.RefutationError, match="wildcard"):
        refutations._policy(_policy(sender="*"))


def test_policy_validator_refuses_an_empty_sender():
    with pytest.raises(refutations.RefutationError, match="bucket slug"):
        refutations._policy(_policy(sender=""))


def test_policy_validator_refuses_an_unknown_kind():
    with pytest.raises(refutations.RefutationError, match="kind"):
        refutations._policy(_policy(kind="everything"))


def test_policy_validator_refuses_an_unknown_verb():
    with pytest.raises(refutations.RefutationError, match="verb"):
        refutations._policy(_policy(verb="reject"))


def test_policy_validator_refuses_an_unknown_by():
    with pytest.raises(refutations.RefutationError, match="by"):
        refutations._policy(_policy(by="human"))


def test_policy_validator_hash_is_stable_for_the_same_four_fields():
    a = refutations._policy(_policy())
    b = refutations._policy(_policy())
    assert a["sha256"] == b["sha256"]


def test_policy_validator_hash_changes_with_sender():
    a = refutations._policy(_policy())
    b = refutations._policy(_policy(sender="p-other"))
    assert a["sha256"] != b["sha256"]


def test_assert_ruling_stores_the_request_policy_on_the_founding_row(
        tmp_checkpoint_dir):
    ruling_id = _rule(request_policy=_policy())
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["request_policy"]["sender"] == "p-sender"
    assert record["state"] == "candidate"


def test_assert_refutation_never_carries_a_request_policy():
    """Only `assert_ruling` takes the kwarg; `assert_refutation` has no
    parameter for it at all, so passing one is a TypeError, not a silent
    drop — the same posture `check` already holds for refutations."""
    with pytest.raises(TypeError):
        refutations.assert_refutation(
            subject="x", verdict="y", scope="z", evidence=["issue:961"],
            channel="cli-agent", request_policy=_policy(),
            project_dir=PROJECT)


def test_revise_refuses_a_request_policy_on_a_refutation(tmp_checkpoint_dir):
    ref_id = _refute()
    before = refutations.get(ref_id, project_dir=PROJECT)
    with pytest.raises(refutations.RefutationError, match="only a ruling"):
        refutations.revise(
            ref_id, channel="cli-agent", evidence=["issue:961"],
            request_policy=_policy(), project_dir=PROJECT)
    after = refutations.get(ref_id, project_dir=PROJECT)
    assert after["revision"] == before["revision"]
    assert "request_policy" not in after


def test_revise_with_only_a_request_policy_is_a_change(tmp_checkpoint_dir):
    ruling_id = _rule()
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:961"],
        request_policy=_policy(), project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["request_policy"]["sender"] == "p-sender"


def test_revise_refuses_both_setting_and_clearing_request_policy(
        tmp_checkpoint_dir):
    ruling_id = _rule(request_policy=_policy())
    with pytest.raises(refutations.RefutationError, match="cannot both"):
        refutations.revise(
            ruling_id, channel="cli-agent", evidence=["issue:961"],
            request_policy=_policy(sender="p-other"),
            clear_request_policy=True, project_dir=PROJECT)


def test_clear_request_policy_writes_an_explicit_null(tmp_checkpoint_dir):
    """#961 slice 4: presence, not truthiness — the fold must be able to
    tell "revised, policy removed" apart from "revised, policy untouched"."""
    ruling_id = _rule(channel="cli-tty", ratified=True, request_policy=_policy())
    refutations.revise(
        ruling_id, channel="cli-tty", evidence=["issue:961"],
        clear_request_policy=True, project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["request_policy"] is None


def test_an_ordinary_revise_leaves_request_policy_untouched(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True, request_policy=_policy())
    refutations.revise(
        ruling_id, channel="cli-tty", evidence=["issue:961"],
        verdict="a different verdict text", project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["request_policy"]["sender"] == "p-sender"


def test_ratify_pinned_to_the_current_policy_hash_activates(
        tmp_checkpoint_dir):
    ruling_id = _rule(request_policy=_policy())
    sha = refutations.get(ruling_id, project_dir=PROJECT)["request_policy"]["sha256"]
    refutations.ratify(ruling_id, channel="cli-tty", policy_sha256=sha,
                       project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "active"


def test_ratify_pinned_to_a_stale_policy_hash_is_inert(tmp_checkpoint_dir):
    ruling_id = _rule(request_policy=_policy())
    stale = refutations.get(ruling_id, project_dir=PROJECT)["request_policy"]["sha256"]
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:961"],
        request_policy=_policy(sender="p-other"), project_dir=PROJECT)
    refutations.ratify(ruling_id, channel="cli-tty", policy_sha256=stale,
                       project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "candidate"


def test_ratify_without_a_pin_is_inert_when_the_record_carries_a_policy(
        tmp_checkpoint_dir):
    ruling_id = _rule(request_policy=_policy())
    refutations.ratify(ruling_id, channel="cli-tty", project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "candidate"


def test_ratify_without_a_pin_still_activates_a_ruling_with_no_policy(
        tmp_checkpoint_dir):
    ruling_id = _rule()
    refutations.ratify(ruling_id, channel="cli-tty", project_dir=PROJECT)
    assert refutations.get(ruling_id, project_dir=PROJECT)["state"] == "active"


def test_human_in_process_revise_arms_the_supplied_policy_without_a_pin(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True, request_policy=_policy())
    refutations.revise(
        ruling_id, channel="signed", evidence=["issue:961"],
        request_policy=_policy(sender="p-other"), project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "active"
    assert record["request_policy"]["sender"] == "p-other"


def test_policy_carrying_proposal_is_visible_on_the_record(tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:961"],
        request_policy=_policy(), project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["revision_proposed"]["request_policy"]["sender"] == "p-sender"
    # The active record's own policy is untouched by an agent proposal.
    assert record.get("request_policy") is None


def test_a_policy_ruling_counts_against_the_ruling_cap(tmp_checkpoint_dir,
                                                        monkeypatch):
    monkeypatch.setattr(config, "ruling_cap", lambda: 1)
    _rule(channel="cli-tty", ratified=True, request_policy=_policy(),
         subject="first")
    with pytest.raises(refutations.RefutationError, match="cap"):
        _rule(channel="cli-tty", ratified=True, subject="second",
             verdict="a different verdict")


# ---- refutations.active_request_policies -----------------------------------


def test_active_request_policies_returns_empty_with_no_rulings(
        tmp_checkpoint_dir):
    assert refutations.active_request_policies(project_dir=PROJECT) == frozenset()


def test_active_request_policies_returns_an_active_pinned_grant(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True, request_policy=_policy())
    sha = refutations.get(ruling_id, project_dir=PROJECT)["request_policy"]["sha256"]
    out = refutations.active_request_policies(project_dir=PROJECT)
    # #961 slice 5: `_policy_tuple` widened by one field (`to`, index 1,
    # `""` on every `verb=accept` grant).
    assert ("p-sender", "", "work", "accept", "agent", ruling_id, sha) in out


def test_active_request_policies_excludes_a_candidate_ruling(
        tmp_checkpoint_dir):
    _rule(request_policy=_policy())  # never ratified
    assert refutations.active_request_policies(project_dir=PROJECT) == frozenset()


def test_active_request_policies_excludes_an_overturned_ruling(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True, request_policy=_policy())
    refutations.retire(ruling_id, channel="cli-tty", project_dir=PROJECT)
    assert refutations.active_request_policies(project_dir=PROJECT) == frozenset()


def test_active_request_policies_excludes_a_ruling_with_no_policy(
        tmp_checkpoint_dir):
    _rule(channel="cli-tty", ratified=True)
    assert refutations.active_request_policies(project_dir=PROJECT) == frozenset()


def test_active_request_policies_is_fail_open_on_an_unreadable_ledger(
        tmp_checkpoint_dir, monkeypatch):
    """Mirrors briefing.active_rulings' own fail-open posture (#940): an
    unreadable ruling ledger must read as NO policy, never raise."""
    monkeypatch.setattr(refutations, "records",
                        lambda project_dir=None: (_ for _ in ()).throw(
                            OSError("simulated ledger failure")))
    assert refutations.active_request_policies(project_dir=PROJECT) == frozenset()


# ---- refutations.request_policy_history: order-aware intervals -----------
#
# `active_request_policies` answers "what is granted right now" (the write
# boundary's question). `request_policy_history` answers a different one:
# "was this grant active AT A GIVEN ORDER" — the question requests.fold's
# own re-check of an already-landed accepted row asks, so a decision that
# already landed while a ruling was active survives that ruling's later
# overturn, while a row forged AFTER the fact with a CURRENT order cannot
# reach back into a window that already closed.


def test_request_policy_history_returns_an_open_interval_for_an_active_grant(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True, request_policy=_policy())
    sha = refutations.get(ruling_id, project_dir=PROJECT)["request_policy"]["sha256"]
    out = refutations.request_policy_history(project_dir=PROJECT)
    assert len(out) == 1
    entry = next(iter(out))
    # #961 slice 5: `_policy_tuple` widened by one field (`to`, inserted
    # after `sender`) — a `verb=accept` grant carries `to == ""`.
    sender, to, kind, verb, by, rid, entry_sha, since, until = entry
    assert (sender, to, kind, verb, by, rid, entry_sha) == (
        "p-sender", "", "work", "accept", "agent", ruling_id, sha)
    assert since is not None
    assert until is None  # still open


def test_request_policy_history_closes_the_interval_on_overturn(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True, request_policy=_policy())
    refutations.retire(ruling_id, channel="cli-tty", project_dir=PROJECT)
    out = refutations.request_policy_history(project_dir=PROJECT)
    assert len(out) == 1
    entry = next(iter(out))
    # #961 slice 5: since/until shifted from indices 6/7 to 7/8 by the `to`
    # field inserted at index 1.
    assert entry[7] is not None and entry[8] is not None  # since, until
    assert entry[7] < entry[8]


def test_request_policy_history_opens_a_second_interval_on_a_narrower_revise(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True, request_policy=_policy())
    refutations.revise(
        ruling_id, channel="signed", evidence=["issue:961"],
        request_policy=_policy(sender="p-other"), project_dir=PROJECT)
    out = refutations.request_policy_history(project_dir=PROJECT)
    # #961 slice 5: `until` shifted from index 7 to 8; `sender` stays at 0.
    senders_and_until = {(e[0], e[8]) for e in out}
    # The original grant's interval CLOSED (until is not None); the new
    # grant's interval is OPEN (until is None) — two distinct facts, both
    # kept, neither erased.
    assert ("p-sender", None) not in senders_and_until
    closed = [e for e in out if e[0] == "p-sender"]
    assert len(closed) == 1 and closed[0][8] is not None
    opened = [e for e in out if e[0] == "p-other"]
    assert len(opened) == 1 and opened[0][8] is None


def test_request_policy_history_a_candidate_ruling_contributes_no_interval(
        tmp_checkpoint_dir):
    _rule(request_policy=_policy())  # never ratified
    assert refutations.request_policy_history(project_dir=PROJECT) == frozenset()


def test_request_policy_history_is_fail_open_on_an_unreadable_ledger(
        tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setattr(refutations, "events",
                        lambda project_dir=None, **kw: (_ for _ in ()).throw(
                            OSError("simulated ledger failure")))
    assert refutations.request_policy_history(project_dir=PROJECT) == frozenset()


def test_request_policy_history_and_order_share_one_clock(tmp_checkpoint_dir):
    """The interval check's own precondition: both ledgers stamp `order`
    from `time.time_ns()` (or an explicit `now_ns` in the same unit), so a
    request row's `order` is directly comparable against a ruling's
    activation window with no conversion. Pinned as a fact, not assumed."""
    import time as _time
    before = _time.time_ns()
    ruling_id = _rule(channel="cli-tty", ratified=True, request_policy=_policy())
    after = _time.time_ns()
    row = next(r for r in refutations.events(project_dir=PROJECT)
              if r.get("refutation_id") == ruling_id and r.get("event") == "ruled")
    assert before <= row["order"] <= after


# ---- #961 slice 4 review round 2 (H3): request_policy_history scan cost --
#
# A first build called `fold(prefix)` — a fresh re-fold of every row seen so
# far — once per row: O(n^2) in the ledger's own row count. Measured at
# 425ms for 200 rows across 25 buckets on the fleet read path
# (`pending.foreign_counts`, see test_requests_scan_cost.py's own budget
# test) against a 150ms budget. `_fold_row` factored out of `fold` lets this
# maintain ONE running fold across the ordered pass instead, O(n).


_POLICY_ROWS = 199  # + the founding `ruled` row itself = 200 total rows


def test_request_policy_history_folds_each_ledger_row_once(
        tmp_checkpoint_dir, monkeypatch, capsys):
    """Pinned by COUNTING fold steps, not by the clock. The resolver applies
    `_fold_row` exactly once per ledger row: n = 200 steps. The quadratic
    build re-folded every prefix, n(n+1)/2 = 20,100 steps, a gap no runner
    speed can blur. The wall-clock budget this test used to hold (150ms)
    measured 453ms on a loaded CI runner against the same bytes."""
    import time as _time
    ruling_id = _rule(channel="cli-tty", ratified=True, request_policy=_policy())
    for i in range(_POLICY_ROWS):
        sender = "p-scan-a" if i % 2 == 0 else "p-scan-b"
        refutations.revise(
            ruling_id, channel="signed", evidence=["issue:961"],
            request_policy=_policy(sender=sender), ratified=True,
            project_dir=PROJECT)
    rows = _POLICY_ROWS + 1
    assert len(refutations.events(project_dir=PROJECT)) == rows

    real_fold_row = refutations._fold_row
    steps = {"n": 0}

    def counting_fold_row(out, row):
        steps["n"] += 1
        return real_fold_row(out, row)

    monkeypatch.setattr(refutations, "_fold_row", counting_fold_row)
    start = _time.perf_counter()
    out = refutations.request_policy_history(project_dir=PROJECT)
    elapsed_ms = (_time.perf_counter() - start) * 1000

    assert out, "measurement is void if the ledger granted nothing"
    with capsys.disabled():
        print(f"\n#961 slice 4 review round 2 (H3) request_policy_history: "
              f"{steps['n']} fold steps over {rows} rows (quadratic would be "
              f"{rows * (rows + 1) // 2}), {elapsed_ms:.2f}ms "
              f"(timing is not asserted)")
    assert steps["n"] == rows, (
        f"request_policy_history applied _fold_row {steps['n']} times over "
        f"{rows} ledger rows; one running pass is exactly {rows}")


# ---- codecov round: the defensive branches of the policy resolvers ----

def test_a_stored_policy_missing_its_sha_or_with_a_bad_kind_yields_no_grant(
        tmp_checkpoint_dir):
    """`_policy_tuple` reads a STORED record, which a hand-edited ledger can
    shape however it likes. A policy with no sha, or a kind outside the
    vocabulary, is not a grant, and neither resolver may raise on it."""
    ruling_id = _rule(channel="cli-tty", ratified=True, request_policy=_policy())
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert refutations._policy_tuple(record) is not None
    no_sha = {**record, "request_policy": {k: v for k, v in
                                           record["request_policy"].items()
                                           if k != "sha256"}}
    assert refutations._policy_tuple(no_sha) is None
    bad_kind = {**record, "request_policy": {**record["request_policy"],
                                             "kind": "everything"}}
    assert refutations._policy_tuple(bad_kind) is None


def test_a_forged_row_with_a_non_numeric_order_does_not_sink_the_history(
        tmp_checkpoint_dir):
    """`order` is `time.time_ns()` on every row the writers stamp, but the
    resolver reads the ledger as written, and a hand-planted row can carry
    anything. A non-integer order reads as 0, the earliest position there
    is, and the row folds from there rather than raising. Planted as a
    duplicate of the founding row, it therefore WINS the founder slot
    (first writer wins) and the grant's interval opens at 0: the same
    order-forgery boundary the ledger discloses everywhere else, since
    `order` is the only ordering signal and a forger controls it. What this
    pins is that the resolver keeps answering, with the grant intact."""
    ruling_id = _rule(channel="cli-tty", ratified=True, request_policy=_policy())
    before = refutations.request_policy_history(project_dir=PROJECT)
    assert before, "the seed must produce an interval to compare against"
    path = refutations._path(PROJECT)
    last = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
    assert last["event"] == "ruled" and last["refutation_id"] == ruling_id
    forged = {**last, "order": "not a number", "event_id": "f" * 32}
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(forged) + "\n")
    after = refutations.request_policy_history(project_dir=PROJECT)
    # #961 slice 5: `_policy_tuple` widened by one field (`to`, index 1) —
    # a `verb=accept` grant's own 7-field identity is now entry[:7].
    grant = lambda entry: entry[:7]  # noqa: E731 — (sender, to, kind, verb, by, id, sha)
    assert {grant(e) for e in after} == {grant(e) for e in before}
    (entry,) = after
    active_from, active_until = entry[7], entry[8]
    assert active_from == 0, "a non-numeric order reads as 0, not as an error"
    assert active_until is None


def test_clearing_a_request_policy_on_a_refutation_is_refused(
        tmp_checkpoint_dir):
    """The same polarity guard `revise(request_policy=...)` has, on the
    clearing side: a refutation never carried a grant, so an explicit null
    would write a field the polarity does not own."""
    ref_id = _refute()
    with pytest.raises(refutations.RefutationError,
                       match="only a ruling carries a request_policy"):
        refutations.revise(ref_id, channel="cli-agent",
                           evidence=["measurement:again"],
                           clear_request_policy=True, project_dir=PROJECT)


# ---- #961 slice 5: verb=open request_policy, the sender-side ruling ------
#
# Slice 4's `request_policy` names the party THIS project trusts to accept on
# its behalf (`verb=accept`). Slice 5 is the mirror direction: a ruling in
# the SENDER's own bucket naming the RECIPIENT its own agent may open a
# lowered-scrutiny `info` ask toward (`verb=open`). Validation, storage, and
# the two resolvers are covered here; the write boundary
# (`requests.open_request`) and the fold gate are in test_requests.py.


def _open_policy(**overrides):
    values = {"to": "p-recipient", "kind": "info", "verb": "open",
             "by": "agent"}
    values.update(overrides)
    return values


def test_open_policy_validator_accepts_the_documented_shape():
    out = refutations._policy(_open_policy())
    assert out["to"] == "p-recipient"
    assert out["kind"] == "info"
    assert out["verb"] == "open"
    assert out["by"] == "agent"
    assert len(out["sha256"]) == 64
    assert "sender" not in out


def test_open_policy_validator_refuses_kind_work():
    """`work` is already `DEFAULT_KIND`; a `verb=open` policy naming it
    would authorize nothing a ratify would ever need to grant."""
    with pytest.raises(refutations.RefutationError, match="kind"):
        refutations._policy(_open_policy(kind="work"))


def test_open_policy_validator_refuses_a_wildcard_to():
    """Ratified 2026-09-22: no wildcard. `info` removes an ask from the
    RECIPIENT's own decision queue, so a sender-side wildcard would spend
    other projects' oversight without their consent."""
    with pytest.raises(refutations.RefutationError, match="wildcard"):
        refutations._policy(_open_policy(to="*"))


def test_open_policy_validator_refuses_an_empty_to():
    with pytest.raises(refutations.RefutationError, match="bucket slug"):
        refutations._policy(_open_policy(to=""))


@pytest.mark.parametrize("missing", ["to", "kind", "verb", "by"])
def test_open_policy_validator_refuses_a_missing_key(missing):
    values = _open_policy()
    del values[missing]
    with pytest.raises(refutations.RefutationError, match="missing"):
        refutations._policy(values)


def test_open_policy_validator_refuses_a_sender_field_as_an_unexpected_extra():
    """The `verb=accept` key on a `verb=open` policy is an unexpected extra,
    never a silent no-op."""
    values = _open_policy()
    values["sender"] = "p-someone"
    with pytest.raises(refutations.RefutationError, match="unexpected"):
        refutations._policy(values)


def test_open_policy_validator_refuses_an_unknown_verb():
    with pytest.raises(refutations.RefutationError, match="verb"):
        refutations._policy(_open_policy(verb="reject"))


def test_open_policy_validator_hash_is_stable_for_the_same_four_fields():
    a = refutations._policy(_open_policy())
    b = refutations._policy(_open_policy())
    assert a["sha256"] == b["sha256"]


def test_open_policy_validator_hash_changes_with_to():
    a = refutations._policy(_open_policy())
    b = refutations._policy(_open_policy(to="p-other"))
    assert a["sha256"] != b["sha256"]


def test_open_policy_validator_hash_differs_from_an_accept_policy_naming_the_same_slug():
    """Two different verbs, two different grants — even naming the same
    bucket slug, the hashes must never collide."""
    open_out = refutations._policy(_open_policy(to="p-shared"))
    accept_out = refutations._policy(_policy(sender="p-shared"))
    assert open_out["sha256"] != accept_out["sha256"]


def test_open_policy_tuple_widens_by_one_field_sender_empty_to_set(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True,
                      request_policy=_open_policy())
    record = refutations.get(ruling_id, project_dir=PROJECT)
    tup = refutations._policy_tuple(record)
    assert tup[:5] == ("", "p-recipient", "info", "open", "agent")


def test_active_request_policies_returns_an_open_verb_grant(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True,
                      request_policy=_open_policy())
    sha = refutations.get(
        ruling_id, project_dir=PROJECT)["request_policy"]["sha256"]
    out = refutations.active_request_policies(project_dir=PROJECT)
    assert ("", "p-recipient", "info", "open", "agent", ruling_id, sha) in out


def test_request_policy_history_returns_an_open_interval_for_an_open_verb_grant(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True,
                      request_policy=_open_policy())
    out = refutations.request_policy_history(project_dir=PROJECT)
    assert len(out) == 1
    entry = next(iter(out))
    sender, to, kind, verb, by, rid, sha, since, until = entry
    assert (sender, to, kind, verb, by, rid) == (
        "", "p-recipient", "info", "open", "agent", ruling_id)
    assert since is not None
    assert until is None  # still open


def test_request_policy_history_closes_an_open_verb_interval_on_overturn(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True,
                      request_policy=_open_policy())
    refutations.retire(ruling_id, channel="cli-tty", project_dir=PROJECT)
    out = refutations.request_policy_history(project_dir=PROJECT)
    (entry,) = out
    assert entry[7] is not None and entry[8] is not None
    assert entry[7] < entry[8]


# ---- #961 slice 5: forget leaves a plaintext-free interval tombstone ------
#
# `forget_content_key` removes every row of a matched ruling, which would
# otherwise erase its activation interval too — and because `kind` is
# re-derived on every fold, a past `info` ask opened under that ruling would
# silently flip to `work` the instant its authorizing text was forgotten.


def test_forgetting_a_ruling_leaves_a_closed_tombstone_for_its_open_policy(
        tmp_checkpoint_dir):
    from daimon_briefing import normalize
    ruling_id = _rule(
        channel="cli-tty", ratified=True, request_policy=_open_policy(),
        subject="tombstone open subject",
        verdict="tombstone open verdict text")
    before = refutations.request_policy_history(project_dir=PROJECT)
    assert before, "seed must produce an interval to compare against"
    removed = refutations.forget_content_key(
        normalize.content_key("tombstone open verdict text"),
        project_dir=PROJECT)
    assert ruling_id in removed
    assert refutations.get(ruling_id, project_dir=PROJECT) is None
    after = refutations.request_policy_history(project_dir=PROJECT)
    assert len(after) == 1
    (entry,) = after
    sender, to, kind, verb, by, rid, sha, since, until = entry
    assert (to, kind, verb, by, rid) == (
        "p-recipient", "info", "open", "agent", ruling_id)
    # Closed at forget's own order — never left open, or a forged future row
    # could ride the grant forever (`overturn`/`retire` both refuse a
    # forgotten record, so nothing else could ever close it).
    assert until is not None
    assert since < until


def test_forgetting_a_ruling_leaves_a_closed_tombstone_for_its_accept_policy(
        tmp_checkpoint_dir):
    """Section 11's point 5: the same tombstone path applies to `verb=accept`
    policies too, sharing one mechanism."""
    from daimon_briefing import normalize
    ruling_id = _rule(
        channel="cli-tty", ratified=True, request_policy=_policy(),
        subject="tombstone accept subject",
        verdict="tombstone accept verdict text")
    removed = refutations.forget_content_key(
        normalize.content_key("tombstone accept verdict text"),
        project_dir=PROJECT)
    assert ruling_id in removed
    after = refutations.request_policy_history(project_dir=PROJECT)
    assert len(after) == 1
    (entry,) = after
    assert entry[0] == "p-sender" and entry[5] == ruling_id
    assert entry[8] is not None  # until — closed, never open


def test_a_tombstone_survives_a_later_forget_aimed_at_the_ruling_id(
        tmp_checkpoint_dir):
    """It holds no plaintext, so there is nothing left for a second forget
    to find or remove."""
    from daimon_briefing import normalize
    _rule(
        channel="cli-tty", ratified=True, request_policy=_open_policy(),
        subject="tombstone survives subject",
        verdict="tombstone survives verdict text")
    refutations.forget_content_key(
        normalize.content_key("tombstone survives verdict text"),
        project_dir=PROJECT)
    before = refutations.request_policy_history(project_dir=PROJECT)
    assert len(before) == 1
    # A second forget naming something the tombstone does not carry (it is
    # plaintext-free) must not disturb it.
    refutations.forget_content_key(
        normalize.content_key("some unrelated value"), project_dir=PROJECT)
    after = refutations.request_policy_history(project_dir=PROJECT)
    assert after == before


def test_a_tombstone_carries_no_field_in_plaintext_fields(tmp_checkpoint_dir):
    from daimon_briefing import normalize
    ruling_id = _rule(
        channel="cli-tty", ratified=True, request_policy=_open_policy(),
        subject="tombstone plaintext-free subject",
        verdict="tombstone plaintext-free verdict text")
    refutations.forget_content_key(
        normalize.content_key("tombstone plaintext-free verdict text"),
        project_dir=PROJECT)
    path = refutations._tombstone_path(PROJECT)
    row = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
    assert set(row.keys()) & set(surfaces.scalar_prose_fields("refutations.jsonl")) == set()
    assert row["ruling_id"] == ruling_id


def test_forgetting_a_ruling_with_no_request_policy_writes_no_tombstone(
        tmp_checkpoint_dir):
    _rule(channel="cli-tty", ratified=True,
         subject="no policy subject",
         verdict="no policy verdict text")
    from daimon_briefing import normalize
    refutations.forget_content_key(
        normalize.content_key("no policy verdict text"), project_dir=PROJECT)
    assert refutations.request_policy_history(project_dir=PROJECT) == (
        frozenset())
    path = refutations._tombstone_path(PROJECT)
    assert path is None or not path.exists() or not path.read_text(
        encoding="utf-8").strip()


def test_forgetting_one_ruling_leaves_a_sibling_rulings_history_untouched(
        tmp_checkpoint_dir):
    """`_write_policy_tombstones` reads the WHOLE ledger's history and
    filters to `doomed` — with two active open-verb rulings, forgetting one
    must not tombstone the other's still-live interval."""
    from daimon_briefing import normalize
    kept_id = _rule(
        channel="cli-tty", ratified=True,
        request_policy=_open_policy(to="p-kept"),
        subject="kept subject", verdict="kept verdict text")
    forgotten_id = _rule(
        channel="cli-tty", ratified=True,
        request_policy=_open_policy(to="p-forgotten"),
        subject="forgotten subject", verdict="forgotten verdict text")
    refutations.forget_content_key(
        normalize.content_key("forgotten verdict text"), project_dir=PROJECT)
    out = refutations.request_policy_history(project_dir=PROJECT)
    ids = {e[5] for e in out}
    assert kept_id in ids and forgotten_id in ids
    kept_entry = next(e for e in out if e[5] == kept_id)
    forgotten_entry = next(e for e in out if e[5] == forgotten_id)
    assert kept_entry[8] is None  # still open — never tombstoned
    assert forgotten_entry[8] is not None  # closed by the tombstone


def test_a_ruling_revised_twice_then_forgotten_tombstones_both_intervals(
        tmp_checkpoint_dir):
    """A `verb=open` ruling ratified, then revised to a DIFFERENT `to`
    in-process (closing interval 1, opening interval 2), then forgotten:
    both intervals must survive the forget, interval 1's `until` must stay
    exactly what the revision set it to (never re-touched by the tombstone
    write, which only caps a STILL-OPEN interval), interval 2's `until`
    must equal the forget's own order, a row genuinely landed inside
    interval 1 must still fold to `info`, and a row ordered after the
    forget must fold to `work`."""
    import time as _time
    from daimon_briefing import normalize, requests

    ruling_id = _rule(
        channel="cli-tty", ratified=True,
        request_policy=_open_policy(to="p-first"),
        subject="twice revised subject", verdict="twice revised verdict text")
    sha1 = refutations.get(
        ruling_id, project_dir=PROJECT)["request_policy"]["sha256"]
    # An order that genuinely falls inside interval 1 — captured here,
    # strictly between ratify's own order and the revision's, both below.
    order_in_interval1 = _time.time_ns()
    # In-process human channel: arms the new policy immediately, no
    # separate ratify call needed (mirrors `test_human_in_process_revise_
    # arms_the_supplied_policy_without_a_pin`).
    refutations.revise(
        ruling_id, channel="signed", evidence=["issue:961"],
        request_policy=_open_policy(to="p-second"), project_dir=PROJECT)
    before = refutations.request_policy_history(project_dir=PROJECT)
    interval1_before = next(e for e in before if e[1] == "p-first")
    assert interval1_before[8] is not None  # already closed by the revise

    removed = refutations.forget_content_key(
        normalize.content_key("twice revised verdict text"),
        project_dir=PROJECT)
    assert ruling_id in removed
    assert refutations.get(ruling_id, project_dir=PROJECT) is None

    after = refutations.request_policy_history(project_dir=PROJECT)
    entries = [e for e in after if e[5] == ruling_id]
    assert len(entries) == 2, "both intervals must survive the forget"
    interval1_after = next(e for e in entries if e[1] == "p-first")
    interval2_after = next(e for e in entries if e[1] == "p-second")
    assert interval1_after[8] == interval1_before[8], (
        "an already-closed interval's until must be untouched by the "
        "tombstone write")
    assert interval2_after[8] is not None  # closed now, not left open
    assert interval2_after[7] < interval2_after[8]

    # A row genuinely landed inside interval 1 still folds to `info`.
    covered_row = requests._stamp(
        "opened", "q-0000000000f6", "cli-agent", now_ns=order_in_interval1)
    covered_row.update({"to": "p-first", "ask": "an ask", "why": "a why",
                        "kind": "info", "under_ruling": ruling_id,
                        "policy_sha256": sha1})
    assert requests.append(covered_row, project_dir=PROJECT, writer=Writer.HUMAN)
    record = requests.records(project_dir=PROJECT)["q-0000000000f6"]
    assert record["kind"] == "info"

    # A row ordered AFTER the forget folds to `work` — both intervals are
    # closed by then, and no future row can ride either grant.
    late_row = requests._stamp(
        "opened", "q-0000000000f7", "cli-agent", now_ns=_time.time_ns())
    late_row.update({"to": "p-first", "ask": "a late ask", "why": "a why",
                     "kind": "info", "under_ruling": ruling_id,
                     "policy_sha256": sha1})
    assert requests.append(late_row, project_dir=PROJECT, writer=Writer.HUMAN)
    record = requests.records(project_dir=PROJECT)["q-0000000000f7"]
    assert record["kind"] == "work"

    # The tombstone rows carry no plaintext field.
    path = refutations._tombstone_path(PROJECT)
    tombstone_rows = [json.loads(line) for line in
                      path.read_text(encoding="utf-8").splitlines()
                      if line.strip()]
    matching = [r for r in tombstone_rows if r.get("ruling_id") == ruling_id]
    assert len(matching) == 2
    for row in matching:
        assert set(row.keys()) & set(surfaces.scalar_prose_fields("refutations.jsonl")) == set()


def test_write_policy_tombstones_survives_request_policy_history_raising(
        tmp_checkpoint_dir, monkeypatch):
    """`_write_policy_tombstones` reads `request_policy_history` BEFORE
    the caller rewrites the ledger; if that read itself raises (a
    monkeypatched failure, standing in for a corrupt ledger reached mid
    fold), the tombstone write must not crash and must simply write no
    rows — never half a row, never propagate."""
    from daimon_briefing import normalize
    ruling_id = _rule(
        channel="cli-tty", ratified=True, request_policy=_open_policy(),
        subject="history raises subject", verdict="history raises verdict")
    monkeypatch.setattr(
        refutations, "request_policy_history",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    removed = refutations.forget_content_key(
        normalize.content_key("history raises verdict"), project_dir=PROJECT)
    assert ruling_id in removed  # the ledger rewrite still happened
    path = refutations._tombstone_path(PROJECT)
    assert path is None or not path.exists() or not path.read_text(
        encoding="utf-8").strip()


def test_write_policy_tombstones_repairs_a_torn_file_before_appending(
        tmp_checkpoint_dir):
    """A pre-existing tombstone file with no trailing newline must not be
    fused with the new row `forget` appends — the same torn-write guard
    `append` itself already applies to the main ledger."""
    from daimon_briefing import normalize
    path = refutations._tombstone_path(PROJECT)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("not terminated", encoding="utf-8")  # no trailing \n
    ruling_id = _rule(
        channel="cli-tty", ratified=True, request_policy=_open_policy(),
        subject="torn file subject", verdict="torn file verdict text")
    refutations.forget_content_key(
        normalize.content_key("torn file verdict text"), project_dir=PROJECT)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "not terminated"
    new_rows = [json.loads(line) for line in lines[1:] if line.strip()]
    assert any(row.get("ruling_id") == ruling_id for row in new_rows)


def test_write_policy_tombstones_survives_an_oserror_on_write(
        tmp_checkpoint_dir, monkeypatch):
    """The tombstone write is best-effort: a write failure must not sink
    `forget_content_key`, and the ledger rewrite (the deletion promise
    `forget` actually exists for) still has to happen."""
    from daimon_briefing import normalize
    tombstone_path = refutations._tombstone_path(PROJECT)
    real_open = Path.open

    def _boom_open(self, *args, **kwargs):
        if self == tombstone_path and args and args[0] == "a":
            raise OSError("simulated write failure")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _boom_open)
    ruling_id = _rule(
        channel="cli-tty", ratified=True, request_policy=_open_policy(),
        subject="write oserror subject", verdict="write oserror verdict text")
    removed = refutations.forget_content_key(
        normalize.content_key("write oserror verdict text"),
        project_dir=PROJECT)
    assert ruling_id in removed
    assert refutations.get(ruling_id, project_dir=PROJECT) is None


def test_read_policy_tombstones_survives_invalid_utf8_bytes(
        tmp_checkpoint_dir):
    """An unreadable-as-utf8 tombstone file must not sink the still-live
    ledger interval this project's OWN ruling ledger already grants —
    only the tombstoned (forgotten) half is lost, silently, never an
    exception."""
    ruling_id = _rule(
        channel="cli-tty", ratified=True, request_policy=_open_policy(),
        subject="bad utf8 subject", verdict="bad utf8 verdict text")
    live = refutations.request_policy_history(project_dir=PROJECT)
    assert any(e[5] == ruling_id for e in live)
    path = refutations._tombstone_path(PROJECT)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfe not valid utf-8 at all")
    out = refutations.request_policy_history(project_dir=PROJECT)
    assert any(e[5] == ruling_id for e in out)


def test_read_policy_tombstones_survives_an_oserror_on_read(
        tmp_checkpoint_dir, monkeypatch):
    """The same fail-open posture, for an OSError instead of a decode
    error — a permissions fault or a symlink loop on the tombstone file
    specifically, never the ledger's own read."""
    ruling_id = _rule(
        channel="cli-tty", ratified=True, request_policy=_open_policy(),
        subject="read oserror subject", verdict="read oserror verdict text")
    live = refutations.request_policy_history(project_dir=PROJECT)
    assert any(e[5] == ruling_id for e in live)
    tombstone_path = refutations._tombstone_path(PROJECT)
    tombstone_path.parent.mkdir(parents=True, exist_ok=True)
    tombstone_path.write_text('{"sender": ""}', encoding="utf-8")
    real_read_text = Path.read_text

    def _boom_read_text(self, *args, **kwargs):
        if self == tombstone_path:
            raise OSError("simulated read failure")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _boom_read_text)
    out = refutations.request_policy_history(project_dir=PROJECT)
    assert any(e[5] == ruling_id for e in out)


def test_active_request_policies_ignores_a_record_with_an_unknown_verb(
        tmp_checkpoint_dir):
    """`_policy_tuple`'s `else: return None` branch, for a hand-edited
    `request_policy` whose `verb` is neither `accept` nor `open` — a
    shape no writer this codebase ships can produce, only a hand-edited
    ledger. Both the direct unit call AND the read-boundary resolver that
    consumes it must treat it as no grant, not raise."""
    ruling_id = _rule(
        channel="cli-tty", ratified=True, request_policy=_policy(),
        subject="bad verb subject", verdict="bad verb verdict text")
    record = refutations.get(ruling_id, project_dir=PROJECT)
    bad_verb_record = {**record, "request_policy":
                       {**record["request_policy"], "verb": "reject"}}
    assert refutations._policy_tuple(bad_verb_record) is None
    path = refutations._path(PROJECT)
    lines = path.read_text(encoding="utf-8").splitlines()
    rewritten = []
    for line in lines:
        row = json.loads(line)
        if row.get("refutation_id") == ruling_id and "request_policy" in row:
            row["request_policy"]["verb"] = "reject"
        rewritten.append(json.dumps(row))
    path.write_text("\n".join(rewritten) + "\n", encoding="utf-8")
    assert refutations.active_request_policies(project_dir=PROJECT) == (
        frozenset())


def test_read_policy_tombstones_skips_malformed_lines(tmp_checkpoint_dir):
    """A non-JSON line, a JSON scalar (not an object), and a row with a
    non-numeric `active_from` must each be skipped rather than raising —
    the same fail-open-per-line posture `events()` itself already holds."""
    path = refutations._tombstone_path(PROJECT)
    path.parent.mkdir(parents=True, exist_ok=True)
    good = {"sender": "", "to": "p-recipient", "kind": "info", "verb": "open",
            "by": "agent", "ruling_id": "r-goodgoodgood",
            "policy_sha256": "a" * 64, "active_from": 10, "active_until": 20}
    with path.open("w", encoding="utf-8") as handle:
        handle.write("not json at all\n")
        handle.write(json.dumps("just a string") + "\n")
        handle.write(json.dumps({**good, "active_from": "not a number"}) + "\n")
        handle.write(json.dumps(good) + "\n")
    out = refutations._read_policy_tombstones(PROJECT)
    assert len(out) == 1
    (entry,) = out
    assert entry[5] == "r-goodgoodgood"


def test_write_policy_tombstones_is_a_no_op_with_nothing_doomed(
        tmp_checkpoint_dir):
    refutations._write_policy_tombstones(set(), project_dir=PROJECT)
    path = refutations._tombstone_path(PROJECT)
    assert path is None or not path.exists()


def test_write_policy_tombstones_is_a_no_op_with_no_resolvable_project(
        tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setattr(refutations.store, "bucket_of", lambda *a, **k: "")
    # Must not raise even though a real ruling id is named — there is
    # nowhere to write.
    refutations._write_policy_tombstones({"r-doesnotmatter"},
                                         project_dir=PROJECT)


# ---- #970: a hand-edited anchors/evidence scalar is a malformed ROW, not an
# unreadable LEDGER; #969: `ruling list` shares the reader's four-state
# vocabulary instead of dying on the config fault the reader already names.

def _hand_edit_first_row(field, value):
    path = refutations._path(PROJECT)
    lines = path.read_text(encoding="utf-8").splitlines()
    row = json.loads(lines[0])
    row[field] = value
    lines[0] = json.dumps(row)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.mark.parametrize("field", ["anchors", "evidence"])
def test_a_row_with_a_scalar_anchors_or_evidence_is_skipped_not_fatal(
        tmp_checkpoint_dir, field):
    """`events` already drops rows that fail its `event`/`refutation_id`
    checks without sinking the read; these two list fields are no
    different. The other ruling survives and the reader reports `read`."""
    from daimon_briefing import briefing

    _rule(subject="first", verdict="first verdict", channel="cli-tty",
          ratified=True)
    kept = _rule(subject="second", verdict="second verdict", channel="cli-tty",
                 ratified=True)
    _hand_edit_first_row(field, 1)
    rows = refutations.read_events(PROJECT).rows
    assert [r["refutation_id"] for r in rows] == [kept]
    read = briefing.rulings_read(PROJECT)
    assert read.state == "read"
    assert [r["refutation_id"] for r in read.rows] == [kept]


def test_ruling_list_survives_a_hand_edited_anchors_field(tmp_checkpoint_dir,
                                                          capsys):
    _rule(subject="first", verdict="first verdict", channel="cli-tty",
          ratified=True)
    _rule(subject="second", verdict="second verdict", channel="cli-tty",
          ratified=True)
    _hand_edit_first_row("anchors", 1)
    assert cli.main(["ruling", "list", "--project", PROJECT]) == 0
    out = capsys.readouterr().out
    assert "second verdict" in out
    assert "first verdict" not in out


@pytest.fixture(params=["corrupt-env-file", "unexpandable-checkpoint-dir"])
def _config_fault(request, monkeypatch, tmp_path):
    """The two faults #969 names, both raised by `refutations._path` through
    `config.checkpoint_dir()`. With the checkpoint dir unset, the corrupt env
    file raises on the FIRST config read, before any store path exists to
    touch; the tilde variant raises out of `expanduser` and touches nothing."""
    if request.param == "corrupt-env-file":
        bad = tmp_path / "env"
        bad.write_bytes(b"DAIMON_NOTE=caf\xe9\n")
        monkeypatch.setenv("DAIMON_ENV_FILE", str(bad))
        monkeypatch.delenv("DAIMON_CHECKPOINT_DIR")
    else:
        monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", "~no-such-user-xyz/daimon")
    return request.param


def test_ruling_list_reports_an_unresolved_ledger_instead_of_a_traceback(
        tmp_checkpoint_dir, _config_fault, capsys):
    """The #969 shape: the fault `rulings_read` already reports as
    `unresolved`. The CLI has to ask the reader BEFORE it asks `listing` for
    rows, or it dies several statements before its own unresolved branch."""
    rc = cli.main(["ruling", "list", "--project", PROJECT])
    captured = capsys.readouterr()
    if _config_fault == "corrupt-env-file":
        # #1223: naming a --project asks the scope owner whether it leaves the
        # own bucket, and that reads DAIMON_TENANT_SCOPED from the same env
        # file. A scope that cannot be decided reads nothing: one error line
        # from `guarded`, no traceback, no rows.
        assert rc == 2
        assert "could not be read" in captured.err
        assert "nothing was shown" in captured.err
        assert captured.out == ""
        return
    assert rc == 1
    assert "cannot resolve a ledger path" in captured.err
    assert "DAIMON_CHECKPOINT_DIR" in captured.err
    assert "no rulings for this project" in captured.out


def test_ruling_list_json_keeps_its_shape_on_an_unresolved_ledger(
        tmp_checkpoint_dir, _config_fault, capsys):
    rc = cli.main(["ruling", "list", "--project", PROJECT, "--json"])
    captured = capsys.readouterr()
    if _config_fault == "corrupt-env-file":
        # see the test above: an undecidable scope reads nothing (#1223)
        assert rc == 2
        assert captured.out == ""
        assert "nothing was shown" in captured.err
        return
    assert rc == 1
    assert json.loads(captured.out) == []
    assert "cannot resolve a ledger path" in captured.err


# ---- #1090: ratify accepting a pending revision on an active ruling -------


def test_ratify_applies_a_pending_text_only_proposal_and_clears_it(
        tmp_checkpoint_dir):
    from daimon_briefing import normalize
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:1090"],
        verdict="a sharper phrasing of the rule", project_dir=PROJECT)
    refutations.ratify(
        ruling_id, channel="cli-tty",
        verdict_key=normalize.content_key("a sharper phrasing of the rule"),
        project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "active"
    assert record["verdict"] == "a sharper phrasing of the rule"
    assert "revision_proposed" not in record
    # #693: human-ratified agent prose renders as exactly that.
    assert record["text_authored_by"] == "agent"


def test_ratify_accepting_a_proposal_arms_its_check(tmp_checkpoint_dir):
    from daimon_briefing import checks_sync
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:1090"],
        check=_check(), project_dir=PROJECT)
    proposed_sha = refutations.get(
        ruling_id, project_dir=PROJECT)["revision_proposed"]["check"]["sha256"]
    refutations.ratify(ruling_id, channel="cli-tty",
                       check_sha256=proposed_sha, project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert "revision_proposed" not in record
    assert record["check"]["sha256"] == proposed_sha
    assert record["check_lifecycle"] == "armed"
    audit = checks_sync.audit(project_dir=PROJECT)
    assert ruling_id in audit.wanted
    assert ruling_id not in audit.missing


def test_a_forged_agent_ratified_row_does_not_apply_the_pending_proposal(
        tmp_checkpoint_dir):
    """#1090 review round: `ratify()` refuses a non-human channel, but the
    FOLD is the authority for a row that reaches the ledger some other way
    (a hand-edited ledger, a forged append). Without a channel check on
    `applies_proposal` itself, a `ratified` row wearing an agent channel
    would apply the pending proposal and arm its check with agent
    authority — the exact escalation the `revised` gate just above already
    refuses for a non-human touch on an active ruling."""
    from daimon_briefing import checks_sync
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:1090"],
        check=_check(), project_dir=PROJECT)
    before = refutations.get(ruling_id, project_dir=PROJECT)
    activated_at = before["activated_at"]
    proposed_sha = before["revision_proposed"]["check"]["sha256"]
    # Forged WITH the correct pin: a hand-edited row that got the content
    # binding right is exactly the case that must still fail on channel —
    # a pin match alone must never stand in for human authority.
    row = refutations._stamp("ratified", ruling_id, "cli-agent")
    row["check_sha256"] = proposed_sha
    assert refutations.append(row, project_dir=PROJECT, writer=Writer.HUMAN)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record.get("revision_proposed") is not None
    assert "check" not in record
    assert record["activated_at"] == activated_at
    audit = checks_sync.audit(project_dir=PROJECT)
    assert ruling_id not in audit.wanted


def test_ratify_accepting_a_proposal_activates_its_request_policy(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:1090"],
        request_policy=_policy(), project_dir=PROJECT)
    proposed_sha = refutations.get(
        ruling_id, project_dir=PROJECT
    )["revision_proposed"]["request_policy"]["sha256"]
    before = refutations.request_policy_history(project_dir=PROJECT)
    refutations.ratify(ruling_id, channel="cli-tty",
                       policy_sha256=proposed_sha, project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert "revision_proposed" not in record
    assert record["request_policy"]["sender"] == "p-sender"
    after = refutations.request_policy_history(project_dir=PROJECT)
    assert after != before
    grant = ("p-sender", "", "work", "accept", "agent", ruling_id,
             proposed_sha)
    assert refutations.active_request_policies(project_dir=PROJECT) == {grant}


def test_ratify_with_a_stale_pin_leaves_the_replaced_proposal_pending(
        tmp_checkpoint_dir):
    from daimon_briefing import normalize
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:1090"],
        verdict="first proposal text", project_dir=PROJECT)
    stale_key = normalize.content_key("first proposal text")
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:1090"],
        verdict="second proposal text", project_dir=PROJECT)
    refutations.ratify(ruling_id, channel="cli-tty", verdict_key=stale_key,
                       project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["verdict"] == "internal numbers never appear in public posts"
    assert record["revision_proposed"]["verdict"] == "second proposal text"


def test_ratify_with_a_stale_policy_pin_leaves_the_proposal_pending(
        tmp_checkpoint_dir):
    """The policy half of the mismatch doctrine: a `policy_sha256` pin that
    does not match the CURRENT proposal's policy (not merely absent) is
    fully inert, same as the verdict and check pins above."""
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:1090"],
        request_policy=_policy(), project_dir=PROJECT)
    refutations.ratify(ruling_id, channel="cli-tty",
                       policy_sha256="0" * 64, project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record.get("request_policy") is None
    assert record["revision_proposed"]["request_policy"]["sender"] == (
        "p-sender")


def test_ratify_applies_a_pending_subject_change(tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:1090"],
        subject="a narrower governs", project_dir=PROJECT)
    refutations.ratify(ruling_id, channel="cli-tty", project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["subject"] == "a narrower governs"
    assert "revision_proposed" not in record


def test_ratify_refuses_an_active_ruling_with_nothing_pending(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    path = refutations._path(PROJECT)
    before = path.read_text(encoding="utf-8")
    activated_at = refutations.get(
        ruling_id, project_dir=PROJECT)["activated_at"]
    with pytest.raises(refutations.RefutationError,
                       match="has no pending revision"):
        refutations.ratify(ruling_id, channel="cli-tty", project_dir=PROJECT)
    after = path.read_text(encoding="utf-8")
    assert after == before
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["activated_at"] == activated_at


def test_a_refused_ratify_leaves_policy_intervals_unchanged(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True,
                      request_policy=_policy())
    before = refutations.request_policy_history(project_dir=PROJECT)
    with pytest.raises(refutations.RefutationError):
        refutations.ratify(ruling_id, channel="cli-tty", project_dir=PROJECT)
    after = refutations.request_policy_history(project_dir=PROJECT)
    assert after == before


def test_ratify_accepting_a_check_proposal_without_a_pin_is_inert(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:1090"],
        check=_check(), project_dir=PROJECT)
    refutations.ratify(ruling_id, channel="cli-tty", project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record.get("revision_proposed") is not None
    assert "check" not in record


def test_ratify_accepting_a_policy_proposal_without_a_pin_is_inert(
        tmp_checkpoint_dir):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:1090"],
        request_policy=_policy(), project_dir=PROJECT)
    refutations.ratify(ruling_id, channel="cli-tty", project_dir=PROJECT)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record.get("revision_proposed") is not None
    assert record.get("request_policy") is None


def test_cli_ratify_pending_revision_applies_and_clears_it(
        tmp_checkpoint_dir, _tty, monkeypatch, capsys):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:1090"],
        verdict="a sharper phrasing of the rule", project_dir=PROJECT)
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    rc = cli.main(["ruling", "ratify", ruling_id, "--project", PROJECT])
    assert rc == 0
    out = capsys.readouterr().out
    assert "a sharper phrasing of the rule" in out
    assert "New text:" in out
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["verdict"] == "a sharper phrasing of the rule"
    assert "revision_proposed" not in record


def test_cli_ratify_pending_revision_check_ceremony_shows_new_check(
        tmp_checkpoint_dir, _tty, monkeypatch, capsys):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:1090"],
        check=_check(), project_dir=PROJECT)
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    rc = cli.main(["ruling", "ratify", ruling_id, "--project", PROJECT])
    assert rc == 0
    out = capsys.readouterr().out
    assert "New check" in out
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["check_lifecycle"] == "armed"


def test_cli_ratify_pending_revision_policy_ceremony_shows_new_policy(
        tmp_checkpoint_dir, _tty, monkeypatch, capsys):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:1090"],
        request_policy=_policy(), project_dir=PROJECT)
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    rc = cli.main(["ruling", "ratify", ruling_id, "--project", PROJECT])
    assert rc == 0
    out = capsys.readouterr().out
    assert "New policy" in out
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["request_policy"]["sender"] == "p-sender"


def test_cli_ratify_pending_revision_shows_new_governs_for_a_subject_change(
        tmp_checkpoint_dir, _tty, monkeypatch, capsys):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:1090"],
        subject="a narrower governs", project_dir=PROJECT)
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    rc = cli.main(["ruling", "ratify", ruling_id, "--project", PROJECT])
    assert rc == 0
    out = capsys.readouterr().out
    assert "New governs: a narrower governs" in out
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["subject"] == "a narrower governs"


def test_cli_ratify_pending_revision_json_ceremony_goes_to_stderr(
        tmp_checkpoint_dir, _tty, monkeypatch, capsys):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:1090"],
        verdict="a sharper phrasing of the rule", project_dir=PROJECT)
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    rc = cli.main(["ruling", "ratify", ruling_id, "--project", PROJECT,
                  "--json"])
    assert rc == 0
    captured = capsys.readouterr()
    assert "a sharper phrasing of the rule" in captured.err
    assert json.loads(captured.out)["verdict"] == (
        "a sharper phrasing of the rule")


def test_cli_ratify_refuses_an_active_ruling_with_nothing_pending(
        tmp_checkpoint_dir, _tty, monkeypatch, capsys):
    ruling_id = _rule(channel="cli-tty", ratified=True)

    def _boom(prompt=""):
        raise AssertionError("ratify must refuse before any confirm prompt")

    monkeypatch.setattr("builtins.input", _boom)
    rc = cli.main(["ruling", "ratify", ruling_id, "--project", PROJECT])
    assert rc == 1
    out = capsys.readouterr().out
    assert "has no pending revision" in out
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "active"


def test_cli_ratify_pending_revision_loud_when_replaced_mid_confirmation(
        tmp_checkpoint_dir, _tty, monkeypatch, capsys):
    ruling_id = _rule(channel="cli-tty", ratified=True)
    refutations.revise(
        ruling_id, channel="cli-agent", evidence=["issue:1090"],
        verdict="first proposal text", project_dir=PROJECT)

    def _inject_second_proposal(prompt=""):
        refutations.revise(
            ruling_id, channel="cli-agent", evidence=["issue:1090"],
            verdict="second proposal text", project_dir=PROJECT)
        return "y"

    monkeypatch.setattr("builtins.input", _inject_second_proposal)
    rc = cli.main(["ruling", "ratify", ruling_id, "--project", PROJECT])
    assert rc == 1
    out = capsys.readouterr().out
    assert "changed during confirmation" in out
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["verdict"] == "internal numbers never appear in public posts"
    assert record["revision_proposed"]["verdict"] == "second proposal text"


# ---- #1238: a candidate turned down reads rejected, not retired ------------


def _row_for(ruling_id, event):
    rows = [row for row in refutations.events(project_dir=PROJECT)
            if row.get("refutation_id") == ruling_id
            and row.get("event") == event]
    assert len(rows) == 1, rows
    return rows[0]


def test_retire_records_rejected_for_a_candidate_and_retired_for_an_active_ruling(
        tmp_checkpoint_dir):
    candidate = _rule()
    refutations.retire(candidate, channel="cli-tty", project_dir=PROJECT)
    assert _row_for(candidate, "overturned")["reason"] == "rejected"
    assert refutations.get(candidate, project_dir=PROJECT)["overturn_reason"] == "rejected"
    active = _rule(subject="second area", verdict="second rule",
                   scope="second-scope", channel="cli-tty", ratified=True)
    refutations.retire(active, channel="cli-tty", project_dir=PROJECT)
    assert _row_for(active, "overturned")["reason"] == "retired"
    assert refutations.get(active, project_dir=PROJECT)["overturn_reason"] == "retired"


def test_agent_retire_proposal_row_carries_the_reason(tmp_checkpoint_dir):
    active = _rule(channel="cli-tty", ratified=True)
    refutations.retire(active, channel="cli-agent", project_dir=PROJECT)
    assert _row_for(active, "overturn-proposed")["reason"] == "retired"
    candidate = _rule(subject="second area", verdict="second rule",
                      scope="second-scope")
    refutations.retire(candidate, channel="cli-agent", project_dir=PROJECT)
    assert _row_for(candidate, "overturn-proposed")["reason"] == "rejected"


def test_a_retired_row_without_a_reason_still_reads_retired(
        tmp_checkpoint_dir, _tty, capsys):
    # Rows written before #1238 carry no `reason`; the ruling printer keeps
    # the label it always used and fabricates nothing.
    ruling_id = _rule(channel="cli-tty", ratified=True)
    row = refutations._stamp("overturned", ruling_id, "cli-tty")
    row["evidence"] = []
    assert refutations.append(row, project_dir=PROJECT, writer=Writer.HUMAN)
    record = refutations.get(ruling_id, project_dir=PROJECT)
    assert record["state"] == "overturned"
    assert record["overturn_reason"] is None
    assert cli.main(["ruling", "show", ruling_id, "--project", PROJECT]) == 0
    out = capsys.readouterr().out
    assert "× retired" in out
    assert "rejected" not in out


def test_cli_retire_prints_the_reason_as_the_label(tmp_checkpoint_dir, _tty,
                                                   capsys):
    candidate = _rule()
    assert cli.main(["ruling", "retire", candidate, "--project", PROJECT]) == 0
    assert "× rejected" in capsys.readouterr().out
    active = _rule(subject="second area", verdict="second rule",
                   scope="second-scope", channel="cli-tty", ratified=True)
    assert cli.main(["ruling", "retire", active, "--project", PROJECT]) == 0
    assert "× retired" in capsys.readouterr().out
    assert cli.main(["ruling", "list", "--project", PROJECT]) == 0
    out = capsys.readouterr().out
    assert "× rejected" in out and "× retired" in out
    assert "overturned" not in out
    assert cli.main(["ruling", "show", candidate, "--json",
                     "--project", PROJECT]) == 0
    assert json.loads(capsys.readouterr().out)["overturn_reason"] == "rejected"
