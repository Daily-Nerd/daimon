"""D1 census: where the peers ledger may be read, and where remote prose may go.

By AST, so a new reader fails here and not in the field. R1: no request-fold
input opens the transport ledger, so a received message can never move request
state. R7: the two renderers that print remote prose are called from the two
human verbs and nowhere else, each with `human=` set from the terminal
observation. The transport ledger writes only its own file."""
import ast
from pathlib import Path

import daimon_briefing

PKG = Path(daimon_briefing.__file__).parent
READERS = {"transport_ledger", "peer_reports"}
# Modules that may name either: the owner, the fold, and the surfaces that
# show what was taken or held.
ALLOWED = {
    "transport_ledger.py", "peer_reports.py", "ledger_repair.py",
    "briefing/__init__.py", "mcp/tools.py", "api.py", "cli/__init__.py",
    "cli/request.py", "cli/status.py", "cli/transport_cmd.py",
    "surfaces.py", "privacy.py",
}
FOLD_INPUTS = ("requests.py", "pending.py", "view.py", "store/__init__.py",
               "refutations.py", "trust.py", "amendments.py", "relations.py",
               "buckets.py", "forget.py", "recall.py",
               "serialize/capture.py", "serializer.py", "ledger.py")


def _modules():
    for path in sorted(PKG.rglob("*.py")):
        rel = path.relative_to(PKG).as_posix()
        if rel.startswith(("_hooks/", "_skills/")):
            continue
        yield rel, ast.parse(path.read_text(encoding="utf-8"))


def _names(tree) -> set:
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            found |= {a.name for a in node.names}
            if node.module:
                found |= set(node.module.split("."))
        elif isinstance(node, ast.Import):
            found |= {part for a in node.names for part in a.name.split(".")}
        elif isinstance(node, ast.Attribute):
            found.add(node.attr)
        elif isinstance(node, ast.Name):
            found.add(node.id)
    return found


def test_only_the_named_modules_touch_the_transport_ledger_or_its_fold():
    users = {rel for rel, tree in _modules() if _names(tree) & READERS}
    assert users <= ALLOWED, sorted(users - ALLOWED)
    assert {"briefing/__init__.py", "mcp/tools.py", "api.py", "cli/status.py",
            "cli/request.py", "cli/transport_cmd.py"} <= users


def test_no_request_fold_input_opens_a_path_under_the_peers_directory():
    """R1: a request's state is folded from bucket ledgers only. A module that
    names the peers ledger, its identity or its directory is a way for a
    received row to move a request, so none of the fold inputs may."""
    needles = (".peers", "peers-inbound", "inbound.jsonl", "machine_ledger_path",
               "transport_ledger", "peer_reports")
    # a fold input that moved must fail here, not drop out of the loop
    missing = [rel for rel in FOLD_INPUTS if not (PKG / rel).is_file()]
    assert not missing, missing
    for rel in FOLD_INPUTS:
        source = (PKG / rel).read_text(encoding="utf-8")
        for needle in needles:
            assert needle not in source, f"{rel} names {needle}"


def _calls(tree, owner, names):
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == owner and node.func.attr in names):
            yield node


def test_remote_prose_leaves_only_by_the_two_human_verbs_and_the_gated_host_api():
    """R7, widened by the owner on 2026-12-08: remote prose reaches
    (a) a person at a terminal through the two CLI verbs, and (b) a host
    through `received_request_text`, the one programmatic exit, which takes a
    declared `act` and leaves a durable read receipt before returning. Exactly
    these three exits exist: a fourth is a new decision, not a drive-by."""
    sites = set()
    for rel, tree in _modules():
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef):
                continue
            for call in _calls(fn, "peer_reports", {"list_lines",
                                                    "show_lines"}):
                kws = {k.arg: k.value for k in call.keywords}
                assert "human" in kws, f"{rel}:{call.lineno}: no human="
                value = ast.unparse(kws["human"])
                assert value == "_observe.attended()", (rel, value)
                sites.add((rel, fn.name))
    assert sites == {("cli/request.py", "_cmd_request_peer_list"),
                     ("cli/request.py", "_cmd_request_peer_show")}


def test_the_one_programmatic_prose_exit_is_received_request_text():
    """Inside the peers fold's module, the functions that read a report's
    prose are the two renderers' helpers (reached only from the two human
    verbs, above) and the host exit. No other module of the package calls the
    host exit; `api` only re-exports it."""
    readers = set()
    for fn in ast.parse((PKG / "peer_reports.py").read_text()).body:
        if isinstance(fn, ast.FunctionDef) and any(
                isinstance(n, ast.Attribute) and n.attr == "prose"
                and isinstance(n.ctx, ast.Load) for n in ast.walk(fn)):
            readers.add(fn.name)
    assert readers == {"_report_lines", "_title", "_opening_of",
                       "received_request_text"}, readers
    for rel, tree in _modules():
        if rel in ("peer_reports.py", "api.py"):
            continue
        for node in ast.walk(tree):
            name = (node.attr if isinstance(node, ast.Attribute)
                    else node.id if isinstance(node, ast.Name) else "")
            assert name != "received_request_text", rel


def test_the_transport_ledger_reads_only_the_forget_set_and_its_completeness_from_the_store():
    tree = dict(_modules())["transport_ledger.py"]
    used = {n.attr for n in ast.walk(tree)
            if isinstance(n, ast.Attribute)
            and isinstance(n.value, ast.Name) and n.value.id == "store"}
    assert used == {"all_forgotten_content_keys", "forgotten_incomplete"}


def test_every_write_of_the_transport_ledger_says_it_is_durable():
    tree = dict(_modules())["transport_ledger.py"]
    writes = [c for c in ast.walk(tree) if isinstance(c, ast.Call)
              and isinstance(c.func, ast.Attribute)
              and isinstance(c.func.value, ast.Name)
              and c.func.value.id == "jsonl"
              and c.func.attr in {"append", "append_lines", "replace",
                                  "rewrite"}]
    # ingest, the forget/repair rewrite, and the read receipt (R7, 2026-12-08).
    assert len(writes) == 3
    for call in writes:
        assert "durable" in {k.arg for k in call.keywords}, call.lineno
