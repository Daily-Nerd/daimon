"""Anchor cognitive items to code symbols and detect drift.

A symbol is identified by (file, symbol) where symbol is `name` or `Class.method`.
The fingerprint is a structural hash (`ast.dump` of the def node), so it is stable
to formatting/comments/line-shift and changes only on real structural edits. No MCP,
no LLM, no network — resolution and drift checks read the project's own source.
Dependencies stay minimal for the same reason: stdlib plus the import-free
`schema` leaf, from which `_all_items` derives its field walk so drift coverage
cannot lag behind the checkpoint shape (#146/#160).

Caveat: `ast.dump` output is stable only WITHIN a Python version. A checkpoint anchored
under one interpreter and checked under another may report a spurious "soft" drift — it
fails safe (toward verify-before-trusting, never a false "live"), and anchors are normally
resolved and checked by the same interpreter.
"""

import ast
import hashlib
from pathlib import Path

from . import schema

_DEF = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _find_node(tree: ast.AST, symbol: str):
    nodes = getattr(tree, "body", [])
    node = None
    for part in symbol.split("."):
        node = next(
            (n for n in nodes if isinstance(n, _DEF) and n.name == part), None
        )
        if node is None:
            return None
        nodes = getattr(node, "body", [])
    return node


def body_hash_of(source: str, symbol: str) -> str | None:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    node = _find_node(tree, symbol)
    if node is None:
        return None
    return hashlib.sha256(ast.dump(node).encode("utf-8")).hexdigest()


def resolve(project_root, file: str, symbol: str) -> dict | None:
    """Snapshot an anchor for (file, symbol), or None if it can't be resolved.

    #513: `file` must stay INSIDE project_root. Pathlib join semantics make
    `root / "/abs/path"` the absolute path itself, so an absolute (or
    `../`-traversing) --file would escape the root and the leaked path would
    land in `anchored_to`, which is stored verbatim in the checkpoint.
    Containment refuses instead; symlink escapes fall to the same resolve().
    """
    try:
        root = Path(project_root).resolve()
        target = (root / file).resolve()
        if not target.is_relative_to(root):
            return None
        source = target.read_text(encoding="utf-8")
    except OSError:
        return None
    h = body_hash_of(source, symbol)
    if h is None:
        return None
    return {
        "qualified_name": f"{file}::{symbol}",
        "file": file,
        "symbol": symbol,
        "body_hash": h,
    }


def check(anchor: dict, project_root) -> str:
    """Classify drift: 'live' (unchanged), 'soft' (body changed), 'hard' (gone/unverifiable).

    Degrades on a malformed anchor (missing/non-str file or symbol) by returning
    'hard' — the offline check must never raise on hand-edited checkpoint data."""
    file = anchor.get("file")
    symbol = anchor.get("symbol")
    if not isinstance(file, str) or not isinstance(symbol, str):
        return "hard"
    try:
        source = (Path(project_root) / file).read_text(encoding="utf-8")
    except OSError:
        return "hard"
    h = body_hash_of(source, symbol)
    if h is None:
        return "hard"
    return "live" if h == anchor.get("body_hash") else "soft"


def _all_items(checkpoint: dict):
    """Yield every item schema.ITEM_FIELDS declares (#146) — singletons
    (active_topic) only when they are dicts, list entries as-is (drifted()
    tolerates non-dict entries per item). The walk is `schema.iter_items`."""
    for _field, item in schema.iter_items(checkpoint, dicts_only=False):
        yield item


def has_anchor(checkpoint: dict) -> bool:
    """Whether any item of `checkpoint` carries an anchor: the cheap question
    that comes before any file or checkout is touched."""
    return any(isinstance(item, dict) and isinstance(item.get("anchored_to"), dict)
               for item in _all_items(checkpoint))


def drifted(checkpoint: dict, project_root) -> list[dict]:
    """Anchored items whose code has drifted (soft/hard); live ones omitted."""
    out = []
    for item in _all_items(checkpoint):
        a = item.get("anchored_to") if isinstance(item, dict) else None
        if not isinstance(a, dict):
            continue
        kind = check(a, project_root)
        if kind != "live":
            out.append({"item": item, "kind": kind, "anchor": a})
    return out
