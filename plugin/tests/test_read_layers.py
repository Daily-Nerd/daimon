"""Which layer every module belongs to, and where raw reads may happen
(#1132 PR 6b).

`LAYER` names every module of `daimon_briefing`. A module in a
`read` or `entry` layer may not read a bucket's bytes itself: every call of a
raw primitive (the store's pointer/session readers, `jsonl.read`, a JSON parse
of file content) must be listed in `RAW_READ_SITES` with the reason it is still
there. The list only shrinks: a listed site that no longer exists fails, and a
new unlisted site fails. PR 7 onward moves read modules onto `view` and deletes
entries.

Layers: ledger (owns a JSONL ledger), write (writes, or owns the store),
index (the derived recall index), view (the read view), read (renders what a
reader sees), entry (a command, server or hook entry point).

What counts as a raw read, by AST: a call of `store.<primitive>`, `jsonl.read`
/ `jsonl.read_rows` (as an attribute or as a name imported from those
modules), and `json.load(...)` always, `json.loads(...)` when its argument
contains `.read_text(`, `.read_bytes(`, `.read(` or `open(`. The JSON rule is
deliberately conservative: it flags a host config file as readily as a
checkpoint, and the allowlist says which is which. It misses a parse whose text
was read in an earlier statement (`raw = p.read_text(); json.loads(raw)`).
"""

import ast
import functools
from pathlib import Path
from typing import NamedTuple

import pytest

import daimon_briefing

PLUGIN = Path(daimon_briefing.__file__).parent.parent
LAYERS = ("ledger", "view", "index", "write", "read", "entry")
STORE_PRIMITIVES = {"read_latest_body", "read_latest_result", "read_checkpoint",
                    "read_team", "items_for_project", "project_surfaces",
                    "read_own_stream_latest"}
JSONL_PRIMITIVES = {"read", "read_rows", "shared_read"}
JSONL_WRITERS = {"append", "append_lines", "replace", "rewrite"}
FILE_READ_CALLS = {"read_text", "read_bytes", "read"}

# `_hooks/` is excluded from the table: it holds byte-for-byte copies of the
# standalone host scripts (`hook/`) and of redact/checks_runtime/checks_host,
# kept equal by scripts/sync_hooks.py; the copies cannot import the package.
LAYER: dict[str, str] = {
    "daimon_briefing": "entry",  # package entry: Hermes register()
    "effects_commit": "entry",  # commits a read's Effects after its output
    "index_locate": "index",  # read-only id locator over the recall index; imports nothing of the package
    "recall": "index",  # the derived recall index, rebuilt from checkpoints and ledgers
    "authority": "ledger",  # the one owner of the tier a row carries (#1301); imports only channels
    "amendments": "ledger",  # owns amendments.jsonl and its fold
    "buckets": "ledger",  # bucket migration and its receipt ledger (migrations.jsonl)
    "bucket_tools": "ledger",  # bucket doctor and stamp: surveys roots, writes the identity record
    "checks": "ledger",  # folds logs/checks.jsonl, the firing log of armed checks
    "serialize.heal": "ledger",  # plans serialize repairs from the capture ledger and holds the heal lock
    "jsonl": "ledger",  # the JSONL substrate: append, read health, rewrite
    "verdicts": "ledger",  # the pin, row_effects and typed errors every human decision shares
    "ledger": "ledger",  # owns logs/serialize.log, the capture ledger heal parses
    "ledger_census": "ledger",  # per-ledger health census of a bucket
    "peer_reports": "read",  # folds and renders what other people's machines sent, from transport_ledger.read; no raw read (D1, #1350)
    "transport_ledger": "ledger",  # owns checkpoints/.peers/inbound.jsonl: ingest, forget step, repair (D1, #1350)
    "ledger_repair": "ledger",  # repairs and re-scrubs a bucket ledger
    "recall_telemetry": "ledger",  # owns logs/recall-delivery.jsonl
    "refutations": "ledger",  # owns refutations.jsonl (refutations and rulings) and its fold
    "relations": "ledger",  # owns relations.jsonl and its fold
    "requests": "ledger",  # owns requests.jsonl and its fold
    "surfaces": "ledger",  # registry of every store shape and its delete strategy
    "terms": "ledger",  # salient-term extraction shared by recall and carry; imports nothing from daimon
    "unsafe_text": "ledger",  # the one list of characters that never display; imports nothing, shared by display and (later) normalize
    "trust": "ledger",  # owns trust.jsonl (quarantine) and its fold
    "anchor": "read",  # drift scan of anchored items; no bucket reads
    "briefing": "read",  # builds and renders the briefing
    "briefing.rulings": "read",  # the standing-rulings read and its briefing section, split out of briefing
    "briefing.panels": "read",  # the four request panels and the furniture types, split out of briefing
    "display": "read",  # bounded display helpers for foreign text
    "fence": "read",  # the one wrapper that marks session text as data inside a model prompt; stdlib only, reads no store
    "invite": "read",  # the one door for CLI invitations in model-facing text (#1502); asks config what the reader can run
    "marks": "read",  # the briefing text marks the renderers and api.parse_briefing share; stdlib only
    "daimon_home": "read",  # where daimon's home is, resolved per call from DAIMON_HOME; stdlib only, mirrored into the hooks (#1495), reads no store
    "ids": "read",  # the event id shape, a constant; stdlib only, no reads
    "hosts.hooks": "read",  # Hermes pre_llm_call injects a briefing
    "inspector": "read",  # `why`: the evidence receipt for one item
    "mcp": "read",  # the MCP server and its tool handlers (#1587 stage 2); the package holds no logic
    "mcp.server": "entry",  # MCP stdio server
    "mcp.tools": "read",  # MCP tool handlers: render briefings, recall and status
    "pending": "read",  # the proposals-awaiting-a-human queue
    "serialize.heal_host": "read",  # the host heal verbs: plans over heal.plan_all, launches through heal.launch, folds outcomes through serialize_liveness (api.heal_plan, api.heal_all)
    "serialize_log_window": "write",  # the one definition of the part of serialize.log that is read; stdlib only, mirrored into the hooks
    "serialize.serialize_liveness": "read",  # read-only liveness rows over serialize.log, heartbeats and checkpoints (api.serializes)
    "recipient_hint": "read",  # advisory note for `request open`: a quiet recipient with an active sibling bucket; tenant rule via view.buckets
    "receipts": "read",  # verifies and reports provenance receipts of checkpoints
    "refutation_guard": "read",  # `refute guard` and `refute search`: match a query over the refutation rows a reader may see
    "render": "read",  # every human and rich renderer; the package __init__ keeps the old render.py (#1587 stage 3a)
    "render.stats": "read",  # the `daimon stats` renderers, plain and rich; render.render_stats dispatches
    "render.status": "read",  # the `daimon status` renderers and their line builders; render.render_status dispatches
    "render.verbs": "read",  # the skill, projects, recall, hooks, install, privacy-audit and relations renderers; render re-exports them
    "focus": "read",  # what the baton and the topic name; regexes over text, no reads
    "worldcheck": "read",  # spot-checks checkpoint claims against the world
    "api": "view",  # re-exports of the read side
    "effects": "view",  # effects record of a read
    "view": "view",  # the read view
    "serialize.capture": "write",  # the serialize-time capture pipeline
    "serialize.importer": "write",  # the import plan: selection and call count over the capture pipeline (#1236)
    "serialize.carry": "write",  # merges unresolved items forward at write time
    "channels": "write",  # authority of each write channel
    "storage": "write",  # why a write did not land: StorageUnwritable and the appenders' Outcome; stdlib only, reads no store
    "clock": "write",  # the one clock and id source every ledger stamp reads
    "checks_read": "read",  # api.ruling_checks: the one derivation of per-(ruling, host) check rows; raising reads, ids and counts only, never imports checks_sync
    "checks_host": "write",  # host adapter of the check runtime
    "checks_sync": "write",  # builds the armed-check manifest and bodies from judged rows; the only writer of ~/.daimon/checks
    "checks_runtime": "write",  # standalone check runtime, mirrored into the hooks
    "hosts": "write",  # host config writers: hook, MCP and skill install per host (#1587 stage 1)
    "hosts.codex_hooks": "write",  # edits Codex hook config
    "config": "write",  # settings and paths; reads no checkpoint
    "credential_fd": "write",  # supplies the host credential to serializer configuration
    "hostgit": "write",  # the one module that spawns git/gh or reads a project .git; stdlib only
    "identity": "write",  # claims a bucket for a location and returns the ref; asks store, reads no checkpoint
    "configure": "write",  # writes ~/.daimon/env
    "serialize.field_table": "write",  # the checkpoint field contract and validator
    "loops": "write",  # opening a loop mid-session: its limits, its checks and the one `opened` row (api.open_loop)
    "loops_read": "read",  # api.loops: derives each owed loop's state from the events rows and the checkpoint through the view; closed fields only, no raw read (#1501)
    "handoff": "write",  # the baton's size cap and the in-process agent-tier write (api.write_handoff)
    "forget": "write",  # runs every step of the forget registry in phase order
    "serialize.grounding": "write",  # quote verification and outcome grounding over the transcript
    "serialize.harvest": "write",  # harvests host memory files into checkpoints
    "hosts.host_detect": "write",  # host and plugin detection for installers
    "hosts.host_mcp_caps": "write",  # host MCP capability table; a projection of host_caps (#1618)
    "hosts.host_caps": "write",  # the one capability table for every host; reads the registries, package only (#1618)
    "hosts.antigravity_hooks": "write",  # edits Antigravity hook and MCP configs
    "hosts.kimi_hooks": "write",  # edits Kimi hook config
    "host_mode": "read",  # validates what a host declared for a command preset: stdlib only, reads files, never writes (api.host_preset)
    "serialize": "write",  # the pipeline subpackage; its __init__ holds a docstring only
    "serialize.llm": "write",  # LLM client for extraction
    "machine_status": "write",  # runs the handsal checker for status; writes nothing, reads no bucket
    "multihash": "write",  # the vitni outputs_hash encoding, shared by receipts (mint) and the view (read)
    "normalize": "write",  # canonical content keys used by write gates and the view
    "policy": "write",  # admission gate for every write and inbound row
    "privacy": "write",  # residue audit: it must see raw bytes to prove a forget reached them
    "provenance": "write",  # quote provenance receipts bound at capture
    "redact": "write",  # secret scrubbing at every write boundary
    "peer_messages": "write",  # pure grammar and custody decision for a message another person sent; reads no store (#1350)
    "session_transcript": "write",  # is a file a session transcript of host H; stdlib only, mirrored into the hooks (#1362)
    "shell_classify": "write",  # does a host command run daimon; pure text in, bool out, stdlib only (#1584)
    "scope": "write",  # the one bucket-name parser; a leaf, stdlib only
    "schema": "write",  # ITEM_FIELDS, the one table of item sections and kinds
    "serialize.scoring": "write",  # effective weights used by capture and rendering
    "serializer": "write",  # LLM extraction and checkpoint validation
    "hosts.skill_content": "write",  # skill text shipped to hosts
    "hosts.skill_install": "write",  # installs skills into a host
    "hosts.skill_targets": "write",  # where each host takes its skill and the installed marker; a leaf shared by host_detect and skill_install (#1587)
    "store": "write",  # owns the checkpoint store; its read primitives are the readers the layers above must stop calling
    "store.chunk_cache": "write",  # where the pre-redaction chunk cache lives on disk: read, write and purge an entry; imports only config and scope (#1587 stage 4b)
    "testing": "write",  # supported test helpers for hosts (deterministic clock)
    "serialize.tool_context": "write",  # tool-call context capture for extraction
    "transcript": "write",  # host transcript loaders
    "cli": "entry",  # parser, dispatch and shared helpers
    "cli.__main__": "entry",  # python -m daimon_briefing.cli
    "cli._cap_refusal": "entry",  # shared over-cap refusal text
    "cli._observe": "entry",  # the one place the CLI asks the terminal for a channel (#1301)
    "cli._hookhosts": "entry",  # hook host table and drift checks
    "cli._surface": "entry",  # the parser tree as data, shared by the help golden test and the docs generator
    "_docgen": "entry",  # writes the generated reference pages (a dev command, not a runtime path)
    "cli._lifecycle": "entry",  # no-host-named branch shared by hooks and skill
    "cli.check": "entry",  # check sync
    "cli.configure_cmd": "entry",  # configure wizard
    "cli.hooks": "entry",  # hooks install, list, status
    "cli.ledger_cmd": "entry",  # ledger repair
    "cli.serialize": "entry",  # serialize, write-checkpoint, heal
    "cli.import_cmd": "entry",  # import: the bounded first fill (#1236)
    "cli.skill": "entry",  # skill install and show
    "cli._ledger": "read",  # shared renderers and resolvers of the ledger verbs
    "cli.action_recall": "read",  # PreToolUse recall backend
    "cli.amend": "read",  # amend verbs
    "cli.audit": "read",  # audit verbs: residue and quotes
    "cli.brief": "read",  # brief and anchor
    "cli.handoff": "read",  # handoff and log
    "cli.history": "read",  # diff and blame
    "cli.inject": "read",  # recall-inject UserPromptSubmit backend
    "cli.lifecycle": "read",  # resolve, forget, reverify, loops, decide
    "cli.projects": "read",  # projects, slug, bucket migrate
    "cli.refute": "read",  # refute verbs
    "cli.relations_cmd": "read",  # relations verbs
    "cli.request": "read",  # request verbs
    "cli.ruling": "read",  # ruling verbs
    "cli.search": "read",  # recall, why, serve (stub)
    "cli.stats": "read",  # stats aggregates
    "cli.transport_cmd": "entry",  # `daimon transport ingest`: the machine verb a transport client runs (D1, #1350)
    "cli.status": "read",  # status, verify-receipt, mcp serve
    "cli.trust": "read",  # trust verbs
}

# (module, qualname of the enclosing def, primitive) -> why it is still here.
RAW_READ_SITES: dict[tuple[str, str, str], str] = {
    ("cli._hookhosts", "_plugin_drift", "json.loads"):
        "host plugin record (~/.claude/plugins), not a bucket path",
    ("cli._hookhosts", "_plugin_manifest_version", "json.loads"):
        "daimon's own plugin manifest file, not a bucket path",
    ("cli.action_recall", "_cmd_action_recall", "store.read_latest_body"):
        "reads the own latest checkpoint directly; moves onto the view in PR 7",
    ("cli.inject", "_cmd_recall_inject", "store.read_latest_body"):
        "reads the own latest checkpoint directly; moves onto the view in PR 7",
    ("cli.import_cmd", "_cmd_import", "store.read_checkpoint"):
        "reads the checkpoint this run just wrote, for its capture_cost stamp "
        "and to tell a written checkpoint from a skip; no item text shown",
    ("cli.serialize", "_run_serialize", "store.read_checkpoint"):
        "reads the checkpoint this run just wrote, for its capture_fallback "
        "stamp (#1255); no item text shown",
    ("cli.inject", "_load_seen", "json.loads"):
        "the per-session seen/cooldown state file, not a checkpoint",
    ("cli.lifecycle", "_cmd_forget", "store.items_for_project"):
        "forget's pool builder (write layer) binds across every surface copy; the registry in PR 12",
    ("cli.lifecycle", "_cmd_forget", "store.read_latest_body"):
        "forget's pool builder reads the live checkpoint to splice it; the registry in PR 12",
    ("cli.stats", "_stats_resolutions", "jsonl.read"):
        "counts events rows for the stats credit rollup, no content shown",
    ("cli.stats", "_verified_receipts", "json.loads"):
        "the one walk behind the per-receipt stats folds (stitching, quote "
        "roles): aggregate counters over stored checkpoints, no item text shown",
    ("cli.stats", "_stats_store", "json.loads"):
        "aggregate counters over stored checkpoints, no item text shown",
    ("cli.status", "_checkpoint_info", "json.loads"):
        "pointer envelope for status; moves onto store.read_meta in PR 7",
    ("cli.status", "_cmd_verify_receipt", "store.read_latest_body"):
        "verifies the raw bytes a receipt binds",
    ("receipts", "_ensure_pubkey", "json.loads"):
        "receipt key file, not a bucket path",
    ("receipts", "_load_pubkey", "json.loads"):
        "receipt key file, not a bucket path",
    ("receipts", "_verify_receipt", "json.loads"):
        "receipt sidecar and checkpoint bytes it binds",
    ("receipts", "status_line", "store.read_latest_body"):
        "receipt status of the own latest checkpoint",
    ("receipts", "verbatim_degraded", "json.loads"):
        "receipt sidecar next to a checkpoint",
    ("worldcheck", "_receipt_eligible", "store.read_checkpoint"):
        "probe bookkeeping reads a stored checkpoint",
    ("worldcheck", "_receipt_probes", "store.read_checkpoint"):
        "probe bookkeeping reads a stored checkpoint",
    ("worldcheck", "_verify_probe", "json.loads"):
        "output of the verifier subprocess, not a bucket path",
}


def modules():
    """{path key: path} for every module the table must cover.

    The key is the path relative to the plugin directory
    (`daimon_briefing/store/__init__.py`). The census tests that scan source files use
    it as a file name; the layer table itself is keyed by `dotted_name`."""
    found = {}
    pkg = Path(daimon_briefing.__file__).parent
    for path in sorted(pkg.rglob("*.py")):
        if "_hooks" in path.parts or "__pycache__" in path.parts:
            continue
        found[path.relative_to(PLUGIN).as_posix()] = path
    return found


def dotted_name(rel: str) -> str:
    """`daimon_briefing/store/layout.py` -> `store.layout`; a package's
    `__init__.py` is the package name; the root `__init__.py` is
    `daimon_briefing`."""
    parts = rel.removesuffix(".py").split("/")
    assert parts[0] == "daimon_briefing", rel
    parts = parts[1:]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) or "daimon_briefing"


def dotted_modules():
    """{dotted name: path} for every module the table must cover."""
    return {dotted_name(rel): path for rel, path in modules().items()}


def primitive_owners(table) -> set:
    """The names a store primitive is called through: `store` today, and the
    last name of every `store.<sub>` module once the store is peeled."""
    return {key.rsplit(".", 1)[-1] for key in table
            if key == "store" or key.startswith("store.")}


class _Visitor(ast.NodeVisitor):
    def __init__(self, imported_from, owners=frozenset({"store"})):
        self.stack: list[str] = []
        self.imported_from = imported_from
        self.owners = owners
        self.sites: set[tuple[str, str]] = set()

    def _scope(self, node):
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = _scope

    def visit_Call(self, node):
        name = self._primitive(node)
        if name:
            self.sites.add((".".join(self.stack) or "<module>", name))
        self.generic_visit(node)

    def _primitive(self, node):
        func = node.func
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            owner, attr = func.value.id, func.attr
            if owner in self.owners and attr in STORE_PRIMITIVES:
                return f"store.{attr}"
            if owner == "jsonl" and attr in JSONL_PRIMITIVES:
                return f"jsonl.{attr}"
            if owner == "json" and attr == "load":
                return "json.load"
            if owner == "json" and attr == "loads" and _reads_a_file(node):
                return "json.loads"
        if isinstance(func, ast.Name):
            origin = self.imported_from.get(func.id)
            if origin == "store" and func.id in STORE_PRIMITIVES:
                return f"store.{func.id}"
            if origin == "jsonl" and func.id in JSONL_PRIMITIVES:
                return f"jsonl.{func.id}"
        return None


def _reads_a_file(call: ast.Call) -> bool:
    for sub in ast.walk(call):
        if isinstance(sub, ast.Call):
            f = sub.func
            if isinstance(f, ast.Attribute) and f.attr in FILE_READ_CALLS:
                return True
            if isinstance(f, ast.Name) and f.id == "open":
                return True
    return False


def _imports(tree, owners=frozenset({"store"})):
    """{local name: "store" | "jsonl"} for a primitive imported by name, from
    any spelling of the module (`.store`, `..store.x`, `daimon_briefing.store`)."""
    out = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.ImportFrom) and node.module):
            continue
        origin = node.module.removeprefix("daimon_briefing.").split(".")
        if origin[0] == "store" and origin[-1] in owners:
            kind = "store"
        elif origin == ["jsonl"]:
            kind = "jsonl"
        else:
            continue
        for alias in node.names:
            out[alias.asname or alias.name] = kind
    return out


def raw_sites(path: Path, owners=frozenset({"store"})):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    visitor = _Visitor(_imports(tree, owners), owners)
    visitor.visit(tree)
    return visitor.sites


def found_raw_sites():
    found = set()
    owners = primitive_owners(LAYER)
    for key, path in dotted_modules().items():
        if LAYER.get(key) not in ("read", "entry"):
            continue
        for qualname, primitive in raw_sites(path, owners):
            found.add((key, qualname, primitive))
    return found


def test_every_module_has_a_layer_and_every_layer_has_a_module():
    on_disk = set(dotted_modules())
    assert on_disk - set(LAYER) == set(), (
        f"modules with no layer: {sorted(on_disk - set(LAYER))}")
    assert set(LAYER) - on_disk == set(), (
        f"layers for modules that do not exist: {sorted(set(LAYER) - on_disk)}")


def test_layer_values_are_known_and_all_used():
    assert set(LAYER.values()) <= set(LAYERS)
    assert set(LAYER.values()) == set(LAYERS)


def test_the_view_layer_is_view_effects_and_api():
    view_modules = {k for k, v in LAYER.items() if v == "view"}
    assert view_modules == {"view", "effects", "api"}


def test_an_entry_module_is_never_a_write_module_and_calls_no_ledger_writer():
    for key, layer in LAYER.items():
        if layer != "entry":
            continue
        tree = ast.parse(dotted_modules()[key].read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "jsonl"
                    and node.func.attr in JSONL_WRITERS):
                pytest.fail(f"{key}:{node.lineno} writes a ledger directly")
    assert not {k for k, v in LAYER.items()
                if v == "write" and (k.startswith("cli.") or k.endswith("__main__")
                                     or k.endswith("mcp.server"))}


def test_the_raw_read_sites_are_exactly_the_listed_ones():
    found = found_raw_sites()
    listed = set(RAW_READ_SITES)
    assert found - listed == set(), (
        "raw read in a read/entry module that is not allowlisted: "
        f"{sorted(found - listed)}")
    assert listed - found == set(), (
        f"stale RAW_READ_SITES entries (delete them): {sorted(listed - found)}")


def _daimon_briefing_imports(tree):
    """The `daimon_briefing` submodules a tree imports, by any spelling."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            parts = node.module.split(".")
            if parts[0] == "daimon_briefing":
                if len(parts) > 1:
                    found.add(parts[1])
                else:
                    found.update(a.name for a in node.names)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] == "daimon_briefing" and len(parts) > 1:
                    found.add(parts[1])
    return found


def test_the_import_scan_sees_every_spelling():
    tree = ast.parse(
        "from daimon_briefing import config, view\n"
        "from daimon_briefing.store import read_meta\n"
        "import daimon_briefing.trust\n"
        "import json\n")
    assert _daimon_briefing_imports(tree) == {"config", "view", "store",
                                              "trust"}


def test_every_listed_site_says_why():
    assert all(reason.strip() for reason in RAW_READ_SITES.values())
    assert all(layer in ("read", "entry")
               for (key, _q, _p) in RAW_READ_SITES
               for layer in (LAYER[key],))


def test_hooks_is_excluded_because_it_mirrors_hook_scripts():
    import sys
    sys.path.insert(0, str(PLUGIN.parent / "scripts"))
    try:
        import sync_hooks
    finally:
        sys.path.pop(0)
    mirrored = {Path(dst).name for _src, dst in sync_hooks.SYNC_PAIRS
                if "plugin/daimon_briefing/_hooks/" in dst}
    on_disk = {p.name for p in (Path(daimon_briefing.__file__).parent / "_hooks"
                                ).glob("*.py")} - {"__init__.py"}
    assert on_disk == mirrored


def test_the_scan_finds_each_kind_of_raw_read():
    """Anti-vacuity: the visitor flags every primitive on a synthetic module."""
    src = (
        "import json\nfrom .store import read_checkpoint\n"
        "def f(p):\n"
        "    store.read_latest_body(); jsonl.read(p); jsonl.read_rows(p)\n"
        "    json.load(h)\n"
        "    json.loads(p.read_text()); json.loads(raw)\n"
        "    read_checkpoint(1)\n"
        "class C:\n"
        "    def g(self):\n"
        "        store.read_team()\n")
    tree = ast.parse(src)
    visitor = _Visitor(_imports(tree))
    visitor.visit(tree)
    assert visitor.sites == {
        ("f", "store.read_latest_body"), ("f", "jsonl.read"),
        ("f", "jsonl.read_rows"),
        ("f", "json.load"), ("f", "json.loads"),
        ("f", "store.read_checkpoint"), ("C.g", "store.read_team")}


# ---- import DIRECTION (#1132 PR 10b) ----------------------------------------
#
# The ledger layer sits under the readers: no ledger module imports a module of
# the read, view, index or entry layers. (It may import the write layer: the
# ledgers lean on store and config, which own the paths.) `display` is a
# stdlib-only presenter that the layer table files under read; `requests` and
# `ledger` word their notes through it, which is the only crossing, listed here
# with its reason. `jsonl` and `surfaces` are stricter: leaves that import each
# other and nothing else in the package.

UPWARD = {"read", "view", "index", "entry"}
ALLOWED_UPWARD = {
    ("requests", "display"):
        "stdlib-only presenter, one wording for every channel",
    ("ledger", "display"):
        "stdlib-only presenter, one wording for every channel",
    ("requests", "marks"):
        "stdlib-only constants: the request id shape and the owed close line "
        "are spelled once, with the briefing format the parser reads back",
    ("requests", "ids"):
        "stdlib-only constant: the event id shape a pinned verdict must "
        "carry is the one `clock.new_id` mints, spelled once",
}
LEAVES = {"jsonl": {"surfaces"},
          "surfaces": set()}


class Edge(NamedTuple):
    target: str   # the dotted table key the import lands on
    lazy: bool    # inside a function body (the import runs at call time)


def _source_of(root, key):
    base = root / "daimon_briefing"
    if key == "daimon_briefing":
        return base / "__init__.py"
    rel = Path(*key.split("."))
    package = base / rel / "__init__.py"
    return package if package.exists() else base / f"{rel}.py"


def _longest_known(dotted: str, known) -> str | None:
    """The table key that is the longest dotted prefix of `dotted`."""
    parts = dotted.split(".")
    for n in range(len(parts), 0, -1):
        if ".".join(parts[:n]) in known:
            return ".".join(parts[:n])
    return None


def _walk_imports(node, in_function=False):
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.Import, ast.ImportFrom)):
            yield child, in_function
        yield from _walk_imports(child, in_function or isinstance(
            child, (ast.FunctionDef, ast.AsyncFunctionDef)))


@functools.lru_cache(maxsize=None)
def _parsed(path: str):
    return ast.parse(Path(path).read_text(encoding="utf-8"))


def import_edges(root, key, table) -> list:
    path = _source_of(root, key)
    return list(_edges(str(path), path.stat().st_mtime_ns, key,
                       frozenset(table)))


@functools.lru_cache(maxsize=None)
def _edges(path_str: str, mtime: int, key: str, known: frozenset) -> tuple:
    return tuple(_import_edges(Path(path_str), key, known))


def _import_edges(path, key, known) -> list:
    """Every import of `key` that lands on a module of `table`, resolved to its
    dotted table key (longest prefix), top-level or inside a function.

    `from . import layout` in `store/events.py` is `store.layout`; `from .. import
    high` is `high`. An import of the importer itself or of one of its own
    parent packages is not an edge between modules and is dropped.
    """
    here = [] if key == "daimon_briefing" else key.split(".")
    package = here if path.name == "__init__.py" else here[:-1]
    tree = _parsed(str(path))
    edges = []

    def land(dotted):
        target = _longest_known(dotted, known)
        if target and target != "daimon_briefing" and not (
                key == target or key.startswith(target + ".")):
            return target
        return None

    for node, lazy in _walk_imports(tree):
        candidates = []
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] == "daimon_briefing" and len(parts) > 1:
                    candidates.append(".".join(parts[1:]))
        elif node.level:
            if node.level - 1 > len(package):
                continue
            base = package[:len(package) - (node.level - 1)]
            prefix = ".".join(base + ([node.module] if node.module else []))
            for alias in node.names:
                candidates.append(f"{prefix}.{alias.name}" if prefix
                                  else alias.name)
            if node.module:
                candidates.append(prefix)
        elif (node.module or "").split(".")[0] == "daimon_briefing":
            parts = node.module.split(".")[1:]
            prefix = ".".join(parts)
            for alias in node.names:
                candidates.append(f"{prefix}.{alias.name}" if prefix
                                  else alias.name)
            if prefix:
                candidates.append(prefix)
        # a name imported from a module is one edge to that module, unless the
        # name is itself a table module (`from . import layout`)
        for dotted in candidates:
            target = land(dotted)
            if target is None:
                continue
            exact = [c for c in candidates if c in known]
            if exact and dotted not in exact:
                continue
            edges.append(Edge(target, lazy))
    return sorted(set(edges))


def _package_imports(root, key, table) -> set:
    return {e.target for e in import_edges(root, key, table)}


def _upward_crossings(layer_table, root) -> set:
    found = set()
    for rel, layer in layer_table.items():
        if layer != "ledger":
            continue
        for mod in _package_imports(root, rel, layer_table):
            if layer_table.get(mod) in UPWARD:
                found.add((rel, mod))
    return found


def test_no_ledger_module_imports_a_reader():
    assert _upward_crossings(LAYER, PLUGIN) == set(ALLOWED_UPWARD)


def test_the_direction_scan_sees_an_upward_import(tmp_path):
    (tmp_path / "daimon_briefing").mkdir()
    (tmp_path / "daimon_briefing" / "low.py").write_text(
        "def f():\n    from . import high\n")
    (tmp_path / "daimon_briefing" / "high.py").write_text("")
    table = {"low": "ledger", "high": "read"}
    assert _upward_crossings(table, tmp_path) == {("low", "high")}


def test_jsonl_and_surfaces_are_leaves():
    for rel, allowed in LEAVES.items():
        assert _package_imports(PLUGIN, rel, LAYER) == allowed, rel


# ---- the view's import direction (#1132 PR 11a) ------------------------------
#
# The view sits above the ledgers and the write layer and below every reader:
# it imports no read, index or entry module except the three listed here. The
# index locator is a leaf below it (`recall`, which sits above the view, is not
# importable from it), `display` is the stdlib-only presenter, and `briefing`
# is imported inside functions only (it imports the view at module level).
VIEW_MAY_IMPORT_ABOVE = {
    "index_locate": "read-only id locator, a leaf that imports nothing of the package",
    "display": "stdlib-only presenter, one wording for every channel",
    "briefing": "imported inside functions only; briefing imports the view at module level",
}


def _view_crossings(layer_table, root) -> set:
    found = set()
    for mod in _package_imports(root, "view", layer_table):
        if layer_table.get(mod) in UPWARD:
            found.add(mod)
    return found


def test_the_view_imports_nothing_above_it_but_the_listed_modules():
    assert _view_crossings(LAYER, PLUGIN) == set(VIEW_MAY_IMPORT_ABOVE)
    assert "recall" not in _package_imports(PLUGIN, "view", LAYER)


def test_the_briefing_import_in_the_view_is_never_at_module_level():
    tree = ast.parse((PLUGIN / "daimon_briefing/view.py").read_text(
        encoding="utf-8"))
    top = {a.name for n in tree.body if isinstance(n, ast.ImportFrom)
           and n.level == 1 and not n.module for a in n.names}
    assert "briefing" not in top
    assert "index_locate" in top


def test_the_view_scan_sees_an_upward_import(tmp_path):
    (tmp_path / "daimon_briefing").mkdir()
    (tmp_path / "daimon_briefing" / "view.py").write_text(
        "from . import recall\n")
    (tmp_path / "daimon_briefing" / "recall.py").write_text("")
    assert _view_crossings({"view": "view", "recall": "index"},
                           tmp_path) == {"recall"}


# ---- the kernel, the strata and the import graph (#1587 stage 0) --------------
#
# Two orthogonal checks on top of the layers. The layers say what a module may
# DO (read raw bytes, write a ledger, be an entry point). The strata say what it
# may DEPEND ON: a module imports only from its own stratum or a lower one, at
# the top of the file or inside a function. The kernel is the lowest stratum:
# leaf utilities every other module imports, which import nothing but each
# other. Allowlists only shrink: a row whose import is gone fails, a new
# unlisted import fails. Design: vault `Target Package Structure Design
# 2026-12-17`, sections 3 to 4.

KERNEL = frozenset("""
    authority channels clock config credential_fd daimon_home display fence
    host_mode hostgit ids index_locate invite jsonl marks multihash normalize policy
    redact schema scope serialize_log_window session_transcript shell_classify
    storage surfaces terms transcript unsafe_text""".split())

KERNEL_ALLOWLIST: dict[tuple[str, str], str] = {
    ("config", "briefing"):
        "lazy import in the one function that renders a briefing for a path "
        "config resolves (config.py:1359); moves up to where its dependencies "
        "live, or takes them as parameters (design section 7)",
    ("config", "store"):
        "same function: it asks the store for a bucket; moves up or takes the "
        "bucket as a parameter (design section 7)",
}

STRATA = ("kernel", "store", "ledger", "pipeline", "view", "briefing",
          "surface", "cli")
_STRATUM_GROUPS = {
    "kernel": KERNEL,
    "store": {"store", "buckets", "identity", "store.chunk_cache"},
    "ledger": set("""effects provenance requests refutations relations trust
        amendments checks ledger recall_telemetry transport_ledger bucket_tools
        peer_messages checks_host checks_runtime verdicts""".split()),
    "pipeline": set("""serializer configure serialize serialize.llm serialize.capture
        serialize.carry serialize.scoring serialize.field_table
        serialize.tool_context serialize.harvest serialize.importer serialize.heal serialize.heal_host
        serialize.serialize_liveness serialize.grounding machine_status
        forget privacy ledger_repair ledger_census""".split()),
    "view": {"view"},
    "briefing": set("""recall recipient_hint refutation_guard peer_reports
        pending checks_sync briefing briefing.rulings briefing.panels anchor focus handoff inspector receipts
        worldcheck loops_read loops checks_read""".split()),
    "surface": set("""effects_commit render render.stats render.status render.verbs mcp mcp.server mcp.tools
        hosts hosts.codex_hooks hosts.kimi_hooks hosts.antigravity_hooks
        hosts.host_detect hosts.host_mcp_caps hosts.host_caps hosts.skill_install
        hosts.skill_content hosts.skill_targets hosts.hooks""".split()),
}
# The facades re-export or glue everything: they import any stratum and no
# stratum rule applies to what imports them.
_FACADES = {"api", "daimon_briefing", "_docgen", "testing"}


def _stratum_of(key: str):
    if key in _FACADES:
        return None
    if key == "cli" or key.startswith("cli."):
        return "cli"
    for name, members in _STRATUM_GROUPS.items():
        if key in members:
            return name
    return "<unassigned>"


STRATUM: dict[str, str | None] = {key: _stratum_of(key) for key in LAYER}

STRATUM_ALLOWLIST: dict[tuple[str, str], str] = {
    ("briefing", "effects_commit"):
        "legitimate: a read commits its Effects after its output; "
        "effects_commit is the entry that does it (lazy)",
    ("recall", "effects_commit"):
        "legitimate: same commit-after-output step as briefing (lazy)",
    ("config", "briefing"):
        "the kernel exception above (lazy); cut in design section 7",
    ("config", "store"):
        "the kernel exception above (lazy); cut in design section 7",
    ("privacy", "recall"):
        "legitimate: the residue audit must see the recall index to prove a "
        "forget reached it (lazy)",
    ("privacy", "view"):
        "legitimate: the residue audit reads through the view (lazy)",
    ("refutations", "checks_sync"):
        "lazy: a ruling regenerates the armed checks; one reasoned row or "
        "inverted, before forget/ (PR 12)",
    ("store", "briefing"):
        "lazy (store/__init__.py:1430): the store must not know the briefing; the "
        "function moves to the layer that owns its dependencies, before "
        "store/ is peeled (PR 11d)",
    ("store", "ledger_census"):
        "lazy (store/__init__.py:393): invert so the census caller passes what it "
        "needs, before forget/ (PR 12)",
    ("store", "receipts"):
        "top level: receipts is split into mint (below store) and verify "
        "(above) before store/ is peeled (PR 11)",
    ("store", "refutations"):
        "lazy: the store reads a ruling; passed in or moved up, before "
        "store/ is peeled (PR 11d)",
    ("transport_ledger", "ledger_repair"):
        "top level: the repair is passed in, before forget/ (PR 12)",
    ("view", "briefing"):
        "lazy and documented above: briefing imports the view at module "
        "level, so the view reaches it inside functions only",
    ("effects_commit", "cli"):
        "lazy: commits usage and seen-state through the CLI's private "
        "writers (`_note_usage`, `_save_seen`); the design scan did not "
        "cover cli, and the writers move below cli before hosts/ and mcp/ "
        "are peeled",
    ("hosts.host_detect", "cli"):
        "lazy: reads the CLI's hook host table and status report; the table "
        "moves below cli before hosts/ (PR 1)",
    ("mcp.tools", "cli"):
        "lazy: three payload builders still live in cli (`status_payload`, "
        "`projects_listing`, `loops_lists_project`); they move below cli "
        "before mcp/ (PR 2)",
    ("serializer", "cli"):
        "lazy: counts usage through `cli._note_usage`; the counter moves "
        "below cli before serialize/ (PR 9)",
}

# Every module that can sit in a top-level import cycle today. PR 5 cut the
# last one (store and field_table no longer import serializer); the set is
# empty and a new top-level cycle is never added.
TOP_LEVEL_CYCLE_MODULES: set[str] = set()

# The one strongly connected component over every import, lazy ones included:
# how many module families are in it and how many lazy edges sit inside it. A
# family is the first part of the dotted name (`render`, `render.status` and
# `render.verbs` are one family, `hosts.*` is one). Splitting a member into a
# package leaves the family count unchanged; a new top-level module joining
# the component raises it and fails the test. Both numbers only go down.
# The edge count still sees every new lazy import into the component.
# 54 since `machine_status` (#1414): `cli.status` imports it and it reads
# `config.tenant_scoped`, so it sits between two members. No new lazy edge.
# 49 since the pipeline parts became one family, `serialize` (#1587). No edge was
# cut: the count fell because members now share a family.
# 47 since heal, heal_host and serialize_liveness joined it, again grouping only.
LAZY_CYCLE_FAMILIES = 47
# 48 since the rulings read left `briefing`: `briefing.rulings.ruling_lines`
# keeps its own lazy `from .. import view` (the mask over refutation rows), so
# the one briefing -> view lazy edge is now two nodes with the same target. No
# new dependency, one more edge between nodes.
# 49 since the request panels left `briefing` the same way:
# `briefing.panels._masked_rows` keeps its own lazy `from .. import view`.
# 48 since the single heal's plan moved to `heal`, which already imports
# `ledger`: `ledger` no longer imports `heal`.
LAZY_CYCLE_EDGES = 48

# Entry modules live in these packages and in the listed top-level files.
ENTRY_PACKAGES = ("cli", "mcp")
ENTRY_TOP_LEVEL = {"daimon_briefing", "effects_commit", "_docgen"}


def kernel_crossings(table, root, kernel) -> set:
    found = set()
    for key in table:
        if key not in kernel:
            continue
        for edge in import_edges(root, key, table):
            if edge.target not in kernel:
                found.add((key, edge.target))
    return found


def stratum_violations(table, root, strata) -> set:
    """(importer, imported) pairs where the imported module is in a higher
    stratum. A module with no stratum (a facade) is exempt on both sides."""
    rank = {name: i for i, name in enumerate(STRATA)}
    found = set()
    for key in table:
        if strata.get(key) is None:
            continue
        for edge in import_edges(root, key, table):
            target = strata.get(edge.target)
            if target is not None and rank[target] > rank[strata[key]]:
                found.add((key, edge.target))
    return found


def _package_dirs(root):
    base = root / "daimon_briefing"
    dirs = set()
    for path in base.rglob("*.py"):
        parts = path.relative_to(base).parts[:-1]
        if not parts or "_hooks" in parts or "__pycache__" in parts:
            continue
        for n in range(1, len(parts) + 1):
            dirs.add(".".join(parts[:n]))
    return dirs


def packages_without_init(root, table) -> set:
    """P1: a package directory with no `__init__.py` file or no table row."""
    return {pkg for pkg in _package_dirs(root)
            if pkg not in table
            or not (root / "daimon_briefing" / Path(*pkg.split(".")) /
                    "__init__.py").exists()}


def misplaced_entries(table, top_level) -> set:
    """P2: an `entry` module outside the entry packages and the listed files."""
    return {key for key, layer in table.items()
            if layer == "entry" and key not in top_level
            and key.split(".")[0] not in ENTRY_PACKAGES}


def _components(graph):
    """Strongly connected components of size above one, as sets."""
    index, low, stack, on, out = {}, {}, [], set(), []

    def visit(v):
        index[v] = low[v] = len(index)
        stack.append(v)
        on.add(v)
        for w in sorted(graph.get(v, ())):
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = set()
            while True:
                w = stack.pop()
                on.discard(w)
                comp.add(w)
                if w == v:
                    break
            if len(comp) > 1:
                out.append(comp)

    for v in sorted(graph):
        if v not in index:
            visit(v)
    return sorted(out, key=min)


def _graph(table, root, lazy):
    return {key: {e.target for e in import_edges(root, key, table)
                  if lazy or not e.lazy} for key in table}


def import_cycles(table, root, lazy=False) -> list:
    """The import cycles of the package: strongly connected components over
    top-level imports, or over every import with `lazy=True`."""
    return _components(_graph(table, root, lazy))


def cycle_families(members) -> set:
    """The families of a set of module keys: the first dotted segment, so a
    module split into a package stays one family."""
    return {key.split(".")[0] for key in members}


def package_cycles(table, root) -> dict:
    """P3: {package: modules in an import cycle inside it}, every import
    counted. A package is acyclic at module level."""
    graph = _graph(table, root, lazy=True)
    found: dict[str, set] = {}
    for pkg in {k.split(".")[0] for k in table if "." in k}:
        members = {k for k in table if k.split(".")[0] == pkg}
        inner = {k: graph[k] & members for k in members}
        for comp in _components(inner):
            found.setdefault(pkg, set()).update(comp)
    return found


def _init_has_logic(path) -> bool:
    """True when a package `__init__` holds more than imports, a docstring and
    `__all__` (so importing any submodule runs that logic first)."""
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)):
            continue
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id == "__all__"):
            continue
        return True
    return False


def kernel_under_logic_init(table, root, kernel) -> set:
    """P4: a kernel module whose package `__init__` holds logic. Importing the
    leaf would run that logic first, so the leaf would not be a leaf."""
    found = set()
    for key in kernel:
        parts = key.split(".")
        for n in range(1, len(parts)):
            package = ".".join(parts[:n])
            if package in table and _init_has_logic(
                    _source_of(root, package)):
                found.add(key)
    return found


# ---- dotted keys, relative-import resolution, primitive owners (#1587 stage 0) --

def _tree(root, files):
    """Write a synthetic `daimon_briefing` tree: {relative path: source}."""
    for rel, src in files.items():
        path = root / "daimon_briefing" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(src)


def test_the_dotted_name_follows_the_path_shape():
    assert dotted_name("daimon_briefing/store.py") == "store"
    assert dotted_name("daimon_briefing/store/__init__.py") == "store"
    assert dotted_name("daimon_briefing/store/layout.py") == "store.layout"
    assert dotted_name("daimon_briefing/cli/status.py") == "cli.status"
    assert dotted_name("daimon_briefing/__init__.py") == "daimon_briefing"


def test_the_table_is_keyed_by_the_dotted_names_of_the_modules():
    assert set(dotted_modules()) == set(LAYER)
    assert all("/" not in key and not key.endswith(".py") for key in LAYER)


def test_a_relative_import_inside_a_subpackage_resolves_to_its_dotted_name(
        tmp_path):
    """Anti-vacuity: `from . import layout` inside `store/` is `store.layout`
    and `from .. import high` is the top-level `high`; the old first-name scan
    saw neither."""
    _tree(tmp_path, {
        "__init__.py": "",
        "high.py": "",
        "store/__init__.py": "",
        "store/layout.py": "",
        "store/events.py": (
            "from . import layout\n"
            "from .. import high\n"
            "def f():\n"
            "    from ..high import thing\n"
            "    from .layout import helper\n"),
    })
    table = {"daimon_briefing": "entry", "high": "read", "store": "write",
             "store.layout": "write", "store.events": "write"}
    found = {(e.target, e.lazy) for e in
             import_edges(tmp_path, "store.events", table)}
    assert found == {("store.layout", False), ("high", False),
                     ("high", True), ("store.layout", True)}


def test_an_upward_relative_import_inside_a_subpackage_is_caught(tmp_path):
    """The direction scan must not go blind once a package exists."""
    _tree(tmp_path, {
        "__init__.py": "",
        "high.py": "",
        "pkg/__init__.py": "",
        "pkg/low.py": "from .. import high\n",
    })
    table = {"daimon_briefing": "entry", "high": "read", "pkg": "ledger",
             "pkg.low": "ledger"}
    assert _upward_crossings(table, tmp_path) == {("pkg.low", "high")}


def test_an_absolute_import_maps_to_the_longest_known_prefix(tmp_path):
    _tree(tmp_path, {
        "__init__.py": "",
        "store/__init__.py": "",
        "store/layout.py": "",
        "user.py": ("from daimon_briefing.store.layout import path_for\n"
                    "from daimon_briefing.store import read_meta\n"
                    "import daimon_briefing.store.layout\n"),
    })
    table = {"daimon_briefing": "entry", "store": "write",
             "store.layout": "write", "user": "read"}
    targets = {e.target for e in import_edges(tmp_path, "user", table)}
    assert targets == {"store.layout", "store"}


def test_the_primitive_owners_come_from_the_dotted_names():
    assert primitive_owners({"store": "write", "jsonl": "ledger"}) == {"store"}
    assert primitive_owners({"store": "write", "store.checkpoint": "write",
                             "store.layout": "write"}) == {
        "store", "checkpoint", "layout"}


def test_a_primitive_called_through_a_store_submodule_is_a_raw_read():
    src = ("from .store.checkpoint import read_checkpoint\n"
           "def f():\n"
           "    checkpoint.read_latest_body()\n"
           "    read_checkpoint(1)\n")
    tree = ast.parse(src)
    owners = primitive_owners({"store": "write", "store.checkpoint": "write"})
    visitor = _Visitor(_imports(tree, owners), owners)
    visitor.visit(tree)
    assert visitor.sites == {("f", "store.read_latest_body"),
                             ("f", "store.read_checkpoint")}


# ---- kernel, stratum, package and cycle rules (#1587 stage 0) -----------------

def test_a_kernel_module_importing_a_non_kernel_module_is_caught(tmp_path):
    """Anti-vacuity: the kernel rule sees both a top-level and a lazy import."""
    _tree(tmp_path, {
        "__init__.py": "",
        "leaf.py": "import json\nfrom . import other\n",
        "lazy_leaf.py": "def f():\n    from . import other\n",
        "clean.py": "from . import leaf\n",
        "other.py": "",
    })
    table = {"daimon_briefing": "entry", "leaf": "write", "lazy_leaf": "write",
             "clean": "write", "other": "write"}
    kernel = {"leaf", "lazy_leaf", "clean"}
    assert kernel_crossings(table, tmp_path, kernel) == {
        ("leaf", "other"), ("lazy_leaf", "other")}


def test_the_real_kernel_imports_only_the_kernel_but_the_listed_edges():
    assert kernel_crossings(LAYER, PLUGIN, KERNEL) == set(KERNEL_ALLOWLIST)
    assert KERNEL <= set(LAYER)
    assert all(reason.strip() for reason in KERNEL_ALLOWLIST.values())


def test_the_stratum_rule_catches_an_upward_import_top_level_and_lazy(tmp_path):
    _tree(tmp_path, {
        "__init__.py": "",
        "low.py": "from . import high\n",
        "low_lazy.py": "def f():\n    from . import high\n",
        "high.py": "from . import low\n",
        "api.py": "from . import low\n",
    })
    table = {"daimon_briefing": "entry", "low": "ledger", "low_lazy": "ledger",
             "high": "read", "api": "view"}
    strata = {"low": "ledger", "low_lazy": "ledger", "high": "view",
              "api": None}
    assert stratum_violations(table, tmp_path, strata) == {
        ("low", "high"), ("low_lazy", "high")}


def test_the_real_tree_has_exactly_the_listed_stratum_violations():
    assert set(STRATUM) == set(LAYER), (
        "every module needs a stratum: "
        f"{sorted(set(LAYER) ^ set(STRATUM))}")
    assert stratum_violations(LAYER, PLUGIN, STRATUM) == set(
        STRATUM_ALLOWLIST), (
        "the stratum allowlist only shrinks: delete a row when its import is "
        "cut, and never add one")
    assert all(reason.strip() for reason in STRATUM_ALLOWLIST.values())
    assert set(STRATUM.values()) - {None} <= set(STRATA)


def test_a_package_without_an_init_row_is_caught(tmp_path):
    _tree(tmp_path, {"__init__.py": "", "pkg/inner.py": "",
                     "ok/__init__.py": "", "ok/inner.py": ""})
    table = {"daimon_briefing": "entry", "pkg.inner": "write", "ok": "write",
             "ok.inner": "write"}
    assert packages_without_init(tmp_path, table) == {"pkg"}
    table["pkg"] = "write"
    assert packages_without_init(tmp_path, table) == {"pkg"}  # row, no file
    (tmp_path / "daimon_briefing" / "pkg" / "__init__.py").write_text("")
    assert packages_without_init(tmp_path, table) == set()


def test_the_real_packages_each_have_an_init_and_a_row():
    assert packages_without_init(PLUGIN, LAYER) == set()


def test_an_entry_module_outside_the_entry_packages_is_caught():
    table = {"daimon_briefing": "entry", "cli": "entry", "cli.x": "entry",
             "mcp": "read", "mcp.server": "entry", "store": "write",
             "store.cmd": "entry", "api": "view"}
    assert misplaced_entries(table, {"daimon_briefing"}) == {"store.cmd"}


def test_the_real_entry_modules_live_where_the_design_allows():
    assert misplaced_entries(LAYER, ENTRY_TOP_LEVEL) == set()
    assert {k for k in ENTRY_TOP_LEVEL} <= {k for k, v in LAYER.items()
                                            if v == "entry"}


def test_a_cycle_inside_a_package_is_caught(tmp_path):
    _tree(tmp_path, {
        "__init__.py": "",
        "pkg/__init__.py": "",
        "pkg/a.py": "from . import b\n",
        "pkg/b.py": "from . import a\n",
        "pkg/c.py": "from . import a\n",
    })
    table = {"daimon_briefing": "entry", "pkg": "write", "pkg.a": "write",
             "pkg.b": "write", "pkg.c": "write"}
    assert package_cycles(table, tmp_path) == {"pkg": {"pkg.a", "pkg.b"}}


def test_no_real_package_has_an_import_cycle_inside_it():
    assert package_cycles(LAYER, PLUGIN) == {}


def test_a_kernel_module_under_a_package_with_logic_in_its_init_is_caught(
        tmp_path):
    _tree(tmp_path, {
        "__init__.py": "",
        "pkg/__init__.py": "def helper():\n    return 1\n",
        "pkg/leaf.py": "",
        "facade/__init__.py": "from .leaf import x as x\n__all__ = ['x']\n",
        "facade/leaf.py": "",
    })
    table = {"daimon_briefing": "entry", "pkg": "write", "pkg.leaf": "write",
             "facade": "write", "facade.leaf": "write"}
    assert kernel_under_logic_init(table, tmp_path, {"pkg.leaf",
                                                    "facade.leaf"}) == {
        "pkg.leaf"}


def test_the_real_kernel_never_lives_under_a_package_with_logic():
    assert kernel_under_logic_init(LAYER, PLUGIN, KERNEL) == set()


def test_a_top_level_import_cycle_is_found_and_a_lazy_one_is_not(tmp_path):
    _tree(tmp_path, {
        "__init__.py": "",
        "a.py": "from . import b\n",
        "b.py": "from . import c\n",
        "c.py": "from . import a\n",
        "x.py": "from . import y\n",
        "y.py": "def f():\n    from . import x\n",
    })
    table = {"daimon_briefing": "entry", "a": "write", "b": "write",
             "c": "write", "x": "write", "y": "write"}
    assert import_cycles(table, tmp_path) == [{"a", "b", "c"}]
    assert import_cycles(table, tmp_path, lazy=True) == [{"a", "b", "c"},
                                                          {"x", "y"}]


def test_the_top_level_import_cycles_are_exactly_the_listed_set():
    found = set().union(*import_cycles(LAYER, PLUGIN), set())
    assert found == TOP_LEVEL_CYCLE_MODULES, (
        "the top-level cycle set only shrinks: remove a module once its cycle "
        "is cut; a new cycle is never added here")
    assert len(import_cycles(LAYER, PLUGIN)) <= 1


def test_the_lazy_import_cycles_do_not_grow():
    """Imports inside functions hide most of the cycles. The number of families in the
    one strongly connected component over every import, and the number of lazy
    edges inside it, may only go down; lower the numbers when you cut one."""
    components = import_cycles(LAYER, PLUGIN, lazy=True)
    assert len(components) == 1
    members = components[0]
    inside = sum(1 for key in LAYER
                 for e in import_edges(PLUGIN, key, LAYER)
                 if e.lazy and key in members and e.target in members)
    assert (len(cycle_families(members)), inside) == (LAZY_CYCLE_FAMILIES,
                                                      LAZY_CYCLE_EDGES)


_RING = {"__init__.py": "", "a.py": "from . import b\n", "b.py": "from . import a\n"}


def test_splitting_a_cycle_member_into_a_package_keeps_the_family_count(
        tmp_path):
    flat = tmp_path / "flat"
    _tree(flat, _RING)
    table = {"daimon_briefing": "entry", "a": "write", "b": "write"}
    before = import_cycles(table, flat, lazy=True)
    assert before == [{"a", "b"}]

    split = tmp_path / "split"
    _tree(split, {"__init__.py": "", "a/__init__.py": "",
                  "a/one.py": "from .. import b\n",
                  "a/two.py": "from .. import b\n",
                  "b.py": "from .a import one, two\n"})
    table = {"daimon_briefing": "entry", "a": "write", "a.one": "write",
             "a.two": "write", "b": "write"}
    after = import_cycles(table, split, lazy=True)
    assert len(after) == 1 and len(after[0]) > len(before[0])
    assert cycle_families(after[0]) == cycle_families(before[0]) == {"a", "b"}


def test_a_new_top_level_module_joining_the_cycle_raises_the_family_count(
        tmp_path):
    _tree(tmp_path, {"__init__.py": "", "a.py": "from . import b, c\n",
                     "b.py": "from . import a\n", "c.py": "from . import a\n"})
    table = {"daimon_briefing": "entry", "a": "write", "b": "write",
             "c": "write"}
    (members,) = import_cycles(table, tmp_path, lazy=True)
    assert len(cycle_families(members)) == 3


# ---- the forget path does not depend on the LLM pipeline (#1587 stage 4b) ----

def _step_modules():
    from daimon_briefing import surfaces
    return {step.fn.rpartition(".")[0]
            for surface in surfaces.SURFACES for step in surface.steps}


PIPELINE_MODULES = {"serialize.llm", "configure", "serialize.field_table",
                    "serializer", "cli"}


def test_no_forget_step_names_the_serializer():
    """Forget deletes the chunk cache; it must not reach for that cache through
    the module that runs the LLM pipeline."""
    assert "serializer" not in _step_modules()
    assert "store.chunk_cache" in _step_modules()


def test_the_chunk_cache_storage_imports_no_pipeline_module():
    """`store.chunk_cache` is what the forget step runs. It only knows where
    the cache lives; the key, the receipt check and the shape check stay in the
    serializer. Top level or lazy, it imports none of the pipeline."""
    targets = {e.target for e in import_edges(PLUGIN, "store.chunk_cache", LAYER)}
    assert targets.isdisjoint(PIPELINE_MODULES), sorted(targets)
    assert STRATUM["store.chunk_cache"] == "store"


def test_the_forget_step_resolves_to_the_function_serializer_re_exports():
    from daimon_briefing import forget, serializer
    from daimon_briefing.store import chunk_cache
    resolved = forget._resolve("store.chunk_cache.purge_chunk_cache")
    assert resolved is chunk_cache.purge_chunk_cache
    assert serializer.purge_chunk_cache is chunk_cache.purge_chunk_cache
