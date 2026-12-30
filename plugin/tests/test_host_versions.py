"""`host_versions`: which host releases wrote the rows of a captured session.

The envelope field is code-owned. The loader collects it in the pass that
builds the messages, `capture.run` stamps it, and `daimon why` prints it.
`[]` is a transcript that was read and named no version; an absent key is a
capture with no transcript, or one older than the field.
"""

import json
import os

import pytest

from daimon_briefing import cli, inspector, serializer, store, transcript
from daimon_briefing.hosts import hooks
from daimon_briefing.serialize import carry
from daimon_briefing.surfaces import Writer

PROJECT = "/p/host-versions"
_STAMP = "2026-07-01T10:00:00Z"
_QUOTE = "claude turn 0"

_EXTRACTION = {
    "session_id": "ignored",
    "host_versions": ["9.9.9-model-claim"],
    "working_context": {
        "active_topic": {"text": "topic", "trust": "inferred"},
        "open_questions": [],
        "recent_decisions": [
            {"text": "keep the first turn", "trust": "verbatim",
             "quote": _QUOTE}],
    },
    "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []},
}
_ANSWER = json.dumps(_EXTRACTION)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)


def _claude_row(i, version="2.1.0", **extra):
    role = "user" if i % 2 == 0 else "assistant"
    row = {"type": role, "sessionId": "S-hv", "uuid": f"u-{i}",
           "message": {"role": role, "content": f"claude turn {i}"},
           "timestamp": _STAMP, "cwd": PROJECT, **extra}
    if version is not None:
        row["version"] = version
    return row


def _codex_meta(version):
    return {"type": "session_meta", "timestamp": _STAMP,
            "payload": {"id": "c", "cwd": PROJECT, "cli_version": version}}


def _codex_turn(i):
    kind = "user_message" if i % 2 == 0 else "agent_message"
    return {"type": "event_msg", "timestamp": _STAMP,
            "payload": {"type": kind, "message": f"claude turn {i}"}}


def _codex_rows(*versions):
    rows = []
    for n, version in enumerate(versions):
        rows.append(_codex_meta(version))
        rows += [_codex_turn(2 * n), _codex_turn(2 * n + 1)]
    rows += [_codex_turn(2 * len(versions))]
    return rows


def _kimi_rows():
    rows = [{"type": "metadata", "protocol_version": "1.4",
             "version": "1.4", "created_at": 1_782_000_000_000}]
    for i in range(4):
        role = "user" if i % 2 == 0 else "assistant"
        rows.append({
            "type": "context.append_message", "agentId": "main",
            "version": "1.4", "sessionId": "k",
            "message": {"role": role,
                        "content": [{"type": "text", "text": f"claude turn {i}"}],
                        "toolCalls": [], "origin": {"kind": "user"}},
            "time": 1_782_000_000_000 + i})
    return rows


def _write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(r if isinstance(r, str) else json.dumps(r)
                              for r in rows), encoding="utf-8")
    os.utime(path, (1_782_000_000, 1_782_000_000))
    return path


def _versions(path):
    return list(transcript.from_file_detailed(path)["account"].host_versions)


# ---- the loader ----------------------------------------------------------

def test_claude_rows_give_each_distinct_version_in_order(tmp_path):
    path = _write(tmp_path / "c.jsonl", [
        _claude_row(0, "2.1.1"), _claude_row(1, "2.1.0"),
        _claude_row(2, "2.1.1"), _claude_row(3, None)])
    assert _versions(path) == ["2.1.1", "2.1.0"]


def test_codex_meta_rows_give_both_versions_of_a_forked_rollout(tmp_path):
    path = _write(tmp_path / "rollout-x.jsonl",
                  _codex_rows("0.180.0", "0.179.0"))
    assert _versions(path) == ["0.180.0", "0.179.0"]


def test_codex_rollout_with_no_speech_events_is_still_read(tmp_path):
    path = _write(tmp_path / "rollout-y.jsonl", [
        _codex_meta("0.99.0"),
        {"type": "response_item", "payload": {
            "type": "function_call", "call_id": "c1", "name": "exec_command",
            "arguments": json.dumps({"cmd": "pwd"})}}])
    assert _versions(path) == ["0.99.0"]


@pytest.mark.parametrize("label", ["isSidechain", "isMeta", "isCompactSummary"])
def test_a_row_the_capture_excludes_still_counts(tmp_path, label):
    path = _write(tmp_path / "x.jsonl", [
        _claude_row(0, "2.0.0"), _claude_row(1, "3.0.0", **{label: True})])
    assert _versions(path) == ["2.0.0", "3.0.0"]


def test_an_attachment_row_counts(tmp_path):
    path = _write(tmp_path / "x.jsonl", [
        _claude_row(0, "2.0.0"),
        {"type": "attachment", "sessionId": "S", "version": "2.0.1"}])
    assert _versions(path) == ["2.0.0", "2.0.1"]


def test_an_unparsable_row_contributes_nothing(tmp_path):
    path = _write(tmp_path / "x.jsonl", [
        _claude_row(0, "2.0.0"),
        '{"type": "user", "sessionId": "S", "version": "6.6.6"'])
    assert _versions(path) == ["2.0.0"]


@pytest.mark.parametrize("bad", [
    7, 2.1, True, None, ["2.0"], {"v": "2.0"}, "", " 2.0", "2.0 beta",
    "2.0\n", "-2.0", "a/b", "v" * 65])
def test_a_badly_shaped_value_is_not_recorded(tmp_path, bad):
    row = _claude_row(1)
    row["version"] = bad
    path = _write(tmp_path / "x.jsonl", [_claude_row(0, "2.0.0"), row])
    assert _versions(path) == ["2.0.0"]


def test_the_longest_allowed_shape_is_recorded(tmp_path):
    value = "1" + "a.+_-" * 12 + "abc"
    assert len(value) == 64
    path = _write(tmp_path / "x.jsonl", [_claude_row(0, value)])
    assert _versions(path) == [value]


def test_a_version_key_on_a_row_of_no_known_shape_is_not_a_host_version(
        tmp_path):
    path = _write(tmp_path / "x.jsonl", [
        {"role": "user", "content": "hi", "version": "1.0"},
        {"type": "user", "version": "1.0",
         "message": {"role": "user", "content": "hi"}},
        {"type": "session_meta", "payload": "0.1"},
        {"type": "turn_context", "payload": {"cli_version": "0.1"}}])
    assert _versions(path) == []


def test_kimi_records_nothing_even_beside_version_keys(tmp_path):
    path = _write(tmp_path / "wire.jsonl", _kimi_rows())
    assert _versions(path) == []


def test_antigravity_records_nothing(tmp_path):
    path = _write(tmp_path / "x.jsonl", [
        {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT",
         "status": "DONE", "content": "<USER_REQUEST>hi</USER_REQUEST>",
         "version": "1.0", "sessionId": "a"}])
    assert transcript._is_antigravity_transcript(
        transcript._objects_of(path.read_text(encoding="utf-8")))
    assert _versions(path) == []


def test_windsurf_records_nothing(tmp_path):
    path = _write(tmp_path / "x.jsonl", [
        {"type": "user_input", "status": "done", "version": "1.0",
         "sessionId": "w", "user_input": {"user_response": "hi"}}])
    assert _versions(path) == []


def test_a_markdown_transcript_records_nothing(tmp_path):
    path = tmp_path / "t.md"
    path.write_text("user: hi\nassistant: ok\n", encoding="utf-8")
    assert _versions(path) == []


# ---- the capture doors ---------------------------------------------------

def _cli_door(path, fake_chat_factory, monkeypatch):
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_ANSWER))
    assert cli.main(["serialize", str(path)]) == 0


def _hook_door(path, fake_chat_factory, monkeypatch):
    monkeypatch.setattr(hooks, "_chat", fake_chat_factory(_ANSWER))
    monkeypatch.setattr(transcript, "from_session",
                        lambda sid: transcript.from_file(path))
    hooks.on_session_end(session_id=path.stem, completed=True,
                         interrupted=False, model="m", platform="cli",
                         transcript_path=str(path))


def _heal_door(path, fake_chat_factory, monkeypatch):
    log = store.config.log_dir()
    log.mkdir(parents=True, exist_ok=True)
    (log / "serialize.log").write_text(
        f"2026-06-10T12:00:00Z session-end: spawned serialize for {path.stem} "
        f"(reason: exit, project: {PROJECT})\n"
        f"error: LLM call failed: bad temperature (transcript: {path}) "
        "after 1s\n", encoding="utf-8")
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_ANSWER))
    assert cli.main(["heal"]) == 0


def _import_door(path, fake_chat_factory, monkeypatch):
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_ANSWER))
    assert cli.main(["import", "--project", PROJECT,
                     "--transcript", str(path)]) == 0


DOORS = {"cli": _cli_door, "hook": _hook_door, "heal": _heal_door,
         "import": _import_door}


@pytest.mark.parametrize("door", sorted(DOORS))
@pytest.mark.parametrize("name, rows, expected", [
    ("S-claude", [_claude_row(i) for i in range(4)], ["2.1.0"]),
    ("rollout-codex", _codex_rows("0.180.0", "0.179.0"),
     ["0.180.0", "0.179.0"]),
    ("S-none", [_claude_row(i, None) for i in range(4)], []),
], ids=["claude", "codex", "unknown"])
def test_every_door_records_what_the_transcript_says(
        tmp_path, fake_chat_factory, monkeypatch, attended, door, name,
        rows, expected):
    path = _write(tmp_path / "t" / f"{name}.jsonl", rows)
    DOORS[door](path, fake_chat_factory, monkeypatch)
    assert store.read_checkpoint(name)["host_versions"] == expected


def test_a_kimi_capture_records_an_empty_list_and_no_protocol_version(
        tmp_path, fake_chat_factory, monkeypatch):
    path = _write(tmp_path / "wire.jsonl", _kimi_rows())
    _cli_door(path, fake_chat_factory, monkeypatch)
    checkpoint = store.read_checkpoint("wire")
    assert checkpoint["host_versions"] == []
    assert "protocol_version" not in json.dumps(checkpoint)
    assert "1.4" not in json.dumps(checkpoint)


def test_a_capture_with_no_transcript_file_leaves_the_key_absent(
        fake_chat_factory, monkeypatch):
    messages = [{"role": "user" if i % 2 == 0 else "assistant",
                 "content": f"claude turn {i}"} for i in range(4)]
    monkeypatch.setattr(hooks, "_chat", fake_chat_factory(_ANSWER))
    monkeypatch.setattr(transcript, "from_session", lambda sid: messages)
    hooks.on_session_end(session_id="S-api", completed=True,
                         interrupted=False, model="m", platform="hermes")
    assert "host_versions" not in store.read_checkpoint("S-api")


def test_a_model_authored_value_never_survives_the_parse(
        tmp_path, fake_chat_factory):
    checkpoint = serializer.serialize_strict(
        "S", transcript.from_file(_write(
            tmp_path / "x.jsonl", [_claude_row(i) for i in range(4)])),
        chat=fake_chat_factory(_ANSWER))
    assert "host_versions" not in checkpoint


def test_write_checkpoint_cannot_claim_a_host_version(monkeypatch, capsys):
    import io
    body = json.dumps(_EXTRACTION)
    monkeypatch.setattr("sys.stdin", io.StringIO(body))
    assert cli.main(["write-checkpoint", "--project", PROJECT]) == 0
    latest = store.read_latest_body(PROJECT, route=store.Route.OWN,
                                    admit=store.Admit.ANY)
    assert "host_versions" not in latest


def test_a_previous_sessions_versions_are_never_carried(
        tmp_path, fake_chat_factory, monkeypatch):
    first = _write(tmp_path / "S-first.jsonl",
                   [_claude_row(i, "1.0.0") for i in range(4)])
    _cli_door(first, fake_chat_factory, monkeypatch)
    second = _write(tmp_path / "S-second.jsonl",
                    [_claude_row(i, "2.0.0") for i in range(4)])
    _cli_door(second, fake_chat_factory, monkeypatch)
    assert store.read_checkpoint("S-second")["host_versions"] == ["2.0.0"]

    prev = store.read_checkpoint("S-first")
    fresh = {k: v for k, v in _EXTRACTION.items() if k != "host_versions"}
    merged = carry.merge(json.loads(json.dumps(fresh)), prev, 1_782_000_100.0)
    assert "host_versions" not in merged


# ---- forget and audit ----------------------------------------------------

def test_forget_and_audit_privacy_pass_over_the_list(
        tmp_path, fake_chat_factory, monkeypatch, attended):
    path = _write(tmp_path / "S-f.jsonl", [_claude_row(i) for i in range(4)])
    _cli_door(path, fake_chat_factory, monkeypatch)
    assert cli.main(["forget", "keep the first turn",
                     "--project", PROJECT]) == 0
    checkpoint = store.read_checkpoint("S-f")
    assert checkpoint["working_context"]["recent_decisions"] == []
    assert checkpoint["host_versions"] == ["2.1.0"]
    assert cli.main(["audit", "privacy", "--project", PROJECT]) == 0


# ---- daimon why ----------------------------------------------------------

def _why(capsys, item_id, *extra):
    capsys.readouterr()
    assert cli.main(["why", item_id, "--project", PROJECT, *extra]) == 0
    return capsys.readouterr().out


def _captured_item(tmp_path, fake_chat_factory, monkeypatch, rows):
    monkeypatch.setenv("DAIMON_CAPTURE_HOST", "claude-code")
    path = _write(tmp_path / "S-why.jsonl", rows)
    _cli_door(path, fake_chat_factory, monkeypatch)
    return store.read_checkpoint("S-why")["working_context"][
        "recent_decisions"][0]["id"]


def _source_line(text):
    return [ln for ln in text.splitlines() if ln.startswith("Source: ")]


def _set_stored(value):
    """Rewrite the stored session file's field (`None` removes the key)."""
    path = store.config.checkpoint_dir() / "S-why.json"
    body = json.loads(path.read_text(encoding="utf-8"))
    if value is None:
        body.pop("host_versions")
    else:
        body["host_versions"] = value
    path.write_text(json.dumps(body), encoding="utf-8")


@pytest.mark.parametrize("stored, suffix", [
    (["2.1.0"], " (host version 2.1.0)"),
    (["2.1.0", "2.2.0"], " (host versions 2.1.0, 2.2.0)"),
    ([], " (host version unknown)"),
    (None, ""),
    ("2.1.0", ""),
    (["2.1.0", "bad value"], ""),
])
def test_why_names_the_host_version_of_the_source_session(
        tmp_path, fake_chat_factory, monkeypatch, capsys, stored, suffix):
    item_id = _captured_item(tmp_path, fake_chat_factory, monkeypatch,
                             [_claude_row(i) for i in range(4)])
    _set_stored(stored)
    assert _source_line(_why(capsys, item_id)) == [
        "Source: claude-code session S-why" + suffix]
    payload = json.loads(_why(capsys, item_id, "--json"))
    if suffix:
        assert payload["source"]["host_versions"] == stored
    else:
        assert "host_versions" not in payload["source"]
    # the durable receipt is published as it was stored
    assert "host_versions" not in payload["receipt"]["source"]


def test_why_of_a_session_written_without_the_field_adds_nothing(capsys):
    store.write_checkpoint("S-old", {
        "session_id": "S-old", "created": _STAMP,
        "working_context": {
            "active_topic": {"text": "t", "trust": "inferred"},
            "recent_decisions": [
                {"text": "an older decision", "trust": "inferred",
                 "id": "r-aaaaaaaaaaaa"}]},
        "epistemic_snapshot": {}}, project_dir=PROJECT, writer=Writer.HUMAN)
    result = inspector.inspect_item(PROJECT, "r-aaaaaaaaaaaa")
    assert result["source"]["session_id"] == "S-old"
    assert "host_versions" not in result["source"]
    assert _source_line("\n".join(inspector.human_lines(result))) == [
        "Source: claude-code session S-old"]


def test_why_short_rendering_names_the_version_too():
    lines = inspector.human_lines({
        "item": {"item_id": "r-a", "kind": "recent_decision", "text": None},
        "axes": {"capture": "unknown", "lifecycle": "active"},
        "ranking": None,
        "source": {"host": "codex", "session_id": "S",
                   "host_versions": []}})
    assert "Source: codex session S (host version unknown)" in lines


def test_an_item_with_no_source_stays_without_one():
    assert inspector._with_host_versions(None) is None
