"""#1458: the transcript boundary decides who wrote a message, once.

Fixtures under tests/fixtures/authorship_* are trimmed from real host rows
(shapes only: every text is synthetic, scar 0097).
"""

import json
from pathlib import Path

import pytest

from daimon_briefing import transcript

FIXTURES = Path(__file__).parent / "fixtures"
CLAUDE = FIXTURES / "authorship_claude_mixed.jsonl"
KIMI = FIXTURES / "authorship_kimi_wire.jsonl"
CODEX = FIXTURES / "authorship_codex_rollout.jsonl"
WINDSURF = FIXTURES / "authorship_windsurf_cascade.jsonl"


def _rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()
            if line.strip()]


# ---- step 1: a request blob is not a turn ------------------------------------

def test_a_request_blob_is_excluded_even_though_it_names_a_user_role():
    blob = next(r for r in _rows(CLAUDE) if r["type"] == "api-request-blob")
    assert blob["message"]["role"] == "user"
    assert transcript.excluded_reason(blob) == "api-request-blob"


def test_a_blob_never_reaches_the_messages_and_coverage_stays_available():
    detailed = transcript.from_file_detailed(CLAUDE)
    assert not any("SYNTH blob replay" in m["content"]
                   for m in detailed["messages"])
    assert detailed["account"].excluded["api-request-blob"] == 1
    assert detailed["coverage"]["available"] is True, detailed["coverage"]


# ---- step 2: every admitted message says who wrote it -------------------------

def _by_text(path):
    """Admitted messages keyed by the synthetic text they carry."""
    return {m["content"]: m["authored_by"]
            for m in transcript.from_file(path)}


def _author(path, needle):
    hits = [m for m in transcript.from_file(path) if needle in m["content"]]
    assert len(hits) == 1, (needle, hits)
    return hits[0]["authored_by"]


@pytest.mark.parametrize("needle, expected", [
    ("We decided to keep the cache layer", "person"),
    ("Queued follow-up", "person"),
    ("Please compare this", "person"),  # a typed row holding a pasted span
    ("SYNTH background task finished", "host"),
    ("SYNTH sdk prompt", "host"),
    ("Another Claude session sent a message", "unknown"),
    ("<command-name>/review", "unknown"),
    ("SYNTH human row without a prompt source", "unknown"),
    ("Noted, keeping the cache layer", "host"),
])
def test_claude_code_authorship_comes_from_the_rows_own_origin(
        needle, expected):
    assert _author(CLAUDE, needle) == expected


def test_a_pasted_span_inside_a_typed_row_does_not_demote_or_drop_the_row():
    row = next(m for m in transcript.from_file(CLAUDE)
               if "Please compare this" in m["content"])
    assert row["authored_by"] == "person"
    assert "SYNTH pasted block" in row["content"]


def test_injected_rows_never_become_messages_at_all():
    texts = " ".join(m["content"] for m in transcript.from_file(CLAUDE))
    assert "SYNTH skill body" not in texts        # isMeta
    assert "SYNTH hook output" not in texts       # attachment
    assert "SYNTH blob replay" not in texts       # api-request-blob


@pytest.mark.parametrize("origin, expected", [
    ("user", "person"),
    ("hook_result", "host"),
    ("system_trigger", "host"),
    ("task", "host"),
    ("skill_activation", "host"),
    ("shell_command", "host"),
])
def test_kimi_authorship_comes_from_origin_kind(origin, expected):
    assert _author(KIMI, f"origin {origin}") == expected


def test_kimi_without_an_origin_is_unknown_and_injection_stays_out():
    assert _author(KIMI, "row with no origin") == "unknown"
    assert not any("origin injection" in m["content"]
                   for m in transcript.from_file(KIMI))


def test_kimi_inline_hook_part_does_not_demote_a_typed_prompt():
    assert _author(KIMI, "SYNTH kimi typed prompt") == "person"
    assert _author(KIMI, "SYNTH kimi answer") == "host"


def test_codex_client_id_marks_the_person_and_its_absence_is_unknown():
    assert _author(CODEX, "SYNTH codex typed prompt") == "person"
    assert _author(CODEX, "SYNTH codex injected history") == "unknown"
    assert _author(CODEX, "SYNTH codex answer") == "host"


def test_codex_event_stream_user_messages_are_unknown():
    row = {"type": "event_msg",
           "payload": {"type": "user_message", "message": "SYNTH old shape"}}
    got = transcript._from_jsonl(json.dumps(row))
    assert [m["authored_by"] for m in got] == ["unknown"]


def test_windsurf_user_line_is_the_person():
    assert _author(WINDSURF, "SYNTH windsurf prompt") == "person"
    assert _author(WINDSURF, "SYNTH windsurf answer") == "host"


def test_hermes_session_messages_are_unknown_and_content_stays_raw(
        monkeypatch):
    blocks = [{"type": "text", "text": "SYNTH hermes"}]

    class Db:
        def get_messages_as_conversation(self, sid):
            return [{"role": "user", "content": blocks},
                    {"role": "assistant", "content": "ok"}]

    monkeypatch.setattr(transcript, "_load_session_db", lambda: Db())
    got = transcript.from_session("s")
    assert [m["authored_by"] for m in got] == ["unknown", "host"]
    assert got[0]["content"] is blocks  # scar 0007: not flattened here


def test_markdown_and_plain_text_user_turns_are_unknown(tmp_path):
    md = tmp_path / "t.md"
    md.write_text("user: hello there\nassistant: hi\n", encoding="utf-8")
    assert [m["authored_by"] for m in transcript.from_file(md)] == [
        "unknown", "host"]
    blob = tmp_path / "t.txt"
    blob.write_text("no markers at all", encoding="utf-8")
    assert [m["authored_by"] for m in transcript.from_file(blob)] == [
        "unknown"]


def test_tool_results_are_host_authored():
    rows = [{"type": "user", "uuid": "tr-1",
             "message": {"role": "user", "content": [
                 {"type": "tool_result", "tool_use_id": "x",
                  "content": "SYNTH exit 0"}]}}]
    got = transcript._from_jsonl(json.dumps(rows[0]))
    assert got[0]["role"] == "tool" and got[0]["authored_by"] == "host"


@pytest.mark.parametrize("path", [CLAUDE, KIMI, CODEX, WINDSURF])
def test_no_loader_can_omit_the_field(path):
    msgs = transcript.from_file(path)
    assert msgs
    assert all(m["authored_by"] in transcript.AUTHORED_BY for m in msgs)


def test_the_constructor_refuses_a_value_outside_the_three():
    with pytest.raises(ValueError):
        transcript.make_message("user", "x", "somebody")
    ok = transcript.make_message("user", "x", transcript.PERSON, id="m1")
    assert ok == {"role": "user", "content": "x", "authored_by": "person",
                  "id": "m1"}


def test_reading_a_dict_built_elsewhere_without_the_field_gives_unknown():
    assert transcript.authored_by_of({"role": "user", "content": "x"}) == (
        "unknown")
    assert transcript.authored_by_of({"authored_by": "person"}) == "person"
    assert transcript.authored_by_of({"authored_by": "bogus"}) == "unknown"
    assert transcript.authored_by_of("not a dict") == "unknown"


def test_the_coverage_sidecar_marks_only_person_rows_as_host_user_input():
    cov = transcript.from_file_detailed(CLAUDE)["coverage"]
    assert cov["available"] is True
    flagged = {r["id"] for r in cov["rows"] if r["host_user_input"]}
    assert flagged == {"u-typed", "u-queued", "u-paste"}


def test_every_host_has_an_authorship_row_even_when_unsupported():
    table = transcript.HOST_AUTHORSHIP
    for host in ("claude-code", "kimi", "codex", "windsurf", "hermes",
                 "gemini", "cursor"):
        assert host in table, host
    assert table["gemini"].startswith("unsupported")
    assert table["cursor"].startswith("unsupported")
