"""`api.recall_by_session`: how recall served each of a list of session ids,
read from the delivery log, and never a zero row by another name."""

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from daimon_briefing import api, config, jsonl, recall_telemetry

BASE = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
ITEM = {"item_id": "o-abc123", "session_id": "origin-1",
        "project_slug": "-other-project", "match_score": 0.4, "term_hits": 2}


@pytest.fixture(autouse=True)
def _log_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.delenv("DAIMON_TENANT_SCOPED", raising=False)


def _at(seconds: int) -> str:
    return (BASE + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _push(session, rows=(ITEM,), *, seconds=0, project=None,
          surface="recall-inject"):
    recall_telemetry.record(
        list(rows), query_terms=["gateway"], surface=surface,
        injected_into=session, session_project=project,
        now=BASE + timedelta(seconds=seconds))


def _pull(session, rows=(ITEM,), *, seconds=0, via="mcp"):
    recall_telemetry.record(
        list(rows), query_terms=["gateway"], surface="recall-search",
        injected_into=session, via=via, now=BASE + timedelta(seconds=seconds))


def _raw(*lines) -> Path:
    path = config.recall_delivery_log()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as handle:
        for line in lines:
            if isinstance(line, dict):
                line = json.dumps(line)
            if isinstance(line, str):
                line = line.encode()
            handle.write(line + b"\n")
    return path


def _row(session, at, surface="recall-inject", **extra):
    row = {"at": at, "surface": surface, "injected_into": session,
           "item_id": "o-raw", "match_score": 0.5}
    row.update(extra)
    return row


def _empty(session, at, surface="recall-inject", **extra):
    return _row(session, at, surface, item_id=None, match_score=None,
                rendered_chars=0, **extra)


# ---- shape, presence and counts ----


def test_the_result_and_row_field_order_is_the_contract():
    assert api.RecallBySession._fields == (
        "log_state", "earliest_ts", "sessions", "invalid", "invalid_count",
        "retention_days")
    assert api.SessionRecall._fields == (
        "injections", "items_pushed", "pulls", "pulls_empty",
        "items_pulled", "first_ts", "last_ts", "project")


def test_counts_events_and_items_of_one_life():
    _push("s-1", [ITEM, ITEM], seconds=0, project="-live")
    _push("s-1", [ITEM], seconds=10, project="-live")
    _pull("s-1", [ITEM, ITEM, ITEM], seconds=20)
    _pull("s-1", [], seconds=30, via="cli")
    result = api.recall_by_session(["s-1"])
    assert result.log_state == "read"
    assert result.retention_days == recall_telemetry.RETENTION_DAYS
    assert result.earliest_ts == _at(0)
    assert result.sessions == {"s-1": api.SessionRecall(
        injections=2, items_pushed=3, pulls=2, pulls_empty=1,
        items_pulled=3, first_ts=_at(0), last_ts=_at(30), project="-live")}
    assert (result.invalid, result.invalid_count) == ((), 0)


def test_an_empty_only_session_is_present_with_zeros():
    _push("s-empty", [], seconds=5, project="-live")
    row = api.recall_by_session(["s-empty"]).sessions["s-empty"]
    assert row == api.SessionRecall(0, 0, 0, 0, 0, _at(5), _at(5), "-live")


def test_a_pull_only_session_and_a_made_up_id_are_not_keys():
    _pull("s-pull-only")
    _push("s-real")
    result = api.recall_by_session(["s-pull-only", "s-made-up", "s-real"])
    assert list(result.sessions) == ["s-real"]


def test_action_recall_rows_neither_seed_nor_count():
    _push("s-act", surface="action-recall")
    _push("s-1")
    _push("s-1", surface="action-recall", seconds=40)
    result = api.recall_by_session(["s-act", "s-1"])
    assert list(result.sessions) == ["s-1"]
    assert result.sessions["s-1"].injections == 1
    assert result.sessions["s-1"].last_ts == _at(0)


def test_a_pull_before_the_first_push_is_still_counted():
    _pull("s-1", seconds=1)
    _push("s-1", seconds=2)
    row = api.recall_by_session(["s-1"]).sessions["s-1"]
    assert (row.pulls, row.first_ts) == (1, _at(1))


@pytest.mark.parametrize("empty_first", [True, False])
def test_a_same_second_pull_is_one_event_and_not_empty(empty_first):
    _push("s-1")
    halves = [[], [ITEM]] if empty_first else [[ITEM], []]
    for rows in halves:
        _pull("s-1", rows, seconds=7)
    row = api.recall_by_session(["s-1"]).sessions["s-1"]
    assert (row.pulls, row.pulls_empty, row.items_pulled) == (1, 0, 1)


def test_two_surfaces_in_one_second_are_two_pulls():
    _push("s-1")
    _pull("s-1", [], seconds=7, via="cli")
    _pull("s-1", [], seconds=7, via="mcp")
    row = api.recall_by_session(["s-1"]).sessions["s-1"]
    assert (row.pulls, row.pulls_empty) == (2, 2)


def test_figures_agree_with_stats_for_every_session_stats_shows():
    _push("s-a", [ITEM, ITEM], seconds=0)
    _push("s-a", [ITEM], seconds=1)
    _pull("s-a", [ITEM, ITEM], seconds=2)
    _pull("s-a", [], seconds=3, via="cli")
    _push("s-b", [], seconds=4)          # empty placeholder first
    _push("s-b", [ITEM], seconds=5)
    _pull("s-b", [ITEM], seconds=6, via="cli")
    _push("s-empty", [], seconds=7)      # stats hides it, the read shows it
    _pull("s-empty", [ITEM], seconds=8)  # stats drops it, the read counts it
    shown = recall_telemetry.stats(now=BASE)["lifetime"]["follow_through"]
    read = api.recall_by_session(["s-a", "s-b", "s-empty"]).sessions
    assert set(shown) == {"s-a", "s-b"}
    for session, figures in shown.items():
        got = read[session]
        assert (got.injections, got.pulls, got.items_pushed,
                got.items_pulled) == (
            figures["injections"], figures["pulls"],
            figures["injection_rows"], figures["pull_rows"]), session
    assert (read["s-empty"].injections, read["s-empty"].pulls) == (0, 1)


def test_stats_is_unchanged_by_the_shared_helpers():
    """Golden: the follow-through subtree of `stats` for a log with an
    empty-before-real push, byte for byte, key order included."""
    _push("s-empty-first", [], seconds=0)
    _push("s-second", [ITEM], seconds=1)
    _push("s-empty-first", [ITEM], seconds=2)
    _pull("s-second", [ITEM], seconds=3, via="cli")
    _pull("s-second", [ITEM], seconds=3, via="mcp")
    _pull("s-unknown", [ITEM], seconds=4)
    lifetime = recall_telemetry.stats(now=BASE)["lifetime"]
    assert json.dumps(lifetime["follow_through"]) == json.dumps({
        "s-second": {"injections": 1, "injection_rows": 1, "pulls": 2,
                     "pull_rows": 2, "by_via": {"cli": 1, "mcp": 1}},
        "s-empty-first": {"injections": 1, "injection_rows": 1, "pulls": 0,
                          "pull_rows": 0, "by_via": {}}})
    assert lifetime["by_surface_calls"] == {
        "recall-inject": 3, "recall-search": 3}


# ---- project ----


def test_project_is_the_first_session_project_and_never_an_items():
    _raw(_row("s-1", _at(0), project_slug="-item-origin"),
         _row("s-1", _at(1), session_project="-first"),
         _row("s-1", _at(2), session_project="-later"),
         _row("s-old", _at(3), project_slug="-item-origin"))
    sessions = api.recall_by_session(["s-1", "s-old"]).sessions
    assert sessions["s-1"].project == "-first"
    assert sessions["s-old"].project is None


def test_a_pull_row_never_sets_the_project():
    _raw(_row("s-1", _at(0)),
         _row("s-1", _at(1), "recall-search", session_project="-elsewhere"))
    assert api.recall_by_session(["s-1"]).sessions["s-1"].project is None


def test_a_non_string_session_project_is_ignored():
    _raw(_row("s-1", _at(0), session_project=["x"]),
         _row("s-1", _at(1), session_project=""))
    assert api.recall_by_session(["s-1"]).sessions["s-1"].project is None


# ---- stamps ----


def test_stamps_are_the_minimum_and_maximum_whatever_the_file_order():
    _raw(_row("s-1", _at(50)), _row("s-1", _at(10)), _row("s-1", _at(90)),
         _row("s-1", _at(30)))
    row = api.recall_by_session(["s-1"]).sessions["s-1"]
    assert (row.first_ts, row.last_ts) == (_at(10), _at(90))


def test_stamps_compare_as_times_not_as_text():
    _raw(_row("s-1", "2026-12-1T9:00:00Z"), _row("s-1", _at(0)))
    row = api.recall_by_session(["s-1"]).sessions["s-1"]
    assert (row.first_ts, row.last_ts) == ("2026-12-1T9:00:00Z", _at(0))


def test_a_malformed_stamp_counts_one_event_and_gives_no_stamp():
    _raw(_row("s-1", "yesterday"), _row("s-1", None))
    result = api.recall_by_session(["s-1"])
    row = result.sessions["s-1"]
    assert (row.injections, row.items_pushed) == (1, 2)
    assert (row.first_ts, row.last_ts, result.earliest_ts) == ("", "", "")


def test_earliest_ts_is_the_whole_logs_and_moves_when_rows_age_out():
    _raw(_row("s-other", _at(-500)), _row("s-1", _at(0)))
    assert api.recall_by_session(["s-1"]).earliest_ts == _at(-500)
    config.recall_delivery_log().write_text(
        json.dumps(_row("s-1", _at(0))) + "\n", encoding="utf-8")
    assert api.recall_by_session(["s-1"]).earliest_ts == _at(0)


# ---- ids ----


def test_ids_are_cleaned_deduplicated_and_kept_in_input_order():
    _push("s-b", seconds=0)
    _push("s-a", seconds=1)
    result = api.recall_by_session(iter([" s-a ", "s-b", "s-a", "S-A"]))
    assert list(result.sessions) == ["s-a", "s-b"]
    assert result.invalid_count == 0


def test_bad_ids_are_reported_and_bounded():
    bad = ["a b", 'q"uote', "new\nline", "x" * 129, "", 7, None, b"s-1"]
    result = api.recall_by_session(bad)
    assert result.invalid == tuple(bad)
    assert result.invalid_count == len(bad)
    many = api.recall_by_session([f"bad id {n}" for n in range(250)])
    assert many.invalid == tuple(f"bad id {n}" for n in range(100))
    assert many.invalid_count == 250


@pytest.mark.parametrize("ids", ["s-1", b"s-1"])
def test_a_bare_string_is_refused(ids):
    with pytest.raises(TypeError):
        api.recall_by_session(ids)


def test_an_old_row_with_an_unclean_id_is_unreachable():
    _raw(_row(" s-space ", _at(0)), _row("y" * 129, _at(1)))
    result = api.recall_by_session(["s-space", " s-space ", "y" * 129])
    assert result.sessions == {}


def test_an_empty_list_is_a_probe():
    _push("s-1", seconds=3)
    result = api.recall_by_session([])
    assert (result.log_state, result.earliest_ts, result.sessions) == (
        "read", _at(3), {})


# ---- log states ----


def test_no_log_is_absent_not_zero():
    result = api.recall_by_session(["s-1"])
    assert result == api.RecallBySession(
        "absent", "", {}, (), 0, recall_telemetry.RETENTION_DAYS)


def test_a_zero_byte_log_is_read_with_no_stamp():
    _raw()
    result = api.recall_by_session(["s-1"])
    assert (result.log_state, result.earliest_ts) == ("read", "")


def test_a_torn_tail_is_degraded_and_the_rows_are_served():
    _raw(_row("s-1", _at(0)), '{"at": "2026')
    result = api.recall_by_session(["s-1"])
    assert result.log_state == "degraded"
    assert result.sessions["s-1"].injections == 1


def test_a_split_row_is_degraded():
    line = json.dumps(_row("s-1", _at(0), item_id="a\u2028b"),
                      ensure_ascii=False)
    head, tail = line.split("\u2028")
    _raw(head, tail)
    assert api.recall_by_session(["s-1"]).log_state == "degraded"


def test_a_log_of_only_garbage_is_degraded_and_never_read():
    _raw("<<<<<<< HEAD", ">>>>>>> other")
    result = api.recall_by_session(["s-1"])
    assert (result.log_state, result.earliest_ts, result.sessions) == (
        "degraded", "", {})


def test_an_undecodable_log_raises_unreadable():
    _raw(_row("s-1", _at(0)), b"\xff\xfe")
    with pytest.raises(api.RecallBySessionError) as caught:
        api.recall_by_session(["s-1"])
    assert caught.value.code == "unreadable"


def test_a_log_that_cannot_be_opened_raises_unreadable():
    config.recall_delivery_log().mkdir(parents=True)
    with pytest.raises(api.RecallBySessionError) as caught:
        api.recall_by_session(["s-1"])
    assert caught.value.code == "unreadable"


def test_a_transient_failure_raises_unreadable(monkeypatch):
    monkeypatch.setattr(recall_telemetry.jsonl, "read", lambda path: jsonl.Read(
        jsonl.Health.TRANSIENT, [], detail="EAGAIN"))
    with pytest.raises(api.RecallBySessionError) as caught:
        api.recall_by_session([])
    assert caught.value.code == "unreadable"


# ---- tenant scope ----


def test_a_tenant_scoped_host_is_refused_before_any_read(monkeypatch):
    monkeypatch.setenv("DAIMON_TENANT_SCOPED", "1")

    def touched(path):
        raise AssertionError("the log was read on a tenant-scoped host")

    monkeypatch.setattr(recall_telemetry.jsonl, "read", touched)

    def ids():
        raise AssertionError("the ids were consumed")
        yield

    with pytest.raises(api.RecallBySessionError) as caught:
        api.recall_by_session(ids())
    assert caught.value.code == "tenant_scoped"
    assert "DAIMON_TENANT_SCOPED" in str(caught.value)
    assert isinstance(caught.value, RuntimeError)


# ---- no recall text, and the documentation ----


def test_no_recall_text_or_item_id_is_returned():
    _raw(_row("s-1", _at(0), item_id="o-secret", text="SECRET TEXT",
              query="SECRET QUERY", session_id="origin-secret",
              project_slug="-secret-origin"))
    assert "secret" not in repr(api.recall_by_session(["s-1"])).lower()


_SITE = Path(__file__).parents[2] / "website"
DOCS = [_SITE / "docs/reference/python-api.md",
        _SITE / "i18n/es/docusaurus-plugin-content-docs/current/"
                "reference/python-api.md"]
STATES = ("read", "degraded", "absent")
CODES = ("tenant_scoped", "unreadable")


def _names():
    return api.RecallBySession._fields + api.SessionRecall._fields


@pytest.mark.parametrize("path", DOCS, ids=["en", "es"])
def test_the_reference_page_names_every_field_state_and_code(path):
    text = path.read_text(encoding="utf-8")
    section = text[text.index("`api.recall_by_session("):]
    section = section[:section.index("\n## ")]
    for word in STATES + CODES:
        assert f"`{word}`" in section, word
    for field in _names():
        assert re.search(rf"\b{field}\b", section), field
    for name in ("RecallBySessionError", "DAIMON_LOG_DIR",
                 "DAIMON_TENANT_SCOPED"):
        assert name in section, name


def test_the_api_docstring_names_every_field_state_and_code():
    doc = api.__doc__
    section = doc[doc.index("Recall by session (`recall_by_session`)"):]
    section = section[:section.index("Serialize liveness")]
    for word in STATES + CODES:
        assert f"`{word}`" in section, word
    for field in _names():
        assert re.search(rf"\b{field}\b", section), field
