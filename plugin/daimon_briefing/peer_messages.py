"""The grammar of a message another person sent, and the one decision that
says whether this machine can take custody of it (#1350).

A transport carries requests, answers and replies between people's machines
and deletes its own copy once this machine acknowledges a message. An
acknowledgement is therefore a transfer of custody: if it follows a message
whose stored row cannot reproduce it, the content is gone for good while the
sender was told it arrived. "Store something" and "take custody" must be two
decisions, so this module owns both and keeps them apart:

    admit(content_type, body, local_forgotten, reported=...) -> Custody | Hold | Reject

Only `Custody` can lead to an acknowledgement, and that is a fact about the
types, not a rule each caller remembers: `Custody` alone carries a `row` (what
a writer would store), while `Hold` and `Reject` carry no bytes and no row at
all. A caller that holds a `Hold` has nothing it could append or acknowledge.

* `Custody`: the row by itself lets every reader reproduce the message in
  full (`bytes`), or the local person ordered the content deleted
  (`forgotten`: every closed field is kept, no prose is).
* `Hold`: this version cannot take these bytes in custody now. The transport
  keeps the message and offers it again when `ADMISSION_EPOCH` changes.
* `Reject`: these bytes can never be admitted.

The module is pure: it reads no store, no environment and no reading of the
date, and no file but the packaged handsal registry (through `authority`, once,
for the act size bound). `local_forgotten` (the content keys the local
person forgot, `store.all_forgotten_content_keys()`; never the view's set,
which adds teammates' published tombstones) is handed in. The only sibling
modules it imports are the ones that own what it must not copy: `requests`
(which event belongs to which party, the severity and kind tables, the
request id shape and the prose limits), `authority` (the pinned handsal
constants), `redact` and `normalize`.

Grammar of a `daimon.*` body: the canonical JSON of a closed object
(`json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)` over
strings, small integers and booleans). `parse` decodes, re-encodes and
requires byte equality, so a body has exactly one valid encoding. Closed
fields carry no prose and a fixed shape. Prose fields (`PROSE_LIMITS`) are the
only ones redaction and forget look at. The wire body of `revised` carries the
full request, unlike the local `revised` row (only the keys that changed): a
received message must stand on its own.
"""

from __future__ import annotations

import base64
import binascii
import functools
import hashlib
import json
import re
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Collection, Mapping, NamedTuple, Union

from . import authority, ids, normalize, redact, requests

# One constant, returned with every decision. A transport offers held
# messages again when it changes. Change it whenever one of these changes:
#   * the schema version or any grammar below (a version, a field, a limit),
#   * the redaction set (`redact._PATTERNS`), because a body held as a secret
#     may stop matching, or a clean one start to,
#   * the availability of signed-act verification, because a held act can
#     then be verified on arrival,
#   * the identity rules (`IDENTITY_BINDINGS`), because a body the old rules
#     took in custody may now be rejected.
# The byte vectors pin it: `tests/fixtures/peer_messages_vectors.json`.
ADMISSION_EPOCH = "peer-admission-4"

# The size bound of each grammar, from the owner of that grammar. A transport
# may have its own bound on a message; `admit` enforces none, that belongs to
# the transport.
#
# `daimon.*` bodies are daimon's format: its cap sits next to `PROSE_LIMITS`.
MAX_DAIMON_BODY_BYTES = 16384


def _compact_jws_bytes(header: int, payload: int, signature: int) -> int:
    """Length of a compact JWS whose parts have these byte lengths: three
    unpadded base64url segments (4 * ceil(n / 3) characters each, written as
    ceil(4n / 3), the same for unpadded input) and two dots."""
    return sum(-(-n * 4 // 3) for n in (header, payload, signature)) + 2


# A `signed.act` is handsal's format, so its bound is derived, never chosen
# here: the payload is handsal's `MAX_PAYLOAD` (the vendored registry, pinned
# by `authority.HANDSAL_PIN`), the header is fixed at
# `{"alg":"ES256","kid":"<43 chars>"}` = 67 bytes (spec/profile.md ACT-02)
# and the signature is 64 bytes (ACT-03). 22024 with the pinned registry.
#
# It is a function, not a module constant: reading it checks the registry
# against its pin, and that check must fire on the operations that need the
# bound (admitting a signed act, bounding an act on stdin) and on nothing
# else. A constant here ran the check at import, so a bad registry broke
# every module that imports this one, the briefing and every hook host
# among them, for a bound the briefing never uses.
@functools.lru_cache(maxsize=1)
def max_act_bytes() -> int:
    """The largest compact JWS a signed act may be. Raises RuntimeError when
    the vendored registry does not match its pin."""
    return _compact_jws_bytes(67, authority.handsal_max_payload(), 64)


_MAX_INT = 1_000_000

def admission_epoch() -> str:
    """The current `ADMISSION_EPOCH`, for a transport that keeps held messages
    and offers them again when it changes. Read-only: the one writer is this
    module's constant (and the vectors file that pins it)."""
    return ADMISSION_EPOCH


# Which events each content type may carry. The party each event belongs to
# is `requests.EVENT_ROLE`, the single table; this module keeps no copy of it
# and a test fails when a type here is not one of its keys.
CONTENT_TYPES: Mapping[str, tuple[str, ...]] = MappingProxyType({
    "daimon.request/1": ("opened", "revised", "withdrawn", "severity_set"),
    "daimon.answer/1": ("accepted", "rejected", "needs_info"),
    "daimon.reply/1": ("replied",),
    "daimon.done/1": ("done",),
})
# A signed act is opaque here: a well-formed compact JWS is held until the
# verification step exists, and when it does only this row of the grammar
# changes.
SIGNED_ACT = "signed.act"

# The prose fields and their limits, read from the module that owns them.
PROSE_LIMITS: Mapping[str, int] = MappingProxyType({
    "title": requests.TITLE_CHARS,
    "ask": requests.MAX_TEXT_CHARS,
    "why": requests.MAX_TEXT_CHARS,
    "evidence": requests.MAX_TEXT_CHARS,
    "severity_reason": requests.SEVERITY_REASON_CHARS,
    "note": requests.MAX_TEXT_CHARS,
})

CUSTODY_OUTCOMES = ("bytes", "forgotten")
HOLD_REASONS = ("unknown_content_type", "unsupported_body", "secret_pattern",
                "awaits_verification")
REJECT_REASONS = ("malformed_input", "oversize", "malformed_body",
                  "malformed_act", "org_mismatch", "sender_mismatch",
                  "recipient_mismatch")


class PeerMessageError(ValueError):
    """The bytes are not a message of this grammar. `reason` is one of
    `HOLD_REASONS` or `REJECT_REASONS`."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Grammar(NamedTuple):
    closed: tuple[str, ...]
    closed_optional: tuple[str, ...]
    prose: tuple[str, ...]
    prose_optional: tuple[str, ...]


_BASE = ("v", "type", "org", "request_id", "revision", "requester", "event_id")
_FULL_REQUEST = Grammar(
    _BASE + ("addressee", "kind_requested", "blocking", "severity"),
    ("supersedes", "subject"), ("ask", "why"), ("title", "severity_reason"))
_NOTE = Grammar(_BASE, (), (), ("note",))
_GRAMMARS: Mapping[str, Grammar] = MappingProxyType({
    "opened": _FULL_REQUEST,
    "revised": _FULL_REQUEST,
    "withdrawn": _NOTE,
    "severity_set": Grammar(_BASE + ("severity",), (), (),
                            ("severity_reason",)),
    "accepted": _NOTE,
    "rejected": _NOTE,
    "needs_info": _NOTE,
    "replied": Grammar(_BASE, (), ("note",), ("evidence",)),
    "done": Grammar(_BASE, (), ("evidence",), ()),
})

_TOKEN = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_EVENT_ID = re.compile(ids.EVENT_ID_PATTERN)
_B64URL = re.compile(r"[A-Za-z0-9_-]+")


def _is_int(value) -> bool:
    return type(value) is int and 0 <= value <= _MAX_INT


def is_token(value) -> bool:
    """Whether `value` is one identifier of the shape the closed fields use
    (an org, a member id, a key id, an envelope id): a short string of
    letters, digits and `._:-`. The transport's identities are held to the
    same shape, so a row never stores a value the grammar would refuse."""
    return isinstance(value, str) and _TOKEN.fullmatch(value) is not None


def is_event_id(value) -> bool:
    """Whether `value` is the shape of a message's `event_id`: 32 lowercase
    hex, `ids.EVENT_ID_PATTERN`. Shape only; it says nothing about whether
    the id was ever minted or seen."""
    return _is_str(value, _EVENT_ID)


def _is_str(value, pattern: re.Pattern) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


_CLOSED_SHAPE = {
    "v": lambda x: _is_int(x) and x == 1,
    "type": lambda x: isinstance(x, str),
    "org": lambda x: _is_str(x, _TOKEN),
    "requester": lambda x: _is_str(x, _TOKEN),
    "addressee": lambda x: _is_str(x, _TOKEN),
    "request_id": requests.is_request_id,
    "supersedes": requests.is_request_id,
    "subject": is_token,
    "revision": _is_int,
    "event_id": lambda x: _is_str(x, _EVENT_ID),
    "kind_requested": lambda x: isinstance(x, str) and x in requests.KINDS,
    "blocking": lambda x: type(x) is bool,
    "severity": lambda x: isinstance(x, str) and x in requests.SEVERITIES,
}


class Reported(NamedTuple):
    """The identities the transport reports for one envelope. Reported, not
    proven: `admit` only requires that the body does not contradict them.
    `sender_person` is None when the transport has none."""
    org: str
    sender_person: str | None
    recipient_person: str


class IdentityBinding(NamedTuple):
    """Which closed body field the reported sender must equal (`sender`, None
    when the body does not name the sender) and which fields the reported
    recipient may equal (`recipients`, empty when the body does not name
    them)."""
    sender: str | None
    recipients: tuple[str, ...]


# Person ids are one namespace: `--sender-person`/`--recipient-person` are
# member ids, the same ids as the body's `requester` and `addressee`
# (`peer_reports._check` compares them directly). Only what the bytes
# themselves name can be checked here. An event sent by the addressee
# (accepted, rejected, needs_info, replied, done) names only the requester:
# who the addressee is lives in the opening, a ledger fact, so
# `peer_reports._check` judges those against it when the report is read. The org is in
# every body and is checked for all of them. A request's recipient may be
# either party (the requester's other machine is one), as in `_check`.
_SENDER_SIDE = IdentityBinding("requester", ())
_FROM_ADDRESSEE = IdentityBinding(None, ())
_OPENING = IdentityBinding("requester", ("requester", "addressee"))
IDENTITY_BINDINGS: Mapping[str, IdentityBinding] = MappingProxyType({
    "opened": _OPENING, "revised": _OPENING,
    "withdrawn": _SENDER_SIDE, "severity_set": _SENDER_SIDE,
    "accepted": _FROM_ADDRESSEE, "rejected": _FROM_ADDRESSEE,
    "needs_info": _FROM_ADDRESSEE, "replied": _FROM_ADDRESSEE,
    "done": _FROM_ADDRESSEE,
})


def _identity_conflict(message: "Message", reported: Reported,
                       epoch: str) -> "Reject | None":
    """The invariant: every closed identity field of a `daimon.*` body agrees
    with the identity the transport reports for it. The one place it is
    enforced; a mismatch is final (`reject`), the bytes can never fit this
    envelope."""
    closed = message.closed
    if closed["org"] != reported.org:
        return Reject("org_mismatch", epoch,
                      f"the body is for org {closed['org']} but the "
                      f"envelope came in org {reported.org}")
    binding = IDENTITY_BINDINGS[message.type]
    if (binding.sender is not None and reported.sender_person is not None
            and closed[binding.sender] != reported.sender_person):
        return Reject("sender_mismatch", epoch,
                      f"the body is from {closed[binding.sender]} but the "
                      f"transport reports {reported.sender_person}")
    if binding.recipients:
        named = {str(closed[name]) for name in binding.recipients}
        if reported.recipient_person not in named:
            return Reject("recipient_mismatch", epoch,
                          f"the body is for {' or '.join(sorted(named))} but "
                          f"the transport delivered it to "
                          f"{reported.recipient_person}")
    return None


@dataclass(frozen=True)
class Message:
    """A parsed `daimon.*` body: closed fields and prose fields apart."""
    content_type: str
    type: str
    closed: Mapping[str, object]
    prose: Mapping[str, str]


@dataclass(frozen=True)
class Custody:
    """The only outcome that can lead to an acknowledgement. `row` is what a
    writer stores: with `bytes` it holds the whole body, with `forgotten` only
    the closed fields."""
    row: Mapping[str, object]
    epoch: str

    @property
    def outcome(self) -> str:
        return str(self.row["outcome"])


@dataclass(frozen=True)
class Hold:
    """No bytes are kept. `closed_fields` and `fields` (the names of the prose
    fields that matched a redaction rule, never their text) let a human see
    that the message exists."""
    reason: str
    epoch: str
    body_sha256: str
    closed_fields: Mapping[str, object] = field(
        default_factory=lambda: MappingProxyType({}))
    fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class Reject:
    """`detail` is a plain sentence for a person when the reason alone does
    not say enough (the two values that disagree); it never holds prose."""
    reason: str
    epoch: str
    detail: str = ""


Decision = Union[Custody, Hold, Reject]


def _encode(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def _require_bytes(body, limit: int) -> None:
    if not isinstance(body, bytes):
        raise PeerMessageError("malformed_input")
    if len(body) > limit:
        raise PeerMessageError("oversize")


def _refuse_constant(name: str):
    raise ValueError(f"not JSON: {name}")


def parse(content_type: str, body: bytes) -> Message:
    """Decode a `daimon.*` body, or raise `PeerMessageError` with the reason.

    Bytes that are not a JSON object at all can never be admitted
    (`malformed_body`). A JSON object that fails the grammar (an unknown
    version, a missing or extra field, a bad shape, an over-long prose field,
    a non-canonical encoding) is one a later version may take
    (`unsupported_body`)."""
    events = (CONTENT_TYPES.get(content_type)
              if isinstance(content_type, str) else None)
    if events is None:
        raise PeerMessageError("unknown_content_type")
    _require_bytes(body, MAX_DAIMON_BODY_BYTES)
    try:
        obj = json.loads(body.decode("utf-8"), parse_constant=_refuse_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise PeerMessageError("malformed_body") from None
    try:
        canonical = _encode(obj)
    except UnicodeEncodeError:
        canonical = b""
    if not isinstance(obj, dict) or canonical != body:
        raise PeerMessageError("unsupported_body")
    kind = obj.get("type")
    grammar = (_GRAMMARS.get(kind)
               if isinstance(kind, str) and kind in events else None)
    if grammar is None or not isinstance(kind, str):
        raise PeerMessageError("unsupported_body")
    names = set(obj)
    required = set(grammar.closed) | set(grammar.prose)
    allowed = (required | set(grammar.closed_optional)
               | set(grammar.prose_optional))
    if not required <= names or not names <= allowed:
        raise PeerMessageError("unsupported_body")
    closed: dict[str, object] = {}
    prose: dict[str, str] = {}
    for name, value in obj.items():
        if name in PROSE_LIMITS:
            if (not isinstance(value, str) or not value
                    or len(value) > PROSE_LIMITS[name]):
                raise PeerMessageError("unsupported_body")
            prose[name] = value
        elif _CLOSED_SHAPE[name](value):
            closed[name] = value
        else:
            raise PeerMessageError("unsupported_body")
    return Message(content_type, kind, MappingProxyType(closed),
                   MappingProxyType(prose))


def _strings(value, name: str):
    """Every non-blank string inside `value`, with the field name it sits
    under (nested ones keep the name of the top-level field)."""
    if isinstance(value, str):
        if value.strip():
            yield name, value
    elif isinstance(value, Mapping):
        for inner in value.values():
            yield from _strings(inner, name)
    elif isinstance(value, (list, tuple)):
        for inner in value:
            yield from _strings(inner, name)


def split(content_type: str, body: bytes) -> tuple[dict, dict]:
    """`(closed, prose)` of a body this machine already holds, for a reader
    that must find a value in it (forget, repair) and may be running a
    version whose grammar is stricter than the one that admitted it.

    A body that still parses is split by the grammar. One that no longer
    parses is split tolerantly and conservatively: a field that passes its
    closed shape is closed, and EVERY other string anywhere in the body is
    prose, so a field a later grammar made prose is still searched. A body
    that is not JSON is one prose field, `body`. Keeps no state and reads no
    store."""
    try:
        message = parse(content_type, body)
        return dict(message.closed), dict(message.prose)
    except PeerMessageError:
        pass
    text = body.decode("utf-8", errors="replace")
    try:
        obj = json.loads(text)
    except (ValueError, RecursionError):
        obj = text
    if not isinstance(obj, dict):
        return {}, dict(_strings(obj, "body"))
    closed: dict = {}
    prose: dict = {}
    for name, value in obj.items():
        shape = _CLOSED_SHAPE.get(name)
        if shape is not None and shape(value):
            closed[name] = value
        else:
            for _name, text_value in _strings(value, name):
                prose[name] = (prose[name] + "\n" if name in prose
                               else "") + text_value
    return closed, prose


class EventGrammar(NamedTuple):
    """What `parse` accepts for one event of one content type, by name. A body
    is valid when it carries every name in `closed` and `prose` (`type` is
    the event itself), may carry the optional ones, and carries no other.
    `prose_limits` maps each prose name of this grammar to its character
    limit; `max_body_bytes` is the cap on the encoded body."""
    content_type: str
    event: str
    closed: tuple[str, ...]
    closed_optional: tuple[str, ...]
    prose: tuple[str, ...]
    prose_optional: tuple[str, ...]
    prose_limits: Mapping[str, int]
    max_body_bytes: int


def content_types() -> Mapping[str, tuple[str, ...]]:
    """Each content type `parse` knows, with the events it may carry. A
    read-only view of `CONTENT_TYPES`."""
    return CONTENT_TYPES


def event_grammar(content_type: str, event: str) -> EventGrammar:
    """The grammar of `event` under `content_type`, read from the same tables
    `parse` applies, on every call. Raises `PeerMessageError` with the reason
    `parse` gives: `unknown_content_type` for a type it does not know,
    `unsupported_body` for an event that type does not carry."""
    events = (CONTENT_TYPES.get(content_type)
              if isinstance(content_type, str) else None)
    if events is None:
        raise PeerMessageError("unknown_content_type")
    grammar = (_GRAMMARS.get(event)
               if isinstance(event, str) and event in events else None)
    if grammar is None:
        raise PeerMessageError("unsupported_body")
    limits = {name: PROSE_LIMITS[name]
              for name in grammar.prose + grammar.prose_optional}
    return EventGrammar(content_type, event, grammar.closed,
                        grammar.closed_optional, grammar.prose,
                        grammar.prose_optional, MappingProxyType(limits),
                        MAX_DAIMON_BODY_BYTES)


def build(content_type: str, fields: Mapping[str, object]) -> bytes:
    """The one valid encoding of `fields`, checked by the same grammar `parse`
    applies. Raises `PeerMessageError` when `fields` is not a valid message."""
    body = _encode(dict(fields))
    parse(content_type, body)
    return body


def _segment(text: str) -> bytes:
    """One canonical unpadded base64url segment, or ValueError."""
    if not _B64URL.fullmatch(text):
        raise ValueError("not base64url")
    try:
        raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError):
        raise ValueError("not base64url") from None
    if base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii") != text:
        raise ValueError("non-canonical base64url")
    return raw


def _parse_act(body: bytes) -> Mapping[str, object]:
    """The closed facts of a compact JWS (three canonical base64url segments,
    the header a JSON object, the payload one JSON value of any root kind as
    handsal's ACT-04 allows), or `PeerMessageError(malformed_act)`. Only the
    key id is read; the payload is neither kept nor looked at."""
    try:
        head, payload, signature = body.decode("ascii").split(".")
        header = json.loads(_segment(head).decode("utf-8"),
                            parse_constant=_refuse_constant)
        json.loads(_segment(payload).decode("utf-8"),
                   parse_constant=_refuse_constant)
        if not isinstance(header, dict) or not _segment(signature):
            raise ValueError("not a compact JWS")
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise PeerMessageError("malformed_act") from None
    kid = header.get("kid")
    return MappingProxyType({"kid": kid} if _is_str(kid, _TOKEN) else {})


def admit(content_type: str, body: bytes,
          local_forgotten: Collection[str], *,
          reported: Reported) -> Decision:
    """Decide whether this machine can take custody of `body`.

    `reported` is the transport's identities for the envelope, required: a
    daimon body that contradicts them is rejected before custody. A signed
    act is opaque until verified, so it is never cross-checked.

    `local_forgotten` is the set of content keys (`normalize.content_key`) the
    local person forgot. It is the only forget state consulted."""
    epoch = ADMISSION_EPOCH
    try:
        if not isinstance(content_type, str):
            raise PeerMessageError("malformed_input")
        _require_bytes(body, max_act_bytes() if content_type == SIGNED_ACT
                       else MAX_DAIMON_BODY_BYTES)
    except PeerMessageError as err:
        return Reject(err.reason, epoch)
    digest = hashlib.sha256(body).hexdigest()
    if content_type == SIGNED_ACT:
        try:
            closed = _parse_act(body)
        except PeerMessageError as err:
            return Reject(err.reason, epoch)
        return Hold("awaits_verification", epoch, digest, closed)
    try:
        message = parse(content_type, body)
    except PeerMessageError as err:
        if err.reason in REJECT_REASONS:
            return Reject(err.reason, epoch)
        return Hold(err.reason, epoch, digest)
    conflict = _identity_conflict(message, reported, epoch)
    if conflict is not None:
        return conflict
    # The record is deleted as a whole, as `requests.forget_content_key`
    # deletes one: a forgotten value anywhere in it forgets all its prose.
    if any(normalize.is_forgotten(text, local_forgotten)
           for text in message.prose.values()):
        return Custody(MappingProxyType({
            "outcome": "forgotten", "content_type": content_type,
            "body_sha256": digest, "closed": message.closed}), epoch)
    # Redaction looks at prose and only prose; a closed field is never
    # scanned and never written through it.
    secret = tuple(name for name in sorted(message.prose)
                   if redact.redact_text(message.prose[name])[1])
    if secret:
        return Hold("secret_pattern", epoch, digest, message.closed, secret)
    return Custody(MappingProxyType({
        "outcome": "bytes", "content_type": content_type,
        "body_sha256": digest,
        "body_b64": base64.b64encode(body).decode("ascii")}), epoch)
