"""#1582: a patch target must be DEFINED in the module it patches.

`monkeypatch.setattr(mod, "name", fake)` succeeds when `mod` merely re-exports
`name`, but code in the defining module keeps calling the real function, so
the test stays green and stops testing anything. This guard scans every test
file and fails when a patch target on a daimon_briefing module is a re-export.
"""
from __future__ import annotations

import ast
import functools
import importlib
import importlib.util
import inspect
import sys
import textwrap
import types
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = "daimon_briefing"
TESTS_DIR = Path(__file__).parent

# Targets the scanner cannot resolve (dynamic expressions, names that do not
# exist yet and are set with raising=False, aliases bound by assignment).
# Pinned so silent growth is visible: bump it only on purpose.
PINNED_SKIPPED = 24

_FACADE = ("cli/__init__.py is the call-time facade: submodules read "
           "`_cli.<name>`, so patching it there is how every caller sees it")
_OWN = "the module's own code reads this imported name from its globals"

# "module.name" -> (max patch sites, reason, must be read by production code).
# Re-exports that tests patch on purpose because production code looks the
# name up THROUGH that module at call time. Anything not listed here and not
# defined in the patched module fails; a listed name must still be re-exported,
# may not gain sites, and (unless the flag is False) must still be read through
# the patched module, so a facade that stops being read cannot hide a dead patch.
KNOWN_REEXPORT_PATCHES: dict[str, tuple[int, str, bool]] = {
    "daimon_briefing.api.queue": (
        1, "contract test replaces the api attribute to prove the pin trips",
        False),
    "daimon_briefing.briefing.GREETING": (1, _OWN, True),
    "daimon_briefing.cli._append_retry_log": (6, _FACADE, True),
    "daimon_briefing.cli._chat": (152, _FACADE, True),
    "daimon_briefing.cli._cmd_heal": (3, _FACADE, True),
    "daimon_briefing.cli._cmd_resolve": (1, _FACADE, True),
    "daimon_briefing.cli._heal_plan": (8, _FACADE, True),
    "daimon_briefing.cli._heal_plan_all": (1, _FACADE, True),
    "daimon_briefing.cli._hooks_status_report": (2, _FACADE, True),
    "daimon_briefing.cli._plugin_drift_present": (1, _FACADE, True),
    "daimon_briefing.cli._run_serialize": (13, _FACADE, True),
    "daimon_briefing.cli._save_seen": (1, _FACADE, True),
    "daimon_briefing.cli._save_seen_atomic": (1, _FACADE, True),
    "daimon_briefing.cli._write_worldcheck_ledger": (10, _FACADE, True),
    "daimon_briefing.cli._write_worldcheck_outcomes": (4, _FACADE, True),
    "daimon_briefing.cli.inject.is_machine_prompt": (1, _OWN, True),
    "daimon_briefing.cli.projects_rows": (1, _FACADE, True),
    "daimon_briefing.cli.ruling._layer_overcap_warning": (1, _OWN, True),
    "daimon_briefing.cli.serialize._append_serialize_log": (1, _OWN, True),
    "daimon_briefing.config.inherited_credential": (8, _OWN, True),
    "daimon_briefing.hooks._chat": (47, _OWN, True),
    "daimon_briefing.refutations.signable_problem": (1, _OWN, True),
}



@dataclass(frozen=True)  # hashable: problem() is memoized
class Target:
    module: str
    name: str
    file: str
    line: int


def _const_str(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _in_root(modname, root):
    return modname == root or modname.startswith(root + ".")


def _try_import(modname):
    try:
        return importlib.import_module(modname)
    except Exception:
        return None


def _bind_import(child, scope, root, pkg):
    """Record what an import statement binds in `scope`.

    A value of None means "bound to something that is not a module of ROOT",
    which shadows an outer binding of the same name.
    """
    if isinstance(child, ast.Import):
        for a in child.names:
            if not _in_root(a.name, root):
                scope[a.asname or a.name.split(".")[0]] = None
            elif a.asname:
                scope[a.asname] = _try_import(a.name)
            else:
                _try_import(a.name)
                scope[a.name.split(".")[0]] = _try_import(a.name.split(".")[0])
        return
    src = child.module
    if child.level and pkg:
        up = pkg.split(".")[: len(pkg.split(".")) - (child.level - 1)]
        src = ".".join(up + ([child.module] if child.module else []))
    if (child.level == 0 or pkg) and src and _in_root(src, root):
        base = _try_import(src)
        for a in child.names:
            sub = _try_import(f"{src}.{a.name}")
            if sub is None and base is not None:
                attr = getattr(base, a.name, None)
                sub = attr if (isinstance(attr, types.ModuleType)
                               and _in_root(attr.__name__, root)) else None
            scope[a.asname or a.name] = sub
    else:
        for a in child.names:
            scope[a.asname or a.name] = None


def _resolve_module(expr, scopes, root=ROOT):
    """Resolve an attribute chain to a daimon module, or None."""
    if isinstance(expr, ast.Name):
        for sc in reversed(scopes):
            if expr.id in sc:
                return sc[expr.id]
        return None
    if isinstance(expr, ast.Attribute):
        base = _resolve_module(expr.value, scopes)
        if base is None:
            return None
        sub = getattr(base, expr.attr, None)
        if isinstance(sub, types.ModuleType) and _in_root(sub.__name__, ROOT):
            return sub
        return None
    return None


def _is_foreign_module(expr, scopes):
    """True for `<root module>.<chain>` that is a module outside ROOT
    (`llm.shutil`): patching it is not a daimon_briefing patch target."""
    if not isinstance(expr, ast.Attribute):
        return False
    base = expr.value
    mod = _resolve_module(base, scopes)
    if mod is None:
        return _is_foreign_module(base, scopes)
    sub = getattr(mod, expr.attr, None)
    return isinstance(sub, types.ModuleType) and not _in_root(sub.__name__, ROOT)


def _touches_root(expr, scopes):
    """True when the chain's leftmost name is a ROOT module binding."""
    while isinstance(expr, ast.Attribute):
        expr = expr.value
    if isinstance(expr, ast.Name):
        for sc in reversed(scopes):
            if expr.id in sc:
                return sc[expr.id] is not None
    return False


def _split_dotted(path, root):
    """'daimon_briefing.a.b.name' -> (module 'daimon_briefing.a.b', 'name')."""
    parts = path.split(".")
    for i in range(len(parts) - 1, 0, -1):
        mod = ".".join(parts[:i])
        if _in_root(mod, root) and _try_import(mod) is not None:
            return mod, parts[i]
    return None


def _raising_false(call):
    for kw in call.keywords:
        if kw.arg == "raising" and isinstance(kw.value, ast.Constant) \
                and kw.value.value is False:
            return True
    return False


def _patch_call_kind(call):
    f = call.func
    if not isinstance(f, ast.Attribute) and not isinstance(f, ast.Name):
        return None
    if isinstance(f, ast.Attribute):
        if f.attr == "setattr":
            return "setattr"
        if f.attr == "object" and isinstance(f.value, (ast.Name, ast.Attribute)):
            inner = f.value
            name = inner.id if isinstance(inner, ast.Name) else inner.attr
            return "patch.object" if name == "patch" else None
        if f.attr == "patch":
            return "patch"
        return None
    return "patch" if f.id == "patch" else None


def walk_scoped(tree, root, visit, pkg=None):
    """Call visit(node, scopes) for every node, in one pass, with the import
    bindings of the module and of each enclosing function in scope."""
    imports = (ast.Import, ast.ImportFrom)
    funcs = (ast.FunctionDef, ast.AsyncFunctionDef)

    def walk(node, scopes):
        for child in ast.iter_child_nodes(node):
            kind = type(child)
            if kind in imports:
                _bind_import(child, scopes[-1], root, pkg)
            elif kind in funcs:
                visit(child, scopes)
                walk(child, scopes + [{}])
                continue
            visit(child, scopes)
            walk(child, scopes)

    walk(tree, [{}])


def scan_source(source, filename, root=ROOT):
    """Return (targets, skipped) for one test source."""
    tree = ast.parse(source)
    targets: list[Target] = []
    skipped = 0

    def handle(call, scopes):
        nonlocal skipped
        kind = _patch_call_kind(call)
        if kind is None or not call.args:
            return
        first = call.args[0]
        s = _const_str(first)
        if s is not None:
            if kind == "patch.object" or not _in_root(s, root):
                return
            split = _split_dotted(s, root)
            if split is None:
                skipped += 1
                return
            targets.append(Target(*split, filename, call.lineno))
            return
        if kind == "patch":
            return
        if kind == "setattr" and len(call.args) < 2:
            return
        mod = _resolve_module(first, scopes)
        if mod is None:
            if _touches_root(first, scopes) and not _is_foreign_module(
                    first, scopes):
                skipped += 1
            return
        if len(call.args) < 2:
            return
        name = _const_str(call.args[1])
        if name is None or (kind == "setattr" and _raising_false(call)
                            and not hasattr(mod, name)):
            skipped += 1
            return
        if not hasattr(mod, name):
            skipped += 1
            return
        targets.append(Target(mod.__name__, name, filename, call.lineno))

    walk_scoped(tree, root, lambda n, sc: handle(n, sc)
                if isinstance(n, ast.Call) else None)
    return targets, skipped


@functools.lru_cache(maxsize=None)
def _top_level(modname):
    """(names the module binds itself, {imported name: source module})."""
    mod = importlib.import_module(modname)
    path = getattr(mod, "__file__", None)
    if not path:
        return set(), {}
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    pkg = modname if Path(path).name == "__init__.py" \
        else modname.rpartition(".")[0]
    names: set[str] = set()
    imported: dict[str, str] = {}

    def targets_of(t):
        if isinstance(t, ast.Name):
            names.add(t.id)
        elif isinstance(t, (ast.Tuple, ast.List)):
            for e in t.elts:
                targets_of(e)
        elif isinstance(t, ast.Starred):
            targets_of(t.value)

    def visit(stmts):
        for st in stmts:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef,
                               ast.ClassDef)):
                names.add(st.name)
            elif isinstance(st, ast.Import):
                for a in st.names:
                    imported[a.asname or a.name.split(".")[0]] = a.name
            elif isinstance(st, ast.ImportFrom):
                base = st.module or ""
                if st.level:
                    up = pkg.split(".")[: len(pkg.split(".")) - (st.level - 1)]
                    base = ".".join(up + ([st.module] if st.module else []))
                for a in st.names:
                    imported[a.asname or a.name] = base
            elif isinstance(st, ast.Assign):
                for t in st.targets:
                    targets_of(t)
            elif isinstance(st, (ast.AnnAssign, ast.AugAssign)):
                targets_of(st.target)
            elif isinstance(st, (ast.For, ast.AsyncFor)):
                targets_of(st.target)
                visit(st.body + st.orelse)
            elif isinstance(st, (ast.If, ast.While)):
                visit(st.body + st.orelse)
            elif isinstance(st, (ast.With, ast.AsyncWith)):
                visit(st.body)
            elif isinstance(st, ast.Try):
                visit(st.body + st.orelse + st.finalbody)
                for h in st.handlers:
                    visit(h.body)

    visit(tree.body)
    return names, imported


@functools.lru_cache(maxsize=None)
def problem(t: Target, root=ROOT):
    """None when the target has one home, else a message naming the home.

    Only re-exports of names defined elsewhere inside ROOT are flagged:
    patching an imported stdlib name (`store.datetime`) targets the module's
    own namespace, which is where its code looks it up.
    """
    mod = importlib.import_module(t.module)
    obj = getattr(mod, t.name)
    if isinstance(obj, types.ModuleType):
        return None
    if inspect.isfunction(obj) or inspect.isclass(obj):
        home = obj.__module__
        if home == t.module or not _in_root(home, root):
            return None
    else:
        names, imported = _top_level(t.module)
        if t.name in names or t.name not in imported:
            return None
        home = imported[t.name]
        if not _in_root(home, root):
            return None
    return (f"{t.file}:{t.line} patches {t.module}.{t.name}, a re-export "
            f"defined in {home}. Patch {home}.{t.name} instead, or code in "
            f"{home} keeps calling the real one.")


_LIVE_CACHE: dict = {}


def _live_reads(root=ROOT):
    """(module, attr) pairs production code reads as `<module>.attr`, the
    (alias-name, attr) pairs read off unresolvable names, and {module: global
    names it loads itself}. Cached per root."""
    if root in _LIVE_CACHE:
        return _LIVE_CACHE[root]
    attr_reads: set[tuple[str, str]] = set()
    hinted: set[tuple[str, str]] = set()
    global_reads: dict[str, set[str]] = {}
    pkg_dir = Path(importlib.import_module(root).__file__).parent
    for path in sorted(pkg_dir.rglob("*.py")):
        rel = path.relative_to(pkg_dir).with_suffix("")
        parts = [root, *rel.parts]
        if parts[-1] == "__init__":
            parts.pop()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        global_reads[".".join(parts)] = {
            n.id for n in ast.walk(tree)
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}

        def visit(node, scopes):
            if isinstance(node, ast.Attribute) and isinstance(
                    node.ctx, ast.Load):
                mod = _resolve_module(node.value, scopes)
                if mod is not None:
                    attr_reads.add((mod.__name__, node.attr))
                elif isinstance(node.value, ast.Name):
                    # a module handed in as a parameter (`def f(cli, ...)`)
                    # cannot be resolved statically; match it by its name.
                    hinted.add((node.value.id.lstrip("_"), node.attr))

        walk_scoped(tree, root, visit, ".".join(parts if path.name == "__init__.py" else parts[:-1]))
    _LIVE_CACHE[root] = (attr_reads, hinted, global_reads)
    return _LIVE_CACHE[root]


def is_live(t: Target, root=ROOT):
    """True when production code looks the name up through t.module at call
    time (its own global read, or `<alias>.name`), so patching it bites."""
    attr_reads, hinted, global_reads = _live_reads(root)
    return ((t.module, t.name) in attr_reads
            or (t.module.rpartition(".")[2].lstrip("_"), t.name) in hinted
            or t.name in global_reads.get(t.module, set()))


def scan_tree():
    targets: list[Target] = []
    skipped = 0
    for path in sorted(TESTS_DIR.rglob("*.py")):
        if path == Path(__file__):
            continue
        rel = path.relative_to(TESTS_DIR).as_posix()
        text = path.read_text(encoding="utf-8")
        if ROOT not in text or "patch" not in text and ".setattr(" not in text:
            continue
        try:
            t, s = scan_source(text, rel)
        except SyntaxError:
            continue
        targets += t
        skipped += s
    return targets, skipped





@pytest.fixture
def fake_pkg(tmp_path, monkeypatch):
    pkg = tmp_path / "zz_home"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "defs.py").write_text("def real():\n    return 1\n")
    (pkg / "reexp.py").write_text("from zz_home.defs import real\nown = 2\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    yield "zz_home"
    for k in [k for k in sys.modules if k.split(".")[0] == "zz_home"]:
        del sys.modules[k]


def test_reexport_patch_is_reported_with_defining_module(fake_pkg):
    src = textwrap.dedent('''
        def test_x(monkeypatch):
            from zz_home import reexp
            monkeypatch.setattr(reexp, "real", lambda: 2)
            monkeypatch.setattr(reexp, "own", 3)
    ''')
    targets, skipped = scan_source(src, "t.py", root="zz_home")
    problems = [problem(t, root="zz_home") for t in targets]
    bad = [p for p in problems if p]
    assert len(targets) == 2 and skipped == 0
    assert len(bad) == 1
    assert "zz_home.defs" in bad[0] and "t.py:4" in bad[0]


def test_every_patch_form_is_recognised(fake_pkg):
    src = textwrap.dedent('''
        import zz_home.reexp as r
        from unittest import mock
        from unittest.mock import patch

        def test_forms(monkeypatch):
            monkeypatch.setattr("zz_home.reexp.real", None)
            with mock.patch("zz_home.reexp.real"):
                pass
            with patch("zz_home.reexp.own"):
                pass
            with patch.object(r, "real"):
                pass
            with mock.patch.object(r, "real"):
                pass
            monkeypatch.setattr(r, "later", 1, raising=False)
            monkeypatch.setattr(r, dynamic_name, 1)
            monkeypatch.setattr(other_obj, "real", 1)
    ''')
    targets, skipped = scan_source(src, "t.py", root="zz_home")
    assert [(t.name, t.line) for t in targets] == [
        ("real", 7), ("real", 8), ("own", 10), ("real", 12), ("real", 14)]
    assert skipped == 2
    bad = [t.line for t in targets if problem(t, root="zz_home")]
    assert bad == [7, 8, 12, 14]


@functools.lru_cache(maxsize=1)
def _real_tree():
    targets, skipped = scan_tree()
    offenders = [(t, msg) for t in targets if (msg := problem(t))]
    return targets, skipped, offenders


def test_real_tree_patches_have_one_home():
    targets, skipped, offenders = _real_tree()
    assert targets, "scanner found no patch targets: it is broken"
    new = sorted(msg for t, msg in offenders
                 if f"{t.module}.{t.name}" not in KNOWN_REEXPORT_PATCHES)
    assert not new, "\n" + "\n".join(new)
    assert skipped == PINNED_SKIPPED, (
        f"unresolvable patch targets changed: {skipped} != pinned "
        f"{PINNED_SKIPPED}. Retarget the new sites at a resolvable module or "
        f"move the pin on purpose.")


def test_known_reexport_patches_only_shrink():
    _, _, offenders = _real_tree()
    sites: dict[str, list[Target]] = {}
    for t, _msg in offenders:
        sites.setdefault(f"{t.module}.{t.name}", []).append(t)
    stale = sorted(set(KNOWN_REEXPORT_PATCHES) - set(sites))
    assert not stale, f"no longer patched as a re-export, delete: {stale}"
    for key, (cap, _reason, must_be_read) in KNOWN_REEXPORT_PATCHES.items():
        assert len(sites[key]) <= cap, (
            f"{key}: {len(sites[key])} patch sites, cap is {cap}. Patch the "
            f"defining module instead of adding sites.")
        if must_be_read:
            assert is_live(sites[key][0]), (
                f"{key} is no longer read through its module by production "
                f"code: every patch on it is dead. Retarget "
                f"{[f'{t.file}:{t.line}' for t in sites[key]]}")
