"""In the modules that report on the store, a bare existence test is named and
reasoned, or it goes through `storage`.

`Path.exists`, `is_file` and `is_dir` answer False for a path the process may
not look at (from Python 3.14), and `glob` and the `os.path` twins always did.
A caller whose False means "gone", "clean" or "done" asks `storage.presence`,
`may_exist`, `may_be_dir` or `listing` instead.
"""

import ast
from pathlib import Path

import daimon_briefing

PKG = Path(daimon_briefing.__file__).parent
MODULES = ("privacy.py", "store/__init__.py", "store/chunk_cache.py",
           "transport_ledger.py", "ledger.py", "ledger_repair.py",
           "serialize/serialize_liveness.py", "cli/serialize.py", "checks.py",
           "receipts.py", "worldcheck.py", "view.py", "requests.py",
           "recall.py", "bucket_tools.py", "buckets.py")
BARE = {"exists", "is_file", "is_dir", "is_symlink", "glob", "rglob",
        "isfile", "isdir", "lexists"}

_SKIP = "False skips optional work; nothing is claimed or deleted"
_SAME_DIR = "a write into the same directory fails on the same refusal"
_WALK = "upkeep walk: an entry it cannot judge is left in place"
_REASONED = "the ledger is read again by jsonl.reaching, which says unreadable"
_NO_WORD = "open: the caller has no word for 'cannot say' yet"

ALLOWED = {
    ("privacy.py", "audit_all", "is_dir"):
        "an unlisted store returns no result, which exit_code reads as unproven",
    ("store/__init__.py", "register_identity", "is_dir"): _SKIP,
    ("store/__init__.py", "buckets_under", "is_dir"): _SKIP,
    ("store/__init__.py", "_rotate_pointers", "exists"): _SAME_DIR,
    ("store/__init__.py", "_session_files", "is_file"): _WALK,
    ("store/__init__.py", "_pointer_stems", "is_file"): _WALK,
    ("store/__init__.py", "_pointer_stems", "is_dir"): _WALK,
    ("store/__init__.py", "_reap_stale_tmps", "is_dir"): _WALK,
    ("store/__init__.py", "_reap_stale_tmps", "is_file"): _WALK,
    ("store/__init__.py", "_reap_stale_births", "is_dir"): _WALK,
    ("store/__init__.py", "_reap_stale_births", "is_symlink"): _WALK,
    ("store/__init__.py", "bucket_dirs", "is_dir"): _NO_WORD,
    ("store/chunk_cache.py", "write_entry", "glob"): _WALK,
    ("ledger.py", "_rollout_keys", "glob"): _NO_WORD,
    ("ledger.py", "_checkpoint_stamp", "glob"): _NO_WORD,
    ("ledger_repair.py", "sidecars", "is_file"):
        "forget_quarantined_lines and the audit judge the bucket listing",
    ("ledger_repair.py", "_scratch_store", "is_file"): _SKIP,
    ("receipts.py", "_verify_receipt", "exists"):
        "beside a checkpoint already judged, in the same directory",
    ("receipts.py", "verbatim_degraded", "exists"):
        "False degrades, which is the cautious answer",
    ("receipts.py", "status_line", "exists"):
        "beside a checkpoint just read, in the same directory",
    ("worldcheck.py", "_probe_path", "is_dir"):
        "runs after presence; False answers None, cannot say",
    ("worldcheck.py", "_probe_dep", "is_file"): _SKIP,
    ("view.py", "_is_bucket", "is_dir"): "runs after presence",
    ("requests.py", "_rewrite_without", "exists"): _REASONED,
    ("recall.py", "_bucket_slugs", "is_file"): _SKIP,
    ("recall.py", "reap_dead_snapshots", "glob"): _WALK,
    ("recall.py", "reap_dead_snapshots", "is_file"): _WALK,
    ("recall.py", "_cache_files", "glob"): "unlisted_dirs reports the directory",
    ("recall.py", "_cache_files", "is_file"): "unlisted_dirs reports the directory",
    ("recall.py", "index_strays", "glob"): "unlisted_dirs reports the directory",
    ("recall.py", "index_strays", "is_file"): "unlisted_dirs reports the directory",
    ("recall.py", "reap_stale_caches", "glob"): _WALK,
    ("recall.py", "reap_stale_caches", "is_file"): _WALK,
    ("recall.py", "reap_stale_caches", "exists"):
        "a derived index whose store cannot be seen is rebuilt on demand",
    ("recall.py", "_is_fresh", "exists"): "False rebuilds",
    ("recall.py", "index_attribution", "exists"): _SKIP,
    ("bucket_tools.py", "anchors_for", "isdir"): _SKIP,
    ("bucket_tools.py", "visit", "is_dir"): _SKIP,
    ("bucket_tools.py", "stamp", "isdir"): "refuses; nothing is written",
    ("bucket_tools.py", "stamp", "lexists"): _SAME_DIR,
    ("bucket_tools.py", "_is_empty", "is_file"): "an entry not a file is not empty",
    ("bucket_tools.py", "_looks_like_worktree", "isdir"): _SKIP,
    ("bucket_tools.py", "_worktree_fold", "isdir"): _SKIP,
    ("bucket_tools.py", "_worktree_fold", "is_dir"): _SKIP,
    ("bucket_tools.py", "_newest", "is_file"): _SKIP,
    ("bucket_tools.py", "_bucket_dir_named", "is_dir"): "refuses; nothing is written",
    ("bucket_tools.py", "_bucket_dir_named", "is_symlink"): "refuses; nothing is written",
    ("bucket_tools.py", "_identity_blocks", "lexists"): _SAME_DIR,
    ("bucket_tools.py", "adopt", "isdir"): "refuses; nothing is written",
    ("bucket_tools.py", "remap", "isdir"): "skips the move; nothing is written",
    ("buckets.py", "legacy_bucket", "is_dir"): _SKIP,
    ("buckets.py", "_pointer_files", "is_file"): _SKIP,
    ("buckets.py", "_promote_newest", "is_file"): _SAME_DIR,
    ("buckets.py", "migrate", "is_dir"): "runs after presence",
    ("buckets.py", "migrate", "exists"): _SAME_DIR,
    ("buckets.py", "migrate", "lexists"): _SAME_DIR,
    ("buckets.py", "merge", "is_dir"): "runs after presence",
    ("buckets.py", "_retire", "lexists"): _SAME_DIR,
    ("buckets.py", "_refuse_aliased", "is_symlink"): _SAME_DIR,
    ("buckets.py", "merge_buckets", "is_dir"): _SAME_DIR,
}


def bare_calls(source: str, rel: str) -> set:
    found: set = set()

    def walk(node, function):
        for child in ast.iter_child_nodes(node):
            inner = function
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef,
                                  ast.ClassDef)):
                inner = child.name
            if isinstance(child, ast.Call):
                name = getattr(child.func, "attr",
                               getattr(child.func, "id", ""))
                if name in BARE:
                    found.add((rel, function, name))
            walk(child, inner)

    walk(ast.parse(source), "<module>")
    return found


def _tree_calls() -> set:
    found: set = set()
    for rel in MODULES:
        found |= bare_calls((PKG / rel).read_text(encoding="utf-8"), rel)
    return found


def test_every_bare_existence_test_is_allowed_with_a_reason():
    unlisted = _tree_calls() - set(ALLOWED)
    assert not unlisted, (
        "a bare existence test answers False for a path nobody may look at; "
        f"ask storage, or add a row with its reason: {sorted(unlisted)}")


def test_the_allowlist_holds_no_stale_row():
    assert not set(ALLOWED) - _tree_calls()


def test_the_scanner_sees_the_method_and_the_os_path_forms():
    source = ("import os\ndef f(p):\n"
              "    return p.exists(), os.path.isdir(p), list(p.glob('*'))\n")
    assert bare_calls(source, "x.py") == {
        ("x.py", "f", "exists"), ("x.py", "f", "isdir"), ("x.py", "f", "glob")}
