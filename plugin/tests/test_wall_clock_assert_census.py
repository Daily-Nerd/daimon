"""Which tests still assert elapsed wall-clock time against a bound.

A cost test asserts the WORK the code does (files read, ledger rows folded,
lexers built, calls in flight), which is the same on every machine. A test
that asserts "this took under N ms" passes or fails with the CI runner's load
while the bytes under test do not change, and a red that a rerun turns green
teaches people to ignore red (#1400). Time may be printed, never asserted.

The census finds every `assert` that compares an ELAPSED value (a difference
of two clock reads, a name assigned from one, or the result of a helper that
returns one) with `<`, `<=`, `>` or `>=`. It does not flag a clock read that
is merely compared or stored as a deadline (`deadline = monotonic() + 5`,
`assert seen["deadline"] >= monotonic() + 250`): that is arithmetic on a
point in time, not a measurement of how long something took.

A site is (test file, enclosing function). `ALLOWLIST` holds the ones that
cannot be counted, each with the reason; it is compared by equality, so a
listed test that no longer asserts elapsed time fails as surely as a new
unlisted one. Two honest reasons exist: the test is ABOUT real time (a
deadline or budget the code under test must honor, so a real subprocess or
socket has to run for real time), or the cost is not observable as a count
(the `re` module exposes no step counter). Anything else is a test that
should count work instead; follow tests/test_requests_scan_cost.py.
"""

import ast
from pathlib import Path

TESTS = Path(__file__).resolve().parent

CLOCKS = {"perf_counter", "perf_counter_ns", "monotonic", "monotonic_ns",
          "process_time", "time", "time_ns"}

# (path under tests/, function) -> why the elapsed time cannot be a count.
ALLOWLIST: dict[tuple[str, str], str] = {
    ("test_llm.py", "test_chat_deadline_stops_retries_without_full_backoff"):
        "real time: the deadline must cut a retry backoff short, 0.2s "
        "deadline against 3s+ of backoff",
    ("test_llm.py", "test_chat_mid_response_deadline_raises_before_trickle_completes"):
        "real time: a 0.15s deadline must cut a real socket trickle short, "
        "against 1.5s to drain it",
    ("test_worldcheck.py", "test_check_budget_kills_slow_probe"):
        "real time: the aggregate worldcheck budget must kill a 5s probe "
        "subprocess, 0.2s budget against a 2s bound",
    ("test_worldcheck.py", "test_receipt_hanging_cli_is_killed_at_the_deadline"):
        "real time: the aggregate worldcheck budget must kill a hanging CLI, "
        "0.3s budget against a 3s bound",
    ("test_pre_action_hook.py",
     "test_three_slow_checks_still_decide_inside_the_host_budget"):
        "real time: the host kills a hook at its row's install_timeout and is "
        "fail-open, so the "
        "aggregate check budget must be honored by real 4s subprocesses",
    ("test_pre_action_hook.py",
     "test_two_hanging_checks_still_decide_inside_the_host_budget"):
        "real time: the host kills a hook at its row's install_timeout and is "
        "fail-open, so the "
        "aggregate check budget must be honored by real hanging subprocesses",
    ("test_redact_leak_gaps.py", "test_no_backtracking_on_adversarial_inputs"):
        "uncountable: `re` exposes no step counter, and the documented "
        "blowup is 7 to 28s against a 2s ceiling over a 0.03s run",
}


def _clock_aliases(tree: ast.Module) -> tuple[set[str], set[str]]:
    """(names bound to the `time` module, bare names bound to a clock fn)."""
    modules: set[str] = set()
    bare: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "time":
                    modules.add(a.asname or "time")
        elif isinstance(node, ast.ImportFrom) and node.module == "time":
            for a in node.names:
                if a.name in CLOCKS:
                    bare.add(a.asname or a.name)
    return modules, bare


class _Scan(ast.NodeVisitor):
    def __init__(self, modules, bare):
        self.modules, self.bare = modules, bare
        self.sites: list[str] = []
        self._stack: list[dict] = []
        self.elapsed_funcs: set[str] = set()

    # -- expression classification ------------------------------------
    def _is_clock_call(self, node) -> bool:
        if not isinstance(node, ast.Call):
            return False
        f = node.func
        if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
            return f.value.id in self.modules and f.attr in CLOCKS
        return isinstance(f, ast.Name) and f.id in self.bare

    def _reads_clock(self, expr, env) -> bool:
        return any(self._is_clock_call(n)
                   or (isinstance(n, ast.Name) and n.id in env["clock"])
                   for n in ast.walk(expr))

    def _is_elapsed(self, expr, env) -> bool:
        for n in ast.walk(expr):
            if isinstance(n, ast.Name) and n.id in env["elapsed"]:
                return True
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                    and n.func.id in self.elapsed_funcs):
                return True
            if (isinstance(n, ast.BinOp) and isinstance(n.op, ast.Sub)
                    and self._reads_clock(n.left, env)
                    and self._reads_clock(n.right, env)):
                return True
        return False

    # -- statements ----------------------------------------------------
    def _visit_function(self, node):
        env = {"clock": set(), "elapsed": set(), "name": node.name}
        self._stack.append(env)
        self.generic_visit(node)
        self._stack.pop()
        for n in ast.walk(node):
            if (isinstance(n, ast.Return) and n.value is not None
                    and self._is_elapsed(n.value, env)):
                self.elapsed_funcs.add(node.name)

    visit_FunctionDef = visit_AsyncFunctionDef = _visit_function

    def visit_Assign(self, node):
        if self._stack:
            env = self._stack[-1]
            names = [n.id for t in node.targets for n in ast.walk(t)
                     if isinstance(n, ast.Name)]
            if self._is_elapsed(node.value, env):
                env["elapsed"].update(names)
            elif self._reads_clock(node.value, env):
                env["clock"].update(names)
        self.generic_visit(node)

    def visit_Assert(self, node):
        if self._stack:
            env = self._stack[-1]
            for cmp_ in ast.walk(node.test):
                if not isinstance(cmp_, ast.Compare):
                    continue
                if not any(isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE))
                           for op in cmp_.ops):
                    continue
                if any(self._is_elapsed(o, env)
                       for o in [cmp_.left, *cmp_.comparators]):
                    self.sites.append(env["name"])
                    break
        self.generic_visit(node)


def elapsed_asserts(source: str) -> list[str]:
    """Names of the functions in `source` that assert an elapsed time against
    a bound. Two passes so a helper defined below its caller still counts."""
    tree = ast.parse(source)
    modules, bare = _clock_aliases(tree)
    first = _Scan(modules, bare)
    first.visit(tree)
    second = _Scan(modules, bare)
    second.elapsed_funcs = first.elapsed_funcs
    second.visit(tree)
    return second.sites


# ---- the detector is precise: what it must and must not flag -------------


def test_the_detector_flags_an_elapsed_bound_in_every_spelling():
    for src in (
        "import time\ndef t():\n    s = time.monotonic()\n    f()\n"
        "    assert time.monotonic() - s < 2.0\n",
        "import time as _t\ndef t():\n    s = _t.perf_counter()\n    f()\n"
        "    ms = (_t.perf_counter() - s) * 1000\n    assert ms <= 150.0\n",
        "from time import perf_counter\ndef t():\n    a = perf_counter()\n"
        "    f()\n    per = (perf_counter() - a) / 20\n    assert per < 0.005\n",
        "import time\ndef _el():\n    s = time.monotonic()\n"
        "    return time.monotonic() - s\n"
        "def t():\n    took = _el()\n    assert took < 1.0\n",
        "import time\ndef t():\n    s = time.time()\n    f()\n"
        "    assert 0 < time.time() - s <= 3\n",
    ):
        assert elapsed_asserts(src) == ["t"], src


def test_the_detector_ignores_deadlines_and_unbounded_reads():
    for src in (
        # a deadline is a point in time, compared against another point
        "import time\ndef t():\n    d = time.monotonic() + 5\n"
        "    assert seen['deadline'] >= time.monotonic() + 250\n",
        "import time\ndef t():\n    b = time.monotonic()\n    f()\n"
        "    a = time.monotonic()\n    assert b + 90 <= seen <= a + 90\n",
        # remaining = a recorded deadline minus now: not a measured duration
        "import time\ndef t():\n    r = calls[1]['deadline'] - time.monotonic()\n"
        "    assert r <= 5\n",
        # elapsed computed and printed, never asserted
        "import time\ndef t():\n    s = time.perf_counter()\n    f()\n"
        "    ms = (time.perf_counter() - s) * 1000\n    print(ms)\n"
        "    assert result\n",
        # now minus a file's mtime is an age, not a measured duration
        "import time\ndef t():\n    assert time.time() - p.stat().st_mtime < 3600\n",
        # equality on a count is exactly what a cost test should do
        "import time\ndef t():\n    n = count()\n    assert n == 3\n",
    ):
        assert elapsed_asserts(src) == [], src


# ---- the census ----------------------------------------------------------


def _census() -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for path in sorted(TESTS.rglob("*.py")):
        if path == Path(__file__).resolve():
            continue
        rel = path.relative_to(TESTS).as_posix()
        for fn in elapsed_asserts(path.read_text(encoding="utf-8")):
            found.add((rel, fn))
    return found


def test_no_test_asserts_elapsed_wall_clock_time_beyond_the_allowlist():
    found = _census()
    listed = set(ALLOWLIST)
    assert found - listed == set(), (
        "these tests assert elapsed wall-clock time against a bound. Count "
        "the work instead (files read, rows folded, calls made; see "
        "tests/test_requests_scan_cost.py) and print the time: "
        f"{sorted(found - listed)}")
    assert listed - found == set(), (
        "these allowlist entries no longer assert elapsed time, delete them: "
        f"{sorted(listed - found)}")
