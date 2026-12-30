"""One multihash helper (#1132 PR 8b-2): `receipts` mints with it and `view`
reads with it, and neither holds a copy."""

import ast
import base64
import hashlib
from pathlib import Path

import pytest

from daimon_briefing import multihash, receipts, view


def test_the_hash_is_the_vitni_multibase_sha256():
    """Computed independently of the implementation: "u" + base64url-nopad
    over 0x12 0x20 + the sha2-256 digest."""
    raw = b'{"session_id": "abc"}'
    want = "u" + base64.urlsafe_b64encode(
        bytes([0x12, 0x20]) + hashlib.sha256(raw).digest()).decode().rstrip("=")
    assert multihash.sha256(raw) == want
    assert multihash.wrap(hashlib.sha256(raw).digest()) == want


def test_mint_and_read_use_the_one_helper():
    assert receipts._multibase_sha256 is multihash.sha256
    assert receipts._multibase_wrap is multihash.wrap
    tree = ast.parse(Path(view.__file__).read_text(encoding="utf-8"))
    defined = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    assert "_multibase_sha256" not in defined
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import)
                for a in n.names}
    assert "hashlib" not in imported


_GOOD = multihash.sha256(b"an organization")


@pytest.mark.parametrize("value", [_GOOD, multihash.sha256(b""),
                                   multihash.wrap(b"\xfb" * 32)])
def test_a_hash_string_is_recognized(value):
    assert multihash.is_hashstr(value)


def _encoded(raw):
    return "u" + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _spare_bit(text):
    """The same 34 bytes written with a spare bit set in the last character."""
    alphabet = ("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
                "0123456789-_")
    return text[:-1] + alphabet[alphabet.index(text[-1]) + 1]


@pytest.mark.parametrize("value", [
    "a" * 64,
    _GOOD[:-1],
    _GOOD + "A",
    _GOOD + "=",
    _GOOD[:-1] + "!",
    _GOOD[:-1] + "+",
    _GOOD[:10] + "/" + _GOOD[11:],
    multihash.wrap(b"\xfb" * 32).replace("-", "+").replace("_", "/"),
    _spare_bit(_GOOD),
    _encoded(bytes([0x13, 0x20]) + b"x" * 32),
    _encoded(bytes([0x12, 0x21]) + b"x" * 32),
    _encoded(bytes([0x12, 0x20]) + b"x" * 31),
    "v" + _GOOD[1:],
    _GOOD + "\n",
    _GOOD[:-1] + "\u00e9",
    "",
    "u",
    None,
    7,
    _GOOD.encode(),
    [_GOOD],
], ids=["hex", "short", "long", "padded", "outside alphabet", "plus",
        "slash", "standard base64", "spare bits", "other code", "other length byte",
        "31 byte digest", "other base", "newline", "non ascii", "empty",
        "prefix only", "none", "int", "bytes", "list"])
def test_anything_else_is_not_a_hash_string(value):
    assert multihash.is_hashstr(value) is False
