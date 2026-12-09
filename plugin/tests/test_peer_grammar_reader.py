"""The public grammar reader (`event_grammar`, `content_types`) and the id
shapes (`EVENT_ID_PATTERN`, `is_event_id`) derive from the one grammar `parse`
applies. The parity test is the proof: a body built only from the names the
reader returns is accepted by `build`, and no required name can be dropped nor
an unlisted one added."""

import re
from types import MappingProxyType

import pytest

from daimon_briefing import api, clock, ids, marks, peer_messages, requests
from daimon_briefing.peer_messages import PeerMessageError

CLOSED_VALUES = {
    "v": 1, "org": "org-marker", "requester": "member-ana",
    "addressee": "member-luis", "request_id": "q-0123456789ab",
    "supersedes": "q-ba9876543210", "subject": "s-1", "revision": 1,
    "event_id": "a1b2c3d4e5f60718293a4b5c6d7e8f90",
    "kind_requested": "work", "blocking": False, "severity": "normal",
}

PAIRS = [(ct, ev) for ct, events in peer_messages.CONTENT_TYPES.items()
         for ev in events]


def _body(event, names):
    fields = {}
    for name in names:
        if name == "type":
            fields[name] = event
        elif name in peer_messages.PROSE_LIMITS:
            fields[name] = "some prose"
        else:
            fields[name] = CLOSED_VALUES[name]
    return fields


def _required(grammar):
    return grammar.closed + grammar.prose


@pytest.mark.parametrize("content_type,event", PAIRS)
def test_reader_names_build_a_body_parse_accepts(content_type, event):
    grammar = peer_messages.event_grammar(content_type, event)
    peer_messages.build(content_type, _body(event, _required(grammar)))
    everything = (_required(grammar) + grammar.closed_optional
                  + grammar.prose_optional)
    peer_messages.build(content_type, _body(event, everything))


@pytest.mark.parametrize("content_type,event", PAIRS)
def test_dropping_a_required_name_is_refused(content_type, event):
    grammar = peer_messages.event_grammar(content_type, event)
    for dropped in _required(grammar):
        names = tuple(n for n in _required(grammar) if n != dropped)
        with pytest.raises(PeerMessageError):
            peer_messages.build(content_type, _body(event, names))


@pytest.mark.parametrize("content_type,event", PAIRS)
def test_a_name_outside_the_grammar_is_refused(content_type, event):
    grammar = peer_messages.event_grammar(content_type, event)
    fields = _body(event, _required(grammar))
    fields["not_in_grammar"] = "x"
    with pytest.raises(PeerMessageError):
        peer_messages.build(content_type, fields)


def test_grammar_carries_the_limits_of_its_own_prose_only():
    grammar = peer_messages.event_grammar("daimon.request/1", "opened")
    prose = set(grammar.prose) | set(grammar.prose_optional)
    assert set(grammar.prose_limits) == prose
    assert all(grammar.prose_limits[n] == peer_messages.PROSE_LIMITS[n]
               for n in prose)
    assert grammar.max_body_bytes == peer_messages.MAX_DAIMON_BODY_BYTES
    with pytest.raises(TypeError):
        grammar.prose_limits["ask"] = 1  # type: ignore[index]


def test_grammar_field_names_are_the_contract():
    assert peer_messages.EventGrammar._fields == (
        "content_type", "event", "closed", "closed_optional", "prose",
        "prose_optional", "prose_limits", "max_body_bytes")
    grammar = peer_messages.event_grammar("daimon.done/1", "done")
    assert (grammar.content_type, grammar.event) == ("daimon.done/1", "done")


def test_unknown_content_type_is_refused_with_the_parse_reason():
    with pytest.raises(PeerMessageError) as caught:
        peer_messages.event_grammar("daimon.nope/1", "opened")
    assert caught.value.reason == "unknown_content_type"
    with pytest.raises(PeerMessageError) as non_str:
        peer_messages.event_grammar(None, "opened")  # type: ignore[arg-type]
    assert non_str.value.reason == "unknown_content_type"


def test_event_of_another_content_type_is_refused_with_the_parse_reason():
    with pytest.raises(PeerMessageError) as caught:
        peer_messages.event_grammar("daimon.done/1", "opened")
    assert caught.value.reason == "unsupported_body"
    with pytest.raises(PeerMessageError) as bogus:
        peer_messages.event_grammar("daimon.request/1", "bogus")
    assert bogus.value.reason == "unsupported_body"
    with pytest.raises(PeerMessageError) as non_str:
        peer_messages.event_grammar("daimon.request/1", None)  # type: ignore[arg-type]
    assert non_str.value.reason == "unsupported_body"


def test_content_types_is_a_read_only_view_of_the_table():
    view = peer_messages.content_types()
    assert dict(view) == dict(peer_messages.CONTENT_TYPES)
    assert isinstance(view, type(MappingProxyType({})))
    with pytest.raises(TypeError):
        view["x"] = ()  # type: ignore[index]


def test_is_event_id_accepts_32_lowercase_hex_only():
    assert peer_messages.is_event_id("a1b2c3d4e5f60718293a4b5c6d7e8f90")
    assert peer_messages.is_event_id("0" * 32)
    for bad in ("0" * 31, "0" * 33, "A" * 32, "g" * 32, "", None, 7,
                b"0" * 32, ("0" * 32,), "0" * 32 + "\n"):
        assert not peer_messages.is_event_id(bad), bad


def test_event_id_pattern_has_one_owner():
    assert ids.EVENT_ID_PATTERN == r"[0-9a-f]{32}"
    assert peer_messages._EVENT_ID.pattern == ids.EVENT_ID_PATTERN
    assert re.fullmatch(ids.EVENT_ID_PATTERN, "f" * 32)


def test_marks_stays_the_briefing_format_and_holds_no_event_id_shape():
    assert not hasattr(marks, "EVENT_ID_PATTERN")


def test_every_id_the_clock_mints_matches_the_pattern():
    from daimon_briefing import testing
    assert peer_messages.is_event_id(clock.new_id())
    step = testing.StepClock(1_700_000_000 * 10**9)
    with clock.use(step):
        assert all(peer_messages.is_event_id(clock.new_id()) for _ in range(5))


def test_the_published_ledger_event_shape_is_the_same_constant():
    from daimon_briefing import policy
    assert policy._PUBLISHER_EVENT_RE.pattern == ids.EVENT_ID_PATTERN


def test_api_exports_the_new_names_as_the_module_objects():
    expected = {
        "event_grammar": peer_messages.event_grammar,
        "content_types": peer_messages.content_types,
        "EventGrammar": peer_messages.EventGrammar,
        "is_event_id": peer_messages.is_event_id,
        "EVENT_ID_PATTERN": ids.EVENT_ID_PATTERN,
        "REQUEST_ID_PATTERN": marks.REQUEST_ID_PATTERN,
        "is_request_id": requests.is_request_id,
    }
    for name, obj in expected.items():
        assert name in api.__all__, name
        assert getattr(api, name) is obj, name


def test_admission_epoch_is_untouched():
    assert peer_messages.ADMISSION_EPOCH == "peer-admission-4"


def test_subject_is_optional_on_opened_and_revised_only():
    for event in ("opened", "revised"):
        grammar = peer_messages.event_grammar("daimon.request/1", event)
        assert "subject" in grammar.closed_optional
        assert "subject" not in grammar.closed
    for event in ("withdrawn", "severity_set"):
        grammar = peer_messages.event_grammar("daimon.request/1", event)
        assert "subject" not in grammar.closed + grammar.closed_optional
