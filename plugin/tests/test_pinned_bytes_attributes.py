"""A file whose sha256 is pinned is bytes, not text.

`authority` hashes the vendored handsal registry and reason-class table and
refuses to load them when the digest differs from `HANDSAL_PIN`. A checkout
that converts line endings (git `core.autocrlf=true`, the default on a
Windows runner) rewrites those files to CRLF, the digest can never match, and
every import that reaches the registry fails. The repo therefore marks every
pinned file `-text` (or `binary`) in `.gitattributes`, and this census holds
that rule to the pin: a newly pinned file with no such rule fails here, on
every platform, not on the one that converts line endings.

The rules are parsed here, in Python, so the test needs no `git` binary.
"""
import re
from pathlib import Path

import daimon_briefing
from daimon_briefing import authority

PLUGIN = Path(daimon_briefing.__file__).parent.parent
REPO = PLUGIN.parent


def _pinned_files() -> list[Path]:
    """Every vendored file whose bytes `authority` hashes against its pin."""
    hashed = {"registry_bytes", "reason_classes_bytes"}
    assert hashed <= set(vars(authority)), "authority no longer names a pin reader"
    base = Path(daimon_briefing.__file__).parent / "_handsal"
    return [base / "registry.json", base / "reason-classes.json"]


def _pattern(glob: str) -> re.Pattern:
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif glob.startswith("**", i):
            out += ".*"
            i += 2
        elif glob[i] == "*":
            out += "[^/]*"
            i += 1
        elif glob[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(glob[i])
            i += 1
    return re.compile(out + r"\Z")


def _text_unset(rel: str) -> bool:
    """Whether the last matching rule of `.gitattributes` leaves `rel` with
    the text attribute unset (`-text`, or the `binary` macro)."""
    unset = False
    path = REPO / ".gitattributes"
    if not path.exists():
        return False
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        glob, *attrs = line.split()
        if not _pattern(glob.lstrip("/")).match(rel):
            continue
        for attr in attrs:
            if attr in ("-text", "binary"):
                unset = True
            elif attr in ("text", "text=auto", "!text") or attr.startswith(
                    "text="):
                unset = False
    return unset


def test_every_file_with_a_pinned_digest_is_marked_non_text():
    pinned = _pinned_files()
    assert len(pinned) == 2 and all(p.is_file() for p in pinned)
    unmarked = [p.relative_to(REPO).as_posix() for p in pinned
                if not _text_unset(p.relative_to(REPO).as_posix())]
    assert not unmarked, (
        "pinned by sha256 but not `-text` in .gitattributes, so an autocrlf "
        f"checkout changes their bytes and the pin can never match: {unmarked}")


def test_the_pins_still_match_the_bytes_in_this_checkout():
    import hashlib
    assert hashlib.sha256(authority.registry_bytes()).hexdigest() == (
        authority.HANDSAL_PIN.registry_sha256)
    assert hashlib.sha256(authority.reason_classes_bytes()).hexdigest() == (
        authority.HANDSAL_PIN.table_sha256)


def test_the_rule_matcher_reads_globs_the_way_gitattributes_does(tmp_path):
    assert _pattern("a/**").match("a/b/c.json")
    assert _pattern("a/*.json").match("a/c.json")
    assert not _pattern("a/*.json").match("a/b/c.json")
    assert _pattern("**/x.json").match("x.json")
    assert _pattern("a?.json").match("ab.json")
    assert not _pattern("a/**").match("b/a/c.json")
