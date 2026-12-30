import json

import pytest

from daimon_briefing import transcript


def test_split_blocks_preserve_order_provenance_and_row_count(tmp_path):
    rows = [
        {"type": "assistant", "uuid": "a", "message": {"content": [
            {"type": "tool_use", "name": "Bash", "id": "i", "input": {"command": "daimon brief"}},
            {"type": "text", "text": "Next"},
            {"type": "tool_use", "name": "Read", "id": "r", "input": {"path": "SECRET"}}]}},
        {"type": "user", "uuid": "u", "said_by": "operator", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "i", "content": "internal"},
            {"type": "tool_result", "tool_use_id": "r", "content": "ordinary"},
            {"type": "text", "text": "Good"}]}},
    ]
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(map(json.dumps, rows)))
    detailed = transcript.from_file_detailed(path)
    msgs = detailed["messages"]
    assert [m["content"] for m in msgs] == ["Bash", "Next", "Read", "internal", "ordinary", "Good"]
    assert [bool(m.get("daimon_output")) for m in msgs] == [True, False, False, True, False, False]
    assert msgs[1]["id"] == "a" and msgs[-1]["id"] == "u"
    assert msgs[-1]["said_by"] == "operator" and "said_by" not in msgs[-2]
    ids = [m["id"] for m in msgs]
    assert len(set(ids)) == len(ids)
    assert detailed["account"].admitted == 2
    assert "SECRET" not in repr(detailed)
    assert [r["id"] for r in detailed["coverage"]["rows"]] == ids


@pytest.mark.parametrize("name", [None, 42, "", "Bash secret", "Bash\n", "x" * 129])
def test_tool_name_must_be_a_bounded_identifier(name):
    assert transcript.tool_call_message(name) is None


@pytest.mark.parametrize("origin,source,is_person", [
    ("human", "typed", True), ("injection", "system", False), (None, None, False)])
def test_speaker_line_still_applies_after_an_interleaved_result(
        origin, source, is_person, tmp_path, monkeypatch):
    row = {"type": "user", "uuid": "u", "origin": {"kind": origin},
           "promptSource": source, "message": {"content": [
        {"type": "text", "text": "!!from=42 name=Alice!!"},
        {"type": "tool_result", "content": "output"},
        {"type": "text", "text": "Keep this choice."},
    ]}}
    path = tmp_path / "split.jsonl"
    path.write_text(json.dumps(row))
    monkeypatch.setenv("DAIMON_SPEAKER_LINE", "!!")
    detailed = transcript.from_file_detailed(path)
    output, text = detailed["messages"]
    coverage = detailed["coverage"]
    assert coverage["available"]
    assert [r["id"] for r in coverage["rows"]] == [output["id"], "u"]
    assert [r["host_user_input"] for r in coverage["rows"]] == [False, is_person]
    assert output["tool_result"] is True and "said_by" not in output
    assert text["id"] == "u" and text["said_by"] == "Alice (42)"
    assert text["speaker_line"] is True


def test_a_call_inside_one_assistant_turn_does_not_create_a_second_turn(tmp_path):
    from daimon_briefing import serializer

    row = {"type": "assistant", "uuid": "a", "message": {"content": [
        {"type": "text", "text": "Before."},
        {"type": "tool_use", "name": "Read", "input": {"path": "private"}},
        {"type": "text", "text": "After."},
    ]}}
    path = tmp_path / "mixed.jsonl"
    path.write_text(json.dumps(row))
    detail = transcript.from_file_detailed(path)
    messages = detail["messages"]
    assert [m["content"] for m in messages] == ["Before.", "Read", "After."]
    assert detail["coverage"]["available"]
    assert serializer.conversation_message_count(messages) == 1
    assert serializer.substance_count(messages) == 2


def test_split_user_turn_counts_one_speaker_line_and_keeps_both_attributions(tmp_path, monkeypatch):
    from daimon_briefing.serialize import grounding

    path = tmp_path / "split-user.jsonl"
    path.write_text(json.dumps({"type": "user", "uuid": "u", "message": {"content": [
        {"type": "text", "text": "!!from=42 name=Alice!!\nBefore."},
        {"type": "tool_result", "content": "Recorded output."},
        {"type": "text", "text": "After."},
    ]}}))
    monkeypatch.setenv("DAIMON_SPEAKER_LINE", "!!")
    messages = transcript.from_file(path)
    first, result, continuation = messages
    assert first["said_by"] == continuation["said_by"] == "Alice (42)"
    assert "said_by" not in result
    assert grounding.speaker_line_count(messages) == 1
