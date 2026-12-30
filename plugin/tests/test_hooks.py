import json

import pytest

import daimon_briefing as plugin
from daimon_briefing.hosts import hooks
from daimon_briefing import identity, marks
from tests.conftest import make_messages
from daimon_briefing.surfaces import Writer


@pytest.fixture
def tmp_log_dir(tmp_path):
    # The autouse fixture already points DAIMON_LOG_DIR here; expose the path.
    return tmp_path / ".daimon" / "logs"


def _valid_json(session_id="S1"):
    import json

    return json.dumps(
        {
            "session_id": session_id,
            "working_context": {
                "active_topic": {"text": "t", "trust": "inferred"},
                "open_questions": [{"text": "q", "trust": "inferred"}],
                "recent_decisions": [{"text": "d", "trust": "inferred"}],
            },
            "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []},
        }
    )


# ---- pre_llm_call gating ----


def test_pre_llm_call_returns_none_when_not_first_turn(tmp_checkpoint_dir):
    out = hooks.pre_llm_call(
        session_id="S2", user_message="hi", conversation_history=[], is_first_turn=False,
        model="m", platform="cli",
    )
    assert out is None


def test_pre_llm_call_returns_none_when_no_checkpoint(tmp_checkpoint_dir):
    out = hooks.pre_llm_call(
        session_id="S2", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    assert out is None


def test_pre_llm_call_injects_briefing(tmp_checkpoint_dir, sample_checkpoint,
                                       tmp_path, monkeypatch):
    from daimon_briefing import store

    project = (tmp_path / "proj").resolve()
    project.mkdir()
    monkeypatch.setenv("DAIMON_PROJECT_DIR", str(project))
    store.write_checkpoint("S-prev", sample_checkpoint,
                           project_dir=str(project), writer=Writer.HUMAN)
    out = hooks.pre_llm_call(
        session_id="S2", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    assert isinstance(out, dict)
    assert "context" in out
    assert "PR #6" in out["context"]


def test_pre_llm_call_disabled_returns_none(tmp_checkpoint_dir, sample_checkpoint, monkeypatch):
    from daimon_briefing import store

    store.write_checkpoint("S-prev", sample_checkpoint, writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    out = hooks.pre_llm_call(
        session_id="S2", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    assert out is None


def test_pre_llm_call_never_raises(tmp_checkpoint_dir, monkeypatch):
    # Make the composer explode; hook must swallow it.
    monkeypatch.setattr(hooks.briefing, "compose", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("boom")))
    from daimon_briefing import store

    store.write_checkpoint("S-prev", {"session_id": "x", "working_context": {}, "epistemic_snapshot": {}}, writer=Writer.HUMAN)
    out = hooks.pre_llm_call(
        session_id="S2", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    assert out is None


def test_pre_llm_call_returns_none_when_briefing_is_empty(
    tmp_checkpoint_dir, sample_checkpoint, monkeypatch
):
    from daimon_briefing import store

    store.write_checkpoint("S-prev", sample_checkpoint, writer=Writer.HUMAN)
    monkeypatch.setattr(hooks.briefing, "compose", lambda *args, **kwargs: hooks.briefing.Composed("", ()))
    out = hooks.pre_llm_call(
        session_id="S2", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    assert out is None


# ---- on_session_end gating + safety ----


def test_on_session_end_writes_checkpoint(tmp_checkpoint_dir, fake_chat_factory, monkeypatch):
    from daimon_briefing import store, transcript

    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)

    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli"
    )
    assert store.read_checkpoint("S-end") is not None
    assert store.read_own_stream_latest()["session_id"] == "S-end"


def test_on_session_end_strips_model_supplied_format_version(
        tmp_checkpoint_dir, fake_chat_factory, monkeypatch):
    # #292: on_session_end never goes through cli._run_serialize, so the strip
    # has to live where BOTH entry points call through — this proves it
    # covers the hooks path too, not just cli.
    from daimon_briefing import serializer, store, transcript

    spoofed_version = serializer.PROMPT_VERSION + "-bogus"
    spoofed = json.loads(_valid_json("S-end"))
    spoofed["format_version"] = spoofed_version
    chat = fake_chat_factory(json.dumps(spoofed))
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)

    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli"
    )
    on_disk = store.read_checkpoint("S-end")
    assert on_disk is not None
    assert on_disk["format_version"] == serializer.PROMPT_VERSION
    assert on_disk["format_version"] != spoofed_version


def test_on_session_end_disabled_noop(tmp_checkpoint_dir, fake_chat_factory, monkeypatch):
    from daimon_briefing import store, transcript

    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)
    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli"
    )
    assert store.read_checkpoint("S-end") is None
    assert chat.calls == []


def test_on_session_end_too_short_noop(tmp_checkpoint_dir, fake_chat_factory, monkeypatch):
    from daimon_briefing import store, transcript

    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(3))
    monkeypatch.setattr(hooks, "_chat", chat)
    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli"
    )
    assert store.read_checkpoint("S-end") is None


def test_on_session_end_gate_counts_turns_and_tool_results_like_the_cli_door(
        _isolate_daimon_home, tmp_checkpoint_dir, fake_chat_factory, monkeypatch):
    # #750, #1494: the gate counts what the extractor reads, turns plus tool
    # results, whichever door runs it. 5 turns + 2 tool results is 7, below the
    # default 10, so capture.run's single gate refuses it before the model is
    # called and the hook records the skip with the breakdown.
    from daimon_briefing import store, transcript

    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "10")
    msgs = make_messages(5) + [
        {"role": "tool", "content": "ok", "id": f"t-{i}", "tool_result": True}
        for i in range(2)
    ]
    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setattr(transcript, "from_session", lambda sid: msgs)
    monkeypatch.setattr(hooks, "_chat", chat)
    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli"
    )
    assert chat.calls == []
    assert store.read_checkpoint("S-end") is None
    log = _isolate_daimon_home / "logs" / "serialize.log"
    text = log.read_text(encoding="utf-8")
    assert ("skipped serialize for S-end: transcript too short "
            "(5 turns + 2 tool results = 7 < 10)") in text
    assert "error:" not in text  # a skip, never a lying failure


def test_on_session_end_zero_parsed_transcript_is_a_failure_not_a_skip(
        _isolate_daimon_home, tmp_checkpoint_dir, fake_chat_factory, monkeypatch):
    # scar 0045 / #1292: a session source that yields 0 messages and cannot
    # say it is merely empty (here the host library is unavailable) is a read
    # failure: an `error:` line `status` counts, never "too short" and never
    # silence.
    from daimon_briefing import transcript

    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setattr(transcript, "from_session", lambda sid: [])
    monkeypatch.setattr(hooks, "_chat", chat)
    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli"
    )
    text = (_isolate_daimon_home / "logs" / "serialize.log").read_text(
        encoding="utf-8")
    assert "error: unreadable-transcript" in text
    assert "skipped serialize" not in text
    assert chat.calls == []


def test_on_session_end_all_tool_rows_transcript_is_a_failure_not_a_skip(
        _isolate_daimon_home, tmp_checkpoint_dir, fake_chat_factory, monkeypatch):
    # Same class for the n == 0 shape: many raw records, zero conversation
    # rows is a parse/format problem, not a short session.
    from daimon_briefing import transcript

    msgs = [{"role": "tool", "content": "ok", "id": f"t-{i}", "tool_result": True}
            for i in range(12)]
    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setattr(transcript, "from_session", lambda sid: msgs)
    monkeypatch.setattr(hooks, "_chat", chat)
    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli"
    )
    text = (_isolate_daimon_home / "logs" / "serialize.log").read_text(
        encoding="utf-8")
    assert "error: unreadable-transcript" in text
    assert "skipped serialize" not in text


def test_on_session_end_too_short_skip_lands_in_the_ledger(
        _isolate_daimon_home, tmp_checkpoint_dir, fake_chat_factory, monkeypatch):
    # #750: the CLI door prints AND ledger-logs its too-short skip; the hook
    # door returned bare, so the skip was invisible to `daimon stats`.
    from daimon_briefing import transcript

    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(3))
    monkeypatch.setattr(hooks, "_chat", chat)
    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli"
    )
    log = _isolate_daimon_home / "logs" / "serialize.log"
    text = log.read_text(encoding="utf-8")
    assert "skipped serialize for S-end: transcript too short (3 turns + 0 tool results = 3 < 10)" in text


def test_on_session_end_never_raises_when_serializer_explodes(tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import transcript

    def boom(sid):
        raise RuntimeError("transcript read blew up")

    monkeypatch.setattr(transcript, "from_session", boom)
    # Must not propagate.
    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli"
    )


def test_on_session_end_never_raises_when_chat_explodes(tmp_checkpoint_dir, fake_chat_factory, monkeypatch):
    from daimon_briefing import store, transcript

    chat = fake_chat_factory(RuntimeError("kaboom"))
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)
    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli"
    )
    assert store.read_checkpoint("S-end") is None


# ---- #185: identical-bytes guard (shared with cli._run_serialize) ----


def test_on_session_end_skips_when_transcript_hash_matches_checkpoint(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch, tmp_path
):
    from daimon_briefing import store, transcript as transcript_mod

    tpath = tmp_path / "S-end.jsonl"
    tpath.write_text('{"role": "user", "content": "hi"}\n')
    sha = transcript_mod.file_sha256(tpath)
    store.write_checkpoint("S-end", {**json.loads(_valid_json("S-end")), "transcript_hash": sha}, writer=Writer.HUMAN)

    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setattr(transcript_mod, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)

    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli",
        transcript_path=str(tpath),
    )
    assert chat.calls == []  # never invoked — the guard short-circuited before the LLM


def test_on_session_end_proceeds_when_transcript_hash_differs(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch, tmp_path
):
    from daimon_briefing import store, transcript as transcript_mod

    tpath = tmp_path / "S-end.jsonl"
    tpath.write_text('{"role": "user", "content": "hi"}\n')
    store.write_checkpoint("S-end", {**json.loads(_valid_json("S-end")), "transcript_hash": "stale"}, writer=Writer.HUMAN)

    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setattr(transcript_mod, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)

    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli",
        transcript_path=str(tpath),
    )
    assert len(chat.calls) == 1
    assert store.read_checkpoint("S-end") is not None


def test_on_session_end_proceeds_when_format_version_is_stale(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch, tmp_path
):
    # #293: bytes match but the checkpoint predates a PROMPT_VERSION bump —
    # the hooks path must get the same version-aware behavior as cli._run_serialize.
    from daimon_briefing import store, transcript as transcript_mod

    tpath = tmp_path / "S-end.jsonl"
    tpath.write_text('{"role": "user", "content": "hi"}\n')
    sha = transcript_mod.file_sha256(tpath)
    store.write_checkpoint(
        "S-end",
        {**json.loads(_valid_json("S-end")), "transcript_hash": sha, "format_version": "D-000"}, writer=Writer.HUMAN
    )

    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setattr(transcript_mod, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)

    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli",
        transcript_path=str(tpath),
    )
    assert len(chat.calls) == 1


def test_on_session_end_proceeds_when_no_transcript_path_given(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch
):
    # No file-based transcript to hash — the guard can't act, so behavior stays
    # exactly as before #185 (fail-open, never blocks a legitimate capture).
    from daimon_briefing import transcript as transcript_mod

    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setattr(transcript_mod, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)

    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli"
    )
    assert len(chat.calls) == 1


def test_on_session_end_uses_detailed_coverage_for_matching_transcript(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch, tmp_path
):
    from daimon_briefing import transcript as transcript_mod

    tpath = tmp_path / "S-end.jsonl"
    tpath.write_text(
        '{"type":"user","uuid":"u1","message":{"role":"user","content":"hi"}}\n'
        '{"type":"assistant","uuid":"a1","message":{"role":"assistant","content":"done"}}\n',
        encoding="utf-8",
    )
    messages = transcript_mod.from_file(tpath)
    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setattr(transcript_mod, "from_session", lambda sid: messages)
    monkeypatch.setattr(hooks, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "1")

    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli",
        transcript_path=str(tpath),
    )
    assert len(chat.calls) == 1


def test_on_session_end_uses_file_messages_when_session_has_none(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch, tmp_path
):
    from daimon_briefing import transcript as transcript_mod

    tpath = tmp_path / "S-end.jsonl"
    tpath.write_text(
        '{"type":"user","uuid":"u1","message":{"role":"user","content":"hi"}}\n',
        encoding="utf-8",
    )
    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setattr(transcript_mod, "from_session", lambda sid: [])
    monkeypatch.setattr(hooks, "_chat", chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "1")

    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli",
        transcript_path=str(tpath),
    )
    assert len(chat.calls) == 1


def test_on_session_end_proceeds_when_no_existing_checkpoint(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch, tmp_path
):
    from daimon_briefing import transcript as transcript_mod

    tpath = tmp_path / "S-end.jsonl"
    tpath.write_text('{"role": "user", "content": "hi"}\n')
    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setattr(transcript_mod, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)

    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli",
        transcript_path=str(tpath),
    )
    assert len(chat.calls) == 1


def test_on_session_end_hash_match_skip_is_ledgered_with_its_code(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch, tmp_path
):
    # #1494: the Hermes-only hash-match skip goes through the one skip writer,
    # so `serializes` reports it as skipped/unchanged instead of not-found.
    from daimon_briefing import config, store, transcript as transcript_mod

    tpath = tmp_path / "S-end.jsonl"
    tpath.write_text('{"role": "user", "content": "hi"}\n')
    sha = transcript_mod.file_sha256(tpath)
    store.write_checkpoint("S-end", {**json.loads(_valid_json("S-end")), "transcript_hash": sha}, writer=Writer.HUMAN)

    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setattr(transcript_mod, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)

    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli",
        transcript_path=str(tpath),
    )
    assert chat.calls == []
    text = (config.log_dir() / "serialize.log").read_text(encoding="utf-8")
    assert ("skipped serialize for S-end: transcript unchanged since "
            "checkpoint (hash match) [skip=unchanged]") in text
    assert "error:" not in text


def test_on_session_end_disabled_skip_is_ledgered_with_its_code(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch
):
    from daimon_briefing import config, transcript

    monkeypatch.setenv("DAIMON_DISABLE", "1")
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", fake_chat_factory(_valid_json("S-end")))
    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli"
    )
    text = (config.log_dir() / "serialize.log").read_text(encoding="utf-8")
    assert "skipped serialize for S-end: daimon disabled" in text
    assert text.rstrip().endswith("[skip=disabled]")


def test_on_session_end_too_short_skip_carries_its_code(
        _isolate_daimon_home, tmp_checkpoint_dir, fake_chat_factory, monkeypatch):
    from daimon_briefing import transcript

    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "10")
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(3))
    monkeypatch.setattr(hooks, "_chat", fake_chat_factory(_valid_json("S-end")))
    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli"
    )
    text = (_isolate_daimon_home / "logs" / "serialize.log").read_text(
        encoding="utf-8")
    assert text.rstrip().endswith(
        "(3 turns + 0 tool results = 3 < 10) [skip=too-short]")


def test_on_session_end_guard_never_raises_when_transcript_unchanged_raises(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch, tmp_path
):
    from daimon_briefing import transcript as transcript_mod

    tpath = tmp_path / "S-end.jsonl"
    tpath.write_text('{"role": "user", "content": "hi"}\n')
    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setattr(transcript_mod, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)
    monkeypatch.setattr(hooks.store, "transcript_unchanged", _raiser)

    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli",
        transcript_path=str(tpath),
    )  # must not raise — swallowed by the outer never-raise contract


# ---- never-raise: failure injection at every dependency seam ----


def _raiser(*_a, **_k):
    raise RuntimeError("injected failure")


def test_on_session_end_never_raises_when_config_raises(tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setattr(hooks.config, "is_disabled", _raiser)
    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli"
    )  # must not raise


def test_pre_llm_call_never_raises_when_config_raises(tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setattr(hooks.config, "is_disabled", _raiser)
    out = hooks.pre_llm_call(
        session_id="S2", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    assert out is None


def test_pre_llm_call_never_raises_when_read_latest_raises(tmp_checkpoint_dir, monkeypatch):
    # Installed over the symbol pre_llm_call ACTUALLY calls (#795 stage 2):
    # left on read_latest, this fake would sit on a symbol nobody calls, the
    # injected failure would never fire, and the fail-open guard would stop
    # being tested in a green suite.
    monkeypatch.setattr(hooks.store, "read_latest_body", _raiser)
    out = hooks.pre_llm_call(
        session_id="S2", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    assert out is None


def test_pre_llm_call_never_raises_on_corrupt_latest_json(tmp_checkpoint_dir):
    # Real corrupt file on disk, not a mock: read_latest will raise JSONDecodeError.
    tmp_checkpoint_dir.mkdir(parents=True, exist_ok=True)
    (tmp_checkpoint_dir / "latest.json").write_text("{not json!", encoding="utf-8")
    out = hooks.pre_llm_call(
        session_id="S2", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    assert out is None


def test_on_session_end_never_raises_when_store_write_raises(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch
):
    from daimon_briefing import transcript

    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)
    monkeypatch.setattr(hooks.store, "write_checkpoint", _raiser)
    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli"
    )  # must not raise


# ---- timeout budget: DAIMON_TIMEOUT is a TOTAL deadline for the serialize work ----


def test_on_session_end_passes_deadline_to_chat(tmp_checkpoint_dir, fake_chat_factory, monkeypatch):
    import time

    from daimon_briefing import transcript

    monkeypatch.setenv("DAIMON_TIMEOUT", "90")
    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)

    before = time.monotonic()
    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli"
    )
    after = time.monotonic()
    deadline = chat.calls[0]["kwargs"].get("deadline")
    assert deadline is not None
    # Deadline computed at hook start: now + DAIMON_TIMEOUT (total budget).
    assert before + 90 <= deadline <= after + 90


# ---- #74: both hook call sites normalize the project dir via resolve_project_root ----


def test_on_session_end_routes_project_through_resolve_project_root(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch
):
    from daimon_briefing import transcript

    chat = fake_chat_factory(_valid_json("S-end"))
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)
    monkeypatch.setattr(hooks.config, "resolve_project_root", lambda raw: "/git/top")

    captured = {}

    def _spy(session_id, checkpoint, project_dir=None, admit=False, **kwargs):
        captured["project_dir"] = project_dir
        captured["writer"] = kwargs.get("writer")
        return None

    monkeypatch.setattr(hooks.store, "write_checkpoint", _spy)
    hooks.on_session_end(
        session_id="S-end", completed=True, interrupted=False, model="m", platform="cli"
    )
    assert captured["project_dir"] == "/git/top"
    assert captured["writer"] is Writer.ADMISSION


def test_pre_llm_call_routes_project_through_resolve_project_root(
    tmp_checkpoint_dir, monkeypatch
):
    monkeypatch.setattr(hooks.config, "resolve_project_root", lambda raw: "/git/top")

    captured = {}

    def _spy(project_dir=None, *, route, admit):
        captured["project_dir"] = project_dir
        captured["route"] = route
        captured["admit"] = admit
        return hooks.store.ReadResult(None, False, None)

    # #1132 PR 7a: the injection read goes through the view, which reads
    # `store.read_latest_result` (the route fact rides on the result).
    monkeypatch.setattr(hooks.store, "read_latest_result", _spy)
    out = hooks.pre_llm_call(
        session_id="S2", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    # The read returned None, so there is no briefing; the folder is bound to
    # no bucket, so the one thing the host is told is the unbound notice.
    assert out == {"context": marks.warning(identity.UNBOUND_NOTICE) + "\n"}
    assert captured["project_dir"] == "/git/top"


# ---- #795 stage 2: the injection read's ROUTE argument, asserted (#784) ----
# No test anywhere asserted the foreign-suppression argument at the injection
# site — the tenant-leak fix shipped with no unit-level guard on the one line
# that carries it. After the enum migration a wrong Route returns another
# project's dict with the right type and no exception, so this argument test
# is the only thing between a bad edit and the #784 leak.


def _route_spy(captured):
    def _spy(project_dir=None, *, route, admit):
        captured.update(project_dir=project_dir, route=route, admit=admit)
        return hooks.store.ReadResult(None, False, None)
    return _spy


def test_pre_llm_call_reads_own_route_for_a_known_project(tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setattr(hooks.config, "resolve_project_root", lambda raw: "/git/top")
    captured = {}
    monkeypatch.setattr(hooks.store, "read_latest_result",
                        _route_spy(captured))
    out = hooks.pre_llm_call(
        session_id="S2", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    assert out == {"context": marks.warning(identity.UNBOUND_NOTICE) + "\n"}
    assert captured["route"] is store.Route.OWN
    assert captured["admit"] is store.Admit.ANY
    assert captured["project_dir"] == "/git/top"


@pytest.mark.parametrize("opt_in", [False, True])
def test_pre_llm_call_reads_nothing_when_project_is_unknown(
        tmp_checkpoint_dir, monkeypatch, opt_in):
    """#1223: an unknown project is denied. The read is not even attempted,
    and the operator's global-fallback opt-in does not resurrect it: that
    opt-in is for a project that has an identity."""
    monkeypatch.setattr(hooks.config, "resolve_project_root", lambda raw: None)
    if opt_in:
        monkeypatch.setenv("DAIMON_BRIEF_GLOBAL_FALLBACK", "full")
    captured = {}
    monkeypatch.setattr(hooks.store, "read_latest_result",
                        _route_spy(captured))
    out = hooks.pre_llm_call(
        session_id="S2", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    assert out is None
    assert captured == {}


def test_pre_llm_call_env_opt_in_restores_the_global_fallback(tmp_checkpoint_dir, monkeypatch):
    from daimon_briefing import store
    monkeypatch.setattr(hooks.config, "resolve_project_root", lambda raw: "/git/top")
    monkeypatch.setenv("DAIMON_BRIEF_GLOBAL_FALLBACK", "full")
    captured = {}
    monkeypatch.setattr(hooks.store, "read_latest_result",
                        _route_spy(captured))
    hooks.pre_llm_call(
        session_id="S2", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    assert captured["route"] is store.Route.OWN_ELSE_GLOBAL


# ---- #103 I1: pre_llm_call must withhold resolved items before injecting ----


def test_pre_llm_call_withholds_resolved_item(tmp_checkpoint_dir, sample_checkpoint, monkeypatch):
    # hermes' pre_llm_call rendered the RAW checkpoint — a resolved item still
    # auto-injected into every new session's context. Fix mirrors _cmd_brief:
    # read this project's resolutions, open it through the view, then render.
    # A project_dir is required: resolutions() no-ops (empty dict) for the
    # unrouted/global bucket (project_slug(None) is None), so the fixture
    # must route through a real project like the CLI-level #103 tests do.
    from daimon_briefing import store

    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/repo/x")
    store.write_checkpoint("S-prev", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    written = store.read_latest_body(project_dir="/repo/x",
                                     route=store.Route.OWN_ELSE_GLOBAL,
                                     admit=store.Admit.ANY)
    item_id = written["working_context"]["open_questions"][1]["id"]
    store.append_event(item_id, "resolved", project_dir="/repo/x", source="cli", writer=Writer.HUMAN)
    out = hooks.pre_llm_call(
        session_id="S2", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    assert isinstance(out, dict)
    assert "Chunk threshold for the serializer" not in out["context"]
    # PR #6 item is untouched — only the resolved item is withheld.
    assert "PR #6" in out["context"]


def test_pre_llm_call_withholds_a_quarantined_value(
        tmp_checkpoint_dir, sample_checkpoint, monkeypatch):
    # #1109 PR 2 review: this is the most important read path — a quarantined
    # value must not auto-inject into every new session's context, since
    # that is the one surface the agent sees without asking for it.
    from daimon_briefing import store, trust

    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/repo/x")
    store.write_checkpoint("S-prev", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)
    trust.propose(text="Chunk threshold for the serializer", kind="question",
                  reason="planted, not a real open question",
                  evidence=["issue:1109"], channel="cli-tty",
                  project_dir="/repo/x")
    out = hooks.pre_llm_call(
        session_id="S2", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    assert isinstance(out, dict)
    assert "Chunk threshold for the serializer" not in out["context"]
    # Selectivity control: an unrelated live item still injects.
    assert "PR #6" in out["context"]


def test_pre_llm_call_fails_open_when_resolutions_raises(
    tmp_checkpoint_dir, sample_checkpoint, monkeypatch
):
    # Withhold machinery must never suppress the injection path either — a
    # broken events.jsonl still injects the full, unfiltered briefing.
    from daimon_briefing import store

    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/repo/x")
    store.write_checkpoint("S-prev", sample_checkpoint, project_dir="/repo/x", writer=Writer.HUMAN)

    def _boom(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(hooks.store, "resolutions", _boom)
    out = hooks.pre_llm_call(
        session_id="S2", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    assert isinstance(out, dict)
    assert "Chunk threshold for the serializer" in out["context"]


# ---- register(ctx) ----


def test_register_wires_hooks_and_skill():
    calls = {"hooks": [], "skills": []}

    class Ctx:
        def register_hook(self, event, cb):
            calls["hooks"].append(event)

        def register_skill(self, name, path):
            calls["skills"].append((name, path))

    plugin.register(Ctx())
    assert "on_session_end" in calls["hooks"]
    assert "pre_llm_call" in calls["hooks"]
    assert len(calls["skills"]) == 2
    names = {n for n, _ in calls["skills"]}
    assert names == {"daimon-briefing", "daimon-end"}
    assert all(str(p).endswith("SKILL.md") for _, p in calls["skills"])


def _register_under(root, monkeypatch):
    """Run register() as if the package lived at <root>/plugin/daimon_briefing."""
    calls = []

    class Ctx:
        def register_hook(self, event, cb):
            pass

        def register_skill(self, name, path):
            calls.append(name)

    monkeypatch.setattr(
        plugin, "__file__",
        str(root / "plugin" / "daimon_briefing" / "__init__.py"))
    plugin.register(Ctx())
    return calls


def test_register_ignores_a_skills_dir_that_is_not_daimons(tmp_path, monkeypatch):
    # #643 moved the skills to the PLUGIN ROOT, which is the repo root — so the
    # lookup walks three parents up. From an installed wheel that lands on an
    # arbitrary directory, and a bare is_dir() would hand a stranger's skills/
    # to the host as daimon's own. The plugin manifest is the proof of identity.
    (tmp_path / "skills" / "not-ours").mkdir(parents=True)
    (tmp_path / "skills" / "not-ours" / "SKILL.md").write_text("---\n---\n")

    assert _register_under(tmp_path, monkeypatch) == []


def test_register_finds_skills_beside_the_plugin_manifest(tmp_path, monkeypatch):
    (tmp_path / ".claude-plugin").mkdir()
    (tmp_path / ".claude-plugin" / "plugin.json").write_text("{}")
    (tmp_path / "skills" / "mine").mkdir(parents=True)
    (tmp_path / "skills" / "mine" / "SKILL.md").write_text("---\n---\n")

    assert _register_under(tmp_path, monkeypatch) == ["mine"]


# ---- on_session_end scar harvest wiring (#76) ----


def test_on_session_end_runs_harvest_when_enabled(tmp_checkpoint_dir, fake_chat_factory, monkeypatch):
    from daimon_briefing import transcript

    chat = fake_chat_factory(_valid_json("S-h"))
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)
    monkeypatch.setenv("DAIMON_SCAR_HARVEST", "1")
    monkeypatch.setattr(hooks.config, "resolve_project_root", lambda raw: "/git/top")

    seen = {}

    def _spy(messages, project_root=None, session_id=None):
        seen["root"] = project_root
        seen["sid"] = session_id
        return 0

    monkeypatch.setattr(hooks.harvest, "run", _spy)
    hooks.on_session_end(session_id="S-h", completed=True, interrupted=False, model="m", platform="cli")
    assert seen == {"root": "/git/top", "sid": "S-h"}


def test_on_session_end_skips_harvest_when_disabled(tmp_checkpoint_dir, fake_chat_factory, monkeypatch):
    from daimon_briefing import transcript

    chat = fake_chat_factory(_valid_json("S-h"))
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)
    monkeypatch.delenv("DAIMON_SCAR_HARVEST", raising=False)

    called = {"n": 0}
    monkeypatch.setattr(hooks.harvest, "run", lambda *a, **k: called.__setitem__("n", called["n"] + 1))
    hooks.on_session_end(session_id="S-h", completed=True, interrupted=False, model="m", platform="cli")
    assert called["n"] == 0


def test_on_session_end_checkpoint_survives_harvest_explosion(tmp_checkpoint_dir, fake_chat_factory, monkeypatch):
    from daimon_briefing import store, transcript

    chat = fake_chat_factory(_valid_json("S-h"))
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)
    monkeypatch.setenv("DAIMON_SCAR_HARVEST", "1")
    monkeypatch.setattr(hooks.harvest, "run", _raiser)  # harvest blows up

    hooks.on_session_end(session_id="S-h", completed=True, interrupted=False, model="m", platform="cli")
    assert store.read_checkpoint("S-h") is not None  # checkpoint written despite harvest crash


# ---- #142: a failed in-process capture must land in serialize.log (the ledger) ----


def _ledger_text():
    from daimon_briefing import config

    return (config.log_dir() / "serialize.log").read_text(encoding="utf-8")


def _fail_session(fake_chat_factory, monkeypatch, session_id="S-fail", **kwargs):
    """Drive on_session_end into a real capture failure: the LLM explodes."""
    from daimon_briefing import transcript

    chat = fake_chat_factory(RuntimeError("kaboom"))
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)
    hooks.on_session_end(
        session_id=session_id, completed=True, interrupted=False, model="m",
        platform="cli", **kwargs,
    )


def test_on_session_end_failure_writes_attributed_ledger_entry(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch
):
    # log.exception alone reaches nothing `status`/`heal` parse — the failure
    # must land in serialize.log in the CLI writer's exact shape, attributed
    # to its session by the per-session ledger fold.
    import time

    from daimon_briefing import cli

    _fail_session(fake_chat_factory, monkeypatch, session_id="S-fail")

    text = _ledger_text()
    entry = cli._session_ledger(text, time.time()).get("S-fail")
    assert entry is not None
    assert entry["result_kind"] == "error"
    assert entry["spawned"] is True  # classified by the normal heal rules
    assert "kaboom" in (entry["result_line"] or "")


def test_failure_ledgered_even_when_project_resolution_raises(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch
):
    # Project attribution is best-effort decoration: if resolving the project
    # root itself blows up, the failure must still reach the ledger as '?'.
    import time

    from daimon_briefing import cli, config

    def _boom(_dir):
        raise RuntimeError("no project root")

    monkeypatch.setattr(config, "resolve_project_root", _boom)
    _fail_session(fake_chat_factory, monkeypatch, session_id="S-noproj")

    text = _ledger_text()
    assert "project: ?" in text
    entry = cli._session_ledger(text, time.time()).get("S-noproj")
    assert entry is not None
    assert entry["result_kind"] == "error"


def test_status_counts_failed_in_process_capture(
    tmp_checkpoint_dir, fake_chat_factory, capsys, monkeypatch
):
    import json

    from daimon_briefing import cli

    _fail_session(fake_chat_factory, monkeypatch, session_id="S-fail")

    cli.main(["status", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert "S-fail" in [f["sid"] for f in data["outstanding"]]


def test_heal_plan_includes_failed_in_process_capture(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch
):
    # No transcript file on disk -> not auto-repairable, but the plan must
    # still surface the failed session instead of pretending nothing happened.
    import time

    from daimon_briefing import cli

    _fail_session(fake_chat_factory, monkeypatch, session_id="S-fail")

    plan = cli._heal_plan(_ledger_text(), time.time())
    listed = [s["sid"] for s in plan["skipped"]]
    if plan["target"] is not None:
        listed.append(plan["target"]["sid"])
    assert "S-fail" in listed


def test_heal_retries_failed_in_process_capture_with_transcript(
    tmp_checkpoint_dir, fake_chat_factory, capsys, monkeypatch
):
    # When the host hands the hook a real transcript file, the failure is
    # healable like any spawned-CLI failure: heal targets it, marks the ONE
    # retry (#26), and the retry writes the checkpoint.
    import time
    from pathlib import Path

    from daimon_briefing import cli, store

    tpath = Path(__file__).parent / "fixtures" / "sample_transcript.md"
    sid = tpath.stem  # ledger attribution: session id == transcript stem

    _fail_session(fake_chat_factory, monkeypatch, session_id=sid,
                  transcript_path=str(tpath))

    plan = cli._heal_plan(_ledger_text(), time.time())
    assert plan["target"] is not None
    assert plan["target"]["sid"] == sid

    good_chat = fake_chat_factory(_valid_json(sid))
    monkeypatch.setattr(cli, "_chat", good_chat)
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    assert cli.main(["heal"]) == 0
    assert store.read_checkpoint(sid) is not None
    assert f"session-start: retry serialize for {sid}" in _ledger_text()


def test_on_session_end_failure_ignores_mismatched_transcript_path(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch
):
    # A host transcript path whose stem is NOT the session id would split the
    # failure across two ledger entries (spawn under one id, error under
    # another) — fall back to the session id token instead.
    import time

    from daimon_briefing import cli

    _fail_session(fake_chat_factory, monkeypatch, session_id="S-fail",
                  transcript_path="/somewhere/else.jsonl")

    entry = cli._session_ledger(_ledger_text(), time.time()).get("S-fail")
    assert entry is not None
    assert entry["result_kind"] == "error"
    assert entry["spawned"] is True


def test_on_session_end_success_leaves_no_ledger_entry(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch
):
    from daimon_briefing import config, transcript

    chat = fake_chat_factory(_valid_json("S-ok"))
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)
    hooks.on_session_end(
        session_id="S-ok", completed=True, interrupted=False, model="m", platform="cli"
    )
    assert not (config.log_dir() / "serialize.log").exists()


def test_on_session_end_too_short_serialize_leaves_no_failure_entry(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch
):
    # A too-short session is a legitimate skip, not a loss — it must never be
    # ledgered as a failure heal would try to repair.
    from daimon_briefing import config, serializer, transcript

    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", fake_chat_factory(_valid_json("S-tiny")))

    def _too_short(*_a, **_k):
        raise serializer.TooShortError("too short")

    monkeypatch.setattr(hooks.serializer, "serialize_strict", _too_short, raising=False)
    hooks.on_session_end(
        session_id="S-tiny", completed=True, interrupted=False, model="m", platform="cli"
    )
    log_file = config.log_dir() / "serialize.log"
    assert not log_file.exists() or "error:" not in log_file.read_text(encoding="utf-8")


def test_on_session_end_never_raises_when_ledger_write_fails(
    tmp_checkpoint_dir, fake_chat_factory, monkeypatch
):
    monkeypatch.setattr(hooks.config, "log_dir", _raiser)
    _fail_session(fake_chat_factory, monkeypatch, session_id="S-fail")  # must not raise


def test_hooks_docstring_no_stale_project_name():
    assert "hermes" not in (hooks.__doc__ or "").lower()


def test_on_session_end_warms_index_after_write(tmp_checkpoint_dir, fake_chat_factory, monkeypatch):
    # #246: the SessionEnd hook is the background home of the rebuild — the
    # next session's first-prompt recall-inject must find the index fresh.
    from daimon_briefing import recall, transcript

    chat = fake_chat_factory(_valid_json("S-warm"))
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", chat)
    calls = []
    monkeypatch.setattr(recall, "warm", lambda: calls.append(1))

    hooks.on_session_end(
        session_id="S-warm", completed=True, interrupted=False, model="m", platform="cli"
    )
    assert calls == [1]


# ---- #784: the injection path must not render another project's checkpoint ----


def _foreign_checkpoint_with_project_b(tmp_path, monkeypatch, sample_checkpoint):
    """Project A holds the only checkpoint, so the GLOBAL pointer points at A.
    Project B has no bucket at all. Returns B's path, routed as the session's
    project."""
    from daimon_briefing import store

    project_a = tmp_path / "project-a"
    project_b = tmp_path / "project-b"
    project_a.mkdir()
    project_b.mkdir()
    store.write_checkpoint("S-a", sample_checkpoint, project_dir=str(project_a), writer=Writer.HUMAN)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", str(project_b))
    return project_a, project_b


def test_pre_llm_call_does_not_inject_another_projects_checkpoint(
    tmp_checkpoint_dir, sample_checkpoint, tmp_path, monkeypatch
):
    """A fresh project's first session must not receive project A's briefing."""
    _foreign_checkpoint_with_project_b(tmp_path, monkeypatch, sample_checkpoint)
    out = hooks.pre_llm_call(
        session_id="S-b", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    text = (out or {}).get("context", "")
    assert "PR #6" not in text, "another project's checkpoint body was injected"


def test_pre_llm_call_global_fallback_is_opt_in(
    tmp_checkpoint_dir, sample_checkpoint, tmp_path, monkeypatch
):
    """Single-project users who opted in keep today's behavior, same env var
    that governs `daimon brief`."""
    _foreign_checkpoint_with_project_b(tmp_path, monkeypatch, sample_checkpoint)
    monkeypatch.setenv("DAIMON_BRIEF_GLOBAL_FALLBACK", "full")
    out = hooks.pre_llm_call(
        session_id="S-b", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    assert "PR #6" in (out or {}).get("context", "")


def test_pre_llm_call_torn_project_pointer_does_not_fall_through_to_foreign_body(
    tmp_checkpoint_dir, sample_checkpoint, tmp_path, monkeypatch
):
    """A torn own-pointer is not the same as 'no data'. read_latest treats it as
    absent and falls through, so a project WITH a bucket can still be handed a
    foreign body. Detecting the fallback by path existence cannot see this."""
    from daimon_briefing import store

    _project_a, project_b = _foreign_checkpoint_with_project_b(
        tmp_path, monkeypatch, sample_checkpoint)
    torn = store.project_latest_path(str(project_b))
    torn.parent.mkdir(parents=True, exist_ok=True)
    torn.write_text("{not json", encoding="utf-8")
    out = hooks.pre_llm_call(
        session_id="S-b", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    assert "PR #6" not in (out or {}).get("context", "")


def test_pre_llm_call_unknown_project_gets_no_briefing(
    tmp_checkpoint_dir, sample_checkpoint, monkeypatch
):
    """#1223: with no project identity there is nothing to scope a read to and
    nothing that can be called foreign, so the host gets no briefing. The
    newest checkpoint of any project is never the answer, and neither are the
    standing rulings, which are scoped to a project."""
    from daimon_briefing import store

    monkeypatch.delenv("DAIMON_PROJECT_DIR", raising=False)
    store.write_checkpoint("S-prev", sample_checkpoint, writer=Writer.HUMAN)
    out = hooks.pre_llm_call(
        session_id="S2", user_message="hi", conversation_history=[], is_first_turn=True,
        model="m", platform="cli",
    )
    assert out is None


# ---- #1179 PR 2: the Hermes door holds a heartbeat lease (D3) ----


def _beat_path(tmp_log_dir, sid):
    return tmp_log_dir / "heartbeats" / sid


def test_on_session_end_stamps_during_capture_and_clears_on_success(
        tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch):
    from daimon_briefing import transcript
    from daimon_briefing.serialize import capture

    seen = {}
    real_run = capture.run

    def run(sid, *a, **kw):
        seen["during"] = _beat_path(tmp_log_dir, sid).exists()
        return real_run(sid, *a, **kw)

    monkeypatch.setattr(capture, "run", run)
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", fake_chat_factory(_valid_json("S-hb")))
    hooks.on_session_end(session_id="S-hb", completed=True, interrupted=False,
                         model="m", platform="cli")
    assert seen["during"] is True
    assert not _beat_path(tmp_log_dir, "S-hb").exists()


def test_on_session_end_clears_the_stamp_before_the_index_warm(
        tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch):
    from daimon_briefing import transcript

    states = []
    monkeypatch.setattr(hooks.recall, "warm",
                        lambda: states.append(_beat_path(tmp_log_dir, "S-w").exists()))
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", fake_chat_factory(_valid_json("S-w")))
    hooks.on_session_end(session_id="S-w", completed=True, interrupted=False,
                         model="m", platform="cli")
    assert states == [False]


def test_on_session_end_failure_lines_land_while_the_stamp_exists(
        tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch):
    from daimon_briefing import transcript

    seen = []
    real = hooks._ledger_failure

    def spy(sid, exc, elapsed, transcript_path=None):
        seen.append(_beat_path(tmp_log_dir, sid).exists())
        real(sid, exc, elapsed, transcript_path)

    monkeypatch.setattr(hooks, "_ledger_failure", spy)
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", fake_chat_factory(RuntimeError("kaboom")))
    hooks.on_session_end(session_id="S-f", completed=True, interrupted=False,
                         model="m", platform="cli")
    assert seen == [True]
    assert "error: " in (tmp_log_dir / "serialize.log").read_text()
    assert not _beat_path(tmp_log_dir, "S-f").exists()


def test_on_session_end_refused_admission_line_lands_while_the_stamp_exists(
        tmp_checkpoint_dir, tmp_log_dir, monkeypatch):
    from daimon_briefing import jsonl, transcript
    from daimon_briefing.serialize import capture

    def refuse(*a, **kw):
        raise jsonl.Refused("events.jsonl", "unreadable", "", "repair it",
                            admission=True)

    seen = []
    real = hooks._ledger_failure
    monkeypatch.setattr(hooks, "_ledger_failure",
                        lambda sid, *a, **kw: (
                            seen.append(_beat_path(tmp_log_dir, sid).exists()),
                            real(sid, *a, **kw)))
    monkeypatch.setattr(capture, "run", refuse)
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    hooks.on_session_end(session_id="S-r", completed=True, interrupted=False,
                         model="m", platform="cli")
    assert seen == [True]
    assert "admission refused" in (tmp_log_dir / "serialize.log").read_text()
    assert not _beat_path(tmp_log_dir, "S-r").exists()


def test_on_session_end_stamps_the_project_slug_and_empty_without_a_root(
        tmp_checkpoint_dir, tmp_log_dir, fake_chat_factory, monkeypatch):
    from daimon_briefing import config, store, transcript
    from daimon_briefing.serialize import capture

    contents = []
    real_run = capture.run

    def run(sid, *a, **kw):
        contents.append(_beat_path(tmp_log_dir, sid).read_text())
        return real_run(sid, *a, **kw)

    monkeypatch.setattr(capture, "run", run)
    monkeypatch.setattr(transcript, "from_session", lambda sid: make_messages(20))
    monkeypatch.setattr(hooks, "_chat", fake_chat_factory(_valid_json("S-slug")))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/p/hermes")
    hooks.on_session_end(session_id="S-slug", completed=True, interrupted=False,
                         model="m", platform="cli")
    assert contents == [store.project_slug(
        config.resolve_project_root(config.project_dir()))]
    assert contents[0]

    monkeypatch.setattr(config, "resolve_project_root", lambda d: None)
    hooks.on_session_end(session_id="S-noroot", completed=True,
                         interrupted=False, model="m", platform="cli")
    assert contents[1] == ""


def test_on_session_end_disabled_writes_no_stamp(
        tmp_checkpoint_dir, tmp_log_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    hooks.on_session_end(session_id="S-off", completed=True, interrupted=False,
                         model="m", platform="cli")
    assert not (tmp_log_dir / "heartbeats").exists()
