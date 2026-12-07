"""#1495: every package store derives from the one daimon home root.

The world here is a sentinel: HOME is an empty directory, DAIMON_HOME names a
different one, and every per-store variable is gone (conftest sets them for
every other test, so they have to be removed on purpose). If an accessor still
builds its default from the home directory, it resolves under the sentinel.
"""
import hashlib

import pytest

from daimon_briefing import cli, config, daimon_home, provenance, recall

PER_STORE = ("DAIMON_CHECKPOINT_DIR", "DAIMON_TEAM_DIR", "DAIMON_LOG_DIR",
             "DAIMON_RECALL_DB", "DAIMON_RECALL_SEEN_DIR", "DAIMON_KEYS_DIR",
             "DAIMON_CHECKS_DIR", "DAIMON_WINDSURF_DIR", "DAIMON_ENV_FILE")


@pytest.fixture
def world(tmp_path, monkeypatch, _isolate_daimon_home):
    sentinel = tmp_path / "sentinel"
    sentinel.mkdir()
    root = tmp_path / "instance"
    monkeypatch.setenv("HOME", str(sentinel))
    monkeypatch.setenv("DAIMON_HOME", str(root))
    for var in PER_STORE:
        monkeypatch.delenv(var, raising=False)
    return sentinel, root


# (accessor, store name under the root)
CONFIG_ACCESSORS = [
    ("checkpoint_dir", "checkpoints"),
    ("team_dir", "team"),
    ("windsurf_state_dir", "windsurf"),
    ("recall_seen_dir", "recall_seen"),
    ("keys_dir", "keys"),
    ("checks_dir", "checks"),
    ("log_dir", "logs"),
    ("_env_file_path", "env"),
    ("hooks_dir", "hooks"),
]


@pytest.mark.parametrize("accessor,name", CONFIG_ACCESSORS,
                         ids=[n for _, n in CONFIG_ACCESSORS])
def test_a_config_default_derives_from_the_root(world, accessor, name):
    _sentinel, root = world
    assert getattr(config, accessor)() == root / name


@pytest.mark.parametrize("accessor,name", CONFIG_ACCESSORS,
                         ids=[n for _, n in CONFIG_ACCESSORS])
def test_with_no_root_the_default_is_the_old_home_default(
        tmp_path, monkeypatch, _isolate_daimon_home, accessor, name):
    home = tmp_path / "plain-home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("DAIMON_HOME", raising=False)
    for var in PER_STORE:
        monkeypatch.delenv(var, raising=False)
    assert getattr(config, accessor)() == home / ".daimon" / name


def test_the_default_recall_index_lives_under_the_root(world):
    _sentinel, root = world
    assert config.recall_db() == root / "recall.db"


def test_a_non_default_store_gets_a_per_store_index_under_the_root(
        world, tmp_path, monkeypatch):
    _sentinel, root = world
    ckpt = tmp_path / "elsewhere"
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(ckpt))
    team = str((root / "team").resolve(strict=False))
    digest = hashlib.sha256(
        f"{ckpt.resolve()}\0{team}".encode("utf-8")).hexdigest()[:16]
    assert config.recall_db() == root / "recall" / f"{digest}.db"


def test_the_recall_index_memo_follows_the_root(world, tmp_path, monkeypatch):
    _sentinel, root = world
    assert config.recall_db() == root / "recall.db"
    other = tmp_path / "other"
    monkeypatch.setenv("DAIMON_HOME", str(other))
    assert config.recall_db() == other / "recall.db"


def test_the_recall_cache_roots_derive_from_the_root(world):
    _sentinel, root = world
    assert recall._cache_roots() == (root / "recall.db", root / "recall")
    scopes = recall._snapshot_scopes()
    assert (root, "recall.db.*") in scopes
    assert (root / "recall", "*.db.*") in scopes


def test_the_legacy_index_is_claimed_by_the_default_store_of_the_root(world):
    # store_caches treats the legacy recall.db as the DEFAULT store's index.
    # With the root moved, the default store is <root>/checkpoints, not
    # <home>/.daimon/checkpoints, or a root move would orphan the index.
    _sentinel, root = world
    live = config.recall_db()
    assert live == root / "recall.db"
    live.parent.mkdir(parents=True)
    live.write_bytes(b"")
    assert recall.store_caches() == [live]
    assert recall.unclaimed_caches() == []


def test_a_windsurf_receipt_looks_where_the_root_puts_the_transcripts(world):
    sentinel, root = world
    assert (provenance._daimon_windsurf_transcripts()
            == root / "windsurf" / "transcripts")


def test_the_install_target_and_the_status_dir_follow_the_root(world):
    sentinel, root = world
    assert cli._hooks_target_dir() == root / "hooks"
    spec = cli._HOOK_HOSTS["windsurf"]
    assert cli._host_install_dir(spec, sentinel) == root / "hooks"


def test_host_dirs_do_not_move_with_the_root(world):
    sentinel, _root = world
    spec = cli._HOOK_HOSTS["codex"]
    assert cli._host_install_dir(spec, sentinel) == sentinel / ".codex" / "hooks"


@pytest.mark.parametrize("var,accessor", [
    ("DAIMON_CHECKPOINT_DIR", "checkpoint_dir"),
    ("DAIMON_TEAM_DIR", "team_dir"),
    ("DAIMON_LOG_DIR", "log_dir"),
    ("DAIMON_KEYS_DIR", "keys_dir"),
    ("DAIMON_CHECKS_DIR", "checks_dir"),
    ("DAIMON_RECALL_SEEN_DIR", "recall_seen_dir"),
    ("DAIMON_WINDSURF_DIR", "windsurf_state_dir"),
    ("DAIMON_ENV_FILE", "_env_file_path"),
])
def test_a_per_store_variable_beats_the_root_for_its_own_store(
        world, tmp_path, monkeypatch, var, accessor):
    pinned = tmp_path / "pinned"
    monkeypatch.setenv(var, str(pinned))
    assert getattr(config, accessor)() == pinned


def test_a_per_store_variable_moves_only_its_own_store(world, tmp_path,
                                                       monkeypatch):
    _sentinel, root = world
    monkeypatch.setenv("DAIMON_LOG_DIR", str(tmp_path / "pinned"))
    assert config.checkpoint_dir() == root / "checkpoints"
    assert config.keys_dir() == root / "keys"


def test_a_per_store_variable_in_the_env_file_beats_the_root(world, tmp_path,
                                                             monkeypatch):
    _sentinel, root = world
    env_file = tmp_path / "env"
    env_file.write_text(f"DAIMON_LOG_DIR={tmp_path / 'from-file'}\n")
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    assert config.log_dir() == tmp_path / "from-file"


def test_the_env_file_lives_under_the_root_and_cannot_name_it(world, tmp_path,
                                                              monkeypatch):
    _sentinel, root = world
    root.mkdir()
    (root / "env").write_text(f"DAIMON_HOME={tmp_path / 'elsewhere'}\n"
                              "DAIMON_KEYS_DIR=" + str(tmp_path / "k") + "\n")
    assert config._env_file_path() == root / "env"
    assert daimon_home.root() == root
    assert config.keys_dir() == tmp_path / "k"   # the file still feeds stores
    assert config.checkpoint_dir() == root / "checkpoints"


def test_a_relative_root_fails_loud_through_the_cli(world, monkeypatch, capsys):
    monkeypatch.setenv("DAIMON_HOME", "relative/root")
    assert cli.main(["hooks", "status"]) == 2
    err = capsys.readouterr().err
    assert "DAIMON_HOME" in err and "relative/root" in err
    assert "Traceback" not in err


def test_the_sandbox_refuses_a_root_inside_the_real_daimon_home(
        world, monkeypatch):
    from daimon_briefing import testing
    _sentinel, root = world
    with pytest.raises(ValueError):
        with testing.sandbox(root / "scratch"):
            pass


# ---- the writers: nothing lands under HOME once the root is set ----


def test_after_the_writers_run_the_sentinel_home_is_still_empty(
        world, sample_checkpoint, monkeypatch):
    from daimon_briefing import store
    from daimon_briefing.surfaces import Writer
    sentinel, root = world
    # a checkpoint (default store), the recall index built from it, the
    # install of a host's hooks, and a log line
    store.write_checkpoint("S-home", dict(sample_checkpoint,
                                          session_id="S-home"),
                           project_dir=str(sentinel.parent / "proj"),
                           writer=Writer.HUMAN)
    recall.rebuild()
    assert cli.main(["hooks", "install", "windsurf"]) == 0
    config.log_dir().mkdir(parents=True)
    (config.log_dir() / "serialize.log").write_text("x\n")
    assert list(sentinel.rglob("*")) == [], "something wrote under HOME"
    assert (root / "recall.db").is_file()
    assert (root / "hooks" / "daimon_home.py").is_file()
    assert any((root / "checkpoints").rglob("*.json"))
    assert not (sentinel / ".daimon").exists()
