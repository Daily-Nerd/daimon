"""#1582: a patch must land where production code looks the name up.

`monkeypatch.setattr(mod, "name", fake)` succeeds on any attribute of `mod`,
but it only changes behaviour when production code reads `name` through `mod`
at call time: a function body in `mod` loads it as a global, or another module
reads `mod.name` through an alias. A re-export that nobody reads through `mod`
(callers look it up in the defining module) and a name defined in `mod` that
every consumer imported by value are both dead patches: the test stays green
and stops testing anything. This guard scans every test file and fails on
them, naming the modules that do look the name up.
"""
from __future__ import annotations

import ast
import functools
import importlib
import importlib.util
import re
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

# The one deliberate exemption: "module.name" -> reason.
EXEMPT = {
    "daimon_briefing.api.queue":
        "a contract test replaces the api attribute to prove the pin trips",
}


@dataclass(frozen=True)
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


_LIVE_CACHE: dict = {}
_DOTTED = re.compile(r"^[A-Za-z_]\w*(\.[A-Za-z_]\w*)+$")


def _live_reads(root=ROOT):
    """What production code looks up at call time, per module.

    Returns (attr_reads, hinted, global_reads): `(module, attr)` pairs read as
    `<alias>.attr`, `(alias-name, attr)` pairs read off names that cannot be
    resolved statically (a module passed as a parameter), and
    {module: names its function bodies load as globals}. Cached per package.
    """
    pkg_dir = Path(importlib.import_module(root).__file__).parent
    key = (root, str(pkg_dir))
    if key in _LIVE_CACHE:
        return _LIVE_CACHE[key]
    attr_reads: set[tuple[str, str]] = set()
    hinted: set[tuple[str, str]] = set()
    global_reads: dict[str, set[str]] = {}
    for path in sorted(pkg_dir.rglob("*.py")):
        rel = path.relative_to(pkg_dir).with_suffix("")
        parts = [root, *rel.parts]
        if parts[-1] == "__init__":
            parts.pop()
        modname = ".".join(parts)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        lambda_names = {n.id for lam in ast.walk(tree)
                        if isinstance(lam, ast.Lambda)
                        for n in ast.walk(lam.body)
                        if isinstance(n, ast.Name)
                        and isinstance(n.ctx, ast.Load)}
        reads = global_reads.setdefault(modname, set())

        def visit(node, scopes, reads=reads, lambda_names=lambda_names):
            if isinstance(node, ast.Name):
                if isinstance(node.ctx, ast.Load) and (
                        len(scopes) > 1 or node.id in lambda_names):
                    reads.add(node.id)
            elif isinstance(node, ast.Constant) and isinstance(
                    node.value, str) and _DOTTED.match(node.value):
                # a registry that resolves "module.name" strings at call time
                # (surfaces.py steps) reads through that module too.
                # The module is the segment before the function, so a step
                # inside a subpackage (`store.chunk_cache.purge_x`) hints
                # `chunk_cache`, the last segment of the patched module.
                mod_path, _, attr = node.value.rpartition(".")
                hinted.add((mod_path.rpartition(".")[2].lstrip("_"), attr))
            elif isinstance(node, ast.Attribute) and isinstance(
                    node.ctx, ast.Load):
                mod = _resolve_module(node.value, scopes)
                if mod is not None:
                    attr_reads.add((mod.__name__, node.attr))
                elif isinstance(node.value, ast.Name):
                    # a module handed in as a parameter (`def f(cli, ...)`)
                    # cannot be resolved statically; match it by its name.
                    hinted.add((node.value.id.lstrip("_"), node.attr))

        walk_scoped(tree, root, visit,
                    ".".join(parts if path.name == "__init__.py"
                             else parts[:-1]))
    _LIVE_CACHE[key] = (attr_reads, hinted, global_reads)
    return _LIVE_CACHE[key]


def _lookers(t: Target, root):
    """Modules that look t.name up somewhere other than through t.module."""
    attr_reads, _hinted, global_reads = _live_reads(root)
    found = {m for m, n in attr_reads if n == t.name and m != t.module}
    found |= {m for m, names in global_reads.items()
              if t.name in names and m != t.module}
    return sorted(found)


def problem(t: Target, root=ROOT):
    """None when patching t.module.t.name changes what production code does.

    A patch on (M, N) bites only if production code reads N through M at call
    time: a function body in M loads N as a global, or some module reads
    `M.N` through an alias of M. Otherwise the patch is dead, whether N is a
    re-export (callers look it up in the defining module) or defined in M but
    only ever imported by value elsewhere.
    """
    attr_reads, hinted, global_reads = _live_reads(root)
    if ((t.module, t.name) in attr_reads
            or (t.module.rpartition(".")[2].lstrip("_"), t.name) in hinted
            or t.name in global_reads.get(t.module, set())):
        return None
    if isinstance(getattr(importlib.import_module(t.module), t.name, None),
                  types.ModuleType):
        return None
    where = _lookers(t, root)
    return (f"{t.file}:{t.line} patches {t.module}.{t.name}, but no code "
            f"looks it up through {t.module} at call time, so the patch "
            f"changes nothing. It is looked up in "
            f"{', '.join(where) or 'no production module'}; patch it there.")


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
    (pkg / "defs.py").write_text(textwrap.dedent('''
        def used_here():
            return helper()

        def helper():
            return 1

        def dead():
            return 2

        def orphan():
            return 3
    '''))
    (pkg / "reexp.py").write_text(textwrap.dedent('''
        from zz_home.defs import dead, helper

        def f():
            return helper()
    '''))
    (pkg / "consumer.py").write_text(textwrap.dedent('''
        from zz_home import defs
        from zz_home.defs import orphan

        def g():
            return defs.dead() + orphan()
    '''))
    monkeypatch.syspath_prepend(str(tmp_path))
    yield "zz_home"
    for k in [k for k in sys.modules if k.split(".")[0] == "zz_home"]:
        del sys.modules[k]


def _check(fake_pkg, module, name):
    src = textwrap.dedent(f'''
        def test_x(monkeypatch):
            from zz_home import {module}
            monkeypatch.setattr({module}, "{name}", None)
    ''')
    targets, skipped = scan_source(src, "t.py", root=fake_pkg)
    assert len(targets) == 1 and skipped == 0
    return problem(targets[0], root=fake_pkg)


def test_row1_defined_here_and_used_by_own_code_passes(fake_pkg):
    assert _check(fake_pkg, "defs", "helper") is None


def test_row2_reexport_read_through_the_module_passes(fake_pkg):
    assert _check(fake_pkg, "reexp", "helper") is None


def test_row3_reexport_never_read_through_the_module_fails(fake_pkg):
    msg = _check(fake_pkg, "reexp", "dead")
    assert msg and "t.py:4" in msg and "zz_home.defs" in msg


def test_row4_defined_here_but_only_read_elsewhere_fails(fake_pkg):
    msg = _check(fake_pkg, "defs", "orphan")
    assert msg and "t.py:4" in msg and "zz_home.consumer" in msg


def test_a_registry_string_into_a_subpackage_makes_the_patch_bite(fake_pkg):
    """A step named `zz_home.sub.run` is looked up at call time in
    `zz_home.sub`, however deep the module sits."""
    pkg = Path(importlib.import_module(fake_pkg).__file__).parent
    (pkg / "sub.py").write_text("def run():\n    return 1\n")
    (pkg / "sub_orphan.py").write_text("def run():\n    return 1\n")
    (pkg / "registry.py").write_text('STEPS = ("zz_home.sub.run",)\n')
    assert _check(fake_pkg, "sub", "run") is None
    assert _check(fake_pkg, "sub_orphan", "run")  # no string names it


def test_every_patch_form_is_recognised(fake_pkg):
    src = textwrap.dedent('''
        import zz_home.reexp as r
        from unittest import mock
        from unittest.mock import patch

        def test_forms(monkeypatch):
            monkeypatch.setattr("zz_home.reexp.dead", None)
            with mock.patch("zz_home.reexp.dead"):
                pass
            with patch("zz_home.defs.helper"):
                pass
            with patch.object(r, "dead"):
                pass
            with mock.patch.object(r, "dead"):
                pass
            monkeypatch.setattr(r, "later", 1, raising=False)
            monkeypatch.setattr(r, dynamic_name, 1)
            monkeypatch.setattr(other_obj, "real", 1)
    ''')
    targets, skipped = scan_source(src, "t.py", root="zz_home")
    assert [(t.name, t.line) for t in targets] == [
        ("dead", 7), ("dead", 8), ("helper", 10), ("dead", 12), ("dead", 14)]
    assert skipped == 2
    bad = [t.line for t in targets if problem(t, root="zz_home")]
    assert bad == [7, 8, 12, 14]


@functools.lru_cache(maxsize=1)
def _real_tree():
    targets, skipped = scan_tree()
    offenders = [(t, msg) for t in targets if (msg := problem(t))]
    return targets, skipped, offenders


def test_real_tree_patches_bite():
    targets, skipped, offenders = _real_tree()
    assert targets, "scanner found no patch targets: it is broken"
    new = sorted(msg for t, msg in offenders
                 if f"{t.module}.{t.name}" not in EXEMPT)
    assert not new, "\n" + "\n".join(new)
    assert skipped == PINNED_SKIPPED, (
        f"unresolvable patch targets changed: {skipped} != pinned "
        f"{PINNED_SKIPPED}. Retarget the new sites at a resolvable module or "
        f"move the pin on purpose.")


def test_exemption_is_still_needed():
    _, _, offenders = _real_tree()
    flagged = {f"{t.module}.{t.name}" for t, _ in offenders}
    assert set(EXEMPT) <= flagged, (
        f"exemption no longer needed, delete: {sorted(set(EXEMPT) - flagged)}")
