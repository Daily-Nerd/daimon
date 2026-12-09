import getpass
import os
import subprocess
from pathlib import Path

from daimon_briefing import config, store
import pytest

pytestmark = pytest.mark.usefixtures("attended")


def test_checkpoint_dir_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DAIMON_CHECKPOINT_DIR", str(tmp_path / "ck"))
    assert config.checkpoint_dir() == tmp_path / "ck"


def test_checkpoint_dir_default(monkeypatch):
    monkeypatch.delenv("DAIMON_CHECKPOINT_DIR", raising=False)
    d = config.checkpoint_dir()
    assert d.name == "checkpoints"
    assert ".daimon" in str(d)


def test_disabled_flag(monkeypatch):
    monkeypatch.delenv("DAIMON_DISABLE", raising=False)
    assert config.is_disabled() is False
    monkeypatch.setenv("DAIMON_DISABLE", "1")
    assert config.is_disabled() is True
    monkeypatch.setenv("DAIMON_DISABLE", "0")
    assert config.is_disabled() is False


def test_mcp_tool_available_flag(monkeypatch):
    # #1036: off by default, so a manual (non-plugin) install or any other
    # host keeps the shell-command recall hint until the plugin's own hook
    # sets this explicitly.
    monkeypatch.delenv("DAIMON_MCP_TOOL_AVAILABLE", raising=False)
    assert config.mcp_tool_available() is False
    monkeypatch.setenv("DAIMON_MCP_TOOL_AVAILABLE", "1")
    assert config.mcp_tool_available() is True
    monkeypatch.setenv("DAIMON_MCP_TOOL_AVAILABLE", "0")
    assert config.mcp_tool_available() is False


def test_mcp_tool_name_flag(monkeypatch):
    # #1062: a raw passthrough only. The shape check that guards this value
    # before it reaches model-visible text lives at the render boundary
    # (cli._suggest_line), not here — this accessor just says what the host's
    # own hook exported, or None when it exported nothing.
    monkeypatch.delenv("DAIMON_MCP_TOOL_NAME", raising=False)
    assert config.mcp_tool_name() is None
    monkeypatch.setenv("DAIMON_MCP_TOOL_NAME", "mcp__daimon__daimon_recall")
    assert config.mcp_tool_name() == "mcp__daimon__daimon_recall"
    monkeypatch.setenv("DAIMON_MCP_TOOL_NAME", "   ")
    assert config.mcp_tool_name() is None


def test_min_messages_default_and_override(monkeypatch):
    monkeypatch.delenv("DAIMON_MIN_MESSAGES", raising=False)
    assert config.min_messages() == 10
    monkeypatch.setenv("DAIMON_MIN_MESSAGES", "3")
    assert config.min_messages() == 3


def test_timeout_default_and_override(monkeypatch):
    # #284: default must cover the measured production range of the
    # zero-config claude backend (74s-25min observed; 120s killed real
    # first-serialize calls). 420 is the field-derived floor.
    monkeypatch.delenv("DAIMON_TIMEOUT", raising=False)
    assert config.timeout_seconds() == 420
    monkeypatch.setenv("DAIMON_TIMEOUT", "45")
    assert config.timeout_seconds() == 45


def test_timeout_garbage_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("DAIMON_TIMEOUT", "not-an-int")
    assert config.timeout_seconds() == 420


def test_llm_env_falls_back_to_litellm(monkeypatch):
    monkeypatch.delenv("DAIMON_LLM_BASE_URL", raising=False)
    monkeypatch.setenv("LITELLM_BASE_URL", "http://fallback:4000")
    assert config.llm_base_url() == "http://fallback:4000"
    monkeypatch.setenv("DAIMON_LLM_BASE_URL", "http://primary:5000")
    assert config.llm_base_url() == "http://primary:5000"


def test_llm_render_opt_in(monkeypatch):
    monkeypatch.delenv("DAIMON_LLM_BRIEFING", raising=False)
    assert config.llm_briefing() is False
    monkeypatch.setenv("DAIMON_LLM_BRIEFING", "1")
    assert config.llm_briefing() is True


def test_llm_no_cache_opt_in(monkeypatch):
    monkeypatch.delenv("DAIMON_LLM_NO_CACHE", raising=False)
    assert config.llm_no_cache() is False
    monkeypatch.setenv("DAIMON_LLM_NO_CACHE", "1")
    assert config.llm_no_cache() is True


def _point_env_file(monkeypatch, tmp_path, body):
    f = tmp_path / "env"
    f.write_text(body, encoding="utf-8")
    monkeypatch.setenv("DAIMON_ENV_FILE", str(f))
    return f


def test_env_file_provides_fallback_values(monkeypatch, tmp_path):
    for var in ("DAIMON_LLM_API_KEY", "LITELLM_API_KEY",
                "DAIMON_LLM_MODEL", "LITELLM_MODEL"):
        monkeypatch.delenv(var, raising=False)
    _point_env_file(monkeypatch, tmp_path, (
        "# daimon LLM config\n"
        "DAIMON_LLM_API_KEY=sk-from-file\n"
        "export DAIMON_LLM_MODEL=\"kimi-k2.6\"\n"
        "DAIMON_LLM_BASE_URL='http://litellm.local:4000'\n"
        "\n"
        "not a valid line\n"
    ))
    assert config.llm_api_key() == "sk-from-file"
    assert config.llm_model() == "kimi-k2.6"  # export prefix + quotes stripped
    assert config.llm_base_url() == "http://litellm.local:4000"


def test_process_env_beats_env_file(monkeypatch, tmp_path):
    _point_env_file(monkeypatch, tmp_path, "DAIMON_LLM_API_KEY=sk-from-file\n")
    monkeypatch.setenv("DAIMON_LLM_API_KEY", "sk-from-process")
    assert config.llm_api_key() == "sk-from-process"


def test_missing_env_file_is_fine(monkeypatch, tmp_path):
    monkeypatch.setenv("DAIMON_ENV_FILE", str(tmp_path / "does-not-exist"))
    for var in ("DAIMON_LLM_API_KEY", "LITELLM_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    assert config.llm_api_key() is None
    assert config.llm_base_url() == "http://localhost:4000"


def test_llm_temperature_default_and_override(monkeypatch):
    monkeypatch.delenv("DAIMON_LLM_TEMPERATURE", raising=False)
    assert config.llm_temperature() == 0.0
    monkeypatch.setenv("DAIMON_LLM_TEMPERATURE", "1")
    assert config.llm_temperature() == 1.0


def test_llm_temperature_bad_value_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_TEMPERATURE", "not-a-float")
    assert config.llm_temperature() == 0.0


def test_llm_temperature_from_env_file(monkeypatch, tmp_path):
    monkeypatch.delenv("DAIMON_LLM_TEMPERATURE", raising=False)
    _point_env_file(monkeypatch, tmp_path, "DAIMON_LLM_TEMPERATURE=0.7\n")
    assert config.llm_temperature() == 0.7


def test_project_dir_from_env(monkeypatch):
    monkeypatch.setenv("DAIMON_PROJECT_DIR", "/Users/x/proj")
    assert config.project_dir() == "/Users/x/proj"


def test_project_dir_default_none(monkeypatch):
    monkeypatch.delenv("DAIMON_PROJECT_DIR", raising=False)
    assert config.project_dir() is None


def test_merge_group_size_default(monkeypatch):
    monkeypatch.delenv("DAIMON_MERGE_GROUP_SIZE", raising=False)
    assert config.merge_group_size() == 3


def test_merge_group_size_env_override(monkeypatch):
    monkeypatch.setenv("DAIMON_MERGE_GROUP_SIZE", "5")
    assert config.merge_group_size() == 5


def test_merge_group_size_below_minimum_clamps_to_2(monkeypatch):
    monkeypatch.setenv("DAIMON_MERGE_GROUP_SIZE", "1")
    assert config.merge_group_size() == 2


def test_merge_group_size_zero_clamps_to_2(monkeypatch):
    monkeypatch.setenv("DAIMON_MERGE_GROUP_SIZE", "0")
    assert config.merge_group_size() == 2


def test_merge_group_size_garbage_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("DAIMON_MERGE_GROUP_SIZE", "not-an-int")
    assert config.merge_group_size() == 3


def test_llm_backend_default_and_override(monkeypatch):
    monkeypatch.delenv("DAIMON_LLM_BACKEND", raising=False)
    assert config.llm_backend() == "auto"
    monkeypatch.setenv("DAIMON_LLM_BACKEND", "command")
    assert config.llm_backend() == "command"


def test_llm_fallback_default_on_and_off(monkeypatch):
    monkeypatch.delenv("DAIMON_LLM_FALLBACK", raising=False)
    assert config.llm_fallback() is True            # default ON
    monkeypatch.setenv("DAIMON_LLM_FALLBACK", "0")
    assert config.llm_fallback() is False


def test_llm_command_and_output(monkeypatch):
    monkeypatch.delenv("DAIMON_LLM_COMMAND", raising=False)
    monkeypatch.delenv("DAIMON_LLM_COMMAND_OUTPUT", raising=False)
    assert config.llm_command() is None
    assert config.llm_command_output() is None
    monkeypatch.setenv("DAIMON_LLM_COMMAND", "claude -p --output-format json")
    monkeypatch.setenv("DAIMON_LLM_COMMAND_OUTPUT", "json:result")
    assert config.llm_command() == "claude -p --output-format json"
    assert config.llm_command_output() == "json:result"


# ---- #58: DAIMON_LLM_COMMAND_INPUT — stdin (default) | arg | file:<flag> ----


def test_llm_command_input_default_is_stdin(monkeypatch):
    monkeypatch.delenv("DAIMON_LLM_COMMAND_INPUT", raising=False)
    assert config.llm_command_input() == "stdin"


def test_llm_command_input_arg(monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_COMMAND_INPUT", "arg")
    assert config.llm_command_input() == "arg"


def test_llm_command_input_file_with_flag(monkeypatch):
    monkeypatch.setenv("DAIMON_LLM_COMMAND_INPUT", "file:--prompt-file")
    assert config.llm_command_input() == "file:--prompt-file"


def test_llm_command_input_unknown_mode_fails_open_to_stdin_with_warning(
    monkeypatch, caplog
):
    # Matches the fail-open precedent of the sibling DAIMON_LLM_COMMAND_OUTPUT
    # axis: a typo here must never crash every chat() call — it silently
    # reverts to the safe default, but (unlike the output axis) logs a
    # warning since the input axis is easier to get wrong silently.
    import logging

    monkeypatch.setenv("DAIMON_LLM_COMMAND_INPUT", "bogus-mode")
    with caplog.at_level(logging.WARNING, logger="daimon_briefing.config"):
        assert config.llm_command_input() == "stdin"
    assert any("bogus-mode" in r.getMessage() for r in caplog.records)


def test_llm_command_input_file_without_flag_fails_open_to_stdin(monkeypatch, caplog):
    # "file:" with an empty flag is not a usable spec — treat like any other
    # unrecognized value.
    import logging

    monkeypatch.setenv("DAIMON_LLM_COMMAND_INPUT", "file:")
    with caplog.at_level(logging.WARNING, logger="daimon_briefing.config"):
        assert config.llm_command_input() == "stdin"


def test_llm_command_input_file_whitespace_only_flag_fails_open_to_stdin(
    monkeypatch, caplog
):
    # A flag that strips to empty is the empty-flag case in disguise.
    import logging

    monkeypatch.setenv("DAIMON_LLM_COMMAND_INPUT", "file:   ")
    with caplog.at_level(logging.WARNING, logger="daimon_briefing.config"):
        assert config.llm_command_input() == "stdin"


def test_hung_after_seconds_default(monkeypatch):
    monkeypatch.delenv("DAIMON_HUNG_AFTER", raising=False)
    assert config.hung_after_seconds() == 1800


def test_hung_after_seconds_env_override(monkeypatch):
    monkeypatch.setenv("DAIMON_HUNG_AFTER", "600")
    assert config.hung_after_seconds() == 600


def test_hung_after_seconds_malformed_falls_back(monkeypatch):
    monkeypatch.setenv("DAIMON_HUNG_AFTER", "not-a-number")
    assert config.hung_after_seconds() == 1800


# ---- resolve_project_root: normalize a subdir session to its git toplevel (#74) ----


def _init_git_repo(path: Path) -> None:
    """Init a bare-minimum git repo. `rev-parse --show-toplevel` works right after
    `git init` — no commit or identity needed."""
    subprocess.run(["git", "init", "-q", str(path)], check=True)


def test_resolve_project_root_subdir_maps_to_git_toplevel(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    subdir = repo / "plugin" / "pkg"
    subdir.mkdir(parents=True)

    result = config.resolve_project_root(str(subdir))
    # git toplevel of a subdir is the repo root
    assert Path(result).resolve() == repo.resolve()


def test_resolve_project_root_non_git_dir_returns_raw(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert config.resolve_project_root(str(plain)) == str(plain)


def test_resolve_project_root_git_binary_missing_returns_raw(tmp_path, monkeypatch):
    plain = tmp_path / "whatever"
    plain.mkdir()

    def _no_git(*_a, **_k):
        raise FileNotFoundError("git: command not found")

    monkeypatch.setattr(subprocess, "run", _no_git)
    assert config.resolve_project_root(str(plain)) == str(plain)


def test_resolve_project_root_timeout_returns_raw(tmp_path, monkeypatch):
    plain = tmp_path / "slow"
    plain.mkdir()

    def _timeout(*_a, **_k):
        raise subprocess.TimeoutExpired(cmd="git", timeout=2)

    monkeypatch.setattr(subprocess, "run", _timeout)
    assert config.resolve_project_root(str(plain)) == str(plain)


def test_resolve_project_root_none_and_empty_passthrough():
    assert config.resolve_project_root(None) is None
    assert config.resolve_project_root("") == ""


def _fail_if_spawned(monkeypatch):
    def _spawned(*_a, **_k):
        raise AssertionError("git was spawned")

    monkeypatch.setattr(subprocess, "run", _spawned)


def test_resolve_project_root_missing_dir_spawns_nothing(tmp_path, monkeypatch):
    # #1262: git can only fail on a directory that is not there.
    gone = tmp_path / "gone"
    _fail_if_spawned(monkeypatch)
    assert config.resolve_project_root(str(gone)) == str(gone)


def test_resolve_project_root_file_spawns_nothing(tmp_path, monkeypatch):
    afile = tmp_path / "afile"
    afile.write_text("x")
    _fail_if_spawned(monkeypatch)
    assert config.resolve_project_root(str(afile)) == str(afile)


def test_resolve_project_root_relative_missing_dir_spawns_nothing(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    _fail_if_spawned(monkeypatch)
    assert config.resolve_project_root("no/such/dir") == "no/such/dir"


def test_resolve_project_root_relative_repo_dir_still_resolves(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    (repo / "sub").mkdir()
    monkeypatch.chdir(tmp_path)
    assert Path(config.resolve_project_root("repo/sub")).resolve() == repo.resolve()


def test_resolve_project_root_dir_created_after_a_miss_is_not_stale(tmp_path):
    # A missing answer must not be memoized as "its own root".
    later = tmp_path / "later"
    assert config.resolve_project_root(str(later)) == str(later)
    later.mkdir()
    _init_git_repo(later)
    assert Path(config.resolve_project_root(str(later))).resolve() == later.resolve()


def test_resolve_project_root_symmetry_subdir_and_root_share_slug(tmp_path):
    """Write-from-subdir and read-from-root must land in the SAME checkpoint bucket:
    the resolved dirs must produce identical store slugs (#74 core invariant)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    subdir = repo / "plugin"
    subdir.mkdir()

    from_subdir = config.resolve_project_root(str(subdir))
    from_root = config.resolve_project_root(str(repo))
    assert store.project_slug(from_subdir) == store.project_slug(from_root)


# ---- one fork per directory per process (#948 perf) ----


def _count_git_calls(monkeypatch) -> list:
    calls: list = []
    real = subprocess.run

    def _counting(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _counting)
    return calls


def test_resolve_project_root_forks_git_once_per_directory(tmp_path,
                                                           monkeypatch):
    """#948 put this call on every ledger read, and each fork costs about 10ms.
    A directory's root cannot change under a running process without someone
    creating a repo mid-flight, so the second answer comes from the memo."""
    plain = tmp_path / "plain"
    plain.mkdir()
    calls = _count_git_calls(monkeypatch)

    assert config.resolve_project_root(str(plain)) == str(plain)
    assert config.resolve_project_root(str(plain)) == str(plain)

    assert len(calls) == 1


def test_resolve_project_root_forks_again_for_a_different_directory(
        tmp_path, monkeypatch):
    first = tmp_path / "one"
    first.mkdir()
    second = tmp_path / "two"
    second.mkdir()
    calls = _count_git_calls(monkeypatch)

    config.resolve_project_root(str(first))
    config.resolve_project_root(str(second))

    assert len(calls) == 2


def test_resolve_project_root_cache_clear_makes_the_next_call_fork(
        tmp_path, monkeypatch):
    """The escape hatch a long-lived host process needs: a directory that
    BECOMES a git repo is picked up after a clear, or at next process start."""
    plain = tmp_path / "plain"
    plain.mkdir()
    calls = _count_git_calls(monkeypatch)

    config.resolve_project_root(str(plain))
    config.resolve_project_root.cache_clear()
    config.resolve_project_root(str(plain))

    assert len(calls) == 2


def test_resolve_project_root_sees_a_directory_that_became_a_repo_after_clear(
        tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert config.resolve_project_root(str(plain)) == str(plain)

    _init_git_repo(plain)
    assert config.resolve_project_root(str(plain)) == str(plain), \
        "the memo must hold until it is cleared"

    config.resolve_project_root.cache_clear()
    assert Path(config.resolve_project_root(str(plain))) == plain.resolve()


def test_resolve_project_root_falsy_input_never_touches_the_memo(monkeypatch):
    """None and "" short-circuit before the memo, so they can never occupy an
    entry or be answered from one."""
    calls = _count_git_calls(monkeypatch)
    config.resolve_project_root.cache_clear()

    assert config.resolve_project_root(None) is None
    assert config.resolve_project_root("") == ""

    assert calls == []
    assert config.resolve_project_root.cache_info().currsize == 0


# ---- resolve_project_dir: the ONE resolution the CLI and the library share (#948) ----


def test_resolve_project_dir_subdir_maps_to_git_toplevel(tmp_path):
    """The defect in one line: a library caller standing in a subdir must route
    to the same bucket the CLI routes to from the repo root."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    subdir = repo / "plugin" / "pkg"
    subdir.mkdir(parents=True)

    assert Path(config.resolve_project_dir(str(subdir))) == repo.resolve()


def test_resolve_project_dir_non_git_dir_returns_absolute_path(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert config.resolve_project_dir(str(plain)) == str(plain.resolve())


def test_resolve_project_dir_none_and_empty_passthrough():
    assert config.resolve_project_dir(None) is None
    assert config.resolve_project_dir("") == ""


def test_resolve_project_dir_slug_passes_through_untouched(tmp_path,
                                                           monkeypatch):
    """`--slug` routing, `brief --slug` and every bucket-iterating reader hand a
    BUCKET SLUG in as project_dir. A slug has no separator and names no
    directory, so it must never be resolved against the cwd."""
    monkeypatch.chdir(tmp_path)
    assert config.resolve_project_dir("-Users-x-proj") == "-Users-x-proj"


def test_resolve_project_dir_dot_inside_a_git_subdir(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    subdir = repo / "plugin"
    subdir.mkdir()
    monkeypatch.chdir(subdir)

    assert Path(config.resolve_project_dir(".")) == repo.resolve()


def test_resolve_project_dir_collapses_a_symlink(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError):  # pragma: no cover - platform gate
        import pytest
        pytest.skip("no symlink support on this platform")

    assert config.resolve_project_dir(str(link)) == str(real.resolve())


def test_resolve_project_dir_returns_raw_when_the_path_cannot_be_resolved(
        tmp_path, monkeypatch):
    """`Path.resolve` reaches the filesystem, so it can fail on a path the
    caller had every reason to think was fine: a dead automount, a loop of
    symlinks, a name the OS rejects. Resolution is not allowed to take a
    command down over that, so the raw value comes back and the caller keeps
    exactly the pre-#948 behavior."""
    plain = tmp_path / "plain"
    plain.mkdir()

    def _boom(self, *args, **kwargs):
        raise OSError("stale NFS file handle")

    monkeypatch.setattr(config.Path, "resolve", _boom)

    assert config.resolve_project_dir(str(plain)) == str(plain)


def test_the_cli_absolutizes_a_slug_the_library_passes_through(tmp_path,
                                                               monkeypatch):
    """The one place the two callers deliberately DISAGREE, and why.

    `--project` is a path, so the CLI opts out of the slug branch: a
    slug-shaped value is made absolute against the working directory and
    cannot name a bucket. The library keeps the passthrough, because `--slug`
    routing and every bucket-iterating reader hand a real slug in as
    `project_dir`. Asserting both halves is what stops someone collapsing the
    two into one and reopening the tenant-scope bypass the review caught.
    """
    from daimon_briefing import cli

    monkeypatch.chdir(tmp_path)
    slug = "-Users-x-proj"

    assert config.resolve_project_dir(slug) == slug
    assert cli._resolve_project(slug) == str(tmp_path.resolve() / slug)


def test_the_cli_and_the_library_agree_on_every_real_path(tmp_path):
    """#948: for an actual directory the two must not drift, or a write and a
    read of the same project land in different buckets. Compared against a
    hand-written expectation rather than against each other, so a shared
    refactor cannot make this pass by construction."""
    from daimon_briefing import cli

    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    subdir = repo / "plugin"
    subdir.mkdir()
    plain = tmp_path / "plain"
    plain.mkdir()

    for raw, expected in ((str(subdir), repo.resolve()),
                          (str(plain), plain.resolve())):
        assert Path(config.resolve_project_dir(raw)) == expected
        assert Path(cli._resolve_project(raw)) == expected


def test_scar_harvest_opt_in(monkeypatch):
    monkeypatch.delenv("DAIMON_SCAR_HARVEST", raising=False)
    assert config.scar_harvest_enabled() is False
    monkeypatch.setenv("DAIMON_SCAR_HARVEST", "1")
    assert config.scar_harvest_enabled() is True


# ---- git_branch: current branch stamp at capture time (#222) ----


def _init_git_repo_with_commit(path: Path, monkeypatch, branch: str = "main") -> None:
    """A real local repo with ONE commit on `branch` — `rev-parse --abbrev-ref
    HEAD` needs a born HEAD (an empty `git init` repo is unborn and rev-parse
    fails, see test below), so callers that need a resolvable branch name go
    through this instead of the bare `_init_git_repo` helper above."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    subprocess.run(["git", "init", "-q", "-b", branch, str(path)],
                   check=True, capture_output=True, timeout=30)
    (path / "f.txt").write_text("x", encoding="utf-8")
    subprocess.run(["git", "-C", str(path), "add", "f.txt"],
                   check=True, capture_output=True, timeout=30)
    subprocess.run(
        ["git", "-C", str(path), "-c", "user.name=Test", "-c", "user.email=test@x",
         "commit", "-q", "-m", "init"],
        check=True, capture_output=True, timeout=30,
    )


def test_git_branch_returns_branch_name(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo_with_commit(repo, monkeypatch, branch="feat/thing")
    assert config.git_branch(str(repo)) == "feat/thing"


def test_git_branch_none_for_non_git_dir(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert config.git_branch(str(plain)) is None


def test_git_branch_none_for_unborn_head(tmp_path):
    # `git init` with zero commits: HEAD is a symbolic ref to an unborn branch —
    # rev-parse --abbrev-ref HEAD fails (ambiguous argument), not a name.
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    assert config.git_branch(str(repo)) is None


def test_git_branch_none_for_detached_head(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo_with_commit(repo, monkeypatch)
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "--detach"],
                   check=True, capture_output=True, timeout=30)
    # rev-parse --abbrev-ref HEAD returns the literal string "HEAD" for a
    # detached checkout — treated as absent, never as a branch named "HEAD".
    assert config.git_branch(str(repo)) is None


def test_git_branch_none_when_git_binary_missing(tmp_path, monkeypatch):
    def _no_git(*_a, **_k):
        raise FileNotFoundError("git: command not found")

    monkeypatch.setattr(subprocess, "run", _no_git)
    assert config.git_branch(str(tmp_path)) is None


def test_git_branch_none_on_timeout(tmp_path, monkeypatch):
    def _timeout(*_a, **_k):
        raise subprocess.TimeoutExpired(cmd="git", timeout=2)

    monkeypatch.setattr(subprocess, "run", _timeout)
    assert config.git_branch(str(tmp_path)) is None


def test_git_branch_none_and_empty_passthrough():
    assert config.git_branch(None) is None
    assert config.git_branch("") is None


def test_max_briefing_decisions_default(monkeypatch):
    monkeypatch.delenv("DAIMON_MAX_BRIEFING_DECISIONS", raising=False)
    assert config.max_briefing_decisions() == 10


def test_max_briefing_decisions_override(monkeypatch):
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "3")
    assert config.max_briefing_decisions() == 3


def test_max_briefing_decisions_zero_is_unbounded(monkeypatch):
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "0")
    assert config.max_briefing_decisions() == 0


def test_max_briefing_decisions_noninteger_falls_back(monkeypatch):
    monkeypatch.setenv("DAIMON_MAX_BRIEFING_DECISIONS", "abc")
    assert config.max_briefing_decisions() == 10


def test_checkpoint_keep_default(monkeypatch):
    monkeypatch.delenv("DAIMON_CHECKPOINT_KEEP", raising=False)
    assert config.checkpoint_keep() == 100


def test_checkpoint_keep_override(monkeypatch):
    monkeypatch.setenv("DAIMON_CHECKPOINT_KEEP", "25")
    assert config.checkpoint_keep() == 25


def test_checkpoint_keep_zero_disables(monkeypatch):
    monkeypatch.setenv("DAIMON_CHECKPOINT_KEEP", "0")
    assert config.checkpoint_keep() == 0


def test_checkpoint_keep_negative_clamps_to_zero(monkeypatch):
    monkeypatch.setenv("DAIMON_CHECKPOINT_KEEP", "-5")
    assert config.checkpoint_keep() == 0


def test_checkpoint_keep_noninteger_falls_back(monkeypatch):
    monkeypatch.setenv("DAIMON_CHECKPOINT_KEEP", "abc")
    assert config.checkpoint_keep() == 100


# ---- team memory (#111): opt-in dual-write, team dir, author identity ----


def test_team_enabled_opt_in(monkeypatch):
    monkeypatch.delenv("DAIMON_TEAM", raising=False)
    assert config.team_enabled() is False
    monkeypatch.setenv("DAIMON_TEAM", "1")
    assert config.team_enabled() is True
    monkeypatch.setenv("DAIMON_TEAM", "0")
    assert config.team_enabled() is False


def test_team_dir_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DAIMON_TEAM_DIR", str(tmp_path / "team"))
    assert config.team_dir() == tmp_path / "team"


def test_team_dir_default(monkeypatch):
    monkeypatch.delenv("DAIMON_TEAM_DIR", raising=False)
    d = config.team_dir()
    assert d.name == "team"
    assert ".daimon" in str(d)


def test_author_env_wins(monkeypatch):
    monkeypatch.setenv("DAIMON_AUTHOR", "ada")
    # git / getuser must not be consulted when the env var is set
    monkeypatch.setattr(config, "_git_user_name", lambda: "should-not-be-used")
    monkeypatch.setattr(getpass, "getuser", lambda: "should-not-be-used")
    assert config.author() == "ada"


def test_author_falls_back_to_git(monkeypatch):
    monkeypatch.delenv("DAIMON_AUTHOR", raising=False)
    monkeypatch.setattr(config, "_git_user_name", lambda: "Grace Hopper")
    monkeypatch.setattr(getpass, "getuser", lambda: "should-not-be-used")
    assert config.author() == "Grace Hopper"


def test_author_falls_back_to_getuser_when_git_empty(monkeypatch):
    monkeypatch.delenv("DAIMON_AUTHOR", raising=False)
    monkeypatch.setattr(config, "_git_user_name", lambda: "")
    monkeypatch.setattr(getpass, "getuser", lambda: "linus")
    assert config.author() == "linus"


def test_author_never_raises_returns_unknown(monkeypatch):
    monkeypatch.delenv("DAIMON_AUTHOR", raising=False)
    monkeypatch.setattr(config, "_git_user_name", lambda: "")

    def _boom():
        raise OSError("no login name")

    monkeypatch.setattr(getpass, "getuser", _boom)
    assert config.author() == "unknown"


# ---- session speaker (#896): host-declared, one session one person ---------


def test_session_speaker_is_absent_by_default(monkeypatch):
    """Unset means UNKNOWN, never the author. A host that declares nothing
    leaves every item unattributed, which is #892's rule unchanged."""
    monkeypatch.delenv("DAIMON_SESSION_SPEAKER", raising=False)
    assert config.session_speaker() is None


def test_session_speaker_from_env(monkeypatch):
    monkeypatch.setenv("DAIMON_SESSION_SPEAKER", "ana")
    assert config.session_speaker() == "ana"


def test_session_speaker_is_stripped(monkeypatch):
    monkeypatch.setenv("DAIMON_SESSION_SPEAKER", "  ana  ")
    assert config.session_speaker() == "ana"


def test_a_blank_session_speaker_is_absent(monkeypatch):
    """Blank is a declaration of nothing, not a speaker named "". The empty
    string must not reach the derivation, where it would fail the truthiness
    check anyway but only by luck."""
    for blank in ("", "   ", "\t"):
        monkeypatch.setenv("DAIMON_SESSION_SPEAKER", blank)
        assert config.session_speaker() is None


def test_carry_enabled_default_and_kill_switch(monkeypatch):
    monkeypatch.delenv("DAIMON_CARRY", raising=False)
    assert config.carry_enabled() is True
    monkeypatch.setenv("DAIMON_CARRY", "0")
    assert config.carry_enabled() is False
    monkeypatch.setenv("DAIMON_CARRY", "1")
    assert config.carry_enabled() is True


def test_carry_floor_default_and_malformed(monkeypatch):
    monkeypatch.delenv("DAIMON_CARRY_FLOOR", raising=False)
    assert config.carry_floor() == 0.05
    monkeypatch.setenv("DAIMON_CARRY_FLOOR", "0.2")
    assert config.carry_floor() == 0.2
    monkeypatch.setenv("DAIMON_CARRY_FLOOR", "banana")
    assert config.carry_floor() == 0.05


def test_carry_max_default_clamp_malformed(monkeypatch):
    # #1035: the default is 24. The cap is a STORAGE cut in the checkpoint
    # chain (carry.merge), not a render cut, so 8 was doing the forgetting the
    # decay floor was designed to do.
    monkeypatch.delenv("DAIMON_CARRY_MAX", raising=False)
    assert config.carry_max() == 24
    monkeypatch.setenv("DAIMON_CARRY_MAX", "3")
    assert config.carry_max() == 3
    monkeypatch.setenv("DAIMON_CARRY_MAX", "0")
    assert config.carry_max() == 1
    monkeypatch.setenv("DAIMON_CARRY_MAX", "x")
    assert config.carry_max() == 24


def test_stale_days_default_override_malformed(monkeypatch):
    # #215: staleness-budget threshold. Default 7.0; garbage falls back
    # (fail-open), same try/except-float shape as carry_floor.
    monkeypatch.delenv("DAIMON_STALE_DAYS", raising=False)
    assert config.stale_days() == 7.0
    monkeypatch.setenv("DAIMON_STALE_DAYS", "3.5")
    assert config.stale_days() == 3.5
    monkeypatch.setenv("DAIMON_STALE_DAYS", "garbage")
    assert config.stale_days() == 7.0


# ---- #317: scene traces flag ----


def test_scene_traces_default_off(monkeypatch):
    monkeypatch.delenv("DAIMON_SCENE_TRACES", raising=False)
    assert config.scene_traces_enabled() is False


def test_scene_traces_flag_on(monkeypatch):
    monkeypatch.setenv("DAIMON_SCENE_TRACES", "1")
    assert config.scene_traces_enabled() is True


# ---- #360: heal escalation flag ----


def test_heal_escalation_default_off(monkeypatch):
    monkeypatch.delenv("DAIMON_HEAL_ESCALATION", raising=False)
    assert config.heal_escalation_enabled() is False


def test_heal_escalation_flag_on(monkeypatch):
    monkeypatch.setenv("DAIMON_HEAL_ESCALATION", "1")
    assert config.heal_escalation_enabled() is True


# ---- #341: DAIMON_FALLBACK_MIN_SECONDS ---------------------------------------


def test_fallback_min_seconds_defaults_to_timeout(monkeypatch):
    # Unset: the operator's DAIMON_TIMEOUT already declares "one backend call
    # may take this long" — the fallback floor inherits that judgment.
    monkeypatch.delenv("DAIMON_FALLBACK_MIN_SECONDS", raising=False)
    monkeypatch.setenv("DAIMON_TIMEOUT", "111")
    assert config.fallback_min_seconds() == 111


def test_fallback_min_seconds_env_override(monkeypatch):
    monkeypatch.setenv("DAIMON_TIMEOUT", "111")
    monkeypatch.setenv("DAIMON_FALLBACK_MIN_SECONDS", "77")
    assert config.fallback_min_seconds() == 77


def test_fallback_min_seconds_bad_value_falls_back_to_timeout(monkeypatch):
    monkeypatch.setenv("DAIMON_TIMEOUT", "222")
    monkeypatch.setenv("DAIMON_FALLBACK_MIN_SECONDS", "not-a-number")
    assert config.fallback_min_seconds() == 222


# ---- #553: DAIMON_RESAMPLE_MIN_SECONDS ---------------------------------------


def test_resample_min_seconds_defaults_to_timeout(monkeypatch):
    # Same inheritance as the #341 fallback floor: DAIMON_TIMEOUT is already
    # the operator's answer to "how long may one backend call take".
    monkeypatch.delenv("DAIMON_RESAMPLE_MIN_SECONDS", raising=False)
    monkeypatch.setenv("DAIMON_TIMEOUT", "111")
    assert config.resample_min_seconds() == 111


def test_resample_min_seconds_env_override(monkeypatch):
    monkeypatch.setenv("DAIMON_TIMEOUT", "111")
    monkeypatch.setenv("DAIMON_RESAMPLE_MIN_SECONDS", "77")
    assert config.resample_min_seconds() == 77


def test_resample_min_seconds_bad_value_falls_back_to_timeout(monkeypatch):
    monkeypatch.setenv("DAIMON_TIMEOUT", "222")
    monkeypatch.setenv("DAIMON_RESAMPLE_MIN_SECONDS", "not-a-number")
    assert config.resample_min_seconds() == 222


def test_chunk_cache_days_default_override_and_bad_value(monkeypatch):
    monkeypatch.delenv("DAIMON_CHUNK_CACHE_DAYS", raising=False)
    assert config.chunk_cache_days() == 3
    monkeypatch.setenv("DAIMON_CHUNK_CACHE_DAYS", "7")
    assert config.chunk_cache_days() == 7
    monkeypatch.setenv("DAIMON_CHUNK_CACHE_DAYS", "not-a-number")
    assert config.chunk_cache_days() == 3


def test_llm_stream_default_on_with_opt_out(monkeypatch):
    # #531: streaming default ON (the timeout-cliff fix must not require
    # config), DAIMON_LLM_STREAM=0 restores the pre-streaming body for strict
    # upstreams.
    monkeypatch.delenv("DAIMON_LLM_STREAM", raising=False)
    assert config.llm_stream() is True
    monkeypatch.setenv("DAIMON_LLM_STREAM", "0")
    assert config.llm_stream() is False


def test_live_delivery_defaults_off(monkeypatch):
    """#756: briefing-only is the default posture. An always-on consumer
    turns delivery on deliberately; every short session is unaffected."""
    monkeypatch.delenv("DAIMON_LIVE_DELIVERY", raising=False)
    assert config.live_delivery_enabled() is False


def test_live_delivery_flag_reads_the_env(monkeypatch):
    monkeypatch.setenv("DAIMON_LIVE_DELIVERY", "1")
    assert config.live_delivery_enabled() is True


# ---- tenant scope (#899): host-declared, never caller-chosen ---------------


def test_tenant_scoped_is_off_by_default(monkeypatch):
    monkeypatch.delenv("DAIMON_TENANT_SCOPED", raising=False)
    assert config.tenant_scoped() is False


def test_tenant_scoped_reads_the_flag(monkeypatch):
    monkeypatch.setenv("DAIMON_TENANT_SCOPED", "1")
    assert config.tenant_scoped() is True
    monkeypatch.setenv("DAIMON_TENANT_SCOPED", "0")
    assert config.tenant_scoped() is False


def test_extra_read_slugs_is_empty_by_default(monkeypatch):
    monkeypatch.delenv("DAIMON_EXTRA_READ_SLUGS", raising=False)
    assert config.extra_read_slugs() == ()
    monkeypatch.setenv("DAIMON_EXTRA_READ_SLUGS", "  , ,")
    assert config.extra_read_slugs() == ()


def test_extra_read_slugs_parses_stripped_deduped_in_order(monkeypatch):
    monkeypatch.setenv("DAIMON_EXTRA_READ_SLUGS", " -p-shared , -p-other,,-p-shared ")
    assert config.extra_read_slugs() == ("-p-shared", "-p-other")


def test_extra_read_slugs_drops_entries_that_are_not_slugs(monkeypatch):
    """A slug is one path segment's worth of [\\w-]. Anything else (a path, a
    glob, whitespace inside) is not an address daimon ever minted, and a
    lenient parse here would be the one place a malformed host value could
    widen a read."""
    monkeypatch.setenv("DAIMON_EXTRA_READ_SLUGS", "-p-ok, /etc/x, a b, *, -p-also")
    assert config.extra_read_slugs() == ("-p-ok", "-p-also")


# ---- #943 slice 2: the check runtime's two knobs ---------------------------


def test_checks_dir_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DAIMON_CHECKS_DIR", str(tmp_path / "ch"))
    assert config.checks_dir() == tmp_path / "ch"


def test_checks_dir_default(monkeypatch):
    monkeypatch.delenv("DAIMON_CHECKS_DIR", raising=False)
    d = config.checks_dir()
    assert d.name == "checks"
    assert ".daimon" in str(d)


def test_checks_dir_expands_a_tilde(monkeypatch):
    monkeypatch.setenv("DAIMON_CHECKS_DIR", "~/somewhere/checks")
    assert config.checks_dir() == Path.home() / "somewhere" / "checks"


def test_check_timeout_default_and_override(monkeypatch):
    monkeypatch.delenv("DAIMON_CHECK_TIMEOUT", raising=False)
    assert config.check_timeout() == 5.0
    monkeypatch.setenv("DAIMON_CHECK_TIMEOUT", "2.5")
    assert config.check_timeout() == 2.5


def test_check_timeout_garbage_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("DAIMON_CHECK_TIMEOUT", "soon")
    assert config.check_timeout() == 5.0


def test_check_timeout_has_a_floor(monkeypatch):
    """A budget of zero is not "no budget", it is a runner that reports
    check-timeout on every check and reads as if every check crashed. The
    floor keeps the smallest configured budget a budget."""
    monkeypatch.setenv("DAIMON_CHECK_TIMEOUT", "0")
    assert config.check_timeout() == 0.5
    monkeypatch.setenv("DAIMON_CHECK_TIMEOUT", "-9")
    assert config.check_timeout() == 0.5


def test_the_autouse_fixture_isolates_the_checks_dir():
    """HOME is NOT redirected by the autouse fixture, so a checks dir that
    fell through to the default would be the DEVELOPER'S real one — the shape
    of the incident where manual runs wrote scratch buckets into the live
    store. The fixture must own this path like every other ~/.daimon path."""
    resolved = config.checks_dir()
    assert resolved != Path.home() / ".daimon" / "checks"
    assert not (Path.home() / ".daimon" / "checks").exists() or \
        Path.home() not in resolved.parents


# ---- #1044: byte ceiling on the final rendered briefing ----


def test_brief_max_bytes_default(monkeypatch):
    monkeypatch.delenv("DAIMON_BRIEF_MAX_BYTES", raising=False)
    assert config.brief_max_bytes() == 9728


def test_brief_max_bytes_env_override(monkeypatch):
    monkeypatch.setenv("DAIMON_BRIEF_MAX_BYTES", "4096")
    assert config.brief_max_bytes() == 4096


def test_brief_max_bytes_zero_disables(monkeypatch):
    monkeypatch.setenv("DAIMON_BRIEF_MAX_BYTES", "0")
    assert config.brief_max_bytes() == 0


def test_brief_max_bytes_garbage_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("DAIMON_BRIEF_MAX_BYTES", "not-a-number")
    assert config.brief_max_bytes() == 9728


def test_brief_max_bytes_negative_clamps_to_zero(monkeypatch):
    monkeypatch.setenv("DAIMON_BRIEF_MAX_BYTES", "-5")
    assert config.brief_max_bytes() == 0


def test_resolve_read_project_prefers_the_argument_then_env_then_cwd(
        tmp_path, monkeypatch):
    arg, env, cwd = (tmp_path / n for n in ("arg", "env", "cwd"))
    for d in (arg, env, cwd):
        d.mkdir()
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("DAIMON_PROJECT_DIR", str(env))
    assert config.resolve_read_project(str(arg)) == str(arg.resolve())
    assert config.resolve_read_project(None) == str(env.resolve())
    monkeypatch.delenv("DAIMON_PROJECT_DIR")
    assert config.resolve_read_project(None) == str(cwd.resolve())


def test_resolve_read_project_never_reads_an_argument_as_a_slug(tmp_path):
    assert config.resolve_read_project("some-slug") == config.resolve_project_dir(
        "some-slug", allow_slug=False)


# ---- #1203: one git user lookup per process per working directory ----------


def _count_git_user_spawns(monkeypatch, name="Memo Tester"):
    """Fake `subprocess.run` that answers `git config user.name` and counts
    those calls. Any other command (resolve_project_root's rev-parse) goes to
    the real implementation, so the count is the git user lookups only."""
    real_run = subprocess.run
    calls = {"n": 0}

    def fake_run(cmd, *args, **kwargs):
        if list(cmd)[-2:] == ["config", "user.name"] and cmd[0] == "git":
            calls["n"] += 1
            return subprocess.CompletedProcess(cmd, 0, stdout=f"{name}\n", stderr="")
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", fake_run)
    return calls


def test_author_reads_git_user_name_once_per_process(monkeypatch):
    monkeypatch.delenv("DAIMON_AUTHOR", raising=False)
    calls = _count_git_user_spawns(monkeypatch)
    answers = {config.author() for _ in range(50)}
    assert answers == {"Memo Tester"}
    assert calls["n"] == 1


def test_stamped_rows_share_one_git_lookup(monkeypatch):
    from daimon_briefing import refutations

    monkeypatch.delenv("DAIMON_AUTHOR", raising=False)
    calls = _count_git_user_spawns(monkeypatch)
    project_dir = "/p/memo-stamp-recipient"
    ruling_id = refutations.assert_ruling(
        subject="memo stamp", verdict="agent may accept",
        scope="cross-project requests", evidence=["issue:1203"],
        channel="cli-tty", ratified=True,
        request_policy={"sender": "p-memo-sender", "kind": "work",
                        "verb": "accept", "by": "agent"},
        project_dir=project_dir)
    for _ in range(20):
        refutations.revise(
            ruling_id, channel="signed", evidence=["issue:1203"],
            request_policy={"sender": "p-memo-sender", "kind": "work",
                            "verb": "accept", "by": "agent"},
            ratified=True, project_dir=project_dir)
    assert calls["n"] == 1


def test_git_user_name_is_keyed_on_the_working_directory(monkeypatch, tmp_path):
    monkeypatch.delenv("DAIMON_AUTHOR", raising=False)
    calls = _count_git_user_spawns(monkeypatch)
    first, second = tmp_path / "a", tmp_path / "b"
    first.mkdir()
    second.mkdir()
    monkeypatch.chdir(first)
    config.author()
    assert calls["n"] == 1
    monkeypatch.chdir(second)
    config.author()
    assert calls["n"] == 2
    monkeypatch.chdir(first)
    config.author()
    assert calls["n"] == 2


def test_git_lookup_memo_is_cleared_between_tests(monkeypatch):
    monkeypatch.delenv("DAIMON_AUTHOR", raising=False)
    calls = _count_git_user_spawns(monkeypatch)
    config.author()
    assert calls["n"] == 1
    config._git_user_name_in.cache_clear()
    config.author()
    assert calls["n"] == 2


def test_git_user_name_is_empty_when_the_working_directory_is_gone(monkeypatch):
    def _gone():
        raise FileNotFoundError("cwd deleted")

    monkeypatch.setattr(config.os, "getcwd", _gone)
    assert config._git_user_name() == ""
