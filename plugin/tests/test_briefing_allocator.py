"""#1128 phase 4: one allocator for everything `daimon brief` prints. The
HANDOFF, drift block and the withheld note are charged to the same
byte budget as the body, and `surfaced` is stamped only for request rows that
the printed brief actually carried."""

import pytest

from daimon_briefing import briefing, cli, render, requests, store
from tests._prepared import render_brief

from ._prepared import in_hand
from .test_briefing_select import NOW, _fixture_checkpoint
from daimon_briefing.surfaces import Writer


@pytest.fixture(autouse=True)
def _plain(monkeypatch):
    monkeypatch.setattr(render, "supports_rich", lambda: False)
    monkeypatch.setenv("DAIMON_BRIEF_MAX_TOKENS", "0")
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "10")


def _printed(capsys, **kw):
    cp = in_hand(_fixture_checkpoint(), "/repo/x", NOW).checkpoint
    render_brief(cp, **kw)
    return capsys.readouterr().out


def test_total_printed_bytes_stay_within_the_budget(monkeypatch, capsys):
    handoff = {"ts": "2026-08-04T18:09:41Z", "tier": "human", "note": "hand off " * 40}
    drift = [{"item": {"text": "Adopt D-007 prompt"}, "kind": "soft",
              "anchor": {"qualified_name": "plugin/x.py::run"}}]
    trailer = ["2 resolved item(s) withheld - `daimon status --suppressed` to list"]
    for budget in (9000, 7000, 5500, 4500):
        monkeypatch.setenv("DAIMON_BRIEF_MAX_BYTES", str(budget))
        out = _printed(capsys, drift=drift, handoff=handoff, trailer=trailer)
        assert len(out.encode("utf-8")) <= budget, budget
        assert "hand off" in out and "CODE DRIFT" in out
        assert trailer[0] in out


def test_trailer_is_printed_after_the_body(monkeypatch, capsys):
    monkeypatch.setenv("DAIMON_BRIEF_MAX_BYTES", "0")
    out = _printed(capsys, trailer=["a note"])
    assert out.endswith("a note\n")


def test_select_charges_the_reserved_bytes():
    b = briefing.build(_fixture_checkpoint(), now=NOW)
    free = briefing.select(b, 6000, NOW)
    tight = briefing.select(b, 6000, NOW, reserved=3000)
    body = len(briefing.render_selection(tight).encode())
    assert body + 3000 <= 6000
    assert body < len(briefing.render_selection(free).encode())


# ---- surfaced is stamped from what was printed ----

RECIPIENT = "/p/alloc-recipient"
SENDER = "/p/alloc-sender"


def _open_ask():
    for proj, sess in ((SENDER, "S-alloc-sender"), (RECIPIENT, "S-alloc-recipient")):
        store.write_checkpoint(sess, {
            "session_id": sess, "created": "2026-08-16T00:00:00Z",
            "working_context": {"recent_decisions": [
                {"text": "x", "trust": "inferred"}]},
        }, project_dir=proj, writer=Writer.HUMAN)
    return requests.open_request(
        to=store.project_slug(RECIPIENT), ask="publish the schema",
        why="because", channel="cli-agent",
        project_dir=store.project_slug(SENDER))


def test_a_request_row_cut_by_budget_is_not_stamped_surfaced(
        tmp_checkpoint_dir, monkeypatch, capsys):
    q_id = _open_ask()
    monkeypatch.setenv("DAIMON_PROJECT_DIR", RECIPIENT)
    # a budget only the fixed head fits in: the request panel collapses to a
    # count line, so the card never reaches the reader
    monkeypatch.setenv("DAIMON_BRIEF_MAX_BYTES", "200")
    assert cli.main(["brief"]) == 0
    out = capsys.readouterr().out
    assert "publish the schema" not in out
    assert "cut for budget, see: daimon request inbox" in out
    record = requests.recipient_join(project_dir=RECIPIENT)[q_id]
    assert requests.needs_surfaced_stamp(record) is True


def test_a_request_row_that_was_printed_is_stamped(
        tmp_checkpoint_dir, monkeypatch, capsys):
    q_id = _open_ask()
    monkeypatch.setenv("DAIMON_PROJECT_DIR", RECIPIENT)
    monkeypatch.setenv("DAIMON_BRIEF_MAX_BYTES", "0")
    assert cli.main(["brief"]) == 0
    assert "publish the schema" in capsys.readouterr().out
    record = requests.recipient_join(project_dir=RECIPIENT)[q_id]
    assert requests.needs_surfaced_stamp(record) is False


# ---- surfaced comes from the manifest, never from text matching ----


def _checkpoint_for(route):
    return in_hand(_fixture_checkpoint(), route, NOW).checkpoint


def _ids(manifest):
    return {"request": {c.request_id for c in manifest.request},
            "verdict": {c.request_id for c in manifest.verdict}}


def test_render_brief_returns_the_ids_of_printed_cards(
        tmp_checkpoint_dir, monkeypatch, capsys):
    q_id = _open_ask()
    monkeypatch.setenv("DAIMON_BRIEF_MAX_BYTES", "0")
    cp = _checkpoint_for(RECIPIENT)
    printed = render_brief(cp, project_dir=RECIPIENT,
                                  worldcheck_project=RECIPIENT)
    capsys.readouterr()
    assert _ids(printed) == {"request": {q_id}, "verdict": set()}
    # collapsed to a count line under budget: no card, no id
    monkeypatch.setenv("DAIMON_BRIEF_MAX_BYTES", "200")
    printed = render_brief(cp, project_dir=RECIPIENT,
                                  worldcheck_project=RECIPIENT)
    capsys.readouterr()
    assert _ids(printed) == {"request": set(), "verdict": set()}


def test_no_worldcheck_project_means_no_cards_and_nothing_to_stamp(
        tmp_checkpoint_dir, monkeypatch, capsys):
    _open_ask()
    monkeypatch.setenv("DAIMON_BRIEF_MAX_BYTES", "0")
    printed = render_brief(_checkpoint_for(RECIPIENT),
                                  project_dir=RECIPIENT)
    capsys.readouterr()
    assert _ids(printed) == {"request": set(), "verdict": set()}


def test_rich_path_reports_the_full_cards_it_printed(
        tmp_checkpoint_dir, monkeypatch, capsys):
    pytest.importorskip("rich")
    q_id = _open_ask()
    monkeypatch.setattr(render, "supports_rich", lambda: True)
    printed = render_brief(_checkpoint_for(RECIPIENT),
                                  project_dir=RECIPIENT,
                                  worldcheck_project=RECIPIENT)
    capsys.readouterr()
    assert _ids(printed)["request"] == {q_id}


def test_a_missing_manifest_stamps_nothing(tmp_checkpoint_dir, monkeypatch):
    # The old rule read "no manifest means everything was shown".
    q_id = _open_ask()
    monkeypatch.setenv("DAIMON_PROJECT_DIR", RECIPIENT)
    monkeypatch.setattr(render, "render_brief", lambda *a, **k: None)
    assert cli.main(["brief"]) == 0
    record = requests.recipient_join(project_dir=RECIPIENT)[q_id]
    assert requests.needs_surfaced_stamp(record) is True


def test_an_id_quoted_in_printed_text_is_not_a_printed_card(
        tmp_checkpoint_dir, monkeypatch):
    q_id = _open_ask()
    monkeypatch.setenv("DAIMON_PROJECT_DIR", RECIPIENT)

    def fake(*a, **k):
        # the id appears in printed text (a note), but no card was printed
        print(f"note mentioning {q_id}")
        return briefing.Printed(RECIPIENT)
    monkeypatch.setattr(render, "render_brief", fake)
    assert cli.main(["brief"]) == 0
    record = requests.recipient_join(project_dir=RECIPIENT)[q_id]
    assert requests.needs_surfaced_stamp(record) is True
