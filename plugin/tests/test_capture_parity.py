"""#432 standing parity guard: the hook and CLI capture entry points must
produce IDENTICAL checkpoints — and emit the same ledger events — from
identical input.

The two doors (`hooks.on_session_end`, `cli._run_serialize`) had drifted:
the hook skipped the CLI-layer pipeline (created stamp from the transcript
end, transcript_hash, carry.merge + resolved fold, bind_links, supersede
emission with its #425 forgotten-filter, and the #376 rejection ledger).
Both must call the ONE shared pipeline; this test fails CI on any future
re-divergence.

Fixed-clock conventions (scar 0016): all time that lands on disk is threaded
from the transcript's own row stamps (`created` -> carry `now` -> first_seen);
the transcript file's mtime is pinned via os.utime so the mtime fallback can
never smuggle wall clock in. The ONE nondeterministic field per ledger row is
the append-time `ts` wall stamp — popped before comparison and listed as the
intended difference.
"""

import copy
import json
import os

from daimon_briefing import cli, provenance, store, transcript
from daimon_briefing.hosts import hooks
from daimon_briefing.surfaces import Writer

PROJECT = "/p/parity"
SESSION = "S-parity"

# Previous checkpoint, seeded IDENTICALLY into both stores: one open question
# for carry to fold, one decision for bind_links to target.
_PREV = {
    "session_id": "S-prev",
    "created": "2026-06-25T08:00:00Z",
    "working_context": {
        "active_topic": {"text": "prior topic", "trust": "inferred"},
        "open_questions": [
            {"text": "quorint reconciliation loop unresolved", "trust": "inferred",
             "importance": 7, "first_seen": "2026-06-20T00:00:00Z"},
        ],
        "recent_decisions": [
            {"text": "use gateway A for serialize", "trust": "inferred"},
        ],
    },
    "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": [],
                           "contradictions_flagged": []},
}

# The extraction both fake LLMs return. Exercises every drifted step:
# - a supersedes link with a free-text target that uniquely matches the prev
#   decision -> bind_links pair -> supersede-candidate event in events.jsonl;
# - a verbatim item whose quote is NOT in the transcript -> quote_verified
#   False -> a #376 rejection row in verification.jsonl;
# - a verbatim item whose quote DOES verify. This one was deliberately
#   absent until #604 because a hit stamped wall-clock `last_verified`.
#   That workaround never covered the whole hazard — #595 put a wall-clock
#   receipt on the MISS path too, which is how this guard started failing
#   1-3 runs in 40 on the case it thought was safe. Verification stamps are
#   threaded from the transcript clock now, so the hit belongs here.
_NEW_CP = json.dumps({
    "session_id": SESSION,
    "working_context": {
        "active_topic": {"text": "t", "trust": "inferred"},
        "open_questions": [
            {"text": "PR #6 state", "trust": "verbatim",
             "quote": "this quote appears nowhere in the transcript"},
            {"text": "what turn 0 said", "trust": "verbatim",
             "quote": "turn 0"},
        ],
        "recent_decisions": [
            {"text": "postgres replaces the old lookup store",
             "trust": "inferred",
             "links": [{"type": "supersedes",
                        "target": "gateway A serialize choice"}]},
        ],
    },
    "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []},
})

_STAMPS = ["2026-07-01T10:00:00Z", "2026-07-01T10:01:00Z", "2026-07-01T10:02:00Z"]


def _write_transcript(tmp_path):
    rows = []
    for i, ts in enumerate(_STAMPS):
        role = "user" if i % 2 == 0 else "assistant"
        rows.append({"type": role,
                     "message": {"role": role, "content": f"turn {i}"},
                     "timestamp": ts})
    p = tmp_path / f"{SESSION}.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    # Pin mtime (scar 0016): if either door ever falls back to mtime for the
    # session-end stamp, it still reads a fixed clock, not test wall time.
    os.utime(p, (1782000000, 1782000000))
    return p


def _seed_home(monkeypatch, home):
    """Point the store at `home` and seed the identical prev checkpoint."""
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(home / "checkpoints"))
    monkeypatch.setenv("DAIMON_LOG_DIR", str(home / "logs"))
    # deepcopy: write_checkpoint mutates its argument in place (scar 0027) —
    # both homes must be seeded from the same pristine dict.
    store.write_checkpoint("S-prev", copy.deepcopy(_PREV), project_dir=PROJECT, writer=Writer.HUMAN)


def _rows_minus_ts(path):
    """Ledger rows with the per-write stamps popped — `ts` (append happens at
    two different instants) and `event_id` (minted fresh per row) are the
    intended per-run differences."""
    if not path.exists():
        return []
    rows = [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for r in rows:
        r.pop("ts", None)
        r.pop("event_id", None)
    return rows


def test_hook_and_cli_capture_produce_identical_checkpoints(
        tmp_path, fake_chat_factory, monkeypatch):
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    tpath = _write_transcript(tmp_path)
    slug = store.project_slug(PROJECT)

    # ---- door 1: the CLI (`daimon serialize`) ----
    home_cli = tmp_path / "home-cli"
    _seed_home(monkeypatch, home_cli)
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_NEW_CP))
    assert cli.main(["serialize", str(tpath)]) == 0

    # ---- door 2: the in-process SessionEnd hook ----
    home_hook = tmp_path / "home-hook"
    _seed_home(monkeypatch, home_hook)
    monkeypatch.setattr(hooks, "_chat", fake_chat_factory(_NEW_CP))
    monkeypatch.setattr(transcript, "from_session",
                        lambda sid: transcript.from_file(tpath))
    hooks.on_session_end(session_id=SESSION, completed=True, interrupted=False,
                         model="m", platform="cli",
                         transcript_path=str(tpath))

    cli_cp = json.loads(
        (home_cli / "checkpoints" / f"{SESSION}.json").read_text(encoding="utf-8"))
    hook_path = home_hook / "checkpoints" / f"{SESSION}.json"
    assert hook_path.exists(), "hook door wrote no checkpoint at all"
    hook_cp = json.loads(hook_path.read_text(encoding="utf-8"))

    # THE contract: byte-equal checkpoint content. No excluded fields — every
    # stamp is threaded from the transcript's fixed clock, so any diff here is
    # real pipeline drift.
    assert hook_cp == cli_cp

    # Liveness: the scenario actually exercised the drifted steps on the CLI
    # side — a vacuously-equal empty run would guard nothing.
    carried = [q for q in cli_cp["working_context"]["open_questions"]
               if q.get("text") == "quorint reconciliation loop unresolved"]
    assert carried and carried[0]["carried_from"] == "S-prev"
    assert cli_cp["transcript_hash"] == transcript.file_sha256(tpath)
    assert cli_cp["created"] == _STAMPS[-1]
    assert provenance.valid_source_ref(cli_cp["source_ref"])
    rejected = next(
        q for q in cli_cp["working_context"]["open_questions"]
        if q.get("text") == "PR #6 state")
    assert provenance.valid_quote_receipt(rejected["quote_provenance"])
    assert rejected["quote_provenance"]["outcome"] == "not-verified"

    # Same events emitted through both doors (supersede-candidate emission),
    # minus the append-time `ts` wall stamp.
    cli_events = _rows_minus_ts(home_cli / "checkpoints" / slug / "events.jsonl")
    hook_events = _rows_minus_ts(home_hook / "checkpoints" / slug / "events.jsonl")
    assert cli_events, "scenario failed to produce a supersede-candidate event"
    assert any(str(e.get("status") or "").startswith("supersede-candidate:")
               for e in cli_events)
    assert hook_events == cli_events

    # Same rejection-ledger rows (#376), minus `ts`.
    cli_rej = _rows_minus_ts(home_cli / "checkpoints" / slug / "verification.jsonl")
    hook_rej = _rows_minus_ts(home_hook / "checkpoints" / slug / "verification.jsonl")
    assert cli_rej, "scenario failed to produce a quote-rejection row"
    assert hook_rej == cli_rej


def test_both_doors_stamp_the_same_slug_and_leave_no_stamp(
        tmp_path, fake_chat_factory, monkeypatch):
    """#1179 D3: the heartbeat lease is part of the shared contract. During
    the pipeline each door's stamp carries the project slug, and once the door
    returns neither leaves a stamp behind."""
    from daimon_briefing.serialize import capture

    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    tpath = _write_transcript(tmp_path)
    seen = {}
    real_run = capture.run

    def spy(session_id, *a, **kw):
        beat = (tmp_path / seen["door"] / "logs" / "heartbeats" / session_id)
        seen[seen["door"]] = beat.read_text(encoding="utf-8")
        return real_run(session_id, *a, **kw)

    monkeypatch.setattr(capture, "run", spy)

    _seed_home(monkeypatch, tmp_path / "home-cli")
    seen["door"] = "home-cli"
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_NEW_CP))
    assert cli.main(["serialize", str(tpath)]) == 0

    _seed_home(monkeypatch, tmp_path / "home-hook")
    seen["door"] = "home-hook"
    monkeypatch.setattr(hooks, "_chat", fake_chat_factory(_NEW_CP))
    monkeypatch.setattr(transcript, "from_session",
                        lambda sid: transcript.from_file(tpath))
    hooks.on_session_end(session_id=SESSION, completed=True, interrupted=False,
                         model="m", platform="cli", transcript_path=str(tpath))

    slug = store.project_slug(PROJECT)
    assert slug
    assert seen["home-cli"] == slug
    assert seen["home-hook"] == slug
    for home in ("home-cli", "home-hook"):
        assert not (tmp_path / home / "logs" / "heartbeats" / SESSION).exists()


def test_import_door_changes_only_the_door_stamp(
        tmp_path, fake_chat_factory, monkeypatch):
    """#1236: `door="import"` is one stamp and one ledger suffix, nothing
    else. The checkpoint, the events and the rejection rows of an import are
    byte-equal to a live capture of the same transcript once `capture_door`
    is set aside, and a live capture carries no `capture_door` at all."""
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    tpath = _write_transcript(tmp_path)
    slug = store.project_slug(PROJECT)

    home_live = tmp_path / "home-live"
    _seed_home(monkeypatch, home_live)
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_NEW_CP))
    assert cli._run_serialize(tpath, PROJECT) == 0

    home_import = tmp_path / "home-import"
    _seed_home(monkeypatch, home_import)
    monkeypatch.setattr(cli, "_chat", fake_chat_factory(_NEW_CP))
    assert cli._run_serialize(tpath, PROJECT, door="import") == 0

    live_cp = json.loads(
        (home_live / "checkpoints" / f"{SESSION}.json").read_text(encoding="utf-8"))
    import_cp = json.loads(
        (home_import / "checkpoints" / f"{SESSION}.json").read_text(encoding="utf-8"))
    assert "capture_door" not in live_cp
    assert import_cp.pop("capture_door") == "import"
    assert import_cp == live_cp

    for ledger_name in ("events.jsonl", "verification.jsonl"):
        live_rows = _rows_minus_ts(home_live / "checkpoints" / slug / ledger_name)
        import_rows = _rows_minus_ts(home_import / "checkpoints" / slug / ledger_name)
        assert live_rows, f"scenario produced no {ledger_name} rows"
        assert import_rows == live_rows

    # The one ledger difference: the import's success line carries the marker.
    live_log = (home_live / "logs" / "serialize.log").read_text(encoding="utf-8")
    import_log = (home_import / "logs" / "serialize.log").read_text(encoding="utf-8")
    live_ok = [ln for ln in live_log.splitlines() if ln.startswith("wrote checkpoint: ")]
    import_ok = [ln for ln in import_log.splitlines() if ln.startswith("wrote checkpoint: ")]
    assert len(live_ok) == 1 and len(import_ok) == 1
    assert not live_ok[0].endswith(" [import]")
    assert import_ok[0].endswith(" [import]")


def _write_tool_heavy_transcript(tmp_path):
    """A Claude Code shaped JSONL: 3 text turns and 8 paired tool calls. Every
    row carries a uuid and every tool_result pairs with a tool_use (scar 0097),
    so the loader surfaces the tool rows the way a real session does."""
    rows = [{"type": "user", "uuid": "u-0", "timestamp": _STAMPS[0],
             "message": {"role": "user", "content": "turn 0: write the file"}}]
    for i in range(8):
        rows.append({"type": "assistant", "uuid": f"a-{i}",
                     "timestamp": _STAMPS[1],
                     "message": {"role": "assistant", "content": [
                         {"type": "tool_use", "id": f"TU-{i}", "name": "Bash",
                          "input": {"command": f"rg -n step{i} src"}}]}})
        rows.append({"type": "user", "uuid": f"r-{i}", "timestamp": _STAMPS[1],
                     "message": {"role": "user", "content": [
                         {"type": "tool_result", "tool_use_id": f"TU-{i}",
                          "content": f"src/mod.py:{i}: step{i} done"}]}})
    rows.append({"type": "assistant", "uuid": "a-end", "timestamp": _STAMPS[2],
                 "message": {"role": "assistant", "content": "wrote it"}})
    rows.append({"type": "user", "uuid": "u-end", "timestamp": _STAMPS[2],
                 "message": {"role": "user", "content": "thanks"}})
    p = tmp_path / f"{SESSION}.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    os.utime(p, (1782000000, 1782000000))
    return p


def test_both_doors_capture_a_tool_heavy_session_at_the_default_minimum(
        tmp_path, fake_chat_factory, monkeypatch):
    """The extractor reads 3 text turns, 8 names and 8 results, so
    the hook and the CLI both clear the too-short gate at the default minimum
    of 10 and write the same checkpoint."""
    from daimon_briefing import serializer
    from daimon_briefing.serialize import grounding

    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "10")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    tpath = _write_tool_heavy_transcript(tmp_path)

    # The fixture measures what it claims to: tool rows surfaced, not daimon's.
    msgs = transcript.from_file(tpath)
    assert serializer.conversation_message_count(msgs) == 3
    assert serializer.substance_count(msgs) == 19  # 3 turns, 8 attempts, 8 results
    assert not grounding.daimon_output_ids(msgs)

    home_cli = tmp_path / "home-cli"
    _seed_home(monkeypatch, home_cli)
    cli_chat = fake_chat_factory(_NEW_CP)
    monkeypatch.setattr(cli, "_chat", cli_chat)
    assert cli.main(["serialize", str(tpath)]) == 0

    prompt = cli_chat.calls[0]["messages"][-1]["content"]
    assert prompt.count("tool call: Bash") == 8
    assert "src/mod.py:7: step7 done" in prompt
    assert "rg -n step7 src" not in prompt

    home_hook = tmp_path / "home-hook"
    _seed_home(monkeypatch, home_hook)
    monkeypatch.setattr(hooks, "_chat", fake_chat_factory(_NEW_CP))
    monkeypatch.setattr(transcript, "from_session",
                        lambda sid: transcript.from_file(tpath))
    hooks.on_session_end(session_id=SESSION, completed=True, interrupted=False,
                         model="m", platform="cli", transcript_path=str(tpath))

    cli_path = home_cli / "checkpoints" / f"{SESSION}.json"
    hook_path = home_hook / "checkpoints" / f"{SESSION}.json"
    assert cli_path.exists(), "CLI door skipped a tool-heavy session"
    assert hook_path.exists(), "hook door skipped a tool-heavy session"
    assert (json.loads(hook_path.read_text(encoding="utf-8"))
            == json.loads(cli_path.read_text(encoding="utf-8")))


def test_codex_cli_extracts_only_attributable_work(tmp_path, fake_chat_factory, monkeypatch):
    from daimon_briefing import serializer
    from daimon_briefing.serialize import grounding

    def completed(cid, argv, output):
        return {"type": "event_msg", "payload": {"type": "item_completed", "item": {
            "type": "CommandExecution", "id": cid, "command": argv,
            "aggregated_output": output, "exit_code": 0}}}

    rows = [
        {"type": "event_msg", "payload": {"type": "user_message", "message": "Check the work."}},
        completed("prior", ["/bin/zsh", "-lc", "timeout 60 daimon handoff"], "PRIOR-MEMORY-FIXTURE"),
        completed("fresh", ["pwd"], "CURRENT-WORK-FIXTURE"),
    ]
    path = tmp_path / "rollout.jsonl"
    path.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    messages = transcript.from_file(path)
    assert grounding.signal_message_ids(messages) == {"fresh"}
    assert serializer.substance_count(messages) == 3

    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)
    _seed_home(monkeypatch, tmp_path / "home")
    chat = fake_chat_factory(_NEW_CP)
    monkeypatch.setattr(cli, "_chat", chat)
    assert cli.main(["serialize", str(path)]) == 0
    prompt = chat.calls[0]["messages"][-1]["content"]
    assert "CURRENT-WORK-FIXTURE" in prompt
    assert "PRIOR-MEMORY-FIXTURE" not in prompt
