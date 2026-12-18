"""The library readers of `api` refuse a refused sealed checkout the way the
CLI and MCP readers do (#1519).

Invariant: a read keyed by a project path never answers for a checkout hostgit
refused as though that project had no data. The readers raise
`config.ProjectRefused` (exported as `api.ProjectRefused`) instead of returning
an empty result. A test walks every public `api` callable that takes a project
and fails for one that is not classified here, so a new reader cannot skip it.
"""

import inspect
import shutil

import pytest

from daimon_briefing import api, config, hostgit
from tests.test_hostgit_config_gate import _plain
from tests.test_hostgit_sealed import fake_repo

needs_git = pytest.mark.skipif(shutil.which("git") is None,
                               reason="git not installed")

CODE = "config-key:core.pager"
PROJECT_PARAMS = ("project", "project_dir")

# Readers: called with a refused project, each raises ProjectRefused.
READERS = {
    "lookup": lambda p: api.lookup(p, "x"),
    "match": lambda p: api.match(p, "q"),
    "why": lambda p: api.why(p, "x"),
    "queue": lambda p: api.queue(project_dir=p),
    "listing": lambda p: api.listing(p),
    "inbox": lambda p: api.inbox(p),
    "inbox_listing": lambda p: api.inbox_listing(p),
    "join": lambda p: api.join(p),
    "ledger_health": lambda p: api.ledger_health(p),
    "masked": lambda p: api.masked(p, "events.jsonl", []),
    "loops": lambda p: api.loops(p),
    "ruling_checks": lambda p: api.ruling_checks(p),
}
# Writers raise the write form of the same refusal (a ProjectRefused).
WRITERS = {
    "write_handoff": lambda p: api.write_handoff(p, "Do X first. Beware: Y."),
    "open_loop": lambda p: api.open_loop(p, "a loop"),
    "block_loop": lambda p: api.block_loop(p, "l-000000000000", ["x"]),
}
# Not refused, each for a stated reason.
OPT_OUT = {
    "render_briefing": "answers with a state and names the refusal in its note",
    "preview_briefing": "answers with a state and names the refusal in its note",
    "briefing_text": "the text of render_briefing, which names the refusal",
    "serializes": "reads the host's serialize log by session, not a project's "
                  "data; a drain loop must not die on a refusal",
    "serialize_rows": "the same log read as rows",
    "heal_plan": "the planner of a hook backend that stays fail-open",
    "heal_all": "a launcher that never raises",
}


@pytest.fixture
def refused(tmp_path):
    repo = fake_repo(tmp_path / "repo")
    hostgit.configure(posture="sealed", ceiling=tmp_path)
    assert _plain(repo, "config", "core.pager", "x").returncode == 0
    return repo


def _project_callables():
    for name in api.__all__:
        obj = getattr(api, name)
        if inspect.isfunction(obj):
            params = inspect.signature(obj).parameters
            if any(p in params for p in PROJECT_PARAMS):
                yield name


def test_every_public_api_callable_with_a_project_is_classified():
    seen = set(_project_callables())
    classified = set(READERS) | set(WRITERS) | set(OPT_OUT)
    assert seen == classified, (sorted(seen - classified),
                               sorted(classified - seen))


def test_every_classified_reader_carries_the_refusal_check_in_itself():
    """A reader is not 'classified' by being listed: the function the name is
    carries `config.refuses_checkout`, on the parameter that holds the project.
    A new public reader that takes a project and is neither decorated nor in
    OPT_OUT or WRITERS fails the walk above or this one."""
    for name in READERS:
        fn = getattr(api, name)
        param = getattr(fn, "refuses_checkout", None)
        assert param in PROJECT_PARAMS, name
        assert param in inspect.signature(fn).parameters, name
    for name in (*OPT_OUT, *WRITERS):
        assert not hasattr(getattr(api, name), "refuses_checkout"), name


def test_the_refusal_is_part_of_the_public_surface():
    assert api.ProjectRefused is config.ProjectRefused
    assert "ProjectRefused" in api.__all__ and "checkout_refusal" in api.__all__
    assert api.checkout_refusal is config.checkout_refusal


@needs_git
@pytest.mark.parametrize("name", sorted(READERS))
def test_a_reader_raises_for_a_refused_checkout(refused, name):
    with pytest.raises(api.ProjectRefused) as err:
        READERS[name](str(refused))
    assert err.value.code == CODE
    assert err.value.config == hostgit.ConfigKey("core", "pager", None)


@needs_git
@pytest.mark.parametrize("name", sorted(READERS))
def test_a_reader_raises_for_a_subdirectory_of_a_refused_checkout(refused,
                                                                  name):
    sub = refused / "nested"
    sub.mkdir()
    with pytest.raises(api.ProjectRefused):
        READERS[name](str(sub))


@needs_git
@pytest.mark.parametrize("name", sorted(WRITERS))
def test_a_writer_raises_the_write_form(refused, name):
    with pytest.raises(api.ProjectRefused) as err:
        WRITERS[name](str(refused))
    assert err.value.code == CODE


@needs_git
@pytest.mark.parametrize("name", ["render_briefing", "preview_briefing"])
def test_the_briefing_readers_stay_in_band(refused, name):
    got = getattr(api, name)(str(refused))
    assert CODE in got.text


@needs_git
def test_a_reader_answers_again_once_the_config_is_repaired(refused):
    with pytest.raises(api.ProjectRefused):
        api.listing(str(refused))
    assert _plain(refused, "config", "--unset", "core.pager").returncode == 0
    assert api.listing(str(refused)) == []


def test_a_reader_with_no_project_or_a_slug_is_not_a_checkout_to_refuse(
        tmp_path):
    hostgit.configure(posture="sealed", ceiling=tmp_path)
    api.listing(None)
    api.listing("-some-bucket-slug")


@needs_git
def test_ambient_posture_never_refuses_a_reader(refused):
    hostgit.configure(posture="ambient")
    assert api.listing(str(refused)) == []


@needs_git
def test_a_reader_inside_the_reported_scope_reads_through_any_path_rebuild(
        refused):
    """The permission belongs to the call: it survives every `str` and `Path`
    operation, which a value carrying it would not."""
    import os
    from pathlib import Path
    rebuilt = [str(refused), os.path.join(str(refused), "."),
               str(Path(str(refused)).resolve()), f"{refused}".strip(),
               str(refused / "nested")]
    (refused / "nested").mkdir()
    with config.refusal_reported():
        for path in rebuilt:
            assert api.listing(path) == []
            assert api.listing(Path(path)) == []


@needs_git
def test_outside_the_scope_the_same_readers_raise(refused):
    with config.refusal_reported():
        assert api.listing(str(refused)) == []
    with pytest.raises(api.ProjectRefused):
        api.listing(str(refused))
    with config.refusal_scope():  # a scope that has not been flipped refuses
        with pytest.raises(api.ProjectRefused):
            api.listing(str(refused))
        config.report_refusal()
        assert api.listing(str(refused)) == []
    with pytest.raises(api.ProjectRefused):
        api.listing(str(refused))
