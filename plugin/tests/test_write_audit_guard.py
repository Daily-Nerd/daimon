"""#431: the write-side architecture guard — no CLI command may write
checkpoint/team bytes without passing through the policy seam.

The read side has its structural guard (test_scoring.py: no scoring input can
lift effective weight above the trust ceiling). This is the write-side twin:
a runtime write-audit that drives EVERY command `cli.build_parser()` knows
about and asserts each audited write is attributable to a `policy.admit_*`
admission, with an explicit two-directional ratchet (KNOWN_BYPASSES) for the
writes that are deliberately outside the seam.

Mechanism
---------
The `write_audit` fixture patches `store._atomic_write` AND
`pathlib.Path.open` (write/append/create modes), recording every write that
lands under `config.checkpoint_dir()` or `config.team_dir()` (the conftest
isolation makes those tmp-rooted, so the audit is total for Python-level file
I/O). It also wraps `policy.admit_checkpoint` and `policy.admit_row` to
register the exact objects they admitted. A recorded write is GOVERNED when:

- a `daimon_briefing.policy.admit_*` frame is live on the stack, or
- some `daimon_briefing.*` frame on the stack holds a local whose identity
  was registered by an admit call — the correlation the issue prescribes,
  because `write_checkpoint`'s pointer/mirror writes (and the ledger appends)
  happen AFTER their admit call returned. `store.write_checkpoint` still
  holds the admitted checkpoint dict, and `store.append_event` /
  `store.append_verification` write the very dict `policy.admit_row`
  returned, so the bytes on disk are the bytes that were admitted.

Ratchet semantics (both directions)
-----------------------------------
`observed_bypasses == KNOWN_BYPASSES` exactly: an ungoverned write not in the
set fails (a new ungoverned write path landed), AND a listed entry that is no
longer observed fails (stale entry — the ratchet must shrink truthfully when
a bypass is closed). Sensitivity is proven, not assumed: companion tests stub
`policy.admit_checkpoint` / `policy.admit_row` out (the #426/#420 mutation-
check precedent, test_carry_forget_adversarial.py) and show the guard trips.

Documented limitations (honest absences, not covered by this audit)
-------------------------------------------------------------------
- recall's sqlite index (DAIMON_RECALL_DB): sqlite writes happen in C, below
  Python file I/O, so they cannot be recorded by these patches, and patching
  the sqlite3 module to intercept them would test the mock, not the seam.
  The db is a DERIVED index — rebuilt at any time from checkpoint files that
  themselves passed the seam — and it lives outside the audited roots.
- git subprocess writes (team sidecar clone/commit/fetch in teamsync) happen
  in a child process, invisible to in-process patches. The sidecar's PYTHON-
  side writes (scaffolding on `team init`, the dual-write mirror) ARE audited
  — the mirror is governed, the scaffolding is ratcheted below.
- builtin open() is not routed through pathlib.Path.open; the only such
  writer under the roots is store._pointer_lock's flock sidecar dotfile,
  which carries no content (opened "a+", never written).
- the serializer chunk cache is only written on CHUNKED serializes; the
  serialize recipe forces chunking (DAIMON_CHUNK_LINES) precisely so that
  write is observed and ratcheted rather than silently uncovered.
- correlation blind spot: a hypothetical rogue write inside a daimon_briefing
  frame that still holds a reference to some previously admitted object would
  read as governed. The admitted registry is per-test and the sensitivity
  tests bound the risk; a frame-exact taint system is not worth its weight.
"""

import inspect  # noqa: F401  (documented API of the recorded stacks)
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest

from daimon_briefing import (amendments, buckets, cli, config, policy,
                             refutations, relations, requests, schema, store,
                             teamsync, trust)

from daimon_briefing.surfaces import Writer
from tests import _leaves
from tests.conftest import FIXTURES, FakeChat
import pytest as _pytest


@_pytest.fixture(autouse=True)
def _interactive_terminal(monkeypatch):
    """These recipes drive the ratifying and overturning verbs, which are now
    the human path: the flag that used to declare humanity is gone and an
    observed terminal took its place."""
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)

# ---------------------------------------------------------------------------
# The ratchet. Every entry is (command, path pattern) with its justification.
# Delete entries as their bypass is closed — the stale-entry direction of the
# guard forces that deletion.
# ---------------------------------------------------------------------------
KNOWN_BYPASSES = frozenset({
    # serializer._save_chunk_cache: the #48 content-addressed chunk cache is
    # PRE-redaction by design (quote verification must see raw text, #125) and
    # written before store.write_checkpoint ever runs — deliberately outside
    # the admission pipeline. Its exposure is bounded elsewhere: 0600 files,
    # age reaper (chunk_cache_days), and `daimon forget` purges it wholesale
    # (#422, incl. the pre-redaction window, #429).
    ("serialize", "checkpoints/.chunk-cache/*"),
    # teamsync.init scaffolding on an EMPTY remote: a stub README and the #279
    # scope-seed daimon-team.toml. Repo furniture, not belief bytes — no
    # checkpoint content can reach either file.
    ("team init", "team/{remote}/README.md"),
    ("team init", "team/{remote}/daimon-team.toml"),
    # #1174: the merge=union rules for the published ledgers, fixed content
    # from teamsync.LEDGER_UNION_GLOBS. Same furniture as the two above.
    ("team init", "team/{remote}/.gitattributes"),
    # buckets.migrate (#963): a one-shot MOVE of bytes that already passed the
    # seam when they were first written. Nothing new is admitted here — the
    # merge appends legacy ledger lines the target does not already hold, and
    # rebuilds the pointer chain over the union of both buckets' pointer
    # copies. Routing it through policy.admit_row would re-admit rows against
    # TODAY's tombstones and redaction, silently rewriting history the user
    # asked to move, not to re-judge; and admit_checkpoint on a pointer copy
    # would re-stamp ids on a checkpoint whose receipt binds its exact bytes.
    # The bypass is the deliberate choice, and it is bounded: the verb writes
    # only into the caller's OWN target bucket, and its receipt below records
    # every move.
    ("bucket migrate", "checkpoints/migrations.jsonl"),
    ("bucket migrate", "checkpoints/{slug}/events.jsonl"),
    ("bucket migrate", "checkpoints/{slug}/refutations.jsonl"),
    # The census marker is re-stamped after a merge or a rename (#1132 PR
    # 10b): the target now holds rows it did not hold when it was stamped.
    # It records counts and states, never a row.
    ("bucket migrate", "checkpoints/{slug}/.ledger-census"),
    # One admitted legacy pointer, written into the first free slot. The
    # target's own pointers are never rewritten (#963 review), so no
    # latest.json / prev-1 entry belongs here.
    ("bucket migrate", "checkpoints/{slug}/prev-3.json"),
    # bucket merge (slice 3b): the same one-shot MOVE as `bucket migrate`, for
    # a bucket folded into a live one. Ledger lines the target lacks are
    # appended (bytes that already passed the seam), and one rotation step
    # makes the folded bucket's newest pointer the target's latest, the way
    # one more session in the target would (`store._advance_pointers`: the
    # old latest is copied to prev-1, then latest is written). Re-admitting
    # either against today's tombstones would rewrite history the person asked
    # to fold, not to re-judge. Bounded: it writes only into the one bucket
    # named by --into, plus the receipt and that bucket's census marker.
    ("bucket merge", "checkpoints/migrations.jsonl"),
    ("bucket merge", "checkpoints/{slug}/events.jsonl"),
    ("bucket merge", "checkpoints/{slug}/latest.json"),
    ("bucket merge", "checkpoints/{slug}/prev-1.json"),
    ("bucket merge", "checkpoints/{slug}/.ledger-census"),
    # bucket adopt and bucket remap (slice 4b): the explicit rebind rewrites a
    # bucket's `root` and extends its `identity` record, each by an atomic
    # swap. Both are declared audit-exempt, no-plaintext surfaces in
    # surfaces.py (a folder path and the anchors that survive a move, never
    # item text), so there is no belief byte to admit and nothing for forget to
    # reach; the swap is what is observed. Bounded: the bucket(s) the person
    # named or the folder prefix selected, each under its own lock, and
    # nothing else (no ledger, no signed file, no receipt).
    ("bucket adopt", "checkpoints/{slug}/root"),
    ("bucket adopt", "checkpoints/{slug}/identity"),
    ("bucket remap", "checkpoints/{slug}/root"),
    ("bucket remap", "checkpoints/{slug}/identity"),
    # ledger repair (#1132 2c-2): like a bucket migration it MOVES bytes that
    # already passed the seam. The ledger is rewritten with the very rows it
    # held (split rows rejoined), the lines it could not parse go verbatim to
    # a sidecar, and the census marker is re-stamped; no new row is admitted,
    # and re-admitting the kept rows against today's rules would rewrite
    # history the repair was asked to preserve. The forget re-scrub it runs
    # is governed already (scrub_event_fields holds its admitted row). Bounded:
    # it writes only the one named ledger, its sidecar and the marker, in the
    # caller's own bucket. `trust repair` is the same verb on trust.jsonl.
    ("ledger repair", "checkpoints/{slug}/forget-hits.jsonl"),
    ("ledger repair", "checkpoints/{slug}/forget-hits.quarantined-lines"),
    ("ledger repair", "checkpoints/{slug}/.ledger-census"),
    ("trust repair", "checkpoints/{slug}/trust.jsonl"),
    ("trust repair", "checkpoints/{slug}/trust.quarantined-lines"),
    ("trust repair", "checkpoints/{slug}/.ledger-census"),
    # forget's team publish (#600 slice B): one {ts, key, author} row, the
    # canonical hash and never the text, appended to the author's own
    # tombstone sidecar. There is no prose to admit. It used to read as
    # governed only because the same stack frame still held the checkpoint the
    # splice had just admitted, and the publish ran after it; the publish
    # phase now runs second, ahead of every scrub, so the correlation no longer
    # reaches it and the bypass is stated instead of inherited.
    ("forget", "team/local/authors/ada/tombstones.jsonl"),
    # transport ingest (D1): one custody or hold row appended to the machine's
    # own transport ledger. It is not a belief and not a checkpoint: the body
    # passed `peer_messages.admit`, which HOLDS a message whose prose matches a
    # redaction rule instead of redacting it, so `policy.admit_row` (a redact
    # in place for a row that is going to be believed) has nothing to add.
    # The file is declared, durable and written by the INGEST writer only.
    ("transport ingest", "checkpoints/.peers/inbound.jsonl"),
})

# Commands that genuinely cannot be driven headless would be named here with
# a reason — the guard fails on any command lacking BOTH a recipe and a
# SKIPPED entry, so a skip can never be silent.
SKIPPED: dict = {
    ("serve",): (
        "foreground HTTP server: serve_forever() never returns, so the recipe "
        "harness cannot drive it to completion. Its write surface is bounded "
        "by construction — the handler defines only do_GET, and its engine "
        "calls (recall.search, inspector.inspect_item, refutations.listing, "
        "view.relations) are the same paths the `recall`, "
        "`refute`, and `relations` recipes already audit "
        "(tests/ui/test_server_engines.py covers the dispatch). The one "
        "write is /api/recall refreshing the derived recall index."
    ),
}

# Pure log sinks, allowlisted BY FILENAME if one ever lands under an audited
# root. Today they all live under config.log_dir() (outside the roots), so
# this is insurance against a future move, not an active exemption.
# Belief-bearing files — checkpoints, latest/prev pointers, events.jsonl,
# verification.jsonl, forget-hits.jsonl, receipts sidecars, the team mirror —
# are deliberately NOT here.
LOG_SINKS = frozenset({
    "usage.log", "serialize.log", "serialize-crash.log", "recall-error.log",
})

_HEX = re.compile(r"^\.?[0-9a-f]{16,}")


class WriteAudit:
    """Recorder for every Python-level write under the audited roots."""

    def __init__(self):
        self.command = "<fixture>"
        self.records = []       # (command, root_label, rel Path, governed, frames)
        self.placeholders = {}  # literal path part -> "{placeholder}"
        self._roots = []        # (label, absolute base) — raw + resolved forms
        self._admitted_ids = set()
        self._admitted_refs = []   # strong refs pin id()s against reuse
        self._local = threading.local()

    def add_root(self, label, base: Path):
        for form in {Path(os.path.abspath(base)), Path(os.path.abspath(base)).resolve()}:
            self._roots.append((label, form))

    def admit(self, obj):
        self._admitted_refs.append(obj)
        self._admitted_ids.add(id(obj))

    # -- recording ---------------------------------------------------------

    def _under_roots(self, path):
        for p in {Path(os.path.abspath(path)), Path(os.path.abspath(path)).resolve()}:
            for label, base in self._roots:
                try:
                    return label, p.relative_to(base)
                except ValueError:
                    continue
        return None

    def record(self, path):
        hit = self._under_roots(path)
        if hit is None:
            return
        label, rel = hit
        governed = False
        frames = []
        fr = sys._getframe(1)
        while fr is not None:
            mod = fr.f_globals.get("__name__", "")
            name = fr.f_code.co_name
            frames.append(f"{mod}.{name}")
            if mod == "daimon_briefing.policy" and name.startswith("admit_"):
                governed = True
            elif not governed and mod.startswith("daimon_briefing"):
                try:
                    if any(id(v) in self._admitted_ids
                           for v in fr.f_locals.values()):
                        governed = True
                except Exception:
                    pass
            fr = fr.f_back
        self.records.append((self.command, label, rel, governed, tuple(frames)))

    # -- classification ----------------------------------------------------

    def pattern(self, label, rel: Path) -> str:
        parts = rel.parts
        if label == "checkpoints" and parts and parts[0] == ".chunk-cache":
            return "checkpoints/.chunk-cache/*"
        normed = [self.placeholders.get(p, "{hash}" if _HEX.match(p) else p)
                  for p in parts]
        return "/".join([label] + normed)

    def bypasses(self) -> set:
        return {(cmd, self.pattern(label, rel))
                for cmd, label, rel, governed, _ in self.records
                if not governed and rel.name not in LOG_SINKS}

    def governed(self):
        return [(cmd, label, rel) for cmd, label, rel, governed, _
                in self.records if governed]


@pytest.fixture
def write_audit(monkeypatch):
    """Install the write audit: record every write under the checkpoint/team
    roots, and register every object the policy seam admits."""
    audit = WriteAudit()
    audit.add_root("checkpoints", config.checkpoint_dir())
    audit.add_root("team", config.team_dir())

    orig_atomic = store._atomic_write

    def rec_atomic(path, blob, **kwargs):
        audit.record(path)
        audit._local.in_atomic = True    # its inner write_text re-opens the
        try:                             # .tmp twin — one write, one record
            return orig_atomic(path, blob, **kwargs)
        finally:
            audit._local.in_atomic = False

    monkeypatch.setattr(store, "_atomic_write", rec_atomic)

    orig_open = Path.open

    def rec_open(self, mode="r", *args, **kwargs):
        if (any(c in mode for c in "wax+")
                and not getattr(audit._local, "in_atomic", False)):
            audit.record(self)
        return orig_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", rec_open)

    orig_admit_checkpoint = policy.admit_checkpoint

    def rec_admit_checkpoint(checkpoint, forgotten_keys):
        audit.admit(checkpoint)
        return orig_admit_checkpoint(checkpoint, forgotten_keys)

    monkeypatch.setattr(policy, "admit_checkpoint", rec_admit_checkpoint)

    orig_admit_row = policy.admit_row

    def rec_admit_row(row, redact_fields=(), redact_fn=None):
        audit.admit(row)
        return orig_admit_row(row, redact_fields=redact_fields,
                              redact_fn=redact_fn)

    monkeypatch.setattr(policy, "admit_row", rec_admit_row)
    return audit


# ---------------------------------------------------------------------------
# Command enumeration + drive recipes
# ---------------------------------------------------------------------------

_iter_commands = _leaves.iter_commands   # shared with the read census


def _assert_ratchet(observed: set):
    new = observed - KNOWN_BYPASSES
    stale = KNOWN_BYPASSES - observed
    assert not new, (
        "UNGOVERNED WRITE(S) outside the ratchet — a write path reached "
        "checkpoint/team bytes without a policy.admit_* admission. Route it "
        f"through the seam (or, if deliberate, ratchet it): {sorted(new)}")
    assert not stale, (
        "stale KNOWN_BYPASSES entries — these bypasses were not observed, so "
        "either the bypass was closed (delete the entry: the ratchet must "
        "shrink truthfully) or the recipe stopped exercising its write path "
        f"(fix the recipe): {sorted(stale)}")


# Item texts the recipes key on.
_T_GATEWAY = "Adopt the gateway seam for all writes"
_T_FORGET = "Retire the legacy uploader path"
_T_KEEP = "Keep the ratchet honest in tests"
_T_SER = "Serialize goes through the gateway too"
_T_HEAL = "Heal rejoins the governed store"
_Q1 = "Which commands still bypass the seam"
_B1 = "The seam sees every governed write"


def _cp_json(session_id, decisions, questions=(_Q1,)):
    return json.dumps({
        "session_id": session_id,
        "working_context": {
            "active_topic": {"text": "Write-audit guard drive", "trust": "inferred"},
            "open_questions": [{"text": q, "trust": "inferred"} for q in questions],
            "recent_decisions": [{"text": d, "trust": "inferred"} for d in decisions],
        },
        "epistemic_snapshot": {
            "strong_beliefs": [{"text": _B1, "trust": "inferred"}],
            "uncertainties": [],
        },
    })


def _setup_env(tmp_path, monkeypatch):
    """Project + HOME isolation for the drive. conftest already isolates every
    DAIMON_* path; HOME covers hooks/skill installs (they write under ~)."""
    proj = tmp_path / "proj"
    proj.mkdir(exist_ok=True)
    (proj / "mod.py").write_text("def fn():\n    return 1\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("DAIMON_PROJECT_DIR", str(proj))
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    return proj


def _ids_by_text(proj):
    cp = store.read_latest_body(project_dir=str(proj), route=store.Route.OWN,
                                admit=store.Admit.ANY)
    out = {}
    for section, key in schema.ITEM_LISTS:
        for item in ((cp or {}).get(section) or {}).get(key) or []:
            if isinstance(item, dict) and item.get("id"):
                out[str(item.get("text") or "")] = item["id"]
    return out


def _transcript_copy(tmp_path, name):
    dst = tmp_path / name
    dst.write_text((FIXTURES / "sample_transcript.md").read_text(encoding="utf-8"),
                   encoding="utf-8")
    return dst


def _drive_all(audit, tmp_path, monkeypatch, proj):
    """Drive every command with minimal valid args, in dependency order.
    Each recipe asserts its rc so a broken drive can never silently stop
    exercising a write path."""
    ctx = {}

    def run(argv, want_rc, stdin=None, env=(), chat=None):
        with monkeypatch.context() as m:
            for k, v in env:
                m.setenv(k, v)
            if stdin is not None:
                m.setattr(sys, "stdin", io.StringIO(stdin))
            if chat is not None:
                m.setattr(cli, "_chat", chat)
            rc = cli.main(argv)
        assert rc == want_rc, f"{argv} -> rc {rc}, wanted {want_rc}"

    def r_write_checkpoint():
        run(["write-checkpoint"], 0,
            stdin=_cp_json("S-seed", [_T_GATEWAY, _T_FORGET, _T_KEEP]))
        ctx["ids"] = _ids_by_text(proj)

    def r_team_init():
        if shutil.which("git") is None:  # matches test_teamsync's requirement
            pytest.skip("git not on PATH — team recipes need it")
        bare = tmp_path / "origin" / "team-mem.git"
        bare.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)],
                       check=True, capture_output=True, timeout=30)
        remote = teamsync.remote_slug(str(bare))
        audit.placeholders[remote] = "{remote}"
        run(["team", "init", str(bare)], 0)
        # Team mirroring ON for the rest of the drive, so write_checkpoint's
        # dual-write path into team_dir is exercised (and must be governed).
        monkeypatch.setenv("DAIMON_TEAM", "1")

    def r_serialize():
        ts = _transcript_copy(tmp_path, "guard-serialize.md")
        # Force the CHUNKED path so the pre-admission chunk cache write is
        # observed (and ratcheted) instead of silently uncovered.
        run(["serialize", str(ts)], 0,
            env=(("DAIMON_CHUNK_LINES", "3"), ("DAIMON_CHUNK_OVERLAP", "0"),
                 ("DAIMON_CHUNK_CONCURRENCY", "1")),
            chat=FakeChat(_cp_json("x", [_T_GATEWAY, _T_FORGET, _T_KEEP, _T_SER])))
        ctx["ids"] = _ids_by_text(proj)

    def r_import():
        # #1236: the import verb's only writes are `_run_serialize`'s, the
        # path `serialize` above already drives, plus the ledger marker in
        # serialize.log (a log sink outside the audited roots). A jsonl
        # transcript whose rows record the project as their cwd, old enough
        # to clear the live window; single-pass, so the chunk-cache bypass
        # stays ratcheted under `serialize` where it is justified.
        rows = []
        for i in range(4):
            role = "user" if i % 2 == 0 else "assistant"
            rows.append({"type": role, "cwd": str(proj),
                         "message": {"role": role, "content": f"turn {i}"},
                         "timestamp": "2026-07-01T10:00:00Z"})
        ts = tmp_path / "guard-import.jsonl"
        ts.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        os.utime(ts, (1782000000, 1782000000))
        run(["import", "--project", str(proj), "--transcript", str(ts)], 0,
            chat=FakeChat(_cp_json("x", [_T_GATEWAY, _T_KEEP])))
        assert store.read_checkpoint("guard-import") is not None

    def r_brief():
        run(["brief"], 0)

    def r_anchor():
        run(["anchor", "mod.py", "fn", "--attach", "gateway seam"], 0)

    def r_recall():
        run(["recall", "gateway"], 0)

    def r_why():
        # #502: trust inspection is read-only apart from usage telemetry.
        run(["why", ctx["ids"][_T_GATEWAY]], 0)

    def r_diff():
        # #975: the chain reader. Read-only apart from usage telemetry, and
        # the recipe drives the DEFAULT pair so the pointer walk runs.
        run(["diff"], 0)

    def r_blame():
        # #975: the lineage reader, driven against a real stamped id so the
        # occurrence walk and the event fold both run.
        run(["blame", ctx["ids"][_T_GATEWAY]], 0)

    def r_projects():
        run(["projects"], 0)

    def r_bucket_migrate():
        # #963: the MERGE path, driven end to end — a legacy bucket beside a
        # live one is the case that reads and rewrites bytes, so it is the one
        # worth auditing. A symlinked twin of the project directory reproduces
        # the pre-0.42.0 rule exactly: the literal path slugs one way, the
        # resolved path another.
        link = tmp_path / "proj-link"
        if not link.exists():
            link.symlink_to(proj, target_is_directory=True)
        audit.placeholders[buckets.target_slug(str(link))] = "{slug}"
        legacy = config.checkpoint_dir() / (buckets.legacy_slug(str(link)) or "")
        legacy.mkdir(parents=True, exist_ok=True)
        # Planted through the BUILTIN open, which this audit deliberately does
        # not patch (see the module docstring): the fixture's own setup must
        # not be recorded as a write by the command under audit.
        for name in ("events.jsonl", "refutations.jsonl"):
            with open(legacy / name, "w", encoding="utf-8") as fh:
                fh.write('{"event_id": "e-migrated"}\n')
        # A REAL pointer copy, and the lock sidecar every real bucket carries.
        # The pointer is a copy of one the store actually wrote in this drive,
        # never a hand-built dict: an invented payload is how the identity
        # rule was first written against a shape the store never produces
        # (#963 review). The lock is what made the merge non-idempotent, so
        # the second run below is only a real idempotence check with it
        # present.
        live = config.checkpoint_dir() / (buckets.target_slug(str(link)) or "")
        with open(live / "latest.json", encoding="utf-8") as fh:
            pointer = json.loads(fh.read())
        pointer["created"] = "2020-01-01T00:00:00Z"
        pointer["project_slug"] = legacy.name
        # A DISTINCT session, so the merge admits it into a free slot and the
        # audit sees the pointer write. A copy of a session the target already
        # holds is absorbed without writing anything, which would leave this
        # recipe auditing no pointer path at all.
        pointer["session_id"] = "S-legacy-only"
        with open(legacy / "latest.json", "w", encoding="utf-8") as fh:
            fh.write(json.dumps(pointer))
        with open(legacy / ".pointer.lock", "a", encoding="utf-8"):
            pass
        # A chain with room for the union of both buckets: overflow is a
        # separate behavior with its own tests, and a recipe that hit it would
        # audit a partial merge instead of a complete one.
        history = (("DAIMON_CHECKPOINT_HISTORY", "9"),)
        run(["bucket", "migrate", f"--project={link}"], 0, env=history)
        # Idempotent by contract: the legacy bucket is gone, so the second run
        # has nothing to move and writes nothing at all.
        assert not legacy.exists(), "the merge left the legacy bucket standing"
        run(["bucket", "migrate", f"--project={link}"], 0, env=history)

    def r_bucket_merge():
        # Slice 3b: an abandoned bucket folded into a live one. Both are
        # planted through the BUILTIN open (see the migrate recipe), so the
        # fixture's own setup is not recorded as a write by the command under
        # audit. The abandoned bucket's recorded root does not exist, so no
        # --force is needed, and its one pointer is newer than the target's
        # latest, so the merge exercises the promotion (latest and prev-1
        # writes) as well as the ledger append.
        base = config.checkpoint_dir()
        into = base / "-guard-merge-main"
        gone = base / "-guard-merge-gone"
        for d in (into, gone):
            d.mkdir(parents=True, exist_ok=True)
            audit.placeholders[d.name] = "{slug}"
        with open(gone / "root", "w", encoding="utf-8") as fh:
            fh.write(str(tmp_path / "no-such-folder") + "\n")
        with open(gone / "events.jsonl", "w", encoding="utf-8") as fh:
            fh.write('{"event_id": "e-gone-merged"}\n')
        with open(into / "latest.json", "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"session_id": "S-merge-main",
                                 "created": "2020-01-01T00:00:00Z",
                                 "project_slug": into.name}))
        with open(gone / "latest.json", "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"session_id": "S-merge-gone",
                                 "created": "2021-01-01T00:00:00Z",
                                 "project_slug": gone.name}))
        run(["bucket", "merge", f"--from={gone.name}", f"--into={into.name}",
             "--apply"], 0)
        assert not gone.exists(), "the merge left the folded bucket standing"
        assert json.loads((into / "latest.json").read_text(
            encoding="utf-8"))["session_id"] == "S-merge-gone"

    def r_bucket_stamp():
        # Slice 3b: every stamped bucket in the drive's store gains an identity
        # record: locations, an origin URL without credentials, a commit hash
        # and a folder name, declared audit-exempt in surfaces.py and written
        # through the builtin open and a link, like `root`, so the audit
        # observes nothing here (a new bypass would still fail the ratchet).
        run(["bucket", "stamp", "--apply"], 0)
        assert any((d / "identity").is_file()
                   for d in store.bucket_dirs().buckets)

    def r_bucket_adopt():
        # Slice 4b: a bucket whose recorded folder is gone is bound to the one
        # it lives in now. Planted through the builtin open (see the migrate
        # recipe); the rewrite is the atomic `root` swap and the identity
        # record, both already declared, so the audit must observe no write
        # the registry does not know.
        base = config.checkpoint_dir()
        gone = base / "-guard-adopt-gone"
        gone.mkdir(parents=True, exist_ok=True)
        audit.placeholders[gone.name] = "{slug}"
        with open(gone / "root", "w", encoding="utf-8") as fh:
            fh.write(str(tmp_path / "no-such-folder-adopt") + "\n")
        # A folder no other recipe's bucket records (adopt refuses one that
        # another bucket already holds).
        here = tmp_path / "adopt-target"
        here.mkdir(exist_ok=True)
        run(["bucket", "adopt", f"--bucket={gone.name}", f"--path={here}",
             "--apply"], 0)
        assert (gone / "root").read_text(encoding="utf-8").strip() == \
            os.path.realpath(here)

    def r_bucket_remap():
        # Slice 4b: every bucket under a folder that is gone moves under the
        # folder that exists. One bucket, one rewrite, then the idempotent
        # rerun writes nothing at all.
        base = config.checkpoint_dir()
        old_home = tmp_path / "old-home-remap"
        new_home = tmp_path / "new-home-remap"
        (new_home / "p").mkdir(parents=True, exist_ok=True)
        moved = base / "-guard-remap-moved"
        moved.mkdir(parents=True, exist_ok=True)
        audit.placeholders[moved.name] = "{slug}"
        with open(moved / "root", "w", encoding="utf-8") as fh:
            fh.write(str(old_home / "p") + "\n")
        argv = ["bucket", "remap", f"--from={old_home}", f"--to={new_home}",
                "--apply"]
        run(argv, 0)
        assert (moved / "root").read_text(encoding="utf-8").strip() == \
            os.path.realpath(new_home / "p")
        run(argv, 0)

    def r_bucket_doctor():
        run(["bucket", "doctor"], 0)

    def r_slug():
        # #913: drives the command so the audit proves it makes no
        # ungoverned write, same as every other recipe here.
        run(["slug", str(proj)], 0)

    def r_refute_add():
        subject = "The original receipt design"
        scope = "carried-item receipt tiers"
        run([
            "refute", "add", "--subject", subject,
            "--verdict", "whole-file hashes do not prove span claims",
            "--scope", scope, "--anchor", "issue:502",
            "--evidence", "measurement:566/623 origin misses",
            "--by", "agent",
        ], 0)
        ctx["refutation_id"] = refutations.make_id(subject, scope)

    def r_refute_ratify():
        run(["refute", "ratify", ctx["refutation_id"]], 0)

    def r_refute_revise():
        run([
            "refute", "revise", ctx["refutation_id"],
            "--verdict", "file hashes still do not prove individual claims",
            "--evidence", "measurement:second corpus",
            "--ratify",
        ], 0)

    def r_refute_overturn():
        run([
            "refute", "overturn", ctx["refutation_id"],
            "--evidence", "measurement:contrary replay", "--by", "agent",
        ], 0)

    def r_refute_show():
        run(["refute", "show", ctx["refutation_id"]], 0)

    def r_refute_list():
        run(["refute", "list"], 0)

    def r_refute_search():
        run(["refute", "search", "receipt"], 0)

    def r_refute_guard():
        run(["refute", "guard", "revisit", "#502"], 0)

    def r_ruling_propose():
        subject = "public posts"
        scope = "publishing"
        run([
            "ruling", "propose", "--subject", subject,
            "--verdict", "internal numbers never appear in public posts",
            "--scope", scope, "--evidence", "issue:693", "--by", "agent",
        ], 0)
        ctx["ruling_id"] = refutations.make_id(subject, scope)

    def r_ruling_ratify():
        # The confirm prompt is part of the write path: ratification binds
        # the append to the text it displayed.
        monkeypatch.setattr("builtins.input", lambda prompt="": "y")
        run(["ruling", "ratify", ctx["ruling_id"]], 0)

    def r_ruling_revise():
        run([
            "ruling", "revise", ctx["ruling_id"],
            "--verdict", "internal numbers never ship in public posts",
            "--evidence", "issue:693",
        ], 0)

    def r_ruling_retire():
        run(["ruling", "retire", ctx["ruling_id"]], 0)

    def r_ruling_check_try():
        # #943: the one ruling verb that EXECUTES the body, so it needs a
        # ruling that actually carries one. Proposed rather than ratified —
        # trying a candidate before a human arms it is the verb's purpose,
        # and it keeps this recipe off the ruling cap's ratify path.
        body = tmp_path / "try-gate.sh"
        body.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        subject = "check-try subject"
        run([
            "ruling", "propose", "--subject", subject,
            "--verdict", "a rule whose check exits clean",
            "--scope", "publishing", "--evidence", "issue:943", "--by", "agent",
            "--check-body-file", str(body), "--check-match", "gh pr create",
        ], 0)
        run(["ruling", "check", "try",
             refutations.make_id(subject, "publishing"),
             "--command", "gh pr create --title x"], 0)

    def r_ruling_show():
        run(["ruling", "show", ctx["ruling_id"]], 0)

    def r_ruling_list():
        run(["ruling", "list"], 0)

    def r_ruling_checks():
        # #943 slice 5: a read. It folds the firing log and grades the
        # manifest, and neither is under an audited root, but the registry is
        # about every leaf verb being exercised.
        run(["ruling", "checks"], 0)

    def r_amend_propose():
        # Runs BEFORE r_resolve in the recipe order: propose binds against
        # the LIVE unresolved item, and _T_KEEP is resolved later.
        evidence = "the follow-up PR merged"
        run(["amend", ctx["ids"][_Q1], "--change", "progressed",
             "--evidence", evidence, "--by", "agent"], 0)
        ctx["amendment_id"] = amendments.make_id(
            ctx["ids"][_Q1], "progressed", evidence)

    def r_amend_ratify():
        run(["amend", "ratify", ctx["amendment_id"]], 0)

    def r_amend_reject():
        evidence = "the scope moved to a follow-up"
        run(["amend", ctx["ids"][_Q1], "--change", "changed",
             "--evidence", evidence, "--by", "agent"], 0)
        run(["amend", "reject",
             amendments.make_id(ctx["ids"][_Q1], "changed", evidence),
             "--note", "wrong item"], 0)

    def r_amend_list():
        run(["amend", "list"], 0)

    def r_trust_propose():
        text = "the deploy runbook step was quietly fabricated by the agent"
        run(["trust", "propose", "--text", text, "--kind", "decision",
             "--reason", "no matching PR anywhere",
             "--evidence", "issue:1109", "--by", "agent"], 0)
        ctx["trust_id"] = trust.make_id(
            "decision", store.project_slug(str(proj)), trust.value_key(text))

    def r_trust_show():
        run(["trust", "show", ctx["trust_id"]], 0)

    def r_trust_list():
        run(["trust", "list"], 0)

    def r_trust_confirm():
        # No `--by agent`: isatty is patched True for this whole drive
        # (line ~89), so the human path is exercised here — the same
        # posture `r_ruling_ratify` already holds.
        run(["trust", "confirm", ctx["trust_id"]], 0)

    def r_trust_dismiss():
        # confirm (above) already moved ctx["trust_id"] to active, and
        # dismiss only accepts a CANDIDATE — a fresh, distinct value.
        text = "a second fabricated claim nobody actually reviewed"
        run(["trust", "propose", "--text", text, "--kind", "belief",
             "--reason", "no supporting evidence",
             "--evidence", "issue:1109", "--by", "agent"], 0)
        dismiss_id = trust.make_id(
            "belief", store.project_slug(str(proj)), trust.value_key(text))
        run(["trust", "dismiss", dismiss_id], 0)

    def r_trust_release():
        # ctx["trust_id"] is active after r_trust_confirm; release lifts it.
        run(["trust", "release", ctx["trust_id"]], 0)

    def r_trust_republish():
        # A person at the (patched) terminal re-sends the standing
        # quarantines; no team is enabled in this drive, so nothing is
        # written and the verb says so.
        run(["trust", "republish"], 0)

    def _plant_torn(ledger_path):
        # builtin open(), not Path.open: the audit patches the latter, and
        # this is the fixture breaking the ledger, not a daimon write.
        with open(ledger_path, "ab") as handle:
            handle.write(b'{"torn": "cut off mid-row\n')

    def r_trust_repair():
        _plant_torn(trust._path(str(proj)))
        run(["trust", "repair"], 0)

    def r_ledger_repair():
        hits = trust._path(str(proj)).with_name("forget-hits.jsonl")
        _plant_torn(hits)
        run(["ledger", "repair", "forget-hits"], 0)

    def _open_request(ask):
        # Self-addressed: the drive's own project is the one bucket that
        # exists, and `--to` takes the project DIRECTORY (a real slug starts
        # with '-', which argparse would read as an option).
        run(["request", "open", "--to", str(proj), "--ask", ask,
             "--why", "the release note depends on it", "--blocking",
             "--by", "agent"], 0)
        newest = max(requests.records(project_dir=str(proj)).values(),
                     key=lambda r: r["created_at"])
        return newest["request_id"]

    def r_request_open():
        ctx["request_id"] = _open_request("publish the 0.32 schema")

    def r_request_revise():
        run(["request", "revise", ctx["request_id"],
             "--ask", "publish the 0.32 schema before Friday",
             "--by", "agent"], 0)

    def r_request_withdraw():
        # Its own ask: a withdrawn request is final, and the recipes after
        # this one decide `ctx["request_id"]`.
        known = set(requests.records(project_dir=str(proj)))
        run(["request", "open", "--to", str(proj), "--ask",
             "publish the 0.33 schema", "--why", "the release note needs it",
             "--by", "agent"], 0)
        (taken_back,) = set(requests.records(project_dir=str(proj))) - known
        run(["request", "withdraw", taken_back,
             "--reason", "no longer needed", "--by", "agent"], 0)

    def r_request_severity():
        # Its own ask, so the recipes after this one still decide
        # `ctx["request_id"]` with the severity it opened with.
        known = set(requests.records(project_dir=str(proj)))
        run(["request", "open", "--to", str(proj), "--ask",
             "publish the 0.34 schema", "--why", "the release note needs it",
             "--by", "agent"], 0)
        (raised,) = set(requests.records(project_dir=str(proj))) - known
        run(["request", "severity", raised, "high",
             "--reason", "the release waits on it", "--by", "agent"], 0)

    def r_request_needs_info():
        run(["request", "needs-info", ctx["request_id"],
             "--note", "which schema version"], 0)

    def r_request_suppress():
        run(["request", "suppress", ctx["request_id"],
             "--note", "not this week"], 0)

    def r_request_accept():
        run(["request", "accept", ctx["request_id"]], 0)

    def r_request_reply():
        # #1117: between accept and done on purpose: recipes run in insertion
        # order and a reply only lands on an ACCEPTED record.
        run(["request", "reply", ctx["request_id"],
             "--note", "schema merged, client regen next",
             "--evidence", "PR 12", "--by", "agent"], 0)

    def r_request_done():
        run(["request", "done", ctx["request_id"],
             "--evidence", "the schema shipped in 0.32.0", "--by", "agent"], 0)

    def r_request_reject():
        # A fresh record: rejection is sticky, so it cannot reuse the one the
        # accept/done recipes above already settled.
        run(["request", "reject", _open_request("rewrite the client SDK"),
             "--note", "out of scope this quarter"], 0)

    def r_request_list():
        run(["request", "list"], 0)

    def r_request_inbox():
        # Read-only pull, self-addressed like _open_request above so the one
        # bucket the drive owns is both sender and recipient.
        run(["request", "inbox"], 0)

    def r_request_admission_epoch():
        # #1461: a constant of the admission grammar, read-only.
        run(["request", "admission-epoch"], 0)

    def r_transport_ingest():
        # D1: one message from another person's machine, body on stdin. The
        # envelope is the one `peer show` reads next.
        body = json.dumps({
            "v": 1, "type": "opened", "org": "org-guard", "request_id":
            "q-0123456789ab", "revision": 1, "requester": "member-ana",
            "event_id": "a" * 32, "addressee": "member-luis",
            "kind_requested": "work", "blocking": False,
            "severity": "normal", "ask": "review the proposal",
            "why": "it blocks the note"}, sort_keys=True,
            separators=(",", ":")).encode()
        with monkeypatch.context() as m:
            m.setattr(sys, "stdin", types.SimpleNamespace(
                buffer=io.BytesIO(body), isatty=lambda: False))
            rc = cli.main(["transport", "ingest", "--envelope-id", "env-g",
                           "--org", "org-guard", "--sender-kid", "K" * 43,
                           "--sender-person", "member-ana",
                           "--recipient-kid", "R" * 43,
                           "--recipient-person", "member-luis",
                           "--content-type", "daimon.request/1"])
        assert rc == 0

    def r_request_peer_list():
        run(["request", "peer", "list"], 0)

    def r_request_peer_show():
        run(["request", "peer", "show", "env-g"], 0)

    def r_request_inject():
        # #756: the live-delivery hook backend. Self-addressed like
        # `r_request_inbox` so the one bucket the drive owns is both sender
        # and recipient. The flag is OFF by default and the command returns
        # before touching the ledger, so the write this guard must observe —
        # the `delivered` stamp — only happens with it explicitly on.
        _open_request("ship the delivery stamp")
        run(["request-inject", "--session", "S-live"], 0,
            env=(("DAIMON_LIVE_DELIVERY", "1"),))

    def _seed_relation():
        # Proposals are not CLI-exposed (lab/serializer writers only), so the
        # verdict drives seed one candidate through the module seam — the
        # write the guard must observe is the VERDICT row the CLI appends.
        ctx["relation_id"] = relations.propose(
            type_="revision-of",
            from_endpoint={"session_id": "S1", "field": "recent_decisions",
                           "item_id": ctx["ids"][_T_KEEP]},
            to_endpoint={"session_id": "S1", "field": "recent_decisions",
                         "item_id": "r-feedbeef1234"},
            matched_by=["carry-absolute"],
            matcher_version="guard-drive",
            channel="lab-import",
            project_dir=proj,
        )

    def r_relations_list():
        _seed_relation()
        run(["relations", "list"], 0)

    def r_relations_show():
        run(["relations", "show", ctx["relation_id"]], 0)

    def r_relations_confirm():
        run(["relations", "confirm", ctx["relation_id"]], 0)

    def r_relations_reject():
        run(["relations", "reject", ctx["relation_id"]], 0)

    def r_relations_retract():
        run(["relations", "confirm", ctx["relation_id"]], 0)
        run(["relations", "retract", ctx["relation_id"]], 0)

    def r_resolve():
        run(["resolve", ctx["ids"][_T_KEEP], "--note", "shipped"], 0)

    def r_forget():
        # #599: events.jsonl holds the target's text as `item_text`, so the
        # forget below must REWRITE the ledger (the one ratified rewrite of
        # the append-only file), not just append its tombstone, so that write
        # is observed and asserted governed. `resolve` no longer writes the
        # text (the id is the reference), so the row is the one a ledger
        # written before that holds, planted through the real appender.
        run(["resolve", ctx["ids"][_T_FORGET], "--note", "obsolete"], 0)
        assert store.append_event(
            ctx["ids"][_T_FORGET], "resolved", item_text=_T_FORGET,
            project_dir=proj, source="cli", writer=Writer.HUMAN)
        run(["forget", ctx["ids"][_T_FORGET], "--reason", "stale"], 0)

    def r_unforget():
        # a lift needs a standing forget in the same environment: the one the
        # `forget` recipe above made. It appends `reopened:unforget` rows on
        # every ref that carries the key; each row is admitted like any
        # events row, so the lift is governed by the seam too.
        run(["unforget", ctx["ids"][_T_FORGET], "--reason", "wrong one"], 0)

    def r_reverify():
        run(["reverify", ctx["ids"][_T_KEEP], "--evidence",
             "checked the release page"], 0)

    def r_log():
        run(["log", "--text", "cut the release"], 0)

    def r_handoff():
        # #523: the baton writes a ref-less handoff event; append_event's
        # policy.admit_row is the frame. Clear writes a second event.
        run(["handoff", "ship the baton first"], 0)
        run(["handoff", "--clear"], 0)

    def r_loops():
        # #480 slice 1: pure read — lists open, briefable loop items with ids.
        # No write path of its own, but drive it anyway so a future regression
        # (e.g. it starts writing) trips this guard immediately.
        run(["loops"], 0)

    def r_loops_add():
        # Opening a loop mid-session appends ONE `opened` row; append_event's
        # policy.admit_row is the frame, as for the baton.
        run(["loops", "add", "wire the retry into the uploader", "--by",
             "agent"], 0)

    def r_loops_block():
        # A blocker statement appends ONE `loop-link` row on a namespaced ref;
        # append_event's policy.admit_row is the frame, as for `loops add`.
        from daimon_briefing import loops
        a = loops.open_loop(proj, "wire the retry into the uploader",
                            source="agent")
        b = loops.open_loop(proj, "rotate the signing keys first",
                            source="agent")
        run(["loops", "block", a.loop_id, "--blocked-by", b.loop_id, "--by",
             "agent"], 0)

    def r_decide():
        # #766: pure read — the human's queue, composed over ledgers that
        # already exist. Driven here for the same reason as `loops`, and for
        # one more: `decide` must never stamp `surfaced`. That anchor drives
        # `is_stale`, so a stamping reader would age an ask out of the agent's
        # panel because a human looked at it. This guard is where that
        # regression surfaces.
        run(["decide"], 0)

    def r_recall_inject():
        run(["recall-inject", "--session", "S-live"], 0,
            stdin="anything about the gateway seam?")

    def r_action_recall():
        # #1031: the shell command is the query. An allowlisted verb, so the
        # drive reaches the index read instead of stopping at the verb gate —
        # which is exactly where a future write would hide.
        run(["action-recall", "--session", "S-live"], 0,
            stdin="kubectl exec -it deploy/gateway -n prod -- sh")

    def r_status():
        run(["status"], 0)

    def r_verify_receipt():
        run(["verify-receipt"], 2)  # rc 2 = unable (receipts off — no sidecar)

    # rc 3 = nothing checkable (#944). The drive's corpus carries no verbatim
    # item with a resolvable source, and this guard is about writes, not about
    # what the audit concluded.
    def r_audit_quotes():
        run(["audit-quotes"], 3)

    def r_audit_quotes_grouped():
        # #598: same command, moved under the `audit` group.
        run(["audit", "quotes"], 3)

    def r_audit_privacy():
        # #598: read-only tombstone residue audit. r_forget already scrubbed
        # one item for real by this point in the drive.
        run(["audit", "privacy"], 0)

    def r_heal():
        # Seed a FAILED session with the ledger's own documented line shapes
        # (spawn + error result), then heal re-serializes it for real. The
        # canned checkpoint re-asserts the forgotten value, so the forget gate
        # drops it inside write_checkpoint and the forget-hits sink is
        # exercised under audit.
        heal_md = _transcript_copy(tmp_path, "guard-heal.md")
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        log_dir = config.log_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        with (log_dir / "serialize.log").open("a", encoding="utf-8") as f:
            f.write(f"{stamp} session-end: spawned serialize for guard-heal "
                    f"(reason: exit, project: {proj}) (transcript: {heal_md})\n")
            f.write(f"error: canned failure (transcript: {heal_md}) after 1s\n")
        run(["heal"], 0, chat=FakeChat(_cp_json("x", [_T_HEAL, _T_FORGET])))
        stored = store.read_checkpoint("guard-heal")
        texts = json.dumps(stored)
        assert _T_HEAL in texts
        assert _T_FORGET not in texts  # forget gate dropped the re-assertion

    def r_team_sync():
        run(["team", "sync"], 0)

    def r_team_status():
        run(["team", "status"], 0)

    def r_configure():
        run(["configure", "--backend", "command", "--command", "true",
             "--output", "text"], 0)

    def r_stats():
        run(["stats"], 0)

    def r_check_sync():
        # #943: writes under ~/.daimon/checks, outside both audited roots, so
        # the guard sees no write here. Driven anyway because the registry is
        # about every leaf verb being exercised, not only the ones that land
        # inside the checkpoint store.
        run(["check", "sync"], 0)
        # #943 slice 5: the audit half of the same leaf, driven so a flag
        # that reads the ledger and the manifest is exercised under the
        # guard rather than trusted to be read-only because it says so.
        run(["check", "sync", "--check"], 0)

    def r_hooks_list():
        run(["hooks", "list"], 0)

    def r_hooks_install():
        run(["hooks", "install", "windsurf"], 0)  # HOME is tmp-isolated

    def r_hooks_remove():
        # #988: exercised against a HOME with no Kimi config at all, which is
        # the no-op branch. It still has to be under the guard: the branch
        # that DOES write backs up and rewrites config.toml, and this recipe
        # is what proves the verb declares its write shape either way.
        run(["hooks", "remove", "kimi"], 0)  # HOME is tmp-isolated

    def r_hooks_status():
        run(["hooks", "status"], 0)

    def r_skill_list():
        run(["skill", "list"], 0)

    def r_skill_show():
        run(["skill", "show"], 0)

    def r_skill_status():
        # #1006: an audit, so it writes nothing and its exit code reports what
        # it found. Installed by the recipe above, so this machine is current.
        run(["skill", "install", "claude"], 0)
        run(["skill", "status"], 0)

    def r_skill_install():
        run(["skill", "install", "claude"], 0)

    def r_skill_uninstall():
        run(["skill", "uninstall", "claude"], 0)

    def r_mcp_serve():
        run(["mcp", "serve"], 0, stdin="")

    recipes = {
        ("write-checkpoint",): r_write_checkpoint,
        ("team", "init"): r_team_init,
        ("serialize",): r_serialize,
        ("import",): r_import,
        ("brief",): r_brief,
        ("anchor",): r_anchor,
        ("recall",): r_recall,
        ("why",): r_why,
        ("diff",): r_diff,
        ("blame",): r_blame,
        ("projects",): r_projects,
        ("bucket", "migrate"): r_bucket_migrate,
        ("bucket", "merge"): r_bucket_merge,
        ("bucket", "stamp"): r_bucket_stamp,
        ("bucket", "adopt"): r_bucket_adopt,
        ("bucket", "remap"): r_bucket_remap,
        ("bucket", "doctor"): r_bucket_doctor,
        ("slug",): r_slug,
        ("refute", "add"): r_refute_add,
        ("refute", "ratify"): r_refute_ratify,
        ("refute", "revise"): r_refute_revise,
        ("refute", "overturn"): r_refute_overturn,
        ("refute", "show"): r_refute_show,
        ("refute", "list"): r_refute_list,
        ("refute", "search"): r_refute_search,
        ("refute", "guard"): r_refute_guard,
        ("ruling", "propose"): r_ruling_propose,
        ("ruling", "ratify"): r_ruling_ratify,
        ("ruling", "revise"): r_ruling_revise,
        ("ruling", "retire"): r_ruling_retire,
        ("ruling", "show"): r_ruling_show,
        ("ruling", "check", "try"): r_ruling_check_try,
        ("ruling", "checks"): r_ruling_checks,
        ("ruling", "list"): r_ruling_list,
        ("amend", "propose"): r_amend_propose,
        ("amend", "ratify"): r_amend_ratify,
        ("amend", "reject"): r_amend_reject,
        ("amend", "list"): r_amend_list,
        ("trust", "propose"): r_trust_propose,
        ("trust", "show"): r_trust_show,
        ("trust", "list"): r_trust_list,
        ("trust", "confirm"): r_trust_confirm,
        ("trust", "dismiss"): r_trust_dismiss,
        ("trust", "release"): r_trust_release,
        ("trust", "republish"): r_trust_republish,
        ("trust", "repair"): r_trust_repair,
        ("ledger", "repair"): r_ledger_repair,
        ("request", "open"): r_request_open,
        ("request", "revise"): r_request_revise,
        ("request", "withdraw"): r_request_withdraw,
        ("request", "severity"): r_request_severity,
        ("request", "needs-info"): r_request_needs_info,
        ("request", "suppress"): r_request_suppress,
        ("request", "accept"): r_request_accept,
        ("request", "reply"): r_request_reply,
        ("request", "done"): r_request_done,
        ("request", "reject"): r_request_reject,
        ("request", "list"): r_request_list,
        ("request", "inbox"): r_request_inbox,
        ("request", "admission-epoch"): r_request_admission_epoch,
        ("transport", "ingest"): r_transport_ingest,
        ("request", "peer", "list"): r_request_peer_list,
        ("request", "peer", "show"): r_request_peer_show,
        ("relations", "list"): r_relations_list,
        ("relations", "show"): r_relations_show,
        ("relations", "confirm"): r_relations_confirm,
        ("relations", "reject"): r_relations_reject,
        ("relations", "retract"): r_relations_retract,
        ("resolve",): r_resolve,
        ("reverify",): r_reverify,
        ("forget",): r_forget,
        ("log",): r_log,
        ("handoff",): r_handoff,
        ("loops",): r_loops,
        ("loops", "add"): r_loops_add,
        ("loops", "block"): r_loops_block,
        ("decide",): r_decide,
        ("recall-inject",): r_recall_inject,
        ("action-recall",): r_action_recall,
        ("request-inject",): r_request_inject,
        ("status",): r_status,
        ("verify-receipt",): r_verify_receipt,
        ("audit-quotes",): r_audit_quotes,
        ("audit", "quotes"): r_audit_quotes_grouped,
        ("audit", "privacy"): r_audit_privacy,
        ("heal",): r_heal,
        ("team", "sync"): r_team_sync,
        ("team", "status"): r_team_status,
        ("configure",): r_configure,
        ("stats",): r_stats,
        ("check", "sync"): r_check_sync,
        ("hooks", "list"): r_hooks_list,
        ("hooks", "install"): r_hooks_install,
        ("hooks", "remove"): r_hooks_remove,
        ("hooks", "status"): r_hooks_status,
        ("skill", "list"): r_skill_list,
        ("skill", "show"): r_skill_show,
        ("skill", "install"): r_skill_install,
        ("skill", "status"): r_skill_status,
        ("skill", "uninstall"): r_skill_uninstall,
        ("mcp", "serve"): r_mcp_serve,
        # last on purpose: `heal` above asserts the forgotten text stays out,
        # and a lift would let a re-assertion back in
        ("unforget",): r_unforget,
    }

    # No silent skips: every registered command has a recipe or a named SKIPPED
    # entry — a new subcommand fails here until it is covered.
    registered = set(_iter_commands(cli.build_parser()))
    covered = set(recipes) | set(SKIPPED)
    assert covered == registered and not (set(recipes) & set(SKIPPED)), (
        f"command registry / recipe drift — uncovered: "
        f"{sorted(registered - covered)}; phantom recipes: "
        f"{sorted(covered - registered)}")

    for cmd, recipe in recipes.items():
        audit.command = " ".join(cmd)
        recipe()
    return ctx


# ---------------------------------------------------------------------------
# THE GUARD
# ---------------------------------------------------------------------------

def test_every_command_write_carries_an_admit_frame(
        write_audit, tmp_path, monkeypatch, capsys):
    proj = _setup_env(tmp_path, monkeypatch)
    _drive_all(write_audit, tmp_path, monkeypatch, proj)

    _assert_ratchet(write_audit.bypasses())

    # Anti-vacuity: the audit must have SEEN the belief-bearing writes it
    # exists to govern — a fixture that recorded nothing would pass the
    # ratchet trivially.
    governed = write_audit.governed()

    def saw(command, name, label=None):
        return any(cmd == command and rel.name == name
                   and (label is None or lbl == label)
                   for cmd, lbl, rel in governed)

    assert saw("write-checkpoint", "latest.json")   # pointer writes
    assert saw("serialize", "latest.json")          # serialize's store path
    assert saw("serialize", "guard-serialize.json", "team")  # team dual-write
    assert saw("resolve", "events.jsonl")           # admit_row on the ledger
    assert saw("forget", "events.jsonl")            # tombstone append
    assert saw("refute add", "refutations.jsonl")  # negative ledger append
    assert saw("request open", "requests.jsonl")   # cross-project ledger
    assert saw("request reply", "requests.jsonl")  # #1117
    assert saw("request withdraw", "requests.jsonl")  # #1346
    assert saw("request severity", "requests.jsonl")  # #1348
    # #599: the ledger REWRITE (scrub_event_fields) must have run and been
    # governed — not merely the tombstone append hitting the same file.
    assert any(cmd == "forget" and rel.name == "events.jsonl" and governed
               and any(f.endswith("store.scrub_event_fields") for f in frames)
               for cmd, lbl, rel, governed, frames in write_audit.records), \
        "forget never exercised (or never governed) the events.jsonl rewrite"
    assert saw("heal", "forget-hits.jsonl")         # capture-time forget drop
    assert saw("anchor", "latest.json")             # --attach rewrite


def _observed_shapes(audit):
    return {audit.pattern(label, rel)
            for _cmd, label, rel, _governed, _frames in audit.records}


def _undeclared(shapes):
    from daimon_briefing import surfaces
    return sorted(s for s in shapes if surfaces.match(s) is None)


def test_every_observed_write_shape_is_declared(
        write_audit, tmp_path, monkeypatch, capsys):
    """#601: the surface registry ratchet. Every file shape a command writes
    under the audited roots must be DECLARED in surfaces.SURFACES with a
    delete strategy — a new store cannot ship without stating how deletion
    reaches it. (The registry's own hygiene tests live in
    test_surface_registry.py; this is the enforcement side.)"""
    proj = _setup_env(tmp_path, monkeypatch)
    write_audit.placeholders[store.project_slug(str(proj))] = "{slug}"
    _drive_all(write_audit, tmp_path, monkeypatch, proj)
    shapes = _observed_shapes(write_audit)
    # Anti-vacuity (adversarial finding): an empty observation set passes
    # the undeclared check trivially — a broken driver or root registration
    # must fail here, not go green.
    assert len(shapes) >= 5, f"drive observed almost nothing: {shapes}"
    undeclared = _undeclared(shapes)
    assert undeclared == [], \
        f"writes to shapes never declared in surfaces.py: {undeclared}"
    # Known limitation, stated where it bites: the audited roots are the
    # checkpoint store and the team mirror. logs/, recall_seen/, keys/,
    # codex/, windsurf/ writes are not observed here (log appends are
    # ungoverned by design, sqlite writes happen below Python I/O, host
    # hooks run out of process) — their shapes are pinned statically by
    # test_surface_registry.py instead.


def test_registry_ratchet_trips_on_an_undeclared_shape():
    """Sensitivity twin: prove the alarm rings — an empty registry must
    classify every observed shape as undeclared."""
    from unittest import mock

    from daimon_briefing import surfaces
    with mock.patch.object(surfaces, "SURFACES", ()):
        assert _undeclared({"checkpoints/{slug}/events.jsonl"}) \
            == ["checkpoints/{slug}/events.jsonl"]


# ---------------------------------------------------------------------------
# SENSITIVITY — the guard must FAIL when the seam is removed (the #420/#426
# mutation-check precedent: prove the alarm rings, don't assume it).
# ---------------------------------------------------------------------------

def test_guard_trips_when_admit_checkpoint_is_stubbed_out(
        write_audit, tmp_path, monkeypatch, capsys):
    _setup_env(tmp_path, monkeypatch)
    # The mutation: the write boundary loses its admission pipeline entirely
    # (no gates run, nothing is registered as admitted).
    monkeypatch.setattr(policy, "admit_checkpoint",
                        lambda checkpoint, forgotten_keys: [])
    write_audit.command = "write-checkpoint"
    monkeypatch.setattr(sys, "stdin", io.StringIO(_cp_json("S-mut", [_T_GATEWAY])))
    assert cli.main(["write-checkpoint"]) == 0

    stray = write_audit.bypasses() - KNOWN_BYPASSES
    assert stray, "guard is blind: an unadmitted checkpoint write passed"
    assert any(pat.endswith(".json") for _, pat in stray)  # checkpoint bytes


def test_guard_trips_when_admit_row_is_stubbed_out(
        write_audit, tmp_path, monkeypatch, capsys):
    proj = _setup_env(tmp_path, monkeypatch)
    # Seed through the intact seam first, so the ledger append has a target.
    write_audit.command = "<fixture>"
    monkeypatch.setattr(sys, "stdin", io.StringIO(_cp_json("S-seed", [_T_KEEP])))
    assert cli.main(["write-checkpoint"]) == 0
    item_id = _ids_by_text(proj)[_T_KEEP]

    # The mutation: ledger rows stop passing through the admission seam.
    monkeypatch.setattr(policy, "admit_row",
                        lambda row, redact_fields=(), redact_fn=None: row)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)
    write_audit.command = "resolve"
    assert cli.main(["resolve", item_id, "--note", "done"]) == 0

    stray = write_audit.bypasses() - KNOWN_BYPASSES
    assert ("resolve", f"checkpoints/{store.project_slug(str(proj))}/events.jsonl") \
        in stray or any(pat.endswith("events.jsonl") for _, pat in stray), \
        "guard is blind: an unadmitted ledger append passed"


def test_guard_trips_on_a_synthetic_ungoverned_write(write_audit):
    write_audit.command = "rogue"
    p = config.checkpoint_dir() / "some-slug" / "events.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write("{}\n")
    assert ("rogue", "checkpoints/some-slug/events.jsonl") in \
        write_audit.bypasses() - KNOWN_BYPASSES


def test_ratchet_fails_in_both_directions():
    # New bypass -> fails.
    with pytest.raises(AssertionError, match="UNGOVERNED"):
        _assert_ratchet(set(KNOWN_BYPASSES) | {("rogue", "checkpoints/x.json")})
    # Stale entry -> fails (KNOWN_BYPASSES is non-empty by construction).
    with pytest.raises(AssertionError, match="stale"):
        _assert_ratchet(set())
