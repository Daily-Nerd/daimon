import json
from datetime import datetime, timedelta, timezone

import pytest

from daimon_briefing import recall_telemetry


def test_record_writes_one_structured_row_per_delivery(tmp_path, monkeypatch):
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    rows = [{"item_id": "o-abc123", "session_id": "S-1",
             "project_slug": "-repo", "match_score": 0.42,
             "term_hits": 3}]
    recall_telemetry.record(
        rows, query_terms=["gateway", "api_key=secretvalue"],
        surface="recall-inject",
        now=datetime(2026, 9, 11, tzinfo=timezone.utc),
    )
    payload = json.loads((log / "recall-delivery.jsonl").read_text())
    assert payload["item_id"] == "o-abc123"
    assert payload["match_score"] == 0.42
    assert payload["term_hits"] == 3
    assert payload["query_term_count"] == 2


def test_record_writes_rank_score_beside_match_score(tmp_path, monkeypatch):
    # #1073: the rank the delivering surface's sort actually used, next to
    # the raw bm25 match_score — the two differ on a demoted (superseded or
    # invalidated) row, and match_score alone cannot tell the two apart.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    recall_telemetry.record(
        [{"item_id": "o-abc123", "match_score": 0.42, "rank_score": 0.294}],
        query_terms=["gateway"],
        surface="recall-inject",
        now=datetime(2026, 9, 19, tzinfo=timezone.utc),
    )
    payload = json.loads((log / "recall-delivery.jsonl").read_text())
    assert payload["match_score"] == 0.42
    assert payload["rank_score"] == 0.294


def test_record_normalizes_an_invalid_rank_score_to_none(tmp_path, monkeypatch):
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    recall_telemetry.record(
        [{"item_id": "o-bad-rank", "match_score": 0.5,
          "rank_score": "not-a-rank"},
         {"item_id": "o-no-rank", "match_score": 0.5}],
        query_terms=["gateway"],
        surface="recall-inject",
        now=datetime(2026, 9, 19, tzinfo=timezone.utc),
    )
    rows = [json.loads(line) for line in
            (log / "recall-delivery.jsonl").read_text().splitlines()]
    assert rows[0]["rank_score"] is None
    assert rows[1]["rank_score"] is None


def test_record_normalizes_invalid_values_and_accepts_naive_time(
        tmp_path, monkeypatch):
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    recall_telemetry.record(
        [{"item_id": "o-invalid", "match_score": "not-a-score",
          "term_hits": True}],
        query_terms=["  ", "gateway"],
        surface="recall-search",
        now=datetime(2026, 9, 11),
    )
    payload = json.loads((log / "recall-delivery.jsonl").read_text())
    assert payload["at"] == "2026-09-11T00:00:00Z"
    assert payload["match_score"] is None
    assert payload["term_hits"] is None
    assert payload["query_term_count"] == 1


def test_record_carries_the_rendered_width_and_normalizes_the_rest(
        tmp_path, monkeypatch):
    # #1030: width now varies by slot, so the ledger records what each delivery
    # actually rendered. Surfaces that render no cut (recall-search) send no
    # such fields and must not acquire invented ones, and a wrong-typed value
    # is dropped the same way a wrong-typed score is.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    recall_telemetry.record(
        [{"item_id": "o-wide", "rendered_chars": 320, "truncated": True},
         {"item_id": "o-short", "rendered_chars": 41, "truncated": False},
         {"item_id": "o-plain"},
         {"item_id": "o-bad", "rendered_chars": "320", "truncated": 1}],
        query_terms=["ledger"],
        surface="recall-inject",
        now=datetime(2026, 9, 14, tzinfo=timezone.utc),
    )
    rows = [json.loads(line) for line in
            (log / "recall-delivery.jsonl").read_text().splitlines()]
    assert [r["rendered_chars"] for r in rows] == [320, 41, None, None]
    assert [r["truncated"] for r in rows] == [True, False, None, None]


def test_record_carries_the_hint_form_and_defaults_to_none(tmp_path, monkeypatch):
    # #1036: which hint rendering (shell command vs named MCP tool) a delivery
    # actually carried, so the two can be compared later. Omitting the
    # argument (every call site that predates #1036) must record None rather
    # than inventing a value.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    recall_telemetry.record(
        [{"item_id": "o-tool"}], query_terms=["ledger"],
        surface="recall-inject", hint_form="tool",
        now=datetime(2026, 9, 15, tzinfo=timezone.utc),
    )
    recall_telemetry.record(
        [{"item_id": "o-shell"}], query_terms=["ledger"],
        surface="recall-inject", hint_form="shell",
        now=datetime(2026, 9, 15, tzinfo=timezone.utc),
    )
    recall_telemetry.record(
        [{"item_id": "o-legacy-call"}], query_terms=["ledger"],
        surface="recall-inject",
        now=datetime(2026, 9, 15, tzinfo=timezone.utc),
    )
    rows = [json.loads(line) for line in
            (log / "recall-delivery.jsonl").read_text().splitlines()]
    assert [r["hint_form"] for r in rows] == ["tool", "shell", None]


def test_record_carries_the_injecting_session_and_defaults_to_unknown(
        tmp_path, monkeypatch):
    # #1043: `session_id` stays the CAPTURING session (provenance); a
    # separate field carries which live session the row was injected into.
    # Omitting the argument (every call site that predates #1043) must
    # record None rather than inventing a value or reusing `session_id`.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    recall_telemetry.record(
        [{"item_id": "o-live", "session_id": "S-captured"}],
        query_terms=["ledger"], surface="recall-inject",
        injected_into="S-live-session",
        now=datetime(2026, 9, 15, tzinfo=timezone.utc),
    )
    recall_telemetry.record(
        [{"item_id": "o-legacy-call", "session_id": "S-captured"}],
        query_terms=["ledger"], surface="recall-inject",
        now=datetime(2026, 9, 15, tzinfo=timezone.utc),
    )
    rows = [json.loads(line) for line in
            (log / "recall-delivery.jsonl").read_text().splitlines()]
    assert rows[0]["session_id"] == "S-captured"
    assert rows[0]["injected_into"] == "S-live-session"
    assert rows[1]["session_id"] == "S-captured"
    assert rows[1]["injected_into"] is None


def test_stats_breaks_down_deliveries_by_injected_into_and_hint_form(
        tmp_path, monkeypatch):
    # #1043: the follow-through comparison (hint_form tool vs shell) needs a
    # per-injecting-session denominator without reading the raw file.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    now = datetime(2026, 9, 15, tzinfo=timezone.utc)
    recall_telemetry.record(
        [{"item_id": "o-1"}], query_terms=["x"], surface="recall-inject",
        hint_form="tool", injected_into="S-a", now=now)
    recall_telemetry.record(
        [{"item_id": "o-2"}], query_terms=["x"], surface="recall-inject",
        hint_form="shell", injected_into="S-a", now=now)
    recall_telemetry.record(
        [{"item_id": "o-3"}], query_terms=["x"], surface="recall-inject",
        hint_form="tool", injected_into="S-b", now=now)
    # A legacy-shaped call: no injected_into at all, must bucket as unknown
    # rather than being dropped or crashing the aggregation.
    recall_telemetry.record(
        [{"item_id": "o-4"}], query_terms=["x"], surface="recall-search",
        now=now)
    out = recall_telemetry.stats(now=now)
    by_session = out["lifetime"]["by_injected_into"]
    assert by_session["S-a"]["deliveries"] == 2
    assert by_session["S-a"]["by_hint_form"] == {"tool": 1, "shell": 1}
    assert by_session["S-b"]["deliveries"] == 1
    assert by_session["S-b"]["by_hint_form"] == {"tool": 1}
    assert by_session["unknown"]["deliveries"] == 1
    assert by_session["unknown"]["by_hint_form"] == {"unknown": 1}


def test_stats_reads_a_legacy_row_missing_the_injected_into_key(
        tmp_path, monkeypatch):
    # Rows written before this field existed carry no `injected_into` key at
    # all, not a null one. Reading them back must not raise, and they must
    # bucket as unknown rather than being mistaken for provenance.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    log.mkdir()
    (log / "recall-delivery.jsonl").write_text(
        json.dumps({"at": "2026-09-11T00:00:00Z", "surface": "recall-inject",
                    "session_id": "S-captured", "match_score": 0.5,
                    "term_hits": 1}) + "\n",
        encoding="utf-8",
    )
    out = recall_telemetry.stats(now=datetime(2026, 9, 11, tzinfo=timezone.utc))
    assert out["lifetime"]["deliveries"] == 1
    assert out["lifetime"]["by_injected_into"]["unknown"]["deliveries"] == 1


def test_stats_reads_a_legacy_row_missing_the_hint_form_key(tmp_path, monkeypatch):
    # #1036: rows written before this field existed carry no `hint_form` key
    # at all, not a null one. Reading them back must not raise.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    log.mkdir()
    (log / "recall-delivery.jsonl").write_text(
        json.dumps({"at": "2026-09-11T00:00:00Z", "surface": "recall-inject",
                    "match_score": 0.5, "term_hits": 1}) + "\n",
        encoding="utf-8",
    )
    out = recall_telemetry.stats(now=datetime(2026, 9, 11, tzinfo=timezone.utc))
    assert out["lifetime"]["deliveries"] == 1


def test_record_carries_the_via_and_defaults_to_unknown(tmp_path, monkeypatch):
    # #1053: which surface actually wrote the row — the MCP tool or the CLI
    # command — so tool-versus-shell follow-through has a value to group by.
    # Omitting the argument (every call site that predates #1053) must record
    # None rather than inventing a value; an out-of-vocabulary value is
    # dropped the same way an out-of-vocabulary hint_form is.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    recall_telemetry.record(
        [{"item_id": "o-mcp"}], query_terms=["ledger"],
        surface="recall-search", via="mcp",
        now=datetime(2026, 9, 17, tzinfo=timezone.utc),
    )
    recall_telemetry.record(
        [{"item_id": "o-cli"}], query_terms=["ledger"],
        surface="recall-search", via="cli",
        now=datetime(2026, 9, 17, tzinfo=timezone.utc),
    )
    recall_telemetry.record(
        [{"item_id": "o-legacy-call"}], query_terms=["ledger"],
        surface="recall-search",
        now=datetime(2026, 9, 17, tzinfo=timezone.utc),
    )
    recall_telemetry.record(
        [{"item_id": "o-bogus"}], query_terms=["ledger"],
        surface="recall-search", via="carrier-pigeon",
        now=datetime(2026, 9, 17, tzinfo=timezone.utc),
    )
    rows = [json.loads(line) for line in
            (log / "recall-delivery.jsonl").read_text().splitlines()]
    assert [r["via"] for r in rows] == ["mcp", "cli", None, None]


def test_stats_reads_a_legacy_row_missing_the_via_key(tmp_path, monkeypatch):
    # Rows written before this field existed carry no `via` key at all, not a
    # null one. Reading them back must not raise.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    log.mkdir()
    (log / "recall-delivery.jsonl").write_text(
        json.dumps({"at": "2026-09-11T00:00:00Z", "surface": "recall-search",
                    "match_score": 0.5, "term_hits": 1}) + "\n",
        encoding="utf-8",
    )
    out = recall_telemetry.stats(now=datetime(2026, 9, 11, tzinfo=timezone.utc))
    assert out["lifetime"]["deliveries"] == 1


# ---- #1057: an empty PULL still writes one row; an empty INJECTION does not --


def test_record_writes_one_row_for_an_empty_recall_search_pull_via_mcp(
        tmp_path, monkeypatch):
    # A pull that matched nothing must still register as ONE event —
    # otherwise an agent that followed the hint and got nothing back reads
    # as an agent that never asked.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    recall_telemetry.record(
        [], query_terms=["gateway", "  "], surface="recall-search",
        via="mcp", injected_into="S-live",
        now=datetime(2026, 9, 17, tzinfo=timezone.utc),
    )
    rows = [json.loads(line) for line in
            (log / "recall-delivery.jsonl").read_text().splitlines()]
    assert len(rows) == 1
    assert rows[0] == {
        "at": "2026-09-17T00:00:00Z",
        "surface": "recall-search",
        "item_id": None,
        "session_id": None,
        "injected_into": "S-live",
        "session_project": None,
        "project_slug": None,
        "match_score": None,
        "rank_score": None,
        "term_hits": None,
        "query_term_count": 1,
        "rendered_chars": 0,
        "truncated": False,
        "hint_form": None,
        "via": "mcp",
        "best_refused": None,
    }


def test_record_writes_one_row_for_an_empty_recall_search_pull_via_cli(
        tmp_path, monkeypatch):
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    recall_telemetry.record(
        [], query_terms=["gateway"], surface="recall-search", via="cli",
        now=datetime(2026, 9, 17, tzinfo=timezone.utc),
    )
    rows = [json.loads(line) for line in
            (log / "recall-delivery.jsonl").read_text().splitlines()]
    assert len(rows) == 1
    row = rows[0]
    assert row["via"] == "cli"
    assert row["item_id"] is None
    assert row["match_score"] is None
    assert row["rendered_chars"] == 0
    assert row["truncated"] is False
    assert row["injected_into"] is None


def test_record_writes_one_row_for_an_empty_recall_inject(tmp_path, monkeypatch):
    # #1073 gap 2: an empty pull was silent on two of three surfaces —
    # recall-inject now gets the same honest-empty placeholder recall-search
    # has had since #1057, so a 7-day distribution can see refusals too.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    recall_telemetry.record(
        [], query_terms=["x"], surface="recall-inject", hint_form="tool",
        injected_into="S-live",
        now=datetime(2026, 9, 17, tzinfo=timezone.utc),
    )
    rows = [json.loads(line) for line in
            (log / "recall-delivery.jsonl").read_text().splitlines()]
    assert len(rows) == 1
    row = rows[0]
    assert row["surface"] == "recall-inject"
    assert row["item_id"] is None
    assert row["match_score"] is None
    assert row["rank_score"] is None
    assert row["rendered_chars"] == 0
    assert row["truncated"] is False
    assert row["hint_form"] == "tool"
    assert row["injected_into"] == "S-live"
    assert row["best_refused"] is None


def test_record_writes_one_row_for_an_empty_action_recall(tmp_path, monkeypatch):
    # Same widening, the third surface.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    recall_telemetry.record(
        [], query_terms=["x"], surface="action-recall", hint_form="shell",
        injected_into="S-live",
        now=datetime(2026, 9, 17, tzinfo=timezone.utc),
    )
    rows = [json.loads(line) for line in
            (log / "recall-delivery.jsonl").read_text().splitlines()]
    assert len(rows) == 1
    assert rows[0]["surface"] == "action-recall"
    assert rows[0]["item_id"] is None


def test_record_still_writes_nothing_for_an_empty_call_on_an_unknown_surface(
        tmp_path, monkeypatch):
    # The widening is to the three named delivery surfaces only — an
    # out-of-vocabulary surface (a future caller's typo, or a test double)
    # still writes nothing on an empty call, same as before #1073.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    recall_telemetry.record(
        [], query_terms=["x"], surface="some-other-surface",
        now=datetime(2026, 9, 17, tzinfo=timezone.utc),
    )
    assert not (log / "recall-delivery.jsonl").exists()


def test_record_carries_best_refused_on_the_placeholder_when_a_candidate_existed(
        tmp_path, monkeypatch):
    # #1073: the strongest candidate an active gate turned away, so a floor
    # read can see what an empty result would have cost — distinct from "no
    # candidate matched at all" (best_refused stays None there).
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    recall_telemetry.record(
        [], query_terms=["x"], surface="recall-inject",
        injected_into="S-live", best_refused=0.73,
        now=datetime(2026, 9, 17, tzinfo=timezone.utc),
    )
    row = json.loads((log / "recall-delivery.jsonl").read_text())
    assert row["best_refused"] == 0.73


def test_best_refused_normalizes_an_invalid_value_to_none(tmp_path, monkeypatch):
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    recall_telemetry.record(
        [], query_terms=["x"], surface="recall-inject",
        best_refused="not-a-score",
        now=datetime(2026, 9, 17, tzinfo=timezone.utc),
    )
    row = json.loads((log / "recall-delivery.jsonl").read_text())
    assert row["best_refused"] is None


def test_best_refused_is_absent_by_default_on_a_delivered_row(tmp_path, monkeypatch):
    # `best_refused` is a PLACEHOLDER-only field — a genuine delivered row
    # never carries a demoted candidate's score under this name.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    recall_telemetry.record(
        [{"item_id": "o-1", "match_score": 0.5}],
        query_terms=["x"], surface="recall-inject",
        now=datetime(2026, 9, 17, tzinfo=timezone.utc),
    )
    row = json.loads((log / "recall-delivery.jsonl").read_text())
    assert "best_refused" not in row


def test_summary_excludes_the_empty_pull_row_from_item_counts(
        tmp_path, monkeypatch):
    # The placeholder row for a zero-match pull delivered nothing, so it
    # must not inflate the item counts a real delivery moves — only the
    # follow-through EVENT count (proved separately) sees it.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    now = datetime(2026, 9, 17, tzinfo=timezone.utc)
    recall_telemetry.record(
        [{"item_id": "o-1", "match_score": 0.5}], query_terms=["x"],
        surface="recall-search", via="cli", now=now)
    recall_telemetry.record(
        [], query_terms=["x"], surface="recall-search", via="cli", now=now)
    out = recall_telemetry.stats(now=now)
    summary = out["lifetime"]
    assert summary["deliveries"] == 1
    assert summary["scored"] == 1
    assert summary["by_surface"] == {"recall-search": 1}


def test_stats_follow_through_counts_an_empty_pull_as_one_event_with_zero_rows(
        tmp_path, monkeypatch):
    # An empty recall-search call still registers as ONE pull event, with
    # zero item rows behind it — the same event count a matching pull would
    # have produced, just with nothing delivered.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    now = datetime(2026, 9, 17, tzinfo=timezone.utc)
    recall_telemetry.record(
        [{"item_id": "o-1"}], query_terms=["x"], surface="recall-inject",
        hint_form="tool", injected_into="S-real", now=now)
    recall_telemetry.record(
        [], query_terms=["x"], surface="recall-search", via="mcp",
        injected_into="S-real", now=now)
    out = recall_telemetry.stats(now=now)
    pairing = out["lifetime"]["follow_through"]["S-real"]
    assert pairing["injections"] == 1
    assert pairing["pulls"] == 1
    assert pairing["pull_rows"] == 0
    assert pairing["by_via"] == {"mcp": 1}


def test_follow_through_never_counts_an_empty_recall_inject_as_an_injection(
        tmp_path, monkeypatch):
    # #1073: recall-inject now writes a placeholder on an empty pull too, but
    # nothing was actually injected — counting it as an injection event would
    # inflate the follow-through denominator with a hint that never fired.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    now = datetime(2026, 9, 19, tzinfo=timezone.utc)
    recall_telemetry.record(
        [], query_terms=["x"], surface="recall-inject",
        injected_into="S-empty", now=now)
    recall_telemetry.record(
        [{"item_id": "o-1"}], query_terms=["x"], surface="recall-search",
        via="mcp", injected_into="S-empty", now=now)
    out = recall_telemetry.stats(now=now)
    # No genuine injection ever landed for S-empty, so it must not seed a
    # follow-through bucket at all — the pull naming it pairs with nothing,
    # same rule an agent-supplied bogus session already follows.
    assert out["lifetime"]["follow_through"] == {}


# ---- #1053 fix A/B: clean_session is the ONE validator both the MCP tool
# argument and the hint's session clause go through, so a session the hint
# ever renders is always one the tool will accept back. ---------------------


@pytest.mark.parametrize("value,expected", [
    ("S-now", "S-now"),
    # Kimi's real shape (tests/test_kimi_hook_scripts.py): `session_` prefix
    # plus a UUID — underscore AND hyphens both appear in real ids, so both
    # must be accepted (fix A: the first charset silently dropped every
    # Kimi session, reading that host as permanent zero follow-through).
    ("session_8a1593d9-376b-43d3-abc9-5796eb848fa3",
     "session_8a1593d9-376b-43d3-abc9-5796eb848fa3"),
    # Codex's real shape (tests/test_cli.py:_CODEX_SID): a bare UUID.
    ("019fdf6a-8019-7dd0-b57f-bd20b7ac47e8",
     "019fdf6a-8019-7dd0-b57f-bd20b7ac47e8"),
    ("  S-padded  ", "S-padded"),  # stripped
    ("", None),                     # empty
    ("   ", None),                  # whitespace-only
    ("x" * 128, "x" * 128),         # exactly at the cap
    ("x" * 129, None),              # one over the cap
    ("S with spaces", None),        # a shell/JSON-breaking shape
    ("S;rm -rf /", None),           # command-injection-shaped, rejected on charset alone
    ("S-with-a-\nnewline", None),   # would break the one-line hint contract (fix B)
    ('S-with-a-"quote', None),      # would break the hint's own quoting (fix B)
    (12345, None),                  # non-string
    (["S-now"], None),              # non-string
    (None, None),                   # absent
])
def test_clean_session_accepts_real_shapes_rejects_hostile_input(value, expected):
    assert recall_telemetry.clean_session(value) == expected


def test_stats_pairs_injections_with_same_session_pulls_by_via(
        tmp_path, monkeypatch):
    # #1053: the follow-through summary — for a session that received a
    # recall-inject hint, how many recall-search pulls landed attributed to
    # that SAME live session, split by via (tool vs shell). Two `record()`
    # calls at the same stamp but different `via` are two distinct pull
    # EVENTS (via is part of a pull's identity), so this still reads 2/2
    # under event-counting, and each call wrote exactly one row, so the
    # *_rows totals match too.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    now = datetime(2026, 9, 17, tzinfo=timezone.utc)
    recall_telemetry.record(
        [{"item_id": "o-1"}], query_terms=["x"], surface="recall-inject",
        hint_form="tool", injected_into="S-real", now=now)
    recall_telemetry.record(
        [{"item_id": "o-2"}], query_terms=["x"], surface="recall-search",
        via="mcp", injected_into="S-real", now=now)
    recall_telemetry.record(
        [{"item_id": "o-3"}], query_terms=["x"], surface="recall-search",
        via="cli", injected_into="S-real", now=now)
    out = recall_telemetry.stats(now=now)
    pairing = out["lifetime"]["follow_through"]["S-real"]
    assert pairing["injections"] == 1
    assert pairing["injection_rows"] == 1
    assert pairing["pulls"] == 2
    assert pairing["pull_rows"] == 2
    assert pairing["by_via"] == {"mcp": 1, "cli": 1}


def test_stats_follow_through_counts_calls_not_rows_for_a_multi_row_pull(
        tmp_path, monkeypatch):
    # #1053 fix C: `record()` writes one row per delivered item — a real
    # tool pull with limit=20 writes 20 rows for ONE call. Counting rows as
    # pulls would report a single 20-row call as 20 pulls against maybe 2
    # injections, a >100% follow-through rate. Counting EVENTS (one
    # `record()` call = one `at` stamp) does not. Built with the shipping
    # writer and an explicit `now=` per call, never hand-shaped rows.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    inject_stamp = datetime(2026, 9, 17, 12, 0, 0, tzinfo=timezone.utc)
    pull_stamp = datetime(2026, 9, 17, 12, 0, 5, tzinfo=timezone.utc)
    recall_telemetry.record(
        [{"item_id": "o-inject"}], query_terms=["x"], surface="recall-inject",
        hint_form="tool", injected_into="S-busy", now=inject_stamp)
    recall_telemetry.record(
        [{"item_id": f"o-pull-{i}"} for i in range(20)],
        query_terms=["x"], surface="recall-search", via="mcp",
        injected_into="S-busy", now=pull_stamp)
    out = recall_telemetry.stats(now=pull_stamp)
    pairing = out["lifetime"]["follow_through"]["S-busy"]
    assert pairing["injections"] == 1
    assert pairing["injection_rows"] == 1
    assert pairing["pulls"] == 1
    assert pairing["pull_rows"] == 20
    assert pairing["by_via"] == {"mcp": 1}


def test_stats_follow_through_counts_two_separate_calls_as_two_pull_events(
        tmp_path, monkeypatch):
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    inject_stamp = datetime(2026, 9, 17, 12, 0, 0, tzinfo=timezone.utc)
    pull_stamp_a = datetime(2026, 9, 17, 12, 0, 5, tzinfo=timezone.utc)
    pull_stamp_b = datetime(2026, 9, 17, 12, 1, 0, tzinfo=timezone.utc)
    recall_telemetry.record(
        [{"item_id": "o-inject"}], query_terms=["x"], surface="recall-inject",
        hint_form="tool", injected_into="S-busy", now=inject_stamp)
    recall_telemetry.record(
        [{"item_id": "o-pull-a"}], query_terms=["x"], surface="recall-search",
        via="mcp", injected_into="S-busy", now=pull_stamp_a)
    recall_telemetry.record(
        [{"item_id": "o-pull-b"}], query_terms=["x"], surface="recall-search",
        via="mcp", injected_into="S-busy", now=pull_stamp_b)
    out = recall_telemetry.stats(now=pull_stamp_b)
    pairing = out["lifetime"]["follow_through"]["S-busy"]
    assert pairing["pulls"] == 2
    assert pairing["pull_rows"] == 2
    assert pairing["by_via"] == {"mcp": 2}


def test_stats_follow_through_counts_an_injects_rows_as_one_event(
        tmp_path, monkeypatch):
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    now = datetime(2026, 9, 17, tzinfo=timezone.utc)
    recall_telemetry.record(
        [{"item_id": "o-1"}, {"item_id": "o-2"}], query_terms=["x"],
        surface="recall-inject", hint_form="tool", injected_into="S-busy",
        now=now)
    out = recall_telemetry.stats(now=now)
    pairing = out["lifetime"]["follow_through"]["S-busy"]
    assert pairing["injections"] == 1
    assert pairing["injection_rows"] == 2


def test_stats_follow_through_folds_missing_or_unparseable_stamp_rows_into_one_event(
        tmp_path, monkeypatch):
    # Rows with no `at` at all (every row from before recall telemetry
    # existed) or an unparseable one must not be dropped, and must not mint
    # one phantom event per row either — every such pull row for one
    # session, sharing a `via`, folds into ONE shared event.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    log.mkdir()
    rows = [
        {"surface": "recall-inject", "injected_into": "S-legacy",
         "at": "2026-09-11T00:00:00Z"},
        {"surface": "recall-search", "injected_into": "S-legacy", "via": "cli"},
        {"surface": "recall-search", "injected_into": "S-legacy", "via": "cli"},
        {"surface": "recall-search", "injected_into": "S-legacy",
         "at": "not-a-timestamp", "via": "cli"},
    ]
    (log / "recall-delivery.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    out = recall_telemetry.stats(now=datetime(2026, 9, 18, tzinfo=timezone.utc))
    pairing = out["lifetime"]["follow_through"]["S-legacy"]
    assert pairing["injections"] == 1
    assert pairing["pulls"] == 1
    assert pairing["pull_rows"] == 3
    assert pairing["by_via"] == {"cli": 1}


def test_stats_follow_through_ignores_a_pull_with_no_matching_injection(
        tmp_path, monkeypatch):
    # A pull's `injected_into` is agent-supplied, untrusted text — a made-up
    # session id (or one that simply never received a hint) must pair with
    # nothing rather than minting a phantom bucket.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    now = datetime(2026, 9, 17, tzinfo=timezone.utc)
    recall_telemetry.record(
        [{"item_id": "o-made-up"}], query_terms=["x"], surface="recall-search",
        via="mcp", injected_into="S-never-injected", now=now)
    out = recall_telemetry.stats(now=now)
    assert out["lifetime"]["follow_through"] == {}


def test_record_skips_empty_delivery_on_an_unlisted_surface(
        tmp_path, monkeypatch):
    # An empty call on a surface outside the #1073 placeholder set still
    # writes nothing.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    recall_telemetry.record([], query_terms=[], surface="some-other-surface")
    assert not (log / "recall-delivery.jsonl").exists()


def test_record_write_errors_are_swallowed_for_delivered_and_placeholder_rows(
        tmp_path, monkeypatch):
    # Telemetry is best-effort: a blocked log directory must not raise, for a
    # genuine delivery or for the #1057/#1073 honest-empty placeholder row.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    blocked_parent = tmp_path / "blocked"
    blocked_parent.write_text("not a directory", encoding="utf-8")
    monkeypatch.setattr(
        recall_telemetry.config,
        "recall_delivery_log",
        lambda: blocked_parent / "recall-delivery.jsonl",
    )
    recall_telemetry.record(
        [{"item_id": "o-write-error"}],
        query_terms=[],
        surface="recall-search",
    )
    # The #1057/#1073 empty-pull row shares the same best-effort write — a
    # blocked log directory must not raise here either, on any of the three
    # widened surfaces.
    recall_telemetry.record([], query_terms=[], surface="recall-search")
    recall_telemetry.record([], query_terms=[], surface="recall-inject")
    recall_telemetry.record([], query_terms=[], surface="action-recall")


def test_stats_summarizes_rank_score_min_median_max(tmp_path, monkeypatch):
    # #1073: the rank_score block mirrors match_score's shape, so a reader
    # can compare the two without a second query.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    now = datetime(2026, 9, 19, tzinfo=timezone.utc)
    recall_telemetry.record(
        [{"item_id": "o-1", "match_score": 0.8, "rank_score": 0.2},
         {"item_id": "o-2", "match_score": 0.6, "rank_score": 0.6},
         {"item_id": "o-3", "match_score": 0.4, "rank_score": 0.4}],
        query_terms=["x"], surface="recall-inject", now=now)
    out = recall_telemetry.stats(now=now)
    rank = out["lifetime"]["rank_score"]
    assert rank["min"] == 0.2
    assert rank["median"] == 0.4
    assert rank["max"] == 0.6


def test_stats_rank_score_tolerates_old_rows_missing_the_field(
        tmp_path, monkeypatch):
    # Rows written before #1073 carry no `rank_score` key at all — they must
    # not raise and must not contribute to the block (same posture as an
    # unscoreable match_score).
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    log.mkdir()
    (log / "recall-delivery.jsonl").write_text(
        json.dumps({"at": "2026-09-11T00:00:00Z", "surface": "recall-inject",
                    "match_score": 0.5, "term_hits": 1}) + "\n",
        encoding="utf-8",
    )
    out = recall_telemetry.stats(now=datetime(2026, 9, 11, tzinfo=timezone.utc))
    rank = out["lifetime"]["rank_score"]
    assert rank == {"min": None, "median": None, "max": None}


def test_stats_ignores_malformed_rows_and_splits_recent_window(tmp_path, monkeypatch):
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    log.mkdir()
    now = datetime(2026, 9, 11, tzinfo=timezone.utc)
    old = (now - timedelta(days=8)).strftime("%Y-%m-%dT%H:%M:%SZ")
    fresh = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    (log / "recall-delivery.jsonl").write_text(
        "not json\n"
        "[]\n"
        + json.dumps({"at": old, "surface": "recall-inject",
                      "match_score": 0.1, "term_hits": 2}) + "\n"
        + json.dumps({"at": fresh, "surface": "recall-search",
                      "match_score": 0.8, "term_hits": None}) + "\n",
        encoding="utf-8",
    )
    out = recall_telemetry.stats(now=now)
    assert out["lifetime"]["deliveries"] == 2
    assert out["window"]["deliveries"] == 1
    assert out["window"]["by_surface"] == {"recall-search": 1}
    assert out["window"]["match_score"]["median"] == 0.8


def test_stats_handles_invalid_timestamp_and_missing_log(tmp_path, monkeypatch):
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    log.mkdir()
    (log / "recall-delivery.jsonl").write_text(
        json.dumps({"at": "not-a-timestamp", "surface": "recall-search"})
        + "\n",
        encoding="utf-8",
    )
    out = recall_telemetry.stats(now=datetime(2026, 9, 11, tzinfo=timezone.utc))
    assert out["lifetime"]["deliveries"] == 1
    assert out["window"]["deliveries"] == 0

    (log / "recall-delivery.jsonl").unlink()
    out = recall_telemetry.stats()
    assert out["lifetime"]["deliveries"] == 0


# ---- #1058: `by_surface_calls` — events, not rows, per surface -------------


def test_summary_reports_by_surface_calls_as_events_not_rows(tmp_path, monkeypatch):
    # One record() call that delivers 3 rows is 3 ROWS but ONE CALL — the
    # `daimon stats` recall block must not report "3 items" as "3 uses of
    # recall-inject". `by_surface` still counts rows; `by_surface_calls`
    # counts the distinct `record()` invocation instead.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    now = datetime(2026, 9, 17, tzinfo=timezone.utc)
    recall_telemetry.record(
        [{"item_id": "o-1"}, {"item_id": "o-2"}, {"item_id": "o-3"}],
        query_terms=["x"], surface="recall-inject", now=now)
    out = recall_telemetry.stats(now=now)
    summary = out["lifetime"]
    assert summary["by_surface"] == {"recall-inject": 3}
    assert summary["by_surface_calls"] == {"recall-inject": 1}


def test_summary_counts_an_empty_pull_as_one_recall_search_call(
        tmp_path, monkeypatch):
    # The #1057 placeholder row for a pull that matched nothing carries no
    # item, so `by_surface` never sees it (stays at 0) — but it is still ONE
    # call, and `by_surface_calls` is the only field that says so.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    now = datetime(2026, 9, 17, tzinfo=timezone.utc)
    recall_telemetry.record(
        [], query_terms=["x"], surface="recall-search", via="cli", now=now)
    out = recall_telemetry.stats(now=now)
    summary = out["lifetime"]
    assert summary["by_surface"] == {"recall-search": 0}
    assert summary["by_surface_calls"] == {"recall-search": 1}


def test_summary_counts_an_empty_inject_and_action_recall_as_calls_not_rows(
        tmp_path, monkeypatch):
    # #1073: the same #1057 rule, extended to the two newly-widened
    # surfaces — a placeholder is invisible to `by_surface` but still ONE
    # call each.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    now = datetime(2026, 9, 19, tzinfo=timezone.utc)
    recall_telemetry.record(
        [], query_terms=["x"], surface="recall-inject", now=now)
    recall_telemetry.record(
        [], query_terms=["x"], surface="action-recall", now=now)
    out = recall_telemetry.stats(now=now)
    summary = out["lifetime"]
    assert summary["by_surface"] == {"recall-inject": 0, "action-recall": 0}
    assert summary["by_surface_calls"] == {"recall-inject": 1, "action-recall": 1}
    assert summary["deliveries"] == 0


def test_summary_by_surface_calls_splits_pulls_by_via_like_follow_through(
        tmp_path, monkeypatch):
    # A pull's event key is (`at`, `via`), same as `_follow_through` — two
    # recall-search calls at the SAME stamp but different `via` are two
    # distinct call events, not one.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    now = datetime(2026, 9, 17, tzinfo=timezone.utc)
    recall_telemetry.record(
        [{"item_id": "o-mcp"}], query_terms=["x"], surface="recall-search",
        via="mcp", now=now)
    recall_telemetry.record(
        [{"item_id": "o-cli"}], query_terms=["x"], surface="recall-search",
        via="cli", now=now)
    out = recall_telemetry.stats(now=now)
    assert out["lifetime"]["by_surface_calls"] == {"recall-search": 2}


def test_summary_by_surface_calls_folds_missing_stamp_rows_into_one_event(
        tmp_path, monkeypatch):
    # Same "unknown stamp folds into one event" rule `_event_stamp` and
    # `_follow_through` already apply — a stamp-less recall-inject row must
    # not mint one phantom call per row.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    log.mkdir()
    rows = [
        {"surface": "recall-inject"},
        {"surface": "recall-inject"},
        {"surface": "recall-inject", "at": "not-a-timestamp"},
    ]
    (log / "recall-delivery.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    out = recall_telemetry.stats(now=datetime(2026, 9, 18, tzinfo=timezone.utc))
    assert out["lifetime"]["by_surface_calls"] == {"recall-inject": 1}


def test_summary_by_surface_calls_skips_rows_with_no_usable_surface(
        tmp_path, monkeypatch):
    # A row with no `surface` at all, or a non-string/empty one, contributes
    # to no surface's call count — same guard `_summary`'s own surface-name
    # collection already applies, just reused here for the event tally.
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    log.mkdir()
    rows = [
        {"surface": "recall-inject"},
        {},
        {"surface": ""},
        {"surface": 7},
    ]
    (log / "recall-delivery.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    out = recall_telemetry.stats(now=datetime(2026, 9, 18, tzinfo=timezone.utc))
    assert out["lifetime"]["by_surface_calls"] == {"recall-inject": 1}


# ---- session_project (the live session's resolved project) and the single
# normalization of the stored session id -------------------------------------


def _log_rows(log):
    return [json.loads(line) for line in
            (log / "recall-delivery.jsonl").read_text().splitlines()]


def test_record_stamps_session_project_on_delivered_and_placeholder_rows(
        tmp_path, monkeypatch):
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    recall_telemetry.record(
        [{"item_id": "o-1", "project_slug": "-other"}],
        query_terms=["x"], surface="recall-inject", injected_into="S-1",
        session_project="-own", now=now)
    recall_telemetry.record(
        [], query_terms=["x"], surface="recall-inject", injected_into="S-1",
        session_project="-own", now=now)
    delivered, placeholder = _log_rows(log)
    assert delivered["session_project"] == "-own"
    # A foreign-scope item does not change what the SESSION's project is.
    assert delivered["project_slug"] == "-other"
    assert placeholder["session_project"] == "-own"
    assert placeholder["item_id"] is None


def test_record_without_session_project_writes_null_on_both_row_shapes(
        tmp_path, monkeypatch):
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    recall_telemetry.record(
        [{"item_id": "o-1"}], query_terms=["x"], surface="recall-search",
        via="mcp", injected_into="S-1", now=now)
    recall_telemetry.record(
        [], query_terms=["x"], surface="recall-inject", now=now)
    for row in _log_rows(log):
        assert "session_project" in row and row["session_project"] is None


@pytest.mark.parametrize("session_project", ["", None, 7, ["-p"]])
def test_record_stores_only_a_nonempty_string_as_session_project(
        tmp_path, monkeypatch, session_project):
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    recall_telemetry.record(
        [{"item_id": "o-1"}], query_terms=["x"], surface="recall-inject",
        session_project=session_project,
        now=datetime(2026, 12, 19, tzinfo=timezone.utc))
    assert _log_rows(log)[0]["session_project"] is None


@pytest.mark.parametrize("hostile", [
    "bad\nid", 'quo"te', "x" * 129, "has space", "a;b", 12, "   ", ""])
def test_record_stores_an_invalid_session_id_as_none(
        tmp_path, monkeypatch, hostile):
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    recall_telemetry.record(
        [{"item_id": "o-1"}], query_terms=["x"], surface="recall-inject",
        injected_into=hostile, now=now)
    recall_telemetry.record(
        [], query_terms=["x"], surface="recall-inject",
        injected_into=hostile, now=now)
    assert [r["injected_into"] for r in _log_rows(log)] == [None, None]


def test_record_stores_a_valid_session_id_in_its_stripped_form(
        tmp_path, monkeypatch):
    log = tmp_path / "logs"
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    recall_telemetry.record(
        [{"item_id": "o-1"}], query_terms=["x"], surface="recall-inject",
        injected_into="  session_ab-12:3.4  ",
        now=datetime(2026, 12, 19, tzinfo=timezone.utc))
    assert _log_rows(log)[0]["injected_into"] == "session_ab-12:3.4"


# Pinned BEFORE the session_project change and unchanged by it: the recall
# subtree of `stats()` (and so of `daimon stats --json`, which dumps it with
# no sort) is a contract in bytes AND key order. The fixture is the shape that
# once broke a superset fold: an empty inject row for S1 lands BEFORE S2's
# real row, so S1 must still come second in `follow_through`. A hostile id
# row is legacy data (written before ids were cleaned) and must read as it did.
_GOLDEN_NOW = datetime(2026, 12, 19, 12, 0, 0, tzinfo=timezone.utc)


def _golden_rows():
    def row(at, surface, session, *, item="o-1", via=None, hint="tool",
            empty=False):
        return {
            "at": at, "surface": surface,
            "item_id": None if empty else item,
            "session_id": None if empty else "S-old",
            "injected_into": session,
            "project_slug": None if empty else "-p",
            "match_score": None if empty else 0.5,
            "rank_score": None if empty else 0.5,
            "term_hits": None if empty else 2,
            "query_term_count": 2,
            "rendered_chars": 0 if empty else 40,
            "truncated": False, "hint_form": hint, "via": via}
    return [
        row("2026-12-19T10:00:00Z", "recall-inject", "S1", empty=True),
        row("2026-12-19T10:01:00Z", "recall-inject", "S2"),
        row("2026-12-19T10:02:00Z", "recall-inject", "S1"),
        row("2026-12-19T10:03:00Z", "recall-search", "S1", via="mcp"),
        row("2026-12-19T10:03:00Z", "recall-search", "S1", via="mcp",
            empty=True),
        row("2026-12-19T10:04:00Z", "recall-search", "S3", via="mcp"),
        row("2026-12-19T10:05:00Z", "recall-inject", "bad\nid\"x"),
    ]


_GOLDEN_STATS = r'''{
  "window_days": 7,
  "lifetime": {
    "deliveries": 5,
    "scored": 5,
    "match_score": {
      "min": 0.5,
      "median": 0.5,
      "max": 0.5
    },
    "rank_score": {
      "min": 0.5,
      "median": 0.5,
      "max": 0.5
    },
    "term_hits": {
      "min": 2,
      "median": 2,
      "max": 2
    },
    "by_surface": {
      "recall-inject": 3,
      "recall-search": 2
    },
    "by_surface_calls": {
      "recall-inject": 4,
      "recall-search": 2
    },
    "by_injected_into": {
      "S2": {
        "deliveries": 1,
        "by_hint_form": {
          "tool": 1
        }
      },
      "S1": {
        "deliveries": 2,
        "by_hint_form": {
          "tool": 2
        }
      },
      "S3": {
        "deliveries": 1,
        "by_hint_form": {
          "tool": 1
        }
      },
      "bad\nid\"x": {
        "deliveries": 1,
        "by_hint_form": {
          "tool": 1
        }
      }
    },
    "follow_through": {
      "S2": {
        "injections": 1,
        "injection_rows": 1,
        "pulls": 0,
        "pull_rows": 0,
        "by_via": {}
      },
      "S1": {
        "injections": 1,
        "injection_rows": 1,
        "pulls": 1,
        "pull_rows": 1,
        "by_via": {
          "mcp": 1
        }
      },
      "bad\nid\"x": {
        "injections": 1,
        "injection_rows": 1,
        "pulls": 0,
        "pull_rows": 0,
        "by_via": {}
      }
    }
  },
  "window": {
    "deliveries": 5,
    "scored": 5,
    "match_score": {
      "min": 0.5,
      "median": 0.5,
      "max": 0.5
    },
    "rank_score": {
      "min": 0.5,
      "median": 0.5,
      "max": 0.5
    },
    "term_hits": {
      "min": 2,
      "median": 2,
      "max": 2
    },
    "by_surface": {
      "recall-inject": 3,
      "recall-search": 2
    },
    "by_surface_calls": {
      "recall-inject": 4,
      "recall-search": 2
    },
    "by_injected_into": {
      "S2": {
        "deliveries": 1,
        "by_hint_form": {
          "tool": 1
        }
      },
      "S1": {
        "deliveries": 2,
        "by_hint_form": {
          "tool": 2
        }
      },
      "S3": {
        "deliveries": 1,
        "by_hint_form": {
          "tool": 1
        }
      },
      "bad\nid\"x": {
        "deliveries": 1,
        "by_hint_form": {
          "tool": 1
        }
      }
    },
    "follow_through": {
      "S2": {
        "injections": 1,
        "injection_rows": 1,
        "pulls": 0,
        "pull_rows": 0,
        "by_via": {}
      },
      "S1": {
        "injections": 1,
        "injection_rows": 1,
        "pulls": 1,
        "pull_rows": 1,
        "by_via": {
          "mcp": 1
        }
      },
      "bad\nid\"x": {
        "injections": 1,
        "injection_rows": 1,
        "pulls": 0,
        "pull_rows": 0,
        "by_via": {}
      }
    }
  }
}'''


def test_stats_recall_subtree_bytes_and_key_order_are_pinned(
        tmp_path, monkeypatch):
    log = tmp_path / "logs"
    log.mkdir()
    monkeypatch.setenv("DAIMON_LOG_DIR", str(log))
    (log / "recall-delivery.jsonl").write_text(
        "".join(json.dumps(r, separators=(",", ":")) + "\n"
                for r in _golden_rows()), encoding="utf-8")
    out = recall_telemetry.stats(now=_GOLDEN_NOW)
    assert json.dumps(out, indent=2) == _GOLDEN_STATS
