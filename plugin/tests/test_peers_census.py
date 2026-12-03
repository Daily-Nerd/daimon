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
    "briefing.py", "mcp_tools.py", "api.py", "cli/__init__.py",
    "cli/request.py", "cli/status.py", "cli/transport_cmd.py",
    "surfaces.py",
}
FOLD_INPUTS = ("requests.py", "pending.py", "view.py", "store.py",
               "refutations.py", "trust.py", "amendments.py", "relations.py",
               "buckets.py", "forget.py", "privacy.py", "recall.py",
               "capture.py", "serializer.py", "ledger.py")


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
    assert {"briefing.py", "mcp_tools.py", "api.py", "cli/status.py",
            "cli/request.py", "cli/transport_cmd.py"} <= users


def test_no_request_fold_input_opens_a_path_under_the_peers_directory():
    """R1: a request's state is folded from bucket ledgers only. A module that
    names the peers ledger, its identity or its directory is a way for a
    received row to move a request, so none of the fold inputs may."""
    needles = (".peers", "peers-inbound", "inbound.jsonl", "machine_ledger_path",
               "transport_ledger", "peer_reports")
    for rel, tree in _modules():
        if rel not in FOLD_INPUTS:
            continue
        source = (PKG / rel).read_text(encoding="utf-8")
        for needle in needles:
            assert needle not in source, f"{rel} names {needle}"


def _calls(tree, owner, names):
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == owner and node.func.attr in names):
            yield node


def test_remote_prose_is_rendered_only_by_the_two_human_verbs():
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
    assert len(writes) == 2
    for call in writes:
        assert "durable" in {k.arg for k in call.keywords}, call.lineno
