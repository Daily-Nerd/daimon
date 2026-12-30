"""`daimon_briefing.api`: re-exports plus the briefing parser, pinned two ways
(#1132 PR 6a, PR 7b)."""

import ast
from pathlib import Path

from daimon_briefing import (api, briefing, checks_read, config, display, handoff, hostgit, inspector,
                             host_mode, ids, loops, loops_read, marks,
                             pending, peer_messages, peer_reports, recall_telemetry, requests, store, surfaces,
                             transcript, view)
from daimon_briefing.serialize import heal, heal_host, serialize_liveness

REEXPORTS = ("credential_fd_names", "lookup", "match", "why", "why_lines", "read_meta", "withheld_marker",
             "withheld_json", "queue", "listing", "inbox_listing", "inbox",
             "join", "admission_epoch", "peer_counts",
             "received_requests", "PeerRequestRef", "ReceivedRequestsError",
             "received_request_text", "ReceivedText", "ReceivedTextError",
             "ProjectRefused", "checkout_refusal",
             "event_grammar", "content_types", "EventGrammar", "is_event_id",
             "EVENT_ID_PATTERN", "REQUEST_ID_PATTERN", "is_request_id",
             "ledger_health", "project_slug", "receipt_state", "Writer",
             "masked", "EXCLUDED_ROWS", "Admitted", "admitted_messages",
             "serializes", "serialize_rows", "SerializeRow", "Serializes",
             "SERIALIZE_STATES", "LIVE_STATES", "HealPlan", "HealReport",
             "HealTarget", "HealSkip", "heal_plan", "heal_all",
             "RenderedBriefing", "render_briefing", "preview_briefing",
             "briefing_text",
             "BRIEFING_FORMAT", "declare_project", "HANDOFF_MAX_CHARS",
             "HANDOFF_MAX_BYTES", "HandoffTooLong", "HandoffUnprintable",
             "HandoffNotRecorded", "write_handoff", "open_loop",
             "LoopTextRefused", "LoopClosed", "LoopCapReached",
             "LoopNotRecorded", "LoopParentRefused", "LoopBlockerRefused",
             "block_loop", "loops", "LoopRow", "Blocker", "LoopsUnreadable", "ruling_checks",
             "RulingChecks", "RulingCheckRow", "RulingChecksUnreadable",
             "host_preset", "HostPreset", "HostPresetRefused", "HOST_PRESET_REASONS",
             "recall_by_session", "RecallBySession", "SessionRecall",
             "RecallBySessionError")
OWNED = ("Handoff", "PanelCard", "Panel", "DecisionCount", "PeerCount",
         "Withheld",
         "Drift", "DriftItem", "Briefing", "parse_briefing")
EXPECTED = REEXPORTS + OWNED


def test_all_is_exactly_the_declared_surface():
    assert tuple(api.__all__) == EXPECTED
    assert set(vars(api)) >= set(EXPECTED)


def test_every_name_is_the_source_object():
    assert api.credential_fd_names is config.credential_fd_names
    assert api.lookup is view.lookup
    assert api.match is view.match
    assert api.why is inspector.inspect_item
    assert api.why_lines is inspector.human_lines
    assert api.read_meta is store.read_meta
    assert api.withheld_marker is display.withheld_marker
    assert api.withheld_json is display.withheld_json
    assert api.queue is pending.queue
    assert api.listing is requests.listing
    assert api.inbox_listing is requests.inbox_listing
    assert api.inbox is requests.inbox
    assert api.join is requests.join
    assert api.admission_epoch is peer_messages.admission_epoch
    assert api.ruling_checks is checks_read.read
    assert api.RulingChecks is checks_read.RulingChecks
    assert api.RulingCheckRow is checks_read.RulingCheckRow
    assert api.RulingChecksUnreadable is checks_read.RulingChecksUnreadable
    assert api.recall_by_session is recall_telemetry.by_session
    assert api.RecallBySession is recall_telemetry.RecallBySession
    assert api.SessionRecall is recall_telemetry.SessionRecall
    assert api.RecallBySessionError is recall_telemetry.RecallBySessionError
    assert api.received_requests is peer_reports.received_requests
    assert api.PeerRequestRef is peer_reports.PeerRequestRef
    assert api.ReceivedRequestsError is peer_reports.ReceivedRequestsError
    assert api.received_request_text is peer_reports.received_request_text
    assert api.ReceivedText is peer_reports.ReceivedText
    assert api.ReceivedTextError is peer_reports.ReceivedTextError
    assert api.event_grammar is peer_messages.event_grammar
    assert api.host_preset is config.host_preset
    assert api.HostPreset is host_mode.HostPlan
    assert api.HostPresetRefused is host_mode.HostPresetRefused
    assert api.HOST_PRESET_REASONS is host_mode.HOST_PRESET_REASONS
    assert api.content_types is peer_messages.content_types
    assert api.EventGrammar is peer_messages.EventGrammar
    assert api.is_event_id is peer_messages.is_event_id
    assert api.EVENT_ID_PATTERN is ids.EVENT_ID_PATTERN
    assert api.REQUEST_ID_PATTERN is marks.REQUEST_ID_PATTERN
    assert api.is_request_id is requests.is_request_id
    assert api.ledger_health is view.ledger_health
    assert api.project_slug is store.location_slug
    assert api.receipt_state is view.receipt_state
    assert api.masked is view.masked
    assert api.Writer is surfaces.Writer
    assert api.EXCLUDED_ROWS is transcript.EXCLUDED_ROWS
    assert api.Admitted is transcript.Admitted
    assert api.admitted_messages is transcript.admitted_messages
    assert api.HANDOFF_MAX_CHARS == handoff.MAX_CHARS
    assert api.HANDOFF_MAX_BYTES == handoff.MAX_BYTES
    assert api.HandoffUnprintable is handoff.HandoffUnprintable
    assert api.HandoffTooLong is handoff.HandoffTooLong
    assert api.HandoffNotRecorded is handoff.HandoffNotRecorded
    assert api.write_handoff is handoff.write
    assert api.open_loop is loops.write
    assert api.LoopTextRefused is loops.LoopTextRefused
    assert api.LoopClosed is loops.LoopClosed
    assert api.LoopCapReached is loops.LoopCapReached
    assert api.LoopNotRecorded is loops.LoopNotRecorded
    assert api.LoopParentRefused is loops.LoopParentRefused
    assert api.LoopBlockerRefused is loops.LoopBlockerRefused
    assert api.block_loop is loops.block_write
    assert api.loops is loops_read.read
    assert api.LoopRow is loops_read.LoopRow
    assert api.serializes is serialize_liveness.serializes
    assert api.serialize_rows is serialize_liveness.serialize_rows
    assert api.SerializeRow is serialize_liveness.SerializeRow
    assert api.Serializes is serialize_liveness.Serializes
    assert api.SERIALIZE_STATES is serialize_liveness.SERIALIZE_STATES
    assert api.LIVE_STATES is serialize_liveness.LIVE_STATES
    assert api.HealPlan is heal.HealPlan
    assert api.HealReport is heal.HealReport
    assert api.HealTarget is heal.HealTarget
    assert api.HealSkip is heal.HealSkip
    assert api.heal_plan is heal_host.heal_plan
    assert api.heal_all is heal_host.heal_all
    assert api.RenderedBriefing is briefing.RenderedBriefing
    assert api.render_briefing is briefing.render_briefing
    assert api.briefing_text is briefing.briefing_text
    assert api.BRIEFING_FORMAT is marks.FORMAT_VERSION
    assert api.declare_project is hostgit.declare
    assert api.Writer.ADMISSION is surfaces.Writer.ADMISSION


def test_only_the_briefing_parser_is_defined_in_the_module():
    """Two-way: the only public definitions are the parser and its result
    (a read function defined here would be a second implementation, not a
    re-export). No other public name exists besides `__all__`."""
    tree = ast.parse(Path(api.__file__).read_text(encoding="utf-8"))
    defined = [n.name for n in tree.body
               if isinstance(n, (ast.FunctionDef, ast.ClassDef))
               and not n.name.startswith("_")]
    assert sorted(defined) == sorted(OWNED)
    public = {n for n in vars(api) if not n.startswith("_")}
    assert public - set(EXPECTED) <= {"dataclass", "field", "ITEM_MARKS",
                                      "RULING_MARK"}
    assert set(EXPECTED) <= public


def test_the_api_re_exports_no_writer_less_write_convenience():
    # Every write exit says who is writing (#1132 PR 10b); a re-export of one
    # without the `writer` keyword would be a way around the registry.
    import inspect

    from daimon_briefing import api
    for name in dir(api):
        obj = getattr(api, name)
        if callable(obj) and name in {"write_checkpoint", "append_event"}:
            assert "writer" in inspect.signature(obj).parameters, name
    assert not hasattr(api, "write_checkpoint")
    assert not hasattr(api, "append_event")
