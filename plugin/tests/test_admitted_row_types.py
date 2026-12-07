"""The generic JSONL loader admits a row by its declared top-level type.

One table (`transcript.ADMITTED_ROW_TYPES`) and one function
(`transcript.admitted_role`) decide, and the message loop, the coverage
sidecar and the conversation checks all call it. A row of a type the table
does not name is dropped as `unknown-row-type`: never admitted, never
excluded.
"""

import json

import pytest

from daimon_briefing import serializer, transcript


def _jsonl(path, rows):
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n",
                    encoding="utf-8")
    return path


def _user(uuid, text, **extra):
    return {"type": "user", "uuid": uuid,
            "message": {"role": "user", "content": text}, **extra}


def _asst(uuid, text):
    return {"type": "assistant", "uuid": uuid,
            "message": {"role": "assistant", "content": text}}


INVENTED = {"type": "invented-row", "uuid": "x1",
            "message": {"role": "user", "content": "SYNTH-INVENTED-TEXT"}}


def test_a_row_of_an_unknown_type_with_a_role_is_dropped_not_admitted(
        tmp_path):
    path = _jsonl(tmp_path / "t.jsonl", [
        _user("u1", "hello there"), INVENTED, _asst("a1", "hi")])
    detailed = transcript.from_file_detailed(path)
    assert [m["content"] for m in detailed["messages"]] == [
        "hello there", "hi"]
    assert dict(detailed["account"].dropped) == {"unknown-row-type": 1}
    assert detailed["notes"] == ["rows-dropped: unknown-row-type=1"]
    assert detailed["account"].excluded == {}


def test_an_unknown_type_is_not_an_exclusion():
    assert transcript.excluded_reason(INVENTED) is None
    assert "unknown-row-type" in transcript.DROP_REASONS
    assert "unknown-row-type" not in transcript.EXCLUDED_ROWS


def test_an_unknown_type_with_a_top_level_role_is_dropped(tmp_path):
    row = {"type": "invented-row", "role": "user", "content": "SYNTH-TOP"}
    path = _jsonl(tmp_path / "t.jsonl", [_user("u1", "hello"), row])
    detailed = transcript.from_file_detailed(path)
    assert [m["content"] for m in detailed["messages"]] == ["hello"]
    assert dict(detailed["account"].dropped) == {"unknown-row-type": 1}


def test_coverage_stays_available_beside_a_dropped_unknown_row(tmp_path):
    path = _jsonl(tmp_path / "t.jsonl", [
        _user("u1", "hello there"), INVENTED, _asst("a1", "hi")])
    detailed = transcript.from_file_detailed(path)
    assert detailed["coverage"]["available"] is True
    assert [r["id"] for r in detailed["coverage"]["rows"]] == [
        m["id"] for m in detailed["messages"]]


def test_a_file_of_only_unknown_types_is_unreadable_not_skipped(tmp_path):
    path = _jsonl(tmp_path / "t.jsonl", [INVENTED, dict(INVENTED, uuid="x2")])
    detailed = transcript.from_file_detailed(path)
    with pytest.raises(serializer.UnreadableTranscript):
        serializer.require_readable(detailed["messages"], detailed["account"])


def test_tool_result_rows_are_still_admitted(tmp_path):
    path = _jsonl(tmp_path / "t.jsonl", [
        _user("u1", "run it"),
        {"type": "user", "uuid": "t1", "message": {
            "role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "x",
                 "content": "exit 0"}]}},
        _asst("a1", "done")])
    detailed = transcript.from_file_detailed(path)
    assert [m["role"] for m in detailed["messages"]] == [
        "user", "tool", "assistant"]
    assert detailed["account"].dropped == {}


@pytest.mark.parametrize("row, role", [
    ({"role": "user", "content": "x"}, "user"),
    ({"role": "assistant", "content": "x"}, "assistant"),
    ({"type": "user_input", "content": "x"}, "user"),
    ({"type": "prompt", "content": "x"}, "user"),
    ({"event": "assistant_response", "content": "x"}, "assistant"),
    ({"type": "agent_message", "content": "x"}, "assistant"),
    ({"type": "user", "message": {"role": "user", "content": "x"}}, "user"),
    ({"message": {"role": "assistant", "content": "x"}}, "assistant"),
])
def test_admitted_shapes_keep_their_role(row, role):
    assert transcript.admitted_role(row) == role


@pytest.mark.parametrize("row", [
    {"type": "invented-row", "message": {"role": "user"}},
    {"type": "invented-row", "role": "assistant"},
    {"type": "message", "role": "user"},
    {"type": "system", "message": {"role": "user"}},
    {"type": ["user"], "role": "user"},
    {},
])
def test_everything_else_has_no_admitted_role(row):
    assert transcript.admitted_role(row) is None


def test_the_declared_type_wins_over_a_conflicting_role():
    row = {"type": "user", "role": "assistant",
           "message": {"role": "assistant", "content": "x"}}
    assert transcript.admitted_role(row) == "user"


def test_a_bookkeeping_type_is_excluded_even_when_it_names_a_role(tmp_path):
    row = {"type": "system", "uuid": "s1",
           "message": {"role": "user", "content": "SYNTH-NOTICE"}}
    assert transcript.excluded_reason(row) == "system"
    path = _jsonl(tmp_path / "t.jsonl", [
        _user("u1", "hello there"), row, _asst("a1", "hi")])
    detailed = transcript.from_file_detailed(path)
    assert [m["content"] for m in detailed["messages"]] == [
        "hello there", "hi"]
    assert detailed["coverage"]["available"] is True


def test_coverage_would_flip_if_it_used_its_own_admission_rule(monkeypatch):
    """Mirror of the shared-predicate trap: the sidecar must call the same
    admission function as the message loop."""
    import inspect
    original = transcript.admitted_role

    def loop_only(obj):
        if inspect.stack()[1].function == "_claude_coverage":
            return "user" if obj.get("type") == "invented-row" else original(obj)
        return original(obj)

    monkeypatch.setattr(transcript, "admitted_role", loop_only)
    rows = [_user("u1", "hello there"), INVENTED, _asst("a1", "hi")]
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as d:
        path = _jsonl(Path(d) / "t.jsonl", rows)
        coverage = transcript.from_file_detailed(path)["coverage"]
    assert coverage["available"] is False
