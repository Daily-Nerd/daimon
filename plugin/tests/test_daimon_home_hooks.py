"""#1495: the standalone hooks derive every path from the same daimon home.

The hooks cannot import the package, so they load the shared `daimon_home.py`
from beside themselves. Every test here runs in a sentinel world (HOME an
empty directory, DAIMON_HOME elsewhere, per-store variables removed) against
BOTH shipped copies of each script: the source in hook/ and the packaged copy
in daimon_briefing/_hooks/.
"""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

from daimon_briefing import config

REPO = Path(__file__).resolve().parents[2]
COPIES = {
    "hook": REPO / "hook",
    "pkg": REPO / "plugin" / "daimon_briefing" / "_hooks",
}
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


def _load(copy, filename, alias):
    path = COPIES[copy] / filename
    spec = importlib.util.spec_from_file_location(f"{alias}_{copy}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(params=sorted(COPIES))
def copy(request):
    return request.param


@pytest.fixture
def lib(copy):
    return _load(copy, "_daimon_hook_lib.py", "_home_lib")


@pytest.fixture
def runtime(copy):
    return _load(copy, "checks_runtime.py", "_home_rt")


# ---- the hook library ----


@pytest.mark.parametrize("fn,name", [
    ("checkpoint_dir", "checkpoints"), ("team_dir", "team"),
    ("log_dir", "logs"), ("_env_file_path", "env"),
    ("windsurf_state_dir", "windsurf"),
])
def test_a_library_default_derives_from_the_root(world, lib, fn, name):
    _sentinel, root = world
    assert getattr(lib, fn)() == root / name


def test_the_hook_state_dirs_derive_from_the_root(world, lib):
    _sentinel, root = world
    assert lib.state_dir("kimi") == root / "kimi"
    assert lib.state_dir("codex") == root / "codex"
    assert lib.crash_log_path() == root / "logs" / "serialize-crash.log"


def test_the_library_resolves_per_call(world, lib, tmp_path, monkeypatch):
    _sentinel, root = world
    assert lib.log_dir() == root / "logs"
    monkeypatch.setenv("DAIMON_HOME", str(tmp_path / "later"))
    assert lib.log_dir() == tmp_path / "later" / "logs"


@pytest.mark.parametrize("fn,var", [
    ("checkpoint_dir", "DAIMON_CHECKPOINT_DIR"), ("team_dir", "DAIMON_TEAM_DIR"),
    ("log_dir", "DAIMON_LOG_DIR"), ("windsurf_state_dir", "DAIMON_WINDSURF_DIR"),
])
def test_a_per_store_variable_beats_the_root_in_the_library(
        world, lib, tmp_path, monkeypatch, fn, var):
    monkeypatch.setenv(var, str(tmp_path / "pinned"))
    assert getattr(lib, fn)() == tmp_path / "pinned"


@pytest.mark.parametrize("fn,var", [
    ("checkpoint_dir", "DAIMON_CHECKPOINT_DIR"), ("team_dir", "DAIMON_TEAM_DIR"),
    ("log_dir", "DAIMON_LOG_DIR"), ("windsurf_state_dir", "DAIMON_WINDSURF_DIR"),
])
def test_the_library_matches_config_for_an_env_file_only_value(
        world, lib, tmp_path, monkeypatch, fn, var):
    # Before #1495 the hook read checkpoint, team and windsurf from the
    # process env alone while config also read the env file, so a GUI-launched
    # host (no shell exports) wrote to one place and the CLI read another.
    env_file = tmp_path / "env"
    env_file.write_text(f"{var}={tmp_path / 'from-file'}\n")
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    expected = tmp_path / "from-file"
    assert getattr(lib, fn)() == expected
    assert getattr(config, {"checkpoint_dir": "checkpoint_dir",
                            "team_dir": "team_dir", "log_dir": "log_dir",
                            "windsurf_state_dir": "windsurf_state_dir"}[fn])() == expected


def test_the_windsurf_value_is_not_stripped_like_config(world, lib, tmp_path,
                                                        monkeypatch):
    # scar 0043: copy the quirks. config does not strip; the old hook did.
    monkeypatch.setenv("DAIMON_WINDSURF_DIR", "   ")
    assert lib.windsurf_state_dir() == config.windsurf_state_dir()


def test_the_library_cannot_name_the_root_through_the_env_file(
        world, lib, tmp_path, monkeypatch):
    _sentinel, root = world
    env_file = tmp_path / "env"
    env_file.write_text(f"DAIMON_HOME={tmp_path / 'elsewhere'}\n")
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    assert lib.log_dir() == root / "logs"


def test_a_relative_root_fails_open_in_the_library(world, lib, monkeypatch):
    sentinel, _root = world
    monkeypatch.setenv("DAIMON_HOME", "relative/root")
    with pytest.raises(OSError):
        lib.log_dir()
    lib.log("kimi-stop: anything")   # never raises, writes nothing anywhere
    assert list(sentinel.rglob("*")) == []
    assert not (Path.cwd() / "relative").exists()


# ---- the check runtime ----


@pytest.mark.parametrize("fn,name", [("checks_dir", "checks"),
                                     ("log_dir", "logs"),
                                     ("_env_file_path", "env")])
def test_the_check_runtime_derives_from_the_root(world, runtime, fn, name):
    _sentinel, root = world
    assert getattr(runtime, fn)() == root / name


def test_a_relative_root_reads_as_no_manifest_in_the_check_runtime(
        world, runtime, monkeypatch):
    sentinel, _root = world
    monkeypatch.setenv("DAIMON_HOME", "relative/root")
    assert runtime.load_manifest().reason == "manifest-unreadable"
    assert runtime.log_firing({"outcome": "allow"}) is False
    assert list(sentinel.rglob("*")) == []


# ---- the per-host scripts ----

FALLBACK_LOG_SCRIPTS = [
    "daimon-kimi-stop.py", "daimon-kimi-session-end.py",
    "daimon-codex-stop.py", "daimon-codex-session-end.py",
    "daimon-antigravity-stop.py",
    "daimon-windsurf-hooks.py",
]
HOOK_ONLY_FALLBACK_SCRIPTS = ["daimon-gemini-session-end.py",
                              "daimon-session-end.py"]


@pytest.mark.parametrize("script", FALLBACK_LOG_SCRIPTS)
def test_the_fallback_log_follows_the_root(world, copy, script):
    _sentinel, root = world
    mod = _load(copy, script, "_home_script")
    mod._fallback_log("tag: hook library missing - skipped")
    assert "hook library missing" in (root / "logs" / "serialize.log").read_text()


@pytest.mark.parametrize("script", HOOK_ONLY_FALLBACK_SCRIPTS)
def test_the_hook_only_fallback_log_follows_the_root(world, script):
    _sentinel, root = world
    mod = _load("hook", script, "_home_script")
    mod._fallback_log("tag: hook library missing - skipped")
    assert "hook library missing" in (root / "logs" / "serialize.log").read_text()


@pytest.mark.parametrize("script", FALLBACK_LOG_SCRIPTS
                         + HOOK_ONLY_FALLBACK_SCRIPTS)
def test_the_fallback_log_writes_nothing_for_a_relative_root(
        world, script, monkeypatch):
    sentinel, _root = world
    monkeypatch.setenv("DAIMON_HOME", "relative/root")
    mod = _load("hook", script, "_home_script")
    mod._fallback_log("tag: hook library missing - skipped")
    assert list(sentinel.rglob("*")) == []


def test_the_kimi_and_codex_state_markers_land_under_the_root(world, copy):
    _sentinel, root = world
    kimi_stop = _load(copy, "daimon-kimi-stop.py", "_home_script")
    kimi_stop._mark_spawned("S1")
    assert (root / "kimi" / "S1.last-stop").is_file()
    kimi_prompt = _load(copy, "daimon-kimi-user-prompt-submit.py",
                        "_home_script")
    assert kimi_prompt._claim_first_prompt("S1") is True
    assert (root / "kimi" / "S1.briefed").is_file()
    codex_stop = _load(copy, "daimon-codex-stop.py", "_home_script")
    codex_stop._mark_spawned("S2")
    assert (root / "codex" / "S2.last-stop").is_file()
    codex_end = _load(copy, "daimon-codex-session-end.py", "_home_script")
    codex_end._mark_spawned("S3")
    assert (root / "codex" / "S3.last-stop").is_file()
    agy_stop = _load(copy, "daimon-antigravity-stop.py", "_home_script")
    agy_stop._mark_spawned("S4")
    assert (root / "antigravity" / "S4.last-stop").is_file()


def test_the_windsurf_state_follows_the_root_and_the_config_rules(
        world, copy, tmp_path, monkeypatch):
    _sentinel, root = world
    ws = _load(copy, "daimon-windsurf-hooks.py", "_home_script")
    assert ws.state_dir() == root / "windsurf"
    assert ws.transcript_dir() == root / "windsurf" / "transcripts"
    # an env-file-only value reaches the hook, as it reaches the CLI
    env_file = tmp_path / "env"
    env_file.write_text(f"DAIMON_WINDSURF_DIR={tmp_path / 'from-file'}\n")
    monkeypatch.setenv("DAIMON_ENV_FILE", str(env_file))
    assert ws.state_dir() == config.windsurf_state_dir() == tmp_path / "from-file"


# ---- a whole hook, as the host runs it ----

STANDALONE = ["daimon-kimi-stop.py", "daimon-kimi-session-end.py",
              "daimon-kimi-user-prompt-submit.py", "daimon-codex-stop.py",
              "daimon-codex-session-end.py", "daimon-codex-session-start.py",
              "daimon-codex-user-prompt-submit.py", "daimon-codex-pre-action.py",
              "daimon-session-end.py", "daimon-session-brief.py",
              "daimon-prompt-recall.py", "daimon-pre-action.py",
              "daimon-gemini-session-end.py", "daimon-gemini-session-start.py",
              "daimon-antigravity-stop.py", "daimon-antigravity-session-start.py"]


@pytest.mark.parametrize("script", STANDALONE)
def test_a_hook_with_a_relative_root_exits_clean_and_writes_nothing(
        world, script):
    sentinel, _root = world
    cwd = sentinel.parent / "cwd"
    cwd.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("DAIMON_")}
    env.update(HOME=str(sentinel), DAIMON_HOME="relative/root")
    payload = '{"session_id": "S1", "cwd": "%s"}' % cwd
    proc = subprocess.run(
        [sys.executable, str(COPIES["hook"] / script)], input=payload,
        capture_output=True, text=True, cwd=cwd, env=env, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert "Traceback" not in proc.stderr
    assert list(sentinel.rglob("*")) == []
    assert list(cwd.rglob("*")) == []


def test_a_hook_with_neither_library_nor_resolver_writes_no_breadcrumb(
        world, tmp_path):
    # Without daimon_home.py beside it the script cannot know which home it
    # belongs to, so it leaves no breadcrumb rather than writing into a home
    # that may be another instance's. It still exits clean.
    sentinel, root = world
    stray = tmp_path / "stray"
    stray.mkdir()
    script = stray / "daimon-codex-stop.py"
    script.write_bytes((COPIES["hook"] / "daimon-codex-stop.py").read_bytes())
    env = {k: v for k, v in os.environ.items() if not k.startswith("DAIMON_")}
    env.update(HOME=str(sentinel), DAIMON_HOME=str(root))
    proc = subprocess.run([sys.executable, str(script)], input="{}",
                          capture_output=True, text=True, env=env, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert list(sentinel.rglob("*")) == []
    assert not root.exists()
