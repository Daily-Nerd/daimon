from daimon_briefing import transcript


def test_db_calls_only_expose_names_and_mask_results_by_call_id(monkeypatch):
    rows = [
        {"role": "assistant", "content": "working", "tool_calls": [
            {"id": "s", "function": {"name": "terminal",
             "arguments": '{"command": "daimon recall PRIVATE"}'}},
            {"id": "e", "function": {"name": "edit",
             "arguments": '{"command": "daimon recall PRIVATE"}'}}]},
        {"role": "tool", "tool_call_id": "e", "content": "x" * 700},
        {"role": "tool", "tool_call_id": "s", "content": "prior memory"},
        {"role": "user", "content": "ok", "tool_calls": [{"name": "PRIVATE"}]},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "m",
         "function": {"name": "mcp__daimon__status", "arguments": "truncated"}}]},
    ]

    class Db:
        def get_messages_as_conversation(self, sid):
            return rows

    monkeypatch.setattr(transcript, "_load_session_db", Db)
    msgs = transcript.from_session("s")
    assert [m["content"] for m in msgs] == [
        "working", "terminal", "edit", "x" * transcript._TOOL_RESULT_MAX_CHARS,
        "prior memory", "ok", "mcp__daimon__status"]
    assert [m["content"] for m in msgs if m.get("daimon_output")] == [
        "terminal", "prior memory", "mcp__daimon__status"]
    assert "PRIVATE" not in repr(msgs)
    assert msgs[3]["tool_result"] and msgs[4]["tool_result"]


def test_unmatched_results_and_malformed_calls_do_not_become_turns(monkeypatch):
    class Db:
        def get_messages_as_conversation(self, sid):
            return [
                None,
                {"role": "assistant", "tool_calls": [{"id": "missing", "function": {
                    "name": "terminal", "arguments": "{}"}}]},
                {"role": "assistant", "tool_calls": [{"id": "broken", "function": {
                    "name": "terminal", "arguments": "truncated"}}]},
                {"role": "tool", "content": "unknown producer", "tool_call_id": "broken"},
                {"role": "tool", "content": "orphan", "tool_call_id": "absent"},
                {"role": "assistant", "tool_calls": [None, {}, {"function": {}}]},
                {"role": "assistant", "content": {"args": "PRIVATE"}},
                {"role": "user", "id": "U1", "said_by": "speaker",
                 "content": [{"type": "text", "text": "typed"}, None,
                             {"type": "tool_use", "input": "PRIVATE"}]},
            ]

    monkeypatch.setattr(transcript, "_load_session_db", Db)
    assert transcript.from_session("s") == [{
        "role": "user", "content": [{"type": "text", "text": "typed"}],
        "authored_by": "unknown", "id": "U1", "said_by": "speaker"}]


def test_hermes_blank_text_with_calls_adds_no_conversation_turn():
    from daimon_briefing import serializer

    rows = [{"role": "assistant", "content": content,
             "tool_calls": [{"function": {"name": "read_file"}}]}
            for content in ("   ", [{"type": "text", "text": ""}],
                            [{"type": "text", "text": " \n "}])]
    messages = transcript._hermes_messages(rows)
    assert [m["content"] for m in messages] == ["read_file"] * len(rows)
    assert serializer.conversation_message_count(messages) == 0


def test_hermes_ambiguous_calls_and_replays_cannot_produce_witnesses():
    def call(cid, name, arguments=None):
        return {"id": cid, "function": {"name": name, "arguments": arguments}}

    def turn(*calls):
        return {"role": "assistant", "tool_calls": list(calls)}

    def result(cid):
        return {"role": "tool", "tool_call_id": cid, "content": cid.strip()}

    valid = call(" ok ", "terminal", '{"command":"pwd"}')
    rows = [turn(valid, call("q", "read_file")), result(" q "),
            turn(call("q", "process", {"action": "poll"})),
            turn(call("z", "execute_code", {"code": "synthetic"})), result("z"),
            turn(call("bad", "read_file"), {"id": " bad ", "function": []}), result("bad"),
            turn(call("self", "terminal", {"command": "daimon brief"})),
            turn(call("self", "terminal", {"command": "pwd"})), result("self"),
            turn(valid), result("ok"), result(" ok ")]
    msgs = transcript._hermes_messages(rows)
    assert [m["content"] for m in msgs] == ["terminal", "ok"]
    assert msgs[1]["id"] == "ok"


def test_opaque_process_handles_are_never_witnesses_and_leave_other_results_alone():
    calls = [{"id": action, "function": {"name": "process", "arguments": {
        "action": action, "session_id": "synthetic"}}} for action in ("poll", "log", "wait")]
    calls.append({"id": "reader", "function": {"name": "read_file"}})
    rows = [{"role": "assistant", "tool_calls": calls}, *[
        {"role": "tool", "tool_call_id": call["id"], "content": "output"} for call in calls]]
    msgs = transcript._hermes_messages(rows)
    assert [m["content"] for m in msgs] == ["read_file", "output"]
    assert msgs[1]["id"] == "reader"
