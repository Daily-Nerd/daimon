"""`daimon transport ingest`: hand one message from another person to this
machine (D1, #1350).

The one machine verb of the transport. A client that pulled a message from the
relay and opened it runs this on the host, outside any sandbox, once per
message: the identities are flags, the body is the bytes on stdin, and the
answer is one JSON line on stdout (`transport_ledger.Result.to_dict`). Exit 0
is an `ack` (this machine took custody and the client may delete its copy);
exit 1 is a refusal, whose `class` says what the client does with the
envelope: `retry` keeps it and offers it again, `hold` keeps it until the
`admission_epoch` changes, `reject` may be dropped. Any other outcome (exit 2,
a crash, output that is not one JSON line) is no custody, and the client keeps
the envelope.

It reads no project, resolves no bucket and writes nothing but the peers
ledger. It prints no byte of the body.
"""
from __future__ import annotations

import json
import sys

import daimon_briefing.cli as _cli

from .. import peer_messages, transport_ledger


@_cli.guarded(writes=True)
def _cmd_transport_ingest(args) -> int:
    # One byte over the largest body this content type's grammar accepts: a
    # longer body is read no further and `admit` calls it oversize. Only a
    # signed act asks for the act bound, and so only it needs the registry: a
    # registry that fails its pin raises here, exit 2, no answer line, no
    # custody, and a daimon message is unaffected.
    limit = (peer_messages.max_act_bytes()
             if args.content_type == peer_messages.SIGNED_ACT
             else peer_messages.MAX_DAIMON_BODY_BYTES)
    body = sys.stdin.buffer.read(limit + 1)
    result = transport_ledger.ingest(
        envelope_id=args.envelope_id, org=args.org,
        sender_kid=args.sender_kid, sender_person=args.sender_person,
        recipient_kid=args.recipient_kid,
        recipient_person=args.recipient_person,
        content_type=args.content_type, body=body)
    _cli._note_usage("transport:ingest")
    print(json.dumps(result.to_dict()))
    return 0 if result.status == transport_ledger.ACK else 1


def register(sub, fmt) -> None:
    """Register the `transport` parser family on the top-level subparsers."""
    p_transport = sub.add_parser(
        "transport",
        help="hand a message from another person to this machine "
             "(a transport client's verb, not an agent's)",
        epilog="Example:\n"
               "  daimon transport ingest --envelope-id <id> --org <org> "
               "--sender-kid <kid> --sender-person <member> "
               "--recipient-kid <kid> --recipient-person <member> "
               "--content-type daimon.request/1 < body.json\n")
    transport_sub = p_transport.add_subparsers(dest="transport_cmd",
                                               required=True)
    ingest = transport_sub.add_parser(
        "ingest", formatter_class=fmt,
        help="take one message in custody and answer one JSON line; the "
             "body is stdin. Exit 0 acknowledges, exit 1 refuses with a "
             "class (retry, hold, reject)")
    for flag, helptext in (
            ("--envelope-id", "the transport's id for this envelope"),
            ("--org", "the org the envelope was sent in"),
            ("--sender-kid", "the sending device's key id"),
            ("--recipient-kid", "the receiving device's key id"),
            ("--recipient-person", "the local person it was addressed to"),
            ("--content-type", "what the body is, for example "
                               "daimon.request/1 or signed.act")):
        ingest.add_argument(flag, required=True, help=helptext)
    ingest.add_argument(
        "--sender-person",
        help="the person the sending device reports (reported, not "
             "proven); omit it when the transport has none")
    ingest.set_defaults(func=_cli._cmd_transport_ingest)
