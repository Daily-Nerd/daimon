"""The trim folds the rows the cap drops into `checks-totals.json`, so a
reader can count firings the log no longer holds.

The hook runtime is loaded standalone, the way a host hook loads it. Every
test runs under the autouse temp DAIMON_LOG_DIR, never the real log.
"""

import ast
import importlib.util
import json
import random
import threading
from pathlib import Path

import pytest

from daimon_briefing import checks, checks_runtime, config, refutations

CANONICAL = (Path(__file__).parents[1] / "daimon_briefing"
             / "checks_runtime.py")


def _runtime():
    spec = importlib.util.spec_from_file_location(
        "_checks_runtime_counter_under_test", CANONICAL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rt = _runtime()


def _rid(i):
    return "r-%012x" % i


def _stamp(i):
    # Strictly increasing, one distinct second per row index.
    day, rem = divmod(i, 86400)
    return "2026-%02d-%02dT%02d:%02d:%02dZ" % (
        1 + day // 28, 1 + day % 28, rem // 3600, rem % 3600 // 60, rem % 60)


def _row(i, rid=None, host="claude-code", outcome="clean", deny=False):
    return {"ts": _stamp(i), "ruling_id": rid if rid is not None else _rid(i % 7),
            "host": host, "mode": "warn", "outcome": outcome, "cause": "",
            "decision_emitted": "deny" if deny else "allow", "duration_ms": i}


def _log():
    return config.log_dir() / "checks.jsonl"


def _counter_path():
    return config.log_dir() / "checks-totals.json"


def _fill(count, start=0, **kw):
    path = _log()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for i in range(start, start + count):
            handle.write(json.dumps(_row(i, **kw)) + "\n")
    return path


def _counter():
    return json.loads(_counter_path().read_text(encoding="utf-8"))


def _counted(counter=None):
    counter = counter if counter is not None else _counter()
    folds = list(counter["keys"].values()) + [counter["overflow"]]
    return sum(f["fired"] for f in folds)


def _in_file():
    return sum(1 for line in _log().read_text().splitlines() if line.strip())


# ---- C1: one writer, many trims, every row counted once -------------------


def test_every_row_is_in_the_file_or_the_counter_exactly_once():
    path = _log()
    rows = 10000
    for i in range(rows):
        assert rt.log_firing(_row(i, rid=_rid(i % 5),
                                  outcome=("clean", "violation")[i % 2],
                                  deny=(i % 3 == 0))) is True
    counter = _counter()
    assert counter["trims"] >= 3
    assert path.stat().st_size <= rt.FIRING_LOG_MAX_BYTES
    assert _counted(counter) + _in_file() == rows
    fired = {k: v["fired"] for k, v in counter["keys"].items()}
    assert set(fired) <= {"%s|claude-code" % _rid(n) for n in range(5)}
    denied = sum(v["denied"] for v in counter["keys"].values())
    assert denied > 0
    assert counter["v"] == 1
    assert counter["overflow"]["fired"] == 0


def test_kept_from_is_the_oldest_stamp_left_in_the_file():
    _fill(3000)
    assert rt.trim_firing_log(_log()) == rt.TRIM_COUNTED
    counter = _counter()
    stamps = [json.loads(line)["ts"] for line in _log().read_text().splitlines()]
    assert counter["kept_from"] == min(stamps)
    assert counter["since"] == _stamp(0)


# ---- C2: concurrent writers ------------------------------------------------


def test_concurrent_writers_never_count_a_row_twice():
    workers, each = 8, 1200
    start = threading.Barrier(workers)

    def work(n):
        start.wait()
        for i in range(each):
            rt.log_firing(_row(n * each + i, rid=_rid(n)))

    threads = [threading.Thread(target=work, args=(n,)) for n in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    written = workers * each
    accounted = _counted() + _in_file()
    assert accounted <= written
    # The in-place append race cuts away a row appended during a trim; that
    # is the documented loss, and it stays small.
    assert accounted >= written * 0.9


def test_a_busy_lock_skips_the_trim_and_leaves_the_file_alone():
    """Two trimmers used to overwrite each other's tail. The second one now
    skips; the next append retries."""
    path = _fill(3000)
    before = path.read_bytes()
    lock = path.with_name(path.name + ".lock")
    with rt._try_lock(lock) as held:
        assert held is True
        assert rt.trim_firing_log(path) == rt.TRIM_BUSY
    assert path.read_bytes() == before
    assert not _counter_path().exists()
    assert rt.trim_firing_log(path) == rt.TRIM_COUNTED


def test_a_trimmer_that_waited_rechecks_the_size():
    """The one ahead of it already cut the file: nothing left to do."""
    path = _fill(3000)
    real = rt._try_lock

    import contextlib

    @contextlib.contextmanager
    def trimmed_while_waiting(lock_path):
        with real(lock_path) as held:
            rt._trim_locked(path)
            yield held

    rt._try_lock, saved = trimmed_while_waiting, real
    try:
        assert rt.trim_firing_log(path) == rt.TRIM_UNDER_CAP
    finally:
        rt._try_lock = saved
    assert _counter()["trims"] == 1


# ---- C3: faults ------------------------------------------------------------


def test_a_failed_truncate_restores_the_file_and_counts_nothing(monkeypatch):
    path = _fill(3000)
    before = path.read_bytes()

    def refuse(handle, size):
        raise OSError("no truncate today")

    monkeypatch.setattr(rt, "_truncate", refuse)
    assert rt.trim_firing_log(path) == rt.TRIM_RESTORED
    assert path.read_bytes() == before
    assert not _counter_path().exists()


def test_a_crash_between_the_cut_and_the_count_undercounts(monkeypatch):
    path = _fill(3000)
    assert rt.trim_firing_log(path) == rt.TRIM_COUNTED
    first = _counter()
    _fill(3000, start=3000)

    def die(*args, **kwargs):
        raise RuntimeError("killed")

    # Never monkeypatch.undo(): the autouse isolation shares the object.
    real = rt._count_head
    monkeypatch.setattr(rt, "_count_head", die)
    assert rt.trim_firing_log(path) == rt.TRIM_ERROR
    monkeypatch.setattr(rt, "_count_head", real)
    # Never above the truth, and the gap is visible: the file's oldest stamp
    # moved past kept_from without a fold.
    after = _counter()
    assert after == first
    oldest = min(json.loads(row)["ts"] for row in path.read_text().splitlines())
    assert oldest > after["kept_from"]
    assert _counted(after) + _in_file() < 6000


def test_a_counter_that_cannot_be_replaced_leaves_no_staging_file(monkeypatch):
    path = _fill(3000)

    def refuse(staged, target):
        raise PermissionError("open elsewhere")

    monkeypatch.setattr(rt, "_replace_file", refuse)
    monkeypatch.setattr(rt.time, "sleep", lambda s: None)
    assert rt.trim_firing_log(path) == rt.TRIM_UNCOUNTED
    assert path.stat().st_size <= rt.FIRING_LOG_KEEP_BYTES
    assert not _counter_path().exists()
    assert not list(config.log_dir().glob("*.tmp"))


def test_the_replace_is_retried(monkeypatch):
    path = _fill(3000)
    calls = []
    real = rt._replace_file

    def flaky(staged, target):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError("open elsewhere")
        real(staged, target)

    monkeypatch.setattr(rt, "_replace_file", flaky)
    monkeypatch.setattr(rt.time, "sleep", lambda s: None)
    assert rt.trim_firing_log(path) == rt.TRIM_COUNTED


def test_a_row_larger_than_the_window_is_neither_cut_nor_counted():
    _fill(1200)
    path = _log()
    fat = _row(5000)
    fat["host"] = "claude-code" + "x" * 70000
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(fat) + "\n")
    before = path.read_bytes()
    assert rt.trim_firing_log(path) == rt.TRIM_NO_ROW
    assert path.read_bytes() == before
    assert not _counter_path().exists()


# ---- C6: admission ---------------------------------------------------------


def test_a_flood_of_forged_ids_cannot_grow_the_counter_past_the_cap():
    counter = rt._counter_empty()
    rows = b"".join(json.dumps(_row(i, rid=_rid(i))).encode() + b"\n"
                    for i in range(rt.COUNTER_MAX_KEYS + 50))
    rt._fold_head(counter, rows)
    assert len(counter["keys"]) == rt.COUNTER_MAX_KEYS
    assert counter["overflow"]["fired"] == 50


def test_ids_and_hosts_outside_the_shape_go_to_overflow():
    counter = rt._counter_empty()
    rows = [_row(1, rid="q-0123456789ab"), _row(2, rid="r-XYZ"),
            _row(3, host="Has Space"), _row(4, host=""),
            _row(5, host="h" * 33), _row(6, rid="", host="codex"),
            _row(7, rid=_rid(1), host="claude-code")]
    rt._fold_head(counter, b"\n".join(json.dumps(r).encode() for r in rows))
    assert set(counter["keys"]) == {"|codex", "%s|claude-code" % _rid(1)}
    assert counter["overflow"]["fired"] == 5


def test_malformed_lines_are_skipped_not_fatal():
    counter = rt._counter_empty()
    rt._fold_head(counter, b'not json\n[1]\n{"ts": 3}\n'
                  + json.dumps(_row(1)).encode())
    assert _counted(counter) == 2


# ---- the counter file as input ---------------------------------------------


def test_a_corrupt_counter_is_replaced_by_the_next_fold():
    path = _fill(3000)
    _counter_path().write_text("{not json")
    assert rt.trim_firing_log(path) == rt.TRIM_COUNTED
    assert _counter()["trims"] == 1


@pytest.mark.parametrize("mutate", [
    lambda c: c["overflow"].__setitem__("fired", -1),
    lambda c: c.__setitem__("trims", 2 ** 60),
    lambda c: c.__setitem__("keys", {"a|b": {"fired": "x"}}),
    lambda c: c.__setitem__("since", 5),
])
def test_a_counter_with_bad_values_is_not_trusted(mutate):
    path = _fill(3000)
    bad = rt._counter_empty()
    mutate(bad)
    _counter_path().write_text(json.dumps(bad))
    assert rt.trim_firing_log(path) == rt.TRIM_COUNTED
    assert _counter()["trims"] == 1


@pytest.mark.parametrize("raw", ["[1, 2]", '{"v": 0}', '"text"', "7"])
def test_a_counter_that_is_not_a_counter_is_replaced(raw):
    path = _fill(3000)
    _counter_path().write_text(raw)
    assert rt.trim_firing_log(path) == rt.TRIM_COUNTED
    assert _counter()["trims"] == 1


def test_a_counter_from_a_newer_build_is_left_untouched():
    path = _fill(3000)
    future = json.dumps({"v": 2, "anything": "else"})
    _counter_path().write_text(future)
    assert rt.trim_firing_log(path) == rt.TRIM_UNCOUNTED
    assert _counter_path().read_text() == future
    assert path.stat().st_size <= rt.FIRING_LOG_KEEP_BYTES


def test_counts_accumulate_over_trims_and_since_keeps_the_first_head():
    path = _fill(3000)
    rt.trim_firing_log(path)
    first = _counter()
    _fill(3000, start=3000)
    rt.trim_firing_log(path)
    second = _counter()
    assert second["trims"] == 2
    assert second["since"] == first["since"] == _stamp(0)
    assert second["kept_from"] > first["kept_from"]
    assert _counted(second) > _counted(first)


# ---- C9: an older hook trimming without the lock or the fold ---------------


def test_a_stale_trim_moves_the_file_head_past_kept_from():
    """A copy from before this change cuts the head and counts nothing. The
    counter cannot stop it; it records where the file started after OUR last
    fold so a reader can see the file no longer starts there."""
    path = _fill(3000)
    rt.trim_firing_log(path)
    _fill(3000, start=3000)
    raw = path.read_bytes()
    cut = raw.index(b"\n", len(raw) // 2) + 1
    path.write_bytes(raw[cut:])
    oldest = min(json.loads(row)["ts"] for row in path.read_text().splitlines())
    assert oldest > _counter()["kept_from"]


# ---- C10 and I3: one pattern, one fold -------------------------------------


def _corpus():
    rng = random.Random(1617)
    alphabet = "0123456789abcdefABCDEFxyz-_ r"
    out = ["", "r-", "r-0123456789ab", "r-0123456789abc", "r-0123456789a",
           "r-0123456789AB", "q-0123456789ab", "R-0123456789ab",
           "r-0123456789ab\n", " r-0123456789ab", "r-0123456789ag"]
    for _ in range(3000):
        n = rng.choice((11, 12, 13))
        out.append("r-" + "".join(rng.choice("0123456789abcdef")
                                  for _ in range(n)))
        out.append("".join(rng.choice(alphabet) for _ in range(rng.randint(0, 16))))
    return out


def test_the_hook_ruling_id_pattern_agrees_with_refutations():
    ref = refutations._REF_ID_RE
    for value in _corpus():
        assert (rt._RULING_ID_RE.fullmatch(value) is not None) == (
            ref.fullmatch(value) is not None), repr(value)
    assert rt.RULING_ID_PATTERN == ref.pattern


def test_the_reader_and_the_trim_share_one_fold():
    assert checks._absorb is checks_runtime.absorb
    assert checks.empty_fold is checks_runtime.empty_fold
    assert checks.OUTCOMES is checks_runtime.OUTCOMES
    tree = ast.parse(Path(checks.__file__).read_text(encoding="utf-8"))
    defined = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    assert not defined & {"_absorb", "empty_fold", "absorb"}


def test_the_runtime_still_imports_only_the_standard_library():
    tree = ast.parse(CANONICAL.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0 and not node.module.startswith("daimon")


# ---- the lock primitive, with a stand-in for msvcrt ------------------------
# No Windows machine was available: these pin OUR handling of what msvcrt is
# documented to raise, not msvcrt itself.


class _FakeMsvcrt:
    LK_NBLCK, LK_UNLCK = 2, 0

    def __init__(self, error=None):
        self.error = error
        self.calls = []

    def locking(self, fd, mode, nbytes):
        self.calls.append(mode)
        if self.error is not None and mode == self.LK_NBLCK:
            raise self.error


def _msvcrt_only(monkeypatch, fake):
    monkeypatch.setattr(rt, "_fcntl", None)
    monkeypatch.setattr(rt, "_msvcrt", fake)


def test_a_held_msvcrt_range_reads_as_busy(monkeypatch, tmp_path):
    import errno
    fake = _FakeMsvcrt(OSError(errno.EACCES, "held"))
    _msvcrt_only(monkeypatch, fake)
    with rt._try_lock(tmp_path / "x.lock") as held:
        assert held is False
    assert fake.calls == [fake.LK_NBLCK]


def test_an_acquired_msvcrt_range_is_unlocked_on_exit(monkeypatch, tmp_path):
    fake = _FakeMsvcrt()
    _msvcrt_only(monkeypatch, fake)
    with rt._try_lock(tmp_path / "x.lock") as held:
        assert held is True
    assert fake.calls == [fake.LK_NBLCK, fake.LK_UNLCK]


def test_a_lock_error_that_is_not_contention_fails_open(monkeypatch, tmp_path):
    import errno
    _msvcrt_only(monkeypatch, _FakeMsvcrt(OSError(errno.EIO, "disk")))
    with rt._try_lock(tmp_path / "x.lock") as held:
        assert held is True


def test_an_unopenable_lock_file_fails_open(tmp_path):
    with rt._try_lock(tmp_path) as held:  # a directory cannot be opened a+
        assert held is True


def test_no_lock_primitive_at_all_fails_open(monkeypatch, tmp_path):
    _msvcrt_only(monkeypatch, None)
    with rt._try_lock(tmp_path / "x.lock") as held:
        assert held is True


def test_a_staging_file_that_cannot_be_removed_does_not_raise(monkeypatch):
    path = _fill(3000)

    def refuse(staged, target):
        raise PermissionError("open elsewhere")

    def stuck(self, *args, **kwargs):
        raise PermissionError("still open")

    monkeypatch.setattr(rt, "_replace_file", refuse)
    monkeypatch.setattr(rt.time, "sleep", lambda s: None)
    monkeypatch.setattr(Path, "unlink", stuck)
    assert rt.trim_firing_log(path) == rt.TRIM_UNCOUNTED


# ---- which lock primitive the module finds at import -----------------------


def _fresh_runtime(monkeypatch, **modules):
    """The runtime loaded standalone while `sys.modules` says which of fcntl
    and msvcrt exist (None makes the import fail). The entries are restored
    when the test ends; never monkeypatch.undo(), the autouse isolation
    shares that object."""
    import sys
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    return _runtime()


def test_a_host_without_fcntl_takes_the_msvcrt_lock(monkeypatch, tmp_path):
    fake = _FakeMsvcrt()
    fresh = _fresh_runtime(monkeypatch, fcntl=None, msvcrt=fake)
    assert fresh._fcntl is None and fresh._msvcrt is fake
    with fresh._try_lock(tmp_path / "x.lock") as held:
        assert held is True
    assert fake.calls == [fake.LK_NBLCK, fake.LK_UNLCK]


def test_a_host_with_neither_lock_module_trims_unlocked(monkeypatch):
    fresh = _fresh_runtime(monkeypatch, fcntl=None, msvcrt=None)
    assert fresh._fcntl is None and fresh._msvcrt is None
    path = _fill(3000)
    assert fresh.trim_firing_log(path) == fresh.TRIM_COUNTED
    assert path.stat().st_size <= fresh.FIRING_LOG_KEEP_BYTES


def test_a_lock_handle_that_fails_to_close_does_not_raise(monkeypatch,
                                                         tmp_path):
    real_open = open

    class Unclosable:
        def __init__(self, handle):
            self._handle = handle

        def fileno(self):
            return self._handle.fileno()

        def close(self):
            self._handle.close()
            raise OSError("close failed")

    monkeypatch.setattr(rt, "open",
                        lambda *a, **k: Unclosable(real_open(*a, **k)),
                        raising=False)
    with rt._try_lock(tmp_path / "x.lock") as held:
        assert held is True
