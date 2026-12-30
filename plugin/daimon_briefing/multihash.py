"""The vitni outputs_hash encoding, stdlib only: multibase base64url-nopad
("u") over a sha2-256 multihash (multicodec 0x12, length 0x20, digest).
`receipts` mints with it and `view` reads with it, so the two cannot disagree
about what a receipt binds. handsal writes its ids in the same form, and
`machine_status` checks them here."""

import base64
import hashlib
from typing import TypeGuard

_MULTIHASH_SHA256 = bytes([0x12, 0x20])  # multicodec sha2-256 + 32-byte length


def wrap(raw32: bytes) -> str:
    """vitni hash/nonce encoding of 32 bytes. Confirmed byte-for-byte against
    the receipt-id-local conformance vector."""
    return "u" + base64.urlsafe_b64encode(
        _MULTIHASH_SHA256 + raw32).decode("ascii").rstrip("=")


def is_hashstr(value: object) -> TypeGuard[str]:
    """Whether `value` is the canonical hash string of 32 bytes: it decodes,
    and what `wrap` writes for those bytes is `value` again."""
    if not isinstance(value, str) or not value.startswith("u"):
        return False
    try:
        raw = base64.urlsafe_b64decode(value[1:] + "=" * (-len(value[1:]) % 4))
    except ValueError:
        return False
    digest = raw[len(_MULTIHASH_SHA256):]
    return len(digest) == 32 and wrap(digest) == value


def sha256(data: bytes) -> str:
    return wrap(hashlib.sha256(data).digest())
