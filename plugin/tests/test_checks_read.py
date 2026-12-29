"""`api.ruling_checks`: what each ruling's check did, per ruling and host.

The read is built from the real ledger and a firing log written to the
isolated log directory (the autouse fixtures point HOME, the log dir and the
checkpoint dir at a temp tree, so nothing here touches ~/.daimon). Counts are
reported, not proven; the plain counts are a window.
"""

import json
from pathlib import Path

import pytest

from daimon_briefing import (api, checks, checks_host, checks_read, config,
                             refutations)
from tests.test_checks_surfaces import _arm, _propose, _row, _write_log

CC = "claude-code"
TS = "2026-09-06T10:00:00Z"


@pytest.fixture(autouse=True)
def _attended(attended):
    return attended


def _by(result, ruling_id):
    return {row.host: row for row in result.rows if row.ruling_id == ruling_id}


def test_the_row_and_result_fields_are_the_contract():
    assert checks_read.RulingCheckRow._fields == (
        "ruling_id", "host", "lifecycle", "intent", "mode", "fired", "clean",
        "violation", "unresolved", "other", "denied", "last_fired",
        "inherited_from", "since_fired", "since_clean", "since_violation",
        "since_unresolved", "since_denied")
    assert checks_read.RulingChecks._fields == (
        "log_state", "window_since", "rows", "machine_hooks",
        "counted_since", "since_complete")


def test_the_api_names_are_the_module_objects():
    assert api.ruling_checks is checks_read.read
    assert api.RulingChecks is checks_read.RulingChecks
    assert api.RulingCheckRow is checks_read.RulingCheckRow
    assert api.RulingChecksUnreadable is checks_read.RulingChecksUnreadable


def test_an_armed_ruling_lists_a_row_per_host_even_before_it_fired(tmp_path):
    ruling_id = _arm(tmp_path, intent="enforce")
    result = api.ruling_checks(str(tmp_path))
    assert result.log_state == "absent" and result.window_since == ""
    rows = _by(result, ruling_id)
    assert tuple(rows) == tuple(checks_host.PROFILES)
    for row in rows.values():
        assert row.lifecycle == "armed" and row.intent == "enforce"
        assert (row.fired, row.clean, row.violation, row.unresolved,
                row.other, row.denied) == (0,) * 6
        assert row.last_fired == "" and row.inherited_from == ""
    assert rows[CC].mode == "enforce"
    assert rows["windsurf"].mode == "unsupported"


def test_each_lifecycle_is_reported(tmp_path):
    proposed = _propose(tmp_path, subject="one", match="gh pr create")
    armed = _arm(tmp_path, subject="two", match="gh release create")
    disarmed = _arm(tmp_path, subject="three", match="gh issue create")
    refutations.retire(disarmed, channel="cli-tty", project_dir=str(tmp_path))
    result = api.ruling_checks(str(tmp_path))
    assert _by(result, proposed)[CC].lifecycle == "proposed"
    assert _by(result, armed)[CC].lifecycle == "armed"
    assert _by(result, disarmed)[CC].lifecycle == "disarmed"


def test_the_mode_is_what_each_host_delivers_for_the_intent(tmp_path):
    ruling_id = _arm(tmp_path, intent="warn")
    rows = _by(api.ruling_checks(str(tmp_path)), ruling_id)
    assert rows[CC].mode == "warn"
    assert rows["codex"].mode == "record-only"
    assert rows["windsurf"].mode == "unsupported"
    assert rows["host-relay"].mode == "warn"


def test_counts_fold_per_host_and_sum_the_outcomes(tmp_path):
    ruling_id = _arm(tmp_path)
    _write_log(
        _row(ruling_id=ruling_id, outcome="clean", ts="2026-09-06T08:00:00Z"),
        _row(ruling_id=ruling_id, outcome="violation", decision_emitted="deny",
             ts="2026-09-06T11:00:00Z"),
        _row(ruling_id=ruling_id, outcome="unresolved"),
        _row(ruling_id=ruling_id, outcome="odd-word"),
        _row(ruling_id=ruling_id, outcome="clean", host="codex"),
    )
    result = api.ruling_checks(str(tmp_path))
    assert result.log_state == "read"
    assert result.window_since == "2026-09-06T08:00:00Z"
    cc = _by(result, ruling_id)[CC]
    assert (cc.fired, cc.clean, cc.violation, cc.unresolved) == (4, 1, 1, 1)
    assert cc.other == 1 and cc.denied == 1
    assert cc.fired - cc.clean - cc.violation - cc.unresolved == cc.other
    assert cc.last_fired == "2026-09-06T11:00:00Z"
    assert _by(result, ruling_id)["codex"].clean == 1
    assert _by(result, ruling_id)["windsurf"].fired == 0


def test_a_disarmed_row_keeps_the_counts_it_logged(tmp_path):
    ruling_id = _arm(tmp_path)
    _write_log(_row(ruling_id=ruling_id, outcome="violation"))
    refutations.retire(ruling_id, channel="cli-tty", project_dir=str(tmp_path))
    row = _by(api.ruling_checks(str(tmp_path)), ruling_id)[CC]
    assert row.lifecycle == "disarmed"
    assert (row.fired, row.violation, row.last_fired) == (1, 1, TS)


def test_a_host_without_a_profile_is_an_unknown_mode_row_not_dropped(tmp_path):
    ruling_id = _arm(tmp_path)
    _write_log(_row(ruling_id=ruling_id, outcome="clean", host="forged-host"))
    rows = _by(api.ruling_checks(str(tmp_path)), ruling_id)
    assert rows["forged-host"].mode == "unknown"
    assert rows["forged-host"].clean == 1
    assert rows["forged-host"].lifecycle == "armed"
    assert list(rows)[:len(checks_host.PROFILES)] == list(checks_host.PROFILES)


def test_an_unknown_intent_reads_as_record_only(tmp_path, monkeypatch):
    ruling_id = _arm(tmp_path)
    real = refutations.fold

    def odd(rows):
        out = real(rows)
        for record in out.values():
            if isinstance(record.get("check"), dict):
                record["check"] = {**record["check"], "intent": "sternly"}
        return out

    monkeypatch.setattr(refutations, "fold", odd)
    rows = _by(api.ruling_checks(str(tmp_path)), ruling_id)
    assert rows[CC].intent == "record-only" and rows[CC].mode == "record-only"


def test_a_foreign_ruling_is_never_returned_and_only_stamps_the_window(
        tmp_path):
    ruling_id = _arm(tmp_path)
    _write_log(
        _row(ruling_id="r-aaaaaaaaaaaa", outcome="clean",
             ts="2026-01-01T00:00:00Z"),
        _row(ruling_id=ruling_id, outcome="clean"),
    )
    result = api.ruling_checks(str(tmp_path))
    assert {row.ruling_id for row in result.rows} == {ruling_id}
    assert result.window_since == "2026-01-01T00:00:00Z"
    assert "r-aaaaaaaaaaaa" not in json.dumps(result)


def test_a_ruling_without_a_check_has_no_rows(tmp_path):
    refutations.assert_ruling(
        subject="plain", verdict="a rule with no check", scope="s",
        evidence=["issue:1"], channel="cli-agent", project_dir=str(tmp_path))
    assert api.ruling_checks(str(tmp_path)).rows == ()


def test_machine_hooks_list_the_project_less_rows_by_host(tmp_path):
    _arm(tmp_path)
    _write_log(_row(cause="no-match", host="codex", ts="2026-09-06T09:00:00Z"),
               _row(cause="no-match", host="codex", ts="2026-09-06T12:00:00Z"),
               _row(cause="no-match", host=CC))
    assert api.ruling_checks(str(tmp_path)).machine_hooks == (
        (CC, TS), ("codex", "2026-09-06T12:00:00Z"))


def test_the_result_is_plain_data(tmp_path):
    _arm(tmp_path)
    result = api.ruling_checks(str(tmp_path))
    assert isinstance(result.rows, tuple)
    json.dumps(result)


def test_an_unreadable_log_raises_never_zero(tmp_path):
    _arm(tmp_path)
    path = config.log_dir() / "checks.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfe not utf-8\n")
    with pytest.raises(api.RulingChecksUnreadable):
        api.ruling_checks(str(tmp_path))


def test_an_unreadable_ledger_raises_never_zero(tmp_path, monkeypatch):
    _arm(tmp_path)
    monkeypatch.setattr(refutations, "read_events",
                        lambda *a, **kw: refutations.Events([], "os error"))
    with pytest.raises(api.RulingChecksUnreadable):
        api.ruling_checks(str(tmp_path))


def test_a_ledger_read_that_explodes_raises_never_zero(tmp_path, monkeypatch):
    _arm(tmp_path)
    monkeypatch.setattr(refutations, "read_events",
                        lambda *a, **kw: (_ for _ in ()).throw(OSError("x")))
    with pytest.raises(api.RulingChecksUnreadable):
        api.ruling_checks(str(tmp_path))


def test_a_layer_that_cannot_be_read_raises_never_skips(tmp_path, monkeypatch):
    _arm(tmp_path)
    monkeypatch.setattr(refutations.config, "layer_scopes",
                        lambda _p: (_ for _ in ()).throw(OSError("x")))
    with pytest.raises(api.RulingChecksUnreadable):
        api.ruling_checks(str(tmp_path))


def test_a_layer_ledger_that_cannot_be_vouched_for_raises(tmp_path, monkeypatch):
    # The layer resolves, but its ledger scan cannot vouch for the file. The
    # lenient read would list nothing from it; this read must refuse.
    _arm(tmp_path)
    layer = tmp_path / "layer"
    own_read = refutations.read_events
    monkeypatch.setattr(refutations.config, "layer_scopes",
                        lambda _p: [str(layer)])
    monkeypatch.setattr(
        refutations, "read_events",
        lambda p, *a, **kw: (refutations.Events([], "undecodable byte")
                             if str(p) == str(layer) else own_read(p, *a, **kw)))
    with pytest.raises(api.RulingChecksUnreadable):
        api.ruling_checks(str(tmp_path))
    assert refutations.inherited_active(str(tmp_path)) == []


def _inherited(ruling_id, *, layer="/layer", check=None):
    return {"refutation_id": ruling_id, "polarity": "ruling",
            "state": "active", "check_lifecycle": "armed",
            "check": check if check is not None else {
                "match": "x", "body": "", "intent": "enforce"},
            "inherited_from": layer}


def test_an_inherited_ruling_is_listed_with_its_layer_and_layer_wide_counts(
        tmp_path, monkeypatch):
    own = _arm(tmp_path)
    monkeypatch.setattr(refutations, "inherited_checked_strict",
                        lambda _p: [_inherited("r-bbbbbbbbbbbb")])
    _write_log(_row(ruling_id="r-bbbbbbbbbbbb", outcome="violation"))
    result = api.ruling_checks(str(tmp_path))
    row = _by(result, "r-bbbbbbbbbbbb")[CC]
    assert row.inherited_from == "/layer" and row.violation == 1
    assert row.lifecycle == "armed" and row.mode == "enforce"
    assert _by(result, own)[CC].inherited_from == ""


def test_an_own_active_copy_wins_over_the_inherited_one(tmp_path, monkeypatch):
    own = _arm(tmp_path)
    monkeypatch.setattr(refutations, "inherited_checked_strict",
                        lambda _p: [_inherited(own)])
    rows = [row for row in api.ruling_checks(str(tmp_path)).rows
            if row.ruling_id == own and row.host == CC]
    assert len(rows) == 1 and rows[0].inherited_from == ""


def test_a_retired_own_copy_does_not_hide_the_active_inherited_one(
        tmp_path, monkeypatch):
    own = _arm(tmp_path)
    refutations.retire(own, channel="cli-tty", project_dir=str(tmp_path))
    monkeypatch.setattr(refutations, "inherited_checked_strict",
                        lambda _p: [_inherited(own)])
    lifecycles = {row.lifecycle: row.inherited_from
                  for row in api.ruling_checks(str(tmp_path)).rows
                  if row.ruling_id == own and row.host == CC}
    assert lifecycles == {"disarmed": "", "armed": "/layer"}


def test_an_inherited_ruling_without_a_check_has_no_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(refutations, "inherited_checked_strict",
                        lambda _p: [{**_inherited("r-cccccccccccc"),
                                     "check": None}])
    assert api.ruling_checks(str(tmp_path)).rows == ()


def test_the_log_fold_is_the_one_checks_uses(tmp_path):
    """One counting rule: the API's per-host counts equal the summary's."""
    ruling_id = _arm(tmp_path)
    _write_log(_row(ruling_id=ruling_id, outcome="clean"),
               _row(ruling_id=ruling_id, outcome="violation",
                    decision_emitted="deny", host="codex"))
    summary = checks.firing_summary(str(tmp_path))
    rows = _by(api.ruling_checks(str(tmp_path)), ruling_id)
    for host in (CC, "codex"):
        fold = summary.rulings[(ruling_id, host)]
        assert (rows[host].fired, rows[host].clean, rows[host].violation,
                rows[host].denied) == (fold["fired"], fold["clean"],
                                       fold["violation"], fold["denied"])


# ---- the vocabulary census: every documented code set is pinned to its source


_SITE = Path(__file__).parents[2] / "website"
DOCS = [_SITE / "docs/reference/python-api.md",
        _SITE / "i18n/es/docusaurus-plugin-content-docs/current/"
                "reference/python-api.md"]

DOCUMENTED_MODES = ("unsupported", "record-only", "warn", "enforce", "unknown")
DOCUMENTED_INTENTS = ("enforce", "warn", "record-only")
DOCUMENTED_LIFECYCLES = ("armed", "disarmed", "proposed")
DOCUMENTED_OUTCOMES = ("clean", "violation", "unresolved")
DOCUMENTED_LOG_STATES = ("read", "absent")


def test_each_documented_code_set_is_pinned_to_its_source():
    """Growth in a source vocabulary fails here, so the contract page and the
    api docstring are revised in the same change instead of silently lying:
    a new mode, intent, lifecycle or outcome is a breaking commit."""
    assert checks_host.MODES + (checks_read.UNKNOWN_MODE,) == DOCUMENTED_MODES
    assert tuple(checks_host.INTENTS) == DOCUMENTED_INTENTS
    assert set(refutations.CHECK_LIFECYCLES.values()) == set(
        DOCUMENTED_LIFECYCLES)
    # A state with no lifecycle would read as `proposed`: every state is named.
    assert set(refutations.CHECK_LIFECYCLES) == set(refutations.STATES)
    assert tuple(checks.OUTCOMES) == DOCUMENTED_OUTCOMES


def test_every_profile_mode_cap_is_a_documented_mode():
    for profile in checks_host.PROFILES.values():
        assert set(profile.mode_caps.values()) <= set(DOCUMENTED_MODES)


def test_the_fold_assigns_exactly_the_documented_lifecycles(tmp_path):
    proposed = _propose(tmp_path, subject="a", match="gh pr create")
    armed = _arm(tmp_path, subject="b", match="gh release create")
    disarmed = _arm(tmp_path, subject="c", match="gh issue create")
    refutations.retire(disarmed, channel="cli-tty", project_dir=str(tmp_path))
    seen = {row.lifecycle for row in api.ruling_checks(str(tmp_path)).rows
            if row.ruling_id in (proposed, armed, disarmed)}
    assert seen == set(DOCUMENTED_LIFECYCLES)


def test_the_documented_log_states_are_the_ones_read_returns(tmp_path):
    _arm(tmp_path)
    assert api.ruling_checks(str(tmp_path)).log_state == "absent"
    _write_log(_row())
    assert api.ruling_checks(str(tmp_path)).log_state == "read"
    assert set(DOCUMENTED_LOG_STATES) == {"read", "absent"}


@pytest.mark.parametrize("words", [DOCUMENTED_MODES, DOCUMENTED_INTENTS,
                                   DOCUMENTED_LIFECYCLES, DOCUMENTED_LOG_STATES])
def test_the_api_docstring_names_every_code(words):
    for word in words:
        assert f"`{word}`" in api.__doc__, word


@pytest.mark.parametrize("path", DOCS, ids=["en", "es"])
def test_the_reference_page_names_every_field_and_code(path):
    text = path.read_text(encoding="utf-8")
    section = text[text.index("`api.ruling_checks("):]
    section = section[:section.index("\n## ")]
    for word in (DOCUMENTED_MODES + DOCUMENTED_INTENTS + DOCUMENTED_LIFECYCLES
                 + DOCUMENTED_LOG_STATES + DOCUMENTED_OUTCOMES):
        assert f"`{word}`" in section, word
    for field in (checks_read.RulingCheckRow._fields
                  + checks_read.RulingChecks._fields):
        assert field in section, field
    assert "RulingChecksUnreadable" in section and "window_since" in section
