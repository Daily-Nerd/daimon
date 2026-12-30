"""Host hook callbacks for in-process capture. Both hooks are defensive: a
broken hook must NEVER break the user's session, so everything is wrapped —
failures log, leave a ledger entry in serialize.log, and give up.

# VERIFIED host plugin guide (hook callback signatures):
#   on_session_end(session_id, completed, interrupted, model, platform, **kwargs)
#   pre_llm_call(session_id, user_message, conversation_history, is_first_turn,
#                model, platform, **kwargs) -> {"context": str} | str | None
"""

import contextlib
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

from .. import (briefing, config, effects_commit, jsonl, ledger,
                recall, serializer, store, transcript, view)
from ..serialize import capture, harvest
from ..serialize import llm

log = logging.getLogger("daimon_briefing")

# Module-level seam so tests can inject a fake LLM client.
_chat = llm.chat


def _ledger_failure(session_id, exc, elapsed, transcript_path=None):
    """Append a failed capture to serialize.log — the ledger `daimon status`
    and `daimon heal` parse. log.exception alone reaches nothing the CLI reads,
    so a failed in-process capture used to be silent, uncounted, non-healable.

    Two lines, byte-shaped like the spawn + result pair every spawned-CLI
    capture leaves (cli._SPAWN_RE / cli._RESULT_ERR_RE round-trip), so the
    per-session ledger attributes the failure and heal classifies it under its
    NORMAL rules: transcript file on disk -> healable (one retry ever, #26);
    none -> counted but not auto-repairable.

    The error line names the session in a `(session: <id>)` group before the
    transcript group (D10.4), which keys the failure to the session whatever
    the transcript file is called, so a host path is kept whenever the file
    EXISTS (before, only when its stem was the session id, and the bare id
    stood in otherwise, which lost the transcript heal needs). With no
    existing path the transcript token is the session id as it always was,
    and the failure is counted but not healable. Best-effort: must never raise
    into the hook's own never-raise contract."""
    try:
        path = str(transcript_path or "").strip()
        if not path or not Path(path).is_file():
            path = session_id
        group = f" (session: {session_id})"
        try:
            project = config.resolve_project_root(config.project_dir())
        except Exception:
            project = None
        reason = (ledger.cause_prefix(getattr(exc, "cause", None))
                  + (" ".join(str(exc).split()) or type(exc).__name__))
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        log_dir = config.log_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        with (log_dir / "serialize.log").open("a", encoding="utf-8") as f:
            f.write(
                f"{stamp} session-end: spawned serialize for {session_id} "
                f"(reason: in-process capture, project: {project or '?'}) "
                f"(transcript: {path})\n"
            )
            f.write(f"error: {reason}{group} (transcript: {path}) "
                    f"after {max(0, int(elapsed))}s\n")
    except Exception:
        log.exception("daimon: could not ledger capture failure for session %s", session_id)


def _lease_slug():
    """The project slug the heartbeat lease stamps, or None when no root
    resolves (the stamp then keeps empty content, which the liveness read
    reports as `project_slug=None`). Never raises."""
    try:
        return store.bucket_of(config.resolve_project_root(config.project_dir()))
    except Exception:
        return None


def on_session_end(session_id, completed=None, interrupted=None, model=None, platform=None, **kwargs):
    """End-of-session: read transcript -> serialize -> validate -> store. Never raises.

    #1179 D3: the capture runs under a heartbeat lease, the same lease the CLI
    door holds, so a finished capture never reads as running for the rest of
    the hung ceiling. It outlives the `except` handlers below, so the failure
    lines `_ledger_failure` writes land while the stamp still exists, and it is
    released before `recall.warm()` so an index rebuild never extends liveness.

    DAIMON_TIMEOUT is the TOTAL budget for the serialize LLM work: the deadline is
    computed here at hook start and forwarded so retries cannot stack past it.
    Everything — including config access — lives inside the try; nothing may
    escape, and any failure lands in serialize.log so status/heal see it (#142).
    """
    start = time.monotonic()
    lease = contextlib.ExitStack()
    try:
        if config.is_disabled():
            # #1494: recorded like the CLI door's own kill-switch skip, so
            # `serializes` answers `skipped/disabled` and not `not-found`.
            ledger._append_serialize_log(ledger.skip_line(
                session_id, ledger.DISABLED_REASON, "disabled"))
            return
        lease.enter_context(ledger.heartbeat_lease(session_id, _lease_slug()))
        deadline = start + config.timeout_seconds()
        # Identical-bytes guard (#185), same helper cli._run_serialize uses: when
        # the host hands us a real transcript file (optional — this host reads
        # messages via transcript.from_session, not a file, so a path is not
        # always available) and its bytes are unchanged since the checkpoint
        # already on disk for this session, skip rather than burn an LLM call
        # reproducing a byte-identical checkpoint. No transcript_path -> can't
        # hash -> proceeds exactly as before #185 (fail-open).
        transcript_path = kwargs.get("transcript_path")
        transcript_sha = None
        if transcript_path:
            transcript_sha = transcript.file_sha256(transcript_path)
            if store.transcript_unchanged(session_id, transcript_sha):
                ledger._append_serialize_log(ledger.skip_line(
                    session_id, ledger.UNCHANGED_REASON, "unchanged"))
                log.info(
                    "daimon: skipped serialize for session %s: %s",
                    session_id, ledger.UNCHANGED_REASON,
                )
                return
        coverage = None
        account = None
        file_failed = False
        session_messages = transcript.from_session(session_id)
        if transcript_path:
            try:
                detailed = transcript.from_file_detailed(transcript_path)
            except (OSError, UnicodeError, ValueError):
                detailed = None
                file_failed = True
            if detailed is None:
                messages = session_messages
            else:
                file_messages = detailed["messages"]
                if session_messages and file_messages == session_messages:
                    messages = file_messages
                    coverage = detailed["coverage"]
                    account = detailed["account"]
                elif session_messages:
                    # The path can be an auxiliary host artifact while the
                    # host's authoritative transcript is SessionDB. Do not
                    # attach metadata from a different message snapshot.
                    messages = session_messages
                else:
                    messages = file_messages
                    coverage = detailed["coverage"]
                    account = detailed["account"]
                if messages is file_messages:
                    ledger._append_transcript_notes(
                        session_id, detailed["notes"])
        else:
            messages = session_messages
        if not messages and account is None and not file_failed:
            # #1292: no file account to speak for the read, so ask the session
            # store why it came back empty. Only an `empty` answer is a
            # statement about the session (a skip, `empty-transcript`); a
            # store that is unavailable or raised is a failed read.
            if transcript.from_session_detailed(session_id).status == "empty":
                account = transcript.RowAccount(0, 0, {}, {})
        # No gate of its own (#1292): whether this read is empty, unreadable or
        # too short is capture.run's one decision, the same for every door.
        root = config.resolve_project_root(config.project_dir())
        try:
            # THE shared pipeline (#432): serialize -> stamps -> carry+fold ->
            # bind_links -> supersede emission -> write -> rejection ledger —
            # the SAME function cli._run_serialize calls, so a checkpoint's
            # contents no longer depend on which door the session left through
            # (tests/test_capture_parity.py guards this). Inside it,
            # serialize_strict — NOT the never-raise serialize(): a swallowed
            # LLM/schema failure would exit through the old "skip" branch and
            # never reach the ledger — only a too-short session is a true skip.
            # No `escalate` here ever (#360): escalation is heal-only, so its
            # cost scales with failure, not usage. transcript_path/sha may be
            # None — this host reads messages via transcript.from_session, not
            # always a file — in which case the created stamp falls back to
            # the store's setdefault-now, exactly as before.
            out = capture.run(
                session_id, messages, project=root, chat=_chat,
                deadline=deadline, transcript_path=transcript_path,
                transcript_sha=transcript_sha, capture_host=platform,
                coverage=coverage, account=account,
            )
        except jsonl.Refused as exc:
            # D10.4: an admission refused before the model was called. Ledgered
            # as the same ordinary failed serialize the CLI door leaves, so
            # `status` counts it, the project's next briefing names it, and
            # `heal` retries it when the host handed us a transcript file that
            # still exists (supported only then; without one it is counted and
            # unrecoverable). Caught BEFORE the generic handler below, which
            # would write the same body without the session group.
            log.warning("daimon: admission refused for session %s: %s",
                        session_id, exc)
            _ledger_failure(session_id, exc, time.monotonic() - start,
                            transcript_path)
            return
        except serializer.UnreadableTranscript as exc:
            # #1292, scar 0045: rows that parse to no conversation are a read
            # failure. Ledgered as the ordinary failed serialize the CLI door
            # leaves, so `status` counts it and `heal` retries it when the
            # host handed us a transcript file that still exists.
            log.warning("daimon: unreadable transcript for session %s: %s",
                        session_id, exc)
            _ledger_failure(session_id, exc, time.monotonic() - start,
                            transcript_path)
            return
        except serializer.TooShortError as exc:
            # A genuine skip (too short, or an empty transcript) is RECORDED,
            # the way the CLI door records its own (#750): a bare return left
            # the session invisible to `daimon stats`.
            ledger._append_serialize_log(
                ledger.skip_line(session_id, str(exc), exc.code))
            log.info("daimon: no checkpoint produced for session %s (skip)", session_id)
            return
        if out is None:
            # #421: the write boundary refused (kill switch flipped since the
            # hook-start check). Nothing landed — a skip, never a lying success.
            log.info(
                "daimon: skipped checkpoint write for session %s: daimon "
                "disabled (DAIMON_DISABLE)",
                session_id,
            )
            return
        log.info(
            "daimon: wrote checkpoint for session %s (took %ds)",
            session_id,
            int(time.monotonic() - start),
        )
        lease.close()
        # #246: the write staled the recall index. This hook runs after the
        # session ends — the one place a full rebuild costs nobody anything —
        # so the NEXT session's first-prompt recall-inject finds it fresh
        # instead of paying the rebuild on the user's critical path. warm()
        # never raises (and the outer except would ledger a lie: the
        # checkpoint IS written by this point).
        recall.warm()
        if config.scar_harvest_enabled():
            try:
                harvest.run(messages, project_root=root, session_id=session_id)
            except Exception:
                log.exception("daimon: scar harvest failed (checkpoint unaffected)")
    except Exception as exc:  # a broken hook must not break the session
        log.exception("daimon: on_session_end failed for session %s (giving up)", session_id)
        _ledger_failure(session_id, exc, time.monotonic() - start,
                        kwargs.get("transcript_path"))
    finally:
        lease.close()


# The briefing names a refused checkout in its own text, so the readers it calls
# must not refuse it a second time.
@config.reports_refusal
def pre_llm_call(session_id=None, user_message=None, conversation_history=None,
                 is_first_turn=False, model=None, platform=None, **kwargs):
    """First turn of a new session: inject the 'while you were away' briefing.

    Returns {"context": briefing} to append to the user message, or None. Never raises.
    """
    # The effects this host records are the worldcheck bookkeeping (#1279,
    # only with DAIMON_WORLDCHECK on) and the `surfaced` stamps of the cards
    # the briefing printed whole (#1402); they commit through the same seam as
    # every other host so an effect added here later cannot be dropped.
    fx = effects_commit.Pending()
    try:
        if config.is_disabled():
            return None
        if not is_first_turn:
            return None
        project = config.resolve_project_root(config.project_dir())
        # #1223: a session with no project identity is denied, not given the
        # newest checkpoint of any project. Nothing to read, no rulings to
        # scope: no briefing.
        if isinstance(view.read_scope(project), view.Denied):
            return None
        # #784: read_latest's global pointer is the most recent checkpoint of ANY
        # project, so a project with no bucket of its own was injected with a
        # foreign briefing on its first session. `daimon brief` already suppresses
        # that body by default (#96); this path did not, and it is the path with no
        # human reader. Same gate, same env var, so the two surfaces state the same
        # world. Asking read_latest not to fall back (rather than detecting after
        # the fact that it did) also covers the torn own-pointer, which falls
        # through to the global pointer while the project's path still exists.
        # An UNKNOWN project never reaches this point (denied above, #1223).
        # The policy lives once, in briefing.injection_read_route, shared with
        # the recall-inject surface so the two cannot drift (#795).
        # #1132 PR 7a: one preparation for every briefing host. `prepare`
        # opens the checkpoint through the view (withheld values removed, an
        # unreadable trust ledger closing it), resolved loops dropped, and the
        # #268 witness count and stale marks stamped. Any raise from the view
        # lands in the handler below: nothing is injected rather than an
        # unfiltered briefing.
        # #1279: world evidence on the session's own project, as the CLI
        # brief does. `prepare` runs it only with DAIMON_WORLDCHECK on and
        # never on a global-fallback body.
        annotated = briefing.prepare(
            project, time.time(), route=briefing.injection_read_route(project),
            worldcheck_project=project, read=view.model_read(refusal_ok=True))
        if annotated.worldcheck is not None:
            fx.add(effects_commit.worldcheck_effects(
                project, project, annotated.worldcheck,
                annotated.ledger_rows, annotated.worldcheck_skips,
            annotated.worldcheck_probe))
        # #1402: one composer for every plain host: the baton, the version
        # note, the rulings, the decision count and the request panels, the
        # body (or the skeleton when there is none) and the withheld trailer.
        # #693: standing rulings exist before the first checkpoint does, a
        # day-one ratification must reach the very next session; they are
        # scoped to the RESOLVED project (never the raw process cwd), and
        # with the operator's global fallback on, the checkpoint may be
        # another project's while the rulings and the panels are still this
        # project's own. OWN_ELSE_GLOBAL may have served another project's
        # checkpoint (the body read does not say), so `daimon loops` is only
        # pointed at when the read was strictly this project's own. #1236:
        # the body renders here, so its import note leads the notes. The hook
        # returning is the delivery boundary: the cards it printed whole are
        # stamped in the `finally` below.
        composed = briefing.compose(
            annotated,
            loops_pointer=(briefing.injection_read_route(project)
                           is store.Route.OWN),
            llm=config.llm_briefing())
        fx.add(effects_commit.surfaced_effects(composed.printed))
        if not composed.text:
            return None
        return {"context": composed.text}
    except Exception:
        log.exception("daimon: pre_llm_call failed (no briefing injected)")
        return None
    finally:
        effects_commit.commit(fx.effects)
