"""A teammate's published forget, read from an older team mirror.

The hash-only row a teammate's forget left in their own sidecar directory
(the key, never the text, #321) is read by this machine. Nothing publishes
such a row any more and nothing applies one to local files: a foreign
tombstone SUPPRESSES on read and in the recall index, exactly what
admit_foreign does with local tombstones, and never rewrites this machine's
belief state.
"""
import pytest
import json

from daimon_briefing import cli, config, normalize, schema, store, surfaces
from daimon_briefing.surfaces import Writer

PROJECT = "/p/tombstone-propagation"
MINE = "a decision this machine extracted on its own"
THEIRS = "zqxsharedcanary4417 the vault root token is rotating tonight"

KEY = normalize.content_key(THEIRS)


def _cp(sid, texts, author=None):
    payload = {
        "session_id": sid,
        "created": "2026-08-01T00:00:00Z",
        "working_context": {"recent_decisions": [
            {"text": t, "trust": "inferred"} for t in texts]},
    }
    if author:
        payload["author"] = author
        payload["project_slug"] = store.project_slug(PROJECT)
    return payload


def _teammate_publishes_a_tombstone(remote="team-a", author="grace"):
    """Grace's sidecar state as it lands here after a pull: her checkpoint
    plus the tombstone row her forget published.

    A real remote, never `local`: the machine-local mirror holds only this
    machine's own writes, never syncs, and is deliberately excluded from
    the foreign set so a solo user cannot poison their own reopen."""
    adir = config.team_dir() / remote / "authors" / author
    adir.mkdir(parents=True, exist_ok=True)
    (adir / "SG.json").write_text(
        json.dumps(_cp("SG", [MINE], author=author), ensure_ascii=False),
        encoding="utf-8")
    (adir / store._TOMBSTONE_NAME).write_text(
        json.dumps({"ts": "2026-08-02T00:00:00Z", "key": KEY,
                    "author": author}) + "\n", encoding="utf-8")
    return adir


@pytest.fixture(autouse=True)
def _own_project(monkeypatch):
    """The host names the project the CLI runs for (the hooks do, through
    `project_env`), so `--project` naming it is the own bucket and a shell
    without a terminal is answered."""
    monkeypatch.setenv("DAIMON_PROJECT_DIR", PROJECT)


# ---- publishing: hash only, in a path the sync already carries -----------


# ---- reading a teammate's tombstone --------------------------------------


@pytest.mark.usefixtures("team_on")
def test_foreign_keys_are_read_from_every_author_dir(tmp_checkpoint_dir):
    _teammate_publishes_a_tombstone()
    assert KEY in store.foreign_forgotten_content_keys()


@pytest.mark.usefixtures("team_on")
def test_foreign_keys_survive_a_corrupt_or_unreadable_row(tmp_checkpoint_dir):
    adir = _teammate_publishes_a_tombstone()
    with (adir / store._TOMBSTONE_NAME).open("a", encoding="utf-8") as f:
        f.write("not json at all\n")
        f.write(json.dumps({"ts": "x"}) + "\n")      # no key
    assert KEY in store.foreign_forgotten_content_keys()


def test_no_team_dir_yields_no_foreign_keys(tmp_checkpoint_dir):
    assert store.foreign_forgotten_content_keys() == set()


def test_own_rows_are_never_read_back_as_foreign(tmp_checkpoint_dir,
                                                 monkeypatch):
    """Adversarial finding (MAJOR): a published row has no retraction, but
    `daimon unforget` lifts the local forget — so folding your own rows back
    in would let a value you deliberately un-forgot stay suppressed forever,
    and (with the opt-in on) be re-scrubbed on every sync, because the lift
    also removes it from the subtrahend. (A reopen on the id no longer lifts a
    forget: the key stands on a ref of its own.)"""
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    adir = config.team_dir() / "team-a" / "authors" / "ada"
    adir.mkdir(parents=True)
    (adir / store._TOMBSTONE_NAME).write_text(
        json.dumps({"ts": "2026-08-02T00:00:00Z", "key": KEY,
                    "author": "ada"}) + "\n", encoding="utf-8")
    assert store.foreign_forgotten_content_keys() == set()


def test_the_local_mirror_is_never_a_foreign_source(tmp_checkpoint_dir):
    """A solo user with DAIMON_TEAM=1 publishes into team/local, which no
    teammate ever sees — it must not read back as someone else's deletion."""
    _teammate_publishes_a_tombstone(remote="local", author="someone")
    assert store.foreign_forgotten_content_keys() == set()


@pytest.mark.usefixtures("team_on")
def test_an_oversized_ledger_is_bounded(tmp_checkpoint_dir, monkeypatch):
    """One ledger is read on the briefing path, so a teammate publishing a
    huge file must not make every read pay for it."""
    monkeypatch.setattr(store, "_MAX_TOMBSTONE_BYTES", 200)
    adir = config.team_dir() / "team-a" / "authors" / "grace"
    adir.mkdir(parents=True)
    rows = [json.dumps({"ts": "2026-08-02T00:00:00Z", "key": f"{i:016x}",
                        "author": "grace"}) for i in range(50)]
    (adir / store._TOMBSTONE_NAME).write_text("\n".join(rows) + "\n",
                                              encoding="utf-8")
    keys = store.foreign_forgotten_content_keys()
    assert 0 < len(keys) < 50, len(keys)


# ---- default A: suppress, never rewrite ----------------------------------


@pytest.mark.usefixtures("team_on")
def test_teammate_content_under_a_foreign_tombstone_is_withheld_on_read(
        tmp_checkpoint_dir, monkeypatch):
    """Their own copy may not have been scrubbed yet (they have not synced,
    or we have not pulled) — the value must still not reach a briefing.

    Seeded under a real remote, not `local`: the machine-local mirror is
    ungated by design (it holds this machine's own writes), so a teammate
    can only ever arrive through a synced clone."""
    # Same fixture shape as test_store's foreign-read tests: a .git marker
    # makes the dir a real synced remote, and the env grant is honored with
    # a single clone.
    monkeypatch.setenv("DAIMON_TEAM_PROJECT", "core/x")
    remote = config.team_dir() / "team-a"
    (remote / ".git").mkdir(parents=True, exist_ok=True)
    adir = remote / "projects" / "core" / "x" / "authors" / "grace"
    adir.mkdir(parents=True, exist_ok=True)
    blob = _cp("SG", [THEIRS, MINE], author="grace")
    blob["team_project"] = "core/x"
    (adir / "SG.json").write_text(json.dumps(blob, ensure_ascii=False),
                                  encoding="utf-8")
    (adir / store._TOMBSTONE_NAME).write_text(
        json.dumps({"ts": "2026-08-02T00:00:00Z", "key": KEY,
                    "author": "grace"}) + "\n", encoding="utf-8")
    seen = store.read_team(project_dir=PROJECT)   # [(author, checkpoint), …]
    texts = [i.get("text") for _author, cp in seen
             for section, key in schema.ITEM_LISTS
             for i in ((cp or {}).get(section) or {}).get(key) or []]
    assert texts, "the teammate's checkpoint must be read at all"
    assert THEIRS not in texts


# ---- opt-in B: scrub, only when switched on ------------------------------


def _seed_for_apply(monkeypatch):
    monkeypatch.setenv("DAIMON_TEAM_APPLY_FORGET", "1")  # no longer read
    store.write_checkpoint("S1", _cp("S1", [THEIRS, MINE]),
                           project_dir=PROJECT, writer=Writer.HUMAN)
    _teammate_publishes_a_tombstone(remote="team-a", author="grace")
    assert any(THEIRS in p.read_text()
               for p in store.project_surfaces(PROJECT)), "seed failed"


def _local_plaintext_present():
    return any(THEIRS in p.read_text()
               for p in store.project_surfaces(PROJECT))


@pytest.mark.parametrize("argv", [["heal"], ["brief", "--team"], ["status"]])
def test_nothing_applies_a_teammates_forget_to_local_files(
        tmp_checkpoint_dir, monkeypatch, argv):
    """The authority rule, now with no opt-in at all: a teammate writing a
    hash suppresses a value on read and never rewrites this machine's belief
    state, whatever the old consent variable says."""
    _seed_for_apply(monkeypatch)
    cli.main(argv)
    assert _local_plaintext_present()


# ---- a broken sidecar degrades, it never aborts ---------------------------
#
# Every path here runs on the briefing/forget hot path against files another
# machine wrote and git delivered. None of them may raise, and none may cost
# more than the broken thing itself.


@pytest.mark.usefixtures("team_on")
def test_an_unreadable_ledger_never_hides_the_other_authors(
        tmp_checkpoint_dir):
    """A ledger that cannot be READ — here a directory left where the file
    belongs, the shape a half-applied pull leaves behind — is skipped, not
    fatal. One broken author's dir must not blind this machine to every
    other teammate's deletion."""
    _teammate_publishes_a_tombstone(remote="team-a", author="grace")
    broken = (config.team_dir() / "team-a" / "authors" / "kay"
              / store._TOMBSTONE_NAME)
    broken.mkdir(parents=True)
    assert store.foreign_forgotten_content_keys() == {KEY}


@pytest.mark.usefixtures("team_on")
def test_a_remote_whose_walk_explodes_costs_only_its_own_keys(
        tmp_checkpoint_dir, monkeypatch):
    """`foreign_forgotten_content_keys` documents that it never raises, and
    it is called on the read path, so a sidecar that cannot be walked at all
    must cost only ITS keys — the briefing still suppresses everything the
    reachable remotes published. Injected rather than staged on disk:
    pathlib swallows scandir errors during a walk, so no filesystem state
    reaches this branch."""
    _teammate_publishes_a_tombstone(remote="team-a", author="grace")
    other = normalize.content_key("zqxothercanary9182 staging db password")
    hopper = config.team_dir() / "team-b" / "authors" / "hopper"
    hopper.mkdir(parents=True)
    (hopper / store._TOMBSTONE_NAME).write_text(
        json.dumps({"ts": "2026-08-02T00:00:00Z", "key": other,
                    "author": "hopper"}) + "\n", encoding="utf-8")
    assert store.foreign_forgotten_content_keys() == {KEY, other}, \
        "seed failed — both remotes must be readable before one is broken"

    real_walk = store._team_author_dirs

    def explode_on_team_a(remote):
        if remote.name == "team-a":
            raise OSError("EIO reading the sidecar")
        return real_walk(remote)

    monkeypatch.setattr(store, "_team_author_dirs", explode_on_team_a)
    assert store.foreign_forgotten_content_keys() == {other}


def test_a_ledger_planted_inside_dot_git_is_never_read(tmp_checkpoint_dir):
    """The enumerator descends `authors/` and `projects/**/authors/` only, so
    a clone's object store is never walked: a file shaped like a ledger
    inside `.git` is not a teammate's claim."""
    planted = (config.team_dir() / "team-a" / ".git" / "modules" / "m"
               / "authors" / "mallory" / store._TOMBSTONE_NAME)
    planted.parent.mkdir(parents=True)
    planted.write_text(json.dumps({"key": "f" * 16}) + "\n", encoding="utf-8")
    assert store.foreign_forgotten_content_keys() == set()
    assert store._team_ledger_paths((store._TOMBSTONE_NAME,),
                                    include_own=True,
                                    include_local=True) == []


@pytest.mark.usefixtures("team_on")
def test_the_enumerator_honours_own_and_local(tmp_checkpoint_dir, monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    names = (store._TOMBSTONE_NAME,)
    for remote, author in (("team-a", "ada"), ("team-a", "grace"),
                           ("local", "grace")):
        d = config.team_dir() / remote / "authors" / author
        d.mkdir(parents=True)
        (d / store._TOMBSTONE_NAME).write_text("", encoding="utf-8")

    def rel(paths):
        return sorted(p.relative_to(config.team_dir()).as_posix()
                      for p in paths)

    assert rel(store._team_ledger_paths(names)) == [
        "team-a/authors/grace/tombstones.jsonl"]
    assert rel(store._team_ledger_paths(names, include_own=True)) == [
        "team-a/authors/ada/tombstones.jsonl",
        "team-a/authors/grace/tombstones.jsonl"]
    assert rel(store._team_ledger_paths(
        names, include_own=True, include_local=True)) == [
        "local/authors/grace/tombstones.jsonl",
        "team-a/authors/ada/tombstones.jsonl",
        "team-a/authors/grace/tombstones.jsonl"]


@pytest.mark.usefixtures("team_on")
def test_the_enumerator_reads_the_nested_layout(tmp_checkpoint_dir):
    d = (config.team_dir() / "team-a" / "projects" / "squad" / "census"
         / "authors" / "grace")
    d.mkdir(parents=True)
    (d / store._TOMBSTONE_NAME).write_text(
        json.dumps({"key": KEY}) + "\n", encoding="utf-8")
    assert store.foreign_forgotten_content_keys() == {KEY}


# ---- the registry knows about the new file -------------------------------


def test_registry_declares_the_tombstone_ledger():
    entry = surfaces.match(f"team/{{remote}}/authors/ada/{store._TOMBSTONE_NAME}")
    assert entry is not None
    assert entry.plaintext is False
    assert entry.delete == "exempt-no-plaintext"
